"""Command line: ``python -m glance_tasknotes --vault /path/to/vault``."""
from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import sys

from . import __version__
from .dates import iso, today as today_in
from .query import QueryError, parse_query, select
from .recurrence import is_valid
from .server import App, make_server
from .vault import Vault


def _env(name: str, default=None):
    return os.environ.get("TASKNOTES_GLANCE_" + name, default)


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _check(vault: Vault) -> int:
    problem = vault.problem()
    print(f"Vault        {vault.root}  (name: {vault.name})")
    if problem:
        print(f"Problem      {problem}")
        return 1
    cfg, tz = vault.settings(), vault.tz()
    today = today_in(tz)
    ident = f"notes tagged #{cfg.task_tag}" if cfg.identification == "tag" else f"notes with property {cfg.property_name}"
    print(f"TaskNotes    {'settings found' if cfg.found else 'no settings found (using TaskNotes defaults)'}; tasks are {ident}")
    print(f"Statuses     {', '.join(s.value + ('*' if s.completed else '') for s in cfg.statuses)}   (* = completed; ticking sets "
          f"“{cfg.completed_status()}”, unticking sets “{cfg.reopen_status()}”)")
    print(f"Time zone    {tz} - today is {iso(today)}")
    tasks = vault.tasks()
    recurring = [t for t in tasks if t.recurrence]
    broken = [t for t in recurring if not is_valid(t)]
    locked = [t for t in tasks if t.locked]
    print(f"Tasks        {len(tasks)} found, {len(recurring)} repeating"
          f"{f', {len(broken)} with an unreadable rule' if broken else ''}"
          f"{f', {len(locked)} read-only here' if locked else ''}")
    try:
        q = parse_query({}, cfg, today)
        rows = select(tasks, q, cfg, today, tz)
        print(f"Default view {len(rows)} rows for overdue + today")
    except QueryError as exc:  # pragma: no cover
        print(f"Query        {exc}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="glance_tasknotes", description="Serve TaskNotes tasks as a Glance widget.")
    parser.add_argument("--vault", default=_env("VAULT"), help="path to the Obsidian vault (the folder that contains .obsidian)")
    parser.add_argument("--host", default=_env("HOST", "127.0.0.1"), help="address to listen on (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=int(_env("PORT", "8787")), help="port to listen on (default 8787)")
    parser.add_argument("--key", default=_env("KEY"), help="access key Glance must send (recommended)")
    parser.add_argument("--no-auth", action="store_true", default=_env("NO_AUTH") == "1",
                        help="allow listening on a network address without an access key")
    parser.add_argument("--timezone", default=_env("TIMEZONE"), help="IANA time zone for 'today' (default: the vault's, else TZ)")
    parser.add_argument("--vault-name", default=_env("VAULT_NAME"), help="name Obsidian knows the vault by (default: folder name)")
    parser.add_argument("--check", action="store_true", help="print what was found in the vault and exit")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not args.vault:
        parser.error("tell me where the vault is: --vault /path/to/vault (or set TASKNOTES_GLANCE_VAULT)")
    try:
        vault = Vault(args.vault, time_zone=args.timezone, name=args.vault_name)
    except ValueError as exc:
        parser.error(str(exc))
    if args.check:
        return _check(vault)

    if not args.key and not _is_loopback(args.host) and not args.no_auth:
        parser.error(
            f"refusing to listen on {args.host} without an access key, because anyone who can reach the port could tick off your tasks.\n"
            "Set one (for example: export TASKNOTES_GLANCE_KEY=$(openssl rand -hex 16)) and give the same key to Glance,\n"
            "or pass --no-auth if this network is fully trusted."
        )
    server = make_server(App(vault, args.key, local_only=_is_loopback(args.host)), args.host, args.port)
    problem = vault.problem()
    logging.info("glance-tasknotes %s serving %s on http://%s:%d", __version__, vault.root, args.host, args.port)
    if problem:
        logging.warning(problem)
    if not args.key:
        logging.warning("No access key set: fine on localhost, but set TASKNOTES_GLANCE_KEY before exposing the port.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
