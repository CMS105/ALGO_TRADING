from fastapi.testclient import TestClient

import web_server
from core.storage import AssistantStorage


def test_signup_signin_multi_account_and_pin_login_flow(tmp_path, monkeypatch):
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

    # A second, different account can sign up (multi-account)
    reg2 = client.post(
        "/api/auth/register",
        json={"email": "other@example.com", "password": "otherpass1", "pin": "1111"},
    )
    assert reg2.status_code == 200
    assert reg2.json()["email"] == "other@example.com"

    # Same email again is a conflict with a clear sign-in message
    dup = client.post(
        "/api/auth/register",
        json={"email": "other@example.com", "password": "whatever1", "pin": "2222"},
    )
    assert dup.status_code == 409
    assert "already exists" in dup.json()["detail"].lower()

    # Second user can sign in with email + password; wrong password fails
    second = TestClient(web_server.app)
    assert second.post(
        "/api/auth/login-password",
        json={"email": "other@example.com", "password": "wrong-password"},
    ).status_code == 401
    ok_second = second.post(
        "/api/auth/login-password",
        json={"email": "other@example.com", "password": "otherpass1"},
    )
    assert ok_second.status_code == 200
    assert ok_second.json()["email"] == "other@example.com"
    # Trusted device now belongs to the second account: its PIN unlocks it
    second.post("/api/auth/logout")
    assert second.post("/api/auth/login-pin", json={"pin": "1111"}).status_code == 200
    # First account still signs in independently (account switching)
    first_again = TestClient(web_server.app)
    assert first_again.post(
        "/api/auth/login-password",
        json={"email": "trader@example.com", "password": "secret123"},
    ).status_code == 200

    # Logout clears session while retaining trusted-device cookie for PIN unlock
    out = client.post("/api/auth/logout")
    assert out.status_code == 200
    st1 = client.get("/api/auth/status").json()
    assert st1["registered"] is True
    assert st1["authenticated"] is False
    assert st1["device_trusted"] is True
    # Raw email must NOT be exposed when locked (masked hint only)
    assert st1["email"] != "trader@example.com"
    # Trusted device belongs to the most recent sign-up on this browser
    assert st1["email"] == "ot***@example.com"

    # Unauthenticated /api/state is blocked once registered
    assert client.get("/api/state").status_code == 401

    # Wrong PIN fails on trusted device
    bad_pin = client.post("/api/auth/login-pin", json={"pin": "0000"})
    assert bad_pin.status_code == 401

    # Correct PIN for the trusted account (second sign-up) logs in
    ok_pin = client.post("/api/auth/login-pin", json={"pin": "1111"})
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


def test_auth_gate_always_offers_signin_and_signup_tabs():
    # The opening gate must show both tabs regardless of registered state,
    # and the AI Model nav item must be labelled in navigation.
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    app_js = (root / "web" / "app.js").read_text(encoding="utf-8")
    assert 'data-auth-tab="signin"' in app_js
    assert 'data-auth-tab="signup"' in app_js
    assert ">Sign In</button>" in app_js
    assert ">Sign Up</button>" in app_js
    assert '"ai-model"' in app_js  # desktop rail pinned routes
    router_js = (root / "web" / "js" / "router.js").read_text(encoding="utf-8")
    assert 'label: "AI Model (Shadow)"' in router_js
    index_html = (root / "web" / "index.html").read_text(encoding="utf-8")
    assert "DHANVIX by CMS" not in index_html
