"""Multi-line requests and the automatic stock deduction."""
from concurrent.futures import ThreadPoolExecutor

from .conftest import Api


def test_one_request_takes_everything(w):
    model, cable, psu = w.model(), w.item("Cable", 50), w.item("PSU", 5)
    ids = w.devices(model, 3)
    w.request(("device", model, 2), ("item", cable, 20), ("item", psu, 1))
    assert w.stock(cable) == {"Main WH": 30} and w.stock(psu) == {"Main WH": 4}
    assert [w.device(i)["workflow_stage"] for i in ids] == ["RESERVED", "RESERVED", "IN_STORE"]
    lines = w.tech.get("/requests")["rows"][0]["lines"]
    assert len(lines) == 3 and [d["barcode"] for d in lines[0]["devices"]] == ["BC-1", "BC-2"]
    opts = w.tech.get("/requests/options")
    assert opts["devices"][0]["available"] == 1


def test_all_or_nothing(w):
    model, cable = w.model(), w.item("Cable", 10)
    w.devices(model, 1)
    err = w.request(("item", cable, 5), ("device", model, 2), expect=409)
    assert err["code"] == "insufficient_stock"
    assert err["details"] == [{"name": "Router", "requested": 2, "available": 1}]
    assert w.stock(cable) == {"Main WH": 10}
    assert w.tech.get("/requests")["total"] == 0 and w.store.get("/transactions", tx_type="REQ")["total"] == 0


def test_repeated_lines_are_added_up(w):
    cable = w.item("Cable", 10)
    w.request(("item", cable, 6), ("item", cable, 6), expect=409)
    w.request(("item", cable, 4), ("item", cable, 6))
    assert w.stock(cable) == {"Main WH": 0}


def test_cancel_and_reject_give_everything_back_once(w):
    model, cable = w.model(), w.item("Cable", 10)
    w.store.post(f"/items/{cable}/restock", warehouse_id=w.second, quantity=4)
    ids = w.devices(model, 2)
    for who, status in ((w.tech, "cancelled"), (w.admin, "rejected")):
        rid = w.request(("device", model, 2), ("item", cable, 13))["id"]
        assert w.stock(cable) == {"Main WH": 0, "Second WH": 1}
        who.put(f"/requests/{rid}", status=status)
        assert w.stock(cable) == {"Main WH": 10, "Second WH": 4}
        assert {w.device(i)["workflow_stage"] for i in ids} == {"IN_STORE"}
        who.put(f"/requests/{rid}", 409, status=status)
    assert w.stock(cable) == {"Main WH": 10, "Second WH": 4}


def test_approve_then_fulfil_hands_devices_to_requester(w):
    model = w.model()
    dev, = w.devices(model, 1)
    rid = w.request(("device", model, 1))["id"]
    w.tech.put(f"/requests/{rid}", 403, status="approved")
    w.admin.put(f"/requests/{rid}", status="approved")
    w.admin.put(f"/requests/{rid}", status="fulfilled")
    d = w.device(dev)
    assert (d["workflow_stage"], d["assigned_to"]) == ("DISPATCHED", w.tech.id)
    w.admin.put(f"/requests/{rid}", 409, status="cancelled")
    history = w.store.get(f"/devices/{dev}")["history"]
    assert history[0]["req_code"] == "REQ-0001"


def test_only_tested_devices_are_taken(w):
    model = w.model()
    w.devices(model, 1, status="Under Test")
    w.devices(model, 1, status="Faulty / Problem")
    w.request(("device", model, 1), expect=409)


def test_users_cannot_touch_each_others_requests(w):
    cable = w.item("Cable", 10)
    rid = w.request(("item", cable, 1))["id"]
    w.tech2.put(f"/requests/{rid}", 404, status="cancelled")
    assert w.tech2.get("/requests")["total"] == 0


def test_swap_reserved_device(w):
    model, other = w.model(), w.model("Switch")
    a, b = w.devices(model, 2)
    w.devices(other, 1)
    rid = w.request(("device", model, 1))["id"]
    w.admin.post(f"/requests/{rid}/swap", 409, old_device_id=a, new_code="BC-3")
    w.admin.post(f"/requests/{rid}/swap", old_device_id=a, new_code="sn-2")
    assert w.device(a)["workflow_stage"] == "IN_STORE" and w.device(b)["workflow_stage"] == "RESERVED"


def test_concurrent_requests_never_oversell(w):
    model, a, b = w.model(), w.item("A", 10), w.item("B", 10)
    w.devices(model, 5)
    clients = [Api("tech") for _ in range(8)]

    def send(i):
        lines = [("item", a, 2), ("item", b, 2), ("device", model, 1)]
        body = [{"kind": k, "id": ref, "quantity": q} for k, ref, q in (lines if i % 2 else reversed(lines))]
        return clients[i].http.post("/api/requests", json={"install_date": "2027-01-10", "lines": body}).status_code

    with ThreadPoolExecutor(8) as pool:
        codes = sorted(pool.map(send, range(8)))
    assert codes == [201] * 5 + [409] * 3
    assert w.stock(a) == w.stock(b) == {"Main WH": 0}
    taken = [d["serial"] for r in w.admin.get("/requests")["rows"] for line in r["lines"] for d in line["devices"]]
    assert len(taken) == len(set(taken)) == 5


def test_notifications_follow_the_request(w):
    cable = w.item("Cable", 10, alert_enabled=True, min_stock=5)
    rid = w.request(("item", cable, 6))["id"]
    kinds = [n["kind"] for n in w.admin.get("/notifications")["notifications"]]
    assert kinds.count("request_new") == 1 and kinds.count("low_stock") == 1
    w.store.post(f"/items/{cable}/issue", warehouse_id=w.main, quantity=1)
    assert [n["kind"] for n in w.admin.get("/notifications")["notifications"]].count("low_stock") == 1
    w.admin.put(f"/requests/{rid}", status="approved")
    inbox = w.tech.get("/notifications")
    assert inbox["unread"] == 1 and inbox["notifications"][0]["kind"] == "request_approved"
    w.tech.post("/notifications/read")
    assert w.tech.get("/notifications")["unread"] == 0
