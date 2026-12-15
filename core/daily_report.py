"""
core/daily_report.py — Automated Daily AI & RL Intelligence Report Collector & PDF Builder.

Collects strictly verified database records for a reporting date (Paper Trading,
RL Training, Finalized Experiences, EMA Crossovers & Pattern Research, Tracked Learnings,
Model Performance Comparison, Top 3 Opportunities, System Issues & Tomorrow's Plan),
renders a multi-page PDF via fpdf2, and persists both the file and DB snapshot.
"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fpdf import FPDF

from config import DATA_DIR
from core.storage import AssistantStorage, IST, now_ist_str


def _safe_ascii(text: Any) -> str:
    """Sanitize text for FPDF core fonts (replace ₹ with INR, strip unsupported glyphs)."""
    s = str(text if text is not None else "")
    s = s.replace("₹", "INR ").replace("—", "-").replace("–", "-").replace("•", "*")
    return s.encode("latin-1", "replace").decode("latin-1")


def _query_all(storage: AssistantStorage, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
    try:
        with storage.lock:
            rows = storage.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def collect_daily_report_snapshot(
    storage: AssistantStorage,
    orchestrator: Any = None,
    report_date: Optional[str] = None,
    trigger_mode: str = "MANUAL",
) -> Dict[str, Any]:
    """Assemble a strictly factual daily snapshot from PostgreSQL/SQLite."""
    rdate = str(report_date or datetime.datetime.now(IST).strftime("%Y-%m-%d"))
    gen_ist = now_ist_str()

    # 1. Paper Trading Performance (strictly separated from RL rewards)
    accts = _query_all(storage, "SELECT * FROM paper_accounts LIMIT 1")
    acct = accts[0] if accts else {}
    all_pp = _query_all(storage, "SELECT * FROM paper_positions ORDER BY opened_ist DESC LIMIT 1000")
    day_pp = [p for p in all_pp if str(p.get("opened_ist") or p.get("created_ist") or p.get("closed_ist") or "").startswith(rdate)]
    closed_day = [p for p in day_pp if str(p.get("status") or "").upper() == "CLOSED"]
    open_now = [p for p in all_pp if str(p.get("status") or "").upper() in ("OPEN", "PENDING", "PARTIALLY_CLOSED")]
    expired_day = [p for p in day_pp if str(p.get("status") or "").upper() == "EXPIRED"]
    invalid_day = [p for p in day_pp if str(p.get("status") or "").upper() == "INVALIDATED"]

    wins_day = [p for p in closed_day if float(p.get("net_pnl_inr") or 0.0) > 0]
    losses_day = [p for p in closed_day if float(p.get("net_pnl_inr") or 0.0) <= 0]
    long_day = [p for p in day_pp if str(p.get("direction") or "").upper() in ("LONG", "BUY")]
    short_day = [p for p in day_pp if str(p.get("direction") or "").upper() in ("SHORT", "SELL")]

    daily_realized = round(sum(float(p.get("net_pnl_inr") or 0.0) for p in closed_day), 2)
    daily_unrealized = round(float(acct.get("unrealized_pnl_inr") or 0.0), 2)
    daily_charges = round(sum(float(p.get("charges_inr") or 0.0) + float(p.get("slippage_inr") or 0.0) for p in closed_day), 2)
    gross_win = sum(float(p.get("net_pnl_inr") or 0.0) for p in wins_day)
    gross_loss = abs(sum(float(p.get("net_pnl_inr") or 0.0) for p in losses_day))
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else (2.0 if gross_win > 0 else 0.0)
    win_rate = round((len(wins_day) / len(closed_day)) * 100.0, 2) if closed_day else 0.0
    avg_win = round(gross_win / len(wins_day), 2) if wins_day else 0.0
    avg_loss = round(-(gross_loss / len(losses_day)), 2) if losses_day else 0.0
    expectancy_r = round(sum(float(p.get("r_multiple") or 0.0) for p in closed_day) / len(closed_day), 3) if closed_day else 0.0
    closing_eq = float(acct.get("equity_inr") or 100000.0)
    opening_eq = round(closing_eq - daily_realized, 2)
    daily_ret_pct = round((daily_realized / max(1.0, opening_eq)) * 100.0, 3)

    paper_section = {
        "opening_equity_inr": opening_eq,
        "closing_equity_inr": round(closing_eq, 2),
        "daily_realized_pnl_inr": daily_realized,
        "daily_unrealized_pnl_inr": daily_unrealized,
        "net_daily_pnl_inr": round(daily_realized + daily_unrealized, 2),
        "cumulative_realized_pnl_inr": round(float(acct.get("realized_pnl_inr") or 0.0), 2),
        "daily_return_pct": daily_ret_pct,
        "trades_opened": len(day_pp),
        "trades_closed": len(closed_day),
        "winning_trades": len(wins_day),
        "losing_trades": len(losses_day),
        "win_rate_pct": win_rate,
        "avg_profit_inr": avg_win,
        "avg_loss_inr": avg_loss,
        "profit_factor": pf,
        "expectancy_r": expectancy_r,
        "max_drawdown_pct": round(float(acct.get("max_drawdown_pct") or 0.0), 2),
        "charges_and_slippage_inr": daily_charges,
        "long_count": len(long_day),
        "short_count": len(short_day),
        "open_count": len(open_now),
        "expired_count": len(expired_day),
        "invalidated_count": len(invalid_day),
        "trades_table": [
            {
                "symbol": str(p.get("symbol") or ""),
                "direction": str(p.get("direction") or ""),
                "entry": round(float(p.get("fill_entry_price") or p.get("trigger_price") or p.get("entry_price") or 0.0), 2),
                "exit": (
                    round(float(p.get("exit_price") if p.get("exit_price") is not None else (p.get("last_mark_price") or 0.0)), 2)
                    if (p.get("exit_price") is not None or str(p.get("status") or "").upper() == "CLOSED")
                    else None
                ),
                "qty": int(p.get("qty_initial") or p.get("qty") or 0),
                "pnl": round(float(p.get("net_pnl_inr") or 0.0), 2),
                "outcome": str(p.get("status") or ""),
                "strategy": str(p.get("strategy_id") or p.get("strategy") or "CORE"),
            }
            for p in day_pp[:25]
        ],
    }

    # 2. RL Training Activity (strictly separated from Paper Trading P&L)
    rl_jobs = _query_all(storage, "SELECT * FROM rl_training_jobs ORDER BY id DESC LIMIT 20")
    day_rl_jobs = [j for j in rl_jobs if str(j.get("started_ist") or "").startswith(rdate)]
    rl_exps = _query_all(storage, "SELECT status, validity_status, market_regime, selected_action, final_reward, symbol FROM rl_experiences")
    finalized_exps = [e for e in rl_exps if str(e.get("status") or "").upper() == "FINALIZED"]
    open_exps = [e for e in rl_exps if str(e.get("status") or "").upper() != "FINALIZED"]
    rl_models = _query_all(storage, "SELECT * FROM rl_models ORDER BY created_ist DESC LIMIT 10")
    rl_oos = _query_all(storage, "SELECT * FROM rl_oos_evaluations ORDER BY eval_ist DESC LIMIT 10")

    completed_day = [j for j in day_rl_jobs if str(j.get("status") or "").upper() == "COMPLETED" and int(j.get("train_steps") or 0) > 0]
    skipped_day = [j for j in day_rl_jobs if "SKIPPED" in str(j.get("status") or "").upper()]
    failed_day = [j for j in day_rl_jobs if "FAIL" in str(j.get("status") or "").upper()]
    latest_job = day_rl_jobs[0] if day_rl_jobs else (rl_jobs[0] if rl_jobs else {})
    train_steps = sum(int(j.get("train_steps") or 0) for j in completed_day)
    exp_used = max([int(j.get("experience_count") or 0) for j in completed_day], default=0)

    if completed_day and train_steps > 0:
        rl_status = "TRAINED"
        rl_msg = f"Training executed: {train_steps} steps across {exp_used} finalized experiences."
    elif day_rl_jobs:
        rl_status = str(latest_job.get("status") or "SKIPPED")
        rl_msg = f"NO NEW MODEL TRAINING TODAY. ({latest_job.get('error') or rl_status})"
    else:
        rl_status = "NO_TRAINING_JOB_TODAY"
        rl_msg = "NO NEW MODEL TRAINING TODAY."

    active_models = [m for m in rl_models if m.get("is_active") or str(m.get("status") or "").upper() == "APPROVED"]
    curr_model_ver = str((completed_day[0].get("model_version") if completed_day else None) or (rl_models[0].get("model_version") if rl_models else "NONE_UNAPPROVED"))
    prev_model_ver = str(rl_models[1].get("model_version")) if len(rl_models) > 1 else "NONE"

    rl_section = {
        "training_status": rl_status,
        "summary_statement": rl_msg,
        "jobs_attempted": len(day_rl_jobs),
        "jobs_completed": len(completed_day),
        "jobs_skipped": len(skipped_day),
        "jobs_failed": len(failed_day),
        "finalized_experiences_total": len(finalized_exps),
        "open_or_unresolved_experiences": len(open_exps),
        "experiences_used_today": exp_used,
        "training_steps_today": train_steps,
        "algorithm": "Double DQN (PyTorch)",
        "previous_model_version": prev_model_ver,
        "current_model_version": curr_model_ver,
        "approved_production_model": str(active_models[0].get("model_version")) if active_models else "NONE (Baseline Only)",
        "models_stored_total": len(rl_models),
        "oos_evaluations_total": len(rl_oos),
    }

    # 3. What Did the AI Learn Today? & Pattern Discovery
    regime_stats: Dict[str, Dict[str, Any]] = {}
    for e in finalized_exps:
        reg = str(e.get("market_regime") or "UNKNOWN")
        st = regime_stats.setdefault(reg, {"count": 0, "wins": 0, "rewards": []})
        st["count"] += 1
        rew = float(e.get("final_reward") or 0.0)
        st["rewards"].append(rew)
        if rew > 0:
            st["wins"] += 1

    observations: List[Dict[str, Any]] = []
    for reg, st in regime_stats.items():
        n = st["count"]
        avg_r = round(sum(st["rewards"]) / max(1, n), 3)
        wr = round((st["wins"] / max(1, n)) * 100.0, 1)
        observations.append({
            "observation": f"Regime {reg}: avg reward {avg_r:+.3f}, win rate {wr}%",
            "sample_size": n,
            "validation": "STATISTICALLY_VALIDATED" if n >= 12 else "HYPOTHESIS (SMALL_SAMPLE)",
        })

    ema_crosses = _query_all(storage, "SELECT * FROM ema_crossover_events ORDER BY created_epoch DESC LIMIT 30")
    day_ema = [x for x in ema_crosses if str(x.get("detected_ist") or "").startswith(rdate)]

    # 4. Previous Learnings Implemented Today
    learnings = storage.list_ai_learnings(limit=150)
    implemented_today = [
        l for l in learnings
        if l.get("status") in ("IMPLEMENTED", "APPROVED")
        and (
            str(l.get("implementation_date") or "").startswith(rdate)
            or (l.get("status") == "APPROVED" and str(l.get("updated_ist") or "").startswith(rdate))
        )
    ]
    under_impl = [
        l for l in learnings
        if l.get("status") in ("DISCOVERED", "UNDER_REVIEW", "UNDER_RESEARCH", "BACKTESTED", "APPROVED", "TESTING")
    ]
    validated_l = [l for l in learnings if l.get("status") in ("VALIDATED", "SHADOW_VALIDATED", "APPROVED")]
    rejected_l = [l for l in learnings if l.get("status") in ("REJECTED", "ROLLED_BACK")]

    try:
        from core.rl.intelligence import build_what_dhanvix_learned_today

        what_learned_today = build_what_dhanvix_learned_today(storage, report_date=rdate)
    except Exception:
        what_learned_today = {}

    # 5. Model Performance Comparison ("IS THE AI GETTING BETTER?")
    if len(rl_oos) >= 2:
        curr_e, prev_e = rl_oos[0], rl_oos[1]
        exp_diff = round(float(curr_e.get("expectancy_r") or 0.0) - float(prev_e.get("expectancy_r") or 0.0), 3)
        wr_diff = round(float(curr_e.get("win_rate_pct") or 0.0) - float(prev_e.get("win_rate_pct") or 0.0), 2)
        imp_status = "IMPROVED" if exp_diff > 0 else ("DETERIORATED" if exp_diff < 0 else "UNCHANGED")
        comp_msg = f"Latest OOS vs previous: expectancy delta {exp_diff:+.3f}R, win rate delta {wr_diff:+.2f}%."
    else:
        imp_status = "INSUFFICIENT_EVIDENCE"
        comp_msg = "INSUFFICIENT EVIDENCE TO CONFIRM MODEL IMPROVEMENT."

    # 6. Top 3 Stock Research Summary & Daily Issues
    picks_rows = _query_all(storage, "SELECT * FROM monitored_picks WHERE trade_date = ? ORDER BY id ASC LIMIT 3", (rdate,))
    failed_jobs = _query_all(storage, "SELECT job_id, job_type, status, last_error AS error_text, updated_ist FROM background_jobs WHERE status IN ('FAILED', 'DEAD_LETTER') ORDER BY updated_ist DESC LIMIT 10")

    # 7. Predictive Chart Engine Metrics (strictly separated from Paper P&L and RL rewards)
    from core.predictions.repository import PredictionRepository
    pred_repo = PredictionRepository(storage)
    pred_summary = pred_repo.get_performance_summary()
    pred_models = pred_repo.list_model_versions(limit=30)
    pred_hist = pred_repo.list_forecast_history(limit=50).get("items") or []
    day_forecasts = [f for f in pred_hist if str(f.get("created_at") or "").startswith(rdate)]
    models_needing_review = [m for m in pred_models if str(m.get("drift_status") or "").upper() == "NEEDS_REVIEW" or str(m.get("approval_status") or "").upper() == "NEEDS_REVIEW"]
    dq_warnings = [f"{f['symbol']} ({f['timeframe']}): {f.get('data_freshness_label')}/{f.get('data_quality_status')}" for f in day_forecasts if f.get("data_freshness_label") in ("STALE", "UNAVAILABLE") or f.get("data_quality_status") != "OK"]
    eval_outcomes_day = _query_all(
        storage,
        "SELECT o.*, r.symbol, r.timeframe FROM forecast_outcomes o JOIN forecast_runs r ON r.forecast_id = o.forecast_id WHERE o.evaluation_status = 'EVALUATED' AND o.outcome_timestamp LIKE ? ORDER BY o.mae_error DESC LIMIT 8",
        (f"{rdate}%",),
    )

    return {
        "report_id": f"rep_{rdate}",
        "report_date": rdate,
        "generated_ist": gen_ist,
        "trigger_mode": trigger_mode,
        "paper_trading": paper_section,
        "rl_training": rl_section,
        "learnings_today": {
            "observations": observations,
            "ema_crossovers_today": len(day_ema),
            "ema_crossovers_sample": day_ema[:8],
        },
        "learning_tracker": {
            "total": len(learnings),
            "implemented_today": implemented_today,
            "under_implementation": under_impl,
            "validated": validated_l,
            "rejected_or_rolled_back": rejected_l,
        },
        "what_dhanvix_learned_today": what_learned_today,
        "model_comparison": {
            "status": imp_status,
            "statement": comp_msg,
            "oos_evaluations": rl_oos[:4],
        },
        "predictive_analytics": {
            "forecasts_generated_today": len(day_forecasts),
            "forecasts_evaluated_today": len({o["forecast_id"] for o in eval_outcomes_day}),
            "accuracy_by_timeframe": pred_summary.get("by_timeframe") or {},
            "overall_metrics": pred_summary.get("metrics") or {},
            "drift_warnings": [m.get("version") for m in models_needing_review],
            "data_quality_warnings": dq_warnings[:8],
            "top_scenarios": [
                {
                    "symbol": f["symbol"],
                    "timeframe": f["timeframe"],
                    "prob_bull": f.get("prob_bullish"),
                    "prob_bear": f.get("prob_bearish"),
                    "expected_return": f.get("expected_return"),
                }
                for f in day_forecasts[:5]
            ],
            "largest_errors": [
                {
                    "symbol": o.get("symbol"),
                    "timeframe": o.get("timeframe"),
                    "mae_error": o.get("mae_error"),
                    "realized_return": o.get("realized_return"),
                }
                for o in eval_outcomes_day[:5]
            ],
        },
        "top_3_picks": picks_rows,
        "daily_issues": failed_jobs,
        "tomorrows_plan": [
            "Accumulate additional finalized PAPER & SHADOW experiences toward >=12/regime statistical threshold.",
            "Monitor confirmed EMA 20/200 crossovers across 15m/1h/1d timeframes with volume & VWAP confirmation.",
            "Evaluate champion vs challenger OOS expectancy & drawdown before any model promotion.",
        ],
    }


class _DhanvixPDF(FPDF):
    def __init__(self, report_date: str, report_id: str):
        super().__init__()
        self.report_date = report_date
        self.report_id = report_id

    def header(self):
        self.set_font("Helvetica", "B", 10)
        self.set_text_color(40, 48, 64)
        self.cell(0, 6, _safe_ascii(f"DHANVIX BY CMS | DAILY AI & RL INTELLIGENCE REPORT ({self.report_date})"), ln=True)
        self.set_draw_color(212, 175, 55)
        self.line(10, 17, 200, 17)
        self.ln(3)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(110, 118, 130)
        self.cell(0, 8, _safe_ascii(f"Report ID: {self.report_id} | DECISION_SUPPORT (ALLOW_LIVE_ORDERS=false) | Page {self.page_no()}"), align="C")


def render_daily_report_pdf(snapshot: Dict[str, Any], out_path: Path) -> bytes:
    """Render the Daily AI & RL Intelligence Report into a multi-page PDF."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pdf = _DhanvixPDF(snapshot["report_date"], snapshot["report_id"])
    pdf.set_auto_page_break(auto=True, margin=16)

    def section(title: str):
        pdf.ln(3)
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_fill_color(24, 30, 44)
        pdf.set_text_color(245, 247, 250)
        pdf.cell(0, 7, _safe_ascii(f"  {title}"), ln=True, fill=True)
        pdf.set_text_color(20, 24, 33)
        pdf.ln(2)

    def kv(k: str, v: Any):
        pdf.set_x(pdf.l_margin)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(62, 5.5, _safe_ascii(f"{k}:"), border=0)
        pdf.set_font("Helvetica", "", 9)
        pdf.multi_cell(128, 5.5, _safe_ascii(str(v)))

    # PAGE 1: Executive Summary & Paper Trading
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 8, "DHANVIX BY CMS - DAILY AI & RL INTELLIGENCE REPORT", ln=True)
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(0, 5, _safe_ascii(f"Date: {snapshot['report_date']} | Generated: {snapshot['generated_ist']} | Trigger: {snapshot['trigger_mode']}"), ln=True)

    pp = snapshot["paper_trading"]
    section("1. DAILY PAPER TRADING PERFORMANCE (SEPARATE FROM RL REWARDS)")
    kv("Opening / Closing Equity", f"INR {pp['opening_equity_inr']:,.2f} -> INR {pp['closing_equity_inr']:,.2f}")
    kv("Daily Realized / Unrealized", f"INR {pp['daily_realized_pnl_inr']:+,.2f} / INR {pp['daily_unrealized_pnl_inr']:+,.2f} ({pp['daily_return_pct']:+.2f}%)")
    kv("Cumulative Realized P&L", f"INR {pp['cumulative_realized_pnl_inr']:+,.2f}")
    kv("Trades (Opened / Closed)", f"{pp['trades_opened']} opened / {pp['trades_closed']} closed (LONG={pp['long_count']}, SHORT={pp['short_count']})")
    kv("Wins / Losses / Win Rate", f"{pp['winning_trades']}W / {pp['losing_trades']}L ({pp['win_rate_pct']}%)")
    kv("Profit Factor / Expectancy", f"PF {pp['profit_factor']} | Expectancy {pp['expectancy_r']}R | Max DD {pp['max_drawdown_pct']}%")
    kv("Charges & Slippage", f"INR {pp['charges_and_slippage_inr']:,.2f} | Open={pp['open_count']}, Expired={pp['expired_count']}, Invalidated={pp['invalidated_count']}")

    if pp["trades_table"]:
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 8)
        for col, w in [("Symbol", 28), ("Dir", 16), ("Entry", 22), ("Exit", 22), ("Qty", 14), ("P&L", 26), ("Outcome", 28), ("Strategy", 34)]:
            pdf.cell(w, 6, col, border=1)
        pdf.ln()
        pdf.set_font("Helvetica", "", 8)
        for tr in pp["trades_table"][:15]:
            pdf.cell(28, 5.5, _safe_ascii(tr["symbol"])[:14], border=1)
            pdf.cell(16, 5.5, _safe_ascii(tr["direction"])[:6], border=1)
            pdf.cell(22, 5.5, f"{tr['entry']:.2f}", border=1)
            pdf.cell(22, 5.5, f"{tr['exit']:.2f}" if tr["exit"] is not None else "-", border=1)
            pdf.cell(14, 5.5, str(tr["qty"]), border=1)
            pdf.cell(26, 5.5, f"{tr['pnl']:+.2f}", border=1)
            pdf.cell(28, 5.5, _safe_ascii(tr["outcome"])[:14], border=1)
            pdf.cell(34, 5.5, _safe_ascii(tr["strategy"])[:18], border=1)
            pdf.ln()

    # PAGE 2: RL Training & Learnings
    pdf.add_page()
    rl = snapshot["rl_training"]
    section("2. RL TRAINING ACTIVITY & MODEL GOVERNANCE")
    kv("Training Status", rl["training_status"])
    kv("Training Summary", rl["summary_statement"])
    kv("Jobs Today (Att/Comp/Skip/Fail)", f"{rl['jobs_attempted']} / {rl['jobs_completed']} / {rl['jobs_skipped']} / {rl['jobs_failed']}")
    kv("Experiences (Finalized / Open)", f"{rl['finalized_experiences_total']} finalized / {rl['open_or_unresolved_experiences']} open")
    kv("Steps / Algorithm", f"{rl['training_steps_today']} steps | {rl['algorithm']}")
    kv("Previous / Current Version", f"{rl['previous_model_version']} -> {rl['current_model_version']}")
    kv("Approved Production Model", rl["approved_production_model"])

    section("3. WHAT DID THE AI LEARN TODAY? & PATTERNS")
    obs = snapshot["learnings_today"]["observations"]
    if not obs:
        kv("Observations", "No finalized RL regime observations available for today.")
    for o in obs[:10]:
        kv(f"Sample n={o['sample_size']}", f"{o['observation']} [{o['validation']}]")
    kv("EMA 20/200 Crossovers Today", snapshot["learnings_today"]["ema_crossovers_today"])

    # PAGE 3: Learning Tracker, Model Comparison, Top 3 & Tomorrow's Plan
    pdf.add_page()
    lt = snapshot["learning_tracker"]
    section("4. PREVIOUS LEARNINGS IMPLEMENTED & VALIDATION")
    kv("Tracked Learnings Total", lt["total"])
    kv("Implemented Today", len(lt["implemented_today"]))
    kv("Under Implementation / Testing", len(lt["under_implementation"]))
    kv("Validated / Rejected", f"{len(lt['validated'])} validated / {len(lt['rejected_or_rolled_back'])} rejected")

    mc = snapshot["model_comparison"]
    section("5. IS THE AI GETTING BETTER?")
    kv("Comparison Status", mc["status"])
    kv("Assessment", mc["statement"])

    section("6. TOP 3 STOCK RESEARCH SUMMARY & TOMORROW'S PLAN")
    picks = snapshot["top_3_picks"]
    if picks:
        for idx, p in enumerate(picks, 1):
            rk = p.get("rank") or idx
            ent = p.get("entry") if p.get("entry") is not None else p.get("entry_price")
            sl_v = p.get("sl") if p.get("sl") is not None else p.get("stop_loss")
            t1_v = p.get("t1") if p.get("t1") is not None else p.get("target_1")
            meta_s = p.get("setup") or f"RR={p.get('risk_reward', 'N/A')} Status={p.get('status', 'MONITORED')}"
            kv(f"#{rk} {p.get('symbol')}", f"{p.get('direction')} Entry={ent} SL={sl_v} T1={t1_v} ({meta_s})")
    else:
        kv("Top 3 Picks", "No monitored picks recorded for this date.")
    for idx, step in enumerate(snapshot["tomorrows_plan"], 1):
        kv(f"Next Plan #{idx}", step)

    wl = snapshot.get("what_dhanvix_learned_today") or {}
    if wl:
        section("8. WHAT DID DHANVIX LEARN TODAY? (OBSERVED -> DISCOVERED -> VALIDATED -> IMPLEMENTED)")
        w_cnt = wl.get("counts") or {}
        kv(
            "Experiences / Mistakes",
            f"Finalized={w_cnt.get('finalized_experiences', 0)} (Today +{w_cnt.get('today_newly_learned', 0)}, Pending={w_cnt.get('awaiting_outcomes', 0)}) | Mistakes={w_cnt.get('total_mistakes_analyzed', 0)}",
        )
        tiers = wl.get("knowledge_tiers") or {}
        for tname in ("OBSERVED", "DISCOVERED", "VALIDATED", "REJECTED", "IMPLEMENTED"):
            items_t = tiers.get(tname) or []
            kv(tname, "; ".join(str(x) for x in items_t[:3]) if items_t else "None yet")
        for m_item in (wl.get("common_mistakes") or [])[:4]:
            kv(f"Mistake: {m_item.get('mistake_category')}", f"count={m_item.get('count')} ({m_item.get('attribution')})")
        ts_st = wl.get("training_status") or {}
        kv("Model Verdict", ts_st.get("model_verdict") or "NO_VALIDATED_IMPROVEMENT")
        for u_item in (wl.get("uncertainties") or [])[:3]:
            kv("Uncertainty", str(u_item))

    pa = snapshot.get("predictive_analytics") or {}
    section("7. PREDICTIVE CHART ENGINE ACCURACY & DRIFT (SEPARATE FROM P&L)")
    om = pa.get("overall_metrics") or {}
    kv("Forecasts Today (Gen / Eval)", f"{pa.get('forecasts_generated_today', 0)} generated / {pa.get('forecasts_evaluated_today', 0)} evaluated")
    kv("Directional Acc / MAE / RMSE", f"{om.get('directional_accuracy_pct', 'N/A')}% | MAE={om.get('mae', 'N/A')} | RMSE={om.get('rmse', 'N/A')} (n={om.get('sample_size', 0)})")
    kv("80% Interval Coverage / Brier", f"{om.get('coverage_80_pct', 'N/A')}% | Brier={om.get('brier_score', 'N/A')}")
    kv("Model Drift Warnings", ", ".join(pa.get("drift_warnings") or []) or "None")
    kv("Forecast DQ Warnings", "; ".join(pa.get("data_quality_warnings") or []) or "None")
    for sc in (pa.get("top_scenarios") or [])[:3]:
        kv(f"Scenario {sc.get('symbol')} ({sc.get('timeframe')})", f"E[ret]={float(sc.get('expected_return') or 0)*100:+.2f}% | P(Bull)={float(sc.get('prob_bull') or 0):.0%} P(Bear)={float(sc.get('prob_bear') or 0):.0%}")
    for er in (pa.get("largest_errors") or [])[:3]:
        kv(f"Error {er.get('symbol')} ({er.get('timeframe')})", f"MAE={er.get('mae_error')} | Realized={er.get('realized_return')}")

    pdf.output(str(out_path))
    return out_path.read_bytes()


def generate_and_store_daily_report(
    storage: AssistantStorage,
    orchestrator: Any = None,
    report_date: Optional[str] = None,
    trigger_mode: str = "MANUAL",
    force: bool = True,
) -> Dict[str, Any]:
    """Generate, render to PDF on persistent volume, and record in PostgreSQL."""
    rdate = str(report_date or datetime.datetime.now(IST).strftime("%Y-%m-%d"))
    if not force:
        existing = storage.get_daily_ai_report(rdate, include_pdf=False)
        if existing and existing.get("status") == "COMPLETED":
            return existing

    snapshot = collect_daily_report_snapshot(storage, orchestrator=orchestrator, report_date=rdate, trigger_mode=trigger_mode)
    out_dir = Path(DATA_DIR) / "reports"
    out_path = out_dir / f"DHANVIX_Daily_AI_Report_{rdate}.pdf"
    pdf_bytes = render_daily_report_pdf(snapshot, out_path)

    rl = snapshot["rl_training"]
    pp = snapshot["paper_trading"]
    mc = snapshot["model_comparison"]
    status = "COMPLETED" if not snapshot["daily_issues"] else "COMPLETED_WITH_WARNINGS"

    return storage.upsert_daily_ai_report(
        report_id=snapshot["report_id"],
        report_date=rdate,
        status=status,
        trigger_mode=trigger_mode,
        paper_net_pnl_inr=pp["net_daily_pnl_inr"],
        rl_training_status=rl["training_status"],
        rl_training_steps=rl["training_steps_today"],
        rl_experiences_used=rl["experiences_used_today"],
        model_version=rl["current_model_version"],
        model_improvement_status=mc["status"],
        patterns_count=len(snapshot["learnings_today"]["observations"]) + snapshot["learnings_today"]["ema_crossovers_today"],
        strategies_evaluated=rl["oos_evaluations_total"],
        pdf_path=str(out_path),
        pdf_bytes=pdf_bytes,
        snapshot=snapshot,
        error_text="",
    )
