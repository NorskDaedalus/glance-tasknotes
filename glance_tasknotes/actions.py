"""Tick a task off (or back on) by editing its note the way TaskNotes itself would."""
from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional

from . import frontmatter, recurrence
from .dates import iso, parse_day, timestamp, today as today_in
from .vault import Vault, VaultError

log = logging.getLogger(__name__)
_WRITE_LOCK = threading.Lock()


class ActionError(Exception):
    """Something the person can understand and act on; ``status`` is the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _coerce(status: str) -> Any:
    """TaskNotes writes a status called "true" or "false" as a real YAML boolean."""
    return status.lower() == "true" if status.lower() in ("true", "false") else status


def _strings(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value]
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def set_done(vault: Vault, rel: str, instance: str, done: bool, restore: Optional[str] = None) -> Dict[str, Any]:
    """Mark a task (or one occurrence of a repeating task) done, or put it back.

    The call states the wanted result rather than "toggle", so a stale page can't flip a task the wrong way.
    """
    with _WRITE_LOCK:
        for attempt in range(3):
            try:
                return _attempt(vault, rel, instance, done, restore)
            except frontmatter.ConflictError:
                if attempt == 2:
                    raise ActionError("The note kept changing while I tried to update it. Try again.", 409) from None
        raise AssertionError("unreachable")  # pragma: no cover


def _attempt(vault: Vault, rel: str, instance: str, done: bool, restore: Optional[str]) -> Dict[str, Any]:
    try:
        task, path, text, raw, info = vault.read(rel)
    except VaultError as exc:
        raise ActionError(str(exc), 404) from None
    if task.locked:
        raise ActionError(task.locked, 409)
    cfg, tz = vault.settings(), vault.tz()
    m = cfg.mapping
    today, now = today_in(tz), timestamp(tz)
    if done and task.timer_active:
        raise ActionError("A timer is running on this task. Stop it in Obsidian first, then tick it here.", 409)

    sets: Dict[str, Any] = {}
    deletes: List[str] = []
    result: Dict[str, Any] = {"ok": True, "done": done, "noop": False}

    if not task.recurrence:
        if task.completed == done:
            return {**result, "noop": True, "status": task.status}
        if done:
            target = cfg.completed_status()
            if not target:
                raise ActionError("TaskNotes has no “completed” status configured in this vault.", 409)
            sets[m["completedDate"]] = iso(today)
        else:
            usable = restore and cfg.find_status(restore) and not cfg.is_completed(restore)
            target = restore if usable else cfg.reopen_status()
            deletes.append(m["completedDate"])
        sets[m["status"]] = _coerce(target)
        sets[m["dateModified"]] = now
        result.update(status=target, previous_status=task.status)
    else:
        if not instance:
            if done and task.anchor == "completion":
                instance = iso(today)  # completion-anchored series record the day you finished it
            else:
                raise ActionError("This page is out of date. Reload it and try again.", 409)
        target_day = parse_day(instance)
        if target_day is None:
            raise ActionError("That isn't a valid date.", 400)
        if recurrence.resolve_instance(task, target_day) is None:
            raise ActionError("That occurrence doesn't exist any more. Reload the page.", 409)

        status_after = None
        if cfg.reset_recurring_status and not task.completed:
            status_after = cfg.status_after_completion()
        series_end = None
        completed = cfg.completed_status()
        if completed and recurrence._finite_count(task) is not None:
            series_end = recurrence.SeriesEnd(
                completed,
                cfg.status_after_completion() or cfg.default_status or "open",
                frozenset(s.value for s in cfg.statuses if s.completed),
            )
        plan = recurrence.plan_toggle(
            task, target_day, done, today=today, maintain_due_offset=cfg.maintain_due_offset,
            status_after=status_after, series_end=series_end,
        )
        if plan.noop:
            return {**result, "noop": True, "instance": plan.instance, "recurring": True}

        props = frontmatter.parse(text) or {}
        done_list = _strings(props.get(m["completeInstances"]))
        done_list = [d for d in done_list if d != plan.instance]
        if plan.new_complete:
            done_list.append(plan.instance)
        skipped_before = _strings(props.get(m["skippedInstances"]))
        skipped = [d for d in skipped_before if d != plan.instance]
        sets[m["completeInstances"]] = done_list
        if m["skippedInstances"] in props or skipped:
            sets[m["skippedInstances"]] = skipped
        if plan.recurrence != task.recurrence:
            sets[m["recurrence"]] = plan.recurrence
        if plan.status != task.status:
            sets[m["status"]] = _coerce(plan.status or cfg.default_status)
        if plan.scheduled and plan.scheduled != task.scheduled:
            sets[m["scheduled"]] = plan.scheduled
        if plan.due and plan.due != task.due:
            sets[m["due"]] = plan.due
        if plan.original_date != task.original_date:
            if plan.original_date:
                sets[m["recurrenceOriginalDate"]] = plan.original_date
            else:
                deletes.append(m["recurrenceOriginalDate"])
        sets[m["dateModified"]] = now
        result.update(
            done=plan.new_complete, instance=plan.instance, recurring=True,
            next=recurrence.date_part(plan.scheduled) if plan.scheduled != task.scheduled else None,
        )

    try:
        updated = frontmatter.edit(text, sets, deletes)
    except frontmatter.FrontmatterError as exc:
        log.warning("Left %s alone: %s", rel, exc)
        raise ActionError(f"I couldn't update that note safely, so I left it alone. {exc}", 422) from None
    frontmatter.write_file(path, updated, raw, info)
    vault.invalidate(rel)
    log.info("%s %s%s", "Completed" if result["done"] else "Reopened", rel, f" ({instance})" if instance else "")
    return result
