"""
tests/test_part_bc_statistical_safety.py — Part B (experience-quality gate)
and Part C (300-sample floor, OOS lock, bootstrap CI, 2x cost baseline, auto-disable OFF) tests.
"""

from __future__ import annotations

import pytest

from core.adaptive_calibration import compute_live_calibration_profile
from core.rl.experience_adapter import normalize_observation_payload, validate_experience_record
from core.rl.policy import TORCH_AVAILABLE
from core.rl.trainer import run_cloud_rl_training_cycle
from core.storage import AssistantStorage


def _add_exp(
    st: AssistantStorage,
    did: str,
    *,
    mode: str = "PAPER",
    qty: int = 20,
    price: float = 500.0,
    sl: float = 495.0,
    costs: float = 40.0,
    net_pnl: float = 150.0,
    rew: float = 1.4,
    r_mult: float = 1.5,
    ts: str = "2026-12-01T10:00:00+05:30",
) -> None:
    obs = normalize_observation_payload(
        {"rsi": 55.0, "ema_gap_pct": 0.2, "atr_pct": 0.4, "relative_volume": 1.3, "risk_reward": 2.0, "direction": "LONG"},
        symbol="SBIN",
        exchange="NSE",
        market_regime="TRENDING_UP",
    )
    st.record_rl_decision(
        {
            "decision_id": did,
            "timestamp_ist": ts,
            "data_timestamp": ts,
            "symbol": "SBIN",
            "exchange": "NSE",
            "timeframe": "5m",
            "mode": mode,
            "model_version": "NONE_UNAPPROVED",
            "strategy_context": "ORB_MOMENTUM (LONG)",
            "market_regime": "TRENDING_UP",
            "observation": obs,
            "selected_action": "LONG",
            "entry_price": price,
            "stop_loss": sl,
            "target_1": price + 2 * (price - sl),
            "qty_shares": qty,
            "status": "OPEN",
        }
    )
    st.finalize_rl_experience(
        decision_id=did,
        outcome_status="TARGET_1" if net_pnl > 0 else "STOP_LOSS",
        exit_price=price + 10.0,
        exit_timestamp=ts,
        gross_pnl_inr=net_pnl + costs,
        net_pnl_inr=net_pnl,
        transaction_costs_inr=costs,
        mae_r=0.1,
        mfe_r=1.8,
        reward_components={"pnl_r_component": rew},
        final_reward=rew,
        r_multiple=r_mult,
    )


def test_b8_experience_validity_gate_marks_invalid_without_deleting(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "b8.db"))
    # Valid trade
    _add_exp(st, "exp_valid_1", qty=20, price=500.0, sl=495.0, costs=40.0, net_pnl=160.0, r_mult=1.6)
    # Invalid: qty=1 (< 10) and price=12 (< 50)
    _add_exp(st, "exp_bad_qty", qty=1, price=12.0, sl=11.9, costs=0.02, net_pnl=0.1, r_mult=1.0)
    # Invalid: zero costs
    _add_exp(st, "exp_bad_cost", qty=20, price=500.0, sl=495.0, costs=0.0, net_pnl=100.0, r_mult=1.0)

    dq = st.get_rl_data_quality_summary()
    assert dq["trainable_count"] == 1
    assert dq["invalid_count"] == 2
    assert len(st.get_rl_experiences(limit=20, status="FINALIZED")) == 3  # Invalid rows are preserved, never deleted!


@pytest.mark.skipif(not TORCH_AVAILABLE, reason="PyTorch required for RL statistical safety tests")
def test_c11_c12_c14_300_floor_dev_override_and_oos_lock(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "c11.db"))
    model_dir = str(tmp_path / "models")
    for i in range(15):
        _add_exp(st, f"exp_c_{i:02d}", mode="PAPER" if i % 2 == 0 else "SHADOW", ts=f"2026-12-01T10:{i:02d}:00+05:30")

    # 1. Below 300 -> SKIPPED_INSUFFICIENT_DATA even with force=True
    res_skip = run_cloud_rl_training_cycle(st, force=True, dev_override=False, model_dir=model_dir)
    assert res_skip["status"] == "SKIPPED_INSUFFICIENT_DATA"
    assert res_skip["promotion_eligible"] is False

    # 2. With explicit dev_override=True -> trains but stamps NOT ELIGIBLE FOR PROMOTION and gate_passed=False
    res_dev = run_cloud_rl_training_cycle(st, force=True, dev_override=True, epochs=4, model_dir=model_dir)
    assert res_dev["status"] == "COMPLETED"
    assert res_dev["gate_passed"] is False
    assert any("NOT ELIGIBLE FOR PROMOTION" in r for r in res_dev["gate_reasons"])

    # 3. OOS lock warns if same model_version hits OOS > 1 time
    oos_hit2 = st.record_oos_evaluation(res_dev["model_version"], "hash1", test_trades=3, expectancy_r=0.5, bootstrap_ci_low=-0.1)
    assert oos_hit2["hit_count"] == 2
    assert oos_hit2["oos_reused_warning"] is True


def test_c13_auto_disable_off_by_default_even_at_100_losses(tmp_path):
    st = AssistantStorage(db_path=str(tmp_path / "c13.db"))
    for i in range(105):
        st.create_paper_position(
            {
                "position_id": f"ppr_100_{i:03d}",
                "account_id": "default_paper",
                "symbol": "SBIN",
                "exchange": "NSE",
                "timeframe": "5m",
                "strategy_id": "ORB_MOMENTUM",
                "direction": "LONG",
                "status": "CLOSED",
                "trigger_price": 500.0,
                "fill_entry_price": 500.0,
                "qty_initial": 20,
                "qty_remaining": 0,
                "initial_sl": 495.0,
                "current_sl": 495.0,
                "target_1": 510.0,
                "target_2": 515.0,
                "net_pnl_inr": -120.0,
                "realized_r": -1.2,
                "r_multiple": -1.2,
                "opened_ist": f"2026-12-01T10:{i % 50:02d}:00+05:30",
                "closed_ist": f"2026-12-01T11:{i % 50:02d}:00+05:30",
            }
        )
    prof = compute_live_calibration_profile(st)
    assert prof["strategies"]["ORB_MOMENTUM"]["disable_recommended"] is True
    assert "ORB_MOMENTUM" not in prof["disabled_strategies"]  # Auto-disable remains OFF by default!
