"""Tests for core/ai_learning.py — daily-learning shadow AI model.

These encode chirag's rules: profit earns points, loss loses points,
accuracy is measured day by day, AI top-3 is separate from main
top-3, and promotion gates keep it shadow-only until proven.
"""

import sqlite3

from core.ai_learning import AILearningStore, reward_points, extract_features


def make_store():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    return AILearningStore(conn)


def candidate(symbol="RELIANCE", technical=80, smc=60):
    return {
        "symbol": symbol, "exchange": "NSE", "direction": "LONG",
        "candidate_direction": "LONG", "entry": 100.0, "sl": 98.0, "t1": 104.3,
        "ltp": 100.5, "momentum_score": 70, "pct_change": 1.2,
        "agent_scores": {"technical": technical, "smc": smc, "news": 10},
    }


def test_reward_points_scale_with_net_r():
    assert reward_points(1.0) == 100.0      # +1R earns +100 points
    assert reward_points(-1.0) == -100.0    # full stop-loss loses 100
    assert reward_points(0.2) == 20.0       # small win earns less
    assert reward_points(10.0) == 350.0     # capped: one lucky trade
    assert reward_points(-10.0) == -350.0


def test_experience_record_and_resolve():
    store = make_store()
    exp_id = store.record_experience(candidate(), "LONG")
    result = store.resolve_experience(exp_id, exit_price=104.3, net_r=2.15, outcome="WIN_T1")
    assert result["points"] == 215.0
    status = store.status()
    assert status["experiences_resolved"] == 1
    assert status["points_total"] == 215.0


def test_features_use_only_decision_time_data():
    feats = extract_features(candidate())
    assert feats["technical"] == 0.8
    assert feats["smc"] == 0.6
    assert feats["news"] == 0.1
    # Missing agents are neutral 0, never invented.
    assert feats["planner"] == 0.0


def test_training_needs_minimum_experiences():
    store = make_store()
    result = store.train_daily()
    assert result["trained"] is False
    assert "Not enough" in result["note"]


def test_daily_training_and_accuracy_ledger():
    store = make_store()
    # Technical agent right 16 times, wrong 4: model should trust it.
    for i in range(20):
        exp_id = store.record_experience(
            candidate(symbol=f"SYM{i}", technical=90 if i < 16 else -90), "LONG")
        store.resolve_experience(exp_id, 104.3, 2.0 if i < 16 else -1.0,
                                 "WIN" if i < 16 else "LOSS")
    result = store.train_daily()
    assert result["trained"] is True
    assert result["experiences"] == 20
    status = store.status(candidates=[candidate()])
    assert status["daily_accuracy"], "ledger row must exist after training"
    assert status["daily_accuracy"][0]["resolved"] == 20
    assert status["agent_weights"]["technical"] > 0


def test_promotion_gate_blocks_unproven_model():
    store = make_store()
    promo = store.promotion_status()
    assert promo["promoted"] is False
    assert promo["gates"]["resolved_at_least_100"] is False


def test_ai_top3_is_separate_and_labelled_shadow():
    store = make_store()
    out = store.predict_top3([candidate("AAA"), candidate("BBB"), candidate("CCC"),
                              candidate("DDD")])
    assert "SHADOW" in out["label"]
    assert len(out["predictions"]) == 3
    # Untrained model must say so, not invent probabilities.
    assert out["empty_reason"] is not None
    assert all(p["predicted_prob"] is None for p in out["predictions"])


def test_ingest_history_starts_at_zero_without_tables():
    store = make_store()
    counts = store.ingest_resolved_history()
    assert counts == {"paper": 0, "shadow": 0, "journal": 0}
