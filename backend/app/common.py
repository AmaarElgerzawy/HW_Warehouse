"""Helpers shared by the routes: codes, history, notifications, lookups and paging."""
from datetime import date
from typing import Annotated

from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .errors import ApiError, not_found
from .security import User, resolve_permissions

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Qty = Annotated[int, Field(ge=1, le=1_000_000)]
Count = Annotated[int, Field(ge=0, le=1_000_000)]
Ids = Annotated[list[int], Field(min_length=1, max_length=1000)]

FAULTY = ("Faulty / Problem", "Under Repair", "Damaged / Scrap")
STATUSES = ("Under Test", "Tested / Working", "In Operation", *FAULTY)
AVAILABLE_SQL = "d.workflow_stage = 'IN_STORE' AND d.status IN ('Under Test','Tested / Working')"
# A request takes only devices that passed testing.
REQUESTABLE_SQL = "d.workflow_stage = 'IN_STORE' AND d.status = 'Tested / Working'"

DEVICE_SELECT = """SELECT d.*, m.name AS model_name, m.brand, m.item_type, w.name AS warehouse,
       coalesce(l.name, '') AS location, coalesce(u.full_name, '') AS assigned_name
  FROM devices d
  JOIN models m ON m.id = d.model_id
  JOIN warehouses w ON w.id = d.warehouse_id
  LEFT JOIN locations l ON l.id = d.location_id
  LEFT JOIN users u ON u.id = d.assigned_to """


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Page:
    """Query parameters for one page of a list."""

    def __init__(self, page: Annotated[int, Field(ge=1, le=100_000)] = 1,
                 size: Annotated[int, Field(ge=1, le=200)] = 50):
        self.page, self.size = page, size

    def fetch(self, conn: Connection, query: str, params: list, order: str) -> dict:
        total = conn.execute(f"SELECT count(*) AS n FROM ({query}) q", params).fetchone()["n"]
        rows = conn.execute(f"{query} ORDER BY {order} LIMIT %s OFFSET %s",
                            [*params, self.size, (self.page - 1) * self.size]).fetchall()
        return {"rows": rows, "total": total, "page": self.page, "size": self.size}


class Where:
    """Collects WHERE conditions with their parameters. Conditions are literals from our code only."""

    def __init__(self) -> None:
        self.parts: list[str] = ["true"]
        self.params: list = []

    def add(self, condition: str, *params) -> None:
        self.parts.append(condition)
        self.params.extend(params)

    def search(self, text: str, *columns: str) -> None:
        if text.strip():
            escaped = text.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            self.add("(" + " OR ".join(f"{c} ILIKE %s" for c in columns) + ")", *[f"%{escaped}%"] * len(columns))

    def dates(self, column: str, start: date | None, end: date | None) -> None:
        if start:
            self.add(f"{column} >= %s::date", start)
        if end:
            self.add(f"{column} < %s::date + 1", end)

    @property
    def sql(self) -> str:
        return " WHERE " + " AND ".join(self.parts)


def next_code(conn: Connection, prefix: str) -> str:
    row = conn.execute(
        """INSERT INTO sequences (code_type, last_num) VALUES (%s, 1)
           ON CONFLICT (code_type) DO UPDATE SET last_num = sequences.last_num + 1 RETURNING last_num""",
        (prefix,),
    ).fetchone()
    return f"{prefix}-{row['last_num']:04d}"


def audit(conn: Connection, user: User | None, action: str, target: str, details: str = "", ip: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log (action, target, details, username, user_role, ip_address) VALUES (%s,%s,%s,%s,%s,%s)",
        (action, target, details, user.username if user else "anonymous", user.role if user else "guest",
         user.ip if user else ip),
    )


def log_device(conn: Connection, user: User, code: str, tx_type: str, dev: dict, from_state: str, to_state: str,
               notes: str = "", request_id: int | None = None, is_fault: bool = False) -> None:
    conn.execute(
        """INSERT INTO transactions (tx_code, tx_type, entity_type, device_id, model_id, request_id, serial, barcode,
               model_name, item_name, warehouse_name, from_state, to_state, is_fault, notes, username, user_role)
           VALUES (%s,%s,'device',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (code, tx_type, dev["id"], dev["model_id"], request_id, dev["serial"], dev["barcode"], dev["model_name"],
         dev["item_name"], dev["warehouse"], from_state, to_state, is_fault, notes, user.username, user.role),
    )


def log_item(conn: Connection, user: User, code: str, tx_type: str, item: dict, warehouse: str, quantity: int,
             before: int, after: int, notes: str = "", request_id: int | None = None) -> None:
    conn.execute(
        """INSERT INTO transactions (tx_code, tx_type, entity_type, item_id, model_id, request_id, barcode, model_name,
               item_name, warehouse_name, quantity, from_state, to_state, notes, username, user_role)
           VALUES (%s,%s,'item',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (code, tx_type, item["id"], item["model_id"], request_id, item["sku"] or "", item["model_name"], item["name"],
         warehouse, quantity, str(before), str(after), notes, user.username, user.role),
    )


def lock_devices(conn: Connection, ids: list[int]) -> list[dict]:
    """Lock in id order (so two requests cannot deadlock) and insist that every device exists."""
    wanted = sorted(set(ids))
    rows = conn.execute(DEVICE_SELECT + " WHERE d.id = ANY(%s) ORDER BY d.id FOR UPDATE OF d", (wanted,)).fetchall()
    if len(rows) != len(wanted):
        raise not_found("Device")
    return rows


def lock_item(conn: Connection, item_id: int) -> dict:
    row = conn.execute(
        """SELECT i.*, m.name AS model_name FROM items i JOIN models m ON m.id = i.model_id
           WHERE i.id = %s FOR NO KEY UPDATE OF i""", (item_id,)).fetchone()
    if not row:
        raise not_found("Item")
    return row


def change_stock(conn: Connection, item_id: int, warehouse_id: int, delta: int) -> tuple[int, int]:
    """Add or take a quantity in one warehouse. The caller holds the lock from lock_item."""
    row = conn.execute("SELECT quantity FROM item_stock WHERE item_id = %s AND warehouse_id = %s",
                       (item_id, warehouse_id)).fetchone()
    before = row["quantity"] if row else 0
    after = before + delta
    if after < 0:
        raise ApiError(409, "insufficient_stock", f"Insufficient stock (available: {before})")
    conn.execute(
        """INSERT INTO item_stock (item_id, warehouse_id, quantity) VALUES (%s,%s,%s)
           ON CONFLICT (item_id, warehouse_id) DO UPDATE SET quantity = EXCLUDED.quantity""",
        (item_id, warehouse_id, after))
    return before, after


def warehouse_name(conn: Connection, warehouse_id: int, active_only: bool = True) -> str:
    row = conn.execute("SELECT name, active FROM warehouses WHERE id = %s", (warehouse_id,)).fetchone()
    if not row:
        raise not_found("Warehouse")
    if active_only and not row["active"]:
        raise ApiError(400, "warehouse_inactive", "This warehouse is disabled")
    return row["name"]


def check_location(conn: Connection, warehouse_id: int, location_id: int | None) -> None:
    if location_id is not None and not conn.execute(
            "SELECT 1 FROM locations WHERE id = %s AND warehouse_id = %s", (location_id, warehouse_id)).fetchone():
        raise ApiError(400, "bad_location", "The location does not belong to this warehouse")


def notify(conn: Connection, user_ids: list[int], kind: str, params: dict) -> None:
    for uid in sorted(set(user_ids)):
        conn.execute("INSERT INTO notifications (user_id, kind, params) VALUES (%s,%s,%s)", (uid, kind, Jsonb(params)))


def users_with(conn: Connection, perm: str) -> list[int]:
    rows = conn.execute("SELECT id, role, permissions FROM users WHERE status = 'active'").fetchall()
    return [r["id"] for r in rows if perm in resolve_permissions(r["role"], r["permissions"])]


LOW_MODELS = f"""SELECT m.id, m.name, m.min_stock,
        (SELECT count(*) FROM devices d WHERE d.model_id = m.id AND {AVAILABLE_SQL}) AS current
   FROM models m WHERE m.category_type = 'inventory' AND m.alert_enabled"""
LOW_ITEMS = """SELECT i.id, i.name, i.min_stock, i.unit,
        coalesce((SELECT sum(quantity) FROM item_stock s WHERE s.item_id = i.id), 0)::int AS current
   FROM items i WHERE i.alert_enabled"""


def low_stock(conn: Connection) -> list[dict]:
    alerts = []
    for kind, query in (("inventory", LOW_MODELS), ("other", LOW_ITEMS)):
        for r in conn.execute(f"SELECT * FROM ({query}) q WHERE current <= min_stock ORDER BY name").fetchall():
            alerts.append({"kind": kind, "severity": "critical" if r["current"] == 0 else "warning", **r})
    return alerts


def refresh_low_stock(conn: Connection) -> None:
    """Notify once when something becomes low, and re-arm once it is restocked."""
    recipients = None
    for table, query in (("models", LOW_MODELS), ("items", LOW_ITEMS)):
        conn.execute(f"""UPDATE {table} t SET low_notified = false WHERE t.low_notified
                         AND NOT EXISTS (SELECT 1 FROM ({query}) q WHERE q.id = t.id AND q.current <= q.min_stock)""")
        newly = conn.execute(f"""UPDATE {table} t SET low_notified = true FROM ({query}) q
                                 WHERE q.id = t.id AND q.current <= q.min_stock AND NOT t.low_notified
                                 RETURNING q.name, q.current, q.min_stock""").fetchall()
        for row in newly:
            recipients = users_with(conn, "dashboard") if recipients is None else recipients
            notify(conn, recipients, "low_stock", dict(row))
