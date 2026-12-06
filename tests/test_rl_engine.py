"""Comprehensive 15-test suite for DHANVIX WORK 05: Reinforcement Learning Intelligence Engine."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from core.backtesting import IndiaEquityCostConfig
from core.rl import (
    ACTION_NAMES,
    DoubleDQNPolicy,
    NoTradeBaselinePolicy,
    OBSERVATION_DIM,
    OBSERVATION_SCHEMA_VERSION,
    RLAction,
    RLShadowEngine,
    RewardConfig,
    RuleStrategyBaselinePolicy,
    CashEquityTradingEnv,
    build_market_observation,
    compute_trade_reward,
    legal_action_mask,
    split_chronological_slices,
    train_and_evaluate_rl_candidate,
)
from core.storage import AssistantStorage
from core.strategy_engine import SHORT_CASH_CONSTRAINT
from engine.orchestrator import MultiAgentOrchestrator

IST = ZoneInfo("Asia/Kolkata")


def _build_multiday_5m(days: int = 24, trend: float = 0.0) -> pd.DataFrame:
    """Build chronological NSE 5m multi-day OHLCV bars over weekdays only."""
    idx_list: list[pd.Timestamp] = []
    day = datetime(2026, 10, 5, 9, 15, tzinfo=IST)
    added = 0
    while added < days:
        if day.weekday() < 5:
            cur = day
            end_d = day.replace(hour=15, minute=25)
            while cur <= end_d:
                idx_list.append(pd.Timestamp(cur))
                cur += timedelta(minutes=5)
            added += 1
        day += timedelta(days=1)

    n = len(idx_list)
    x = np.linspace(0, 14 * np.pi, n)
    wave = 1000.0 + 18.0 * np.sin(x) + np.linspace(0.0, trend * n, n)
    rows = []
    for i, c in enumerate(wave):
        o = wave[i - 1] if i > 0 else c - 0.5
        h = max(o, c) + 2.1
        l = min(o, c) - 2.0
        rows.append(
            {
                "Open": round(float(o), 2),
                "High": round(float(h), 2),
                "Low": round(float(l), 2),
                "Close": round(float(c), 2),
                "Volume": float(22_000 + (i % 5) * 3_500),
            }
        )
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx_list, tz=IST))


def test_01_observation_generation():
    df = _build_multiday_5m(days=4, trend=0.05)
    obs = build_market_observation(
        df=df,
        symbol="RELIANCE",
        exchange="NSE",
        timeframe="5m",
        is_market_open=True,
        position_side=None,
        capital_inr=100_000.0,
    )
    assert obs.valid is True
    assert obs.schema_version == OBSERVATION_SCHEMA_VERSION
    vec = obs.to_vector()
    assert vec.shape == (OBSERVATION_DIM,)
    assert np.all(np.isfinite(vec))
    assert obs.symbol == "RELIANCE"
    assert obs.exchange == "NSE"
    assert obs.feature_dict["position_side"] == 0.0
    assert obs.market_regime in ("TRENDING_UP", "TRENDING_DOWN", "RANGING", "HIGH_VOLATILITY", "LOW_LIQUIDITY")


def test_02_feature_timestamp_integrity():
    df = _build_multiday_5m(days=3)
    bar_idx = 110
    bar_dt = df.index[bar_idx].to_pydatetime()
    future_news = [
        {"ts_epoch": (bar_dt + timedelta(minutes=15)).timestamp(), "sentiment": "BULLISH", "strength": 5},
    ]
    past_news = [
        {"ts_epoch": (bar_dt - timedelta(minutes=15)).timestamp(), "sentiment": "BEARISH", "strength": 5},
    ]

    obs_future = build_market_observation(
        df=df, symbol="TCS", bar_idx=bar_idx, now_dt=bar_dt, is_market_open=True, news_items=future_news
    )
    obs_past = build_market_observation(
        df=df, symbol="TCS", bar_idx=bar_idx, now_dt=bar_dt, is_market_open=True, news_items=past_news
    )
    assert obs_future.observation_timestamp == bar_dt.isoformat(timespec="seconds")
    assert obs_future.feature_dict["news_bias_norm"] == 0.0  # Future news ignored
    assert obs_past.feature_dict["news_bias_norm"] < 0.0     # Prior timestamped news included


def test_03_missing_and_stale_market_observations(tmp_path):
    empty_obs = build_market_observation(df=pd.DataFrame(), symbol="INFY")
    assert empty_obs.valid is False
    assert empty_obs.freshness == "MISSING"

    df = _build_multiday_5m(days=3)
    stale_now = df.index[-1].to_pydatetime() + timedelta(hours=3)
    stale_obs = build_market_observation(
        df=df, symbol="INFY", timeframe="5m", now_dt=stale_now, is_market_open=True
    )
    assert stale_obs.valid is False
    assert stale_obs.freshness == "STALE"

    st = AssistantStorage(db_path=str(tmp_path / "stale_shadow.db"))
    shadow = RLShadowEngine(st)
    s_res = shadow.evaluate_live_observation(
        df=df, symbol="INFY", timeframe="5m", now_dt=stale_now, is_market_open=True
    )
    assert s_res["valid"] is False
    assert s_res["selected_action"] == "NO_TRADE"
    assert s_res["order_executed"] is False
    st.conn.close()


def test_04_action_selection(tmp_path):
    pol = DoubleDQNPolicy(model_version="rl_test_v1", seed=7)
    state = np.zeros(OBSERVATION_DIM, dtype=np.float32)

    flat_mask = legal_action_mask(has_position=False, can_open_trade=True)
    act_flat, q_flat = pol.select_action(state, flat_mask, epsilon=0.0)
    assert ACTION_NAMES[act_flat] in ("LONG", "SHORT", "NO_TRADE")
    assert set(q_flat.keys()) == {"LONG", "SHORT", "NO_TRADE"}

    hold_mask = legal_action_mask(has_position=True, can_open_trade=False, force_exit_now=False)
    act_hold, q_hold = pol.select_action(state, hold_mask, epsilon=0.0)
    assert ACTION_NAMES[act_hold] in ("HOLD", "EXIT")
    assert set(q_hold.keys()) == {"HOLD", "EXIT"}

    ckpt = pol.save(str(tmp_path / "rl_test_v1.pt"))
    loaded = DoubleDQNPolicy.load(ckpt)
    act_reload, _ = loaded.select_action(state, flat_mask, epsilon=0.0)
    assert act_reload == act_flat


def test_05_action_restrictions():
    # Verify risk vetoes & position rules forbid illegal transitions
    veto_mask = legal_action_mask(has_position=False, can_open_trade=False)
    assert list(np.where(veto_mask)[0]) == [int(RLAction.NO_TRADE)]

    force_exit_mask = legal_action_mask(has_position=True, can_open_trade=False, force_exit_now=True)
    assert list(np.where(force_exit_mask)[0]) == [int(RLAction.EXIT)]

    # Even with allow_long_overnight=True, SHORT in cash equity must NEVER carry overnight!
    df = _build_multiday_5m(days=4)
    env = CashEquityTradingEnv(
        df=df,
        symbol="SBIN",
        exchange="NSE",
        enforce_time_rules=False,
        allow_long_overnight=True,
        max_holding_minutes=5000,
    )
    env.reset()
    # Advance to a bar just before end-of-day (e.g. 15:10 IST) and attempt SHORT
    while env.cursor < env.n - 5:
        if env._ist_dt(env.df.index[env.cursor]).strftime("%H:%M") == "14:55":
            break
        env.step(int(RLAction.NO_TRADE))

    _, _, _, info_open = env.step(int(RLAction.SHORT))
    if env.position is not None:
        assert env.position.short_constraint_note == SHORT_CASH_CONSTRAINT
    # Step with HOLD until end of day -> must force square off before overnight carry!
    entry_day = env.df.index[env.cursor].date()
    while env.position is not None and env.cursor < env.n - 3:
        cur_day = env.df.index[env.cursor].date()
        assert cur_day == entry_day, "Cash equity SHORT illegally carried overnight!"
        _, _, _, _ = env.step(int(RLAction.HOLD))

    # Test daily trades limit enforcement in env
    env2 = CashEquityTradingEnv(df=df, symbol="SBIN", enforce_time_rules=True)
    env2.reset()
    env2.trades_today = 3
    can_open, reason = env2._can_open_at_bar(env2.cursor)
    assert can_open is False
    assert "Max trades" in (reason or "")


def test_06_reward_calculation():
    r_win = compute_trade_reward(
        action="LONG",
        gross_pnl_inr=2050.0,
        net_pnl_inr=1980.0,
        initial_risk_inr=1000.0,
        transaction_costs_inr=70.0,
        mae_r=0.3,
        mfe_r=2.1,
        trades_today=1,
        risk_violation=False,
    )
    r_loss = compute_trade_reward(
        action="LONG",
        gross_pnl_inr=-980.0,
        net_pnl_inr=-1040.0,
        initial_risk_inr=1000.0,
        transaction_costs_inr=60.0,
        mae_r=1.05,
        mfe_r=0.2,
        trades_today=1,
        risk_violation=False,
    )
    # Profitable but risky trade violating risk caps MUST NOT earn a high positive reward
    r_risky_win = compute_trade_reward(
        action="LONG",
        gross_pnl_inr=2500.0,
        net_pnl_inr=2420.0,
        initial_risk_inr=1000.0,
        transaction_costs_inr=80.0,
        mae_r=2.5,
        risk_violation=True,
    )
    # Avoiding a poor setup yields neutral 0.0 (not penalized!)
    r_avoid = compute_trade_reward(action="NO_TRADE", risk_violation=True, skipped_favorable_r=0.2)

    assert r_win.final_reward > 1.5
    assert r_loss.final_reward < -1.0
    assert r_risky_win.final_reward < 0.0
    assert r_avoid.final_reward == 0.0
    assert "pnl_r_component" in r_win.to_dict() and "cost_penalty" in r_win.to_dict()


def test_07_transaction_cost_handling():
    df = _build_multiday_5m(days=4, trend=0.08)
    env = CashEquityTradingEnv(
        df=df,
        symbol="RELIANCE",
        exchange="BSE",
        cost_config=IndiaEquityCostConfig(exchange="BSE", slippage_bps_per_side=5.0),
        enforce_time_rules=False,
    )
    env.reset()
    # Execute one LONG trade and hold until exit
    while env.cursor < env.n - 5:
        mask = env.legal_mask()
        if env.position is None and mask[int(RLAction.LONG)]:
            env.step(int(RLAction.LONG))
        elif env.position is not None:
            env.step(int(RLAction.EXIT) if mask[int(RLAction.EXIT)] else int(RLAction.HOLD))
            break
        else:
            env.step(int(RLAction.NO_TRADE))

    assert len(env.trades) >= 1
    tr = env.trades[0]
    assert tr["total_friction_inr"] > 0.0
    assert tr["slippage_inr"] > 0.0
    assert tr["statutory_and_brokerage_inr"] > 0.0
    assert tr["net_pnl_inr"] == pytest.approx(tr["gross_pnl_inr"] - tr["total_friction_inr"], abs=0.05)


def test_08_chronological_environment_progression():
    df = _build_multiday_5m(days=4)
    env = CashEquityTradingEnv(df=df, symbol="TCS", enforce_time_rules=True)
    obs, _ = env.reset()
    assert obs.shape == (OBSERVATION_DIM,)

    seen_cursors = [env.cursor]
    done = False
    while not done:
        mask = env.legal_mask()
        act = int(RLAction.HOLD) if mask[int(RLAction.HOLD)] else int(RLAction.NO_TRADE)
        _, _, done, _ = env.step(act)
        seen_cursors.append(env.cursor)

    assert seen_cursors == sorted(seen_cursors)
    assert len(set(seen_cursors)) == len(seen_cursors)


def test_09_no_lookahead_protection():
    df = _build_multiday_5m(days=4)
    idx_check = 120
    t_dt = df.index[idx_check].to_pydatetime()

    obs_clean = build_market_observation(df=df, symbol="HDFCBANK", bar_idx=idx_check, now_dt=t_dt, is_market_open=True)

    df_future_corrupt = df.copy()
    df_future_corrupt.iloc[idx_check + 1 :, df_future_corrupt.columns.get_loc("Close")] = 1999.0
    df_future_corrupt.iloc[idx_check + 1 :, df_future_corrupt.columns.get_loc("High")] = 2100.0
    df_future_corrupt.iloc[idx_check + 1 :, df_future_corrupt.columns.get_loc("Low")] = 500.0
    df_future_corrupt.iloc[idx_check + 1 :, df_future_corrupt.columns.get_loc("Volume")] = 9_999_999.0

    obs_corrupt = build_market_observation(
        df=df_future_corrupt, symbol="HDFCBANK", bar_idx=idx_check, now_dt=t_dt, is_market_open=True
    )
    assert np.allclose(obs_clean.to_vector(), obs_corrupt.to_vector(), atol=1e-7)
    assert obs_clean.market_regime == obs_corrupt.market_regime


def test_10_completed_experience_recording(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "rl_exp.db"))
    dec_id = st.record_rl_decision(
        {
            "decision_id": "dec_immutable_1",
            "symbol": "BEL",
            "exchange": "NSE",
            "timeframe": "5m",
            "mode": "SHADOW",
            "model_version": "rl_ddqn_v1.0.0",
            "strategy_context": "VWAP_EMA_PULLBACK (LONG)",
            "market_regime": "TRENDING_UP",
            "observation": {"schema_version": OBSERVATION_SCHEMA_VERSION, "features": {f"f{i}": 0.0 for i in range(OBSERVATION_DIM)}},
            "selected_action": "LONG",
            "decision_explanation": "Test initial entry",
            "entry_price": 300.0,
            "stop_loss": 295.0,
            "target_1": 310.0,
            "qty_shares": 20,
        }
    )
    ok = st.finalize_rl_experience(
        decision_id=dec_id,
        outcome_status="STOP_LOSS",
        exit_price=294.8,
        exit_timestamp="2026-11-20T11:15:00+05:30",
        gross_pnl_inr=-104.0,
        net_pnl_inr=-112.0,
        transaction_costs_inr=8.0,
        mae_r=1.04,
        mfe_r=0.15,
        reward_components={"pnl_r_component": -1.04, "cost_penalty": -0.01},
        final_reward=-1.05,
    )
    assert ok is True

    # Attempting to alter or overwrite a FINALIZED losing experience MUST fail cleanly!
    with pytest.raises(ValueError, match="immutable"):
        st.finalize_rl_experience(
            decision_id=dec_id,
            outcome_status="WIN_T1",
            exit_price=312.0,
            exit_timestamp="2026-11-20T12:00:00+05:30",
            gross_pnl_inr=240.0,
            net_pnl_inr=230.0,
            transaction_costs_inr=10.0,
            mae_r=0.0,
            mfe_r=2.4,
            reward_components={"pnl_r_component": 2.3},
            final_reward=2.3,
        )

    saved = st.get_rl_experiences(limit=5)[0]
    assert saved["status"] == "FINALIZED"
    assert saved["outcome_status"] == "STOP_LOSS"
    assert saved["net_pnl_inr"] == -112.0
    assert saved["entry_price"] == 300.0
    assert saved["stop_loss"] == 295.0
    st.conn.close()


def test_11_training_validation_test_separation(tmp_path):
    df = _build_multiday_5m(days=15)
    splits = split_chronological_slices(df, train_ratio=0.6, val_ratio=0.2, min_bars_per_split=60)
    assert splits["train"].index[-1] < splits["val"].index[0]
    assert splits["val"].index[-1] < splits["test"].index[0]
    assert splits["train"].index[-1].date() < splits["val"].index[0].date()
    assert splits["val"].index[-1].date() < splits["test"].index[0].date()

    # Passing overlapping manual splits must raise ValueError
    with pytest.raises(ValueError, match="overlap"):
        train_and_evaluate_rl_candidate(
            train_df=df.iloc[:400],
            val_df=df.iloc[350:600],
            test_df=df.iloc[600:],
            symbol="RELIANCE",
            model_dir=str(tmp_path / "models"),
        )


def test_12_candidate_model_evaluation(tmp_path):
    df = _build_multiday_5m(days=24, trend=0.03)
    st = AssistantStorage(db_path=str(tmp_path / "rl_train.db"))

    res = train_and_evaluate_rl_candidate(
        df=df,
        symbol="RELIANCE",
        exchange="NSE",
        timeframe="5m",
        model_version="rl_ddqn_cand_1",
        storage=st,
        model_dir=str(tmp_path / "models"),
        episodes=4,
        batch_size=32,
        min_eval_trades=30,
        seed=42,
    )
    assert res["algorithm"] == "DoubleDQN"
    assert res["auto_promoted"] is False
    assert "BASELINE_NO_TRADE" in res["baseline_test"]
    assert "BASELINE_VWAP_EMA_PULLBACK" in res["baseline_test"]
    assert "BASELINE_CORE_SELECTOR" in res["baseline_test"]
    assert "val_metrics" in res and "test_metrics" in res
    assert res["mean_loss"] is None or isinstance(res["mean_loss"], float)

    # Confirm DB model is never APPROVED automatically even if it had passed
    assert st.get_active_rl_model() is None
    models = st.get_rl_models()
    assert len(models) == 1
    assert models[0]["status"] in ("CANDIDATE", "REJECTED")
    st.conn.close()


def test_13_model_version_management(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "rl_mgmt.db"))
    pol = DoubleDQNPolicy("rl_v1", seed=1)
    p1 = pol.save(str(tmp_path / "rl_v1.pt"))

    st.register_rl_model({
        "model_version": "rl_bad",
        "algorithm": "DoubleDQN",
        "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
        "artifact_path": p1,
        "gate_passed": False,
        "promotion_notes": "Failed drawdown gate",
    })
    with pytest.raises(ValueError, match="did not pass"):
        st.promote_rl_model("rl_bad", approve=True, approved_by="tester")

    st.register_rl_model({
        "model_version": "rl_v1",
        "algorithm": "DoubleDQN",
        "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
        "artifact_path": p1,
        "gate_passed": True,
        "promotion_notes": "Passed all gates",
    })
    with pytest.raises(ValueError, match="approve=True"):
        st.promote_rl_model("rl_v1", approve=False, approved_by="tester")

    promoted = st.promote_rl_model("rl_v1", approve=True, approved_by="tester")
    assert promoted["status"] == "APPROVED"
    assert st.get_active_rl_model()["model_version"] == "rl_v1"
    st.conn.close()


def test_14_model_rollback(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "rl_rb.db"))
    p1 = DoubleDQNPolicy("rl_v1", seed=1).save(str(tmp_path / "rl_v1.pt"))
    p2 = DoubleDQNPolicy("rl_v2", seed=2).save(str(tmp_path / "rl_v2.pt"))

    for ver, p in (("rl_v1", p1), ("rl_v2", p2)):
        st.register_rl_model({
            "model_version": ver,
            "algorithm": "DoubleDQN",
            "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
            "artifact_path": p,
            "gate_passed": True,
            "promotion_notes": "Gate ok",
        })

    st.promote_rl_model("rl_v1", approve=True, approved_by="ops")
    st.promote_rl_model("rl_v2", approve=True, approved_by="ops")
    assert st.get_active_rl_model()["model_version"] == "rl_v2"

    rolled = st.rollback_rl_model("rl_v1", rolled_back_by="ops", reason="v2 slippage drift")
    assert rolled["status"] == "APPROVED"
    assert st.get_active_rl_model()["model_version"] == "rl_v1"
    statuses = {m["model_version"]: m["status"] for m in st.get_rl_models()}
    assert statuses["rl_v1"] == "APPROVED"
    assert statuses["rl_v2"] == "ROLLED_BACK"
    st.conn.close()


def test_15_shadow_mode_inference_without_execution(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "rl_shadow.db"))
    df = _build_multiday_5m(days=4, trend=0.05)
    # Seed a real user position separately to verify shadow mode NEVER touches user_positions
    st.upsert_user_position("INFY", "BUY", 10, 1500.0, 1480.0, 1540.0, 1560.0)

    shadow = RLShadowEngine(st)
    # 1. With NO approved model -> must never crash or place trade
    res_unapproved = shadow.evaluate_live_observation(
        df=df.iloc[:150],
        symbol="RELIANCE",
        exchange="NSE",
        now_dt=df.index[149].to_pydatetime(),
        is_market_open=True,
        enforce_time_rules=True,
    )
    assert res_unapproved["model_version"] == "NONE_UNAPPROVED"
    assert res_unapproved["order_executed"] is False
    assert res_unapproved["shadow_only"] is True

    # 2. Register and explicitly approve a model so shadow inference executes decision pipeline
    ckpt = DoubleDQNPolicy("rl_shadow_v1", seed=9).save(str(tmp_path / "rl_shadow_v1.pt"))
    st.register_rl_model({
        "model_version": "rl_shadow_v1",
        "algorithm": "DoubleDQN",
        "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
        "artifact_path": ckpt,
        "gate_passed": True,
        "promotion_notes": "Approved for shadow",
    })
    st.promote_rl_model("rl_shadow_v1", approve=True, approved_by="tester")

    # Force a clean shadow LONG entry so we can test next-bar outcome reconciliation into FINALIZED reward
    open_id = st.record_rl_decision(
        {
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "timeframe": "5m",
            "mode": "SHADOW",
            "model_version": "rl_shadow_v1",
            "data_timestamp": df.index[150].isoformat(),
            "observation": {"schema_version": OBSERVATION_SCHEMA_VERSION, "features": {}},
            "selected_action": "LONG",
            "entry_price": 1000.0,
            "stop_loss": 990.0,
            "target_1": 1020.0,
            "qty_shares": 10,
        }
    )

    df_hit = df.iloc[:152].copy()
    df_hit.iloc[-1, df_hit.columns.get_loc("High")] = 1025.0
    df_hit.iloc[-1, df_hit.columns.get_loc("Low")] = 998.0
    df_hit.iloc[-1, df_hit.columns.get_loc("Close")] = 1022.0

    shadow_res = shadow.evaluate_live_observation(
        df=df_hit,
        symbol="RELIANCE",
        exchange="NSE",
        now_dt=df_hit.index[-1].to_pydatetime(),
        is_market_open=True,
        enforce_time_rules=False,
    )
    assert shadow_res["order_executed"] is False
    assert shadow_res["manual_only"] is True
    assert len(shadow_res["reconciled"]) == 1
    assert shadow_res["reconciled"][0]["decision_id"] == open_id
    assert shadow_res["reconciled"][0]["outcome_status"] == "WIN_T1"

    # Confirm finalized reward calculated AND real user_positions untouched
    closed_row = next(r for r in st.get_rl_experiences(limit=10) if r["decision_id"] == open_id)
    assert closed_row["status"] == "FINALIZED"
    assert closed_row["final_reward"] > 0.0
    user_pos = st.get_active_user_positions()
    assert len(user_pos) == 1 and user_pos[0]["symbol"] == "INFY"
    st.conn.close()
