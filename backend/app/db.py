"""PostgreSQL access. Every handler works inside `tx()`: commit on success, rollback on any error."""
import os
import re
from contextlib import contextmanager
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA_FILE = Path(__file__).with_name("schema.sql")
MIGRATIONS = Path(__file__).with_name("migrations")
_pool: ConnectionPool | None = None
# Development only; real environment variables win over the file.
load_dotenv(Path(__file__).parents[2] / ".env")


def database_url() -> str:
    """The connection string: DATABASE_URL if set, otherwise built from the separate DB_* settings."""
    url = os.environ.get("DATABASE_URL", "")
    if url:
        return url
    missing = [k for k in ("DB_HOST", "DB_NAME", "DB_USER", "DB_PASSWORD") if not os.environ.get(k)]
    if missing:
        raise RuntimeError(f"Database settings missing: {', '.join(missing)}. See .env.example")
    return make_conninfo(
        host=os.environ["DB_HOST"],
        port=os.environ.get("DB_PORT") or "5432",
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        sslmode=os.environ.get("DB_SSLMODE") or "require",
        connect_timeout=10,
        # With several hosts, skip read-only standbys.
        target_session_attrs="read-write",
    )


def schema_name() -> str:
    name = os.environ.get("DB_SCHEMA", "hw_warehouse")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,50}", name):
        raise RuntimeError("DB_SCHEMA must be a plain lowercase identifier")
    return name


def _configure(conn: psycopg.Connection) -> None:
    # Set after connecting (not through startup options) so poolers such as PgBouncer accept it.
    conn.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema_name())))
    conn.commit()


def open_pool() -> None:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            database_url(),
            min_size=1,
            max_size=int(os.environ.get("DB_POOL_SIZE", "10")),
            kwargs={"row_factory": dict_row},
            configure=_configure,
            check=ConnectionPool.check_connection,
            open=False,
        )
        _pool.open(wait=True, timeout=15)


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def tx():
    if _pool is None:
        raise RuntimeError("Database pool is not open")
    with _pool.connection() as conn:
        yield conn


def migrate() -> None:
    """Create the app's schema and tables. Safe to run repeatedly and from several servers at once."""
    with psycopg.connect(database_url()) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"migrate:{schema_name()}",))
        # Checked first so that a role without CREATE on the database can use a schema made by the DBA.
        if not conn.execute("SELECT 1 FROM pg_namespace WHERE nspname = %s", (schema_name(),)).fetchone():
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_name())))
        conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema_name())))
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations
                        (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())""")
        done = {name for name, in conn.execute("SELECT name FROM schema_migrations")}
        for file in sorted(MIGRATIONS.glob("*.sql")):
            if file.name not in done:
                conn.execute(file.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (file.name,))
