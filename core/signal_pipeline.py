"""
core/signal_pipeline.py — Unified Signal Pipeline & Multi-Agent Convergence Normalizer.

Unifies eligible intraday signals from:
  1. ShadowValidationEngine (deterministic strategy setups + RL selector decisions)
  2. ConfluenceAgent (6-factor multi-agent consensus + RiskAgent approval)
  3. Multi-agent strategy evaluations (explicitly separated NSE & BSE cash equity only)

Enforces non-negotiable safety invariants:
  - Decision-support & internal Paper Trading ONLY (ALLOW_LIVE_ORDERS must remain False).
  - Cross-source deduplication so converging agents never spawn duplicate paper positions.
  - Strict validation of OHLC geometry, risk approval, and session guardrails.
"""

from __future__ import annotations

import datetime
import hashlib
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from config import settings

IST = ZoneInfo("Asia/Kolkata")


class SignalCooldownTracker:
    """
    Per-(symbol, strategy, side) cooldown tracker enforcing at least `cooldown_bars`
    between consecutive signals, vetoes, or trades, and reporting raw vs unique counts.
    """

    def __init__(self, cooldown_bars: int = 6):
        self.cooldown_bars = max(1, int(cooldown_bars))
        self._last_bar_by_key: Dict[Tuple[str, str, str], int] = {}
        self.raw_signals: int = 0
        self.unique_signals: int = 0
        self.deduped_signals: int = 0

    def check_and_record(self, symbol: str, strategy: str, side: str, bar_index: int) -> Tuple[bool, str]:
        self.raw_signals += 1
        key = (str(symbol or "").upper().strip(), str(strategy or "").upper().strip(), str(side or "").upper().strip())
        prev_idx = self._last_bar_by_key.get(key)
        if prev_idx is not None and (int(bar_index) - prev_idx) < self.cooldown_bars:
            self.deduped_signals += 1
            rem = self.cooldown_bars - (int(bar_index) - prev_idx)
            return False, f"SIGNAL_COOLDOWN ({key[0]} {key[1]} {key[2]}: {rem} bars remaining of {self.cooldown_bars}-bar cooldown)"
        self._last_bar_by_key[key] = int(bar_index)
        self.unique_signals += 1
        return True, ""

    def summary(self) -> Dict[str, int]:
        return {
            "raw_signals": self.raw_signals,
            "unique_signals": self.unique_signals,
            "deduped_signals": self.deduped_signals,
            "cooldown_bars": self.cooldown_bars,
        }


@dataclass
class NormalizedTradeSignal:
    symbol: str
    exchange: str
    direction: str  # LONG | SHORT
    entry_price: float
    stop_loss: float
    target_1: float
    target_2: float
    strategy_name: str
    strategy_version: str = "1.0.0"
    timeframe: str = "5m"
    source_agent: str = "shadow_validation"
    signal_source: str = "SHADOW"
    shadow_signal_id: Optional[int] = None
    confluence_signal_id: Optional[int] = None
    signal_timestamp: str = ""
    confidence: float = 0.0
    calibrated_probability: Optional[float] = None
    risk_reward: float = 2.0
    atr: float = 0.0
    agreeing_factors: int = 0
    rl_action: Optional[str] = None
    rl_model_version: str = "NONE_UNAPPROVED"
    rl_confidence: Optional[float] = None
    market_regime: str = "UNVERIFIED"
    session_bucket: str = "MID_SESSION"
    exit_variant: str = "VARIANT_B_PARTIAL_1R_BE"
    risk_approved: bool = False
    risk_vetoes: List[str] = field(default_factory=list)
    supporting_agents: List[str] = field(default_factory=list)
    disagreeing_agents: List[str] = field(default_factory=list)
    strategy_evidence: Dict[str, Any] = field(default_factory=dict)
    rl_recommendation: Dict[str, Any] = field(default_factory=dict)
    risk_assessment: Dict[str, Any] = field(default_factory=dict)
    explanation: str = ""
    rejection_reason: str = ""
    rl_observation: Dict[str, Any] = field(default_factory=dict)
    feature_dict: Dict[str, float] = field(default_factory=dict)
    dedup_key: str = ""

    def to_shadow_compatible_dict(self) -> Dict[str, Any]:
        """Convert to payload accepted by PaperTradingEngine.submit_shadow_signal / submit_signal."""
        return {
            "id": self.shadow_signal_id,
            "confluence_signal_id": self.confluence_signal_id,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "direction": self.direction,
            "entry_price": round(float(self.entry_price), 2),
            "stop_loss": round(float(self.stop_loss), 2),
            "target_1": round(float(self.target_1), 2),
            "target_2": round(float(self.target_2), 2),
            "selected_strategy_id": self.strategy_name,
            "strategy": self.strategy_name,
            "strategy_version": self.strategy_version,
            "timeframe": self.timeframe,
            "source_agent": self.source_agent,
            "signal_source": self.signal_source,
            "signal_timestamp": self.signal_timestamp,
            "confidence": round(float(self.confidence), 2),
            "calibrated_probability": self.calibrated_probability,
            "risk_reward": round(float(self.risk_reward), 2),
            "atr": round(float(self.atr), 4),
            "agreeing_factors": int(self.agreeing_factors),
            "rl_action": self.rl_action or self.direction,
            "rl_model_version": self.rl_model_version or "NONE_UNAPPROVED",
            "rl_confidence": self.rl_confidence,
            "market_regime": self.market_regime,
            "session_bucket": self.session_bucket,
            "exit_variant": self.exit_variant,
            "validation_status": "ELIGIBLE" if self.risk_approved else "REJECTED",
            "decision": self.direction if self.risk_approved else "NO_TRADE",
            "risk_approved": bool(self.risk_approved),
            "risk_vetoes": list(self.risk_vetoes),
            "supporting_agents": list(self.supporting_agents),
            "disagreeing_agents": list(self.disagreeing_agents),
            "strategy_evidence": dict(self.strategy_evidence),
            "rl_recommendation": dict(self.rl_recommendation),
            "risk_assessment": dict(self.risk_assessment),
            "explanation": self.explanation,
            "rejection_reason": self.rejection_reason,
            "rl_observation": dict(self.rl_observation),
            "feature_dict": dict(self.feature_dict),
            "dedup_key": self.dedup_key,
        }


def build_signal_dedup_key(
    exchange: str,
    symbol: str,
    direction: str,
    signal_timestamp: str,
    strategy_name: str = "",
) -> str:
    """Create deterministic 5-minute bucket dedup key across multi-worker containers."""
    ex = str(exchange or "NSE").upper().strip()
    sym = str(symbol or "").upper().strip()
    d = str(direction or "").upper().strip()
    ts_str = str(signal_timestamp or "").strip()
    bucket = ts_str[:16]
    try:
        clean_ts = ts_str.replace(" IST", "").replace(" ", "T")
        dt = datetime.datetime.fromisoformat(clean_ts[:19])
        minute_bucket = (dt.minute // 5) * 5
        bucket = f"{dt:%Y-%m-%d %H}:{minute_bucket:02d}"
    except Exception:
        pass
    raw = f"{ex}|{sym}|{d}|{bucket}|{strategy_name}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"{ex}:{sym}:{d}:{digest}"


def validate_signal_geometry(
    direction: str,
    entry_price: float,
    stop_loss: float,
    target_1: float,
    target_2: Optional[float] = None,
    min_rr: float = 1.5,
) -> tuple[bool, str, float]:
    """Verify valid price ordering and minimum risk-reward without NaN/Inf."""
    d = str(direction or "").upper().strip()
    if d not in ("LONG", "SHORT"):
        return False, f"Invalid direction '{direction}'", 0.0

    vals = [entry_price, stop_loss, target_1]
    if target_2 is not None:
        vals.append(target_2)
    if any(not math.isfinite(float(v or 0.0)) or float(v or 0.0) <= 0.0 for v in vals):
        return False, "Non-positive or non-finite entry/SL/target values", 0.0

    entry = float(entry_price)
    sl = float(stop_loss)
    t1 = float(target_1)
    t2 = float(target_2) if target_2 is not None else t1

    if d == "LONG":
        if sl >= entry:
            return False, f"LONG stop_loss ({sl:.2f}) must be below entry ({entry:.2f})", 0.0
        if t1 <= entry:
            return False, f"LONG target_1 ({t1:.2f}) must be above entry ({entry:.2f})", 0.0
        if t2 < t1:
            t2 = t1
        risk = entry - sl
        reward = t1 - entry
    else:
        if sl <= entry:
            return False, f"SHORT stop_loss ({sl:.2f}) must be above entry ({entry:.2f})", 0.0
        if t1 >= entry:
            return False, f"SHORT target_1 ({t1:.2f}) must be below entry ({entry:.2f})", 0.0
        if t2 > t1:
            t2 = t1
        risk = sl - entry
        reward = entry - t1

    if risk <= 0.02:
        return False, "Zero or negligible risk distance between entry and stop_loss", 0.0
    rr = round(reward / risk, 2)
    if rr < float(min_rr):
        return False, f"R:R {rr:.2f} below minimum {min_rr:.2f}", rr
    return True, "", rr


def normalize_confluence_signal(
    symbol: str,
    analysis_bundle: Dict[str, Any],
    exchange: str = "NSE",
    signal_id: Optional[int] = None,
    exit_variant: str = "VARIANT_B_PARTIAL_1R_BE",
) -> Optional[NormalizedTradeSignal]:
    """
    Normalize an approved ConfluenceAgent analysis decision into a NormalizedTradeSignal.
    Returns None if no active, risk-approved directional signal exists.
    """
    if settings.trading.ALLOW_LIVE_ORDERS:
        raise RuntimeError("Safety violation: ALLOW_LIVE_ORDERS must remain False.")

    dec = (analysis_bundle or {}).get("decision") or {}
    if not dec.get("signal_active"):
        return None
    if not dec.get("risk_approved"):
        return None

    direction = str(dec.get("direction") or dec.get("trade_decision") or "").upper().strip()
    if direction not in ("LONG", "SHORT"):
        return None

    entry = float(dec.get("entry") or 0.0)
    sl = float(dec.get("sl") or 0.0)
    t1 = float(dec.get("t1") or 0.0)
    t2 = float(dec.get("t2") or t1)
    ok_geom, _, rr = validate_signal_geometry(direction, entry, sl, t1, t2, min_rr=1.25)
    if not ok_geom:
        return None

    ind = (analysis_bundle or {}).get("indicators") or {}
    ex = str(dec.get("exchange") or exchange or "NSE").upper().strip()
    sym = str(symbol or dec.get("symbol") or "").upper().strip()
    tf = str(dec.get("timeframe") or analysis_bundle.get("timeframe") or "5m")
    sig_ts = str(
        dec.get("signal_timestamp")
        or analysis_bundle.get("updated_ist")
        or datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
    )
    strategy = str(dec.get("strategy") or "CONFLUENCE_CORE")
    rl_shadow = dec.get("rl_shadow") or analysis_bundle.get("rl_shadow") or {}

    factor_votes = dec.get("factor_votes") or {}
    want_vote = "BULLISH" if direction == "LONG" else "BEARISH"
    opp_vote = "BEARISH" if direction == "LONG" else "BULLISH"
    supporting = [k for k, v in factor_votes.items() if str(v).upper() == want_vote]
    disagreeing = [k for k, v in factor_votes.items() if str(v).upper() == opp_vote]

    rl_obs = dict(dec.get("rl_observation") or rl_shadow.get("observation") or {})
    feat_dict = dict(rl_obs.get("feature_dict") or {})
    if not feat_dict and isinstance(rl_obs.get("features"), dict):
        feat_dict = dict(rl_obs.get("features") or {})

    return NormalizedTradeSignal(
        symbol=sym,
        exchange=ex,
        direction=direction,
        entry_price=round(entry, 2),
        stop_loss=round(sl, 2),
        target_1=round(t1, 2),
        target_2=round(t2, 2),
        strategy_name=strategy,
        strategy_version=str(dec.get("strategy_version") or "1.0.0"),
        timeframe=tf,
        source_agent="confluence_agent",
        signal_source="CONFLUENCE",
        confluence_signal_id=signal_id,
        signal_timestamp=sig_ts,
        confidence=float(analysis_bundle.get("confidence") or dec.get("confidence") or 0.0),
        calibrated_probability=dec.get("calibrated_probability"),
        risk_reward=float(dec.get("rr") or rr),
        atr=float(ind.get("atr") or 0.0),
        agreeing_factors=int(dec.get("agreeing_factors") or len(supporting)),
        rl_action=str(rl_shadow.get("selected_action") or direction),
        rl_model_version=str(rl_shadow.get("model_version") or "NONE_UNAPPROVED"),
        rl_confidence=rl_shadow.get("rl_confidence"),
        market_regime=str(dec.get("market_regime") or "UNVERIFIED"),
        session_bucket=str(rl_obs.get("session_bucket") or "MID_SESSION"),
        exit_variant=exit_variant,
        risk_approved=True,
        risk_vetoes=list(dec.get("risk_vetoes") or []),
        supporting_agents=supporting,
        disagreeing_agents=disagreeing,
        strategy_evidence={"factor_votes": factor_votes, "agreeing_factors": dec.get("agreeing_factors", 0)},
        rl_recommendation=dict(rl_shadow) if isinstance(rl_shadow, dict) else {},
        risk_assessment={
            "approved": True,
            "cost_pct": dec.get("cost_pct_of_profit"),
            "brokerage_taxes_inr": dec.get("brokerage_taxes_inr"),
        },
        explanation=" | ".join(analysis_bundle.get("reasons") or [])[:400],
        rl_observation=rl_obs,
        feature_dict=feat_dict,
        dedup_key=build_signal_dedup_key(ex, sym, direction, sig_ts, strategy),
    )
