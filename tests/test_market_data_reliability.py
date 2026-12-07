"""
tests/test_market_data_reliability.py — Focused deterministic tests for WORK 03
(NSE/BSE instrument identity separation, provider resilience, freshness guards,
fallback compatibility, scanner coverage accounting, and stale-strategy blocking).
"""

import datetime
import os
import sys

import pandas as pd
import pytest
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.base import MarketDataAdapter
from adapters.yfinance_adapter import YFinanceMarketAdapter
from core.instruments import (
    InstrumentIdentity,
    InstrumentRegistry,
    SecurityStatus,
    build_instrument_registry,
)
from core.market_data import (
    FreshnessStatus,
    ValidationStatus,
    assess_dataframe_quality,
    is_fallback_compatible,
)
from core.storage import AssistantStorage, IST
from engine.orchestrator import MultiAgentOrchestrator


def _ohlcv_df(end_dt: datetime.datetime, bars: int = 40, step_min: int = 5, price: float = 500.0) -> pd.DataFrame:
    idx = [end_dt - datetime.timedelta(minutes=step_min * (bars - 1 - k)) for k in range(bars)]
    rows = [
        {"Open": price - 1.0, "High": price + 2.0, "Low": price - 2.0, "Close": price, "Volume": 120_000.0}
        for _ in range(bars)
    ]
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


class FakeCompatibleFallback(MarketDataAdapter):
    provider_name = "mock_compatible_fallback"

    def __init__(self, df: pd.DataFrame):
        self.df = df

    def get_ohlcv(self, symbol: str, interval: str = "5m", period: str = "5d") -> pd.DataFrame:
        return self.df.copy()

    def get_quote(self, symbol: str):
        return {"symbol": symbol, "ltp": 500.0}

    def get_global_cues(self):
        return {}


def test_1_2_3_nse_bse_separation_invalid_mapping_and_duplicates(tmp_path):
    reg = build_instrument_registry(
        nse_rows=[
            {"SYMBOL": "TCS", "NAME OF COMPANY": "Tata Consultancy Services Limited", "SERIES": "EQ", "ISIN NUMBER": "INE467B01029"},
            {"SYMBOL": "SUSPCO", "NAME OF COMPANY": "Suspended Co", "SERIES": "EQ", "STATUS": "SUSPENDED"},
        ],
        bse_rows=[
            {"SYMBOL": "532540", "INSTRUMENT_ID": "532540", "ISIN": "INE467B01029", "COMPANY_NAME": "TCS Ltd BSE", "STATUS": "ACTIVE", "SEGMENT": "EQ"},
            {"SYMBOL": "BSEONLY", "INSTRUMENT_ID": "599999", "COMPANY_NAME": "BSE Exclusive Ltd", "STATUS": "ACTIVE", "SEGMENT": "EQ"},
            {"SYMBOL": "BSEONLY", "INSTRUMENT_ID": "599999", "COMPANY_NAME": "Duplicate BSE Entry", "STATUS": "ACTIVE", "SEGMENT": "EQ"},
        ],
    )

    # 1. Separate NSE vs BSE records & provider tickers preserved cleanly
    nse_tcs = reg.resolve("TCS", exchange="NSE")
    bse_tcs = reg.resolve("532540", exchange="BSE")
    assert nse_tcs["ok"] is True and nse_tcs["instrument"].provider_symbols["yfinance"] == "TCS.NS"
    assert bse_tcs["ok"] is True and bse_tcs["instrument"].provider_symbols["yfinance"] == "532540.BO"

    # Cross-exchange lookup succeeds ONLY via verified matching ISIN
    eq_bse = reg.get_equivalent_listing("NSE", "TCS", "BSE")
    assert eq_bse is not None and eq_bse.canonical_key == "BSE:532540"

    # 2. Never silently map BSE symbol to NSE or vice versa, and block suspended instruments
    bad_map = reg.resolve("BSEONLY", exchange="NSE")
    assert bad_map["ok"] is False and bad_map["instrument"] is None
    mismatch = reg.resolve("TCS.BO", exchange="NSE")
    assert mismatch["ok"] is False and "mismatch" in mismatch["error"].lower()
    susp = reg.resolve("SUSPCO", exchange="NSE")
    assert susp["ok"] is False and "SUSPENDED" in susp["error"]

    # 3. Duplicates rejected accurately
    assert reg.duplicates_rejected >= 1

    # Separate SQLite candle cache namespaces for NSE vs BSE same symbol string
    storage = AssistantStorage(str(tmp_path / "cache_sep.db"))
    now_dt = datetime.datetime(2026, 12, 4, 11, 0, tzinfo=IST)
    df_nse = _ohlcv_df(now_dt, bars=5, price=1500.0)
    df_bse = _ohlcv_df(now_dt, bars=5, price=1505.0)
    storage.cache_candles("RELIANCE", "5m", df_nse, exchange="NSE")
    storage.cache_candles("RELIANCE", "5m", df_bse, exchange="BSE")
    assert float(storage.load_cached_candles("RELIANCE", "5m", exchange="NSE")["Close"].iloc[-1]) == 1500.0
    assert float(storage.load_cached_candles("RELIANCE", "5m", exchange="BSE")["Close"].iloc[-1]) == 1505.0


def test_4_5_6_provider_timeout_http_error_and_missing_data(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "prov.db"))
    now_dt = datetime.datetime(2026, 12, 4, 11, 0, tzinfo=IST)
    sample_df = _ohlcv_df(now_dt, bars=20, price=250.0)

    calls = {"n": 0}

    def flaky_download(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise requests.exceptions.Timeout("Read timed out")
        return sample_df.copy()

    monkeypatch.setattr("adapters.yfinance_adapter.yf.download", flaky_download)
    adapter = YFinanceMarketAdapter(storage=storage, max_retries=2, backoff_base=0.0, clock=lambda: now_dt)
    res_retry = adapter.get_ohlcv_with_meta("TCS", interval="5m", period="5d", exchange="NSE", is_market_open=True)
    assert calls["n"] == 2
    assert res_retry["quality"]["validation_status"] == ValidationStatus.OK.value
    assert not res_retry["df"].empty

    # 5. Yahoo screener HTTP 401 -> enters 15m cooldown rather than repeatedly hammering Yahoo
    screener_calls = {"n": 0}

    def fail_401_screen(*args, **kwargs):
        screener_calls["n"] += 1
        raise RuntimeError("HTTP 401 Unauthorized: Invalid Crumb")

    monkeypatch.setattr("adapters.yfinance_adapter.yf.screen", fail_401_screen)
    first_scan = adapter.discover_nse_market_symbols()
    second_scan = adapter.discover_nse_market_symbols()
    assert first_scan == [] and second_scan == []
    assert adapter.screener_status == "DISABLED_401_COOLDOWN"
    assert screener_calls["n"] == 3  # Only first call hit the 3 buckets; second skipped cleanly via cooldown

    # 6. Complete provider HTTP error -> MISSING status and None prices (never fabricated 0.0!)
    monkeypatch.setattr("adapters.yfinance_adapter.yf.download", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("HTTP 429 Too Many Requests")))
    monkeypatch.setattr(adapter, "_fetch_yahoo_chart_http", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("HTTP 429")))
    q_miss = adapter.get_quote("INFY", exchange="NSE")
    assert q_miss["status"] == "MISSING"
    assert q_miss["ltp"] is None
    assert q_miss["freshness"] == FreshnessStatus.MISSING.value

    cues_miss = adapter.get_global_cues()
    assert cues_miss["NIFTY_50"]["status"] == "MISSING"
    assert cues_miss["NIFTY_50"]["value"] is None


def test_7_8_9_freshness_invalid_candles_and_timeframe_integrity(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "fresh.db"))
    now_dt = datetime.datetime(2026, 12, 4, 11, 0, tzinfo=IST)

    # 7. Fresh vs Delayed vs Stale classification & blocking silent old cache substitution
    df_fresh = _ohlcv_df(now_dt - datetime.timedelta(minutes=3), bars=20)
    df_delayed = _ohlcv_df(now_dt - datetime.timedelta(minutes=20), bars=20)
    df_stale = _ohlcv_df(now_dt - datetime.timedelta(hours=3), bars=20)

    q_fresh = assess_dataframe_quality(df_fresh, "TCS", "NSE", "5m", now_dt=now_dt, is_market_open=True)
    q_delay = assess_dataframe_quality(df_delayed, "TCS", "NSE", "5m", now_dt=now_dt, is_market_open=True)
    q_stale = assess_dataframe_quality(df_stale, "TCS", "NSE", "5m", now_dt=now_dt, is_market_open=True)
    assert q_fresh.freshness == FreshnessStatus.FRESH.value and q_fresh.is_usable_for_strategy is True
    assert q_delay.freshness == FreshnessStatus.DELAYED.value and q_delay.is_usable_for_strategy is True
    assert q_stale.freshness == FreshnessStatus.STALE.value and q_stale.is_usable_for_strategy is False

    # Closed market marks recent bars at best DELAYED, never real-time FRESH
    q_closed = assess_dataframe_quality(df_fresh, "TCS", "NSE", "5m", now_dt=now_dt, is_market_open=False)
    assert q_closed.freshness == FreshnessStatus.DELAYED.value and q_closed.is_realtime is False

    # Pre-seed stale SQLite cache; when live fetch fails and allow_stale_cache=False, adapter returns MISSING (NOT stale cache!)
    storage.cache_candles("TCS", "5m", df_stale, exchange="NSE")
    adapter = YFinanceMarketAdapter(storage=storage, max_retries=0, clock=lambda: now_dt)
    monkeypatch.setattr("adapters.yfinance_adapter.yf.download", lambda *a, **kw: pd.DataFrame())
    monkeypatch.setattr(adapter, "_fetch_yahoo_chart_http", lambda *a, **kw: pd.DataFrame())

    no_silent_stale = adapter.get_ohlcv_with_meta("TCS", interval="5m", period="5d", exchange="NSE", allow_stale_cache=False)
    assert no_silent_stale["df"].empty and no_silent_stale["quality"]["freshness"] == FreshnessStatus.MISSING.value

    explicit_stale = adapter.get_ohlcv_with_meta("TCS", interval="5m", period="5d", exchange="NSE", allow_stale_cache=True)
    assert not explicit_stale["df"].empty
    assert explicit_stale["quality"]["provider"] == "sqlite_cache"
    assert explicit_stale["quality"]["freshness"] == FreshnessStatus.STALE.value

    # 8. Invalid candle rejection (High < Low / negative Close)
    df_bad = df_fresh.copy()
    df_bad.iloc[0, df_bad.columns.get_loc("Low")] = 600.0  # High(502) < Low(600)
    q_bad = assess_dataframe_quality(df_bad, "TCS", "NSE", "5m", now_dt=now_dt)
    assert q_bad.freshness == FreshnessStatus.INVALID.value
    assert q_bad.validation_status == ValidationStatus.INVALID_OHLC.value
    assert q_bad.is_usable_for_strategy is False

    # 9. Historical timeframe integrity on adapter for BSE & NSE
    monkeypatch.setattr(adapter, "get_ohlcv", lambda *a, **kw: df_stale if kw.get("interval") == "5m" else _ohlcv_df(now_dt, bars=30, step_min=60))
    hist_bse, desc_bse = adapter.get_long_history_for_backtest("532540", interval="5m", exchange="BSE")
    assert desc_bse.startswith("BSE 5m")
    assert len(hist_bse) == len(df_stale)


def test_ohlcv_quality_rejects_impossible_candles_and_nonfinite_values():
    now_dt = datetime.datetime(2026, 12, 4, 11, 0, tzinfo=IST)
    base = _ohlcv_df(now_dt, bars=5)

    # High must contain both Open and Close.
    bad_high = base.copy()
    bad_high.iloc[-1, bad_high.columns.get_loc("High")] = 499.5
    q_high = assess_dataframe_quality(bad_high, "TCS", "NSE", "5m", now_dt=now_dt)
    assert q_high.freshness == FreshnessStatus.INVALID.value
    assert q_high.validation_status == ValidationStatus.INVALID_OHLC.value

    # Low must contain both Open and Close.
    bad_low = base.copy()
    bad_low.iloc[-1, bad_low.columns.get_loc("Low")] = 501.0
    q_low = assess_dataframe_quality(bad_low, "TCS", "NSE", "5m", now_dt=now_dt)
    assert q_low.freshness == FreshnessStatus.INVALID.value

    # Negative volume and infinite price values are invalid.
    bad_volume = base.copy()
    bad_volume.iloc[-1, bad_volume.columns.get_loc("Volume")] = -1
    assert assess_dataframe_quality(bad_volume, "TCS", "NSE", "5m", now_dt=now_dt).freshness == FreshnessStatus.INVALID.value

    bad_inf = base.copy()
    bad_inf.iloc[-1, bad_inf.columns.get_loc("Close")] = float("inf")
    assert assess_dataframe_quality(bad_inf, "TCS", "NSE", "5m", now_dt=now_dt).freshness == FreshnessStatus.INVALID.value


def test_10_fallback_provider_compatibility(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "fb.db"))
    now_dt = datetime.datetime(2026, 12, 4, 11, 0, tzinfo=IST)
    fb_df = _ohlcv_df(now_dt - datetime.timedelta(minutes=2), bars=25, price=800.0)
    fb_adapter = FakeCompatibleFallback(fb_df)

    adapter = YFinanceMarketAdapter(
        storage=storage,
        fallback_adapter=fb_adapter,
        max_retries=0,
        clock=lambda: now_dt,
    )
    monkeypatch.setattr("adapters.yfinance_adapter.yf.download", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Primary unavailable")))

    res = adapter.get_ohlcv_with_meta("INFY", interval="5m", period="5d", exchange="NSE", is_market_open=True)
    assert not res["df"].empty
    assert res["quality"]["provider"] == "mock_compatible_fallback"
    assert res["quality"]["freshness"] == FreshnessStatus.FRESH.value

    # Incompatible fallback (wrong exchange / wrong timeframe) MUST be rejected
    bad_fb_q = assess_dataframe_quality(fb_df, "INFY", exchange="NSE", timeframe="1h", provider="mock")
    assert is_fallback_compatible("BSE", "INFY", "5m", bad_fb_q) is False
    assert is_fallback_compatible("NSE", "INFY", "15m", bad_fb_q) is False


def test_11_scanner_partial_coverage_and_12_block_stale_strategy(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "orch_data.db"))
    now_dt = datetime.datetime(2026, 12, 4, 11, 0, tzinfo=IST)
    orch = MultiAgentOrchestrator(storage=storage)

    # 11. Mock unified registry with NSE + BSE items (3 active + 1 suspended) and partial batch failure
    reg = InstrumentRegistry()
    reg.register(InstrumentIdentity(exchange="NSE", symbol="RELIANCE", company_name="Reliance Industries", sector="Energy", isin="INE002A01018", status=SecurityStatus.ACTIVE.value))
    reg.register(InstrumentIdentity(exchange="NSE", symbol="TCS", company_name="TCS Ltd", sector="IT", isin="INE467B01029", status=SecurityStatus.ACTIVE.value))
    reg.register(InstrumentIdentity(exchange="BSE", symbol="500325", company_name="Reliance BSE", instrument_id="500325", sector="Energy", isin="INE002A01018", status=SecurityStatus.ACTIVE.value))
    reg.register(InstrumentIdentity(exchange="NSE", symbol="INACTIVE1", company_name="Suspended Ltd", status=SecurityStatus.SUSPENDED.value))
    monkeypatch.setattr("engine.orchestrator.get_nse_universe", lambda: {
        "symbols": ["RELIANCE", "TCS", "INACTIVE1"],
        "eq_set": {"RELIANCE", "TCS"},
        "meta_by_sym": {
            "RELIANCE": {"symbol": "RELIANCE", "name": "Reliance", "sector": "Energy", "is_new": False},
            "TCS": {"symbol": "TCS", "name": "TCS", "sector": "IT", "is_new": False},
        },
        "recent_ipos": [],
        "registry": reg,
        "coverage": reg.coverage_summary(),
    })

    day_df = _ohlcv_df(now_dt, bars=30, step_min=1440, price=1300.0)
    monkeypatch.setattr(
        orch.market_adapter,
        "get_batch_daily_frames_with_meta",
        lambda keys, period="1y", default_exchange="NSE": {
            "frames": {"NSE:RELIANCE": day_df, "BSE:500325": day_df},
            "qualities": {},
            "failed": {"NSE:TCS": "HTTP 429"},
            "provider": "yfinance",
            "screener_status": "DISABLED_401_COOLDOWN",
        },
    )
    monkeypatch.setattr(orch.market_adapter, "discover_nse_market_symbols", lambda max_per_bucket=70: [])
    monkeypatch.setattr(orch, "_dispatch_ma_phase_alerts", lambda *a, **kw: 0)

    stocks = orch.refresh_cash_scanner(force=True)
    assert len(stocks) == 2
    keys_returned = {s["canonical_key"] for s in stocks}
    assert keys_returned == {"NSE:RELIANCE", "BSE:500325"}
    assert orch.scanner_stats["instruments_available"] == 4
    assert orch.scanner_stats["eligible"] == 3
    assert orch.scanner_stats["attempted"] == 3
    assert orch.scanner_stats["failed"] == 1
    assert orch.scanner_stats["skipped"] == 1  # INACTIVE1 suspended
    assert orch.scanner_stats["scan_mode"] == "PARTIAL_ROTATING"
    assert orch.scanner_stats["by_exchange"]["BSE"] == 1
    assert orch.scanner_stats["screener_status"] == "DISABLED_401_COOLDOWN"

    # 12. Prevent STALE candle data from entering confluence strategy evaluation
    stale_5m = _ohlcv_df(now_dt - datetime.timedelta(hours=5), bars=50, step_min=5, price=1300.0)
    stale_quality = assess_dataframe_quality(stale_5m, "RELIANCE", "NSE", "5m", now_dt=now_dt, is_market_open=True).to_dict()
    assert stale_quality["freshness"] == FreshnessStatus.STALE.value

    monkeypatch.setattr(
        orch.market_adapter,
        "get_ohlcv_with_meta",
        lambda sym, interval="5m", period="5d", exchange="NSE", **kw: {"df": stale_5m, "quality": stale_quality},
    )
    conf_called = {"called": False}
    monkeypatch.setattr(
        orch.confluence_agent,
        "evaluate",
        lambda *a, **kw: conf_called.__setitem__("called", True),
    )

    out = orch.analyze_symbol("RELIANCE", timeframe="5m", enforce_time_rules=False, set_active=False, block_stale_data=True)
    assert conf_called["called"] is False
    assert out["data_quality"]["freshness"] == FreshnessStatus.STALE.value
    assert "STALE" in (out["error"] or "")
    assert "STALE_MARKET_DATA" in (out["decision"].get("veto_reasons") or [])
