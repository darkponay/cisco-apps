"""The applications' private sockets (private.py) and their library (client/)."""

import asyncio
import json
import shutil
import socket
import ssl

import httpx
import pytest
from ciscoapps_client import COOKIE, CiscoApps, LoginNeeded, Refused, Settings, Unavailable

from ciscoapps import private
from ciscoapps.private import Private, Sockets
from ciscoapps.web import sessions
from tests.fakes import (
    API_PASSWORD,
    API_USER,
    APP_USER,
    END_PASSWORD,
    END_USER,
    PUBLISHER,
    SITE,
    SUPER,
    write_products,
)


def apps(web, key) -> CiscoApps:
    """The library, as the application `key` on its own socket."""
    return CiscoApps(key, transport=httpx.ASGITransport(app=Private(web.state, key).app()))


def run(coroutine):
    return asyncio.run(coroutine)


def test_one_login_opens_every_application(web):
    web.login(app="cisco-pdm")
    pdm, clm = apps(web, "cisco-pdm"), apps(web, "cisco-clm")
    first, second = run(pdm.session(web.cookie)), run(clm.session(web.cookie))
    assert (first.userid, first.display_name, first.kind) == (END_USER, "Bob Jones", "end") == (
        second.userid, second.display_name, second.kind)
    assert [a.key for a in first.apps] == ["cisco-pdm", "cisco-clm", "cisco-old", "cisco-apps"]
    assert first.apps[0].url == "/pdm/about" and 1790 < first.idle_left <= 1800 and first.max_left <= 8 * 3600
    # A form token of one application's pages is worth nothing in another's, nor in cisco-apps' own.
    assert first.check_csrf(first.csrf) and not second.check_csrf(first.csrf) and not web.session.check_csrf(first.csrf)
    assert not first.check_csrf("") and not first.check_csrf(None)
    # The same after the application's restart: its open pages still work.
    assert run(apps(web, "cisco-pdm").session(web.cookie)).csrf == first.csrf
    assert COOKIE in web.browser.cookies


def test_a_session_keeps_the_applications_own_state(web):
    web.login()
    pdm = apps(web, "cisco-pdm")
    session = run(pdm.session(web.cookie))
    session.flash.append(("ok", "Saved"))
    form = session.new_form()
    again = run(pdm.session(web.cookie))
    assert again is session and again.flash == [("ok", "Saved")]
    assert again.use_form(form) and not again.use_form(form) and "forms" not in repr(again) and again.csrf not in repr(again)


def test_no_session_sends_to_the_login_page_with_the_application_chosen(web):
    pdm = apps(web, "cisco-pdm")
    for cookie, location in ((None, "/?app=cisco-pdm"), ("gone", "/?app=cisco-pdm&expired=1")):
        with pytest.raises(LoginNeeded) as need:
            run(pdm.session(cookie))
        assert need.value.location == location
    web.login()
    web.cucm.members = {SUPER: [APP_USER]}
    run(web.read_admins())
    with pytest.raises(LoginNeeded) as need:
        run(pdm.session(web.cookie))
    assert need.value.location == "/?app=cisco-pdm&ended=1" and not web.state.sessions._sessions


def test_using_an_application_keeps_the_session_and_asking_does_not(web):
    web.login()
    pdm = apps(web, "cisco-pdm")
    web.session.seen -= 1000
    assert run(pdm.session(web.cookie, refresh=False)).idle_left <= 800
    assert run(pdm.session(web.cookie)).idle_left > 1790
    web.session.seen -= sessions.IDLE_SECONDS + 1
    with pytest.raises(LoginNeeded):
        run(pdm.session(web.cookie))


def test_logout_in_one_application_is_a_logout_everywhere(web):
    web.login()
    assert run(apps(web, "cisco-pdm").logout(web.cookie)) == "/?app=cisco-pdm"
    with pytest.raises(LoginNeeded):
        run(apps(web, "cisco-clm").session(web.cookie))
    assert web.browser.get("/cisco-apps/about").headers["location"].startswith(SITE + "/?app=cisco-apps")


def test_rights_that_cannot_be_checked_are_said_and_the_session_is_kept(web, monkeypatch):
    web.login()
    monkeypatch.setattr("ciscoapps.server.ADMIN_MAX_AGE", -1)
    with pytest.raises(Unavailable, match="15 minutes"):
        run(apps(web, "cisco-pdm").session(web.cookie))
    assert len(web.state.sessions._sessions) == 1


def test_only_an_application_with_the_right_gets_the_password(web, caplog):
    caplog.set_level("DEBUG")
    pdm, clm = run(apps(web, "cisco-pdm").settings()), run(apps(web, "cisco-clm").settings())
    assert (pdm.publisher, pdm.api_user, pdm.password, pdm.ready) == (PUBLISHER, API_USER, API_PASSWORD, True)
    assert (clm.publisher, clm.api_user, clm.password, clm.ready) == (PUBLISHER, "", "", True)
    assert API_PASSWORD not in repr(pdm) and API_PASSWORD not in caplog.text
    assert Settings.load(pdm.dump()) == pdm
    assert Settings.load(json.dumps({**json.loads(pdm.dump()), "of_a_later_version": 1})) == pdm
    # The right is the product file's, read again at each request.
    write_products(web.installed.folder, {"cisco-pdm": 'name = "PDM"\nurl = "/pdm/"\n'})
    web.clock[0] += 60
    assert run(apps(web, "cisco-pdm").settings()).password == ""


def test_before_the_setup_there_is_nothing_to_use(fresh):
    settings = run(apps(fresh, "cisco-pdm").settings())
    assert not settings.ready and settings.password == ""


def test_a_change_reaches_the_applications_at_once_with_a_page_open(web):
    web.login()
    seen = []

    async def scenario():
        pdm = apps(web, "cisco-pdm")

        async def changed(settings):
            seen.append(settings.timezone)

        job = asyncio.create_task(pdm.watch(changed))
        await asyncio.sleep(0.05)
        web.store.set_settings({"web.admin_refresh_seconds": 90})  # not the applications'
        await web.state.apply()
        await pdm.session(web.cookie)
        await asyncio.sleep(0.05)
        web.store.set_settings({"web.timezone": "Europe/Paris"})
        await web.state.apply()
        await pdm.session(web.cookie)  # a page is asked: the version it gets is another one
        await asyncio.sleep(0.05)
        job.cancel()

    run(scenario())
    assert seen == ["", "Europe/Paris"]


def test_when_cisco_apps_does_not_answer_the_page_can_say_so():
    def refused(request):
        raise httpx.ConnectError("no such file")

    with pytest.raises(Unavailable, match="cisco-apps, is not running"):
        run(CiscoApps("cisco-pdm", transport=httpx.MockTransport(refused)).session("x"))


def test_a_connection_closed_by_a_restart_is_made_again(web):
    web.login()
    inner, calls = httpx.ASGITransport(app=Private(web.state, "cisco-pdm").app()), []

    class Closed(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            calls.append(1)
            if len(calls) == 1:
                raise httpx.RemoteProtocolError("Server disconnected")
            return await inner.handle_async_request(request)

    assert run(CiscoApps("cisco-pdm", transport=Closed()).session(web.cookie)).userid == END_USER


def test_a_renewed_certificate_is_trusted_besides_the_one_in_service(web, certificate):
    old, new, newer = certificate(), certificate(), certificate()
    web.store.set_settings({"cucm.ca_pem": old.pem})
    run(web.state.apply())
    clm = apps(web, "cisco-clm")
    version = run(clm.settings()).version
    run(clm.cucm_certificate_renewed(new.pem + "\n" + old.pem))  # only the first one is taken
    after = run(clm.settings())
    assert after.version > version and after.ca_pem == old.pem and after.renewed_pem == new.pem
    der = [ssl.PEM_cert_to_DER_cert(c.pem) for c in (old, new)]
    assert sorted(after.tls_context().get_ca_certs(binary_form=True)) == sorted(der)
    run(clm.cucm_certificate_renewed(new.pem))  # again: nothing changes
    assert run(clm.settings()) == after
    run(clm.cucm_certificate_renewed(newer.pem))  # CUCM still presents the one before until its Tomcat restarts
    assert run(clm.settings()).renewed_pem == f"{newer.pem}\n{new.pem}"
    web.login()
    page = web.browser.get("/cisco-apps/settings/cucm").text
    assert newer.sha256 in page and "by cisco-clm" in page


def test_a_certificate_is_refused_from_others_and_for_others(web, certificate):
    with pytest.raises(Refused, match="may not"):
        run(apps(web, "cisco-pdm").cucm_certificate_renewed(certificate().pem))
    clm = apps(web, "cisco-clm")
    for pem, why in ((certificate("cucm-other.example.test").pem, "not for"), ("", "no readable"),
                     ("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----", "no readable")):
        with pytest.raises(Refused, match=why):
            run(clm.cucm_certificate_renewed(pem))
    assert run(clm.settings()).renewed_pem == ""


def test_an_application_removed_gets_no_answer_worth_having(web):
    web.login()
    assert run(apps(web, "cisco-gone").settings()).password == ""


def test_requests_that_make_no_sense_are_refused(web):
    async def ask(method, path, **more):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=Private(web.state, "cisco-pdm").app()),
                                     base_url="http://cisco-apps") as http:
            return (await http.request(method, path, **more)).status_code

    assert run(ask("POST", "/session", content=b"nonsense")) == 401
    assert run(ask("POST", "/session", json=["x"])) == 401
    assert run(ask("GET", "/session")) == 405
    assert run(ask("POST", "/cucm-certificate", json={"pem": "x"})) == 403
    assert run(ask("POST", "/session", content=b"{" + b" " * 20_000 + b"}")) == 413
    assert END_PASSWORD  # (never sent here)


# ----- the servers behind the sockets ------------------------------------------------------------------


def test_each_applications_socket_follows_its_folder(web, tmp_path, monkeypatch, caplog):
    """Served when the folder appears, again when it is made again, no more when it goes. (TCP stands in for the Unix
    sockets here, so that this also runs where there are none.)"""
    caplog.set_level("INFO")
    ports = {}

    def listen(path):
        sock = socket.create_server(("127.0.0.1", 0))
        path.touch()
        ports[path.parent.name] = sock.getsockname()[1]
        return sock

    monkeypatch.setattr(private, "listen", listen)
    folder = tmp_path / "run"
    (folder / "cisco-pdm").mkdir(parents=True)
    (folder / "cisco-gone").mkdir()  # no such application

    async def version(key):
        async with httpx.AsyncClient(trust_env=False) as http:
            return (await http.get(f"http://127.0.0.1:{ports[key]}/settings")).json()["cucm"].get("api_user")

    async def scenario():
        sockets = Sockets(web.state, folder)
        await sockets.sync()
        await asyncio.sleep(0.1)
        assert set(ports) == {"cisco-pdm"} and await version("cisco-pdm") == API_USER
        (folder / "cisco-clm").mkdir()
        await sockets.sync()
        await asyncio.sleep(0.1)
        assert await version("cisco-clm") is None  # each one on its own socket, with its own rights
        first = ports["cisco-pdm"]
        (folder / "cisco-pdm" / "apps.sock").unlink()  # the folder made again
        await sockets.sync()
        await asyncio.sleep(0.1)
        assert ports["cisco-pdm"] != first and await version("cisco-pdm") == API_USER
        shutil.rmtree(folder / "cisco-clm")
        await sockets.sync()
        with pytest.raises(httpx.ConnectError):
            await version("cisco-clm")
        await sockets._stop(list(sockets._running))

    run(scenario())
    assert "Uvicorn running on" not in caplog.text and caplog.text.count("its private socket is") == 3


def test_a_socket_that_cannot_be_opened_is_said_once_and_tried_again(web, tmp_path, monkeypatch, caplog):
    def listen(path):
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(private, "listen", listen)
    (tmp_path / "run" / "cisco-pdm").mkdir(parents=True)

    async def scenario():
        sockets = Sockets(web.state, tmp_path / "run")
        for _ in range(3):
            await sockets.sync()

    run(scenario())
    assert caplog.text.count("cannot listen on") == 1 and "Read-only file system" in caplog.text


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="no Unix socket here")
def test_the_library_reaches_its_unix_socket(web, tmp_path, monkeypatch):
    (tmp_path / "cisco-pdm").mkdir()

    async def scenario():
        sockets = Sockets(web.state, tmp_path)
        await sockets.sync()
        await asyncio.sleep(0.1)
        monkeypatch.setattr("ciscoapps_client.SOCKET", str(tmp_path / "{key}" / "apps.sock"))
        pdm = CiscoApps("cisco-pdm")
        assert (await pdm.settings()).password == API_PASSWORD
        await pdm.aclose()
        await sockets._stop(list(sockets._running))

    run(scenario())
