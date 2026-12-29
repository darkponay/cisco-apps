"""SQLite storage: everything Voice Apps knows. The settings and CUCM's password, set on the pages; the setup wizard's
code; the connected systems with their passwords and tokens, set on their pages; the logins (the failures that count toward
CUCM's lockout, and each administrator's last one).

Passwords are kept as they are: the database is Voice Apps' alone (0600), and they are never shown, logged or printed.
Who may log in is not kept here: it is read from CUCM (cucm/admins.py). Sessions live in memory (web/sessions.py).

A change of a setting the applications get (config.SHARED_SETTINGS, CUCM's password) gives a new settings_version: the
applications see the number change, and ask for the settings again. The connected systems have a number of their own: only
the applications that get them see it change.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from voiceapps_client.systems import System

from voiceapps.config import SHARED_SETTINGS

# Each entry upgrades the schema by one version (PRAGMA user_version): entries are only appended, never edited.
MIGRATIONS = [
    """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
    INSERT INTO meta (key, value) VALUES ('settings_version', 1);

    -- The settings set on the pages (config.SETTINGS).
    CREATE TABLE setting (
        key    TEXT PRIMARY KEY,  -- "section.name", e.g. "cucm.publisher"
        value  TEXT NOT NULL,     -- JSON
        set_at TEXT NOT NULL,
        set_by TEXT
    );
    -- Passwords, as they are: the database is Voice Apps' alone (0600). Never shown, logged or printed.
    CREATE TABLE secret (
        name   TEXT PRIMARY KEY,  -- cucm_password
        value  TEXT NOT NULL,
        set_at TEXT NOT NULL,
        set_by TEXT
    );
    -- The one-time code that opens the setup wizard (voice-apps setup-code): only its digest.
    CREATE TABLE setup_code (
        id         INTEGER PRIMARY KEY CHECK (id = 1),  -- one code at a time
        digest     TEXT NOT NULL,                       -- sha256 of the code
        expires_at REAL NOT NULL                        -- time.time()
    );
    -- The failed logins that CUCM saw (an administrator's account, its password sent), so that a restart does not clear
    -- the count that keeps CUCM from locking it.
    CREATE TABLE login_failure (
        userid  TEXT PRIMARY KEY,  -- CUCM user ID, casefolded
        count   INTEGER NOT NULL,  -- failures in the current streak (sessions.LoginThrottle)
        last_at REAL NOT NULL      -- the last one, time.time()
    );
    -- Each administrator's last login: the About pages show the one before the current session, as CUCM's "User ... last
    -- logged in to this cluster on ...".
    CREATE TABLE last_login (
        userid  TEXT PRIMARY KEY,  -- CUCM user ID, casefolded
        at      TEXT NOT NULL,     -- ISO, UTC
        address TEXT NOT NULL      -- the client's address
    );
    """,
    """
    INSERT INTO meta (key, value) VALUES ('systems_version', 0);

    -- The connected systems (System > Connected Systems), for the applications with the right connected_systems.
    CREATE TABLE connected_system (
        id                TEXT PRIMARY KEY,  -- a UUID: never another system's, not even after a new installation
        name              TEXT NOT NULL UNIQUE COLLATE NOCASE,
        kind              TEXT NOT NULL,     -- voiceapps_client.systems.KINDS
        address           TEXT NOT NULL,     -- http(s)://host[:port]
        auth              TEXT NOT NULL,     -- voiceapps_client.systems.AUTHS
        user              TEXT NOT NULL,     -- the user, or the name of the header
        check_certificate INTEGER NOT NULL,
        secret            TEXT NOT NULL,     -- the password, the token...; '' for auth 'none'. As in the table secret
        secret_at         TEXT,              -- NULL: no secret
        secret_by         TEXT,
        changed_at        TEXT NOT NULL,
        changed_by        TEXT
    );
    """,
]

# The setup code's symbols: lower-case letters and digits, without the look-alikes 0/o and
# 1/l (the code is typed by hand).
SHARED_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
SETUP_CODE_SECONDS = 3600  # a setup code (voice-apps setup-code) works this long


class StoreError(Exception):
    pass


@dataclass(frozen=True)
class SavedSystem:
    """A connected system as the pages show it: without its secret."""

    system: System
    changed: tuple[str, str | None]  # when and by whom
    secret_info: tuple[str, str | None] | None  # when and by whom its password or its token was set; None: it has none


class Store:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        if str(path) != ":memory:":
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise StoreError(f"cannot create the database folder {self.path.parent}: {exc.strerror}") from None
        try:
            self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open the database {path}: {exc}") from None
        self._lock = threading.Lock()
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.execute("PRAGMA busy_timeout = 5000")
            if str(path) != ":memory:":
                self._enable_wal()
                self._protect()
            self._migrate()
        except BaseException:
            self._db.close()
            raise

    def _enable_wal(self) -> None:
        """Switch to WAL. Two processes opening a new database at once may find it
        locked for a moment (the busy timeout does not cover this pragma): retry."""
        for attempt in range(20):
            try:
                self._db.execute("PRAGMA journal_mode = WAL")
                return
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or attempt == 19:
                    raise StoreError(f"cannot open the database {self.path}: {exc}") from None
                time.sleep(0.1)

    def _protect(self) -> None:
        """The database holds passwords (the secret table): readable by its owner only, as
        its -wal and -shm files (SQLite creates those with the database's permissions)."""
        for suffix in ("", "-wal", "-shm"):
            path = self.path.with_name(self.path.name + suffix)
            with contextlib.suppress(OSError):  # not ours (another user's), or gone: left as it is
                if path.exists() and (path.stat().st_mode & 0o077):
                    os.chmod(path, 0o600)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _migrate(self) -> None:
        """Bring the schema up to date, in one transaction that another process cannot interleave."""
        with self._lock:
            try:
                self._db.execute("BEGIN IMMEDIATE")
                version = self._db.execute("PRAGMA user_version").fetchone()[0]
                if version > len(MIGRATIONS):
                    raise StoreError(f"{self.path} was created by a newer version of Voice Apps")
                for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
                    for statement in _statements(script):
                        self._db.execute(statement)
                    self._db.execute(f"PRAGMA user_version = {number}")
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    @contextmanager
    def _write(self, shared: str = "") -> Iterator[sqlite3.Connection]:
        """A write transaction; `shared`: it changes what the applications get, "settings" or "systems" (a new
        settings_version or systems_version)."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
                if shared:
                    self._db.execute("UPDATE meta SET value = value + 1 WHERE key = ?", (f"{shared}_version",))
                self._db.execute("COMMIT")
            except BaseException:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    def _read(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def settings_version(self, *, systems: bool = False) -> int:
        """The number of the settings the applications get: another one means they changed. `systems`: for an application
        that also gets the connected systems. Each part only grows, so their sum is another one after any change."""
        keys = ("settings_version", "systems_version" if systems else "")
        return self._read("SELECT sum(value) FROM meta WHERE key IN (?, ?)", keys)[0][0]

    # ----- the setup code -----------------------------------------------

    def new_setup_code(self, seconds: float = SETUP_CODE_SECONDS) -> str:
        """A new one-time code for the setup wizard (the previous one stops working). Only its
        digest is kept. Returns the code, to print once (voice-apps setup-code)."""
        code = "-".join("".join(secrets.choice(SHARED_ALPHABET) for _ in range(4)) for _ in range(4))
        with self._write() as db:
            db.execute("DELETE FROM setup_code")
            db.execute("INSERT INTO setup_code (id, digest, expires_at) VALUES (1, ?, ?)",
                       (_code_digest(code), time.time() + seconds))
        return code

    def check_setup_code(self, typed: str) -> bool:
        """Is this the setup wizard's code, still valid? A wrong code changes nothing: it
        must never end the code (anyone could then end an admin's wizard by typing wrong
        ones). Guessing is limited per client address by the wizard (web/setup.py), and a
        code has 80 bits. An expired one is deleted. The code stays valid until
        use_setup_code() (the wizard's end), a new code, or its expiry."""
        with self._write() as db:
            row = db.execute("SELECT digest, expires_at FROM setup_code WHERE id = 1").fetchone()
            if row is None:
                return False
            if row[1] < time.time():
                db.execute("DELETE FROM setup_code")
                return False
            return secrets.compare_digest(row[0], _code_digest(typed))

    def setup_code_valid(self) -> bool:
        """Is there a setup code that can still be used (without trying one)?"""
        rows = self._read("SELECT expires_at FROM setup_code WHERE id = 1")
        return bool(rows) and rows[0]["expires_at"] >= time.time()

    def use_setup_code(self) -> None:
        """The wizard is done: its code stops working."""
        with self._write() as db:
            db.execute("DELETE FROM setup_code")

    # ----- the settings and passwords -----------------------------------

    def settings(self) -> dict[str, Any]:
        """The settings set on the pages: {"section.name": value}."""
        out = {}
        for r in self._read("SELECT key, value FROM setting"):
            try:
                out[r["key"]] = json.loads(r["value"])
            except ValueError:
                raise StoreError(f"setting {r['key']} is not readable: set it again on its page") from None
        return out

    def setting_info(self) -> dict[str, tuple[str, str | None]]:
        """When and by whom each setting was set."""
        return {r["key"]: (r["set_at"], r["set_by"]) for r in self._read("SELECT key, set_at, set_by FROM setting")}

    def set_settings(self, values: Mapping[str, Any], by: str | None = None,
                     secrets: Mapping[str, str] | None = None) -> None:
        """Set settings (None: unset, back to the default) and secrets, all in one transaction. The caller has
        validated them (config.build)."""
        now = _now()
        with self._write("settings" if secrets or not SHARED_SETTINGS.isdisjoint(values) else "") as db:
            for key, value in values.items():
                if value is None:
                    db.execute("DELETE FROM setting WHERE key = ?", (key,))
                else:
                    db.execute(
                        "INSERT INTO setting (key, value, set_at, set_by) VALUES (?, ?, ?, ?) ON CONFLICT (key) "
                        "DO UPDATE SET value = excluded.value, set_at = excluded.set_at, set_by = excluded.set_by",
                        (key, json.dumps(value), now, by),
                    )
            for name, secret in (secrets or {}).items():
                if not secret:
                    raise StoreError(f"secret {name} cannot be empty")
                db.execute(
                    "INSERT INTO secret (name, value, set_at, set_by) VALUES (?, ?, ?, ?) ON CONFLICT (name) DO UPDATE "
                    "SET value = excluded.value, set_at = excluded.set_at, set_by = excluded.set_by",
                    (name, secret, now, by),
                )

    def secret(self, name: str) -> str | None:
        """A secret's value (None when it was never set). Never log or show it."""
        rows = self._read("SELECT value FROM secret WHERE name = ?", (name,))
        return rows[0]["value"] if rows else None

    def secret_info(self, name: str) -> tuple[str, str | None] | None:
        """When and by whom a secret was set, without its value."""
        rows = self._read("SELECT set_at, set_by FROM secret WHERE name = ?", (name,))
        return (rows[0]["set_at"], rows[0]["set_by"]) if rows else None

    # ----- the connected systems (web/systems.py) -----------------------

    def systems(self) -> list[SavedSystem]:
        """The connected systems, by name, without their secrets."""
        rows = self._read("SELECT id, name, kind, address, auth, user, check_certificate, secret_at, secret_by, changed_at, "
                          "changed_by FROM connected_system")
        return sorted((SavedSystem(_system(r), (r["changed_at"], r["changed_by"]),
                                   (r["secret_at"], r["secret_by"]) if r["secret_at"] else None) for r in rows),
                      key=lambda saved: saved.system.name.casefold())

    def systems_given(self) -> list[System]:
        """The connected systems, by name, WITH their secrets: for the applications that may have them, and for a test of
        the connection. Never log or show them."""
        rows = self._read("SELECT id, name, kind, address, auth, user, check_certificate, secret FROM connected_system")
        return sorted((_system(r, r["secret"]) for r in rows), key=lambda system: system.name.casefold())

    def save_system(self, system: System, by: str | None = None, *, new_secret: bool = False) -> None:
        """Add a connected system, or change it (the same id). `new_secret`: system.secret is written too; else the one that
        is kept stays. The caller has validated it, and that the kept secret still goes where it was typed for."""
        now = _now()
        with self._write("systems") as db:
            db.execute(
                "INSERT INTO connected_system (id, name, kind, address, auth, user, check_certificate, secret, changed_at, "
                "changed_by) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?) ON CONFLICT (id) DO UPDATE SET name = excluded.name, "
                "address = excluded.address, auth = excluded.auth, user = excluded.user, "
                "check_certificate = excluded.check_certificate, changed_at = excluded.changed_at, "
                "changed_by = excluded.changed_by",
                (system.id, system.name, system.kind, system.address, system.auth, system.user, system.check_certificate,
                 now, by))
            if new_secret:
                db.execute("UPDATE connected_system SET secret = ?, secret_at = ?, secret_by = ? WHERE id = ?",
                           (system.secret, *((now, by) if system.secret else (None, None)), system.id))

    def delete_systems(self, ids: Iterable[str]) -> int:
        """Returns how many there were."""
        with self._write("systems") as db:
            return sum(db.execute("DELETE FROM connected_system WHERE id = ?", (id,)).rowcount for id in ids)

    # ----- the logins (web/sessions.py) -----

    def login_failures(self, since: float) -> list[tuple[str, int, float]]:
        """The failure streaks of admin accounts whose last failure is after `since`
        (time.time()): (casefolded user ID, count, last failure). Older ones are deleted."""
        with self._write() as db:
            db.execute("DELETE FROM login_failure WHERE last_at <= ?", (since,))
            return [(r[0], r[1], r[2]) for r in db.execute("SELECT userid, count, last_at FROM login_failure")]

    def record_login_failure(self, userid: str, count: int, last_at: float) -> None:
        """An admin account's failure streak as it is now (only for failures CUCM saw:
        a name typed on the login page is never stored, it may be a password)."""
        with self._write() as db:
            db.execute(
                "INSERT INTO login_failure (userid, count, last_at) VALUES (?, ?, ?) "
                "ON CONFLICT (userid) DO UPDATE SET count = excluded.count, last_at = excluded.last_at",
                (userid.casefold(), count, last_at),
            )

    def clear_login_failure(self, userid: str) -> None:
        """A successful login ends the streak."""
        with self._write() as db:
            db.execute("DELETE FROM login_failure WHERE userid = ?", (userid.casefold(),))

    def record_login(self, userid: str, at: str, address: str) -> tuple[str, str] | None:
        """An administrator's successful login (`at`: ISO, UTC; the client's
        address). Returns the login before it, (at, address), as the About pages show it;
        None for the first one."""
        key = userid.casefold()
        with self._write() as db:
            row = db.execute("SELECT at, address FROM last_login WHERE userid = ?", (key,)).fetchone()
            db.execute(
                "INSERT INTO last_login (userid, at, address) VALUES (?, ?, ?) "
                "ON CONFLICT (userid) DO UPDATE SET at = excluded.at, address = excluded.address",
                (key, at, address),
            )
            return None if row is None else (row[0], row[1])


def _system(row: sqlite3.Row, secret: str = "") -> System:
    return System(row["id"], row["name"], row["kind"], row["address"], row["auth"], row["user"],
                  bool(row["check_certificate"]), secret)


def _statements(script: str) -> list[str]:
    """Split a schema script into statements (executescript would commit our transaction)."""
    statements, current = [], ""
    for line in script.splitlines(keepends=True):
        current += line
        if sqlite3.complete_statement(current):
            if current.strip():
                statements.append(current.strip())
            current = ""
    if current.strip():
        statements.append(current.strip())
    return statements


def _code_digest(code: str) -> str:
    """A setup code as typed: case, spaces and dashes do not matter."""
    normal = "".join(c for c in code.lower() if c.isalnum())
    return hashlib.sha256(normal.encode()).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
