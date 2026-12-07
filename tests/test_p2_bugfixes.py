"""
tests/test_p2_bugfixes.py — Regression suite for P2 Bug Fixes & Incomplete Wiring:
  1. TechnicalAgent exports EMA 50, SMA 50 (non-fabricated >=50 bars), and MACD series.
  2. ntfy privacy redaction (ntfy_topic omitted from channel_status & /healthz), URL prefix normalization,
     and honest RATE_LIMITED status reporting.
  3. System health includes rl_worker heartbeat without breaking worker/scheduler overall_status.
  4. Optional DHANVIX_API_TOKEN guards mutating POST /api/* endpoints cleanly.
  5. Storage purges legacy pre-Work-02 'Hybrid 1h+5m' rows and prunes operational history safely.
"""

import datetime
import os
import sys

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.alert_adapter import AlertDispatcher, NtfyPushAdapter
from agents.technical_agent import analyze_timeframe
from config import AlertConfig, settings
from core.jobs import JobQueueService, JobType, build_system_health, execute_queued_job
from core.storage import AssistantStorage, IST


def _make_bars(n: int = 80, start_price: float = 100.0) -> pd.DataFrame:
    idx = pd.date_range("2026-12-04 09:15", periods=n, freq="5min", tz=IST)
    closes = np.linspace(start_price, start_price + 12.0, n)
    return pd.DataFrame(
        {
            "Open": closes - 0.3,
            "High": closes + 0.6,
            "Low": closes - 0.5,
            "Close": closes,
            "Volume": np.full(n, 75_000.0),
        },
        index=idx,
    )


def test_p2_technical_series_exports_ema50_sma50_and_macd():
    df_short = _make_bars(35)
    t_short = analyze_timeframe(df_short, timeframe="5m")
    assert t_short["sma50"] == 0.0
    assert all(x is None for x in t_short["series"]["sma50"])
    assert len(t_short["series"]["ema50"]) == 35
    assert len(t_short["series"]["macd"]) == 35
    assert len(t_short["series"]["macd_signal"]) == 35
    assert len(t_short["series"]["macd_hist"]) == 35

    df_long = _make_bars(80)
    t_long = analyze_timeframe(df_long, timeframe="5m")
    assert t_long["sma50"] > 0.0
    assert all(x is None for x in t_long["series"]["sma50"][:49])
    assert t_long["series"]["sma50"][49] is not None
    assert len(t_long["series"]["macd"]) == 80
    assert round(float(t_long["series"]["macd"][-1]), 3) == t_long["macd"]


def test_p2_ntfy_privacy_url_normalization_and_rate_limit_status(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "p2_ntfy.db"))
    seen_urls = []

    def fake_post(url, data=None, headers=None, timeout=None):
        seen_urls.append(url)
        from unittest.mock import MagicMock
        if len(seen_urls) == 1:
            return MagicMock(status_code=200, text="ok", headers={})
        return MagicMock(status_code=429, headers={"Retry-After": "45"}, text="rate limit")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_post)
    cfg = AlertConfig(
        NTFY_SERVER="https://ntfy.sh",
        NTFY_TOPIC="https://ntfy.sh/my_secret_topic_2026",
    )
    disp = AlertDispatcher(cfg, st)

    r_ok = disp.ntfy.send_message("Setup trigger", symbol="RELIANCE")
    assert r_ok["delivered"] is True
    assert seen_urls[0] == "https://ntfy.sh/my_secret_topic_2026"
    assert "my_secret_topic_2026" not in r_ok["note"]

    ch_ok = disp.channel_status()
    assert "ntfy_topic" not in ch_ok
    assert ch_ok["ntfy_configured"] is True
    assert ch_ok["ntfy_topic_masked"] and "secret_topic" not in ch_ok["ntfy_topic_masked"]
    assert ch_ok["ntfy_status"] == "OPERATIONAL"

    r_429 = disp.ntfy.send_message("Second alert", symbol="TCS", allow_duplicate=True)
    assert r_429["delivery_status"] == "RATE_LIMITED"
    ch_429 = disp.channel_status()
    assert ch_429["ntfy_status"] == "RATE_LIMITED"
    assert ch_429["ntfy_last_note"] and "my_secret_topic_2026" not in ch_429["ntfy_last_note"]
    st.conn.close()


def test_p2_system_health_includes_rl_worker_and_optional_api_auth(tmp_path, monkeypatch):
    import web_server
    from engine.orchestrator import MultiAgentOrchestrator

    st = AssistantStorage(str(tmp_path / "p2_auth.db"))
    st.upsert_heartbeat("worker", "w-1", status="OPERATIONAL")
    st.upsert_heartbeat("scheduler", "s-1", status="OPERATIONAL")
    st.upsert_heartbeat("rl_worker", "rl-1", status="OPERATIONAL", meta={"torch_available": True})

    sys_h = build_system_health(st, stale_heartbeat_seconds=60)
    assert sys_h["overall_status"] == "OPERATIONAL"
    assert sys_h["rl_worker"]["status"] == "OPERATIONAL"
    assert sys_h["rl_worker"]["instance_id"] == "rl-1"

    orig_orch = web_server.ORCH
    orch = MultiAgentOrchestrator(storage=st)
    orch.running = False
    web_server.ORCH = orch
    monkeypatch.setenv("DHANVIX_API_TOKEN", "p2-test-token-123")
    monkeypatch.setattr(settings, "API_AUTH_TOKEN", "p2-test-token-123")
    try:
        client = TestClient(web_server.app)
        h = client.get("/healthz")
        assert h.status_code == 200
        assert "rl_worker" in h.json()
        assert "ntfy_topic" not in h.json()["channels"]

        # Unauthenticated mutating POST must be rejected when DHANVIX_API_TOKEN is set
        unauth = client.post("/api/capital", json={"capital_inr": 50000.0, "leverage_x": 1.0})
        assert unauth.status_code == 401

        wrong = client.post(
            "/api/capital",
            headers={"Authorization": "Bearer wrong-token"},
            json={"capital_inr": 50000.0, "leverage_x": 1.0},
        )
        assert wrong.status_code == 401

        auth_bearer = client.post(
            "/api/capital",
            headers={"Authorization": "Bearer p2-test-token-123"},
            json={"capital_inr": 50000.0, "leverage_x": 1.0},
        )
        assert auth_bearer.status_code == 200 and auth_bearer.json()["ok"] is True

        auth_header = client.post(
            "/api/alerts/telegram-auto",
            headers={"X-API-Key": "p2-test-token-123"},
            json={"enabled": True},
        )
        assert auth_header.status_code == 200 and auth_header.json()["ok"] is True
    finally:
        web_server.ORCH = orig_orch
        st.conn.close()


def test_p2_storage_purges_legacy_stats_and_prunes_history(tmp_path):
    db_file = str(tmp_path / "p2_storage.db")
    st = AssistantStorage(db_file)
    # Simulate legacy mixed-timeframe row + valid single-timeframe row
    st.upsert_strategy_stat({
        "strategy": "LEGACY_BAD",
        "trades": 100,
        "wins": 30,
        "win_rate_pct": 30.0,
        "avg_r": -0.1,
        "max_drawdown_pct": 25.0,
        "total_return_pct": -10.0,
        "bars_tested": 5000,
        "timeframe_desc": "RELIANCE: Hybrid 1h+5m (356d, 4405 5m bars + 1246 1h bars)",
        "enabled": False,
        "disable_reason": "AUTO-DISABLED",
    })
    st.upsert_strategy_stat({
        "strategy": "VWAP_EMA_PULLBACK",
        "trades": 40,
        "wins": 22,
        "win_rate_pct": 55.0,
        "avg_r": 0.45,
        "max_drawdown_pct": 6.0,
        "total_return_pct": 12.0,
        "bars_tested": 1200,
        "timeframe_desc": "NSE:RELIANCE (5m · 1200 bars)",
        "enabled": True,
        "disable_reason": "",
    })
    st.conn.close()

    # Re-opening storage runs _init_tables -> automatically purges legacy Hybrid 1h+5m rows
    st2 = AssistantStorage(db_file)
    stats = st2.get_strategy_stats()
    assert [s["strategy"] for s in stats] == ["VWAP_EMA_PULLBACK"]

    # Insert old vs fresh operational records + an active held user position
    with st2.lock:
        st2.conn.execute(
            "INSERT INTO agent_logs (agent_name, symbol, confidence, bias, summary, reasons_json, payload_json, created_ist) VALUES (?, ?, ?, ?, ?, '[]', '{}', ?)",
            ("news_agent", "INFY", 70, "BULLISH", "old log", "2020-01-01 10:00:00 IST"),
        )
        st2.conn.execute(
            "INSERT INTO candles_cache (symbol, timeframe, ts_epoch, open, high, low, close, volume) VALUES (?, ?, ?, 100, 101, 99, 100.5, 1000)",
            ("INFY", "5m", 1577836800),  # 2020-01-01 UTC
        )
        st2.conn.execute(
            "INSERT INTO alert_history (channel, symbol, message, delivered, status_note, created_ist) VALUES (?, ?, ?, 1, 'ok', ?)",
            ("NTFY", "INFY", "old alert", "2020-01-01 10:00:00 IST"),
        )
        st2.conn.commit()
    st2.log_agent_run({
        "agent_name": "news_agent",
        "symbol": "INFY",
        "confidence": 80,
        "bias": "BULLISH",
        "summary": "recent log",
        "reasons": [],
    })
    st2.upsert_user_position("TCS", "BUY", 10, 3900.0, 3850.0, 4000.0, 4050.0)

    pruned = st2.prune_operational_history(agent_logs_days=14, agent_logs_max_rows=100, candles_days=120, alerts_days=30)
    assert pruned["agent_logs_deleted"] >= 1
    assert pruned["candles_cache_deleted"] >= 1
    assert pruned["alert_history_deleted"] >= 1
    assert len(st2.get_agent_logs(limit=10)) == 1
    assert len(st2.get_active_user_positions()) == 1

    # Verify maintenance job runs cleanly with pruning hook
    from types import SimpleNamespace
    summary = execute_queued_job(
        {"job_id": "j1", "job_type": JobType.RL_RESEARCH_MAINTENANCE, "payload": {}},
        SimpleNamespace(storage=st2),
    )
    assert "RL & queue maintenance ok" in summary
    st2.conn.close()
