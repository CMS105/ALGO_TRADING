"""Focused tests for DHANVIX WORK 04: Initial Trading Strategy Engine."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from adapters.base import MarketDataAdapter, NewsFeedAdapter, PublicScraperAdapter
from agents.backtest_agent import BacktestAgent
from agents.confluence_agent import ConfluenceAgent
from agents.news_agent import NewsAgent
from agents.pattern_agent import PatternAgent
from agents.risk_agent import RiskAgent
from agents.smc_agent import SMCAgent
from agents.technical_agent import TechnicalAgent
from config import settings
from core.backtesting import IndiaEquityCostConfig
from core.models import AgentResult
from core.storage import AssistantStorage
from core.strategy_engine import (
    CORE_STRATEGY_VERSIONS,
    SHORT_CASH_CONSTRAINT,
    StrategyDirection,
    evaluate_all_core_strategies,
    evaluate_strategy_setup,
)
from engine.orchestrator import MultiAgentOrchestrator

IST = ZoneInfo("Asia/Kolkata")
LIVE_MONDAY_IST = datetime(2026, 12, 7, 11, 0, tzinfo=IST)


def _intraday_index(now_dt: datetime) -> list[pd.Timestamp]:
    """Build 75 prior-session + current-session 5m IST bars ending strictly at <= now_dt."""
    prev_day = now_dt.date() - timedelta(days=1)
    while prev_day.weekday() >= 5:
        prev_day -= timedelta(days=1)

    bars: list[pd.Timestamp] = []
    cur = datetime(prev_day.year, prev_day.month, prev_day.day, 9, 15, tzinfo=IST)
    end_prev = datetime(prev_day.year, prev_day.month, prev_day.day, 15, 25, tzinfo=IST)
    while cur <= end_prev:
        bars.append(pd.Timestamp(cur))
        cur += timedelta(minutes=5)

    # Ensure current-day session has at least 22 bars ending right at/before now_dt
    cur = datetime(now_dt.year, now_dt.month, now_dt.day, 9, 15, tzinfo=IST)
    while cur <= now_dt:
        bars.append(pd.Timestamp(cur))
        cur += timedelta(minutes=5)
    if len(bars) <= 85:
        extra_start = now_dt - timedelta(minutes=5 * 22)
        cur = extra_start
        bars = [b for b in bars if b.date() < now_dt.date()]
        while cur <= now_dt:
            bars.append(pd.Timestamp(cur))
            cur += timedelta(minutes=5)
    return bars


def _make_ohlcv_from_closes(
    index: list[pd.Timestamp],
    closes: list[float],
    volumes: list[float] | None = None,
    spread: float = 2.0,
) -> pd.DataFrame:
    rows = []
    for i, close in enumerate(closes):
        prev_close = closes[i - 1] if i > 0 else close * 0.999
        open_p = prev_close
        high_p = max(open_p, close) + spread
        low_p = min(open_p, close) - spread
        vol = volumes[i] if volumes is not None else 15_000.0
        rows.append(
            {
                "Open": round(float(open_p), 2),
                "High": round(float(high_p), 2),
                "Low": round(float(low_p), 2),
                "Close": round(float(close), 2),
                "Volume": float(vol),
            }
        )
    return pd.DataFrame(rows, index=pd.DatetimeIndex(index, tz=IST))


def _make_bullish_pullback_df(now_dt: datetime = LIVE_MONDAY_IST) -> pd.DataFrame:
    """Create a realistic uptrend followed by shallow VWAP/EMA pullback and bullish resumption."""
    idx = _intraday_index(now_dt)
    prev_count = sum(1 for ts in idx if ts.date() < now_dt.date())
    today_count = len(idx) - prev_count

    prev_closes = list(np.linspace(980.0, 1002.0, prev_count))
    today_closes = list(np.linspace(1002.0, 1026.0, max(today_count - 4, 4)))
    today_closes = today_closes[: today_count - 4] + [1021.0, 1018.0, 1022.0, 1031.0]
    if len(today_closes) > today_count:
        today_closes = today_closes[:today_count]
    elif len(today_closes) < today_count:
        today_closes = [1002.0] * (today_count - len(today_closes)) + today_closes

    closes = prev_closes + today_closes
    vols = [12_000.0] * len(closes)
    vols[-1] = 45_000.0
    vols[-2] = 28_000.0
    df = _make_ohlcv_from_closes(idx, closes, volumes=vols, spread=1.8)
    df.iloc[-1, df.columns.get_loc("Open")] = 1022.0
    df.iloc[-1, df.columns.get_loc("Low")] = 1017.5
    df.iloc[-1, df.columns.get_loc("High")] = 1033.0
    df.iloc[-1, df.columns.get_loc("Close")] = 1032.0
    return df


def _make_bearish_setup_df(now_dt: datetime = LIVE_MONDAY_IST) -> pd.DataFrame:
    """Create a clear bearish breakdown / short setup below VWAP and EMA20."""
    idx = _intraday_index(now_dt)
    prev_count = sum(1 for ts in idx if ts.date() < now_dt.date())
    today_count = len(idx) - prev_count

    prev_closes = list(np.linspace(1030.0, 1004.0, prev_count))
    today_closes = list(np.linspace(1004.0, 976.0, max(today_count - 4, 4)))
    today_closes = today_closes[: today_count - 4] + [981.0, 984.0, 979.0, 969.0]
    if len(today_closes) > today_count:
        today_closes = today_closes[:today_count]
    elif len(today_closes) < today_count:
        today_closes = [1004.0] * (today_count - len(today_closes)) + today_closes

    closes = prev_closes + today_closes
    vols = [12_000.0] * len(closes)
    vols[-1] = 48_000.0
    vols[-2] = 26_000.0
    df = _make_ohlcv_from_closes(idx, closes, volumes=vols, spread=1.8)
    df.iloc[-1, df.columns.get_loc("Open")] = 979.5
    df.iloc[-1, df.columns.get_loc("High")] = 983.0
    df.iloc[-1, df.columns.get_loc("Low")] = 968.0
    df.iloc[-1, df.columns.get_loc("Close")] = 969.0
    return df


def _make_sideways_df(now_dt: datetime = LIVE_MONDAY_IST) -> pd.DataFrame:
    """Create flat low-volume range-bound prices that must yield NO_TRADE."""
    idx = _intraday_index(now_dt)
    closes = [1000.0] * len(idx)
    vols = [10_000.0] * len(idx)
    vols[-1] = 4_000.0  # Low relative volume (< 1.0x) and zero directional edge
    return _make_ohlcv_from_closes(idx, closes, volumes=vols, spread=0.35)


class _DummyMarketAdapter(MarketDataAdapter):
    def __init__(self, df_5m: pd.DataFrame, long_df: pd.DataFrame | None = None):
        self.df_5m = df_5m
        self.long_df = long_df if long_df is not None else df_5m

    def get_ohlcv(self, symbol: str, interval: str = "5m", period: str = "5d") -> pd.DataFrame:
        return self.df_5m.copy()

    def get_long_history_for_backtest(self, symbol: str, days: int = 240):
        return self.long_df.copy(), f"Mock 5m ({len(self.long_df)} bars)"

    def get_quote(self, symbol: str):
        ltp = float(self.df_5m["Close"].iloc[-1])
        return {"symbol": symbol, "ltp": ltp, "prev_close": ltp, "pct_change": 0.0, "volume_ratio_20d": 1.2}

    def get_global_cues(self):
        return {"NIFTY_50": {"value": 24500.0, "pct": 0.1}}


class _DummyRSS(NewsFeedAdapter):
    def fetch_rss_items(self):
        return []


class _DummyScraper(PublicScraperAdapter):
    def fetch_corporate_announcements(self):
        return []

    def fetch_gift_nifty_and_breadth(self):
        return {"gift_nifty_change_pct": 0.15, "source": "mock"}


def test_01_valid_long_signal_and_fields():
    df = _make_bullish_pullback_df()
    bundle = evaluate_all_core_strategies(
        df=df,
        symbol="RELIANCE",
        exchange="NSE",
        timeframe="5m",
        provider="yfinance",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
        capital_inr=100_000.0,
    )
    selected = bundle["selected_setup"]
    assert selected.direction == StrategyDirection.LONG.value
    assert selected.manual_only is True
    assert selected.exchange == "NSE"
    assert selected.timeframe == "5m"
    assert selected.strategy_name in CORE_STRATEGY_VERSIONS
    assert selected.strategy_version == CORE_STRATEGY_VERSIONS[selected.strategy_name]
    assert selected.entry_price > selected.stop_loss
    assert len(selected.targets) >= 2
    assert selected.targets[0] > selected.entry_price
    assert selected.risk_reward >= 2.0  # 2.15R target since 20-Dec rectification
    assert selected.risk_checks["approved"] is True
    assert selected.risk_checks["position_size_shares"] >= 1
    assert selected.data_timestamp is not None
    assert selected.strategy_timestamp is not None
    assert len(selected.invalidation_conditions) >= 1
    assert isinstance(selected.rl_observation, dict)
    assert selected.rl_observation["action"] == "LONG"


def test_02_valid_short_signal_and_bse_exchange():
    df = _make_bearish_setup_df()
    bundle = evaluate_all_core_strategies(
        df=df,
        symbol="TATASTEEL",
        exchange="BSE",
        timeframe="5m",
        provider="bse_quote",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
        capital_inr=100_000.0,
    )
    selected = bundle["selected_setup"]
    assert selected.direction == StrategyDirection.SHORT.value
    assert selected.exchange == "BSE"
    assert selected.entry_price < selected.stop_loss
    assert selected.targets[0] < selected.entry_price
    assert selected.risk_reward >= 2.0  # 2.15R target since 20-Dec rectification
    assert selected.risk_checks["approved"] is True
    assert SHORT_CASH_CONSTRAINT in selected.short_constraint_note
    assert "overnight" in selected.short_constraint_note.lower()


def test_03_no_trade_unfavorable_and_unsupported_timeframe():
    choppy_df = _make_sideways_df()
    no_trade_bundle = evaluate_all_core_strategies(
        df=choppy_df,
        symbol="INFY",
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
    )
    assert no_trade_bundle["selected_setup"].direction == StrategyDirection.NO_TRADE.value

    bull_df = _make_bullish_pullback_df()
    bad_tf = evaluate_strategy_setup(
        df=bull_df,
        symbol="INFY",
        strategy_name="ORB_MOMENTUM",
        exchange="NSE",
        timeframe="1d",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
    )
    assert bad_tf.direction == StrategyDirection.NO_TRADE.value
    assert any("timeframe" in r.lower() for r in bad_tf.risk_checks["veto_reasons"])


def test_04_stale_data_rejection():
    df = _make_bullish_pullback_df()
    stale_now = datetime(2026, 12, 7, 13, 0, tzinfo=IST)
    setup = evaluate_strategy_setup(
        df=df,
        symbol="RELIANCE",
        strategy_name="ORB_MOMENTUM",
        exchange="NSE",
        timeframe="5m",
        now_dt=stale_now,
        is_market_open=True,
    )
    assert setup.direction == StrategyDirection.NO_TRADE.value
    assert setup.risk_checks["approved"] is False
    assert any("STALE" in r or "FRESHNESS" in r for r in setup.risk_checks["veto_reasons"])


def test_05_invalid_stop_loss_rejection():
    df = _make_bullish_pullback_df()
    bundle = evaluate_all_core_strategies(
        df=df,
        symbol="RELIANCE",
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
    )
    active_name = bundle["selected_setup"].strategy_name
    last_close = float(df["Close"].iloc[-1])

    setup = evaluate_strategy_setup(
        df=df,
        symbol="RELIANCE",
        strategy_name=active_name,
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
        manual_sl_override=last_close + 5.0,
    )
    assert setup.direction == StrategyDirection.NO_TRADE.value
    assert setup.risk_checks["approved"] is False
    assert any("INVALID_STOP_LOSS" in r for r in setup.risk_checks["veto_reasons"])


def test_06_risk_reward_rejection():
    df = _make_bullish_pullback_df()
    bundle = evaluate_all_core_strategies(
        df=df,
        symbol="RELIANCE",
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
    )
    active_name = bundle["selected_setup"].strategy_name

    setup = evaluate_strategy_setup(
        df=df,
        symbol="RELIANCE",
        strategy_name=active_name,
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
        min_rr=25.0,
    )
    assert setup.direction == StrategyDirection.NO_TRADE.value
    assert setup.risk_checks["approved"] is False
    assert any("RR_BELOW_MINIMUM" in r for r in setup.risk_checks["veto_reasons"])


def test_07_position_sizing_and_insufficient_capital():
    df = _make_bullish_pullback_df()
    bundle_ok = evaluate_all_core_strategies(
        df=df,
        symbol="RELIANCE",
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
        capital_inr=100_000.0,
    )
    sel_ok = bundle_ok["selected_setup"]
    assert sel_ok.direction == StrategyDirection.LONG.value
    stop_dist = sel_ok.risk_checks["stop_distance_inr"]
    assert stop_dist > 0
    max_risk_budget = 100_000.0 * (float(settings.trading.MAX_RISK_PER_TRADE_PCT) / 100.0)
    assert abs(sel_ok.risk_checks["max_risk_inr"] - round(max_risk_budget, 2)) <= 0.05
    expected_qty = min(int(max_risk_budget // stop_dist), int(100_000.0 // sel_ok.entry_price))
    assert sel_ok.risk_checks["position_size_shares"] == expected_qty
    assert sel_ok.risk_checks["risk_amount_inr"] <= max_risk_budget + 1e-6

    tiny_setup = evaluate_strategy_setup(
        df=df,
        symbol="RELIANCE",
        strategy_name=sel_ok.strategy_name,
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
        capital_inr=200.0,
    )
    assert tiny_setup.direction == StrategyDirection.NO_TRADE.value
    assert any("CAPITAL" in r or "POSITION" in r for r in tiny_setup.risk_checks["veto_reasons"])


def test_08_duplicate_signal_prevention_in_orchestrator(tmp_path):
    db_file = str(tmp_path / "dup_test.db")
    orch = MultiAgentOrchestrator(storage=AssistantStorage(db_path=db_file))

    now_live = datetime.now(IST).replace(second=0, microsecond=0) - timedelta(minutes=2)
    bull_df = _make_bullish_pullback_df(now_dt=now_live)
    dummy_mkt = _DummyMarketAdapter(bull_df)
    orch.market_adapter = dummy_mkt
    orch.tech_agent.market = dummy_mkt
    orch.pattern_agent.market = dummy_mkt
    orch.smc_agent.market = dummy_mkt
    orch.planner_agent.market = dummy_mkt
    orch.backtest_agent.market = dummy_mkt

    bull_news = AgentResult(
        agent_name="news_agent",
        symbol="RELIANCE",
        confidence=70,
        bias="BULLISH",
        summary="Strong earnings",
        data={"items": []},
    )
    open_cal = orch.market_calendar.evaluate_exchange("NSE", now=LIVE_MONDAY_IST)
    with patch.object(orch.news_agent, "evaluate_symbol", return_value=bull_news), patch.object(
        orch.market_calendar,
        "evaluate_exchange",
        return_value=open_cal,
    ):
        first = orch.analyze_symbol("RELIANCE", exchange="NSE", enforce_time_rules=False, prefer_cache=False)
        second = orch.analyze_symbol("RELIANCE", exchange="NSE", enforce_time_rules=False, prefer_cache=False)

    journal = orch.storage.get_signals_journal(limit=50)
    assert first["error"] is None
    assert first["decision"]["trade_decision"] == "LONG"
    assert second["decision"]["trade_decision"] == "LONG"
    assert first["decision"]["signal_active"] is True
    open_rows = [r for r in journal if r["symbol"] == "RELIANCE" and r["status"] == "OPEN"]
    assert len(open_rows) == 1
    orch.storage.conn.close()


def test_09_signal_invalidation_and_immutable_history(tmp_path):
    db_file = str(tmp_path / "inv_test.db")
    orch = MultiAgentOrchestrator(storage=AssistantStorage(db_path=db_file))

    orig_sig = {
        "symbol": "TCS",
        "exchange": "NSE",
        "timeframe": "5m",
        "direction": "LONG",
        "strategy": "VWAP_EMA_PULLBACK",
        "strategy_version": "1.0.0",
        "confidence": 72,
        "entry": 1000.0,
        "sl": 990.0,
        "t1": 1020.0,
        "t2": 1030.0,
        "rr": 2.0,
        "qty_shares": 100,
        "agreeing_factors": 5,
        "reasons": ["VWAP reclaim"],
        "agent_scores": {"technical": 75},
        "data_timestamp": "2026-12-07T10:15:00+05:30",
        "signal_timestamp": "2026-12-07 10:15:02 IST",
        "invalidation_conditions": ["Close below stop loss Rs. 990.0"],
        "rl_observation": {"symbol": "TCS", "action": "LONG"},
    }
    sig_id = orch.storage.save_signal(orig_sig)
    assert sig_id > 0

    bear_df = _make_bearish_setup_df(now_dt=LIVE_MONDAY_IST)
    bear_df.iloc[-1, bear_df.columns.get_loc("Low")] = 995.0
    bear_df.iloc[-1, bear_df.columns.get_loc("High")] = 1005.0
    bear_df.iloc[-1, bear_df.columns.get_loc("Close")] = 996.0

    closed = orch.reconcile_open_signals(
        symbol="TCS",
        chart_df=bear_df,
        current_decision={"signal_active": True, "trade_decision": "SHORT"},
        exchange="NSE",
    )
    assert len(closed) == 1
    assert closed[0]["status"] == "INVALIDATED"

    rows = orch.storage.get_signals_journal(limit=10)
    assert len(rows) == 1
    saved = rows[0]
    assert saved["status"] == "INVALIDATED"
    assert saved["entry_price"] == 1000.0
    assert saved["stop_loss"] == 990.0
    assert saved["target_1"] == 1020.0
    assert saved["created_ist"] == "2026-12-07 10:15:02 IST"
    assert saved["rl_observation"]["outcome"] == "INVALIDATED"
    assert saved["rl_observation"]["exit_price"] == 996.0


def test_10_no_lookahead_leakage():
    df = _make_bullish_pullback_df()
    bar_idx = len(df) - 3
    bar_time = df.index[bar_idx].to_pydatetime()

    setup_clean = evaluate_strategy_setup(
        df=df,
        symbol="HDFCBANK",
        strategy_name="ORB_MOMENTUM",
        exchange="NSE",
        timeframe="5m",
        now_dt=bar_time,
        is_market_open=True,
        bar_idx=bar_idx,
    )

    df_mutated = df.copy()
    df_mutated.iloc[bar_idx + 1 :, df_mutated.columns.get_loc("Close")] = 500.0
    df_mutated.iloc[bar_idx + 1 :, df_mutated.columns.get_loc("High")] = 1500.0
    df_mutated.iloc[bar_idx + 1 :, df_mutated.columns.get_loc("Low")] = 400.0
    df_mutated.iloc[bar_idx + 1 :, df_mutated.columns.get_loc("Volume")] = 9_999_999.0

    setup_mutated = evaluate_strategy_setup(
        df=df_mutated,
        symbol="HDFCBANK",
        strategy_name="ORB_MOMENTUM",
        exchange="NSE",
        timeframe="5m",
        now_dt=bar_time,
        is_market_open=True,
        bar_idx=bar_idx,
    )

    assert setup_clean.direction == setup_mutated.direction
    assert setup_clean.entry_price == setup_mutated.entry_price
    assert setup_clean.stop_loss == setup_mutated.stop_loss
    assert setup_clean.targets == setup_mutated.targets
    assert setup_clean.confidence == setup_mutated.confidence
    assert setup_clean.data_timestamp == setup_mutated.data_timestamp


def test_11_backtest_integration_train_eval_and_activation(tmp_path):
    idx_list = []
    day = datetime(2026, 11, 9, 9, 15, tzinfo=IST)
    created_days = 0
    while created_days < 18:
        if day.weekday() < 5:
            cur = day
            end_d = day.replace(hour=15, minute=25)
            while cur <= end_d:
                idx_list.append(pd.Timestamp(cur))
                cur += timedelta(minutes=5)
            created_days += 1
        day += timedelta(days=1)

    n = len(idx_list)
    wave = 1000.0 + 18.0 * np.sin(np.linspace(0, 12 * np.pi, n)) + np.linspace(0, 25.0, n)
    long_df = _make_ohlcv_from_closes(idx_list, list(wave), volumes=[25_000.0] * n, spread=2.2)

    st = AssistantStorage(db_path=str(tmp_path / "bt_test.db"))
    agent = BacktestAgent(
        market_adapter=_DummyMarketAdapter(long_df, long_df=long_df),
        storage=st,
        cost_config=IndiaEquityCostConfig(slippage_bps_per_side=1.0),
    )
    res = agent.run_all_backtests(
        symbols=["RELIANCE", "TCS"],
        interval="5m",
        cost_config=IndiaEquityCostConfig(slippage_bps_per_side=1.0),
        portfolio_capital_inr=100_000.0,
    )
    assert res.agent_name == "backtest_agent"
    scoreboard = res.data["scoreboard"]
    assert len(scoreboard) == 4
    for row in scoreboard:
        assert "strategy_version" in row
        assert "train_metrics" in row
        assert "eval_metrics" in row
        assert "enabled" in row
        assert "sample_sufficient" in row
        assert "cost_assumptions" in row
        if row["sample_sufficient"] is False:
            assert row["enabled"] is False


def test_12_disabled_strategy_and_small_sample_protection(tmp_path):
    df = _make_bullish_pullback_df()
    disabled_setup = evaluate_strategy_setup(
        df=df,
        symbol="RELIANCE",
        strategy_name="VWAP_EMA_PULLBACK",
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
        disabled_strategies={"VWAP_EMA_PULLBACK"},
    )
    assert disabled_setup.direction == StrategyDirection.NO_TRADE.value
    assert disabled_setup.risk_checks["approved"] is False
    assert any("STRATEGY_DISABLED" in r for r in disabled_setup.risk_checks["veto_reasons"])

    small_sample_setup = evaluate_strategy_setup(
        df=df,
        symbol="RELIANCE",
        strategy_name="ORB_MOMENTUM",
        exchange="NSE",
        timeframe="5m",
        now_dt=LIVE_MONDAY_IST,
        is_market_open=True,
        calibrated_win_rate_pct=65.0,
        validated_sample_size=settings.backtest.MIN_STATISTICAL_SAMPLE - 1,
    )
    assert small_sample_setup.calibrated_probability is None

    df_live = _make_bullish_pullback_df(now_dt=datetime.now(IST).replace(second=0, microsecond=0) - timedelta(minutes=2))
    st = AssistantStorage(db_path=str(tmp_path / "disabled_conf.db"))
    mkt = _DummyMarketAdapter(df_live)
    news = NewsAgent(_DummyRSS(), _DummyScraper(), st)
    tech = TechnicalAgent(mkt, st)
    pat = PatternAgent(mkt, st)
    smc = SMCAgent(mkt, st)
    risk = RiskAgent(st)
    conf = ConfluenceAgent(news, tech, pat, smc, risk, st)

    res = conf.evaluate(
        "RELIANCE",
        df_live,
        df_live,
        exchange="NSE",
        timeframe="5m",
        enforce_time_rules=False,
        is_market_open=True,
        scoreboard_by_strategy={
            name: {"enabled": False, "disable_reason": "insufficient sample"}
            for name in CORE_STRATEGY_VERSIONS
        },
    )
    assert res.data["trade_decision"] == "NO_TRADE"
    assert res.data["signal_active"] is False
    st.conn.close()
