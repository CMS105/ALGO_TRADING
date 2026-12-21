"""
core/paper_trading.py — Strict separated Paper-Trading Account & Simulated Position
Lifecycle Engine (PENDING -> OPEN -> PARTIALLY_CLOSED -> CLOSED / EXPIRED / INVALIDATED / REJECTED).

Enforces Indian cash-equity constraints (1X default unleveraged, intraday-only cash shorts,
no F&O, no broker orders, complete isolation from user_positions), conservative ambiguous-bar
resolution, Work 02 full statutory+slippage+spread+impact cost accounting, and RL feedback logging.
"""

from __future__ import annotations

import datetime
import uuid
from collections import defaultdict
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from config import settings
from core.backtesting import IndiaEquityCostConfig, calculate_trade_costs
from core.rl.reward import RewardConfig, compute_trade_reward
from core.storage import AssistantStorage, IST, now_ist_str
from core.strategy_catalogue import ExitVariant


class PaperPositionStatus(str, Enum):
    PENDING = "PENDING"
    OPEN = "OPEN"
    PARTIALLY_CLOSED = "PARTIALLY_CLOSED"
    CLOSED = "CLOSED"
    EXPIRED = "EXPIRED"
    INVALIDATED = "INVALIDATED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


ACTIVE_PAPER_STATUSES = [
    PaperPositionStatus.PENDING.value,
    PaperPositionStatus.OPEN.value,
    PaperPositionStatus.PARTIALLY_CLOSED.value,
]


@dataclass(frozen=True)
class PaperRiskConfig:
    initial_capital_inr: float = 100_000.0
    risk_per_trade_pct: float = 1.25
    daily_loss_cap_pct: float = 3.0
    max_trades_per_day: int = 3
    max_open_positions: int = 3
    max_position_pct: float = 25.0
    min_order_qty: int = 10
    min_notional_inr: float = 5000.0
    max_aggregate_exposure_pct: float = 100.0
    cooldown_losses_limit: int = 3
    leverage_x: float = 1.0
    allow_leverage: bool = False
    max_pending_bars: int = 3
    default_exit_variant: str = ExitVariant.VARIANT_B_PARTIAL_1R_BE.value
    allow_long_overnight: bool = False


def _to_ist(ts: Any) -> datetime.datetime:
    if isinstance(ts, datetime.datetime):
        dt = ts
    else:
        dt = pd.Timestamp(ts).to_pydatetime()
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)


class PaperTradingEngine:
    """
    Isolated simulated cash-equity paper-trading engine.
    Never modifies actual `user_positions` and never emits broker execution instructions.
    """

    def __init__(
        self,
        storage: AssistantStorage,
        risk_config: Optional[PaperRiskConfig] = None,
        cost_config: Optional[IndiaEquityCostConfig] = None,
        reward_config: Optional[RewardConfig] = None,
        account_id: str = "default_paper",
    ):
        self.storage = storage
        self.account_id = account_id
        self.risk_config = risk_config or PaperRiskConfig(
            initial_capital_inr=settings.trading.CAPITAL_INR,
            risk_per_trade_pct=settings.backtest.RISK_PER_TRADE_PCT,
            daily_loss_cap_pct=settings.trading.DAILY_LOSS_CAP_PCT,
            max_trades_per_day=settings.trading.MAX_TRADES_PER_DAY,
            max_open_positions=settings.trading.MAX_CONCURRENT_POSITIONS,
            max_position_pct=settings.trading.MAX_POSITION_PCT,
            min_order_qty=settings.trading.MIN_ORDER_QTY,
            min_notional_inr=settings.trading.MIN_NOTIONAL_INR,
            cooldown_losses_limit=settings.trading.PAPER_COOLDOWN_LOSSES_LIMIT,
            max_pending_bars=settings.trading.PAPER_MAX_PENDING_BARS,
        )
        self.base_cost_config = (cost_config or IndiaEquityCostConfig()).normalized()
        self.reward_config = reward_config or RewardConfig()
        self.storage.get_or_create_paper_account(
            account_id=self.account_id,
            initial_capital_inr=self.risk_config.initial_capital_inr,
            leverage_x=self.risk_config.leverage_x,
        )

    def _cost_cfg_for_exchange(self, exchange: str) -> IndiaEquityCostConfig:
        ex = str(exchange or "NSE").upper().strip()
        return IndiaEquityCostConfig(
            exchange=ex if ex in ("NSE", "BSE") else "NSE",
            segment_mode=self.base_cost_config.segment_mode,
            slippage_bps_per_side=self.base_cost_config.slippage_bps_per_side,
            impact_cost_bps_per_side=self.base_cost_config.impact_cost_bps_per_side,
            spread_bps=self.base_cost_config.spread_bps,
        ).normalized()

    def _sync_account_date(self, ref_dt: datetime.datetime) -> Dict[str, Any]:
        acct = self.storage.get_or_create_paper_account(
            account_id=self.account_id,
            initial_capital_inr=self.risk_config.initial_capital_inr,
            leverage_x=self.risk_config.leverage_x,
        )
        cur_date = ref_dt.strftime("%Y-%m-%d")
        last_d = str(acct.get("last_reset_date") or cur_date)
        if cur_date > last_d:
            acct = self.storage.update_paper_account(
                self.account_id,
                {
                    "daily_realized_pnl_inr": 0.0,
                    "trades_today": 0,
                    "consecutive_losses": 0,
                    "daily_loss_locked": 0,
                    "cooldown_active": 0,
                    "last_reset_date": cur_date,
                },
            )
        else:
            patch: Dict[str, Any] = {}
            if cur_date < last_d:
                patch["last_reset_date"] = cur_date
            if int(acct.get("cooldown_active") or 0) == 1 and int(acct.get("consecutive_losses") or 0) < self.risk_config.cooldown_losses_limit:
                patch["cooldown_active"] = 0
            cap_inr = -(float(acct.get("equity_inr") or self.risk_config.initial_capital_inr) * (self.risk_config.daily_loss_cap_pct / 100.0))
            if int(acct.get("daily_loss_locked") or 0) == 1 and float(acct.get("daily_realized_pnl_inr") or 0.0) > cap_inr:
                patch["daily_loss_locked"] = 0
            if patch:
                acct = self.storage.update_paper_account(self.account_id, patch)
        return acct

    def get_account_summary(self, now_dt: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        if now_dt is not None:
            acct = self._sync_account_date(_to_ist(now_dt))
        else:
            acct = self.storage.get_or_create_paper_account(
                account_id=self.account_id,
                initial_capital_inr=self.risk_config.initial_capital_inr,
                leverage_x=self.risk_config.leverage_x,
            )
        return {
            **acct,
            "simulated": True,
            "is_real_money": False,
            "risk_per_trade_pct": self.risk_config.risk_per_trade_pct,
            "daily_loss_cap_pct": self.risk_config.daily_loss_cap_pct,
            "max_trades_per_day": self.risk_config.max_trades_per_day,
            "max_open_positions": self.risk_config.max_open_positions,
            "cooldown_losses_limit": self.risk_config.cooldown_losses_limit,
        }

    def _active_exposure_inr(self) -> Tuple[int, float]:
        active = self.storage.get_paper_positions(
            limit=200, statuses=ACTIVE_PAPER_STATUSES, account_id=self.account_id,
        )
        exp = 0.0
        for p in active:
            px = float(p.get("fill_entry_price") or p.get("trigger_price") or 0.0)
            exp += px * int(p.get("qty_remaining") or 0)
        return len(active), round(exp, 2)

    def _record_rejected(
        self,
        *,
        setup: Dict[str, Any],
        signal_id: str,
        veto_reason: str,
        ref_dt: datetime.datetime,
        cost_ver: str,
    ) -> Dict[str, Any]:
        pid = self.storage.create_paper_position(
            {
                "account_id": self.account_id,
                "signal_id": signal_id,
                "exchange": setup.get("exchange", "NSE"),
                "symbol": setup.get("symbol", ""),
                "timeframe": setup.get("timeframe", "5m"),
                "strategy_id": setup.get("strategy_id") or setup.get("strategy_name") or "UNKNOWN",
                "strategy_version": setup.get("strategy_version", "1.0.0"),
                "rl_model_version": setup.get("rl_model_version", "NONE_UNAPPROVED"),
                "session_bucket": setup.get("session_bucket", "MIDDAY"),
                "market_regime": setup.get("market_regime", "UNVERIFIED"),
                "direction": setup.get("direction", "LONG"),
                "status": PaperPositionStatus.REJECTED.value,
                "trigger_price": float(setup.get("entry_price") or 0.0),
                "qty_initial": 0,
                "qty_remaining": 0,
                "initial_sl": float(setup.get("stop_loss") or 0.0),
                "current_sl": float(setup.get("stop_loss") or 0.0),
                "target_1": float((setup.get("targets") or [0.0])[0] or 0.0),
                "target_2": float((setup.get("targets") or [0.0, 0.0])[-1] or 0.0),
                "cost_model_version": cost_ver,
                "data_timestamp": str(setup.get("data_timestamp") or ""),
                "opened_ist": ref_dt.isoformat(timespec="seconds"),
                "closed_ist": ref_dt.isoformat(timespec="seconds"),
                "exit_reason": "RISK_VETO",
                "notes": veto_reason,
            }
        )
        self.storage.add_paper_position_event(
            {
                "position_id": pid,
                "event_type": "REJECTED",
                "event_ist": ref_dt.isoformat(timespec="seconds"),
                "data_timestamp": str(setup.get("data_timestamp") or ""),
                "details": veto_reason,
            }
        )
        return {
            "accepted": False,
            "status": PaperPositionStatus.REJECTED.value,
            "position_id": pid,
            "veto_reason": veto_reason,
            "simulated": True,
            "order_executed": False,
        }

    def submit_simulated_entry(
        self,
        setup: Dict[str, Any],
        *,
        signal_id: str = "",
        rl_model_version: str = "NONE_UNAPPROVED",
        observation_dict: Optional[Dict[str, Any]] = None,
        now_dt: Optional[datetime.datetime] = None,
        is_market_open: Optional[bool] = None,
        enforce_time_rules: bool = True,
        atr_val: Optional[float] = None,
        immediate_fill: bool = False,
        exit_variant: Optional[str] = None,
        leverage_override_x: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Evaluate risk gates and create a simulated PENDING or OPEN paper position
        from an eligible directional setup without placing any broker orders.
        """
        ref_dt = _to_ist(now_dt or datetime.datetime.now(IST))
        acct = self._sync_account_date(ref_dt)
        sym = str(setup.get("symbol") or "").upper().strip()
        ex = str(setup.get("exchange") or "NSE").upper().strip()
        tf = str(setup.get("timeframe") or "5m").lower().strip()
        direction = str(setup.get("direction") or "NO_TRADE").upper().strip()
        cost_cfg = self._cost_cfg_for_exchange(ex)
        cost_ver = f"{cost_cfg.exchange}:{cost_cfg.segment_mode}:v2({cost_cfg.rate_source})"

        if direction not in ("LONG", "SHORT"):
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=f"Non-directional signal '{direction}' cannot open a paper position.",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )

        trigger = float(setup.get("entry_price") or 0.0)
        sl = float(setup.get("stop_loss") or 0.0)
        targets = list(setup.get("targets") or [])
        t1 = float(targets[0]) if len(targets) >= 1 else 0.0
        t2 = float(targets[1]) if len(targets) >= 2 else t1
        if trigger <= 0 or sl <= 0 or t1 <= 0:
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason="Invalid trigger/stop-loss/target prices for paper entry.",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )
        if direction == "LONG" and sl >= trigger:
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason="Invalid LONG stop-loss >= entry trigger.",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )
        if direction == "SHORT" and sl <= trigger:
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason="Invalid SHORT stop-loss <= entry trigger.",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )

        # Leverage guard: default 1X unleveraged strictly enforced unless explicitly enabled
        req_lev = float(leverage_override_x if leverage_override_x is not None else acct["leverage_x"])
        if req_lev > 1.0 + 1e-6 and not self.risk_config.allow_leverage:
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=f"Unleveraged 1X default blocks requested {req_lev:.2f}x leverage.",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )

        # Entry time window guard
        hhmm = ref_dt.strftime("%H:%M")
        if enforce_time_rules:
            if is_market_open is False:
                return self._record_rejected(
                    setup={**setup, "rl_model_version": rl_model_version},
                    signal_id=signal_id,
                    veto_reason="Market is CLOSED or unverified; paper entry blocked.",
                    ref_dt=ref_dt,
                    cost_ver=cost_ver,
                )
            if hhmm < settings.trading.MARKET_OPEN_BLOCK_END or hhmm >= settings.trading.NO_NEW_ENTRY_AFTER:
                return self._record_rejected(
                    setup={**setup, "rl_model_version": rl_model_version},
                    signal_id=signal_id,
                    veto_reason=f"Outside cash intraday entry window ({hhmm} IST).",
                    ref_dt=ref_dt,
                    cost_ver=cost_ver,
                )

        # Daily loss lock & consecutive loss cooldown locks
        loss_cap_inr = -(float(acct["initial_capital_inr"]) * (self.risk_config.daily_loss_cap_pct / 100.0))
        if acct["daily_loss_locked"] or float(acct["daily_realized_pnl_inr"]) <= loss_cap_inr:
            self.storage.update_paper_account(self.account_id, {"daily_loss_locked": 1})
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=f"Daily simulated loss lock active (P&L ₹{acct['daily_realized_pnl_inr']:,.2f} <= cap ₹{loss_cap_inr:,.2f}).",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )
        if acct["cooldown_active"] or int(acct["consecutive_losses"]) >= self.risk_config.cooldown_losses_limit:
            self.storage.update_paper_account(self.account_id, {"cooldown_active": 1})
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=f"Cooling-off lock active ({acct['consecutive_losses']} consecutive losses).",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )
        if int(acct["trades_today"]) >= self.risk_config.max_trades_per_day:
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=f"Max simulated trades/day ({self.risk_config.max_trades_per_day}) reached.",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )

        # Duplicate position check & max simultaneous / aggregate exposure check (serialized for PostgreSQL)
        self.storage.acquire_pg_advisory_lock(f"paper:{self.account_id}:{ex}:{sym}:{direction}")
        active_cnt, active_exp = self._active_exposure_inr()
        existing_same = self.storage.get_paper_positions(
            limit=20, statuses=ACTIVE_PAPER_STATUSES, account_id=self.account_id, symbol=sym, exchange=ex,
        )
        if any(p["direction"] == direction for p in existing_same):
            return {
                "accepted": False,
                "duplicate": True,
                "status": "DUPLICATE_BLOCKED",
                "position_id": existing_same[0]["position_id"],
                "veto_reason": f"Duplicate active/pending paper {direction} position on {ex}:{sym}.",
                "simulated": True,
                "order_executed": False,
            }
        if active_cnt >= self.risk_config.max_open_positions:
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=f"Max simultaneous open paper positions ({self.risk_config.max_open_positions}) reached.",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )

        # Conservative position sizing: min(1% risk budget / risk_per_share, MAX_POSITION_PCT of capital / trigger, free cash / trigger, remaining exposure / trigger)
        risk_sh = max(0.05, abs(trigger - sl))
        eq_now = float(acct["equity_inr"])
        init_cap = float(acct["initial_capital_inr"])
        free_cash = float(acct["cash_available_inr"])
        max_total_exp = eq_now * req_lev * (self.risk_config.max_aggregate_exposure_pct / 100.0)
        rem_exp_budget = max(0.0, min(free_cash, max_total_exp - active_exp))
        max_pos_notional = init_cap * (float(self.risk_config.max_position_pct) / 100.0)
        size_frac = float(setup.get("initial_size_fraction") or 1.0)
        risk_budget = eq_now * (self.risk_config.risk_per_trade_pct / 100.0)

        qty_risk = int(risk_budget // risk_sh)
        qty_pos_cap = int(max_pos_notional // trigger)
        ideal_qty = int(min(qty_risk, qty_pos_cap) * size_frac)
        qty_cash = int((free_cash * req_lev) // trigger)
        qty_exp = int(rem_exp_budget // trigger)
        qty_full = min(qty_risk, qty_pos_cap, qty_cash, qty_exp)
        qty = int(qty_full * size_frac) if qty_full >= 1 else 0
        if ideal_qty >= self.risk_config.min_order_qty and qty < ideal_qty and (qty < self.risk_config.min_order_qty or (qty * trigger) < self.risk_config.min_notional_inr):
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=f"Insufficient free cash (₹{free_cash:,.2f}) for full sized order; never clamping to leftover cash.",
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )
        if qty < self.risk_config.min_order_qty or (qty * trigger) < self.risk_config.min_notional_inr:
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=(
                    f"Order size below minimum floor: qty={qty} (min {self.risk_config.min_order_qty}) "
                    f"or notional=₹{qty * trigger:,.2f} (min ₹{self.risk_config.min_notional_inr:,.2f})."
                ),
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )

        # Cost-aware gate: target distance >= 4.0x estimated round-trip cost AND net R:R after costs >= 1.5
        est_cost_res = calculate_trade_costs(direction, trigger, t1, qty, cost_config=cost_cfg)
        est_rt_cost = float(est_cost_res["total_friction_inr"])
        target_dist_inr = abs(t1 - trigger) * qty
        risk_dist_inr = risk_sh * qty
        net_reward_inr = target_dist_inr - est_rt_cost
        net_rr = net_reward_inr / max(0.01, risk_dist_inr)
        if target_dist_inr < (4.0 * est_rt_cost) or net_rr < 1.5:
            return self._record_rejected(
                setup={**setup, "rl_model_version": rl_model_version},
                signal_id=signal_id,
                veto_reason=(
                    f"COST_AWARE_GATE_VETO: target_dist=₹{target_dist_inr:.2f} vs 4x_cost=₹{4.0 * est_rt_cost:.2f} "
                    f"(est_rt_cost=₹{est_rt_cost:.2f}), net_RR={net_rr:.2f} (min 1.50)."
                ),
                ref_dt=ref_dt,
                cost_ver=cost_ver,
            )

        ind = setup.get("supporting_indicators") or {}
        eff_atr = float(atr_val if atr_val is not None else (ind.get("atr14") or setup.get("atr") or risk_sh * 0.8))
        ev_var = str(exit_variant or setup.get("exit_variant") or self.risk_config.default_exit_variant)
        strat_id = str(setup.get("strategy_id") or setup.get("strategy_name") or setup.get("strategy") or "UNKNOWN")

        # Normalize & guarantee canonical 26-D schema_version="2.0.0" observation for every simulated entry
        from core.rl.experience_adapter import attach_validated_forecast_context, normalize_observation_payload

        raw_obs_in = observation_dict if observation_dict is not None else setup.get("rl_observation")
        canonical_obs = normalize_observation_payload(
            raw_obs_in,
            symbol=sym,
            exchange=ex,
            market_regime=str(setup.get("market_regime") or "UNVERIFIED"),
            session_bucket=str(setup.get("session_bucket") or "MIDDAY"),
            atr=eff_atr,
            entry_price=trigger,
        )
        canonical_obs.update({
            "strategy_id": strat_id,
            "confidence": setup.get("confidence"),
            "followed_rules": bool(setup.get("followed_rules", True)),
            "entry_reason": str(setup.get("explanation") or setup.get("reasoning_summary") or "")[:300],
            "qty_shares": qty,
            "stop_loss": sl,
            "target_1": t1,
        })
        try:
            from core.predictions import PredictionService
            canonical_obs = attach_validated_forecast_context(
                canonical_obs,
                PredictionService(self.storage),
                symbol=sym,
                timeframe=tf,
                decision_ts=ref_dt.isoformat(timespec="seconds"),
            )
        except Exception:
            pass

        # Reserve cash collateral & create PENDING (or immediate_fill simulated OPEN) position
        notional = round(qty * trigger, 2)
        if immediate_fill:
            c_open = calculate_trade_costs(direction, trigger, trigger, qty, cost_config=cost_cfg)
            fill_px = float(c_open["fill_entry"])
            status = PaperPositionStatus.OPEN.value
            filled_ist = ref_dt.isoformat(timespec="seconds")
            fill_note = f"SIMULATED_FILL @ ₹{fill_px:.2f} (trigger ₹{trigger:.2f} + slippage/spread/impact)"
        else:
            fill_px = None
            status = PaperPositionStatus.PENDING.value
            filled_ist = ""
            fill_note = f"PENDING_TRIGGER @ ₹{trigger:.2f} (requires subsequent bar touch; never assumes guaranteed LTP fill)"

        rl_did = f"paper_{sym}_{uuid.uuid4().hex[:10]}"
        src_agent = str(setup.get("source_agent") or "shadow_validation")
        sig_source = str(setup.get("signal_source") or "SHADOW")
        conf_sig_id = setup.get("confluence_signal_id")
        reason_sum = str(setup.get("explanation") or setup.get("reasoning_summary") or "")[:500]

        try:
            pid = self.storage.create_paper_position(
                {
                    "account_id": self.account_id,
                    "signal_id": signal_id,
                    "exchange": ex,
                    "symbol": sym,
                    "timeframe": tf,
                    "strategy_id": strat_id,
                    "strategy_version": setup.get("strategy_version", "1.0.0"),
                    "rl_model_version": rl_model_version,
                    "session_bucket": setup.get("session_bucket", "MIDDAY"),
                    "market_regime": setup.get("market_regime", "UNVERIFIED"),
                    "direction": direction,
                    "status": status,
                    "trigger_price": trigger,
                    "fill_entry_price": fill_px,
                    "qty_initial": qty,
                    "qty_remaining": qty,
                    "initial_sl": sl,
                    "current_sl": sl,
                    "target_1": t1,
                    "target_2": t2,
                    "atr_at_entry": eff_atr,
                    "exit_variant": ev_var,
                    "simulated_fill_assumption": fill_note,
                    "cost_model_version": cost_ver,
                    "last_mark_price": trigger,
                    "data_timestamp": str(setup.get("data_timestamp") or ""),
                    "opened_ist": ref_dt.isoformat(timespec="seconds"),
                    "filled_ist": filled_ist,
                    "rl_decision_id": rl_did,
                    "notes": fill_note,
                    "source_agent": src_agent,
                    "signal_source": sig_source,
                    "confluence_signal_id": conf_sig_id,
                    "reasoning_summary": reason_sum,
                    "experience_recorded": 1,
                }
            )
        except Exception as exc:
            # Handle DB-level unique constraint enforcement under concurrent multi-worker race cleanly
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                existing_after = self.storage.get_paper_positions(
                    limit=5, statuses=ACTIVE_PAPER_STATUSES, account_id=self.account_id, symbol=sym, exchange=ex,
                )
                return {
                    "accepted": False,
                    "duplicate": True,
                    "status": "DUPLICATE_BLOCKED",
                    "position_id": existing_after[0]["position_id"] if existing_after else "",
                    "veto_reason": f"DB unique constraint blocked concurrent duplicate {direction} position on {ex}:{sym}.",
                    "simulated": True,
                    "order_executed": False,
                }
            raise

        if immediate_fill:
            self.storage.update_paper_account(
                self.account_id,
                {
                    "cash_available_inr": round(free_cash - notional, 2),
                    "trades_today": int(acct["trades_today"]) + 1,
                },
            )

        rl_dedup = f"paper:{self.account_id}:{signal_id}" if signal_id else f"paper:{self.account_id}:{pid}"
        self.storage.record_rl_decision(
            {
                "decision_id": rl_did,
                "dedup_key": rl_dedup,
                "timestamp_ist": ref_dt.isoformat(timespec="seconds"),
                "data_timestamp": setup.get("data_timestamp"),
                "symbol": sym,
                "exchange": ex,
                "timeframe": tf,
                "mode": "PAPER",
                "model_version": rl_model_version,
                "strategy_context": f"{strat_id} ({direction}) [{sig_source}]",
                "strategy_id": strat_id,
                "market_regime": setup.get("market_regime", "UNVERIFIED"),
                "observation": canonical_obs,
                "selected_action": direction,
                "decision_explanation": f"Paper simulation created ({ev_var}, source={src_agent}).",
                "entry_price": trigger,
                "stop_loss": sl,
                "target_1": t1,
                "qty_shares": qty,
                "confidence": setup.get("confidence"),
                "followed_rules": bool(setup.get("followed_rules", True)),
                "status": "OPEN",
            }
        )
        self.storage.add_paper_position_event(
            {
                "position_id": pid,
                "event_type": "FILLED" if immediate_fill else "CREATED",
                "event_ist": ref_dt.isoformat(timespec="seconds"),
                "data_timestamp": str(setup.get("data_timestamp") or ""),
                "price": fill_px or trigger,
                "qty": qty,
                "details": fill_note,
            }
        )
        return {
            "accepted": True,
            "status": status,
            "position_id": pid,
            "symbol": sym,
            "exchange": ex,
            "direction": direction,
            "qty": qty,
            "trigger_price": trigger,
            "fill_entry_price": fill_px,
            "stop_loss": sl,
            "target_1": t1,
            "target_2": t2,
            "simulated": True,
            "order_executed": False,
        }

    def process_market_bars(
        self,
        symbol: str,
        chart_df: Optional[pd.DataFrame],
        exchange: str = "NSE",
        now_dt: Optional[datetime.datetime] = None,
    ) -> Dict[str, Any]:
        """
        Advance all active paper positions (PENDING, OPEN, PARTIALLY_CLOSED) for `symbol`
        using strictly subsequent completed OHLCV candles (`bar_ts > position.data_timestamp`).
        Returns transitions & alertable notifications without touching `user_positions`.
        """
        if chart_df is None or chart_df.empty:
            return {"transitions": [], "notifications": []}

        sym = str(symbol or "").upper().strip()
        ex = str(exchange or "NSE").upper().strip()
        active = self.storage.get_paper_positions(
            limit=50, statuses=ACTIVE_PAPER_STATUSES, account_id=self.account_id, symbol=sym, exchange=ex,
        )
        if not active:
            self._refresh_unrealized_and_equity(now_dt)
            return {"transitions": [], "notifications": []}

        cost_cfg = self._cost_cfg_for_exchange(ex)
        df_sorted = chart_df.sort_index()
        transitions: List[Dict[str, Any]] = []
        notifications: List[Dict[str, Any]] = []

        for pos in active:
            pid = pos["position_id"]
            cur_status = pos["status"]
            direction = pos["direction"]
            is_long = direction == "LONG"
            trigger = float(pos["trigger_price"])
            qty_rem = int(pos["qty_remaining"])
            qty_init = int(pos["qty_initial"])
            sl = float(pos["current_sl"])
            init_sl = float(pos["initial_sl"])
            t1 = float(pos["target_1"])
            t2 = float(pos["target_2"])
            atr_val = max(0.05, float(pos.get("atr_at_entry") or abs(trigger - init_sl)))
            ex_var = str(pos.get("exit_variant") or ExitVariant.VARIANT_B_PARTIAL_1R_BE.value)
            partial_done = bool(pos.get("partial_1r_taken"))
            be_moved = bool(pos.get("breakeven_moved"))
            trail_act = bool(pos.get("trail_active"))
            pending_bars = int(pos.get("pending_bars") or 0)
            raw_entry = float(pos.get("fill_entry_price") or trigger) if cur_status != PaperPositionStatus.PENDING.value else trigger
            risk_sh = max(0.05, abs(trigger - init_sl))
            max_mae_r = float(pos.get("max_mae_r") or 0.0)
            max_mfe_r = float(pos.get("max_mfe_r") or 0.0)

            birth_iso = pos.get("filled_ist") or pos.get("data_timestamp") or pos.get("opened_ist")
            try:
                birth_ep = pd.Timestamp(pos.get("data_timestamp") or pos.get("opened_ist")).timestamp()
            except Exception:
                continue

            gross_acc = float(pos.get("gross_pnl_inr") or 0.0)
            charges_acc = float(pos.get("charges_inr") or 0.0)
            slip_acc = float(pos.get("slippage_inr") or 0.0)
            net_acc = float(pos.get("net_pnl_inr") or 0.0)

            for ts, row in df_sorted.iterrows():
                if cur_status in (
                    PaperPositionStatus.CLOSED.value,
                    PaperPositionStatus.EXPIRED.value,
                    PaperPositionStatus.INVALIDATED.value,
                ):
                    break
                try:
                    bar_ep = pd.Timestamp(ts).timestamp()
                except Exception:
                    continue
                if bar_ep <= birth_ep:
                    continue

                hi = float(row["High"])
                lo = float(row["Low"])
                cls = float(row["Close"])
                ts_ist = _to_ist(ts)
                ts_iso = ts_ist.isoformat(timespec="seconds")
                hhmm = ts_ist.strftime("%H:%M")

                if cur_status == PaperPositionStatus.PENDING.value:
                    pending_bars += 1
                    # Check expiry or pre-fill invalidation before fill
                    invalidated_pre = (lo <= sl and hi < trigger) if is_long else (hi >= sl and lo > trigger)
                    if invalidated_pre:
                        cur_status = PaperPositionStatus.INVALIDATED.value
                        self.storage.update_paper_position(
                            pid,
                            {
                                "status": cur_status,
                                "pending_bars": pending_bars,
                                "closed_ist": ts_iso,
                                "exit_reason": "PRE_FILL_INVALIDATED",
                                "notes": f"SL ₹{sl:.2f} breached before entry trigger ₹{trigger:.2f} filled.",
                            },
                        )
                        self._finalize_unfilled_rl_experience(pos, "PRE_FILL_INVALIDATED", sl, ts_iso)
                        self.storage.add_paper_position_event(
                            {
                                "position_id": pid,
                                "event_type": "INVALIDATED",
                                "event_ist": ts_iso,
                                "data_timestamp": ts_iso,
                                "price": sl,
                                "details": "Pre-fill invalidation before trigger touched.",
                            }
                        )
                        transitions.append({"position_id": pid, "status": cur_status, "symbol": sym})
                        break

                    if pending_bars > self.risk_config.max_pending_bars or hhmm >= settings.trading.NO_NEW_ENTRY_AFTER:
                        cur_status = PaperPositionStatus.EXPIRED.value
                        self.storage.update_paper_position(
                            pid,
                            {
                                "status": cur_status,
                                "pending_bars": pending_bars,
                                "closed_ist": ts_iso,
                                "exit_reason": "PENDING_EXPIRED",
                                "notes": f"Entry trigger ₹{trigger:.2f} untouched within {self.risk_config.max_pending_bars} bars / entry cutoff.",
                            },
                        )
                        self._finalize_unfilled_rl_experience(pos, "PENDING_EXPIRED", cls, ts_iso)
                        self.storage.add_paper_position_event(
                            {
                                "position_id": pid,
                                "event_type": "EXPIRED",
                                "event_ist": ts_iso,
                                "data_timestamp": ts_iso,
                                "price": cls,
                                "details": "Pending paper order expired untouched.",
                            }
                        )
                        transitions.append({"position_id": pid, "status": cur_status, "symbol": sym})
                        break

                    # Trigger touched on subsequent bar -> fill conservatively using trigger + slippage
                    if lo <= trigger <= hi:
                        acct = self._sync_account_date(ts_ist)
                        req_notional = round(qty_rem * trigger, 2)
                        if float(acct["cash_available_inr"]) < req_notional:
                            cur_status = PaperPositionStatus.REJECTED.value
                            self.storage.update_paper_position(
                                pid,
                                {
                                    "status": cur_status,
                                    "closed_ist": ts_iso,
                                    "exit_reason": "CASH_INSUFFICIENT_AT_FILL",
                                    "notes": "Free cash dropped below required notional before trigger fill.",
                                },
                            )
                            self._finalize_unfilled_rl_experience(pos, "CASH_INSUFFICIENT_AT_FILL", trigger, ts_iso)
                            break
                        c_open = calculate_trade_costs(direction, trigger, trigger, qty_rem, cost_config=cost_cfg)
                        raw_entry = trigger
                        fill_px = float(c_open["fill_entry"])
                        cur_status = PaperPositionStatus.OPEN.value
                        self.storage.update_paper_account(
                            self.account_id,
                            {
                                "cash_available_inr": round(float(acct["cash_available_inr"]) - req_notional, 2),
                                "trades_today": int(acct["trades_today"]) + 1,
                            },
                        )
                        fill_msg = f"SIMULATED_FILL @ ₹{fill_px:.2f} (trigger ₹{trigger:.2f} + slippage/spread/impact)"
                        self.storage.update_paper_position(
                            pid,
                            {
                                "status": cur_status,
                                "fill_entry_price": fill_px,
                                "pending_bars": pending_bars,
                                "filled_ist": ts_iso,
                                "last_mark_price": cls,
                                "simulated_fill_assumption": fill_msg,
                            },
                        )
                        self.storage.add_paper_position_event(
                            {
                                "position_id": pid,
                                "event_type": "FILLED",
                                "event_ist": ts_iso,
                                "data_timestamp": ts_iso,
                                "price": fill_px,
                                "qty": qty_rem,
                                "details": fill_msg,
                            }
                        )
                        transitions.append({"position_id": pid, "status": cur_status, "symbol": sym, "price": fill_px})
                        notifications.append({
                            "title": "DHANVIX Paper Fill",
                            "message": "\n".join([
                                f"📝 PAPER OPEN — {direction} {ex}:{sym}",
                                f"• Strategy: {pos['strategy_id']}",
                                f"• Qty: {qty_rem} sh @ ₹{fill_px:.2f}",
                                f"• Stop Loss: ₹{sl:.2f}",
                                f"• Target 1: ₹{t1:.2f}",
                                "• Mode: [SIMULATED PAPER]",
                            ]),
                            "symbol": sym,
                            "category": "PAPER_EVENT",
                            "dedup_key": f"paper_open_{pid}",
                        })
                        birth_ep = bar_ep
                        # Do not resolve SL/Target ambiguously on the exact trigger fill bar beyond next bars
                        continue

                    self.storage.update_paper_position(pid, {"pending_bars": pending_bars, "last_mark_price": cls})
                    continue

                # Track intrabar running MAE / MFE in R-units strictly after entry bar
                if is_long:
                    bar_mae = max(0.0, (trigger - lo) / risk_sh)
                    bar_mfe = max(0.0, (hi - trigger) / risk_sh)
                else:
                    bar_mae = max(0.0, (hi - trigger) / risk_sh)
                    bar_mfe = max(0.0, (trigger - lo) / risk_sh)
                max_mae_r = round(max(max_mae_r, bar_mae), 4)
                max_mfe_r = round(max(max_mfe_r, bar_mfe), 4)

                # Active OPEN / PARTIALLY_CLOSED bar evaluation
                open_dt = _to_ist(pd.Timestamp(pos.get("filled_ist") or pos.get("opened_ist")))
                must_eod = (
                    (direction == "SHORT" and (hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME or ts_ist.date() > open_dt.date()))
                    or (direction == "LONG" and not self.risk_config.allow_long_overnight and (hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME or ts_ist.date() > open_dt.date()))
                )
                if must_eod:
                    gross_acc, charges_acc, slip_acc, net_acc = self._close_leg_and_finalize(
                        pos=pos, qty_exit=qty_rem, raw_exit=cls, exit_reason="EOD_SQUAREOFF",
                        ts_ist=ts_ist, cost_cfg=cost_cfg, gross_acc=gross_acc, charges_acc=charges_acc,
                        slip_acc=slip_acc, net_acc=net_acc, raw_entry_ref=trigger, is_final=True,
                        note="Intraday MIS mandatory session close before overnight carry.",
                        max_mae_r=max_mae_r, max_mfe_r=max_mfe_r,
                    )
                    cur_status = PaperPositionStatus.CLOSED.value
                    transitions.append({"position_id": pid, "status": cur_status, "reason": "EOD_SQUAREOFF", "symbol": sym})
                    notifications.append({
                        "title": "DHANVIX Paper Square-Off",
                        "message": "\n".join([
                            f"⏱️ PAPER EOD SQUAREOFF — {direction} {ex}:{sym}",
                            f"• Exit Price: ₹{cls:.2f}",
                            f"• Net P&L: ₹{net_acc:+.2f}",
                            "• Mode: [SIMULATED PAPER]",
                        ]),
                        "symbol": sym,
                        "category": "PAPER_EVENT",
                        "dedup_key": f"paper_close_{pid}",
                    })
                    break

                # Variant C: move SL to breakeven automatically once +1R is cleanly achieved
                if (
                    ex_var == ExitVariant.VARIANT_C_ATR_TRAIL.value
                    and not be_moved
                    and cur_status in (PaperPositionStatus.OPEN.value, PaperPositionStatus.PARTIALLY_CLOSED.value)
                ):
                    init_sl_c = float(pos.get("initial_sl") or sl)
                    risk_sh_c = max(0.05, (trigger - init_sl_c) if is_long else (init_sl_c - trigger))
                    one_r_c = (trigger + risk_sh_c) if is_long else max(0.05, trigger - risk_sh_c)
                    hit_1r_c = (hi >= one_r_c) if is_long else (lo <= one_r_c)
                    ambiguous_init_sl = (lo <= init_sl_c) if is_long else (hi >= init_sl_c)
                    if hit_1r_c and not ambiguous_init_sl:
                        sl = trigger
                        be_moved = True
                        self.storage.update_paper_position(
                            pid,
                            {"breakeven_moved": 1, "current_sl": sl, "last_mark_price": cls},
                        )
                        self.storage.add_paper_position_event({
                            "position_id": pid,
                            "event_type": "BREAKEVEN_MOVED",
                            "event_ist": ts_iso,
                            "data_timestamp": ts_iso,
                            "price": sl,
                            "details": f"Variant C moved stop-loss to breakeven ₹{sl:.2f} at +1R (₹{one_r_c:.2f}).",
                        })

                # Trailing stop activation (Variant C or after partial breakeven in Variant B)
                if (ex_var == ExitVariant.VARIANT_C_ATR_TRAIL.value or partial_done) and be_moved:
                    if is_long:
                        new_sl = max(sl, round(hi - 1.5 * atr_val, 2))
                        if new_sl > sl:
                            sl = new_sl
                            trail_act = True
                            self.storage.update_paper_position(pid, {"current_sl": sl, "trail_active": 1})
                            self.storage.add_paper_position_event({
                                "position_id": pid, "event_type": "TRAIL_UPDATED", "event_ist": ts_iso,
                                "data_timestamp": ts_iso, "price": sl, "details": f"Trailing SL raised to ₹{sl:.2f}",
                            })
                    else:
                        new_sl = min(sl, round(lo + 1.5 * atr_val, 2))
                        if new_sl < sl:
                            sl = new_sl
                            trail_act = True
                            self.storage.update_paper_position(pid, {"current_sl": sl, "trail_active": 1})
                            self.storage.add_paper_position_event({
                                "position_id": pid, "event_type": "TRAIL_UPDATED", "event_ist": ts_iso,
                                "data_timestamp": ts_iso, "price": sl, "details": f"Trailing SL lowered to ₹{sl:.2f}",
                            })

                # Evaluate stop vs target hits with strict conservative ambiguous-candle ordering (SL before target)
                hit_sl = (lo <= sl) if is_long else (hi >= sl)
                hit_t1 = (hi >= t1) if is_long else (lo <= t1)
                hit_t2 = (hi >= t2) if is_long else (lo <= t2)

                if hit_sl and (hit_t1 or hit_t2):
                    reason = "BREAKEVEN_EXIT" if be_moved else "STOP_LOSS"
                    gross_acc, charges_acc, slip_acc, net_acc = self._close_leg_and_finalize(
                        pos=pos, qty_exit=qty_rem, raw_exit=sl, exit_reason=reason,
                        ts_ist=ts_ist, cost_cfg=cost_cfg, gross_acc=gross_acc, charges_acc=charges_acc,
                        slip_acc=slip_acc, net_acc=net_acc, raw_entry_ref=trigger, is_final=True,
                        note=f"CONSERVATIVE_SL_BEFORE_TARGET (same OHLCV candle touched SL ₹{sl:.2f} & Target)",
                        max_mae_r=max_mae_r, max_mfe_r=max_mfe_r,
                    )
                    cur_status = PaperPositionStatus.CLOSED.value
                    transitions.append({"position_id": pid, "status": cur_status, "reason": reason, "symbol": sym})
                    notifications.append({
                        "title": "DHANVIX Paper SL Triggered",
                        "message": "\n".join([
                            f"🛑 PAPER {reason} — {direction} {ex}:{sym}",
                            f"• Exit Price: ₹{sl:.2f}",
                            f"• Net P&L: ₹{net_acc:+.2f}",
                            "• Mode: [SIMULATED PAPER]",
                        ]),
                        "symbol": sym,
                        "category": "PAPER_EVENT",
                        "dedup_key": f"paper_close_{pid}",
                    })
                    break

                if hit_sl:
                    reason = "BREAKEVEN_EXIT" if be_moved else "STOP_LOSS"
                    gross_acc, charges_acc, slip_acc, net_acc = self._close_leg_and_finalize(
                        pos=pos, qty_exit=qty_rem, raw_exit=sl, exit_reason=reason,
                        ts_ist=ts_ist, cost_cfg=cost_cfg, gross_acc=gross_acc, charges_acc=charges_acc,
                        slip_acc=slip_acc, net_acc=net_acc, raw_entry_ref=trigger, is_final=True,
                        note=f"Stop-loss hit @ ₹{sl:.2f}.",
                        max_mae_r=max_mae_r, max_mfe_r=max_mfe_r,
                    )
                    cur_status = PaperPositionStatus.CLOSED.value
                    transitions.append({"position_id": pid, "status": cur_status, "reason": reason, "symbol": sym})
                    notifications.append({
                        "title": "DHANVIX Paper Stop-Loss",
                        "message": "\n".join([
                            f"🛑 PAPER {reason} — {direction} {ex}:{sym}",
                            f"• Exit Price: ₹{sl:.2f}",
                            f"• Net P&L: ₹{net_acc:+.2f}",
                            "• Mode: [SIMULATED PAPER]",
                        ]),
                        "symbol": sym,
                        "category": "PAPER_EVENT",
                        "dedup_key": f"paper_close_{pid}",
                    })
                    break

                # Partial profit (+1R) for VARIANT_B_PARTIAL_1R_BE
                one_r_px = (trigger + risk_sh) if is_long else max(0.05, trigger - risk_sh)
                hit_1r = (hi >= one_r_px) if is_long else (lo <= one_r_px)
                if ex_var == ExitVariant.VARIANT_B_PARTIAL_1R_BE.value and not partial_done and hit_1r and qty_rem > 1:
                    half_q = max(1, qty_rem // 2)
                    gross_acc, charges_acc, slip_acc, net_acc = self._close_leg_and_finalize(
                        pos=pos, qty_exit=half_q, raw_exit=one_r_px, exit_reason="PARTIAL_1R",
                        ts_ist=ts_ist, cost_cfg=cost_cfg, gross_acc=gross_acc, charges_acc=charges_acc,
                        slip_acc=slip_acc, net_acc=net_acc, raw_entry_ref=trigger, is_final=False,
                        note=f"Booked 50% ({half_q} sh) at +1R ₹{one_r_px:.2f}; SL moved to BE ₹{trigger:.2f}.",
                    )
                    qty_rem -= half_q
                    partial_done = True
                    be_moved = True
                    sl = trigger
                    cur_status = PaperPositionStatus.PARTIALLY_CLOSED.value
                    self.storage.update_paper_position(
                        pid,
                        {
                            "status": cur_status,
                            "qty_remaining": qty_rem,
                            "partial_1r_taken": 1,
                            "breakeven_moved": 1,
                            "current_sl": sl,
                            "last_mark_price": cls,
                        },
                    )
                    transitions.append({"position_id": pid, "status": cur_status, "reason": "PARTIAL_1R", "symbol": sym})
                    notifications.append({
                        "title": "DHANVIX Paper Partial +1R",
                        "message": "\n".join([
                            f"✅ PAPER PARTIAL +1R — {direction} {ex}:{sym}",
                            f"• Booked: {half_q}/{qty_init} sh @ ₹{one_r_px:.2f}",
                            f"• Stop Loss: Moved to Breakeven (₹{trigger:.2f})",
                            "• Mode: [SIMULATED PAPER]",
                        ]),
                        "symbol": sym,
                        "category": "PAPER_EVENT",
                        "dedup_key": f"paper_1r_{pid}",
                    })

                if ex_var == ExitVariant.VARIANT_A_SINGLE_TARGET.value and hit_t1:
                    gross_acc, charges_acc, slip_acc, net_acc = self._close_leg_and_finalize(
                        pos=pos, qty_exit=qty_rem, raw_exit=t1, exit_reason="TARGET_1",
                        ts_ist=ts_ist, cost_cfg=cost_cfg, gross_acc=gross_acc, charges_acc=charges_acc,
                        slip_acc=slip_acc, net_acc=net_acc, raw_entry_ref=trigger, is_final=True,
                        note=f"Target 1 hit @ ₹{t1:.2f}.",
                        max_mae_r=max_mae_r, max_mfe_r=max_mfe_r,
                    )
                    cur_status = PaperPositionStatus.CLOSED.value
                    transitions.append({"position_id": pid, "status": cur_status, "reason": "TARGET_1", "symbol": sym})
                    notifications.append({
                        "title": "DHANVIX Paper Target 1",
                        "message": "\n".join([
                            f"🎯 PAPER TARGET 1 — {direction} {ex}:{sym}",
                            f"• Exit Price: ₹{t1:.2f}",
                            f"• Net P&L: ₹{net_acc:+.2f}",
                            "• Mode: [SIMULATED PAPER]",
                        ]),
                        "symbol": sym,
                        "category": "PAPER_EVENT",
                        "dedup_key": f"paper_close_{pid}",
                    })
                    break

                if (ex_var in (ExitVariant.VARIANT_B_PARTIAL_1R_BE.value, ExitVariant.VARIANT_C_ATR_TRAIL.value)) and hit_t2:
                    gross_acc, charges_acc, slip_acc, net_acc = self._close_leg_and_finalize(
                        pos=pos, qty_exit=qty_rem, raw_exit=t2, exit_reason="TARGET_2",
                        ts_ist=ts_ist, cost_cfg=cost_cfg, gross_acc=gross_acc, charges_acc=charges_acc,
                        slip_acc=slip_acc, net_acc=net_acc, raw_entry_ref=trigger, is_final=True,
                        note=f"Target 2 hit @ ₹{t2:.2f}.",
                        max_mae_r=max_mae_r, max_mfe_r=max_mfe_r,
                    )
                    cur_status = PaperPositionStatus.CLOSED.value
                    transitions.append({"position_id": pid, "status": cur_status, "reason": "TARGET_2", "symbol": sym})
                    notifications.append({
                        "title": "DHANVIX Paper Target 2",
                        "message": "\n".join([
                            f"🎯 PAPER TARGET 2 — {direction} {ex}:{sym}",
                            f"• Exit Price: ₹{t2:.2f}",
                            f"• Net P&L: ₹{net_acc:+.2f}",
                            "• Mode: [SIMULATED PAPER]",
                        ]),
                        "symbol": sym,
                        "category": "PAPER_EVENT",
                        "dedup_key": f"paper_close_{pid}",
                    })
                    break

                # Mark unrealized P&L at latest bar along with running MAE/MFE
                unr = ((cls - trigger) if is_long else (trigger - cls)) * qty_rem
                self.storage.update_paper_position(
                    pid,
                    {
                        "last_mark_price": cls,
                        "unrealized_pnl_inr": round(unr, 2),
                        "max_mae_r": max_mae_r,
                        "max_mfe_r": max_mfe_r,
                    },
                )

        # Check if daily loss lock was just triggered on latest closes
        eq_state = self._refresh_unrealized_and_equity(now_dt)
        if eq_state.get("daily_loss_locked"):
            notifications.append({
                "title": "DHANVIX Paper Daily Loss Lock",
                "message": "\n".join([
                    "🔒 DHANVIX — PAPER DAILY LOSS LOCK",
                    f"• Daily Realized P&L: ₹{eq_state['daily_realized_pnl_inr']:+,.2f}",
                    "• Status: Remaining simulated entries paused for today",
                ]),
                "symbol": "PAPER",
                "category": "RISK_LOCK",
                "priority": "high",
                "dedup_key": f"paper_loss_lock_{eq_state['last_reset_date']}",
            })

        return {"transitions": transitions, "notifications": notifications, "account": eq_state}

    def _finalize_unfilled_rl_experience(
        self,
        pos: Dict[str, Any],
        reason: str,
        ref_price: float,
        ts_iso: str,
    ) -> None:
        """Close unfilled PENDING paper RL experiences as INVALID so they never stay orphaned as OPEN."""
        rl_did = str(pos.get("rl_decision_id") or "").strip()
        if not rl_did:
            return
        try:
            self.storage.finalize_rl_experience(
                decision_id=rl_did,
                outcome_status=reason,
                exit_price=float(ref_price or 0.0),
                exit_timestamp=ts_iso,
                gross_pnl_inr=0.0,
                net_pnl_inr=0.0,
                transaction_costs_inr=0.0,
                mae_r=0.0,
                mfe_r=0.0,
                reward_components={"no_trade_component": 0.0, "unfilled_order": True},
                final_reward=0.0,
                r_multiple=0.0,
                validity_status="INVALID",
                validity_reason=f"ORDER_NOT_FILLED_{reason}",
                exit_reason=reason,
                followed_rules=True,
            )
        except Exception:
            pass

    def _close_leg_and_finalize(
        self,
        *,
        pos: Dict[str, Any],
        qty_exit: int,
        raw_exit: float,
        exit_reason: str,
        ts_ist: datetime.datetime,
        cost_cfg: IndiaEquityCostConfig,
        gross_acc: float,
        charges_acc: float,
        slip_acc: float,
        net_acc: float,
        raw_entry_ref: float,
        is_final: bool,
        note: str,
        max_mae_r: float = 0.0,
        max_mfe_r: float = 0.0,
    ) -> Tuple[float, float, float, float]:
        pid = pos["position_id"]
        direction = pos["direction"]
        ts_iso = ts_ist.isoformat(timespec="seconds")
        c_leg = calculate_trade_costs(direction, raw_entry_ref, raw_exit, qty_exit, cost_config=cost_cfg)

        g_tot = round(gross_acc + float(c_leg["gross_pnl_inr"]), 2)
        ch_tot = round(charges_acc + float(c_leg["statutory_and_brokerage_inr"]), 2)
        sl_tot = round(slip_acc + float(c_leg["slippage_inr"]), 2)
        n_tot = round(net_acc + float(c_leg["net_pnl_inr"]), 2)

        acct = self._sync_account_date(ts_ist)
        released_collateral = round(qty_exit * raw_entry_ref, 2)
        new_cash = round(float(acct["cash_available_inr"]) + released_collateral + float(c_leg["net_pnl_inr"]), 2)
        new_realized = round(float(acct["realized_pnl_inr"]) + float(c_leg["net_pnl_inr"]), 2)
        new_daily = round(float(acct["daily_realized_pnl_inr"]) + float(c_leg["net_pnl_inr"]), 2)
        loss_cap = -(float(acct["initial_capital_inr"]) * (self.risk_config.daily_loss_cap_pct / 100.0))

        acc_updates: Dict[str, Any] = {
            "cash_available_inr": new_cash,
            "realized_pnl_inr": new_realized,
            "daily_realized_pnl_inr": new_daily,
            "daily_loss_locked": 1 if (acct["daily_loss_locked"] or new_daily <= loss_cap) else 0,
        }
        if is_final:
            new_streak = (int(acct["consecutive_losses"]) + 1) if n_tot <= 0.0 else 0
            acc_updates["consecutive_losses"] = new_streak
            if new_streak >= self.risk_config.cooldown_losses_limit:
                acc_updates["cooldown_active"] = 1

        self.storage.update_paper_account(self.account_id, acc_updates)

        entry_ref = float(pos.get("fill_entry_price") or raw_entry_ref)
        risk_sh = max(0.05, abs(entry_ref - float(pos["initial_sl"])))
        init_risk_inr = risk_sh * int(pos["qty_initial"] or 1)
        realized_r = round(n_tot / max(0.01, init_risk_inr), 4)

        eff_mae_r = round(max(float(max_mae_r or 0.0), float(pos.get("max_mae_r") or 0.0), max(0.0, -realized_r)), 4)
        eff_mfe_r = round(max(float(max_mfe_r or 0.0), float(pos.get("max_mfe_r") or 0.0), max(0.0, realized_r)), 4)
        pos_updates: Dict[str, Any] = {
            "gross_pnl_inr": g_tot,
            "charges_inr": ch_tot,
            "slippage_inr": sl_tot,
            "net_pnl_inr": n_tot,
            "realized_r": realized_r,
            "r_multiple": realized_r,
            "max_mae_r": eff_mae_r,
            "max_mfe_r": eff_mfe_r,
            "last_mark_price": raw_exit,
            "notes": note,
        }
        if is_final:
            filled_ts = str(pos.get("filled_ist") or "")
            is_same_bar = bool(filled_ts and filled_ts == ts_iso)
            if is_same_bar:
                from loguru import logger
                logger.warning(f"[PaperTrading] SAME_BAR_ENTRY_AND_EXIT flagged for {pid} ({pos.get('symbol')} {exit_reason} @ {ts_iso}).")
            pos_updates.update(
                {
                    "status": PaperPositionStatus.CLOSED.value,
                    "qty_remaining": 0,
                    "unrealized_pnl_inr": 0.0,
                    "closed_ist": ts_iso,
                    "exit_reason": exit_reason,
                    "same_bar_exit": 1 if is_same_bar else 0,
                }
            )
            # Finalize linked RL experience for PAPER outcome separately from SHADOW
            rl_did = pos.get("rl_decision_id")
            if rl_did:
                r_obj = compute_trade_reward(
                    action=direction,
                    net_pnl_inr=n_tot,
                    gross_pnl_inr=g_tot,
                    initial_risk_inr=init_risk_inr,
                    transaction_costs_inr=round(ch_tot + sl_tot, 2),
                    mae_r=eff_mae_r,
                    mfe_r=eff_mfe_r,
                    is_hypothetical_simulation=True,
                    config=self.reward_config,
                )
                try:
                    self.storage.finalize_rl_experience(
                        decision_id=rl_did,
                        outcome_status=exit_reason,
                        exit_price=c_leg["fill_exit"],
                        exit_timestamp=ts_iso,
                        gross_pnl_inr=g_tot,
                        net_pnl_inr=n_tot,
                        transaction_costs_inr=round(ch_tot + sl_tot, 2),
                        charges_inr=ch_tot,
                        slippage_inr=sl_tot,
                        mae_r=eff_mae_r,
                        mfe_r=eff_mfe_r,
                        reward_components=r_obj.to_dict(),
                        final_reward=r_obj.final_reward,
                        r_multiple=realized_r,
                        exit_reason=exit_reason,
                        followed_rules=True,
                    )
                except Exception:
                    pass

        self.storage.update_paper_position(pid, pos_updates)
        self.storage.add_paper_position_event(
            {
                "position_id": pid,
                "event_type": exit_reason,
                "event_ist": ts_iso,
                "data_timestamp": ts_iso,
                "price": float(c_leg["fill_exit"]),
                "qty": qty_exit,
                "pnl_delta_inr": float(c_leg["net_pnl_inr"]),
                "charges_delta_inr": float(c_leg["total_friction_inr"]),
                "details": note,
            }
        )
        return g_tot, ch_tot, sl_tot, n_tot

    def _refresh_unrealized_and_equity(self, now_dt: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        ref_dt = _to_ist(now_dt or datetime.datetime.now(IST))
        acct = self._sync_account_date(ref_dt)
        open_pos = self.storage.get_paper_positions(
            limit=50,
            statuses=[PaperPositionStatus.OPEN.value, PaperPositionStatus.PARTIALLY_CLOSED.value],
            account_id=self.account_id,
        )
        locked_collateral = 0.0
        unr_tot = 0.0
        for p in open_pos:
            locked_collateral += float(p["trigger_price"]) * int(p["qty_remaining"] or 0)
            unr_tot += float(p.get("unrealized_pnl_inr") or 0.0)

        equity = round(float(acct["cash_available_inr"]) + locked_collateral + unr_tot, 2)
        peak = max(float(acct["peak_equity_inr"]), equity)
        dd_now = round(((peak - equity) / max(1.0, peak)) * 100.0, 2)
        max_dd = max(float(acct["max_drawdown_pct"]), dd_now)

        updated = self.storage.update_paper_account(
            self.account_id,
            {
                "unrealized_pnl_inr": round(unr_tot, 2),
                "equity_inr": equity,
                "peak_equity_inr": peak,
                "max_drawdown_pct": max_dd,
            },
        )
        self.storage.append_paper_equity_point(
            {
                "account_id": self.account_id,
                "timestamp_ist": ref_dt.isoformat(timespec="seconds"),
                "cash_available_inr": updated["cash_available_inr"],
                "realized_pnl_inr": updated["realized_pnl_inr"],
                "unrealized_pnl_inr": updated["unrealized_pnl_inr"],
                "equity_inr": equity,
                "drawdown_pct": max_dd,
                "open_positions_count": len(open_pos),
            }
        )
        return updated

    def compute_paper_scoreboard(self, limit: int = 500) -> Dict[str, Any]:
        """Compute portfolio-separated & strategy/model breakdowns exclusively from paper_positions."""
        rows = self.storage.get_paper_positions(limit=limit, account_id=self.account_id)
        acct = self.get_account_summary()
        closed = [r for r in rows if r["status"] == PaperPositionStatus.CLOSED.value]
        rejected = sum(1 for r in rows if r["status"] == PaperPositionStatus.REJECTED.value)
        expired = sum(1 for r in rows if r["status"] == PaperPositionStatus.EXPIRED.value)
        invalidated = sum(1 for r in rows if r["status"] == PaperPositionStatus.INVALIDATED.value)
        min_smpl = int(settings.backtest.MIN_STATISTICAL_SAMPLE)

        def _grp(items: List[Dict[str, Any]]) -> Dict[str, Any]:
            n = len(items)
            wins = sum(1 for x in items if float(x.get("net_pnl_inr") or 0.0) > 0.0)
            losses = n - wins
            g_pnl = round(sum(float(x.get("gross_pnl_inr") or 0.0) for x in items), 2)
            n_pnl = round(sum(float(x.get("net_pnl_inr") or 0.0) for x in items), 2)
            chg = round(sum(float(x.get("charges_inr") or 0.0) for x in items), 2)
            slp = round(sum(float(x.get("slippage_inr") or 0.0) for x in items), 2)
            r_vals = [float(x.get("realized_r") or 0.0) for x in items]
            gw = sum(float(x.get("net_pnl_inr") or 0.0) for x in items if float(x.get("net_pnl_inr") or 0.0) > 0.0)
            gl = abs(sum(float(x.get("net_pnl_inr") or 0.0) for x in items if float(x.get("net_pnl_inr") or 0.0) <= 0.0))
            pf = round(gw / gl, 2) if gl > 0 else None  # undefined with no losses; never fabricate
            sample_ok = n >= min_smpl
            return {
                "trades": n,
                "wins": wins,
                "losses": losses,
                "win_rate_pct": round((wins / n) * 100.0, 2) if (sample_ok and n > 0) else None,
                "sample_sufficient": sample_ok,
                "win_rate_note": "Statistically qualified" if sample_ok else f"Insufficient sample (<{min_smpl} trades)",
                "gross_pnl_inr": g_pnl,
                "net_pnl_inr": n_pnl,
                "charges_inr": chg,
                "slippage_inr": slp,
                "expectancy_r": round(sum(r_vals) / n, 4) if n else 0.0,
                "profit_factor": pf,
            }

        def _bucket(key_fn) -> Dict[str, Dict[str, Any]]:
            g: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
            for c in closed:
                g[str(key_fn(c) or "UNKNOWN")].append(c)
            return {k: _grp(v) for k, v in sorted(g.items())}

        return {
            "scope": "PAPER_ACCOUNT_SIMULATED_ONLY",
            "simulated": True,
            "account": acct,
            "overall": {
                **_grp(closed),
                "rejected_count": rejected,
                "expired_count": expired,
                "invalidated_count": invalidated,
                "max_drawdown_pct": acct["max_drawdown_pct"],
                "net_return_pct": round(((acct["equity_inr"] - acct["initial_capital_inr"]) / max(1.0, acct["initial_capital_inr"])) * 100.0, 2),
            },
            "by_strategy": _bucket(lambda r: r.get("strategy_id")),
            "by_strategy_version": _bucket(lambda r: f"{r.get('strategy_id')} v{r.get('strategy_version')}"),
            "by_symbol": _bucket(lambda r: r.get("symbol")),
            "by_exchange": _bucket(lambda r: r.get("exchange")),
            "by_timeframe": _bucket(lambda r: r.get("timeframe")),
            "by_session_bucket": _bucket(lambda r: r.get("session_bucket")),
            "by_market_regime": _bucket(lambda r: r.get("market_regime")),
            "by_rl_model_version": _bucket(lambda r: r.get("rl_model_version")),
            "by_source_agent": _bucket(lambda r: r.get("source_agent") or r.get("signal_source") or "shadow_validation"),
            "equity_curve": self.storage.get_paper_equity_curve(account_id=self.account_id, limit=250),
        }

    def submit_signal(
        self,
        normalized_signal: Dict[str, Any],
        *,
        now_dt: Optional[datetime.datetime] = None,
        is_market_open: Optional[bool] = None,
        enforce_time_rules: bool = True,
        immediate_fill: bool = False,
    ) -> Dict[str, Any]:
        """Unified paper entry gateway accepting normalized Confluence / Shadow / Multi-Agent signals."""
        if settings.trading.ALLOW_LIVE_ORDERS:
            raise RuntimeError("Safety violation: ALLOW_LIVE_ORDERS must remain False.")
        sig = dict(normalized_signal or {})
        targets = sig.get("targets") or [sig.get("target_1"), sig.get("target_2") or sig.get("target_1")]
        setup = {
            **sig,
            "targets": targets,
            "strategy_id": sig.get("selected_strategy_id") or sig.get("strategy") or sig.get("strategy_id") or "CONFLUENCE_CORE",
            "data_timestamp": sig.get("data_timestamp") or sig.get("signal_timestamp") or "",
        }
        return self.submit_simulated_entry(
            setup,
            signal_id=str(sig.get("signal_id") or sig.get("id") or sig.get("confluence_signal_id") or ""),
            rl_model_version=str(sig.get("rl_model_version") or "NONE_UNAPPROVED"),
            observation_dict=sig.get("rl_observation") or sig.get("observation"),
            now_dt=now_dt,
            is_market_open=is_market_open,
            enforce_time_rules=enforce_time_rules,
            atr_val=float(sig.get("atr") or 0.0) or None,
            immediate_fill=immediate_fill,
            exit_variant=sig.get("exit_variant"),
        )
