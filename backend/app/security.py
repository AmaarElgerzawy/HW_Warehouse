"""Passwords, sessions, permissions and login throttling."""
import hashlib
import os
import secrets
from dataclasses import dataclass

from fastapi import Depends, Request

from . import ad
from .db import tx
from .errors import ApiError

COOKIE = "hw_session"
SESSION_DAYS = 7
MIN_PASSWORD = 8
ITERATIONS = int(os.environ.get("PBKDF2_ITERATIONS", "600000"))

ALL_PERMISSIONS = [
    "dashboard", "models", "inventory", "other", "requests", "workflow", "repair",
    "transactions", "stocktake", "warehouses", "reports", "installer", "audit",
]
DEFAULT_ROLE_PERMS = {
    "admin": list(ALL_PERMISSIONS),
    "store_repair": ["dashboard", "models", "inventory", "other", "workflow", "repair",
                     "transactions", "stocktake", "warehouses", "reports"],
    "installer": ["installer"],
}
# Managing accounts, importing and clearing stay with the admin role whatever permissions say.
ADMIN_ONLY = {"audit"}


@dataclass
class User:
    id: int
    username: str
    full_name: str
    role: str
    permissions: list[str]
    must_change_password: bool
    source: str
    ip: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def can(self, perm: str) -> bool:
        return self.is_admin or perm in self.permissions

    def public(self) -> dict:
        return {"id": self.id, "username": self.username, "full_name": self.full_name, "role": self.role,
                "permissions": self.permissions, "must_change_password": self.must_change_password,
                "source": self.source}


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), ITERATIONS)
    return f"pbkdf2${ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, rounds, salt, expected = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(rounds))
    except ValueError:
        return False
    return secrets.compare_digest(digest.hex(), expected)


# Verified against when the username is unknown, so timing does not reveal which names exist.
DUMMY_HASH = hash_password(secrets.token_hex(8))


def check_password_strength(password: str, username: str) -> None:
    if len(password) < MIN_PASSWORD or password.lower() == username.lower():
        raise ApiError(400, "weak_password", f"Password needs at least {MIN_PASSWORD} characters")


def temp_password() -> str:
    return secrets.token_urlsafe(9)


def resolve_permissions(role: str, stored: list[str] | None) -> list[str]:
    if role == "admin":
        return list(ALL_PERMISSIONS)
    perms = DEFAULT_ROLE_PERMS[role] if stored is None else stored
    return [p for p in ALL_PERMISSIONS if p in perms and p not in ADMIN_ONLY]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def client_ip(request: Request) -> str:
    # uvicorn already replaced this with X-Forwarded-For when the peer is a trusted proxy.
    return request.client.host if request.client else ""


def may_sign_in(row: dict) -> bool:
    """With AD on, only AD accounts and local admins (the way in when AD is down). With AD off, only local accounts."""
    return row["source"] == "ad" or row["role"] == "admin" if ad.enabled() else row["source"] == "local"


def make_user(row: dict, ip: str) -> User:
    return User(row["id"], row["username"], row["full_name"], row["role"],
                resolve_permissions(row["role"], row["permissions"]), row["must_change_password"], row["source"], ip)


def load_user(token: str | None, ip: str = "") -> User | None:
    if not token:
        return None
    with tx() as conn:
        row = conn.execute(
            """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = %s AND s.expires_at > now() AND u.status = 'active'""",
            (token_hash(token),),
        ).fetchone()
    return make_user(row, ip) if row and may_sign_in(row) else None


def signed_in(request: Request) -> User:
    """Any signed-in user, including one who still has to change a temporary password."""
    user = load_user(request.cookies.get(COOKIE), client_ip(request))
    if not user:
        raise ApiError(401, "unauthorized", "Please sign in")
    return user


def current_user(user: User = Depends(signed_in)) -> User:
    if user.must_change_password:
        raise ApiError(403, "must_change_password", "Change your temporary password first")
    return user


def require(*perms: str):
    """Allow a user holding any one of the permissions."""
    def check(user: User = Depends(current_user)) -> User:
        if not any(user.can(p) for p in perms):
            raise ApiError(403, "forbidden", "You do not have permission for this action")
        return user
    return check


def admin_only(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise ApiError(403, "forbidden", "Admin only")
    return user


def throttle(kind: str, username: str, ip: str, per_user: int, per_ip: int) -> None:
    """Count this attempt, then refuse if there were too many. Shared by all servers through the DB."""
    with tx() as conn:
        # Serialises attempts from one address so a parallel burst cannot slip past the count.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"throttle:{ip}",))
        conn.execute("DELETE FROM login_attempts WHERE at < now() - interval '1 day'")
        row = conn.execute(
            """SELECT count(*) AS by_ip, count(*) FILTER (WHERE username = %s) AS by_user
               FROM login_attempts WHERE kind = %s AND ip = %s AND at > now() - interval '15 minutes'""",
            (username, kind, ip),
        ).fetchone()
        blocked = row["by_ip"] >= per_ip or row["by_user"] >= per_user
        if not blocked:
            conn.execute("INSERT INTO login_attempts (kind, username, ip) VALUES (%s,%s,%s)", (kind, username, ip))
    if blocked:
        raise ApiError(429, "too_many_attempts", "Too many attempts. Try again in 15 minutes")
