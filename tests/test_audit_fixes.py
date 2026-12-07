"""Regression and audit verification tests for DHANVIX Phases 2-9."""

from __future__ import annotations

import datetime
import os
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.base import MarketDataAdapter, NewsFeedAdapter, PublicScraperAdapter
from agents.confluence_agent import ConfluenceAgent
from agents.news_agent import NewsAgent
from agents.pattern_agent import PatternAgent
from agents.planner_agent import PlannerAgent
from agents.risk_agent import RiskAgent, compute_nse_cash_intraday_charges
from agents.smc_agent import SMCAgent
from agents.technical_agent import TechnicalAgent
from core.db_compat import DBConnectionCompat, _translate_sql_to_postgres
from core.instruments import InstrumentIdentity, InstrumentRegistry, SecurityStatus, load_bse_master_rows
from core.paper_trading import PaperTradingEngine
from core.shadow_validation import ShadowValidationEngine
from core.storage import AssistantStorage, IST
from engine.orchestrator import MultiAgentOrchestrator


def _make_ohlcv(bars: int = 80, end_dt: datetime.datetime | None = None, step_min: int = 5, price: float = 1200.0) -> pd.DataFrame:
    dt = end_dt or datetime.datetime(2026, 12, 4, 11, 0, tzinfo=IST)
    idx = [dt - datetime.timedelta(minutes=step_min * (bars - 1 - k)) for k in range(bars)]
    closes = np.linspace(price, price + 15.0, bars)
    return pd.DataFrame(
        {
            "Open": closes - 1.0,
            "High": closes + 2.0,
            "Low": closes - 2.0,
            "Close": closes,
            "Volume": np.full(bars, 150_000.0),
        },
        index=pd.DatetimeIndex(idx),
    )


def test_p3_bse_bundled_fallback_when_cache_and_live_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr("core.instruments.BSE_CACHE_PATH", str(tmp_path / "missing_bse_cache.csv"))
    monkeypatch.setattr(
        "core.instruments.requests.get",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("BSE API blocked in cloud container")),
    )
    rows, meta = load_bse_master_rows(force_refresh=True)
    assert len(rows) > 5000
    assert meta["status"] == "FALLBACK_SNAPSHOT"
    assert meta["source"] == "bse_versioned_fallback_csv"
    by_sym = {r["SYMBOL"]: r for r in rows}
    assert by_sym["RELIANCE"]["INSTRUMENT_ID"] == "500325"
    assert by_sym["TCS"]["INSTRUMENT_ID"] == "532540"


def test_p3_scanner_reserves_bse_slots_and_lookup_supports_bse(tmp_path, monkeypatch):
    st = AssistantStorage(str(tmp_path / "scanner_bse.db"))
    orch = MultiAgentOrchestrator(storage=st)

    reg = InstrumentRegistry()
    nse_syms = []
    for i in range(170):
        s = f"NSESTOCK{i:03d}"
        nse_syms.append(s)
        reg.register(InstrumentIdentity(exchange="NSE", symbol=s, company_name=f"{s} Ltd", status=SecurityStatus.ACTIVE.value))
    reg.register(InstrumentIdentity(exchange="BSE", symbol="RELIANCE", company_name="Reliance BSE", instrument_id="500325", isin="INE002A01018", status=SecurityStatus.ACTIVE.value))
    reg.register(InstrumentIdentity(exchange="BSE", symbol="TCS", company_name="TCS BSE", instrument_id="532540", isin="INE467B01029", status=SecurityStatus.ACTIVE.value))

    monkeypatch.setattr(
        "engine.orchestrator.get_nse_universe",
        lambda: {
            "symbols": nse_syms,
            "eq_set": set(nse_syms),
            "meta_by_sym": {s: {"symbol": s, "name": s, "sector": "Cash EQ", "is_new": False} for s in nse_syms},
            "recent_ipos": [],
            "registry": reg,
            "coverage": reg.coverage_summary(),
        },
    )
    monkeypatch.setattr(orch.market_adapter, "discover_nse_market_symbols", lambda max_per_bucket=70: nse_syms[:170])
    now_dt = datetime.datetime(2026, 12, 4, 11, 0, tzinfo=IST)
    day_df = _make_ohlcv(bars=30, end_dt=now_dt, step_min=1440, price=1500.0)

    captured_keys = []

    def fake_batch(keys, period="1y", default_exchange="NSE"):
        captured_keys.extend(keys)
        return {
            "frames": {k: day_df for k in keys[:5] + [k for k in keys if k.startswith("BSE:")]},
            "qualities": {},
            "failed": {},
            "provider": "yfinance",
            "screener_status": "OK",
        }

    monkeypatch.setattr(orch.market_adapter, "get_batch_daily_frames_with_meta", fake_batch)
    monkeypatch.setattr(orch, "_dispatch_ma_phase_alerts", lambda *a, **kw: 0)

    rows = orch.refresh_cash_scanner(force=True)
    assert any(k == "BSE:RELIANCE" for k in captured_keys)
    assert any(k == "BSE:TCS" for k in captured_keys)
    assert orch.scanner_stats["by_exchange"]["BSE"] == 2
    assert any(r["canonical_key"] == "BSE:RELIANCE" for r in rows)

    # Custom lookup via RELIANCE.BO keeps exchange="BSE" cleanly
    monkeypatch.setattr(
        orch.market_adapter,
        "get_quote",
        lambda sym, exchange=None: {
            "symbol": sym,
            "exchange": exchange or "NSE",
            "ltp": 1410.0,
            "prev_close": 1400.0,
            "pct_change": 0.71,
            "volume_ratio_20d": 1.3,
        },
    )
    monkeypatch.setattr(orch.market_adapter, "get_ohlcv", lambda sym, interval="1d", period="1mo", exchange=None: day_df)
    looked = orch.lookup_stock("RELIANCE.BO")
    assert looked is not None
    assert looked["exchange"] == "BSE"
    assert looked["canonical_key"] == "BSE:RELIANCE"
    st.conn.close()


def test_postgres_sql_dialect_and_indexes_cover_all_work07_tables(tmp_path):
    st = AssistantStorage(str(tmp_path / "idx_check.db"))
    idx_rows = st.conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
    idx_names = {r["name"] for r in idx_rows}
    expected_indexes = {
        "idx_news_items_ts",
        "idx_agent_logs_agent_id",
        "idx_signals_journal_sym_status",
        "idx_alert_history_epoch_dedup",
        "idx_candles_cache_lookup",
        "idx_background_jobs_claim",
        "idx_rl_exp_status_sym",
        "idx_shadow_signals_sym_created",
        "idx_shadow_outcomes_eval",
        "idx_paper_positions_acct_status",
        "idx_paper_events_pos",
        "idx_paper_equity_acct",
    }
    assert expected_indexes.issubset(idx_names)

    # Candles upsert translates cleanly without INSERT OR REPLACE
    df = _make_ohlcv(bars=3)
    st.cache_candles("RELIANCE", "5m", df, exchange="BSE")
    st.cache_candles("RELIANCE", "5m", df, exchange="BSE")
    assert len(st.load_cached_candles("RELIANCE", "5m", exchange="BSE")) == 3

    with pytest.raises(ValueError, match="INSERT OR REPLACE"):
        _translate_sql_to_postgres("INSERT OR REPLACE INTO candles_cache VALUES (?, ?)")

    # Simulated psycopg cursor verifying SERIAL tables get RETURNING id and TEXT-PK tables do NOT
    recorded_sql = []

    class FakePgCursor:
        rowcount = 1

        def __init__(self, returning_id: bool):
            self._ret = returning_id

        def fetchone(self):
            return {"id": 42} if self._ret else None

        def fetchall(self):
            return []

    class FakePgConn:
        def execute(self, sql, params=()):
            recorded_sql.append(sql)
            return FakePgCursor("RETURNING id" in sql)

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    pg = DBConnectionCompat.__new__(DBConnectionCompat)
    pg.target = "postgresql://user:pass@localhost:5432/dhanvix"
    pg.is_postgres = True
    pg.backend_name = "postgresql"
    pg.connect_timeout_sec = 10
    pg._last_cur = None
    pg.conn = FakePgConn()

    cur_serial = pg.execute("INSERT INTO agent_logs (agent_name, confidence, created_ist) VALUES (?, ?, ?)", ("risk", 90, "now"))
    assert cur_serial.lastrowid == 42
    assert recorded_sql[-1].endswith("RETURNING id")

    for text_pk_tbl, col in (
        ("shadow_signals", "signal_id"),
        ("shadow_outcomes", "signal_id"),
        ("paper_accounts", "account_id"),
        ("paper_positions", "position_id"),
        ("paper_position_events", "event_id"),
        ("paper_equity_curve", "point_id"),
    ):
        pg.execute(f"INSERT INTO {text_pk_tbl} ({col}) VALUES (?)", ("id_1",))
        assert "RETURNING id" not in recorded_sql[-1]
        assert "?" not in recorded_sql[-1]
        assert "%s" in recorded_sql[-1]

    # Full schema initialization under simulated psycopg driver (verifying zero AUTOINCREMENT or raw ? leaks)
    schema_sqls = []

    class SchemaFakeCursor:
        rowcount = 1

        def __init__(self, returning_id: bool = False):
            self._ret = returning_id

        def fetchone(self):
            return {"id": 1} if self._ret else None

        def fetchall(self):
            return []

    class SchemaFakeConn:
        def execute(self, sql, params=()):
            schema_sqls.append(sql)
            assert "?" not in sql, f"Untranslated ? placeholder: {sql}"
            assert "AUTOINCREMENT" not in sql.upper(), f"Untranslated AUTOINCREMENT: {sql}"
            assert "INSERT OR " not in sql.upper(), f"Untranslated SQLite INSERT OR: {sql}"
            return SchemaFakeCursor(returning_id=("RETURNING id" in sql))

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    import psycopg
    old_connect = psycopg.connect
    psycopg.connect = lambda *a, **kw: SchemaFakeConn()
    try:
        pg_st = AssistantStorage(db_path="postgresql://u:p@127.0.0.1:5432/dhanvix")
        assert pg_st.conn.is_postgres is True
        assert any("SERIAL PRIMARY KEY" in s for s in schema_sqls)
        assert any("ON CONFLICT DO NOTHING" in s for s in schema_sqls)
        assert sum("CREATE INDEX IF NOT EXISTS" in s for s in schema_sqls) >= 14
        assert any("idx_paper_pos_unique_active" in s for s in schema_sqls)
        pg_st.record_shadow_signal({
            "signal_id": "sig_pg_1",
            "created_ist": "2026-12-07T10:00:00+05:30",
            "exchange": "BSE",
            "symbol": "RELIANCE",
            "timeframe": "5m",
            "strategy_id": "ORB_15M",
            "strategy_version": "1.0.0",
            "market_regime": "TRENDING_UP",
            "session_bucket": "OPENING",
            "decision": "LONG",
            "data_provider": "yfinance",
            "data_freshness": "DELAYED",
        })
        assert "RETURNING id" not in schema_sqls[-1]
        assert "RETURNING id" not in schema_sqls[-2]
    finally:
        psycopg.connect = old_connect
    st.conn.close()


def test_agent_containment_risk_bse_and_main_live_blocked(tmp_path):
    st = AssistantStorage(str(tmp_path / "agents_safe.db"))
    df_5m = _make_ohlcv(bars=60)
    df_15m = _make_ohlcv(bars=60, step_min=15)

    tech = TechnicalAgent(st)
    pat = PatternAgent(market_adapter=None, storage=st)
    smc = SMCAgent(market_adapter=None, storage=st)
    risk = RiskAgent(st)
    news = NewsAgent(rss_adapter=None, scraper_adapter=None, storage=st)

    # Corrupt sub-agent -> Confluence contains exception without crashing
    pat.analyze_df = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Pattern failure"))
    smc.analyze_df = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("SMC failure"))
    news.evaluate_symbol = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("News failure"))

    conf = ConfluenceAgent(news, tech, pat, smc, risk, storage=st)
    res = conf.evaluate("RELIANCE", df_5m, df_15m, enforce_time_rules=False, exchange="BSE")
    assert res.symbol == "RELIANCE"
    assert res.data["exchange"] == "BSE"

    # RiskAgent failure must ALWAYS fail closed (approved=False)
    risk.evaluate_trade = lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Risk DB down"))
    res_veto = conf.evaluate("RELIANCE", df_5m, df_15m, enforce_time_rules=False, exchange="BSE")
    assert res_veto.data["risk_approved"] is False
    assert res_veto.data["signal_active"] is False

    # BSE charge differences verified cleanly
    c_nse = compute_nse_cash_intraday_charges(1000.0, 1010.0, 100, exchange="NSE")
    c_bse = compute_nse_cash_intraday_charges(1000.0, 1010.0, 100, exchange="BSE")
    assert c_bse["exchange_sebi_ipft"] >= c_nse["exchange_sebi_ipft"]

    # main.py --live MUST fail closed when ALLOW_LIVE_ORDERS=false
    root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    proc = subprocess.run(
        [sys.executable, os.path.join(root_dir, "main.py"), "--live"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode != 0
    assert "ALLOW_LIVE_ORDERS=false" in (proc.stderr + proc.stdout)
    st.conn.close()


def test_security_headers_input_validation_and_web_assets(tmp_path):
    import web_server

    st = AssistantStorage(str(tmp_path / "web_sec.db"))
    orig_orch = web_server.ORCH
    orch = MultiAgentOrchestrator(storage=st)
    orch.running = False
    web_server.ORCH = orch
    try:
        client = TestClient(web_server.app)

        h = client.get("/healthz")
        assert h.status_code == 200
        assert h.headers.get("X-Content-Type-Options") == "nosniff"
        assert h.headers.get("X-Frame-Options") == "SAMEORIGIN"
        assert "Referrer-Policy" in h.headers

        bad_sym = client.get("/api/stock?symbol=BAD;DROP")
        assert bad_sym.status_code == 400

        bad_an = client.get("/api/analyze/INVALID$SYM")
        assert bad_an.status_code == 400

        bad_cap = client.post("/api/capital", json={"capital_inr": -500.0, "leverage_x": 1.0})
        assert bad_cap.status_code == 422

        bad_chat = client.post("/api/assistant/chat", json={"question": ""})
        assert bad_chat.status_code == 422

        for route_path in ("/", "/preview.html", "/app.js", "/js/views_plan.js", "/js/views_trade.js", "/styles.css"):
            resp = client.get(route_path)
            assert resp.status_code == 200
            assert "no-store" in (resp.headers.get("Cache-Control") or "")
    finally:
        web_server.ORCH = orig_orch
        st.conn.close()
