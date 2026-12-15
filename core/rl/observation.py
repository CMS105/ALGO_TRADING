"""
core/rl/observation.py — Causal, validated market observation builder for DHANVIX RL engine.
Enforces strict timestamp slicing (bar_idx), freshness/validation gating via core/market_data,
normalized numeric features, safe missing-value handling, and zero future leakage.
"""

from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from agents.technical_agent import _atr, _ema, _rsi, _session_vwap, _supertrend
from core.market_data import FreshnessStatus, assess_dataframe_quality
from core.storage import IST
from core.strategy_catalogue import SessionBucket, classify_session_bucket
from core.strategy_catalogue_rules import (
    _index_returns_at_ts,
    _opening_range_15m,
    _previous_day_hl_and_day_open,
)
from core.strategy_engine import MarketRegime, classify_detailed_market_regime, classify_market_regime

OBSERVATION_SCHEMA_VERSION = "2.0.0"

MARKET_FEATURE_NAMES: List[str] = [
    "vwap_z",
    "ema9_21_z",
    "ema21_slope_norm",
    "rsi_norm",
    "macd_hist_z",
    "supertrend_dir",
    "atr_pct_norm",
    "rel_volume_z",
    "ret_1bar_z",
    "ret_3bar_z",
    "ret_6bar_z",
    "regime_code",
    "intraday_progress",
    "news_bias_norm",
    "ema5_dist_z",
    "rs_vs_index_15m",
    "session_bucket_code",
    "or_width_pct_norm",
    "gap_from_prev_range_z",
]

CANDIDATE_PORTFOLIO_FEATURE_NAMES: List[str] = [
    "long_candidates_norm",
    "short_candidates_norm",
    "best_candidate_rr_norm",
    "position_side",
    "unrealized_r",
    "exposure_ratio",
    "remaining_risk_ratio",
]

OBSERVATION_FEATURE_NAMES: List[str] = MARKET_FEATURE_NAMES + CANDIDATE_PORTFOLIO_FEATURE_NAMES

OBSERVATION_DIM = len(OBSERVATION_FEATURE_NAMES)

_SESSION_ENCODE = {
    SessionBucket.OPENING.value: 0.0,
    SessionBucket.MORNING.value: 0.33,
    SessionBucket.MIDDAY.value: 0.66,
    SessionBucket.CLOSING.value: 1.0,
    SessionBucket.OFF_SESSION.value: -0.5,
}

_REGIME_ENCODE = {
    MarketRegime.TRENDING_UP.value: 1.0,
    MarketRegime.TRENDING_DOWN.value: -1.0,
    MarketRegime.RANGING.value: 0.0,
    MarketRegime.HIGH_VOLATILITY.value: 0.5,
    MarketRegime.LOW_LIQUIDITY.value: -0.5,
    MarketRegime.UNVERIFIED.value: 0.0,
}


@dataclass
class RLObservation:
    schema_version: str
    symbol: str
    exchange: str
    timeframe: str
    provider: str
    observation_timestamp: Optional[str]
    data_timestamp: Optional[str]
    freshness: str
    validation_status: str
    market_regime: str
    valid: bool
    error: Optional[str] = None
    features: List[float] = field(default_factory=list)
    feature_dict: Dict[str, float] = field(default_factory=dict)
    context: Dict[str, Any] = field(default_factory=dict)

    def to_vector(self) -> np.ndarray:
        if not self.valid or len(self.features) != OBSERVATION_DIM:
            return np.zeros(OBSERVATION_DIM, dtype=np.float32)
        return np.asarray(self.features, dtype=np.float32)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return default if not np.isfinite(f) else f
    except Exception:
        return default


def _parse_news_bias_at_ts(
    news_items: Optional[List[Dict[str, Any]]],
    decision_ts: datetime.datetime,
) -> float:
    """Aggregate normalized news sentiment [-1, 1] strictly for items published <= decision_ts."""
    if not news_items:
        return 0.0
    cutoff_epoch = decision_ts.timestamp()
    signed_sum = 0.0
    weight_sum = 0.0
    for item in news_items:
        ts_ep = item.get("ts_epoch")
        if ts_ep is None:
            continue
        if float(ts_ep) > cutoff_epoch:
            continue  # Strictly reject future news relative to observation bar
        sent = str(item.get("sentiment", "NEUTRAL")).upper()
        strength = max(1.0, min(5.0, float(item.get("strength") or 1.0)))
        sign = 1.0 if sent == "BULLISH" else (-1.0 if sent == "BEARISH" else 0.0)
        signed_sum += sign * strength
        weight_sum += strength
    if weight_sum <= 0:
        return 0.0
    return float(np.clip(signed_sum / max(5.0, weight_sum), -1.0, 1.0))


def precompute_causal_market_features(
    df: pd.DataFrame,
    news_items: Optional[List[Dict[str, Any]]] = None,
    index_df: Optional[pd.DataFrame] = None,
) -> tuple[np.ndarray, List[str], List[Dict[str, Any]]]:
    """
    Shared strictly-causal market feature extractor returning normalized market/strategy features,
    regime labels, and scalar indicator context for every bar i using only bars <= i.
    Never invents missing benchmark or Market Profile values.
    """
    n = len(df)
    opn_arr = df["Open"].to_numpy(dtype=float)
    hi_arr = df["High"].to_numpy(dtype=float)
    lo_arr = df["Low"].to_numpy(dtype=float)
    close_s = df["Close"].astype(float)
    vol_s = df["Volume"].astype(float).clip(lower=0.0)
    vwap = _session_vwap(df)
    ema5 = _ema(close_s, 5)
    ema9 = _ema(close_s, 9)
    ema21 = _ema(close_s, 21)
    macd_line = _ema(close_s, 12) - _ema(close_s, 26)
    macd_hist = macd_line - _ema(macd_line, 9)
    rsi = _rsi(close_s, 14)
    atr = _atr(df, 14)
    st_line, st_dir = _supertrend(df, 10, 3.0)
    avg_vol = vol_s.rolling(20, min_periods=1).mean().replace(0.0, 1.0)

    cls_arr = np.where(np.isfinite(close_s.to_numpy(dtype=float)), close_s.to_numpy(dtype=float), 1.0)
    vol_arr = np.where(np.isfinite(vol_s.to_numpy(dtype=float)), vol_s.to_numpy(dtype=float), 0.0)
    vw_arr = vwap.to_numpy(dtype=float)
    e5_arr = ema5.to_numpy(dtype=float)
    e9_arr = ema9.to_numpy(dtype=float)
    e21_arr = ema21.to_numpy(dtype=float)
    rsi_arr = rsi.to_numpy(dtype=float)
    mh_arr = macd_hist.to_numpy(dtype=float)
    std_arr = st_dir.to_numpy(dtype=float)
    stl_arr = st_line.to_numpy(dtype=float)
    atr_arr = atr.to_numpy(dtype=float)
    avgv_arr = avg_vol.to_numpy(dtype=float)

    # Precompute causal index benchmark returns strictly via searchsorted <= ts_i (unit-safe as_unit("ns"))
    idx_ret3 = np.zeros(n, dtype=float)
    idx_avail = np.zeros(n, dtype=bool)
    dt_index = df.index
    if not isinstance(dt_index, pd.DatetimeIndex):
        dt_index = pd.to_datetime(dt_index)
    if dt_index.tz is None:
        dt_ist = dt_index.tz_localize(IST)
    else:
        dt_ist = dt_index.tz_convert(IST)

    if index_df is not None and not index_df.empty:
        idx_dt = pd.DatetimeIndex(index_df.index)
        if idx_dt.tz is None:
            idx_dt = idx_dt.tz_localize(IST)
        else:
            idx_dt = idx_dt.tz_convert(IST)
        idx_ts_ns = idx_dt.as_unit("ns").asi8
        idx_cls = index_df["Close"].to_numpy(dtype=float)
        df_ts_ns = dt_ist.as_unit("ns").asi8
        pos_arr = np.searchsorted(idx_ts_ns, df_ts_ns, side="right") - 1
        for k in range(n):
            p = int(pos_arr[k])
            if p >= 3 and idx_cls[p - 1] > 0 and idx_cls[p - 3] > 0:
                idx_avail[k] = True
                idx_ret3[k] = (idx_cls[p] / idx_cls[p - 3]) - 1.0

    # Pre-sort news timestamps once for O(1) causal accumulation across chronological bars
    sorted_news: List[tuple[float, float, float]] = []
    if news_items:
        for item in news_items:
            ts_ep = item.get("ts_epoch")
            if ts_ep is None:
                continue
            sent = str(item.get("sentiment", "NEUTRAL")).upper()
            strength = max(1.0, min(5.0, float(item.get("strength") or 1.0)))
            sign = 1.0 if sent == "BULLISH" else (-1.0 if sent == "BEARISH" else 0.0)
            sorted_news.append((float(ts_ep), sign * strength, strength))
        sorted_news.sort(key=lambda x: x[0])

    py_dts = dt_ist.to_pydatetime()
    epoch_arr = np.array([dt.timestamp() for dt in py_dts], dtype=np.float64)

    mat = np.zeros((n, len(MARKET_FEATURE_NAMES)), dtype=np.float32)
    regimes: List[str] = []
    contexts: List[Dict[str, Any]] = []

    prev_date = None
    cur_day_hi: Optional[float] = None
    cur_day_lo: Optional[float] = None
    pdh: Optional[float] = None
    pdl: Optional[float] = None
    day_open = float(opn_arr[0]) if n > 0 else 0.0
    or_hi = -1e18
    or_lo = 1e18
    or_seen = False
    news_ptr = 0
    news_signed_sum = 0.0
    news_weight_sum = 0.0

    for i in range(n):
        idx_ts = py_dts[i]
        d_cur = idx_ts.date()
        hhmm_m = idx_ts.hour * 60 + idx_ts.minute
        if d_cur != prev_date:
            if cur_day_hi is not None and cur_day_lo is not None:
                pdh, pdl = cur_day_hi, cur_day_lo
            prev_date = d_cur
            cur_day_hi = float(hi_arr[i])
            cur_day_lo = float(lo_arr[i])
            day_open = float(opn_arr[i])
            or_hi = -1e18
            or_lo = 1e18
            or_seen = False
        else:
            cur_day_hi = max(float(cur_day_hi), float(hi_arr[i]))
            cur_day_lo = min(float(cur_day_lo), float(lo_arr[i]))

        if 555 <= hhmm_m < 570:  # 09:15 <= hhmm < 09:30
            or_hi = max(or_hi, float(hi_arr[i]))
            or_lo = min(or_lo, float(lo_arr[i]))
            or_seen = True
        or_ready = bool(hhmm_m >= 570 and or_seen)

        cls = max(0.01, float(cls_arr[i]) if np.isfinite(cls_arr[i]) else 1.0)
        vw = float(vw_arr[i]) if np.isfinite(vw_arr[i]) else cls
        e5 = float(e5_arr[i]) if np.isfinite(e5_arr[i]) else cls
        e9 = float(e9_arr[i]) if np.isfinite(e9_arr[i]) else cls
        e21 = float(e21_arr[i]) if np.isfinite(e21_arr[i]) else cls
        p5_raw = e21_arr[i - 5] if i >= 5 else e21_arr[0]
        e21_prev5 = float(p5_raw) if np.isfinite(p5_raw) else e21
        r_val = float(rsi_arr[i]) if np.isfinite(rsi_arr[i]) else 50.0
        m_hist = float(mh_arr[i]) if np.isfinite(mh_arr[i]) else 0.0
        st_d = int(std_arr[i]) if np.isfinite(std_arr[i]) else 1
        st_l = float(stl_arr[i]) if np.isfinite(stl_arr[i]) else cls
        a = max(0.05, float(atr_arr[i]) if np.isfinite(atr_arr[i]) else cls * 0.005)
        vol_i = float(vol_arr[i])
        avg_v = max(1.0, float(avgv_arr[i]) if np.isfinite(avgv_arr[i]) else 1.0)
        rel_v = vol_i / avg_v

        if i < 1:
            regime = MarketRegime.UNVERIFIED.value
        elif vol_i <= 0:
            regime = MarketRegime.LOW_LIQUIDITY.value
        elif (a / cls * 100.0) > 5.0:
            regime = MarketRegime.HIGH_VOLATILITY.value
        else:
            slope = ((e21 - e21_prev5) / max(1e-6, cls)) * 100.0
            if e9 > e21 and cls > e21 and slope >= 0.05:
                regime = MarketRegime.TRENDING_UP.value
            elif e9 < e21 and cls < e21 and slope <= -0.05:
                regime = MarketRegime.TRENDING_DOWN.value
            else:
                regime = MarketRegime.RANGING.value

        sess_b = classify_session_bucket(idx_ts)
        atr_pct = (a / cls) * 100.0
        atr_rel = max(0.0005, a / cls)
        c_m1 = max(0.01, float(cls_arr[max(0, i - 1)]))
        c_m3 = max(0.01, float(cls_arr[max(0, i - 3)]))
        c_m6 = max(0.01, float(cls_arr[max(0, i - 6)]))
        ret_1 = ((cls / c_m1) - 1.0) / atr_rel
        stk_r3_raw = (cls / c_m3) - 1.0
        ret_3 = stk_r3_raw / atr_rel
        ret_6 = ((cls / c_m6) - 1.0) / atr_rel
        intraday_progress = float(np.clip((hhmm_m - 555) / 375.0, 0.0, 1.0))

        ep_i = epoch_arr[i]
        while news_ptr < len(sorted_news) and sorted_news[news_ptr][0] <= ep_i:
            news_signed_sum += sorted_news[news_ptr][1]
            news_weight_sum += sorted_news[news_ptr][2]
            news_ptr += 1
        news_bias = float(np.clip(news_signed_sum / max(5.0, news_weight_sum), -1.0, 1.0)) if news_weight_sum > 0 else 0.0

        rs_15_z = float(np.clip((stk_r3_raw - idx_ret3[i]) / atr_rel, -4.0, 4.0)) if idx_avail[i] else 0.0
        or_width_norm = float(np.clip(((or_hi - or_lo) / cls * 100.0) / 2.0, 0.0, 3.0)) if or_ready else 0.0
        if pdh is not None and pdl is not None:
            gap_raw = (day_open - pdh) if day_open > pdh else ((day_open - pdl) if day_open < pdl else 0.0)
            gap_z = float(np.clip(gap_raw / a, -4.0, 4.0))
        else:
            gap_z = 0.0

        mat[i] = [
            round(float(np.clip((cls - vw) / a, -4.0, 4.0)), 4),
            round(float(np.clip((e9 - e21) / a, -4.0, 4.0)), 4),
            round(float(np.clip(((e21 - e21_prev5) / cls) * 1000.0, -3.0, 3.0)), 4),
            round(float(np.clip((r_val - 50.0) / 25.0, -2.0, 2.0)), 4),
            round(float(np.clip(m_hist / a, -3.0, 3.0)), 4),
            float(1.0 if st_d >= 1 else -1.0),
            round(float(np.clip(atr_pct / 2.0, 0.0, 3.0)), 4),
            round(float(np.clip(rel_v - 1.0, -1.5, 4.0)), 4),
            round(float(np.clip(ret_1, -4.0, 4.0)), 4),
            round(float(np.clip(ret_3, -4.0, 4.0)), 4),
            round(float(np.clip(ret_6, -4.0, 4.0)), 4),
            float(_REGIME_ENCODE.get(regime, 0.0)),
            round(intraday_progress, 4),
            round(news_bias, 4),
            round(float(np.clip((cls - e5) / a, -4.0, 4.0)), 4),
            round(rs_15_z, 4),
            float(_SESSION_ENCODE.get(sess_b, 0.0)),
            round(or_width_norm, 4),
            round(gap_z, 4),
        ]
        regimes.append(regime)
        contexts.append({
            "close": round(cls, 2),
            "vwap": round(vw, 2),
            "ema5": round(e5, 2),
            "ema9": round(e9, 2),
            "ema21": round(e21, 2),
            "rsi14": round(r_val, 1),
            "atr14": round(a, 2),
            "rel_volume": round(rel_v, 2),
            "volume": int(vol_i),
            "supertrend_dir": st_d,
            "supertrend_line": round(st_l, 2),
            "session_bucket": sess_b,
            "feature_availability": {
                "index_benchmark": bool(idx_avail[i]),
                "opening_range": bool(or_ready),
                "prior_day_hl": bool(pdh is not None and pdl is not None),
                "market_profile": False,
                "order_book_l2": False,
            },
        })

    return mat, regimes, contexts


def assemble_state_vector(
    market_row: np.ndarray,
    position_side: Optional[str] = None,
    unrealized_r: float = 0.0,
    capital_inr: float = 100_000.0,
    position_exposure_inr: float = 0.0,
    daily_pnl_inr: float = 0.0,
    daily_loss_cap_pct: float = 2.5,
    candidate_summary: Optional[Dict[str, float]] = None,
) -> List[float]:
    cs = candidate_summary or {}
    long_norm = float(np.clip(float(cs.get("long_eligible", cs.get("long_count", 0))) / 5.0, 0.0, 1.0))
    short_norm = float(np.clip(float(cs.get("short_eligible", cs.get("short_count", 0))) / 5.0, 0.0, 1.0))
    best_rr_norm = float(np.clip(float(cs.get("best_rr", 0.0)) / 4.0, 0.0, 1.0))

    pos_side_val = 1.0 if position_side == "LONG" else (-1.0 if position_side == "SHORT" else 0.0)
    unr_r_val = float(np.clip(unrealized_r if position_side in ("LONG", "SHORT") else 0.0, -3.0, 5.0))
    cap_safe = max(1.0, float(capital_inr))
    exposure_ratio = float(np.clip(position_exposure_inr / cap_safe, 0.0, 2.0))
    loss_cap_inr = max(1.0, cap_safe * (float(daily_loss_cap_pct) / 100.0))
    remaining_risk_ratio = float(np.clip(1.0 + (daily_pnl_inr / loss_cap_inr), -1.0, 1.0))
    return [float(x) for x in market_row] + [
        round(long_norm, 4),
        round(short_norm, 4),
        round(best_rr_norm, 4),
        pos_side_val,
        round(unr_r_val, 4),
        round(exposure_ratio, 4),
        round(remaining_risk_ratio, 4),
    ]


def build_market_observation(
    df: Optional[pd.DataFrame],
    symbol: str,
    exchange: str = "NSE",
    timeframe: str = "5m",
    provider: str = "yfinance",
    bar_idx: Optional[int] = None,
    now_dt: Optional[datetime.datetime] = None,
    is_market_open: Optional[bool] = None,
    news_items: Optional[List[Dict[str, Any]]] = None,
    index_df: Optional[pd.DataFrame] = None,
    candidate_summary: Optional[Dict[str, float]] = None,
    position_side: Optional[str] = None,
    unrealized_r: float = 0.0,
    capital_inr: float = 100_000.0,
    position_exposure_inr: float = 0.0,
    daily_pnl_inr: float = 0.0,
    daily_loss_cap_pct: float = 2.5,
    trades_today: int = 0,
    min_bars: int = 30,
) -> RLObservation:
    """
    Build a strictly causal normalized observation using ONLY candles <= bar_idx.
    Rejects missing, non-chronological, invalid, or stale observations cleanly.
    """
    sym = str(symbol or "").upper().strip()
    ex = str(exchange or "NSE").upper().strip()
    tf = str(timeframe or "5m").lower().strip()

    if df is None or df.empty:
        return RLObservation(
            schema_version=OBSERVATION_SCHEMA_VERSION,
            symbol=sym, exchange=ex, timeframe=tf, provider=provider,
            observation_timestamp=None, data_timestamp=None,
            freshness=FreshnessStatus.MISSING.value, validation_status="EMPTY",
            market_regime=MarketRegime.UNVERIFIED.value, valid=False,
            error="Market DataFrame is empty or missing.",
        )

    end_pos = len(df) - 1 if bar_idx is None else int(bar_idx)
    if end_pos < 0 or end_pos >= len(df):
        return RLObservation(
            schema_version=OBSERVATION_SCHEMA_VERSION,
            symbol=sym, exchange=ex, timeframe=tf, provider=provider,
            observation_timestamp=None, data_timestamp=None,
            freshness=FreshnessStatus.INVALID.value, validation_status="INVALID_INDEX",
            market_regime=MarketRegime.UNVERIFIED.value, valid=False,
            error=f"bar_idx {end_pos} out of range for {len(df)} bars.",
        )

    df_causal = df.iloc[: end_pos + 1]
    idx_ts = pd.Timestamp(df_causal.index[-1]).to_pydatetime()
    idx_ts = idx_ts.replace(tzinfo=IST) if idx_ts.tzinfo is None else idx_ts.astimezone(IST)
    ref_dt = now_dt if now_dt is not None else idx_ts
    ref_dt = ref_dt.replace(tzinfo=IST) if ref_dt.tzinfo is None else ref_dt.astimezone(IST)

    quality = assess_dataframe_quality(
        df_causal, symbol=sym, exchange=ex, timeframe=tf,
        provider=provider, now_dt=ref_dt, is_market_open=is_market_open,
    )
    if quality.validation_status != "OK" or quality.freshness in (
        FreshnessStatus.MISSING.value, FreshnessStatus.INVALID.value, FreshnessStatus.STALE.value,
    ):
        return RLObservation(
            schema_version=OBSERVATION_SCHEMA_VERSION,
            symbol=sym, exchange=ex, timeframe=tf, provider=provider,
            observation_timestamp=idx_ts.isoformat(timespec="seconds"),
            data_timestamp=quality.source_timestamp,
            freshness=quality.freshness, validation_status=quality.validation_status,
            market_regime=MarketRegime.UNVERIFIED.value, valid=False,
            error=quality.error or f"Data rejected: freshness={quality.freshness}, status={quality.validation_status}",
        )

    if len(df_causal) < int(min_bars):
        return RLObservation(
            schema_version=OBSERVATION_SCHEMA_VERSION,
            symbol=sym, exchange=ex, timeframe=tf, provider=provider,
            observation_timestamp=idx_ts.isoformat(timespec="seconds"),
            data_timestamp=quality.source_timestamp,
            freshness=quality.freshness, validation_status="INSUFFICIENT_HISTORY",
            market_regime=MarketRegime.UNVERIFIED.value, valid=False,
            error=f"Insufficient causal bars ({len(df_causal)} < {min_bars} minimum).",
        )

    mat, regimes, contexts = precompute_causal_market_features(
        df_causal,
        news_items=news_items,
        index_df=index_df.loc[index_df.index <= df_causal.index[-1]] if (index_df is not None and not index_df.empty) else None,
    )
    feat_vec = assemble_state_vector(
        mat[-1],
        position_side=position_side,
        unrealized_r=unrealized_r,
        capital_inr=capital_inr,
        position_exposure_inr=position_exposure_inr,
        daily_pnl_inr=daily_pnl_inr,
        daily_loss_cap_pct=daily_loss_cap_pct,
        candidate_summary=candidate_summary,
    )
    feat_dict = {name: feat_vec[k] for k, name in enumerate(OBSERVATION_FEATURE_NAMES)}
    ctx = dict(contexts[-1])
    try:
        close_s = df_causal["Close"].astype(float)
        _, det_reg, reg_diag = classify_detailed_market_regime(
            df_causal,
            len(df_causal) - 1,
            _ema(close_s, 9),
            _ema(close_s, 21),
            _atr(df_causal, 14),
            float(ctx.get("rel_volume") or 1.0),
            rsi=_rsi(close_s, 14),
        )
    except Exception:
        det_reg, reg_diag = regimes[-1], {}
    ctx.update({
        "detailed_regime": det_reg,
        "regime_diagnostics": reg_diag,
        "trades_today": int(trades_today),
        "daily_pnl_inr": round(float(daily_pnl_inr), 2),
        "capital_inr": round(max(1.0, float(capital_inr)), 2),
    })

    return RLObservation(
        schema_version=OBSERVATION_SCHEMA_VERSION,
        symbol=sym, exchange=ex, timeframe=tf, provider=provider,
        observation_timestamp=idx_ts.isoformat(timespec="seconds"),
        data_timestamp=quality.source_timestamp,
        freshness=quality.freshness, validation_status=quality.validation_status,
        market_regime=regimes[-1], valid=True, error=None,
        features=feat_vec, feature_dict=feat_dict, context=ctx,
    )
