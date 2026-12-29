"""The installed applications: their product files, /etc/voice-apps.d/<application>.toml, and their presets.

Each application's installer writes its own file (docs/developers/contract.md, "The product file"). The service and
voice-apps-update read them. A file that cannot be used is left out with a warning: one application's mistake never
takes the others away.

Python's standard library only: voice-apps-update runs with the system's Python, before anything is installed.
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

APPS_DIR = Path("/etc/voice-apps.d")
OWN = "voice-apps"  # voice-apps' own name in the lists: no application may take it

# A product file's name: the application's own name (voice-pdm.toml), lower case.
FILE_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62})\.toml")
# A local address: a path of this host ("/pdm/about"), never another host's. Not "//host" or "/\host"
# (browsers read both as another host), no scheme (so no "javascript:"), no space or quote.
LOCAL_URL_RE = re.compile(r"/(?![/\\])[A-Za-z0-9._~%/+:@=&?#-]{0,300}")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
RIGHTS = ("shared_login", "cucm_password", "cucm_certificate", "cucm_phones", "connected_systems", "users")
FIELDS = {"name", "url", "order", "notice", *RIGHTS}
DEFAULT_ORDER = 100


class ProductError(Exception):
    """A product file that cannot be used: the application is left out."""


@dataclass(frozen=True)
class Product:
    key: str  # the file's name without .toml; also the application's system user and service
    name: str
    url: str
    order: int = DEFAULT_ORDER
    notice: str = ""
    shared_login: bool = False  # it uses voice-apps' login (level 6); else it has its own login page
    cucm_password: bool = False  # it may read CUCM's account and password (it needs CUCM for its work)
    cucm_certificate: bool = False  # it may say that CUCM's certificate was renewed
    cucm_phones: bool = False  # it is given CUCM's phones, their users, their addresses, and the end users (readings.py)
    connected_systems: bool = False  # it is given the connected systems, with their passwords and tokens (store.systems)
    users: bool = False  # it has pages for users who are not administrators: System > User Access offers to open it to them


def _text(data: dict, field: str, longest: int, required: bool) -> str:
    value = data.get(field, "")
    if not isinstance(value, str):
        raise ProductError(f"{field} must be a string")
    value = value.strip()
    if required and not value:
        raise ProductError(f"{field} is missing")
    if len(value) > longest:
        raise ProductError(f"{field} is longer than {longest} characters")
    if CONTROL_RE.search(value):
        raise ProductError(f"{field} holds a control character (a line break, a tab...)")
    return value


def _local_url(data: dict, field: str) -> str:
    value = data.get(field, "")
    if not isinstance(value, str):
        raise ProductError(f"{field} must be a string")
    if not value:
        raise ProductError(f"{field} is missing")
    if not LOCAL_URL_RE.fullmatch(value):
        raise ProductError(f"{field} must be a path of this host, starting with one \"/\" (e.g. \"/pdm/about\"): {value!r}")
    return value


def _flag(data: dict, field: str) -> bool:
    value = data.get(field, False)
    if not isinstance(value, bool):
        raise ProductError(f"{field} must be true or false")
    return value


def _toml(path: Path) -> dict:
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as err:  # TOML is UTF-8 only
        raise ProductError(f"not valid TOML: {err}") from None
    except OSError as err:
        raise ProductError(f"cannot be read: {err.strerror}") from None


def read_product(path: Path, presets: Path | None = None) -> tuple[Product, list[str]]:
    """One product file, checked; and its warnings (unknown keys). A product voice-apps knows has a
    preset (share/products/<name>.toml): its file then needs no key, and a key it sets wins over the
    preset's. `users` is never the preset's: only the application's own file knows whether the version installed has
    pages for users. Raises ProductError."""
    if not FILE_RE.fullmatch(path.name):
        raise ProductError("the file's name must be the application's name, in lower case, then .toml (e.g. voice-pdm.toml)")
    if path.name == f"{OWN}.toml":
        raise ProductError(f"{OWN} is not an application's name")
    data = _toml(path)
    preset = {}
    if presets is not None and (presets / path.name).is_file():
        try:
            preset = _toml(presets / path.name)
        except ProductError as err:
            raise ProductError(f"voice-apps' preset {presets / path.name} is {err}") from None
    merged = {**preset, **data, "users": data.get("users", False)}
    order = merged.get("order", DEFAULT_ORDER)
    if isinstance(order, bool) or not isinstance(order, int) or not 0 <= order <= 9999:
        raise ProductError("order must be a whole number from 0 to 9999")
    product = Product(
        key=path.name[: -len(".toml")],
        name=_text(merged, "name", 100, required=True),
        url=_local_url(merged, "url"),
        order=order,
        notice=_text(merged, "notice", 2000, required=False),
        **{right: _flag(merged, right) for right in RIGHTS},
    )
    if product.users and not product.shared_login:
        raise ProductError("users = true needs shared_login = true: Voice Apps says who is a user")
    warnings = [f"unknown key {key!r} is ignored" for key in sorted(set(data) - FIELDS)]
    return product, warnings


def read_products(apps_dir: Path, warn: Callable[[str], None], presets: Path | None = None) -> list[Product]:
    """Every usable product file of apps_dir, in the lists' order: order, then name."""
    products = []
    if not apps_dir.is_dir():
        warn(f"{apps_dir} is not there: no application is listed")
        return products
    for path in sorted(apps_dir.iterdir()):
        if path.name.startswith(".") or path.suffix != ".toml":
            continue  # editors' and package managers' leftovers (.swp, .dpkg-old...)
        try:
            product, warnings = read_product(path, presets)
        except ProductError as err:
            warn(f"{path} is left out: {err}")
            continue
        for warning in warnings:
            warn(f"{path}: {warning}")
        products.append(product)
    products.sort(key=lambda p: (p.order, p.name.casefold(), p.key))
    return products
