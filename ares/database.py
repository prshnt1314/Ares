"""Database connection factory: local SQLite or remote Turso Cloud.

Local development uses Python's sqlite3. Production uses Turso's official
Python remote driver (turso_serverless) over HTTPS.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any, Iterator


class _TursoRow:
    """sqlite3.Row-compatible mapping for DB-API tuple results."""

    __slots__ = ("_columns", "_values", "_index")

    def __init__(self, description, values):
        self._columns = tuple(column[0] for column in (description or ()))
        self._values = tuple(values)
        self._index = {name.lower(): index for index, name in enumerate(self._columns)}

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                key = self._index[key.lower()]
            except KeyError:
                raise IndexError(f"No item with that key: {key}") from None
        return self._values[key]

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return list(self._columns)


class _TursoCursor:
    """Preserve ARES's sqlite3.Row access pattern over DB-API tuple rows."""

    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def description(self):
        return self._cursor.description

    def _wrap(self, row):
        return None if row is None else _TursoRow(self.description, row)

    def fetchone(self):
        return self._wrap(self._cursor.fetchone())

    def fetchall(self):
        return [self._wrap(row) for row in self._cursor.fetchall()]

    def fetchmany(self, size=None):
        rows = self._cursor.fetchmany() if size is None else self._cursor.fetchmany(size)
        return [self._wrap(row) for row in rows]

    def __iter__(self):
        return self

    def __next__(self):
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class _TursoConnection:
    """Keep ARES's sqlite3-style row and connection behavior."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, parameters=()):
        return _TursoCursor(self._connection.execute(sql, parameters))

    def executemany(self, sql, parameters):
        return _TursoCursor(self._connection.executemany(sql, parameters))

    def cursor(self):
        return _TursoCursor(self._connection.cursor())

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False

    def __getattr__(self, name):
        return getattr(self._connection, name)


def database_target_from_env() -> str:
    """Resolve explicit local/Turso mode, preserving legacy auto-selection."""
    mode = os.getenv("ARES_DATABASE_MODE", "").strip().lower()
    url = os.getenv("ARES_DATABASE_URL", "").strip()
    if not mode:
        mode = "turso" if url else "local"
    if mode == "local":
        return os.getenv("ARES_DB_PATH", str(Path(__file__).resolve().parents[1] / "ares.sqlite"))
    if mode == "turso":
        if not url:
            raise RuntimeError("ARES_DATABASE_MODE=turso requires ARES_DATABASE_URL")
        if not os.getenv("TURSO_AUTH_TOKEN", "").strip():
            raise RuntimeError("ARES_DATABASE_MODE=turso requires TURSO_AUTH_TOKEN")
        if not url.startswith(("libsql://", "https://")):
            raise RuntimeError("ARES_DATABASE_URL must be a libsql:// or https:// Turso URL")
        return url
    raise ValueError("ARES_DATABASE_MODE must be 'local' or 'turso'")


def is_remote_database(database: str | Path) -> bool:
    value = str(database)
    return value.startswith(("libsql://", "https://", "http://"))


def connect_database(database: str | Path, timeout: int = 30):
    value = str(database)
    if is_remote_database(value):
        try:
            import turso_serverless
        except ImportError as exc:
            raise RuntimeError(
                "Turso is selected but the official turso_serverless driver is missing. "
                "Install runtime dependencies with: python -m pip install -r requirements.txt "
                "(using the same Python environment that runs Uvicorn)."
            ) from exc
        token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
        if not token:
            raise RuntimeError("TURSO_AUTH_TOKEN is required when ARES_DATABASE_URL is a remote URL")
        connection = turso_serverless.connect(value, auth_token=token)
        try:
            # SQLite-compatible databases do not guarantee foreign-key checks are
            # enabled by default. This PRAGMA is connection-scoped, so set it on
            # every remote connection before returning it to application code.
            connection.execute("PRAGMA foreign_keys=ON")
        except Exception:
            connection.close()
            raise
        return _TursoConnection(connection)

    conn = sqlite3.connect(value, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# Columns added to existing tables after their first release. CREATE TABLE IF NOT
# EXISTS never alters an existing table, so startup adds any that are missing.
ADDITIVE_COLUMNS = (
    ("flight_itinerary", "baggage_status", "TEXT NOT NULL DEFAULT 'unknown'"),
    ("flight_itinerary", "baggage_evidence_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("flight_itinerary", "friction_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("trip_cost_estimate", "flight_observed_at", "TEXT"),
    ("trip_cost_estimate", "accommodation_observed_at", "TEXT"),
    ("visa_source_observation", "registry_id",
     "TEXT REFERENCES visa_source_registry(id) ON DELETE SET NULL"),
    ("watchlist_item", "last_fares_json", "TEXT"),
    ("trip_itinerary", "flight_itinerary_id", "TEXT REFERENCES flight_itinerary(id) ON DELETE SET NULL"),
)


def add_missing_columns(conn) -> None:
    """Upgrade older databases in place; run after schema.sql has been applied."""
    existing: dict[str, set[str]] = {}
    for table, column, definition in ADDITIVE_COLUMNS:
        if table not in existing:
            existing[table] = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing[table]:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def execute_script(conn, script: str) -> None:
    """Execute ordinary DDL statements on SQLite or the remote Turso driver."""
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            buffer = ""
            if statement:
                if statement.upper().startswith("PRAGMA FOREIGN_KEYS"):
                    continue  # SQLite local mode enables this at connect time.
                conn.execute(statement)
    if buffer.strip():
        raise ValueError("Incomplete SQL statement in schema script")
