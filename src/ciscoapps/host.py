"""The host's own settings, /etc/cisco-apps/cisco-apps.toml: its name, and the CUCM publisher whose images the pages show.

deploy/install.sh writes the file (no secret in it). The service and cisco-apps-update read it. Everything else (CUCM's
account, who may log in...) is set on the pages and kept in the service's database (store.py).

Python's standard library only: cisco-apps-update runs with the system's Python, before anything is installed.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

SETTINGS = Path("/etc/cisco-apps/cisco-apps.toml")

# The host's name (as deploy/install.sh's valid_host): an ASCII name with at least one dot.
HOST_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
# The CUCM publisher: a host name (one label or more) or an IPv4 address.
PUBLISHER_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
SHA256_RE = re.compile(r"(?:[0-9A-F]{2}:){31}[0-9A-F]{2}")


class SettingsError(Exception):
    """The settings file is missing or cannot be used."""


@dataclass(frozen=True)
class Settings:
    host: str
    publisher: str = ""
    publisher_sha256: str = ""  # empty: the system's authorities must trust CUCM's certificate

    @property
    def site(self) -> str:
        """The host's Apache sites' name: its first label (svc.example.net: svc and svc-ssl)."""
        return self.host.split(".", 1)[0]


def read_settings(path: Path) -> Settings:
    """The settings file deploy/install.sh writes. Raises SettingsError."""
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except FileNotFoundError:
        raise SettingsError(f"{path} is not there: cisco-apps is not installed (its deploy/install.sh)") from None
    except tomllib.TOMLDecodeError as err:
        raise SettingsError(f"{path} is not valid TOML: {err}") from None
    except OSError as err:
        raise SettingsError(f"{path} cannot be read: {err.strerror}") from None
    values = {}
    for key, pattern in (("host", HOST_RE), ("publisher", PUBLISHER_RE), ("publisher_sha256", SHA256_RE)):
        value = data.get(key, "")
        if not isinstance(value, str) or (value and not pattern.fullmatch(value)):
            raise SettingsError(f"{path}: {key} is not valid: {value!r}")
        values[key] = value
    if not values["host"]:
        raise SettingsError(f"{path}: host is missing")
    if values["publisher_sha256"] and not values["publisher"]:
        raise SettingsError(f"{path}: publisher_sha256 without a publisher")
    return Settings(**values)
