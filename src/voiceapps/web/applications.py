"""System > Installed Applications: what is installed on this server, and the newer versions that GitHub has.

    GET  /voice-apps/applications         each application, and Voice Apps: its version, the upgrade last found for it, and
                                          whether its service runs
    POST /voice-apps/applications/check   “Check for Upgrades”: reads the repositories, all together

GitHub is asked when somebody clicks, never by itself. What it answered is kept in memory only: after a restart, the page
says nothing of the upgrades until the next click. A version of the list opens Software Upgrades > Install/Upgrade on it
(web/software.py), which reads the repository again.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from starlette.requests import Request
from starlette.responses import Response
from voiceapps_client import lists
from voiceapps_client.forms import Cell, Fact, Group
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import Button
from voiceapps_client.web import SMALL_BODY

import voiceapps
from voiceapps.plural import plural
from voiceapps.products import OWN
from voiceapps.web.access import OWN_PAGES
from voiceapps.web.software import APPLICATIONS_PATH, UPGRADE_PATH, Found, Installer, Refusal

if TYPE_CHECKING:
    from voiceapps.server import State
    from voiceapps.web.sessions import Session

log = logging.getLogger(__name__)

CHECK_PATH = f"{APPLICATIONS_PATH}/check"
TITLE = "Installed Applications"
COLUMNS = tuple(Column(key, word, sort=False) for key, word in (
    ("name", "Name"), ("address", "Address"), ("version", "Installed Version"), ("upgrade", "Available Upgrade"),
    ("service", "Service")))
SERVICE = {None: "Unknown", True: "Running", False: Cell("Not running", icon="error")}

NONE, NOT_CHECKED, UNKNOWN = "None", "Not checked", "Unknown"
AVAILABLE = ("1 upgrade is available. Click its version to see it and to install it.",
             "{n} upgrades are available. Click a version to see it and to install it.")
NO_APPLICATION = "No application is installed. Install one in Software Upgrades > Install/Upgrade."
NO_UPGRADE = "No upgrade is available."
CHECK_GOES_ON = "GitHub is not answering yet, and the check goes on. Open this page again in a few seconds."


def newer(version: str, installed: str) -> bool:
    """Whether 0.10.0 comes after 0.9.1. A version that cannot be read comes before every other."""
    one, other = (tuple(map(int, re.findall(r"[0-9]+", v)[:3])) for v in (version, installed))
    return one > other


@dataclass(frozen=True)
class Upgrades:
    """What the repositories gave at the last check, by application."""

    found: Mapping[str, Found | Refusal]
    at: str  # ISO, UTC


def told(upgrades: Upgrades | None, names: Mapping[str, str], versions: Mapping[str, str],
         when: Callable[[str], str]) -> tuple[dict[str, Cell | str], list[tuple[str, str]]]:
    """What the page says of the upgrades: a cell for each application of `names`, beside the version installed now, and the
    lines of the Status box."""
    if upgrades is None:
        return dict.fromkeys(names, NOT_CHECKED), []
    cells: dict[str, Cell | str] = {}
    available, problems = 0, {}  # what was said: of which applications
    for key, name in names.items():
        found = upgrades.found.get(key)
        if found is None:  # installed since
            cells[key] = NOT_CHECKED
        elif isinstance(found, Refusal):
            cells[key] = found.version if newer(found.version, versions[key]) else UNKNOWN
            problems.setdefault(found.text, []).append(name)
        elif newer(found.version, versions[key]):
            cells[key] = Cell(found.version, to=f"{UPGRADE_PATH}?{urlencode({'app': key})}")
            available += 1
        else:
            cells[key] = NONE
    lines = [("warning", plural(*AVAILABLE, available).format(n=available))] if available else []
    for text, of in problems.items():  # GitHub that does not answer is said once
        whole = len(of) == len(names) or text.startswith(of[0])  # "PDM 0.4.0 needs voice-apps level 13: ..."
        lines.append(("warning", text if whole else f"{', '.join(of)}: {text}"))
    return cells, [*(lines or [("info", NO_UPGRADE)]), ("info", f"Last Check: {when(upgrades.at)}.")]


class ApplicationPages:
    """The page Installed Applications (a mixin of AdminViews)."""

    state: State
    installer: Installer

    def set_up_applications(self) -> None:
        self.upgrades: Upgrades | None = None
        self._checking: asyncio.Task[Refusal | None] | None = None  # one check at a time, for all who ask

    async def applications(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        installed = self.state.installed
        products = installed.products()
        statuses = await asyncio.to_thread(installed.statuses, products)
        installation = await asyncio.to_thread(self.installer.last)
        names = {OWN: OWN_PAGES.name, **{p.key: p.name for p in products}}
        versions = {OWN: voiceapps.__version__, **{key: status.version for key, status in statuses.items()}}
        running = {OWN: True, **{key: status.running for key, status in statuses.items()}}
        upgrades, lines = told(self.upgrades, names, versions, self.when)
        rows = [ListRow([Cell(p.name, to=self.site + p.url), p.url, versions[p.key] or UNKNOWN, upgrades[p.key],
                         SERVICE[running[p.key]]]) for p in (OWN_PAGES, *products)]
        if not products:
            lines.append(("info", NO_APPLICATION))
        listing = lists.listing({}, {}, "applications", path=APPLICATIONS_PATH, columns=COLUMNS)
        return self.page(
            "voiceapps/findlist.html", session, title=TITLE, topic="applications", name=TITLE, listing=listing,
            rows=listing.show(rows, {}), messages=lines,
            buttons=[Button("Check for Upgrades", "refresh", post=CHECK_PATH)],
            related=[*([("installation", "Installation Status")] if installation is not None else []),
                     ("software", "Install/Upgrade")],
            groups=[Group("Voice Apps Information", [Fact("Version", voiceapps.__version__), Fact("Level", voiceapps.LEVEL)])])

    async def applications_check(self, request: Request) -> Response:
        """“Check for Upgrades”. Those who click while a check runs wait for the same one."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        # Its token stays good: this form changes nothing.
        _form, refused = await self.read_form(request, session, back=APPLICATIONS_PATH, max_fields=4, max_part_size=4096,
                                              max_size=SMALL_BODY, keep_token=True)
        if refused is not None:
            return refused
        if self._checking is None or self._checking.done():
            log.info("%s checks for upgrades", session.userid)
            self._checking = asyncio.create_task(self._check())
        await self.bounded(session, self._follow(session, self._checking), CHECK_GOES_ON)
        return self._redirect(APPLICATIONS_PATH)

    @staticmethod
    async def _follow(session: Session, checking: asyncio.Task[Refusal | None]) -> None:
        """Waits for the check, and tells this person when it failed: on a later page, if the first one did not wait."""
        refusal = await checking
        if refusal is not None:
            session.flash.append(("error", refusal.text))

    async def _check(self) -> Refusal | None:
        found = await asyncio.to_thread(self.installer.upgrades)
        if isinstance(found, Refusal):  # what was known stays
            return found
        self.upgrades = Upgrades(found, datetime.now(UTC).isoformat(timespec="seconds"))
        return None


__all__ = ["CHECK_PATH", "ApplicationPages", "Upgrades"]
