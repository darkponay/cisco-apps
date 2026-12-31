"""Software Upgrades > Install/Upgrade: an application installed or upgraded from its address on GitHub. The first screen is
the one of Cisco Unified OS Administration, “Software Installation/Upgrade”; the others follow its order.

    GET  /voice-apps/software           the link to install (to “Installation Status” while an installation runs)
    POST /voice-apps/software/check     “Next”: what is at this link, the version installed now, and what restarts
    POST /voice-apps/software/install   “Install”: asks for the installation, then “Installation Status”
    GET  /voice-apps/software/upgrade   (?app=voice-pdm) from Installed Applications: the same as “Next”, for the upgrade
                                        that the last check found (web/applications.py)
    GET  /voice-apps/software/status    “Installation Status”: the last installation, followed while it runs (?live=1: the
                                        page reads itself again, which is no use of the session)

This service installs nothing, and has no right to: /usr/local/sbin/voice-apps-install does (bin/voice-apps-install), in a
unit of its own, so that an upgrade of Voice Apps, which restarts this service, goes on. Installer asks it four things:
what is at a link (“--show”, run as this service), what the repositories of all that is installed give (“--upgrades”, the
same), to install a link (a socket; systemd starts it as root), and how the last installation went (its files). It trusts
nothing that comes from here: it reads the link, the owner and the commit again.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import subprocess
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import Response
from voiceapps_client import forms, texts
from voiceapps_client.forms import Fact, Field, Group, Row
from voiceapps_client.pages import Button, cancel
from voiceapps_client.web import SMALL_BODY

from voiceapps.clean import clean_text
from voiceapps.products import OWN

if TYPE_CHECKING:
    from voiceapps.web.applications import Upgrades
    from voiceapps.web.sessions import Session

log = logging.getLogger(__name__)

SOFTWARE_PATH = "/software"
STATUS_PATH = f"{SOFTWARE_PATH}/status"
UPGRADE_PATH = f"{SOFTWARE_PATH}/upgrade"
APPLICATIONS_PATH = "/applications"  # where “Cancel” and “Finish” go
TITLE = "Software Installation/Upgrade"  # CUCM's
STATUS_TITLE = "Installation Status"

COMMAND = ("/usr/bin/python3", "-I", "/usr/local/sbin/voice-apps-install")
SOCKET = "/run/voice-apps-install.sock"
FOLDER = Path("/var/lib/voice-apps-install")  # state.json and log
SHOW_SECONDS = 60  # “--show” stops by itself long before; the page waits pages.WAIT_SECONDS
ANSWER_SECONDS = 20  # the socket's answer comes before the installation
MAX_ANSWER = 4096
LOG_SHOWN = 64 * 1024  # the end of the log
LIVE_SECONDS = 2  # between two readings of “Installation Status” while an installation runs
RECENT = timedelta(minutes=30)  # an installation just ended is shown again after a login

RUNNING, COMPLETE, FAILED = "running", "complete", "failed"  # state.json's
INTERRUPTED = "interrupted"  # running, says state.json, but nothing runs any more
STATES = {RUNNING: ("info", "Running"), COMPLETE: ("ok", "Complete"), FAILED: ("error", "Failed"),
          INTERRUPTED: ("warning", "Interrupted")}

# What the pages say.
LINK = Field("link", "Repository or Release Link", required=True, size=60, after="(https://github.com/...)")
LINK_CODES = {"link", "file", "owner", "missing", "release", "notapp"}  # refusals to correct in the link
GITHUB_SLOW = "GitHub is not answering yet. Nothing was changed. Try again later."
NO_INSTALLER = "The installer of this server does not answer ({what}). Nothing was changed."
NO_ANSWER = ("The installer of this server did not say whether it started: look at “Installation Status” before you try "
             "again (Related Links of Installed Applications).")
CHECK_AGAIN = "What the last check found is not known any more. Click Check for Upgrades."
NOT_STARTED = "Your installation was not started."
FOLLOWED = "The installation is in progress: this page follows it. It goes on if you leave."
OTHER_SESSION = "Another session is installing software (started by {by}): this page follows it."
OWN_RESTART = "Voice Apps restarts before the end: the login page then opens. Log in again to see the result."


@dataclass(frozen=True)
class Refusal:
    """What voice-apps-install refused: its code, and why in one sentence; the version refused, when it says it."""

    code: str
    text: str
    version: str = ""


@dataclass(frozen=True)
class Found:
    """What “--show” found at a link."""

    app: str
    name: str
    link: str
    kind: str  # "release" or "branch"
    ref: str
    commit: str
    version: str
    installed: str  # the version installed now, "" when there is none
    change: str  # "new", "newer", "same" or "older"
    latest: bool = True

    @property
    def release(self) -> str:
        if self.kind == "branch":
            return f"Branch {self.ref} (this repository has no release yet)"
        return f"{self.ref} ({'the latest' if self.latest else 'not the latest'})"

    @property
    def status(self) -> tuple[str, str]:
        """The Status box's line: (icon, text)."""
        what = f"{self.name} {self.version}"
        if self.change == "new":
            return "warning", f"You are about to install {what}. It is not on this server yet."
        if self.change == "newer":
            return "warning", f"You are about to upgrade {self.name} from {self.installed} to {self.version}."
        branch = f" This repository has no release yet: its branch {self.ref} was read." if self.kind == "branch" else ""
        if self.change == "same":
            return "warning", (f"{what} is already installed. Install installs the same version again; its settings and data "
                               f"are kept.{branch}")
        return "error", (f"{what} is older than the version installed, {self.installed}: it cannot be installed over it. "
                         f"Nothing was changed.{branch}")

    @property
    def restarts(self) -> list[tuple[str, str]]:
        """What the installation restarts, and what stops meanwhile."""
        if self.app == OWN:
            text = "Everybody is logged out of every application. Log in again to see how the installation ended."
            return [("Voice Apps Administration", text),
                    ("Apache", "All the applications are unreachable for a few seconds.")]
        new = self.change == "new"
        lines = [] if new else [(self.name, "It does not answer for a few seconds.")]
        lines.append(("Apache", "All the applications of this server are unreachable for a few seconds." if new else
                      "Only when the application's Apache files changed: all the applications of this server are then "
                      "unreachable for a few seconds."))
        if self.app == "voice-stm":
            lines.append(("Asterisk", "It is compiled first (up to an hour on a small server)." if new else
                          "Only when its version changed. It is compiled first (up to an hour on a small server), then its "
                          "restart cuts the calls in progress."))
        return lines


@dataclass(frozen=True)
class Installation:
    """The last installation, as state.json describes it. Another version of voice-apps-install may have written it (Voice
    Apps upgrades itself): what is missing keeps its default, what is unknown is left out."""

    app: str = ""
    name: str = ""
    from_version: str = ""
    to_version: str = ""
    link: str = ""
    kind: str = ""
    ref: str = ""
    commit: str = ""
    started_at: str = ""
    ended_at: str = ""
    started_by: str = ""
    state: str = ""
    reason: str = ""
    backup: str = ""
    pid_started: str = ""
    pid: int = 0
    changed: bool = True
    put_back: bool | None = None
    notes: tuple[str, ...] = ()

    @classmethod
    def read(cls, data: dict[str, Any]) -> Installation:
        texts = {f.name: data[f.name] for f in fields(cls) if f.default == "" and isinstance(data.get(f.name), str)}
        pid, changed, put_back, notes = (data.get(k) for k in ("pid", "changed", "put_back", "notes"))
        return cls(**texts, pid=pid if isinstance(pid, int) else 0, changed=changed is not False,
                   put_back=put_back if isinstance(put_back, bool) else None,
                   notes=tuple(n for n in notes if isinstance(n, str)) if isinstance(notes, list) else ())

    @property
    def running(self) -> bool:
        return self.state == RUNNING

    @property
    def title(self) -> str:
        return self.name or self.app or "the application"

    @property
    def software(self) -> str:
        """The application and the version to install (not known yet when it failed early)."""
        return f"{self.title} {self.to_version}".strip()

    @property
    def source(self) -> str:
        what = f"{self.kind} {self.ref}" if self.kind and self.ref else ""
        return ", ".join(filter(None, (self.link, what, f"commit {self.commit[:12]}" if self.commit else "")))

    @property
    def duration(self) -> str:
        started, ended = _moment(self.started_at), _moment(self.ended_at)
        if started is None or ended is None:
            return ""
        seconds = max(0, int((ended - started).total_seconds()))
        return f"{seconds // 60} min {seconds % 60} s" if seconds >= 60 else f"{seconds} s"

    @property
    def recent(self) -> bool:
        """It runs, or ended (started, when it was interrupted) a short while ago."""
        moment = _moment(self.ended_at or self.started_at)
        return self.running or (moment is not None and datetime.now(UTC) - moment < RECENT)

    @property
    def outcome(self) -> str:
        """How it ended, and what runs now."""
        if self.state == COMPLETE:
            return f"Installation successful: {self.software} is installed and running."
        if self.state == INTERRUPTED:
            return (f"The installation of {self.software} was interrupted (the server restarted, or the installer was "
                    f"stopped). Check {self.title} in Installed Applications, then install it again.")
        reason = self.reason.strip().removeprefix("error: ").rstrip(".")  # an installer's last line
        failed = f"The installation of {self.software} failed{': ' + reason if reason else ''}."
        if not self.changed:
            return failed if "Nothing was changed" in reason else f"{failed} Nothing was changed."
        if self.put_back:
            return f"{failed} {self.title} {self.from_version} was put back and is running."
        if self.put_back is False:
            copy = f" Its copy is on the server, in {self.backup}." if self.backup else ""
            return f"{failed} {self.title} {self.from_version} could not be put back: {self.title} does not run.{copy}"
        # The new version runs all the same, or a first installation was removed: the notes say so.
        return failed if self.notes else f"{failed} Check {self.title} in Installed Applications, then install it again."


def _moment(iso: str) -> datetime | None:
    """A time of state.json (ISO, UTC), None when there is none."""
    try:
        moment = datetime.fromisoformat(iso)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class Installer:
    """voice-apps-install, as this service uses it. Its methods wait: call them in a worker thread."""

    def __init__(self, command: Sequence[str] = COMMAND, folder: Path = FOLDER, proc: Path = Path("/proc")) -> None:
        self.command, self.folder, self.proc = tuple(command), folder, proc

    # ----- what is at a link ---------------------------------------------------------

    def show(self, link: str) -> Found | Refusal:
        """Nothing is installed, and nothing of the repository is run. After “--show”, nothing is an option."""
        return self._found("--show", self._answer("--show", link))

    def upgrades(self) -> dict[str, Found | Refusal] | Refusal:
        """The same for the repository of each installed application, and for Voice Apps'."""
        answer = self._answer("--upgrades")
        apps = answer.get("apps")
        if answer.get("ok") is not True or not isinstance(apps, dict):
            return self._found("--upgrades", answer)
        return {app: self._found("--upgrades", found if isinstance(found, dict) else {}) for app, found in apps.items()}

    def _answer(self, *asked: str) -> dict[str, Any]:
        """What the command prints; {} when it says nothing of use, which is in the log."""
        try:
            done = subprocess.run([*self.command, *asked], stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=SHOW_SECONDS, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.error("voice-apps-install %s failed: %s", asked[0], exc)
            return {}
        answer = _object(done.stdout)
        if answer.get("ok") is not True and not answer.get("error"):
            log.error("voice-apps-install %s ended with status %s: %s", asked[0], done.returncode,
                      clean_text(done.stderr.decode("utf-8", "replace"))[-300:])
            return {}
        return answer

    def _found(self, asked: str, answer: dict[str, Any]) -> Found | Refusal:
        if answer.get("ok") is True:
            try:
                return Found(**{f.name: answer[f.name] for f in fields(Found) if f.name in answer})
            except TypeError as exc:  # something is missing
                log.error("voice-apps-install %s: %s", asked, exc)
        elif answer.get("error"):
            return Refusal(str(answer.get("code")), str(answer["error"]), str(answer.get("version") or ""))
        return Refusal("internal", NO_INSTALLER.format(what=self.command[-1]))

    # ----- the installation ----------------------------------------------------------

    def _connect(self) -> socket.socket:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(ANSWER_SECONDS)
            sock.connect(SOCKET)
        except OSError:
            sock.close()
            raise
        return sock

    def ask(self, link: str, commit: str, who: str) -> Refusal | None:
        """Ask for the installation of what show() found; None: it started. Its commit goes with it: another version put
        there since is refused."""
        try:
            sock = self._connect()
        except OSError as exc:
            log.error("%s does not answer: %s", SOCKET, exc)
            return Refusal("internal", NO_INSTALLER.format(what="voice-apps-install.socket"))
        try:
            with sock, sock.makefile("rb") as answers:
                sock.sendall(json.dumps({"link": link, "commit": commit, "who": who}).encode() + b"\n")
                answer = _object(answers.readline(MAX_ANSWER))
        except OSError as exc:
            log.error("%s: no answer: %s", SOCKET, exc)
            answer = {}
        if answer.get("ok") is True:
            return None
        return Refusal(str(answer.get("code") or "internal"), str(answer.get("error") or NO_ANSWER))

    # ----- how the last installation went -------------------------------------------------

    def last(self) -> Installation | None:
        """The last installation, running or ended; None when there was none."""
        for _ in range(2):  # read again when nothing runs: it may just have ended
            run = self._state()
            if run is None or run.state in (COMPLETE, FAILED):
                return run
            if self._alive(run):
                return replace(run, state=RUNNING)
        return replace(run, state=INTERRUPTED)

    def _state(self) -> Installation | None:
        try:
            data = _object((self.folder / "state.json").read_bytes())
        except FileNotFoundError:
            return None
        except OSError as exc:
            log.warning("the last installation cannot be read: %s", exc)
            return None
        return Installation.read(data) if data else None

    def _alive(self, run: Installation) -> bool:
        """Whether the process that installs is still there: its number and its start (numbers are used again)."""
        try:
            stat = (self.proc / str(run.pid) / "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        # After the command's name, which may hold spaces and parentheses: the 3rd field and the next ones.
        return stat.rpartition(")")[2].split()[19:20] == [run.pid_started]

    def log_text(self) -> str:
        """The end of the last installation's log."""
        try:
            with (self.folder / "log").open("rb") as file:
                start = max(0, file.seek(0, 2) - LOG_SHOWN)
                file.seek(start)
                text = file.read(LOG_SHOWN).decode("utf-8", "replace")
        except OSError:
            return ""
        if start:
            text = text.partition("\n")[2]  # from a whole line
        return "".join(c for c in text if c in "\n\t" or unicodedata.category(c)[0] != "C")


def _object(data: bytes) -> dict[str, Any]:
    """One JSON object; {} for anything else."""
    try:
        value = json.loads(data)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class SoftwarePages:
    """The Software Upgrades menu (a mixin of AdminViews)."""

    installer: Installer
    upgrades: Upgrades | None  # what the last check found (web/applications.py)

    def _software_page(self, session: Session, status: int = 200, *, link: str = "",
                       refusal: Refusal | None = None) -> Response:
        """The first screen, again with what is wrong: under the link too when it is the link."""
        in_link = refusal is not None and refusal.code in LINK_CODES
        return self.page(
            "voiceapps/form.html", session, status, title=TITLE, topic="software", new=True, save=f"{SOFTWARE_PATH}/check",
            buttons=[cancel(APPLICATIONS_PATH), Button("Next", "next", action="next")],
            messages=[("error", refusal.text)] if refusal is not None else [],
            groups=[Group("Software Location", [Row(LINK, link, refusal.text if in_link else "")])])

    def _found_page(self, session: Session, found: Found) -> Response:
        """The second screen: what is at the link, before anything is installed. What the page shows is what is installed: its
        form holds the link and the commit, and another commit put there since is refused."""
        older = found.change == "older"
        facts = [Fact("Application", f"{found.name} ({found.app})"), Fact("Installed Version", found.installed or "None"),
                 Fact("Upgrade Version", found.version), Fact("Source", found.link), Fact("Release", found.release),
                 Fact("Commit", found.commit, fixed=True)]
        next_one = Button("Back", "back", to=SOFTWARE_PATH) if older else Button("Install", "start", action="install")
        return self.page(
            "voiceapps/form.html", session, title=TITLE, topic="software", messages=[found.status],
            buttons=[cancel(APPLICATIONS_PATH), next_one],
            save="" if older else f"{SOFTWARE_PATH}/install", hidden={"link": found.link, "commit": found.commit},
            groups=[Group("Software to Install", facts),
                    *([] if older else [Group("What Restarts", [Fact(what, text) for what, text in found.restarts])])])

    async def software(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        run = await asyncio.to_thread(self.installer.last)
        return self._redirect(STATUS_PATH) if run is not None and run.running else self._software_page(session)

    async def software_check(self, request: Request) -> Response:
        """“Next”: what is at the link. The page keeps the link and the commit it shows; nothing is kept here."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        # Its token stays good: this form changes nothing, and the browser's Back button sends it again.
        form, refused = await self.read_form(request, session, back=SOFTWARE_PATH, max_fields=4, max_part_size=4096,
                                             max_size=SMALL_BODY, keep_token=True)
        if refused is not None:
            return refused
        typed = forms.read([LINK], form)
        link = typed.values.get(LINK.key, "")
        if not link:
            problem = typed.errors.get(LINK.key) or texts.required(LINK.label)
            return self._software_page(session, 400, link=typed.texts.get(LINK.key, ""), refusal=Refusal("link", problem))
        return await self._what_is_at(session, link)

    async def software_upgrade(self, request: Request) -> Response:
        """A version of Installed Applications: what its repository gives now, which may be newer still."""
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        run = await asyncio.to_thread(self.installer.last)
        if run is not None and run.running:
            return self._redirect(STATUS_PATH)
        found = self.upgrades.found.get(request.query_params.get("app", "")) if self.upgrades is not None else None
        if not isinstance(found, Found):  # another check could not read it since, or Voice Apps restarted
            session.flash.append(("info", CHECK_AGAIN))
            return self._redirect(APPLICATIONS_PATH)
        return await self._what_is_at(session, found.link)

    async def _what_is_at(self, session: Session, link: str) -> Response:
        """The second screen; or the first one again, which says why there is none."""
        found = await self.bounded(None, asyncio.to_thread(self.installer.show, link))
        if found is None:
            return self._software_page(session, 503, link=link, refusal=Refusal("network", GITHUB_SLOW))
        if isinstance(found, Refusal):
            log.info("%s: %s is refused (%s)", session.userid, link, found.code)
            return self._software_page(session, 400 if found.code in LINK_CODES else 503, link=link, refusal=found)
        return self._found_page(session, found)

    async def software_install(self, request: Request) -> Response:
        """“Install”: voice-apps-install starts, and has written that it runs when it answers."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        async with self._asking:  # a second click is answered once the first one has started: its page then follows it
            form, refused = await self.read_form(request, session, back=STATUS_PATH, max_fields=5, max_part_size=4096,
                                                 max_size=SMALL_BODY)
            if refused is not None:
                return refused
            link, commit = (clean_text(str(form.get(name) or ""))[:forms.LONGEST] for name in ("link", "commit"))
            refusal = await asyncio.to_thread(self.installer.ask, link, commit, session.userid)
        if refusal is None:
            log.warning("%s started the installation of %s (commit %s)", session.userid, link, commit)
        elif refusal.code == "busy":
            session.flash.append(("warning", NOT_STARTED))
        else:
            log.warning("%s could not install %s: %s", session.userid, link, refusal.text)
            return self._software_page(session, 400 if refusal.code in LINK_CODES else 503, link=link, refusal=refusal)
        return self._redirect(STATUS_PATH)

    async def software_status(self, request: Request) -> Response:
        """“Installation Status”. While the installation runs, the page reads itself again every few seconds (the kit's
        script; without scripts, the browser loads it again); such a reading does not keep the session alive. During Voice
        Apps' own restart, nobody answers, then the login page does: every session is lost."""
        live = request.query_params.get("live") == "1"
        session, refused = await self._guard(request, post=False, refresh=not live)
        if refused is not None:
            return refused
        run = await asyncio.to_thread(self.installer.last)
        if run is None:
            return self._redirect(SOFTWARE_PATH)
        icon, state = STATES[run.state]
        if run.running:
            mine = run.started_by.casefold() == session.userid.casefold()
            lines = [(icon, FOLLOWED) if mine else ("warning", OTHER_SESSION.format(by=run.started_by or "?"))]
            if run.app == OWN:
                lines.append(("info", OWN_RESTART))
        else:
            lines = [(icon, run.outcome), *(("warning", note) for note in run.notes)]
        before = f" (before: {run.from_version})" if run.from_version else ""
        by = f", by {run.started_by}" if run.started_by else ""
        return self.page(
            "voiceapps/form.html", session, title=STATUS_TITLE, topic="software", messages=lines,
            related=[("applications", "Installed Applications"), *([] if run.running else [("software", "Install/Upgrade")])],
            buttons=[] if run.running else [Button("Finish", "next", to=APPLICATIONS_PATH)],
            live=(LIVE_SECONDS, f"{STATUS_PATH}?live=1") if run.running else None,
            groups=[
                Group(STATUS_TITLE, [
                    Fact("Status", state, icon=icon if icon in ("warning", "error") else ""),
                    Fact("Software", run.software + before), *([Fact("Source", run.source)] if run.source else []),
                    Fact("Started", self.when(run.started_at) + by),
                    *([Fact("Duration", run.duration)] if run.duration else [])]),
                Group("Installation Log", log=await asyncio.to_thread(self.installer.log_text) or "(empty)")])

    async def _installation_of(self, userid: str) -> bool:
        """After a login: whether this user's own installation runs or just ended. An upgrade of Voice Apps logs everybody
        out before its end, and a long one outlives a session: they come back to its page."""
        run = await asyncio.to_thread(self.installer.last)
        return run is not None and run.recent and run.started_by.casefold() == userid.casefold()


__all__ = ["APPLICATIONS_PATH", "RUNNING", "SOFTWARE_PATH", "STATUS_PATH", "UPGRADE_PATH", "Found", "Installation",
           "Installer", "Refusal", "SoftwarePages"]
