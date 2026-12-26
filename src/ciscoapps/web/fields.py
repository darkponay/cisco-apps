"""The settings the pages set (config.PAGE_SETTINGS), as the pages show and read them.

Each setting has a label, a kind of field, what the page says when a value is refused, and three conversions that agree
with each other:
    shown(cfg, key)      the value a Config holds, as stored in the database (JSON)
    as_text(field, v)    that value as the form shows it
    parse(field, text)   what was typed, as it would be stored (FieldProblem if it cannot be)
so that parse(as_text(shown(...))) gives the same value back: a setting left alone is never seen as changed. check()
then validates a value as config.py does, with the page's own message.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ciscoapps import config as config_mod
from ciscoapps.config import Config, ConfigError
from ciscoapps.cucm import soap
from ciscoapps.cucm.admins import MAX_NAME, MAX_REFRESH_SECONDS, name_problem
from ciscoapps.plural import plural

AXL_VERSION_RE = re.compile(r"^[0-9]{1,2}\.[0-9]{1,2}$")
TEXT_MAX = 255
LIST_MAX = 100  # names in one list
MAX_PEM_SHOWN = 2 * config_mod.MAX_PEM


def refused(count: int) -> str:
    """What a page says when `count` values are refused."""
    return plural("{count} value to correct (marked under the fields).",
                  "{count} values to correct (marked under the fields).", count).format(count=count)


class FieldProblem(Exception):
    """A value typed on a page cannot be used: `message` says why."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key
        self.message = message


@dataclass(frozen=True)
class Field:
    key: str  # "section.name", as config.PAGE_SETTINGS
    label: str
    kind: str  # "text", "int", "lines" (one name per line) or "pem"
    note: str  # under the field: what it is
    error: str  # when a value is refused
    required: bool = False
    size: int = 40
    placeholder: str = ""

    @property
    def name(self) -> str:
        """The form field's name ("cucm.publisher" -> "cucm-publisher")."""
        return self.key.replace(".", "-").replace("_", "-")


LIST_RULE = (f"One name per line ({MAX_NAME} characters at most), without quotation marks, backslashes or control "
             "characters.")

FIELDS: dict[str, Field] = {f.key: f for f in (
    Field("cucm.publisher", "CUCM Publisher", "text",
          "The publisher's name (FQDN), as written in its Tomcat certificate, or its IP address. The applications send "
          "their AXL requests there (port 8443).",
          "Type the publisher's name (FQDN) or IP address, without https://, port or path.",
          required=True, placeholder="cucm-pub.example.net"),
    Field("cucm.api_user", "AXL Account", "text",
          "The CUCM application user of this server's applications (see the documentation, “CUCM setup”).",
          f"Type the user ID of a CUCM application user ({MAX_NAME} characters at most, without quotation marks, "
          "backslashes, “:” or control characters).",
          required=True, size=30, placeholder="cisco-apps-api"),
    Field("cucm.axl_version", "AXL Version", "text",
          "The AXL schema version: CUCM's (15.0 for CUCM 15) or an older one.",
          "The AXL version is written like 15.0 or 14.0.", required=True, size=6, placeholder="15.0"),
    Field("cucm.ca_pem", "CUCM Certificate", "pem",
          "CUCM's Tomcat certificate (self-signed), or the one of the authority that signed it, in PEM format. "
          "Empty: the system's authorities.",
          "Paste one or more certificates in PEM format (-----BEGIN CERTIFICATE----- … -----END CERTIFICATE-----)."),
    Field("web.admin_groups", "Administration Groups", "lines",
          "The CUCM access control groups whose members (application or end users) administer the applications: one per "
          "line.", LIST_RULE),
    Field("web.admin_users", "Administrator Accounts", "lines",
          "CUCM accounts that administer the applications whatever their groups: one per line.", LIST_RULE),
    Field("web.admin_refresh_seconds", "Administrator Refresh (seconds)", "int",
          f"The interval between two readings of the administrators in CUCM (30 to {MAX_REFRESH_SECONDS}).",
          f"A number of seconds from 30 to {MAX_REFRESH_SECONDS}.", required=True, size=6),
    Field("web.timezone", "Time Zone", "text",
          "The time zone of the times the applications show, for example Europe/Paris. Empty: the server's.",
          "An IANA time zone like Europe/Paris, or nothing.", size=30, placeholder="Europe/Paris"),
)}
assert set(FIELDS) == set(config_mod.PAGE_SETTINGS), "every page setting has a field"


def shown(cfg: Config, key: str) -> Any:
    """The value `cfg` holds for this setting, as the database would keep it."""
    section, name = key.split(".", 1)
    value = getattr(getattr(cfg, section), name)
    return list(value) if isinstance(value, tuple) else value


def as_text(field: Field, value: Any) -> str:
    """A stored value as its form field shows it."""
    if field.kind == "lines":
        return "\n".join(str(v) for v in value or ())
    return "" if value is None else str(value)


def _lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _clean(text: str) -> str:
    """One value as typed: no control characters, white space at its ends dropped."""
    return "".join(c for c in text if ord(c) >= 32 and ord(c) != 127).strip()


def parse(field: Field, text: str) -> Any:
    """What was typed in a field, as it would be stored. FieldProblem if it cannot be."""
    text = _lines(text)
    if field.kind == "pem":
        return text.strip()  # as config.py keeps it
    if field.kind == "lines":
        values: dict[str, str] = {}
        for part in filter(None, map(_clean, text.split("\n"))):
            values.setdefault(part.casefold(), part)
        if len(values) > LIST_MAX:
            raise FieldProblem(field.key, f"{LIST_MAX} values at most.")
        return list(values.values())
    value = _clean(text)
    if len(value) > TEXT_MAX:
        raise FieldProblem(field.key, f"{TEXT_MAX} characters at most.")
    if field.kind == "int":
        if not re.fullmatch(r"[0-9]{1,8}", value):
            raise FieldProblem(field.key, field.error)
        return int(value)
    return value


def parse_lenient(field: Field, text: str) -> Any:
    """What was typed in a refused field, to show it again as typed (not stored)."""
    text = _lines(text)
    if field.kind == "pem":
        return text.strip()[:MAX_PEM_SHOWN]
    if field.kind == "lines":
        return [_clean(p)[:TEXT_MAX] for p in text.split("\n") if _clean(p)][:LIST_MAX * 2]
    return _clean(text)[:TEXT_MAX]


def check(field: Field, value: Any) -> None:
    """Validate one value as config.py does, with the page's own message (FieldProblem)."""
    if field.required and value in ("", None):
        raise FieldProblem(field.key, field.error)
    if field.key == "cucm.axl_version" and not AXL_VERSION_RE.fullmatch(str(value)):
        raise FieldProblem(field.key, field.error)
    if field.key == "cucm.api_user" and (name_problem(value) is not None or ":" in value):
        raise FieldProblem(field.key, field.error)
    if field.kind == "lines":
        bad = next((v for v in value if name_problem(v) is not None), None)
        if bad is not None:
            raise FieldProblem(field.key, f"“{bad[:MAX_NAME]}”: {field.error}")
    if field.kind == "pem" and value:
        if len(value) > config_mod.MAX_PEM or "-----BEGIN CERTIFICATE-----" not in value:
            raise FieldProblem(field.key, field.error)
        try:
            soap.tls_context(value)
        except soap.CucmError:
            raise FieldProblem(field.key, "This text is not a readable PEM certificate: paste the whole certificate, "
                                          "the -----BEGIN CERTIFICATE----- and -----END CERTIFICATE----- lines "
                                          "included.") from None
    try:
        config_mod.build({field.key: value})
    except ConfigError as exc:
        if whole_problem(exc)[0] is None:  # else a rule between several settings, said with all of them
            raise FieldProblem(field.key, field.error) from None


def problems(values: Mapping[str, Any]) -> dict[str, str]:
    """{key: the page's message} for the values that cannot be used, each checked on its own."""
    out = {}
    for key, value in values.items():
        try:
            check(FIELDS[key], value)
        except FieldProblem as problem:
            out[key] = problem.message
    return out


NOBODY_CHOSEN = "The administration groups and accounts are both empty: nobody could log in."


def whole_problem(exc: ConfigError) -> tuple[str | None, str]:
    """(the field it concerns or None, the page's message) for settings refused as a whole."""
    if "web.admin_groups and web.admin_users are both empty" in str(exc):
        return "web.admin_groups", NOBODY_CHOSEN
    return None, f"The settings are refused ({exc})."


def digest(settings: Mapping[str, Any], keys: Iterable[str], extra: object = None) -> str:
    """A short digest of the settings a page shows (and of `extra`, e.g. when the password was set): a page saved over
    settings changed since it was shown is refused."""
    shown_now = {k: settings.get(k) for k in sorted(keys)}
    text = json.dumps([shown_now, extra], sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:20]
