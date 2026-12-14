"""
core/db_compat.py — Lightweight SQLite & PostgreSQL (psycopg v3) compatibility layer
with automatic schema-DDL translation, connection health checks, and reconnect recovery.
Supports local zero-setup SQLite (WAL mode) and free-tier cloud PostgreSQL (e.g. Neon).
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple


def is_postgres_url(target: Optional[str]) -> bool:
    s = str(target or "").strip().lower()
    return s.startswith("postgresql://") or s.startswith("postgres://")


_SERIAL_ID_TABLES = frozenset({
    "agent_logs",
    "planner_watchlist",
    "signals_journal",
    "paper_trades",
    "alert_history",
    "monitored_picks",
    "user_positions",
    "rl_training_jobs",
    "rl_model_artifacts",
    "telegram_messages",
    "ema_crossover_events",
    "broker_audit_logs",
    "forecast_candles",
    "forecast_scenarios",
    "forecast_outcomes",
    "forecast_audit_logs",
})
_INSERT_TABLE_RE = re.compile(r"^\s*INSERT\s+INTO\s+\"?([a-zA-Z_][a-zA-Z0-9_]*)\"?", re.IGNORECASE)


def _translate_sql_to_postgres(sql: str) -> str:
    """Translate compact SQLite SQL idioms into valid PostgreSQL SQL."""
    if re.search(r"INSERT\s+OR\s+REPLACE\s+INTO", sql, flags=re.IGNORECASE):
        raise ValueError("Unsupported SQLite 'INSERT OR REPLACE' syntax for PostgreSQL; use explicit ON CONFLICT DO UPDATE.")
    out = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    out = re.sub(r"\bBLOB\b", "BYTEA", out)
    # Convert INSERT OR IGNORE INTO tbl(...) VALUES (...) -> INSERT INTO tbl(...) VALUES (...) ON CONFLICT DO NOTHING
    if re.search(r"INSERT\s+OR\s+IGNORE\s+INTO", out, flags=re.IGNORECASE):
        out = re.sub(r"INSERT\s+OR\s+IGNORE\s+INTO", "INSERT INTO", out, flags=re.IGNORECASE)
        out = out.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    # Replace unquoted positional ? placeholders and SQLite REAL (float32 in PG) with DOUBLE PRECISION
    parts: List[str] = []
    buf: List[str] = []
    in_sq = False
    for ch in out:
        if ch == "'":
            seg = "".join(buf)
            buf.clear()
            if in_sq:
                parts.append(seg)
            else:
                seg = re.sub(r"\bREAL\b", "DOUBLE PRECISION", seg).replace("?", "%s")
                parts.append(seg)
            in_sq = not in_sq
            parts.append(ch)
        else:
            buf.append(ch)
    if buf:
        seg = "".join(buf)
        parts.append(seg if in_sq else re.sub(r"\bREAL\b", "DOUBLE PRECISION", seg).replace("?", "%s"))
    return "".join(parts)


class _CompatCursor:
    def __init__(self, cur: Any, is_pg: bool = False):
        self._cur = cur
        self._is_pg = is_pg
        self._lastrowid: Optional[int] = None

    @property
    def lastrowid(self) -> Optional[int]:
        if self._is_pg:
            return self._lastrowid
        return getattr(self._cur, "lastrowid", None)

    @property
    def rowcount(self) -> int:
        return int(getattr(self._cur, "rowcount", 0) or 0)

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


class DBConnectionCompat:
    """
    Unified DB wrapper exposing `.execute()`, `.executescript()`, `.commit()`, `.close()`,
    `.ping()`, `.table_columns(name)`, and automatic Postgres connection recovery.
    """

    def __init__(self, target: str, connect_timeout_sec: int = 10):
        self.target = str(target or "").strip()
        self.is_postgres = is_postgres_url(self.target)
        self.backend_name = "postgresql" if self.is_postgres else "sqlite"
        self.connect_timeout_sec = int(connect_timeout_sec)
        self._last_cur: Optional[_CompatCursor] = None
        self.conn = self._open_connection()

    def _open_connection(self):
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            last_exc = None
            for attempt in range(3):
                try:
                    conn = psycopg.connect(
                        self.target,
                        connect_timeout=self.connect_timeout_sec,
                        row_factory=dict_row,
                    )
                    conn.autocommit = False
                    return conn
                except Exception as exc:
                    last_exc = exc
                    if attempt < 2:
                        time.sleep(min(2.0, 0.5 * (attempt + 1)))
            raise last_exc

        os.makedirs(os.path.dirname(os.path.abspath(self.target)), exist_ok=True)
        conn = sqlite3.connect(self.target, check_same_thread=False, timeout=15.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            conn.execute("PRAGMA synchronous=NORMAL;")
        except Exception:
            pass
        return conn

    def _reconnect_if_needed(self):
        if not self.is_postgres:
            return
        try:
            if self.conn and not self.conn.closed:
                self.conn.execute("SELECT 1")
                return
        except Exception:
            pass
        try:
            if self.conn:
                self.conn.close()
        except Exception:
            pass
        self.conn = self._open_connection()

    @property
    def rowcount(self) -> int:
        return self._last_cur.rowcount if self._last_cur is not None else 0

    @property
    def lastrowid(self) -> Optional[int]:
        return self._last_cur.lastrowid if self._last_cur is not None else None

    def cursor(self):
        return self

    def execute(self, sql: str, params: Sequence[Any] = ()) -> _CompatCursor:
        if not self.is_postgres:
            cur = self.conn.execute(sql, tuple(params))
            wrapped = _CompatCursor(cur, is_pg=False)
            self._last_cur = wrapped
            return wrapped

        pg_sql = _translate_sql_to_postgres(sql)
        # Support lastrowid ONLY for genuine SERIAL id tables when not specifying RETURNING / ON CONFLICT
        ins_match = _INSERT_TABLE_RE.match(pg_sql)
        inserted_table = ins_match.group(1).lower() if ins_match else ""
        want_returning_id = (
            bool(inserted_table)
            and inserted_table in _SERIAL_ID_TABLES
            and "RETURNING" not in pg_sql.upper()
            and "ON CONFLICT" not in pg_sql.upper()
        )
        run_sql = pg_sql.rstrip().rstrip(";") + " RETURNING id" if want_returning_id else pg_sql

        for attempt in (0, 1):
            try:
                if params:
                    safe_sql = re.sub(r"%(?![sbt%])", "%%", run_sql)
                    cur = self.conn.execute(safe_sql, tuple(params))
                else:
                    cur = self.conn.execute(run_sql)
                wrapped = _CompatCursor(cur, is_pg=True)
                if want_returning_id:
                    row = cur.fetchone()
                    if row and "id" in row:
                        wrapped._lastrowid = int(row["id"])
                self._last_cur = wrapped
                return wrapped
            except Exception as exc:
                try:
                    self.conn.rollback()
                except Exception:
                    pass
                if attempt == 0 and any(k in str(exc).lower() for k in ("closed", "terminat", "connection", "timeout", "ssl")):
                    self._reconnect_if_needed()
                    continue
                raise

    def executescript(self, script: str):
        if not self.is_postgres:
            return self.conn.executescript(script)
        for stmt in script.split(";"):
            clean = stmt.strip()
            if clean:
                self.execute(clean)

    def table_columns(self, table_name: str) -> set[str]:
        if not self.is_postgres:
            return {r[1] for r in self.conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
        rows = self.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = %s",
            (table_name,),
        ).fetchall()
        return {r["column_name"] for r in rows}

    def ping(self) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            self.execute("SELECT 1").fetchone()
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": True,
                "backend": self.backend_name,
                "status": "CONNECTED",
                "latency_ms": latency_ms,
                "error": None,
            }
        except Exception as exc:
            return {
                "ok": False,
                "backend": self.backend_name,
                "status": "FAILED",
                "latency_ms": None,
                "error": str(exc),
            }

    def commit(self):
        return self.conn.commit()

    def rollback(self):
        return self.conn.rollback()

    def close(self):
        return self.conn.close()
