"""Consumables: one item, with a separate balance in each warehouse."""
from fastapi import APIRouter, Depends

from ..common import (Body, Count, Name, Qty, Text, Where, audit, change_stock, check_location, lock_item, log_item,
                      next_code, refresh_low_stock, warehouse_name)
from ..db import tx
from ..errors import ApiError
from ..events import publish
from ..security import User, require
from .devices import require_model

router = APIRouter()


class ItemIn(Body):
    name: Name
    sku: Text = ""
    unit: Name = "PCS"
    alert_enabled: bool = False
    min_stock: Count = 0
    notes: Text = ""


class NewItem(ItemIn):
    model_id: int
    warehouse_id: int
    location_id: int | None = None
    quantity: Count = 0


class MoveIn(Body):
    warehouse_id: int
    quantity: Qty
    location_id: int | None = None
    notes: Text = ""


class TransferIn(Body):
    from_warehouse_id: int
    to_warehouse_id: int
    quantity: Qty
    notes: Text = ""


@router.get("/items")
def list_items(search: str = "", warehouse_id: int | None = None, _: User = Depends(require("other"))):
    where = Where()
    where.search(search, "i.name", "i.sku", "m.name", "i.notes")
    if warehouse_id:
        where.add("EXISTS (SELECT 1 FROM item_stock x WHERE x.item_id = i.id AND x.warehouse_id = %s AND x.quantity > 0)",
                  warehouse_id)
    with tx() as conn:
        rows = conn.execute(
            """SELECT i.*, m.name AS model_name, m.item_type, coalesce(sum(s.quantity), 0)::int AS quantity,
                      coalesce(jsonb_agg(jsonb_build_object('warehouse_id', w.id, 'warehouse', w.name,
                          'location', coalesce(l.name, ''), 'quantity', s.quantity) ORDER BY w.name)
                          FILTER (WHERE w.id IS NOT NULL), '[]') AS stock
               FROM items i JOIN models m ON m.id = i.model_id
               LEFT JOIN item_stock s ON s.item_id = i.id LEFT JOIN warehouses w ON w.id = s.warehouse_id
               LEFT JOIN locations l ON l.id = s.location_id"""
            + where.sql + " GROUP BY i.id, m.id ORDER BY i.name", where.params).fetchall()
    for r in rows:
        r["is_low"] = r["alert_enabled"] and r["quantity"] <= r["min_stock"]
    return {"items": rows}


@router.post("/items", status_code=201)
def create_item(body: NewItem, user: User = Depends(require("other"))):
    with tx() as conn:
        model = require_model(conn, body.model_id, "other")
        warehouse = warehouse_name(conn, body.warehouse_id)
        check_location(conn, body.warehouse_id, body.location_id)
        item = conn.execute(
            """INSERT INTO items (model_id, name, sku, unit, alert_enabled, min_stock, notes)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (body.model_id, body.name, body.sku or None, body.unit, body.alert_enabled, body.min_stock,
             body.notes)).fetchone()
        conn.execute("INSERT INTO item_stock (item_id, warehouse_id, location_id, quantity) VALUES (%s,%s,%s,%s)",
                     (item["id"], body.warehouse_id, body.location_id, body.quantity))
        code = next_code(conn, "RST")
        if body.quantity:
            log_item(conn, user, code, "RST", {**item, "model_name": model}, warehouse, body.quantity, 0, body.quantity,
                     body.notes)
        refresh_low_stock(conn)
        audit(conn, user, "ITEM_CREATE", body.name, f"qty={body.quantity} {body.unit}")
        publish(conn, "items")
    return {"id": item["id"], "code": code}


@router.put("/items/{item_id}")
def update_item(item_id: int, body: ItemIn, user: User = Depends(require("other"))):
    with tx() as conn:
        lock_item(conn, item_id)
        conn.execute("""UPDATE items SET name=%s, sku=%s, unit=%s, alert_enabled=%s, min_stock=%s, notes=%s,
                            updated_at=now() WHERE id=%s""",
                     (body.name, body.sku or None, body.unit, body.alert_enabled, body.min_stock, body.notes, item_id))
        refresh_low_stock(conn)
        audit(conn, user, "ITEM_UPDATE", body.name, f"alert={body.alert_enabled}, min={body.min_stock}")
        publish(conn, "items")
    return {"ok": True}


@router.delete("/items/{item_id}")
def delete_item(item_id: int, user: User = Depends(require("other"))):
    with tx() as conn:
        item = lock_item(conn, item_id)
        if conn.execute("""SELECT 1 FROM request_lines l JOIN requests r ON r.id = l.request_id
                           WHERE l.item_id=%s AND r.status IN ('pending','approved')""", (item_id,)).fetchone():
            raise ApiError(409, "in_use", "An open request still holds this item")
        code = next_code(conn, "ADJ")
        for s in conn.execute("""SELECT s.quantity, w.name FROM item_stock s JOIN warehouses w ON w.id = s.warehouse_id
                                 WHERE s.item_id=%s AND s.quantity > 0""", (item_id,)).fetchall():
            log_item(conn, user, code, "DEL", item, s["name"], s["quantity"], s["quantity"], 0)
        conn.execute("DELETE FROM items WHERE id=%s", (item_id,))
        audit(conn, user, "ITEM_DELETE", item["name"])
        publish(conn, "items")
    return {"code": code}


def move(item_id: int, body: MoveIn, user: User, tx_type: str, prefix: str, sign: int) -> dict:
    with tx() as conn:
        item = lock_item(conn, item_id)
        warehouse = warehouse_name(conn, body.warehouse_id, active_only=sign > 0)
        before, after = change_stock(conn, item_id, body.warehouse_id, sign * body.quantity)
        if body.location_id is not None:
            check_location(conn, body.warehouse_id, body.location_id)
            conn.execute("UPDATE item_stock SET location_id=%s WHERE item_id=%s AND warehouse_id=%s",
                         (body.location_id, item_id, body.warehouse_id))
        code = next_code(conn, prefix)
        log_item(conn, user, code, tx_type, item, warehouse, body.quantity, before, after, body.notes)
        refresh_low_stock(conn)
        audit(conn, user, f"ITEM_{tx_type}", item["name"], f"{warehouse}: {before} -> {after}")
        publish(conn, "items")
    return {"code": code, "quantity": after}


@router.post("/items/{item_id}/restock")
def restock(item_id: int, body: MoveIn, user: User = Depends(require("other"))):
    return move(item_id, body, user, "RST", "RST", 1)


@router.post("/items/{item_id}/issue")
def issue(item_id: int, body: MoveIn, user: User = Depends(require("other"))):
    return move(item_id, body, user, "DISP", "DISP", -1)


@router.post("/items/{item_id}/transfer")
def transfer(item_id: int, body: TransferIn, user: User = Depends(require("other"))):
    if body.from_warehouse_id == body.to_warehouse_id:
        raise ApiError(400, "same_warehouse", "Choose two different warehouses")
    with tx() as conn:
        item = lock_item(conn, item_id)
        source = warehouse_name(conn, body.from_warehouse_id, active_only=False)
        target = warehouse_name(conn, body.to_warehouse_id)
        out = change_stock(conn, item_id, body.from_warehouse_id, -body.quantity)
        into = change_stock(conn, item_id, body.to_warehouse_id, body.quantity)
        code = next_code(conn, "TRF")
        log_item(conn, user, code, "TRF", item, source, body.quantity, *out, notes=body.notes or f"→ {target}")
        log_item(conn, user, code, "TRF", item, target, body.quantity, *into, notes=body.notes or f"← {source}")
        audit(conn, user, "ITEM_TRANSFER", item["name"], f"{body.quantity}: {source} -> {target}")
        publish(conn, "items")
    return {"code": code}
