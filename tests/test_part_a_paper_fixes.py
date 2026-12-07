"""
tests/test_part_a_paper_fixes.py — Part A unit tests (one test per Part A fix).
"""

from __future__ import annotations

import datetime
import pandas as pd
import pytest

from core.backtesting import IndiaEquityCostConfig
from core.paper_trading import PaperRiskConfig, PaperTradingEngine
from core.storage import AssistantStorage, IST


def _bar_df(start_iso: str, rows: list[tuple[float, float, float, float]]) -> pd.DataFrame:
    idx = [pd.Timestamp(start_iso) + pd.Timedelta(minutes=5 * i) for i in range(len(rows))]
    return pd.DataFrame(
        [{"Open": o, "High": h, "Low": l, "Close": c, "Volume": 50000} for (o, h, l, c) in rows],
        index=pd.DatetimeIndex(idx),
    )


def test_a1_r_multiple_computed_migrated_and_rl_experience_synced(tmp_path):
    db = str(tmp_path / "a1.db")
    st = AssistantStorage(db_path=db)
    engine = PaperTradingEngine(
        storage=st,
        risk_config=PaperRiskConfig(initial_capital_inr=100_000.0, risk_per_trade_pct=1.0),
        cost_config=IndiaEquityCostConfig(exchange="NSE", segment_mode="INTRADAY"),
    )

    t0 = datetime.datetime(2026, 12, 1, 9, 25, tzinfo=IST)
    res = engine.submit_simulated_entry(
        setup={
            "symbol": "SBIN",
            "exchange": "NSE",
            "timeframe": "5m",
            "strategy_id": "ORB_MOMENTUM",
            "direction": "LONG",
            "entry_price": 500.0,
            "stop_loss": 495.0,
            "targets": [510.0, 515.0],
            "data_timestamp": t0.isoformat(timespec="seconds"),
        },
        signal_id="sig_a1",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=True,
        immediate_fill=True,
    )
    assert res["accepted"] is True
    pid = res["position_id"]

    # Next bars hit target_1 and target_2 cleanly
    df = _bar_df("2026-12-01T09:25:00+05:30", [(500.0, 501.0, 499.5, 500.5), (501.0, 511.0, 500.5, 510.5), (510.5, 516.0, 510.0, 515.5)])
    engine.process_market_bars("SBIN", df, exchange="NSE", now_dt=t0 + datetime.timedelta(minutes=10))

    pos = st.get_paper_positions(limit=5, statuses=["CLOSED"])[0]
    assert pos["position_id"] == pid
    assert pos["net_pnl_inr"] != 0.0
    assert pos["r_multiple"] != 0.0
    assert pos["r_multiple"] == pos["realized_r"]

    exps = st.get_rl_experiences(limit=5, status="FINALIZED")
    assert len(exps) == 1
    assert exps[0]["r_multiple"] != 0.0
    assert exps[0]["r_multiple"] == pos["r_multiple"]

    # Simulate legacy row with r_multiple=0.0 and verify migration recalculates it
    with st.lock:
        st.conn.execute("UPDATE paper_positions SET r_multiple = 0.0, realized_r = 0.0 WHERE position_id = ?", (pid,))
        st.conn.execute("UPDATE rl_experiences SET r_multiple = 0.0 WHERE decision_id = ?", (pos["rl_decision_id"],))
        st.conn.commit()
    migrated = st.migrate_recalculate_r_multiple()
    assert migrated == 1
    pos_after = st.get_paper_positions(limit=5, statuses=["CLOSED"])[0]
    exp_after = st.get_rl_experiences(limit=5, status="FINALIZED")[0]
    assert pos_after["r_multiple"] != 0.0
    assert exp_after["r_multiple"] == pos_after["r_multiple"]


def test_a2_max_position_pct_and_same_bar_multi_signal_exposure(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "a2.db"))
    engine = PaperTradingEngine(
        storage=st,
        risk_config=PaperRiskConfig(
            initial_capital_inr=100_000.0,
            risk_per_trade_pct=1.0,
            max_position_pct=25.0,
            max_open_positions=3,
        ),
        cost_config=IndiaEquityCostConfig(exchange="NSE", segment_mode="INTRADAY"),
    )
    t0 = datetime.datetime(2026, 12, 1, 9, 30, tzinfo=IST)
    # Two same-bar signals at 09:30 with tight SL (would exceed 25% without MAX_POSITION_PCT)
    r1 = engine.submit_simulated_entry(
        setup={
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "timeframe": "5m",
            "strategy_id": "ORB_MOMENTUM",
            "direction": "LONG",
            "entry_price": 1000.0,
            "stop_loss": 995.0,
            "targets": [1015.0, 1020.0],
            "data_timestamp": t0.isoformat(timespec="seconds"),
        },
        signal_id="sig_a2_1",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=True,
        immediate_fill=True,
    )
    r2 = engine.submit_simulated_entry(
        setup={
            "symbol": "TCS",
            "exchange": "NSE",
            "timeframe": "5m",
            "strategy_id": "ORB_MOMENTUM",
            "direction": "LONG",
            "entry_price": 500.0,
            "stop_loss": 497.0,
            "targets": [510.0, 515.0],
            "data_timestamp": t0.isoformat(timespec="seconds"),
        },
        signal_id="sig_a2_2",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=True,
        immediate_fill=True,
    )
    assert r1["accepted"] is True and r2["accepted"] is True
    assert r1["qty"] * 1000.0 <= 25_000.0
    assert r2["qty"] * 500.0 <= 25_000.0
    acct = engine.get_account_summary(now_dt=t0)
    total_exp = (r1["qty"] * 1000.0) + (r2["qty"] * 500.0)
    assert total_exp <= 50_000.0
    assert float(acct["cash_available_inr"]) >= 50_000.0


def test_a3_reject_small_qty_and_notional_never_clamp_leftover_cash(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "a3.db"))
    engine = PaperTradingEngine(
        storage=st,
        risk_config=PaperRiskConfig(
            initial_capital_inr=100_000.0,
            risk_per_trade_pct=1.0,
            max_position_pct=25.0,
            min_order_qty=10,
            min_notional_inr=5000.0,
        ),
        cost_config=IndiaEquityCostConfig(exchange="NSE", segment_mode="INTRADAY"),
    )
    t0 = datetime.datetime(2026, 12, 1, 9, 30, tzinfo=IST)
    # High-priced stock (₹3000) -> 25% cap is ₹25,000 => max qty = 8 (< 10) -> must reject
    r_small_qty = engine.submit_simulated_entry(
        setup={
            "symbol": "HAL",
            "exchange": "NSE",
            "timeframe": "5m",
            "strategy_id": "ORB_MOMENTUM",
            "direction": "LONG",
            "entry_price": 3000.0,
            "stop_loss": 2970.0,
            "targets": [3090.0, 3120.0],
            "data_timestamp": t0.isoformat(timespec="seconds"),
        },
        signal_id="sig_a3_qty",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=True,
        immediate_fill=True,
    )
    assert r_small_qty["accepted"] is False
    assert "min 10" in r_small_qty["veto_reason"]

    # Low free cash (₹120 remaining) on ₹55 stock -> would clamp to qty=2 (₹110), must reject instead
    st.update_paper_account("default_paper", {"cash_available_inr": 120.0})
    r_leftover = engine.submit_simulated_entry(
        setup={
            "symbol": "NHPC",
            "exchange": "NSE",
            "timeframe": "5m",
            "strategy_id": "ORB_MOMENTUM",
            "direction": "LONG",
            "entry_price": 55.0,
            "stop_loss": 54.0,
            "targets": [57.0, 58.0],
            "data_timestamp": t0.isoformat(timespec="seconds"),
        },
        signal_id="sig_a3_cash",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=True,
        immediate_fill=True,
    )
    assert r_leftover["accepted"] is False
    assert "clamping" in r_leftover["veto_reason"].lower() or "min" in r_leftover["veto_reason"].lower()


def test_a4_same_bar_stop_before_target_and_same_bar_exit_flagged(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "a4.db"))
    engine = PaperTradingEngine(
        storage=st,
        risk_config=PaperRiskConfig(initial_capital_inr=100_000.0, risk_per_trade_pct=1.0),
        cost_config=IndiaEquityCostConfig(exchange="NSE", segment_mode="INTRADAY"),
    )
    t_sig = datetime.datetime(2026, 12, 1, 9, 25, tzinfo=IST)
    t_fill = t_sig + datetime.timedelta(minutes=5)
    res = engine.submit_simulated_entry(
        setup={
            "symbol": "SBIN",
            "exchange": "NSE",
            "timeframe": "5m",
            "strategy_id": "ORB_MOMENTUM",
            "direction": "LONG",
            "entry_price": 500.0,
            "stop_loss": 495.0,
            "targets": [510.0, 515.0],
            "data_timestamp": t_sig.isoformat(timespec="seconds"),
        },
        signal_id="sig_a4",
        now_dt=t_fill,
        is_market_open=True,
        enforce_time_rules=True,
        immediate_fill=True,
    )
    assert res["accepted"] is True
    # Fill bar (09:30) hits BOTH SL (494) and Target (512) inside one bar -> SL must hit first & same_bar_exit=1
    df = _bar_df("2026-12-01T09:25:00+05:30", [(500.0, 501.0, 499.5, 500.5), (500.0, 512.0, 494.0, 505.0)])
    out = engine.process_market_bars("SBIN", df, exchange="NSE", now_dt=t_fill)
    assert out["transitions"][0]["reason"] == "STOP_LOSS"
    pos = st.get_paper_positions(limit=5, statuses=["CLOSED"])[0]
    assert pos["exit_reason"] == "STOP_LOSS"
    assert int(pos["same_bar_exit"]) == 1


def test_a5_signal_dedupe_6_bar_cooldown_raw_vs_unique():
    from core.signal_pipeline import SignalCooldownTracker

    tracker = SignalCooldownTracker(cooldown_bars=6)
    ok0, _ = tracker.check_and_record("SBIN", "ORB_MOMENTUM", "LONG", bar_index=10)
    assert ok0 is True
    # Bars 11..15 (within 6-bar cooldown after bar 10) must be deduped
    for b in range(11, 16):
        ok_b, reason = tracker.check_and_record("SBIN", "ORB_MOMENTUM", "LONG", bar_index=b)
        assert ok_b is False
        assert "SIGNAL_COOLDOWN" in reason
    # Different strategy or side is NOT blocked
    ok_other, _ = tracker.check_and_record("SBIN", "VWAP_EMA_PULLBACK", "LONG", bar_index=12)
    assert ok_other is True
    # Bar 16 (10 + 6) is allowed again
    ok16, _ = tracker.check_and_record("SBIN", "ORB_MOMENTUM", "LONG", bar_index=16)
    assert ok16 is True
    s = tracker.summary()
    assert s["raw_signals"] == 8
    assert s["unique_signals"] == 3
    assert s["deduped_signals"] == 5


def test_a6_cost_aware_gate_3x_cost_and_net_rr_1_5(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "a6.db"))
    engine = PaperTradingEngine(
        storage=st,
        risk_config=PaperRiskConfig(initial_capital_inr=100_000.0, risk_per_trade_pct=1.0),
        cost_config=IndiaEquityCostConfig(exchange="NSE", segment_mode="INTRADAY"),
    )
    t0 = datetime.datetime(2026, 12, 1, 9, 30, tzinfo=IST)
    # Tight target (501.0 vs entry 500.0, SL 499.2 -> raw RR=1.25, net RR after costs < 1.5) -> must reject with numbers
    r_bad = engine.submit_simulated_entry(
        setup={
            "symbol": "SBIN",
            "exchange": "NSE",
            "timeframe": "5m",
            "strategy_id": "ORB_MOMENTUM",
            "direction": "LONG",
            "entry_price": 500.0,
            "stop_loss": 499.2,
            "targets": [501.0, 502.0],
            "data_timestamp": t0.isoformat(timespec="seconds"),
        },
        signal_id="sig_a6_bad",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=True,
        immediate_fill=True,
    )
    assert r_bad["accepted"] is False
    assert "COST_AWARE_GATE_VETO" in r_bad["veto_reason"]
    assert "net_RR=" in r_bad["veto_reason"]

    # Clean 2.5R target (entry 500, SL 495, T1 512.5) passes 3x cost & net RR >= 1.5
    r_ok = engine.submit_simulated_entry(
        setup={
            "symbol": "SBIN",
            "exchange": "NSE",
            "timeframe": "5m",
            "strategy_id": "ORB_MOMENTUM",
            "direction": "LONG",
            "entry_price": 500.0,
            "stop_loss": 495.0,
            "targets": [512.5, 515.0],
            "data_timestamp": t0.isoformat(timespec="seconds"),
        },
        signal_id="sig_a6_ok",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=True,
        immediate_fill=True,
    )
    assert r_ok["accepted"] is True


def test_a7_universe_filter_price_50_turnover_and_min_stop_0_5_pct():
    from core.strategy_engine import evaluate_strategy_setup

    ts = pd.date_range("2026-12-01 09:15", periods=40, freq="5min", tz="Asia/Kolkata")
    # 1. Price < 50 INR (e.g. IDEA @ 12 INR) must be rejected by UNIVERSE_FILTER
    df_cheap = pd.DataFrame(
        [{"Open": 12.0, "High": 12.1, "Low": 11.9, "Close": 12.0, "Volume": 100_000} for _ in ts],
        index=ts,
    )
    s_cheap = evaluate_strategy_setup(df_cheap, symbol="IDEA", strategy_name="ORB_MOMENTUM", now_dt=ts[-1].to_pydatetime(), is_market_open=True)
    assert s_cheap.direction == "NO_TRADE"
    assert "UNIVERSE_FILTER" in s_cheap.explanation

    # 2. Low-turnover symbol (price 200, vol 500 -> 75 * 100k = 7.5M < 50M) must be rejected
    df_ill = pd.DataFrame(
        [{"Open": 200.0, "High": 201.0, "Low": 199.0, "Close": 200.0, "Volume": 500} for _ in ts],
        index=ts,
    )
    s_ill = evaluate_strategy_setup(df_ill, symbol="ILLIQ", strategy_name="ORB_MOMENTUM", now_dt=ts[-1].to_pydatetime(), is_market_open=True)
    assert s_ill.direction == "NO_TRADE"
    assert "UNIVERSE_FILTER" in s_ill.explanation

    # 3. Valid high-turnover symbol with tight manual SL (< 0.5%) must be rejected by min stop 0.5%
    df_ok = pd.DataFrame(
        [{"Open": 500.0, "High": 501.0 + i * 0.2, "Low": 499.0 + i * 0.2, "Close": 500.5 + i * 0.2, "Volume": 10_000} for i, _ in enumerate(ts)],
        index=ts,
    )
    s_sl = evaluate_strategy_setup(df_ok, symbol="SBIN", strategy_name="ORB_MOMENTUM", now_dt=ts[-1].to_pydatetime(), is_market_open=True, manual_sl_override=507.8)
    assert s_sl.direction == "NO_TRADE"






