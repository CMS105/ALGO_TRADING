"""
core/multi_agent.py — 8-Agent Collaboration & Explainable Consensus Builder.

Coordinates all analytical perspectives without overriding hard Risk Agent gates:
  1. Market Regime Agent
  2. Technical Strategy Agent
  3. Momentum Agent
  4. Volume & Liquidity Agent
  5. Risk Management Agent (hard veto power)
  6. Confluence Agent
  7. RL Evaluation Agent (advisory insights from active/approved policy)
  8. Final Decision Engine (produces auditable ranked output & rejection reasons)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def build_multi_agent_consensus(
    symbol: str,
    exchange: str,
    direction: str,
    indicators: Optional[Dict[str, Any]] = None,
    factor_votes: Optional[Dict[str, str]] = None,
    risk_assessment: Optional[Dict[str, Any]] = None,
    rl_output: Optional[Dict[str, Any]] = None,
    strategy_setup: Optional[Dict[str, Any]] = None,
    news_bias: str = "NEUTRAL",
    calibrated_probability: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Assemble explicit agent-by-agent agreement/disagreement breakdown for explainability.
    RL is advisory unless an approved model is active; Risk veto is absolute.
    """
    ind = indicators or {}
    votes = factor_votes or {}
    risk = risk_assessment or {}
    rl = rl_output or {}
    setup = strategy_setup or {}
    dir_norm = str(direction or "NO_TRADE").upper()
    want_bias = "BULLISH" if dir_norm == "LONG" else "BEARISH" if dir_norm == "SHORT" else "NEUTRAL"

    supporting: List[str] = []
    disagreeing: List[str] = []
    agent_reports: List[Dict[str, Any]] = []

    # 1. Market Regime Agent
    regime = str(setup.get("market_regime") or ind.get("market_regime") or "UNVERIFIED")
    regime_favorable = regime in ("TREND_CONTINUATION", "VOL_EXPANSION_BREAKOUT", "TRENDING", "RANGE_MEAN_REVERT")
    regime_vote = want_bias if (want_bias != "NEUTRAL" and regime_favorable) else "NEUTRAL"
    if regime in ("LOW_LIQUIDITY", "UNVERIFIED"):
        disagreeing.append("market_regime_agent")
        regime_vote = "CAUTIOUS"
    elif regime_favorable and want_bias != "NEUTRAL":
        supporting.append("market_regime_agent")
    agent_reports.append({
        "agent": "market_regime_agent",
        "label": "Market Regime",
        "stance": regime_vote,
        "evidence": f"Regime={regime}",
    })

    # 2. Technical Strategy Agent
    trend_v = str(votes.get("trend") or "NEUTRAL").upper()
    if want_bias != "NEUTRAL":
        if trend_v == want_bias:
            supporting.append("technical_strategy_agent")
        elif trend_v in ("BULLISH", "BEARISH") and trend_v != want_bias:
            disagreeing.append("technical_strategy_agent")
    agent_reports.append({
        "agent": "technical_strategy_agent",
        "label": "Technical Strategy",
        "stance": trend_v,
        "evidence": f"Strategy={setup.get('strategy_name', setup.get('strategy', 'CORE'))} · VWAP={ind.get('vwap', '—')}",
    })

    # 3. Momentum Agent
    mom_v = str(votes.get("momentum") or "NEUTRAL").upper()
    rsi_val = ind.get("rsi")
    if want_bias != "NEUTRAL":
        if mom_v == want_bias:
            supporting.append("momentum_agent")
        elif mom_v in ("BULLISH", "BEARISH") and mom_v != want_bias:
            disagreeing.append("momentum_agent")
    agent_reports.append({
        "agent": "momentum_agent",
        "label": "Momentum",
        "stance": mom_v,
        "evidence": f"RSI={rsi_val if rsi_val is not None else '—'} · MACD={ind.get('macd', '—')}",
    })

    # 4. Volume & Liquidity Agent
    vol_v = str(votes.get("volume") or "NEUTRAL").upper()
    rel_vol = float(ind.get("rel_volume") or 0.0)
    if want_bias != "NEUTRAL":
        if vol_v == want_bias or rel_vol >= 1.2:
            supporting.append("volume_liquidity_agent")
        elif rel_vol > 0 and rel_vol < 0.7:
            disagreeing.append("volume_liquidity_agent")
    agent_reports.append({
        "agent": "volume_liquidity_agent",
        "label": "Volume & Liquidity",
        "stance": vol_v if rel_vol >= 0.7 else "LOW_VOLUME",
        "evidence": f"RelVol={rel_vol:.2f}x",
    })

    # 5. Risk Management Agent (Hard Gatekeeper)
    risk_approved = bool(risk.get("approved", False))
    risk_vetoes = list(risk.get("veto_reasons") or [])
    if risk_approved:
        supporting.append("risk_management_agent")
    else:
        disagreeing.append("risk_management_agent")
    agent_reports.append({
        "agent": "risk_management_agent",
        "label": "Risk Management",
        "stance": "APPROVED" if risk_approved else "VETOED",
        "evidence": ", ".join(risk_vetoes[:3]) if risk_vetoes else "Risk budget & time rules satisfied",
    })

    # 6. Confluence Agent (includes structure, pattern & news sentiment)
    agree_count = sum(1 for v in votes.values() if want_bias != "NEUTRAL" and str(v).upper() == want_bias)
    if want_bias != "NEUTRAL" and agree_count >= 4:
        supporting.append("confluence_agent")
    elif want_bias != "NEUTRAL":
        disagreeing.append("confluence_agent")
    agent_reports.append({
        "agent": "confluence_agent",
        "label": "Confluence",
        "stance": f"{agree_count}/6" if votes else "EVALUATED",
        "evidence": f"News={news_bias} · Pattern={votes.get('pattern', 'NEUTRAL')} · SMC={votes.get('structure', 'NEUTRAL')}",
    })

    # 7. RL Evaluation Agent (Advisory — only vetoes/boosts when calibrated approved model exists)
    rl_ver = str(rl.get("model_version") or "NONE_UNAPPROVED")
    rl_status = str(rl.get("model_status") or "NO_APPROVED_MODEL")
    rl_act = str(rl.get("selected_action") or "NO_TRADE").upper()
    rl_conf = rl.get("confidence") or rl.get("rl_confidence")
    rl_active = rl_ver not in ("NONE_UNAPPROVED", "UNAVAILABLE_DEPENDENCY", "NONE", "") and rl_status not in (
        "NO_APPROVED_MODEL",
        "UNAVAILABLE_DEPENDENCY",
        "WORKER_UNAVAILABLE",
        "INFERENCE_ERROR",
    )
    if rl_active:
        if want_bias != "NEUTRAL" and rl_act == dir_norm:
            supporting.append("rl_evaluation_agent")
        elif want_bias != "NEUTRAL" and rl_act != dir_norm:
            disagreeing.append("rl_evaluation_agent")
    agent_reports.append({
        "agent": "rl_evaluation_agent",
        "label": "RL Evaluation",
        "stance": rl_act if rl_active else "ADVISORY_FALLBACK",
        "model_version": rl_ver,
        "confidence": rl_conf,
        "evidence": rl.get("explanation") or f"Status={rl_status} ({rl_ver})",
    })

    # 8. Final Decision Engine
    rejection_reason = ""
    if not risk_approved:
        final_decision = "NO_TRADE"
        rejection_reason = risk_vetoes[0] if risk_vetoes else "Blocked by Risk Management Agent"
    elif dir_norm not in ("LONG", "SHORT"):
        final_decision = "NO_TRADE"
        rejection_reason = "No aligned directional setup met deterministic threshold"
    else:
        final_decision = dir_norm

    agent_reports.append({
        "agent": "final_decision_engine",
        "label": "Final Decision Engine",
        "stance": final_decision,
        "evidence": rejection_reason or f"{len(supporting)} supporting · {len(disagreeing)} disagreeing",
    })

    return {
        "symbol": symbol,
        "exchange": exchange,
        "final_decision": final_decision,
        "supporting_agents": supporting,
        "disagreeing_agents": disagreeing,
        "strategy_evidence": {
            "strategy": setup.get("strategy_name", setup.get("strategy")),
            "risk_reward": setup.get("risk_reward"),
            "agreeing_factors": agree_count,
            "factor_votes": votes,
            "market_regime": regime,
        },
        "rl_recommendation": {
            "active": rl_active,
            "model_version": rl_ver,
            "model_status": rl_status,
            "selected_action": rl_act,
            "confidence": rl_conf,
            "q_values": rl.get("q_values") or {},
            "strategy_scores": rl.get("strategy_scores") or {},
            "explanation": rl.get("explanation") or "",
        },
        "risk_assessment": {
            "approved": risk_approved,
            "veto_reasons": risk_vetoes,
            "risk_amount_inr": risk.get("risk_amount_inr"),
            "position_size_shares": risk.get("position_size_shares"),
        },
        "confidence": calibrated_probability if calibrated_probability is not None else rl_conf,
        "rejection_reason": rejection_reason,
        "agent_reports": agent_reports,
    }
