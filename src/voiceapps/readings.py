"""One reading of CUCM for all the applications: its lists (cucm/phones.py) and where each phone is registered
(cucm/risport.py), read once and given to each application that asks (private.py: POST /phones, POST /addresses).

**CUCM is asked only when an application wants something younger than what is here.** Nothing runs by itself: an
application that keeps its copy up to date asks again and again, and whoever asks first makes the question that serves
the others. Those who ask together share one question.

    lists       phones, lines, users, app_users, people, locales. Each has its own time and its own problem: one that CUCM
                refuses does not block the others. Read again LIST_PAUSE after the last try at the earliest, whatever is asked.
    addresses   one question names up to 1000 phones: those that somebody waits for, then those not asked about for
                the longest time. ADDRESS_QUESTIONS in ADDRESS_WINDOW at most, for all the applications together:
                CUCM allows 15 a minute, and the programs that ask by themselves need the rest.

Times are the server's monotonic clock: the same in every program of the host until it restarts, and never set back. A
time is always the one of the QUESTION: CUCM may have changed since.

The lists are also kept in a small database of their own (Copy): Voice Apps gives them at once after a restart, even
while CUCM does not answer. It can be deleted at any time. The addresses are kept in memory only: they decide which
phone is who it says, and an old one must not come back.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from voiceapps.cucm import phones as lists_mod
from voiceapps.cucm.risport import MAX_NAMES, RANK, Registration, RisClient

if TYPE_CHECKING:
    from voiceapps.cucm.axl import AxlClient

log = logging.getLogger(__name__)

LISTS = tuple(lists_mod.READ)
NAMES = {"phones": "phones", "lines": "phones' lines", "users": "users' Controlled Devices",
         "app_users": "application users' Controlled Devices", "people": "end users", "locales": "phones' languages", "addresses": "phones' addresses"}  # for the log
LIST_PAUSE = 60  # seconds between two tries of the same list
PHONES_AGE = 900  # the phones that addresses are asked for: read again after this long, if nobody else asked
ADDRESS_QUESTIONS, ADDRESS_WINDOW = 2, 60.0
FAILED_PAUSE = 60  # seconds after a question about the addresses that failed
LOG_REPEAT_SECONDS = 3600
NOT_SET_UP = "CUCM is not set up in Voice Apps yet"
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
LONG_AGO = 10 * 365 * 86400.0


def boot_id() -> str:
    """Which start of the server this is: a monotonic time means nothing after another one. "" when unknown."""
    try:
        return BOOT_ID.read_text(encoding="ascii").strip()
    except OSError:
        return ""


@dataclass(frozen=True)
class Reading:
    """A list, as read."""

    value: Any
    version: str  # another one means another content
    asked_at: float


@dataclass(frozen=True)
class Address:
    """Where a phone is registered."""

    status: str  # Registered, PartiallyRegistered, UnRegistered, Rejected, Unknown; "": CUCM knows of no registration
    ips: tuple[str, ...]
    node: str
    since: int
    asked_at: float

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "ips": list(self.ips), "node": self.node, "since": self.since,
                "asked_at": self.asked_at}


class Readings:
    def __init__(self, copy: Path | None = None, *, clock: Callable[[], float] = time.monotonic) -> None:
        """`copy`: the lists' database; None: in memory only."""
        self._clock = clock
        self._copy = Copy(copy, clock) if copy is not None else None
        self._axl: AxlClient | None = None
        self._ris: RisClient | None = None
        self.publisher = ""  # the CUCM that all this is about, in lower case; "": none
        self._lists: dict[str, Reading] = {}
        self._tried: dict[str, float] = {}  # list -> its last try, that worked or not
        self._reading: dict[str, asyncio.Task[None]] = {}
        self._names: dict[str, str] = {}  # NAME -> name of the phones of the list "phones"
        self._addresses: dict[str, Address] = {}  # by NAME
        self._asked: dict[str, float] = {}  # NAME -> the last question about it that CUCM answered
        self._wanted: set[str] = set()  # NAMEs somebody waits for
        self._silent: set[str] = set()  # the CUCM servers that say nothing of the phones registered with them
        self._asking: asyncio.Task[None] | None = None
        self._questions: deque[float] = deque(maxlen=ADDRESS_QUESTIONS)
        self._not_before = -float("inf")  # the next question about the addresses
        self._stamp, self._count = secrets.token_hex(4), 0  # the version of the addresses
        self.problems: dict[str, str] = {}  # list, or "addresses" -> why it cannot be read now
        self._logged: dict[str, tuple[str, float]] = {}

    # ----- the connections ---------------------------------------------------------

    def connect(self, axl: AxlClient | None, ris: RisClient | None, publisher: str) -> None:
        """The settings' connections, now and after each change; None: CUCM is not set up. What was read stays, unless
        this is another CUCM."""
        publisher = publisher.casefold()
        for task in [*self._reading.values(), *([self._asking] if self._asking is not None else [])]:
            task.cancel()
        self._reading, self._asking = {}, None
        self._axl, self._ris = axl, ris
        self._tried, self._not_before = {}, -float("inf")
        self.problems.clear()
        if publisher != self.publisher:
            self.publisher = publisher
            self._lists = self._copy.load(publisher) if self._copy is not None and publisher else {}
            self._names, self._addresses, self._asked, self._silent = {}, {}, {}, set()
            self._new_version()
            self._name_phones()

    async def aclose(self) -> None:
        tasks = [*self._reading.values(), *([self._asking] if self._asking is not None else [])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if self._copy is not None:
            await asyncio.to_thread(self._copy.close)

    # ----- the lists ---------------------------------------------------------------

    async def lists(self, names: Iterable[str], max_age: float, wait: float) -> dict[str, tuple[Reading | None, str]]:
        """Each of these lists (None: never read), and its problem now ("": none). One that is older than `max_age` seconds
        is read again first; after `wait` seconds, what there is is given, and the reading goes on."""
        names = [n for n in LISTS if n in set(names)]
        tasks = [task for task in (self._read_if(name, max_age) for name in names) if task is not None]
        if tasks and wait > 0:
            await asyncio.wait(tasks, timeout=wait)
        return {name: (self._lists.get(name), NOT_SET_UP if self._axl is None else self.problems.get(name, ""))
                for name in names}

    def _read_if(self, name: str, max_age: float) -> asyncio.Task[None] | None:
        """The reading of a list that must be younger: the one that runs, or a new one if it may start."""
        now, last = self._clock(), self._lists.get(name)
        if self._axl is None or (last is not None and now - last.asked_at <= max_age):
            return None
        task = self._reading.get(name)
        if task is None and now - self._tried.get(name, -float("inf")) >= LIST_PAUSE:
            self._tried[name] = now
            task = self._reading[name] = asyncio.create_task(self._read(name, self._axl))
            task.add_done_callback(lambda done: self._reading.pop(name) if self._reading.get(name) is done else None)
        return task

    async def _read(self, name: str, axl: AxlClient) -> None:
        asked_at = self._clock()
        try:
            value = await lists_mod.READ[name](axl)
        except Exception as exc:  # noqa: BLE001 - what was read before stays
            self._say(name, str(exc) or type(exc).__name__)
            return
        self._say(name)
        self._lists[name] = reading = Reading(value, _version(value), asked_at)
        if name == "phones":
            self._name_phones()
        if self._copy is not None:
            await asyncio.to_thread(self._copy.save, self.publisher, name, reading)

    def _name_phones(self) -> None:
        """The phones that addresses are asked for: those of the list. What was known of the others is forgotten."""
        phones = self._lists.get("phones")
        names = {p["name"].upper(): p["name"] for p in phones.value} if phones is not None else {}
        if names != self._names:
            self._names = names
            self._addresses = {k: a for k, a in self._addresses.items() if k in names}
            self._asked = {k: t for k, t in self._asked.items() if k in names}
            self._new_version()

    # ----- the addresses -------------------------------------------------------------

    @property
    def addresses_version(self) -> str:
        """Another one means that CUCM was asked again. Never the same after a restart."""
        return f"{self._stamp}-{self._count}"

    def _new_version(self) -> None:
        self._count += 1

    async def addresses(self, names: Iterable[str] | None, max_age: float, wait: float) -> tuple[dict[str, Address], str]:
        """Where every phone is, and the problem now ("": none). CUCM is asked first when what is known of these phones
        (None: of all of them) is older than `max_age` seconds: `wait` seconds are waited for at most, for the answer or
        for the moment when a question is allowed again."""
        until = self._clock() + wait
        oldest = self._clock() - max_age
        # Without any list of phones there is nothing to ask about; an old one is good enough meanwhile.
        await self.lists(["phones"], PHONES_AGE, 0 if self._names else wait)
        named = None if names is None else {n.upper() for n in names}
        while self._ris is not None:
            old = {k for k in self._names if (named is None or k in named) and self._asked.get(k, -float("inf")) < oldest}
            if not old:
                break
            if named is not None:
                self._wanted |= old
            now = self._clock()
            if self._asking is None and self._pause(now) <= 0:
                self._questions.append(now)
                self._asking = asyncio.create_task(self._ask(self._ris, now))
                self._asking.add_done_callback(self._answered)
            asking, pause = self._asking, self._pause(now)
            if until - now <= 0 or (asking is None and pause > until - now):
                break
            if asking is not None:
                await asyncio.wait({asking}, timeout=until - now)
            else:
                await asyncio.sleep(pause)
        known = {self._names[k]: a for k, a in self._addresses.items() if k in self._names}
        # Why there is no address, when that is because there is no phone.
        problem = self.problems.get("addresses") or ("" if self._names else self.problems.get("phones", ""))
        return known, NOT_SET_UP if self._ris is None else problem

    def _pause(self, now: float) -> float:
        """Seconds before a question about the addresses is allowed."""
        full = len(self._questions) == ADDRESS_QUESTIONS
        return max(self._not_before - now, self._questions[0] + ADDRESS_WINDOW - now if full else 0.0, 0.0)

    def _answered(self, task: asyncio.Task[None]) -> None:
        if self._asking is task:
            self._asking = None

    async def _ask(self, ris: RisClient, asked_at: float) -> None:
        await asyncio.sleep(0)  # those who ask together are all in self._wanted
        keys = sorted(self._names, key=lambda k: (k not in self._wanted, self._asked.get(k, -float("inf")), k))[:MAX_NAMES]
        self._wanted = (self._wanted & self._names.keys()) - set(keys)
        try:
            answer = await ris.ask(self._names[k] for k in keys)
        except Exception as exc:  # noqa: BLE001 - what was known before stays
            self._not_before = self._clock() + FAILED_PAUSE
            self._say("addresses", str(exc) or type(exc).__name__)
            return
        silent: set[str] = set()
        for key in keys:
            if key not in self._names:  # the list of phones changed meanwhile
                continue
            self._asked[key] = asked_at
            found, known = answer.phones.get(key), self._addresses.get(key)
            # Did the server with the phone's registration speak?
            whole = answer.complete and (known is None or known.node not in answer.quiet)
            if found is not None and (whole or known is None or self._newer(found, known)):
                self._addresses[key] = Address(found.status, found.ips, found.node, found.since, asked_at)
            elif found is None and whole and (known is not None or not answer.quiet):
                self._addresses[key] = Address("", (), "", 0, asked_at)
            elif known is not None and known.status in RANK and known.node in answer.quiet:
                silent.add(known.node)  # what was known stays
        # Until they speak: with more phones than one question names, the next one may be about other servers' phones.
        nodes = {a.node for a in self._addresses.values() if a.status in RANK}
        self._silent = (self._silent | silent) & answer.quiet & nodes
        if self._silent:
            answer.problems.append(f"CUCM server(s) that said nothing of their phones: {', '.join(sorted(self._silent))}")
        self._say("addresses", "; ".join(answer.problems))
        self._new_version()

    def _newer(self, found: Registration, known: Address) -> bool:
        """In an answer where the server of `known` says nothing: does another server's status replace it?"""
        if found.status in RANK:
            return known.status not in RANK or found.since >= known.since
        if known.status in RANK and found.node != known.node:
            # A server may notice that a phone left it well after the phone registered elsewhere: this says something
            # only if it began after the last question that found the phone registered.
            return found.since >= int(time.time() - (self._clock() - known.asked_at))
        return found.since >= known.since

    # ----- the problems ------------------------------------------------------------------

    def _say(self, what: str, problem: str = "") -> None:
        """What is wrong now with a list or with the addresses, "" when nothing is. Logged when it starts, when it is
        another one, then once an hour (as server.State does)."""
        now, logged = self._clock(), self._logged.get(what)
        if not problem:
            self.problems.pop(what, None)
            if self._logged.pop(what, None) is not None:
                log.info("CUCM gives the %s again", NAMES[what])
            return
        self.problems[what] = problem
        kind = "".join(c for c in problem if not c.isdigit())  # the texts carry numbers that change at every try
        if logged is None or logged[0] != kind or now - logged[1] >= LOG_REPEAT_SECONDS:
            log.warning("reading the %s in CUCM: %s", NAMES[what], problem)
            self._logged[what] = (kind, now)

    def health(self) -> dict[str, object]:
        """For /health: what was read, how long ago; nothing is wrong when nobody asks."""
        now = self._clock()
        last = max(self._asked.values(), default=None)
        return {**{name: {"read (seconds ago)": round(now - r.asked_at)} for name, r in self._lists.items()},
                **({"addresses": {"asked (seconds ago)": round(now - last)}} if last is not None else {}),
                **({"problems": dict(self.problems)} if self.problems else {})}


def _version(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


class Copy:
    """The lists on disk. Only a copy: whatever goes wrong with it is logged, and Voice Apps goes on without it."""

    TABLE = """CREATE TABLE IF NOT EXISTS list (
        name      TEXT PRIMARY KEY,
        publisher TEXT NOT NULL,  -- the CUCM it was read from
        value     TEXT NOT NULL,  -- JSON
        boot      TEXT NOT NULL,  -- which start of the server `asked_at` belongs to
        asked_at  REAL NOT NULL,  -- monotonic
        time      REAL NOT NULL   -- the same moment, by the clock on the wall
    )"""

    def __init__(self, path: Path, clock: Callable[[], float] = time.monotonic) -> None:
        self.path, self._clock = path, clock
        self._lock = threading.Lock()
        self._db: sqlite3.Connection | None = None
        for again in (True, False):
            try:
                self._db = self._open()
                return
            except (OSError, sqlite3.Error) as exc:
                log.warning("the copy of CUCM's lists, %s, cannot be used: %s%s", path, exc, "; made again" if again else "")
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)

    def _open(self) -> sqlite3.Connection:
        self.path.touch(mode=0o600)  # it names people
        with contextlib.suppress(OSError):
            os.chmod(self.path, 0o600)
        db = sqlite3.connect(str(self.path), check_same_thread=False)
        try:
            with db:
                db.execute(self.TABLE)
                db.execute("SELECT name, publisher, value, boot, asked_at, time FROM list LIMIT 1").fetchall()
        except BaseException:
            db.close()
            raise
        return db

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def load(self, publisher: str) -> dict[str, Reading]:
        """The lists of this CUCM."""
        found: dict[str, Reading] = {}
        with self._lock:
            if self._db is None:
                return found
            try:
                rows = self._db.execute("SELECT name, value, boot, asked_at, time FROM list WHERE publisher = ?",
                                        (publisher.casefold(),)).fetchall()
            except sqlite3.Error as exc:
                log.warning("the copy of CUCM's lists cannot be read: %s", exc)
                return found
        boot, now = boot_id(), self._clock()
        for name, text, then, asked_at, at in rows:
            if not (boot and then == boot and asked_at <= now):  # another start: only the wall's clock says how old it is
                age = time.time() - at
                asked_at = now - (age if age >= 0 else LONG_AGO)
            try:
                value = json.loads(text)
            except ValueError:
                continue
            if name in LISTS:
                found[name] = Reading(value, _version(value), asked_at)
        return found

    def save(self, publisher: str, name: str, reading: Reading) -> None:
        with self._lock:
            if self._db is None:
                return
            try:
                with self._db:
                    self._db.execute(
                        "INSERT OR REPLACE INTO list (name, publisher, value, boot, asked_at, time) VALUES (?, ?, ?, ?, ?, ?)",
                        (name, publisher.casefold(), json.dumps(reading.value), boot_id(), reading.asked_at,
                         time.time() - (self._clock() - reading.asked_at)))
            except sqlite3.Error as exc:
                log.warning("the copy of CUCM's lists cannot be written: %s", exc)
