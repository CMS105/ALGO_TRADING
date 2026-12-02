"""
engine/orchestrator.py — Multi-Agent Coordinator, Cash Scanner & IST Scheduler.
Coordinates all 8 specialized NSE cash-equity agents:
  1. NewsAgent (every 5 min, 24x7 RSS + NSE/BSE)
  2. PlannerAgent (15:35 IST post-market & 08:30 IST pre-market + 09:15 IST gap check)
  3. TechnicalAgent (5m & 15m indicators, VWAP, CPR, Volume Profile)
  4. PatternAgent (10 chart/candlestick patterns)
  5. SMCAgent (HH/HL/LH/LL, BOS, CHoCH, OB, FVG, Liquidity Sweeps, Breaker Blocks)
  6. RiskAgent (veto power, 1% cap, 3 trades/day, daily loss lock, anti-chasing, brokerage/STT, IST windows)
  7. ConfluenceAgent (>=4/6 agreement + Risk approval -> decision-support signal)
  8. BacktestAgent (6-12mo intraday backtest, strategy scoreboard & auto-disable)
"""

import concurrent.futures
import datetime
import json
import queue
import threading
import time
from typing import Any, Dict, List, Optional
from loguru import logger

from adapters.alert_adapter import AlertDispatcher
from adapters.public_scraper_adapter import NSEPublicScraperAdapter
from adapters.rss_news_adapter import RSSNewsAdapter
from adapters.yfinance_adapter import YFinanceMarketAdapter
from agents.backtest_agent import BacktestAgent
from agents.confluence_agent import ConfluenceAgent
from agents.news_agent import NewsAgent
from agents.pattern_agent import PatternAgent
from agents.planner_agent import PlannerAgent
from agents.risk_agent import RiskAgent
from agents.smc_agent import SMCAgent
from agents.technical_agent import TechnicalAgent, analyze_timeframe
from config import CASH_UNIVERSE, SYMBOL_TO_SECTOR, settings
from core.storage import AssistantStorage, IST, now_ist_str
from engine.paper_trader import PaperTradeManager


AGENT_LABELS = {
    "news_agent": "1. News Agent",
    "planner_agent": "2. Planner Agent",
    "technical_agent": "3. Technical (5m/15m)",
    "pattern_agent": "4. Pattern Agent",
    "smc_agent": "5. SMC Agent",
    "risk_agent": "6. Risk Guard [VETO]",
    "confluence_agent": "7. Confluence Engine",
    "backtest_agent": "8. Backtest & Journal",
}


class MultiAgentOrchestrator:
    def __init__(self, storage: Optional[AssistantStorage] = None):
        self.storage = storage or AssistantStorage(settings.DB_PATH)
        self.market_adapter = YFinanceMarketAdapter(self.storage)
        self.rss_adapter = RSSNewsAdapter()
        self.scraper_adapter = NSEPublicScraperAdapter()
        self.alerts = AlertDispatcher(settings.alerts, self.storage)

        # All 8 independent agent modules
        self.news_agent = NewsAgent(self.rss_adapter, self.scraper_adapter, self.storage)
        self.planner_agent = PlannerAgent(self.market_adapter, self.scraper_adapter, self.news_agent, self.storage)
        self.tech_agent = TechnicalAgent(self.market_adapter, self.storage)
        self.pattern_agent = PatternAgent(self.market_adapter, self.storage)
        self.smc_agent = SMCAgent(self.market_adapter, self.storage)
        self.risk_agent = RiskAgent(self.storage)
        self.confluence_agent = ConfluenceAgent(
            self.news_agent, self.tech_agent, self.pattern_agent, self.smc_agent, self.risk_agent, self.storage
        )
        self.backtest_agent = BacktestAgent(self.market_adapter, self.storage)
        self.paper_trader = PaperTradeManager(self.storage, self.risk_agent, self.alerts)

        self.lock = threading.Lock()
        self.running = False
        self.active_symbol = "RELIANCE"
        self.active_timeframe = "5m"
        self.latest_analysis: Dict[str, Any] = {}
        self.scanner_stocks: List[Dict[str, Any]] = []
        self.scanner_updated_ist: Optional[str] = None
        self.scanner_error: Optional[str] = None
        self.latest_quotes: Dict[str, Dict[str, Any]] = {}
        self.last_planner_slot: str = ""
        self.sse_clients: List[queue.Queue] = []

        self.adapters_health: Dict[str, Dict[str, Any]] = {
            "yfinance": {"status": "IDLE", "last_ok_ist": None, "error": None},
            "rss": {"status": "IDLE", "last_ok_ist": None, "error": None},
            "scraper": {"status": "IDLE", "last_ok_ist": None, "error": None},
        }
        self.agent_status: Dict[str, Dict[str, Any]] = {
            k: {
                "agent_name": k,
                "label": lbl,
                "state": "IDLE",
                "last_run_ist": None,
                "confidence": None,
                "last_error": None,
                "summary": "Initialized",
            }
            for k, lbl in AGENT_LABELS.items()
        }
        self._hydrate_agent_status_from_logs()

    def _hydrate_agent_status_from_logs(self):
        try:
            recent = self.storage.get_agent_logs(limit=60)
            seen = set()
            for row in recent:
                ag = row["agent_name"]
                if ag in self.agent_status and ag not in seen:
                    seen.add(ag)
                    self.agent_status[ag].update({
                        "state": "IDLE",
                        "last_run_ist": row.get("created_ist"),
                        "confidence": row.get("confidence"),
                        "summary": row.get("summary") or "Completed",
                    })
        except Exception:
            pass

    def _set_agent_state(
        self,
        agent_name: str,
        state: str,
        confidence: Optional[int] = None,
        summary: Optional[str] = None,
        error: Optional[str] = None,
    ):
        with self.lock:
            entry = self.agent_status.get(agent_name)
            if not entry:
                return
            entry["state"] = state
            if state != "RUNNING":
                entry["last_run_ist"] = now_ist_str()
            if confidence is not None:
                entry["confidence"] = int(confidence)
            if summary is not None:
                entry["summary"] = summary
            entry["last_error"] = error

    def start_background_loops(self):
        if self.running:
            return
        self.running = True
        threading.Thread(target=self._initial_warmup, daemon=True, name="warmup-thread").start()
        threading.Thread(target=self._news_loop_24x7, daemon=True, name="news-24x7").start()
        threading.Thread(target=self._planner_and_market_loop, daemon=True, name="planner-loop").start()

    def _initial_warmup(self):
        try:
            self.refresh_news_tracked()
            self.refresh_cash_scanner(force=True)
            self.analyze_symbol(self.active_symbol, timeframe=self.active_timeframe, enforce_time_rules=False)
            wl = self.storage.get_latest_watchlist()
            if not wl.get("items"):
                self.run_planner_tracked(session_label="ON_DEMAND_STARTUP")
            stats = self.storage.get_strategy_stats()
            if not stats:
                self.run_backtest_tracked(["RELIANCE", "HDFCBANK", "TCS"])
            self.broadcast_state()
        except Exception as exc:
            logger.warning(f"Startup warmup partial failure: {exc}")

    def refresh_news_tracked(self) -> Dict[str, Any]:
        self._set_agent_state("news_agent", "RUNNING", summary="Pulling RSS feeds & NSE/BSE announcements...")
        try:
            res = self.news_agent.refresh_news()
            self._set_agent_state("news_agent", "IDLE", confidence=res.confidence, summary=res.summary, error=None)
            self.adapters_health["rss"] = {
                "status": "OK",
                "last_ok_ist": now_ist_str(),
                "error": None if res.data.get("rss_pulled", 0) > 0 else "RSS returned 0 articles",
            }
            self.adapters_health["scraper"] = {
                "status": "OK" if res.data.get("corp_pulled", 0) > 0 else "WARN",
                "last_ok_ist": now_ist_str(),
                "error": None if res.data.get("corp_pulled", 0) > 0 else "NSE/BSE public endpoint empty or throttled",
            }
            return res.to_dict()
        except Exception as exc:
            self._set_agent_state("news_agent", "ERROR", summary=f"News fetch error: {exc}", error=str(exc))
            self.adapters_health["rss"] = {"status": "ERROR", "last_ok_ist": self.adapters_health["rss"]["last_ok_ist"], "error": str(exc)}
            return {"ok": False, "error": str(exc)}

    def run_planner_tracked(self, session_label: str = "MANUAL", capital_inr: Optional[float] = None) -> Dict[str, Any]:
        self._set_agent_state("planner_agent", "RUNNING", summary=f"Ranking Top-5 watchlist ({session_label})...")
        try:
            res = self.planner_agent.generate_plan(session_label=session_label, capital_inr=capital_inr)
            self._set_agent_state("planner_agent", "IDLE", confidence=res.confidence, summary=res.summary, error=None)
            return res.to_dict()
        except Exception as exc:
            self._set_agent_state("planner_agent", "ERROR", summary=f"Planner failed: {exc}", error=str(exc))
            return {"ok": False, "error": str(exc)}

    def run_backtest_tracked(self, symbols: Optional[List[str]] = None) -> Dict[str, Any]:
        self._set_agent_state("backtest_agent", "RUNNING", summary="Running 6-12M historical intraday backtests...")
        try:
            res = self.backtest_agent.run_all_backtests(symbols)
            self._set_agent_state("backtest_agent", "IDLE", confidence=res.confidence, summary=res.summary, error=None)
            return res.to_dict()
        except Exception as exc:
            self._set_agent_state("backtest_agent", "ERROR", summary=f"Backtest failed: {exc}", error=str(exc))
            return {"ok": False, "error": str(exc)}

    def refresh_cash_scanner(self, force: bool = False) -> List[Dict[str, Any]]:
        if not force and self.scanner_stocks:
            return self.scanner_stocks

        def _fetch_item(meta: Dict[str, str]) -> Optional[Dict[str, Any]]:
            sym = meta["symbol"]
            try:
                q = self.market_adapter.get_quote(sym)
                ltp = float(q.get("ltp") or 0.0)
                if ltp <= 0:
                    return None
                df_1d = self.market_adapter.get_ohlcv(sym, interval="1d", period="1mo")
                tf_m = analyze_timeframe(df_1d) if not df_1d.empty and len(df_1d) >= 10 else {}
                atr = round(float(tf_m.get("atr") or max(0.5, ltp * 0.015)), 2)
                rsi = round(float(tf_m.get("rsi") or 50.0), 1)
                day_high = float(q.get("day_high") or ltp)
                day_low = float(q.get("day_low") or ltp)
                day_open = float(q.get("day_open") or ltp)
                prev_close = float(q.get("prev_close") or ltp)
                pct = float(q.get("pct_change") or 0.0)
                vol_surge = float(q.get("volume_ratio_20d") or 1.0)
                pdh = float(q.get("prev_day_high") or day_high)
                pdl = float(q.get("prev_day_low") or day_low)
                pivot = round((pdh + pdl + prev_close) / 3.0, 2)
                r1 = round(2 * pivot - pdl, 2)
                s1 = round(2 * pivot - pdh, 2)

                expected_high = round(max(day_high, day_open + 1.2 * atr, ltp + 0.8 * atr, r1), 2)
                expected_low = round(min(day_low, day_open - 1.2 * atr, ltp - 0.8 * atr, s1), 2)
                upside_pct = round(((expected_high - ltp) / ltp) * 100.0, 2) if ltp > 0 else 0.0
                span = max(0.05, day_high - day_low)
                range_pos = round(min(100.0, max(0.0, ((ltp - day_low) / span) * 100.0)), 1)
                atr_pct = round((atr / ltp) * 100.0, 2) if ltp > 0 else 0.0

                is_upcoming = (vol_surge >= 1.15 and 0.3 <= pct <= 4.5 and upside_pct >= 1.1 and range_pos >= 50.0)
                if pct >= 1.8 and vol_surge >= 1.25 and range_pos >= 65.0:
                    setup, bias = "BREAKOUT ▲", "BULLISH"
                elif is_upcoming:
                    setup, bias = "UPCOMING SURGE", "BULLISH"
                elif pct >= 0.8:
                    setup, bias = "MOMENTUM ▲", "BULLISH"
                elif pct <= -1.6 and vol_surge >= 1.2:
                    setup, bias = "SHORT FADE ▼", "BEARISH"
                elif pct <= -0.8:
                    setup, bias = "WEAKNESS ▼", "BEARISH"
                else:
                    setup, bias = "RANGE BUILD", ("BULLISH" if pct >= 0 else "BEARISH")

                stop_loss = round(max(0.5, ltp - 0.85 * atr) if bias != "BEARISH" else ltp + 0.85 * atr, 2)
                priority_score = round(min(100.0, abs(pct) * 7.5 + vol_surge * 14.0 + atr_pct * 6.0 + max(0.0, upside_pct) * 3.0), 1)
                return {
                    "symbol": sym,
                    "name": meta["name"],
                    "sector": meta["sector"],
                    "ltp": round(ltp, 2),
                    "prev_close": round(prev_close, 2),
                    "change": round(ltp - prev_close, 2),
                    "pct_change": round(pct, 2),
                    "day_open": round(day_open, 2),
                    "day_high": round(day_high, 2),
                    "day_low": round(day_low, 2),
                    "volume": int(q.get("volume") or 0),
                    "avg_vol_20d": int(q.get("avg_vol_20d") or 0),
                    "vol_surge": round(vol_surge, 2),
                    "atr_14": atr,
                    "atr_pct": atr_pct,
                    "rsi_14": rsi,
                    "pivot": pivot,
                    "r1": r1,
                    "s1": s1,
                    "pdh": pdh,
                    "pdl": pdl,
                    "expected_high": expected_high,
                    "expected_low": expected_low,
                    "breakout_trigger": round(max(day_high, pivot) * 1.001, 2),
                    "stop_loss": stop_loss,
                    "upside_pct": upside_pct,
                    "range_pos": range_pos,
                    "setup": setup,
                    "bias": bias,
                    "is_upcoming": is_upcoming,
                    "priority_score": priority_score,
                }
            except Exception:
                return None

        rows: List[Dict[str, Any]] = []
        err_msg: Optional[str] = None
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                futs = [pool.submit(_fetch_item, meta) for meta in CASH_UNIVERSE]
                for f in concurrent.futures.as_completed(futs):
                    r = f.result()
                    if r:
                        rows.append(r)
            rows.sort(key=lambda x: x["priority_score"], reverse=True)
            if not rows:
                err_msg = "No live NSE quotes returned by yfinance (rate limit or market feed unavailable)."
        except Exception as exc:
            err_msg = str(exc)

        with self.lock:
            if rows:
                self.scanner_stocks = rows
                self.scanner_updated_ist = now_ist_str()
                self.scanner_error = None
                for r in rows:
                    self.latest_quotes[r["symbol"]] = r
                self.adapters_health["yfinance"] = {"status": "OK", "last_ok_ist": self.scanner_updated_ist, "error": None}
            else:
                self.scanner_error = err_msg
                self.adapters_health["yfinance"] = {
                    "status": "ERROR",
                    "last_ok_ist": self.adapters_health["yfinance"]["last_ok_ist"],
                    "error": err_msg,
                }
        return self.scanner_stocks

    def lookup_stock(self, symbol: str) -> Optional[Dict[str, Any]]:
        sym = symbol.strip().upper().replace(".NS", "")
        if not sym:
            return None
        meta = {"symbol": sym, "name": sym, "sector": SYMBOL_TO_SECTOR.get(sym, "NSE EQ")}
        q = self.market_adapter.get_quote(sym)
        if float(q.get("ltp") or 0.0) <= 0:
            return None
        df_1d = self.market_adapter.get_ohlcv(sym, interval="1d", period="1mo")
        tf_m = analyze_timeframe(df_1d) if not df_1d.empty and len(df_1d) >= 10 else {}
        atr = round(float(tf_m.get("atr") or max(0.5, q["ltp"] * 0.015)), 2)
        rsi = round(float(tf_m.get("rsi") or 50.0), 1)
        ltp = float(q["ltp"])
        day_high = float(q.get("day_high") or ltp)
        day_low = float(q.get("day_low") or ltp)
        day_open = float(q.get("day_open") or ltp)
        prev_close = float(q.get("prev_close") or ltp)
        pdh = float(q.get("prev_day_high") or day_high)
        pdl = float(q.get("prev_day_low") or day_low)
        pivot = round((pdh + pdl + prev_close) / 3.0, 2)
        r1 = round(2 * pivot - pdl, 2)
        s1 = round(2 * pivot - pdh, 2)
        expected_high = round(max(day_high, day_open + 1.2 * atr, ltp + 0.8 * atr, r1), 2)
        expected_low = round(min(day_low, day_open - 1.2 * atr, ltp - 0.8 * atr, s1), 2)
        pct = float(q.get("pct_change") or 0.0)
        vol_surge = float(q.get("volume_ratio_20d") or 1.0)
        upside_pct = round(((expected_high - ltp) / ltp) * 100.0, 2) if ltp > 0 else 0.0
        span = max(0.05, day_high - day_low)
        range_pos = round(min(100.0, max(0.0, ((ltp - day_low) / span) * 100.0)), 1)
        item = {
            "symbol": sym,
            "name": meta["name"],
            "sector": meta["sector"],
            "ltp": round(ltp, 2),
            "prev_close": round(prev_close, 2),
            "change": round(ltp - prev_close, 2),
            "pct_change": round(pct, 2),
            "day_open": round(day_open, 2),
            "day_high": round(day_high, 2),
            "day_low": round(day_low, 2),
            "volume": int(q.get("volume") or 0),
            "avg_vol_20d": int(q.get("avg_vol_20d") or 0),
            "vol_surge": round(vol_surge, 2),
            "atr_14": atr,
            "atr_pct": round((atr / ltp) * 100.0, 2) if ltp > 0 else 0.0,
            "rsi_14": rsi,
            "pivot": pivot,
            "r1": r1,
            "s1": s1,
            "pdh": pdh,
            "pdl": pdl,
            "expected_high": expected_high,
            "expected_low": expected_low,
            "breakout_trigger": round(max(day_high, pivot) * 1.001, 2),
            "stop_loss": round(max(0.5, ltp - 0.85 * atr), 2),
            "upside_pct": upside_pct,
            "range_pos": range_pos,
            "setup": "CUSTOM LOOKUP",
            "bias": "BULLISH" if pct >= 0 else "BEARISH",
            "is_upcoming": False,
            "priority_score": 50.0,
        }
        with self.lock:
            self.latest_quotes[sym] = item
            self.scanner_stocks = [item] + [s for s in self.scanner_stocks if s["symbol"] != sym]
        return item

    def _news_loop_24x7(self):
        while self.running:
            for _ in range(settings.trading.NEWS_POLL_SECONDS):
                if not self.running:
                    return
                time.sleep(1.0)
            try:
                self.refresh_news_tracked()
                self.broadcast_state()
            except Exception as exc:
                logger.warning(f"24x7 news poll error: {exc}")

    def _planner_and_market_loop(self):
        while self.running:
            try:
                now_ist = datetime.datetime.now(IST)
                hhmm = now_ist.strftime("%H:%M")
                today = now_ist.strftime("%Y-%m-%d")

                # Pre-market 08:30 IST & Post-market 15:35 IST automated watchlist runs
                if hhmm == settings.trading.PLANNER_PREMARKET_IST and self.last_planner_slot != f"{today}_PRE":
                    self.last_planner_slot = f"{today}_PRE"
                    res = self.run_planner_tracked("PRE_MARKET_0830")
                    self.alerts.broadcast(f"Pre-Market Watchlist Ready: {res.get('summary', '')}", symbol="WATCHLIST")

                if "15:35" <= hhmm <= "15:40" and self.last_planner_slot != f"{today}_POST":
                    self.last_planner_slot = f"{today}_POST"
                    res = self.run_planner_tracked("POST_MARKET_1535")
                    self.alerts.broadcast(f"Post-Market Plan Ready: {res.get('summary', '')}", symbol="WATCHLIST")

                self.refresh_cash_scanner(force=True)
                self.analyze_symbol(self.active_symbol, timeframe=self.active_timeframe, enforce_time_rules=True)
                self.monitor_open_positions()
                self.broadcast_state()
            except Exception as exc:
                logger.warning(f"Planner/market loop warning: {exc}")

            for _ in range(60):
                if not self.running:
                    return
                time.sleep(1.0)

    def analyze_symbol(
        self,
        symbol: str,
        timeframe: str = "5m",
        enforce_time_rules: bool = False,
    ) -> Dict[str, Any]:
        sym = symbol.replace(".NS", "").strip().upper() or "RELIANCE"
        tf = "15m" if timeframe == "15m" else "5m"
        self.active_symbol = sym
        self.active_timeframe = tf

        for ag in ("technical_agent", "pattern_agent", "smc_agent", "risk_agent", "confluence_agent"):
            self._set_agent_state(ag, "RUNNING", summary=f"Analyzing {sym} ({tf})...")

        try:
            df_5m = self.market_adapter.get_ohlcv(sym, interval="5m", period="5d")
            df_15m = self.market_adapter.get_ohlcv(sym, interval="15m", period="15d")
            chart_df = df_15m if (tf == "15m" and not df_15m.empty) else df_5m

            if chart_df is None or chart_df.empty:
                msg = f"No live or cached intraday bars returned for {sym}.NS"
                for ag in ("technical_agent", "pattern_agent", "smc_agent", "risk_agent", "confluence_agent"):
                    self._set_agent_state(ag, "ERROR", summary=msg, error=msg)
                self.adapters_health["yfinance"] = {
                    "status": "ERROR",
                    "last_ok_ist": self.adapters_health["yfinance"]["last_ok_ist"],
                    "error": msg,
                }
                return {
                    "symbol": sym,
                    "timeframe": tf,
                    "updated_ist": now_ist_str(),
                    "error": msg,
                    "decision": {},
                    "confidence": 0,
                    "summary": msg,
                    "reasons": [msg],
                    "candles": [],
                    "indicators": {},
                    "series": {},
                    "smc_zones": [],
                    "patterns": [],
                    "swings": [],
                }

            self.adapters_health["yfinance"] = {"status": "OK", "last_ok_ist": now_ist_str(), "error": None}
            stats = self.storage.get_strategy_stats()
            disabled = {s["strategy"] for s in stats if not s["enabled"]}
            daily = self.paper_trader.get_daily_stats(self.latest_quotes)

            conf_res = self.confluence_agent.evaluate(
                symbol=sym,
                df_5m=df_5m if not df_5m.empty else chart_df,
                df_15m=df_15m if not df_15m.empty else chart_df,
                trades_today=daily["trades_today"],
                daily_pnl_inr=daily["daily_realized_pnl_inr"],
                disabled_strategies=disabled,
                enforce_time_rules=enforce_time_rules,
            )

            candles_out = []
            ind_series: Dict[str, Any] = {}
            tf_metrics = analyze_timeframe(chart_df)
            smc_chart = self.smc_agent.analyze_df(
                sym, chart_df, pdh=tf_metrics.get("pdh", 0.0), pdl=tf_metrics.get("pdl", 0.0)
            )
            pat_chart = self.pattern_agent.analyze_df(
                sym, chart_df, orb_high=tf_metrics.get("orb_high", 0.0), orb_low=tf_metrics.get("orb_low", 0.0)
            )

            tail = chart_df.tail(120)
            start_pos = len(chart_df) - len(tail)
            for idx, row in tail.iterrows():
                candles_out.append({
                    "time": idx.strftime("%d %b %H:%M"),
                    "open": round(float(row["Open"]), 2),
                    "high": round(float(row["High"]), 2),
                    "low": round(float(row["Low"]), 2),
                    "close": round(float(row["Close"]), 2),
                    "volume": int(row["Volume"]),
                })
            s_raw = tf_metrics.get("series", {})
            ind_series = {k: v[start_pos:] for k, v in s_raw.items()}
            zones_adj = []
            for z in smc_chart.data.get("zones", []):
                z_copy = dict(z)
                z_copy["start_idx"] = max(0, z_copy["start_idx"] - start_pos)
                z_copy["end_idx"] = max(0, min(len(candles_out) - 1, z_copy["end_idx"] - start_pos))
                zones_adj.append(z_copy)
            pats_adj = []
            for p in pat_chart.data.get("patterns", []):
                p_copy = dict(p)
                p_copy["start_idx"] = max(0, p_copy["start_idx"] - start_pos)
                p_copy["end_idx"] = max(0, min(len(candles_out) - 1, p_copy["end_idx"] - start_pos))
                pats_adj.append(p_copy)

            d = conf_res.data
            scores = d.get("agent_scores", {})
            self._set_agent_state("technical_agent", "IDLE", confidence=scores.get("technical", 50), summary=f"{sym} VWAP ₹{tf_metrics.get('vwap', 0)} · RSI {tf_metrics.get('rsi', 0)}")
            self._set_agent_state("pattern_agent", "IDLE", confidence=pat_chart.confidence, summary=pat_chart.summary)
            self._set_agent_state("smc_agent", "IDLE", confidence=smc_chart.confidence, summary=smc_chart.summary)
            self._set_agent_state("risk_agent", "IDLE", confidence=scores.get("risk", 50), summary=f"{sym} {'APPROVED' if d.get('risk_approved') else 'VETOED'}")
            self._set_agent_state("confluence_agent", "IDLE", confidence=conf_res.confidence, summary=conf_res.summary)

            if tf_metrics.get("ltp"):
                self.latest_quotes.setdefault(sym, {})
                self.latest_quotes[sym]["symbol"] = sym
                self.latest_quotes[sym]["ltp"] = float(tf_metrics["ltp"])

            if d.get("signal_active"):
                recent_sigs = self.storage.get_signals_journal(limit=5)
                already = any(
                    s["symbol"] == sym and s["status"] == "OPEN" and s["direction"] == d["direction"]
                    for s in recent_sigs
                )
                if not already:
                    self.storage.save_signal(d)
                    self.alerts.broadcast(
                        f"{d['direction']} {sym} ({d['strategy']}) | Entry ₹{d['entry']} SL ₹{d['sl']} T1 ₹{d['t1']} T2 ₹{d['t2']} | R:R 1:{d['rr']}",
                        symbol=sym,
                    )

            analysis_bundle = {
                "symbol": sym,
                "timeframe": tf,
                "updated_ist": now_ist_str(),
                "error": None,
                "decision": d,
                "confidence": conf_res.confidence,
                "summary": conf_res.summary,
                "reasons": conf_res.reasons,
                "candles": candles_out,
                "indicators": tf_metrics,
                "series": ind_series,
                "smc_zones": zones_adj,
                "patterns": pats_adj,
                "swings": [
                    {**sw, "idx": max(0, sw["idx"] - start_pos)}
                    for sw in smc_chart.data.get("swings", [])
                    if sw["idx"] >= start_pos
                ],
            }
            with self.lock:
                self.latest_analysis = analysis_bundle
            return analysis_bundle
        except Exception as exc:
            for ag in ("technical_agent", "pattern_agent", "smc_agent", "risk_agent", "confluence_agent"):
                self._set_agent_state(ag, "ERROR", summary=f"Error on {sym}: {exc}", error=str(exc))
            return {
                "symbol": sym,
                "timeframe": tf,
                "updated_ist": now_ist_str(),
                "error": str(exc),
                "decision": {},
                "confidence": 0,
                "summary": f"Analysis failed: {exc}",
                "reasons": [str(exc)],
                "candles": [],
                "indicators": {},
                "series": {},
                "smc_zones": [],
                "patterns": [],
                "swings": [],
            }

    def monitor_open_positions(self) -> List[str]:
        open_trades = self.storage.get_paper_trades(status="OPEN")
        if not open_trades:
            return []
        quotes = {}
        atrs = {}
        for t in open_trades:
            sym = t["symbol"]
            if sym not in quotes:
                quotes[sym] = self.market_adapter.get_quote(sym)
                if quotes[sym].get("ltp", 0) > 0:
                    self.latest_quotes[sym] = quotes[sym]
                df = self.market_adapter.get_ohlcv(sym, interval="5m", period="5d")
                tf_m = analyze_timeframe(df)
                atrs[sym] = tf_m.get("atr", 2.0) if tf_m else 2.0
        return self.paper_trader.mark_to_market_and_trail(quotes, atrs)

    def _compute_risk_banner(self, daily_stats: Dict[str, Any], active_decision: Dict[str, Any]) -> Dict[str, Any]:
        now_dt = datetime.datetime.now(IST)
        hhmm = now_dt.strftime("%H:%M")
        force_exit_alert = hhmm >= settings.trading.FORCE_EXIT_ALERT_TIME and hhmm <= "15:29"
        opening_block = "09:15" <= hhmm < settings.trading.MARKET_OPEN_BLOCK_END
        late_block = settings.trading.NO_NEW_ENTRY_AFTER <= hhmm <= "15:30"
        market_open = "09:15" <= hhmm <= "15:30"

        if daily_stats.get("daily_locked"):
            window_status = "DAILY_LOSS_LOCKED"
        elif force_exit_alert:
            window_status = "FORCE_EXIT_1510"
        elif opening_block:
            window_status = "OPENING_5M_BLOCK"
        elif late_block:
            window_status = "POST_1445_BLOCK"
        elif market_open:
            window_status = "ACTIVE_INTRADAY"
        else:
            window_status = "MARKET_CLOSED_PAPER"

        return {
            "window_status": window_status,
            "hhmm_ist": hhmm,
            "market_open": market_open,
            "opening_block": opening_block,
            "late_block": late_block,
            "force_exit_alert": force_exit_alert,
            "daily_locked": daily_stats.get("daily_locked", False),
            "trades_today": daily_stats.get("trades_today", 0),
            "max_trades_per_day": daily_stats.get("max_trades_per_day", 3),
            "max_risk_per_trade_pct": daily_stats.get("max_risk_per_trade_pct", 1.0),
            "risk_budget_per_trade_inr": daily_stats.get("risk_budget_per_trade_inr", 1000.0),
            "daily_realized_pnl_inr": daily_stats.get("daily_realized_pnl_inr", 0.0),
            "daily_loss_cap_inr": daily_stats.get("daily_loss_cap_inr", -2500.0),
            "active_vetoes": active_decision.get("risk_vetoes", []) if active_decision else [],
            "trading_mode": daily_stats.get("trading_mode", "PAPER"),
            "live_orders_enabled": daily_stats.get("live_orders_enabled", False),
        }

    def get_dashboard_state(self) -> Dict[str, Any]:
        with self.lock:
            analysis = self.latest_analysis
            scanner = list(self.scanner_stocks)
            scanner_updated = self.scanner_updated_ist
            scanner_err = self.scanner_error
            quotes_snapshot = dict(self.latest_quotes)
            agent_status_list = list(self.agent_status.values())
            adapters_health = {k: dict(v) for k, v in self.adapters_health.items()}

        # Enrich watchlist with real-time 09:15 IST gap validity check
        wl = self.storage.get_latest_watchlist()
        if wl.get("items"):
            wl["items"] = self.planner_agent.verify_gap_validity(wl["items"], quotes_by_symbol=quotes_snapshot)

        daily_risk = self.paper_trader.get_daily_stats(quotes_snapshot)

        # Enrich open paper positions with live MTM without jitter
        raw_trades = self.storage.get_paper_trades()
        paper_trades = []
        for t in raw_trades:
            row = dict(t)
            sym = str(row["symbol"]).upper()
            q = quotes_snapshot.get(sym)
            ltp = float(q.get("ltp", 0.0)) if q else 0.0
            row["ltp"] = round(ltp if ltp > 0 else float(row.get("exit_price") or row["entry_price"]), 2)
            if row["status"] == "OPEN" and ltp > 0:
                mult = 1.0 if str(row["side"]).upper() == "LONG" else -1.0
                mtm = round((ltp - float(row["entry_price"])) * int(row["qty"]) * mult, 2)
                row["unrealized_pnl_inr"] = mtm
                row["pct_pnl"] = round(((ltp - float(row["entry_price"])) / max(0.01, float(row["entry_price"]))) * 100.0 * mult, 2)
            else:
                row["unrealized_pnl_inr"] = float(row.get("net_pnl_inr") or 0.0)
                cost = max(0.01, float(row["entry_price"]) * int(row["qty"]))
                row["pct_pnl"] = round((row["unrealized_pnl_inr"] / cost) * 100.0, 2)
            paper_trades.append(row)

        # Build 3D Cash Watchlist Topology: Relative Volume x % Change x ATR across watchlist
        topology_3d = [
            {
                "symbol": s["symbol"],
                "ltp": s["ltp"],
                "pct_change": s["pct_change"],
                "rel_volume": s["vol_surge"],
                "atr_14": s["atr_14"],
                "atr_pct": s.get("atr_pct", 1.0),
                "bias": s["bias"],
                "setup": s["setup"],
                "score": s["priority_score"],
                "is_active": s["symbol"] == self.active_symbol,
            }
            for s in scanner[:20]
        ]

        decision = (analysis or {}).get("decision", {})
        return {
            "mode": settings.trading.TRADING_MODE,
            "live_orders_enabled": settings.trading.ALLOW_LIVE_ORDERS,
            "simulated_paper": True,
            "segment": "NSE CASH SEGMENT ONLY (NO F&O)",
            "decision_support_only": True,
            "updated_ist": now_ist_str(),
            "universe": CASH_UNIVERSE,
            "active_symbol": self.active_symbol,
            "active_timeframe": self.active_timeframe,
            "analysis": analysis,
            "scanner": {
                "stocks": scanner,
                "upcoming": [s for s in scanner if s.get("is_upcoming") or (s["vol_surge"] >= 1.15 and s["upside_pct"] >= 1.0)][:9],
                "updated_ist": scanner_updated,
                "error": scanner_err,
            },
            "topology_3d": topology_3d,
            "news": self.storage.get_recent_news(limit=40),
            "watchlist": wl,
            "scoreboard": self.storage.get_strategy_stats(),
            "agent_accuracy": self.backtest_agent.compute_per_agent_accuracy(),
            "journal": self.storage.get_signals_journal(limit=40),
            "paper_trades": paper_trades,
            "daily_risk": daily_risk,
            "risk_banner": self._compute_risk_banner(daily_risk, decision),
            "agent_status": agent_status_list,
            "adapters_health": adapters_health,
            "agent_logs": self.storage.get_agent_logs(limit=60),
            "alerts": self.storage.get_alerts(limit=25),
        }

    def broadcast_state(self):
        if not self.sse_clients:
            return
        payload = json.dumps(self.get_dashboard_state())
        msg = f"data: {payload}\n\n"
        dead = []
        for q in list(self.sse_clients):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(msg)
            except Exception:
                dead.append(q)
        for q in dead:
            if q in self.sse_clients:
                self.sse_clients.remove(q)
