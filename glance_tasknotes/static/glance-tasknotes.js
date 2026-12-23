/* glance-tasknotes: makes the checkboxes in the TaskNotes widget work.
 *
 * Glance puts widget HTML into the page with innerHTML, which never runs <script> tags inside it, so this
 * file is loaded once through Glance's `document.head` option and listens for clicks on the whole page.
 * It talks to the service it was loaded from, so there is no address to configure here.
 */
(() => {
  "use strict";

  const self = document.currentScript || document.querySelector('script[src*="glance-tasknotes"]');
  if (!self || !self.src) return;
  const base = self.src.replace(/[?#].*$/, "").replace(/\/[^/]*$/, "");
  document.documentElement.setAttribute("data-tn-script", "1");

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const timers = new WeakMap();

  function say(root, text, isError) {
    const line = root && root.querySelector(".tn-status");
    if (!line) return;
    clearTimeout(timers.get(line));
    line.textContent = text || "";
    line.classList.toggle("is-error", Boolean(isError));
    line.hidden = !text;
    if (text) timers.set(line, setTimeout(() => { line.hidden = true; }, isError ? 9000 : 4000));
  }

  function recount(group) {
    const count = group && group.querySelector('.tn-count[data-kind="progress"]');
    if (!count) return;
    const rows = group.querySelectorAll(".tn-row");
    count.textContent = `${group.querySelectorAll(".tn-row.is-done").length} of ${rows.length}`;
  }

  function show(row, done) {
    const box = row.querySelector(".tn-box");
    row.classList.toggle("is-done", done);
    box.checked = done;
    const label = box.getAttribute("aria-label") || "";
    box.setAttribute("aria-label", label.replace(/ as (not done|done)$/, done ? " as not done" : " as done"));
    recount(row.closest(".tn-group"));
  }

  function prettyDate(text) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text || "");
    return m ? `${MONTHS[Number(m[2]) - 1]} ${Number(m[3])}` : text;
  }

  async function send(row, want) {
    const response = await fetch(`${base}/api/complete`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      cache: "no-store",
      body: JSON.stringify({
        id: row.dataset.id,
        instance: row.dataset.instance || "",
        token: row.dataset.token,
        done: want,
        restore: want ? undefined : row.dataset.restore || undefined,
      }),
    });
    let data = {};
    try { data = await response.json(); } catch (_) { /* not JSON */ }
    if (!response.ok || !data.ok) throw new Error(data.error || `The service answered ${response.status}.`);
    return data;
  }

  document.addEventListener("change", async (event) => {
    const box = event.target;
    if (!(box instanceof HTMLInputElement) || !box.classList.contains("tn-box")) return;
    const row = box.closest(".tn-row");
    const root = box.closest(".tn");
    if (!row) return;

    const want = box.checked;
    show(row, want); // optimistic: the box answers the click straight away
    row.classList.add("is-busy");
    box.disabled = true;
    try {
      const data = await send(row, want);
      show(row, data.done);
      if (data.previous_status) row.dataset.restore = data.previous_status;
      if (data.recurring && data.done && data.next) say(root, `Done. Next: ${prettyDate(data.next)}.`);
      else say(root, "");
    } catch (error) {
      show(row, !want);
      const unreachable = error instanceof TypeError;
      say(root, unreachable
        ? `Couldn’t reach the TaskNotes service at ${new URL(base).host}. Is it running, and can this browser open that address?`
        : error.message, true);
    } finally {
      row.classList.remove("is-busy");
      box.disabled = false;
    }
  });
})();
