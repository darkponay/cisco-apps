"""System > Connected Systems (web/systems.py), as a browser sees it. Home Assistant and the devices are stand-ins."""

import asyncio
import logging
import sqlite3
from dataclasses import replace

import httpx
import pytest
from voiceapps_client import texts
from voiceapps_client.reading import read
from voiceapps_client.systems import System, SystemClient

from tests.fakes import BASE, ORIGIN, SITE, write_products
from voiceapps.web.systems import AGAIN, clean_address, must_type_again, why_not
from voiceapps.web import systems as module

SYSTEMS = "/voice-apps/systems"
HA = "http://192.0.2.50:8123"
TOKEN, OTHER = "a-long-lived-token", "another-long-lived-token"
WITH_SYSTEMS = 'name = "XYZ Administration"\nurl = "/xyz/"\nconnected_systems = true\n'
KEEPS_NOTHING = texts.NOT_KEPT.replace("password", "password or the token")


class Devices:
    """What answers, in the place of the network: `answers` {address: a response, a function of the request, or an
    exception}; `asked` keeps the requests."""

    def __init__(self):
        self.answers, self.asked = {HA: self.home_assistant}, []

    @staticmethod
    def home_assistant(request):
        if request.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, text="401: Unauthorized")
        return httpx.Response(200, json={"version": "2026.12.3", "location_name": "Home"})

    def answer(self, request):
        self.asked.append(request)
        port = f":{request.url.port}" if request.url.port else ""
        given = self.answers.get(f"{request.url.scheme}://{request.url.host}{port}", httpx.ConnectError("nobody"))
        if isinstance(given, Exception):
            raise given
        return given(request) if callable(given) else given


@pytest.fixture
def devices(web):
    made = Devices()
    web.views.system_client = lambda: SystemClient(transport=httpx.MockTransport(made.answer))
    return made


@pytest.fixture
def admin(web, devices):
    web.login()
    return web


def show(web, path):
    return read(web.browser.get(path))


def press(web, page, word, **more):
    """Presses the button, and follows to the page it leads to."""
    page = page.press(web.browser, word, headers=ORIGIN, **more)
    return show(web, web.went) if page.status_code == 303 else page


@pytest.fixture(autouse=True)
def followed(web, monkeypatch):
    """web.went: where the last answer to a form led."""
    post = web.browser.post

    def posted(*args, **more):
        response = post(*args, **more)
        web.went = response.headers.get("location", "").removeprefix(SITE)
        return response

    monkeypatch.setattr(web.browser, "post", posted)


def add(web, kind="home-assistant", **typed):
    typed = {**({"name": "Home", "address": HA, "token": TOKEN} if kind == "home-assistant" else {}), **typed}
    return press(web, show(web, f"{SYSTEMS}/new?kind={kind}"), "Save", **typed)


def kept(web) -> list[System]:
    return web.store.systems_given()


def path_of(web, name="Home"):
    return f"{SYSTEMS}/{next(s.id for s in kept(web) if s.name == name)}"


# ----- the list and the page of a system -----------------------------------------------------------------------------


def test_a_home_assistant_server_is_added_shown_and_listed(admin, caplog):
    caplog.set_level(logging.INFO)
    page = show(admin, SYSTEMS)
    assert (page.title, page.empty, page.toolbar) == ("Find and List Connected Systems", "No connected system.", ["Add New"])
    page = press(admin, page, "Add New")
    assert page.title == "Add a New Connected System" and page.values == {"Kind": "Home Assistant"}
    page = press(admin, page, "Next")
    assert page.title == "Connected System Configuration" and page.toolbar == page.bottom == ["Save", "Test Connection"]
    assert page.values == {"Name": "", "Kind": "Home Assistant", "Address": "http://", "Access Token": "",
                           "Check the Certificate": "Yes"}
    page = press(admin, page, "Save", name="Home", address=f"{HA}/", token=TOKEN)
    assert page.status == [("info", "Add successful")] and page.toolbar == ["Save", "Delete", "Test Connection", "Add New"]
    assert page.values["Address"] == HA and page.values["Access Token"] == ""
    assert "by bjones. Leave the field empty to keep it." in page.html
    (system,) = kept(admin)
    assert system == System(system.id, "Home", "home-assistant", HA, "token", "", True, TOKEN) and len(system.id) == 36
    page = show(admin, SYSTEMS)
    assert page.headings == ["Name", "Kind", "Address", "Last Modified"]
    assert page.rows[0][:3] == ["Home", "Home Assistant", HA] and page.rows[0][3].endswith(" by bjones")
    assert page.link("Home") == f"{BASE}/systems/{system.id}"
    assert "bjones added the connected system Home" in caplog.text and TOKEN not in caplog.text


def test_a_device_with_each_authentication(admin):
    for name, auth, user, secret in (("a", "none", "", ""), ("b", "password", "bob", "pw"), ("c", "token", "", "t"),
                                     ("d", "header", "X-Api-Key", "k")):
        page = add(admin, "http", name=name, address=f"HTTPS://Relay-{name}.example.net:443", auth=auth, user=user,
                   token=secret, check=None)
        assert page.status == [("info", "Add successful")], page.problems
        system = next(s for s in kept(admin) if s.name == name)
        assert system == System(system.id, name, "http", f"https://relay-{name}.example.net", auth, user, False, secret)
    assert [row[0] for row in show(admin, SYSTEMS).rows] == ["a", "b", "c", "d"]
    assert show(admin, path_of(admin, "d")).values["User or Header Name"] == "X-Api-Key"


def test_the_token_never_comes_back_to_a_page(admin):
    add(admin)
    path = path_of(admin)
    typed = show(admin, path)
    pages = [typed, show(admin, SYSTEMS), show(admin, f"{path}/delete"), press(admin, typed, "Test Connection", token=OTHER),
             press(admin, show(admin, path), "Save", token=OTHER, address="ftp://x")]
    for page in pages:
        assert TOKEN not in page.html and OTHER not in page.html
    assert KEEPS_NOTHING in pages[3].html and KEEPS_NOTHING in pages[4].html
    assert kept(admin)[0].secret == TOKEN


def test_who_gets_the_systems_is_said(admin):
    add(admin)
    path = path_of(admin)
    assert show(admin, path).values["Given To"] == "No application of this server uses the connected systems yet"
    assert [kind for kind, _ in show(admin, f"{path}/delete").status] == ["warning"]
    write_products(admin.installed.folder, {"voice-xyz": WITH_SYSTEMS})
    admin.clock[0] += 60
    assert show(admin, path).values["Given To"] == "XYZ Administration"
    question = show(admin, f"{path}/delete").status
    assert question[0][1] == texts.delete_one("Connected System")
    assert question[1] == ("warning", "What uses it in these applications will stop working: XYZ Administration.")
    asked = show(admin, SYSTEMS).press(admin.browser, "Delete Selected", headers=ORIGIN, tick=[path.rpartition("/")[2]])
    assert asked.status[1] == ("warning", "What uses them in these applications will stop working: XYZ Administration.")


# ----- Save ----------------------------------------------------------------------------------------------------------


def test_a_change_keeps_the_token(admin):
    add(admin)
    page = press(admin, show(admin, path_of(admin)), "Save", name="House")
    assert page.status == [("info", "Update successful")]
    assert [(s.name, s.secret) for s in kept(admin)] == [("House", TOKEN)]
    version = admin.store.settings_version(systems=True)
    assert press(admin, page, "Save").status == [("info", "No changes were specified")]
    assert admin.store.settings_version(systems=True) == version
    assert press(admin, page.press(admin.browser, "Add New"), "Next").values["Name"] == ""
    assert press(admin, show(admin, path_of(admin, "House")), "Save", token=OTHER).status == [("info", "Update successful")]
    assert kept(admin)[0].secret == OTHER


@pytest.mark.parametrize("change", [{"address": "http://192.0.2.51:8123"}, {"address": "https://192.0.2.50:8123"},
                                    {"address": "http://192.0.2.50"}])
def test_the_token_that_is_kept_never_goes_to_another_address(admin, devices, change):
    add(admin)
    path = path_of(admin)
    for word in ("Save", "Test Connection"):
        page = press(admin, show(admin, path), word, **change)
        assert page.status_code == 400 and page.problems == {"token": AGAIN} and page.focus == "token"
        assert page.values["Address"] == change["address"] and "Leave the field empty to keep it" not in page.html
    assert not devices.asked and kept(admin)[0].address == HA
    # A token typed for this address is not kept by the page after a test: nothing there says that an empty field will do.
    page = press(admin, show(admin, path), "Test Connection", **change, token=OTHER)
    assert KEEPS_NOTHING in page.html and "Leave the field empty to keep it" not in page.html
    page = press(admin, show(admin, path), "Save", **change, token=OTHER)
    assert page.status == [("info", "Update successful")] and kept(admin)[0].secret == OTHER


def test_the_token_is_typed_again_for_a_certificate_that_is_no_longer_checked(admin):
    add(admin, address="https://192.0.2.50:8123")
    path = path_of(admin)
    assert press(admin, show(admin, path), "Save", check=None).problems == {"token": AGAIN}
    assert press(admin, show(admin, path), "Save", check=None, token=TOKEN).status == [("info", "Update successful")]
    assert kept(admin)[0].check_certificate is False
    # The other way, nothing is typed again: the check only adds a protection.
    assert press(admin, show(admin, path), "Save", check="1").status == [("info", "Update successful")]
    assert kept(admin)[0] == System(kept(admin)[0].id, "Home", "home-assistant", "https://192.0.2.50:8123", "token", "", True,
                                    TOKEN)


def test_without_https_the_certificate_is_kept_as_checked(admin):
    add(admin, check=None)
    assert kept(admin)[0].check_certificate is True and show(admin, path_of(admin)).values[
        "Check the Certificate"] == "Yes"


def test_an_authentication_that_is_removed_takes_its_secret_away(admin):
    add(admin, "http", name="Gate", address="http://192.0.2.40", auth="password", user="bob", token="pw")
    path = path_of(admin, "Gate")
    assert press(admin, show(admin, path), "Save", auth="token").problems == {"token": AGAIN}
    page = press(admin, show(admin, path), "Save", auth="none")
    assert page.status == [("info", "Update successful")] and "Set on" not in page.html
    assert (kept(admin)[0].auth, kept(admin)[0].user, kept(admin)[0].secret) == ("none", "", "")
    page = press(admin, show(admin, path), "Save", auth="token")
    assert page.problems == {"token": "Password, Token or Header Value - is Required. Please specify a value and try again."}


@pytest.mark.parametrize(("typed", "wrong"), [
    ({"name": ""}, {"name": "Name - is Required. Please specify a value and try again."}),
    ({"name": "x" * 51}, {"name": None}),
    ({"address": "192.0.2.40"}, {"address": None}),
    ({"auth": "none", "token": "pw"}, {"auth": None}),
    ({"auth": "password", "token": "pw"}, {"user": "User or Header Name - is Required. Please specify a value and try again."}),
    ({"auth": "password", "user": "a:b", "token": "pw"}, {"user": None}),
    ({"auth": "header", "user": "X Api", "token": "pw"}, {"user": None}),
    ({"auth": "header", "user": "Host", "token": "pw"}, {"user": None}),
    ({"auth": "token"}, {"token": "Password, Token or Header Value - is Required. Please specify a value and try again."}),
    ({"auth": "token", "token": " pw"}, {"token": None}),
    ({"auth": "header", "address": "x"}, {"address": None, "user": None, "token": None}),
])
def test_what_cannot_work_is_refused_under_its_field(admin, typed, wrong):
    page = add(admin, "http", **{"name": "Gate", "address": "http://192.0.2.40", **typed})
    assert page.status_code == 400 and page.status[0][0] == "error" and page.status[0][1].startswith("Add failed. ")
    assert set(page.problems) == set(wrong) and all(text in (None, page.problems[name]) for name, text in wrong.items())
    assert page.values["Name"] == typed.get("name", "Gate") and not kept(admin)


def test_two_systems_never_have_the_same_name(admin):
    add(admin)
    page = add(admin, name="HOME")
    assert page.problems == {"name": texts.not_unique("Name")} and len(kept(admin)) == 1
    add(admin, name="Office")
    assert press(admin, show(admin, path_of(admin, "Office")), "Save", name="home").status_code == 400
    assert press(admin, show(admin, path_of(admin)), "Save", name="HOME").status == [("info", "Update successful")]


def test_a_page_saved_over_a_newer_system_is_refused(admin):
    add(admin)
    old = show(admin, path_of(admin))
    press(admin, show(admin, path_of(admin)), "Save", name="House")
    page = press(admin, old, "Save", name="Villa")
    assert page.status_code == 409 and page.status == [("error", texts.changed_meanwhile("This connected system"))]
    assert page.values["Name"] == "House" and kept(admin)[0].name == "House"
    # A page shown again after a test is still the one first shown.
    old = show(admin, path_of(admin, "House"))
    press(admin, show(admin, path_of(admin, "House")), "Save", name="Home")
    assert press(admin, press(admin, old, "Test Connection"), "Save", name="Villa").status_code == 409


def test_a_system_that_is_gone(admin):
    add(admin)
    page, question, path = show(admin, path_of(admin)), show(admin, f"{path_of(admin)}/delete"), path_of(admin)
    admin.store.delete_systems([kept(admin)[0].id])
    for gone in (press(admin, page, "Save", name="House"), press(admin, question, "Delete"), show(admin, path),
                 show(admin, f"{path}/delete"), press(admin, page, "Test Connection")):
        assert gone.status_code in (200, 404) and gone.status[0][0] == "error"
    assert not kept(admin)


@pytest.mark.parametrize("word", ["Save", "Delete"])
def test_a_database_that_refuses_is_said_on_the_page(admin, monkeypatch, word):
    add(admin)
    path = path_of(admin)

    def refuses(*args, **more):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(admin.store, "save_system", refuses)
    monkeypatch.setattr(admin.store, "delete_systems", refuses)
    page = (press(admin, show(admin, path), "Save", name="House") if word == "Save" else
            press(admin, show(admin, f"{path}/delete"), "Delete"))
    assert page.status == [("error", f"{'Update' if word == 'Save' else 'Delete'} failed. The database refused the change.")]
    if word == "Delete":
        id = path.rpartition("/")[2]
        page = press(admin, press(admin, show(admin, SYSTEMS), "Delete Selected", tick=[id]), "Delete")
        assert page.status == [("error", "0 records deleted. The database refused the change.")]
    assert kept(admin)[0].name == "Home"


# ----- Delete --------------------------------------------------------------------------------------------------------


def test_delete_asks_first(admin, caplog):
    caplog.set_level(logging.INFO)
    add(admin)
    add(admin, name="Office")
    page = press(admin, show(admin, path_of(admin)), "Delete")
    assert page.title == "Delete Connected System" and page.values == {"Name": "Home", "Address": HA}
    assert len(kept(admin)) == 2
    assert press(admin, page, "Cancel").values["Name"] == "Home"
    page = press(admin, page, "Delete")
    assert page.status == [("info", "Delete successful")] and [row[0] for row in page.rows] == ["Office"]
    assert "bjones deleted the connected system(s) Home" in caplog.text


def test_delete_selected_asks_first(admin):
    for name in ("Home", "Office", "Shed"):
        add(admin, name=name)
    page = show(admin, SYSTEMS)
    assert page.toolbar == ["Add New", "Select All", "Clear All", "Delete Selected"]
    assert press(admin, page, "Delete Selected").status == [("error", texts.none_selected("Connected Systems"))]
    ids = {s.name: s.id for s in kept(admin)}
    ticked = [ids["Home"], ids["Shed"], "gone"]
    page = press(admin, show(admin, SYSTEMS), "Delete Selected", tick=ticked)
    assert page.title == "Delete Connected Systems" and len(kept(admin)) == 3
    assert page.status == [("error", texts.gone("gone")), ("warning", texts.delete_several("Connected Systems"))]
    assert press(admin, page, "Cancel").rows and len(kept(admin)) == 3
    page = press(admin, press(admin, show(admin, SYSTEMS), "Delete Selected", tick=ticked[:2]), "Delete")
    assert page.status == [("info", "2 records deleted")] and [s.name for s in kept(admin)] == ["Office"]


# ----- Test Connection -----------------------------------------------------------------------------------------------


def try_new(web, kind="home-assistant", **typed):
    page = press(web, show(web, f"{SYSTEMS}/new?kind={kind}"), "Test Connection", **typed)
    assert not kept(web)
    return page.status[0]


def test_home_assistant_is_asked_its_version(admin, devices):
    assert try_new(admin, name="Home", address=HA, token=TOKEN) == (
        "info", "Connection to “Home” successful: Home Assistant 2026.12.3 accepts the token. Nothing was saved.")
    assert [(r.method, str(r.url), r.headers["authorization"]) for r in devices.asked] == [
        ("GET", f"{HA}/api/config", f"Bearer {TOKEN}")]
    assert try_new(admin, address=HA, token=TOKEN)[1].startswith("Connection to the system successful: ")  # not named yet
    assert try_new(admin, name="Home", address=HA, token=OTHER) == (
        "error", "“Home” refuses the token (401 Unauthorized). Nothing was saved.")


@pytest.mark.parametrize(("answer", "said"), [
    (httpx.Response(200, text="<html>a printer</html>"), "answers, but not as Home Assistant does: check its address and its port."),
    (httpx.Response(200, json=["version"]), "answers, but not as Home Assistant does: check its address and its port."),
    (httpx.Response(200, json={"version": 3}), "answers, but not as Home Assistant does: check its address and its port."),
    (httpx.Response(200, text="[" * 100_000), "answers, but not as Home Assistant does: check its address and its port."),
    (httpx.Response(404), "answered 404 Not Found."),
    (httpx.Response(301, headers={"location": "https://192.0.2.50:8123/api/config"}),
     "answered with a redirection to https://192.0.2.50:8123 (301 Moved Permanently), which is not followed."),
    (httpx.ConnectError("nobody"), "does not answer: no connection could be made."),
])
def test_what_is_not_home_assistant_is_told(admin, devices, answer, said):
    devices.answers[HA] = answer
    assert try_new(admin, name="Home", address=HA, token=TOKEN) == ("error", f"“Home” {said} Nothing was saved.")
    assert len(devices.asked) == 1


def test_a_strange_version_is_shown_as_harmless_text(admin, devices):
    devices.answers[HA] = httpx.Response(200, json={"version": "<b>\u202e\x00" + "9" * 5000})
    kind, said = try_new(admin, name="Home", address=HA, token=TOKEN)
    assert kind == "info" and "<b>" in said and "\u202e" not in said and "\x00" not in said and len(said) < 200


@pytest.mark.parametrize(("status", "headers", "works"), [
    (200, {}, True), (404, {}, True), (405, {}, True), (302, {"location": "/ui"}, True), (400, {}, False),
    (302, {"location": "https://192.0.2.40/"}, False), (302, {"location": "mailto:x"}, False),
    (302, {"location": "http://xn--a/"}, False), (401, {}, False), (403, {}, False), (500, {}, False)])
def test_a_device_that_answers(admin, devices, status, headers, works):
    devices.answers["http://192.0.2.40"] = httpx.Response(status, headers=headers)
    typed = {"name": "Gate", "address": "http://192.0.2.40"}
    kind, said = try_new(admin, "http", **typed)
    assert kind == ("info" if works else "error")
    assert not works or said == "Connection to “Gate” successful: it answers. Nothing was saved."
    kind, said = try_new(admin, "http", **typed, auth="header", user="X-Api-Key", token="k")
    assert devices.asked[-1].headers["x-api-key"] == "k"
    assert ("does not tell whether the password or the token is right" in said) == works


def test_the_token_that_is_kept_is_used_for_a_test_of_the_same_address(admin, devices):
    add(admin)
    page = press(admin, show(admin, path_of(admin)), "Test Connection")
    assert page.status == [("info", "Connection to “Home” successful: Home Assistant 2026.12.3 accepts the token.")]
    page = press(admin, page, "Test Connection", name="House")
    assert page.status[0][1].endswith("Nothing was saved.") and kept(admin)[0].name == "Home"


def test_an_address_changed_during_the_test_never_gets_the_token(admin, devices, monkeypatch):
    """Another administrator saves the system between the two reads."""
    add(admin)
    page, given = show(admin, path_of(admin)), admin.store.systems_given

    def changed_meanwhile():
        return [replace(s, address="http://192.0.2.99", secret=OTHER) for s in given()]

    monkeypatch.setattr(admin.store, "systems_given", changed_meanwhile)
    page = press(admin, page, "Test Connection")
    assert page.status_code == 409 and not devices.asked


def test_a_test_ends_in_time(admin, devices, monkeypatch):
    async def never(request):
        await asyncio.sleep(60)

    monkeypatch.setattr(module, "TEST_SECONDS", 0.05)
    admin.views.system_client = lambda: SystemClient(transport=httpx.MockTransport(never))
    assert try_new(admin, name="Home", address=HA, token=TOKEN)[1].startswith("“Home” did not answer in 0.05")


# ----- who may, and what is refused ----------------------------------------------------------------------------------


def test_every_page_needs_a_login_and_every_change_its_tokens(admin):
    add(admin)
    path, stranger = path_of(admin), admin.new_browser()
    for page in (SYSTEMS, f"{SYSTEMS}/new", path, f"{path}/delete"):
        assert stranger.get(page).headers["location"].startswith(f"{SITE}/?")
    good = {"csrf": admin.session.csrf, "form": "x", "name": "House", "address": HA, "token": TOKEN, "action": "save"}
    for page in (f"{SYSTEMS}/save", f"{path}/save", f"{path}/delete", f"{SYSTEMS}/delete"):
        assert stranger.post(page, data=good, headers=ORIGIN).status_code in (303, 403)
        assert admin.browser.post(page, data=good, headers={"Origin": "https://x.example.net"}).status_code == 403
        assert admin.browser.post(page, data={**good, "csrf": "x"}, headers=ORIGIN).status_code == 403
        assert admin.browser.post(page, data=good, headers=ORIGIN).status_code == 303  # a form already used: nothing done
    assert [(s.name, s.secret) for s in kept(admin)] == [("Home", TOKEN)]


def test_a_form_that_is_not_complete_changes_nothing(admin):
    add(admin)
    path = path_of(admin)
    for more in ({"action": "test"}, {"action": "save"}):
        assert admin.post(f"{path}/save", name="House", digest="x", **more).status_code in (400, 409)
        assert admin.post(f"{SYSTEMS}/save", kind="home-assistant", name="House", **more).status_code == 400
        assert read(admin.post(f"{SYSTEMS}/save", kind="other", name="House", **more)).status[0][0] == "error"
    assert [s.name for s in kept(admin)] == ["Home"]


# ----- an address, a secret ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("typed", "address"), [
    ("http://homeassistant.local:8123", None), ("HTTP://Relay.Example.NET/", "http://relay.example.net"),
    (" https://192.0.2.40:8443 ", "https://192.0.2.40:8443"), ("http://relay_1:80", "http://relay_1"),
    ("https://relay:443/", "https://relay"), ("https://relay:80", None), ("http://[2001:DB8::1]:8123", "http://[2001:db8::1]:8123"),
    ("http://relay:", "http://relay"), ("http://xn--bcher-kva.example.net", None), ("http://4you.example.net", None)])
def test_an_address(typed, address):
    assert clean_address(typed) == (address or typed)


@pytest.mark.parametrize("typed", [
    "", "http://", "relay", "ftp://relay", "javascript:alert(1)", "http://relay:0", "http://relay:99999", "http://relay:x",
    "http://bob:pw@relay", "http://@relay", "http://relay/api", "http://relay?a", "http://relay#a", "http://relay?", "http://relay/#",
    "http://re lay", "http://-relay", "http://relay..net", "http://[relay]", "http://[fe80::1%25eth0]", "http://relé",
    "http://192.0.2.300", "http://192.0.02.40", "http://192.0.2", "http://3232235777", "http://xn--a", "http://a\\b", "http://%72elay", "//relay", "http:relay"])
def test_not_an_address(typed):
    with pytest.raises(ValueError, match=r"\w+ .*"):
        clean_address(typed)


def test_when_a_secret_is_typed_again():
    saved = System("1", "Home", "http", "https://a", "password", "bob", True)
    for change, again in (({"name": "x"}, False), ({"user": "eve"}, False), ({"address": "https://b"}, True),
                          ({"auth": "token"}, True), ({"check_certificate": False}, True)):
        assert must_type_again(saved, replace(saved, **change)) is again, change
    assert not must_type_again(replace(saved, check_certificate=False), saved)
    assert why_not(module.TOKEN, "a b") is None and all(why_not(module.TOKEN, bad) for bad in (" a", "a ", "a\tb", "a\x7f"))
