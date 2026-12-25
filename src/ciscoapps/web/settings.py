"""The settings pages (System menu): every setting of config.PAGE_SETTINGS.

    GET  /cisco-apps/settings/cucm, POST .../save      “CUCM Settings” (and the AXL password, write-only)
    GET  /cisco-apps/settings/access, POST .../save    “Administrator Access”
    GET  /cisco-apps/settings/general, POST .../save   “General Settings”

Each field shows its value and where it comes from: “database” (set on these pages) or “default”. “Save” writes only the
settings changed on the page (“Revert to the Default Value” unsets one), after checking them, and after testing LIVE what
needs it: CUCM's connection settings, password or certificate (as the setup wizard), the administration groups (read in
CUCM: refused if nobody would be an administrator, and whoever saves is warned when they would lose access). A page saved
over settings changed by someone else since it was shown is refused (409) with the current values.

What is saved is in service at once here (State.apply), and within 30 seconds in the applications: nobody is logged out.
Cisco PDM restarts by itself for another publisher.
The password is never shown, logged or put in a page: the page says when and by whom it was set, and it is never sent to
another server or for another account than the ones it was typed for.
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from starlette.requests import Request
from starlette.responses import Response

from ciscoapps import certinfo
from ciscoapps import config as config_mod
from ciscoapps.config import MAX_PEM, RENEWED, Config, ConfigError
from ciscoapps.cucm.admins import load_admins
from ciscoapps.plural import plural
from ciscoapps.store import StoreError
from ciscoapps.web import certs, fields
from ciscoapps.web.cucmcheck import CERT_KNOWN, CucmParams, admin_note, explain, params_of
from ciscoapps.web.fields import FIELDS
from ciscoapps.web.status import UPDATE, succeeded

if TYPE_CHECKING:
    from ciscoapps.certinfo import CertInfo
    from ciscoapps.server import State
    from ciscoapps.web.sessions import Session

log = logging.getLogger(__name__)

CUCM_PASSWORD = "cucm_password"  # the secret's name (as server.CUCM_PASSWORD)
PASSWORD_LABEL = "AXL Account Password"
SETTINGS_BODY = MAX_PEM + 16 * 1024  # “CUCM Settings”: a pasted certificate chain and the other fields
CONNECTION_KEYS = ("cucm.publisher", "cucm.api_user", "cucm.axl_version", "cucm.ca_pem")  # tested live
ACCESS_KEYS = ("web.admin_groups", "web.admin_users")


@dataclass(frozen=True)
class Page:
    name: str
    path: str
    title: str
    legend: str
    keys: tuple[str, ...]
    connection: bool = False  # “CUCM Settings”: the password's field, “Test Connection”, the certificate's button


PAGES = {p.name: p for p in (
    Page("cucm", "/settings/cucm", "CUCM Settings", "CUCM Connection", CONNECTION_KEYS, connection=True),
    Page("access", "/settings/access", "Administrator Access", "Administrator Access",
         (*ACCESS_KEYS, "web.admin_refresh_seconds")),
    Page("general", "/settings/general", "General Settings", "General Settings", ("web.timezone",)),
)}
assert sorted(k for p in PAGES.values() for k in p.keys) == sorted(config_mod.PAGE_SETTINGS), "one page per setting"

# What the pages say.
NOTHING_CHANGED = "Nothing changed."  # after CUCM's "Update successful" (web/status.py)
NOT_SAVED = "Nothing was saved."
CHANGED_MEANWHILE = ("These settings were changed meanwhile by {by}: nothing was saved. The page shows their "
                     "current values: make your changes again, then “Save”.")
IN_SERVICE = "In service here now, and within 30 seconds in every application of this server."
PASSWORD_SAVED = f"New {PASSWORD_LABEL} saved (it will never be shown)."
PASSWORD_AGAIN = ("For another publisher or another account, type the password again: a saved password is never sent to "
                  "another address or for another account.")
PASSWORD_NEEDED = "No password is set for the AXL account: type it."
PASSWORD_NOT_KEPT = "The password typed was not kept (it is never shown again): type it again."
NO_AXL = "CUCM cannot be read now: nothing was saved. Try again in a moment."
NOBODY = ("Nobody could log in: no active CUCM account is in these groups or among these accounts. Nothing was "
          "saved.")
LOCKOUT = ("Warning: with these settings, your account {user} is no longer an administrator: your session ends and you "
           "cannot log in again. Check the list below; to save anyway, click “Save” again.")
READ_BUSY = "CUCM is not answering yet: the groups are still being read, but nothing was saved. Try again."
CERT_NOTE = ("Compare the SHA-256 fingerprint of the first line below with the one Cisco Unified OS Administration "
             "> Security > Certificate Management shows (“tomcat” certificate of {host}) before saving: if they "
             "are identical, the certificate is CUCM's; it is the only one the applications trust. It is now in “CUCM "
             "Certificate” (not saved yet).")
CONNECTION_NOTE = ("A change is tested in CUCM before being saved (AXL and the list of administrators): nothing is saved "
                   "if it does not work.")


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
    same = publisher.casefold() == cfg.cucm.publisher.casefold() and ca_pem == cfg.cucm.ca_pem
    return cfg.cucm.renewed_pem if same else ""


def _log_value(key: str, value: Any) -> str:
    if value is None:
        return f"{key} back to its default"
    if key == "cucm.ca_pem":
        return f"{key} = {value.count('-----BEGIN CERTIFICATE-----')} certificate(s)" if value else f"{key} = (none)"
    return f"{key} = {value!r}"


def _changed_by(page: Page, saved: Saved) -> str:
    """Who last set one of the page's settings (or the password): who changed them meanwhile."""
    changed = [saved.info[k] for k in page.keys if k in saved.info]
    if page.connection and saved.password_info is not None:
        changed.append(saved.password_info)
    by = max(changed)[1] if changed else None  # (set_at, set_by): the latest
    return by or "another administrator"


def admins_can_log_in(count: int) -> str:
    """How many accounts can log in (a save, the setup wizard)."""
    return plural("{count} account can log in.", "{count} accounts can log in.", count).format(count=count)


class SettingsPages:
    """The System menu's settings (a mixin of AdminViews)."""

    def _page_of(self, request: Request) -> Page:
        return PAGES[request.url.path.split("/")[3]]

    @staticmethod
    def _digest(page: Page, saved: Saved) -> str:
        return fields.digest(saved.settings, page.keys, saved.password_info if page.connection else None)

    @staticmethod
    def _rows(page: Page, saved: Saved, values: dict[str, Any], reverts: set[str]) -> list[dict]:
        default = Config()
        return [{
            "field": FIELDS[key],
            "text": fields.as_text(FIELDS[key], values.get(key, fields.shown(saved.cfg, key))),
            "origin": saved.cfg.origins.get(key, "default"),
            "info": saved.info.get(key),
            "default_text": fields.as_text(FIELDS[key], fields.shown(default, key)),
            "revert": key in reverts,
        } for key in page.keys]

    def _settings_page(
        self, session: Session, page: Page, saved: Saved, status: int = 200, *, values: dict[str, Any] | None = None,
        errors: dict[str, str] | None = None, error: str | None = None, typed: bool = False,
        reverts: set[str] | None = None, chain: list[CertInfo] | None = None, cert_host: str = "", admins=None,
        notes=(), confirm_lockout: bool = False, digest: str | None = None,
    ) -> Response:
        renewed = saved.cfg.cucm.renewed_pem if page.connection else ""
        return self._render(
            "settings.html",
            session,
            status,
            title=page.title,
            page=page,
            pages=PAGES,
            rows=self._rows(page, saved, values or {}, reverts or set()),
            errors=errors or {},
            error=error,
            typed=typed,
            typed_note=PASSWORD_NOT_KEPT,
            password_label=PASSWORD_LABEL,
            password_info=saved.password_info,
            connection_note=CONNECTION_NOTE if page.connection else "",
            renewed=certinfo.from_pem(renewed) if renewed else [],
            renewed_info=saved.info.get(RENEWED),
            digest=digest or self._digest(page, saved),
            chain=chain or [],
            cert_host=cert_host,
            admins=list(admins) if admins is not None else None,
            notes=list(notes),
            confirm_lockout=confirm_lockout,
            api_user=saved.cfg.cucm.api_user.casefold(),
        )

    async def settings_view(self, request: Request) -> Response:
        session, refused = await self._guard(request, post=False)
        if refused is not None:
            return refused
        return self._settings_page(session, self._page_of(request), await asyncio.to_thread(load_saved, self.state))

    async def settings_save(self, request: Request) -> Response:
        """“Save” (action=save); on “CUCM Settings”, also “Test Connection” (test) and “Use the Certificate Presented by
        CUCM” (fetch)."""
        session, refused = await self._guard(request, post=True)
        if refused is not None:
            return refused
        page = self._page_of(request)
        form, refused = await self._form(request, session, max_fields=30, back=page.path, max_part_size=MAX_PEM + 1024)
        if refused is not None:
            return refused
        action = str(form.get("action") or "save")
        if not page.connection or action not in ("test", "fetch"):
            action = "save"
        saved = await asyncio.to_thread(load_saved, self.state)
        typed = str(form.get("password") or "") if page.connection else ""
        reverts = {k for k in form.getlist("revert") if k in page.keys and saved.cfg.origins.get(k) == "database"}
        if action == "save" and str(form.get("digest") or "") != self._digest(page, saved):
            log.warning("%s saved “%s” over settings changed meanwhile: refused", session.userid, page.title)
            return self._settings_page(session, page, saved, 409, typed=bool(typed),
                                       error=CHANGED_MEANWHILE.format(by=_changed_by(page, saved)))

        # What was typed, as it would be stored; the fields the form does not have keep their value.
        values: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for key in page.keys:
            spec = FIELDS[key]
            raw = form.get(spec.name)
            if raw is None or key in reverts:
                values[key] = fields.shown(saved.cfg, key)
                continue
            try:
                values[key] = fields.parse(spec, str(raw))
            except fields.FieldProblem as problem:
                errors[key] = problem.message
                values[key] = fields.parse_lenient(spec, str(raw))

        def again(status: int, **context) -> Response:
            context = {"values": values, "errors": errors, "typed": bool(typed), "reverts": reverts, **context}
            return self._settings_page(session, page, saved, status, digest=str(form.get("digest") or ""), **context)

        if action == "fetch":
            where = "cucm.publisher"
            host = values[where]
            if where in errors or fields.problems({where: host}):
                return again(400, errors={where: FIELDS[where].error})
            chain, problem = await self._fetch_chain(host)
            if chain is None:
                return again(502, error=problem)
            values["cucm.ca_pem"] = certs.chain_pem(chain).strip() if chain else ""
            session.flash.append(("warning", CERT_NOTE.format(host=host)) if chain else
                                 ("info", CERT_KNOWN.format(host=host) + " Not saved yet."))
            return again(200, chain=chain, cert_host=host, errors={})

        changes = {k: v for k, v in values.items() if k not in reverts and k not in errors
                   and v != fields.shown(saved.cfg, k)}
        errors.update(fields.problems(changes))
        changes.update(dict.fromkeys(reverts))
        if errors:
            return again(400, error=fields.refused(len(errors)) + " " + NOT_SAVED)
        if action == "save" and not changes and not typed:
            succeeded(session.flash, UPDATE, NOTHING_CHANGED, kind="info")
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
            return again(400, errors={key: text} if key in page.keys else {}, error=text + " " + NOT_SAVED)
        if not candidate.cucm_set:
            return again(400, error="The CUCM publisher and the AXL account must stay set. " + NOT_SAVED)

        admins = None
        notes: list[str] = []
        if page.connection:
            params = params_of(candidate)
            password = typed
            if not password:
                if saved.password_info is not None and params.binding != params_of(saved.cfg).binding:
                    return again(400, errors={"password": PASSWORD_AGAIN}, error=PASSWORD_AGAIN + " " + NOT_SAVED)
                password = await asyncio.to_thread(self.state.store.secret, CUCM_PASSWORD)
                if not password:
                    return again(400, errors={"password": PASSWORD_NEEDED}, error=PASSWORD_NEEDED + " " + NOT_SAVED)
            result = await self._live_check(self._ip(request), params, password, who=session.userid,
                                            groups=candidate.web.admin_groups, users=candidate.web.admin_users)
            del password
            if not result.ok:
                status = 503 if result.busy else 429 if result.detail == "throttled" else 400
                where = {result.field: result.text} if result.field in (*page.keys, "password") else {}
                return again(status, errors=where, error=result.text + " " + NOT_SAVED)
            admins, notes = result.admins, result.notes
        elif any(k in changes for k in ACCESS_KEYS):
            read = await self._read_admins(session, candidate)
            if isinstance(read, str):
                return again(400 if read != READ_BUSY else 503, error=read)
            admins, notes = read, [admin_note(n) for n in read.notes]
        if admins is not None:
            if not admins:
                return again(400, error=NOBODY, admins=admins, notes=notes)
            if action == "test":
                session.flash.append(("ok", f"{result.text} {admins_can_log_in(len(admins))} {NOT_SAVED}"))
                return again(200, admins=admins, notes=notes, errors={})
            if not self._still_admin(session, admins) and form.get("confirm_lockout") != "1":
                return again(200, error=LOCKOUT.format(user=session.userid), admins=admins, notes=notes,
                             confirm_lockout=True)

        written = await asyncio.to_thread(self._write_settings, page, str(form.get("digest") or ""), changes,
                                          {CUCM_PASSWORD: typed} if typed else None, session.userid)
        if written is None:
            return again(500, error="The settings could not be saved (database). " + NOT_SAVED)
        if not written:
            fresh = await asyncio.to_thread(load_saved, self.state)
            return self._settings_page(session, page, fresh, 409, typed=bool(typed),
                                       error=CHANGED_MEANWHILE.format(by=_changed_by(page, fresh)))
        log.info("%s saved “%s”: %s", session.userid, page.title,
                 "; ".join([*(_log_value(k, v) for k, v in changes.items()),
                            *([f"a new {PASSWORD_LABEL}"] if typed else [])]))
        await self.state.apply(admins)
        succeeded(session.flash, UPDATE, IN_SERVICE)
        if typed:
            session.flash.append(("ok", PASSWORD_SAVED))
        if admins is not None:
            session.flash.append(("info", admins_can_log_in(len(admins))))
        return self._redirect(page.path)

    def _write_settings(self, page: Page, shown_digest: str, changes: dict[str, Any], secrets: dict | None,
                        by: str) -> bool | None:
        """Write, unless the page's settings changed since the check (False), in one worker thread right after reading
        them again. None: the database refused."""
        store = self.state.store
        try:
            current = fields.digest(store.settings(), page.keys,
                                    store.secret_info(CUCM_PASSWORD) if page.connection else None)
            if current != shown_digest:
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
                return explain(exc, "admins", params_of(self.state.cfg)).text + " " + NOT_SAVED

        found = await self._bounded(read())
        return READ_BUSY if found is None else found


__all__ = ["CucmParams", "PAGES", "SettingsPages", "load_saved", "renewed_for"]
