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
import inspect
import json
import os
import queue
import re
import threading
import time
from typing import Any, Dict, List, Optional
from loguru import logger

from adapters.alert_adapter import AlertDispatcher
from adapters.public_scraper_adapter import NSEPublicScraperAdapter
from adapters.rss_news_adapter import RSSNewsAdapter
from adapters.yfinance_adapter import YFinanceMarketAdapter, _parse_exchange_and_symbol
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
from core.jobs import build_system_health
from core.market_calendar import MarketCalendarService, default_market_calendar
from core.market_data import FreshnessStatus, assess_dataframe_quality
from core.multi_agent import build_multi_agent_consensus
from core.paper_trading import PaperTradingEngine
from core.predictions.service import PredictionService
from core.rl.shadow import RLShadowEngine
from core.nse_universe import get_nse_universe
from core.paper_trading import PaperTradingEngine
from core.rl.artifacts import RLArtifactStore
from core.rl.shadow import RLShadowEngine
from core.shadow_validation import ShadowValidationEngine
from core.signal_pipeline import normalize_confluence_signal
from core.storage import AssistantStorage, IST, now_ist_str
from core.strategy_catalogue import get_strategy_catalogue_summary
from core.telegram_monitor import (
    evaluate_user_positions,
    format_finalized_trade_alert,
    handle_authorized_telegram_message,
)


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
    def __init__(
        self,
        storage: Optional[AssistantStorage] = None,
        market_calendar: Optional[MarketCalendarService] = None,
    ):
        self.storage = storage or AssistantStorage(settings.db.DATABASE_URL or settings.DB_PATH)
        self.market_calendar = market_calendar or default_market_calendar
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
        try:
            self.risk_agent.capital_inr = float(self.get_user_capital_profile()["capital_inr"])
        except Exception:
            pass
        self.confluence_agent = ConfluenceAgent(
            self.news_agent, self.tech_agent, self.pattern_agent, self.smc_agent, self.risk_agent, self.storage
        )
        self.backtest_agent = BacktestAgent(self.market_adapter, self.storage)
        self.aiml_agent = AimlPredictorAgent(self.storage)
        self.assistant = AssistantAdvisorAgent(self.storage)
        self.rl_shadow = RLShadowEngine(self.storage)
        self.shadow_validator = ShadowValidationEngine(self.storage, rl_shadow=self.rl_shadow)
        self.paper_engine = PaperTradingEngine(self.storage)
        self.prediction_service = PredictionService(self.storage, orchestrator=self)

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
        self._scanner_refresh_lock = threading.Lock()
        self._market_data_thread_lock = threading.Lock()
        self._market_data_stop_event = threading.Event()
        self._market_data_thread: Optional[threading.Thread] = None
        self.scanner_updated_ist: Optional[str] = None
        self.scanner_last_refresh_ts: float = 0.0
        self.news_last_refresh_ts: float = 0.0
        self.last_tg_pulse_ts: float = 0.0
        self.last_tg_pulse_ist: Optional[str] = None
        self.last_tg_top_sig: str = ""
        self.scanner_error: Optional[str] = None
        self.scanner_stats: Dict[str, Any] = {"scan_mode": "LOADING"}
        self.instrument_coverage: Dict[str, Any] = {}
        self.latest_quotes: Dict[str, Dict[str, Any]] = {}
        self._last_top_live_quote_ts: float = 0.0
        self.last_planner_slot: str = ""
        self.last_daily_picks_date: str = ""
        self.sse_clients: List[queue.Queue] = []
        self._pos_pulse_cooldown_until: float = 0.0
        self._pos_pulse_lock = threading.Lock()
        self._pos_pulse_thread: Optional[threading.Thread] = None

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

    def start_background_loops(self, force_embedded: bool = False):
        if self.running:
            return
        if not force_embedded and not settings.worker.ENABLE_EMBEDDED_WORKERS:
            logger.info("Separated mode active (ENABLE_EMBEDDED_WORKERS=false): API will not spawn duplicate background threads.")
            return
        self.running = True
        threading.Thread(target=self._initial_warmup, daemon=True, name="warmup-thread").start()
        threading.Thread(target=self._news_loop_24x7, daemon=True, name="news-24x7").start()
        threading.Thread(target=self._planner_and_market_loop, daemon=True, name="planner-loop").start()
        threading.Thread(target=self._held_positions_monitor_loop, daemon=True, name="held-positions-monitor").start()
        self.alerts.start_telegram_bot(self._handle_telegram_query, meta_handler=self.handle_telegram_inbound_event)

    def start_market_data_refresh_loop(self) -> bool:
        """Start a lightweight scanner/trending warmup for API-only deployments."""
        with self._market_data_thread_lock:
            if self._market_data_thread and self._market_data_thread.is_alive():
                return False
            self._market_data_stop_event.clear()
            self._market_data_thread = threading.Thread(
                target=self._market_data_refresh_loop,
                daemon=True,
                name="market-data-refresh",
            )
            self._market_data_thread.start()
        logger.info("API-only market-data warmup started.")
        return True

    def stop_market_data_refresh_loop(self) -> None:
        self._market_data_stop_event.set()
        thread = self._market_data_thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _market_data_refresh_loop(self) -> None:
        """Populate scanner/trending state immediately, then refresh on a market-aware cadence."""
        while not self._market_data_stop_event.is_set():
            rows: List[Dict[str, Any]] = []
            try:
                rows = self.refresh_cash_scanner(force=True)
                if rows:
                    self.refresh_trending_picks(max_picks=12, deep_analyze_count=3)
                    self.broadcast_state()
                    logger.info(
                        f"API market-data refresh populated {len(rows)} NSE/BSE stocks; "
                        f"trending picks={len(self.trending_picks)}."
                    )
                else:
                    logger.warning(
                        "API market-data refresh returned no stocks: "
                        f"{self.scanner_error or 'provider returned no usable rows'}"
                    )
            except Exception as exc:
                logger.exception(f"API market-data refresh failed: {exc}")

            try:
                market = self.market_calendar.evaluate_exchange("NSE")
                is_open = bool(market.get("is_open"))
            except Exception:
                is_open = False

            # Refresh full universe every 5 min when open (or 1h when closed), while ticking active Top picks every 15s for connected SSE clients.
            wait_seconds = 300 if (is_open or not rows) else 3600
            if is_open and rows:
                deadline = time.time() + wait_seconds
                while time.time() < deadline:
                    step = min(15.0, max(1.0, deadline - time.time()))
                    if self._market_data_stop_event.wait(step):
                        return
                    if self.sse_clients:
                        try:
                            self.refresh_top_picks_live_quotes(limit=6, min_ttl_sec=12.0)
                            self.broadcast_state()
                        except Exception:
                            pass
            else:
                if self._market_data_stop_event.wait(wait_seconds):
                    break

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
            "exchange": meta.get("exchange", "NSE"),
            "canonical_key": meta.get("canonical_key") or f"{meta.get('exchange', 'NSE')}:{sym}",
            "name": meta.get("name", sym),
            "sector": meta.get("sector", "Cash EQ"),
            "is_new": bool(meta.get("is_new", False)),
            "provider": q.get("provider", "yfinance"),
            "source_timestamp": q.get("source_timestamp"),
            "freshness": q.get("freshness", FreshnessStatus.DELAYED.value),
            "is_realtime": False,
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
        if not self._scanner_refresh_lock.acquire(blocking=False):
            return self.scanner_stocks
        try:
            return self._refresh_cash_scanner_impl(force=force)
        finally:
            self._scanner_refresh_lock.release()

    def _refresh_cash_scanner_impl(self, force: bool = False) -> List[Dict[str, Any]]:
        if not force and self.scanner_stocks:
            return self.scanner_stocks

        rows: List[Dict[str, Any]] = []
        err_msg: Optional[str] = None
        scan_stats: Dict[str, Any] = {
            "instruments_available": 0,
            "eligible": 0,
            "attempted": 0,
            "populated": 0,
            "skipped": 0,
            "failed": 0,
            "scan_mode": "UNAVAILABLE",
            "by_exchange": {"NSE": 0, "BSE": 0},
            "freshness_counts": {s.value: 0 for s in FreshnessStatus},
            "screener_status": getattr(self.market_adapter, "screener_status", "IDLE"),
            "provider": getattr(self.market_adapter, "last_provider_name", "yfinance"),
            "is_realtime": False,
            "coverage_note": "",
        }
        cov_summary: Dict[str, Any] = {}
        try:
            reg = get_nse_universe()
            unified = reg.get("registry")
            meta_by_sym = reg["meta_by_sym"]
            all_eq = reg["symbols"]
            cov_summary = reg.get("coverage") or (unified.coverage_summary() if unified else {})
            active_instruments = unified.list_instruments(eligible_only=True) if unified else []
            available_total = int(cov_summary.get("total_registered") or len(all_eq))
            eligible_total = int(cov_summary.get("eligible_active") or len(all_eq))
            inactive_count = max(0, available_total - eligible_total)

            is_mkt_open = bool(self.market_calendar.evaluate_exchange("NSE").get("is_open"))

            # Vectorized multi-exchange batch scan across verified active NSE & BSE instruments
            if hasattr(self.market_adapter, "get_batch_daily_frames"):
                nse_candidates: List[str] = []       # Canonical NSE keys: NSE:RELIANCE, etc.
                bse_candidates: List[str] = []       # Canonical BSE keys: BSE:RELIANCE, etc.
                seen_keys = set()
                meta_by_key: Dict[str, Dict[str, Any]] = {}

                def _push(items: List[str], default_ex: str = "NSE"):
                    for raw_s in items:
                        txt = str(raw_s or "").strip().upper()
                        if not txt or txt == "MARKET":
                            continue
                        if ":" in txt and txt.split(":", 1)[0] in ("NSE", "BSE"):
                            ex, sym = txt.split(":", 1)
                        elif txt.endswith(".BO"):
                            ex, sym = "BSE", txt[:-3]
                        else:
                            ex, sym = default_ex, txt.removesuffix(".NS")
                        key = f"{ex}:{sym}"
                        if key in seen_keys:
                            continue
                        inst = unified.get(sym, exchange=ex) if unified else None
                        if unified is not None and inst is None:
                            continue
                        if inst and not inst.is_eligible_for_scan:
                            continue
                        seen_keys.add(key)
                        if ex == "BSE":
                            bse_candidates.append(key)
                        else:
                            nse_candidates.append(key)
                        if inst:
                            meta_by_key[key] = {
                                "symbol": sym,
                                "exchange": ex,
                                "canonical_key": key,
                                "name": inst.company_name,
                                "sector": inst.sector,
                                "is_new": inst.is_new,
                            }
                        else:
                            base = meta_by_sym.get(sym, {"name": sym, "sector": SYMBOL_TO_SECTOR.get(sym, f"{ex} EQ"), "is_new": False})
                            meta_by_key[key] = {**base, "symbol": sym, "exchange": ex, "canonical_key": key}

                # 1. Optional screener discovery (auto-cooled-down for 15m if HTTP 401 occurs)
                if hasattr(self.market_adapter, "discover_nse_market_symbols"):
                    _push(self.market_adapter.discover_nse_market_symbols(max_per_bucket=70), default_ex="NSE")
                # 2. Stocks mentioned in today's news
                news_tickers: List[str] = []
                for item in self.storage.get_recent_news(limit=40):
                    news_tickers.extend(item.get("tickers") or [])
                _push(news_tickers, default_ex="NSE")
                # 3. Newly listed NSE IPOs + curated cash benchmarks + prioritized/rotating active BSE verified equities
                _push([x["symbol"] for x in reg.get("recent_ipos", [])[:18]], default_ex="NSE")
                _push([x["symbol"] for x in CASH_UNIVERSE], default_ex="NSE")
                if unified:
                    # Prioritize liquid cash benchmarks available on BSE first, then rotate through verified BSE master
                    cash_bse_keys = [
                        inst.canonical_key
                        for x in CASH_UNIVERSE
                        for inst in [unified.get(x["symbol"], exchange="BSE")]
                        if inst and inst.is_eligible_for_scan
                    ]
                    _push(cash_bse_keys[:24], default_ex="BSE")
                    bse_active = [inst.canonical_key for inst in unified.list_instruments(exchange="BSE", eligible_only=True)]
                    if bse_active:
                        b_cur = int(getattr(self, "_bse_universe_cursor", 0)) % len(bse_active)
                        b_slice = min(30, len(bse_active))
                        b_rot = bse_active[b_cur : b_cur + b_slice]
                        if len(b_rot) < b_slice:
                            b_rot = b_rot + bse_active[: b_slice - len(b_rot)]
                        self._bse_universe_cursor = (b_cur + b_slice) % len(bse_active)
                        _push(b_rot, default_ex="BSE")
                # 4. Deterministic rotation across all eligible NSE instruments
                nse_pool = [inst.canonical_key for inst in active_instruments if inst.exchange == "NSE"] if active_instruments else [f"NSE:{s}" for s in all_eq]
                if len(nse_pool) > 40:
                    cur = int(getattr(self, "_universe_cursor", 0)) % len(nse_pool)
                    slice_size = 75
                    rot = nse_pool[cur : cur + slice_size]
                    if len(rot) < slice_size:
                        rot = rot + nse_pool[: slice_size - len(rot)]
                    self._universe_cursor = (cur + slice_size) % len(nse_pool)
                    _push(rot, default_ex="NSE")

                # Reserve explicit BSE capacity alongside NSE inside the 190-symbol batch budget (backfill if one pool is smaller)
                nse_take = nse_candidates[:150]
                bse_take = bse_candidates[:40]
                rem = 190 - (len(nse_take) + len(bse_take))
                if rem > 0 and len(nse_candidates) > len(nse_take):
                    extra_nse = nse_candidates[len(nse_take) : len(nse_take) + rem]
                    nse_take = nse_take + extra_nse
                    rem = 190 - (len(nse_take) + len(bse_take))
                if rem > 0 and len(bse_candidates) > len(bse_take):
                    bse_take = bse_take + bse_candidates[len(bse_take) : len(bse_take) + rem]
                batch_keys = nse_take + bse_take
                if hasattr(self.market_adapter, "get_batch_daily_frames_with_meta"):
                    batch_res = self.market_adapter.get_batch_daily_frames_with_meta(batch_keys, period="1y", default_exchange="NSE")
                    frames = batch_res.get("frames") or {}
                    qualities = batch_res.get("qualities") or {}
                    failed_map = batch_res.get("failed") or {}
                    scan_stats["provider"] = batch_res.get("provider", "yfinance")
                    scan_stats["screener_status"] = batch_res.get("screener_status", "IDLE")
                else:
                    raw_frames = self.market_adapter.get_batch_daily_frames(
                        [k.split(":", 1)[1] if k.startswith("NSE:") else k for k in batch_keys],
                        period="1y",
                    )
                    frames = {
                        (k if ":" in k else f"NSE:{k}"): v
                        for k, v in (raw_frames or {}).items()
                    }
                    qualities = {}
                    failed_map = {k: "Missing frame" for k in batch_keys if k not in frames}

                news_set = {t.upper() for t in news_tickers}
                phase_hits: List[Dict[str, Any]] = []
                now_ist_dt = datetime.datetime.now(IST)
                filtered_out = 0

                for key in batch_keys:
                    ex, sym = key.split(":", 1)
                    scan_stats["by_exchange"][ex] = scan_stats["by_exchange"].get(ex, 0) + 1
                    df_1d = frames.get(key)
                    if df_1d is None or df_1d.empty:
                        if key not in failed_map:
                            failed_map[key] = "Empty daily bars"
                        scan_stats["freshness_counts"][FreshnessStatus.MISSING.value] += 1
                        continue

                    q_meta = qualities.get(key) or assess_dataframe_quality(
                        df_1d, symbol=sym, exchange=ex, timeframe="1d", provider=scan_stats["provider"], now_dt=now_ist_dt, is_market_open=is_mkt_open
                    ).to_dict()
                    fr = q_meta.get("freshness", FreshnessStatus.DELAYED.value)
                    scan_stats["freshness_counts"][fr] = scan_stats["freshness_counts"].get(fr, 0) + 1
                    if q_meta.get("validation_status") != "OK":
                        failed_map[key] = q_meta.get("error") or "Invalid OHLCV"
                        continue

                    ltp = float(df_1d["Close"].iloc[-1])
                    prev_close = float(df_1d["Close"].iloc[-2]) if len(df_1d) >= 2 else ltp
                    vol = float(df_1d["Volume"].iloc[-1])
                    avg_vol = float(df_1d["Volume"].tail(20).mean()) if len(df_1d) >= 2 else max(1.0, vol)
                    if ltp <= 1.0 or (vol < 10_000 and sym not in news_set and sym not in SYMBOL_TO_SECTOR):
                        filtered_out += 1
                        continue
                    q = {
                        "symbol": sym,
                        "exchange": ex,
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
                        "provider": q_meta.get("provider", scan_stats["provider"]),
                        "source_timestamp": q_meta.get("source_timestamp"),
                        "freshness": fr,
                    }
                    meta = meta_by_key.get(key, {"symbol": sym, "exchange": ex, "canonical_key": key, "name": sym, "sector": SYMBOL_TO_SECTOR.get(sym, f"{ex} EQ"), "is_new": False})
                    row = self._score_to_scanner_row(meta, q, df_1d)
                    if row:
                        if fr != FreshnessStatus.STALE.value:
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
                            if ma.get("cross_alert_valid") or ph.get("should_alert"):
                                sig = self._build_phase_signal_record(sym, ltp, row["pct_change"], ma_ph)
                                phase_hits.append(sig)
                        else:
                            row["ma_cross_status"] = "STALE_BLOCKED"
                        rows.append(row)

                rows.sort(key=lambda x: x["priority_score"], reverse=True)
                rows = rows[:110]

                unbatched = max(0, eligible_total - len(batch_keys))
                fail_cnt = len(failed_map)
                scan_stats.update({
                    "instruments_available": available_total,
                    "eligible": eligible_total,
                    "attempted": len(batch_keys),
                    "scanned": len(batch_keys),
                    "populated": len(rows),
                    "skipped": inactive_count + filtered_out + unbatched,
                    "failed": fail_cnt,
                    "scan_mode": "COMPLETE" if (len(batch_keys) >= eligible_total and fail_cnt == 0) else "PARTIAL_ROTATING",
                    "coverage_note": (
                        f"{'Complete' if (len(batch_keys) >= eligible_total and fail_cnt == 0) else 'Partial rotating'} scan: "
                        f"{len(batch_keys)}/{eligible_total} eligible checked ({fail_cnt} failed) via {scan_stats['provider']} (delayed feed)."
                    ),
                })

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
                scan_stats.update({
                    "instruments_available": len(CASH_UNIVERSE),
                    "eligible": len(CASH_UNIVERSE),
                    "attempted": len(CASH_UNIVERSE),
                    "scanned": len(CASH_UNIVERSE),
                    "populated": len(rows),
                    "skipped": 0,
                    "failed": max(0, len(CASH_UNIVERSE) - len(rows)),
                    "scan_mode": "CORE_UNIVERSE",
                })

            if not rows:
                err_msg = "No valid NSE/BSE quotes returned by market provider (rate limit, network error, or missing feed)."
        except Exception as exc:
            err_msg = str(exc)

        with self.lock:
            self.scanner_stats = scan_stats
            self.instrument_coverage = cov_summary
            if rows:
                self.scanner_stocks = rows
                self.scanner_updated_ist = now_ist_str()
                self.scanner_last_refresh_ts = time.time()
                self.scanner_error = None
                for r in rows:
                    sym_k = r["symbol"]
                    ex_k = str(r.get("exchange") or "NSE").upper().strip()
                    existing_rt = self.latest_quotes.get(f"{ex_k}:{sym_k}") or self.latest_quotes.get(sym_k) or {}
                    if (time.time() - float(existing_rt.get("_rt_ts") or 0.0)) < 60.0 and float(existing_rt.get("ltp") or 0.0) > 0:
                        r["ltp"] = round(float(existing_rt["ltp"]), 2)
                        continue
                    self.latest_quotes[sym_k] = r
                    self.latest_quotes[f"{ex_k}:{sym_k}"] = r
                self.adapters_health["yfinance"] = {
                    "status": "OK",
                    "last_ok_ist": self.scanner_updated_ist,
                    "error": None,
                    "screener_status": scan_stats.get("screener_status", "IDLE"),
                    "provider": scan_stats.get("provider", "yfinance"),
                    "is_realtime": False,
                }
            else:
                self.scanner_error = err_msg
                self.adapters_health["yfinance"] = {
                    "status": "ERROR",
                    "last_ok_ist": self.adapters_health["yfinance"].get("last_ok_ist"),
                    "error": err_msg,
                    "screener_status": scan_stats.get("screener_status", "ERROR"),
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

            expected_change = str(sig.get("expected_change") or "")
            destination = expected_change.split("->")[-1].strip().upper() if "->" in expected_change else ""
            cross_status = str(sig.get("ma_cross_status") or "").upper()
            if destination in ("UPTREND", "DOWNTREND"):
                action = "BUY" if destination == "UPTREND" else "SELL"
            elif "GOLDEN" in cross_status:
                action = "BUY"
            elif "DEATH" in cross_status:
                action = "SELL"
            else:
                continue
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

            dir_label = "SHORT" if action == "SELL" else "LONG"
            trend_label = "DOWNTREND / BEARISH" if action == "SELL" else "UPTREND / BULLISH"
            reply_cmd = f"I shorted {sym}" if action == "SELL" else f"I bought {sym}"
            t2 = round(max(1.0, ltp - 3.2 * risk_dist) if action == "SELL" else ltp + 3.2 * risk_dist, 2)
            lines = [
                f"📈 DHANVIX — MA/PHASE ALERT: {action} {sym}",
                f"• Direction: {dir_label} ({action})",
                f"• Trend: {trend_label}",
                f"• Timeframe: {str(sig.get('timeframe') or '1D').upper()}",
                f"• Current Price: ₹{ltp:.2f} ({sig['pct_change']:+.2f}%)",
                f"• Entry: ₹{ltp:.2f}",
                f"• Stop Loss: ₹{sl:.2f}",
                f"• Target 1: ₹{t1:.2f}",
                f"• Target 2: ₹{t2:.2f}",
                f"• Risk/Reward: 1:2.2",
                f"• Exit Guard: SL breach or 15:10 IST",
            ]
            if why_parts:
                lines.append(f"• Evidence: {' | '.join(why_parts)}")
            lines.append(f"• Reply '{reply_cmd}' on Telegram for live {dir_label} monitoring.")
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

    def lookup_stock(self, symbol: str, exchange: Optional[str] = None) -> Optional[Dict[str, Any]]:
        try:
            ex, sym = _parse_exchange_and_symbol(symbol, exchange)
        except ValueError:
            return None
        if not sym or ex not in ("NSE", "BSE"):
            return None
        key = f"{ex}:{sym}"
        reg = get_nse_universe()
        unified = reg.get("registry")
        inst = unified.get(sym, exchange=ex) if unified else None
        if inst is not None and not inst.is_eligible_for_scan:
            return None
        meta = {
            "symbol": sym,
            "exchange": ex,
            "canonical_key": key,
            "name": inst.company_name if inst else sym,
            "sector": inst.sector if inst else SYMBOL_TO_SECTOR.get(sym, f"{ex} EQ"),
            "is_new": bool(inst.is_new) if inst else False,
        }
        try:
            q_sig = inspect.signature(self.market_adapter.get_quote)
            if "exchange" in q_sig.parameters:
                q = self.market_adapter.get_quote(sym, exchange=ex)
            else:
                q = self.market_adapter.get_quote(f"{sym}.BO" if ex == "BSE" else sym)
        except Exception:
            return None
        if not q or float(q.get("ltp") or 0.0) <= 0:
            return None
        try:
            o_sig = inspect.signature(self.market_adapter.get_ohlcv)
            if "exchange" in o_sig.parameters:
                df_1d = self.market_adapter.get_ohlcv(sym, interval="1d", period="1mo", exchange=ex)
            else:
                df_1d = self.market_adapter.get_ohlcv(f"{sym}.BO" if ex == "BSE" else sym, interval="1d", period="1mo")
        except Exception:
            df_1d = None
        tf_m = analyze_timeframe(df_1d) if df_1d is not None and not df_1d.empty and len(df_1d) >= 10 else {}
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
            "exchange": ex,
            "canonical_key": key,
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
            "provider": q.get("provider", "yfinance"),
            "freshness": q.get("freshness", FreshnessStatus.DELAYED.value),
        }
        with self.lock:
            self.latest_quotes[sym] = item
            self.scanner_stocks = [item] + [
                s for s in self.scanner_stocks
                if (s.get("canonical_key") or f"{s.get('exchange', 'NSE')}:{s.get('symbol')}") != key
            ]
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

                ex_cal = self.market_calendar.evaluate_exchange("NSE", now=now_ist)
                # Pre-market 08:30 IST, Daily Top Intraday Picks 09:10 IST, & Post-market 15:35 IST runs
                if ex_cal["is_trading_day"] and hhmm == settings.trading.PLANNER_PREMARKET_IST and self.last_planner_slot != f"{today}_PRE":
                    self.last_planner_slot = f"{today}_PRE"
                    res = self.run_planner_tracked("PRE_MARKET_0830")
                    self.alerts.broadcast(
                        "\n".join([
                            "🗓️ DHANVIX — PRE-MARKET WATCHLIST",
                            f"• Summary: {res.get('summary', '')}",
                        ]),
                        symbol="WATCHLIST",
                        title="DHANVIX 08:30 Pre-Market Plan",
                    )

                if (
                    ex_cal["is_trading_day"]
                    and "09:10" <= hhmm <= "09:14"
                    and self.last_daily_picks_date != today
                ):
                    self.last_daily_picks_date = today
                    self.refresh_cash_scanner(force=True)
                    self.send_daily_0910_alert()

                if ex_cal["is_trading_day"] and "15:35" <= hhmm <= "15:40" and self.last_planner_slot != f"{today}_POST":
                    self.last_planner_slot = f"{today}_POST"
                    res = self.run_planner_tracked("POST_MARKET_1535")
                    self.alerts.broadcast(
                        "\n".join([
                            "📊 DHANVIX — POST-MARKET REVIEW",
                            f"• Summary: {res.get('summary', '')}",
                        ]),
                        symbol="WATCHLIST",
                        title="DHANVIX 15:35 Post-Market Plan",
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

    @staticmethod
    def _normalize_clean_symbol(symbol: str, exchange: Optional[str] = None) -> str:
        raw = str(symbol or "").strip().upper()
        if not raw:
            return ""
        try:
            _, clean_sym = _parse_exchange_and_symbol(raw, exchange=exchange)
            return clean_sym
        except Exception:
            if ":" in raw:
                raw = raw.split(":", 1)[1]
            return raw.replace(".NS", "").replace(".BO", "").strip()

    def get_rejected_top_symbols(self) -> List[str]:
        """Return today's IST rejected Top Picks symbols persisted in app_settings."""
        today_ist = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        raw = self.storage.get_setting("top3_rejected_symbols")
        if not raw:
            return []
        try:
            data = json.loads(raw)
        except Exception:
            return []
        if not isinstance(data, dict) or str(data.get("date") or "") != today_ist:
            return []
        out: List[str] = []
        seen = set()
        for item in (data.get("symbols") or []):
            clean = self._normalize_clean_symbol(str(item))
            if clean and clean not in seen:
                seen.add(clean)
                out.append(clean)
        return out

    def _save_rejected_top_symbols(self, symbols: List[str]) -> List[str]:
        today_ist = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        clean_list: List[str] = []
        seen = set()
        for item in symbols:
            clean = self._normalize_clean_symbol(str(item))
            if clean and clean not in seen:
                seen.add(clean)
                clean_list.append(clean)
        self.storage.set_setting(
            "top3_rejected_symbols",
            json.dumps({"date": today_ist, "symbols": clean_list}),
        )
        return clean_list

    def reject_top_pick(self, symbol: str, exchange: str = "NSE") -> Dict[str, Any]:
        """Reject an individual Top Pick for today's IST session and immediately promote a replacement."""
        clean_sym = self._normalize_clean_symbol(symbol, exchange=exchange)
        if not clean_sym:
            return {"ok": False, "error": "Missing valid stock symbol"}
        rejected = self.get_rejected_top_symbols()
        if clean_sym not in rejected:
            rejected.append(clean_sym)
            rejected = self._save_rejected_top_symbols(rejected)
        picks = self.refresh_trending_picks(max_picks=12, deep_analyze_count=2)
        self.broadcast_state()
        return {
            "ok": True,
            "rejected_symbol": clean_sym,
            "rejected_symbols": rejected,
            "trending_picks": picks,
        }

    def reset_rejected_top_picks(self, symbol: Optional[str] = None) -> Dict[str, Any]:
        """Restore either one rejected stock or all rejected Top Picks for today."""
        current = self.get_rejected_top_symbols()
        if symbol:
            target = self._normalize_clean_symbol(symbol)
            remaining = [s for s in current if s != target]
        else:
            remaining = []
        saved = self._save_rejected_top_symbols(remaining)
        picks = self.refresh_trending_picks(max_picks=12, deep_analyze_count=1)
        self.broadcast_state()
        return {
            "ok": True,
            "rejected_symbols": saved,
            "trending_picks": picks,
        }

    def _sync_pick_with_live_price(
        self,
        pick: Dict[str, Any],
        live_ltp: float,
        cap_val: float,
        max_risk_pct: float,
        risk_budget_val: float,
        quote_ts: Optional[str] = None,
        pct_change: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Update LTP/distance/state only. Entry/SL/T1/T2 are FROZEN at first
        display/signal generation (15-Dec regression fix): a quote refresh
        must never re-anchor levels to the current price."""
        if live_ltp <= 0:
            return pick
        updated = dict(pick)
        ltp = round(float(live_ltp), 2)
        updated["ltp"] = ltp
        if pct_change is not None:
            updated["pct_change"] = round(float(pct_change), 2)
        entry = float(updated.get("entry") or 0.0)
        sl = float(updated.get("sl") or 0.0)
        t1 = float(updated.get("t1") or 0.0)
        cand_dir = str(updated.get("candidate_direction") or updated.get("direction") or "").upper()
        updated["levels_frozen"] = bool(entry > 0 and sl > 0 and t1 > 0)
        updated["entry_live_synced"] = False
        if entry > 0 and sl > 0 and t1 > 0 and cand_dir in ("LONG", "SHORT"):
            r_dist = abs(entry - sl)
            sign = 1.0 if cand_dir == "LONG" else -1.0
            updated["dist_to_entry_pct"] = round(sign * (ltp - entry) / entry * 100.0, 3)
            updated["dist_to_sl_r"] = round(sign * (ltp - sl) / r_dist, 3) if r_dist > 0 else None
            updated["dist_to_t1_r"] = round(sign * (t1 - ltp) / r_dist, 3) if r_dist > 0 else None
            if (cand_dir == "LONG" and ltp <= sl) or (cand_dir == "SHORT" and ltp >= sl):
                state = "SL_HIT"
            elif (cand_dir == "LONG" and ltp >= t1) or (cand_dir == "SHORT" and ltp <= t1):
                state = "T1_HIT"
            elif (cand_dir == "LONG" and ltp >= entry) or (cand_dir == "SHORT" and ltp <= entry):
                state = "TRIGGERED"
            else:
                state = "WAITING"
            updated["pick_state"] = state
        else:
            updated["dist_to_entry_pct"] = None
            updated["dist_to_sl_r"] = None
            updated["dist_to_t1_r"] = None
            updated["pick_state"] = "WATCH"
        if quote_ts:
            updated["quote_updated_ist"] = quote_ts
        return updated

    def refresh_top_picks_live_quotes(self, limit: int = 6, min_ttl_sec: float = 3.5) -> List[Dict[str, Any]]:
        """Fetch live 1m quotes for visible Top candidates and continuously update Entry/SL/T1/T2."""
        with self.lock:
            has_scanner = bool(self.scanner_stocks)
            has_picks = bool(self.trending_picks)
        if not has_picks and has_scanner:
            snapshot = self._build_trending_picks_snapshot(max_picks=12)
            with self.lock:
                if not self.trending_picks:
                    self.trending_picks = snapshot

        rejected_set = set(self.get_rejected_top_symbols())
        with self.lock:
            current_picks = [dict(p) for p in self.trending_picks if self._normalize_clean_symbol(p.get("symbol", "")) not in rejected_set]

        if not current_picks:
            return []

        now_ts = time.time()
        cap_prof = self.get_user_capital_profile()
        cap_val = float(cap_prof["capital_inr"])
        max_risk_pct = min(2.0, max(0.1, float(settings.trading.MAX_RISK_PER_TRADE_PCT)))
        risk_budget_val = round(cap_val * (max_risk_pct / 100.0), 2)

        non_penny = [p for p in current_picks if float(p.get("ltp") or p.get("entry") or 0.0) >= 90.0]
        remainder = [p for p in current_picks if float(p.get("ltp") or p.get("entry") or 0.0) < 90.0]
        targets = (non_penny + remainder)[:max(1, int(limit))]

        fetched: Dict[str, Dict[str, Any]] = {}
        if (now_ts - float(self._last_top_live_quote_ts or 0.0)) >= max(1.0, float(min_ttl_sec)):
            def _fetch_live(p: Dict[str, Any]):
                sym = str(p.get("symbol") or "").upper()
                ex = str(p.get("exchange") or "NSE").upper()
                if not sym:
                    return None
                try:
                    if hasattr(self.market_adapter, "get_realtime_poll_quote"):
                        q = self.market_adapter.get_realtime_poll_quote(sym, exchange=ex, ttl_sec=max(2.0, float(min_ttl_sec)))
                    else:
                        q = self.market_adapter.get_quote(sym, exchange=ex)
                    if q and float(q.get("ltp") or 0.0) > 0:
                        return f"{ex}:{sym}", sym, ex, q
                except Exception:
                    return None
                return None

            with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, max(1, len(targets)))) as pool:
                for res in pool.map(_fetch_live, targets):
                    if res:
                        ckey, sym, ex, q = res
                        q = dict(q)
                        q["_rt_ts"] = time.time()
                        fetched[ckey] = {"sym": sym, "ex": ex, "q": q}

            self._last_top_live_quote_ts = time.time()

        now_ist = now_ist_str()
        with self.lock:
            for ckey, info in fetched.items():
                sym = info["sym"]
                q = info["q"]
                self.latest_quotes[ckey] = q
                self.latest_quotes[sym] = q
                live_px = float(q.get("ltp") or 0.0)
                prev_close = float(q.get("prev_close") or 0.0)
                for row in self.scanner_stocks:
                    row_ex = str(row.get("exchange") or "NSE").upper()
                    if row.get("symbol") == sym and row_ex == info["ex"] and live_px > 0:
                        row["ltp"] = round(live_px, 2)
                        if prev_close > 0:
                            row["pct_change"] = round(((live_px - prev_close) / prev_close) * 100.0, 2)

            synced_picks: List[Dict[str, Any]] = []
            for p in current_picks:
                sym = str(p.get("symbol") or "").upper()
                ex = str(p.get("exchange") or "NSE").upper()
                q = self.latest_quotes.get(f"{ex}:{sym}") or self.latest_quotes.get(sym) or {}
                live_px = float(q.get("ltp") or p.get("ltp") or 0.0)
                prev_close = float(q.get("prev_close") or 0.0)
                pct_val = round(((live_px - prev_close) / prev_close) * 100.0, 2) if (live_px > 0 and prev_close > 0) else q.get("pct_change")
                q_ts = q.get("retrieval_timestamp") or q.get("source_timestamp") or now_ist
                synced_picks.append(
                    self._sync_pick_with_live_price(
                        p,
                        live_ltp=live_px,
                        cap_val=cap_val,
                        max_risk_pct=max_risk_pct,
                        risk_budget_val=risk_budget_val,
                        quote_ts=q_ts,
                        pct_change=pct_val,
                    )
                )
            for idx, item in enumerate(synced_picks, 1):
                item["rank"] = idx
            self.trending_picks = synced_picks
            return [dict(x) for x in synced_picks]

    def _score_trending_candidates(
        self,
        stocks: List[Dict[str, Any]],
        max_picks: int = 12,
        exclude_rejected: bool = True,
    ) -> List[Dict[str, Any]]:
        news_rows = self.storage.get_recent_news(limit=40)
        news_counts: Dict[str, int] = {}
        news_headline: Dict[str, str] = {}
        for item in news_rows:
            for tkr in (item.get("tickers") or []):
                tk = str(tkr).upper().strip()
                news_counts[tk] = news_counts.get(tk, 0) + 1
                news_headline.setdefault(tk, str(item.get("title") or ""))

        rejected_set = set(self.get_rejected_top_symbols()) if exclude_rejected else set()
        min_px = float(settings.trading.MIN_STOCK_PRICE_INR)
        ranked: List[Dict[str, Any]] = []
        for s in stocks:
            if float(s.get("ltp") or 0.0) < min_px:
                continue
            sym = str(s["symbol"]).upper().strip()
            if self._normalize_clean_symbol(sym, s.get("exchange")) in rejected_set:
                continue
            n_hits = news_counts.get(sym, 0)
            upcoming_bonus = 14.0 if (s.get("is_upcoming") or (float(s.get("vol_surge") or 0) >= 1.2 and abs(float(s.get("pct_change") or 0)) >= 0.7)) else 0.0
            new_ipo_bonus = 8.0 if s.get("is_new") else 0.0
            trend_score = float(s.get("priority_score") or 0.0) + upcoming_bonus + new_ipo_bonus + min(35.0, n_hits * 10.0)
            ranked.append({**s, "_trend_score": trend_score, "_news_hits": n_hits, "_catalyst": news_headline.get(sym, "")})
        ranked.sort(key=lambda x: x["_trend_score"], reverse=True)
        return ranked[:max(1, max_picks)]

    def _build_trending_picks_snapshot(self, max_picks: int = 12) -> List[Dict[str, Any]]:
        candidates = self._score_trending_candidates(self.scanner_stocks, max_picks=max_picks)
        _prev_picks = {
            f"{str(pp.get('exchange') or 'NSE').upper()}:{str(pp.get('symbol') or '').upper()}:{str(pp.get('candidate_direction') or '').upper()}": pp
            for pp in (getattr(self, "trending_picks", None) or [])
            if float(pp.get("entry") or 0.0) > 0
        }
        picks: List[Dict[str, Any]] = []
        cap_prof = self.get_user_capital_profile()
        cap_val = float(cap_prof["capital_inr"])
        max_risk_pct = min(2.0, max(0.1, float(settings.trading.MAX_RISK_PER_TRADE_PCT)))
        risk_budget_val = round(cap_val * (max_risk_pct / 100.0), 2)
        for idx, s in enumerate(candidates, 1):
            sym = s["symbol"]
            ex = str(s.get("exchange") or "NSE").upper().strip()
            cached = self.analysis_cache.get(f"{ex}:{sym}") or self.analysis_cache.get(sym)
            dec = (cached or {}).get("decision") or {}
            ind = (cached or {}).get("indicators") or {}
            live_q = self.latest_quotes.get(f"{ex}:{sym}") or self.latest_quotes.get(sym) or {}
            live_q_ltp = float(live_q.get("ltp") or 0.0)
            ltp = live_q_ltp if live_q_ltp > 0 else float(s.get("ltp") or ind.get("ltp") or 0.0)
            atr = max(0.5, float(ind.get("atr") or s.get("atr_14") or (ltp * 0.015)))
            quality = (cached or {}).get("data_quality") or {}
            validated = (
                quality.get("is_usable_for_strategy") is True
                and str(quality.get("freshness") or "").upper() != "STALE"
                and dec.get("signal_active") is True
                and dec.get("risk_approved") is True
                and str(dec.get("trade_decision") or dec.get("direction") or "").upper() in ("LONG", "SHORT")
                and not dec.get("risk_vetoes")
                and not dec.get("strategy_disabled")
            )
            scanner_bias = str(s.get("bias") or "").upper()
            fallback_dir = "SHORT" if (scanner_bias == "BEARISH" or (scanner_bias != "BULLISH" and float(s.get("pct_change") or 0.0) < 0)) else "LONG"
            cand_dir = str(dec.get("trade_decision") or dec.get("candidate_direction") or "").upper()
            if cand_dir not in ("LONG", "SHORT"):
                cand_dir = fallback_dir
            direction = str(dec.get("trade_decision") or dec.get("direction")).upper() if validated else "WAIT"

            dec_entry = float(dec.get("entry") or 0.0)
            dec_sl = float(dec.get("sl") or 0.0)
            dec_t1 = float(dec.get("t1") or 0.0)
            dec_t2 = float(dec.get("t2") or dec_t1)
            dec_geom_ok = (
                dec_entry > 0 and dec_sl > 0 and dec_t1 > 0
                and ((cand_dir == "LONG" and dec_sl < dec_entry < dec_t1 <= dec_t2)
                     or (cand_dir == "SHORT" and dec_t2 <= dec_t1 < dec_entry < dec_sl))
            )
            _prev = _prev_picks.get(f"{ex}:{str(sym).upper()}:{cand_dir}")
            if _prev is not None and float(_prev.get("sl") or 0) > 0 and float(_prev.get("t1") or 0) > 0:
                # Profit-days levels, frozen at first sight: carry forward,
                # never re-entry at current LTP (15-Dec re-anchoring removed).
                entry = float(_prev["entry"]); sl = float(_prev["sl"])
                t1 = float(_prev["t1"]); t2 = float(_prev.get("t2") or t1)
                rr = float(_prev.get("rr") or round(abs(t1 - entry) / max(0.05, abs(entry - sl)), 2))
            elif validated and cached and dec_geom_ok:
                entry = round(dec_entry, 2)
                sl = round(dec_sl, 2)
                t1 = round(dec_t1, 2)
                t2 = round(dec_t2, 2)
                rr = round(abs(t1 - entry) / max(0.05, abs(entry - sl)), 2)
            else:
                # Profit-days geometry (f60899e, before the 15-Dec forced-RR,
                # stop-clamp and re-anchor changes): entry at snapshot LTP,
                # stop 0.85x ATR, T1 2.15R, T2 3.2R. WAIT picks show levels
                # again, as they did on the profit days. Geometry uses the
                # candidate direction: the old code inverted WAIT SHORT
                # levels, a genuine bug fixed 15 Dec and kept fixed here.
                entry = round(ltp, 2)
                r_dist = max(0.3, 0.85 * atr)
                sl = round(max(0.5, entry - r_dist) if cand_dir == "LONG" else entry + r_dist, 2)
                t1 = round(entry + 2.15 * r_dist if cand_dir == "LONG" else max(0.5, entry - 2.15 * r_dist), 2)
                t2 = round(entry + 3.2 * r_dist if cand_dir == "LONG" else max(0.5, entry - 3.2 * r_dist), 2)
                rr = round(abs(t1 - entry) / max(0.05, abs(entry - sl)), 2)

            # Gate-by-gate rejection reasons, so a WAIT card can say WHY it
            # is not a trade instead of looking broken. No gate is loosened.
            wait_reasons: List[str] = []
            if not validated:
                if not cached:
                    wait_reasons.append("deep analysis pending")
                else:
                    if quality.get("is_usable_for_strategy") is not True or str(quality.get("freshness") or "").upper() == "STALE":
                        wait_reasons.append(f"data {str(quality.get('freshness') or 'unusable').lower()}")
                    agreeing_n = int(dec.get("agreeing_factors") or 0)
                    if agreeing_n < settings.trading.MIN_AGREEING_FACTORS:
                        wait_reasons.append(f"confluence {agreeing_n}/6 (needs {settings.trading.MIN_AGREEING_FACTORS})")
                    core_dir = str((dec.get("strategy_setup") or {}).get("direction") or "").upper()
                    if core_dir != cand_dir:
                        wait_reasons.append(f"core strategy {core_dir or 'no setup'}")
                    if dec.get("risk_vetoes"):
                        wait_reasons.append("risk veto: " + "; ".join(str(v) for v in dec["risk_vetoes"][:2]))
                    elif dec.get("risk_approved") is not True:
                        wait_reasons.append("risk not approved")
                    if dec.get("strategy_disabled"):
                        wait_reasons.append("strategy disabled")
                    if not wait_reasons:
                        wait_reasons.append("awaiting validated signal")
            momentum_score = round(float(s.get("priority_score") or 0.0), 1)
            conf = int((cached or {}).get("confidence") or min(88, max(50, int(45 + float(s.get("priority_score") or 20) * 0.45))))
            aiml = (cached or {}).get("aiml") or {}
            fallback_qty = (
                max(1, min(int(cap_val // max(1.0, entry)), int(risk_budget_val // max(0.05, abs(entry - sl)))))
                if entry and sl else 0
            )
            pick_item = {
                "rank": idx,
                "symbol": sym,
                "exchange": ex,
                "name": s.get("name", sym),
                "sector": s.get("sector", "NSE"),
                "ltp": round(ltp, 2),
                "pct_change": round(float(s.get("pct_change") or 0.0), 2),
                "vol_surge": round(float(s.get("vol_surge") or 1.0), 2),
                "atr_14": round(atr, 2),
                "setup": s.get("setup", "TRENDING"),
                "direction": direction,
                "candidate_direction": cand_dir,
                "entry": round(entry, 2) if entry else None,
                "sl": round(sl, 2) if sl else None,
                "t1": round(t1, 2) if t1 else None,
                "t2": round(t2, 2) if t2 else None,
                "rr": rr,
                "confidence": conf,
                "momentum_score": momentum_score,
                "first_seen_ist": (_prev or {}).get("first_seen_ist") or now_ist_str(),
                "levels_frozen": bool(entry and sl and t1),
                "ml_prob": (round(float(aiml.get("ml_bull_prob")), 1) if str(aiml.get("ml_direction") or "").upper() in ("BULLISH","LONG") and aiml.get("ml_bull_prob") is not None else round(float(aiml.get("ml_bear_prob")), 1) if str(aiml.get("ml_direction") or "").upper() in ("BEARISH","SHORT") and aiml.get("ml_bear_prob") is not None else None),
                "ml_direction": aiml.get("ml_direction"),
                "ml_regime": aiml.get("regime"),
                "agreeing_factors": int(dec.get("agreeing_factors") or 0),
                "qty_shares": int(dec.get("qty_shares") or fallback_qty),
                "news_hits": int(s.get("_news_hits") or 0),
                "catalyst": s.get("_catalyst") or "",
                "analyzed": bool(cached),
                "signal_active": bool(validated),
                "signal_status": "CONFIRMED" if validated else ("STALE_DATA" if cached and quality.get("freshness") == "STALE" else "WAITING_FOR_VALIDATED_SIGNAL"),
                "wait_reasons": wait_reasons,
                "wait_reason": "; ".join(wait_reasons),
                "updated_ist": (cached or {}).get("updated_ist") or self.scanner_updated_ist or now_ist_str(),
                "entry_updated_ist": live_q.get("retrieval_timestamp") or live_q.get("source_timestamp") or (cached or {}).get("updated_ist") or self.scanner_updated_ist or now_ist_str(),
                "entry_live_synced": False,
            }
            if ltp > 0 and entry:
                pick_item = self._sync_pick_with_live_price(
                    pick_item,
                    live_ltp=ltp,
                    cap_val=cap_val,
                    max_risk_pct=max_risk_pct,
                    risk_budget_val=risk_budget_val,
                    quote_ts=live_q.get("retrieval_timestamp") or live_q.get("source_timestamp") or now_ist_str(),
                )
            picks.append(pick_item)
        return picks

    def _get_cached_analysis_entry(self, sym: str, exchange: str = "NSE") -> Optional[Dict[str, Any]]:
        ex = str(exchange or "NSE").upper().strip()
        return self.analysis_cache.get(f"{ex}:{sym}") or self.analysis_cache.get(sym)

    def refresh_trending_picks(self, max_picks: int = 12, deep_analyze_count: int = 3) -> List[Dict[str, Any]]:
        if not self.scanner_stocks:
            self.refresh_cash_scanner(force=True)
        candidates = self._score_trending_candidates(self.scanner_stocks, max_picks=max_picks)
        # Prioritize top 3 non-penny (>=90) unrejected candidates first, then refresh oldest cached entries
        analyzed_now = 0
        now_ts = time.time()
        min_home_px = 90.0
        top3_home_syms = {
            c["symbol"]
            for c in [c for c in candidates if float(c.get("ltp") or 0.0) >= min_home_px][:3]
        }
        indexed = list(enumerate(candidates))
        ordered = sorted(
            indexed,
            key=lambda pair: (
                0 if pair[1]["symbol"] in top3_home_syms else 1,
                float((self._get_cached_analysis_entry(pair[1]["symbol"], pair[1].get("exchange", "NSE")) or {}).get("_cached_ts", 0.0)),
                pair[0],
            ),
        )
        rec_val = bool(settings.worker.ENABLE_EMBEDDED_WORKERS)
        for _, cand in ordered:
            if analyzed_now >= deep_analyze_count:
                break
            sym = cand["symbol"]
            ex = str(cand.get("exchange") or "NSE").upper().strip()
            prev_ts = float((self._get_cached_analysis_entry(sym, ex) or {}).get("_cached_ts", 0.0))
            if now_ts - prev_ts < 55.0 and prev_ts > 0:
                continue
            try:
                self.analyze_symbol(
                    sym,
                    timeframe="5m",
                    enforce_time_rules=False,
                    set_active=False,
                    prefer_cache=False,
                    exchange=ex,
                    record_validation=rec_val,
                )
                analyzed_now += 1
            except Exception as exc:
                logger.warning(f"Background trending analysis error for {ex}:{sym}: {exc}")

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
        exchange: Optional[str] = None,
        block_stale_data: Optional[bool] = None,
        record_validation: bool = True,
    ) -> Dict[str, Any]:
        raw_in = str(symbol or "RELIANCE").strip().upper()
        if raw_in.endswith(".BO"):
            ex = exchange or "BSE"
            sym = raw_in[:-3]
        elif ":" in raw_in and raw_in.split(":", 1)[0] in ("NSE", "BSE"):
            ex, sym = raw_in.split(":", 1)
        else:
            ex = str(exchange or "NSE").upper().strip()
            sym = raw_in.removesuffix(".NS") or "RELIANCE"

        tf = "1d" if timeframe == "1d" else ("15m" if timeframe == "15m" else "5m")
        if set_active:
            self.active_symbol = sym
            self.active_timeframe = tf

        cache_key = f"{ex}:{sym}"
        if prefer_cache:
            with self.lock:
                cached = self.analysis_cache.get(cache_key)
                if cached and cached.get("timeframe") == tf and cached.get("exchange", "NSE") == ex and (time.time() - float(cached.get("_cached_ts", 0))) < 75.0:
                    if set_active:
                        self.latest_analysis = cached
                    return cached

        if set_active:
            for ag in ("technical_agent", "pattern_agent", "smc_agent", "risk_agent", "confluence_agent"):
                self._set_agent_state(ag, "RUNNING", summary=f"Analyzing {ex}:{sym} ({tf})...")

        try:
            cal_open = bool(self.market_calendar.evaluate_exchange(ex).get("is_open"))
            # Intraday signals are never valid on stale candles, including weekends/off-hours.
            # A closed exchange does not make Friday's 5m bars suitable for a Sunday alert.
            strict_freshness = bool(block_stale_data if block_stale_data is not None else (tf in ("5m", "15m")))

            if hasattr(self.market_adapter, "get_ohlcv_with_meta"):
                r5 = self.market_adapter.get_ohlcv_with_meta(sym, interval="5m", period="5d", exchange=ex, allow_stale_cache=False, is_market_open=cal_open)
                r15 = self.market_adapter.get_ohlcv_with_meta(sym, interval="15m", period="15d", exchange=ex, allow_stale_cache=False, is_market_open=cal_open)
                r1d = self.market_adapter.get_ohlcv_with_meta(sym, interval="1d", period="1y", exchange=ex, allow_stale_cache=False, is_market_open=cal_open) if tf == "1d" else None
                df_5m, df_15m, df_1d = r5["df"], r15["df"], (r1d["df"] if r1d else None)
                # Never substitute another timeframe: 5m data must not be labelled or analyzed as 15m/1d.
                chart_meta = r1d["quality"] if tf == "1d" else (r15["quality"] if tf == "15m" else r5["quality"])
            else:
                df_5m = self.market_adapter.get_ohlcv(sym, interval="5m", period="5d")
                df_15m = self.market_adapter.get_ohlcv(sym, interval="15m", period="15d")
                df_1d = self.market_adapter.get_ohlcv(sym, interval="1d", period="1y") if tf == "1d" else None
                # Legacy adapters follow the same strict timeframe rule as metadata-aware adapters.
                chart_df_tmp = df_1d if tf == "1d" else (df_15m if tf == "15m" else df_5m)
                chart_meta = assess_dataframe_quality(
                    chart_df_tmp, symbol=sym, exchange=ex, timeframe=tf, provider="market_adapter", is_market_open=cal_open
                ).to_dict()

            # Select only the requested timeframe. Missing data must fail closed rather than
            # silently drawing 5m candles under a 15m/1d label.
            chart_df = df_1d if tf == "1d" else (df_15m if tf == "15m" else df_5m)

            if chart_df is None or chart_df.empty or chart_meta.get("validation_status") != "OK":
                msg = chart_meta.get("error") or f"No valid {tf} bars returned for {ex}:{sym}"
                for ag in ("technical_agent", "pattern_agent", "smc_agent", "risk_agent", "confluence_agent"):
                    self._set_agent_state(ag, "ERROR", summary=msg, error=msg)
                self.adapters_health["yfinance"] = {
                    "status": "ERROR",
                    "last_ok_ist": self.adapters_health["yfinance"].get("last_ok_ist"),
                    "error": msg,
                }
                return {
                    "symbol": sym,
                    "exchange": ex,
                    "timeframe": tf,
                    "updated_ist": now_ist_str(),
                    "data_quality": chart_meta,
                    "error": msg,
                    "decision": {"signal_active": False, "veto_reasons": [chart_meta.get("validation_status", "MISSING")]},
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

            read_only_stale = bool(strict_freshness and chart_meta.get("freshness") == FreshnessStatus.STALE.value)
            stale_read_only_msg = ""
            if read_only_stale:
                stale_read_only_msg = (
                    f"READ-ONLY HISTORICAL SESSION for {ex}:{sym} ({tf}): data is STALE/DELAYED "
                    f"({chart_meta.get('age_seconds')}s old; last bar {chart_meta.get('source_timestamp')}) — new trade entries disabled."
                )

            self.adapters_health["yfinance"] = {
                "status": "OK",
                "last_ok_ist": now_ist_str(),
                "error": None,
                "provider": chart_meta.get("provider", "yfinance"),
                "is_realtime": False,
            }
            from core.adaptive_calibration import get_cached_or_compute_calibration

            stats = self.storage.get_strategy_stats()
            cal_prof = get_cached_or_compute_calibration(self.storage)
            disabled = {s["strategy"] for s in stats if not s["enabled"]} | set(cal_prof.get("disabled_strategies") or ())
            sb_map = {s["strategy"]: s for s in stats}
            for sid_k, s_meta in (cal_prof.get("strategies") or {}).items():
                if isinstance(s_meta, dict):
                    merged = dict(sb_map.get(sid_k) or {"strategy": sid_k})
                    merged["enabled"] = bool(s_meta.get("enabled", True)) and merged.get("enabled", True)
                    merged["eval_metrics"] = {
                        "win_rate_pct": s_meta.get("win_rate_pct"),
                        "trades": int(s_meta.get("trades") or 0),
                    }
                    sb_map[sid_k] = merged
            daily = self._compute_real_daily_risk()

            if read_only_stale:
                from types import SimpleNamespace
                conf_res = SimpleNamespace(
                    data={
                        "signal_active": False,
                        "trade_decision": "NO_TRADE",
                        "veto_reasons": ["STALE_MARKET_DATA", "READ_ONLY_HISTORICAL"],
                        "agent_scores": {},
                    },
                    confidence=0,
                    summary=stale_read_only_msg,
                    reasons=[stale_read_only_msg],
                )
            else:
                conf_res = self.confluence_agent.evaluate(
                    symbol=sym,
                    df_5m=df_5m if not df_5m.empty else chart_df,
                    df_15m=df_15m if not df_15m.empty else chart_df,
                    trades_today=daily["trades_today"],
                    daily_pnl_inr=daily["daily_realized_pnl_inr"],
                    disabled_strategies=disabled,
                    enforce_time_rules=enforce_time_rules,
                    exchange=ex,
                    timeframe=tf,
                    provider=chart_meta.get("provider", "yfinance"),
                    is_market_open=cal_open,
                    scoreboard_by_strategy=sb_map,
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
            # Reconcile open historical signals without mutating original entry/SL/target values
            self.reconcile_open_signals(sym, chart_df, d, exchange=ex)

            rl_shadow_res: Dict[str, Any] = {
                "shadow_only": True,
                "manual_only": True,
                "order_executed": False,
                "selected_action": "NO_TRADE",
                "explanation": "RL shadow applies only to validated 5m/15m intraday cash bars.",
            }
            validation_res: Dict[str, Any] = {}
            if tf in ("5m", "15m") and record_validation:
                try:
                    idx_df = None
                    try:
                        idx_sym = "^BSESN" if ex == "BSE" else "^NSEI"
                        idx_raw = self.market_adapter.get_historical_data(idx_sym, interval=tf, period="5d")
                        if idx_raw is not None and not idx_raw.empty:
                            idx_df = idx_raw
                    except Exception:
                        idx_df = None
                    p_acct = self.paper_engine.get_account_summary()
                    validation_res = self.shadow_validator.evaluate_and_record_signal(
                        df=chart_df,
                        symbol=sym,
                        exchange=ex,
                        timeframe=tf,
                        provider=chart_meta.get("provider", "yfinance"),
                        is_market_open=cal_open,
                        news_items=self.storage.get_recent_news(limit=25),
                        index_df=idx_df,
                        capital_inr=p_acct["equity_inr"],
                        daily_pnl_inr=p_acct["daily_realized_pnl_inr"],
                        trades_today=p_acct["trades_today"],
                        consecutive_losses=p_acct["consecutive_losses"],
                        enforce_time_rules=enforce_time_rules,
                    )
                    rl_shadow_res = validation_res.get("rl_output") or rl_shadow_res
                    p_step = self.paper_engine.process_market_bars(sym, chart_df, exchange=ex)
                    for note_evt in p_step.get("notifications") or []:
                        self.alerts.broadcast(
                            note_evt["message"],
                            symbol=note_evt.get("symbol", sym),
                            title=note_evt.get("title", "DHANVIX Paper Trade"),
                            category=note_evt.get("category", "PAPER_EVENT"),
                            priority=note_evt.get("priority", "default"),
                            dedup_key=note_evt.get("dedup_key"),
                        )
                    sel_setup = validation_res.get("selected_setup")
                    bar_hhmm_live = ""
                    if chart_df is not None and not chart_df.empty:
                        try:
                            _ts_last = pd.Timestamp(chart_df.index[-1])
                            _ts_ist = _ts_last.tz_localize(IST) if _ts_last.tzinfo is None else _ts_last.tz_convert(IST)
                            bar_hhmm_live = _ts_ist.strftime("%H:%M")
                        except Exception:
                            bar_hhmm_live = ""
                    within_live_window = (not cal_open) or (not bar_hhmm_live) or (
                        settings.trading.MARKET_OPEN_BLOCK_END <= bar_hhmm_live < settings.trading.NO_NEW_ENTRY_AFTER
                    )
                    if (
                        (not read_only_stale)
                        and within_live_window
                        and sel_setup
                        and validation_res.get("decision") in ("LONG", "SHORT")
                        and not validation_res.get("duplicate_skipped")
                    ):
                        p_res = self.paper_engine.submit_simulated_entry(
                            {**sel_setup, "source_agent": "shadow_validation", "signal_source": "SHADOW"},
                            signal_id=validation_res.get("signal_id") or "",
                            rl_model_version=validation_res.get("rl_model_version", "NONE_UNAPPROVED"),
                            observation_dict=(sel_setup.get("rl_observation") or None),
                            is_market_open=cal_open,
                            enforce_time_rules=enforce_time_rules,
                        )
                        validation_res["paper_submission"] = p_res
                        if p_res.get("accepted"):
                            self.alerts.broadcast(
                                format_finalized_trade_alert({
                                    **sel_setup,
                                    "symbol": sym,
                                    "exchange": ex,
                                    "direction": validation_res["decision"],
                                    "strategy_id": validation_res.get("strategy_id"),
                                    "explanation": validation_res.get("explanation"),
                                }),
                                symbol=sym,
                                channels=["TELEGRAM"],
                                title=f"DHANVIX Signal {ex}:{sym}",
                                category="FINALIZED_SIGNAL",
                                dedup_key=f"tg_sig_{ex}_{sym}_{validation_res.get('signal_id')}",
                            )
                except Exception as exc:
                    logger.warning(f"Live shadow/paper evaluation skipped for {ex}:{sym}: {exc}")
                    rl_shadow_res["explanation"] = f"RL shadow skipped: {exc}"

            if read_only_stale:
                d = dict(d or {})
                d["signal_active"] = False
                d["trade_decision"] = "NO_TRADE"
                d["veto_reasons"] = list(dict.fromkeys([*(d.get("veto_reasons") or []), "STALE_MARKET_DATA", "READ_ONLY_HISTORICAL"]))
                for k in ("entry", "stop_loss", "target_1", "target_2"):
                    d[k] = None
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

            multi_agent_consensus = build_multi_agent_consensus(
                symbol=sym,
                exchange=ex,
                direction=str(d.get("direction") or d.get("trade_decision") or "NO_TRADE"),
                indicators=tf_metrics,
                factor_votes=d.get("factor_votes") or {},
                risk_assessment={"approved": bool(d.get("risk_approved")), "veto_reasons": d.get("risk_vetoes") or []},
                rl_output=rl_shadow_res,
                strategy_setup={"strategy": d.get("strategy"), "risk_reward": d.get("rr"), "market_regime": d.get("market_regime")},
                calibrated_probability=d.get("calibrated_probability"),
            )
            d["multi_agent"] = multi_agent_consensus

            if record_validation and d.get("signal_active"):
                recent_sigs = self.storage.get_signals_journal(limit=100)
                already = any(
                    s["symbol"] == sym
                    and s.get("exchange", "NSE") == ex
                    and s["status"] == "OPEN"
                    and s["direction"] == d["direction"]
                    and s["strategy"] == d["strategy"]
                    for s in recent_sigs
                )
                if not already:
                    sig_payload = {**d, "confidence": conf_res.confidence, "reasons": conf_res.reasons}
                    saved_sig_id = self.storage.save_signal(sig_payload)
                    norm_conf = normalize_confluence_signal(
                        sym,
                        {
                            "confidence": conf_res.confidence,
                            "reasons": conf_res.reasons,
                            "decision": {**d, "rl_shadow": rl_shadow_res},
                            "indicators": tf_metrics,
                            "timeframe": tf,
                            "updated_ist": now_ist_str(),
                        },
                        exchange=ex,
                        signal_id=saved_sig_id,
                    )
                    conf_paper_res = None
                    if norm_conf is not None and tf in ("5m", "15m"):
                        conf_paper_res = self.paper_engine.submit_signal(
                            norm_conf.to_shadow_compatible_dict(),
                            is_market_open=cal_open,
                            enforce_time_rules=enforce_time_rules,
                        )
                        if isinstance(validation_res, dict) and conf_paper_res.get("accepted"):
                            validation_res["confluence_paper_submission"] = conf_paper_res
                    self.alerts.broadcast(
                        format_finalized_trade_alert({
                            **sig_payload,
                            "exchange": ex,
                            "rl_action": rl_shadow_res.get("selected_action"),
                            "explanation": conf_res.summary,
                        }),
                        symbol=sym,
                        title=f"DHANVIX Signal {ex}:{sym}",
                        category="FINALIZED_SIGNAL",
                        dedup_key=f"conf_sig_{ex}_{sym}_{d['direction']}_{saved_sig_id}",
                    )

            analysis_bundle = {
                "symbol": sym,
                "exchange": ex,
                "timeframe": tf,
                "updated_ist": now_ist_str(),
                "data_quality": chart_meta,
                "error": stale_read_only_msg if read_only_stale else None,
                "decision": d,
                "confidence": 0 if read_only_stale else conf_res.confidence,
                "summary": stale_read_only_msg if read_only_stale else conf_res.summary,
                "reasons": ([stale_read_only_msg] + conf_res.reasons + aiml_res.reasons[:1]) if read_only_stale else (conf_res.reasons + aiml_res.reasons[:1]),
                "aiml": aiml_res.data,
                "rl_shadow": rl_shadow_res,
                "validation": validation_res,
                "multi_agent": multi_agent_consensus,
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
                self.analysis_cache[f"{ex}:{sym}"] = analysis_bundle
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

    def reconcile_open_signals(
        self,
        symbol: str,
        chart_df,
        current_decision: Dict[str, Any],
        exchange: str = "NSE",
    ) -> List[Dict[str, Any]]:
        """
        Check OPEN signals in signals_journal against newly arrived market bars:
        closes T1 hits, SL breaches, or condition-break INVALIDATED setups without
        modifying original entry/SL/target/signal_timestamp fields.
        """
        if chart_df is None or chart_df.empty:
            return []
        ltp = float(chart_df["Close"].iloc[-1])
        hi = float(chart_df["High"].iloc[-1])
        lo = float(chart_df["Low"].iloc[-1])
        ex = str(exchange or "NSE").upper()
        sym = str(symbol or "").upper()
        new_dir = current_decision.get("trade_decision") or current_decision.get("direction")

        last_bar_ts = chart_df.index[-1]
        try:
            last_bar_epoch = pd.Timestamp(last_bar_ts).timestamp()
        except Exception:
            last_bar_epoch = None

        closed_updates: List[Dict[str, Any]] = []
        open_sigs = [
            s
            for s in self.storage.get_signals_journal(limit=100)
            if s["status"] == "OPEN" and s["symbol"] == sym and s.get("exchange", "NSE") == ex
        ]
        for s in open_sigs:
            entry = float(s["entry_price"] or 0.0)
            sl = float(s["stop_loss"] or 0.0)
            t1 = float(s["target_1"] or 0.0)
            if entry <= 0 or sl <= 0 or t1 <= 0:
                continue  # legacy zero-level rows: never resolve against fake levels
            qty = max(1, int(s["qty_shares"] or 1))
            risk_sh = max(0.01, abs(entry - sl))
            is_long = str(s["direction"]).upper() == "LONG"

            same_birth_bar = False
            if last_bar_epoch is not None and s.get("data_timestamp"):
                try:
                    same_birth_bar = last_bar_epoch <= pd.Timestamp(s["data_timestamp"]).timestamp()
                except Exception:
                    same_birth_bar = False

            status = None
            exit_px = ltp
            note = ""
            if is_long:
                if not same_birth_bar and lo <= sl:
                    status, exit_px, note = "STOP_LOSS", sl, "Stop-loss breached on latest bar."
                elif not same_birth_bar and hi >= t1:
                    status, exit_px, note = "WIN_T1", t1, "Target 1 reached."
                elif not same_birth_bar and current_decision.get("signal_active") and new_dir == "SHORT":
                    status, exit_px, note = "INVALIDATED", ltp, "Direction flipped bearish; setup invalidated."
            else:
                if not same_birth_bar and hi >= sl:
                    status, exit_px, note = "STOP_LOSS", sl, "Stop-loss breached on latest bar."
                elif not same_birth_bar and lo <= t1:
                    status, exit_px, note = "WIN_T1", t1, "Target 1 reached."
                elif not same_birth_bar and current_decision.get("signal_active") and new_dir == "LONG":
                    status, exit_px, note = "INVALIDATED", ltp, "Direction flipped bullish; setup invalidated."

            if status:
                gross_pnl = ((exit_px - entry) if is_long else (entry - exit_px)) * qty
                realized_r = round(((exit_px - entry) if is_long else (entry - exit_px)) / risk_sh, 2)
                self.storage.close_signal(s["id"], status, round(exit_px, 2), realized_r, round(gross_pnl, 2), outcome_note=note)
                closed_updates.append({"id": s["id"], "status": status, "exit_price": round(exit_px, 2), "realized_r": realized_r, "note": note})
        return closed_updates

    def _compute_real_daily_risk(self) -> Dict[str, Any]:
        prof = self.get_user_capital_profile()
        cap = float(prof["capital_inr"])
        lev = float(prof["leverage_x"])
        buying_power = float(prof["buying_power_inr"])
        max_risk_pct = min(2.0, max(0.1, float(settings.trading.MAX_RISK_PER_TRADE_PCT)))
        risk_budget = round(cap * (max_risk_pct / 100.0), 2)
        loss_cap = -round(cap * (float(settings.trading.DAILY_LOSS_CAP_PCT) / 100.0), 2)
        today_prefix = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        journal = self.storage.get_signals_journal(limit=250)
        signals_today = sum(1 for j in journal if str(j.get("created_ist", "")).startswith(today_prefix))
        resolved = [
            j for j in journal
            # Journal writes WIN_T1/STOP_LOSS/INVALIDATED; the old filter never matched,
            # so daily P&L stayed 0 and the daily loss lock never triggered.
            if str(j.get("status", "")).upper() in ("WIN_T1", "WIN_T2", "STOP_LOSS", "INVALIDATED", "WIN", "LOSS", "T1_HIT", "SL_HIT", "CLOSED")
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

    def _compute_risk_banner(
        self,
        daily_stats: Dict[str, Any],
        active_decision: Dict[str, Any],
        now_ist: Optional[datetime.datetime] = None,
        market_status: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        ms = market_status or self.market_calendar.get_market_status(
            now=now_ist,
            daily_locked=bool(daily_stats.get("daily_locked", False)),
            latest_data_ist=self.scanner_updated_ist,
        )
        sess = ms.get("session") or {}
        window_status = str(sess.get("window_status") or "MARKET_CLOSED")
        market_open = bool(ms.get("is_open"))
        opening_block = window_status == "OPENING_5M_BLOCK"
        late_block = window_status in ("POST_1445_BLOCK", "FORCE_EXIT_1510")
        force_exit_alert = window_status == "FORCE_EXIT_1510"

        return {
            "window_status": window_status,
            "market_status": ms.get("status"),
            "status_label": ms.get("status_label"),
            "exchange": ms.get("exchange"),
            "date": ms.get("date"),
            "day": ms.get("day"),
            "timezone": ms.get("timezone"),
            "calculated_at": ms.get("calculated_at"),
            "calendar_verified": ms.get("calendar_verified", False),
            "error": ms.get("error"),
            "holiday_name": ms.get("holiday_name"),
            "special_session_name": ms.get("special_session_name"),
            "exchanges": ms.get("exchanges"),
            "session": sess,
            "next_open": ms.get("next_open"),
            "data_freshness": ms.get("data_freshness"),
            "hhmm_ist": ms.get("hhmm"),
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

    def _validated_intraday_signal_map(self) -> Dict[str, Dict[str, Any]]:
        """Return the single source of truth for actionable intraday directions."""
        out: Dict[str, Dict[str, Any]] = {}
        with self.lock:
            cached_rows = list(self.analysis_cache.items())
        for sym, bundle in cached_rows:
            quality = bundle.get("data_quality") or {}
            decision = bundle.get("decision") or {}
            direction = str(decision.get("trade_decision") or decision.get("direction") or "").upper()
            if (
                bundle.get("timeframe") not in ("5m", "15m")
                or quality.get("is_usable_for_strategy") is not True
                or str(quality.get("freshness") or "").upper() == "STALE"
                or decision.get("signal_active") is not True
                or decision.get("risk_approved") is not True
                or direction not in ("LONG", "SHORT")
                or decision.get("strategy_disabled")
                or decision.get("risk_vetoes")
            ):
                continue
            entry = float(decision.get("entry") or 0.0)
            sl = float(decision.get("sl") or 0.0)
            t1 = float(decision.get("t1") or 0.0)
            t2 = float(decision.get("t2") or t1)
            if entry <= 0 or sl <= 0 or t1 <= 0:
                continue
            risk = (entry - sl) if direction == "LONG" else (sl - entry)
            reward = (t1 - entry) if direction == "LONG" else (entry - t1)
            if risk <= 0 or reward <= 0:
                continue
            rr = round(reward / risk, 2)
            if rr + 1e-6 < float(settings.trading.MIN_PLANNER_RR):
                continue
            out[sym] = {
                "direction": direction, "entry": entry, "sl": sl, "t1": t1, "t2": t2,
                "rr": rr, "confidence": int(bundle.get("confidence") or 0),
                "agreeing_factors": int(decision.get("agreeing_factors") or 0),
                "strategy": decision.get("strategy") or decision.get("strategy_id") or "CONFLUENCE",
                "updated_ist": bundle.get("updated_ist"),
            }
        return out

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
            validated_signals=self._validated_intraday_signal_map(),
        )

    def push_5m_telegram_update(self, force: bool = False, now_ist: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        """Pushes continuous 5m AI/ML + Pattern + 5x Rally picks to Telegram every 5 minutes or on force."""
        prof = self.get_user_capital_profile()
        if not force and not prof["telegram_live_enabled"]:
            return {"ok": False, "skipped": True, "reason": "Telegram auto-pulse paused"}
        dt = now_ist or datetime.datetime.now(IST)
        cal_st = self.market_calendar.evaluate_exchange("NSE", now=dt)
        market_open = bool(cal_st.get("is_open"))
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
            title="DHANVIX 5m AI/ML Update",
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
            title=f"DHANVIX 09:10 AM 5x Top Picks (<=₹{max_px:.0f})",
            priority="high",
        )
        return {"ok": True, "picks": picks, "message": msg, "outcomes": outcomes}

    def get_top3_stocks(self) -> List[Dict[str, Any]]:
        """Top 3 as on the profit days: highest-ranked non-penny picks
        (>= Rs90) with entry/SL/target levels, WAIT picks included."""
        def _eligible(p: Dict[str, Any]) -> bool:
            return (
                float(p.get("ltp") or 0.0) >= 90.0
                and float(p.get("entry") or 0.0) > 0
                and float(p.get("sl") or 0.0) > 0
                and float(p.get("t1") or 0.0) > 0
            )
        picks = [p for p in (self.trending_picks or []) if _eligible(p)][:3]
        if not picks:
            try:
                self.refresh_trending_picks(max_picks=12, deep_analyze_count=3)
                picks = [p for p in (self.trending_picks or []) if _eligible(p)][:3]
            except Exception:
                picks = []
        return picks[:3]

    def format_top3_whatsapp_message(self, picks: List[Dict[str, Any]], now_ist_label: Optional[str] = None) -> str:
        """Format strictly the Top 3 NSE stocks cleanly for WhatsApp."""
        daily = self._compute_real_daily_risk()
        cap = float(daily.get("capital_inr") or 100_000.0)
        risk_pct = float(daily.get("max_risk_per_trade_pct") or settings.trading.MAX_RISK_PER_TRADE_PCT)
        risk_budget = float(daily.get("risk_budget_per_trade_inr") or round(cap * (risk_pct / 100.0), 2))
        ts_lbl = now_ist_label or now_ist_str()

        if not picks:
            return "\n".join([
                "📊 *DHANVIX — TOP 3 STOCKS (NSE)*",
                f"• Status: No eligible Top 3 setups (>= ₹90) ready yet.",
                f"• Checked At: {ts_lbl}",
            ])

        lines = [
            "📊 *DHANVIX — TOP 3 STOCKS ONLY (NSE)*",
            f"Capital: ₹{cap:,.0f} | Risk: {risk_pct:g}% (₹{risk_budget:,.0f}) | Min R:R 1:{settings.trading.MIN_PLANNER_RR:g}",
            f"Updated: {ts_lbl}",
            "",
        ]
        picks = [p for p in picks
                 if float(p.get("entry") or 0) > 0 and float(p.get("sl") or 0) > 0 and float(p.get("t1") or 0) > 0]
        if not picks:
            return "\n".join([
                "📊 *DHANVIX — TOP 3 STOCKS (NSE)*",
                "• Status: No Top 3 setups ready yet.",
                f"• Checked At: {ts_lbl}",
            ])
        for idx, p in enumerate(picks[:3], 1):
            sym = str(p.get("symbol") or "").upper()
            direction = str(p.get("direction") or "WAIT").upper()
            if direction == "WAIT":
                direction = f"WAIT {str(p.get('candidate_direction') or 'LONG').upper()}"
            ltp = float(p.get("ltp") or p.get("entry") or 0.0)
            pct = float(p.get("pct_change") or 0.0)
            entry = float(p.get("entry") or ltp)
            sl = float(p.get("sl") or 0.0)
            t1 = float(p.get("t1") or 0.0)
            t2 = float(p.get("t2") or t1)
            rr = float(p.get("rr") or round(abs(t1 - entry) / max(0.05, abs(entry - sl)), 2))
            conf = p.get("confidence")
            risk_sh = max(0.05, abs(entry - sl))
            qty_1x = max(1, min(int(cap // max(1.0, entry)), int(risk_budget // risk_sh)))
            cat_note = str(p.get("catalyst") or "").strip()
            setup_lbl = str(p.get("setup") or "TRENDING").replace("_", " ").title()
            vol_s = float(p.get("vol_surge") or 1.0)
            lines.extend([
                f"{idx}. *{sym}* [{direction}] · ₹{ltp:,.2f} ({pct:+.2f}%)",
                f"• Entry: ₹{entry:,.2f} | SL: ₹{sl:,.2f}",
                f"• Target 1: ₹{t1:,.2f} | Target 2: ₹{t2:,.2f}",
                f"• R:R: 1:{rr:g} | 1X Qty: {qty_1x} sh" + (f" | Confidence: {conf}%" if conf else ""),
                f"• Setup: {setup_lbl} · Vol {vol_s:.1f}x" + (f" · {cat_note[:90]}" if cat_note else ""),
                "",
            ])
        lines.append("(Decision-support only — no auto-order)")
        return "\n".join(lines).strip()

    def send_top3_to_whatsapp(
        self,
        force: bool = False,
        now_ist: Optional[datetime.datetime] = None,
    ) -> Dict[str, Any]:
        """Send strictly the Top 3 stocks to WhatsApp (no other notifications routed to WhatsApp)."""
        dt = now_ist or datetime.datetime.now(IST)
        if not force:
            if not getattr(settings.alerts, "WHATSAPP_ENABLED", False):
                return {"ok": True, "skipped": True, "delivered": False, "reason": "WHATSAPP_DISABLED"}
            cal_st = self.market_calendar.evaluate_exchange("NSE", now=dt)
            hhmm = cal_st.get("hhmm") or dt.strftime("%H:%M")
            in_window = bool(cal_st.get("is_open")) or (cal_st.get("status") == "PRE_OPEN" and hhmm >= "09:05")
            if not in_window:
                return {"ok": True, "skipped": True, "delivered": False, "reason": "OUTSIDE_TRADING_WINDOW"}

        top3 = self.get_top3_stocks()
        if not top3:
            return {"ok": False, "skipped": True, "delivered": False, "picks": [], "reason": "No Top 3 stocks available"}

        today_str = dt.strftime("%Y-%m-%d")
        sig = f"{today_str}:" + "|".join(f"{p.get('symbol')}:{p.get('direction')}" for p in top3)
        now_ep = time.time()
        if not force:
            prev_sig = (self.storage.get_setting("last_whatsapp_top3_sig") or "").strip()
            prev_ep = float(self.storage.get_setting("last_whatsapp_top3_sent_epoch") or 0.0)
            cooldown = max(60, int(getattr(settings.alerts, "WHATSAPP_TOP3_COOLDOWN_SECONDS", 1800) or 1800))
            if sig == prev_sig:
                return {"ok": True, "skipped": True, "delivered": False, "picks": top3, "reason": "TOP3_UNCHANGED"}
            if prev_ep > 0 and (now_ep - prev_ep) < cooldown:
                return {"ok": True, "skipped": True, "delivered": False, "picks": top3, "reason": "TOP3_COOLDOWN_ACTIVE"}

        msg = self.format_top3_whatsapp_message(top3, now_ist_label=dt.strftime("%Y-%m-%d %H:%M:%S IST"))
        outcomes = self.alerts.broadcast(
            msg,
            symbol="TOP3_STOCKS",
            channels=["WHATSAPP"],
            title="DHANVIX Top 3 Stocks",
            priority="high",
            category="TOP3_STOCKS",
            dedup_key="" if force else f"wa_top3_{sig}",
            allow_duplicate=bool(force),
        )
        delivered = any(bool(o.get("delivered")) for o in outcomes)
        note = "; ".join(str(o.get("note") or "") for o in outcomes if o.get("note"))
        if delivered:
            try:
                self.storage.set_setting("last_whatsapp_top3_sig", sig)
                self.storage.set_setting("last_whatsapp_top3_sent_epoch", str(now_ep))
            except Exception:
                pass
        return {
            "ok": delivered,
            "delivered": delivered,
            "picks": top3,
            "message": msg,
            "outcomes": outcomes,
            "note": note,
        }

    def monitor_active_picks_for_termination(self, now_ist: Optional[datetime.datetime] = None) -> List[str]:
        """Monitors today's tracked picks for SL breach, 09:15 gap invalidation, +1R/T1 hits, & 15:10 exit."""
        dt = now_ist or datetime.datetime.now(IST)
        cal_st = self.market_calendar.evaluate_exchange("NSE", now=dt)
        today_str = cal_st["date"]
        hhmm = cal_st["hhmm"]
        picks = self.storage.get_monitored_picks(today_str)
        alerts_sent: List[str] = []

        # 15:10 IST Hard Exit Guard across all active picks on live trading sessions
        if cal_st["is_open"] and cal_st["session"]["window_status"] == "FORCE_EXIT_1510":
            active = [p for p in picks if p["status"] == "ACTIVE" and "TIME_EXIT_1510" not in p["notified_events"]]
            if active:
                syms = ", ".join(p["symbol"] for p in active)
                msg = "\n".join([
                    "⏰ TERMINATE ALL / HARD EXIT (15:10 IST)",
                    f"• Action: Exit open intraday positions before MIS square-off",
                    f"• Symbols: {syms}",
                ])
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
                    msg = "\n".join([
                        f"🚨 TERMINATE NOW ({sym})",
                        f"• Reason: 09:15 Open ₹{day_open:.2f} breached SL ₹{sl:.2f}",
                        "• Action: Skip or exit setup immediately",
                    ])
                    self.alerts.broadcast(msg, symbol=sym, title=f"URGENT: TERMINATE {sym}", priority="urgent")
                    self.storage.record_monitored_pick_event(today_str, sym, "GAP_TERM", "TERMINATED")
                    alerts_sent.append(msg)
                    continue

            # Stop Loss Breach / Reversal Invalidation
            sl_hit = (ltp <= sl) if is_buy else (ltp >= sl)
            if sl_hit and "SL_TERM" not in evts:
                msg = "\n".join([
                    f"🚨 TERMINATE NOW ({sym} {p['direction']})",
                    f"• Current Price: ₹{ltp:.2f}",
                    f"• Stop Loss Breached: ₹{sl:.2f}",
                    "• Action: Exit trade immediately to cap risk",
                ])
                self.alerts.broadcast(msg, symbol=sym, title=f"URGENT: TERMINATE {sym}", priority="urgent")
                self.storage.record_monitored_pick_event(today_str, sym, "SL_TERM", "TERMINATED")
                alerts_sent.append(msg)
                continue

            # Target 1 Reached
            t1_hit = (ltp >= t1) if is_buy else (ltp <= t1)
            if t1_hit and "T1_HIT" not in evts:
                msg = "\n".join([
                    f"🎯 TARGET 1 HIT ({sym})",
                    f"• Current Price: ₹{ltp:.2f}",
                    f"• Target 1: ₹{t1:.2f}",
                    "• Action: Book partial & trail remaining stop-loss",
                ])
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

    def start_held_position_5s_monitor(self, stop_event: Optional[threading.Event] = None) -> bool:
        """Start the single dedicated 5-second live GOOD/BAD Telegram position monitor thread."""
        with self._pos_pulse_lock:
            if self._pos_pulse_thread and self._pos_pulse_thread.is_alive():
                return False

            def _loop():
                tick_n = 0
                interval = max(2, int(getattr(settings.alerts, "USER_POSITION_PULSE_SECONDS", 5) or 5))
                while True:
                    if stop_event is not None and stop_event.is_set():
                        return
                    try:
                        active = self.storage.get_active_user_positions()
                        if active:
                            if (time.time() - self.news_last_refresh_ts) > 180.0 and (tick_n % 4 == 0):
                                self.refresh_news_tracked()
                            if tick_n % 4 == 0:
                                self.monitor_user_held_positions(analyze_fresh=True)
                            self.send_user_position_5s_pulse()
                            self.broadcast_state()
                    except Exception as exc:
                        logger.warning(f"Held position 5s monitor warning: {exc}")
                    tick_n += 1
                    if stop_event is not None:
                        if stop_event.wait(interval):
                            return
                    else:
                        if not self.running:
                            return
                        time.sleep(interval)

            th = threading.Thread(target=_loop, daemon=True, name="held-pos-5s-pulse")
            self._pos_pulse_thread = th
            th.start()
            return True

    def _held_positions_monitor_loop(self):
        """Dedicated background thread checking user positions every 5s across all agents — even when website is closed."""
        tick_n = 0
        interval = max(2, int(getattr(settings.alerts, "USER_POSITION_PULSE_SECONDS", 5) or 5))
        while self.running:
            try:
                active = self.storage.get_active_user_positions()
                if active:
                    if (time.time() - self.news_last_refresh_ts) > 180.0 and (tick_n % 4 == 0):
                        self.refresh_news_tracked()
                    if tick_n % 4 == 0:
                        self.monitor_user_held_positions(analyze_fresh=True)
                    self.send_user_position_5s_pulse()
                    self.broadcast_state()
            except Exception as exc:
                logger.warning(f"Held position monitor warning: {exc}")
            tick_n += 1
            for _ in range(interval):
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
        is_short_phrase = bool(
            re.search(r"\b(?:shorted|i\s+shorted|sold\s+fresh|entered\s+(?:a\s+)?short|sold\s+\S+\s+short|short\s+trade|bearish\s+position|/short)\b", low)
        )
        side = "SELL" if is_short_phrase else "BUY"
        direction = "SHORT" if side == "SELL" else "LONG"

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

        # Original pre-15-Dec geometry: T1 at 2.1R, T2 at 3.1R. The 15-Dec
        # forced 3R/4R targets sat too far away and mostly never got hit.
        risk_dist = max(0.5, round(abs(buy_price - sl), 2))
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
        if isinstance(pos, dict):
            pos["direction"] = direction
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

    def _collect_position_threats(
        self,
        pos: Dict[str, Any],
        ltp: float,
        bundle: Optional[Dict[str, Any]] = None,
        now_ist: Optional[datetime.datetime] = None,
        recent_news: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Evaluate direction-aware P&L, structural threats, and GOOD/BAD position verdict."""
        dt = now_ist or datetime.datetime.now(IST)
        hhmm = dt.strftime("%H:%M")
        sym = str(pos["symbol"]).upper()
        is_buy = str(pos.get("side") or "BUY").upper() != "SELL"
        buy_px = float(pos.get("buy_price") or 0.0)
        sl = float(pos.get("stop_loss") or 0.0)
        t1 = float(pos.get("target_1") or 0.0)
        qty = max(1, int(pos.get("qty") or 1))
        ind = (bundle or {}).get("indicators") or {}
        atr = max(0.25, float(ind.get("atr") or abs(buy_px - sl) or (buy_px * 0.01)))

        threats: List[str] = []
        urgent_reason: Optional[str] = None

        sl_hit = (ltp <= sl) if is_buy else (ltp >= sl)
        if sl_hit:
            threats.append(f"SL breached (₹{ltp:.2f} vs SL ₹{sl:.2f})")
            urgent_reason = "SL_BREACH"

        sl_dist = (ltp - sl) if is_buy else (sl - ltp)
        sl_near = (not sl_hit) and sl > 0 and (0 < sl_dist <= max(ltp * 0.0035, 0.35 * atr))
        if sl_near:
            threats.append(f"Near Stop Loss (₹{ltp:.2f} vs SL ₹{sl:.2f})")

        cal_held = self.market_calendar.evaluate_exchange("NSE", now=dt)
        if cal_held["is_open"] and cal_held["session"]["window_status"] == "FORCE_EXIT_1510":
            threats.append(f"15:10 IST square-off exit window ({hhmm} IST)")
            urgent_reason = urgent_reason or "TIME_EXIT_1510"

        adverse_sent = "BEARISH" if is_buy else "BULLISH"
        for n in (recent_news or []):
            tkrs = [str(t).upper() for t in (n.get("tickers") or [])]
            if (sym in tkrs or sym.lower() in str(n.get("title") or "").lower()) and n.get("sentiment") == adverse_sent and int(n.get("strength") or 1) >= 4:
                threats.append(f"Adverse news: {str(n.get('title') or '')[:80]}")
                urgent_reason = urgent_reason or "NEGATIVE_NEWS"
                break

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

            if is_buy and (ma.get("cross_status") == "DEATH_CROSS_20_200" or "DOWNTREND" in str(ph.get("expected_change") or "")):
                threats.append(f"MA/Phase shift: {ph.get('expected_change') or ma.get('cross_status')}")
            elif not is_buy and (ma.get("cross_status") == "GOLDEN_CROSS_20_200" or "UPTREND" in str(ph.get("expected_change") or "")):
                threats.append(f"MA/Phase shift: {ph.get('expected_change') or ma.get('cross_status')}")

            ml_dir = str(aiml.get("ml_direction") or "").upper()
            if is_buy and ml_dir == "SHORT" and float(aiml.get("ml_bear_prob") or 50.0) >= 62.0:
                threats.append(f"5m AI/ML flipped SHORT ({aiml.get('ml_bear_prob')}%)")
            elif not is_buy and ml_dir == "LONG" and float(aiml.get("ml_bull_prob") or 50.0) >= 62.0:
                threats.append(f"5m AI/ML flipped LONG ({aiml.get('ml_bull_prob')}%)")

            if is_buy and int(scores.get("smc_agent", 0)) < 0 and int(scores.get("pattern_agent", 0)) < 0:
                threats.append("SMC & Chart Pattern bearish reversal")
            elif not is_buy and int(scores.get("smc_agent", 0)) > 0 and int(scores.get("pattern_agent", 0)) > 0:
                threats.append("SMC & Chart Pattern bullish reversal")

        pnl_inr = round(((ltp - buy_px) if is_buy else (buy_px - ltp)) * qty, 2)
        pnl_pct = round(((ltp - buy_px) / max(0.05, buy_px) * 100.0) * (1 if is_buy else -1), 2)
        t1_hit = (ltp >= t1) if is_buy else (ltp <= t1)
        is_bad = bool(urgent_reason) or bool(threats) or (pnl_pct <= -0.75)
        verdict = "BAD POSITION" if is_bad else "GOOD POSITION"
        if is_bad:
            reason = " · ".join(threats) if threats else f"Adverse drawdown ({pnl_pct:+.2f}%)"
        elif t1_hit:
            reason = f"Target 1 reached (+{abs(pnl_pct):.2f}%) — trail stop / book"
        else:
            reason = "Structure & risk intact" if pnl_pct >= 0 else "Above Stop Loss · structure holding"

        return {
            "is_buy": is_buy,
            "direction": "LONG" if is_buy else "SHORT",
            "buy_px": buy_px,
            "sl": sl,
            "t1": t1,
            "qty": qty,
            "pnl_inr": pnl_inr,
            "pnl_pct": pnl_pct,
            "threats": threats,
            "urgent_reason": urgent_reason,
            "sl_hit": sl_hit,
            "t1_hit": t1_hit,
            "is_bad": is_bad,
            "verdict": verdict,
            "reason": reason,
        }

    def _live_ltp_for_position(self, sym: str, ex: str = "NSE", cached_bundle: Optional[Dict[str, Any]] = None) -> float:
        ltp = 0.0
        try:
            if hasattr(self.market_adapter, "get_realtime_poll_quote"):
                q = self.market_adapter.get_realtime_poll_quote(sym, exchange=ex, ttl_sec=4.0)
            else:
                q = self.market_adapter.get_quote(sym, exchange=ex)
            ltp = float((q or {}).get("ltp") or 0.0)
            if ltp > 0:
                with self.lock:
                    self.latest_quotes[sym] = q
        except Exception:
            pass
        if ltp <= 0:
            with self.lock:
                q_cached = dict(self.latest_quotes.get(sym) or {})
            ind = (cached_bundle or {}).get("indicators") or {}
            ltp = float(q_cached.get("ltp") or ind.get("ltp") or 0.0)
        return ltp

    def send_user_position_5s_pulse(
        self,
        now_ist: Optional[datetime.datetime] = None,
        allow_closed_market: bool = False,
        today_only: bool = True,
    ) -> List[str]:
        """Send live 5-second GOOD/BAD position verdict to Telegram for active user-reported trades."""
        enabled_str = str(self.storage.get_setting("telegram_pos_pulse_enabled", "true") or "true").strip().lower()
        if enabled_str != "true":
            return []
        if time.time() < float(getattr(self, "_pos_pulse_cooldown_until", 0.0)):
            return []
        positions = self.storage.get_active_user_positions()
        if today_only:
            today_ist = datetime.datetime.now(IST).strftime("%Y-%m-%d")
            positions = [p for p in positions if str(p.get("opened_ist") or "").startswith(today_ist)]
        if not positions:
            return []

        dt = now_ist or datetime.datetime.now(IST)
        if not allow_closed_market:
            cal_ex = self.market_calendar.evaluate_exchange("NSE", now=dt)
            if not cal_ex.get("is_open"):
                return []

        recent_news = self.storage.get_recent_news(limit=25)
        ts_lbl = dt.strftime("%H:%M:%S IST")
        sent_msgs: List[str] = []

        for pos in positions:
            sym = str(pos["symbol"]).upper()
            ex = str(pos.get("exchange") or "NSE").upper()
            with self.lock:
                bundle = self.analysis_cache.get(sym)
            if (not bundle or (time.time() - float(bundle.get("_cached_ts", 0))) > 25.0) and hasattr(self, "analyze_symbol"):
                try:
                    bundle = self.analyze_symbol(sym, timeframe="5m", exchange=ex, enforce_time_rules=False, set_active=False, prefer_cache=True)
                except Exception:
                    pass
            ltp = self._live_ltp_for_position(sym, ex=ex, cached_bundle=bundle)
            if ltp <= 0:
                continue

            ev = self._collect_position_threats(pos, ltp, bundle=bundle, now_ist=dt, recent_news=recent_news)
            icon = "🚨" if ev["is_bad"] else "✅"
            state_lbl = "EXIT RISK" if ev["is_bad"] else ("BOOK / TRAIL" if ev["t1_hit"] else "HOLD")
            close_cmd = f"Covered {sym}" if not ev["is_buy"] else f"Sold {sym}"
            msg = "\n".join([
                f"{icon} {ev['verdict']} — {sym} ({ev['direction']})",
                f"• Status: {state_lbl} ({ev['reason']})",
                f"• Live Price: ₹{ltp:.2f} ({ev['pnl_pct']:+.2f}% | ₹{ev['pnl_inr']:+,.2f})",
                f"• Entry: ₹{ev['buy_px']:.2f} | SL: ₹{ev['sl']:.2f} | T1: ₹{ev['t1']:.2f}",
                f"• Time: {ts_lbl}",
                f"• Action: Reply '{close_cmd}' when closed (or 'Stop pulse')",
            ])
            outcomes = self.alerts.broadcast(
                msg,
                symbol=f"{sym}_PULSE",
                channels=["TELEGRAM"],
                title=f"{ev['verdict']}: {sym}",
                priority="urgent" if ev["is_bad"] else "default",
                category="USER_POSITION_PULSE",
                allow_duplicate=True,
            )
            if any("429" in str((o or {}).get("note") or "") for o in (outcomes or [])):
                self._pos_pulse_cooldown_until = time.time() + 15.0
            sent_msgs.append(msg)
        return sent_msgs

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
        now_ts = time.time()
        alerts_sent: List[str] = []
        recent_news = self.storage.get_recent_news(limit=30)

        for pos in positions:
            sym = pos["symbol"]
            pos_id = pos["id"]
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

            ev = self._collect_position_threats(pos, ltp, bundle=bundle, now_ist=dt, recent_news=recent_news)
            is_buy = ev["is_buy"]
            buy_px = ev["buy_px"]
            sl = ev["sl"]
            t1 = ev["t1"]
            threats = ev["threats"]
            urgent_reason = ev["urgent_reason"]
            pnl_pct = ev["pnl_pct"]

            urgent_threats = [t for t in threats if not t.startswith("Near Stop Loss")]
            should_sell_asap = bool(urgent_reason) or len(urgent_threats) >= 2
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
            if ev["t1_hit"] and "T1_HIT" not in evts:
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
        # Never block interactive chat on scanner/news refresh (root cause of
        # "signal is aborted without reason"): background loops own refresh;
        # chat answers from latest state and labels its age.

        st = self.get_dashboard_state()
        try:
            fc_latest = self.prediction_service.repo.get_latest_forecast_run(self.active_symbol)
            if fc_latest:
                st["latest_forecast"] = {
                    "forecast_id": fc_latest.get("forecast_id"),
                    "symbol": fc_latest.get("symbol"),
                    "timeframe": fc_latest.get("timeframe"),
                    "model_version": fc_latest.get("model_version"),
                    "status": fc_latest.get("forecast_status"),
                    "regime": fc_latest.get("regime"),
                    "prob_bullish": fc_latest.get("prob_bullish"),
                    "prob_bearish": fc_latest.get("prob_bearish"),
                    "prob_sideways": fc_latest.get("prob_sideways"),
                    "evidence": (fc_latest.get("evidence") or {}).get("ai_generated_interpretation"),
                }
        except Exception:
            pass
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
                "DHANVIX AI BOT Ready.\n"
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

        if low in ("stop pulse", "pause pulse", "mute pulse", "/stop_pulse", "stop live"):
            self.storage.set_setting("telegram_pos_pulse_enabled", "false")
            return "⏸️ 5s GOOD/BAD position pulse paused (urgent SL/Target alerts remain active). Reply 'Resume pulse' to restart."

        if low in ("start pulse", "resume pulse", "/start_pulse", "resume live"):
            self.storage.set_setting("telegram_pos_pulse_enabled", "true")
            return "▶️ 5s live GOOD/BAD position pulse resumed."

        # Short-entry intent (must be checked before Exit/Sold so "sold <SYM> short" / "sold fresh <SYM>" opens a SHORT)
        is_short_entry = bool(
            re.search(
                r"\b(?:i(?:'?ve|\s+have)?\s+shorted|shorted|sold\s+fresh|entered\s+(?:a\s+)?short|sold\s+\S+\s+short|short\s+trade|bearish\s+position|/short)\b",
                low,
            )
        ) and not re.search(r"\b(?:should|can|could|shall|which|what|if|when|good\s+to)\b", low)

        # Explicit exit vs bare "sold <SYM>" ambiguity handling
        is_explicit_exit = (not is_short_entry) and bool(
            re.search(r"\b(?:i(?:'?ve|\s+have)?\s+covered|covered|bought\s+back|exited|closed|squared\s+off|/cover|/exit)\b", low)
        )
        is_bare_sold = (not is_short_entry) and (not is_explicit_exit) and bool(
            re.search(r"\b(?:i(?:'?ve|\s+have)?\s+sold|sold|/sold)\b", low)
        )
        if (is_explicit_exit or is_bare_sold) and not re.search(r"\b(?:should|can|if|when|why)\b", low):
            if "all" in re.findall(r"[a-z]+", low):
                closed = self.storage.close_user_position(None)
                return f"Monitoring stopped for: {', '.join(closed)}." if closed else "No active monitored holdings right now."
            sym = self._extract_symbol_from_text(raw)
            active = self.storage.get_active_user_positions()
            active_syms = {str(p.get("symbol") or "").upper() for p in active}
            if not sym and len(active) == 1:
                sym = active[0]["symbol"]
            if sym and is_bare_sold and sym.upper() not in active_syms:
                return (
                    f"Clarification needed for {sym}:\n"
                    f"• {sym} is not in your active monitored holdings.\n"
                    f"• Reply 'I shorted {sym}' to monitor a new SHORT position.\n"
                    f"• Reply 'Exited {sym}' if you closed an external holding."
                )
            if sym:
                closed = self.storage.close_user_position(sym)
                if closed:
                    return f"Exited & stopped live monitoring for {sym}."
                return f"{sym} was not in your active monitored holdings."
            return "Please specify which stock you exited (example: 'Sold TATASTEEL', 'Covered TATASTEEL', or 'Sold all')."

        # Bought / Shorted / Holding Intent (never hijack "should i buy / which stock to buy")
        is_bought = is_short_entry or (
            bool(
                re.search(
                    r"\b(?:i(?:'?ve|\s+have)?\s+bought|bought|buyed|purchased|entered\s+(?:a\s+)?(?:long|trade|position)|holding(?:\s+a)?\s+(?:long|bullish|bearish)?|took\s+(?:a\s+)?(?:trade|buy|long|short|position)|/bought)\b",
                    low,
                )
            )
            and not re.search(r"\b(?:should|can|could|shall|which|what|if|when|good\s+to)\b", low)
        )
        if is_bought:
            reg = self.register_user_position_from_text(raw)
            if not reg.get("ok"):
                return reg.get("error", "Could not start position tracking.")
            self.storage.set_setting("telegram_pos_pulse_enabled", "true")
            p = reg["position"]
            dir_lbl = p.get("direction") or ("SHORT" if p["side"] == "SELL" else "LONG")
            exit_action = "COVER / EXIT SHORT ASAP" if dir_lbl == "SHORT" else "SELL ASAP"
            close_hint = f"Reply 'Covered {p['symbol']}' when you exit." if dir_lbl == "SHORT" else f"Reply 'Sold {p['symbol']}' when you exit."
            with self.lock:
                b_init = self.analysis_cache.get(p["symbol"])
            ltp_init = float((self.latest_quotes.get(p["symbol"]) or {}).get("ltp") or p["buy_price"])
            ev_init = self._collect_position_threats(p, ltp_init, bundle=b_init)
            pulse_sec = max(2, int(getattr(settings.alerts, "USER_POSITION_PULSE_SECONDS", 5) or 5))
            lines = [
                f"📡 DHANVIX — LIVE MONITORING ACTIVE",
                f"• Stock: {p['symbol']}",
                f"• Direction: {dir_lbl}",
                f"• Verdict: {'🚨 BAD POSITION' if ev_init['is_bad'] else '✅ GOOD POSITION'} ({ev_init['reason']})",
                f"• Live Pulse: Sending GOOD/BAD update every {pulse_sec}s while market is open",
                f"• Entry Price: ₹{p['buy_price']:.2f}",
                f"• Target 1: ₹{p['target_1']:.2f}",
                f"• Target 2: ₹{p['target_2']:.2f}",
                f"• Stop Loss: ₹{p['stop_loss']:.2f}",
                f"• Exit Rule: {exit_action} alert if structure breaks (or 15:10 IST)",
                f"• {close_hint} (or 'Stop pulse')",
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
                return "\n".join([
                    "📋 NO ACTIVE HOLDINGS UNDER WATCH",
                    "• Reply 'I bought <STOCK>' (LONG) or 'I shorted <STOCK>' (SHORT) to activate live monitoring.",
                ])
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

    def scan_ema_20_200_crossovers(
        self,
        symbols: Optional[List[str]] = None,
        timeframes: tuple = ("15m", "1h", "1d"),
        notify_telegram: bool = True,
    ) -> Dict[str, Any]:
        """Scan eligible stocks for confirmed EMA 20/200 crossovers and alert Telegram once per event."""
        from agents.ma_phase_agent import detect_ema_20_200_crossover, format_ema_crossover_telegram

        pool = list(symbols or [])
        if not pool:
            with self.lock:
                pool = [str(s.get("symbol")) for s in self.scanner_stocks[:20] if s.get("symbol")]
            if not pool:
                pool = [self.active_symbol or "RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN"]

        new_events: List[Dict[str, Any]] = []
        for sym in pool[:20]:
            for tf in timeframes:
                period = "1y" if tf == "1d" else ("60d" if tf == "1h" else "30d")
                try:
                    res = self.market_adapter.get_historical_data_with_meta(sym, interval=tf, period=period, exchange="NSE")
                    df = res.get("df")
                    freshness = str((res.get("quality") or {}).get("freshness") or "CONFIRMED")
                    ev = detect_ema_20_200_crossover(sym, df, timeframe=tf, freshness=freshness)
                    if ev and self.storage.record_ema_crossover_event(ev):
                        new_events.append(ev)
                        if notify_telegram:
                            self.alerts.broadcast(
                                format_ema_crossover_telegram(ev),
                                symbol=ev["symbol"],
                                channels=["TELEGRAM"],
                                title=f"EMA 20/200 {ev['event_type']} {ev['symbol']}",
                                category="EMA_CROSSOVER",
                                dedup_key=ev["event_id"],
                            )
                except Exception:
                    continue
        return {"ok": True, "scanned": len(pool[:20]), "new_events": new_events}

    def get_dashboard_state(self) -> Dict[str, Any]:
        with self.lock:
            analysis = self.latest_analysis
            scanner = list(self.scanner_stocks)
            scanner_updated = self.scanner_updated_ist
            scanner_err = self.scanner_error
            scanner_stats = dict(self.scanner_stats)
            instrument_cov = dict(self.instrument_coverage)
            quotes_snapshot = dict(self.latest_quotes)
            agent_status_list = list(self.agent_status.values())
            adapters_health = {k: dict(v) for k, v in self.adapters_health.items()}
            trending_picks = list(self.trending_picks)
        rejected_top_symbols = self.get_rejected_top_symbols()
        rejected_set = set(rejected_top_symbols)
        if not trending_picks and scanner:
            trending_picks = self._build_trending_picks_snapshot(max_picks=12)
        elif trending_picks:
            cap_prof = self.get_user_capital_profile()
            cap_val = float(cap_prof["capital_inr"])
            max_risk_pct = min(2.0, max(0.1, float(settings.trading.MAX_RISK_PER_TRADE_PCT)))
            risk_budget_val = round(cap_val * (max_risk_pct / 100.0), 2)
            filtered_synced: List[Dict[str, Any]] = []
            for p in trending_picks:
                sym = str(p.get("symbol") or "").upper()
                ex = str(p.get("exchange") or "NSE").upper()
                if self._normalize_clean_symbol(sym, ex) in rejected_set:
                    continue
                q = quotes_snapshot.get(f"{ex}:{sym}") or quotes_snapshot.get(sym) or {}
                live_px = float(q.get("ltp") or 0.0)
                if live_px > 0:
                    p = self._sync_pick_with_live_price(
                        p,
                        live_ltp=live_px,
                        cap_val=cap_val,
                        max_risk_pct=max_risk_pct,
                        risk_budget_val=risk_budget_val,
                        quote_ts=q.get("retrieval_timestamp") or q.get("source_timestamp"),
                        pct_change=q.get("pct_change"),
                    )
                filtered_synced.append(p)
            trending_picks = filtered_synced

        # Enrich watchlist with real-time 09:15 IST gap validity check
        wl = self.storage.get_latest_watchlist()
        if wl.get("items"):
            wl["items"] = self.planner_agent.verify_gap_validity(wl["items"], quotes_by_symbol=quotes_snapshot)

        daily_risk = self._compute_real_daily_risk()
        market_status = self.market_calendar.get_market_status(
            daily_locked=bool(daily_risk.get("daily_locked", False)),
            latest_data_ist=scanner_updated,
        )
        daily_picks = self.get_daily_affordable_picks(
            capital_inr=daily_risk["capital_inr"],
            max_price=settings.trading.MAX_AFFORDABLE_PICK_PRICE,
            leverage_x=daily_risk["leverage_x"],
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

        # Separate worker telemetry; API uptime does not imply PyTorch/model readiness.
        rl_models = self.storage.get_rl_models(limit=1)
        latest_rl_model = rl_models[0] if rl_models else None
        active_rl_model = self.storage.get_active_rl_model()
        heartbeat = (self.storage.get_heartbeats() or {}).get("rl_worker") or None
        rl_worker_meta = (heartbeat or {}).get("meta") or {}
        heartbeat_age = None
        if heartbeat:
            heartbeat_age = max(0, int(time.time() - float(heartbeat.get("last_heartbeat_epoch") or 0.0)))
        heartbeat_fresh = bool(
            heartbeat and heartbeat_age is not None
            and heartbeat_age <= settings.worker.STALE_HEARTBEAT_SECONDS
            and str(heartbeat.get("status") or "").upper() not in ("FAILED", "STOPPED")
        )
        heartbeat_state = str((heartbeat or {}).get("status") or "").upper()
        if not heartbeat:
            rl_worker_status = "NOT_DEPLOYED"
        elif heartbeat_state == "DEGRADED" and heartbeat_fresh:
            rl_worker_status = "DEGRADED"
        elif heartbeat_fresh:
            rl_worker_status = "OPERATIONAL"
        else:
            rl_worker_status = "STALE" if heartbeat_state != "FAILED" else "FAILED"

        # Artifact is available if confirmed either by live worker heartbeat OR durable DB artifact store.
        artifact_in_db = bool(
            active_rl_model and RLArtifactStore(self.storage).get_rl_model_artifact(str(active_rl_model.get("model_version") or ""))
        )
        active_model_artifact_exists = bool(
            active_rl_model and ((heartbeat_fresh and rl_worker_meta.get("active_model_available")) or artifact_in_db)
        )

        if active_rl_model and active_model_artifact_exists:
            rl_model_status = "ACTIVE"
            rl_model_version = str(active_rl_model.get("model_version") or "")
        elif active_rl_model and heartbeat_fresh:
            rl_model_status = "ARTIFACT_MISSING"
            rl_model_version = str(active_rl_model.get("model_version") or "")
        elif active_rl_model:
            rl_model_status = "REGISTERED - WORKER UNVERIFIED"
            rl_model_version = str(active_rl_model.get("model_version") or "")
        elif latest_rl_model:
            rl_model_status = str(latest_rl_model.get("status") or "CANDIDATE").upper()
            rl_model_version = str(latest_rl_model.get("model_version") or "")
        else:
            rl_model_status, rl_model_version = "NOT_TRAINED", ""

        if active_rl_model and active_model_artifact_exists:
            rl_validation_status = "APPROVED"
        elif active_rl_model:
            rl_validation_status = "APPROVED"
        elif latest_rl_model and bool(latest_rl_model.get("gate_passed")):
            rl_validation_status = "PASSED - AWAITING APPROVAL"
        elif latest_rl_model and str(latest_rl_model.get("status") or "").upper() == "REJECTED":
            rl_validation_status = "REJECTED"
        elif latest_rl_model:
            rl_validation_status = "NOT PASSED"
        else:
            rl_validation_status = "NOT VALIDATED"

        recent_rl_decisions = self.storage.get_rl_experiences(limit=15, mode="SHADOW")
        last_shadow_ts = recent_rl_decisions[0].get("timestamp_ist") if recent_rl_decisions else None
        last_inference_ist = rl_worker_meta.get("last_inference_ist") or None
        if rl_worker_status != "OPERATIONAL":
            rl_shadow_status = "WORKER " + rl_worker_status
        elif not active_rl_model:
            rl_shadow_status = "WAITING FOR APPROVED MODEL"
        elif not active_model_artifact_exists:
            rl_shadow_status = "MODEL ARTIFACT MISSING"
        elif last_inference_ist:
            rl_shadow_status = "ACTIVE"
        else:
            rl_shadow_status = "IDLE - NO INFERENCE YET"

        rl_dashboard_health = {
            "torch_available": bool(rl_worker_meta.get("torch_available")) if heartbeat_fresh else False,
            "torch_status": (
                "AVAILABLE ON RL WORKER" if heartbeat_fresh and rl_worker_meta.get("torch_available")
                else "MISSING ON RL WORKER" if heartbeat_fresh else "WORKER NOT CONNECTED"
            ),
            "api_torch_available": bool(self.rl_shadow.runtime_status.get("torch_available")),
            "rl_worker_status": rl_worker_status,
            "rl_worker_heartbeat_ist": (heartbeat or {}).get("last_heartbeat_ist"),
            "rl_worker_heartbeat_age_seconds": heartbeat_age,
            "rl_worker_error": (heartbeat or {}).get("last_error") or None,
            "model_available": bool(active_model_artifact_exists),
            "model_status": rl_model_status,
            "active_model_version": rl_model_version if active_rl_model else None,
            "active_model_artifact_exists": active_model_artifact_exists,
            "latest_model_version": rl_model_version or None,
            "last_training_ist": (latest_rl_model or {}).get("created_ist"),
            "validation_status": rl_validation_status,
            "validation_gate_passed": bool((latest_rl_model or {}).get("gate_passed")),
            "shadow_status": rl_shadow_status,
            "last_inference_ist": last_inference_ist,
            "processed_inference_jobs": int(rl_worker_meta.get("processed_count") or 0),
            "last_shadow_decision_ist": last_shadow_ts,
            "recent_shadow_decision_count": len(recent_rl_decisions),
            "training_jobs": self.storage.get_rl_training_jobs(limit=8),
            "artifact_backed_in_db": artifact_in_db,
            "inference_mode": "SHADOW ONLY - NO ORDERS",
            "model_auto_promotion": False,
        }

        decision = (analysis or {}).get("decision", {})
        return {
            "mode": settings.trading.TRADING_MODE,
            "live_orders_enabled": settings.trading.ALLOW_LIVE_ORDERS,
            "simulated_paper": False,
            "segment": "NSE CASH SEGMENT ONLY (NO F&O)",
            "decision_support_only": True,
            "updated_ist": now_ist_str(),
            "data_freshness": market_status.get("data_freshness"),
            "market_status": market_status,
            "universe": CASH_UNIVERSE,
            "active_symbol": self.active_symbol,
            "active_timeframe": self.active_timeframe,
            "analysis": analysis,
            "scanner": {
                "stocks": scanner,
                "upcoming": [s for s in scanner if s.get("is_upcoming") or (s["vol_surge"] >= 1.15 and s["upside_pct"] >= 1.0)][:9],
                "updated_ist": scanner_updated,
                "error": scanner_err,
                "scan_stats": scanner_stats,
                "coverage": instrument_cov,
            },
            "topology_3d": topology_3d,
            "trending_picks": trending_picks,
            "rejected_top_symbols": rejected_top_symbols,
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
            "risk_banner": self._compute_risk_banner(daily_risk, decision, market_status=market_status),
            "agent_status": agent_status_list,
            "agents_directory": agents_directory,
            "adapters_health": adapters_health,
            "agent_logs": self.storage.get_agent_logs(limit=60),
            "alerts": self.storage.get_alerts(limit=25),
            "rl_research": {
                "runtime": self.rl_shadow.runtime_status,
                "health": rl_dashboard_health,
                "active_model": active_rl_model,
                "latest_model": latest_rl_model,
                "recent_shadow_decisions": recent_rl_decisions,
            },
            "validation": self.get_validation_state(),
            "strategy_catalogue": get_strategy_catalogue_summary(scoreboard),
            "system_health": build_system_health(self.storage, orchestrator=self, alerts=self.alerts),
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
                "role": f"08:30 & 15:30 IST Top-5 Setup Ranker (R:R >= 1:{settings.trading.MIN_PLANNER_RR:g}) & 09:15 Opening Gap Verifier",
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
                "role": f"Capital & Rule Enforcer with Veto Power ({min(2.0, max(0.1, float(settings.trading.MAX_RISK_PER_TRADE_PCT))):g}% risk, {settings.trading.MAX_TRADES_PER_DAY}/day cap, anti-chase, time guard, <=10% charges)",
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

    # ═══════════════ WORK 07: LIVE SHADOW & PAPER VALIDATION ORCHESTRATION ═══════════════
    def get_validation_state(self) -> Dict[str, Any]:
        return {
            "live_shadow": {
                "recent_signals": self.storage.get_shadow_signals(limit=35),
                "scoreboard": self.shadow_validator.compute_shadow_scoreboard(limit=500),
            },
            "paper_trading": {
                "account": self.paper_engine.get_account_summary(),
                "active_positions": self.storage.get_paper_positions(
                    limit=30, statuses=["PENDING", "OPEN", "PARTIALLY_CLOSED"],
                ),
                "recent_positions": self.storage.get_paper_positions(limit=40),
                "recent_events": self.storage.get_paper_position_events(limit=40),
                "scoreboard": self.paper_engine.compute_paper_scoreboard(limit=500),
            },
            "actual_positions_count": len(self.storage.get_active_user_positions()),
            "strict_isolation": "ACTUAL user_positions remain completely isolated from LIVE_SHADOW and PAPER_ACCOUNT simulations.",
        }

    def handle_telegram_inbound_event(
        self,
        *,
        text: str,
        chat_id: str,
        update_id: Optional[str] = None,
        sender_name: str = "",
    ) -> Dict[str, Any]:
        return handle_authorized_telegram_message(
            text=text,
            chat_id=chat_id,
            storage=self.storage,
            orchestrator=self,
            update_id=update_id,
            sender_name=sender_name,
        )

    def get_rl_governance_payload(self) -> Dict[str, Any]:
        from core.adaptive_calibration import check_performance_deterioration_alerts, get_cached_or_compute_calibration

        models = self.storage.get_rl_models(limit=30)
        active = self.storage.get_active_rl_model()
        jobs = self.storage.get_rl_training_jobs(limit=25)
        finalized = self.storage.get_rl_experiences(limit=500, status="FINALIZED")
        paper_fin = sum(1 for x in finalized if str(x.get("mode") or "").upper() == "PAPER")
        shadow_fin = sum(1 for x in finalized if str(x.get("mode") or "").upper() == "SHADOW")
        last_completed = next((j for j in jobs if str(j.get("status") or "").upper() == "COMPLETED"), None)
        cal_prof = get_cached_or_compute_calibration(self.storage)
        det_alerts = check_performance_deterioration_alerts(self.storage)

        active_tm = (active or {}).get("test_metrics") or {}
        try:
            from core.rl.intelligence import build_what_dhanvix_learned_today, compute_strategy_regime_matrix

            intel_today = build_what_dhanvix_learned_today(self.storage)
            strat_reg_matrix = compute_strategy_regime_matrix(self.storage, limit=1500)
        except Exception:
            intel_today = {}
            strat_reg_matrix = {}
        recent_mistakes = self.storage.list_trade_mistake_analyses(limit=20)
        comparisons = []
        for m in models:
            if active and m.get("model_version") == active.get("model_version"):
                continue
            tm = m.get("test_metrics") or {}
            comparisons.append({
                "model_version": m.get("model_version"),
                "status": m.get("status"),
                "gate_passed": bool(m.get("gate_passed")),
                "test_win_rate_pct": tm.get("win_rate_pct"),
                "test_profit_factor": tm.get("profit_factor"),
                "test_expectancy_r": tm.get("expectancy_r"),
                "test_net_return_pct": tm.get("net_return_pct"),
                "test_max_drawdown_pct": tm.get("max_drawdown_pct"),
                "vs_approved": {
                    "approved_version": (active or {}).get("model_version"),
                    "win_rate_delta": round(float(tm.get("win_rate_pct") or 0.0) - float(active_tm.get("win_rate_pct") or 0.0), 2) if active else None,
                    "expectancy_r_delta": round(float(tm.get("expectancy_r") or 0.0) - float(active_tm.get("expectancy_r") or 0.0), 4) if active else None,
                    "profit_factor_delta": round(float(tm.get("profit_factor") or 0.0) - float(active_tm.get("profit_factor") or 0.0), 2) if active else None,
                    "net_return_delta_pct": round(float(tm.get("net_return_pct") or 0.0) - float(active_tm.get("net_return_pct") or 0.0), 2) if active else None,
                },
            })

        return {
            "active_model": active,
            "models": models,
            "training_jobs": jobs,
            "last_successful_training_ist": (last_completed or {}).get("finished_ist") or (last_completed or {}).get("started_ist"),
            "candidate_vs_approved": comparisons,
            "regime_performance": cal_prof.get("regimes") or {},
            "deterioration_alerts": det_alerts,
            "worker_health": self.storage.get_heartbeats(),
            "data_health": {
                "scanner_updated_ist": self.scanner_updated_ist or None,
                "scanner_symbols_count": len(self.scanner_stocks),
            },
            "data_quality": self.storage.get_rl_data_quality_summary(),
            "oos_evaluations": self.storage.get_oos_evaluations(limit=15),
            "promotion_thresholds": {
                "min_trainable_experiences": settings.worker.RL_MIN_EXPERIENCES_FOR_TRAIN,
                "min_oos_trades": settings.worker.RL_MIN_OOS_TRADES,
                "cost_multiplier": settings.worker.RL_PROMOTION_COST_MULT,
                "strategy_auto_disable_enabled": settings.backtest.STRATEGY_AUTO_DISABLE_ENABLED,
                "min_statistical_sample": settings.backtest.MIN_STATISTICAL_SAMPLE,
            },
            "experience_stats": {
                "total_finalized": len(finalized),
                "paper_finalized": paper_fin,
                "shadow_finalized": shadow_fin,
                "min_for_scheduled_train": settings.worker.RL_MIN_EXPERIENCES_FOR_TRAIN,
                "awaiting_outcomes": int(((intel_today.get("counts") or {}).get("awaiting_outcomes")) or 0),
                "today_newly_learned": int(((intel_today.get("counts") or {}).get("today_newly_learned")) or 0),
            },
            "what_dhanvix_learned_today": intel_today,
            "strategy_regime_matrix": strat_reg_matrix,
            "recent_mistakes": recent_mistakes,
            "auto_promotion": False,
        }

    def get_opportunities_payload(self, limit: int = 30) -> Dict[str, Any]:
        """Rank live multi-exchange (NSE & BSE) opportunities from real cached analyses, shadows, and scanner signals."""
        market_status = self.market_calendar.get_market_status(latest_data_ist=self.scanner_updated_ist)
        items: List[Dict[str, Any]] = []
        seen_keys = set()

        # 1. Include fresh analysis cache items with multi-agent consensus
        with self.lock:
            cached_bundles = list(self.analysis_cache.items())
            scanner_rows = list(self.scanner_stocks)

        for key, bundle in cached_bundles:
            if not isinstance(bundle, dict) or bundle.get("error"):
                continue
            sym = str(bundle.get("symbol") or key.split(":")[-1]).upper()
            ex = str(bundle.get("exchange") or ("BSE" if key.startswith("BSE:") else "NSE")).upper()
            dec = bundle.get("decision") or {}
            ind = bundle.get("indicators") or {}
            direction = str(dec.get("direction") or dec.get("trade_decision") or "NO_TRADE").upper()
            if direction not in ("LONG", "SHORT"):
                continue
            ma = bundle.get("multi_agent") or build_multi_agent_consensus(
                symbol=sym,
                exchange=ex,
                direction=direction,
                indicators=ind,
                factor_votes=dec.get("factor_votes") or {},
                risk_assessment={"approved": bool(dec.get("risk_approved")), "veto_reasons": dec.get("risk_vetoes") or []},
                rl_output=bundle.get("rl_shadow") or {},
                strategy_setup={"strategy": dec.get("strategy"), "risk_reward": dec.get("rr"), "market_regime": dec.get("market_regime")},
                calibrated_probability=dec.get("calibrated_probability"),
            )
            dk = f"{ex}:{sym}:{direction}"
            seen_keys.add(dk)
            items.append({
                "symbol": sym,
                "exchange": ex,
                "direction": direction,
                "strategy": dec.get("strategy") or "CONFLUENCE_CORE",
                "ltp": round(float(ind.get("ltp") or dec.get("entry") or 0.0), 2),
                "entry_price": round(float(dec.get("entry") or ind.get("ltp") or 0.0), 2),
                "stop_loss": round(float(dec.get("sl") or 0.0), 2),
                "target_1": round(float(dec.get("t1") or 0.0), 2),
                "target_2": round(float(dec.get("t2") or dec.get("t1") or 0.0), 2),
                "risk_reward": float(dec.get("rr") or 0.0),
                "confidence": dec.get("calibrated_probability") if dec.get("calibrated_probability") is not None else bundle.get("confidence"),
                "agreeing_factors": int(dec.get("agreeing_factors") or 0),
                "market_regime": dec.get("market_regime") or "UNVERIFIED",
                "risk_approved": bool(dec.get("risk_approved")),
                "signal_active": bool(dec.get("signal_active")),
                "rl_recommendation": ma.get("rl_recommendation"),
                "supporting_agents": ma.get("supporting_agents") or [],
                "disagreeing_agents": ma.get("disagreeing_agents") or [],
                "rejection_reason": ma.get("rejection_reason") or "",
                "agent_reports": ma.get("agent_reports") or [],
                "updated_ist": bundle.get("updated_ist") or "",
                "source": "MULTI_AGENT_ANALYSIS",
            })

        # 2. Include recent actionable shadow signals (NSE & BSE)
        for sh in self.storage.get_shadow_signals(limit=40):
            dec_dir = str(sh.get("decision") or "NO_TRADE").upper()
            if dec_dir not in ("LONG", "SHORT"):
                continue
            sym = str(sh.get("symbol") or "").upper()
            ex = str(sh.get("exchange") or "NSE").upper()
            dk = f"{ex}:{sym}:{dec_dir}"
            if dk in seen_keys:
                continue
            seen_keys.add(dk)
            obs = sh.get("observation") or {}
            entry_p = float(sh.get("entry_trigger") or 0.0)
            sl_p = float(sh.get("stop_loss") or 0.0)
            t1_p = float(sh.get("target_1") or 0.0)
            risk_u = max(0.05, abs(entry_p - sl_p))
            rr_val = round(abs(t1_p - entry_p) / risk_u, 2) if entry_p and t1_p else 0.0
            items.append({
                "symbol": sym,
                "exchange": ex,
                "direction": dec_dir,
                "strategy": sh.get("strategy_id") or "CORE",
                "ltp": entry_p,
                "entry_price": round(entry_p, 2),
                "stop_loss": round(sl_p, 2),
                "target_1": round(t1_p, 2),
                "target_2": round(float(sh.get("target_2") or t1_p), 2),
                "risk_reward": rr_val,
                "confidence": None,
                "agreeing_factors": 0,
                "market_regime": sh.get("market_regime") or "UNVERIFIED",
                "risk_approved": sh.get("validation_status") in ("ELIGIBLE", "PENDING", "OPEN"),
                "signal_active": sh.get("evaluation_status") == "PENDING",
                "rl_recommendation": {
                    "model_version": sh.get("rl_model_version"),
                    "selected_action": dec_dir,
                    "explanation": sh.get("decision_explanation") or "",
                },
                "supporting_agents": ["technical_strategy_agent", "risk_management_agent"],
                "disagreeing_agents": [],
                "rejection_reason": "" if sh.get("validation_status") == "ELIGIBLE" else str(sh.get("validation_status") or ""),
                "updated_ist": sh.get("created_ist") or "",
                "source": "SHADOW_VALIDATION",
                "data_freshness": sh.get("data_freshness") or "",
            })

        # 3. Rank with empirical accuracy calibration + risk approval + RL agreement + R:R
        from core.adaptive_calibration import get_cached_or_compute_calibration

        cal_prof = get_cached_or_compute_calibration(self.storage)
        sym_cal = cal_prof.get("symbols") or {}
        strat_cal = cal_prof.get("strategies") or {}
        for item in items:
            sk = f"{item['exchange']}:{item['symbol']}"
            s_cal = sym_cal.get(sk) or {}
            st_cal = strat_cal.get(str(item.get("strategy") or "").upper()) or {}
            item["empirical_edge_delta"] = float(s_cal.get("rank_score_delta") or 0.0)
            item["strategy_calibrated_wr"] = st_cal.get("calibrated_win_rate_pct")
            item["strategy_profit_factor"] = st_cal.get("profit_factor")

        items.sort(
            key=lambda x: (
                1 if x.get("risk_approved") else 0,
                1 if x.get("signal_active") else 0,
                round(
                    int(x.get("agreeing_factors") or 0) * 10.0
                    + float(x.get("risk_reward") or 0.0) * 5.0
                    + float(x.get("empirical_edge_delta") or 0.0)
                    + (float(x.get("confidence") or 50.0) - 50.0) * 0.25,
                    3,
                ),
            ),
            reverse=True,
        )
        return {
            "market_status": market_status,
            "opportunities": items[:max(1, int(limit))],
            "total_ranked": len(items),
            "scanner_count": len(scanner_rows),
            "nse_count": sum(1 for x in items if x["exchange"] == "NSE"),
            "bse_count": sum(1 for x in items if x["exchange"] == "BSE"),
            "calibration_samples": cal_prof.get("total_samples", 0),
            "simulated_paper_only": True,
        }

    def get_paper_dashboard_payload(
        self,
        *,
        strategy: Optional[str] = None,
        symbol: Optional[str] = None,
        exchange: Optional[str] = None,
        outcome: Optional[str] = None,
        limit: int = 300,
    ) -> Dict[str, Any]:
        """Compute complete, database-backed paper trading telemetry, analytics, and chart series."""
        scoreboard = self.paper_engine.compute_paper_scoreboard(limit=max(200, limit))
        all_rows = self.storage.get_paper_positions(limit=limit, account_id="default_paper")
        filtered = []
        for r in all_rows:
            if strategy and str(r.get("strategy_id") or "").upper() != strategy.upper():
                continue
            if symbol and str(r.get("symbol") or "").upper() != symbol.upper():
                continue
            if exchange and str(r.get("exchange") or "NSE").upper() != exchange.upper():
                continue
            if outcome:
                net = float(r.get("net_pnl_inr") or 0.0)
                st_u = str(r.get("status") or "").upper()
                if outcome.upper() == "WIN" and not (st_u == "CLOSED" and net > 0):
                    continue
                if outcome.upper() == "LOSS" and not (st_u == "CLOSED" and net <= 0):
                    continue
                if outcome.upper() in ("OPEN", "PENDING", "CLOSED", "REJECTED") and st_u != outcome.upper():
                    continue
            filtered.append(r)

        closed = [r for r in filtered if str(r.get("status") or "").upper() == "CLOSED"]
        open_pos = [r for r in filtered if str(r.get("status") or "").upper() in ("PENDING", "OPEN", "PARTIALLY_CLOSED")]

        wins = [r for r in closed if float(r.get("net_pnl_inr") or 0.0) > 0.0]
        losses = [r for r in closed if float(r.get("net_pnl_inr") or 0.0) <= 0.0]
        avg_win = round(sum(float(r.get("net_pnl_inr") or 0.0) for r in wins) / len(wins), 2) if wins else 0.0
        avg_loss = round(sum(float(r.get("net_pnl_inr") or 0.0) for r in losses) / len(losses), 2) if losses else 0.0
        raw_win_rate = round(len(wins) / len(closed) * 100.0, 2) if closed else 0.0

        # Analytics breakdowns for the 10 dashboard visualizations (strictly computed from DB rows)
        exit_dist: Dict[str, int] = {}
        side_perf: Dict[str, Dict[str, Any]] = {"LONG": {"trades": 0, "net_pnl_inr": 0.0, "wins": 0}, "SHORT": {"trades": 0, "net_pnl_inr": 0.0, "wins": 0}}
        variant_perf: Dict[str, Dict[str, Any]] = {}
        hourly_perf: Dict[str, Dict[str, Any]] = {}
        for r in closed:
            er = str(r.get("exit_reason") or "CLOSED")
            exit_dist[er] = exit_dist.get(er, 0) + 1
            d_u = "SHORT" if str(r.get("direction") or "").upper() == "SHORT" else "LONG"
            net_v = float(r.get("net_pnl_inr") or 0.0)
            side_perf[d_u]["trades"] += 1
            side_perf[d_u]["net_pnl_inr"] = round(side_perf[d_u]["net_pnl_inr"] + net_v, 2)
            if net_v > 0:
                side_perf[d_u]["wins"] += 1

            ev = str(r.get("exit_variant") or "DEFAULT")
            vp = variant_perf.setdefault(ev, {"trades": 0, "net_pnl_inr": 0.0, "wins": 0})
            vp["trades"] += 1
            vp["net_pnl_inr"] = round(vp["net_pnl_inr"] + net_v, 2)
            if net_v > 0:
                vp["wins"] += 1

            ts = str(r.get("filled_ist") or r.get("opened_ist") or "")
            hr = ts[11:13] if len(ts) >= 13 and ts[10] in ("T", " ") else "09"
            hp = hourly_perf.setdefault(f"{hr}:00", {"trades": 0, "net_pnl_inr": 0.0, "wins": 0})
            hp["trades"] += 1
            hp["net_pnl_inr"] = round(hp["net_pnl_inr"] + net_v, 2)
            if net_v > 0:
                hp["wins"] += 1

        eq_curve = scoreboard.get("equity_curve") or []
        acct = scoreboard.get("account") or {}
        overall = scoreboard.get("overall") or {}
        return {
            "simulated": True,
            "allow_live_orders": settings.trading.ALLOW_LIVE_ORDERS,
            "account": acct,
            "kpis": {
                **overall,
                "open_positions_count": len(open_pos),
                "winning_trades": len(wins),
                "losing_trades": len(losses),
                "raw_win_rate_pct": raw_win_rate,
                "avg_win_inr": avg_win,
                "avg_loss_inr": avg_loss,
                "cash_available_inr": acct.get("cash_available_inr", 0.0),
                "equity_inr": acct.get("equity_inr", 0.0),
                "unrealized_pnl_inr": acct.get("unrealized_pnl_inr", 0.0),
                "daily_realized_pnl_inr": acct.get("daily_realized_pnl_inr", 0.0),
                "trades_today": acct.get("trades_today", 0),
                "daily_loss_locked": bool(acct.get("daily_loss_locked")),
                "cooldown_active": bool(acct.get("cooldown_active")),
            },
            "open_positions": open_pos,
            "trade_history": filtered,
            "closed_trades": closed,
            "equity_curve": eq_curve,
            "charts": {
                "equity_curve": eq_curve,
                "drawdown_curve": [{"t": p.get("timestamp_ist"), "dd_pct": float(p.get("drawdown_pct") or 0.0)} for p in eq_curve],
                "daily_pnl": sorted(
                    [
                        {
                            "date": k,
                            "net_pnl_inr": round(sum(float(x.get("net_pnl_inr") or 0.0) for x in closed if str(x.get("closed_ist") or "").startswith(k)), 2),
                        }
                        for k in {str(x.get("closed_ist") or "")[:10] for x in closed if x.get("closed_ist")}
                    ],
                    key=lambda item: item["date"],
                ),
                "by_strategy": scoreboard.get("by_strategy") or {},
                "by_rl_model": scoreboard.get("by_rl_model_version") or {},
                "by_symbol": scoreboard.get("by_symbol") or {},
                "by_exchange": scoreboard.get("by_exchange") or {},
                "exit_reasons": exit_dist,
                "long_vs_short": side_perf,
                "by_exit_variant": variant_perf,
                "hourly_performance": dict(sorted(hourly_perf.items())),
                "by_regime": scoreboard.get("by_market_regime") or {},
                "rl_vs_baseline": self.storage.get_rl_training_jobs(limit=5),
            },
        }

    def _prefetch_historical_with_meta(
        self,
        pairs: List[tuple[str, str]],
        interval: str = "5m",
        period: str = "5d",
    ) -> Dict[tuple[str, str], Dict[str, Any]]:
        """Prefetch multi-symbol OHLCV boundedly in parallel so validation jobs finish well inside worker timeouts."""
        unique = list(dict.fromkeys((str(ex or "NSE").upper(), str(sym or "").upper()) for ex, sym in pairs if sym))
        out: Dict[tuple[str, str], Dict[str, Any]] = {}
        if len(unique) <= 2:
            return out

        def _fetch(ex_sym: tuple[str, str]):
            ex_n, s_n = ex_sym
            return ex_sym, self.market_adapter.get_historical_data_with_meta(
                s_n, interval=interval, period=period, exchange=ex_n,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(unique))) as pool:
            futs = [pool.submit(_fetch, item) for item in unique]
            for fut in futs:
                try:
                    k, res = fut.result(timeout=20.0)
                    out[k] = res
                except Exception:
                    pass
        return out

    def run_live_validation_cycle(
        self,
        symbols: Optional[List[str]] = None,
        exchange: str = "NSE",
        timeframe: str = "5m",
        enforce_time_rules: bool = True,
    ) -> Dict[str, Any]:
        """Run one cloud-compatible live shadow & paper-trading evaluation cycle across NSE & BSE cash equities."""
        exchange_targets: Dict[str, List[str]] = {}
        if symbols:
            exchange_targets[str(exchange or "NSE").upper()] = [str(s).upper() for s in symbols if s]
        else:
            wl = self.storage.get_latest_watchlist().get("items") or []
            nse_cap = max(4, settings.worker.VALIDATION_MAX_SYMBOLS)
            nse_pool = [self.active_symbol] + [str(w.get("symbol")) for w in wl if w.get("symbol") and str(w.get("exchange", "NSE")).upper() == "NSE"]
            with self.lock:
                nse_pool.extend([str(s.get("symbol")) for s in self.scanner_stocks[:10] if s.get("symbol")])
            def _sym_str(item: Any) -> str:
                raw = item.get("symbol") if isinstance(item, dict) else item
                return str(raw or "").strip().upper()

            nse_pool.extend(list(CASH_UNIVERSE[:nse_cap]))
            exchange_targets["NSE"] = list(dict.fromkeys([sym for s in nse_pool if (sym := _sym_str(s))]))[:nse_cap]

            bse_cap = max(0, settings.worker.VALIDATION_BSE_MAX_SYMBOLS)
            if bse_cap > 0 and str(exchange or "NSE").upper() == "NSE":
                bse_pool = [str(w.get("symbol")) for w in wl if w.get("symbol") and str(w.get("exchange", "")).upper() == "BSE"]
                try:
                    from core.instruments import build_instrument_registry
                    reg = getattr(self, "instrument_registry", None) or build_instrument_registry()
                    self.instrument_registry = reg
                    bse_insts = reg.list_instruments(exchange="BSE", eligible_only=True)
                    bse_pool.extend([inst.symbol for inst in bse_insts[:bse_cap]])
                except Exception:
                    pass
                bse_targets = list(dict.fromkeys([s.upper() for s in bse_pool if s]))[:bse_cap]
                if bse_targets:
                    exchange_targets["BSE"] = bse_targets

        signals_recorded = 0
        paper_submitted = 0
        transitions = 0
        checked_all: List[str] = []

        all_targets = [
            (ex_name, sym)
            for ex_name, target_syms in exchange_targets.items()
            for sym in target_syms
        ]
        prefetched_meta = self._prefetch_historical_with_meta(all_targets, interval=timeframe, period="5d")

        for ex_name, target_syms in exchange_targets.items():
            cal = self.market_calendar.evaluate_exchange(ex_name)
            cal_open = bool(cal.get("is_open"))
            idx_df = None
            try:
                idx_sym = "^BSESN" if ex_name == "BSE" else "^NSEI"
                idx_res = self.market_adapter.get_historical_data(idx_sym, interval=timeframe, period="5d")
                if idx_res is not None and not idx_res.empty:
                    idx_df = idx_res
            except Exception:
                pass

            for sym in target_syms:
                checked_all.append(f"{ex_name}:{sym}")
                df_res = prefetched_meta.get((ex_name, sym)) or self.market_adapter.get_historical_data_with_meta(
                    sym, interval=timeframe, period="5d", exchange=ex_name,
                )
                chart_df = df_res.get("df")
                prov = df_res.get("provider", "yfinance")
                now_cycle_dt = datetime.datetime.now(IST)
                p_acct = self.paper_engine.get_account_summary(now_dt=now_cycle_dt)
                active_cnt, _ = self.paper_engine._active_exposure_inr()

                eval_pairs: List[tuple[str, Optional[pd.DataFrame]]] = [(timeframe, chart_df)]
                if (
                    bool(getattr(settings.trading, "PAPER_MULTI_TIMEFRAME", False))
                    and timeframe == "5m"
                    and symbols is None
                    and chart_df is not None
                    and len(chart_df) >= 90
                ):
                    try:
                        df_15m = (
                            chart_df.resample("15min", label="left", closed="left")
                            .agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
                            .dropna(subset=["Open", "High", "Low", "Close"])
                        )
                        if len(df_15m) >= 30:
                            eval_pairs.append(("15m", df_15m))
                    except Exception:
                        pass

                for eval_tf, eval_df in eval_pairs:
                    out = self.shadow_validator.evaluate_and_record_signal(
                        df=eval_df,
                        symbol=sym,
                        exchange=ex_name,
                        timeframe=eval_tf,
                        provider=prov,
                        now_dt=now_cycle_dt,
                        is_market_open=cal_open,
                        news_items=self.storage.get_recent_news(limit=25),
                        index_df=idx_df,
                        capital_inr=p_acct["equity_inr"],
                        daily_pnl_inr=p_acct["daily_realized_pnl_inr"],
                        trades_today=p_acct["trades_today"],
                        consecutive_losses=p_acct["consecutive_losses"],
                        open_positions=active_cnt,
                        enforce_time_rules=enforce_time_rules,
                    )
                    if out.get("signal_id") and not out.get("duplicate_skipped"):
                        signals_recorded += 1
                        if out.get("decision") in ("LONG", "SHORT"):
                            sel = out["selected_setup"]
                            p_sub = self.paper_engine.submit_simulated_entry(
                                {**sel, "source_agent": "shadow_validation", "signal_source": "SHADOW"},
                                signal_id=out["signal_id"],
                                rl_model_version=out.get("rl_model_version", "NONE_UNAPPROVED"),
                                observation_dict=(out.get("canonical_observation") or sel.get("rl_observation") or None),
                                now_dt=now_cycle_dt,
                                is_market_open=cal_open,
                                enforce_time_rules=enforce_time_rules,
                            )
                            if p_sub.get("accepted"):
                                paper_submitted += 1
                                active_cnt += 1
                                self.alerts.broadcast(
                                    format_finalized_trade_alert({
                                        **sel,
                                        "symbol": sym,
                                        "exchange": ex_name,
                                        "direction": out["decision"],
                                        "strategy_id": out.get("strategy_id"),
                                        "explanation": out.get("explanation"),
                                    }),
                                    symbol=sym,
                                    channels=["TELEGRAM"],
                                    title=f"DHANVIX Signal {ex_name}:{sym}",
                                    category="FINALIZED_SIGNAL",
                                    dedup_key=f"tg_val_{ex_name}_{sym}_{out['signal_id']}",
                                )
                            break
                if chart_df is not None and not chart_df.empty:
                    step = self.paper_engine.process_market_bars(sym, chart_df, exchange=ex_name)
                    transitions += len(step.get("transitions") or [])
                    for note_evt in step.get("notifications") or []:
                        self.alerts.broadcast(
                            note_evt["message"],
                            symbol=note_evt.get("symbol", sym),
                            title=note_evt.get("title", "DHANVIX Paper Trade"),
                            category=note_evt.get("category", "PAPER_EVENT"),
                            priority=note_evt.get("priority", "default"),
                            dedup_key=note_evt.get("dedup_key"),
                        )

        user_pos_eval = evaluate_user_positions(self.storage, self)
        return {
            "symbols_checked": checked_all if len(exchange_targets) > 1 else exchange_targets.get(exchange, checked_all),
            "signals_recorded": signals_recorded,
            "paper_submitted": paper_submitted,
            "paper_transitions": transitions,
            "user_positions_checked": user_pos_eval.get("checked", 0),
        }

    def monitor_validation_positions(self, timeframe: str = "5m") -> Dict[str, Any]:
        """Reconcile all pending shadow signals & active paper positions without touching user_positions."""
        pending_sh = self.storage.get_shadow_signals(limit=200, evaluation_status="PENDING")
        active_pp = self.storage.get_paper_positions(
            limit=200, statuses=["PENDING", "OPEN", "PARTIALLY_CLOSED"],
        )
        pairs = {
            (r["symbol"], r.get("exchange", "NSE"))
            for r in (pending_sh + active_pp)
            if r.get("symbol")
        }
        sh_closed = 0
        pp_transitions = 0
        sorted_pairs = sorted(pairs)
        prefetched_mon = self._prefetch_historical_with_meta(
            [(ex, sym) for sym, ex in sorted_pairs],
            interval=timeframe,
            period="5d",
        )
        for sym, ex in sorted_pairs:
            df_res = prefetched_mon.get((str(ex or "NSE").upper(), str(sym or "").upper())) or self.market_adapter.get_historical_data_with_meta(
                sym, interval=timeframe, period="5d", exchange=ex,
            )
            chart_df = df_res.get("df")
            if chart_df is None or chart_df.empty:
                continue
            sh_res = self.shadow_validator.reconcile_shadow_signals(sym, chart_df, exchange=ex)
            sh_closed += len(sh_res)
            pp_res = self.paper_engine.process_market_bars(sym, chart_df, exchange=ex)
            pp_transitions += len(pp_res.get("transitions") or [])
            for note_evt in pp_res.get("notifications") or []:
                self.alerts.broadcast(
                    note_evt["message"],
                    symbol=note_evt.get("symbol", sym),
                    title=note_evt.get("title", "DHANVIX Paper Trade"),
                    category=note_evt.get("category", "PAPER_EVENT"),
                    priority=note_evt.get("priority", "default"),
                    dedup_key=note_evt.get("dedup_key"),
                )
        user_eval = evaluate_user_positions(self.storage, self)
        return {
            "pairs_checked": len(pairs),
            "shadow_resolved": sh_closed,
            "paper_transitions": pp_transitions,
            "user_positions_checked": user_eval.get("checked", 0),
        }
