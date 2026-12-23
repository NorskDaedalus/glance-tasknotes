"""Read a note's YAML frontmatter and change single properties without touching anything else.

Obsidian users keep comments, key order and quoting style in their notes, so this module never
re-serialises the whole block. It finds the lines that belong to one top-level property and
replaces only those. Every edit is then re-parsed and compared with the original: if any other
property would change, the edit is refused.
"""
from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

import yaml


class FrontmatterError(Exception):
    """The note's frontmatter can't be edited safely."""


class ConflictError(Exception):
    """The file changed on disk while it was being edited."""


_MISSING = object()


class _Loader(yaml.SafeLoader):
    """SafeLoader tuned to how Obsidian reads properties: dates stay text, only true/false are booleans."""


_Loader.yaml_implicit_resolvers = {
    ch: [
        (tag, rx)
        for tag, rx in resolvers
        if tag not in ("tag:yaml.org,2002:timestamp", "tag:yaml.org,2002:bool")
    ]
    for ch, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"), list("tTfF")
)

_OPEN_RE = re.compile(r"\A\ufeff?---[ \t]*\r?\n")
_CLOSE_RE = re.compile(r"^(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)", re.MULTILINE)
_KEY_RE = re.compile(
    r"""^(?P<key>"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s#'"\[\]{}&*!|>%@`,?:-][^:\r\n]*?|-[^\s:\r\n][^:\r\n]*?)"""
    r"""[ \t]*:(?=[ \t]|\r?\n|$)"""
)
_SEQ_ITEM_RE = re.compile(r"-(?:[ \t]|\r?\n|$)")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?$"
)
_PLAIN = re.compile(r"^[A-Za-z_][A-Za-z0-9 _\-./=;:,+()@]*$")
_RESERVED = {"true", "false", "yes", "no", "on", "off", "y", "n", "null", "~"}


@dataclass(frozen=True)
class Span:
    start: int  # first character after the opening ``---`` line
    end: int  # first character of the closing ``---`` line
    newline: str


def locate(text: str) -> Optional[Span]:
    opening = _OPEN_RE.match(text)
    if not opening:
        return None
    closing = _CLOSE_RE.search(text, opening.end())
    if not closing:
        return None
    return Span(opening.end(), closing.start(), "\r\n" if opening.group(0).endswith("\r\n") else "\n")


def parse_block(block: str) -> Optional[Dict[Any, Any]]:
    try:
        data = yaml.load(block, Loader=_Loader)  # noqa: S506 - _Loader derives from SafeLoader
    except yaml.YAMLError:
        return None
    if data is None:
        return {}
    return data if isinstance(data, dict) else None


def parse(text: str) -> Optional[Dict[Any, Any]]:
    """Return the note's properties, or None when it has no (valid) frontmatter."""
    span = locate(text)
    return None if span is None else parse_block(text[span.start : span.end])


def scalar(value: Any) -> str:
    """Render one YAML scalar the way TaskNotes/Obsidian would write it."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value)
    if _ISO_DATE.match(text) or _ISO_DATETIME.match(text):
        return text
    if (
        _PLAIN.match(text)
        and not text.endswith((" ", ":"))
        and ": " not in text
        and " #" not in text
        and text.lower() not in _RESERVED
    ):
        return text
    return json.dumps(text, ensure_ascii=False)


@dataclass
class _Block:
    key: Any
    key_text: str
    start: int
    end: int  # exclusive


def _logical_key(key_text: str) -> Any:
    if key_text[:1] in ("'", '"'):
        try:
            return yaml.load(key_text, Loader=_Loader)  # noqa: S506
        except yaml.YAMLError:
            return key_text
    return key_text.strip()


def _blocks(lines: List[str]) -> List[_Block]:
    """Find each top-level property: its key line plus the indented lines and list items under it."""
    found: List[_Block] = []
    i, n = 0, len(lines)
    while i < n:
        match = _KEY_RE.match(lines[i])
        if not match:
            i += 1
            continue
        last, j = i, i + 1
        while j < n:
            line = lines[j]
            if not line.strip():
                j += 1
            elif line[0] in " \t" or _SEQ_ITEM_RE.match(line):
                last = j
                j += 1
            else:
                break
        key_text = match.group("key")
        found.append(_Block(_logical_key(key_text), key_text, i, last + 1))
        i = last + 1
    return found


def _render(key_text: str, value: Any, newline: str) -> List[str]:
    if isinstance(value, (list, tuple)):
        if not value:
            return [f"{key_text}: []{newline}"]
        return [f"{key_text}:{newline}"] + [f"  - {scalar(item)}{newline}" for item in value]
    return [f"{key_text}: {scalar(value)}{newline}"]


def edit(text: str, sets: Dict[str, Any], deletes: Iterable[str] = ()) -> str:
    """Return ``text`` with the given top-level properties set or removed and nothing else changed."""
    span = locate(text)
    if span is None:
        raise FrontmatterError("The note has no frontmatter block.")
    block = text[span.start : span.end]
    before = parse_block(block)
    if before is None:
        raise FrontmatterError("The note's frontmatter isn't valid YAML, so it was left untouched.")

    deletes = [key for key in deletes if key not in sets]
    lines = block.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += span.newline
    by_key: Dict[Any, List[_Block]] = {}
    for found in _blocks(lines):
        by_key.setdefault(found.key, []).append(found)
    for key in list(sets) + deletes:
        if len(by_key.get(key, [])) > 1:
            raise FrontmatterError(f"Property {key!r} appears more than once.")

    operations: List[Tuple[int, int, List[str]]] = []
    appended: List[str] = []
    for key, value in sets.items():
        existing = by_key.get(key)
        if existing:
            operations.append((existing[0].start, existing[0].end, _render(existing[0].key_text, value, span.newline)))
        elif key in before:
            raise FrontmatterError(f"Couldn't find where property {key!r} is written.")
        else:
            appended += _render(scalar(key), value, span.newline)
    for key in deletes:
        existing = by_key.get(key)
        if existing:
            operations.append((existing[0].start, existing[0].end, []))
        elif key in before:
            raise FrontmatterError(f"Couldn't find where property {key!r} is written.")
    for start, end, replacement in sorted(operations, key=lambda op: -op[0]):
        lines[start:end] = replacement
    lines += appended

    new_block = "".join(lines)
    after = parse_block(new_block)
    if after is None:
        raise FrontmatterError("The edit would have produced invalid YAML, so it was not saved.")
    for key in set(before) | set(after):
        if key in sets:
            expected = list(sets[key]) if isinstance(sets[key], (list, tuple)) else sets[key]
            if after.get(key, _MISSING) != expected:
                raise FrontmatterError(f"Property {key!r} didn't round-trip, so the edit was not saved.")
        elif key in deletes:
            if key in after:
                raise FrontmatterError(f"Property {key!r} couldn't be removed cleanly, so the edit was not saved.")
        elif before.get(key, _MISSING) != after.get(key, _MISSING):
            raise FrontmatterError(f"The edit would have altered {key!r}, so it was not saved.")
    return text[: span.start] + new_block + text[span.end :]


def read_file(path: str) -> Tuple[str, bytes, os.stat_result]:
    with open(path, "rb") as handle:
        raw = handle.read()
        info = os.fstat(handle.fileno())
    return raw.decode("utf-8"), raw, info


def write_file(path: str, text: str, original: bytes, info: os.stat_result) -> None:
    """Replace the file atomically, unless it changed since ``original`` was read."""
    real = os.path.realpath(path)
    with open(real, "rb") as handle:
        if handle.read() != original:
            raise ConflictError("The note changed while it was being updated.")
    folder = os.path.dirname(real)
    fd, temp_path = tempfile.mkstemp(prefix="." + os.path.basename(real) + ".", suffix=".tmp", dir=folder)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, stat.S_IMODE(info.st_mode))
        try:
            os.chown(temp_path, info.st_uid, info.st_gid)
        except (AttributeError, OSError):
            pass  # only possible when running as root; otherwise the owner is already us
        os.replace(temp_path, real)
    except BaseException:
        try:
            os.unlink(temp_path)
        except FileNotFoundError:
            pass
        raise
