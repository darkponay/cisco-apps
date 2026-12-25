"""The setup wizard (web/setup.py) and the command line (cli.py)."""

import asyncio
import re
import ssl

import httpx
import pytest
import uvicorn

from ciscoapps import cli, server
from ciscoapps.store import Store
from ciscoapps.web import certs, sessions, setup
from ciscoapps.web.setup import SETUP_COOKIE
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
    hidden,
    text_of,
)

SETUP = "/cisco-apps/setup"


def open_wizard(service, browser=None, code=None):
    code = code or service.store.new_setup_code()
    return (browser or service.browser).post(SETUP, data={"code": code}, headers=ORIGIN)


def step(service, path, **data):
    page = service.browser.get(SETUP + path)
    return service.browser.post(SETUP + path, headers=ORIGIN,
                                data={"csrf": hidden(page, "csrf"), "form": hidden(page, "form"), **data})


def cucm(**more):
    return {"cucm-publisher": PUBLISHER, "cucm-api-user": API_USER, "cucm-axl-version": "15.0", "cucm-ca-pem": "",
            "password": API_PASSWORD, "action": "next", **more}


def test_before_the_setup_every_page_opens_the_wizard(fresh):
    for path in ("/", "/?app=cisco-pdm", "/cisco-apps/about", "/cisco-apps/settings/cucm", "/cisco-apps/help/"):
        assert fresh.browser.get(path).headers["location"] == BASE + "/setup", path
    assert fresh.login().headers["location"] == BASE + "/setup"
    page = fresh.browser.get(SETUP)
    assert page.status_code == 200 and "not linked to CUCM yet" in page.text and '<nav class="menubar"' not in page.text
    assert fresh.browser.get("/health").json()["setup_mode"] is True


def test_the_whole_setup_then_log_in(fresh, caplog):
    caplog.set_level("INFO", logger="ciscoapps")
    code = fresh.store.new_setup_code()
    opened = open_wizard(fresh, code=code)
    assert opened.headers["location"] == BASE + "/setup/cucm" and SETUP_COOKIE in opened.headers["set-cookie"]
    # The publisher the installer was given (for CUCM's images) is proposed.
    assert 'value="proposed.example.test"' in fresh.browser.get(SETUP + "/cucm").text
    assert step(fresh, "/cucm", **cucm()).headers["location"] == BASE + "/setup/admins"
    read = step(fresh, "/admins", **{"web-admin-groups": SUPER, "web-admin-users": "", "action": "read"})
    assert "2 accounts can log in." in read.text and "Bob Jones" in read.text
    done = step(fresh, "/admins", **{"web-admin-groups": SUPER, "web-admin-users": "", "action": "next"})
    assert done.headers["location"] == BASE + "/setup/finish"
    assert fresh.state.setup_mode and fresh.store.settings() == {}  # nothing before “Finish”
    finished = step(fresh, "/finish")
    assert finished.status_code == 200 and "Setup Complete" in finished.text
    assert "Software Upgrades > Install/Upgrade" in finished.text  # where the applications are installed
    # In service at once: no restart.
    assert not fresh.state.setup_mode and len(fresh.state.admins) == 2
    assert fresh.store.settings()["cucm.publisher"] == PUBLISHER
    assert fresh.store.secret(server.CUCM_PASSWORD) == API_PASSWORD
    assert fresh.login(app="cisco-pdm").headers["location"] == SITE + "/pdm/about"
    # The code is used up, the wizard closed.
    assert open_wizard(fresh, code=code).status_code == 401
    for secret in (*SECRETS, code):
        assert secret not in caplog.text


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
    assert fresh.browser.get(SETUP + "/cucm").headers["location"] == BASE + "/setup?ended=1"
    open_wizard(fresh)
    page = fresh.browser.get(SETUP + "/cucm")
    left = fresh.browser.post(SETUP + "/quit", headers=ORIGIN,
                              data={"csrf": hidden(page, "csrf"), "form": hidden(page, "form")})
    assert left.headers["location"] == BASE + "/setup" and fresh.views._wizard is None and fresh.store.settings() == {}


def test_steps_cannot_be_skipped(fresh):
    open_wizard(fresh)
    assert fresh.browser.get(SETUP + "/admins").headers["location"] == BASE + "/setup/cucm"
    assert fresh.browser.get(SETUP + "/finish").headers["location"] == BASE + "/setup/cucm"
    step(fresh, "/cucm", **cucm())
    assert fresh.browser.get(SETUP + "/finish").headers["location"] == BASE + "/setup/admins"


@pytest.mark.parametrize("fail, text", [({"axl": httpx.ConnectError("x")}, "cannot reach"), ({"axl": 403}, "refuses AXL")])
def test_a_connection_that_does_not_work_goes_no_further(fresh, fail, text):
    open_wizard(fresh)
    fresh.cucm.fail = fail
    refused = step(fresh, "/cucm", **cucm())
    assert refused.status_code == 400 and text in text_of(refused) and "Nothing was kept." in refused.text
    assert API_PASSWORD not in refused.text
    fresh.cucm.fail = {}
    # The password typed for this account and publisher is kept (server side): no need to type it again.
    assert step(fresh, "/cucm", **cucm(password="")).status_code == 303


def test_a_refused_password_is_typed_again_and_counted(fresh):
    open_wizard(fresh)
    for _ in range(2):
        assert step(fresh, "/cucm", **cucm(password="Wr0ng!")).status_code == 400
        assert "Type the password" in step(fresh, "/cucm", **cucm(password="")).text
    assert step(fresh, "/cucm", **cucm()).status_code == 429
    assert len(fresh.cucm.sent("axl")) == 2


def test_the_password_is_only_sent_where_it_was_typed_for(fresh):
    open_wizard(fresh)
    step(fresh, "/cucm", **cucm(action="test"))
    other = step(fresh, "/cucm", **cucm(password="", **{"cucm-publisher": "other.example.test"}))
    assert other.status_code == 400 and "Type the password" in other.text
    assert {r[3] for r in fresh.cucm.requests} == {PUBLISHER}


def test_nobody_could_log_in_is_refused(fresh):
    open_wizard(fresh)
    step(fresh, "/cucm", **cucm())
    refused = step(fresh, "/admins", **{"web-admin-groups": "No Such Group", "web-admin-users": "", "action": "next"})
    assert refused.status_code == 400 and "Nobody could log in" in refused.text
    empty = step(fresh, "/admins", **{"web-admin-groups": "", "web-admin-users": "", "action": "next"})
    assert empty.status_code == 400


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
    shown = step(fresh, "/cucm", **cucm(action="fetch"))
    assert "already trust the certificate" in shown.text and "BEGIN CERTIFICATE" not in shown.text
    known.clear()
    shown = step(fresh, "/cucm", **cucm(action="fetch"))
    assert made.sha256 in shown.text and fresh.cucm.sent() == []
    assert step(fresh, "/cucm", **cucm(**{"cucm-ca-pem": made.pem})).status_code == 303
    step(fresh, "/admins", **{"web-admin-groups": SUPER, "web-admin-users": "", "action": "next"})
    assert "1 certificate pasted" in fresh.browser.get(SETUP + "/finish").text
    step(fresh, "/finish")
    assert fresh.state.cfg.cucm.ca_pem == made.pem


def test_recovery_when_the_password_changed_in_cucm_keeps_the_sessions(web):
    web.login()
    web.cucm.apps[API_USER] = "N3w-Pa55word!"
    helper = web.new_browser("192.0.2.66")
    assert "This server is already set up" in helper.get(SETUP).text
    web.browser, admin = helper, web.browser
    open_wizard(web)
    assert f'value="{PUBLISHER}"' in helper.get(SETUP + "/cucm").text  # from the current settings
    assert step(web, "/cucm", **cucm(password="N3w-Pa55word!")).status_code == 303
    step(web, "/admins", **{"web-admin-groups": SUPER, "web-admin-users": "", "action": "next"})
    assert "Setup Complete" in step(web, "/finish").text
    assert web.store.secret(server.CUCM_PASSWORD) == "N3w-Pa55word!"
    assert admin.get("/cisco-apps/about").status_code == 200


# ----- the command line ------------------------------------------------------------------------------


@pytest.fixture
def command(tmp_path, monkeypatch, capsys):
    """cisco-apps <arguments>, on its own files and a fake CUCM: (its status, what it prints)."""
    host = tmp_path / "cisco-apps.toml"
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
    assert command("setup-code", "--if-needed") == (0, 'CUCM is set up: no setup code needed ("cisco-apps setup-code" '
                                                       "prints one when nobody can log in any more)\n")
    assert "the wizard starts from the current settings" in command("setup-code")[1]
    assert command("setup-code", "--minutes", "0")[0] == 2


def test_settings_says_everything_but_the_password(command):
    missing = "CUCM's address, Cisco Apps' CUCM account, its password missing"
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
    CUCM's certificate had been renewed, and the one pasted in cisco-apps was no longer CUCM's."""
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
    assert command("settings", "--ready") == (1, "The service cisco-apps does not answer (systemctl status cisco-apps).\n")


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
    assert status == 0 and "OK as cisco-apps-api, CUCM 15.0.1" in text and "2 account(s) may log in" in text
    status, text = command("admins")
    assert status == 0 and "axluser\n    application user, password checked by AXL" in text, text
    command.cucm.fail["axl"] = httpx.ConnectError("no route")
    assert command("check")[0] == 2
    assert command("admins", "test", "nobody")[0] == 2


def test_a_password_is_asked_only_for_an_administrator_in_a_terminal(command, monkeypatch):
    set_up(command)
    status, text = command("admins", "test", "clerk")
    assert status == 1 and "not an administrator" in text
    monkeypatch.setattr("sys.stdin", type("Pipe", (), {"isatty": lambda self: False})())
    assert "run this command in a terminal" in command("admins", "test", END_USER)[1]


def test_the_host_file_must_be_there(command):
    command.host.unlink()
    status, text = command("settings")
    assert status == 2 and "cisco-apps is not installed" in text


def test_serve_listens_for_apache_only(command, monkeypatch):
    ran = []
    monkeypatch.setattr(uvicorn.Server, "run", lambda self: ran.append(self.config))
    assert command("serve")[0] == 0
    assert ran[0].uds == str(cli.SOCKET) and ran[0].proxy_headers is False
    assert command("serve", "--listen", "0.0.0.0:80")[0] == 2
    assert command("serve", "--listen", "127.0.0.1:8099")[0] == 0 and ran[1].port == 8099
    asyncio.run(asyncio.sleep(0))
