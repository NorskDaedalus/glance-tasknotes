"""Date helpers that follow TaskNotes' conventions.

TaskNotes stores dates as plain text: ``2026-12-21`` or ``2026-12-21T09:30`` (optionally with
seconds and a UTC offset). A day is the calendar date in the vault's time zone.
"""
from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Optional, Tuple

try:  # pragma: no cover - zoneinfo is in the standard library from Python 3.9
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
DATETIME_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})?$"
)
DATE_PREFIX_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?=$|[T ])")


def resolve_timezone(name: Optional[str] = None) -> tzinfo:
    """Return the time zone to use for "today".

    ``name`` wins when given (and must be valid). Otherwise the ``TZ`` variable is tried, and
    finally the machine's local time.
    """
    if name:
        if ZoneInfo is None:
            raise ValueError("Named time zones need Python 3.9+ (and the tzdata package on Windows)")
        try:
            return ZoneInfo(name)
        except Exception as exc:  # ZoneInfoNotFoundError, ValueError
            raise ValueError(f"Unknown time zone {name!r}. Use an IANA name such as Europe/Berlin.") from exc
    env = os.environ.get("TZ", "").strip().lstrip(":")
    if env and ZoneInfo is not None:
        try:
            return ZoneInfo(env)
        except Exception:
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def iso(day: date) -> str:
    return day.isoformat()


def parse_day(value: str) -> Optional[date]:
    """Parse a strict ``YYYY-MM-DD`` string."""
    m = DATE_RE.match(value.strip()) if isinstance(value, str) else None
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _offset(text: str) -> tzinfo:
    if text == "Z":
        return timezone.utc
    sign = 1 if text[0] == "+" else -1
    digits = text[1:].replace(":", "")
    return timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:4])))


def split_stamp(value, tz: Optional[tzinfo] = None) -> Optional[Tuple[date, Optional[str]]]:
    """Split a TaskNotes date or date-time into ``(day, "HH:MM" or None)``.

    Strings that carry a UTC offset are converted into ``tz`` first; floating times are read as written.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if DATE_RE.match(text):
        day = parse_day(text)
        return (day, None) if day else None
    m = DATETIME_RE.match(text)
    if m:
        y, mo, d, h, mi, sec, off = m.groups()
        try:
            if off:
                moment = datetime(int(y), int(mo), int(d), int(h), int(mi), int(sec or 0), tzinfo=_offset(off))
                if tz is not None:
                    moment = moment.astimezone(tz)
                return moment.date(), f"{moment.hour:02d}:{moment.minute:02d}"
            return date(int(y), int(mo), int(d)), f"{int(h):02d}:{int(mi):02d}"
        except ValueError:
            return None
    m = DATE_PREFIX_RE.match(text)  # be forgiving about unusual suffixes, like TaskNotes' getDatePart
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), None
        except ValueError:
            return None
    return None


def day_of(value, tz: Optional[tzinfo] = None) -> Optional[date]:
    parts = split_stamp(value, tz)
    return parts[0] if parts else None


def time_of(value, tz: Optional[tzinfo] = None) -> Optional[str]:
    parts = split_stamp(value, tz)
    return parts[1] if parts else None


def today(tz: tzinfo) -> date:
    return datetime.now(tz).date()


def timestamp(tz: tzinfo) -> str:
    """A ``dateModified`` value in the exact shape TaskNotes writes: 2026-12-21T17:30:00.123-05:00."""
    return datetime.now(tz).isoformat(timespec="milliseconds")


def format_clock(hhmm: str, hour_cycle: str = "24h") -> str:
    h, m = int(hhmm[:2]), hhmm[3:5]
    if hour_cycle == "12h":
        return f"{(h % 12) or 12}:{m} {'AM' if h < 12 else 'PM'}"
    return f"{h:02d}:{m}"
