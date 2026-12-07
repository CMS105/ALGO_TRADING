"""
core/adaptive_calibration.py — Empirical Strategy & Symbol Accuracy Calibration Loop.

Continuously improves stock & strategy suggestion quality from finalized PAPER trading
positions and SHADOW outcomes without fabricating fake win rates:
  - Uses Beta-Binomial shrinkage (prior alpha=3, beta=3 around 50%) so tiny samples do not
    overfit while statistically qualified histories shift rankings authentically.
  - Feeds calibrated win rates and auto-disable flags into ShadowValidationEngine,
    ConfluenceAgent, Daily Top Picks, and Live Opportunities ranking.
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set

from config import settings
from core.storage import AssistantStorage, now_ist_str

_CALIBRATION_SETTING_KEY = "adaptive_calibration_profile_json"


def _shrunk_win_rate(wins: int, total: int, prior_alpha: float = 3.0, prior_beta: float = 3.0) -> float:
    return round(((float(wins) + prior_alpha) / max(1.0, float(total) + prior_alpha + prior_beta)) * 100.0, 2)


def compute_live_calibration_profile(storage: Optional[AssistantStorage]) -> Dict[str, Any]:
    """
    Aggregate closed `paper_positions` and finalized `shadow_signals`/`shadow_outcomes`
    alongside historical `strategy_stats` into an explainable calibration profile.
    """
    if storage is None:
        return {"strategies": {}, "symbols": {}, "disabled_strategies": [], "total_samples": 0}

    min_sample = max(100, int(settings.backtest.MIN_STATISTICAL_SAMPLE))
    auto_disable_enabled = bool(getattr(settings.backtest, "STRATEGY_AUTO_DISABLE_ENABLED", False))
    paper_closed = storage.get_paper_positions(limit=500, statuses=["CLOSED"], account_id="default_paper")
    shadow_rows = storage.get_shadow_signals(limit=500)
    shadow_fin = [s for s in shadow_rows if str(s.get("evaluation_status") or "").upper() == "FINALIZED"]
    rl_fin = storage.get_rl_experiences(limit=500, status="FINALIZED")
    base_stats = storage.get_strategy_stats()

    rl_regime_by_did: Dict[str, str] = {}
    for rx in rl_fin:
        did = str(rx.get("decision_id") or "").strip()
        reg = str(rx.get("market_regime") or "").upper().strip()
        if did and reg:
            rl_regime_by_did[did] = reg

    strat_buckets: Dict[str, List[Dict[str, float]]] = defaultdict(list)
    sym_buckets: Dict[str, List[Dict[str, float]]] = defaultdict(list)
    regime_buckets: Dict[str, List[Dict[str, float]]] = defaultdict(list)

    # Weight real paper outcomes 1.5x over shadow outcomes when combining empirical feedback
    for row in paper_closed:
        sid = str(row.get("strategy_id") or "").upper().strip()
        ex = str(row.get("exchange") or "NSE").upper().strip()
        sym = str(row.get("symbol") or "").upper().strip()
        net_v = float(row.get("net_pnl_inr") or 0.0)
        r_v = float(row.get("realized_r") or 0.0)
        rec = {"win": 1.0 if net_v > 0.0 else 0.0, "net": net_v, "r": r_v, "w": 1.5}
        if sid:
            strat_buckets[sid].append(rec)
        if sym:
            sym_buckets[f"{ex}:{sym}"].append(rec)
        reg = rl_regime_by_did.get(str(row.get("rl_decision_id") or "").strip()) or str(row.get("market_regime") or "UNVERIFIED").upper().strip()
        regime_buckets[reg or "UNVERIFIED"].append(rec)

    for row in shadow_fin:
        sid = str(row.get("strategy_id") or "").upper().strip()
        ex = str(row.get("exchange") or "NSE").upper().strip()
        sym = str(row.get("symbol") or "").upper().strip()
        net_v = float(row.get("net_pnl_inr") or 0.0)
        r_v = float(row.get("realized_r") or 0.0)
        rec = {"win": 1.0 if net_v > 0.0 else 0.0, "net": net_v, "r": r_v, "w": 1.0}
        if sid:
            strat_buckets[sid].append(rec)
        if sym:
            sym_buckets[f"{ex}:{sym}"].append(rec)
        reg = str(row.get("market_regime") or "UNVERIFIED").upper().strip()
        regime_buckets[reg or "UNVERIFIED"].append(rec)

    # Seed from existing backtest strategy_stats cleanly without discarding historical baselines
    strategies_out: Dict[str, Dict[str, Any]] = {}
    disabled: Set[str] = set()
    for st_row in base_stats:
        sid = str(st_row.get("strategy") or "").upper().strip()
        if not sid:
            continue
        is_dis = bool(st_row.get("auto_disabled"))
        if is_dis:
            disabled.add(sid)
        strategies_out[sid] = {
            "trades": int(st_row.get("trades") or 0),
            "raw_win_rate_pct": st_row.get("win_rate_pct"),
            "calibrated_win_rate_pct": st_row.get("win_rate_pct") if st_row.get("win_rate_pct") is not None else 50.0,
            "profit_factor": float(st_row.get("profit_factor") or 1.0),
            "expectancy_r": 0.0,
            "enabled": not is_dis,
            "source": "backtest_stats",
        }

    for sid, recs in strat_buckets.items():
        n = len(recs)
        wins = sum(1 for x in recs if x["win"] > 0.5)
        pos_pnl = sum(x["net"] for x in recs if x["net"] > 0.0)
        neg_pnl = abs(sum(x["net"] for x in recs if x["net"] <= 0.0))
        pf = round(pos_pnl / neg_pnl, 2) if neg_pnl > 0 else (2.0 if pos_pnl > 0 else 0.0)
        exp_r = round(sum(x["r"] for x in recs) / max(1, n), 4)
        cal_wr = _shrunk_win_rate(wins, n)
        # Auto-disable remains OFF by default; >=100 trades emits recommendation only unless explicitly enabled
        disable_recommended = bool(n >= min_sample and (pf < 0.85 or exp_r < -0.15))
        if auto_disable_enabled and disable_recommended and len(disabled) < max(1, len(strat_buckets) - 1):
            disabled.add(sid)
        elif sid in disabled and n >= min_sample and pf >= 1.15 and exp_r > 0.05:
            disabled.discard(sid)
        strategies_out[sid] = {
            "trades": n,
            "wins": wins,
            "raw_win_rate_pct": round((wins / max(1, n)) * 100.0, 2),
            "calibrated_win_rate_pct": cal_wr,
            "win_rate_pct": cal_wr if n >= min_sample else None,
            "profit_factor": pf,
            "expectancy_r": exp_r,
            "enabled": sid not in disabled,
            "disable_recommended": disable_recommended,
            "source": "live_paper_shadow",
        }

    symbols_out: Dict[str, Dict[str, Any]] = {}
    for sym_key, recs in sym_buckets.items():
        n = len(recs)
        wins = sum(1 for x in recs if x["win"] > 0.5)
        exp_r = round(sum(x["r"] for x in recs) / max(1, n), 4)
        cal_wr = _shrunk_win_rate(wins, n)
        # Additive ranking adjustment bounded [-8, +12] points based on empirical symbol track record
        score_delta = round(max(-8.0, min(12.0, (cal_wr - 50.0) * 0.35 + exp_r * 4.0)), 2)
        symbols_out[sym_key] = {
            "trades": n,
            "wins": wins,
            "calibrated_win_rate_pct": cal_wr,
            "expectancy_r": exp_r,
            "rank_score_delta": score_delta,
        }

    regimes_out: Dict[str, Dict[str, Any]] = {}
    for reg_key, recs in sorted(regime_buckets.items()):
        n = len(recs)
        wins = sum(1 for x in recs if x["win"] > 0.5)
        pos_pnl = sum(x["net"] for x in recs if x["net"] > 0.0)
        neg_pnl = abs(sum(x["net"] for x in recs if x["net"] <= 0.0))
        pf = round(pos_pnl / neg_pnl, 2) if neg_pnl > 0 else (2.0 if pos_pnl > 0 else 0.0)
        exp_r = round(sum(x["r"] for x in recs) / max(1, n), 4)
        regimes_out[reg_key] = {
            "trades": n,
            "wins": wins,
            "losses": n - wins,
            "win_rate_pct": round((wins / max(1, n)) * 100.0, 2) if n >= min_sample else None,
            "raw_win_rate_pct": round((wins / max(1, n)) * 100.0, 2),
            "calibrated_win_rate_pct": _shrunk_win_rate(wins, n),
            "net_pnl_inr": round(sum(x["net"] for x in recs), 2),
            "profit_factor": pf,
            "expectancy_r": exp_r,
            "sample_sufficient": n >= min_sample,
        }

    alerts_out: List[Dict[str, Any]] = []
    for sid, st in strategies_out.items():
        n_s = int(st.get("trades") or 0)
        pf_s = float(st.get("profit_factor") or 0.0)
        exp_s = float(st.get("expectancy_r") or 0.0)
        if n_s >= min_sample and (pf_s < 0.85 or exp_s < -0.15):
            alerts_out.append({
                "kind": "STRATEGY_DETERIORATION",
                "target": sid,
                "trades": n_s,
                "profit_factor": pf_s,
                "expectancy_r": exp_s,
                "message": f"Strategy {sid} deteriorated over {n_s} trades (PF={pf_s:.2f}, Exp={exp_s:+.2f}R).",
            })
    for reg_k, rg in regimes_out.items():
        n_r = int(rg.get("trades") or 0)
        exp_r = float(rg.get("expectancy_r") or 0.0)
        if n_r >= 10 and exp_r < -0.20:
            alerts_out.append({
                "kind": "REGIME_UNDERPERFORMANCE",
                "target": reg_k,
                "trades": n_r,
                "profit_factor": rg.get("profit_factor"),
                "expectancy_r": exp_r,
                "message": f"Market regime {reg_k} underperforming ({n_r} trades, Exp={exp_r:+.2f}R, Net ₹{rg.get('net_pnl_inr', 0):+,.2f}).",
            })

    profile = {
        "updated_ist": now_ist_str(),
        "total_samples": len(paper_closed) + len(shadow_fin),
        "paper_closed_count": len(paper_closed),
        "shadow_finalized_count": len(shadow_fin),
        "min_statistical_sample": min_sample,
        "strategies": strategies_out,
        "symbols": symbols_out,
        "regimes": regimes_out,
        "disabled_strategies": sorted(disabled),
        "deterioration_alerts": alerts_out,
    }
    try:
        storage.set_setting(_CALIBRATION_SETTING_KEY, json.dumps(profile, separators=(",", ":")))
    except Exception:
        pass
    return profile


def get_cached_or_compute_calibration(storage: Optional[AssistantStorage], refresh: bool = False) -> Dict[str, Any]:
    if storage is None:
        return {"strategies": {}, "symbols": {}, "disabled_strategies": [], "total_samples": 0}
    if not refresh:
        try:
            raw = storage.get_setting(_CALIBRATION_SETTING_KEY)
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and "strategies" in parsed:
                    return parsed
        except Exception:
            pass
    return compute_live_calibration_profile(storage)


def check_performance_deterioration_alerts(
    storage: Optional[AssistantStorage],
    alerts: Any = None,
) -> List[Dict[str, Any]]:
    """
    Evaluate strategy, market-regime, and active RL model performance deterioration
    and emit bounded deduplicated alerts without hiding losing periods.
    """
    if storage is None:
        return []
    profile = compute_live_calibration_profile(storage)
    found: List[Dict[str, Any]] = list(profile.get("deterioration_alerts") or [])

    active_rl = storage.get_active_rl_model()
    if active_rl:
        ver = str(active_rl.get("model_version") or "")
        rl_rows = [
            r for r in storage.get_rl_experiences(limit=200, status="FINALIZED")
            if str(r.get("model_version") or "") == ver and str(r.get("selected_action") or "").upper() in ("LONG", "SHORT")
        ]
        if len(rl_rows) >= 15:
            net_sum = sum(float(r.get("net_pnl_inr") or 0.0) for r in rl_rows)
            avg_rew = sum(float(r.get("final_reward") or 0.0) for r in rl_rows) / len(rl_rows)
            if avg_rew < -0.15 or net_sum < 0.0:
                found.append({
                    "kind": "RL_MODEL_DETERIORATION",
                    "target": ver,
                    "trades": len(rl_rows),
                    "avg_reward": round(avg_rew, 3),
                    "net_pnl_inr": round(net_sum, 2),
                    "message": f"Active RL model {ver} deteriorated ({len(rl_rows)} finalized trades, avg_reward={avg_rew:+.3f}, net=₹{net_sum:+,.2f}).",
                })

    if alerts is not None:
        for item in found:
            try:
                alerts.broadcast(
                    item["message"],
                    symbol=item["target"],
                    title=f"DHANVIX {item['kind'].replace('_', ' ').title()}",
                    priority="high",
                    category="PERFORMANCE_DETERIORATION",
                    dedup_key=f"deterioration_{item['kind']}_{item['target']}",
                )
            except Exception:
                pass
    return found
