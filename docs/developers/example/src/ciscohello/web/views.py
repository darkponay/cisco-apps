"""The pages. Apache maps the public address, https://<host>/hello/..., to /ui/... here.

    GET  /ui/about           the page after the login
    GET  /ui/greeting        System > Greeting: the form
    POST /ui/greeting/save   its button Save
    GET  /ui/static/cisco-hello.css

CommonPages, in Cisco Apps' library, does what is the same in every application: the login, the header and its Navigation
menu, Logout, the inactivity box, the security headers.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.metadata
import logging
import platform
import socket
from datetime import datetime
from importlib import resources
from zoneinfo import ZoneInfo

import jinja2
from ciscoapps_client import Session
from ciscoapps_client.web import CommonPages, common_templates
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response
from starlette.routing import Route

from ciscohello.server import APP, State

NAME = "Cisco Hello"  # the title of the header: the name of the product file
HTTPS_HEADER = "x-cisco-hello-https"  # set by deploy/apache/cisco-hello-ssl.conf, and only there
CSS = "/static/cisco-hello.css"
LONGEST = 100
log = logging.getLogger(__name__)


def version() -> str:
    """The version that is installed: the one of pyproject.toml."""
    try:
        return importlib.metadata.version(APP)
    except importlib.metadata.PackageNotFoundError:
        return "not installed (a folder of the code)"


def problem(text: str) -> str:
    """What is wrong with a greeting, in CUCM's words; "" when nothing is."""
    if not text:
        return "Greeting - is Required. Please specify a value and try again."
    if len(text) > LONGEST:
        return f"Greeting cannot contain more than {LONGEST} characters. Please correct the value for Greeting to continue."
    if not text.isprintable():
        return "Greeting contains one or more invalid characters. Please correct the value for Greeting to continue."
    return ""


class Views(CommonPages):
    def __init__(self, state: State) -> None:
        self.state = state
        self.set_up_common(state.apps, state.config.admin_base_url, name=NAME)
        # This application's templates, then the library's. autoescape: a text that somebody typed never becomes HTML.
        self._env = jinja2.Environment(
            loader=jinja2.ChoiceLoader([jinja2.PackageLoader("ciscohello.web"), common_templates()]),
            autoescape=True, undefined=jinja2.StrictUndefined)
        self._css = resources.files("ciscohello.web").joinpath(f".{CSS}").read_bytes()
        # Browsers keep the style sheet for an hour. Its address changes with it: a new version is seen at once.
        self._css_url = f"{self.base}{CSS}?v={hashlib.sha256(self._css).hexdigest()[:12]}"

    def routes(self) -> list[Route]:
        return [
            *self.common_routes(),
            Route("/ui/about", self.about),
            Route("/ui/greeting", self.greeting),
            Route("/ui/greeting/save", self.save_greeting, methods=["POST"], max_body_size=16 * 1024),
            Route(f"/ui{CSS}", self.css),
        ]

    def _https(self, request: Request) -> bool:
        """CommonPages asks: did the request come over HTTPS? Apache's header says so, and only Apache reaches the socket."""
        return request.headers.get(HTTPS_HEADER) == "1"

    def _render(self, template: str, session: Session, status: int = 200, **values) -> Response:
        """A page: its template, what the common header needs, and the messages kept for it (flash)."""
        messages, session.flash = session.flash + values.pop("messages", []), []
        text = self._env.get_template(template).render(
            **self.common_context(session), css=self._css_url, messages=messages, **values)
        return HTMLResponse(text, status_code=status, headers=self._headers)

    async def css(self, request: Request) -> Response:
        return Response(self._css, media_type="text/css", headers={"Cache-Control": "max-age=3600"})

    # ----- the pages ------------------------------------------------------------------------------

    async def about(self, request: Request) -> Response:
        # Every page begins with these three lines: who asks? `refused` is the answer to give when nobody may see the page.
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        saved = await asyncio.to_thread(self.state.store.greeting)  # in a thread: the other pages do not wait for the disk
        return self._render(
            "about.html", session, title=NAME, greeting=saved.text if saved else "not set yet",
            version=version(), host=socket.gethostname(), python=platform.python_version(),
            publisher=self.state.settings.publisher or "not set up yet", last_login=self._last_login(session))

    async def greeting(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        saved = await asyncio.to_thread(self.state.store.greeting)
        return self._greeting_page(session, saved.text if saved else "")

    def _greeting_page(self, session: Session, text: str, error: str = "") -> Response:
        """The form, with `text` in its field. `error` is what is wrong with it, for the Status box and under the field."""
        messages = [("error", f"Update failed. {error}")] if error else []
        return self._render("greeting.html", session, title="Greeting Configuration", text=text, longest=LONGEST,
                            error=error, messages=messages, form_token=session.new_form())

    async def save_greeting(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=True)  # post=True: only from a page of this server
        if refused is not None:
            return refused
        # max_fields counts every field: the greeting, the two hidden ones and the button. One more field: 5.
        form = await request.form(max_files=0, max_fields=4, max_part_size=4096)
        # _guard does not read the form. The token is the page's to check, for every form: without it, another site could
        # make the administrator's browser send one.
        if not session.check_csrf(str(form.get("csrf") or "")):
            return self._refuse(403, "Form refused (expired page): reload the page and try again.")
        if not session.use_form(str(form.get("form") or "")):  # a second click on Save, or an old page
            session.flash.append(("warning", "This form was already sent: nothing was done again."))
            return self._redirect("/greeting")
        text = " ".join(str(form.get("greeting") or "").split())
        error = problem(text)
        if error:
            return self._greeting_page(session, text, error)  # with what was typed: it can be corrected
        saved = await asyncio.to_thread(self.state.store.greeting)
        if saved and saved.text == text:
            session.flash.append(("info", "No changes were specified"))
        else:
            await asyncio.to_thread(self.state.store.set_greeting, text, session.userid)
            log.info("%s changed the greeting", session.userid)
            session.flash.append(("info", "Update successful"))
        return self._redirect("/greeting")  # a redirect: "reload" in the browser does not send the form again

    @staticmethod
    def _last_login(session: Session) -> str:
        """When and from where this administrator logged in before, in the time zone set in Cisco Apps."""
        if session.previous_login is None:
            return ""
        at, address = session.previous_login
        zone = ZoneInfo(session.timezone) if session.timezone else None  # None: the server's
        local = datetime.fromisoformat(at).astimezone(zone)
        return f"{local:%A, %B} {local.day}, {local:%Y} {local.hour % 12 or 12}:{local:%M %p %Z}, from {address}"
