"""The host's login page (/), the sessions and the administrators."""

import asyncio
import re
import time
from pathlib import Path

import httpx
import pytest
from ciscoapps_client.reading import read

from ciscoapps.cucm import admins as admins_module
from ciscoapps.web import sessions
from ciscoapps.web.views import COOKIE, AdminViews, public_origin
from tests.fakes import (
    API_PASSWORD,
    API_USER,
    APP_PASSWORD,
    APP_USER,
    BASE,
    END_PASSWORD,
    END_USER,
    ORIGIN,
    PUBLISHER,
    SECRETS,
    SITE,
    SUPER,
    text_of,
    write_products,
)


def selected(response):
    """The application chosen in Navigation."""
    return read(response).root.first(id="appNav").first("option", selected=True).attrs["value"]


def said(response):
    """The box “Logon Status”: [(kind, text)]; [] when it is not there."""
    box = read(response).groups.get("Logon Status")
    return [] if box is None else [
        (row.first("span", role="img").attrs["aria-label"].split()[0].lower(), row.all("td")[1].text) for row in box.all("tr")]


def test_the_login_page_is_cucms_with_the_application_chosen_in_navigation(web):
    page = web.browser.get("/")
    assert page.status_code == 200
    # The server's address alone: Cisco Apps Administration; its name in the title, the header, the menu and the band.
    assert selected(page) == "cisco-apps" and page.text.count("Cisco Apps Administration") == 4
    names = [option.attrs["value"] for option in read(page).root.first(id="appNav").all("option")]
    assert names == ["cisco-pdm", "cisco-clm", "cisco-old", "cisco-apps", "ccmadmin"]
    assert said(page) == [] and read(page).groups == {}  # nothing to say: no box
    assert "One login opens all the applications of this server, except Cisco Old Administration." in text_of(page)
    assert "Phone directories." not in page.text and "Phone directories." in web.browser.get("/?app=cisco-pdm").text
    chosen = web.browser.get("/?app=cisco-clm")
    assert selected(chosen) == "cisco-clm" and "<title>Cisco CLM Administration</title>" in chosen.text
    assert selected(web.browser.get("/?app=nothing")) == "cisco-apps"
    csp = page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and f"form-action 'self' https://{PUBLISHER}:8443;" in csp
    assert page.headers["cache-control"] == "no-store" and "style=" not in page.text
    # The kit's script alone, for Navigation and the "Loading" box: nobody has a session, so no inactivity box.
    assert re.findall(r"<script[^>]*src=\"([^\"?]*)", page.text) == [f"{BASE}/ciscoapps.js"]
    assert page.text.count("<script") == 1 and "timeoutWarningDialog" not in page.text


def test_enter_presses_login_not_go(web):
    """The form's first button in the page is the one Enter presses: Go, in the header, belongs to the same form."""
    root = read(web.browser.get("/")).root
    login = root.first("form", id="login")
    inside = {id(node) for node in login.all("button")}
    buttons = [b for b in root.all("button") if b.attrs.get("form") == "login" or id(b) in inside and "form" not in b.attrs]
    assert buttons[0].attrs.get("name") != "go" and buttons[0].attrs.get("type", "submit") == "submit"
    assert [b.text for b in buttons if b.attrs.get("name") == "go"] == ["Go"]
    assert all("formnovalidate" in b.attrs for b in buttons if b.attrs.get("name") == "go")
    assert [b.text for b in login.all("button", class_="cuesLoginButton")] == ["Login", "Reset"]


def test_everything_a_browser_sends_is_taken(web):
    """The hidden button that Enter presses sends its name too."""
    first = next(b for b in read(web.browser.get("/")).root.all("button") if "name" in b.attrs and b.attrs["name"] != "go")
    _method, address, sent = read(web.browser.get("/")).form("login")
    assert address == f"{SITE}/" and sorted(name for name, _value in sent) == ["app", "password", "username"]
    answer = web.browser.post("/", headers=ORIGIN, data={
        **dict(sent), "username": END_USER, "password": END_PASSWORD, first.attrs["name"]: first.attrs["value"]})
    assert answer.status_code == 303 and answer.headers["location"] == BASE + "/about"


@pytest.mark.parametrize("app, url", [("cisco-pdm", "/pdm/about"), ("cisco-clm", "/clm/ui/about"),
                                      ("cisco-apps", "/cisco-apps/about")])
def test_login_opens_the_application_chosen(web, app, url):
    response = web.login(app=app)
    assert response.status_code == 303 and response.headers["location"] == SITE + url
    cookies = response.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith(COOKIE + "="))
    assert "Secure" in session and "HttpOnly" in session and "SameSite=strict" in session and "Path=/;" in session
    assert len(cookies) == 1
    # Logged in: the server's address opens Cisco Apps Administration, or the application asked for.
    assert web.browser.get("/").headers["location"] == SITE + "/cisco-apps/about"
    assert web.browser.get("/?app=cisco-clm").headers["location"] == SITE + "/clm/ui/about"
    assert web.browser.get("/cisco-apps/about").status_code == 200


def test_the_servers_address_always_chooses_cisco_apps(web):
    """Whatever was opened before, and whatever an older version remembered in the browser."""
    web.login(app="cisco-clm")
    web.post("/cisco-apps/logout")
    web.browser.cookies.set("__Host-cisco-apps-last", "cisco-clm")
    assert selected(web.browser.get("/")) == "cisco-apps"


def test_go_shows_the_applications_login_page_and_sends_nothing_to_cucm(web):
    for app, location in (("cisco-clm", "/?app=cisco-clm"), ("cisco-old", "/old/")):
        response = web.login(app=app, go="1")
        assert response.status_code == 303 and response.headers["location"] == SITE + location
    cucm = web.login(app="ccmadmin", go="1")
    assert cucm.headers["location"] == f"https://{PUBLISHER}:8443/ccmadmin/"
    # An application with its own login page never gets a login here.
    assert web.login(app="cisco-old").headers["location"] == SITE + "/old/"
    assert web.cucm.sent() == [] and COOKIE not in web.browser.cookies


def test_plain_http_and_other_sites_are_refused(web):
    assert web.browser.get("/", headers={"X-Cisco-Apps-Https": ""}).status_code == 403
    refused = web.browser.post("/", data={"username": END_USER, "password": END_PASSWORD}, headers={"Origin": "https://x.test"})
    assert refused.status_code == 403
    assert web.browser.post("/", data={"username": END_USER, "password": END_PASSWORD}).status_code == 403
    assert web.cucm.sent() == []


def test_each_kind_of_account_has_its_own_check_once(web):
    assert web.login(APP_USER, APP_PASSWORD).status_code == 303
    assert web.cucm.sent() == [("axl", "getCCMVersion", APP_USER, PUBLISHER)]
    web.cucm.requests.clear()
    assert web.login(END_USER.upper(), END_PASSWORD).status_code == 303  # sent in CUCM's spelling
    assert web.cucm.sent() == [("uds", "user", END_USER, PUBLISHER)]


def test_a_name_that_is_not_an_administrator_never_reaches_cucm_and_answers_alike(web):
    web.cucm.ends["clerk"] = "Clerk-Pa55word!"
    wrong = web.login(END_USER, "wrong")
    web.cucm.requests.clear()
    web.state._admins_tried_at = asyncio.run(_now())  # read a moment ago: not read again
    other = web.login("clerk", "Clerk-Pa55word!")
    assert other.status_code == wrong.status_code == 401
    assert said(other) == [("error", "Wrong username or password, or account not authorized.")]
    # Both fields are marked, never which one is wrong; the name typed is shown again, the password never.
    for page, typed in ((wrong, END_USER), (other, "clerk")):
        name, password = (read(page).root.first("input", id=field) for field in ("username", "password"))
        assert name.attrs["aria-invalid"] == password.attrs["aria-invalid"] == "true"
        assert name.attrs["value"] == typed and "value" not in password.attrs
    assert other.text.replace("clerk", END_USER) == wrong.text
    assert web.cucm.sent() == [] and len(web.slept) == 2


async def _now():
    return time.monotonic()


def test_someone_just_added_in_cucm_need_not_wait(web):
    web.cucm.ends["newbie"], web.cucm.names["newbie"] = "New-Pa55word!", "New Bie"
    web.cucm.members[SUPER].append("newbie")
    web.state._admins_tried_at = -float("inf")
    assert web.login("newbie", "New-Pa55word!").status_code == 303


def test_failures_stop_before_cucms_lockout_for_all_the_applications_together(web):
    for app in ("cisco-pdm", "cisco-clm", "cisco-apps"):
        assert web.login(END_USER, "wrong", app=app).status_code == 401
    assert sessions.USER_FAILURES == 3
    blocked = web.login()  # even the right password: CUCM is not asked
    assert blocked.status_code == 429 and said(blocked)[0][0] == "error" and "Try again in 30 minutes" in said(blocked)[0][1]
    assert "aria-invalid" not in blocked.text  # nobody said that they are wrong
    assert len(web.cucm.sent("uds")) == 3


def test_the_axl_accounts_own_logins_get_fewer_tries(web):
    web.cucm.members[SUPER].append(API_USER)
    asyncio.run(web.read_admins())
    for _ in range(sessions.API_USER_FAILURES):
        assert web.login(API_USER, "wrong").status_code == 401
    assert web.login(API_USER, API_PASSWORD).status_code == 429


def test_the_streaks_survive_a_restart(web):
    for _ in range(3):
        web.login(END_USER, "wrong")
    web.login("typed-in-the-wrong-field", "x")
    assert [(u, c) for u, c, _ in web.store.login_failures(0)] == [(END_USER, 3)]  # never a name only typed
    again = AdminViews(web.state)
    assert again.throttle.wait(END_USER, "192.0.2.99") > 0


def test_an_unreachable_cucm_is_not_a_failure_but_a_timeout_is(web):
    web.cucm.fail["uds"] = httpx.ConnectError("no route")
    assert web.login().status_code == 503
    assert web.store.login_failures(0) == []
    web.cucm.fail["uds"] = httpx.ReadTimeout("slow")
    assert web.login().status_code == 503
    assert [c for _u, c, _t in web.store.login_failures(0)] == [1]


def test_passwords_and_typed_names_are_never_logged_or_shown(web, caplog):
    caplog.set_level("DEBUG", logger="ciscoapps")
    pages = [web.login(END_USER, "Typed-Wr0ng!"), web.login("Pa55word-in-the-name", "Typed-Wr0ng!"), web.login()]
    for secret in (*SECRETS, "Typed-Wr0ng!", "Pa55word-in-the-name"):
        assert secret not in caplog.text
        assert all(secret not in p.text for p in pages) or secret == "Pa55word-in-the-name"


def test_removed_in_cucm_ends_the_session_everywhere(web):
    web.login()
    web.cucm.members = {SUPER: [APP_USER]}
    asyncio.run(web.read_admins())
    gone = web.browser.get("/cisco-apps/about")
    assert gone.status_code == 303 and gone.headers["location"] == SITE + "/?app=cisco-apps&ended=1"
    assert "no longer an administrator" in web.browser.get("/?app=cisco-apps&ended=1").text
    assert not web.state.sessions._sessions


def test_nobody_is_let_in_when_the_list_is_too_old(web, monkeypatch):
    web.login()
    web.cucm.fail["axl"] = 500
    monkeypatch.setattr("ciscoapps.server.ADMIN_MAX_AGE", -1)
    assert admins_module.ADMIN_MAX_AGE == 15 * 60
    page = web.browser.get("/cisco-apps/about")
    assert page.status_code == 503 and "15 minutes" in page.text
    assert len(web.state.sessions._sessions) == 1  # kept: CUCM may answer again
    assert web.login(browser=web.new_browser("192.0.2.77")).status_code == 503
    assert web.cucm.sent("uds") == [("uds", "user", END_USER, PUBLISHER)]  # the first login's only
    assert web.post("/cisco-apps/logout").status_code == 303  # logging out always works


def test_logout_needs_the_token_and_ends_the_session(web):
    web.login()
    assert web.browser.post("/cisco-apps/logout", data={"csrf": "x"}, headers=ORIGIN).status_code == 403
    out = web.post("/cisco-apps/logout")
    assert out.headers["location"] == SITE + "/?app=cisco-apps" and "clear-site-data" not in out.headers
    assert not web.state.sessions._sessions


def test_an_expired_session_says_so(web):
    web.login()
    web.session.seen -= sessions.IDLE_SECONDS + 1
    web.views._started -= sessions.IDLE_SECONDS + 1  # else it was lost by a restart (test_software_pages.py)
    late = web.browser.get("/cisco-apps/about")
    assert late.headers["location"] == SITE + "/?app=cisco-apps&expired=1"
    assert "Your session has expired" in web.browser.get("/?app=cisco-apps&expired=1").text
    # The page's own refresh never counts as activity.
    web.login()
    web.session.seen -= 100
    used = web.session.seen
    waiting = web.browser.get("/?app=cisco-apps&expired=1")
    assert waiting.status_code == 200 and 'http-equiv="refresh"' in waiting.text and web.session.seen == used


def test_the_inactivity_box_asks_and_extends(web):
    web.login()
    page = web.browser.get("/cisco-apps/about").text
    assert f'data-session="{BASE}/session"' in page and f'data-login="{SITE}/?app=cisco-apps"' in page
    assert f'data-expired="{SITE}/?app=cisco-apps&amp;expired=1"' in page
    web.session.seen -= 1000
    left = web.browser.get("/cisco-apps/session").json()
    assert 798 <= left["idle_left"] <= 800
    token = {**ORIGIN, "X-CSRF-Token": web.session.csrf}
    assert web.browser.post("/cisco-apps/session/keepalive", headers=ORIGIN).status_code == 403
    assert web.browser.post("/cisco-apps/session/keepalive", headers=token).json()["idle_left"] >= 1799
    assert web.browser.get("/cisco-apps/session", headers={"X-CSRF-Token": "old"}).status_code == 409
    web.state.sessions._sessions.clear()
    assert web.browser.get("/cisco-apps/session").json() == {"login": SITE + "/?app=cisco-apps&expired=1"}


def test_go_has_fixed_targets(web):
    web.login()
    for target, location in (("cisco-pdm", SITE + "/pdm/about"), ("cisco-old", SITE + "/old/"),
                             ("ccmadmin", f"https://{PUBLISHER}:8443/ccmadmin/"), ("admins", BASE + "/admins"),
                             ("settings_cucm", BASE + "/settings/cucm"), ("https://x.test", BASE + "/about"),
                             ("", BASE + "/about")):
        assert web.browser.get("/cisco-apps/go", params={"to": target}).headers["location"] == location


def test_the_previous_login_is_told(web):
    web.login()
    assert "has no earlier login" in web.browser.get("/cisco-apps/about").text
    web.post("/cisco-apps/logout")
    web.login()
    assert re.search(r"User bjones last logged in to this server on \w+day, .*, from 192\.0\.2\.10 using HTTPS",
                     web.browser.get("/cisco-apps/about").text)


def test_own_errors_carry_the_security_headers(web):
    for response in (web.browser.get("/cisco-apps/nothing"), web.browser.put("/cisco-apps/about")):
        assert response.status_code in (404, 405) and "content-security-policy" in response.headers


def test_the_origin_is_normalized():
    assert public_origin("https://SVC.example.test:443/x") == "https://svc.example.test"
    assert public_origin("https://svc.example.test:8443") == "https://svc.example.test:8443"


def test_a_monitoring_check_gets_the_login_page(web):
    head = web.browser.head("/")
    assert head.status_code == 200 and head.text == ""


def test_the_texts_are_short_and_the_same_for_every_application(web):
    """Under the login's fields: what the application is, in one sentence (also on its About page), then the same lines for
    all. The online help says the rest."""
    web.installed.presets = Path(__file__).resolve().parents[1] / "share" / "products"
    keys = [path.stem for path in sorted(web.installed.presets.glob("*.toml"))]
    assert len(keys) >= 5
    write_products(web.installed.folder, {key: "shared_login = true\n" for key in keys})
    web.clock[0] += 60
    others = set()
    for key in ("cisco-apps", *keys):
        page = web.browser.get(f"/?app={key}")
        assert selected(page) == key
        texts = [p.text for p in read(page).root.first(class_="home-notice").all("p")]
        name = "Cisco Apps" if key == "cisco-apps" else "Cisco " + key.removeprefix("cisco-").upper()
        assert texts[0].startswith(name + " ") and texts[0].endswith(".") and texts[0].count(". ") == 0
        assert len(texts[0]) < 120 and len(texts) == 3
        others.add(tuple(texts[1:]))
    assert len(others) == 1 and others.pop()[-1] == "Not a Cisco product. The Cisco images come from the CUCM publisher."
