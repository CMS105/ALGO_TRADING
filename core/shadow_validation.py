"""
core/shadow_validation.py — Cloud-compatible immutable Live Shadow Signal recording,
subsequent-bar hypothetical outcome resolution, RL reward linking, and multi-dimensional
strategy/model validation scoreboard for DHANVIX (strictly non-executing).
"""

from __future__ import annotations

import datetime
import uuid
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from config import settings
from core.backtesting import (
    IndiaEquityCostConfig,
    calculate_trade_costs,
    compute_performance_metrics,
)
from core.market_data import FreshnessStatus, ValidationStatus, assess_dataframe_quality
from core.rl.observation import RLObservation, build_market_observation
from core.rl.policy import select_best_candidate_setup
from core.rl.reward import RewardConfig, compute_trade_reward
from core.rl.shadow import RLShadowEngine
from core.storage import AssistantStorage, IST, now_ist_str
from core.strategy_catalogue import CATALOGUE_BY_ID, classify_session_bucket
from core.strategy_engine import MarketRegime, StrategySetup, generate_candidate_setups


def _to_ist(ts: Any) -> datetime.datetime:
    if isinstance(ts, datetime.datetime):
        dt = ts
    else:
        dt = pd.Timestamp(ts).to_pydatetime()
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)


def _group_metrics(rows: List[Dict[str, Any]], initial_capital_inr: float = 100_000.0) -> Dict[str, Any]:
    """Compute sample-gated validation statistics without exaggerating small-sample win rates."""
    total_signals = len(rows)
    no_trade_cnt = sum(1 for r in rows if r.get("decision") == "NO_TRADE")
    invalidated_cnt = sum(1 for r in rows if r.get("outcome_label") == "INVALIDATED")
    resolved_trades = [
        r for r in rows
        if r.get("decision") in ("LONG", "SHORT") and r.get("evaluation_status") == "RESOLVED"
    ]
    n_tr = len(resolved_trades)
    wins = sum(1 for r in resolved_trades if float(r.get("net_pnl_inr") or 0.0) > 0.0)
    losses = sum(1 for r in resolved_trades if float(r.get("net_pnl_inr") or 0.0) <= 0.0)
    gross_pnl = round(sum(float(r.get("gross_pnl_inr") or 0.0) for r in resolved_trades), 2)
    net_pnl = round(sum(float(r.get("net_pnl_inr") or 0.0) for r in resolved_trades), 2)
    charges = round(sum(float(r.get("charges_inr") or 0.0) for r in resolved_trades), 2)
    slippage = round(sum(float(r.get("slippage_inr") or 0.0) for r in resolved_trades), 2)

    r_vals = [float(r.get("realized_r") or 0.0) for r in resolved_trades]
    avg_r = round(sum(r_vals) / n_tr, 4) if n_tr else 0.0
    hold_vals = [int(r.get("holding_minutes") or 0) for r in resolved_trades]
    avg_hold = round(sum(hold_vals) / n_tr, 1) if n_tr else 0.0

    gross_wins = sum(float(r.get("net_pnl_inr") or 0.0) for r in resolved_trades if float(r.get("net_pnl_inr") or 0.0) > 0.0)
    gross_losses = abs(sum(float(r.get("net_pnl_inr") or 0.0) for r in resolved_trades if float(r.get("net_pnl_inr") or 0.0) <= 0.0))
    pf = round(gross_wins / gross_losses, 2) if gross_losses > 0 else (round(gross_wins, 2) if gross_wins > 0 else 0.0)

    # Sequential max drawdown over chronological resolved trades
    resolved_chrono = sorted(resolved_trades, key=lambda x: str(x.get("resolved_ist") or x.get("created_ist") or ""))
    eq = float(initial_capital_inr)
    peak = eq
    max_dd = 0.0
    for tr in resolved_chrono:
        eq = max(1.0, eq + float(tr.get("net_pnl_inr") or 0.0))
        peak = max(peak, eq)
        max_dd = max(max_dd, ((peak - eq) / peak) * 100.0)

    sl_cnt = sum(1 for r in resolved_trades if r.get("outcome_label") == "STOP_LOSS")
    tgt_cnt = sum(1 for r in resolved_trades if r.get("outcome_label") in ("WIN_T1", "WIN_T2"))
    min_smpl = int(settings.backtest.MIN_STATISTICAL_SAMPLE)
    sample_ok = n_tr >= min_smpl
    win_rate = round((wins / n_tr) * 100.0, 2) if (sample_ok and n_tr > 0) else None

    return {
        "total_signals": total_signals,
        "valid_simulated_trades": n_tr,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": win_rate,
        "sample_sufficient": sample_ok,
        "min_sample_threshold": min_smpl,
        "win_rate_note": "Statistically qualified" if sample_ok else f"Insufficient sample (<{min_smpl} trades)",
        "gross_pnl_inr": gross_pnl,
        "net_pnl_inr": net_pnl,
        "charges_inr": charges,
        "slippage_inr": slippage,
        "expectancy_r": avg_r,
        "avg_r": avg_r,
        "profit_factor": pf,
        "max_drawdown_pct": round(max_dd, 2),
        "avg_holding_minutes": avg_hold,
        "sl_count": sl_cnt,
        "target_hit_count": tgt_cnt,
        "invalidated_count": invalidated_cnt,
        "no_trade_count": no_trade_cnt,
    }


class ShadowValidationEngine:
    """
    Records immutable shadow decisions (RL + deterministic strategy candidates),
    resolves pending shadow signals on subsequent OHLCV bars with conservative
    ambiguous-bar ordering & full transaction costs, links rewards to rl_experiences,
    and produces multi-dimensional shadow validation scoreboards.
    """

    def __init__(
        self,
        storage: AssistantStorage,
        rl_shadow: Optional[RLShadowEngine] = None,
        cost_config: Optional[IndiaEquityCostConfig] = None,
        reward_config: Optional[RewardConfig] = None,
    ):
        self.storage = storage
        self.reward_config = reward_config or RewardConfig()
        self.rl_shadow = rl_shadow or RLShadowEngine(storage, reward_config=self.reward_config)
        self.base_cost_config = (cost_config or IndiaEquityCostConfig()).normalized()

    def evaluate_and_record_signal(
        self,
        df: Optional[pd.DataFrame],
        symbol: str,
        exchange: str = "NSE",
        timeframe: str = "5m",
        provider: str = "yfinance",
        now_dt: Optional[datetime.datetime] = None,
        is_market_open: Optional[bool] = None,
        news_items: Optional[List[Dict[str, Any]]] = None,
        index_df: Optional[pd.DataFrame] = None,
        capital_inr: float = 100_000.0,
        daily_pnl_inr: float = 0.0,
        trades_today: int = 0,
        consecutive_losses: int = 0,
        open_positions: int = 0,
        strategy_ids: Optional[Tuple[str, ...]] = None,
        enforce_time_rules: bool = True,
        market_profile: Optional[Dict[str, Any]] = None,
        order_book: Optional[Dict[str, Any]] = None,
        record_no_trade: bool = True,
    ) -> Dict[str, Any]:
        sym = str(symbol or "").upper().strip()
        ex = str(exchange or "NSE").upper().strip()
        tf = str(timeframe or "5m").lower().strip()
        ref_dt = _to_ist(now_dt or datetime.datetime.now(IST))
        session_bucket = classify_session_bucket(ref_dt)

        # 1. Resolve any previously OPEN/PENDING shadow signals on strictly subsequent bars first
        reconciled = self.reconcile_shadow_signals(sym, df, exchange=ex, now_dt=ref_dt)

        # 2. Validate market data freshness & structural quality strictly
        quality = assess_dataframe_quality(
            df,
            symbol=sym,
            exchange=ex,
            timeframe=tf,
            provider=provider,
            now_dt=ref_dt,
            is_market_open=is_market_open,
        )
        if quality.validation_status != ValidationStatus.OK.value or quality.freshness in (
            FreshnessStatus.MISSING.value,
            FreshnessStatus.INVALID.value,
            FreshnessStatus.STALE.value,
        ):
            sig_id = None
            if record_no_trade:
                sig_id = self.storage.record_shadow_signal(
                    {
                        "created_ist": ref_dt.isoformat(timespec="seconds"),
                        "exchange": ex,
                        "symbol": sym,
                        "timeframe": tf,
                        "strategy_id": "DATA_QUALITY_GATE",
                        "strategy_version": "1.0.0",
                        "rl_model_version": (self.storage.get_active_rl_model() or {}).get("model_version", "NONE_UNAPPROVED"),
                        "market_regime": MarketRegime.UNVERIFIED.value,
                        "session_bucket": session_bucket,
                        "decision": "NO_TRADE",
                        "data_provider": provider,
                        "data_timestamp": quality.source_timestamp,
                        "data_freshness": quality.freshness,
                        "decision_explanation": quality.error or f"Data rejected ({quality.freshness} / {quality.validation_status}).",
                        "validation_status": f"REJECTED_{quality.freshness}",
                        "dedup_key": f"dq:{ex}:{sym}:{tf}:{quality.freshness}:{quality.source_timestamp}" if quality.source_timestamp else "",
                    }
                )
            return {
                "shadow_only": True,
                "manual_only": True,
                "order_executed": False,
                "valid": False,
                "signal_id": sig_id,
                "decision": "NO_TRADE",
                "data_freshness": quality.freshness,
                "validation_status": quality.validation_status,
                "explanation": quality.error or f"Market data unusable ({quality.freshness}).",
                "reconciled": reconciled,
                "selected_setup": None,
            }

        # 3. Deterministic strategy candidates from implemented catalogue (calibrated by live accuracy loop)
        from core.adaptive_calibration import get_cached_or_compute_calibration

        cal_profile = get_cached_or_compute_calibration(self.storage)
        dyn_disabled = set(cal_profile.get("disabled_strategies") or ())
        cal_strategies = cal_profile.get("strategies") or {}
        sb_merged: Dict[str, Dict[str, Any]] = {}
        for sid_k, s_meta in cal_strategies.items():
            if isinstance(s_meta, dict):
                sb_merged[sid_k] = {
                    **s_meta,
                    "eval_metrics": {
                        "win_rate_pct": s_meta.get("win_rate_pct"),
                        "trades": int(s_meta.get("trades") or 0),
                    },
                }

        cand_res = generate_candidate_setups(
            df=df,
            symbol=sym,
            exchange=ex,
            timeframe=tf,
            provider=provider,
            now_dt=ref_dt,
            is_market_open=is_market_open,
            capital_inr=capital_inr,
            disabled_strategies=dyn_disabled or None,
            scoreboard_by_strategy=sb_merged or None,
            strategy_ids=strategy_ids,
            index_df=index_df,
            market_profile=market_profile,
            order_book=order_book,
            consecutive_losses=consecutive_losses,
            open_positions=open_positions,
        )
        all_cands: List[StrategySetup] = cand_res.get("all_candidates", [])
        cand_summary = {
            "long_eligible": len(cand_res.get("long_candidates", [])),
            "short_eligible": len(cand_res.get("short_candidates", [])),
            "best_rr": max([float(getattr(c, "risk_reward", 0.0) or 0.0) for c in all_cands], default=0.0),
        }

        obs: RLObservation = build_market_observation(
            df=df,
            symbol=sym,
            exchange=ex,
            timeframe=tf,
            provider=provider,
            now_dt=ref_dt,
            is_market_open=is_market_open,
            news_items=news_items,
            capital_inr=capital_inr,
            daily_pnl_inr=daily_pnl_inr,
            daily_loss_cap_pct=settings.trading.DAILY_LOSS_CAP_PCT,
            trades_today=trades_today,
            index_df=index_df,
            candidate_summary=cand_summary,
        )

        # 4. Evaluate approved RL selector if active; fall back honestly to deterministic selector
        rl_out = self.rl_shadow.evaluate_live_observation(
            df=df,
            symbol=sym,
            exchange=ex,
            timeframe=tf,
            provider=provider,
            now_dt=ref_dt,
            is_market_open=is_market_open,
            news_items=news_items,
            capital_inr=capital_inr,
            daily_pnl_inr=daily_pnl_inr,
            trades_today=trades_today,
            enforce_time_rules=enforce_time_rules,
            record=True,
            index_df=index_df,
            selector_mode=True,
            strategy_ids=strategy_ids,
            consecutive_losses=consecutive_losses,
            open_positions=open_positions,
        )

        rl_ver = str(rl_out.get("model_version") or "NONE_UNAPPROVED")
        rl_status = str(rl_out.get("model_status") or "").upper()
        rl_act = str(rl_out.get("selected_action") or "NO_TRADE").upper()
        chosen_setup: Optional[StrategySetup] = None
        decision = "NO_TRADE"
        validation_status = "NO_SETUP"
        explanation = str(rl_out.get("explanation") or "")

        _fallback_versions = {"NONE_UNAPPROVED", "UNAVAILABLE_DEPENDENCY", "NONE", ""}
        _fallback_statuses = {
            "NO_APPROVED_MODEL",
            "UNAVAILABLE_DEPENDENCY",
            "WORKER_UNAVAILABLE",
            "INFERENCE_ERROR",
            "UNAVAILABLE",
        }
        rl_model_usable = (rl_ver not in _fallback_versions) and (rl_status not in _fallback_statuses)

        if rl_model_usable:
            if rl_act in ("LONG", "SHORT"):
                pool = cand_res["long_candidates"] if rl_act == "LONG" else cand_res["short_candidates"]
                chosen_setup = select_best_candidate_setup(pool, session_bucket=session_bucket, regime=obs.market_regime)
                if chosen_setup is not None:
                    decision = chosen_setup.direction
                    validation_status = "ELIGIBLE"
                else:
                    decision = "NO_TRADE"
                    validation_status = "NO_CANDIDATE_MATCH"
            else:
                decision = "NO_TRADE"
                validation_status = "RL_VETO_OR_NO_TRADE" if not rl_out.get("risk_vetoes") else "BLOCKED_RISK"
        else:
            if rl_status and rl_status != "NO_APPROVED_MODEL":
                fallback_note = f"RL fallback active ({rl_status}:{rl_ver}); evaluating deterministic setups."
                explanation = f"{fallback_note} {explanation}".strip() if explanation else fallback_note
            # No approved RL model -> select highest-ranked deterministic eligible setup without fabricating AI signal
            if all_cands:
                # Check directional conflict across eligible candidates if neither direction dominates
                longs = cand_res.get("long_candidates", [])
                shorts = cand_res.get("short_candidates", [])
                if longs and shorts:
                    best_l = select_best_candidate_setup(longs, session_bucket=session_bucket, regime=obs.market_regime)
                    best_s = select_best_candidate_setup(shorts, session_bucket=session_bucket, regime=obs.market_regime)
                    if best_l and best_s and float(best_l.risk_reward or 0) == float(best_s.risk_reward or 0):
                        decision = "NO_TRADE"
                        validation_status = "CONFLICTING_CANDIDATES"
                        explanation = "Conflicting LONG and SHORT eligible candidates with equal R:R; deterministic shadow records NO_TRADE."
                    else:
                        chosen_setup = select_best_candidate_setup(all_cands, session_bucket=session_bucket, regime=obs.market_regime)
                else:
                    chosen_setup = select_best_candidate_setup(all_cands, session_bucket=session_bucket, regime=obs.market_regime)

                if chosen_setup is not None:
                    decision = chosen_setup.direction
                    validation_status = "ELIGIBLE"
                    explanation = (
                        f"{chosen_setup.explanation} [RL fallback: {rl_status or rl_ver}]"
                        if (rl_status and rl_status != "NO_APPROVED_MODEL")
                        else chosen_setup.explanation
                    )
            else:
                decision = "NO_TRADE"
                validation_status = "NO_ELIGIBLE_CANDIDATE"
                explanation = "No catalogue setup satisfied entry, liquidity, or risk criteria."

        # Check time gate defensively before allowing a directional shadow signal
        hhmm = ref_dt.strftime("%H:%M")
        if enforce_time_rules and decision in ("LONG", "SHORT"):
            if is_market_open is False or hhmm < settings.trading.MARKET_OPEN_BLOCK_END or hhmm >= settings.trading.NO_NEW_ENTRY_AFTER:
                decision = "NO_TRADE"
                validation_status = "BLOCKED_TIME_WINDOW"
                explanation = f"Intraday entry window guard ({hhmm} IST) prevented shadow {chosen_setup.direction if chosen_setup else ''}."
                chosen_setup = None

        # Duplicate check for exact same active directional setup + data_timestamp
        existing_open = self.storage.get_shadow_signals(
            limit=40, evaluation_status="PENDING", symbol=sym, exchange=ex,
        )
        strat_id = chosen_setup.strategy_id if chosen_setup else "CATALOGUE_NO_TRADE"
        strat_ver = chosen_setup.strategy_version if chosen_setup else "1.0.0"
        duplicate = any(
            r["strategy_id"] == strat_id
            and r["decision"] == decision
            and (r.get("data_timestamp") == quality.source_timestamp or decision in ("LONG", "SHORT"))
            for r in existing_open
        )
        if duplicate and decision in ("LONG", "SHORT"):
            return {
                "shadow_only": True,
                "manual_only": True,
                "order_executed": False,
                "valid": True,
                "duplicate_skipped": True,
                "signal_id": existing_open[0]["signal_id"],
                "decision": decision,
                "selected_setup": chosen_setup.to_dict() if chosen_setup else None,
                "reconciled": reconciled,
                "rl_output": rl_out,
            }

        sig_id: Optional[str] = None
        if decision in ("LONG", "SHORT") or record_no_trade:
            targets = list(chosen_setup.targets) if chosen_setup else []
            t1 = float(targets[0]) if len(targets) >= 1 else None
            t2 = float(targets[1]) if len(targets) >= 2 else t1
            nt_dedup = (
                f"nt:{ex}:{sym}:{tf}:{strat_id}:{validation_status}:{quality.source_timestamp}"
                if (decision == "NO_TRADE" and quality.source_timestamp)
                else ""
            )
            sig_id = self.storage.record_shadow_signal(
                {
                    "created_ist": ref_dt.isoformat(timespec="seconds"),
                    "exchange": ex,
                    "symbol": sym,
                    "timeframe": tf,
                    "strategy_id": strat_id,
                    "strategy_version": strat_ver,
                    "rl_model_version": rl_ver,
                    "market_regime": chosen_setup.market_regime if chosen_setup else obs.market_regime,
                    "session_bucket": chosen_setup.session_bucket if chosen_setup else session_bucket,
                    "decision": decision,
                    "entry_trigger": chosen_setup.entry_price if chosen_setup else None,
                    "stop_loss": chosen_setup.stop_loss if chosen_setup else None,
                    "target_1": t1,
                    "target_2": t2,
                    "invalidation_conditions": chosen_setup.invalidation_conditions if chosen_setup else [],
                    "observation": obs.to_dict(),
                    "data_provider": provider,
                    "data_timestamp": quality.source_timestamp,
                    "data_freshness": quality.freshness,
                    "decision_explanation": explanation,
                    "validation_status": validation_status,
                    "rl_decision_id": rl_out.get("decision_id") or "",
                    "dedup_key": nt_dedup,
                }
            )

        return {
            "shadow_only": True,
            "manual_only": True,
            "order_executed": False,
            "valid": True,
            "duplicate_skipped": False,
            "signal_id": sig_id,
            "decision": decision,
            "strategy_id": strat_id,
            "strategy_version": strat_ver,
            "rl_model_version": rl_ver,
            "market_regime": obs.market_regime,
            "session_bucket": session_bucket,
            "data_timestamp": quality.source_timestamp,
            "data_freshness": quality.freshness,
            "validation_status": validation_status,
            "selected_setup": chosen_setup.to_dict() if chosen_setup else None,
            "canonical_observation": obs.to_dict(),
            "candidate_counts": cand_res.get("counts", {}),
            "explanation": explanation,
            "reconciled": reconciled,
            "rl_output": rl_out,
        }

    def reconcile_shadow_signals(
        self,
        symbol: str,
        chart_df: Optional[pd.DataFrame],
        exchange: str = "NSE",
        now_dt: Optional[datetime.datetime] = None,
    ) -> List[Dict[str, Any]]:
        """
        Evaluate all PENDING shadow signals using strictly subsequent OHLCV bars
        (bar timestamp > signal data_timestamp) without modifying original shadow_signals.
        Applies conservative SL-before-target ordering when an OHLCV candle hits both bounds.
        """
        if chart_df is None or chart_df.empty:
            return []

        sym = str(symbol or "").upper().strip()
        ex = str(exchange or "NSE").upper().strip()
        pending = self.storage.get_shadow_signals(
            limit=100, evaluation_status="PENDING", symbol=sym, exchange=ex,
        )
        if not pending:
            return []

        cost_cfg = IndiaEquityCostConfig(
            exchange=ex,
            segment_mode="INTRADAY",
            slippage_bps_per_side=self.base_cost_config.slippage_bps_per_side,
            impact_cost_bps_per_side=self.base_cost_config.impact_cost_bps_per_side,
            spread_bps=self.base_cost_config.spread_bps,
        ).normalized()
        cost_ver = f"{cost_cfg.exchange}:{cost_cfg.segment_mode}:v2({cost_cfg.rate_source})"

        df_sorted = chart_df.sort_index()
        updates: List[Dict[str, Any]] = []

        for sig in pending:
            if sig.get("decision") not in ("LONG", "SHORT"):
                continue
            entry = float(sig.get("entry_trigger") or 0.0)
            sl = float(sig.get("stop_loss") or 0.0)
            t1 = float(sig.get("target_1") or 0.0)
            if entry <= 0 or sl <= 0 or t1 <= 0:
                continue

            birth_iso = sig.get("data_timestamp") or sig.get("created_ist")
            try:
                birth_epoch = pd.Timestamp(birth_iso).timestamp()
            except Exception:
                continue

            is_long = sig["decision"] == "LONG"
            risk_sh = max(0.01, abs(entry - sl))
            qty = max(1, int((settings.trading.CAPITAL_INR * (settings.backtest.RISK_PER_TRADE_PCT / 100.0)) // risk_sh))
            init_risk_inr = risk_sh * qty

            mae_r = float(sig.get("mae_r") or 0.0)
            mfe_r = float(sig.get("mfe_r") or 0.0)
            outcome_label: Optional[str] = None
            ev_status = "RESOLVED"
            raw_exit = entry
            exit_ts_str = ""
            ambig_note = ""

            for ts, row in df_sorted.iterrows():
                try:
                    bar_ep = pd.Timestamp(ts).timestamp()
                except Exception:
                    continue
                if bar_ep <= birth_epoch:
                    continue

                hi = float(row["High"])
                lo = float(row["Low"])
                cls = float(row["Close"])
                ts_ist = _to_ist(ts)
                hhmm = ts_ist.strftime("%H:%M")

                if is_long:
                    mae_r = max(mae_r, max(0.0, (entry - lo) / risk_sh))
                    mfe_r = max(mfe_r, max(0.0, (hi - entry) / risk_sh))
                    hit_sl = lo <= sl
                    hit_t1 = hi >= t1
                else:
                    mae_r = max(mae_r, max(0.0, (hi - entry) / risk_sh))
                    mfe_r = max(mfe_r, max(0.0, (entry - lo) / risk_sh))
                    hit_sl = hi >= sl
                    hit_t1 = lo <= t1

                # Conservative ambiguity rule: cannot verify intrabar path inside OHLCV -> assume SL first
                if hit_sl and hit_t1:
                    outcome_label = "STOP_LOSS"
                    raw_exit = sl
                    exit_ts_str = ts_ist.isoformat(timespec="seconds")
                    ambig_note = "CONSERVATIVE_SL_BEFORE_TARGET (same OHLCV candle touched both SL and Target)"
                    break
                if hit_sl:
                    outcome_label = "STOP_LOSS"
                    raw_exit = sl
                    exit_ts_str = ts_ist.isoformat(timespec="seconds")
                    break
                if hit_t1:
                    outcome_label = "WIN_T1"
                    raw_exit = t1
                    exit_ts_str = ts_ist.isoformat(timespec="seconds")
                    break

                # Same-day session close enforcement for cash intraday setups (no overnight short carry)
                birth_date = _to_ist(pd.Timestamp(birth_iso)).date()
                if hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME or ts_ist.date() > birth_date:
                    outcome_label = "EOD_SQUAREOFF"
                    raw_exit = cls
                    exit_ts_str = ts_ist.isoformat(timespec="seconds")
                    break

            if outcome_label is None:
                # Check if now_dt crossed EOD past the latest bar without resolve
                if now_dt is not None:
                    now_ist = _to_ist(now_dt)
                    birth_date = _to_ist(pd.Timestamp(birth_iso)).date()
                    if now_ist.date() > birth_date and not df_sorted.empty:
                        outcome_label = "EXPIRED"
                        ev_status = "EXPIRED"
                        raw_exit = float(df_sorted["Close"].iloc[-1])
                        exit_ts_str = now_ist.isoformat(timespec="seconds")

            if outcome_label:
                c_res = calculate_trade_costs(
                    direction=sig["decision"],
                    raw_entry=entry,
                    raw_exit=raw_exit,
                    qty=qty,
                    cost_config=cost_cfg,
                )
                r_mult = round(float(c_res["net_pnl_inr"]) / max(0.01, init_risk_inr), 4)
                try:
                    hold_m = max(1, int((_to_ist(exit_ts_str) - _to_ist(birth_iso)).total_seconds() // 60))
                except Exception:
                    hold_m = 5

                r_obj = compute_trade_reward(
                    action=sig["decision"],
                    net_pnl_inr=c_res["net_pnl_inr"],
                    gross_pnl_inr=c_res["gross_pnl_inr"],
                    initial_risk_inr=init_risk_inr,
                    transaction_costs_inr=c_res["total_friction_inr"],
                    mae_r=mae_r,
                    mfe_r=mfe_r,
                    is_hypothetical_simulation=True,
                    config=self.reward_config,
                )
                self.storage.finalize_shadow_outcome(
                    {
                        "signal_id": sig["signal_id"],
                        "evaluation_status": ev_status,
                        "outcome_label": outcome_label,
                        "exit_price": c_res["fill_exit"],
                        "exit_timestamp": exit_ts_str,
                        "holding_minutes": hold_m,
                        "mae_r": mae_r,
                        "mfe_r": mfe_r,
                        "gross_pnl_inr": c_res["gross_pnl_inr"],
                        "charges_inr": c_res["statutory_and_brokerage_inr"],
                        "slippage_inr": c_res["slippage_inr"],
                        "net_pnl_inr": c_res["net_pnl_inr"],
                        "realized_r": r_mult,
                        "reward_final": r_obj.final_reward,
                        "reward_components": r_obj.to_dict(),
                        "cost_model_version": cost_ver,
                        "ambiguous_bar_assumption": ambig_note,
                        "evaluation_note": f"Hypothetical {outcome_label} @ ₹{c_res['fill_exit']:.2f} ({'ambiguous bar assumed SL-first' if ambig_note else 'sequential bar resolution'})",
                    }
                )
                # Finalize linked RL experience if still OPEN
                rl_did = sig.get("rl_decision_id")
                if rl_did:
                    try:
                        self.storage.finalize_rl_experience(
                            decision_id=rl_did,
                            outcome_status=outcome_label,
                            exit_price=c_res["fill_exit"],
                            exit_timestamp=exit_ts_str,
                            gross_pnl_inr=c_res["gross_pnl_inr"],
                            net_pnl_inr=c_res["net_pnl_inr"],
                            transaction_costs_inr=c_res["total_friction_inr"],
                            mae_r=mae_r,
                            mfe_r=mfe_r,
                            reward_components=r_obj.to_dict(),
                            final_reward=r_obj.final_reward,
                        )
                    except Exception:
                        pass

                updates.append(
                    {
                        "signal_id": sig["signal_id"],
                        "symbol": sym,
                        "exchange": ex,
                        "strategy_id": sig["strategy_id"],
                        "decision": sig["decision"],
                        "outcome_label": outcome_label,
                        "net_pnl_inr": c_res["net_pnl_inr"],
                        "realized_r": r_mult,
                        "ambiguous_bar_assumption": ambig_note,
                    }
                )
            else:
                self.storage.touch_shadow_outcome_evaluation(
                    sig["signal_id"],
                    mae_r=mae_r,
                    mfe_r=mfe_r,
                    note="Active shadow monitoring on latest market bar.",
                )

        return updates

    def compute_shadow_scoreboard(self, limit: int = 500) -> Dict[str, Any]:
        """Compute separated Shadow Validation statistics across every required dimension."""
        rows = self.storage.get_shadow_signals(limit=limit)
        if not rows:
            empty = _group_metrics([])
            return {
                "scope": "LIVE_SHADOW_ONLY",
                "validation_period": "No shadow observations recorded yet",
                "overall": empty,
                "by_strategy": {},
                "by_strategy_version": {},
                "by_symbol": {},
                "by_exchange": {},
                "by_timeframe": {},
                "by_session_bucket": {},
                "by_market_regime": {},
                "by_rl_model_version": {},
            }

        def _bucket(key_fn) -> Dict[str, Dict[str, Any]]:
            groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for r in rows:
                groups[str(key_fn(r) or "UNKNOWN")].append(r)
            return {k: _group_metrics(v) for k, v in sorted(groups.items())}

        ts_vals = sorted(str(r.get("created_ist") or "") for r in rows if r.get("created_ist"))
        period = f"{ts_vals[0]} -> {ts_vals[-1]}" if ts_vals else "N/A"
        return {
            "scope": "LIVE_SHADOW_ONLY",
            "validation_period": period,
            "overall": _group_metrics(rows),
            "by_strategy": _bucket(lambda r: r.get("strategy_id")),
            "by_strategy_version": _bucket(lambda r: f"{r.get('strategy_id')} v{r.get('strategy_version')}"),
            "by_symbol": _bucket(lambda r: r.get("symbol")),
            "by_exchange": _bucket(lambda r: r.get("exchange")),
            "by_timeframe": _bucket(lambda r: r.get("timeframe")),
            "by_session_bucket": _bucket(lambda r: r.get("session_bucket")),
            "by_market_regime": _bucket(lambda r: r.get("market_regime")),
            "by_rl_model_version": _bucket(lambda r: r.get("rl_model_version")),
        }
