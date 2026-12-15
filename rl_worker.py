"""
rl_worker.py — Dedicated DHANVIX PyTorch shadow-inference worker.

Consumes RL_INFERENCE jobs from the shared durable database queue. The API
service only serializes validated market bars and waits for the worker result;
this process owns model loading and neural inference. It never places orders.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from typing import Any, Dict, Optional

import pandas as pd
from loguru import logger

from config import settings
from core.jobs import JobQueueService, JobType, start_heartbeat_keeper
from core.rl.policy import TORCH_AVAILABLE, TORCH_IMPORT_ERROR
from core.storage import AssistantStorage
from core.system_metrics import get_cloud_resource_metrics
from engine.orchestrator import MultiAgentOrchestrator


class CloudRLWorkerRunner:
    def __init__(self, orchestrator: MultiAgentOrchestrator, worker_id: str = ""):
        self.orchestrator = orchestrator
        self.storage = orchestrator.storage
        self.queue = JobQueueService(self.storage)
        self.worker_id = worker_id or os.getenv("RL_WORKER_ID", f"rl-worker-{os.getpid()}")
        self.running = True
        self.current_job = ""
        self._training_lock = threading.Lock()
        self._training_thread: Optional[threading.Thread] = None
        self._training_job_id: str = ""
        prior = (self.storage.get_heartbeats() or {}).get("rl_worker") or {}
        prior_meta = prior.get("meta") or {}
        self.last_inference_ist = str(prior_meta.get("last_inference_ist") or "")
        self.processed_count = int(prior_meta.get("processed_count") or 0)

    def _active_model_details(self) -> Dict[str, Any]:
        model = self.storage.get_active_rl_model()
        if not model:
            return {"version": None, "available": False}
        path = str(model.get("artifact_path") or "")
        return {
            "version": str(model.get("model_version") or ""),
            "available": bool(path and os.path.isfile(path)),
        }

    def _heartbeat(self, status: str = "OPERATIONAL", last_error: str = "") -> None:
        self.storage.upsert_heartbeat(
            "rl_worker",
            instance_id=self.worker_id,
            status=status,
            pid=os.getpid(),
            meta={
                "torch_available": TORCH_AVAILABLE,
                "runtime_dependency_status": "AVAILABLE" if TORCH_AVAILABLE else "UNAVAILABLE_DEPENDENCY",
                "dependency_error": TORCH_IMPORT_ERROR,
                "active_model_version": self._active_model_details()["version"],
                "active_model_available": self._active_model_details()["available"],
                "current_job": self.current_job or None,
                "training_active": bool(self._training_thread and self._training_thread.is_alive()),
                "current_training_job": self._training_job_id or None,
                "inference_mode": "REMOTE_SHADOW_ONLY",
                "last_inference_ist": self.last_inference_ist or None,
                "processed_count": self.processed_count,
                "resources": get_cloud_resource_metrics(),
            },
            last_error=last_error,
        )

    @staticmethod
    def _restore_frame(rows: Any) -> pd.DataFrame | None:
        if not rows:
            return None
        frame = pd.DataFrame(rows)
        if "timestamp" not in frame.columns:
            raise ValueError("RL inference payload is missing bar timestamps.")
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
        frame = frame.dropna(subset=["timestamp"]).set_index("timestamp").sort_index()
        for col in frame.columns:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
        return frame.dropna(how="all")

    def _execute(self, job: Dict[str, Any]) -> str:
        jtype = str(job.get("job_type") or JobType.RL_INFERENCE)
        payload = job.get("payload") or {}
        if jtype == JobType.RL_TRAINING:
            from core.rl.trainer import run_cloud_rl_training_cycle

            frame = self._restore_frame(payload.get("bars"))
            res = run_cloud_rl_training_cycle(
                self.orchestrator.storage,
                trigger_mode=str(payload.get("trigger_mode") or "SCHEDULED"),
                worker_id=self.worker_id,
                job_queue_id=int(job["job_id"]) if str(job.get("job_id", "")).isdigit() else None,
                force=bool(payload.get("force", False)),
                dev_override=(bool(payload["dev_override"]) if "dev_override" in payload else None),
                min_experiences=(int(payload["min_experiences"]) if payload.get("min_experiences") is not None else None),
                epochs=int(payload.get("epochs") or 48),
                symbol=str(payload.get("symbol") or "RELIANCE"),
                exchange=str(payload.get("exchange") or "NSE"),
                market_df=frame,
            )
            return json.dumps(res, default=str, separators=(",", ":"))

        params = dict(payload.get("params") or {})
        frame = self._restore_frame(payload.get("bars"))
        if frame is None or frame.empty:
            raise ValueError("RL inference job contains no valid OHLCV bars.")

        index_frame = self._restore_frame(payload.get("index_bars"))
        now_value = params.pop("now_dt", None)
        if now_value:
            params["now_dt"] = pd.Timestamp(now_value).to_pydatetime()
        else:
            params["now_dt"] = None

        params["df"] = frame
        params["index_df"] = index_frame
        params["force_local"] = True
        result = self.orchestrator.rl_shadow.evaluate_live_observation(**params)
        result["inference_backend"] = "dedicated_rl_worker"
        result["inference_worker_id"] = self.worker_id
        return json.dumps(result, default=str, separators=(",", ":"))

    def _run_training_background(self, job: Dict[str, Any]) -> None:
        jid = str(job.get("job_id") or "")
        with self._training_lock:
            self._training_job_id = jid
            try:
                result_json = self._execute(job)
                self.queue.complete_job(job["job_id"], summary=result_json)
                self.processed_count += 1
                self._heartbeat("OPERATIONAL")
            except Exception as exc:
                logger.exception(f"RL training job {jid} failed: {exc}")
                failed = self.queue.fail_job(job["job_id"], error=str(exc))
                self._heartbeat(
                    "DEGRADED" if failed.get("status") == "PENDING" else "FAILED",
                    last_error=str(exc),
                )
            finally:
                self._training_job_id = ""

    def run_once(self, wait_for_training: bool = True) -> int:
        if not TORCH_AVAILABLE:
            self._heartbeat("DEGRADED", TORCH_IMPORT_ERROR or "PyTorch is unavailable")
            return 0

        self._heartbeat("OPERATIONAL")
        self.queue.recover_stuck_jobs(job_types=(JobType.RL_INFERENCE, JobType.RL_TRAINING))
        processed = 0

        # 1. Start RL_TRAINING asynchronously if idle so it never blocks real-time RL_INFERENCE
        if not (self._training_thread and self._training_thread.is_alive()):
            train_job = self.queue.claim_next_job(self.worker_id, job_types=(JobType.RL_TRAINING,))
            if train_job:
                t = threading.Thread(
                    target=self._run_training_background,
                    args=(train_job,),
                    name=f"rl-train-{train_job.get('job_id')}",
                    daemon=True,
                )
                self._training_thread = t
                t.start()
                processed += 1
                if wait_for_training:
                    t.join(timeout=120.0)
                    return processed

        # 2. Always prioritize and serve RL_INFERENCE immediately on the main loop
        job = self.queue.claim_next_job(self.worker_id, job_types=(JobType.RL_INFERENCE,))
        if not job:
            return processed

        self.current_job = str(job.get("job_id") or "")
        try:
            result_json = self._execute(job)
            self.queue.complete_job(job["job_id"], summary=result_json)
            from core.storage import now_ist_str
            self.last_inference_ist = now_ist_str()
            self.processed_count += 1
            self._heartbeat("OPERATIONAL")
            return processed + 1
        except Exception as exc:
            logger.exception(f"RL inference job {self.current_job} failed: {exc}")
            failed = self.queue.fail_job(job["job_id"], error=str(exc))
            self._heartbeat(
                "DEGRADED" if failed.get("status") == "PENDING" else "FAILED",
                last_error=str(exc),
            )
            return processed
        finally:
            self.current_job = ""

    def run_forever(self) -> None:
        hb_stop = threading.Event()
        start_heartbeat_keeper(
            self.storage.db_path,
            "rl_worker",
            self.worker_id,
            lambda: {
                "status": "OPERATIONAL" if TORCH_AVAILABLE else "DEGRADED",
                "meta": {
                    "torch_available": TORCH_AVAILABLE,
                    "runtime_dependency_status": "AVAILABLE" if TORCH_AVAILABLE else "UNAVAILABLE_DEPENDENCY",
                    "dependency_error": TORCH_IMPORT_ERROR,
                    "active_model_version": self._active_model_details()["version"],
                    "active_model_available": self._active_model_details()["available"],
                    "current_job": self.current_job or None,
                    "training_active": bool(self._training_thread and self._training_thread.is_alive()),
                    "current_training_job": self._training_job_id or None,
                    "inference_mode": "REMOTE_SHADOW_ONLY",
                    "last_inference_ist": self.last_inference_ist or None,
                    "processed_count": self.processed_count,
                },
                "last_error": "" if TORCH_AVAILABLE else (TORCH_IMPORT_ERROR or "PyTorch is unavailable"),
            },
            hb_stop,
            interval_sec=settings.worker.HEARTBEAT_INTERVAL_SECONDS,
        )
        logger.info(
            f"DHANVIX RL worker started (id={self.worker_id}, "
            f"torch_available={TORCH_AVAILABLE}, backend={self.storage.backend_name})."
        )
        try:
            while self.running:
                did_work = 0
                try:
                    did_work = self.run_once(wait_for_training=False)
                except Exception as exc:
                    logger.exception(f"RL worker loop failed: {exc}")
                    try:
                        self._heartbeat("FAILED", str(exc))
                    except Exception:
                        pass
                if did_work > 0:
                    continue
                for _ in range(max(1, int(os.getenv("RL_WORKER_POLL_SECONDS", "1")))):
                    if not self.running:
                        break
                    time.sleep(1)
        finally:
            hb_stop.set()
            try:
                self._heartbeat("STOPPED")
            except Exception:
                pass
            logger.info("DHANVIX RL worker stopped cleanly.")


def main() -> None:
    once = "--once" in sys.argv
    db_target = settings.db.DATABASE_URL or settings.DB_PATH
    storage = AssistantStorage(db_target)
    orchestrator = MultiAgentOrchestrator(storage=storage)
    runner = CloudRLWorkerRunner(orchestrator)

    def _handle_signal(*_args: Any) -> None:
        runner.running = False

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    if once:
        runner.run_once(wait_for_training=True)
    else:
        runner.run_forever()


if __name__ == "__main__":
    main()
