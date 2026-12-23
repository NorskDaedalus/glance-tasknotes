"""Load TaskNotes' own configuration from the vault so this widget behaves like the plugin."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

log = logging.getLogger(__name__)

SETTINGS_FILE = Path(".obsidian") / "plugins" / "tasknotes" / "data.json"

DEFAULT_FIELD_MAPPING: Dict[str, str] = {
    "title": "title",
    "status": "status",
    "priority": "priority",
    "due": "due",
    "scheduled": "scheduled",
    "contexts": "contexts",
    "projects": "projects",
    "timeEstimate": "timeEstimate",
    "completedDate": "completedDate",
    "dateCreated": "dateCreated",
    "dateModified": "dateModified",
    "recurrence": "recurrence",
    "recurrenceAnchor": "recurrence_anchor",
    "recurrenceOriginalDate": "recurrence_original_date",
    "recurrenceParent": "recurrence_parent",
    "occurrenceDate": "occurrence_date",
    "occurrenceMaterialization": "occurrence_materialization",
    "archiveTag": "archived",
    "timeEntries": "timeEntries",
    "completeInstances": "complete_instances",
    "skippedInstances": "skipped_instances",
    "googleCalendarEventId": "googleCalendarEventId",
    "googleCalendarExceptionEventId": "googleCalendarExceptionEventId",
    "googleCalendarExceptionOriginalScheduled": "googleCalendarExceptionOriginalScheduled",
    "googleCalendarMovedOriginalDates": "googleCalendarMovedOriginalDates",
}


@dataclass(frozen=True)
class Status:
    value: str
    label: str
    completed: bool
    next_status: Optional[str] = None


@dataclass(frozen=True)
class Priority:
    value: str
    label: str
    color: str
    weight: int


DEFAULT_STATUSES = [
    Status("none", "None", False),
    Status("open", "Open", False),
    Status("in-progress", "In progress", False),
    Status("done", "Done", True, "open"),
]
DEFAULT_PRIORITIES = [
    Priority("none", "None", "#cccccc", 0),
    Priority("low", "Low", "#00aa00", 1),
    Priority("normal", "Normal", "#ffaa00", 2),
    Priority("high", "High", "#ff0000", 3),
]


@dataclass
class Settings:
    found: bool = False
    task_tag: str = "task"
    identification: str = "tag"  # "tag" or "property"
    property_name: str = ""
    property_value: str = ""
    excluded_folders: List[str] = field(default_factory=list)
    mapping: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_FIELD_MAPPING))
    statuses: List[Status] = field(default_factory=lambda: list(DEFAULT_STATUSES))
    priorities: List[Priority] = field(default_factory=lambda: list(DEFAULT_PRIORITIES))
    default_status: str = "open"
    default_priority: str = "normal"
    time_zone: Optional[str] = None
    reset_recurring_status: bool = True
    maintain_due_offset: bool = False
    first_day: int = 1  # 0 = Sunday

    # -- statuses -----------------------------------------------------------------------------
    def normalize_status(self, raw: Any) -> str:
        """Map whatever is written in the note to a configured status value (like TaskNotes does)."""
        if isinstance(raw, bool):
            text = "true" if raw else "false"
        elif raw is None:
            return self.default_status
        else:
            text = str(raw)
        for s in self.statuses:
            if s.value == text:
                return s.value
        for s in self.statuses:
            if s.label == text:
                return s.value
        lowered = text.strip().lower()
        if lowered:
            for s in self.statuses:
                if s.value.strip().lower() == lowered:
                    return s.value
            for s in self.statuses:
                if s.label.strip().lower() == lowered:
                    return s.value
        return text

    def find_status(self, value: str) -> Optional[Status]:
        for s in self.statuses:
            if s.value == value:
                return s
        return None

    def is_completed(self, value: str) -> bool:
        s = self.find_status(value)
        return bool(s and s.completed)

    def completed_status(self) -> Optional[str]:
        """The status TaskNotes switches to when you tick a task: the first completed one."""
        for s in self.statuses:
            if s.completed:
                return s.value
        return None

    def reopen_status(self) -> str:
        """The status TaskNotes switches to when you untick a task."""
        if self.find_status(self.default_status) and not self.is_completed(self.default_status):
            return self.default_status
        for s in self.statuses:
            if not s.completed:
                return s.value
        return "open"

    def status_after_completion(self) -> Optional[str]:
        """Only set when the completed status names a follow-up (``nextStatus``) that isn't itself completed."""
        done = self.completed_status()
        current = self.find_status(done) if done else None
        if current and current.next_status:
            nxt = self.find_status(current.next_status)
            if nxt and not nxt.completed:
                return nxt.value
        return None

    def priority_for(self, value: Optional[str]) -> Optional[Priority]:
        if value is None:
            return None
        lowered = str(value).strip().lower()
        for p in self.priorities:
            if p.value.lower() == lowered or p.label.lower() == lowered:
                return p
        return None


def _statuses(raw: Any) -> List[Status]:
    out: List[Status] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            value = item.get("value") or item.get("id")
            if not isinstance(value, str) or not value:
                continue
            label = item.get("label")
            out.append(
                Status(
                    value,
                    label if isinstance(label, str) and label else value,
                    bool(item.get("isCompleted")),
                    item.get("nextStatus") if isinstance(item.get("nextStatus"), str) else None,
                )
            )
    return out or list(DEFAULT_STATUSES)


def _priorities(raw: Any) -> List[Priority]:
    out: List[Priority] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            value = item.get("value") or item.get("id")
            if not isinstance(value, str) or not value:
                continue
            label = item.get("label")
            weight = item.get("weight")
            out.append(
                Priority(
                    value,
                    label if isinstance(label, str) and label else value,
                    item.get("color") if isinstance(item.get("color"), str) else "#999999",
                    weight if isinstance(weight, (int, float)) else 0,
                )
            )
    return out or list(DEFAULT_PRIORITIES)


def _folders(raw: Any) -> List[str]:
    parts = raw if isinstance(raw, list) else str(raw or "").split(",")
    cleaned = []
    for part in parts:
        text = str(part).strip().replace("\\", "/").strip("/")
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


def _collection_time_zone(vault: Path) -> Optional[str]:
    """TaskNotes reads the vault's time zone from mdbase.yaml first (settings.timezone)."""
    path = vault / "mdbase.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        return None
    if isinstance(data, dict) and isinstance(data.get("spec_version"), str):
        settings = data.get("settings")
        zone = settings.get("timezone") if isinstance(settings, dict) else None
        if isinstance(zone, str) and zone and zone.lower() != "local":
            return zone
    return None


def load(vault: Path) -> Settings:
    """Read the TaskNotes configuration stored in the vault; fall back to TaskNotes' defaults."""
    settings = Settings()
    settings.time_zone = _collection_time_zone(vault)
    path = vault / SETTINGS_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return settings
    except (OSError, ValueError) as exc:
        log.warning("Couldn't read %s (%s); using TaskNotes defaults", path, exc)
        return settings
    if not isinstance(data, dict):
        return settings

    settings.found = True
    settings.task_tag = str(data.get("taskTag") or "task").lstrip("#")
    settings.identification = "property" if data.get("taskIdentificationMethod") == "property" else "tag"
    settings.property_name = str(data.get("taskPropertyName") or "")
    settings.property_value = str(data.get("taskPropertyValue") or "")
    settings.excluded_folders = _folders(data.get("excludedFolders"))
    mapping = data.get("fieldMapping")
    if isinstance(mapping, dict):
        settings.mapping.update({k: v for k, v in mapping.items() if isinstance(v, str) and v})
    settings.statuses = _statuses(data.get("customStatuses"))
    settings.priorities = _priorities(data.get("customPriorities"))
    settings.default_status = str(data.get("defaultTaskStatus") or "open")
    settings.default_priority = str(data.get("defaultTaskPriority") or "normal")
    if settings.time_zone is None:
        zone = data.get("vaultTimeZone")
        if isinstance(zone, str) and zone and zone.lower() != "local":
            settings.time_zone = zone
    # Settings saved before this option existed behave as "off"; a missing file means a fresh install.
    settings.reset_recurring_status = bool(data.get("resetRecurringStatusAfterOccurrence", False))
    settings.maintain_due_offset = bool(data.get("maintainDueDateOffsetInRecurring", False))
    calendar = data.get("calendarViewSettings")
    if isinstance(calendar, dict) and isinstance(calendar.get("firstDay"), int):
        settings.first_day = calendar["firstDay"] % 7
    return settings
