"""
core/rl/intelligence.py — Post-Trade Mistake Analysis Engine, Regime x Strategy Intelligence,
Structured AI Knowledge Base Lifecycle (ai_learnings), and Daily Learning Summary.

Safeguards:
  - Evaluates closed experiences in full context; never blames the model for controlled valid losses.
  - Strictly distinguishes OBSERVED / DISCOVERED / UNDER_REVIEW / BACKTESTED / SHADOW_VALIDATED /
    APPROVED / REJECTED knowledge based on objective sample-size & out-of-sample thresholds.
  - Never auto-promotes unvalidated hypotheses into live rules (ALLOW_LIVE_ORDERS=false preserved).
"""

from __future__ import annotations

import datetime
import json
import math
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from core.storage import AssistantStorage, IST, now_ist_str

LEARNING_STATES = (
    "DISCOVERED",
    "UNDER_REVIEW",
    "BACKTESTED",
    "SHADOW_VALIDATED",
    "APPROVED",
    "REJECTED",
)


def _confidence_label(n: int) -> str:
    if n >= 100:
        return "STATISTICALLY_VALIDATED"
    if n >= 30:
        return "MODERATE"
    if n >= 12:
        return "EMERGING"
    return "PRELIMINARY"


def _compute_bucket_stats(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {
            "sample_size": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": 0.0,
            "gross_pnl_inr": 0.0,
            "charges_and_slippage_inr": 0.0,
            "net_pnl_inr": 0.0,
            "expectancy_r": 0.0,
            "profit_factor": 0.0,
            "avg_mae_r": 0.0,
            "avg_mfe_r": 0.0,
            "avg_reward": 0.0,
            "cost_drag_pct": 0.0,
            "confidence_level": "PRELIMINARY",
            "validated": False,
        }
    wins = sum(1 for r in rows if float(r.get("net_pnl_inr") or 0.0) > 0.0)
    gross_win = sum(float(r.get("net_pnl_inr") or 0.0) for r in rows if float(r.get("net_pnl_inr") or 0.0) > 0.0)
    gross_loss = abs(sum(float(r.get("net_pnl_inr") or 0.0) for r in rows if float(r.get("net_pnl_inr") or 0.0) <= 0.0))
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else None
    gross_sum = round(sum(float(r.get("gross_pnl_inr") or 0.0) for r in rows), 2)
    cost_sum = round(sum(float(r.get("transaction_costs_inr") or 0.0) for r in rows), 2)
    net_sum = round(sum(float(r.get("net_pnl_inr") or 0.0) for r in rows), 2)
    r_vals = [float(r.get("r_multiple") or 0.0) for r in rows]
    exp_r = round(sum(r_vals) / n, 4)
    avg_mae = round(sum(float(r.get("mae_r") or 0.0) for r in rows) / n, 4)
    avg_mfe = round(sum(float(r.get("mfe_r") or 0.0) for r in rows) / n, 4)
    avg_rew = round(sum(float(r.get("final_reward") or 0.0) for r in rows) / n, 4)
    cost_drag = round((cost_sum / gross_sum * 100.0), 1) if gross_sum > 1e-6 else (100.0 if cost_sum > 0 else 0.0)
    return {
        "sample_size": n,
        "wins": wins,
        "losses": n - wins,
        "win_rate_pct": round((wins / n) * 100.0, 2),
        "gross_pnl_inr": gross_sum,
        "charges_and_slippage_inr": cost_sum,
        "net_pnl_inr": net_sum,
        "expectancy_r": exp_r,
        "profit_factor": pf,
        "avg_mae_r": avg_mae,
        "avg_mfe_r": avg_mfe,
        "avg_reward": avg_rew,
        "cost_drag_pct": cost_drag,
        "confidence_level": _confidence_label(n),
        "validated": n >= 30,
    }


def _resolved_regime(row: Dict[str, Any]) -> str:
    obs = row.get("observation")
    if isinstance(obs, dict):
        ctx = obs.get("context") or {}
        det = str(ctx.get("detailed_regime") or "").upper().strip()
        if det and det != "UNVERIFIED":
            return det
        reg_obs = str(obs.get("market_regime") or "").upper().strip()
        if reg_obs and reg_obs != "UNVERIFIED":
            return reg_obs
    return str(row.get("market_regime") or "UNVERIFIED").upper().strip()


def _resolved_strategy(row: Dict[str, Any]) -> str:
    sid = str(row.get("strategy_id") or "").strip()
    if sid:
        return sid
    sctx = str(row.get("strategy_context") or "").strip()
    if sctx:
        return sctx.split(" (")[0].strip()
    obs = row.get("observation")
    if isinstance(obs, dict) and obs.get("strategy_id"):
        return str(obs["strategy_id"]).strip()
    return "UNSPECIFIED"


def _extract_feature_dict(row: Dict[str, Any]) -> Dict[str, float]:
    obs = row.get("observation")
    if not isinstance(obs, dict):
        return {}
    fd = dict(obs.get("feature_dict") or {})
    ind = obs.get("indicators") or {}
    if isinstance(ind, dict) and fd.get("rsi_norm", 0.0) == 0.0 and "rsi14" in ind:
        try:
            from core.rl.experience_adapter import normalize_observation_payload
            norm = normalize_observation_payload(
                obs,
                market_regime=str(row.get("market_regime") or "UNVERIFIED"),
                entry_price=float(row.get("entry_price") or 0.0),
            )
            fd = dict(norm.get("feature_dict") or fd)
        except Exception:
            pass
    return {str(k): float(v or 0.0) for k, v in fd.items() if isinstance(v, (int, float))}


class MistakeAnalysisEngine:
    """
    Context-aware post-trade diagnostic classifier.
    Distinguishes avoidable execution/regime/friction mistakes from ordinary controlled market stops.
    """

    @staticmethod
    def analyze_experience(exp: Dict[str, Any]) -> Dict[str, Any]:
        did = str(exp.get("decision_id") or "")
        sym = str(exp.get("symbol") or "").upper()
        ex = str(exp.get("exchange") or "NSE").upper()
        tf = str(exp.get("timeframe") or "5m").lower()
        act = str(exp.get("selected_action") or "NO_TRADE").upper()
        outcome = str(exp.get("exit_reason") or exp.get("outcome_status") or "").upper()
        strat = _resolved_strategy(exp)
        regime = _resolved_regime(exp)
        gross = float(exp.get("gross_pnl_inr") or 0.0)
        net = float(exp.get("net_pnl_inr") or 0.0)
        costs = float(exp.get("transaction_costs_inr") or 0.0)
        r_mult = float(exp.get("r_multiple") or 0.0)
        mae_r = float(exp.get("mae_r") or 0.0)
        mfe_r = float(exp.get("mfe_r") or 0.0)
        followed = bool(exp.get("followed_rules", 1))
        fd = _extract_feature_dict(exp)

        vwap_z = float(fd.get("vwap_z", 0.0))
        rsi_norm = float(fd.get("rsi_norm", 0.0))
        st_dir = float(fd.get("supertrend_dir", 0.0))
        atr_norm = float(fd.get("atr_pct_norm", 0.0))
        ema9_21_z = float(fd.get("ema9_21_z", 0.0))

        tags: List[str] = []
        regime_ok = True
        stop_ok = True
        friction_bad = False
        timing = "TIMELY"
        category = "CLEAN_LOSS_CONTROLLED"
        severity = "LOW"
        attribution = "EXPECTED_RISK"

        is_long = act == "LONG"
        is_short = act == "SHORT"

        if is_long and regime in ("TRENDING_DOWN", "STRONG_DOWNTREND"):
            regime_ok = False
        elif is_short and regime in ("TRENDING_UP", "STRONG_UPTREND"):
            regime_ok = False
        elif regime in ("HIGH_VOLATILITY", "LOW_LIQUIDITY"):
            regime_ok = False

        if net > 0.0:
            category = "CLEAN_WINNER"
            severity = "NONE"
            attribution = "STRATEGY_EDGE"
            if mfe_r > 0 and r_mult < (0.45 * mfe_r) and mfe_r >= 1.2:
                tags.append("PROFIT_GIVEBACK")
                attribution = "EXIT_MANAGEMENT"
            if costs > max(1.0, net) * 0.65:
                tags.append("HIGH_FRICTION_WIN")
        else:
            if gross > 0.0 and net <= 0.0:
                friction_bad = True
                tags.append("FRICTION_EROSION")
            if mfe_r >= 0.80 and ("STOP" in outcome or net < 0.0):
                stop_ok = False
                tags.append("TIGHT_STOP_OR_MISSED_BE")
            if (is_long and (vwap_z >= 2.0 or rsi_norm >= 1.0)) or (is_short and (vwap_z <= -2.0 or rsi_norm <= -1.0)):
                timing = "LATE_CHASE"
                tags.append("LATE_CHASE")
            if ((is_long and st_dir < 0 and ema9_21_z < -0.25) or (is_short and st_dir > 0 and ema9_21_z > 0.25)) and mfe_r < 0.30:
                if timing == "TIMELY":
                    timing = "PREMATURE"
                tags.append("PREMATURE_ENTRY")
            if not regime_ok:
                tags.append("REGIME_MISMATCH")
            if atr_norm >= 1.25 or mae_r >= 1.35:
                stop_ok = False
                tags.append("VOLATILITY_SPIKE")
            if followed and regime_ok and timing == "TIMELY" and mfe_r < 0.25 and mae_r >= 0.85:
                tags.append("FALSE_SIGNAL")

            # Primary classification priority
            if "FRICTION_EROSION" in tags:
                category = "FRICTION_EROSION"
                severity = "HIGH"
                attribution = "FRICTION_DRAG"
            elif "REGIME_MISMATCH" in tags:
                category = "REGIME_MISMATCH"
                severity = "HIGH"
                attribution = "MARKET_CONDITION"
            elif "LATE_CHASE" in tags:
                category = "LATE_CHASE"
                severity = "MEDIUM"
                attribution = "EXECUTION_TIMING"
            elif "PREMATURE_ENTRY" in tags:
                category = "PREMATURE_ENTRY"
                severity = "MEDIUM"
                attribution = "EXECUTION_TIMING"
            elif "TIGHT_STOP_OR_MISSED_BE" in tags:
                category = "TIGHT_STOP_REVERSAL"
                severity = "MEDIUM"
                attribution = "EXIT_MANAGEMENT"
            elif "VOLATILITY_SPIKE" in tags:
                category = "VOLATILITY_SPIKE"
                severity = "MEDIUM"
                attribution = "MARKET_CONDITION"
            elif "FALSE_SIGNAL" in tags:
                category = "FALSE_SIGNAL"
                severity = "MEDIUM"
                attribution = "STRATEGY_LIMITATION"
            else:
                category = "CLEAN_LOSS_CONTROLLED"
                severity = "LOW"
                attribution = "EXPECTED_RISK"

        return {
            "decision_id": did,
            "symbol": sym,
            "exchange": ex,
            "timeframe": tf,
            "strategy_id": strat,
            "direction": act,
            "market_regime": regime,
            "outcome_status": outcome,
            "mistake_category": category,
            "mistake_severity": severity,
            "attribution_source": attribution,
            "entry_timing_assessment": timing,
            "regime_verified": regime_ok,
            "stop_appropriate": stop_ok,
            "friction_eroded_edge": friction_bad,
            "followed_rules": followed,
            "mae_r": round(mae_r, 4),
            "mfe_r": round(mfe_r, 4),
            "net_pnl_inr": round(net, 2),
            "r_multiple": round(r_mult, 4),
            "details": {
                "tags": tags,
                "vwap_z": round(vwap_z, 3),
                "rsi_norm": round(rsi_norm, 3),
                "supertrend_dir": round(st_dir, 2),
                "atr_pct_norm": round(atr_norm, 3),
                "gross_pnl_inr": round(gross, 2),
                "transaction_costs_inr": round(costs, 2),
            },
            "analyzed_ist": now_ist_str(),
        }

    def analyze_and_persist_all(self, storage: AssistantStorage, limit: int = 1000) -> Dict[str, Any]:
        rows = storage.get_rl_experiences(limit=limit, status="FINALIZED", validity_status="TRAINABLE")
        directional = [r for r in rows if str(r.get("selected_action") or "").upper() in ("LONG", "SHORT")]
        analyzed: List[Dict[str, Any]] = []
        counts: Dict[str, int] = defaultdict(int)
        for exp in directional:
            res = self.analyze_experience(exp)
            storage.upsert_trade_mistake_analysis(res)
            counts[res["mistake_category"]] += 1
            analyzed.append(res)
        common_mistakes = sorted(
            [(cat, cnt) for cat, cnt in counts.items() if cat != "CLEAN_WINNER"],
            key=lambda kv: kv[1],
            reverse=True,
        )
        return {
            "total_analyzed": len(analyzed),
            "category_counts": dict(counts),
            "common_mistakes": [{"category": c, "count": n} for c, n in common_mistakes],
            "items": analyzed,
        }


def compute_strategy_regime_matrix(storage: AssistantStorage, limit: int = 2000) -> Dict[str, Any]:
    """
    Build strategy x market_regime and direction x regime matrices from TRAINABLE finalized
    PAPER/SHADOW RL experiences alongside independent shadow validation outcomes.
    """
    exps = storage.get_rl_experiences(limit=limit, status="FINALIZED", validity_status="TRAINABLE")
    trad_exps = [r for r in exps if str(r.get("selected_action") or "").upper() in ("LONG", "SHORT")]

    by_regime: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_strategy: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_strat_reg: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    by_dir_reg: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)

    for r in trad_exps:
        reg = _resolved_regime(r)
        strat = _resolved_strategy(r)
        act = str(r.get("selected_action") or "").upper()
        by_regime[reg].append(r)
        by_strategy[strat].append(r)
        by_strat_reg[(strat, reg)].append(r)
        by_dir_reg[(act, reg)].append(r)

    regime_perf = {k: _compute_bucket_stats(v) for k, v in sorted(by_regime.items())}
    strategy_perf = {k: _compute_bucket_stats(v) for k, v in sorted(by_strategy.items())}
    matrix = []
    no_trade_conditions = []
    for (strat, reg), v in sorted(by_strat_reg.items()):
        st = _compute_bucket_stats(v)
        entry = {"strategy_id": strat, "market_regime": reg, **st}
        matrix.append(entry)
        if st["sample_size"] >= 5 and (st["expectancy_r"] < -0.20 or st["cost_drag_pct"] >= 70.0):
            no_trade_conditions.append({
                "strategy_id": strat,
                "market_regime": reg,
                "sample_size": st["sample_size"],
                "expectancy_r": st["expectancy_r"],
                "win_rate_pct": st["win_rate_pct"],
                "status": "STATISTICALLY_SUPPORTED" if st["sample_size"] >= 30 else "HYPOTHESIS_ONLY",
                "reason": (
                    f"Negative expectancy ({st['expectancy_r']:+.3f}R, PF={st['profit_factor']})"
                    if st["expectancy_r"] < -0.20
                    else f"Charges/slippage consume {st['cost_drag_pct']}% of gross profit"
                ),
            })

    dir_regime = [
        {"direction": d_k, "market_regime": r_k, **_compute_bucket_stats(v)}
        for (d_k, r_k), v in sorted(by_dir_reg.items())
    ]

    # Aggregate directional shadow_signals outcomes separately (never conflated with executed paper trades)
    shadow_rows = storage.get_shadow_signals(limit=min(limit, 1500), evaluation_status="RESOLVED")
    shadow_resolved = [
        s for s in shadow_rows
        if str(s.get("decision") or "").upper() in ("LONG", "SHORT")
    ]
    sh_by_sr: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for s in shadow_resolved:
        sh_by_sr[(str(s.get("strategy_id") or "UNSPECIFIED"), str(s.get("market_regime") or "UNVERIFIED").upper())].append(s)
    shadow_matrix = {
        f"{k[0]}|{k[1]}": _compute_bucket_stats([
            {
                "net_pnl_inr": x.get("net_pnl_inr"),
                "gross_pnl_inr": x.get("gross_pnl_inr"),
                "transaction_costs_inr": float(x.get("charges_inr") or 0.0) + float(x.get("slippage_inr") or 0.0),
                "r_multiple": x.get("realized_r"),
                "mae_r": x.get("mae_r"),
                "mfe_r": x.get("mfe_r"),
                "final_reward": x.get("reward_final"),
            }
            for x in v
        ])
        for k, v in sh_by_sr.items()
    }

    return {
        "total_trainable_trades": len(trad_exps),
        "by_regime": regime_perf,
        "by_strategy": strategy_perf,
        "strategy_regime_matrix": matrix,
        "direction_regime_matrix": dir_regime,
        "shadow_validation_by_strategy_regime": shadow_matrix,
        "recommended_no_trade_conditions": no_trade_conditions,
    }


class KnowledgeBaseManager:
    """
    Manages the ai_learnings Knowledge Base with strict evidence-first progression:
      DISCOVERED -> UNDER_REVIEW -> BACKTESTED -> SHADOW_VALIDATED -> APPROVED | REJECTED.
    Hypotheses can reject themselves if wider paper/shadow samples contradict initial patterns.
    """

    def __init__(self, storage: AssistantStorage, min_discover: int = 5, min_review: int = 12, min_validate: int = 30):
        self.storage = storage
        self.min_discover = max(3, int(min_discover))
        self.min_review = max(self.min_discover + 1, int(min_review))
        self.min_validate = max(self.min_review + 1, int(min_validate))

    def _determine_lifecycle_state(
        self,
        *,
        sample_size: int,
        is_adverse_hypothesis: bool,
        obs_exp_r: float,
        obs_pf: float,
        shadow_stats: Optional[Dict[str, Any]],
        existing_status: Optional[str],
    ) -> Tuple[str, str, str]:
        """
        Determine lifecycle stage and validation status honestly.
        Returns (status, validation_status, reason).
        """
        if existing_status == "APPROVED":
            return "APPROVED", "OPERATOR_APPROVED", "Preserving operator-approved rule."

        sh_n = int((shadow_stats or {}).get("sample_size") or 0)
        sh_exp = float((shadow_stats or {}).get("expectancy_r") or 0.0)
        # profit_factor is None when there are no losses yet: that is strong, not zero
        _sh_pf_raw = (shadow_stats or {}).get("profit_factor")
        sh_pf = float(_sh_pf_raw) if _sh_pf_raw is not None else float("inf")

        # Reject hypothesis if broader out-of-sample / shadow evidence contradicts the initial claim
        if sh_n >= self.min_review:
            if is_adverse_hypothesis and sh_exp >= 0.05 and sh_pf >= 1.15:
                return (
                    "REJECTED",
                    "CONTRADICTED_BY_SHADOW",
                    f"Rejected: wider shadow validation (n={sh_n}) shows positive expectancy {sh_exp:+.3f}R (PF={sh_pf}).",
                )
            if (not is_adverse_hypothesis) and sh_exp < 0.0 and sh_pf < 1.0:
                return (
                    "REJECTED",
                    "CONTRADICTED_BY_SHADOW",
                    f"Rejected: wider shadow validation (n={sh_n}) failed to sustain edge (exp={sh_exp:+.3f}R, PF={sh_pf}).",
                )

        if sample_size >= self.min_validate and sh_n >= self.min_review:
            confirmed = (
                (is_adverse_hypothesis and obs_exp_r < -0.10 and sh_exp <= 0.0)
                or ((not is_adverse_hypothesis) and obs_exp_r >= 0.15 and obs_pf >= 1.25 and sh_exp >= 0.10)
            )
            if confirmed:
                return (
                    "SHADOW_VALIDATED",
                    "VALIDATED_AWAITING_APPROVAL",
                    f"Consistent across {sample_size} paper and {sh_n} shadow samples (never auto-promoted to live).",
                )
            return "REJECTED", "FAILED_VALIDATION", "Failed post-cost consistency threshold across paper + shadow samples."

        if sh_n >= self.min_review:
            return (
                "BACKTESTED" if sample_size >= self.min_review else "UNDER_REVIEW",
                "IN_PROGRESS",
                f"Shadow comparison available (shadow n={sh_n}, paper n={sample_size}); awaiting {self.min_validate}-sample gate.",
            )

        if sample_size >= self.min_review:
            return "UNDER_REVIEW", "IN_REVIEW", f"Emerging sample (n={sample_size}); requires >={self.min_validate} trades and shadow validation."

        return "DISCOVERED", "PENDING", f"Preliminary pattern (n={sample_size} < {self.min_review}); do NOT convert to rule."

    def refresh_learnings(self, report_date: Optional[str] = None) -> Dict[str, Any]:
        rdate = str(report_date or datetime.datetime.now(IST).strftime("%Y-%m-%d"))
        mat = compute_strategy_regime_matrix(self.storage)
        mistakes = MistakeAnalysisEngine().analyze_and_persist_all(self.storage)
        existing_map = {x["learning_id"]: x for x in self.storage.list_ai_learnings(limit=500)}
        all_exps = self.storage.get_rl_experiences(limit=2000, status="FINALIZED", validity_status="TRAINABLE")

        created_or_updated: List[Dict[str, Any]] = []

        # 1. Discover Strategy x Regime weaknesses and strengths
        sh_matrix = mat.get("shadow_validation_by_strategy_regime") or {}
        for row in mat.get("strategy_regime_matrix") or []:
            n = int(row["sample_size"])
            if n < self.min_discover:
                continue
            strat = row["strategy_id"]
            reg = row["market_regime"]
            exp_r = float(row["expectancy_r"])
            pf = float(row["profit_factor"] or 0.0)
            wr = float(row["win_rate_pct"])

            is_adverse = (exp_r <= -0.10 or wr < 42.0 or pf < 0.90)
            is_strong = (exp_r >= 0.25 and pf >= 1.35 and wr >= 55.0)
            if not (is_adverse or is_strong):
                continue

            lid = f"lrn_sr_{strat}_{reg}".upper()[:64]
            sh_stats = sh_matrix.get(f"{strat}|{reg}")
            prev = existing_map.get(lid)
            status, val_status, lifecycle_note = self._determine_lifecycle_state(
                sample_size=n,
                is_adverse_hypothesis=is_adverse,
                obs_exp_r=exp_r,
                obs_pf=pf,
                shadow_stats=sh_stats,
                existing_status=(prev or {}).get("status"),
            )
            supp_ids = [
                str(e["decision_id"]) for e in all_exps
                if _resolved_strategy(e) == strat and _resolved_regime(e) == reg
            ][:50]

            if is_adverse:
                title = f"{strat} underperforms during {reg} conditions"
                desc = (
                    f"{strat} in {reg}: {wr:.1f}% win rate, {exp_r:+.3f}R expectancy, PF={pf:.2f}, "
                    f"Net INR {row['net_pnl_inr']:+,.2f} across {n} finalized experiences."
                )
                proposal = f"Investigate NO_TRADE or stricter confluence gate for {strat} when regime={reg}."
            else:
                title = f"{strat} shows positive edge in {reg}"
                desc = (
                    f"{strat} in {reg}: {wr:.1f}% win rate, {exp_r:+.3f}R expectancy, PF={pf:.2f}, "
                    f"Net INR {row['net_pnl_inr']:+,.2f} across {n} finalized experiences."
                )
                proposal = f"Prioritize {strat} candidates during {reg} only if OOS shadow validation confirms edge."

            saved = self.storage.upsert_ai_learning({
                "learning_id": lid,
                "discovery_date": (prev or {}).get("discovery_date") or rdate,
                "title": title,
                "description": desc,
                "supporting_evidence": f"n={n} finalized experiences ({row['wins']}W/{row['losses']}L). {lifecycle_note}",
                "proposed_improvement": proposal,
                "status": status,
                "related_module": "core/strategy_engine.py",
                "implementation_date": (prev or {}).get("implementation_date") or "",
                "validation_status": val_status,
                "performance_after": lifecycle_note,
                "market_regime": reg,
                "strategy_id": strat,
                "sample_size": n,
                "confidence_level": _confidence_label(n),
                "historical_metrics": row,
                "validation_metrics": sh_stats or {},
                "supporting_experience_ids": supp_ids,
            })
            created_or_updated.append(saved)

        # 2. Discover Regime-level overall patterns (even across strategies, e.g. TRENDING_UP vs TRENDING_DOWN)
        for reg, r_st in (mat.get("by_regime") or {}).items():
            n = int(r_st["sample_size"])
            if n < max(8, self.min_discover):
                continue
            exp_r = float(r_st["expectancy_r"])
            wr = float(r_st["win_rate_pct"])
            pf = float(r_st["profit_factor"])
            is_adverse = (exp_r <= -0.05 and wr < 45.0)
            is_strong = (exp_r >= 0.15 and wr >= 60.0 and pf >= 1.30)
            if not (is_adverse or is_strong):
                continue
            lid = f"lrn_regime_{reg}".upper()[:64]
            prev = existing_map.get(lid)
            status, val_status, lifecycle_note = self._determine_lifecycle_state(
                sample_size=n,
                is_adverse_hypothesis=is_adverse,
                obs_exp_r=exp_r,
                obs_pf=pf,
                shadow_stats=None,
                existing_status=(prev or {}).get("status"),
            )
            supp_ids = [str(e["decision_id"]) for e in all_exps if _resolved_regime(e) == reg][:50]
            title = (
                f"Weak expectancy observed in {reg} regime ({wr:.1f}% WR)"
                if is_adverse
                else f"Favorable follow-through observed in {reg} regime ({wr:.1f}% WR)"
            )
            saved = self.storage.upsert_ai_learning({
                "learning_id": lid,
                "discovery_date": (prev or {}).get("discovery_date") or rdate,
                "title": title,
                "description": (
                    f"Across {n} finalized experiences in {reg}: WR={wr:.1f}%, Exp={exp_r:+.3f}R, "
                    f"Avg Reward={r_st['avg_reward']:+.3f}R, Net=INR {r_st['net_pnl_inr']:+,.2f}."
                ),
                "supporting_evidence": f"n={n} finalized trades. {lifecycle_note}",
                "proposed_improvement": (
                    f"Tighten directional entry confirmation / raise R:R floor in {reg}."
                    if is_adverse
                    else f"Preserve current filtering structure in {reg}; monitor to n>=30."
                ),
                "status": status,
                "related_module": "core/rl/intelligence.py",
                "validation_status": val_status,
                "performance_after": lifecycle_note,
                "market_regime": reg,
                "strategy_id": "ALL_STRATEGIES",
                "sample_size": n,
                "confidence_level": _confidence_label(n),
                "historical_metrics": r_st,
                "supporting_experience_ids": supp_ids,
            })
            created_or_updated.append(saved)

        # 3. Discover Recurring Mistake Clusters (e.g., FRICTION_EROSION, TIGHT_STOP_REVERSAL, LATE_CHASE)
        for cm in mistakes.get("common_mistakes") or []:
            cat = cm["category"]
            cnt = int(cm["count"])
            if cat == "CLEAN_LOSS_CONTROLLED" or cnt < 3:
                continue
            lid = f"lrn_mistake_{cat}".upper()[:64]
            prev = existing_map.get(lid)
            matching = [x for x in (mistakes.get("items") or []) if x.get("mistake_category") == cat]
            net_impact = round(sum(float(x.get("net_pnl_inr") or 0.0) for x in matching), 2)
            avg_r_m = round(sum(float(x.get("r_multiple") or 0.0) for x in matching) / max(1, len(matching)), 3)
            status = "UNDER_REVIEW" if cnt >= 10 else "DISCOVERED"
            if (prev or {}).get("status") in ("APPROVED", "REJECTED", "SHADOW_VALIDATED"):
                status = prev["status"]
            saved = self.storage.upsert_ai_learning({
                "learning_id": lid,
                "discovery_date": (prev or {}).get("discovery_date") or rdate,
                "title": f"Recurring mistake cluster: {cat} ({cnt} trades)",
                "description": (
                    f"{cnt} closed trades exhibited {cat} (net impact INR {net_impact:+,.2f}, avg R={avg_r_m:+.3f})."
                ),
                "supporting_evidence": f"Post-trade diagnostics across {cnt} trades.",
                "proposed_improvement": _proposal_for_mistake(cat),
                "status": status,
                "related_module": "core/paper_trading.py",
                "validation_status": "IN_REVIEW" if status == "UNDER_REVIEW" else "PENDING",
                "performance_after": f"Identified across {cnt} closed trades.",
                "market_regime": "MULTI_REGIME",
                "strategy_id": "PORTFOLIO",
                "sample_size": cnt,
                "confidence_level": _confidence_label(cnt),
                "historical_metrics": {"count": cnt, "net_impact_inr": net_impact, "avg_r": avg_r_m},
                "supporting_experience_ids": [x["decision_id"] for x in matching[:30]],
            })
            created_or_updated.append(saved)

        return {
            "matrix": mat,
            "mistakes": mistakes,
            "learnings_updated": len(created_or_updated),
            "learnings": self.storage.list_ai_learnings(limit=100),
        }


def _proposal_for_mistake(category: str) -> str:
    proposals = {
        "FRICTION_EROSION": "Enforce higher minimum target distance relative to statutory + slippage costs (>= 3.5x cost).",
        "TIGHT_STOP_REVERSAL": "Evaluate Variant B partial booking or earlier breakeven step once MFE reaches >= +0.8R.",
        "LATE_CHASE": "Require pullback entry near VWAP/EMA9 instead of entries extended > 2.0 ATR from VWAP.",
        "PREMATURE_ENTRY": "Require Supertrend + EMA9/21 directional agreement before entry fill.",
        "REGIME_MISMATCH": "Penalize counter-trend entries via regime alignment filter / NO_TRADE preference.",
        "VOLATILITY_SPIKE": "Skip or reduce size when ATR% exceeds volatility regime cap.",
        "FALSE_SIGNAL": "Review underlying indicator confirmation across multiple timeframes.",
    }
    return proposals.get(category, "Continue collecting post-trade context before adjusting parameters.")


def build_what_dhanvix_learned_today(storage: AssistantStorage, report_date: Optional[str] = None) -> Dict[str, Any]:
    """
    Assemble the structured 'WHAT DID DHANVIX LEARN TODAY?' intelligence summary,
    strictly separating OBSERVED, DISCOVERED, VALIDATED, and IMPLEMENTED knowledge.
    """
    rdate = str(report_date or datetime.datetime.now(IST).strftime("%Y-%m-%d"))
    with storage.lock:
        pp_rows = [
            dict(r) for r in storage.conn.execute(
                "SELECT * FROM paper_positions WHERE opened_ist LIKE ? OR closed_ist LIKE ? ORDER BY opened_ist DESC LIMIT 500",
                (f"{rdate}%", f"{rdate}%"),
            ).fetchall()
        ]
    pp_closed = [p for p in pp_rows if str(p.get("status") or "").upper() == "CLOSED"]
    pp_wins = sum(1 for p in pp_closed if float(p.get("net_pnl_inr") or 0.0) > 0.0)
    pp_net = round(sum(float(p.get("net_pnl_inr") or 0.0) for p in pp_closed), 2)
    pp_cost = round(sum(float(p.get("charges_inr") or 0.0) + float(p.get("slippage_inr") or 0.0) for p in pp_closed), 2)

    all_exps = storage.get_rl_experiences(limit=2000)
    fin_exps = [e for e in all_exps if str(e.get("status") or "").upper() == "FINALIZED"]
    open_exps = [e for e in all_exps if str(e.get("status") or "").upper() != "FINALIZED"]
    today_exps = [e for e in fin_exps if str(e.get("finalized_ist") or e.get("exit_timestamp") or "").startswith(rdate)]

    mat = compute_strategy_regime_matrix(storage)
    mistakes_rows = storage.list_trade_mistake_analyses(limit=500)
    today_mistakes = [m for m in mistakes_rows if str(m.get("analyzed_ist") or "").startswith(rdate)]
    mistake_counts: Dict[str, int] = defaultdict(int)
    mistake_r_sums: Dict[str, float] = defaultdict(float)
    mistake_attrs: Dict[str, str] = {}
    for m in (mistakes_rows or []):
        cat = str(m.get("mistake_category") or "")
        if cat and cat != "CLEAN_WINNER":
            mistake_counts[cat] += 1
            mistake_r_sums[cat] += float(m.get("r_multiple") or 0.0)
            if cat not in mistake_attrs and m.get("attribution_source"):
                mistake_attrs[cat] = str(m.get("attribution_source"))
    top_mistakes = [
        {
            "category": c,
            "mistake_category": c,
            "count": n,
            "attribution": mistake_attrs.get(c, "STRATEGY_REVIEW"),
            "avg_r_multiple": round(mistake_r_sums[c] / max(1, n), 3),
        }
        for c, n in sorted(mistake_counts.items(), key=lambda kv: kv[1], reverse=True)
    ]

    learnings = storage.list_ai_learnings(limit=200)
    by_status: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for l in learnings:
        by_status[str(l.get("status") or "DISCOVERED").upper()].append(l)

    rl_jobs = storage.get_rl_training_jobs(limit=15)
    today_jobs = [j for j in rl_jobs if str(j.get("started_ist") or "").startswith(rdate)]
    latest_job = today_jobs[0] if today_jobs else (rl_jobs[0] if rl_jobs else None)
    models = storage.get_rl_models(limit=15)
    active_model = storage.get_active_rl_model()
    latest_model = models[0] if models else None

    active_tm = (active_model or {}).get("test_metrics") or {}
    cand_tm = (latest_model or {}).get("test_metrics") or {}
    improved_against_baseline = bool(
        latest_model
        and latest_model.get("gate_passed")
        and float(cand_tm.get("expectancy_r") or 0.0) > float(active_tm.get("expectancy_r") or 0.0)
    )

    uncertainties = [
        f"Finalized RL sample size is {len(fin_exps)} (production promotion requires >= 300 trainable experiences and >= 100 unseen OOS trades).",
        f"Open/unresolved RL experiences awaiting outcome: {len(open_exps)}.",
    ]
    if not active_model:
        uncertainties.append("Active approved RL production model is NONE — DHANVIX remains in deterministic fallback + manual decision-support mode.")
    if mat.get("recommended_no_trade_conditions"):
        uncertainties.append(f"{len(mat['recommended_no_trade_conditions'])} strategy/regime combinations flagged as preliminary adverse hypotheses (need >= 30 samples for rule validation).")

    tomorrow_focus = [
        "Accumulate finalized PAPER & Shadow experiences across TRENDING_UP, TRENDING_DOWN, RANGING, and BREAKOUT regimes.",
        "Validate top recurring mistake clusters (friction erosion, premature entries, tight stops) against shadow outcomes.",
        "Re-run OOS + bootstrap confidence gate once trainable sample grows; keep auto-promotion disabled.",
    ]

    return {
        "date": rdate,
        "generated_ist": now_ist_str(),
        "counts": {
            "total_experiences": len(all_exps),
            "finalized_experiences": len(fin_exps),
            "awaiting_outcomes": len(open_exps),
            "today_newly_learned": len(today_exps),
            "total_mistakes_analyzed": len(mistakes_rows),
            "today_mistakes_analyzed": len(today_mistakes),
        },
        "knowledge_tiers": {
            "OBSERVED": [
                f"Paper Trading ({rdate}): {len(pp_closed)} closed trades ({pp_wins}W/{len(pp_closed)-pp_wins}L), Net INR {pp_net:+,.2f} (Charges+Slippage INR {pp_cost:,.2f}).",
                f"RL Finalized Dataset: {len(fin_exps)} total finalized experiences (+{len(today_exps)} finalized on {rdate}).",
            ],
            "DISCOVERED": [l.get("title") for l in by_status.get("DISCOVERED", []) + by_status.get("UNDER_REVIEW", [])][:8],
            "VALIDATED": [l.get("title") for l in by_status.get("SHADOW_VALIDATED", []) + by_status.get("BACKTESTED", [])][:8],
            "REJECTED": [l.get("title") for l in by_status.get("REJECTED", [])][:8],
            "IMPLEMENTED": [l.get("title") for l in by_status.get("APPROVED", [])][:8],
        },
        "paper_summary": {
            "trades_total_today": len(pp_rows),
            "closed_today": len(pp_closed),
            "wins_today": pp_wins,
            "net_pnl_inr": pp_net,
            "charges_slippage_inr": pp_cost,
        },
        "regime_performance": mat.get("by_regime") or {},
        "strategy_performance": mat.get("by_strategy") or {},
        "strategy_regime_matrix": mat.get("strategy_regime_matrix") or [],
        "recommended_no_trade_conditions": mat.get("recommended_no_trade_conditions") or [],
        "common_mistakes": top_mistakes[:8],
        "learnings_by_status": {
            "DISCOVERED": by_status.get("DISCOVERED", []),
            "UNDER_REVIEW": by_status.get("UNDER_REVIEW", []),
            "BACKTESTED": by_status.get("BACKTESTED", []),
            "SHADOW_VALIDATED": by_status.get("SHADOW_VALIDATED", []),
            "APPROVED": by_status.get("APPROVED", []),
            "REJECTED": by_status.get("REJECTED", []),
        },
        "training_status": {
            "last_job": latest_job,
            "production_model": active_model,
            "latest_candidate": latest_model,
            "improved_against_baseline": improved_against_baseline,
            "model_verdict": (
                "IMPROVED_CANDIDATE_AWAITING_APPROVAL"
                if improved_against_baseline
                else (
                    "INSUFFICIENT_DATA"
                    if (latest_model and latest_model.get("status") == "INSUFFICIENT_DATA")
                    else (
                        "CANDIDATE_REJECTED_BY_GOVERNANCE"
                        if (latest_model and latest_model.get("status") == "REJECTED")
                        else "NO_VALIDATED_IMPROVEMENT"
                    )
                )
            ),
        },
        "uncertainties": uncertainties,
        "tomorrow_plan": tomorrow_focus,
    }


def run_daily_learning_intelligence_pipeline(storage: AssistantStorage, report_date: Optional[str] = None) -> Dict[str, Any]:
    """
    Execute post-closure learning pipeline deterministically & idempotently:
      1. Repair legacy zeroed features & close orphaned unfilled PAPER RL experiences.
      2. Run MistakeAnalysisEngine across finalized trainable trades.
      3. Refresh structured ai_learnings Knowledge Base lifecycle.
      4. Build What-DHANVIX-Learned-Today summary.
    """
    rep = storage.migrate_repair_rl_experiences()
    kb = KnowledgeBaseManager(storage).refresh_learnings(report_date=report_date)
    summary = build_what_dhanvix_learned_today(storage, report_date=report_date)
    return {
        "ok": True,
        "repairs": rep,
        "learnings_updated": kb.get("learnings_updated", 0),
        "mistakes_analyzed": (kb.get("mistakes") or {}).get("total_analyzed", 0),
        "summary": summary,
    }
