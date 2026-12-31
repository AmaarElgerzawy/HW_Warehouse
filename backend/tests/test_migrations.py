"""Later table changes reach databases that are already in use, exactly once."""
import psycopg
import pytest

from app import db


def test_new_file_runs_once(server, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    (tmp_path / "900_probe.sql").write_text("CREATE TABLE probe (n INT); INSERT INTO probe VALUES (1);")
    db.migrate()
    db.migrate()
    with db.tx() as conn:
        assert conn.execute("SELECT count(*) AS n FROM probe").fetchone()["n"] == 1


def test_failed_file_changes_nothing(server, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "MIGRATIONS", tmp_path)
    (tmp_path / "901_bad.sql").write_text("CREATE TABLE half (n INT); SELECT no_such_column;")
    with pytest.raises(psycopg.Error):
        db.migrate()
    with db.tx() as conn:
        assert conn.execute("SELECT to_regclass('half') AS t").fetchone()["t"] is None
        assert not conn.execute("SELECT 1 FROM schema_migrations WHERE name='901_bad.sql'").fetchone()
