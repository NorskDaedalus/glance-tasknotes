"""Decide what the widget shows: tasks tied to the requested days, filtered by tag."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta, tzinfo
from typing import Dict, Iterable, List, Optional, Sequence, Set

from . import recurrence
from .dates import day_of, iso, parse_day, time_of
from .settings import Settings
from .tasks import Task, tag_matches

OVERDUE = "overdue"
UNDATED = "undated"
MAX_DAYS = 62
_WEEKDAYS = {
    "mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4, "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class QueryError(ValueError):
    """The widget's options can't be understood; the message is shown in the widget."""


@dataclass
class Query:
    days: List[date]
    overdue: bool
    undated: bool
    tags: List[str]
    tags_all: bool
    exclude_tags: List[str]
    fields: Sequence[str]
    show_completed: bool
    limit: int


@dataclass
class Row:
    task: Task
    group: str  # OVERDUE, an ISO date, or UNDATED
    date: Optional[date]
    instance: str  # which occurrence of a repeating task this row is ("" otherwise)
    done: bool
    source: str = ""  # "scheduled" or "due": the field that put it on this day
    time: Optional[str] = None
    moved: bool = False


# --- options ----------------------------------------------------------------------------------


def _words(values: Iterable[str]) -> List[str]:
    out: List[str] = []
    for value in values:
        out += [w for w in re.split(r"[,\s]+", value.strip()) if w]
    return out


def _flag(values: List[str], default: bool, name: str) -> bool:
    if not values:
        return default
    word = values[-1].strip().lower()
    if word in _TRUE:
        return True
    if word in _FALSE:
        return False
    raise QueryError(f"“{name}” should be true or false, not “{values[-1]}”.")


def _week_start(today: date, first_day: int) -> date:
    """first_day uses TaskNotes' numbering (0 = Sunday); Python weekdays start at Monday = 0."""
    return today - timedelta(days=(today.weekday() - ((first_day - 1) % 7)) % 7)


def _single(token: str, today: date, relative_to: Optional[date] = None) -> date:
    word = token.lower()
    if word == "today":
        return today
    if word == "tomorrow":
        return today + timedelta(days=1)
    if word == "yesterday":
        return today - timedelta(days=1)
    if re.fullmatch(r"[+-]?\d{1,4}", word):
        return today + timedelta(days=int(word))
    exact = parse_day(word)
    if exact:
        return exact
    if word in _WEEKDAYS:
        base = relative_to or today
        return base + timedelta(days=(_WEEKDAYS[word] - base.weekday()) % 7)
    raise QueryError(
        f"I don't understand the day “{token}”. Try today, tomorrow, +3, a date like 2026-12-24, "
        "a weekday such as fri, a range such as today..+6, week, next-week, overdue or undated."
    )


def parse_days(tokens: List[str], today: date, first_day: int = 1):
    """Turn ``overdue,today,fri..sun`` into (sorted days, overdue?, undated?)."""
    days: Set[date] = set()
    overdue = undated = False
    for token in tokens:
        word = token.lower()
        if word == OVERDUE:
            overdue = True
        elif word == UNDATED:
            undated = True
        elif word in ("week", "this-week", "thisweek"):
            start = _week_start(today, first_day)
            days.update(start + timedelta(days=i) for i in range(7))
        elif word in ("next-week", "nextweek"):
            start = _week_start(today, first_day) + timedelta(days=7)
            days.update(start + timedelta(days=i) for i in range(7))
        elif ".." in word:
            left, _, right = word.partition("..")
            first = _single(left, today)
            last = _single(right, today, relative_to=first)
            if last < first:
                raise QueryError(f"The range “{token}” ends before it starts.")
            if (last - first).days + 1 > MAX_DAYS:
                raise QueryError(f"Ranges can cover at most {MAX_DAYS} days.")
            days.update(first + timedelta(days=i) for i in range((last - first).days + 1))
        else:
            days.add(_single(word, today))
    if len(days) > MAX_DAYS:
        raise QueryError(f"That covers {len(days)} days; the limit is {MAX_DAYS}.")
    return sorted(days), overdue, undated


def parse_query(params: Dict[str, List[str]], settings: Settings, today: date) -> Query:
    tokens = _words(params.get("days", [])) or ["overdue", "today"]
    days, overdue, undated = parse_days(tokens, today, settings.first_day)
    fields = _words(params.get("fields", [])) or ["scheduled", "due"]
    bad = [f for f in fields if f.lower() not in ("scheduled", "due")]
    if bad:
        raise QueryError(f"“fields” can be scheduled, due or both, not “{bad[0]}”.")
    match = (params.get("tags_match") or ["any"])[-1].strip().lower()
    if match not in ("any", "all"):
        raise QueryError("“tags_match” should be any or all.")
    try:
        limit = int((params.get("limit") or ["40"])[-1])
    except ValueError:
        raise QueryError("“limit” should be a whole number.") from None
    return Query(
        days=days,
        overdue=overdue,
        undated=undated,
        tags=[t.lstrip("#") for t in _words(params.get("tags", []))],
        tags_all=match == "all",
        exclude_tags=[t.lstrip("#") for t in _words(params.get("exclude_tags", []))],
        fields=tuple(dict.fromkeys(f.lower() for f in fields)),
        show_completed=_flag(params.get("show_completed", []), True, "show_completed"),
        limit=max(1, min(limit, 500)),
    )


# --- selection --------------------------------------------------------------------------------


def _tags_match(task: Task, q: Query) -> bool:
    if q.exclude_tags and any(tag_matches(t, ex) for t in task.tags for ex in q.exclude_tags):
        return False
    if not q.tags:
        return True
    hits = [any(tag_matches(t, want) for t in task.tags) for want in q.tags]
    return all(hits) if q.tags_all else any(hits)


def _clock(task: Task, tz: tzinfo) -> Optional[str]:
    found = time_of(task.scheduled, tz)
    if found:
        return found
    start = recurrence.parse_dtstart(task.recurrence or "")
    if start and (start.hour or start.minute):
        return f"{start.hour:02d}:{start.minute:02d}"
    return None


def _plain_rows(t: Task, q: Query, window: Set[date], today: date, tz: tzinfo) -> List[Row]:
    dated = []
    for name in q.fields:
        day = day_of(getattr(t, name), tz)
        if day:
            dated.append((name, day))
    if not dated:
        return [Row(t, UNDATED, None, "", False)] if q.undated and not t.completed else []

    def stamp(name: str) -> Optional[str]:
        return time_of(getattr(t, name), tz)

    if t.completed:
        hits = sorted((d, n) for n, d in dated if d in window)
        if q.show_completed and hits:
            day, name = hits[0]
            return [Row(t, iso(day), day, "", True, name, stamp(name))]
        return []
    late = sorted((d, n) for n, d in dated if d < today)
    if q.overdue and late:
        day, name = late[0]
        return [Row(t, OVERDUE, day, "", False, name, stamp(name))]
    hits = sorted((d, n) for n, d in dated if d in window)
    if hits:
        day, name = hits[0]
        return [Row(t, iso(day), day, "", False, name, stamp(name))]
    return []


def _recurring_rows(t: Task, q: Query, window: Set[date], today: date, tz: tzinfo, hidden: Set[str]) -> List[Row]:
    done, skipped = set(t.complete_instances), set(t.skipped_instances)
    clock = _clock(t, tz)
    found: Dict[str, Row] = {}
    sched_day = day_of(t.scheduled, tz)

    if t.anchor == "completion":
        for text in done:
            day = parse_day(text)
            if day in window:
                found[f"done:{text}"] = Row(t, text, day, text, True, "scheduled", clock)
        if sched_day:
            group = OVERDUE if (q.overdue and sched_day < today) else (iso(sched_day) if sched_day in window else None)
            if group:
                found["pending"] = Row(t, group, sched_day, "", False, "scheduled", clock)
    else:
        if window:
            for day in recurrence.occurrences(t, min(window), max(window)):
                text = iso(day)
                if text in skipped or (t.materialized and text in hidden):
                    continue
                found[text] = Row(t, text, day, text, text in done, "scheduled", clock)
        # The pending occurrence: normally the next uncompleted date, or the day a single occurrence was moved to.
        pending_date, pending = sched_day, None
        if pending_date:
            pending = t.original_date or recurrence.resolve_instance(t, pending_date)
        if pending and pending not in done and pending not in skipped and not (t.materialized and pending in hidden):
            assert pending_date is not None
            group = OVERDUE if (q.overdue and pending_date < today) else (iso(pending_date) if pending_date in window else None)
            found.pop(pending, None)
            if group:
                found[pending] = Row(t, group, pending_date, pending, False, "scheduled", clock, moved=bool(t.original_date))
    rows = list(found.values())
    return rows if q.show_completed else [r for r in rows if not r.done]


def select(tasks: Sequence[Task], q: Query, settings: Settings, today: date, tz: tzinfo) -> List[Row]:
    window = set(q.days)
    # occurrence notes TaskNotes already created for a series: don't also list the series' own date
    created = {
        (re.sub(r"\.md$", "", (t.parent or "").strip("[] ").split("|")[0].rsplit("/", 1)[-1], flags=re.I).lower(), t.occurrence_date)
        for t in tasks if t.parent and t.occurrence_date
    }
    rows: List[Row] = []
    for t in tasks:
        if t.archived or not _tags_match(t, q):
            continue
        if t.recurrence and recurrence.is_valid(t):
            name = re.sub(r"\.md$", "", t.path.rsplit("/", 1)[-1], flags=re.I).lower()
            hidden = {d for (parent, d) in created if parent == name and d}
            rows += _recurring_rows(t, q, window, today, tz, hidden)
        else:
            rows += _plain_rows(t, q, window, today, tz)
    return sort_rows(rows, settings)


def _group_key(group: str):
    return (0, "") if group == OVERDUE else ((2, "") if group == UNDATED else (1, group))


def sort_rows(rows: List[Row], settings: Settings) -> List[Row]:
    def weight(row: Row) -> int:
        p = settings.priority_for(row.task.priority)
        return p.weight if p else 0

    def key(row: Row):
        return (
            _group_key(row.group),
            row.done,
            row.date or date.max if row.group == OVERDUE else date.min,
            row.time is None,
            row.time or "",
            -weight(row),
            row.task.title.lower(),
        )

    return sorted(rows, key=key)
