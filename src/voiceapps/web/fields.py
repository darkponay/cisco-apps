"""The fields of the settings (config.PAGE_SETTINGS), for the settings pages and the setup wizard: each one's label, its
limits, its suggested value, and what the online help says of it. The page kit (voiceapps_client.forms) draws them and reads
them back; check() adds config.py's own rules.

A value goes round without a change: forms.parse(field, forms.as_text(field, shown(cfg, key))) is shown(cfg, key) again, so a
setting left alone is never seen as changed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

from voiceapps_client import forms
from voiceapps_client.forms import Field, Typed

from voiceapps import config as config_mod
from voiceapps.config import Config, ConfigError
from voiceapps.cucm import soap
from voiceapps.cucm.admins import MAX_NAME, MAX_REFRESH_SECONDS, name_problem

AXL_VERSION_RE = re.compile(r"^[0-9]{1,2}\.[0-9]{1,2}$")
CA = "cucm.ca_pem"
USER_APPS = "web.user_apps"  # its choices are the applications installed now: with_apps()
FETCH = "Use the Certificate Presented by CUCM"  # the button beside the certificate
DEFAULTS = Config()

LIST_RULE = (f"One name per line ({MAX_NAME} characters at most), without quotation marks, backslashes or control "
             "characters.")
NOT_PEM = "Paste one or more certificates in PEM format (-----BEGIN CERTIFICATE----- ... -----END CERTIFICATE-----)."
UNREADABLE = ("It cannot be read: paste the whole certificate, the -----BEGIN CERTIFICATE----- and -----END "
              "CERTIFICATE----- lines included.")
INCOMPLETE = "The form is not complete."  # not one of our pages
NOBODY_CHOSEN = "The administration groups and accounts are both empty: nobody could log in."

FIELDS: dict[str, Field] = {f.key: f for f in (
    Field("cucm.publisher", "CUCM Publisher", required=True, size=40,
          error="Type the publisher's name (FQDN) or IP address, without https://, port or path.",
          help="The publisher's name (FQDN), as written in its Tomcat certificate, or its IP address, without https://, port "
               "or path. The applications send their AXL requests there, on port 8443."),
    Field("cucm.axl_version", "AXL Version", required=True, size=6, default=DEFAULTS.cucm.axl_version,
          error="The AXL version is written like 15.0 or 14.0.",
          help="The AXL schema version: CUCM's (15.0 for CUCM 15) or an older one."),
    Field("cucm.api_user", "AXL Account", required=True, size=30,
          error=f"Type the user ID of a CUCM application user ({MAX_NAME} characters at most, without quotation marks, "
                "backslashes, “:” or control characters).",
          help="The CUCM application user of this server's applications. The documentation, \"CUCM setup\" (docs/setup.md in "
               "the repository of Voice Apps), lists the roles it needs."),
    Field(CA, "CUCM Certificate", "pem", error=NOT_PEM,
          help="CUCM's Tomcat certificate, or the one of the authority that signed it, in PEM format. Empty: the system's "
               "authorities, which is best when a public authority (Let's Encrypt for example) signed it: a certificate "
               "pasted here is the only one trusted, and nobody could log in once CUCM's is renewed."),
    Field("web.admin_groups", "Administration Groups", "lines", size=40, error=LIST_RULE, after="(one per line)",
          default=list(DEFAULTS.web.admin_groups),
          help="The CUCM access control groups whose members (application users or active end users) administer the "
               "applications, one per line."),
    Field("web.admin_users", "Administrator Accounts", "lines", size=40, error=LIST_RULE, after="(one per line)",
          default=list(DEFAULTS.web.admin_users), suggested="None",
          help="CUCM accounts that administer the applications whatever their groups, one per line."),
    Field("web.admin_refresh_seconds", "Administrator Refresh", "int", required=True, size=6, low=30,
          high=MAX_REFRESH_SECONDS, unit="seconds", default=DEFAULTS.web.admin_refresh_seconds,
          help="The interval between two readings in CUCM of the administrators, and of the users of User Access. Someone "
               "removed from the groups in CUCM loses access within this time."),
    Field("web.user_groups", "User Groups", "lines", size=40, error=LIST_RULE, after="(one per line)",
          help="The CUCM access control groups whose active end users log in as users, one per line. Empty: only "
               "administrators log in. Each of them also needs the role \"Standard CCM End Users\" in CUCM, from this group or "
               "another one: without it, CUCM refuses even the right password."),
    Field(USER_APPS, "Applications", "checks",
          help="The applications that users may open. Only those that have pages for users are offered: a user sees there "
               "what belongs to the phones that they control in CUCM (Controlled Devices)."),
    Field("web.timezone", "Time Zone", size=30, after="(Area/City)", default=DEFAULTS.web.timezone,
          suggested="The server's time zone", error="Type the name of an IANA time zone, like Europe/Paris, or nothing.",
          help="The time zone of the times that the applications show, for example Europe/Paris. Empty: the server's."),
)}
assert set(FIELDS) == set(config_mod.PAGE_SETTINGS), "every page setting has a field"

# Not a setting: a secret of the database (server.CUCM_PASSWORD), which no page ever holds.
PASSWORD = Field("password", "AXL Account Password", "password", required=True, size=30, longest=200,
                 help="That account's password, typed twice. Leave both fields empty to keep the saved one. A new password is "
                      "tested in CUCM before it is saved, and it is never shown again. For another publisher or account, type "
                      "it again. Only the applications that need the account for their own work get it.")


def with_apps(choices: Iterable[tuple[str, str]]) -> dict[str, Field]:
    """The fields, with these applications (name in the settings, name on the pages) to tick for the users."""
    return {**FIELDS, USER_APPS: replace(FIELDS[USER_APPS], choices=tuple(choices))}


def shown(cfg: Config, key: str) -> Any:
    """The value `cfg` holds for this setting, as its field sends it back when nobody touches it."""
    section, name = key.split(".", 1)
    value = getattr(getattr(cfg, section), name)
    if key == CA:  # a certificate pasted long ago may have spaces at the end of its lines
        return forms.parse(FIELDS[key], value)
    return list(value) if isinstance(value, tuple) else value


def as_texts(values: Mapping[str, Any]) -> dict[str, Any]:
    """The settings as their fields show them."""
    return {key: forms.as_text(FIELDS[key], value) for key, value in values.items()}


def to_store(key: str, value: Any) -> Any:
    """What the database keeps: nothing (None) for a default value, so that a later version's default applies."""
    return None if value == shown(DEFAULTS, key) else value


def read(keys: Iterable[str], form: Any, *, password: bool = False, known: Mapping[str, Field] = FIELDS) -> Typed:
    """The settings `keys` of a posted form, checked; with the password, typed twice (empty: nothing was typed, which the
    caller judges). `known`: the fields, as with_apps() gives them."""
    wanted = [known[key] for key in keys]
    entered = forms.read([*wanted, *([PASSWORD] if password else [])], form, kept=(PASSWORD.key,), check=check)
    entered.values = {key: list(value) if isinstance(value, tuple) else value for key, value in entered.values.items()}
    return entered


def refused(errors: Mapping[str, str]) -> str:
    """The line of the Status box when values are refused."""
    return forms.refused(errors, [*FIELDS.values(), PASSWORD])


def check(field: Field, value: Any) -> str | None:
    """config.py's rules for one value, in the page's words: why it is refused, None when it is good."""
    if field.key == PASSWORD.key or field.kind == "checks":  # boxes: only what the page offers is ever read
        return None
    if field.key == "cucm.axl_version" and not AXL_VERSION_RE.fullmatch(value):
        return field.error
    if field.key == "cucm.api_user" and (name_problem(value) is not None or ":" in value):
        return field.error
    if field.kind == "lines":
        bad = next((v for v in value if name_problem(v) is not None), None)
        if bad is not None:
            return f"“{bad[:MAX_NAME]}”: {field.error}"
    if field.kind == "pem":
        if len(value) > config_mod.MAX_PEM or "-----BEGIN CERTIFICATE-----" not in value:
            return field.error
        try:
            soap.tls_context(value)
        except soap.CucmError:
            return UNREADABLE
    try:
        config_mod.build({field.key: value})
    except ConfigError as exc:
        if whole_problem(exc)[0] is None:  # else a rule between several settings, said with all of them
            return field.error
    return None


def whole_problem(exc: ConfigError) -> tuple[str | None, str]:
    """(the field it concerns or None, the page's message) for settings refused as a whole."""
    if "web.admin_groups and web.admin_users are both empty" in str(exc):
        return "web.admin_groups", NOBODY_CHOSEN
    return None, f"The settings are refused ({exc})."
