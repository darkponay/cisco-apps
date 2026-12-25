"""What an application of a cisco-apps host uses: the common login, and the CUCM settings all of them share.

    apps = CiscoApps("cisco-pdm")            # the application's name: its product file, system user and service

    try:                                     # at every page
        session = await apps.session(request.cookies.get(COOKIE))
    except LoginNeeded as need:              # nobody logged in (any more): send the browser there
        return redirect(need.location)
    except Unavailable as problem:           # said on the page, with HTTP 503
        return text(str(problem), 503)

    settings = await apps.settings()         # CUCM's address, certificate... (and the password, if it has the right)
    asyncio.create_task(apps.watch(apply))   # `apply(settings)` at the start, then each time they change

It asks cisco-apps' service on this application's own Unix socket, /run/cisco-apps.d/<application>/apps.sock: only its
system user can reach it, and no password is needed. See cisco-apps' README, "For applications".
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import ssl
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field, fields
from typing import Any

import httpx

__all__ = ["COOKIE", "App", "CiscoApps", "LoginNeeded", "Refused", "Session", "Settings", "Unavailable"]

log = logging.getLogger(__name__)

COOKIE = "__Host-cisco-apps"  # the login's cookie: every page of the host gets it
SOCKET = "/run/cisco-apps.d/{key}/apps.sock"
WATCH_SECONDS = 30  # a change of the settings is noticed after this long at most (at once with a page open)
ANSWER_SECONDS = 10
MAX_SESSIONS = 10_000
MAX_FORMS = 50  # pages a user may have open at once (older ones must be reloaded)
FORGET_SECONDS = 8 * 3600  # what a session holds here is dropped when it was not used for this long


class LoginNeeded(Exception):
    """No session, or no longer: `location` is the path to send the browser to (the host's login page)."""

    def __init__(self, location: str) -> None:
        super().__init__(location)
        self.location = location


class Unavailable(Exception):
    """Nobody's rights can be checked now, or cisco-apps does not answer: its text is for the page (HTTP 503)."""


class Refused(Exception):
    """cisco-apps refuses what was asked: its text says why."""


@dataclass(frozen=True)
class App:
    """An entry of the "Navigation" menu."""

    key: str
    name: str
    url: str  # a path of this host


@dataclass
class Session:
    """Who is logged in, as cisco-apps says at each request; and what this application keeps for them meanwhile."""

    userid: str
    kind: str  # "application" or "end": the kind of CUCM user
    display_name: str
    csrf: str = field(repr=False)  # in each form; the same for the whole session
    idle_left: int = 0  # seconds before the session ends, without another request
    max_left: int = 0  # ... whatever happens
    previous_login: tuple[str, str] | None = None  # (ISO time, address)
    timezone: str = ""
    apps: tuple[App, ...] = ()
    # This application's own, lost when it restarts:
    flash: list[tuple[str, str]] = field(default_factory=list)  # (kind, text) shown on the next page
    lists: dict[str, dict[str, str]] = field(default_factory=dict)  # each list's last search and sort
    forms: list[str] = field(default_factory=list, repr=False)  # the single-use form tokens not used yet
    seen: float = field(default=0.0, repr=False)

    def check_csrf(self, token: str | None) -> bool:
        return bool(token) and secrets.compare_digest(str(token).encode(), self.csrf.encode())

    def new_form(self) -> str:
        """A single-use token for a form: a second click must not do the work twice."""
        token = secrets.token_urlsafe(16)
        self.forms.append(token)
        del self.forms[:-MAX_FORMS]
        return token

    def use_form(self, token: str) -> bool:
        """True once per token of new_form."""
        if token not in self.forms:
            return False
        self.forms.remove(token)
        return True


@dataclass(frozen=True)
class Settings:
    """What the applications share, as set on Cisco Apps Administration."""

    version: int = 0
    publisher: str = ""  # "": CUCM is not set up yet
    axl_version: str = "15.0"
    ca_pem: str = ""  # CUCM's certificate, or its authority's; "": the system's authorities
    renewed_pem: str = ""  # CUCM's certificate(s) since renewed: trusted too
    api_user: str = ""  # with the right cucm_password only
    password: str = field(default="", repr=False)
    timezone: str = ""

    @property
    def ready(self) -> bool:
        return bool(self.publisher)

    def dump(self) -> str:
        """To keep them in the application's own database (it holds the password: readable by the application only), so
        that it goes on when cisco-apps does not answer."""
        return json.dumps(asdict(self))

    @classmethod
    def load(cls, text: str) -> Settings:
        """What dump() gave, perhaps by another version of this library."""
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in json.loads(text).items() if k in known})

    def tls_context(self) -> ssl.SSLContext:
        """TLS for talking to CUCM. Certificates and host names are always verified; CUCM's self-signed certificates often
        lack extensions that Python 3.13 and later ask for in strict mode, so strict mode is off."""
        context = ssl.create_default_context(cadata=self.ca_pem or None)
        if self.renewed_pem:
            context.load_verify_locations(cadata=self.renewed_pem)
        if self.ca_pem or self.renewed_pem:
            context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN  # CUCM's own certificate, trusted as such
        context.verify_flags &= ~ssl.VERIFY_X509_STRICT
        return context


class CiscoApps:
    def __init__(self, key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """`key`: the application's name, as its product file's. `transport`: for tests."""
        self.key = key
        self.socket = SOCKET.format(key=key)
        self._http = httpx.AsyncClient(transport=transport or httpx.AsyncHTTPTransport(uds=self.socket, retries=1),
                                       base_url="http://cisco-apps", timeout=ANSWER_SECONDS, trust_env=False)
        self._sessions: dict[str, Session] = {}  # by the cookie's digest
        self._version: int | None = None  # the settings' last one seen
        self._changed = asyncio.Event()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _ask(self, method: str, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
        for attempt in (1, 2):
            try:
                return await self._http.request(method, path, json=body)
            except httpx.RemoteProtocolError as exc:  # cisco-apps restarted since the last request: a new connection
                if attempt == 2:
                    raise self._down(exc) from None
            except httpx.HTTPError as exc:
                raise self._down(exc) from None
        raise AssertionError  # not reached

    def _down(self, exc: Exception) -> Unavailable:
        log.warning("cisco-apps does not answer on %s: %r", self.socket, exc)
        return Unavailable("The common login of this server does not answer (its service, cisco-apps, is not running?). "
                           "Try again in a moment.")

    # ----- the login ---------------------------------------------------------

    async def session(self, cookie: str | None, *, refresh: bool = True) -> Session:
        """Whose session this cookie is. refresh=False: only asks (the inactivity box), no use of the session. Raises
        LoginNeeded or Unavailable."""
        key = hashlib.sha256((cookie or "").encode()).hexdigest()
        response = await self._ask("POST", "/session", {"cookie": cookie or "", "refresh": refresh})
        if response.status_code == 401:
            self._sessions.pop(key, None)
            raise LoginNeeded(response.json()["login"])
        if response.status_code == 503:
            raise Unavailable(response.json()["text"])
        if response.status_code != 200:
            raise self._down(RuntimeError(f"HTTP {response.status_code}"))
        data = response.json()
        now = {
            "userid": data["user"], "kind": data["kind"], "display_name": data["name"], "csrf": data["csrf"],
            "idle_left": data["idle_left"], "max_left": data["max_left"], "timezone": data["timezone"],
            "previous_login": tuple(data["previous_login"]) if data["previous_login"] else None,
            "apps": tuple(App(a["key"], a["name"], a["url"]) for a in data["apps"]),
            "seen": time.monotonic(),
        }
        session = self._sessions.get(key)
        if session is None:
            self._forget()
            session = self._sessions[key] = Session(**now)
        else:
            for name, value in now.items():
                setattr(session, name, value)
        if self._version is not None and data["settings"] != self._version:
            self._changed.set()
        return session

    def _forget(self) -> None:
        """Drop what is kept for sessions long gone."""
        limit = time.monotonic() - FORGET_SECONDS
        for key in [k for k, s in self._sessions.items() if s.seen < limit]:
            del self._sessions[key]
        while len(self._sessions) >= MAX_SESSIONS:
            del self._sessions[min(self._sessions, key=lambda k: self._sessions[k].seen)]

    async def logout(self, cookie: str | None) -> str:
        """End the session, in every application. Returns the path to send the browser to. The caller has checked the
        form's token (Session.check_csrf)."""
        self._sessions.pop(hashlib.sha256((cookie or "").encode()).hexdigest(), None)
        response = await self._ask("POST", "/logout", {"cookie": cookie or ""})
        return response.json()["login"]

    # ----- the settings -------------------------------------------------------

    async def settings(self) -> Settings:
        """The settings now. Raises Unavailable."""
        response = await self._ask("GET", "/settings")
        if response.status_code != 200:
            raise self._down(RuntimeError(f"HTTP {response.status_code}"))
        data = response.json()
        self._version = data["version"]
        return Settings(version=data["version"], timezone=data["timezone"], **data["cucm"])

    async def watch(self, changed: Callable[[Settings], Awaitable[None]], known: Settings | None = None) -> None:
        """Until cancelled: `changed(settings)` with the settings now (unless they are the `known` ones, e.g. those kept
        with Settings.dump), then each time they change. An error of `changed` is logged, and it is called again."""
        while True:
            self._changed.clear()
            try:
                settings = await self.settings()
                if settings != known:
                    await changed(settings)
                    known = settings
            except Unavailable:
                pass  # logged; the application goes on with what it has
            except Exception:
                log.exception("applying cisco-apps' settings failed")
            try:
                await asyncio.wait_for(self._changed.wait(), WATCH_SECONDS)
            except TimeoutError:
                pass

    async def cucm_certificate_renewed(self, pem: str) -> None:
        """CUCM has a new certificate (the application that renewed it says so, with the right cucm_certificate): every
        application trusts it from now on, besides the one before. Raises Refused or Unavailable."""
        response = await self._ask("POST", "/cucm-certificate", {"pem": pem})
        if response.status_code != 200:
            raise Refused(response.json().get("error", f"HTTP {response.status_code}"))
