"""The pages. Apache maps the public address, https://<host>/hello/..., to /ui/... here.

    GET  /ui/about           the page after the login
    GET  /ui/greeting        System > Greeting: the form
    POST /ui/greeting/save   its button Save

Two classes of Cisco Apps' library do what is the same in every application. CommonPages: the login, Logout, the inactivity
box, the security headers. PageKit: how a page looks and works, as CUCM's. This file gives the data: no HTML.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import logging
import platform
import socket
from typing import Any

import jinja2
from ciscoapps_client import Session, forms, texts
from ciscoapps_client.forms import Field, Group, Row
from ciscoapps_client.onlinehelp import Help, Section, Topic
from ciscoapps_client.pages import SAVE, Entry, Menu, PageKit
from ciscoapps_client.web import CommonPages
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from ciscohello.server import APP, State

NAME = "Cisco Hello"  # the title of the header: the name of the product file
NOTICE = "Cisco Hello keeps a greeting and shows it: it is the example application of Cisco Apps."  # the product file's too
HTTPS_HEADER = "x-cisco-hello-https"  # set by deploy/apache/cisco-hello-ssl.conf, and only there
log = logging.getLogger(__name__)

# The field of the page, and its rules: the page, the check of what was typed and the online help are all made from it.
GREETING = Field("greeting", "Greeting", required=True, longest=100, help="The sentence that the About page shows.")


def version() -> str:
    """The version that is installed: the one of pyproject.toml."""
    try:
        return importlib.metadata.version(APP)
    except importlib.metadata.PackageNotFoundError:
        return "not installed (a folder of the code)"


class Views(PageKit, CommonPages):
    help = Help(f"{NAME} Online Help", (  # each topic is a template: templates/help/<id>.html
        Section("System Menu", (Topic("greeting", "Greeting Configuration"),)),
        Section("Troubleshooting", (Topic("troubleshooting", "Troubleshooting"),)),
    ))

    def __init__(self, state: State) -> None:
        self.state = state
        self.set_up_common(state.apps, state.config.admin_base_url, name=NAME)
        self.set_up_pages(jinja2.PackageLoader("ciscohello.web"))

    def routes(self) -> list[Route]:
        return [
            *self.common_routes(),
            *self.page_routes(),
            Route("/ui/about", self.about),
            Route("/ui/greeting", self.greeting),
            Route("/ui/greeting/save", self.save_greeting, methods=["POST"], max_body_size=16 * 1024),
        ]

    def menus(self, session: Session) -> list[Menu]:
        """The menus. PageKit adds Help at the end."""
        return [Menu("System", [Entry("Greeting", "/greeting")])]

    def help_context(self, topic: str) -> dict[str, Any]:
        """What the templates of the online help use."""
        return {"greeting": GREETING}

    def _https(self, request: Request) -> bool:
        """CommonPages asks: did the request come over HTTPS? Apache's header says so, and only Apache reaches the socket."""
        return request.headers.get(HTTPS_HEADER) == "1"

    # ----- the pages ------------------------------------------------------------------------------

    async def about(self, request: Request) -> Response:
        # Every page begins with these three lines: who asks? `refused` is the answer to give when nobody may see the page.
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        saved = await asyncio.to_thread(self.state.store.greeting)  # in a thread: the other pages do not wait for the disk
        return self.page("ciscoapps/about.html", session, about=[NOTICE], facts=[
            f"System version: {version()}",
            f"Installation: Python {platform.python_version()}, server {socket.gethostname()}",
            f"CUCM publisher: {self.state.settings.publisher or 'not set up yet'}",
            f"Greeting: {saved.text if saved else 'not set yet'}",
        ])

    async def greeting(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        saved = await asyncio.to_thread(self.state.store.greeting)
        return self._greeting_page(session, Row(GREETING, saved.text if saved else ""))

    def _greeting_page(self, session: Session, row: Row, **more: Any) -> Response:
        return self.page("ciscoapps/form.html", session, title="Greeting Configuration", topic="greeting", buttons=[SAVE],
                         groups=[Group("Greeting Information", [row])], save="/greeting/save", **more)

    async def save_greeting(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=True)  # post=True: only from a page of this server
        if refused is not None:
            return refused
        # _guard does not read the form. read_form does, and checks its two hidden fields: the session's token, without which
        # another site could make the administrator's browser send a form, and a token that is used once: a second click on
        # Save, or an old page, changes nothing.
        form, refused = await self.read_form(request, session, back="/greeting")
        if refused is not None:
            return refused
        typed = forms.read([GREETING], form)
        if typed.absent:  # not a form of our page
            return self.refusal(request, 400, "The form is not complete.")
        if typed.errors:  # the same page with what was typed, and what is wrong: it can be corrected
            return self._greeting_page(session, Row(GREETING, typed.texts["greeting"], typed.errors.get("greeting", "")),
                                       messages=[("error", forms.refused(typed.errors, [GREETING]))])
        saved = await asyncio.to_thread(self.state.store.greeting)
        if saved and saved.text == typed.values["greeting"]:
            session.flash.append(("info", texts.NO_CHANGE))
        else:
            await asyncio.to_thread(self.state.store.set_greeting, typed.values["greeting"], session.userid)
            log.info("%s changed the greeting", session.userid)
            session.flash.append(("info", texts.UPDATED))
        return self._redirect("/greeting")  # a redirect: "reload" in the browser does not send the form again
