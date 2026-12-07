"""Cloud readiness tests for Paper Trading, Worker RL Routing, Signal Unification, Variant C & Calendar."""

from __future__ import annotations

import datetime
import os
import sys
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from core.market_calendar import MarketCalendarService, MarketStatus
from core.paper_trading import ExitVariant, PaperPositionStatus, PaperRiskConfig, PaperTradingEngine
from core.shadow_validation import ShadowValidationEngine
from core.signal_pipeline import normalize_confluence_signal
from core.storage import AssistantStorage

IST = ZoneInfo("Asia/Kolkata")


def _make_intraday_df(n: int = 80, base: float = 100.0, step: float = 0.25) -> pd.DataFrame:
    t0 = datetime.datetime(2026, 12, 7, 9, 15, tzinfo=IST)
    idx = [pd.Timestamp(t0 + datetime.timedelta(minutes=5 * i)) for i in range(n)]
    closes = [base + step * i for i in range(n)]
    return pd.DataFrame(
        {
            "Open": [c - 0.15 for c in closes],
            "High": [c + 0.4 for c in closes],
            "Low": [c - 0.35 for c in closes],
            "Close": closes,
            "Volume": [50_000.0] * n,
        },
        index=pd.DatetimeIndex(idx, tz=IST),
    )


def test_docker_compose_worker_sets_rl_inference_remote():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "docker-compose.yml"), "r", encoding="utf-8") as f:
        text = f.read()
    worker_sec = text.split("  worker:")[1].split("  scheduler:")[0]
    assert 'RL_INFERENCE_REMOTE: "true"' in worker_sec


def test_shadow_validation_deterministic_fallback_on_unavailable_rl(tmp_path):
    st = AssistantStorage(str(tmp_path / "fallback.db"))
    fake_rl = MagicMock()
    fake_rl.evaluate_live_observation.return_value = {
        "model_status": "UNAVAILABLE_DEPENDENCY",
        "model_version": "UNAVAILABLE_DEPENDENCY",
        "selected_action": "NO_TRADE",
        "decision_id": "shd_dec_fallback_1",
        "observation": {},
        "explanation": "PyTorch missing in worker container",
    }
    eng = ShadowValidationEngine(st, rl_shadow=fake_rl)

    # Mock candidate setups cleanly to isolate fallback branching logic
    from core.strategy_engine import StrategySetup

    cand = StrategySetup(
        strategy_name="VWAP_EMA_PULLBACK",
        strategy_version="1.0.0",
        exchange="NSE",
        symbol="RELIANCE",
        timeframe="5m",
        direction="LONG",
        entry_price=1300.0,
        entry_zone=[1299.0, 1301.0],
        stop_loss=1290.0,
        targets=[1320.0, 1330.0],
        risk_reward=2.0,
        confidence=None,
        calibrated_probability=None,
        explanation="VWAP pullback candidate",
        supporting_indicators={"atr14": 5.0},
        entry_conditions=["Above VWAP"],
        exit_conditions=["Target 1"],
        invalidation_conditions=["Close below SL"],
        market_regime="TREND_CONTINUATION",
        data_timestamp="2026-12-07 11:00:00 IST",
        data_provider="yfinance",
        strategy_timestamp="2026-12-07 11:00:00 IST",
        risk_checks={"approved": True, "veto_reasons": []},
    )
    import core.shadow_validation as sv_mod
    old_gen = sv_mod.generate_candidate_setups
    sv_mod.generate_candidate_setups = lambda *a, **k: {
        "long_candidates": [cand],
        "short_candidates": [],
        "all_candidates": [cand],
        "counts": {"long_eligible": 1, "short_eligible": 0},
    }
    try:
        df = _make_intraday_df(60, base=1290.0)
        out = eng.evaluate_and_record_signal(
            df=df,
            symbol="RELIANCE",
            exchange="NSE",
            now_dt=df.index[-1].to_pydatetime(),
            is_market_open=True,
            enforce_time_rules=False,
        )
        assert out["decision"] == "LONG"
        assert "UNAVAILABLE_DEPENDENCY" in out["explanation"]
    finally:
        sv_mod.generate_candidate_setups = old_gen
        st.conn.close()


def test_variant_c_atr_trail_moves_to_breakeven_at_1r_and_trails(tmp_path):
    st = AssistantStorage(str(tmp_path / "varc.db"))
    pe = PaperTradingEngine(st, risk_config=PaperRiskConfig(default_exit_variant=ExitVariant.VARIANT_C_ATR_TRAIL.value))
    t0 = datetime.datetime(2026, 12, 7, 10, 0, tzinfo=IST)
    sub = pe.submit_simulated_entry(
        {
            "symbol": "TCS",
            "exchange": "NSE",
            "direction": "LONG",
            "entry_price": 100.0,
            "stop_loss": 95.0,
            "targets": [110.0, 120.0],
            "strategy_id": "VWAP_EMA_PULLBACK",
            "data_timestamp": t0.isoformat(timespec="seconds"),
        },
        signal_id="sig_varc_1",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=False,
        immediate_fill=True,
        atr_val=2.0,
        exit_variant=ExitVariant.VARIANT_C_ATR_TRAIL.value,
    )
    assert sub["accepted"] is True
    pid = sub["position_id"]

    # Bar reaching +1R (105.0) with high 108.0 -> moves SL to breakeven (100.0) and trails (108 - 1.5*2 = 105.0)
    bar_idx = pd.DatetimeIndex(
        [
            pd.Timestamp(t0 + datetime.timedelta(minutes=5)),
            pd.Timestamp(t0 + datetime.timedelta(minutes=10)),
        ],
        tz=IST,
    )
    bars = pd.DataFrame(
        {
            "Open": [101.0, 107.0],
            "High": [106.0, 108.5],
            "Low": [99.0, 106.5],
            "Close": [105.5, 107.5],
            "Volume": [100_000.0, 120_000.0],
        },
        index=bar_idx,
    )
    pe.process_market_bars("TCS", bars, exchange="NSE", now_dt=t0 + datetime.timedelta(minutes=10))
    pos = st.get_paper_positions(symbol="TCS")[0]
    assert bool(pos["breakeven_moved"]) is True
    assert bool(pos["trail_active"]) is True
    assert float(pos["current_sl"]) >= 100.0
    evts = [e["event_type"] for e in st.get_paper_position_events(pid)]
    assert "BREAKEVEN_MOVED" in evts
    assert "TRAIL_UPDATED" in evts
    st.conn.close()


def test_unified_confluence_paper_entry_and_duplicate_suppression(tmp_path):
    assert settings.trading.ALLOW_LIVE_ORDERS is False
    st = AssistantStorage(str(tmp_path / "unified.db"))
    pe = PaperTradingEngine(st)
    bundle = {
        "timeframe": "5m",
        "confidence": 78,
        "reasons": ["5/6 factors aligned"],
        "indicators": {"atr": 4.2, "ltp": 500.0},
        "decision": {
            "symbol": "INFY",
            "exchange": "BSE",
            "signal_active": True,
            "risk_approved": True,
            "direction": "LONG",
            "entry": 500.0,
            "sl": 494.0,
            "t1": 512.0,
            "t2": 518.0,
            "rr": 2.0,
            "strategy": "ORB_MOMENTUM",
            "agreeing_factors": 5,
            "factor_votes": {"trend": "BULLISH", "momentum": "BULLISH", "structure": "BULLISH", "pattern": "BULLISH", "volume": "BULLISH"},
        },
    }
    norm = normalize_confluence_signal("INFY", bundle, exchange="BSE", signal_id=101)
    assert norm is not None
    r1 = pe.submit_signal(norm.to_shadow_compatible_dict(), is_market_open=True, enforce_time_rules=False, immediate_fill=True)
    assert r1["accepted"] is True and r1["exchange"] == "BSE"

    # Second concurrent submission for same active BSE:INFY LONG must be duplicate-blocked cleanly
    r2 = pe.submit_signal(norm.to_shadow_compatible_dict(), is_market_open=True, enforce_time_rules=False, immediate_fill=True)
    assert r2["accepted"] is False and r2["duplicate"] is True and r2["status"] == "DUPLICATE_BLOCKED"

    # Verify normalized RL experience in mode=PAPER was created with 26-D vector & schema 2.0.0
    exps = st.get_rl_experiences(mode="PAPER", symbol="INFY", exchange="BSE")
    assert len(exps) == 1
    assert exps[0]["observation"]["schema_version"] == "2.0.0"
    assert len(exps[0]["observation"]["features"]) == 26
    st.conn.close()


def test_reset_paper_account_closes_active_positions_and_resets_curve(tmp_path):
    st = AssistantStorage(str(tmp_path / "reset.db"))
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 12, 7, 10, 0, tzinfo=IST)
    sub = pe.submit_simulated_entry(
        {"symbol": "SBIN", "exchange": "NSE", "direction": "LONG", "entry_price": 800.0, "stop_loss": 790.0, "targets": [820.0, 830.0]},
        signal_id="sig_rst_1",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=False,
        immediate_fill=True,
    )
    assert sub["accepted"] is True
    assert len(st.get_paper_positions(statuses=["OPEN"])) == 1

    st.reset_paper_account(initial_capital_inr=250_000.0)
    assert len(st.get_paper_positions(statuses=["PENDING", "OPEN", "PARTIALLY_CLOSED"])) == 0
    closed_row = st.get_paper_positions(symbol="SBIN")[0]
    assert closed_row["status"] == PaperPositionStatus.CANCELLED.value
    assert closed_row["exit_reason"] == "ACCOUNT_RESET"
    curve = st.get_paper_equity_curve()
    assert len(curve) == 1 and curve[0]["equity_inr"] == 250_000.0
    st.conn.close()


def test_market_calendar_extended_2027_2028_and_fails_closed_2030():
    cal = MarketCalendarService()
    rep_2027 = cal.evaluate_exchange("NSE", now=datetime.datetime(2027, 1, 26, 11, 0, tzinfo=IST))
    assert rep_2027["status"] == MarketStatus.HOLIDAY.value
    assert rep_2027["calendar_verified"] is True

    open_2027 = cal.evaluate_exchange("BSE", now=datetime.datetime(2027, 2, 2, 11, 0, tzinfo=IST))
    assert open_2027["status"] == MarketStatus.OPEN.value
    assert open_2027["is_open"] is True

    open_2028 = cal.evaluate_exchange("NSE", now=datetime.datetime(2028, 3, 15, 11, 0, tzinfo=IST))
    assert open_2028["status"] == MarketStatus.OPEN.value

    uncov_2030 = cal.evaluate_exchange("NSE", now=datetime.datetime(2030, 5, 14, 11, 0, tzinfo=IST))
    assert uncov_2030["status"] == MarketStatus.UNKNOWN.value
    assert uncov_2030["calendar_verified"] is False
