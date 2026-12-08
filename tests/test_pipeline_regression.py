import datetime
import numpy as np
import pandas as pd

from adapters.yfinance_adapter import FreshnessStatus, YFinanceMarketAdapter
from core.storage import AssistantStorage
from engine.orchestrator import MultiAgentOrchestrator


def _make_ohlcv_df(rows: int = 220, end_dt: datetime.datetime | None = None) -> pd.DataFrame:
    end_dt = end_dt or datetime.datetime(2026, 12, 8, 15, 25, 0)
    idx = pd.date_range(end=end_dt, periods=rows, freq="5min")
    base = 1280.0 + np.linspace(0.0, 12.0, rows)
    return pd.DataFrame(
        {
            "Open": base - 1.0,
            "High": base + 2.5,
            "Low": base - 2.0,
            "Close": base,
            "Volume": np.full(rows, 150000.0),
        },
        index=idx,
    )


def test_yfinance_adapter_get_historical_data_with_meta(monkeypatch):
    adapter = YFinanceMarketAdapter()
    sample_df = _make_ohlcv_df(30)
    monkeypatch.setattr(
        adapter,
        "get_ohlcv_with_meta",
        lambda *args, **kwargs: {
            "df": sample_df,
            "quality": {"provider": "yfinance", "freshness": FreshnessStatus.FRESH.value},
        },
    )
    res = adapter.get_historical_data_with_meta("RELIANCE", interval="5m", period="5d", exchange="NSE")
    assert res["provider"] == "yfinance"
    assert len(res["df"]) == 30


def test_stale_market_closed_returns_readonly_charts_and_blocks_entries(tmp_path, monkeypatch):
    orch = MultiAgentOrchestrator(storage=AssistantStorage(str(tmp_path / "stale.db")))
    df = _make_ohlcv_df(220)
    monkeypatch.setattr(
        orch.market_adapter,
        "get_ohlcv_with_meta",
        lambda *args, **kwargs: {
            "df": df,
            "quality": {
                "provider": "yfinance",
                "freshness": FreshnessStatus.STALE.value,
                "age_seconds": 7200.0,
                "source_timestamp": "2026-12-08T15:25:00+05:30",
                "validation_status": "OK",
            },
        },
    )
    res = orch.analyze_symbol("RELIANCE", timeframe="5m", enforce_time_rules=True, prefer_cache=False)
    assert "STALE" in (res["error"] or "")
    assert len(res["candles"]) > 0
    assert res["indicators"].get("ltp", 0) > 0
    assert not res["decision"].get("signal_active")
    assert res["decision"]["trade_decision"] == "NO_TRADE"
    assert "STALE_MARKET_DATA" in res["decision"]["veto_reasons"]
    assert "READ-ONLY HISTORICAL SESSION" in res["summary"]
    assert "2026-12-08T15:25:00+05:30" in res["summary"]


def test_missing_data_returns_empty_candles_and_no_signal(tmp_path, monkeypatch):
    orch = MultiAgentOrchestrator(storage=AssistantStorage(str(tmp_path / "missing.db")))
    monkeypatch.setattr(
        orch.market_adapter,
        "get_ohlcv_with_meta",
        lambda *args, **kwargs: {
            "df": pd.DataFrame(),
            "quality": {
                "provider": "yfinance",
                "freshness": FreshnessStatus.MISSING.value,
                "validation_status": "MISSING",
                "error": "No bars returned",
            },
        },
    )
    res = orch.analyze_symbol("RELIANCE", timeframe="5m", enforce_time_rules=True, prefer_cache=False)
    assert res["candles"] == []
    assert not res["decision"].get("signal_active")
    assert res["error"] is not None


def test_run_live_validation_cycle_handles_dict_cash_universe(tmp_path, monkeypatch):
    orch = MultiAgentOrchestrator(storage=AssistantStorage(str(tmp_path / "cycle.db")))
    monkeypatch.setattr(
        orch.market_adapter,
        "get_ohlcv_with_meta",
        lambda *args, **kwargs: {
            "df": _make_ohlcv_df(60),
            "quality": {"provider": "yfinance", "freshness": FreshnessStatus.STALE.value},
            "provider": "yfinance",
        },
    )
    res = orch.run_live_validation_cycle(symbols=None, timeframe="5m", enforce_time_rules=True)
    assert isinstance(res, dict)
    assert res.get("symbols_checked")
