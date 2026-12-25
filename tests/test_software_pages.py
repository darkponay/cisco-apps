"""Software Upgrades > Install/Upgrade (web/software.py): the link, what is at it, and “Installation Status”. What installs,
cisco-apps-install, is a fake here: a small script for “--show”, a pair of sockets, and files in a temporary folder."""

import asyncio
import json
import re
import socket
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from ciscoapps.web import onlinehelp, sessions, software, views
from ciscoapps.web.software import Found, Installation, Installer, Refusal
from tests.fakes import APP_PASSWORD, APP_USER, BASE, END_USER, ORIGIN, SITE, hidden, text_of

SOFTWARE, STATUS = "/cisco-apps/software", "/cisco-apps/software/status"
LINK = "https://github.com/darkponay/cisco-pdm"
COMMIT = "1a2b3c4d5e6f" + "0" * 28
FOUND = {"ok": True, "app": "cisco-pdm", "name": "Cisco Phone Directories Manager", "link": LINK, "kind": "release",
         "ref": "v0.3.0", "latest": True, "commit": COMMIT, "version": "0.3.0", "installed": "0.2.0", "change": "newer",
         "level_needed": 7, "level": 7}
RUN = {"id": "20261226-092000", "app": "cisco-pdm", "name": "Cisco Phone Directories Manager", "from_version": "0.2.0",
       "to_version": "0.3.0", "link": LINK, "kind": "release", "ref": "v0.3.0", "commit": COMMIT,
       "started_at": "2026-12-26T09:20:00+00:00", "ended_at": "", "started_by": END_USER, "state": "running", "reason": "",
       "changed": False, "put_back": None, "backup": "", "notes": [], "pid": 4242, "pid_started": "987654"}
ENDED = {"state": "complete", "ended_at": "2026-12-26T09:21:12+00:00", "changed": True}
SCRIPT = """\
import json, pathlib, sys
here = pathlib.Path(__file__).parent
(here / "asked.json").write_text(json.dumps(sys.argv[1:]))
answer = (here / "answer.json").read_text()
print(answer)
sys.exit(0 if '"ok": true' in answer else 1)
"""


class FakeInstaller(Installer):
    """cisco-apps-install as the pages see it."""

    def __init__(self, folder: Path) -> None:
        self.here = folder
        script = folder / "cisco-apps-install"
        script.write_text(SCRIPT, encoding="utf-8")
        super().__init__((sys.executable, "-I", "-S", str(script)), folder / "state", folder / "proc")
        self.folder.mkdir()
        self.answer = b'{"ok": true, "id": "1"}\n'  # the socket's; None: nobody listens
        self.requests: list[dict] = []

    def finds(self, answer) -> None:
        """What “--show” prints."""
        (self.here / "answer.json").write_text(answer if isinstance(answer, str) else json.dumps(answer))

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


def check(web, link=LINK, **data):
    """“Next” on the first screen."""
    page = web.browser.get(SOFTWARE)
    return web.browser.post(f"{SOFTWARE}/check", headers=ORIGIN, data={
        **{n: hidden(page, n) for n in ("csrf", "form")}, "link": link, **data})


def install(web, page, **data):
    """“Install” on the second screen."""
    return web.browser.post(f"{SOFTWARE}/install", headers=ORIGIN, data={
        **{n: hidden(page, n) for n in ("csrf", "form", "link", "commit")}, **data})


# ----- the first screen: the link --------------------------------------------------------------------


def test_the_first_screen_is_cucms(admin):
    """Cisco Unified OS Administration > Software Upgrades > Install/Upgrade, with one field."""
    page = admin.browser.get(SOFTWARE)
    parts = ['class="menubar"', ">System<", ">Software Upgrades<", ">Install/Upgrade</a>", ">Help<",
             "<h2>Software Installation/Upgrade</h2>", 'ci-cancel"></span>Cancel</a>', 'ci-next"></span>Next</button>',
             "<legend>Status</legend>", "Status: Ready", "<legend>Software Location</legend>",
             'Repository or Release Link</label><span class="ci-required"', 'class="buttonbar"',
             'class="cuesbutton">Cancel</a><button type="submit" form="pageform" class="formbutton">Next</button>',
             "- indicates required item."]
    at = [page.text.index(part) for part in parts]
    assert at == sorted(at) and 'class="jumpmenu"' not in page.text
    assert page.text.count(f'href="{BASE}/applications" class=') == 2  # “Cancel”, in the toolbar and below
    assert len(re.findall(r'<input id="[^"]+" name="[^"]+" type="text"', page.text)) == 1
    # Nothing is proposed: the administrator copies the link.
    assert "darkponay" not in page.text and "cisco-pdm" not in page.text.split("<main")[1]


def test_a_link_goes_to_cisco_apps_install_as_it_was_typed(admin):
    admin.installer.finds(FOUND)
    assert check(admin, f"  {LINK}/releases#x\x00 ").status_code == 200
    assert admin.installer.asked() == ["--show", f"{LINK}/releases#x"]


def test_what_looks_like_an_option_is_only_a_link(admin):
    admin.installer.finds({"ok": False, "code": "link", "error": "This is not a link."})
    assert "This is not a link." in check(admin, "--folder=/tmp").text
    assert admin.installer.asked() == ["--show", "--folder=/tmp"]


@pytest.mark.parametrize("typed", ["", "   ", "https://github.com/" + "x" * 300])
def test_what_cannot_be_a_link_is_refused_here(admin, typed):
    page = check(admin, typed)
    assert page.status_code == 400 and "1 value to correct" in page.text and '<ul class="problems"><li>' in page.text
    assert not (admin.installer.here / "asked.json").exists()


@pytest.mark.parametrize("code", ["link", "file", "owner", "missing", "release", "notapp"])
def test_a_refused_link_is_marked_under_the_field(admin, code):
    admin.installer.finds({"ok": False, "code": code, "error": "Not <this> one."})
    page = check(admin)
    assert page.status_code == 400 and "1 value to correct (marked under the fields)." in page.text
    assert '<ul class="problems"><li>Not &lt;this&gt; one.</li></ul>' in page.text and f'value="{LINK}"' in page.text


@pytest.mark.parametrize("code", ["level", "network", "internal"])
def test_another_refusal_is_in_the_status_box(admin, code):
    admin.installer.finds({"ok": False, "code": code, "error": "GitHub does not answer: try again later."})
    page = check(admin)
    assert page.status_code == 503 and 'class="problems"' not in page.text and f'value="{LINK}"' in page.text
    assert re.search(r'ci-error"></span></td><td>GitHub does not answer: try again later\.</td>', page.text)


@pytest.mark.parametrize("answer", ["", "Traceback", "[]", '{"ok": true}', '{"ok": false}'])
def test_an_answer_that_is_not_one(admin, answer, caplog):
    admin.installer.finds(answer)
    page = check(admin)
    assert page.status_code == 503 and "The installer of this server does not answer (" in page.text
    assert "cisco-apps-install --show" in caplog.text


def test_no_installer_and_a_slow_github(admin, monkeypatch):
    admin.installer.command = (str(admin.installer.here / "nowhere"),)
    assert "nowhere). Nothing was changed." in check(admin).text
    monkeypatch.setattr(views, "REFRESH_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(admin.installer, "show", lambda link: time.sleep(0.2))
    slow = check(admin)
    assert slow.status_code == 503 and "GitHub is not answering yet. Nothing was changed." in slow.text


# ----- the second screen: what is at the link --------------------------------------------------------


def shown(admin, **found):
    admin.installer.finds({**FOUND, **found})
    page = check(admin)
    assert page.status_code == 200 and "<h2>Software Installation/Upgrade</h2>" in page.text
    return page, text_of(page).split("Status ", 1)[1]


def test_an_upgrade_is_shown_before_anything_is_installed(admin):
    page, text = shown(admin)
    assert "You are about to upgrade Cisco Phone Directories Manager from 0.2.0 to 0.3.0." in text
    assert (f"Application: Cisco Phone Directories Manager (cisco-pdm) Installed Version: 0.2.0 Upgrade Version: 0.3.0 "
            f"Source: {LINK} Release: v0.3.0 (the latest) Commit: {COMMIT} What Restarts Cisco Phone Directories Manager: "
            "it does not answer for a few seconds. Apache: only when") in text
    assert (hidden(page, "link"), hidden(page, "commit")) == (LINK, COMMIT)
    assert ">Install</button>" in page.text and f'<a href="{BASE}/applications" class="cuesbutton">Cancel</a>' in page.text
    assert admin.installer.requests == []


def test_a_first_installation(admin):
    page, text = shown(admin, installed="", change="new")
    assert "You are about to install Cisco Phone Directories Manager 0.3.0. It is not on this server yet." in text
    assert "Installed Version: none" in text and "What Restarts Apache: all the applications" in text
    assert "Asterisk" not in text and ">Install</button>" in page.text


def test_the_same_version_again(admin):
    page, text = shown(admin, version="0.2.0", change="same", latest=False)
    assert "0.2.0 is already installed. “Install” installs the same version again" in text
    assert "Release: v0.3.0 (not the latest)" in text and ">Install</button>" in page.text


def test_an_older_version_is_refused(admin):
    page, text = shown(admin, version="0.1.0", change="older")
    assert "0.1.0 is older than the version installed, 0.2.0: it cannot be installed over it. Nothing was changed." in text
    assert "What Restarts" not in text and ">Install</button>" not in page.text and "ci-error" in page.text
    assert f'<a href="{BASE}/software" class="cuesbutton">Back</a>' in page.text


def test_a_repository_without_a_release_installs_its_branch(admin):
    _, text = shown(admin, kind="branch", ref="main", latest=False)
    assert "Release: Branch main (this repository has no release yet) Commit:" in text
    _, text = shown(admin, kind="branch", ref="main", change="older")
    assert "Nothing was changed. This repository has no release yet: its branch main was read." in text


def test_what_cisco_apps_and_asterisk_restart(admin):
    _, text = shown(admin, app="cisco-apps", name="Cisco Apps")
    assert "What Restarts Cisco Apps Administration: every administrator is logged out of every application." in text
    _, text = shown(admin, app="cisco-stm", name="Cisco STM")
    assert "Asterisk: only when its version changed." in text and "cuts the calls in progress" in text
    _, text = shown(admin, app="cisco-stm", name="Cisco STM", change="new", installed="")
    assert "Asterisk: it is compiled first" in text and "cuts the calls" not in text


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
    assert "This form was already sent" in admin.browser.get(STATUS).text


def test_a_second_click_waits_for_the_first_one(admin, monkeypatch):
    """Else it would show the installation of before, or the first screen, and never the one that starts."""
    page, _ = shown(admin)
    asked = []

    def ask(link, commit, who):
        asked.append(link)
        time.sleep(0.4)  # systemd starts the installer
        admin.installer.wrote()

    monkeypatch.setattr(admin.installer, "ask", ask)
    data = {name: hidden(page, name) for name in ("csrf", "form", "link", "commit")}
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
    page = admin.browser.get(SOFTWARE)
    data = {"csrf": hidden(page, "csrf"), "form": hidden(page, "form"), "link": LINK}
    answers = [admin.browser.post(f"{SOFTWARE}/check", headers=ORIGIN, data=data) for _ in range(2)]
    assert [a.status_code for a in answers] == [200, 200] and all(COMMIT in a.text for a in answers)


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
    text = text_of(admin.browser.get(STATUS))
    assert (f"Another session is installing software (started by {APP_USER}): this page follows it. Yours was not started. "
            "Installation Status") in text
    assert admin.browser.get(SOFTWARE).headers["location"] == SITE + STATUS  # the menu's entry follows it too


@pytest.mark.parametrize("answer, status, text", [
    (None, 503, "The installer of this server does not answer (cisco-apps-install.socket). Nothing was changed."),
    (b"", 503, "did not say whether it started"),
    (b"junk\n", 503, "did not say whether it started"),
    (b'{"ok": false, "code": "request", "error": "Not a request."}\n', 503, "Not a request."),
    (b'{"ok": false, "code": "owner", "error": "Not this owner."}\n', 400, '<ul class="problems"><li>Not this owner.')])
def test_an_installation_that_does_not_start(admin, answer, status, text):
    page, _ = shown(admin)
    admin.installer.answer = answer
    refused = install(admin, page)
    assert refused.status_code == status and text in refused.text and f'value="{LINK}"' in refused.text


# ----- “Installation Status” ----------------------------------------------------------------------------


def test_nothing_was_installed_yet(admin):
    assert admin.browser.get(STATUS).headers["location"] == SITE + SOFTWARE
    assert "Related Links" not in admin.browser.get("/cisco-apps/applications").text


def test_a_running_installation_is_followed(admin):
    admin.installer.wrote(log="==> Checking the system\n==> The Python environment\n")
    page = admin.browser.get(STATUS)
    # No “#”: the page Apache shows during cisco-apps' restart could not load such an address again.
    assert f'<meta http-equiv="refresh" content="5;url={BASE}/software/status?live=1">' in page.text
    text = text_of(page)
    assert "The installation is in progress: this page follows it. It goes on if you leave." in text
    assert (f"Status: Running Software: Cisco Phone Directories Manager 0.3.0 (before: 0.2.0) Source: {LINK}, "
            "release v0.3.0, commit 1a2b3c4d5e6f Started: 2026-12-26 ") in text
    assert f", by {END_USER}" in text and "Duration:" not in text and "Cisco Apps restarts" not in text
    assert "<pre>==&gt; Checking the system\n==&gt; The Python environment\n</pre>" in page.text
    assert ">Finish</a>" not in page.text and page.text.count("<script") == 1
    admin.installer.wrote(app="cisco-apps", name="Cisco Apps")
    assert "Cisco Apps restarts before the end: the login page then opens." in text_of(admin.browser.get(STATUS))


def test_a_page_that_loads_itself_again_does_not_keep_the_session(admin):
    admin.installer.wrote()
    admin.session.seen -= 100
    seen = admin.session.seen
    assert admin.browser.get(STATUS + "?live=1").status_code == 200 and admin.session.seen == seen
    assert admin.browser.get(STATUS).status_code == 200 and admin.session.seen > seen


def test_a_complete_installation(admin):
    admin.installer.wrote(**ENDED, notes=["/etc/cisco-pdm/x.conf: kept as it is"], alive=False)
    page = admin.browser.get(STATUS)
    text = text_of(page)
    assert "http-equiv=\"refresh\" content=\"5" not in page.text
    assert "Installation successful: Cisco Phone Directories Manager 0.3.0 is installed and running." in text
    assert "/etc/cisco-pdm/x.conf: kept as it is" in text and "Duration: 1 min 12 s" in text and "Status: Complete" in text
    assert f'<a href="{BASE}/applications" class="cuesbutton">Finish</a>' in page.text
    assert admin.browser.get(SOFTWARE).status_code == 200  # the next one can start
    linked = admin.browser.get("/cisco-apps/applications").text
    assert '<option value="installation" selected>Installation Status</option>' in linked
    assert admin.browser.get("/cisco-apps/go?to=installation").headers["location"] == SITE + STATUS
    assert admin.browser.get("/cisco-apps/go?to=software").headers["location"] == SITE + SOFTWARE


@pytest.mark.parametrize("state, text", [
    ({"changed": False, "reason": "error: it broke"}, "0.3.0 failed: it broke. Nothing was changed."),
    ({"changed": False, "reason": "This version changed on GitHub since it was shown. Nothing was changed."},
     "0.3.0 failed: This version changed on GitHub since it was shown. Nothing was changed. Installation Status"),
    ({"changed": False, "reason": "", "to_version": ""}, "Cisco Phone Directories Manager failed. Nothing was changed."),
    ({"put_back": True}, "it broke. Cisco Phone Directories Manager 0.2.0 was put back and is running."),
    ({"put_back": False, "backup": "/var/backups/x"},
     "could not be put back: Cisco Phone Directories Manager does not run. Its copy is on the server, in /var/backups/x."),
    ({"put_back": False}, "Cisco Phone Directories Manager does not run. Installation Status"),
    ({"notes": ["It runs: it is not undone. Install it again."]}, "0.3.0 failed: it broke. It runs: it is not undone."),
    ({}, "it broke. Check Cisco Phone Directories Manager in Installed Applications, then install it again.")])
def test_a_failed_installation_says_what_runs_now(admin, state, text):
    admin.installer.wrote(**{**ENDED, "state": "failed", "reason": "it broke.", **state})
    page = admin.browser.get(STATUS)
    assert text in text_of(page) and "Status: Failed" in text_of(page) and "ci-error" in page.text
    assert ">Finish</a>" in page.text


def test_an_interrupted_installation_does_not_run_for_ever(admin):
    """The server restarted: no process has this number, or another one has it (it started at another time)."""
    admin.installer.wrote(alive=False)
    text = text_of(admin.browser.get(STATUS))
    assert "Status: Interrupted" in text and "0.3.0 was interrupted (the server restarted" in text
    assert admin.browser.get(SOFTWARE).status_code == 200
    (admin.installer.proc / "4242" / "stat").unlink()
    page = admin.browser.get(STATUS)
    assert "Status: Interrupted" in text_of(page) and 'content="5;' not in page.text and ">Finish</a>" in page.text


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
    """Cisco Apps upgrades itself: the version before wrote it, or the one put back."""
    (admin.installer.folder / "state.json").write_text(json.dumps(written))
    page = admin.browser.get(STATUS)
    assert page.status_code == 200 and "the application" in page.text and "(empty)" in page.text


@pytest.mark.parametrize("written", ["", "[]", "{", "{}"])
def test_a_state_that_cannot_be_read_is_none(admin, written):
    (admin.installer.folder / "state.json").write_text(written)
    assert admin.browser.get(STATUS).headers["location"] == SITE + SOFTWARE


def test_the_log_is_shown_as_text(admin):
    admin.installer.wrote(log="first line\n" + "x" * 99 + "\n<script>alert(1)</script>\x1b[0m\tend\r\n\x00")
    page = admin.browser.get(STATUS).text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;[0m\tend\n</pre>" in page and "first line" in page
    # Only its end, from a whole line.
    admin.installer.wrote(log="".join(f"line {n}\n" for n in range(20000)))
    text = admin.installer.log_text()
    assert len(text) <= software.LOG_SHOWN and text.endswith("line 19999\n") and re.match(r"line \d+\n", text)


# ----- cisco-apps' own upgrade: everybody is logged out before its end ----------------------------------


def soon(**ago):
    return (datetime.now(UTC) - timedelta(**ago)).isoformat()


def test_a_restart_is_told_on_the_login_page(web):
    web.browser.cookies.set(views.COOKIE, "a-session-of-before")
    assert web.browser.get(STATUS + "?live=1").headers["location"] == SITE + "/?app=cisco-apps&expired=1"
    assert "Cisco Apps was restarted. Please log in again." in web.browser.get("/?app=cisco-apps&expired=1").text
    web.views._started -= sessions.IDLE_SECONDS + 1
    assert "Your session has expired" in web.browser.get("/?app=cisco-apps&expired=1").text


@pytest.mark.parametrize("state, app, to", [
    ({}, "cisco-apps", STATUS),
    ({**ENDED, "ended_at": soon(minutes=5)}, "cisco-apps", STATUS),
    ({**ENDED, "ended_at": soon(minutes=31)}, "cisco-apps", "/cisco-apps/about"),
    ({"started_at": soon(minutes=5), "alive": False}, "cisco-apps", STATUS),  # interrupted
    ({"started_by": APP_USER}, "cisco-apps", "/cisco-apps/about"),  # somebody else's
    ({}, "cisco-pdm", "/pdm/about")])
def test_after_the_login_the_installation_is_shown_to_who_started_it(admin, state, app, to):
    admin.installer.wrote(**state)
    logged = admin.login(app=app, browser=admin.new_browser())
    assert logged.status_code == 303 and logged.headers["location"] == SITE + to
    assert views.COOKIE in logged.headers["set-cookie"]


def test_every_administrator_can_follow_it_and_nobody_else(admin):
    admin.installer.wrote()
    other = admin.new_browser("192.0.2.11")
    for path in (SOFTWARE, STATUS):
        assert other.get(path).headers["location"] == SITE + "/?app=cisco-apps"
    assert other.post(f"{SOFTWARE}/install", data={"link": LINK, "commit": COMMIT}, headers=ORIGIN).status_code == 303
    assert admin.installer.requests == []
    admin.login(APP_USER, APP_PASSWORD, browser=other)
    assert "Another session is installing software (started by bjones)" in other.get(STATUS).text


# ----- the parts ------------------------------------------------------------------------------------------


def test_the_real_command_and_files():
    installer = Installer()
    assert installer.command == ("/usr/bin/python3", "-I", "/usr/local/sbin/cisco-apps-install")
    assert installer.folder == Path("/var/lib/cisco-apps-install") and software.SOCKET == "/run/cisco-apps-install.sock"
    assert software.SHOW_SECONDS > views.REFRESH_WAIT_SECONDS


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="no Unix socket here")
def test_the_real_socket(tmp_path, monkeypatch):
    monkeypatch.setattr(software, "SOCKET", str(tmp_path / "s"))
    assert Installer().ask(LINK, COMMIT, "x") == Refusal("internal", software.NO_INSTALLER.format(
        what="cisco-apps-install.socket"))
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
    assert Installation(link=LINK).source == LINK and Installation(app="cisco-pdm").software == "cisco-pdm"
    found = Found(**{k: v for k, v in FOUND.items() if k in Found.__dataclass_fields__})
    assert found.status[0] == "warning"


def test_the_pages_say_where_applications_are_installed(admin):
    page = admin.browser.get("/cisco-apps/applications")
    assert "Applications are installed and upgraded in Software Upgrades > Install/Upgrade" in text_of(page)
    for file in admin.installed.folder.iterdir():
        file.unlink()
    admin.clock[0] += 60
    empty = admin.browser.get("/cisco-apps/applications")
    text = text_of(empty)
    assert "No application is installed. Applications are installed in Software Upgrades > Install/Upgrade ." in text
    assert f'<a href="{BASE}/software">Software Upgrades > Install/Upgrade</a>' in empty.text
    assert empty.text.count("Software Upgrades > Install/Upgrade") == 1


def test_both_pages_open_the_same_help(admin):
    admin.installer.wrote(**ENDED)
    for path in (SOFTWARE, STATUS):
        assert f'{BASE}/help/software" target="HelpSystem" class="help-this-page"' in admin.browser.get(path).text
    assert onlinehelp.TOPICS["software"].title == "Install/Upgrade"


def test_the_page_shown_without_the_service_loads_itself_again():
    """share/index.html, Apache's answer while the service restarts: it reloads the address it is shown at."""
    page = (Path(__file__).resolve().parents[1] / "share" / "index.html").read_text(encoding="utf-8")
    assert '<meta http-equiv="refresh" content="5">' in page
    assert "If it is being upgraded, this page opens the login page by itself in a moment." in page
