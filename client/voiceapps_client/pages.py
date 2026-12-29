"""The kit of the pages: everything that the pages of the applications have in common, built as CUCM's own pages
(docs/developers/pages.md). An application gives data (menus, buttons, groups of fields, rows); the kit's templates, its
style sheet and its script draw them.

    class Views(PageKit, CommonPages):
        help = Help("Hello Administration Online Help", (Section(...), ...))

        def __init__(self, apps, base):
            self.set_up_common(apps, base, name="Hello")
            self.set_up_pages(jinja2.PackageLoader("voicehello.web"))

        def routes(self):
            return [*self.common_routes(), *self.page_routes(), Route("/ui/greeting", self.greeting), ...]

        def menus(self, session):
            return [Menu("System", [Entry("Greeting", "/greeting")])]      # the kit adds Help

        async def greeting(self, request):
            session, refused = await self._guard(request, post=False)
            if refused is not None:
                return refused
            return self.page("voiceapps/form.html", session, title="Greeting Configuration", topic="greeting",
                             buttons=[SAVE], save="/greeting/save", groups=[Group("Greeting Information", [Row(...)])])

The kit's templates, all under "voiceapps/":

    page.html       the frame; the pages of an application that has templates of its own extend it
    form.html       a record, settings, a question, a first choice: any page made of groups
    findlist.html   Find and List
    about.html      the page after the login
    refused.html    an address that is wrong or refused
    help.html       the window of the online help
    fields.html     the macros of the groups, for a template of the application

The mixin works beside CommonPages (its class comes first), or in Voice Apps itself, which has the sessions. It asks for:
base, site, app_name, _headers, _https(), _guard(), _redirect(), _refuse(), common_context(). Without CommonPages, the class
also gives _zone(), and puts kit_scripts and kit_calls in its Content-Security-Policy itself.

An application that has pages for users who are not administrators (users = true in its product file) says it on each of
them: _guard(..., users=True). Every other page refuses them. menus(session) and the marks of the help's topics
(onlinehelp.Topic) then show them what is theirs only.

Every `to` (of a button, a menu, a value) is a page of the application, under `base`; or a whole https:// address.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Awaitable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from importlib import resources
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jinja2
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from voiceapps_client import forms, texts
from voiceapps_client.forms import Cell, Fact, Group
from voiceapps_client.lists import CONDITIONS, MOST_CONDITIONS, MOST_SELECTED, ROWS_PER_PAGE, Listing
from voiceapps_client.onlinehelp import Help, Topic
from voiceapps_client.web import csp_path, public_origin

log = logging.getLogger(__name__)

SHEET, SCRIPT = "/voiceapps.css", "/voiceapps.js"
HELP_PATH = "/help"
FORM_FIELDS = MOST_SELECTED + 50  # of a form: every row of a list ticked, the hidden ones and the button included
FORM_PART = 64 * 1024  # of one field
FORM_SIZE = 256 * 1024  # of the whole
WAIT_SECONDS = 20  # a page waits this long for a work (Apache's proxy gives up at 30)

DENIED = "Access to the requested resource has been denied."
VIOLATION = ("The attempted action was a violation of security protocols and will not be allowed. This may be caused by having "
             "multiple concurrent windows open or using browser buttons (back, refresh, etc). Please retry the operation.")
HEADINGS = {  # of the page of a refusal; CUCM has the first one and the last one
    400: "The request is not complete.",
    403: DENIED,
    404: "The requested page does not exist.",
    405: "The requested page does not exist.",
    413: "The request is too large.",
    500: "An error has occurred",
    503: "This page is not available now.",
}

# The images of CUCM that the kit uses: Voice Apps keeps them all (bin/voice-apps-update, CUCM_IMAGES).
IMAGE_NAMES = re.compile(r"/?cucm/([A-Za-z0-9_]+\.(?:gif|jpg|ico))")
STATUS_ORDER = ("error", "warning", "info")  # of the lines of the Status box: CUCM's


# ----- what a page is described with ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Button:
    """A button, drawn twice: with its icon in the toolbar, without it at the bottom. It does one of these:

    action  sends the page's form (or `form`), with action=<this>
    post    sends a form of its own to this path: `hidden`, and the two tokens
    to      opens this page: a link
    `do` is for the kit's script: "select-all", "clear-all" (with `to`: what does the same without a script)."""

    word: str
    icon: str = ""  # the class ci-<icon> of the style sheet
    action: str = ""
    post: str = ""
    to: str = ""
    do: str = ""
    hidden: Mapping[str, str] = field(default_factory=dict)
    form: str = "pageform"
    toolbar: bool = True
    bottom: bool = True
    file: bool = False  # the answer is a file: the page stays, no "Loading, please wait."; read_form(keep_token=True) then
    window: str = ""  # opens in this window
    default: bool = False  # what Enter does in a field, when this is not the first button of its form

    @property
    def own_form(self) -> str:
        """The id of the form of `post`: the same for two buttons that send the same thing."""
        return "form-" + forms.digest(self.post, dict(self.hidden))[:12]


SAVE = Button("Save", "save", action="save")
SET_TO_DEFAULT = Button("Set to Default", "default", action="defaults")
DELETE_SELECTED = Button("Delete Selected", "rowdelete", action="delete", form="listform")


def add_new(to: str) -> Button:
    return Button("Add New", "new", to=to)


def delete(to: str) -> Button:
    """`to`: the page of the question (GET); its button posts to the same address."""
    return Button("Delete", "delete", to=to)


def cancel(to: str) -> Button:
    return Button("Cancel", "cancel", to=to)


def list_buttons(listing: Listing, *, add: str = "", select: bool = False) -> list[Button]:
    """The first buttons of a list, in CUCM's order. `select`: its rows have check boxes that can be ticked."""
    out = [add_new(add)] if add else []
    if select and listing.last:
        out += [Button("Select All", "select", to=listing.select_url(True), do="select-all"),
                Button("Clear All", "clear", to=listing.select_url(False), do="clear-all"),
                DELETE_SELECTED]
    return out


@dataclass(frozen=True)
class Entry:
    """An entry of a menu: a noun, and the page it opens."""

    word: str
    to: str
    window: str = ""


@dataclass(frozen=True)
class Menu:
    word: str
    entries: Sequence[Entry]


# ----- the kit -------------------------------------------------------------------------------------------------------


class PageKit:
    help: Help = Help("Online Help")
    app_name: str
    base: str
    site: str

    def set_up_pages(self, templates: jinja2.BaseLoader | None = None, *, sheet: tuple[str, bytes] | None = None,
                     static: str = "/static", calls: Iterable[str] = ()) -> None:
        """After set_up_common(). `templates`: the application's own. `sheet`: its own style sheet, only for what no other
        application has: (its address under `base`, its text). `static`: where the kit's files are, under `base`; CUCM's
        images are in <static>/cucm/. `calls`: the pages that load themselves again (page(live=...)): their paths; one
        that ends with "/" is for all that it holds."""
        own = [templates] if templates is not None else []
        self._env = jinja2.Environment(
            loader=jinja2.ChoiceLoader([*own, jinja2.PackageLoader("voiceapps_client", "templates")]),
            autoescape=True, undefined=jinja2.StrictUndefined)
        self._env.filters.update(when=self.when, long_when=self.long_when)
        self._env.globals.update(plural=texts.plural, suggested=forms.suggested, CONDITIONS=CONDITIONS,
                                 MOST_CONDITIONS=MOST_CONDITIONS, ROWS_PER_PAGE=ROWS_PER_PAGE)
        files = resources.files("voiceapps_client").joinpath("static")
        self._static = static
        self._files = {f"{static}{SHEET}": (files.joinpath("voiceapps.css").read_bytes(), "text/css"),
                       f"{static}{SCRIPT}": (files.joinpath("voiceapps.js").read_bytes(), "text/javascript")}
        if sheet is not None:
            self._files[sheet[0]] = (sheet[1], "text/css")
        # In their addresses: browsers keep these files an hour, a new version must not wait for that.
        urls = {path: f"{self.base}{path}?v={hashlib.sha256(text).hexdigest()[:12]}"
                for path, (text, _type) in self._files.items()}
        self._sheets = [url for path, url in urls.items() if self._files[path][1] == "text/css"]
        self._script = urls[f"{static}{SCRIPT}"]
        self._works: set[asyncio.Task] = set()  # those that outlived their page: bounded()
        # The addresses that the Content-Security-Policy allows, each exactly.
        here = public_origin(self.base) + csp_path(urlsplit(self.base).path)
        self.kit_scripts = [f"{here}{static}{SCRIPT}"]
        self._live = tuple(calls)
        self.kit_calls = [here + csp_path(path) + ("/" if path.endswith("/") else "") for path in self._live]
        if hasattr(self, "_csp_scripts"):  # CommonPages
            self._csp_scripts = " ".join([self._csp_scripts, *self.kit_scripts])
            self._csp_calls = " ".join([self._csp_calls, *self.kit_calls])

    def page_routes(self, root: str = "/ui") -> list[Route]:
        return [
            Route(f"{root}/go", self.go),
            Route(f"{root}{HELP_PATH}", self.help_home),
            Route(f"{root}{HELP_PATH}/", self.help_contents),
            Route(f"{root}{HELP_PATH}/{{topic}}", self.help_topic),
            *(Route(f"{root}{path}", self._file(path)) for path in self._files),
        ]

    # ----- what an application gives -------------------------------------------------------------------------------

    def menus(self, session: Any) -> Sequence[Menu]:
        """The menus, without Help. For a user (session.administrator is False): only the pages that are for users."""
        return ()

    def targets(self) -> Mapping[str, str]:
        """The pages that Related Links may open: {the name sent by the form: its path}. Never an address of the request."""
        return {}

    def notices(self, session: Any) -> Iterable[tuple[str, str]]:
        """What every page says while it lasts ("CUCM does not answer"), as page(messages=...): after the page's own line."""
        return ()

    def help_context(self, topic: str) -> dict[str, Any]:
        """What the topics need besides base, site and session."""
        return {}

    def _zone(self) -> ZoneInfo | None:
        """The time zone of the pages (None: the server's): Voice Apps', as it said at the last request."""
        name = getattr(self, "_timezone", "")
        try:
            return ZoneInfo(name) if name else None
        except (ZoneInfoNotFoundError, ValueError):  # Voice Apps knows a zone that this Python does not
            return None

    def when(self, iso: object) -> str:
        """A stored time (ISO, UTC) as a page writes it: "2026-11-19 17:30 CET"."""
        return texts.when(iso, self._zone())

    def long_when(self, iso: object) -> str:
        """... and as the page after the login does: "Tuesday, November 24, 2026 2:10 AM CET"."""
        return texts.long_when(iso, self._zone())

    # ----- a page --------------------------------------------------------------------------------------------------

    def page(self, template: str, session: Any, status: int = 200, *, title: str = "", topic: str = "",
             buttons: Iterable[Button] = (), related: Iterable[tuple[str, str]] = (),
             messages: Iterable[tuple[str, str | Cell]] = (), groups: Sequence[Group] = (), new: bool = False,
             focus: str | None = None, notes: Iterable[str] = (), live: tuple[int, str] | None = None,
             holder: Any = None, notices: Iterable[tuple[str, str]] | None = None, **more: Any) -> Response:
        """A page. `messages`: lines of the Status box, (kind, text or Cell), beside those kept in the session (flash):
        "error", "warning", "info", drawn in this order. `related`: Related Links, (a name of targets(), its word), the
        first one selected. `notes`: the lines under the bottom buttons. `new`: a record that is not saved yet: the cursor
        is on its first field. `live`: (seconds, path): the content is loaded again from there while the page is open; what
        the session has to say stays there until the first page that is not live. `holder`: who has the messages and the
        tokens of the forms, when nobody is logged in (Voice Apps' setup). `notices`: instead of notices()."""
        if live is not None and not any(live[1].split("?")[0] == path or path.endswith("/") and live[1].startswith(path)
                                        for path in self._live):
            raise ValueError(f"{live[1]} is not in set_up_pages(calls=...): the browser would refuse to read it")
        holder = holder or session
        kept: list[tuple[str, str]] = []
        if holder is not None:
            kept = list(holder.flash)
            if live is None:
                holder.flash = []
        token: list[str] = []

        def form_token() -> str:
            """The single-use token of the page's forms: one for all, made when the first form asks for it. A live page has
            the same one each time: a session keeps few, and those of the other open pages must last."""
            if not token:
                same = {} if live is None else holder.lists.setdefault(f"live {live[1].split('?')[0]}", {})
                if same.get("form") not in holder.forms:
                    same["form"] = holder.new_form()
                token.append(same["form"])
            return token[0]

        if notices is None:
            notices = self.notices(session) if session is not None else ()
        fields = forms.fields_of(groups)
        if focus is None:
            focus = forms.first_to_correct(groups) or (fields[0].name if new and fields else "")
        buttons = list(buttons)
        starred = any(getattr(row, "star", False) for group in groups for row in group.rows)
        inside = [row.button for group in groups for row in group.rows if row.button is not None]
        lines = _lines([*kept, *messages])
        context = {
            **self.common_context(session),
            **self._kit_context(session, topic),
            "title": title,
            "messages": lines,
            "notices": [line for line in _lines(notices) if line not in lines],
            "holder": holder,
            "form_token": form_token,
            "buttons": buttons,
            "posting": list({b.own_form: b for b in [*buttons, *inside] if b.post}.values()),
            # Enter presses the first button of the form in the page: the header's Go, when the form holds Navigation.
            "enter": [b for b in buttons if b.default and b.action and (
                b.form == more.get("navigation_form") or next(c for c in buttons if c.action and c.form == b.form) is not b)],
            "related": list(related),
            "groups": groups,
            "focus": focus,
            "required": starred,
            "notes": list(notes),
            "live": None if live is None else (live[0], self.base + live[1]),
            **more,
        }
        return HTMLResponse(self._env.get_template(template).render(context), status_code=status, headers=self._headers)

    def _kit_context(self, session: Any, topic: str = "") -> dict[str, Any]:
        """What the frame needs."""
        menus, online = [], self._help_of(session)
        if session is not None:
            helping = [Entry("Contents", f"{HELP_PATH}/", "HelpSystem"),
                       Entry("This Page", f"{HELP_PATH}/{topic if topic in online.topics else ''}", "HelpSystem"),
                       ] if online.sections else []
            menus = [*self.menus(session), Menu("Help", [*helping, Entry("About", "/about")])]
        return {"sheets": self._sheets, "script": self._script, "static": self.base + self._static, "menus": menus,
                "topic": topic, "has_help": bool(online.sections), "home": f"{self.base}/about"}

    def _help_of(self, session: Any) -> Help:
        """The online help that this person sees."""
        return self.help if session is None or session.administrator else self.help.for_users()

    def question(self, session: Any, *, title: str, question: str, button: Button, path: str, back: str, topic: str = "",
                 legend: str = "", facts: Sequence[Fact] = (), groups: Sequence[Group] = (),
                 hidden: Mapping[str, Any] | None = None, messages: Iterable[tuple[str, str]] = (),
                 related: Iterable[tuple[str, str]] = (), status: int = 200) -> Response:
        """The question before what cannot be undone, or cuts a service: `button` posts to `path`, Cancel opens `back`.
        `messages`: what else is lost or cut, each after the question."""
        yes = replace(button, to="", post="", form="pageform", action=button.action or "yes")
        return self.page("voiceapps/form.html", session, status, title=title, topic=topic, related=related,
                         buttons=[yes, cancel(back)],
                         messages=[("warning", question), *messages], save=path, hidden=hidden or {},
                         groups=[Group(legend, facts), *groups] if facts else groups)

    def missing(self, session: Any, *, title: str, key: object, related: Iterable[tuple[str, str]] = (),
                topic: str = "", text: str = "") -> Response:
        """The page of a record that does not exist, or no longer (404): its configuration page, empty, with the error."""
        return self.page("voiceapps/form.html", session, 404, title=title, topic=topic, related=related,
                         messages=[("error", text or texts.gone(key))])

    # ----- forms ---------------------------------------------------------------------------------------------------

    async def read_form(self, request: Request, session: Any, *, back: str, max_fields: int = FORM_FIELDS, max_files: int = 0,
                        max_part_size: int = FORM_PART, max_size: int = FORM_SIZE, keep_token: bool = False) -> tuple[Any, Any]:
        """The form of a post, after _guard(post=True): (the form, None), or (None, the response to send). A form that was
        already sent goes back to `back`, and nothing is done again. `max_size`: of the whole; a max_body_size of the route
        that is smaller answers first, with a line of text. `keep_token`: the token is checked and still serves: the caller
        uses it right before writing (session.use_form), or never when the answer is a file, as the page then stays."""
        length = request.headers.get("content-length", "")
        if not re.fullmatch(r"[0-9]{1,12}", length) or int(length) > max_size:
            return None, self.refusal(request, 413, f"At most {max_size // 1024} KB.")
        form = await request.form(max_files=max_files, max_fields=max_fields, max_part_size=max_part_size)
        if not session.check_csrf(str(form.get("csrf") or "")):
            log.warning("refused a form of an earlier session for %s (%s)", session.userid, request.url.path)
            return None, self.refusal(request, 403, VIOLATION, navigation=getattr(session, "apps", None))
        token = str(form.get("form") or "")
        if not (token in session.forms if keep_token else session.use_form(token)):
            log.info("%s sent an already used form (%s)", session.userid, request.url.path)
            session.flash.append(("warning", texts.FORM_USED))
            return None, self._redirect(back)
        return form, None

    async def bounded(self, session: Any, work: Awaitable[Any], busy: str = "", seconds: float = WAIT_SECONDS) -> Any:
        """Waits for a work, `seconds` at most (never more than WAIT_SECONDS). One that takes longer goes on, never cut
        half-way: `busy` is said now ("": the caller says it), and its own messages show on a later page. Returns its result;
        None when it still runs."""
        task = asyncio.ensure_future(work)
        self._works.add(task)
        task.add_done_callback(self._works.discard)
        try:
            return await asyncio.wait_for(asyncio.shield(task), min(seconds, WAIT_SECONDS))
        except TimeoutError:
            if task.done():  # it ended at the last moment; or this is its own TimeoutError, which result() raises
                return task.result()
            task.add_done_callback(_said_late)
            if busy:
                session.flash.append(("warning", busy))
            return None

    # ----- refusals ------------------------------------------------------------------------------------------------

    @staticmethod
    def wants_page(request: Request) -> bool:
        """Is the answer for a person's eyes, or for a script, an image, a program?"""
        wanted = request.headers.get("sec-fetch-dest")
        if wanted is not None:
            return wanted == "document"
        return "text/html" in request.headers.get("accept", "")

    def refusal(self, request: Request, status: int, text: str = "", *, heading: str = "", home: str = "",
                navigation: Any = None) -> Response:
        """A refused or wrong address: a page with a heading, a sentence and a link; one line of text for a program.
        `home`: the whole address of the link, instead of the application's home page. `navigation`: the Navigation menu of
        the person refused, instead of the whole one."""
        heading = heading or HEADINGS.get(status, HEADINGS[500])
        if request.method == "HEAD" or not self.wants_page(request) or not self._https(request):
            return self._refuse(status, text or heading)
        context = {**self.common_context(None), **self._kit_context(None), "title": heading, "text": text, "messages": [],
                   "notices": [], "holder": None, "buttons": [], "enter": [], "posting": [], "related": [], "live": None}
        if home:
            context["home"] = home
        if navigation is not None:
            context["navigation"] = navigation
        return HTMLResponse(self._env.get_template("voiceapps/refused.html").render(context), status_code=status,
                            headers=self._headers)

    def _say_no(self, request: Request, status: int, text: str, *, home: str = "", navigation: Any = None) -> Response:
        """_guard's refusals (CommonPages)."""
        return self.refusal(request, status, text, home=home, navigation=navigation)

    async def http_error(self, request: Request, exc: HTTPException) -> Response:
        """What Starlette answers by itself: a path that no route has, a method that its route does not take, a form with
        too many fields. The application's exception handler."""
        text = "" if exc.status_code in (404, 405) and self.wants_page(request) else exc.detail
        response = self.refusal(request, exc.status_code, text)
        for name, value in (exc.headers or {}).items():
            response.headers[name] = value
        return response

    async def server_error(self, request: Request, exc: Exception) -> Response:
        """An error of the program: Starlette logs it. The handler of Exception."""
        return self.refusal(request, 500)

    # ----- Related Links, files ------------------------------------------------------------------------------------

    async def go(self, request: Request) -> Response:
        """The Go of Related Links: only the pages of targets(); anything else goes to the home page."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        return self._redirect(self.targets().get(request.query_params.get("to", ""), "/about"))

    def _file(self, path: str) -> Any:
        async def send(request: Request) -> Response:
            text, media_type = self._files[path]
            return Response(text, media_type=media_type,
                            headers={"Cache-Control": "max-age=3600", "X-Content-Type-Options": "nosniff"})
        return send

    # ----- the online help -----------------------------------------------------------------------------------------

    async def help_home(self, request: Request) -> Response:
        return RedirectResponse(f"{self.base}{HELP_PATH}/", status_code=303, headers=self._headers)

    async def help_contents(self, request: Request) -> Response:
        """Help > Contents."""
        session, refused = await self._guard(request, post=False, users=True)
        return refused if refused is not None else self._help(session, None)

    async def help_topic(self, request: Request) -> Response:
        """One topic; Help > This Page opens the page's own. A topic that is not for users does not exist for them."""
        session, refused = await self._guard(request, post=False, users=True)
        if refused is not None:
            return refused
        topic = self._help_of(session).topics.get(request.path_params["topic"])
        return self._help(session, topic, 200 if topic else 404)

    def _help(self, session: Any, topic: Topic | None, status: int = 200) -> Response:
        html = self._env.get_template("voiceapps/help.html").render(
            base=self.base, site=self.site, sheets=self._sheets, static=self.base + self._static, app_name=self.app_name,
            apps_help=f"{self.site}/voice-apps/help", help_url=self.base + HELP_PATH, help=self._help_of(session),
            session=session,
            topic=topic.id if topic else "", content=f"help/{topic.id}.html" if topic else "", missing=status == 404,
            title=topic.title if topic else "Contents" if status == 200 else "Topic Not Found",
            **(self.help_context(topic.id) if topic else {}))
        return HTMLResponse(html, status_code=status, headers=self._headers)


def _said_late(task: asyncio.Task) -> None:
    """The failure of a work that nobody waits for any more."""
    if not task.cancelled() and task.exception() is not None:
        log.error("a work that outlived its page failed", exc_info=task.exception())


def _lines(messages: Iterable[tuple[str, Any]]) -> list[tuple[str, Any]]:
    """The lines of the Status box, each once, in CUCM's order. "ok": CUCM's "Add successful" is an information, not a
    success."""
    lines = dict.fromkeys(("info" if kind == "ok" else kind, text) for kind, text in messages)
    return sorted(lines, key=lambda line: STATUS_ORDER.index(line[0]))


def images() -> set[str]:
    """The images of CUCM that the kit uses, in its sheet and in its templates."""
    kit = resources.files("voiceapps_client")
    texts_of = [kit.joinpath("static/voiceapps.css"), *(one for one in kit.joinpath("templates/voiceapps").iterdir()
                                                         if one.name.endswith(".html"))]
    return {name for one in texts_of for name in IMAGE_NAMES.findall(one.read_text("utf-8"))}
