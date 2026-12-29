"""The setup wizard (/voice-apps/setup): CUCM and who may log in, set from the pages on a new install. Everything is kept
in the database (no file to edit).

    GET  .../setup, POST           step “Code”: the one-time code of "voice-apps setup-code" opens a setup session
    GET  .../setup/cucm, POST      step “CUCM”: publisher, AXL account and password, AXL version, CUCM's certificate
                                   (“Use the Certificate Presented by CUCM”), tested live
    GET  .../setup/admins, POST    step “Administrators”: the groups and accounts, read live in CUCM
    GET  .../setup/finish, POST    “Finish”: everything saved at once and in service, the code used up
    POST .../setup/quit            “Cancel”: leave the wizard (nothing saved)

In setup mode (CUCM not set: nobody can log in yet), every other page sends here. On a configured server the wizard works
too, with a valid code (recovery, when nobody can log in any more, e.g. after the password changed in CUCM): it then
starts from the current values.

A right code opens a setup session: its own cookie (never an administrator's session), with the pages' CSRF and
single-use form tokens. It ends with the wizard, after 30 minutes idle, or as soon as the code stops being valid (an hour,
"voice-apps setup-code" run again). Wrong codes never end it (anyone could otherwise end somebody's wizard): they are
limited per client address, and a code has 80 bits. One wizard at a time: a code typed again replaces the previous
session. The values typed are kept in the session (server side), the password too, never in a page; nothing is saved
before “Finish”.

The pages are built as the others, without a menu: nobody is logged in. The setup session is the `holder` of their messages
and of their forms' tokens (PageKit.page).
"""

from __future__ import annotations

import asyncio
import logging
import math
import sqlite3
from dataclasses import dataclass, field, replace
from typing import Any

from starlette.requests import Request
from starlette.responses import Response
from voiceapps_client import texts
from voiceapps_client.forms import Fact, Field, Group, Row
from voiceapps_client.pages import Button
from voiceapps_client.web import SMALL_BODY

from voiceapps import config as config_mod
from voiceapps.config import RENEWED, ConfigError
from voiceapps.cucm.admins import Accounts
from voiceapps.store import StoreError
from voiceapps.web import certs, fields
from voiceapps.web.cucmcheck import CERT_KNOWN, CucmParams, params_of
from voiceapps.web.fields import CA, FIELDS, PASSWORD
from voiceapps.web.sessions import QUIET_SECONDS, Session
from voiceapps.web.settings import (
    ACCESS,
    ACCESS_KEYS,
    CERT_NOTE,
    CONNECTION,
    CUCM_PASSWORD,
    DATABASE,
    NOBODY,
    PASSWORD_AGAIN,
    SETTINGS_BODY,
    TEST,
    Saved,
    accounts_group,
    admins_can_log_in,
    certificates_group,
    connection_groups,
    group_of,
    load_saved,
    renewed_for,
    set_info,
)
from voiceapps.web.settings import CONNECTION_KEYS as CUCM_KEYS

log = logging.getLogger(__name__)

SETUP_COOKIE = "__Host-voice-apps-setup"
SETUP_PATH = "/setup"
CODE_MAX = 64  # a code as typed (19 characters, with its dashes)
CODE_FAILURES = 3  # wrong codes from one client address, then QUIET_SECONDS of waiting
TITLE = "Voice Apps Setup"
STEPS = ("Code", "CUCM", "Administrators", "Finish")
CODE = Field("code", "Setup Code", required=True, size=24, longest=CODE_MAX,
             note="It is shown when Voice Apps is installed, and by this command on the server: sudo -u voice-apps voice-apps "
                  f"setup-code. A code works for one hour; only the last one printed works. After {CODE_FAILURES} wrong codes, wait "
                  f"{QUIET_SECONDS // 60} minutes.")

NEXT = Button("Next", "next", action="next", default=True)
READ = Button("Read from CUCM", "test", action="read")
CANCEL = Button("Cancel", "cancel", post=f"{SETUP_PATH}/quit")  # its own form: it ends the setup session

# What the wizard says.
NOT_LINKED = ("This server is not linked to CUCM yet: nobody can log in. This setup sets the connection to CUCM (tested) and "
              "the administrators (read from CUCM), once for all the applications of this server. Everything is saved at the "
              "end.")
ALREADY = ("This server is already set up. With a code, this setup sets it again when nobody can log in any more (for example "
           "after the password of the AXL account was changed in CUCM); it starts from the current settings. Otherwise, click "
           "Cancel and log in: the settings are in the System menu.")
CODE_REFUSED = ("This code is not (or no longer) valid. A code works for an hour, until the end of the setup; only "
                "the last one printed works. For a new code, on the server: sudo -u voice-apps voice-apps setup-code")
CODE_BUSY = "A check is already in progress. Try again in a few seconds."
SETUP_ENDED = ("The setup session has ended (30 minutes without activity, code expired or replaced, or setup "
               "finished): nothing was saved. Type a valid code to start again.")
CUCM_FIRST = "First test the connection to CUCM (step “CUCM”)."
ACCESS_FIRST = "First choose the administrators (step “Administrators”)."
NOT_KEPT = "Nothing was kept."
PASSWORD_MISSING = "Type the password of the AXL account in CUCM."
CERT_USED = "Test Connection and Next use it."  # after CERT_NOTE
ROLES = "A CUCM application user. The roles it needs are in docs/setup.md, in the repository of Voice Apps."
TO_FINISH = "Nothing is saved yet. Finish saves everything and puts it in service."
WHO = "These CUCM accounts will log in to the applications of this server. Read from CUCM shows who they are."
DONE = "The settings are saved and in service."


def code_throttled(minutes: int) -> str:
    """The code page, when this address typed too many wrong codes."""
    return texts.plural("Too many wrong codes from this address: try again in {minutes} minute.",
                        "Too many wrong codes from this address: try again in {minutes} minutes.",
                        minutes).format(minutes=minutes)


@dataclass
class Wizard:
    """One setup session's values, kept server side until “Finish”."""

    session_id: str
    ip: str
    code: str = field(repr=False)  # the code that opened it (checked again on every page); never shown or logged
    start: dict[str, Any] = field(default_factory=dict)  # the values it started from (the database now)
    cucm: dict[str, Any] | None = None  # CUCM_KEYS, tested live
    version: str = ""  # CUCM's, read by the test
    # A password typed in the wizard: never shown, logged or put in a page. Only ever sent to
    # the account and host it was typed for (password_for: CucmParams.binding).
    password: str | None = field(default=None, repr=False)
    password_for: tuple | None = None
    access: dict[str, Any] | None = None  # ACCESS_KEYS, read live: someone can log in
    admins: Accounts | None = None
    notes: list[str] = field(default_factory=list)

    def values(self, keys: tuple[str, ...], step: dict[str, Any] | None) -> dict[str, Any]:
        return {k: (step or self.start)[k] for k in keys}


class SetupPages:
    """The setup wizard (a mixin of AdminViews)."""

    # ----- the setup session -------------------------------------------------------

    def _setup_session(self, request: Request) -> tuple[Session | None, Wizard | None]:
        session = self.setup_sessions.get(request.cookies.get(SETUP_COOKIE))
        wizard = self._wizard
        if session is None or wizard is None or wizard.session_id != session.id:
            return None, None
        return session, wizard

    def _end_setup(self, response: Response | None = None) -> None:
        wizard, self._wizard = self._wizard, None
        if wizard is not None:
            self.setup_sessions.end(wizard.session_id)
        if response is not None:
            response.delete_cookie(SETUP_COOKIE, path="/", secure=True, httponly=True, samesite="strict")

    async def _setup_guard(self, request: Request, *, post: bool) -> tuple[Session | None, Wizard | None,
                                                                            Response | None]:
        """The setup session, or the response to send instead (the code page)."""
        if not self._https(request):
            return None, None, self._refuse(403, "HTTPS only.")
        session, wizard = self._setup_session(request)
        if session is None:
            ended = SETUP_COOKIE in request.cookies
            response = self._redirect(SETUP_PATH + ("?ended=1" if ended else ""))
            if ended:
                response.delete_cookie(SETUP_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
            return None, None, response
        if post and not self._same_origin(request):
            log.warning("setup: refused a form from another site (Origin %r)", request.headers.get("origin"))
            return None, None, self._say_no(request, 403, "Form refused (wrong origin).")
        # The code that opened this session, still valid? (Not merely some code: one replaced by
        # "voice-apps setup-code" ends the session. Checking it never counts as a try.)
        if not await asyncio.to_thread(self.state.store.check_setup_code, wizard.code):
            log.warning("setup: the setup session from %s ended: its code is no longer valid", wizard.ip)
            response = self._redirect(SETUP_PATH + "?ended=1")
            self._end_setup(response)
            return None, None, response
        return session, wizard, None

    def _setup_page(self, session: Session | None, step: int, status: int = 200, **more: Any) -> Response:
        """A page of the wizard (`step`: from 1; 0: after the end): no user, no menu, the setup session's tokens."""
        title = f"{TITLE} - Step {step} of {len(STEPS)}: {STEPS[step - 1]}" if step else TITLE
        return self.page("voiceapps/form.html", None, status, holder=session, title=title, new=True, **more)

    async def _saved(self) -> Saved:
        return await asyncio.to_thread(load_saved, self.state)

    def _next_step(self, wizard: Wizard) -> str:
        if wizard.cucm is None:
            return "/setup/cucm"
        if wizard.access is None:
            return "/setup/admins"
        return "/setup/finish"

    # ----- step “Code” ----------------------------------------------------------------

    def _code_page(self, messages: list[tuple[str, str]], status: int = 200) -> Response:
        """Its form has no token: nobody has a session yet, the code is the proof."""
        first = self.state.setup_mode
        return self._setup_page(
            None, 1, status, save=SETUP_PATH, messages=messages,
            buttons=[*([] if first else [Button("Cancel", "cancel", to="/about")]), NEXT],
            groups=[Group("Setup Code Information", [Row(CODE)], text=[NOT_LINKED if first else ALREADY])])

    async def setup_code(self, request: Request) -> Response:
        """The one-time code (store.check_setup_code) opens a setup session. Wrong codes are
        limited per client address, and answered no earlier than a refused login would be."""
        if not self._https(request):
            return self._refuse(403, "HTTPS only.")
        if request.method != "POST":  # GET, or HEAD (a monitoring check)
            session, wizard = self._setup_session(request)
            if session is not None:
                return self._redirect(self._next_step(wizard))
            return self._code_page([("warning", SETUP_ENDED)] if request.query_params.get("ended") == "1" else [])
        if not self._same_origin(request):
            return self._say_no(request, 403, "Form refused (wrong origin).")
        arrived = self.setup_throttle.now()
        form = await request.form(max_files=0, max_fields=3, max_part_size=1024)
        typed = str(form.get("code") or "")[:CODE_MAX]
        ip = self._ip(request)
        key = f"setup code from {ip}"

        def again(status: int, error: str) -> Response:  # the code is never shown again
            return self._code_page([("error", error)], status)

        wait = self.setup_throttle.wait(key, ip, limit=CODE_FAILURES)
        if wait > 0:
            log.warning("setup: a code from %s refused without checking it: too many wrong codes", ip)
            await self._pad(arrived)
            return again(429, code_throttled(math.ceil(wait / 60)))
        if not typed.strip():
            return again(400, texts.required(CODE.label))
        if self.setup_throttle.busy(ip):
            await self._pad(arrived)
            return again(429, CODE_BUSY)
        self.setup_throttle.start(ip)
        try:
            right = await asyncio.to_thread(self.state.store.check_setup_code, typed)
        finally:
            self.setup_throttle.finish(ip)
        if not right:
            self.setup_throttle.failed(key, ip)
            log.warning("setup: a wrong, expired or used setup code from %s", ip)
            await self._pad(arrived)
            return again(401, CODE_REFUSED)
        self.setup_throttle.succeeded(key)
        saved = await self._saved()
        start = {k: fields.shown(saved.cfg, k) for k in (*CUCM_KEYS, *ACCESS_KEYS)}
        start["cucm.publisher"] = start["cucm.publisher"] or self.state.publisher
        self._end_setup()  # one wizard at a time: a code typed again replaces the previous session
        session = self.setup_sessions.create(f"setup ({ip})", "Installation", "setup")
        self._wizard = Wizard(session.id, ip, typed, start)
        log.warning("setup: the setup wizard was opened from %s with the setup code%s", ip,
                    "" if self.state.setup_mode else " (on a configured service: recovery)")
        response = self._redirect("/setup/cucm")
        response.set_cookie(SETUP_COOKIE, session.id, path="/", secure=True, httponly=True, samesite="strict")
        return response

    async def setup_quit(self, request: Request) -> Response:
        """“Cancel”: the setup session ends, nothing is saved."""
        session, wizard, refused = await self._setup_guard(request, post=True)
        if refused is not None:
            return refused
        form, refused = await self.read_form(request, session, back=SETUP_PATH, max_fields=3, max_part_size=4096,
                                             max_size=SMALL_BODY)
        if refused is not None:
            return refused
        log.info("setup: the wizard from %s was left (nothing saved)", wizard.ip)
        response = self._redirect(SETUP_PATH)
        self._end_setup(response)
        return response

    # ----- step “CUCM” ----------------------------------------------------------------

    def _cucm_page(self, session: Session, wizard: Wizard, status: int = 200, *, values: dict[str, Any], saved: Saved,
                   errors: dict[str, str] | None = None, messages: list[tuple[str, str]] | None = None, typed: bool = False,
                   after: list[Group] | None = None) -> Response:
        """`values`: what the fields hold, a refused one as typed. A password is never put back in the page: the one typed
        is kept server side, for the account and the address it was typed for only."""
        errors = errors or {}
        params = self._wizard_params(saved, values)
        kept = bool(wizard.password and wizard.password_for == params.binding)
        password = Row(
            PASSWORD, error=errors.get(PASSWORD.key, ""), note=texts.NOT_KEPT if typed and not kept else "",
            set_info="typed earlier in this setup for this account and this publisher" if kept else
                     set_info(saved.password_info, self.when) if self._stored_usable(saved, params) else "")
        if messages is None:
            messages = [("info", f"Connection tested (CUCM {wizard.version}).")] if wizard.cucm is not None else []
        publisher, account, certificate = connection_groups(
            values, errors, password, certificate_note="Empty: the system's authorities.")
        return self._setup_page(
            session, 2, status, buttons=[CANCEL, TEST, NEXT], messages=messages, save="/setup/cucm",
            groups=[publisher, replace(account, text=[ROLES]), certificate, *(after or [])])

    @staticmethod
    def _wizard_params(saved: Saved, values: dict[str, Any]) -> CucmParams:
        publisher, ca_pem = str(values["cucm.publisher"]), str(values[CA] or "")
        return CucmParams(publisher, str(values["cucm.api_user"]), str(values["cucm.axl_version"]), ca_pem,
                          renewed_for(saved.cfg, publisher, ca_pem))

    @staticmethod
    def _stored_usable(saved: Saved, params: CucmParams) -> bool:
        """The password already set is used only for the account and host it belongs to: those of the current settings."""
        return (saved.password_info is not None and saved.cfg.cucm_set
                and params_of(saved.cfg).binding == params.binding)

    async def _wizard_password(self, wizard: Wizard, saved: Saved, params: CucmParams) -> str | None:
        """The password for a test of `params`: the one typed in the wizard for them, else the
        one already set for them. None: it must be typed."""
        if wizard.password and wizard.password_for == params.binding:
            return wizard.password
        if self._stored_usable(saved, params):
            return await asyncio.to_thread(self.state.store.secret, CUCM_PASSWORD)
        return None

    async def setup_cucm(self, request: Request) -> Response:
        """Step “CUCM”: tested live (getCCMVersion) by “Test Connection” and “Next”; a failed
        test keeps nothing and says why. “Use the Certificate Presented by CUCM” reads the chain
        CUCM presents (not trusted) and puts it in the field, for the admin to compare its
        fingerprint with CUCM's."""
        session, wizard, refused = await self._setup_guard(request, post=request.method == "POST")
        if refused is not None:
            return refused
        saved = await self._saved()
        if request.method != "POST":  # GET, or HEAD (a monitoring check)
            return self._cucm_page(session, wizard, values=wizard.values(CUCM_KEYS, wizard.cucm), saved=saved)
        form, refused = await self.read_form(request, session, back="/setup/cucm", max_fields=12,
                                             max_part_size=SETTINGS_BODY, max_size=SETTINGS_BODY)
        if refused is not None:
            return refused
        action = str(form.get("action") or "next")
        entered = fields.read(CUCM_KEYS, form, password=True)
        if entered.absent:
            return self.refusal(request, 400, fields.INCOMPLETE)
        errors = entered.errors
        values = {key: entered.values.get(key, entered.texts.get(key, "")) for key in CUCM_KEYS}
        typed = entered.values.get(PASSWORD.key, "")  # the same in both fields, else refused before any test
        params = self._wizard_params(saved, values)

        def again(status: int, error: str = "", **more: Any) -> Response:
            if error:
                more["messages"] = [("error", error)]
            return self._cucm_page(session, wizard, status, saved=saved, **{
                "values": values, "typed": bool(form.get(PASSWORD.name)), **more})

        if typed and "cucm.publisher" not in errors and "cucm.api_user" not in errors:
            if typed != wizard.password:  # a new password: the next steps need a live test with it again
                wizard.cucm, wizard.access, wizard.admins, wizard.notes = None, None, None, []
            # Kept for this account and host only (e.g. across “Use the Certificate Presented by CUCM”).
            wizard.password, wizard.password_for = typed, params.binding
        if action == "fetch":
            where, host = "cucm.publisher", values["cucm.publisher"]
            wrong = {key: errors[key] for key in (where, PASSWORD.key) if key in errors}
            if where in errors:
                return again(400, errors[where], errors=wrong)
            chain, problem = await self._fetch_chain(host)
            if chain is None:
                return again(502, problem, errors=wrong)
            said = CERT_NOTE.format(host=host) + CERT_USED if chain else CERT_KNOWN.format(host=host)
            return again(200, values={**values, CA: certs.chain_pem(chain).strip() if chain else ""},
                         messages=[("warning" if chain else "info", said)], errors=wrong,
                         after=[certificates_group(host, chain, self.when)] if chain else [])
        if errors:
            return again(400, f"{fields.refused(errors).removeprefix('Update failed. ')} {NOT_KEPT}", errors=errors)
        password = typed or await self._wizard_password(wizard, saved, params)
        if not password:
            missing = PASSWORD_AGAIN if saved.password_info is not None and saved.cfg.cucm_set else PASSWORD_MISSING
            return again(400, missing, errors={PASSWORD.key: missing})
        result = await self._live_check(wizard.ip, params, password, who=session.userid)
        del password
        if not result.ok:
            if result.refused and wizard.password_for == params.binding:
                wizard.password = wizard.password_for = None  # refused: not tried again
            if not result.busy:  # what the page shows is what was tested: the next steps wait for a test that works
                wizard.cucm, wizard.access, wizard.admins, wizard.notes = None, None, None, []
            status = 503 if result.busy else 429 if result.detail == "throttled" else 400
            return again(status, f"{result.text} {NOT_KEPT}", errors={result.field: result.text} if result.field else {},
                         typed=False)
        if wizard.cucm != values:  # another CUCM or account: who is an admin is read again
            wizard.access, wizard.admins, wizard.notes = None, None, []
        wizard.cucm, wizard.version = values, result.version or ""
        if action == "test":
            return again(200, messages=[("info", result.text)])
        session.flash.append(("info", result.text))
        return self._redirect("/setup/admins")

    # ----- step “Administrators” ---------------------------------------------------------

    async def setup_admins(self, request: Request) -> Response:
        """Step “Administrators”: the admin groups and accounts, read live in CUCM with the
        tested account; refused when nobody could log in. “Read from CUCM” shows who could."""
        session, wizard, refused = await self._setup_guard(request, post=request.method == "POST")
        if refused is not None:
            return refused
        if wizard.cucm is None:
            session.flash.append(("warning", CUCM_FIRST))
            return self._redirect("/setup/cucm")

        def page(status: int = 200, error: str = "", *, shown: dict[str, Any] | None = None,
                 errors: dict[str, str] | None = None) -> Response:
            """The groups and accounts, and who can log in with them once they were read with success."""
            shown = shown or fields.as_texts(wizard.values(ACCESS_KEYS, wizard.access))
            group = group_of(ACCESS, shown, errors or {})
            return self._setup_page(
                session, 3, status, save="/setup/admins",
                buttons=[CANCEL, Button("Back", "back", to="/setup/cucm"), READ, NEXT],
                messages=[*([("error", error)] if error else []), *(("warning", note) for note in wizard.notes)],
                groups=[Group(group.legend, group.rows, text=[WHO]),
                        *([accounts_group(wizard.admins)] if wizard.access is not None and wizard.admins else [])])

        if request.method != "POST":  # GET, or HEAD (a monitoring check)
            return page()
        form, refused = await self.read_form(request, session, back="/setup/admins", max_fields=6,
                                             max_part_size=SMALL_BODY, max_size=SMALL_BODY)
        if refused is not None:
            return refused
        action = str(form.get("action") or "next")
        entered = fields.read(ACCESS_KEYS, form)
        if entered.absent:
            return self.refusal(request, 400, fields.INCOMPLETE)
        errors, values = entered.errors, entered.values
        if not errors and not values["web.admin_groups"] and not values["web.admin_users"]:
            errors["web.admin_groups"] = fields.NOBODY_CHOSEN
        if errors:
            return page(400, f"{fields.refused(errors).removeprefix('Update failed. ')} {NOT_KEPT}", shown=entered.texts,
                        errors=errors)
        saved = await self._saved()
        params = self._wizard_params(saved, wizard.cucm)
        password = await self._wizard_password(wizard, saved, params)
        if not password:  # tested a moment ago: its password must be typed again (e.g. refused since)
            wizard.cucm = None
            session.flash.append(("warning", PASSWORD_MISSING))
            return self._redirect("/setup/cucm")
        result = await self._live_check(wizard.ip, params, password, who=session.userid,
                                        groups=tuple(values["web.admin_groups"]), users=tuple(values["web.admin_users"]))
        del password
        if not result.ok:
            if not result.busy:  # the next steps wait for groups read with success
                wizard.access, wizard.admins, wizard.notes = None, None, []
            status = 503 if result.busy else 429 if result.detail == "throttled" else 400
            return page(status, f"{result.text} {NOT_KEPT}", shown=entered.texts)
        admins, notes = result.admins, result.notes
        if not admins:
            wizard.access, wizard.admins, wizard.notes = None, None, notes
            refused = page(400, f"{NOBODY} {NOT_KEPT}", shown=entered.texts, errors={"web.admin_groups": NOBODY})
            wizard.notes = []
            return refused
        wizard.access, wizard.admins, wizard.notes = values, admins, notes
        log.info("setup: %d administrator(s) from %s: %s", len(admins), wizard.ip, ", ".join(a.userid for a in admins))
        session.flash.append(("info", admins_can_log_in(len(admins))))
        return page() if action == "read" else self._redirect("/setup/finish")

    # ----- “Finish” ----------------------------------------------------------------------------

    async def setup_finish(self, request: Request) -> Response:
        """“Finish”: every value of the wizard (and the password typed, if one was) saved in one transaction and put in
        service, the code used up, the setup session ended."""
        session, wizard, refused = await self._setup_guard(request, post=request.method == "POST")
        if refused is not None:
            return refused
        if wizard.cucm is None or wizard.access is None:
            session.flash.append(("warning", CUCM_FIRST if wizard.cucm is None else ACCESS_FIRST))
            return self._redirect(self._next_step(wizard))
        saved = await self._saved()
        params = self._wizard_params(saved, wizard.cucm)
        typed = bool(wizard.password and wizard.password_for == params.binding)

        def page(status: int = 200, error: str = "") -> Response:
            """Everything the wizard holds, before it is saved."""
            count = params.ca_pem.count("-----BEGIN CERTIFICATE-----")
            text = {**{key: str(value) for key, value in wizard.cucm.items()},
                    **{key: ", ".join(value) or "None" for key, value in wizard.access.items()},
                    CA: texts.plural("{n} certificate pasted", "{n} certificates pasted", count).format(n=count) if count else
                        "the system's certificate authorities"}
            text["cucm.publisher"] += f" (CUCM {wizard.version})" if wizard.version else ""
            groups = [(legend, [Fact(FIELDS[key].label, text[key]) for key in keys]) for legend, keys in (*CONNECTION, ACCESS)]
            groups[1][1].append(Fact(PASSWORD.label, "Typed during the setup" if typed else "The one already set"))
            return self._setup_page(
                session, 4, status, save="/setup/finish",
                buttons=[CANCEL, Button("Back", "back", to="/setup/admins"), Button("Finish", "next", action="finish")],
                messages=[("error", error) if error else ("warning", TO_FINISH), *(("warning", n) for n in wizard.notes)],
                groups=[*(Group(legend, facts) for legend, facts in groups), accounts_group(wizard.admins)])

        if request.method != "POST":  # GET, or HEAD (a monitoring check)
            return page()
        form, refused = await self.read_form(request, session, back="/setup/finish", max_fields=4, max_part_size=4096,
                                             max_size=SMALL_BODY)
        if refused is not None:
            return refused
        # A default is not kept. An empty certificate: unset. The renewed one: kept with an unchanged publisher and
        # certificate only.
        chosen = {**wizard.cucm, **wizard.access}
        values = {**{key: fields.to_store(key, value) for key, value in chosen.items()},
                  CA: params.ca_pem or None, RENEWED: params.renewed_pem or None}
        try:
            config_mod.build({k: v for k, v in {**saved.settings, **values}.items() if v is not None})
        except ConfigError as exc:
            return page(400, f"{fields.whole_problem(exc)[1]} {texts.NOTHING_SAVED}")
        password = await self._wizard_password(wizard, saved, params)
        if not password:
            wizard.cucm = None
            session.flash.append(("warning", PASSWORD_MISSING))
            return self._redirect("/setup/cucm")
        secrets = {CUCM_PASSWORD: password} if typed else None
        del password
        store = self.state.store
        try:
            await asyncio.to_thread(store.set_settings, values, f"setup ({wizard.ip})", secrets)
        except (StoreError, sqlite3.Error) as exc:
            log.error("setup: saving the settings from %s failed: %s", wizard.ip, exc)
            return page(500, f"{DATABASE} Click Finish again.")
        try:
            await asyncio.to_thread(store.use_setup_code)
        except sqlite3.Error as exc:  # saved: the code expires within the hour anyway
            log.error("setup: the setup code could not be used up: %s", exc)
        log.warning("setup finished from %s: CUCM %s (account %s%s), administration groups %s, accounts %s", wizard.ip,
                    chosen["cucm.publisher"], chosen["cucm.api_user"], ", new password" if typed else "",
                    chosen["web.admin_groups"], chosen["web.admin_users"])
        names = ", ".join(name for key in ACCESS_KEYS for name in wizard.access[key])
        await self.state.apply(wizard.admins)
        response = self._setup_page(
            None, 0, messages=[("info", DONE)], buttons=[Button("Log In", "next", to="/about")],
            groups=[Group("Setup Complete", text=[
                f"You can now log in with a CUCM account of the chosen groups ({names}).",
                ("The applications of this server are installed in Voice Apps Administration: Software Upgrades > "
                 "Install/Upgrade."),
                "To change these settings later: System > CUCM Settings, and System > Administrator Access."])])
        self._end_setup(response)
        return response
