"""The pages of an application that uses the common login (Starlette and Jinja2): everything that is the same in all of
them, so that they cannot differ. The header with the "Navigation" menu, who may see a page, Logout, the inactivity box,
and the security headers.

    class Views(CommonPages):
        def __init__(self, apps: VoiceApps, base: str) -> None:       # base: "https://svc.example.net/pdm"
            self.set_up_common(apps, base, name="Phone Directories Manager")
            self._env = jinja2.Environment(loader=jinja2.ChoiceLoader([own_templates, common_templates()]), ...)

        def routes(self):
            return [*self.common_routes(), Route("/ui/about", self.about), ...]

        def _https(self, request) -> bool: ...                        # did Apache's HTTPS site send it?

        async def about(self, request):
            session, refused = await self._guard(request, post=False)
            if refused is not None:
                return refused
            return HTMLResponse(template.render(**self.common_context(session), ...), headers=self._headers)

A page's template includes "voiceapps/idle_head.html" in its <head>, "voiceapps/header.html" at its top and
"voiceapps/idle.html" at its end. The style sheet stays the application's.
"""

from __future__ import annotations

import hashlib
import logging
from importlib import resources
from typing import Any
from urllib.parse import quote, urlsplit

import jinja2
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route

from voiceapps_client import COOKIE, LoginNeeded, Refused, Session, Unavailable, VoiceApps

log = logging.getLogger(__name__)

WARNING_SECONDS = 5 * 60  # the inactivity box opens this long before the session ends
IDLE_SCRIPT = "/static/idle.js"
SESSION_PATH = "/session"
CSRF_HEADER = "x-csrf-token"
ADMINISTRATORS_ONLY = "This page is for administrators only."
SMALL_BODY = 16 * 1024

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


def common_templates() -> jinja2.BaseLoader:
    """The templates every application includes: "voiceapps/header.html", "voiceapps/idle_head.html" and
    "voiceapps/idle.html"."""
    return jinja2.PackageLoader("voiceapps_client", "templates")


class CommonPages:
    """A mixin of the application's views class, which has the method _https(request)."""

    ROOT = "/ui"  # where the application's routes begin (Apache maps its public address there)

    def set_up_common(self, apps: VoiceApps, base: str, *, name: str, scripts: tuple[str, ...] = (),
                      calls: tuple[str, ...] = ()) -> None:
        """`base`: the pages' public address, without a last "/". `name`: the header's title. `scripts` and `calls`:
        paths under `base` of the application's own scripts, and of what they call, besides the inactivity box's."""
        self.apps = apps
        self.base = base
        self.app_name = name
        self.origin = self.site = public_origin(base)
        here = self.origin + csp_path(urlsplit(base).path)
        self._csp_scripts = " ".join(here + path for path in (IDLE_SCRIPT, *scripts))
        self._csp_calls = " ".join(here + path for path in (SESSION_PATH, f"{SESSION_PATH}/keepalive", *calls))
        self._idle_js = resources.files("voiceapps_client").joinpath("static/idle.js").read_bytes()
        # In its URL: browsers keep it an hour, a new version must not wait for that.
        self._idle_js_url = f"{base}{IDLE_SCRIPT}?v={hashlib.sha256(self._idle_js).hexdigest()[:12]}"

    def common_routes(self) -> list[Route]:
        return [
            Route(self.ROOT, self.home),
            Route(f"{self.ROOT}/", self.home),
            Route(f"{self.ROOT}/login", self.home),  # the application's own login page, before it used the common one
            Route(f"{self.ROOT}/logout", self.logout, methods=["POST"], max_body_size=SMALL_BODY),
            Route(f"{self.ROOT}{SESSION_PATH}", self.session_left),
            Route(f"{self.ROOT}{SESSION_PATH}/keepalive", self.session_keepalive, methods=["POST"],
                  max_body_size=SMALL_BODY),
            Route(f"{self.ROOT}{IDLE_SCRIPT}", self.idle_script),
        ]

    # ----- what the pages are made with -----------------------------------------------------

    def common_context(self, session: Session | None) -> dict[str, Any]:
        """What the common templates need. `session` None: a page shown to somebody no longer logged in."""
        return {
            "site": self.site,
            "base": self.base,
            "app": self.apps.key,
            "app_name": self.app_name,
            "session": session,
            "navigation": self.apps.menu if session is None else session.apps,
            "idle_js": self._idle_js_url,
            "session_left": None if session is None else self._seconds_left(session),
            "warning_seconds": WARNING_SECONDS,
            "login_url": self.site + self.apps.login_path,
        }

    @property
    def _headers(self) -> dict[str, str]:
        """The pages' security headers. Browsers apply form-action to the redirect of a form too: CUCM's origin (and only
        it) is added for the Navigation menu, as last given for an administrator. The scripts and the addresses they call,
        each by its exact URL (not 'self':
        the same HTTPS origin serves the other applications). No inline script, no eval."""
        elsewhere = sorted({public_origin(app.url) for app in self.apps.menu if app.url.startswith("https://")})
        csp = SECURITY_HEADERS["Content-Security-Policy"].replace(
            "form-action 'self'", " ".join(["form-action 'self'", *elsewhere]))
        csp += f"; script-src {self._csp_scripts}; connect-src {self._csp_calls}"
        return {**SECURITY_HEADERS, "Content-Security-Policy": csp}

    def _url(self, path: str) -> str:
        return self.base + path

    def _redirect(self, path: str) -> Response:
        """To a page of this application."""
        return RedirectResponse(self._url(path), status_code=303, headers=self._headers)

    def _refuse(self, status: int, text: str) -> Response:
        return PlainTextResponse(text, status_code=status, headers=self._headers)

    async def http_error(self, request: Request, exc: HTTPException) -> Response:
        """What Starlette answers by itself (a path no route has, a method its route does not take), with the pages'
        security headers too: the application's exception handler."""
        return PlainTextResponse(exc.detail, status_code=exc.status_code, headers={**self._headers, **(exc.headers or {})})

    @staticmethod
    def _forget(request: Request, response: Response) -> Response:
        """The browser drops the cookie of a session that ended. Only the one it sent: after a link on another site it
        sends none (SameSite=Strict), and the session it did not name may well be alive, in every application."""
        if COOKIE in request.cookies:
            response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="strict")
        return response

    def _to_login(self, request: Request, location: str) -> Response:
        """To the host's login page."""
        return self._forget(request, RedirectResponse(self.site + location, status_code=303, headers=self._headers))

    # ----- who may see a page -----------------------------------------------------------------

    def _https(self, request: Request) -> bool:
        """True if Apache's HTTPS site sent the request (the application's own marker header)."""
        raise NotImplementedError

    def _same_origin(self, request: Request) -> bool:
        """Browsers send Origin with every form post; a missing or "null" Origin is refused."""
        site = request.headers.get("sec-fetch-site")
        if site is not None and site != "same-origin":
            return False
        return request.headers.get("origin") == self.origin

    async def _guard(self, request: Request, *, post: bool, refresh: bool = True,
                     users: bool = False) -> tuple[Session | None, Response | None]:
        """The checks of every page: the session, or the response to send instead. voice-apps answers at each click: an
        account removed from its group in CUCM loses its access within minutes, and nobody gets in while CUCM's list is
        too old to decide. refresh=False: the request is no use of the session (a page that reloads itself).

        users=True: this page is for users too (session.role), and shows or changes only what is theirs. Without it, a user
        is refused: a page that nobody thought of stays closed."""
        if not self._https(request):
            return None, self._refuse(403, "HTTPS only.")
        foreign = post and not self._same_origin(request)
        try:
            session = await self.apps.session(request.cookies.get(COOKIE), refresh=refresh and not foreign)
        except LoginNeeded as need:
            return None, self._to_login(request, need.location)
        except Unavailable as problem:
            # The home page would say the same again. The host's address leads a user to what is open to them (while
            # voice-apps runs).
            home = "" if self.apps.answering is False else self.site + self.apps.login_path
            return None, self._say_no(request, 503, str(problem), home=home, navigation=problem.apps)
        if foreign:
            log.warning("refused a form from another site for %s (Origin %r)", session.userid, request.headers.get("origin"))
            return None, self._say_no(request, 403, "Form refused (wrong origin).")
        self._timezone = session.timezone  # the server's, the same for everybody
        if not (session.administrator or users):
            log.warning("refused %s to %s, a user: it is for administrators", request.url.path, session.userid)
            return None, self._say_no(request, 403, ADMINISTRATORS_ONLY, navigation=session.apps)
        return session, None

    def _say_no(self, request: Request, status: int, text: str, *, home: str = "", navigation: Any = None) -> Response:
        """The answer to a page that is refused: a line of text; a page, with the kit (voiceapps_client.pages), whose link is
        `home` and whose Navigation menu is this one."""
        return self._refuse(status, text)

    async def home(self, request: Request) -> Response:
        """The application's own address: its home page, “About” (through the login page when needed)."""
        return self._redirect("/about") if self._https(request) else self._refuse(403, "HTTPS only.")

    async def logout(self, request: Request) -> Response:
        """Logout, in every application of the host. It only takes rights away: it works while the administrators' list
        cannot be read. voice-apps checks the form's token: a page of an earlier session ends nothing."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        if not self._same_origin(request):
            return self._say_no(request, 403, "Form refused (wrong origin).")
        form = await request.form(max_files=0, max_fields=2, max_part_size=1024)
        try:
            location = await self.apps.logout(request.cookies.get(COOKIE), str(form.get("csrf") or ""))
        except Refused:
            return self._say_no(request, 403, "Form refused (expired page).")
        except Unavailable as problem:  # the session goes on in voice-apps: said, not hidden
            return self._say_no(request, 503, str(problem))
        # No Clear-Site-Data: browsers apply it to the whole domain (every *.example.net site).
        return self._to_login(request, location)

    # ----- the inactivity box (static/idle.js) ----------------------------------------------
    # As CUCM's: it opens WARNING_SECONDS before the session ends, “Continue” or “Sign Out”.
    # One deliberate difference: “Continue” really extends the session (CUCM's sends nothing).
    # voice-apps stays the authority: a page that never calls still ends on time.

    async def idle_script(self, request: Request) -> Response:
        return Response(self._idle_js, media_type="text/javascript",
                        headers={"Cache-Control": "max-age=3600", "X-Content-Type-Options": "nosniff"})

    @staticmethod
    def _seconds_left(session: Session) -> dict[str, int]:
        return {"idle_left": session.idle_left, "max_left": session.max_left}

    def _session_over(self, request: Request, location: str) -> Response:
        """The session ended: 401, with where the page goes."""
        return self._forget(request, JSONResponse({"login": self.site + location}, status_code=401, headers=self._headers))

    async def session_left(self, request: Request) -> Response:
        """GET .../session: {idle_left, max_left}, the seconds before this session ends; 401 once it ended. Asking is no
        activity: the session is not refreshed."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        site = request.headers.get("sec-fetch-site")
        if site is not None and site != "same-origin":
            return self._refuse(403, "Refused (another site).")
        try:
            session = await self.apps.session(request.cookies.get(COOKIE), refresh=False)
        except LoginNeeded as need:
            return self._session_over(request, need.location)
        except Unavailable as problem:
            return self._refuse(503, str(problem))
        token = request.headers.get(CSRF_HEADER)
        if token is not None and not session.check_csrf(token):
            # The page belongs to an earlier session (logged in again in another tab): its box stops; it must neither
            # extend nor end the session the cookie now carries.
            return JSONResponse({"stale": True}, status_code=409, headers=self._headers)
        return JSONResponse(self._seconds_left(session), headers=self._headers)

    async def session_keepalive(self, request: Request) -> Response:
        """POST .../session/keepalive, the box's “Continue”: the session counts as used now, with the session's token in
        CSRF_HEADER. Origin and token are checked before the session is touched: a refused call extends nothing."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        cookie = request.cookies.get(COOKIE)
        try:
            quiet = await self.apps.session(cookie, refresh=False)
            if not (self._same_origin(request) and quiet.check_csrf(request.headers.get(CSRF_HEADER))):
                log.warning("refused a keep-alive for %s (Origin %r, or an expired page)", quiet.userid,
                            request.headers.get("origin"))
                return self._refuse(403, "Refused (wrong origin or expired page).")
            session = await self.apps.session(cookie)
        except LoginNeeded as need:
            return self._session_over(request, need.location)
        except Unavailable as problem:
            return self._refuse(503, str(problem))
        return JSONResponse(self._seconds_left(session), headers=self._headers)
