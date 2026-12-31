"""Serialized devices: list, edit, history, photos."""
import base64
import binascii
import csv
import io
from typing import Literal

from fastapi import APIRouter, Depends, Response

from ..common import (DEVICE_SELECT, FAULTY, Body, Ids, Name, Page, Text, Where, audit, check_location, lock_devices,
                      log_device, next_code, refresh_low_stock, warehouse_name)
from ..db import tx
from ..errors import ApiError, not_found
from ..events import publish
from ..security import User, current_user, require

router = APIRouter()
Status = Literal["Under Test", "Tested / Working", "In Operation", "Faulty / Problem", "Under Repair", "Damaged / Scrap"]
MAX_PHOTO = 3 * 1024 * 1024
SIGNATURES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}
AT_HOME = ("IN_STORE", "IN_REPAIR")


class DeviceIn(Body):
    barcode: Name
    serial: Name
    model_id: int
    item_name: Text = ""
    status: Status = "Tested / Working"
    warehouse_id: int
    location_id: int | None = None
    ios_version: Text = ""
    fault_description: Text = ""
    notes: Text = ""


class BulkIn(Body):
    device_ids: Ids
    status: Status | None = None
    warehouse_id: int | None = None
    location_id: int | None = None
    notes: Text = ""


class PhotoIn(Body):
    kind: Literal["fault", "install", "other"]
    caption: Text = ""
    data: str


def stage_for(status: str) -> str:
    return "IN_REPAIR" if status in FAULTY else "INSTALLED" if status == "In Operation" else "IN_STORE"


def csv_cell(value) -> str:
    """Stop spreadsheet programs from running a stored value as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def device_filter(search: str = "", model_id: int | None = None, status: str = "", warehouse_id: int | None = None,
                  stage: str = "") -> Where:
    where = Where()
    where.search(search, "d.barcode", "d.serial", "d.item_name", "m.name", "d.notes", "l.name", "d.site_name")
    for column, value in (("d.model_id", model_id), ("d.status", status), ("d.warehouse_id", warehouse_id),
                          ("d.workflow_stage", stage)):
        if value:
            where.add(f"{column} = %s", value)
    return where


def require_model(conn, model_id: int, category: str) -> str:
    row = conn.execute("SELECT name FROM models WHERE id=%s AND category_type=%s", (model_id, category)).fetchone()
    if not row:
        raise ApiError(400, "bad_model", "Choose a model from the right category")
    return row["name"]


def visible_device(conn, user: User, device_id: int) -> dict:
    """Store staff see every device; an installer sees only what is in their custody."""
    dev = conn.execute(DEVICE_SELECT + " WHERE d.id=%s", (device_id,)).fetchone()
    if not dev or not (user.can("inventory") or user.can("workflow") or user.can("repair")
                       or (user.can("installer") and dev["assigned_to"] == user.id)):
        raise not_found("Device")
    return dev


@router.get("/devices")
def list_devices(where: Where = Depends(device_filter), page: Page = Depends(),
                 _: User = Depends(require("inventory", "workflow"))):
    with tx() as conn:
        return page.fetch(conn, DEVICE_SELECT + where.sql, where.params, "id DESC")


@router.get("/devices/export.csv")
def export_devices(where: Where = Depends(device_filter), _: User = Depends(require("inventory"))):
    with tx() as conn:
        rows = conn.execute(DEVICE_SELECT + where.sql + " ORDER BY d.id DESC", where.params).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Barcode", "Serial", "Model", "Item Name", "Status", "Stage", "Warehouse", "Location", "Site",
                     "Assigned To", "IOS Version", "Last Code", "Notes", "Updated At"])
    for r in rows:
        writer.writerow([csv_cell(r[k]) for k in ("barcode", "serial", "model_name", "item_name", "status",
                                                 "workflow_stage", "warehouse", "location", "site_name",
                                                 "assigned_name", "ios_version", "last_code", "notes", "updated_at")])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="hw_inventory.csv"'})


@router.get("/devices/lookup")
def lookup(code: str, user: User = Depends(current_user)):
    """Find one device from a scanned barcode or serial."""
    with tx() as conn:
        row = conn.execute("SELECT id FROM devices WHERE lower(barcode)=lower(%s) OR lower(serial)=lower(%s) LIMIT 1",
                           (code.strip(), code.strip())).fetchone()
        if not row:
            raise not_found("Device")
        return {"device": visible_device(conn, user, row["id"])}


@router.get("/devices/{device_id}")
def device_detail(device_id: int, user: User = Depends(current_user)):
    with tx() as conn:
        dev = visible_device(conn, user, device_id)
        history = conn.execute("""SELECT t.*, r.req_code FROM transactions t LEFT JOIN requests r ON r.id = t.request_id
                                  WHERE t.device_id=%s ORDER BY t.id DESC""", (device_id,)).fetchall()
        photos = conn.execute("""SELECT id, kind, caption, uploaded_by, created_at FROM photos
                                 WHERE device_id=%s ORDER BY id DESC""", (device_id,)).fetchall()
    summary = {
        "faults": sum(1 for h in history if h["is_fault"]),
        "repairs": sum(1 for h in history if h["tx_type"] == "RPR" and h["to_state"] == "Tested / Working"),
        "installs": sum(1 for h in history if h["tx_type"] == "INS"),
    }
    return {"device": dev, "history": history, "photos": photos, "summary": summary}


@router.post("/devices", status_code=201)
def create_device(body: DeviceIn, user: User = Depends(require("inventory"))):
    with tx() as conn:
        model = require_model(conn, body.model_id, "inventory")
        warehouse = warehouse_name(conn, body.warehouse_id)
        check_location(conn, body.warehouse_id, body.location_id)
        code = next_code(conn, "RCV")
        row = conn.execute(
            """INSERT INTO devices (barcode, serial, model_id, item_name, status, workflow_stage, warehouse_id,
                   location_id, ios_version, fault_description, notes, last_code)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (body.barcode, body.serial, body.model_id, body.item_name, body.status, stage_for(body.status),
             body.warehouse_id, body.location_id, body.ios_version, body.fault_description, body.notes, code)).fetchone()
        log_device(conn, user, code, "ADD", {**row, "model_name": model, "warehouse": warehouse}, "NEW", body.status,
                   body.notes, is_fault=body.status in FAULTY)
        refresh_low_stock(conn)
        audit(conn, user, "DEVICE_CREATE", body.barcode, f"serial={body.serial}, model={model}")
        publish(conn, "devices")
    return {"id": row["id"], "code": code}


def apply_status(dev: dict, status: str) -> str:
    """The stage after a manual status edit. Devices outside the store change through the workflow only."""
    if status == dev["status"]:
        return dev["workflow_stage"]
    if dev["workflow_stage"] not in AT_HOME:
        raise ApiError(409, "bad_stage", "Use the workflow actions for a device that is not in the store",
                       [dev["barcode"]])
    return stage_for(status)


@router.put("/devices/{device_id}")
def update_device(device_id: int, body: DeviceIn, user: User = Depends(require("inventory"))):
    with tx() as conn:
        dev = lock_devices(conn, [device_id])[0]
        model = require_model(conn, body.model_id, "inventory")
        stage = apply_status(dev, body.status)
        if (body.warehouse_id != dev["warehouse_id"] or body.model_id != dev["model_id"]) and dev["workflow_stage"] not in AT_HOME:
            raise ApiError(409, "bad_stage", "This device is not in the store", [dev["barcode"]])
        warehouse = warehouse_name(conn, body.warehouse_id, active_only=body.warehouse_id != dev["warehouse_id"])
        check_location(conn, body.warehouse_id, body.location_id)
        conn.execute(
            """UPDATE devices SET barcode=%s, serial=%s, model_id=%s, item_name=%s, status=%s, workflow_stage=%s,
                   warehouse_id=%s, location_id=%s, ios_version=%s, fault_description=%s, notes=%s, updated_at=now()
               WHERE id=%s""",
            (body.barcode, body.serial, body.model_id, body.item_name, body.status, stage, body.warehouse_id,
             body.location_id, body.ios_version, body.fault_description, body.notes, device_id))
        after = {**dev, "barcode": body.barcode, "serial": body.serial, "model_id": body.model_id, "model_name": model,
                 "warehouse": warehouse}
        record_changes(conn, user, dev, after, body.status, body.notes)
        refresh_low_stock(conn)
        audit(conn, user, "DEVICE_UPDATE", body.barcode, f"serial={body.serial}, status={body.status}")
        publish(conn, "devices")
    return {"ok": True}


def record_changes(conn, user: User, before: dict, after: dict, status: str, notes: str, code: str = "") -> None:
    moved, changed = after["warehouse"] != before["warehouse"], status != before["status"]
    if not (moved or changed):
        return
    code = code or next_code(conn, "ADJ")
    if moved:
        log_device(conn, user, code, "TRF", after, before["warehouse"], after["warehouse"], notes)
    if changed:
        log_device(conn, user, code, "ADJ", after, before["status"], status, notes,
                   is_fault=status in FAULTY and before["status"] not in FAULTY)
    conn.execute("UPDATE devices SET last_code=%s WHERE id=%s", (code, before["id"]))


@router.post("/devices/bulk")
def bulk_update(body: BulkIn, user: User = Depends(require("inventory"))):
    if body.status is None and body.warehouse_id is None:
        raise ApiError(400, "invalid_input", "Choose a status or a warehouse")
    with tx() as conn:
        devices = lock_devices(conn, body.device_ids)
        code = next_code(conn, "ADJ")
        target = warehouse_name(conn, body.warehouse_id) if body.warehouse_id else None
        if body.warehouse_id:
            check_location(conn, body.warehouse_id, body.location_id)
        for dev in devices:
            status = body.status or dev["status"]
            stage = apply_status(dev, status)
            if target and dev["workflow_stage"] not in AT_HOME:
                raise ApiError(409, "bad_stage", "This device is not in the store", [dev["barcode"]])
            conn.execute("""UPDATE devices SET status=%s, workflow_stage=%s, warehouse_id=%s, location_id=%s,
                                updated_at=now() WHERE id=%s""",
                         (status, stage, body.warehouse_id or dev["warehouse_id"],
                          body.location_id if body.warehouse_id else dev["location_id"], dev["id"]))
            record_changes(conn, user, dev, {**dev, "warehouse": target or dev["warehouse"]}, status, body.notes, code)
        refresh_low_stock(conn)
        audit(conn, user, "BULK_UPDATE", code, f"Updated {len(devices)} devices")
        publish(conn, "devices")
    return {"code": code, "count": len(devices)}


@router.delete("/devices/{device_id}")
def delete_device(device_id: int, user: User = Depends(require("inventory"))):
    with tx() as conn:
        dev = lock_devices(conn, [device_id])[0]
        if dev["workflow_stage"] == "RESERVED":
            raise ApiError(409, "bad_stage", "This device is reserved for a request", [dev["barcode"]])
        code = next_code(conn, "ADJ")
        log_device(conn, user, code, "DEL", dev, dev["status"], "DELETED")
        conn.execute("DELETE FROM devices WHERE id=%s", (device_id,))
        refresh_low_stock(conn)
        audit(conn, user, "DEVICE_DELETE", dev["barcode"], f"serial={dev['serial']} ({dev['model_name']})")
        publish(conn, "devices")
    return {"code": code}


@router.post("/devices/{device_id}/photos", status_code=201)
def add_photo(device_id: int, body: PhotoIn, user: User = Depends(current_user)):
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(400, "bad_photo", "The photo could not be read") from None
    mime = next((m for sig, m in SIGNATURES.items() if data.startswith(sig)), None)
    if not mime or len(data) > MAX_PHOTO:
        raise ApiError(400, "bad_photo", "Use a JPEG or PNG photo up to 3 MB")
    with tx() as conn:
        dev = visible_device(conn, user, device_id)
        row = conn.execute("""INSERT INTO photos (device_id, kind, mime, data, caption, uploaded_by)
                              VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                           (device_id, body.kind, mime, data, body.caption, user.username)).fetchone()
        audit(conn, user, "PHOTO_ADD", dev["barcode"], body.kind)
        publish(conn, "devices")
    return row


@router.get("/photos/{photo_id}")
def get_photo(photo_id: int, user: User = Depends(current_user)):
    with tx() as conn:
        row = conn.execute("SELECT device_id, mime, data FROM photos WHERE id=%s", (photo_id,)).fetchone()
        if not row:
            raise not_found("Photo")
        visible_device(conn, user, row["device_id"])
    return Response(row["data"], media_type=row["mime"], headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/photos/{photo_id}")
def delete_photo(photo_id: int, user: User = Depends(require("inventory"))):
    with tx() as conn:
        if not conn.execute("DELETE FROM photos WHERE id=%s RETURNING id", (photo_id,)).fetchone():
            raise not_found("Photo")
        audit(conn, user, "PHOTO_DELETE", f"#{photo_id}")
        publish(conn, "devices")
    return {"ok": True}
