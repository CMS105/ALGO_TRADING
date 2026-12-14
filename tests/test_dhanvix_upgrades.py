import datetime
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

import web_server
from adapters.groww_adapter import GrowwBrokerAdapter
from agents.assistant_agent import AssistantAdvisorAgent
from agents.ma_phase_agent import detect_ema_20_200_crossover, format_ema_crossover_telegram
from core.rl.pattern_research import detect_candlestick_patterns, evaluate_discovered_strategy
from core.storage import AssistantStorage
from engine.orchestrator import MultiAgentOrchestrator


def _make_df(closes, freq="15min"):
    idx = pd.date_range(end=datetime.datetime(2026, 12, 11, 15, 0), periods=len(closes), freq=freq)
    c = np.array(closes, dtype=float)
    o = np.roll(c, 1)
    o[0] = c[0]
    h = np.maximum(o, c) + 1.5
    l = np.minimum(o, c) - 1.5
    v = np.full(len(closes), 200000.0)
    v[-1] = 350000.0
    return pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c, "Volume": v}, index=idx)


def test_telegram_long_short_and_ambiguity(tmp_path, monkeypatch):
    orch = MultiAgentOrchestrator(storage=AssistantStorage(str(tmp_path / "tg.db")))
    monkeypatch.setattr(orch, "analyze_symbol", lambda sym, **kw: {"indicators": {"ltp": 520.0, "atr": 6.0}, "decision": {}})
    monkeypatch.setattr(orch, "_extract_symbol_from_text", lambda txt: "ADANIPOWER" if "adani" in txt.lower() else None)

    # Ambiguous bare "I sold ADANIPOWER" when not held asks clarification
    clarify = orch._handle_telegram_query("I sold ADANIPOWER")
    assert "Clarification needed" in clarify

    # Explicit SHORT entry
    r_short = orch._handle_telegram_query("I shorted ADANIPOWER at 520 sl 530")
    assert "Direction: SHORT" in r_short
    assert "COVER / EXIT SHORT ASAP" in r_short

    # Close SHORT
    r_cov = orch._handle_telegram_query("Covered ADANIPOWER")
    assert "Exited & stopped live monitoring" in r_cov

    # Explicit LONG entry
    r_long = orch._handle_telegram_query("I bought ADANIPOWER at 520 sl 510")
    assert "Direction: LONG" in r_long
    assert "SELL ASAP" in r_long

    # Bare "I sold ADANIPOWER" when LONG is active closes it cleanly
    r_exit = orch._handle_telegram_query("I sold ADANIPOWER")
    assert "Exited & stopped live monitoring" in r_exit


def test_top3_strict_price_and_freshness_filtering():
    agent = AssistantAdvisorAgent()
    stocks = [
        {"symbol": "RELIANCE", "ltp": 1300.0, "atr_14": 15.0, "vol_surge": 1.8, "pct_change": 1.2, "bias": "BULLISH", "freshness": "DELAYED"},
        {"symbol": "STALE1", "ltp": 250.0, "atr_14": 3.0, "vol_surge": 2.0, "pct_change": 2.0, "bias": "BULLISH", "freshness": "MISSING"},
        {"symbol": "ADANIPOWER", "ltp": 480.0, "atr_14": 8.0, "vol_surge": 2.1, "pct_change": -1.5, "bias": "BEARISH", "freshness": "DELAYED"},
    ]
    picks = agent.build_affordable_rally_picks(stocks, max_price=1500.0, top_n=3)
    syms = {p["symbol"] for p in picks}
    assert "STALE1" not in syms
    assert len(picks) == 2  # Fewer than 3 allowed when only 2 valid
    for p in picks:
        if p["direction_label"] == "LONG":
            assert 0 < p["sl"] < p["entry"] < p["t1"] <= p["t2"]
        else:
            assert 0 < p["t2"] <= p["t1"] < p["entry"] < p["sl"]
    msg = agent.format_daily_0910_alert(picks, capital_inr=10000.0, max_price=1500.0)
    assert "• Direction:" in msg


def test_ema_20_200_bullish_bearish_and_dedup(tmp_path):
    storage = AssistantStorage(str(tmp_path / "ema.db"))
    # Construct series where EMA20 == EMA200 at prev bar and crosses above on the latest bar
    closes_bull = [100.0] * 212 + [220.0]
    df_bull = _make_df(closes_bull, freq="15min")
    ev_bull = detect_ema_20_200_crossover("RELIANCE", df_bull, timeframe="15m", use_completed_bar=False)
    assert ev_bull is not None
    assert ev_bull["event_type"] == "BULLISH_CROSSOVER"
    assert storage.record_ema_crossover_event(ev_bull) is True
    assert storage.record_ema_crossover_event(ev_bull) is False  # Deduplicated
    tg_msg = format_ema_crossover_telegram(ev_bull)
    assert "BULLISH CROSSOVER" in tg_msg and "• EMA 20:" in tg_msg

    # Bearish crossover on latest bar
    closes_bear = [200.0] * 212 + [80.0]
    df_bear = _make_df(closes_bear, freq="15min")
    ev_bear = detect_ema_20_200_crossover("INFY", df_bear, timeframe="15m", use_completed_bar=False)
    assert ev_bear is not None
    assert ev_bear["event_type"] == "BEARISH_CROSSOVER"


def test_rl_pattern_research_and_oos_evaluation():
    closes = np.concatenate([np.linspace(100.0, 130.0, 60), np.linspace(130.0, 155.0, 40)])
    df = _make_df(closes, freq="15min")
    # Inject a bullish engulfing on the last bar
    df.iloc[-2, df.columns.get_loc("Open")] = 156.0
    df.iloc[-2, df.columns.get_loc("Close")] = 153.0
    df.iloc[-1, df.columns.get_loc("Open")] = 152.5
    df.iloc[-1, df.columns.get_loc("Close")] = 157.0
    pats = detect_candlestick_patterns(df)
    assert any(p["pattern"] == "BULLISH_ENGULFING" for p in pats)
    res = evaluate_discovered_strategy(df, timeframe="15m")
    assert res["ok"] is True
    assert res["auto_promote_live"] is False
    assert "out_of_sample" in res


def test_groww_broker_read_only_flow_and_secret_masking(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "groww.db"))
    monkeypatch.setattr(web_server.ORCH, "storage", storage)

    monkeypatch.setattr(GrowwBrokerAdapter, "authenticate", lambda self, k, s: "tok_live_secret_123")
    monkeypatch.setattr(
        GrowwBrokerAdapter,
        "test_connection",
        lambda self, tok: {"ok": True, "checked_ist": "2026-12-13 12:00 IST", "margin": {"clear_cash": 45000.0}},
    )
    monkeypatch.setattr(
        GrowwBrokerAdapter,
        "sync_account",
        lambda self, tok: {
            "read_only": True,
            "synced_ist": "2026-12-13 12:00 IST",
            "funds": {"available_cash": 45000.0, "used_margin": 0.0, "holdings_value": 12000.0, "holdings_pnl": 500.0, "positions_realized_pnl": 0.0, "positions_unrealized_pnl": -150.0},
            "holdings": [{"symbol": "TCS", "quantity": 3, "average_price": 3833.33, "ltp": 4000.0, "current_value": 12000.0, "pnl": 500.0}],
            "positions": [{"symbol": "INFY", "exchange": "NSE", "product": "MIS", "direction": "SHORT", "quantity": 10, "average_price": 1800.0, "ltp": 1815.0, "realized_pnl": 0.0, "unrealized_pnl": -150.0}],
        },
    )

    client = TestClient(web_server.app)
    r_conn = client.post("/api/broker/groww/connect", json={"api_key": "grw_my_secret_key_9999", "api_secret": "super_secret_xyz"})
    assert r_conn.status_code == 200
    body_txt = r_conn.text
    assert "grw_my_secret_key_9999" not in body_txt
    assert "super_secret_xyz" not in body_txt
    assert "tok_live_secret_123" not in body_txt
    assert r_conn.json()["connection"]["key_masked"] == "grw_****9999"
    assert r_conn.json()["connection"]["snapshot"]["positions"][0]["direction"] == "SHORT"

    assert client.post("/api/broker/groww/test").status_code == 200
    assert client.post("/api/broker/groww/sync").status_code == 200
    assert client.post("/api/broker/groww/disconnect").status_code == 200
    st = client.get("/api/broker/groww/status").json()
    assert st["connection"]["status"] == "DISCONNECTED"


def test_bullet_telegram_alert_formatting_for_long_short_and_empty_picks(tmp_path):
    orch = MultiAgentOrchestrator(storage=AssistantStorage(str(tmp_path / "fmt.db")))
    captured = []
    orch.alerts.broadcast = lambda msg, **kw: captured.append((msg, kw))

    sigs = [
        {
            "symbol": "PATANJALI",
            "ltp": 333.50,
            "pct_change": -15.47,
            "timeframe": "1d",
            "ma_cross_valid": False,
            "ma_cross_status": "NONE",
            "ma20_posture": "BELOW",
            "ma200_posture": "BELOW",
            "phase_state": "TRIGGERED",
            "expected_change": "UPTREND -> DOWNTREND",
            "expected_time_ist": "14 Dec 09:11 IST",
            "fib_nearest": "0.0% ₹322.75",
        },
        {
            "symbol": "SGRL",
            "ltp": 844.60,
            "pct_change": 13.35,
            "timeframe": "1d",
            "ma_cross_valid": False,
            "ma_cross_status": "NONE",
            "ma20_posture": "ABOVE",
            "ma200_posture": "ABOVE",
            "phase_state": "TRIGGERED",
            "expected_change": "DOWNTREND -> UPTREND",
            "expected_time_ist": "14 Dec 09:11 IST",
            "fib_nearest": "0.0% ₹855.0",
        },
    ]
    sent = orch._dispatch_ma_phase_alerts(sigs, max_per_cycle=2)
    assert sent == 2 and len(captured) == 2

    short_msg, long_msg = captured[0][0], captured[1][0]
    assert "DHANVIX BY CMS ALERT:" not in short_msg
    assert "• Direction: SHORT (SELL)" in short_msg
    assert "I shorted PATANJALI" in short_msg
    assert "I bought PATANJALI" not in short_msg

    assert "• Direction: LONG (BUY)" in long_msg
    assert "I bought SGRL" in long_msg

    empty_0910 = orch.assistant.format_daily_0910_alert([], capital_inr=10000.0, max_price=500.0)
    assert "• Filter:" in empty_0910 and "• Status:" in empty_0910

