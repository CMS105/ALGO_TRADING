"""
core/predictions/features.py — Leakage-Free Multi-Timeframe Feature Engineering
& Measurable Market Regime Classifier for DHANVIX Predictive Chart Engine.

Every feature at bar index `t` uses strictly `df.iloc[:t+1]` information (zero future leakage).
Missing optional market context fields (delivery volume, India VIX, breadth) are recorded explicitly.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


FEATURE_SCHEMA_VERSION = "1.1.0"

SUPPORTED_TIMEFRAMES: Dict[str, Dict[str, Any]] = {
    "5m": {"interval": "5m", "period": "30d", "step_minutes": 5, "default_horizon": 8, "move_thresh_pct": 0.25},
    "15m": {"interval": "15m", "period": "60d", "step_minutes": 15, "default_horizon": 8, "move_thresh_pct": 0.40},
    "30m": {"interval": "30m", "period": "60d", "step_minutes": 30, "default_horizon": 8, "move_thresh_pct": 0.55},
    "1h": {"interval": "1h", "period": "180d", "step_minutes": 60, "default_horizon": 8, "move_thresh_pct": 0.80},
    "4h": {"interval": "1h", "period": "365d", "step_minutes": 240, "default_horizon": 6, "move_thresh_pct": 1.35},
    "1d": {"interval": "1d", "period": "2y", "step_minutes": 1440, "default_horizon": 5, "move_thresh_pct": 1.75},
    "1wk": {"interval": "1wk", "period": "5y", "step_minutes": 10080, "default_horizon": 4, "move_thresh_pct": 3.00},
}

FEATURE_NAMES: List[str] = [
    "ret_1",
    "ret_3",
    "ret_6",
    "ret_12",
    "candle_body_ratio",
    "upper_wick_ratio",
    "lower_wick_ratio",
    "gap_pct",
    "rolling_vol_10",
    "rolling_vol_20",
    "ema9_dist_atr",
    "ema20_dist_atr",
    "ema50_dist_atr",
    "ema100_dist_atr",
    "ema200_dist_atr",
    "rsi_norm",
    "macd_hist_atr",
    "vwap_dist_atr",
    "atr_pct",
    "bb_width_pct",
    "bb_pct_b",
    "rel_volume",
    "vol_ema_ratio",
    "vol_expansion",
    "swing_pos_20",
    "resistance_dist_atr",
    "support_dist_atr",
    "causal_bos_dir",
    "fvg_imbalance_atr",
    "nifty_trend_norm",
    "sector_rs_norm",
    "regime_score",
    "mean_rev_z20",
    "ema9_20_slope_atr",
    "efficiency_ratio_10",
    "rsi_slope_3",
]


def normalize_timeframe(tf: Optional[str]) -> str:
    raw = str(tf or "15m").strip().lower()
    aliases = {"5min": "5m", "15min": "15m", "30min": "30m", "60m": "1h", "1hour": "1h", "4hour": "4h", "daily": "1d", "d": "1d", "weekly": "1wk", "1w": "1wk", "w": "1wk"}
    clean = aliases.get(raw, raw)
    if clean not in SUPPORTED_TIMEFRAMES:
        raise ValueError(f"Unsupported forecast timeframe '{tf}'. Allowed: {', '.join(SUPPORTED_TIMEFRAMES.keys())}")
    return clean


def resample_1h_to_4h(df_1h: pd.DataFrame) -> pd.DataFrame:
    """Deterministically aggregate 1h OHLCV candles into completed 4h bars without synthetic prices."""
    if df_1h is None or df_1h.empty:
        return pd.DataFrame()
    df = df_1h.copy()
    if not isinstance(df.index, pd.DatetimeIndex):
        return pd.DataFrame()
    agg = df.resample("4h", origin="start_day").agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    ).dropna(subset=["Open", "High", "Low", "Close"])
    return agg[(agg["High"] >= agg["Low"]) & (agg["Close"] > 0)]


def classify_detailed_market_regime(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Classify market regime using purely causal, measurable technical state:
      STRONG_BULLISH, WEAK_BULLISH, SIDEWAYS, WEAK_BEARISH, STRONG_BEARISH,
      HIGH_VOLATILITY, LOW_VOLATILITY.
    """
    if df is None or len(df) < 25:
        return {
            "regime": "SIDEWAYS",
            "regime_score": 0.0,
            "volatility_state": "UNKNOWN",
            "metrics": {},
            "note": "Insufficient bars (<25) for full regime classification.",
        }

    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    ema9 = close.ewm(span=9, adjust=False).mean()
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()

    ret = close.pct_change().dropna()
    cur_vol = float(ret.tail(20).std()) if len(ret) >= 5 else 0.0
    base_vol = float(ret.tail(100).std()) if len(ret) >= 20 else max(1e-4, cur_vol)
    vol_ratio = cur_vol / max(1e-4, base_vol)

    tr = pd.concat([(high - low), (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1).max(axis=1)
    atr14 = float(tr.rolling(14, min_periods=1).mean().iloc[-1])
    atr_pct = (atr14 / max(1e-6, float(close.iloc[-1]))) * 100.0
    slope20_pct = float((ema20.iloc[-1] - ema20.iloc[max(0, len(ema20) - 6)]) / max(1e-6, ema20.iloc[max(0, len(ema20) - 6)]) * 100.0)

    e9, e20, e50, ltp = float(ema9.iloc[-1]), float(ema20.iloc[-1]), float(ema50.iloc[-1]), float(close.iloc[-1])
    align = 0
    if ltp > e9 > e20 > e50:
        align = 2
    elif ltp > e20 and e20 >= e50:
        align = 1
    elif ltp < e9 < e20 < e50:
        align = -2
    elif ltp < e20 and e20 <= e50:
        align = -1

    if vol_ratio >= 1.65 or atr_pct >= 2.6:
        regime = "HIGH_VOLATILITY"
        vol_state = "HIGH"
    elif vol_ratio <= 0.55 and abs(align) <= 1:
        regime = "LOW_VOLATILITY"
        vol_state = "LOW"
    elif align >= 2 and slope20_pct >= 0.18:
        regime = "STRONG_BULLISH"
        vol_state = "NORMAL"
    elif align >= 1:
        regime = "WEAK_BULLISH"
        vol_state = "NORMAL"
    elif align <= -2 and slope20_pct <= -0.18:
        regime = "STRONG_BEARISH"
        vol_state = "NORMAL"
    elif align <= -1:
        regime = "WEAK_BEARISH"
        vol_state = "NORMAL"
    else:
        regime = "SIDEWAYS"
        vol_state = "NORMAL"

    score_map = {
        "STRONG_BULLISH": 1.0,
        "WEAK_BULLISH": 0.45,
        "SIDEWAYS": 0.0,
        "WEAK_BEARISH": -0.45,
        "STRONG_BEARISH": -1.0,
        "HIGH_VOLATILITY": float(np.sign(align) * 0.25),
        "LOW_VOLATILITY": float(np.sign(align) * 0.15),
    }
    return {
        "regime": regime,
        "regime_score": score_map.get(regime, 0.0),
        "volatility_state": vol_state,
        "metrics": {
            "ema_alignment_tier": align,
            "ema20_slope_pct": round(slope20_pct, 3),
            "atr_pct": round(atr_pct, 3),
            "volatility_ratio": round(vol_ratio, 3),
        },
    }


def build_forecast_feature_frame(
    df: pd.DataFrame,
    market_context: Optional[Dict[str, Any]] = None,
) -> Tuple[pd.DataFrame, List[str]]:
    """
    Build strictly causal feature matrix indexed identically to `df`.
    Returns `(features_df, missing_features)`.
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=FEATURE_NAMES), list(FEATURE_NAMES)

    ctx = market_context or {}
    missing_features: List[str] = []
    if not ctx.get("delivery_volume_available"):
        missing_features.append("delivery_volume")
    if ctx.get("india_vix") is None:
        missing_features.append("india_vix")
    if ctx.get("market_breadth") is None:
        missing_features.append("market_breadth")

    o = df["Open"].astype(float)
    h = df["High"].astype(float)
    l = df["Low"].astype(float)
    c = df["Close"].astype(float)
    v = df["Volume"].astype(float).clip(lower=0.0)

    prev_c = c.shift(1).fillna(c)
    tr = pd.concat([(h - l), (h - prev_c).abs(), (l - prev_c).abs()], axis=1).max(axis=1)
    atr14 = tr.rolling(14, min_periods=1).mean().replace(0.0, np.nan).ffill().fillna(c * 0.01).replace(0.0, 1.0)
    span = (h - l).replace(0.0, np.nan).fillna(atr14)

    ret_1 = c.pct_change(1).fillna(0.0)
    ret_3 = c.pct_change(3).fillna(0.0)
    ret_6 = c.pct_change(6).fillna(0.0)
    ret_12 = c.pct_change(12).fillna(0.0)

    candle_body_ratio = ((c - o) / span).clip(-1.0, 1.0)
    upper_wick_ratio = ((h - np.maximum(o, c)) / span).clip(0.0, 1.0)
    lower_wick_ratio = ((np.minimum(o, c) - l) / span).clip(0.0, 1.0)
    gap_pct = ((o - prev_c) / prev_c.replace(0.0, np.nan)).fillna(0.0).clip(-0.15, 0.15)

    vol_10 = ret_1.rolling(10, min_periods=2).std().fillna(0.0)
    vol_20 = ret_1.rolling(20, min_periods=2).std().fillna(vol_10)

    ema9 = c.ewm(span=9, adjust=False).mean()
    ema20 = c.ewm(span=20, adjust=False).mean()
    ema50 = c.ewm(span=50, adjust=False).mean()
    ema100 = c.ewm(span=100, adjust=False).mean()
    ema200 = c.ewm(span=200, adjust=False).mean()

    delta = c.diff()
    gain = delta.clip(lower=0.0).rolling(14, min_periods=1).mean()
    loss = (-delta.clip(upper=0.0)).rolling(14, min_periods=1).mean()
    rsi14 = (100.0 - (100.0 / (1.0 + (gain / loss.replace(0.0, np.nan))))).fillna(50.0)

    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    macd_sig = macd.ewm(span=9, adjust=False).mean()
    macd_hist = macd - macd_sig

    vwap = ((h + l + c) / 3.0 * v).rolling(40, min_periods=1).sum() / v.rolling(40, min_periods=1).sum().replace(0.0, np.nan)
    vwap = vwap.fillna(c)

    bb_mid = c.rolling(20, min_periods=1).mean()
    bb_std = c.rolling(20, min_periods=1).std().fillna(0.0)
    bb_up = bb_mid + 2.0 * bb_std
    bb_lo = bb_mid - 2.0 * bb_std
    bb_width_pct = ((bb_up - bb_lo) / bb_mid.replace(0.0, np.nan)).fillna(0.0)
    bb_pct_b = ((c - bb_lo) / (bb_up - bb_lo).replace(0.0, np.nan)).fillna(0.5).clip(-0.5, 1.5)

    vol_ma20 = v.rolling(20, min_periods=1).mean().replace(0.0, np.nan).fillna(1.0)
    vol_ema5 = v.ewm(span=5, adjust=False).mean()
    rel_volume = (v / vol_ma20).clip(0.0, 8.0)
    vol_ema_ratio = (vol_ema5 / vol_ma20).clip(0.0, 5.0)
    vol_expansion = (rel_volume > 1.4).astype(float)

    # Strictly causal 20-bar high/low (includes current bar `t`, never `t+1`)
    roll_hi20 = h.rolling(20, min_periods=1).max()
    roll_lo20 = l.rolling(20, min_periods=1).min()
    rng20 = (roll_hi20 - roll_lo20).replace(0.0, np.nan).fillna(atr14)
    swing_pos_20 = ((c - roll_lo20) / rng20).clip(0.0, 1.0)
    res_dist_atr = ((roll_hi20 - c) / atr14).clip(-3.0, 6.0)
    sup_dist_atr = ((c - roll_lo20) / atr14).clip(-3.0, 6.0)

    # Causal BOS proxy: Close breaks above prior 10-bar max High vs below prior 10-bar min Low
    prior_hi10 = h.shift(1).rolling(10, min_periods=1).max().fillna(h)
    prior_lo10 = l.shift(1).rolling(10, min_periods=1).min().fillna(l)
    causal_bos = np.where(c > prior_hi10, 1.0, np.where(c < prior_lo10, -1.0, 0.0))

    # Causal FVG imbalance at bar `t`: gap between `l[t]` and `h[t-2]` (bullish) or `l[t-2]` and `h[t]` (bearish)
    bull_fvg = np.maximum(0.0, l - h.shift(2).fillna(h))
    bear_fvg = np.maximum(0.0, l.shift(2).fillna(l) - h)
    fvg_imbalance_atr = ((bull_fvg - bear_fvg) / atr14).clip(-3.0, 3.0)

    if len(c) < 100:
        missing_features.append("ema100_warmup")
    if len(c) < 200:
        missing_features.append("ema200_warmup")

    nifty_score = float(ctx.get("nifty_trend_norm") or 0.0)
    if ctx.get("nifty_trend_norm") is None:
        missing_features.append("nifty_trend")
    sector_rs = float(ctx.get("sector_rs_norm") or 0.0)
    if ctx.get("sector_rs_norm") is None:
        missing_features.append("sector_relative_strength")

    # Causal trend-slope & mean-reversion diagnostics
    slope20 = ((ema20 - ema20.shift(5).fillna(ema20)) / atr14).clip(-3.0, 3.0)
    regime_series = np.where((c > ema20) & (ema20 > ema50) & (slope20 > 0.2), 1.0,
                    np.where((c < ema20) & (ema20 < ema50) & (slope20 < -0.2), -1.0,
                    np.where(c > ema20, 0.4, np.where(c < ema20, -0.4, 0.0))))
    mean_rev_z20 = ((c - bb_mid) / np.maximum(bb_std.replace(0.0, np.nan).fillna(atr14 * 0.5), atr14 * 0.5)).clip(-4.0, 4.0)
    ema_spread = ema9 - ema20
    ema9_20_slope_atr = ((ema_spread - ema_spread.shift(3).fillna(ema_spread)) / atr14).clip(-3.0, 3.0)
    abs_chg_10 = (c - c.shift(10).fillna(c)).abs()
    path_10 = c.diff().abs().rolling(10, min_periods=1).sum().replace(0.0, np.nan).fillna(atr14)
    efficiency_ratio_10 = (abs_chg_10 / path_10).clip(0.0, 1.0)
    rsi_slope_3 = ((rsi14 - rsi14.shift(3).fillna(rsi14)) / 20.0).clip(-2.0, 2.0)

    feat = pd.DataFrame(
        {
            "ret_1": ret_1.clip(-0.15, 0.15),
            "ret_3": ret_3.clip(-0.25, 0.25),
            "ret_6": ret_6.clip(-0.35, 0.35),
            "ret_12": ret_12.clip(-0.45, 0.45),
            "candle_body_ratio": candle_body_ratio,
            "upper_wick_ratio": upper_wick_ratio,
            "lower_wick_ratio": lower_wick_ratio,
            "gap_pct": gap_pct,
            "rolling_vol_10": vol_10.clip(0.0, 0.15),
            "rolling_vol_20": vol_20.clip(0.0, 0.15),
            "ema9_dist_atr": ((c - ema9) / atr14).clip(-6.0, 6.0),
            "ema20_dist_atr": ((c - ema20) / atr14).clip(-6.0, 6.0),
            "ema50_dist_atr": ((c - ema50) / atr14).clip(-8.0, 8.0),
            "ema100_dist_atr": ((c - ema100) / atr14).clip(-10.0, 10.0),
            "ema200_dist_atr": ((c - ema200) / atr14).clip(-12.0, 12.0),
            "rsi_norm": ((rsi14 - 50.0) / 25.0).clip(-2.0, 2.0),
            "macd_hist_atr": (macd_hist / atr14).clip(-4.0, 4.0),
            "vwap_dist_atr": ((c - vwap) / atr14).clip(-6.0, 6.0),
            "atr_pct": (atr14 / c.replace(0.0, np.nan)).fillna(0.01).clip(0.0, 0.15),
            "bb_width_pct": bb_width_pct.clip(0.0, 0.35),
            "bb_pct_b": bb_pct_b,
            "rel_volume": rel_volume,
            "vol_ema_ratio": vol_ema_ratio,
            "vol_expansion": vol_expansion,
            "swing_pos_20": swing_pos_20,
            "resistance_dist_atr": res_dist_atr,
            "support_dist_atr": sup_dist_atr,
            "causal_bos_dir": causal_bos,
            "fvg_imbalance_atr": fvg_imbalance_atr,
            "nifty_trend_norm": np.full(len(df), nifty_score, dtype=float),
            "sector_rs_norm": np.full(len(df), sector_rs, dtype=float),
            "regime_score": regime_series,
            "mean_rev_z20": mean_rev_z20,
            "ema9_20_slope_atr": ema9_20_slope_atr,
            "efficiency_ratio_10": efficiency_ratio_10,
            "rsi_slope_3": rsi_slope_3,
        },
        index=df.index,
    )
    feat = feat.replace([np.inf, -np.inf], np.nan).fillna(0.0)
    return feat, missing_features
