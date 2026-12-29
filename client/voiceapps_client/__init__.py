"""What an application of a voice-apps host uses: the common login, and the CUCM settings all of them share.

    apps = VoiceApps("voice-pdm")            # the application's name: its product file, system user and service

    try:                                     # at every page
        session = await apps.session(request.cookies.get(COOKIE))
    except LoginNeeded as need:              # nobody logged in (any more): send the browser there
        return redirect(need.location)
    except Unavailable as problem:           # said on the page, with HTTP 503
        return text(str(problem), 503)

    settings = await apps.settings()         # CUCM's address, certificate... (and the password, if it has the right)
    settings.systems                         # the connected systems: Home Assistant... (if it has the right)
    asyncio.create_task(apps.watch(apply))   # `apply(settings)` at the start, then each time they change

voiceapps_client.web has the pages' side of it (Starlette): the header and its menu, the checks of each page, Logout and
the inactivity box. voiceapps_client.phones: CUCM's phones, read once for all the applications.
voiceapps_client.systems: the connected systems, and how to ask them.
voiceapps_client.testing: voice-apps' answers, for an application's tests.

It asks voice-apps' service on this application's own Unix socket, /run/voice-apps.d/<application>/apps.sock: only its
system user can reach it, and no password is needed. See voice-apps' docs/developers/contract.md, "The library".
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

from voiceapps_client.systems import System

__all__ = ["ADMINISTRATOR", "COOKIE", "USER", "App", "VoiceApps", "LoginNeeded", "Refused", "Session", "Settings",
           "Unavailable"]

log = logging.getLogger(__name__)

# Who is logged in (Session.role). An administrator may do everything, in every application. A user opens the applications
# that have pages for users (users = true in the product file) and that were opened to them, and sees only what is theirs.
ADMINISTRATOR, USER = "administrator", "user"
COOKIE = "__Host-voice-apps"  # the login's cookie: every page of the host gets it
SOCKET = "/run/voice-apps.d/{key}/apps.sock"
WATCH_SECONDS = 30  # a change of the settings is noticed after this long at most (at once with a page open)
FIRST_SECONDS = 2  # without any settings yet, asked again this often: voice-apps may be starting too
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
    """Nobody's rights can be checked now, voice-apps does not answer, or the application is not open to this user: its text
    is for the page (HTTP 503)."""

    apps: tuple[App, ...] | None = None  # in the last case: the "Navigation" menu of this user


class Refused(Exception):
    """voice-apps refuses what was asked: its text says why."""


@dataclass(frozen=True)
class App:
    """An entry of the "Navigation" menu."""

    key: str
    name: str
    url: str  # a path of this host; CUCM's own pages: https://<publisher>:8443/ccmadmin/


@dataclass
class Session:
    """Who is logged in, as voice-apps says at each request; and what this application keeps for them meanwhile."""

    userid: str
    kind: str  # "application" or "end": the kind of CUCM user
    display_name: str
    csrf: str = field(repr=False)  # in each form; the same for the whole session
    idle_left: int = 0  # seconds before the session ends, without another request
    max_left: int = 0  # ... whatever happens
    previous_login: tuple[str, str] | None = None  # (ISO time, address)
    timezone: str = ""
    apps: tuple[App, ...] = ()  # the "Navigation" menu of this person
    role: str = ADMINISTRATOR  # or USER: it may change from one request to the next
    # This application's own, lost when it restarts:
    flash: list[tuple[str, str]] = field(default_factory=list)  # (kind, text) shown on the next page
    lists: dict[str, dict[str, str]] = field(default_factory=dict)  # each list's last search and sort
    forms: list[str] = field(default_factory=list, repr=False)  # the single-use form tokens not used yet
    seen: float = field(default=0.0, repr=False)

    @property
    def administrator(self) -> bool:
        return self.role == ADMINISTRATOR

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
    """What the applications share, as set on Voice Apps Administration."""

    version: int = 0
    publisher: str = ""  # "": CUCM is not set up yet
    axl_version: str = "15.0"
    ca_pem: str = ""  # CUCM's certificate, or its authority's; "": the system's authorities
    renewed_pem: str = ""  # CUCM's certificate(s) since renewed: trusted too
    api_user: str = ""  # with the right cucm_password only
    password: str = field(default="", repr=False)
    timezone: str = ""
    systems: tuple[System, ...] = ()  # the connected systems, by name; with the right connected_systems only

    @property
    def ready(self) -> bool:
        return bool(self.publisher)

    def system(self, id: str) -> System | None:
        """The connected system with this id, None when it was deleted."""
        return next((s for s in self.systems if s.id == id), None)

    def dump(self) -> str:
        """To keep them in the application's own database (it holds the passwords and the tokens: readable by the
        application only), so that it goes on when voice-apps does not answer."""
        return json.dumps(asdict(self))

    @classmethod
    def load(cls, text: str) -> Settings:
        """What dump() gave, perhaps by another version of this library."""
        known = {f.name for f in fields(cls)}
        values = {k: v for k, v in json.loads(text).items() if k in known}
        return cls(**{**values, "systems": tuple(System.load(s) for s in values.get("systems", ()))})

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


class VoiceApps:
    def __init__(self, key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """`key`: the application's name, as its product file's. `transport`: for tests."""
        self.key = key
        self.socket = SOCKET.format(key=key)
        self._http = httpx.AsyncClient(transport=transport or httpx.AsyncHTTPTransport(uds=self.socket, retries=1),
                                       base_url="http://voice-apps", timeout=ANSWER_SECONDS, trust_env=False)
        self._sessions: dict[str, Session] = {}  # by the cookie's digest
        self._version: int | None = None  # the settings' last one seen
        self.login_path = f"/?app={key}"  # the host's login page, with this application chosen
        self.menu: tuple[App, ...] = ()  # the whole "Navigation" menu, as last answered for an administrator
        self.answering: bool | None = None  # did voice-apps answer the last time? None: not asked yet
        self._changed = asyncio.Event()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _ask(self, method: str, path: str, body: dict[str, Any] | None = None,
                   seconds: float = ANSWER_SECONDS) -> httpx.Response:
        for attempt in (1, 2):
            try:
                response = await self._http.request(method, path, json=body, timeout=seconds)
                if response.status_code < 500 or response.status_code == 503:  # 503: its own "cannot be checked now"
                    if self.answering is False:
                        log.warning("voice-apps answers again on %s", self.socket)
                    self.answering = True
                return response
            except httpx.RemoteProtocolError as exc:  # voice-apps restarted since the last request: a new connection
                if attempt == 2:
                    raise self._down(exc) from None
            except httpx.HTTPError as exc:
                raise self._down(exc) from None
        raise AssertionError  # not reached

    def _down(self, exc: Exception) -> Unavailable:
        if self.answering is not False:  # said once, not at each page and each try
            log.warning("voice-apps does not answer on %s: %r", self.socket, exc)
        self.answering = False
        return Unavailable("The common login of this server does not answer (its service, voice-apps, is not running?). "
                           "Try again in a moment.")

    # ----- the login ---------------------------------------------------------

    async def session(self, cookie: str | None, *, refresh: bool = True) -> Session:
        """Whose session this cookie is. refresh=False: only asks (the inactivity box), no use of the session. Raises
        LoginNeeded or Unavailable."""
        key = hashlib.sha256((cookie or "").encode()).hexdigest()
        # "roles": this library tells an administrator from a user (without it, voice-apps gives administrators only).
        response = await self._ask("POST", "/session", {"cookie": cookie or "", "refresh": refresh, "roles": True})
        if response.status_code == 401:
            self._sessions.pop(key, None)
            raise LoginNeeded(response.json()["login"])
        if response.status_code == 503:
            data = response.json()
            problem = Unavailable(data["text"])
            if "apps" in data:
                problem.apps = tuple(App(a["key"], a["name"], a["url"]) for a in data["apps"])
            raise problem
        if response.status_code != 200:
            raise self._down(RuntimeError(f"HTTP {response.status_code}"))
        data = response.json()
        now = {
            "userid": data["user"], "kind": data["kind"], "display_name": data["name"], "csrf": data["csrf"],
            "idle_left": data["idle_left"], "max_left": data["max_left"], "timezone": data["timezone"],
            "previous_login": tuple(data["previous_login"]) if data["previous_login"] else None,
            "apps": tuple(App(a["key"], a["name"], a["url"]) for a in data["apps"]),
            "role": data.get("role", ADMINISTRATOR),  # voice-apps before level 12 knew administrators only
            "seen": time.monotonic(),
        }
        if now["role"] == ADMINISTRATOR:
            self.menu = now["apps"]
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

    async def logout(self, cookie: str | None, csrf: str) -> str:
        """End the session, in every application. `csrf`: the form's token, as posted; voice-apps checks it. Returns the
        path to send the browser to. Raises Refused (a page of an earlier session) or Unavailable: the session then goes
        on."""
        response = await self._ask("POST", "/logout", {"cookie": cookie or "", "csrf": csrf})
        if response.status_code == 403:
            raise Refused(response.json()["error"])
        if response.status_code == 503:
            raise Unavailable(response.json()["text"])
        if response.status_code != 200:
            raise self._down(RuntimeError(f"HTTP {response.status_code}"))
        self._sessions.pop(hashlib.sha256((cookie or "").encode()).hexdigest(), None)
        return response.json()["login"]

    # ----- the settings -------------------------------------------------------

    async def settings(self) -> Settings:
        """The settings now. Raises Unavailable."""
        response = await self._ask("GET", "/settings")
        if response.status_code == 503:
            raise Unavailable(response.json()["text"])
        if response.status_code != 200:
            raise self._down(RuntimeError(f"HTTP {response.status_code}"))
        data = response.json()
        self._version = data["version"]
        return Settings(version=data["version"], timezone=data["timezone"], **data["cucm"],
                        systems=tuple(System.load(s) for s in data.get("systems", ())))

    async def watch(self, changed: Callable[[Settings], Awaitable[None]], known: Settings | None = None) -> None:
        """Until cancelled: `changed(settings)` with the settings now (unless they are the `known` ones, e.g. those kept
        with Settings.dump), then each time they change. An error of `changed` is logged, and it is called again.
        Settings without a publisher never replace good ones: voice-apps was installed again and is not set up yet."""
        lost = False
        while True:
            self._changed.clear()
            try:
                settings = await self.settings()
                if known is not None and known.ready and not settings.ready:
                    if not lost:
                        log.warning("CUCM is no longer set up in voice-apps: the settings it gave before stay in use")
                    lost = True
                elif settings != known:
                    await changed(settings)
                    known, lost = settings, False
            except Unavailable:
                pass  # logged; the application goes on with what it has
            except Exception:
                log.exception("applying voice-apps' settings failed")
            try:
                await asyncio.wait_for(self._changed.wait(), FIRST_SECONDS if known is None else WATCH_SECONDS)
            except TimeoutError:
                pass

    async def cucm_certificate_renewed(self, pem: str) -> None:
        """CUCM has a new certificate (the application that renewed it says so, with the right cucm_certificate): every
        application trusts it from now on, besides the ones before. Raises Refused or Unavailable."""
        response = await self._ask("POST", "/cucm-certificate", {"pem": pem})
        if response.status_code == 503:
            raise Unavailable(response.json()["text"])
        if response.status_code >= 500:
            raise self._down(RuntimeError(f"HTTP {response.status_code}"))
        if response.status_code != 200:
            raise Refused(response.json().get("error", f"HTTP {response.status_code}"))

    # ----- CUCM's phones --------------------------------------------------------

    async def data(self, path: str, body: dict[str, Any], seconds: float) -> dict[str, Any]:
        """For voiceapps_client.phones: what voice-apps answers to this request, `seconds` at most. Raises Refused or
        Unavailable."""
        response = await self._ask("POST", path, body, seconds)
        if response.status_code == 503:
            raise Unavailable(response.json()["text"])
        if response.status_code >= 500:
            raise self._down(RuntimeError(f"HTTP {response.status_code}"))
        if response.status_code == 404:
            raise Refused("Voice Apps does not give CUCM's phones: it must be upgraded")
        if response.status_code == 413:
            raise Refused("too many names in one request")
        if response.status_code != 200:
            raise Refused(response.json().get("error", f"HTTP {response.status_code}"))
        return response.json()
