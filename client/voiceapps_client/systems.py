"""The connected systems: the Home Assistant servers and the other devices asked over HTTP, that an administrator sets once
for all the applications on Voice Apps Administration, System > Connected Systems (level 11; the right connected_systems in
the product file).

    settings.systems                             # they come with the settings: VoiceApps.settings(), VoiceApps.watch()
    system = settings.system(id)                 # the id is what an application keeps; None: it was deleted

    client = SystemClient("voice-xyz")           # one for the whole application
    try:
        answer = await client.ask(system, "GET", "/api/states/light.kitchen", limit=5)
    except SystemProblem as problem:             # str(problem) is a sentence for a page or the journal
        ...
    answer.json()

A request stays on the address of its system: no redirection is followed, no proxy of the server's environment is used, no
cookie is kept. The password or the token goes nowhere else, and is never in a problem's text nor in a log. Each request has a
connection of its own: many small devices serve one at a time, and close it when they like.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import socket
import ssl
import zlib
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field, fields
from typing import Any
from urllib.parse import urlsplit

import httpx

__all__ = ["AUTHS", "HOME_ASSISTANT", "HTTP", "KINDS", "Answer", "System", "SystemClient", "SystemProblem"]

HOME_ASSISTANT, HTTP = "home-assistant", "http"
KINDS = {HOME_ASSISTANT: "Home Assistant", HTTP: "HTTP"}
AUTHS = {"none": "< None >", "password": "User and Password", "token": "Token (Bearer)", "header": "Header"}
REFUSES = {"none": "asks for an authentication", "password": "refuses the user or the password", "token": "refuses the token",
           "header": "refuses the header"}  # a 401, by System.auth
COMPRESSIONS = {"gzip", "x-gzip", "deflate", "br", "zstd", "compress", "x-compress"}
LONGEST = 1024 * 1024  # bytes of an answer, unless ask() is told another limit
HEADER_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")  # RFC 9110, a token
TYPE_RE = re.compile(r"([!-~]([ -~]*[!-~])?)?")  # a content type, or none
PLACE_RE = re.compile(r"https?://[A-Za-z0-9._\[\]:-]{1,260}")  # of a redirection: a device may answer anything


@dataclass(frozen=True)
class System:
    """A connected system, as an administrator set it."""

    id: str  # never changes, and never names another system
    name: str  # for the pages: it may change
    kind: str  # HOME_ASSISTANT or HTTP. Another one is of a later version of Voice Apps: leave this system aside
    address: str  # http(s)://host[:port], without a "/" at its end
    auth: str = "none"  # one of AUTHS; "token" for Home Assistant
    user: str = ""  # the user (auth "password"), or the name of the header (auth "header")
    check_certificate: bool = True
    secret: str = field(default="", repr=False)  # the password, the token, or the value of the header

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> System:
        """What Voice Apps, or Settings.dump(), gives, perhaps of another version."""
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


class SystemProblem(Exception):
    """The system did not do what was asked, or nobody knows: a whole sentence.

    `status`: what it answered, 0 when no whole answer came. `sent`: the request left. With no status, it may then have been
    obeyed: do not send again what must not be done twice. `elsewhere`: where a redirection leads, "https://host:port"."""

    def __init__(self, text: str, *, status: int = 0, sent: bool = False, elsewhere: str = "") -> None:
        super().__init__(text)
        self.status, self.sent, self.elsewhere = status, sent, elsewhere


@dataclass(frozen=True)
class Answer:
    status: int  # 2xx
    content_type: str  # "image/jpeg", without its parameters
    content: bytes

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace").removeprefix("\ufeff")

    def json(self) -> Any:
        """Raises ValueError."""
        try:
            return json.loads(self.content)
        except RecursionError:
            raise ValueError("the answer is nested too deeply") from None


class SystemClient:
    """Asks the connected systems. One for the whole application, for any number of requests at the same time. It keeps
    nothing open: there is nothing to close at the end."""

    def __init__(self, agent: str = "voice-apps", *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        """`agent`: the application's name, which the systems may write in their journals. `transport`: for tests."""
        self._agent, self._transport = agent, transport
        self._tls: dict[bool, ssl.SSLContext] = {}  # {is the certificate checked: how}

    async def ask(self, system: System, method: str, path: str, *, data: Any = None, content: bytes | str = b"",
                  content_type: str = "", limit: float = 10, longest: int = LONGEST) -> Answer:
        """One request. `path` begins with "/", and may hold a query. `data`: sent as JSON; or `content`, as it is. The whole
        request has `limit` seconds, however slowly the system answers, and its answer `longest` bytes. Raises
        SystemProblem, also for an answer that is not a 2xx."""
        name = f"“{system.name}”" if system.name else "The system"
        url = _url(system, path, name)
        if data is not None:
            content, content_type = json.dumps(data), content_type or "application/json"
        if not HEADER_RE.fullmatch(method) or not TYPE_RE.fullmatch(content_type):
            raise SystemProblem(f"{name} was not asked: the method or the content type has a character that HTTP does not take.")
        content = content.encode() if isinstance(content, str) else content
        headers: dict[str, Any] = {"User-Agent": self._agent, "Accept": "*/*", "Accept-Encoding": "identity",
                                   "Connection": "close", **({"Content-Type": content_type} if content and content_type else {})}
        request = httpx.Request(method, url, content=content or None, headers={**headers, **_authentication(system, name)})
        sent, connection = self._transport is not None, None  # a test's transport tells nothing: it has the request

        async def trace(event: str, info: Any) -> None:
            nonlocal sent, connection
            if event == "connection.connect_tcp.complete":
                connection = info["return_value"]
            sent = sent or event.endswith(".send_request_headers.started")

        request.extensions["trace"] = trace
        try:
            async with asyncio.timeout(limit):
                response = await self._opens(system.check_certificate).handle_async_request(request)
                try:
                    if not response.is_success:
                        raise _refusal(system, url, response, name)
                    return Answer(response.status_code, response.headers.get("content-type", "").partition(";")[0].strip(),
                                  await _content(response, longest, name))
                finally:
                    await response.aclose()
        except TimeoutError:
            seconds = f"{limit:g} second{'' if limit == 1 else 's'}"
            raise SystemProblem(f"{name} did not answer in {seconds}." if sent else
                                f"{name} does not answer: no connection in {seconds}.", sent=sent) from None
        except (httpx.HTTPError, OSError) as exc:
            sent = sent and not isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
            raise SystemProblem(f"{name} closed the connection without a whole answer." if sent else
                                f"{name} does not answer: {_why(exc)}.", sent=sent) from None
        finally:
            if connection is not None:  # httpcore forgets one that is given up during its TLS handshake, and it stays open
                await connection.aclose()

    def _opens(self, checked: bool) -> httpx.AsyncBaseTransport:
        """A transport for one request: one that serves several keeps for ever what was given up at the wrong moment. The
        transport alone: a client of httpx would prepare the redirections, and fail on a strange one."""
        if self._transport is not None:
            return self._transport
        if checked not in self._tls:
            self._tls[checked] = tls_context(checked)
        return httpx.AsyncHTTPTransport(verify=self._tls[checked], trust_env=False)


def tls_context(checked: bool = True) -> ssl.SSLContext:
    """TLS for the connected systems. Checked: by the authorities that this server knows. A company's own authority often
    lacks extensions that Python 3.13 and later ask for in strict mode, so strict mode is off, as for CUCM."""
    context = ssl.create_default_context()
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    if not checked:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


# ----- the parts of a request ----------------------------------------------------------------------------------------


def _url(system: System, path: str, name: str) -> httpx.URL:
    """With one "/" at its start, a path cannot change the host nor the port before it."""
    if not path.startswith("/") or path.startswith("//"):
        raise SystemProblem(f"{name} was not asked: the path must begin with one “/”.")
    try:
        url = httpx.URL(system.address + path)
        if url.host and "#" not in path:  # what follows a "#" would not be sent
            return url
    except (httpx.InvalidURL, ValueError):  # a name "xn--..." that is none, too
        pass
    raise SystemProblem(f"{name} was not asked: its address or the path has a character that an address cannot have.")


def _authentication(system: System, name: str) -> dict[str, bytes]:
    if system.auth == "none":
        return {}
    if not system.secret:
        raise SystemProblem(f"{name} was not asked: its password or its token is not set.")
    # Before httpx, which would say the value of a wrong header in its error.
    if any(ord(c) < 32 or ord(c) == 127 for c in system.secret + system.user) or system.secret != system.secret.strip():
        raise _wrong_character(name)
    if system.auth == "password":
        return {"Authorization": b"Basic " + base64.b64encode(f"{system.user}:{system.secret}".encode())}
    if system.auth == "token":
        return {"Authorization": b"Bearer " + system.secret.encode()}
    if system.auth != "header" or not HEADER_RE.fullmatch(system.user):
        raise SystemProblem(f"{name} was not asked: this version does not know its authentication.")
    return {system.user: system.secret.encode()}


async def _content(response: httpx.Response, longest: int, name: str) -> bytes:
    """The whole answer. Some devices compress it whatever they are asked. httpx would unpack it before anybody can count: 1 KB
    may hold gigabytes."""
    def problem(text: str) -> SystemProblem:
        return SystemProblem(f"{name} answered {text}: the answer was not read.", status=response.status_code, sent=True)

    parts, size, long = [], 0, f"with more than {longest // 1024} KB"
    async for part in response.stream:  # as it came
        parts.append(part)
        size += len(part)
        if size > longest:
            raise problem(long)
    content, codings = b"".join(parts), response.headers.get("content-encoding", "").lower().split(",")
    packed = [one.strip() for one in codings if one.strip() in COMPRESSIONS]  # some write "utf-8" there, or "none"
    if not content or not packed:
        return content
    if packed not in (["gzip"], ["x-gzip"]):
        raise problem("in a compressed form that was not asked for")
    unpacks = zlib.decompressobj(wbits=31)
    try:
        content = unpacks.decompress(content, longest + 1)
    except zlib.error:
        raise problem("in a compressed form that cannot be read") from None
    if len(content) > longest:
        raise problem(long)
    if not unpacks.eof:
        raise problem("in a compressed form that cannot be read")
    return content


def _wrong_character(name: str) -> SystemProblem:
    return SystemProblem(f"{name} was not asked: its user, its header or its token has a character that HTTP does not take.")


def _refusal(system: System, url: httpx.URL, response: httpx.Response, name: str) -> SystemProblem:
    status = response.status_code
    code = f"{status} {httpx.codes.get_reason_phrase(status)}".rstrip()
    if status == 401:
        asks = ", ".join(response.headers.get_list("www-authenticate")).lower()
        if system.auth == "password" and "digest" in asks and "basic" not in asks:
            return SystemProblem(f"{name} asks for HTTP Digest, which is not possible here: only HTTP Basic is ({code}).",
                                 status=status, sent=True)
        return SystemProblem(f"{name} {REFUSES.get(system.auth, 'refuses the authentication')} ({code}).", status=status,
                             sent=True)
    if response.has_redirect_location:
        there = _origin(url, response.headers["location"])
        return SystemProblem(f"{name} answered with a redirection{f' to {there}' if there else ''} ({code}), which is not "
                             "followed.", status=status, sent=True, elsewhere=there)
    return SystemProblem(f"{name} answered {code}.", status=status, sent=True)


def _origin(url: httpx.URL, location: str) -> str:
    """Where a redirection leads: "https://host:port", without its path, which may hold anything."""
    try:
        parts = urlsplit(str(url.join(location)))
    except (httpx.InvalidURL, ValueError):
        return ""
    place = f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}"
    return place if PLACE_RE.fullmatch(place) else ""


def _causes(exc: BaseException | None) -> Iterator[BaseException]:
    while exc is not None:
        yield exc
        if isinstance(exc, BaseExceptionGroup):  # a name with several addresses
            for one in exc.exceptions:
                yield from _causes(one)
        exc = exc.__cause__ or exc.__context__


def _why(exc: BaseException) -> str:
    for one in _causes(exc):
        if isinstance(one, ssl.SSLCertVerificationError):
            return f"its certificate is not accepted ({one.verify_message})"
        if isinstance(one, ssl.SSLError):
            return "no secure connection could be made (is https right for this port?)"
        if isinstance(one, socket.gaierror):
            return "its name is not known"
        if isinstance(one, ConnectionRefusedError):
            return "it refuses the connection"
    return "no connection could be made"
