"""Database connection factory: local SQLite or remote Turso/libSQL.

Set ARES_DATABASE_URL=libsql://... and TURSO_AUTH_TOKEN to use Turso.
Local development continues to use ARES_DB_PATH (SQLite).
"""
from __future__ import annotations
import os
import sqlite3
from pathlib import Path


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
            raise RuntimeError("Turso is selected but the libsql-py driver is missing. Install runtime dependencies with: python -m pip install -r requirements.txt (using the same Python environment that runs Uvicorn).") from exc
        token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
        if not token:
            raise RuntimeError("TURSO_AUTH_TOKEN is required when ARES_DATABASE_URL is a remote URL")
        conn = libsql.connect(database=value, auth_token=token)
        # libsql-py implements the Python DB-API and accepts sqlite3.Row.
        conn.row_factory = sqlite3.Row
        return conn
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
