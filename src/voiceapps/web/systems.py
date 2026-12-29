"""System > Connected Systems: the Home Assistant servers and the other devices asked over HTTP, set once for all the
applications.

    GET  /voice-apps/systems                    Find and List Connected Systems
    POST /voice-apps/systems/delete             its button Delete Selected: the question, then the deletion
    GET  /voice-apps/systems/new                Add New: the choice of the kind; then, with ?kind=..., a new system
    POST /voice-apps/systems/save               its buttons Save and Test Connection
    GET  /voice-apps/systems/<id>               Connected System Configuration
    POST /voice-apps/systems/<id>/save          its buttons Save and Test Connection
    GET, POST /voice-apps/systems/<id>/delete   the question, then the deletion

The systems go to the applications whose product file says connected_systems = true, with their passwords and tokens
(private.py). Voice Apps itself asks a system only for “Test Connection”: how they are is for the applications to say.

A password or a token is never sent back to a page, which says only when it was set and by whom. The one that is kept never
follows a change of the address, nor a certificate that is no longer checked: it is then typed again (must_type_again).
"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import uuid
from collections.abc import Iterable
from dataclasses import replace
from ipaddress import IPv4Address, IPv6Address
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx
from starlette.requests import Request
from starlette.responses import Response
from voiceapps_client import forms, lists, texts
from voiceapps_client.forms import Cell, Fact, Field, Grid, Group, Row, Typed
from voiceapps_client.lists import Column, ListRow
from voiceapps_client.pages import SAVE, Button, add_new, delete, list_buttons
from voiceapps_client.systems import AUTHS, HEADER_RE, HOME_ASSISTANT, KINDS, System, SystemClient, SystemProblem

from voiceapps.clean import clean_text
from voiceapps.store import SavedSystem, StoreError
from voiceapps.web.settings import set_info

if TYPE_CHECKING:
    from voiceapps.server import State
    from voiceapps.web.sessions import Session

log = logging.getLogger(__name__)

SYSTEMS_PATH = "/systems"
LIST_TITLE, TITLE = "Find and List Connected Systems", "Connected System Configuration"
BACK = [("systems", "Back To Find/List")]
DELETE = Button("Delete", "delete")  # of the two questions
TEST = Button("Test Connection", "test", action="test")
TEST_SECONDS = 10  # a page waits for it, and Apache for the page

AGAIN = ("For another address, another authentication, or a certificate that is not checked, type the password or the token "
         "again: the one that is kept is never sent elsewhere.")
CHANGED = texts.changed_meanwhile("This connected system")
INCOMPLETE = "The form is not complete: open the page again."
DATABASE = "The database refused the change."
NOT_GIVEN = "No application of this server uses the connected systems yet"

NAME = Field("name", "Name", required=True, longest=50,
             help="The name of this system on the pages of the applications. When it is changed, what they do with this "
                  "system stays the same.")
KIND = Field("kind", "Kind", "choice", tuple(KINDS.items()), required=True,
             help="Home Assistant: a Home Assistant server. HTTP: any other device or server that takes requests over HTTP: a "
                  "relay, a plug, a gate, a program of yours. It cannot be changed afterwards.")
ADDRESS = Field("address", "Address", required=True,
                help="http:// or https://, then the name or the IP address, and the port if there is one: "
                     "http://homeassistant.example.net:8123. Nothing after it: a path is set in the applications. With http://, "
                     "the password or the token crosses the network as it is.")
AUTH = Field("auth", "Authentication", "choice", tuple(AUTHS.items()),
             help="How the device knows who asks. User and Password: HTTP Basic. Token: the header “Authorization: Bearer”. "
                  "Header: a header of its own, often X-Api-Key.")
USER = Field("user", "User or Header Name", size=30,
             help="The user, for User and Password. The name of the header, for Header. Else nothing.")
TOKEN = Field("token", "Access Token", "password", required=True, longest=2000, confirm=False,
              help="A long-lived access token: in Home Assistant, click your name, then Security, and create one at the end of "
                   "the page. Make it as a user kept for this use, without administrator rights: whoever holds the token can do "
                   "what this user can. It is never shown again: leave the field empty to keep it.")
SECRET = Field("token", "Password, Token or Header Value", "password", longest=2000, confirm=False,
               help="What goes with the authentication. It is never shown again: leave the field empty to keep it.")
CHECK = Field("check", "Check the Certificate", "bool", after="(https only)",
              help="The certificate must be signed by an authority that this server knows, for the name or the address above. "
                   "Without the check mark, any certificate is accepted: another machine of the network could then answer in the "
                   "place of this one, and take its password or its token. Only for a device whose certificate nobody signed.")

COLUMNS = (Column("name", "Name"), Column("kind", "Kind"), Column("address", "Address"), Column("changed", "Last Modified"))
_HOST = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?(\.[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?)*\.?")
_OF_HTTP = {"host", "content-length", "transfer-encoding", "connection", "upgrade", "te", "trailer"}  # not for a secret


def clean_address(text: str) -> str:
    """The address of a system as it is kept: http(s)://host[:port]. Raises ValueError: what it must be, a sentence."""
    try:
        parts = urlsplit(text.strip())
        host, port = parts.hostname or "", parts.port
        if ":" in host:
            host = f"[{IPv6Address(host)}]" if "%" not in host else ""
        elif host and not host.strip("0123456789."):
            IPv4Address(host)  # 192.0.2.300 is no name
        if host and not httpx.URL(f"http://{host}").host:  # it raises, too, for a name "xn--..." that is none
            host = ""
    except (ValueError, httpx.InvalidURL):
        parts, host, port = urlsplit(""), "", None
    if parts.scheme not in ("http", "https") or not (host.startswith("[") or _HOST.fullmatch(host)) or port == 0:
        raise ValueError("It begins with http:// or https://, then the name or the IP address of the system, and its port if it "
                         "has one: http://192.0.2.40:8123")
    if "@" in parts.netloc:
        raise ValueError("The user and the password go in the fields below, not in the address.")
    if parts.path not in ("", "/") or parts.query or parts.fragment or text.rstrip().endswith(("?", "#")):
        raise ValueError("It ends after the name of the system and its port: a path is set in the applications.")
    usual = {"http": 80, "https": 443}[parts.scheme]
    return f"{parts.scheme}://{host}" + (f":{port}" if port not in (None, usual) else "")


def must_type_again(saved: System, wanted: System) -> bool:
    """Would the secret that is kept go somewhere else than where it was typed for?"""
    return (saved.address != wanted.address or saved.auth != wanted.auth
            or saved.check_certificate and not wanted.check_certificate)


def secret_field(system: System) -> Field:
    return TOKEN if system.kind == HOME_ASSISTANT else SECRET


def fields_of(system: System) -> tuple[Field, ...]:
    """Of its form."""
    return (NAME, ADDRESS, TOKEN, CHECK) if system.kind == HOME_ASSISTANT else (NAME, ADDRESS, AUTH, USER, SECRET, CHECK)


def why_not(f: Field, value: Any) -> str | None:
    """What is wrong with one value: a sentence."""
    if f is ADDRESS:
        try:
            clean_address(value)
        except ValueError as exc:
            return str(exc)
    if f.kind == "password" and (value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        return "It has control characters, or spaces at its ends."
    return None


async def try_system(client: SystemClient, system: System) -> tuple[bool, str]:
    """“Test Connection”: (does it answer, a sentence). It only reads."""
    name, assistant = f"“{system.name}”" if system.name else "the system", system.kind == HOME_ASSISTANT
    works = f"Connection to {name} successful"
    try:
        answer = await client.ask(system, "GET", "/api/config" if assistant else "/", limit=TEST_SECONDS)
    except SystemProblem as problem:
        # A device may have nothing at the address alone, or send elsewhere on itself: it answers all the same. 400 is what a
        # port of HTTPS answers to http://.
        there = problem.status in range(300, 400) and problem.elsewhere == system.address
        if assistant or not (there or problem.status in range(400, 500) and problem.status not in (400, 401, 403)):
            return False, str(problem)
        said = f"{works}: it answers."
    else:
        if assistant:
            try:
                version = answer.json()["version"]
            except (ValueError, TypeError, KeyError):
                version = None
            if not isinstance(version, str):
                return False, f"{name[0].upper()}{name[1:]} answers, but not as Home Assistant does: check its address and its port."
            return True, f"{works}: Home Assistant {clean_text(version)[:30]} accepts the token."
        said = f"{works}: it answers."
    if system.auth != "none":
        said += " The address alone does not tell whether the password or the token is right."
    return True, said


class SystemPages:
    """Connected Systems (a mixin of AdminViews)."""

    state: State
    system_client = SystemClient  # the tests replace it

    def set_up_systems(self) -> None:
        self._systems_changing = asyncio.Lock()  # what a page saves is checked against what is saved then

    def _given_to(self) -> list[str]:
        """The applications that get the systems, by their names."""
        return [p.name for p in self.state.installed.products() if p.connected_systems]

    def _what_stops(self, it: str) -> list[tuple[str, str]]:
        """Beside the question before a deletion. `it`: "it" or "them"."""
        given = self._given_to()
        return [("warning", f"What uses {it} in these applications will stop working: {', '.join(given)}.")] if given else []

    async def _saved_system(self, id: str) -> SavedSystem | None:
        return next((s for s in await asyncio.to_thread(self.state.store.systems) if s.system.id == id), None)

    def _changed_on(self, saved: SavedSystem) -> str:
        at, by = saved.changed
        return self.when(at) + (f" by {by}" if by else "")

    # ----- Find and List -----------------------------------------------------------------------------

    async def systems(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        listing = lists.listing(request.query_params, session.lists, "systems", path=SYSTEMS_PATH, columns=COLUMNS,
                                search=("name", "address"))
        shown = listing.show(await asyncio.to_thread(self.state.store.systems), {
            "name": lambda s: s.system.name, "kind": lambda s: KINDS[s.system.kind], "address": lambda s: s.system.address,
            "changed": lambda s: s.changed[0]})
        rows = [ListRow([Cell(s.system.name, to=f"{SYSTEMS_PATH}/{s.system.id}"), KINDS[s.system.kind], s.system.address,
                         self._changed_on(s)], key=s.system.id) for s in shown]
        return self.page("voiceapps/findlist.html", session, title=LIST_TITLE, topic="systems", listing=listing, rows=rows,
                         name="Connected System", object="Connected System", empty="No connected system.",
                         selected=f"{SYSTEMS_PATH}/delete",
                         buttons=list_buttons(listing, add=f"{SYSTEMS_PATH}/new", select=True), messages=listing.result)

    async def systems_delete(self, request: Request) -> Response:
        """Delete Selected: the question; then its button."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        form, refused = await self.read_form(request, session, back=SYSTEMS_PATH)
        if refused is not None:
            return refused
        ticked = lists.selected(form)
        if not ticked:
            session.flash.append(("error", texts.none_selected("Connected Systems")))
            return self._redirect(SYSTEMS_PATH)
        saved = {s.system.id: s.system for s in await asyncio.to_thread(self.state.store.systems)}
        found = [saved[id] for id in ticked if id in saved]
        gone = [("error", texts.gone(id)) for id in ticked if id not in saved]
        if form.get("action") == "yes" or not found:  # the button of the question
            deleted = await self._delete_systems(session, found) if found else 0
            if deleted:
                session.flash.append(("info", texts.records_deleted(deleted)))
            session.flash += [("error", f"{texts.records_deleted(0)}. {DATABASE}")] if deleted is None else gone
            return self._redirect(SYSTEMS_PATH)
        return self.question(
            session, title="Delete Connected Systems", question=texts.delete_several("Connected Systems"), button=DELETE,
            path=f"{SYSTEMS_PATH}/delete", back=SYSTEMS_PATH, topic="systems", related=BACK,
            messages=[*self._what_stops("them"), *gone], hidden={"selected": [s.id for s in found]},
            groups=[Group("Connected Systems to Delete", grid=Grid(
                ("Name", "Kind", "Address"), [(s.name, KINDS[s.kind], s.address) for s in found]))])

    # ----- one system --------------------------------------------------------------------------------

    def _system_page(self, session: Session, system: System, saved: SavedSystem | None, status: int = 200, *,
                     typed: Typed | None = None, wanted: System | None = None, messages: Iterable[tuple[str, str]] = (),
                     digest: str = "") -> Response:
        """The page of a system, or of a new one (`saved` is None). `typed`: a form that is shown again, and `wanted` the
        system that it makes."""
        shown = {NAME.key: system.name, ADDRESS.key: system.address, AUTH.key: system.auth, USER.key: system.user,
                 CHECK.key: forms.as_text(CHECK, system.check_certificate)}
        errors: dict[str, str] = {}
        if typed is not None:
            shown, errors = {**shown, **typed.texts}, typed.errors
        secret = secret_field(system)

        def row(f: Field) -> Row:
            if f is not secret:
                return Row(f, shown[f.key], errors.get(f.key, ""))
            goes = saved is not None and not (wanted is not None and must_type_again(saved.system, wanted))
            return Row(f, "", errors.get(f.key, ""), set_info(saved.secret_info if goes else None, self.when),
                       note=texts.NOT_KEPT.replace("password", "password or the token") if typed is not None and
                       typed.values.get(f.key) else "")

        facts: list[Row | Fact] = [row(NAME), Fact("Kind", KINDS[system.kind])]
        if saved is not None:
            facts.append(Fact("Given To", ", ".join(self._given_to()) or NOT_GIVEN))
            path = f"{SYSTEMS_PATH}/{system.id}"
            more: dict[str, Any] = {"save": f"{path}/save", "digest": digest or forms.digest(saved), "buttons": [
                SAVE, delete(f"{path}/delete"), TEST, add_new(f"{SYSTEMS_PATH}/new")]}
        else:
            more = {"new": True, "save": f"{SYSTEMS_PATH}/save", "hidden": {"kind": system.kind}, "buttons": [SAVE, TEST]}
        return self.page("voiceapps/form.html", session, status, title=TITLE, topic="systems", related=BACK, messages=messages,
                         groups=[Group("Connected System Information", facts),
                                 Group("Connection", [row(f) for f in fields_of(system) if f is not NAME])], **more)

    def _missing_system(self, session: Session, id: object) -> Response:
        return self.missing(session, title=TITLE, key=id, topic="systems", related=BACK)

    async def system_view(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        saved = await self._saved_system(id)
        return self._system_page(session, saved.system, saved) if saved else self._missing_system(session, id)

    async def system_new(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        kind = request.query_params.get("kind")
        if kind in KINDS:
            return self._system_page(session, self._blank(kind), None)
        return self.page("voiceapps/form.html", session, title="Add a New Connected System", topic="systems", related=BACK,
                         buttons=[Button("Next", "next", action="next")], save=f"{SYSTEMS_PATH}/new", method="get",
                         groups=[Group("Connected System Information", [Row(KIND, HOME_ASSISTANT)])])

    @staticmethod
    def _blank(kind: str) -> System:
        return System("", "", kind, "http://", "token" if kind == HOME_ASSISTANT else "none")

    # ----- Save, Test Connection ---------------------------------------------------------------------

    async def system_save(self, request: Request) -> Response:
        """“Save” (action=save) and “Test Connection” (test), which saves nothing."""
        id = request.path_params.get("id", "")
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        form, refused = await self.read_form(request, session, back=f"{SYSTEMS_PATH}/{id}" if id else SYSTEMS_PATH)
        if refused is not None:
            return refused
        if form.get("action") == TEST.action:
            return await self._test_system(request, session, form, id)
        async with self._systems_changing:
            return await self._save_system(request, session, form, id)

    async def _before(self, form: Any, id: str) -> tuple[System | None, SavedSystem | None]:
        """What a form changes: (the system, as it is saved); a new one: (nothing yet of this kind, None)."""
        if id:
            saved = await self._saved_system(id)
            return (saved.system, saved) if saved else (None, None)
        kind = form.get("kind")
        return self._blank(kind) if kind in KINDS else None, None

    async def _typed_system(self, before: System, saved: SavedSystem | None, form: Any) -> tuple[System, Typed]:
        """(the system as it is typed, the form with what is wrong in it). Its secret is the one typed, or "" to keep the one
        that is kept."""
        secret = secret_field(before)
        typed = forms.read(fields_of(before), form, kept=[secret.key], check=why_not)
        got, errors = typed.values, typed.errors
        address = clean_address(got[ADDRESS.key]) if ADDRESS.key in got else before.address
        auth, user = got.get(AUTH.key, before.auth), got.get(USER.key, before.user)
        # Over http there is no certificate: it is to be checked, for the day when the address becomes https.
        check = got.get(CHECK.key, True) or not address.startswith("https:")
        wanted = replace(before, name=got.get(NAME.key, ""), address=address, auth=auth,
                         user=user if auth in ("password", "header") else "", check_certificate=check,
                         secret=got.get(secret.key, "") if auth != "none" else "")
        if any(s.system.id != before.id and s.system.name.casefold() == wanted.name.casefold()
               for s in await asyncio.to_thread(self.state.store.systems)):
            errors[NAME.key] = texts.not_unique(NAME.label)
        if auth == "none" and got.get(secret.key):
            errors[AUTH.key] = texts.not_valid(AUTH.label, "Choose how this device takes the password or the token typed below.")
        if auth in ("password", "header") and not user:
            errors.setdefault(USER.key, texts.required(USER.label))
        elif auth == "header" and (not HEADER_RE.fullmatch(user) or user.lower() in _OF_HTTP):
            errors[USER.key] = texts.not_valid(USER.label, "The name of a header has letters, digits and - only: X-Api-Key.")
        elif auth == "password" and ":" in user:
            errors[USER.key] = texts.not_valid(USER.label, "The name of a user cannot have a “:”.")
        if auth != "none" and got.get(secret.key) == "":
            if saved is None or saved.secret_info is None:
                errors[secret.key] = texts.required(secret.label)
            elif ADDRESS.key not in errors and must_type_again(before, wanted):
                errors[secret.key] = AGAIN
        return wanted, typed

    async def _test_system(self, request: Request, session: Session, form: Any, id: str) -> Response:
        """With what is typed: nothing is saved."""
        before, saved = await self._before(form, id)
        if before is None:
            return self._missing_system(session, id)
        wanted, typed = await self._typed_system(before, saved, form)
        if typed.absent:
            return self.refusal(request, 400, INCOMPLETE)
        typed.errors.pop(NAME.key, None)  # a name is not needed to ask
        digest = str(form.get("digest") or "")
        if typed.errors:
            why = forms.refused(typed.errors, fields_of(before)).removeprefix("Update failed. ")
            return self._system_page(session, before, saved, 400, typed=typed, wanted=wanted, digest=digest, messages=[("error", why)])
        asked = wanted
        if wanted.auth != "none" and not wanted.secret:
            # Read again with its address: it may have been changed since `saved` was read.
            kept = next((s for s in await asyncio.to_thread(self.state.store.systems_given) if s.id == id), None)
            if kept is None or must_type_again(kept, wanted):
                return self._system_page(session, before, saved, 409, typed=typed, wanted=wanted, digest=digest, messages=[("error", CHANGED)])
            asked = replace(wanted, secret=kept.secret)
        ok, said = await try_system(self.system_client(), asked)
        log.info("%s tested the connected system %s (%s): %s", session.userid, wanted.name, wanted.address, said)
        if wanted != before:
            said = f"{said} {texts.NOTHING_SAVED}"
        return self._system_page(session, before, saved, typed=typed, wanted=wanted, digest=digest,
                                 messages=[("info" if ok else "error", said)])

    async def _save_system(self, request: Request, session: Session, form: Any, id: str) -> Response:
        before, saved = await self._before(form, id)
        if before is None:
            return self._missing_system(session, id)
        if saved is not None and form.get("digest") != forms.digest(saved):
            log.warning("%s saved the connected system %s over a newer one: refused", session.userid, before.name)
            return self._system_page(session, before, saved, 409, messages=[("error", CHANGED)])
        wanted, typed = await self._typed_system(before, saved, form)
        if typed.absent:
            return self.refusal(request, 400, INCOMPLETE)
        failed = "Update failed." if saved else "Add failed."
        if typed.errors:
            return self._system_page(session, before, saved, 400, typed=typed, wanted=wanted, messages=[
                ("error", forms.refused(typed.errors, fields_of(before), new=saved is None))])
        if saved is not None and wanted == before:  # its secret is not in `before`: one that is typed is a change
            session.flash.append(("info", texts.NO_CHANGE))
            return self._redirect(f"{SYSTEMS_PATH}/{id}")
        wanted = wanted if id else replace(wanted, id=str(uuid.uuid4()))
        try:
            await asyncio.to_thread(self.state.store.save_system, wanted, session.userid,
                                    new_secret=bool(wanted.secret) or wanted.auth == "none")
        except (StoreError, sqlite3.Error) as exc:
            log.error("%s: saving the connected system %s failed: %s", session.userid, wanted.name, exc)
            return self._system_page(session, before, saved, 500, typed=typed, wanted=wanted, messages=[("error", f"{failed} {DATABASE}")])
        log.info("%s %s the connected system %s (%s)%s", session.userid, "changed" if id else "added", wanted.name,
                 wanted.address, ", with a new password or token" if wanted.secret else "")
        session.flash.append(("info", texts.UPDATED if id else texts.ADDED))
        return self._redirect(f"{SYSTEMS_PATH}/{wanted.id}")

    # ----- Delete ------------------------------------------------------------------------------------

    async def system_ask_delete(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        id = request.path_params["id"]
        saved = await self._saved_system(id)
        if saved is None:
            return self._missing_system(session, id)
        path = f"{SYSTEMS_PATH}/{id}"
        return self.question(session, title="Delete Connected System", question=texts.delete_one("Connected System"),
                             button=DELETE, path=f"{path}/delete", back=path, topic="systems", related=BACK,
                             messages=self._what_stops("it"), legend="Connected System Information",
                             facts=[Fact("Name", saved.system.name), Fact("Address", saved.system.address)])

    async def system_delete(self, request: Request) -> Response:
        id = request.path_params["id"]
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        _form, refused = await self.read_form(request, session, back=SYSTEMS_PATH)
        if refused is not None:
            return refused
        saved = await self._saved_system(id)
        if saved is None:
            return self._missing_system(session, id)
        deleted = await self._delete_systems(session, [saved.system])
        session.flash.append(("error", f"Delete failed. {DATABASE}") if deleted is None else ("info", texts.DELETED))
        return self._redirect(SYSTEMS_PATH)

    async def _delete_systems(self, session: Session, systems: list[System]) -> int | None:
        """Returns how many were deleted; None: the database refused."""
        names = ", ".join(s.name for s in systems)
        try:
            async with self._systems_changing:
                deleted = await asyncio.to_thread(self.state.store.delete_systems, [s.id for s in systems])
        except (StoreError, sqlite3.Error) as exc:
            log.error("%s: deleting the connected system(s) %s failed: %s", session.userid, names, exc)
            return None
        log.info("%s deleted the connected system(s) %s", session.userid, names)
        return deleted


SYSTEM_FIELDS = {"information": (NAME, KIND), "connection": (ADDRESS, TOKEN, AUTH, USER, replace(SECRET, key="secret"), CHECK)}
"""The fields, for the online help. Two of them have the same name in their two forms, not in the help."""
