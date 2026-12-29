"""The library's common pages (voiceapps_client.web), in a small application. Each test runs twice: with the real service
behind it, and with the stand-in the applications' own tests use (voiceapps_client.testing), which must answer alike."""

import asyncio
import re
from pathlib import Path

import httpx
import jinja2
import pytest
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient
from voiceapps_client import COOKIE, USER, LoginNeeded, Refused, Unavailable, VoiceApps
from voiceapps_client.pages import PageKit
from voiceapps_client.reading import tree
from voiceapps_client.phones import LISTS
from voiceapps_client.testing import APPS, FakeVoiceApps
from voiceapps_client.web import CommonPages, common_templates

from tests.fakes import APP_USER, END_USER, PRODUCTS, PUBLISHER, SITE, SUPER, write_products
from voiceapps.private import Private
from voiceapps.products import read_product
from voiceapps.web import access

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = {"Origin": SITE}
PAGE = ('<head>{% include "voiceapps/idle_head.html" %}</head><body>{% include "voiceapps/header.html" %}<p>Hello</p>'
        '{% include "voiceapps/idle.html" %}</body>')


class Views(CommonPages):
    def __init__(self, apps):
        self.set_up_common(apps, f"{SITE}/pdm", name="Phone Directories Manager", scripts=("/static/own.js",),
                           calls=("/own/data",))
        self._env = jinja2.Environment(loader=common_templates(), autoescape=True)

    def _https(self, request):
        return request.headers.get("x-voice-pdm-https") == "1"

    async def about(self, request):
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        return HTMLResponse(self._env.from_string(PAGE).render(**self.common_context(session)), headers=self._headers)

    async def mine(self, request):
        """A page for users too."""
        session, refused = await self._guard(request, post=False, users=True)
        if refused is not None:
            return refused
        return HTMLResponse(self._env.from_string(PAGE).render(**self.common_context(session)), headers=self._headers)

    async def save(self, request):
        session, refused = await self._guard(request, post=True)
        return refused if refused is not None else PlainTextResponse(f"saved by {session.userid}")


class Real:
    """The application on the real service: what a test does to it."""

    def __init__(self, web):
        self.web = web
        self.apps = VoiceApps("voice-pdm", transport=httpx.ASGITransport(app=Private(web.state, "voice-pdm").app()))

    def log_in(self):
        self.web.login(app="voice-pdm")
        return self.web.cookie

    def log_in_user(self, opened=True):
        """Anne Smith, a user; PDM has pages for users here, and is open to them or not."""
        write_products(self.web.installed.folder, {"voice-pdm": PRODUCTS["voice-pdm"] + "users = true\n"})
        self.web.clock[0] += 60
        self.web.cucm.ends["asmith"], self.web.cucm.names["asmith"] = "Anne-Pa55word!", "Anne Smith"
        self.web.cucm.members["Phone Users"] = ["asmith"]
        self.web.store.set_settings({"web.user_groups": ["Phone Users"], "web.user_apps": ["voice-pdm"]}, by="test")
        asyncio.run(self.web.state.apply())
        asyncio.run(self.web.state._read_once())
        self.web.login("asmith", "Anne-Pa55word!", app="voice-pdm")
        if not opened:
            self.web.store.set_settings({"web.user_apps": []}, by="test")
            asyncio.run(self.web.state.apply())
        return self.web.cookie

    def pass_time(self, seconds):
        self.web.session.seen -= seconds

    def dismiss(self):
        self.web.cucm.members = {SUPER: [APP_USER]}
        asyncio.run(self.web.read_admins())

    def lose_cucm(self, monkeypatch):
        monkeypatch.setattr("voiceapps.server.ADMIN_MAX_AGE", -1)

    def open_sessions(self):
        return len(self.web.state.sessions._sessions)


class Fake:
    def __init__(self):
        self.fake = FakeVoiceApps("voice-pdm")
        self.apps = self.fake.client()

    def log_in(self):
        return self.fake.log_in(END_USER, "Bob Jones")

    def log_in_user(self, opened=True):
        self.fake.opened_to_users = opened
        return self.fake.log_in("asmith", "Anne Smith", role=USER)

    def pass_time(self, seconds):
        for login in self.fake.logins.values():
            login.idle_left -= seconds

    def dismiss(self):
        self.fake.not_admin.add(END_USER)

    def lose_cucm(self, monkeypatch):
        self.fake.rights_unknown = access.RIGHTS_UNKNOWN

    def open_sessions(self):
        return len(self.fake.logins)


@pytest.fixture(params=["real", "fake"])
def host(request):
    backend = Real(request.getfixturevalue("web")) if request.param == "real" else Fake()
    views = Views(backend.apps)
    app = Starlette(routes=[*views.common_routes(), Route("/ui/about", views.about), Route("/ui/mine", views.mine),
                            Route("/ui/save", views.save, methods=["POST"])],
                    exception_handlers={HTTPException: views.http_error})
    backend.views = views
    backend.browser = TestClient(app, base_url=SITE, headers={"X-Voice-Pdm-Https": "1"}, follow_redirects=False)
    return backend


def logged_in(host):
    host.browser.cookies.set(COOKIE, host.log_in())
    page = host.browser.get("/ui/about")
    assert page.status_code == 200, page.text
    return page, re.search(r'name="csrf" value="([^"]+)"', page.text)[1]


def test_without_a_session_every_page_leads_to_the_login_page(host):
    page = host.browser.get("/ui/about")
    assert (page.status_code, page.headers["location"]) == (303, f"{SITE}/?app=voice-pdm")
    # After a link on another site the browser sends no cookie, and may well have one: it keeps it.
    assert "set-cookie" not in page.headers
    for answer in (host.browser.get("/ui/session"), host.browser.post("/ui/logout", headers=ORIGIN)):
        assert answer.status_code in (401, 303) and "set-cookie" not in answer.headers
    host.browser.cookies.set(COOKIE, "gone")
    page = host.browser.get("/ui/about")
    assert page.headers["location"] == f"{SITE}/?app=voice-pdm&expired=1"
    assert f'{COOKIE}=""' in page.headers["set-cookie"] and "Secure" in page.headers["set-cookie"]


@pytest.mark.parametrize("path", ["/ui", "/ui/", "/ui/login", "/ui/login?expired=1"])
def test_the_applications_address_and_its_old_login_page_open_its_home_page(host, path):
    page = host.browser.get(path)
    assert (page.status_code, page.headers["location"]) == (303, f"{SITE}/pdm/about")


def test_nothing_over_plain_http(host):
    host.browser.headers.pop("X-Voice-Pdm-Https")
    host.browser.cookies.set(COOKIE, host.log_in())
    for path in ("/ui/", "/ui/about", "/ui/session"):
        assert (host.browser.get(path).status_code, host.browser.get(path).text) == (403, "HTTPS only.")
    for path in ("/ui/save", "/ui/logout", "/ui/session/keepalive"):
        assert host.browser.post(path, headers=ORIGIN).status_code == 403
    assert host.open_sessions() == 1


def test_the_header_has_the_whole_menu(host):
    page, _ = logged_in(host)
    options = re.findall(r'<option value="([^"]+)"( selected)?>([^<]+)</option>', page.text)
    assert options[0][:2] == ("voice-pdm", " selected")
    assert [key for key, selected, _ in options if selected] == ["voice-pdm"]
    assert options[-2:] == [("voice-apps", "", "Voice Apps Administration"),
                            ("ccmadmin", "", "Cisco Unified CM Administration")]
    assert f'<form method="get" action="{SITE}/voice-apps/go" class="hdr-jump">' in page.text
    assert "<b>Bob Jones</b>" in page.text and f'href="{SITE}/pdm/about">About</a>' in page.text


def test_a_user_opens_only_the_pages_that_are_for_users(host):
    host.browser.cookies.set(COOKIE, host.log_in_user())
    page = host.browser.get("/ui/mine")
    assert page.status_code == 200 and "<b>Anne Smith</b>" in page.text
    # Navigation: this application only, neither Voice Apps Administration nor CUCM's pages.
    assert re.findall(r'<option value="([^"]+)"', page.text) == ["voice-pdm"]
    refused = host.browser.get("/ui/about")  # a page that says nothing of users is closed to them
    assert (refused.status_code, refused.text) == (403, "This page is for administrators only.")
    assert host.browser.post("/ui/save", headers=ORIGIN).status_code == 403
    token = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
    assert host.browser.get("/ui/session").status_code == 200  # the inactivity box works for them
    assert host.browser.post("/ui/session/keepalive", headers={**ORIGIN, "X-CSRF-Token": token}).status_code == 200
    assert host.browser.post("/ui/logout", headers=ORIGIN, data={"csrf": token}).status_code == 303
    assert host.open_sessions() == 0


def test_a_user_of_a_closed_application_is_told_where_to_go(host):
    host.browser.cookies.set(COOKIE, host.log_in_user(opened=False))
    page = host.browser.get("/ui/mine")
    assert page.status_code == 503 and re.fullmatch(
        rf"Your account may not use (PDM Administration|Phone Directories Manager)\. Your applications are at {SITE}/\.",
        page.text)
    assert host.open_sessions() == 1


def test_the_security_headers(host):
    page, _ = logged_in(host)
    csp = page.headers["content-security-policy"]
    # The menu's form is redirected to CUCM: browsers check form-action there too.
    assert f"form-action 'self' https://{PUBLISHER}:8443;" in csp
    assert f"script-src {SITE}/pdm/static/idle.js {SITE}/pdm/static/own.js;" in csp
    assert csp.endswith(f"connect-src {SITE}/pdm/session {SITE}/pdm/session/keepalive {SITE}/pdm/own/data")
    assert "unsafe" not in csp and page.headers["x-frame-options"] == "DENY" and page.headers["cache-control"] == "no-store"
    script = re.search(rf'<script src="({SITE}/pdm/static/idle\.js\?v=[0-9a-f]{{12}})" defer></script>', page.text)[1]
    assert host.browser.get(script.replace("/pdm/", "/ui/")).headers["content-type"].startswith("text/javascript")
    missing = host.browser.get("/ui/nothing")
    assert missing.status_code == 404 and missing.headers["content-security-policy"] == csp


def test_a_form_from_another_site_is_refused_and_is_no_use_of_the_session(host):
    logged_in(host)
    host.pass_time(1000)
    for headers in ({}, {"Origin": "https://elsewhere.example.test"}, {**ORIGIN, "Sec-Fetch-Site": "same-site"}):
        assert host.browser.post("/ui/save", headers=headers).status_code == 403
    assert host.browser.get("/ui/session").json()["idle_left"] <= 800
    assert host.browser.post("/ui/save", headers=ORIGIN).text == f"saved by {END_USER}"
    assert host.browser.get("/ui/session").json()["idle_left"] > 1790


def test_logout_needs_this_pages_token(host):
    _, csrf = logged_in(host)
    for data, headers in (({"csrf": csrf}, {}), ({"csrf": "x"}, ORIGIN), ({}, ORIGIN)):
        assert host.browser.post("/ui/logout", data=data, headers=headers).status_code == 403
    assert host.open_sessions() == 1
    page = host.browser.post("/ui/logout", data={"csrf": csrf}, headers=ORIGIN)
    assert (page.status_code, page.headers["location"]) == (303, f"{SITE}/?app=voice-pdm")
    assert host.open_sessions() == 0 and f'{COOKIE}=""' in page.headers["set-cookie"]
    # Again, with the page still open in another tab: to the login page.
    host.browser.cookies.set(COOKIE, "gone")
    page = host.browser.post("/ui/logout", data={"csrf": csrf}, headers=ORIGIN)
    assert page.headers["location"] == f"{SITE}/?app=voice-pdm&expired=1"


def test_while_the_rights_cannot_be_checked_no_page_but_logout_works(host, monkeypatch):
    _, csrf = logged_in(host)
    host.lose_cucm(monkeypatch)
    page = host.browser.get("/ui/about")
    assert page.status_code == 503 and "15 minutes" in page.text
    assert host.browser.get("/ui/session").status_code == 503 and host.open_sessions() == 1
    assert host.browser.post("/ui/logout", data={"csrf": "x"}, headers=ORIGIN).status_code == 403
    assert host.browser.post("/ui/logout", data={"csrf": csrf}, headers=ORIGIN).status_code == 303
    assert host.open_sessions() == 0


def test_logout_works_after_the_application_restarted_while_the_rights_cannot_be_checked(host, monkeypatch):
    _, csrf = logged_in(host)
    host.lose_cucm(monkeypatch)
    host.apps._sessions.clear()
    for data, headers, why in (({"csrf": csrf}, {}, "wrong origin"), ({"csrf": "x"}, ORIGIN, "expired page")):
        page = host.browser.post("/ui/logout", data=data, headers=headers)
        assert (page.status_code, page.text) == (403, f"Form refused ({why}).")
    assert host.browser.post("/ui/logout", data={"csrf": csrf}, headers=ORIGIN).status_code == 303
    assert host.open_sessions() == 0


def test_who_is_no_longer_an_administrator_loses_the_page(host):
    logged_in(host)
    host.dismiss()
    page = host.browser.get("/ui/about")
    assert page.headers["location"] == f"{SITE}/?app=voice-pdm&ended=1" and host.open_sessions() == 0


def test_the_inactivity_box(host):
    page, csrf = logged_in(host)
    assert 'data-warning="300"' in page.text and f'data-session="{SITE}/pdm/session"' in page.text
    assert f'data-login="{SITE}/?app=voice-pdm"' in page.text
    assert f'data-expired="{SITE}/?app=voice-pdm&amp;expired=1"' in page.text
    host.pass_time(1000)
    left = host.browser.get("/ui/session", headers={"X-CSRF-Token": csrf}).json()
    assert 790 <= left["idle_left"] <= 800 and left["max_left"] > 28000
    # A page of an earlier session: it stops, and touches nothing.
    assert host.browser.get("/ui/session", headers={"X-CSRF-Token": "earlier"}).status_code == 409
    assert host.browser.get("/ui/session", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    for headers in (ORIGIN, {"X-CSRF-Token": csrf}, {**ORIGIN, "X-CSRF-Token": "earlier"}):
        assert host.browser.post("/ui/session/keepalive", headers=headers).status_code == 403
    assert host.browser.get("/ui/session").json()["idle_left"] <= 800
    kept = host.browser.post("/ui/session/keepalive", headers={**ORIGIN, "X-CSRF-Token": csrf})
    assert kept.status_code == 200 and kept.json()["idle_left"] > 1790
    host.pass_time(1801)
    for answer in (host.browser.get("/ui/session"),
                   host.browser.post("/ui/session/keepalive", headers={**ORIGIN, "X-CSRF-Token": csrf})):
        assert (answer.status_code, answer.json()) == (401, {"login": f"{SITE}/?app=voice-pdm&expired=1"})


def test_while_voice_apps_is_down_the_pages_say_so_and_logout_is_not_pretended(caplog):
    caplog.set_level("INFO")
    host = Fake()
    assert host.apps.answering is None
    views = Views(host.apps)
    browser = TestClient(Starlette(routes=[*views.common_routes(), Route("/ui/about", views.about)]), base_url=SITE,
                         headers={"X-Voice-Pdm-Https": "1"}, follow_redirects=False)
    host.browser = browser
    _, csrf = logged_in(host)
    host.fake.down = True
    for answer in (browser.get("/ui/about"), browser.get("/ui/session"),
                   browser.post("/ui/logout", data={"csrf": csrf}, headers=ORIGIN)):
        assert answer.status_code == 503 and "voice-apps" in answer.text and "set-cookie" not in answer.headers
    assert host.apps.answering is False
    assert [r.levelname for r in caplog.records if "voice-apps does not answer" in r.message] == ["WARNING"]  # once
    host.fake.down = False
    assert browser.get("/ui/about").status_code == 200 and host.apps.answering
    assert "voice-apps answers again" in caplog.text


# ----- voice-apps' own pages and the stand-in -----------------------------------------------------------------


class KitViews(PageKit, Views):
    """An application whose pages are the kit's, at the address of Voice Apps' own."""

    def __init__(self, apps):
        self.set_up_common(apps, f"{SITE}/voice-apps", name="Voice Apps Administration")
        self.set_up_pages(static="")


def test_an_applications_header_and_box_are_as_voice_apps_own(web):
    """The kit draws both, from what two programs give it: Voice Apps' own (web/views.py) and the library
    (CommonPages.common_context())."""
    web.login()
    own = tree(web.browser.get("/voice-apps/settings/general").text)
    views = KitViews(VoiceApps("voice-apps", transport=httpx.ASGITransport(app=Private(web.state, "voice-pdm").app())))
    session = asyncio.run(views.apps.session(web.cookie))
    drawn = tree(views.page("voiceapps/form.html", session, title="General Settings").body.decode())
    for find in ({"tag": "header"}, {"class_": "timeoutWarningDialog"}, {"id": "logoutForm"}):
        parts = [root.first(**find) for root in (own, drawn)]
        described = [[(node.tag, {name: value.replace(session.csrf, "token").replace(web.session.csrf, "token")
                                  for name, value in node.attrs.items() if not name.endswith("-left")}, node.text)
                      for node in (part, *part.all())] for part in parts]
        assert described[0] == described[1], find
        assert all(int(node.attrs["data-idle-left"]) > 1790 for node in parts if "data-idle-left" in node.attrs)


def test_the_stand_in_answers_as_the_service_does(web):
    """The shape of each answer, for the applications' tests."""
    web.login()
    real = VoiceApps("voice-pdm", transport=httpx.ASGITransport(app=Private(web.state, "voice-pdm").app()))
    fake = FakeVoiceApps("voice-pdm", password=True, phones=True)
    fake.add_phone("SEP001122334455", "192.0.2.51", users=("bjones",), lines=("1001",), locale="fr_FR")
    fake.add_person("bjones", "Bob", "Jones")
    apps = fake.client()

    async def ask():
        cookie = fake.log_in()
        answers = [(await c.request("POST", "/session", json={"cookie": k})).json()
                   for c, k in ((real._http, web.cookie), (apps._http, cookie))]
        assert set(answers[0]) == set(answers[1])
        assert {key: type(v) for key, v in answers[0].items() if v is not None and key != "previous_login"} == {
            key: type(v) for key, v in answers[1].items() if v is not None and key != "previous_login"}
        settings = [(await c.request("GET", "/settings")).json() for c in (real._http, apps._http)]
        assert set(settings[0]) == set(settings[1]) and set(settings[0]["cucm"]) == set(settings[1]["cucm"])
        assert (await apps.settings()).ready
        asked = {"lists": dict.fromkeys(LISTS, ""), "max_age": 900, "wait": 5}
        answers = [await client.data("/phones", asked, 5) for client in (real, apps)]
        assert set(answers[0]) == set(answers[1]) == {"publisher", "lists"} and answers[0]["publisher"] == PUBLISHER
        lists = [answer["lists"] for answer in answers]
        assert set(lists[0]) == set(lists[1]) == set(LISTS)
        for name in LISTS:
            assert set(lists[0][name]) == set(lists[1][name]) == {"version", "asked_at", "problem", "value"}
            values = [answer[name]["value"] for answer in lists]
            assert type(values[0]) is type(values[1])
            if isinstance(values[0], list):
                assert {k: type(v) for k, v in values[0][0].items()} == {k: type(v) for k, v in values[1][0].items()}
        asked = {"names": None, "version": "", "max_age": 60, "wait": 5}
        addresses = [await client.data("/addresses", asked, 5) for client in (real, apps)]
        assert set(addresses[0]) == set(addresses[1]) == {"publisher", "version", "problem", "addresses"}
        phone = [answer["addresses"]["SEP001122334455"] for answer in addresses]
        assert {k: type(v) for k, v in phone[0].items()} == {k: type(v) for k, v in phone[1].items()}
        await apps.cucm_certificate_renewed("a certificate")
        fake.refuses_certificate = "no"
        with pytest.raises(Refused, match="no"):
            await apps.cucm_certificate_renewed("a certificate")
        for client, known in ((real, web.cookie), (apps, cookie)):
            with pytest.raises(Refused, match="a page of an earlier session"):
                await client.logout(known, "x")
            assert await client.logout("gone", "x") == "/?app=voice-pdm&expired=1"
        await apps.logout(cookie, (await apps.session(cookie)).csrf)
        with pytest.raises(LoginNeeded):
            await apps.session(cookie)
        fake.down = True
        with pytest.raises(Unavailable):
            await apps.settings()

    asyncio.run(ask())
    assert fake.certificates == ["a certificate"]


def test_the_stand_in_gives_the_connected_systems_as_the_service_does(web):
    write_products(web.installed.folder, {"voice-xyz": 'name = "XYZ"\nurl = "/xyz/"\nconnected_systems = true\n'})
    web.clock[0] += 60
    real = VoiceApps("voice-xyz", transport=httpx.ASGITransport(app=Private(web.state, "voice-xyz").app()))
    fake = FakeVoiceApps("voice-xyz", systems=True)
    gate = fake.add_system("gate", "https://192.0.2.40", "http", auth="password", user="bob", secret="pw",
                           check_certificate=False)
    home = fake.add_system("Home", "http://192.0.2.50:8123")
    for system in fake.systems.values():
        web.store.save_system(system, new_secret=True)

    async def ask():
        apps = fake.client()
        answers = [(await client._http.request("GET", "/settings")).json()["systems"] for client in (real, apps)]
        assert answers[0] == answers[1] and [system["id"] for system in answers[0]] == [gate, home]
        first = await apps.settings()
        assert first.systems == (await real.settings()).systems and first.system(home).secret == "a-token"
        fake.change_system(home, name="House")
        second = await apps.settings()
        assert second.system(home).name == "House" and second.version != first.version
        fake.delete_system(gate)
        assert (await apps.settings()).system(gate) is None
        without = FakeVoiceApps("voice-xyz")
        without.add_system("Home", "http://192.0.2.50:8123")
        settings = await without.client().settings()
        assert settings.systems == () and settings.version == FakeVoiceApps("voice-xyz").version

    asyncio.run(ask())


def test_the_stand_ins_menu_is_the_presets():
    """Its names and addresses are the ones of share/products/."""
    presets = {p.stem: read_product(p, None)[0] for p in (ROOT / "share/products").glob("*.toml")}
    listed = [(a["key"], a["name"], a["url"]) for a in APPS if a["key"] in presets]
    assert listed == [(p.key, p.name, p.url) for p in sorted(presets.values(), key=lambda p: p.order)]
