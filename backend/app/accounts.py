"""Links Active Directory people to accounts here. AD decides who may sign in; roles and permissions live here."""
import logging
import threading

import psycopg
from psycopg import Connection
from psycopg_pool import PoolTimeout

from . import ad
from .common import audit, notify, users_with
from .db import tx
from .events import publish

log = logging.getLogger("hw.accounts")
CHECK_EVERY = 300
# The password hash of accounts whose password is in AD. It matches nothing.
NO_PASSWORD = "!"


def _account(conn: Connection, person: ad.Person, ip: str = "") -> dict | None:
    """The account of this AD person, made if needed. None if a local admin has that name. Needs the hw:users lock."""
    row = conn.execute("SELECT * FROM users WHERE ad_guid = %s", (person.guid,)).fetchone()
    if row and row["username"] == person.username:
        return row
    holder = conn.execute("SELECT * FROM users WHERE lower(username) = %s", (person.username,)).fetchone()
    if holder and holder["source"] == "local" and holder["role"] == "admin":
        return None
    if holder:
        conn.execute("DELETE FROM sessions WHERE user_id = %s", (holder["id"],))
        if row or holder["source"] == "ad":
            # The name now belongs to someone else in AD, who must not inherit the old account.
            conn.execute("UPDATE users SET username = username || '~' || id WHERE id = %s", (holder["id"],))
            holder = None
    if row:
        row = conn.execute("UPDATE users SET username = %s WHERE id = %s RETURNING *", (person.username, row["id"])).fetchone()
        audit(conn, None, "USER_RENAMED", person.username, "Renamed in Active Directory", ip)
    elif holder:
        # A local account from before AD: keep its history and permissions, but let an admin confirm it is them.
        row = conn.execute("""UPDATE users SET source = 'ad', ad_guid = %s, password_hash = %s, must_change_password = false,
                                  status = CASE status WHEN 'disabled' THEN 'disabled' ELSE 'pending' END
                              WHERE id = %s RETURNING *""", (person.guid, NO_PASSWORD, holder["id"])).fetchone()
        audit(conn, None, "USER_LINKED", person.username, "Local account linked to Active Directory", ip)
    else:
        row = conn.execute("""INSERT INTO users (username, full_name, password_hash, role, status, source, ad_guid)
                              VALUES (%s,%s,%s,'installer','pending','ad',%s) RETURNING *""",
                           (person.username, person.full_name, NO_PASSWORD, person.guid)).fetchone()
        audit(conn, None, "USER_REGISTER", person.username, "Added from Active Directory", ip)
    publish(conn, "users")
    return row


def _lock(conn: Connection) -> None:
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('hw:users'))")


def link(person: ad.Person, ip: str) -> dict | None:
    """The account of someone signing in. Admins are told once that a person is waiting for approval."""
    with tx() as conn:
        _lock(conn)
        row = _account(conn, person, ip)
        if row and row["status"] == "pending" and not conn.execute(
                "SELECT 1 FROM notifications WHERE kind = 'user_pending' AND params->>'username' = %s",
                (person.username,)).fetchone():
            notify(conn, users_with(conn, "audit"), "user_pending", {"username": person.username})
            publish(conn, "users")
    return row


def sync() -> None:
    """List every group member here, waiting for approval, and end the sessions of people no longer allowed."""
    people = ad.members()
    with tx() as conn:
        _lock(conn)
        for person in people:
            _account(conn, person)
        gone = conn.execute("""DELETE FROM sessions s USING users u
                               WHERE u.id = s.user_id AND u.source = 'ad' AND u.ad_guid <> ALL(%s)
                               RETURNING u.username""", ([person.guid for person in people],)).fetchall()
        for username in sorted({row["username"] for row in gone}):
            audit(conn, None, "AD_SIGNED_OUT", username, "No longer allowed by Active Directory")


class Watcher:
    """Runs sync at start and then repeatedly while the server runs. If AD is down, people stay signed in until it answers."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if ad.enabled():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="ad-watch", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
            self._thread = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                sync()
            except (ad.AdError, psycopg.Error, PoolTimeout) as exc:
                log.warning("Could not read the Active Directory group: %s", exc)
            except Exception:
                log.exception("Active Directory sync failed")
            self._stop.wait(CHECK_EVERY)


watcher = Watcher()
