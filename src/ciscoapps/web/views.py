"""The pages (HTTPS, behind Apache): the host's login page, and Cisco Apps Administration.

    GET  /                        the login page, with the application to open (?app=cisco-pdm); logged in: that application
    POST /                        log in with a CUCM administrator's account, then to the application chosen; or its
                                  “Go” button: to the application's login page
    /cisco-apps/...               Cisco Apps Administration:
      about                       “About”: its home page, as CUCM's
      logout, go                  “Logout”; the "Navigation" and "Related Links" menus (fixed targets)
      session, session/keepalive  the inactivity box (static/idle.js)
      admins                      who may log in (read from CUCM), read-only
      applications                “Installed Applications”
      software, software/...      Software Upgrades > Install/Upgrade, “Installation Status” (web/software.py)
      settings/<page>             CUCM Settings, Administrator Access, General Settings (web/settings.py)
      setup, setup/...            the setup wizard, opened by a one-time code (web/setup.py)
      help/, help/<topic>         the online help (web/onlinehelp.py)
      cisco-apps.css, idle.js     the pages' style sheet and only script

Apache serves CUCM's images itself (/cisco-apps/cucm/<name>, deploy/apache/cisco-apps-ssl.conf).

One login opens every application that shares it (private.py); an application that has its own login page is only a link
here. Until CUCM is set up, every page sends to the setup wizard.

The pages copy the look and the navigation of CUCM's administration pages: header, menu bar, title bar, toolbar, Status
box. The menus open with CSS only. One script, allowed by its exact address: CUCM's inactivity box; every page works
without it.

Apache adds "X-Cisco-Apps-Https: 1" on its HTTPS site only; requests without it are refused, so these pages are never
served over plain HTTP.

Who may log in is CUCM's decision (cucm/admins.py). The login sends the password to CUCM only for an administrator, once:
by AXL for an application user (cucm/logins.py), by UDS for an end user. Every request checks the session's account
against the administrators again (web/access.py).

Every form posts a token of the session, and the browser's Origin must be this site. Administrators' passwords are never
stored or logged. The password of CUCM's AXL account is kept in the database, and never shown back, logged or put in a URL.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import ipaddress
import logging
import math
import sqlite3
import time
from collections.abc import Awaitable
from datetime import UTC, datetime
from importlib import resources
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo

import jinja2
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

import ciscoapps
from ciscoapps.clean import clean_text
from ciscoapps.cucm.admins import APPLICATION, STALE, Admin
from ciscoapps.cucm.logins import ACCEPTED, NO_ROLE, REFUSED, LoginError, valid_password
from ciscoapps.cucm.uds import UdsError, UdsNoAccess, valid_userid
from ciscoapps.net import parse_ip
from ciscoapps.plural import plural
from ciscoapps.products import OWN, Product
from ciscoapps.proxy import client_ip
from ciscoapps.web import access, findlist
from ciscoapps.web import fields as setting_fields
from ciscoapps.web.access import OWN_PAGES, login_path
from ciscoapps.web.cucmcheck import CucmChecks, sent_key
from ciscoapps.web.findlist import SEARCH_OPS, matches, text_key
from ciscoapps.web.onlinehelp import HELP_PATH, HelpPages, long_date, topic_for
from ciscoapps.web.sessions import (
    API_USER_FAILURES,
    IDLE_SECONDS,
    MIN_REFUSAL_SECONDS,
    QUIET_SECONDS,
    USER_FAILURES,
    LoginThrottle,
    Session,
    SessionStore,
)
from ciscoapps.web.settings import PAGES as SETTINGS_PAGES
from ciscoapps.web.settings import SETTINGS_BODY, SettingsPages
from ciscoapps.web.setup import SETUP_BODY, SETUP_PATH, SetupPages, Wizard
from ciscoapps.web.software import SOFTWARE_PATH, STATUS_PATH, Installer, SoftwarePages
from ciscoapps.web.status import leading

if TYPE_CHECKING:
    from ciscoapps.server import State

log = logging.getLogger(__name__)

ROOT = "/cisco-apps"  # the administration pages' path
# __Host-: Secure, Path=/ and no Domain, so no other host (or the plain-HTTP side of this one) can plant a session
# cookie in the browser. Path=/ also brings it to the applications.
COOKIE = "__Host-cisco-apps"
LAST_COOKIE = "__Host-cisco-apps-last"  # the application last opened, chosen again on the login page
LAST_SECONDS = 365 * 86400
HTTPS_HEADER = "x-cisco-apps-https"
SMALL_BODY = 16 * 1024  # forms other than a settings page's or the setup wizard's CUCM step
MAX_UPLOAD = max(SETTINGS_BODY, SETUP_BODY)

# “Administrators”: its search fields and its columns' sorts.
ADMIN_FIELDS = {"userid": "User ID", "name": "Name", "group": "Administrator Through"}
ADMIN_SORTS = {
    "userid": lambda a: a.key,
    "name": lambda a: text_key("" if a.kind == APPLICATION else a.display_name),
    "kind": lambda a: text_key("Application User" if a.kind == APPLICATION else "End User"),
    "groups": lambda a: text_key(", ".join(_admin_values(a, "group"))),
    "check": lambda a: a.check,
}


def _admin_values(admin: Admin, field: str) -> list[str]:
    """What “Administrators”' search looks at in a row, for a search field (ADMIN_FIELDS)."""
    if field == "name":
        return ["" if admin.kind == APPLICATION else admin.display_name]
    if field == "group":
        return [*admin.groups, *(["Administrator Accounts"] if admin.named else [])]
    return [admin.userid]


REFRESH_WAIT_SECONDS = 20  # a page waits this long for CUCM or GitHub (Apache's proxy gives up at 30)
FORM_USED = ("This form was already sent, or its page is too old: nothing was done again. Check the page as it is "
             "now, then try again if needed.")
# The lists and pages, by the name the "Related Links" menus give them (go()).
RELATED = {"admins": "/admins", "applications": "/applications", "software": SOFTWARE_PATH, "installation": STATUS_PATH,
           **{f"settings_{name}": page.path for name, page in SETTINGS_PAGES.items()}}

# Login messages. A wrong password, an account that is not an administrator and a missing role get the same answer, so
# the page does not tell who is an administrator.
LOGIN_EMPTY = "Enter your username and your password."
LOGIN_REFUSED = "Wrong username or password, or account not authorized."
LOGIN_BUSY = "A check is already in progress. Try again in a few seconds."
LOGIN_CHECK_DOWN = "The password check by CUCM is unavailable. Try again later."
LOGIN_LIST_DOWN = ("The list of administrators could not be read from CUCM: no login possible for now. Try again "
                   "later.")
SESSION_ENDED = "Your account is no longer an administrator in CUCM: the session is closed."
SESSION_EXPIRED = "Your session has expired. Please log in again."
SESSION_RESTARTED = "Cisco Apps was restarted. Please log in again."
OWN_LOGIN = "{name} has its own login page: click Go."

# The inactivity box (CUCM's “Your Session is about to expire.”): opened WARNING_SECONDS before the session ends by
# static/idle.js, the only script of the pages (the CSP names it exactly). “Continue” posts to SESSION_PATH +
# "/keepalive" with the session's token in CSRF_HEADER.
WARNING_SECONDS = 5 * 60
IDLE_SCRIPT = "/idle.js"
SESSION_PATH = "/session"
CSRF_HEADER = "x-csrf-token"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; img-src 'self' data:; form-action 'self'; "
        "frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}


def csp_path(path: str) -> str:
    """A path as a CSP source expression may hold it (no trailing "/"): percent-encoded where it is not a plain URL
    path character, ";" and "," (which end a directive) included."""
    return quote(path.rstrip("/"), safe="/-._~!$&()*+=:@%")


def public_origin(url: str) -> str:
    """The Origin browsers send for pages under this URL: lower-case host, no default port."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    default = {"https": 443, "http": 80}.get(parts.scheme)
    return f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port not in (None, default) else "")


class AdminViews(SetupPages, SettingsPages, SoftwarePages, CucmChecks, HelpPages):
    def __init__(self, state: State, *, over_tcp: bool = False, throttle: LoginThrottle | None = None,
                 sleep=asyncio.sleep) -> None:
        """`over_tcp`: the service listens on a TCP port of this machine (a test), not on its Unix socket."""
        self.state = state
        self.over_tcp = over_tcp
        self.throttle = throttle or LoginThrottle()  # also counts the live tests of Cisco Apps' CUCM account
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
        self._started = state.sessions._clock()  # the sessions of before are lost (_login_shown)
        self.site = state.url  # https://svc.example.net
        self.base = state.url + ROOT
        self.origin = public_origin(self.site)
        self._logging_in: set[str] = set()  # user IDs with a login check in progress
        self._cucm_tasks: set[asyncio.Task] = set()  # CUCM operations that outlived their page (see _bounded)
        self._env = jinja2.Environment(
            loader=jinja2.PackageLoader("ciscoapps.web", "templates"),
            autoescape=True,
            undefined=jinja2.StrictUndefined,
        )
        self._env.filters["when"] = self._when
        self._env.filters["long_when"] = self._long_when
        self._env.globals["plural"] = plural  # {{ n }} {{ plural("entry", "entries", n) }}
        self._env.tests["application"] = lambda kind: kind == APPLICATION
        # A setting's value as its form field shows it (the settings pages and the setup wizard).
        self._env.globals["as_text"] = lambda key, value: setting_fields.as_text(setting_fields.FIELDS[key], value)
        static = resources.files("ciscoapps.web").joinpath("static")
        self._css = static.joinpath("cisco-apps.css").read_bytes()
        self._idle_js = static.joinpath("idle.js").read_bytes()
        # In their URLs: browsers keep them an hour, a new version must not wait for that.
        self._css_url = f"{self.base}/cisco-apps.css?v={hashlib.sha256(self._css).hexdigest()[:12]}"
        self._idle_js_url = f"{self.base}{IDLE_SCRIPT}?v={hashlib.sha256(self._idle_js).hexdigest()[:12]}"

    def routes(self) -> list[Route]:
        def page(path: str, view, **more) -> Route:
            return Route(f"{ROOT}{path}", view, **more)

        def form(path: str, view, size: int = SMALL_BODY, methods=("POST",)) -> Route:
            return page(path, view, methods=list(methods), max_body_size=size)

        both = ("GET", "POST")
        return [
            Route("/", self.login, methods=list(both), max_body_size=SMALL_BODY),
            page("", self.home),
            page("/", self.home),
            page("/about", self.about),
            page("/go", self.go),
            form("/logout", self.logout),
            page(SESSION_PATH, self.session_left),
            form(f"{SESSION_PATH}/keepalive", self.session_keepalive),
            page("/admins", self.admins),
            page("/applications", self.applications),
            page(SOFTWARE_PATH, self.software),
            form(f"{SOFTWARE_PATH}/check", self.software_check),
            form(f"{SOFTWARE_PATH}/install", self.software_install),
            page(STATUS_PATH, self.software_status),
            *(route for p in SETTINGS_PAGES.values() for route in (
                page(p.path, self.settings_view), form(f"{p.path}/save", self.settings_save, SETTINGS_BODY))),
            form(SETUP_PATH, self.setup_code, methods=both),
            form(f"{SETUP_PATH}/cucm", self.setup_cucm, SETUP_BODY, both),
            form(f"{SETUP_PATH}/admins", self.setup_admins, methods=both),
            form(f"{SETUP_PATH}/finish", self.setup_finish, methods=both),
            form(f"{SETUP_PATH}/quit", self.setup_quit),
            page(HELP_PATH, self.redirect_help),
            page(f"{HELP_PATH}/", self.help_contents),
            page(f"{HELP_PATH}/{{topic}}", self.help_topic),
            page("/cisco-apps.css", self.css),
            page(IDLE_SCRIPT, self.idle_script),
        ]

    # ----- the settings in service, as the pages use them -----------------------------------

    @property
    def ccmadmin_url(self) -> str:
        """Cisco Unified CM Administration's address ("" until CUCM is set up)."""
        return access.ccmadmin_url(self.state)

    @property
    def _headers(self) -> dict[str, str]:
        """The pages' security headers. Browsers apply form-action to the redirect of a form too: CUCM's origin (and
        only it) is added for the Navigation menu. The script and the addresses it calls, each by its exact URL."""
        cucm = self.ccmadmin_url.removesuffix("/ccmadmin/")
        csp = SECURITY_HEADERS["Content-Security-Policy"].replace(
            "form-action 'self'", f"form-action 'self' {cucm}".rstrip()
        )
        here = self.origin + csp_path(urlsplit(self.base).path)
        csp += (f"; script-src {here}{IDLE_SCRIPT}; "
                f"connect-src {here}{SESSION_PATH} {here}{SESSION_PATH}/keepalive")
        return {**SECURITY_HEADERS, "Content-Security-Policy": csp}

    @property
    def _tz(self) -> ZoneInfo | None:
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

    def _when(self, iso: str | None) -> str:
        """A stored time (ISO, UTC) as users read it: "2026-11-19 17:30 CET", in the pages' time zone."""
        local = self._local(iso)
        if local is None:
            return str(iso or "")
        return f"{local[0]:%Y-%m-%d %H:%M} {local[1]}"

    def _long_when(self, iso: str | None) -> str:
        """A stored time as CUCM's home page writes “last logged in … on”: "Tuesday, November 24, 2026 2:10 AM CET"."""
        local = self._local(iso)
        return str(iso or "") if local is None else long_date(*local)

    def _local(self, iso: str | None) -> tuple[datetime, str] | None:
        """A stored time (ISO, UTC) in the pages' time zone, with the zone's short name (else its offset)."""
        if not iso:
            return None
        try:
            moment = datetime.fromisoformat(str(iso))
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        try:
            local = moment.astimezone(self._tz)
        except (OverflowError, ValueError, OSError):  # e.g. a certificate "valid until 9999-12-31", east of UTC
            return None
        zone = local.strftime("%Z")
        if not zone or " " in zone or len(zone) > 6:  # e.g. Windows' "Paris, Madrid": the offset instead
            offset = local.strftime("%z")
            zone = f"UTC{offset[:3]}:{offset[3:]}"
        return local, zone

    # ----- answers ---------------------------------------------------------------

    def _goto(self, path: str) -> Response:
        """To a path of this host: the login page, an application."""
        return RedirectResponse(self.site + path, status_code=303, headers=self._headers)

    def _redirect(self, path: str) -> Response:
        """To one of Cisco Apps' own pages."""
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

    async def http_error(self, request: Request, exc: HTTPException) -> Response:
        """What Starlette answers by itself (a path no route has, a method its route does not take), with the pages'
        security headers too (create_app)."""
        return PlainTextResponse(exc.detail, status_code=exc.status_code,
                                 headers={**self._headers, **(exc.headers or {})})

    def _navigation(self) -> list[tuple[str, str]]:
        """The Navigation menu: (key, name) of each application, Cisco Apps' own pages, then CUCM's."""
        return [(entry["key"], entry["name"]) for entry in access.menu(self.state)]

    def _common(self) -> dict[str, object]:
        """What every template needs."""
        return {"site": self.site, "base": self.base, "css": self._css_url, "navigation": self._navigation(),
                "app": OWN, "app_name": OWN_PAGES.name}

    def _render(self, template: str, session: Session, status: int = 200, **context) -> Response:
        """A page of Cisco Apps Administration."""
        flash, session.flash = session.flash, []
        notice = access.cucm_notice(self.state)
        if notice:
            flash.insert(leading(flash), ("warning", notice))
        # “Help > This Page”: the page's help topic (web/onlinehelp.py).
        context.setdefault("help_topic", topic_for(template, context))
        page = self._env.get_template(template).render(
            **self._common(),
            session=session,
            flash=flash,
            # A single-use form token: only a page with such a form uses up one of the session's.
            form_token=session.new_form() if template in ("settings.html", "software.html") else "",
            # The inactivity box (base.html): its script, and the seconds left as the server counts them now.
            idle_js=self._idle_js_url,
            session_left=self._seconds_left(self.state.sessions.peek(session.id)),
            warning_seconds=WARNING_SECONDS,
            login_url=self.site + login_path(OWN),
            **context,
        )
        return HTMLResponse(page, status_code=status, headers=self._headers)

    async def _guard(self, request: Request, *, post: bool,
                     refresh: bool = True) -> tuple[Session | None, Response | None]:
        """The checks of every page: the session, or the response to send instead. refresh=False: a page that loads itself
        again is no use of the session."""
        if not self._https(request):
            return None, self._refuse(403, "HTTPS only.")
        if self.state.setup_mode:  # nobody can log in yet
            return None, self._redirect(SETUP_PATH)
        found = access.check(self.state, request.cookies.get(COOKIE, ""), OWN, refresh=refresh)
        if isinstance(found, access.Refused):
            if found.text:
                return None, self._refuse(503, found.text)
            return None, self._forget(request, self._goto(found.login))
        if post and not self._same_origin(request):
            log.warning("refused a form from another site for %s (Origin %r)", found.userid, request.headers.get("origin"))
            return None, self._refuse(403, "Form refused (wrong origin).")
        return found, None

    # ----- the page's own files -----------------------------------------------------

    async def css(self, request: Request) -> Response:
        return Response(self._css, media_type="text/css", headers={"Cache-Control": "max-age=3600"})

    async def idle_script(self, request: Request) -> Response:
        """static/idle.js, the inactivity box's script: the pages' only script, which the CSP allows by this exact
        address (its ?v= query does not count there)."""
        return Response(self._idle_js, media_type="text/javascript",
                        headers={"Cache-Control": "max-age=3600", "X-Content-Type-Options": "nosniff"})

    # ----- the inactivity box (static/idle.js) ----------------------------------------------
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
        found = access.check(self.state, cookie, OWN)
        if isinstance(found, access.Refused):
            return self._refuse(503, found.text) if found.text else self._session_over(request, found.login)
        return JSONResponse(self._seconds_left(self.state.sessions.peek(found.id)), headers=self._headers)

    # ----- the login page --------------------------------------------------------------

    def _chosen(self, *keys: str | None) -> Product:
        """The application the login page opens: the first of `keys` that is one, else the first one that shares this
        login."""
        menu = access.navigation(self.state)
        by_key = {p.key: p for p in menu}
        if self.ccmadmin_url:
            by_key[access.CCMADMIN] = Product(key=access.CCMADMIN, name=access.CCMADMIN_NAME, url="")
        found = next((by_key[k] for k in keys if k in by_key), None)
        return found or next(p for p in menu if p.shared_login)

    def _open(self, app: Product) -> Response:
        """To the application (its home page, or its own login page)."""
        if app.key == access.CCMADMIN:
            return RedirectResponse(self.ccmadmin_url, status_code=303, headers=self._headers)
        return self._remember(self._goto(app.url), app)

    @staticmethod
    def _remember(response: Response, app: Product) -> Response:
        """The next login page has this application chosen."""
        response.set_cookie(LAST_COOKIE, app.key, max_age=LAST_SECONDS, path="/", secure=True, httponly=True,
                            samesite="strict")
        return response

    def _login_page(self, app: Product, status: int = 200, *, error: str = "", notice: str = "", username: str = "",
                    ) -> Response:
        if not app.shared_login and not error:
            notice = OWN_LOGIN.format(name=app.name)
        page = self._env.get_template("login.html").render(
            **{**self._common(), "app": app.key, "app_name": app.name},
            session=None, notices=[app.notice] if app.notice else [], error=error, notice=notice, username=username,
            own_login=[p.name for p in self.state.installed.products() if not p.shared_login],
            user_failures=USER_FAILURES,
        )
        return HTMLResponse(page, status_code=status, headers=self._headers)

    async def login(self, request: Request) -> Response:
        """The login page. The password goes to CUCM only for an account in the administrators' list, exactly once, with
        the check of its kind (AXL for an application user, UDS for an end user), never both and never again. Every
        refusal (wrong password, not an administrator, missing role) gets the same answer, no earlier than
        MIN_REFUSAL_SECONDS after the request arrived, and is counted against the typed account and the client address:
        the page does not tell who is an administrator, and Cisco Apps stops before CUCM (or AD) would lock the account."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        if self.state.setup_mode:
            return self._redirect(SETUP_PATH)
        if request.method != "POST":  # GET, or HEAD (a monitoring check)
            return self._login_shown(request)
        if not self._same_origin(request):
            return self._refuse(403, "Form refused (wrong origin).")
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
            return self._login_page(app, status, error=error, username=typed)

        if not typed or not password:
            return again(400, LOGIN_EMPTY)
        # One attempt at a time per typed name, administrator or not: the marker comes from the typed text only, so it
        # cannot tell an administrator's name from another.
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
        app = self._chosen(request.query_params.get("app"), request.cookies.get(LAST_COOKIE))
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
            return self._open(app)
        if request.query_params.get("ended") == "1":
            return self._login_page(app, notice=SESSION_ENDED)
        # A session idle for so long is older than this service: until then, one that is not known was lost by its restart.
        restarted = self.state.sessions._clock() - self._started < IDLE_SECONDS
        return self._login_page(app, notice="" if not expired else SESSION_RESTARTED if restarted else SESSION_EXPIRED)

    async def _login_attempt(self, app: Product, typed: str, password: str, ip: str, arrived: float, again,
                             address: str) -> Response:
        """The rest of login(), with the typed name marked as in progress. Every refusal is padded while it still holds
        its place in the per-address count of checks in progress, administrator or not, so neither the timing nor a 429
        for a concurrent attempt tells who is one."""
        state, clients = self.state, self.state.clients
        admin = state.find_admin(typed)
        if admin is None and valid_userid(typed):
            # Someone added to the group a moment ago need not wait for the next read;
            # but the answer must not come later than a refusal would.
            remaining = arrived + MIN_REFUSAL_SECONDS - self.throttle.now()
            if remaining > 0:
                try:
                    await asyncio.wait_for(asyncio.shield(state.reload_admins()), remaining)
                except TimeoutError:
                    pass  # the read goes on; this attempt uses the list as it is
            admin = state.find_admin(typed)
        if admin is STALE or clients is None:
            log.error("login from %s refused: the administrators could not be read from CUCM (nothing sent)", ip)
            notice = access.cucm_notice(state)
            await self._pad(arrived)
            return again(503, LOGIN_LIST_DOWN + (f" {notice}" if notice else ""))
        # The throttle's key: CUCM's spelling for an administrator, else what was typed.
        key = admin.userid if admin is not None else typed
        api_user = admin is not None and admin.key == state.cfg.cucm.api_user.casefold()
        wait = self.throttle.wait(key, ip, limit=API_USER_FAILURES if api_user else USER_FAILURES)
        if wait > 0:
            log.warning("login throttled from %s%s", ip, f" for {admin.userid}" if admin is not None else "")
            await self._pad(arrived)
            minutes = math.ceil(wait / 60)
            return again(429, plural(
                "Too many attempts. Try again in {n} minute: Cisco Apps stops before CUCM locks the account.",
                "Too many attempts. Try again in {n} minutes: Cisco Apps stops before CUCM locks the account.", minutes,
            ).format(n=minutes))

        sendable = admin is not None and valid_userid(admin.userid) and valid_password(password)
        self.throttle.start(ip)
        pending = True
        started = self.throttle.now()
        outcome, error, display_name = None, None, admin.display_name if admin is not None else ""
        try:
            if sendable:
                try:
                    if admin.kind == APPLICATION:
                        outcome = (await clients.axl_login.check(admin.userid, password)).outcome
                    else:
                        try:
                            user = await clients.uds.authenticate(admin.userid, password)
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
                session = state.sessions.create(admin.userid, display_name or admin.userid, admin.kind)
                session.previous_login = await self._record_login(admin.userid, address)
                via = ", ".join(_admin_values(admin, "group"))
                log.info("login %s (%s, %s, %s) from %s, to %s", admin.userid, admin.kind, via, admin.check, ip, app.key)
                if app.key == OWN and await self._installation_of(admin.userid):
                    response = self._remember(self._redirect(STATUS_PATH), app)
                else:
                    response = self._open(app)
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
            log.error("login check failed for %s from %s: %s", admin.userid, ip, error)
            return again(503, LOGIN_CHECK_DOWN)
        self.throttle.failed(key, ip, started=started if sendable else None)
        if sendable and api_user:  # the API account's password reached CUCM: the live tests' count too
            self.throttle.failed_user(sent_key(key), started=started)
        if sendable:  # CUCM checked it: kept across a restart (a name only typed is never stored)
            await self._remember_failures(key)
        if not sendable:
            # Nothing was sent. The typed text is not logged: it may be a password typed in the wrong field.
            reason = "not an administrator's account" if admin is None else f"{admin.userid}: a value CUCM cannot take"
            log.warning("login refused from %s: %s (password not sent)", ip, reason)
        elif outcome == NO_ROLE:
            role = "an AXL role" if admin.kind == APPLICATION else '"Standard CCM End Users"'
            log.warning("login of %s from %s: password accepted, but CUCM refuses the check (no %s)",
                        admin.userid, ip, role)
        else:
            log.warning("login refused for %s from %s: CUCM refused the password", admin.userid, ip)
        return again(401, LOGIN_REFUSED)

    async def _remember_failures(self, userid: str, *, cleared: bool = False) -> None:
        """Store an administrator's failure streak (or its end), so that a restart does not clear it. A database error
        is logged: the login itself goes on."""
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
                return self._refuse(403, "Form refused (wrong origin).")
            if not session.check_csrf(str(form.get("csrf") or "")):
                return self._refuse(403, "Form refused (expired page).")
            self.state.sessions.end(cookie)
            log.info("logout %s", session.userid)
        # No Clear-Site-Data: browsers apply it to the whole domain (every *.example.net site).
        return self._forget(request, self._goto(login_path(OWN)))

    # ----- menus -------------------------------------------------------------------

    async def home(self, request: Request) -> Response:
        """/cisco-apps/: the home page, through the login page when needed."""
        return self._redirect("/about") if self._https(request) else self._refuse(403, "HTTPS only.")

    async def go(self, request: Request) -> Response:
        """The "Go" button of the "Navigation" and "Related Links" menus. Only fixed targets: never a URL taken from the
        request."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        target = request.query_params.get("to", "")
        if target in RELATED:
            return self._redirect(RELATED[target])
        return self._open(self._chosen(target, OWN))

    # ----- forms and long operations ---------------------------------------------------

    async def _form(self, request: Request, session: Session, *, max_fields: int, back: str, max_part_size: int = 4096,
                    once: bool = True):
        """Size, token of the session and single-use token of a form post. Returns (form, None), or (None, the response
        to send): an already used form goes back to `back`. once=False: a form that changes nothing may be sent again."""
        length = request.headers.get("content-length")
        if length is None or not length.isdigit() or int(length) > MAX_UPLOAD:
            return None, self._refuse(413, f"Request too large (at most {MAX_UPLOAD // 1024} KB).")
        form = await request.form(max_files=0, max_fields=max_fields, max_part_size=max_part_size)
        if not session.check_csrf(str(form.get("csrf") or "")):
            return None, self._refuse(403, "Form refused (expired page): reload the page and try again.")
        if once and not session.use_form(str(form.get("form") or "")):
            # This page's form was already sent (double click, back button): do nothing again.
            log.info("%s sent an already used form (%s)", session.userid, back)
            session.flash.append(("warning", FORM_USED))
            return None, self._redirect(back)
        return form, None

    async def _bounded(self, work: Awaitable[object]) -> object | None:
        """Run a CUCM operation, or a look at GitHub, and wait for it at most REFRESH_WAIT_SECONDS (under the proxy's
        timeout). One that takes longer goes on, never cut half-way. Returns its result, None if still running."""
        task = asyncio.ensure_future(work)
        self._cucm_tasks.add(task)
        task.add_done_callback(self._cucm_tasks.discard)
        try:
            return await asyncio.wait_for(asyncio.shield(task), REFRESH_WAIT_SECONDS)
        except TimeoutError:
            return None

    # ----- system -----------------------------------------------------------

    async def admins(self, request: Request) -> Response:
        """“Administrators”: who may log in, as last read from CUCM. Read-only: CUCM's access control groups decide."""
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        state = self.state
        age = state.admins_age()
        read_at = None if age is None else datetime.fromtimestamp(time.time() - age, UTC).isoformat()
        listed: list[Admin] = list(state.admins) if state.admins is not None else []
        found = findlist.listing(request.query_params, session.lists, "admins", path="/admins", fields=ADMIN_FIELDS,
                                 default_field="userid", sorts=ADMIN_SORTS, default_sort="userid")
        return self._render(
            "admins.html",
            session,
            title="Administrators",
            admins=found.show(listed, lambda a: matches(_admin_values(a, found.field), found.op, found.query),
                              ADMIN_SORTS),
            listed=len(listed),
            listing=found,
            fields=ADMIN_FIELDS,
            ops=SEARCH_OPS,
            groups=state.cfg.web.admin_groups,
            users=state.cfg.web.admin_users,
            notes=[("warning", note) for note in (state.admins.notes if state.admins is not None else ())],
            read_at=read_at,
            api_user=state.cfg.cucm.api_user.casefold(),
            refresh=state.cfg.web.admin_refresh_seconds,
        )

    async def applications(self, request: Request) -> Response:
        """“Installed Applications”: each application's version, whether its service runs, and its login."""
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        products = self.state.installed.products()
        statuses = await asyncio.to_thread(self.state.installed.statuses, products)
        installation = await asyncio.to_thread(self.installer.last)
        return self._render("applications.html", session, title="Installed Applications",
                            applications=[(p, statuses[p.key]) for p in products],
                            version=ciscoapps.__version__, level=ciscoapps.LEVEL, installation=installation is not None)


__all__ = ["COOKIE", "IDLE_SECONDS", "AdminViews"]
