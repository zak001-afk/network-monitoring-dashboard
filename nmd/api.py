"""The web API and dashboard server.

Run with:  uvicorn nmd.api:create_app --factory
"""
import os
import sqlite3
import time
from typing import Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles

from . import db
from .config import Settings, load_settings
from .schemas import DeviceIn, LoginIn, ThresholdsIn
from .security import DUMMY_HASH, LoginLimiter, create_token, decode_token, verify_password

DASHBOARD_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard")

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    # The dashboard only loads its own scripts and styles.
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'",
}


def _device_dict(row, uptime: Optional[float]) -> dict:
    # "degraded" is a flag on an up device; the API presents it as its own status.
    status = "degraded" if row["status"] == "up" and row["degraded"] else row["status"]
    return {
        "id": row["id"], "name": row["name"], "host": row["host"],
        "check_type": row["check_type"], "port": row["port"], "status": status,
        "last_checked": row["last_checked"], "latency_ms": row["last_latency_ms"],
        "loss_pct": row["last_loss_pct"], "jitter_ms": row["last_jitter_ms"],
        "latency_warn_ms": row["latency_warn_ms"], "loss_warn_pct": row["loss_warn_pct"],
        "status_since": row["status_since"], "uptime_24h": uptime,
    }


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or load_settings(require_secret=True)
    db.init_db(settings.db_path)
    limiter = LoginLimiter()
    bearer = HTTPBearer(auto_error=False)

    # API docs are switched off: they are an extra thing to expose and would need
    # third-party scripts that the content security policy blocks.
    app = FastAPI(title="Network Monitoring Dashboard", docs_url=None, redoc_url=None,
                  openapi_url=None)

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers[key] = value
        return response

    def get_conn():
        conn = db.connect(settings.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def current_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer),
                     conn: sqlite3.Connection = Depends(get_conn)):
        unauthorized = HTTPException(status_code=401, detail="Not authenticated",
                                     headers={"WWW-Authenticate": "Bearer"})
        if creds is None:
            raise unauthorized
        username = decode_token(creds.credentials, settings.secret_key)
        if username is None:
            raise unauthorized
        # Look the user up on every request, so a deleted user loses access at once
        # and role changes apply immediately.
        user = db.get_user(conn, username)
        if user is None:
            raise unauthorized
        return user

    def admin_only(user=Depends(current_user)):
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin role required")
        return user

    @app.post("/api/login")
    def login(body: LoginIn, request: Request, conn: sqlite3.Connection = Depends(get_conn)):
        client = request.client.host if request.client else "unknown"
        key = f"{client}|{body.username.lower()}"
        if limiter.is_locked(key):
            raise HTTPException(status_code=429, detail="Too many failed attempts. Try again later.")
        user = db.get_user(conn, body.username)
        # Always run one hash verification, whether or not the user exists.
        valid = verify_password(body.password, user["password_hash"] if user else DUMMY_HASH)
        if not user or not valid:
            limiter.record_failure(key)
            raise HTTPException(status_code=401, detail="Invalid username or password")
        limiter.reset(key)
        token = create_token(user["username"], settings.secret_key, settings.token_minutes)
        return {"token": token, "role": user["role"], "username": user["username"]}

    @app.get("/api/me")
    def me(user=Depends(current_user)):
        return {"username": user["username"], "role": user["role"]}

    @app.get("/api/summary")
    def summary(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_conn)):
        counts = {"up": 0, "degraded": 0, "down": 0, "unknown": 0}
        for row in db.list_devices(conn):
            counts[_device_dict(row, None)["status"]] += 1
        return {**counts, "total": sum(counts.values()), "server_time": int(time.time())}

    @app.get("/api/devices")
    def list_devices(user=Depends(current_user), conn: sqlite3.Connection = Depends(get_conn)):
        since = int(time.time()) - 86400
        return [_device_dict(r, db.uptime_percent(conn, r["id"], since)) for r in db.list_devices(conn)]

    @app.post("/api/devices", status_code=201)
    def add_device(body: DeviceIn, user=Depends(admin_only),
                   conn: sqlite3.Connection = Depends(get_conn)):
        device_id = db.add_device(conn, body.name, body.host, body.check_type, body.port)
        return _device_dict(db.get_device(conn, device_id), None)

    @app.delete("/api/devices/{device_id}", status_code=204)
    def remove_device(device_id: int, user=Depends(admin_only),
                      conn: sqlite3.Connection = Depends(get_conn)):
        if not db.delete_device(conn, device_id):
            raise HTTPException(status_code=404, detail="Device not found")

    @app.get("/api/devices/{device_id}/history")
    def history(device_id: int, limit: int = 100, user=Depends(current_user),
                conn: sqlite3.Connection = Depends(get_conn)):
        if db.get_device(conn, device_id) is None:
            raise HTTPException(status_code=404, detail="Device not found")
        return [dict(r) for r in db.device_history(conn, device_id, limit)]

    @app.get("/api/devices/{device_id}/metrics")
    def metrics(device_id: int, range: str = "24h", user=Depends(current_user),
                conn: sqlite3.Connection = Depends(get_conn)):
        if range not in db.METRIC_RANGES:
            raise HTTPException(status_code=400, detail="range must be one of: 1h, 24h, 7d")
        row = db.get_device(conn, device_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Device not found")
        seconds, bucket = db.METRIC_RANGES[range]
        latency_limit = row["latency_warn_ms"]
        if latency_limit is None:
            latency_limit = settings.latency_warn_ms
        loss_limit = row["loss_warn_pct"]
        if loss_limit is None:
            loss_limit = settings.loss_warn_pct
        return {
            "range": range, "seconds": seconds, "bucket_seconds": bucket,
            "server_time": int(time.time()),
            "latency_warn_ms": latency_limit, "loss_warn_pct": loss_limit,
            "default_latency_warn_ms": settings.latency_warn_ms,
            "default_loss_warn_pct": settings.loss_warn_pct,
            "points": db.device_metrics(conn, device_id, range),
        }

    @app.put("/api/devices/{device_id}/thresholds")
    def update_thresholds(device_id: int, body: ThresholdsIn, user=Depends(admin_only),
                          conn: sqlite3.Connection = Depends(get_conn)):
        if not db.set_thresholds(conn, device_id, body.latency_warn_ms, body.loss_warn_pct):
            raise HTTPException(status_code=404, detail="Device not found")
        return _device_dict(db.get_device(conn, device_id), None)

    @app.get("/api/incidents")
    def incidents(limit: int = 100, user=Depends(current_user),
                  conn: sqlite3.Connection = Depends(get_conn)):
        return [dict(r) for r in db.list_incidents(conn, limit)]

    @app.exception_handler(sqlite3.Error)
    async def database_error(request: Request, exc: sqlite3.Error):
        return JSONResponse(status_code=500, content={"detail": "Database error"})

    # Mounted last so that /api/* routes win over the static files.
    app.mount("/", StaticFiles(directory=DASHBOARD_DIR, html=True), name="dashboard")
    return app
