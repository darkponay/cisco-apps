"""System > Installed Applications (web/applications.py): “Check for Upgrades”, what it found, and the way to install it.
voice-apps-install is the fake of tests/test_software_pages.py."""

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from anyio.from_thread import start_blocking_portal

import voiceapps
from tests.fakes import BASE, ORIGIN, SITE
from tests.test_software_pages import COMMIT, FOUND, LINK, FakeInstaller, show
from voiceapps.installed import Status
from voiceapps.web import applications, software
from voiceapps.web.applications import Upgrades, newer, told
from voiceapps.web.software import Found, Refusal

APPLICATIONS, CHECK, UPGRADE = "/voice-apps/applications", "/voice-apps/applications/check", "/voice-apps/software/upgrade"
NAMES = {"voice-apps": "Voice Apps Administration", "voice-pdm": "PDM Administration", "voice-clm": "CLM Administration",
         "voice-old": "Old Administration"}
ROWS = list(NAMES)  # in the order of the page
NO_ANSWER = {"ok": False, "code": "network", "error": "This server cannot reach github.com."}
NOT_ONE = {"ok": False, "code": "notapp", "error": "This repository is not an application of this server: it has no x."}


def gives(app, version, **more):
    return {**FOUND, "app": app, "link": f"https://github.com/darkponay/{app}", "version": version, "ref": f"v{version}", **more}


SAME = {app: gives(app, "0.2.0") for app in ROWS} | {"voice-apps": gives("voice-apps", voiceapps.__version__)}


@pytest.fixture
def admin(web, tmp_path, monkeypatch):
    """PDM, CLM and Old are installed, each one in version 0.2.0."""
    folder = tmp_path / "installer"
    folder.mkdir()
    web.installer = web.views.installer = FakeInstaller(folder)
    web.versions = dict.fromkeys(ROWS[1:], "0.2.0")
    monkeypatch.setattr(web.installed, "statuses", lambda products: {p.key: Status(web.versions[p.key], True) for p in products})
    web.login()
    return web


def check(web):
    """“Check for Upgrades”: the page that follows."""
    answer = show(web, APPLICATIONS).press(web.browser, "Check for Upgrades", headers=ORIGIN)
    assert answer.status_code == 303
    return show(web, APPLICATIONS)


def upgrades_of(page):
    return [row[3] for row in page.rows]


def test_github_is_asked_only_when_somebody_clicks(admin):
    page = show(admin, APPLICATIONS)
    assert page.headings[2:4] == ["Installed Version", "Available Upgrade"] and page.status == [("info", "Status: Ready")]
    assert [row[0] for row in page.rows] == list(NAMES.values()) and upgrades_of(page) == ["Not checked"] * 4
    assert page.toolbar == page.bottom == ["Check for Upgrades"]
    show(admin, "/voice-apps/about")
    assert admin.installer.times() == []


def test_what_the_repositories_have(admin):
    admin.installer.gives({**SAME, "voice-pdm": gives("voice-pdm", "0.10.0"), "voice-clm": gives("voice-clm", "0.1.9")})
    page = check(admin)
    assert admin.installer.asked() == ["--upgrades"]
    assert upgrades_of(page) == ["None", "0.10.0", "None", "None"]  # an older version is no upgrade
    warning, checked = page.status
    assert warning == ("warning", "1 upgrade is available. Click its version to see it and to install it.")
    assert checked[0] == "info" and checked[1].startswith("Last Check: 20") and checked[1].endswith(".")
    assert page.link("0.10.0") == f"{BASE}/software/upgrade?app=voice-pdm"
    # It stays, for every administrator, and GitHub is not asked again.
    assert upgrades_of(show(admin, APPLICATIONS)) == upgrades_of(page) and admin.installer.times() == ["--upgrades"]


def test_several_upgrades_and_none(admin):
    admin.installer.gives({**SAME, "voice-apps": gives("voice-apps", "99.0.0"), "voice-old": gives("voice-old", "1.0.0")})
    page = check(admin)
    assert page.status[0] == ("warning", "2 upgrades are available. Click a version to see it and to install it.")
    assert upgrades_of(page) == ["99.0.0", "None", "None", "1.0.0"]
    assert page.link("99.0.0") == f"{BASE}/software/upgrade?app=voice-apps"
    admin.installer.gives(SAME)
    page = check(admin)
    assert page.status[0] == ("info", "No upgrade is available.") and upgrades_of(page) == ["None"] * 4


def test_an_application_that_cannot_be_upgraded_from_here_says_why(admin):
    level = {"ok": False, "code": "level", "error": "PDM Administration 0.4.0 needs voice-apps level 99: upgrade Voice Apps "
                                                    "first.", "version": "0.4.0"}
    admin.installer.gives({**SAME, "voice-pdm": level, "voice-clm": NOT_ONE})
    page = check(admin)
    assert upgrades_of(page) == ["None", "0.4.0", "Unknown", "None"]
    assert page.status[:-1] == [("warning", level["error"]), ("warning", f"CLM Administration: {NOT_ONE['error']}")]
    assert "/software/upgrade" not in page.html  # nothing that can be installed: no link


def test_what_is_the_same_for_several_is_said_once(admin):
    admin.installer.gives({app: NO_ANSWER for app in ROWS})
    page = check(admin)
    assert page.status[:-1] == [("warning", NO_ANSWER["error"])] and upgrades_of(page) == ["Unknown"] * 4
    admin.installer.gives({**SAME, "voice-clm": NO_ANSWER, "voice-old": NO_ANSWER})
    assert check(admin).status[0] == ("warning", f"CLM Administration, Old Administration: {NO_ANSWER['error']}")


def test_the_list_follows_what_is_installed_since(admin):
    admin.installer.gives({**SAME, "voice-pdm": gives("voice-pdm", "0.3.0")})
    assert upgrades_of(check(admin))[1] == "0.3.0"
    admin.versions["voice-pdm"] = "0.3.0"  # it was upgraded
    page = show(admin, APPLICATIONS)
    assert upgrades_of(page)[1] == "None" and page.status[0] == ("info", "No upgrade is available.")
    (admin.installed.folder / "voice-new.toml").write_text('name = "New"\nurl = "/new/about"\nshared_login = true\n')
    admin.versions["voice-new"] = "0.1.0"
    admin.clock[0] += 60
    page = show(admin, APPLICATIONS)
    assert next(row for row in page.rows if row[0] == "New")[3] == "Not checked"


@pytest.mark.parametrize("answer", ["", "[]", '{"ok": true}', '{"ok": true, "apps": []}'])
def test_a_check_that_fails_leaves_what_was_known(admin, answer, caplog):
    admin.installer.gives({**SAME, "voice-pdm": gives("voice-pdm", "0.3.0")})
    known = check(admin)
    admin.installer.gives(answer)
    page = check(admin)
    assert "The installer of this server does not answer" in dict(page.status)["error"]
    assert upgrades_of(page) == upgrades_of(known)
    assert "error" not in dict(show(admin, APPLICATIONS).status)  # said once
    assert "voice-apps-install --upgrades" in caplog.text


def test_an_answer_that_is_not_one_is_of_its_application_only(admin):
    admin.installer.gives({**SAME, "voice-pdm": "text", "voice-clm": {"ok": True}, "voice-zzz": gives("voice-zzz", "9.0.0")})
    page = check(admin)
    assert upgrades_of(page) == ["None", "Unknown", "Unknown", "None"] and "9.0.0" not in page.html


def test_a_slow_github_does_not_hold_the_page(admin, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(admin.installer, "upgrades", lambda: go.wait(10) and {
        "voice-pdm": Found(**{k: v for k, v in gives("voice-pdm", "0.3.0").items() if k in Found.__dataclass_fields__})})
    monkeypatch.setattr("voiceapps_client.pages.WAIT_SECONDS", 0.05)
    with start_blocking_portal() as admin.browser.portal:  # one loop for all the pages, as in the service
        page = check(admin)
        assert page.status == [("warning", applications.CHECK_GOES_ON)] and upgrades_of(page) == ["Not checked"] * 4
        go.set()  # the check goes on without the page
        until = time.monotonic() + 10
        while upgrades_of(show(admin, APPLICATIONS))[1] != "0.3.0":
            assert time.monotonic() < until
            time.sleep(0.02)
    admin.browser.portal = None


def test_a_check_that_fails_late_is_told_on_the_next_page(admin, monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(admin.installer, "upgrades", lambda: go.wait(10) and Refusal("internal", "It does not answer."))
    monkeypatch.setattr("voiceapps_client.pages.WAIT_SECONDS", 0.05)
    with start_blocking_portal() as admin.browser.portal:
        assert check(admin).status == [("warning", applications.CHECK_GOES_ON)]
        go.set()
        until = time.monotonic() + 10
        while (status := show(admin, APPLICATIONS).status) != [("error", "It does not answer.")]:
            assert time.monotonic() < until and "error" not in dict(status)
            time.sleep(0.02)
        assert "error" not in dict(show(admin, APPLICATIONS).status)  # said once
    admin.browser.portal = None


@pytest.mark.parametrize("answer", [gives("voice-pdm", "0.3.0"), NOT_ONE])
def test_an_application_whose_version_cannot_be_read(admin, monkeypatch, tmp_path, answer):
    """Its folder is there, and holds no version: half removed, or empty after a power cut."""
    (tmp_path / "opt/voice-pdm/venv/lib/python3.13/site-packages/voice_pdm-0.2.0.dist-info").mkdir(parents=True)
    assert admin.installed.version("voice-pdm") == ""
    monkeypatch.setattr("importlib.metadata.distributions", lambda **asked: [SimpleNamespace(version=None)])
    assert admin.installed.version("voice-pdm") == ""  # as Python says it before 3.15
    admin.versions["voice-pdm"] = ""
    admin.installer.gives({**SAME, "voice-pdm": answer})
    page = check(admin)
    assert page.rows[1][2:4] == ["Unknown", answer.get("version", "Unknown")]


def test_those_who_click_together_wait_for_one_check():
    """GitHub is asked once, and each one gets the answer."""
    asked, go = [], threading.Event()

    def upgrades():
        asked.append(1)
        go.wait(10)
        return {}

    class Pages(applications.ApplicationPages):
        installer = SimpleNamespace(upgrades=upgrades)

        async def _guard(self, request, *, post):
            assert post
            return SimpleNamespace(userid="bjones", flash=[]), None

        async def read_form(self, request, session, **limits):
            assert limits["keep_token"]
            return {}, None

        async def bounded(self, session, work, busy):
            return await work

        def _redirect(self, path):
            return path, self.upgrades

    async def both():
        pages = Pages()
        pages.set_up_applications()
        clicks = [asyncio.create_task(pages.applications_check(None)) for _ in range(3)]
        await asyncio.sleep(0.05)
        go.set()
        answers = await asyncio.gather(*clicks)
        assert {path for path, _found in answers} == {"/applications"} and all(found is not None for _path, found in answers)
        assert len(asked) == 1
        await pages.applications_check(None)
        assert len(asked) == 2  # the next click is another check

    asyncio.run(both())


def test_the_check_needs_the_form_of_this_site(admin):
    admin.installer.gives(SAME)
    assert admin.browser.post(CHECK, headers=ORIGIN, data={"csrf": "x", "form": "x"}).status_code == 403
    assert admin.browser.post(CHECK, headers={"Origin": "https://evil.test"}, data={}).status_code == 403
    assert admin.browser.get(CHECK).status_code == 405 and admin.installer.times() == []


# ----- the way to install it --------------------------------------------------------------------------


def test_a_version_opens_the_page_that_installs_it(admin):
    admin.installer.gives({**SAME, "voice-pdm": gives("voice-pdm", "0.3.0")})
    address = check(admin).link("0.3.0")
    admin.installer.finds({**FOUND, "version": "0.3.1", "ref": "v0.3.1"})  # published since the check
    page = show(admin, address.removeprefix(SITE))
    assert admin.installer.asked() == ["--show", LINK]  # read again: what is shown is what is installed
    assert page.title == "Software Installation/Upgrade" and page.toolbar == ["Cancel", "Install"]
    assert (page.values["Installed Version"], page.values["Upgrade Version"]) == ("0.2.0", "0.3.1")
    assert page.link("Cancel") == f"{BASE}/applications" and page.values["Commit"] == COMMIT
    assert page.menus["Help"][1] == ("This Page", f"{BASE}/help/software")
    assert admin.installer.requests == []  # nothing is installed before “Install”


@pytest.mark.parametrize("app", ["", "voice-clm", "voice-zzz", "https://github.com/evil/voice-pdm"])
def test_only_what_the_check_found_can_be_opened(admin, app):
    def refused():
        answer = admin.browser.get(UPGRADE, params={"app": app})
        assert (answer.status_code, answer.headers["location"]) == (303, f"{BASE}/applications")
        assert ("info", software.CHECK_AGAIN) in show(admin, APPLICATIONS).status

    refused()  # no check yet: Voice Apps has restarted
    admin.installer.gives({**SAME, "voice-clm": NOT_ONE})
    check(admin)
    refused()
    assert "--show" not in admin.installer.times()


def test_a_repository_that_does_not_answer_any_more(admin, monkeypatch):
    admin.installer.gives({**SAME, "voice-pdm": gives("voice-pdm", "0.3.0")})
    check(admin)
    admin.installer.finds(NO_ANSWER)
    page = show(admin, f"{UPGRADE}?app=voice-pdm")
    assert page.status_code == 503 and page.status == [("error", NO_ANSWER["error"])]
    assert page.values == {"Repository or Release Link": LINK}  # “Next” tries again


def test_while_an_installation_runs_its_page_opens(admin):
    admin.installer.gives({**SAME, "voice-pdm": gives("voice-pdm", "0.3.0")})
    check(admin)
    admin.installer.wrote()
    answer = admin.browser.get(f"{UPGRADE}?app=voice-pdm")
    assert (answer.status_code, answer.headers["location"]) == (303, f"{BASE}/software/status")
    assert "--show" not in admin.installer.times()


# ----- the parts --------------------------------------------------------------------------------------


@pytest.mark.parametrize("version, installed, is_newer", [
    ("0.10.0", "0.9.1", True), ("1.0.0", "0.9.9", True), ("0.3.0", "0.3.0", False), ("0.2.9", "0.3.0", False),
    ("0.3.0", "", True), ("", "0.3.0", False), ("", "", False), ("0.3.0", "0.3.0.dev1", False)])
def test_versions_are_compared_as_numbers(version, installed, is_newer):
    assert newer(version, installed) is is_newer


def test_a_version_refused_that_is_not_newer_is_not_an_upgrade():
    refusal = Refusal("level", "PDM 0.2.0 does not use this server's login: a newer version is needed.", "0.2.0")
    cells, lines = told(Upgrades({"voice-pdm": refusal}, "2026-12-31T09:00:00+00:00"), {"voice-pdm": "PDM"},
                        {"voice-pdm": "0.2.0"}, lambda iso: iso[:10])
    assert cells == {"voice-pdm": "Unknown"}
    assert lines == [("warning", refusal.text), ("info", "Last Check: 2026-12-31.")]
