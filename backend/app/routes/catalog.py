"""Models, warehouses and locations."""
from typing import Literal

from fastapi import APIRouter, Depends

from ..common import AVAILABLE_SQL, Body, Count, Name, Text, audit, refresh_low_stock
from ..db import tx
from ..errors import ApiError, not_found
from ..events import publish
from ..security import User, current_user, require

router = APIRouter()


class ModelIn(Body):
    name: Name
    brand: Text = ""
    item_type: Text = ""
    description: Text = ""
    alert_enabled: bool = False
    min_stock: Count = 0


class NewModel(ModelIn):
    category_type: Literal["inventory", "other"]


class NameIn(Body):
    name: Name


class WarehouseIn(NameIn):
    active: bool = True


@router.get("/models")
def list_models(category_type: Literal["inventory", "other"], filter: Literal["all", "monitored", "low"] = "all",
                _: User = Depends(require("models", "inventory", "other", "requests"))):
    if category_type == "inventory":
        query = f"""SELECT m.*, count(d.id)::int AS total_count,
                      count(d.id) FILTER (WHERE {AVAILABLE_SQL})::int AS current_stock,
                      count(d.id) FILTER (WHERE d.status = 'In Operation')::int AS in_operation
                    FROM models m LEFT JOIN devices d ON d.model_id = m.id
                    WHERE m.category_type = 'inventory' GROUP BY m.id ORDER BY m.name"""
    else:
        query = """SELECT m.*, coalesce(sum(s.quantity), 0)::int AS current_stock
                   FROM models m LEFT JOIN items i ON i.model_id = m.id LEFT JOIN item_stock s ON s.item_id = i.id
                   WHERE m.category_type = 'other' GROUP BY m.id ORDER BY m.name"""
    with tx() as conn:
        rows = conn.execute(query).fetchall()
    for r in rows:
        r["is_low"] = r["alert_enabled"] and r["current_stock"] <= r["min_stock"]
    if filter != "all":
        rows = [r for r in rows if r["alert_enabled" if filter == "monitored" else "is_low"]]
    return {"models": rows}


@router.post("/models", status_code=201)
def create_model(body: NewModel, user: User = Depends(require("models"))):
    with tx() as conn:
        row = conn.execute(
            """INSERT INTO models (name, category_type, brand, item_type, description, alert_enabled, min_stock)
               VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (body.name, body.category_type, body.brand, body.item_type, body.description, body.alert_enabled,
             body.min_stock)).fetchone()
        audit(conn, user, "MODEL_CREATE", body.name, f"category={body.category_type}, min={body.min_stock}")
        publish(conn, "models")
    return row


@router.put("/models/{model_id}")
def update_model(model_id: int, body: ModelIn, user: User = Depends(require("models"))):
    with tx() as conn:
        if not conn.execute(
                """UPDATE models SET name=%s, brand=%s, item_type=%s, description=%s, alert_enabled=%s, min_stock=%s,
                          updated_at=now() WHERE id=%s RETURNING id""",
                (body.name, body.brand, body.item_type, body.description, body.alert_enabled, body.min_stock,
                 model_id)).fetchone():
            raise not_found("Model")
        refresh_low_stock(conn)
        audit(conn, user, "MODEL_UPDATE", body.name, f"alert={body.alert_enabled}, min={body.min_stock}")
        publish(conn, "models")
    return {"ok": True}


@router.delete("/models/{model_id}")
def delete_model(model_id: int, user: User = Depends(require("models"))):
    with tx() as conn:
        row = conn.execute("DELETE FROM models WHERE id=%s RETURNING name", (model_id,)).fetchone()
        if not row:
            raise not_found("Model")
        audit(conn, user, "MODEL_DELETE", row["name"])
        publish(conn, "models")
    return {"ok": True}


@router.get("/warehouses")
def list_warehouses(_: User = Depends(current_user)):
    with tx() as conn:
        rows = conn.execute(
            """SELECT w.*, (SELECT count(*) FROM devices d WHERE d.warehouse_id = w.id
                              AND d.workflow_stage IN ('IN_STORE','RESERVED','IN_REPAIR'))::int AS devices,
                      (SELECT coalesce(sum(quantity), 0) FROM item_stock s WHERE s.warehouse_id = w.id)::int AS items,
                      coalesce((SELECT jsonb_agg(jsonb_build_object('id', l.id, 'name', l.name) ORDER BY l.name)
                                FROM locations l WHERE l.warehouse_id = w.id), '[]') AS locations
               FROM warehouses w ORDER BY w.name""").fetchall()
    return {"warehouses": rows}


@router.post("/warehouses", status_code=201)
def create_warehouse(body: WarehouseIn, user: User = Depends(require("warehouses"))):
    with tx() as conn:
        row = conn.execute("INSERT INTO warehouses (name, active) VALUES (%s,%s) RETURNING id",
                           (body.name, body.active)).fetchone()
        audit(conn, user, "WAREHOUSE_CREATE", body.name)
        publish(conn, "warehouses")
    return row


@router.put("/warehouses/{warehouse_id}")
def update_warehouse(warehouse_id: int, body: WarehouseIn, user: User = Depends(require("warehouses"))):
    with tx() as conn:
        if not conn.execute("UPDATE warehouses SET name=%s, active=%s WHERE id=%s RETURNING id",
                            (body.name, body.active, warehouse_id)).fetchone():
            raise not_found("Warehouse")
        audit(conn, user, "WAREHOUSE_UPDATE", body.name, f"active={body.active}")
        publish(conn, "warehouses")
    return {"ok": True}


@router.delete("/warehouses/{warehouse_id}")
def delete_warehouse(warehouse_id: int, user: User = Depends(require("warehouses"))):
    with tx() as conn:
        # Empty stock rows only record that an item was once here; real stock still blocks the delete.
        conn.execute("DELETE FROM item_stock WHERE warehouse_id=%s AND quantity=0", (warehouse_id,))
        row = conn.execute("DELETE FROM warehouses WHERE id=%s RETURNING name", (warehouse_id,)).fetchone()
        if not row:
            raise not_found("Warehouse")
        audit(conn, user, "WAREHOUSE_DELETE", row["name"])
        publish(conn, "warehouses")
    return {"ok": True}


@router.post("/warehouses/{warehouse_id}/locations", status_code=201)
def create_location(warehouse_id: int, body: NameIn, user: User = Depends(require("warehouses"))):
    with tx() as conn:
        row = conn.execute("INSERT INTO locations (warehouse_id, name) VALUES (%s,%s) RETURNING id",
                           (warehouse_id, body.name)).fetchone()
        audit(conn, user, "LOCATION_CREATE", body.name, f"warehouse #{warehouse_id}")
        publish(conn, "warehouses")
    return row


@router.delete("/locations/{location_id}")
def delete_location(location_id: int, user: User = Depends(require("warehouses"))):
    with tx() as conn:
        used = conn.execute("SELECT EXISTS (SELECT 1 FROM devices WHERE location_id=%s) AS used",
                            (location_id,)).fetchone()["used"]
        if used:
            raise ApiError(409, "in_use", "Devices are still in this location")
        row = conn.execute("DELETE FROM locations WHERE id=%s RETURNING name", (location_id,)).fetchone()
        if not row:
            raise not_found("Location")
        audit(conn, user, "LOCATION_DELETE", row["name"])
        publish(conn, "warehouses")
    return {"ok": True}
