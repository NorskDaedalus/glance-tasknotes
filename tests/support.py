"""Shared helpers: a sample vault with fixed dates, and a frozen clock."""
import contextlib
import os
import shutil
import tempfile
from datetime import date, datetime
from unittest import mock

from glance_tasknotes.dates import resolve_timezone
from glance_tasknotes.vault import Vault
from tools.make_sample_vault import build

TZ_NAME = "America/New_York"
TODAY = date(2026, 12, 21)  # a Monday
STAMP = "2026-12-21T12:34:56.789-05:00"


def sample_vault(case, **options):
    root = tempfile.mkdtemp()
    case.addCleanup(shutil.rmtree, root, True)
    build(root, datetime(2026, 12, 21, 12, 0, tzinfo=resolve_timezone(TZ_NAME)))
    return Vault(root, time_zone=TZ_NAME, **options)


def read(vault, rel):
    with open(os.path.join(vault.root, rel), encoding="utf-8", newline="") as handle:
        return handle.read()


def write(vault, rel, text):
    path = os.path.join(vault.root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


@contextlib.contextmanager
def frozen():
    """Pretend it's noon on Monday 21 Dec 2026 wherever the service asks for the time."""
    with contextlib.ExitStack() as stack:
        for module in ("actions", "server"):
            stack.enter_context(mock.patch(f"glance_tasknotes.{module}.today_in", return_value=TODAY))
        stack.enter_context(mock.patch("glance_tasknotes.actions.timestamp", return_value=STAMP))
        yield
