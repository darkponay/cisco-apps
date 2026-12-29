"""The pages (HTTPS, behind Apache): the host's login page, and Voice Apps Administration.

    GET  /                        the login page, with the application to open (?app=voice-pdm); logged in: that application
    POST /                        log in with a CUCM account, then to the application chosen (a user: to one that is open
                                  to users); or its “Go” button: to the application's login page
    /voice-apps/...               Voice Apps Administration:
      about                       “About”: its home page, as CUCM's
      logout, go                  “Logout”; the "Navigation" and "Related Links" menus (fixed targets)
      session, session/keepalive  the inactivity box (idle.js)
      admins                      who may log in (read from CUCM), read-only
      applications                “Installed Applications”
      systems, systems/...        “Connected Systems”: Home Assistant... for all the applications (web/systems.py)
      software, software/...      Software Upgrades > Install/Upgrade, “Installation Status” (web/software.py)
      settings/<page>             CUCM Settings, Administrator Access, User Access, General Settings (web/settings.py)
      setup, setup/...            the setup wizard, opened by a one-time code (web/setup.py)
      help/, help/<topic>         the online help (web/onlinehelp.py)
      voiceapps.css, voiceapps.js, idle.js     the pages' style sheet and scripts, all of them the library's

Apache serves CUCM's images itself (/voice-apps/cucm/<name>, deploy/apache/voice-apps-ssl.conf).

One login opens every application that shares it (private.py); an application that has its own login page is only a link
here. Until CUCM is set up, every page sends to the setup wizard.

The pages are drawn by the page kit of the library (client/, voiceapps_client.pages), as those of the applications: header,
menu bar, title bar, toolbar, Status box, groups and lists built as CUCM's. Its two scripts are allowed by their exact
addresses; every page works without them.

Apache adds "X-Voice-Apps-Https: 1" on its HTTPS site only; requests without it are refused, so these pages are never
served over plain HTTP.

Who may log in is CUCM's decision (cucm/admins.py): the administrators, and the users of the groups set on User Access. The
login sends the password to CUCM only for one of them, once: by AXL for an application user (cucm/logins.py), by UDS for an
end user. Every request checks the session's account against the two lists again (web/access.py). Voice Apps'
Administration is for administrators only: every page asks _guard(), which refuses a user.

Every form posts a token of the session, and the browser's Origin must be this site. The passwords typed are never stored
or logged. The password of CUCM's AXL account is kept in the database, and never shown back, logged or put in a URL.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import ipaddress
import logging
import math
import platform
import socket
import sqlite3
import time
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from importlib import resources
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import jinja2
from starlette.background import BackgroundTask
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route
from voiceapps_client import USER, lists, texts
from voiceapps_client.forms import Cell, Fact, Group
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import FORM_SIZE, Button, Entry, Menu, PageKit
from voiceapps_client.web import (
    CSRF_HEADER,
    SECURITY_HEADERS,
    SESSION_PATH,
    SMALL_BODY,
    WARNING_SECONDS,
    csp_path,
    public_origin,
)

import voiceapps
from voiceapps.clean import clean_text
from voiceapps.cucm.admins import APPLICATION, STALE
from voiceapps.cucm.logins import ACCEPTED, NO_ROLE, REFUSED, LoginError, valid_password
from voiceapps.cucm.uds import UdsError, UdsNoAccess, valid_userid
from voiceapps.net import parse_ip
from voiceapps.plural import plural
from voiceapps.products import OWN, Product
from voiceapps.proxy import client_ip
from voiceapps.web import access
from voiceapps.web.access import OWN_PAGES, login_path
from voiceapps.web.cucmcheck import CucmChecks, sent_key
from voiceapps.web.fields import FIELDS, PASSWORD
from voiceapps.web.onlinehelp import HELP, system
from voiceapps.web.sessions import (
    API_USER_FAILURES,
    IDLE_SECONDS,
    IP_FAILURES,
    MIN_REFUSAL_SECONDS,
    QUIET_SECONDS,
    USER_FAILURES,
    LoginThrottle,
    Session,
    SessionStore,
)
from voiceapps.web.settings import ACCESS_KEYS, ACCOUNT_COLUMNS, SettingsPages, account_cells, account_values
from voiceapps.web.settings import PAGES as SETTINGS_PAGES
from voiceapps.web.setup import SETUP_PATH, SetupPages, Wizard
from voiceapps.web.software import SOFTWARE_PATH, STATUS_PATH, Installer, SoftwarePages
from voiceapps.web.systems import SYSTEM_FIELDS, SYSTEMS_PATH, SystemPages

if TYPE_CHECKING:
    from voiceapps.server import State

log = logging.getLogger(__name__)

ROOT = "/voice-apps"  # the administration pages' path
# __Host-: Secure, Path=/ and no Domain, so no other host (or the plain-HTTP side of this one) can plant a session
# cookie in the browser. Path=/ also brings it to the applications.
COOKIE = "__Host-voice-apps"
HTTPS_HEADER = "x-voice-apps-https"
IDLE_SCRIPT = "/idle.js"
# The pages, by the name that Related Links give them (go()).
RELATED = {"admins": "/admins", "applications": "/applications", "systems": SYSTEMS_PATH, "software": SOFTWARE_PATH,
           "installation": STATUS_PATH, **{f"settings_{name}": page.path for name, page in SETTINGS_PAGES.items()}}
APPLICATION_COLUMNS = tuple(Column(key, word, sort=False) for key, word in (
    ("name", "Name"), ("address", "Address"), ("version", "Version"), ("service", "Service"), ("login", "Login")))

# Login messages. A wrong password, an account that may not log in and a missing role get the same answer, so the page does
# not tell who is an administrator, or a user.
LOGIN_EMPTY = "Enter your username and your password."
LOGIN_REFUSED = "Wrong username or password, or account not authorized."
LOGIN_BUSY = "A check is already in progress. Try again in a few seconds."
LOGIN_CHECK_DOWN = "The password check by CUCM is unavailable. Try again later."
LOGIN_LIST_DOWN = "The accounts could not be read from CUCM: no login possible for now. Try again later."
# Added to a refusal, everybody's, while the users alone cannot be read: said to those who are not administrators only, it
# would tell who is one.
LOGIN_USERS_DOWN = "The users could not be read from CUCM: only administrators can log in for now."
NOTHING_OPEN = "Your account is accepted, but no application is open to users yet. Ask your administrator."
SESSION_ENDED = "Your account may no longer log in here (its groups in CUCM changed): the session is closed."
SESSION_EXPIRED = "Your session has expired. Please log in again."
SESSION_RESTARTED = "Voice Apps was restarted. Please log in again."
OWN_LOGIN = "{name} has its own login page: click Go."


class AdminViews(SetupPages, SettingsPages, SystemPages, SoftwarePages, CucmChecks, PageKit):
    help = HELP
    app_name = OWN_PAGES.name

    def __init__(self, state: State, *, over_tcp: bool = False, throttle: LoginThrottle | None = None,
                 sleep=asyncio.sleep) -> None:
        """`over_tcp`: the service listens on a TCP port of this machine (a test), not on its Unix socket."""
        self.state = state
        self.over_tcp = over_tcp
        self.throttle = throttle or LoginThrottle()  # also counts the live tests of Voice Apps' CUCM account
        # The setup wizard (web/setup.py): its own sessions (never an administrator's), one wizard at a time, and its
        # own limit of wrong setup codes per client address.
        self.setup_sessions = SessionStore()
        self.setup_throttle = LoginThrottle()
        self._wizard: Wizard | None = None
        # The failures CUCM saw before a restart still count.
        streaks = state.store.login_failures(time.time() - QUIET_SECONDS)
        restored = self.throttle.load(streaks, time.time())
        # The API account's stored streak is of passwords CUCM saw: it also counts for the live CUCM tests
        # (web/cucmcheck.py), whose count ignores names only typed on the login page.
        api = state.cfg.cucm.api_user.casefold()
        self.throttle.load([(sent_key(u), c, t) for u, c, t in streaks if api and u == api], time.time())
        if restored:
            log.info("login throttle: %d account(s) still have recent failed logins", restored)
        self._sleep = sleep  # for the padding of refusals (tests replace it)
        self.installer = Installer()  # what installs the applications (web/software.py)
        self._asking = asyncio.Lock()  # one “Install” at a time
        self.set_up_systems()
        self._started = state.sessions._clock()  # the sessions of before are lost (_login_shown)
        self.site = state.url  # https://svc.example.net
        self.base = state.url + ROOT
        self.origin = public_origin(self.site)
        self._logging_in: set[str] = set()  # user IDs with a login check in progress
        self._idle_js = resources.files("voiceapps_client").joinpath("static/idle.js").read_bytes()
        # In its address: browsers keep it an hour, a new version must not wait for that.
        self._idle_js_url = f"{self.base}{IDLE_SCRIPT}?v={hashlib.sha256(self._idle_js).hexdigest()[:12]}"
        # The kit's files are beside CUCM's images (/voice-apps/cucm/<name>, which Apache serves).
        self.set_up_pages(jinja2.PackageLoader("voiceapps.web"), static="", calls=(STATUS_PATH,))

    def routes(self) -> list[Route]:
        def page(path: str, view, **more) -> Route:
            return Route(f"{ROOT}{path}", view, **more)

        def form(path: str, view, methods=("POST",), size: int = FORM_SIZE) -> Route:
            """read_form() refuses a larger form than the view takes, with a page and before it is read: `size` is above."""
            return page(path, view, methods=list(methods), max_body_size=size)

        both = ("GET", "POST")
        return [
            Route("/", self.login, methods=list(both), max_body_size=SMALL_BODY),
            page("", self.home),
            page("/", self.home),
            page("/about", self.about),
            form("/logout", self.logout, size=SMALL_BODY),
            page(SESSION_PATH, self.session_left),
            form(f"{SESSION_PATH}/keepalive", self.session_keepalive, size=SMALL_BODY),
            page("/admins", self.admins),
            page("/applications", self.applications),
            page(SYSTEMS_PATH, self.systems),
            form(f"{SYSTEMS_PATH}/delete", self.systems_delete),
            page(f"{SYSTEMS_PATH}/new", self.system_new),
            form(f"{SYSTEMS_PATH}/save", self.system_save),
            page(f"{SYSTEMS_PATH}/{{id}}", self.system_view),
            form(f"{SYSTEMS_PATH}/{{id}}/save", self.system_save),
            page(f"{SYSTEMS_PATH}/{{id}}/delete", self.system_ask_delete),
            form(f"{SYSTEMS_PATH}/{{id}}/delete", self.system_delete),
            page(SOFTWARE_PATH, self.software),
            form(f"{SOFTWARE_PATH}/check", self.software_check),
            form(f"{SOFTWARE_PATH}/install", self.software_install),
            page(STATUS_PATH, self.software_status),
            *(route for p in SETTINGS_PAGES.values() for route in (
                page(p.path, self.settings_view), form(f"{p.path}/save", self.settings_save))),
            form(SETUP_PATH, self.setup_code, both, SMALL_BODY),
            form(f"{SETUP_PATH}/cucm", self.setup_cucm, both),
            form(f"{SETUP_PATH}/admins", self.setup_admins, both),
            form(f"{SETUP_PATH}/finish", self.setup_finish, both),
            form(f"{SETUP_PATH}/quit", self.setup_quit),
            page(IDLE_SCRIPT, self.idle_script),
            *self.page_routes(ROOT),
        ]

    # ----- the settings in service, as the pages use them -----------------------------------

    @property
    def ccmadmin_url(self) -> str:
        """Cisco Unified CM Administration's address ("" until CUCM is set up)."""
        return access.ccmadmin_url(self.state)

    @property
    def _headers(self) -> dict[str, str]:
        """The pages' security headers. Browsers apply form-action to the redirect of a form too: CUCM's origin (and
        only it) is added for the Navigation menu. The scripts and the addresses they call, each by its exact URL."""
        cucm = self.ccmadmin_url.removesuffix("/ccmadmin/")
        csp = SECURITY_HEADERS["Content-Security-Policy"].replace(
            "form-action 'self'", f"form-action 'self' {cucm}".rstrip()
        )
        here = self.origin + csp_path(urlsplit(self.base).path)
        scripts = [f"{here}{IDLE_SCRIPT}", *self.kit_scripts]
        calls = [f"{here}{SESSION_PATH}", f"{here}{SESSION_PATH}/keepalive", *self.kit_calls]
        csp += f"; script-src {' '.join(scripts)}; connect-src {' '.join(calls)}"
        return {**SECURITY_HEADERS, "Content-Security-Policy": csp}

    def _zone(self) -> ZoneInfo | None:
        """The pages' time zone (None: the server's)."""
        zone = self.state.cfg.web.timezone
        return ZoneInfo(zone) if zone else None

    # ----- request checks -----------------------------------------------

    def _https(self, request: Request) -> bool:
        """True if Apache's HTTPS site sent the request. Only Apache can reach the Unix socket; over TCP (a test),
        only this machine."""
        if request.headers.get(HTTPS_HEADER) != "1":
            return False
        if not self.over_tcp:
            return True
        peer = parse_ip(request.client.host) if request.client else None
        return peer is not None and peer.is_loopback

    def _address(self, request: Request) -> str:
        """The client's address ("?" when unknown), as the About page shows a login's."""
        peer = request.client.host if request.client else ""
        forwarded = ", ".join(request.headers.getlist("x-forwarded-for")) or None
        trusted = frozenset({parse_ip("127.0.0.1"), parse_ip("::1")})
        ip = client_ip(peer, forwarded, trusted, via_socket=not self.over_tcp)
        return ip or "?"

    def _ip(self, request: Request) -> str:
        """The client address for logs and login limits. IPv6 clients count per /64 network: one machine can pick any
        address in its /64."""
        address = self._address(request)
        parsed = parse_ip(address)
        if parsed is not None and parsed.version == 6:
            return str(ipaddress.ip_network(f"{parsed}/64", strict=False))
        return address

    def _same_origin(self, request: Request) -> bool:
        """Browsers send Origin with every form post; a missing or "null" Origin is refused."""
        site = request.headers.get("sec-fetch-site")
        if site is not None and site != "same-origin":
            return False
        return request.headers.get("origin") == self.origin

    # ----- answers ---------------------------------------------------------------

    def _goto(self, path: str) -> Response:
        """To a path of this host: the login page, an application."""
        return RedirectResponse(self.site + path, status_code=303, headers=self._headers)

    def _redirect(self, path: str) -> Response:
        """To one of Voice Apps' own pages."""
        return self._goto(ROOT + path)

    @staticmethod
    def _forget(request: Request, response: Response) -> Response:
        """The browser drops the cookie of a session that ended. Only the one it sent: after a link on another site it
        sends none (SameSite=Strict), and the session it did not name may well be alive, in every application."""
        if COOKIE in request.cookies:
            response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return response

    def _refuse(self, status: int, text: str) -> Response:
        return PlainTextResponse(text, status_code=status, headers=self._headers)

    # ----- what the kit's pages need ------------------------------------------------

    def common_context(self, session: Session | None) -> dict[str, Any]:
        """What the frame shows besides the page (as CommonPages gives it in the applications)."""
        return {
            "site": self.site,
            "base": self.base,
            "app": OWN,
            "app_name": self.app_name,
            "session": session,
            "navigation": access.menu(self.state),
            "idle_js": self._idle_js_url,
            # The seconds left as the server counts them now.
            "session_left": None if session is None else self._seconds_left(self.state.sessions.peek(session.id)),
            "warning_seconds": WARNING_SECONDS,
            "login_url": self.site + login_path(OWN),
        }

    def menus(self, session: Session) -> list[Menu]:
        cucm, *others = (Entry(p.title, p.path) for p in SETTINGS_PAGES.values())
        return [
            Menu("System", [Entry("Administrators", "/admins"), Entry("Installed Applications", "/applications"), cucm,
                            Entry("Connected Systems", SYSTEMS_PATH), *others]),
            Menu("Software Upgrades", [Entry("Install/Upgrade", SOFTWARE_PATH)]),  # Cisco Unified OS Administration's
        ]

    def targets(self) -> Mapping[str, str]:
        return RELATED

    def notices(self, session: Session) -> Iterable[tuple[str, str]]:
        """On every page, while CUCM refuses Voice Apps' own password."""
        notice = access.cucm_notice(self.state, administrator=True)
        return [("warning", notice)] if notice else []

    def help_context(self, topic: str) -> dict[str, Any]:
        """The login limits, as the login page says them, and the settings, as their pages have them."""
        return {"user_failures": USER_FAILURES, "api_user_failures": API_USER_FAILURES, "ip_failures": IP_FAILURES,
                "fields": FIELDS, "password": PASSWORD, "system_fields": SYSTEM_FIELDS}

    # ----- who may see a page --------------------------------------------------------

    async def _guard(self, request: Request, *, post: bool, refresh: bool = True,
                     users: bool = False) -> tuple[Session | None, Response | None]:
        """The checks of every page: the session, or the response to send instead. refresh=False: a page that loads itself
        again is no use of the session. `users` is the kit's (its help is for users too, in an application that has pages
        for them): no page here is for users, whatever it says."""
        if not self._https(request):
            return None, self._refuse(403, "HTTPS only.")
        if self.state.setup_mode:  # nobody can log in yet
            return None, self._redirect(SETUP_PATH)
        found = access.check(self.state, request.cookies.get(COOKIE, ""), OWN_PAGES, refresh=refresh)
        if isinstance(found, access.Refused):
            if found.not_yours:  # the way back is the server's address: this application's home page is refused too
                return None, self.refusal(request, 403, found.text, home=f"{self.site}/",
                                          navigation=access.menu(self.state, USER))
            if found.text:
                return None, self._say_no(request, 503, found.text)
            return None, self._forget(request, self._goto(found.login))
        if post and not self._same_origin(request):
            log.warning("refused a form from another site for %s (Origin %r)", found.userid, request.headers.get("origin"))
            return None, self._say_no(request, 403, "Form refused (wrong origin).")
        return found, None

    async def idle_script(self, request: Request) -> Response:
        """The inactivity box's script, the library's, at the address that the Content-Security-Policy allows (its ?v= does
        not count there)."""
        return Response(self._idle_js, media_type="text/javascript",
                        headers={"Cache-Control": "max-age=3600", "X-Content-Type-Options": "nosniff"})

    # ----- the inactivity box (the library's idle.js) ----------------------------------------------
    # As CUCM's: it opens WARNING_SECONDS before the session ends, “Continue” or “Sign Out”.
    # One deliberate difference: “Continue” really extends the session (CUCM's sends nothing).
    # The server stays the authority: a page that never calls still ends on time (SessionStore).

    @staticmethod
    def _seconds_left(left: tuple[float, float] | None) -> dict[str, int] | None:
        if left is None:
            return None
        idle, absolute = left
        return {"idle_left": max(0, int(idle)), "max_left": max(0, int(absolute))}

    def _session_over(self, request: Request, login: str) -> Response:
        """The session ended: 401, with where the page goes."""
        return self._forget(request, JSONResponse({"login": self.site + login}, status_code=401,
                                                  headers=self._headers))

    async def session_left(self, request: Request) -> Response:
        """GET .../session: {idle_left, max_left}, the seconds before this session ends; 401 once it ended. Asking is
        no activity: the session is not refreshed."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        site = request.headers.get("sec-fetch-site")
        if site is not None and site != "same-origin":
            return self._refuse(403, "Refused (another site).")
        cookie = request.cookies.get(COOKIE)
        session = self.state.sessions.get(cookie, refresh=False)
        token = request.headers.get(CSRF_HEADER)
        if session is not None and token is not None and not session.check_csrf(token):
            # The page belongs to an earlier session (logged in again in another tab): its box
            # stops; it must neither extend nor end the session the cookie now carries.
            return JSONResponse({"stale": True}, status_code=409, headers=self._headers)
        if session is None:  # without a cookie: logged out in another tab
            return self._session_over(request, login_path(OWN, "expired" if cookie else ""))
        return JSONResponse(self._seconds_left(self.state.sessions.peek(session.id)), headers=self._headers)

    async def session_keepalive(self, request: Request) -> Response:
        """POST .../session/keepalive, the box's “Continue”: the session counts as used now, through the checks of every
        form (this site's Origin, still an administrator), with the session's token in CSRF_HEADER. They come before the
        session is touched, so a refused call extends nothing. MAX_AGE_SECONDS is never extended."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        cookie = request.cookies.get(COOKIE, "")
        quiet = self.state.sessions.get(cookie, refresh=False)
        if quiet is not None and not (self._same_origin(request) and quiet.check_csrf(request.headers.get(CSRF_HEADER))):
            log.warning("refused a keep-alive for %s (Origin %r, or an expired page)", quiet.userid,
                        request.headers.get("origin"))
            return self._refuse(403, "Refused (wrong origin or expired page).")
        found = access.check(self.state, cookie, OWN_PAGES)
        if isinstance(found, access.Refused):
            return (self._refuse(403 if found.not_yours else 503, found.text) if found.text
                    else self._session_over(request, found.login))
        return JSONResponse(self._seconds_left(self.state.sessions.peek(found.id)), headers=self._headers)

    # ----- the login page --------------------------------------------------------------

    def _chosen(self, key: str | None) -> Product:
        """The application asked for; Voice Apps Administration when it is none, or no longer one: the server's address
        alone always chooses it."""
        by_key = {p.key: p for p in access.navigation(self.state)}
        if self.ccmadmin_url:
            by_key[access.CCMADMIN] = Product(key=access.CCMADMIN, name=access.CCMADMIN_NAME, url="")
        return by_key.get(key or "", OWN_PAGES)

    def _open(self, app: Product) -> Response:
        """To the application (its home page, or its own login page)."""
        if app.key == access.CCMADMIN:
            return RedirectResponse(self.ccmadmin_url, status_code=303, headers=self._headers)
        return self._goto(app.url)

    def _login_page(self, app: Product, status: int = 200, *, error: str = "", notice: str = "", username: str = "",
                    invalid: bool = False) -> Response:
        """`invalid`: this user and this password are refused: both fields say so, never which one it is."""
        if not app.shared_login and not error:
            notice = OWN_LOGIN.format(name=app.name)
        return self.page(
            "login.html", None, status, app=app.key, app_name=app.name, navigation_form="login",
            buttons=[Button("Login", action="login", form="login", default=True, toolbar=False, bottom=False)],
            status_legend="Logon Status", messages=[("error", error)] if error else [("warning", notice)] if notice else [],
            username=username, invalid=invalid, about=app.notice,
            own_login=[p.name for p in self.state.installed.products() if not p.shared_login])

    async def login(self, request: Request) -> Response:
        """The login page. The password goes to CUCM only for an account in one of the two lists (administrators, users),
        exactly once, with the check of its kind (AXL for an application user, UDS for an end user), never both and never
        again. Every refusal (wrong password, account in no list, missing role) gets the same answer, no earlier than
        MIN_REFUSAL_SECONDS after the request arrived, and is counted against the typed account and the client address:
        the page does not tell who is in a list, and Voice Apps stops before CUCM (or AD) would lock the account."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        if self.state.setup_mode:
            return self._redirect(SETUP_PATH)
        if request.method != "POST":  # GET, or HEAD (a monitoring check)
            return self._login_shown(request)
        if not self._same_origin(request):
            return self._say_no(request, 403, "Form refused (wrong origin).")
        arrived = self.throttle.now()
        form = await request.form(max_files=0, max_fields=6, max_part_size=1024)
        app = self._chosen(str(form.get("app") or ""))
        if not app.shared_login:  # its own login page: the password typed here, if any, goes nowhere
            return self._open(app)
        if form.get("go") is not None:  # “Go”: this application's login page
            return self._goto(login_path(app.key))
        typed = clean_text(str(form.get("username") or ""))
        password = str(form.get("password") or "")
        ip = self._ip(request)

        def again(status: int, error: str) -> Response:
            return self._login_page(app, status, error=error, username=typed, invalid=error.startswith(LOGIN_REFUSED))

        if not typed or not password:
            return again(400, LOGIN_EMPTY)
        # One attempt at a time per typed name, whoever it is: the marker comes from the typed text only, so it cannot
        # tell an account's name from another.
        flight = typed.casefold()
        if flight in self._logging_in or self.throttle.busy(ip):
            log.info("login from %s while a check is in progress", ip)
            await self._pad(arrived)
            return again(429, LOGIN_BUSY)
        self._logging_in.add(flight)
        try:
            return await self._login_attempt(app, typed, password, ip, arrived, again, self._address(request))
        finally:
            self._logging_in.discard(flight)
            del password

    def _login_shown(self, request: Request) -> Response:
        """GET /: the login page, or, logged in, the application."""
        app = self._chosen(request.query_params.get("app"))
        cookie = request.cookies.get(COOKIE)
        expired = request.query_params.get("expired") == "1"
        left = self.state.sessions.peek(cookie)
        if left is not None and expired:
            # The <noscript> refresh of an idle page: a session still alive (used in another tab) is not refreshed by
            # it; the page waits for the new end instead of counting as activity.
            wait = int(max(0.0, min(left))) + 2
            url = html.escape(self.site + login_path(app.key, "expired"), quote=True)
            page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
                    f'<meta http-equiv="refresh" content="{wait};url={url}"><title>{html.escape(app.name)}</title></head>'
                    "<body></body></html>")
            return HTMLResponse(page, headers=self._headers)
        if left is not None:
            session = self.state.sessions.get(cookie, refresh=False)
            account = self.state.account(session.userid, session.kind)
            # Unknown, or none any more: the application says so, or ends the session.
            to = access.way_in(self.state, account.role if account else session.role, app)
            if to is not None:
                return self._open(to)
            self.state.sessions.end(cookie)
            return self._forget(request, self._login_page(app, notice=NOTHING_OPEN))
        if request.query_params.get("ended") == "1":
            return self._login_page(app, notice=SESSION_ENDED)
        # A session idle for so long is older than this service: until then, one that is not known was lost by its restart.
        restarted = self.state.sessions._clock() - self._started < IDLE_SECONDS
        return self._login_page(app, notice="" if not expired else SESSION_RESTARTED if restarted else SESSION_EXPIRED)

    async def _login_attempt(self, app: Product, typed: str, password: str, ip: str, arrived: float, again,
                             address: str) -> Response:
        """The rest of login(), with the typed name marked as in progress. Every refusal is padded while it still holds
        its place in the per-address count of checks in progress, whoever it is, so neither the timing nor a 429 for a
        concurrent attempt tells who is in a list."""
        state, clients = self.state, self.state.clients
        account = state.find(typed)
        if not account and valid_userid(typed):
            # An administrator added to the group a moment ago need not wait for the next read; but the answer must not
            # come later than a refusal would. A user waits for it: they may be thousands.
            remaining = arrived + MIN_REFUSAL_SECONDS - self.throttle.now()
            if remaining > 0:
                try:
                    await asyncio.wait_for(asyncio.shield(state.reload_admins()), remaining)
                except TimeoutError:
                    pass  # the read goes on; this attempt uses the list as it is
            account = state.find(typed)
        if state.admins_unknown or clients is None:
            log.error("login from %s refused: the accounts could not be read from CUCM (nothing sent)", ip)
            notice = access.cucm_notice(state)
            await self._pad(arrived)
            return again(503, LOGIN_LIST_DOWN + (f" {notice}" if notice else ""))
        # The users alone cannot be read: who is not an administrator is refused as somebody unknown, and every refusal
        # says why, an administrator's too.
        unread = state.users_unknown
        refused = LOGIN_REFUSED + (f" {LOGIN_USERS_DOWN}" if unread else "")
        if state.cfg.web.user_groups and not unread:
            # The users' tries while they could not be read, with the right password perhaps, count no more. Those of the
            # other names do: a name still blocked now may be an administrator's or nobody's.
            self.throttle.forgive(lambda name: state.users.get(name) is not None)
        account = account or None  # STALE: not an administrator
        # The throttle's key: CUCM's spelling for an account of the lists, else what was typed.
        key = account.userid if account is not None else typed
        api_user = account is not None and account.key == state.cfg.cucm.api_user.casefold()
        wait = self.throttle.wait(key, ip, limit=API_USER_FAILURES if api_user else USER_FAILURES)
        if wait > 0:
            log.warning("login throttled from %s%s", ip, f" for {account.userid}" if account is not None else "")
            await self._pad(arrived)
            minutes = math.ceil(wait / 60)
            return again(429, plural(
                "Too many attempts. Try again in {n} minute: Voice Apps stops before CUCM locks the account.",
                "Too many attempts. Try again in {n} minutes: Voice Apps stops before CUCM locks the account.", minutes,
            ).format(n=minutes))

        sendable = account is not None and valid_userid(account.userid) and valid_password(password)
        self.throttle.start(ip)
        pending = True
        started = self.throttle.now()
        outcome, error, display_name = None, None, account.display_name if account is not None else ""
        try:
            if sendable:
                try:
                    if account.kind == APPLICATION:
                        outcome = (await clients.axl_login.check(account.userid, password)).outcome
                    else:
                        try:
                            user = await clients.uds.authenticate(account.userid, password)
                        except UdsNoAccess:
                            outcome = NO_ROLE
                        else:
                            outcome = REFUSED if user is None else ACCEPTED
                            display_name = user.display_name if user is not None else display_name
                except (LoginError, UdsError) as exc:
                    error = exc
            del password
            if outcome == ACCEPTED:
                self.throttle.finish(ip)
                pending = False
                self.throttle.succeeded(key)
                if api_user:
                    self.throttle.succeeded(sent_key(key))
                await self._remember_failures(key, cleared=True)
                to = access.way_in(state, account.role, app)
                if to is None:
                    log.info("login %s (user) from %s: no application is open to users", account.userid, ip)
                    return self._login_page(app, 403, notice=NOTHING_OPEN, username=typed)
                session = state.sessions.create(account.userid, display_name or account.userid, account.kind, account.role)
                session.previous_login = await self._record_login(account.userid, address)
                via = ", ".join(account_values(account)["group"])
                log.info("login %s (%s, %s, %s, %s) from %s, to %s", account.userid, account.role, account.kind, via,
                         account.check, ip, to.key)
                if to.key == OWN and await self._installation_of(account.userid):
                    response = self._redirect(STATUS_PATH)
                else:
                    response = self._open(to)
                response.set_cookie(COOKIE, session.id, path="/", secure=True, httponly=True, samesite="strict")
                return response
            if error is None:
                await self._pad(arrived)  # still counted as in progress meanwhile
        finally:
            if pending:
                self.throttle.finish(ip)
        # Counted once the attempt no longer counts as in progress (never twice at once).
        if error is not None:
            if error.delivered:  # CUCM (or AD behind it) may have checked the password: count it
                self.throttle.failed(key, ip, started=started)
                if api_user:  # the API account's password reached CUCM: the live tests' count too
                    self.throttle.failed_user(sent_key(key), started=started)
                await self._remember_failures(key)
            log.error("login check failed for %s from %s: %s", account.userid, ip, error)
            return again(503, LOGIN_CHECK_DOWN)
        if not unread:
            self.throttle.failed(key, ip, started=started if sendable else None)
        elif account is not None:
            # While the users cannot be read, nobody's failures are counted for the address: the users' would keep the
            # administrators behind the same address out, and the administrators' alone would tell who they are.
            self.throttle.failed_user(key, started=started if sendable else None)
        else:
            self.throttle.failed_unsent(key)
        if sendable and api_user:  # the API account's password reached CUCM: the live tests' count too
            self.throttle.failed_user(sent_key(key), started=started)
        if not sendable:
            # Nothing was sent. The typed text is not logged: it may be a password typed in the wrong field.
            reason = "an account that may not log in" if account is None else f"{account.userid}: a value CUCM cannot take"
            log.warning("login refused from %s: %s (password not sent)", ip, reason)
        elif outcome == NO_ROLE:
            role = "an AXL role" if account.kind == APPLICATION else '"Standard CCM End Users"'
            log.warning("login of %s from %s: password accepted, but CUCM refuses the check (no %s)",
                        account.userid, ip, role)
        else:
            log.warning("login refused for %s from %s: CUCM refused the password", account.userid, ip)
        answer = again(401, refused)
        if sendable:
            # CUCM checked it: kept across a restart (a name only typed is never stored). Written once the answer is sent:
            # the time it takes would tell that the account is in a list.
            answer.background = BackgroundTask(self._remember_failures, key)
        return answer

    async def _remember_failures(self, userid: str, *, cleared: bool = False) -> None:
        """Store an account's failure streak (or its end), so that a restart does not clear it. A database error is
        logged: the login itself goes on."""
        store = self.state.store
        try:
            if cleared:
                await asyncio.to_thread(store.clear_login_failure, userid)
                return
            streak = self.throttle.streak(userid, time.time())
            if streak is not None:
                await asyncio.to_thread(store.record_login_failure, userid, *streak)
        except sqlite3.Error as exc:
            log.warning("login throttle: could not store the failures of %s: %s", userid, exc)

    async def _record_login(self, userid: str, address: str) -> tuple[str, str] | None:
        """Store a successful login (the About pages' "last logged in"); returns the one before it. A database error is
        logged: the login itself goes on."""
        try:
            return await asyncio.to_thread(self.state.store.record_login, userid, datetime.now(UTC).isoformat(), address)
        except sqlite3.Error as exc:
            log.warning("could not store the login of %s: %s", userid, exc)
            return None

    async def _pad(self, arrived: float) -> None:
        """Answer a refusal no earlier than MIN_REFUSAL_SECONDS after the request arrived."""
        delay = arrived + MIN_REFUSAL_SECONDS - self.throttle.now()
        if delay > 0:
            await self._sleep(delay)

    async def logout(self, request: Request) -> Response:
        """“Logout”: the session ends in every application. It only takes rights away: it works while the administrators
        cannot be read (e.g. on a shared PC). The token is checked before the session is touched."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        form = await request.form(max_files=0, max_fields=2, max_part_size=1024)
        cookie = request.cookies.get(COOKIE)
        session = self.state.sessions.get(cookie, refresh=False)
        if session is not None:
            if not self._same_origin(request):
                return self._say_no(request, 403, "Form refused (wrong origin).")
            if not session.check_csrf(str(form.get("csrf") or "")):
                return self._say_no(request, 403, "Form refused (expired page).")
            self.state.sessions.end(cookie)
            log.info("logout %s", session.userid)
        # No Clear-Site-Data: browsers apply it to the whole domain (every *.example.net site).
        return self._forget(request, self._goto(login_path(OWN)))

    # ----- menus -------------------------------------------------------------------

    async def home(self, request: Request) -> Response:
        """/voice-apps/: the home page, through the login page when needed."""
        return self._redirect("/about") if self._https(request) else self._refuse(403, "HTTPS only.")

    async def go(self, request: Request) -> Response:
        """The "Go" button of the "Navigation" and "Related Links" menus. Only fixed targets: never a URL taken from the
        request."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        target = request.query_params.get("to", "")
        if target in RELATED:
            return self._redirect(RELATED[target])
        return self._open(self._chosen(target))

    # ----- pages -------------------------------------------------------------------

    async def about(self, request: Request) -> Response:
        """The first page, as CUCM's showHome.do: the version, what it is installed on, the last successful read of CUCM
        (CUCM's: its last backup), and the previous login."""
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        state, age = self.state, self.state.admins_age()
        if age is not None:
            read = texts.age(0, age)
        elif state.problem is not None:
            read = "none yet (the reads fail: see System > CUCM Settings)"
        else:
            read = "none yet (the service is starting)"
        return self.page(
            "voiceapps/about.html", session, topic="about", short_name="Voice Apps",
            about=[OWN_PAGES.notice], facts=[
                f"System version: {voiceapps.__version__}",
                f"Installation: {system()}, Python {platform.python_version()}, server {socket.gethostname()}",
                f"Last Successful CUCM Read: {read}", f"Installed Applications: {len(state.installed.products())}"])

    async def admins(self, request: Request) -> Response:
        """“Administrators”: who may log in, as last read from CUCM. Read-only: CUCM's access control groups decide."""
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        state, api_user = self.state, self.state.cfg.cucm.api_user.casefold()
        listing = lists.listing(request.query_params, session.lists, "admins", path="/admins",
                                columns=[Column(key, word) for key, word in ACCOUNT_COLUMNS],
                                search=("userid", "name", "group"))
        shown = listing.show(state.admins or (), {key: lambda a, key=key: account_values(a)[key] for key, _ in ACCOUNT_COLUMNS})
        rows = []
        for admin in shown:
            userid, *others = account_cells(admin)
            also = "Also the applications' AXL account" if admin.key == api_user else ""
            rows.append(ListRow([Cell(userid, more=also), *others]))
        age = state.admins_age()
        if age is None:
            read = ("warning", "The administrators have not been read in CUCM yet.")
        else:
            at = datetime.fromtimestamp(time.time() - age, UTC).isoformat()
            read = ("info", f"Administrators read in CUCM on {self.when(at)}")
        notes = [("warning", note) for note in (state.admins.notes if state.admins is not None else ())]
        access_page = SETTINGS_PAGES["access"].path
        named = {key: ", ".join(getattr(state.cfg.web, key.removeprefix("web."))) for key in ACCESS_KEYS}
        return self.page(
            "voiceapps/findlist.html", session, title="Find and List Administrators", topic="administrators",
            listing=listing, rows=rows, name="Administrators",
            empty="No administrator: nobody can log in.",
            messages=[*listing.result, read, *notes],
            groups=[Group("Administrator Information", [
                Fact(FIELDS[key].label, names or "None", to=access_page if names else "") for key, names in named.items()])])

    async def applications(self, request: Request) -> Response:
        """“Installed Applications”: each application's version, whether its service runs, and its login."""
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        products = self.state.installed.products()
        statuses = await asyncio.to_thread(self.state.installed.statuses, products)
        installation = await asyncio.to_thread(self.installer.last)
        service = {None: "Unknown", True: "Running", False: Cell("Not running", icon="error")}
        listing = lists.listing({}, {}, "applications", path="/applications", columns=APPLICATION_COLUMNS)
        rows = [ListRow([Cell(p.name, to=self.site + p.url), p.url, statuses[p.key].version or "Unknown",
                         service[statuses[p.key].running], "This server's login" if p.shared_login else "Its own login page"])
                for p in listing.show(products, {})]
        return self.page(
            "voiceapps/findlist.html", session, title="Installed Applications", topic="applications", listing=listing,
            rows=rows, name="Installed Applications",
            empty="No application is installed. Install one in Software Upgrades > Install/Upgrade.",
            related=[*([("installation", "Installation Status")] if installation is not None else []),
                     ("software", "Install/Upgrade")],
            groups=[Group("Voice Apps Information", [Fact("Version", voiceapps.__version__), Fact("Level", voiceapps.LEVEL)])])


__all__ = ["COOKIE", "IDLE_SECONDS", "AdminViews"]
