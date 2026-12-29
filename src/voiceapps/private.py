"""The applications' side door: what voice-apps answers to the applications of this host, each on its own Unix socket.

/run/voice-apps.d/<application>/apps.sock answers this application's system user only: the kernel says who connects
(may_connect), so no password is needed between them. Its folder (voice-apps-update makes it) is not enough: Apache's user
is in the application's group too. JSON over HTTP; the applications use it through the library kept in client/
(docs/developers/contract.md, "The private socket").

    POST /session          {"cookie", "refresh", "roles"}: whose session is this cookie? "roles": true from an application
                           that tells a user from an administrator; without it, a user's session is never given
                           200 {"user", "kind", "name", "role", "csrf", "idle_left", "max_left", "previous_login",
                                "timezone", "apps", "settings"}; "role": "administrator" or "user"
                           401 {"login"}: none any more; "login" is the page to send the browser to
                           503 {"text"}: the rights cannot be checked, or this application is not open to this user;
                           "text" is what the page says, and the session goes on. In the last case also "apps": what is
                           open to this user
    POST /logout           {"cookie", "csrf"}: end the session, in every application
                           200 {"login"}: ended, or none any more; 403 {"error"}: not this session's form token
    GET  /settings         {"version", "cucm": {"publisher", "axl_version", "ca_pem", "renewed_pem"}, "timezone"}, and
                           for an application with the right cucm_password: "api_user" and "password" in "cucm";
                           for one with the right connected_systems: "systems", [{"id", "name", "kind", "address", "auth",
                           "user", "check_certificate", "secret"}] (voiceapps_client.systems.System)
    POST /cucm-certificate {"pem"}: CUCM's new certificate, from the application that renewed it (right cucm_certificate)
    POST /phones           {"lists": {"phones": version the application has, or ""}, "max_age", "wait"}: CUCM's lists, for an
                           application with the right cucm_phones (readings.py). 200 {"publisher", "lists": {"phones":
                           {"version", "asked_at", "problem", "value"}}}: "value" only when the version is another one
    POST /addresses        {"names": names or null (every phone), "version", "max_age", "wait"}: where the phones are
                           registered (the same right). 200 {"publisher", "version", "problem", "addresses"}: "addresses", of
                           every phone, only when the version is another one
                           "publisher": the CUCM that the answer is about. When it is another one than before, what the
                           application has is about phones of another CUCM

Every one answers 503 {"text"} while the application's product file cannot be used: the application goes on with what it
has. The session's cookie is the same for every application: any of them could use the others with it. This is what one login
means; what each application gets beyond it (CUCM's password, the connected systems) is limited by its product file.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import os
import socket
import ssl
import struct
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from uvicorn.protocols.http.h11_impl import H11Protocol
from voiceapps_client import USER

from voiceapps import certinfo
from voiceapps.config import MAX_PEM, RENEWED
from voiceapps.cucm import soap
from voiceapps.products import OWN, Product
from voiceapps.readings import LISTS
from voiceapps.web import access

if TYPE_CHECKING:
    from voiceapps.server import State
    from voiceapps.web.sessions import Session

try:
    import pwd
except ImportError:  # not on Linux (tests on another system): no system user, so nobody but the tests connects
    pwd = None

log = logging.getLogger(__name__)

FOLDER = Path("/run/voice-apps.d")  # one folder in it per application: voice-apps-update makes them
SOCKET = "apps.sock"
LOOK_SECONDS = 3  # a new application's folder is noticed after this long
SMALL_BODY = 16 * 1024
PEM_BODY = 256 * 1024
NAMES_BODY = 64 * 1024
MAX_WAIT = 15  # seconds an application may wait for CUCM
MAX_AGE = 7 * 86400  # seconds: what is older is always read again
NO_PHONES = "this application may not have CUCM's phones"
MAX_RENEWED = 20  # CUCM's certificates kept since renewed, the expired ones aside


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _no(status: int, why: str) -> Response:
    return JSONResponse({"error": why}, status_code=status)


def _seconds(body: dict[str, Any], key: str, high: float) -> float:
    """A number of seconds of a request, from 0 to `high`. Raises ValueError."""
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float) or not value >= 0:
        raise ValueError(f"{key} must be a number of seconds")
    return min(float(value), high)


def _names_match(names: tuple[str, ...], host: str) -> bool:
    """Is `host` one of a certificate's names (a wildcard counts for one label)?"""
    host = host.casefold()
    parent = host.partition(".")[2]
    return any(n.casefold() == host or (n.startswith("*.") and n[2:].casefold() == parent) for n in names)


class Private:
    """The answers to one application."""

    def __init__(self, state: State, key: str) -> None:
        self.state = state
        self.key = key

    def app(self) -> Starlette:
        return Starlette(routes=[
            Route("/session", self._answer(self.session), methods=["POST"], max_body_size=SMALL_BODY),
            Route("/logout", self._answer(self.logout), methods=["POST"], max_body_size=SMALL_BODY),
            Route("/settings", self._answer(self.settings)),
            Route("/cucm-certificate", self._answer(self.certificate), methods=["POST"], max_body_size=PEM_BODY),
            Route("/phones", self._answer(self.phones), methods=["POST"], max_body_size=SMALL_BODY),
            Route("/addresses", self._answer(self.addresses), methods=["POST"], max_body_size=NAMES_BODY),
        ])

    def _answer(self, handler: Callable[[Request, Product], Awaitable[Response]]) -> Callable:
        """`handler`, with the application as installed now: its rights are read again at every request."""

        async def answer(request: Request) -> Response:
            product = self.state.installed.get(self.key)
            if product is None:  # being upgraded, or a mistake in its product file: never "no account any more"
                return JSONResponse({"text": f"{self.key} is not among the applications of this server now (its product "
                                             "file cannot be used?). Try again in a moment."}, status_code=503)
            return await handler(request, product)

        return answer

    def _csrf(self, session: Session) -> str:
        """This application's own form token: the same for the whole session, also after its restart."""
        return hmac.new(session.csrf.encode(), self.key.encode(), hashlib.sha256).hexdigest()

    def _version(self, product: Product) -> int:
        """The number of what this application gets from settings()."""
        return self.state.store.settings_version(systems=product.connected_systems)

    async def session(self, request: Request, product: Product) -> Response:
        body = await _json(request)
        found = access.check(self.state, str(body.get("cookie") or ""), product, refresh=body.get("refresh") is not False,
                             roles=body.get("roles") is True)
        if isinstance(found, access.Refused):
            if found.text:
                menu = {"apps": access.menu(self.state, USER)} if found.not_yours else {}
                return JSONResponse({"text": found.text, **menu}, status_code=503)
            return JSONResponse({"login": found.login}, status_code=401)
        left = self.state.sessions.peek(found.id)
        idle, absolute = left if left is not None else (0.0, 0.0)
        return JSONResponse({
            "user": found.userid,
            "kind": found.kind,
            "name": found.display_name,
            "role": found.role,
            "csrf": self._csrf(found),
            "idle_left": max(0, int(idle)),
            "max_left": max(0, int(absolute)),
            "previous_login": found.previous_login,
            "timezone": self.state.cfg.web.timezone,
            "apps": access.menu(self.state, found.role),  # this person's Navigation menu
            "settings": self._version(product),
        })

    async def logout(self, request: Request, product: Product) -> Response:
        """It only takes rights away: it works while the administrators cannot be read. The token is the page's: an
        application that has just restarted does not know it."""
        body = await _json(request)
        cookie = str(body.get("cookie") or "")
        session = self.state.sessions.get(cookie, refresh=False)
        if session is not None:
            if not hmac.compare_digest(self._csrf(session).encode(), str(body.get("csrf") or "").encode()):
                return _no(403, "a page of an earlier session")
            self.state.sessions.end(cookie)
            log.info("logout %s (from %s)", session.userid, self.key)
        return JSONResponse({"login": access.login_path(self.key, "expired" if cookie and session is None else "")})

    async def settings(self, request: Request, product: Product) -> Response:
        state = self.state
        version = self._version(product)  # before the values: a change meanwhile is only asked for again
        c = state.cfg.cucm
        cucm = {"publisher": c.publisher, "axl_version": c.axl_version, "ca_pem": c.ca_pem, "renewed_pem": c.renewed_pem}
        if product.cucm_password and not state.setup_mode:
            cucm |= {"api_user": c.api_user, "password": state.password()}
        given = {"version": version, "cucm": cucm, "timezone": state.cfg.web.timezone}
        if product.connected_systems:
            given["systems"] = [asdict(system) for system in state.store.systems_given()]
        return JSONResponse(given)

    async def certificate(self, request: Request, product: Product) -> Response:
        """CUCM's new certificate, trusted from now on besides the ones before it. Only the first certificate given:
        CUCM's own, never an authority's."""
        state = self.state
        if not product.cucm_certificate:
            return _no(403, "this application may not give CUCM's certificate")
        try:
            given = certinfo.from_pem(str((await _json(request)).get("pem") or ""))
        except ValueError:
            given = []
        if not given or not given[0].readable:
            return _no(400, "no readable PEM certificate")
        info = given[0]
        pem = ssl.DER_cert_to_PEM_cert(info.der).strip()
        try:
            soap.tls_context("", pem)
        except soap.CucmError as exc:
            return _no(400, f"not a usable certificate: {exc}")
        if not _names_match(info.names, state.cfg.cucm.publisher):
            return _no(400, f"this certificate is not for {state.cfg.cucm.publisher or 'CUCM (not set up yet)'}")
        known = certinfo.from_pem(state.cfg.cucm.renewed_pem) if state.cfg.cucm.renewed_pem else []
        if info.der not in [c.der for c in known]:
            # The ones before it stay until they expire: CUCM presents the old one until its Tomcat restarts, and has two
            # in service (tomcat, tomcat-ECDSA), each renewed at its own pace.
            kept = [pem, *(ssl.DER_cert_to_PEM_cert(c.der).strip() for c in known if not c.expired)][:MAX_RENEWED]
            while len("\n".join(kept)) > MAX_PEM:
                kept.pop()
            await asyncio.to_thread(state.store.set_settings, {RENEWED: "\n".join(kept)}, self.key)
            await state.apply()
            log.warning("CUCM's new certificate, given by %s, is trusted (SHA-256 %s)", self.key, info.sha256)
        return JSONResponse({"version": self._version(product)})

    async def phones(self, request: Request, product: Product) -> Response:
        """CUCM's lists, read again first when they are older than the application wants."""
        if not product.cucm_phones:
            return _no(403, NO_PHONES)
        body = await _json(request)
        known = body.get("lists")
        if not isinstance(known, dict) or not known or not set(known) <= set(LISTS):
            return _no(400, f"lists must name some of {', '.join(LISTS)}")
        try:
            found = await self.state.readings.lists(known, _seconds(body, "max_age", MAX_AGE), _seconds(body, "wait", MAX_WAIT))
        except ValueError as exc:
            return _no(400, str(exc))
        answer = {}
        for name, (reading, problem) in found.items():
            answer[name] = {"version": reading.version if reading else "", "asked_at": reading.asked_at if reading else None,
                            "problem": problem}
            if reading is not None and reading.version != known[name]:
                answer[name]["value"] = reading.value
        return JSONResponse({"publisher": self.state.readings.publisher, "lists": answer})

    async def addresses(self, request: Request, product: Product) -> Response:
        """Where the phones are registered. Whether a phone is who it says is for the application to decide."""
        if not product.cucm_phones:
            return _no(403, NO_PHONES)
        body = await _json(request)
        names = body.get("names")
        if names is not None and not (isinstance(names, list) and all(isinstance(n, str) for n in names)):
            return _no(400, "names must be a list of names, or null")
        readings = self.state.readings
        try:
            found, problem = await readings.addresses(names, _seconds(body, "max_age", MAX_AGE),
                                                      _seconds(body, "wait", MAX_WAIT))
        except ValueError as exc:
            return _no(400, str(exc))
        answer: dict[str, Any] = {"publisher": readings.publisher, "version": readings.addresses_version, "problem": problem}
        if answer["version"] != body.get("version"):
            answer["addresses"] = {name: address.as_dict() for name, address in found.items()}
        return JSONResponse(answer)


class _Server(uvicorn.Server):
    """A server beside the main one: the main one handles the signals."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield

    def _log_started_message(self, listeners) -> None:
        """uvicorn would name a TCP port it does not listen on: Sockets logs the socket's path."""


def may_connect(sock: socket.socket, key: str) -> bool:
    """Is it the application's own system user, or root, at the other end of this connection? The kernel says who asked
    for it. The folder's mode is not enough: Apache's user is in every application's group (it opens the application's own
    socket), and an application with the right cucm_password is told CUCM's, one with connected_systems their tokens."""
    size = struct.calcsize("3i")
    _pid, uid, _gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, size))
    if uid == 0:
        return True
    try:
        return uid == pwd.getpwnam(key).pw_uid
    except KeyError:  # no such system user any more
        return False


def protocol_for(key: str) -> type[H11Protocol]:
    """uvicorn's HTTP, for this application only: the connection of anybody else is closed before it is read."""

    class Checked(H11Protocol):
        def connection_made(self, transport: asyncio.Transport) -> None:
            super().connection_made(transport)
            if not may_connect(transport.get_extra_info("socket"), key):
                log.warning("%s: refused a connection to its private socket: it is not its system user's", key)
                transport.abort()

    return Checked


def listen(path: Path) -> socket.socket:
    """A Unix socket at `path`, for whoever can enter its folder; may_connect then says who is answered."""
    with contextlib.suppress(FileNotFoundError):
        path.unlink()  # a previous run's
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.bind(str(path))
        os.chmod(path, 0o666)
    except OSError:
        sock.close()
        raise
    return sock


def server_config(app: Starlette, **more: Any) -> uvicorn.Config:
    return uvicorn.Config(
        app,
        proxy_headers=False,  # the client's address is taken from X-Forwarded-For by the pages themselves
        server_header=False,
        timeout_keep_alive=75,
        access_log=False,  # Apache logs the requests
        log_config=None,
        **more,
    )


class Sockets:
    """One private server per application that has a folder in /run/voice-apps.d: started when the folder appears (an
    application just installed), stopped when it goes."""

    def __init__(self, state: State, folder: Path = FOLDER, make: Callable[[State, str], Private] = Private) -> None:
        self.state, self.folder, self._make = state, folder, make
        self._running: dict[str, tuple[_Server, asyncio.Task]] = {}
        self._failed: dict[str, str] = {}  # why a socket cannot be opened: logged once

    def wanted(self) -> set[str]:
        """The installed applications whose folder is there."""
        return {p.key for p in self.state.installed.products() if p.key != OWN and (self.folder / p.key).is_dir()}

    async def run(self) -> None:
        try:
            while True:
                try:
                    await self.sync()
                except Exception:  # never the end of every application's login: said, then tried again
                    log.exception("the applications' private sockets could not be looked at")
                await asyncio.sleep(LOOK_SECONDS)
        finally:
            await self._stop(list(self._running))

    async def sync(self) -> None:
        wanted = self.wanted()
        # A folder made again (its socket gone with the old one) is served again.
        gone = [k for k, (_server, task) in self._running.items()
                if k not in wanted or task.done() or not (self.folder / k / SOCKET).exists()]
        await self._stop(gone)
        for key in sorted(wanted - set(self._running)):
            path = self.folder / key / SOCKET
            try:
                sock = listen(path)
            except OSError as exc:
                why = str(exc.strerror or exc)
                if self._failed.get(key) != why:
                    self._failed[key] = why
                    log.error("%s: cannot listen on %s: %s (trying again every %s s)", key, path, why, LOOK_SECONDS)
                continue
            self._failed.pop(key, None)
            server = _Server(server_config(self._make(self.state, key).app(), lifespan="off",
                                           http=protocol_for(key)))
            self._running[key] = server, asyncio.create_task(server.serve(sockets=[sock]))
            log.info("%s: its private socket is %s", key, path)

    async def _stop(self, keys: list[str]) -> None:
        tasks = []
        for key in keys:
            server, task = self._running.pop(key)
            server.should_exit = True
            tasks.append(task)
        await asyncio.gather(*tasks, return_exceptions=True)
