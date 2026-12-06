"""
scheduler.py — Standalone Calendar-Aware DHANVIX Cloud Scheduler Process.
Enqueues idempotent jobs on NSE/BSE trading sessions, recovers stuck jobs,
detects dead worker heartbeats, and alerts on failures/recoveries.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from loguru import logger

from config import settings
from core.jobs import MarketSchedulePlanner
from core.storage import AssistantStorage
from engine.orchestrator import MultiAgentOrchestrator


class CloudSchedulerRunner:
    def __init__(self, orchestrator: MultiAgentOrchestrator, scheduler_id: str = ""):
        self.orchestrator = orchestrator
        self.storage = orchestrator.storage
        self.planner = MarketSchedulePlanner(self.storage, calendar=orchestrator.market_calendar)
        self.scheduler_id = scheduler_id or f"scheduler-{os.getpid()}"
        self.running = True
        self._worker_alerted_stale = False

    def tick_once(self):
        out = self.planner.tick(scheduler_id=self.scheduler_id)

        # Monitor worker heartbeat freshness and emit bounded failure/recovery alerts
        hbs = self.storage.get_heartbeats()
        w_hb = hbs.get("worker")
        if w_hb:
            age = time.time() - float(w_hb.get("last_heartbeat_epoch") or 0.0)
            if age > settings.worker.STALE_HEARTBEAT_SECONDS:
                if not self._worker_alerted_stale:
                    self._worker_alerted_stale = True
                    self.orchestrator.alerts.broadcast(
                        f"ALERT: DHANVIX background worker heartbeat stale ({int(age)}s).",
                        symbol="SYSTEM",
                        title="DHANVIX Worker Offline",
                        priority="high",
                        category="WORKER_FAILURE",
                        dedup_key="worker_heartbeat_stale",
                    )
            elif self._worker_alerted_stale:
                self._worker_alerted_stale = False
                self.orchestrator.alerts.broadcast(
                    "RECOVERY: DHANVIX background worker heartbeat restored.",
                    symbol="SYSTEM",
                    title="DHANVIX Worker Restored",
                    category="RECOVERY",
                )
        return out

    def run_forever(self, interval_seconds: int = 30):
        logger.info(f"DHANVIX Scheduler started (id={self.scheduler_id}, backend={self.storage.backend_name}).")
        try:
            while self.running:
                try:
                    self.tick_once()
                except Exception as exc:
                    logger.error(f"Scheduler tick failure: {exc}")
                    try:
                        self.storage.upsert_heartbeat("scheduler", self.scheduler_id, status="FAILED", last_error=str(exc))
                    except Exception:
                        pass
                for _ in range(max(5, int(interval_seconds))):
                    if not self.running:
                        break
                    time.sleep(1.0)
        finally:
            logger.info("DHANVIX Scheduler stopped cleanly.")


def main():
    once = "--once" in sys.argv
    db_target = settings.db.DATABASE_URL or settings.DB_PATH
    storage = AssistantStorage(db_target)
    orch = MultiAgentOrchestrator(storage=storage)
    runner = CloudSchedulerRunner(orch)

    def _handle_sig(*_):
        runner.running = False

    signal.signal(signal.SIGINT, _handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sig)

    if once:
        runner.tick_once()
    else:
        runner.run_forever()


if __name__ == "__main__":
    main()
