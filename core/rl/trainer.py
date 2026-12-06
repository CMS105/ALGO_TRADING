"""
core/rl/trainer.py — Controlled Double DQN training, chronological evaluation,
baseline comparison, and promotion gate governance for DHANVIX.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from config import DATA_DIR, settings
from core.backtesting import IndiaEquityCostConfig
from core.rl.environment import CashEquityTradingEnv, split_chronological_slices
from core.rl.observation import OBSERVATION_SCHEMA_VERSION
from core.rl.policy import (
    ACTION_COUNT,
    ACTION_NAMES,
    TORCH_AVAILABLE,
    TORCH_IMPORT_ERROR,
    DoubleDQNPolicy,
    NoTradeBaselinePolicy,
    RLAction,
    RuleStrategyBaselinePolicy,
)
from core.rl.reward import RewardConfig
from core.storage import AssistantStorage, now_ist_str


def evaluate_policy_on_env(policy: Any, env: CashEquityTradingEnv) -> Dict[str, Any]:
    """Run one deterministic chronological episode (epsilon=0) and return standardized metrics."""
    state, info = env.reset()
    done = False
    while not done:
        mask = env.legal_mask()
        act_idx, _ = policy.select_action(state, mask, epsilon=0.0, context_env=info)
        next_state, _, done, info = env.step(act_idx)
        state = next_state
    return env.episode_summary()


def evaluate_promotion_gates(
    val_metrics: Dict[str, Any],
    test_metrics: Dict[str, Any],
    baseline_test_metrics: Dict[str, Dict[str, Any]],
    min_eval_trades: Optional[int] = None,
) -> Tuple[bool, List[str], Dict[str, Any]]:
    """
    Validate candidate RL metrics across unseen validation & test sets against
    safety thresholds and baselines. Never relies solely on win rate.
    """
    req_trades = int(min_eval_trades if min_eval_trades is not None else settings.backtest.MIN_STATISTICAL_SAMPLE)
    reasons: List[str] = []

    trades = int(test_metrics.get("trades") or 0)
    win_rate = float(test_metrics.get("win_rate_pct") or 0.0)
    exp_r = float(test_metrics.get("expectancy_r") or 0.0)
    max_dd = float(test_metrics.get("max_drawdown_pct") or 0.0)
    net_ret = float(test_metrics.get("net_return_pct") or 0.0)
    val_trades = int(val_metrics.get("trades") or 0)
    val_exp_r = float(val_metrics.get("expectancy_r") or 0.0)

    if trades < req_trades:
        reasons.append(f"Insufficient unseen test trades ({trades} < {req_trades} required).")
    if win_rate < settings.trading.MIN_BACKTEST_WIN_RATE_PCT:
        reasons.append(f"Test win rate {win_rate:.1f}% < {settings.trading.MIN_BACKTEST_WIN_RATE_PCT}%.")
    if exp_r < settings.trading.MIN_BACKTEST_EXPECTANCY_R:
        reasons.append(f"Test expectancy {exp_r:.2f}R < {settings.trading.MIN_BACKTEST_EXPECTANCY_R}R.")
    if max_dd > settings.trading.MAX_BACKTEST_DRAWDOWN_PCT:
        reasons.append(f"Test drawdown {max_dd:.1f}% > {settings.trading.MAX_BACKTEST_DRAWDOWN_PCT}%.")
    if net_ret <= 0.0:
        reasons.append(f"Net return after friction not positive ({net_ret:+.2f}%).")
    if val_trades > 0 and val_exp_r < 0.0:
        reasons.append(f"Out-of-sample inconsistency: validation expectancy is negative ({val_exp_r:+.2f}R).")

    best_base_name = "BASELINE_NO_TRADE"
    best_base_ret = 0.0
    best_base_exp = 0.0
    deltas: Dict[str, Any] = {}
    for b_name, b_m in baseline_test_metrics.items():
        b_ret = float(b_m.get("net_return_pct") or 0.0)
        b_exp = float(b_m.get("expectancy_r") or 0.0)
        deltas[b_name] = {
            "net_return_diff_pct": round(net_ret - b_ret, 2),
            "expectancy_diff_r": round(exp_r - b_exp, 3),
            "baseline_net_return_pct": round(b_ret, 2),
            "baseline_trades": int(b_m.get("trades") or 0),
        }
        if b_ret > best_base_ret or (b_ret == best_base_ret and b_exp > best_base_exp):
            best_base_name = b_name
            best_base_ret = b_ret
            best_base_exp = b_exp

    if net_ret < best_base_ret:
        reasons.append(
            f"Candidate net return {net_ret:+.2f}% trails best baseline '{best_base_name}' ({best_base_ret:+.2f}%)."
        )

    passed = len(reasons) == 0
    return passed, reasons, deltas


def _ingest_finalized_storage_experiences(
    policy: DoubleDQNPolicy,
    storage: Optional[AssistantStorage],
    symbol: Optional[str] = None,
    limit: int = 200,
) -> int:
    """Safely load verified FINALIZED outcomes from SQLite without touching OPEN/unverified rows."""
    if not storage:
        return 0
    rows = storage.get_rl_experiences(limit=limit, status="FINALIZED", symbol=symbol)
    added = 0
    for row in rows:
        obs = row.get("observation") or {}
        if obs.get("schema_version") != OBSERVATION_SCHEMA_VERSION:
            continue
        feats = obs.get("features") or {}
        if not isinstance(feats, dict) or len(feats) != policy.state_dim:
            continue
        state_vec = np.array([float(feats[k]) for k in feats], dtype=np.float32)
        act_name = str(row.get("selected_action") or "NO_TRADE").upper()
        if act_name not in ACTION_NAMES:
            continue
        act_idx = ACTION_NAMES.index(act_name)
        reward_val = row.get("final_reward")
        if reward_val is None:
            continue
        done_mask = np.zeros(ACTION_COUNT, dtype=bool)
        done_mask[int(RLAction.NO_TRADE)] = True
        policy.replay.push(state_vec, act_idx, float(reward_val), np.zeros_like(state_vec), True, done_mask)
        added += 1
    return added


def train_and_evaluate_rl_candidate(
    df: Optional[pd.DataFrame] = None,
    train_df: Optional[pd.DataFrame] = None,
    val_df: Optional[pd.DataFrame] = None,
    test_df: Optional[pd.DataFrame] = None,
    symbol: str = "RELIANCE",
    exchange: str = "NSE",
    timeframe: str = "5m",
    model_version: str = "rl_ddqn_v1.0.0",
    storage: Optional[AssistantStorage] = None,
    model_dir: Optional[str] = None,
    cost_config: Optional[IndiaEquityCostConfig] = None,
    reward_config: Optional[RewardConfig] = None,
    episodes: int = 6,
    batch_size: int = 32,
    min_eval_trades: Optional[int] = None,
    enforce_time_rules: bool = True,
    seed: int = 42,
    selector_mode: bool = True,
    index_df: Optional[pd.DataFrame] = None,
    exit_variant: str = "VARIANT_A_SINGLE_TARGET",
    strategy_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Full controlled research pipeline:
      1. Prepare non-overlapping chronological TRAIN / VAL / TEST datasets.
      2. Train Double DQN strictly on TRAIN (+ FINALIZED verified SQLite experiences if available).
      3. Evaluate strictly out-of-sample on VAL and TEST alongside NO_TRADE, single-strategy,
         and deterministic multi-strategy selector baselines.
      4. Persist model artifact and register CANDIDATE/REJECTED record (never auto-promoted!).
    """
    if not TORCH_AVAILABLE:
        detail = f" ({TORCH_IMPORT_ERROR})" if TORCH_IMPORT_ERROR else ""
        raise RuntimeError(
            "RL training requires the optional PyTorch dependency. Install it only in a "
            f"compatible dedicated worker; the DHANVIX web/API runtime does not require it{detail}."
        )

    if train_df is not None and val_df is not None and test_df is not None:
        splits = {"train": train_df, "val": val_df, "test": test_df}
    elif df is not None:
        splits = split_chronological_slices(df)
    else:
        raise ValueError("Provide either `df` or explicit `train_df`, `val_df`, and `test_df`.")

    if splits["train"].index[-1] >= splits["val"].index[0] or splits["val"].index[-1] >= splits["test"].index[0]:
        raise ValueError("Chronological splits overlap; training and evaluation data must remain disjoint.")

    eff_cost = (cost_config or IndiaEquityCostConfig(exchange=exchange)).normalized()
    r_cfg = reward_config or RewardConfig()

    def _slice_idx(target_df: pd.DataFrame) -> Optional[pd.DataFrame]:
        if index_df is None or index_df.empty:
            return None
        return index_df.loc[(index_df.index >= target_df.index[0]) & (index_df.index <= target_df.index[-1])].copy()

    idx_train, idx_val, idx_test = _slice_idx(splits["train"]), _slice_idx(splits["val"]), _slice_idx(splits["test"])

    train_env = CashEquityTradingEnv(
        splits["train"], symbol=symbol, exchange=exchange, timeframe=timeframe,
        cost_config=eff_cost, reward_config=r_cfg, enforce_time_rules=enforce_time_rules,
        index_df=idx_train, selector_mode=selector_mode, exit_variant=exit_variant, strategy_ids=strategy_ids,
    )
    val_env = CashEquityTradingEnv(
        splits["val"], symbol=symbol, exchange=exchange, timeframe=timeframe,
        cost_config=eff_cost, reward_config=r_cfg, enforce_time_rules=enforce_time_rules,
        index_df=idx_val, selector_mode=selector_mode, exit_variant=exit_variant, strategy_ids=strategy_ids,
    )
    test_env = CashEquityTradingEnv(
        splits["test"], symbol=symbol, exchange=exchange, timeframe=timeframe,
        cost_config=eff_cost, reward_config=r_cfg, enforce_time_rules=enforce_time_rules,
        index_df=idx_test, selector_mode=selector_mode, exit_variant=exit_variant, strategy_ids=strategy_ids,
    )

    policy = DoubleDQNPolicy(model_version=model_version, seed=seed)
    finalized_replayed = _ingest_finalized_storage_experiences(policy, storage=storage, symbol=symbol)

    losses: List[float] = []
    train_episode_rewards: List[float] = []
    eps_start, eps_end = 0.65, 0.05

    for ep in range(max(1, int(episodes))):
        eps = eps_end + (eps_start - eps_end) * max(0.0, 1.0 - (ep / max(1, episodes - 1))) if episodes > 1 else eps_end
        state, info = train_env.reset()
        done = False
        while not done:
            mask = train_env.legal_mask()
            act_idx, _ = policy.select_action(state, mask, epsilon=eps, context_env=info)
            next_state, reward, done, info = train_env.step(act_idx)
            next_mask = train_env.legal_mask() if not done else np.zeros(ACTION_COUNT, dtype=bool)
            if done:
                next_mask[int(RLAction.NO_TRADE)] = True
            policy.replay.push(state, act_idx, reward, next_state, done, next_mask)
            loss_val = policy.optimize_step(batch_size=batch_size)
            if loss_val is not None:
                losses.append(loss_val)
            state = next_state
        train_episode_rewards.append(round(train_env.total_reward, 4))

    train_eval_summary = evaluate_policy_on_env(policy, train_env)
    val_summary = evaluate_policy_on_env(policy, val_env)
    test_summary = evaluate_policy_on_env(policy, test_env)

    raw_val_env = CashEquityTradingEnv(
        splits["val"], symbol=symbol, exchange=exchange, timeframe=timeframe,
        cost_config=eff_cost, reward_config=r_cfg, enforce_time_rules=enforce_time_rules,
        index_df=idx_val, selector_mode=False, exit_variant=exit_variant,
    ) if selector_mode else val_env
    raw_test_env = CashEquityTradingEnv(
        splits["test"], symbol=symbol, exchange=exchange, timeframe=timeframe,
        cost_config=eff_cost, reward_config=r_cfg, enforce_time_rules=enforce_time_rules,
        index_df=idx_test, selector_mode=False, exit_variant=exit_variant,
    ) if selector_mode else test_env

    baselines = [
        (NoTradeBaselinePolicy(), val_env, test_env),
        (RuleStrategyBaselinePolicy("VWAP_EMA_PULLBACK"), raw_val_env, raw_test_env),
        (RuleStrategyBaselinePolicy("CORE_SELECTOR"), raw_val_env, raw_test_env),
    ]
    if selector_mode:
        baselines.append((RuleStrategyBaselinePolicy("CATALOGUE_SELECTOR"), val_env, test_env))

    baseline_val: Dict[str, Any] = {}
    baseline_test: Dict[str, Any] = {}
    for b, b_val_env, b_test_env in baselines:
        baseline_val[b.model_version] = evaluate_policy_on_env(b, b_val_env)
        baseline_test[b.model_version] = evaluate_policy_on_env(b, b_test_env)

    # Also compare against currently approved model on unseen test set if present
    active_info = storage.get_active_rl_model() if storage else None
    if active_info and os.path.exists(active_info.get("artifact_path", "")):
        try:
            active_pol = DoubleDQNPolicy.load(active_info["artifact_path"])
            baseline_test[f"APPROVED_{active_pol.model_version}"] = evaluate_policy_on_env(active_pol, test_env)
        except Exception:
            pass

    gate_passed, gate_reasons, baseline_deltas = evaluate_promotion_gates(
        val_metrics=val_summary,
        test_metrics=test_summary,
        baseline_test_metrics=baseline_test,
        min_eval_trades=min_eval_trades,
    )

    out_dir = model_dir or os.path.join(DATA_DIR, "rl_models")
    artifact_path = policy.save(os.path.join(out_dir, f"{model_version}.pt"))
    notes = "Passed all promotion gates (awaiting explicit operator approval)." if gate_passed else "; ".join(gate_reasons)

    if storage:
        storage.register_rl_model(
            {
                "model_version": model_version,
                "algorithm": policy.algorithm_name,
                "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
                "artifact_path": artifact_path,
                "gate_passed": gate_passed,
                "created_ist": now_ist_str(),
                "train_metrics": train_eval_summary,
                "val_metrics": val_summary,
                "test_metrics": test_summary,
                "baseline_comparison": baseline_deltas,
                "promotion_notes": notes,
            }
        )

    return {
        "model_version": model_version,
        "algorithm": policy.algorithm_name,
        "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
        "artifact_path": artifact_path,
        "status": "CANDIDATE" if gate_passed else "REJECTED",
        "auto_promoted": False,
        "gate_passed": gate_passed,
        "gate_reasons": gate_reasons,
        "finalized_experiences_used": finalized_replayed,
        "episodes": episodes,
        "mean_loss": round(float(np.mean(losses)), 5) if losses else None,
        "train_episode_rewards": train_episode_rewards,
        "split_bars": {"train": len(splits["train"]), "val": len(splits["val"]), "test": len(splits["test"])},
        "train_metrics": train_eval_summary,
        "val_metrics": val_summary,
        "test_metrics": test_summary,
        "baseline_val": baseline_val,
        "baseline_test": baseline_test,
        "baseline_comparison": baseline_deltas,
    }
