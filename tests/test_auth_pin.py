from fastapi.testclient import TestClient

import web_server
from core.storage import AssistantStorage


def test_register_once_and_pin_login_flow(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "auth.db"))
    monkeypatch.setattr(web_server.ORCH, "storage", storage)
    client = TestClient(web_server.app)

    st0 = client.get("/api/auth/status").json()
    assert st0["registered"] is False
    assert st0["authenticated"] is False

    # Register once with email + password + 4-digit PIN
    reg = client.post(
        "/api/auth/register",
        json={"email": "trader@example.com", "password": "secret123", "pin": "4829"},
    )
    assert reg.status_code == 200
    assert reg.json()["authenticated"] is True
    assert "dhanvix_session" in client.cookies

    # Second registration is blocked
    reg2 = client.post(
        "/api/auth/register",
        json={"email": "other@example.com", "password": "secret123", "pin": "1111"},
    )
    assert reg2.status_code == 409

    # Logout clears session
    out = client.post("/api/auth/logout")
    assert out.status_code == 200
    st1 = client.get("/api/auth/status").json()
    assert st1["registered"] is True
    assert st1["authenticated"] is False

    # Unauthenticated /api/state is blocked once registered
    assert client.get("/api/state").status_code == 401

    # Wrong PIN fails
    bad_pin = client.post("/api/auth/login-pin", json={"pin": "0000"})
    assert bad_pin.status_code == 401

    # Correct 4-digit PIN logs in
    ok_pin = client.post("/api/auth/login-pin", json={"pin": "4829"})
    assert ok_pin.status_code == 200
    assert ok_pin.json()["authenticated"] is True
    assert client.get("/api/state").status_code == 200
