import unittest
from datetime import date

from glance_tasknotes.dates import resolve_timezone
from glance_tasknotes.query import OVERDUE, UNDATED, QueryError, parse_days, parse_query, select

from .support import TODAY, TZ_NAME, sample_vault, write

TZ = resolve_timezone(TZ_NAME)


def titles(rows, group=None):
    return [r.task.title for r in rows if group is None or r.group == group]


class DaySpecs(unittest.TestCase):
    def days(self, *tokens):
        found, overdue, undated = parse_days(list(tokens), TODAY)
        return [d.isoformat() for d in found], overdue, undated

    def test_words_and_offsets(self):
        self.assertEqual(self.days("today"), (["2026-12-21"], False, False))
        self.assertEqual(self.days("tomorrow", "+3"), (["2026-12-22", "2026-12-24"], False, False))
        self.assertEqual(self.days("yesterday", "-2")[0], ["2026-12-19", "2026-12-20"])

    def test_dates_weekdays_and_ranges(self):
        self.assertEqual(self.days("2026-12-24")[0], ["2026-12-24"])
        self.assertEqual(self.days("mon")[0], ["2026-12-21"])  # today is Monday, so "mon" means today
        self.assertEqual(self.days("friday")[0], ["2026-12-25"])
        self.assertEqual(self.days("today..+2")[0], ["2026-12-21", "2026-12-22", "2026-12-23"])
        self.assertEqual(self.days("fri..sun")[0], ["2026-12-25", "2026-12-26", "2026-12-27"])
        self.assertEqual(self.days("wed..fri")[0], ["2026-12-23", "2026-12-24", "2026-12-25"])
        self.assertEqual(self.days("fri..mon")[0], ["2026-12-25", "2026-12-26", "2026-12-27", "2026-12-28"])

    def test_weeks_follow_the_week_start(self):
        monday, _, _ = parse_days(["week"], date(2026, 12, 23), first_day=1)
        sunday, _, _ = parse_days(["week"], date(2026, 12, 23), first_day=0)
        self.assertEqual((monday[0], monday[-1]), (date(2026, 12, 21), date(2026, 12, 27)))
        self.assertEqual((sunday[0], sunday[-1]), (date(2026, 12, 20), date(2026, 12, 26)))
        self.assertEqual(parse_days(["next-week"], TODAY)[0][0], date(2026, 12, 28))

    def test_flags(self):
        self.assertEqual(self.days("overdue", "undated"), ([], True, True))

    def test_mistakes_are_explained(self):
        for bad in ("someday", "2026-13-40", "+x", "2026-12-24..2026-12-20", "today..+200"):
            with self.assertRaises(QueryError, msg=bad):
                parse_days([bad], TODAY)


class Selection(unittest.TestCase):
    def setUp(self):
        self.vault = sample_vault(self)
        self.cfg = self.vault.settings()
        self.tasks = self.vault.tasks()

    def rows(self, **params):
        q = parse_query({k: [v] for k, v in params.items()}, self.cfg, TODAY)
        return select(self.tasks, q, self.cfg, TODAY, TZ)

    def test_vault_scan_follows_taskNotes_rules(self):
        names = {t.title for t in self.tasks}
        self.assertNotIn("Template", names)  # excluded folder
        self.assertNotIn("Meeting notes", names)  # not tagged as a task
        self.assertEqual(len(self.tasks), 10)

    def test_default_view_is_overdue_then_today_in_a_sensible_order(self):
        rows = self.rows()
        self.assertEqual(titles(rows, OVERDUE), ["Pay the electricity bill"])
        self.assertEqual(
            titles(rows, "2026-12-21"),
            ["Water the plants", "Write the quarterly report", "Reply to Sam about the venue",  # timed, by clock
             "Change the air filter", "Weekly review", "Windows line endings",  # untimed
             "Book the dentist"],  # done goes last
        )

    def test_archived_and_templates_never_appear(self):
        self.assertNotIn("Old archived task", titles(self.rows(days="week")))

    def test_row_details(self):
        by = {r.task.title: r for r in self.rows()}
        self.assertTrue(by["Book the dentist"].done)
        self.assertEqual(by["Write the quarterly report"].time, "09:00")
        self.assertEqual(by["Reply to Sam about the venue"].source, "due")
        self.assertEqual(by["Pay the electricity bill"].date, date(2026, 12, 18))
        self.assertEqual(by["Water the plants"].instance, "2026-12-21")
        self.assertEqual(by["Change the air filter"].instance, "")  # completion-anchored: recorded when ticked

    def test_tomorrow(self):
        self.assertEqual(titles(self.rows(days="tomorrow")), ["Water the plants", "Plan the weekend trip"])

    def test_a_range_groups_by_day(self):
        rows = self.rows(days="today..+3", show_completed="false")
        groups = []
        for row in rows:
            if row.group not in groups:
                groups.append(row.group)
        self.assertEqual(groups, ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"])
        self.assertEqual(sum(1 for r in rows if r.task.title == "Water the plants"), 4)
        self.assertEqual(sum(1 for r in rows if r.task.title == "Weekly review"), 2)  # Monday and Thursday

    def test_tags_match_nested_tags_but_not_substrings(self):
        self.assertEqual(
            set(titles(self.rows(tags="work"))),
            {"Write the quarterly report", "Reply to Sam about the venue", "Weekly review", "Windows line endings"})
        self.assertEqual(titles(self.rows(tags="#email")), [])  # "email" is only the tail of work/email
        self.assertEqual(titles(self.rows(tags="work/email")), ["Reply to Sam about the venue"])
        self.assertEqual(titles(self.rows(tags="wor")), [])

    def test_tag_modes_and_exclusions(self):
        both = self.rows(tags="work,home", tags_match="all")
        self.assertEqual(titles(both), [])
        either = set(titles(self.rows(tags="finance,home")))
        self.assertEqual(either, {"Pay the electricity bill", "Water the plants", "Change the air filter"})
        left = set(titles(self.rows(tags="work", exclude_tags="work/email")))
        self.assertNotIn("Reply to Sam about the venue", left)
        self.assertIn("Weekly review", left)

    def test_fields_limit_which_dates_count(self):
        due_only = self.rows(days="today", fields="due")
        self.assertIn("Reply to Sam about the venue", titles(due_only))
        self.assertNotIn("Book the dentist", titles(due_only))  # only has a scheduled date
        with self.assertRaises(QueryError):
            self.rows(fields="soon")

    def test_hiding_completed(self):
        self.assertNotIn("Book the dentist", titles(self.rows(show_completed="false")))

    def test_undated_tasks_are_opt_in(self):
        write(self.vault, "TaskNotes/Tasks/Sort the garage.md", "---\nstatus: open\ntags:\n  - task\n---\n")
        write(self.vault, "TaskNotes/Tasks/Finished chore.md", "---\nstatus: done\ntags:\n  - task\n---\n")
        self.tasks = self.vault.tasks()
        self.assertNotIn("Sort the garage", titles(self.rows()))
        rows = self.rows(days="undated")
        self.assertEqual(titles(rows), ["Sort the garage"])
        self.assertEqual(rows[0].group, UNDATED)

    def test_a_missed_occurrence_shows_once_as_overdue_next_to_todays(self):
        write(self.vault, "TaskNotes/Tasks/Take vitamins.md",
              "---\nstatus: open\nscheduled: 2026-12-18\nrecurrence: FREQ=DAILY\ntags:\n  - task\n---\n")
        self.tasks = self.vault.tasks()
        rows = [r for r in self.rows() if r.task.title == "Take vitamins"]
        self.assertEqual([(r.group, r.instance) for r in rows], [(OVERDUE, "2026-12-18"), ("2026-12-21", "2026-12-21")])

    def test_a_moved_occurrence_shows_on_its_new_day_only(self):
        write(self.vault, "TaskNotes/Tasks/Gym.md",
              "---\nstatus: open\nscheduled: 2026-12-23\nrecurrence: DTSTART:20261214;FREQ=WEEKLY;BYDAY=MO\n"
              "recurrence_original_date: 2026-12-21\ntags:\n  - task\n---\n")
        self.tasks = self.vault.tasks()
        self.assertNotIn("Gym", titles(self.rows(days="today")))
        moved = [r for r in self.rows(days="2026-12-23") if r.task.title == "Gym"]
        self.assertEqual([(r.instance, r.moved) for r in moved], [("2026-12-21", True)])

    def test_unreadable_recurrence_is_shown_as_a_plain_read_only_task(self):
        write(self.vault, "TaskNotes/Tasks/Odd.md",
              "---\nstatus: open\nscheduled: 2026-12-21\nrecurrence: NOT A RULE\ntags:\n  - task\n---\n")
        self.tasks = self.vault.tasks()
        row = [r for r in self.rows() if r.task.title == "Odd"][0]
        self.assertTrue(row.task.locked)

    def test_occurrence_notes_hide_their_series_own_row_for_that_date(self):
        write(self.vault, "TaskNotes/Tasks/Standup.md",
              "---\nstatus: open\nscheduled: 2026-12-21\nrecurrence: DTSTART:20261201;FREQ=DAILY\n"
              "occurrence_materialization: rolling\ntags:\n  - task\n---\n")
        write(self.vault, "TaskNotes/Tasks/Standup 2026-12-21.md",
              "---\nstatus: open\nscheduled: 2026-12-21\nrecurrence_parent: \"[[Standup]]\"\n"
              "occurrence_date: 2026-12-21\ntags:\n  - task\n---\n")
        self.tasks = self.vault.tasks()
        found = [r for r in self.rows() if r.task.title.startswith("Standup")]
        self.assertEqual([r.task.path.rsplit("/", 1)[-1] for r in found], ["Standup 2026-12-21.md"])
        self.assertTrue(found[0].task.locked)

    def test_limit_is_validated(self):
        with self.assertRaises(QueryError):
            self.rows(limit="lots")


if __name__ == "__main__":
    unittest.main()
