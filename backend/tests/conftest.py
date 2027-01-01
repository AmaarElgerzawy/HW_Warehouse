"""Tests run only against TEST_DATABASE_URL, inside a throwaway schema that is dropped afterwards."""
import os
import secrets

import psycopg
import pytest

URL = os.environ.get("TEST_DATABASE_URL")
if not URL:
    pytest.exit("Set TEST_DATABASE_URL to a disposable PostgreSQL. Never the central database.", 2)
SCHEMA = f"hwtest_{secrets.token_hex(5)}"
os.environ.update(DATABASE_URL=URL, DB_SCHEMA=SCHEMA, COOKIE_SECURE="0", PBKDF2_ITERATIONS="1000", DB_POOL_SIZE="12")

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402
from app.security import hash_password  # noqa: E402

PASSWORD = "Str0ng-pass!"


@pytest.fixture(scope="session")
def server():
    with TestClient(app) as client:
        yield client
    with psycopg.connect(URL) as conn:
        conn.execute(f"DROP SCHEMA {SCHEMA} CASCADE")


class Api:
    def __init__(self, username=None):
        self.http = TestClient(app, headers={"X-Requested-With": "hw"})
        self.id = None
        if username:
            r = self.http.post("/api/auth/login", json={"username": username, "password": PASSWORD})
            assert r.status_code == 200, r.text
            self.id = r.json()["user"]["id"]

    def __call__(self, method, path, expect=200, **kw):
        r = self.http.request(method, "/api" + path, **kw)
        assert r.status_code == expect, f"{method} {path}: {r.status_code} {r.text}"
        return r.json() if "json" in r.headers.get("content-type", "") else r

    def get(self, path, expect=200, **params):
        return self("GET", path, expect, params=params)

    def post(self, path, expect=200, **body):
        return self("POST", path, expect, json=body)

    def put(self, path, expect=200, **body):
        return self("PUT", path, expect, json=body)


def add_user(name, role, perms=None, status="active"):
    with db.tx() as conn:
        conn.execute("INSERT INTO users (username, full_name, password_hash, role, status, permissions) VALUES (%s,%s,%s,%s,%s,%s)",
                     (name, name.title(), hash_password(PASSWORD), role, status, perms))


class World:
    """A clean database with four users, two warehouses and helpers that stock them."""

    def __init__(self):
        for args in (("admin", "admin"), ("store", "store_repair"), ("tech", "installer"), ("tech2", "installer")):
            add_user(*args)
        self.admin, self.store, self.tech, self.tech2 = (Api(n) for n in ("admin", "store", "tech", "tech2"))
        self.main = self.admin.post("/warehouses", 201, name="Main WH")["id"]
        self.second = self.admin.post("/warehouses", 201, name="Second WH")["id"]
        self.n = 0

    def model(self, name="Router", category="inventory", **kw):
        return self.admin.post("/models", 201, name=name, category_type=category, **kw)["id"]

    def devices(self, model, count, **kw):
        ids = []
        for _ in range(count):
            self.n += 1
            body = {"barcode": f"BC-{self.n}", "serial": f"SN-{self.n}", "model_id": model, "warehouse_id": self.main, **kw}
            ids.append(self.store.post("/devices", 201, **body)["id"])
        return ids

    def item(self, name="Cable", quantity=0, **kw):
        cat = f"cat {name}"
        return self.store.post("/items", 201, name=name, model_id=self.model(cat, "other"), warehouse_id=self.main,
                               quantity=quantity, **kw)["id"]

    def request(self, *lines, by=None, expect=201):
        return (by or self.tech).post("/requests", expect, install_date="2027-01-10", site_name="Site A",
                                      lines=[{"kind": k, "id": i, "quantity": q} for k, i, q in lines])

    def stock(self, item):
        row = next(i for i in self.store.get("/items")["items"] if i["id"] == item)
        return {s["warehouse"]: s["quantity"] for s in row["stock"]}

    def device(self, device_id):
        return self.store.get(f"/devices/{device_id}")["device"]

    def act(self, who, action, ids, expect=200, **kw):
        return who.post("/workflow/action", expect, action=action, device_ids=ids, **kw)


@pytest.fixture
def w(server):
    with db.tx() as conn:
        # schema_migrations stays: emptied, the next server to start would run every migration again.
        tables = [r["tablename"] for r in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname=%s AND tablename<>'schema_migrations'", (SCHEMA,))]
        conn.execute(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE")
    return World()
