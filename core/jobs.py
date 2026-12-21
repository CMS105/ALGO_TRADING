"""
core/jobs.py — Persistent job queue, exponential backoff retries, stuck-job recovery,
calendar-aware market schedule planner, and honest cloud/system health aggregation.
"""

from __future__ import annotations

import datetime
import json
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from config import settings
from core.db_compat import DBConnectionCompat
from core.market_calendar import MarketCalendarService, default_market_calendar
from core.storage import AssistantStorage, IST, now_ist_str


class JobType:
    NEWS_REFRESH = "NEWS_REFRESH"
    MARKET_SCAN = "MARKET_SCAN"
    SYMBOL_ANALYSIS = "SYMBOL_ANALYSIS"
    PRE_MARKET_PLAN = "PRE_MARKET_PLAN"
    DAILY_TOP_PICKS = "DAILY_TOP_PICKS"
    POSITION_MONITOR = "POSITION_MONITOR"
    POST_MARKET_EVAL = "POST_MARKET_EVAL"
    LIVE_VALIDATION = "LIVE_VALIDATION"
    RL_RESEARCH_MAINTENANCE = "RL_RESEARCH_MAINTENANCE"
    RL_INFERENCE = "RL_INFERENCE"
    RL_TRAINING = "RL_TRAINING"
    DAILY_AI_REPORT = "DAILY_AI_REPORT"
    FORECAST_GENERATION = "FORECAST_GENERATION"
    FORECAST_OUTCOME_EVALUATION = "FORECAST_OUTCOME_EVALUATION"
    FORECAST_MODEL_MONITORING = "FORECAST_MODEL_MONITORING"
    FORECAST_DATA_VALIDATION = "FORECAST_DATA_VALIDATION"


def _ist_now(now_dt: Optional[datetime.datetime] = None) -> datetime.datetime:
    if now_dt is None:
        return datetime.datetime.now(IST)
    return now_dt.replace(tzinfo=IST) if now_dt.tzinfo is None else now_dt.astimezone(IST)


class JobQueueService:
    """SQLite/PostgreSQL-backed durable job queue with idempotency, backoff, and crash recovery."""

    def __init__(self, storage: AssistantStorage):
        self.storage = storage

    def enqueue_job(
        self,
        job_type: str,
        payload: Optional[Dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
        max_retries: Optional[int] = None,
        timeout_seconds: Optional[int] = None,
        delay_seconds: float = 0.0,
    ) -> Dict[str, Any]:
        now_ep = time.time()
        avail_ep = now_ep + max(0.0, float(delay_seconds))
        now_s = now_ist_str()
        job_id = f"job_{job_type.lower()}_{uuid.uuid4().hex[:10]}"
        idem = str(idempotency_key).strip() if idempotency_key else None
        retries = int(max_retries if max_retries is not None else settings.worker.MAX_JOB_RETRIES)
        timeout = int(timeout_seconds if timeout_seconds is not None else settings.worker.STUCK_JOB_TIMEOUT_SECONDS)

        with self.storage.lock:
            if idem:
                existing = self.storage.conn.execute(
                    "SELECT job_id, status FROM background_jobs WHERE idempotency_key = ?",
                    (idem,),
                ).fetchone()
                if existing:
                    return {
                        "enqueued": False,
                        "duplicate": True,
                        "job_id": existing["job_id"],
                        "status": existing["status"],
                    }

            self.storage.conn.execute(
                """
                INSERT INTO background_jobs
                (job_id, idempotency_key, job_type, payload_json, status, attempts, max_retries,
                 available_after_epoch, timeout_seconds, created_ist, updated_ist)
                VALUES (?, ?, ?, ?, 'PENDING', 0, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    idem,
                    str(job_type).upper(),
                    json.dumps(payload or {}),
                    retries,
                    avail_ep,
                    timeout,
                    now_s,
                    now_s,
                ),
            )
            self.storage.conn.commit()
        return {"enqueued": True, "duplicate": False, "job_id": job_id, "status": "PENDING"}

    def claim_next_job(
        self,
        worker_id: str,
        now_epoch: Optional[float] = None,
        job_types: Optional[tuple[str, ...]] = None,
        exclude_job_types: Optional[tuple[str, ...]] = None,
    ) -> Optional[Dict[str, Any]]:
        now_ep = float(now_epoch if now_epoch is not None else time.time())
        now_s = now_ist_str()
        clauses = ["status = 'PENDING'", "available_after_epoch <= ?"]
        params: List[Any] = [now_ep]
        if job_types:
            clauses.append("job_type IN (" + ",".join("?" for _ in job_types) + ")")
            params.extend(str(j).upper() for j in job_types)
        if exclude_job_types:
            clauses.append("job_type NOT IN (" + ",".join("?" for _ in exclude_job_types) + ")")
            params.extend(str(j).upper() for j in exclude_job_types)
        query = (
            "SELECT * FROM background_jobs WHERE "
            + " AND ".join(clauses)
            + " ORDER BY available_after_epoch ASC, created_ist ASC LIMIT 1"
        )
        with self.storage.lock:
            row = self.storage.conn.execute(query, tuple(params)).fetchone()
            if not row:
                return None

            cur = self.storage.conn.execute(
                """
                UPDATE background_jobs
                SET status = 'RUNNING',
                    worker_id = ?,
                    attempts = attempts + 1,
                    available_after_epoch = ?,
                    started_ist = ?,
                    updated_ist = ?
                WHERE job_id = ? AND status = 'PENDING'
                """,
                (str(worker_id), now_ep, now_s, now_s, row["job_id"]),
            )
            self.storage.conn.commit()
            if cur.rowcount != 1:
                return None
            claimed = self.storage.conn.execute(
                "SELECT * FROM background_jobs WHERE job_id = ?",
                (row["job_id"],),
            ).fetchone()
        return self._hydrate_job(claimed)

    def complete_job(self, job_id: str, summary: str = "") -> bool:
        now_s = now_ist_str()
        with self.storage.lock:
            cur = self.storage.conn.execute(
                """
                UPDATE background_jobs
                SET status = 'COMPLETED',
                    completed_ist = ?,
                    result_summary = ?,
                    last_error = '',
                    updated_ist = ?
                WHERE job_id = ? AND status = 'RUNNING'
                """,
                (now_s, str(summary or "")[:20000], now_s, str(job_id)),
            )
            self.storage.conn.commit()
            return cur.rowcount == 1

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        """Return one queue record so an API caller can collect a worker result."""
        with self.storage.lock:
            row = self.storage.conn.execute(
                "SELECT * FROM background_jobs WHERE job_id = ?",
                (str(job_id),),
            ).fetchone()
        return self._hydrate_job(row) if row else None

    def fail_job(
        self,
        job_id: str,
        error: str,
        backoff_base_sec: Optional[float] = None,
        now_epoch: Optional[float] = None,
    ) -> Dict[str, Any]:
        now_ep = float(now_epoch if now_epoch is not None else time.time())
        now_s = now_ist_str()
        base = float(backoff_base_sec if backoff_base_sec is not None else settings.worker.RETRY_BACKOFF_BASE_SECONDS)

        with self.storage.lock:
            row = self.storage.conn.execute(
                "SELECT attempts, max_retries, job_type FROM background_jobs WHERE job_id = ?",
                (str(job_id),),
            ).fetchone()
            if not row:
                return {"found": False, "status": "MISSING"}

            attempts = int(row["attempts"] or 0)
            max_retries = int(row["max_retries"] or 3)
            if attempts < max_retries:
                backoff = min(900.0, base * (2 ** max(0, attempts - 1)))
                new_status = "PENDING"
                next_ep = now_ep + backoff
                comp = ""
            else:
                backoff = 0.0
                new_status = "DEAD_LETTER"
                next_ep = now_ep
                comp = now_s

            self.storage.conn.execute(
                """
                UPDATE background_jobs
                SET status = ?,
                    available_after_epoch = ?,
                    completed_ist = ?,
                    last_error = ?,
                    updated_ist = ?
                WHERE job_id = ?
                """,
                (new_status, next_ep, comp, str(error or "")[:500], now_s, str(job_id)),
            )
            self.storage.conn.commit()
        return {"found": True, "job_id": job_id, "status": new_status, "attempts": attempts, "backoff_sec": backoff}

    def recover_stuck_jobs(
        self,
        now_epoch: Optional[float] = None,
        backoff_base_sec: Optional[float] = None,
        job_types: Optional[tuple[str, ...]] = None,
        exclude_job_types: Optional[tuple[str, ...]] = None,
    ) -> List[Dict[str, Any]]:
        """Detect timed-out RUNNING jobs, optionally scoped to one worker's job types."""
        now_ep = float(now_epoch if now_epoch is not None else time.time())
        clauses = ["status = 'RUNNING'"]
        params: List[Any] = []
        if job_types:
            clauses.append("job_type IN (" + ",".join("?" for _ in job_types) + ")")
            params.extend(str(j).upper() for j in job_types)
        if exclude_job_types:
            clauses.append("job_type NOT IN (" + ",".join("?" for _ in exclude_job_types) + ")")
            params.extend(str(j).upper() for j in exclude_job_types)
        query = (
            "SELECT job_id, job_type, worker_id, available_after_epoch, timeout_seconds "
            "FROM background_jobs WHERE " + " AND ".join(clauses)
        )
        with self.storage.lock:
            running = self.storage.conn.execute(query, tuple(params)).fetchall()

        recovered: List[Dict[str, Any]] = []
        for r in running:
            started_ep = float(r["available_after_epoch"] or 0.0)
            timeout = int(r["timeout_seconds"] or settings.worker.STUCK_JOB_TIMEOUT_SECONDS)
            if started_ep > 0 and (now_ep - started_ep) > timeout:
                res = self.fail_job(
                    r["job_id"],
                    error=f"Stuck job timeout exceeded ({int(now_ep - started_ep)}s > {timeout}s; worker={r['worker_id']})",
                    backoff_base_sec=backoff_base_sec,
                    now_epoch=now_ep,
                )
                recovered.append(res)
        return recovered

    def get_job_stats(self) -> Dict[str, Any]:
        with self.storage.lock:
            rows = self.storage.conn.execute(
                "SELECT status, COUNT(*) as cnt FROM background_jobs GROUP BY status"
            ).fetchall()
            counts = {str(r["status"]): int(r["cnt"]) for r in rows}

            last_by_type: Dict[str, Optional[str]] = {}
            for jt in (
                JobType.MARKET_SCAN,
                JobType.NEWS_REFRESH,
                JobType.POSITION_MONITOR,
                JobType.SYMBOL_ANALYSIS,
                JobType.POST_MARKET_EVAL,
            ):
                lr = self.storage.conn.execute(
                    "SELECT completed_ist FROM background_jobs WHERE job_type = ? AND status = 'COMPLETED' ORDER BY completed_ist DESC LIMIT 1",
                    (jt,),
                ).fetchone()
                last_by_type[jt] = lr["completed_ist"] if lr else None

            recent_failures = self.storage.conn.execute(
                "SELECT job_id, job_type, attempts, last_error, updated_ist FROM background_jobs WHERE status IN ('DEAD_LETTER', 'FAILED') OR last_error != '' ORDER BY updated_ist DESC LIMIT 10"
            ).fetchall()
            recent_jobs = self.storage.conn.execute(
                "SELECT job_id, job_type, status, attempts, worker_id, started_ist, completed_ist, last_error, result_summary, created_ist FROM background_jobs ORDER BY created_ist DESC LIMIT 25"
            ).fetchall()

        return {
            "counts": {
                "PENDING": counts.get("PENDING", 0),
                "RUNNING": counts.get("RUNNING", 0),
                "COMPLETED": counts.get("COMPLETED", 0),
                "DEAD_LETTER": counts.get("DEAD_LETTER", 0),
            },
            "last_completed": last_by_type,
            "recent_failures": [dict(r) for r in recent_failures],
            "recent_jobs": [dict(r) for r in recent_jobs],
        }

    def prune_old_completed_jobs(self, older_than_days: int = 7) -> int:
        cutoff = (datetime.datetime.now(IST) - datetime.timedelta(days=max(1, older_than_days))).strftime("%Y-%m-%d")
        with self.storage.lock:
            cur = self.storage.conn.execute(
                "DELETE FROM background_jobs WHERE status = 'COMPLETED' AND substr(completed_ist, 1, 10) < ?",
                (cutoff,),
            )
            self.storage.conn.commit()
            return int(cur.rowcount or 0)

    def _hydrate_job(self, r: Any) -> Dict[str, Any]:
        d = dict(r)
        try:
            d["payload"] = json.loads(d.pop("payload_json", "{}") or "{}")
        except Exception:
            d["payload"] = {}
        return d


class MarketSchedulePlanner:
    """
    Calendar-aware IST schedule generator separating Overnight, Pre-Market, Live Market,
    Post-Market, and Weekend/Holiday operations with idempotent window keys.
    """

    def __init__(
        self,
        storage: AssistantStorage,
        calendar: Optional[MarketCalendarService] = None,
    ):
        self.storage = storage
        self.queue = JobQueueService(storage)
        self.calendar = calendar or default_market_calendar

    def compute_due_jobs(self, now_dt: Optional[datetime.datetime] = None) -> List[Dict[str, Any]]:
        now = _ist_now(now_dt)
        nse_st = self.calendar.evaluate_exchange("NSE", now=now)
        date_str = nse_st["date"]
        hhmm = nse_st["hhmm"]
        is_trading_day = bool(nse_st.get("is_trading_day"))
        cal_verified = bool(nse_st.get("calendar_verified"))
        minute_of_day = now.hour * 60 + now.minute

        due: List[Dict[str, Any]] = []
        bucket_2m = minute_of_day // 2
        bucket_5m = minute_of_day // 5
        bucket_15m = minute_of_day // 15
        val_interval = max(1, min(15, int(getattr(settings.trading, "LIVE_VALIDATION_INTERVAL_MINUTES", 5) or 5)))
        bucket_val = minute_of_day // val_interval

        # Fail closed on market jobs if exchange calendar could not be verified
        if not cal_verified or not is_trading_day:
            due.append({
                "job_type": JobType.NEWS_REFRESH,
                "idempotency_key": f"news_off_{date_str}_{bucket_15m}",
                "payload": {"phase": "OFF_SESSION_OR_HOLIDAY"},
            })
            due.append({
                "job_type": JobType.RL_RESEARCH_MAINTENANCE,
                "idempotency_key": f"rl_maint_{date_str}",
                "payload": {"date": date_str},
            })
            due.append({
                "job_type": JobType.RL_TRAINING,
                "idempotency_key": f"rl_train_{date_str}",
                "payload": {"trigger_mode": "SCHEDULED", "date": date_str},
            })
            due.append({
                "job_type": JobType.FORECAST_OUTCOME_EVALUATION,
                "idempotency_key": f"fc_eval_off_{date_str}_{bucket_15m}",
                "payload": {"date": date_str},
            })
            return due

        # Pre-Market window (08:30 - 09:14 IST on verified trading day)
        if "08:30" <= hhmm <= "09:14":
            due.append({
                "job_type": JobType.PRE_MARKET_PLAN,
                "idempotency_key": f"premarket_{date_str}",
                "payload": {"session_label": "PRE_MARKET_0830"},
            })
            due.append({
                "job_type": JobType.NEWS_REFRESH,
                "idempotency_key": f"news_pre_{date_str}_{bucket_5m}",
                "payload": {"phase": "PRE_MARKET"},
            })
            if hhmm >= "09:10":
                due.append({
                    "job_type": JobType.DAILY_TOP_PICKS,
                    "idempotency_key": f"dailypicks_{date_str}",
                    "payload": {"date": date_str},
                })
            return due

        # Live Regular Trading Window (09:15 - 15:30 IST on verified trading day)
        if bool(nse_st.get("is_open")) or ("09:15" <= hhmm <= "15:30"):
            if hhmm <= "09:45":
                due.append({
                    "job_type": JobType.PRE_MARKET_PLAN,
                    "idempotency_key": f"premarket_{date_str}",
                    "payload": {"session_label": "PRE_MARKET_RECOVERY"},
                })
            due.append({
                "job_type": JobType.POSITION_MONITOR,
                "idempotency_key": f"posmon_{date_str}_{hhmm}",
                "payload": {"hhmm": hhmm},
            })
            due.append({
                "job_type": JobType.MARKET_SCAN,
                "idempotency_key": f"scan_{date_str}_{bucket_2m}",
                "payload": {"bucket": bucket_2m},
            })
            due.append({
                "job_type": JobType.SYMBOL_ANALYSIS,
                "idempotency_key": f"sym_{date_str}_{bucket_5m}",
                "payload": {"bucket": bucket_5m},
            })
            due.append({
                "job_type": JobType.LIVE_VALIDATION,
                "idempotency_key": f"liveval_{date_str}_{val_interval}m_{bucket_val}",
                "payload": {"bucket": bucket_val, "interval_minutes": val_interval},
                "timeout_seconds": max(300, int(settings.worker.STUCK_JOB_TIMEOUT_SECONDS)),
            })
            due.append({
                "job_type": JobType.NEWS_REFRESH,
                "idempotency_key": f"news_live_{date_str}_{bucket_5m}",
                "payload": {"phase": "LIVE"},
            })
            due.append({
                "job_type": JobType.FORECAST_DATA_VALIDATION,
                "idempotency_key": f"fc_dq_{date_str}_{bucket_15m}",
                "payload": {"date": date_str, "bucket": bucket_15m},
            })
            due.append({
                "job_type": JobType.FORECAST_GENERATION,
                "idempotency_key": f"fc_gen_{date_str}_{bucket_15m}",
                "payload": {"date": date_str, "timeframe": "15m", "bucket": bucket_15m},
            })
            due.append({
                "job_type": JobType.FORECAST_OUTCOME_EVALUATION,
                "idempotency_key": f"fc_eval_{date_str}_{bucket_15m}",
                "payload": {"date": date_str, "bucket": bucket_15m},
            })
            return due

        # Post-Market Window (15:35 - 16:30 IST; recovers missed post-market until 23:59)
        if hhmm >= "15:35":
            due.append({
                "job_type": JobType.POST_MARKET_EVAL,
                "idempotency_key": f"postmarket_{date_str}",
                "payload": {"session_label": "POST_MARKET_1535", "date": date_str},
            })
            if hhmm >= "15:40":
                due.append({
                    "job_type": JobType.RL_TRAINING,
                    "idempotency_key": f"rl_train_{date_str}",
                    "payload": {"trigger_mode": "SCHEDULED", "date": date_str},
                })
                due.append({
                    "job_type": JobType.FORECAST_OUTCOME_EVALUATION,
                    "idempotency_key": f"fc_eval_post_{date_str}",
                    "payload": {"date": date_str},
                })
                due.append({
                    "job_type": JobType.FORECAST_MODEL_MONITORING,
                    "idempotency_key": f"fc_mon_post_{date_str}",
                    "payload": {"date": date_str},
                })
            report_hhmm = os.getenv("DAILY_REPORT_TIME_IST", "17:00").strip() or "17:00"
            if hhmm >= report_hhmm:
                due.append({
                    "job_type": JobType.DAILY_AI_REPORT,
                    "idempotency_key": f"daily_report_{date_str}",
                    "payload": {"trigger_mode": "SCHEDULED", "date": date_str},
                })

        # Overnight (both pre-dawn <08:30 & post-close >16:30): news refresh + daily research maintenance
        due.append({
            "job_type": JobType.NEWS_REFRESH,
            "idempotency_key": f"news_overnight_{date_str}_{bucket_15m}",
            "payload": {"phase": "OVERNIGHT"},
        })
        due.append({
            "job_type": JobType.RL_RESEARCH_MAINTENANCE,
            "idempotency_key": f"rl_maint_{date_str}",
            "payload": {"date": date_str},
        })
        return due

    _SINGLETON_PERIODIC_JOBS = frozenset({
        JobType.POSITION_MONITOR,
        JobType.MARKET_SCAN,
        JobType.SYMBOL_ANALYSIS,
        JobType.LIVE_VALIDATION,
        JobType.NEWS_REFRESH,
        JobType.FORECAST_DATA_VALIDATION,
        JobType.FORECAST_GENERATION,
        JobType.FORECAST_OUTCOME_EVALUATION,
        JobType.FORECAST_MODEL_MONITORING,
    })

    def tick(self, now_dt: Optional[datetime.datetime] = None, scheduler_id: str = "scheduler-1") -> Dict[str, Any]:
        now = _ist_now(now_dt)
        recovered = self.queue.recover_stuck_jobs(exclude_job_types=("RL_INFERENCE", "RL_TRAINING"))
        due_jobs = self.compute_due_jobs(now_dt=now)

        # Prevent unbounded queue pile-up of periodic polling jobs when the worker is busy
        pending_periodic: set[str] = set()
        now_s = now_ist_str()
        with self.storage.lock:
            rows = self.storage.conn.execute(
                """
                SELECT job_id, job_type
                FROM background_jobs
                WHERE status = 'PENDING' AND attempts = 0
                ORDER BY available_after_epoch DESC, created_ist DESC
                """
            ).fetchall()
            superseded_ids: List[str] = []
            for r in rows or []:
                jt = str(r["job_type"] or "").upper()
                if jt in self._SINGLETON_PERIODIC_JOBS:
                    if jt in pending_periodic:
                        superseded_ids.append(str(r["job_id"]))
                    else:
                        pending_periodic.add(jt)
            if superseded_ids:
                placeholders = ",".join("?" for _ in superseded_ids)
                self.storage.conn.execute(
                    f"""
                    UPDATE background_jobs
                    SET status = 'COMPLETED',
                        completed_ist = ?,
                        result_summary = 'Superseded duplicate periodic tick',
                        updated_ist = ?
                    WHERE job_id IN ({placeholders}) AND status = 'PENDING'
                    """,
                    (now_s, now_s, *superseded_ids),
                )
                self.storage.conn.commit()

        enqueued: List[Dict[str, Any]] = []
        for spec in due_jobs:
            jtype = str(spec["job_type"]).upper()
            if jtype in self._SINGLETON_PERIODIC_JOBS and jtype in pending_periodic:
                continue
            res = self.queue.enqueue_job(
                job_type=spec["job_type"],
                payload=spec.get("payload"),
                idempotency_key=spec.get("idempotency_key"),
                timeout_seconds=spec.get("timeout_seconds"),
            )
            if res.get("enqueued"):
                if jtype in self._SINGLETON_PERIODIC_JOBS:
                    pending_periodic.add(jtype)
                enqueued.append({"job_id": res["job_id"], "job_type": spec["job_type"]})

        from core.system_metrics import get_cloud_resource_metrics

        self.storage.upsert_heartbeat(
            "scheduler",
            instance_id=scheduler_id,
            status="OPERATIONAL",
            pid=os.getpid(),
            meta={
                "due_checked": len(due_jobs),
                "newly_enqueued": len(enqueued),
                "recovered": len(recovered),
                "resources": get_cloud_resource_metrics(),
            },
        )
        return {"due_count": len(due_jobs), "enqueued": enqueued, "recovered": recovered}


def execute_queued_job(job: Dict[str, Any], orchestrator: Any) -> str:
    """Execute one claimed background job safely against MultiAgentOrchestrator without duplicate scheduling."""
    jtype = str(job.get("job_type") or "").upper()
    payload = job.get("payload") or {}

    if jtype == JobType.NEWS_REFRESH:
        res = orchestrator.refresh_news_tracked()
        if not res or res.get("ok") is False:
            raise RuntimeError(res.get("error") or "News refresh failed")
        return str(res.get("summary") or "News refreshed")

    if jtype == JobType.MARKET_SCAN:
        stocks = orchestrator.refresh_cash_scanner(force=True)
        orchestrator.refresh_trending_picks(max_picks=6, deep_analyze_count=3)
        try:
            orchestrator.scan_ema_20_200_crossovers(timeframes=("15m",), notify_telegram=True)
        except Exception:
            pass
        try:
            if hasattr(orchestrator, "send_top3_to_whatsapp"):
                orchestrator.send_top3_to_whatsapp(force=False)
        except Exception:
            pass
        return f"Scanned {len(stocks)} cash equities"

    if jtype == JobType.SYMBOL_ANALYSIS:
        sym = str(payload.get("symbol") or orchestrator.active_symbol or "RELIANCE")
        tf = str(payload.get("timeframe") or orchestrator.active_timeframe or "5m")
        res = orchestrator.analyze_symbol(sym, timeframe=tf, enforce_time_rules=True, prefer_cache=False)
        if res.get("error"):
            raise RuntimeError(f"Symbol analysis failed: {res['error']}")
        orchestrator.push_5m_telegram_update(force=False)
        return f"Analyzed {sym} ({tf}): {res.get('decision', {}).get('trade_decision', 'NO_TRADE')}"

    if jtype == JobType.PRE_MARKET_PLAN:
        res = orchestrator.run_planner_tracked(str(payload.get("session_label") or "PRE_MARKET_0830"))
        orchestrator.alerts.broadcast(
            "\n".join([
                "🗓️ DHANVIX — PRE-MARKET WATCHLIST",
                f"• Summary: {res.get('summary', '')}",
            ]),
            symbol="WATCHLIST",
            title="DHANVIX Pre-Market Plan",
            category="DAILY_SUMMARY",
            dedup_key=f"premarket_{datetime.datetime.now(IST).strftime('%Y-%m-%d')}",
        )
        return str(res.get("summary") or "Pre-market plan ready")

    if jtype == JobType.DAILY_TOP_PICKS:
        orchestrator.refresh_cash_scanner(force=True)
        orchestrator.refresh_trending_picks(max_picks=6, deep_analyze_count=3)
        out = orchestrator.send_daily_0910_alert()
        try:
            if hasattr(orchestrator, "send_top3_to_whatsapp"):
                orchestrator.send_top3_to_whatsapp(force=False)
        except Exception:
            pass
        return f"Daily 09:10 picks processed ({len(out.get('picks') or [])} picks)"

    if jtype == JobType.POSITION_MONITOR:
        held_warns = orchestrator.monitor_user_held_positions(analyze_fresh=True)
        pick_warns = orchestrator.monitor_active_picks_for_termination()
        val_res = orchestrator.monitor_validation_positions()
        if (val_res.get("paper_transitions") or 0) > 0 or (val_res.get("shadow_resolved") or 0) > 0:
            from core.adaptive_calibration import compute_live_calibration_profile
            compute_live_calibration_profile(orchestrator.storage)
        return (
            f"Monitored held/picks ({len(held_warns)} position alerts, {len(pick_warns)} pick alerts) "
            f"& validation (shadow={val_res['shadow_resolved']}, paper={val_res['paper_transitions']})"
        )

    if jtype == JobType.LIVE_VALIDATION:
        out = orchestrator.run_live_validation_cycle(enforce_time_rules=True)
        if (out.get("paper_transitions") or 0) > 0:
            from core.adaptive_calibration import compute_live_calibration_profile
            compute_live_calibration_profile(orchestrator.storage)
        return (
            f"Live validation checked {len(out['symbols_checked'])} symbols "
            f"(signals={out['signals_recorded']}, paper_new={out['paper_submitted']}, transitions={out['paper_transitions']})"
        )

    if jtype == JobType.POST_MARKET_EVAL:
        val_eod = orchestrator.monitor_validation_positions()
        from core.adaptive_calibration import check_performance_deterioration_alerts, compute_live_calibration_profile
        cal_prof = compute_live_calibration_profile(orchestrator.storage)
        check_performance_deterioration_alerts(orchestrator.storage, alerts=orchestrator.alerts)
        try:
            from core.rl.intelligence import run_daily_learning_intelligence_pipeline

            run_daily_learning_intelligence_pipeline(orchestrator.storage)
        except Exception as _intel_exc:
            logger.warning("Post-market RL intelligence pipeline warning: %s", _intel_exc)
        res = orchestrator.run_planner_tracked("POST_MARKET_1535")
        journal = orchestrator.storage.get_signals_journal(limit=40)
        closed_today = [j for j in journal if j.get("status") in ("WIN_T1", "WIN_T2", "STOP_LOSS", "INVALIDATED")]
        orchestrator.alerts.broadcast(
            "\n".join([
                "📊 DHANVIX — POST-MARKET SESSION REVIEW",
                f"• Summary: {res.get('summary', '')}",
                f"• Closed Signals: {len(closed_today)}",
                f"• Validation Resolved: shadow={val_eod.get('shadow_resolved', 0)}, paper={val_eod.get('paper_transitions', 0)}",
                f"• Calibrated Samples: {cal_prof.get('total_samples', 0)}",
            ]),
            symbol="SUMMARY",
            title="DHANVIX Post-Market Summary",
            category="DAILY_SUMMARY",
            dedup_key=f"postmarket_{datetime.datetime.now(IST).strftime('%Y-%m-%d')}",
        )
        return f"Post-market eval complete ({len(closed_today)} reviewed, validation paper={val_eod['paper_transitions']})"

    if jtype == JobType.RL_RESEARCH_MAINTENANCE:
        pruned = JobQueueService(orchestrator.storage).prune_old_completed_jobs(older_than_days=7)
        hist_pruned = orchestrator.storage.prune_operational_history()
        try:
            from core.rl.intelligence import run_daily_learning_intelligence_pipeline

            run_daily_learning_intelligence_pipeline(orchestrator.storage)
        except Exception as _intel_exc:
            logger.warning("Maintenance RL intelligence refresh warning: %s", _intel_exc)
        cal_msg = "unchanged"
        try:
            cal = getattr(orchestrator, "market_calendar", None)
            if cal is not None and hasattr(cal, "sync_live_holidays"):
                cal_res = cal.sync_live_holidays()
                cal_msg = f"cal_added={cal_res.get('updated', 0)}"
        except Exception:
            pass
        return (
            f"RL & queue maintenance ok (pruned {pruned} old jobs, {cal_msg}, "
            f"logs={hist_pruned['agent_logs_deleted']}, candles={hist_pruned['candles_cache_deleted']}, "
            f"alerts={hist_pruned['alert_history_deleted']})"
        )

    if jtype == JobType.RL_TRAINING:
        from core.rl.trainer import run_cloud_rl_training_cycle
        payload = job.get("payload") or json.loads(job.get("payload_json") or "{}")
        res = run_cloud_rl_training_cycle(
            orchestrator.storage,
            trigger_mode=str(payload.get("trigger_mode") or "SCHEDULED"),
            job_queue_id=int(job["job_id"]) if str(job.get("job_id", "")).isdigit() else None,
            force=bool(payload.get("force", False)),
            min_experiences=int(payload.get("min_experiences") or 12),
            symbol=str(payload.get("symbol") or "RELIANCE"),
        )
        # Daily-learning AI model rides the same after-close slot:
        # ingest today's resolved paper/journal outcomes, then retrain.
        # Failure here must not fail the RL job, so it is isolated.
        try:
            from core.ai_learning import AILearningStore

            ai_store = AILearningStore(orchestrator.storage.conn)
            ai_store.ingest_resolved_history()
            res["ai_learning"] = ai_store.train_daily()
        except Exception as exc:  # noqa: BLE001 - reported, not hidden
            res["ai_learning_error"] = str(exc)
        return json.dumps(res, default=str, separators=(",", ":"))

    if jtype == JobType.DAILY_AI_REPORT:
        from core.daily_report import generate_and_store_daily_report
        payload = job.get("payload") or json.loads(job.get("payload_json") or "{}")
        rep = generate_and_store_daily_report(
            orchestrator.storage,
            orchestrator=orchestrator,
            report_date=payload.get("date"),
            trigger_mode=str(payload.get("trigger_mode") or "SCHEDULED"),
            force=bool(payload.get("force", False)),
        )
        return f"Daily AI Report {rep.get('report_date')} ({rep.get('status')})"

    if jtype == JobType.FORECAST_DATA_VALIDATION:
        sym = str(payload.get("symbol") or orchestrator.active_symbol or "RELIANCE").upper()
        tf = str(payload.get("timeframe") or "15m").lower()
        dq = orchestrator.prediction_service.assess_prediction_data_quality(sym, timeframe=tf, research_mode=False)
        return f"Forecast DQ {sym} ({tf}): {dq.get('data_state')} / {dq.get('validation_status')}"

    if jtype == JobType.FORECAST_GENERATION:
        tf = str(payload.get("timeframe") or "15m").lower()
        syms = [str(payload.get("symbol") or orchestrator.active_symbol or "RELIANCE").upper()]
        for p in (orchestrator.trending_picks or [])[:2]:
            ps = str(p.get("symbol") or "").upper()
            if ps and ps not in syms:
                syms.append(ps)
        done = 0
        for s in syms:
            res = orchestrator.prediction_service.generate_forecast(s, timeframe=tf, research_mode=False, notify_telegram=False)
            if res.get("ok"):
                done += 1
        return f"Forecast generation completed ({done}/{len(syms)} symbols on {tf})"

    if jtype == JobType.FORECAST_OUTCOME_EVALUATION:
        ev = orchestrator.prediction_service.evaluate_pending_forecasts(limit=25)
        return f"Forecast outcomes evaluated={ev.get('evaluated')}, expired={ev.get('expired')}, invalid={ev.get('invalid')}"

    if jtype == JobType.FORECAST_MODEL_MONITORING:
        dr = orchestrator.prediction_service.check_model_drift()
        return f"Forecast drift monitor checked (warnings={len(dr)})"

    raise ValueError(f"Unsupported background job_type '{jtype}'")


def build_system_health(
    storage: AssistantStorage,
    orchestrator: Optional[Any] = None,
    alerts: Optional[Any] = None,
    stale_heartbeat_seconds: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Build honest, multi-component cloud health report.
    Never treats an alive API process as proof that background worker/scheduler/DB are healthy.
    """
    stale_sec = int(stale_heartbeat_seconds if stale_heartbeat_seconds is not None else settings.worker.STALE_HEARTBEAT_SECONDS)
    now_ep = time.time()
    db_health = storage.ping_db()
    heartbeats = storage.get_heartbeats() if db_health["ok"] else {}
    job_stats = JobQueueService(storage).get_job_stats() if db_health["ok"] else {
        "counts": {"PENDING": 0, "RUNNING": 0, "COMPLETED": 0, "DEAD_LETTER": 0},
        "last_completed": {},
        "recent_failures": [],
    }

    def _eval_service(svc: str) -> Dict[str, Any]:
        hb = heartbeats.get(svc)
        if not hb:
            return {
                "service": svc,
                "status": "NOT_STARTED",
                "operational": False,
                "last_heartbeat_ist": None,
                "age_seconds": None,
                "instance_id": None,
                "error": f"No {svc} heartbeat recorded in database",
            }
        age = max(0, int(round(now_ep - float(hb.get("last_heartbeat_epoch") or 0.0))))
        fresh = age <= stale_sec and hb.get("status") != "FAILED"
        return {
            "service": svc,
            "status": "OPERATIONAL" if fresh else ("FAILED" if hb.get("status") == "FAILED" else "STALE"),
            "operational": fresh,
            "last_heartbeat_ist": hb.get("last_heartbeat_ist"),
            "age_seconds": age,
            "instance_id": hb.get("instance_id"),
            "meta": hb.get("meta", {}),
            "error": hb.get("last_error") or (None if fresh else f"Heartbeat stale ({age}s > {stale_sec}s)"),
        }

    worker_st = _eval_service("worker")
    scheduler_st = _eval_service("scheduler")
    rl_worker_st = _eval_service("rl_worker")
    api_st = {
        "service": "api",
        "status": "OPERATIONAL",
        "operational": True,
        "service_role": settings.worker.SERVICE_ROLE,
        "embedded_workers_enabled": settings.worker.ENABLE_EMBEDDED_WORKERS,
    }

    alert_obj = alerts or (getattr(orchestrator, "alerts", None) if orchestrator else None)
    channels = alert_obj.channel_status() if alert_obj else {}

    cal_ms = (
        orchestrator.market_calendar.get_market_status(latest_data_ist=getattr(orchestrator, "scanner_updated_ist", None))
        if orchestrator
        else default_market_calendar.get_market_status()
    )

    df_info = dict(cal_ms.get("data_freshness") or {})
    latest_ts = df_info.get("latest_data_ist")
    la_dq = (getattr(orchestrator, "latest_analysis", None) or {}).get("data_quality") or {}
    freshness_str = la_dq.get("freshness") or (
        "MISSING"
        if not latest_ts
        else ("FRESH" if df_info.get("is_live_market") else "DELAYED")
    )
    market_data_health = {
        **df_info,
        "freshness": freshness_str,
    }

    if not db_health["ok"]:
        overall = "CRITICAL"
    elif worker_st["operational"] and scheduler_st["operational"]:
        overall = "OPERATIONAL"
    else:
        overall = "DEGRADED"

    last_comp = job_stats.get("last_completed") or {}
    return {
        "overall_status": overall,
        "updated_ist": now_ist_str(),
        "api": api_st,
        "database": db_health,
        "worker": worker_st,
        "scheduler": scheduler_st,
        "rl_worker": rl_worker_st,
        "jobs": {
            **job_stats.get("counts", {}),
            "last_scan_ist": last_comp.get(JobType.MARKET_SCAN) or (getattr(orchestrator, "scanner_updated_ist", None) if orchestrator else None),
            "last_news_ist": last_comp.get(JobType.NEWS_REFRESH),
            "last_analysis_ist": last_comp.get(JobType.SYMBOL_ANALYSIS),
            "last_position_monitor_ist": last_comp.get(JobType.POSITION_MONITOR),
            "last_live_validation_ist": last_comp.get(JobType.LIVE_VALIDATION),
            "last_post_market_ist": last_comp.get(JobType.POST_MARKET_EVAL),
            "recent_failures": job_stats.get("recent_failures", []),
        },
        "market_data": market_data_health,
        "channels": channels,
    }


def start_heartbeat_keeper(
    db_target: str,
    service_name: str,
    instance_id: str,
    get_state: Callable[[], Dict[str, Any]],
    stop_event: threading.Event,
    interval_sec: int = 15,
) -> Optional[threading.Thread]:
    """
    Maintain periodic worker heartbeats on an isolated DB connection so legitimate
    multi-step jobs never falsely go STALE, while genuinely hung jobs still expire.
    """
    target = str(db_target or "").strip()
    if not target or target == ":memory:":
        return None
    step = max(2, int(interval_sec or 15))

    def _run():
        from core.system_metrics import get_cloud_resource_metrics

        conn: Optional[DBConnectionCompat] = None
        try:
            while not stop_event.wait(step):
                try:
                    st = get_state() or {}
                    active_started = float(st.get("active_started_ep") or 0.0)
                    active_timeout = int(st.get("active_timeout_sec") or 0)
                    if active_started > 0 and active_timeout > 0 and (time.time() - active_started) > active_timeout:
                        # Do not mask genuinely hung jobs past timeout_seconds
                        continue
                    if conn is None:
                        conn = DBConnectionCompat(target)
                    meta = dict(st.get("meta") or {})
                    meta.setdefault("resources", get_cloud_resource_metrics())
                    conn.execute(
                        """
                        INSERT INTO service_heartbeats
                        (service_name, instance_id, status, pid, last_heartbeat_epoch, last_heartbeat_ist, meta_json, last_error)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(service_name) DO UPDATE SET
                            instance_id = excluded.instance_id,
                            status = excluded.status,
                            pid = excluded.pid,
                            last_heartbeat_epoch = excluded.last_heartbeat_epoch,
                            last_heartbeat_ist = excluded.last_heartbeat_ist,
                            meta_json = excluded.meta_json,
                            last_error = excluded.last_error
                        """,
                        (
                            str(service_name).lower(),
                            str(instance_id),
                            str(st.get("status") or "OPERATIONAL").upper(),
                            int(os.getpid()),
                            time.time(),
                            now_ist_str(),
                            json.dumps(meta),
                            str(st.get("last_error") or ""),
                        ),
                    )
                    conn.commit()
                except Exception:
                    try:
                        if conn is not None:
                            conn.close()
                    except Exception:
                        pass
                    conn = None
        finally:
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass

    th = threading.Thread(target=_run, name=f"hb-{service_name}", daemon=True)
    th.start()
    return th
