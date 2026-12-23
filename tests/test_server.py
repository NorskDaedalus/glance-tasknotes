import json
import re
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from glance_tasknotes import actions, frontmatter
from glance_tasknotes.server import App, make_server

from .support import frozen, read, sample_vault, write

REPORT = "TaskNotes/Tasks/Write the quarterly report.md"


class Base(unittest.TestCase):
    key = None

    def setUp(self):
        self.vault = sample_vault(self)
        self.app = App(self.vault, self.key)
        server = make_server(self.app, "127.0.0.1", 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        patcher = frozen()
        patcher.__enter__()
        self.addCleanup(patcher.__exit__, None, None, None)

    def call(self, path, data=None, headers=None, method=None):
        request = urllib.request.Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as error:
            return error.code, dict(error.headers), error.read()

    def widget(self, query="", headers=None):
        status, head, body = self.call("/widget" + query, headers=headers)
        return status, head, body.decode()

    def post(self, payload, raw=None):
        body = raw if raw is not None else json.dumps(payload).encode()
        status, head, text = self.call("/api/complete", body, {"Content-Type": "application/json"})
        return status, head, json.loads(text) if text else None

    def row(self, html, title):
        found = re.search(r'<li class="tn-row[^"]*" data-id="([^"]*)" data-instance="([^"]*)" data-token="([^"]*)">'
                          r'(?:(?!</li>).)*?' + re.escape(title), html, re.S)
        self.assertIsNotNone(found, f"{title} isn't in the widget")
        return {"id": found.group(1), "instance": found.group(2), "token": found.group(3)}


class WidgetPage(Base):
    def test_serves_a_widget_glance_understands(self):
        status, head, html = self.widget("?days=overdue,today&tags=work")
        self.assertEqual(status, 200)
        self.assertEqual(head["Widget-Content-Type"], "html")
        self.assertEqual(head["Widget-Title"], "Tasks")
        self.assertNotIn("Widget-Title-URL", head)  # Glance would turn an obsidian:// title link into "#ZgotmplZ"
        self.assertRegex(html, r'<a class="tn-title" href="obsidian://open\?vault=[^"]*&amp;file=TaskNotes%2FTasks%2F')
        self.assertIn("Write the quarterly report", html)
        self.assertNotIn("Pay the electricity bill", html)  # tagged #finance
        self.assertIn('<h3 class="tn-head-title">Today</h3>', html)

    def test_title_can_be_set_and_may_contain_accents(self):
        _, head, _ = self.widget("?title=T%C3%A2ches%20%E2%9C%93")
        self.assertEqual(head["Widget-Title"].encode("latin-1").decode("utf-8"), "Tâches ✓")

    def test_task_text_is_escaped(self):
        write(self.vault, "TaskNotes/Tasks/Evil.md",
              '---\ntitle: "<img src=x onerror=alert(1)> & \\"quotes\\""\nscheduled: 2026-12-21\n'
              'tags:\n  - task\n  - "<b>bold</b>"\nprojects:\n  - "[[<i>x</i>]]"\n---\n')
        _, _, html = self.widget("?meta=tags,projects")
        self.assertNotIn("<img", html)
        self.assertNotIn("<b>bold", html)
        self.assertNotIn("<i>x", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt; &amp; &quot;quotes&quot;", html)

    def test_options_that_cant_be_understood_are_explained_inside_the_widget(self):
        status, _, html = self.widget("?days=someday")
        self.assertEqual(status, 200)
        self.assertIn("Check this widget", html)
        self.assertIn("I don", html)
        for bad in ("?hour_cycle=36h", "?meta=colours", "?group=week", "?tags_match=some", "?show_completed=maybe"):
            self.assertIn("Check this widget", self.widget(bad)[2], bad)

    def test_empty_views_say_so(self):
        self.assertIn("No #nothing tasks for today.", self.widget("?tags=nothing")[2])
        self.assertIn("No overdue tasks.", self.widget("?days=overdue&exclude_tags=finance")[2])

    def test_display_options(self):
        _, _, html = self.widget("?hour_cycle=12h&meta=none&group=none&days=today")
        self.assertIn("9:00 AM", html)
        self.assertNotIn('class="tn-head', html)
        self.assertNotIn("#work", html)

    def test_limit_truncates_with_a_count(self):
        _, _, html = self.widget("?days=today&limit=3")
        self.assertEqual(html.count('class="tn-row'), 3)
        self.assertRegex(html, r"\+\d+ more")

    def test_vault_problems_are_shown_in_the_widget_not_as_errors(self):
        self.vault.root = self.vault.root / "gone"
        status, _, html = self.widget()
        self.assertEqual(status, 200)
        self.assertIn("I can’t read your vault", html)

    def test_other_routes(self):
        status, head, body = self.call("/glance-tasknotes.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", head["Content-Type"])
        self.assertIn(b"data-tn-script", body)
        self.assertEqual(json.loads(self.call("/health")[2])["ok"], True)
        self.assertEqual(self.call("/nope")[0], 404)


class LocalOnly(Base):
    def setUp(self):
        super().setUp()
        self.app.local_only = True  # as when it listens on loopback without a key

    def test_local_names_work_and_other_names_are_refused(self):
        self.assertEqual(self.widget()[0], 200)
        self.assertEqual(self.widget(headers={"Host": "localhost:8787"})[0], 200)
        status, _, html = self.widget(headers={"Host": "attacker.example:8787"})
        self.assertEqual(status, 403)
        self.assertNotIn("Write the quarterly report", html)
        self.assertEqual(self.call("/api/complete", b"{}", {"Host": "attacker.example"}, "POST")[0], 403)
        self.assertEqual(self.call("/glance-tasknotes.js", headers={"Host": "attacker.example"})[0], 403)

    def test_a_key_lifts_the_restriction(self):
        keyed = App(self.vault, "k", local_only=True)
        self.assertFalse(keyed.local_only)


class Hardening(Base):
    def test_the_title_cannot_split_the_response(self):
        _, head, _ = self.widget("?title=Hi%0D%0AX-Evil:%201")
        self.assertNotIn("X-Evil", head)
        self.assertEqual(head["Widget-Title"], "Hi  X-Evil: 1")

    def test_long_titles_are_cut(self):
        _, head, _ = self.widget("?title=" + "a" * 500)
        self.assertEqual(len(head["Widget-Title"]), 80)


class AccessKey(Base):
    key = "s3cret-key"

    def test_reading_needs_the_key(self):
        self.assertEqual(self.widget()[0], 401)
        self.assertNotIn("Write the quarterly report", self.widget()[2])
        self.assertEqual(self.widget(headers={"Authorization": "Bearer wrong"})[0], 401)
        self.assertEqual(self.widget(headers={"Authorization": "Bearer s3cret-key"})[0], 200)
        self.assertEqual(self.widget("?key=s3cret-key")[0], 200)

    def test_ticking_needs_a_signature_from_a_widget_that_was_allowed_to_load(self):
        _, _, html = self.widget(headers={"Authorization": "Bearer s3cret-key"})
        good = self.row(html, "Write the quarterly report")
        self.assertEqual(self.post({**good, "done": True})[0], 200)


class Ticking(Base):
    def test_ticking_and_unticking_through_the_api(self):
        _, _, html = self.widget()
        row = self.row(html, "Write the quarterly report")
        self.assertEqual(row["id"], REPORT)

        status, head, body = self.post({**row, "done": True})
        self.assertEqual((status, body["ok"], body["done"], body["previous_status"]), (200, True, True, "in-progress"))
        self.assertEqual(head["Access-Control-Allow-Origin"], "*")
        self.assertEqual(frontmatter.parse(read(self.vault, REPORT))["status"], "done")
        self.assertIn("is-done", self.widget()[2].split("Write the quarterly report")[0].rsplit("<li", 1)[1])

        status, _, body = self.post({**row, "done": False, "restore": body["previous_status"]})
        self.assertEqual((status, body["status"]), (200, "in-progress"))
        self.assertEqual(frontmatter.parse(read(self.vault, REPORT))["status"], "in-progress")

    def test_recurring_occurrences_carry_their_date(self):
        _, _, html = self.widget()
        row = self.row(html, "Water the plants")
        self.assertEqual(row["instance"], "2026-12-21")
        status, _, body = self.post({**row, "done": True})
        self.assertEqual((status, body["next"]), (200, "2026-12-22"))

    def test_a_forged_or_mismatched_signature_is_refused_and_nothing_changes(self):
        _, _, html = self.widget()
        row = self.row(html, "Water the plants")
        before = read(self.vault, row["id"])
        other = self.row(html, "Write the quarterly report")
        for forged in ({**row, "token": "0" * 32}, {**row, "token": other["token"]}, {**row, "instance": "2026-12-22"},
                       {**row, "id": other["id"]}, {**row, "token": None}, {"id": row["id"], "done": True}):
            status, _, body = self.post({**forged, "done": True})
            self.assertEqual((status, body["ok"]), (403, False), forged)
        self.assertEqual(read(self.vault, row["id"]), before)

    def test_signatures_from_another_run_dont_work(self):
        _, _, html = self.widget()
        row = self.row(html, "Write the quarterly report")
        self.app._secret = b"\0" * 32  # as if the service had restarted without a fixed key
        self.assertEqual(self.post({**row, "done": True})[0], 403)

    def test_malformed_requests(self):
        self.assertEqual(self.post(None, raw=b"not json")[0], 400)
        self.assertEqual(self.post(None, raw=b"[1,2]")[0], 400)
        self.assertEqual(self.post({"id": 5, "done": True})[0], 400)
        self.assertEqual(self.post({"id": REPORT, "done": "yes"})[0], 400)
        self.assertEqual(self.post(None, raw=b"x" * 5000)[0], 413)
        self.assertEqual(self.call("/api/other", b"{}", method="POST")[0], 404)

    def test_browsers_get_a_cors_preflight_answer(self):
        status, head, _ = self.call("/api/complete", method="OPTIONS")
        self.assertEqual(status, 204)
        self.assertEqual(head["Access-Control-Allow-Origin"], "*")
        self.assertIn("Content-Type", head["Access-Control-Allow-Headers"])
        self.assertEqual(head["Access-Control-Allow-Private-Network"], "true")

    def test_problems_come_back_as_plain_messages(self):
        _, _, html = self.widget()
        row = {**self.row(html, "Write the quarterly report"), "done": True}
        with mock.patch.object(actions, "set_done", side_effect=PermissionError(13, "denied")):
            status, _, body = self.post(row)
        self.assertEqual(status, 500)
        self.assertIn("permission denied", body["error"])
        self.assertIn("Docker", body["error"])
        with mock.patch.object(actions, "set_done", side_effect=RuntimeError("boom")):
            status, _, body = self.post(row)
        self.assertEqual(status, 500)
        self.assertNotIn("boom", body["error"])  # internals stay in the log


if __name__ == "__main__":
    unittest.main()
