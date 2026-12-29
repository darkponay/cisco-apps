"""CUCM's phones, their users and their addresses, as Voice Apps reads them once for every application (level 10; the
right cucm_phones in the product file).

    phones = Phones(apps, lists=("phones", "users"))
    phones.load(text)                                    # the copy kept by an earlier phones.dump(), if any
    asyncio.create_task(phones.watch(changed))           # keeps the lists; await changed() when one is another

    phones.get("SEP001122334455")                        # a Phone, or None
    phones.of_user("bjones")                             # the phones this user controls

    if not (await phones.verify(name, address)).allowed: # is this request really from this phone?
        refuse()

An application goes on with what it has while Voice Apps does not answer: the lists without limit, an address for
MAX_AGE (one hour) after CUCM gave it. When Voice Apps is given another CUCM, all that was known is forgotten.

Around a write in CUCM, do not use this: ask CUCM itself just before and just after. What is here may be 15 minutes old.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import ipaddress
import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from voiceapps_client import Refused, Unavailable, VoiceApps

__all__ = ["LISTS", "NO_PHONE", "Address", "Line", "Person", "Phone", "Phones", "Verdict", "parse_ip"]

log = logging.getLogger(__name__)

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

LISTS = ("phones", "lines", "users", "app_users", "people", "locales")
REFRESH_SECONDS = 900  # between two readings of the lists
RETRY_SECONDS = 30  # when Voice Apps or CUCM did not answer
UNKNOWN_SECONDS = 300  # a name that is not a phone's: the lists are read again at once, but not more often than this
LIST_WAIT = 8.0
ANSWER_MARGIN = 2.0  # seconds that Voice Apps has to answer, besides those it may wait for CUCM

MAX_AGE = 3600.0  # an address that CUCM gave longer ago proves nothing
FRESH = 60.0  # younger than this, an address is used as it is; else CUCM is asked first
AGAIN = 10.0  # the same, for a phone that would be refused: it may have moved
ADDRESS_WAIT = 4.0  # what a phone waits for that, at most

# What a user reads, the same in every application, when of_user() gives nothing: these lists are read every 15 minutes.
NO_PHONE = ("No phone is among your Controlled Devices in CUCM. Ask your administrator. A phone added there shows here within "
            "15 minutes.")

LONG_AGO = -1e9  # a monotonic time before the server started
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def parse_ip(value: str | None) -> IPAddress | None:
    """An address, without its IPv6 zone; ::ffff:192.0.2.1 is 192.0.2.1. None when it is not one."""
    try:
        ip = ipaddress.ip_address((value or "").strip().split("%", 1)[0])
    except ValueError:
        return None
    return ip.ipv4_mapped or ip if isinstance(ip, ipaddress.IPv6Address) else ip


@dataclass(frozen=True)
class Line:
    index: int
    number: str
    partition: str = ""
    mask: str = ""  # External Phone Number Mask
    label: str = ""
    display: str = ""


@dataclass(frozen=True)
class Phone:
    name: str  # as CUCM spells it
    description: str = ""
    model: str = ""  # "Cisco 7975"
    protocol: str = ""  # "SCCP" or "SIP"
    pool: str = ""  # its Device Pool
    owner: str = ""  # its Owner User ID
    locale: str = ""  # "fr_FR", without an Extension Mobility login; "" without the list "locales"
    lines: tuple[Line, ...] = ()  # () without the list "lines"


@dataclass(frozen=True)
class Person:
    """An active end user of CUCM."""

    userid: str
    first_name: str = ""
    last_name: str = ""


@dataclass(frozen=True)
class Address:
    """Where CUCM says that a phone is registered."""

    status: str  # Registered, PartiallyRegistered, UnRegistered, Rejected, Unknown; "": no registration is known
    ips: tuple[str, ...] = ()
    node: str = ""  # the CUCM server
    since: int = 0  # Unix time
    asked_at: float = 0.0  # when CUCM was asked: time.monotonic(), the same in every program of the server

    @property
    def registered(self) -> bool:
        return self.status in ("Registered", "PartiallyRegistered")


class Verdict(enum.Enum):
    """What verify() says of a request."""

    OK = "ok"
    MRA_TRUSTED = "mra-trusted"  # through an Expressway, by a phone registered through one, and they are trusted
    MRA_REJECTED = "mra-rejected"  # through an Expressway: its address says nothing of the phone
    UNKNOWN_DEVICE = "unknown-device"  # not a phone of CUCM
    NOT_REGISTERED = "not-registered"
    IP_MISMATCH = "ip-mismatch"  # the phone is registered with another address
    SHARED_IP = "shared-ip"  # several registered phones have this address: it proves nothing
    NO_DATA = "no-data"  # what is known is missing or too old

    @property
    def allowed(self) -> bool:
        return self in (Verdict.OK, Verdict.MRA_TRUSTED)


@dataclass(frozen=True)
class _List:
    value: Any
    version: str
    asked_at: float


class Phones:
    def __init__(self, apps: VoiceApps, *, lists: Iterable[str] = ("phones", "users"), refresh: float = REFRESH_SECONDS,
                 expressways: Iterable[str] = (), trust_expressways: bool = False,
                 clock: Callable[[], float] = time.monotonic) -> None:
        """`lists`: those the application needs, among LISTS; CUCM is not asked for the others. `expressways`: the
        addresses of the Expressway-C servers, that phones outside the company come through."""
        self.lists = tuple(n for n in LISTS if n == "phones" or n in set(lists))
        if unknown := set(lists) - set(LISTS):
            raise ValueError(f"unknown list: {', '.join(sorted(unknown))}")
        self._apps, self._refresh, self._clock = apps, refresh, clock
        self._expressways = {ip for ip in map(parse_ip, expressways) if ip is not None}
        self._trust_expressways = trust_expressways
        self.publisher = ""  # the CUCM that all this is about, in lower case; "": nothing was read yet
        self._lists: dict[str, _List] = {}
        self.phones: dict[str, Phone] = {}  # by name, in upper case
        self.people: dict[str, Person] = {}  # by user ID, casefolded; empty without the list "people"
        self._controlled: dict[str, tuple[str, ...]] = {}  # casefolded user ID -> names, in upper case
        self._app_controlled: dict[str, tuple[str, ...]] = {}  # the same, for the application users
        self._addresses: dict[str, Address] = {}  # by name, in upper case
        self._addresses_version = ""
        self._by_ip: dict[IPAddress, set[str]] = {}
        self.problems: dict[str, str] = {}  # list, or "addresses" -> why Voice Apps cannot read it in CUCM now
        self._wake = asyncio.Event()
        self._soon = False  # watch() reads the lists again at once
        self._unknown_at = -float("inf")
        self._names: set[str] = set()  # the phones that wait for their address
        self._asking = asyncio.Lock()

    # ----- the lists -----------------------------------------------------------------

    @property
    def ready(self) -> bool:
        """Were the lists read, now or by an earlier run (load())?"""
        return all(name in self._lists for name in self.lists)

    def get(self, name: str) -> Phone | None:
        return self.phones.get(name.upper())

    def of_user(self, userid: str) -> tuple[Phone, ...]:
        """The phones among this end user's Controlled Devices."""
        return tuple(self.phones[k] for k in self._controlled.get(userid.casefold(), ()) if k in self.phones)

    def of_app_user(self, userid: str) -> tuple[Phone, ...]:
        """The phones among this application user's Controlled Devices: with the list "app_users". An application user is a
        program, and an end user may have the same ID: this says nothing of a person's rights."""
        return tuple(self.phones[k] for k in self._app_controlled.get(userid.casefold(), ()) if k in self.phones)

    def users_of(self, name: str) -> tuple[str, ...]:
        """The end users who control this phone."""
        users = self._lists["users"].value if "users" in self._lists else {}
        return tuple(sorted(u for u, names in users.items() if name.upper() in {n.upper() for n in names}))

    def asked_at(self, name: str) -> float | None:
        """When CUCM was asked for this list: time.monotonic(). None: it was not read, or it was kept from before the
        server restarted, and nothing says when yet."""
        if name not in self.lists:
            raise ValueError(f"not one of the lists asked for: {name}")
        last = self._lists.get(name)
        return None if last is None or last.asked_at <= LONG_AGO else last.asked_at

    async def _ask(self, path: str, body: dict[str, Any], wait: float) -> dict[str, Any]:
        """Voice Apps' answer. When it is about another CUCM, what was known is forgotten first: the addresses of the
        other one's phones may be anybody's here."""
        while True:
            before = self.publisher
            data = await self._apps.data(path, body, wait + ANSWER_MARGIN)
            if data["publisher"] in ("", self.publisher):  # "": Voice Apps is not set up, and gives nothing
                return data
            if self.publisher == before:
                self.publisher = data["publisher"]
                if self._lists or self._addresses:
                    log.warning("Voice Apps has another CUCM, %s: the phones of the other one are forgotten", self.publisher)
                    self._forget()
                return data
            # Another request found another CUCM meanwhile: this answer may be from before.

    def _forget(self) -> None:
        self._lists, self._addresses_version = {}, ""
        self.problems.clear()
        self._set_addresses({})
        self._build()
        self._wake.set()  # watch() reads the lists at once, and says that they are others

    async def read(self, max_age: float = 0.0, *, wait: float = LIST_WAIT) -> bool:
        """The lists as Voice Apps has them, read again in CUCM first when they are older than `max_age` seconds (once a
        minute at most, for all the applications together). True when one of them is another one. Raises Unavailable, or
        Refused without the right."""
        return await self._read(self.lists, max_age, wait)

    async def _read(self, names: Iterable[str], max_age: float, wait: float) -> bool:
        had = dict(self._lists)
        have = {n: had[n].version if n in had else "" for n in names}
        data = await self._ask("/phones", {"lists": have, "max_age": max_age, "wait": wait}, wait)
        before = self._versions()  # not those asked with: another request may have changed them, or _ask() forgotten them
        for name, given in data["lists"].items():
            if given["problem"]:
                self.problems[name] = given["problem"]
            else:
                self.problems.pop(name, None)
            if not given["version"] or (name in self._lists and self._lists[name].asked_at > given["asked_at"]):
                continue  # nobody has it, or another request got a younger one meanwhile
            # Without a value it is the one asked with, also when it is another CUCM's now: the version is its content's.
            value = given["value"] if "value" in given else had[name].value
            self._lists[name] = _List(value, given["version"], given["asked_at"])
        if self._versions() != before:
            self._build()
        return have != {n: self._lists[n].version if n in self._lists else "" for n in have}

    def _build(self) -> None:
        lines: dict[str, list[Line]] = {}
        for row in self._value("lines", []):
            row = dict(row)
            lines.setdefault(row.pop("phone").upper(), []).append(Line(**_known(Line, row)))
        locales = {k.upper(): v for k, v in self._value("locales", {}).get("phones", {}).items()}
        self.phones = {}
        for row in self._value("phones", []):
            key = row["name"].upper()
            self.phones[key] = Phone(**{**_known(Phone, row), "locale": locales.get(key, ""),
                                        "lines": tuple(lines.get(key, ()))})
        self._controlled, self._app_controlled = (
            {u.casefold(): tuple(n.upper() for n in names) for u, names in self._value(kind, {}).items()}
            for kind in ("users", "app_users"))
        self.people = {row["userid"].casefold(): Person(**_known(Person, row)) for row in self._value("people", [])}
        self._set_addresses({k: a for k, a in self._addresses.items() if self._may_exist(k)})

    def _may_exist(self, key: str) -> bool:
        return key in self.phones or "phones" not in self._lists

    def _value(self, name: str, empty: Any) -> Any:
        return self._lists[name].value if name in self._lists else empty

    def _versions(self) -> dict[str, str]:
        """Another one when a list is another one, or is another CUCM's: two of them may have the same content."""
        return {"publisher": self.publisher, **{n: r.version for n, r in self._lists.items()}} if self._lists else {}

    def _late(self) -> list[str]:
        """The lists that were not read since somebody gave a name that is not in them."""
        return [n for n in self.lists if n not in self._lists or self._lists[n].asked_at < self._unknown_at]

    async def watch(self, changed: Callable[[], Awaitable[None]] | None = None) -> None:
        """Until cancelled: keeps the lists. `await changed()` when one of them is another one, also by read(), or when they
        are another CUCM's: the time to keep dump(), too. An error of `changed` is logged, and it is called again."""
        failing, given = {"read": False, "used": False}, self._versions()

        def failed(what: str) -> None:
            if not failing[what]:
                log.exception("the lists of CUCM's phones could not be %s", what)
            failing[what] = True

        while True:
            self._wake.clear()
            wait, soon, self._soon = RETRY_SECONDS, self._soon, False
            good = False
            try:
                await self.read(self._refresh)
                if soon and (late := self._late()):
                    await self._read(late, FRESH, LIST_WAIT)
                good, failing["read"] = True, False
            except Unavailable:
                pass  # logged by VoiceApps
            except Exception:
                failed("read")
            # Also when they could not be read: those of another CUCM are forgotten, and the application's copy must be too.
            versions = self._versions()
            if versions != given and changed is not None:
                try:
                    await changed()
                    given, failing["used"] = versions, False
                except Exception:
                    good = False
                    failed("used")
            if good and self.ready and not self.problems.keys() & set(self.lists):
                # When Voice Apps' own reading is that old: the applications ask together, and share the next one.
                oldest = min(self._lists[n].asked_at for n in self.lists)
                wait = max(oldest + self._refresh - self._clock() + 1, RETRY_SECONDS)
            if soon and self._late():
                self._soon, wait = True, RETRY_SECONDS
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), wait)

    # ----- the addresses -----------------------------------------------------------------

    def address(self, name: str) -> Address | None:
        """What is known now of where a phone is registered. Look at `asked_at`."""
        return self._addresses.get(name.upper())

    async def addresses(self, names: Iterable[str] | None = None, max_age: float = FRESH, *,
                        wait: float = ADDRESS_WAIT) -> Mapping[str, Address]:
        """Where the phones are, by name in upper case. CUCM is asked first when what Voice Apps knows of `names` (3600 at
        most; None: every phone) is older than `max_age` seconds; it is not waited for longer than `wait`. Raises
        Unavailable, or Refused without the right."""
        body = {"names": None if names is None else sorted(names), "max_age": max_age, "wait": wait,
                "version": self._addresses_version}
        data = await self._ask("/addresses", body, wait)
        if data["problem"]:
            self.problems["addresses"] = data["problem"]
        else:
            self.problems.pop("addresses", None)
        if "addresses" in data:
            given = {name.upper(): Address(**{**_known(Address, a), "ips": tuple(a["ips"])})
                     for name, a in data["addresses"].items()}
            # A Voice Apps that has just restarted knows less than what it gave before: that still counts, by its own time.
            # The phones that are not in this application's list yet stay too: they may share an address.
            kept = {k: a for k, a in self._addresses.items()
                    if (given[k].asked_at < a.asked_at if k in given else self._may_exist(k))}
            self._set_addresses({**given, **kept})
            self._addresses_version = data["version"]
        return self._addresses

    def _set_addresses(self, addresses: dict[str, Address]) -> None:
        self._addresses, self._by_ip = addresses, {}
        for key, address in addresses.items():
            if address.registered:
                for ip in filter(None, map(parse_ip, address.ips)):
                    self._by_ip.setdefault(ip, set()).add(key)

    async def verify(self, name: str, source_ip: str) -> Verdict:
        """Does this request, that says it is from the phone `name`, come from it? Anybody can type a phone's name: the
        request must come from the address that the phone is registered with, and that no other phone has.

        `source_ip` is the address Apache gives. A phone's request is answered in 5 seconds or so at most."""
        key, ip = name.upper(), parse_ip(source_ip)
        if ip is None:
            return Verdict.IP_MISMATCH
        if ip in self._expressways and not self._trust_expressways:
            return Verdict.MRA_REJECTED
        if key not in self.phones:
            now = self._clock()
            if now - self._unknown_at >= UNKNOWN_SECONDS:  # perhaps just added in CUCM: known at its next request
                self._unknown_at, self._soon = now, True
                self._wake.set()
        verdict = self._check(key, ip)
        if key not in self.phones:
            return verdict
        max_age = FRESH if verdict.allowed or verdict is Verdict.SHARED_IP else AGAIN
        if not self._younger(key, self._clock() - max_age):
            try:
                await asyncio.wait_for(self._ask_again(key, max_age), ADDRESS_WAIT + 1)
            except (TimeoutError, Unavailable):
                pass  # what is known still counts, for MAX_AGE
            except Refused as exc:  # a mistake in the product file: said by watch() and health()
                self.problems["addresses"] = str(exc)
            verdict = self._check(key, ip)
        return verdict

    def _check(self, key: str, ip: IPAddress) -> Verdict:
        if key not in self.phones:
            return Verdict.UNKNOWN_DEVICE if "phones" in self._lists else Verdict.NO_DATA
        known, limit = self._addresses.get(key), self._clock() - MAX_AGE
        if known is None or known.asked_at < limit:
            return Verdict.NO_DATA
        if not known.registered:
            return Verdict.NOT_REGISTERED
        ips = {parse_ip(i) for i in known.ips}
        if ip in self._expressways:
            return Verdict.MRA_TRUSTED if ips & self._expressways else Verdict.IP_MISMATCH
        if ip not in ips:
            return Verdict.IP_MISMATCH
        others = (self._addresses[k] for k in self._by_ip.get(ip, ()) if k != key)
        return Verdict.SHARED_IP if any(a.asked_at >= limit for a in others) else Verdict.OK

    def _younger(self, key: str, than: float) -> bool:
        known = self._addresses.get(key)
        return known is not None and known.asked_at >= than

    async def _ask_again(self, key: str, max_age: float) -> None:
        """Phones that ask together are asked about together: one request to Voice Apps at a time."""
        than = self._clock() - max_age
        self._names.add(key)
        try:
            async with self._asking:
                if not self._younger(key, than):  # else the request before this one answered it too
                    await self.addresses(self._names | {key}, max_age)
        finally:
            self._names.discard(key)

    # ----- the copy ------------------------------------------------------------------------

    def dump(self) -> str:
        """What is known, to keep in the application's own database: it then goes on after a restart while Voice Apps
        does not answer. It names people: only the application may read it."""
        return json.dumps({
            "boot": _boot_id(),
            "publisher": self.publisher,
            "lists": {name: {"value": r.value, "version": r.version, "asked_at": r.asked_at}
                      for name, r in self._lists.items()},
            "addresses": {key: asdict(a) for key, a in self._addresses.items()},
        })

    def load(self, text: str) -> None:
        """What dump() gave, perhaps by another version of this library. The addresses count only when the server did
        not restart since: nothing says how old they are after that."""
        data = json.loads(text)
        same = bool(data.get("boot")) and data["boot"] == _boot_id()
        now = self._clock()
        self.publisher = data.get("publisher", "")
        self._lists = {name: _List(r["value"], r["version"], min(r["asked_at"], now) if same else LONG_AGO)
                       for name, r in data["lists"].items() if name in self.lists}
        self._build()
        self._set_addresses({key: Address(**{**_known(Address, a), "ips": tuple(a["ips"])})
                             for key, a in data["addresses"].items() if same and a["asked_at"] <= now})

    def health(self) -> dict[str, object]:
        """For the application's /health."""
        now = self._clock()
        last = max((a.asked_at for a in self._addresses.values()), default=None)
        return {
            "phones": len(self.phones) if "phones" in self._lists else None,
            "read (seconds ago)": {n: round(now - r.asked_at) for n, r in self._lists.items() if r.asked_at > LONG_AGO},
            "addresses asked (seconds ago)": None if last is None else round(now - last),
            **({"problems": dict(self.problems)} if self.problems else {}),
        }


def _known(cls: type, row: Mapping[str, Any]) -> dict[str, Any]:
    """The keys of `row` that this version of the library knows."""
    return {k: v for k, v in row.items() if k in cls.__dataclass_fields__}


def _boot_id() -> str:
    """Which start of the server this is; "" when unknown."""
    try:
        return BOOT_ID.read_text(encoding="ascii").strip()
    except OSError:
        return ""
