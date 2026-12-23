"""Generate golden fixtures from TaskNotes' *real* recurring-completion planner.

The planner (src/services/task-service/taskRecurringPlanning.ts) is bundled with esbuild and run in Node
(see tests/tools/README.md). Each scenario is sent to it and the answer is stored in
tests/fixtures/tasknotes_plan_golden.json, which the normal test-suite then replays against the Python
port without needing Node.

    python tests/tools/make_golden.py --oracle /path/to/oracle --sample 500
"""
import argparse
import itertools
import json
import os
import random
import subprocess

NOW = "2026-12-21"  # a Monday

RULES = [
    "FREQ=DAILY;INTERVAL=1",
    "FREQ=DAILY;INTERVAL=3",
    "FREQ=WEEKLY;BYDAY=MO",
    "FREQ=WEEKLY;BYDAY=MO,WE,FR",
    "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU",
    "FREQ=MONTHLY;BYMONTHDAY=15",
    "FREQ=MONTHLY;BYDAY=2TU",
    "FREQ=MONTHLY;BYMONTHDAY=31",
    "FREQ=YEARLY;BYMONTH=12;BYMONTHDAY=25",
    "FREQ=DAILY;COUNT=3",
    "FREQ=DAILY;UNTIL=20261224",
    "DTSTART:20261201;FREQ=WEEKLY;BYDAY=MO",
    "DTSTART:20261201T090000Z;FREQ=DAILY",
    "DTSTART:20261214;FREQ=DAILY;INTERVAL=2",
]
SCHEDULED = ["2026-12-21", "2026-12-21T09:00", "2026-12-14", "2026-12-23", None]
DUES = [None, "2026-12-22", "2026-12-23T17:00"]
TARGETS = ["2026-12-21", "2026-12-18", "2026-12-28", "2026-12-22", "2026-12-14"]
EARLIER = [[], ["2026-12-14"], ["2026-12-21"], ["2026-12-14", "2026-12-15"], ["2026-12-14", "2026-12-15", "2026-12-16"]]
STATUSES = ["open", "in-progress"]
MOVED = [  # (rule, anchor-date-in-pattern, moved-to date) for occurrences dragged to another day
    ("FREQ=DAILY;INTERVAL=1", "2026-12-21", "2026-12-23"),
    ("FREQ=WEEKLY;BYDAY=MO", "2026-12-21", "2026-12-24"),
    ("DTSTART:20261201;FREQ=WEEKLY;BYDAY=MO", "2026-12-14", "2026-12-21"),
    ("FREQ=WEEKLY;BYDAY=MO,TH", "2026-12-24", "2026-12-22"),
]


def scenarios():
    for rule, anchor, sched, due, target, done, maintain, skipped, after, end, status in itertools.product(
        RULES, ["scheduled", "completion"], SCHEDULED, DUES, TARGETS, EARLIER, [False, True], [[], ["2026-12-15"]],
        [None, "open"], [False, True], STATUSES,
    ):
        yield {
            "now": NOW,
            "target": target,
            "maintain": maintain,
            "statusAfter": after,
            "seriesEnd": end,
            "task": {
                "path": "Tasks/example.md", "title": "Example", "status": status,
                "recurrence": rule, "recurrence_anchor": anchor,
                **({"scheduled": sched} if sched else {}),
                **({"due": due} if due else {}),
                "complete_instances": done, "skipped_instances": skipped,
                "dateCreated": "2026-11-01T08:00:00.000+00:00",
            },
        }
    for (rule, original, moved), due, done, maintain, status in itertools.product(
        MOVED, DUES, [[], ["2026-12-14"]], [False, True], STATUSES
    ):
        for target in (original, moved, "2026-12-21", "2026-12-28"):
            yield {
                "now": NOW, "target": target, "maintain": maintain, "statusAfter": "open", "seriesEnd": False,
                "task": {
                    "path": "Tasks/moved.md", "title": "Moved", "status": status, "recurrence": rule,
                    "recurrence_anchor": "scheduled", "scheduled": moved, "recurrence_original_date": original,
                    **({"due": due} if due else {}),
                    "complete_instances": done, "skipped_instances": [],
                    "dateCreated": "2026-11-01T08:00:00.000+00:00",
                },
            }


def categories(item):
    s, e, task = item["scenario"], item["expected"], item["scenario"]["task"]
    cats = ["all"]
    if not e["newComplete"]:
        cats.append("uncomplete")
    if e["status"] != task["status"]:
        cats.append("status-changed")
    if e["dateStr"] != s["target"]:
        cats.append("owning-date-differs")
    if task.get("recurrence_original_date"):
        cats.append("moved-occurrence")
    if task["recurrence_anchor"] == "completion":
        cats.append("completion-anchored")
    if e["due"] != task.get("due"):
        cats.append("due-moved")
    if "COUNT" in task["recurrence"] or "UNTIL" in task["recurrence"]:
        cats.append("finite-series")
    if e["recurrence"] != task["recurrence"]:
        cats.append("dtstart-written")
    return cats


def stratified(items, total):
    """Keep up to total/12 of each interesting category, then fill with random others."""
    rng = random.Random(2026)
    rng.shuffle(items)
    per, taken, keep = max(1, total // 12), {}, []
    rest = []
    for item in items:
        cats = categories(item)
        special = [c for c in cats if c != "all" and taken.get(c, 0) < per]
        if special:
            keep.append(item)
            for c in cats:
                taken[c] = taken.get(c, 0) + 1
        else:
            rest.append(item)
    return keep + rest[: max(0, total - len(keep))]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--oracle", required=True, help="folder containing oracle.cjs and plan.cjs")
    ap.add_argument("--sample", type=int, default=0, help="keep a random sample of this many scenarios (0 = all)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "fixtures", "tasknotes_plan_golden.json"))
    args = ap.parse_args()
    allsc = list(scenarios())
    out = []
    for i in range(0, len(allsc), 5000):
        chunk = allsc[i : i + 5000]
        proc = subprocess.run(["node", "oracle.cjs"], cwd=args.oracle, input=json.dumps(chunk), capture_output=True,
                              text=True, check=True)
        out += [{"scenario": s, "expected": e} for s, e in zip(chunk, json.loads(proc.stdout))]
    if args.sample:
        out = stratified(out, args.sample)
    with open(args.out, "w") as fh:
        json.dump(out, fh, separators=(",", ":"))
    ok = sum(1 for o in out if o["expected"]["ok"])
    print(f"wrote {len(out)} scenarios ({ok} planned, {len(out) - ok} rejected by TaskNotes) to {args.out}")


if __name__ == "__main__":
    main()
