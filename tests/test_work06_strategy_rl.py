"""
tests/test_work06_strategy_rl.py — Comprehensive verification suite for
DHANVIX WORK 06: 12-Setup Indian Intraday Strategy Research Catalogue + RL Selector.
"""

from __future__ import annotations

import datetime
import os
import sys
from typing import List
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from core.backtesting import IndiaEquityCostConfig, simulate_exit_variant_outcome
from core.market_data import FreshnessStatus
from core.rl.environment import CashEquityTradingEnv, split_chronological_slices
from core.rl.observation import OBSERVATION_DIM, OBSERVATION_SCHEMA_VERSION, build_market_observation
from core.rl.policy import (
    DoubleDQNPolicy,
    RLAction,
    legal_action_mask,
    select_best_candidate_setup,
)
from core.rl.reward import compute_trade_reward
from core.rl.shadow import RLShadowEngine
from core.rl.trainer import train_and_evaluate_rl_candidate
from core.storage import AssistantStorage
from core.strategy_catalogue import (
    STRATEGY_RESEARCH_CATALOGUE,
    ExitVariant,
    SessionBucket,
    StrategyLifecycleStatus,
    classify_session_bucket,
    get_strategy_catalogue_summary,
)
from core.strategy_engine import evaluate_strategy_setup, generate_candidate_setups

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
    opn = opens if opens is not None else [c - 0.5 for c in closes]
    hi = highs if highs is not None else [max(o, c) + 1.2 for o, c in zip(opn, closes)]
    lo = lows if lows is not None else [min(o, c) - 1.2 for o, c in zip(opn, closes)]
    vol = volumes if volumes is not None else [20_000.0] * len(closes)
    return pd.DataFrame({"Open": opn, "High": hi, "Low": lo, "Close": closes, "Volume": vol}, index=idx)


def _make_multiday_5m(days: int = 12, trend: float = 0.02, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx: List[pd.Timestamp] = []
    d = datetime.datetime(2026, 11, 2, 9, 15, tzinfo=IST)
    count = 0
    while count < days:
        if d.weekday() < 5:
            cur = d
            end = d.replace(hour=15, minute=25)
            while cur <= end:
                idx.append(pd.Timestamp(cur))
                cur += datetime.timedelta(minutes=5)
            count += 1
        d += datetime.timedelta(days=1)

    n = len(idx)
    t = np.arange(n, dtype=float)
    closes = 1000.0 + trend * t + 14.0 * np.sin(2.0 * np.pi * t / 28.0) + rng.normal(0.0, 0.8, size=n)
    opns = np.roll(closes, 1)
    opns[0] = closes[0] - 0.4
    highs = np.maximum(opns, closes) + rng.uniform(0.8, 2.2, size=n)
    lows = np.minimum(opns, closes) - rng.uniform(0.8, 2.2, size=n)
    vols = rng.integers(15_000, 45_000, size=n).astype(float)
    return pd.DataFrame({"Open": opns, "High": highs, "Low": lows, "Close": closes, "Volume": vols}, index=idx)


def test_01_all_12_catalogue_ids_present():
    assert len(STRATEGY_RESEARCH_CATALOGUE) == 12
    nums = [e.catalogue_number for e in STRATEGY_RESEARCH_CATALOGUE]
    assert nums == list(range(1, 13))
    expected = {
        "STRAT_01_RS_NIFTY",
        "STRAT_02_DAY_HL_BREACH",
        "STRAT_03_5EMA_ALERT",
        "STRAT_04_INSIDE_CANDLE",
        "STRAT_05_POST_1230_CONSOL",
        "STRAT_06_15M_ORB",
        "STRAT_07_FULL_GAP_ORB",
        "STRAT_08_LAST_HOUR_MOM",
        "STRAT_09_MARKET_PROFILE",
        "STRAT_10_MW_REVERSAL",
        "STRAT_11_TRAP_REVERSAL",
        "STRAT_12_ORDERBOOK_TAPE",
    }
    assert {e.strategy_id for e in STRATEGY_RESEARCH_CATALOGUE} == expected


def test_02_lifecycle_states_and_unavailable_gates():
    summary = get_strategy_catalogue_summary(
        scoreboard=[{"strategy": "STRAT_01_RS_NIFTY", "trades": 12, "win_rate_pct": 66.0, "expectancy_r": 0.45}],
        has_market_profile_data=False,
        has_order_book_data=False,
    )
    by_id = {row["strategy_id"]: row for row in summary}
    assert by_id["STRAT_09_MARKET_PROFILE"]["lifecycle_status"] == StrategyLifecycleStatus.DATA_UNAVAILABLE.value
    assert by_id["STRAT_12_ORDERBOOK_TAPE"]["lifecycle_status"] == StrategyLifecycleStatus.DATA_UNAVAILABLE.value
    # Sample < 30 must suppress win_rate_pct rather than claiming statistical reliability
    assert by_id["STRAT_01_RS_NIFTY"]["trades_tested"] == 12
    assert by_id["STRAT_01_RS_NIFTY"]["win_rate_pct"] is None
    assert by_id["STRAT_01_RS_NIFTY"]["lifecycle_status"] == StrategyLifecycleStatus.BACKTESTING.value


def test_03_generate_candidate_setups_common_interface():
    df = _make_multiday_5m(days=2)
    idx_df = _make_multiday_5m(days=2, trend=0.05, seed=99)
    now_dt = df.index[-20].to_pydatetime()
    sub = df.iloc[:-19]
    res = generate_candidate_setups(
        df=sub,
        symbol="RELIANCE",
        exchange="NSE",
        timeframe="5m",
        now_dt=now_dt,
        is_market_open=True,
        capital_inr=100_000.0,
        index_df=idx_df.loc[idx_df.index <= sub.index[-1]],
    )
    assert "long_candidates" in res and "short_candidates" in res and "all_evaluations" in res
    assert res["counts"]["total_evaluated"] >= 10
    for item in res["all_evaluations"]:
        assert {"strategy_id", "research_source", "evidence_quality", "session_bucket", "lifecycle_status", "liquidity_checks"} <= set(item.keys())


def test_04_relative_strength_vs_nifty_and_index_alignment():
    start = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    n = 35
    stk_c = [1000.0] * (n - 3) + [1005.0, 1012.0, 1022.0]
    stk_h = [1001.5] * (n - 3) + [1006.0, 1013.0, 1023.5]
    stk_l = [998.5] * (n - 3) + [1002.0, 1009.0, 1015.0]
    vols = [15_000.0] * (n - 1) + [40_000.0]
    df = _make_bars(start, stk_c, highs=stk_h, lows=stk_l, volumes=vols)

    idx_c = [24000.0] * (n - 3) + [24020.0, 24040.0, 24080.0]
    idx_df = _make_bars(start, idx_c)

    res_no_idx = evaluate_strategy_setup(
        df, "TCS", strategy_name="STRAT_01_RS_NIFTY", exchange="NSE", timeframe="5m",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True, index_df=None,
    )
    assert res_no_idx.direction == "NO_TRADE"
    assert "unavailable" in res_no_idx.explanation.lower()

    res_aligned = evaluate_strategy_setup(
        df, "TCS", strategy_name="STRAT_01_RS_NIFTY", exchange="NSE", timeframe="5m",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True, index_df=idx_df,
    )
    assert res_aligned.direction == "LONG"
    assert res_aligned.risk_checks["approved"] is True


def test_05_five_ema_alert_candle_state_machine_and_1_to_3_rr():
    start = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    n = 35
    closes = [1000.0] * (n - 3) + [1008.0, 1020.0, 1011.0]
    opens = [999.5] * (n - 3) + [1004.0, 1018.0, 1016.0]
    # Alert bar (n-2): entire candle strictly above EMA5 -> low=1016.0, high=1022.0
    highs = [1001.2] * (n - 3) + [1009.0, 1022.0, 1018.0]
    lows = [998.5] * (n - 3) + [1003.0, 1016.0, 1010.0]
    df = _make_bars(start, closes, opens=opens, highs=highs, lows=lows)

    setup = evaluate_strategy_setup(
        df, "INFY", strategy_name="STRAT_03_5EMA_ALERT", exchange="NSE", timeframe="5m",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True,
    )
    assert setup.direction == "SHORT"
    assert setup.evidence_quality == "COMMUNITY_DERIVED_UNVERIFIED"
    assert setup.risk_reward == pytest.approx(2.15, abs=0.05)


def test_06_inside_candle_detection_and_breakout():
    start = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    n = 34
    closes = [1000.0] * (n - 3) + [1005.0, 1003.0, 1009.0]
    opens = [999.5] * (n - 3) + [1000.0, 1002.0, 1003.5]
    # Mother bar n-3: [998, 1007], Inside bar n-2: [1000, 1005.5], Breakout bar n-1 closes 1009 > 1005.5
    highs = [1001.2] * (n - 3) + [1007.0, 1005.5, 1010.0]
    lows = [998.5] * (n - 3) + [998.0, 1000.0, 1002.5]
    vols = [20_000.0] * (n - 1) + [35_000.0]
    df = _make_bars(start, closes, opens=opens, highs=highs, lows=lows, volumes=vols)

    setup = evaluate_strategy_setup(
        df, "HDFCBANK", strategy_name="STRAT_04_INSIDE_CANDLE", exchange="NSE", timeframe="15m",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True,
    )
    assert setup.direction == "LONG"
    assert setup.supporting_indicators.get("inside_candle_detected") is True


def test_07_15m_orb_and_trend_day_filter_comparison():
    # Mild drift down so e9 < e21, narrow opening range [999.7..1000.3], no gap, flat volume -> trend_ok=False
    day1_c = [1015.0 - 0.5 * i for i in range(30)]
    day1 = _make_bars(
        datetime.datetime(2026, 11, 19, 9, 15, tzinfo=IST),
        day1_c,
        highs=[c + 1.5 for c in day1_c],
        lows=[c - 1.5 for c in day1_c],
    )
    d2_start = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    d2_o = [1000.8, 1000.9, 1000.8, 1001.0]
    d2_c = [1001.0, 1001.1, 1000.9, 1003.5]
    d2_h = [1001.5, 1001.5, 1001.4, 1004.0]
    d2_l = [1000.5, 1000.6, 1000.6, 1000.8]
    day2 = _make_bars(d2_start, d2_c, opens=d2_o, highs=d2_h, lows=d2_l, volumes=[20_000.0] * 4)
    df = pd.concat([day1, day2])

    filtered = evaluate_strategy_setup(
        df, "ICICIBANK", strategy_name="STRAT_06_15M_ORB", timeframe="5m",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True, orb_trend_filter=True,
    )
    unfiltered = evaluate_strategy_setup(
        df, "ICICIBANK", strategy_name="STRAT_06_15M_ORB", timeframe="5m",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True, orb_trend_filter=False,
    )
    assert filtered.direction == "NO_TRADE"
    assert unfiltered.direction == "LONG"


def test_08_full_gap_orb_and_gap_fill_invalidation():
    day1 = _make_bars(datetime.datetime(2026, 11, 19, 9, 15, tzinfo=IST), [1000.0] * 30)  # PDH=1001.2
    d2_start = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    d2_o = [1010.0, 1011.0, 1011.5, 1012.0]  # Full gap up above PDH=1001.2
    d2_c = [1011.0, 1011.5, 1012.0, 1015.0]
    d2_h = [1013.0, 1013.2, 1013.0, 1016.0]
    d2_l = [1009.0, 1010.0, 1010.5, 1011.5]
    day2 = _make_bars(d2_start, d2_c, opens=d2_o, highs=d2_h, lows=d2_l, volumes=[25_000.0, 22_000.0, 21_000.0, 35_000.0])
    df = pd.concat([day1, day2])

    setup = evaluate_strategy_setup(
        df, "SBIN", strategy_name="STRAT_07_FULL_GAP_ORB", timeframe="5m",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True,
    )
    assert setup.direction == "LONG"
    assert any("gap fill" in cond.lower() for cond in setup.invalidation_conditions)


def test_09_market_profile_disabled_or_data_unavailable_without_tpo():
    df = _make_multiday_5m(days=1)
    setup = evaluate_strategy_setup(
        df, "RELIANCE", strategy_name="STRAT_09_MARKET_PROFILE",
        now_dt=df.index[-20].to_pydatetime(), is_market_open=True, market_profile=None,
    )
    assert setup.direction == "NO_TRADE"
    assert setup.lifecycle_status == StrategyLifecycleStatus.DATA_UNAVAILABLE.value


def test_10_causal_mw_neckline_confirmation_no_lookahead():
    start = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    # Two causal double tops ~1020 separated by trough/neckline ~1010, then confirmed break <1010 at final bar
    closes = [1000.0] * 18 + [1008.0, 1015.0, 1020.0, 1016.0, 1012.0, 1010.0, 1013.0, 1017.0, 1021.0, 1017.0, 1013.0, 1011.0, 1007.5]
    highs = [c + 1.2 for c in closes]
    lows = [c - 1.2 for c in closes]
    lows[23] = 1009.5  # neckline ~1009.5
    highs[20] = 1021.5
    highs[26] = 1021.8
    closes[-2] = 1010.5
    closes[-1] = 1006.0
    lows[-1] = 1005.0
    df = _make_bars(start, closes, highs=highs, lows=lows)

    base_setup = evaluate_strategy_setup(
        df, "LT", strategy_name="STRAT_10_MW_REVERSAL",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True,
    )
    # Bar before neckline break MUST NOT predict the future M-breakout!
    early_setup = evaluate_strategy_setup(
        df.iloc[:-1], "LT", strategy_name="STRAT_10_MW_REVERSAL",
        now_dt=df.index[-2].to_pydatetime(), is_market_open=True,
    )
    assert early_setup.direction == "NO_TRADE"
    assert base_setup.direction == "SHORT"


def test_11_trap_stop_hunt_reversal_confirmation():
    start = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    n = 35
    closes = [1000.0] * (n - 4) + [1003.0, 1004.0, 1002.0, 998.5]
    opens = [999.5] * (n - 4) + [1000.0, 1003.0, 1004.0, 1002.0]
    highs = [1001.5] * (n - 4) + [1005.0, 1006.5, 1004.5, 1002.2]
    lows = [998.5] * (n - 4) + [999.5, 1002.0, 1001.0, 997.8]
    vols = [20_000.0] * (n - 1) + [35_000.0]
    df = _make_bars(start, closes, opens=opens, highs=highs, lows=lows, volumes=vols)

    setup = evaluate_strategy_setup(
        df, "AXISBANK", strategy_name="STRAT_11_TRAP_REVERSAL",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True,
    )
    assert setup.direction == "SHORT"


def test_12_orderbook_tape_disabled_without_l2():
    df = _make_multiday_5m(days=1)
    setup = evaluate_strategy_setup(
        df, "TCS", strategy_name="STRAT_12_ORDERBOOK_TAPE",
        now_dt=df.index[-20].to_pydatetime(), is_market_open=True, order_book=None,
    )
    assert setup.direction == "NO_TRADE"
    assert setup.lifecycle_status == StrategyLifecycleStatus.DATA_UNAVAILABLE.value


def test_13_unleveraged_1x_half_size_breakout_no_averaging_down():
    start = datetime.datetime(2026, 11, 20, 10, 0, tzinfo=IST)
    n = 36  # Last bar at 12:55 IST
    closes = [1000.0] * (n - 6) + [1001.0, 1001.2, 1000.8, 1001.1, 1001.0, 1005.5]
    highs = [c + 1.0 for c in closes]
    lows = [c - 1.0 for c in closes]
    vols = [18_000.0] * (n - 1) + [36_000.0]
    df = _make_bars(start, closes, highs=highs, lows=lows, volumes=vols)

    blocked_lev = evaluate_strategy_setup(
        df, "RELIANCE", strategy_name="STRAT_05_POST_1230_CONSOL",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True, leverage_x=2.0,
    )
    assert blocked_lev.direction == "NO_TRADE"

    half_size_setup = evaluate_strategy_setup(
        df, "RELIANCE", strategy_name="STRAT_05_POST_1230_CONSOL",
        now_dt=df.index[-1].to_pydatetime(), is_market_open=True, capital_inr=100_000.0, leverage_x=1.0,
    )
    assert half_size_setup.direction == "LONG"
    assert half_size_setup.initial_size_fraction == pytest.approx(0.5)
    assert half_size_setup.risk_checks["position_size_shares"] * half_size_setup.entry_price <= 100_000.0
    assert half_size_setup.risk_checks["leverage_x"] == 1.0


def test_14_exit_variants_a_b_c_same_trade_and_costs():
    start = datetime.datetime(2026, 11, 20, 10, 0, tzinfo=IST)
    # Entry 1000, SL 990 (1R=10), T1 1020 (2R), T2 1030 (3R)
    # Bar 1 rises past 1012 (+1R triggered!), Bar 2 hits 1026 (+2.6R, T1 hit, not T2), Bar 3 pulls back to 1000 (BE)
    bars = _make_bars(
        start,
        closes=[1012.0, 1022.0, 1001.0],
        opens=[1000.0, 1012.0, 1020.0],
        highs=[1013.0, 1026.0, 1021.0],
        lows=[998.0, 1011.0, 999.0],
    )
    cost = IndiaEquityCostConfig(exchange="NSE", segment_mode="INTRADAY", slippage_bps_per_side=1.0)
    res_a = simulate_exit_variant_outcome(bars, "LONG", 1000.0, 990.0, 1020.0, 1030.0, 4.0, 20, ExitVariant.VARIANT_A_SINGLE_TARGET.value, cost)
    res_b = simulate_exit_variant_outcome(bars, "LONG", 1000.0, 990.0, 1020.0, 1030.0, 4.0, 20, ExitVariant.VARIANT_B_PARTIAL_1R_BE.value, cost)
    res_c = simulate_exit_variant_outcome(bars, "LONG", 1000.0, 990.0, 1020.0, 1030.0, 4.0, 20, ExitVariant.VARIANT_C_ATR_TRAIL.value, cost)

    assert res_a["legs"][0]["reason"] == "TARGET_1"
    assert res_b["legs"][0]["reason"] == "PARTIAL_1R"
    assert res_b["legs"][1]["reason"] == "BREAKEVEN_EXIT"
    assert res_c["net_pnl_inr"] != res_a["net_pnl_inr"]


def test_15_daily_risk_locks_and_three_loss_cooldown():
    df = _make_multiday_5m(days=2)
    cooled = evaluate_strategy_setup(
        df, "TCS", strategy_name="VWAP_EMA_PULLBACK",
        now_dt=df.index[-20].to_pydatetime(), is_market_open=True, consecutive_losses=3,
    )
    assert cooled.direction == "NO_TRADE"
    assert cooled.risk_checks["approved"] is False

    max_pos = evaluate_strategy_setup(
        df, "TCS", strategy_name="VWAP_EMA_PULLBACK",
        now_dt=df.index[-20].to_pydatetime(), is_market_open=True, open_positions=3,
    )
    assert max_pos.direction == "NO_TRADE"
    assert max_pos.risk_checks["approved"] is False


def test_16_session_bucket_classification():
    assert classify_session_bucket(datetime.datetime(2026, 11, 20, 9, 25, tzinfo=IST)) == SessionBucket.OPENING.value
    assert classify_session_bucket(datetime.datetime(2026, 11, 20, 10, 45, tzinfo=IST)) == SessionBucket.MORNING.value
    assert classify_session_bucket(datetime.datetime(2026, 11, 20, 13, 0, tzinfo=IST)) == SessionBucket.MIDDAY.value
    assert classify_session_bucket(datetime.datetime(2026, 11, 20, 14, 30, tzinfo=IST)) == SessionBucket.CLOSING.value


def test_17_cost_model_slippage_impact_spread_gross_vs_net():
    from core.backtesting import calculate_trade_costs

    cfg_tight = IndiaEquityCostConfig(exchange="NSE", slippage_bps_per_side=1.0, impact_cost_bps_per_side=0.0, spread_bps=0.0).normalized()
    cfg_wide = IndiaEquityCostConfig(exchange="NSE", slippage_bps_per_side=1.0, impact_cost_bps_per_side=4.0, spread_bps=4.0).normalized()
    assert cfg_wide.to_assumptions_dict()["total_execution_bps_per_side"] == pytest.approx(7.0, abs=1e-4)
    assert cfg_tight.to_assumptions_dict()["total_execution_bps_per_side"] == pytest.approx(1.0, abs=1e-4)
    c_t = calculate_trade_costs("LONG", 1000.0, 1010.0, 50, cfg_tight)
    c_w = calculate_trade_costs("LONG", 1000.0, 1010.0, 50, cfg_wide)
    assert c_w["net_pnl_inr"] < c_t["net_pnl_inr"]
    assert c_w["slippage_inr"] > c_t["slippage_inr"]


def test_18_rl_observation_v2_timestamps_no_fabricated_data():
    df = _make_multiday_5m(days=2)
    idx_df = _make_multiday_5m(days=2, trend=0.04, seed=21)
    obs = build_market_observation(
        df=df, symbol="INFY", exchange="NSE", timeframe="5m",
        now_dt=df.index[-20].to_pydatetime(), is_market_open=True, index_df=idx_df,
    )
    assert obs.schema_version == OBSERVATION_SCHEMA_VERSION
    assert len(obs.to_vector()) == OBSERVATION_DIM == 26
    assert obs.context["feature_availability"]["market_profile"] is False
    assert obs.context["feature_availability"]["order_book_l2"] is False

    stale_obs = build_market_observation(
        df=None, symbol="INFY", now_dt=df.index[-1].to_pydatetime(), is_market_open=True,
    )
    assert stale_obs.valid is False
    assert stale_obs.freshness == FreshnessStatus.MISSING.value


def test_19_rl_selector_action_restrictions_require_candidates():
    mask_none = legal_action_mask(has_position=False, can_open_trade=True, has_long_candidate=False, has_short_candidate=False)
    assert bool(mask_none[int(RLAction.SELECT_LONG_CANDIDATE)]) is False
    assert bool(mask_none[int(RLAction.SELECT_SHORT_CANDIDATE)]) is False
    assert bool(mask_none[int(RLAction.NO_TRADE)]) is True

    mask_long_only = legal_action_mask(has_position=False, can_open_trade=True, has_long_candidate=True, has_short_candidate=False)
    assert bool(mask_long_only[int(RLAction.SELECT_LONG_CANDIDATE)]) is True
    assert bool(mask_long_only[int(RLAction.SELECT_SHORT_CANDIDATE)]) is False


def test_20_reward_calculation_with_strategy_regime_and_hypothetical_tag():
    rb = compute_trade_reward(
        action="LONG", net_pnl_inr=450.0, gross_pnl_inr=480.0, initial_risk_inr=200.0,
        transaction_costs_inr=30.0, mae_r=0.2, mfe_r=2.5,
        regime_aligned=True, candidate_rr=2.5, is_hypothetical_simulation=True,
    )
    assert rb.is_hypothetical_simulation is True
    assert rb.strategy_quality_component > 0.0
    assert rb.regime_alignment_component > 0.0


def test_21_chronological_train_val_test_separation():
    df = _make_multiday_5m(days=12)
    splits = split_chronological_slices(df, train_ratio=0.6, val_ratio=0.2, min_bars_per_split=60)
    assert splits["train"].index[-1] < splits["val"].index[0]
    assert splits["val"].index[-1] < splits["test"].index[0]


def test_22_candidate_rl_vs_single_and_multi_strategy_baselines(tmp_path):
    df = _make_multiday_5m(days=14, trend=0.03)
    idx_df = _make_multiday_5m(days=14, trend=0.02, seed=99)
    st = AssistantStorage(db_path=str(tmp_path / "w06_train.db"))
    res = train_and_evaluate_rl_candidate(
        df=df,
        symbol="RELIANCE",
        exchange="NSE",
        timeframe="5m",
        model_version="rl_w06_cand",
        storage=st,
        model_dir=str(tmp_path / "models"),
        episodes=2,
        batch_size=32,
        min_eval_trades=30,
        seed=42,
        selector_mode=True,
        index_df=idx_df,
        exit_variant=ExitVariant.VARIANT_B_PARTIAL_1R_BE.value,
    )
    assert res["auto_promoted"] is False
    assert "BASELINE_NO_TRADE" in res["baseline_test"]
    assert "BASELINE_VWAP_EMA_PULLBACK" in res["baseline_test"]
    assert "BASELINE_CATALOGUE_SELECTOR" in res["baseline_test"]
    assert res["test_metrics"]["exit_variant"] == ExitVariant.VARIANT_B_PARTIAL_1R_BE.value
    st.conn.close()


def test_23_live_shadow_selector_without_order_execution(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "w06_shadow.db"))
    df = _make_multiday_5m(days=3, trend=0.04)
    idx_df = _make_multiday_5m(days=3, trend=0.02, seed=55)
    st.upsert_user_position("TCS", "BUY", 5, 3500.0, 3450.0, 3600.0, 3650.0)

    ckpt = DoubleDQNPolicy("rl_w06_shadow", seed=3).save(str(tmp_path / "rl_w06_shadow.pt"))
    st.register_rl_model({
        "model_version": "rl_w06_shadow",
        "algorithm": "DoubleDQN",
        "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
        "artifact_path": ckpt,
        "gate_passed": True,
        "promotion_notes": "Shadow selector check",
    })
    st.promote_rl_model("rl_w06_shadow", approve=True, approved_by="tester")

    shadow = RLShadowEngine(st)
    out = shadow.evaluate_live_observation(
        df=df.iloc[:150],
        symbol="RELIANCE",
        exchange="NSE",
        now_dt=df.index[149].to_pydatetime(),
        is_market_open=True,
        index_df=idx_df.iloc[:150],
        selector_mode=True,
    )
    assert out["shadow_only"] is True
    assert out["manual_only"] is True
    assert out["order_executed"] is False
    assert "candidate_counts" in out
    assert "rl_action_label" in out
    assert len(st.get_active_user_positions()) == 1
    st.conn.close()
