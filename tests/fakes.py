"""A fake CUCM (AXL, UDS and RisPort70) behind the real clients, and the service on it."""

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

from voiceapps.cucm.axl import AxlClient
from voiceapps.cucm.logins import AxlLogin
from voiceapps.cucm.risport import RisClient
from voiceapps.cucm.uds import UdsClient
from voiceapps.installed import Installed
from voiceapps.server import CUCM_PASSWORD, Clients, State, create_app
from voiceapps.store import Store
from voiceapps.web.views import COOKIE, AdminViews

SITE = "https://svc.example.test"
BASE = SITE + "/voice-apps"
ORIGIN = {"Origin": SITE}
HTTPS = {"X-Voice-Apps-Https": "1", "X-Forwarded-For": "192.0.2.10"}
PUBLISHER = "cucm-pub.example.test"
API_USER, API_PASSWORD = "voice-apps-api", "Axl-Pa55word!"
APP_USER, APP_PASSWORD = "axluser", "App-Pa55word!"
END_USER, END_PASSWORD = "bjones", "End-Pa55word!"
SUPER = "Standard CCM Super Users"
OTHER_GROUP = "Voice Team"
SECRETS = (API_PASSWORD, APP_PASSWORD, END_PASSWORD)

PRODUCTS = {
    "voice-pdm": 'name = "PDM Administration"\nurl = "/pdm/about"\norder = 10\nshared_login = true\n'
                 'cucm_password = true\ncucm_phones = true\nnotice = "Phone directories."\n',
    "voice-clm": 'name = "CLM Administration"\nurl = "/clm/ui/about"\norder = 20\nshared_login = true\n'
                 "cucm_certificate = true\n",
    "voice-old": 'name = "Old Administration"\nurl = "/old/"\norder = 30\n',
}


def envelope(body: str) -> str:
    return ('<?xml version="1.0"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:ns="http://www.cisco.com/AXL/API/15.0">'
            f"<soapenv:Body>{body}</soapenv:Body></soapenv:Envelope>")


FAULT = envelope("<soapenv:Fault><faultcode>soapenv:Client</faultcode><faultstring>Refused by the fake CUCM</faultstring>"
                 "</soapenv:Fault>")


def ris_answer(servers: list[tuple[str, str, list[tuple]]], total: int | None = None) -> str:
    """A selectCmDeviceExt answer: (server, its ReturnCode, [(phone, status, address, since)]). As CUCM 15 makes it, there
    is no server in it when none has a phone to give."""
    def device(name, status, ip, since):
        address = f"<item><IP>{ip}</IP><IPAddrType>ipv4</IPAddrType></item>" if ip else ""
        return (f"<item><Name>{name}</Name><Status>{status}</Status><IPAddress>{address}</IPAddress>"
                f"<TimeStamp>{since}</TimeStamp></item>")

    def listed(devices):
        return f"<CmDevices>{''.join(device(*d) for d in devices)}</CmDevices>" if devices else '<CmDevices xsi:nil="true"/>'

    nodes = "".join(f"<item><ReturnCode>{code}</ReturnCode><Name>{server}</Name>{listed(devices)}</item>"
                    for server, code, devices in servers)
    if not any(devices for _, _, devices in servers):
        nodes = ""
    count = sum(len(devices) for _, _, devices in servers) if total is None else total
    return envelope("<selectCmDeviceResponse><selectCmDeviceReturn><SelectCmDeviceResult>"
                    f"<TotalDevicesFound>{count}</TotalDevicesFound><CmNodes>{nodes}</CmNodes></SelectCmDeviceResult>"
                    "</selectCmDeviceReturn></selectCmDeviceResponse>")


PHONE, OTHER_PHONE = "SEP001122334455", "SEP00AABBCCDDEE"


class FakeCucm:
    """CUCM as an httpx transport: AXL (getCCMVersion, the administrators' queries, the phones' lists), UDS and RisPort70.
    Every request is recorded: (service, operation, user, host). `fail`: {"axl" | "sql" | "uds" | "ris", or the name of a
    list: an HTTP status, "fault" or an exception}."""

    def __init__(self) -> None:
        self.apps = {API_USER: API_PASSWORD, APP_USER: APP_PASSWORD}
        self.ends = {END_USER: END_PASSWORD}
        self.names = {END_USER: "Bob Jones"}
        self.members = {SUPER: [APP_USER, END_USER], OTHER_GROUP: [END_USER]}
        self.version = "15.0.1.12900(234)"
        self.fail: dict = {}
        self.requests: list[tuple] = []
        self.phones = {PHONE: {"devdesc": "Bob's desk", "modelname": "Cisco 7975", "protoname": "SCCP", "poolname": "Default",
                               "ownerid": END_USER},
                       OTHER_PHONE: {"modelname": "Cisco 8845", "protoname": "SIP"}}
        self.controlled = [(END_USER, PHONE), (END_USER, OTHER_PHONE), ("asmith", OTHER_PHONE)]
        self.app_controlled = [("remote-control", PHONE), (END_USER, OTHER_PHONE)]  # an application user of the same ID
        self.people = {END_USER: ("Bob", "Jones"), "asmith": ("Anne", "Smith"), "zoe": ("Zoé", "")}  # who are active
        self.locales = {PHONE: {"phonelocale": "2"}}
        self.registered = {PHONE: ("Registered", "192.0.2.51", 100)}
        self.silent_servers: list[str] = []  # CUCM gives them as "Ok", without a phone
        self.nodes: dict[str, str] = {}  # phone -> the server it is registered with, when it is not the publisher
        self.remembered: dict[str, tuple] = {}  # what the publisher still says of a phone while its server is silent
        self.asked: list[list[str]] = []  # the phones named in each RisPort70 question

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def connect(self, cfg, password) -> Clients:
        c, transport = cfg.cucm, self.transport()
        return Clients(
            AxlClient(c.publisher, c.api_user, password, version=c.axl_version, transport=transport, retry_delay=0),
            UdsClient(c.publisher, transport=transport),
            AxlLogin(c.publisher, version=c.axl_version, transport=transport),
            RisClient(c.publisher, c.api_user, password, transport=transport),
        )

    def sent(self, service: str | None = None, user: str | None = None) -> list[tuple]:
        return [r for r in self.requests if service in (None, r[0]) and user in (None, r[2])]

    def rows(self, query: str) -> list[dict]:
        lists = self._list_rows(query)
        if lists is not None:
            return lists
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

    LISTS = {"FROM device d\nLEFT OUTER JOIN typemodel": "phones", "FROM devicenumplanmap m": "lines",
             "FROM enduserdevicemap m": "users", "FROM applicationuserdevicemap m": "app_users",
             "FROM enduser eu\nWHERE eu.status = 1\nORDER": "people",
             "FROM typeuserlocale": "locales", "FROM processconfig": "locales",
             "FROM device d\nLEFT OUTER JOIN commondeviceconfig": "locales"}

    def _list_rows(self, query: str) -> list[dict] | None:
        """The rows of a query of cucm/phones.py, None for another one."""
        text = next((k for k in self.LISTS if k in query), None)
        if text is None:
            return None
        self.requests.append(("list", self.LISTS[text], None, None))
        names = sorted(self.phones)
        if "typemodel" in text:
            rows = [{"devicename": n, **self.phones[n]} for n in names]
        elif "numplanmap" in text:
            rows = [{"mapid": f"m{i}", "devicename": n, "lineindex": "1", "dnpattern": str(1001 + i), "partname": "PT-INT",
                     "e164mask": "+3319900XXXX", "linelabel": f"Line {i}"} for i, n in enumerate(names)]
        elif "enduserdevicemap" in text:
            rows = [{"mapid": f"c{i}", "userid": u, "devicename": n} for i, (u, n) in enumerate(self.controlled)]
        elif "applicationuserdevicemap" in text:
            rows = [{"mapid": f"a{i}", "userid": u, "devicename": n} for i, (u, n) in enumerate(self.app_controlled)]
        elif "status" in text:
            rows = [{"userid": u, "firstname": f, "lastname": l or None} for u, (f, l) in sorted(self.people.items())]
        elif "typeuserlocale" in text:
            rows = [{"enum": "1", "languagecode": "en_US"}, {"enum": "2", "languagecode": "fr_FR"}]
        elif "processconfig" in text:
            rows = [{"paramvalue": "1"}]
        else:
            rows = [{"devicename": n, **self.locales.get(n, {})} for n in names]
        skip, first = map(int, re.search(r"SKIP (\d+) FIRST (\d+)", query).groups())
        return rows[skip : skip + first]

    def _ris(self, content: str) -> httpx.Response:
        self.asked.append(names := re.findall(r"<soap:Item>([^<]*)</soap:Item>", content))
        found: dict[str, list[tuple]] = {PUBLISHER: [], **{node: [] for node in self.nodes.values()}}
        for name in names:
            node = self.nodes.get(name, PUBLISHER)
            if name in self.registered and node not in self.silent_servers:
                found[node].append((name, *self.registered[name]))
            elif name in self.remembered:
                found[PUBLISHER].append((name, *self.remembered[name]))
        return httpx.Response(200, text=ris_answer([
            (node, "Ok" if devices or node in self.silent_servers else "NotFound", devices)
            for node, devices in found.items()]))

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
            query = ET.fromstring(content).find(".//sql").text
            failure = self._failure(next((name for text, name in self.LISTS.items() if text in query), "another query"))
            if failure is not None:
                return failure
            rows = "".join("<row>" + "".join(f"<{k}>{escape(v)}</{k}>" for k, v in row.items() if v is not None) + "</row>"
                           for row in self.rows(query))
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
        if path == "/realtimeservice2/services/RISService70":
            self.requests.append(("ris", "selectCmDeviceExt", user, host))
            failure = self._failure("ris")
            if failure is not None:
                return failure
            return self._ris(request.content.decode()) if self.apps.get(user) == password else httpx.Response(401)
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
        self.store = Store(tmp_path / "voice-apps.db")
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

    def login(self, user: str = END_USER, password: str = END_PASSWORD, app: str = "voice-apps", browser=None, **more):
        return (browser or self.browser).post("/", data={"username": user, "password": password, "app": app, **more},
                                              headers=ORIGIN)

    @property
    def session(self):
        """The only session there is."""
        (session,) = self.state.sessions._sessions.values()
        return session

    def session_of(self, user: str):
        """This account's session, among several."""
        (session,) = (s for s in self.state.sessions._sessions.values() if s.userid == user)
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
