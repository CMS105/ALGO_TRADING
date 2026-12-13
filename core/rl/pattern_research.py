"""
core/rl/pattern_research.py — Pattern Discovery & Strategy Research Engine.

Discovers candidate candlestick, chart-structure, SMC, and indicator-regime
combinations from historical OHLCV bars, evaluates them with India equity
cost/slippage friction and chronological OOS splits, and records findings
strictly as research candidates (never auto-promoted to live trading).
"""

from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from agents.risk_agent import compute_nse_cash_intraday_charges
from core.storage import IST, now_ist_str


def detect_candlestick_patterns(df: pd.DataFrame) -> List[Dict[str, Any]]:
    """Detect classic Japanese candlestick patterns on the latest completed bars."""
    if df is None or len(df) < 5:
        return []
    o = df["Open"].astype(float).values
    h = df["High"].astype(float).values
    l = df["Low"].astype(float).values
    c = df["Close"].astype(float).values

    found: List[Dict[str, Any]] = []
    body = abs(c[-1] - o[-1])
    rng = max(1e-6, h[-1] - l[-1])
    upper_wick = h[-1] - max(o[-1], c[-1])
    lower_wick = min(o[-1], c[-1]) - l[-1]

    # Doji
    if body <= 0.12 * rng:
        found.append({"pattern": "DOJI", "bias": "NEUTRAL", "strength": 55})

    # Hammer / Shooting Star
    if lower_wick >= 2.0 * max(1e-6, body) and upper_wick <= 0.35 * rng and c[-1] >= o[-1]:
        found.append({"pattern": "HAMMER", "bias": "LONG", "strength": 68})
    if upper_wick >= 2.0 * max(1e-6, body) and lower_wick <= 0.35 * rng and c[-1] <= o[-1]:
        found.append({"pattern": "SHOOTING_STAR", "bias": "SHORT", "strength": 68})

    # Bullish / Bearish Engulfing
    if c[-2] < o[-2] and c[-1] > o[-1] and c[-1] >= o[-2] and o[-1] <= c[-2]:
        found.append({"pattern": "BULLISH_ENGULFING", "bias": "LONG", "strength": 76})
    if c[-2] > o[-2] and c[-1] < o[-1] and o[-1] >= c[-2] and c[-1] <= o[-2]:
        found.append({"pattern": "BEARISH_ENGULFING", "bias": "SHORT", "strength": 76})

    # Piercing Pattern & Dark Cloud Cover
    mid_prev = (o[-2] + c[-2]) * 0.5
    if c[-2] < o[-2] and c[-1] > o[-1] and o[-1] < l[-2] and c[-1] > mid_prev and c[-1] < o[-2]:
        found.append({"pattern": "PIERCING_PATTERN", "bias": "LONG", "strength": 70})
    if c[-2] > o[-2] and c[-1] < o[-1] and o[-1] > h[-2] and c[-1] < mid_prev and c[-1] > o[-2]:
        found.append({"pattern": "DARK_CLOUD_COVER", "bias": "SHORT", "strength": 70})

    # Morning Star & Evening Star (3-bar)
    b0 = abs(c[-3] - o[-3])
    b1 = abs(c[-2] - o[-2])
    b2 = abs(c[-1] - o[-1])
    if c[-3] < o[-3] and b1 < 0.45 * max(1e-6, b0) and c[-1] > o[-1] and c[-1] > (o[-3] + c[-3]) * 0.5 and b2 > 0.5 * b0:
        found.append({"pattern": "MORNING_STAR", "bias": "LONG", "strength": 78})
    if c[-3] > o[-3] and b1 < 0.45 * max(1e-6, b0) and c[-1] < o[-1] and c[-1] < (o[-3] + c[-3]) * 0.5 and b2 > 0.5 * b0:
        found.append({"pattern": "EVENING_STAR", "bias": "SHORT", "strength": 78})

    # Three White Soldiers & Three Black Crows
    if all(c[i] > o[i] for i in (-3, -2, -1)) and c[-1] > c[-2] > c[-3]:
        found.append({"pattern": "THREE_WHITE_SOLDIERS", "bias": "LONG", "strength": 75})
    if all(c[i] < o[i] for i in (-3, -2, -1)) and c[-1] < c[-2] < c[-3]:
        found.append({"pattern": "THREE_BLACK_CROWS", "bias": "SHORT", "strength": 75})

    return found


def classify_market_regime(df: pd.DataFrame) -> str:
    """Classify market condition: STRONG_UPTREND, STRONG_DOWNTREND, HIGH_VOLATILITY, LOW_VOLATILITY, SIDEWAYS."""
    if df is None or len(df) < 30:
        return "UNKNOWN"
    close = df["Close"].astype(float)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    ret = close.pct_change().dropna()
    vol_pct = float(ret.tail(20).std() * 100.0) if len(ret) >= 5 else 0.0
    slope = float((ema20.iloc[-1] - ema20.iloc[-6]) / max(1e-6, ema20.iloc[-6]) * 100.0)
    if vol_pct >= 1.25:
        return "HIGH_VOLATILITY"
    if ema20.iloc[-1] > ema50.iloc[-1] and slope > 0.20:
        return "STRONG_UPTREND"
    if ema20.iloc[-1] < ema50.iloc[-1] and slope < -0.20:
        return "STRONG_DOWNTREND"
    if vol_pct <= 0.25:
        return "LOW_VOLATILITY"
    return "SIDEWAYS"


def evaluate_discovered_strategy(
    df: pd.DataFrame,
    strategy_name: str = "CANDLE_EMA_CONFLUENCE_V1",
    timeframe: str = "15m",
) -> Dict[str, Any]:
    """
    Evaluate a discovered pattern + EMA/RSI strategy with chronological train/OOS split
    and India equity transaction-cost adjustment. Never assumes profitability.
    """
    if df is None or len(df) < 80:
        return {"ok": False, "reason": "Insufficient bars (< 80) for OOS strategy evaluation."}

    close = df["Close"].astype(float)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    split = int(len(df) * 0.70)

    def _sim(start: int, end: int) -> Dict[str, Any]:
        pnls: List[float] = []
        r_mults: List[float] = []
        eq = 100000.0
        peak = eq
        max_dd = 0.0
        for i in range(max(25, start), end - 4):
            sub = df.iloc[: i + 1]
            pats = detect_candlestick_patterns(sub)
            bull = any(p["bias"] == "LONG" for p in pats) and ema20.iloc[i] > ema50.iloc[i]
            bear = any(p["bias"] == "SHORT" for p in pats) and ema20.iloc[i] < ema50.iloc[i]
            if not (bull or bear):
                continue
            entry = float(close.iloc[i])
            exit_px = float(close.iloc[i + 3])
            risk_unit = max(0.5, entry * 0.008)
            qty = max(1, int(25000.0 / max(1.0, entry)))
            gross = (exit_px - entry) * qty if bull else (entry - exit_px) * qty
            cost = compute_nse_cash_intraday_charges(entry, exit_px, qty)["total"]
            net = gross - cost
            r_val = net / max(1.0, risk_unit * qty)
            pnls.append(net)
            r_mults.append(r_val)
            eq += net
            peak = max(peak, eq)
            max_dd = max(max_dd, ((peak - eq) / max(1.0, peak)) * 100.0)

        n = len(pnls)
        wins = sum(1 for x in pnls if x > 0)
        gross_win = sum(x for x in pnls if x > 0)
        gross_loss = abs(sum(x for x in pnls if x < 0))
        pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (2.0 if gross_win > 0 else 0.0)
        return {
            "sample_size": n,
            "win_rate_pct": round((wins / n) * 100.0, 2) if n else 0.0,
            "expectancy_r": round(float(np.mean(r_mults)), 3) if r_mults else 0.0,
            "profit_factor": pf,
            "max_drawdown_pct": round(max_dd, 2),
            "net_pnl_inr": round(sum(pnls), 2),
        }

    in_sample = _sim(25, split)
    oos = _sim(split, len(df))
    approved_for_research = oos["sample_size"] >= 5 and oos["expectancy_r"] > 0 and oos["profit_factor"] >= 1.15
    return {
        "ok": True,
        "strategy_name": strategy_name,
        "version": "1.0",
        "timeframe": timeframe,
        "market_regime": classify_market_regime(df),
        "supporting_indicators": ["EMA20", "EMA50", "CandlestickPatterns"],
        "in_sample": in_sample,
        "out_of_sample": oos,
        "research_status": "CANDIDATE_VALIDATED" if approved_for_research else "RESEARCH_ONLY_REJECTED",
        "auto_promote_live": False,
        "evaluated_ist": now_ist_str(),
    }
