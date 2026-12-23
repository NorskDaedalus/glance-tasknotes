"""Recurring tasks, ported from TaskNotes so that ticking an occurrence here leaves the note
exactly as TaskNotes would: ``complete_instances``, the next ``scheduled`` date, ``DTSTART``,
and the follow-up status.

The functions work on any object with these attributes: ``recurrence``, ``scheduled``, ``due``,
``date_created``, ``anchor`` ("scheduled" or "completion"), ``original_date``, ``status``,
``complete_instances`` and ``skipped_instances``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Any, List, Optional

from dateutil import rrule

from .dates import DATETIME_RE, iso, parse_day

_DTSTART_ANY = re.compile(r"DTSTART(?:;[^:\r\n]+)?:([^;\r\n]+)")
_DTSTART_VALUE = re.compile(r"DTSTART(?:;[^:\r\n]+)?:(\d{8}(?:T\d{6}Z?)?)")
_UNTIL_TOKEN = re.compile(r"UNTIL=(\d{8})(?:T(\d{6}))?Z?")
_ALLOWED_FREQ = {"DAILY", "WEEKLY", "MONTHLY", "YEARLY"}
_MAX_FINITE_INSTANCES = 10_000
_END_OF_DAY = time(23, 59, 59, 999999)


# --- rule parsing ---------------------------------------------------------------------------


def date_part(value: Optional[str]) -> str:
    """TaskNotes' getDatePart: the YYYY-MM-DD at the start of a date or date-time."""
    if not value:
        return ""
    text = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    for sep in ("T", " "):
        if sep in text:
            head = text.split(sep, 1)[0]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", head):
                return head
    return ""


def has_time(value: Optional[str]) -> bool:
    return bool(value and re.search(r"T\d{2}:\d{2}", value))


def rule_text(recurrence: str) -> str:
    without = _DTSTART_ANY.sub("", recurrence, count=1)
    if without.startswith(";"):
        without = without[1:]
    without = without.strip()
    for line in re.split(r"\r?\n", without):
        if line.startswith("RRULE:"):
            return line[len("RRULE:") :]
    return without


def _rrule_value(value: str, end_of_day: bool) -> datetime:
    y, mo, d = int(value[0:4]), int(value[4:6]), int(value[6:8])
    if len(value) == 8:
        return datetime(y, mo, d, 23, 59, 59, 999000) if end_of_day else datetime(y, mo, d)
    return datetime(y, mo, d, int(value[9:11] or 0), int(value[11:13] or 0), int(value[13:15] or 0))


def parse_dtstart(recurrence: str) -> Optional[datetime]:
    match = _DTSTART_VALUE.search(recurrence or "")
    return _rrule_value(match.group(1), False) if match else None


def _dtstart_for(t: Any) -> Optional[datetime]:
    found = parse_dtstart(t.recurrence)
    if found:
        return found
    for source in (t.scheduled, t.date_created):
        day = parse_day(date_part(source)) if source else None
        if day:
            return datetime.combine(day, time.min)
    return None


def _rule_for(t: Any) -> Optional["rrule.rrule"]:
    if not t.recurrence or not isinstance(t.recurrence, str):
        return None
    dtstart = _dtstart_for(t)
    if dtstart is None:
        return None
    text = rule_text(t.recurrence)
    freq = re.search(r"(?:^|;)FREQ=(\w+)", text)
    if not freq or freq.group(1).upper() not in _ALLOWED_FREQ:
        return None
    # DTSTART is floating wall-clock time here, so UNTIL must be too (dateutil refuses a mix).
    text = _UNTIL_TOKEN.sub(lambda m: f"UNTIL={m.group(1)}T{m.group(2) or '235959'}", text)
    try:
        return rrule.rrulestr(text, dtstart=dtstart)
    except Exception:
        return None


def is_valid(t: Any) -> bool:
    return _rule_for(t) is not None


def occurrences_dt(t: Any, start: date, end: date) -> List[datetime]:
    rule = _rule_for(t)
    if rule is None or end < start:
        return []
    try:
        return list(rule.between(datetime.combine(start, time.min), datetime.combine(end, _END_OF_DAY), inc=True))
    except Exception:
        return []


def occurrences(t: Any, start: date, end: date) -> List[date]:
    days: List[date] = []
    for moment in occurrences_dt(t, start, end):
        if not days or days[-1] != moment.date():
            days.append(moment.date())
    return days


# --- next occurrence ------------------------------------------------------------------------


def _span_days(recurrence: str) -> int:
    match = re.search(r"(?:^|;)INTERVAL=(\d+)(?:;|$)", recurrence)
    interval = int(match.group(1)) if match else 1
    if "FREQ=DAILY" in recurrence:
        return max(30, interval * 2)
    if "FREQ=WEEKLY" in recurrence:
        return max(90, interval * 7 * 2)
    if "FREQ=MONTHLY" in recurrence:
        return max(400, interval * 31 * 2)
    if "FREQ=YEARLY" in recurrence:
        return max(800, interval * 366 * 2)
    return 365


def _processed(t: Any) -> set:
    return set(t.complete_instances) | set(t.skipped_instances)


def next_uncompleted(t: Any, floor: date) -> Optional[datetime]:
    """The next occurrence on or after ``floor`` that hasn't been completed or skipped."""
    if not t.recurrence:
        return None
    span = timedelta(days=_span_days(t.recurrence))
    midnight = datetime.combine(floor, time.min)
    if (t.anchor or "scheduled") == "completion":
        dtstart = parse_dtstart(t.recurrence)
        start = dtstart.date() if dtstart else floor
        skipped = set(t.skipped_instances)
        for moment in occurrences_dt(t, start, start + span):
            if dtstart is not None and not moment > dtstart:
                continue
            if moment >= midnight and iso(moment.date()) not in skipped:
                return moment
        return None
    start = floor
    dtstart = parse_dtstart(t.recurrence)
    if dtstart and dtstart.date() < floor:
        start = dtstart.date()
    done = _processed(t)
    for moment in occurrences_dt(t, start, floor + span):
        if iso(moment.date()) not in done and moment >= midnight:
            return moment
    return None


def next_dates(t: Any, maintain_due_offset: bool, floor: date):
    """TaskNotes' updateToNextScheduledOccurrence: the new (scheduled, due) strings, or (None, None)."""
    nxt = next_uncompleted(t, floor)
    if nxt is None:
        return None, None
    next_due: Optional[datetime] = None
    sched_day = parse_day(date_part(t.scheduled)) if t.scheduled else None
    due_day = parse_day(date_part(t.due)) if t.due else None
    if sched_day and due_day:
        original_due = datetime.combine(due_day, time.min)
        before = (not maintain_due_offset) and original_due < nxt
        if maintain_due_offset or before:
            next_due = nxt + (due_day - sched_day)
    scheduled = f"{iso(nxt.date())}T{t.scheduled.split('T', 1)[1]}" if t.scheduled and "T" in t.scheduled else iso(nxt.date())
    due = None
    if next_due is not None:
        due = f"{iso(next_due.date())}T{t.due.split('T', 1)[1]}" if t.due and "T" in t.due else iso(next_due.date())
    return scheduled, due


# --- DTSTART --------------------------------------------------------------------------------


def format_dtstart_value(value: str) -> str:
    if has_time(value):
        m = DATETIME_RE.match(value.strip())
        if m:
            y, mo, d, h, mi, s = m.groups()[:6]
            return f"{y}{mo}{d}T{h}{mi}{(s or '00')}Z"
    return date_part(value).replace("-", "")


def add_dtstart(recurrence: str, scheduled: Optional[str], date_created: Optional[str]) -> Optional[str]:
    if not recurrence:
        return None
    if _DTSTART_ANY.search(recurrence):
        return recurrence
    source = scheduled or date_created
    if not source:
        return None
    return f"DTSTART:{format_dtstart_value(source)};{recurrence}"


def update_dtstart(recurrence: str, value: str) -> Optional[str]:
    if not recurrence:
        return None
    new_value = format_dtstart_value(value)
    if _DTSTART_ANY.search(recurrence):
        def swap(match: "re.Match[str]") -> str:
            prop, previous = match.group(0), match.group(1)
            clock = ""
            if not has_time(value):
                found = re.search(r"T\d{6}Z?$", previous)
                clock = found.group(0) if found else ""
            return prop[: len(prop) - len(previous)] + new_value + clock

        return _DTSTART_ANY.sub(swap, recurrence, count=1)
    return f"DTSTART:{new_value};{recurrence}"


# --- which occurrence does an action belong to ------------------------------------------------


def move_original(t: Any) -> Optional[str]:
    """A moved occurrence keeps the date it was moved *from*; that date is its identity."""
    if t.recurrence and (t.anchor or "scheduled") == "scheduled":
        return t.original_date or None
    return None


def _resolve_move(t: Any, day: str) -> str:
    original = move_original(t)
    if not original or day != date_part(t.scheduled):
        return day
    target = parse_day(day)
    return day if target and target in occurrences(t, target, target) else original


def _find_owning(t: Any, target: date) -> Optional[date]:
    if target in occurrences(t, target, target):
        return target
    done = _processed(t)
    span = _span_days(t.recurrence)
    for day in reversed(occurrences(t, target - timedelta(days=span), target)):
        if iso(day) not in done:
            return day
    nxt = next_uncompleted(t, target)
    return nxt.date() if nxt else None


def owning_date(t: Any, target: date) -> Optional[date]:
    text = iso(target)
    identity = _resolve_move(t, text)
    if identity != text:
        return parse_day(identity)
    if (t.anchor or "scheduled") == "completion":
        return None
    return _find_owning(t, target)


def resolve_instance(t: Any, target: date) -> Optional[str]:
    """The series date an action on ``target`` records, or None if the rule has no occurrence there."""
    owning = owning_date(t, target)
    if owning:
        return iso(owning)
    text = iso(target)
    if (t.anchor or "scheduled") == "completion":
        return text
    return text if text in _processed(t) else None


# --- series end -----------------------------------------------------------------------------


def _finite_count(t: Any) -> Optional[int]:
    rec = t.recurrence
    if not rec or not isinstance(rec, str):
        return None
    count = re.search(r"(?:^|;)COUNT=(\d+)(?:;|$)", rec)
    if count:
        return int(count.group(1)) or None
    if not re.search(r"(?:^|;)UNTIL=", rec):
        return None
    dtstart = _dtstart_for(t)
    until = re.search(r"(?:^|;)UNTIL=(\d{8}(?:T\d{6}Z?)?)(?:;|$)", rec)
    if not dtstart or not until:
        return None
    end = _rrule_value(until.group(1), True)
    if end < dtstart:
        return None
    found = occurrences_dt(t, dtstart.date(), end.date())
    return len(found) if 0 < len(found) < _MAX_FINITE_INSTANCES else None


def series_ended(t: Any) -> bool:
    total = _finite_count(t)
    if total is None:
        return False
    processed = sorted({d for d in _processed(t) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d)})
    if len(processed) < total:
        return False
    first, last = parse_day(processed[0]), parse_day(processed[-1])
    if not first or not last:
        return False
    in_range = {iso(d) for d in occurrences(t, first, last)}
    return len(in_range & set(processed)) >= total


# --- the plan -------------------------------------------------------------------------------


@dataclass
class Plan:
    noop: bool
    new_complete: bool
    instance: str
    complete_instances: List[str]
    skipped_instances: List[str]
    recurrence: str
    scheduled: Optional[str]
    due: Optional[str]
    status: Optional[str]
    original_date: Optional[str]


@dataclass
class SeriesEnd:
    completed_status: str
    reopened_status: str
    completed_statuses: frozenset


def plan_toggle(
    t: Any,
    target: date,
    want_done: bool,
    *,
    today: date,
    maintain_due_offset: bool,
    status_after: Optional[str] = None,
    series_end: Optional[SeriesEnd] = None,
) -> Plan:
    """Work out what completing (or un-completing) one occurrence changes, following TaskNotes."""
    anchor = t.anchor or "scheduled"
    owning = owning_date(t, target)
    instance = iso(owning or target)
    complete = list(t.complete_instances)
    currently_done = instance in complete

    unchanged = Plan(True, currently_done, instance, complete, list(t.skipped_instances), t.recurrence,
                     t.scheduled, t.due, t.status, t.original_date)
    if currently_done == want_done:
        return unchanged

    skipped = [d for d in t.skipped_instances if d != instance]
    if want_done:
        complete.append(instance)
    else:
        complete = [d for d in complete if d != instance]

    recurrence = t.recurrence
    if want_done:
        if anchor == "completion":
            updated = update_dtstart(recurrence, instance)
            if updated:
                clock = re.search(r"DTSTART:\d{8}T(\d{6})Z?(?=;|\Z)", t.recurrence)
                if clock:
                    updated = re.sub(r"DTSTART:(\d{8})(?=;|\Z)", lambda m: f"DTSTART:{m.group(1)}T{clock.group(1)}Z",
                                     updated, count=1)
                recurrence = updated
        elif "DTSTART:" not in recurrence:
            recurrence = add_dtstart(recurrence, t.scheduled, t.date_created) or recurrence

    pending_original = move_original(t)
    base_scheduled = t.scheduled
    if owning is not None and not pending_original:
        base_scheduled = instance + t.scheduled[len(date_part(t.scheduled)):] if t.scheduled else instance

    basis = replace(t, recurrence=recurrence, complete_instances=complete, skipped_instances=skipped,
                    scheduled=base_scheduled)
    floor = max(parse_day(instance) or today, today)
    next_scheduled, next_due = next_dates(basis, maintain_due_offset, floor)

    reopening_moved = bool(pending_original) and (not want_done or pending_original != instance)
    scheduled, due = t.scheduled, t.due
    if not reopening_moved and next_scheduled:
        scheduled = next_scheduled
    if not reopening_moved and next_due:
        due = next_due
    original = t.original_date
    if not reopening_moved and next_scheduled:
        original = None

    status = t.status
    if want_done and status_after and scheduled != t.scheduled:
        status = status_after

    after = replace(t, recurrence=recurrence, complete_instances=complete, skipped_instances=skipped)
    if series_end is not None:
        was_ended, is_ended = series_ended(t), series_ended(after)
        if is_ended and not was_ended and status not in series_end.completed_statuses:
            status = series_end.completed_status
        elif was_ended and not is_ended and status in series_end.completed_statuses:
            status = series_end.reopened_status

    return Plan(False, want_done, instance, complete, skipped, recurrence, scheduled, due, status, original)
