"""The kit of the pages (voiceapps_client.pages, forms, lists, onlinehelp), in a small application. Its pages are read
as a person sees them (voiceapps_client.reading), and each page that any test gets must be whole: see whole()."""

import asyncio
import hashlib
import re
import time
import tomllib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import jinja2
import pytest
from starlette.applications import Starlette
from starlette.datastructures import FormData, QueryParams
from starlette.exceptions import HTTPException
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient
from voiceapps_client import COOKIE, USER, Session, forms, lists, pages, texts
from voiceapps_client.forms import Cell, Fact, Field, Grid, Group, Row
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.onlinehelp import Help, Section, Topic
from voiceapps_client.pages import SAVE, SET_TO_DEFAULT, Button, Entry, Menu, PageKit
from voiceapps_client.reading import read, tree
from voiceapps_client.testing import FakeVoiceApps
from voiceapps_client.web import CommonPages

from tests.fakes import SITE
from tests.test_update import cau

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "client" / "voiceapps_client"
SHEET = (CLIENT / "static/voiceapps.css").read_text(encoding="utf-8")
# Of the applications that have not moved to the kit yet: their style sheet is their own.
BEFORE_THE_KIT = {"header.html", "idle.html"}
BASE = f"{SITE}/trial"
ELSEWHERE = "https://apps.example.test/"  # the only link to another server
PROGRAM = {"Accept": "*/*"}

NAME = Field("name", "Name", required=True, longest=20)
PORT = Field("sip.port", "SIP Port", "int", low=1, high=65535, default=5060, unit="(TCP)", help="For <b>calls</b>.")
TONE = Field("tone", "Tone", "choice", (("", "-- Not Selected --"), ("f", "Friendly"), ("s", "Serious")))
RENEW = Field("renew", "Renew Automatically", "bool", default=True)
SERVICE = Field("service", "Service", "switch", default=False)
PASSWORD = Field("password", "Password", "password", required=True, longest=20)
TOKEN = Field("token", "Token", "password", confirm=False)
KEY = Field("key", "Private Key", "secret", required=True)
KINDS = (  # a field; a value that it shows; what somebody types then; the value that is read
    (NAME, 'A "B" & <i>C</i>', "  Main trunk ", "Main trunk"),
    (PORT, 5060, "5061", 5061),
    (Field("wait", "Wait", "optint", low=-5), None, "-5", -5),
    (Field("hosts", "Host Names", "lines"), ["a.example.test", "b.example.test"], "c\r\n\r\n C \r\nd e", ["c", "d e"]),
    (Field("codes", "Codes", "words"), ["1", "2"], "3, 4;5\n3", ["3", "4", "5"]),
    (TONE, "", "s", "s"),
    (Field("rate", "Rate", "choice", (("Slow", (("1", "One"),)), ("Fast", (("8", "Eight"), ("9", "Nine"))))),
     "9", "1", "1"),
    (RENEW, True, "0", False),
    (SERVICE, False, "1", True),
    (Field("days", "Days", "checks", (("1", "Monday"), ("2", "Tuesday"), ("3", "Friday"))),
     ("2",), ["3", "1"], ("1", "3")),
    (Field("pem", "Certificate", "pem"), "-----BEGIN\n\nMIIB", "one  \r\ntwo\r\n", "one\ntwo"),
)
FIELDS = [kind[0] for kind in KINDS]

COLUMNS = (Column("name", "Name"), Column("status", "Status"), Column("calls", "Calls"),
           Column("notes", "Notes", sort=False))
TRUNKS = [SimpleNamespace(id=i, name=f"Trunk {i:03}", status="Unknown" if i % 3 == 0 else "Registered",
                          calls=i * 7 % 200, numbers=[f"10{i:03}", f"20{i:03}"]) for i in range(1, 138)]
TEMPLATES = {
    "own.html": '{% extends "voiceapps/page.html" %}{% block content %}<p>{{ words }}</p>{% endblock %}',
    "help/trunks.html": '<h2>SIP Trunks</h2>{% import "voiceapps/fields.html" as kit with context %}'
                        "{{ kit.descriptions(fields) }}",
    "help/troubleshooting.html": "<h2>Troubleshooting</h2>",
    "help/draft.html": "<h2>Not in the contents</h2>",
}


class Views(PageKit, CommonPages):
    help = Help("Trial Administration Online Help", (
        Section("System Menu", (Topic("trunks", "SIP Trunks"),)),
        Section("Troubleshooting", (Topic("troubleshooting", "Troubleshooting"),)),
    ))

    def __init__(self, apps):
        self.set_up_common(apps, BASE, name="Trial")
        self.set_up_pages(jinja2.DictLoader(TEMPLATES), sheet=("/static/trial.css", b".trial { color: red; }"),
                          calls=("/work", "/jobs/"))
        self.draw = None  # what /ui/page answers: a function of the session
        self.form = None  # the last one that /ui/save took
        self.limits = {}  # its read_form's
        self.said = []  # the notices
        self.rows = TRUNKS

    def routes(self):
        return [*self.common_routes(), *self.page_routes(),
                Route("/ui/page", self.shown), Route("/ui/trunks", self.trunks), Route("/ui/broken", self.broken),
                Route("/ui/save", self.save, methods=["POST"], max_body_size=32 * 1024)]

    def _https(self, request):
        return request.headers.get("x-voice-trial-https") == "1"

    def menus(self, session):
        return [Menu("System", [Entry("SIP Trunks", "/trunks")])]

    def targets(self):
        return {"list": "/trunks", "about": "/about"}

    def notices(self, session):
        return self.said

    def help_context(self, topic):
        return {"fields": FIELDS} if topic == "trunks" else {}

    async def shown(self, request):
        session, refused = await self._guard(request, post=False)
        return refused or self.draw(session)

    async def save(self, request):
        session, refused = await self._guard(request, post=True)
        if refused is None:
            self.form, refused = await self.read_form(request, session, back="/page", **self.limits)
        return refused or PlainTextResponse("saved")

    async def trunks(self, request):
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        listing = lists.listing(request.query_params, session.lists, "trunks", path="/trunks", columns=COLUMNS,
                                search=("name", "status", "number"), words={"number": "Directory Number"})
        texts_of = {"name": lambda t: t.name, "status": lambda t: t.status, "number": lambda t: t.numbers}
        rows = listing.show(self.rows, texts_of, {"calls": lambda t: t.calls})
        return self.page("voiceapps/findlist.html", session, title="Find and List SIP Trunks", listing=listing,
                         name="SIP Trunks", object="SIP Trunk", empty="There is no SIP trunk yet.", selected="/save",
                         rows=[ListRow([Cell(t.name, to=f"/trunks/{t.id}"), t.status, t.calls, None],
                                       key=lists.key_of(t.id, t.name) if t.name != "Trunk 002" else "") for t in rows],
                         buttons=pages.list_buttons(listing, add="/trunks/new", select=True), messages=listing.result)

    async def broken(self, request):
        raise RuntimeError("a mistake of the program")


def policy(answer):
    """{the directive: its sources}"""
    parts = [part.split() for part in answer.headers["content-security-policy"].split(";")]
    return {name: sources for name, *sources in parts}


def whole(answer):
    """Every tag is closed in its order (read() looks); no id is there twice; what names a field, a form or a text of
    the page finds it; each address is complete; and nothing that the Content-Security-Policy refuses."""
    nodes = read(answer).root.all()
    ids = [n.attrs["id"] for n in nodes if "id" in n.attrs]
    assert len(ids) == len(set(ids)), sorted(i for i in ids if ids.count(i) > 1)
    for name, known in (("for", ids), ("aria-describedby", ids), ("aria-labelledby", ids),
                        ("form", [n.attrs.get("id") for n in nodes if n.tag == "form"])):
        assert {n.attrs[name] for n in nodes if name in n.attrs} <= set(known), name
    links = {n.attrs[name] for n in nodes for name in ("href", "action", "src") if name in n.attrs}
    assert {link for link in links if not link.startswith((f"{SITE}/", "#", ELSEWHERE))} == set()
    assert not [n for n in nodes if n.tag == "style" or any(a == "style" or a.startswith("on") for a in n.attrs)]
    scripts = [n for n in nodes if n.tag == "script"]
    calls = {n.attrs[name].split("?")[0] for n in nodes for name in ("data-session", "data-keepalive", "data-live")
             if name in n.attrs}
    allowed = policy(answer)
    assert not [n for n in scripts if n.inside]
    assert {n.attrs["src"].split("?")[0] for n in scripts} <= set(allowed["script-src"])
    for call in calls:
        assert any(call == one or one.endswith("/") and call.startswith(one) for one in allowed["connect-src"]), call


class Browser(TestClient):
    """A browser behind Apache, which shows /ui at BASE."""

    def __init__(self, views, **options):
        app = Starlette(routes=views.routes(),
                        exception_handlers={HTTPException: views.http_error, Exception: views.server_error})
        app.router.redirect_slashes = False
        super().__init__(app, base_url=SITE, follow_redirects=False, **options, headers={
            "X-Voice-Trial-Https": "1", "Origin": SITE, "Accept": "text/html"})

    def path(self, url):
        """The address that Apache asks for this public one."""
        parts = urlsplit(url)
        return parts.path.replace("/trial", "/ui", 1) + (f"?{parts.query}" if parts.query else "")

    def request(self, *args, **kwargs):
        answer = super().request(*args, **kwargs)
        if answer.headers.get("content-type", "").startswith("text/html"):
            whole(answer)
        return answer

    def open(self, address):
        return read(self.get(self.path(address)))

    def log_in(self, **more):
        self.cookies.set(COOKIE, self.fake.log_in("bjones", "Bob Jones", **more))


@pytest.fixture
def trial():
    fake = FakeVoiceApps("voice-trial", timezone="Europe/Paris")
    browser = Browser(Views(fake.client()))
    browser.fake, browser.views = fake, browser.app.router.routes[0].endpoint.__self__
    browser.log_in()
    return browser


def shown(trial, template="voiceapps/form.html", **page):
    """The page made of this."""
    trial.views.draw = lambda session: trial.views.page(template, session, **page)
    return trial.open("/trial/page")


def fields_page(trial, *rows, parameters=False, buttons=(SAVE,), **page):
    groups = [Group("Information", rows, parameters=parameters)]
    return shown(trial, **{"groups": groups, "buttons": buttons, "save": "/save", **page})


def sent(**fields):
    """A posted form: {name: text, or several}; "_" for "-"."""
    return FormData([(name.replace("_", "-"), one) for name, text in fields.items()
                     for one in (text if isinstance(text, list) else [text])])


# ----- forms ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("parameters", [False, True])
def test_each_kind_of_field_is_shown_and_read_back(trial, parameters):
    rows = [Row(f, forms.as_text(f, value)) for f, value, _typed, _read in KINDS]
    page = fields_page(trial, *rows, parameters=parameters)
    page.press(trial, "Save")  # as it is
    assert forms.read(FIELDS, trial.views.form).values == {f.key: value for f, value, _typed, _read in KINDS}
    page = fields_page(trial, *rows, parameters=parameters)
    page.press(trial, "Save", **{f.name: typed for f, _value, typed, _read in KINDS})
    typed = forms.read(FIELDS, trial.views.form)
    assert typed.values == {f.key: value for f, _value, _typed, value in KINDS}
    assert not typed.errors and not typed.absent


def test_a_field_is_drawn_as_cucms(trial):
    page = fields_page(trial, *(Row(f, forms.as_text(f, value)) for f, value, _typed, _read in KINDS))
    assert page.values["Name"] == 'A "B" & <i>C</i>' and page.values["Tone"] == "-- Not Selected --"
    assert page.values["Service"] == "Disabled" and page.values["Host Names"] == "a.example.test\nb.example.test"
    assert [g.attrs["label"] for g in page.root.all("optgroup")] == ["Slow", "Fast"]
    name = page.root.first("input", id="name")
    assert (name.attrs["size"], name.attrs["maxlength"], name.attrs["aria-required"]) == ("50", "20", "true")
    box = page.root.first("input", id="renew")
    assert box.attrs["type"] == "checkbox" and box.parent.attrs["colspan"] == "2"
    assert page.root.first("input", id="sip-port").parent.text == "(TCP)"


REQUIRED = [replace(f, required=True) for f in FIELDS if f.kind not in ("bool", "switch")]


@pytest.mark.parametrize("field", [*REQUIRED, PASSWORD, KEY], ids=lambda f: f.kind + "-" + f.key)
def test_an_empty_required_field_is_refused_in_cucms_words(field):
    typed = forms.read([field], sent(**{field.name: ""}))
    assert typed.errors == {field.key: f"{field.label} - is Required. Please specify a value and try again."}
    assert typed.values == {}


NUMBER, RANGE = "SIP Port - must be a number.", "SIP Port must be a value from 1 to 65535 (inclusive). Please correct"
OFFERED = "Value entered for Tone is not valid. Choose one of the values offered."


@pytest.mark.parametrize("field, text, sentence", [
    (NAME, "x" * 21, "Name cannot contain more than 20 characters. Please correct the value for Name to continue."),
    (PORT, "", NUMBER), (PORT, "5060x", NUMBER), (PORT, "²", NUMBER), (PORT, "1" * 10, NUMBER),
    (PORT, "0", RANGE), (PORT, "65536", RANGE), (PORT, "-1", RANGE),
    (replace(PORT, high=None), "0", "Value entered for SIP Port is not valid. 1 at least."),
    (replace(PORT, high=None, error="60 seconds at least."), "0", "Value entered for SIP Port is not valid. 60 seconds"),
    (Field("n", "Count", "int"), "-1", "Count must be a value from 0 to 999999999 (inclusive)."),
    (Field("hosts", "Hosts", "lines", longest=5), "short\nlonger", "Hosts cannot contain more than 5 characters."),
    (Field("codes", "Codes", "words"), " ".join(map(str, range(101))),
     "Value entered for Codes is not valid. 100 values at most."),
    (TONE, "x", OFFERED), (TONE, "Friendly", OFFERED), (replace(TONE, required=True), "x", OFFERED),
    (replace(TONE, error="Friendly or serious."), "x", "Value entered for Tone is not valid. Friendly or serious."),
    (RENEW, "yes", "Value entered for Renew Automatically is not valid."),
    (TOKEN, "x" * 256, "Token cannot contain more than 255 characters."),
])
def test_a_value_out_of_its_limits_is_refused(field, text, sentence):
    typed = forms.read([field], sent(**{field.name: text}))
    assert typed.errors[field.key].startswith(sentence) and typed.values == {}


def test_the_limits_of_a_number_are_allowed():
    for number in (1, 65535):
        assert forms.read([PORT], sent(sip_port=str(number))).values == {"sip.port": number}


def test_a_secret_that_is_too_long_is_refused_with_its_own_limit():
    typed = forms.read([KEY], sent(key="x" * (forms.SHOWN_MAX + 1)))
    assert typed.errors["key"].startswith(f"Private Key cannot contain more than {forms.SHOWN_MAX} characters.")


def test_a_typed_text_has_nothing_that_cannot_be_seen():
    typed = forms.read([NAME], sent(name="\u200bMain\ttrunk\u202e\u2028\x07 "))
    assert typed.values == {"name": "Main trunk"}


def test_a_long_list_is_read_at_once():
    """Each value was compared with all the others: 16,000 of them stopped the service for 7 seconds."""
    hosts = Field("hosts", "Hosts", "lines")
    start = time.perf_counter()
    typed = forms.read([hosts], sent(hosts="\n".join(map(str, range(16_000)))))
    assert "100 values at most" in typed.errors["hosts"] and time.perf_counter() - start < 2


def test_a_value_that_is_no_longer_offered_stays_in_sight(trial):
    """Else the browser shows the first choice, and Save stores it."""
    for parameters in (False, True):
        page = fields_page(trial, Row(TONE, "gone"), Row(SERVICE, ""), parameters=parameters)
        assert page.values == {"Tone": "gone", "Service": "-- Not Selected --"}
        page.press(trial, "Save")
        assert set(forms.read([TONE, SERVICE], trial.views.form).errors) == {"tone", "service"}


def test_a_field_cannot_have_the_name_of_a_hidden_one():
    with pytest.raises(ValueError, match="digest"):
        Field("digest", "Digest")


def test_the_choices_that_are_ticked_are_those_offered(trial):
    days = next(f for f in FIELDS if f.kind == "checks")
    assert forms.read([days], sent(days=["", "3", "9", "1", "3"])).values == {"days": ("1", "3")}
    fields_page(trial, Row(days)).press(trial, "Save")  # none is ticked: this is an answer too
    assert forms.read([days], trial.views.form).values == {"days": ()}


def test_a_field_that_the_page_did_not_have_is_neither_empty_nor_wrong():
    typed = forms.read([NAME, PORT], sent(name="Main"))
    assert (typed.values, typed.errors, typed.absent) == ({"name": "Main"}, {}, {"sip.port"})


def test_the_applications_own_rule_is_asked_for_each_value_that_is_there():
    asked = []

    def check(field, value):
        asked.append(field.key)
        return {"name": "One word.", "sip.port": "SIP Port - must be unique."}.get(field.key)

    typed = forms.read([NAME, PORT, TONE, TOKEN], sent(name="a b", sip_port="1", tone="", token=""), check=check)
    assert asked == ["name", "sip.port"]
    assert typed.errors == {"name": "Value entered for Name is not valid. One word.",
                            "sip.port": "SIP Port - must be unique."}


def test_a_password_is_typed_twice():
    differs = {"password": "Password and Confirm Password fields do not match."}
    for form in (sent(password="one", password_confirm="two"), sent(password="one"),
                 sent(password="", password_confirm="two")):
        assert forms.read([PASSWORD], form).errors == differs
        assert forms.read([PASSWORD], form, kept=["password"]).errors == differs
    assert forms.read([PASSWORD], sent(password=" a b ", password_confirm=" a b ")).values == {"password": " a b "}
    assert forms.read([TOKEN], sent(token="pasted")).values == {"token": "pasted"}


def test_a_password_that_is_set_is_kept_when_nothing_is_typed(trial):
    page = fields_page(trial, Row(PASSWORD, set_info="set on 2026-11-19 17:30 CET by bjones"),
                       Row(KEY, set_info="set by bjones"), Row(TOKEN))
    text = page.groups["Information"].text
    assert "Set on 2026-11-19 17:30 CET by bjones. Leave both fields empty to keep it." in text
    assert "Set by bjones. Leave the field empty to keep it." in text and "Confirm Token" not in text
    assert not page.root.all(class_="ci-required")
    page.press(trial, "Save")
    typed = forms.read([PASSWORD, KEY], trial.views.form, kept=["password", "key"])
    assert typed.values == {"password": "", "key": ""} and not typed.errors
    assert set(forms.read([PASSWORD, KEY], trial.views.form).errors) == {"password", "key"}


@pytest.mark.parametrize("parameters", [False, True])
def test_a_secret_never_goes_back_to_a_page(trial, parameters):
    form = sent(password="Pa55word", password_confirm="another", key="Pa55word", token="Pa55word" * 40)
    typed = forms.read([PASSWORD, KEY, TOKEN], form)
    assert set(typed.errors) == {"password", "token"} and set(typed.texts.values()) == {""}
    assert {forms.as_text(f, "Pa55word") for f in (PASSWORD, KEY, TOKEN)} == {""}
    page = fields_page(trial, *(Row(f, "Pa55word") for f in (PASSWORD, KEY, TOKEN)), parameters=parameters)
    assert "Pa55word" not in page.html
    assert [n.attrs["type"] for n in page.root.all("input", autocomplete="new-password")] == ["password"] * 3


def test_the_suggested_values_are_shown_and_put_on_the_page(trial):
    zone = Field("zone", "Time Zone", default="", suggested="the server's")
    wanted = [NAME, PORT, RENEW, SERVICE, zone]
    rows = [Row(f) for f in wanted]
    page = fields_page(trial, *rows, parameters=True, topic="trunks", buttons=[SAVE, SET_TO_DEFAULT])
    rows = [[cell.text for cell in tr.inside if cell != "\n" and getattr(cell, "tag", "") in ("td", "th")]
            for tr in page.groups["Information"].all("tr")]
    assert rows[0] == ["Parameter Name", "Parameter Value", "Suggested Value"]
    assert [row[2] for row in rows[1:]] == ["", "5060", "True", "Disabled", "the server's"]
    assert page.link("SIP Port") == f"{BASE}/help/trunks#sip-port"
    values = {"name": "Main", "sip.port": 1, "renew": False, "service": True, "zone": "UTC"}
    assert forms.with_defaults(wanted, values) == {
        "name": "Main", "sip.port": 5060, "renew": True, "service": False, "zone": ""}


def test_save_writes_only_what_the_database_does_not_hold():
    defaults = {"sip.port": 5060, "nodes": ("a",), "zone": ""}
    values = {"sip.port": 5060, "nodes": ("a",), "zone": "UTC", "name": "Main"}
    assert forms.to_write(values, {}, defaults) == {"zone": "UTC", "name": "Main"}
    assert forms.to_write(values, {"zone": "UTC", "name": "Main"}, defaults) == {}
    # A default that is saved leaves the database; a value that nobody could use is replaced by the one of the page.
    assert forms.to_write(values, {"sip.port": 5060, "nodes": ["a"], "zone": 7, "name": "Main"}, defaults) == {
        "sip.port": None, "nodes": None, "zone": "UTC"}
    assert forms.to_write({"nodes": ("b", "c")}, {"nodes": ["b", "c"]}, defaults) == {}
    # 0 is not false, nor 5061.0 a port: the program may refuse them, so that Save must replace them.
    assert forms.to_write({"on": False, "sip.port": 5061}, {"on": 0, "sip.port": 5061.0}, {"on": True}) == {
        "on": False, "sip.port": 5061}
    assert forms.to_write({"on": False}, {"on": 0}, {"on": False}) == {"on": None}


def test_saved_settings_that_cannot_be_used_are_shown(trial):
    nodes = Field("nodes", "Nodes", "lines")
    used = {"sip.port": 5060, "service": False, "nodes": ("a",), "renew": True}
    wanted = [PORT, SERVICE, nodes, RENEW]
    assert forms.unusable(wanted, {"nodes": ["a"], "other": 1}, used) == []
    group, = forms.unusable(wanted, {"sip.port": 99999, "service": True, "nodes": "a, b", "renew": {"a": 1}}, used)
    assert group.legend == texts.UNUSABLE_LEGEND and group.text == [texts.UNUSABLE]
    assert group.grid.rows[:3] == [("SIP Port", "5060", "99999"), ("Service", "Disabled", "Enabled"), ("Nodes", "a", "a, b")]
    group, = forms.unusable(wanted, {"sip.port": 5060.0, "service": False, "renew": 1}, used)
    assert group.grid.rows == [("SIP Port", "5060", "5060.0"), (RENEW.label, "True", "1")]


def test_several_mistakes_are_each_shown_beside_their_field(trial):
    wanted = [TONE, NAME, PORT, RENEW, PASSWORD]
    typed = forms.read(wanted, sent(tone="f", name="<b>" * 9, sip_port="many", renew=["0", "1"], password="x"))
    assert list(typed.errors) == ["name", "sip.port", "password"] and typed.values == {"tone": "f", "renew": True}
    said = forms.refused(typed.errors, wanted)
    assert said == "Update failed. Please correct the values of these fields: Name, SIP Port, Password."
    rows = [Row(f, typed.texts[f.key], typed.errors.get(f.key, "")) for f in wanted]
    page = fields_page(trial, *rows, messages=[("error", said)])
    assert page.status == [("error", said)]
    assert page.problems == {f.name: typed.errors[f.key] for f in (NAME, PORT, PASSWORD)}
    assert page.focus == "name" and page.values["Name"] == "<b>" * 9 and page.values["SIP Port"] == "many"
    assert page.values["Tone"] == "Friendly" and "checked" in page.root.first("input", id="renew").attrs
    wrong = {n.attrs["name"] for n in page.root.all(aria_invalid="true")}
    assert wrong == {"name", "sip-port", "password", "password-confirm"}


def test_one_mistake_is_said_in_the_status_box():
    typed = forms.read([NAME], sent(name=""))
    said = "Name - is Required. Please specify a value and try again."
    assert forms.refused(typed.errors, [NAME]) == f"Update failed. {said}"
    assert forms.refused(typed.errors, [NAME], new=True) == f"Add failed. {said}"


def test_a_form_may_send_a_file(trial):
    trial.views.limits = {"max_files": 1}
    page = shown(trial, save="/save", upload=True, digest=forms.digest("Main", 5060), hidden={"step": "2"})
    _method, address, fields = page.form()
    assert page.root.first("form", id="pageform").attrs["enctype"] == "multipart/form-data"
    assert trial.post(trial.path(address), data=dict(fields), files={"file": ("a.txt", b"text")}).text == "saved"
    form = trial.views.form
    assert (form["file"].filename, form["step"], form["digest"]) == ("a.txt", "2", forms.digest("Main", 5060))


# ----- lists ----------------------------------------------------------------------------------------------------------


def names(page):
    return [row[0] for row in page.rows]


def flipper(page):
    """The pages' form: ({the image: its address}, the fields that Go sends)."""
    form = page.root.first("form", class_="content-pageflipper")
    return ({a.text: a.attrs["href"] for a in form.all("a")},
            [(n.attrs["name"], n.attrs["value"]) for n in form.all("input")])


def change_search_rows(trial, page, title):
    """The button + or -."""
    button = page.root.first("button", title=title)
    _method, address, fields = page.form("findform")
    return read(trial.get(trial.path(address), params=[*fields, (button.attrs["name"], button.attrs["value"])]))


@pytest.mark.parametrize("op, text, found", [
    ("begins", "PARIS", ["Paris", "paris 2"]), ("contains", "ari", ["Paris", "paris 2"]), ("ends", "N", ["Lyon"]),
    ("exact", "paris", ["Paris"]), ("empty", "", ["", None]), ("empty", "Lyon", ["", None]),
    ("notempty", "", ["Paris", "paris 2", "Lyon"]), ("contains", "", ["Paris", "paris 2", "Lyon", "", None]),
    ("another", "ly", ["Lyon"]),
])
def test_each_condition_of_a_search(op, text, found):
    params = QueryParams([("field", "name"), ("op", op), ("q", text)])
    listing = lists.listing(params, {}, "towns", path="/towns", columns=COLUMNS, search=("name",))
    rows = listing.show(["Paris", "paris 2", "Lyon", "", None], {"name": lambda town: town})
    assert sorted(rows, key=str) == sorted(found, key=str)
    assert listing.result == [("info", f"{len(found)} records found")] and listing.total == 5


def test_a_search_looks_in_each_text_of_a_cell(trial):
    page = trial.open("/trial/trunks").press(trial, "Find", field="number", op="exact", q="20007")
    assert names(page) == ["Trunk 007"] and page.status == [("info", "1 records found")]


def test_a_search_with_several_rows_finds_what_matches_all_of_them(trial):
    page = trial.open("/trial/trunks")
    assert page.status == [("info", "Status: Ready")] and len(page.root.all("input", name="q")) == 1
    page = change_search_rows(trial, page, "Add Search Parameter")
    page = page.press(trial, "Find", field=["name", "status"], op=["begins", "exact"], q=["Trunk 01", "unknown"])
    assert names(page) == ["Trunk 012", "Trunk 015", "Trunk 018"] and page.status == [("info", "3 records found")]
    page = change_search_rows(trial, page, "Remove Search Parameter")
    assert len(names(page)) == 10 and len(page.root.all("input", name="q")) == 1
    for _ in range(12):
        page = change_search_rows(trial, page, "Add Search Parameter")
    assert len(page.root.all("input", name="q", type="text")) == lists.MOST_CONDITIONS and len(names(page)) == 10
    page = trial.open("/trial/trunks?" + "q=T&" * 30)
    assert len(page.root.all("input", name="q", type="text")) == lists.MOST_CONDITIONS


def test_a_click_on_a_heading_sorts_and_a_second_one_turns_the_order(trial):
    page = trial.open("/trial/trunks?p=2")
    assert names(page)[0] == "Trunk 051" and page.headings == ["Name", "Status", "Calls", "Notes"]
    page = trial.open(page.link("Calls"))
    calls = sorted(t.calls for t in TRUNKS)
    assert [int(row[2]) for row in page.rows] == calls[:50]  # numbers, not texts; the first page again
    heading = page.root.first("a", id="sortId")
    assert (heading.text, heading.parent.attrs["aria-sort"]) == ("Calls", "ascending")
    page = trial.open(page.link("Calls"))
    assert [int(row[2]) for row in page.rows] == calls[:-51:-1] and page.root.first("th", aria_sort="descending")
    assert trial.open(page.link("Name")).root.first("th", aria_sort="ascending").text == "Name"
    assert not [a for a in page.root.all("a") if a.text == "Notes"]
    assert names(trial.open("/trial/trunks?sort=notes&dir=x"))[0] == "Trunk 001"


def test_a_sort_keeps_the_order_of_equal_rows_and_the_empty_ones_come_last():
    listing = lists.listing(QueryParams("sort=status"), {}, "x", path="/x", columns=COLUMNS)
    rows = [("a", "Two"), ("b", ""), ("c", "one"), ("d", "Two")]
    assert "".join(name for name, _ in listing.show(rows, {"status": lambda row: row[1]})) == "cadb"


def test_the_pages_of_a_list(trial):
    page = trial.open("/trial/trunks")
    assert len(page.rows) == 50 and "(1 - 50 of 137)" in page.html
    links, _fields = flipper(page)
    page = trial.open(links["Next Page"])
    links, fields = flipper(page)
    assert "(51 - 100 of 137)" in page.html and ("p", "2") in fields
    for word in ("First Page", "Previous Page"):
        assert "(1 - 50 of 137)" in trial.open(links[word]).html
    page = trial.open(links["Last Page"])
    assert "(101 - 137 of 137)" in page.html and flipper(page)[0]["Next Page"] == flipper(page)[0]["Last Page"]
    for typed, first in (("3", 101), ("99", 101), ("0", 1), ("", 1), ("²", 1), ("-2", 1)):
        assert f"({first} - " in trial.get("/ui/trunks", params={**dict(fields), "p": typed}).text


def test_the_other_pages_keep_the_search_the_sort_and_the_rows_per_page(trial):
    page = trial.open("/trial/trunks").press(trial, "Find", field="status", op="exact", q="registered", rows="25")
    page = trial.open(page.link("Calls"))
    first = names(page)
    links, fields = flipper(page)
    assert len(first) == 25 and "(1 - 25 of 92)" in page.html
    second = trial.open(links["Next Page"])
    assert second.status == [("info", "92 records found")] and not set(first) & set(names(second))
    by_number = read(trial.get("/ui/trunks", params=[*fields[:-1], ("p", "2")]))
    assert names(by_number) == names(second)


def test_only_cucms_numbers_of_rows_per_page_are_taken(trial):
    page = trial.open("/trial/trunks")
    offered = [o.text for o in page.root.first("select", id="rowsPerPageControl").all("option")]
    assert offered == ["25", "50", "100", "150", "200", "250"]
    assert len(page.press(trial, "Find", rows="100").rows) == 100
    for rows in ("99999", "0", "x"):
        assert len(trial.open(f"/trial/trunks?rows={rows}").rows) == 50


def test_a_list_opens_again_as_the_session_last_saw_it(trial):
    page = trial.open("/trial/trunks").press(trial, "Find", field="status", op="exact", q="unknown", rows="25")
    page = trial.open(page.link("Name"))  # descending
    seen = names(page)
    assert seen[0] == "Trunk 135"
    trial.open("/trial/about")
    again = trial.open("/trial/trunks")
    assert names(again) == seen and again.status == [("info", "45 records found")]
    assert again.root.first("input", name="q").attrs["value"] == "unknown"
    trial.log_in()  # another session
    assert names(trial.open("/trial/trunks"))[0] == "Trunk 001"


def test_clear_filter_shows_the_whole_list_in_the_same_order(trial):
    page = trial.open("/trial/trunks").press(trial, "Find", q="Trunk 00", rows="25")
    page = trial.open(page.link("Name")).press(trial, "Clear Filter")
    for whole_list in (page, trial.open("/trial/trunks")):
        assert whole_list.status == [("info", "Status: Ready")] and "(1 - 25 of 137)" in whole_list.html
        assert names(whole_list)[0] == "Trunk 137"
        assert whole_list.root.first("input", name="q").attrs["value"] == ""


def ticked(page):
    return [n.attrs["value"] for n in page.root.all("input", name="selected") if "checked" in n.attrs]


def test_the_rows_of_a_page_are_selected_without_a_script(trial):
    page = trial.open("/trial/trunks").press(trial, "Find", q="Trunk 00")
    assert page.toolbar == page.bottom == ["Add New", "Select All", "Clear All", "Delete Selected"]
    assert ticked(page) == []
    page = page.press(trial, "Select All")
    # Trunk 002 has no key: it cannot be deleted.
    assert ticked(page) == [lists.key_of(i, f"Trunk 00{i}") for i in range(1, 10) if i != 2] and len(page.rows) == 9
    assert ticked(page.press(trial, "Clear All")) == []
    page.press(trial, "Delete Selected")
    assert "".join(lists.split_key(key)[0] for key in lists.selected(trial.views.form)) == "13456789"
    assert trial.views.form["action"] == "delete"
    assert ticked(trial.open("/trial/trunks")) == []  # the ticks are not kept


def test_select_all_stays_on_its_page_of_the_list(trial):
    page = trial.open("/trial/trunks?p=3").press(trial, "Select All")
    assert names(page)[0] == "Trunk 101" and len(ticked(page)) == 37


def test_every_row_of_the_longest_page_can_be_deleted_at_once(trial):
    trial.views.rows = [SimpleNamespace(**{**vars(TRUNKS[0]), "id": i, "name": f"T{i}"}) for i in range(300)]
    page = trial.open("/trial/trunks?rows=250").press(trial, "Select All").press(trial, "Delete Selected")
    assert page.status_code == 200 and len(lists.selected(trial.views.form)) == 250


def test_the_key_of_a_row_names_one_record_only():
    key = lists.key_of(12, "Main", 5060)
    assert lists.split_key(key) == ("12", forms.digest("Main", 5060)) and key == lists.key_of("12", "Main", 5060)
    assert key != lists.key_of(12, "Another", 5060)  # a new record with the id of a deleted one
    assert lists.split_key(lists.key_of("a.b", 1))[0] == "a.b" and lists.split_key("12") == ("12", "")
    assert lists.selected(sent(selected=[key, "7", key])) == [key, "7"]


def test_a_list_without_a_row_says_why(trial):
    page = trial.open("/trial/trunks").press(trial, "Find", q="nothing")
    assert page.status == [("info", "0 records found")] and page.empty.startswith("No record matches the search.")
    assert page.toolbar == page.bottom == ["Add New"]
    trial.views.rows = []
    page = trial.open("/trial/trunks").press(trial, "Clear Filter")
    assert page.empty == "There is no SIP trunk yet." and page.toolbar == ["Add New"]


def test_a_short_list_has_no_search(trial):
    def page_of(rows):
        listing = lists.listing(QueryParams(), {}, "x", path="/page", columns=[Column("name", "Name", sort=False)])
        return shown(trial, "voiceapps/findlist.html", listing=listing, name="Phones", object="Phone", empty="",
                     rows=[ListRow([one]) for one in listing.show(rows, {})], groups=[Group("After", [Fact("A", "b")])])

    page = page_of(["One", "Two"])
    assert page.rows == [["One"], ["Two"]] and page.headings == ["Name"] and page.toolbar == page.bottom == []
    assert not page.root.first("select", id="rowsPerPageControl")
    assert not page.root.first("div", class_="cuesTableFilterArea")
    assert page.values == {"A": "b"} and not page.root.all("input", type="checkbox")
    assert page_of(map(str, range(30))).root.first("select", id="rowsPerPageControl")


# ----- pages ----------------------------------------------------------------------------------------------------------


def test_the_lines_of_the_status_box(trial):
    page = shown(trial)
    assert page.status == [("info", "Status: Ready")]
    session = asyncio.run(trial.views.apps.session(trial.cookies[COOKIE]))
    session.flash += [("ok", "Add successful"), ("warning", "A restart is needed."), ("ok", "Add successful")]
    trial.views.said = [("error", "CUCM does not answer.")]
    page = shown(trial, messages=[("error", "<b>Wrong</b>"), ("warning", "A restart is needed.")])
    # What the last action left and the page's own, each once, in CUCM's order; then what lasts.
    assert page.status == [("error", "<b>Wrong</b>"), ("warning", "A restart is needed."), ("info", "Add successful"),
                           ("error", "CUCM does not answer.")]
    assert shown(trial).status == [("info", "Status: Ready"), ("error", "CUCM does not answer.")]  # said once
    assert shown(trial, notices=[]).status == [("info", "Status: Ready")]


def test_a_notice_that_the_page_says_already_is_not_said_twice(trial):
    trial.views.said = [("error", "CUCM does not answer.")]
    assert shown(trial, messages=[("error", "CUCM does not answer.")]).status == [("error", "CUCM does not answer.")]


def test_a_line_of_the_status_box_and_a_sentence_may_be_links(trial):
    page = shown(trial, messages=[("info", Cell("A run is in progress.", to="/jobs/3"))],
                 groups=[Group("Files", [Fact("Root", "root.pem", to="/root.pem", file=True,
                                              more=("one", Cell("two", to="/two")))],
                               text=[Cell("Apps", to=ELSEWHERE)])])
    assert page.status == [("info", "A run is in progress.")] and page.link("A run is in progress.") == f"{BASE}/jobs/3"
    assert page.values == {"Root": "root.pem one two"} and page.link("two") == f"{BASE}/two"
    assert "data-file" in page.root.first("a", href=f"{BASE}/root.pem").attrs
    assert "data-file" not in page.root.first("a", href=f"{BASE}/two").attrs
    assert page.link("Apps") == ELSEWHERE  # a whole address stays as it is


def test_the_buttons_are_drawn_twice(trial):
    buttons = [SAVE, pages.delete("/trunks/12/delete"), Button("Copy", "copy", to="/trunks/new?copy=12"),
               Button("Export", "back", to="/export", file=True), Button("Top", "next", to="/a", bottom=False),
               Button("Below", to="/b", toolbar=False), pages.add_new("/trunks/new")]
    page = shown(trial, buttons=buttons, save="/save")
    assert page.toolbar == ["Save", "Delete", "Copy", "Export", "Top", "Add New"]
    assert page.bottom == ["Save", "Delete", "Copy", "Export", "Below", "Add New"]
    top, below = page.root.first("div", class_="toolbar"), page.root.first("fieldset", class_="content-buttonbar")
    assert len(top.all(class_="toolbarIcon")) == 6 and top.first(class_="ci-save")
    assert not below.all(class_="toolbarIcon")
    assert [n.text for n in page.root.all("a", data_file=True)] == ["Export", "Export"]
    assert page.link("Delete") == f"{BASE}/trunks/12/delete"
    page = shown(trial)
    assert not page.root.first("div", class_="toolbar") and not page.root.first("fieldset", class_="content-buttonbar")


def test_a_button_with_its_own_form_sends_its_fields_and_the_tokens(trial):
    reset = Button("Reset the Trunk", "reset", post="/save", hidden={"id": 12, "key": ["a", "b"]})
    page = fields_page(trial, Row(NAME, "Main"), buttons=[SAVE, reset])
    assert page.press(trial, "Reset the Trunk").status_code == 200
    form = trial.views.form
    assert (form["id"], form.getlist("key")) == ("12", ["a", "b"]) and "name" not in form and "action" not in form
    # One token for the page: after this button, Save would be a second click.
    assert page.press(trial, "Save").status_code == 303


@pytest.mark.parametrize("row", [Row(NAME, "Main", button=Button("Test", post="/save", hidden={"id": "12"})),
                                 Fact("State", "Stopped", button=Button("Test", post="/save", hidden={"id": "12"}))])
@pytest.mark.parametrize("parameters", [False, True])
def test_the_button_of_a_field_or_of_a_value_may_have_its_own_form(trial, row, parameters):
    page = fields_page(trial, row, parameters=parameters)
    assert page.press(trial, "Test").status_code == 200 and trial.views.form["id"] == "12"


def test_the_button_of_a_field_sends_the_form_of_the_page(trial):
    page = fields_page(trial, Row(NAME, "Main", button=Button("Test", action="test")))
    page.press(trial, "Test", name="Another")
    assert (trial.views.form["action"], trial.views.form["name"]) == ("test", "Another")


def test_enter_in_a_field_does_what_the_page_wants(trial):
    def first(*buttons):
        """What a browser does with Enter: the first button of the form, in the document."""
        page = fields_page(trial, Row(NAME), buttons=buttons)
        return next(n for n in page.root.all("button", type="submit", form="pageform")).attrs["value"], page

    test = Button("Test", "test", action="test")
    assert first(test, SAVE)[0] == "test"
    value, page = first(test, replace(SAVE, default=True))
    assert value == "save" and page.toolbar == page.bottom == ["Test", "Save"]
    assert page.root.first("button", aria_hidden="true").attrs["tabindex"] == "-1"
    value, page = first(replace(SAVE, default=True), test)
    assert value == "save" and not page.root.all("button", aria_hidden="true")  # it is the first one already


def test_related_links_open_a_page_by_its_name_only(trial):
    page = shown(trial, related=[("list", "Back To Find/List"), ("about", "Home")])
    assert page.related == [("list", "Back To Find/List"), ("about", "Home")]
    form = page.root.first("form", class_="content-jumpmenu")
    assert (form.attrs["action"], form.first("select").attrs["name"]) == (f"{BASE}/go", "to")
    for name, path in (("list", "/trunks"), ("about", "/about"), ("another", "/about"), ("", "/about"),
                       ("https://elsewhere.example.test/", "/about"), ("/trunks", "/about")):
        answer = trial.get("/ui/go", params={"to": name})
        assert (answer.status_code, answer.headers["location"]) == (303, BASE + path)
    assert trial.get("/ui/go").headers["location"] == f"{BASE}/about" and shown(trial).related == []


def test_the_cursor_is_where_something_is_to_be_typed(trial):
    rows = [Fact("State", "New"), Row(TONE), Row(NAME)]
    assert fields_page(trial, *rows).focus == ""
    assert fields_page(trial, *rows, new=True).focus == "tone"
    assert fields_page(trial, *rows, focus="name").focus == "name"
    assert fields_page(trial, Row(TONE), Row(NAME, error="Wrong."), new=True).focus == "name"
    assert fields_page(trial, *rows, new=True, focus="").focus == ""
    for field in (PASSWORD, KEY, RENEW, next(f for f in FIELDS if f.kind == "checks")):
        assert fields_page(trial, Row(field), new=True).focus == field.name


def test_the_note_of_the_star_is_there_with_a_star_only(trial):
    note = "- indicates required item."
    page = fields_page(trial, Row(NAME), notes=["The service restarts."])
    end = page.root.first("fieldset", class_="content-buttonbar").text
    assert end.index("Save") < end.index(note) < end.index("The service restarts.")
    page = fields_page(trial, Row(TONE), Row(PASSWORD, set_info="set by bjones"))
    assert note not in page.html and not page.root.all(class_="ci-required")


def test_a_question_before_what_cannot_be_undone(trial):
    trial.views.draw = lambda session: trial.views.question(
        session, title="Delete SIP Trunk", question=texts.delete_one("SIP Trunk"), path="/save", back="/trunks/12",
        button=pages.delete("/trunks/12/delete"), legend="SIP Trunk Information", facts=[Fact("Name", "Main")],
        hidden={"digest": "abc"}, messages=[("warning", "3 numbers are lost.")])
    page = trial.open("/trial/page")
    assert page.status == [
        ("warning", "You are about to permanently delete this SIP Trunk. This action cannot be undone. Continue?"),
        ("warning", "3 numbers are lost.")]
    assert page.toolbar == page.bottom == ["Delete", "Cancel"] and page.values == {"Name": "Main"}
    assert page.link("Cancel") == f"{BASE}/trunks/12"
    page.press(trial, "Delete")
    assert (trial.views.form["action"], trial.views.form["digest"]) == ("yes", "abc")
    trial.views.draw = lambda session: trial.views.question(
        session, title="Restart", question="Continue?", button=Button("Restart", "restart", action="restart"),
        path="/save", back="/about")
    trial.open("/trial/page").press(trial, "Restart")
    assert trial.views.form["action"] == "restart"


def test_the_page_of_a_record_that_does_not_exist(trial):
    trial.views.draw = lambda session: trial.views.missing(session, title="SIP Trunk Configuration", key='<"12">',
                                                           related=[("list", "Back To Find/List")])
    page = trial.open("/trial/page")
    assert page.status_code == 404 and page.title == "SIP Trunk Configuration" and page.related[0][0] == "list"
    assert page.status == [
        ("error", 'The item with key "<"12">" was not found in the database. Please select another item to view.')]
    assert page.toolbar == page.bottom == [] and page.groups == {}


def test_a_page_that_follows_a_work_declares_its_address(trial):
    for address in ("/work", "/work?step=2", "/jobs/12"):
        page = shown(trial, live=(5, address))
        part = page.root.first("div", id="contentautoscroll")
        assert (part.attrs["data-live"], part.attrs["data-every"]) == (BASE + address, "5")
        refresh = page.root.all("meta", http_equiv="refresh")
        assert f"5;url={BASE}{address}" in [n.attrs["content"] for n in refresh]
        assert {n.parent.tag for n in refresh} == {"noscript"}
    for address in ("/work/2", "/workshop", "/jobs", "/page"):
        with pytest.raises(ValueError, match=re.escape(address)):
            shown(trial, live=(5, address))
    page = shown(trial)
    assert "data-live" not in page.html


def test_a_page_that_follows_a_work_keeps_the_messages_and_the_tokens_of_the_other_pages(trial):
    """It is read again every few seconds: what the session says must not go with the first reading, and each reading must
    not take one of the few tokens of a session."""
    other = fields_page(trial, Row(NAME, "Main"))
    session = asyncio.run(trial.views.apps.session(trial.cookies[COOKIE]))
    session.flash.append(("info", "The work was started."))
    stop = Button("Stop", "cancel", post="/save")
    pages_ = [shown(trial, live=(1, f"/work?step={i}"), buttons=[stop]) for i in range(60)]
    assert all(page.status == [("info", "The work was started.")] for page in pages_)
    assert len({page.form(stop.own_form)[2][1] for page in pages_}) == 1
    assert pages_[0].press(trial, "Stop").status_code == 200
    assert shown(trial, live=(1, "/work"), buttons=[stop]).press(trial, "Stop").status_code == 200  # with a new one
    assert other.press(trial, "Save").status_code == 200
    assert shown(trial).status == [("info", "The work was started.")] and shown(trial).status[0][1] == "Status: Ready"


def test_facts_tables_texts_and_logs(trial):
    page = shown(trial, groups=[
        Group("Facts", [Fact("State", "Registered", icon="info"), Fact("Trunk", "Main", to="/trunks/12"),
                        Fact("Calls", 0), Fact("Fingerprint", "AA:BB", fixed=True), Fact("Nothing", None)],
              text=["One.", "<Two>."], id="facts"),
        Group("Numbers", grid=Grid(["Number", "State"], [["100", Cell("Busy", icon="warning", more="since 10:00")]])),
        Group("Users", grid=Grid(["Name", "Phone"], [], "There is no user.")),
        Group("Log", log="line 1\n<line 2>"), Group("Empty Log", log="")])
    assert page.values == {"State": "Registered", "Trunk": "Main", "Calls": "0", "Fingerprint": "AA:BB", "Nothing": "",
                           "100": "Busy since 10:00"}
    assert page.link("Main") == f"{BASE}/trunks/12" and page.root.first("fieldset", id="facts")
    assert [p.text for p in page.groups["Facts"].all("p")] == ["One.", "<Two>."]
    assert page.groups["Users"].first("td", colspan="2").text == "There is no user."
    assert page.groups["Log"].first("pre").text_as_is == "line 1\n<line 2>" and page.groups["Empty Log"].first("pre")


def test_the_frame(trial):
    page = shown(trial, title="SIP Trunk Configuration", topic="trunks")
    assert (page.title, page.tab) == ("SIP Trunk Configuration", "SIP Trunk Configuration")
    assert page.menus == {
        "System": [("SIP Trunks", f"{BASE}/trunks")],
        "Help": [("Contents", f"{BASE}/help/"), ("This Page", f"{BASE}/help/trunks"), ("About", f"{BASE}/about")]}
    header = page.root.first("header")
    assert header.first(class_="cuesHeaderTitleLogo").text == "Trial"
    user = header.first(class_="cuesHeaderText")
    assert user.text.startswith("bjones") and header.first(class_="cuesHeaderTextBold").text == "bjones"
    assert [n.text for n in user.all() if n.tag in ("a", "button")] == ["About", "Logout"]
    # A menu's title goes nowhere; a click on it selects nothing and leaves no menu open.
    title = page.root.first(class_="navButton")
    assert "href" not in title.attrs and title.attrs["tabindex"] == "0"
    rule = SHEET[SHEET.index(".navButton {"):]
    assert ":focus-within" not in SHEET and "user-select: none" in rule[:rule.index("}")]
    assert shown(trial, topic="another").menus["Help"][1] == ("This Page", f"{BASE}/help/")
    assert shown(trial).tab == "Trial"  # no title
    assert header.first("a", href="#navskip") and page.root.first("main").first("a", id="navskip")


def test_the_frame_without_a_session(trial):
    holder = Session("", "", "", csrf="of the setup", flash=[("warning", "Not set up yet.")])
    trial.views.said = [("error", "Nobody is there to read this.")]
    trial.views.draw = lambda session: trial.views.page(
        "voiceapps/form.html", None, holder=holder, title="Setup", groups=[Group("Setup", [Row(NAME)])],
        buttons=[SAVE], save="/save")
    page = trial.open("/trial/page")
    assert page.menus == {} and page.status == [("warning", "Not set up yet.")] and holder.flash == []
    assert not page.root.first("form", id="logoutForm") and "bjones" not in page.html
    assert not page.root.first("div", id="timeoutWarningDialog") and "idle.js" not in page.html
    fields = dict(page.form()[2])
    assert holder.check_csrf(fields["csrf"]) and holder.use_form(fields["form"]) and page.toolbar == ["Save"]


def test_the_about_page(trial):
    about = {"facts": ["System version: 1.2.0"], "about": ["Trial tries."]}
    page = shown(trial, "voiceapps/about.html", **about)
    assert "User bjones has no earlier login to this server on record." in page.root.first("main").text
    assert page.status == [] and page.title == "" and page.toolbar == [] and page.link("Online Help") == f"{BASE}/help/"
    trial.log_in(previous_login=("2026-11-19T16:30:00+00:00", "192.0.2.7"))
    trial.views.said = [("error", "CUCM does not answer.")]
    page = shown(trial, "voiceapps/about.html", **about)
    said = "last logged in to this server on Thursday, November 19, 2026 5:30 PM CET, from 192.0.2.7 using HTTPS"
    assert f"User bjones {said}" in page.root.first("main").text
    assert page.status[-1] == ("error", "CUCM does not answer.")


def test_the_time_out_box_and_the_scripts_find_what_they_look_for(trial):
    page = trial.open("/trial/trunks")
    ids = {n.attrs.get("id") for n in page.root.all()}
    for script in ("idle.js", "voiceapps.js"):
        text = (CLIENT / "static" / script).read_text(encoding="utf-8")
        wanted = set(re.findall(r'getElementById\("([^"]+)"\)', text)) - {"timeoutContinue", "timeoutSignOut"}
        assert wanted and wanted <= ids, script
    # Useless without a script, which says that it runs.
    assert ':root:not(.scripts) input[name="masterCheckBox"] { display: none; }' in SHEET
    assert page.root.first("input", name="masterCheckBox") and 'classList.add("scripts")' in text
    assert [n.text for n in page.root.first("div", id="timeoutWarningDialog").all("button")] == ["Continue", "Sign Out"]


def test_every_template_works_with_as_little_as_it_needs(trial):
    """An unknown name in a template is an error: each part must do without what a page did not give."""
    env = trial.views._env
    assert env.undefined is jinja2.StrictUndefined
    listing = lists.listing(QueryParams(), {}, "x", path="/page", columns=())
    listing.show([], {})
    for template, given in (("voiceapps/page.html", {}), ("voiceapps/form.html", {}), ("own.html", {"words": "<Own>"}),
                            ("voiceapps/about.html", {"facts": [], "about": []}),
                            ("voiceapps/findlist.html", {"listing": listing, "name": "", "rows": [], "empty": ""})):
        assert shown(trial, template, **given).status_code == 200, template
    assert shown(trial, "own.html", words="<Own>").root.first("main").first("p").text == "<Own>"
    with pytest.raises(jinja2.UndefinedError):
        shown(trial, "own.html")


def test_the_first_choice_of_an_addition_stays_in_the_address(trial):
    page = fields_page(trial, Row(TONE, "f"), buttons=[Button("Next", "next", action="next")], save="/page", method="get")
    assert page.form() == ("get", f"{BASE}/page", [("tone", "f")])


def test_a_form_without_a_session_has_no_token(trial):
    trial.views.draw = lambda session: trial.views.page("voiceapps/form.html", None, save="/save", groups=[
        Group("Code", [Row(NAME)])], buttons=[Button("Next", "next", action="next")])
    page = trial.open("/trial/page")
    assert page.form() == ("post", f"{BASE}/save", [("name", "")]) and page.menus == {}


def test_a_list_has_its_notes_and_the_form_of_the_fields_after_it(trial):
    listing = lists.listing(QueryParams(), {}, "x", path="/page", columns=[Column("name", "Name")])
    listing.show([], {})
    page = shown(trial, "voiceapps/findlist.html", listing=listing, name="Names", rows=[], notes=["A note."],
                 save="/save", buttons=[SAVE], groups=[Group("New", [Row(NAME, "Main")])])
    assert "A note." in page.root.first("fieldset", class_="content-buttonbar").text
    assert "- indicates required item." in page.root.text and page.empty == "There is no record."
    assert page.press(trial, "Save").status_code == 200 and trial.views.form["name"] == "Main"


# ----- posted forms ---------------------------------------------------------------------------------------------------


def test_a_form_works_once(trial):
    page = fields_page(trial, Row(NAME, "Main"))
    assert page.press(trial, "Save").status_code == 200
    trial.views.form = None
    again = trial.post("/ui/save", data=dict(page.form()[2]))
    assert (again.status_code, again.headers["location"], trial.views.form) == (303, f"{BASE}/page", None)
    assert trial.open("/trial/page").status == [("warning", texts.FORM_USED)]


def test_the_token_may_be_left_to_the_caller(trial):
    trial.views.limits = {"keep_token": True}
    page = fields_page(trial, Row(NAME, "Main"))
    assert page.press(trial, "Save").status_code == page.press(trial, "Save").status_code == 200
    session = asyncio.run(trial.views.apps.session(trial.cookies[COOKIE]))
    assert session.use_form(trial.views.form["form"]) and page.press(trial, "Save").status_code == 303


@pytest.mark.parametrize("csrf", ["", "another", "é", None])
def test_a_form_of_an_earlier_session_is_refused_and_keeps_its_token(trial, csrf):
    fields = dict(fields_page(trial, Row(NAME, "Main")).form()[2])
    wrong = {k: v for k, v in {**fields, "csrf": csrf}.items() if v is not None}
    answer = trial.post("/ui/save", data=wrong)
    assert answer.status_code == 403 and pages.VIOLATION in read(answer).root.text and trial.views.form is None
    assert trial.post("/ui/save", data=fields).text == "saved"


def test_a_form_that_is_too_large_is_refused(trial):
    fields = dict(fields_page(trial, Row(NAME, "Main")).form()[2])
    trial.views.limits = {"max_fields": 5, "max_part_size": 1024}
    for more, status, why in ((dict.fromkeys("abcde", "x"), 400, "Too many fields. Maximum number of fields is 5."),
                              ({"name": "x" * 2000}, 400, "Field exceeded maximum size of 1KB."),
                              ({"name": "x" * 20_000}, 413, "At most 16 KB."),
                              ({"name": "x" * 40_000}, 413, "")):  # the route's own limit: a line of text
        trial.views.limits["max_size"] = 16 * 1024
        answer = trial.post("/ui/save", data={**fields, **more})
        assert answer.status_code == status and why in read(answer).root.text and trial.views.form is None
    chunks = trial.post("/ui/save", content=iter([b"name=x"]), headers={"content-type": "application/x-www-form-urlencoded"})
    assert chunks.status_code == 413  # nobody knows how long it is
    assert trial.post("/ui/save", data=fields).text == "saved"


def test_a_work_is_waited_for_only_so_long(trial):
    session = Session("bjones", "end", "Bob Jones", csrf="x")
    ended = []

    async def work(gate, result):
        await gate.wait()
        ended.append(result)
        if isinstance(result, Exception):
            raise result
        return result

    async def ask():
        gate = asyncio.Event()
        slow = trial.views.bounded(session, work(gate, "slow"), "It goes on.", seconds=0.01)
        assert await slow is None and session.flash == [("warning", "It goes on.")] and ended == []
        gate.set()
        assert await trial.views.bounded(session, work(gate, "quick"), "It goes on.") == "quick"
        assert ended == ["slow", "quick"]  # the page left the first one: it ended all the same
        for problem in (TimeoutError("of the work"), ValueError("wrong")):
            with pytest.raises(type(problem), match=str(problem)):
                await trial.views.bounded(session, work(gate, problem), "It goes on.")
        await asyncio.sleep(0)
        assert len(session.flash) == 1 and not trial.views._works
        assert await trial.views.bounded(session, work(asyncio.Event(), "never"), seconds=0.01) is None
        assert len(session.flash) == 1  # nothing to say: the caller does

        async def late():  # it ends while the wait ends
            await asyncio.sleep(0.01)
            time.sleep(0.05)
            return "done"
        assert await trial.views.bounded(session, late(), seconds=0.03) == "done"

    asyncio.run(ask())


# ----- refusals -------------------------------------------------------------------------------------------------------


def refusal_of(answer):
    page = read(answer).root.first("div", class_="refused")
    return answer.status_code, page.first("h2").text, page.first("p").text


def test_a_person_gets_a_page_for_a_wrong_address(trial):
    back = "Please click here to return to the main page."
    for answer, status in ((trial.get("/ui/nothing"), 404), (trial.post("/ui/page"), 405),
                           (trial.get("/ui/save"), 405)):
        assert refusal_of(answer) == (status, "The requested page does not exist.", back)
    page = read(trial.get("/ui/nothing"))
    assert page.link("click here") == f"{BASE}/about" and page.tab == "The requested page does not exist."
    assert page.menus == {} and "bjones" not in page.html and page.title == "" and page.toolbar == []
    assert set(trial.post("/ui/page").headers["allow"].split(", ")) == {"GET", "HEAD"}


def test_a_person_gets_a_page_for_a_refusal(trial):
    denied = "Access to the requested resource has been denied."
    page = fields_page(trial, Row(NAME, "Main"))
    fields = dict(page.form()[2])
    answer = trial.post("/ui/save", data=fields, headers={"Origin": "https://elsewhere.example.test"})
    assert refusal_of(answer) == (403, denied, "Form refused (wrong origin).")
    assert refusal_of(trial.post("/ui/logout", data={"csrf": "x"})) == (403, denied, "Form refused (expired page).")
    trial.fake.rights_unknown = why = "The administrators cannot be read."
    assert refusal_of(trial.get("/ui/page")) == (503, "This page is not available now.", why)
    browser = Browser(trial.views, raise_server_exceptions=False)
    answer = browser.get("/ui/broken")
    assert refusal_of(answer)[:2] == (500, "An error has occurred") and "mistake" not in answer.text
    assert "default-src 'none'" in answer.headers["content-security-policy"]


@pytest.mark.parametrize("headers", [PROGRAM, {"Sec-Fetch-Dest": "image"}, {"Sec-Fetch-Dest": "empty"}])
def test_a_program_gets_a_line_of_text(trial, headers):
    for answer, status, line in ((trial.get("/ui/nothing", headers=headers), 404, "Not Found"),
                                 (trial.post("/ui/page", headers=headers), 405, "Method Not Allowed"),
                                 (trial.post("/ui/save", headers=headers), 403, pages.VIOLATION)):
        assert (answer.status_code, answer.text) == (status, line)
        assert answer.headers["content-type"].startswith("text/plain")
        assert policy(answer)["frame-ancestors"] == ["'none'"]


def test_a_browser_says_what_it_wants_better_than_accept_does(trial):
    assert refusal_of(trial.get("/ui/nothing", headers={**PROGRAM, "Sec-Fetch-Dest": "document"}))[0] == 404
    answer = trial.head("/ui/nothing")
    assert answer.status_code == 404 and answer.headers["content-type"].startswith("text/plain")


def test_nothing_but_a_line_over_plain_http(trial):
    trial.headers.pop("X-Voice-Trial-Https")
    for path in ("/ui/page", "/ui/trunks", "/ui/go?to=list", "/ui/help/", "/ui/help/trunks"):
        assert (trial.get(path).status_code, trial.get(path).text) == (403, "HTTPS only.")
    answer = trial.get("/ui/nothing")
    assert answer.status_code == 404 and answer.headers["content-type"].startswith("text/plain")


# ----- headers and files ----------------------------------------------------------------------------------------------


def test_each_script_and_each_call_is_allowed_by_its_address(trial):
    answers = [trial.get(path) for path in ("/ui/trunks", "/ui/help/trunks", "/ui/nothing", "/ui/go")]
    for answer in answers:
        allowed = policy(answer)
        assert allowed["script-src"] == [f"{BASE}/static/idle.js", f"{BASE}/static/voiceapps.js"]
        assert allowed["connect-src"] == [BASE + path for path in ("/session", "/session/keepalive", "/work", "/jobs/")]
        assert allowed["default-src"] == allowed["frame-ancestors"] == allowed["base-uri"] == ["'none'"]
        assert "unsafe" not in answer.headers["content-security-policy"]
        assert (answer.headers["x-frame-options"], answer.headers["cache-control"]) == ("DENY", "no-store")


def test_the_files_of_the_kit_have_their_version_in_their_address(trial):
    root = trial.open("/trial/trunks").root
    sheets = [n.attrs["href"] for n in root.all("link", rel="stylesheet")]
    assert [sheet.split("?")[0] for sheet in sheets] == [f"{BASE}/static/voiceapps.css", f"{BASE}/static/trial.css"]
    scripts = [n.attrs["src"] for n in root.all("script")]
    assert len(scripts) == 2
    for address in (*sheets, *scripts):
        answer = trial.get(trial.path(address))
        assert answer.headers["content-type"].startswith("text/css" if address in sheets else "text/javascript")
        assert answer.headers["x-content-type-options"] == "nosniff"
        assert address.endswith(f"?v={hashlib.sha256(answer.content).hexdigest()[:12]}")
        assert answer.headers["cache-control"] == "max-age=3600"


def kit_templates():
    return {path.name: re.sub(r"\{#.*?#\}", "", path.read_text(encoding="utf-8"), flags=re.S)
            for path in (CLIENT / "templates/voiceapps").glob("*.html") if path.name not in BEFORE_THE_KIT}


def test_every_class_of_the_templates_is_in_the_style_sheet():
    used = {}
    for name, text in kit_templates().items():
        for value in re.findall(r'class="((?:\{\{.*?\}\}|\{%.*?%\}|[^"{])*)"', text):
            for word in re.sub(r"\{\{.*?\}\}|\{%.*?%\}", "{}", value).split():
                if "{}" not in word:
                    used.setdefault(word, name)
        # The look of a button, the two colors of the rows.
        for words in re.findall(r'(?:draw\([\w.]+, |look=|class="\{\{ loop\.cycle\()("[\w-]+"(?:, "[\w-]+")*)', text):
            used.update(dict.fromkeys(re.findall(r'"([\w-]+)"', words), name))
    known = set(re.findall(r"\.([a-zA-Z][\w-]*)", re.sub(r"/\*.*?\*/|\"[^\"]*\"", "", SHEET, flags=re.S)))
    assert len(used) > 60 and {"cuesButton", "toolbarLink", "content-form-button", "cuesTableRowOdd"} <= set(used)
    assert {word: name for word, name in used.items() if word not in known} == {}


def test_every_icon_of_a_button_or_of_a_message_is_in_the_style_sheet():
    buttons = [one for one in vars(pages).values() if isinstance(one, Button)]
    listing = SimpleNamespace(last=1, select_url=lambda _all: "")
    buttons += [pages.delete(""), pages.cancel(""), *pages.list_buttons(listing, add="/", select=True)]
    icons = {button.icon for button in buttons} | {"error", "warning", "info", "asc", "desc"}
    assert "" not in icons and {icon for icon in icons if not re.search(rf"\.ci-{icon}\b[^-]", SHEET)} == set()
    for shade in ("dark", "light"):
        assert f".content-form-stripe-{shade}" in SHEET and f".content-grid-stripe-{shade}" in SHEET


def test_voice_apps_keeps_every_image_of_the_kit():
    templates = {name for text in kit_templates().values() for name in re.findall(r"/cucm/([\w.]+)", text)}
    assert "favicon.ico" in templates and len(pages.images()) > 30
    assert (pages.images() | templates) - set(cau.CUCM_IMAGES) == set()


@pytest.mark.parametrize("project", ["client/pyproject.toml", "pyproject.toml"])
def test_the_package_holds_every_file_of_the_kit(project):
    settings = tomllib.loads((ROOT / project).read_text(encoding="utf-8"))["tool"]["setuptools"]
    named = {path for pattern in settings["package-data"]["voiceapps_client"] for path in CLIENT.glob(pattern)}
    assert named == {path for path in CLIENT.rglob("*") if path.is_file() and path.suffix not in (".py", ".pyc")}
    assert {path.parent for path in CLIENT.rglob("*.py")} == {CLIENT}  # one package, without another inside


# ----- the online help ------------------------------------------------------------------------------------------------


def test_the_contents_of_the_help(trial):
    page = trial.open("/trial/help/")
    assert page.tab == f"Contents - {Views.help.title}" and page.root.first("h1").text == Views.help.title
    topics = {(a.text, a.attrs["href"]) for a in page.root.first("main").all("a")}
    assert topics == {("SIP Trunks", f"{BASE}/help/trunks"), ("Troubleshooting", f"{BASE}/help/troubleshooting")}
    assert page.root.first("a", aria_current="page").text == "Contents"
    assert trial.get("/ui/help").headers["location"] == f"{BASE}/help/"
    # A section with one topic of the same name is one line of the table.
    assert [n.text for n in page.root.all(class_="help-toc-section")] == ["System Menu"]


def test_a_topic_of_the_help(trial):
    page = trial.open("/trial/help/trunks")
    assert page.tab.startswith("SIP Trunks - ") and page.root.first("main").first("h2").text == "SIP Trunks"
    assert [a.text for a in page.root.all("a", aria_current="page")] == ["SIP Trunks"]
    assert page.menus == {} and not page.root.all("script")


def test_a_topic_that_is_not_in_the_contents_is_not_found(trial):
    for topic in ("another", "draft", "..%2Fown", "trunks.html"):
        answer = trial.get(f"/ui/help/{topic}")
        assert answer.status_code == 404 and "Not in the contents" not in answer.text, topic
    page = trial.open("/trial/help/draft")
    assert page.root.first("main").first("h2").text == "Topic Not Found" and page.tab.startswith("Topic Not Found - ")
    assert not page.root.all("a", aria_current="page") and page.link("SIP Trunks") == f"{BASE}/help/trunks"


def test_the_help_describes_each_field(trial):
    table = trial.open("/trial/help/trunks").root.first("table", class_="help-parameters")
    rows = {tr.attrs["id"]: tr for tr in table.all("tr")}
    assert list(rows) == [f.name for f in FIELDS]
    assert rows["sip-port"].text == "SIP Port: For calls. Default: 5060 Minimum: 1 Maximum: 65535 Unit: (TCP)"
    assert rows["sip-port"].all("b")[1].text == "calls"  # the application's own HTML
    assert "This is a required field." in rows["name"].text and rows["name"].first(class_="ci-required")
    assert "Default: True" in rows["renew"].text and "Default: Disabled" in rows["service"].text
    assert "Allowed values: One, Eight, Nine" in rows["rate"].text and "Default" not in rows["rate"].text


def test_a_user_sees_only_the_help_that_is_for_users(trial):
    trial.fake.opened_to_users = True
    for topic, users in ((None, False), ("trunks", True)):
        trial.views.help = Help("Trial Help", (Section("System Menu", (Topic("trunks", "SIP Trunks", users=users),)), Section(
            "Troubleshooting", (Topic("troubleshooting", "Troubleshooting"),))))
        trial.log_in(role=USER)
        contents = trial.open("/trial/help/")
        assert {a.text for a in contents.root.first("main").all("a")} == ({"SIP Trunks"} if users else set())
        assert trial.get("/ui/help/trunks").status_code == (200 if users else 404)
        refused = trial.get("/ui/help/troubleshooting")
        assert refused.status_code == 404 and "Troubleshooting" not in refused.text
        session = asyncio.run(trial.views.apps.session(trial.cookies[COOKIE]))
        menu = trial.views._kit_context(session, "trunks")["menus"][-1]
        assert [entry.word for entry in menu.entries] == (["Contents", "This Page", "About"] if users else ["About"])
        trial.log_in()  # an administrator sees all of it
        assert {a.text for a in trial.open("/trial/help/").root.first("main").all("a")} == {"SIP Trunks", "Troubleshooting"}


def test_a_user_gets_a_page_that_says_it_is_for_administrators(trial):
    trial.fake.opened_to_users = True
    trial.log_in(role=USER)
    page = trial.open("/trial/page")
    assert page.status_code == 403 and "This page is for administrators only." in page.root.text and not page.menus
    assert page.link("click here") == f"{BASE}/about"
    assert re.findall(r'<option value="([^"]+)"', trial.get("/ui/page").text) == ["voice-trial"]  # the user's own menu
    # No administrator came since the application started: a wrong address has no menu to show, nor an empty one.
    fresh = Browser(Views(trial.fake.client()))
    assert "appNav" not in fresh.get("/ui/nothing").text


def test_the_refusal_of_a_closed_application_leads_to_the_open_ones(trial):
    shown(trial, groups=[])  # an administrator came before: their menu is not this user's
    assert "voice-apps" in [app.key for app in trial.views.apps.menu]
    trial.fake.opened_to_users = False
    trial.log_in(role=USER)
    page = trial.open("/trial/page")
    assert page.status_code == 503 and "Your account may not use" in page.root.text
    assert page.link("click here") == f"{SITE}/?app=voice-trial"
    assert "appNav" not in trial.get("/ui/page").text  # nothing is open to them here
    trial.fake.rights_unknown = "The administrators cannot be read."  # said to anybody: the whole menu
    assert "voice-apps" in re.findall(r'<option value="([^"]+)"', trial.get("/ui/page").text)
    trial.fake.rights_unknown = None
    trial.fake.down = True  # nothing answers at that address either
    page = trial.open("/trial/page")
    assert page.status_code == 503 and page.link("click here") == f"{BASE}/about"


def test_an_application_without_help_has_only_about(trial):
    trial.views.help = Help("Nothing")
    assert shown(trial).menus["Help"] == [("About", f"{BASE}/about")]
    assert "Online Help" not in shown(trial, "voiceapps/about.html", facts=[], about=[]).root.first("main").text


# ----- the reader itself ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("html", ["<p><b>one</p></b>", "<div><p>one</div>", "<div>", "</div>"])
def test_the_reader_refuses_a_page_with_a_wrong_tag(html):
    with pytest.raises(AssertionError):
        tree(html)
