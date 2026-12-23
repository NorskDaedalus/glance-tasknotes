# glance-tasknotes

A [Glance](https://github.com/glanceapp/glance) widget that shows your [TaskNotes](https://github.com/callumalpass/tasknotes) tasks for the days and tags you choose, and lets you **tick them off from the dashboard**. Ticking edits the task's note in your Obsidian vault, exactly the way TaskNotes would.

![The widget in a dark Glance dashboard](docs/dashboard-dark.png)

- **Point it at a vault folder.** It reads the notes directly, so Obsidian doesn't have to be running (handy when the vault is synced to a home server).
- **It reads TaskNotes' own settings** from the vault: your task tag, custom statuses, priorities, renamed fields, excluded folders and time zone are all respected.
- **Days and tags are options on each widget**, so you can have a "Today" widget, a "Work, next 3 days" widget and a "This week" widget side by side.
- **Repeating tasks work.** Ticking one occurrence records it in `complete_instances` and moves `scheduled` to the next date, using TaskNotes' own rules (checked against TaskNotes' code on more than 300,000 scenarios).
- **Safe edits.** Only the properties that must change are touched; comments, key order, line endings and the note body stay byte-for-byte as they were.

Tested with Glance 0.8.8, TaskNotes 5.2.0 and Python 3.12 (the code is written for Python 3.9+).

---

## How it fits together

```
 your vault (a folder)  <-- reads and edits --  glance-tasknotes  <-- fetches widget HTML --  Glance (server)
                                                      ^
                                                      '-- your browser loads one script from here,
                                                          and sends a request when you tick a box
```

Glance inserts widget HTML into the page without running scripts inside it, so the checkboxes need one small script loaded through Glance's `document.head` option. That's the only part of the setup that isn't just "add a widget".

## Quick start

You need the vault as a folder on the machine that runs the service (a synced copy is fine) and a Glance instance.

### Option A: Docker Compose

```bash
echo "TASKNOTES_GLANCE_KEY=$(openssl rand -hex 16)" > .env
$EDITOR docker-compose.yml      # vault path, your user id (run `id`), time zone
mkdir -p config && cp glance.example.yml config/glance.yml
$EDITOR config/glance.yml       # replace YOUR-SERVER with the address you use to open Glance
docker compose up -d
```

The service must run as the user that owns the vault (`user: "1000:1000"` in the compose file); otherwise ticking a task fails with "permission denied", or leaves root-owned notes behind.

### Option B: plain Python

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install .                    # or: pip install -r requirements.txt && python -m glance_tasknotes ...
glance-tasknotes --vault ~/Documents/MyVault --check     # prints what it found; nothing is changed
glance-tasknotes --vault ~/Documents/MyVault             # serves on http://127.0.0.1:8787
```

On `127.0.0.1` no access key is needed. To listen on a network address, give it a key (below); it refuses to start without one.

Want to try it without your real notes? `python tools/make_sample_vault.py ./sample-vault` creates a vault of example tasks with dates relative to today.

### Connect Glance

Add two things to `glance.yml` (see [`glance.example.yml`](glance.example.yml)):

```yaml
document:
  head: |
    <script src="http://YOUR-SERVER:8787/glance-tasknotes.js" defer></script>

pages:
  - name: Home
    columns:
      - size: small
        widgets:
          - type: extension
            title: Today
            url: http://tasknotes-glance:8787/widget
            cache: 1s
            allow-potentially-dangerous-html: true
            headers:
              Authorization: Bearer ${TASKNOTES_GLANCE_KEY}
            parameters:
              days: overdue,today
              tags: work
```

Two addresses, and they are different on purpose:

| | Opened by | Example |
|---|---|---|
| `document.head` script | **your browser** | `http://192.168.1.20:8787/...` or `https://tasks.example.com/...` |
| widget `url` | **Glance's server** | `http://tasknotes-glance:8787/widget` (Docker service name) |

Everything else about the widget is the standard Glance `extension` widget. Three lines matter:

- `cache: 1s` makes Glance re-read your vault on every page load. Without it Glance keeps the widget for 30 minutes and a reload would show ticked tasks as open again. (One second is Glance's shortest setting, so a reload within a second of the previous one can still show the old state.)
- `allow-potentially-dangerous-html: true` is required for any widget that returns HTML. The service escapes everything that comes from your notes.
- `headers` sends the access key. Glance substitutes `${TASKNOTES_GLANCE_KEY}` from its own environment.

If Glance is served over **HTTPS**, serve the service over HTTPS too (for example behind the same reverse proxy at `https://glance.example.com/tasks/`), because browsers block an HTTP script on an HTTPS page. The script finds the service from its own address, so the proxy path works with no extra setting.

## Widget options

These go under `parameters:` on each widget. Every one is optional.

| Option | Default | What it does |
|---|---|---|
| `days` | `overdue,today` | Which days to show. See below. |
| `tags` | *(all)* | Only tasks with at least one of these tags. `work` also matches nested tags like `work/email`, but not `homework`. |
| `tags_match` | `any` | `all` requires every tag in `tags`. |
| `exclude_tags` | | Hide tasks with any of these tags. |
| `fields` | `scheduled,due` | Which date properties put a task on a day. Use `due` for deadlines only. Repeating tasks always follow their recurrence rule. |
| `show_completed` | `true` | Keep finished tasks visible (struck through, last in their day) so you can untick a mistake. |
| `limit` | `40` | Most rows to show; the rest are summarised as "+N more". |
| `title` | `Tasks` | Widget title (a `title:` on the widget itself wins). |
| `meta` | `tags,projects` | Extra details under each title: any of `tags`, `projects`, `contexts`, or `none`. |
| `hour_cycle` | `24h` | `12h` shows 9:00 AM instead of 09:00. |
| `group` | `day` | `none` removes the day headings. |

### Writing `days`

Mix and match, separated by commas (or write a YAML list).

| Write | Meaning |
|---|---|
| `today`, `tomorrow`, `yesterday` | |
| `+3`, `-2` | that many days from today |
| `"2026-12-24"` | a date, **in quotes** |
| `fri`, `friday` | the next Friday (today, if it's Friday) |
| `today..+6`, `mon..fri`, `"2026-12-24".."2026-12-28"` | a range; a weekday at the end of a range is counted from its start |
| `week`, `next-week` | the calendar week (starts on the day set in TaskNotes' calendar settings, Monday by default) |
| `overdue` | unfinished tasks whose date has passed, in a group at the top |
| `undated` | unfinished tasks with no scheduled or due date |

A task appears once, under the first of its dates that matches. Quote dates in YAML: Glance refuses to start when it finds an unquoted `2026-12-24` among `parameters` (it turns it into a timestamp).

## What happens when you tick a box

The service performs the same edit TaskNotes would, then your checkbox is final. Untick to undo.

**A normal task**

- `status` becomes your first "completed" status (`done` by default) and `completedDate` is set to today.
- Unticking puts back the status it had before (while the page is open), or TaskNotes' default status (`open`) after a reload, and removes `completedDate`.
- `dateModified` is updated in both cases.

**A repeating task** (`recurrence` set)

- The occurrence's date is added to `complete_instances`, and `scheduled` (and `due`, with the same offset logic TaskNotes uses) moves to the next occurrence. "Done. Next: Dec 28." appears under the list.
- `DTSTART` is written into the rule the first time, so the series stays anchored. Series that restart from the day you finish (`recurrence_anchor: completion`) restart from today.
- An occurrence you moved to another day in TaskNotes shows on its new day and is recorded against its original one. Finite series (`COUNT`/`UNTIL`) become completed after their last occurrence, and "reset status after each occurrence" is honoured.
- Unticking removes the date from `complete_instances` and recalculates `scheduled`.

**How the note is protected**

- Only the named properties are rewritten. Comments, the order of properties, quoting, CRLF line endings, a byte-order mark and the whole body are untouched.
- Every edit is re-parsed before it is saved; if any other property would differ, nothing is written and you see a message instead.
- The file is replaced atomically, keeping its permissions, and not at all if Obsidian (or a sync tool) changed it in the meantime; the click is retried and then reported.
- If you tick on a page that is out of date, the request states the result you wanted ("done"), so it can't flip a task the wrong way.

## Service settings

Command-line flags or environment variables (the Docker image uses the variables).

| Flag | Variable | Default | |
|---|---|---|---|
| `--vault` | `TASKNOTES_GLANCE_VAULT` | | Path to the vault: the folder that contains `.obsidian`. |
| `--host` | `TASKNOTES_GLANCE_HOST` | `127.0.0.1` | Address to listen on (`0.0.0.0` in the image). |
| `--port` | `TASKNOTES_GLANCE_PORT` | `8787` | |
| `--key` | `TASKNOTES_GLANCE_KEY` | | Access key Glance must send. Required unless listening on localhost. |
| `--timezone` | `TASKNOTES_GLANCE_TIMEZONE` | | Time zone that decides what "today" is. Defaults to the vault's own (TaskNotes' `vaultTimeZone` or `mdbase.yaml`), then `TZ`, then the machine's. |
| `--vault-name` | `TASKNOTES_GLANCE_VAULT_NAME` | folder name | Only if Obsidian knows the vault by another name; used for the "open in Obsidian" links. |
| `--no-auth` | `TASKNOTES_GLANCE_NO_AUTH=1` | | Allow a network address without a key. Only for fully trusted networks. |
| `--check` | | | Print what was found (settings, statuses, tasks, today's date) and exit. |

Clicking a task's title opens its note in Obsidian (an `obsidian://` link).

## Security

The service can edit your notes, so it is cautious by default:

- It listens on `127.0.0.1` unless told otherwise and **refuses to listen on a network address without an access key**. With the key, other devices can't read your tasks; Glance sends it in an `Authorization` header.
- Every checkbox carries a signature for exactly its note and date. Another website open in your browser can't tick anything, because it can't read the widget to obtain a signature (the widget endpoint sends no CORS headers). The ticking endpoint only accepts signed requests.
- Without a key (localhost only) the service also insists on a local `Host` name, which blocks DNS-rebinding tricks.
- Note paths are checked: nothing outside the vault, nothing in hidden folders such as `.obsidian`, only `.md` files that are still tasks.
- Task text is HTML-escaped; priority colours are validated before they reach a style attribute.

It doesn't do TLS or user accounts. Don't put the port on the internet; reach it through your VPN or a reverse proxy that handles that.

## Limits

- **Edits happen on the files, not inside Obsidian.** TaskNotes' views refresh when Obsidian notices the change, but things TaskNotes does only when you complete a task *in the app* don't run: webhook notifications, its auto-archive timer and Google Calendar sync.
- **Read-only here (checkbox disabled, hover for the reason):** occurrence notes TaskNotes keeps as separate files for a repeating series, repeating tasks synced with Google Calendar, and repeating tasks whose rule can't be read.
- **A task with a running timer can't be ticked** from here: stop the timer in Obsidian first, as completing would otherwise leave it running.
- Notes must be UTF-8 and under 5 MB; hidden folders (`.something`) and TaskNotes' excluded folders are skipped, like in Obsidian.
- The page doesn't poll. Reload to see changes made in Obsidian.
- Sync: if the vault reaches the server through Syncthing or similar, a tick edits the server's copy and syncs back like any other edit. Avoid ticking and editing the same note at the same moment on two devices.

## Troubleshooting

| What you see | What to do |
|---|---|
| "Checkboxes are switched off…" and greyed boxes | The browser isn't loading the script. Check the `document.head` address from your own device: `http://YOUR-SERVER:8787/glance-tasknotes.js` should show JavaScript. Behind HTTPS it must be HTTPS. |
| "Couldn't reach the TaskNotes service at …" | The script loaded, but the browser can't reach the service for the click. Same address as above; check firewalls and the port mapping. |
| "I can't write to that note (permission denied)" | Run the service as the vault's owner (`user:` in Compose) and mount the vault read-write. |
| "I can't read your vault" | The path isn't the vault's root, or the volume isn't mounted. `glance-tasknotes --vault … --check` says what it sees. |
| "No TaskNotes tasks found" | The vault has no `.obsidian/plugins/tasknotes/data.json` and no notes tagged `#task`. Check the path and the task tag in TaskNotes' settings. |
| Wrong "today", or tasks on the wrong day | Set `TASKNOTES_GLANCE_TIMEZONE` (or `TZ`), or the vault time zone in TaskNotes. |
| Ticked tasks come back after reloading | Missing `cache: 1s` on the Glance widget. |
| Glance won't start: "invalid query parameter value type: time.Time" | Quote the date in `days`: `days: "2026-12-24"`. |
| "Not authorised" | The `Authorization` header in the widget doesn't match `TASKNOTES_GLANCE_KEY`; check that Glance has that variable in its environment. |
| "Check this widget's options" | A value in `parameters` isn't understood; the message names it. |
| A task is missing | Is it tagged as a task, outside the excluded folders, archived (hidden), or dated outside the days you asked for? `--check` counts them. |

## Development

```bash
python -m unittest                      # the whole suite; no network needed
python tools/make_sample_vault.py /tmp/vault
python -m glance_tasknotes --vault /tmp/vault --check
```

`glance_tasknotes/` is small: `frontmatter.py` (safe edits), `settings.py` and `tasks.py` (TaskNotes' rules), `recurrence.py` (repeating tasks), `query.py` (days and tags), `actions.py` (ticking), `render.py` and `server.py` (the widget), `static/glance-tasknotes.js` (clicks).

The repeating-task logic is a port of TaskNotes' planner, and `tests/fixtures/tasknotes_plan_golden.json` holds answers produced by TaskNotes' real code. After a TaskNotes update, regenerate it as described in [`tests/tools/README.md`](tests/tools/README.md) to see whether anything changed. `tests/e2e_glance.py` drives a real Glance and a headless browser (needs a Glance binary and Playwright).

MIT licence.
