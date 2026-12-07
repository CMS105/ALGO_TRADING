"""
tests/test_work07_shadow_paper.py — 25 deterministic tests for DHANVIX WORK 07:
Live Shadow Trading Validation & Isolated Simulated Paper-Trading Engine.
"""

from __future__ import annotations

import datetime
import os
import sys
import time
from typing import List
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from adapters.alert_adapter import AlertDispatcher
from config import AlertConfig
from core.backtesting import IndiaEquityCostConfig
from core.jobs import JobQueueService, JobType, MarketSchedulePlanner, execute_queued_job
from core.market_calendar import MarketCalendarService
from core.market_data import FreshnessStatus
from core.paper_trading import PaperPositionStatus, PaperRiskConfig, PaperTradingEngine
from core.rl.observation import OBSERVATION_SCHEMA_VERSION, build_market_observation
from core.rl.policy import DoubleDQNPolicy
from core.shadow_validation import ShadowValidationEngine
from core.storage import AssistantStorage
from core.strategy_catalogue import ExitVariant, StrategyLifecycleStatus
from worker import CloudWorkerRunner

IST = ZoneInfo("Asia/Kolkata")


def _make_bars(
    start_dt: datetime.datetime,
    closes: List[float],
    opens: List[float] | None = None,
    highs: List[float] | None = None,
    lows: List[float] | None = None,
    volumes: List[float] | None = None,
    step_minutes: int = 5,
) -> pd.DataFrame:
    idx = [pd.Timestamp(start_dt + datetime.timedelta(minutes=step_minutes * i)) for i in range(len(closes))]
    opn = opens if opens is not None else [c - 0.4 for c in closes]
    hi = highs if highs is not None else [max(o, c) + 1.0 for o, c in zip(opn, closes)]
    lo = lows if lows is not None else [min(o, c) - 1.0 for o, c in zip(opn, closes)]
    vol = volumes if volumes is not None else [25_000.0] * len(closes)
    return pd.DataFrame({"Open": opn, "High": hi, "Low": lo, "Close": closes, "Volume": vol}, index=idx)


def _sample_setup(
    symbol: str = "RELIANCE",
    exchange: str = "NSE",
    direction: str = "LONG",
    entry: float = 1000.0,
    sl: float = 990.0,
    t1: float = 1020.0,
    t2: float = 1030.0,
    data_ts: str = "2026-11-20T10:30:00+05:30",
    exit_variant: str = ExitVariant.VARIANT_A_SINGLE_TARGET.value,
) -> dict:
    return {
        "symbol": symbol,
        "exchange": exchange,
        "timeframe": "5m",
        "strategy_id": "STRAT_04_INSIDE_CANDLE",
        "strategy_version": "1.0.0",
        "session_bucket": "MORNING",
        "market_regime": "TRENDING_UP",
        "direction": direction,
        "entry_price": entry,
        "stop_loss": sl,
        "targets": [t1, t2],
        "exit_variant": exit_variant,
        "initial_size_fraction": 1.0,
        "data_timestamp": data_ts,
        "supporting_indicators": {"atr14": 4.0},
    }


def _inside_candle_df() -> pd.DataFrame:
    start = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    n = 34
    closes = [1000.0] * (n - 3) + [1005.0, 1003.0, 1009.0]
    opens = [999.5] * (n - 3) + [1000.0, 1002.0, 1003.5]
    highs = [1001.2] * (n - 3) + [1007.0, 1005.5, 1010.0]
    lows = [998.5] * (n - 3) + [998.0, 1000.0, 1002.5]
    vols = [20_000.0] * (n - 1) + [35_000.0]
    return _make_bars(start, closes, opens=opens, highs=highs, lows=lows, volumes=vols)


def test_01_shadow_signal_recording(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_1.db"))
    df = _inside_candle_df()
    eng = ShadowValidationEngine(st)
    out = eng.evaluate_and_record_signal(
        df=df,
        symbol="HDFCBANK",
        exchange="NSE",
        timeframe="5m",
        provider="yfinance",
        now_dt=df.index[-1].to_pydatetime(),
        is_market_open=True,
        strategy_ids=("STRAT_04_INSIDE_CANDLE",),
    )
    assert out["shadow_only"] is True
    assert out["order_executed"] is False
    assert out["decision"] == "LONG"
    rows = st.get_shadow_signals(limit=5)
    assert len(rows) == 1
    sig = rows[0]
    assert sig["signal_id"] == out["signal_id"]
    assert sig["strategy_id"] == "STRAT_04_INSIDE_CANDLE"
    assert sig["data_freshness"] == FreshnessStatus.FRESH.value
    assert sig["evaluation_status"] == "PENDING"
    st.conn.close()


def test_02_immutable_historical_signals(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_2.db"))
    df = _inside_candle_df()
    eng = ShadowValidationEngine(st)
    out = eng.evaluate_and_record_signal(
        df=df,
        symbol="TCS",
        now_dt=df.index[-1].to_pydatetime(),
        is_market_open=True,
        strategy_ids=("STRAT_04_INSIDE_CANDLE",),
    )
    sid = out["signal_id"]
    with pytest.raises(PermissionError, match="immutable"):
        st.update_shadow_signal(sid, decision="SHORT", entry_trigger=9999.0)

    # Next bar wins target; original shadow signal definition fields remain completely untouched
    later_df = pd.concat([df, _make_bars(df.index[-1].to_pydatetime() + datetime.timedelta(minutes=5), [1045.0], highs=[1050.0], lows=[1008.0])])
    res = eng.reconcile_shadow_signals("TCS", later_df, exchange="NSE")
    assert len(res) == 1 and res[0]["outcome_label"] == "WIN_T1"
    saved = st.get_shadow_signals(limit=5)[0]
    assert saved["entry_trigger"] == out["selected_setup"]["entry_price"]
    assert saved["evaluation_status"] == "RESOLVED"
    with pytest.raises(ValueError, match="immutable"):
        st.finalize_shadow_outcome({"signal_id": sid, "outcome_label": "STOP_LOSS"})
    st.conn.close()


def test_03_strategy_candidate_generation(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_3.db"))
    df = _inside_candle_df()
    eng = ShadowValidationEngine(st)
    out = eng.evaluate_and_record_signal(
        df=df,
        symbol="RELIANCE",
        now_dt=df.index[-1].to_pydatetime(),
        is_market_open=True,
        strategy_ids=("STRAT_04_INSIDE_CANDLE", "STRAT_09_MARKET_PROFILE", "STRAT_12_ORDERBOOK_TAPE"),
    )
    assert out["decision"] == "LONG"
    assert out["candidate_counts"]["long_eligible"] == 1
    assert out["candidate_counts"]["data_unavailable"] == 2
    st.conn.close()


def test_04_paper_position_creation(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_4.db"))
    pe = PaperTradingEngine(st)
    setup = _sample_setup()
    res = pe.submit_simulated_entry(setup, now_dt=datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST), is_market_open=True)
    assert res["accepted"] is True
    assert res["status"] == PaperPositionStatus.PENDING.value
    assert res["order_executed"] is False
    evts = st.get_paper_position_events(res["position_id"])
    assert len(evts) == 1 and evts[0]["event_type"] == "CREATED"
    st.conn.close()


def test_05_simulated_entry_pricing(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_5.db"))
    cost_cfg = IndiaEquityCostConfig(slippage_bps_per_side=5.0, impact_cost_bps_per_side=5.0, spread_bps=4.0)
    pe = PaperTradingEngine(st, cost_config=cost_cfg)
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    res = pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=980.0, t1=1040.0, t2=1060.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True)

    # Bar 1 touches trigger=1000.0 -> fills conservatively ABOVE 1000.0 for LONG (slippage+impact+half-spread)
    bar_fill = _make_bars(t0 + datetime.timedelta(minutes=5), [1004.0], opens=[1002.0], highs=[1006.0], lows=[999.0])
    step = pe.process_market_bars("RELIANCE", bar_fill, exchange="NSE", now_dt=bar_fill.index[-1].to_pydatetime())
    assert step["transitions"][0]["status"] == PaperPositionStatus.OPEN.value
    pos = st.get_paper_positions(limit=5)[0]
    assert pos["fill_entry_price"] > 1000.0
    assert "SIMULATED_FILL" in pos["simulated_fill_assumption"]

    # Also test PENDING expiration when trigger never touched across max_pending_bars=3
    t2 = datetime.datetime(2026, 11, 20, 11, 0, tzinfo=IST)
    res2 = pe.submit_simulated_entry(_sample_setup(symbol="TCS", entry=2000.0, sl=1980.0, t1=2040.0, t2=2060.0, data_ts=t2.isoformat()), now_dt=t2, is_market_open=True)
    untouched = _make_bars(t2 + datetime.timedelta(minutes=5), [2015.0, 2016.0, 2018.0, 2019.0], opens=[2014.0] * 4, highs=[2020.0] * 4, lows=[2010.0] * 4)
    pe.process_market_bars("TCS", untouched, exchange="NSE", now_dt=untouched.index[-1].to_pydatetime())
    pos2 = st.get_paper_positions(symbol="TCS")[0]
    assert pos2["status"] == PaperPositionStatus.EXPIRED.value
    st.conn.close()


def test_06_stop_loss_handling(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_6.db"))
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    sub = pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=990.0, t1=1020.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True, immediate_fill=True)
    bar_sl = _make_bars(t0 + datetime.timedelta(minutes=5), [988.0], opens=[998.0], highs=[999.0], lows=[987.0])
    pe.process_market_bars("RELIANCE", bar_sl, now_dt=bar_sl.index[-1].to_pydatetime())
    pos = st.get_paper_positions(symbol="RELIANCE")[0]
    assert pos["status"] == PaperPositionStatus.CLOSED.value
    assert pos["exit_reason"] == "STOP_LOSS"
    assert pos["net_pnl_inr"] < 0
    assert pe.get_account_summary()["consecutive_losses"] == 1
    st.conn.close()


def test_07_target_handling(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_7.db"))
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=990.0, t1=1020.0, data_ts=t0.isoformat(), exit_variant=ExitVariant.VARIANT_A_SINGLE_TARGET.value), now_dt=t0, is_market_open=True, immediate_fill=True)
    bar_t1 = _make_bars(t0 + datetime.timedelta(minutes=5), [1022.0], opens=[1002.0], highs=[1024.0], lows=[1001.0])
    pe.process_market_bars("RELIANCE", bar_t1, now_dt=bar_t1.index[-1].to_pydatetime())
    pos = st.get_paper_positions(symbol="RELIANCE")[0]
    assert pos["status"] == PaperPositionStatus.CLOSED.value
    assert pos["exit_reason"] == "TARGET_1"
    assert pos["net_pnl_inr"] > 0
    st.conn.close()


def test_08_ambiguous_intrabar_stop_target_ordering(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_8.db"))
    eng = ShadowValidationEngine(st)
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)

    # Record shadow signal manually then feed one giant bar touching BOTH SL (990) and T1 (1020)
    st.record_shadow_signal({
        "signal_id": "sh_ambig_1",
        "created_ist": t0.isoformat(),
        "exchange": "NSE",
        "symbol": "RELIANCE",
        "timeframe": "5m",
        "strategy_id": "STRAT_04_INSIDE_CANDLE",
        "strategy_version": "1.0.0",
        "market_regime": "RANGING",
        "session_bucket": "MORNING",
        "decision": "LONG",
        "entry_trigger": 1000.0,
        "stop_loss": 990.0,
        "target_1": 1020.0,
        "data_provider": "yfinance",
        "data_timestamp": t0.isoformat(),
        "data_freshness": "FRESH",
        "validation_status": "ELIGIBLE",
    })
    pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=990.0, t1=1020.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True, immediate_fill=True)

    ambig_bar = _make_bars(t0 + datetime.timedelta(minutes=5), [1015.0], opens=[1000.0], highs=[1025.0], lows=[985.0])
    sh_res = eng.reconcile_shadow_signals("RELIANCE", ambig_bar)
    assert sh_res[0]["outcome_label"] == "STOP_LOSS"
    assert "CONSERVATIVE_SL_BEFORE_TARGET" in sh_res[0]["ambiguous_bar_assumption"]

    pe.process_market_bars("RELIANCE", ambig_bar, now_dt=ambig_bar.index[-1].to_pydatetime())
    pos = st.get_paper_positions(symbol="RELIANCE")[0]
    assert pos["exit_reason"] == "STOP_LOSS"
    assert "CONSERVATIVE_SL_BEFORE_TARGET" in pos["notes"]
    st.conn.close()


def test_09_partial_profit_simulation(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_9.db"))
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=990.0, t1=1020.0, t2=1030.0, data_ts=t0.isoformat(), exit_variant=ExitVariant.VARIANT_B_PARTIAL_1R_BE.value), now_dt=t0, is_market_open=True, immediate_fill=True)

    bar1 = _make_bars(t0 + datetime.timedelta(minutes=5), [1012.0], opens=[1001.0], highs=[1014.0], lows=[1000.5])
    pe.process_market_bars("RELIANCE", bar1, now_dt=bar1.index[-1].to_pydatetime())
    pos = st.get_paper_positions(symbol="RELIANCE")[0]
    assert pos["status"] == PaperPositionStatus.PARTIALLY_CLOSED.value
    assert pos["partial_1r_taken"] is True
    assert pos["breakeven_moved"] is True
    assert pos["current_sl"] == pytest.approx(1000.0)
    assert pos["qty_remaining"] < pos["qty_initial"]

    # Remaining qty closes at breakeven on bar 2 -> overall net positive from +1R first half!
    bar2 = _make_bars(t0 + datetime.timedelta(minutes=10), [999.0], opens=[1011.0], highs=[1012.0], lows=[998.0])
    pe.process_market_bars("RELIANCE", bar2, now_dt=bar2.index[-1].to_pydatetime())
    pos2 = st.get_paper_positions(symbol="RELIANCE")[0]
    assert pos2["status"] == PaperPositionStatus.CLOSED.value
    assert pos2["exit_reason"] == "BREAKEVEN_EXIT"
    assert pos2["net_pnl_inr"] > 0
    st.conn.close()


def test_10_trailing_stop_simulation(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_10.db"))
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=990.0, t1=1020.0, t2=1050.0, data_ts=t0.isoformat(), exit_variant=ExitVariant.VARIANT_C_ATR_TRAIL.value), now_dt=t0, is_market_open=True, atr_val=4.0, immediate_fill=True)

    # Manual move to BE via PARTIAL or directly set partial_1r/breakeven for Variant B/C trail test
    bar1 = _make_bars(t0 + datetime.timedelta(minutes=5), [1024.0], opens=[1001.0], highs=[1026.0], lows=[1000.5])
    pos0 = st.get_paper_positions(symbol="RELIANCE")[0]
    st.update_paper_position(pos0["position_id"], {"breakeven_moved": 1, "current_sl": 1000.0})
    pe.process_market_bars("RELIANCE", bar1, now_dt=bar1.index[-1].to_pydatetime())
    pos1 = st.get_paper_positions(symbol="RELIANCE")[0]
    assert pos1["trail_active"] is True
    assert pos1["current_sl"] == pytest.approx(1020.0)  # 1026 - 1.5*4.0 = 1020.0
    st.conn.close()


def test_11_transaction_costs(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_11.db"))
    pe = PaperTradingEngine(st, cost_config=IndiaEquityCostConfig(exchange="NSE", slippage_bps_per_side=2.0, impact_cost_bps_per_side=2.0, spread_bps=2.0))
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=990.0, t1=1020.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True, immediate_fill=True)
    bar1 = _make_bars(t0 + datetime.timedelta(minutes=5), [1022.0], opens=[1002.0], highs=[1025.0], lows=[1001.0])
    pe.process_market_bars("RELIANCE", bar1, now_dt=bar1.index[-1].to_pydatetime())
    pos = st.get_paper_positions(symbol="RELIANCE")[0]
    assert pos["charges_inr"] > 0
    assert pos["slippage_inr"] > 0
    assert pos["net_pnl_inr"] == pytest.approx(pos["gross_pnl_inr"] - pos["charges_inr"] - pos["slippage_inr"], abs=0.05)
    assert "NSE:INTRADAY" in pos["cost_model_version"]
    st.conn.close()


def test_12_simulated_position_sizing(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_12.db"))
    pe = PaperTradingEngine(st, risk_config=PaperRiskConfig(initial_capital_inr=100_000.0, risk_per_trade_pct=1.0, max_position_pct=100.0, allow_leverage=False))
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    # 1% of 100k = 1000 risk / 10 risk_per_share = 100 max shares (notional = 100 * 1000 = 100,000 <= 1X cap)
    res = pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=990.0, t1=1020.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True)
    assert res["accepted"] is True
    assert res["qty"] == 100

    # Leverage > 1X MUST be rejected when allow_leverage=False
    rej = pe.submit_simulated_entry(_sample_setup(symbol="TCS", entry=1000.0, sl=990.0, t1=1020.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True, leverage_override_x=2.0)
    assert rej["accepted"] is False
    assert rej["status"] == PaperPositionStatus.REJECTED.value
    st.conn.close()


def test_13_daily_loss_lock(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_13.db"))
    pe = PaperTradingEngine(st, risk_config=PaperRiskConfig(initial_capital_inr=100_000.0, daily_loss_cap_pct=2.0, cooldown_losses_limit=10))
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    st.update_paper_account("default_paper", {"daily_realized_pnl_inr": -2100.0})
    rej = pe.submit_simulated_entry(_sample_setup(data_ts=t0.isoformat()), now_dt=t0, is_market_open=True)
    assert rej["accepted"] is False
    assert rej["status"] == PaperPositionStatus.REJECTED.value
    assert pe.get_account_summary(t0)["daily_loss_locked"] is True

    # Next trading day resets lock automatically
    next_day = datetime.datetime(2026, 11, 23, 10, 30, tzinfo=IST)
    ok = pe.submit_simulated_entry(_sample_setup(data_ts=next_day.isoformat()), now_dt=next_day, is_market_open=True)
    assert ok["accepted"] is True
    st.conn.close()


def test_14_trade_count_cap(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_14.db"))
    pe = PaperTradingEngine(st, risk_config=PaperRiskConfig(max_trades_per_day=2, cooldown_losses_limit=3))
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    st.update_paper_account("default_paper", {"trades_today": 2})
    rej_cap = pe.submit_simulated_entry(_sample_setup(data_ts=t0.isoformat()), now_dt=t0, is_market_open=True)
    assert rej_cap["accepted"] is False and "Max simulated trades/day" in rej_cap["veto_reason"]

    st.update_paper_account("default_paper", {"trades_today": 0, "consecutive_losses": 3})
    rej_cd = pe.submit_simulated_entry(_sample_setup(data_ts=t0.isoformat()), now_dt=t0, is_market_open=True)
    assert rej_cd["accepted"] is False and "Cooling-off" in rej_cd["veto_reason"]
    st.conn.close()


def test_15_duplicate_signal_prevention(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_15.db"))
    eng = ShadowValidationEngine(st)
    pe = PaperTradingEngine(st)
    df = _inside_candle_df()
    t0 = df.index[-1].to_pydatetime()

    first_sh = eng.evaluate_and_record_signal(df, "HDFCBANK", now_dt=t0, is_market_open=True, strategy_ids=("STRAT_04_INSIDE_CANDLE",))
    second_sh = eng.evaluate_and_record_signal(df, "HDFCBANK", now_dt=t0, is_market_open=True, strategy_ids=("STRAT_04_INSIDE_CANDLE",))
    assert second_sh["duplicate_skipped"] is True
    assert len(st.get_shadow_signals(symbol="HDFCBANK")) == 1

    p1 = pe.submit_simulated_entry(_sample_setup(symbol="HDFCBANK", data_ts=t0.isoformat()), now_dt=t0, is_market_open=True)
    p2 = pe.submit_simulated_entry(_sample_setup(symbol="HDFCBANK", data_ts=t0.isoformat()), now_dt=t0, is_market_open=True)
    assert p1["accepted"] is True and p2.get("duplicate") is True
    st.conn.close()


def test_16_intraday_short_square_off(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_16.db"))
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 11, 20, 14, 0, tzinfo=IST)
    pe.submit_simulated_entry(
        _sample_setup(direction="SHORT", entry=1000.0, sl=1015.0, t1=970.0, t2=955.0, data_ts=t0.isoformat()),
        now_dt=t0,
        is_market_open=True,
        immediate_fill=True,
    )
    bar_eod = _make_bars(datetime.datetime(2026, 11, 20, 15, 10, tzinfo=IST), [995.0], opens=[996.0], highs=[998.0], lows=[994.0])
    pe.process_market_bars("RELIANCE", bar_eod, now_dt=bar_eod.index[-1].to_pydatetime())
    pos = st.get_paper_positions(symbol="RELIANCE")[0]
    assert pos["status"] == PaperPositionStatus.CLOSED.value
    assert pos["exit_reason"] == "EOD_SQUAREOFF"
    st.conn.close()


def test_17_market_holiday_scheduling(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_17.db"))
    cal = MarketCalendarService()
    planner = MarketSchedulePlanner(st, calendar=cal)

    # Sunday -> zero live market validation jobs
    due_sun = planner.compute_due_jobs(datetime.datetime(2026, 12, 6, 10, 30, tzinfo=IST))
    assert not any(j["job_type"] in (JobType.LIVE_VALIDATION, JobType.POSITION_MONITOR) for j in due_sun)

    # Regular weekday live window -> LIVE_VALIDATION + POSITION_MONITOR scheduled idempotently
    due_wk = planner.compute_due_jobs(datetime.datetime(2026, 12, 7, 10, 30, tzinfo=IST))
    jtypes = {j["job_type"] for j in due_wk}
    assert JobType.LIVE_VALIDATION in jtypes
    assert JobType.POSITION_MONITOR in jtypes
    st.conn.close()


def test_18_stale_data_rejection(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_18.db"))
    eng = ShadowValidationEngine(st)
    stale_df = _inside_candle_df()
    # Evaluate 4 hours later while market is open -> stale 5m candles rejected!
    late_now = stale_df.index[-1].to_pydatetime() + datetime.timedelta(hours=4)
    out = eng.evaluate_and_record_signal(stale_df, "INFY", timeframe="5m", now_dt=late_now, is_market_open=True)
    assert out["valid"] is False
    assert out["decision"] == "NO_TRADE"
    assert "REJECTED" in st.get_shadow_signals(symbol="INFY")[0]["validation_status"]
    st.conn.close()


def test_19_rl_reward_recording(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_19.db"))
    df = _inside_candle_df()
    ckpt = DoubleDQNPolicy("rl_w07_v1", seed=4).save(str(tmp_path / "rl_w07_v1.pt"))
    st.register_rl_model({
        "model_version": "rl_w07_v1",
        "algorithm": "DoubleDQN",
        "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
        "artifact_path": ckpt,
        "gate_passed": True,
        "promotion_notes": "Work 07 test model",
    })
    st.promote_rl_model("rl_w07_v1", approve=True, approved_by="tester")

    eng = ShadowValidationEngine(st)
    pe = PaperTradingEngine(st)
    obs = build_market_observation(df, "HDFCBANK", now_dt=df.index[-1].to_pydatetime(), is_market_open=True)
    t0 = df.index[-1].to_pydatetime()
    pe.submit_simulated_entry(_sample_setup(symbol="HDFCBANK", entry=1000.0, sl=990.0, t1=1020.0, data_ts=t0.isoformat()), rl_model_version="rl_w07_v1", observation_dict=obs.to_dict(), now_dt=t0, is_market_open=True, immediate_fill=True)
    bar_win = _make_bars(t0 + datetime.timedelta(minutes=5), [1024.0], opens=[1002.0], highs=[1026.0], lows=[1001.0])
    pe.process_market_bars("HDFCBANK", bar_win, now_dt=bar_win.index[-1].to_pydatetime())

    exps = st.get_rl_experiences(mode="PAPER", symbol="HDFCBANK")
    assert len(exps) == 1
    assert exps[0]["status"] == "FINALIZED"
    assert exps[0]["model_version"] == "rl_w07_v1"
    assert exps[0]["final_reward"] > 0.0
    st.conn.close()


def test_20_model_version_attribution(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_20.db"))
    df = _inside_candle_df()
    eng = ShadowValidationEngine(st)
    t0 = df.index[-1].to_pydatetime()
    eng.evaluate_and_record_signal(df, "RELIANCE", exchange="BSE", now_dt=t0, is_market_open=True, strategy_ids=("STRAT_04_INSIDE_CANDLE",))
    later = pd.concat([df, _make_bars(t0 + datetime.timedelta(minutes=5), [1045.0], highs=[1050.0], lows=[1008.0])])
    eng.reconcile_shadow_signals("RELIANCE", later, exchange="BSE")

    sb = eng.compute_shadow_scoreboard()
    assert "NONE_UNAPPROVED" in sb["by_rl_model_version"]
    assert "STRAT_04_INSIDE_CANDLE" in sb["by_strategy"]
    assert "BSE" in sb["by_exchange"]
    # Sample < 30 MUST keep win_rate_pct None and sample_sufficient False
    assert sb["overall"]["sample_sufficient"] is False
    assert sb["overall"]["win_rate_pct"] is None
    st.conn.close()


def test_21_shadow_vs_paper_data_separation(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_21.db"))
    eng = ShadowValidationEngine(st)
    pe = PaperTradingEngine(st)
    df = _inside_candle_df()
    t0 = df.index[-1].to_pydatetime()

    eng.evaluate_and_record_signal(df, "SBIN", now_dt=t0, is_market_open=True, strategy_ids=("STRAT_04_INSIDE_CANDLE",))
    # Shadow alone does NOT open any paper position or deduct paper cash
    assert len(st.get_shadow_signals(symbol="SBIN")) == 1
    assert len(st.get_paper_positions(symbol="SBIN")) == 0
    assert pe.get_account_summary()["cash_available_inr"] == 100_000.0
    st.conn.close()


def test_22_actual_position_data_isolation(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_22.db"))
    st.upsert_user_position("INFY", "BUY", 10, 1500.0, 1480.0, 1540.0, 1560.0)
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 11, 20, 10, 30, tzinfo=IST)
    pe.submit_simulated_entry(_sample_setup(symbol="INFY", entry=1500.0, sl=1480.0, t1=1540.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True, immediate_fill=True)
    pe.process_market_bars("INFY", _make_bars(t0 + datetime.timedelta(minutes=5), [1475.0], highs=[1499.0], lows=[1470.0]), now_dt=t0 + datetime.timedelta(minutes=5))
    st.reset_paper_account(initial_capital_inr=50_000.0)

    # Real confirmed holding must remain completely untouched
    real = st.get_active_user_positions()
    assert len(real) == 1
    assert real[0]["symbol"] == "INFY" and real[0]["qty"] == 10
    st.conn.close()


def test_23_worker_restart_recovery(tmp_path):
    st = AssistantStorage(str(tmp_path / "w07_23.db"))
    q = JobQueueService(st)
    enq = q.enqueue_job(JobType.LIVE_VALIDATION, payload={}, idempotency_key="val_rec_1", timeout_seconds=1)
    claimed = q.claim_next_job("dead-worker", now_epoch=time.time() + 1.0)
    assert claimed["job_id"] == enq["job_id"]
    rec = q.recover_stuck_jobs(now_epoch=time.time() + 10.0)
    assert any(r["job_id"] == enq["job_id"] for r in rec)

    class _DummyOrch:
        storage = st
        def run_live_validation_cycle(self, enforce_time_rules=True):
            return {"symbols_checked": ["RELIANCE"], "signals_recorded": 1, "paper_submitted": 0, "paper_transitions": 0}

    row = q.claim_next_job("recovered-worker", now_epoch=time.time() + 100.0)
    summary = execute_queued_job(row, _DummyOrch())
    q.complete_job(row["job_id"], summary)
    stats = q.get_job_stats()
    assert stats["counts"]["COMPLETED"] == 1
    st.conn.close()


def test_24_notification_deduplication(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "w07_24.db"))
    monkeypatch.setattr("requests.Session.post", lambda *a, **k: type("Resp", (), {"status_code": 200, "text": "ok", "json": lambda self: {}})())
    disp = AlertDispatcher(AlertConfig(WHATSAPP_ENABLED=False, TELEGRAM_ENABLED=False, NTFY_ENABLED=True, NTFY_TOPIC="dhanvix_test_offline"), storage=st)
    r1 = disp.broadcast("PAPER OPEN LONG RELIANCE [SIMULATED]", symbol="RELIANCE", category="PAPER_EVENT", dedup_key="paper_open_p1")
    r2 = disp.broadcast("PAPER OPEN LONG RELIANCE [SIMULATED]", symbol="RELIANCE", category="PAPER_EVENT", dedup_key="paper_open_p1")
    assert "Deduplicated" in r2[0]["note"]
    assert not any(o.get("channel") == "WHATSAPP" and o.get("delivered") for o in r1)
    st.conn.close()


def test_25_no_broker_order_execution(tmp_path):
    from fastapi.testclient import TestClient
    import web_server

    orig_orch = web_server.ORCH
    st = AssistantStorage(str(tmp_path / "w07_25.db"))
    from engine.orchestrator import MultiAgentOrchestrator
    web_server.ORCH = MultiAgentOrchestrator(storage=st)
    try:
        client = TestClient(web_server.app)
        resp = client.get("/api/validation/state").json()
        assert resp["ok"] is True
        assert "LIVE_SHADOW" in resp["validation"]["strict_isolation"]
        assert resp["validation"]["paper_trading"]["account"]["simulated"] is True
        st_resp = client.get("/api/state").json()
        assert st_resp["live_orders_enabled"] is False
    finally:
        st.conn.close()
        web_server.ORCH = orig_orch
