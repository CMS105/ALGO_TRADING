"""Comprehensive 16-test suite for DHANVIX WORK 05: Cloud Architecture, Workers, Scheduler & Multi-Channel Alerts."""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import hmac
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
import requests
from fastapi.testclient import TestClient

from adapters.alert_adapter import (
    AlertDispatcher,
    NtfyPushAdapter,
    TelegramAlertAdapter,
    WhatsAppAlertAdapter,
)
from config import AlertConfig, settings
from core.db_compat import _translate_sql_to_postgres, is_postgres_url
from core.jobs import JobQueueService, JobType, MarketSchedulePlanner, build_system_health
from core.storage import AssistantStorage
from scheduler import CloudSchedulerRunner
from worker import CloudWorkerRunner

IST = ZoneInfo("Asia/Kolkata")


def _sign_meta_payload(raw_bytes: bytes, app_secret: str) -> str:
    mac = hmac.new(app_secret.encode("utf-8"), raw_bytes, hashlib.sha256).hexdigest()
    return f"sha256={mac}"


def test_01_api_starts_without_duplicate_workers(tmp_path, monkeypatch):
    import web_server

    db_file = str(tmp_path / "api_only.db")
    temp_storage = AssistantStorage(db_file)
    monkeypatch.setattr(web_server.ORCH, "storage", temp_storage)
    monkeypatch.setattr(settings.worker, "ENABLE_EMBEDDED_WORKERS", False)
    web_server.ORCH.running = False
    market_warmups = []
    monkeypatch.setattr(
        web_server.ORCH,
        "start_market_data_refresh_loop",
        lambda: market_warmups.append("started"),
    )

    before_threads = {t.name for t in threading.enumerate()}
    with TestClient(web_server.app) as client:
        after_threads = {t.name for t in threading.enumerate()}
        assert web_server.ORCH.running is False
        assert market_warmups == ["started"]
        assert "warmup-thread" not in (after_threads - before_threads)
        assert "planner-loop" not in (after_threads - before_threads)

        # Without worker/scheduler heartbeats, health MUST honestly report DEGRADED / NOT_STARTED
        r_hz = client.get("/healthz")
        assert r_hz.status_code == 200
        body = r_hz.json()
        assert body["segment"] == "NSE_CASH_EQ"
        assert body["api"]["status"] == "OPERATIONAL"
        assert body["worker"]["status"] == "NOT_STARTED"
        assert body["scheduler"]["status"] == "NOT_STARTED"
        assert body["overall_status"] == "DEGRADED"

        r_sh = client.get("/api/system-health")
        assert r_sh.status_code == 200
        assert r_sh.json()["database"]["ok"] is True
    temp_storage.conn.close()


def test_02_worker_runs_independently(tmp_path):
    st = AssistantStorage(str(tmp_path / "worker_indep.db"))
    q = JobQueueService(st)
    enq = q.enqueue_job(JobType.NEWS_REFRESH, payload={"phase": "OVERNIGHT"}, idempotency_key="w_news_1")
    assert enq["enqueued"] is True

    calls = []
    mock_orch = SimpleNamespace(
        storage=st,
        active_symbol="RELIANCE",
        active_timeframe="5m",
        alerts=AlertDispatcher(AlertConfig(), st),
        refresh_news_tracked=lambda: (calls.append("news") or {"ok": True, "summary": "Pulled 5 items"}),
    )
    worker = CloudWorkerRunner(mock_orch, worker_id="test-cloud-w1")
    processed = worker.run_once()
    assert processed == 1
    assert calls == ["news"]

    stats = q.get_job_stats()
    assert stats["counts"]["COMPLETED"] == 1
    assert stats["last_completed"][JobType.NEWS_REFRESH] is not None
    hbs = st.get_heartbeats()
    assert hbs["worker"]["status"] == "OPERATIONAL"
    assert hbs["worker"]["instance_id"] == "test-cloud-w1"
    st.conn.close()


def test_03_scheduler_triggers_appropriate_jobs(tmp_path):
    st = AssistantStorage(str(tmp_path / "sched_windows.db"))
    planner = MarketSchedulePlanner(st)

    # Weekday trading day: Monday Dec 7, 2026
    pre_jobs = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 12, 7, 8, 30, tzinfo=IST))]
    assert JobType.PRE_MARKET_PLAN in pre_jobs and JobType.MARKET_SCAN not in pre_jobs

    top_jobs = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 12, 7, 9, 10, tzinfo=IST))]
    assert JobType.DAILY_TOP_PICKS in top_jobs

    live_jobs = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 12, 7, 11, 0, tzinfo=IST))]
    assert JobType.MARKET_SCAN in live_jobs
    assert JobType.POSITION_MONITOR in live_jobs
    assert JobType.SYMBOL_ANALYSIS in live_jobs

    post_jobs = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 12, 7, 15, 36, tzinfo=IST))]
    assert JobType.POST_MARKET_EVAL in post_jobs
    assert JobType.MARKET_SCAN not in post_jobs

    night_jobs = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 12, 7, 2, 15, tzinfo=IST))]
    assert night_jobs == [JobType.NEWS_REFRESH, JobType.RL_RESEARCH_MAINTENANCE]
    st.conn.close()


def test_04_market_calendar_aware_scheduling(tmp_path):
    st = AssistantStorage(str(tmp_path / "sched_holiday.db"))
    planner = MarketSchedulePlanner(st)

    # Sunday Dec 6, 2026 11:00 IST -> NO market scan or position monitor!
    sun_jobs = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 12, 6, 11, 0, tzinfo=IST))]
    assert JobType.MARKET_SCAN not in sun_jobs
    assert JobType.POSITION_MONITOR not in sun_jobs
    assert JobType.NEWS_REFRESH in sun_jobs
    assert JobType.RL_RESEARCH_MAINTENANCE in sun_jobs

    # Republic Day holiday Jan 26, 2026 11:00 IST -> closed
    hol_jobs = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 1, 26, 11, 0, tzinfo=IST))]
    assert JobType.MARKET_SCAN not in hol_jobs
    st.conn.close()


def test_05_duplicate_job_prevention(tmp_path):
    st = AssistantStorage(str(tmp_path / "dup_jobs.db"))
    q = JobQueueService(st)
    r1 = q.enqueue_job(JobType.PRE_MARKET_PLAN, idempotency_key="pre_2026_12_07")
    r2 = q.enqueue_job(JobType.PRE_MARKET_PLAN, idempotency_key="pre_2026_12_07")
    assert r1["enqueued"] is True and r1["duplicate"] is False
    assert r2["enqueued"] is False and r2["duplicate"] is True and r2["job_id"] == r1["job_id"]

    c1 = q.claim_next_job("worker-A")
    c2 = q.claim_next_job("worker-B")
    assert c1 is not None and c2 is None
    st.conn.close()


def test_06_job_retries_and_stuck_recovery(tmp_path):
    st = AssistantStorage(str(tmp_path / "retry_jobs.db"))
    q = JobQueueService(st)
    job_info = q.enqueue_job(JobType.MARKET_SCAN, max_retries=3, timeout_seconds=10)
    jid = job_info["job_id"]

    t0 = time.time()
    claimed1 = q.claim_next_job("w1", now_epoch=t0 + 5)
    assert claimed1 is not None and claimed1["attempts"] == 1

    # Simulate crashed worker hanging > timeout_seconds (10s)
    rec = q.recover_stuck_jobs(now_epoch=t0 + 25, backoff_base_sec=5.0)
    assert len(rec) == 1 and rec[0]["status"] == "PENDING" and rec[0]["backoff_sec"] == 5.0

    # Claim retry 2 after backoff and fail twice more -> hits DEAD_LETTER at attempts=3
    assert q.claim_next_job("w2", now_epoch=t0 + 28) is None  # Backoff still active
    c2 = q.claim_next_job("w2", now_epoch=t0 + 35)
    assert c2 is not None and c2["attempts"] == 2
    f2 = q.fail_job(jid, "timeout again", backoff_base_sec=5.0, now_epoch=t0 + 36)
    assert f2["status"] == "PENDING" and f2["backoff_sec"] == 10.0

    c3 = q.claim_next_job("w2", now_epoch=t0 + 50)
    assert c3 is not None and c3["attempts"] == 3
    f3 = q.fail_job(jid, "permanent fail", backoff_base_sec=5.0, now_epoch=t0 + 51)
    assert f3["status"] == "DEAD_LETTER"
    assert q.get_job_stats()["counts"]["DEAD_LETTER"] == 1
    st.conn.close()


def test_07_worker_heartbeat_and_stale_detection(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "hb_stale.db"))
    # Seed stale worker heartbeat (> STALE_HEARTBEAT_SECONDS old)
    with st.lock:
        st.conn.execute(
            """
            INSERT INTO service_heartbeats (service_name, instance_id, status, pid, last_heartbeat_epoch, last_heartbeat_ist, meta_json, last_error)
            VALUES ('worker', 'w-old', 'OPERATIONAL', 100, ?, '2026-12-06 10:00:00 IST', '{}', '')
            """,
            (time.time() - 500.0,),
        )
        st.conn.commit()

    h_stale = build_system_health(st, stale_heartbeat_seconds=60)
    assert h_stale["worker"]["status"] == "STALE"
    assert h_stale["overall_status"] == "DEGRADED"

    # CloudSchedulerRunner alerts once on stale worker transition, then sends recovery once worker heartbeats!
    sent_msgs = []
    alerts = AlertDispatcher(AlertConfig(), st)
    monkeypatch.setattr(
        alerts,
        "broadcast",
        lambda txt, symbol="", title="", priority="default", category="", dedup_key="": (sent_msgs.append((category, txt)) or []),
    )
    sched_orch = SimpleNamespace(storage=st, market_calendar=MarketSchedulePlanner(st).calendar, alerts=alerts)
    sched = CloudSchedulerRunner(sched_orch, scheduler_id="sched-test")
    sched.tick_once()
    assert len(sent_msgs) == 1 and sent_msgs[0][0] == "WORKER_FAILURE"

    st.upsert_heartbeat("worker", "w-new", status="OPERATIONAL")
    sched.tick_once()
    assert len(sent_msgs) == 2 and sent_msgs[1][0] == "RECOVERY"
    h_ok = build_system_health(st, alerts=alerts, stale_heartbeat_seconds=60)
    assert h_ok["worker"]["status"] == "OPERATIONAL"
    assert h_ok["scheduler"]["status"] == "OPERATIONAL"
    assert h_ok["overall_status"] == "OPERATIONAL"
    st.conn.close()


def test_08_database_persistence_and_postgres_sql_compat(tmp_path):
    db_file = str(tmp_path / "persist.db")
    st1 = AssistantStorage(db_file)
    st1.upsert_user_position("TCS", "BUY", 5, 3900.0, 3850.0, 4000.0, 4050.0)
    st1.upsert_heartbeat("worker", "w-persist", status="OPERATIONAL")
    st1.log_alert("NTFY", "TCS", "Persisted alert", True, "ok", delivery_status="DELIVERED")
    st1.conn.close()

    st2 = AssistantStorage(db_file)
    assert len(st2.get_active_user_positions()) == 1
    assert st2.get_heartbeats()["worker"]["instance_id"] == "w-persist"
    assert st2.get_alerts(limit=5)[0]["delivery_status"] == "DELIVERED"
    assert st2.ping_db()["ok"] is True
    st2.conn.close()

    # Verify Postgres DSN detection & SQL dialect translation cleanly
    assert is_postgres_url("postgresql://user:pass@ep-cool.neon.tech/neondb?sslmode=require") is True
    pg_sql = _translate_sql_to_postgres("INSERT OR IGNORE INTO news_items (uid, title) VALUES (?, '?')")
    assert "ON CONFLICT DO NOTHING" in pg_sql
    assert pg_sql.endswith("(%s, '?') ON CONFLICT DO NOTHING")


def test_09_notification_deduplication_and_priority(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "dedup_notif.db"))
    post_count = 0

    def fake_ok(url, json=None, data=None, headers=None, timeout=None):
        nonlocal post_count
        post_count += 1
        return MagicMock(status_code=200, json=lambda: {"ok": True, "result": {"message_id": post_count}}, text="{}")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_ok)
    cfg = AlertConfig(
        NTFY_TOPIC="dhanvix-test",
        TELEGRAM_BOT_TOKEN="tok-secret",
        TELEGRAM_CHAT_ID="1001",
        WHATSAPP_ENABLED=False,
        ALERT_DEDUP_TTL_SECONDS=900,
    )
    disp = AlertDispatcher(cfg, st)
    assert disp.channel_status()["ntfy_status"] == "CONFIGURED"  # Configured != Operational before proof!

    o1 = disp.broadcast("RELIANCE LONG", symbol="RELIANCE", category="TRADE_SETUP", dedup_key="rel_long_1")
    o2 = disp.broadcast("RELIANCE LONG", symbol="RELIANCE", category="TRADE_SETUP", dedup_key="rel_long_1")
    assert post_count == 2  # 1 ntfy + 1 telegram
    assert all(x.get("deduplicated") is True and x.get("delivered") is False for x in o2)

    ch = disp.channel_status()
    assert ch["ntfy_status"] == "OPERATIONAL"
    assert ch["telegram_status"] == "OPERATIONAL"
    assert ch["whatsapp_status"] == "DISABLED"
    st.conn.close()


def test_10_telegram_failure_handling_and_retry(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "tg_retry.db"))
    attempts = 0

    def fake_502_then_ok(url, json=None, timeout=None):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return MagicMock(status_code=502, json=lambda: {}, text="Bad Gateway")
        return MagicMock(status_code=200, json=lambda: {"ok": True, "result": {"message_id": 77}}, text="{}")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_502_then_ok)
    tg = TelegramAlertAdapter(AlertConfig(TELEGRAM_BOT_TOKEN="super_secret_token", TELEGRAM_CHAT_ID="123"), st)
    res = tg.send_message("Recovery alert", symbol="SYSTEM")
    assert attempts == 2 and res["delivered"] is True and res["message_id"] == "77"

    # Never retry 400 / leak token in stored failure note
    def fake_timeout(url, json=None, timeout=None):
        raise requests.Timeout("connect timed out")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_timeout)
    res_fail = tg.send_message("Timeout test", symbol="SYSTEM", allow_duplicate=True)
    assert res_fail["ok"] is False and res_fail["delivery_status"] == "FAILED"
    assert "super_secret_token" not in res_fail["note"]
    assert st.get_alerts(limit=5)[0]["delivery_status"] == "FAILED"
    st.conn.close()


def test_11_ntfy_failure_handling_and_rate_limit(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "ntfy_fail.db"))
    disabled = NtfyPushAdapter(AlertConfig(NTFY_ENABLED=False, NTFY_TOPIC="abc"), st)
    r_dis = disabled.send_message("hi")
    assert r_dis["delivery_status"] == "DISABLED" and r_dis["delivered"] is False

    def fake_429(url, data=None, headers=None, timeout=None):
        return MagicMock(status_code=429, headers={"Retry-After": "30"}, text="slow down")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_429)
    ntfy = NtfyPushAdapter(AlertConfig(NTFY_TOPIC="test-topic"), st)
    r1 = ntfy.send_message("First alert")
    r2 = ntfy.send_message("Second alert")
    assert r1["delivery_status"] == "RATE_LIMITED" and r2["delivery_status"] == "COOLDOWN"
    st.conn.close()


def test_12_whatsapp_disabled_missing_creds_and_invalid_recipient(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "wa_guards.db"))
    called = []
    monkeypatch.setattr("adapters.alert_adapter.requests.post", lambda *a, **k: called.append(a))

    # 1. Disabled by default
    wa_off = WhatsAppAlertAdapter(AlertConfig(), st)
    r1 = wa_off.send_message("Test", symbol="RELIANCE")
    assert r1["blocked"] is True and r1["block_reason"] == "WHATSAPP_DISABLED"

    # 2. Enabled but missing credentials
    wa_nocred = WhatsAppAlertAdapter(AlertConfig(WHATSAPP_ENABLED=True, WHATSAPP_RECIPIENTS="919876543210"), st)
    r2 = wa_nocred.send_message("Test", symbol="RELIANCE")
    assert r2["blocked"] is True and r2["block_reason"] == "MISSING_CREDENTIALS"

    # 3. Unallowlisted or invalid recipient
    cfg_valid = AlertConfig(
        WHATSAPP_ENABLED=True,
        WHATSAPP_ACCESS_TOKEN="wa_tok",
        WHATSAPP_PHONE_NUMBER_ID="123456",
        WHATSAPP_RECIPIENTS="919876543210",
    )
    wa_bad_rcp = WhatsAppAlertAdapter(cfg_valid, st)
    r3 = wa_bad_rcp.send_message("Test", recipient="910000000000")
    r4 = wa_bad_rcp.send_message("Test", recipient="abc")
    assert r3["block_reason"] == "RECIPIENT_NOT_ALLOWLISTED"
    assert r4["block_reason"] == "RECIPIENT_NOT_ALLOWLISTED"
    assert len(called) == 0
    st.conn.close()


def test_13_whatsapp_cost_protection_and_budget_limits(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "wa_cost.db"))
    sent_payloads = []
    monkeypatch.setattr(
        "adapters.alert_adapter.requests.post",
        lambda url, json=None, headers=None, timeout=None: (
            sent_payloads.append(json) or MagicMock(status_code=200, json=lambda: {"messages": [{"id": f"wamid.{len(sent_payloads)}"}]})
        ),
    )

    # Proactive template MUST be blocked while WHATSAPP_PAID_MESSAGES_ALLOWED=false
    cfg_free_only = AlertConfig(
        WHATSAPP_ENABLED=True,
        WHATSAPP_ACCESS_TOKEN="tok",
        WHATSAPP_PHONE_NUMBER_ID="pnid",
        WHATSAPP_RECIPIENTS="919876543210",
        WHATSAPP_PAID_MESSAGES_ALLOWED=False,
        WHATSAPP_MONTHLY_BUDGET_INR=0.0,
    )
    wa = WhatsAppAlertAdapter(cfg_free_only, st)
    r_tpl = wa.send_message("Trade Setup", template_name="dhanvix_trade_alert")
    assert r_tpl["blocked"] is True and r_tpl["block_reason"] == "PAID_MESSAGING_DISABLED"

    # Free-form service message MUST be blocked without active 24h inbound window
    r_no_win = wa.send_message("Trade Setup")
    assert r_no_win["blocked"] is True and r_no_win["block_reason"] == "NO_ACTIVE_24H_WINDOW"
    assert len(sent_payloads) == 0

    # Open 24h inbound customer-service window -> free service send SUCCEEDS under 1000 free quota
    st.upsert_whatsapp_contact("919876543210", opted_in=True, opted_out=False, last_inbound_epoch=time.time())
    r_free = wa.send_message("Active session alert", symbol="RELIANCE", allow_duplicate=True)
    assert r_free["delivered"] is True and r_free["billable"] is False and r_free["estimated_cost_inr"] == 0.0

    # Paid template authorized with strict ₹1.50 monthly budget (@ ₹0.80/msg -> 1 fits, 2nd exceeds budget!)
    cfg_budget = AlertConfig(
        WHATSAPP_ENABLED=True,
        WHATSAPP_ACCESS_TOKEN="tok",
        WHATSAPP_PHONE_NUMBER_ID="pnid",
        WHATSAPP_RECIPIENTS="919876543210",
        WHATSAPP_PAID_MESSAGES_ALLOWED=True,
        WHATSAPP_MONTHLY_BUDGET_INR=1.50,
        WHATSAPP_ESTIMATED_MSG_COST_INR=0.80,
    )
    wa_paid = WhatsAppAlertAdapter(cfg_budget, st)
    p1 = wa_paid.send_message("Alert 1", template_name="dhanvix_alert", allow_duplicate=True)
    p2 = wa_paid.send_message("Alert 2", template_name="dhanvix_alert", allow_duplicate=True)
    assert p1["delivered"] is True and p1["billable"] is True and p1["estimated_cost_inr"] == 0.80
    assert p2["blocked"] is True and p2["block_reason"] == "MONTHLY_BUDGET_EXCEEDED"
    st.conn.close()


def test_14_whatsapp_api_send_timeout_rejection_and_rate_limit(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "wa_api_cases.db"))
    st.upsert_whatsapp_contact("919876543210", opted_in=True, opted_out=False, last_inbound_epoch=time.time())
    cfg = AlertConfig(
        WHATSAPP_ENABLED=True,
        WHATSAPP_ACCESS_TOKEN="tok",
        WHATSAPP_PHONE_NUMBER_ID="pnid",
        WHATSAPP_RECIPIENTS="919876543210",
        WHATSAPP_RATE_LIMIT_PER_MINUTE=2,
        ALERT_MAX_RETRIES=1,
    )
    wa = WhatsAppAlertAdapter(cfg, st)

    # Mock API rejection (HTTP 400)
    monkeypatch.setattr(
        "adapters.alert_adapter.requests.post",
        lambda *a, **k: MagicMock(status_code=400, json=lambda: {"error": {"message": "Template not approved"}}, text=""),
    )
    rej = wa.send_message("Rej msg", allow_duplicate=True)
    assert rej["ok"] is False and rej["delivery_status"] == "FAILED" and "Template not approved" in rej["note"]

    # Mock timeout exception
    monkeypatch.setattr("adapters.alert_adapter.requests.post", lambda *a, **k: (_ for _ in ()).throw(requests.Timeout("timeout")))
    tmo = wa.send_message("Timeout msg", allow_duplicate=True)
    assert tmo["ok"] is False and tmo["delivery_status"] == "FAILED"

    # Rate limit after 2 successful sends in 1 minute
    monkeypatch.setattr(
        "adapters.alert_adapter.requests.post",
        lambda *a, **k: MagicMock(status_code=200, json=lambda: {"messages": [{"id": "wamid.ok"}]}),
    )
    assert wa.send_message("Ok 1", symbol="TCS", dedup_key="k1")["delivered"] is True
    # Identical dedup key suppressed
    assert wa.send_message("Ok 1", symbol="TCS", dedup_key="k1")["block_reason"] == "DUPLICATE_ALERT"
    assert wa.send_message("Ok 2", symbol="INFY", dedup_key="k2")["delivered"] is True
    assert wa.send_message("Ok 3", symbol="SBIN", dedup_key="k3")["block_reason"] == "RATE_LIMITED"
    st.conn.close()


def test_15_whatsapp_webhook_validation_delivery_and_opt_out(tmp_path, monkeypatch):
    import web_server

    st = AssistantStorage(str(tmp_path / "wa_webhook.db"))
    monkeypatch.setattr(web_server.ORCH, "storage", st)
    monkeypatch.setattr(settings.alerts, "WHATSAPP_ENABLED", True)
    monkeypatch.setattr(settings.alerts, "WHATSAPP_ACCESS_TOKEN", "tok")
    monkeypatch.setattr(settings.alerts, "WHATSAPP_PHONE_NUMBER_ID", "pnid")
    monkeypatch.setattr(settings.alerts, "WHATSAPP_RECIPIENTS", "919876543210")
    monkeypatch.setattr(settings.alerts, "WHATSAPP_WEBHOOK_VERIFY_TOKEN", "verify_tok_123")
    monkeypatch.setattr(settings.alerts, "WHATSAPP_APP_SECRET", "app_secret_xyz")

    st.log_alert("WHATSAPP", "RELIANCE", "Hello", True, "Sent", provider_msg_id="wamid.track99", delivery_status="SENT")
    client = TestClient(web_server.app)

    # 1. Webhook GET challenge
    r_bad_ver = client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=12345")
    assert r_bad_ver.status_code == 403
    r_ok_ver = client.get("/webhooks/whatsapp?hub.mode=subscribe&hub.verify_token=verify_tok_123&hub.challenge=12345")
    assert r_ok_ver.status_code == 200 and r_ok_ver.text == "12345"

    # 2. Webhook POST signature verification + delivery status + STOP opt-out
    wh_payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "statuses": [{"id": "wamid.track99", "status": "delivered", "pricing": {"billable": False}}],
                    "messages": [{"from": "919876543210", "timestamp": str(int(time.time())), "text": {"body": "STOP"}}],
                }
            }]
        }]
    }
    raw = json.dumps(wh_payload).encode("utf-8")
    r_bad_sig = client.post("/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": "sha256=deadbeef"})
    assert r_bad_sig.status_code == 403

    r_good = client.post("/webhooks/whatsapp", content=raw, headers={"X-Hub-Signature-256": _sign_meta_payload(raw, "app_secret_xyz")})
    assert r_good.status_code == 200
    assert r_good.json()["statuses_updated"] == 1
    assert r_good.json()["opt_outs"] == 1
    assert r_good.json()["trades_executed"] == 0

    assert st.get_alerts(limit=5)[0]["delivery_status"] == "DELIVERED"
    wa = WhatsAppAlertAdapter(settings.alerts, st)
    blocked_optout = wa.send_message("Post stop test", allow_duplicate=True)
    assert blocked_optout["blocked"] is True and blocked_optout["block_reason"] == "RECIPIENT_OPTED_OUT"
    st.conn.close()


def test_16_stale_data_and_no_automatic_broker_execution(tmp_path):
    st = AssistantStorage(str(tmp_path / "safety.db"))
    assert settings.trading.ALLOW_LIVE_ORDERS is False
    assert settings.trading.AUTO_EXECUTE is False

    # Stale scanner / missing data surfaced cleanly in system health
    stale_orch = SimpleNamespace(
        scanner_updated_ist="2020-01-01 09:15:00 IST",
        latest_analysis={"data_quality": {"freshness": "STALE"}},
        market_calendar=MarketSchedulePlanner(st).calendar,
        alerts=AlertDispatcher(AlertConfig(), st),
    )
    sh = build_system_health(st, orchestrator=stale_orch)
    assert sh["market_data"]["freshness"] in ("STALE", "DELAYED")

    # Unknown job type fails cleanly instead of touching any external order API
    q = JobQueueService(st)
    j = q.enqueue_job("PLACE_BROKER_ORDER", idempotency_key="bad_order_1")
    claimed = q.claim_next_job("w-safe")
    worker = CloudWorkerRunner(SimpleNamespace(storage=st, alerts=AlertDispatcher(AlertConfig(), st)), worker_id="w-safe")
    # Run failure path via direct execution guard
    with pytest.raises(ValueError, match="Unsupported background job_type"):
        from core.jobs import execute_queued_job
        execute_queued_job(claimed, stale_orch)
    st.conn.close()


def test_postgres_real_epoch_translation_and_worker_heartbeat_keeper(tmp_path, monkeypatch):
    # 1. PostgreSQL DDL must use float8 DOUBLE PRECISION instead of float4 REAL (which rounds epochs to 128s)
    pg_ddl = _translate_sql_to_postgres(
        "CREATE TABLE IF NOT EXISTS t (last_heartbeat_epoch REAL NOT NULL, tag TEXT DEFAULT 'REAL')"
    )
    assert "last_heartbeat_epoch DOUBLE PRECISION NOT NULL" in pg_ddl
    assert "DEFAULT 'REAL'" in pg_ddl

    # 2. Scheduler tick deduplicates excess periodic PENDING backlog without dropping single active job
    db_file = str(tmp_path / "hb_dedup.db")
    st = AssistantStorage(db_file)
    q = JobQueueService(st)
    for i in range(4):
        q.enqueue_job(JobType.POSITION_MONITOR, idempotency_key=f"pos_old_{i}")
    planner = MarketSchedulePlanner(st)
    t_live = datetime.datetime(2026, 12, 14, 10, 15, tzinfo=IST)
    planner.tick(now_dt=t_live, scheduler_id="sched-dedup")
    with st.lock:
        pend_pos = st.conn.execute(
            "SELECT COUNT(*) AS c FROM background_jobs WHERE status = 'PENDING' AND job_type = ?",
            (JobType.POSITION_MONITOR,),
        ).fetchone()["c"]
    assert pend_pos == 1

    # 3. Daemon heartbeat keeper updates heartbeat on healthy work and pauses past timeout_seconds
    import threading
    from core.jobs import start_heartbeat_keeper

    stop_evt = threading.Event()
    state = {"status": "OPERATIONAL", "active_started_ep": time.time(), "active_timeout_sec": 30, "active_job_type": "LIVE_VALIDATION"}
    th = start_heartbeat_keeper(db_file, "worker", "w-hb-test", lambda: state, stop_evt, interval_sec=2)
    assert th is not None
    time.sleep(2.4)
    hbs = st.get_heartbeats()
    assert "worker" in hbs and hbs["worker"]["instance_id"] == "w-hb-test"
    prev_ist = hbs["worker"]["last_heartbeat_ist"]

    # Exceed active timeout -> keeper must not mask genuine hang
    state["active_started_ep"] = time.time() - 60.0
    time.sleep(2.3)
    hbs2 = st.get_heartbeats()
    assert hbs2["worker"]["last_heartbeat_ist"] == prev_ist

    stop_evt.set()
    th.join(timeout=3.0)
    st.conn.close()


def test_whatsapp_top3_stocks_only_routing_and_api(tmp_path, monkeypatch):
    import web_server
    from engine.orchestrator import MultiAgentOrchestrator

    st = AssistantStorage(str(tmp_path / "wa_top3.db"))
    st.upsert_whatsapp_contact("919876543210", opted_in=True, opted_out=False, last_inbound_epoch=time.time())
    sent_texts = []

    def fake_post(url, json=None, data=None, headers=None, timeout=None):
        if "graph.facebook.com" in url:
            body_txt = (json or {}).get("text", {}).get("body", "")
            sent_texts.append(body_txt)
            return MagicMock(status_code=200, json=lambda: {"messages": [{"id": f"wamid.top3.{len(sent_texts)}"}]}, text="{}")
        return MagicMock(status_code=200, json=lambda: {"ok": True, "result": {"message_id": 1}}, text="{}")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_post)
    monkeypatch.setattr(settings.alerts, "WHATSAPP_ENABLED", True)
    monkeypatch.setattr(settings.alerts, "WHATSAPP_TOP3_ONLY", True)
    monkeypatch.setattr(settings.alerts, "WHATSAPP_TOP3_COOLDOWN_SECONDS", 1800)
    monkeypatch.setattr(settings.alerts, "WHATSAPP_ACCESS_TOKEN", "wa_tok_test")
    monkeypatch.setattr(settings.alerts, "WHATSAPP_PHONE_NUMBER_ID", "123456789")
    monkeypatch.setattr(settings.alerts, "WHATSAPP_RECIPIENTS", "919876543210")

    cfg = AlertConfig(
        NTFY_TOPIC="dhanvix-test",
        TELEGRAM_BOT_TOKEN="tg_tok",
        TELEGRAM_CHAT_ID="1001",
        WHATSAPP_ENABLED=True,
        WHATSAPP_TOP3_ONLY=True,
        WHATSAPP_ACCESS_TOKEN="wa_tok_test",
        WHATSAPP_PHONE_NUMBER_ID="123456789",
        WHATSAPP_RECIPIENTS="919876543210",
    )
    disp = AlertDispatcher(cfg, st)
    assert disp.channel_status()["whatsapp_top3_only"] is True

    # 1. Non-Top-3 categories MUST NOT route to WhatsApp even with ALL or explicit WHATSAPP
    for cat in ("GENERAL", "5M_AI_PULSE", "EMA_CROSSOVER", "PAPER_EVENT", "POSITION_MONITOR"):
        out_all = disp.broadcast(f"Noisy {cat}", symbol="RELIANCE", category=cat, allow_duplicate=True)
        assert all(x.get("channel") != "WHATSAPP" for x in out_all)
        out_exp = disp.broadcast(f"Direct {cat}", symbol="RELIANCE", channels=["WHATSAPP"], category=cat, allow_duplicate=True)
        assert len(out_exp) == 1 and out_exp[0]["blocked"] is True and out_exp[0]["block_reason"] == "WHATSAPP_TOP3_ONLY"
    assert len(sent_texts) == 0

    # 2. Orchestrator Top 3 WhatsApp dispatcher sends ONLY Top 3 non-penny stocks (>= ₹90)
    orig_orch = web_server.ORCH
    orch = MultiAgentOrchestrator(storage=st)
    orch.running = False
    orch.alerts = disp
    orch.trending_picks = [
        {"symbol": "PENNY1", "ltp": 35.0, "entry": 35.0, "sl": 33.0, "t1": 41.0, "t2": 43.0, "rr": 3.0, "direction": "LONG", "confidence": 92},
        {"symbol": "VAIBHAVGBL", "ltp": 168.73, "entry": 168.73, "sl": 163.0, "t1": 185.92, "t2": 191.65, "rr": 3.0, "direction": "LONG", "signal_active": True, "confidence": 88, "vol_surge": 10.9},
        {"symbol": "APEX", "ltp": 375.60, "entry": 375.60, "sl": 360.0, "t1": 422.40, "t2": 438.00, "rr": 3.0, "direction": "LONG", "signal_active": True, "confidence": 88, "vol_surge": 4.5},
        {"symbol": "HLEGLAS", "ltp": 474.95, "entry": 474.95, "sl": 457.65, "t1": 526.85, "t2": 544.15, "rr": 3.0, "direction": "LONG", "signal_active": True, "confidence": 88, "vol_surge": 4.2},
        {"symbol": "EXTRA4", "ltp": 550.0, "entry": 550.0, "sl": 530.0, "t1": 610.0, "t2": 630.0, "rr": 3.0, "direction": "LONG", "confidence": 80},
    ]
    web_server.ORCH = orch
    try:
        live_dt = datetime.datetime(2026, 12, 15, 10, 15, tzinfo=IST)
        res1 = orch.send_top3_to_whatsapp(force=False, now_ist=live_dt)
        assert res1["delivered"] is True
        assert len(res1["picks"]) == 3
        assert [p["symbol"] for p in res1["picks"]] == ["VAIBHAVGBL", "APEX", "HLEGLAS"]
        assert "PENNY1" not in sent_texts[-1] and "EXTRA4" not in sent_texts[-1]
        assert "TOP 3 STOCKS ONLY" in sent_texts[-1] and "VAIBHAVGBL" in sent_texts[-1] and "APEX" in sent_texts[-1] and "HLEGLAS" in sent_texts[-1]
        assert "R:R" in sent_texts[-1]

        # Identical Top 3 within day is suppressed automatically
        res2 = orch.send_top3_to_whatsapp(force=False, now_ist=live_dt)
        assert res2["delivered"] is False and res2["reason"] == "TOP3_UNCHANGED"

        # FastAPI manual button endpoint sends Top 3 immediately
        client = TestClient(web_server.app)
        api_res = client.post("/api/assistant/send-top3-whatsapp").json()
        assert api_res["ok"] is True and api_res["delivered"] is True
        assert [p["symbol"] for p in api_res["picks"]] == ["VAIBHAVGBL", "APEX", "HLEGLAS"]
        assert len(sent_texts) == 2
    finally:
        web_server.ORCH = orig_orch
        st.conn.close()
