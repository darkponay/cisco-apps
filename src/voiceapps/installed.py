"""The applications installed on this host, as the pages list them: their product files (products.py), their version and
whether their service runs.
"""

from __future__ import annotations

import importlib.metadata
import logging
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from voiceapps.products import APPS_DIR, Product, read_products

log = logging.getLogger(__name__)

PRESETS = Path("/opt/voice-apps/src/share/products")
PREFIX = Path("/opt")  # each application's code: /opt/<application>/venv
READ_SECONDS = 5  # the product files are read again after this long: an application just installed shows at once
COMMAND_SECONDS = 5


@dataclass(frozen=True)
class Status:
    version: str  # "" when unknown
    running: bool | None  # None when systemd does not say


class Installed:
    """The installed applications, read from their product files (at most every READ_SECONDS)."""

    def __init__(self, folder: Path = APPS_DIR, presets: Path = PRESETS, prefix: Path = PREFIX,
                 clock=time.monotonic) -> None:
        self.folder, self.presets, self.prefix = folder, presets, prefix
        self._clock = clock
        self._read_at = -float("inf")
        self._products: tuple[Product, ...] = ()
        self._warned: set[str] = set()

    def products(self) -> tuple[Product, ...]:
        if self._clock() - self._read_at >= READ_SECONDS:
            warnings: list[str] = []
            try:
                self._products = tuple(read_products(self.folder, warnings.append, self.presets))
            except OSError as exc:  # the last ones read are kept
                warnings.append(f"{self.folder} cannot be read: {exc.strerror or exc}")
            for warning in warnings:
                if warning not in self._warned:
                    log.warning("%s", warning)
            self._warned = set(warnings)
            self._read_at = self._clock()
        return self._products

    def get(self, key: str | None) -> Product | None:
        return next((p for p in self.products() if p.key == key), None)

    def left_out(self) -> set[str]:
        """The applications whose product file is there and cannot be used now (products() says why in the log)."""
        try:
            files = {path.stem for path in self.folder.glob("*.toml")}
        except OSError:
            return set()
        return files - {p.key for p in self.products()}

    # ----- the page “Installed Applications” (in a worker thread: it runs a command) -----

    def version(self, key: str) -> str:
        """The version installed in the application's own Python environment; "" when it cannot be read."""
        folders = [str(p) for p in (self.prefix / key / "venv" / "lib").glob("python3*/site-packages")]
        found = importlib.metadata.distributions(name=key, path=folders) if folders else ()
        try:
            return next((d.version or "" for d in found), "")  # None: its folder is there, and holds no version
        except (OSError, LookupError, TypeError, ValueError):
            return ""

    @staticmethod
    def running(keys: list[str]) -> dict[str, bool]:
        """Whether each application's service runs, as systemd says; {} when it does not answer."""
        if not keys:
            return {}
        try:
            result = subprocess.run(["systemctl", "is-active", *(f"{key}.service" for key in keys)], capture_output=True,
                                    text=True, timeout=COMMAND_SECONDS, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("systemctl is-active failed: %s", exc)
            return {}
        states = result.stdout.split()  # one line per unit, in order
        return {key: state == "active" for key, state in zip(keys, states, strict=True)} if len(states) == len(keys) else {}

    def statuses(self, products: tuple[Product, ...]) -> dict[str, Status]:
        running = self.running([p.key for p in products])
        return {p.key: Status(self.version(p.key), running.get(p.key)) for p in products}
