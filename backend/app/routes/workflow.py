"""Moving devices between the store, installers, sites and repair, in the allowed order only."""
from typing import Literal

from fastapi import APIRouter, Depends

from ..common import (DEVICE_SELECT, FAULTY, Body, Ids, Text, Where, audit, check_location, lock_devices, log_device,
                      next_code, refresh_low_stock, warehouse_name)
from ..db import tx
from ..errors import ApiError
from ..events import publish
from ..security import User, current_user, require

router = APIRouter()

# action: (stages it may start from, stage it leads to, permission needed)
ACTIONS = {
    "DISP": (("IN_STORE",), "DISPATCHED", "workflow"),
    "ACK": (("DISPATCHED",), "ACKNOWLEDGED", "installer"),
    "INS": (("ACKNOWLEDGED", "PULLED"), "INSTALLED", "installer"),
    "PUL": (("INSTALLED",), "PULLED", "installer"),
    "RET": (("DISPATCHED", "ACKNOWLEDGED", "PULLED"), "RETURNED", "installer"),
    "RCV": (("RETURNED", "DISPATCHED", "MISSING"), "IN_STORE", "workflow"),
}


class ActionIn(Body):
    action: Literal["DISP", "ACK", "INS", "PUL", "RET", "RCV"]
    device_ids: Ids
    assigned_to: int | None = None
    site: Text = ""
    warehouse_id: int | None = None
    location_id: int | None = None
    mark_faulty: bool = False
    fault_description: Text = ""
    notes: Text = ""


class RepairIn(Body):
    device_id: int
    action: Literal["start_repair", "return_working", "mark_scrap"]
    warehouse_id: int | None = None
    fault_description: Text = ""
    notes: Text = ""


@router.get("/installers")
def installers(_: User = Depends(require("workflow"))):
    with tx() as conn:
        return {"installers": conn.execute("""SELECT id, username, full_name FROM users
                                              WHERE role='installer' AND status='active' ORDER BY full_name""").fetchall()}


@router.get("/installer/devices")
def my_devices(user: User = Depends(require("installer"))):
    where = Where()
    where.add("d.workflow_stage IN ('DISPATCHED','ACKNOWLEDGED','INSTALLED','PULLED','RETURNED')")
    if not user.is_admin:
        where.add("d.assigned_to = %s", user.id)
    with tx() as conn:
        return {"devices": conn.execute(DEVICE_SELECT + where.sql + " ORDER BY d.updated_at DESC",
                                        where.params).fetchall()}


@router.post("/workflow/action")
def act(body: ActionIn, user: User = Depends(current_user)):
    allowed, stage, perm = ACTIONS[body.action]
    if not user.can(perm):
        raise ApiError(403, "forbidden", "You do not have permission for this action")
    with tx() as conn:
        devices = lock_devices(conn, body.device_ids)
        if perm == "installer" and not user.is_admin and any(d["assigned_to"] != user.id for d in devices):
            raise ApiError(403, "not_yours", "Some devices are not assigned to you")
        wrong = [d["barcode"] for d in devices if d["workflow_stage"] not in allowed]
        if body.action in ("DISP", "INS"):
            wrong += [d["barcode"] for d in devices if d["status"] in FAULTY and d["barcode"] not in wrong]
        if wrong:
            raise ApiError(409, "bad_stage", f"{body.action} is not allowed for these devices now", wrong)
        if body.action == "DISP" and not conn.execute(
                "SELECT 1 FROM users WHERE id=%s AND role='installer' AND status='active'", (body.assigned_to,)).fetchone():
            raise ApiError(400, "bad_installer", "Choose an active installer")
        if body.action == "RCV" and body.warehouse_id:
            warehouse_name(conn, body.warehouse_id)
            check_location(conn, body.warehouse_id, body.location_id)
        code = next_code(conn, body.action)
        for dev in devices:
            apply(conn, user, body, dev, stage, code)
        refresh_low_stock(conn)
        audit(conn, user, f"WORKFLOW_{body.action}", code, f"Processed {len(devices)} device(s)")
        publish(conn, "devices")
    return {"code": code, "count": len(devices)}


def apply(conn, user: User, body: ActionIn, dev: dict, stage: str, code: str) -> None:
    new = {k: dev[k] for k in ("status", "fault_description", "assigned_to", "site_name", "warehouse_id", "location_id")}
    faulty = body.action in ("PUL", "RET", "RCV") and body.mark_faulty
    if body.action == "DISP":
        new.update(assigned_to=body.assigned_to, location_id=None)
    elif body.action == "INS":
        new.update(status="In Operation", site_name=body.site)
    elif body.action == "PUL":
        # Whatever comes off a site is tested again before it counts as working.
        new.update(status="Under Test", site_name="")
    elif body.action == "RCV":
        if body.warehouse_id:
            new.update(warehouse_id=body.warehouse_id, location_id=body.location_id)
        new.update(assigned_to=None, site_name="")
    if faulty and dev["status"] not in FAULTY:
        new.update(status="Faulty / Problem")
    if faulty:
        new.update(fault_description=body.fault_description or body.notes or dev["fault_description"])
    if body.action == "RCV" and new["status"] in FAULTY:
        stage = "IN_REPAIR"
    conn.execute(
        """UPDATE devices SET workflow_stage=%s, status=%s, fault_description=%s, assigned_to=%s, site_name=%s,
               warehouse_id=%s, location_id=%s, last_code=%s, updated_at=now() WHERE id=%s""",
        (stage, new["status"], new["fault_description"], new["assigned_to"], new["site_name"], new["warehouse_id"],
         new["location_id"], code, dev["id"]))
    log_device(conn, user, code, body.action, dev, dev["workflow_stage"], stage,
               " — ".join(p for p in (body.site, body.fault_description, body.notes) if p),
               is_fault=new["status"] in FAULTY and dev["status"] not in FAULTY)


@router.get("/repair")
def repair_list(search: str = "", _: User = Depends(require("repair"))):
    where = Where()
    where.add("(d.status IN ('Faulty / Problem','Under Repair','Damaged / Scrap') OR d.workflow_stage = 'IN_REPAIR')")
    where.search(search, "d.serial", "d.barcode", "m.name", "d.fault_description", "d.item_name")
    with tx() as conn:
        return {"devices": conn.execute(DEVICE_SELECT + where.sql + " ORDER BY d.updated_at DESC",
                                        where.params).fetchall()}


@router.post("/repair/action")
def repair(body: RepairIn, user: User = Depends(require("repair"))):
    with tx() as conn:
        dev = lock_devices(conn, [body.device_id])[0]
        if dev["workflow_stage"] != "IN_REPAIR" or dev["status"] == "Damaged / Scrap":
            raise ApiError(409, "bad_stage", "Receive the device into the store first", [dev["barcode"]])
        status = {"start_repair": "Under Repair", "return_working": "Tested / Working",
                  "mark_scrap": "Damaged / Scrap"}[body.action]
        working = body.action == "return_working"
        warehouse_id = dev["warehouse_id"]
        if working and body.warehouse_id:
            warehouse_name(conn, body.warehouse_id)
            warehouse_id = body.warehouse_id
        code = next_code(conn, "RPR")
        conn.execute(
            """UPDATE devices SET status=%s, workflow_stage=%s, warehouse_id=%s, location_id=%s, fault_description=%s,
                   last_code=%s, updated_at=now() WHERE id=%s""",
            (status, "IN_STORE" if working else "IN_REPAIR", warehouse_id,
             dev["location_id"] if warehouse_id == dev["warehouse_id"] else None,
             "" if working else body.fault_description or dev["fault_description"], code, dev["id"]))
        # The fault text leaves the device once repaired, so history keeps it.
        log_device(conn, user, code, "RPR", dev, dev["status"], status, body.notes or dev["fault_description"])
        refresh_low_stock(conn)
        audit(conn, user, "REPAIR_ACTION", dev["barcode"], f"{code}: {dev['status']} -> {status}")
        publish(conn, "devices")
    return {"code": code, "status": status}
