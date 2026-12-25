"""A fake CUCM (AXL and UDS) behind the real clients, and the service on it."""

from __future__ import annotations

import base64
import html
import re
from pathlib import Path
from urllib.parse import unquote
from xml.sax.saxutils import escape

import httpx
from defusedxml import ElementTree as ET
from starlette.testclient import TestClient

from ciscoapps.cucm.axl import AxlClient
from ciscoapps.cucm.logins import AxlLogin
from ciscoapps.cucm.uds import UdsClient
from ciscoapps.installed import Installed
from ciscoapps.server import CUCM_PASSWORD, Clients, State, create_app
from ciscoapps.store import Store
from ciscoapps.web.views import COOKIE, AdminViews

SITE = "https://svc.example.test"
BASE = SITE + "/cisco-apps"
ORIGIN = {"Origin": SITE}
HTTPS = {"X-Cisco-Apps-Https": "1", "X-Forwarded-For": "192.0.2.10"}
PUBLISHER = "cucm-pub.example.test"
API_USER, API_PASSWORD = "cisco-apps-api", "Axl-Pa55word!"
APP_USER, APP_PASSWORD = "axluser", "App-Pa55word!"
END_USER, END_PASSWORD = "bjones", "End-Pa55word!"
SUPER = "Standard CCM Super Users"
OTHER_GROUP = "Voice Team"
SECRETS = (API_PASSWORD, APP_PASSWORD, END_PASSWORD)

PRODUCTS = {
    "cisco-pdm": 'name = "Cisco PDM Administration"\nurl = "/pdm/about"\norder = 10\nshared_login = true\n'
                 'cucm_password = true\nnotice = "Phone directories."\n',
    "cisco-clm": 'name = "Cisco CLM Administration"\nurl = "/clm/ui/about"\norder = 20\nshared_login = true\n'
                 "cucm_certificate = true\n",
    "cisco-old": 'name = "Cisco Old Administration"\nurl = "/old/"\norder = 30\n',
}


def envelope(body: str) -> str:
    return ('<?xml version="1.0"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
            f'xmlns:ns="http://www.cisco.com/AXL/API/15.0"><soapenv:Body>{body}</soapenv:Body></soapenv:Envelope>')


FAULT = envelope("<soapenv:Fault><faultcode>soapenv:Client</faultcode><faultstring>Refused by the fake CUCM</faultstring>"
                 "</soapenv:Fault>")


class FakeCucm:
    """CUCM as an httpx transport: AXL (getCCMVersion, the administrators' queries) and UDS. Every request is recorded:
    (service, operation, user, host). `fail`: {"axl" | "sql" | "uds": an HTTP status, "fault" or an exception}."""

    def __init__(self) -> None:
        self.apps = {API_USER: API_PASSWORD, APP_USER: APP_PASSWORD}
        self.ends = {END_USER: END_PASSWORD}
        self.names = {END_USER: "Bob Jones"}
        self.members = {SUPER: [APP_USER, END_USER], OTHER_GROUP: [END_USER]}
        self.version = "15.0.1.12900(234)"
        self.fail: dict = {}
        self.requests: list[tuple] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def connect(self, cfg, password) -> Clients:
        c, transport = cfg.cucm, self.transport()
        return Clients(
            AxlClient(c.publisher, c.api_user, password, version=c.axl_version, transport=transport, retry_delay=0),
            UdsClient(c.publisher, transport=transport),
            AxlLogin(c.publisher, version=c.axl_version, transport=transport),
        )

    def sent(self, service: str | None = None, user: str | None = None) -> list[tuple]:
        return [r for r in self.requests if service in (None, r[0]) and user in (None, r[2])]

    def rows(self, query: str) -> list[dict]:
        named = {v.lower() for v in re.findall(r"'([^']*)'", query)}

        def members(accounts):
            return [(u, g) for g, users in self.members.items() if g.lower() in named for u in users if u in accounts]

        if "FROM applicationuserdirgroupmap" in query:
            return [{"mapid": f"a{i}", "userid": u, "groupname": g} for i, (u, g) in enumerate(members(self.apps))]
        if "FROM enduserdirgroupmap" in query:
            return [{"mapid": f"e{i}", "userid": u, "displayname": self.names.get(u), "groupname": g}
                    for i, (u, g) in enumerate(members(self.ends))]
        if "FROM dirgroup" in query:
            return [{"pk": str(i), "groupname": g} for i, g in enumerate(self.members) if g.lower() in named]
        if "FROM applicationuser" in query:
            return [{"pk": u, "userid": u} for u in self.apps if u.lower() in named]
        if "FROM enduser" in query:
            return [{"pk": u, "userid": u, "displayname": self.names.get(u)} for u in self.ends if u.lower() in named]
        raise AssertionError(query)

    def _failure(self, what: str) -> httpx.Response | None:
        failure = self.fail.get(what)
        if isinstance(failure, Exception):
            raise failure
        if failure == "fault":
            return httpx.Response(500, text=FAULT)
        return httpx.Response(failure, text="refused") if failure else None

    def handler(self, request: httpx.Request) -> httpx.Response:
        user, _, password = base64.b64decode(request.headers.get("authorization", "")[6:]).decode("latin-1").partition(":")
        host, path = request.url.host, request.url.path
        if path == "/axl/":
            content = request.content.decode()
            operation = re.search(r"<ns:(\w+)>", content).group(1)
            self.requests.append(("axl", operation, user, host))
            failure = self._failure("axl")
            if failure is not None:
                return failure
            if self.apps.get(user) != password:
                return httpx.Response(401, text="Unauthorized")
            if operation == "getCCMVersion":
                return httpx.Response(200, text=envelope(
                    "<ns:getCCMVersionResponse><return><componentVersion><version>"
                    f"{self.version}</version></componentVersion></return></ns:getCCMVersionResponse>"))
            failure = self._failure("sql")
            if failure is not None:
                return failure
            rows = "".join("<row>" + "".join(f"<{k}>{escape(v)}</{k}>" for k, v in row.items() if v is not None) + "</row>"
                           for row in self.rows(ET.fromstring(content).find(".//sql").text))
            return httpx.Response(200, text=envelope(
                f"<ns:executeSQLQueryResponse><return>{rows}</return></ns:executeSQLQueryResponse>"))
        if path.startswith("/cucm-uds/user/"):
            self.requests.append(("uds", "user", user, host))
            failure = self._failure("uds")
            if failure is not None:
                return failure
            asked = unquote(path.rsplit("/", 1)[1])
            if user != asked or self.ends.get(user) != password:
                return httpx.Response(401)
            return httpx.Response(200, text=f"<user><userName>{user}</userName><displayName>{self.names[user]}"
                                            "</displayName></user>")
        if path == "/cucm-uds/version":
            return httpx.Response(200, text="<versionInformation><version>15.0.1</version></versionInformation>")
        raise AssertionError(request.url)


def write_products(folder: Path, products: dict[str, str] = PRODUCTS) -> Path:
    folder.mkdir(exist_ok=True)
    for key, text in products.items():
        (folder / f"{key}.toml").write_text(text, encoding="utf-8")
    return folder


class Service:
    """The service on a fake CUCM, and a browser on it."""

    def __init__(self, tmp_path: Path, *, setup_mode: bool = False, settings: dict | None = None) -> None:
        self.cucm = FakeCucm()
        self.store = Store(tmp_path / "cisco-apps.db")
        if not setup_mode:
            self.store.set_settings({"cucm.publisher": PUBLISHER, "cucm.api_user": API_USER, **(settings or {})},
                                    by="installer", secrets={CUCM_PASSWORD: API_PASSWORD})
        self.clock = [1000.0]
        self.installed = Installed(write_products(tmp_path / "apps"), tmp_path / "no-presets", tmp_path / "opt",
                                   clock=lambda: self.clock[0])
        self.state = State(self.store, SITE, publisher="proposed.example.test", installed=self.installed,
                           connect=self.cucm.connect)
        self.slept: list[float] = []

        async def no_wait(seconds: float) -> None:
            self.slept.append(seconds)

        self.views = AdminViews(self.state, sleep=no_wait)
        self.app = create_app(self.state, self.views, background=False)
        self.browser = self.new_browser()

    def new_browser(self, address: str = "192.0.2.10") -> TestClient:
        return TestClient(self.app, base_url=SITE, headers={**HTTPS, "X-Forwarded-For": address}, follow_redirects=False)

    async def read_admins(self) -> None:
        async with self.state._admins_lock:
            await self.state._read_admins()

    def login(self, user: str = END_USER, password: str = END_PASSWORD, app: str = "cisco-apps", browser=None, **more):
        return (browser or self.browser).post("/", data={"username": user, "password": password, "app": app, **more},
                                              headers=ORIGIN)

    @property
    def session(self):
        """The only session there is."""
        (session,) = self.state.sessions._sessions.values()
        return session

    @property
    def cookie(self) -> str:
        return self.browser.cookies.get(COOKIE)

    def post(self, path: str, browser=None, **data):
        data = {"csrf": self.session.csrf, "form": self.session.new_form(), **data}
        return (browser or self.browser).post(path, data=data, headers=ORIGIN)

    def close(self) -> None:
        self.store.close()


def text_of(response) -> str:
    """A page's text as it reads: no tags, white space as one space."""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", response.text))).strip()


def hidden(response, name: str) -> str:
    """A hidden field's value in the page's main form."""
    return re.search(rf'<input type="hidden" name="{name}" value="([^"]*)">', response.text).group(1)
