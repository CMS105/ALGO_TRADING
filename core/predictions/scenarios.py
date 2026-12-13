"""
core/predictions/scenarios.py — Conditional Price Scenario Engine (Bullish / Base / Bearish),
Predictive SMC Overlay (distinct from confirmed historical zones), and Multi-Stage
Chart Pattern Forecasting (Confirmed vs In-Formation vs Potential Scenario).
"""

from __future__ import annotations

from typing import Any, Dict, List

import numpy as np
import pandas as pd


def build_price_scenarios(
    df: pd.DataFrame,
    forecast_result: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Build volatility- and quantile-anchored BULLISH, BASE, and BEARISH scenarios."""
    candles = forecast_result.get("candles") or []
    ltp = float(forecast_result.get("starting_price") or (df["Close"].iloc[-1] if df is not None and not df.empty else 0.0))
    if not candles or ltp <= 0:
        return []

    h_arr = df["High"].astype(float).tail(30)
    l_arr = df["Low"].astype(float).tail(30)
    sup = round(float(l_arr.min()), 2)
    res = round(float(h_arr.max()), 2)
    atr = round(float((h_arr - l_arr).tail(14).mean()), 2)

    p_bull = float(forecast_result.get("prob_bullish") or 0.33)
    p_bear = float(forecast_result.get("prob_bearish") or 0.33)
    p_side = float(forecast_result.get("prob_sideways") or 0.34)
    regime = str((forecast_result.get("regime_info") or {}).get("regime") or "SIDEWAYS")
    calibrated = bool(forecast_result.get("interval_calibrated"))

    bull_path = [
        {"step": c["step_index"], "ts": c["predicted_timestamp"], "price": round((c["predicted_close"] + c["quantile_80_upper"]) * 0.5, 2)}
        for c in candles
    ]
    base_path = [
        {"step": c["step_index"], "ts": c["predicted_timestamp"], "price": c["predicted_close"]}
        for c in candles
    ]
    bear_path = [
        {"step": c["step_index"], "ts": c["predicted_timestamp"], "price": round((c["predicted_close"] + c["quantile_80_lower"]) * 0.5, 2)}
        for c in candles
    ]

    bull_end = bull_path[-1]["price"]
    base_end = base_path[-1]["price"]
    bear_end = bear_path[-1]["price"]
    last_q50_lo, last_q50_hi = candles[-1]["quantile_50_lower"], candles[-1]["quantile_50_upper"]
    last_q80_lo, last_q80_hi = candles[-1]["quantile_80_lower"], candles[-1]["quantile_80_upper"]

    return [
        {
            "scenario_type": "BULLISH",
            "expected_return": round((bull_end - ltp) / max(1e-6, ltp), 5),
            "expected_price_range": f"₹{ltp:.2f} -> ₹{bull_end:.2f} (80% upper ₹{last_q80_hi:.2f})",
            "calibrated_probability": round(p_bull, 4),
            "is_calibrated": calibrated,
            "path": bull_path,
            "supporting_conditions": [
                f"Hold above support ₹{sup:.2f} and reclaim resistance breakout ₹{res:.2f}.",
                f"Positive follow-through in upper quantile band while ATR stays near ₹{atr:.2f}.",
                f"Regime context: {regime}.",
            ],
            "invalidation_conditions": [
                f"Confirmed close below ₹{round(max(0.05, ltp - atr * 1.1), 2):.2f} or loss of swing support ₹{sup:.2f}."
            ],
        },
        {
            "scenario_type": "BASE",
            "expected_return": round((base_end - ltp) / max(1e-6, ltp), 5),
            "expected_price_range": f"₹{last_q50_lo:.2f} – ₹{last_q50_hi:.2f} (median ₹{base_end:.2f})",
            "calibrated_probability": round(p_side, 4),
            "is_calibrated": calibrated,
            "path": base_path,
            "supporting_conditions": [
                f"Normal oscillation bounded within support ₹{sup:.2f} and resistance ₹{res:.2f}.",
                f"Expected multi-step median trajectory calibrated from quantile distribution.",
            ],
            "invalidation_conditions": [
                f"Range expansion beyond ₹{last_q80_hi:.2f} upside or ₹{last_q80_lo:.2f} downside."
            ],
        },
        {
            "scenario_type": "BEARISH",
            "expected_return": round((bear_end - ltp) / max(1e-6, ltp), 5),
            "expected_price_range": f"₹{ltp:.2f} -> ₹{bear_end:.2f} (80% lower ₹{last_q80_lo:.2f})",
            "calibrated_probability": round(p_bear, 4),
            "is_calibrated": calibrated,
            "path": bear_path,
            "supporting_conditions": [
                f"Breakdown below support ₹{sup:.2f} accompanied by expanding downside range.",
                f"Failure to clear overhead supply near ₹{res:.2f}.",
            ],
            "invalidation_conditions": [
                f"Confirmed close above ₹{round(ltp + atr * 1.1, 2):.2f} or breakout above ₹{res:.2f}."
            ],
        },
    ]


def build_predictive_smc_events(
    df: pd.DataFrame,
    observed_zones: List[Dict[str, Any]],
    forecast_candles: List[Dict[str, Any]],
    calibrated_probs: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Identify potential future SMC interactions ONLY as forward hypotheses distinct from
    observed historical zones.
    """
    if df is None or df.empty or not forecast_candles:
        return []

    ltp = float(df["Close"].iloc[-1])
    h20 = float(df["High"].astype(float).tail(20).max())
    l20 = float(df["Low"].astype(float).tail(20).min())
    q80_hi = max(float(c["quantile_80_upper"]) for c in forecast_candles)
    q80_lo = min(float(c["quantile_80_lower"]) for c in forecast_candles)
    end_close = float(forecast_candles[-1]["predicted_close"])
    horizon_lbl = f"{len(forecast_candles)} bars (-> {forecast_candles[-1]['predicted_timestamp']})"
    calibrated = bool(calibrated_probs.get("interval_calibrated"))
    p_bull = round(float(calibrated_probs.get("prob_bullish") or 0.33), 4)
    p_bear = round(float(calibrated_probs.get("prob_bearish") or 0.33), 4)

    events: List[Dict[str, Any]] = []

    # 1. Existing OB / FVG interactions within the 80% forecast cone
    for z in observed_zones[:10]:
        kind = str(z.get("kind") or "").upper()
        z_lo = float(z.get("low") or 0.0)
        z_hi = float(z.get("high") or z_lo)
        z_dir = str(z.get("direction") or "NEUTRAL").upper()
        if z_lo <= 0:
            continue
        overlaps_cone = not (z_hi < q80_lo or z_lo > q80_hi)
        if not overlaps_cone:
            continue

        if "OB" in kind or "BREAKER" in kind:
            ev_type = "POTENTIAL_ORDER_BLOCK_RETEST"
            inval = f"Clean candle close {'below' if z_dir == 'BULLISH' else 'above'} ₹{(z_lo if z_dir == 'BULLISH' else z_hi):.2f}."
        elif "FVG" in kind:
            ev_type = "POTENTIAL_FVG_FILL"
            inval = f"Price accelerates away from ₹{z_lo:.2f}–₹{z_hi:.2f} without re-entering gap."
        elif "SWEEP" in kind or "LIQ" in kind:
            ev_type = "POTENTIAL_LIQUIDITY_CLUSTER_INTERACTION"
            inval = f"Acceptance beyond swept liquidity ₹{z_hi:.2f}."
        else:
            continue

        events.append({
            "event_type": ev_type,
            "classification": "FORECAST_HYPOTHESIS",
            "direction": z_dir,
            "price_zone": f"₹{z_lo:.2f} – ₹{z_hi:.2f}",
            "zone_low": round(z_lo, 2),
            "zone_high": round(z_hi, 2),
            "horizon": horizon_lbl,
            "supporting_evidence": f"Observed historical {z.get('label') or kind} lies inside the forecast 80% uncertainty cone (₹{q80_lo:.2f}–₹{q80_hi:.2f}).",
            "scenario_probability": (p_bull if z_dir == "BULLISH" else p_bear) if calibrated else None,
            "probability_status": "CALIBRATED" if calibrated else "EXPERIMENTAL_UNVALIDATED",
            "invalidation": inval,
        })

    # 2. Potential BOS / Liquidity Sweep at trailing 20-bar range extremes
    if q80_hi >= h20:
        events.append({
            "event_type": "POTENTIAL_BOS" if end_close > h20 else "POTENTIAL_LIQUIDITY_SWEEP",
            "classification": "FORECAST_HYPOTHESIS",
            "direction": "BULLISH",
            "price_zone": f"₹{h20:.2f} – ₹{q80_hi:.2f}",
            "zone_low": round(h20, 2),
            "zone_high": round(q80_hi, 2),
            "horizon": horizon_lbl,
            "supporting_evidence": f"80% upper forecast boundary (₹{q80_hi:.2f}) reaches trailing 20-bar swing high / buy-side liquidity (₹{h20:.2f}).",
            "scenario_probability": p_bull if calibrated else None,
            "probability_status": "CALIBRATED" if calibrated else "EXPERIMENTAL_UNVALIDATED",
            "invalidation": f"Rejection below ₹{ltp:.2f} and close under trailing midpoint ₹{((h20 + l20) * 0.5):.2f}.",
        })
    if q80_lo <= l20:
        events.append({
            "event_type": "POTENTIAL_CHOCH" if end_close < l20 else "POTENTIAL_SR_INTERACTION",
            "classification": "FORECAST_HYPOTHESIS",
            "direction": "BEARISH",
            "price_zone": f"₹{q80_lo:.2f} – ₹{l20:.2f}",
            "zone_low": round(q80_lo, 2),
            "zone_high": round(l20, 2),
            "horizon": horizon_lbl,
            "supporting_evidence": f"80% lower forecast boundary (₹{q80_lo:.2f}) tests trailing 20-bar swing low / sell-side liquidity (₹{l20:.2f}).",
            "scenario_probability": p_bear if calibrated else None,
            "probability_status": "CALIBRATED" if calibrated else "EXPERIMENTAL_UNVALIDATED",
            "invalidation": f"Support reclaim and close above ₹{ltp:.2f}.",
        })

    return events[:8]


def _measure_historical_resolution(df: pd.DataFrame, cond_series: pd.Series, direction: str, fwd_bars: int = 5) -> Dict[str, Any]:
    """Count past occurrences strictly in trailing bars and measure forward continuation hit rate."""
    if df is None or len(df) < 40:
        return {"historical_samples": 0, "resolved_expected_rate_pct": None}
    c = df["Close"].astype(float)
    fut = (c.shift(-fwd_bars) - c) / c.replace(0.0, np.nan)
    hits = 0
    total = 0
    for i in range(15, len(df) - fwd_bars - 1):
        if bool(cond_series.iloc[i]) and np.isfinite(fut.iloc[i]):
            total += 1
            if (direction == "BULLISH" and fut.iloc[i] > 0) or (direction == "BEARISH" and fut.iloc[i] < 0):
                hits += 1
    rate = round((hits / total) * 100.0, 1) if total > 0 else None
    return {"historical_samples": total, "resolved_expected_rate_pct": rate}


def build_pattern_forecasts(
    df: pd.DataFrame,
    confirmed_patterns: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Evaluate classical multi-bar structures and distinguish STRICTLY between:
      1. CONFIRMED_PATTERN (already triggered/closed)
      2. PATTERN_IN_FORMATION (geometric structure forming, unconfirmed breakout)
      3. POTENTIAL_FUTURE_PATTERN_SCENARIO
    """
    results: List[Dict[str, Any]] = []
    for p in (confirmed_patterns or [])[:4]:
        results.append({
            "pattern": str(p.get("name") or p.get("pattern") or "PATTERN"),
            "stage": "CONFIRMED_PATTERN",
            "direction": str(p.get("direction") or "NEUTRAL"),
            "trigger_price": p.get("trigger_price"),
            "evidence": str(p.get("reason") or "Triggered on completed bars."),
            "historical_samples": None,
            "resolved_expected_rate_pct": None,
        })

    if df is None or len(df) < 35:
        return results

    c = df["Close"].astype(float)
    h = df["High"].astype(float)
    l = df["Low"].astype(float)
    w = min(24, len(df))
    sub_h = h.tail(w).values
    sub_l = l.tail(w).values
    sub_c = c.tail(w).values
    ltp = float(c.iloc[-1])

    idx_x = np.arange(len(sub_h))
    hi_slope = float(np.polyfit(idx_x, sub_h, 1)[0])
    lo_slope = float(np.polyfit(idx_x, sub_l, 1)[0])
    flat_thresh = ltp * 0.00035

    # Geometric triangle & wedge checks (strictly in formation unless close > boundary)
    if abs(hi_slope) <= flat_thresh and lo_slope > flat_thresh:
        res_lvl = round(float(np.max(sub_h)), 2)
        stat = _measure_historical_resolution(df, (h.rolling(10).max().diff().abs() < ltp * 0.002) & (l > l.shift(4)), "BULLISH")
        results.append({
            "pattern": "ASCENDING_TRIANGLE",
            "stage": "CONFIRMED_PATTERN" if ltp > res_lvl else "PATTERN_IN_FORMATION",
            "direction": "BULLISH",
            "trigger_price": res_lvl,
            "evidence": f"Flat resistance near ₹{res_lvl:.2f} with rising swing lows (+{lo_slope:.2f}/bar).",
            **stat,
        })
    elif hi_slope < -flat_thresh and abs(lo_slope) <= flat_thresh:
        sup_lvl = round(float(np.min(sub_l)), 2)
        stat = _measure_historical_resolution(df, (l.rolling(10).min().diff().abs() < ltp * 0.002) & (h < h.shift(4)), "BEARISH")
        results.append({
            "pattern": "DESCENDING_TRIANGLE",
            "stage": "CONFIRMED_PATTERN" if ltp < sup_lvl else "PATTERN_IN_FORMATION",
            "direction": "BEARISH",
            "trigger_price": sup_lvl,
            "evidence": f"Flat support near ₹{sup_lvl:.2f} with lower swing highs ({hi_slope:.2f}/bar).",
            **stat,
        })
    elif hi_slope < -flat_thresh and lo_slope > flat_thresh:
        results.append({
            "pattern": "SYMMETRICAL_TRIANGLE",
            "stage": "PATTERN_IN_FORMATION",
            "direction": "NEUTRAL",
            "trigger_price": round(ltp, 2),
            "evidence": f"Converging volatility triangle (highs {hi_slope:.2f}/bar, lows +{lo_slope:.2f}/bar).",
            "historical_samples": 0,
            "resolved_expected_rate_pct": None,
        })
    elif hi_slope > flat_thresh and lo_slope > hi_slope * 1.15:
        results.append({
            "pattern": "RISING_WEDGE",
            "stage": "POTENTIAL_FUTURE_PATTERN_SCENARIO",
            "direction": "BEARISH",
            "trigger_price": round(float(sub_l[-1]), 2),
            "evidence": "Rising narrowing wedge (support rising steeper than resistance — potential breakdown if lower boundary fails).",
            "historical_samples": 0,
            "resolved_expected_rate_pct": None,
        })
    elif hi_slope < -flat_thresh and lo_slope < 0 and hi_slope < lo_slope * 1.15:
        results.append({
            "pattern": "FALLING_WEDGE",
            "stage": "POTENTIAL_FUTURE_PATTERN_SCENARIO",
            "direction": "BULLISH",
            "trigger_price": round(float(sub_h[-1]), 2),
            "evidence": "Falling narrowing wedge (potential upside breakout above upper trendline).",
            "historical_samples": 0,
            "resolved_expected_rate_pct": None,
        })

    # Bullish/Bearish Flag after impulse pole
    if len(sub_c) >= 16:
        pole_ret = (sub_c[7] - sub_c[0]) / max(1e-6, sub_c[0])
        flag_ret = (sub_c[-1] - sub_c[8]) / max(1e-6, sub_c[8])
        if pole_ret > 0.012 and -0.008 <= flag_ret <= 0.003:
            stat = _measure_historical_resolution(df, c.pct_change(8) > 0.012, "BULLISH")
            results.append({
                "pattern": "BULLISH_FLAG",
                "stage": "PATTERN_IN_FORMATION",
                "direction": "BULLISH",
                "trigger_price": round(float(np.max(sub_h[8:])), 2),
                "evidence": f"Prior +{pole_ret*100:.2f}% impulse followed by tight {flag_ret*100:.2f}% consolidation.",
                **stat,
            })
        elif pole_ret < -0.012 and -0.003 <= flag_ret <= 0.008:
            stat = _measure_historical_resolution(df, c.pct_change(8) < -0.012, "BEARISH")
            results.append({
                "pattern": "BEARISH_FLAG",
                "stage": "PATTERN_IN_FORMATION",
                "direction": "BEARISH",
                "trigger_price": round(float(np.min(sub_l[8:])), 2),
                "evidence": f"Prior {pole_ret*100:.2f}% drop followed by tight {flag_ret*100:.2f}% pause.",
                **stat,
            })

    # Double Top / Bottom / H&S / Inverse H&S / Cup & Handle check on 3 thirds
    if len(sub_h) >= 21:
        p1, p2, p3 = float(np.max(sub_h[:7])), float(np.max(sub_h[7:14])), float(np.max(sub_h[14:]))
        t1, t2, t3 = float(np.min(sub_l[:7])), float(np.min(sub_l[7:14])), float(np.min(sub_l[14:]))
        mid_low = float(np.min(sub_l[6:16]))
        mid_high = float(np.max(sub_h[6:16]))
        if p2 > p1 * 1.003 and p2 > p3 * 1.003 and abs(p1 - p3) / max(1e-6, p1) <= 0.008:
            results.append({
                "pattern": "HEAD_AND_SHOULDERS",
                "stage": "CONFIRMED_PATTERN" if ltp < mid_low else "POTENTIAL_FUTURE_PATTERN_SCENARIO",
                "direction": "BEARISH",
                "trigger_price": round(mid_low, 2),
                "evidence": f"Left shoulder ₹{p1:.2f}, Head ₹{p2:.2f}, Right shoulder ₹{p3:.2f}; neckline ₹{mid_low:.2f}.",
                "historical_samples": 0,
                "resolved_expected_rate_pct": None,
            })
        elif t2 < t1 * 0.997 and t2 < t3 * 0.997 and abs(t1 - t3) / max(1e-6, t1) <= 0.008:
            results.append({
                "pattern": "INVERSE_HEAD_AND_SHOULDERS",
                "stage": "CONFIRMED_PATTERN" if ltp > mid_high else "POTENTIAL_FUTURE_PATTERN_SCENARIO",
                "direction": "BULLISH",
                "trigger_price": round(mid_high, 2),
                "evidence": f"Inverted shoulders ₹{t1:.2f} / ₹{t3:.2f}, Head ₹{t2:.2f}; neckline ₹{mid_high:.2f}.",
                "historical_samples": 0,
                "resolved_expected_rate_pct": None,
            })
        elif abs(p1 - p3) / max(1e-6, p1) <= 0.005 and mid_low < p1 * 0.992:
            results.append({
                "pattern": "DOUBLE_TOP",
                "stage": "CONFIRMED_PATTERN" if ltp < mid_low else "PATTERN_IN_FORMATION",
                "direction": "BEARISH",
                "trigger_price": round(mid_low, 2),
                "evidence": f"Twin highs near ₹{((p1 + p3) * 0.5):.2f} with neckline support ₹{mid_low:.2f}.",
                "historical_samples": 0,
                "resolved_expected_rate_pct": None,
            })
        elif abs(t1 - t3) / max(1e-6, t1) <= 0.005 and mid_high > t1 * 1.008:
            results.append({
                "pattern": "DOUBLE_BOTTOM",
                "stage": "CONFIRMED_PATTERN" if ltp > mid_high else "PATTERN_IN_FORMATION",
                "direction": "BULLISH",
                "trigger_price": round(mid_high, 2),
                "evidence": f"Twin lows near ₹{((t1 + t3) * 0.5):.2f} with neckline breakout level ₹{mid_high:.2f}.",
                "historical_samples": 0,
                "resolved_expected_rate_pct": None,
            })
        elif abs(p1 - p3) / max(1e-6, p1) <= 0.008 and t2 < p1 * 0.985 and ltp >= p3 * 0.99:
            results.append({
                "pattern": "CUP_AND_HANDLE",
                "stage": "POTENTIAL_FUTURE_PATTERN_SCENARIO",
                "direction": "BULLISH",
                "trigger_price": round(max(p1, p3), 2),
                "evidence": f"Rounded cup base ₹{t2:.2f} recovering toward rim ₹{max(p1, p3):.2f}.",
                "historical_samples": 0,
                "resolved_expected_rate_pct": None,
            })

    return results
