"""
core/strategy_engine.py — Common Strategy Interface, Initial Cash-Equity Strategies & RL Evaluation Contract.
Manual-trading decision-support only: never executes broker orders, never covers derivatives/F&O,
and rejects incomplete, stale, high-risk, or conflicting market observations with NO_TRADE.
"""

from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd

from agents.risk_agent import RiskAgent, compute_nse_cash_intraday_charges
from agents.technical_agent import _atr, _ema, _rsi, _session_vwap, _supertrend
from config import settings
from core.market_data import FreshnessStatus, assess_dataframe_quality
from core.storage import IST
from core.strategy_catalogue import (
    CATALOGUE_BY_ID,
    ExitVariant,
    IMPLEMENTED_STRATEGY_IDS,
    SessionBucket,
    StrategyLifecycleStatus,
    classify_session_bucket,
)
from core.strategy_catalogue_rules import evaluate_catalogue_strategy_at_bar


CORE_STRATEGY_VERSIONS: Dict[str, str] = {
    "VWAP_EMA_PULLBACK": "1.0.0",
    "ORB_MOMENTUM": "1.0.0",
    "SUPERTREND_VOLUME": "1.0.0",
}

ALLOWED_INTRADAY_TIMEFRAMES = ("5m", "15m")

SHORT_CASH_CONSTRAINT = (
    "Intraday Cash Equity (MIS) SHORT only — overnight short carry is not allowed in Indian cash "
    "equities; must exit before exchange square-off (15:10 IST)."
)


class StrategyDirection(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    NO_TRADE = "NO_TRADE"


class MarketRegime(str, Enum):
    TRENDING_UP = "TRENDING_UP"
    TRENDING_DOWN = "TRENDING_DOWN"
    RANGING = "RANGING"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    LOW_VOLATILITY = "LOW_VOLATILITY"
    BREAKOUT = "BREAKOUT"
    REVERSAL = "REVERSAL"
    LOW_LIQUIDITY = "LOW_LIQUIDITY"
    UNVERIFIED = "UNVERIFIED"


@dataclass
class StrategySetup:
    strategy_name: str
    strategy_version: str
    exchange: str
    symbol: str
    timeframe: str
    direction: str                           # LONG | SHORT | NO_TRADE
    entry_price: Optional[float]
    entry_zone: Optional[List[float]]
    stop_loss: Optional[float]
    targets: List[float]
    risk_reward: Optional[float]
    confidence: Optional[int]                # Only present when genuinely calibrated; None otherwise
    calibrated_probability: Optional[float]  # Out-of-sample validated probability if sample >= threshold
    explanation: str
    supporting_indicators: Dict[str, Any]
    entry_conditions: List[str]
    exit_conditions: List[str]
    invalidation_conditions: List[str]
    market_regime: str
    data_timestamp: Optional[str]
    data_provider: str
    strategy_timestamp: str
    short_constraint_note: Optional[str] = None
    risk_checks: Dict[str, Any] = field(default_factory=dict)
    rl_observation: Dict[str, Any] = field(default_factory=dict)
    manual_only: bool = True
    strategy_id: str = ""
    research_source: str = "DHANVIX Baseline Core"
    evidence_quality: str = "PRACTITIONER_HYPOTHESIS_UNVERIFIED"
    session_bucket: str = SessionBucket.OFF_SESSION.value
    confirmation_conditions: List[str] = field(default_factory=list)
    liquidity_checks: Dict[str, Any] = field(default_factory=dict)
    lifecycle_status: str = StrategyLifecycleStatus.BACKTESTING.value
    exit_variant: str = ExitVariant.VARIANT_A_SINGLE_TARGET.value
    initial_size_fraction: float = 1.0

    def __post_init__(self):
        if not self.strategy_id:
            self.strategy_id = self.strategy_name

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def classify_detailed_market_regime(
    df: pd.DataFrame,
    bar_idx: int,
    ema9: pd.Series,
    ema21: pd.Series,
    atr: pd.Series,
    rel_vol: float,
    rsi: Optional[pd.Series] = None,
) -> Tuple[str, str, Dict[str, Any]]:
    """
    Determine both canonical primary regime (backward-compatible) and granular 7-state
    detailed regime (TRENDING_UP, TRENDING_DOWN, RANGING, HIGH_VOLATILITY, LOW_VOLATILITY,
    BREAKOUT, REVERSAL) using strictly causal bars <= bar_idx.
    """
    if bar_idx < 1 or df.empty:
        return MarketRegime.UNVERIFIED.value, MarketRegime.UNVERIFIED.value, {"atr_pct": 0.0, "slope_pct": 0.0}

    close = float(df["Close"].iloc[bar_idx])
    opn = float(df["Open"].iloc[bar_idx])
    hi = float(df["High"].iloc[bar_idx])
    lo = float(df["Low"].iloc[bar_idx])
    vol = float(df["Volume"].iloc[bar_idx])
    atr_val = float(atr.iloc[bar_idx])
    atr_pct = (atr_val / close * 100.0) if close > 0 else 0.0
    e9 = float(ema9.iloc[bar_idx])
    e21 = float(ema21.iloc[bar_idx])
    slope = ((e21 - float(ema21.iloc[max(0, bar_idx - 5)])) / max(1e-6, close)) * 100.0
    rsi_val = float(rsi.iloc[bar_idx]) if (rsi is not None and len(rsi) > bar_idx and np.isfinite(rsi.iloc[bar_idx])) else 50.0
    rng = max(1e-6, hi - lo)
    body_ratio = abs(close - opn) / rng

    # Primary (backward-compatible 5-state + LOW_LIQUIDITY)
    if vol <= 0:
        primary = MarketRegime.LOW_LIQUIDITY.value
    elif atr_pct > 5.0:
        primary = MarketRegime.HIGH_VOLATILITY.value
    elif e9 > e21 and close > e21 and slope >= 0.05:
        primary = MarketRegime.TRENDING_UP.value
    elif e9 < e21 and close < e21 and slope <= -0.05:
        primary = MarketRegime.TRENDING_DOWN.value
    else:
        primary = MarketRegime.RANGING.value

    # Detailed 7-state classification
    detailed = primary
    if vol <= 0:
        detailed = MarketRegime.LOW_LIQUIDITY.value
    elif atr_pct >= 2.2 or (atr_val > 0 and (hi - lo) >= 2.5 * atr_val):
        detailed = MarketRegime.HIGH_VOLATILITY.value
    else:
        # Check causal range breakout across prior 10 bars
        lookback_start = max(0, bar_idx - 12)
        if bar_idx - lookback_start >= 6:
            prev_hi = float(df["High"].iloc[lookback_start:bar_idx].max())
            prev_lo = float(df["Low"].iloc[lookback_start:bar_idx].min())
            broke_up = close > prev_hi and close > opn and body_ratio >= 0.45 and float(rel_vol or 0.0) >= 1.35
            broke_dn = close < prev_lo and close < opn and body_ratio >= 0.45 and float(rel_vol or 0.0) >= 1.35
            if broke_up or broke_dn:
                detailed = MarketRegime.BREAKOUT.value

        # Check causal trend/mean reversal if not already classified as BREAKOUT
        if detailed == primary and bar_idx >= 6:
            e9_prev = float(ema9.iloc[max(0, bar_idx - 3)])
            e21_prev = float(ema21.iloc[max(0, bar_idx - 3)])
            bull_cross = (e9_prev <= e21_prev and e9 > e21 and close > e9) or (slope < -0.03 and rsi_val <= 36.0 and close > opn and body_ratio >= 0.5)
            bear_cross = (e9_prev >= e21_prev and e9 < e21 and close < e9) or (slope > 0.03 and rsi_val >= 64.0 and close < opn and body_ratio >= 0.5)
            if bull_cross or bear_cross:
                detailed = MarketRegime.REVERSAL.value

        if detailed == MarketRegime.RANGING.value and atr_pct <= 0.35:
            detailed = MarketRegime.LOW_VOLATILITY.value

    diag = {
        "atr_pct": round(atr_pct, 3),
        "slope_pct": round(slope, 3),
        "rel_volume": round(float(rel_vol or 0.0), 2),
        "rsi14": round(rsi_val, 1),
        "body_ratio": round(body_ratio, 2),
    }
    return primary, detailed, diag


def classify_market_regime(
    df: pd.DataFrame,
    bar_idx: int,
    ema9: pd.Series,
    ema21: pd.Series,
    atr: pd.Series,
    rel_vol: float,
    *,
    detailed: bool = False,
    rsi: Optional[pd.Series] = None,
) -> str:
    primary, det, _ = classify_detailed_market_regime(
        df=df, bar_idx=bar_idx, ema9=ema9, ema21=ema21, atr=atr, rel_vol=rel_vol, rsi=rsi,
    )
    return det if detailed else primary


def _no_trade_setup(
    strategy_name: str,
    exchange: str,
    symbol: str,
    timeframe: str,
    reason: str,
    regime: str,
    data_timestamp: Optional[str],
    data_provider: str,
    strategy_ts: str,
    indicators: Optional[Dict[str, Any]] = None,
    risk_checks: Optional[Dict[str, Any]] = None,
    calibrated_probability: Optional[float] = None,
) -> StrategySetup:
    obs = {
        "exchange": exchange,
        "symbol": symbol,
        "timeframe": timeframe,
        "strategy_name": strategy_name,
        "strategy_version": CORE_STRATEGY_VERSIONS.get(strategy_name, "1.0.0"),
        "market_regime": regime,
        "indicators": indicators or {},
        "action": StrategyDirection.NO_TRADE.value,
        "entry": None,
        "stop_loss": None,
        "targets": [],
        "risk_inr": 0.0,
        "data_timestamp": data_timestamp,
        "data_provider": data_provider,
    }
    return StrategySetup(
        strategy_id=strategy_name,
        strategy_name=strategy_name,
        strategy_version=CATALOGUE_BY_ID[strategy_name].version if strategy_name in CATALOGUE_BY_ID else CORE_STRATEGY_VERSIONS.get(strategy_name, "1.0.0"),
        research_source=CATALOGUE_BY_ID[strategy_name].research_source if strategy_name in CATALOGUE_BY_ID else "DHANVIX Baseline Core",
        evidence_quality=CATALOGUE_BY_ID[strategy_name].evidence_quality if strategy_name in CATALOGUE_BY_ID else "PRACTITIONER_HYPOTHESIS_UNVERIFIED",
        session_bucket=SessionBucket.OFF_SESSION.value,
        lifecycle_status=StrategyLifecycleStatus.DISABLED.value if (risk_checks or {}).get("veto_reasons") == ["STRATEGY_DISABLED"] else (CATALOGUE_BY_ID[strategy_name].initial_lifecycle_status if strategy_name in CATALOGUE_BY_ID else StrategyLifecycleStatus.BACKTESTING.value),
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        direction=StrategyDirection.NO_TRADE.value,
        entry_price=None,
        entry_zone=None,
        stop_loss=None,
        targets=[],
        risk_reward=None,
        confidence=int(round(calibrated_probability)) if calibrated_probability is not None else None,
        calibrated_probability=calibrated_probability,
        explanation=reason,
        supporting_indicators=indicators or {},
        entry_conditions=[],
        exit_conditions=[],
        invalidation_conditions=[],
        market_regime=regime,
        data_timestamp=data_timestamp,
        data_provider=data_provider,
        strategy_timestamp=strategy_ts,
        short_constraint_note=None,
        risk_checks=risk_checks or {"approved": False, "veto_reasons": [reason]},
        rl_observation=obs,
        manual_only=True,
    )


def evaluate_raw_strategy_at_bar(
    strategy_name: str,
    df: pd.DataFrame,
    bar_idx: int,
    vwap: pd.Series,
    ema9: pd.Series,
    ema21: pd.Series,
    rsi: pd.Series,
    atr: pd.Series,
    st_dir: pd.Series,
    st_line: pd.Series,
    avg_vol: pd.Series,
) -> Dict[str, Any]:
    """
    Strictly causal single-strategy rule evaluator inspecting ONLY indices <= bar_idx.
    Returns structured candidate direction, entry_price, stop_loss, targets, conditions, and indicators.
    """
    if bar_idx < 25 or bar_idx >= len(df):
        return {"direction": StrategyDirection.NO_TRADE.value, "reason": "Insufficient lookback history for indicator stabilization."}

    opn = float(df["Open"].iloc[bar_idx])
    hi = float(df["High"].iloc[bar_idx])
    lo = float(df["Low"].iloc[bar_idx])
    cls = float(df["Close"].iloc[bar_idx])
    vol = float(df["Volume"].iloc[bar_idx])
    avg_v = max(1.0, float(avg_vol.iloc[bar_idx]))
    rel_v = round(vol / avg_v, 2)

    vw = float(vwap.iloc[bar_idx])
    e9 = float(ema9.iloc[bar_idx])
    e21 = float(ema21.iloc[bar_idx])
    r_val = float(rsi.iloc[bar_idx])
    a = max(0.05, float(atr.iloc[bar_idx]))
    st_now = int(st_dir.iloc[bar_idx])
    st_prev = int(st_dir.iloc[bar_idx - 1])
    st_val = float(st_line.iloc[bar_idx])

    ind_snap = {
        "close": round(cls, 2),
        "vwap": round(vw, 2),
        "ema9": round(e9, 2),
        "ema21": round(e21, 2),
        "rsi14": round(r_val, 1),
        "atr14": round(a, 2),
        "rel_volume": rel_v,
        "volume": int(vol),
        "supertrend_dir": st_now,
        "supertrend_line": round(st_val, 2),
    }

    direction = StrategyDirection.NO_TRADE.value
    sl = 0.0
    entry_conds: List[str] = []
    exit_conds: List[str] = []
    inval_conds: List[str] = []
    reason = "Strategy conditions not met at completed candle."

    if strategy_name == "VWAP_EMA_PULLBACK":
        if e9 > e21 and lo <= vw * 1.003 and cls > vw and 48.0 <= r_val <= 68.0 and rel_v >= 1.0:
            direction = StrategyDirection.LONG.value
            sl = round(min(cls - 1.0 * a, lo - 0.25 * a), 2)
            entry_conds = [
                f"EMA9 (₹{e9:.2f}) > EMA21 (₹{e21:.2f}) bullish alignment",
                f"Candle pulled back near VWAP (low ₹{lo:.2f} <= ₹{vw * 1.003:.2f}) and closed above VWAP (₹{cls:.2f} > ₹{vw:.2f})",
                f"RSI(14) = {r_val:.1f} inside healthy momentum zone (48–68) with {rel_v:.2f}x volume",
            ]
            exit_conds = ["Reach Target 1 (2.0R) or Target 2 (3.0R)", "Trail SL to entry cost after +1R move", "Intraday square-off before 15:10 IST"]
            inval_conds = [f"Close breaks below stop-loss ₹{sl:.2f}", "Close loses VWAP & EMA21 bearish cross forms"]
            reason = f"VWAP + EMA bullish pullback reclaim above ₹{vw:.2f}."
        elif e9 < e21 and hi >= vw * 0.997 and cls < vw and 32.0 <= r_val <= 52.0 and rel_v >= 1.0:
            direction = StrategyDirection.SHORT.value
            sl = round(max(cls + 1.0 * a, hi + 0.25 * a), 2)
            entry_conds = [
                f"EMA9 (₹{e9:.2f}) < EMA21 (₹{e21:.2f}) bearish alignment",
                f"Candle rallied into VWAP rejection (high ₹{hi:.2f} >= ₹{vw * 0.997:.2f}) and closed below VWAP (₹{cls:.2f} < ₹{vw:.2f})",
                f"RSI(14) = {r_val:.1f} inside bearish momentum zone (32–52) with {rel_v:.2f}x volume",
            ]
            exit_conds = ["Reach Target 1 (2.0R) or Target 2 (3.0R)", "Trail SL to cost after +1R move", "Mandatory MIS short square-off before 15:10 IST"]
            inval_conds = [f"Break above stop-loss ₹{sl:.2f}", "Candle reclaims VWAP and EMA21"]
            reason = f"VWAP + EMA bearish pullback rejection below ₹{vw:.2f}."

    elif strategy_name == "ORB_MOMENTUM":
        prev_hi = float(df["High"].iloc[bar_idx - 4 : bar_idx].max())
        prev_lo = float(df["Low"].iloc[bar_idx - 4 : bar_idx].min())
        ind_snap["range_high_3bar"] = round(prev_hi, 2)
        ind_snap["range_low_3bar"] = round(prev_lo, 2)
        if cls > prev_hi and rel_v >= 1.15 and cls > vw:
            direction = StrategyDirection.LONG.value
            sl = round(min(cls - 1.25 * a, max(prev_lo, cls - 2.0 * a)), 2)
            entry_conds = [
                f"Close (₹{cls:.2f}) broke above prior range high (₹{prev_hi:.2f})",
                f"Confirmed above session VWAP (₹{vw:.2f}) on {rel_v:.2f}x volume expansion (>=1.15x)",
            ]
            exit_conds = ["Book partial/full at Target 1 (2.0R) & Target 2 (3.0R)", "Intraday exit prior to 15:10 IST"]
            inval_conds = [f"Drop below stop-loss ₹{sl:.2f}", "Failed breakout closing back below VWAP"]
            reason = f"Range breakout LONG above ₹{prev_hi:.2f} with {rel_v:.2f}x relative volume."
        elif cls < prev_lo and rel_v >= 1.15 and cls < vw:
            direction = StrategyDirection.SHORT.value
            sl = round(max(cls + 1.25 * a, min(prev_hi, cls + 2.0 * a)), 2)
            entry_conds = [
                f"Close (₹{cls:.2f}) broke below prior range low (₹{prev_lo:.2f})",
                f"Confirmed below session VWAP (₹{vw:.2f}) on {rel_v:.2f}x volume expansion (>=1.15x)",
            ]
            exit_conds = ["Book at Target 1 (2.0R) & Target 2 (3.0R)", "Mandatory MIS square-off prior to 15:10 IST"]
            inval_conds = [f"Rally above stop-loss ₹{sl:.2f}", "Failed breakdown reclaiming VWAP"]
            reason = f"Range breakdown SHORT below ₹{prev_lo:.2f} with {rel_v:.2f}x relative volume."

    elif strategy_name == "SUPERTREND_VOLUME":
        if st_now == 1 and st_prev == -1 and rel_v >= 1.05 and cls > vw:
            direction = StrategyDirection.LONG.value
            sl = round(min(cls - 1.0 * a, max(cls - 2.5 * a, st_val if st_val > 0 and st_val < cls else cls - 1.25 * a)), 2)
            entry_conds = [
                f"Supertrend(10,3) flipped BULLISH at ₹{st_val:.2f}",
                f"Price (₹{cls:.2f}) > VWAP (₹{vw:.2f}) with {rel_v:.2f}x volume (>=1.05x)",
            ]
            exit_conds = ["Reach Target 1 (2.0R) or Target 2 (3.0R)", "Exit immediately if Supertrend flips BEARISH", "MIS exit before 15:10 IST"]
            inval_conds = [f"Break below SL ₹{sl:.2f}", "Supertrend bearish flip"]
            reason = f"Supertrend bullish reversal with {rel_v:.2f}x volume confirmation."
        elif st_now == -1 and st_prev == 1 and rel_v >= 1.05 and cls < vw:
            direction = StrategyDirection.SHORT.value
            sl = round(max(cls + 1.0 * a, min(cls + 2.5 * a, st_val if st_val > cls else cls + 1.25 * a)), 2)
            entry_conds = [
                f"Supertrend(10,3) flipped BEARISH at ₹{st_val:.2f}",
                f"Price (₹{cls:.2f}) < VWAP (₹{vw:.2f}) with {rel_v:.2f}x volume (>=1.05x)",
            ]
            exit_conds = ["Reach Target 1 (2.0R) or Target 2 (3.0R)", "Exit if Supertrend flips BULLISH", "MIS square-off before 15:10 IST"]
            inval_conds = [f"Break above SL ₹{sl:.2f}", "Supertrend bullish flip"]
            reason = f"Supertrend bearish reversal with {rel_v:.2f}x volume confirmation."

    if direction == StrategyDirection.NO_TRADE.value:
        return {
            "direction": StrategyDirection.NO_TRADE.value,
            "reason": reason,
            "indicators": ind_snap,
            "entry_price": None,
            "stop_loss": None,
            "targets": [],
            "entry_conditions": [],
            "exit_conditions": [],
            "invalidation_conditions": [],
        }

    risk_dist = abs(cls - sl)
    if risk_dist <= 0:
        return {
            "direction": StrategyDirection.NO_TRADE.value,
            "reason": "Computed stop-loss equals entry price (zero risk distance).",
            "indicators": ind_snap,
            "entry_price": None,
            "stop_loss": None,
            "targets": [],
        }

    if direction == StrategyDirection.LONG.value:
        t1 = round(cls + 2.15 * risk_dist, 2)
        t2 = round(cls + 3.2 * risk_dist, 2)
    else:
        t1 = round(max(0.05, cls - 2.15 * risk_dist), 2)
        t2 = round(max(0.05, cls - 3.2 * risk_dist), 2)

    return {
        "direction": direction,
        "entry_price": round(cls, 2),
        "entry_zone": [round(cls - 0.15 * a, 2), round(cls + 0.15 * a, 2)],
        "stop_loss": round(sl, 2),
        "targets": [t1, t2],
        "risk_reward": round(abs(t1 - cls) / risk_dist, 2),
        "reason": reason,
        "indicators": ind_snap,
        "entry_conditions": entry_conds,
        "exit_conditions": exit_conds,
        "invalidation_conditions": inval_conds,
    }


def evaluate_strategy_setup(
    df: Optional[pd.DataFrame],
    symbol: str,
    strategy_name: str = "VWAP_EMA_PULLBACK",
    exchange: str = "NSE",
    timeframe: str = "5m",
    provider: str = "yfinance",
    now_dt: Optional[datetime.datetime] = None,
    is_market_open: Optional[bool] = None,
    capital_inr: float = 100_000.0,
    max_risk_pct: float = 1.0,
    min_rr: Optional[float] = None,
    min_volume: float = 1_000.0,
    min_traded_value_inr: float = 50_000.0,
    disabled_strategies: Optional[Set[str]] = None,
    calibrated_win_rate_pct: Optional[float] = None,
    validated_sample_size: int = 0,
    bar_idx: Optional[int] = None,
    manual_sl_override: Optional[float] = None,
    index_df: Optional[pd.DataFrame] = None,
    market_profile: Optional[Dict[str, Any]] = None,
    order_book: Optional[Dict[str, Any]] = None,
    orb_trend_filter: bool = True,
    leverage_x: float = 1.0,
    consecutive_losses: int = 0,
    cooldown_losses_limit: Optional[int] = None,
    open_positions: int = 0,
    max_simultaneous_positions: Optional[int] = None,
    check_conflicts: bool = True,
    precomputed_indicators: Optional[Dict[str, Any]] = None,
    precomputed_quality: Optional[Any] = None,
) -> StrategySetup:
    """
    Common Strategy Interface evaluating CORE or 12-Setup Catalogue hypotheses with strict
    data-quality, timeframe, liquidity/circuit, session-bucket, daily risk, and Indian cash constraints.
    """
    cat_meta = CATALOGUE_BY_ID.get(strategy_name)
    eff_min_rr = float(min_rr if min_rr is not None else (cat_meta.min_rr if cat_meta else settings.trading.MIN_PLANNER_RR))
    ref_dt = now_dt or datetime.datetime.now(IST)
    strategy_ts = ref_dt.isoformat(timespec="seconds")
    ex = str(exchange or "NSE").upper().strip()
    sym = str(symbol or "").upper().strip()
    tf = str(timeframe or "5m").lower().strip()

    cal_prob: Optional[float] = None
    if calibrated_win_rate_pct is not None and validated_sample_size >= int(settings.backtest.MIN_STATISTICAL_SAMPLE):
        cal_prob = round(float(calibrated_win_rate_pct), 2)

    if tf not in ALLOWED_INTRADAY_TIMEFRAMES:
        return _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"Timeframe '{tf}' unsupported for intraday cash-equity strategies (allowed: {ALLOWED_INTRADAY_TIMEFRAMES}).",
            MarketRegime.UNVERIFIED.value, None, provider, strategy_ts,
            calibrated_probability=cal_prob,
        )

    if ex not in ("NSE", "BSE"):
        return _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"Exchange '{ex}' unsupported (only NSE and BSE cash equities).",
            MarketRegime.UNVERIFIED.value, None, provider, strategy_ts,
            calibrated_probability=cal_prob,
        )

    # Cut DataFrame strictly up to bar_idx so no future candles are ever visible
    df_eval = df.iloc[: bar_idx + 1] if (df is not None and bar_idx is not None) else df
    quality = precomputed_quality if precomputed_quality is not None else assess_dataframe_quality(
        df_eval,
        symbol=sym,
        exchange=ex,
        timeframe=tf,
        provider=provider,
        now_dt=ref_dt,
        is_market_open=is_market_open,
    )
    if quality.validation_status != "OK" or quality.freshness in (FreshnessStatus.MISSING.value, FreshnessStatus.INVALID.value, FreshnessStatus.STALE.value):
        return _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"Data quality gate blocked setup: freshness={quality.freshness}, status={quality.validation_status}"
            + (f" ({quality.error})" if quality.error else ""),
            MarketRegime.UNVERIFIED.value, quality.source_timestamp, provider, strategy_ts,
            risk_checks={"approved": False, "veto_reasons": [f"DATA_{quality.freshness}"]},
            calibrated_probability=cal_prob,
        )

    if df_eval is None or len(df_eval) < 30:
        return _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"Insufficient history ({len(df_eval) if df_eval is not None else 0} < 30 bars required).",
            MarketRegime.UNVERIFIED.value, quality.source_timestamp, provider, strategy_ts,
            calibrated_probability=cal_prob,
        )

    if strategy_name not in CATALOGUE_BY_ID:
        return _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"Strategy '{strategy_name}' is not recognized in DHANVIX core or research catalogue.",
            MarketRegime.UNVERIFIED.value, quality.source_timestamp, provider, strategy_ts,
            calibrated_probability=cal_prob,
        )

    if disabled_strategies and strategy_name in disabled_strategies:
        return _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"Strategy '{strategy_name}' is DISABLED due to backtest validation thresholds.",
            MarketRegime.UNVERIFIED.value, quality.source_timestamp, provider, strategy_ts,
            risk_checks={"approved": False, "veto_reasons": ["STRATEGY_DISABLED"]},
            calibrated_probability=cal_prob,
        )

    close_s = df_eval["Close"].astype(float)
    vol_s = df_eval["Volume"].astype(float)
    if precomputed_indicators is not None:
        vwap = precomputed_indicators["vwap"]
        ema5 = precomputed_indicators["ema5"]
        ema9 = precomputed_indicators["ema9"]
        ema21 = precomputed_indicators["ema21"]
        rsi = precomputed_indicators["rsi"]
        atr = precomputed_indicators["atr"]
        st_line = precomputed_indicators["st_line"]
        st_dir = precomputed_indicators["st_dir"]
        avg_vol = precomputed_indicators["avg_vol"]
    else:
        vwap = _session_vwap(df_eval)
        ema5 = _ema(close_s, 5)
        ema9 = _ema(close_s, 9)
        ema21 = _ema(close_s, 21)
        rsi = _rsi(close_s, 14)
        atr = _atr(df_eval, 14)
        st_line, st_dir = _supertrend(df_eval, 10, 3.0)
        avg_vol = vol_s.rolling(20, min_periods=1).mean().replace(0.0, 1.0)

    idx_eval = len(df_eval) - 1
    bar_ts = pd.Timestamp(df_eval.index[idx_eval]).to_pydatetime()
    bar_ts = bar_ts.replace(tzinfo=IST) if bar_ts.tzinfo is None else bar_ts.astimezone(IST)
    session_bucket = classify_session_bucket(bar_ts)

    rel_v = float(vol_s.iloc[idx_eval] / avg_vol.iloc[idx_eval])
    regime = classify_market_regime(df_eval, idx_eval, ema9, ema21, atr, rel_v)
    last_vol = float(vol_s.iloc[idx_eval])
    last_close = float(close_s.iloc[idx_eval])
    last_hi = float(df_eval["High"].iloc[idx_eval])
    last_lo = float(df_eval["Low"].iloc[idx_eval])
    traded_val = last_vol * last_close
    circuit_suspected = bool(last_hi == last_lo and last_vol > 0)
    liq_checks = {
        "volume": int(last_vol),
        "traded_value_inr": round(traded_val, 2),
        "min_volume": int(min_volume),
        "min_traded_value_inr": round(float(min_traded_value_inr), 2),
        "circuit_suspected": circuit_suspected,
        "passed": (last_vol >= float(min_volume)) and (traded_val >= float(min_traded_value_inr)) and (not circuit_suspected),
    }

    min_px = float(getattr(settings.trading, "MIN_STOCK_PRICE_INR", 50.0))
    if last_close < min_px:
        setup_px = _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"UNIVERSE_FILTER: price ₹{last_close:.2f} < minimum ₹{min_px:.2f}.",
            regime, quality.source_timestamp, provider, strategy_ts,
            risk_checks={"approved": False, "veto_reasons": ["UNIVERSE_PRICE_FILTER"]},
            calibrated_probability=cal_prob,
        )
        setup_px.session_bucket = session_bucket
        setup_px.liquidity_checks = liq_checks
        return setup_px

    avg_bar_turn = float((df_eval["Close"].astype(float) * df_eval["Volume"].astype(float)).tail(20).mean())
    est_sess_turn = avg_bar_turn * 75.0
    min_turn = float(getattr(settings.trading, "MIN_AVG_TURNOVER_INR", 50_000_000.0))
    if est_sess_turn < min_turn:
        setup_tn = _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"UNIVERSE_FILTER: low estimated session turnover ₹{est_sess_turn:,.0f} < ₹{min_turn:,.0f}.",
            MarketRegime.LOW_LIQUIDITY.value, quality.source_timestamp, provider, strategy_ts,
            risk_checks={"approved": False, "veto_reasons": ["UNIVERSE_TURNOVER_FILTER"]},
            calibrated_probability=cal_prob,
        )
        setup_tn.session_bucket = session_bucket
        setup_tn.liquidity_checks = liq_checks
        return setup_tn

    if circuit_suspected or last_vol < float(min_volume) or traded_val < float(min_traded_value_inr):
        setup_nt = _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"Liquidity/circuit filter blocked setup (vol={int(last_vol)}, value=₹{traded_val:,.0f}, circuit={circuit_suspected}).",
            MarketRegime.LOW_LIQUIDITY.value, quality.source_timestamp, provider, strategy_ts,
            risk_checks={"approved": False, "veto_reasons": ["LIQUIDITY_OR_CIRCUIT_VETO"]},
            calibrated_probability=cal_prob,
        )
        setup_nt.session_bucket = session_bucket
        setup_nt.liquidity_checks = liq_checks
        return setup_nt

    if regime == MarketRegime.HIGH_VOLATILITY.value:
        setup_hv = _no_trade_setup(
            strategy_name, ex, sym, tf,
            "Extreme volatility regime (>5% ATR): setup withheld for capital protection.",
            regime, quality.source_timestamp, provider, strategy_ts,
            calibrated_probability=cal_prob,
        )
        setup_hv.session_bucket = session_bucket
        setup_hv.liquidity_checks = liq_checks
        return setup_hv

    if strategy_name in CORE_STRATEGY_VERSIONS:
        cand = evaluate_raw_strategy_at_bar(
            strategy_name=strategy_name,
            df=df_eval,
            bar_idx=idx_eval,
            vwap=vwap,
            ema9=ema9,
            ema21=ema21,
            rsi=rsi,
            atr=atr,
            st_dir=st_dir,
            st_line=st_line,
            avg_vol=avg_vol,
        )
    else:
        cand = evaluate_catalogue_strategy_at_bar(
            strategy_id=strategy_name,
            df=df_eval,
            bar_idx=idx_eval,
            vwap=vwap,
            ema5=ema5,
            ema9=ema9,
            ema21=ema21,
            rsi=rsi,
            atr=atr,
            avg_vol=avg_vol,
            index_df=index_df,
            market_profile=market_profile,
            order_book=order_book,
            orb_trend_filter=orb_trend_filter,
        )

    if cand.get("lifecycle_status") == StrategyLifecycleStatus.DATA_UNAVAILABLE.value:
        setup_du = _no_trade_setup(
            strategy_name, ex, sym, tf,
            cand["reason"], MarketRegime.UNVERIFIED.value, quality.source_timestamp, provider, strategy_ts,
            indicators=cand.get("indicators"),
            risk_checks={"approved": False, "veto_reasons": ["DATA_UNAVAILABLE"]},
            calibrated_probability=cal_prob,
        )
        setup_du.lifecycle_status = StrategyLifecycleStatus.DATA_UNAVAILABLE.value
        setup_du.session_bucket = session_bucket
        setup_du.liquidity_checks = liq_checks
        return setup_du

    if cand["direction"] == StrategyDirection.NO_TRADE.value:
        setup_nt2 = _no_trade_setup(
            strategy_name, ex, sym, tf,
            cand["reason"], regime, quality.source_timestamp, provider, strategy_ts,
            indicators=cand.get("indicators"), calibrated_probability=cal_prob,
        )
        setup_nt2.session_bucket = session_bucket
        setup_nt2.liquidity_checks = liq_checks
        return setup_nt2

    direction = cand["direction"]
    entry = float(cand["entry_price"])
    sl = float(manual_sl_override if manual_sl_override is not None else cand["stop_loss"])
    targets = list(cand["targets"])
    size_frac = float(cand.get("initial_size_fraction") or 1.0)
    exit_var = str(cand.get("exit_variant") or ExitVariant.VARIANT_A_SINGLE_TARGET.value)

    # Risk validation checks (invalid stop-loss, R:R, daily risk cooldown/simultaneous, position sizing, costs, conflicts)
    eff_cooldown_limit = int(cooldown_losses_limit if cooldown_losses_limit is not None else getattr(settings.trading, "PAPER_COOLDOWN_LOSSES_LIMIT", 3))
    eff_max_open = int(max_simultaneous_positions if max_simultaneous_positions is not None else getattr(settings.trading, "MAX_CONCURRENT_POSITIONS", 3))
    risk_vetoes: List[str] = []
    if consecutive_losses >= eff_cooldown_limit:
        risk_vetoes.append(f"COOLING_OFF_ACTIVE: {consecutive_losses} consecutive losses reached limit {eff_cooldown_limit}.")
    if open_positions >= eff_max_open:
        risk_vetoes.append(f"MAX_SIMULTANEOUS_EXPOSURE: {open_positions}/{eff_max_open} positions open.")
    if float(leverage_x) > 1.0 + 1e-6:
        risk_vetoes.append(f"LEVERAGE_REJECTED: Requested {float(leverage_x):.2f}x exceeds strict 1.0x unleveraged cash limit.")
    if sl <= 0 or entry <= 0:
        risk_vetoes.append("INVALID_PRICE_OR_STOP: Entry and stop-loss must be strictly positive.")
    elif direction == StrategyDirection.LONG.value and sl >= entry:
        risk_vetoes.append(f"INVALID_STOP_LOSS: LONG stop-loss ₹{sl:.2f} must be below entry ₹{entry:.2f}.")
    elif direction == StrategyDirection.SHORT.value and sl <= entry:
        risk_vetoes.append(f"INVALID_STOP_LOSS: SHORT stop-loss ₹{sl:.2f} must be above entry ₹{entry:.2f}.")

    min_stop_pct = float(getattr(settings.trading, "MIN_STOP_PCT", 0.5))
    if manual_sl_override is None and entry > 0 and sl > 0:
        eff_atr_sl = float(atr.iloc[idx_eval]) if (atr is not None and len(atr) > idx_eval and not pd.isna(atr.iloc[idx_eval])) else 0.0
        auto_floor_pct = max(min_stop_pct, 0.70)
        cur_sl_dist = abs(entry - sl)
        min_auto_dist = max(entry * (auto_floor_pct / 100.0), 1.15 * eff_atr_sl)
        if cur_sl_dist < min_auto_dist:
            sl_dist = max(entry * (min_stop_pct / 100.0), 1.35 * eff_atr_sl)
            sl = round(entry - sl_dist, 2) if direction == StrategyDirection.LONG.value else round(entry + sl_dist, 2)
            if targets:
                orig_rr = max(float(getattr(settings.trading, "DEFAULT_TARGET_RR", 2.15)), abs(targets[0] - entry) / max(1e-6, cur_sl_dist))
                targets[0] = round(entry + sl_dist * orig_rr, 2) if direction == StrategyDirection.LONG.value else round(entry - sl_dist * orig_rr, 2)
                if len(targets) > 1:
                    orig_rr2 = max(orig_rr + 1.0, abs(targets[1] - entry) / max(1e-6, cur_sl_dist))
                    targets[1] = round(entry + sl_dist * orig_rr2, 2) if direction == StrategyDirection.LONG.value else round(entry - sl_dist * orig_rr2, 2)

    risk_per_share = abs(entry - sl)
    if not risk_vetoes:
        stop_pct = (risk_per_share / entry) * 100.0
        if stop_pct < (min_stop_pct - 1e-4) or stop_pct > 6.0:
            risk_vetoes.append(f"STOP_DISTANCE_OUT_OF_RANGE: {stop_pct:.2f}% outside [{min_stop_pct:.2f}%, 6.00%].")

    rr = round(abs(targets[0] - entry) / max(1e-6, risk_per_share), 2) if (targets and risk_per_share > 0) else 0.0
    if rr + 1e-6 < eff_min_rr:
        risk_vetoes.append(f"RR_BELOW_MINIMUM: 1:{rr:.2f} < 1:{eff_min_rr:.2f}")

    # Check conflicting directional signal among enabled core strategies
    if check_conflicts:
        conflicts: List[str] = []
        for other_strat in CORE_STRATEGY_VERSIONS:
            if other_strat == strategy_name or (disabled_strategies and other_strat in disabled_strategies):
                continue
            other_cand = evaluate_raw_strategy_at_bar(
                other_strat, df_eval, idx_eval, vwap, ema9, ema21, rsi, atr, st_dir, st_line, avg_vol
            )
            od = other_cand.get("direction")
            if od in (StrategyDirection.LONG.value, StrategyDirection.SHORT.value) and od != direction:
                conflicts.append(f"{other_strat}={od}")
        if conflicts:
            risk_vetoes.append(f"CONFLICTING_SIGNALS: Opposing signals ({', '.join(conflicts)}).")

    eff_cap_buying = float(capital_inr)
    max_risk_inr = round(float(capital_inr) * (float(max_risk_pct) / 100.0), 2)
    qty = 0
    if risk_per_share > 0 and not risk_vetoes:
        qty_risk = int(max_risk_inr // risk_per_share)
        qty_cap = int(eff_cap_buying // entry)
        full_qty = min(qty_risk, qty_cap)
        qty = max(1, int(full_qty * size_frac)) if full_qty >= 1 else 0
        if qty < 1:
            risk_vetoes.append(f"CAPITAL_INSUFFICIENT: Capital ₹{capital_inr:,.0f} cannot fund >=1 share within {max_risk_pct}% risk.")

    if risk_vetoes:
        setup_veto = _no_trade_setup(
            strategy_name, ex, sym, tf,
            f"Risk check rejected setup: {'; '.join(risk_vetoes)}",
            regime, quality.source_timestamp, provider, strategy_ts,
            indicators=cand.get("indicators"),
            risk_checks={
                "approved": False,
                "veto_reasons": risk_vetoes,
                "stop_distance_inr": round(risk_per_share, 2),
                "risk_reward": rr,
                "max_risk_inr": max_risk_inr,
                "capital_inr": capital_inr,
                "position_size_shares": qty,
            },
            calibrated_probability=cal_prob,
        )
        setup_veto.session_bucket = session_bucket
        setup_veto.liquidity_checks = liq_checks
        return setup_veto

    charges = compute_nse_cash_intraday_charges(entry, targets[0], qty)
    short_note = SHORT_CASH_CONSTRAINT if direction == StrategyDirection.SHORT.value else None
    risk_checks = {
        "approved": True,
        "veto_reasons": [],
        "stop_distance_inr": round(risk_per_share, 2),
        "stop_distance_pct": round((risk_per_share / entry) * 100.0, 2),
        "risk_reward": rr,
        "position_size_shares": qty,
        "initial_size_fraction": size_frac,
        "leverage_x": leverage_x,
        "risk_amount_inr": round(qty * risk_per_share, 2),
        "max_risk_inr": max_risk_inr,
        "capital_inr": capital_inr,
        "estimated_charges_inr": charges["total"],
        "freshness": quality.freshness,
        "liquidity_volume": int(last_vol),
        "traded_value_inr": round(traded_val, 2),
    }

    strat_ver = cat_meta.version if cat_meta else CORE_STRATEGY_VERSIONS.get(strategy_name, "1.0.0")
    obs = {
        "exchange": ex,
        "symbol": sym,
        "timeframe": tf,
        "strategy_id": strategy_name,
        "strategy_name": strategy_name,
        "strategy_version": strat_ver,
        "market_regime": regime,
        "session_bucket": session_bucket,
        "indicators": cand["indicators"],
        "action": direction,
        "entry": entry,
        "stop_loss": sl,
        "targets": targets,
        "qty_shares": qty,
        "risk_inr": risk_checks["risk_amount_inr"],
        "data_timestamp": quality.source_timestamp,
        "data_provider": provider,
    }

    return StrategySetup(
        strategy_id=strategy_name,
        strategy_name=strategy_name,
        strategy_version=strat_ver,
        research_source=cat_meta.research_source if cat_meta else "DHANVIX Baseline Core",
        evidence_quality=cat_meta.evidence_quality if cat_meta else "PRACTITIONER_HYPOTHESIS_UNVERIFIED",
        session_bucket=session_bucket,
        lifecycle_status=cat_meta.initial_lifecycle_status if cat_meta else StrategyLifecycleStatus.BACKTESTING.value,
        exchange=ex,
        symbol=sym,
        timeframe=tf,
        direction=direction,
        entry_price=entry,
        entry_zone=cand.get("entry_zone"),
        stop_loss=sl,
        targets=targets,
        risk_reward=rr,
        confidence=int(round(cal_prob)) if cal_prob is not None else None,
        calibrated_probability=cal_prob,
        explanation=cand["reason"] + (f" ({short_note})" if short_note else ""),
        supporting_indicators=cand["indicators"],
        entry_conditions=cand["entry_conditions"],
        confirmation_conditions=cand.get("confirmation_conditions", []),
        exit_conditions=cand["exit_conditions"],
        invalidation_conditions=cand["invalidation_conditions"],
        liquidity_checks=liq_checks,
        market_regime=regime,
        data_timestamp=quality.source_timestamp,
        data_provider=provider,
        strategy_timestamp=strategy_ts,
        short_constraint_note=short_note,
        risk_checks=risk_checks,
        rl_observation=obs,
        manual_only=True,
        exit_variant=exit_var,
        initial_size_fraction=size_frac,
    )


def evaluate_all_core_strategies(
    df: Optional[pd.DataFrame],
    symbol: str,
    exchange: str = "NSE",
    timeframe: str = "5m",
    provider: str = "yfinance",
    now_dt: Optional[datetime.datetime] = None,
    is_market_open: Optional[bool] = None,
    capital_inr: float = 100_000.0,
    disabled_strategies: Optional[Set[str]] = None,
    scoreboard_by_strategy: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Evaluate all 3 verified strategies without mixing signals; select best valid setup or NO_TRADE."""
    setups: List[StrategySetup] = []
    for strat in CORE_STRATEGY_VERSIONS:
        sb = (scoreboard_by_strategy or {}).get(strat) or {}
        cal_wr = sb.get("eval_metrics", {}).get("win_rate_pct") if sb.get("eval_metrics") else sb.get("win_rate_pct")
        cal_trades = int(sb.get("eval_metrics", {}).get("trades", sb.get("trades", 0))) if sb else 0
        setups.append(
            evaluate_strategy_setup(
                df=df,
                symbol=symbol,
                strategy_name=strat,
                exchange=exchange,
                timeframe=timeframe,
                provider=provider,
                now_dt=now_dt,
                is_market_open=is_market_open,
                capital_inr=capital_inr,
                max_risk_pct=settings.trading.MAX_RISK_PER_TRADE_PCT,
                disabled_strategies=disabled_strategies,
                calibrated_win_rate_pct=cal_wr,
                validated_sample_size=cal_trades,
            )
        )

    valid_setups = [s for s in setups if s.direction in (StrategyDirection.LONG.value, StrategyDirection.SHORT.value)]
    # Final safety: never emit if valid setups oppose each other
    dirs = {s.direction for s in valid_setups}
    if len(dirs) > 1:
        selected = setups[0]
        selected.direction = StrategyDirection.NO_TRADE.value
        selected.entry_price = None
        selected.explanation = "Conflicting directional setups across core strategies; defaulting to NO_TRADE."
    elif valid_setups:
        # Priority: VWAP_EMA_PULLBACK -> ORB_MOMENTUM -> SUPERTREND_VOLUME
        selected = valid_setups[0]
    else:
        selected = setups[0]

    return {
        "selected_setup": selected,
        "all_evaluations": [s.to_dict() for s in setups],
    }


def generate_candidate_setups(
    df: Optional[pd.DataFrame],
    symbol: str,
    exchange: str = "NSE",
    timeframe: str = "5m",
    provider: str = "yfinance",
    now_dt: Optional[datetime.datetime] = None,
    is_market_open: Optional[bool] = None,
    capital_inr: float = 100_000.0,
    disabled_strategies: Optional[Set[str]] = None,
    scoreboard_by_strategy: Optional[Dict[str, Dict[str, Any]]] = None,
    strategy_ids: Optional[Tuple[str, ...]] = None,
    index_df: Optional[pd.DataFrame] = None,
    market_profile: Optional[Dict[str, Any]] = None,
    order_book: Optional[Dict[str, Any]] = None,
    orb_trend_filter: bool = True,
    consecutive_losses: int = 0,
    cooldown_losses_limit: Optional[int] = None,
    open_positions: int = 0,
    max_simultaneous_positions: Optional[int] = None,
    precomputed_indicators: Optional[Dict[str, Any]] = None,
    include_evaluations_dict: bool = True,
) -> Dict[str, Any]:
    """
    Generate structured deterministic candidate setups across the prioritized strategy catalogue
    for downstream evaluation by the RL Selector & Risk Controls.
    Preserves competing directional setups without mutating hard risk limits.
    """
    ids = strategy_ids or IMPLEMENTED_STRATEGY_IDS
    ref_dt = now_dt or datetime.datetime.now(IST)
    ex = str(exchange or "NSE").upper().strip()
    sym = str(symbol or "").upper().strip()
    tf = str(timeframe or "5m").lower().strip()
    pre_quality = assess_dataframe_quality(
        df, symbol=sym, exchange=ex, timeframe=tf, provider=provider, now_dt=ref_dt, is_market_open=is_market_open,
    )
    pre_ind = precomputed_indicators
    if (
        pre_ind is None
        and df is not None
        and len(df) >= 30
        and pre_quality.validation_status == "OK"
        and pre_quality.freshness not in (FreshnessStatus.MISSING.value, FreshnessStatus.INVALID.value, FreshnessStatus.STALE.value)
    ):
        close_s = df["Close"].astype(float)
        vol_s = df["Volume"].astype(float)
        st_l, st_d = _supertrend(df, 10, 3.0)
        pre_ind = {
            "vwap": _session_vwap(df),
            "ema5": _ema(close_s, 5),
            "ema9": _ema(close_s, 9),
            "ema21": _ema(close_s, 21),
            "rsi": _rsi(close_s, 14),
            "atr": _atr(df, 14),
            "st_line": st_l,
            "st_dir": st_d,
            "avg_vol": vol_s.rolling(20, min_periods=1).mean().replace(0.0, 1.0),
        }
    all_setups: List[StrategySetup] = []
    for sid in ids:
        sb = (scoreboard_by_strategy or {}).get(sid) or {}
        cal_wr = sb.get("eval_metrics", {}).get("win_rate_pct") if sb.get("eval_metrics") else sb.get("win_rate_pct")
        cal_trades = int(sb.get("eval_metrics", {}).get("trades", sb.get("trades", 0))) if sb else 0
        all_setups.append(
            evaluate_strategy_setup(
                df=df,
                symbol=symbol,
                strategy_name=sid,
                exchange=exchange,
                timeframe=timeframe,
                provider=provider,
                now_dt=ref_dt,
                is_market_open=is_market_open,
                capital_inr=capital_inr,
                max_risk_pct=settings.trading.MAX_RISK_PER_TRADE_PCT,
                disabled_strategies=disabled_strategies,
                calibrated_win_rate_pct=cal_wr,
                validated_sample_size=cal_trades,
                index_df=index_df,
                market_profile=market_profile,
                order_book=order_book,
                orb_trend_filter=orb_trend_filter,
                consecutive_losses=consecutive_losses,
                cooldown_losses_limit=cooldown_losses_limit,
                open_positions=open_positions,
                max_simultaneous_positions=max_simultaneous_positions,
                check_conflicts=False,
                precomputed_indicators=pre_ind,
                precomputed_quality=pre_quality,
            )
        )

    long_cands = [s for s in all_setups if s.direction == StrategyDirection.LONG.value and s.risk_checks.get("approved")]
    short_cands = [s for s in all_setups if s.direction == StrategyDirection.SHORT.value and s.risk_checks.get("approved")]
    # Rank candidates objectively by (R:R, calibrated_probability or 0) without inventing fake scores
    long_cands.sort(key=lambda s: (float(s.risk_reward or 0.0), float(s.calibrated_probability or 0.0)), reverse=True)
    short_cands.sort(key=lambda s: (float(s.risk_reward or 0.0), float(s.calibrated_probability or 0.0)), reverse=True)

    return {
        "long_candidates": long_cands,
        "short_candidates": short_cands,
        "all_candidates": long_cands + short_cands,
        "all_evaluations": [s.to_dict() for s in all_setups] if include_evaluations_dict else [],
        "counts": {
            "total_evaluated": len(all_setups),
            "long_eligible": len(long_cands),
            "short_eligible": len(short_cands),
            "data_unavailable": sum(1 for s in all_setups if s.lifecycle_status == StrategyLifecycleStatus.DATA_UNAVAILABLE.value),
        },
    }
