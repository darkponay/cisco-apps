"""The running service: the settings in service, the administrators, the users and the sessions kept in memory, the pages
over HTTP, and the applications' private sockets (private.py).

One background job reads in CUCM, every web.admin_refresh_seconds, who is an administrator, then who is a user. The two
lists are never merged, and each has its own age and its own problem: the administrators are read first and put in service
at once, so that nothing that goes wrong with the users ever keeps an administrator out. The last good list is kept if a
read fails. If CUCM refuses the password, it pauses (soap.AuthGuard: one request again every 35 minutes), so that Voice
Apps never locks its account.

Settings apply as soon as they are saved, without a restart (State.apply): a restart would log everyone out of every
application, since the sessions live in memory.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from voiceapps import config as config_mod
from voiceapps.config import Config, ConfigError
from voiceapps.cucm import soap
from voiceapps.cucm.admins import ADMIN_MAX_AGE, STALE, Account, Accounts, Stale, changes, load_admins, load_users
from voiceapps.cucm.axl import AxlClient
from voiceapps.cucm.logins import AxlLogin
from voiceapps.cucm.risport import RisClient
from voiceapps.cucm.uds import UdsClient
from voiceapps.installed import Installed
from voiceapps.readings import Readings
from voiceapps.secrets import SecretError, SecretRefused
from voiceapps.store import Store, StoreError
from voiceapps.web.sessions import SessionStore

if TYPE_CHECKING:
    from voiceapps.web.views import AdminViews

log = logging.getLogger(__name__)

CUCM_PASSWORD = "cucm_password"  # the secret's name: the password of Voice Apps' own CUCM account
RETRY_SECONDS = 30
ADMIN_RELOAD_SECONDS = 10  # at most one on-demand read of the administrators this often
MANY_ADMINS = 20  # more administrators than this is worth a warning (wrong group configured?)
LOG_REPEAT_SECONDS = 3600  # the same failure all along: logged again this often


def setup_needs(cfg: Config, store: Store) -> list[str]:
    """What is missing to log anyone in; not empty: setup mode (the setup wizard sets these)."""
    needs = []
    if not cfg.cucm.publisher:
        needs.append("CUCM's address")
    if not cfg.cucm.api_user:
        needs.append("Voice Apps' CUCM account")
    if store.secret_info(CUCM_PASSWORD) is None:
        needs.append("its password")
    return needs


@dataclass(frozen=True)
class Clients:
    """The connections to CUCM, with the settings and the password they were made with."""

    axl: AxlClient  # Voice Apps' own account
    uds: UdsClient  # checks end users' passwords
    axl_login: AxlLogin  # checks application users' passwords
    ris: RisClient  # where the phones are registered: Voice Apps' own account, as `axl`


def connect(cfg: Config, password: str) -> Clients:
    c = cfg.cucm
    tls, guard = soap.tls_context(c.ca_pem, c.renewed_pem), soap.AuthGuard()
    return Clients(
        AxlClient(c.publisher, c.api_user, password, version=c.axl_version, verify=tls, guard=guard),
        UdsClient(c.publisher, verify=tls),
        AxlLogin(c.publisher, version=c.axl_version, verify=tls),
        RisClient(c.publisher, c.api_user, password, verify=tls, guard=guard),
    )


class State:
    def __init__(self, store: Store, url: str, *, publisher: str = "", installed: Installed | None = None,
                 connect: Callable[[Config, str], Clients] = connect, readings: Readings | None = None) -> None:
        self.store = store
        self.url = url  # the host's own address, https://svc.example.net
        self.publisher = publisher  # the setup wizard's first proposal (the publisher of CUCM's images)
        self.installed = installed or Installed()
        self.readings = readings or Readings()  # CUCM's phones, for the applications
        self.sessions = SessionStore()
        self.cfg = config_mod.build(store.settings())
        self.clients: Clients | None = None
        self.admins: Accounts | None = None
        self.users: Accounts | None = None  # None: not read yet, or no user group is set
        self.problem: str | None = None  # why the administrators cannot be read now
        self.users_problem: str | None = None  # why the users cannot
        self.paused = False  # CUCM refuses the password: nothing is sent before the pause is over
        self._connect = connect
        self._password: str | None = None  # the one self.clients was made with
        self._admins_lock = asyncio.Lock()
        self._users_lock = asyncio.Lock()  # its own: a login waits for the administrators, never for thousands of users
        self._admins_tried_at = -float("inf")  # end of the last read attempt, job or on demand (monotonic)
        self._wake = asyncio.Event()
        self._logged: dict[str, tuple[tuple[str, object], float]] = {}  # of each list: the failure last logged, and when
        self._closing: set[asyncio.Task] = set()
        self._reconnect()

    @property
    def setup_mode(self) -> bool:
        """CUCM is not set up yet: nobody can log in, the pages open the setup wizard."""
        return self.clients is None

    # ----- the settings in service ----------------------------------------------

    def _reconnect(self) -> Clients | None:
        """Make the connections the settings ask for; returns the ones they replace. When they cannot be made, nothing is
        read with the former ones, and the next apply() tries again."""
        old, self.clients, self._password = self.clients, None, None
        try:
            password = self.store.secret(CUCM_PASSWORD)
            clients = self._connect(self.cfg, password) if self.cfg.cucm_set and password else None
        except Exception:
            self.readings.connect(None, None, "")
            raise
        self.clients, self._password = clients, password
        if clients is not None:
            self.readings.connect(clients.axl, clients.ris, self.cfg.cucm.publisher)
        else:
            self.readings.connect(None, None, "")
        self.problem, self.users_problem, self.paused = None, None, False
        return old

    async def apply(self, admins: Accounts | None = None, users: Accounts | None = None) -> None:
        """Put the saved settings in service. `admins`, `users`: who they are, as just read in CUCM with these settings."""
        cfg = config_mod.build(self.store.settings())
        moved = cfg.cucm != self.cfg.cucm or self.store.secret(CUCM_PASSWORD) != self._password
        if cfg.web.user_groups != self.cfg.web.user_groups or cfg.cucm.publisher != self.cfg.cucm.publisher:
            self.users, self.users_problem = None, None  # those of other groups, or of another CUCM
        self.cfg = cfg
        if moved:
            old = self._reconnect()
            if self.clients is None:
                self.admins = self.users = None
            if old is not None:
                task = asyncio.create_task(self._close(old))
                self._closing.add(task)
                task.add_done_callback(self._closing.discard)
        if admins is not None:
            self._set_admins(admins)
        if users is not None:
            self._set_users(users)
        self._wake.set()

    async def _close(self, clients: Clients) -> None:
        # A read still running with them ends first. The users' lock before the other: a login that waits for the
        # administrators must not wait for thousands of users.
        async with self._users_lock, self._admins_lock:
            await clients.axl.aclose()
            await clients.ris.aclose()

    def password(self) -> str:
        """The password of Voice Apps' own CUCM account. Never log or show it."""
        password = self.store.secret(CUCM_PASSWORD)
        if not password:
            raise SecretError("CUCM's password is not set")
        return password

    # ----- who may log in ---------------------------------------------------------

    async def _read_admins(self) -> None:
        """One read in CUCM (self._admins_lock held). Its result is dropped if the settings changed meanwhile."""
        clients, web = self.clients, self.cfg.web
        if clients is None:
            return
        try:
            admins = await load_admins(clients.axl, web.admin_groups, web.admin_users)
        finally:
            self._admins_tried_at = time.monotonic()
        if clients is self.clients and web == self.cfg.web:
            self._set_admins(admins)

    def _set_admins(self, admins: Accounts) -> None:
        old = self.admins
        if old is None:
            names = ", ".join(f"{a.userid} ({a.kind})" for a in admins) or "nobody"
            log.info("administrators: %d account(s) may log in: %s", len(admins), names)
        else:
            change = changes(old, admins)
            if change:
                log.info("administrators: %s", change)
        for note in admins.notes:
            if old is None or note not in old.notes:
                log.warning("administrators: %s", note)
        if len(admins) > MANY_ADMINS and (old is None or len(old) <= MANY_ADMINS):
            log.warning("administrators: %d accounts may log in: is web.admin_groups right?", len(admins))
        self.admins = admins

    async def _read_users(self) -> None:
        """One read in CUCM of the user groups' members (self._users_lock held). Without a group, CUCM is asked nothing."""
        clients, groups = self.clients, self.cfg.web.user_groups
        if clients is None or not groups:
            return
        users = await load_users(clients.axl, groups)
        if clients is self.clients and groups == self.cfg.web.user_groups:
            self._set_users(users)

    def _set_users(self, users: Accounts) -> None:
        old = self.users
        if old is None or len(old) != len(users):  # how many, not who: there may be thousands
            log.info("users: %d active end user(s) in the user groups", len(users))
        for note in users.notes:
            if old is None or note not in old.notes:
                log.warning("users: %s", note)
        self.users = users

    @staticmethod
    def _too_old(accounts: Accounts | None) -> bool:
        return accounts is None or time.monotonic() - accounts.loaded_at > ADMIN_MAX_AGE

    @property
    def admins_unknown(self) -> bool:
        """Who is an administrator cannot be told now: nobody gets in."""
        return self._too_old(self.admins)

    @property
    def users_unknown(self) -> bool:
        """There are user groups, and who is in them cannot be told now: administrators work as usual."""
        return bool(self.cfg.web.user_groups) and self._too_old(self.users)

    def find(self, typed: str) -> Account | Stale | None:
        """The account that a login name designates (its full CUCM user ID): an administrator, else a user (Account.role).
        None: neither. STALE: nobody can tell, as the list that would say it was never read, or is older than
        ADMIN_MAX_AGE."""
        if self.admins_unknown:
            return STALE
        found = self.admins.get(typed)
        if found is not None or not self.cfg.web.user_groups:
            return found
        return STALE if self.users_unknown else self.users.get(typed)

    def account(self, userid: str, kind: str) -> Account | Stale | None:
        """The same for a session's account: with this user ID, and of this kind."""
        found = self.find(userid)
        return found if found is STALE or found is None or found.kind == kind else None

    def admins_age(self) -> float | None:
        """Seconds since the administrators were read, None if never."""
        return None if self.admins is None else time.monotonic() - self.admins.loaded_at

    def users_age(self) -> float | None:
        return None if self.users is None else time.monotonic() - self.users.loaded_at

    def cucm_retry_at(self) -> float | None:
        """While CUCM refuses Voice Apps' own password: when one request will try again (time.time() scale)."""
        retry_in = self.clients.axl.auth_retry_in() if self.clients is not None else None
        return None if retry_in is None else time.time() + retry_in

    async def reload_admins(self) -> None:
        """Read the administrators again now, e.g. for a login name that is not in the list, so that someone just added
        in CUCM need not wait for the next read. A read already running is waited for and its result used, even if it
        failed; a read attempted less than ADMIN_RELOAD_SECONDS ago is not repeated. Errors keep the old list."""
        arrived = time.monotonic()
        async with self._admins_lock:  # callers that arrive together wait for one read
            if self._admins_tried_at >= arrived or time.monotonic() - self._admins_tried_at < ADMIN_RELOAD_SECONDS:
                return
            try:
                await self._read_admins()
            except Exception as exc:  # noqa: BLE001 - whatever it is, the job says it and the old list is kept
                log.warning("administrators: reading the list again failed: %s", exc)

    # ----- the background job ------------------------------------------------------

    async def run(self) -> None:
        """Read the administrators and the users again and again, until cancelled; at once when the settings change."""
        while True:
            self._wake.clear()
            wait = await self._read_once()
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), wait)

    async def _read_once(self) -> float | None:
        """One read of each; returns the seconds before the next one (None: not before the settings change)."""
        clients = self.clients
        if clients is None:
            return None
        try:
            async with self._admins_lock:
                await self._read_admins()
        except Exception as exc:  # noqa: BLE001 - keep the last good list and try again
            if clients is not self.clients:  # the settings changed meanwhile: read with the new ones
                return 0
            self.problem = str(exc) or type(exc).__name__
            self.paused = isinstance(exc, SecretRefused)
            self._log_failure("administrators", exc)
            return max(getattr(exc, "retry_in", None) or RETRY_SECONDS, 1.0) if self.paused else RETRY_SECONDS
        if self.problem is not None:
            log.info("administrators: CUCM can be read again")
        self.problem, self.paused = None, False
        self._logged.pop("administrators", None)
        await self._read_users_once(clients)
        return self.cfg.web.admin_refresh_seconds

    async def _read_users_once(self, clients: Clients) -> None:
        """One read of the users. A failure is theirs only: the last good list is kept, and the next round tries again."""
        groups = self.cfg.web.user_groups
        try:
            async with self._users_lock:
                await self._read_users()
        except Exception as exc:  # noqa: BLE001 - whatever it is, the administrators go on
            if clients is self.clients and groups == self.cfg.web.user_groups:
                self.users_problem = str(exc) or type(exc).__name__
                self._log_failure("users", exc)
            return
        if self.users_problem is not None:
            log.info("users: CUCM can be read again")
        self.users_problem = None
        self._logged.pop("users", None)

    def _log_failure(self, who: str, exc: Exception) -> None:
        """Logged when it starts, when it changes, then once an hour. The same failure is told by its class and status,
        not its text: texts carry numbers that change at every try."""
        key = (type(exc).__name__, getattr(exc, "status", None))
        now = time.monotonic()
        last = self._logged.get(who)
        if last is None or last[0] != key or now - last[1] >= LOG_REPEAT_SECONDS:
            log.warning("%s: reading CUCM failed%s: %s", who, " (paused)" if self.paused else "", exc)
            self._logged[who] = (key, now)

    async def aclose(self) -> None:
        await self.readings.aclose()
        if self.clients is not None:
            await self.clients.axl.aclose()
            await self.clients.ris.aclose()
        await asyncio.to_thread(self.store.close)

    def health(self) -> dict[str, object]:
        age, users_age = self.admins_age(), self.users_age()
        users = {} if not self.cfg.web.user_groups else {
            "users": None if self.users is None else len(self.users),
            "users read (seconds ago)": None if users_age is None else round(users_age),
            "users' reading": self.problem or self.users_problem or "ok",  # not tried while the administrators fail
        }
        return {
            "ready": not self.setup_mode and self.problem is None and self.admins is not None,
            "setup_mode": self.setup_mode,
            "administrators": None if self.admins is None else len(self.admins),
            "administrators read (seconds ago)": None if age is None else round(age),
            **users,
            "cucm": self.problem or "ok",
            "phones for the applications": self.readings.health(),
            "applications": [p.key for p in self.installed.products()],
        }


def create_app(state: State, views: AdminViews, *, background: bool = True, sockets=None) -> Starlette:
    """The pages (web/views.py) and /health. `sockets`: the applications' private sockets (private.Sockets), run with
    the service."""

    async def health(request: Request) -> JSONResponse:
        info = state.health()
        return JSONResponse(info, status_code=200 if info["ready"] else 503)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        jobs = [state.run(), *([sockets.run()] if sockets is not None else [])] if background else []
        tasks = [asyncio.create_task(job) for job in jobs]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await state.aclose()

    # Starlette's own answers (404, 405, an error of the program) are pages too, with the pages' security headers.
    app = Starlette(routes=[*views.routes(), Route("/health", health)], lifespan=lifespan,
                    exception_handlers={HTTPException: views.http_error, Exception: views.server_error})
    # No "add/remove the trailing slash" redirects: behind Apache they would point browsers to the backend's own address.
    app.router.redirect_slashes = False
    return app


__all__ = ["CUCM_PASSWORD", "Clients", "ConfigError", "State", "StoreError", "connect", "create_app", "setup_needs"]
