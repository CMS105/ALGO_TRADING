"""
core/strategy_catalogue_rules.py — Strictly causal technical & market-microstructure
evaluators for Strategies 01-12 from the Indian Intraday Strategy Research Catalogue.
No evaluator inspects indices > bar_idx; Strategies 09 & 12 strictly fail closed with
DATA_UNAVAILABLE when Market Profile or L2 Order-Book data are not supplied.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from core.strategy_catalogue import ExitVariant, StrategyLifecycleStatus


def _previous_day_hl_and_day_open(df: pd.DataFrame, bar_idx: int) -> Tuple[Optional[float], Optional[float], float]:
    """Return prior completed trading day's (pdh, pdl) and today's opening price using only bars <= bar_idx."""
    cur_date = df.index[bar_idx].date()
    sub_dates = df.index[: bar_idx + 1].date
    prev_mask = sub_dates < cur_date
    today_mask = sub_dates == cur_date
    today_idxs = np.where(today_mask)[0]
    day_open = float(df["Open"].iloc[int(today_idxs[0])]) if len(today_idxs) else float(df["Open"].iloc[bar_idx])

    if not np.any(prev_mask):
        return None, None, day_open

    prev_dates = sub_dates[prev_mask]
    last_prev_date = prev_dates[-1]
    last_day_mask = sub_dates == last_prev_date
    pdh = float(df["High"].iloc[: bar_idx + 1][last_day_mask].max())
    pdl = float(df["Low"].iloc[: bar_idx + 1][last_day_mask].min())
    return pdh, pdl, day_open


def _opening_range_15m(df: pd.DataFrame, bar_idx: int) -> Tuple[Optional[float], Optional[float], bool]:
    """Return (orh, orl, completed) for 09:15-09:30 IST strictly from completed past bars <= bar_idx."""
    cur_ts = df.index[bar_idx]
    cur_date = cur_ts.date()
    cur_hhmm = cur_ts.strftime("%H:%M")
    if cur_hhmm < "09:30":
        return None, None, False

    or_hi: List[float] = []
    or_lo: List[float] = []
    for k in range(bar_idx, -1, -1):
        ts_k = df.index[k]
        if ts_k.date() != cur_date:
            break
        hhmm_k = ts_k.strftime("%H:%M")
        if "09:15" <= hhmm_k < "09:30":
            or_hi.append(float(df["High"].iloc[k]))
            or_lo.append(float(df["Low"].iloc[k]))

    if not or_hi:
        return None, None, False
    return max(or_hi), min(or_lo), True


def _session_hl_before_bar(df: pd.DataFrame, bar_idx: int) -> Tuple[Optional[float], Optional[float], int]:
    """Prior intraday high/low today strictly strictly before bar_idx (indices < bar_idx on same date)."""
    cur_date = df.index[bar_idx].date()
    hi_vals: List[float] = []
    lo_vals: List[float] = []
    for k in range(bar_idx - 1, -1, -1):
        if df.index[k].date() != cur_date:
            break
        hi_vals.append(float(df["High"].iloc[k]))
        lo_vals.append(float(df["Low"].iloc[k]))
    if len(hi_vals) < 3:
        return None, None, len(hi_vals)
    return max(hi_vals), min(lo_vals), len(hi_vals)


def _index_returns_at_ts(index_df: Optional[pd.DataFrame], bar_ts: pd.Timestamp) -> Dict[str, Any]:
    """Compute causal 1-bar & 3-bar index returns strictly up to bar_ts."""
    if index_df is None or index_df.empty:
        return {"available": False}
    causal = index_df.loc[index_df.index <= bar_ts]
    if len(causal) < 4:
        return {"available": False}
    c0 = float(causal["Close"].iloc[-1])
    c1 = float(causal["Close"].iloc[-2])
    c3 = float(causal["Close"].iloc[-4])
    if c1 <= 0 or c3 <= 0:
        return {"available": False}
    return {
        "available": True,
        "ret_1": (c0 / c1) - 1.0,
        "ret_3": (c0 / c3) - 1.0,
        "close": c0,
    }


def _causal_swings(high_s: pd.Series, low_s: pd.Series, bar_idx: int, radius: int = 2) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    """Identify completed swing peaks and troughs using only indices <= bar_idx (last peak <= bar_idx - radius)."""
    highs: List[Tuple[int, float]] = []
    lows: List[Tuple[int, float]] = []
    start = max(radius, bar_idx - 45)
    end = bar_idx - radius
    h_vals = high_s.values
    l_vals = low_s.values
    for p in range(start, end + 1):
        win_h = h_vals[p - radius : p + radius + 1]
        win_l = l_vals[p - radius : p + radius + 1]
        if h_vals[p] == float(np.max(win_h)):
            highs.append((p, float(h_vals[p])))
        if l_vals[p] == float(np.min(win_l)):
            lows.append((p, float(l_vals[p])))
    return highs, lows


def evaluate_catalogue_strategy_at_bar(
    strategy_id: str,
    df: pd.DataFrame,
    bar_idx: int,
    vwap: pd.Series,
    ema5: pd.Series,
    ema9: pd.Series,
    ema21: pd.Series,
    rsi: pd.Series,
    atr: pd.Series,
    avg_vol: pd.Series,
    *,
    index_df: Optional[pd.DataFrame] = None,
    market_profile: Optional[Dict[str, Any]] = None,
    order_book: Optional[Dict[str, Any]] = None,
    orb_trend_filter: bool = True,
) -> Dict[str, Any]:
    """Evaluate a single research-catalogue strategy (STRAT_01..STRAT_12) causally at bar_idx."""
    if bar_idx < 25 or bar_idx >= len(df):
        return {"direction": "NO_TRADE", "reason": "Insufficient lookback bars."}

    ts = df.index[bar_idx]
    hhmm = ts.strftime("%H:%M")
    opn = float(df["Open"].iloc[bar_idx])
    hi = float(df["High"].iloc[bar_idx])
    lo = float(df["Low"].iloc[bar_idx])
    cls = float(df["Close"].iloc[bar_idx])
    prev_cls = float(df["Close"].iloc[bar_idx - 1])
    vol = float(df["Volume"].iloc[bar_idx])
    avg_v = max(1.0, float(avg_vol.iloc[bar_idx]))
    rel_v = round(vol / avg_v, 2)

    vw = float(vwap.iloc[bar_idx])
    e5 = float(ema5.iloc[bar_idx])
    e9 = float(ema9.iloc[bar_idx])
    e21 = float(ema21.iloc[bar_idx])
    r_val = float(rsi.iloc[bar_idx])
    a = max(0.05, float(atr.iloc[bar_idx]))

    pdh, pdl, day_open = _previous_day_hl_and_day_open(df, bar_idx)
    orh, orl, or_ready = _opening_range_15m(df, bar_idx)
    idx_info = _index_returns_at_ts(index_df, ts)

    ind_snap = {
        "close": round(cls, 2),
        "vwap": round(vw, 2),
        "ema5": round(e5, 2),
        "ema9": round(e9, 2),
        "ema21": round(e21, 2),
        "rsi14": round(r_val, 1),
        "atr14": round(a, 2),
        "rel_volume": rel_v,
        "pdh": round(pdh, 2) if pdh is not None else None,
        "pdl": round(pdl, 2) if pdl is not None else None,
        "orh": round(orh, 2) if orh is not None else None,
        "orl": round(orl, 2) if orl is not None else None,
        "index_available": idx_info["available"],
    }

    direction = "NO_TRADE"
    sl = 0.0
    rr_mult = 2.15
    exit_variant = ExitVariant.VARIANT_A_SINGLE_TARGET.value
    init_frac = 1.0
    entry_conds: List[str] = []
    confirm_conds: List[str] = []
    exit_conds: List[str] = []
    inval_conds: List[str] = []
    reason = "Strategy setup conditions not met."

    # STRAT 12 — Order-Book / Tape Scalping (Never approximated with OHLCV)
    if strategy_id == "STRAT_12_ORDERBOOK_TAPE":
        if not order_book or not isinstance(order_book, dict) or not order_book.get("bids") or not order_book.get("asks"):
            return {
                "direction": "NO_TRADE",
                "lifecycle_status": StrategyLifecycleStatus.DATA_UNAVAILABLE.value,
                "reason": "Order-book L2 depth and tick-tape data unavailable (never approximated from OHLCV).",
                "indicators": ind_snap,
            }
        # Evaluate only when verified L2 depth snapshot explicitly supplied
        imb = float(order_book.get("tape_imbalance") or 0.0)
        spread_bps = float(order_book.get("spread_bps") or 999.0)
        if spread_bps <= 8.0 and abs(imb) >= 0.35:
            direction = "LONG" if imb > 0 else "SHORT"
            sl = round(cls - 0.8 * a if direction == "LONG" else cls + 0.8 * a, 2)
            entry_conds = [f"L2 tape imbalance {imb:+.2f}, spread {spread_bps:.1f} bps"]
            confirm_conds = ["Bid/Ask depth ratio aligned"]
            exit_conds = ["Strict microstructure scalp exit / cost guard"]
            inval_conds = ["Order-book depth flip or spread spike > 10 bps"]
            reason = f"L2 Order-Book setup ({direction}) with {spread_bps:.1f} bps spread."

    # STRAT 09 — Market Profile / Value-Area (Requires genuine VAH/VAL levels)
    elif strategy_id == "STRAT_09_MARKET_PROFILE":
        if not market_profile or not isinstance(market_profile, dict) or market_profile.get("vah") is None or market_profile.get("val") is None:
            return {
                "direction": "NO_TRADE",
                "lifecycle_status": StrategyLifecycleStatus.DATA_UNAVAILABLE.value,
                "reason": "Market Profile VAH/VAL data unavailable; setup disabled without inventing profile levels.",
                "indicators": ind_snap,
            }
        vah = float(market_profile["vah"])
        val = float(market_profile["val"])
        exit_variant = ExitVariant.VARIANT_B_PARTIAL_1R_BE.value
        if lo <= val * 1.002 and cls > val and cls > opn:
            direction = "LONG"
            sl = round(min(lo - 0.25 * a, cls - 1.0 * a), 2)
            entry_conds = [f"Price rejected below VAL ₹{val:.2f} and reclaimed value area"]
            confirm_conds = ["Bullish reaction close above VAL", f"VAH target zone ₹{vah:.2f}"]
            exit_conds = ["Book 50% near +1R, move SL to entry, trail toward VAH"]
            inval_conds = [f"Break back below SL ₹{sl:.2f} / VAL failure"]
            reason = f"Market Profile VAL support rejection LONG @ ₹{cls:.2f}."
        elif hi >= vah * 0.998 and cls < vah and cls < opn:
            direction = "SHORT"
            sl = round(max(hi + 0.25 * a, cls + 1.0 * a), 2)
            entry_conds = [f"Price rejected at VAH ₹{vah:.2f} and closed back below VAH"]
            confirm_conds = ["Bearish reaction close below VAH"]
            exit_conds = ["Book 50% near +1R, move SL to entry, trail toward VAL"]
            inval_conds = [f"Acceptance above VAH / SL ₹{sl:.2f}"]
            reason = f"Market Profile VAH rejection SHORT @ ₹{cls:.2f}."

    # STRAT 01 — Relative Strength / Weakness vs Nifty (G. Bharadwaj)
    elif strategy_id == "STRAT_01_RS_NIFTY":
        if not idx_info["available"]:
            return {"direction": "NO_TRADE", "reason": "Benchmark index feed unavailable for RS/RW comparison.", "indicators": ind_snap}
        stk_r1 = (cls / max(0.01, prev_cls)) - 1.0
        stk_r3 = (cls / max(0.01, float(df["Close"].iloc[bar_idx - 3]))) - 1.0
        prev_3_hi = float(df["High"].iloc[bar_idx - 3 : bar_idx].max())
        prev_3_lo = float(df["Low"].iloc[bar_idx - 3 : bar_idx].min())
        rs_diff_3 = round((stk_r3 - idx_info["ret_3"]) * 100.0, 3)
        ind_snap["rs_vs_index_pct"] = rs_diff_3

        if idx_info["ret_1"] > 0 and idx_info["ret_3"] > 0 and (stk_r3 - idx_info["ret_3"]) >= 0.0015 and cls > prev_3_hi and rel_v >= 1.1:
            direction = "LONG"
            sl = round(min(cls - 1.0 * a, prev_3_lo), 2)
            entry_conds = [f"Stock outperformed benchmark by +{rs_diff_3:.2f}% over 3 bars", f"Break above 3-bar high ₹{prev_3_hi:.2f}"]
            confirm_conds = [f"Benchmark index aligned up ({idx_info['ret_3']*100:+.2f}%)", f"Relative volume {rel_v:.2f}x"]
            exit_conds = ["Exit at T1 (2.15R), T2 (3.2R), or 15:10 IST square-off"]
            inval_conds = [f"Break below SL ₹{sl:.2f}", "Benchmark index flips negative against stock"]
            reason = f"Relative Strength breakout LONG (+{rs_diff_3:.2f}% vs benchmark)."
        elif idx_info["ret_1"] < 0 and idx_info["ret_3"] < 0 and (idx_info["ret_3"] - stk_r3) >= 0.0015 and cls < prev_3_lo and rel_v >= 1.1:
            direction = "SHORT"
            sl = round(max(cls + 1.0 * a, prev_3_hi), 2)
            entry_conds = [f"Stock underperformed benchmark ({rs_diff_3:+.2f}%) over 3 bars", f"Break below 3-bar low ₹{prev_3_lo:.2f}"]
            confirm_conds = [f"Benchmark index aligned down ({idx_info['ret_3']*100:+.2f}%)", f"Relative volume {rel_v:.2f}x"]
            exit_conds = ["Exit at T1/T2 or mandatory MIS square-off <15:10 IST"]
            inval_conds = [f"Rally above SL ₹{sl:.2f}", "Benchmark index turns positive"]
            reason = f"Relative Weakness breakdown SHORT ({rs_diff_3:+.2f}% vs benchmark)."

    # STRAT 02 — Day High/Low Breach with Index Agreement
    elif strategy_id == "STRAT_02_DAY_HL_BREACH":
        if not idx_info["available"]:
            return {"direction": "NO_TRADE", "reason": "Benchmark index unavailable for Day H/L agreement.", "indicators": ind_snap}
        sess_hi, sess_lo, prior_cnt = _session_hl_before_bar(df, bar_idx)
        if hhmm >= "09:30" and sess_hi is not None and sess_lo is not None and prior_cnt >= 3:
            if cls > sess_hi and prev_cls <= sess_hi and (cls - sess_hi) <= 1.5 * a and idx_info["ret_1"] > 0 and rel_v >= 1.05:
                direction = "LONG"
                sl = round(max(sess_hi - 0.75 * a, cls - 1.2 * a), 2)
                entry_conds = [f"Close ₹{cls:.2f} breached session high ₹{sess_hi:.2f}", "No >1.5 ATR breakout chasing"]
                confirm_conds = ["Index agreement positive", f"Volume {rel_v:.2f}x"]
                exit_conds = ["Trail stop after +1R; exit <= 15:10 IST"]
                inval_conds = [f"Close back inside session high ₹{sess_hi:.2f}", f"Break below SL ₹{sl:.2f}"]
                reason = f"Day High breach LONG above ₹{sess_hi:.2f} with index agreement."
            elif cls < sess_lo and prev_cls >= sess_lo and (sess_lo - cls) <= 1.5 * a and idx_info["ret_1"] < 0 and rel_v >= 1.05:
                direction = "SHORT"
                sl = round(min(sess_lo + 0.75 * a, cls + 1.2 * a), 2)
                entry_conds = [f"Close ₹{cls:.2f} breached session low ₹{sess_lo:.2f}", "No overextended chasing"]
                confirm_conds = ["Index agreement negative", f"Volume {rel_v:.2f}x"]
                exit_conds = ["Trail stop after +1R; mandatory MIS close <= 15:10 IST"]
                inval_conds = [f"Close back above session low ₹{sess_lo:.2f}", f"Break above SL ₹{sl:.2f}"]
                reason = f"Day Low breach SHORT below ₹{sess_lo:.2f} with index agreement."

    # STRAT 03 — 5 EMA Alert-Candle Strategy (community summary; DHANVIX uses its standard 2.15R target so levels stay reachable)
    elif strategy_id == "STRAT_03_5EMA_ALERT":
        rr_mult = 2.15
        exit_variant = ExitVariant.VARIANT_B_PARTIAL_1R_BE.value
        for k in range(bar_idx - 1, max(4, bar_idx - 6), -1):
            e5_k = float(ema5.iloc[k])
            hi_k = float(df["High"].iloc[k])
            lo_k = float(df["Low"].iloc[k])
            # Short alert candle: entire candle strictly above EMA5
            if lo_k > e5_k:
                triggered_early = any(float(df["Low"].iloc[m]) < lo_k for m in range(k + 1, bar_idx))
                invalidated_early = any(float(df["High"].iloc[m]) > hi_k for m in range(k + 1, bar_idx))
                if not triggered_early and not invalidated_early and lo < lo_k and hi <= hi_k:
                    direction = "SHORT"
                    sl = round(max(hi_k + 0.15 * a, cls + 0.65 * a), 2)
                    entry_conds = [f"Alert bar {k} formed strictly above EMA5 (low ₹{lo_k:.2f} > EMA5 ₹{e5_k:.2f})"]
                    confirm_conds = [f"Break below alert-candle low ₹{lo_k:.2f} (carry-forward valid)"]
                    exit_conds = ["Book 50% at +1R & trail SL; final T1 at 2.15R; mandatory MIS exit < 15:10 IST"]
                    inval_conds = [f"Move above alert-candle stop ₹{sl:.2f}"]
                    reason = f"5 EMA Alert-Candle SHORT (alert low ₹{lo_k:.2f} broken)."
                    break
            # Long alert candle: entire candle strictly below EMA5
            if hi_k < e5_k:
                triggered_early = any(float(df["High"].iloc[m]) > hi_k for m in range(k + 1, bar_idx))
                invalidated_early = any(float(df["Low"].iloc[m]) < lo_k for m in range(k + 1, bar_idx))
                if not triggered_early and not invalidated_early and hi > hi_k and lo >= lo_k:
                    direction = "LONG"
                    sl = round(min(lo_k - 0.15 * a, cls - 0.65 * a), 2)
                    entry_conds = [f"Alert bar {k} formed strictly below EMA5 (high ₹{hi_k:.2f} < EMA5 ₹{e5_k:.2f})"]
                    confirm_conds = [f"Break above alert-candle high ₹{hi_k:.2f} (carry-forward valid)"]
                    exit_conds = ["Book 50% at +1R & trail SL; final T1 at 2.15R; exit < 15:10 IST"]
                    inval_conds = [f"Drop below alert-candle stop ₹{sl:.2f}"]
                    reason = f"5 EMA Alert-Candle LONG (alert high ₹{hi_k:.2f} broken)."
                    break

    # STRAT 04 — Inside-Candle Breakout
    elif strategy_id == "STRAT_04_INSIDE_CANDLE":
        exit_variant = ExitVariant.VARIANT_B_PARTIAL_1R_BE.value
        m_hi, m_lo = float(df["High"].iloc[bar_idx - 2]), float(df["Low"].iloc[bar_idx - 2])
        i_hi, i_lo = float(df["High"].iloc[bar_idx - 1]), float(df["Low"].iloc[bar_idx - 1])
        is_inside = (i_hi < m_hi) and (i_lo > m_lo)
        ind_snap["inside_candle_detected"] = is_inside
        if is_inside:
            mother_ok = True
            if cls > i_hi and rel_v >= 1.0:
                direction = "LONG"
                sl = round(min(i_lo - 0.15 * a, cls - 0.65 * a), 2)
                mother_brk = cls > m_hi
                entry_conds = [f"Inside bar [{i_lo:.2f}–{i_hi:.2f}] broken upward @ ₹{cls:.2f}"]
                confirm_conds = [
                    "Mother-candle high confirmed" if mother_brk else "Inside-bar high break (awaiting mother-bar confirm)",
                    "Index aligned" if (idx_info["available"] and idx_info["ret_1"] > 0) else "Index neutral/unavailable",
                ]
                exit_conds = ["Book partial/full at T1 (2.15R) & T2 (3.2R); intraday exit <= 15:10 IST"]
                inval_conds = [f"Break below inside-candle low ₹{sl:.2f}"]
                reason = f"Inside-Candle breakout LONG above ₹{i_hi:.2f}."
            elif cls < i_lo and rel_v >= 1.0:
                direction = "SHORT"
                sl = round(max(i_hi + 0.15 * a, cls + 0.65 * a), 2)
                mother_brk = cls < m_lo
                entry_conds = [f"Inside bar [{i_lo:.2f}–{i_hi:.2f}] broken downward @ ₹{cls:.2f}"]
                confirm_conds = [
                    "Mother-candle low confirmed" if mother_brk else "Inside-bar low break (awaiting mother-bar confirm)",
                ]
                exit_conds = ["Book at T1 (2.15R) & T2 (3.2R); mandatory MIS exit <= 15:10 IST"]
                inval_conds = [f"Break above inside-candle high ₹{sl:.2f}"]
                reason = f"Inside-Candle breakdown SHORT below ₹{i_lo:.2f}."

    # STRAT 05 — Post-12:30 Consolidation Breakout (Half-size initial breakout sizing option)
    elif strategy_id == "STRAT_05_POST_1230_CONSOL":
        if hhmm >= "12:30":
            box_slice = df.iloc[max(0, bar_idx - 5) : bar_idx]
            box_dates = box_slice.index.date
            if len(box_slice) >= 4 and all(d == ts.date() for d in box_dates):
                box_hi = float(box_slice["High"].max())
                box_lo = float(box_slice["Low"].min())
                box_pct = (box_hi - box_lo) / max(1.0, cls)
                if box_pct <= 0.0085 and rel_v >= 1.15:
                    init_frac = 0.5
                    if cls > box_hi and cls > vw:
                        direction = "LONG"
                        sl = round(min(box_lo, cls - 0.8 * a), 2)
                        entry_conds = [f"Post-12:30 box [{box_lo:.2f}–{box_hi:.2f}] ({box_pct*100:.2f}% tight) broken UP"]
                        confirm_conds = [f"Volume {rel_v:.2f}x > VWAP", "Configurable half-size initial exposure (0.5x)"]
                        exit_conds = ["Ride afternoon continuation; close before 15:10 IST"]
                        inval_conds = [f"Close re-enters box below ₹{sl:.2f}"]
                        reason = f"Post-12:30 Consolidation breakout LONG above ₹{box_hi:.2f} (0.5x initial)."
                    elif cls < box_lo and cls < vw:
                        direction = "SHORT"
                        sl = round(max(box_hi, cls + 0.8 * a), 2)
                        entry_conds = [f"Post-12:30 box [{box_lo:.2f}–{box_hi:.2f}] broken DOWN"]
                        confirm_conds = [f"Volume {rel_v:.2f}x < VWAP", "Configurable half-size initial exposure (0.5x)"]
                        exit_conds = ["Ride closing continuation; MIS close before 15:10 IST"]
                        inval_conds = [f"Close reclaims above ₹{sl:.2f}"]
                        reason = f"Post-12:30 Consolidation breakdown SHORT below ₹{box_lo:.2f} (0.5x initial)."

    # STRAT 06 — 15-Minute Opening Range Breakout (Filtered vs Unfiltered trend-day filter)
    elif strategy_id == "STRAT_06_15M_ORB":
        if or_ready and orh is not None and orl is not None:
            gap_out = (pdh is not None and day_open > pdh) or (pdl is not None and day_open < pdl)
            wide_or = (orh - orl) >= 0.6 * a
            trend_score = int(gap_out) + int(wide_or) + int(rel_v >= 1.15)
            if cls > orh and prev_cls <= orh:
                trend_ok = (trend_score + int(e9 > e21) + int(idx_info["available"] and idx_info["ret_1"] > 0)) >= 2
                if (not orb_trend_filter) or trend_ok:
                    direction = "LONG"
                    sl = round(max(orl, cls - 1.5 * a), 2)
                    entry_conds = [f"15m OR (09:15–09:30) breakout above ₹{orh:.2f}"]
                    confirm_conds = [f"Trend-day filter {'PASSED' if orb_trend_filter else 'UNFILTERED'} (score={trend_score})"]
                    exit_conds = ["Time-based research exit <= 15:15 IST (MIS square-off 15:10 IST)"]
                    inval_conds = [f"Break back inside OR below ₹{sl:.2f}"]
                    reason = f"15m ORB LONG above ₹{orh:.2f} ({'trend-filtered' if orb_trend_filter else 'unfiltered'})."
            elif cls < orl and prev_cls >= orl:
                trend_ok = (trend_score + int(e9 < e21) + int(idx_info["available"] and idx_info["ret_1"] < 0)) >= 2
                if (not orb_trend_filter) or trend_ok:
                    direction = "SHORT"
                    sl = round(min(orh, cls + 1.5 * a), 2)
                    entry_conds = [f"15m OR (09:15–09:30) breakdown below ₹{orl:.2f}"]
                    confirm_conds = [f"Trend-day filter {'PASSED' if orb_trend_filter else 'UNFILTERED'} (score={trend_score})"]
                    exit_conds = ["MIS exit <= 15:10 IST (intraday cash short)"]
                    inval_conds = [f"Reclaim above ₹{sl:.2f}"]
                    reason = f"15m ORB SHORT below ₹{orl:.2f} ({'trend-filtered' if orb_trend_filter else 'unfiltered'})."

    # STRAT 07 — Full-Gap Opening Range Breakout
    elif strategy_id == "STRAT_07_FULL_GAP_ORB":
        if or_ready and orh is not None and orl is not None and pdh is not None and pdl is not None:
            full_gap_up = day_open > pdh
            full_gap_dn = day_open < pdl
            ind_snap["full_gap"] = "UP" if full_gap_up else ("DOWN" if full_gap_dn else "NONE")
            if full_gap_up and cls > orh and cls > pdh and rel_v >= 1.05:
                direction = "LONG"
                sl = round(max(pdh, orl, cls - 1.5 * a), 2)
                entry_conds = [f"Full gap-up (Open ₹{day_open:.2f} > PDH ₹{pdh:.2f}) + OR breakout > ₹{orh:.2f}"]
                confirm_conds = ["Gap remains unfilled above PDH"]
                exit_conds = ["Exit at T1/T2 or if gap fills"]
                inval_conds = [f"Gap fill closing <= PDH ₹{pdh:.2f} or SL ₹{sl:.2f}"]
                reason = f"Full-Gap ORB LONG above ₹{orh:.2f}."
            elif full_gap_dn and cls < orl and cls < pdl and rel_v >= 1.05:
                direction = "SHORT"
                sl = round(min(pdl, orh, cls + 1.5 * a), 2)
                entry_conds = [f"Full gap-down (Open ₹{day_open:.2f} < PDL ₹{pdl:.2f}) + OR breakdown < ₹{orl:.2f}"]
                confirm_conds = ["Gap remains unfilled below PDL"]
                exit_conds = ["MIS exit <= 15:10 IST or gap fill invalidation"]
                inval_conds = [f"Gap fill closing >= PDL ₹{pdl:.2f} or SL ₹{sl:.2f}"]
                reason = f"Full-Gap ORB SHORT below ₹{orl:.2f}."

    # STRAT 08 — Last-Hour / Closing Momentum (Intraday only, NO overnight)
    elif strategy_id == "STRAT_08_LAST_HOUR_MOM":
        if "14:00" <= hhmm <= "14:55":
            if cls > vw and e9 > e21 and cls > prev_cls and rel_v >= 1.15 and 52.0 <= r_val <= 74.0:
                direction = "LONG"
                sl = round(min(cls - 1.0 * a, lo - 0.2 * a), 2)
                entry_conds = [f"Closing-hour trend continuation ({hhmm} IST) above VWAP & EMA9"]
                confirm_conds = [f"RelVol {rel_v:.2f}x, RSI {r_val:.1f}"]
                exit_conds = ["Same-session intraday exit ONLY before 15:10 IST (no overnight)"]
                inval_conds = [f"Loss of VWAP ₹{vw:.2f} or break below SL ₹{sl:.2f}"]
                reason = f"Last-Hour intraday continuation LONG ({hhmm} IST)."
            elif cls < vw and e9 < e21 and cls < prev_cls and rel_v >= 1.15 and 26.0 <= r_val <= 48.0:
                direction = "SHORT"
                sl = round(max(cls + 1.0 * a, hi + 0.2 * a), 2)
                entry_conds = [f"Closing-hour breakdown ({hhmm} IST) below VWAP & EMA9"]
                confirm_conds = [f"RelVol {rel_v:.2f}x, RSI {r_val:.1f}"]
                exit_conds = ["Same-session MIS short exit ONLY before 15:10 IST"]
                inval_conds = [f"Reclaim above VWAP ₹{vw:.2f} or SL ₹{sl:.2f}"]
                reason = f"Last-Hour intraday continuation SHORT ({hhmm} IST)."

    # STRAT 10 — M and W Reversal Patterns (Strictly causal swings + confirmed neckline break)
    elif strategy_id == "STRAT_10_MW_REVERSAL":
        sh_pts, sl_pts = _causal_swings(df["High"], df["Low"], bar_idx, radius=2)
        if len(sh_pts) >= 2:
            i1, p1 = sh_pts[-2]
            i2, p2 = sh_pts[-1]
            if i2 > i1 + 2 and abs(p2 - p1) / max(1.0, p1) <= 0.0045:
                neckline = float(df["Low"].iloc[i1 : i2 + 1].min())
                depth = (max(p1, p2) - neckline) / max(1.0, p1)
                if depth >= 0.004 and prev_cls >= neckline and cls < neckline:
                    direction = "SHORT"
                    sl = round(max(p1, p2), 2)
                    entry_conds = [f"Causal M (Double-Top) at ₹{p1:.2f}/₹{p2:.2f} broke neckline ₹{neckline:.2f}"]
                    confirm_conds = ["Neckline close confirmation strictly on past swings"]
                    exit_conds = ["Target measured move / S/R; MIS exit <= 15:10 IST"]
                    inval_conds = [f"Reclaim above M extreme ₹{sl:.2f}"]
                    reason = f"M Double-Top neckline break SHORT below ₹{neckline:.2f}."
        if direction == "NO_TRADE" and len(sl_pts) >= 2:
            j1, t1 = sl_pts[-2]
            j2, t2 = sl_pts[-1]
            if j2 > j1 + 2 and abs(t2 - t1) / max(1.0, t1) <= 0.0045:
                neckline = float(df["High"].iloc[j1 : j2 + 1].max())
                height = (neckline - min(t1, t2)) / max(1.0, t1)
                if height >= 0.004 and prev_cls <= neckline and cls > neckline:
                    direction = "LONG"
                    sl = round(min(t1, t2), 2)
                    entry_conds = [f"Causal W (Double-Bottom) at ₹{t1:.2f}/₹{t2:.2f} broke neckline ₹{neckline:.2f}"]
                    confirm_conds = ["Neckline close confirmation strictly on past swings"]
                    exit_conds = ["Target measured move / R:R; exit <= 15:10 IST"]
                    inval_conds = [f"Drop below W extreme ₹{sl:.2f}"]
                    reason = f"W Double-Bottom neckline break LONG above ₹{neckline:.2f}."

    # STRAT 11 — Trap / Stop-Hunt Reversal (Objective prior false breakout + reverse close)
    elif strategy_id == "STRAT_11_TRAP_REVERSAL":
        exit_variant = ExitVariant.VARIANT_B_PARTIAL_1R_BE.value
        if bar_idx >= 24:
            ref_hi = float(df["High"].iloc[bar_idx - 22 : bar_idx - 4].max())
            ref_lo = float(df["Low"].iloc[bar_idx - 22 : bar_idx - 4].min())
            recent_hi = float(df["High"].iloc[bar_idx - 4 : bar_idx].max())
            recent_lo = float(df["Low"].iloc[bar_idx - 4 : bar_idx].min())
            if recent_hi > ref_hi and cls < ref_hi and cls < opn and rel_v >= 1.1:
                direction = "SHORT"
                sl = round(max(recent_hi + 0.15 * a, cls + 0.65 * a), 2)
                entry_conds = [f"Bull trap above ₹{ref_hi:.2f} (wick high ₹{recent_hi:.2f}) failed back inside @ ₹{cls:.2f}"]
                confirm_conds = [f"Bearish reversal close on {rel_v:.2f}x volume"]
                exit_conds = ["Target return toward prior range / 2R; MIS exit <= 15:10 IST"]
                inval_conds = [f"New break above false-break high ₹{sl:.2f}"]
                reason = f"Bull-Trap Stop-Hunt reversal SHORT below ₹{ref_hi:.2f}."
            elif recent_lo < ref_lo and cls > ref_lo and cls > opn and rel_v >= 1.1:
                direction = "LONG"
                sl = round(min(recent_lo - 0.15 * a, cls - 0.65 * a), 2)
                entry_conds = [f"Bear trap below ₹{ref_lo:.2f} (wick low ₹{recent_lo:.2f}) failed back inside @ ₹{cls:.2f}"]
                confirm_conds = [f"Bullish reversal close on {rel_v:.2f}x volume"]
                exit_conds = ["Target return toward prior range / 2R; exit <= 15:10 IST"]
                inval_conds = [f"Drop below false-break low ₹{sl:.2f}"]
                reason = f"Bear-Trap Stop-Hunt reversal LONG above ₹{ref_lo:.2f}."

    if direction == "NO_TRADE":
        return {"direction": "NO_TRADE", "reason": reason, "indicators": ind_snap}

    risk_dist = abs(cls - sl)
    if risk_dist <= 0:
        return {"direction": "NO_TRADE", "reason": "Zero risk distance from computed stop.", "indicators": ind_snap}

    t1 = round(cls + rr_mult * risk_dist, 2) if direction == "LONG" else round(max(0.05, cls - rr_mult * risk_dist), 2)
    t2 = round(cls + (rr_mult + 1.05) * risk_dist, 2) if direction == "LONG" else round(max(0.05, cls - (rr_mult + 1.05) * risk_dist), 2)

    return {
        "direction": direction,
        "entry_price": round(cls, 2),
        "entry_zone": [round(cls - 0.15 * a, 2), round(cls + 0.15 * a, 2)],
        "stop_loss": round(sl, 2),
        "targets": [t1, t2],
        "risk_reward": round(abs(t1 - cls) / risk_dist, 2),
        "exit_variant": exit_variant,
        "initial_size_fraction": init_frac,
        "reason": reason,
        "indicators": ind_snap,
        "entry_conditions": entry_conds,
        "confirmation_conditions": confirm_conds,
        "exit_conditions": exit_conds,
        "invalidation_conditions": inval_conds,
    }
