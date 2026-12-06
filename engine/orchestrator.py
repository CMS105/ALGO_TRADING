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
import re
import threading
import time
from typing import Any, Dict, List, Optional
from loguru import logger

from adapters.alert_adapter import AlertDispatcher
from adapters.public_scraper_adapter import NSEPublicScraperAdapter
from adapters.rss_news_adapter import RSSNewsAdapter
from adapters.yfinance_adapter import YFinanceMarketAdapter
from agents.aiml_agent import AimlPredictorAgent
from agents.assistant_agent import AssistantAdvisorAgent, parse_natural_query
from agents.backtest_agent import BacktestAgent
from agents.confluence_agent import ConfluenceAgent
from agents.ma_phase_agent import evaluate_stock_ma_phase_signal
from agents.news_agent import NewsAgent
from agents.pattern_agent import PatternAgent
from agents.planner_agent import PlannerAgent
from agents.risk_agent import RiskAgent
from agents.smc_agent import SMCAgent
from agents.technical_agent import TechnicalAgent, analyze_timeframe
from config import CASH_UNIVERSE, SYMBOL_TO_SECTOR, settings
from core.nse_universe import get_nse_universe
from core.storage import AssistantStorage, IST, now_ist_str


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
        self.aiml_agent = AimlPredictorAgent(self.storage)
        self.assistant = AssistantAdvisorAgent(self.storage)

        self.lock = threading.Lock()
        self.running = False
        self.active_symbol = "RELIANCE"
        self.active_timeframe = "5m"
        self.latest_analysis: Dict[str, Any] = {}
        self.analysis_cache: Dict[str, Dict[str, Any]] = {}
        self.trending_picks: List[Dict[str, Any]] = []
        self.phase_signals: List[Dict[str, Any]] = []
        self._ma_phase_alert_ts: Dict[str, float] = {}
        self.scanner_stocks: List[Dict[str, Any]] = []
        self.scanner_updated_ist: Optional[str] = None
        self.scanner_last_refresh_ts: float = 0.0
        self.news_last_refresh_ts: float = 0.0
        self.last_tg_pulse_ts: float = 0.0
        self.last_tg_pulse_ist: Optional[str] = None
        self.last_tg_top_sig: str = ""
        self.scanner_error: Optional[str] = None
        self.latest_quotes: Dict[str, Dict[str, Any]] = {}
        self.last_planner_slot: str = ""
        self.last_daily_picks_date: str = ""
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
        threading.Thread(target=self._held_positions_monitor_loop, daemon=True, name="held-positions-monitor").start()
        self.alerts.start_telegram_bot(self._handle_telegram_query)

    def _initial_warmup(self):
        try:
            self.refresh_news_tracked()
            self.refresh_cash_scanner(force=True)
            self.refresh_trending_picks(max_picks=6, deep_analyze_count=6)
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
            self.news_last_refresh_ts = time.time()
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

    def _score_to_scanner_row(self, meta: Dict[str, Any], q: Dict[str, Any], df_1d: Any) -> Optional[Dict[str, Any]]:
        sym = meta["symbol"]
        ltp = float(q.get("ltp") or 0.0)
        if ltp < float(settings.trading.MIN_STOCK_PRICE_INR):
            return None
        tf_m = analyze_timeframe(df_1d) if df_1d is not None and not df_1d.empty and len(df_1d) >= 10 else {}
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
            "name": meta.get("name", sym),
            "sector": meta.get("sector", "NSE EQ"),
            "is_new": bool(meta.get("is_new", False)),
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

    def refresh_cash_scanner(self, force: bool = False) -> List[Dict[str, Any]]:
        if not force and self.scanner_stocks:
            return self.scanner_stocks

        rows: List[Dict[str, Any]] = []
        err_msg: Optional[str] = None
        try:
            reg = get_nse_universe()
            meta_by_sym = reg["meta_by_sym"]
            all_eq = reg["symbols"]

            # Vectorized whole-market scan across Small/Mid/Large/New IPOs + live news tickers
            if hasattr(self.market_adapter, "get_batch_daily_frames") and hasattr(self.market_adapter, "discover_nse_market_symbols"):
                candidates: List[str] = []
                seen_sym = set()

                def _push(sym_list: List[str]):
                    for raw_s in sym_list:
                        s = str(raw_s or "").strip().upper().replace(".NS", "")
                        if s and s != "MARKET" and s not in seen_sym:
                            seen_sym.add(s)
                            candidates.append(s)

                # 1. Live exchange-wide NSE movers (gainers, volume surges, losers across ALL caps)
                _push(self.market_adapter.discover_nse_market_symbols(max_per_bucket=70))
                # 2. Stocks actively mentioned in today's market news (all 2,600+ matched)
                news_tickers: List[str] = []
                for item in self.storage.get_recent_news(limit=40):
                    news_tickers.extend(item.get("tickers") or [])
                _push(news_tickers)
                # 3. Newly listed NSE IPOs + core benchmarks
                _push([x["symbol"] for x in reg["recent_ipos"][:18]])
                _push([x["symbol"] for x in CASH_UNIVERSE])
                # 4. Rotating slice across ALL 2,600+ listed NSE stocks so every stock is periodically scanned
                if len(all_eq) > 40:
                    cur = int(getattr(self, "_universe_cursor", 0)) % len(all_eq)
                    slice_size = 75
                    rot = all_eq[cur : cur + slice_size]
                    if len(rot) < slice_size:
                        rot = rot + all_eq[: slice_size - len(rot)]
                    self._universe_cursor = (cur + slice_size) % len(all_eq)
                    _push(rot)

                batch_syms = candidates[:190]
                frames = self.market_adapter.get_batch_daily_frames(batch_syms, period="1y")
                news_set = {t.upper() for t in news_tickers}
                phase_hits: List[Dict[str, Any]] = []
                now_ist_dt = datetime.datetime.now(IST)
                for sym in batch_syms:
                    df_1d = frames.get(sym)
                    if df_1d is None or df_1d.empty:
                        continue
                    ltp = float(df_1d["Close"].iloc[-1])
                    prev_close = float(df_1d["Close"].iloc[-2]) if len(df_1d) >= 2 else ltp
                    vol = float(df_1d["Volume"].iloc[-1])
                    avg_vol = float(df_1d["Volume"].tail(20).mean()) if len(df_1d) >= 2 else max(1.0, vol)
                    # Filter illiquid micro-noise unless explicitly in news or core universe
                    if ltp <= 1.0 or (vol < 10_000 and sym not in news_set and sym not in SYMBOL_TO_SECTOR):
                        continue
                    q = {
                        "symbol": sym,
                        "ltp": round(ltp, 2),
                        "prev_close": round(prev_close, 2),
                        "day_open": round(float(df_1d["Open"].iloc[-1]), 2),
                        "day_high": round(float(df_1d["High"].iloc[-1]), 2),
                        "day_low": round(float(df_1d["Low"].iloc[-1]), 2),
                        "prev_day_high": round(float(df_1d["High"].iloc[-2]) if len(df_1d) >= 2 else float(df_1d["High"].iloc[-1]), 2),
                        "prev_day_low": round(float(df_1d["Low"].iloc[-2]) if len(df_1d) >= 2 else float(df_1d["Low"].iloc[-1]), 2),
                        "pct_change": round(((ltp - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0, 2),
                        "volume": int(vol),
                        "avg_vol_20d": int(avg_vol),
                        "volume_ratio_20d": round(vol / max(1.0, avg_vol), 2),
                    }
                    meta = meta_by_sym.get(sym, {"symbol": sym, "name": sym, "sector": SYMBOL_TO_SECTOR.get(sym, "NSE EQ"), "is_new": False})
                    row = self._score_to_scanner_row(meta, q, df_1d)
                    if row:
                        ma_ph = evaluate_stock_ma_phase_signal(sym, df_1d, timeframe="1d", now_ist=now_ist_dt)
                        ma = ma_ph["ma20_200"]
                        ph = ma_ph["market_phase"]
                        fb = ma_ph["fibonacci"]
                        row["ma20"] = ma.get("ma20", 0.0)
                        row["ma200"] = ma.get("ma200", 0.0)
                        row["ma_posture_valid"] = bool(ma.get("posture_valid", False))
                        row["ma_cross_status"] = ma.get("cross_status", "NONE")
                        row["phase_now"] = ph.get("current_phase", "")
                        row["phase_expected"] = ph.get("expected_change", "")
                        row["phase_time_ist"] = ph.get("expected_time_ist", "")
                        row["fib_nearest"] = f"{fb.get('nearest_level', '')} ₹{fb.get('nearest_price', '')}" if fb else ""
                        rows.append(row)

                        if ma.get("cross_alert_valid") or ph.get("should_alert"):
                            sig = self._build_phase_signal_record(sym, ltp, row["pct_change"], ma_ph)
                            phase_hits.append(sig)
                rows.sort(key=lambda x: x["priority_score"], reverse=True)
                rows = rows[:110]
                if phase_hits:
                    phase_hits.sort(key=lambda x: (1 if x["ma_cross_valid"] else 0, 1 if x["phase_state"] == "TRIGGERED" else 0, abs(x["pct_change"])), reverse=True)
                    with self.lock:
                        self.phase_signals = phase_hits[:20]
                    self._dispatch_ma_phase_alerts(phase_hits, max_per_cycle=2)
            else:
                def _fetch_item(meta: Dict[str, str]) -> Optional[Dict[str, Any]]:
                    sym = meta["symbol"]
                    try:
                        q = self.market_adapter.get_quote(sym)
                        df_1d = self.market_adapter.get_ohlcv(sym, interval="1d", period="1mo")
                        return self._score_to_scanner_row(meta, q, df_1d)
                    except Exception:
                        return None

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
                self.scanner_last_refresh_ts = time.time()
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

    def _build_phase_signal_record(
        self, sym: str, ltp: float, pct_change: float, ma_ph: Dict[str, Any]
    ) -> Dict[str, Any]:
        ma = ma_ph.get("ma20_200") or {}
        ph = ma_ph.get("market_phase") or {}
        fb = ma_ph.get("fibonacci") or {}
        return {
            "symbol": sym,
            "timeframe": ma_ph.get("timeframe", "5m"),
            "ltp": round(float(ltp), 2),
            "pct_change": round(float(pct_change), 2),
            "ma20": ma.get("ma20", 0.0),
            "ma200": ma.get("ma200", 0.0),
            "ma20_posture": ma.get("ma20_posture", ""),
            "ma200_posture": ma.get("ma200_posture", ""),
            "ma_posture_valid": bool(ma.get("posture_valid", False)),
            "ma_cross_status": ma.get("cross_status", "NONE"),
            "ma_cross_valid": bool(ma.get("cross_alert_valid", False)),
            "phase_now": ph.get("current_phase", ""),
            "phase_prev": ph.get("previous_phase", ""),
            "phase_state": ph.get("transition_state", "NONE"),
            "expected_change": ph.get("expected_change", ""),
            "expected_time_ist": ph.get("expected_time_ist", ""),
            "fib_direction": fb.get("direction", ""),
            "fib_nearest": f"{fb.get('nearest_level', '')} ₹{fb.get('nearest_price', '')}" if fb else "",
            "fib_golden_pocket": fb.get("golden_pocket", []),
        }

    def _dispatch_ma_phase_alerts(self, signals: List[Dict[str, Any]], max_per_cycle: int = 2) -> int:
        """Send simple, deduplicated Telegram + ntfy alerts (BUY/SELL, Target, SL, Exit) for non-penny stocks >= ₹90."""
        now_ts = time.time()
        min_px = float(settings.trading.MIN_STOCK_PRICE_INR)
        held_syms = {p["symbol"] for p in self.storage.get_active_user_positions()}
        sent = 0
        for sig in signals:
            if sent >= max_per_cycle:
                break
            sym = sig["symbol"]
            ltp = float(sig.get("ltp") or 0.0)
            if ltp > 0 and ltp < min_px and sym not in held_syms:
                continue
            has_cross = sig["ma_cross_valid"]
            has_phase = sig["phase_state"] in ("TRIGGERED", "IMMINENT") and "->" in (sig["expected_change"] or "")
            if not (has_cross or has_phase):
                continue
            event_code = f"{sig['timeframe']}|{sig['ma_cross_status']}|{sig['expected_change']}|{sig['phase_state']}"
            dedup_key = f"{sym}:{event_code}"
            last_ts = float(self._ma_phase_alert_ts.get(dedup_key, 0.0))
            if (now_ts - last_ts) < 1800.0:
                continue

            is_bearish = (
                "DEATH" in str(sig.get("ma_cross_status") or "")
                or "DOWNTREND" in str(sig.get("expected_change") or "")
            )
            action = "SELL" if is_bearish else "BUY"
            risk_dist = round(max(1.0, ltp * 0.012), 2)
            sl = round(ltp + risk_dist if action == "SELL" else max(1.0, ltp - risk_dist), 2)
            t1 = round(max(1.0, ltp - 2.2 * risk_dist) if action == "SELL" else ltp + 2.2 * risk_dist, 2)

            why_parts = []
            if has_cross:
                why_parts.append(f"{sig['ma_cross_status']} ({sig['ma20_posture']}/{sig['ma200_posture']})")
            if has_phase:
                why_parts.append(f"{sig['expected_change']} · {sig['expected_time_ist']}")
            if sig.get("fib_nearest"):
                why_parts.append(f"Fib {sig['fib_nearest']}")

            lines = [
                f"DHANVIX BY CMS ALERT: {action} {sym} @ ₹{ltp:.2f} ({sig['pct_change']:+.2f}%) [{sig['timeframe'].upper()}]",
                f"Target: ₹{t1:.2f} | SL: ₹{sl:.2f} | Exit: If SL breaks or 15:10 IST",
            ]
            if why_parts:
                lines.append("Why: " + " | ".join(why_parts))
            lines.append(f"Reply 'I bought {sym}' on Telegram so all agents monitor it live & alert SELL ASAP if danger appears.")
            msg = "\n".join(lines)

            self._ma_phase_alert_ts[dedup_key] = now_ts
            self.alerts.broadcast(
                msg,
                symbol=f"{sym}_MA_PHASE",
                channels=["NTFY", "TELEGRAM"],
                title=f"DHANVIX {action} {sym} @ Rs.{ltp:.0f}",
                priority="high" if (has_cross or sig["phase_state"] == "TRIGGERED") else "default",
            )
            sent += 1
        return sent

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

                # Pre-market 08:30 IST, Daily Top Intraday Picks 09:10 IST, & Post-market 15:35 IST runs
                if hhmm == settings.trading.PLANNER_PREMARKET_IST and self.last_planner_slot != f"{today}_PRE":
                    self.last_planner_slot = f"{today}_PRE"
                    res = self.run_planner_tracked("PRE_MARKET_0830")
                    self.alerts.broadcast(
                        f"Pre-Market Watchlist Ready: {res.get('summary', '')}",
                        symbol="WATCHLIST",
                        title="DHANVIX BY CMS 08:30 Pre-Market Plan",
                    )

                if (
                    now_ist.weekday() < 5
                    and "09:10" <= hhmm <= "09:14"
                    and self.last_daily_picks_date != today
                ):
                    self.last_daily_picks_date = today
                    self.refresh_cash_scanner(force=True)
                    self.send_daily_0910_alert()

                if "15:35" <= hhmm <= "15:40" and self.last_planner_slot != f"{today}_POST":
                    self.last_planner_slot = f"{today}_POST"
                    res = self.run_planner_tracked("POST_MARKET_1535")
                    self.alerts.broadcast(
                        f"Post-Market Plan Ready: {res.get('summary', '')}",
                        symbol="WATCHLIST",
                        title="DHANVIX BY CMS 15:35 Post-Market Plan",
                    )

                self.refresh_cash_scanner(force=True)
                self.refresh_trending_picks(max_picks=6, deep_analyze_count=3)
                self.analyze_symbol(self.active_symbol, timeframe=self.active_timeframe, enforce_time_rules=True, prefer_cache=False)
                self.monitor_active_picks_for_termination(now_ist=now_ist)
                self.push_5m_telegram_update(force=False, now_ist=now_ist)
                self.broadcast_state()
            except Exception as exc:
                logger.warning(f"Planner/market loop warning: {exc}")

            for _ in range(60):
                if not self.running:
                    return
                time.sleep(1.0)

    def _score_trending_candidates(self, stocks: List[Dict[str, Any]], max_picks: int = 6) -> List[Dict[str, Any]]:
        news_rows = self.storage.get_recent_news(limit=40)
        news_counts: Dict[str, int] = {}
        news_headline: Dict[str, str] = {}
        for item in news_rows:
            for tkr in (item.get("tickers") or []):
                tk = str(tkr).upper().strip()
                news_counts[tk] = news_counts.get(tk, 0) + 1
                news_headline.setdefault(tk, str(item.get("title") or ""))

        min_px = float(settings.trading.MIN_STOCK_PRICE_INR)
        ranked: List[Dict[str, Any]] = []
        for s in stocks:
            if float(s.get("ltp") or 0.0) < min_px:
                continue
            sym = s["symbol"]
            n_hits = news_counts.get(sym, 0)
            upcoming_bonus = 14.0 if (s.get("is_upcoming") or (float(s.get("vol_surge") or 0) >= 1.2 and abs(float(s.get("pct_change") or 0)) >= 0.7)) else 0.0
            new_ipo_bonus = 8.0 if s.get("is_new") else 0.0
            trend_score = float(s.get("priority_score") or 0.0) + upcoming_bonus + new_ipo_bonus + min(35.0, n_hits * 10.0)
            ranked.append({**s, "_trend_score": trend_score, "_news_hits": n_hits, "_catalyst": news_headline.get(sym, "")})
        ranked.sort(key=lambda x: x["_trend_score"], reverse=True)
        return ranked[:max(1, max_picks)]

    def _build_trending_picks_snapshot(self, max_picks: int = 6) -> List[Dict[str, Any]]:
        candidates = self._score_trending_candidates(self.scanner_stocks, max_picks=max_picks)
        picks: List[Dict[str, Any]] = []
        for idx, s in enumerate(candidates, 1):
            sym = s["symbol"]
            cached = self.analysis_cache.get(sym)
            dec = (cached or {}).get("decision") or {}
            ind = (cached or {}).get("indicators") or {}
            ltp = float(ind.get("ltp") or s.get("ltp") or 0.0)
            atr = max(0.5, float(ind.get("atr") or s.get("atr_14") or (ltp * 0.015)))
            direction = dec.get("candidate_direction") or ("LONG" if s.get("bias") != "BEARISH" else "SHORT")
            entry = float(dec.get("entry") or round(ltp, 2))
            if dec.get("sl"):
                sl = float(dec["sl"])
                t1 = float(dec.get("t1") or entry)
                t2 = float(dec.get("t2") or t1)
                rr = float(dec.get("rr") or 2.0)
            else:
                r_dist = max(0.3, 0.85 * atr)
                sl = round(max(0.5, entry - r_dist) if direction == "LONG" else entry + r_dist, 2)
                t1 = round(entry + 2.15 * r_dist if direction == "LONG" else max(0.5, entry - 2.15 * r_dist), 2)
                t2 = round(entry + 3.2 * r_dist if direction == "LONG" else max(0.5, entry - 3.2 * r_dist), 2)
                rr = round(abs(t1 - entry) / max(0.05, abs(entry - sl)), 2)

            conf = int((cached or {}).get("confidence") or min(88, max(50, int(45 + float(s.get("priority_score") or 20) * 0.45))))
            aiml = (cached or {}).get("aiml") or {}
            picks.append({
                "rank": idx,
                "symbol": sym,
                "name": s.get("name", sym),
                "sector": s.get("sector", "NSE"),
                "ltp": round(ltp, 2),
                "pct_change": round(float(s.get("pct_change") or 0.0), 2),
                "vol_surge": round(float(s.get("vol_surge") or 1.0), 2),
                "atr_14": round(atr, 2),
                "setup": s.get("setup", "TRENDING"),
                "direction": direction,
                "entry": round(entry, 2),
                "sl": round(sl, 2),
                "t1": round(t1, 2),
                "t2": round(t2, 2),
                "rr": rr,
                "confidence": conf,
                "ml_prob": round(max(float(aiml.get("ml_bull_prob") or 50.0), float(aiml.get("ml_bear_prob") or 50.0)), 1) if aiml else None,
                "ml_direction": aiml.get("ml_direction"),
                "ml_regime": aiml.get("regime"),
                "agreeing_factors": int(dec.get("agreeing_factors") or 0),
                "qty_shares": int(dec.get("qty_shares") or max(1, int(self.get_user_capital_profile()["buying_power_inr"] // max(1.0, entry)))),
                "news_hits": int(s.get("_news_hits") or 0),
                "catalyst": s.get("_catalyst") or "",
                "analyzed": bool(cached),
                "updated_ist": (cached or {}).get("updated_ist") or self.scanner_updated_ist or now_ist_str(),
            })
        return picks

    def refresh_trending_picks(self, max_picks: int = 6, deep_analyze_count: int = 3) -> List[Dict[str, Any]]:
        if not self.scanner_stocks:
            self.refresh_cash_scanner(force=True)
        candidates = self._score_trending_candidates(self.scanner_stocks, max_picks=max_picks)
        # Stagger continuous deep 8-agent chart/pattern/SMC/confluence analysis on top trending candidates
        analyzed_now = 0
        now_ts = time.time()
        # First fill uncached candidates, then refresh oldest cached entries
        ordered = sorted(
            candidates,
            key=lambda s: float((self.analysis_cache.get(s["symbol"]) or {}).get("_cached_ts", 0.0)),
        )
        for cand in ordered:
            if analyzed_now >= deep_analyze_count:
                break
            sym = cand["symbol"]
            prev_ts = float((self.analysis_cache.get(sym) or {}).get("_cached_ts", 0.0))
            if now_ts - prev_ts < 55.0 and prev_ts > 0:
                continue
            try:
                self.analyze_symbol(sym, timeframe="5m", enforce_time_rules=False, set_active=False, prefer_cache=False)
                analyzed_now += 1
            except Exception as exc:
                logger.warning(f"Background trending analysis error for {sym}: {exc}")

        picks = self._build_trending_picks_snapshot(max_picks=max_picks)
        with self.lock:
            self.trending_picks = picks
        return picks

    def analyze_symbol(
        self,
        symbol: str,
        timeframe: str = "5m",
        enforce_time_rules: bool = False,
        set_active: bool = True,
        prefer_cache: bool = False,
    ) -> Dict[str, Any]:
        sym = symbol.replace(".NS", "").strip().upper() or "RELIANCE"
        tf = "1d" if timeframe == "1d" else ("15m" if timeframe == "15m" else "5m")
        if set_active:
            self.active_symbol = sym
            self.active_timeframe = tf

        if prefer_cache:
            with self.lock:
                cached = self.analysis_cache.get(sym)
                if cached and cached.get("timeframe") == tf and (time.time() - float(cached.get("_cached_ts", 0))) < 75.0:
                    if set_active:
                        self.latest_analysis = cached
                    return cached

        if set_active:
            for ag in ("technical_agent", "pattern_agent", "smc_agent", "risk_agent", "confluence_agent"):
                self._set_agent_state(ag, "RUNNING", summary=f"Analyzing {sym} ({tf})...")

        try:
            df_5m = self.market_adapter.get_ohlcv(sym, interval="5m", period="5d")
            df_15m = self.market_adapter.get_ohlcv(sym, interval="15m", period="15d")
            df_1d = self.market_adapter.get_ohlcv(sym, interval="1d", period="1y") if tf == "1d" else None
            if tf == "1d" and df_1d is not None and not df_1d.empty:
                chart_df = df_1d
            else:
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
            daily = self._compute_real_daily_risk()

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
            tf_metrics = analyze_timeframe(chart_df, timeframe=tf)
            aiml_res = self.aiml_agent.predict_5m(sym, df_5m if not df_5m.empty else chart_df)
            smc_chart = self.smc_agent.analyze_df(
                sym, chart_df, pdh=tf_metrics.get("pdh", 0.0), pdl=tf_metrics.get("pdl", 0.0)
            )
            pat_chart = self.pattern_agent.analyze_df(
                sym, chart_df, orb_high=tf_metrics.get("orb_high", 0.0), orb_low=tf_metrics.get("orb_low", 0.0)
            )

            tail = chart_df.tail(220)
            start_pos = len(chart_df) - len(tail)
            for idx, row in tail.iterrows():
                candles_out.append({
                    "time": idx.strftime("%d %b %y") if tf == "1d" else idx.strftime("%d %b %H:%M"),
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
                "reasons": conf_res.reasons + aiml_res.reasons[:1],
                "aiml": aiml_res.data,
                "fibonacci": tf_metrics.get("fibonacci", {}),
                "ma20_200": tf_metrics.get("ma20_200", {}),
                "market_phase": tf_metrics.get("market_phase", {}),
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
                "_cached_ts": time.time(),
            }
            if tf_metrics.get("ma20_200", {}).get("cross_alert_valid") or tf_metrics.get("market_phase", {}).get("should_alert"):
                sig_rec = self._build_phase_signal_record(
                    sym,
                    float(tf_metrics.get("ltp") or 0.0),
                    float((self.latest_quotes.get(sym) or {}).get("pct_change") or 0.0),
                    {"timeframe": tf, "fibonacci": analysis_bundle["fibonacci"], "ma20_200": analysis_bundle["ma20_200"], "market_phase": analysis_bundle["market_phase"]},
                )
                with self.lock:
                    self.phase_signals = [sig_rec] + [p for p in self.phase_signals if not (p["symbol"] == sym and p["timeframe"] == tf)][:19]
                self._dispatch_ma_phase_alerts([sig_rec], max_per_cycle=1)
            with self.lock:
                self.analysis_cache[sym] = analysis_bundle
                if set_active:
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

    def get_user_capital_profile(self) -> Dict[str, Any]:
        cap_s = self.storage.get_setting("user_capital_inr")
        lev_s = self.storage.get_setting("user_leverage_x")
        tg_s = self.storage.get_setting("telegram_live_enabled", "true")
        cap = float(cap_s) if cap_s is not None else float(settings.trading.CAPITAL_INR)
        lev = max(1.0, min(5.0, float(lev_s) if lev_s is not None else float(settings.trading.INTRADAY_LEVERAGE_X)))
        buying_power = round(cap * lev, 2)
        return {
            "capital_inr": round(cap, 2),
            "leverage_x": lev,
            "buying_power_inr": buying_power,
            "telegram_live_enabled": str(tg_s).lower() == "true",
        }

    def set_user_capital_profile(self, capital_inr: float, leverage_x: float = 5.0) -> Dict[str, Any]:
        cap = max(1000.0, float(capital_inr))
        lev = max(1.0, min(5.0, float(leverage_x)))
        self.storage.set_setting("user_capital_inr", str(cap))
        self.storage.set_setting("user_leverage_x", str(lev))
        self.risk_agent.capital_inr = cap
        self.refresh_trending_picks(max_picks=6, deep_analyze_count=0)
        self.broadcast_state()
        return self.get_user_capital_profile()

    def set_telegram_auto(self, enabled: bool) -> Dict[str, Any]:
        self.storage.set_setting("telegram_live_enabled", "true" if enabled else "false")
        self.broadcast_state()
        return {"ok": True, "telegram_live_enabled": enabled}

    def _compute_real_daily_risk(self) -> Dict[str, Any]:
        prof = self.get_user_capital_profile()
        cap = float(prof["capital_inr"])
        lev = float(prof["leverage_x"])
        buying_power = float(prof["buying_power_inr"])
        max_risk_pct = float(settings.trading.MAX_RISK_PER_TRADE_PCT)
        risk_budget = round(cap * (max_risk_pct / 100.0), 2)
        loss_cap = -round(cap * (float(settings.trading.DAILY_LOSS_CAP_PCT) / 100.0), 2)
        today_prefix = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        journal = self.storage.get_signals_journal(limit=250)
        signals_today = sum(1 for j in journal if str(j.get("created_ist", "")).startswith(today_prefix))
        resolved = [
            j for j in journal
            if str(j.get("status", "")).upper() in ("WIN", "LOSS", "T1_HIT", "SL_HIT", "CLOSED")
        ]
        wins = sum(1 for j in resolved if float(j.get("realized_r") or 0.0) > 0)
        losses = sum(1 for j in resolved if float(j.get("realized_r") or 0.0) < 0)
        win_rate = round((wins / len(resolved)) * 100.0, 1) if resolved else None
        realized_r_today = round(
            sum(float(j.get("realized_r") or 0.0) for j in resolved if str(j.get("created_ist", "")).startswith(today_prefix)),
            2,
        )
        realized_inr = round(realized_r_today * risk_budget, 2) if realized_r_today else 0.0
        return {
            "capital_inr": cap,
            "leverage_x": lev,
            "buying_power_inr": buying_power,
            "available_capital_inr": buying_power,
            "max_risk_per_trade_pct": max_risk_pct,
            "risk_budget_per_trade_inr": risk_budget,
            "daily_loss_cap_inr": loss_cap,
            "max_trades_per_day": int(settings.trading.MAX_TRADES_PER_DAY),
            "trades_today": signals_today,
            "daily_realized_pnl_inr": realized_inr,
            "daily_locked": realized_inr <= loss_cap,
            "win_rate_pct": win_rate,
            "wins": wins,
            "losses": losses,
            "signals_total": len(journal),
            "telegram_live_enabled": prof["telegram_live_enabled"],
            "last_telegram_pulse_ist": self.last_tg_pulse_ist,
            "trading_mode": settings.trading.TRADING_MODE,
            "live_orders_enabled": settings.trading.ALLOW_LIVE_ORDERS,
        }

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
            window_status = "MARKET_CLOSED"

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
            "trading_mode": daily_stats.get("trading_mode", "DECISION_SUPPORT"),
            "live_orders_enabled": daily_stats.get("live_orders_enabled", False),
        }

    def _aiml_snapshot_map(self) -> Dict[str, Dict[str, Any]]:
        with self.lock:
            return {
                sym: dict(bundle.get("aiml") or {})
                for sym, bundle in self.analysis_cache.items()
                if bundle.get("aiml")
            }

    def get_daily_affordable_picks(
        self,
        capital_inr: Optional[float] = None,
        max_price: Optional[float] = None,
        leverage_x: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        if not self.scanner_stocks:
            self.refresh_cash_scanner(force=True)
        prof = self.get_user_capital_profile()
        cap = float(capital_inr or prof["capital_inr"])
        lev = float(leverage_x or prof["leverage_x"])
        return self.assistant.build_affordable_rally_picks(
            self.scanner_stocks,
            capital_inr=cap,
            max_price=max_price or settings.trading.MAX_AFFORDABLE_PICK_PRICE,
            top_n=5,
            leverage_x=lev,
            aiml_by_symbol=self._aiml_snapshot_map(),
        )

    def push_5m_telegram_update(self, force: bool = False, now_ist: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        """Pushes continuous 5m AI/ML + Pattern + 5x Rally picks to Telegram every 5 minutes or on force."""
        prof = self.get_user_capital_profile()
        if not force and not prof["telegram_live_enabled"]:
            return {"ok": False, "skipped": True, "reason": "Telegram auto-pulse paused"}
        dt = now_ist or datetime.datetime.now(IST)
        hhmm = dt.strftime("%H:%M")
        market_open = dt.weekday() < 5 and ("09:15" <= hhmm <= "15:30")
        now_ts = time.time()
        due_interval = (now_ts - self.last_tg_pulse_ts) >= float(settings.trading.TELEGRAM_PULSE_SECONDS)
        if not force and (not market_open or not due_interval):
            return {"ok": False, "skipped": True, "reason": "Outside 5m market interval"}

        picks = self.get_daily_affordable_picks(capital_inr=prof["capital_inr"], leverage_x=prof["leverage_x"])
        msg = self.assistant.format_5m_telegram_pulse(
            picks=picks,
            active_analysis=self.latest_analysis,
            capital_inr=prof["capital_inr"],
            leverage_x=prof["leverage_x"],
        )
        channels = ["NTFY", "TELEGRAM"]
        outcomes = self.alerts.broadcast(
            msg,
            symbol="5M_AI_PULSE",
            channels=channels,
            title="DHANVIX BY CMS 5m AI/ML Update",
            priority="default",
        )
        self.last_tg_pulse_ts = now_ts
        self.last_tg_pulse_ist = now_ist_str()
        return {"ok": True, "message": msg, "outcomes": outcomes, "sent_ist": self.last_tg_pulse_ist}

    def send_daily_0910_alert(
        self,
        capital_inr: Optional[float] = None,
        max_price: Optional[float] = None,
    ) -> Dict[str, Any]:
        prof = self.get_user_capital_profile()
        cap = float(capital_inr or prof["capital_inr"])
        lev = float(prof["leverage_x"])
        max_px = float(max_price or settings.trading.MAX_AFFORDABLE_PICK_PRICE)
        picks = self.get_daily_affordable_picks(capital_inr=cap, max_price=max_px, leverage_x=lev)
        today_str = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        if picks:
            self.storage.upsert_monitored_picks(today_str, picks)
        msg = self.assistant.format_daily_0910_alert(picks, capital_inr=cap, max_price=max_px, detailed=False, leverage_x=lev)
        outcomes = self.alerts.broadcast(
            msg,
            symbol="0910_PICKS",
            title=f"DHANVIX BY CMS 09:10 AM 5x Top Picks (<=₹{max_px:.0f})",
            priority="high",
        )
        return {"ok": True, "picks": picks, "message": msg, "outcomes": outcomes}

    def monitor_active_picks_for_termination(self, now_ist: Optional[datetime.datetime] = None) -> List[str]:
        """Monitors today's tracked picks for SL breach, 09:15 gap invalidation, +1R/T1 hits, & 15:10 exit."""
        dt = now_ist or datetime.datetime.now(IST)
        today_str = dt.strftime("%Y-%m-%d")
        hhmm = dt.strftime("%H:%M")
        picks = self.storage.get_monitored_picks(today_str)
        alerts_sent: List[str] = []

        # 15:10 IST Hard Exit Guard across all active picks
        if settings.trading.FORCE_EXIT_ALERT_TIME <= hhmm <= "15:29":
            active = [p for p in picks if p["status"] == "ACTIVE" and "TIME_EXIT_1510" not in p["notified_events"]]
            if active:
                syms = ", ".join(p["symbol"] for p in active)
                msg = f"TERMINATE ALL / HARD EXIT (15:10 IST): Exit {syms} immediately before MIS square-off."
                self.alerts.broadcast(msg, symbol="1510_EXIT", title="URGENT: 15:10 Exit Guard", priority="urgent")
                for p in active:
                    self.storage.record_monitored_pick_event(today_str, p["symbol"], "TIME_EXIT_1510", "EXITED_1510")
                alerts_sent.append(msg)

        if not picks:
            return alerts_sent

        for p in picks:
            if p["status"] != "ACTIVE":
                continue
            sym = p["symbol"]
            evts = p["notified_events"]
            q = self.latest_quotes.get(sym) or {}
            ltp = float(q.get("ltp") or 0.0)
            day_open = float(q.get("day_open") or ltp)
            if ltp <= 0:
                continue

            is_buy = str(p["direction"]).upper() == "BUY"
            entry = float(p["entry_price"])
            sl = float(p["stop_loss"])
            t1 = float(p["target_1"])
            risk_per_sh = max(0.05, abs(entry - sl))

            # 09:15 Gap Breach Check
            if "09:15" <= hhmm <= "09:25" and day_open > 0 and "GAP_TERM" not in evts:
                gap_bad = (day_open <= sl) if is_buy else (day_open >= sl)
                if gap_bad:
                    msg = f"TERMINATE NOW ({sym}): 09:15 Open ₹{day_open:.2f} breached SL ₹{sl:.2f}. Skip/Exit setup immediately."
                    self.alerts.broadcast(msg, symbol=sym, title=f"URGENT: TERMINATE {sym}", priority="urgent")
                    self.storage.record_monitored_pick_event(today_str, sym, "GAP_TERM", "TERMINATED")
                    alerts_sent.append(msg)
                    continue

            # Stop Loss Breach / Reversal Invalidation
            sl_hit = (ltp <= sl) if is_buy else (ltp >= sl)
            if sl_hit and "SL_TERM" not in evts:
                msg = f"TERMINATE NOW ({sym} {p['direction']}): LTP ₹{ltp:.2f} hit SL ₹{sl:.2f}. Exit trade to cap 1% risk."
                self.alerts.broadcast(msg, symbol=sym, title=f"URGENT: TERMINATE {sym}", priority="urgent")
                self.storage.record_monitored_pick_event(today_str, sym, "SL_TERM", "TERMINATED")
                alerts_sent.append(msg)
                continue

            # Target 1 Reached
            t1_hit = (ltp >= t1) if is_buy else (ltp <= t1)
            if t1_hit and "T1_HIT" not in evts:
                msg = f"TARGET 1 HIT ({sym}): LTP ₹{ltp:.2f} reached T1 ₹{t1:.2f}. Book partial & trail remaining SL."
                self.alerts.broadcast(msg, symbol=sym, title=f"T1 HIT: {sym}", priority="high")
                self.storage.record_monitored_pick_event(today_str, sym, "T1_HIT", "T1_HIT")
                alerts_sent.append(msg)
                continue

            # +1R Milestone -> Move SL to Cost
            one_r_hit = (ltp >= entry + risk_per_sh) if is_buy else (ltp <= entry - risk_per_sh)
            if one_r_hit and "ONE_R_BE" not in evts:
                msg = f"+1R SECURED ({sym}): LTP ₹{ltp:.2f}. Move Stop Loss to cost ₹{entry:.2f} (risk-free)."
                self.alerts.broadcast(msg, symbol=sym, title=f"+1R Trail: {sym}", priority="default")
                self.storage.record_monitored_pick_event(today_str, sym, "ONE_R_BE")
                alerts_sent.append(msg)

        return alerts_sent

    def _held_positions_monitor_loop(self):
        """Dedicated background thread checking user-bought positions every 25s across all agents — even when website is closed."""
        while self.running:
            try:
                active = self.storage.get_active_user_positions()
                if active:
                    self.refresh_news_tracked() if (time.time() - self.news_last_refresh_ts) > 180.0 else None
                    self.monitor_user_held_positions(analyze_fresh=True)
                    self.broadcast_state()
            except Exception as exc:
                logger.warning(f"Held position monitor warning: {exc}")
            for _ in range(25):
                if not self.running:
                    return
                time.sleep(1.0)

    def _extract_symbol_from_text(self, txt: str) -> Optional[str]:
        parsed = parse_natural_query(txt)
        noise = {"HAVE", "BOUGHT", "BUYED", "PURCHASED", "ENTERED", "HOLDING", "SOLD", "EXITED", "CLOSED", "SHORTED", "MONITOR", "TRACK", "PLEASE", "STOCK", "SHARES", "SHARE", "POSITION", "TRADE", "IMMEDIATELY", "ASAP"}
        for s in parsed.get("symbols") or []:
            if s.upper() not in noise:
                return s.upper()
        # Check explicit word match in NSE universe if lowercase e.g. "i bought reliance"
        try:
            from core.nse_universe import get_nse_universe
            eq_set = get_nse_universe().get("eq_set", set())
        except Exception:
            eq_set = set()
        tokens = re.findall(r"[A-Za-z][A-Za-z0-9&-]{1,15}", txt.upper())
        for tok in tokens:
            clean = tok.replace(".NS", "")
            if clean in noise:
                continue
            if clean in eq_set or clean in SYMBOL_TO_SECTOR:
                return clean
        return None

    def register_user_position_from_text(self, txt: str) -> Dict[str, Any]:
        """Parses 'I bought <SYMBOL> [at <price>] [qty <N>] [sl <price>]' and starts all-agent monitoring."""
        sym = self._extract_symbol_from_text(txt)
        if not sym:
            return {"ok": False, "error": "Could not identify the stock symbol. Example: 'I bought TATASTEEL' or 'I bought RELIANCE at 1345'."}

        low = txt.lower()
        side = "SELL" if any(w in low for w in ("shorted", "i shorted", "sold fresh")) else "BUY"

        m_px = re.search(r"(?:@|at|price|px|for)\s*(?:₹|rs\.?)?\s*(\d+(?:\.\d+)?)", low)
        m_qty = re.search(r"(\d{1,5})\s*(?:sh|shares|qty|lots?)\b", low)
        m_sl = re.search(r"\bsl\s*[:=@]?\s*(?:₹|rs\.?)?\s*(\d+(?:\.\d+)?)", low)

        bundle = self.analyze_symbol(sym, timeframe="5m", enforce_time_rules=False, set_active=False, prefer_cache=False)
        ind = (bundle or {}).get("indicators") or {}
        dec = (bundle or {}).get("decision") or {}
        q = self.latest_quotes.get(sym) or {}
        live_ltp = float(ind.get("ltp") or q.get("ltp") or 0.0)
        if live_ltp <= 0:
            q_live = self.market_adapter.get_quote(sym)
            live_ltp = float((q_live or {}).get("ltp") or 0.0)
            if live_ltp > 0:
                with self.lock:
                    self.latest_quotes[sym] = q_live
        if live_ltp <= 0:
            return {"ok": False, "error": f"Unable to fetch live quote for {sym}. Check spelling (e.g. 'I bought TATASTEEL')."}

        buy_price = round(float(m_px.group(1)), 2) if m_px else round(live_ltp, 2)
        atr = max(0.5, float(ind.get("atr") or q.get("atr_14") or (buy_price * 0.015)))
        if m_sl:
            sl = round(float(m_sl.group(1)), 2)
        elif dec.get("sl") and ((side == "BUY" and float(dec["sl"]) < buy_price) or (side == "SELL" and float(dec["sl"]) > buy_price)):
            sl = round(float(dec["sl"]), 2)
        else:
            r_dist = max(0.5, 0.9 * atr)
            sl = round(max(0.5, buy_price - r_dist) if side == "BUY" else buy_price + r_dist, 2)

        risk_dist = max(0.5, abs(buy_price - sl))
        t1 = round(buy_price + 2.1 * risk_dist if side == "BUY" else max(0.5, buy_price - 2.1 * risk_dist), 2)
        t2 = round(buy_price + 3.1 * risk_dist if side == "BUY" else max(0.5, buy_price - 3.1 * risk_dist), 2)

        prof = self.get_user_capital_profile()
        default_qty = max(1, int(prof["buying_power_inr"] // max(1.0, buy_price)))
        qty = int(m_qty.group(1)) if m_qty else default_qty

        pos = self.storage.upsert_user_position(
            symbol=sym,
            side=side,
            qty=qty,
            buy_price=buy_price,
            stop_loss=sl,
            target_1=t1,
            target_2=t2,
        )
        today_str = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        self.storage.upsert_monitored_picks(today_str, [{
            "symbol": sym,
            "direction": side,
            "entry": buy_price,
            "sl": sl,
            "t1": t1,
            "t2": t2,
            "rr": round(abs(t1 - buy_price) / risk_dist, 2),
            "ltp": live_ltp,
        }])

        # Check immediately if threats are already active at entry time
        immediate_warnings = self.monitor_user_held_positions(analyze_fresh=False)
        return {"ok": True, "position": pos, "immediate_warnings": immediate_warnings}

    def monitor_user_held_positions(
        self,
        now_ist: Optional[datetime.datetime] = None,
        analyze_fresh: bool = True,
    ) -> List[str]:
        """Runs all agents against active user-bought positions and fires urgent SELL ASAP alerts on threat."""
        positions = self.storage.get_active_user_positions()
        if not positions:
            return []

        dt = now_ist or datetime.datetime.now(IST)
        hhmm = dt.strftime("%H:%M")
        now_ts = time.time()
        alerts_sent: List[str] = []
        recent_news = self.storage.get_recent_news(limit=30)

        for pos in positions:
            sym = pos["symbol"]
            pos_id = pos["id"]
            is_buy = str(pos["side"]).upper() != "SELL"
            buy_px = float(pos["buy_price"])
            sl = float(pos["stop_loss"])
            t1 = float(pos["target_1"])
            evts = pos.get("notified_events") or {}

            bundle = None
            with self.lock:
                cached = self.analysis_cache.get(sym)
                q = dict(self.latest_quotes.get(sym) or {})

            if analyze_fresh:
                stale = not cached or (now_ts - float(cached.get("_cached_ts", 0))) > 20.0
                if stale:
                    try:
                        bundle = self.analyze_symbol(sym, timeframe="5m", enforce_time_rules=False, set_active=False, prefer_cache=False)
                    except Exception:
                        bundle = cached
                else:
                    bundle = cached
                if not q:
                    try:
                        q = self.market_adapter.get_quote(sym)
                        if float((q or {}).get("ltp") or 0) > 0:
                            with self.lock:
                                self.latest_quotes[sym] = q
                    except Exception:
                        pass
            else:
                bundle = cached

            ind = (bundle or {}).get("indicators") or {}
            ltp = float(q.get("ltp") or ind.get("ltp") or 0.0)
            if ltp <= 0:
                continue

            threats: List[str] = []
            urgent_reason = None

            # 1. Stop Loss Breach
            sl_hit = (ltp <= sl) if is_buy else (ltp >= sl)
            if sl_hit:
                threats.append(f"SL breached (₹{ltp:.2f} vs SL ₹{sl:.2f})")
                urgent_reason = "SL_BREACH"

            # 2. 15:10 IST Forced Intraday Exit
            if dt.weekday() < 5 and settings.trading.FORCE_EXIT_ALERT_TIME <= hhmm <= "15:29":
                threats.append(f"15:10 IST square-off exit window ({hhmm} IST)")
                urgent_reason = urgent_reason or "TIME_EXIT_1510"

            # 3. Breaking Adverse News Catalyst
            adverse_sent = "BEARISH" if is_buy else "BULLISH"
            for n in recent_news:
                tkrs = [str(t).upper() for t in (n.get("tickers") or [])]
                if (sym in tkrs or sym.lower() in str(n.get("title") or "").lower()) and n.get("sentiment") == adverse_sent and int(n.get("strength") or 1) >= 4:
                    threats.append(f"Adverse news: {str(n.get('title') or '')[:80]}")
                    urgent_reason = urgent_reason or "NEGATIVE_NEWS"
                    break

            # 4. Technical (VWAP + EMA) Reversal
            if bundle and not bundle.get("error"):
                dec = bundle.get("decision") or {}
                aiml = bundle.get("aiml") or {}
                ma = bundle.get("ma20_200") or {}
                ph = bundle.get("market_phase") or {}
                scores = dec.get("agent_scores") or {}

                vwap = float(ind.get("vwap") or 0.0)
                ema9 = float(ind.get("ema9") or 0.0)
                ema21 = float(ind.get("ema21") or 0.0)
                if is_buy and vwap > 0 and ltp < vwap * 0.996 and ema9 > 0 and ema21 > 0 and ema9 < ema21:
                    threats.append("Technical: Lost VWAP & bearish EMA 9/21 cross")
                elif not is_buy and vwap > 0 and ltp > vwap * 1.004 and ema9 > 0 and ema21 > 0 and ema9 > ema21:
                    threats.append("Technical: Reclaimed VWAP & bullish EMA 9/21 cross")

                # 5. MA 20/200 Crossing or Downtrend Phase Shift
                if is_buy and (ma.get("cross_status") == "DEATH_CROSS_20_200" or "DOWNTREND" in str(ph.get("expected_change") or "")):
                    threats.append(f"MA/Phase shift: {ph.get('expected_change') or ma.get('cross_status')}")
                elif not is_buy and (ma.get("cross_status") == "GOLDEN_CROSS_20_200" or "UPTREND" in str(ph.get("expected_change") or "")):
                    threats.append(f"MA/Phase shift: {ph.get('expected_change') or ma.get('cross_status')}")

                # 6. 5m AI/ML Flip
                ml_dir = str(aiml.get("ml_direction") or "").upper()
                if is_buy and ml_dir == "SHORT" and float(aiml.get("ml_bear_prob") or 50.0) >= 62.0:
                    threats.append(f"5m AI/ML flipped SHORT ({aiml.get('ml_bear_prob')}%)")
                elif not is_buy and ml_dir == "LONG" and float(aiml.get("ml_bull_prob") or 50.0) >= 62.0:
                    threats.append(f"5m AI/ML flipped LONG ({aiml.get('ml_bull_prob')}%)")

                # 7. SMC / Pattern Bearish Consensus
                if is_buy and int(scores.get("smc_agent", 0)) < 0 and int(scores.get("pattern_agent", 0)) < 0:
                    threats.append("SMC & Chart Pattern bearish reversal")
                elif not is_buy and int(scores.get("smc_agent", 0)) > 0 and int(scores.get("pattern_agent", 0)) > 0:
                    threats.append("SMC & Chart Pattern bullish reversal")

            should_sell_asap = bool(urgent_reason) or len(threats) >= 2
            pnl_pct = ((ltp - buy_px) / max(0.05, buy_px) * 100.0) * (1 if is_buy else -1)

            if should_sell_asap:
                evt_key = urgent_reason or "MULTI_AGENT_DANGER"
                last_sent_ts = float(evts.get(evt_key, 0.0))
                cooldown = 86400.0 if evt_key in ("SL_BREACH", "TIME_EXIT_1510") else 300.0
                if (now_ts - last_sent_ts) >= cooldown:
                    exit_cmd = "SELL ASAP" if is_buy else "COVER / EXIT SHORT ASAP"
                    msg = (
                        f"URGENT {exit_cmd}: {sym} NOW!\n"
                        f"Live Price: ₹{ltp:.2f} (Your Entry: ₹{buy_px:.2f} | P&L {pnl_pct:+.2f}% | SL: ₹{sl:.2f})\n"
                        f"Why: {' · '.join(threats)}\n"
                        f"Action: Exit in your broker immediately! Reply 'SOLD {sym}' once closed."
                    )
                    self.alerts.broadcast(
                        msg,
                        symbol=f"{sym}_SELL_ASAP",
                        channels=["NTFY", "TELEGRAM"],
                        title=f"URGENT: SELL {sym} ASAP @ Rs.{ltp:.2f}",
                        priority="urgent",
                    )
                    self.storage.record_user_position_event(
                        pos_id, evt_key, now_ts, new_status="SELL_WARNED", warning_reason="; ".join(threats)
                    )
                    alerts_sent.append(msg)
                continue

            # Target 1 Reached Alert
            t1_hit = (ltp >= t1) if is_buy else (ltp <= t1)
            if t1_hit and "T1_HIT" not in evts:
                msg = (
                    f"TARGET HIT: {sym} reached ₹{ltp:.2f} (Target ₹{t1:.2f} | +{abs(pnl_pct):.2f}%)\n"
                    f"Action: Book profit or move SL up to cost ₹{buy_px:.2f}. Reply 'SOLD {sym}' after exit."
                )
                self.alerts.broadcast(
                    msg,
                    symbol=f"{sym}_TARGET",
                    channels=["NTFY", "TELEGRAM"],
                    title=f"TARGET HIT: {sym}",
                    priority="high",
                )
                self.storage.record_user_position_event(pos_id, "T1_HIT", now_ts)
                alerts_sent.append(msg)

        return alerts_sent

    def answer_assistant_query(
        self,
        question: str,
        capital_inr: Optional[float] = None,
        max_price: Optional[float] = None,
        detailed: Optional[bool] = None,
    ) -> Dict[str, Any]:
        now_ts = time.time()
        q_low = (question or "").lower()
        # Background planner loop already refreshes every 60s; avoid blocking interactive HTTP chat with 40-stock scans on low-CPU hosts
        if not self.scanner_stocks or (now_ts - self.scanner_last_refresh_ts) > 180.0:
            self.refresh_cash_scanner(force=True)
            if not self.trending_picks:
                self.refresh_trending_picks(max_picks=6, deep_analyze_count=1)
        asking_news = any(k in q_low for k in ("news", "headline", "catalyst", "announcement", "why "))
        if (asking_news and (now_ts - self.news_last_refresh_ts) > 60.0) or (now_ts - self.news_last_refresh_ts) > 300.0:
            self.refresh_news_tracked()

        st = self.get_dashboard_state()
        return self.assistant.answer_query(
            question,
            state=st,
            symbol_analysis_fn=lambda sym: self.analyze_symbol(
                sym, timeframe=self.active_timeframe, enforce_time_rules=False, set_active=False, prefer_cache=True
            ),
            symbol_lookup_fn=lambda sym: self.lookup_stock(sym),
            capital_override=capital_inr,
            max_price_override=max_price,
            detailed_override=detailed,
        )

    def _handle_telegram_query(self, txt: str) -> str:
        raw = txt.strip()
        low = raw.lower()
        if low in ("/start", "/help", "help"):
            return (
                "DHANVIX BY CMS AI BOT Ready.\n"
                "Commands & Natural Language:\n"
                "- 'I bought TATASTEEL' (or 'I bought RELIANCE at 1345 sl 1330') -> starts 24x7/live all-agent monitoring & urgent SELL ASAP alerts\n"
                "- 'Sold TATASTEEL' (or 'Sold all') -> stops monitoring exited trade\n"
                "- 'Status' / '/positions' -> check your live monitored holdings\n"
                "- '/picks' -> simple BUY/Target/SL/Exit calls (only non-penny >=₹90)\n"
                "- 'more info SUZLON' -> full technical & news breakdown"
            )

        if low in ("/picks", "/rally", "/top5", "picks"):
            picks = self.get_daily_affordable_picks(
                capital_inr=settings.trading.ASSISTANT_DEFAULT_CAPITAL_INR,
                max_price=settings.trading.MAX_AFFORDABLE_PICK_PRICE,
            )
            return self.assistant.format_daily_0910_alert(
                picks,
                capital_inr=settings.trading.ASSISTANT_DEFAULT_CAPITAL_INR,
                max_price=settings.trading.MAX_AFFORDABLE_PICK_PRICE,
                detailed=False,
            )

        # Exit / Sold Intent
        is_sold = bool(re.search(r"\b(?:i(?:'?ve|\s+have)?\s+sold|sold|exited|closed|squared\s+off|/sold|/exit)\b", low))
        if is_sold and not re.search(r"\b(?:should|can|if|when|why)\b", low):
            if "all" in re.findall(r"[a-z]+", low):
                closed = self.storage.close_user_position(None)
                return f"Monitoring stopped for: {', '.join(closed)}." if closed else "No active monitored holdings right now."
            sym = self._extract_symbol_from_text(raw)
            if not sym:
                active = self.storage.get_active_user_positions()
                if len(active) == 1:
                    sym = active[0]["symbol"]
            if sym:
                closed = self.storage.close_user_position(sym)
                if closed:
                    return f"Exited & stopped live monitoring for {sym}."
                return f"{sym} was not in your active monitored holdings."
            return "Please specify which stock you sold (example: 'Sold TATASTEEL' or 'Sold all')."

        # Bought / Holding Intent (never hijack "should i buy / which stock to buy")
        is_bought = bool(
            re.search(r"\b(?:i(?:'?ve|\s+have)?\s+bought|bought|buyed|purchased|entered|holding|took\s+(?:a\s+)?(?:trade|buy|position)|/bought)\b", low)
        ) and not re.search(r"\b(?:should|can|could|shall|which|what|if|when|good\s+to)\b", low)
        if is_bought:
            reg = self.register_user_position_from_text(raw)
            if not reg.get("ok"):
                return reg.get("error", "Could not start position tracking.")
            p = reg["position"]
            lines = [
                f"LIVE MONITORING ACTIVE: {p['side']} {p['symbol']} @ ₹{p['buy_price']:.2f}",
                f"Target: ₹{p['target_1']:.2f} (T2 ₹{p['target_2']:.2f}) | SL: ₹{p['stop_loss']:.2f} | Exit: 15:10 IST",
                "All agents active (Technical 5m/15m, MA 20/200, SMC, Pattern, AI/ML, News, Risk). I will alert SELL ASAP immediately if anything turns wrong.",
                f"Reply 'Sold {p['symbol']}' when you exit.",
            ]
            if reg.get("immediate_warnings"):
                lines.append("")
                lines.append("IMMEDIATE WARNING RIGHT NOW:")
                lines.extend(reg["immediate_warnings"])
            return "\n".join(lines)

        # Status Intent
        if low in ("/positions", "/holding", "/holdings", "/status", "status", "holding", "my trades", "my stocks", "what am i holding"):
            active = self.storage.get_active_user_positions()
            if not active:
                return "No active holdings under watch. Reply 'I bought <STOCK>' (example: 'I bought TATASTEEL') to activate all-agent SELL ASAP monitoring."
            out_lines = [f"ACTIVELY MONITORED POSITIONS ({len(active)}):"]
            for p in active:
                q = self.latest_quotes.get(p["symbol"]) or {}
                ltp = float(q.get("ltp") or p["buy_price"])
                is_buy = p["side"] != "SELL"
                pnl = ((ltp - p["buy_price"]) / max(0.05, p["buy_price"]) * 100.0) * (1 if is_buy else -1)
                warn = f" | WARNING: {p['warning_reason']}" if p.get("warning_reason") else " | Agents: OK"
                out_lines.append(
                    f"- {p['side']} {p['symbol']} @ ₹{p['buy_price']:.2f} (Now ₹{ltp:.2f}, {pnl:+.2f}%) | Target ₹{p['target_1']:.2f} | SL ₹{p['stop_loss']:.2f}{warn}"
                )
            return "\n".join(out_lines)

        res = self.answer_assistant_query(txt)
        return res.get("answer", "Unable to analyze right now.")

    def get_dashboard_state(self) -> Dict[str, Any]:
        with self.lock:
            analysis = self.latest_analysis
            scanner = list(self.scanner_stocks)
            scanner_updated = self.scanner_updated_ist
            scanner_err = self.scanner_error
            quotes_snapshot = dict(self.latest_quotes)
            agent_status_list = list(self.agent_status.values())
            adapters_health = {k: dict(v) for k, v in self.adapters_health.items()}
            trending_picks = list(self.trending_picks)
        if not trending_picks and scanner:
            trending_picks = self._build_trending_picks_snapshot(max_picks=6)

        # Enrich watchlist with real-time 09:15 IST gap validity check
        wl = self.storage.get_latest_watchlist()
        if wl.get("items"):
            wl["items"] = self.planner_agent.verify_gap_validity(wl["items"], quotes_by_symbol=quotes_snapshot)

        daily_risk = self._compute_real_daily_risk()
        daily_picks = self.assistant.build_affordable_rally_picks(
            scanner,
            capital_inr=daily_risk["capital_inr"],
            max_price=settings.trading.MAX_AFFORDABLE_PICK_PRICE,
            top_n=5,
            leverage_x=daily_risk["leverage_x"],
            aiml_by_symbol=self._aiml_snapshot_map(),
        )
        news_rows = self.storage.get_recent_news(limit=40)
        scoreboard = self.storage.get_strategy_stats()
        journal = self.storage.get_signals_journal(limit=40)
        alert_channels = self.alerts.channel_status()
        agents_directory = self.build_agents_directory(
            analysis=analysis,
            scanner=scanner,
            news=news_rows,
            wl=wl,
            scoreboard=scoreboard,
            journal=journal,
            daily_risk=daily_risk,
            daily_picks=daily_picks,
            agent_status_list=agent_status_list,
            adapters_health=adapters_health,
            alert_channels=alert_channels,
        )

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
            "simulated_paper": False,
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
            "trending_picks": trending_picks,
            "phase_signals": list(self.phase_signals),
            "daily_picks": daily_picks,
            "held_positions": self.storage.get_active_user_positions(),
            "alert_channels": alert_channels,
            "gemini_enabled": bool((settings.ai.GEMINI_API_KEY or "").strip()),
            "news": news_rows,
            "watchlist": wl,
            "scoreboard": scoreboard,
            "agent_accuracy": self.backtest_agent.compute_per_agent_accuracy(),
            "journal": journal,
            "daily_risk": daily_risk,
            "risk_banner": self._compute_risk_banner(daily_risk, decision),
            "agent_status": agent_status_list,
            "agents_directory": agents_directory,
            "adapters_health": adapters_health,
            "agent_logs": self.storage.get_agent_logs(limit=60),
            "alerts": self.storage.get_alerts(limit=25),
        }

    def build_agents_directory(
        self,
        analysis: Optional[Dict[str, Any]],
        scanner: List[Dict[str, Any]],
        news: List[Dict[str, Any]],
        wl: Dict[str, Any],
        scoreboard: List[Dict[str, Any]],
        journal: List[Dict[str, Any]],
        daily_risk: Dict[str, Any],
        daily_picks: List[Dict[str, Any]],
        agent_status_list: List[Dict[str, Any]],
        adapters_health: Dict[str, Dict[str, Any]],
        alert_channels: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """Builds rich per-agent live telemetry describing exactly what each agent is doing."""
        status_map = {a["agent_name"]: dict(a) for a in agent_status_list}
        a_obj = analysis or {}
        active_sym = a_obj.get("symbol") or self.active_symbol
        ind = a_obj.get("indicators") or {}
        decision = a_obj.get("decision") or {}
        patterns = a_obj.get("patterns") or []
        smc_zones = a_obj.get("smc_zones") or []
        wl_items = wl.get("items") or []
        today_str = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        monitored = self.storage.get_monitored_picks(today_str)

        bull_news = sum(1 for n in news if n.get("sentiment") == "BULLISH")
        bear_news = sum(1 for n in news if n.get("sentiment") == "BEARISH")
        valid_wl = sum(1 for x in wl_items if x.get("gap_status") == "VALID")
        active_strats = sum(1 for s in scoreboard if not s.get("auto_disabled"))
        disabled_strats = sum(1 for s in scoreboard if s.get("auto_disabled"))
        vetoes = decision.get("risk_vetoes") or []

        meta = {
            "news_agent": {
                "role": "RSS (ET Markets, Moneycontrol, Livemint, Business Standard) & NSE/BSE filings scorer",
                "data_sources": "Live RSS + Public NSE Pages",
                "currently_doing": f"Polling financial RSS & NSE announcements; {len(news)} articles scored ({bull_news} Bullish / {bear_news} Bearish).",
                "inputs": {"Active Symbol": active_sym, "RSS Health": (adapters_health.get("rss") or {}).get("status", "IDLE"), "Scraper": (adapters_health.get("scraper") or {}).get("status", "IDLE")},
                "outputs": {"Stored Headlines": len(news), "Bullish / Bearish": f"{bull_news} / {bear_news}", "Latest": news[0]["title"][:60] if news else "None yet"},
                "action": {"id": "sync_news", "label": "SYNC NEWS NOW"},
            },
            "planner_agent": {
                "role": "08:30 & 15:30 IST Top-5 Setup Ranker (R:R >= 1:2) & 09:15 Opening Gap Verifier",
                "data_sources": "yfinance Daily/5m + News Catalysts + Risk Sizing",
                "currently_doing": f"Monitoring {len(wl_items)} Top-5 planned setups ({valid_wl} verified VALID post-09:15) from session {wl.get('session') or 'AUTO'}.",
                "inputs": {"Universe": f"{len(scanner)} NSE Cash EQ", "Min R:R": f"1:{settings.trading.MIN_PLANNER_RR}", "Session": wl.get("session") or "SCHEDULED"},
                "outputs": {"Ranked Setups": len(wl_items), "Top Planned": wl_items[0]["symbol"] if wl_items else "None", "Gap Verified Valid": valid_wl},
                "action": {"id": "run_planner", "label": "RUN TOP-5 PLANNER"},
            },
            "technical_agent": {
                "role": "5m/15m Multi-Timeframe VWAP, EMA 9/21/50, RSI14, MACD, Supertrend, ATR, ORB & CPR",
                "data_sources": "yfinance Real Intraday Bars",
                "currently_doing": f"Tracking {active_sym} ({self.active_timeframe}) at LTP ₹{ind.get('ltp', '—')} vs VWAP ₹{ind.get('vwap', '—')} (RSI {ind.get('rsi', '—')}).",
                "inputs": {"Symbol": active_sym, "Timeframe": self.active_timeframe, "Feed": (adapters_health.get("yfinance") or {}).get("status", "IDLE")},
                "outputs": {"LTP": f"₹{ind['ltp']}" if ind.get("ltp") else "—", "VWAP": f"₹{ind['vwap']}" if ind.get("vwap") else "—", "EMA 9/21": f"{ind.get('ema9', '—')} / {ind.get('ema21', '—')}", "RelVol / ATR": f"{ind.get('rel_volume', '—')}x / ₹{ind.get('atr', '—')}"},
                "action": {"id": "analyze_active", "label": "ANALYZE ACTIVE SYMBOL"},
            },
            "pattern_agent": {
                "role": "Candlestick & Structure Patterns (ORB, Flags, Triangles, Double Top/Bottom, Engulfing, Gaps)",
                "data_sources": "5m Intraday OHLC Bars",
                "currently_doing": f"Scanning {active_sym} candles for breakout/reversal setups; detected {len(patterns)} active pattern(s).",
                "inputs": {"Symbol": active_sym, "15m ORB": f"{ind.get('orb_low', '—')} – {ind.get('orb_high', '—')}"},
                "outputs": {"Patterns Detected": len(patterns), "Lead Pattern": f"{patterns[0].get('name')} ({patterns[0].get('bias')})" if patterns else "None", "PDH / PDL": f"{ind.get('pdh', '—')} / {ind.get('pdl', '—')}"},
                "action": {"id": "analyze_active", "label": "RESCAN PATTERNS"},
            },
            "smc_agent": {
                "role": "Smart Money Concepts (BOS, CHoCH, Order Blocks, FVG, Liquidity Sweeps, Premium/Discount)",
                "data_sources": "5m Institutional Swing Structure",
                "currently_doing": f"Overlaying institutional liquidity zones on {active_sym}: {len(smc_zones)} active zones computed.",
                "inputs": {"Symbol": active_sym, "Timeframe": self.active_timeframe},
                "outputs": {
                    "Zones Marked": len(smc_zones),
                    "Primary Zone": (
                        f"{smc_zones[0].get('kind')} {smc_zones[0].get('direction')} "
                        f"({float(smc_zones[0].get('low') or 0):.2f}–{float(smc_zones[0].get('high') or 0):.2f})"
                        if smc_zones else "None"
                    ),
                },
                "action": {"id": "open_chart", "label": "VIEW SMC CHART"},
            },
            "risk_agent": {
                "role": "Capital & Rule Enforcer with Veto Power (1% risk, 3/day cap, anti-chase, time guard, <=10% charges)",
                "data_sources": "Account Ledger + NSE MIS Statutory Cost Model",
                "currently_doing": f"Enforcing {settings.trading.MAX_RISK_PER_TRADE_PCT}% max risk (₹{daily_risk.get('risk_budget_per_trade_inr', 1000):,.0f}) & 15:10 IST exit guard on {active_sym}.",
                "inputs": {"Capital": f"₹{daily_risk.get('capital_inr', 100000):,.0f}", "Max Trades/Day": settings.trading.MAX_TRADES_PER_DAY, "Exit Guard": f"{settings.trading.FORCE_EXIT_ALERT_TIME} IST"},
                "outputs": {"Daily Lock": "LOCKED" if daily_risk.get("daily_locked") else "UNLOCKED", "Vetoes Active": len(vetoes), "Est Charges": f"₹{decision.get('brokerage_taxes_inr', 0)}"},
                "action": {"id": "validate_risk", "label": "VALIDATE SETUP RISK"},
            },
            "confluence_agent": {
                "role": "Weighted 6-Factor Scorer (Trend, Momentum, Structure, Pattern, Volume, News) >= 4/6 + Risk OK",
                "data_sources": "Agents 1, 3, 4, 5 & 6 Real Outputs",
                "currently_doing": f"Evaluating {active_sym}: {decision.get('agreeing_factors', 0)}/6 aligned ({decision.get('candidate_direction', 'NEUTRAL')}); confidence {a_obj.get('confidence', 0)}%.",
                "inputs": {"Threshold": f"{settings.trading.MIN_AGREEING_FACTORS}/6 + Risk OK", "Symbol": active_sym},
                "outputs": {"Decision": f"{decision.get('direction', 'NO_SIGNAL')} ({decision.get('agreeing_factors', 0)}/6)", "Entry / SL": f"{decision.get('entry', '—')} / {decision.get('sl', '—')}", "T1 / R:R": f"{decision.get('t1', '—')} (1:{decision.get('rr', '—')})"},
                "action": {"id": "open_chart", "label": "OPEN CONFLUENCE VIEW"},
            },
            "backtest_agent": {
                "role": "6–12 Month 5m Historical Backtester, Live Journal Evaluator & Underperformer Auto-Disable Guard",
                "data_sources": "yfinance Historical 5m Bars + SQLite Signals Journal",
                "currently_doing": f"Tracking {len(scoreboard)} strategies ({active_strats} active, {disabled_strats} auto-disabled) and {len(journal)} live journal signals.",
                "inputs": {"Tracked Strategies": len(scoreboard), "Journal Signals": len(journal)},
                "outputs": {"Active / Disabled": f"{active_strats} / {disabled_strats}", "Win Rate": f"{daily_risk['win_rate_pct']}%" if daily_risk.get("win_rate_pct") is not None else "—"},
                "action": {"id": "run_backtest", "label": "RUN 6-12M BACKTEST"},
            },
        }

        directory: List[Dict[str, Any]] = []
        for agent_key, info in meta.items():
            st = status_map.get(agent_key, {})
            directory.append({
                "agent_name": agent_key,
                "label": st.get("label", agent_key),
                "state": st.get("state", "IDLE"),
                "last_run_ist": st.get("last_run_ist") or "—",
                "confidence": st.get("confidence"),
                "last_error": st.get("last_error"),
                "summary": st.get("summary") or "Ready",
                **info,
            })

        ai_model = settings.ai.GEMINI_MODEL if (settings.ai.GEMINI_API_KEY or "").strip() else "QUANT_LOCAL_ENGINE"
        directory.append({
            "agent_name": "assistant_agent",
            "label": "9. AI Assistant & Alert Watcher",
            "state": "RUNNING" if alert_channels.get("ntfy_configured") or alert_channels.get("telegram_configured") else "READY",
            "last_run_ist": self.scanner_updated_ist or now_ist_str(),
            "confidence": daily_picks[0]["confidence"] if daily_picks else None,
            "last_error": None,
            "summary": f"{len(daily_picks)} <=₹{settings.trading.MAX_AFFORDABLE_PICK_PRICE:.0f} picks ready · {len(monitored)} monitored for exit/SL alerts.",
            "role": "09:10 IST <=₹500 Ascending Selector, Gemini 4 / Quant Q&A & TERMINATE NOW Push Monitor",
            "data_sources": f"{ai_model} + Live Scanner + ntfy iPhone Push + Telegram Bot",
            "currently_doing": f"Watching {len(monitored)} active picks for 09:15 gap fail, SL breach, +1R, T1 & 15:10 exit; serving iPhone/Telegram Q&A.",
            "inputs": {"Active Capital": f"₹{daily_risk['capital_inr']:,.0f} ({daily_risk.get('leverage_x', 5.0):.0f}x BP ₹{daily_risk.get('buying_power_inr', daily_risk['capital_inr']):,.0f})", "Price Ceiling": f"<= ₹{settings.trading.MAX_AFFORDABLE_PICK_PRICE:.0f}", "Daily Auto-Push": f"{settings.trading.DAILY_TOP_PICKS_IST} IST"},
            "outputs": {
                "Top Pick #1": f"{daily_picks[0]['symbol']} ₹{daily_picks[0]['ltp']} ({daily_picks[0]['direction']})" if daily_picks else "Waiting scanner",
                "Monitored Picks": len(monitored),
                "Push Channels": f"ntfy:{'ON' if alert_channels.get('ntfy_configured') else 'OFF'} · TG:{'ON' if alert_channels.get('telegram_configured') else 'OFF'}",
            },
            "action": {"id": "open_ai_bot", "label": "OPEN AI BOT"},
        })

        aiml_data = a_obj.get("aiml") or {}
        directory.append({
            "agent_name": "aiml_agent",
            "label": "10. AI/ML 5m Quant Predictor",
            "state": "RUNNING" if aiml_data.get("bars_trained", 0) > 0 else "IDLE",
            "last_run_ist": self.scanner_updated_ist or now_ist_str(),
            "confidence": int(max(aiml_data.get("ml_bull_prob", 50.0), aiml_data.get("ml_bear_prob", 50.0))) if aiml_data else None,
            "last_error": None,
            "summary": f"{active_sym} 5m ML {aiml_data.get('ml_direction', 'NEUTRAL')} · {aiml_data.get('regime', 'CALIBRATING')}",
            "role": "Walk-Forward 5m Ridge/Logistic Rally Predictor, Volatility Squeeze & Continuous Telegram Streamer",
            "data_sources": "Live 5m OHLCV Feature Matrix (VWAP Z, EMA9/21, RSI, Mom3/6, RelVol, Body, ATR Squeeze)",
            "currently_doing": f"Continuously training & scoring 5m candles on {active_sym} + top trending stocks and pulsing Telegram updates every 5m.",
            "inputs": {"Symbol": active_sym, "5m Bars Trained": aiml_data.get("bars_trained", 0), "Auto 5m Telegram": "ON" if daily_risk.get("telegram_live_enabled") else "PAUSED"},
            "outputs": {
                "5m ML Direction": f"{aiml_data.get('ml_direction', '—')} (Bull {aiml_data.get('ml_bull_prob', 50)}%)",
                "WF Validation Acc": f"{aiml_data['val_accuracy_pct']}%" if aiml_data.get("val_accuracy_pct") is not None else "—",
                "Regime / Exp 15m": f"{aiml_data.get('regime', '—')} (±{aiml_data.get('expected_15m_pct', 0)}%)",
            },
            "action": {"id": "analyze_active", "label": "RUN 5M AI/ML NOW"},
        })
        return directory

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
