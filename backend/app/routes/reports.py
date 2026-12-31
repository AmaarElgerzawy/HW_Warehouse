"""Dashboard, transaction log and the Excel reports."""
import io
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Response
from openpyxl import Workbook
from openpyxl.styles import Font

from ..common import AVAILABLE_SQL, Page, Where, low_stock
from ..db import tx
from ..security import User, require
from .devices import csv_cell

router = APIRouter()
Report = Literal["consumption", "faults", "custody"]


@router.get("/dashboard")
def dashboard(user: User = Depends(require("dashboard"))):
    with tx() as conn:
        kpis = conn.execute(
            f"""SELECT count(*)::int AS total_devices, count(*) FILTER (WHERE {AVAILABLE_SQL})::int AS available_store,
                       count(*) FILTER (WHERE d.status = 'In Operation')::int AS in_operation,
                       count(*) FILTER (WHERE d.status IN ('Faulty / Problem','Under Repair','Damaged / Scrap'))::int
                           AS faulty_repair,
                       (SELECT count(*) FROM models WHERE category_type = 'inventory')::int AS total_models,
                       (SELECT count(*) FROM requests WHERE status IN ('pending','approved'))::int AS active_requests
                FROM devices d""").fetchone()
        by_status = conn.execute("SELECT status, count(*)::int AS cnt FROM devices GROUP BY status ORDER BY cnt DESC").fetchall()
        by_model = conn.execute(
            f"""SELECT m.name, count(d.id)::int AS total, count(d.id) FILTER (WHERE {AVAILABLE_SQL})::int AS available
                FROM models m LEFT JOIN devices d ON d.model_id = m.id WHERE m.category_type = 'inventory'
                GROUP BY m.id ORDER BY total DESC, m.name""").fetchall()
        alerts = low_stock(conn)
    if not user.can("requests"):
        kpis.pop("active_requests")
    return {"kpis": {**kpis, "alerts_count": len(alerts)}, "by_status": by_status, "by_model": by_model, "alerts": alerts}


@router.get("/transactions")
def transactions(search: str = "", tx_type: str = "", start: date | None = None, end: date | None = None,
                 page: Page = Depends(), _: User = Depends(require("transactions"))):
    where = Where()
    where.search(search, "tx_code", "serial", "barcode", "item_name", "model_name", "username")
    if tx_type:
        where.add("tx_type = %s", tx_type)
    where.dates("created_at", start, end)
    with tx() as conn:
        return page.fetch(conn, "SELECT * FROM transactions" + where.sql, where.params, "id DESC")


def build(conn, name: Report, start: date | None, end: date | None) -> tuple[list[str], list[dict]]:
    where = Where()
    where.dates("t.created_at", start, end)
    if name == "consumption":
        # REQ takes stock and REL gives it back, so cancelled requests cancel out. A dispatch that belongs to a
        # request was already counted when the request took it.
        where.add("(t.tx_type IN ('REQ','REL') OR (t.tx_type = 'DISP' AND t.request_id IS NULL))")
        query = """SELECT to_char(t.created_at, 'YYYY-MM') AS month, t.entity_type AS kind,
                          CASE t.entity_type WHEN 'item' THEN t.item_name ELSE t.model_name END AS name,
                          sum(CASE t.tx_type WHEN 'REL' THEN -t.quantity ELSE t.quantity END)::int AS quantity
                   FROM transactions t""" + where.sql + """ GROUP BY 1, 2, 3
                   HAVING sum(CASE t.tx_type WHEN 'REL' THEN -t.quantity ELSE t.quantity END) <> 0
                   ORDER BY 1 DESC, 4 DESC, 3"""
        columns = ["month", "kind", "name", "quantity"]
    elif name == "faults":
        where.add("t.is_fault")
        query = """SELECT t.model_name AS name, count(*)::int AS faults, count(DISTINCT t.serial)::int AS devices,
                          (SELECT count(*) FROM devices d WHERE d.model_id = t.model_id)::int AS owned
                   FROM transactions t""" + where.sql + " GROUP BY t.model_id, t.model_name ORDER BY 2 DESC, 1"
        columns = ["name", "faults", "devices", "owned"]
    else:
        where = Where()  # Custody is a picture of now, so dates do not apply.
        query = """SELECT u.full_name AS technician, m.name, d.barcode, d.serial, d.workflow_stage AS stage, d.site_name,
                          d.updated_at::date AS since
                   FROM devices d JOIN users u ON u.id = d.assigned_to JOIN models m ON m.id = d.model_id
                   WHERE d.workflow_stage IN ('DISPATCHED','ACKNOWLEDGED','PULLED','RETURNED')
                   ORDER BY u.full_name, m.name, d.barcode"""
        columns = ["technician", "name", "barcode", "serial", "stage", "site_name", "since"]
    return columns, conn.execute(query, where.params).fetchall()


@router.get("/reports/{name}")
def report(name: Report, start: date | None = None, end: date | None = None, _: User = Depends(require("reports"))):
    with tx() as conn:
        columns, rows = build(conn, name, start, end)
    return {"columns": columns, "rows": rows}


@router.get("/reports/{name}/export.xlsx")
def export(name: Report, start: date | None = None, end: date | None = None, lang: Literal["ar", "en"] = "ar",
           _: User = Depends(require("reports"))):
    with tx() as conn:
        columns, rows = build(conn, name, start, end)
    book = Workbook()
    sheet = book.active
    sheet.title = name
    sheet.sheet_view.rightToLeft = lang == "ar"
    sheet.append([HEADINGS[c][lang == "en"] for c in columns])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for r in rows:
        sheet.append([r[c] if isinstance(r[c], (int, date)) else csv_cell(r[c]) for c in columns])
    for letter in "ABCDEFG"[:len(columns)]:
        sheet.column_dimensions[letter].width = 24
    sheet.freeze_panes = "A2"
    out = io.BytesIO()
    book.save(out)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'})


HEADINGS = {
    "month": ("الشهر", "Month"), "kind": ("النوع", "Kind"), "name": ("الصنف / الموديل", "Item / Model"),
    "quantity": ("الكمية", "Quantity"), "faults": ("عدد الأعطال", "Faults"), "devices": ("أجهزة تعطلت", "Devices affected"),
    "owned": ("إجمالي الأجهزة", "Devices owned"), "technician": ("الفني", "Technician"), "barcode": ("الباركود", "Barcode"),
    "serial": ("السيريال", "Serial"), "stage": ("المرحلة", "Stage"), "site_name": ("الموقع", "Site"),
    "since": ("منذ", "Since"),
}
