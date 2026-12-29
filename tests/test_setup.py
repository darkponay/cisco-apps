"""The setup wizard (web/setup.py) and the command line (cli.py)."""

import asyncio
import re
import ssl

import httpx
import pytest
import uvicorn
from voiceapps_client import texts
from voiceapps_client.reading import read

from tests.fakes import (
    API_PASSWORD,
    API_USER,
    BASE,
    END_USER,
    ORIGIN,
    PUBLISHER,
    SECRETS,
    SITE,
    SUPER,
    FakeCucm,
)
from voiceapps import cli, server
from voiceapps.store import Store
from voiceapps.web import certs, fields, sessions, setup
from voiceapps.web.setup import SETUP_COOKIE

SETUP = "/voice-apps/setup"


def open_wizard(service, browser=None, code=None):
    code = code or service.store.new_setup_code()
    return (browser or service.browser).post(SETUP, data={"code": code}, headers=ORIGIN)


def show(service, path=""):
    return read(service.browser.get(SETUP + path))


def step(service, path, word="Next", **typed):
    """This button of the step as it is now, with these fields typed."""
    return show(service, path).press(service.browser, word, headers=ORIGIN, **typed)


def twice(password):
    return {"password": password, "password_confirm": password}


def cucm(**more):
    """What is typed in the step “CUCM”."""
    return {"cucm_publisher": PUBLISHER, "cucm_api_user": API_USER, "cucm_axl_version": "15.0", "cucm_ca_pem": "",
            **twice(API_PASSWORD), **more}


def at(service, path):
    """Where this step sends a browser that may not see it yet."""
    return service.browser.get(SETUP + path).headers["location"].removeprefix(BASE)


def test_before_the_setup_every_page_opens_the_wizard(fresh):
    for path in ("/", "/?app=voice-pdm", "/voice-apps/about", "/voice-apps/settings/cucm", "/voice-apps/help/"):
        assert fresh.browser.get(path).headers["location"] == BASE + "/setup", path
    assert fresh.login().headers["location"] == BASE + "/setup"
    page = show(fresh)
    assert page.status_code == 200 and "not linked to CUCM yet" in page.root.text and page.menus == {}
    assert page.toolbar == page.bottom == ["Next"] and page.focus == "code"
    # Nobody has a session: the form has nothing but the code.
    assert page.form()[2] == [("code", "")]
    assert fresh.browser.get("/health").json()["setup_mode"] is True


def test_the_whole_setup_then_log_in(fresh, caplog):
    caplog.set_level("INFO", logger="voiceapps")
    code = fresh.store.new_setup_code()
    opened = open_wizard(fresh, code=code)
    assert opened.headers["location"] == BASE + "/setup/cucm" and SETUP_COOKIE in opened.headers["set-cookie"]
    # The publisher the installer was given (for CUCM's images) is proposed.
    page = show(fresh, "/cucm")
    assert page.values["CUCM Publisher"] == "proposed.example.test" and page.menus == {}
    assert page.toolbar == page.bottom == ["Cancel", "Test Connection", "Next"]
    assert step(fresh, "/cucm", **cucm()).status_code == 303 and show(fresh, "/admins").status[0][0] == "info"
    page = step(fresh, "/admins", "Read from CUCM", web_admin_groups=SUPER)
    assert page.status == [("info", "2 accounts can log in.")] and "Bob Jones" in page.root.text
    assert page.toolbar == page.bottom == ["Cancel", "Back", "Read from CUCM", "Next"]
    assert step(fresh, "/admins", web_admin_groups=SUPER).status_code == 303
    assert fresh.state.setup_mode and fresh.store.settings() == {}  # nothing before “Finish”
    page = show(fresh, "/finish")
    assert ("warning", setup.TO_FINISH) in page.status and page.toolbar == page.bottom == ["Cancel", "Back", "Finish"]
    assert page.values["AXL Account"] == API_USER and page.values["AXL Account Password"] == "Typed during the setup"
    finished = step(fresh, "/finish", "Finish")
    assert finished.status_code == 200 and "Setup Complete" in finished.groups
    assert "Software Upgrades > Install/Upgrade" in finished.root.text  # where the applications are installed
    assert finished.toolbar == ["Log In"] and finished.link("Log In") == BASE + "/about"
    # In service at once: no restart.
    assert not fresh.state.setup_mode and len(fresh.state.admins) == 2
    assert fresh.store.settings()["cucm.publisher"] == PUBLISHER
    assert fresh.store.secret(server.CUCM_PASSWORD) == API_PASSWORD
    assert fresh.login(app="voice-pdm").headers["location"] == SITE + "/pdm/about"
    # The code is used up, the wizard closed.
    assert open_wizard(fresh, code=code).status_code == 401
    for secret in (*SECRETS, code):
        assert secret not in caplog.text


def test_enter_is_next_on_every_step(fresh):
    """Enter presses the first button of a form that is in the page: not “Test Connection”, nor the certificate's."""
    assert "enter" not in [form.attrs.get("id") for form in show(fresh).root.all("form")]
    open_wizard(fresh)
    for path in ("/cucm", "/admins", "/finish"):
        page = show(fresh, path)
        first = next(b for b in page.root.all("button") if "name" in b.attrs and b.attrs.get("form", "pageform") == "pageform")
        assert (first.attrs["name"], first.attrs["value"]) == ("action", "finish" if path == "/finish" else "next"), path
        if path == "/cucm":
            step(fresh, path, **cucm())
        elif path == "/admins":
            step(fresh, path, web_admin_groups=SUPER)


def test_the_steps_are_in_the_title_and_a_password_is_in_no_page(fresh):
    open_wizard(fresh)
    pages = [show(fresh, "/cucm"), step(fresh, "/cucm", "Test Connection", **cucm()), show(fresh, "/cucm")]
    step(fresh, "/cucm", **cucm())
    pages += [show(fresh, "/admins"), step(fresh, "/admins", "Read from CUCM", web_admin_groups=SUPER)]
    step(fresh, "/admins", web_admin_groups=SUPER)
    pages += [show(fresh, "/finish")]
    assert [page.title.split(" - ")[1].split(":")[0] for page in pages] == [*["Step 2 of 4"] * 3, *["Step 3 of 4"] * 2,
                                                                           "Step 4 of 4"]
    for page in pages:
        assert not any(secret in page.html for secret in SECRETS)


def test_a_browsers_whole_form_is_within_the_limits(fresh):
    """The most fields each step can send, the button's included: 12, 6 and 4 (read_form)."""
    open_wizard(fresh)
    limits = {"/cucm": 12, "/admins": 6, "/finish": 4}
    for path, most in limits.items():
        assert len(show(fresh, path).form()[2]) + 1 <= most, path
        step(fresh, path, **(cucm() if path == "/cucm" else {"web_admin_groups": SUPER})) if path != "/finish" else None


def test_a_wrong_code_opens_nothing_and_is_limited(fresh):
    code = fresh.store.new_setup_code()
    for _ in range(setup.CODE_FAILURES):
        wrong = open_wizard(fresh, code="aaaa-bbbb-cccc-dddd")
        assert wrong.status_code == 401 and "aaaa-bbbb" not in wrong.text and SETUP_COOKIE not in wrong.cookies
    assert open_wizard(fresh, code=code).status_code == 429
    assert open_wizard(fresh, fresh.new_browser("192.0.2.55"), code).status_code == 303  # another address: not blocked
    assert fresh.browser.post(SETUP, data={"code": code}, headers={"Origin": "https://x.test"}).status_code == 403


def test_a_new_code_ends_the_open_wizard(fresh):
    open_wizard(fresh)
    fresh.store.new_setup_code()
    ended = fresh.browser.get(SETUP + "/cucm")
    assert ended.headers["location"] == BASE + "/setup?ended=1"
    assert "The setup session has ended" in fresh.browser.get(SETUP + "?ended=1").text


def test_the_wizard_ends_when_idle_and_when_quit(fresh):
    open_wizard(fresh)
    (session,) = fresh.views.setup_sessions._sessions.values()
    session.seen -= sessions.IDLE_SECONDS + 1
    assert at(fresh, "/cucm") == "/setup?ended=1"
    open_wizard(fresh)
    step(fresh, "/cucm", **cucm())
    left = step(fresh, "/admins", "Cancel")
    assert left.status_code == 303 and fresh.views._wizard is None and fresh.store.settings() == {}
    assert at(fresh, "/admins").startswith("/setup") and show(fresh).title.endswith("Step 1 of 4: Code")


def test_steps_cannot_be_skipped(fresh):
    open_wizard(fresh)
    assert at(fresh, "/admins") == at(fresh, "/finish") == "/setup/cucm"
    step(fresh, "/cucm", **cucm())
    assert at(fresh, "/finish") == "/setup/admins"


@pytest.mark.parametrize("fail, text", [({"axl": httpx.ConnectError("x")}, "cannot reach"), ({"axl": 403}, "refuses AXL")])
def test_a_connection_that_does_not_work_goes_no_further(fresh, fail, text):
    open_wizard(fresh)
    fresh.cucm.fail = fail
    refused = step(fresh, "/cucm", **cucm())
    assert refused.status_code == 400 and text in refused.status[0][1] and "Nothing was kept." in refused.status[0][1]
    assert API_PASSWORD not in refused.html and at(fresh, "/admins") == "/setup/cucm"
    fresh.cucm.fail = {}
    # The password typed for this account and publisher is kept (server side): no need to type it again.
    assert step(fresh, "/cucm", **cucm(**twice(""))).status_code == 303


@pytest.mark.parametrize("word", ["Next", "Test Connection"])
@pytest.mark.parametrize("typed", [("One-Pa55word!", "Other-Pa55word!"), ("One-Pa55word!", ""), ("", "One-Pa55word!")])
def test_two_different_passwords_are_never_sent_to_cucm(fresh, word, typed):
    open_wizard(fresh)
    page = step(fresh, "/cucm", word, **cucm(password=typed[0], password_confirm=typed[1]))
    assert page.status_code == 400 and page.problems == {"password": texts.not_the_same("AXL Account Password")}
    assert fresh.cucm.requests == [] and fresh.views._wizard.password is None and "Pa55word!" not in page.html


def test_two_different_passwords_are_said_beside_the_certificate_too(fresh, monkeypatch):
    """The certificate is read all the same; but nobody may believe that the new password is kept."""
    async def presented(host):
        return [], ""
    monkeypatch.setattr(fresh.views, "_fetch_chain", presented)
    open_wizard(fresh)
    step(fresh, "/cucm", "Test Connection", **cucm())  # a first password is kept
    page = step(fresh, "/cucm", fields.FETCH, **cucm(password="One-Pa55word!", password_confirm="Other-Pa55word!"))
    assert page.status_code == 200 and page.problems == {"password": texts.not_the_same("AXL Account Password")}


def test_a_form_that_is_not_complete_is_refused(fresh):
    open_wizard(fresh)
    for path, missing in (("/cucm", "password"), ("/cucm", "cucm-ca-pem"), ("/admins", "web-admin-users")):
        sent = {**dict(show(fresh, path).form()[2]), "action": "next"}
        del sent[missing]
        answer = fresh.browser.post(SETUP + path, headers=ORIGIN, data=sent)
        assert (answer.status_code, answer.text) == (400, fields.INCOMPLETE), missing
        if missing == "cucm-ca-pem":
            step(fresh, "/cucm", **cucm())


def test_a_refused_password_is_typed_again_and_counted(fresh):
    open_wizard(fresh)
    for _ in range(2):
        assert step(fresh, "/cucm", **cucm(**twice("Wr0ng!"))).status_code == 400
        assert "Type the password" in step(fresh, "/cucm", **cucm(**twice(""))).problems["password"]
    assert step(fresh, "/cucm", **cucm()).status_code == 429
    assert len(fresh.cucm.sent("axl")) == 2


def test_the_password_is_only_sent_where_it_was_typed_for(fresh):
    open_wizard(fresh)
    step(fresh, "/cucm", "Test Connection", **cucm())
    for other in ({"cucm_publisher": "other.example.test"}, {"cucm_api_user": "other"}):
        page = step(fresh, "/cucm", **cucm(**twice(""), **other))
        assert page.status_code == 400 and "Type the password" in page.problems["password"]
    assert {r[3] for r in fresh.cucm.requests} == {PUBLISHER}


def test_nobody_could_log_in_is_refused(fresh):
    open_wizard(fresh)
    step(fresh, "/cucm", **cucm())
    refused = step(fresh, "/admins", web_admin_groups="No Such Group")
    assert refused.status_code == 400 and "Nobody could log in" in refused.status[0][1]
    empty = step(fresh, "/admins", web_admin_groups="")
    assert empty.status_code == 400 and empty.problems == {"web-admin-groups": fields.NOBODY_CHOSEN}
    assert at(fresh, "/finish") == "/setup/admins"


def test_the_presented_certificate_fills_the_field(fresh, certificate, monkeypatch):
    made = certificate()

    async def chain(host, port=8443, timeout=10):
        return [certs.describe(certs.ssl.PEM_cert_to_DER_cert(made.pem))]

    known = [PUBLISHER]

    async def trusted(host):
        return host in known

    monkeypatch.setattr(certs, "presented_chain", chain)
    monkeypatch.setattr(certs, "trusted_already", trusted)
    open_wizard(fresh)
    fetch = "Use the Certificate Presented by CUCM"
    shown = step(fresh, "/cucm", fetch, **cucm())
    assert "already trust the certificate" in shown.status[0][1] and "BEGIN CERTIFICATE" not in shown.html
    known.clear()
    shown = step(fresh, "/cucm", fetch, **cucm())
    assert shown.values["CUCM Certificate"].split() == made.pem.split() and fresh.cucm.sent() == []
    lines = [tr.text for tr in shown.groups[f"Certificates Presented by {PUBLISHER} (Not Yet Trusted)"].all("tr")][1:]
    assert len(lines) == 1 and lines[0].startswith("To compare") and made.sha256 in lines[0]
    assert "Leave both fields empty to keep it" in shown.root.text  # the password typed meanwhile is kept, server side
    assert shown.press(fresh.browser, "Next", headers=ORIGIN).status_code == 303
    step(fresh, "/admins", web_admin_groups=SUPER)
    assert show(fresh, "/finish").values["CUCM Certificate"] == "1 certificate pasted"
    step(fresh, "/finish", "Finish")
    assert fresh.state.cfg.cucm.ca_pem == made.pem.strip()


def test_recovery_when_the_password_changed_in_cucm_keeps_the_sessions(web):
    web.login()
    web.cucm.apps[API_USER] = "N3w-Pa55word!"
    helper = web.new_browser("192.0.2.66")
    first = read(helper.get(SETUP))
    assert "This server is already set up" in first.root.text and first.toolbar == ["Cancel", "Next"]
    web.browser, admin = helper, web.browser
    open_wizard(web)
    assert show(web, "/cucm").values["CUCM Publisher"] == PUBLISHER  # from the current settings
    assert step(web, "/cucm", **twice("N3w-Pa55word!")).status_code == 303
    step(web, "/admins")
    assert "Setup Complete" in step(web, "/finish", "Finish").groups
    assert web.store.secret(server.CUCM_PASSWORD) == "N3w-Pa55word!"
    assert admin.get("/voice-apps/about").status_code == 200


# ----- the command line ------------------------------------------------------------------------------


@pytest.fixture
def command(tmp_path, monkeypatch, capsys):
    """voice-apps <arguments>, on its own files and a fake CUCM: (its status, what it prints)."""
    host = tmp_path / "voice-apps.toml"
    host.write_text('host = "svc.example.test"\npublisher = "proposed.example.test"\n')
    fake = FakeCucm()
    monkeypatch.setattr(cli, "connect", fake.connect)

    def run(*arguments):
        status = cli.main(["--settings-file", str(host), "--database", str(tmp_path / "db"), *arguments])
        out = capsys.readouterr()
        return status, out.out + out.err

    run.cucm, run.database, run.host = fake, tmp_path / "db", host
    return run


def set_up(command, **settings):
    store = Store(command.database)
    store.set_settings({"cucm.publisher": PUBLISHER, "cucm.api_user": API_USER, **settings}, by=END_USER,
                       secrets={server.CUCM_PASSWORD: API_PASSWORD})
    store.close()


def test_setup_code_prints_a_code_that_works(command):
    status, text = command("setup-code", "--if-needed")
    assert status == 0 and f"Open {BASE}/setup and type it there before" in text
    store = Store(command.database)
    assert store.check_setup_code(re.search(r"Setup code: (\S+)", text).group(1))
    store.close()
    set_up(command)
    assert command("setup-code", "--if-needed") == (0, 'CUCM is set up: no setup code needed ("voice-apps setup-code" '
                                                       "prints one when nobody can log in any more)\n")
    assert "the wizard starts from the current settings" in command("setup-code")[1]
    assert command("setup-code", "--minutes", "0")[0] == 2


def test_settings_says_everything_but_the_password(command):
    missing = "CUCM's address, Voice Apps' CUCM account, its password missing"
    assert f"CUCM is not set up yet ({missing})" in command("settings")[1]
    status, text = command("settings", "--ready")  # asked by the applications' installers
    assert status == 1 and text.startswith(f"CUCM is not set up yet ({missing})") and text.count("\n") == 1
    set_up(command, **{"cucm.renewed_pem": "-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----"})
    status, text = command("settings")
    assert status == 0 and API_PASSWORD not in text and "by bjones" in text and "CUCM is set up." in text
    for menu in ("System > CUCM Settings", "System > Administrator Access", "System > General Settings"):
        assert menu in text
    assert "CUCM certificate, renewed" in text and "1 PEM certificate(s)" in text


def test_ready_is_whether_cucm_answers_the_service(command, monkeypatch):
    """What PDM's installer asks before it deletes its own CUCM settings: set up is not enough. Seen on a real host:
    CUCM's certificate had been renewed, and the one pasted in voice-apps was no longer CUCM's."""
    said, waits = [], []

    async def health():
        return said.pop(0) if len(said) > 1 else said[0]

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(cli, "health", health)
    monkeypatch.setattr(cli.asyncio, "sleep", sleep)
    set_up(command)
    said[:] = [None, {"ready": False, "cucm": "ok"}, {"ready": True, "cucm": "ok"}]  # it is just starting
    assert command("settings", "--ready") == (0, "CUCM is set up. It answers.\n") and waits == [1, 1]
    said[:] = [{"ready": False, "cucm": "certificate verify failed"}]
    status, text = command("settings", "--ready")
    assert status == 1 and "cannot use it: certificate verify failed. See System > CUCM Settings on https://" in text
    monkeypatch.setattr(cli, "READY_SECONDS", 0)
    said[:] = [None]
    assert command("settings", "--ready") == (1, "The service voice-apps does not answer (systemctl status voice-apps).\n")


def test_the_systems_authorities_are_asked_about_the_presented_certificate(certificate, monkeypatch):
    made = certificate("localhost")

    async def scenario():
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(made.cert, made.key)
        serving = await asyncio.start_server(lambda r, w: w.close(), "localhost", 0, ssl=tls)
        port = serving.sockets[0].getsockname()[1]
        unknown = await certs.trusted_already("localhost", port, 5)
        ours = certs.soap.tls_context(made.pem)
        monkeypatch.setattr(certs.soap, "tls_context", lambda: ours)  # as if an authority of the system vouched for it
        known, other = await certs.trusted_already("localhost", port, 5), await certs.trusted_already("127.0.0.1", port, 5)
        serving.close()
        nobody = await certs.trusted_already("localhost", port, 5)
        return unknown, known, other, nobody

    assert asyncio.run(scenario()) == (False, True, False, False)


def test_check_and_admins(command):
    status, text = command("check")
    assert status == 1 and "not set up yet" in text
    set_up(command)
    status, text = command("check")
    assert status == 0 and "OK as voice-apps-api, CUCM 15.0.1" in text and "2 account(s) may log in" in text
    status, text = command("admins")
    assert status == 0 and "axluser\n    application user, password checked by AXL" in text, text
    command.cucm.fail["axl"] = httpx.ConnectError("no route")
    assert command("check")[0] == 2
    assert command("admins", "test", "nobody")[0] == 2


def test_a_password_is_asked_only_for_an_administrator_in_a_terminal(command, monkeypatch):
    set_up(command)
    status, text = command("admins", "test", "clerk")
    assert status == 1 and "clerk: neither an administrator" in text
    monkeypatch.setattr("sys.stdin", type("Pipe", (), {"isatty": lambda self: False})())
    assert "run this command in a terminal" in command("admins", "test", END_USER)[1]


def test_the_host_file_must_be_there(command):
    command.host.unlink()
    status, text = command("settings")
    assert status == 2 and "voice-apps is not installed" in text


def test_serve_listens_for_apache_only(command, monkeypatch):
    ran = []
    monkeypatch.setattr(uvicorn.Server, "run", lambda self: ran.append(self.config))
    assert command("serve")[0] == 0
    assert ran[0].uds == str(cli.SOCKET) and ran[0].proxy_headers is False
    assert command("serve", "--listen", "0.0.0.0:80")[0] == 2
    assert command("serve", "--listen", "127.0.0.1:8099")[0] == 0 and ran[1].port == 8099
    asyncio.run(asyncio.sleep(0))
