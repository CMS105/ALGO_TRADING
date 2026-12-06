"""
core/rl/environment.py — Chronological Indian cash-equity RL trading environment.
Compatible with core/backtesting.py cost & validation contracts, strictly prevents look-ahead
leakage, obeys RiskAgent / strategy-engine risk limits via legal action masking, and applies
intraday MIS cash-equity short rules (no overnight short carry, no F&O/derivatives).
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from agents.technical_agent import _atr, _ema, _rsi, _session_vwap, _supertrend
from config import settings
from core.backtesting import (
    IndiaEquityCostConfig,
    calculate_trade_costs,
    compute_performance_metrics,
    validate_ohlcv_sequence,
)
from core.rl.observation import (
    OBSERVATION_DIM,
    OBSERVATION_FEATURE_NAMES,
    OBSERVATION_SCHEMA_VERSION,
    assemble_state_vector,
    precompute_causal_market_features,
)
from core.rl.policy import (
    ACTION_NAMES,
    RLAction,
    SELECTOR_ACTION_NAMES,
    legal_action_mask,
    select_best_candidate_setup,
)
from core.rl.reward import RewardBreakdown, RewardConfig, compute_trade_reward
from core.storage import IST
from core.strategy_catalogue import ExitVariant, classify_session_bucket
from core.strategy_engine import (
    MarketRegime,
    SHORT_CASH_CONSTRAINT,
    classify_market_regime,
    generate_candidate_setups,
)


@dataclass
class OpenSimPosition:
    decision_id: str
    direction: str             # "LONG" | "SHORT"
    entry_bar_idx: int
    entry_ts: pd.Timestamp
    raw_entry: float
    stop_loss: float
    target_1: float
    qty: int
    risk_per_share: float
    initial_risk_inr: float
    breakeven_moved: bool = False
    mae_r: float = 0.0
    mfe_r: float = 0.0
    prev_unrealized_r: float = 0.0
    market_regime: str = MarketRegime.RANGING.value
    observation_dict: Dict[str, Any] = field(default_factory=dict)
    trades_today_at_entry: int = 0
    short_constraint_note: Optional[str] = None
    strategy_id: str = "RL_DIRECT"
    session_bucket: str = "MIDDAY"
    target_2: float = 0.0
    exit_variant: str = ExitVariant.VARIANT_A_SINGLE_TARGET.value
    partial_1r_taken: bool = False
    partial_1r_pnl_inr: float = 0.0
    partial_1r_gross_inr: float = 0.0
    partial_1r_friction_inr: float = 0.0
    remaining_qty: Optional[int] = None
    initial_size_fraction: float = 1.0
    regime_aligned: bool = True
    candidate_rr: float = 2.0


def split_chronological_slices(
    df: pd.DataFrame,
    train_ratio: float = 0.60,
    val_ratio: float = 0.20,
    min_bars_per_split: int = 35,
) -> Dict[str, pd.DataFrame]:
    """
    Split validated OHLCV series into strictly non-overlapping chronological TRAIN / VAL / TEST slices,
    preferring trading-day boundaries so intraday sessions never straddle split borders.
    """
    validation = validate_ohlcv_sequence(df, min_bars=min_bars_per_split * 3)
    if not validation.valid:
        raise ValueError(f"Cannot create RL chronological splits: {', '.join(validation.limitations)}")

    df_clean = df.copy()
    if not isinstance(df_clean.index, pd.DatetimeIndex):
        df_clean.index = pd.to_datetime(df_clean.index)

    n = len(df_clean)
    raw_cut1 = int(n * train_ratio)
    raw_cut2 = int(n * (train_ratio + val_ratio))

    dates = pd.Series(df_clean.index.date)
    unique_dates = list(dict.fromkeys(dates.tolist()))
    if len(unique_dates) >= 3:
        # Snap cuts to day transitions near target ratios
        day_starts = {d: int(np.argmax(dates.values == d)) for d in unique_dates}
        best_c1 = min(
            [pos for pos in day_starts.values() if pos >= min_bars_per_split],
            key=lambda pos: abs(pos - raw_cut1),
            default=raw_cut1,
        )
        best_c2 = min(
            [pos for pos in day_starts.values() if pos >= best_c1 + min_bars_per_split and (n - pos) >= min_bars_per_split],
            key=lambda pos: abs(pos - raw_cut2),
            default=raw_cut2,
        )
        cut1, cut2 = best_c1, best_c2
    else:
        cut1 = max(min_bars_per_split, raw_cut1)
        cut2 = max(cut1 + min_bars_per_split, min(n - min_bars_per_split, raw_cut2))

    train_df = df_clean.iloc[:cut1].copy()
    val_df = df_clean.iloc[cut1:cut2].copy()
    test_df = df_clean.iloc[cut2:].copy()

    if len(train_df) < min_bars_per_split or len(val_df) < min_bars_per_split or len(test_df) < min_bars_per_split:
        raise ValueError(
            f"Split sizes insufficient ({len(train_df)}, {len(val_df)}, {len(test_df)} < {min_bars_per_split})."
        )
    if train_df.index[-1] >= val_df.index[0] or val_df.index[-1] >= test_df.index[0]:
        raise AssertionError("Chronological split overlap detected.")

    return {"train": train_df, "val": val_df, "test": test_df}


class CashEquityTradingEnv:
    """
    Chronological bar-by-bar RL trading environment for NSE/BSE cash equities.
    Executes entries strictly at Open[t+1], applies IndiaEquityCostConfig friction,
    tracks MAE/MFE, and enforces RiskAgent time/risk/cash-short rules without look-ahead.
    """

    def __init__(
        self,
        df: pd.DataFrame,
        symbol: str = "SYMBOL",
        exchange: str = "NSE",
        timeframe: str = "5m",
        provider: str = "historical_backtest",
        initial_capital_inr: float = 100_000.0,
        cost_config: Optional[IndiaEquityCostConfig] = None,
        reward_config: Optional[RewardConfig] = None,
        enforce_time_rules: bool = True,
        max_holding_minutes: int = 50,
        allow_long_overnight: bool = False,
        news_items: Optional[List[Dict[str, Any]]] = None,
        warmup_bars: int = 30,
        index_df: Optional[pd.DataFrame] = None,
        selector_mode: bool = False,
        exit_variant: str = ExitVariant.VARIANT_A_SINGLE_TARGET.value,
        strategy_ids: Optional[List[str]] = None,
        cooldown_losses_limit: int = 3,
        market_profile: Optional[Dict[str, Any]] = None,
        order_book: Optional[Dict[str, Any]] = None,
        orb_trend_filter: bool = True,
    ):
        self.symbol = str(symbol or "SYMBOL").upper().strip()
        self.exchange = str(exchange or "NSE").upper().strip()
        self.timeframe = str(timeframe or "5m").lower().strip()
        self.provider = provider
        self.initial_capital_inr = float(initial_capital_inr)
        self.cost_config = (cost_config or IndiaEquityCostConfig(exchange=self.exchange)).normalized()
        self.reward_config = reward_config or RewardConfig()
        self.enforce_time_rules = enforce_time_rules
        self.max_holding_minutes = int(max_holding_minutes)
        self.allow_long_overnight = allow_long_overnight
        self.news_items = news_items or []
        self.warmup_bars = max(30, int(warmup_bars))
        self.index_df = index_df
        self.selector_mode = bool(selector_mode)
        self.exit_variant = str(exit_variant or ExitVariant.VARIANT_A_SINGLE_TARGET.value)
        self.strategy_ids = list(strategy_ids) if strategy_ids else None
        self.cooldown_losses_limit = max(1, int(cooldown_losses_limit))
        self.market_profile = market_profile
        self.order_book = order_book
        self.orb_trend_filter = bool(orb_trend_filter)

        validation = validate_ohlcv_sequence(df, expected_timeframe=self.timeframe, min_bars=self.warmup_bars + 5)
        if not validation.valid:
            raise ValueError(f"Invalid OHLCV for RL environment: {', '.join(validation.limitations)}")

        self.df = df.copy()
        if not isinstance(self.df.index, pd.DatetimeIndex):
            self.df.index = pd.to_datetime(self.df.index)
        self.n = len(self.df)

        # Strictly causal series computed ONLY inside this slice (EWM / cumulative / rolling <= t)
        self.opn = self.df["Open"].astype(float)
        self.high = self.df["High"].astype(float)
        self.low = self.df["Low"].astype(float)
        self.close = self.df["Close"].astype(float)
        self.vol = self.df["Volume"].astype(float).clip(lower=0.0)
        self.vwap = _session_vwap(self.df)
        self.ema5 = _ema(self.close, 5)
        self.ema9 = _ema(self.close, 9)
        self.ema21 = _ema(self.close, 21)
        self.rsi = _rsi(self.close, 14)
        self.atr = _atr(self.df, 14)
        self.st_line, self.st_dir = _supertrend(self.df, 10, 3.0)
        self.avg_vol = self.vol.rolling(20, min_periods=1).mean().replace(0.0, 1.0)

        # Shared causal feature extraction computed ONLY within this isolated slice
        self._market_mat, self._regimes, self._bar_ctx = precompute_causal_market_features(
            self.df,
            news_items=self.news_items,
            index_df=self.index_df,
        )
        self._candidate_cache: Dict[int, Dict[str, Any]] = {}
        self.reset()

    def reset(self) -> Tuple[np.ndarray, Dict[str, Any]]:
        self.cursor = self.warmup_bars
        self.capital_inr = self.initial_capital_inr
        self.peak_equity_inr = self.initial_capital_inr
        self.max_drawdown_pct = 0.0
        self.position: Optional[OpenSimPosition] = None
        self.current_date = None
        self.trades_today = 0
        self.daily_pnl_inr = 0.0
        self.consecutive_losses = 0
        self.trades: List[Dict[str, Any]] = []
        self.decisions_log: List[Dict[str, Any]] = []
        self.no_trade_count = 0
        self.total_reward = 0.0
        self._sync_day_counters(self.cursor)
        return self._current_observation_vector(), self._current_info()

    def _sync_day_counters(self, bar_idx: int):
        bar_date = self.df.index[bar_idx].date()
        if self.current_date != bar_date:
            self.current_date = bar_date
            self.trades_today = 0
            self.daily_pnl_inr = 0.0
            self.consecutive_losses = 0

    def _ist_dt(self, ts: pd.Timestamp) -> datetime.datetime:
        dt = ts.to_pydatetime()
        if dt.tzinfo is None:
            return dt.replace(tzinfo=IST)
        return dt.astimezone(IST)

    def _get_candidates_at(self, bar_idx: int) -> Dict[str, Any]:
        if not self.selector_mode or bar_idx < self.warmup_bars:
            return {
                "long_candidates": [],
                "short_candidates": [],
                "all_candidates": [],
                "all_evaluations": [],
                "counts": {"long": 0, "short": 0, "no_trade": 0},
            }
        # Only cache by bar_idx if consecutive_losses == 0 and no position; otherwise risk gate can differ dynamically
        tail_start = max(0, bar_idx - 175)
        if tail_start > 0 and bar_idx < len(self.df) and tail_start < 30:
            tail_start = 0
        # Ensure at least 35 rows and always preserve <= bar_idx causality cleanly
        tail_start = max(0, min(tail_start, max(0, bar_idx - 160)))
        idx_slice = None
        if self.index_df is not None and not self.index_df.empty:
            bar_ts = self.df.index[bar_idx]
            idx_slice = self.index_df.loc[self.index_df.index <= bar_ts]
        return generate_candidate_setups(
            self.df.iloc[tail_start : bar_idx + 1],
            symbol=self.symbol,
            exchange=self.exchange,
            timeframe=self.timeframe,
            provider=self.provider,
            now_dt=self._ist_dt(self.df.index[bar_idx]),
            is_market_open=True,
            capital_inr=self.capital_inr,
            strategy_ids=self.strategy_ids,
            index_df=idx_slice,
            market_profile=self.market_profile,
            order_book=self.order_book,
            orb_trend_filter=self.orb_trend_filter,
            consecutive_losses=0,
            open_positions=0,
            include_evaluations_dict=False,
            precomputed_indicators={
                "vwap": self.vwap.iloc[tail_start : bar_idx + 1],
                "ema5": self.ema5.iloc[tail_start : bar_idx + 1],
                "ema9": self.ema9.iloc[tail_start : bar_idx + 1],
                "ema21": self.ema21.iloc[tail_start : bar_idx + 1],
                "rsi": self.rsi.iloc[tail_start : bar_idx + 1],
                "atr": self.atr.iloc[tail_start : bar_idx + 1],
                "st_line": self.st_line.iloc[tail_start : bar_idx + 1],
                "st_dir": self.st_dir.iloc[tail_start : bar_idx + 1],
                "avg_vol": self.avg_vol.iloc[tail_start : bar_idx + 1],
            },
        )

    def _candidate_summary_at(self, bar_idx: int) -> Optional[Dict[str, Any]]:
        if not self.selector_mode:
            return None
        cached = self._candidate_cache.get(bar_idx)
        if cached is None:
            cached = self._get_candidates_at(bar_idx)
            self._candidate_cache[bar_idx] = cached
        all_cands = cached.get("all_candidates", [])
        return {
            "long_eligible": len(cached.get("long_candidates", [])),
            "short_eligible": len(cached.get("short_candidates", [])),
            "best_rr": max([float(getattr(c, "risk_reward", 0.0) or 0.0) for c in all_cands], default=0.0),
        }

    def _obs_vector_at(self, bar_idx: int) -> np.ndarray:
        pos_side = self.position.direction if self.position else None
        unr_r = 0.0
        exp_inr = 0.0
        if self.position:
            cls = float(self.close.iloc[bar_idx])
            diff = (cls - self.position.raw_entry) if self.position.direction == "LONG" else (self.position.raw_entry - cls)
            unr_r = diff / max(0.01, self.position.risk_per_share)
            rem_q = self.position.remaining_qty if self.position.remaining_qty is not None else self.position.qty
            exp_inr = rem_q * cls

        vec = assemble_state_vector(
            self._market_mat[bar_idx],
            position_side=pos_side,
            unrealized_r=unr_r,
            capital_inr=self.capital_inr,
            position_exposure_inr=exp_inr,
            daily_pnl_inr=self.daily_pnl_inr,
            daily_loss_cap_pct=settings.trading.DAILY_LOSS_CAP_PCT,
            candidate_summary=self._candidate_summary_at(bar_idx),
        )
        return np.asarray(vec, dtype=np.float32)

    def _obs_snapshot_dict(self, bar_idx: int, vec: np.ndarray) -> Dict[str, Any]:
        ts_ist = self._ist_dt(self.df.index[bar_idx])
        ts_iso = ts_ist.isoformat(timespec="seconds")
        return {
            "schema_version": OBSERVATION_SCHEMA_VERSION,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "timeframe": self.timeframe,
            "observation_timestamp": ts_iso,
            "session_bucket": classify_session_bucket(ts_ist),
            "market_regime": self._regimes[bar_idx],
            "features": {name: round(float(vec[k]), 4) for k, name in enumerate(OBSERVATION_FEATURE_NAMES)},
            "context": dict(self._bar_ctx[bar_idx]),
            "candidate_summary": self._candidate_summary_at(bar_idx) or {"long_eligible": 0, "short_eligible": 0, "best_rr": 0.0},
        }

    def _current_observation_vector(self) -> np.ndarray:
        if self.cursor >= self.n - 1:
            return np.zeros(OBSERVATION_DIM, dtype=np.float32)
        return self._obs_vector_at(self.cursor)

    def _can_open_at_bar(self, bar_idx: int) -> Tuple[bool, Optional[str]]:
        if self.position is not None:
            return False, "Position already open"
        if bar_idx >= self.n - 2:
            return False, "End of series reached; cannot open next-bar position"

        loss_cap_inr = -(self.capital_inr * (settings.trading.DAILY_LOSS_CAP_PCT / 100.0))
        if self.daily_pnl_inr <= loss_cap_inr:
            return False, "Daily loss cap hit"
        if self.consecutive_losses >= self.cooldown_losses_limit:
            return False, f"Cooling-off lock active ({self.consecutive_losses} consecutive losses)"
        if self.trades_today >= settings.trading.MAX_TRADES_PER_DAY:
            return False, "Max trades/day reached"

        dt = self._ist_dt(self.df.index[bar_idx])
        hhmm = dt.strftime("%H:%M")
        if self.enforce_time_rules:
            if hhmm < settings.trading.MARKET_OPEN_BLOCK_END or hhmm >= settings.trading.NO_NEW_ENTRY_AFTER:
                return False, f"Outside intraday entry window ({hhmm} IST)"

        a = max(0.05, float(self.atr.iloc[bar_idx]))
        cls = float(self.close.iloc[bar_idx])
        regime = self._regimes[bar_idx]
        if regime in (MarketRegime.HIGH_VOLATILITY.value, MarketRegime.LOW_LIQUIDITY.value):
            return False, f"Blocked by regime {regime}"

        next_open = float(self.opn.iloc[bar_idx + 1])
        risk_dist = max(0.2, 1.25 * a)
        risk_budget = self.capital_inr * (settings.backtest.RISK_PER_TRADE_PCT / 100.0)
        qty_cap = int(self.capital_inr // max(1.0, next_open))
        qty_risk = int(risk_budget // risk_dist)
        if next_open <= 0 or min(qty_cap, qty_risk) < 1 or cls <= 0:
            return False, "Insufficient capital for 1% risk sizing"

        return True, None

    def _must_force_exit_at_bar(self, bar_idx: int) -> bool:
        if not self.position:
            return False
        dt = self._ist_dt(self.df.index[bar_idx])
        hhmm = dt.strftime("%H:%M")
        if bar_idx >= self.n - 2:
            return True
        next_date = self.df.index[bar_idx + 1].date()
        # Indian cash-equity rule: SHORT can NEVER carry overnight! Force exit by 15:10 IST or end of session
        if self.position.direction == "SHORT":
            if hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME or next_date != self.position.entry_ts.date():
                return True
        elif not self.allow_long_overnight:
            if hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME or next_date != self.position.entry_ts.date():
                return True
        held_mins = (self.df.index[bar_idx] - self.position.entry_ts).total_seconds() / 60.0
        if held_mins >= self.max_holding_minutes:
            return True
        return False

    def legal_mask(self) -> np.ndarray:
        if self.cursor >= self.n - 1:
            return legal_action_mask(
                has_position=False,
                can_open_trade=False,
                has_long_candidate=False if self.selector_mode else True,
                has_short_candidate=False if self.selector_mode else True,
            )
        if self.position is not None:
            return legal_action_mask(
                has_position=True,
                can_open_trade=False,
                force_exit_now=self._must_force_exit_at_bar(self.cursor),
            )
        can_open, _ = self._can_open_at_bar(self.cursor)
        if self.selector_mode and can_open:
            cands = self._candidate_cache.get(self.cursor)
            if cands is None:
                cands = self._get_candidates_at(self.cursor)
                self._candidate_cache[self.cursor] = cands
            has_long = len(cands.get("long_candidates", [])) > 0
            has_short = len(cands.get("short_candidates", [])) > 0
            return legal_action_mask(
                has_position=False,
                can_open_trade=True,
                has_long_candidate=has_long,
                has_short_candidate=has_short,
            )
        return legal_action_mask(has_position=False, can_open_trade=can_open)

    def _current_info(self) -> Dict[str, Any]:
        bar_idx = min(self.cursor, self.n - 1)
        cands = None
        if self.selector_mode and self.position is None and bar_idx >= self.warmup_bars and bar_idx < self.n - 1:
            cands = self._candidate_cache.get(bar_idx)
            if cands is None:
                cands = self._get_candidates_at(bar_idx)
                self._candidate_cache[bar_idx] = cands
        return {
            "bar_idx": bar_idx,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "timeframe": self.timeframe,
            "df": self.df,
            "vwap": self.vwap,
            "ema9": self.ema9,
            "ema21": self.ema21,
            "rsi": self.rsi,
            "atr": self.atr,
            "st_dir": self.st_dir,
            "st_line": self.st_line,
            "avg_vol": self.avg_vol,
            "candidates": cands,
            "has_position": self.position is not None,
            "capital_inr": round(self.capital_inr, 2),
            "trades_today": self.trades_today,
            "consecutive_losses": self.consecutive_losses,
            "selector_mode": self.selector_mode,
            "exit_variant": self.exit_variant,
        }

    def _finalize_position(
        self,
        exit_bar_idx: int,
        raw_exit: float,
        exit_reason: str,
        risk_violation: bool = False,
    ) -> Tuple[RewardBreakdown, Dict[str, Any]]:
        assert self.position is not None
        pos = self.position
        exit_ts = self.df.index[exit_bar_idx]
        rem_qty = pos.remaining_qty if pos.remaining_qty is not None else pos.qty
        if rem_qty > 0:
            cost_res = calculate_trade_costs(
                direction=pos.direction,
                raw_entry=pos.raw_entry,
                raw_exit=raw_exit,
                qty=rem_qty,
                cost_config=self.cost_config,
            )
            rem_net = float(cost_res["net_pnl_inr"])
            rem_gross = float(cost_res["gross_pnl_inr"])
            rem_slip = float(cost_res["slippage_inr"])
            rem_stat = float(cost_res["statutory_and_brokerage_inr"])
            rem_fric = float(cost_res["total_friction_inr"])
            fill_entry = cost_res["fill_entry"]
            fill_exit = cost_res["fill_exit"]
        else:
            rem_net = rem_gross = rem_slip = rem_stat = rem_fric = 0.0
            fill_entry = round(pos.raw_entry, 4)
            fill_exit = round(raw_exit, 4)

        net_pnl = round(pos.partial_1r_pnl_inr + rem_net, 2)
        gross_pnl = round(pos.partial_1r_gross_inr + rem_gross, 2)
        total_friction = round(pos.partial_1r_friction_inr + rem_fric, 2)

        prev_equity = self.capital_inr
        self.capital_inr = max(100.0, self.capital_inr + rem_net)
        self.daily_pnl_inr += rem_net
        if net_pnl < 0:
            self.consecutive_losses += 1
        else:
            self.consecutive_losses = 0
        self.peak_equity_inr = max(self.peak_equity_inr, self.capital_inr)
        dd_now = ((self.peak_equity_inr - self.capital_inr) / max(1.0, self.peak_equity_inr)) * 100.0
        prev_dd = ((self.peak_equity_inr - prev_equity) / max(1.0, self.peak_equity_inr)) * 100.0
        dd_inc = max(0.0, dd_now - prev_dd)
        self.max_drawdown_pct = max(self.max_drawdown_pct, dd_now)

        reward_b = compute_trade_reward(
            action="EXIT" if exit_reason == "AGENT_EXIT" else pos.direction,
            net_pnl_inr=net_pnl,
            gross_pnl_inr=gross_pnl,
            initial_risk_inr=pos.initial_risk_inr,
            transaction_costs_inr=total_friction,
            mae_r=pos.mae_r,
            mfe_r=pos.mfe_r,
            drawdown_increment_pct=dd_inc,
            trades_today=pos.trades_today_at_entry,
            risk_violation=risk_violation,
            regime_aligned=pos.regime_aligned,
            candidate_rr=pos.candidate_rr,
            is_hypothetical_simulation=True,
            config=self.reward_config,
        )

        net_r = round(net_pnl / max(0.01, pos.initial_risk_inr), 4)
        gross_r = round(gross_pnl / max(0.01, pos.initial_risk_inr), 4)
        holding_minutes = max(1, int((exit_ts - pos.entry_ts).total_seconds() // 60))

        trade_rec = {
            "decision_id": pos.decision_id,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "timeframe": self.timeframe,
            "strategy_id": pos.strategy_id,
            "session_bucket": pos.session_bucket,
            "exit_variant": pos.exit_variant,
            "partial_1r_taken": pos.partial_1r_taken,
            "initial_size_fraction": pos.initial_size_fraction,
            "direction": pos.direction,
            "market_regime": pos.market_regime,
            "short_constraint_note": pos.short_constraint_note,
            "entry_time": pos.entry_ts.isoformat(),
            "exit_time": exit_ts.isoformat(),
            "holding_minutes": holding_minutes,
            "raw_entry": round(pos.raw_entry, 4),
            "raw_exit": round(raw_exit, 4),
            "fill_entry": fill_entry,
            "fill_exit": fill_exit,
            "sl": round(pos.stop_loss, 4),
            "t1": round(pos.target_1, 4),
            "t2": round(pos.target_2 or pos.target_1, 4),
            "qty": pos.qty,
            "initial_risk_inr": round(pos.initial_risk_inr, 2),
            "gross_pnl_inr": gross_pnl,
            "net_pnl_inr": net_pnl,
            "gross_r": gross_r,
            "net_r": net_r,
            "slippage_inr": round(rem_slip, 2),
            "statutory_and_brokerage_inr": round(rem_stat, 2),
            "total_friction_inr": total_friction,
            "mae_r": round(pos.mae_r, 4),
            "mfe_r": round(pos.mfe_r, 4),
            "exit_reason": exit_reason,
            "is_hypothetical_simulation": True,
            "reward_components": reward_b.to_dict(),
            "final_reward": reward_b.final_reward,
            "observation": pos.observation_dict,
        }
        self.trades.append(trade_rec)
        self.position = None
        return reward_b, trade_rec

    def step(self, action_idx: int) -> Tuple[np.ndarray, float, bool, Dict[str, Any]]:
        bar_idx = self.cursor
        self._sync_day_counters(bar_idx)
        legal = self.legal_mask()
        obs_vec = self._obs_vector_at(bar_idx)
        obs_snap = self._obs_snapshot_dict(bar_idx, obs_vec)
        obs_ts_iso = obs_snap["observation_timestamp"]
        obs_regime = obs_snap["market_regime"]

        risk_violation = False
        if not legal[action_idx]:
            # Enforce safety: never allow bypassing risk limits; record violation & snap to legal fallback
            risk_violation = True
            action_idx = int(RLAction.EXIT) if self.position is not None else int(RLAction.NO_TRADE)

        action_name = SELECTOR_ACTION_NAMES[action_idx] if self.selector_mode else ACTION_NAMES[action_idx]
        direction_name = ACTION_NAMES[action_idx]
        step_reward = 0.0
        completed_trade: Optional[Dict[str, Any]] = None
        reward_obj: Optional[RewardBreakdown] = None

        if self.position is None:
            if action_idx in (int(RLAction.LONG), int(RLAction.SHORT)):
                entry_idx = bar_idx + 1
                raw_entry = float(self.opn.iloc[entry_idx])
                a = max(0.05, float(self.atr.iloc[bar_idx]))
                selected_strategy_id = "RL_DIRECT"
                selected_session = classify_session_bucket(self._ist_dt(self.df.index[bar_idx]))
                size_fraction = 1.0
                cand_rr = 2.0
                if self.selector_mode:
                    cands = self._candidate_cache.get(bar_idx) or self._get_candidates_at(bar_idx)
                    pool = cands["long_candidates"] if direction_name == "LONG" else cands["short_candidates"]
                    chosen = select_best_candidate_setup(pool, session_bucket=selected_session, regime=obs_regime)
                    if chosen is not None:
                        selected_strategy_id = chosen.strategy_id or chosen.strategy_name
                        selected_session = chosen.session_bucket or selected_session
                        size_fraction = float(getattr(chosen, "initial_size_fraction", 1.0) or 1.0)
                        cand_entry = float(chosen.entry_price or raw_entry)
                        cand_sl = float(chosen.stop_loss or (cand_entry - 1.25 * a))
                        risk_dist = max(0.2, abs(cand_entry - cand_sl))
                        t1_mult = max(1.0, float(chosen.risk_reward or 2.0))
                        chosen_targets = list(getattr(chosen, "targets", []) or [])
                        if len(chosen_targets) >= 2 and risk_dist > 0:
                            t2_mult = max(t1_mult, abs(float(chosen_targets[1]) - cand_entry) / risk_dist)
                        else:
                            t2_mult = max(2.5, t1_mult)
                        cand_rr = t1_mult
                    else:
                        risk_dist = max(0.2, 1.25 * a)
                        t1_mult = 2.0
                        t2_mult = 2.8
                else:
                    risk_dist = max(0.2, 1.25 * a)
                    t1_mult = 2.0
                    t2_mult = 2.5

                risk_budget = self.capital_inr * (settings.backtest.RISK_PER_TRADE_PCT / 100.0)
                base_qty = max(1, min(int(self.capital_inr // raw_entry), int(risk_budget // risk_dist)))
                qty = max(1, min(int(self.capital_inr // raw_entry), int(round(base_qty * size_fraction))))
                sl = raw_entry - risk_dist if direction_name == "LONG" else raw_entry + risk_dist
                t1 = raw_entry + t1_mult * risk_dist if direction_name == "LONG" else max(0.05, raw_entry - t1_mult * risk_dist)
                t2 = raw_entry + t2_mult * risk_dist if direction_name == "LONG" else max(0.05, raw_entry - t2_mult * risk_dist)
                self.trades_today += 1

                self.position = OpenSimPosition(
                    decision_id=f"rl_{self.symbol}_{uuid.uuid4().hex[:10]}",
                    direction=direction_name,
                    entry_bar_idx=entry_idx,
                    entry_ts=self.df.index[entry_idx],
                    raw_entry=raw_entry,
                    stop_loss=round(sl, 4),
                    target_1=round(t1, 4),
                    target_2=round(t2, 4),
                    qty=qty,
                    remaining_qty=qty,
                    risk_per_share=risk_dist,
                    initial_risk_inr=round(risk_dist * qty, 2),
                    market_regime=obs_regime,
                    observation_dict=obs_snap,
                    trades_today_at_entry=self.trades_today,
                    short_constraint_note=SHORT_CASH_CONSTRAINT if direction_name == "SHORT" else None,
                    strategy_id=selected_strategy_id,
                    session_bucket=selected_session,
                    exit_variant=self.exit_variant,
                    initial_size_fraction=size_fraction,
                    regime_aligned=True,
                    candidate_rr=cand_rr,
                )

                # Evaluate immediate completed entry bar [entry_idx] intrabar SL/T1 excursion cleanly
                reward_obj, completed_trade = self._check_bar_excursion_or_close(entry_idx, force_close_if_needed=False)
                step_reward = reward_obj.final_reward if reward_obj else 0.0
            else:
                # NO_TRADE action: inspect causal skipped move cleanly using strictly historical comparison window if needed,
                # or 0.0 when market/risk precluded entry
                self.no_trade_count += 1
                next_bar_move_r = 0.0
                if bar_idx + 3 < self.n:
                    a = max(0.05, float(self.atr.iloc[bar_idx]))
                    fwd_move = abs(float(self.close.iloc[bar_idx + 3]) - float(self.close.iloc[bar_idx]))
                    next_bar_move_r = fwd_move / max(0.2, 1.25 * a)
                can_open, _ = self._can_open_at_bar(bar_idx)
                reward_obj = compute_trade_reward(
                    action="NO_TRADE",
                    risk_violation=not can_open or risk_violation,
                    skipped_favorable_r=next_bar_move_r if can_open else 0.0,
                    is_hypothetical_simulation=True,
                    config=self.reward_config,
                )
                step_reward = reward_obj.final_reward
                self.decisions_log.append(
                    {
                        "bar_idx": bar_idx,
                        "timestamp": obs_ts_iso,
                        "action": action_name,
                        "market_regime": obs_regime,
                        "session_bucket": obs_snap.get("session_bucket", "MIDDAY"),
                        "reward": step_reward,
                        "reward_components": reward_obj.to_dict(),
                    }
                )
        else:
            if action_idx == int(RLAction.EXIT):
                exit_idx = min(bar_idx + 1, self.n - 1)
                raw_exit = float(self.opn.iloc[exit_idx]) if exit_idx > bar_idx else float(self.close.iloc[bar_idx])
                reward_obj, completed_trade = self._finalize_position(
                    exit_bar_idx=exit_idx,
                    raw_exit=raw_exit,
                    exit_reason="AGENT_EXIT",
                    risk_violation=risk_violation,
                )
                step_reward = reward_obj.final_reward
            else:
                # HOLD: step to bar_idx + 1 and check intrabar SL / T1 / EOD rules
                next_idx = bar_idx + 1
                reward_obj, completed_trade = self._check_bar_excursion_or_close(next_idx, force_close_if_needed=True)
                step_reward = reward_obj.final_reward if reward_obj else 0.0

        self.total_reward += step_reward
        self.cursor += 1
        done = self.cursor >= self.n - 2

        if done and self.position is not None:
            # Close remaining open position cleanly at final bar close (no EOD carry leakage)
            end_idx = self.n - 1
            r_end, t_end = self._finalize_position(
                exit_bar_idx=end_idx,
                raw_exit=float(self.close.iloc[end_idx]),
                exit_reason="DATA_END",
            )
            self.total_reward += r_end.final_reward
            step_reward += r_end.final_reward
            completed_trade = t_end
            reward_obj = r_end

        if completed_trade:
            self.decisions_log.append(
                {
                    "bar_idx": bar_idx,
                    "decision_id": completed_trade["decision_id"],
                    "timestamp": completed_trade["entry_time"],
                    "action": completed_trade["direction"],
                    "market_regime": completed_trade["market_regime"],
                    "net_pnl_inr": completed_trade["net_pnl_inr"],
                    "reward": completed_trade["final_reward"],
                    "reward_components": completed_trade["reward_components"],
                }
            )

        next_vec = self._current_observation_vector() if not done else np.zeros(OBSERVATION_DIM, dtype=np.float32)
        info = self._current_info()
        info["completed_trade"] = completed_trade
        info["reward_breakdown"] = reward_obj.to_dict() if reward_obj else {}
        return next_vec, float(step_reward), bool(done), info

    def _check_bar_excursion_or_close(
        self,
        check_idx: int,
        force_close_if_needed: bool,
    ) -> Tuple[Optional[RewardBreakdown], Optional[Dict[str, Any]]]:
        assert self.position is not None
        pos = self.position
        hi = float(self.high.iloc[check_idx])
        lo = float(self.low.iloc[check_idx])
        cls = float(self.close.iloc[check_idx])
        risk_dist = max(0.01, pos.risk_per_share)

        if pos.direction == "LONG":
            fav_px = hi - pos.raw_entry
            adv_px = max(0.0, pos.raw_entry - lo)
            unr_r = (cls - pos.raw_entry) / risk_dist
            pos.mfe_r = max(pos.mfe_r, fav_px / risk_dist)
            pos.mae_r = max(pos.mae_r, adv_px / risk_dist)

            if not pos.breakeven_moved and hi >= pos.raw_entry + risk_dist:
                pos.breakeven_moved = True
                pos.stop_loss = pos.raw_entry
                if (
                    pos.exit_variant == ExitVariant.VARIANT_B_PARTIAL_1R_BE.value
                    and not pos.partial_1r_taken
                    and (pos.remaining_qty or pos.qty) > 1
                ):
                    half_q = max(1, (pos.remaining_qty or pos.qty) // 2)
                    p_cost = calculate_trade_costs("LONG", pos.raw_entry, pos.raw_entry + risk_dist, half_q, self.cost_config)
                    pos.partial_1r_pnl_inr += float(p_cost["net_pnl_inr"])
                    pos.partial_1r_gross_inr += float(p_cost["gross_pnl_inr"])
                    pos.partial_1r_friction_inr += float(p_cost["total_friction_inr"])
                    self.capital_inr = max(100.0, self.capital_inr + float(p_cost["net_pnl_inr"]))
                    self.daily_pnl_inr += float(p_cost["net_pnl_inr"])
                    pos.remaining_qty = max(1, (pos.remaining_qty or pos.qty) - half_q)
                    pos.partial_1r_taken = True

            if pos.breakeven_moved and pos.exit_variant == ExitVariant.VARIANT_C_ATR_TRAIL.value:
                a_bar = max(0.05, float(self.atr.iloc[check_idx]))
                pos.stop_loss = max(pos.stop_loss, round(hi - 1.5 * a_bar, 4))

            if lo <= pos.stop_loss:
                exit_reason = (
                    "TRAIL_STOP"
                    if (pos.breakeven_moved and pos.exit_variant == ExitVariant.VARIANT_C_ATR_TRAIL.value)
                    else ("BREAKEVEN_EXIT" if pos.breakeven_moved else "STOP_LOSS")
                )
                return self._finalize_position(check_idx, pos.stop_loss, exit_reason)
            target_px = pos.target_2 if pos.exit_variant == ExitVariant.VARIANT_C_ATR_TRAIL.value and pos.target_2 > pos.target_1 else pos.target_1
            if hi >= target_px:
                return self._finalize_position(check_idx, target_px, "TARGET_2" if target_px > pos.target_1 else "TARGET_1")
        else:
            fav_px = pos.raw_entry - lo
            adv_px = max(0.0, hi - pos.raw_entry)
            unr_r = (pos.raw_entry - cls) / risk_dist
            pos.mfe_r = max(pos.mfe_r, fav_px / risk_dist)
            pos.mae_r = max(pos.mae_r, adv_px / risk_dist)

            if not pos.breakeven_moved and lo <= pos.raw_entry - risk_dist:
                pos.breakeven_moved = True
                pos.stop_loss = pos.raw_entry
                if (
                    pos.exit_variant == ExitVariant.VARIANT_B_PARTIAL_1R_BE.value
                    and not pos.partial_1r_taken
                    and (pos.remaining_qty or pos.qty) > 1
                ):
                    half_q = max(1, (pos.remaining_qty or pos.qty) // 2)
                    p_cost = calculate_trade_costs("SHORT", pos.raw_entry, max(0.05, pos.raw_entry - risk_dist), half_q, self.cost_config)
                    pos.partial_1r_pnl_inr += float(p_cost["net_pnl_inr"])
                    pos.partial_1r_gross_inr += float(p_cost["gross_pnl_inr"])
                    pos.partial_1r_friction_inr += float(p_cost["total_friction_inr"])
                    self.capital_inr = max(100.0, self.capital_inr + float(p_cost["net_pnl_inr"]))
                    self.daily_pnl_inr += float(p_cost["net_pnl_inr"])
                    pos.remaining_qty = max(1, (pos.remaining_qty or pos.qty) - half_q)
                    pos.partial_1r_taken = True

            if pos.breakeven_moved and pos.exit_variant == ExitVariant.VARIANT_C_ATR_TRAIL.value:
                a_bar = max(0.05, float(self.atr.iloc[check_idx]))
                pos.stop_loss = min(pos.stop_loss, round(lo + 1.5 * a_bar, 4))

            if hi >= pos.stop_loss:
                exit_reason = (
                    "TRAIL_STOP"
                    if (pos.breakeven_moved and pos.exit_variant == ExitVariant.VARIANT_C_ATR_TRAIL.value)
                    else ("BREAKEVEN_EXIT" if pos.breakeven_moved else "STOP_LOSS")
                )
                return self._finalize_position(check_idx, pos.stop_loss, exit_reason)
            target_px = pos.target_2 if pos.exit_variant == ExitVariant.VARIANT_C_ATR_TRAIL.value and 0 < pos.target_2 < pos.target_1 else pos.target_1
            if lo <= target_px:
                return self._finalize_position(check_idx, target_px, "TARGET_2" if target_px < pos.target_1 else "TARGET_1")

        # Check intraday square-off (always enforced on SHORT, and on LONG unless delivery enabled)
        dt = self._ist_dt(self.df.index[check_idx])
        hhmm = dt.strftime("%H:%M")
        eod_short = pos.direction == "SHORT" and (
            hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME or check_idx >= self.n - 2
        )
        eod_long = pos.direction == "LONG" and not self.allow_long_overnight and (
            hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME or check_idx >= self.n - 2
        )
        held_mins = (self.df.index[check_idx] - pos.entry_ts).total_seconds() / 60.0
        if force_close_if_needed and (eod_short or eod_long or held_mins >= self.max_holding_minutes):
            reason = "EOD_SQUAREOFF" if (eod_short or eod_long) else "TIME_EXIT"
            return self._finalize_position(check_idx, cls, reason)

        delta_r = unr_r - pos.prev_unrealized_r
        pos.prev_unrealized_r = unr_r
        step_r = compute_trade_reward(
            action="HOLD",
            unrealized_r_delta=delta_r,
            config=self.reward_config,
        )
        return step_r, None

    def episode_summary(self) -> Dict[str, Any]:
        perf = compute_performance_metrics(self.trades, initial_capital_inr=self.initial_capital_inr)
        returns = [t["net_r"] for t in self.trades]
        risk_adj = round(float(np.mean(returns) / np.std(returns)), 3) if len(returns) >= 2 and np.std(returns) > 1e-6 else round(float(perf["expectancy_r"]), 3)

        by_regime: Dict[str, Dict[str, Any]] = {}
        by_strategy: Dict[str, Dict[str, Any]] = {}
        by_session: Dict[str, Dict[str, Any]] = {}
        for t in self.trades:
            reg = t.get("market_regime", "UNKNOWN")
            by_regime.setdefault(reg, {"trades": 0, "wins": 0, "net_pnl_inr": 0.0})
            by_regime[reg]["trades"] += 1
            if t["net_pnl_inr"] > 0:
                by_regime[reg]["wins"] += 1
            by_regime[reg]["net_pnl_inr"] = round(by_regime[reg]["net_pnl_inr"] + t["net_pnl_inr"], 2)

            sid = t.get("strategy_id", "RL_DIRECT")
            by_strategy.setdefault(sid, {"trades": 0, "wins": 0, "net_pnl_inr": 0.0})
            by_strategy[sid]["trades"] += 1
            if t["net_pnl_inr"] > 0:
                by_strategy[sid]["wins"] += 1
            by_strategy[sid]["net_pnl_inr"] = round(by_strategy[sid]["net_pnl_inr"] + t["net_pnl_inr"], 2)

            sess = t.get("session_bucket", "MIDDAY")
            by_session.setdefault(sess, {"trades": 0, "wins": 0, "net_pnl_inr": 0.0})
            by_session[sess]["trades"] += 1
            if t["net_pnl_inr"] > 0:
                by_session[sess]["wins"] += 1
            by_session[sess]["net_pnl_inr"] = round(by_session[sess]["net_pnl_inr"] + t["net_pnl_inr"], 2)

        return {
            **perf,
            "risk_adjusted_return": risk_adj,
            "turnover_trades": len(self.trades),
            "no_trade_decisions": self.no_trade_count,
            "decisions_count": len(self.trades) + self.no_trade_count,
            "transaction_costs_inr": perf["total_costs_inr"],
            "total_reward": round(self.total_reward, 4),
            "regime_breakdown": by_regime,
            "strategy_breakdown": by_strategy,
            "session_breakdown": by_session,
            "selector_mode": self.selector_mode,
            "exit_variant": self.exit_variant,
            "sample_sufficient": len(self.trades) >= 30,
            "schema_version": OBSERVATION_SCHEMA_VERSION,
        }
