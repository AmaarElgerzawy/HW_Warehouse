"""HW Warehouse API. Run: uvicorn app.main:app"""
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.exceptions import HTTPException

from . import accounts, db
from .errors import ApiError
from .events import hub
from .middleware import GuardMiddleware
from .routes import admin, auth, catalog, devices, items, live, reports, requests, stocktakes, workflow

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("hw")

STATIC_DIR = Path(os.environ.get("STATIC_DIR", Path(__file__).resolve().parents[2] / "frontend" / "dist")).resolve()


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.migrate()
    db.open_pool()
    hub.start()
    accounts.watcher.start()
    yield
    accounts.watcher.stop()
    hub.stop()
    db.close_pool()


app = FastAPI(title="HW Warehouse", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GuardMiddleware)
for module in (auth, catalog, devices, items, requests, workflow, stocktakes, reports, admin, live):
    app.include_router(module.router, prefix="/api")


@app.exception_handler(ApiError)
def on_api_error(_: Request, exc: ApiError):
    return JSONResponse(exc.body(), exc.status)


@app.exception_handler(RequestValidationError)
def on_invalid(_: Request, exc: RequestValidationError):
    fields = [".".join(str(p) for p in e["loc"][1:]) + ": " + e["msg"] for e in exc.errors()]
    return JSONResponse(ApiError(400, "invalid_input", "Invalid input", fields).body(), 400)


@app.exception_handler(HTTPException)
def on_http(_: Request, exc: HTTPException):
    return JSONResponse(ApiError(exc.status_code, "http_error", str(exc.detail)).body(), exc.status_code)


@app.exception_handler(psycopg.errors.UniqueViolation)
def on_duplicate(_: Request, exc: psycopg.errors.UniqueViolation):
    return JSONResponse(ApiError(409, "duplicate", "This value already exists",
                                 [exc.diag.constraint_name or ""]).body(), 409)


@app.exception_handler(psycopg.errors.ForeignKeyViolation)
def on_reference(_: Request, __: Exception):
    return JSONResponse(ApiError(409, "in_use", "It is still used by other records").body(), 409)


@app.exception_handler(psycopg.errors.DeadlockDetected)
def on_deadlock(_: Request, __: Exception):
    return JSONResponse(ApiError(409, "retry", "Someone changed the same records. Try again").body(), 409)


@app.exception_handler(psycopg.OperationalError)
def on_db_down(_: Request, exc: Exception):
    log.error("Database unavailable: %s", type(exc).__name__)
    return JSONResponse(ApiError(503, "db_down", "Database unavailable").body(), 503)


@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    with db.tx() as conn:
        conn.execute("SELECT 1")
    return {"ok": True}


@app.api_route("/{path:path}", methods=["GET", "HEAD"])
def frontend(path: str):
    if path == "api" or path.startswith("api/"):
        raise ApiError(404, "not_found", "Endpoint not found")
    target = (STATIC_DIR / path).resolve()
    if not (target.is_relative_to(STATIC_DIR) and target.is_file()):
        target = STATIC_DIR / "index.html"
        if not target.is_file():
            raise ApiError(404, "not_built", "Frontend is not built")
    # Vite puts a content hash in every name under assets/, so those can be cached forever.
    cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
    return FileResponse(target, headers={"Cache-Control": cache})
