"""Installation requests. Sending one takes every line out of stock at once, or nothing at all."""
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import Field

from ..common import (DEVICE_SELECT, REQUESTABLE_SQL, Body, Page, Qty, Text, Where, audit, change_stock, lock_devices,
                      lock_item, log_device, log_item, next_code, notify, refresh_low_stock, users_with)
from ..db import tx
from ..errors import ApiError, not_found
from ..events import publish
from ..security import User, require

router = APIRouter()
can_request = require("installer", "requests")
NEXT = {"approved": ("pending",), "rejected": ("pending", "approved"), "cancelled": ("pending", "approved"),
        "fulfilled": ("pending", "approved")}


class LineIn(Body):
    kind: Literal["device", "item"]
    id: int
    quantity: Qty


class RequestIn(Body):
    lines: Annotated[list[LineIn], Field(min_length=1, max_length=100)]
    install_date: date
    site_name: Text = ""
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    notes: Text = ""


class DecisionIn(Body):
    status: Literal["approved", "rejected", "cancelled", "fulfilled"]
    note: Text = ""


class SwapIn(Body):
    old_device_id: int
    new_code: Text


@router.get("/requests/options")
def options(_: User = Depends(can_request)):
    """What can be requested right now, with the quantity available."""
    with tx() as conn:
        devices = conn.execute(
            f"""SELECT m.id, m.name, 'PCS' AS unit, count(d.id) FILTER (WHERE {REQUESTABLE_SQL})::int AS available
                FROM models m LEFT JOIN devices d ON d.model_id = m.id WHERE m.category_type = 'inventory'
                GROUP BY m.id ORDER BY m.name""").fetchall()
        items = conn.execute(
            """SELECT i.id, i.name, i.unit, coalesce(sum(s.quantity), 0)::int AS available
               FROM items i LEFT JOIN item_stock s ON s.item_id = i.id GROUP BY i.id ORDER BY i.name""").fetchall()
    return {"devices": devices, "items": items}


@router.get("/requests")
def list_requests(status: str = "", search: str = "", start: date | None = None, end: date | None = None,
                  page: Page = Depends(), user: User = Depends(can_request)):
    where = Where()
    if not user.can("requests"):
        where.add("r.requested_by = %s", user.id)
    if status == "open":
        where.add("r.status IN ('pending','approved')")
    elif status:
        where.add("r.status = %s", status)
    where.search(search, "r.req_code", "r.site_name", "r.requester_name")
    where.dates("r.install_date", start, end)
    query = """SELECT r.*, (SELECT jsonb_agg(jsonb_build_object('id', l.id, 'kind', l.kind, 'name', l.name,
                      'unit', l.unit, 'quantity', l.quantity,
                      'devices', coalesce((SELECT jsonb_agg(jsonb_build_object('id', rd.device_id, 'barcode', rd.barcode,
                          'serial', rd.serial) ORDER BY rd.barcode) FROM request_devices rd WHERE rd.line_id = l.id), '[]'),
                      'allocs', coalesce((SELECT jsonb_agg(jsonb_build_object('warehouse', w.name, 'quantity', a.quantity)
                          ORDER BY w.name) FROM request_item_allocs a JOIN warehouses w ON w.id = a.warehouse_id
                          WHERE a.line_id = l.id), '[]')) ORDER BY l.id)
                  FROM request_lines l WHERE l.request_id = r.id) AS lines FROM requests r""" + where.sql
    with tx() as conn:
        return page.fetch(conn, query, where.params,
                          "CASE status WHEN 'pending' THEN 1 WHEN 'approved' THEN 2 ELSE 3 END, install_date, id DESC")


@router.post("/requests", status_code=201)
def create_request(body: RequestIn, user: User = Depends(can_request)):
    wanted: dict[tuple[str, int], int] = {}
    for line in body.lines:
        wanted[line.kind, line.id] = wanted.get((line.kind, line.id), 0) + line.quantity
    shortages: list[dict] = []
    with tx() as conn:
        code = next_code(conn, "REQ")
        req = conn.execute(
            """INSERT INTO requests (req_code, requested_by, requester_name, install_date, site_name, priority, notes)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (code, user.id, user.full_name, body.install_date, body.site_name, body.priority, body.notes)).fetchone()
        # Sorted, so that two requests for the same things always lock them in the same order.
        for (kind, ref), quantity in sorted(wanted.items()):
            take = take_devices if kind == "device" else take_items
            short = take(conn, user, req["id"], code, ref, quantity)
            if short:
                shortages.append(short)
        if shortages:
            raise ApiError(409, "insufficient_stock", "Not enough stock. Nothing was taken", shortages)
        refresh_low_stock(conn)
        audit(conn, user, "REQUEST_CREATE", code, f"{len(wanted)} line(s) for {body.install_date}")
        notify(conn, [i for i in users_with(conn, "requests") if i != user.id], "request_new",
               {"code": code, "by": user.full_name, "site": body.site_name})
        publish(conn, "requests")
    return {"id": req["id"], "code": code}


def add_line(conn, request_id: int, kind: str, ref: int, name: str, unit: str, quantity: int) -> int:
    column = "model_id" if kind == "device" else "item_id"
    return conn.execute(f"""INSERT INTO request_lines (request_id, kind, {column}, name, unit, quantity)
                            VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (request_id, kind, ref, name, unit, quantity)).fetchone()["id"]


def take_devices(conn, user: User, request_id: int, code: str, model_id: int, quantity: int) -> dict | None:
    model = conn.execute("SELECT name FROM models WHERE id=%s AND category_type='inventory' FOR NO KEY UPDATE",
                         (model_id,)).fetchone()
    if not model:
        raise not_found("Model")
    # Oldest stock first. Every candidate is locked: a LIMIT could come back short after waiting on another request.
    free = conn.execute(DEVICE_SELECT + f" WHERE d.model_id=%s AND {REQUESTABLE_SQL} ORDER BY d.id FOR UPDATE OF d",
                        (model_id,)).fetchall()
    if len(free) < quantity:
        return {"name": model["name"], "requested": quantity, "available": len(free)}
    line = add_line(conn, request_id, "device", model_id, model["name"], "PCS", quantity)
    for dev in free[:quantity]:
        reserve(conn, user, request_id, code, line, dev)
    return None


def reserve(conn, user: User, request_id: int, code: str, line_id: int, dev: dict) -> None:
    conn.execute("UPDATE devices SET workflow_stage='RESERVED', last_code=%s, updated_at=now() WHERE id=%s",
                 (code, dev["id"]))
    conn.execute("INSERT INTO request_devices (line_id, device_id, barcode, serial) VALUES (%s,%s,%s,%s)",
                 (line_id, dev["id"], dev["barcode"], dev["serial"]))
    log_device(conn, user, code, "REQ", dev, "IN_STORE", "RESERVED", request_id=request_id)


def release(conn, user: User, request_id: int, code: str, dev: dict, note: str) -> None:
    conn.execute("UPDATE devices SET workflow_stage='IN_STORE', last_code=%s, updated_at=now() WHERE id=%s",
                 (code, dev["id"]))
    log_device(conn, user, code, "REL", dev, "RESERVED", "IN_STORE", note, request_id)


def take_items(conn, user: User, request_id: int, code: str, item_id: int, quantity: int) -> dict | None:
    item = lock_item(conn, item_id)
    stock = conn.execute("""SELECT s.warehouse_id, s.quantity, w.name FROM item_stock s
                            JOIN warehouses w ON w.id = s.warehouse_id
                            WHERE s.item_id=%s AND s.quantity > 0 ORDER BY s.quantity DESC, w.id""", (item_id,)).fetchall()
    available = sum(s["quantity"] for s in stock)
    if available < quantity:
        return {"name": item["name"], "requested": quantity, "available": available}
    line = add_line(conn, request_id, "item", item_id, item["name"], item["unit"], quantity)
    left = quantity
    # Fullest warehouse first, so an order is split between warehouses only when it has to be.
    for s in stock:
        part = min(left, s["quantity"])
        if not part:
            break
        before, after = change_stock(conn, item_id, s["warehouse_id"], -part)
        conn.execute("INSERT INTO request_item_allocs (line_id, warehouse_id, quantity) VALUES (%s,%s,%s)",
                     (line, s["warehouse_id"], part))
        log_item(conn, user, code, "REQ", item, s["name"], part, before, after, request_id=request_id)
        left -= part
    return None


def reserved_devices(conn, request_id: int) -> list[dict]:
    return conn.execute(DEVICE_SELECT + """ WHERE d.workflow_stage='RESERVED' AND d.id IN (
                            SELECT rd.device_id FROM request_devices rd JOIN request_lines l ON l.id = rd.line_id
                            WHERE l.request_id=%s) ORDER BY d.id FOR UPDATE OF d""", (request_id,)).fetchall()


def lock_request(conn, request_id: int) -> dict:
    req = conn.execute("SELECT * FROM requests WHERE id=%s FOR UPDATE", (request_id,)).fetchone()
    if not req:
        raise not_found("Request")
    return req


def return_everything(conn, user: User, req: dict, note: str) -> None:
    for dev in reserved_devices(conn, req["id"]):
        release(conn, user, req["id"], req["req_code"], dev, note)
    allocs = conn.execute("""SELECT l.item_id, a.warehouse_id, a.quantity, w.name FROM request_item_allocs a
                             JOIN request_lines l ON l.id = a.line_id JOIN warehouses w ON w.id = a.warehouse_id
                             WHERE l.request_id=%s ORDER BY l.item_id, a.warehouse_id""", (req["id"],)).fetchall()
    for a in allocs:
        item = lock_item(conn, a["item_id"])
        before, after = change_stock(conn, a["item_id"], a["warehouse_id"], a["quantity"])
        log_item(conn, user, req["req_code"], "REL", item, a["name"], a["quantity"], before, after, note, req["id"])


@router.put("/requests/{request_id}")
def decide(request_id: int, body: DecisionIn, user: User = Depends(can_request)):
    with tx() as conn:
        req = lock_request(conn, request_id)
        owner = req["requested_by"] == user.id
        if not user.can("requests"):
            if not owner:
                raise not_found("Request")
            if body.status != "cancelled":
                raise ApiError(403, "forbidden", "You can only cancel your own request")
        if req["status"] not in NEXT[body.status]:
            raise ApiError(409, "bad_stage", f"The request is already {req['status']}")
        if body.status in ("rejected", "cancelled"):
            return_everything(conn, user, req, body.note or body.status)
        elif body.status == "fulfilled":
            if req["requested_by"] is None:
                raise ApiError(409, "no_requester", "The requester's account was deleted. Cancel this request")
            for dev in reserved_devices(conn, request_id):
                conn.execute("""UPDATE devices SET workflow_stage='DISPATCHED', assigned_to=%s, location_id=NULL,
                                    last_code=%s, updated_at=now() WHERE id=%s""",
                             (req["requested_by"], req["req_code"], dev["id"]))
                log_device(conn, user, req["req_code"], "DISP", dev, "RESERVED", "DISPATCHED",
                           body.note or f"→ {req['requester_name']}", request_id)
        conn.execute("UPDATE requests SET status=%s, decision_note=%s, updated_at=now() WHERE id=%s",
                     (body.status, body.note, request_id))
        refresh_low_stock(conn)
        audit(conn, user, "REQUEST_STATUS", req["req_code"], f"{req['status']} -> {body.status}")
        if req["requested_by"] and not owner:
            notify(conn, [req["requested_by"]], f"request_{body.status}", {"code": req["req_code"], "note": body.note})
        publish(conn, "requests")
    return {"ok": True}


@router.post("/requests/{request_id}/swap")
def swap_device(request_id: int, body: SwapIn, user: User = Depends(require("requests"))):
    """Replace a reserved device with the one actually picked from the shelf."""
    with tx() as conn:
        req = lock_request(conn, request_id)
        if req["status"] not in ("pending", "approved"):
            raise ApiError(409, "bad_stage", f"The request is already {req['status']}")
        line = conn.execute("""SELECT rd.line_id FROM request_devices rd JOIN request_lines l ON l.id = rd.line_id
                               WHERE l.request_id=%s AND rd.device_id=%s""", (request_id, body.old_device_id)).fetchone()
        found = conn.execute("SELECT id FROM devices WHERE lower(barcode)=lower(%s) OR lower(serial)=lower(%s) LIMIT 1",
                             (body.new_code, body.new_code)).fetchone()
        if not line or not found:
            raise not_found("Device")
        if found["id"] == body.old_device_id:
            return {"ok": True}
        by_id = {d["id"]: d for d in lock_devices(conn, [body.old_device_id, found["id"]])}
        old, new = by_id[body.old_device_id], by_id[found["id"]]
        if new["model_id"] != old["model_id"]:
            raise ApiError(409, "wrong_model", "The new device is a different model", [new["barcode"]])
        if new["workflow_stage"] != "IN_STORE" or new["status"] != "Tested / Working":
            raise ApiError(409, "bad_stage", "The new device is not available", [new["barcode"]])
        conn.execute("DELETE FROM request_devices WHERE line_id=%s AND device_id=%s", (line["line_id"], old["id"]))
        release(conn, user, request_id, req["req_code"], old, f"→ {new['barcode']}")
        reserve(conn, user, request_id, req["req_code"], line["line_id"], new)
        audit(conn, user, "REQUEST_SWAP", req["req_code"], f"{old['barcode']} -> {new['barcode']}")
        publish(conn, "requests")
    return {"ok": True}
