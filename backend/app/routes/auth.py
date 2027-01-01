import logging
import os
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, Request, Response

from .. import accounts, ad
from .. import security as sec
from ..common import Body, Name, audit, notify, users_with
from ..db import tx
from ..errors import ApiError
from ..events import publish

router = APIRouter()
log = logging.getLogger("hw.auth")
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") != "0"


class Login(Body):
    username: Name
    password: str


class Register(Body):
    username: Name
    full_name: Name
    password: str
    role: Literal["installer", "store_repair"] = "installer"


class ChangePassword(Body):
    current_password: str
    new_password: str


def start_session(conn, response: Response, user_id: int) -> None:
    token = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM sessions WHERE expires_at < now()")
    conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s,%s, now() + make_interval(days => %s))",
                 (sec.token_hash(token), user_id, sec.SESSION_DAYS))
    response.set_cookie(sec.COOKIE, token, max_age=sec.SESSION_DAYS * 86400, httponly=True, secure=COOKIE_SECURE,
                        samesite="strict", path="/")


def check_local(row: dict | None, password: str) -> dict | None:
    # Hashing is slow on purpose, so it runs with no database connection or lock held.
    valid = sec.verify_password(password, row["password_hash"] if row else sec.DUMMY_HASH)
    return row if row and valid and sec.may_sign_in(row) else None


def check_ad(username: str, password: str, ip: str) -> dict | None:
    try:
        person = ad.find(username)
        return accounts.link(person, ip) if person and ad.verify(person, password) else None
    except ad.AdError as exc:
        log.error("Active Directory sign-in failed: %s", exc)
        raise ApiError(503, "ad_down", "Active Directory is unavailable") from exc


@router.get("/auth/config")
def config():
    """What the sign-in page needs to know before anyone signs in."""
    return {"ad": ad.enabled()}


@router.post("/auth/login")
def login(body: Login, request: Request, response: Response):
    ip = sec.client_ip(request)
    username = ad.clean_username(body.username) if ad.enabled() else body.username.lower()
    sec.throttle("login", username, ip, per_user=8, per_ip=40)
    with tx() as conn:
        row = conn.execute("SELECT * FROM users WHERE lower(username) = %s", (username,)).fetchone()
    if ad.enabled() and not (row and row["source"] == "local" and row["role"] == "admin"):
        row = check_ad(username, body.password, ip)
    else:
        row = check_local(row, body.password)
    if not row:
        with tx() as conn:
            audit(conn, None, "LOGIN_FAILED", username, "Invalid credentials", ip)
        raise ApiError(401, "bad_login", "Invalid username or password")
    if row["status"] != "active":
        raise ApiError(403, f"account_{row['status']}", f"Account is {row['status']}")
    user = sec.make_user(row, ip)
    with tx() as conn:
        conn.execute("DELETE FROM login_attempts WHERE kind = 'login' AND username = %s AND ip = %s", (username, ip))
        start_session(conn, response, user.id)
        audit(conn, user, "LOGIN", user.username, "Successful sign-in")
    return {"user": user.public()}


@router.post("/auth/register", status_code=201)
def register(body: Register, request: Request):
    if ad.enabled():
        raise ApiError(403, "ad_account", "Accounts come from Active Directory")
    ip, username = sec.client_ip(request), body.username.lower()
    if len(username) < 3:
        raise ApiError(400, "invalid_input", "Username needs at least 3 characters")
    sec.check_password_strength(body.password, username)
    sec.throttle("register", username, ip, per_user=5, per_ip=5)
    password_hash = sec.hash_password(body.password)
    with tx() as conn:
        conn.execute("INSERT INTO users (username, full_name, password_hash, role, status) VALUES (%s,%s,%s,%s,'pending')",
                     (username, body.full_name, password_hash, body.role))
        audit(conn, None, "USER_REGISTER", username, f"Requested role: {body.role}", ip)
        notify(conn, users_with(conn, "audit"), "user_pending", {"username": username})
        publish(conn, "users")
    return {"ok": True}


@router.get("/auth/me")
def me(user: sec.User = Depends(sec.signed_in)):
    return {"user": user.public()}


@router.post("/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(sec.COOKIE)
    if token:
        with tx() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = %s", (sec.token_hash(token),))
    response.delete_cookie(sec.COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/change-password")
def change_password(body: ChangePassword, response: Response, user: sec.User = Depends(sec.signed_in)):
    if user.source == "ad":
        raise ApiError(400, "ad_account", "This password is managed in Active Directory")
    sec.throttle("password", user.username, user.ip, per_user=8, per_ip=40)
    with tx() as conn:
        stored = conn.execute("SELECT password_hash FROM users WHERE id = %s", (user.id,)).fetchone()["password_hash"]
    if not sec.verify_password(body.current_password, stored):
        raise ApiError(400, "bad_current_password", "Current password is wrong")
    if body.new_password == body.current_password:
        raise ApiError(400, "weak_password", "Choose a different password")
    sec.check_password_strength(body.new_password, user.username)
    new_hash = sec.hash_password(body.new_password)
    with tx() as conn:
        conn.execute("UPDATE users SET password_hash = %s, must_change_password = false WHERE id = %s", (new_hash, user.id))
        conn.execute("DELETE FROM sessions WHERE user_id = %s", (user.id,))
        start_session(conn, response, user.id)
        audit(conn, user, "PASSWORD_CHANGE", user.username, "Changed own password")
    return {"ok": True}
