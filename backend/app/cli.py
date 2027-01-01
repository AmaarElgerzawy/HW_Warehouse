"""Server commands: python -m app.cli check-db | check-ad | setup-db | migrate | create-admin NAME | import-sqlite FILE"""
import argparse
import os
import sqlite3
import sys
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from . import ad, db
from .security import hash_password, temp_password


def create_admin(username: str, first_only: bool) -> None:
    password = temp_password()
    with db.tx() as conn:
        if first_only:
            conn.execute("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE")
            if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                print("The database already has users; no admin was created.")
                return
        conn.execute("""INSERT INTO users (username, full_name, password_hash, role, status, must_change_password)
                        VALUES (%s,%s,%s,'admin','active',true)""", (username.lower(), username, hash_password(password)))
    print(f"{username}  temporary password: {password}")


def import_sqlite(path: str) -> None:
    """Bring users and the audit log from the old warehouse.db. Old passwords are not kept."""
    source = Path(path).resolve()
    # Opening a WAL database, even read-only, leaves -wal and -shm files beside it. `immutable` avoids that, but may
    # only be used when there is no pending -wal file whose changes it would miss.
    pending = Path(f"{source}-wal")
    immutable = not (pending.exists() and pending.stat().st_size)
    old = sqlite3.connect(f"{source.as_uri()}?mode=ro{'&immutable=1' if immutable else ''}", uri=True)
    old.row_factory = sqlite3.Row
    leftover = [t for t in ("models", "devices", "other_items", "device_requests", "transactions")
                if old.execute(f"SELECT count(*) FROM {t}").fetchone()[0]]
    if leftover:
        sys.exit(f"Stopped: these old tables hold data this command does not move: {', '.join(leftover)}")
    issued = []
    with db.tx() as conn:
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            sys.exit("Stopped: the new database already has users")
        for u in old.execute("SELECT * FROM users ORDER BY id"):
            password = temp_password()
            conn.execute("""INSERT INTO users (username, full_name, password_hash, role, status, must_change_password, created_at)
                            VALUES (%s,%s,%s,%s,%s,true,%s)""",
                         (u["username"], u["full_name"], hash_password(password), u["role"], u["status"], u["created_at"]))
            issued.append((u["username"], password))
        logs = old.execute("SELECT action,target,details,username,user_role,ip_address,created_at FROM audit_log ORDER BY id").fetchall()
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO audit_log (action,target,details,username,user_role,ip_address,created_at)
                               VALUES (%s,%s,%s,%s,%s,%s,%s)""", [tuple(r) for r in logs])
    print(f"Imported {len(issued)} users and {len(logs)} audit records. Temporary passwords (shown once):")
    for username, password in issued:
        print(f"  {username}  {password}")


def setup_db() -> None:
    """Create the application's role and schema, connected as DB_ADMIN_USER. An existing role keeps its password."""
    role, schema = os.environ["DB_USER"], db.schema_name()
    try:
        with psycopg.connect(make_conninfo(db.database_url(), user=os.environ["DB_ADMIN_USER"],
                                           password=os.environ["DB_ADMIN_PASSWORD"])) as conn:
            if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                print(f"Role {role} already exists; its password was not changed")
            else:
                # Hashed here, so the password itself never reaches the database server's log.
                hashed = conn.pgconn.encrypt_password(os.environ["DB_PASSWORD"].encode(), role.encode(), b"scram-sha-256")
                conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), hashed.decode()))
            conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(conn.info.dbname), sql.Identifier(role)))
            conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION {}").format(
                sql.Identifier(schema), sql.Identifier(role)))
    except (psycopg.Error, RuntimeError) as exc:
        sys.exit(f"Failed: {exc}")
    print(f"Role {role} and schema {schema} are ready")


def check_db() -> None:
    """Report whether the configured database can be used. Changes nothing."""
    try:
        with psycopg.connect(db.database_url()) as conn:
            info = conn.info
            print(f"Connected to {info.host}:{info.port}/{info.dbname} as {info.user}, PostgreSQL {info.server_version // 10000}, "
                  f"{'encrypted' if info.pgconn.ssl_in_use else 'NOT encrypted'}")
            schema = db.schema_name()
            exists, may_use, may_create = conn.execute(
                """SELECT n.oid IS NOT NULL, coalesce(has_schema_privilege(n.oid, 'USAGE') AND has_schema_privilege(n.oid, 'CREATE'), false),
                          has_database_privilege(current_database(), 'CREATE')
                   FROM (SELECT 1) one LEFT JOIN pg_namespace n ON n.nspname = %s""", (schema,)).fetchone()
    except (psycopg.Error, RuntimeError) as exc:
        sys.exit(f"Failed: {exc}")
    if not (may_use if exists else may_create):
        sys.exit(f"Failed: no rights on schema {schema}. Run database/01_setup.sql")
    print(f"Schema {schema}: {'ready' if exists else 'will be created on first start'}")


def check_ad() -> None:
    """Report whether Active Directory can be used and who may sign in. Changes nothing."""
    if not ad.enabled():
        print("Active Directory is off (AD_SERVER is empty)")
        return
    try:
        people = ad.members()
    except ad.AdError as exc:
        sys.exit(f"Failed: {exc}")
    print(f"Active Directory works. {len(people)} people in '{os.environ['AD_GROUP']}' may sign in")
    for person in sorted(people, key=lambda p: p.username)[:20]:
        print(f"  {person.username}  {person.full_name}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-db")
    commands.add_parser("check-ad")
    commands.add_parser("setup-db")
    commands.add_parser("migrate")
    admin = commands.add_parser("create-admin")
    admin.add_argument("username")
    admin.add_argument("--first-only", action="store_true", help="do nothing if the database already has users")
    commands.add_parser("import-sqlite").add_argument("file")
    args = parser.parse_args()
    if args.command == "check-db":
        check_db()
        return
    if args.command == "check-ad":
        check_ad()
        return
    if args.command == "setup-db":
        setup_db()
        return
    db.migrate()
    db.open_pool()
    try:
        if args.command == "create-admin":
            create_admin(args.username, args.first_only)
        elif args.command == "import-sqlite":
            import_sqlite(args.file)
        else:
            print("Database is ready")
    finally:
        db.close_pool()


if __name__ == "__main__":
    main()
