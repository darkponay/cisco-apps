"""For the applications' tests: cisco-apps' answers, without cisco-apps.

    fake = FakeCiscoApps("cisco-pdm")
    views = Views(fake.client(), ...)
    browser.cookies.set(COOKIE, fake.log_in("bjones", "Bob Jones"))

cisco-apps' own tests (tests/test_common_pages.py) ask it and the real service the same questions: they answer alike.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import httpx

from ciscoapps_client import CiscoApps

PUBLISHER = "cucm-pub.example.test"
APPS = (
    {"key": "cisco-pdm", "name": "Cisco Phone Directories Manager", "url": "/pdm/about"},
    {"key": "cisco-umb", "name": "Cisco Unified Messaging Bridge", "url": "/umb/about"},
    {"key": "cisco-prc", "name": "Cisco Phone Remote Control", "url": "/prc/about"},
    {"key": "cisco-clm", "name": "Cisco Certificate Lifecycle Manager", "url": "/clm/about"},
    {"key": "cisco-stm", "name": "Cisco SIP Trunk Manager", "url": "/stm/about"},
    {"key": "cisco-apps", "name": "Cisco Apps Administration", "url": "/cisco-apps/about"},
    {"key": "ccmadmin", "name": "Cisco Unified CM Administration", "url": f"https://{PUBLISHER}:8443/ccmadmin/"},
)
IDLE_SECONDS, MAX_SECONDS = 1800, 8 * 3600


@dataclass
class FakeLogin:
    userid: str
    name: str
    kind: str
    csrf: str = field(default_factory=lambda: secrets.token_urlsafe(16))
    idle_left: int = IDLE_SECONDS
    max_left: int = MAX_SECONDS
    previous_login: tuple[str, str] | None = None
    uses: int = 0  # requests that counted as a use of the session


class FakeCiscoApps:
    def __init__(self, key: str, *, password: bool = False, timezone: str = "") -> None:
        """`password`: the application has the right cucm_password."""
        self.key = key
        self.logins: dict[str, FakeLogin] = {}
        self.down = False  # the service does not run
        self.rights_unknown = ""  # the text of its 503: the administrators cannot be read
        self.not_admin: set[str] = set()  # accounts no longer administrators
        self.version = 1  # the settings'
        self.timezone = timezone
        self.cucm: dict[str, Any] = {"publisher": PUBLISHER, "axl_version": "15.0", "ca_pem": "", "renewed_pem": ""}
        if password:
            self.cucm |= {"api_user": "cisco-apps-api", "password": "Axl-Pa55word!"}
        self.certificates: list[str] = []  # given by the application
        self.refuses_certificate = ""  # why, when it does

    def client(self) -> CiscoApps:
        return CiscoApps(self.key, transport=httpx.MockTransport(self._answer))

    def log_in(self, userid: str = "bjones", name: str = "Bob Jones", kind: str = "end", **more: Any) -> str:
        """Somebody logs in on the common login page. Returns the cookie's value."""
        cookie = secrets.token_urlsafe(16)
        self.logins[cookie] = FakeLogin(userid, name, kind, **more)
        return cookie

    def set_cucm(self, **values: Any) -> None:
        """Somebody saves CUCM's settings on Cisco Apps Administration."""
        self.cucm |= values
        self.version += 1

    def _login(self, why: str = "") -> str:
        return "/?" + urlencode({"app": self.key, **({why: "1"} if why else {})})

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("no such file or directory", request=request)
        body = json.loads(request.content) if request.content else {}
        path = request.url.path
        if (request.method, path) == ("POST", "/session"):
            return self._session(str(body.get("cookie") or ""), body.get("refresh") is not False)
        if (request.method, path) == ("POST", "/logout"):
            return self._logout(str(body.get("cookie") or ""), str(body.get("csrf") or ""))
        if (request.method, path) == ("GET", "/settings"):
            return httpx.Response(200, json={"version": self.version, "cucm": self.cucm, "timezone": self.timezone})
        if (request.method, path) == ("POST", "/cucm-certificate"):
            if self.refuses_certificate:
                return httpx.Response(400, json={"error": self.refuses_certificate})
            self.certificates.append(body["pem"])
            return httpx.Response(200, json={"version": self.version})
        return httpx.Response(404, json={"error": "not found"})

    def _csrf(self, login: FakeLogin) -> str:
        return hmac.new(login.csrf.encode(), self.key.encode(), hashlib.sha256).hexdigest()

    def _logout(self, cookie: str, csrf: str) -> httpx.Response:
        login = self.logins.get(cookie)
        if login is None:
            return httpx.Response(200, json={"login": self._login("expired" if cookie else "")})
        if csrf != self._csrf(login):
            return httpx.Response(403, json={"error": "a page of an earlier session"})
        del self.logins[cookie]
        return httpx.Response(200, json={"login": self._login()})

    def _session(self, cookie: str, refresh: bool) -> httpx.Response:
        login = self.logins.get(cookie)
        if login is not None and (login.idle_left <= 0 or login.max_left <= 0):
            del self.logins[cookie]
            login = None
        if login is None:
            return httpx.Response(401, json={"login": self._login("expired" if cookie else "")})
        if refresh:
            login.uses += 1
            login.idle_left = IDLE_SECONDS
        if self.rights_unknown:
            return httpx.Response(503, json={"text": self.rights_unknown})
        if login.userid in self.not_admin:
            del self.logins[cookie]
            return httpx.Response(401, json={"login": self._login("ended")})
        return httpx.Response(200, json={
            "user": login.userid, "kind": login.kind, "name": login.name,
            "csrf": self._csrf(login),
            "idle_left": login.idle_left, "max_left": login.max_left, "previous_login": login.previous_login,
            "timezone": self.timezone, "apps": list(APPS), "settings": self.version,
        })
