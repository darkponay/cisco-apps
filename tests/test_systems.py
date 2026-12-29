"""The library's client of the connected systems (voiceapps_client/systems.py), against servers on 127.0.0.1: what is sent,
what is a problem, and that a password or a token never leaves for another place, nor for a text."""

import asyncio
import gc
import gzip
import logging
import socket
import ssl
import time
import traceback
import tracemalloc
from contextlib import contextmanager
from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from threading import Thread

import httpx
import pytest
from voiceapps_client import Settings
from voiceapps_client.systems import (
    HOME_ASSISTANT,
    HTTP,
    KINDS,
    Answer,
    System,
    SystemClient,
    SystemProblem,
    tls_context,
)

SECRET = "s3cret-é"


class Device(ThreadingHTTPServer):
    """A device: answers {(method, target): (status, body, headers)}; what it was asked is in `asked`."""

    daemon_threads = True

    def __init__(self, tls: ssl.SSLContext | None = None) -> None:
        self.answers, self.asked, self.connections = {("GET", "/"): (200, "hello", {})}, [], 0
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http{'s' if tls else ''}://127.0.0.1:{self.server_address[1]}"
        if tls:
            self.socket = tls.wrap_socket(self.socket, server_side=True)

    def process_request(self, *args):
        self.connections += 1
        super().process_request(*args)

    def handle_error(self, request, client_address):
        pass  # a client that refuses the certificate, or that stops reading


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.asked.append((self.command, self.path, dict(self.headers.items()), body))
        status, content, headers = self.server.answers.get((self.command, self.path), (404, "", {}))
        if callable(content):
            return content(self)
        content = content.encode() if isinstance(content, str) else content
        self.send_response(status)
        for name, value in {"Content-Length": str(len(content)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    do_GET = do_POST = do_PUT = answer

    def log_message(self, *args):
        pass


@contextmanager
def serving(tls=None):
    device = Device(tls)
    Thread(target=device.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield device
    finally:
        device.shutdown()
        device.server_close()


@pytest.fixture
def device():
    with serving() as device:
        yield device


def system(address, auth="none", user="", secret="", **more) -> System:
    return System("1", "Relay", HTTP, address, auth, user, secret=secret, **more)


def ask(system, method="GET", path="/", **more):
    async def whole():
        return await SystemClient("voice-xyz").ask(system, method, path, **more)

    return asyncio.run(whole())


def problem(system, method="GET", path="/", **more) -> SystemProblem:
    with pytest.raises(SystemProblem) as caught:
        ask(system, method, path, **more)
    written = "".join(traceback.format_exception(caught.value))
    assert SECRET not in written
    return caught.value


# ----- what is sent --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("auth", "user", "name", "value"), [
    ("none", "", "Authorization", None),
    ("password", "bob", "Authorization", "Basic Ym9iOnMzY3JldC3DqQ=="),
    ("token", "", "Authorization", "Bearer s3cret-é"),
    ("header", "X-Api-Key", "X-Api-Key", "s3cret-é"),
])
def test_each_authentication(device, auth, user, name, value):
    answer = ask(system(device.url, auth, user, "" if auth == "none" else SECRET))
    assert (answer.status, answer.text) == (200, "hello")
    sent = device.asked[0][2]
    assert (sent.get(name) and sent[name].encode("latin-1").decode()) == value
    assert (sent["User-Agent"], sent["Accept-Encoding"], sent["Connection"]) == ("voice-xyz", "identity", "close")


def test_what_is_asked_and_what_comes_back(device):
    device.answers["POST", "/api/services/light/toggle?a=1"] = (201, '{"done": "é"}', {"Content-Type": "application/json; x=1"})
    device.answers["PUT", "/raw"] = (204, "", {})
    answer = ask(system(device.url), "POST", "/api/services/light/toggle?a=1", data={"entity_id": "light.kitchen"})
    assert (answer.status, answer.content_type, answer.json()) == (201, "application/json", {"done": "é"})
    method, target, headers, body = device.asked[0]
    assert (headers["Content-Type"], body) == ("application/json", b'{"entity_id": "light.kitchen"}')
    assert ask(system(device.url), "PUT", "/raw", content="<é/>", content_type="text/xml").content == b""
    assert device.asked[1][2]["Content-Type"] == "text/xml" and device.asked[1][3] == "<é/>".encode()
    with pytest.raises(ValueError):
        ask(system(device.url)).json()


def test_each_request_has_its_connection_and_no_cookie_is_kept(device):
    device.answers["GET", "/"] = (200, "hello", {"Set-Cookie": "session=1; Path=/"})

    async def several():
        client = SystemClient()
        for checked in (True, True, False):
            await client.ask(system(device.url, check_certificate=checked), "GET", "/")

    asyncio.run(several())
    assert len(device.asked) == device.connections == 3 and all("Cookie" not in asked[2] for asked in device.asked)


def test_a_device_that_serves_one_connection_at_a_time():
    """As many small ones do. It answers in HTTP/1.1, and would wait for the next request on a connection left open."""
    class Small(HTTPServer):
        answers, asked = {("GET", "/"): (200, "hello", {})}, []

    device = Small(("127.0.0.1", 0), Handler)
    Thread(target=device.serve_forever, args=(0.02,), daemon=True).start()
    own = system(f"http://127.0.0.1:{device.server_address[1]}")

    async def together():
        one, two = SystemClient(), SystemClient()
        return await asyncio.gather(*(client.ask(own, "GET", "/", limit=5) for client in (one, one, two)))

    try:
        assert [answer.text for answer in asyncio.run(together())] == ["hello"] * 3
    finally:
        device.shutdown()
        device.server_close()


def test_a_device_that_closes_after_its_answer_loses_no_request(device):
    """Without saying it: a request sent on this connection a moment later would never arrive."""
    def closes(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "2")
        handler.end_headers()
        handler.wfile.write(b"ok")
        time.sleep(0.002)
        handler.close_connection = True

    device.answers["POST", "/"] = (200, closes, {})

    async def many():
        client = SystemClient()
        return [(await client.ask(system(device.url), "POST", "/", content="x")).text for _ in range(40)]

    assert asyncio.run(many()) == ["ok"] * 40 and len(device.asked) == 40


def test_no_proxy_of_the_environment_is_used(device, monkeypatch):
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    assert ask(system(device.url, "token", secret=SECRET)).text == "hello"


@pytest.mark.parametrize("path", ["//x.example.net/", "relay/0", "@x.example.net/", ".x.example.net/", ":81/", "",
                                  "http://x.example.net/", "/a\nb", "/\x00", "/light?color=#ff0000"])
def test_a_path_never_leaves_the_address_of_its_system(device, path):
    refused = problem(system(device.url, "token", secret=SECRET), path=path)
    assert "was not asked" in str(refused) and not refused.sent and not device.asked


@pytest.mark.parametrize(("auth", "user", "secret"), [
    ("token", "", ""), ("token", "", f"{SECRET}\r\nX-Other: b"), ("token", "", f" {SECRET}"), ("password", "bob\n", SECRET),
    ("header", "X Api", SECRET), ("header", "", SECRET), ("header", "X-Api-Key", f"{SECRET}\x7f"), ("digest", "bob", SECRET)])
def test_an_authentication_that_cannot_be_sent(device, auth, user, secret):
    refused = problem(system(device.url, auth, user, secret))
    assert str(refused).startswith("“Relay” was not asked: ") and not refused.sent and not device.asked


@pytest.mark.parametrize("address", ["http://xn--a", "http://xn--0.example.net", "http://192.0.2.300", "http://"])
def test_an_address_that_nobody_can_ask(address):
    refused = problem(system(address, "token", secret=SECRET))
    assert str(refused) == "“Relay” was not asked: its address or the path has a character that an address cannot have."


@pytest.mark.parametrize(("method", "content_type"), [
    ("GET ", ""), ("PÖST", ""), ("", ""), ("POST", "text/xml "), ("POST", "text/plain; name=é"), ("POST", "a\r\nX-Other: b")])
def test_a_method_or_a_content_type_that_cannot_be_sent(device, method, content_type):
    refused = problem(system(device.url, "token", secret=SECRET), method, content="x", content_type=content_type)
    assert str(refused).endswith("the method or the content type has a character that HTTP does not take.")
    assert not refused.sent and not device.asked


# ----- what is a problem ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("auth", "status", "text"), [
    ("none", 401, "“Relay” asks for an authentication (401 Unauthorized)."),
    ("password", 401, "“Relay” refuses the user or the password (401 Unauthorized)."),
    ("token", 401, "“Relay” refuses the token (401 Unauthorized)."),
    ("header", 401, "“Relay” refuses the header (401 Unauthorized)."),
    ("token", 404, "“Relay” answered 404 Not Found."), ("token", 500, "“Relay” answered 500 Internal Server Error."),
    ("token", 304, "“Relay” answered 304 Not Modified."), ("token", 599, "“Relay” answered 599.")])
def test_only_a_2xx_is_an_answer(device, auth, status, text):
    device.answers["GET", "/"] = (status, "", {})
    refused = problem(system(device.url, auth, "X-Api-Key", "" if auth == "none" else SECRET))
    assert (str(refused), refused.status, refused.sent) == (text, status, True)


def test_a_redirection_is_told_and_never_followed(device):
    with serving() as other:
        for location, there in ((f"{other.url}/in?token=1", other.url), ("/ui", device.url), ("http://[relay/", ""),
                                ("https://bob:pw@x.example.net/", "https://x.example.net"), ("ftp://x.example.net/", ""),
                                (f"http://{'x' * 300}/", ""), ("mailto:x", ""), ("http:foo", device.url), ("javascript:alert(1)", ""),
                                ("http://x:abc/", ""), ("http://xn--a/", "http://xn--a")):
            device.answers["GET", "/"] = (302, "", {"Location": location})
            refused = problem(system(device.url, "token", secret=SECRET))
            assert (refused.status, refused.elsewhere) == (302, there)
            to = f" to {there}" if there else ""
            assert str(refused) == f"“Relay” answered with a redirection{to} (302 Found), which is not followed."
        assert not other.asked


def test_nobody_answers():
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]
    refused = problem(system(f"http://127.0.0.1:{port}"), limit=8)
    assert str(refused) == "“Relay” does not answer: it refuses the connection." and (refused.status, refused.sent) == (0, False)


def test_a_slow_answer_is_given_up_whole(device):
    """Its bytes come one by one: no single wait is long, the whole is."""
    def slowly(handler):
        handler.send_response(200)
        handler.end_headers()
        for _ in range(100):
            handler.wfile.write(b".")
            time.sleep(0.05)

    device.answers["GET", "/"] = (200, slowly, {})
    began = time.monotonic()
    refused = problem(system(device.url), limit=0.5)
    assert str(refused) == "“Relay” did not answer in 0.5 seconds." and refused.sent
    assert time.monotonic() - began < 3


def test_a_request_that_is_given_up_closes_its_connection():
    """Also during the TLS handshake: a device that serves one connection at a time would wait on it, and answer nobody."""
    opened, closed = [], []

    async def silent(reader, writer):
        opened.append(writer)
        while await reader.read(4096):
            pass
        closed.append(writer)
        writer.close()

    async def scenario():
        server = await asyncio.start_server(silent, "127.0.0.1", 0)
        port, client = server.sockets[0].getsockname()[1], SystemClient()
        gc.disable()  # it would close some of them, one day
        try:
            for scheme, sent in (("https", False), ("http", True)):
                own = system(f"{scheme}://127.0.0.1:{port}")
                with pytest.raises(SystemProblem) as caught:
                    await client.ask(own, "GET", "/", limit=0.2)
                assert caught.value.sent is sent
                task = asyncio.create_task(client.ask(own, "GET", "/", limit=30))
                await asyncio.sleep(0.2)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            for _ in range(200):
                if len(closed) == 4:
                    break
                await asyncio.sleep(0.01)
        finally:
            gc.enable()
        assert len(opened) == len(closed) == 4
        server.close()

    asyncio.run(scenario())


def test_requests_that_are_given_up_at_any_moment_leave_nothing(device):
    """The limit falls anywhere: before the sending, during the answer, during the closing."""
    async def scenario():
        client, given_up = SystemClient(), 0
        for i in range(300):
            try:
                await client.ask(system(device.url), "GET", "/", limit=0.0002 * (i % 40))
            except SystemProblem:
                given_up += 1
        assert 0 < given_up < 300
        assert (await client.ask(system(device.url), "GET", "/")).text == "hello"
        await asyncio.sleep(0.1)
        gc.collect()
        return [one for one in gc.get_objects() if type(one).__name__ == "AsyncHTTPConnection"]

    assert asyncio.run(scenario()) == []


def test_the_transport_of_a_test_tells_what_a_real_one_does():
    async def slow(request):
        await asyncio.sleep(5)

    def raises(exc):
        def handler(request):
            raise exc
        return handler

    for handler, text, sent in (
            (raises(httpx.ReadTimeout("x")), "closed the connection without a whole answer.", True),
            (raises(httpx.RemoteProtocolError("x")), "closed the connection without a whole answer.", True),
            (slow, "did not answer in 0.05 seconds.", True),
            (raises(httpx.ConnectError("x")), "does not answer: no connection could be made.", False)):
        with pytest.raises(SystemProblem) as caught:
            asyncio.run(SystemClient(transport=httpx.MockTransport(handler)).ask(system("http://a"), "GET", "/", limit=0.05))
        assert (str(caught.value), caught.value.sent) == (f"“Relay” {text}", sent)


def test_a_device_that_wants_digest_says_so(device):
    digest, basic = 'Digest realm="relay", nonce="1"', 'Basic realm="relay"'
    for auth, asks, digest_only in (("password", digest, True), ("password", f"{digest}, {basic}", False),
                                    ("password", basic, False), ("token", digest, False)):
        device.answers["GET", "/"] = (401, "", {"WWW-Authenticate": asks})
        refused = problem(system(device.url, auth, "bob", SECRET))
        assert ("asks for HTTP Digest, which is not possible here" in str(refused)) is digest_only
        assert digest_only or " refuses the " in str(refused)


def test_a_connection_that_is_cut_and_an_answer_that_is_too_long(device):
    def cut(handler):
        handler.close_connection = True

    device.answers |= {("POST", "/"): (200, cut, {}), ("GET", "/long"): (200, b"x" * 5000, {})}
    refused = problem(system(device.url), "POST", content="x")
    assert (str(refused), refused.sent) == ("“Relay” closed the connection without a whole answer.", True)
    assert len(ask(system(device.url), path="/long", longest=5000).content) == 5000
    refused = problem(system(device.url), path="/long", longest=4096)
    assert str(refused) == "“Relay” answered with more than 4 KB: the answer was not read." and refused.status == 200


def test_an_answer_that_is_compressed(device):
    """It was not asked for. One that holds much more than what came is given up before it takes the memory."""
    zeros = gzip.compress(bytes(20_000_000))
    answers = {"/": (gzip.compress(b"hello"), "gzip"), "/empty": (b"", "gzip"), "/long": (zeros, "GZip"),
               "/twice": (gzip.compress(zeros), "gzip, gzip"), "/br": (b"x", "br"), "/wrong": (b"hello", "gzip"),
               "/cut": (gzip.compress(b"hello" * 100)[:-9], "gzip")}
    device.answers |= {("GET", path): (200, content, {"Content-Encoding": how}) for path, (content, how) in answers.items()}
    device.answers |= {("GET", f"/{how}"): (200, "hello", {"Content-Encoding": how}) for how in ("UTF-8", "none", "identity")}
    own = system(device.url)
    assert (ask(own).text, ask(own, path="/none").content) == ("hello", b"hello")
    assert ask(own, path="/empty").content == b""
    assert {ask(own, path=f"/{how}").text for how in ("UTF-8", "none", "identity")} == {"hello"}  # they compress nothing
    assert len(ask(own, path="/long", longest=20_000_000).content) == 20_000_000
    tracemalloc.start()
    try:
        for path, why in (("/long", "with more than 1024 KB"), ("/twice", "in a compressed form that was not asked for"),
                          ("/br", "in a compressed form that was not asked for"),
                          ("/wrong", "in a compressed form that cannot be read"),
                          ("/cut", "in a compressed form that cannot be read")):
            refused = problem(own, path=path)
            assert str(refused) == f"“Relay” answered {why}: the answer was not read."
            assert (refused.status, refused.sent) == (200, True)
        assert tracemalloc.get_traced_memory()[1] < 8_000_000
    finally:
        tracemalloc.stop()


def test_an_answer_that_is_no_json():
    for content in (b"", b"<p>", b"[" * 200_000, b'{"a":' * 100_000):
        with pytest.raises(ValueError):
            Answer(200, "application/json", content).json()


def test_a_certificate_is_checked_unless_the_administrator_says_no(certificate):
    own = certificate("127.0.0.1")
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(own.cert, own.key)
    with serving(tls) as device:
        refused = problem(system(device.url, "token", secret=SECRET))
        assert str(refused).startswith("“Relay” does not answer: its certificate is not accepted (") and not refused.sent
        assert not device.asked
        assert ask(system(device.url, "token", secret=SECRET, check_certificate=False)).text == "hello"
        plain = problem(system(device.url.replace("https", "http"), "token", secret=SECRET))
        assert plain.status in (0, 400)


def test_https_on_a_port_without_it(device):
    refused = problem(system(device.url.replace("http:", "https:")))
    assert str(refused) == "“Relay” does not answer: no secure connection could be made (is https right for this port?)."
    assert tls_context().verify_mode == ssl.CERT_REQUIRED and tls_context().check_hostname
    assert tls_context(False).verify_mode == ssl.CERT_NONE


def test_no_secret_is_written(device, caplog):
    caplog.set_level(logging.DEBUG)
    own = system(device.url, "token", secret=SECRET)
    ask(own)
    assert SECRET not in repr(own) and SECRET not in repr(Settings(systems=(own,)))
    written = "".join(record.getMessage() for record in caplog.records)
    assert "httpcore" in {record.name.partition(".")[0] for record in caplog.records}
    assert SECRET not in written and SECRET.encode().decode("latin-1") not in written and "Bearer" not in written


# ----- what an application keeps -------------------------------------------------------------------------------------


def test_the_settings_keep_the_systems():
    one = system("http://192.0.2.40", "header", "X-Api-Key", SECRET, check_certificate=False)
    settings = Settings(version=3, publisher="cucm-pub.example.test", systems=(one, replace(one, id="2", kind="later")))
    assert Settings.load(settings.dump()) == settings
    assert settings.system("1") == one and settings.system("3") is None
    assert Settings.load('{"version": 1, "publisher": "a", "unknown": 1}').systems == ()  # an earlier version's
    assert System.load({**asdict(one), "added_later": 1}) == one
    assert HOME_ASSISTANT in KINDS and "later" not in KINDS
