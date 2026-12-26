"""The database: SQLite, /var/lib/cisco-hello/cisco-hello.db.

cisco-apps-install copies it before each upgrade, and puts it back when the new version does not run. It knows whether the
new version changed the tables by one number, PRAGMA user_version.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# One entry for each version of the tables: its SQL statements. To change the tables, add an entry at the end, and never
# edit one that was published: PRAGMA user_version is the number of entries that a database has had.
MIGRATIONS = [
    [
        """CREATE TABLE greeting (
            id     INTEGER PRIMARY KEY CHECK (id = 1),  -- there is only one
            text   TEXT NOT NULL,
            set_at TEXT NOT NULL,                       -- ISO, UTC
            set_by TEXT NOT NULL                        -- the CUCM user ID
        )""",
    ],
]


class StoreError(Exception):
    """A database that cannot be used: the text says why."""


@dataclass(frozen=True)
class Greeting:
    text: str
    set_at: str
    set_by: str


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")  # all the changes, or none if one fails
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise StoreError(f"{path} was made by a newer version of Cisco Hello")
            for statements in MIGRATIONS[version:]:
                for statement in statements:
                    db.execute(statement)
            db.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
            db.execute("COMMIT")

    def _open(self) -> sqlite3.Connection:
        """A connection for one use: the pages run in several threads."""
        try:
            return sqlite3.connect(self.path, isolation_level=None, timeout=10)
        except sqlite3.Error as err:
            raise StoreError(f"cannot open the database {self.path}: {err}") from None

    def greeting(self) -> Greeting | None:
        """None: nobody has set one yet."""
        with closing(self._open()) as db:
            row = db.execute("SELECT text, set_at, set_by FROM greeting").fetchone()
        return Greeting(*row) if row else None

    def set_greeting(self, text: str, by: str) -> None:
        now = datetime.now(UTC).isoformat(timespec="seconds")
        with closing(self._open()) as db:
            db.execute("INSERT OR REPLACE INTO greeting (id, text, set_at, set_by) VALUES (1, ?, ?, ?)", (text, now, by))
