#!/usr/bin/env python3
"""Create a small Obsidian vault full of TaskNotes tasks, with dates relative to today.

    python tools/make_sample_vault.py ./sample-vault --timezone Europe/Berlin

Use it to try the widget without pointing it at your real notes.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from glance_tasknotes.dates import resolve_timezone  # noqa: E402

SETTINGS = {
    "taskTag": "task",
    "taskIdentificationMethod": "tag",
    "excludedFolders": "Templates",
    "defaultTaskStatus": "open",
    "defaultTaskPriority": "normal",
    "resetRecurringStatusAfterOccurrence": True,
    "maintainDueDateOffsetInRecurring": False,
    "customStatuses": [
        {"id": "none", "value": "none", "label": "None", "color": "#cccccc", "isCompleted": False, "order": 0},
        {"id": "open", "value": "open", "label": "Open", "color": "#808080", "isCompleted": False, "order": 1},
        {"id": "in-progress", "value": "in-progress", "label": "In progress", "color": "#0066cc", "isCompleted": False, "order": 2},
        {"id": "done", "value": "done", "label": "Done", "color": "#00aa00", "isCompleted": True, "order": 3, "nextStatus": "open"},
    ],
    "customPriorities": [
        {"id": "none", "value": "none", "label": "None", "color": "#cccccc", "weight": 0},
        {"id": "low", "value": "low", "label": "Low", "color": "#00aa00", "weight": 1},
        {"id": "normal", "value": "normal", "label": "Normal", "color": "#ffaa00", "weight": 2},
        {"id": "high", "value": "high", "label": "High", "color": "#ff0000", "weight": 3},
    ],
}


def note(folder, name, front, body="", newline="\n"):
    os.makedirs(folder, exist_ok=True)
    text = "---" + newline + newline.join(front) + newline + "---" + newline + (newline + body + newline if body else "")
    with open(os.path.join(folder, name + ".md"), "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def build(root, now):
    """Write the sample vault under ``root`` with every date relative to ``now`` (a datetime)."""
    d = lambda n: (now + timedelta(days=n)).strftime("%Y-%m-%d")  # noqa: E731
    tasks = os.path.join(root, "TaskNotes", "Tasks")
    plugin = os.path.join(root, ".obsidian", "plugins", "tasknotes")
    os.makedirs(plugin, exist_ok=True)
    with open(os.path.join(plugin, "data.json"), "w") as handle:
        json.dump(SETTINGS, handle, indent=2)
    stamp = now.isoformat(timespec="milliseconds")

    note(tasks, "Write the quarterly report", [
        "title: Write the quarterly report", "status: in-progress", "priority: high", f"scheduled: {d(0)}T09:00",
        f"due: {d(2)}", "tags:", "  - task", "  - work", "projects:", '  - "[[Q4 planning]]"',
        f"dateCreated: {stamp}", f"dateModified: {stamp}"])
    note(tasks, "Reply to Sam about the venue", [
        "title: Reply to Sam about the venue", "status: open", "priority: normal", f"due: {d(0)}T17:00",
        "tags:", "  - task", "  - work/email", f"dateCreated: {stamp}"])
    note(tasks, "Pay the electricity bill", [
        "title: Pay the electricity bill", "status: open", "priority: high", f"due: {d(-3)}",
        "tags:", "  - task", "  - finance", f"dateCreated: {stamp}"])
    note(tasks, "Book the dentist", [
        "title: Book the dentist", "status: done", f"scheduled: {d(0)}", f"completedDate: {d(0)}",
        "tags:", "  - task", "  - personal", f"dateCreated: {stamp}"])
    note(tasks, "Plan the weekend trip", [
        "title: Plan the weekend trip", "status: open", "priority: low", f"scheduled: {d(1)}",
        "tags:", "  - task", "  - personal", "projects:", '  - "[[Trips]]"', f"dateCreated: {stamp}"])
    note(tasks, "Water the plants", [
        "title: Water the plants", "status: open", f"scheduled: {d(0)}T08:00", "recurrence: FREQ=DAILY;INTERVAL=1",
        "recurrence_anchor: scheduled", "tags:", "  - task", "  - home", f"dateCreated: {d(-10)}T08:00:00.000+00:00"])
    codes = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
    twice = f"{codes[now.weekday()]},{codes[(now.weekday() + 3) % 7]}"  # today and three days later
    note(tasks, "Weekly review", [
        "title: Weekly review", "status: open", "# runs twice a week", f"scheduled: {d(0)}",
        f"recurrence: FREQ=WEEKLY;BYDAY={twice}", "recurrence_anchor: scheduled", "complete_instances: []",
        "tags:", "  - task", "  - work", f"dateCreated: {d(-30)}T08:00:00.000+00:00"])
    note(tasks, "Change the air filter", [
        "title: Change the air filter", "status: open", f"scheduled: {d(0)}", "recurrence: FREQ=MONTHLY;INTERVAL=3",
        "recurrence_anchor: completion", "complete_instances:", f"  - {d(-90)}", "tags:", "  - task", "  - home",
        f"dateCreated: {d(-200)}T08:00:00.000+00:00"])
    note(tasks, "Windows line endings", [
        "title: Windows line endings", "status: open", f"scheduled: {d(0)}", "tags:", "  - task", "  - work"],
        body="Created on a machine that writes CRLF.", newline="\r\n")
    note(tasks, "Old archived task", [
        "title: Old archived task", "status: open", f"scheduled: {d(0)}", "tags:", "  - task", "  - archived"])
    note(os.path.join(root, "Templates"), "Task template", [
        "title: Template", "status: open", f"scheduled: {d(0)}", "tags:", "  - task"])
    note(os.path.join(root, "Notes"), "Meeting notes", ["title: Meeting notes", "tags:", "  - meeting"],
         body="Not a task, just a note.")
    return d(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target")
    ap.add_argument("--timezone", default=None)
    args = ap.parse_args()
    now = datetime.now(resolve_timezone(args.timezone))
    print(f"Sample vault written to {args.target} (today is {build(args.target, now)} in {now.tzinfo})")


if __name__ == "__main__":
    main()
