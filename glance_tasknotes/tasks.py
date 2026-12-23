"""The Task model and how a note's properties become one, following TaskNotes' own parsing rules."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .recurrence import date_part, is_valid
from .settings import Settings

_MISSING = object()
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class Task:
    path: str  # vault-relative, forward slashes
    title: str
    status: str
    completed: bool
    priority: Optional[str]
    due: Optional[str]
    scheduled: Optional[str]
    tags: List[str]
    contexts: List[str]
    projects: List[str]
    recurrence: Optional[str]
    anchor: str  # "scheduled" or "completion"
    original_date: Optional[str]
    complete_instances: List[str]
    skipped_instances: List[str]
    date_created: Optional[str]
    archived: bool = False
    estimate: Optional[int] = None
    timer_active: bool = False
    parent: Optional[str] = None  # recurrence_parent, for occurrence notes
    occurrence_date: Optional[str] = None
    materialized: bool = False  # a recurring series that TaskNotes keeps as separate occurrence notes
    locked: Optional[str] = None  # why the checkbox is disabled here, if it is


def text_of(value: Any) -> Optional[str]:
    """TaskNotes' normalizeStringValue."""
    if value is None:
        return None
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list) and len(value) == 1:
        return text_of(value[0])
    return None


def text_list(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [s for s in (text_of(v) for v in value) if s]
    return []


def tags_of(value: Any) -> List[str]:
    """Frontmatter tags without the leading ``#``, de-duplicated, original case kept."""
    items = re.split(r"[,\s]+", value) if isinstance(value, str) else (value if isinstance(value, list) else [])
    out: List[str] = []
    seen = set()
    for item in items:
        if isinstance(item, bool) or not isinstance(item, (str, int, float)):
            continue
        tag = str(item).strip()
        if tag.startswith("#"):
            tag = tag[1:].strip()
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


def tag_matches(tag: str, wanted: str) -> bool:
    """Obsidian nested tags: ``work`` matches ``work`` and ``work/projects`` (not ``homework``)."""
    tag, wanted = tag.lower(), wanted.lower().lstrip("#")
    return bool(wanted) and (tag == wanted or tag.startswith(wanted + "/"))


def _instances(value: Any) -> List[str]:
    entries = value if isinstance(value, list) else [value]
    out: List[str] = []
    for entry in entries:
        if isinstance(entry, str):
            day = date_part(entry.strip())
            if day and day not in out:
                out.append(day)
    return out


def _property_equals(found: Any, expected: str) -> bool:
    if isinstance(found, bool) and expected.lower() in ("true", "false"):
        return found == (expected.lower() == "true")
    return found == expected


def is_task(fm: Dict[Any, Any], settings: Settings) -> bool:
    if settings.identification == "property":
        name = settings.property_name.strip()
        if not name:
            return False
        if not settings.property_value.strip():
            return name in fm
        found = fm.get(name, _MISSING)
        if found is _MISSING:
            return False
        values = found if isinstance(found, list) else [found]
        return any(_property_equals(v, settings.property_value) for v in values)
    return any(tag_matches(tag, settings.task_tag) for tag in tags_of(fm.get("tags")))


def _active_timer(entries: Any) -> bool:
    return isinstance(entries, list) and any(
        isinstance(e, dict) and e.get("startTime") and not e.get("endTime") for e in entries
    )


def build(path: str, fm: Dict[Any, Any], settings: Settings) -> Task:
    m = settings.mapping

    def get(name: str) -> Any:
        return fm.get(m[name])

    title = text_of(get("title")) or re.sub(r"\.md$", "", path.rsplit("/", 1)[-1], flags=re.I).strip() or path
    status = settings.normalize_status(get("status")) if m["status"] in fm else settings.default_status
    recurrence = text_of(get("recurrence"))
    anchor = "completion" if get("recurrenceAnchor") == "completion" else "scheduled"
    original = text_of(get("recurrenceOriginalDate"))
    task = Task(
        path=path,
        title=title,
        status=status,
        completed=settings.is_completed(status),
        priority=text_of(get("priority")),
        due=text_of(get("due")),
        scheduled=text_of(get("scheduled")),
        tags=tags_of(fm.get("tags")),
        contexts=text_list(get("contexts")),
        projects=text_list(get("projects")),
        recurrence=recurrence,
        anchor=anchor,
        original_date=date_part(original) if original and _DATE_ONLY.match(date_part(original) or "") else None,
        complete_instances=_instances(get("completeInstances")) if get("completeInstances") is not None else [],
        skipped_instances=_instances(get("skippedInstances")) if get("skippedInstances") is not None else [],
        date_created=text_of(get("dateCreated")),
        estimate=int(get("timeEstimate")) if isinstance(get("timeEstimate"), (int, float)) and not isinstance(get("timeEstimate"), bool) else None,
        timer_active=_active_timer(get("timeEntries")),
        parent=text_of(get("recurrenceParent")),
        occurrence_date=date_part(text_of(get("occurrenceDate")) or "") or None,
        materialized=bool(recurrence and text_of(get("occurrenceMaterialization"))),
    )
    archive = m["archiveTag"].lower().lstrip("#")
    task.archived = any(t.lower() == archive for t in task.tags)

    def present(name: str) -> bool:
        value = get(name)
        return value not in (None, "", [], {})

    if present("recurrenceParent") or (recurrence and present("occurrenceMaterialization")):
        task.locked = "This is part of a recurring series kept as separate notes. Complete it in Obsidian."
    elif recurrence and any(
        fm.get(settings.mapping.get(k, k)) not in (None, "", [], {})
        for k in ("googleCalendarEventId", "googleCalendarExceptionEventId",
                  "googleCalendarExceptionOriginalScheduled", "googleCalendarMovedOriginalDates")
    ):
        task.locked = "This recurring task is synced with Google Calendar. Complete it in Obsidian."
    elif recurrence and not is_valid(task):
        task.locked = "TaskNotes' recurrence rule on this note couldn't be read."
    return task
