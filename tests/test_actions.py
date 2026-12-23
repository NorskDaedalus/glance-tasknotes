import difflib
import os
import unittest
from unittest import mock

from glance_tasknotes import actions, frontmatter
from glance_tasknotes.actions import ActionError, set_done

from .support import STAMP, frozen, read, sample_vault, write

TASKS = "TaskNotes/Tasks/"
STAMP_LINE = f"dateModified: {STAMP}"


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def changes(before, after):
    """The lines that differ between two versions of a note, as sorted '-old' / '+new' strings."""
    out = [line[0] + line[2:] for line in difflib.ndiff(before.splitlines(), after.splitlines()) if line[:2] in ("- ", "+ ")]
    return sorted(out)


class PlainTasks(unittest.TestCase):
    def setUp(self):
        self.vault = sample_vault(self)
        self.rel = TASKS + "Write the quarterly report.md"
        self.before = read(self.vault, self.rel)
        self.old_stamp = next(l for l in self.before.splitlines() if l.startswith("dateModified:"))

    def test_ticking_matches_what_tasknotes_writes(self):
        with frozen():
            result = set_done(self.vault, self.rel, "", True)
        self.assertEqual(result, {"ok": True, "done": True, "noop": False, "status": "done", "previous_status": "in-progress"})
        self.assertEqual(changes(self.before, read(self.vault, self.rel)), sorted([
            "-status: in-progress", "+status: done", "-" + self.old_stamp, "+" + STAMP_LINE,
            "+completedDate: 2026-12-21"]))

    def test_unticking_can_restore_the_previous_status(self):
        with frozen():
            set_done(self.vault, self.rel, "", True)
            result = set_done(self.vault, self.rel, "", False, restore="in-progress")
        self.assertEqual(result["status"], "in-progress")
        self.assertEqual(read(self.vault, self.rel), self.before.replace(self.old_stamp, STAMP_LINE))

    def test_unticking_otherwise_uses_the_default_status_and_ignores_nonsense(self):
        for restore in (None, "done", "no-such-status"):
            with frozen():
                set_done(self.vault, self.rel, "", True)
                result = set_done(self.vault, self.rel, "", False, restore=restore)
            self.assertEqual(result["status"], "open", restore)
        self.assertIn("status: open", read(self.vault, self.rel))
        self.assertNotIn("completedDate", read(self.vault, self.rel))

    def test_asking_for_the_state_it_already_has_changes_nothing(self):
        with frozen():
            set_done(self.vault, self.rel, "", True)
            path = os.path.join(self.vault.root, self.rel)
            snapshot = lambda: (read_bytes(path), os.stat(path).st_mtime_ns)  # noqa: E731
            before = snapshot()
            again = set_done(self.vault, self.rel, "", True)
        self.assertTrue(again["noop"])
        self.assertEqual(snapshot(), before)

    def test_a_note_without_a_status_gets_one(self):
        write(self.vault, TASKS + "Bare.md", "---\ntags:\n  - task\nscheduled: 2026-12-21\n---\nBody\n")
        with frozen():
            set_done(self.vault, TASKS + "Bare.md", "", True)
        props = frontmatter.parse(read(self.vault, TASKS + "Bare.md"))
        self.assertEqual((props["status"], props["completedDate"]), ("done", "2026-12-21"))
        self.assertTrue(read(self.vault, TASKS + "Bare.md").endswith("---\nBody\n"))

    def test_windows_line_endings_are_kept(self):
        rel = TASKS + "Windows line endings.md"
        with frozen():
            set_done(self.vault, rel, "", True)
        text = read(self.vault, rel)
        self.assertIn("status: done\r\n", text)
        self.assertEqual(text.count("\n"), text.count("\r\n"))
        self.assertTrue(text.endswith("Created on a machine that writes CRLF.\r\n"))

    def test_status_names_that_look_like_booleans_are_written_as_booleans(self):
        self.assertIs(actions._coerce("true"), True)
        self.assertEqual(actions._coerce("done"), "done")


class RecurringTasks(unittest.TestCase):
    def setUp(self):
        self.vault = sample_vault(self)

    def test_daily_task_advances_to_tomorrow_and_can_be_undone(self):
        rel = TASKS + "Water the plants.md"
        before = read(self.vault, rel)
        old_stamp = next(l for l in before.splitlines() if l.startswith("dateModified:")) if "dateModified:" in before else None
        with frozen():
            result = set_done(self.vault, rel, "2026-12-21", True)
        after = read(self.vault, rel)
        self.assertEqual(result["next"], "2026-12-22")
        self.assertEqual(changes(before, after), sorted([
            "-scheduled: 2026-12-21T08:00", "+scheduled: 2026-12-22T08:00",
            "-recurrence: FREQ=DAILY;INTERVAL=1", "+recurrence: DTSTART:20261221T080000Z;FREQ=DAILY;INTERVAL=1",
            "+complete_instances:", "+  - 2026-12-21", "+" + STAMP_LINE] + (["-" + old_stamp] if old_stamp else [])))

        with frozen():
            set_done(self.vault, rel, "2026-12-21", False)
        undone = frontmatter.parse(read(self.vault, rel))
        self.assertEqual(undone["complete_instances"], [])
        self.assertEqual(undone["scheduled"], "2026-12-21T08:00")

    def test_weekly_task_with_an_existing_empty_list_and_a_comment(self):
        rel = TASKS + "Weekly review.md"
        with frozen():
            set_done(self.vault, rel, "2026-12-21", True)
        text, props = read(self.vault, rel), frontmatter.parse(read(self.vault, rel))
        self.assertIn("# runs twice a week", text)
        self.assertEqual(props["complete_instances"], ["2026-12-21"])
        self.assertEqual(props["scheduled"], "2026-12-24")
        self.assertEqual(props["recurrence"], "DTSTART:20261221;FREQ=WEEKLY;BYDAY=MO,TH")
        self.assertEqual(props["status"], "open")

    def test_completion_anchored_task_restarts_from_the_day_you_finish(self):
        rel = TASKS + "Change the air filter.md"
        with frozen():
            result = set_done(self.vault, rel, "", True)  # the page doesn't know which day: the service uses today
        props = frontmatter.parse(read(self.vault, rel))
        self.assertEqual(result["instance"], "2026-12-21")
        self.assertEqual(props["complete_instances"], ["2026-09-22", "2026-12-21"])
        self.assertEqual(props["recurrence"], "DTSTART:20261221;FREQ=MONTHLY;INTERVAL=3")
        self.assertEqual(props["scheduled"], "2027-03-21")

    def test_an_occurrence_that_does_not_exist_is_refused(self):
        write(self.vault, TASKS + "Twice.md",
              "---\nstatus: open\nscheduled: 2026-12-22\nrecurrence: DTSTART:20261220;FREQ=DAILY;COUNT=2\n"
              "complete_instances:\n  - 2026-12-20\n  - 2026-12-21\ntags:\n  - task\n---\n")
        with frozen(), self.assertRaises(ActionError) as caught:
            set_done(self.vault, TASKS + "Twice.md", "2027-01-05", True)
        self.assertEqual(caught.exception.status, 409)

    def test_the_last_occurrence_of_a_finite_series_completes_the_task(self):
        write(self.vault, TASKS + "Twice.md",
              "---\nstatus: open\nscheduled: 2026-12-21\nrecurrence: DTSTART:20261220;FREQ=DAILY;COUNT=2\n"
              "complete_instances:\n  - 2026-12-20\ntags:\n  - task\n---\n")
        with frozen():
            set_done(self.vault, TASKS + "Twice.md", "2026-12-21", True)
        self.assertEqual(frontmatter.parse(read(self.vault, TASKS + "Twice.md"))["status"], "done")

    def test_a_missing_instance_is_a_stale_page(self):
        with frozen(), self.assertRaises(ActionError) as caught:
            set_done(self.vault, TASKS + "Weekly review.md", "", False)
        self.assertEqual(caught.exception.status, 409)


class Refusals(unittest.TestCase):
    def setUp(self):
        self.vault = sample_vault(self)

    def refused(self, rel, status, done=True, instance=""):
        with frozen(), self.assertRaises(ActionError) as caught:
            set_done(self.vault, rel, instance, done)
        self.assertEqual(caught.exception.status, status, caught.exception.message)
        return caught.exception.message

    def test_paths_outside_tasks_are_never_touched(self):
        for rel in ("../outside.md", "/etc/passwd", "TaskNotes/../../outside.md", ".obsidian/plugins/tasknotes/data.json",
                    "Notes/Meeting notes.md", "TaskNotes/Tasks/Nope.md", "", "a\\b.md"):
            self.refused(rel, 404)

    def test_notes_kept_as_separate_occurrences_are_read_only(self):
        write(self.vault, TASKS + "Child.md",
              "---\nstatus: open\nscheduled: 2026-12-21\nrecurrence_parent: \"[[Parent]]\"\n"
              "occurrence_date: 2026-12-21\ntags:\n  - task\n---\n")
        self.assertIn("Obsidian", self.refused(TASKS + "Child.md", 409))

    def test_google_synced_repeating_tasks_are_read_only(self):
        write(self.vault, TASKS + "Synced.md",
              "---\nstatus: open\nscheduled: 2026-12-21\nrecurrence: FREQ=DAILY\ngoogleCalendarEventId: abc\ntags:\n  - task\n---\n")
        self.assertIn("Google", self.refused(TASKS + "Synced.md", 409, instance="2026-12-21"))

    def test_a_running_timer_blocks_ticking(self):
        write(self.vault, TASKS + "Timed.md",
              "---\nstatus: in-progress\nscheduled: 2026-12-21\ntimeEntries:\n  - startTime: 2026-12-21T09:00:00.000-05:00\n"
              "tags:\n  - task\n---\n")
        self.assertIn("timer", self.refused(TASKS + "Timed.md", 409))

    def test_a_note_that_is_no_longer_a_task(self):
        write(self.vault, TASKS + "Demoted.md", "---\nstatus: open\ntags:\n  - other\n---\n")
        self.refused(TASKS + "Demoted.md", 404)

    def test_notes_with_broken_yaml_are_left_alone(self):
        write(self.vault, TASKS + "Broken.md", "---\nstatus: [open\ntags:\n  - task\n---\n")
        self.refused(TASKS + "Broken.md", 404)


class Concurrency(unittest.TestCase):
    def setUp(self):
        self.vault = sample_vault(self)
        self.rel = TASKS + "Write the quarterly report.md"

    def test_a_clash_with_obsidian_is_retried(self):
        real = frontmatter.write_file
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise frontmatter.ConflictError("changed")
            return real(*args, **kwargs)

        with frozen(), mock.patch.object(frontmatter, "write_file", flaky):
            set_done(self.vault, self.rel, "", True)
        self.assertEqual(len(calls), 2)
        self.assertIn("status: done", read(self.vault, self.rel))

    def test_it_gives_up_politely_after_three_clashes(self):
        before = read(self.vault, self.rel)
        with frozen(), mock.patch.object(frontmatter, "write_file", side_effect=frontmatter.ConflictError("x")):
            with self.assertRaises(ActionError) as caught:
                set_done(self.vault, self.rel, "", True)
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(read(self.vault, self.rel), before)


if __name__ == "__main__":
    unittest.main()
