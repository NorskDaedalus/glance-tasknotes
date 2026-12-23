"""Find tasks in an Obsidian vault and keep a cache so repeat renders only re-read changed notes."""
from __future__ import annotations

import logging
import os
import threading
from datetime import tzinfo
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from . import frontmatter, settings as settings_module
from .dates import resolve_timezone
from .settings import SETTINGS_FILE, Settings
from .tasks import Task, build, is_task

log = logging.getLogger(__name__)
_MAX_NOTE_BYTES = 5_000_000


class VaultError(Exception):
    """The vault can't be used (or a request pointed outside it)."""


class Vault:
    def __init__(self, root, time_zone: Optional[str] = None, name: Optional[str] = None):
        self.root = Path(root).expanduser().resolve()
        self.name = name or self.root.name
        self._time_zone_override = time_zone
        self._lock = threading.RLock()
        self._cache: Dict[str, Tuple[int, int, Optional[Task]]] = {}
        self._settings: Optional[Settings] = None
        self._signature: Optional[tuple] = None
        self._warned_zone = False
        if time_zone:
            resolve_timezone(time_zone)  # fail fast on a typo

    # -- health -------------------------------------------------------------------------------
    def problem(self) -> Optional[str]:
        """A human-readable reason the vault can't be read, or None."""
        if not self.root.is_dir():
            return f"I can't find the vault folder at {self.root}. Check the path (or the volume you mounted)."
        if not (self.root / ".obsidian").is_dir():
            return f"{self.root} has no .obsidian folder, so it doesn't look like an Obsidian vault."
        return None

    # -- settings and time --------------------------------------------------------------------
    def settings(self) -> Settings:
        with self._lock:
            signature = tuple(
                self._mtime(self.root / p) for p in (SETTINGS_FILE, Path("mdbase.yaml"))
            )
            if self._settings is None or signature != self._signature:
                self._settings = settings_module.load(self.root)
                self._signature = signature
                self._cache.clear()
                log.info(
                    "TaskNotes settings %s (task tag: %s)",
                    "loaded" if self._settings.found else "not found, using defaults",
                    self._settings.task_tag if self._settings.identification == "tag" else self._settings.property_name,
                )
            return self._settings

    @staticmethod
    def _mtime(path: Path) -> Optional[int]:
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return None

    def tz(self) -> tzinfo:
        name = self._time_zone_override or self.settings().time_zone
        try:
            return resolve_timezone(name)
        except ValueError as exc:
            if not self._warned_zone:
                log.warning("%s Falling back to the server's local time.", exc)
                self._warned_zone = True
            return resolve_timezone(None)

    # -- scanning -----------------------------------------------------------------------------
    def _walk(self, excluded: List[str]) -> Iterator[Tuple[str, str, os.stat_result]]:
        stack = [(str(self.root), "")]
        visited = set()
        while stack:
            folder, prefix = stack.pop()
            real = os.path.realpath(folder)
            if real in visited:
                continue
            visited.add(real)
            try:
                entries = list(os.scandir(folder))
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                rel = prefix + entry.name
                try:
                    if entry.is_dir():
                        if not any(rel == ex or rel.startswith(ex + "/") for ex in excluded):
                            stack.append((entry.path, rel + "/"))
                    elif entry.name.lower().endswith(".md") and entry.is_file():
                        info = entry.stat()
                        if info.st_size <= _MAX_NOTE_BYTES and not any(rel.startswith(ex + "/") for ex in excluded):
                            yield rel, entry.path, info
                except OSError:
                    continue

    def _parse(self, rel: str, path: str, cfg: Settings) -> Optional[Task]:
        try:
            with open(path, "rb") as handle:
                text = handle.read().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        span = frontmatter.locate(text)
        if span is None:
            return None
        block = text[span.start : span.end]
        needle = (cfg.task_tag if cfg.identification == "tag" else cfg.property_name).lower()
        if needle and needle not in block.lower():
            return None  # cheap pre-check so most notes never reach the YAML parser
        data = frontmatter.parse_block(block)
        if data is None or not is_task(data, cfg):
            return None
        return build(rel, data, cfg)

    def tasks(self) -> List[Task]:
        with self._lock:
            cfg = self.settings()
            found: List[Task] = []
            seen = set()
            for rel, path, info in self._walk(cfg.excluded_folders):
                seen.add(rel)
                cached = self._cache.get(rel)
                if cached and cached[0] == info.st_mtime_ns and cached[1] == info.st_size:
                    task = cached[2]
                else:
                    task = self._parse(rel, path, cfg)
                    self._cache[rel] = (info.st_mtime_ns, info.st_size, task)
                if task is not None:
                    found.append(task)
            for rel in [r for r in self._cache if r not in seen]:
                del self._cache[rel]
            return found

    def invalidate(self, rel: str) -> None:
        """Forget a cached note (called after we write to it, in case the file system's clock is coarse)."""
        with self._lock:
            self._cache.pop(rel, None)

    # -- single notes -------------------------------------------------------------------------
    def resolve(self, rel: str) -> str:
        """Turn a vault-relative path into a real path, refusing anything outside the vault."""
        if not isinstance(rel, str) or not rel or "\x00" in rel or "\\" in rel:
            raise VaultError("That isn't a valid note path.")
        full = os.path.normpath(os.path.join(str(self.root), rel))
        root = str(self.root)
        if not full.startswith(root + os.sep):
            raise VaultError("That note is outside the vault.")
        parts = os.path.relpath(full, root).split(os.sep)
        if any(p.startswith(".") for p in parts) or not full.lower().endswith(".md"):
            raise VaultError("That isn't a note I can edit.")
        if not os.path.isfile(full):
            raise VaultError("That note no longer exists. Reload the page.")
        return full

    def read(self, rel: str):
        """Return (task, path, text, raw bytes, stat) read fresh from disk, bypassing the cache."""
        path = self.resolve(rel)
        cfg = self.settings()
        try:
            text, raw, info = frontmatter.read_file(path)
        except UnicodeDecodeError as exc:
            raise VaultError("That note isn't UTF-8 text.") from exc
        data = frontmatter.parse(text)
        if data is None or not is_task(data, cfg):
            raise VaultError("That note isn't a task any more. Reload the page.")
        return build(rel, data, cfg), path, text, raw, info
