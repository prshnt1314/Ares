import pytest
from ares.database import database_target_from_env


def test_local_database_mode_uses_sqlite_path(monkeypatch, tmp_path):
    monkeypatch.setenv("ARES_DATABASE_MODE", "local")
    monkeypatch.setenv("ARES_DB_PATH", str(tmp_path / "local.sqlite"))
    monkeypatch.setenv("ARES_DATABASE_URL", "libsql://ignored.example")
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    assert database_target_from_env() == str(tmp_path / "local.sqlite")


def test_turso_database_mode_requires_url_and_token(monkeypatch):
    monkeypatch.setenv("ARES_DATABASE_MODE", "turso")
    monkeypatch.setenv("ARES_DATABASE_URL", "libsql://ares-example.turso.io")
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "test-token")
    assert database_target_from_env() == "libsql://ares-example.turso.io"
    monkeypatch.delenv("TURSO_AUTH_TOKEN")
    with pytest.raises(RuntimeError, match="TURSO_AUTH_TOKEN"):
        database_target_from_env()


def test_database_mode_rejects_unknown_value(monkeypatch):
    monkeypatch.setenv("ARES_DATABASE_MODE", "cloud")
    with pytest.raises(ValueError, match="ARES_DATABASE_MODE"):
        database_target_from_env()


def test_turso_connection_wraps_tuple_rows_as_named_rows(monkeypatch):
    import sys
    import types
    from ares.database import connect_database

    class FakeCursor:
        description = (("id",), ("Name",))
        def __init__(self):
            self.rows = [(7, "ARES"), (8, "Turso")]
        def fetchone(self):
            return self.rows.pop(0) if self.rows else None
        def fetchall(self):
            rows, self.rows = self.rows, []
            return rows
        def fetchmany(self, size=1):
            rows, self.rows = self.rows[:size], self.rows[size:]
            return rows

    class FakeConnection:
        def __init__(self):
            self.closed = False
        def execute(self, sql, parameters=()):
            return FakeCursor()
        def executemany(self, sql, parameters):
            return FakeCursor()
        def cursor(self):
            return FakeCursor()
        def commit(self):
            pass
        def rollback(self):
            pass
        def close(self):
            self.closed = True
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False

    fake_connection = FakeConnection()
    fake_libsql = types.SimpleNamespace(
        connect=lambda **kwargs: fake_connection
    )
    monkeypatch.setitem(sys.modules, "libsql", fake_libsql)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "test-token")

    conn = connect_database("libsql://example.turso.io")
    row = conn.execute("SELECT id, name").fetchone()

    assert row[0] == 7
    assert row["id"] == 7
    assert row["NAME"] == "ARES"
    assert row.keys() == ["id", "Name"]
    assert dict(row) == {"id": 7, "Name": "ARES"}
    assert conn.execute("SELECT id, name").fetchmany(1)[0]["name"] == "ARES"
    conn.close()
    assert fake_connection.closed
