"""Two real server processes on one database: the reason for moving to PostgreSQL."""
import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

from .conftest import PASSWORD


@pytest.fixture
def pair(w):
    procs, urls = [], []
    for _ in range(2):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                                      env=os.environ.copy(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        urls.append(f"http://127.0.0.1:{port}")
    deadline = time.time() + 25
    for url in urls:
        while True:
            try:
                httpx.get(url + "/health").raise_for_status()
                break
            except httpx.HTTPError:
                assert time.time() < deadline, "server did not start"
                time.sleep(0.2)
    yield urls
    for p in procs:
        p.kill()
        p.wait(10)


def test_session_stock_and_live_updates_are_shared(w, pair):
    item = w.item("Cable", 10)
    one, two = (httpx.Client(base_url=u, headers={"X-Requested-With": "hw"}, timeout=10) for u in pair)
    assert one.post("/api/auth/login", json={"username": "tech", "password": PASSWORD}).status_code == 200
    two.cookies = one.cookies
    assert two.get("/api/auth/me").json()["user"]["username"] == "tech"
    with two.stream("GET", "/api/events") as stream:
        lines = stream.iter_lines()
        assert next(lines) == ": connected"
        started = time.time()
        r = one.post("/api/requests", json={"install_date": "2027-01-10", "lines": [{"kind": "item", "id": item, "quantity": 4}]})
        assert r.status_code == 201
        assert any("requests" in line for line in lines)
        assert time.time() - started < 5
    assert two.get("/api/requests/options").json()["items"][0]["available"] == 6
