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


def normalize_observation_payload(
    raw_obs: Optional[Dict[str, Any]],
    *,
    symbol: str = "",
    exchange: str = "NSE",
    market_regime: str = "UNVERIFIED",
    session_bucket: str = "MID_SESSION",
    atr: float = 0.0,
    entry_price: float = 0.0,
) -> Dict[str, Any]:
    """
    Guarantee an observation dictionary conforms to OBSERVATION_SCHEMA_VERSION ("2.0.0")
    with both a 26-element `features` list and a 26-key `feature_dict` mapping.
    Preserves all caller metadata while deterministically backfilling missing dims.
    """
    obs = dict(raw_obs or {})
    feats_list = obs.get("features")
    feat_dict_raw = obs.get("feature_dict")

    vec: List[float] = []
    if isinstance(feat_dict_raw, dict) and len(feat_dict_raw) >= OBSERVATION_DIM:
        vec = [_safe_float(feat_dict_raw.get(name, 0.0)) for name in OBSERVATION_FEATURE_NAMES]
    elif isinstance(feats_list, list) and len(feats_list) == OBSERVATION_DIM:
        vec = [_safe_float(v) for v in feats_list]
    elif isinstance(feats_list, dict) and len(feats_list) == OBSERVATION_DIM:
        vec = [_safe_float(feats_list.get(name, 0.0)) for name in OBSERVATION_FEATURE_NAMES]
    else:
        # Map lightweight StrategySetup.rl_observation or Confluence indicator summary -> 26-D vector
        source = dict(feat_dict_raw) if isinstance(feat_dict_raw, dict) else {}
        source.update({k: v for k, v in obs.items() if isinstance(v, (int, float))})
        rsi_val = source.get("rsi", source.get("rsi14"))
        rsi_norm = _safe_float((float(rsi_val) - 50.0) / 50.0, 0.0, -1.0, 1.0) if rsi_val is not None else _safe_float(source.get("rsi14_norm", 0.0))
        atr_pct = (atr / entry_price * 100.0) if (atr > 0 and entry_price > 0) else _safe_float(source.get("atr_pct", 0.5), 0.5, 0.0, 10.0)
        rel_vol = _safe_float(source.get("rel_volume", 1.0), 1.0, 0.0, 10.0)
        vwap_dist = _safe_float(source.get("vwap_dist_pct", 0.0), 0.0, -5.0, 5.0)
        ema_spread = _safe_float(source.get("ema9_21_spread_pct", 0.0), 0.0, -5.0, 5.0)
        sess = str(obs.get("session_bucket") or session_bucket or "MID_SESSION").upper()
        reg = str(obs.get("market_regime") or market_regime or "UNVERIFIED").upper()

        regime_map = {
            "TREND_CONTINUATION": 1.0,
            "VOL_EXPANSION_BREAKOUT": 0.7,
            "RANGE_MEAN_REVERT": -0.3,
            "LOW_LIQUIDITY": -0.8,
            "UNVERIFIED": 0.0,
        }
        sess_code = 0.25 if "OPEN" in sess else 0.5 if "MORNING" in sess else 0.75 if "MID" in sess else 1.0 if ("AFTER" in sess or "CLOSE" in sess) else 0.0
        reg_code = next((v for k, v in regime_map.items() if k in reg), 0.0)

        heuristic_map = {
            "vwap_z": vwap_dist,
            "ema9_21_z": ema_spread,
            "ema21_slope_norm": _safe_float(source.get("ema21_slope_norm", ema_spread * 0.5)),
            "rsi_norm": rsi_norm,
            "macd_hist_z": _safe_float(source.get("macd_hist_z", 0.0)),
            "supertrend_dir": _safe_float(source.get("supertrend_dir", 0.0), 0.0, -1.0, 1.0),
            "atr_pct_norm": atr_pct,
            "rel_volume_z": _safe_float(math.log1p(max(0.0, rel_vol)), 0.0, 0.0, 3.0),
            "ret_1bar_z": _safe_float(source.get("ret_1bar_z", 0.0)),
            "ret_3bar_z": _safe_float(source.get("ret_3bar_z", 0.0)),
            "ret_6bar_z": _safe_float(source.get("ret_6bar_z", 0.0)),
            "regime_code": reg_code,
            "intraday_progress": sess_code,
            "news_bias_norm": _safe_float(source.get("news_bias_norm", 0.0), 0.0, -1.0, 1.0),
            "ema5_dist_z": _safe_float(source.get("ema5_dist_z", ema_spread * 0.4)),
            "rs_vs_index_15m": _safe_float(source.get("rs_vs_index_15m", 0.0)),
            "session_bucket_code": sess_code,
            "or_width_pct_norm": _safe_float(source.get("or_width_pct_norm", atr_pct * 0.8)),
            "gap_from_prev_range_z": _safe_float(source.get("gap_from_prev_range_z", 0.0)),
            "long_candidates_norm": _safe_float(source.get("long_candidates_count", source.get("long_count", 0.0)), 0.0, 0.0, 10.0),
            "short_candidates_norm": _safe_float(source.get("short_candidates_count", source.get("short_count", 0.0)), 0.0, 0.0, 10.0),
            "best_candidate_rr_norm": _safe_float(source.get("risk_reward", source.get("best_candidate_rr_norm", 2.0)), 2.0, 0.0, 10.0),
            "position_side": _safe_float(source.get("position_side", 0.0), 0.0, -1.0, 1.0),
            "unrealized_r": _safe_float(source.get("unrealized_r", 0.0)),
            "exposure_ratio": _safe_float(source.get("exposure_ratio", 0.01), 0.01, 0.0, 1.0),
            "remaining_risk_ratio": _safe_float(source.get("remaining_risk_ratio", 0.99), 0.99, 0.0, 1.0),
        }
        vec = [
            _safe_float(source.get(name, heuristic_map.get(name, 0.0)))
            for name in OBSERVATION_FEATURE_NAMES
        ]

    feature_dict = {name: round(float(val), 6) for name, val in zip(OBSERVATION_FEATURE_NAMES, vec)}
    obs["schema_version"] = OBSERVATION_SCHEMA_VERSION
    if symbol:
        obs.setdefault("symbol", symbol.upper())
    if exchange:
        obs.setdefault("exchange", exchange.upper())
    obs.setdefault("market_regime", market_regime)
    obs.setdefault("session_bucket", session_bucket)
    obs["features"] = [float(feature_dict[name]) for name in OBSERVATION_FEATURE_NAMES]
    obs["feature_dict"] = feature_dict
    return obs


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

