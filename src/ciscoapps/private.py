"""The applications' side door: what cisco-apps answers to the applications of this host, each on its own Unix socket.

/run/cisco-apps.d/<application>/apps.sock is in a folder that only this application's system user can enter
(cisco-apps-update makes it): the socket says who asks, so no password is needed between them. JSON over HTTP; the
applications use it through the library kept in client/ (README.md, "For applications").

    POST /session          {"cookie", "refresh"}: whose session is this cookie?
                           200 {"user", "kind", "name", "csrf", "idle_left", "max_left", "previous_login", "timezone",
                                "apps", "settings"}
                           401 {"login"}: none any more; "login" is the page to send the browser to
                           503 {"text"}: the administrators cannot be read from CUCM; "text" is what the page says
    POST /logout           {"cookie"}: end the session, in every application
    GET  /settings         {"version", "cucm": {"publisher", "axl_version", "ca_pem", "renewed_pem"}, "timezone"}, and
                           for an application with the right cucm_password: "api_user" and "password" in "cucm"
    POST /cucm-certificate {"pem"}: CUCM's new certificate, from the application that renewed it (right cucm_certificate)

The session's cookie is the same for every application: any of them could use the others with it. This is what one login
means; what each application gets beyond it (CUCM's password) is limited by its product file.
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
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from ciscoapps import certinfo
from ciscoapps.config import RENEWED
from ciscoapps.cucm import soap
from ciscoapps.products import OWN, Product
from ciscoapps.web import access

if TYPE_CHECKING:
    from ciscoapps.server import State

log = logging.getLogger(__name__)

FOLDER = Path("/run/cisco-apps.d")  # one folder in it per application: cisco-apps-update makes them
SOCKET = "apps.sock"
LOOK_SECONDS = 3  # a new application's folder is noticed after this long
SMALL_BODY = 16 * 1024
PEM_BODY = 256 * 1024


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _no(status: int, why: str) -> Response:
    return JSONResponse({"error": why}, status_code=status)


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
            Route("/session", self.session, methods=["POST"], max_body_size=SMALL_BODY),
            Route("/logout", self.logout, methods=["POST"], max_body_size=SMALL_BODY),
            Route("/settings", self.settings),
            Route("/cucm-certificate", self.certificate, methods=["POST"], max_body_size=PEM_BODY),
        ])

    def _product(self) -> Product | None:
        """The application as installed now: its rights are read again at every request."""
        return self.state.installed.get(self.key)

    async def session(self, request: Request) -> Response:
        body = await _json(request)
        found = access.check(self.state, str(body.get("cookie") or ""), self.key, refresh=body.get("refresh") is not False)
        if isinstance(found, access.Refused):
            if found.text:
                return JSONResponse({"text": found.text}, status_code=503)
            return JSONResponse({"login": found.login}, status_code=401)
        left = self.state.sessions.peek(found.id)
        idle, absolute = left if left is not None else (0.0, 0.0)
        return JSONResponse({
            "user": found.userid,
            "kind": found.kind,
            "name": found.display_name,
            # This application's own form token: the same for the whole session, also after its restart.
            "csrf": hmac.new(found.csrf.encode(), self.key.encode(), hashlib.sha256).hexdigest(),
            "idle_left": max(0, int(idle)),
            "max_left": max(0, int(absolute)),
            "previous_login": found.previous_login,
            "timezone": self.state.cfg.web.timezone,
            # The Navigation menu, cisco-apps' own pages last.
            "apps": [{"key": p.key, "name": p.name, "url": p.url} for p in access.navigation(self.state)],
            "settings": self.state.store.settings_version(),
        })

    async def logout(self, request: Request) -> Response:
        body = await _json(request)
        cookie = str(body.get("cookie") or "")
        session = self.state.sessions.get(cookie, refresh=False)
        if session is not None:
            self.state.sessions.end(cookie)
            log.info("logout %s (from %s)", session.userid, self.key)
        return JSONResponse({"login": access.login_path(self.key)})

    async def settings(self, request: Request) -> Response:
        state, product = self.state, self._product()
        version = state.store.settings_version()  # before the values: a change meanwhile is only asked for again
        c = state.cfg.cucm
        cucm = {"publisher": c.publisher, "axl_version": c.axl_version, "ca_pem": c.ca_pem, "renewed_pem": c.renewed_pem}
        if product is not None and product.cucm_password and not state.setup_mode:
            cucm |= {"api_user": c.api_user, "password": state.password()}
        return JSONResponse({"version": version, "cucm": cucm, "timezone": state.cfg.web.timezone})

    async def certificate(self, request: Request) -> Response:
        """CUCM's new certificate, trusted from now on besides the one in service (CUCM may present either while it
        restarts). Only the first certificate given: CUCM's own, never an authority's."""
        product, state = self._product(), self.state
        if product is None or not product.cucm_certificate:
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
            # The one before it stays: CUCM presents it until its Tomcat restarts.
            kept = "\n".join([pem, *(ssl.DER_cert_to_PEM_cert(c.der).strip() for c in known[:1])])
            await asyncio.to_thread(state.store.set_settings, {RENEWED: kept}, self.key)
            await state.apply()
            log.warning("CUCM's new certificate, given by %s, is trusted (SHA-256 %s)", self.key, info.sha256)
        return JSONResponse({"version": state.store.settings_version()})


class _Server(uvicorn.Server):
    """A server beside the main one: the main one handles the signals."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield

    def _log_started_message(self, listeners) -> None:
        """uvicorn would name a TCP port it does not listen on: Sockets logs the socket's path."""


def listen(path: Path) -> socket.socket:
    """A Unix socket at `path`, for whoever can enter its folder (the folder's mode decides)."""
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
    """One private server per application that has a folder in /run/cisco-apps.d: started when the folder appears (an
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
                await self.sync()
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
            server = _Server(server_config(self._make(self.state, key).app(), lifespan="off"))
            self._running[key] = server, asyncio.create_task(server.serve(sockets=[sock]))
            log.info("%s: its private socket is %s", key, path)

    async def _stop(self, keys: list[str]) -> None:
        tasks = []
        for key in keys:
            server, task = self._running.pop(key)
            server.should_exit = True
            tasks.append(task)
        await asyncio.gather(*tasks, return_exceptions=True)
