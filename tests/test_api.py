"""HTTP tests for the API: login, roles, device management, metrics and headers."""
import pytest
from fastapi.testclient import TestClient

from nmd import db
from nmd.api import create_app
from nmd.config import Settings
from nmd.security import hash_password

ADMIN_PASSWORD = "admin password 123"
VIEWER_PASSWORD = "viewer password 123"


@pytest.fixture
def app(tmp_path):
    settings = Settings(db_path=str(tmp_path / "api.db"), secret_key="s" * 40)
    application = create_app(settings)
    conn = db.connect(settings.db_path)
    try:
        db.add_user(conn, "admin", hash_password(ADMIN_PASSWORD), "admin")
        db.add_user(conn, "viewer", hash_password(VIEWER_PASSWORD), "viewer")
    finally:
        conn.close()
    return application


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def login(client, username, password):
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def add_device(client, token, **overrides):
    payload = {"name": "Router", "host": "192.168.10.1", "check_type": "ping"}
    payload.update(overrides)
    return client.post("/api/devices", headers=auth(token), json=payload)


def test_login_and_me(client):
    token = login(client, "admin", ADMIN_PASSWORD)
    response = client.get("/api/me", headers=auth(token))
    assert response.status_code == 200
    assert response.json() == {"username": "admin", "role": "admin"}


def test_login_rejects_a_bad_password(client):
    response = client.post("/api/login", json={"username": "admin", "password": "wrong password"})
    assert response.status_code == 401


def test_requests_need_a_valid_token(client):
    assert client.get("/api/devices").status_code == 401
    assert client.get("/api/summary").status_code == 401
    assert client.get("/api/devices", headers=auth("garbage")).status_code == 401


def test_security_headers_are_sent(client):
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]


def test_admin_can_add_list_and_delete_a_device(client):
    token = login(client, "admin", ADMIN_PASSWORD)
    response = add_device(client, token)
    assert response.status_code == 201
    device = response.json()
    assert device["name"] == "Router" and device["status"] == "unknown"

    listed = client.get("/api/devices", headers=auth(token)).json()
    assert [d["id"] for d in listed] == [device["id"]]
    assert listed[0]["uptime_24h"] is None

    summary = client.get("/api/summary", headers=auth(token)).json()
    assert summary["unknown"] == 1 and summary["total"] == 1

    assert client.delete(f"/api/devices/{device['id']}", headers=auth(token)).status_code == 204
    assert client.delete(f"/api/devices/{device['id']}", headers=auth(token)).status_code == 404


def test_viewer_is_read_only(client):
    token = login(client, "viewer", VIEWER_PASSWORD)
    assert client.get("/api/devices", headers=auth(token)).status_code == 200
    assert add_device(client, token).status_code == 403
    assert client.put("/api/devices/1/thresholds", headers=auth(token),
                      json={"latency_warn_ms": 10}).status_code == 403
    assert client.delete("/api/devices/1", headers=auth(token)).status_code == 403


def test_device_input_is_validated(client):
    token = login(client, "admin", ADMIN_PASSWORD)
    assert add_device(client, token, host="-c 5").status_code == 422
    assert add_device(client, token, check_type="tcp").status_code == 422  # port missing
    assert add_device(client, token, check_type="tcp", port=70000).status_code == 422


def test_metrics_and_history(client):
    token = login(client, "admin", ADMIN_PASSWORD)
    device = add_device(client, token).json()
    url = f"/api/devices/{device['id']}"

    metrics = client.get(f"{url}/metrics?range=1h", headers=auth(token))
    assert metrics.status_code == 200
    body = metrics.json()
    assert body["range"] == "1h" and body["points"] == []
    assert body["latency_warn_ms"] == 100 and body["loss_warn_pct"] == 20

    assert client.get(f"{url}/metrics?range=2h", headers=auth(token)).status_code == 400
    assert client.get("/api/devices/999/metrics", headers=auth(token)).status_code == 404
    assert client.get(f"{url}/history", headers=auth(token)).json() == []
    assert client.get("/api/devices/999/history", headers=auth(token)).status_code == 404


def test_thresholds_can_be_set_and_cleared(client):
    token = login(client, "admin", ADMIN_PASSWORD)
    device = add_device(client, token).json()
    url = f"/api/devices/{device['id']}/thresholds"

    response = client.put(url, headers=auth(token),
                          json={"latency_warn_ms": 250, "loss_warn_pct": 0})
    assert response.status_code == 200
    assert response.json()["latency_warn_ms"] == 250
    assert response.json()["loss_warn_pct"] == 0

    cleared = client.put(url, headers=auth(token),
                         json={"latency_warn_ms": None, "loss_warn_pct": None})
    assert cleared.status_code == 200 and cleared.json()["latency_warn_ms"] is None
    assert client.put("/api/devices/999/thresholds", headers=auth(token),
                      json={"latency_warn_ms": 10}).status_code == 404


def test_login_is_locked_after_five_failures(client):
    for _ in range(5):
        response = client.post("/api/login",
                               json={"username": "admin", "password": "wrong password"})
        assert response.status_code == 401
    blocked = client.post("/api/login",
                          json={"username": "admin", "password": ADMIN_PASSWORD})
    assert blocked.status_code == 429


def test_incidents_are_empty_on_a_new_database(client):
    token = login(client, "viewer", VIEWER_PASSWORD)
    assert client.get("/api/incidents", headers=auth(token)).json() == []
