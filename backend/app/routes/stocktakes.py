"""Physical counts: scan what is on the shelf, compare, then settle the differences."""
from fastapi import APIRouter, Depends
from psycopg.types.json import Jsonb

from ..common import (DEVICE_SELECT, Body, Count, Name, audit, change_stock, lock_item, log_device, log_item, next_code,
                      refresh_low_stock, warehouse_name)
from ..db import tx
from ..errors import ApiError, not_found
from ..events import publish
from ..security import User, require

router = APIRouter()
allowed = require("stocktake")

# Goods taken by an open request are still physically on the shelf until it is dispatched.
COUNTS = """SELECT i.id, i.name, i.unit, coalesce(i.sku, '') AS sku, coalesce(s.quantity, 0)::int AS stock,
        coalesce(h.held, 0)::int AS held, c.counted
   FROM items i
   LEFT JOIN item_stock s ON s.item_id = i.id AND s.warehouse_id = %(wh)s
   LEFT JOIN (SELECT l.item_id, sum(a.quantity) AS held FROM request_item_allocs a
              JOIN request_lines l ON l.id = a.line_id JOIN requests r ON r.id = l.request_id
              WHERE a.warehouse_id = %(wh)s AND r.status IN ('pending','approved') GROUP BY l.item_id) h ON h.item_id = i.id
   LEFT JOIN stocktake_counts c ON c.item_id = i.id AND c.stocktake_id = %(st)s
  WHERE coalesce(s.quantity, 0) > 0 OR coalesce(h.held, 0) > 0 OR c.counted IS NOT NULL ORDER BY i.name"""


class StartIn(Body):
    warehouse_id: int


class ScanIn(Body):
    code: Name


class CountIn(Body):
    item_id: int
    counted: Count


class CloseIn(Body):
    apply: bool


def load(conn, stocktake_id: int, lock: bool = False) -> dict:
    row = conn.execute("""SELECT s.*, w.name AS warehouse FROM stocktakes s JOIN warehouses w ON w.id = s.warehouse_id
                          WHERE s.id=%s""" + (" FOR UPDATE OF s" if lock else ""), (stocktake_id,)).fetchone()
    if not row:
        raise not_found("Stocktake")
    return row


def open_one(conn, stocktake_id: int, lock: bool = False) -> dict:
    row = load(conn, stocktake_id, lock)
    if row["status"] != "open":
        raise ApiError(409, "bad_stage", "This stocktake is closed")
    return row


def compare(conn, st: dict, lock: bool = False) -> dict:
    suffix = " ORDER BY d.id" + (" FOR UPDATE OF d" if lock else "")
    expected = conn.execute(DEVICE_SELECT + """ WHERE d.warehouse_id=%s
                                AND d.workflow_stage IN ('IN_STORE','RESERVED','IN_REPAIR')""" + suffix,
                            (st["warehouse_id"],)).fetchall()
    scanned = conn.execute(DEVICE_SELECT + """ WHERE d.id IN (SELECT device_id FROM stocktake_scans
                                WHERE stocktake_id=%s AND device_id IS NOT NULL)""" + suffix, (st["id"],)).fetchall()
    unknown = conn.execute("SELECT code FROM stocktake_scans WHERE stocktake_id=%s AND device_id IS NULL ORDER BY at",
                           (st["id"],)).fetchall()
    here, seen = {d["id"] for d in expected}, {d["id"] for d in scanned}
    items = conn.execute(COUNTS, {"wh": st["warehouse_id"], "st": st["id"]}).fetchall()
    for i in items:
        i["expected"] = i["stock"] + i["held"]
        i["difference"] = None if i["counted"] is None else i["counted"] - i["expected"]
    return {"expected_devices": len(here), "matched": len(here & seen),
            "missing": [d for d in expected if d["id"] not in seen],
            "unexpected": [d for d in scanned if d["id"] not in here],
            "unknown": [u["code"] for u in unknown], "items": items}


@router.get("/stocktakes")
def list_stocktakes(_: User = Depends(allowed)):
    with tx() as conn:
        return {"stocktakes": conn.execute(
            """SELECT s.id, s.code, s.status, s.created_by, s.created_at, s.closed_at, w.name AS warehouse
               FROM stocktakes s JOIN warehouses w ON w.id = s.warehouse_id ORDER BY s.id DESC LIMIT 200""").fetchall()}


@router.post("/stocktakes", status_code=201)
def start(body: StartIn, user: User = Depends(allowed)):
    with tx() as conn:
        name = warehouse_name(conn, body.warehouse_id)
        code = next_code(conn, "STK")
        row = conn.execute("INSERT INTO stocktakes (code, warehouse_id, created_by) VALUES (%s,%s,%s) RETURNING id",
                           (code, body.warehouse_id, user.username)).fetchone()
        audit(conn, user, "STOCKTAKE_START", code, name)
        publish(conn, "stocktakes")
    return {"id": row["id"], "code": code}


@router.get("/stocktakes/{stocktake_id}")
def detail(stocktake_id: int, _: User = Depends(allowed)):
    with tx() as conn:
        st = load(conn, stocktake_id)
        # A closed count shows the result saved at closing, not today's stock.
        result = compare(conn, st) if st["status"] == "open" else st["result"]
    st.pop("result")
    return {"stocktake": st, "result": result}


@router.post("/stocktakes/{stocktake_id}/scan")
def scan(stocktake_id: int, body: ScanIn, user: User = Depends(allowed)):
    with tx() as conn:
        st = open_one(conn, stocktake_id)
        dev = conn.execute(DEVICE_SELECT + " WHERE lower(d.barcode)=lower(%s) OR lower(d.serial)=lower(%s) LIMIT 1",
                           (body.code, body.code)).fetchone()
        code = dev["barcode"] if dev else body.code
        new = conn.execute("""INSERT INTO stocktake_scans (stocktake_id, code, device_id, scanned_by) VALUES (%s,%s,%s,%s)
                              ON CONFLICT DO NOTHING RETURNING code""",
                           (stocktake_id, code, dev["id"] if dev else None, user.username)).fetchone()
        publish(conn, "stocktakes")
    if not dev:
        result = "unknown"
    elif dev["warehouse_id"] == st["warehouse_id"] and dev["workflow_stage"] in ("IN_STORE", "RESERVED", "IN_REPAIR"):
        result = "matched"
    else:
        result = "unexpected"
    return {"result": result, "repeated": new is None, "code": code, "model": dev["model_name"] if dev else ""}


@router.put("/stocktakes/{stocktake_id}/count")
def count(stocktake_id: int, body: CountIn, _: User = Depends(allowed)):
    with tx() as conn:
        open_one(conn, stocktake_id)
        conn.execute("""INSERT INTO stocktake_counts (stocktake_id, item_id, counted) VALUES (%s,%s,%s)
                        ON CONFLICT (stocktake_id, item_id) DO UPDATE SET counted = EXCLUDED.counted""",
                     (stocktake_id, body.item_id, body.counted))
        publish(conn, "stocktakes")
    return {"ok": True}


@router.post("/stocktakes/{stocktake_id}/close")
def close(stocktake_id: int, body: CloseIn, user: User = Depends(allowed)):
    """Close the count. With `apply`, make the system match what was found."""
    with tx() as conn:
        st = open_one(conn, stocktake_id, lock=True)
        if body.apply:
            for row in conn.execute("SELECT item_id FROM stocktake_counts WHERE stocktake_id=%s ORDER BY item_id",
                                    (stocktake_id,)).fetchall():
                lock_item(conn, row["item_id"])
        result = compare(conn, st, lock=body.apply)
        if body.apply:
            settle(conn, user, st, result)
            refresh_low_stock(conn)
        keep = ("id", "barcode", "serial", "model_name", "workflow_stage", "warehouse")
        saved = {**result, "applied": body.apply,
                 **{k: [{f: d[f] for f in keep} for d in result[k]] for k in ("missing", "unexpected")}}
        conn.execute("UPDATE stocktakes SET status='closed', closed_at=now(), result=%s WHERE id=%s",
                     (Jsonb(saved), stocktake_id))
        audit(conn, user, "STOCKTAKE_CLOSE", st["code"],
              f"applied={body.apply}, missing={len(result['missing'])}, unexpected={len(result['unexpected'])}")
        publish(conn, "stocktakes")
    return {"ok": True}


def settle(conn, user: User, st: dict, result: dict) -> None:
    code, warehouse_id = st["code"], st["warehouse_id"]
    for dev in result["missing"]:
        # Reserved and in-repair devices are only reported: their request or repair decides what happens next.
        if dev["workflow_stage"] == "IN_STORE":
            conn.execute("UPDATE devices SET workflow_stage='MISSING', last_code=%s, updated_at=now() WHERE id=%s",
                         (code, dev["id"]))
            log_device(conn, user, code, "STK", dev, "IN_STORE", "MISSING")
    for dev in result["unexpected"]:
        # Found here although recorded elsewhere. Devices in an installer's custody are only reported.
        if dev["workflow_stage"] in ("IN_STORE", "MISSING"):
            conn.execute("""UPDATE devices SET workflow_stage='IN_STORE', warehouse_id=%s, location_id=NULL, last_code=%s,
                                updated_at=now() WHERE id=%s""", (warehouse_id, code, dev["id"]))
            log_device(conn, user, code, "STK", dev, f"{dev['workflow_stage']} {dev['warehouse']}",
                       f"IN_STORE {st['warehouse']}")
    for row in result["items"]:
        if not row["difference"]:
            continue
        if row["counted"] < row["held"]:
            raise ApiError(409, "count_below_held", "Open requests hold more than was counted. Settle them first",
                           [row["name"]])
        item = lock_item(conn, row["id"])
        before, after = change_stock(conn, row["id"], warehouse_id, row["difference"])
        log_item(conn, user, code, "STK", item, st["warehouse"], abs(row["difference"]), before, after)


@router.post("/stocktakes/{stocktake_id}/cancel")
def cancel(stocktake_id: int, user: User = Depends(allowed)):
    with tx() as conn:
        st = open_one(conn, stocktake_id, lock=True)
        conn.execute("UPDATE stocktakes SET status='cancelled', closed_at=now() WHERE id=%s", (stocktake_id,))
        audit(conn, user, "STOCKTAKE_CANCEL", st["code"])
        publish(conn, "stocktakes")
    return {"ok": True}
