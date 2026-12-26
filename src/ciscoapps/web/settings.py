"""The settings pages (System menu): every setting of config.PAGE_SETTINGS.

    GET  /cisco-apps/settings/cucm, POST .../save      “CUCM Settings” (and the AXL password, write-only)
    GET  /cisco-apps/settings/access, POST .../save    “Administrator Access”
    GET  /cisco-apps/settings/general, POST .../save   “General Settings”

“Save” writes only the settings changed on the page, after checking them, and after testing LIVE what needs it: CUCM's
connection settings, password or certificate (as the setup wizard), the administration groups (read in CUCM: refused if
nobody would be an administrator, and whoever saves is warned when they would lose access). A value equal to its default is
not kept in the database: a later version's default applies. “Set to Default” puts the defaults on the page, and saves
nothing. A page saved over settings changed by someone else since it was shown is refused (409) with the current values.

What is saved is in service at once here (State.apply), and within 30 seconds in the applications: nobody is logged out.
Cisco PDM restarts by itself for another publisher.
The password is typed twice, never shown, logged or put in a page: the page says when and by whom it was set, and it is
never sent to another server or for another account than the ones it was typed for.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ciscoapps_client import forms, texts
from ciscoapps_client.forms import Cell, Fact, Grid, Group, Row
from ciscoapps_client.pages import SAVE, SET_TO_DEFAULT, Button
from starlette.requests import Request
from starlette.responses import Response

from ciscoapps import certinfo
from ciscoapps import config as config_mod
from ciscoapps.config import MAX_PEM, RENEWED, Config, ConfigError
from ciscoapps.cucm.admins import APPLICATION, Admin, load_admins
from ciscoapps.store import StoreError
from ciscoapps.web import certs, fields
from ciscoapps.web.cucmcheck import CERT_KNOWN, CucmParams, admin_note, explain, params_of
from ciscoapps.web.fields import CA, FIELDS, PASSWORD

if TYPE_CHECKING:
    from ciscoapps.certinfo import CertInfo
    from ciscoapps.server import State
    from ciscoapps.web.sessions import Session

log = logging.getLogger(__name__)

CUCM_PASSWORD = "cucm_password"  # the secret's name (as server.CUCM_PASSWORD)
SETTINGS_BODY = MAX_PEM + 32 * 1024  # “CUCM Settings”: a pasted chain, as a browser encodes it, and the other fields

# The settings in groups, the same on these pages and in the setup wizard: (the group's name, its settings).
CONNECTION = (
    ("CUCM Publisher Information", ("cucm.publisher", "cucm.axl_version")),
    ("AXL Account Information", ("cucm.api_user",)),  # and its password
    ("CUCM Certificate Information", (CA,)),
)
ACCESS = ("Administrator Information", ("web.admin_groups", "web.admin_users"))
CONNECTION_KEYS = tuple(key for _legend, keys in CONNECTION for key in keys)  # tested live
ACCESS_KEYS = ACCESS[1]

TEST = Button("Test Connection", "test", action="test")
FETCH = Button(fields.FETCH, action="fetch")


@dataclass(frozen=True)
class Page:
    name: str
    path: str
    title: str
    topic: str  # of the online help
    groups: tuple[tuple[str, tuple[str, ...]], ...]
    connection: bool = False  # “CUCM Settings”: the password's fields, “Test Connection”, the certificate's button

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(key for _legend, keys in self.groups for key in keys)


PAGES = {p.name: p for p in (
    Page("cucm", "/settings/cucm", "CUCM Settings", "cucm-settings", CONNECTION, connection=True),
    Page("access", "/settings/access", "Administrator Access", "access",
         (ACCESS, ("Administrator Refresh Settings", ("web.admin_refresh_seconds",)))),
    Page("general", "/settings/general", "General Settings", "general", (("Time Zone Information", ("web.timezone",)),)),
)}
assert sorted(k for p in PAGES.values() for k in p.keys) == sorted(config_mod.PAGE_SETTINGS), "one page per setting"

# What the pages say.
FAILED = "Update failed."
CHANGED = texts.changed_meanwhile("This configuration")  # by whom: a value put back to its default leaves no trace
PASSWORD_AGAIN = ("For another publisher or another account, type the password again: a saved password is never sent to "
                  "another address or for another account.")
PASSWORD_NEEDED = texts.required(PASSWORD.label)
NOT_SET = "The CUCM publisher and the AXL account must stay set."
DATABASE = "The settings could not be saved (database)."
NO_AXL = "CUCM cannot be read now. Try again in a moment."
READ_BUSY = "CUCM is not answering yet: the groups are still being read. Try again in a moment."
NOBODY = "Nobody could log in: no active CUCM account is in these groups or among these accounts."
LOCKOUT = ("With these settings, your account {user} is no longer an administrator: your session ends and you cannot log in "
           "again. Check the list below; to save anyway, click Save again.")
CERT_NOTE = ("Compare the SHA-256 fingerprint of the first line below with the one that Cisco Unified OS Administration > "
             "Security > Certificate Management shows (“tomcat” certificate of {host}). If they are identical, the "
             "certificate is CUCM's; it is the only one that the applications trust. It is now in CUCM Certificate: ")
NOT_SAVED_YET = "nothing is saved until you click Save."


@dataclass
class Saved:
    """The settings as saved now."""

    cfg: Config
    settings: dict[str, Any]  # store.settings()
    info: dict[str, tuple[str, str | None]]  # store.setting_info()
    password_info: tuple[str, str | None] | None  # when and by whom the password was set; None: not set


def load_saved(state: State) -> Saved:
    """The saved settings (in a worker thread: it reads the database)."""
    store = state.store
    settings = store.settings()
    return Saved(config_mod.build(settings), settings, store.setting_info(), store.secret_info(CUCM_PASSWORD))


def renewed_for(cfg: Config, publisher: str, ca_pem: str) -> str:
    """The renewed certificate still trusted with this publisher and certificate: `cfg`'s while neither changes. An
    administrator who sets another one decides anew what is trusted."""
    same = publisher.casefold() == cfg.cucm.publisher.casefold() and ca_pem.split() == cfg.cucm.ca_pem.split()
    return cfg.cucm.renewed_pem if same else ""


def _log_value(key: str, value: Any) -> str:
    if value is None:
        return f"{key} back to its default"
    if key == CA:
        return f"{key} = {value.count('-----BEGIN CERTIFICATE-----')} certificate(s)"
    return f"{key} = {value!r}"


def _digest(page: Page, settings: Mapping[str, Any], password_info: tuple[str, str | None] | None) -> str:
    """The page's settings as they are saved, and when and by whom the password was set."""
    return forms.digest({key: settings.get(key) for key in page.keys}, password_info if page.connection else None)


# ----- what these pages, the setup wizard and the list of the administrators show alike -------------------------------


def admins_can_log_in(count: int) -> str:
    """How many accounts can log in (a test, the setup wizard)."""
    return texts.plural("{n} account can log in.", "{n} accounts can log in.", count).format(n=count)


def set_info(info: tuple[str, str | None] | None, when: Any) -> str:
    """When and by whom the password was set, "" while it is not. `when`: PageKit.when."""
    return "" if info is None else f"set on {when(info[0])}" + (f" by {info[1]}" if info[1] else "")


def group_of(group: tuple[str, tuple[str, ...]], shown: Mapping[str, Any], errors: Mapping[str, str], *,
             parameters: bool = False) -> Group:
    """One group of settings, each with what its field shows, and what is wrong."""
    legend, keys = group
    return Group(legend, [Row(FIELDS[key], shown[key], errors.get(key, "")) for key in keys], parameters=parameters)


def connection_groups(shown: Mapping[str, Any], errors: Mapping[str, str], password: Row, *,
                      certificate_note: str = "", renewed: Sequence[Fact] = ()) -> list[Group]:
    """The connection to CUCM: the publisher; the account and its password; the certificate, and the one renewed since."""
    publisher, account, _certificate = (group_of(group, shown, errors) for group in CONNECTION)
    return [publisher, Group(account.legend, [*account.rows, password]),
            Group(CONNECTION[2][0], [Row(FIELDS[CA], shown[CA], errors.get(CA, ""), button=FETCH, note=certificate_note),
                                     *renewed])]


def certificates_group(host: str, chain: Iterable[CertInfo], when: Any) -> Group:
    """The certificates a server presented, read WITHOUT trusting them (web/certs.py). The order counts: the administrator
    compares the FIRST one, the server's own, the only one that is put in the field. The others are for information."""
    rows = []
    for n, c in enumerate(chain):
        until = Cell(when(c.not_after), icon="warning", more="Expired") if c.expired else when(c.not_after)
        names = f"Names: {', '.join(c.names)}" if c.names else ""
        rows.append([
            "For information, not trusted" if n else "To compare: the server's own certificate, the only one trusted",
            Cell(c.subject + (" (certificate authority)" if c.ca else ""), more=names),
            "Itself (self-signed)" if c.self_signed else c.issuer, when(c.not_before), until, Cell(c.sha256, fixed=True)])
    return Group(f"Certificates Presented by {host} (Not Yet Trusted)", grid=Grid(
        ("Use", "Subject", "Issuer", "Valid From", "Valid To", "SHA-256 Fingerprint"), rows))


ACCOUNT_COLUMNS = (("userid", "User ID"), ("name", "Name"), ("kind", "Account Type"), ("group", "Administrator Through"),
                   ("check", "Password Checked By"))


def account_values(admin: Admin) -> dict[str, Any]:
    """An administrator, as each of ACCOUNT_COLUMNS says it."""
    application = admin.kind == APPLICATION
    return {"userid": admin.userid, "name": "" if application else admin.display_name,
            "kind": "Application User" if application else "End User",
            "group": [*admin.groups, *(["Administrator Accounts"] if admin.named else [])], "check": admin.check}


def account_cells(admin: Admin) -> list[str]:
    return [", ".join(value) if isinstance(value, list) else value for value in account_values(admin).values()]


def accounts_group(admins: Iterable[Admin]) -> Group:
    """Who could log in with the groups and accounts of the page, as just read in CUCM."""
    return Group("Accounts That Will Be Able to Log In", grid=Grid(
        [word for _key, word in ACCOUNT_COLUMNS], [account_cells(a) for a in admins], "No account: nobody could log in."))


class SettingsPages:
    """The System menu's settings (a mixin of AdminViews)."""

    def _page_of(self, request: Request) -> Page:
        return PAGES[request.url.path.split("/")[3]]

    def _renewed_facts(self, saved: Saved) -> list[Fact]:
        """CUCM's new certificate, given by the application that renewed it."""
        found = certinfo.from_pem(saved.cfg.cucm.renewed_pem) if saved.cfg.cucm.renewed_pem else []
        given = saved.info.get(RENEWED)
        who = f", given on {self.when(given[0])}" + (f" by {given[1]}" if given[1] else "") if given else ""
        return [fact for c in found for fact in (
            Fact("Also Trusted", f"CUCM's renewed certificate, valid until {self.when(c.not_after)}{who}"),
            Fact("SHA-256 Fingerprint", c.sha256, fixed=True))]

    def _settings_page(
        self, session: Session, page: Page, saved: Saved, status: int = 200, *, shown: Mapping[str, Any] | None = None,
        errors: Mapping[str, str] | None = None, messages: Iterable[tuple[str, str]] = (), typed: bool = False,
        after: Sequence[Group] = (), confirm_lockout: bool = False, digest: str = "",
    ) -> Response:
        """`shown`: what the fields show, instead of the saved values. `typed`: a password was typed, and is not on this
        page. `after`: more groups, under the settings."""
        errors = errors or {}
        shown = {**fields.as_texts({key: fields.shown(saved.cfg, key) for key in page.keys}), **(shown or {})}
        if page.connection:
            password = Row(PASSWORD, error=errors.get(PASSWORD.key, ""), set_info=set_info(saved.password_info, self.when),
                           note=texts.NOT_KEPT if typed else "")
            groups = connection_groups(shown, errors, password, renewed=self._renewed_facts(saved))
        else:
            groups = [group_of(group, shown, errors, parameters=True) for group in page.groups]
        return self.page(
            "ciscoapps/form.html", session, status, title=page.title, topic=page.topic,
            buttons=[SAVE, TEST if page.connection else SET_TO_DEFAULT],
            related=[*((f"settings_{name}", other.title) for name, other in PAGES.items() if other is not page),
                     ("admins", "Administrators")],
            messages=messages, groups=[*groups, *after], save=f"{page.path}/save",
            # The settings as the page was shown: a save over somebody else's newer ones is refused.
            digest=digest or _digest(page, saved.settings, saved.password_info),
            # Whoever saves was warned that they lose access, and saves anyway.
            hidden={"confirm_lockout": "1"} if confirm_lockout else {})

    async def settings_view(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        return self._settings_page(session, self._page_of(request), await asyncio.to_thread(load_saved, self.state))

    async def settings_save(self, request: Request) -> Response:
        """“Save” (action=save); on “CUCM Settings”, also “Test Connection” (test) and “Use the Certificate Presented by
        CUCM” (fetch); on the others, “Set to Default” (defaults)."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        page = self._page_of(request)
        form, refused = await self.read_form(request, session, back=page.path, max_fields=30,
                                             max_part_size=SETTINGS_BODY, max_size=SETTINGS_BODY)
        if refused is not None:
            return refused
        action = str(form.get("action") or "save")
        if action not in (("test", "fetch") if page.connection else ("defaults",)):
            action = "save"
        saved = await asyncio.to_thread(load_saved, self.state)
        typed = page.connection and bool(form.get(PASSWORD.name))
        if action == "save" and str(form.get("digest") or "") != _digest(page, saved.settings, saved.password_info):
            log.warning("%s saved “%s” over settings changed meanwhile: refused", session.userid, page.title)
            return self._settings_page(session, page, saved, 409, typed=typed, messages=[
                ("error", CHANGED)])

        entered = fields.read(page.keys, form, password=page.connection)
        if entered.absent:
            return self.refusal(request, 400, fields.INCOMPLETE)

        def again(status: int, error: str = "", **more: Any) -> Response:
            """The page with what was typed. `error`: why nothing was saved, or tested."""
            if error:
                failed = error if action != "save" or error.startswith(FAILED) else f"{FAILED} {error}"
                more["messages"] = [("error", failed), *more.get("messages", ())]
            return self._settings_page(session, page, saved, status, digest=str(form.get("digest") or ""),
                                       **{"shown": entered.texts, "typed": typed, **more})

        if action == "defaults":
            suggested = forms.with_defaults((FIELDS[key] for key in page.keys), {})
            return again(200, shown={**entered.texts, **fields.as_texts(suggested)}, messages=[("warning", texts.SUGGESTED)])

        # As they would be stored. In place of a refused one, the saved one: nothing is done with it.
        values = {key: entered.values.get(key, fields.shown(saved.cfg, key)) for key in page.keys}
        if action == "fetch":
            where, host = "cucm.publisher", values["cucm.publisher"]
            if where in entered.errors:
                return again(400, entered.errors[where], errors={where: entered.errors[where]})
            chain, problem = await self._fetch_chain(host)
            if chain is None:
                return again(502, problem)
            said = (("warning", CERT_NOTE.format(host=host) + NOT_SAVED_YET) if chain else
                    ("info", f"{CERT_KNOWN.format(host=host)} Nothing is saved yet."))
            return again(200, shown={**entered.texts, CA: certs.chain_pem(chain).strip() if chain else ""}, messages=[said],
                         after=[certificates_group(host, chain, self.when)] if chain else [])

        if entered.errors:
            said = fields.refused(entered.errors)
            return again(400, said if action == "save" else said.removeprefix(f"{FAILED} "), errors=entered.errors)
        password = entered.values.get(PASSWORD.key, "")
        stored = {key: fields.to_store(key, value) for key, value in values.items()}
        changes = {key: stored[key] for key, value in values.items()
                   if value != fields.shown(saved.cfg, key) or (stored[key] is None and key in saved.settings)}
        if action == "save" and not changes and not password:
            session.flash.append(("info", texts.NO_CHANGE))
            return self._redirect(page.path)

        def merged() -> Config:
            return config_mod.build({k: v for k, v in {**saved.settings, **changes}.items() if v is not None})

        try:
            candidate = merged()
            if candidate.cucm.renewed_pem and not renewed_for(saved.cfg, candidate.cucm.publisher,
                                                              candidate.cucm.ca_pem):
                changes[RENEWED] = None
                candidate = merged()
        except ConfigError as exc:
            key, text = fields.whole_problem(exc)
            return again(400, text, errors={key: text} if key in page.keys else {})
        if not candidate.cucm_set:
            return again(400, NOT_SET)

        admins = None
        notes: list[str] = []
        if page.connection:
            params = params_of(candidate)
            if not password:
                if saved.password_info is not None and params.binding != params_of(saved.cfg).binding:
                    return again(400, PASSWORD_AGAIN, errors={PASSWORD.key: PASSWORD_AGAIN})
                password = await asyncio.to_thread(self.state.store.secret, CUCM_PASSWORD)
                if not password:
                    return again(400, PASSWORD_NEEDED, errors={PASSWORD.key: PASSWORD_NEEDED})
            result = await self._live_check(self._ip(request), params, password, who=session.userid,
                                            groups=candidate.web.admin_groups, users=candidate.web.admin_users)
            del password
            if not result.ok:
                status = 503 if result.busy else 429 if result.detail == "throttled" else 400
                where = {result.field: result.text} if result.field in (*page.keys, PASSWORD.key) else {}
                return again(status, result.text, errors=where)
            admins, notes = result.admins, result.notes
        elif any(k in changes for k in ACCESS_KEYS):
            read = await self._read_admins(session, candidate)
            if isinstance(read, str):
                return again(400 if read != READ_BUSY else 503, read)
            admins, notes = read, [admin_note(n) for n in read.notes]
        if admins is not None:
            shown = {"after": [accounts_group(admins)], "messages": [("warning", note) for note in notes]}
            if not admins:
                return again(400, NOBODY, **shown)
            if action == "test":
                tested = ("info", f"{result.text} {admins_can_log_in(len(admins))} {texts.NOTHING_SAVED}")
                return again(200, **{**shown, "messages": [tested, *shown["messages"]]})
            if not self._still_admin(session, admins) and form.get("confirm_lockout") != "1":
                warned = ("warning", LOCKOUT.format(user=session.userid))
                return again(200, confirm_lockout=True, **{**shown, "messages": [warned, *shown["messages"]]})

        secret = entered.values.get(PASSWORD.key) or None
        written = await asyncio.to_thread(self._write_settings, page, str(form.get("digest") or ""), changes,
                                          {CUCM_PASSWORD: secret} if secret else None, session.userid)
        if written is None:
            return again(500, DATABASE)
        if not written:
            fresh = await asyncio.to_thread(load_saved, self.state)
            return self._settings_page(session, page, fresh, 409, typed=typed, messages=[
                ("error", CHANGED)])
        log.info("%s saved “%s”: %s", session.userid, page.title,
                 "; ".join([*(_log_value(k, v) for k, v in changes.items()),
                            *([f"a new {PASSWORD.label}"] if secret else [])]))
        await self.state.apply(admins)
        session.flash.append(("info", texts.UPDATED))
        return self._redirect(page.path)

    def _write_settings(self, page: Page, shown_digest: str, changes: dict[str, Any], secrets: dict | None,
                        by: str) -> bool | None:
        """Write, unless the page's settings changed since the check (False), in one worker thread right after reading
        them again. None: the database refused."""
        store = self.state.store
        try:
            if _digest(page, store.settings(), store.secret_info(CUCM_PASSWORD)) != shown_digest:
                return False
            store.set_settings(changes, by, secrets)
        except (StoreError, sqlite3.Error) as exc:
            log.error("%s: saving “%s” failed: %s", by, page.title, exc)
            return None
        return True

    @staticmethod
    def _still_admin(session: Session, admins) -> bool:
        return any(a.key == session.userid.casefold() and a.kind == session.kind for a in admins)

    async def _read_admins(self, session: Session, candidate: Config):
        """Who would be an administrator with the candidate's groups and accounts, read now with the AXL account in
        service. The administrators, or what to say instead."""
        clients = self.state.clients
        if clients is None:
            return NO_AXL

        async def read():
            try:
                return await load_admins(clients.axl, candidate.web.admin_groups, candidate.web.admin_users)
            except Exception as exc:  # noqa: BLE001 - said on the page; the job keeps reading the saved groups
                log.warning("%s: reading the administration groups to save failed: %s", session.userid, exc)
                return explain(exc, "admins", params_of(self.state.cfg)).text

        found = await self.bounded(None, read())
        return READ_BUSY if found is None else found


__all__ = ["CucmParams", "PAGES", "SettingsPages", "load_saved", "renewed_for"]
