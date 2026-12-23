import os
import stat
import tempfile
import unittest
from unittest import mock

from glance_tasknotes import frontmatter as fm

NOTE = """---
title: Water plants   # keep this comment
status: open
tags:
  - task
  - home
priority: normal
scheduled: 2026-12-21T09:00
description: |
  First line

  Second line
---

Body text
- [ ] a checkbox in the body
"""


class Editing(unittest.TestCase):
    def test_only_the_named_properties_change(self):
        out = fm.edit(NOTE, {"status": "done", "completedDate": "2026-12-21"})
        expected = NOTE.replace("status: open", "status: done").replace(
            "---\n\nBody", "completedDate: 2026-12-21\n---\n\nBody")
        self.assertEqual(out, expected)

    def test_comments_order_and_body_survive(self):
        out = fm.edit(NOTE, {"priority": "high"})
        self.assertIn("title: Water plants   # keep this comment", out)
        self.assertTrue(out.endswith("Body text\n- [ ] a checkbox in the body\n"))
        self.assertEqual(fm.parse(out)["description"], "First line\n\nSecond line\n")

    def test_multiline_value_next_to_an_edit_is_not_damaged(self):
        out = fm.edit(NOTE, {"scheduled": "2026-12-22T09:00"})
        self.assertEqual(fm.parse(out)["description"], "First line\n\nSecond line\n")
        self.assertIn("scheduled: 2026-12-22T09:00\ndescription: |", out)

    def test_lists_are_replaced_whole(self):
        out = fm.edit(NOTE, {"tags": ["task", "work"]})
        self.assertIn("tags:\n  - task\n  - work\npriority: normal", out)

    def test_replace_empty_list_and_inline_list(self):
        for original in ("complete_instances: []", "complete_instances: [2026-12-14]",
                         "complete_instances:\n- 2026-12-14"):
            text = f"---\nstatus: open\n{original}\ntags: [task]\n---\n"
            out = fm.edit(text, {"complete_instances": ["2026-12-14", "2026-12-21"]})
            self.assertEqual(fm.parse(out)["complete_instances"], ["2026-12-14", "2026-12-21"], original)
            self.assertEqual(fm.parse(out)["tags"], ["task"])

    def test_delete_removes_the_whole_block(self):
        out = fm.edit(NOTE, {}, deletes=["tags"])
        self.assertNotIn("home", out)
        self.assertIn("status: open\npriority: normal", out)

    def test_missing_keys_are_appended(self):
        out = fm.edit("---\nstatus: open\n---\n", {"dateModified": "2026-12-21T12:00:00.000-05:00"})
        self.assertEqual(out, "---\nstatus: open\ndateModified: 2026-12-21T12:00:00.000-05:00\n---\n")

    def test_crlf_files_stay_crlf(self):
        text = NOTE.replace("\n", "\r\n")
        out = fm.edit(text, {"status": "done", "completedDate": "2026-12-21"})
        self.assertNotIn("\n", out.replace("\r\n", ""))
        self.assertIn("completedDate: 2026-12-21\r\n---", out)

    def test_byte_order_mark_is_kept(self):
        out = fm.edit("\ufeff---\nstatus: open\n---\nbody", {"status": "done"})
        self.assertTrue(out.startswith("\ufeff---\nstatus: done"))

    def test_quoted_keys_and_values_elsewhere_are_untouched(self):
        text = '---\n"Due Date": \'2026-12-24\'\nstatus: "open"\n---\n'
        out = fm.edit(text, {"status": "done"})
        self.assertEqual(out, '---\n"Due Date": \'2026-12-24\'\nstatus: done\n---\n')

    def test_the_status_true_is_a_boolean_and_odd_strings_are_quoted(self):
        self.assertEqual(fm.scalar(True), "true")
        self.assertEqual(fm.scalar("No"), '"No"')
        self.assertEqual(fm.scalar("done"), "done")
        self.assertEqual(fm.scalar("in-progress"), "in-progress")
        self.assertEqual(fm.scalar("完了"), '"完了"')
        self.assertEqual(fm.scalar("a: b"), '"a: b"')
        self.assertEqual(fm.scalar("2026-12-21T09:00"), "2026-12-21T09:00")
        self.assertEqual(fm.scalar("DTSTART:20261221;FREQ=DAILY"), "DTSTART:20261221;FREQ=DAILY")
        self.assertEqual(fm.scalar("123"), '"123"')

    def test_values_round_trip_through_yaml(self):
        for value in ("done", "No", "a: b", "# not a comment", "it's", 'say "hi"', "完了", "true", "null", "1.5", "- x"):
            out = fm.edit("---\nstatus: open\n---\n", {"status": value})
            self.assertEqual(fm.parse(out)["status"], value, value)


class Refusals(unittest.TestCase):
    def test_no_frontmatter(self):
        with self.assertRaises(fm.FrontmatterError):
            fm.edit("just text", {"a": "b"})

    def test_invalid_yaml(self):
        with self.assertRaises(fm.FrontmatterError):
            fm.edit("---\nstatus: [open\n---\n", {"status": "done"})

    def test_duplicate_keys(self):
        with self.assertRaises(fm.FrontmatterError):
            fm.edit("---\nstatus: open\nstatus: done\n---\n", {"status": "done"})

    def test_a_bad_edit_is_caught_by_the_safety_net(self):
        with mock.patch.object(fm, "_render", return_value=["status: [broken\n"]):
            with self.assertRaises(fm.FrontmatterError):
                fm.edit("---\nstatus: open\n---\n", {"status": "done"})

    def test_an_edit_that_would_change_other_properties_is_refused(self):
        real = fm._blocks

        def too_greedy(lines):  # pretend the status block swallows the next property
            blocks = real(lines)
            blocks[0].end = blocks[1].end
            return blocks

        with mock.patch.object(fm, "_blocks", too_greedy):
            with self.assertRaises(fm.FrontmatterError):
                fm.edit("---\nstatus: open\npriority: high\n---\n", {"status": "done"})


def slurp(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class Writing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "note.md")
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("---\nstatus: open\n---\nbody\n")
        os.chmod(self.path, 0o640)

    def test_replaces_atomically_and_keeps_permissions(self):
        text, raw, info = fm.read_file(self.path)
        fm.write_file(self.path, text.replace("open", "done"), raw, info)
        self.assertEqual(slurp(self.path), "---\nstatus: done\n---\nbody\n")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o640)
        self.assertEqual(os.listdir(self.dir), ["note.md"])  # no temp files left behind

    def test_refuses_to_overwrite_a_note_that_changed_meanwhile(self):
        text, raw, info = fm.read_file(self.path)
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("---\nstatus: open\n---\nbody typed in Obsidian\n")
        with self.assertRaises(fm.ConflictError):
            fm.write_file(self.path, text.replace("open", "done"), raw, info)
        self.assertIn("typed in Obsidian", slurp(self.path))
        self.assertEqual(os.listdir(self.dir), ["note.md"])


if __name__ == "__main__":
    unittest.main()
