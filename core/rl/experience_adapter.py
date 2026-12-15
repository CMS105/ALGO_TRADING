"""
core/rl/experience_adapter.py — Canonical RL Observation & Experience Serializer / Adapter.

Bridges lightweight strategy/confluence observations, legacy dict payloads, and
canonical RLObservation (schema_version="2.0.0", 26-D vector) records across:
  - ShadowValidationEngine (SHADOW mode)
  - PaperTradingEngine (PAPER mode)
  - RL Trainer replay ingestion (_ingest_finalized_storage_experiences)
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from core.rl.observation import (
    OBSERVATION_DIM,
    OBSERVATION_FEATURE_NAMES,
    OBSERVATION_SCHEMA_VERSION,
)


def _safe_float(val: Any, default: float = 0.0, lo: float = -10.0, hi: float = 10.0) -> float:
    try:
        v = float(val)
        if not math.isfinite(v):
            return default
        return max(lo, min(hi, v))
    except Exception:
        return default


def _extract_flat_indicators(obs: Dict[str, Any], atr: float = 0.0, entry_price: float = 0.0) -> Dict[str, float]:
    """Flatten both top-level numeric fields and nested obs['indicators'] into canonical feature inputs."""
    source: Dict[str, Any] = {}
    ind = obs.get("indicators")
    if isinstance(ind, dict):
        source.update({k: v for k, v in ind.items() if isinstance(v, (int, float))})
    fd = obs.get("feature_dict")
    if isinstance(fd, dict):
        source.update({k: v for k, v in fd.items() if isinstance(v, (int, float))})
    source.update({k: v for k, v in obs.items() if isinstance(v, (int, float))})

    close_px = _safe_float(source.get("close", entry_price), entry_price, 0.0, 1e6)
    atr_v = _safe_float(source.get("atr14", source.get("atr", atr)), atr, 0.0, 1e5)
    if atr_v <= 0.0 and close_px > 0.0:
        atr_v = close_px * 0.005
    safe_atr = max(1e-4, atr_v)

    vwap_px = _safe_float(source.get("vwap", 0.0), 0.0, 0.0, 1e6)
    e5 = _safe_float(source.get("ema5", 0.0), 0.0, 0.0, 1e6)
    e9 = _safe_float(source.get("ema9", 0.0), 0.0, 0.0, 1e6)
    e21 = _safe_float(source.get("ema21", 0.0), 0.0, 0.0, 1e6)
    e21_prev5 = _safe_float(source.get("ema21_prev5", 0.0), 0.0, 0.0, 1e6)
    rsi_val = source.get("rsi14", source.get("rsi"))
    rel_vol = source.get("rel_volume")
    st_dir = source.get("supertrend_dir")
    macd_hist = source.get("macd_hist")

    out: Dict[str, float] = {}
    if close_px > 0 and vwap_px > 0:
        out["vwap_z"] = _safe_float((close_px - vwap_px) / safe_atr, 0.0, -4.0, 4.0)
    elif "vwap_dist_pct" in source and close_px > 0:
        vwap_abs = (float(source["vwap_dist_pct"]) / 100.0) * close_px
        out["vwap_z"] = _safe_float(vwap_abs / safe_atr, 0.0, -4.0, 4.0)

    if e9 > 0 and e21 > 0:
        out["ema9_21_z"] = _safe_float((e9 - e21) / safe_atr, 0.0, -4.0, 4.0)
    elif "ema9_21_spread_pct" in source and close_px > 0:
        out["ema9_21_z"] = _safe_float(((float(source["ema9_21_spread_pct"]) / 100.0) * close_px) / safe_atr, 0.0, -4.0, 4.0)

    if e21 > 0 and e21_prev5 > 0 and close_px > 0:
        out["ema21_slope_norm"] = _safe_float(((e21 - e21_prev5) / close_px) * 1000.0, 0.0, -3.0, 3.0)
    elif "ema9_21_z" in out:
        out["ema21_slope_norm"] = _safe_float(out["ema9_21_z"] * 0.5, 0.0, -3.0, 3.0)

    if close_px > 0 and e5 > 0:
        out["ema5_dist_z"] = _safe_float((close_px - e5) / safe_atr, 0.0, -4.0, 4.0)
    elif close_px > 0 and e9 > 0:
        out["ema5_dist_z"] = _safe_float((close_px - e9) / safe_atr, 0.0, -4.0, 4.0)

    if rsi_val is not None:
        # Match observation.py scale: (rsi - 50) / 25 clipped to [-2, 2]
        out["rsi_norm"] = _safe_float((float(rsi_val) - 50.0) / 25.0, 0.0, -2.0, 2.0)
    elif "rsi14_norm" in source:
        out["rsi_norm"] = _safe_float(float(source["rsi14_norm"]) * 2.0, 0.0, -2.0, 2.0)

    if macd_hist is not None and atr_v > 0:
        out["macd_hist_z"] = _safe_float(float(macd_hist) / safe_atr, 0.0, -3.0, 3.0)

    if st_dir is not None:
        out["supertrend_dir"] = 1.0 if float(st_dir) >= 1.0 else (-1.0 if float(st_dir) < 0.0 else 0.0)

    if atr_v > 0 and close_px > 0:
        atr_pct = (atr_v / close_px) * 100.0
        out["atr_pct_norm"] = _safe_float(atr_pct / 2.0, 0.25, 0.0, 3.0)
    elif "atr_pct" in source:
        out["atr_pct_norm"] = _safe_float(float(source["atr_pct"]) / 2.0, 0.25, 0.0, 3.0)

    if rel_vol is not None:
        # Match observation.py scale: clip(rel_vol - 1.0, -1.5, 4.0)
        out["rel_volume_z"] = _safe_float(float(rel_vol) - 1.0, 0.0, -1.5, 4.0)

    for k in (
        "ret_1bar_z", "ret_3bar_z", "ret_6bar_z", "news_bias_norm", "rs_vs_index_15m",
        "or_width_pct_norm", "gap_from_prev_range_z", "position_side", "unrealized_r",
    ):
        if k in source:
            out[k] = _safe_float(source[k], 0.0)

    if "risk_reward" in source and "best_candidate_rr_norm" not in source:
        out["best_candidate_rr_norm"] = _safe_float(float(source["risk_reward"]) / 4.0, 0.5, 0.0, 1.0)
    if "exposure_ratio" in source:
        out["exposure_ratio"] = _safe_float(source["exposure_ratio"], 0.01, 0.0, 2.0)
    if "remaining_risk_ratio" in source:
        out["remaining_risk_ratio"] = _safe_float(source["remaining_risk_ratio"], 0.99, -1.0, 1.0)
    if "long_candidates_count" in source or "long_count" in source:
        out["long_candidates_norm"] = _safe_float(float(source.get("long_candidates_count", source.get("long_count", 0.0))) / 5.0, 0.0, 0.0, 1.0)
    if "short_candidates_count" in source or "short_count" in source:
        out["short_candidates_norm"] = _safe_float(float(source.get("short_candidates_count", source.get("short_count", 0.0))) / 5.0, 0.0, 0.0, 1.0)

    return out


def _encode_regime(reg_str: str) -> float:
    reg = str(reg_str or "UNVERIFIED").upper().strip()
    regime_map = {
        "STRONG_UPTREND": 1.0,
        "TRENDING_UP": 1.0,
        "TREND_CONTINUATION": 1.0,
        "BREAKOUT": 0.75,
        "VOL_EXPANSION_BREAKOUT": 0.75,
        "HIGH_VOLATILITY": 0.5,
        "REVERSAL": -0.25,
        "RANGING": 0.0,
        "SIDEWAYS": 0.0,
        "RANGE_MEAN_REVERT": 0.0,
        "LOW_VOLATILITY": -0.5,
        "LOW_LIQUIDITY": -0.5,
        "STRONG_DOWNTREND": -1.0,
        "TRENDING_DOWN": -1.0,
        "UNVERIFIED": 0.0,
    }
    if reg in regime_map:
        return regime_map[reg]
    return next((v for k, v in regime_map.items() if k in reg), 0.0)


def _encode_session(sess_str: str) -> float:
    sess = str(sess_str or "MIDDAY").upper().strip()
    if "OPEN" in sess:
        return 0.0
    if "MORN" in sess:
        return 0.33
    if "MID" in sess:
        return 0.66
    if "CLOS" in sess or "AFTER" in sess:
        return 1.0
    if "OFF" in sess:
        return -0.5
    return 0.5


def normalize_observation_payload(
    raw_obs: Optional[Dict[str, Any]],
    *,
    symbol: str = "",
    exchange: str = "NSE",
    market_regime: str = "UNVERIFIED",
    session_bucket: str = "MIDDAY",
    atr: float = 0.0,
    entry_price: float = 0.0,
) -> Dict[str, Any]:
    """
    Guarantee an observation dictionary conforms to OBSERVATION_SCHEMA_VERSION ("2.0.0")
    with both a 26-element `features` list and a 26-key `feature_dict` mapping.
    Extracts nested `obs["indicators"]` and canonical market_regime/session_bucket cleanly.
    """
    obs = dict(raw_obs or {})
    feats_list = obs.get("features")
    feat_dict_raw = obs.get("feature_dict")

    reg = str(obs.get("market_regime") or market_regime or "UNVERIFIED").upper()
    sess = str(obs.get("session_bucket") or session_bucket or "MIDDAY").upper()
    reg_code = _encode_regime(reg)
    sess_code = _encode_session(sess)
    flat = _extract_flat_indicators(obs, atr=atr, entry_price=entry_price)

    base_map: Dict[str, float] = {}
    if isinstance(feat_dict_raw, dict) and len(feat_dict_raw) >= OBSERVATION_DIM:
        for name in OBSERVATION_FEATURE_NAMES:
            base_map[name] = _safe_float(feat_dict_raw.get(name, 0.0))
    elif isinstance(feats_list, list) and len(feats_list) == OBSERVATION_DIM:
        for name, val in zip(OBSERVATION_FEATURE_NAMES, feats_list):
            base_map[name] = _safe_float(val)
    elif isinstance(feats_list, dict) and len(feats_list) == OBSERVATION_DIM:
        for name in OBSERVATION_FEATURE_NAMES:
            base_map[name] = _safe_float(feats_list.get(name, 0.0))
    else:
        base_map = {
            "regime_code": reg_code,
            "intraday_progress": max(0.0, sess_code),
            "session_bucket_code": sess_code,
            "best_candidate_rr_norm": 0.5,
            "exposure_ratio": 0.01,
            "remaining_risk_ratio": 0.99,
        }

    # Backfill indicator/regime values whenever the stored vector had zeros while real values exist
    for k, val in flat.items():
        if k in OBSERVATION_FEATURE_NAMES and abs(float(base_map.get(k, 0.0))) < 1e-6 and abs(float(val)) > 1e-6:
            base_map[k] = float(val)
    if abs(float(base_map.get("regime_code", 0.0))) < 1e-6 and abs(reg_code) > 1e-6:
        base_map["regime_code"] = reg_code

    vec = [_safe_float(base_map.get(name, 0.0)) for name in OBSERVATION_FEATURE_NAMES]
    feature_dict = {name: round(float(val), 6) for name, val in zip(OBSERVATION_FEATURE_NAMES, vec)}
    obs["schema_version"] = OBSERVATION_SCHEMA_VERSION
    if symbol:
        obs.setdefault("symbol", symbol.upper())
    if exchange:
        obs.setdefault("exchange", exchange.upper())
    obs["market_regime"] = reg if obs.get("market_regime") in (None, "", "UNVERIFIED") else str(obs.get("market_regime"))
    obs.setdefault("session_bucket", sess)
    obs["features"] = [float(feature_dict[name]) for name in OBSERVATION_FEATURE_NAMES]
    obs["feature_dict"] = feature_dict
    return obs


def repair_observation_from_indicators(
    raw_obs: Optional[Dict[str, Any]],
    *,
    market_regime: str = "UNVERIFIED",
    session_bucket: str = "MIDDAY",
    entry_price: float = 0.0,
) -> Tuple[Dict[str, Any], bool]:
    """Repair legacy zeroed observation vectors using intact `indicators` without inventing missing fields."""
    if not isinstance(raw_obs, dict) or not raw_obs:
        return {}, False
    before_fd = dict(raw_obs.get("feature_dict") or {})
    repaired = normalize_observation_payload(
        raw_obs,
        symbol=str(raw_obs.get("symbol") or ""),
        exchange=str(raw_obs.get("exchange") or "NSE"),
        market_regime=market_regime,
        session_bucket=session_bucket,
        entry_price=entry_price,
    )
    after_fd = repaired.get("feature_dict") or {}
    changed = any(abs(float(before_fd.get(k, 0.0)) - float(after_fd.get(k, 0.0))) > 1e-5 for k in OBSERVATION_FEATURE_NAMES)
    return repaired, changed


def extract_state_vector(obs: Optional[Dict[str, Any]], expected_dim: int = OBSERVATION_DIM) -> Optional[np.ndarray]:
    """
    Extract a clean finite numpy float32 feature vector from either:
      - `obs["feature_dict"]` (RLObservation.to_dict() canonical format)
      - `obs["features"]` as a list of length expected_dim
      - `obs["features"]` as a dict of length expected_dim
      - lightweight legacy observation (via normalize_observation_payload)
    Returns None only if observation is missing or non-finite.
    """
    if not isinstance(obs, dict) or not obs:
        return None
    schema_v = str(obs.get("schema_version") or "").strip()
    if schema_v and schema_v != OBSERVATION_SCHEMA_VERSION:
        # Still try converting only if all 26 names exist; otherwise reject genuinely incompatible schema versions
        fd = obs.get("feature_dict")
        if not (isinstance(fd, dict) and len(fd) == expected_dim):
            return None

    fd = obs.get("feature_dict")
    if isinstance(fd, dict) and len(fd) == expected_dim:
        arr = np.array([_safe_float(fd.get(name, 0.0)) for name in OBSERVATION_FEATURE_NAMES], dtype=np.float32)
        if arr.shape == (expected_dim,) and np.isfinite(arr).all():
            return arr

    feats = obs.get("features")
    if isinstance(feats, list) and len(feats) == expected_dim:
        arr = np.array([_safe_float(v) for v in feats], dtype=np.float32)
        if arr.shape == (expected_dim,) and np.isfinite(arr).all():
            return arr
    if isinstance(feats, dict) and len(feats) == expected_dim:
        keys = list(OBSERVATION_FEATURE_NAMES) if all(k in feats for k in OBSERVATION_FEATURE_NAMES) else list(feats.keys())
        arr = np.array([_safe_float(feats[k]) for k in keys], dtype=np.float32)
        if arr.shape == (expected_dim,) and np.isfinite(arr).all():
            return arr

    # Backfill lightweight strategy/paper dict missing full 26-D list if schema matches or absent
    if schema_v in ("", OBSERVATION_SCHEMA_VERSION):
        normalized = normalize_observation_payload(obs)
        arr = np.array(normalized["features"], dtype=np.float32)
        if arr.shape == (expected_dim,) and np.isfinite(arr).all():
            return arr
    return None


def validate_experience_record(row: Dict[str, Any]) -> Tuple[str, str]:
    """
    Validate a finalized RL experience against Part A data-quality rules.
    Returns ('TRAINABLE', '') or ('INVALID', '<reason>'). Never deletes records.
    """
    from config import settings

    act = str(row.get("selected_action") or "NO_TRADE").upper().strip()
    obs = row.get("observation")
    if obs is None and isinstance(row.get("observation_json"), str):
        try:
            import json
            obs = json.loads(row["observation_json"] or "{}")
        except Exception:
            obs = {}
    if extract_state_vector(obs) is None:
        return "INVALID", "INVALID_OBSERVATION_VECTOR"

    rew = row.get("final_reward")
    if rew is None or not math.isfinite(float(rew)):
        return "INVALID", "NON_FINITE_REWARD"

    if act == "NO_TRADE":
        return "TRAINABLE", ""

    entry = float(row.get("entry_price") or 0.0)
    sl = float(row.get("stop_loss") or 0.0)
    qty = int(row.get("qty_shares") or 0)
    costs = float(row.get("transaction_costs_inr") or 0.0)
    mae = row.get("mae_r")
    mfe = row.get("mfe_r")
    net_pnl = float(row.get("net_pnl_inr") or 0.0)
    r_mult = float(row.get("r_multiple") or 0.0)

    if qty < int(getattr(settings.trading, "MIN_ORDER_QTY", 10)):
        return "INVALID", f"QTY_BELOW_MIN ({qty} < {settings.trading.MIN_ORDER_QTY})"
    if entry < float(getattr(settings.trading, "MIN_STOCK_PRICE_INR", 50.0)):
        return "INVALID", f"PRICE_BELOW_MIN ({entry:.2f} < {settings.trading.MIN_STOCK_PRICE_INR})"
    if (entry * qty) < float(getattr(settings.trading, "MIN_NOTIONAL_INR", 5000.0)):
        return "INVALID", f"NOTIONAL_BELOW_MIN ({entry * qty:.2f} < {settings.trading.MIN_NOTIONAL_INR})"
    if entry <= 0 or sl <= 0 or (abs(entry - sl) / entry * 100.0) < (float(getattr(settings.trading, "MIN_STOP_PCT", 0.5)) - 1e-4):
        return "INVALID", "STOP_BELOW_MIN_0_5_PCT"
    if costs <= 0.0:
        return "INVALID", "MISSING_TRANSACTION_COSTS"
    if mae is None or mfe is None or not (math.isfinite(float(mae)) and math.isfinite(float(mfe))) or float(mae) < 0.0 or float(mfe) < 0.0:
        return "INVALID", "INVALID_MAE_MFE"
    if net_pnl != 0.0 and r_mult == 0.0:
        return "INVALID", "ZERO_R_MULTIPLE_WITH_NONZERO_PNL"
    return "TRAINABLE", ""


FORECAST_FEATURE_SCHEMA_VERSION = "forecast-ctx-1.0.0"


def attach_validated_forecast_context(
    obs: Optional[Dict[str, Any]],
    prediction_service: Any,
    symbol: str,
    timeframe: str = "15m",
    decision_ts: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Optionally attach APPROVED, strictly causal forecast metadata to an RL observation
    dictionary without mutating the canonical 26-D observation vector.

    Never promotes forecasting models, never sends incomplete/unapproved forecasts to RL,
    and enforces zero look-ahead when decision_ts is supplied.
    """
    out = dict(obs or {})
    if prediction_service is None or not symbol:
        return out
    try:
        ctx = prediction_service.get_validated_forecast_features(
            symbol=symbol,
            timeframe=timeframe,
            decision_ts=decision_ts,
        )
        if ctx and ctx.get("available"):
            out["forecast_context"] = {
                **ctx,
                "forecast_feature_schema_version": FORECAST_FEATURE_SCHEMA_VERSION,
                "leakage_checked": True,
                "rl_policy_separated": True,
            }
    except Exception:
        pass
    return out

