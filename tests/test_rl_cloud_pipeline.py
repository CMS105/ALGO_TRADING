"""Cloud RL Experience Ingestion, Artifact Persistence, Training Queue, Governance API & Multi-Agent Tests."""

from __future__ import annotations

import datetime
import json
import os
import sys
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from core.jobs import JobQueueService, JobType, MarketSchedulePlanner
from core.multi_agent import build_multi_agent_consensus
from core.rl.artifacts import RLArtifactStore
from core.rl.experience_adapter import extract_state_vector, normalize_observation_payload
from core.rl.observation import OBSERVATION_DIM, OBSERVATION_SCHEMA_VERSION
from core.rl.policy import DoubleDQNPolicy, TORCH_AVAILABLE
from core.rl.trainer import _ingest_finalized_storage_experiences, run_cloud_rl_training_cycle
from core.storage import AssistantStorage
from rl_worker import CloudRLWorkerRunner
from worker import CloudWorkerRunner

IST = ZoneInfo("Asia/Kolkata")


def _seed_finalized_experiences(st: AssistantStorage, count: int = 16) -> None:
    for i in range(count):
        mode = "PAPER" if i % 2 == 0 else "SHADOW"
        act = "LONG" if i % 3 != 0 else "SHORT"
        obs = normalize_observation_payload(
            {"rsi": 55.0 + (i % 15), "vwap_dist_pct": 0.35 if i % 2 == 0 else -0.4, "rel_volume": 1.6},
            symbol="RELIANCE" if i % 2 == 0 else "TCS",
            exchange="NSE" if i % 3 != 0 else "BSE",
            market_regime="TREND_CONTINUATION",
            session_bucket="MID_SESSION",
            atr=5.0,
            entry_price=1200.0,
        )
        did = f"exp_{mode}_{i}"
        st.record_rl_decision({
            "decision_id": did,
            "timestamp_ist": f"2026-12-07 10:{10 + i:02d}:00 IST",
            "data_timestamp": f"2026-12-07 10:{10 + i:02d}:00 IST",
            "symbol": obs["symbol"],
            "exchange": obs["exchange"],
            "timeframe": "5m",
            "mode": mode,
            "model_version": "NONE_UNAPPROVED",
            "strategy_context": "VWAP_EMA_PULLBACK",
            "market_regime": "TREND_CONTINUATION",
            "observation": obs,
            "selected_action": act,
            "entry_price": 1200.0,
            "stop_loss": 1190.0 if act == "LONG" else 1210.0,
            "target_1": 1220.0 if act == "LONG" else 1180.0,
            "qty_shares": 12,
            "status": "OPEN",
        })
        win = (i % 3 != 2)
        net_pnl = 160.0 if win else -80.0
        reward_v = 1.6 if win else -0.9
        st.finalize_rl_experience(
            decision_id=did,
            outcome_status="TARGET_1" if win else "STOP_LOSS",
            exit_price=1220.0 if win else 1190.0,
            exit_timestamp=f"2026-12-07 11:{10 + i:02d}:00 IST",
            gross_pnl_inr=net_pnl + 10.0,
            net_pnl_inr=net_pnl,
            transaction_costs_inr=10.0,
            mae_r=0.2 if win else 1.0,
            mfe_r=1.8 if win else 0.1,
            reward_components={"realized_r": reward_v},
            final_reward=reward_v,
        )


def test_experience_adapter_handles_list_dict_and_lightweight_observations(tmp_path):
    raw_light = {"rsi": 64.0, "vwap_dist_pct": 0.45, "rel_volume": 1.8}
    norm = normalize_observation_payload(raw_light, symbol="INFY", exchange="NSE", atr=3.5, entry_price=1500.0)
    assert norm["schema_version"] == OBSERVATION_SCHEMA_VERSION
    assert isinstance(norm["features"], list) and len(norm["features"]) == OBSERVATION_DIM
    assert isinstance(norm["feature_dict"], dict) and len(norm["feature_dict"]) == OBSERVATION_DIM

    v1 = extract_state_vector(norm)
    # Strip feature_dict to simulate list-only payload
    list_only = {"schema_version": OBSERVATION_SCHEMA_VERSION, "features": list(norm["features"])}
    v2 = extract_state_vector(list_only)
    assert v1 is not None and v2 is not None
    assert v1.shape == (OBSERVATION_DIM,) and v2.shape == (OBSERVATION_DIM,)


@pytest.mark.skipif(not TORCH_AVAILABLE, reason="PyTorch required for DoubleDQN training & replay")
def test_cloud_rl_training_ingests_paper_and_shadow_and_persists_db_artifact(tmp_path):
    st = AssistantStorage(str(tmp_path / "rl_cloud.db"))
    _seed_finalized_experiences(st, count=18)

    pol = DoubleDQNPolicy(model_version="test_ingest_check")
    added = _ingest_finalized_storage_experiences(pol, st, limit=100)
    assert added == 18

    art_dir = str(tmp_path / "artifacts")
    res = run_cloud_rl_training_cycle(
        st,
        trigger_mode="SCHEDULED",
        worker_id="rl-test-1",
        min_experiences=10,
        epochs=6,
        force=True,
        dev_override=True,
        model_dir=art_dir,
    )
    assert res["ok"] is True and res["status"] == "COMPLETED"
    assert res["auto_promoted"] is False
    ver = res["model_version"]
    assert os.path.exists(res["artifact_path"])

    # Simulate container restart where local file is lost -> must hydrate cleanly from DB artifact blob!
    os.remove(res["artifact_path"])
    assert not os.path.exists(res["artifact_path"])
    hydrated_path = RLArtifactStore(st, art_dir).materialize_checkpoint(ver, preferred_path=res["artifact_path"])
    assert hydrated_path and os.path.exists(hydrated_path)
    loaded = DoubleDQNPolicy.load(hydrated_path)
    assert loaded.model_version == ver

    # Scheduled run with NO new finalized experiences must skip cleanly
    skipped = run_cloud_rl_training_cycle(st, trigger_mode="SCHEDULED", min_experiences=10, model_dir=art_dir)
    assert skipped["status"] == "SKIPPED"
    st.conn.close()


def test_scheduler_enqueues_rl_training_and_worker_never_steals_it(tmp_path):
    st = AssistantStorage(str(tmp_path / "sched_rl.db"))
    planner = MarketSchedulePlanner(st)
    # 02:15 night schedule preserved cleanly
    night_types = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 12, 7, 2, 15, tzinfo=IST))]
    assert night_types == [JobType.NEWS_REFRESH, JobType.RL_RESEARCH_MAINTENANCE]

    # Post-market >= 15:40 schedules RL_TRAINING
    post_types = [j["job_type"] for j in planner.compute_due_jobs(datetime.datetime(2026, 12, 7, 15, 45, tzinfo=IST))]
    assert JobType.POST_MARKET_EVAL in post_types
    assert JobType.RL_TRAINING in post_types

    q = JobQueueService(st)
    q.enqueue_job(JobType.RL_TRAINING, payload={"trigger_mode": "SCHEDULED"}, idempotency_key="train_lock_1")
    from types import SimpleNamespace
    gen_worker = CloudWorkerRunner(SimpleNamespace(storage=st, alerts=SimpleNamespace(broadcast=lambda *a, **k: [])), worker_id="gen-w1")
    assert gen_worker.run_once() == 0  # Regular worker MUST NOT steal PyTorch training jobs!

    if TORCH_AVAILABLE:
        _seed_finalized_experiences(st, count=14)
        from engine.orchestrator import MultiAgentOrchestrator
        orch = MultiAgentOrchestrator(storage=st)
        rl_w = CloudRLWorkerRunner(orch, worker_id="rl-w1")
        assert rl_w.run_once() == 1
        assert len(st.get_rl_training_jobs()) >= 1
    st.conn.close()


def test_rl_governance_api_promote_rollback_and_token_auth(tmp_path, monkeypatch):
    import web_server

    st = AssistantStorage(str(tmp_path / "rl_api.db"))
    monkeypatch.setattr(web_server.ORCH, "storage", st)
    monkeypatch.setattr(web_server.ORCH, "rl_shadow", web_server.ORCH.rl_shadow)
    monkeypatch.setenv("DHANVIX_API_TOKEN", "secret_rl_tok")

    st.register_rl_model({
        "model_version": "cand_v1",
        "artifact_path": str(tmp_path / "cand_v1.pt"),
        "gate_passed": True,
        "test_metrics": {"win_rate_pct": 62.0, "profit_factor": 1.65, "net_return_pct": 4.2},
    })
    st.register_rl_model({
        "model_version": "cand_v2",
        "artifact_path": str(tmp_path / "cand_v2.pt"),
        "gate_passed": True,
        "test_metrics": {"win_rate_pct": 66.0, "profit_factor": 1.85, "net_return_pct": 6.1},
    })
    st.register_rl_model({
        "model_version": "rej_v3",
        "artifact_path": str(tmp_path / "rej_v3.pt"),
        "gate_passed": False,
        "test_metrics": {"win_rate_pct": 35.0, "profit_factor": 0.65, "net_return_pct": -3.1},
    })

    client = TestClient(web_server.app)
    assert client.get("/api/rl/models").status_code == 200
    assert client.post("/api/rl/train", json={"force": True}).status_code == 401

    hdrs = {"X-API-Key": "secret_rl_tok"}
    r_train = client.post("/api/rl/train", json={"force": True}, headers=hdrs)
    assert r_train.status_code == 200 and r_train.json()["queued"] is True

    # Must block promotion without explicit approve=true
    r_no_app = client.post("/api/rl/promote", json={"model_version": "cand_v1", "approve": False}, headers=hdrs)
    assert r_no_app.status_code == 400

    # Must block promotion of gate-failed rejected model
    r_rej = client.post("/api/rl/promote", json={"model_version": "rej_v3", "approve": True}, headers=hdrs)
    assert r_rej.status_code == 400

    # Promote cand_v1, then cand_v2, then rollback to cand_v1
    assert client.post("/api/rl/promote", json={"model_version": "cand_v1", "approve": True}, headers=hdrs).status_code == 200
    assert client.post("/api/rl/promote", json={"model_version": "cand_v2", "approve": True}, headers=hdrs).status_code == 200
    r_rb = client.post("/api/rl/rollback", json={"target_version": "cand_v1", "approve": True}, headers=hdrs)
    assert r_rb.status_code == 200
    assert st.get_active_rl_model()["model_version"] == "cand_v1"
    st.conn.close()


def test_multi_agent_consensus_and_explainability_never_overrides_risk():
    # Even if RL suggests LONG, Risk veto MUST force NO_TRADE with explicit rejection reason
    c_veto = build_multi_agent_consensus(
        symbol="SBIN",
        exchange="NSE",
        direction="LONG",
        indicators={"vwap": 800.0, "rsi": 62.0, "rel_volume": 1.8},
        factor_votes={"trend": "BULLISH", "momentum": "BULLISH", "structure": "BULLISH", "pattern": "BULLISH", "volume": "BULLISH"},
        risk_assessment={"approved": False, "veto_reasons": ["Daily loss limit active"]},
        rl_output={"model_version": "cand_v1", "model_status": "APPROVED", "selected_action": "LONG", "confidence": 72.0},
        strategy_setup={"strategy_name": "VWAP_EMA_PULLBACK", "risk_reward": 2.2, "market_regime": "TREND_CONTINUATION"},
    )
    assert c_veto["final_decision"] == "NO_TRADE"
    assert "risk_management_agent" in c_veto["disagreeing_agents"]
    assert "Daily loss limit" in c_veto["rejection_reason"]
    assert len(c_veto["agent_reports"]) == 8


def test_adaptive_calibration_improves_ranking_and_disables_weak_strategy(tmp_path, monkeypatch):
    from core.adaptive_calibration import compute_live_calibration_profile

    st = AssistantStorage(str(tmp_path / "cal_loop.db"))
    now_s = "2026-12-07T11:30:00+05:30"
    sample_n = max(102, int(settings.backtest.MIN_STATISTICAL_SAMPLE) + 2)
    for i in range(sample_n):
        st.create_paper_position({
            "position_id": f"win_{i}",
            "account_id": "default_paper",
            "signal_id": f"sig_w_{i}",
            "exchange": "NSE",
            "symbol": "RELIANCE",
            "strategy_id": "GOOD_STRAT",
            "direction": "LONG",
            "status": "CLOSED",
            "trigger_price": 1300.0,
            "fill_entry_price": 1300.0,
            "qty_initial": 10,
            "qty_remaining": 0,
            "initial_sl": 1290.0,
            "current_sl": 1290.0,
            "target_1": 1320.0,
            "target_2": 1330.0,
            "net_pnl_inr": 190.0,
            "realized_r": 1.9,
            "closed_ist": now_s,
            "exit_reason": "TARGET_1",
        })
        st.create_paper_position({
            "position_id": f"loss_{i}",
            "account_id": "default_paper",
            "signal_id": f"sig_l_{i}",
            "exchange": "NSE",
            "symbol": "TATAMOTORS",
            "strategy_id": "BAD_STRAT",
            "direction": "LONG",
            "status": "CLOSED",
            "trigger_price": 900.0,
            "fill_entry_price": 900.0,
            "qty_initial": 10,
            "qty_remaining": 0,
            "initial_sl": 890.0,
            "current_sl": 890.0,
            "target_1": 920.0,
            "target_2": 930.0,
            "net_pnl_inr": -110.0,
            "realized_r": -1.1,
            "closed_ist": now_s,
            "exit_reason": "STOP_LOSS",
        })

    # By default STRATEGY_AUTO_DISABLE_ENABLED=False -> recommendation only, never auto-disabled
    prof = compute_live_calibration_profile(st)
    assert prof["strategies"]["BAD_STRAT"]["disable_recommended"] is True
    assert "BAD_STRAT" not in prof["disabled_strategies"]
    # When explicitly enabled -> BAD_STRAT is disabled
    monkeypatch.setattr(settings.backtest, "STRATEGY_AUTO_DISABLE_ENABLED", True)
    prof2 = compute_live_calibration_profile(st)
    assert "BAD_STRAT" in prof2["disabled_strategies"]
    assert "GOOD_STRAT" not in prof2["disabled_strategies"]
    assert prof["symbols"]["NSE:RELIANCE"]["rank_score_delta"] > 0
    assert prof["symbols"]["NSE:TATAMOTORS"]["rank_score_delta"] < 0
    st.conn.close()
