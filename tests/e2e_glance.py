"""End-to-end check with a real Glance, this service and a headless browser.

It is not part of ``python -m unittest`` because it needs two things the unit tests don't:

    pip install playwright && playwright install chromium
    GLANCE_BIN=/path/to/glance python tests/e2e_glance.py

Run it after upgrading Glance or TaskNotes: Glance's page loader is the part of this project that
depends on someone else's code. It builds a sample vault in a temporary folder, starts both programs
on free ports, ticks and unticks tasks in the browser, and checks the notes on disk.
"""
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tools.make_sample_vault import build  # noqa: E402

KEY = "e2e-key"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(url, headers=None, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=2).read()
            return
        except OSError:
            time.sleep(0.2)
    raise SystemExit(f"{url} didn't come up")


def check(condition, message):
    print(("  ok    " if condition else "  FAIL  ") + message)
    if not condition:
        raise AssertionError(message)


def main():
    glance = os.environ.get("GLANCE_BIN") or shutil.which("glance")
    if not glance:
        print("Set GLANCE_BIN to a Glance binary (https://github.com/glanceapp/glance/releases).")
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Install Playwright first: pip install playwright && playwright install chromium")
        return 2

    work = tempfile.mkdtemp(prefix="gtn-e2e-")
    vault = os.path.join(work, "vault")
    build(vault, datetime.now(timezone.utc))
    notes = os.path.join(vault, "TaskNotes", "Tasks")
    svc_port, glance_port = free_port(), free_port()
    config = os.path.join(work, "glance.yml")
    with open(config, "w") as handle:
        handle.write(f"""server:
  port: {glance_port}
document:
  head: |
    <script src="http://127.0.0.1:{svc_port}/glance-tasknotes.js" defer></script>
pages:
  - name: Home
    columns:
      - size: full
        widgets:
          - type: extension
            url: http://127.0.0.1:{svc_port}/widget
            cache: 1s
            allow-potentially-dangerous-html: true
            headers:
              Authorization: Bearer ${{TASKNOTES_GLANCE_KEY}}
            parameters:
              days: overdue,today
""")

    def prop(name, key):
        with open(os.path.join(notes, name + ".md"), encoding="utf-8", newline="") as handle:
            found = re.search(rf"^{re.escape(key)}:[ \t]*(.*)$", handle.read(), re.M)
        return found.group(1).strip() if found else None

    env = dict(os.environ, TASKNOTES_GLANCE_KEY=KEY)
    service = subprocess.Popen(
        [sys.executable, "-m", "glance_tasknotes", "--vault", vault, "--timezone", "UTC", "--port", str(svc_port),
         "--key", KEY], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    dashboard = subprocess.Popen([glance, "--config", config], cwd=work, env=env,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for(f"http://127.0.0.1:{svc_port}/widget", {"Authorization": f"Bearer {KEY}"})
        wait_for(f"http://127.0.0.1:{glance_port}/")
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1400, "height": 1000})
            page.goto(f"http://127.0.0.1:{glance_port}/")
            page.wait_for_selector(".tn-row")

            def row(title):
                return page.locator(".tn-row", has_text=title).first

            def tick(title):
                with page.expect_response(lambda r: r.url.endswith("/api/complete")) as info:
                    row(title).locator(".tn-box").click()
                return info.value.json()

            print("Widget in Glance")
            check(page.evaluate("getComputedStyle(document.querySelector('.tn-warn')).display") == "none",
                  "the checkbox script was loaded through document.head")
            check(page.locator(".widget-header a").count() == 0, "the widget title has no broken link")
            check(page.locator(".tn-title[href^='obsidian://open?vault=']").count() > 0,
                  "task titles link to their notes in Obsidian")
            check(page.locator(".tn-head-title", has_text="Overdue").count() == 1, "overdue and today groups are shown")

            print("A normal task")
            before = prop("Write the quarterly report", "status")
            check(before == "in-progress", "starts as in-progress")
            check(tick("Write the quarterly report")["done"], "ticking is accepted")
            check(prop("Write the quarterly report", "status") == "done", "the note says done")
            check(prop("Write the quarterly report", "completedDate") == datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                  "completedDate is today")
            check("is-done" in row("Write the quarterly report").get_attribute("class"), "the row is struck through")
            tick("Write the quarterly report")
            check(prop("Write the quarterly report", "status") == "in-progress", "unticking restores in-progress")
            check(prop("Write the quarterly report", "completedDate") is None, "completedDate is removed again")

            print("A repeating task")
            result = tick("Water the plants")
            check(bool(result.get("next")), "the answer says when it comes next")
            check(prop("Water the plants", "scheduled") == result["next"] + "T08:00", "scheduled moved to the next day")
            check(bool(re.match(r"DTSTART:\d{8}T080000Z;FREQ=DAILY", prop("Water the plants", "recurrence") or "")),
                  "DTSTART was written into the rule")

            print("After a reload")
            page.wait_for_timeout(1200)  # Glance keeps a widget for `cache: 1s`; a human can't reload faster than this
            page.reload()
            page.wait_for_selector(".tn-row")
            check(row("Water the plants").locator(".tn-box").is_checked(), "the repeating task is still done today")
            check(not row("Write the quarterly report").locator(".tn-box").is_checked(), "the unticked task is open")

            print("When the service goes away")
            service.send_signal(signal.SIGTERM)
            service.wait(5)
            box = row("Reply to Sam").locator(".tn-box")
            box.click()
            page.wait_for_timeout(800)
            check(not box.is_checked(), "the checkbox rolls back")
            check("Couldn" in page.locator(".tn-status:not([hidden])").first.inner_text(), "a clear message appears")
            browser.close()
        print("\nAll end-to-end checks passed.")
        return 0
    except AssertionError:
        return 1
    finally:
        for proc in (dashboard, service):
            if proc.poll() is None:
                proc.terminate()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
