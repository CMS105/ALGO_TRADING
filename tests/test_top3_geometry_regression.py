"""Regression tests for the 15-Dec-2026 geometry break (entry re-anchoring,
0.5% stops, forced 3R) and false-live displays. See audit 2026-12-20."""
import pandas as pd

from agents.technical_agent import _rsi
from engine.orchestrator import MultiAgentOrchestrator as Orchestrator


def _orch():
    o = object.__new__(Orchestrator)
    o.trending_picks = []
    o.scanner_stocks = []
    o.scanner_updated_ist = "20 Dec 2026, 09:15 IST"
    o.analysis_cache = {}
    o.latest_quotes = {}
    class _Storage:
        def get_recent_news(self, limit=40): return []
    o.storage = _Storage()
    o.get_user_capital_profile = lambda: {"capital_inr": 100000.0}
    o.get_rejected_top_symbols = lambda: []
    o._compute_real_daily_risk = lambda: {
        "capital_inr": 100000.0, "max_risk_per_trade_pct": 1.0,
        "risk_budget_per_trade_inr": 1000.0,
    }
    return o


PICK = {"symbol": "ABC", "exchange": "NSE", "direction": "LONG",
        "candidate_direction": "LONG", "signal_active": True,
        "ltp": 100.0, "entry": 100.0, "sl": 98.0, "t1": 104.3, "t2": 106.4, "rr": 2.15}


def test_quote_refresh_never_reanchors_levels():
    o = _orch()
    for px in (101.5, 103.0, 99.0):
        out = o._sync_pick_with_live_price(dict(PICK), live_ltp=px, cap_val=100000,
                                           max_risk_pct=1.0, risk_budget_val=1000)
        assert (out["entry"], out["sl"], out["t1"], out["t2"]) == (100.0, 98.0, 104.3, 106.4)
        assert out["ltp"] == px and out["entry_live_synced"] is False
        assert out["levels_frozen"] is True
    hit = o._sync_pick_with_live_price(dict(PICK), live_ltp=97.9, cap_val=1,
                                       max_risk_pct=1.0, risk_budget_val=1)
    assert hit["pick_state"] == "SL_HIT"
    short = dict(PICK, direction="SHORT", candidate_direction="SHORT",
                 sl=102.0, t1=95.7, t2=93.6)
    out = o._sync_pick_with_live_price(short, live_ltp=99.0, cap_val=1,
                                       max_risk_pct=1.0, risk_budget_val=1)
    assert (out["entry"], out["sl"], out["t1"]) == (100.0, 102.0, 95.7)
    assert out["pick_state"] == "TRIGGERED"


def _stock(sym="ABC", ltp=200.0, atr=4.0):
    return {"symbol": sym, "exchange": "NSE", "ltp": ltp, "pct_change": 3.0,
            "vol_surge": 2.0, "atr_14": atr, "bias": "BULLISH",
            "priority_score": 80.0, "setup": "TRENDING"}


def test_wait_pick_has_no_trade_levels_or_confidence():
    o = _orch()
    o.scanner_stocks = [_stock()]
    picks = o._build_trending_picks_snapshot(max_picks=3)
    assert picks and picks[0]["direction"] == "WAIT"
    assert picks[0]["entry"] is None and picks[0]["sl"] is None
    assert picks[0]["t1"] is None and picks[0]["rr"] is None
    assert picks[0]["confidence"] is None and picks[0]["qty_shares"] == 0
    assert picks[0]["momentum_score"] == 80.0


def test_validated_geometry_atr_stop_and_honest_rr():
    o = _orch()
    o.scanner_stocks = [_stock()]
    o.analysis_cache = {"NSE:ABC": {
        "confidence": 70,
        "data_quality": {"is_usable_for_strategy": True, "freshness": "FRESH"},
        "decision": {"signal_active": True, "risk_approved": True,
                     "trade_decision": "LONG", "entry": 0, "sl": 0, "t1": 0},
    }}
    p = o._build_trending_picks_snapshot(max_picks=3)[0]
    assert p["direction"] == "LONG" and p["signal_active"] is True
    stop_pct = (p["entry"] - p["sl"]) / p["entry"] * 100
    assert stop_pct >= 0.8  # never the old 0.5% inside-noise clamp
    assert abs(p["rr"] - (p["t1"] - p["entry"]) / (p["entry"] - p["sl"])) < 0.02
    assert p["rr"] < 2.5  # 2.15R, not forced 3R


def test_frozen_levels_carry_forward_across_rebuild():
    o = _orch()
    o.scanner_stocks = [_stock(ltp=200.0)]
    o.analysis_cache = {"NSE:ABC": {
        "confidence": 70,
        "data_quality": {"is_usable_for_strategy": True, "freshness": "FRESH"},
        "decision": {"signal_active": True, "risk_approved": True,
                     "trade_decision": "LONG", "entry": 0, "sl": 0, "t1": 0},
    }}
    first = o._build_trending_picks_snapshot(max_picks=3)[0]
    o.trending_picks = [first]
    o.scanner_stocks = [_stock(ltp=206.0)]  # price moved up
    second = o._build_trending_picks_snapshot(max_picks=3)[0]
    assert second["ltp"] == 206.0
    assert (second["entry"], second["sl"], second["t1"]) == (first["entry"], first["sl"], first["t1"])


def test_top3_and_whatsapp_exclude_wait():
    o = _orch()
    wait = dict(PICK, direction="WAIT", signal_active=False, entry=None, sl=None, t1=None)
    o.trending_picks = [wait]
    o.refresh_trending_picks = lambda **kw: []
    assert o.get_top3_stocks() == []
    msg = o.format_top3_whatsapp_message([wait])
    assert "No validated" in msg and "Entry:" not in msg
    msg2 = o.format_top3_whatsapp_message([dict(PICK, confidence=None)])
    assert "Entry:" in msg2 and "Conviction" not in msg2 and "65%" not in msg2


def test_rsi_zero_loss_is_100_not_50():
    s = pd.Series([float(i) for i in range(1, 40)])
    assert _rsi(s).iloc[-1] > 99.0
    s2 = pd.Series([float(40 - i) for i in range(1, 40)])
    assert _rsi(s2).iloc[-1] < 1.0


def test_no_forced_1_to_3_remnants():
    """15-Dec commit 69428e1 forced 1:3 everywhere. The restored geometry is
    min R:R 1:2 with T1 at 2.15R, so no user-facing text or gate may still
    claim or enforce 1:3. (The 5-EMA catalogue note may mention the original
    research target, clearly labelled as not applied.)"""
    from pathlib import Path
    from config import settings
    assert settings.trading.MIN_PLANNER_RR == 2.0
    assert settings.trading.DEFAULT_TARGET_RR == 2.15
    root = Path(__file__).resolve().parents[1]
    checked = [
        "engine/orchestrator.py", "agents/planner_agent.py",
        "agents/assistant_agent.py", "core/strategy_engine.py",
        "core/strategy_catalogue_rules.py",
        "web/js/views_plan.js", "web/js/branding.js",
    ]
    for rel in checked:
        text = (root / rel).read_text()
        assert "1:3" not in text, rel
        assert "3.0 * risk_dist" not in text, rel
        assert "4.0 * risk_dist" not in text, rel


def test_wait_pick_has_no_levels_and_explains_why():
    """21-Dec: WAIT cards flipped to Entry=live price, SL/Target ₹0.00 in the
    live-tick updater, and gave no reason for being WAIT. Backend must send
    null levels plus gate-by-gate reasons; frontend must never invent levels."""
    from pathlib import Path
    o = _orch()
    o.scanner_stocks = [_stock(ltp=200.0)]
    o.analysis_cache = {"NSE:ABC": {
        "confidence": 40,
        "data_quality": {"is_usable_for_strategy": True, "freshness": "FRESH"},
        "decision": {"signal_active": False, "risk_approved": False,
                     "trade_decision": "NO_TRADE", "candidate_direction": "LONG",
                     "agreeing_factors": 2, "risk_vetoes": ["test veto"],
                     "strategy_setup": {"direction": "NO_TRADE"}},
    }}
    p = o._build_trending_picks_snapshot(max_picks=3)[0]
    assert p["direction"] == "WAIT" and p["signal_active"] is False
    assert p["entry"] is None and p["sl"] is None and p["t1"] is None
    assert "confluence 2/6" in p["wait_reason"]
    assert "core strategy" in p["wait_reason"]
    assert "risk veto" in p["wait_reason"]

    root = Path(__file__).resolve().parents[1]
    trade = (root / "web/js/views_trade.js").read_text()
    # The exact bug: live tick fell back entry->ltp and levels->0.
    assert "p.entry || p.ltp" not in trade
    assert "fmtLevel(entry)" in trade and "fmtLevel(sl)" in trade
    branding = (root / "web/js/branding.js").read_text()
    assert "export function fmtLevel" in branding
