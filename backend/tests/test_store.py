"""Workflow order, warehouses, transfers, stocktake, reports, import."""
import io

import openpyxl


def test_workflow_order(w):
    dev, = w.devices(w.model(), 1)
    w.act(w.admin, "INS", [dev], 409)
    w.act(w.store, "DISP", [dev], 400)
    w.act(w.store, "DISP", [dev], assigned_to=w.tech.id)
    w.act(w.store, "ACK", [dev], 403)
    w.act(w.tech, "INS", [dev], 409)
    w.act(w.tech, "ACK", [dev])
    w.act(w.tech, "INS", [dev], site="HQ")
    assert w.device(dev)["status"] == "In Operation" and w.device(dev)["site_name"] == "HQ"
    w.act(w.tech, "PUL", [dev], mark_faulty=True, fault_description="No power")
    w.act(w.tech, "INS", [dev], 409)
    w.act(w.tech, "RET", [dev])
    w.act(w.tech, "RCV", [dev], 403)
    w.act(w.store, "RCV", [dev], warehouse_id=w.second)
    d = w.device(dev)
    assert (d["workflow_stage"], d["warehouse"], d["assigned_to"], d["fault_description"]) == ("IN_REPAIR", "Second WH", None, "No power")
    w.store.post("/repair/action", device_id=dev, action="start_repair")
    w.store.post("/repair/action", device_id=dev, action="return_working", warehouse_id=w.main)
    detail = w.store.get(f"/devices/{dev}")
    assert detail["device"]["workflow_stage"] == "IN_STORE"
    assert detail["summary"] == {"faults": 1, "repairs": 1, "installs": 1}
    assert [h["tx_type"] for h in detail["history"]] == ["RPR", "RPR", "RCV", "RET", "PUL", "INS", "ACK", "DISP", "ADD"]


def test_bulk_action_is_all_or_nothing(w):
    a, b = w.devices(w.model(), 2)
    w.act(w.store, "DISP", [a], assigned_to=w.tech.id)
    assert w.act(w.store, "DISP", [a, b], 409, assigned_to=w.tech.id)["details"] == ["BC-1"]
    assert w.device(b)["workflow_stage"] == "IN_STORE"


def test_manual_edit_cannot_bypass_the_workflow(w):
    model = w.model()
    dev, = w.devices(model, 1)
    w.act(w.store, "DISP", [dev], assigned_to=w.tech.id)
    body = dict(barcode="BC-1", serial="SN-1", model_id=model, warehouse_id=w.main)
    w.store.put(f"/devices/{dev}", 409, **body, status="Faulty / Problem")
    w.store.post("/devices/bulk", 409, device_ids=[dev], warehouse_id=w.second)
    w.store.put(f"/devices/{dev}", **body, status="Tested / Working", notes="ok")


def test_warehouse_names_are_one_list(w):
    w.admin.post("/warehouses", 409, name="main wh")
    w.devices(w.model(), 1)
    w.admin("DELETE", f"/warehouses/{w.main}", 409)
    w.admin("DELETE", f"/warehouses/{w.second}")
    loc = w.store.post(f"/warehouses/{w.main}/locations", 201, name="Rack A")["id"]
    w.store.post(f"/warehouses/{w.main}/locations", 409, name="rack a")
    other = w.admin.post("/warehouses", 201, name="Third")["id"]
    w.store.post("/devices", 400, barcode="x", serial="x", model_id=1, warehouse_id=other, location_id=loc)


def test_transfer_and_issue(w):
    item = w.item("Cable", 10)
    move = dict(from_warehouse_id=w.main, to_warehouse_id=w.second)
    w.store.post(f"/items/{item}/transfer", 409, **move, quantity=11)
    w.store.post(f"/items/{item}/transfer", **move, quantity=4)
    assert w.stock(item) == {"Main WH": 6, "Second WH": 4}
    w.store.post(f"/items/{item}/issue", 409, warehouse_id=w.second, quantity=5)
    w.store.post(f"/items/{item}/transfer", 400, from_warehouse_id=w.main, to_warehouse_id=w.main, quantity=1)


def test_stocktake_settles_differences(w):
    model, item = w.model(), w.item("Cable", 20)
    a, b, c = w.devices(model, 3)
    away, = w.devices(model, 1, warehouse_id=w.second)
    w.request(("item", item, 5), ("device", model, 1))  # reserves device a, holds 5 cables still on the shelf
    st = w.store.post("/stocktakes", 201, warehouse_id=w.main)["id"]
    w.store.post("/stocktakes", 409, warehouse_id=w.main)
    scan = lambda code: w.store.post(f"/stocktakes/{st}/scan", code=code)  # noqa: E731
    assert scan("BC-1")["result"] == "matched" and scan("sn-2")["result"] == "matched"
    assert scan("BC-2")["repeated"] and scan("BC-4")["result"] == "unexpected" and scan("???")["result"] == "unknown"
    w.store.put(f"/stocktakes/{st}/count", item_id=item, counted=18)
    r = w.store.get(f"/stocktakes/{st}")["result"]
    assert r["matched"] == 2 and [d["id"] for d in r["missing"]] == [c] and [d["id"] for d in r["unexpected"]] == [away]
    assert r["items"][0]["expected"] == 20 and r["items"][0]["difference"] == -2
    w.store.post(f"/stocktakes/{st}/close", apply=True)
    assert w.stock(item) == {"Main WH": 13}
    assert w.device(c)["workflow_stage"] == "MISSING" and w.device(away)["warehouse"] == "Main WH"
    assert w.store.get(f"/stocktakes/{st}")["result"]["unknown"] == ["???"]
    w.store.post(f"/stocktakes/{st}/scan", 409, code="BC-1")
    w.act(w.store, "RCV", [c])
    assert w.device(c)["workflow_stage"] == "IN_STORE"


def test_stocktake_below_held_or_not_applied_changes_nothing(w):
    item = w.item("Cable", 10)
    w.request(("item", item, 8))
    st = w.store.post("/stocktakes", 201, warehouse_id=w.main)["id"]
    w.store.put(f"/stocktakes/{st}/count", item_id=item, counted=5)
    w.store.post(f"/stocktakes/{st}/close", 409, apply=True)
    w.store.post(f"/stocktakes/{st}/close", apply=False)
    assert w.stock(item) == {"Main WH": 2}


def test_consumption_nets_out_cancelled_requests(w):
    model, item = w.model(), w.item("Cable", 50)
    w.devices(model, 2)
    kept = w.request(("item", item, 7), ("device", model, 1))["id"]
    gone = w.request(("item", item, 9), ("device", model, 1))["id"]
    w.tech.put(f"/requests/{gone}", status="cancelled")
    w.admin.put(f"/requests/{kept}", status="fulfilled")
    w.store.post(f"/items/{item}/issue", warehouse_id=w.main, quantity=3)
    rows = w.store.get("/reports/consumption")["rows"]
    assert {r["name"]: r["quantity"] for r in rows} == {"Cable": 10, "Router": 1}
    assert w.store.get("/reports/consumption", start="2020-01-01", end="2020-02-01")["rows"] == []


def test_fault_and_custody_reports_with_excel(w):
    model = w.model("=EVIL()")
    a, _ = w.devices(model, 2)
    w.act(w.store, "DISP", [a], assigned_to=w.tech.id)
    assert w.store.get("/reports/custody")["rows"][0]["technician"] == "Tech"
    w.act(w.tech, "RET", [a], mark_faulty=True)
    assert w.store.get("/reports/faults")["rows"] == [{"name": "=EVIL()", "faults": 1, "devices": 1, "owned": 2}]
    for name in ("consumption", "faults", "custody"):
        sheet = openpyxl.load_workbook(io.BytesIO(w.store.get(f"/reports/{name}/export.xlsx").content)).active
        assert sheet.max_row >= 1
        assert not any(c.data_type == "f" for row in sheet for c in row)


def test_paging_and_dates(w):
    w.devices(w.model(), 7)
    page = w.store.get("/transactions", size=3, page=3)
    assert page["total"] == 7 and len(page["rows"]) == 1
    assert w.store.get("/transactions", end="2020-01-01")["total"] == 0
    assert w.admin.get("/audit-log", size=2)["total"] > 7
    w.store.get("/transactions", 400, size=100000)


def test_import_reports_bad_rows_and_keeps_good_ones(w):
    csv = ("barcode,serial,model_name,status,warehouse,location\n"
           "A1,S1,New Model,,main wh,Rack 1\nA1,S2,New Model,,Main WH,\nA3,,New Model,,,\nA4,S4,New Model,Weird,,\nA5,S5,New Model,,Main WH,rack 1\n")
    r = w.admin.post("/import", target="devices", csv_text=csv, auto_create=True)
    assert (r["inserted"], r["skipped"]) == (2, 3)
    assert len(w.admin.get("/warehouses")["warehouses"]) == 2
    assert {d["last_code"] for d in w.store.get("/devices")["rows"]} == {"RCV-0001"}
    items = "model_name,name,sku,quantity,warehouse\nCat,Cable,S1,25,Main WH\nCat,Bad,S2,-4,Main WH\n"
    r = w.admin.post("/import", target="items", csv_text=items, auto_create=True)
    assert (r["inserted"], r["skipped"]) == (1, 1)
    r = w.admin.post("/import", target="devices", csv_text="barcode,serial,model_name\nZ,Z,Nope\n", auto_create=False)
    assert r["inserted"] == 0


def test_clear_waits_for_open_requests(w):
    item = w.item("Cable", 5)
    rid = w.request(("item", item, 1))["id"]
    w.admin.post("/admin/clear", 409, target="items")
    w.tech.put(f"/requests/{rid}", status="cancelled")
    for target in ("requests", "items", "other_models", "devices", "inventory_models", "transactions", "audit_log"):
        w.admin.post("/admin/clear", target=target)
    w.store.post("/admin/clear", 403, target="devices")
