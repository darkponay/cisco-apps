"""RisPort70 client: where each phone is registered, and with which IP address.

CUCM limits these questions for the whole cluster (Enterprise Parameter "Allowed Device Queries Per Minute", 15 by
default, for every program that asks): one question names up to 1000 phones, and readings.py counts them.

A question can succeed only in part (a CUCM server that does not answer): the answer says so, so that what was known of
the missing phones is kept. CUCM 15 hardly tells it. A server that did not answer the others in time is given as "Ok", without
a device: Answer.quiet. When no server has anything to say, or when the question fails inside CUCM, there is no server in
the answer at all.
"""

from __future__ import annotations

import ssl
from collections.abc import Iterable
from dataclasses import dataclass, field
from xml.etree.ElementTree import Element
from xml.sax.saxutils import escape

import httpx

from voiceapps.cucm import soap

RIS_NS = "http://schemas.cisco.com/ast/soap"
# In one question. CUCM 15 gives 1000 phones per server at most, whatever is asked, and does not say that it left some out.
MAX_NAMES = 1000

# A PartiallyRegistered phone (some lines failed, e.g. more numbers than buttons) still works.
RANK = {"Registered": 2, "PartiallyRegistered": 1}
# Per-server answers that do not mean "this server failed".
_SERVER_OK = ("Ok", "NotFound")


@dataclass(frozen=True)
class Registration:
    name: str  # as CUCM spells it
    status: str  # Registered, PartiallyRegistered, UnRegistered, Rejected, Unknown
    ips: tuple[str, ...]
    node: str  # the CUCM server that says so
    since: int  # when this status began (Unix time, CUCM's clock)


@dataclass
class Answer:
    phones: dict[str, Registration] = field(default_factory=dict)  # by name in upper case; CUCM leaves out the unknown ones
    problems: list[str] = field(default_factory=list)
    # The servers that CUCM gives as "Ok" without any phone: silent, or left out because another server knows better.
    quiet: frozenset[str] = frozenset()

    @property
    def complete(self) -> bool:
        """A phone that is not in a complete answer is registered nowhere, unless it was on a `quiet` server."""
        return not self.problems


class RisClient:
    def __init__(self, host: str, user: str, password: str, *, verify: ssl.SSLContext | bool = True, timeout: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None, guard: soap.AuthGuard | None = None) -> None:
        """`guard`: the AXL client's. Once CUCM refuses the password, neither sends it again."""
        self.url = f"https://{soap.url_host(host)}:8443/realtimeservice2/services/RISService70"
        self._guard = guard or soap.AuthGuard()
        self._http = httpx.AsyncClient(auth=httpx.BasicAuth(user, password), verify=verify, timeout=timeout,
                                       transport=transport)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def ask(self, names: Iterable[str]) -> Answer:
        """One question about these phones (MAX_NAMES at most). Raises soap.CucmError or httpx.TransportError."""
        wanted = sorted({n.upper(): n for n in names}.items())
        if not 0 < len(wanted) <= MAX_NAMES:
            raise ValueError(f"from 1 to {MAX_NAMES} phones in one question")
        body = await self._guard.post(self._http, self.url, "selectCmDeviceExt", _request([n for _, n in wanted]))
        found, failed, quiet, total = parse(body)
        answer = Answer(quiet=frozenset(quiet))
        for reg in found:
            key = reg.name.upper()
            answer.phones[key] = _better(answer.phones.get(key), reg)
        if failed:
            answer.problems.append(f"CUCM server(s) that did not answer: {', '.join(failed)}")
        elif not found:
            answer.problems.append("CUCM names none of these phones: none is registered, or a CUCM server did not answer")
        if (total or 0) > len(found):
            answer.problems.append(f"the answer may be cut short ({len(found)} phones given, {total} found)")
        return answer


def _request(names: list[str]) -> bytes:
    items = "".join(f"<soap:item><soap:Item>{escape(n)}</soap:Item></soap:item>" for n in names)
    return soap.envelope(
        "<soap:selectCmDeviceExt><soap:StateInfo></soap:StateInfo><soap:CmSelectionCriteria>"
        f"<soap:MaxReturnedDevices>{MAX_NAMES}</soap:MaxReturnedDevices>"
        "<soap:DeviceClass>Phone</soap:DeviceClass><soap:Model>255</soap:Model><soap:Status>Any</soap:Status>"
        "<soap:NodeName></soap:NodeName><soap:SelectBy>Name</soap:SelectBy>"
        f"<soap:SelectItems>{items}</soap:SelectItems>"
        "<soap:Protocol>Any</soap:Protocol><soap:DownloadStatus>Any</soap:DownloadStatus>"
        "</soap:CmSelectionCriteria></soap:selectCmDeviceExt>", {"soap": RIS_NS})


def parse(body: Element) -> tuple[list[Registration], list[str], list[str], int | None]:
    """Every phone of an answer, the CUCM servers that failed, those that are "Ok" without a phone, and TotalDevicesFound."""
    total = soap.find(body, "TotalDevicesFound")
    total_found = _int(total.text) if total is not None and total.text else None
    servers = soap.find(body, "CmNodes")
    if servers is None:
        return [], [], [], total_found
    found, failed, quiet = [], [], []
    for server in soap.children(servers, "item"):
        node = soap.child_text(server, "Name") or ""
        code = soap.child_text(server, "ReturnCode") or "Ok"
        if code not in _SERVER_OK:
            failed.append(f"{node or '?'} ({code})")
        listed = soap.child(server, "CmDevices")
        devices = list(soap.children(listed, "item")) if listed is not None else []
        if code == "Ok" and not devices:
            quiet.append(node)
        for device in devices:
            name = soap.child_text(device, "Name")
            if name:
                found.append(Registration(name, soap.child_text(device, "Status") or "Unknown",
                                          _ips(soap.child(device, "IPAddress")), node,
                                          _int(soap.child_text(device, "TimeStamp"))))
    return found, failed, quiet, total_found


def _ips(el: Element | None) -> tuple[str, ...]:
    """A list of items; the oldest formats write the address as text."""
    if el is None:
        return ()
    ips = [ip for ip in (soap.child_text(item, "IP") for item in soap.children(el, "item")) if ip]
    if not ips and el.text and el.text.strip():
        ips = [el.text.strip()]
    return tuple(ips)


def _int(value: str | None) -> int:
    try:
        return int(value) if value else 0
    except ValueError:
        return 0


def _better(known: Registration | None, new: Registration) -> Registration:
    """A phone given twice (it moved from one server to another): registered first, then the latest."""
    return new if known is None else max(known, new, key=lambda r: (RANK.get(r.status, 0), r.since))
