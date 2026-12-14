"""Tests for Telegram Short Signal Alerts, Allowlist Security, User Trade Tracking & Monitoring States."""

from __future__ import annotations

import datetime
import json
import os
import sys
import time
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.alert_adapter import AlertConfig, AlertDispatcher
from config import settings
from core.paper_trading import PaperTradingEngine
from core.storage import AssistantStorage
from core.telegram_monitor import (
    evaluate_user_positions,
    format_finalized_trade_alert,
    handle_authorized_telegram_message,
)

IST = ZoneInfo("Asia/Kolkata")


def test_telegram_allowlist_enforcement_and_webhook_dedup(tmp_path, monkeypatch):
    import web_server

    st = AssistantStorage(str(tmp_path / "tg_auth.db"))
    monkeypatch.setattr(web_server.ORCH, "storage", st)
    monkeypatch.setattr(settings.alerts, "TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setattr(settings.alerts, "TELEGRAM_ALLOWED_CHAT_IDS", "111222")
    monkeypatch.setattr(settings.alerts, "TELEGRAM_WEBHOOK_SECRET", "tg_sec_xyz")

    client = TestClient(web_server.app)

    # Wrong webhook secret -> 403
    r_bad = client.post("/webhooks/telegram", json={"update_id": 1, "message": {"chat": {"id": 111222}, "text": "HELP"}}, headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
    assert r_bad.status_code == 403

    # Unauthorized sender chat_id -> ignored safely, logged as REJECTED_UNAUTHORIZED
    r_unauth = client.post(
        "/webhooks/telegram",
        json={"update_id": 2, "message": {"chat": {"id": 999888}, "from": {"username": "intruder"}, "text": "BOUGHT RELIANCE 1250"}},
        headers={"X-Telegram-Bot-Api-Secret-Token": "tg_sec_xyz"},
    )
    assert r_unauth.status_code == 200
    assert r_unauth.json()["authorized"] is False
    assert len(st.get_active_user_positions()) == 0
    assert st.get_telegram_messages(limit=5)[0]["status"] == "REJECTED_UNAUTHORIZED"

    # Authorized sender BOUGHT RELIANCE 1250 -> creates isolated user_position, duplicate update_id ignored
    payload_ok = {"update_id": 3, "message": {"chat": {"id": 111222}, "from": {"username": "trader1"}, "text": "BOUGHT NSE:RELIANCE 1250"}}
    r_ok = client.post("/webhooks/telegram", json=payload_ok, headers={"X-Telegram-Bot-Api-Secret-Token": "tg_sec_xyz"})
    assert r_ok.status_code == 200 and r_ok.json()["authorized"] is True
    assert len(st.get_active_user_positions()) == 1
    assert st.get_active_user_positions()[0]["buy_price"] == 1250.0
    assert len(st.get_paper_positions()) == 0  # Strictly isolated from simulated paper trading

    r_dup = client.post("/webhooks/telegram", json=payload_ok, headers={"X-Telegram-Bot-Api-Secret-Token": "tg_sec_xyz"})
    assert r_dup.status_code == 200 and r_dup.json().get("duplicate") is True
    st.conn.close()


def test_telegram_bought_sold_status_my_positions_close_and_signal_linking(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "tg_cmds.db"))
    monkeypatch.setattr(settings.alerts, "TELEGRAM_ALLOWED_CHAT_IDS", "555001")

    # Seed finalized signal in signals_journal with entry 1280, SL 1265, T1 1310, T2 1330
    sig_id = st.save_signal({
        "symbol": "TCS",
        "exchange": "NSE",
        "direction": "LONG",
        "strategy": "VWAP_EMA_PULLBACK",
        "entry": 1280.0,
        "sl": 1265.0,
        "t1": 1310.0,
        "t2": 1330.0,
        "rr": 2.0,
        "confidence": 75,
        "qty": 5,
        "agreeing_factors": 5,
        "reasons": ["Strong VWAP breakout"],
        "agent_scores": {},
    })
    assert sig_id > 0

    fake_orch = MagicMock()
    fake_orch.latest_quotes = {"TCS": {"ltp": 1292.0}}
    fake_orch.market_calendar.get_market_status.return_value = {"exchanges": {"NSE": {"status_label": "NSE OPEN"}, "BSE": {"status_label": "BSE OPEN"}}}

    # User buys slightly higher @ 1284.50 -> must preserve 1284.50 while linking signal & inheriting SL/T1!
    res_b = handle_authorized_telegram_message(text="BOUGHT NSE:TCS 1284.50", chat_id="555001", storage=st, orchestrator=fake_orch)
    assert res_b["ok"] is True
    pos = res_b["position"]
    assert float(pos["buy_price"]) == 1284.50
    assert float(pos["stop_loss"]) == 1265.0
    assert float(pos["target_1"]) == 1310.0
    assert int(pos["linked_signal_id"]) == sig_id

    # Paper engine account remains completely untouched
    PaperTradingEngine(st)
    assert len(st.get_paper_positions()) == 0

    # MY POSITIONS and STATUS work cleanly
    res_mp = handle_authorized_telegram_message(text="MY POSITIONS", chat_id="555001", storage=st, orchestrator=fake_orch)
    assert "TCS" in res_mp["reply"] and "1284.50" in res_mp["reply"]
    res_st = handle_authorized_telegram_message(text="STATUS", chat_id="555001", storage=st, orchestrator=fake_orch)
    assert "NSE OPEN" in res_st["reply"] and "User Holdings Tracked: 1" in res_st["reply"]

    # CLOSE TCS @ 1309.00 -> closes position and computes exact realized profit
    res_cl = handle_authorized_telegram_message(text="CLOSE NSE:TCS 1309.00", chat_id="555001", storage=st, orchestrator=fake_orch)
    assert "POSITION CLOSED" in res_cl["reply"]
    assert float(res_cl["position"]["realized_pnl_inr"]) > 0
    assert len(st.get_active_user_positions()) == 0

    # HELP command returns concise command guide
    res_help = handle_authorized_telegram_message(text="HELP", chat_id="555001", storage=st, orchestrator=fake_orch)
    assert "BOUGHT" in res_help["reply"] and "MY POSITIONS" in res_help["reply"]
    st.conn.close()


def test_user_position_monitoring_states_and_hysteresis(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "tg_states.db"))
    pos = st.upsert_user_position("INFY", "BUY", 10, 1000.0, 990.0, 1020.0, 1030.0, exchange="NSE")
    pid = pos["id"]

    sent = []
    alerts = AlertDispatcher(AlertConfig(TELEGRAM_ENABLED=True), st)
    monkeypatch.setattr(alerts, "broadcast", lambda msg, **kw: (sent.append((kw.get("title"), msg)) or [{"ok": True}]))

    orch = MagicMock()
    orch.alerts = alerts
    orch.market_calendar.evaluate_exchange.return_value = {"is_open": True, "session": {"window_status": "ACTIVE_INTRADAY"}}

    def _set_ltp(px, vwap=1000.0, ema9=1002.0, ema21=999.0):
        orch.market_adapter.get_quote.return_value = {"ltp": px} if px > 0 else {}
        orch.latest_quotes = {"INFY": {"ltp": px}} if px > 0 else {}
        orch.analyze_symbol.return_value = {"indicators": {"ltp": px, "atr": 4.0, "vwap": vwap, "ema9": ema9, "ema21": ema21}}

    now_open = datetime.datetime(2026, 12, 7, 11, 0, tzinfo=IST)

    # 1. Healthy HOLD -> zero Telegram spam
    _set_ltp(1005.0)
    r_hold = evaluate_user_positions(st, orch, now_dt=now_open, cooldown_seconds=300)
    assert r_hold["states"][pid] == "HOLD" and len(sent) == 0

    # 2. TARGET NEAR -> fires once; immediate repeat suppressed by cooldown
    _set_ltp(1018.5)
    r_tn = evaluate_user_positions(st, orch, now_dt=now_open, cooldown_seconds=300)
    assert r_tn["states"][pid] == "TARGET_NEAR" and len(sent) == 1
    evaluate_user_positions(st, orch, now_dt=now_open, cooldown_seconds=300)
    assert len(sent) == 1

    # 3. TARGET HIT -> transitions immediately
    _set_ltp(1021.0)
    r_th = evaluate_user_positions(st, orch, now_dt=now_open, cooldown_seconds=300)
    assert r_th["states"][pid] == "TARGET_HIT" and len(sent) == 2

    # 4. STOP_LOSS NEAR -> fires on transition
    _set_ltp(991.0)
    r_sn = evaluate_user_positions(st, orch, now_dt=now_open, cooldown_seconds=300)
    assert r_sn["states"][pid] == "STOP_LOSS_NEAR" and len(sent) == 3

    # 5. SETUP_INVALIDATED when price breaks VWAP & EMA9<EMA21
    _set_ltp(993.0, vwap=1005.0, ema9=995.0, ema21=1000.0)
    r_inv = evaluate_user_positions(st, orch, now_dt=now_open, cooldown_seconds=300)
    assert r_inv["states"][pid] == "SETUP_INVALIDATED" and len(sent) == 4

    # 6. STOP_LOSS_HIT
    _set_ltp(989.5)
    r_sh = evaluate_user_positions(st, orch, now_dt=now_open, cooldown_seconds=300)
    assert r_sh["states"][pid] == "STOP_LOSS_HIT" and len(sent) == 5

    # 7. MARKET_DATA_UNAVAILABLE when live feed fails
    _set_ltp(0.0)
    r_na = evaluate_user_positions(st, orch, now_dt=now_open, cooldown_seconds=300)
    assert r_na["states"][pid] == "MARKET_DATA_UNAVAILABLE" and len(sent) == 6

    # Verify concise signal formatting helper
    sig_txt = format_finalized_trade_alert({
        "symbol": "RELIANCE",
        "exchange": "NSE",
        "direction": "LONG",
        "strategy_id": "ORB_MOMENTUM",
        "entry_price": 1300.0,
        "stop_loss": 1285.0,
        "target_1": 1330.0,
        "target_2": 1345.0,
        "risk_reward": 2.0,
        "calibrated_probability": 68.0,
        "market_regime": "TREND_CONTINUATION",
    })
    assert "NSE:RELIANCE" in sig_txt and "• Direction: LONG" in sig_txt and "I bought RELIANCE 1300.00" in sig_txt
    st.conn.close()


def test_telegram_5s_live_good_bad_position_pulse_for_long_and_short(tmp_path, monkeypatch):
    from engine.orchestrator import MultiAgentOrchestrator
    from config import settings

    st = AssistantStorage(str(tmp_path / "tg_5s_pulse.db"))
    orch = MultiAgentOrchestrator(storage=st)
    orch.running = False
    assert settings.alerts.USER_POSITION_PULSE_SECONDS == 5

    live_px = {"ADANIPOWER": 330.0}
    monkeypatch.setattr(
        orch.market_adapter,
        "get_realtime_poll_quote",
        lambda sym, exchange="NSE", ttl_sec=4.0: {"ltp": live_px.get(sym, 0.0), "symbol": sym, "exchange": exchange},
    )
    monkeypatch.setattr(orch, "analyze_symbol", lambda sym, **kw: orch.analysis_cache.get(sym, {
        "symbol": sym,
        "indicators": {"ltp": live_px.get(sym, 0.0), "vwap": 335.0, "ema9": 331.0, "ema21": 334.0, "atr": 4.0},
        "decision": {"sl": 336.0, "t1": 320.0, "t2": 315.0, "agent_scores": {"smc_agent": -1, "pattern_agent": -1}},
        "aiml": {"ml_direction": "SHORT", "ml_bear_prob": 66.0, "ml_bull_prob": 34.0},
        "ma20_200": {"cross_status": "NONE"},
        "market_phase": {"expected_change": ""},
        "_cached_ts": time.time(),
    }))
    orch.analysis_cache["ADANIPOWER"] = orch.analyze_symbol("ADANIPOWER")

    captured = []
    monkeypatch.setattr(
        orch.alerts,
        "broadcast",
        lambda msg, **kw: captured.append((msg, kw)) or [{"ok": True, "delivered": True}],
    )

    # 1. User messages "I shorted ADANIPOWER at 332 sl 336" -> immediate verdict + 5s pulse enabled
    reply = orch._handle_telegram_query("I shorted ADANIPOWER at 332 sl 336")
    assert "LIVE MONITORING ACTIVE" in reply
    assert "• Direction: SHORT" in reply
    assert "GOOD POSITION" in reply

    now_open = datetime.datetime(2026, 12, 14, 10, 30, tzinfo=IST)
    # 2. Repeated 5s ticks pass allow_duplicate=True & report GOOD POSITION when SHORT is in profit
    p1 = orch.send_user_position_5s_pulse(now_ist=now_open)
    p2 = orch.send_user_position_5s_pulse(now_ist=now_open + datetime.timedelta(seconds=5))
    assert len(p1) == 1 and "GOOD POSITION — ADANIPOWER (SHORT)" in p1[0]
    assert len(p2) == 1 and "GOOD POSITION — ADANIPOWER (SHORT)" in p2[0]
    assert captured[-1][1].get("allow_duplicate") is True

    # 3. Structure turns bullish against SHORT (price > VWAP & EMA9 > EMA21) -> BAD POSITION
    live_px["ADANIPOWER"] = 335.2
    orch.analysis_cache["ADANIPOWER"] = {
        "symbol": "ADANIPOWER",
        "indicators": {"ltp": 335.2, "vwap": 332.0, "ema9": 334.5, "ema21": 332.8, "atr": 4.0},
        "decision": {"agent_scores": {"smc_agent": 1, "pattern_agent": 1}},
        "aiml": {"ml_direction": "LONG", "ml_bull_prob": 68.0, "ml_bear_prob": 32.0},
        "ma20_200": {"cross_status": "NONE"},
        "market_phase": {"expected_change": "DOWNTREND -> UPTREND"},
        "_cached_ts": time.time(),
    }
    p3 = orch.send_user_position_5s_pulse(now_ist=now_open + datetime.timedelta(seconds=10))
    assert len(p3) == 1 and "BAD POSITION — ADANIPOWER (SHORT)" in p3[0]

    # 4. Stop pulse pauses 5s updates cleanly; Resume pulse re-enables them
    assert "paused" in orch._handle_telegram_query("Stop pulse").lower()
    assert orch.send_user_position_5s_pulse(now_ist=now_open + datetime.timedelta(seconds=15)) == []
    assert "resumed" in orch._handle_telegram_query("Resume pulse").lower()
    assert len(orch.send_user_position_5s_pulse(now_ist=now_open + datetime.timedelta(seconds=20))) == 1

    # 5. Stale previous-day positions never trigger 5s flood today
    with st.lock:
        st.conn.execute("UPDATE user_positions SET opened_ist = '2026-12-08 10:00:00 IST'")
        st.conn.commit()
    assert orch.send_user_position_5s_pulse(now_ist=now_open + datetime.timedelta(seconds=25)) == []

    st.conn.close()
