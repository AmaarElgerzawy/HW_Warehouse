import base64

import pytest

from app import db
from .conftest import PASSWORD, Api, add_user


def test_no_default_accounts(server):
    with db.tx() as conn:
        conn.execute("TRUNCATE users CASCADE")
    for name, pw in (("admin", "admin123"), ("store", "store123"), ("install", "install123")):
        Api().post("/auth/login", 401, username=name, password=pw)


def test_permissions_are_enforced_by_the_server(w):
    ids = w.devices(w.model(), 1)
    add_user("limited", "store_repair", ["dashboard"])
    limited = Api("limited")
    limited.get("/dashboard")
    for method, path in (("GET", "/devices"), ("DELETE", f"/devices/{ids[0]}"), ("GET", "/items"), ("GET", "/repair"),
                         ("GET", "/transactions"), ("GET", "/stocktakes"), ("GET", "/reports/faults"),
                         ("GET", "/devices/export.csv"), ("GET", "/installers"), ("GET", "/requests")):
        limited(method, path, 403)
    limited.get(f"/devices/{ids[0]}", 404)
    w.device(ids[0])


@pytest.mark.parametrize("path", ["/users", "/audit-log", "/import/template.csv?target=devices"])
def test_admin_routes_refuse_everyone_else(w, path):
    # Holding the permission by name must not be enough.
    add_user("sneaky", "store_repair", ["audit"])
    for who in (w.store, w.tech, Api("sneaky")):
        who("GET", path, 403)
    Api()("GET", path, 401)


def test_every_api_route_needs_a_session(server):
    from app.main import app
    public = {"/api/auth/config", "/api/auth/login", "/api/auth/register", "/api/auth/logout"}
    checked = 0
    for route in walk(app.routes):
        path = route.path.replace("{device_id}", "1").replace("{name}", "faults")
        for part in ("model_id", "warehouse_id", "location_id", "item_id", "request_id", "stocktake_id", "user_id", "photo_id"):
            path = path.replace("{%s}" % part, "1")
        if not path.startswith("/api/") or path in public:
            continue
        for method in route.methods - {"HEAD"}:
            r = Api().http.request(method, path, json={} if method in ("POST", "PUT") else None)
            assert r.status_code == 401, f"{method} {path} -> {r.status_code}"
            checked += 1
    assert checked > 50


def walk(routes, prefix=""):
    """Yield leaf API routes however this FastAPI version nests included routers."""
    from types import SimpleNamespace
    for r in routes:
        inner = getattr(r, "original_router", None)
        if inner is not None:
            ctx = getattr(r, "include_context", None)
            yield from walk(inner.routes, prefix + (getattr(ctx, "prefix", "") or ""))
        elif getattr(r, "methods", None):
            yield SimpleNamespace(path=prefix + r.path, methods=set(r.methods))


def test_login_is_throttled(w):
    codes = [Api().http.post("/api/auth/login", json={"username": "admin", "password": f"bad{i}"}).status_code for i in range(12)]
    assert codes[:7] == [401] * 7 and codes[-1] == 429
    # Even the right password waits, otherwise guessing would still pay off.
    Api().post("/auth/login", 429, username="admin", password=PASSWORD)


def test_cookie_is_httponly_and_token_not_exposed(w):
    r = Api().http.post("/api/auth/login", json={"username": "store", "password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    token = r.cookies["hw_session"]
    assert token not in r.text
    with db.tx() as conn:
        assert not conn.execute("SELECT 1 FROM sessions WHERE token_hash=%s", (token,)).fetchone()
    assert Api().http.get(f"/api/devices?token={token}").status_code == 401


def test_csrf_header_and_size_limit(w):
    assert w.admin.http.post("/api/models", json={}, headers={"X-Requested-With": ""}).status_code == 403
    assert w.admin.http.post("/api/models", content=b"x" * (10 * 1024 * 1024 + 1)).status_code == 413


def test_logout_and_disable_end_the_session(w):
    w.tech.post("/auth/logout")
    w.tech.get("/auth/me", 401)
    w.admin.put(f"/users/{w.tech2.id}/status", status="disabled")
    w.tech2.get("/auth/me", 401)


def test_reset_password_is_random_and_must_be_changed(w):
    first = w.admin.post(f"/users/{w.tech.id}/reset-password")["password"]
    second = w.admin.post(f"/users/{w.tech.id}/reset-password")["password"]
    assert first != second and "hw123456" not in (first, second)
    w.tech.get("/auth/me", 401)
    user = Api()
    assert user.post("/auth/login", username="tech", password=second)["user"]["must_change_password"]
    assert user.get("/requests", 403)["code"] == "must_change_password"
    user.post("/auth/change-password", 400, current_password=second, new_password="short")
    user.post("/auth/change-password", 400, current_password="wrong", new_password="Another-pass1")
    user.post("/auth/change-password", current_password=second, new_password="Another-pass1")
    user.get("/requests")
    Api().post("/auth/login", 401, username="tech", password=second)


def test_registration_waits_for_approval_and_cannot_ask_for_admin(w):
    Api().post("/auth/register", 400, username="evil", full_name="Evil", password="Long-enough1", role="admin")
    Api().post("/auth/register", 201, username="newbie", full_name="New", password="Long-enough1")
    Api().post("/auth/login", 403, username="newbie", password="Long-enough1")
    uid = next(u["id"] for u in w.admin.get("/users")["users"] if u["username"] == "newbie")
    w.admin.put(f"/users/{uid}/status", status="active")
    Api().post("/auth/login", username="newbie", password="Long-enough1")


def test_last_admin_is_protected(w):
    w.admin.put(f"/users/{w.admin.id}/status", 409, status="disabled")
    w.admin.put(f"/users/{w.admin.id}", 409, full_name="A", role="installer", permissions=[])


def test_installer_sees_only_own_devices(w):
    a, b = w.devices(w.model(), 2)
    w.act(w.store, "DISP", [a], assigned_to=w.tech.id)
    w.act(w.store, "DISP", [b], assigned_to=w.tech2.id)
    assert [d["id"] for d in w.tech.get("/installer/devices")["devices"]] == [a]
    w.tech.get(f"/devices/{b}", 404)
    w.tech.get("/devices/lookup", 404, code="BC-2")
    w.act(w.tech, "ACK", [b], 403)


def test_bad_input_gets_400_not_a_dropped_connection(w):
    w.admin("PUT", "/models/abc", 400, json={"name": "x"})
    w.tech.post("/requests", 400, install_date="2027-01-01", lines=[{"kind": "item", "id": 1, "quantity": "abc"}])
    w.tech.post("/requests", 400, install_date="nonsense", lines=[{"kind": "item", "id": 1, "quantity": 1}])
    w.tech.post("/requests", 400, install_date="2027-01-01", lines=[{"kind": "item", "id": 1, "quantity": -5}])
    w.admin("POST", "/models", 400, content=b"{broken", headers={"Content-Type": "application/json"})


def test_search_text_is_not_sql(w):
    w.devices(w.model(), 2)
    assert w.store.get("/devices", search="' OR 1=1 --")["total"] == 0
    assert w.store.get("/devices", search="%")["total"] == 0


def test_static_cannot_escape(server):
    for path in ("/../backend/app/main.py", "/%2e%2e/%2e%2e/backend/app/main.py", "/..%5c..%5cREADME.md"):
        assert "FastAPI" not in server.get(path).text and "Warehouse Management" not in server.get(path).text


def test_photos_accept_images_only(w):
    dev, = w.devices(w.model(), 1)
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 50).decode()
    html = base64.b64encode(b"<script>alert(1)</script>").decode()
    w.store.post(f"/devices/{dev}/photos", 400, kind="fault", data=html)
    w.store.post(f"/devices/{dev}/photos", 400, kind="fault", data="***")
    pid = w.store.post(f"/devices/{dev}/photos", 201, kind="fault", data=png)["id"]
    r = w.store.get(f"/photos/{pid}")
    assert r.headers["content-type"] == "image/png" and r.headers["x-content-type-options"] == "nosniff"
    w.tech.get(f"/photos/{pid}", 404)


def test_health_and_head(server):
    assert server.get("/health").json() == {"ok": True}
    assert server.head("/health").status_code == 200
