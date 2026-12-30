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
