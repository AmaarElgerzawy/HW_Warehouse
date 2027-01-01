"""Admin only: users, audit log, CSV import and clearing lists."""
import csv
import io
from datetime import date
from typing import Literal

import psycopg
from fastapi import APIRouter, Depends, Response

from .. import ad
from .. import security as sec
from ..common import (FAULTY, STATUSES, Body, Name, Page, Where, audit, change_stock, log_device, log_item, next_code,
                      refresh_low_stock)
from ..db import tx
from ..errors import ApiError, not_found
from ..events import publish
from .devices import stage_for

router = APIRouter(dependencies=[Depends(sec.admin_only)])
Role = Literal["admin", "store_repair", "installer"]
Target = Literal["devices", "inventory_models", "items", "other_models"]

TEMPLATES = {
    "inventory_models": (["name", "brand", "item_type", "alert_enabled", "min_stock", "description"],
                         ["Cisco ISR 4431", "Cisco", "Router", "1", "2", "Enterprise branch router"]),
    "other_models": (["name", "brand", "item_type", "alert_enabled", "min_stock", "description"],
                     ["Patch Cord CAT6 5m", "CommScope", "Cable", "1", "15", "5m blue CAT6 cable"]),
    "devices": (["barcode", "serial", "model_name", "item_name", "status", "warehouse", "location", "ios_version", "notes"],
                ["BC-20001", "SN20001XYZ", "Cisco ISR 4331", "Branch Router #1", "Tested / Working", "Main WH",
                 "Rack A / Shelf 2", "IOS XE 17.6.4", "Imported from Excel"]),
    "items": (["model_name", "name", "sku", "quantity", "unit", "warehouse", "location", "alert_enabled", "min_stock", "notes"],
              ["Patch Cord CAT6 3m", "Patch Cord CAT6 3m", "SKU-CAT6-NEW", "25", "PCS", "Main WH", "Bin C2", "1", "10",
               "Imported stock"]),
}


class NewUser(Body):
    username: Name
    full_name: Name
    password: str
    role: Role
    permissions: list[str]


class EditUser(Body):
    full_name: Name
    role: Role
    permissions: list[str]


class StatusIn(Body):
    status: Literal["active", "disabled"]


class ImportIn(Body):
    target: Target
    csv_text: str
    auto_create: bool = False


class ClearIn(Body):
    target: Literal["devices", "items", "inventory_models", "other_models", "requests", "transactions", "audit_log"]


def clean_perms(perms: list[str]) -> list[str]:
    return [p for p in sec.ALL_PERMISSIONS if p in perms]


def lock_user(conn, user_id: int) -> dict:
    # One lock for all account changes, so two admins cannot remove each other at the same moment.
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('hw:users'))")
    row = conn.execute("SELECT * FROM users WHERE id=%s", (user_id,)).fetchone()
    if not row:
        raise not_found("User")
    return row


def keep_an_admin(conn, user_id: int) -> None:
    # It must be a local one: an admin from AD cannot sign in while AD is down.
    if not conn.execute("""SELECT 1 FROM users WHERE role='admin' AND status='active' AND source='local' AND id<>%s""",
                        (user_id,)).fetchone():
        raise ApiError(409, "last_admin", "At least one active local admin must remain")


@router.get("/users")
def list_users():
    with tx() as conn:
        rows = conn.execute("""SELECT id, username, full_name, role, status, permissions, must_change_password, created_at, source
                               FROM users ORDER BY CASE status WHEN 'pending' THEN 1 WHEN 'active' THEN 2 ELSE 3 END, id""").fetchall()
    for r in rows:
        r["permissions"] = sec.resolve_permissions(r["role"], r["permissions"])
    return {"users": rows, "all_permissions": sec.ALL_PERMISSIONS, "role_defaults": sec.DEFAULT_ROLE_PERMS,
            "ad": ad.enabled()}


@router.post("/users", status_code=201)
def create_user(body: NewUser, user: sec.User = Depends(sec.admin_only)):
    if ad.enabled() and body.role != "admin":
        raise ApiError(400, "ad_account", "Accounts come from Active Directory. Only admins can be local")
    username = body.username.lower()
    if len(username) < 3:
        raise ApiError(400, "invalid_input", "Username needs at least 3 characters")
    sec.check_password_strength(body.password, username)
    password_hash = sec.hash_password(body.password)
    with tx() as conn:
        row = conn.execute("""INSERT INTO users (username, full_name, password_hash, role, status, permissions,
                                  must_change_password) VALUES (%s,%s,%s,%s,'active',%s,true) RETURNING id""",
                           (username, body.full_name, password_hash, body.role, clean_perms(body.permissions))).fetchone()
        audit(conn, user, "USER_CREATE", username, f"role={body.role}")
        publish(conn, "users")
    return row


@router.put("/users/{user_id}")
def edit_user(user_id: int, body: EditUser, user: sec.User = Depends(sec.admin_only)):
    with tx() as conn:
        target = lock_user(conn, user_id)
        if target["role"] == "admin" and body.role != "admin":
            keep_an_admin(conn, user_id)
        conn.execute("UPDATE users SET full_name=%s, role=%s, permissions=%s WHERE id=%s",
                     (body.full_name, body.role, clean_perms(body.permissions), user_id))
        audit(conn, user, "USER_UPDATED", target["username"], f"role={body.role}, perms={','.join(body.permissions)}")
        publish(conn, "users")
    return {"ok": True}


@router.put("/users/{user_id}/status")
def set_status(user_id: int, body: StatusIn, user: sec.User = Depends(sec.admin_only)):
    with tx() as conn:
        target = lock_user(conn, user_id)
        if body.status == "disabled":
            keep_an_admin(conn, user_id)
            conn.execute("DELETE FROM sessions WHERE user_id=%s", (user_id,))
        conn.execute("UPDATE users SET status=%s WHERE id=%s", (body.status, user_id))
        audit(conn, user, "USER_STATUS", target["username"], f"{target['status']} -> {body.status}")
        publish(conn, "users")
    return {"ok": True}


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: int, user: sec.User = Depends(sec.admin_only)):
    """Issue a random one-time password. It is shown to the admin once and must be changed at sign-in."""
    password = sec.temp_password()
    password_hash = sec.hash_password(password)
    with tx() as conn:
        target = lock_user(conn, user_id)
        if target["source"] == "ad":
            raise ApiError(400, "ad_account", "This password is managed in Active Directory")
        conn.execute("UPDATE users SET password_hash=%s, must_change_password=true WHERE id=%s", (password_hash, user_id))
        conn.execute("DELETE FROM sessions WHERE user_id=%s", (user_id,))
        audit(conn, user, "PASSWORD_RESET", target["username"], "Temporary password issued")
    return {"password": password}


@router.delete("/users/{user_id}")
def delete_user(user_id: int, user: sec.User = Depends(sec.admin_only)):
    with tx() as conn:
        target = lock_user(conn, user_id)
        if user_id == user.id:
            raise ApiError(400, "own_account", "You cannot delete your own account")
        keep_an_admin(conn, user_id)
        if conn.execute("""SELECT 1 FROM devices WHERE assigned_to=%s
                           UNION ALL SELECT 1 FROM requests WHERE requested_by=%s AND status IN ('pending','approved')""",
                        (user_id, user_id)).fetchone():
            raise ApiError(409, "in_use", "This user still holds devices or open requests. Disable the account instead")
        conn.execute("DELETE FROM users WHERE id=%s", (user_id,))
        audit(conn, user, "USER_DELETE", target["username"])
        publish(conn, "users")
    return {"ok": True}


@router.get("/audit-log")
def audit_log(search: str = "", start: date | None = None, end: date | None = None, page: Page = Depends()):
    where = Where()
    where.search(search, "action", "target", "details", "username", "ip_address")
    where.dates("created_at", start, end)
    with tx() as conn:
        return page.fetch(conn, "SELECT * FROM audit_log" + where.sql, where.params, "id DESC")


@router.get("/import/template.csv")
def template(target: Target):
    buf = io.StringIO()
    csv.writer(buf).writerows(TEMPLATES[target])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="template_{target}.csv"'})


class Importer:
    """Imports rows one by one. A bad row is reported and skipped without losing the others."""

    def __init__(self, conn, user: sec.User, auto_create: bool):
        self.conn, self.user, self.auto = conn, user, auto_create
        self.code = ""

    def flag(self, row: dict) -> bool:
        return row.get("alert_enabled", "").lower() in ("1", "true", "yes", "on")

    def number(self, row: dict, key: str) -> int:
        value = int(row.get(key) or 0)
        if not 0 <= value <= 1_000_000:
            raise ValueError(f"'{key}' is out of range")
        return value

    def need(self, row: dict, *keys: str) -> list[str]:
        missing = [k for k in keys if not row.get(k)]
        if missing:
            raise ValueError(f"Missing {', '.join(missing)}")
        return [row[k] for k in keys]

    def find(self, table: str, name: str, extra: dict) -> int:
        condition = "".join(f" AND {k}=%s" for k in extra)
        row = self.conn.execute(f"SELECT id FROM {table} WHERE lower(name)=lower(%s){condition}",
                                (name, *extra.values())).fetchone()
        if row:
            return row["id"]
        if not self.auto:
            raise ValueError(f"'{name}' not found in {table}")
        columns = ["name", *extra]
        return self.conn.execute(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(['%s'] * len(columns))}) RETURNING id",
            (name, *extra.values())).fetchone()["id"]

    def place(self, row: dict) -> tuple[int, int | None, str]:
        warehouse = row.get("warehouse") or "Main WH"
        warehouse_id = self.find("warehouses", warehouse, {})
        location = row.get("location")
        return warehouse_id, self.find("locations", location, {"warehouse_id": warehouse_id}) if location else None, warehouse

    def model(self, row: dict, category: str) -> None:
        name, = self.need(row, "name")
        self.conn.execute("""INSERT INTO models (name, category_type, brand, item_type, alert_enabled, min_stock, description)
                             VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                          (name, category, row.get("brand", ""), row.get("item_type", ""), self.flag(row),
                           self.number(row, "min_stock"), row.get("description", "")))

    def inventory_models(self, row: dict) -> None:
        self.model(row, "inventory")

    def other_models(self, row: dict) -> None:
        self.model(row, "other")

    def devices(self, row: dict) -> None:
        barcode, serial, model_name = self.need(row, "barcode", "serial", "model_name")
        status = row.get("status") or "Tested / Working"
        if status not in STATUSES:
            raise ValueError(f"Unknown status '{status}'")
        model_id = self.find("models", model_name, {"category_type": "inventory"})
        warehouse_id, location_id, warehouse = self.place(row)
        self.code = self.code or next_code(self.conn, "RCV")
        dev = self.conn.execute(
            """INSERT INTO devices (barcode, serial, model_id, item_name, status, workflow_stage, warehouse_id, location_id,
                   ios_version, notes, last_code) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (barcode, serial, model_id, row.get("item_name", ""), status, stage_for(status), warehouse_id, location_id,
             row.get("ios_version", ""), row.get("notes", ""), self.code)).fetchone()
        log_device(self.conn, self.user, self.code, "IMP", {**dev, "model_name": model_name, "warehouse": warehouse},
                   "CSV", status, is_fault=status in FAULTY)

    def items(self, row: dict) -> None:
        model_name, = self.need(row, "model_name")
        quantity = self.number(row, "quantity")
        model_id = self.find("models", model_name, {"category_type": "other"})
        warehouse_id, location_id, warehouse = self.place(row)
        item = self.conn.execute(
            """INSERT INTO items (model_id, name, sku, unit, alert_enabled, min_stock, notes)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (model_id, row.get("name") or model_name, row.get("sku") or None, row.get("unit") or "PCS", self.flag(row),
             self.number(row, "min_stock"), row.get("notes", ""))).fetchone()
        before, after = change_stock(self.conn, item["id"], warehouse_id, quantity)
        self.conn.execute("UPDATE item_stock SET location_id=%s WHERE item_id=%s AND warehouse_id=%s",
                          (location_id, item["id"], warehouse_id))
        self.code = self.code or next_code(self.conn, "RST")
        log_item(self.conn, self.user, self.code, "IMP", {**item, "model_name": model_name}, warehouse, quantity, before, after)


@router.post("/import")
def run_import(body: ImportIn, user: sec.User = Depends(sec.admin_only)):
    reader = csv.DictReader(io.StringIO(body.csv_text.lstrip("\ufeff").strip()))
    inserted, errors = 0, []
    with tx() as conn:
        importer = Importer(conn, user, body.auto_create)
        handle = getattr(importer, body.target)
        for line, raw in enumerate(reader, start=2):
            row = {(k or "").strip().lower(): v.strip() for k, v in raw.items() if isinstance(v, str)}
            if not any(row.values()):
                continue
            code_before = importer.code
            try:
                with conn.transaction():
                    handle(row)
                inserted += 1
            except psycopg.errors.UniqueViolation:
                errors.append(f"Row {line}: already exists")
                importer.code = code_before
            except (ValueError, psycopg.DataError) as exc:
                errors.append(f"Row {line}: {exc}")
                importer.code = code_before
        refresh_low_stock(conn)
        audit(conn, user, "DATA_IMPORT", body.target, f"inserted={inserted}, skipped={len(errors)}")
        publish(conn, "import")
    return {"inserted": inserted, "skipped": len(errors), "errors": errors[:50]}


@router.post("/admin/clear")
def clear(body: ClearIn, user: sec.User = Depends(sec.admin_only)):
    tables = {
        "devices": ["DELETE FROM devices"],
        "items": ["DELETE FROM items"],
        "inventory_models": ["DELETE FROM devices", "DELETE FROM models WHERE category_type='inventory'"],
        "other_models": ["DELETE FROM items", "DELETE FROM models WHERE category_type='other'"],
        "requests": ["DELETE FROM requests"],
        "transactions": ["DELETE FROM transactions"],
        "audit_log": ["DELETE FROM audit_log"],
    }
    with tx() as conn:
        # Open requests hold stock, so clearing under them would lose track of it.
        if body.target not in ("transactions", "audit_log") and conn.execute(
                "SELECT 1 FROM requests WHERE status IN ('pending','approved') LIMIT 1").fetchone():
            raise ApiError(409, "open_requests", "Finish or cancel the open requests first")
        deleted = sum(conn.execute(statement).rowcount for statement in tables[body.target])
        audit(conn, user, "LIST_CLEARED", body.target, f"Cleared {deleted} record(s)")
        publish(conn, "clear")
    return {"deleted": deleted}
