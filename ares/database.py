"""Database connection factory: local SQLite or remote Turso/libSQL.

Set ARES_DATABASE_URL=libsql://... and TURSO_AUTH_TOKEN to use Turso.
Local development continues to use ARES_DB_PATH (SQLite).
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any, Iterator


class _LibSQLRow:
    """sqlite3.Row-compatible result wrapper for libsql-py tuple rows."""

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
        # Match sqlite3.Row iteration semantics: values, not column names.
        return iter(self._values)

    def __len__(self):
        return len(self._values)

    def keys(self):
        return list(self._columns)


class _LibSQLCursor:
    """Adapt libsql-py's tuple-returning cursor to sqlite3.Row-style results."""

    def __init__(self, cursor):
        self._cursor = cursor

    @property
    def description(self):
        return self._cursor.description

    def _wrap(self, row):
        return None if row is None else _LibSQLRow(self.description, row)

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


class _LibSQLConnection:
    """Small DB-API adapter; libsql-py currently does not implement row_factory."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, parameters=()):
        return _LibSQLCursor(self._connection.execute(sql, parameters))

    def executemany(self, sql, parameters):
        return _LibSQLCursor(self._connection.executemany(sql, parameters))

    def cursor(self):
        return _LibSQLCursor(self._connection.cursor())

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return self._connection.__exit__(exc_type, exc_value, traceback)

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
            import libsql
        except ImportError as exc:
            raise RuntimeError(
                "Turso is selected but the libsql-py driver is missing. Install runtime "
                "dependencies with: python -m pip install -r requirements.txt "
                "(using the same Python environment that runs Uvicorn)."
            ) from exc
        token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
        if not token:
            raise RuntimeError("TURSO_AUTH_TOKEN is required when ARES_DATABASE_URL is a remote URL")
        connection = libsql.connect(database=value, auth_token=token)
        return _LibSQLConnection(connection)

    conn = sqlite3.connect(value, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def execute_script(conn, script: str) -> None:
    """Execute a schema script on SQLite or remote libSQL.

    The project schema contains ordinary DDL statements (no trigger bodies), so
    splitting on semicolons is safe and works with remote clients lacking executescript.
    """
    buffer = ""
    for line in script.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            buffer = ""
            if statement:
                if statement.upper().startswith("PRAGMA FOREIGN_KEYS"):
                    continue  # local connections enable this at connect time; remote server enforces FK policy
                conn.execute(statement)
    if buffer.strip():
        raise ValueError("Incomplete SQL statement in schema script")
