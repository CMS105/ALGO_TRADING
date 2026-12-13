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

    # Register once with email + password + 4-digit PIN (marks this browser/device trusted)
    reg = client.post(
        "/api/auth/register",
        json={"email": "trader@example.com", "password": "secret123", "pin": "4829"},
    )
    assert reg.status_code == 200
    assert reg.json()["authenticated"] is True
    assert reg.json()["device_trusted"] is True
    assert "dhanvix_session" in client.cookies
    assert "dhanvix_device" in client.cookies

    # Second registration is blocked
    reg2 = client.post(
        "/api/auth/register",
        json={"email": "other@example.com", "password": "secret123", "pin": "1111"},
    )
    assert reg2.status_code == 409

    # Logout clears session while retaining trusted-device cookie for PIN unlock
    out = client.post("/api/auth/logout")
    assert out.status_code == 200
    st1 = client.get("/api/auth/status").json()
    assert st1["registered"] is True
    assert st1["authenticated"] is False
    assert st1["device_trusted"] is True
    # Raw email must NOT be exposed when locked (masked hint only)
    assert st1["email"] != "trader@example.com"
    assert st1["email"] == "tr***@example.com"

    # Unauthenticated /api/state is blocked once registered
    assert client.get("/api/state").status_code == 401

    # Wrong PIN fails on trusted device
    bad_pin = client.post("/api/auth/login-pin", json={"pin": "0000"})
    assert bad_pin.status_code == 401

    # Correct 4-digit PIN logs in on trusted device
    ok_pin = client.post("/api/auth/login-pin", json={"pin": "4829"})
    assert ok_pin.status_code == 200
    assert ok_pin.json()["authenticated"] is True
    assert client.get("/api/state").status_code == 200

    # Brand new device (no cookies) must NOT see registered email and CANNOT use PIN before Email+Password
    new_device = TestClient(web_server.app)
    nd_status = new_device.get("/api/auth/status").json()
    assert nd_status["registered"] is True
    assert nd_status["authenticated"] is False
    assert nd_status["device_trusted"] is False
    assert nd_status["email"] is None

    # Direct PIN login on new untrusted device is rejected
    nd_pin = new_device.post("/api/auth/login-pin", json={"pin": "4829"})
    assert nd_pin.status_code == 401

    # New device logs in with Email + Password -> receives session AND trusted-device cookie
    nd_pw = new_device.post(
        "/api/auth/login-password",
        json={"email": "trader@example.com", "password": "secret123"},
    )
    assert nd_pw.status_code == 200
    assert nd_pw.json()["authenticated"] is True
    assert nd_pw.json()["device_trusted"] is True
    assert "dhanvix_device" in new_device.cookies

    # After logging out on that verified new device, next unlock can use 4-digit PIN
    new_device.post("/api/auth/logout")
    assert new_device.get("/api/auth/status").json()["device_trusted"] is True
    assert new_device.post("/api/auth/login-pin", json={"pin": "4829"}).status_code == 200

    # Groww Broker Integration tab always requires 4-digit PIN verification even when session is logged in
    assert new_device.get("/api/broker/groww/status").status_code == 403
    assert new_device.post("/api/broker/groww/connect", json={"api_key": "k_1234", "api_secret": "s_1234"}).status_code == 403
    assert new_device.post("/api/broker/groww/unlock-pin", json={"pin": "0000"}).status_code == 403
    unlock = new_device.post("/api/broker/groww/unlock-pin", json={"pin": "4829"})
    assert unlock.status_code == 200
    brk_tok = unlock.json()["broker_pin_token"]
    assert brk_tok
    assert new_device.get("/api/broker/groww/status", headers={"X-Broker-Pin-Token": brk_tok}).status_code == 200
