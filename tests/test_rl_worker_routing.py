"""Queue isolation tests for the dedicated RL inference worker."""

from core.jobs import JobQueueService, JobType
from core.storage import AssistantStorage


def test_general_and_rl_workers_claim_only_their_job_types():
    storage = AssistantStorage(":memory:")
    queue = JobQueueService(storage)

    rl_job = queue.enqueue_job(JobType.RL_INFERENCE, payload={"kind": "rl"})
    news_job = queue.enqueue_job(JobType.NEWS_REFRESH, payload={"kind": "news"})

    general = queue.claim_next_job("general-worker", exclude_job_types=(JobType.RL_INFERENCE,))
    assert general["job_id"] == news_job["job_id"]

    dedicated = queue.claim_next_job("rl-worker", job_types=(JobType.RL_INFERENCE,))
    assert dedicated["job_id"] == rl_job["job_id"]

    queue.complete_job(dedicated["job_id"], summary='{"selected_action":"NO_TRADE"}')
    completed = queue.get_job(dedicated["job_id"])
    assert completed["status"] == "COMPLETED"
    assert '"selected_action":"NO_TRADE"' in completed["result_summary"]


def test_stuck_job_recovery_can_be_scoped_to_rl_queue():
    storage = AssistantStorage(":memory:")
    queue = JobQueueService(storage)
    queued = queue.enqueue_job(JobType.RL_INFERENCE, payload={})
    start_epoch = 1_900_000_000.0
    claimed = queue.claim_next_job("rl-worker", now_epoch=start_epoch + 1, job_types=(JobType.RL_INFERENCE,))
    assert claimed["job_id"] == queued["job_id"]

    general_recovery = queue.recover_stuck_jobs(
        now_epoch=start_epoch + 500,
        exclude_job_types=(JobType.RL_INFERENCE,),
    )
    assert general_recovery == []

    rl_recovery = queue.recover_stuck_jobs(
        now_epoch=start_epoch + 500,
        job_types=(JobType.RL_INFERENCE,),
    )
    assert len(rl_recovery) == 1
    assert rl_recovery[0]["status"] == "PENDING"


def test_rl_worker_restores_bars_and_uses_local_shadow_engine():
    import json
    from rl_worker import CloudRLWorkerRunner

    class ShadowStub:
        def evaluate_live_observation(self, **kwargs):
            assert kwargs["force_local"] is True
            assert len(kwargs["df"]) == 2
            assert kwargs["symbol"] == "RELIANCE"
            return {"selected_action": "NO_TRADE", "model_version": "NONE_UNAPPROVED"}

    class OrchestratorStub:
        storage = AssistantStorage(":memory:")
        rl_shadow = ShadowStub()

    runner = CloudRLWorkerRunner(OrchestratorStub(), worker_id="rl-test")
    job = {
        "payload": {
            "params": {"symbol": "RELIANCE", "exchange": "NSE", "timeframe": "5m"},
            "bars": [
                {"timestamp": "2026-12-01T09:15:00+05:30", "Open": 100, "High": 101, "Low": 99, "Close": 100.5, "Volume": 1000},
                {"timestamp": "2026-12-01T09:20:00+05:30", "Open": 100.5, "High": 102, "Low": 100, "Close": 101.5, "Volume": 1200},
            ],
            "index_bars": [],
        }
    }
    result = json.loads(runner._execute(job))
    assert result["selected_action"] == "NO_TRADE"
    assert result["inference_backend"] == "dedicated_rl_worker"
    assert result["inference_worker_id"] == "rl-test"
