"""The settings of Voice Apps, shared by the applications of the host.

They are set on the pages (System menu, setup wizard), kept in the database (store.settings), and validated here, the
same way when they are saved and when they are used. Config.origins says where each value comes from ("database" or
"default"). CUCM's password is apart: it is a secret of the database (store.secret), never part of a Config.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from voiceapps.cucm.admins import ADMIN_MAX_AGE, MAX_REFRESH_SECONDS, name_problem
from voiceapps.net import parse_ip

DEFAULT_ADMIN_GROUPS = ("Standard CCM Super Users",)
MAX_PEM = 64 * 1024  # a pasted CA certificate (or chain)

# The settings the pages set.
PAGE_SETTINGS = (
    "cucm.publisher", "cucm.api_user", "cucm.axl_version", "cucm.ca_pem",
    "web.admin_groups", "web.admin_users", "web.admin_refresh_seconds", "web.user_groups", "web.user_apps", "web.timezone",
)
# CUCM's new certificate, given by the application that renewed it (private.py): trusted too, whatever cucm.ca_pem says.
RENEWED = "cucm.renewed_pem"
SETTINGS = (*PAGE_SETTINGS, RENEWED)
# The settings the applications get: a change of one gives a new version number (store.settings_version), which is how
# they learn of it. CUCM's password counts too.
SHARED_SETTINGS = frozenset(k for k in SETTINGS if k.startswith("cucm.")) | {"web.timezone"}

CUCM_MENU = "System > CUCM Settings"
ACCESS_MENU = "System > Administrator Access"
USERS_MENU = "System > User Access"
GENERAL_MENU = "System > General Settings"


class ConfigError(Exception):
    """A setting is invalid, or the host's settings file cannot be used."""


@dataclass(frozen=True)
class CucmConfig:
    publisher: str = ""
    api_user: str = ""
    axl_version: str = "15.0"
    ca_pem: str = ""  # the CA certificate(s) set on the page (PEM); empty: the system's authorities
    renewed_pem: str = ""  # RENEWED


@dataclass(frozen=True)
class WebConfig:
    # The administrators: the members of these CUCM access control groups, and the CUCM accounts listed in admin_users.
    # Read from CUCM every admin_refresh_seconds with Voice Apps' own AXL account.
    admin_groups: tuple[str, ...] = DEFAULT_ADMIN_GROUPS
    admin_users: tuple[str, ...] = ()
    admin_refresh_seconds: int = 60
    # The users: the active end users of these groups, read as often. They may open the applications of user_apps (their
    # names, as "voice-pdm") that have pages for users.
    user_groups: tuple[str, ...] = ()
    user_apps: tuple[str, ...] = ()
    timezone: str = ""  # of the times shown on the pages (IANA name); empty: the server's


@dataclass(frozen=True)
class Config:
    cucm: CucmConfig = CucmConfig()
    web: WebConfig = WebConfig()
    # Where each PAGE_SETTINGS value comes from: "database" or "default".
    origins: Mapping[str, str] = field(default_factory=dict)

    @property
    def cucm_set(self) -> bool:
        """CUCM's address and Voice Apps' account there are set (its password is checked apart)."""
        return bool(self.cucm.publisher and self.cucm.api_user)


def setting_menu(key: str) -> str:
    """The menu entry that sets a PAGE_SETTINGS key."""
    if key.startswith("cucm."):
        return CUCM_MENU
    if key.startswith("web.user_"):
        return USERS_MENU
    return GENERAL_MENU if key == "web.timezone" else ACCESS_MENU


_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)


def _str(values: Mapping[str, Any], key: str, default: str = "") -> str:
    value = values.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"{key} must be a string")
    return value.strip()


def _host(value: str, key: str) -> str:
    """A bare host name or IP address (no scheme, port, path or IPv6 zone)."""
    if value and "%" not in value and parse_ip(value) is not None:
        return value
    if _HOSTNAME_RE.match(value):
        return value
    raise ConfigError(f"{key}: {value!r} must be a host name or IP address, without scheme, port or path")


def _pem(values: Mapping[str, Any], key: str) -> str:
    pem = _str(values, key)
    if pem and (len(pem) > MAX_PEM or "-----BEGIN CERTIFICATE-----" not in pem):
        raise ConfigError(f"{key} must be one or more PEM certificates (-----BEGIN CERTIFICATE-----)")
    return pem


def _names(values: Mapping[str, Any], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """CUCM group names or user IDs, without duplicates (compared ignoring case)."""
    names = values.get(key, list(default))
    if not isinstance(names, list) or not all(isinstance(v, str) for v in names):
        raise ConfigError(f"{key} must be a list of strings")
    out: dict[str, str] = {}
    for name in (n.strip() for n in names):
        if not name:
            continue
        problem = name_problem(name)
        if problem is not None:
            raise ConfigError(f"{key}: {name!r}: {problem}")
        out.setdefault(name.casefold(), name)
    return tuple(out.values())


def _timezone(values: Mapping[str, Any]) -> str:
    name = _str(values, "web.timezone")
    if name:
        try:
            ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError, OSError):  # OSError: "Europe" is a folder
            raise ConfigError(f"web.timezone: unknown time zone {name!r} (an IANA name such as Europe/Paris)") from None
    return name


def build(values: Mapping[str, Any]) -> Config:
    """The configuration these settings give ({"section.name": value}, as store.settings()). Raises ConfigError."""
    unknown = sorted(set(values) - set(SETTINGS))
    if unknown:
        raise ConfigError(f"unknown setting: {', '.join(unknown)}")
    publisher = _str(values, "cucm.publisher")
    refresh = values.get("web.admin_refresh_seconds", WebConfig.admin_refresh_seconds)
    if isinstance(refresh, bool) or not isinstance(refresh, int) or not 30 <= refresh <= MAX_REFRESH_SECONDS:
        raise ConfigError(
            f"web.admin_refresh_seconds must be from 30 to {MAX_REFRESH_SECONDS}: without a read of the administrators "
            f"for {ADMIN_MAX_AGE // 60} minutes, nobody is let in"
        )
    web = WebConfig(
        admin_groups=_names(values, "web.admin_groups", DEFAULT_ADMIN_GROUPS),
        admin_users=_names(values, "web.admin_users", ()),
        admin_refresh_seconds=refresh,
        user_groups=_names(values, "web.user_groups", ()),
        user_apps=_names(values, "web.user_apps", ()),
        timezone=_timezone(values),
    )
    if not web.admin_groups and not web.admin_users:
        raise ConfigError("web.admin_groups and web.admin_users are both empty: nobody could log in")
    return Config(
        cucm=CucmConfig(
            publisher=_host(publisher, "cucm.publisher") if publisher else "",
            api_user=_str(values, "cucm.api_user"),
            axl_version=_str(values, "cucm.axl_version", CucmConfig.axl_version),
            ca_pem=_pem(values, "cucm.ca_pem"),
            renewed_pem=_pem(values, RENEWED),
        ),
        web=web,
        origins={key: "database" if key in values else "default" for key in PAGE_SETTINGS},
    )
