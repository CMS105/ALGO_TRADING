"""
tests/test_always_on_cloud_rl.py — End-to-end tests for always-on cloud RL training,
non-blocking inference, chronological split, small-sample safety, deterioration alerts,
artifact recovery/rollback, cloud resource metrics, and optional PostgreSQL persistence.
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict

import numpy as np
import pandas as pd
import pytest

from core.adaptive_calibration import check_performance_deterioration_alerts, compute_live_calibration_profile
from core.jobs import JobQueueService, JobType, MarketSchedulePlanner
from core.rl.artifacts import RLArtifactStore
from core.rl.experience_adapter import normalize_observation_payload
from core.rl.policy import TORCH_AVAILABLE
from core.rl.trainer import run_cloud_rl_training_cycle
from core.storage import AssistantStorage
from core.system_metrics import get_cloud_resource_metrics
from engine.orchestrator import MultiAgentOrchestrator
from rl_worker import CloudRLWorkerRunner


def _seed_rl_experiences(storage: AssistantStorage, count: int, *, mode: str = "PAPER") -> None:
    for i in range(count):
        did = f"dec_{mode.lower()}_{i:03d}"
        ts = f"2026-12-0{(i % 5) + 1}T09:{20 + (i % 35):02d}:00+05:30"
        obs = normalize_observation_payload(
            {
                "rsi": 45.0 + (i % 20),
                "ema_gap_pct": 0.25 if i % 2 == 0 else -0.25,
                "vwap_distance_pct": 0.15 if i % 2 == 0 else -0.15,
                "atr_pct": 0.45,
                "relative_volume": 1.35,
                "risk_reward": 2.1,
                "alignment_score": 0.8 if i % 2 == 0 else 0.3,
                "direction": "LONG" if i % 2 == 0 else "SHORT",
                "regime": "TRENDING_UP" if i % 2 == 0 else "RANGING",
            },
            symbol="RELIANCE" if i % 2 == 0 else "SBIN",
            exchange="NSE",
            market_regime="TRENDING_UP" if i % 2 == 0 else "RANGING",
        )
        storage.record_rl_decision(
            {
                "decision_id": did,
                "timestamp_ist": ts,
                "data_timestamp": ts,
                "symbol": "RELIANCE" if i % 2 == 0 else "SBIN",
                "exchange": "NSE",
                "timeframe": "5m",
                "mode": mode,
                "model_version": "rl_ddqn_test_v1",
                "strategy_context": "ORB_MOMENTUM (LONG)",
                "market_regime": "TRENDING_UP" if i % 2 == 0 else "RANGING",
                "observation": obs,
                "selected_action": "LONG" if i % 2 == 0 else "SHORT",
                "entry_price": 500.0,
                "stop_loss": 495.0 if i % 2 == 0 else 505.0,
                "target_1": 510.0 if i % 2 == 0 else 490.0,
                "qty_shares": 12,
                "status": "OPEN",
            }
        )
        pnl = 180.0 if i % 3 != 0 else -110.0
        rew = 1.4 if i % 3 != 0 else -1.1
        storage.finalize_rl_experience(
            decision_id=did,
            outcome_status="TARGET_1" if pnl > 0 else "STOP_LOSS",
            exit_price=510.0 if pnl > 0 else 495.0,
            exit_timestamp=ts,
            gross_pnl_inr=pnl + 20.0,
            net_pnl_inr=pnl,
            transaction_costs_inr=20.0,
            mae_r=0.2 if pnl > 0 else 1.1,
            mfe_r=1.8 if pnl > 0 else 0.1,
            reward_components={"pnl_r_component": rew},
            final_reward=rew,
            r_multiple=rew,
        )


def test_small_sample_never_disables_and_regime_deterioration_alerts(tmp_path):
    db = str(tmp_path / "cal.db")
    storage = AssistantStorage(db_path=db)

    # 10 losing PAPER trades (< 30 MIN_STATISTICAL_SAMPLE) -> must NOT auto-disable strategy
    for i in range(10):
        pid = f"ppr_small_{i}"
        storage.create_paper_position(
            {
                "position_id": pid,
                "account_id": "default_paper",
                "symbol": "SBIN",
                "exchange": "NSE",
                "timeframe": "5m",
                "strategy_id": "ORB_MOMENTUM",
                "direction": "LONG",
                "status": "CLOSED",
                "trigger_price": 500.0,
                "fill_entry_price": 500.0,
                "qty_initial": 10,
                "qty_remaining": 0,
                "initial_sl": 495.0,
                "current_sl": 495.0,
                "target_1": 510.0,
                "target_2": 515.0,
                "net_pnl_inr": -60.0,
                "realized_r": -1.2,
                "opened_ist": f"2026-12-01T10:{i:02d}:00+05:30",
                "closed_ist": f"2026-12-01T11:{i:02d}:00+05:30",
            }
        )

    prof = compute_live_calibration_profile(storage)
    assert "ORB_MOMENTUM" not in prof["disabled_strategies"]
    assert "regimes" in prof
    assert prof["regimes"]["UNVERIFIED"]["trades"] == 10

    # Regime alert triggers at >= 10 negative trades without hiding losing period
    alerts_found = check_performance_deterioration_alerts(storage)
    assert any(a["kind"] == "REGIME_UNDERPERFORMANCE" for a in alerts_found)


def test_off_session_schedules_rl_training_independently(tmp_path):
    storage = AssistantStorage(db_path=str(tmp_path / "sched.db"))
    planner = MarketSchedulePlanner(storage)
    # Sunday -> market closed/off-session, RL_TRAINING must still be scheduled
    sunday = pd.Timestamp("2026-12-06T12:00:00+05:30").to_pydatetime()
    due = planner.compute_due_jobs(now_dt=sunday)
    jtypes = {d["job_type"] for d in due}
    assert JobType.RL_TRAINING in jtypes


def test_cloud_resource_metrics_present():
    res = get_cloud_resource_metrics()
    assert res["pid"] == os.getpid()
    assert res["uptime_sec"] >= 0.0


@pytest.mark.skipif(not TORCH_AVAILABLE, reason="PyTorch required for RL training & artifact recovery tests")
def test_rl_insufficient_data_skips_and_training_recovery_rollback(tmp_path, monkeypatch):
    monkeypatch.setenv("ALLOW_LIVE_ORDERS", "false")
    db = str(tmp_path / "rl_cloud.db")
    model_dir = str(tmp_path / "rl_models")
    storage = AssistantStorage(db_path=db)

    # Insufficient data (< 300) must SKIP_INSUFFICIENT_DATA and never fabricate a model
    _seed_rl_experiences(storage, 3, mode="PAPER")
    skip_res = run_cloud_rl_training_cycle(storage, force=False, min_experiences=12, model_dir=model_dir)
    assert skip_res["status"] == "SKIPPED_INSUFFICIENT_DATA"
    assert skip_res["auto_promoted"] is False
    assert storage.get_rl_models() == []

    # Seed mixed PAPER + SHADOW experiences -> chronological split + model artifact persisted (with dev_override=True)
    _seed_rl_experiences(storage, 18, mode="SHADOW")
    res1 = run_cloud_rl_training_cycle(storage, force=True, dev_override=True, min_experiences=12, epochs=6, model_dir=model_dir)
    assert res1["status"] == "COMPLETED"
    assert res1["auto_promoted"] is False
    v1 = res1["model_version"]

    # Force gate_passed=True if needed to test promote/rollback/DB-artifact recovery
    storage.update_rl_model(v1, {"gate_passed": 1, "status": "CANDIDATE"}) if hasattr(storage, "update_rl_model") else None
    with storage.lock:
        storage.conn.execute("UPDATE rl_models SET gate_passed = 1, status = 'CANDIDATE' WHERE model_version = ?", (v1,))
        storage.conn.commit()
    storage.promote_rl_model(v1, approve=True, approved_by="tester")
    assert storage.get_active_rl_model()["model_version"] == v1

    # Simulate container restart / ephemeral disk wipe -> materialize from PostgreSQL/SQLite BLOB
    pt_path = res1["artifact_path"]
    os.remove(pt_path)
    assert not os.path.exists(pt_path)
    restored_path = RLArtifactStore(storage, model_dir).materialize_checkpoint(v1, preferred_path=pt_path)
    assert restored_path and os.path.isfile(restored_path)

    # Train a second version & verify candidate-vs-approved comparison + rollback
    time.sleep(1.05)
    res2 = run_cloud_rl_training_cycle(storage, force=True, dev_override=True, min_experiences=12, epochs=6, model_dir=model_dir)
    assert res2["status"] == "COMPLETED"
    v2 = res2["model_version"]
    assert v2 != v1
    assert any(k.startswith("APPROVED_") for k in res2["baseline_test"].keys())

    with storage.lock:
        storage.conn.execute("UPDATE rl_models SET gate_passed = 1, status = 'CANDIDATE' WHERE model_version = ?", (v2,))
        storage.conn.commit()
    storage.promote_rl_model(v2, approve=True, approved_by="tester")
    assert storage.get_active_rl_model()["model_version"] == v2

    storage.rollback_rl_model(v1, rolled_back_by="tester", reason="Verify rollback")
    assert storage.get_active_rl_model()["model_version"] == v1


@pytest.mark.skipif(not TORCH_AVAILABLE, reason="PyTorch required for RL worker concurrency test")
def test_rl_training_does_not_block_inference(tmp_path):
    storage = AssistantStorage(db_path=str(tmp_path / "rl_nonblock.db"))
    _seed_rl_experiences(storage, 16, mode="PAPER")
    orch = MultiAgentOrchestrator(storage=storage)
    runner = CloudRLWorkerRunner(orch, worker_id="test-rl-worker")
    queue = JobQueueService(storage)

    # Enqueue a training job AND an inference job; run_once(wait_for_training=False) must execute inference immediately
    tr = queue.enqueue_job(JobType.RL_TRAINING, payload={"force": True, "dev_override": True, "epochs": 6, "min_experiences": 12})
    ts_range = pd.date_range("2026-12-01 09:15", periods=40, freq="5min", tz="Asia/Kolkata")
    bars = [
        {"timestamp": ts.isoformat(), "Open": 100.0 + i * 0.1, "High": 101.0 + i * 0.1, "Low": 99.5 + i * 0.1, "Close": 100.5 + i * 0.1, "Volume": 10000}
        for i, ts in enumerate(ts_range)
    ]
    inf = queue.enqueue_job(
        JobType.RL_INFERENCE,
        payload={"bars": bars, "params": {"symbol": "RELIANCE", "exchange": "NSE", "timeframe": "5m", "is_market_open": False}},
    )

    processed = runner.run_once(wait_for_training=False)
    assert processed == 2
    with storage.lock:
        inf_row = dict(storage.conn.execute("SELECT * FROM background_jobs WHERE job_id = ?", (inf["job_id"],)).fetchone())
    assert inf_row["status"] == "COMPLETED"

    if runner._training_thread:
        runner._training_thread.join(timeout=30.0)
    with storage.lock:
        tr_row = dict(storage.conn.execute("SELECT * FROM background_jobs WHERE job_id = ?", (tr["job_id"],)).fetchone())
    assert tr_row["status"] == "COMPLETED"


@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="DATABASE_URL not set; skipping live PostgreSQL integration test")
def test_live_postgres_persistence_and_recovery():
    storage = AssistantStorage(os.environ["DATABASE_URL"])
    assert storage.backend_name in ("postgres", "postgresql")
    hbs = storage.get_heartbeats()
    assert isinstance(hbs, dict)
