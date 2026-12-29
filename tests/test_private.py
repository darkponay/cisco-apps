"""The applications' private sockets (private.py) and their library (client/)."""

import asyncio
import json
import os
import shutil
import socket
import ssl
import struct
from types import SimpleNamespace

import httpx
import pytest
from voiceapps_client import COOKIE, LoginNeeded, Refused, Settings, Unavailable, VoiceApps
from voiceapps_client.systems import System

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
from voiceapps import private
from voiceapps.private import Private, Sockets
from voiceapps.web import sessions


def apps(web, key) -> VoiceApps:
    """The library, as the application `key` on its own socket."""
    return VoiceApps(key, transport=httpx.ASGITransport(app=Private(web.state, key).app()))


def run(coroutine):
    return asyncio.run(coroutine)


def test_one_login_opens_every_application(web):
    web.login(app="voice-pdm")
    pdm, clm = apps(web, "voice-pdm"), apps(web, "voice-clm")
    first, second = run(pdm.session(web.cookie)), run(clm.session(web.cookie))
    assert (first.userid, first.display_name, first.kind) == (END_USER, "Bob Jones", "end") == (
        second.userid, second.display_name, second.kind)
    assert [a.key for a in first.apps] == ["voice-pdm", "voice-clm", "voice-old", "voice-apps", "ccmadmin"]
    assert first.apps[-1].url == f"https://{PUBLISHER}:8443/ccmadmin/"
    assert first.apps[0].url == "/pdm/about" and 1790 < first.idle_left <= 1800 and first.max_left <= 8 * 3600
    # A form token of one application's pages is worth nothing in another's, nor in voice-apps' own.
    assert first.check_csrf(first.csrf) and not second.check_csrf(first.csrf) and not web.session.check_csrf(first.csrf)
    assert not first.check_csrf("") and not first.check_csrf(None)
    # The same after the application's restart: its open pages still work.
    assert run(apps(web, "voice-pdm").session(web.cookie)).csrf == first.csrf
    assert COOKIE in web.browser.cookies


def test_a_session_keeps_the_applications_own_state(web):
    web.login()
    pdm = apps(web, "voice-pdm")
    session = run(pdm.session(web.cookie))
    session.flash.append(("ok", "Saved"))
    form = session.new_form()
    again = run(pdm.session(web.cookie))
    assert again is session and again.flash == [("ok", "Saved")]
    assert again.use_form(form) and not again.use_form(form) and "forms" not in repr(again) and again.csrf not in repr(again)


def test_no_session_sends_to_the_login_page_with_the_application_chosen(web):
    pdm = apps(web, "voice-pdm")
    for cookie, location in ((None, "/?app=voice-pdm"), ("gone", "/?app=voice-pdm&expired=1")):
        with pytest.raises(LoginNeeded) as need:
            run(pdm.session(cookie))
        assert need.value.location == location
    web.login()
    web.cucm.members = {SUPER: [APP_USER]}
    run(web.read_admins())
    with pytest.raises(LoginNeeded) as need:
        run(pdm.session(web.cookie))
    assert need.value.location == "/?app=voice-pdm&ended=1" and not web.state.sessions._sessions


def test_using_an_application_keeps_the_session_and_asking_does_not(web):
    web.login()
    pdm = apps(web, "voice-pdm")
    web.session.seen -= 1000
    assert run(pdm.session(web.cookie, refresh=False)).idle_left <= 800
    assert run(pdm.session(web.cookie)).idle_left > 1790
    web.session.seen -= sessions.IDLE_SECONDS + 1
    with pytest.raises(LoginNeeded):
        run(pdm.session(web.cookie))


def test_logout_in_one_application_is_a_logout_everywhere(web):
    web.login()
    pdm, clm = apps(web, "voice-pdm"), apps(web, "voice-clm")
    csrf = run(pdm.session(web.cookie)).csrf
    for token in ("", "x", run(clm.session(web.cookie)).csrf, web.session.csrf):  # another page's, another application's
        with pytest.raises(Refused, match="earlier session"):
            run(pdm.logout(web.cookie, token))
    assert len(web.state.sessions._sessions) == 1
    assert run(pdm.logout(web.cookie, csrf)) == "/?app=voice-pdm"
    assert run(pdm.logout(web.cookie, csrf)) == "/?app=voice-pdm&expired=1"  # again: nothing left to end
    assert run(pdm.logout(None, "")) == "/?app=voice-pdm"
    with pytest.raises(LoginNeeded):
        run(apps(web, "voice-clm").session(web.cookie))
    assert web.browser.get("/voice-apps/about").headers["location"].startswith(SITE + "/?app=voice-apps")


def test_rights_that_cannot_be_checked_are_said_and_the_session_is_kept(web, monkeypatch):
    web.login()
    monkeypatch.setattr("voiceapps.server.ADMIN_MAX_AGE", -1)
    with pytest.raises(Unavailable, match="15 minutes"):
        run(apps(web, "voice-pdm").session(web.cookie))
    assert len(web.state.sessions._sessions) == 1


def test_only_an_application_with_the_right_gets_the_password(web, caplog):
    caplog.set_level("DEBUG")
    pdm, clm = run(apps(web, "voice-pdm").settings()), run(apps(web, "voice-clm").settings())
    assert (pdm.publisher, pdm.api_user, pdm.password, pdm.ready) == (PUBLISHER, API_USER, API_PASSWORD, True)
    assert (clm.publisher, clm.api_user, clm.password, clm.ready) == (PUBLISHER, "", "", True)
    assert API_PASSWORD not in repr(pdm) and API_PASSWORD not in caplog.text
    assert Settings.load(pdm.dump()) == pdm
    assert Settings.load(json.dumps({**json.loads(pdm.dump()), "of_a_later_version": 1})) == pdm
    # The right is the product file's, read again at each request.
    write_products(web.installed.folder, {"voice-pdm": 'name = "PDM"\nurl = "/pdm/"\n'})
    web.clock[0] += 60
    assert run(apps(web, "voice-pdm").settings()).password == ""


def test_before_the_setup_there_is_nothing_to_use(fresh):
    settings = run(apps(fresh, "voice-pdm").settings())
    assert not settings.ready and settings.password == ""


def test_a_change_reaches_the_applications_at_once_with_a_page_open(web):
    web.login()
    seen = []

    async def scenario():
        pdm = apps(web, "voice-pdm")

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


def test_when_voice_apps_does_not_answer_the_page_can_say_so():
    def refused(request):
        raise httpx.ConnectError("no such file")

    with pytest.raises(Unavailable, match="voice-apps, is not running"):
        run(VoiceApps("voice-pdm", transport=httpx.MockTransport(refused)).session("x"))


def test_a_connection_closed_by_a_restart_is_made_again(web):
    web.login()
    inner, calls = httpx.ASGITransport(app=Private(web.state, "voice-pdm").app()), []

    class Closed(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            calls.append(1)
            if len(calls) == 1:
                raise httpx.RemoteProtocolError("Server disconnected")
            return await inner.handle_async_request(request)

    assert run(VoiceApps("voice-pdm", transport=Closed()).session(web.cookie)).userid == END_USER


def test_a_renewed_certificate_is_trusted_besides_the_one_in_service(web, certificate):
    old, new, newer = certificate(), certificate(), certificate()
    web.store.set_settings({"cucm.ca_pem": old.pem})
    run(web.state.apply())
    clm = apps(web, "voice-clm")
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
    page = web.browser.get("/voice-apps/settings/cucm").text
    assert newer.sha256 in page and "by voice-clm" in page


def test_a_certificate_given_stays_trusted_until_it_expires(web, certificate, monkeypatch):
    """CUCM has two in service (tomcat, tomcat-ECDSA), each renewed at its own pace: one renewed again and again never
    pushes the other out."""
    clm = apps(web, "voice-clm")
    rsa, *others = [certificate() for _ in range(5)]
    for given in (rsa, *others):
        run(clm.cucm_certificate_renewed(given.pem))
    assert run(clm.settings()).renewed_pem == "\n".join(c.pem for c in (*reversed(others), rsa))
    monkeypatch.setattr(private, "MAX_RENEWED", 3)  # never more than its setting may hold
    last = certificate()
    run(clm.cucm_certificate_renewed(last.pem))
    assert run(clm.settings()).renewed_pem == "\n".join(c.pem for c in (last, others[3], others[2]))
    monkeypatch.setattr(private, "MAX_PEM", 2 * len(last.pem) + 100)
    newest = certificate()
    run(clm.cucm_certificate_renewed(newest.pem))
    assert run(clm.settings()).renewed_pem == f"{newest.pem}\n{last.pem}"
    monkeypatch.setattr("voiceapps.certinfo.CertInfo.expired", property(lambda self: True))
    once_more = certificate()
    run(clm.cucm_certificate_renewed(once_more.pem))
    assert run(clm.settings()).renewed_pem == once_more.pem


def test_a_certificate_is_refused_from_others_and_for_others(web, certificate):
    with pytest.raises(Refused, match="may not"):
        run(apps(web, "voice-pdm").cucm_certificate_renewed(certificate().pem))
    clm = apps(web, "voice-clm")
    for pem, why in ((certificate("cucm-other.example.test").pem, "not for"), ("", "no readable"),
                     ("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----", "no readable")):
        with pytest.raises(Refused, match=why):
            run(clm.cucm_certificate_renewed(pem))
    assert run(clm.settings()).renewed_pem == ""


def test_while_its_product_file_cannot_be_used_an_application_is_told_to_wait(web):
    """Never "no account any more": it goes on with the settings it has."""
    web.login()
    pdm = apps(web, "voice-pdm")
    csrf = run(pdm.session(web.cookie)).csrf
    write_products(web.installed.folder, {"voice-pdm": "name = \n"})
    web.clock[0] += 60
    for ask in (lambda: pdm.settings(), lambda: pdm.session(web.cookie), lambda: pdm.logout(web.cookie, csrf),
                lambda: pdm.cucm_certificate_renewed("x")):
        with pytest.raises(Unavailable, match="voice-pdm is not among the applications of this server now"):
            run(ask())
    assert len(web.state.sessions._sessions) == 1


def test_an_error_of_the_service_is_not_a_refusal():
    apps = VoiceApps("voice-clm", transport=httpx.MockTransport(lambda request: httpx.Response(500, text="no JSON")))
    for ask in (lambda: apps.cucm_certificate_renewed("x"), lambda: apps.settings(), lambda: apps.logout("x", "y")):
        with pytest.raises(Unavailable):
            run(ask())


def test_settings_without_cucm_never_replace_good_ones(web, monkeypatch, caplog):
    """voice-apps installed again, its wizard not done yet: the phones go on."""
    monkeypatch.setattr("voiceapps_client.WATCH_SECONDS", 0.01)
    pdm, seen = apps(web, "voice-pdm"), []
    good = run(pdm.settings())
    answers = [Settings(version=1), Settings(version=1), good, Settings(version=9, publisher="cucm-b.example.test")]

    async def settings():
        return answers.pop(0) if len(answers) > 1 else answers[0]

    async def changed(settings):
        seen.append(settings.publisher)

    async def scenario():
        job = asyncio.create_task(pdm.watch(changed, good))
        await asyncio.sleep(0.3)
        job.cancel()

    monkeypatch.setattr(pdm, "settings", settings)
    run(scenario())
    assert seen == ["cucm-b.example.test"]
    assert caplog.text.count("CUCM is no longer set up in voice-apps") == 1


HOME = System("id-1", "Home", "home-assistant", "http://192.0.2.50:8123", "token", secret="a-token")
WITH_SYSTEMS = 'name = "XYZ Administration"\nurl = "/xyz/"\nconnected_systems = true\n'


def test_only_an_application_with_the_right_gets_the_connected_systems(web):
    web.store.save_system(HOME, "bjones", new_secret=True)
    write_products(web.installed.folder, {"voice-xyz": WITH_SYSTEMS})
    web.clock[0] += 60
    settings = run(apps(web, "voice-xyz").settings())
    assert settings.systems == (HOME,) and settings.system("id-1").secret == "a-token"
    assert settings.password == ""  # a right of its own
    for key in ("voice-pdm", "voice-clm"):
        assert run(apps(web, key).settings()).systems == ()

        async def answer(key=key):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=Private(web.state, key).app()),
                                         base_url="http://voice-apps") as http:
                return (await http.get("/settings")).text

        assert "a-token" not in run(answer()) and "systems" not in run(answer())


def test_a_change_of_the_systems_reaches_the_applications_that_have_them_and_only_them(web, monkeypatch):
    monkeypatch.setattr("voiceapps_client.WATCH_SECONDS", 0.01)
    write_products(web.installed.folder, {"voice-xyz": WITH_SYSTEMS})
    web.clock[0] += 60
    xyz, pdm, seen, other = apps(web, "voice-xyz"), apps(web, "voice-pdm"), [], []

    async def scenario():
        async def told(settings):
            seen.append([s.name for s in settings.systems])

        async def told_too(settings):
            other.append(settings.version)

        jobs = [asyncio.create_task(xyz.watch(told)), asyncio.create_task(pdm.watch(told_too))]
        for change in (None, lambda: web.store.save_system(HOME, new_secret=True), lambda: web.store.delete_systems(["id-1"])):
            if change:
                change()
            for _ in range(200):
                await asyncio.sleep(0.01)
                if len(seen) == {None: 1}.get(change, len(seen)) and seen and (change is None or seen[-1] != before):
                    break
            before = seen[-1]
        await asyncio.sleep(0.1)
        for job in jobs:
            job.cancel()

    run(scenario())
    assert seen == [[], ["Home"], []] and other == [web.store.settings_version()]


def test_a_page_that_is_opened_brings_a_change_of_the_systems_at_once(web):
    """The answer about the session has the number of the settings: watch() does not wait for its 30 seconds."""
    web.login()
    write_products(web.installed.folder, {"voice-xyz": WITH_SYSTEMS + "shared_login = true\n"})
    web.clock[0] += 60
    xyz, pdm = apps(web, "voice-xyz"), apps(web, "voice-pdm")

    async def scenario():
        for one in (xyz, pdm):
            await one.settings()
            one._changed.clear()
        web.store.save_system(HOME, new_secret=True)
        for one in (xyz, pdm):
            await one.session(web.cookie)
        assert xyz._changed.is_set() and not pdm._changed.is_set()

    run(scenario())


def test_the_systems_are_given_before_cucm_is_set_up(fresh):
    """Else an application would believe that they were all deleted."""
    fresh.store.save_system(HOME, new_secret=True)
    write_products(fresh.installed.folder, {"voice-xyz": WITH_SYSTEMS})
    fresh.clock[0] += 60
    settings = run(apps(fresh, "voice-xyz").settings())
    assert not settings.ready and settings.systems == (HOME,)


def test_requests_that_make_no_sense_are_refused(web):
    async def ask(method, path, **more):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=Private(web.state, "voice-pdm").app()),
                                     base_url="http://voice-apps") as http:
            return (await http.request(method, path, **more)).status_code

    assert run(ask("POST", "/session", content=b"nonsense")) == 401
    assert run(ask("POST", "/session", json=["x"])) == 401
    assert run(ask("GET", "/session")) == 405
    assert run(ask("POST", "/cucm-certificate", json={"pem": "x"})) == 403
    assert run(ask("POST", "/session", content=b"{" + b" " * 20_000 + b"}")) == 413
    assert END_PASSWORD  # (never sent here)


# ----- the servers behind the sockets ------------------------------------------------------------------


@pytest.fixture
def tcp(monkeypatch):
    """TCP stands in for the Unix sockets, so that these tests also run where there are none. Returns each port."""
    ports = {}

    def listen(path):
        sock = socket.create_server(("127.0.0.1", 0))
        path.touch()
        ports[path.parent.name] = sock.getsockname()[1]
        return sock

    monkeypatch.setattr(private, "listen", listen)
    monkeypatch.setattr(private, "may_connect", lambda sock, key: True)
    return ports


def test_only_the_applications_own_system_user_is_answered(monkeypatch):
    """Apache's user enters the folder too (it is in the application's group): the kernel says who connects."""
    monkeypatch.setattr(socket, "SO_PEERCRED", 17, raising=False)
    users = {"voice-pdm": 990, "voice-clm": 991}
    monkeypatch.setattr(private, "pwd", SimpleNamespace(getpwnam=lambda name: SimpleNamespace(pw_uid=users[name])))

    def asked_by(uid, key):
        sock = SimpleNamespace(getsockopt=lambda level, option, size: struct.pack("3i", 4242, uid, 33))
        return private.may_connect(sock, key)

    assert asked_by(990, "voice-pdm") and asked_by(0, "voice-pdm")
    for uid, key in ((33, "voice-pdm"), (991, "voice-pdm"), (65534, "voice-pdm"), (990, "voice-gone")):
        assert not asked_by(uid, key)


def test_a_connection_of_somebody_else_is_closed_unread(web, tmp_path, monkeypatch, caplog, tcp):
    who = []
    monkeypatch.setattr(private, "may_connect", lambda sock, key: who.append(key) or len(who) > 1)
    (tmp_path / "run" / "voice-pdm").mkdir(parents=True)

    async def scenario():
        sockets = Sockets(web.state, tmp_path / "run")
        await sockets.sync()
        await asyncio.sleep(0.1)
        async with httpx.AsyncClient(trust_env=False) as http:
            with pytest.raises(httpx.TransportError):
                await http.get(f"http://127.0.0.1:{tcp['voice-pdm']}/settings")
            assert (await http.get(f"http://127.0.0.1:{tcp['voice-pdm']}/settings")).status_code == 200
        await sockets._stop(list(sockets._running))

    run(scenario())
    assert who == ["voice-pdm"] * 2 and caplog.text.count("refused a connection to its private socket") == 1


def test_one_applications_mistake_never_ends_the_others_login(web, tmp_path, monkeypatch, caplog, tcp):
    """A product file saved by an editor in another encoding than UTF-8; then an error nobody thought of."""
    monkeypatch.setattr(private, "LOOK_SECONDS", 0.01)
    for key in ("voice-pdm", "voice-clm"):
        (tmp_path / "run" / key).mkdir(parents=True)
    file = web.installed.folder / "voice-pdm.toml"
    good = file.read_bytes()

    async def scenario():
        sockets = Sockets(web.state, tmp_path / "run")
        job = asyncio.create_task(sockets.run())
        await asyncio.sleep(0.1)
        assert set(sockets._running) == {"voice-pdm", "voice-clm"}
        file.write_bytes('name = "T\u00e9l\u00e9phonie"\nurl = "/pdm/"\n'.encode("cp1252"))
        web.clock[0] += 60
        await asyncio.sleep(0.3)
        assert set(sockets._running) == {"voice-clm"} and not job.done()
        file.write_bytes(good)
        web.clock[0] += 60
        await asyncio.sleep(0.3)
        assert set(sockets._running) == {"voice-pdm", "voice-clm"}
        with monkeypatch.context() as broken:
            broken.setattr(sockets, "wanted", lambda: 1 / 0)
            await asyncio.sleep(0.05)
        assert not job.done() and "ZeroDivisionError" in caplog.text and set(sockets._running) == {"voice-pdm", "voice-clm"}
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        assert not sockets._running

    run(scenario())


def test_each_applications_socket_follows_its_folder(web, tmp_path, caplog, tcp):
    """Served when the folder appears, again when it is made again, no more when it goes."""
    caplog.set_level("INFO")
    ports = tcp
    folder = tmp_path / "run"
    (folder / "voice-pdm").mkdir(parents=True)
    (folder / "voice-gone").mkdir()  # no such application

    async def version(key):
        async with httpx.AsyncClient(trust_env=False) as http:
            return (await http.get(f"http://127.0.0.1:{ports[key]}/settings")).json()["cucm"].get("api_user")

    async def scenario():
        sockets = Sockets(web.state, folder)
        await sockets.sync()
        await asyncio.sleep(0.1)
        assert set(ports) == {"voice-pdm"} and await version("voice-pdm") == API_USER
        (folder / "voice-clm").mkdir()
        await sockets.sync()
        await asyncio.sleep(0.1)
        assert await version("voice-clm") is None  # each one on its own socket, with its own rights
        first = ports["voice-pdm"]
        (folder / "voice-pdm" / "apps.sock").unlink()  # the folder made again
        await sockets.sync()
        await asyncio.sleep(0.1)
        assert ports["voice-pdm"] != first and await version("voice-pdm") == API_USER
        shutil.rmtree(folder / "voice-clm")
        await sockets.sync()
        with pytest.raises(httpx.ConnectError):
            await version("voice-clm")
        await sockets._stop(list(sockets._running))

    run(scenario())
    assert "Uvicorn running on" not in caplog.text and caplog.text.count("its private socket is") == 3


def test_a_socket_that_cannot_be_opened_is_said_once_and_tried_again(web, tmp_path, monkeypatch, caplog):
    def listen(path):
        raise OSError(30, "Read-only file system")

    monkeypatch.setattr(private, "listen", listen)
    (tmp_path / "run" / "voice-pdm").mkdir(parents=True)

    async def scenario():
        sockets = Sockets(web.state, tmp_path / "run")
        for _ in range(3):
            await sockets.sync()

    run(scenario())
    assert caplog.text.count("cannot listen on") == 1 and "Read-only file system" in caplog.text


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="no Unix socket here")
def test_the_library_reaches_its_unix_socket(web, tmp_path, monkeypatch):
    (tmp_path / "voice-pdm").mkdir()
    monkeypatch.setattr(private, "pwd", SimpleNamespace(getpwnam=lambda name: SimpleNamespace(pw_uid=os.getuid())))

    async def scenario():
        sockets = Sockets(web.state, tmp_path)
        await sockets.sync()
        await asyncio.sleep(0.1)
        monkeypatch.setattr("voiceapps_client.SOCKET", str(tmp_path / "{key}" / "apps.sock"))
        pdm = VoiceApps("voice-pdm")
        assert (await pdm.settings()).password == API_PASSWORD
        await pdm.aclose()
        await sockets._stop(list(sockets._running))

    run(scenario())
