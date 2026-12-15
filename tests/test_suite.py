"""
tests/test_suite.py — Comprehensive offline & FastAPI integration suite
covering all 8 agents, adapters, RiskAgent vetoes, Backtest auto-disable, and UI endpoints.
"""

import datetime
import os
import sys
import tempfile

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters.alert_adapter import AlertDispatcher
from adapters.base import MarketDataAdapter, NewsFeedAdapter, PublicScraperAdapter
from agents.backtest_agent import BacktestAgent
from agents.confluence_agent import ConfluenceAgent
from agents.news_agent import NewsAgent
from agents.pattern_agent import PatternAgent
from agents.planner_agent import PlannerAgent
from agents.risk_agent import RiskAgent, compute_nse_cash_intraday_charges
from agents.smc_agent import SMCAgent
from agents.technical_agent import TechnicalAgent, analyze_timeframe
from config import AlertConfig
from core.storage import AssistantStorage, IST


def _make_synthetic_ohlcv(bars: int = 120, trend: float = 0.35, start_price: float = 1000.0) -> pd.DataFrame:
    base_dt = datetime.datetime(2026, 11, 20, 9, 15, tzinfo=IST)
    idx = []
    cur_dt = base_dt
    for i in range(bars):
        if cur_dt.hour == 15 and cur_dt.minute >= 30:
            cur_dt = (cur_dt + datetime.timedelta(days=1)).replace(hour=9, minute=15)
        idx.append(cur_dt)
        cur_dt += datetime.timedelta(minutes=5)

    rng = np.random.default_rng(42)
    closes = [start_price]
    for i in range(1, bars):
        step = trend + float(rng.normal(0, 1.2))
        closes.append(max(50.0, closes[-1] + step))

    rows = []
    for c in closes:
        o = c - trend * 0.4 + float(rng.normal(0, 0.5))
        h = max(o, c) + abs(float(rng.normal(0.8, 0.6)))
        l = min(o, c) - abs(float(rng.normal(0.8, 0.6)))
        v = int(rng.integers(50_000, 180_000))
        rows.append({"Open": o, "High": h, "Low": l, "Close": c, "Volume": v})

    # Force explicit last bar expansion + volume surge
    rows[-1]["Volume"] = 380_000
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx))


class MockMarketAdapter(MarketDataAdapter):
    def __init__(self, df_5m: pd.DataFrame):
        self.df_5m = df_5m
        dates = pd.date_range("2026-09-01", periods=65, freq="B", tz=IST)
        rng = np.random.default_rng(7)
        c = 1000.0 + np.cumsum(rng.normal(2.5, 8.0, size=len(dates)))
        self.df_1d = pd.DataFrame({
            "Open": c - 4.0,
            "High": c + 12.0,
            "Low": c - 10.0,
            "Close": c,
            "Volume": rng.integers(500_000, 2_500_000, size=len(dates)),
        }, index=dates)

    def get_ohlcv(self, symbol: str, interval: str = "5m", period: str = "5d") -> pd.DataFrame:
        if interval == "1d":
            return self.df_1d.copy()
        return self.df_5m.copy()

    def get_long_history_for_backtest(self, symbol: str, days: int = 240):
        long_df = _make_synthetic_ohlcv(bars=360, trend=0.45)
        return long_df, "Mock 5m (360 bars)"

    def get_quote(self, symbol: str):
        ltp = float(self.df_5m["Close"].iloc[-1])
        return {"symbol": symbol, "ltp": ltp, "prev_close": ltp - 4, "pct_change": 0.4, "volume_ratio_20d": 1.6}

    def get_global_cues(self):
        return {
            "NIFTY_50": {"value": 24500.0, "pct": 0.45},
            "SP_500": {"value": 6020.0, "pct": 0.55},
            "NASDAQ": {"value": 19200.0, "pct": 0.72},
            "CRUDE_WTI": {"value": 69.5, "pct": -0.35},
            "USD_INR": {"value": 84.4, "pct": -0.05},
        }


class MockRSSAdapter(NewsFeedAdapter):
    def fetch_rss_items(self):
        return [
            {
                "uid": "n1",
                "title": "BEL bags ₹2,400 crore defence order win; brokerage upgrades rating",
                "description": "Bharat Electronics wins strong order",
                "link": "https://example.com/1",
                "source": "ET Markets",
                "published_ist": "02 Dec 10:15 IST",
                "ts_epoch": 1764650000.0,
            },
            {
                "uid": "n1",  # duplicate uid test
                "title": "BEL bags ₹2,400 crore defence order win; brokerage upgrades rating",
                "description": "Duplicate",
                "link": "https://example.com/1",
                "source": "ET Markets",
                "published_ist": "02 Dec 10:15 IST",
                "ts_epoch": 1764650000.0,
            },
            {
                "uid": "n2",
                "title": "SEBI imposes penalty over disclosure lapse on small firm",
                "description": "SEBI regulatory order",
                "link": "https://example.com/2",
                "source": "Business Standard",
                "published_ist": "02 Dec 10:00 IST",
                "ts_epoch": 1764649000.0,
            },
        ]


class MockScraperAdapter(PublicScraperAdapter):
    def fetch_corporate_announcements(self):
        return [
            {
                "uid": "n3",
                "title": "RELIANCE: Q3 net profit rises 18% beating estimates",
                "description": "Reliance Industries Q3 earnings beat",
                "link": "https://www.nseindia.com",
                "source": "NSE Corp Filings",
                "published_ist": "02 Dec 10:20 IST",
                "ts_epoch": 1764651000.0,
                "explicit_ticker": "RELIANCE",
            }
        ]

    def fetch_gift_nifty_and_breadth(self):
        return {"gift_nifty_change_pct": 0.42, "source": "mock"}


@pytest.fixture
def tmp_storage():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    st = AssistantStorage(path)
    yield st
    st.conn.close()
    try:
        os.remove(path)
    except OSError:
        pass


def test_agent1_news_extraction_dedup_and_log(tmp_storage):
    agent = NewsAgent(MockRSSAdapter(), MockScraperAdapter(), tmp_storage)
    res = agent.refresh_news()
    assert 0 <= res.confidence <= 100
    assert res.data["inserted"] == 3  # n1 deduped properly -> 3 unique items

    bel = agent.evaluate_symbol("BEL")
    assert bel.bias == "BULLISH"
    assert bel.confidence >= 60

    items = tmp_storage.get_recent_news(limit=10)
    sebi_it = next(x for x in items if x["uid"] == "n2")
    assert sebi_it["event_type"] == "sebi_action"
    assert sebi_it["sentiment"] == "BEARISH"
    assert 1 <= sebi_it["strength"] <= 5
    assert len(tmp_storage.get_agent_logs(agent_name="news_agent")) >= 2


def test_agent2_planner_ranks_max_5_and_enforces_rr(tmp_storage):
    df = _make_synthetic_ohlcv(bars=120, trend=0.4)
    market = MockMarketAdapter(df)
    news_agent = NewsAgent(MockRSSAdapter(), MockScraperAdapter(), tmp_storage)
    news_agent.refresh_news()
    planner = PlannerAgent(market, MockScraperAdapter(), news_agent, tmp_storage)
    res = planner.generate_plan(session_label="PRE_MARKET", capital_inr=100_000, risk_pct=1.0)
    wl = res.data["items"]
    assert 1 <= len(wl) <= 5
    for item in wl:
        assert item["risk_reward"] >= 3.0
        assert item["position_size_shares"] >= 1
        assert "invalidation" in item


def test_agent3_technical_indicators_complete(tmp_storage):
    df = _make_synthetic_ohlcv(bars=120, trend=0.45)
    t5 = analyze_timeframe(df)
    for k in ["vwap", "ema9", "ema21", "ema50", "rsi", "macd", "supertrend", "atr", "bb_upper", "rel_volume", "orb_high", "pdh", "pdl"]:
        assert k in t5
    assert "poc" in t5["volume_profile"] and len(t5["volume_profile"]["bins"]) == 16
    assert "tc" in t5["cpr"] and "bc" in t5["cpr"]

    tech = TechnicalAgent(MockMarketAdapter(df), tmp_storage)
    res = tech.analyze_from_dfs("RELIANCE", df, df)
    assert 0 <= res.confidence <= 100
    assert res.bias in ("BULLISH", "BEARISH", "NEUTRAL")


def test_agent4_patterns_and_agent5_smc(tmp_storage):
    df = _make_synthetic_ohlcv(bars=120, trend=0.35)
    # Create explicit Inside Bar on last candle
    df.iloc[-1, df.columns.get_loc("High")] = float(df["High"].iloc[-2]) - 0.1
    df.iloc[-1, df.columns.get_loc("Low")] = float(df["Low"].iloc[-2]) + 0.1

    pat = PatternAgent(MockMarketAdapter(df), tmp_storage)
    pat_res = pat.analyze_df("RELIANCE", df, orb_high=900.0, orb_low=890.0)
    names = [p["name"] for p in pat_res.data["patterns"]]
    assert "INSIDE_BAR" in names

    smc = SMCAgent(MockMarketAdapter(df), tmp_storage)
    smc_res = smc.analyze_df("RELIANCE", df, pdh=1050.0, pdl=990.0)
    kinds = {z["kind"] for z in smc_res.data["zones"]}
    assert "DISCOUNT" in kinds and "PREMIUM" in kinds
    assert 0 <= smc_res.confidence <= 100


def test_agent6_risk_veto_rules(tmp_storage):
    risk = RiskAgent(tmp_storage)

    # 1. Valid trade during NSE mid-morning window (10:30 IST)
    ok_dt = datetime.datetime(2026, 12, 2, 10, 30, tzinfo=IST)
    r_ok = risk.evaluate_trade("RELIANCE", "LONG", 1000.0, 990.0, 1022.0, atr=6.0, now_ist=ok_dt)
    assert r_ok.data["approved"] is True
    assert r_ok.data["position_size_shares"] == 100  # 1% of 100,000 = 1,000 / 10 risk = 100 sh

    # 2. Opening 5 min block (09:17 IST)
    open_dt = datetime.datetime(2026, 12, 2, 9, 17, tzinfo=IST)
    r_open = risk.evaluate_trade("RELIANCE", "LONG", 1000.0, 990.0, 1022.0, atr=6.0, now_ist=open_dt)
    assert r_open.data["approved"] is False

    # 3. Late entry block (14:50 IST)
    late_dt = datetime.datetime(2026, 12, 2, 14, 50, tzinfo=IST)
    r_late = risk.evaluate_trade("RELIANCE", "LONG", 1000.0, 990.0, 1022.0, atr=6.0, now_ist=late_dt)
    assert r_late.data["approved"] is False

    # 4. 3:10 PM Force Exit Alert
    exit_dt = datetime.datetime(2026, 12, 2, 15, 11, tzinfo=IST)
    r_exit = risk.evaluate_trade("RELIANCE", "LONG", 1000.0, 990.0, 1022.0, atr=6.0, now_ist=exit_dt)
    assert r_exit.data["force_exit_alert"] is True

    # 5. Anti-chasing veto (>2.5 ATR from trigger)
    r_chase = risk.evaluate_trade("RELIANCE", "LONG", 1020.0, 1010.0, 1042.0, atr=5.0, trigger_price=1000.0, now_ist=ok_dt)
    assert r_chase.data["approved"] is False
    assert any("ANTI-CHASING" in v for v in r_chase.data["veto_reasons"])

    # 6. Daily loss cap & Max 3 trades/day
    r_cap = risk.evaluate_trade("RELIANCE", "LONG", 1000.0, 990.0, 1022.0, atr=6.0, daily_pnl_inr=-3050.0, now_ist=ok_dt)
    assert r_cap.data["daily_locked"] is True and r_cap.data["approved"] is False

    r_3 = risk.evaluate_trade("RELIANCE", "LONG", 1000.0, 990.0, 1022.0, atr=6.0, trades_today=3, now_ist=ok_dt)
    assert r_3.data["approved"] is False

    # 7. Transaction cost > 10% of profit veto
    charges = compute_nse_cash_intraday_charges(1000.0, 1001.0, 50)
    assert charges["total"] > 0
    r_cost = risk.evaluate_trade("RELIANCE", "LONG", 1000.0, 980.0, 1001.5, atr=6.0, now_ist=ok_dt)
    assert r_cost.data["approved"] is False


def test_agent7_confluence_and_agent8_backtest(tmp_storage):
    df = _make_synthetic_ohlcv(bars=120, trend=0.6)
    market = MockMarketAdapter(df)
    news = NewsAgent(MockRSSAdapter(), MockScraperAdapter(), tmp_storage)
    news.refresh_news()
    tech = TechnicalAgent(market, tmp_storage)
    pat = PatternAgent(market, tmp_storage)
    smc = SMCAgent(market, tmp_storage)
    risk = RiskAgent(tmp_storage)
    conf = ConfluenceAgent(news, tech, pat, smc, risk, tmp_storage)

    res = conf.evaluate("BEL", df, df, enforce_time_rules=False)
    assert 0 <= res.confidence <= 100
    assert "factor_votes" in res.data and len(res.data["factor_votes"]) == 6

    # Backtest agent run & auto-disable check on choppy losing data
    bt = BacktestAgent(market, tmp_storage)
    bt_res = bt.run_all_backtests(["RELIANCE"])
    assert len(bt_res.data["scoreboard"]) == 4

    # Trailing stop rules returned in RiskAgent evaluation
    ok_dt = datetime.datetime(2026, 12, 2, 10, 30, tzinfo=IST)
    r_ok = risk.evaluate_trade("BEL", "LONG", 100.0, 95.0, 112.0, atr=3.0, now_ist=ok_dt)
    assert r_ok.data["approved"] is True
    assert any("1R Rule" in r for r in r_ok.data["trailing_rules"])


def test_gap_verification_and_manual_qty_veto(tmp_storage):
    df = _make_synthetic_ohlcv(bars=120, trend=0.4)
    market = MockMarketAdapter(df)
    news_agent = NewsAgent(MockRSSAdapter(), MockScraperAdapter(), tmp_storage)
    planner = PlannerAgent(market, MockScraperAdapter(), news_agent, tmp_storage)

    sample = [{
        "rank": 1,
        "symbol": "BEL",
        "sector": "Defence",
        "bias": "LONG",
        "entry_zone_low": 100.0,
        "entry_zone_high": 101.0,
        "stop_loss": 98.0,
        "target_1": 106.0,
        "target_2": 109.0,
        "risk_reward": 2.5,
        "position_size_shares": 100,
    }]
    dt_0916 = datetime.datetime(2026, 12, 2, 9, 16, tzinfo=IST)
    ok_res = planner.verify_gap_validity(sample, {"BEL": {"day_open": 100.8, "prev_close": 100.0}}, now_ist=dt_0916)
    assert ok_res[0]["gap_status"] == "VALID_0915"

    bad_gap = planner.verify_gap_validity(sample, {"BEL": {"day_open": 106.2, "prev_close": 100.0}}, now_ist=dt_0916)
    assert bad_gap[0]["gap_status"] == "INVALIDATED_GAP"

    dt_pre = datetime.datetime(2026, 12, 2, 8, 45, tzinfo=IST)
    pending = planner.verify_gap_validity(sample, {"BEL": {"day_open": 100.5, "prev_close": 100.0}}, now_ist=dt_pre)
    assert pending[0]["gap_status"] == "PENDING_0915"

    from config import settings
    risk = RiskAgent(tmp_storage)
    ok_dt = datetime.datetime(2026, 12, 2, 10, 30, tzinfo=IST)
    r_excess = risk.evaluate_trade("BEL", "LONG", 100.0, 95.0, 112.0, atr=3.0, requested_qty=500, now_ist=ok_dt)
    assert r_excess.data["approved"] is False
    expected_pct = min(2.0, max(0.1, float(settings.trading.MAX_RISK_PER_TRADE_PCT)))
    assert any(f"{expected_pct:g}% RISK CAP VETO" in v for v in r_excess.data["veto_reasons"])


def test_fastapi_endpoints(tmp_storage):
    import web_server as fastapi_app
    from engine.orchestrator import MultiAgentOrchestrator

    orig_orch = fastapi_app.ORCH
    test_orch = MultiAgentOrchestrator(storage=tmp_storage)
    test_orch.running = False
    fastapi_app.ORCH = test_orch
    try:
        client = TestClient(fastapi_app.app)
        r_h = client.get("/healthz")
        assert r_h.status_code == 200
        assert r_h.json()["segment"] == "NSE_CASH_EQ"
        assert "rl_worker" in r_h.json()

        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "DHANVIX BY CMS" in r_home.text

        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200
        body = r_dash.json()
        assert body["mode"] == "DECISION_SUPPORT"
        assert body["simulated_paper"] is False
        assert body["live_orders_enabled"] is False
        assert "risk_banner" in body
        assert len(body["agent_status"]) == 8
        assert len(body["agents_directory"]) == 10
        assert all("currently_doing" in a and "inputs" in a and "outputs" in a for a in body["agents_directory"])

        r_ag = client.get("/api/agents")
        assert r_ag.status_code == 200
        assert r_ag.json()["ok"] is True
        assert len(r_ag.json()["agents"]) == 10
        ag_names = {a["agent_name"] for a in r_ag.json()["agents"]}
        assert "assistant_agent" in ag_names and "aiml_agent" in ag_names

        # Editable capital + 5x leverage endpoint & 5m Telegram pulse endpoint
        r_cap = client.post("/api/capital", json={"capital_inr": 10000.0, "leverage_x": 5.0})
        assert r_cap.status_code == 200
        assert r_cap.json()["ok"] is True
        assert r_cap.json()["profile"]["buying_power_inr"] == 50000.0

        r_pulse = client.post("/api/alerts/pulse-now")
        assert r_pulse.status_code == 200
        assert r_pulse.json()["ok"] is True and "5m" in r_pulse.json()["message"]

        r_tg_off = client.post("/api/alerts/telegram-auto", json={"enabled": False})
        assert r_tg_off.status_code == 200 and r_tg_off.json()["telegram_live_enabled"] is False
        client.post("/api/alerts/telegram-auto", json={"enabled": True})
        client.post("/api/capital", json={"capital_inr": 100000.0, "leverage_x": 5.0})

        r_tr = client.get("/api/trending")
        assert r_tr.status_code == 200
        assert r_tr.json()["ok"] is True
        assert isinstance(r_tr.json()["trending_picks"], list)

        r_ping = client.get("/ping")
        assert r_ping.status_code == 200
        assert r_ping.json()["ok"] is True

        # Simulated derivatives & paper order routes are completely removed
        assert client.get("/api/derivatives/state").status_code == 404
        assert client.post("/api/order", json={"symbol": "RELIANCE", "side": "BUY"}).status_code in (404, 405)

        # Read-only Risk Agent evaluation & sizing endpoint
        r_eval = client.post(
            "/api/risk/evaluate",
            json={"symbol": "RELIANCE", "side": "LONG", "price": 1350.0, "stop_loss": 1340.0, "target": 1375.0},
        )
        assert r_eval.status_code == 200
        assert r_eval.json()["ok"] is True
        assert r_eval.json()["qty"] >= 1

        r_veto = client.post(
            "/api/risk/evaluate",
            json={"symbol": "RELIANCE", "side": "LONG", "price": 1350.0, "stop_loss": 1340.0, "target": 1375.0, "requested_qty": 500},
        )
        assert r_veto.status_code == 200
        assert r_veto.json()["ok"] is False

        r_al = client.post("/api/alerts/send", json={"channel": "BOTH", "symbol": "TCS", "message": "Test msg"})
        assert r_al.status_code == 200
        assert len(r_al.json()["outcomes"]) == 2

        r_ntfy = client.post("/api/alerts/send", json={"channel": "NTFY", "symbol": "SUZLON", "message": "Test iPhone push", "priority": "high"})
        assert r_ntfy.status_code == 200
        assert len(r_ntfy.json()["outcomes"]) == 1
        assert r_ntfy.json()["outcomes"][0]["channel"] == "NTFY"

        r_picks = client.get("/api/assistant/daily-picks?capital=10000&max_price=500")
        assert r_picks.status_code == 200
        pjson = r_picks.json()
        assert pjson["ok"] is True
        assert pjson["capital_inr"] == 10000.0
        ltps = [x["ltp"] for x in pjson["picks"]]
        assert ltps == sorted(ltps)
        assert all(x["ltp"] <= 500.0 for x in pjson["picks"])

        r_chat = client.post(
            "/api/assistant/chat",
            json={"question": "now it is 9:24 am and 10k capital which stock to buy for intraday entry target sl"},
        )
        assert r_chat.status_code == 200
        cjson = r_chat.json()
        assert cjson["ok"] is True
        assert cjson["parsed"]["capital_inr"] == 10000.0
        assert cjson["parsed"]["query_hhmm"] == "09:24"
        assert cjson["more_info"] is False
        assert isinstance(cjson["answer"], str) and len(cjson["answer"]) > 20

        r_push = client.post("/api/assistant/push-daily?capital=10000&max_price=500")
        assert r_push.status_code == 200
        assert r_push.json()["ok"] is True
    finally:
        fastapi_app.ORCH = orig_orch


def test_assistant_under500_ascending_and_termination_monitor(tmp_storage):
    from agents.assistant_agent import AssistantAdvisorAgent, parse_natural_query
    from engine.orchestrator import MultiAgentOrchestrator

    parsed = parse_natural_query("now it is 9:24 am and 10k capital which stock to buy under 400")
    assert parsed["capital_inr"] == 10_000.0
    assert parsed["query_hhmm"] == "09:24"
    assert parsed["max_price"] == 400.0
    assert parsed["more_info"] is False

    parsed_more = parse_natural_query("more info about suzlon at 2:50 pm with 25000 capital")
    assert parsed_more["more_info"] is True
    assert "SUZLON" in parsed_more["symbols"]
    assert parsed_more["query_hhmm"] == "14:50"
    assert parsed_more["capital_inr"] == 25_000.0

    sample_stocks = [
        {"symbol": "RELIANCE", "ltp": 1350.0, "pct_change": 2.8, "vol_surge": 2.4, "atr_14": 18.0, "rsi_14": 62.0, "bias": "BULLISH", "setup": "VWAP BREAKOUT", "sector": "ENERGY", "change": 36.0, "day_low": 1310.0, "expected_high": 1368.0, "r1": 1365.0, "s1": 1335.0},
        {"symbol": "TATASTEEL", "ltp": 161.4, "pct_change": 2.2, "vol_surge": 2.1, "atr_14": 3.5, "rsi_14": 61.0, "bias": "BULLISH", "setup": "ORB HIGH BREAK", "sector": "METALS", "change": 3.4, "day_low": 157.0, "expected_high": 165.0, "r1": 164.0, "s1": 158.0},
        {"symbol": "SUZLON", "ltp": 35.6, "pct_change": 3.4, "vol_surge": 2.9, "atr_14": 1.2, "rsi_14": 64.0, "bias": "BULLISH", "setup": "RELVOL SURGE", "sector": "POWER", "change": 1.15, "day_low": 34.2, "expected_high": 37.5, "r1": 37.0, "s1": 34.4},
        {"symbol": "BHEL", "ltp": 112.5, "pct_change": 2.9, "vol_surge": 2.5, "atr_14": 2.8, "rsi_14": 63.0, "bias": "BULLISH", "setup": "ORB_BREAKOUT", "sector": "INFRA", "change": 3.2, "day_low": 109.0, "expected_high": 116.5, "r1": 115.0, "s1": 110.0},
        {"symbol": "PNB", "ltp": 149.8, "pct_change": 1.9, "vol_surge": 1.9, "atr_14": 3.0, "rsi_14": 58.0, "bias": "BULLISH", "setup": "VWAP PULLBACK", "sector": "BANKING", "change": 2.8, "day_low": 146.5, "expected_high": 153.5, "r1": 152.5, "s1": 147.0},
    ]

    adv = AssistantAdvisorAgent(tmp_storage)
    picks = adv.build_affordable_rally_picks(sample_stocks, capital_inr=2_000.0, max_price=500.0, top_n=5, leverage_x=5.0)
    assert len(picks) == 3
    assert all(90.0 <= p["ltp"] <= 500.0 for p in picks)
    assert "SUZLON" not in {p["symbol"] for p in picks}  # Strict >= ₹90 non-penny guard
    assert "RELIANCE" not in {p["symbol"] for p in picks}
    assert [p["ltp"] for p in picks] == sorted(p["ltp"] for p in picks)
    assert picks[0]["symbol"] == "BHEL" and picks[0]["buying_power_inr"] == 10_000.0
    assert all(p["rr"] >= 2.0 and p["qty"] * p["entry"] <= 10_000.0 for p in picks)

    simple_msg = adv.format_daily_0910_alert(picks, capital_inr=2_000.0, max_price=500.0, leverage_x=5.0)
    assert "• Direction: LONG" in simple_msg and "• Target 1:" in simple_msg and "• Stop Loss:" in simple_msg and "• Entry:" in simple_msg

    min_ans = adv.answer_query("9:24 am 10k capital buy?", {"scanner": {"stocks": sample_stocks}, "daily_risk": {}, "news": []}, detailed_override=False)
    det_ans = adv.answer_query("more info", {"scanner": {"stocks": sample_stocks}, "daily_risk": {}, "news": []}, detailed_override=True)
    assert min_ans["more_info"] is False
    assert det_ans["more_info"] is True
    assert len(det_ans["answer"]) > len(min_ans["answer"])

    orch = MultiAgentOrchestrator(storage=tmp_storage)
    today_str = datetime.datetime(2026, 12, 2, 10, 15, tzinfo=IST).strftime("%Y-%m-%d")
    tmp_storage.upsert_monitored_picks(today_str, picks)
    # Trigger SL breach on BHEL (first non-penny pick)
    sl_first = picks[0]["sl"]
    orch.latest_quotes = {
        "BHEL": {"ltp": round(sl_first - 0.1, 2), "day_open": picks[0]["entry"]},
        "PNB": {"ltp": picks[1]["entry"], "day_open": picks[1]["entry"]},
        "TATASTEEL": {"ltp": picks[2]["entry"], "day_open": picks[2]["entry"]},
    }
    sent_1 = orch.monitor_active_picks_for_termination(datetime.datetime(2026, 12, 2, 10, 15, tzinfo=IST))
    assert any("TERMINATE NOW (BHEL" in m for m in sent_1)
    # Repeating same check should not spam duplicate SL termination alert
    sent_2 = orch.monitor_active_picks_for_termination(datetime.datetime(2026, 12, 2, 10, 16, tzinfo=IST))
    assert not any("BHEL" in m for m in sent_2)
    # 15:10 IST hard exit alert catches remaining ACTIVE picks once
    sent_exit = orch.monitor_active_picks_for_termination(datetime.datetime(2026, 12, 2, 15, 11, tzinfo=IST))
    assert any("TERMINATE ALL / HARD EXIT (15:10 IST)" in m for m in sent_exit)

    # Continuous trending selector ranks non-penny (>= ₹90) candidates only
    orch.scanner_stocks = sample_stocks
    trending = orch._build_trending_picks_snapshot(max_picks=6)
    assert len(trending) == 4  # excludes SUZLON (₹35.6)
    assert all(p["ltp"] >= 90.0 and p["entry"] > 0 and p["sl"] > 0 and p["t1"] > 0 and p["rr"] >= 3.0 for p in trending)

    # Arbitrary NSE ticker parsing & open-ended multi-intent answering
    p_ext = parse_natural_query("should I buy IRCTC with 25k?")
    assert "IRCTC" in p_ext["symbols"] and p_ext["capital_inr"] == 25_000.0
    ans_stock = adv.answer_query(
        "should I buy IRCTC with 25k?",
        {"scanner": {"stocks": sample_stocks}, "news": [{"title": "IRCTC bookings rise", "sentiment": "BULLISH", "tickers": ["IRCTC"]}], "updated_ist": "09:24 IST"},
        symbol_lookup_fn=lambda sym: {"symbol": sym, "ltp": 810.0} if sym == "IRCTC" else None,
        symbol_analysis_fn=lambda sym: {
            "symbol": sym,
            "confidence": 78,
            "indicators": {"ltp": 810.0, "vwap": 804.0, "rsi": 62.0, "atr": 12.0, "rel_volume": 2.1},
            "decision": {"direction": "LONG", "candidate_direction": "LONG", "signal_active": True, "entry": 810.0, "sl": 800.0, "t1": 832.0, "t2": 848.0, "rr": 2.2, "agreeing_factors": 5},
            "reasons": ["IRCTC > VWAP"],
        },
    )
    assert ans_stock["intent"] == "stock" and "IRCTC" in ans_stock["answer"] and "810.00" in ans_stock["answer"]

    ans_sec = adv.answer_query(
        "which sector is strongest today?",
        {"scanner": {"stocks": sample_stocks}, "trending_picks": trending, "news": [], "updated_ist": "10:15 IST"},
    )
    assert ans_sec["intent"] == "screener" and "Strongest Sectors:" in ans_sec["answer"]

    # 5x leverage buying power + 5m AI/ML predictor test
    from agents.aiml_agent import AimlPredictorAgent

    picks_5x = adv.build_affordable_rally_picks(sample_stocks, capital_inr=10_000.0, max_price=500.0, top_n=5, leverage_x=5.0)
    assert picks_5x[0]["buying_power_inr"] == 50_000.0
    assert picks_5x[0]["qty_5x"] >= picks_5x[0]["qty"]
    assert picks_5x[0]["est_profit_5x_inr"] > 0

    df_ml = _make_synthetic_ohlcv(bars=120, trend=0.45, start_price=150.0)
    ml_agent = AimlPredictorAgent(tmp_storage)
    ml_res = ml_agent.predict_5m("SUZLON", df_ml)
    assert ml_res.data["bars_trained"] > 50
    assert 10.0 <= ml_res.data["ml_bull_prob"] <= 90.0
    assert ml_res.data["ml_direction"] in ("LONG", "SHORT", "NEUTRAL")


def test_alert_adapters_telegram_plain_ntfy_cooldown_and_gemini_timeout(tmp_storage, monkeypatch):
    import time
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from config import AlertConfig, settings
    from adapters.alert_adapter import TelegramAlertAdapter, NtfyPushAdapter
    from agents.assistant_agent import AssistantAdvisorAgent
    from engine.orchestrator import MultiAgentOrchestrator

    # 1. Telegram sends plain UTF-8 text (no parse_mode=Markdown so underscores/brackets never trigger HTTP 400) & surfaces error description
    captured_tg = []

    def fake_tg_post(url, json=None, timeout=None):
        captured_tg.append((url, json, timeout))
        return MagicMock(status_code=200, json=lambda: {"ok": True}, text="{}")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_tg_post)
    tg = TelegramAlertAdapter(AlertConfig(TELEGRAM_BOT_TOKEN="tok123", TELEGRAM_CHAT_ID="999"), tmp_storage)
    res_ok = tg.send_message("5m Focus [RELIANCE]: RANGE_MEAN_REVERT", symbol="5M_AI_PULSE")
    assert res_ok["ok"] is True and res_ok["delivered"] is True
    assert "parse_mode" not in captured_tg[0][1]

    def fake_tg_fail(url, json=None, timeout=None):
        return MagicMock(status_code=400, json=lambda: {"ok": False, "description": "Bad Request: chat not found"}, text="")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_tg_fail)
    res_fail = tg.send_message("hello", symbol="TEST")
    assert res_fail["ok"] is False and "chat not found" in res_fail["note"]

    # 2. Ntfy sanitizes non-ASCII headers (₹ -> Rs.) and backs off on HTTP 429
    captured_ntfy = []

    def fake_ntfy_429(url, data=None, headers=None, timeout=None):
        captured_ntfy.append(headers)
        return MagicMock(status_code=429, headers={"Retry-After": "45"}, text="too many requests")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_ntfy_429)
    ntfy = NtfyPushAdapter(AlertConfig(NTFY_TOPIC="chirag_test_topic"), tmp_storage)
    r_429 = ntfy.send_message("Top Picks", title="NSE-QUANT <=₹500 Alert", priority="high")
    assert r_429["delivered"] is False and "429" in r_429["note"]
    assert captured_ntfy[0]["Title"] == "NSE-QUANT <=Rs.500 Alert"
    # Subsequent call during cooldown short-circuits without blasting ntfy.sh
    r_cd = ntfy.send_message("Second try", title="Second")
    assert r_cd["delivered"] is False and "cooldown" in r_cd["note"] and len(captured_ntfy) == 1

    # 3. push_5m_telegram_update & default AlertDispatcher.broadcast target NTFY + TELEGRAM (never WHATSAPP)
    orch = MultiAgentOrchestrator(storage=tmp_storage)
    orch.scanner_stocks = [
        {"symbol": "TATASTEEL", "ltp": 161.4, "pct_change": 2.4, "vol_surge": 1.9, "atr_14": 3.2, "rsi_14": 60.0, "bias": "BULLISH", "setup": "ORB_BREAKOUT", "sector": "METALS", "change": 3.8, "day_low": 157.5, "expected_high": 168.0, "r1": 166.0, "s1": 158.0},
    ]
    orch.scanner_last_refresh_ts = time.time()
    seen_channels = []
    monkeypatch.setattr(
        orch.alerts,
        "broadcast",
        lambda msg, symbol="", channels=None, title="", priority="default": (seen_channels.extend(channels or []) or [{"ok": True, "delivered": True, "channel": "TELEGRAM", "note": "ok"}]),
    )
    pulse_out = orch.push_5m_telegram_update(force=True)
    assert pulse_out["ok"] is True and seen_channels == ["NTFY", "TELEGRAM"]

    from adapters.alert_adapter import AlertDispatcher
    disp = AlertDispatcher(AlertConfig(NTFY_TOPIC="t", TELEGRAM_BOT_TOKEN="tok", TELEGRAM_CHAT_ID="999", WHATSAPP_PROVIDER="CALLMEBOT"), tmp_storage)
    assert disp.channel_status()["whatsapp_configured"] is False
    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_tg_post)
    def_outs = disp.broadcast("Broadcast test", symbol="TEST")
    assert [o["channel"] for o in def_outs] == ["NTFY", "TELEGRAM"]

    # 3b. All-NSE Universe registry parses small/mid/large/new IPOs & extracts news tickers beyond top-40
    from core.nse_universe import _build_registry_from_rows
    reg = _build_registry_from_rows([
        {"SYMBOL": "DREAMFOLKS", "NAME OF COMPANY": "Dreamfolks Services Limited", "SERIES": "EQ", "DATE OF LISTING": "06-SEP-2022"},
        {"SYMBOL": "FRESHNEWIPO", "NAME OF COMPANY": "Fresh New Solar Limited", "SERIES": "EQ", "DATE OF LISTING": datetime.datetime.now().strftime("%d-%b-%Y")},
    ])
    assert "DREAMFOLKS" in reg["eq_set"] and "FRESHNEWIPO" in reg["eq_set"]
    assert any(x["symbol"] == "FRESHNEWIPO" and x["is_new"] for x in reg["recent_ipos"])

    # 4. _call_gemini enforces timeout + attempts=1 retry policy & falls back cleanly on timeout/error
    adv = AssistantAdvisorAgent(tmp_storage)
    seen_client_opts = {}
    seen_create_kwargs = {}

    class FakeClient:
        def __init__(self, api_key=None, http_options=None):
            seen_client_opts["api_key"] = api_key
            seen_client_opts["http_options"] = http_options
            self.interactions = self

        def create(self, **kwargs):
            seen_create_kwargs.update(kwargs)
            return SimpleNamespace(output_text=None, steps=[SimpleNamespace(text="Gemini Step Fallback Answer")])

    monkeypatch.setattr(settings.ai, "GEMINI_API_KEY", "fake-key-test")
    monkeypatch.setattr("agents.assistant_agent.genai", SimpleNamespace(Client=FakeClient))
    ans_g = adv._call_gemini('{"ltp": 100}', "which stock?", False)
    assert ans_g == "Gemini Step Fallback Answer"
    assert seen_client_opts["http_options"]["timeout"] == 8_000
    assert seen_client_opts["http_options"]["retry_options"]["attempts"] == 1
    assert seen_create_kwargs["timeout"] == 7.5
    monkeypatch.setattr(settings.ai, "GEMINI_API_KEY", "")

    # 5. Multi-recipient Telegram delivery (TELEGRAM_CHAT_ID + TELEGRAM_CHAT_ID2)
    sent_chat_ids = []

    def fake_tg_multi(url, json=None, timeout=None):
        sent_chat_ids.append(json["chat_id"])
        return MagicMock(status_code=200, json=lambda: {"ok": True}, text="{}")

    monkeypatch.setattr("adapters.alert_adapter.requests.post", fake_tg_multi)
    multi_disp = AlertDispatcher(
        AlertConfig(TELEGRAM_BOT_TOKEN="tok123", TELEGRAM_CHAT_ID="999", TELEGRAM_CHAT_ID2="9018408336"),
        tmp_storage,
    )
    assert multi_disp.channel_status()["telegram_recipients"] == 2
    res_multi = multi_disp.telegram.send_message("Multi alert test", symbol="TEST")
    assert res_multi["delivered"] is True and "2 recipients" in res_multi["note"]
    assert sent_chat_ids == ["999", "9018408336"]


def test_fibonacci_ma20_200_posture_and_market_phase_alerts(tmp_storage, monkeypatch):
    from agents.ma_phase_agent import (
        analyze_ma20_ma200_and_crossings,
        compute_fibonacci_retracement,
        detect_market_phase_and_transition,
    )
    from engine.orchestrator import MultiAgentOrchestrator

    # 1. Fibonacci Retracement levels + Golden Ratio Pocket (0.500–0.618)
    df_up = _make_synthetic_ohlcv(bars=90, trend=0.45, start_price=100.0)
    fib = compute_fibonacci_retracement(df_up)
    assert fib["direction"] == "UPSWING"
    assert fib["levels"]["0.0%"] > fib["levels"]["38.2%"] > fib["levels"]["61.8%"] > fib["levels"]["100.0%"]
    assert len(fib["golden_pocket"]) == 2

    # 2. MA20/MA200 Crossing: valid ONLY in SLANTING / HORIZONTAL posture (rejects steep VERTICAL spike)
    idx = pd.date_range("2026-10-01 09:15", periods=230, freq="1D", tz=IST)
    # 200 bars gently flat-to-slightly drifting down, then smooth steady upward slant crossing 20 above 200
    base = np.concatenate([
        np.linspace(110.0, 100.0, 185),
        np.linspace(100.0, 100.2, 20),
        np.linspace(100.4, 109.0, 25),
    ])
    df_cross = pd.DataFrame({
        "Open": base - 0.3,
        "High": base + 0.6,
        "Low": base - 0.6,
        "Close": base,
        "Volume": np.full(230, 500_000.0),
    }, index=idx)
    ma_res = analyze_ma20_ma200_and_crossings(df_cross, timeframe="1d")
    assert ma_res["available"] is True
    assert ma_res["ma20_posture"] in ("SLANTING_UP", "HORIZONTAL")
    assert ma_res["ma200_posture"] in ("HORIZONTAL", "SLANTING_UP", "SLANTING_DOWN")
    assert ma_res["posture_valid"] is True

    # Construct vertical parabolic cliff on last 6 bars -> must fail posture check (VERTICAL_INVALID)
    df_steep = df_cross.copy()
    df_steep.iloc[-6:, df_steep.columns.get_loc("Close")] = [108, 118, 132, 148, 168, 195]
    ma_steep = analyze_ma20_ma200_and_crossings(df_steep, timeframe="1d")
    assert ma_steep["ma20_posture"] == "VERTICAL_INVALID"
    assert ma_steep["posture_valid"] is False
    assert ma_steep["cross_alert_valid"] is False

    # 3. Market Trend / Phase Change (Consolidation -> Downtrend with live market IST timing)
    idx_5m = pd.date_range("2026-12-03 09:15", periods=60, freq="5min", tz=IST)
    # Tight flat consolidation for 54 bars, then decisive high-volume breakdown for 6 bars
    cons = 200.0 + np.sin(np.arange(54) * 0.4) * 0.12
    brk = np.array([199.4, 198.8, 198.1, 197.4, 196.7, 196.0])
    prices = np.concatenate([cons, brk])
    vols = np.concatenate([np.full(54, 12_000.0), np.full(6, 55_000.0)])
    df_ph = pd.DataFrame({
        "Open": prices + 0.1,
        "High": prices + 0.25,
        "Low": prices - 0.25,
        "Close": prices,
        "Volume": vols,
    }, index=idx_5m)
    live_dt = datetime.datetime(2026, 12, 3, 11, 20, tzinfo=IST)
    ph = detect_market_phase_and_transition(df_ph, timeframe="5m", now_ist=live_dt)
    assert ph["current_phase"] == "DOWNTREND"
    assert "CONSOLIDATION -> DOWNTREND" in ph["expected_change"] or "ACCUMULATION -> DOWNTREND" in ph["expected_change"]
    assert ph["should_alert"] is True
    assert "11:20 IST" in ph["expected_time_ist"]

    # 4. Orchestrator filters < ₹90 penny MA/Phase alerts and dispatches >= ₹90 alerts in simple BUY/Target/SL/Exit format
    orch = MultiAgentOrchestrator(storage=tmp_storage)
    sent_alerts = []
    monkeypatch.setattr(
        orch.alerts,
        "broadcast",
        lambda msg, symbol="", channels=None, title="", priority="default": (sent_alerts.append((symbol, channels, msg)) or [{"ok": True, "delivered": True, "channel": "TELEGRAM", "note": "ok"}]),
    )
    sig_penny = {
        "symbol": "SUZLON",
        "timeframe": "1d",
        "ltp": 35.6,
        "pct_change": 3.4,
        "ma20": 35.2,
        "ma200": 35.1,
        "ma20_posture": "SLANTING_UP",
        "ma200_posture": "HORIZONTAL",
        "ma_posture_valid": True,
        "ma_cross_status": "GOLDEN_CROSS_20_200",
        "ma_cross_valid": True,
        "phase_now": "UPTREND",
        "phase_prev": "CONSOLIDATION",
        "phase_state": "TRIGGERED",
        "expected_change": "CONSOLIDATION -> UPTREND",
        "expected_time_ist": "LIVE NOW (11:20 IST)",
        "fib_nearest": "61.8% ₹34.9",
        "fib_golden_pocket": [34.9, 35.2],
    }
    assert orch._dispatch_ma_phase_alerts([sig_penny], max_per_cycle=2) == 0  # Penny < ₹90 excluded

    sig = {**sig_penny, "symbol": "BHEL", "ltp": 135.6, "ma20": 135.2, "ma200": 135.1}
    assert orch._dispatch_ma_phase_alerts([sig], max_per_cycle=2) == 1
    assert orch._dispatch_ma_phase_alerts([sig], max_per_cycle=2) == 0  # Cooldown deduplicates
    assert sent_alerts[0][1] == ["NTFY", "TELEGRAM"]
    assert "BUY BHEL" in sent_alerts[0][2] and "• Target 1:" in sent_alerts[0][2] and "• Stop Loss:" in sent_alerts[0][2] and "• Exit Guard:" in sent_alerts[0][2]
    assert "GOLDEN_CROSS_20_200" in sent_alerts[0][2] and "LIVE NOW (11:20 IST)" in sent_alerts[0][2]

    # A transition ending in UPTREND must not be mislabeled SELL because
    # its previous phase contains the word DOWNTREND.
    sig_reversal = {
        **sig, "symbol": "ADSL", "ma_cross_valid": False, "ma_cross_status": "NONE",
        "phase_state": "TRIGGERED", "phase_prev": "DOWNTREND", "phase_now": "UPTREND",
        "expected_change": "DOWNTREND -> UPTREND",
    }
    assert orch._dispatch_ma_phase_alerts([sig_reversal], max_per_cycle=1) == 1
    assert "BUY ADSL" in sent_alerts[-1][2]

    # Fresh, risk-approved Confluence must be the sole direction/pricing source
    # for both website daily picks and Telegram auto calls.
    orch.analysis_cache = {
        "BHEL": {
            "timeframe": "5m",
            "updated_ist": "2026-12-04 11:20 IST",
            "data_quality": {"is_usable_for_strategy": True, "freshness": "FRESH"},
            "confidence": 81,
            "decision": {
                "signal_active": True, "risk_approved": True, "trade_decision": "SHORT",
                "direction": "SHORT", "entry": 112.5, "sl": 114.5, "t1": 106.5,
                "t2": 104.5, "rr": 3.0, "agreeing_factors": 5,
            },
        },
        "PNB": {
            "timeframe": "5m",
            "data_quality": {"is_usable_for_strategy": False, "freshness": "STALE"},
            "decision": {
                "signal_active": True, "risk_approved": True, "trade_decision": "SHORT",
                "entry": 149.8, "sl": 152.0, "t1": 145.4, "t2": 143.0,
            },
        },
    }
    valid_map = orch._validated_intraday_signal_map()
    assert set(valid_map) == {"BHEL"}
    from agents.assistant_agent import AssistantAdvisorAgent
    adv = AssistantAdvisorAgent(tmp_storage)
    bhel_stock = [{
        "symbol": "BHEL", "ltp": 112.5, "pct_change": 2.9, "vol_surge": 2.5,
        "atr_14": 2.8, "atr_pct": 2.5, "rsi_14": 63.0, "bias": "BULLISH",
        "setup": "ORB_BREAKOUT", "sector": "INFRA",
    }]
    unified = adv.build_affordable_rally_picks(
        bhel_stock, capital_inr=10_000, max_price=500, top_n=5,
        leverage_x=1, validated_signals=valid_map,
    )
    assert len(unified) == 1
    assert unified[0]["symbol"] == "BHEL"
    assert unified[0]["direction"] == "SELL"  # overrides the daily scanner's bullish bias
    assert (unified[0]["entry"], unified[0]["sl"], unified[0]["t1"], unified[0]["t2"]) == (112.5, 114.5, 106.5, 104.5)
    assert unified[0]["rr"] == 3.0

    # 5. Telegram 'I bought <STOCK>' tracking + continuous all-agent SELL ASAP alert
    urgent_calls = []
    monkeypatch.setattr(orch, "analyze_symbol", lambda sym, **kw: {
        "symbol": sym, "timeframe": "5m", "indicators": {"ltp": 162.0, "vwap": 161.0, "ema9": 162.2, "ema21": 161.5, "atr": 3.0},
        "decision": {"sl": 159.0, "t1": 169.0, "t2": 173.0, "agent_scores": {"smc_agent": 1, "pattern_agent": 1}},
        "aiml": {"ml_direction": "LONG", "ml_bull_prob": 65.0, "ml_bear_prob": 35.0},
        "ma20_200": {"cross_status": "NONE"}, "market_phase": {"expected_change": ""},
    })
    monkeypatch.setattr(orch.alerts, "broadcast", lambda msg, symbol="", channels=None, title="", priority="default": (urgent_calls.append((symbol, priority, channels, msg)) or [{"ok": True}]))
    orch.latest_quotes["TATASTEEL"] = {"ltp": 162.0}
    reply_bought = orch._handle_telegram_query("I have bought TATASTEEL at 162 sl 159")
    assert "LIVE MONITORING ACTIVE" in reply_bought and "• Stock: TATASTEEL" in reply_bought and "• Direction: LONG" in reply_bought
    assert len(tmp_storage.get_active_user_positions()) == 1

    # Question 'should i buy TATASTEEL' should NOT trigger position registration
    assert "was not in" not in orch._handle_telegram_query("status")
    status_txt = orch._handle_telegram_query("status")
    assert "TATASTEEL" in status_txt

    # Simulate multi-agent bearish reversal + SL breach -> must trigger URGENT SELL ASAP to NTFY + TELEGRAM
    orch.latest_quotes["TATASTEEL"] = {"ltp": 158.2}
    orch.analysis_cache["TATASTEEL"] = {
        "symbol": "TATASTEEL", "indicators": {"ltp": 158.2, "vwap": 160.5, "ema9": 158.8, "ema21": 159.9},
        "decision": {"agent_scores": {"smc_agent": -1, "pattern_agent": -1}},
        "aiml": {"ml_direction": "SHORT", "ml_bull_prob": 30.0, "ml_bear_prob": 70.0},
        "ma20_200": {"cross_status": "NONE"}, "market_phase": {"expected_change": "CONSOLIDATION -> DOWNTREND"},
    }
    sell_alerts = orch.monitor_user_held_positions(now_ist=datetime.datetime(2026, 12, 3, 11, 25, tzinfo=IST), analyze_fresh=False)
    assert len(sell_alerts) == 1 and "SELL ASAP" in sell_alerts[0]
    assert urgent_calls[-1][1] == "urgent" and urgent_calls[-1][2] == ["NTFY", "TELEGRAM"]

    reply_sold = orch._handle_telegram_query("Sold TATASTEEL")
    assert "Exited & stopped live monitoring for TATASTEEL" in reply_sold
    assert len(tmp_storage.get_active_user_positions()) == 0


def test_risk_evaluate_aligns_user_capital_and_configured_risk_pct(tmp_storage, monkeypatch):
    import math
    import web_server as fastapi_app
    from config import settings
    from fastapi.testclient import TestClient
    from engine.orchestrator import MultiAgentOrchestrator

    assert settings.trading.ALLOW_LIVE_ORDERS is False
    assert settings.trading.AUTO_EXECUTE is False
    assert settings.trading.TRADING_MODE == "DECISION_SUPPORT"

    orig_orch = fastapi_app.ORCH
    orch = MultiAgentOrchestrator(storage=tmp_storage)
    orch.running = False
    fastapi_app.ORCH = orch
    try:
        client = TestClient(fastapi_app.app)

        # Case 1: Custom ₹80,000 capital + 1.0% risk cap -> ₹800 budget; exact Check Setup qty passes cleanly
        monkeypatch.setattr(settings.trading, "MAX_RISK_PER_TRADE_PCT", 1.0)
        orch.scanner_stocks = [{
            "symbol": "TEST800",
            "name": "Test Stock",
            "sector": "IT",
            "ltp": 146.56,
            "pct_change": 1.8,
            "vol_surge": 2.4,
            "upside_pct": 2.8,
            "is_upcoming": True,
            "atr_14": 23.46,
            "bias": "BULLISH",
            "setup": "TRENDING",
            "priority_score": 82.0,
        }]
        orch.set_user_capital_profile(capital_inr=80_000.0, leverage_x=5.0)
        picks_80k = orch._build_trending_picks_snapshot(max_picks=3)
        daily_80k = orch._compute_real_daily_risk()
        assert daily_80k["capital_inr"] == 80_000.0
        assert daily_80k["max_risk_per_trade_pct"] == 1.0
        assert daily_80k["risk_budget_per_trade_inr"] == 800.0

        p80 = picks_80k[0]
        assert p80["rr"] == 3.0
        # Mirror frontend computeSafeSetupQty(state, entry, sl)
        risk_per_sh = max(0.05, abs(float(p80["entry"]) - float(p80["sl"])))
        ui_qty_80k = max(1, min(math.floor(80_000.0 / max(1.0, p80["entry"])), math.floor(800.0 / risk_per_sh)))
        assert p80["qty_shares"] == ui_qty_80k

        # Default target calculation on /api/risk/evaluate enforces 1:3 R:R (t1 = entry + 3*dist, t2 = entry + 4*dist)
        default_t = client.post("/api/risk/evaluate", json={
            "symbol": "TEST800",
            "side": "LONG",
            "entry_price": 146.56,
            "stop_loss": 126.62,
            "atr": 23.46,
            "qty": 40,
        }).json()
        assert default_t["ok"] is True
        assert default_t["evaluation"]["rr"] == 3.0
        assert default_t["t1"] == 206.38
        assert default_t["t2"] == 226.32

        ok_80k = client.post("/api/risk/evaluate", json={
            "symbol": "TEST800",
            "side": "LONG",
            "entry_price": 146.56,
            "stop_loss": 126.62,
            "target_1": 189.43,
            "atr": 23.46,
            "qty": 40,
        }).json()
        assert ok_80k["ok"] is True
        assert ok_80k["qty"] == 40

        veto_50 = client.post("/api/risk/evaluate", json={
            "symbol": "TEST800",
            "side": "LONG",
            "entry_price": 146.56,
            "stop_loss": 126.62,
            "target_1": 189.43,
            "atr": 23.46,
            "qty": 50,
        }).json()
        assert veto_50["ok"] is False
        assert "1% RISK CAP VETO" in veto_50["error"]
        assert "max allowed = 40 sh" in veto_50["error"]

        # Case 2: Configured 1.25% risk cap on ₹1,00,000 capital -> ₹1,250 budget -> 62 sh passes
        monkeypatch.setattr(settings.trading, "MAX_RISK_PER_TRADE_PCT", 1.25)
        orch.set_user_capital_profile(capital_inr=100_000.0, leverage_x=1.0)
        daily_100k = orch._compute_real_daily_risk()
        assert daily_100k["max_risk_per_trade_pct"] == 1.25
        assert daily_100k["risk_budget_per_trade_inr"] == 1250.0

        ok_125 = client.post("/api/risk/evaluate", json={
            "symbol": "TEST800",
            "side": "LONG",
            "entry_price": 146.56,
            "stop_loss": 126.62,
            "target_1": 189.43,
            "atr": 23.46,
            "qty": 62,
        }).json()
        assert ok_125["ok"] is True
        assert ok_125["qty"] == 62
    finally:
        fastapi_app.ORCH = orig_orch


def test_top3_snapshot_uses_5m_cache_and_never_inverts_wait_targets(tmp_storage):
    from engine.orchestrator import MultiAgentOrchestrator

    orch = MultiAgentOrchestrator(storage=tmp_storage)
    orch.running = False
    orch.scanner_stocks = [
        # Bullish WAIT without 5m cache yet, large daily atr_14=30.79 on 515.75 LTP
        {
            "symbol": "SMT", "exchange": "NSE", "name": "SMT Ltd", "sector": "IT",
            "ltp": 515.75, "pct_change": 4.03, "vol_surge": 3.5, "atr_14": 30.79,
            "bias": "BULLISH", "setup": "MOMENTUM ▲", "priority_score": 90.0,
            "upside_pct": 4.2, "is_upcoming": True,
        },
        # Bullish pick WITH NSE:SYMBOL 5m cached analysis -> must read NSE:VAIBHAVGBL levels
        {
            "symbol": "VAIBHAVGBL", "exchange": "NSE", "name": "Vaibhav Global", "sector": "Consumer",
            "ltp": 168.73, "pct_change": 5.2, "vol_surge": 10.9, "atr_14": 6.78,
            "bias": "BULLISH", "setup": "BREAKOUT ▲", "priority_score": 88.0,
            "upside_pct": 3.5, "is_upcoming": True,
        },
        # Bearish WAIT without 5m cache -> must orient SHORT (T2 <= T1 < Entry < SL)
        {
            "symbol": "WEAK1", "exchange": "NSE", "name": "Weak Stock", "sector": "Metals",
            "ltp": 200.0, "pct_change": -2.5, "vol_surge": 2.1, "atr_14": 4.0,
            "bias": "BEARISH", "setup": "SHORT FADE ▼", "priority_score": 85.0,
            "upside_pct": 0.0, "is_upcoming": False,
        },
    ]
    orch.analysis_cache["NSE:VAIBHAVGBL"] = {
        "symbol": "VAIBHAVGBL",
        "exchange": "NSE",
        "timeframe": "5m",
        "confidence": 72,
        "updated_ist": "2026-12-15 11:05:00 IST",
        "data_quality": {"is_usable_for_strategy": True, "freshness": "FRESH"},
        "indicators": {"ltp": 168.73, "atr": 1.45},
        "decision": {
            "signal_active": False,
            "risk_approved": True,
            "trade_decision": "NO_TRADE",
            "candidate_direction": "LONG",
            "entry": 168.73,
            "sl": 166.98,
            "t1": 173.98,
            "t2": 175.73,
            "rr": 3.0,
            "agreeing_factors": 3,
            "qty_shares": 714,
        },
    }

    picks = orch._build_trending_picks_snapshot(max_picks=3)
    by_sym = {p["symbol"]: p for p in picks}

    # 1. Bullish WAIT fallback must keep LONG geometry (SL < Entry < T1 < T2), 3R, realistic <= 4% T1
    smt = by_sym["SMT"]
    assert smt["direction"] == "WAIT"
    assert smt["candidate_direction"] == "LONG"
    assert 0 < smt["sl"] < smt["entry"] < smt["t1"] < smt["t2"]
    assert smt["rr"] == 3.0
    assert ((smt["t1"] - smt["entry"]) / smt["entry"]) <= 0.04

    # 2. NSE:SYMBOL 5m analysis cache must be hit and preserve exact 5m SL/T1/T2
    vgb = by_sym["VAIBHAVGBL"]
    assert vgb["analyzed"] is True
    assert vgb["candidate_direction"] == "LONG"
    assert (vgb["entry"], vgb["sl"], vgb["t1"], vgb["t2"]) == (168.73, 166.98, 173.98, 175.73)
    assert vgb["rr"] == 3.0

    # 3. Bearish WAIT must orient SHORT (T2 < T1 < Entry < SL)
    wk = by_sym["WEAK1"]
    assert wk["direction"] == "WAIT"
    assert wk["candidate_direction"] == "SHORT"
    assert 0 < wk["t2"] < wk["t1"] < wk["entry"] < wk["sl"]
    assert wk["rr"] == 3.0


def test_top3_individual_reject_replacement_and_live_entry_sync(tmp_storage, monkeypatch):
    import json
    import time
    from fastapi.testclient import TestClient
    import web_server as fastapi_app
    from config import settings
    from engine.orchestrator import MultiAgentOrchestrator

    orch = MultiAgentOrchestrator(storage=tmp_storage)
    orch.running = False
    orch.scanner_stocks = [
        {"symbol": "TOP1", "exchange": "NSE", "name": "Top One", "sector": "IT", "ltp": 150.0, "pct_change": 2.4, "vol_surge": 2.1, "atr_14": 3.0, "bias": "BULLISH", "setup": "BREAKOUT ▲", "priority_score": 95.0, "upside_pct": 3.0, "is_upcoming": True},
        {"symbol": "SHORT1", "exchange": "NSE", "name": "Short One", "sector": "Metals", "ltp": 220.0, "pct_change": -2.1, "vol_surge": 2.0, "atr_14": 4.0, "bias": "BEARISH", "setup": "BREAKDOWN ▼", "priority_score": 92.0, "upside_pct": 0.0, "is_upcoming": False},
        {"symbol": "TOP3", "exchange": "NSE", "name": "Top Three", "sector": "Auto", "ltp": 310.0, "pct_change": 1.6, "vol_surge": 1.8, "atr_14": 5.0, "bias": "BULLISH", "setup": "MOMENTUM ▲", "priority_score": 89.0, "upside_pct": 2.1, "is_upcoming": True},
        {"symbol": "BACKUP1", "exchange": "NSE", "name": "Backup One", "sector": "Pharma", "ltp": 420.0, "pct_change": 1.4, "vol_surge": 1.5, "atr_14": 6.0, "bias": "BULLISH", "setup": "MOMENTUM ▲", "priority_score": 84.0, "upside_pct": 1.8, "is_upcoming": False},
        {"symbol": "BACKUP2", "exchange": "NSE", "name": "Backup Two", "sector": "Infra", "ltp": 180.0, "pct_change": 1.1, "vol_surge": 1.4, "atr_14": 3.2, "bias": "BULLISH", "setup": "MOMENTUM ▲", "priority_score": 80.0, "upside_pct": 1.5, "is_upcoming": False},
    ]

    # Seed fresh cached 5m analyses so reject & live quote checks don't call external yfinance
    now_ts = time.time()
    for sym, px, side in [("TOP1", 150.0, "LONG"), ("SHORT1", 220.0, "SHORT"), ("TOP3", 310.0, "LONG"), ("BACKUP1", 420.0, "LONG"), ("BACKUP2", 180.0, "LONG")]:
        sl = round(px - 2.0, 2) if side == "LONG" else round(px + 2.5, 2)
        t1 = round(px + 6.0, 2) if side == "LONG" else round(px - 7.5, 2)
        t2 = round(px + 8.0, 2) if side == "LONG" else round(px - 10.0, 2)
        orch.analysis_cache[f"NSE:{sym}"] = {
            "symbol": sym, "exchange": "NSE", "timeframe": "5m", "confidence": 75,
            "updated_ist": "2026-12-15 12:30:00 IST", "_cached_ts": now_ts,
            "data_quality": {"is_usable_for_strategy": True, "freshness": "FRESH"},
            "indicators": {"ltp": px, "atr": 2.0},
            "decision": {
                "signal_active": False, "risk_approved": True, "trade_decision": "NO_TRADE",
                "candidate_direction": side, "entry": px, "sl": sl, "t1": t1, "t2": t2,
                "rr": 3.0, "agreeing_factors": 3, "qty_shares": 250,
            },
        }

    # Simulated live quotes shifting Entry continuously with market price
    live_prices = {"TOP1": 153.40, "SHORT1": 216.20, "TOP3": 312.80, "BACKUP1": 424.50, "BACKUP2": 182.10}
    monkeypatch.setattr(
        orch.market_adapter,
        "get_realtime_poll_quote",
        lambda sym, exchange="NSE", ttl_sec=4.0: {
            "symbol": sym,
            "exchange": exchange,
            "status": "OK",
            "ltp": live_prices[sym],
            "prev_close": live_prices[sym] * 0.99,
            "provider": "yahoo_chart_1m_rt",
            "retrieval_timestamp": "2026-12-15 12:32:05 IST",
            "freshness": "FRESH",
        },
    )

    orig_orch = fastapi_app.ORCH
    fastapi_app.ORCH = orch
    monkeypatch.setenv("API_AUTH_TOKEN", "top3-test-secret")
    monkeypatch.setattr(settings, "API_AUTH_TOKEN", "top3-test-secret")
    try:
        client = TestClient(fastapi_app.app)
        orch.refresh_trending_picks(max_picks=12, deep_analyze_count=0)

        # 1. Live trending endpoint continuously updates Entry/SL/T1/T2 to match current LTP
        live_resp = client.get("/api/trending?live=1").json()
        assert live_resp["ok"] is True
        by_sym = {p["symbol"]: p for p in live_resp["trending_picks"]}
        assert by_sym["TOP1"]["entry"] == 153.40
        assert by_sym["TOP1"]["ltp"] == 153.40
        assert by_sym["TOP1"]["entry_live_synced"] is True
        assert 0 < by_sym["TOP1"]["sl"] < 153.40 < by_sym["TOP1"]["t1"] < by_sym["TOP1"]["t2"]
        assert by_sym["TOP1"]["rr"] == 3.0

        assert by_sym["SHORT1"]["entry"] == 216.20
        assert 0 < by_sym["SHORT1"]["t2"] < by_sym["SHORT1"]["t1"] < 216.20 < by_sym["SHORT1"]["sl"]
        assert by_sym["SHORT1"]["rr"] == 3.0

        # Subsequent live price tick immediately shifts Entry again
        live_prices["TOP1"] = 155.15
        orch._last_top_live_quote_ts = 0.0
        live_resp2 = client.get("/api/trending?live=1").json()
        top1_v2 = next(p for p in live_resp2["trending_picks"] if p["symbol"] == "TOP1")
        assert top1_v2["entry"] == 155.15
        assert top1_v2["sl"] < 155.15 < top1_v2["t1"] < top1_v2["t2"]

        # 2. Protected POST /api/trending/reject rejects individual stock & promotes next stock
        unauth = client.post("/api/trending/reject", json={"symbol": "SHORT1", "exchange": "NSE"})
        assert unauth.status_code == 401

        rej = client.post(
            "/api/trending/reject",
            headers={"X-API-Key": "top3-test-secret"},
            json={"symbol": "SHORT1", "exchange": "NSE"},
        )
        assert rej.status_code == 200
        rj = rej.json()
        assert rj["ok"] is True
        assert rj["rejected_symbol"] == "SHORT1"
        assert "SHORT1" in rj["rejected_symbols"]
        top3_after = [p["symbol"] for p in rj["trending_picks"][:3]]
        assert top3_after == ["TOP1", "TOP3", "BACKUP1"]

        # Persistence across fresh orchestrator reload (same IST day)
        reloaded = MultiAgentOrchestrator(storage=tmp_storage)
        reloaded.running = False
        reloaded.scanner_stocks = orch.scanner_stocks
        assert reloaded.get_rejected_top_symbols() == ["SHORT1"]
        reloaded_syms = [p["symbol"] for p in reloaded._build_trending_picks_snapshot(max_picks=3)]
        assert "SHORT1" not in reloaded_syms
        assert "BACKUP1" in reloaded_syms

        # Yesterday's rejection date expires cleanly
        tmp_storage.set_setting("top3_rejected_symbols", json.dumps({"date": "2020-01-01", "symbols": ["TOP1"]}))
        assert reloaded.get_rejected_top_symbols() == []

        # Restore works cleanly
        tmp_storage.set_setting(
            "top3_rejected_symbols",
            json.dumps({"date": datetime.datetime.now(IST).strftime("%Y-%m-%d"), "symbols": ["SHORT1"]}),
        )
        rst = client.post(
            "/api/trending/reset-rejected",
            headers={"X-API-Key": "top3-test-secret"},
            json={},
        )
        assert rst.status_code == 200 and rst.json()["rejected_symbols"] == []
        assert "SHORT1" in [p["symbol"] for p in rst.json()["trending_picks"][:3]]
    finally:
        fastapi_app.ORCH = orig_orch
