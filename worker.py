"""
worker.py — Standalone DHANVIX Background Worker Process.
Runs independently of web_server.py and user laptops/browsers.
Claims queued jobs from PostgreSQL/SQLite, enforces retries & timeouts,
emits worker heartbeats, and starts optional Telegram bot polling once.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
import time
from loguru import logger

from config import settings
from core.jobs import JobQueueService, execute_queued_job, start_heartbeat_keeper
from core.storage import AssistantStorage
from engine.orchestrator import MultiAgentOrchestrator


class CloudWorkerRunner:
    def __init__(self, orchestrator: MultiAgentOrchestrator, worker_id: str = ""):
        self.orchestrator = orchestrator
        self.storage = orchestrator.storage
        self.queue = JobQueueService(self.storage)
        self.worker_id = worker_id or settings.worker.WORKER_ID
        self.running = True
        self._last_hb_ts = 0.0
        self._was_degraded = False
        self._active_started_ep = 0.0
        self._active_timeout_sec = 0
        self._active_job_type = ""

    def _emit_heartbeat(self, status: str = "OPERATIONAL", last_error: str = ""):
        from core.system_metrics import get_cloud_resource_metrics

        self.storage.upsert_heartbeat(
            "worker",
            instance_id=self.worker_id,
            status=status,
            pid=os.getpid(),
            meta={"db_backend": self.storage.backend_name, "resources": get_cloud_resource_metrics()},
            last_error=last_error,
        )
        self._last_hb_ts = time.time()

    def run_once(self) -> int:
        """Process at most all currently due PENDING jobs and emit heartbeat cleanly."""
        self._emit_heartbeat("OPERATIONAL")
        self.queue.recover_stuck_jobs(exclude_job_types=("RL_INFERENCE", "RL_TRAINING"))
        processed = 0
        while self.running:
            job = self.queue.claim_next_job(self.worker_id, exclude_job_types=("RL_INFERENCE", "RL_TRAINING"))
            if not job:
                break
            job_id = job["job_id"]
            self._active_job_type = str(job.get("job_type") or "")
            self._active_started_ep = time.time()
            self._active_timeout_sec = int(job.get("timeout_seconds") or settings.worker.STUCK_JOB_TIMEOUT_SECONDS)
            try:
                summary = execute_queued_job(job, self.orchestrator)
                self.queue.complete_job(job_id, summary=summary)
                processed += 1
                if self._was_degraded:
                    self._was_degraded = False
                    self.orchestrator.alerts.broadcast(
                        f"DHANVIX Cloud Worker '{self.worker_id}' recovered and completed {job['job_type']}.",
                        symbol="SYSTEM",
                        title="DHANVIX Worker Recovery",
                        category="RECOVERY",
                    )
                if (time.time() - self._last_hb_ts) >= settings.worker.HEARTBEAT_INTERVAL_SECONDS:
                    self._emit_heartbeat("OPERATIONAL")
            except Exception as exc:
                err_msg = str(exc)
                logger.warning(f"Worker job {job_id} ({job['job_type']}) failed: {err_msg}")
                res = self.queue.fail_job(job_id, error=err_msg)
                self._was_degraded = True
                self._emit_heartbeat("DEGRADED" if res["status"] == "PENDING" else "FAILED", last_error=err_msg)
                if res["status"] == "DEAD_LETTER":
                    self.orchestrator.alerts.broadcast(
                        f"CRITICAL: Worker job {job['job_type']} exhausted retries ({res['attempts']} attempts): {err_msg}",
                        symbol="SYSTEM",
                        title="DHANVIX Worker Failure",
                        priority="high",
                        category="WORKER_FAILURE",
                        dedup_key=f"deadletter_{job['job_type']}",
                    )
            finally:
                self._active_started_ep = 0.0
                self._active_timeout_sec = 0
                self._active_job_type = ""
        return processed

    def run_forever(self, start_telegram_listener: bool = True):
        pulse_stop = threading.Event()
        if start_telegram_listener:
            self.orchestrator.alerts.start_telegram_bot(
                self.orchestrator._handle_telegram_query,
                meta_handler=getattr(self.orchestrator, "handle_telegram_inbound_event", None),
            )
            if hasattr(self.orchestrator, "start_held_position_5s_monitor"):
                self.orchestrator.start_held_position_5s_monitor(stop_event=pulse_stop)

        hb_stop = threading.Event()
        start_heartbeat_keeper(
            self.storage.db_path,
            "worker",
            self.worker_id,
            lambda: {
                "status": "DEGRADED" if self._was_degraded else "OPERATIONAL",
                "active_started_ep": self._active_started_ep,
                "active_timeout_sec": self._active_timeout_sec,
                "active_job_type": self._active_job_type,
                "meta": {
                    "db_backend": self.storage.backend_name,
                    "active_job_type": self._active_job_type or None,
                },
            },
            hb_stop,
            interval_sec=settings.worker.HEARTBEAT_INTERVAL_SECONDS,
        )
        logger.info(f"DHANVIX Worker started (id={self.worker_id}, backend={self.storage.backend_name}).")
        try:
            while self.running:
                try:
                    self.run_once()
                except Exception as exc:
                    logger.error(f"Worker loop exception: {exc}")
                    try:
                        self._emit_heartbeat("FAILED", last_error=str(exc))
                    except Exception:
                        pass
                for _ in range(max(1, settings.worker.POLL_INTERVAL_SECONDS)):
                    if not self.running:
                        break
                    if (time.time() - self._last_hb_ts) >= settings.worker.HEARTBEAT_INTERVAL_SECONDS:
                        try:
                            self._emit_heartbeat("OPERATIONAL")
                        except Exception:
                            pass
                    time.sleep(1.0)
        finally:
            pulse_stop.set()
            hb_stop.set()
            self.orchestrator.alerts.stop_telegram_bot()
            logger.info("DHANVIX Worker stopped cleanly.")


def main():
    once = "--once" in sys.argv
    db_target = settings.db.DATABASE_URL or settings.DB_PATH
    storage = AssistantStorage(db_target)
    orch = MultiAgentOrchestrator(storage=storage)
    runner = CloudWorkerRunner(orch)

    def _handle_sig(*_):
        runner.running = False

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    if once:
        runner.run_once()
    else:
        runner.run_forever()


if __name__ == "__main__":
    main()
