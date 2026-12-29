"""Command line, run as the service's own user: sudo -u voice-apps voice-apps <command>.

    voice-apps setup-code [--minutes 60]  a one-time code that opens the setup wizard, and the address to open (the previous
                                          code stops working). --if-needed: only while CUCM is not set up yet
    voice-apps settings                   every setting of the pages: its value, and where it comes from (never a password);
                                          --ready: only whether CUCM is set up and answers the
                                          service (exit status 0, else 1)
    voice-apps check                      test CUCM (AXL, UDS, the administrators) and the database
    voice-apps phones                     CUCM's phones, their users and addresses, as the applications get them
    voice-apps admins                     who may log in to the applications: the administrators, and how many users
    voice-apps admins test axluser        what an account may do, then its password with CUCM, as the login page does
    voice-apps serve                      the service (voice-apps.service runs it)

The settings are changed on the pages only: no command changes one.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

import voiceapps
from voiceapps import config as config_mod
from voiceapps.config import (
    ACCESS_MENU,
    CUCM_MENU,
    GENERAL_MENU,
    PAGE_SETTINGS,
    USERS_MENU,
    Config,
    ConfigError,
    setting_menu,
)
from voiceapps.cucm import soap
from voiceapps.cucm.admins import (
    APPLICATION,
    END,
    KIND_NAMES,
    Account,
    Accounts,
    admin_roles,
    load_admins,
    load_users,
    name_problem,
    role_warning,
)
from voiceapps.cucm.logins import ACCEPTED, INVALID, NO_ROLE, REFUSED, valid_password
from voiceapps.cucm.phones import read_app_users, read_lines, read_locales, read_phones, read_users
from voiceapps.cucm.risport import MAX_NAMES, RANK
from voiceapps.cucm.uds import UdsNoAccess, valid_userid
from voiceapps.host import SETTINGS, SettingsError, read_settings
from voiceapps.installed import PRESETS, Installed
from voiceapps.private import Sockets, server_config
from voiceapps.products import APPS_DIR
from voiceapps.readings import Readings
from voiceapps.secrets import SecretError
from voiceapps.server import CUCM_PASSWORD, Clients, State, connect, create_app, setup_needs
from voiceapps.store import Store, StoreError
from voiceapps.web.access import open_to_users

log = logging.getLogger("voiceapps")

DATABASE = Path("/var/lib/voice-apps/voice-apps.db")
PHONES = "phones.db"  # beside it: the copy of what was read in CUCM for the applications (readings.Copy)
SOCKET = Path("/run/voice-apps/http.sock")  # Apache's: its folder is open to the group voice-apps only
SETUP_MINUTES_MAX = 24 * 60
READY_SECONDS = 30.0  # what a service just started has, to read the administrators in CUCM


def refuse_root(database: Path) -> None:
    """As root, refuse to open a database that belongs to another user (the voice-apps user): files root would leave next
    to it (its -wal and -shm) could stop the service."""
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None or geteuid() != 0:
        return
    try:
        owner = database.parent.stat().st_uid
    except OSError:
        return  # not there yet: nothing of the service's to spoil
    if owner != 0:
        raise ConfigError(f"run voice-apps as the owner of {database.parent} (sudo -u voice-apps voice-apps ...), not as "
                          "root")


class Context:
    """What the commands work with; the connections to CUCM only when a command needs them."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.settings_file = Path(args.settings_file)
        self.host = read_settings(self.settings_file)
        self.url = f"https://{self.host.host}"
        self.database = Path(args.database)
        refuse_root(self.database)
        self.store = Store(self.database)
        try:
            self.cfg = config_mod.build(self.store.settings())
        except BaseException:
            self.store.close()
            raise
        self._clients: Clients | None = None

    @property
    def needs(self) -> list[str]:
        """What CUCM lacks to be used; empty when it is set up."""
        return setup_needs(self.cfg, self.store)

    @property
    def clients(self) -> Clients:
        if self._clients is None:
            if self.needs:
                raise ConfigError(f"CUCM is not set up yet ({', '.join(self.needs)} missing): {self.setup_where}")
            self._clients = connect(self.cfg, self.store.secret(CUCM_PASSWORD) or "")
        return self._clients

    @property
    def setup_where(self) -> str:
        return f"open {self.url}/voice-apps/setup with a code from \"voice-apps setup-code\""

    async def admins(self) -> Accounts:
        return await load_admins(self.clients.axl, self.cfg.web.admin_groups, self.cfg.web.admin_users)

    async def users(self) -> Accounts:
        """The users; none, and CUCM is not asked, without a group."""
        groups = self.cfg.web.user_groups
        return await load_users(self.clients.axl, groups) if groups else Accounts({}, 0)

    async def aclose(self) -> None:
        if self._clients is not None:
            await self._clients.axl.aclose()
            await self._clients.ris.aclose()
        self.store.close()


# ----- setup and settings ---------------------------------------------------


def _operator() -> str:
    """Who ran the command, as the log names them."""
    return f"{os.environ.get('SUDO_USER') or os.environ.get('USER') or '?'} (command line)"


async def cmd_setup_code(args: argparse.Namespace, ctx: Context) -> int:
    """A one-time code that opens the setup wizard: printed here once, kept only as a digest, never logged; a new code
    replaces the previous one. On a server that is set up, the code opens the wizard all the same: the way back in when
    nobody can log in any more."""
    if not 1 <= args.minutes <= SETUP_MINUTES_MAX:
        raise ConfigError(f"--minutes must be 1 to {SETUP_MINUTES_MAX}")
    if args.if_needed and not ctx.needs:  # an upgrade (deploy/install.sh)
        print("CUCM is set up: no setup code needed (\"voice-apps setup-code\" prints one when nobody can log in any more)")
        return 0
    had = ctx.store.setup_code_valid()
    code = ctx.store.new_setup_code(args.minutes * 60)
    log.warning("%s issued a one-time code for the setup wizard, valid %d minute(s)%s", _operator(), args.minutes,
                "; the previous one no longer works" if had else "")
    zone = ZoneInfo(ctx.cfg.web.timezone) if ctx.cfg.web.timezone else None
    until = (datetime.now().astimezone() + timedelta(minutes=args.minutes)).astimezone(zone)
    print(f"Setup code: {code}")
    print(f"Open {ctx.url}/voice-apps/setup and type it there before {until:%H:%M %Z} ({args.minutes} min).")
    print("Only the last code printed works, until the setup is done. Open it at exactly that address (not by IP address: "
          "the forms would be refused).")
    if ctx.needs:
        print(f"Not set up yet: {', '.join(ctx.needs)}.")
    else:
        print("CUCM is set up: the wizard starts from the current settings.")
    return 0


def _printable(text: str) -> str:
    """A value for the terminal: control characters as escapes, never sent as they are."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def setting_text(cfg: Config, key: str) -> str:
    """A setting's value, for the terminal (a certificate: how many; it is long)."""
    section, name = key.split(".", 1)
    value: Any = getattr(getattr(cfg, section), name)
    if key.endswith("_pem") and value:
        return f"{value.count('-----BEGIN CERTIFICATE-----')} PEM certificate(s)"
    return _printable(json.dumps(list(value) if isinstance(value, tuple) else value, ensure_ascii=False))


def _set_text(info: tuple[str, str | None] | None) -> str:
    return "not set" if info is None else f"set {info[0]}" + (f" by {info[1]}" if info[1] else "")


def _readiness(ctx: Context) -> str:
    return f"CUCM is not set up yet ({', '.join(ctx.needs)} missing): {ctx.setup_where}" if ctx.needs else "CUCM is set up."


async def health() -> dict[str, Any] | None:
    """What the running service says of itself (server.State.health), or None."""
    try:
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=str(SOCKET)), timeout=5) as client:
            return (await client.get("http://voice-apps/health")).json()
    except (httpx.HTTPError, ValueError):
        return None


async def cmd_ready(ctx: Context) -> int:
    """For an application's installer: is CUCM set up, and does it answer the service with these settings? A certificate
    or a password CUCM no longer has would stop the application too. Nothing is asked of CUCM here."""
    if ctx.needs:
        print(_readiness(ctx))
        return 1
    until = time.monotonic() + READY_SECONDS
    while True:
        found = await health()
        if found is not None and found.get("ready"):
            print(f"{_readiness(ctx)} It answers.")
            return 0
        problem = str((found or {}).get("cucm") or "")
        if problem not in ("", "ok") or time.monotonic() >= until:
            break
        await asyncio.sleep(1)
    print("The service voice-apps does not answer (systemctl status voice-apps)." if found is None else
          f"CUCM is set up, but voice-apps cannot use it: {_printable(problem)}. See {CUCM_MENU} on {ctx.url}/ "
          "(nobody can log in: voice-apps setup-code).")
    return 1


async def cmd_settings(args: argparse.Namespace, ctx: Context) -> int:
    """Every setting, its value and where it comes from. Nothing is asked of CUCM."""
    if args.ready:
        return await cmd_ready(ctx)
    cfg, info = ctx.cfg, ctx.store.setting_info()
    print(f"Host file  {ctx.settings_file}: {ctx.host.host}")
    print(f"Database   {ctx.database}")
    for menu in (CUCM_MENU, ACCESS_MENU, USERS_MENU, GENERAL_MENU):
        print(f"\n{menu}")
        for key in PAGE_SETTINGS:
            if setting_menu(key) == menu:
                where = _set_text(info[key]) if key in info else "default"
                print(f"  {key:<30} {setting_text(cfg, key):<34} {where}")
        if menu == CUCM_MENU:
            print(f"  {'the password':<30} {'':<34} {_set_text(ctx.store.secret_info(CUCM_PASSWORD))}")
            if cfg.cucm.renewed_pem:
                print(f"  {'CUCM certificate, renewed':<30} {setting_text(cfg, config_mod.RENEWED):<34} "
                      f"{_set_text(info.get(config_mod.RENEWED))}")
    print(f"\n{_readiness(ctx)}")
    return 0


# ----- CUCM -------------------------------------------------------------------


async def cmd_check(args: argparse.Namespace, ctx: Context) -> int:
    """Test CUCM and the database; 1 when CUCM is not set up yet."""
    counts = Counter(ctx.cfg.origins.values())
    print(f"Voice Apps     {voiceapps.__version__} (level {voiceapps.LEVEL}) on {ctx.host.host}")
    print(f"Database       {ctx.database}: OK, {counts['database']} setting(s), {counts['default']} at their default")
    if ctx.needs:
        print(f"CUCM           not set up yet ({', '.join(ctx.needs)} missing): {ctx.setup_where}")
        return 1
    version = await ctx.clients.axl.ccm_version()
    print(f"AXL            {ctx.clients.axl.url}  OK as {ctx.cfg.cucm.api_user}, CUCM {version}")
    uds = ctx.clients.uds
    print(f"UDS            {uds.base}/  OK, version {await uds.version()} (end users' logins)")
    admins = await ctx.admins()
    print(f'Administrators {len(admins)} account(s) may log in (see "voice-apps admins")')
    users = await ctx.users()
    print(f"Users          {f'{len(users)} active end user(s) may log in' if ctx.cfg.web.user_groups else 'none'} ({USERS_MENU})")
    for note in (*admins.notes, *users.notes):
        print(f"               WARNING: {note}")
    return 0


def _by_phone(controlled: dict[str, list[str]]) -> dict[str, list[str]]:
    """Who controls each phone, from the phones that each one controls."""
    found: dict[str, list[str]] = {}
    for user, names in controlled.items():
        for name in names:
            found.setdefault(name, []).append(user)
    return found


async def cmd_phones(args: argparse.Namespace, ctx: Context) -> int:
    """CUCM's phones as the applications get them: the account's rights are tried, one reading of each. It asks CUCM
    itself: what the service has read is not shown."""
    phones = await read_phones(ctx.clients.axl)
    users, app_users = _by_phone(await read_users(ctx.clients.axl)), _by_phone(await read_app_users(ctx.clients.axl))
    locales = (await read_locales(ctx.clients.axl))["phones"]
    lines = await read_lines(ctx.clients.axl)
    print(f"AXL        {len(phones)} phone(s), {len(lines)} line(s), {len(users)} phone(s) controlled by end users, "
          f"{len(app_users)} by application users")
    found: dict[str, Any] = {}
    quiet: set[str] = set()
    names = [p["name"] for p in phones]
    status = 0
    for start in range(0, len(names), MAX_NAMES):
        try:
            answer = await ctx.clients.ris.ask(names[start : start + MAX_NAMES])
        except (soap.CucmError, httpx.TransportError) as exc:
            print(f"RisPort70  ERROR: {exc}")
            status = 1
            break
        found |= answer.phones
        quiet |= answer.quiet
        for problem in answer.problems:
            print(f"RisPort70  WARNING: {problem}")
    print(f"RisPort70  {sum(r.status in RANK for r in found.values())} phone(s) registered")
    if quiet := quiet - {r.node for r in found.values()}:
        print(f"RisPort70  NOTE: {', '.join(sorted(quiet))} gave no phone: it has none, or it did not answer. Its phones "
              'would then show as "not registered"')
    print()
    for phone in phones:
        reg = found.get(phone["name"].upper())
        where = "not registered" if reg is None else " ".join([reg.status, *reg.ips])
        who = ", ".join(filter(None, [phone["owner"] and f"owner {phone['owner']}",
                                      users.get(phone["name"]) and f"controlled by {', '.join(users[phone['name']])}",
                                      app_users.get(phone["name"]) and "controlled by application user(s) "
                                      + ", ".join(app_users[phone["name"]])]))
        print(_printable("  ".join(filter(None, [f"{phone['name']:<16}", f"{phone['model']} {phone['protocol']}",
                                                 locales.get(phone["name"], ""), where, who]))))
    return status


UNCHECKABLE_ID = ('CUCM cannot be asked about this user ID ("/", ":", "\\" or control characters, or too long), so this '
                  "account cannot log in")


async def cmd_admins(args: argparse.Namespace, ctx: Context) -> int:
    """Who may log in, as read from CUCM, and how each password is checked. No password is checked here."""
    web = ctx.cfg.web
    print(f"Groups    {', '.join(web.admin_groups) or 'none'}   ({ACCESS_MENU})")
    print(f"Accounts  {', '.join(web.admin_users) or 'none'}")
    admins = await ctx.admins()
    roles: dict[str, tuple[str, ...]] | None = {}
    if len(admins):
        try:  # only hints: the list is shown without them if they cannot be read
            roles = await admin_roles(ctx.clients.axl, admins, web.admin_groups, web.admin_users)
        except (soap.CucmError, httpx.HTTPError) as exc:
            roles = None
            print(f"          (roles could not be read, so no role hints: {exc})")
    print()
    if not len(admins):
        print(f"Nobody may log in: {ctx.setup_where}.")
    for admin in admins:
        via = [*admin.groups, *(["Administrator Accounts"] if admin.named else [])]
        name = f"  {admin.display_name}" if admin.kind == END and admin.display_name != admin.userid else ""
        print(f"{admin.userid}{name}")
        print(f"    {KIND_NAMES[admin.kind]}, password checked by {admin.check}, administrator through: {', '.join(via)}")
        warning = None if roles is None else role_warning(admin, roles.get(admin.key, ()))
        if warning:
            print(f"    WARNING: {warning}")
        if not valid_userid(admin.userid):
            print(f"    WARNING: {UNCHECKABLE_ID}")
        if admin.key == ctx.cfg.cucm.api_user.casefold():
            print("    NOTE: also the applications' own AXL account")
    users = await ctx.users()
    if web.user_groups:  # how many: there may be thousands; "admins test" looks one up
        print(f"\nUsers     {len(users)} active end user(s) in: {', '.join(web.user_groups)}   ({USERS_MENU})")
        print(f"          {_opened(args, ctx)}")
    for note in (*admins.notes, *users.notes):
        print(f"WARNING: {note}")
    return 0


def _opened(args: argparse.Namespace, ctx: Context) -> str:
    """What the users may open, as a line says it."""
    state = State(ctx.store, ctx.url, installed=Installed(Path(args.apps_dir), Path(args.presets)))
    names = ", ".join(p.name for p in open_to_users(state))
    return f"open to users: {names}" if names else "no application is open to users: they cannot log in"


async def _role_missing(ctx: Context, account: Account, typed: str) -> str | None:
    """What the roles in CUCM let one fear for this account's password check."""
    if name_problem(typed) is not None:
        return None
    try:
        roles = await admin_roles(ctx.clients.axl, Accounts({account.key: account}, 0), (), (typed,))
    except (soap.CucmError, httpx.HTTPError) as exc:
        return f"its roles could not be read: {exc}"
    return role_warning(account, roles.get(account.key, ()))


LOCKOUT_WARNINGS = {
    APPLICATION: (
        "This sends the password to CUCM once, as the login page does. A wrong password counts as a\n"
        "failed logon of the account in CUCM's credential policy (the Default Credential Policy locks\n"
        "an account after 5 failures within 30 minutes, for 30 minutes)."
    ),
    END: (
        "This sends the password to CUCM once, as the login page does. CUCM checks an LDAP user's\n"
        "password with the directory (AD or LDS): a wrong one counts toward that directory's lockout\n"
        "policy, which may lock after fewer failures. A local end user follows CUCM's credential policy."
    ),
}


async def cmd_admins_test(args: argparse.Namespace, ctx: Context) -> int:
    """What one account may do, and why; then its password with CUCM, exactly as the login page does: with the check of its
    kind, once."""
    admin = (await ctx.admins()).get(args.userid)
    if admin is not None:
        via = [*admin.groups, *(["Administrator Accounts"] if admin.named else [])]
        print(f"{admin.userid}: administrator, through: {', '.join(via)}")
    else:
        admin = (await ctx.users()).get(args.userid)
        if admin is None:
            print(f"{args.userid}: neither an administrator ({ACCESS_MENU}) nor a user ({USERS_MENU}). The login page refuses "
                  "it without asking CUCM, so no password is asked here either.", file=sys.stderr)
            return 1
        print(f"{admin.userid}: user, not an administrator, through: {', '.join(admin.groups)}; {_opened(args, ctx)}")
    if warning := await _role_missing(ctx, admin, args.userid):
        print(f"WARNING: {warning}")
    if not valid_userid(admin.userid):
        print(f"{admin.userid}: {UNCHECKABLE_ID}. Nothing asked, nothing sent.", file=sys.stderr)
        return 1
    if not sys.stdin.isatty():
        raise ConfigError("run this command in a terminal: it asks for the password")
    print(f"{admin.userid}: {KIND_NAMES[admin.kind]}, password checked by {admin.check}.")
    print(LOCKOUT_WARNINGS[admin.kind])
    if admin.key == ctx.cfg.cucm.api_user.casefold():
        print(f"{admin.userid} is also the applications' own AXL account: if CUCM locks it, nobody can log in and nothing\n"
              "reads CUCM until the lock is over.")
    try:
        password = getpass.getpass(f"Password of {admin.userid} (empty: cancel): ")
    except (EOFError, KeyboardInterrupt):
        password = ""
    if not password:
        print("\ncancelled: nothing sent")
        return 1
    outcome, detail = INVALID, ""
    try:
        if not valid_password(password):
            pass  # not sent, for either kind
        elif admin.kind == APPLICATION:
            result = await ctx.clients.axl_login.check(admin.userid, password)
            outcome = result.outcome
            detail = f", CUCM {result.cucm_version}" if result.accepted else ""
        else:
            try:
                user = await ctx.clients.uds.authenticate(admin.userid, password)
            except UdsNoAccess:
                outcome = NO_ROLE
            else:
                outcome = REFUSED if user is None else ACCEPTED
                detail = f" ({user.display_name})" if user is not None else ""
    finally:
        del password
    messages = {
        ACCEPTED: f"accepted by CUCM{detail}: this account can log in",
        REFUSED: "refused by CUCM: wrong password, account locked, or password expired"
        + (" (or, if CUCM answers so, no AXL role)" if admin.kind == APPLICATION else ""),
        NO_ROLE: "the password is right, but CUCM refuses the check: the account lacks the role "
        + ("\"Standard AXL API Access\" (or another AXL role)" if admin.kind == APPLICATION
           else "\"Standard CCM End Users\""),
        INVALID: "not sent: this password cannot be a CUCM password (control characters or too long)",
    }
    print(messages[outcome])
    return 0 if outcome == ACCEPTED else 1


# ----- serve ----------------------------------------------------------------


def serve(args: argparse.Namespace, ctx: Context) -> int:
    import uvicorn  # noqa: PLC0415 - only the service needs it

    from voiceapps.web.views import AdminViews  # noqa: PLC0415

    installed = Installed(Path(args.apps_dir), Path(args.presets))
    if ctx.needs:
        log.warning("setup mode: CUCM is not set up yet (%s missing): %s", ", ".join(ctx.needs), ctx.setup_where)
    # Its clients are made in the server's own event loop (create_app's lifespan runs in it).
    state = State(ctx.store, ctx.url, publisher=ctx.host.publisher, installed=installed,
                  readings=Readings(ctx.database.with_name(PHONES)))
    if args.listen:  # a test, on this machine only: the pages still ask for Apache's HTTPS header
        host, _, port = args.listen.rpartition(":")
        if host != "127.0.0.1" or not port.isdigit():
            raise ConfigError("--listen takes an address of this machine: 127.0.0.1:<port>")
        where: dict[str, Any] = {"host": host, "port": int(port)}
    else:
        where = {"uds": str(SOCKET)}
    app = create_app(state, AdminViews(state, over_tcp=bool(args.listen)), sockets=Sockets(state))
    # A request in progress finishes within the unit's TimeoutStopSec=30.
    uvicorn.Server(server_config(app, timeout_graceful_shutdown=25, **where)).run()
    return 0


# ----- argument parsing -----------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="voice-apps", description="Voice Apps: the applications' common login and CUCM "
                                                                    "settings.")
    parser.add_argument("--version", action="version", version=f"{voiceapps.__version__} (level {voiceapps.LEVEL})")
    parser.add_argument("-v", "--verbose", action="store_true", help="show progress messages")
    # The places deploy/install.sh uses; others are for a test.
    parser.add_argument("--settings-file", default=str(SETTINGS), help=argparse.SUPPRESS)
    parser.add_argument("--database", default=str(DATABASE), help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("setup-code", help="print a one-time code that opens the setup wizard")
    p.add_argument("--minutes", type=int, default=60, help="how long it works (default: 60)")
    p.add_argument("--if-needed", action="store_true", help="only while CUCM is not set up yet: the installer uses it")
    p.set_defaults(func=cmd_setup_code)
    p = sub.add_parser("settings", help="every setting: its value and where it comes from (never a password)")
    p.add_argument("--ready", action="store_true", help="only whether CUCM is set up and answers the service: exit status 0, else 1")
    p.set_defaults(func=cmd_settings)
    sub.add_parser("check", help="test CUCM and the database").set_defaults(func=cmd_check)
    sub.add_parser("phones", help="CUCM's phones, as the applications get them").set_defaults(func=cmd_phones)
    a = sub.add_parser("admins", help="who may log in (read from CUCM)")
    _where_products(a)
    a.set_defaults(func=cmd_admins)
    p = a.add_subparsers(dest="action").add_parser(
        "test", help="what one account may do, and its password with CUCM, as the login page does (asks for it)")
    p.add_argument("userid")
    p.set_defaults(func=cmd_admins_test)
    p = sub.add_parser("serve", help="run the service")
    p.add_argument("--listen", default="", help=argparse.SUPPRESS)
    _where_products(p)
    p.set_defaults(func=None)
    return parser


def _where_products(parser: argparse.ArgumentParser) -> None:
    """Where the installed applications' product files are; others are for a test."""
    parser.add_argument("--apps-dir", default=str(APPS_DIR), help=argparse.SUPPRESS)
    parser.add_argument("--presets", default=str(PRESETS), help=argparse.SUPPRESS)


async def _run(args: argparse.Namespace, ctx: Context) -> int:
    try:
        return await args.func(args, ctx)
    finally:
        await ctx.aclose()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    serving = args.command == "serve"
    logging.basicConfig(
        level=logging.INFO if args.verbose or serving else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s" if serving else "%(levelname)s %(message)s",  # journald dates it
    )
    # httpx logs every request URL at INFO; keep that out of normal output.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        ctx = Context(args)
        return serve(args, ctx) if serving else asyncio.run(_run(args, ctx))
    except (ConfigError, SettingsError, SecretError, soap.CucmError, StoreError) as exc:
        print(f"error: {exc}", file=sys.stderr)
    except httpx.TransportError as exc:
        print(f"error: cannot reach CUCM: {exc}", file=sys.stderr)
    except httpx.InvalidURL as exc:
        print(f"error: invalid CUCM address ({CUCM_MENU}): {exc}", file=sys.stderr)
    except sqlite3.Error as exc:
        print(f"error: database {exc}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
