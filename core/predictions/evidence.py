"""
core/predictions/evidence.py — Evidence-First Multi-Agent Research Validation Engine.

Aggregates existing DHANVIX specialist agents (Technical, Market Regime, SMC, Volume,
Pattern, News, Risk, and Predictive Model Service) without forcing artificial agreement.
Explicitly surfaces disagreements, missing data, invalidation levels, and separates:
  1. Observed facts
  2. Quantitative model outputs
  3. Conditional scenarios
  4. AI-generated interpretation (strictly grounded in stored numbers; never fabricates values)
  5. Unknown or unavailable information
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd


def _bias_from_ret(ret_val: float, thresh: float = 0.001) -> str:
    if ret_val > thresh:
        return "BULLISH"
    if ret_val < -thresh:
        return "BEARISH"
    return "NEUTRAL"


def build_evidence_research(
    symbol: str,
    timeframe: str,
    df: pd.DataFrame,
    df_daily: Optional[pd.DataFrame],
    data_meta: Dict[str, Any],
    forecast_out: Dict[str, Any],
    scenarios: List[Dict[str, Any]],
    smc_predictions: List[Dict[str, Any]],
    pattern_predictions: List[Dict[str, Any]],
    agent_outputs: Dict[str, Any],
    assistant_agent: Any = None,
) -> Dict[str, Any]:
    """Assemble full structured evidence, multi-agent contributions, disagreements & AI explanation."""
    ltp = float(forecast_out.get("starting_price") or 0.0)
    exp_ret = float(forecast_out.get("expected_return") or 0.0)
    exp_vol = float(forecast_out.get("expected_volatility") or 0.0)
    p_bull = float(forecast_out.get("prob_bullish") or 0.33)
    p_bear = float(forecast_out.get("prob_bearish") or 0.33)
    p_side = float(forecast_out.get("prob_sideways") or 0.34)
    regime_info = forecast_out.get("regime_info") or {}
    regime = str(regime_info.get("regime") or "SIDEWAYS")
    model_meta = forecast_out.get("model_meta") or {}
    missing_features = list(forecast_out.get("missing_features") or [])
    ts_str = str(data_meta.get("data_timestamp") or "")

    # Extract actual technicals from TechnicalAgent / DataFrame
    tech_res = agent_outputs.get("technical") or {}
    tech_data = (tech_res.get("data") if isinstance(tech_res, dict) else getattr(tech_res, "data", None)) or {}
    tech_bias = str((tech_res.get("bias") if isinstance(tech_res, dict) else getattr(tech_res, "bias", None)) or "NEUTRAL").upper()
    tech_conf = int((tech_res.get("confidence") if isinstance(tech_res, dict) else getattr(tech_res, "confidence", None)) or 0)

    smc_res = agent_outputs.get("smc") or {}
    smc_bias = str((smc_res.get("bias") if isinstance(smc_res, dict) else getattr(smc_res, "bias", None)) or "NEUTRAL").upper()
    smc_conf = int((smc_res.get("confidence") if isinstance(smc_res, dict) else getattr(smc_res, "confidence", None)) or 0)

    pat_res = agent_outputs.get("pattern") or {}
    pat_bias = str((pat_res.get("bias") if isinstance(pat_res, dict) else getattr(pat_res, "bias", None)) or "NEUTRAL").upper()
    pat_conf = int((pat_res.get("confidence") if isinstance(pat_res, dict) else getattr(pat_res, "confidence", None)) or 0)

    news_res = agent_outputs.get("news") or {}
    news_bias = str((news_res.get("bias") if isinstance(news_res, dict) else getattr(news_res, "bias", None)) or "NEUTRAL").upper()

    risk_note = str((agent_outputs.get("risk_summary") or {}).get("note") or "Decision-support only (ALLOW_LIVE_ORDERS=false).")

    close_s = df["Close"].astype(float)
    vol_s = df["Volume"].astype(float)
    rel_vol = float(vol_s.iloc[-1] / max(1.0, float(vol_s.tail(20).mean()))) if len(vol_s) >= 2 else 1.0
    ema20 = float(close_s.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(close_s.ewm(span=50, adjust=False).mean().iloc[-1])
    rsi_val = float(tech_data.get("rsi") or 50.0)
    vwap_val = float(tech_data.get("vwap") or ltp)
    sup_20 = round(float(df["Low"].astype(float).tail(20).min()), 2)
    res_20 = round(float(df["High"].astype(float).tail(20).max()), 2)

    # Multi-timeframe alignment check (current TF vs Daily)
    agreeing_tfs: List[str] = [f"{timeframe} ({_bias_from_ret(exp_ret)})"]
    conflicting_tfs: List[str] = []
    model_bias = _bias_from_ret(exp_ret)
    daily_bias = "UNKNOWN"
    if df_daily is not None and len(df_daily) >= 25:
        d_c = df_daily["Close"].astype(float)
        d_e20 = float(d_c.ewm(span=20, adjust=False).mean().iloc[-1])
        d_e50 = float(d_c.ewm(span=50, adjust=False).mean().iloc[-1])
        daily_bias = "BULLISH" if float(d_c.iloc[-1]) > d_e20 >= d_e50 else ("BEARISH" if float(d_c.iloc[-1]) < d_e20 <= d_e50 else "NEUTRAL")
        if model_bias != "NEUTRAL" and daily_bias == model_bias:
            agreeing_tfs.append(f"1d ({daily_bias})")
        elif daily_bias in ("BULLISH", "BEARISH") and daily_bias != model_bias:
            conflicting_tfs.append(f"1d ({daily_bias} diverges from {timeframe} {model_bias})")
    else:
        missing_features.append("daily_higher_timeframe_bars")

    vol_bias = "BULLISH" if rel_vol >= 1.25 and close_s.iloc[-1] > close_s.iloc[-2] else ("BEARISH" if rel_vol >= 1.25 and close_s.iloc[-1] < close_s.iloc[-2] else "NEUTRAL")
    regime_bias = "BULLISH" if "BULLISH" in regime else ("BEARISH" if "BEARISH" in regime else "NEUTRAL")

    # Supporting vs Conflicting evidence built strictly from observed calculations
    supporting: List[str] = []
    conflicting: List[str] = []
    assumptions: List[str] = [
        f"Forecast horizon: {forecast_out.get('horizon')} bars on {timeframe} candles; target definition {model_meta.get('target_definition')}.",
        f"Features strictly constrained to data <= {ts_str}; no look-ahead leakage.",
        "Probability values describe directional price movement likelihood, NOT trade profitability.",
    ]

    if tech_bias == model_bias and model_bias != "NEUTRAL":
        supporting.append(f"TechnicalAgent ({tech_bias}, conf {tech_conf}) aligns with forecast direction (LTP ₹{ltp:.2f}, EMA20 ₹{ema20:.2f}, EMA50 ₹{ema50:.2f}, RSI {rsi_val:.1f}).")
    elif tech_bias in ("BULLISH", "BEARISH") and tech_bias != model_bias:
        conflicting.append(f"TechnicalAgent ({tech_bias}, conf {tech_conf}) disagrees with {model_bias} point forecast.")

    if daily_bias == "BULLISH" and model_bias == "BULLISH":
        supporting.append("Daily trend structure (1d Close > EMA20 >= EMA50) supports upside continuation.")
    elif daily_bias == "BEARISH" and model_bias == "BULLISH":
        conflicting.append("Higher-timeframe 1d trend remains BEARISH against short-term bullish expectation.")
    elif daily_bias == "BULLISH" and model_bias == "BEARISH":
        conflicting.append("Higher-timeframe 1d trend remains BULLISH overhead resistance risk.")
    elif daily_bias == "BEARISH" and model_bias == "BEARISH":
        supporting.append("Daily trend structure (1d Close < EMA20 <= EMA50) confirms bearish context.")

    if rel_vol >= 1.2:
        supporting.append(f"Relative volume expansion detected ({rel_vol:.2f}x 20-bar average).")
    else:
        conflicting.append(f"Volume participation muted ({rel_vol:.2f}x average; breakout conviction unconfirmed).")

    if smc_bias == model_bias and model_bias != "NEUTRAL":
        supporting.append(f"SMCAgent ({smc_bias}, conf {smc_conf}) aligns with projected structure.")
    elif smc_bias in ("BULLISH", "BEARISH") and smc_bias != model_bias:
        conflicting.append(f"SMCAgent ({smc_bias}) highlights opposing structural liquidity/zones.")

    if "HIGH_VOLATILITY" in regime:
        conflicting.append("Market regime classified HIGH_VOLATILITY — wider prediction cones & elevated reversal risk.")
    else:
        supporting.append(f"Market regime classified {regime} (volatility ratio {(regime_info.get('metrics') or {}).get('volatility_ratio', '—')}).")

    if not supporting:
        supporting.append(f"Mean-reverting / neutral stance around VWAP ₹{vwap_val:.2f} within ₹{sup_20:.2f}–₹{res_20:.2f}.")

    invalidation_list = [
        f"Bullish thesis weakens on confirmed close below 20-bar support ₹{sup_20:.2f}.",
        f"Bearish thesis weakens on confirmed close above 20-bar resistance ₹{res_20:.2f}.",
        f"Model assumptions fail if realized volatility exceeds forecasted range ({exp_vol * 100:.2f}% over horizon).",
    ]

    agent_contributions = [
        {
            "agent": "Technical Analysis Agent",
            "bias": tech_bias,
            "confidence": tech_conf,
            "timestamp": ts_str,
            "findings": f"LTP ₹{ltp:.2f} vs VWAP ₹{vwap_val:.2f}, EMA20 ₹{ema20:.2f}, EMA50 ₹{ema50:.2f}, RSI {rsi_val:.1f}.",
            "data_references": [f"{symbol} {timeframe} OHLCV ({len(df)} bars)"],
            "supporting_evidence": [s for s in supporting if "Technical" in s or "Daily" in s],
            "conflicting_evidence": [c for c in conflicting if "Technical" in c or "Daily" in c],
            "missing_information": [m for m in missing_features if "ema" in m or "daily" in m],
        },
        {
            "agent": "Market Regime Agent",
            "bias": regime_bias,
            "confidence": None,
            "timestamp": ts_str,
            "findings": f"Regime={regime} | Volatility={(regime_info.get('volatility_state') or 'NORMAL')}",
            "data_references": ["EMA 9/20/50 alignment, ATR%, trailing 20/100 bar realized volatility"],
            "supporting_evidence": [f"EMA tier={(regime_info.get('metrics') or {}).get('ema_alignment_tier')}"],
            "conflicting_evidence": ["HIGH_VOLATILITY widens error bounds"] if "HIGH_VOLATILITY" in regime else [],
            "missing_information": [],
        },
        {
            "agent": "SMC Analysis Agent",
            "bias": smc_bias,
            "confidence": smc_conf,
            "timestamp": ts_str,
            "findings": f"Observed SMC posture {smc_bias}; {len(smc_predictions)} projected forward SMC interactions.",
            "data_references": ["Trailing BOS/CHoCH, Order Blocks, Fair Value Gaps"],
            "supporting_evidence": [z.get("supporting_evidence", "") for z in smc_predictions[:2]],
            "conflicting_evidence": [c for c in conflicting if "SMC" in c],
            "missing_information": ["Order-book L2 depth unavailable"],
        },
        {
            "agent": "Volume Analysis Agent",
            "bias": vol_bias,
            "confidence": None,
            "timestamp": ts_str,
            "findings": f"Latest volume relative ratio {rel_vol:.2f}x 20-bar mean.",
            "data_references": ["OHLCV Volume column"],
            "supporting_evidence": ["Expansion >1.2x"] if rel_vol >= 1.2 else [],
            "conflicting_evidence": ["Muted volume <1.2x"] if rel_vol < 1.2 else [],
            "missing_information": ["delivery_volume unavailable on intraday free feeds"] if "delivery_volume" in missing_features else [],
        },
        {
            "agent": "Pattern & News Agents",
            "bias": pat_bias if pat_bias != "NEUTRAL" else news_bias,
            "confidence": pat_conf,
            "timestamp": ts_str,
            "findings": f"Patterns analyzed ({len(pattern_predictions)}); News bias {news_bias}.",
            "data_references": ["Trailing candlestick/chart structures & RSS/NSE filings"],
            "supporting_evidence": [p.get("evidence", "") for p in pattern_predictions[:2]],
            "conflicting_evidence": [],
            "missing_information": ["Fundamental financials/EPS feed unavailable in intraday adapter"],
        },
        {
            "agent": "Predictive Model Service",
            "bias": model_bias,
            "confidence": round(max(p_bull, p_bear, p_side) * 100.0, 1),
            "timestamp": ts_str,
            "findings": (
                f"Model {model_meta.get('model_name')} ({model_meta.get('version')}, status={model_meta.get('approval_status')}) "
                f"estimates expected return {exp_ret*100:+.2f}% | P(Bull)={p_bull:.1%}, P(Side)={p_side:.1%}, P(Bear)={p_bear:.1%}."
            ),
            "data_references": [f"32 causal features ({model_meta.get('training_data_range')})"],
            "supporting_evidence": [f"Top driver {d['feature']}={d['value']}" for d in (forecast_out.get("feature_drivers") or [])[:3]],
            "conflicting_evidence": conflicting[:2],
            "missing_information": missing_features,
        },
        {
            "agent": "Risk Analysis Agent",
            "bias": "GUARDRAIL",
            "confidence": None,
            "timestamp": ts_str,
            "findings": risk_note,
            "data_references": ["NSE cash statutory friction + 1% per-trade risk cap"],
            "supporting_evidence": [],
            "conflicting_evidence": [],
            "missing_information": ["Forecast does not verify live bid-ask spread / order execution"],
        },
    ]

    # Explicit disagreement detector
    disagreements: List[str] = []
    directional_votes = {
        "Technical": tech_bias,
        "SMC": smc_bias,
        "Volume": vol_bias,
        "Pattern": pat_bias,
        "PredictiveModel": model_bias,
        "DailyTrend": daily_bias if daily_bias in ("BULLISH", "BEARISH", "NEUTRAL") else "UNKNOWN",
    }
    bull_voters = [k for k, v in directional_votes.items() if v == "BULLISH"]
    bear_voters = [k for k, v in directional_votes.items() if v == "BEARISH"]
    if bull_voters and bear_voters:
        disagreements.append(
            f"Inter-agent conflict: {', '.join(bull_voters)} lean BULLISH while {', '.join(bear_voters)} lean BEARISH."
        )
    disagreements.extend(conflicting_tfs)

    # Strictly grounded interpretation (never invents numbers)
    top_drv_txt = ", ".join(f"{d['feature']}={d['value']}" for d in (forecast_out.get("feature_drivers") or [])[:4]) or "trailing return & ATR structure"
    factual_summary = (
        f"[{symbol} · {timeframe} · Model {model_meta.get('version')}] "
        f"Status: {model_meta.get('approval_status')} ({'calibrated' if forecast_out.get('interval_calibrated') else 'experimental unvalidated intervals'}). "
        f"Quantitative model projects expected move {exp_ret*100:+.2f}% with volatility {exp_vol*100:.2f}% "
        f"(Bullish {p_bull:.1%} / Sideways {p_side:.1%} / Bearish {p_bear:.1%}), driven by {top_drv_txt}. "
        f"{disagreements[0] if disagreements else 'No major inter-agent bias conflict detected.'}"
    )

    ai_text = factual_summary
    if assistant_agent is not None and hasattr(assistant_agent, "explain_grounded_forecast"):
        try:
            ai_text = assistant_agent.explain_grounded_forecast(
                symbol=symbol,
                timeframe=timeframe,
                model_version=str(model_meta.get("version") or ""),
                factual_summary=factual_summary,
                supporting=supporting,
                conflicting=conflicting,
                invalidation=invalidation_list,
                missing=missing_features,
            ) or factual_summary
        except Exception:
            ai_text = factual_summary

    return {
        "observed_facts": {
            "symbol": symbol,
            "timeframe": timeframe,
            "starting_price": ltp,
            "ema20": round(ema20, 2),
            "ema50": round(ema50, 2),
            "vwap": round(vwap_val, 2),
            "rsi14": round(rsi_val, 2),
            "relative_volume": round(rel_vol, 2),
            "support_20bar": sup_20,
            "resistance_20bar": res_20,
            "daily_trend": daily_bias,
            "data_source": data_meta.get("data_provider"),
            "data_timestamp": ts_str,
            "data_quality_status": data_meta.get("data_quality_status"),
            "data_freshness_label": data_meta.get("data_freshness_label"),
        },
        "quantitative_model_outputs": {
            "model_name": model_meta.get("model_name"),
            "model_version": model_meta.get("version"),
            "approval_status": model_meta.get("approval_status"),
            "interval_calibrated": bool(forecast_out.get("interval_calibrated")),
            "expected_return": exp_ret,
            "expected_volatility": exp_vol,
            "prob_bullish": p_bull,
            "prob_sideways": p_side,
            "prob_bearish": p_bear,
            "regime": regime,
            "top_feature_drivers": forecast_out.get("feature_drivers") or [],
            "out_of_sample_metrics": model_meta.get("out_of_sample_metrics") or {},
            "benchmark_comparison": model_meta.get("benchmark_comparison") or {},
        },
        "conditional_scenarios": [
            {
                "scenario_type": s["scenario_type"],
                "expected_price_range": s["expected_price_range"],
                "calibrated_probability": s["calibrated_probability"],
                "invalidation_conditions": s["invalidation_conditions"],
            }
            for s in scenarios
        ],
        "ai_generated_interpretation": ai_text,
        "unknown_or_unavailable_information": sorted(set(missing_features + ["Fundamental financials / L2 depth feed not integrated"])),
        "supporting_evidence": supporting,
        "conflicting_evidence": conflicting,
        "agreeing_timeframes": agreeing_tfs,
        "conflicting_timeframes": conflicting_tfs,
        "assumptions": assumptions,
        "invalidation_conditions": invalidation_list,
        "disagreements": disagreements,
        "agent_contributions": agent_contributions,
    }


def explain_forecast_element(
    forecast_run: Dict[str, Any],
    element_type: str = "candle",
    step_index: Optional[int] = None,
    scenario_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate a drilldown explanation referencing the exact stored forecast record & model version."""
    fid = forecast_run.get("forecast_id")
    mver = forecast_run.get("model_version")
    ev = forecast_run.get("evidence") or {}
    q_out = ev.get("quantitative_model_outputs") or {}
    regime = forecast_run.get("regime")
    drivers = q_out.get("top_feature_drivers") or []
    supp = ev.get("supporting_evidence") or []
    conf = ev.get("conflicting_evidence") or []
    inval = forecast_run.get("invalidation_conditions") or ev.get("invalidation_conditions") or []

    et = str(element_type or "candle").lower()
    if et == "scenario" and scenario_type:
        sc = next((s for s in (forecast_run.get("scenarios") or []) if str(s.get("scenario_type")).upper() == str(scenario_type).upper()), None)
        if not sc:
            return {"ok": False, "error": f"Scenario '{scenario_type}' not found on forecast '{fid}'"}
        return {
            "ok": True,
            "forecast_id": fid,
            "model_version": mver,
            "element_type": "scenario",
            "title": f"{sc['scenario_type']} Scenario ({sc.get('expected_price_range')})",
            "why_estimated": f"Conditional path generated around quantile bounds with probability {sc.get('calibrated_probability', 0):.1%} in regime {regime}.",
            "influencing_features": drivers,
            "market_regime": regime,
            "supporting_evidence": (sc.get("supporting_conditions") or []) + supp[:3],
            "conflicting_evidence": conf,
            "invalidation_conditions": sc.get("invalidation_conditions") or inval,
            "assumptions_that_could_fail": ev.get("assumptions") or [],
        }

    if et == "smc":
        smc_list = forecast_run.get("smc_predictions") or []
        idx = max(0, int(step_index or 0))
        zone = smc_list[idx] if idx < len(smc_list) else (smc_list[0] if smc_list else None)
        if not zone:
            return {"ok": False, "error": "No projected SMC interaction on this forecast."}
        return {
            "ok": True,
            "forecast_id": fid,
            "model_version": mver,
            "element_type": "smc",
            "title": f"{zone['event_type']} ({zone['price_zone']})",
            "why_estimated": zone.get("supporting_evidence"),
            "influencing_features": drivers,
            "market_regime": regime,
            "supporting_evidence": [zone.get("supporting_evidence")] + supp[:2],
            "conflicting_evidence": conf,
            "invalidation_conditions": [zone.get("invalidation")] + inval[:2],
            "assumptions_that_could_fail": ev.get("assumptions") or [],
        }

    candles = forecast_run.get("candles") or []
    step = int(step_index or 1)
    c = next((x for x in candles if int(x.get("step_index") or 0) == step), candles[0] if candles else None)
    if not c:
        return {"ok": False, "error": "No predicted candle found."}
    return {
        "ok": True,
        "forecast_id": fid,
        "model_version": mver,
        "element_type": "candle",
        "step_index": c["step_index"],
        "predicted_timestamp": c["predicted_timestamp"],
        "title": f"Step +{c['step_index']} Projected Candle ({c['predicted_timestamp']})",
        "why_estimated": (
            f"Projected OHLC ₹{c['predicted_open']:.2f} / ₹{c['predicted_high']:.2f} / ₹{c['predicted_low']:.2f} / ₹{c['predicted_close']:.2f}; "
            f"80% range ₹{c['quantile_80_lower']:.2f}–₹{c['quantile_80_upper']:.2f} "
            f"({'conformal calibrated' if c.get('interval_calibrated') else 'experimental unvalidated width'})."
        ),
        "influencing_features": drivers,
        "market_regime": regime,
        "supporting_evidence": supp,
        "conflicting_evidence": conf,
        "invalidation_conditions": inval,
        "assumptions_that_could_fail": ev.get("assumptions") or [],
    }
