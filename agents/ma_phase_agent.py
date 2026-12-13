"""
agents/ma_phase_agent.py — Fibonacci Retracement, 20/200 Moving Average Slant/Horizontal
Validation + Crossing Detector, and Market Phase Transition Engine (Happening + Imminent + IST Timing).
"""

import datetime
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd

from core.market_calendar import default_market_calendar, to_ist
from core.storage import IST

FIB_RATIOS: List[Tuple[str, float]] = [
    ("0.0%", 0.0),
    ("23.6%", 0.236),
    ("38.2%", 0.382),
    ("50.0%", 0.500),
    ("61.8%", 0.618),
    ("78.6%", 0.786),
    ("100.0%", 1.0),
]


def compute_fibonacci_retracement(df: pd.DataFrame, lookback: int = 90) -> Dict[str, Any]:
    """Compute swing high/low Fibonacci retracement levels & Golden Pocket (0.500–0.618)."""
    if df is None or df.empty or len(df) < 12:
        return {}

    sub = df.tail(max(12, min(len(df), lookback)))
    highs = sub["High"].astype(float).values
    lows = sub["Low"].astype(float).values
    closes = sub["Close"].astype(float).values

    hi_idx = int(np.argmax(highs))
    lo_idx = int(np.argmin(lows))
    swing_high = round(float(highs[hi_idx]), 2)
    swing_low = round(float(lows[lo_idx]), 2)
    ltp = round(float(closes[-1]), 2)
    span = swing_high - swing_low
    if span <= 0:
        return {}

    direction = "UPSWING" if lo_idx < hi_idx else "DOWNSWING"
    levels: Dict[str, float] = {}
    for lbl, r in FIB_RATIOS:
        # Upswing retraces downward from swing_high; downswing retraces upward from swing_low
        px = (swing_high - span * r) if direction == "UPSWING" else (swing_low + span * r)
        levels[lbl] = round(float(px), 2)

    p50 = levels["50.0%"]
    p618 = levels["61.8%"]
    gp_low, gp_high = round(min(p50, p618), 2), round(max(p50, p618), 2)
    in_golden_pocket = gp_low <= ltp <= gp_high

    nearest_lbl, nearest_px = min(levels.items(), key=lambda kv: abs(kv[1] - ltp))
    dist_pct = round(((ltp - nearest_px) / max(0.05, ltp)) * 100.0, 2)

    return {
        "direction": direction,
        "swing_high": swing_high,
        "swing_low": swing_low,
        "ltp": ltp,
        "levels": levels,
        "golden_pocket": [gp_low, gp_high],
        "in_golden_pocket": in_golden_pocket,
        "nearest_level": nearest_lbl,
        "nearest_price": nearest_px,
        "dist_pct": dist_pct,
    }


def _classify_ma_posture(series: pd.Series, is_daily: bool = False) -> Tuple[str, float, bool]:
    """
    Validate MA slope geometry:
    - HORIZONTAL: steady flat support/resistance slope
    - SLANTING_UP / SLANTING_DOWN: clean diagonal trend angle
    - VERTICAL_INVALID: runaway parabolic cliff/spike (> max slant threshold)
    """
    valid = series.dropna()
    if len(valid) < 6:
        return "INSUFFICIENT", 0.0, False

    p_now = float(valid.iloc[-1])
    p_prev = float(valid.iloc[-6])
    if p_prev <= 0:
        return "INSUFFICIENT", 0.0, False

    slope_pct_per_bar = ((p_now - p_prev) / p_prev) * 100.0 / 5.0
    abs_slope = abs(slope_pct_per_bar)

    flat_max = 0.06 if is_daily else 0.015
    slant_max = 0.85 if is_daily else 0.18

    if abs_slope <= flat_max:
        return "HORIZONTAL", round(slope_pct_per_bar, 4), True
    if abs_slope <= slant_max:
        posture = "SLANTING_UP" if slope_pct_per_bar > 0 else "SLANTING_DOWN"
        return posture, round(slope_pct_per_bar, 4), True
    return "VERTICAL_INVALID", round(slope_pct_per_bar, 4), False


def analyze_ma20_ma200_and_crossings(df: pd.DataFrame, timeframe: str = "5m") -> Dict[str, Any]:
    """
    Evaluate SMA 20 and SMA 200 posture (valid ONLY in HORIZONTAL or SLANTING position)
    and detect exact or imminent Golden Cross (20>200) / Death Cross (20<200).
    """
    if df is None or df.empty:
        return {"available": False, "ma20": 0.0, "ma200": 0.0, "posture_valid": False, "cross_status": "NONE"}

    close = df["Close"].astype(float)
    is_daily = timeframe.lower() in ("1d", "daily", "d")
    ma20 = close.rolling(20, min_periods=20).mean()
    ma200 = close.rolling(200, min_periods=200).mean()

    if ma20.dropna().empty or ma200.dropna().empty or len(ma200.dropna()) < 6:
        ma20_last = round(float(ma20.dropna().iloc[-1]), 2) if not ma20.dropna().empty else 0.0
        return {
            "available": False,
            "bars": len(df),
            "timeframe": timeframe,
            "ma20": ma20_last,
            "ma200": 0.0,
            "ma20_posture": "INSUFFICIENT",
            "ma200_posture": "INSUFFICIENT",
            "posture_valid": False,
            "cross_status": "INSUFFICIENT_BARS",
            "cross_alert_valid": False,
            "series_ma20": [round(float(x), 2) if pd.notna(x) else None for x in ma20.values],
            "series_ma200": [],
        }

    p20, s20, ok20 = _classify_ma_posture(ma20, is_daily=is_daily)
    p200, s200, ok200 = _classify_ma_posture(ma200, is_daily=is_daily)
    posture_valid = bool(ok20 and ok200)

    c20_now = float(ma20.iloc[-1])
    c200_now = float(ma200.iloc[-1])
    c20_prev = float(ma20.iloc[-2])
    c200_prev = float(ma200.iloc[-2])
    c20_prev3 = float(ma20.iloc[-4]) if len(ma20) >= 4 and pd.notna(ma20.iloc[-4]) else c20_prev
    c200_prev3 = float(ma200.iloc[-4]) if len(ma200) >= 4 and pd.notna(ma200.iloc[-4]) else c200_prev

    diff_now = c20_now - c200_now
    diff_prev = c20_prev - c200_prev
    diff_prev3 = c20_prev3 - c200_prev3
    gap_pct = round(abs(diff_now) / max(0.05, c200_now) * 100.0, 3)

    cross_status = "NONE"
    est_bars_to_cross: Optional[int] = None

    if (c20_prev <= c200_prev and c20_now > c200_now) or (c20_prev3 <= c200_prev3 and c20_now > c200_now):
        cross_status = "GOLDEN_CROSS_20_200"
        est_bars_to_cross = 0
    elif (c20_prev >= c200_prev and c20_now < c200_now) or (c20_prev3 >= c200_prev3 and c20_now < c200_now):
        cross_status = "DEATH_CROSS_20_200"
        est_bars_to_cross = 0
    elif gap_pct <= (0.65 if is_daily else 0.35):
        narrowing = abs(diff_now) < abs(diff_prev3)
        slope_conv = abs(diff_prev3 - diff_now) / 3.0
        if narrowing and slope_conv > 0:
            est_bars_to_cross = max(1, min(12, int(round(abs(diff_now) / slope_conv))))
            cross_status = "IMMINENT_BULL_CROSS" if diff_now < 0 and (c20_now - c20_prev3) > (c200_now - c200_prev3) else (
                "IMMINENT_BEAR_CROSS" if diff_now > 0 and (c20_now - c20_prev3) < (c200_now - c200_prev3) else "NONE"
            )

    alignment = "BULLISH (20>200)" if diff_now > 0 else ("BEARISH (20<200)" if diff_now < 0 else "CONVERGED")
    cross_alert_valid = bool(posture_valid and cross_status in (
        "GOLDEN_CROSS_20_200", "DEATH_CROSS_20_200", "IMMINENT_BULL_CROSS", "IMMINENT_BEAR_CROSS"
    ))

    return {
        "available": True,
        "bars": len(df),
        "timeframe": timeframe,
        "ma20": round(c20_now, 2),
        "ma200": round(c200_now, 2),
        "ma20_posture": p20,
        "ma200_posture": p200,
        "ma20_slope_pct": s20,
        "ma200_slope_pct": s200,
        "posture_valid": posture_valid,
        "alignment": alignment,
        "gap_pct": gap_pct,
        "cross_status": cross_status,
        "cross_alert_valid": cross_alert_valid,
        "est_bars_to_cross": est_bars_to_cross,
        "series_ma20": [round(float(x), 2) if pd.notna(x) else None for x in ma20.values],
        "series_ma200": [round(float(x), 2) if pd.notna(x) else None for x in ma200.values],
    }


def _estimate_ist_timing_window(
    bars_away: Optional[int],
    bar_minutes: int,
    transition_state: str,
    now_ist: Optional[datetime.datetime] = None,
) -> Tuple[str, Optional[str]]:
    """Compute exact live NSE market timing window (IST) for triggered or imminent phase shifts."""
    dt = to_ist(now_ist)
    cal_st = default_market_calendar.evaluate_exchange("NSE", now=dt)
    hhmm = cal_st["hhmm"]
    market_open = bool(cal_st.get("is_open"))
    close_str = (cal_st.get("session") or {}).get("regular_close", "15:30")
    close_h, close_m = [int(x) for x in close_str.split(":")]

    if transition_state == "TRIGGERED":
        if market_open:
            return f"LIVE NOW ({hhmm} IST)", hhmm
        return f"Confirmed ({dt.strftime('%d %b %H:%M')} IST) · Next live open 09:15–09:30 IST", "09:15–09:30 IST"

    if transition_state == "IMMINENT":
        mins = max(5, min(60, (bars_away or 2) * max(5, bar_minutes)))
        if market_open:
            eta_start = dt + datetime.timedelta(minutes=max(2, mins - 5))
            eta_end = dt + datetime.timedelta(minutes=mins + 5)
            # Cap ETA cleanly 5 minutes prior to exchange close
            cutoff = dt.replace(hour=close_h, minute=close_m, second=0, microsecond=0) - datetime.timedelta(minutes=5)
            if eta_start > cutoff:
                return "Next NSE Opening Window 09:20–09:40 IST", "09:20–09:40 IST"
            eta_end = min(eta_end, cutoff)
            win = f"{eta_start.strftime('%H:%M')}–{eta_end.strftime('%H:%M')} IST"
            return f"Expected in ~{mins} min ({win})", win
        return f"Pre-market / Next Live NSE Open ~{mins} min after 09:15 (09:20–09:45 IST)", "09:20–09:45 IST"

    return "Monitoring live structure", None


def detect_market_phase_and_transition(
    df: pd.DataFrame,
    timeframe: str = "5m",
    now_ist: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """
    Classify current market phase (CONSOLIDATION, ACCUMULATION, DISTRIBUTION, UPTREND, DOWNTREND)
    and detect happened OR imminent phase changes with live IST time estimates.
    """
    if df is None or df.empty or len(df) < 30:
        return {
            "current_phase": "INSUFFICIENT",
            "previous_phase": "INSUFFICIENT",
            "transition_state": "NONE",
            "expected_change": "",
            "expected_time_ist": "",
            "should_alert": False,
        }

    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    vol = df["Volume"].astype(float)
    is_daily = timeframe.lower() in ("1d", "daily", "d")
    bar_mins = 60 if is_daily else (15 if "15" in timeframe else 5)

    ma20 = close.rolling(20, min_periods=10).mean()
    bb_std = close.rolling(20, min_periods=10).std().fillna(0.0)
    bb_width_series = ((4.0 * bb_std) / ma20.replace(0.0, np.nan)).fillna(0.02) * 100.0
    bb_width_now = float(bb_width_series.iloc[-1])
    bb_width_avg = float(bb_width_series.tail(40).mean())

    tr = pd.concat([(high - low), (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1).max(axis=1)
    atr14 = tr.ewm(alpha=1.0 / 14.0, adjust=False).mean()
    atr_ratio = float(atr14.iloc[-1] / max(0.001, float(atr14.tail(20).mean())))

    # OBV flow to separate true ACCUMULATION (hidden buying) from DISTRIBUTION
    delta_sign = np.sign(close.diff().fillna(0.0))
    obv = (delta_sign * vol).cumsum()
    obv_rising = float(obv.iloc[-1]) > float(obv.iloc[-12])

    ltp = float(close.iloc[-1])
    ma20_now = float(ma20.iloc[-1])
    ma20_prev6 = float(ma20.iloc[-7])
    ma20_slope = ((ma20_now - ma20_prev6) / max(0.05, ma20_prev6)) * 100.0

    # Prior window [ -26 : -6 ] phase classification vs current window [ -6 : ]
    prior_hi = float(high.iloc[-26:-6].max())
    prior_lo = float(low.iloc[-26:-6].min())
    prior_span_pct = ((prior_hi - prior_lo) / max(0.05, float(close.iloc[-16]))) * 100.0
    prior_bb_avg = float(bb_width_series.iloc[-26:-6].mean()) if len(bb_width_series) >= 26 else bb_width_avg
    prior_obv_rising = float(obv.iloc[-6]) > float(obv.iloc[-22])
    prior_ma_slope = ((float(ma20.iloc[-6]) - float(ma20.iloc[-20])) / max(0.05, float(ma20.iloc[-20]))) * 100.0

    squeeze_thresh = 3.2 if is_daily else 0.85
    slope_thresh = 0.65 if is_daily else 0.16

    if prior_bb_avg <= squeeze_thresh or prior_span_pct <= (squeeze_thresh * 1.4):
        if prior_obv_rising and float(close.iloc[-6]) <= (prior_lo + 0.55 * (prior_hi - prior_lo)):
            prev_phase = "ACCUMULATION"
        elif (not prior_obv_rising) and float(close.iloc[-6]) >= (prior_lo + 0.45 * (prior_hi - prior_lo)):
            prev_phase = "DISTRIBUTION"
        else:
            prev_phase = "CONSOLIDATION"
    elif prior_ma_slope >= slope_thresh:
        prev_phase = "UPTREND"
    elif prior_ma_slope <= -slope_thresh:
        prev_phase = "DOWNTREND"
    else:
        prev_phase = "ACCUMULATION" if prior_obv_rising else "CONSOLIDATION"

    # Current live phase
    recent_hi = float(high.tail(15).max())
    recent_lo = float(low.tail(15).min())
    avg_vol = float(vol.tail(20).mean()) or 1.0
    vol_surge = float(vol.iloc[-1]) / avg_vol

    breaking_up = ltp > prior_hi or (ltp > ma20_now and float(close.iloc[-1]) > float(high.iloc[-6:-1].max()) and vol_surge >= 1.2)
    breaking_down = ltp < prior_lo or (ltp < ma20_now and float(close.iloc[-1]) < float(low.iloc[-6:-1].min()) and vol_surge >= 1.2)

    if breaking_up and ma20_slope >= 0:
        curr_phase = "UPTREND"
    elif breaking_down and ma20_slope <= 0:
        curr_phase = "DOWNTREND"
    elif bb_width_now <= squeeze_thresh or atr_ratio < 0.88:
        curr_phase = "ACCUMULATION" if obv_rising else ("DISTRIBUTION" if float(close.iloc[-1]) < ma20_now else "CONSOLIDATION")
    elif ltp > ma20_now and ma20_slope > slope_thresh * 0.5:
        curr_phase = "UPTREND"
    elif ltp < ma20_now and ma20_slope < -slope_thresh * 0.5:
        curr_phase = "DOWNTREND"
    else:
        curr_phase = "CONSOLIDATION"

    # Transition classification: TRIGGERED (happened now) OR IMMINENT (about to break)
    transition_state = "NONE"
    expected_change = f"{curr_phase}"
    bars_away: Optional[int] = None

    if prev_phase != curr_phase and curr_phase in ("UPTREND", "DOWNTREND"):
        transition_state = "TRIGGERED"
        expected_change = f"{prev_phase} -> {curr_phase}"
        bars_away = 0
    elif curr_phase in ("CONSOLIDATION", "ACCUMULATION", "DISTRIBUTION"):
        upper_dist_pct = ((recent_hi - ltp) / max(0.05, ltp)) * 100.0
        lower_dist_pct = ((ltp - recent_lo) / max(0.05, ltp)) * 100.0
        squeeze_ratio = bb_width_now / max(0.05, bb_width_avg)
        near_edge_pct = 0.9 if is_daily else 0.35

        if squeeze_ratio <= 0.85 or min(upper_dist_pct, lower_dist_pct) <= near_edge_pct:
            transition_state = "IMMINENT"
            bars_away = 1 if min(upper_dist_pct, lower_dist_pct) <= near_edge_pct * 0.6 else 3
            if curr_phase == "ACCUMULATION" and lower_dist_pct < upper_dist_pct and not obv_rising:
                expected_change = "ACCUMULATION -> DOWNTREND"
            elif curr_phase == "ACCUMULATION" and (upper_dist_pct <= lower_dist_pct or obv_rising):
                expected_change = "ACCUMULATION -> UPTREND"
            elif curr_phase == "DISTRIBUTION":
                expected_change = "DISTRIBUTION -> DOWNTREND"
            else:
                likely_next = "UPTREND" if (upper_dist_pct <= lower_dist_pct and ltp >= ma20_now) else "DOWNTREND"
                expected_change = f"{curr_phase} -> {likely_next}"

    expected_time_ist, live_window = _estimate_ist_timing_window(
        bars_away=bars_away,
        bar_minutes=bar_mins,
        transition_state=transition_state,
        now_ist=now_ist,
    )

    return {
        "current_phase": curr_phase,
        "previous_phase": prev_phase,
        "transition_state": transition_state,
        "expected_change": expected_change,
        "expected_time_ist": expected_time_ist,
        "live_window_ist": live_window,
        "squeeze_pct": round(bb_width_now, 2),
        "atr_ratio": round(atr_ratio, 2),
        "should_alert": transition_state in ("TRIGGERED", "IMMINENT") and "->" in expected_change,
    }


def evaluate_stock_ma_phase_signal(
    symbol: str,
    df: pd.DataFrame,
    timeframe: str = "5m",
    now_ist: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """Unified Fibonacci + 20/200 MA Slant/Horizontal + Market Phase package."""
    fib = compute_fibonacci_retracement(df)
    ma = analyze_ma20_ma200_and_crossings(df, timeframe=timeframe)
    phase = detect_market_phase_and_transition(df, timeframe=timeframe, now_ist=now_ist)
    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "fibonacci": fib,
        "ma20_200": ma,
        "market_phase": phase,
    }


def detect_ema_20_200_crossover(
    symbol: str,
    df: pd.DataFrame,
    timeframe: str = "15m",
    stock_name: Optional[str] = None,
    market_trend: str = "NEUTRAL",
    use_completed_bar: bool = True,
    freshness: str = "CONFIRMED",
) -> Optional[Dict[str, Any]]:
    """
    Detect confirmed EMA 20 / EMA 200 crossover on completed candles.
    Bullish: prev_ema20 <= prev_ema200 and curr_ema20 > curr_ema200.
    Bearish: prev_ema20 >= prev_ema200 and curr_ema20 < curr_ema200.
    """
    if df is None or df.empty or len(df) < 203:
        return None
    work = df.iloc[:-1] if (use_completed_bar and len(df) > 203) else df
    if len(work) < 202:
        return None

    close = work["Close"].astype(float)
    vol = work["Volume"].astype(float) if "Volume" in work.columns else pd.Series(np.zeros(len(work)), index=work.index)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()

    prev20, curr20 = float(ema20.iloc[-2]), float(ema20.iloc[-1])
    prev200, curr200 = float(ema200.iloc[-2]), float(ema200.iloc[-1])

    event_type = None
    trend = None
    if prev20 <= prev200 and curr20 > curr200:
        event_type = "BULLISH_CROSSOVER"
        trend = "UPTREND"
    elif prev20 >= prev200 and curr20 < curr200:
        event_type = "BEARISH_CROSSOVER"
        trend = "DOWNTREND"
    if not event_type:
        return None

    ltp = round(float(close.iloc[-1]), 2)
    avg_vol = float(vol.tail(20).mean() or 0.0)
    curr_vol = float(vol.iloc[-1] or 0.0)
    vol_confirmed = bool(avg_vol > 0 and curr_vol >= 1.2 * avg_vol)

    # RSI 14
    delta = close.diff()
    gain = delta.clip(lower=0.0).rolling(14).mean()
    loss = (-delta.clip(upper=0.0)).rolling(14).mean()
    rs = float(gain.iloc[-1] or 0.0) / max(1e-6, float(loss.iloc[-1] or 0.0))
    rsi_14 = round(100.0 - (100.0 / (1.0 + rs)), 1)

    # Session VWAP approximation over trailing 30 bars
    tp = (work["High"].astype(float) + work["Low"].astype(float) + close) / 3.0
    v_tail = vol.tail(30)
    vwap_val = float((tp.tail(30) * v_tail).sum() / max(1e-6, float(v_tail.sum()))) if float(v_tail.sum()) > 0 else ltp
    vwap_pos = "ABOVE" if ltp >= vwap_val else "BELOW"

    sep_pct = abs(curr20 - curr200) / max(1e-6, curr200) * 100.0
    if vol_confirmed and sep_pct >= 0.05:
        strength = "STRONG"
    elif vol_confirmed or sep_pct >= 0.03:
        strength = "MODERATE"
    else:
        strength = "WEAK"

    idx_last = work.index[-1]
    candle_ts = idx_last.isoformat() if hasattr(idx_last, "isoformat") else str(idx_last)
    sym_u = str(symbol or "").upper()
    tf_l = str(timeframe or "15m").lower()
    return {
        "event_id": f"{sym_u}_{tf_l}_{event_type}_{candle_ts}",
        "symbol": sym_u,
        "stock_name": stock_name or sym_u,
        "timeframe": tf_l,
        "event_type": event_type,
        "trend": trend,
        "price": ltp,
        "ema_20": round(curr20, 2),
        "ema_200": round(curr200, 2),
        "volume_confirmed": vol_confirmed,
        "rsi_14": rsi_14,
        "vwap_position": vwap_pos,
        "market_trend": str(market_trend or "NEUTRAL").upper(),
        "confirmation_strength": strength,
        "freshness": freshness,
        "candle_ts": candle_ts,
        "detected_ist": datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
    }


def format_ema_crossover_telegram(ev: Dict[str, Any]) -> str:
    """Format an EMA 20/200 crossover alert in clean Telegram bullet-point format."""
    sig = "BULLISH CROSSOVER" if ev.get("event_type") == "BULLISH_CROSSOVER" else "BEARISH CROSSOVER"
    icon = "📈" if sig == "BULLISH CROSSOVER" else "📉"
    return "\n".join([
        f"{icon} DHANVIX — EMA CROSSOVER",
        f"• Stock: {ev.get('symbol')} ({ev.get('stock_name') or ev.get('symbol')})",
        f"• Signal: {sig}",
        f"• Trend: {ev.get('trend')}",
        f"• Timeframe: {str(ev.get('timeframe') or '').upper()}",
        f"• Current Price: ₹{float(ev.get('price') or 0.0):.2f}",
        f"• EMA 20: ₹{float(ev.get('ema_20') or 0.0):.2f}",
        f"• EMA 200: ₹{float(ev.get('ema_200') or 0.0):.2f}",
        f"• Volume: {'CONFIRMED' if ev.get('volume_confirmed') else 'NOT CONFIRMED'}",
        f"• RSI: {ev.get('rsi_14', 50.0)}",
        f"• VWAP: {ev.get('vwap_position', 'NEUTRAL')}",
        f"• Market Trend: {ev.get('market_trend', 'NEUTRAL')}",
        f"• Strength: {ev.get('confirmation_strength', 'MODERATE')} ({ev.get('freshness', 'CONFIRMED')})",
        f"• Detected At: {ev.get('detected_ist', '')}",
    ])
