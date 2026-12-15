"""
tests/test_ai_continuous_learning_v2.py — Comprehensive V2 verification suite for:
  1. Experience quality (nested indicator parsing, legacy repair, intrabar MAE/MFE, dedup_key, unfilled expiry).
  2. Reward shaping (friction, SL discipline, MFE giveback, NO_TRADE counterfactual neutral preservation).
  3. 7-state detailed market regime classification + backward-compatible primary regimes.
  4. Context-aware MistakeAnalysisEngine (separating controlled losses from execution/regime/friction mistakes).
  5. ai_learnings Knowledge Base lifecycle (DISCOVERED -> UNDER_REVIEW -> SHADOW_VALIDATED / self-REJECTED).
  6. DoubleDQN training with counterfactual NO_TRADE calibration, chronological OOS isolation & INSUFFICIENT_DATA gate.
  7. Scheduled POST_MARKET_EVAL pipeline, fixed daily_report SQL queries, PDF output & AI Learning API endpoints.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from core.daily_report import collect_daily_report_snapshot, generate_and_store_daily_report
from core.jobs import JobQueueService, JobType, execute_queued_job
from core.paper_trading import PaperPositionStatus, PaperTradingEngine
from core.rl.experience_adapter import extract_state_vector, normalize_observation_payload
from core.rl.intelligence import (
    KnowledgeBaseManager,
    MistakeAnalysisEngine,
    build_what_dhanvix_learned_today,
    run_daily_learning_intelligence_pipeline,
)
from core.rl.observation import OBSERVATION_DIM, OBSERVATION_SCHEMA_VERSION, build_market_observation
from core.rl.policy import TORCH_AVAILABLE
from core.rl.reward import compute_trade_reward
from core.rl.trainer import run_cloud_rl_training_cycle
from core.storage import AssistantStorage
from core.strategy_catalogue import ExitVariant
from core.strategy_engine import MarketRegime, classify_market_regime
from engine.orchestrator import MultiAgentOrchestrator

IST = ZoneInfo("Asia/Kolkata")


def _make_bars(
    start_dt: datetime.datetime,
    closes: list[float],
    opens: list[float] | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    volumes: list[float] | None = None,
    step_minutes: int = 5,
) -> pd.DataFrame:
    idx = [pd.Timestamp(start_dt + datetime.timedelta(minutes=step_minutes * i)) for i in range(len(closes))]
    opn = opens if opens is not None else [c - 0.4 for c in closes]
    hi = highs if highs is not None else [max(o, c) + 0.8 for o, c in zip(opn, closes)]
    lo = lows if lows is not None else [min(o, c) - 0.8 for o, c in zip(opn, closes)]
    vol = volumes if volumes is not None else [25_000.0] * len(closes)
    return pd.DataFrame({"Open": opn, "High": hi, "Low": lo, "Close": closes, "Volume": vol}, index=idx)


def _sample_setup(
    symbol: str = "RELIANCE",
    direction: str = "LONG",
    entry: float = 1000.0,
    sl: float = 990.0,
    t1: float = 1020.0,
    t2: float = 1030.0,
    data_ts: str = "2026-12-10T10:30:00+05:30",
    obs: dict | None = None,
) -> dict:
    return {
        "symbol": symbol,
        "exchange": "NSE",
        "timeframe": "5m",
        "strategy_id": "STRAT_04_INSIDE_CANDLE",
        "strategy_version": "1.0.0",
        "session_bucket": "MORNING",
        "market_regime": "TRENDING_UP",
        "direction": direction,
        "entry_trigger": entry,
        "entry_price": entry,
        "stop_loss": sl,
        "targets": [t1, t2],
        "exit_variant": ExitVariant.VARIANT_A_SINGLE_TARGET.value,
        "initial_size_fraction": 1.0,
        "data_timestamp": data_ts,
        "supporting_indicators": {"atr14": 5.0, "rsi14": 62.5, "vwap": 995.0},
        "canonical_observation": obs or {
            "symbol": symbol,
            "market_regime": "TRENDING_UP",
            "session_bucket": "MIDDAY",
            "indicators": {
                "rsi14": 62.5,
                "vwap": 995.0,
                "ema9": 1001.0,
                "ema21": 996.0,
                "atr14": 5.0,
                "rel_volume": 1.75,
                "supertrend_dir": 1.0,
                "cand_rr": 2.2,
            },
        },
    }


def _seed_exp(
    storage: AssistantStorage,
    did: str,
    *,
    symbol: str = "ADANIPOWER",
    strategy_id: str = "STRAT_03_5EMA_ALERT",
    regime: str = "TRENDING_UP",
    direction: str = "LONG",
    gross: float = 500.0,
    net: float = 470.0,
    costs: float = 30.0,
    r_mult: float = 1.1,
    mae_r: float = 0.35,
    mfe_r: float = 1.25,
    reward: float = 0.85,
    entry_ts: str = "2026-12-14T10:00:00+05:30",
    rsi: float = 58.0,
    vwap_z: float = 0.4,
    st_dir: float = 1.0,
    atr_norm: float = 0.4,
    followed_rules: int = 1,
) -> str:
    feat = {
        "ret_1": 0.01 if net > 0 else -0.01,
        "ret_3": 0.02 if net > 0 else -0.02,
        "ema9_21_z": 0.5 if st_dir > 0 else -0.5,
        "ema21_50_z": 0.4,
        "vwap_z": vwap_z,
        "rsi_norm": (rsi - 50.0) / 25.0,
        "atr_pct_norm": atr_norm,
        "rel_vol_norm": 0.5,
        "supertrend_dir": st_dir,
        "regime_code": 1.0 if regime == "TRENDING_UP" else (-1.0 if regime == "TRENDING_DOWN" else 0.0),
        "cand_rr_norm": 0.4,
    }
    obs = {
        "schema_version": OBSERVATION_SCHEMA_VERSION,
        "feature_dict": feat,
        "indicators": {"rsi14": rsi, "atr14": 4.0, "vwap": 500.0, "rel_volume": 1.5, "supertrend_dir": st_dir},
        "context": {"detailed_regime": regime, "regime": regime},
    }
    res_did = storage.record_rl_decision({
        "decision_id": did,
        "symbol": symbol,
        "exchange": "NSE",
        "timeframe": "5m",
        "mode": "PAPER",
        "model_version": "rule_v1",
        "strategy_id": strategy_id,
        "strategy_context": f"{strategy_id} ({direction})",
        "market_regime": regime,
        "observation": obs,
        "selected_action": direction,
        "entry_price": 500.0,
        "stop_loss": 495.0,
        "target_1": 510.0,
        "qty_shares": 20,
        "entry_timestamp": entry_ts,
        "dedup_key": f"PAPER|{did}",
        "followed_rules": followed_rules,
    })
    storage.finalize_rl_experience(
        decision_id=res_did,
        outcome_status="TARGET_1" if net > 0 else "STOP_LOSS",
        exit_price=508.0 if net > 0 else 495.0,
        exit_timestamp=entry_ts,
        exit_reason="TARGET_1" if net > 0 else "STOP_LOSS",
        gross_pnl_inr=gross,
        net_pnl_inr=net,
        transaction_costs_inr=costs,
        mae_r=mae_r,
        mfe_r=mfe_r,
        r_multiple=r_mult,
        followed_rules=followed_rules,
        reward_components={},
        final_reward=reward,
    )
    return res_did


def test_01_experience_creation_nested_indicators_repair_and_mae_mfe(tmp_path):
    st = AssistantStorage(str(tmp_path / "v2_exp.db"))

    # 1. Nested indicator payload produces valid non-zero 26-dim state vector
    nested_obs = {
        "symbol": "HDFCBANK",
        "market_regime": "TRENDING_UP",
        "indicators": {"rsi14": 68.0, "vwap": 1600.0, "ema9": 1620.0, "ema21": 1605.0, "atr14": 8.0, "rel_volume": 2.1, "supertrend_dir": 1},
    }
    norm = normalize_observation_payload(nested_obs, market_regime="TRENDING_UP", entry_price=1616.0)
    assert norm["feature_dict"]["rsi_norm"] == pytest.approx((68.0 - 50.0) / 25.0, abs=1e-4)
    assert norm["feature_dict"]["regime_code"] == pytest.approx(1.0, abs=1e-4)
    vec = extract_state_vector(norm)
    assert vec.shape == (OBSERVATION_DIM,)
    assert float(np.abs(vec).sum()) > 1.5

    # 2. Legacy broken 0.0 observation row is repaired idempotently without losing historical row
    st.record_rl_decision({
        "decision_id": "legacy_zero_1",
        "symbol": "INFY",
        "exchange": "NSE",
        "timeframe": "5m",
        "mode": "PAPER",
        "model_version": "legacy",
        "strategy_id": "STRAT_01",
        "market_regime": "TRENDING_DOWN",
        "observation": {"indicators": {"rsi14": 30.0, "atr14": 5.0, "vwap": 1500.0, "rel_volume": 1.6, "supertrend_dir": -1}},
        "selected_action": "SHORT",
        "entry_price": 1490.0,
    })
    # Simulate a pre-upgrade legacy DB blob where feature_dict had all zeros despite intact indicators
    with st.lock:
        legacy_blob = json.dumps({
            "symbol": "INFY",
            "market_regime": "TRENDING_DOWN",
            "feature_dict": {"rsi_norm": 0.0, "regime_code": 0.0, "atr_pct_norm": 0.0, "rel_vol_norm": 0.0},
            "indicators": {"rsi14": 30.0, "atr14": 5.0, "vwap": 1500.0, "rel_volume": 1.6, "supertrend_dir": -1},
        })
        st.conn.execute("UPDATE rl_experiences SET observation_json = ? WHERE decision_id = ?", (legacy_blob, "legacy_zero_1"))
        st.conn.commit()
    rep = st.migrate_repair_rl_experiences()
    assert rep["repaired_observations"] >= 1
    repaired_row = [r for r in st.get_rl_experiences(limit=20) if r["decision_id"] == "legacy_zero_1"][0]
    assert repaired_row["observation"]["feature_dict"]["rsi_norm"] == pytest.approx(-0.8, abs=1e-3)
    assert repaired_row["observation"]["feature_dict"]["regime_code"] == pytest.approx(-1.0, abs=1e-3)

    # 3. Full PaperTradingEngine lifecycle records intrabar mae_r & mfe_r into finalized rl_experiences
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 12, 10, 10, 30, tzinfo=IST)
    pe.submit_simulated_entry(_sample_setup(entry=1000.0, sl=990.0, t1=1020.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True, immediate_fill=True)
    # Bar 1 dips to 994 (0.6R MAE), Bar 2 hits 1022 (target)
    b1 = _make_bars(t0 + datetime.timedelta(minutes=5), [997.0], opens=[1000.0], highs=[1004.0], lows=[994.0])
    pe.process_market_bars("RELIANCE", b1, now_dt=b1.index[-1].to_pydatetime())
    b2 = _make_bars(t0 + datetime.timedelta(minutes=10), [1021.0], opens=[998.0], highs=[1023.0], lows=[997.0])
    pe.process_market_bars("RELIANCE", b2, now_dt=b2.index[-1].to_pydatetime())

    fin = [r for r in st.get_rl_experiences(limit=20, status="FINALIZED") if r["symbol"] == "RELIANCE"]
    assert len(fin) == 1
    assert fin[0]["mae_r"] >= 0.55
    assert fin[0]["mfe_r"] >= 2.0
    assert fin[0]["strategy_id"] == "STRAT_04_INSIDE_CANDLE"
    assert fin[0]["validity_status"] == "TRAINABLE"
    st.conn.close()


def test_02_duplicate_prevention_and_expired_unfilled_cleanup(tmp_path):
    st = AssistantStorage(str(tmp_path / "v2_dedup.db"))
    payload = {
        "decision_id": "dup_1",
        "symbol": "TCS",
        "exchange": "NSE",
        "timeframe": "5m",
        "mode": "PAPER",
        "model_version": "rule_v1",
        "strategy_id": "STRAT_02",
        "market_regime": "RANGING",
        "observation": {"feature_dict": {"rsi_norm": 0.1}},
        "selected_action": "LONG",
        "entry_price": 3800.0,
        "dedup_key": "PAPER|NSE|TCS|5m|LONG|STRAT_02|2026-12-10T10:15:00",
    }
    id1 = st.record_rl_decision(payload)
    id2 = st.record_rl_decision({**payload, "decision_id": "dup_2"})
    assert id1 == id2 == "dup_1"
    assert len([r for r in st.get_rl_experiences(limit=50) if r["symbol"] == "TCS"]) == 1

    # Pending unfilled entry that expires across max_pending_bars=3 MUST NOT stay OPEN in rl_experiences
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 12, 10, 10, 30, tzinfo=IST)
    pe.submit_simulated_entry(_sample_setup(symbol="SBIN", entry=800.0, sl=792.0, t1=816.0, data_ts=t0.isoformat()), now_dt=t0, is_market_open=True, immediate_fill=False)
    untouched = _make_bars(
        t0 + datetime.timedelta(minutes=5),
        [810.0, 811.0, 812.0, 813.0],
        opens=[809.0] * 4,
        highs=[814.0] * 4,
        lows=[807.0] * 4,
    )
    pe.process_market_bars("SBIN", untouched, exchange="NSE", now_dt=untouched.index[-1].to_pydatetime())
    sbin_exps = [r for r in st.get_rl_experiences(limit=20) if r["symbol"] == "SBIN"]
    assert len(sbin_exps) == 1
    assert sbin_exps[0]["status"] == "FINALIZED"
    assert sbin_exps[0]["outcome_status"] == "PENDING_EXPIRED"
    assert sbin_exps[0]["validity_status"] == "INVALID"
    assert "ORDER_NOT_FILLED" in (sbin_exps[0].get("validity_reason") or "")
    trainable_sbin = [r for r in st.get_rl_experiences(limit=20, status="FINALIZED", validity_status="TRAINABLE") if r["symbol"] == "SBIN"]
    assert trainable_sbin == []
    st.conn.close()


def test_03_reward_shaping_penalizes_friction_giveback_and_sl_violation():
    clean_win = compute_trade_reward(
        action="LONG", gross_pnl_inr=2050.0, net_pnl_inr=1980.0,
        initial_risk_inr=1000.0, transaction_costs_inr=70.0, mae_r=0.25, mfe_r=2.1, regime_aligned=True,
    )
    giveback_win = compute_trade_reward(
        action="LONG", gross_pnl_inr=250.0, net_pnl_inr=180.0,
        initial_risk_inr=1000.0, transaction_costs_inr=70.0, mae_r=0.35, mfe_r=2.0, regime_aligned=True,
    )
    sl_slip_loss = compute_trade_reward(
        action="LONG", gross_pnl_inr=-1400.0, net_pnl_inr=-1480.0,
        initial_risk_inr=1000.0, transaction_costs_inr=80.0, mae_r=1.45, mfe_r=0.1, regime_aligned=False,
    )
    no_trade = compute_trade_reward(action="NO_TRADE", risk_violation=True, skipped_favorable_r=0.1)

    assert clean_win.final_reward > giveback_win.final_reward > 0.0
    assert sl_slip_loss.final_reward < -1.2
    assert no_trade.final_reward == 0.0


def test_04_seven_state_market_regime_classification():
    start = datetime.datetime(2026, 12, 1, 9, 15, tzinfo=IST)
    n = 45

    # Uptrend bars
    closes_up = [100.0 + i * 0.6 for i in range(n)]
    df_up = _make_bars(start, closes_up, volumes=[30_000.0] * n)
    e9 = df_up["Close"].ewm(span=9, adjust=False).mean()
    e21 = df_up["Close"].ewm(span=21, adjust=False).mean()
    atr = pd.Series([0.8] * n, index=df_up.index)
    assert classify_market_regime(df_up, n - 1, e9, e21, atr, 1.2, detailed=False) == MarketRegime.TRENDING_UP.value

    # Breakout bar punching cleanly above recent consolidation high with 2x relative volume
    closes_bo = [100.0] * (n - 1) + [103.5]
    opens_bo = [99.8] * (n - 1) + [100.1]
    highs_bo = [100.9] * (n - 1) + [103.8]
    lows_bo = [99.4] * (n - 1) + [100.0]
    df_bo = _make_bars(start, closes_bo, opens=opens_bo, highs=highs_bo, lows=lows_bo, volumes=[20_000.0] * (n - 1) + [45_000.0])
    e9_b = df_bo["Close"].ewm(span=9, adjust=False).mean()
    e21_b = df_bo["Close"].ewm(span=21, adjust=False).mean()
    atr_b = pd.Series([1.8] * n, index=df_bo.index)
    assert classify_market_regime(df_bo, n - 1, e9_b, e21_b, atr_b, 2.0, detailed=True) == MarketRegime.BREAKOUT.value

    # Low volatility narrow ranging bar (flat close avoids oscillating EMAs into REVERSAL)
    closes_lv = [100.0] * n
    df_lv = _make_bars(start, closes_lv, opens=closes_lv, highs=[100.05] * n, lows=[99.95] * n, volumes=[25_000.0] * n)
    e9_lv = df_lv["Close"].ewm(span=9, adjust=False).mean()
    e21_lv = df_lv["Close"].ewm(span=21, adjust=False).mean()
    atr_lv = pd.Series([0.15] * n, index=df_lv.index)
    assert classify_market_regime(df_lv, n - 1, e9_lv, e21_lv, atr_lv, 1.0, detailed=True) == MarketRegime.LOW_VOLATILITY.value

    # High volatility bar
    atr_hv = pd.Series([3.5] * n, index=df_up.index)
    assert classify_market_regime(df_up, n - 1, e9, e21, atr_hv, 1.5, detailed=True) == MarketRegime.HIGH_VOLATILITY.value

    # Reversal check via oversold bullish reversal bounce inside downtrend without triggering HIGH_VOLATILITY
    closes_rev = [110.0 - i * 0.25 for i in range(n - 1)] + [101.5]
    opens_rev = [c + 0.05 for c in closes_rev[:-1]] + [100.0]
    df_rev = _make_bars(
        start, closes_rev, opens=opens_rev,
        highs=[max(o, c) + 0.15 for o, c in zip(opens_rev, closes_rev)],
        lows=[min(o, c) - 0.15 for o, c in zip(opens_rev, closes_rev)],
        volumes=[25_000.0] * n,
    )
    e9_r = df_rev["Close"].ewm(span=9, adjust=False).mean()
    e21_r = df_rev["Close"].ewm(span=21, adjust=False).mean()
    atr_r = pd.Series([1.5] * n, index=df_rev.index)
    rsi_r = pd.Series([28.0] * n, index=df_rev.index)
    assert classify_market_regime(df_rev, n - 1, e9_r, e21_r, atr_r, 1.1, detailed=True, rsi=rsi_r) == MarketRegime.REVERSAL.value

    # build_market_observation includes detailed_regime & stays backward compatible
    obs = build_market_observation(df_up, symbol="RELIANCE", bar_idx=n - 1, now_dt=df_up.index[-1].to_pydatetime(), is_market_open=True)
    assert obs.context["detailed_regime"] in tuple(m.value for m in MarketRegime)


def test_05_mistake_analysis_engine_distinguishes_controlled_loss_from_mistakes(tmp_path):
    st = AssistantStorage(str(tmp_path / "v2_mistakes.db"))
    eng = MistakeAnalysisEngine()

    _seed_exp(st, "m_win", net=400.0, r_mult=1.2, mae_r=0.2, mfe_r=1.3)
    _seed_exp(st, "m_clean_loss", gross=-200.0, net=-220.0, costs=20.0, r_mult=-1.0, mae_r=1.0, mfe_r=0.35, reward=-1.02)
    _seed_exp(st, "m_fric", gross=25.0, net=-15.0, costs=40.0, r_mult=-0.1, mae_r=0.4, mfe_r=0.2, reward=-0.15)
    _seed_exp(st, "m_reg", regime="TRENDING_DOWN", direction="LONG", gross=-300.0, net=-325.0, costs=25.0, r_mult=-1.0, st_dir=-1.0, reward=-1.05)
    _seed_exp(st, "m_chase", gross=-250.0, net=-275.0, costs=25.0, r_mult=-1.0, vwap_z=2.4, rsi=78.0, reward=-1.02)
    _seed_exp(st, "m_tight_sl", gross=-180.0, net=-205.0, costs=25.0, r_mult=-0.9, mae_r=1.0, mfe_r=0.95, reward=-0.95)

    res = eng.analyze_and_persist_all(st)
    assert res["total_analyzed"] == 6
    by_id = {r["decision_id"]: r for r in st.list_trade_mistake_analyses(limit=20)}

    assert by_id["m_win"]["mistake_category"] == "CLEAN_WINNER"
    assert by_id["m_clean_loss"]["mistake_category"] == "CLEAN_LOSS_CONTROLLED"
    assert by_id["m_clean_loss"]["attribution_source"] == "EXPECTED_RISK"
    assert by_id["m_fric"]["mistake_category"] == "FRICTION_EROSION"
    assert by_id["m_reg"]["mistake_category"] == "REGIME_MISMATCH"
    assert by_id["m_chase"]["mistake_category"] == "LATE_CHASE"
    assert by_id["m_tight_sl"]["mistake_category"] == "TIGHT_STOP_REVERSAL"
    st.conn.close()


def test_06_knowledge_base_discovery_validation_and_self_rejection(tmp_path):
    st = AssistantStorage(str(tmp_path / "v2_kb.db"))
    # Seed 14 adverse TRENDING_UP trades for STRAT_03_5EMA_ALERT -> UNDER_REVIEW (never APPROVED!)
    for i in range(14):
        _seed_exp(
            st, f"adv_{i}",
            strategy_id="STRAT_03_5EMA_ALERT",
            regime="TRENDING_UP",
            gross=-150.0, net=-175.0, costs=25.0, r_mult=-0.85, reward=-0.9,
            entry_ts=f"2026-12-10T10:{10 + i:02d}:00+05:30",
        )

    kb = KnowledgeBaseManager(st, min_discover=5, min_review=12, min_validate=30)
    kb.refresh_learnings("2026-12-10")
    recs = {r["learning_id"]: r for r in st.list_ai_learnings(limit=50)}
    sr_key = "LRN_SR_STRAT_03_5EMA_ALERT_TRENDING_UP"
    assert sr_key in recs
    assert recs[sr_key]["status"] == "UNDER_REVIEW"

    # Now seed 15 contradicting positive RESOLVED shadow signals -> hypothesis MUST self-reject!
    for i in range(15):
        sid = f"sh_contra_{i}"
        st.record_shadow_signal({
            "signal_id": sid,
            "created_ist": f"2026-12-11T10:{10 + i:02d}:00+05:30",
            "exchange": "NSE",
            "symbol": "TCS",
            "timeframe": "5m",
            "strategy_id": "STRAT_03_5EMA_ALERT",
            "strategy_version": "1.0.0",
            "market_regime": "TRENDING_UP",
            "session_bucket": "MORNING",
            "decision": "LONG",
            "entry_trigger": 1000.0,
            "stop_loss": 990.0,
            "target_1": 1020.0,
            "data_provider": "yfinance",
            "data_timestamp": "2026-12-11T10:10:00+05:30",
            "data_freshness": "FRESH",
            "validation_status": "ELIGIBLE",
        })
        st.finalize_shadow_outcome({
            "signal_id": sid,
            "evaluation_status": "RESOLVED",
            "outcome_label": "TARGET_1",
            "gross_pnl_inr": 450.0,
            "charges_inr": 15.0,
            "slippage_inr": 10.0,
            "net_pnl_inr": 425.0,
            "realized_r": 1.6,
            "reward_final": 1.4,
        })

    kb.refresh_learnings("2026-12-11")
    recs2 = {r["learning_id"]: r for r in st.list_ai_learnings(limit=50)}
    assert recs2[sr_key]["status"] == "REJECTED"
    assert recs2[sr_key]["validation_status"] == "CONTRADICTED_BY_SHADOW"

    # Seed >=32 consistent negative paper + >=15 confirming negative shadow for STRAT_05_ORB -> SHADOW_VALIDATED (NOT APPROVED)
    for i in range(32):
        _seed_exp(
            st, f"orb_{i}",
            strategy_id="STRAT_05_ORB",
            regime="RANGING",
            gross=-120.0, net=-145.0, costs=25.0, r_mult=-0.8, reward=-0.85,
            entry_ts=f"2026-12-12T{9 + (i // 3):02d}:{(i % 3) * 15 + 15:02d}:00+05:30",
        )
    for i in range(15):
        sid = f"sh_conf_{i}"
        st.record_shadow_signal({
            "signal_id": sid, "created_ist": f"2026-12-12T11:{i:02d}:00+05:30", "exchange": "NSE",
            "symbol": "INFY", "timeframe": "5m", "strategy_id": "STRAT_05_ORB", "strategy_version": "1.0.0",
            "market_regime": "RANGING", "session_bucket": "MIDDAY", "decision": "LONG",
            "entry_trigger": 1500.0, "stop_loss": 1485.0, "target_1": 1530.0,
            "data_provider": "yfinance", "data_timestamp": "2026-12-12T11:00:00+05:30",
            "data_freshness": "FRESH", "validation_status": "ELIGIBLE",
        })
        st.finalize_shadow_outcome({
            "signal_id": sid, "evaluation_status": "RESOLVED", "outcome_label": "STOP_LOSS",
            "gross_pnl_inr": -300.0, "charges_inr": 15.0, "slippage_inr": 10.0,
            "net_pnl_inr": -325.0, "realized_r": -1.0, "reward_final": -1.05,
        })

    kb.refresh_learnings("2026-12-12")
    recs3 = {r["learning_id"]: r for r in st.list_ai_learnings(limit=50)}
    assert recs3["LRN_SR_STRAT_05_ORB_RANGING"]["status"] == "SHADOW_VALIDATED"
    assert st.get_active_rl_model() is None
    st.conn.close()


@pytest.mark.skipif(not TORCH_AVAILABLE, reason="PyTorch required for DoubleDQN training tests")
def test_07_rl_training_no_trade_learning_insufficient_data_gate_and_oos_isolation(tmp_path):
    st = AssistantStorage(str(tmp_path / "v2_rl_train.db"))
    # Seed 24 chronological PAPER experiences (mix of trending winners and counter-regime losers)
    for i in range(24):
        is_win = (i % 2 == 0)
        _seed_exp(
            st, f"tr_{i}",
            direction="LONG" if i % 3 != 0 else "SHORT",
            regime="TRENDING_DOWN" if is_win else "TRENDING_UP",
            gross=420.0 if is_win else -260.0,
            net=390.0 if is_win else -290.0,
            costs=30.0,
            r_mult=1.2 if is_win else -1.0,
            reward=1.05 if is_win else -1.05,
            entry_ts=f"2026-12-{1 + (i // 4):02d}T{10 + (i % 4):02d}:15:00+05:30",
            rsi=64.0 if is_win else 76.0,
            vwap_z=0.5 if is_win else 2.2,
        )

    res = run_cloud_rl_training_cycle(
        st,
        force=True,
        dev_override=True,
        min_experiences=12,
        epochs=6,
        model_dir=str(tmp_path / "models"),
    )
    assert res["status"] == "COMPLETED"
    assert res["auto_promoted"] is False
    assert (res["train_metrics"].get("learning_curve") or {}).get("counterfactual_no_trade_added", 0) > 0
    assert (res["val_metrics"].get("no_trade_baseline") or {}).get("expectancy_r") == 0.0
    assert res["val_metrics"].get("walk_forward", {}).get("folds", 0) >= 1

    # Registered model with < min_oos_trades MUST be labeled INSUFFICIENT_DATA & blocked from promotion
    models = st.get_rl_models(limit=10)
    assert len(models) == 1
    assert models[0]["status"] == "INSUFFICIENT_DATA"
    assert models[0]["gate_passed"] is False
    with pytest.raises(ValueError, match="did not pass"):
        st.promote_rl_model(models[0]["model_version"], approve=True, approved_by="tester")
    st.conn.close()


def test_08_scheduler_daily_report_sql_fixes_and_api_endpoints(tmp_path, monkeypatch):
    import web_server

    st = AssistantStorage(str(tmp_path / "v2_report_api.db"))
    monkeypatch.setattr(web_server.ORCH, "storage", st)
    monkeypatch.setattr("core.daily_report.DATA_DIR", tmp_path)

    rdate = "2026-12-14"
    # Populate tables that previously caused silent daily_report SQL errors:
    # 1. paper_positions (uses position_id, charges_inr, slippage_inr, fill_entry_price, last_mark_price, qty_initial)
    st.create_paper_position({
        "position_id": "pp_1", "account_id": "default_paper", "signal_id": "s_1",
        "exchange": "NSE", "symbol": "ADANIPOWER", "strategy_id": "STRAT_03_5EMA_ALERT",
        "direction": "SHORT", "status": "CLOSED", "trigger_price": 500.0,
        "fill_entry_price": 500.0, "last_mark_price": 490.0, "qty_initial": 20, "qty_remaining": 0,
        "initial_sl": 510.0, "current_sl": 510.0, "target_1": 485.0, "target_2": 475.0,
        "gross_pnl_inr": 200.0, "charges_inr": 12.0, "slippage_inr": 8.0,
        "net_pnl_inr": 180.0, "r_multiple": 0.9, "opened_ist": f"{rdate}T10:00:00+05:30",
        "closed_ist": f"{rdate}T11:30:00+05:30", "exit_reason": "TARGET_1",
    })
    # 2. rl_models & rl_oos_evaluations (no integer id PK!)
    st.register_rl_model({
        "model_version": "rl_v_test", "gate_passed": False,
        "promotion_notes": "INSUFFICIENT_DATA: test sample",
    })
    st.record_oos_evaluation(
        model_version="rl_v_test",
        dataset_hash="abc123",
        test_trades=5,
        expectancy_r=-0.2,
        bootstrap_ci_low=-0.45,
        notes="test sample",
    )
    # 3. monitored_picks & failed background_jobs (previously used invalid columns rank / error_text / ORDER BY id)
    st.upsert_monitored_picks(rdate, [{
        "symbol": "RELIANCE", "direction": "LONG", "entry": 1300.0,
        "sl": 1285.0, "t1": 1330.0, "t2": 1350.0, "rr": 2.0, "ltp": 1301.0,
    }])
    st.conn.execute(
        "INSERT INTO background_jobs (job_id, job_type, status, available_after_epoch, last_error, created_ist, updated_ist) VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("job_err_1", "SCAN", "FAILED", 0.0, "sample timeout", f"{rdate}T10:00:00+05:30", f"{rdate}T10:01:00+05:30"),
    )
    st.conn.commit()

    # 4. Experiences for POST_MARKET_EVAL pipeline
    for i in range(6):
        _seed_exp(st, f"e_{i}", net=-150.0, r_mult=-0.8, reward=-0.85, entry_ts=f"{rdate}T10:{10 + i:02d}:00+05:30")

    orch = MultiAgentOrchestrator(storage=st)
    # Run scheduled POST_MARKET_EVAL job (mock scanner tracker lightly)
    monkeypatch.setattr(orch, "monitor_validation_positions", lambda: {"shadow_resolved": 0, "paper_transitions": 0})
    monkeypatch.setattr(orch, "run_planner_tracked", lambda mode: {"ok": True, "summary": f"{mode} OK"})
    j_res = execute_queued_job({"job_id": "pm_1", "job_type": JobType.POST_MARKET_EVAL, "payload": {}}, orch)
    assert isinstance(j_res, str) and "Post-market eval complete" in j_res
    assert len(st.list_ai_learnings(limit=20)) >= 1
    assert len(st.get_rl_experiences(limit=20, status="FINALIZED")) == 6

    # Generate snapshot & PDF cleanly with zero SQL errors
    snap = collect_daily_report_snapshot(st, report_date=rdate, trigger_mode="MANUAL")
    assert snap["paper_trading"]["charges_and_slippage_inr"] == pytest.approx(20.0, abs=1e-2)
    assert snap["paper_trading"]["trades_table"][0]["entry"] == 500.0
    assert snap["paper_trading"]["trades_table"][0]["exit"] == 490.0
    assert snap["paper_trading"]["trades_table"][0]["qty"] == 20
    assert len(snap["top_3_picks"]) == 1
    assert len(snap["daily_issues"]) == 1
    assert "what_dhanvix_learned_today" in snap and snap["what_dhanvix_learned_today"]["counts"]["finalized_experiences"] == 6

    rep = generate_and_store_daily_report(st, report_date=rdate, trigger_mode="MANUAL", force=True)
    assert rep["status"] in ("COMPLETED", "COMPLETED_WITH_WARNINGS")

    # Verify API endpoints
    client = TestClient(web_server.app)
    r_sum = client.get("/api/ai-learning/summary")
    assert r_sum.status_code == 200
    body = r_sum.json()
    assert body["ok"] is True
    assert body["safety"] == {"allow_live_orders": False, "auto_execute": False}
    assert "knowledge_tiers" in body["summary"]
    assert "strategy_regime_matrix" in body["matrix"]

    r_ref = client.post("/api/ai-learnings/refresh")
    assert r_ref.status_code == 200
    assert r_ref.json()["ok"] is True

    r_gov = client.get("/api/rl/models")
    assert r_gov.status_code == 200
    assert "what_dhanvix_learned_today" in r_gov.json()
    st.conn.close()


def test_09_risk_1_25_pct_sl_cushion_and_predictive_calibration(tmp_path):
    from agents.risk_agent import RiskAgent
    from config import settings
    from core.predictions.models import train_evaluate_and_forecast
    from core.strategy_catalogue_rules import evaluate_catalogue_strategy_at_bar

    assert settings.trading.ALLOW_LIVE_ORDERS is False
    assert settings.trading.AUTO_EXECUTE is False
    assert settings.trading.MAX_RISK_PER_TRADE_PCT == pytest.approx(1.25)
    assert settings.backtest.RISK_PER_TRADE_PCT == pytest.approx(1.25)

    # RiskAgent must honor 1.25% (₹1,250 on ₹1,00,000) rather than clamping down to 1.0%
    ra = RiskAgent()
    res = ra.evaluate_trade(
        symbol="RELIANCE",
        direction="LONG",
        entry_price=500.0,
        stop_loss=495.0,
        target_1=515.0,
        atr=3.5,
        capital_inr=100_000.0,
        enforce_time_rules=False,
    )
    assert res.data["approved"] is True
    assert res.data["position_size_shares"] == 200  # capped by capital 100k//500=200 while 1.25% allows up to 250 on 5pt SL
    # Test risk-bound sizing specifically (10pt SL -> 1.25% = 125 sh vs 1.0% = 100 sh)
    res2 = ra.evaluate_trade(
        symbol="SBIN",
        direction="LONG",
        entry_price=500.0,
        stop_loss=490.0,
        target_1=530.0,
        atr=6.0,
        capital_inr=100_000.0,
        enforce_time_rules=False,
    )
    assert res2.data["approved"] is True
    assert res2.data["position_size_shares"] == 125
    assert res2.data["risk_amount_inr"] == pytest.approx(1250.0, abs=1.0)

    # STRAT_03_5EMA_ALERT defaults to VARIANT_B_PARTIAL_1R_BE + >=0.65 ATR stop buffer
    start = datetime.datetime(2026, 12, 10, 9, 15, tzinfo=IST)
    n = 35
    closes = [1000.0] * (n - 3) + [1008.0, 1020.0, 1011.0]
    opens = [999.5] * (n - 3) + [1004.0, 1018.0, 1016.0]
    highs = [1001.2] * (n - 3) + [1009.0, 1022.0, 1018.0]
    lows = [998.5] * (n - 3) + [1003.0, 1016.0, 1010.0]
    df_s = _make_bars(start, closes, opens=opens, highs=highs, lows=lows)
    vw = df_s["Close"].expanding().mean()
    e5 = df_s["Close"].ewm(span=5, adjust=False).mean()
    e9 = df_s["Close"].ewm(span=9, adjust=False).mean()
    e21 = df_s["Close"].ewm(span=21, adjust=False).mean()
    rsi = pd.Series([55.0] * n, index=df_s.index)
    atr = (df_s["High"] - df_s["Low"]).rolling(14, min_periods=1).mean()
    avg_v = df_s["Volume"].rolling(20, min_periods=1).mean()
    s03 = evaluate_catalogue_strategy_at_bar("STRAT_03_5EMA_ALERT", df_s, n - 1, vw, e5, e9, e21, rsi, atr, avg_v)
    assert s03["direction"] == "SHORT"
    assert s03["exit_variant"] == ExitVariant.VARIANT_B_PARTIAL_1R_BE.value

    # Predictive model emits independent 50/80/90 conformal scales + non-degenerate Step-1 prediction
    rng = np.random.default_rng(7)
    p_bars = 140
    p_idx = pd.date_range(end=pd.Timestamp("2026-12-14 15:15:00", tz=IST), periods=p_bars, freq="15min")
    pxs = [1000.0]
    for i in range(1, p_bars):
        pxs.append(max(100.0, pxs[-1] * (1.0 + float(rng.normal(0.0004, 0.004)))))
    df_p = pd.DataFrame(
        {
            "Open": [pxs[max(0, i - 1)] for i in range(p_bars)],
            "High": [c * 1.003 for c in pxs],
            "Low": [c * 0.997 for c in pxs],
            "Close": pxs,
            "Volume": [50_000.0] * p_bars,
        },
        index=p_idx,
    )
    fc = train_evaluate_and_forecast("RELIANCE", df_p, timeframe="15m", horizon=8)
    assert fc["ok"] is True
    assert fc["model_meta"]["feature_schema_version"] == "1.1.0"
    assert "conf_scale_50" in fc["model_meta"]["params"]
    assert "conf_scale_90" in fc["model_meta"]["params"]
    assert fc["model_meta"]["params"]["conf_scale_50"] <= fc["model_meta"]["params"]["conf_scale_80"] <= fc["model_meta"]["params"]["conf_scale_90"]
