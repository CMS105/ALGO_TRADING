"""
core/rl/shadow.py — Non-executing live & replay Shadow Mode RL inference engine.
Uses only approved RL model checkpoints + validated market observations, obeys RiskAgent
limits cleanly, keeps simulated shadow positions isolated from user_positions, records
immutable RL decisions, and calculates realized rewards when outcomes complete.
"""

from __future__ import annotations

import datetime
import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from config import settings
from core.backtesting import IndiaEquityCostConfig, calculate_trade_costs
from core.market_data import FreshnessStatus
from core.rl.observation import RLObservation, build_market_observation
from core.rl.policy import (
    ACTION_NAMES,
    TORCH_AVAILABLE,
    TORCH_IMPORT_ERROR,
    DoubleDQNPolicy,
    RLAction,
    SELECTOR_ACTION_NAMES,
    legal_action_mask,
    select_best_candidate_setup,
)
from core.rl.reward import RewardConfig, compute_trade_reward
from core.storage import AssistantStorage, IST, now_ist_str
from core.jobs import JobQueueService, JobType
from core.strategy_catalogue import classify_session_bucket
from core.strategy_engine import MarketRegime, SHORT_CASH_CONSTRAINT, generate_candidate_setups


class RLShadowEngine:
    """
    Decision-support shadow-mode inference engine.
    Never places live broker orders and never modifies real user holdings (`user_positions`).
    """

    def __init__(
        self,
        storage: AssistantStorage,
        reward_config: Optional[RewardConfig] = None,
    ):
        self.storage = storage
        self.reward_config = reward_config or RewardConfig()
        self._cached_policy: Optional[DoubleDQNPolicy] = None
        self._cached_version: Optional[str] = None

    @property
    def runtime_status(self) -> Dict[str, Any]:
        """Report optional PyTorch availability without affecting the web/API runtime."""
        return {
            "torch_available": TORCH_AVAILABLE,
            "runtime_dependency_status": "AVAILABLE" if TORCH_AVAILABLE else "UNAVAILABLE_DEPENDENCY",
            "dependency_error": TORCH_IMPORT_ERROR,
        }

    def _load_active_policy(self) -> Optional[DoubleDQNPolicy]:
        if not TORCH_AVAILABLE:
            self._cached_policy = None
            self._cached_version = None
            return None
        active = self.storage.get_active_rl_model()
        if not active:
            self._cached_policy = None
            self._cached_version = None
            return None
        ver = active["model_version"]
        if self._cached_policy is not None and self._cached_version == ver:
            return self._cached_policy
        path = active.get("artifact_path") or ""
        if (not path or not os.path.exists(path)):
            try:
                from core.rl.artifacts import RLArtifactStore
                materialized = RLArtifactStore(self.storage).materialize_checkpoint(ver, preferred_path=path or None)
                if materialized:
                    path = materialized
            except Exception:
                pass
        if path and os.path.exists(path):
            self._cached_policy = DoubleDQNPolicy.load(path)
            self._cached_version = ver
            return self._cached_policy
        return None

    def reconcile_shadow_positions(
        self,
        symbol: str,
        chart_df: Optional[pd.DataFrame],
        exchange: str = "NSE",
        now_dt: Optional[datetime.datetime] = None,
    ) -> List[Dict[str, Any]]:
        """
        Monitor OPEN SHADOW decisions on subsequent bars (strictly after decision data_timestamp).
        Finalizes completed SL/T1/square-off outcomes without modifying prediction fields.
        """
        if chart_df is None or chart_df.empty:
            return []

        sym = str(symbol or "").upper().strip()
        ex = str(exchange or "NSE").upper().strip()
        open_rows = self.storage.get_rl_experiences(limit=50, mode="SHADOW", status="OPEN", symbol=sym, exchange=ex)
        active_pos_rows = [r for r in open_rows if r.get("selected_action") in ("LONG", "SHORT")]
        if not active_pos_rows:
            return []

        ltp = float(chart_df["Close"].iloc[-1])
        hi = float(chart_df["High"].iloc[-1])
        lo = float(chart_df["Low"].iloc[-1])
        last_ts = pd.Timestamp(chart_df.index[-1])
        last_dt = last_ts.to_pydatetime()
        last_dt = last_dt.replace(tzinfo=IST) if last_dt.tzinfo is None else last_dt.astimezone(IST)
        ref_dt = now_dt or last_dt
        hhmm = ref_dt.astimezone(IST).strftime("%H:%M")

        updates: List[Dict[str, Any]] = []
        cost_cfg = IndiaEquityCostConfig(exchange=ex, segment_mode="INTRADAY")

        for row in active_pos_rows:
            birth_ts = row.get("data_timestamp")
            if birth_ts:
                try:
                    if last_ts.timestamp() <= pd.Timestamp(birth_ts).timestamp():
                        continue  # Do not resolve a shadow decision against its own birth bar
                except Exception:
                    pass

            entry = float(row.get("entry_price") or 0.0)
            sl = float(row.get("stop_loss") or 0.0)
            t1 = float(row.get("target_1") or 0.0)
            qty = max(1, int(row.get("qty_shares") or 1))
            if entry <= 0 or sl <= 0:
                continue

            is_long = row["selected_action"] == "LONG"
            risk_sh = max(0.01, abs(entry - sl))
            init_risk_inr = risk_sh * qty

            # Track adverse & favorable excursion on subsequent bar
            if is_long:
                mae_r = max(0.0, (entry - lo) / risk_sh)
                mfe_r = max(0.0, (hi - entry) / risk_sh)
            else:
                mae_r = max(0.0, (hi - entry) / risk_sh)
                mfe_r = max(0.0, (entry - lo) / risk_sh)

            outcome = None
            raw_exit = ltp
            if is_long:
                if lo <= sl:
                    outcome, raw_exit = "STOP_LOSS", sl
                elif hi >= t1:
                    outcome, raw_exit = "WIN_T1", t1
            else:
                if hi >= sl:
                    outcome, raw_exit = "STOP_LOSS", sl
                elif lo <= t1:
                    outcome, raw_exit = "WIN_T1", t1

            if outcome is None and hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME:
                outcome, raw_exit = "EOD_SQUAREOFF", ltp

            if outcome:
                c_res = calculate_trade_costs(
                    direction=row["selected_action"],
                    raw_entry=entry,
                    raw_exit=raw_exit,
                    qty=qty,
                    cost_config=cost_cfg,
                )
                r_obj = compute_trade_reward(
                    action=row["selected_action"],
                    net_pnl_inr=c_res["net_pnl_inr"],
                    gross_pnl_inr=c_res["gross_pnl_inr"],
                    initial_risk_inr=init_risk_inr,
                    transaction_costs_inr=c_res["total_friction_inr"],
                    mae_r=mae_r,
                    mfe_r=mfe_r,
                    config=self.reward_config,
                )
                self.storage.finalize_rl_experience(
                    decision_id=row["decision_id"],
                    outcome_status=outcome,
                    exit_price=c_res["fill_exit"],
                    exit_timestamp=last_dt.isoformat(timespec="seconds"),
                    gross_pnl_inr=c_res["gross_pnl_inr"],
                    net_pnl_inr=c_res["net_pnl_inr"],
                    transaction_costs_inr=c_res["total_friction_inr"],
                    mae_r=mae_r,
                    mfe_r=mfe_r,
                    reward_components=r_obj.to_dict(),
                    final_reward=r_obj.final_reward,
                )
                updates.append(
                    {
                        "decision_id": row["decision_id"],
                        "symbol": sym,
                        "outcome_status": outcome,
                        "exit_price": c_res["fill_exit"],
                        "net_pnl_inr": c_res["net_pnl_inr"],
                        "final_reward": r_obj.final_reward,
                    }
                )
        return updates

    @staticmethod
    def _serialize_bars(frame: Optional[pd.DataFrame], limit: int = 260) -> List[Dict[str, Any]]:
        if frame is None or frame.empty:
            return []
        rows: List[Dict[str, Any]] = []
        for idx, row in frame.tail(limit).iterrows():
            item: Dict[str, Any] = {"timestamp": pd.Timestamp(idx).isoformat()}
            for key, value in row.items():
                try:
                    item[str(key)] = float(value) if pd.notna(value) else None
                except (TypeError, ValueError):
                    item[str(key)] = None
            rows.append(item)
        return rows

    def _evaluate_remote_observation(self, **kwargs: Any) -> Dict[str, Any]:
        """Submit a bounded, non-executing inference request to the dedicated PyTorch worker."""
        sym = str(kwargs.get("symbol") or "")
        ex = str(kwargs.get("exchange") or "NSE")
        tf = str(kwargs.get("timeframe") or "5m")
        df = kwargs.get("df")
        fallback = {
            "shadow_only": True,
            "manual_only": True,
            "order_executed": False,
            "valid": bool(df is not None and not df.empty),
            "symbol": sym,
            "exchange": ex,
            "timeframe": tf,
            "selected_action": RLAction.NO_TRADE.name,
            "rl_action_label": RLAction.NO_TRADE.name,
            "selected_strategy_id": None,
            "model_status": "WORKER_UNAVAILABLE",
            "model_version": "NONE_UNAPPROVED",
            "runtime_dependency_status": "REMOTE_WORKER_REQUIRED",
            "explanation": "Dedicated RL worker is not responding; neural inference safely defaults to NO_TRADE. The deterministic strategy selector remains separate.",
            "decision_id": None,
            "inference_backend": "remote_worker_unavailable",
        }
        if df is None or df.empty:
            fallback["valid"] = False
            fallback["explanation"] = "No validated OHLCV bars were supplied for RL inference."
            return fallback

        params = {
            key: kwargs.get(key)
            for key in (
                "symbol", "exchange", "timeframe", "provider", "is_market_open",
                "news_items", "capital_inr", "daily_pnl_inr", "trades_today",
                "strategy_context", "enforce_time_rules", "record", "selector_mode",
                "strategy_ids", "consecutive_losses", "open_positions",
            )
        }
        params["now_dt"] = kwargs["now_dt"].isoformat() if kwargs.get("now_dt") else None
        payload = {
            "params": params,
            "bars": self._serialize_bars(df),
            "index_bars": self._serialize_bars(kwargs.get("index_df"), limit=260),
        }
        queue = JobQueueService(self.storage)
        try:
            queued = queue.enqueue_job(
                JobType.RL_INFERENCE,
                payload=payload,
                max_retries=1,
                timeout_seconds=max(180, settings.worker.STUCK_JOB_TIMEOUT_SECONDS, int(settings.worker.RL_INFERENCE_TIMEOUT_SECONDS * 4)),
            )
            job_id = queued.get("job_id")
            if not job_id:
                fallback["explanation"] = "RL inference request could not be queued; neural inference safely defaults to NO_TRADE."
                return fallback

            deadline = time.monotonic() + max(0.5, settings.worker.RL_INFERENCE_TIMEOUT_SECONDS)
            while time.monotonic() < deadline:
                job = queue.get_job(job_id)
                if job:
                    status = str(job.get("status") or "").upper()
                    if status == "COMPLETED":
                        try:
                            result = json.loads(str(job.get("result_summary") or "{}"))
                            if isinstance(result, dict):
                                result["inference_backend"] = "dedicated_rl_worker"
                                return result
                        except (TypeError, ValueError, json.JSONDecodeError):
                            fallback["explanation"] = "RL worker returned an invalid inference result; safe NO_TRADE fallback applied."
                            return fallback
                    if status in ("DEAD_LETTER", "FAILED"):
                        fallback["explanation"] = f"RL inference worker job failed: {job.get('last_error') or status}. Safe NO_TRADE fallback applied."
                        return fallback
                time.sleep(0.25)
            fallback["inference_job_id"] = job_id
            fallback["explanation"] = (
                "Dedicated RL worker did not respond before the inference deadline; neural inference safely defaults to NO_TRADE. "
                "The queued job may still complete, but this request will not promote or execute a trade."
            )
            return fallback
        except Exception as exc:
            fallback["explanation"] = f"RL worker queue unavailable ({type(exc).__name__}); neural inference safely defaults to NO_TRADE."
            return fallback

    def evaluate_live_observation(
        self,
        df: Optional[pd.DataFrame],
        symbol: str,
        exchange: str = "NSE",
        timeframe: str = "5m",
        provider: str = "yfinance",
        now_dt: Optional[datetime.datetime] = None,
        is_market_open: Optional[bool] = None,
        news_items: Optional[List[Dict[str, Any]]] = None,
        capital_inr: float = 100_000.0,
        daily_pnl_inr: float = 0.0,
        trades_today: int = 0,
        strategy_context: str = "",
        enforce_time_rules: bool = True,
        record: bool = True,
        index_df: Optional[pd.DataFrame] = None,
        selector_mode: bool = True,
        strategy_ids: Optional[Tuple[str, ...]] = None,
        consecutive_losses: int = 0,
        open_positions: int = 0,
        force_local: bool = False,
    ) -> Dict[str, Any]:
        """
        Evaluate current market bar in strict non-executing SHADOW mode.
        Architecture:
          Deterministic strategy engine -> Candidate setups -> RL selector -> Independent risk controls -> Recommendation
        Reconciles completed shadow trades first, checks observation freshness/validity,
        respects RiskAgent guards, evaluates LONG/SHORT/NO_TRADE or HOLD/EXIT,
        and logs immutable rl_experiences records without executing orders or altering user_positions.
        """
        sym = str(symbol or "").upper().strip()
        ex = str(exchange or "NSE").upper().strip()
        tf = str(timeframe or "5m").lower().strip()
        ref_dt = (now_dt or datetime.datetime.now(IST)).astimezone(IST)
        session_bucket = classify_session_bucket(ref_dt)

        if settings.worker.RL_INFERENCE_REMOTE and not force_local:
            return self._evaluate_remote_observation(
                df=df, symbol=sym, exchange=ex, timeframe=tf, provider=provider,
                now_dt=ref_dt, is_market_open=is_market_open, news_items=news_items,
                capital_inr=capital_inr, daily_pnl_inr=daily_pnl_inr,
                trades_today=trades_today, strategy_context=strategy_context,
                enforce_time_rules=enforce_time_rules, record=record, index_df=index_df,
                selector_mode=selector_mode, strategy_ids=strategy_ids,
                consecutive_losses=consecutive_losses, open_positions=open_positions,
            )

        reconciled = self.reconcile_shadow_positions(sym, df, exchange=ex, now_dt=ref_dt)

        open_shadow = [
            r
            for r in self.storage.get_rl_experiences(limit=20, mode="SHADOW", status="OPEN", symbol=sym, exchange=ex)
            if r.get("selected_action") in ("LONG", "SHORT")
        ]
        cur_open = open_shadow[0] if open_shadow else None
        pos_side = cur_open["selected_action"] if cur_open else None

        unr_r = 0.0
        pos_exp = 0.0
        if cur_open and df is not None and not df.empty:
            ltp_now = float(df["Close"].iloc[-1])
            ent_px = float(cur_open.get("entry_price") or ltp_now)
            sl_px = float(cur_open.get("stop_loss") or ent_px)
            qty_now = int(cur_open.get("qty_shares") or 1)
            r_sh = max(0.01, abs(ent_px - sl_px))
            unr_r = ((ltp_now - ent_px) if pos_side == "LONG" else (ent_px - ltp_now)) / r_sh
            pos_exp = ltp_now * qty_now

        cand_res: Dict[str, Any] = {
            "long_candidates": [],
            "short_candidates": [],
            "all_candidates": [],
            "counts": {"total_evaluated": 0, "long_eligible": 0, "short_eligible": 0, "no_trade": 0},
        }
        cand_summary: Optional[Dict[str, Any]] = None
        if selector_mode and cur_open is None and df is not None and not df.empty:
            cand_res = generate_candidate_setups(
                df=df,
                symbol=sym,
                exchange=ex,
                timeframe=tf,
                provider=provider,
                now_dt=ref_dt,
                is_market_open=is_market_open,
                capital_inr=capital_inr,
                strategy_ids=strategy_ids,
                index_df=index_df,
                consecutive_losses=consecutive_losses,
                open_positions=open_positions,
            )
            all_c = cand_res.get("all_candidates", [])
            cand_summary = {
                "long_eligible": len(cand_res.get("long_candidates", [])),
                "short_eligible": len(cand_res.get("short_candidates", [])),
                "best_rr": max([float(getattr(c, "risk_reward", 0.0) or 0.0) for c in all_c], default=0.0),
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
            position_side=pos_side,
            unrealized_r=unr_r,
            capital_inr=capital_inr,
            position_exposure_inr=pos_exp,
            daily_pnl_inr=daily_pnl_inr,
            daily_loss_cap_pct=settings.trading.DAILY_LOSS_CAP_PCT,
            trades_today=trades_today,
            index_df=index_df,
            candidate_summary=cand_summary,
        )

        if not obs.valid or obs.freshness in (FreshnessStatus.STALE.value, FreshnessStatus.MISSING.value, FreshnessStatus.INVALID.value):
            return {
                "shadow_only": True,
                "manual_only": True,
                "order_executed": False,
                "valid": False,
                "symbol": sym,
                "exchange": ex,
                "timeframe": tf,
                "session_bucket": session_bucket,
                "selected_action": RLAction.NO_TRADE.name,
                "rl_action_label": RLAction.NO_TRADE.name,
                "selected_strategy_id": None,
                "candidate_counts": cand_res.get("counts", {}),
                "model_version": self._cached_version or "NONE",
                "explanation": obs.error or f"Observation rejected ({obs.freshness}).",
                "reconciled": reconciled,
                "decision_id": None,
            }

        policy = self._load_active_policy()
        if policy is None:
            dependency_missing = not TORCH_AVAILABLE
            return {
                "shadow_only": True,
                "manual_only": True,
                "order_executed": False,
                "valid": True,
                "symbol": sym,
                "exchange": ex,
                "timeframe": tf,
                "session_bucket": session_bucket,
                "market_regime": obs.market_regime,
                "observation_timestamp": obs.observation_timestamp,
                "data_timestamp": obs.data_timestamp,
                "selected_action": RLAction.NO_TRADE.name if not cur_open else RLAction.EXIT.name,
                "rl_action_label": RLAction.NO_TRADE.name if not cur_open else RLAction.EXIT.name,
                "selected_strategy_id": None,
                "candidate_counts": cand_res.get("counts", {}),
                "model_status": "UNAVAILABLE_DEPENDENCY" if dependency_missing else "NO_APPROVED_MODEL",
                "model_version": "UNAVAILABLE_DEPENDENCY" if dependency_missing else "NONE_UNAPPROVED",
                "runtime_dependency_status": self.runtime_status["runtime_dependency_status"],
                "explanation": (
                    "PyTorch is unavailable; RL inference is disabled and the decision safely defaults to NO_TRADE. "
                    "Install the optional dependency in a compatible dedicated worker to enable neural inference."
                    if dependency_missing
                    else "No approved RL model is active; shadow mode defaults safely without trading."
                ),
                "reconciled": reconciled,
                "decision_id": None,
            }

        cls_px = float(obs.context["close"])
        atr_val = max(0.05, float(obs.context["atr14"]))
        risk_dist = max(0.2, 1.25 * atr_val)
        risk_budget = float(capital_inr) * (settings.backtest.RISK_PER_TRADE_PCT / 100.0)
        qty = max(0, min(int(float(capital_inr) // max(1.0, cls_px)), int(risk_budget // risk_dist)))

        hhmm = ref_dt.strftime("%H:%M")
        loss_cap_inr = -(float(capital_inr) * (settings.trading.DAILY_LOSS_CAP_PCT / 100.0))
        risk_vetoes: List[str] = []
        if daily_pnl_inr <= loss_cap_inr:
            risk_vetoes.append("Daily loss cap locked")
        if trades_today >= settings.trading.MAX_TRADES_PER_DAY:
            risk_vetoes.append("Max trades/day reached")
        if consecutive_losses >= settings.trading.PAPER_COOLDOWN_LOSSES_LIMIT:
            risk_vetoes.append(f"Cooling-off lock active ({consecutive_losses} consecutive losses)")
        if open_positions >= settings.trading.MAX_CONCURRENT_POSITIONS:
            risk_vetoes.append("Max simultaneous open positions reached")
        if enforce_time_rules:
            if is_market_open is False:
                risk_vetoes.append("Market closed/unverified")
            if hhmm < settings.trading.MARKET_OPEN_BLOCK_END or hhmm >= settings.trading.NO_NEW_ENTRY_AFTER:
                risk_vetoes.append(f"Outside IST entry window ({hhmm})")
        if obs.market_regime in (MarketRegime.HIGH_VOLATILITY.value, MarketRegime.LOW_LIQUIDITY.value):
            risk_vetoes.append(f"Blocked regime: {obs.market_regime}")
        if qty < 1:
            risk_vetoes.append("Insufficient capital for >=1 share 1% risk sizing")

        force_exit_now = bool(cur_open and hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME)
        can_open = len(risk_vetoes) == 0
        has_long_cand = True if not selector_mode else len(cand_res.get("long_candidates", [])) > 0
        has_short_cand = True if not selector_mode else len(cand_res.get("short_candidates", [])) > 0
        mask = legal_action_mask(
            has_position=cur_open is not None,
            can_open_trade=can_open,
            force_exit_now=force_exit_now,
            has_long_candidate=has_long_cand,
            has_short_candidate=has_short_cand,
        )

        act_idx, q_dict = policy.select_action(obs.to_vector(), mask, epsilon=0.0)
        action_name = ACTION_NAMES[act_idx]
        rl_action_label = SELECTOR_ACTION_NAMES[act_idx] if selector_mode else action_name

        selected_strategy_id: Optional[str] = cur_open.get("strategy_context") if cur_open else None
        chosen_cand = None
        if action_name in ("LONG", "SHORT") and selector_mode:
            pool = cand_res["long_candidates"] if action_name == "LONG" else cand_res["short_candidates"]
            chosen_cand = select_best_candidate_setup(pool, session_bucket=session_bucket, regime=obs.market_regime)
            if chosen_cand is not None:
                selected_strategy_id = chosen_cand.strategy_id or chosen_cand.strategy_name
                cand_entry = float(chosen_cand.entry_price or cls_px)
                cand_sl = float(chosen_cand.stop_loss or (cand_entry - risk_dist))
                cand_r_sh = max(0.2, abs(cand_entry - cand_sl))
                size_frac = float(getattr(chosen_cand, "initial_size_fraction", 1.0) or 1.0)
                qty = max(1, min(int(float(capital_inr) // max(1.0, cand_entry)), int(round((risk_budget // cand_r_sh) * size_frac))))
                entry_px = round(cand_entry, 2)
                sl_px = round(cand_sl, 2)
                t1_px = round(float(chosen_cand.targets[0]), 2) if getattr(chosen_cand, "targets", None) else (
                    round(cand_entry + 2.0 * cand_r_sh, 2) if action_name == "LONG" else round(max(0.05, cand_entry - 2.0 * cand_r_sh), 2)
                )
            else:
                entry_px = sl_px = t1_px = None
        else:
            entry_px = cls_px if action_name in ("LONG", "SHORT") else None
            sl_px = (
                round(cls_px - risk_dist, 2)
                if action_name == "LONG"
                else (round(cls_px + risk_dist, 2) if action_name == "SHORT" else None)
            )
            t1_px = (
                round(cls_px + 2.0 * risk_dist, 2)
                if action_name == "LONG"
                else (round(max(0.05, cls_px - 2.0 * risk_dist), 2) if action_name == "SHORT" else None)
            )

        short_note = SHORT_CASH_CONSTRAINT if action_name == "SHORT" else None
        inval = (
            [f"Break below stop-loss ₹{sl_px:.2f}", "Regime flip or 15:10 IST intraday square-off"]
            if (action_name == "LONG" and sl_px is not None)
            else ([f"Break above stop-loss ₹{sl_px:.2f}", "VWAP reclaim or mandatory 15:10 IST MIS square-off"] if (action_name == "SHORT" and sl_px is not None) else [])
        )
        eff_strategy_ctx = strategy_context or (f"{selected_strategy_id} ({action_name})" if selected_strategy_id else "")
        explanation = (
            f"Shadow {policy.model_version} selected {rl_action_label}"
            + (f" [{selected_strategy_id}]" if selected_strategy_id and cur_open is None else "")
            + f" in {obs.market_regime} ({session_bucket}) "
            f"(q={q_dict.get(action_name, 0.0):.3f}"
            + (f"; vetoes avoided: {', '.join(risk_vetoes)}" if risk_vetoes else "")
            + ")."
        )
        if short_note:
            explanation += f" {short_note}"

        dec_id: Optional[str] = None
        if record:
            if action_name == "EXIT" and cur_open is not None:
                c_res = calculate_trade_costs(
                    direction=cur_open["selected_action"],
                    raw_entry=float(cur_open["entry_price"]),
                    raw_exit=cls_px,
                    qty=int(cur_open["qty_shares"] or 1),
                    cost_config=IndiaEquityCostConfig(exchange=ex, segment_mode="INTRADAY"),
                )
                r_sh = max(0.01, abs(float(cur_open["entry_price"]) - float(cur_open["stop_loss"])))
                r_obj = compute_trade_reward(
                    action="EXIT",
                    net_pnl_inr=c_res["net_pnl_inr"],
                    gross_pnl_inr=c_res["gross_pnl_inr"],
                    initial_risk_inr=r_sh * int(cur_open["qty_shares"] or 1),
                    transaction_costs_inr=c_res["total_friction_inr"],
                    config=self.reward_config,
                )
                self.storage.finalize_rl_experience(
                    decision_id=cur_open["decision_id"],
                    outcome_status="SHADOW_POLICY_EXIT",
                    exit_price=c_res["fill_exit"],
                    exit_timestamp=obs.observation_timestamp or now_ist_str(),
                    gross_pnl_inr=c_res["gross_pnl_inr"],
                    net_pnl_inr=c_res["net_pnl_inr"],
                    transaction_costs_inr=c_res["total_friction_inr"],
                    mae_r=max(0.0, -unr_r),
                    mfe_r=max(0.0, unr_r),
                    reward_components=r_obj.to_dict(),
                    final_reward=r_obj.final_reward,
                )
                dec_id = cur_open["decision_id"]
            elif action_name != "HOLD":
                dec_id = f"shadow_{sym}_{uuid.uuid4().hex[:10]}"
                is_nt = action_name == "NO_TRADE"
                self.storage.record_rl_decision(
                    {
                        "decision_id": dec_id,
                        "timestamp_ist": now_ist_str(),
                        "data_timestamp": obs.data_timestamp,
                        "symbol": sym,
                        "exchange": ex,
                        "timeframe": tf,
                        "mode": "SHADOW",
                        "model_version": policy.model_version,
                        "strategy_context": eff_strategy_ctx,
                        "market_regime": obs.market_regime,
                        "observation": obs.to_dict(),
                        "selected_action": action_name,
                        "decision_explanation": explanation,
                        "entry_price": entry_px,
                        "stop_loss": sl_px,
                        "target_1": t1_px,
                        "qty_shares": qty if action_name in ("LONG", "SHORT") else 0,
                        "status": "FINALIZED" if is_nt else "OPEN",
                        "outcome_status": "NO_TRADE_RECORDED" if is_nt else None,
                        "reward_components": {"no_trade_component": 0.0} if is_nt else {},
                        "final_reward": 0.0 if is_nt else None,
                        "finalized_ist": now_ist_str() if is_nt else None,
                    }
                )

        return {
            "shadow_only": True,
            "manual_only": True,
            "order_executed": False,
            "valid": True,
            "decision_id": dec_id,
            "symbol": sym,
            "exchange": ex,
            "timeframe": tf,
            "session_bucket": session_bucket,
            "selected_action": action_name,
            "rl_action_label": rl_action_label,
            "selected_strategy_id": selected_strategy_id,
            "candidate_counts": cand_res.get("counts", {}),
            "model_status": "APPROVED_MODEL_ACTIVE",
            "runtime_dependency_status": self.runtime_status["runtime_dependency_status"],
            "model_version": policy.model_version,
            "market_regime": obs.market_regime,
            "observation_timestamp": obs.observation_timestamp,
            "data_timestamp": obs.data_timestamp,
            "entry_price": entry_px,
            "stop_loss": sl_px,
            "target_1": t1_px,
            "qty_shares": qty if action_name in ("LONG", "SHORT") else 0,
            "q_values": q_dict,
            "risk_vetoes": risk_vetoes,
            "short_constraint_note": short_note,
            "invalidation_conditions": inval,
            "explanation": explanation,
            "reconciled": reconciled,
        }
