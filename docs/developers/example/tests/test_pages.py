"""The pages, as a browser behind Apache sees them. FakeCiscoApps, of Cisco Apps' library, answers in the place of Cisco
Apps' login: these tests need no server and no CUCM."""

import re
from pathlib import Path

import pytest
from ciscoapps_client import COOKIE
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


def form_of(page):
    """The hidden fields of the page's own form (Logout, in the header, has one too)."""
    form = page.text.split('id="pageform"', 1)[1]
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]+)">', form))


def test_without_a_session_every_page_leads_to_the_login_page(browser):
    for path in ("/ui/about", "/ui/greeting"):
        page = browser.get(path)
        assert (page.status_code, page.headers["location"]) == (303, f"{SITE}/?app=cisco-hello")


def test_nothing_is_shown_over_plain_http(browser, fake):
    log_in(browser, fake)
    assert browser.get("/ui/about", headers={"X-Cisco-Hello-Https": ""}).status_code == 403


def test_the_about_page(browser, fake):
    log_in(browser, fake)
    page = browser.get("/ui/about")
    assert page.status_code == 200 and "Bob Jones" in page.text and "Greeting: not set yet" in page.text


def test_a_greeting_is_saved_and_shown(browser, fake, state):
    log_in(browser, fake)
    fields = {**form_of(browser.get("/ui/greeting")), "greeting": "  Good <b>morning</b> ", "action": "save"}
    answer = browser.post("/ui/greeting/save", data=fields, headers=ORIGIN)
    assert (answer.status_code, answer.headers["location"]) == (303, f"{SITE}/ui/greeting")
    page = browser.get("/ui/greeting")
    assert "Update successful" in page.text and 'value="Good &lt;b&gt;morning&lt;/b&gt;"' in page.text
    assert (state.store.greeting().text, state.store.greeting().set_by) == ("Good <b>morning</b>", "bjones")
    # The same page sent again (a second click): nothing is done.
    again = browser.post("/ui/greeting/save", data={**fields, "greeting": "Twice"}, headers=ORIGIN)
    assert again.status_code == 303 and state.store.greeting().text == "Good <b>morning</b>"
    # A new page, saved as it is.
    browser.post("/ui/greeting/save", data={**fields, **form_of(browser.get("/ui/greeting"))}, headers=ORIGIN)
    assert "No changes were specified" in browser.get("/ui/greeting").text


def test_a_greeting_that_cannot_be_used_is_shown_again_with_the_reason(browser, fake, state):
    log_in(browser, fake)
    for text, reason in (("", "Greeting - is Required."), ("x" * 101, "Greeting cannot contain more than 100 characters.")):
        fields = {**form_of(browser.get("/ui/greeting")), "greeting": text}
        page = browser.post("/ui/greeting/save", data=fields, headers=ORIGIN)
        assert page.status_code == 200 and f'value="{text}"' in page.text
        assert f"<td>Update failed. {reason}" in page.text  # in the Status box, and again under the field
        assert f'id="greeting-problem">{reason}' in page.text
    assert state.store.greeting() is None


@pytest.mark.parametrize("change, headers", [
    ({"csrf": "another"}, ORIGIN), ({"csrf": ""}, ORIGIN), ({}, {"Origin": "https://evil.example.net"}), ({}, {}),
])
def test_a_form_that_is_not_ours_is_refused(browser, fake, state, change, headers):
    log_in(browser, fake)
    fields = {**form_of(browser.get("/ui/greeting")), "greeting": "Good morning", **change}
    assert browser.post("/ui/greeting/save", data=fields, headers=headers).status_code == 403
    assert state.store.greeting() is None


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
