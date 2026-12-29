"""The users who are not administrators: System > User Access, their login, and what they can never open."""

import asyncio
import logging
import re
from dataclasses import replace

import httpx
import pytest
from starlette.routing import Route
from starlette.testclient import TestClient
from voiceapps_client import ADMINISTRATOR, COOKIE, USER, LoginNeeded, Unavailable, VoiceApps, texts
from voiceapps_client.reading import read

from tests.fakes import (
    API_USER,
    APP_USER,
    BASE,
    END_USER,
    HTTPS,
    ORIGIN,
    OTHER_GROUP,
    PUBLISHER,
    SITE,
    SUPER,
    text_of,
    write_products,
)
from tests.test_setup import command, set_up  # noqa: F401 - command is a fixture
from voiceapps.cucm import soap
from voiceapps.cucm.admins import load_users
from voiceapps.cucm.axl import AxlClient
from voiceapps.private import Private
from voiceapps.products import ProductError, read_product
from voiceapps.web.views import LOGIN_REFUSED, LOGIN_USERS_DOWN, NOTHING_OPEN

ACCESS, USERS = f"{BASE}/settings/access".removeprefix(SITE), f"{BASE}/settings/users".removeprefix(SITE)
GROUP = "Phone Users"
ANNE, ANNES = "asmith", "Anne-Pa55word!"
XYZ = 'name = "XYZ Administration"\nurl = "/xyz/about"\norder = 15\nshared_login = true\nusers = true\n'
ABC = 'name = "ABC Administration"\nurl = "/abc/about"\norder = 40\nshared_login = true\nusers = true\n'


def with_anne(cucm):
    cucm.ends[ANNE], cucm.names[ANNE] = ANNES, "Anne Smith"
    cucm.members[GROUP] = [ANNE, END_USER, APP_USER]  # an application user of the group is no user


def install(web, products):
    write_products(web.installed.folder, products)
    web.clock[0] += 60  # the product files are read again


def save(web, path, **typed):
    return read(web.browser.get(path)).press(web.browser, "Save", headers=ORIGIN, **typed)


def store(web, **values):
    web.store.set_settings({f"web.{key}": value for key, value in values.items()}, by="test")
    asyncio.run(web.state.apply())
    asyncio.run(web.state._read_once())


@pytest.fixture
def users(web):
    """Anne Smith is a user, and XYZ Administration is open to users."""
    with_anne(web.cucm)
    install(web, {"voice-xyz": XYZ})
    store(web, user_groups=[GROUP], user_apps=["voice-xyz"])
    web.cucm.requests.clear()
    return web


def anne(web, app="voice-xyz", password=ANNES, **more):
    return web.login(ANNE, password, app=app, **more)


def library(web, key="voice-xyz") -> VoiceApps:
    return VoiceApps(key, transport=httpx.ASGITransport(app=Private(web.state, key).app()))


# ----- who becomes an administrator is asked first ----------------------------------------------------------------


def test_new_administrators_are_shown_before_they_are_saved(web):
    with_anne(web.cucm)
    web.login()
    asked = save(web, ACCESS, web_admin_groups=f"{SUPER}\n{GROUP}")
    assert asked.status_code == 200 and web.state.cfg.web.admin_groups == (SUPER,)
    assert asked.status == [("warning", "With these settings, 1 account becomes an administrator, with every right in every "
                                        "application: asmith. Check the list below; to save anyway, click Save again.")]
    assert ANNE in asked.groups["Accounts That Will Be Able to Log In"].text
    # Meanwhile, somebody else is added to the group in CUCM: it is another list, shown again.
    web.cucm.ends["mallory"], web.cucm.names["mallory"] = "x", "Mallory"
    web.cucm.members[GROUP].append("mallory")
    again = asked.press(web.browser, "Save", headers=ORIGIN)
    assert again.status_code == 200 and "2 accounts become administrators" in again.status[0][1]
    assert "asmith, mallory" in again.status[0][1] and web.state.cfg.web.admin_groups == (SUPER,)
    assert again.press(web.browser, "Save", headers=ORIGIN).status_code == 303
    assert web.state.cfg.web.admin_groups == (SUPER, GROUP) and web.state.find("mallory").role == ADMINISTRATOR


def test_a_confirmation_is_worth_nothing_for_other_settings(web):
    with_anne(web.cucm)
    web.login()
    asked = save(web, ACCESS, web_admin_groups=f"{SUPER}\n{GROUP}")
    web.cucm.ends["mallory"], web.cucm.names["mallory"] = "x", "Mallory"
    web.cucm.members["Another Group"] = ["mallory"]
    other = asked.press(web.browser, "Save", headers=ORIGIN, web_admin_groups=f"{SUPER}\nAnother Group")
    assert other.status_code == 200 and "becomes an administrator" in other.status[0][1] and "mallory" in other.status[0][1]
    assert web.state.cfg.web.admin_groups == (SUPER,)
    fields = dict(read(web.browser.get(ACCESS)).form()[2])
    forged = web.browser.post(ACCESS + "/save", headers=ORIGIN, data={
        **fields, "web-admin-groups": f"{SUPER}\n{GROUP}", "confirmed": "1", "confirm_lockout": "1"})
    assert forged.status_code == 200 and web.state.find(ANNE) is None


def test_many_new_administrators_are_counted_and_the_list_has_them_all(web):
    with_anne(web.cucm)
    names = [f"user{i:02}" for i in range(25)]
    for name in names:
        web.cucm.ends[name], web.cucm.names[name] = "x", name.title()
    web.cucm.members[GROUP] = names
    web.login()
    asked = save(web, ACCESS, web_admin_groups=f"{SUPER}\n{GROUP}")
    assert "25 accounts become administrators" in asked.status[0][1] and "user09 and 15 more." in asked.status[0][1]
    assert all(name in asked.groups["Accounts That Will Be Able to Log In"].text for name in names)


def test_what_makes_nobody_an_administrator_is_saved_at_once(web):
    web.login()
    assert save(web, ACCESS, web_admin_refresh_seconds="300").status_code == 303
    assert save(web, ACCESS, web_admin_users=END_USER).status_code == 303  # is one already
    assert save(web, ACCESS, web_admin_groups=f"{SUPER}\n{OTHER_GROUP}").status_code == 303


# ----- the page -----------------------------------------------------------------------------------------------------


def test_nobody_is_a_user_until_a_group_is_set(web):
    with_anne(web.cucm)
    web.login()
    page = read(web.browser.get(USERS))
    assert page.title == "User Access" and page.toolbar == page.bottom == ["Save"]
    assert page.values["User Groups"] == "" and "None: only administrators can log in." in page.groups["Users"].text
    apps = page.groups["Applications Open to Users"].text
    assert "None to choose" in apps and "PDM Administration, CLM Administration, Voice Apps Administration" in apps
    assert "Old Administration" not in apps  # it has its own login: nothing here decides about it
    assert not page.root.all("input", type="checkbox")
    asyncio.run(web.state._read_once())
    assert web.state.users is None and not any("dirgroupmap" in str(r) and GROUP in str(r) for r in web.cucm.requests)
    refused = anne(web, "voice-pdm", browser=web.new_browser("192.0.2.40"))
    assert refused.status_code == 401 and not web.cucm.sent("uds", ANNE)


def test_the_groups_and_the_boxes_are_saved_as_the_page_shows_them(web):
    with_anne(web.cucm)
    install(web, {"voice-xyz": XYZ, "voice-abc": ABC})
    web.login()
    page = read(web.browser.get(USERS))
    boxes = {box.attrs["value"]: "checked" in box.attrs for box in page.root.all("input", type="checkbox")}
    assert boxes == {"voice-xyz": False, "voice-abc": False}
    assert save(web, USERS, web_user_groups=GROUP, web_user_apps=["voice-xyz"]).status_code == 303
    assert web.state.cfg.web.user_groups == (GROUP,) and web.state.cfg.web.user_apps == ("voice-xyz",)
    assert [a.userid for a in web.state.users] == [ANNE, END_USER] and web.state.find(ANNE).role == USER  # at once
    page = read(web.browser.get(USERS))
    assert "2 active end users are in these groups" in page.groups["Users"].text
    boxes = {box.attrs["value"]: "checked" in box.attrs for box in page.root.all("input", type="checkbox")}
    assert boxes == {"voice-xyz": True, "voice-abc": False}


def test_a_group_that_cucm_does_not_have_is_refused(web):
    with_anne(web.cucm)
    web.login()
    page = save(web, USERS, web_user_groups=f"{GROUP}\nPhone User")
    assert page.status_code == 400 and list(page.problems) == ["web-user-groups"]
    assert "CUCM has no access control group “Phone User”." in page.problems["web-user-groups"]
    assert web.state.cfg.web.user_groups == () and page.values["User Groups"] == f"{GROUP}\nPhone User"
    assert "Members" not in page.groups["Users"].text  # a number would be of other groups than those shown
    web.cucm.members["Empty Group"] = []
    assert save(web, USERS, web_user_groups="Empty Group").status_code == 303  # its members may come later
    assert "0 active end users" in read(web.browser.get(USERS)).groups["Users"].text


def test_rights_are_taken_away_without_cucm(users):
    users.login()
    users.cucm.fail["axl"] = 500
    assert save(users, USERS, web_user_groups=OTHER_GROUP).status_code == 400  # a new group must be read
    assert users.state.cfg.web.user_groups == (GROUP,)
    assert save(users, USERS, web_user_apps=[]).status_code == 303 and users.state.cfg.web.user_apps == ()
    assert save(users, USERS, web_user_groups="").status_code == 303
    assert users.state.users is None and users.state.find(ANNE) is None and not users.state.users_unknown


def test_an_application_installed_meanwhile_is_not_taken_as_left_empty(users):
    users.login()
    page = read(users.browser.get(USERS))
    install(users, {"voice-abc": ABC})
    late = page.press(users.browser, "Save", headers=ORIGIN, web_user_apps=[])
    assert late.status_code == 409 and users.state.cfg.web.user_apps == ("voice-xyz",)


def test_the_page_has_no_values_to_set_to_default(users):
    users.login()
    page = read(users.browser.get(USERS))
    assert "Set to Default" not in page.root.text
    _action, _method, fields = page.form()
    asked = users.browser.post(USERS + "/save", headers=ORIGIN, data={**dict(fields), "action": "defaults"})
    assert asked.status_code == 303 and users.state.cfg.web.user_groups == (GROUP,)  # a Save that changes nothing


def test_an_application_that_cannot_be_offered_now_stays_ticked(users):
    """A Save of the groups is not taken as a box emptied, for an application whose installation went wrong."""
    install(users, {"voice-abc": ABC})
    store(users, user_apps=["voice-abc", "voice-xyz"])
    users.login()
    install(users, {"voice-abc": "not a product file"})
    note = ("warning", "voice-abc is open to users, but its product file cannot be used now: nobody can open it. It stays "
                       "ticked.")
    page = read(users.browser.get(USERS))
    assert note in page.status and "ABC" not in page.groups["Applications Open to Users"].text
    page.press(users.browser, "Save", headers=ORIGIN)
    assert ("info", texts.NO_CHANGE) in read(users.browser.get(USERS)).status
    assert save(users, USERS, web_user_groups=OTHER_GROUP).status_code == 303
    assert users.state.cfg.web.user_apps == ("voice-abc", "voice-xyz")
    assert save(users, USERS, web_user_apps=[]).status_code == 303 and users.state.cfg.web.user_apps == ("voice-abc",)
    # A version without pages for users: the page names it among the others.
    install(users, {"voice-abc": ABC.replace("users = true", "users = false")})
    page = read(users.browser.get(USERS))
    assert note not in page.status and "ABC Administration" in page.groups["Applications Open to Users"].text
    assert save(users, USERS, web_user_apps=["voice-xyz"]).status_code == 303
    assert users.state.cfg.web.user_apps == ("voice-abc", "voice-xyz")
    # One that is gone is a new one the next time: closed.
    (users.installed.folder / "voice-abc.toml").unlink()
    install(users, {})
    assert note not in read(users.browser.get(USERS)).status
    assert save(users, USERS, web_user_groups=GROUP).status_code == 303
    assert users.state.cfg.web.user_apps == ("voice-xyz",)


def test_what_the_page_does_not_offer_cannot_be_opened(users):
    users.login()
    for key in ("voice-pdm", "voice-apps", "voice-old", "x"):
        page = read(users.browser.get(USERS))
        action, _method, fields = page.form()
        users.browser.post(USERS + "/save", headers=ORIGIN, data={**dict(fields), "web-user-apps": ["voice-xyz", key]})
        assert users.state.cfg.web.user_apps == ("voice-xyz",)
    # Even written in the database, an application without pages for users stays closed.
    store(users, user_apps=["voice-pdm", "voice-apps", "voice-old", "voice-xyz"])
    browser = users.new_browser("192.0.2.40")
    assert anne(users, "voice-pdm", browser=browser).headers["location"] == f"{SITE}/xyz/about"
    with pytest.raises(Unavailable, match="Your account may not use PDM Administration") as refused:
        asyncio.run(library(users, "voice-pdm").session(browser.cookies[COOKIE]))
    assert [app.key for app in refused.value.apps] == ["voice-xyz"]  # the menu of the page that says so


# ----- the login ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("asked", ["voice-xyz", "voice-apps", "voice-pdm", "nothing"])
def test_a_user_enters_the_application_that_is_open(users, asked):
    entered = anne(users, asked)
    assert entered.status_code == 303 and entered.headers["location"] == f"{SITE}/xyz/about"
    assert users.cucm.sent() == [("uds", "user", ANNE, PUBLISHER)] and users.session.role == USER
    # The login page, opened again with this session, goes there too.
    assert users.browser.get(f"/?app={asked}").headers["location"] == f"{SITE}/xyz/about"
    assert users.browser.get("/").headers["location"] == f"{SITE}/xyz/about"


def test_a_user_of_two_applications_enters_the_one_asked_for(users):
    install(users, {"voice-abc": ABC})
    store(users, user_apps=["voice-abc", "voice-xyz"])
    assert anne(users, "voice-abc").headers["location"] == f"{SITE}/abc/about"
    session = asyncio.run(library(users, "voice-abc").session(users.cookie))
    assert [app.key for app in session.apps] == ["voice-xyz", "voice-abc"]
    assert anne(users, "voice-apps", browser=users.new_browser()).headers["location"] == f"{SITE}/xyz/about"


def test_an_administrator_who_removes_themselves_goes_on_as_a_user(users):
    users.login()
    asked = save(users, ACCESS, web_admin_groups="", web_admin_users=APP_USER)
    assert "you lose Voice Apps Administration, and cannot come back to it by yourself." in asked.status[0][1]
    assert asked.press(users.browser, "Save", headers=ORIGIN).status_code == 303
    assert users.browser.get("/voice-apps/about").status_code == 403 and users.session.role == USER
    assert users.login(browser=users.new_browser()).headers["location"] == f"{SITE}/xyz/about"


def test_somebody_in_both_is_an_administrator(users):
    entered = users.login(app="voice-pdm")
    assert entered.headers["location"] == f"{SITE}/pdm/about" and users.session.role == ADMINISTRATOR


def test_without_an_open_application_there_is_no_session(users):
    store(users, user_apps=[])
    page = anne(users)
    assert page.status_code == 403 and NOTHING_OPEN in text_of(page) and not users.state.sessions._sessions
    assert "set-cookie" not in page.headers
    # One closed while a session goes on: the login page says so, and ends it.
    store(users, user_apps=["voice-xyz"])
    anne(users)
    store(users, user_apps=[])
    page = users.browser.get("/")
    assert page.status_code == 200 and NOTHING_OPEN in text_of(page) and not users.state.sessions._sessions
    assert users.browser.cookies.get(COOKIE) is None


def refusal(web, user, password, address):
    """What the login page answers, without what was typed and what changes at each page."""
    page = web.login(user, password, app="voice-xyz", browser=web.new_browser(address))
    return page.status_code, text_of(page).replace(user, "")


def test_the_refusals_do_not_tell_who_is_a_user(users):
    answers = [refusal(users, name, "Wr0ng!", f"192.0.2.{i}") for i, name in enumerate((ANNE, END_USER, "nobody"), 50)]
    assert answers[0] == answers[1] == answers[2] and answers[0][0] == 401 and LOGIN_REFUSED in answers[0][1]
    assert [r[2] for r in users.cucm.sent("uds")] == [ANNE, END_USER]  # nothing is sent for the unknown one


def test_a_refusal_is_sent_before_the_failure_is_stored(users, monkeypatch):
    """The time to write it would tell that the account is in a list: nothing is written for the others."""
    events, record = [], users.store.record_login_failure
    monkeypatch.setattr(users.store, "record_login_failure", lambda *a: (events.append(f"stored {a[0]}"), record(*a)))

    async def watched(scope, receive, send):
        async def sent(message):
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                events.append("answered")
        await users.app(scope, receive, sent)

    browser = TestClient(watched, base_url=SITE, headers={**HTTPS, "X-Forwarded-For": "192.0.2.40"}, follow_redirects=False)
    for name in (ANNE, END_USER, "nobody"):
        assert users.login(name, "Wr0ng!", browser=browser).status_code == 401
    assert events == ["answered", f"stored {ANNE}", "answered", f"stored {END_USER}", "answered"]


def test_a_users_wrong_passwords_are_counted_like_an_administrators(users):
    codes = [anne(users, password="Wr0ng!", browser=users.new_browser(f"192.0.2.{i}")).status_code for i in range(60, 64)]
    assert codes == [401, 401, 401, 429] and len(users.cucm.sent("uds", ANNE)) == 3


def test_an_application_user_of_the_group_is_no_user(users):
    users.cucm.apps["robot"] = "Rob0t!"
    users.cucm.members[GROUP].append("robot")
    asyncio.run(users.state._read_once())
    assert users.state.find("robot") is None
    assert users.login("robot", "Rob0t!", app="voice-xyz").status_code == 401 and not users.cucm.sent("axl", "robot")


# ----- CUCM does not answer for the users ---------------------------------------------------------------------------


def age(web, *, users_only):
    """More than 15 minutes pass without a reading, of the users or of both."""
    for one in [web.state.users] if users_only else [web.state.users, web.state.admins]:
        object.__setattr__(one, "loaded_at", one.loaded_at - 16 * 60)


def test_the_administrators_go_on_when_only_the_users_cannot_be_read(users, monkeypatch, caplog):
    browser = users.new_browser("192.0.2.40")
    anne(users, browser=browser)

    async def refuses(axl, groups):
        raise soap.CucmRateLimited("throttled")

    monkeypatch.setattr("voiceapps.server.load_users", refuses)
    asyncio.run(users.state._read_once())
    assert users.state.problem is None and users.state.users_problem == "throttled"
    assert "users: reading CUCM failed: throttled" in caplog.text
    asyncio.run(library(users).session(browser.cookies[COOKIE]))  # the last list read, for 15 minutes
    age(users, users_only=True)
    with pytest.raises(Unavailable, match="rights cannot be checked"):
        asyncio.run(library(users).session(browser.cookies[COOKIE]))
    assert users.login().status_code == 303 and users.session_of(END_USER).role == ADMINISTRATOR
    page = read(users.browser.get(USERS))
    assert page.status[0] == ("warning", "The users could not be read from CUCM (throttled). Nobody but the administrators "
                                         "can log in for now.")
    health = users.state.health()
    assert health["ready"] and health["users' reading"] == "throttled"
    # The refusals are the same for all, or they would tell who is an administrator.
    answers = [refusal(users, name, "Wr0ng!", f"192.0.2.{i}") for i, name in enumerate((ANNE, END_USER, "nobody"), 50)]
    assert answers[0] == answers[1] == answers[2] and f"{LOGIN_REFUSED} {LOGIN_USERS_DOWN}" in answers[0][1]


def test_the_tries_of_the_users_who_could_not_be_read_are_given_back(users):
    """Their password may have been the right one. The other names stay blocked: it tells nothing of them."""
    office = users.new_browser("192.0.2.70")
    assert anne(users, password="Wr0ng!", browser=office).status_code == 401  # counted by CUCM too: kept
    saved, users.state.users = users.state.users, None  # as at the start of the service
    assert [anne(users, browser=office).status_code for _ in range(3)] == [401, 401, 429]
    names = ["nobody", "nobody", "nobody", "mlopez", "mlopez", "mlopez", "smith", "smith", "smith"]
    assert {users.login(name, "x", browser=office).status_code for name in names} == {401}
    assert [users.login("nobody", "x", browser=office).status_code, users.login(browser=office).status_code] == [429, 303]
    users.state.users = saved
    assert users.login(browser=office).status_code == 303
    assert users.login("nobody", "x", browser=users.new_browser("192.0.2.71")).status_code == 429
    codes = [anne(users, password="Wr0ng!", browser=users.new_browser(f"192.0.2.{i}")).status_code for i in (72, 73, 74)]
    assert codes == [401, 401, 429]  # the third with CUCM: the first one was not forgotten


def test_the_failures_that_cucm_counted_are_never_given_back(users):
    """A user made an administrator meanwhile: CUCM, which locks an account after 5, gets 3 wrong passwords at most."""
    saved, users.state.users = users.state.users, None
    assert anne(users).status_code == 401 and not users.cucm.sent("uds", ANNE)
    users.cucm.members[SUPER].append(ANNE)
    asyncio.run(users.read_admins())

    def wrong(address):
        return anne(users, password="Wr0ng!", browser=users.new_browser(address)).status_code

    assert [wrong(f"192.0.2.{i}") for i in (80, 81, 82)] == [401, 401, 429]
    users.state.users = saved
    assert [wrong(f"192.0.2.{i}") for i in (83, 84)] == [429, 429] and len(users.cucm.sent("uds", ANNE)) == 2


def test_the_tries_are_given_back_with_the_next_list_there_is(users):
    """The administrator empties User Groups meanwhile, then puts them back."""
    saved, users.state.users = users.state.users, None
    assert [anne(users).status_code for _ in range(4)] == [401, 401, 401, 429]
    cfg = users.state.cfg
    users.state.cfg = replace(cfg, web=replace(cfg.web, user_groups=()))
    users.login("somebody", "x", browser=users.new_browser("192.0.2.40"))
    users.state.cfg, users.state.users = cfg, saved
    assert anne(users).status_code == 303


def test_an_administrators_failures_count_while_the_users_cannot_be_read(users):
    users.state.users = None
    codes = [users.login(password="Wr0ng!", browser=users.new_browser(f"192.0.2.{i}")).status_code for i in range(60, 64)]
    assert codes == [401, 401, 401, 429] and len(users.cucm.sent("uds", END_USER)) == 3
    asyncio.run(users.state._read_once())
    assert users.login(browser=users.new_browser("192.0.2.65")).status_code == 429


def test_the_users_trouble_ends_with_the_next_good_reading(users, monkeypatch):
    async def refuses(axl, groups):
        raise soap.CucmRateLimited("throttled")

    with monkeypatch.context() as patch:
        patch.setattr("voiceapps.server.load_users", refuses)
        asyncio.run(users.state._read_once())
    users.login()
    assert ("warning", "The users could not be read from CUCM (throttled). The last list read stays in use for 15 "
                       "minutes.") in read(users.browser.get(USERS)).status
    asyncio.run(users.state._read_once())
    assert users.state.health()["users' reading"] == "ok"
    assert not [one for one in read(users.browser.get(USERS)).status if one[0] == "warning"]
    users.cucm.fail["axl"] = 500  # the users are not even asked for
    asyncio.run(users.state._read_once())
    assert "500" in users.state.health()["users' reading"]


def test_nobody_enters_when_the_administrators_cannot_be_read(users):
    anne(users)
    age(users, users_only=False)
    users.cucm.fail["axl"] = 500
    assert anne(users, browser=users.new_browser("192.0.2.40")).status_code == 503
    assert users.browser.get("/voice-apps/about").status_code == 503
    with pytest.raises(Unavailable):
        asyncio.run(library(users).session(users.cookie))


def test_the_name_of_the_axl_account_is_for_administrators_only(users, monkeypatch):
    anne(users)
    monkeypatch.setattr(users.state, "cucm_retry_at", lambda: 1_800_000_000)
    age(users, users_only=False)
    page = users.browser.get("/voice-apps/about")
    login = anne(users, browser=users.new_browser("192.0.2.40"))
    for one in (page, login):
        assert one.status_code == 503 and API_USER not in one.text and "setup-code" not in one.text
        assert "CUCM refuses Voice Apps' own account; next try at" in text_of(one)


# ----- what a user can never open -----------------------------------------------------------------------------------


# The login page, Logout, how long one's own session lasts, the scripts and the style; the setup asks for its own code.
OPEN_TO_ALL = {"/", "/voice-apps/logout", "/voice-apps/session", "/voice-apps/idle.js", "/voice-apps/voiceapps.css",
               "/voice-apps/voiceapps.js", "/voice-apps/setup"}


def test_no_page_of_voice_apps_opens_for_a_user(users):
    """Every route there is: one added later is tried too."""
    anne(users)
    session, tried = users.session, 0
    for route in users.views.routes():
        assert isinstance(route, Route)
        if route.path in OPEN_TO_ALL or route.path.startswith("/voice-apps/setup/"):  # with its own code, or for anybody
            continue
        path = re.sub(r"\{(\w+)(:\w+)?\}", "x", route.path)
        for method in sorted(route.methods - {"HEAD"}):
            data = {"csrf": session.csrf, "form": session.new_form()} if method == "POST" else None
            answer = users.browser.request(method, path, data=data, headers={
                **ORIGIN, "X-CSRF-Token": session.csrf, "Accept": "text/html"})
            tried += 1
            assert answer.status_code in (303, 403), (method, path, answer.status_code)
            if answer.status_code == 303:  # to a page that is one of the others
                there = {"/voice-apps/help": f"{BASE}/help/"}.get(path, f"{BASE}/about")
                assert path in ("/voice-apps", "/voice-apps/", "/voice-apps/go", "/voice-apps/help"), path
                assert answer.headers["location"] == there
            elif path == "/voice-apps/session/keepalive":  # a script of an open page asks it: a line, no page
                assert answer.text == f"Your account may not use Voice Apps Administration. Your applications are at {SITE}/."
            else:
                page = read(answer)
                assert "Your account may not use Voice Apps Administration." in page.root.text, path
                assert page.link("click here") == f"{SITE}/" and not page.menus
    assert set(users.browser.get("/voice-apps/session").json()) == {"idle_left", "max_left"}
    for step in ("/cucm", "/admins", "/finish"):  # without the code, these lead to where it is asked
        assert users.browser.get(f"/voice-apps/setup{step}").headers["location"].startswith(f"{BASE}/setup")
    # Navigation's button, in their application.
    assert users.browser.get("/voice-apps/go?to=voice-xyz").headers["location"] == f"{SITE}/xyz/about"
    assert tried > 25 and list(users.state.sessions._sessions) == [session.id]
    assert users.post("/voice-apps/logout").status_code == 303 and not users.state.sessions._sessions


def test_the_refusal_page_offers_what_is_open(users):
    anne(users)
    page = users.browser.get("/voice-apps/about", headers={"Accept": "text/html"})
    assert page.status_code == 403 and re.findall(r'<option value="([^"]+)"', page.text) == ["voice-xyz"]
    assert read(page).link("click here") == f"{SITE}/"


def test_a_user_sees_only_the_open_applications(users):
    install(users, {"voice-abc": ABC})
    anne(users)
    session = asyncio.run(library(users).session(users.cookie))
    assert session.role == USER and not session.administrator and session.display_name == "Anne Smith"
    assert [(a.key, a.url) for a in session.apps] == [("voice-xyz", "/xyz/about")]
    for key in ("voice-abc", "voice-pdm", "voice-clm"):  # not ticked, or without pages for users
        with pytest.raises(Unavailable, match=re.escape(f"Your applications are at {SITE}/.")):
            asyncio.run(library(users, key).session(users.cookie))
    assert len(users.state.sessions._sessions) == 1  # the session goes on
    asyncio.run(library(users).session(users.cookie))


def test_an_application_that_does_not_know_the_roles_never_gets_a_user(users):
    """With a library of before level 12, everybody it is given is an administrator."""
    async def ask(body):
        transport = httpx.ASGITransport(app=Private(users.state, "voice-xyz").app())
        async with httpx.AsyncClient(transport=transport, base_url="http://voice-apps") as client:
            return await client.post("/session", json=body)

    anne(users)
    for more in ({}, {"roles": False}, {"roles": "yes"}, {"roles": 1}):
        refused = asyncio.run(ask({"cookie": users.cookie, "refresh": True, **more}))
        assert refused.status_code == 503 and "may not use XYZ Administration" in refused.json()["text"], more
    assert asyncio.run(ask({"cookie": users.cookie, "roles": True})).json()["role"] == USER
    admin = users.new_browser()
    users.login(browser=admin)
    assert asyncio.run(ask({"cookie": admin.cookies[COOKIE]})).json()["role"] == ADMINISTRATOR


def test_a_right_changes_at_the_next_click(users):
    apps = library(users)
    anne(users)
    session = asyncio.run(apps.session(users.cookie))
    users.cucm.members[SUPER].append(ANNE)
    asyncio.run(users.state._read_once())
    assert asyncio.run(apps.session(users.cookie)) is session and session.administrator
    assert users.browser.get("/voice-apps/about").status_code == 200
    users.cucm.members[SUPER].remove(ANNE)
    asyncio.run(users.state._read_once())
    assert asyncio.run(apps.session(users.cookie)).role == USER
    assert users.browser.get("/voice-apps/about").status_code == 403
    users.cucm.members[GROUP].remove(ANNE)
    asyncio.run(users.state._read_once())
    with pytest.raises(LoginNeeded) as need:
        asyncio.run(apps.session(users.cookie))
    assert need.value.location == "/?app=voice-xyz&ended=1" and not users.state.sessions._sessions


def test_the_menu_of_an_administrator_is_not_replaced_by_a_users(users):
    apps, admin = library(users), users.new_browser("192.0.2.41")
    users.login(browser=admin)
    asyncio.run(apps.session(admin.cookies[COOKIE]))
    whole = apps.menu
    assert len(whole) > 3
    anne(users)
    asyncio.run(apps.session(users.cookie))
    assert apps.menu == whole


def test_an_older_voice_apps_knows_administrators_only():
    """Before level 12 its answer has no role, and it let nobody else in."""
    def older(request):
        return httpx.Response(200, json={"user": END_USER, "kind": "end user", "name": "Bob Jones", "csrf": "x", "idle_left": 60,
                                         "max_left": 60, "previous_login": None, "timezone": "", "settings": "1",
                                         "apps": [{"key": "voice-xyz", "name": "XYZ Administration", "url": "/xyz/about"}]})

    apps = VoiceApps("voice-xyz", transport=httpx.MockTransport(older))
    assert asyncio.run(apps.session("a")).administrator and [a.key for a in apps.menu] == ["voice-xyz"]


# ----- the reading --------------------------------------------------------------------------------------------------


def test_the_users_are_dropped_with_their_groups_or_their_cucm(users):
    assert len(users.state.users) == 2
    users.store.set_settings({"web.user_groups": [OTHER_GROUP]}, by="test")
    asyncio.run(users.state.apply())
    assert users.state.users is None and users.state.users_unknown and not users.state.find(ANNE)
    asyncio.run(users.state._read_once())
    assert [a.userid for a in users.state.users] == [END_USER]
    users.store.set_settings({"cucm.publisher": "cucm2.example.test"}, by="test")
    asyncio.run(users.state.apply())
    assert users.state.users is None


def test_a_login_does_not_wait_for_thousands_of_users(users, monkeypatch):
    """The administrators' own reading at a login goes on while the users are read."""
    async def scenario():
        reading, go_on = asyncio.Event(), asyncio.Event()

        async def slow(axl, groups):
            reading.set()
            await go_on.wait()
            raise soap.CucmRateLimited("throttled")

        monkeypatch.setattr("voiceapps.server.load_users", slow)
        job = asyncio.create_task(users.state._read_once())
        await reading.wait()
        users.state._admins_tried_at = -1e9
        before = len(users.cucm.requests)
        await asyncio.wait_for(users.state.reload_admins(), 2)
        assert len(users.cucm.requests) > before and not job.done()
        go_on.set()
        await job

    asyncio.run(scenario())


def test_a_reading_of_the_groups_before_is_thrown_away(users, monkeypatch):
    """The groups change while CUCM answers about the ones before: nobody enters through those any more."""
    async def scenario():
        reading, go_on = asyncio.Event(), asyncio.Event()

        async def slow(axl, groups):
            found = await load_users(axl, groups)
            reading.set()
            await go_on.wait()
            return found

        monkeypatch.setattr("voiceapps.server.load_users", slow)
        job = asyncio.create_task(users.state._read_once())
        await reading.wait()
        users.store.set_settings({"web.user_groups": [OTHER_GROUP]}, by="test")
        await users.state.apply()
        go_on.set()
        await job
        assert users.state.users is None and not users.state.find(ANNE)

    asyncio.run(scenario())


def test_a_connection_is_closed_after_the_reading_of_the_users(users, monkeypatch):
    async def scenario():
        reading, go_on, old = asyncio.Event(), asyncio.Event(), users.state.clients

        async def slow(axl, groups):
            assert axl is old.axl
            reading.set()
            await go_on.wait()
            return await load_users(axl, groups)

        monkeypatch.setattr("voiceapps.server.load_users", slow)
        job = asyncio.create_task(users.state._read_once())
        await reading.wait()
        users.store.set_settings({"cucm.publisher": "cucm2.example.test"}, by="test")
        await users.state.apply()
        await asyncio.sleep(0.05)
        assert not old.axl._http.is_closed
        # Meanwhile, a login that needs the administrators read again gets them.
        users.state._admins_tried_at = -1e9
        await asyncio.wait_for(users.state.reload_admins(), 2)
        go_on.set()
        await job
        assert users.state.users_problem is None
        await asyncio.gather(*users.state._closing)
        assert old.axl._http.is_closed

    asyncio.run(scenario())


def test_nobody_is_left_out_when_the_rows_change_meanwhile():
    """CUCM is read page by page: somebody who leaves the group between two pages moves everybody after them."""
    rows = [{"mapid": f"{i:05}", "userid": f"user{i}", "displayname": f"User {i}", "groupname": GROUP} for i in range(2500)]

    class Cucm(AxlClient):
        def __init__(self):
            self.pages = 0

        async def sql(self, query):
            if "SKIP" not in query:
                return [{"name": GROUP}]
            skip, first = map(int, re.search(r"SKIP (\d+) FIRST (\d+)", query).groups())
            page = rows[skip:skip + first]
            self.pages += 1
            if self.pages == 1:
                del rows[0]
            return page

    found = asyncio.run(load_users(Cucm(), (GROUP,)))
    assert {a.userid for a in found} == {f"user{i}" for i in range(1, 2500)}


def test_the_log_counts_the_users_and_does_not_name_them(web, caplog):
    with_anne(web.cucm)
    with caplog.at_level(logging.INFO):
        store(web, user_groups=[GROUP, "Gone Group"], user_apps=["voice-xyz"])
    assert "users: 2 active end user(s) in the user groups" in caplog.text and ANNE not in caplog.text
    assert "web.user_groups: CUCM has no access control group 'Gone Group'" in caplog.text
    web.login()
    assert ("warning", "CUCM has no access control group “Gone Group”: nobody can log in through it.") in read(
        web.browser.get(USERS)).status


# ----- the product file and the commands ----------------------------------------------------------------------------


def test_only_the_applications_own_file_says_that_it_has_pages_for_users(tmp_path):
    own = write_products(tmp_path / "apps", {"voice-xyz": XYZ, "voice-abc": 'name = "ABC"\nurl = "/abc/"\nshared_login = true\n',
                                             "voice-bad": 'name = "Bad"\nurl = "/bad/"\nusers = true\n'})
    presets = write_products(tmp_path / "presets", {"voice-abc": ABC})
    assert read_product(own / "voice-xyz.toml", presets)[0].users is True
    assert read_product(own / "voice-abc.toml", presets)[0].users is False  # the version installed may be an older one
    with pytest.raises(ProductError, match="users = true needs shared_login = true"):
        read_product(own / "voice-bad.toml", presets)


def test_the_commands_say_who_is_a_user_and_what_is_missing(command, tmp_path, monkeypatch):  # noqa: F811
    with_anne(command.cucm)
    own = write_products(tmp_path / "products", {"voice-xyz": XYZ})
    where = ("--apps-dir", str(own), "--presets", str(tmp_path / "none"))
    monkeypatch.setattr("sys.stdin", type("Pipe", (), {"isatty": lambda self: False})())
    roles = []

    async def admin_roles(axl, accounts, groups, names):
        if groups:  # the administrators' roles, for the whole list
            return {}
        assert names == (ANNE,)
        return {ANNE: tuple(roles)}

    monkeypatch.setattr("voiceapps.cli.admin_roles", admin_roles)
    set_up(command)
    assert "Users          none (System > User Access)" in command("check")[1]
    status, text = command("admins", *where, "test", ANNE)
    assert status == 1 and f"{ANNE}: neither an administrator" in text
    set_up(command, **{"web.user_groups": [GROUP], "web.user_apps": ["voice-xyz"]})
    text = command("admins", *where, "test", ANNE)[1]
    assert f"{ANNE}: user, not an administrator, through: {GROUP}; open to users: XYZ Administration" in text
    assert 'WARNING: no "Standard CCM End Users" role' in text
    roles.append("Standard CCM End Users")
    assert "WARNING" not in command("admins", *where, "test", ANNE)[1]
    set_up(command, **{"web.user_groups": [GROUP], "web.user_apps": []})
    assert "no application is open to users: they cannot log in" in command("admins", *where, "test", ANNE)[1]
    assert "2 active end user(s) may log in" in command("check")[1]
    set_up(command, **{"web.user_groups": [GROUP, "Gone Group"], "web.user_apps": ["voice-xyz"]})
    gone = "WARNING: web.user_groups: CUCM has no access control group 'Gone Group'"
    text = command("admins", *where)[1]
    assert f"2 active end user(s) in: {GROUP}, Gone Group" in text and "open to users: XYZ Administration" in text
    assert gone in text and gone in command("check")[1] and ANNE not in text  # how many, not who
    text = command("settings")[1]
    assert "System > User Access" in text and "web.user_groups" in text and GROUP in text


def test_a_user_comes_over_https_only(users):
    """Apache's header is asked before anything else, for a user too."""
    anne(users)
    plain = users.browser.get("/voice-apps/about", headers={**HTTPS, "X-Voice-Apps-Https": ""})
    assert plain.status_code == 403 and "HTTPS only" in plain.text
