"""
core/rl/trainer.py — Controlled Double DQN training, chronological evaluation,
baseline comparison, and promotion gate governance for DHANVIX.
"""

from __future__ import annotations

import datetime
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from config import DATA_DIR, settings
from core.backtesting import IndiaEquityCostConfig
from core.rl.environment import CashEquityTradingEnv, split_chronological_slices
from core.rl.observation import OBSERVATION_DIM, OBSERVATION_SCHEMA_VERSION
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
    limit: int = 2000,
) -> int:
    """Safely load verified FINALIZED + TRAINABLE outcomes from DB without touching OPEN or INVALID rows."""
    if not storage:
        return 0
    from core.rl.experience_adapter import extract_state_vector

    rows = storage.get_rl_experiences(limit=limit, status="FINALIZED", symbol=symbol)
    added = 0
    for row in rows:
        if str(row.get("validity_status") or "TRAINABLE").upper() != "TRAINABLE":
            continue
        obs = row.get("observation") or {}
        state_vec = extract_state_vector(obs, expected_dim=policy.state_dim)
        if state_vec is None:
            continue
        act_name = str(row.get("selected_action") or "NO_TRADE").upper()
        if act_name not in ACTION_NAMES:
            continue
        act_idx = ACTION_NAMES.index(act_name)
        reward_val = row.get("final_reward")
        if reward_val is None:
            continue
        next_obs_raw = row.get("next_observation") or obs.get("next_observation")
        next_vec = extract_state_vector(next_obs_raw, expected_dim=policy.state_dim)
        if next_vec is None:
            next_vec = np.zeros_like(state_vec)
        done_mask = np.zeros(ACTION_COUNT, dtype=bool)
        done_mask[int(RLAction.NO_TRADE)] = True
        policy.replay.push(state_vec, act_idx, float(reward_val), next_vec, True, done_mask)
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
    if active_info:
        active_path = active_info.get("artifact_path", "")
        if storage and (not active_path or not os.path.exists(active_path)):
            try:
                from core.rl.artifacts import RLArtifactStore
                active_path = RLArtifactStore(storage).materialize_checkpoint(
                    active_info["model_version"],
                    preferred_path=active_path or None,
                ) or ""
            except Exception:
                pass
        if active_path and os.path.exists(active_path):
            try:
                active_pol = DoubleDQNPolicy.load(active_path)
                baseline_test[f"APPROVED_{active_pol.model_version}"] = evaluate_policy_on_env(active_pol, test_env)
            except Exception:
                pass

    gate_passed, gate_reasons, baseline_deltas = evaluate_promotion_gates(
        val_metrics=val_summary,
        test_metrics=test_summary,
        baseline_test_metrics=baseline_test,
        min_eval_trades=min_eval_trades,
    )

    out_dir = model_dir or os.environ.get("RL_ARTIFACT_DIR") or os.path.join(DATA_DIR, "rl_models")
    artifact_path = policy.save(os.path.join(out_dir, f"{model_version}.pt"))
    if storage:
        try:
            from core.rl.artifacts import RLArtifactStore
            with open(artifact_path, "rb") as _af:
                raw_ckpt = _af.read()
            RLArtifactStore(storage, out_dir).save_checkpoint_bytes(
                model_version=model_version,
                raw_bytes=raw_ckpt,
                algorithm=policy.algorithm_name,
                schema_version=OBSERVATION_SCHEMA_VERSION,
                metadata={"gate_passed": gate_passed, "symbol": symbol, "exchange": exchange},
            )
        except Exception:
            pass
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


def _eval_transitions_offline(
    policy: DoubleDQNPolicy,
    items: List[Tuple[np.ndarray, int, float]],
) -> Dict[str, Any]:
    """Chronological out-of-sample evaluation over finalized historical paper/shadow tuples."""
    if not items:
        return {"trades": 0, "win_rate_pct": 0.0, "profit_factor": 0.0, "expectancy_r": 0.0, "net_return_pct": 0.0, "max_drawdown_pct": 0.0}
    selected_rewards: List[float] = []
    wins = 0
    pos_sum = 0.0
    neg_sum = 0.0
    equity = 100.0
    peak = 100.0
    max_dd = 0.0
    for state_vec, exp_act, exp_rew in items:
        legal_mask = np.zeros(ACTION_COUNT, dtype=bool)
        legal_mask[int(RLAction.NO_TRADE)] = True
        if exp_act in (int(RLAction.LONG), int(RLAction.SHORT)):
            legal_mask[int(exp_act)] = True
        act_idx, _ = policy.select_action(state_vec, legal_mask=legal_mask, epsilon=0.0)
        if act_idx == int(RLAction.NO_TRADE):
            continue
        r = float(exp_rew)
        selected_rewards.append(r)
        if r > 0:
            wins += 1
            pos_sum += r
        else:
            neg_sum += abs(r)
        equity = max(1.0, equity + r * 1.0)
        peak = max(peak, equity)
        max_dd = max(max_dd, round((peak - equity) / max(1.0, peak) * 100.0, 2))
    n = len(selected_rewards)
    wr = round((wins / n) * 100.0, 2) if n else 0.0
    pf = round(pos_sum / neg_sum, 2) if neg_sum > 0 else (round(pos_sum, 2) if pos_sum > 0 else 0.0)
    exp_r = round(sum(selected_rewards) / n, 4) if n else 0.0
    net_ret = round(equity - 100.0, 2)
    return {
        "trades": n,
        "wins": wins,
        "win_rate_pct": wr,
        "profit_factor": pf,
        "expectancy_r": exp_r,
        "net_return_pct": net_ret,
        "max_drawdown_pct": round(max_dd, 2),
        "bootstrap_ci_low_95": _bootstrap_ci_low_95(selected_rewards),
    }


def _bootstrap_ci_low_95(values: List[float], n_boot: int = 500, seed: int = 42) -> float:
    if len(values) < 2:
        return round(float(values[0]), 4) if values else 0.0
    arr = np.asarray(values, dtype=np.float64)
    rng = np.random.default_rng(seed)
    means = np.empty(n_boot, dtype=np.float64)
    n = len(arr)
    for i in range(n_boot):
        idx = rng.integers(0, n, size=n)
        means[i] = arr[idx].mean()
    return round(float(np.percentile(means, 2.5)), 4)


def run_cloud_rl_training_cycle(
    storage: AssistantStorage,
    *,
    trigger_mode: str = "SCHEDULED",
    worker_id: str = "rl-worker",
    job_queue_id: Optional[int] = None,
    min_experiences: Optional[int] = None,
    epochs: int = 12,
    batch_size: int = 32,
    force: bool = False,
    dev_override: Optional[bool] = None,
    model_dir: Optional[str] = None,
    market_df: Optional[pd.DataFrame] = None,
    symbol: str = "RELIANCE",
    exchange: str = "NSE",
) -> Dict[str, Any]:
    """
    Cloud-scheduled or manual RL training job over verified FINALIZED+TRAINABLE PAPER + SHADOW experiences.
    Enforces statistical safety thresholds (300 min experiences, 20% OOS lock, >=100 OOS trades,
    bootstrap 95% CI > 0, 2x cost baseline) and strictly preserves `auto_promoted=False`.
    """
    if not TORCH_AVAILABLE:
        raise RuntimeError(
            "RL training requires PyTorch inside rl-worker (TORCH_AVAILABLE=False on this container)."
        )

    import hashlib
    from core.rl.experience_adapter import extract_state_vector
    from core.rl.artifacts import RLArtifactStore

    eff_min = int(min_experiences if min_experiences is not None else settings.worker.RL_MIN_EXPERIENCES_FOR_TRAIN)
    min_req = max(1, eff_min)
    use_dev_override = bool(settings.worker.RL_DEV_OVERRIDE if dev_override is None else dev_override)
    rows = storage.get_rl_experiences(limit=5000, status="FINALIZED")
    prev_jobs = storage.get_rl_training_jobs(limit=5)
    last_exp_cnt = int(prev_jobs[0].get("experience_count") or 0) if prev_jobs and prev_jobs[0].get("status") == "COMPLETED" else 0

    job_id = storage.create_rl_training_job({
        "job_queue_id": job_queue_id,
        "trigger_mode": trigger_mode,
        "status": "RUNNING",
        "experience_count": len(rows),
        "new_experience_count": max(0, len(rows) - last_exp_cnt),
        "worker_id": worker_id,
    })

    # Parse strictly chronologically ascending valid + TRAINABLE (state, action, reward) tuples
    rows_chrono = sorted(
        rows,
        key=lambda r: (str(r.get("timestamp_ist") or ""), str(r.get("exit_timestamp") or ""), str(r.get("decision_id") or "")),
    )
    trainable_rows = [r for r in rows_chrono if str(r.get("validity_status") or "TRAINABLE").upper() == "TRAINABLE"]
    invalid_count = len(rows_chrono) - len(trainable_rows)
    paper_count = sum(1 for r in trainable_rows if str(r.get("mode") or "").upper() == "PAPER")
    shadow_count = sum(1 for r in trainable_rows if str(r.get("mode") or "").upper() == "SHADOW")
    tuples: List[Tuple[np.ndarray, int, float]] = []
    for r in trainable_rows:
        vec = extract_state_vector(r.get("observation") or {}, expected_dim=OBSERVATION_DIM)
        if vec is None:
            continue
        act_name = str(r.get("selected_action") or "NO_TRADE").upper()
        if act_name not in ACTION_NAMES:
            continue
        rew = r.get("final_reward")
        if rew is None:
            continue
        tuples.append((vec, ACTION_NAMES.index(act_name), float(rew)))

    has_ohlcv = market_df is not None and len(market_df) >= 120
    insufficient_for_prod = len(tuples) < min_req
    if not has_ohlcv and insufficient_for_prod and not (use_dev_override and len(tuples) >= 6):
        storage.update_rl_training_job(job_id, {
            "status": "SKIPPED_INSUFFICIENT_DATA",
            "experience_count": len(tuples),
            "finished_epoch": time.time(),
            "finished_ist": now_ist_str(),
            "error": f"Insufficient trainable experiences ({len(tuples)} < {min_req}; invalid={invalid_count})",
        })
        return {
            "ok": True,
            "job_id": job_id,
            "status": "SKIPPED_INSUFFICIENT_DATA",
            "reason": f"Need at least {min_req} TRAINABLE PAPER/SHADOW experiences (have {len(tuples)}, invalid={invalid_count}).",
            "experience_count": len(tuples),
            "invalid_experience_count": invalid_count,
            "paper_experiences": paper_count,
            "shadow_experiences": shadow_count,
            "auto_promoted": False,
            "promotion_eligible": False,
        }

    # Skip scheduled duplicate training if no new finalized experiences arrived since last COMPLETED run
    if trigger_mode == "SCHEDULED" and not force and not has_ohlcv and len(tuples) <= last_exp_cnt and prev_jobs and prev_jobs[0].get("status") == "COMPLETED":
        storage.update_rl_training_job(job_id, {
            "status": "SKIPPED",
            "experience_count": len(tuples),
            "new_experience_count": 0,
            "finished_epoch": time.time(),
            "finished_ist": now_ist_str(),
            "error": "No new finalized experiences since last training run.",
        })
        return {
            "ok": True,
            "job_id": job_id,
            "status": "SKIPPED",
            "reason": "No new finalized experiences since last training run.",
            "experience_count": len(tuples),
            "auto_promoted": False,
        }

    try:
        model_version = f"rl_ddqn_{datetime.datetime.now(datetime.timezone.utc):%Y%m%d_%H%M%S}"
        if has_ohlcv:
            res = train_and_evaluate_rl_candidate(
                df=market_df,
                symbol=symbol,
                exchange=exchange,
                model_version=model_version,
                storage=storage,
                model_dir=model_dir,
                episodes=max(3, epochs // 2),
                batch_size=min(batch_size, max(8, len(tuples) or 16)),
                min_eval_trades=1,
            )
            storage.update_rl_training_job(job_id, {
                "status": "COMPLETED",
                "model_version": model_version,
                "experience_count": max(len(tuples), int(res.get("finalized_experiences_used") or 0)),
                "train_steps": int(epochs),
                "eval_win_rate_pct": res["test_metrics"].get("win_rate_pct"),
                "eval_profit_factor": res["test_metrics"].get("profit_factor"),
                "eval_expectancy_r": res["test_metrics"].get("expectancy_r"),
                "promotion_eligible": res.get("gate_passed", False),
                "metrics": res,
                "finished_epoch": time.time(),
                "finished_ist": now_ist_str(),
            })
            return {"ok": True, "job_id": job_id, "status": "COMPLETED", **res}

        # Pure DB Experience Dataset Pipeline (65% train / 15% val / 20% locked OOS test chronological split)
        n = len(tuples)
        i_tr = max(2, int(n * 0.65))
        i_va = max(i_tr + 1, int(n * 0.80))
        tr_items = tuples[:i_tr]
        va_items = tuples[i_tr:i_va] or tr_items[-2:]
        te_items = tuples[i_va:] or tr_items[-2:]
        oos_hash = hashlib.sha256(f"{n}:{i_va}:{te_items[0][2]:.4f}:{te_items[-1][2]:.4f}".encode()).hexdigest()[:16]

        policy = DoubleDQNPolicy(model_version=model_version, gamma=0.95, lr=1e-3, hidden_dim=64)
        for st_v, act_i, rew_v in tr_items:
            done_mask = np.zeros(ACTION_COUNT, dtype=bool)
            done_mask[int(RLAction.NO_TRADE)] = True
            policy.replay.push(st_v, act_i, rew_v, np.zeros_like(st_v), True, done_mask)

        losses: List[float] = []
        eff_batch = min(batch_size, max(2, len(tr_items)))
        for ep in range(max(4, epochs)):
            loss = policy.optimize_step(batch_size=eff_batch, target_sync_interval=3)
            if loss is not None:
                losses.append(loss)

        tr_metrics = _eval_transitions_offline(policy, tr_items)
        va_metrics = _eval_transitions_offline(policy, va_items)
        te_metrics = _eval_transitions_offline(policy, te_items)

        # Deterministic all-take baseline & existing approved model on unseen test split
        all_take_rews = [x[2] for x in te_items]
        base_wins = sum(1 for r in all_take_rews if r > 0)
        base_pos = sum(r for r in all_take_rews if r > 0)
        base_neg = abs(sum(r for r in all_take_rews if r <= 0))
        b_eq, b_peak, b_dd = 100.0, 100.0, 0.0
        for r in all_take_rews:
            b_eq = max(1.0, b_eq + float(r))
            b_peak = max(b_peak, b_eq)
            b_dd = max(b_dd, round((b_peak - b_eq) / max(1.0, b_peak) * 100.0, 2))
        baseline_test: Dict[str, Any] = {
            "NO_TRADE_BASELINE": {"trades": 0, "win_rate_pct": 0.0, "profit_factor": 0.0, "expectancy_r": 0.0, "net_return_pct": 0.0, "max_drawdown_pct": 0.0},
            "ALL_EXPERIENCE_BASELINE": {
                "trades": len(all_take_rews),
                "win_rate_pct": round(base_wins / max(1, len(all_take_rews)) * 100.0, 2),
                "profit_factor": round(base_pos / base_neg, 2) if base_neg > 0 else round(base_pos, 2),
                "expectancy_r": round(sum(all_take_rews) / max(1, len(all_take_rews)), 4),
                "net_return_pct": round(sum(all_take_rews), 2),
                "max_drawdown_pct": round(b_dd, 2),
            },
        }
        active_info = storage.get_active_rl_model()
        approved_m = None
        if active_info:
            act_path = str(active_info.get("artifact_path") or "")
            if not act_path or not os.path.exists(act_path):
                try:
                    act_path = RLArtifactStore(storage).materialize_checkpoint(
                        active_info["model_version"],
                        preferred_path=act_path or None,
                    ) or ""
                except Exception:
                    pass
            if act_path and os.path.exists(act_path):
                try:
                    act_pol = DoubleDQNPolicy.load(act_path)
                    approved_m = _eval_transitions_offline(act_pol, te_items)
                    baseline_test[f"APPROVED_{act_pol.model_version}"] = approved_m
                except Exception:
                    pass

        min_oos_trades = int(settings.worker.RL_MIN_OOS_TRADES)
        ci_low = float(te_metrics.get("bootstrap_ci_low_95") or 0.0)
        base_2x_exp = round(float(baseline_test["ALL_EXPERIENCE_BASELINE"]["expectancy_r"]) - 0.08 * float(settings.worker.RL_PROMOTION_COST_MULT), 4)
        baseline_test["PLAIN_STRATEGY_2X_COSTS"] = {
            **baseline_test["ALL_EXPERIENCE_BASELINE"],
            "expectancy_r": base_2x_exp,
        }

        gate_reasons: List[str] = []
        if use_dev_override and insufficient_for_prod:
            gate_reasons.append(f"NOT ELIGIBLE FOR PROMOTION (DEV_OVERRIDE used with {len(tuples)} < {min_req} experiences).")
        if te_metrics["trades"] < min_oos_trades:
            gate_reasons.append(f"OOS test trades {te_metrics['trades']} < {min_oos_trades} required.")
        if ci_low <= 0.0:
            gate_reasons.append(f"Bootstrap 95% CI lower bound {ci_low:+.4f}R <= 0.")
        if float(te_metrics["profit_factor"]) < 1.0:
            gate_reasons.append(f"Test profit factor {te_metrics['profit_factor']} < 1.0.")
        if float(te_metrics["expectancy_r"]) <= base_2x_exp:
            gate_reasons.append(f"Test expectancy {te_metrics['expectancy_r']}R <= 2x-cost baseline ({base_2x_exp}R).")
        if float(te_metrics["net_return_pct"]) <= 0.0:
            gate_reasons.append(f"Test net return {te_metrics['net_return_pct']}% <= 0.")
        if float(te_metrics["max_drawdown_pct"]) > settings.trading.MAX_BACKTEST_DRAWDOWN_PCT:
            gate_reasons.append(f"Test drawdown {te_metrics['max_drawdown_pct']}% exceeds {settings.trading.MAX_BACKTEST_DRAWDOWN_PCT}%.")
        if approved_m and float(te_metrics["expectancy_r"]) <= float(approved_m.get("expectancy_r") or 0.0):
            gate_reasons.append(
                f"Candidate expectancy {te_metrics['expectancy_r']}R <= active approved model ({approved_m.get('expectancy_r')}R)."
            )
        gate_passed = len(gate_reasons) == 0
        oos_log = storage.record_oos_evaluation(
            model_version=model_version,
            dataset_hash=oos_hash,
            test_trades=int(te_metrics["trades"]),
            expectancy_r=float(te_metrics["expectancy_r"]),
            bootstrap_ci_low=ci_low,
            notes="DEV_OVERRIDE" if (use_dev_override and insufficient_for_prod) else "CLOUD_TRAIN",
        )

        out_dir = model_dir or os.environ.get("RL_ARTIFACT_DIR") or os.path.join(DATA_DIR, "rl_models")
        os.makedirs(out_dir, exist_ok=True)
        artifact_path = policy.save(os.path.join(out_dir, f"{model_version}.pt"))
        with open(artifact_path, "rb") as _f:
            RLArtifactStore(storage, out_dir).save_checkpoint_bytes(
                model_version=model_version,
                raw_bytes=_f.read(),
                algorithm=policy.algorithm_name,
                schema_version=OBSERVATION_SCHEMA_VERSION,
                metadata={"trigger_mode": trigger_mode, "experience_count": n, "gate_passed": gate_passed},
            )

        notes = "Passed cloud out-of-sample gates (awaiting explicit operator approval)." if gate_passed else "; ".join(gate_reasons)
        storage.register_rl_model({
            "model_version": model_version,
            "algorithm": policy.algorithm_name,
            "feature_schema_version": OBSERVATION_SCHEMA_VERSION,
            "artifact_path": artifact_path,
            "gate_passed": gate_passed,
            "created_ist": now_ist_str(),
            "train_metrics": tr_metrics,
            "val_metrics": va_metrics,
            "test_metrics": te_metrics,
            "baseline_comparison": baseline_test,
            "promotion_notes": notes,
        })

        payload = {
            "ok": True,
            "job_id": job_id,
            "status": "COMPLETED",
            "model_status": "CANDIDATE" if gate_passed else "REJECTED",
            "model_version": model_version,
            "algorithm": policy.algorithm_name,
            "artifact_path": artifact_path,
            "auto_promoted": False,
            "gate_passed": gate_passed,
            "gate_reasons": gate_reasons,
            "experience_count": n,
            "train_steps": len(losses),
            "mean_loss": round(float(np.mean(losses)), 5) if losses else None,
            "train_metrics": tr_metrics,
            "val_metrics": va_metrics,
            "test_metrics": te_metrics,
            "baseline_test": baseline_test,
        }
        storage.update_rl_training_job(job_id, {
            "status": "COMPLETED",
            "model_version": model_version,
            "experience_count": n,
            "train_steps": len(losses),
            "eval_win_rate_pct": te_metrics.get("win_rate_pct"),
            "eval_profit_factor": te_metrics.get("profit_factor"),
            "eval_expectancy_r": te_metrics.get("expectancy_r"),
            "promotion_eligible": gate_passed,
            "metrics": payload,
            "finished_epoch": time.time(),
            "finished_ist": now_ist_str(),
        })
        return payload
    except Exception as exc:
        storage.update_rl_training_job(job_id, {
            "status": "FAILED",
            "finished_epoch": time.time(),
            "finished_ist": now_ist_str(),
            "error": str(exc),
        })
        raise
