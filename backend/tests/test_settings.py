"""The database address can be one URL or separate settings."""
import pytest
from psycopg.conninfo import conninfo_to_dict

from app import db

PARTS = {"DB_HOST": "db1,db2", "DB_PORT": "5433", "DB_NAME": "main", "DB_USER": "hw", "DB_PASSWORD": "a b'c\\d@/#"}


@pytest.fixture
def parts(monkeypatch):
    monkeypatch.delenv("DATABASE_URL")
    for key, value in PARTS.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("DB_SSLMODE", raising=False)


def test_separate_settings(parts):
    info = conninfo_to_dict(db.database_url())
    assert (info["host"], info["port"], info["dbname"], info["user"]) == ("db1,db2", "5433", "main", "hw")
    assert info["password"] == PARTS["DB_PASSWORD"]
    assert info["sslmode"] == "require" and info["target_session_attrs"] == "read-write"


def test_missing_setting_is_named(parts, monkeypatch):
    monkeypatch.delenv("DB_HOST")
    with pytest.raises(RuntimeError, match="DB_HOST"):
        db.database_url()


def test_url_wins(parts, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x@y/z")
    assert db.database_url() == "postgresql://x@y/z"
