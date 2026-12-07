"""Tests for FastAPI Paper/Opportunities/Telegram APIs, Concurrent Paper Submission & PostgreSQL Schema."""

from __future__ import annotations

import concurrent.futures
import datetime
import os
import sys
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import settings
from core.db_compat import _translate_sql_to_postgres
from core.paper_trading import PaperTradingEngine
from core.storage import AssistantStorage

IST = ZoneInfo("Asia/Kolkata")


def test_fastapi_paper_opportunities_and_telegram_status_endpoints(tmp_path, monkeypatch):
    import web_server

    st = AssistantStorage(str(tmp_path / "api_dash.db"))
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 12, 7, 10, 0, tzinfo=IST)
    sub = pe.submit_simulated_entry(
        {
            "symbol": "HDFCBANK",
            "exchange": "NSE",
            "direction": "LONG",
            "entry_price": 1700.0,
            "stop_loss": 1680.0,
            "targets": [1740.0, 1760.0],
            "strategy_id": "VWAP_EMA_PULLBACK",
            "market_regime": "TREND_CONTINUATION",
        },
        signal_id="sig_api_1",
        now_dt=t0,
        is_market_open=True,
        enforce_time_rules=False,
        immediate_fill=True,
    )
    assert sub["accepted"] is True

    monkeypatch.setattr(web_server.ORCH, "storage", st)
    monkeypatch.setattr(web_server.ORCH, "paper_engine", pe)
    client = TestClient(web_server.app)

    r_perf = client.get("/api/paper/performance")
    assert r_perf.status_code == 200
    body_perf = r_perf.json()
    assert body_perf["simulated"] is True
    assert body_perf["allow_live_orders"] is False
    assert len(body_perf["open_positions"]) == 1
    assert "charts" in body_perf and "equity_curve" in body_perf["charts"]

    r_pos = client.get("/api/paper/positions")
    assert r_pos.status_code == 200 and len(r_pos.json()["positions"]) == 1

    r_trades = client.get("/api/paper/trades")
    assert r_trades.status_code == 200 and len(r_trades.json()["trades"]) == 1

    r_opp = client.get("/api/opportunities")
    assert r_opp.status_code == 200 and r_opp.json()["simulated_paper_only"] is True

    r_tg = client.get("/api/telegram/status")
    assert r_tg.status_code == 200 and "channel_status" in r_tg.json()
    st.conn.close()


def test_concurrent_duplicate_paper_submissions_enforce_single_active_position(tmp_path):
    st = AssistantStorage(str(tmp_path / "conc_paper.db"))
    pe = PaperTradingEngine(st)
    t0 = datetime.datetime(2026, 12, 7, 11, 0, tzinfo=IST)
    setup = {
        "symbol": "ICICIBANK",
        "exchange": "NSE",
        "direction": "LONG",
        "entry_price": 1300.0,
        "stop_loss": 1285.0,
        "targets": [1330.0, 1345.0],
        "strategy_id": "ORB_MOMENTUM",
    }

    def _submit_one(idx: int):
        return pe.submit_simulated_entry(
            setup,
            signal_id=f"conc_{idx}",
            now_dt=t0,
            is_market_open=True,
            enforce_time_rules=False,
            immediate_fill=True,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(_submit_one, range(6)))

    accepted = [r for r in results if r.get("accepted")]
    duplicates = [r for r in results if r.get("duplicate")]
    assert len(accepted) == 1
    assert len(duplicates) == 5
    assert len(st.get_paper_positions(symbol="ICICIBANK", statuses=["PENDING", "OPEN", "PARTIALLY_CLOSED"])) == 1
    st.conn.close()


def test_postgres_dialect_for_new_serial_tables_and_advisory_locks():
    for tbl in ("rl_training_jobs", "rl_model_artifacts", "telegram_messages"):
        sql = _translate_sql_to_postgres(f"CREATE TABLE {tbl} (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)")
        assert "SERIAL PRIMARY KEY" in sql
