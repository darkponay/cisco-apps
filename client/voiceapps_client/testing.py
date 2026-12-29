"""For the applications' tests: voice-apps' answers, without voice-apps.

    fake = FakeVoiceApps("voice-pdm")
    views = Views(fake.client(), ...)
    browser.cookies.set(COOKIE, fake.log_in("bjones", "Bob Jones"))
    browser.cookies.set(COOKIE, fake.log_in("asmith", "Anne Smith", role=USER))   # with FakeVoiceApps(..., users=True)

voice-apps' own tests (tests/test_common_pages.py) ask it and the real service the same questions: they answer alike.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Any
from urllib.parse import urlencode

import httpx

from voiceapps_client import ADMINISTRATOR, USER, VoiceApps
from voiceapps_client.systems import HOME_ASSISTANT, System

PUBLISHER, HOST = "cucm-pub.example.test", "svc.example.test"
APPS = (
    {"key": "voice-pdm", "name": "Phone Directories Manager", "url": "/pdm/about"},
    {"key": "voice-umb", "name": "Unified Messaging Bridge", "url": "/umb/about"},
    {"key": "voice-prc", "name": "Phone Remote Control", "url": "/prc/about"},
    {"key": "voice-clm", "name": "Certificate Lifecycle Manager", "url": "/clm/about"},
    {"key": "voice-stm", "name": "SIP Trunk Manager", "url": "/stm/about"},
    {"key": "voice-apps", "name": "Voice Apps Administration", "url": "/voice-apps/about"},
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
    role: str = ADMINISTRATOR  # or USER; it may change while the session goes on


class FakeVoiceApps:
    def __init__(self, key: str, *, password: bool = False, phones: bool = False, systems: bool = False,
                 users: bool = False, timezone: str = "") -> None:
        """`password`, `phones`, `systems`: the application has the right cucm_password, cucm_phones, connected_systems.
        `users`: it has pages for users, and an administrator opened it to them (opened_to_users: they may close it)."""
        self.key = key
        self.opened_to_users = users
        self.logins: dict[str, FakeLogin] = {}
        self.down = False  # the service does not run
        self.rights_unknown = ""  # the text of its 503: who may log in cannot be read
        self.not_admin: set[str] = set()  # accounts that may no longer log in at all
        self.version = 1  # the settings'
        self.timezone = timezone
        self.cucm: dict[str, Any] = {"publisher": PUBLISHER, "axl_version": "15.0", "ca_pem": "", "renewed_pem": ""}
        if password:
            self.cucm |= {"api_user": "voice-apps-api", "password": "Axl-Pa55word!"}
        self.certificates: list[str] = []  # given by the application
        self.refuses_certificate = ""  # why, when it does
        self.gives_systems = systems
        self.systems: dict[str, System] = {}  # the connected systems, by id
        self.gives_phones = phones
        self.lists: dict[str, Any] = {"phones": [], "lines": [], "users": {}, "app_users": {}, "people": [],
                                      "locales": {"default": "en_US", "phones": {}}}
        self.addresses: dict[str, dict[str, Any]] = {}
        self.list_problems: dict[str, str] = {}  # list, or "addresses" -> why CUCM does not give it: the last ones stay
        self._about = ""  # the publisher that the next two are about
        self._given: dict[str, dict[str, Any]] = {}  # the addresses as last read
        self._read: dict[str, tuple[str, float, Any]] = {}  # list -> its version, when it was read, what it held
        self.questions: list[tuple[str, dict[str, Any]]] = []  # what was asked about CUCM's phones: (path, body)

    def client(self) -> VoiceApps:
        return VoiceApps(self.key, transport=httpx.MockTransport(self._answer))

    def log_in(self, userid: str = "bjones", name: str = "Bob Jones", kind: str = "end", **more: Any) -> str:
        """Somebody logs in on the common login page. Returns the cookie's value. `more`: role=USER for a user..."""
        cookie = secrets.token_urlsafe(16)
        self.logins[cookie] = FakeLogin(userid, name, kind, **more)
        return cookie

    def set_cucm(self, **values: Any) -> None:
        """Somebody saves CUCM's settings on Voice Apps Administration."""
        self.cucm |= values
        self.version += 1

    def add_system(self, name: str, address: str, kind: str = HOME_ASSISTANT, *, id: str = "", **more: Any) -> str:
        """Somebody adds a connected system, with the token "a-token" for Home Assistant. `more`: auth, user, secret,
        check_certificate. Returns its id."""
        given = {"auth": "token", "secret": "a-token"} if kind == HOME_ASSISTANT else {}
        system = System(id or str(uuid.uuid4()), name, kind, address, **{**given, **more})
        self.systems[system.id] = system
        self._systems_changed()
        return system.id

    def change_system(self, id: str, **values: Any) -> None:
        self.systems[id] = replace(self.systems[id], **values)
        self._systems_changed()

    def delete_system(self, id: str) -> None:
        del self.systems[id]
        self._systems_changed()

    def _systems_changed(self) -> None:
        if self.gives_systems:  # the others are not told
            self.version += 1

    def add_phone(self, name: str, ip: str = "", *, users: tuple[str, ...] = (), app_users: tuple[str, ...] = (),
                  lines: tuple[str, ...] = (), locale: str = "", **more: str) -> None:
        """A phone in CUCM, registered with this address ("": not registered). `users`: who controls it (add_person gives
        them a name). `app_users`: which application users do. `lines`: its numbers. `more`: description, model, protocol, pool, owner."""
        self.lists["phones"].append({"name": name, "description": "", "model": "Cisco 7975", "protocol": "SCCP",
                                     "pool": "Default", "owner": "", **more})
        for user in users:
            self.lists["users"].setdefault(user, []).append(name)
        for user in app_users:
            self.lists["app_users"].setdefault(user, []).append(name)
        self.lists["lines"] += [{"phone": name, "index": i, "number": number, "partition": "", "mask": "", "label": "",
                                 "display": ""} for i, number in enumerate(lines, start=1)]
        if locale:
            self.lists["locales"]["phones"][name] = locale
        self.register(name, ip)

    def add_person(self, userid: str, first_name: str = "", last_name: str = "") -> None:
        """An active end user in CUCM."""
        self.lists["people"].append({"userid": userid, "first_name": first_name, "last_name": last_name})

    def register(self, name: str, ip: str = "") -> None:
        """The phone registers with this address; "": it is no longer registered."""
        self.addresses[name] = {"status": "Registered" if ip else "UnRegistered", "ips": [ip] if ip else [],
                                "node": PUBLISHER if ip else "", "since": int(time.time())}

    def _phones(self, path: str, body: dict[str, Any]) -> httpx.Response:
        if not self.gives_phones:
            return httpx.Response(403, json={"error": "this application may not have CUCM's phones"})
        self.questions.append((path, body))
        publisher = self.cucm["publisher"].casefold()
        if publisher != self._about:
            self._about, self._given, self._read = publisher, {}, {}
        not_set = "" if publisher else "CUCM is not set up in Voice Apps yet"

        def version(value: Any) -> str:
            return hashlib.sha256(json.dumps(value).encode()).hexdigest()[:16]

        if path == "/addresses":
            # The service asks only about the phones of its own list.
            nobody = "" if "phones" in self._read else self.list_problems.get("phones", "")
            problem = not_set or self.list_problems.get("addresses", "") or nobody
            if not problem:
                now = time.monotonic()
                self._given = {n: {**a, "asked_at": now} for n, a in self.addresses.items()}
            answer: dict[str, Any] = {"publisher": publisher, "version": version([publisher, self._given]), "problem": problem}
            if answer["version"] != body["version"]:
                answer["addresses"] = self._given
            return httpx.Response(200, json=answer)
        lists = {}
        for name, known in body["lists"].items():
            problem = not_set or self.list_problems.get(name, "")
            if not problem:
                self._read[name] = version(self.lists[name]), time.monotonic(), json.loads(json.dumps(self.lists[name]))
            last, asked_at, value = self._read.get(name, ("", None, None))
            lists[name] = {"version": last, "asked_at": asked_at, "problem": problem}
            if last and last != known:
                lists[name]["value"] = value
        return httpx.Response(200, json={"publisher": publisher, "lists": lists})

    def _login(self, why: str = "") -> str:
        return "/?" + urlencode({"app": self.key, **({why: "1"} if why else {})})

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("no such file or directory", request=request)
        body = json.loads(request.content) if request.content else {}
        path = request.url.path
        if (request.method, path) == ("POST", "/session"):
            return self._session(str(body.get("cookie") or ""), body.get("refresh") is not False, body.get("roles") is True)
        if (request.method, path) == ("POST", "/logout"):
            return self._logout(str(body.get("cookie") or ""), str(body.get("csrf") or ""))
        if (request.method, path) == ("GET", "/settings"):
            given = {"version": self.version, "cucm": self.cucm, "timezone": self.timezone}
            if self.gives_systems:
                given["systems"] = [asdict(s) for s in sorted(self.systems.values(), key=lambda s: s.name.casefold())]
            return httpx.Response(200, json=given)
        if (request.method, path) == ("POST", "/cucm-certificate"):
            if self.refuses_certificate:
                return httpx.Response(400, json={"error": self.refuses_certificate})
            self.certificates.append(body["pem"])
            return httpx.Response(200, json={"version": self.version})
        if (request.method, path) in (("POST", "/phones"), ("POST", "/addresses")):
            return self._phones(path, body)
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

    def _session(self, cookie: str, refresh: bool, roles: bool) -> httpx.Response:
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
        menu = list(APPS)
        if login.role == USER:
            own = next((app for app in APPS if app["key"] == self.key), {"key": self.key, "name": self.key, "url": "/"})
            if not (self.opened_to_users and roles):
                return httpx.Response(503, json={"text": f"Your account may not use {own['name']}. Your applications are at "
                                                         f"https://{HOST}/.", "apps": []})
            menu = [own]
        return httpx.Response(200, json={
            "user": login.userid, "kind": login.kind, "name": login.name, "role": login.role,
            "csrf": self._csrf(login),
            "idle_left": login.idle_left, "max_left": login.max_left, "previous_login": login.previous_login,
            "timezone": self.timezone, "apps": menu, "settings": self.version,
        })
