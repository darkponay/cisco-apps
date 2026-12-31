"""Software Upgrades > Install/Upgrade (web/software.py): the link, what is at it, and “Installation Status”. What installs,
voice-apps-install, is a fake here: a small script for “--show”, a pair of sockets, and files in a temporary folder."""

import asyncio
import json
import re
import socket
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
from voiceapps_client import pages
from voiceapps_client.reading import read

from tests.fakes import APP_PASSWORD, APP_USER, BASE, END_USER, ORIGIN, SITE
from voiceapps.web import onlinehelp, sessions, software, views
from voiceapps.web.software import Found, Installation, Installer, Refusal

SOFTWARE, STATUS = "/voice-apps/software", "/voice-apps/software/status"
LINK = "https://github.com/darkponay/voice-pdm"
COMMIT = "1a2b3c4d5e6f" + "0" * 28
FOUND = {"ok": True, "app": "voice-pdm", "name": "Phone Directories Manager", "link": LINK, "kind": "release",
         "ref": "v0.3.0", "latest": True, "commit": COMMIT, "version": "0.3.0", "installed": "0.2.0", "change": "newer",
         "level_needed": 8, "level": 8}
RUN = {"id": "20261226-092000", "app": "voice-pdm", "name": "Phone Directories Manager", "from_version": "0.2.0",
       "to_version": "0.3.0", "link": LINK, "kind": "release", "ref": "v0.3.0", "commit": COMMIT,
       "started_at": "2026-12-26T09:20:00+00:00", "ended_at": "", "started_by": END_USER, "state": "running", "reason": "",
       "changed": False, "put_back": None, "backup": "", "notes": [], "pid": 4242, "pid_started": "987654"}
ENDED = {"state": "complete", "ended_at": "2026-12-26T09:21:12+00:00", "changed": True}
SCRIPT = """\
import json, pathlib, sys
here = pathlib.Path(__file__).parent
(here / "asked.json").write_text(json.dumps(sys.argv[1:]))
with (here / "times").open("a") as file:
    file.write(sys.argv[1] + "\\n")
answer = (here / ("upgrades.json" if sys.argv[1] == "--upgrades" else "answer.json")).read_text()
print(answer)
sys.exit(0 if '"ok": true' in answer else 1)
"""


class FakeInstaller(Installer):
    """voice-apps-install as the pages see it."""

    def __init__(self, folder: Path) -> None:
        self.here = folder
        script = folder / "voice-apps-install"
        script.write_text(SCRIPT, encoding="utf-8")
        super().__init__((sys.executable, "-I", "-S", str(script)), folder / "state", folder / "proc")
        self.folder.mkdir()
        self.answer = b'{"ok": true, "id": "1"}\n'  # the socket's; None: nobody listens
        self.requests: list[dict] = []

    def finds(self, answer) -> None:
        """What “--show” prints."""
        (self.here / "answer.json").write_text(answer if isinstance(answer, str) else json.dumps(answer))

    def gives(self, answer) -> None:
        """What “--upgrades” prints: a text, or what each application's repository gives."""
        said = answer if isinstance(answer, str) else json.dumps({"ok": True, "apps": answer})
        (self.here / "upgrades.json").write_text(said)

    def times(self) -> list[str]:
        """What was asked, each time."""
        file = self.here / "times"
        return file.read_text().split() if file.exists() else []

    def asked(self) -> list[str]:
        return json.loads((self.here / "asked.json").read_text())

    def wrote(self, *, alive: bool = True, log: str = "==> Checking the system\n", **state) -> None:
        """The last installation's files, and its process."""
        (self.folder / "state.json").write_text(json.dumps({**RUN, **state}))
        (self.folder / "log").write_text(log, encoding="utf-8")
        process = self.proc / str(RUN["pid"])
        process.mkdir(parents=True, exist_ok=True)
        numbers = " ".join(str(n) for n in range(4, 22))  # the fields 4 to 21; the 22nd: its start
        start = RUN["pid_started"] if alive else "1"
        (process / "stat").write_text(f"4242 (python3 (a) b) S {numbers} {start} 23 24\n")

    def _connect(self) -> socket.socket:
        if self.answer is None:
            raise ConnectionRefusedError(111, "Connection refused")
        ours, theirs = socket.socketpair()

        def serve() -> None:
            with theirs, theirs.makefile("rb") as lines:
                self.requests.append(json.loads(lines.readline()))
                theirs.sendall(self.answer)

        threading.Thread(target=serve, daemon=True).start()
        return ours


@pytest.fixture
def admin(web, tmp_path):
    folder = tmp_path / "installer"
    folder.mkdir()
    web.installer = web.views.installer = FakeInstaller(folder)
    web.login()
    return web


def show(web, path):
    return read(web.browser.get(path))


def check(web, link=LINK):
    """“Next” on the first screen."""
    return show(web, SOFTWARE).press(web.browser, "Next", headers=ORIGIN, link=link)


def install(web, page, **changed):
    """“Install” on the second screen: the answer as it is (a redirection when it starts)."""
    _method, address, sent = page.form()
    return web.browser.post(urlsplit(address).path, headers=ORIGIN, data={**dict(sent), "action": "install", **changed})


# ----- the first screen: the link --------------------------------------------------------------------


def test_the_first_screen_is_cucms(admin):
    """Cisco Unified OS Administration > Software Upgrades > Install/Upgrade, with one field."""
    page = show(admin, SOFTWARE)
    assert page.title == "Software Installation/Upgrade" and page.status == [("info", "Status: Ready")]
    assert page.toolbar == page.bottom == ["Cancel", "Next"] and page.link("Cancel") == f"{BASE}/applications"
    assert list(page.groups) == ["Software Location"] and page.focus == "link" and page.related == []
    # Nothing is proposed: the administrator copies the link.
    assert page.values == {"Repository or Release Link": ""} and "- indicates required item." in page.root.text
    assert "darkponay" not in page.html and "voice-pdm" not in page.groups["Software Location"].text


def test_a_link_goes_to_voice_apps_install_as_it_was_typed(admin):
    admin.installer.finds(FOUND)
    assert check(admin, f"  {LINK}/releases#x\x00 ").status_code == 200
    assert admin.installer.asked() == ["--show", f"{LINK}/releases#x"]


def test_what_looks_like_an_option_is_only_a_link(admin):
    admin.installer.finds({"ok": False, "code": "link", "error": "This is not a link."})
    assert "This is not a link." in check(admin, "--folder=/tmp").root.text
    assert admin.installer.asked() == ["--show", "--folder=/tmp"]


@pytest.mark.parametrize("typed", ["", "   ", "https://github.com/" + "x" * 300])
def test_what_cannot_be_a_link_is_refused_here(admin, typed):
    page = check(admin, typed)
    assert page.status_code == 400 and page.problems["link"].startswith("Repository or Release Link")
    assert page.status == [("error", page.problems["link"])]
    assert not (admin.installer.here / "asked.json").exists()


@pytest.mark.parametrize("code", ["link", "file", "owner", "missing", "release", "notapp"])
def test_a_refused_link_is_marked_under_the_field(admin, code):
    admin.installer.finds({"ok": False, "code": code, "error": "Not <this> one."})
    page = check(admin)
    assert page.status_code == 400 and page.problems == {"link": "Not <this> one."}
    assert page.status == [("error", "Not <this> one.")] and "<this>" not in page.html
    assert page.values["Repository or Release Link"] == LINK and page.focus == "link"


@pytest.mark.parametrize("code", ["level", "network", "internal"])
def test_another_refusal_is_in_the_status_box(admin, code):
    admin.installer.finds({"ok": False, "code": code, "error": "GitHub does not answer: try again later."})
    page = check(admin)
    assert page.status_code == 503 and not page.problems and page.values["Repository or Release Link"] == LINK
    assert page.status == [("error", "GitHub does not answer: try again later.")]


@pytest.mark.parametrize("answer", ["", "Traceback", "[]", '{"ok": true}', '{"ok": false}'])
def test_an_answer_that_is_not_one(admin, answer, caplog):
    admin.installer.finds(answer)
    page = check(admin)
    assert page.status_code == 503 and page.status[0][1].startswith("The installer of this server does not answer (")
    assert "voice-apps-install --show" in caplog.text


def test_no_installer_and_a_slow_github(admin, monkeypatch):
    admin.installer.command = (str(admin.installer.here / "nowhere"),)
    assert "nowhere). Nothing was changed." in check(admin).status[0][1]
    monkeypatch.setattr(pages, "WAIT_SECONDS", 0.01)
    monkeypatch.setattr(admin.installer, "show", lambda link: time.sleep(0.2))
    slow = check(admin)
    assert slow.status_code == 503 and "GitHub is not answering yet. Nothing was changed." in slow.status[0][1]


# ----- the second screen: what is at the link --------------------------------------------------------


def shown(admin, **found):
    """The page, and its one line in the Status box."""
    admin.installer.finds({**FOUND, **found})
    page = check(admin)
    assert page.status_code == 200 and page.title == "Software Installation/Upgrade"
    [(kind, line)] = page.status
    assert (kind == "error") == ("What Restarts" not in page.groups) == ("Install" not in page.bottom)
    return page, line


def test_an_upgrade_is_shown_before_anything_is_installed(admin):
    page, line = shown(admin)
    assert line == "You are about to upgrade Phone Directories Manager from 0.2.0 to 0.3.0."
    restarts = {key: page.values.pop(key) for key in ("Phone Directories Manager", "Apache")}
    assert {**page.values, **restarts} == {
        "Application": "Phone Directories Manager (voice-pdm)", "Installed Version": "0.2.0", "Upgrade Version": "0.3.0",
        "Source": LINK, "Release": "v0.3.0 (the latest)", "Commit": COMMIT, **restarts}
    assert restarts["Phone Directories Manager"] == "It does not answer for a few seconds."
    assert restarts["Apache"].startswith("Only when the application's Apache files changed")
    sent = dict(page.form()[2])
    assert (sent["link"], sent["commit"]) == (LINK, COMMIT) and len(sent) + 1 <= 5  # software_install()'s max_fields
    assert page.toolbar == page.bottom == ["Cancel", "Install"] and page.link("Cancel") == f"{BASE}/applications"
    assert admin.installer.requests == []


def test_a_first_installation(admin):
    page, line = shown(admin, installed="", change="new")
    assert line == "You are about to install Phone Directories Manager 0.3.0. It is not on this server yet."
    assert page.values["Installed Version"] == "None" and page.values["Apache"].startswith("All the applications")
    assert "Asterisk" not in page.values and "Phone Directories Manager" not in page.values


def test_the_same_version_again(admin):
    page, line = shown(admin, version="0.2.0", change="same", latest=False)
    assert "0.2.0 is already installed. Install installs the same version again" in line
    assert page.values["Release"] == "v0.3.0 (not the latest)" and "Install" in page.bottom


def test_an_older_version_is_refused(admin):
    page, line = shown(admin, version="0.1.0", change="older")
    assert "0.1.0 is older than the version installed, 0.2.0: it cannot be installed over it. Nothing was changed." in line
    assert page.toolbar == page.bottom == ["Cancel", "Back"] and page.link("Back") == f"{BASE}/software"
    assert "/software/install" not in page.html


def test_a_repository_without_a_release_installs_its_branch(admin):
    page, _line = shown(admin, kind="branch", ref="main", latest=False)
    assert page.values["Release"] == "Branch main (this repository has no release yet)"
    _page, line = shown(admin, kind="branch", ref="main", change="older")
    assert line.endswith("Nothing was changed. This repository has no release yet: its branch main was read.")


def test_what_voice_apps_and_asterisk_restart(admin):
    page, _line = shown(admin, app="voice-apps", name="Voice Apps")
    assert page.values["Voice Apps Administration"].startswith("Everybody is logged out of every application.")
    page, _line = shown(admin, app="voice-stm", name="STM")
    said = page.values["Asterisk"]
    assert said.startswith("Only when its version changed.") and "cuts the calls in progress" in said
    page, _line = shown(admin, app="voice-stm", name="STM", change="new", installed="")
    assert page.values["Asterisk"].startswith("It is compiled first") and "cuts the calls" not in page.values["Asterisk"]


# ----- “Install” ---------------------------------------------------------------------------------------


def test_install_asks_for_what_the_page_showed(admin, caplog):
    page, _ = shown(admin)
    started = install(admin, page)
    assert started.status_code == 303 and started.headers["location"] == SITE + STATUS
    assert admin.installer.requests == [{"link": LINK, "commit": COMMIT, "who": END_USER}]
    assert f"{END_USER} started the installation of {LINK}" in caplog.text
    # A double click: once only, and the page follows it.
    admin.installer.wrote()
    again = install(admin, page)
    assert again.headers["location"] == SITE + STATUS and len(admin.installer.requests) == 1
    assert "This form was already sent" in show(admin, STATUS).root.text


def test_a_second_click_waits_for_the_first_one(admin, monkeypatch):
    """Else it would show the installation of before, or the first screen, and never the one that starts."""
    page, _ = shown(admin)
    asked = []

    def ask(link, commit, who):
        asked.append(link)
        time.sleep(0.4)  # systemd starts the installer
        admin.installer.wrote()

    monkeypatch.setattr(admin.installer, "ask", ask)
    data = dict(page.form()[2])
    browser = admin.browser

    async def click(client, after):
        await asyncio.sleep(after)
        answer = await client.post(f"{SOFTWARE}/install", data=data, headers=ORIGIN)
        return answer.headers["location"], (admin.installer.folder / "state.json").exists()

    async def clicks():  # in one event loop, as the service: each request of the usual test client has its own
        transport = httpx.ASGITransport(app=browser.app)
        async with httpx.AsyncClient(transport=transport, base_url=SITE, headers=browser.headers,
                                     cookies=browser.cookies) as client:
            return await asyncio.gather(click(client, 0), click(client, 0.1))

    assert asyncio.run(clicks()) == [(SITE + STATUS, True)] * 2 and asked == [LINK]


def test_next_may_be_clicked_twice(admin):
    """It changes nothing: the second answer, the one the browser shows, is the same."""
    admin.installer.finds(FOUND)
    page = show(admin, SOFTWARE)
    answers = [page.press(admin.browser, "Next", headers=ORIGIN, link=LINK) for _ in range(2)]
    assert [a.status_code for a in answers] == [200, 200] and all(a.values["Commit"] == COMMIT for a in answers)


def test_install_needs_the_form_of_this_site(admin):
    page, _ = shown(admin)
    assert install(admin, page, csrf="x").status_code == 403
    elsewhere = admin.browser.post(f"{SOFTWARE}/install", data={}, headers={"Origin": "https://evil.example"})
    assert elsewhere.status_code == 403 and admin.installer.requests == []


def test_one_installation_at_a_time(admin):
    page, _ = shown(admin)
    admin.installer.answer = b'{"ok": false, "code": "busy", "error": "One runs."}\n'
    admin.installer.wrote(started_by=APP_USER)
    assert install(admin, page).headers["location"] == SITE + STATUS
    assert show(admin, STATUS).status == [
        ("warning", "Your installation was not started."),
        ("warning", f"Another session is installing software (started by {APP_USER}): this page follows it.")]
    assert admin.browser.get(SOFTWARE).headers["location"] == SITE + STATUS  # the menu's entry follows it too


@pytest.mark.parametrize("answer, status, text", [
    (None, 503, "The installer of this server does not answer (voice-apps-install.socket). Nothing was changed."),
    (b"", 503, "did not say whether it started"),
    (b"junk\n", 503, "did not say whether it started"),
    (b'{"ok": false, "code": "request", "error": "Not a request."}\n', 503, "Not a request."),
    (b'{"ok": false, "code": "owner", "error": "Not this owner."}\n', 400, "Not this owner.")])
def test_an_installation_that_does_not_start(admin, answer, status, text):
    page, _ = shown(admin)
    admin.installer.answer = answer
    refused = read(install(admin, page))
    assert refused.status_code == status and refused.status[0][0] == "error" and text in refused.status[0][1]
    assert refused.values == {"Repository or Release Link": LINK}
    assert refused.problems == ({"link": text} if status == 400 else {})


# ----- “Installation Status” ----------------------------------------------------------------------------


def test_nothing_was_installed_yet(admin):
    assert admin.browser.get(STATUS).headers["location"] == SITE + SOFTWARE
    assert [key for key, _word in show(admin, "/voice-apps/applications").related] == ["software"]


def test_a_running_installation_is_followed(admin):
    admin.installer.wrote(log="==> Checking the system\n==> The Python environment\n")
    page = show(admin, STATUS)
    live = page.root.first(data_live=True)
    assert live.attrs["data-live"] == f"{BASE}/software/status?live=1" and live.attrs["data-every"] == "2"
    # Without scripts, the browser loads the page again; no “#”: the page Apache shows during voice-apps' restart could not
    # load such an address again.
    assert f'<noscript><meta http-equiv="refresh" content="2;url={BASE}/software/status?live=1"></noscript>' in page.html
    assert page.status == [("info", "The installation is in progress: this page follows it. It goes on if you leave.")]
    values = page.values
    assert values["Started"].startswith("2026-12-26 ") and values.pop("Started").endswith(f", by {END_USER}")
    assert values == {"Status": "Running", "Software": "Phone Directories Manager 0.3.0 (before: 0.2.0)",
                      "Source": f"{LINK}, release v0.3.0, commit 1a2b3c4d5e6f"}
    assert page.root.first("pre").text_as_is.strip() == "==> Checking the system\n==> The Python environment"
    assert page.toolbar == page.bottom == [] and page.related == [("applications", "Installed Applications")]
    admin.installer.wrote(app="voice-apps", name="Voice Apps")
    assert ("info", software.OWN_RESTART) in show(admin, STATUS).status


def test_the_browser_may_read_the_followed_page_again_and_no_other(admin):
    admin.installer.wrote()
    answer = admin.browser.get(STATUS)
    calls = answer.headers["content-security-policy"].split("connect-src ")[1].split(";")[0].split()
    assert calls == [f"{BASE}/session", f"{BASE}/session/keepalive", f"{BASE}/software/status"]


def test_a_page_that_loads_itself_again_does_not_keep_the_session(admin):
    admin.installer.wrote()
    admin.session.seen -= 100
    seen = admin.session.seen
    assert admin.browser.get(STATUS + "?live=1").status_code == 200 and admin.session.seen == seen
    assert admin.browser.get(STATUS).status_code == 200 and admin.session.seen > seen


def test_what_the_session_has_to_say_waits_for_the_end(admin):
    """The page is read again every 2 seconds: a line that is said once would go away before anybody reads it."""
    admin.installer.wrote()
    admin.session.flash.append(("warning", "Your installation was not started."))
    for path in (STATUS, STATUS + "?live=1", STATUS + "?live=1"):
        assert ("warning", "Your installation was not started.") in show(admin, path).status
    tokens = len(admin.session.forms)
    for _ in range(30):
        admin.browser.get(STATUS + "?live=1")
    assert len(admin.session.forms) == tokens  # the forms open in other tabs still work


def test_a_complete_installation(admin):
    admin.installer.wrote(**ENDED, notes=["/etc/voice-pdm/x.conf: kept as it is"], alive=False)
    page = show(admin, STATUS)
    assert page.root.first(data_live=True) is None and "software/status?live=1" not in page.html
    assert page.status == [
        ("warning", "/etc/voice-pdm/x.conf: kept as it is"),
        ("info", "Installation successful: Phone Directories Manager 0.3.0 is installed and running.")]
    assert page.values["Status"] == "Complete" and page.values["Duration"] == "1 min 12 s"
    assert page.toolbar == page.bottom == ["Finish"] and page.link("Finish") == f"{BASE}/applications"
    assert admin.browser.get(SOFTWARE).status_code == 200  # the next one can start
    assert show(admin, "/voice-apps/applications").related[0] == ("installation", "Installation Status")
    assert admin.browser.get("/voice-apps/go?to=installation").headers["location"] == SITE + STATUS
    assert admin.browser.get("/voice-apps/go?to=software").headers["location"] == SITE + SOFTWARE


@pytest.mark.parametrize("state, text", [
    ({"changed": False, "reason": "error: it broke"}, "0.3.0 failed: it broke. Nothing was changed."),
    ({"changed": False, "reason": "This version changed on GitHub since it was shown. Nothing was changed."},
     "0.3.0 failed: This version changed on GitHub since it was shown. Nothing was changed."),
    ({"changed": False, "reason": "", "to_version": ""}, "Phone Directories Manager failed. Nothing was changed."),
    ({"put_back": True}, "it broke. Phone Directories Manager 0.2.0 was put back and is running."),
    ({"put_back": False, "backup": "/var/backups/x"},
     "could not be put back: Phone Directories Manager does not run. Its copy is on the server, in /var/backups/x."),
    ({"put_back": False}, "Phone Directories Manager does not run."),
    ({"notes": ["It runs: it is not undone. Install it again."]}, "0.3.0 failed: it broke."),
    ({}, "it broke. Check Phone Directories Manager in Installed Applications, then install it again.")])
def test_a_failed_installation_says_what_runs_now(admin, state, text):
    admin.installer.wrote(**{**ENDED, "state": "failed", "reason": "it broke.", **state})
    page = show(admin, STATUS)
    assert page.status[0][0] == "error" and page.status[0][1].endswith(text)
    assert [line for _kind, line in page.status[1:]] == state.get("notes", [])
    assert page.values["Status"].endswith("Failed") and page.bottom == ["Finish"]


def test_an_interrupted_installation_does_not_run_for_ever(admin):
    """The server restarted: no process has this number, or another one has it (it started at another time)."""
    admin.installer.wrote(alive=False)
    page = show(admin, STATUS)
    assert page.values["Status"].endswith("Interrupted") and "0.3.0 was interrupted (the server restarted" in page.status[0][1]
    assert admin.browser.get(SOFTWARE).status_code == 200
    (admin.installer.proc / "4242" / "stat").unlink()
    page = show(admin, STATUS)
    assert page.values["Status"].endswith("Interrupted") and page.root.first(data_live=True) is None
    assert page.bottom == ["Finish"]


def test_an_installation_that_ends_while_it_is_read_is_not_interrupted(admin, monkeypatch):
    admin.installer.wrote(alive=False)

    def gone(run):
        admin.installer.wrote(**ENDED, alive=False)
        return False

    monkeypatch.setattr(admin.installer, "_alive", gone)
    assert admin.installer.last().state == "complete"


@pytest.mark.parametrize("written", [
    {"state": "failed"}, {"state": "complete", "new": {"x": 1}, "notes": "one", "pid": None, "commit": 5, "name": None},
    {"state": "something else"}, {"id": "x"}])
def test_the_state_of_another_version_can_be_read(admin, written):
    """Voice Apps upgrades itself: the version before wrote it, or the one put back."""
    (admin.installer.folder / "state.json").write_text(json.dumps(written))
    page = show(admin, STATUS)
    assert page.status_code == 200 and "the application" in page.root.text and "(empty)" in page.root.first("pre").text


@pytest.mark.parametrize("written", ["", "[]", "{", "{}"])
def test_a_state_that_cannot_be_read_is_none(admin, written):
    (admin.installer.folder / "state.json").write_text(written)
    assert admin.browser.get(STATUS).headers["location"] == SITE + SOFTWARE


def test_the_log_is_shown_as_text(admin):
    admin.installer.wrote(log="first line\n" + "x" * 99 + "\n<script>alert(1)</script>\x1b[0m\tend\r\n\x00")
    page = show(admin, STATUS)
    log = page.root.first("pre").text_as_is
    assert "<script>alert(1)</script>[0m\tend" in log and "first line" in log and "<script>alert" not in page.html
    # Only its end, from a whole line.
    admin.installer.wrote(log="".join(f"line {n}\n" for n in range(20000)))
    text = admin.installer.log_text()
    assert len(text) <= software.LOG_SHOWN and text.endswith("line 19999\n") and re.match(r"line \d+\n", text)


# ----- voice-apps' own upgrade: everybody is logged out before its end ----------------------------------


def soon(**ago):
    return (datetime.now(UTC) - timedelta(**ago)).isoformat()


def test_a_restart_is_told_on_the_login_page(web):
    web.browser.cookies.set(views.COOKIE, "a-session-of-before")
    assert web.browser.get(STATUS + "?live=1").headers["location"] == SITE + "/?app=voice-apps&expired=1"
    assert "Voice Apps was restarted. Please log in again." in web.browser.get("/?app=voice-apps&expired=1").text
    web.views._started -= sessions.IDLE_SECONDS + 1
    assert "Your session has expired" in web.browser.get("/?app=voice-apps&expired=1").text


@pytest.mark.parametrize("state, app, to", [
    ({}, "voice-apps", STATUS),
    ({**ENDED, "ended_at": soon(minutes=5)}, "voice-apps", STATUS),
    ({**ENDED, "ended_at": soon(minutes=31)}, "voice-apps", "/voice-apps/about"),
    ({"started_at": soon(minutes=5), "alive": False}, "voice-apps", STATUS),  # interrupted
    ({"started_by": APP_USER}, "voice-apps", "/voice-apps/about"),  # somebody else's
    ({}, "voice-pdm", "/pdm/about")])
def test_after_the_login_the_installation_is_shown_to_who_started_it(admin, state, app, to):
    admin.installer.wrote(**state)
    logged = admin.login(app=app, browser=admin.new_browser())
    assert logged.status_code == 303 and logged.headers["location"] == SITE + to
    assert views.COOKIE in logged.headers["set-cookie"]


def test_every_administrator_can_follow_it_and_nobody_else(admin):
    admin.installer.wrote()
    other = admin.new_browser("192.0.2.11")
    for path in (SOFTWARE, STATUS):
        assert other.get(path).headers["location"] == SITE + "/?app=voice-apps"
    assert other.post(f"{SOFTWARE}/install", data={"link": LINK, "commit": COMMIT}, headers=ORIGIN).status_code == 303
    assert admin.installer.requests == []
    admin.login(APP_USER, APP_PASSWORD, browser=other)
    assert "Another session is installing software (started by bjones)" in read(other.get(STATUS)).status[0][1]


# ----- the parts ------------------------------------------------------------------------------------------


def test_the_real_command_and_files():
    installer = Installer()
    assert installer.command == ("/usr/bin/python3", "-I", "/usr/local/sbin/voice-apps-install")
    assert installer.folder == Path("/var/lib/voice-apps-install") and software.SOCKET == "/run/voice-apps-install.sock"
    assert software.SHOW_SECONDS > pages.WAIT_SECONDS


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="no Unix socket here")
def test_the_real_socket(tmp_path, monkeypatch):
    monkeypatch.setattr(software, "SOCKET", str(tmp_path / "s"))
    assert Installer().ask(LINK, COMMIT, "x") == Refusal("internal", software.NO_INSTALLER.format(
        what="voice-apps-install.socket"))
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(tmp_path / "s"))
        server.listen()

        def serve():
            with server.accept()[0] as client:
                client.recv(4096)
                client.sendall(b'{"ok": true, "id": "1"}\n')

        threading.Thread(target=serve, daemon=True).start()
        assert Installer().ask(LINK, COMMIT, "x") is None


def test_durations_and_names_without_everything():
    assert Installation(started_at="2026-12-26T09:20:00", ended_at="2026-12-26T09:20:59+00:00").duration == "59 s"
    assert Installation(started_at="junk", ended_at="").duration == "" and not Installation().recent
    assert Installation(link=LINK).source == LINK and Installation(app="voice-pdm").software == "voice-pdm"
    found = Found(**{k: v for k, v in FOUND.items() if k in Found.__dataclass_fields__})
    assert found.status[0] == "warning"


def test_the_pages_say_where_applications_are_installed(admin):
    page = show(admin, "/voice-apps/applications")
    assert ("software", "Install/Upgrade") in page.related and len(page.rows) == 4  # Voice Apps too
    for file in admin.installed.folder.iterdir():
        file.unlink()
    admin.clock[0] += 60
    empty = show(admin, "/voice-apps/applications")
    assert [row[0] for row in empty.rows] == ["Voice Apps Administration"]
    assert empty.status == [("info", "No application is installed. Install one in Software Upgrades > Install/Upgrade.")]
    assert ("software", "Install/Upgrade") in empty.related


def test_both_pages_open_the_same_help(admin):
    admin.installer.wrote(**ENDED)
    for path in (SOFTWARE, STATUS):
        assert ("This Page", f"{BASE}/help/software") in show(admin, path).menus["Help"]
    assert onlinehelp.HELP.topics["software"].title == "Install/Upgrade"


def test_the_page_shown_without_the_service_loads_itself_again():
    """share/index.html, Apache's answer while the service restarts: it reloads the address it is shown at."""
    page = (Path(__file__).resolve().parents[1] / "share" / "index.html").read_text(encoding="utf-8")
    assert '<meta http-equiv="refresh" content="5">' in page
    assert "If it is being upgraded, this page opens the login page by itself in a moment." in page
