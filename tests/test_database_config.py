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


def test_turso_serverless_connection_adapts_tuple_rows(monkeypatch):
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
            self.committed = False
            self.rolled_back = False
            self.executed = []
        def execute(self, sql, parameters=()):
            self.executed.append((sql, parameters))
            return FakeCursor()
        def executemany(self, sql, parameters):
            return FakeCursor()
        def cursor(self):
            return FakeCursor()
        def commit(self):
            self.committed = True
        def rollback(self):
            self.rolled_back = True
        def close(self):
            self.closed = True

    fake_connection = FakeConnection()
    fake_module = types.SimpleNamespace(
        connect=lambda *args, **kwargs: fake_connection
    )
    monkeypatch.setitem(sys.modules, "turso_serverless", fake_module)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "test-token")

    conn = connect_database("libsql://example.turso.io")
    row = conn.execute("SELECT id, name").fetchone()

    assert fake_connection.executed[0][0] == "PRAGMA foreign_keys=ON"
    assert row[0] == 7
    assert row["id"] == 7
    assert row["NAME"] == "ARES"
    assert row.keys() == ["id", "Name"]
    assert dict(row) == {"id": 7, "Name": "ARES"}
    assert conn.execute("SELECT id, name").fetchmany(1)[0]["name"] == "ARES"

    with conn:
        pass
    assert fake_connection.committed
    conn.close()
    assert fake_connection.closed
