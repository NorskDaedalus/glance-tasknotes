"""Replay golden scenarios (made by tests/tools/make_golden.py) against the Python recurrence port."""
from glance_tasknotes import recurrence as rec
from glance_tasknotes.dates import parse_day
from glance_tasknotes.tasks import Task


def to_task(raw):
    return Task(
        path=raw["path"], title=raw["title"], status=raw["status"], completed=False, priority=None,
        due=raw.get("due"), scheduled=raw.get("scheduled"), tags=[], contexts=[], projects=[],
        recurrence=raw["recurrence"], anchor=raw.get("recurrence_anchor") or "scheduled",
        original_date=raw.get("recurrence_original_date"),
        complete_instances=list(raw.get("complete_instances", [])),
        skipped_instances=list(raw.get("skipped_instances", [])), date_created=raw.get("dateCreated"),
    )


def run(scenario, expected):
    """Return a dict of mismatching fields (empty when the port agrees with TaskNotes)."""
    t = to_task(scenario["task"])
    series_end = rec.SeriesEnd("done", "open", frozenset({"done"})) if scenario["seriesEnd"] else None
    plan = rec.plan_toggle(
        t, parse_day(scenario["target"]), expected["newComplete"], today=parse_day(scenario["now"]),
        maintain_due_offset=scenario["maintain"], status_after=scenario["statusAfter"], series_end=series_end,
    )
    got = {
        "newComplete": plan.new_complete, "dateStr": plan.instance, "complete_instances": plan.complete_instances,
        "skipped_instances": plan.skipped_instances, "recurrence": plan.recurrence, "scheduled": plan.scheduled,
        "due": plan.due, "status": plan.status, "recurrence_original_date": plan.original_date,
    }
    diff = {}
    for key, value in got.items():
        want = expected[key]
        if key in ("scheduled", "due", "status", "recurrence_original_date") and want is None:
            want = None
        if value != want:
            diff[key] = (value, want)
    # the port must also derive the same action (instance + direction) on its own
    owning = rec.owning_date(t, parse_day(scenario["target"]))
    own_instance = (owning or parse_day(scenario["target"])).isoformat()
    if own_instance != expected["dateStr"]:
        diff["own_instance"] = (own_instance, expected["dateStr"])
    elif (own_instance not in t.complete_instances) != expected["newComplete"]:
        diff["own_direction"] = (own_instance not in t.complete_instances, expected["newComplete"])
    return diff
