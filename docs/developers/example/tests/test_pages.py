"""The pages, as a browser behind Apache sees them. FakeCiscoApps, of Cisco Apps' library, answers in the place of Cisco
Apps' login: these tests need no server and no CUCM."""

from pathlib import Path

import pytest
from ciscoapps_client import COOKIE
from ciscoapps_client.reading import read
from ciscoapps_client.testing import FakeCiscoApps
from starlette.testclient import TestClient

from ciscohello.config import Config
from ciscohello.server import State, create_app
from ciscohello.store import Store
from ciscohello.web.views import Views

SITE = "https://testserver"
ORIGIN = {"Origin": SITE}  # browsers send it with every form


@pytest.fixture
def fake():
    return FakeCiscoApps("cisco-hello")


@pytest.fixture
def state(tmp_path, fake):
    config = Config(Path("config.toml"), tmp_path / "test.db", "/run/cisco-hello/http.sock", f"{SITE}/ui")
    return State(config, Store(config.database), fake.client())


@pytest.fixture
def browser(state):
    return TestClient(create_app(state, Views(state)), base_url=SITE, headers={"X-Cisco-Hello-Https": "1"},
                      follow_redirects=False)


def log_in(browser, fake):
    browser.cookies.set(COOKIE, fake.log_in("bjones", "Bob Jones"))


def test_without_a_session_every_page_leads_to_the_login_page(browser):
    for path in ("/ui/about", "/ui/greeting"):
        page = browser.get(path)
        assert (page.status_code, page.headers["location"]) == (303, f"{SITE}/?app=cisco-hello")


def test_nothing_is_shown_over_plain_http(browser, fake):
    log_in(browser, fake)
    assert browser.get("/ui/about", headers={"X-Cisco-Hello-Https": ""}).status_code == 403


def test_the_about_page(browser, fake):
    log_in(browser, fake)
    answer = browser.get("/ui/about")
    page = read(answer)  # the page as its reader sees it: its title, its menus, its buttons, its fields
    assert answer.status_code == 200 and "Greeting: not set yet" in answer.text and page.toolbar == []
    assert list(page.menus) == ["System", "Help"]
    assert [word for word, _ in page.menus["Help"]] == ["Contents", "This Page", "About"]


def test_a_greeting_is_saved_and_shown(browser, fake, state):
    log_in(browser, fake)
    page = read(browser.get("/ui/greeting"))
    assert page.title == "Greeting Configuration" and page.toolbar == page.bottom == ["Save"]
    assert page.press(browser, "Save", headers=ORIGIN, greeting="  Good <b>morning</b> ").status_code == 303  # to the same page
    shown = read(browser.get("/ui/greeting"))
    assert shown.status == [("info", "Update successful")] and shown.values == {"Greeting": "Good <b>morning</b>"}
    assert (state.store.greeting().text, state.store.greeting().set_by) == ("Good <b>morning</b>", "bjones")
    # The first page sent again (a second click): nothing is done.
    page.press(browser, "Save", headers=ORIGIN, greeting="Twice")
    assert "already sent" in read(browser.get("/ui/greeting")).status[0][1]
    assert state.store.greeting().text == "Good <b>morning</b>"
    # A new page, saved as it is.
    read(browser.get("/ui/greeting")).press(browser, "Save", headers=ORIGIN)
    assert read(browser.get("/ui/greeting")).status == [("info", "No changes were specified")]


def test_a_greeting_that_cannot_be_used_is_shown_again_with_the_reason(browser, fake, state):
    log_in(browser, fake)
    for text, reason in (("", "Greeting - is Required."), ("x" * 101, "Greeting cannot contain more than 100 characters.")):
        page = read(browser.get("/ui/greeting")).press(browser, "Save", headers=ORIGIN, greeting=text)
        assert page.status_code == 200 and page.values == {"Greeting": text} and page.focus == "greeting"
        assert page.status[0][1].startswith(f"Update failed. {reason}") and page.problems["greeting"].startswith(reason)
    assert state.store.greeting() is None


@pytest.mark.parametrize("change, headers", [
    ({"csrf": "another"}, ORIGIN), ({"csrf": ""}, ORIGIN), ({}, {"Origin": "https://evil.example.net"}), ({}, {}),
])
def test_a_form_that_is_not_ours_is_refused(browser, fake, state, change, headers):
    log_in(browser, fake)
    _method, _address, fields = read(browser.get("/ui/greeting")).form()  # its fields, the hidden ones too
    fields = {**dict(fields), "greeting": "Good morning", **change}
    assert browser.post("/ui/greeting/save", data=fields, headers=headers).status_code == 403
    assert state.store.greeting() is None


def test_the_online_help(browser, fake):
    log_in(browser, fake)
    for path in ("/ui/help/", "/ui/help/greeting", "/ui/help/troubleshooting"):
        assert browser.get(path).status_code == 200
    assert "This is a required field." in browser.get("/ui/help/greeting").text  # from the description of the field
    assert browser.get("/ui/help/another").status_code == 404


def test_health_answers_with_and_without_cisco_apps(state, browser, fake):
    said = browser.get("/health")
    assert (said.status_code, said.json()["login (cisco-apps)"]) == (503, "not asked yet")
    with browser:  # the service runs: it follows Cisco Apps' settings
        while state.settings.publisher == "":
            browser.get("/health")
        assert browser.get("/health").json() == {"ready": True, "login (cisco-apps)": "answers"}
        fake.down = True
        assert browser.get("/ui/about").status_code == 503
        assert browser.get("/health").json() == {"ready": False, "login (cisco-apps)": "does not answer"}
