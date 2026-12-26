"""The command line:

    cisco-hello serve       the service: systemd runs it
    cisco-hello check       does what it needs answer? Exit status 1 when the common login does not
    cisco-hello settings    every setting, and its value
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sqlite3
import sys
from pathlib import Path

from ciscoapps_client import CiscoApps, Unavailable

from ciscohello.config import PATH, Config, ConfigError, load
from ciscohello.server import APP, State, create_app
from ciscohello.store import Store, StoreError


def refuse_root(config: Config) -> None:
    """A database that root makes or writes may be closed to the service: these commands are for the service's user."""
    folder = config.database.parent
    if hasattr(os, "geteuid") and os.geteuid() == 0 and folder.exists() and folder.stat().st_uid != 0:
        raise ConfigError(f"run it as the service's user: sudo -u {APP} {APP} ...")


def serve(config: Config) -> int:
    import uvicorn

    from ciscohello.web.views import Views

    state = State(config, Store(config.database), CiscoApps(APP))
    # Apache writes the log of the requests, and it alone reaches the socket.
    uvicorn.Server(uvicorn.Config(create_app(state, Views(state)), uds=config.listen_socket, proxy_headers=False,
                                  server_header=False, access_log=False, log_config=None, timeout_keep_alive=75,
                                  timeout_graceful_shutdown=25)).run()
    return 0


def check(config: Config) -> int:
    async def ask() -> tuple[bool, str]:
        apps = CiscoApps(APP)
        try:
            settings = await apps.settings()
            return True, f"Cisco Apps answers; CUCM publisher: {settings.publisher or 'not set up yet'}"
        except Unavailable as problem:
            return False, f"{problem} (systemctl status cisco-apps)"
        finally:
            await apps.aclose()

    answers, text = asyncio.run(ask())
    print(f"Settings file  {config.path}: OK")
    print(f"Login          {text}")
    print(f"Database       {Store(config.database).path}: OK")
    return 0 if answers else 1


def settings(config: Config) -> int:
    greeting = Store(config.database).greeting()
    print(f"In {config.path}:")
    print(f"  database.path       {config.database}")
    print(f"  web.listen_socket   {config.listen_socket}")
    print(f"  web.admin_base_url  {config.admin_base_url}")
    print("On the pages, System > Greeting:")
    print(f"  {greeting.text!r}, set by {greeting.set_by} at {greeting.set_at}" if greeting else "  not set yet")
    return 0


COMMANDS = {"serve": serve, "check": check, "settings": settings}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=APP, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=PATH, help=f"the settings file (default: {PATH})")
    parser.add_argument("command", choices=COMMANDS)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.command == "serve" else logging.ERROR,
                        format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it writes a line for each question to Cisco Apps
    try:
        config = load(args.config)
        refuse_root(config)
        return COMMANDS[args.command](config)
    except (ConfigError, StoreError) as err:
        print(f"error: {err}", file=sys.stderr)
    except sqlite3.Error as err:
        print(f"error: the database: {err}", file=sys.stderr)
    return 2
