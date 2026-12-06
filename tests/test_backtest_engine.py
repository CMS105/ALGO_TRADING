"""
tests/test_backtest_engine.py — Focused deterministic verification of WORK 02
(timeframe validation, chronological metrics, configurable Indian costs, look-ahead prevention,
and portfolio vs individual-symbol aggregation).
"""

import datetime
import os
import sys

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.base import MarketDataAdapter
from adapters.yfinance_adapter import YFinanceMarketAdapter
from agents.backtest_agent import BacktestAgent
from core.backtesting import (
    IndiaEquityCostConfig,
    build_portfolio_summary,
    calculate_trade_costs,
    compute_performance_metrics,
    validate_ohlcv_sequence,
)
from core.storage import AssistantStorage, IST


def _build_5m_df(
    bars: int = 80,
    start: str = "2026-11-16 09:15",
    base_price: float = 100.0,
    step_sec: int = 300,
    drift: float = 0.0,
) -> pd.DataFrame:
    ts0 = pd.Timestamp(start, tz=IST)
    idx = []
    cur = ts0
    for _ in range(bars):
        if step_sec < 86400 and (cur.hour > 15 or (cur.hour == 15 and cur.minute >= 30)):
            cur = (cur + pd.Timedelta(days=1)).replace(hour=9, minute=15, second=0)
        idx.append(cur)
        cur = cur + pd.Timedelta(seconds=step_sec)

    rows = []
    px = float(base_price)
    for k in range(bars):
        op = px
        cl = px + drift
        hi = max(op, cl) + 0.4
        lo = min(op, cl) - 0.4
        rows.append({"Open": op, "High": hi, "Low": lo, "Close": cl, "Volume": 100_000.0})
        px = cl
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


class DummyAdapter(MarketDataAdapter):
    def __init__(self, frames_by_symbol=None):
        self.frames = frames_by_symbol or {}

    def get_ohlcv(self, symbol: str, interval: str = "5m", period: str = "5d") -> pd.DataFrame:
        return self.frames.get((symbol, interval), pd.DataFrame())

    def get_long_history_for_backtest(self, symbol: str, days: int = 240, interval: str = "5m"):
        df = self.frames.get((symbol, interval), pd.DataFrame())
        return df, f"{interval} ({len(df)} bars)"

    def get_quote(self, symbol: str):
        return {"symbol": symbol, "ltp": 100.0}

    def get_global_cues(self):
        return {}


def test_1_mixed_5m_and_1h_rejection_and_adapter_separation(tmp_path):
    # Mix 25 bars of 1h candles followed by 45 bars of 5m candles -> MUST reject cleanly
    df_1h = _build_5m_df(bars=25, start="2026-11-10 09:15", step_sec=3600)
    df_5m = _build_5m_df(bars=45, start="2026-11-18 09:15", step_sec=300)
    df_mixed = pd.concat([df_1h, df_5m])

    rep = validate_ohlcv_sequence(df_mixed, min_bars=60)
    assert rep.valid is False
    assert rep.status == "INVALID_MIXED_TIMEFRAME"
    assert rep.mixed_timeframe_detected is True

    bt = BacktestAgent(DummyAdapter())
    res = bt.backtest_strategy_on_df("ORB_MOMENTUM", df_mixed, symbol="RELIANCE")
    assert res["data_valid"] is False
    assert res["data_status"] == "INVALID_MIXED_TIMEFRAME"
    assert res["trades"] == 0
    assert res["enabled"] is True  # Never penalize strategy because data feed was invalid

    # YFinanceMarketAdapter must NEVER splice 1h history onto 5m series or silently substitute 1h
    storage = AssistantStorage(str(tmp_path / "yf_no_mix.db"))
    adapter = YFinanceMarketAdapter(storage=storage)
    only_5m = _build_5m_df(bars=70, start="2026-11-18 09:15", step_sec=300)
    only_1h = _build_5m_df(bars=200, start="2026-08-01 09:15", step_sec=3600)

    def fake_get_ohlcv(sym, interval="5m", period="5d"):
        if interval == "5m":
            return only_5m
        if interval == "1h":
            return only_1h
        return pd.DataFrame()

    adapter.get_ohlcv = fake_get_ohlcv  # type: ignore[method-assign]
    out_5m, desc_5m = adapter.get_long_history_for_backtest("RELIANCE", days=240, interval="5m")
    assert len(out_5m) == len(only_5m)
    assert "Hybrid" not in desc_5m and "1h" not in desc_5m
    assert validate_ohlcv_sequence(out_5m, expected_timeframe="5m", min_bars=60).valid is True

    # If 5m is empty, must NOT silently substitute 1h
    adapter.get_ohlcv = lambda sym, interval="5m", period="5d": only_1h if interval == "1h" else pd.DataFrame()  # type: ignore[method-assign]
    empty_5m, desc_empty = adapter.get_long_history_for_backtest("RELIANCE", days=240, interval="5m")
    assert empty_5m.empty and "insufficient" in desc_empty.lower()


def test_2_chronological_ordering_and_3_duplicate_timestamps():
    df_ok = _build_5m_df(bars=70)

    # Unsorted / out-of-order timestamps -> rejected cleanly
    df_unsorted = df_ok.iloc[list(reversed(range(len(df_ok))))].copy()
    rep_order = validate_ohlcv_sequence(df_unsorted, min_bars=60)
    assert rep_order.valid is False
    assert rep_order.chronological_ok is False
    assert rep_order.status == "INVALID_DATA"

    # Duplicate timestamps -> rejected cleanly
    df_dup = pd.concat([df_ok.iloc[:30], df_ok.iloc[29:30], df_ok.iloc[30:]])
    rep_dup = validate_ohlcv_sequence(df_dup, min_bars=60)
    assert rep_dup.valid is False
    assert rep_dup.duplicate_timestamps == 1
    assert rep_dup.status == "INVALID_DATA"


def test_4_insufficient_historical_data():
    df_short = _build_5m_df(bars=25)
    bt = BacktestAgent(DummyAdapter())
    res = bt.backtest_strategy_on_df("ORB_MOMENTUM", df_short, symbol="TCS", min_bars=60)
    assert res["data_valid"] is False
    assert res["data_status"] == "INSUFFICIENT_DATA"
    assert res["trades"] == 0
    assert "Insufficient" in res["data_limitations"][0]


def test_5_timestamp_based_holding_period_and_gap_detection():
    # Create homogeneous 5m dataset WITH one missing bar gap (09:20 -> 09:30 missing 09:25)
    df = _build_5m_df(bars=75, start="2026-11-18 09:15", base_price=100.0)
    # Remove single bar at index 38 to simulate missing intrabar 5m candle (creates a 10m delta)
    drop_ts = df.index[38]
    df_gapped = df.drop(drop_ts).copy()

    # Construct clear ORB_MOMENTUM breakout on bar 35 -> enters at Open[36] (09:15 + 36*5m = 12:15)
    # Remove bar 38 -> gap between index 37 and 38; time exit after 20 min uses ACTUAL timestamp diff!
    df_gapped.iloc[35, df_gapped.columns.get_loc("High")] = 104.0
    df_gapped.iloc[35, df_gapped.columns.get_loc("Close")] = 103.5
    df_gapped.iloc[35, df_gapped.columns.get_loc("Volume")] = 350_000.0
    for k in range(36, 48):
        df_gapped.iloc[k, df_gapped.columns.get_loc("Open")] = 103.6
        df_gapped.iloc[k, df_gapped.columns.get_loc("High")] = 104.2
        df_gapped.iloc[k, df_gapped.columns.get_loc("Low")] = 103.1
        df_gapped.iloc[k, df_gapped.columns.get_loc("Close")] = 103.7

    rep = validate_ohlcv_sequence(df_gapped, expected_timeframe="5m", min_bars=60)
    assert rep.valid is True
    assert rep.missing_timestamp_gaps == 1
    assert rep.missing_bars_estimated == 1

    bt = BacktestAgent(DummyAdapter(), cost_config=IndiaEquityCostConfig(slippage_bps_per_side=0.0))
    res = bt.backtest_strategy_on_df(
        "ORB_MOMENTUM",
        df_gapped,
        symbol="INFY",
        expected_timeframe="5m",
        min_bars=60,
        max_holding_minutes=20,
    )
    assert res["trades"] >= 1
    t0 = res["trades_detail"][0]
    expected_hold = (pd.Timestamp(t0["exit_time"]) - pd.Timestamp(t0["entry_time"])).total_seconds() / 60.0
    assert t0["holding_minutes"] == pytest.approx(expected_hold, abs=0.01)
    assert t0["holding_minutes"] >= 20.0


def test_6_7_8_9_10_11_exact_deterministic_metrics_and_zero_trades():
    # Known deterministic chronological trades on 100,000 INR capital:
    # Trade 1: +2000 net (+2100 gross, 100 cost, +2.0R) -> eq = 102,000 (peak 102,000)
    # Trade 2: -4080 net (-4000 gross,  80 cost, -4.08R? arbitrary R=-2.04) -> eq = 97,920 (dd = 4080 / 102000 = 4.0%)
    # Trade 3: +3080 net (+3180 gross, 100 cost, +3.08R) -> eq = 101,000 (dd recovered)
    # Expected:
    # - trades=3, wins=2, losses=1, win_rate_pct=66.67%
    # - gross_pnl = 2100 - 4000 + 3180 = +1280 -> gross_return_pct = +1.28%
    # - net_pnl = 2000 - 4080 + 3080 = +1000 -> net_return_pct = +1.00%
    # - profit_factor = (2000 + 3080) / 4080 = 5080 / 4080 = 1.245098 -> 1.25
    # - expectancy_inr = 1000 / 3 = 333.33
    # - avg_win_inr = 2540.0, avg_loss_inr = -4080.0
    # - max_drawdown_inr = 4080.0, max_drawdown_pct = 4.0
    trades = [
        {
            "symbol": "TCS", "entry_time": "2026-11-18T09:20:00+05:30", "exit_time": "2026-11-18T09:40:00+05:30",
            "gross_pnl_inr": 2100.0, "net_pnl_inr": 2000.0, "gross_r": 2.1, "net_r": 2.0, "planned_rr": 2.0,
            "slippage_inr": 60.0, "statutory_and_brokerage_inr": 40.0, "holding_minutes": 20.0,
        },
        {
            "symbol": "TCS", "entry_time": "2026-11-18T10:00:00+05:30", "exit_time": "2026-11-18T10:25:00+05:30",
            "gross_pnl_inr": -4000.0, "net_pnl_inr": -4080.0, "gross_r": -2.0, "net_r": -2.04, "planned_rr": 2.0,
            "slippage_inr": 50.0, "statutory_and_brokerage_inr": 30.0, "holding_minutes": 25.0,
        },
        {
            "symbol": "TCS", "entry_time": "2026-11-18T11:00:00+05:30", "exit_time": "2026-11-18T11:30:00+05:30",
            "gross_pnl_inr": 3180.0, "net_pnl_inr": 3080.0, "gross_r": 3.18, "net_r": 3.08, "planned_rr": 2.0,
            "slippage_inr": 60.0, "statutory_and_brokerage_inr": 40.0, "holding_minutes": 30.0,
        },
    ]
    # Shuffle input order to also verify chronological re-ordering before equity curve construction!
    m = compute_performance_metrics([trades[2], trades[0], trades[1]], initial_capital_inr=100_000.0)
    assert m["trades"] == 3
    assert m["wins"] == 2 and m["losses"] == 1
    assert m["win_rate_pct"] == 66.67
    assert m["avg_win_inr"] == 2540.0
    assert m["avg_loss_inr"] == -4080.0
    assert m["profit_factor"] == 1.25
    assert m["expectancy_inr"] == 333.33
    assert m["expectancy_r"] == round((2.0 - 2.04 + 3.08) / 3.0, 4)
    assert m["gross_return_pct"] == 1.28
    assert m["net_return_pct"] == 1.0
    assert m["gross_return_pct"] > m["net_return_pct"]
    assert m["max_drawdown_inr"] == 4080.0
    assert m["max_drawdown_pct"] == 4.0
    assert m["avg_holding_minutes"] == 25.0
    assert m["equity_curve"][-1]["equity_inr"] == 101_000.0

    # Zero losing trades -> safe undefined profit factor (None, no ZeroDivisionError)
    all_win = compute_performance_metrics([trades[0]], initial_capital_inr=100_000.0)
    assert all_win["profit_factor"] is None

    # Zero-trade handling
    zero = compute_performance_metrics([], initial_capital_inr=100_000.0)
    assert zero["trades"] == 0
    assert zero["win_rate_pct"] == 0.0
    assert zero["profit_factor"] is None
    assert zero["expectancy_inr"] == 0.0
    assert zero["max_drawdown_pct"] == 0.0


def test_12_portfolio_vs_individual_symbol_metrics():
    # Two equal-weight symbols (50k each = 100k portfolio) whose drawdowns occur at DIFFERENT times:
    # Symbol A (50k): 10:00 loses -5,000 (-10% individual DD), then recovers +5,000
    # Symbol B (50k): 10:00 gains +4,000 (+8% on sleeve), offsetting Symbol A -> portfolio 10:00 net is only -1,000 (-1.0% DD),
    # whereas old broken code took max(individual_dd) = 10.0% and averaged percentages!
    run_a = {
        "symbol": "RELIANCE",
        "data_valid": True,
        "data_limitations": [],
        "trades_detail": [
            {"symbol": "RELIANCE", "entry_time": "2026-11-18T09:30+05:30", "exit_time": "2026-11-18T10:00+05:30",
             "gross_pnl_inr": -5000.0, "net_pnl_inr": -5000.0, "gross_r": -1.0, "net_r": -1.0, "planned_rr": 2.0, "holding_minutes": 30.0},
            {"symbol": "RELIANCE", "entry_time": "2026-11-18T10:30+05:30", "exit_time": "2026-11-18T11:00+05:30",
             "gross_pnl_inr": 5000.0, "net_pnl_inr": 5000.0, "gross_r": 1.0, "net_r": 1.0, "planned_rr": 2.0, "holding_minutes": 30.0},
        ],
    }
    run_b = {
        "symbol": "TCS",
        "data_valid": True,
        "data_limitations": [],
        "trades_detail": [
            {"symbol": "TCS", "entry_time": "2026-11-18T09:30+05:30", "exit_time": "2026-11-18T10:00+05:30",
             "gross_pnl_inr": 4000.0, "net_pnl_inr": 4000.0, "gross_r": 1.0, "net_r": 1.0, "planned_rr": 2.0, "holding_minutes": 30.0},
        ],
    }
    indiv_a = compute_performance_metrics(run_a["trades_detail"], initial_capital_inr=50_000.0)
    assert indiv_a["max_drawdown_pct"] == 10.0

    port = build_portfolio_summary([run_a, run_b], total_portfolio_capital_inr=100_000.0)
    assert port["aggregation_scope"] == "PORTFOLIO_COMBINED_EQUITY"
    assert port["sleeve_capital_per_symbol_inr"] == 50_000.0
    # At 10:00 combined PnL is -5000 + 4000 = -1000 -> wait: ordered chronologically at 10:00:
    # RELIANCE exits (-5000 -> eq 95,000, dd 5%), then TCS at 10:00 (+4000 -> eq 99,000), then RELIANCE 11:00 (+5000 -> 104,000)
    # Still strictly 5.0% combined portfolio drawdown != 10.0% max individual symbol drawdown!
    assert port["max_drawdown_pct"] == 5.0
    assert port["net_return_pct"] == 4.0  # (4000 / 100000) * 100


def test_13_configurable_indian_equity_cost_model():
    nse_intra = IndiaEquityCostConfig(exchange="NSE", segment_mode="INTRADAY", slippage_bps_per_side=10.0)
    bse_deliv = IndiaEquityCostConfig(exchange="BSE", segment_mode="DELIVERY", slippage_bps_per_side=0.0)

    c_intra = calculate_trade_costs("LONG", 1000.0, 1020.0, 10, nse_intra)
    c_deliv = calculate_trade_costs("LONG", 1000.0, 1020.0, 10, bse_deliv)

    assert c_intra["gross_pnl_inr"] == 200.0
    assert c_intra["slippage_inr"] > 0
    assert c_intra["brokerage_inr"] > 0
    assert c_intra["stt_inr"] > 0 and c_intra["stamp_duty_inr"] > 0 and c_intra["gst_inr"] >= 0
    assert c_intra["net_pnl_inr"] == round(c_intra["gross_pnl_inr"] - c_intra["total_friction_inr"], 2)

    # Delivery STT applies both sides & default delivery brokerage is 0; BSE exchange rate != NSE
    assert c_deliv["brokerage_inr"] == 0.0
    assert c_deliv["stt_inr"] > c_intra["stt_inr"]
    assert nse_intra.to_assumptions_dict()["exchange_txn_rate"] != bse_deliv.to_assumptions_dict()["exchange_txn_rate"]


def test_14_prevent_lookahead_bias_in_signal_and_entry():
    df_base = _build_5m_df(bars=70, start="2026-11-18 09:15", base_price=100.0)
    # Trigger ORB_MOMENTUM at bar 35 -> next bar entry MUST execute at Open[36]
    df_base.iloc[35, df_base.columns.get_loc("High")] = 103.5
    df_base.iloc[35, df_base.columns.get_loc("Close")] = 103.4
    df_base.iloc[35, df_base.columns.get_loc("Volume")] = 350_000.0
    df_base.iloc[36, df_base.columns.get_loc("Open")] = 104.25
    df_base.iloc[36, df_base.columns.get_loc("High")] = 104.5
    df_base.iloc[36, df_base.columns.get_loc("Low")] = 104.0
    df_base.iloc[36, df_base.columns.get_loc("Close")] = 104.4

    # Mutate all bars >= 37 wildly (crash after entry bar!) -> MUST NOT alter bar 35 signal or Open[36] entry fill!
    df_mutated = df_base.copy()
    for k in range(37, len(df_mutated)):
        df_mutated.iloc[k, df_mutated.columns.get_loc("Open")] = 160.0
        df_mutated.iloc[k, df_mutated.columns.get_loc("High")] = 165.0
        df_mutated.iloc[k, df_mutated.columns.get_loc("Low")] = 60.0
        df_mutated.iloc[k, df_mutated.columns.get_loc("Close")] = 70.0
        df_mutated.iloc[k, df_mutated.columns.get_loc("Volume")] = 900_000.0

    bt = BacktestAgent(DummyAdapter(), cost_config=IndiaEquityCostConfig(slippage_bps_per_side=0.0))
    res_base = bt.backtest_strategy_on_df("ORB_MOMENTUM", df_base, symbol="INFY", min_bars=60)
    res_mut = bt.backtest_strategy_on_df("ORB_MOMENTUM", df_mutated, symbol="INFY", min_bars=60)

    assert res_base["trades"] >= 1 and res_mut["trades"] >= 1
    assert res_base["trades_detail"][0]["signal_time"] == res_mut["trades_detail"][0]["signal_time"]
    assert res_base["trades_detail"][0]["entry_time"] == res_mut["trades_detail"][0]["entry_time"]
    assert res_base["trades_detail"][0]["raw_entry"] == 104.25
    assert res_mut["trades_detail"][0]["raw_entry"] == 104.25


def test_backtest_api_scoreboard_fields(tmp_path, monkeypatch):
    import web_server as fastapi_app

    df_ok = _build_5m_df(bars=70, drift=0.05)
    adapter = DummyAdapter({("RELIANCE", "5m"): df_ok})
    storage = AssistantStorage(str(tmp_path / "api_bt.db"))
    bt = BacktestAgent(adapter, storage)
    monkeypatch.setattr(fastapi_app.ORCH, "backtest_agent", bt)
    monkeypatch.setattr(fastapi_app.ORCH, "storage", storage)

    client = TestClient(fastapi_app.app)
    r = client.post("/api/backtest/run?symbol=RELIANCE")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert len(body["scoreboard"]) == 4
    first = body["scoreboard"][0]
    for k in (
        "exchange", "timeframe", "historical_period", "trades", "win_rate_pct",
        "expectancy_r", "profit_factor", "max_drawdown_pct", "gross_return_pct",
        "net_return_pct", "cost_assumptions", "data_status", "data_limitations",
    ):
        assert k in first
