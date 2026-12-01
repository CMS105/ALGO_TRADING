"""
web_server.py — NSE Intraday Quant Pair Ladder Web Cockpit Server
Serves the 3D WebGL Neural Shell UI + streams live engine telemetry over SSE.

Run:
    python web_server.py
Then open:
    http://localhost:8765
"""

import os
import sys
import json
import time
import math
import queue
import random
import threading
import datetime
import mimetypes
import uuid
from typing import Optional
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)
sys.path.insert(0, BASE_DIR)

from loguru import logger
logger.remove()
logger.add(os.path.join(LOG_DIR, "web_server.log"), rotation="1 day", level="INFO",
           format="{time:HH:mm:ss} | {level} | {message}")
logger.add(sys.stderr, level="WARNING",
           format="{time:HH:mm:ss} | {level} | {message}")

import config as cfg
from data.market_feed import SimulatedFeed, Candle, BookLevel, OrderBook
from data.nse_live_scanner import (
    scan_nse_intraday_universe,
    fetch_single_nse_stock,
    fetch_live_indian_news,
)
from strategy.indicators import IndicatorEngine
from strategy.pair_ladder import PairLadderEngine, BayesianResidualManager
from execution.order_manager import SimulatedOrderManager
from risk.manager import RiskManager


INDEX_SPECS = {
    "NIFTY":     {"base_spot": 24520.0, "lot_size": 25, "strike_step": 50,  "cap": 50.0},
    "BANKNIFTY": {"base_spot": 52180.0, "lot_size": 15, "strike_step": 100, "cap": 110.0},
    "SENSEX":    {"base_spot": 80450.0, "lot_size": 20, "strike_step": 100, "cap": 140.0},
    "FINNIFTY":  {"base_spot": 23640.0, "lot_size": 40, "strike_step": 50,  "cap": 45.0},
}


class QuantWebEngine:
    """
    Background quantitative engine that runs SimulatedFeed, IndicatorEngine,
    PairLadderEngine, BayesianResidualManager, and RiskManager continuously
    and broadcasts full telemetry snapshots to connected SSE clients.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.clients: list[queue.Queue] = []
        self.running = True
        self.paused = False

        self.active_index = "NIFTY"
        self.lot_size = INDEX_SPECS["NIFTY"]["lot_size"]
        self.max_pair_cap = INDEX_SPECS["NIFTY"]["cap"]
        self.shrinkage_k = cfg.strategy.SHRINKAGE_K

        # Real NSE stock scanner, live RSS news, & equity intraday order desk
        self.scanner_stocks: list[dict] = []
        self.live_news: list[dict] = []
        self.scanner_updated_ist: str = "Syncing..."
        self.equity_positions: list[dict] = []
        self.equity_orders: list[dict] = []

        self._init_engine_state()

    def _init_engine_state(self):
        spec = INDEX_SPECS[self.active_index]
        self.lot_size = spec["lot_size"]
        self.max_pair_cap = spec["cap"]

        self.feed = SimulatedFeed()
        self.feed.BASE_NIFTY = spec["base_spot"]
        self.feed.nifty_spot = spec["base_spot"]
        self.feed.prev_close = spec["base_spot"]

        self.indicators_eng = IndicatorEngine(
            ema_fast=cfg.strategy.EMA_FAST,
            ema_slow=cfg.strategy.EMA_SLOW,
            st_period=cfg.strategy.SUPERTREND_PERIOD,
            st_mult=cfg.strategy.SUPERTREND_MULT,
            rsi_period=cfg.strategy.RSI_PERIOD,
            atr_period=cfg.strategy.ATR_PERIOD,
            orb_minutes=cfg.strategy.ORB_MINUTES,
            vol_mult=cfg.strategy.VOLUME_MULT,
        )
        self.pair_engine = PairLadderEngine(
            lot_size=self.lot_size,
            max_pair_cap=self.max_pair_cap,
            min_locked_profit=cfg.strategy.MIN_LOCKED_PROFIT,
            charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
        )
        self.bayes = BayesianResidualManager(
            k=self.shrinkage_k,
            base_trend_prob=cfg.strategy.BASE_TREND_PROB,
        )
        self.oms = SimulatedOrderManager(lot_size=self.lot_size)
        self.risk_mgr = RiskManager(
            max_loss=cfg.risk.MAX_DAILY_LOSS,
            max_profit=cfg.risk.MAX_DAILY_PROFIT_TARGET * 10,
            max_positions=cfg.risk.MAX_OPEN_POSITIONS,
            capital=cfg.risk.CAPITAL,
        )

        # Give realistic initial intraday PnL & trades so cockpit starts alive
        self.risk_mgr.state.daily_pnl = 14820.50
        self.risk_mgr.state.total_trades_today = 18
        self.risk_mgr.state.wins = 13
        self.risk_mgr.state.losses = 5

        self.tick_num = 0
        self.candle_buf: list[Candle] = []
        self.open_leg_side: str | None = None
        self.open_leg_lots: int = 0
        self.open_leg_price: float = 0.0
        self.open_leg_strike: int = round(spec["base_spot"] / spec["strike_step"]) * spec["strike_step"]
        self.open_leg_tick: int = 0

        self.current_pair = None
        self.current_decision = None
        self.last_indicators = None

        self.edge_history: list[dict] = []
        self.late_entry_history: list[dict] = []
        self.liquidity_history: list[dict] = []
        self.fill_sizes: list[float] = [6250.0, 4850.0, 8120.0, 5400.0, 7300.0]
        self.second_leg_lags: list[float] = [4.2, 6.8, 5.1, 7.4, 3.9]

        self.live_trades: list[dict] = []
        self.decision_trace: list[dict] = []
        self.ticker_items: list[str] = []

        # 6x16 fill heatmap across Indian contracts
        short_idx = "BNF" if self.active_index == "BANKNIFTY" else self.active_index
        self.heatmap_rows = [
            f"{short_idx} CE",
            f"{short_idx} PE",
            "NIFTY 0DTE" if self.active_index != "NIFTY" else "BNF CE",
            "SENSEX 0DTE" if self.active_index != "SENSEX" else "BNF PE",
            "FINNIFTY",
            "MIDCPNIFTY",
        ]
        self.fill_heatmap = [
            [round(random.uniform(0.05, 0.95) if random.random() > 0.32 else 0.0, 2) for _ in range(16)]
            for _ in range(6)
        ]

        self.trending_wins = 7
        self.sampled_sessions = 10
        self.pulse_event = {"id": 0, "type": "NONE"}

        # Pre-warm 32 candles and run 8 warm ticks so charts are immediately populated
        for i in range(32):
            snap = self.feed.get_snapshot_sync()
            self._append_candle(snap, offset_mins=32 - i)
            self.edge_history.append({
                "edge": round(random.uniform(2.1, 5.8), 2),
                "fast": round(random.uniform(-1.8, 3.4), 2),
                "slow": round(random.uniform(-1.2, 2.2), 2),
            })
            self.late_entry_history.append({
                "pair": round(self.max_pair_cap * random.uniform(0.84, 0.98), 2),
                "cap": self.max_pair_cap,
                "vwap_gap": round(random.uniform(-1.5, 2.5), 2),
            })
            self.liquidity_history.append({
                "ce_depth": random.randint(180, 480),
                "pe_depth": random.randint(180, 480),
            })

        # Seed a realistic initial Pair Ladder + Bayesian cycle
        self._seed_initial_activity()
        self.latest_payload = self._build_payload(self.feed.get_snapshot_sync())

    def _append_candle(self, snap, offset_mins: int = 0):
        ts = snap.timestamp - datetime.timedelta(minutes=offset_mins)
        self.candle_buf.append(Candle(
            timestamp=ts,
            open=snap.nifty_spot * (1 - random.uniform(0, 0.0003)),
            high=snap.nifty_spot * (1 + random.uniform(0, 0.0005)),
            low=snap.nifty_spot * (1 - random.uniform(0, 0.0005)),
            close=snap.nifty_spot,
            volume=random.randint(120_000, 480_000),
        ))
        if len(self.candle_buf) > 200:
            self.candle_buf.pop(0)

    def _add_trace(self, tag: str, msg: str, color: str = "cyan"):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.decision_trace.insert(0, {"ts": ts, "tag": tag, "msg": msg, "color": color})
        if len(self.decision_trace) > 28:
            self.decision_trace.pop()

    def _add_trade(self, pill: str, contract: str, qty_lots: int, price: float,
                   amount: float, detail: str, tone: str = "green"):
        trade_id = f"#{random.randint(10200, 99800)}"
        self.live_trades.insert(0, {
            "id": trade_id,
            "pill": pill,
            "contract": contract,
            "lots": qty_lots,
            "price": round(price, 2),
            "amount": round(amount, 2),
            "detail": detail,
            "tone": tone,
            "ts": datetime.datetime.now().strftime("%H:%M:%S"),
        })
        if len(self.live_trades) > 10:
            self.live_trades.pop()

    def _add_ticker(self, text: str):
        self.ticker_items.insert(0, text)
        if len(self.ticker_items) > 12:
            self.ticker_items.pop()

    def _seed_initial_activity(self):
        snap = self.feed.get_snapshot_sync()
        self.last_indicators = self.indicators_eng.compute(self.candle_buf)
        base_ce = round(self.max_pair_cap * 0.46, 2)
        pe1 = round(self.max_pair_cap * 0.41, 2)
        pe2 = round(self.max_pair_cap * 0.45, 2)
        pe3 = round(self.max_pair_cap * 0.56, 2)

        opp_book = OrderBook(
            symbol=f"{self.active_index} PE",
            timestamp=snap.timestamp,
            bids=[BookLevel(pe1 - 0.5, 4 * self.lot_size)],
            asks=[
                BookLevel(pe1, 4 * self.lot_size),
                BookLevel(pe2, 4 * self.lot_size),
                BookLevel(pe3, 10 * self.lot_size),
            ],
        )
        self.current_pair = self.pair_engine.sweep_ladder(base_ce, 10, opp_book)
        self.open_leg_side = "CE"
        self.open_leg_lots = self.current_pair.residual_lots
        self.open_leg_price = base_ce

        ce_bid = round(base_ce * 0.94, 2)
        self.current_decision = self.bayes.evaluate(
            residual_lots=self.open_leg_lots,
            entry_premium=base_ce,
            current_bid=ce_bid,
            trending_sessions=self.trending_wins,
            total_sessions=self.sampled_sessions,
            lot_size=self.lot_size,
            charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
        )

        strike = self.open_leg_strike
        self._add_trade("BUY CE", f"{self.active_index} 0DTE · {strike} CE", 10, base_ce,
                        10 * self.lot_size * base_ce, "LEG 1 ENTRY · ORB+VWAP", "green")
        self._add_trade("PAIR LOCK", f"{self.active_index} 0DTE · {strike} PE", 8,
                        self.current_pair.avg_pe_price, 8 * self.lot_size * self.current_pair.avg_pe_price,
                        f"PAIR ₹{self.current_pair.avg_pair_cost:.2f} · +₹{self.current_pair.total_locked_profit:,.0f}", "amber")
        self._add_trade("HOLD RESID", f"{self.active_index} 0DTE · {strike} CE", self.open_leg_lots,
                        ce_bid, self.open_leg_lots * self.lot_size * ce_bid,
                        f"BAYES EV ₹{self.current_decision.expected_value:.2f}", "cyan")
        self._add_trade("SETTLED", f"{self.active_index} 0DTE · {strike - 50} PE", 6, 19.40, 2910.0,
                        "MATCHED 6L · +₹1,140.00", "green")

        self._add_trace("orb", f"30m range break check · ATR {self.last_indicators.atr:.1f}", "cyan")
        self._add_trace("fill", f"BUY 10L {self.active_index} {strike} CE @ ₹{base_ce:.2f} [IOC]", "green")
        self._add_trace("pair", f"swept 8L PE across 2 rungs · avg ₹{self.current_pair.avg_pair_cost:.2f}", "amber")
        self._add_trace("skip", f"rung 3 PE @ ₹{pe3:.2f} -> pair ₹{base_ce+pe3:.2f} > cap SKIP", "red")
        self._add_trace("shrink", f"p=({self.trending_wins}+{self.shrinkage_k:.0f}*.35)/({self.sampled_sessions}+{self.shrinkage_k:.0f})={self.current_decision.shrunk_probability*100:.1f}%", "violet")
        self._add_trace("hold", f"EV ₹{self.current_decision.expected_value:.2f} > bid ₹{ce_bid:.2f} -> HOLD", "green")

        self._add_ticker(f"8L PAIRED @ ₹{self.current_pair.avg_pair_cost:.2f} · +₹{self.current_pair.total_locked_profit:,.0f} LOCKED")
        self._add_ticker(f"RUNG 3 SKIPPED AT ₹{base_ce+pe3:.2f} (> CAP ₹{self.max_pair_cap:.0f})")
        self._add_ticker(f"2L RESIDUAL HELD · SHRINKAGE {self.current_decision.shrunk_probability*100:.1f}%")

    def trigger_force_cycle(self):
        with self.lock:
            self.open_leg_side = None
            self.open_leg_lots = 0
            self._run_ladder_cycle(self.feed.get_snapshot_sync(), force=True)

    def switch_index(self, index_name: str):
        if index_name not in INDEX_SPECS:
            return
        with self.lock:
            self.active_index = index_name
            self._init_engine_state()
            self._add_trace("feed", f"switched active market -> {index_name} (lot {self.lot_size})", "cyan")

    def update_params(self, max_pair_cap: float | None = None, shrinkage_k: float | None = None):
        with self.lock:
            if max_pair_cap is not None and 15.0 <= max_pair_cap <= 300.0:
                self.max_pair_cap = float(max_pair_cap)
                self.pair_engine.max_pair_cap = self.max_pair_cap
                self._add_trace("pair", f"cap updated -> ₹{self.max_pair_cap:.2f}", "amber")
            if shrinkage_k is not None and 1.0 <= shrinkage_k <= 60.0:
                self.shrinkage_k = float(shrinkage_k)
                self.bayes.k = self.shrinkage_k
                self._add_trace("shrink", f"bayesian k updated -> {self.shrinkage_k:.0f}", "violet")

    def _run_ladder_cycle(self, snap, force: bool = False):
        """Executes Leg 1 -> Multi-rung Pair Ladder -> Bayesian Residual logic."""
        spec = INDEX_SPECS[self.active_index]
        self.open_leg_strike = round(snap.nifty_spot / spec["strike_step"]) * spec["strike_step"]

        # Open Leg 1
        if self.open_leg_lots == 0 and (force or (self.last_indicators and self.last_indicators.signal != 0) or random.random() < 0.24):
            side = "CE" if (force or (self.last_indicators and self.last_indicators.signal >= 0)) else "PE"
            raw_ask = snap.orderbooks[side].best_ask or (self.max_pair_cap * 0.45)
            # Scale simulated option price reasonably to cap for realistic fills
            entry_price = round(min(raw_ask, self.max_pair_cap * random.uniform(0.41, 0.48)), 2)
            lots = random.choice([6, 8, 10, 12])
            fill = self.oms.place_ioc_limit(f"{self.active_index} {self.open_leg_strike} {side}", "BUY", lots, entry_price)

            self.open_leg_side = side
            self.open_leg_lots = lots
            self.open_leg_price = fill.price
            self.open_leg_tick = self.tick_num
            self.risk_mgr.state.total_trades_today += 1
            self.risk_mgr.state.open_positions = 1
            self.fill_sizes.append(lots * self.lot_size * fill.price)
            if len(self.fill_sizes) > 40:
                self.fill_sizes.pop(0)

            self.pulse_event = {"id": self.pulse_event["id"] + 1, "type": f"BUY_{side}"}
            self._add_trade(f"BUY {side}", f"{self.active_index} 0DTE · {self.open_leg_strike} {side}",
                            lots, fill.price, lots * self.lot_size * fill.price, "LEG 1 · IOC FILL",
                            "green" if side == "CE" else "red")
            self._add_trace("fill", f"BUY {lots}L {self.active_index} {self.open_leg_strike} {side} @ ₹{fill.price:.2f}", "green")
            self._add_ticker(f"{lots}L {self.active_index} {side} FILLED @ ₹{fill.price:.2f}")
            return

        # Sweep Leg 2 (after 1-3 ticks of temporal drift)
        if self.open_leg_lots > 0 and (self.tick_num - self.open_leg_tick) >= 2:
            opp_side = "PE" if self.open_leg_side == "CE" else "CE"
            r1 = round(self.max_pair_cap - self.open_leg_price - random.uniform(4.0, 6.8), 2)
            r2 = round(self.max_pair_cap - self.open_leg_price - random.uniform(1.8, 3.8), 2)
            r3 = round(self.max_pair_cap - self.open_leg_price + random.uniform(2.2, 5.5), 2)
            l1 = max(2, self.open_leg_lots // 2 - random.randint(0, 1))
            l2 = max(1, self.open_leg_lots - l1 - random.randint(1, 3))

            opp_book = OrderBook(
                symbol=f"{self.active_index} {opp_side}",
                timestamp=snap.timestamp,
                bids=[BookLevel(max(1.0, r1 - 0.5), 4 * self.lot_size)],
                asks=[
                    BookLevel(max(1.0, r1), l1 * self.lot_size),
                    BookLevel(max(1.0, r2), l2 * self.lot_size),
                    BookLevel(max(1.0, r3), 8 * self.lot_size),
                ],
            )
            result = self.pair_engine.sweep_ladder(self.open_leg_price, self.open_leg_lots, opp_book)

            if result.matched_lots > 0:
                self.current_pair = result
                self.risk_mgr.record_pair_lock(result.matched_lots, result.total_locked_profit)
                self.second_leg_lags.append(round(random.uniform(2.1, 8.9), 1))
                if len(self.second_leg_lags) > 30:
                    self.second_leg_lags.pop(0)

                opp_avg = result.avg_pe_price
                self.pulse_event = {"id": self.pulse_event["id"] + 1, "type": "PAIR_LOCK"}
                self._add_trade("PAIR LOCK", f"{self.active_index} 0DTE · {self.open_leg_strike} {opp_side}",
                                result.matched_lots, opp_avg, result.matched_lots * self.lot_size * opp_avg,
                                f"AVG ₹{result.avg_pair_cost:.2f} · +₹{result.total_locked_profit:,.0f}", "amber")
                self._add_trace("pair", f"matched {result.matched_lots}L {opp_side} · avg ₹{result.avg_pair_cost:.2f} (+₹{result.total_locked_profit:,.0f})", "amber")
                if result.rejected_levels > 0:
                    self._add_trace("skip", f"rung {result.levels_swept+1} @ ₹{r3:.2f} > cap ₹{self.max_pair_cap:.0f} SKIP", "red")
                self._add_ticker(f"{result.matched_lots}L PAIRED @ ₹{result.avg_pair_cost:.2f} · +₹{result.total_locked_profit:,.0f}")

                self.open_leg_lots = result.residual_lots

            # Evaluate Bayesian Residual
            if self.open_leg_lots > 0:
                self.trending_wins = random.randint(4, 8)
                cur_bid = round(self.open_leg_price * random.uniform(0.85, 1.18), 2)
                dec = self.bayes.evaluate(
                    residual_lots=self.open_leg_lots,
                    entry_premium=self.open_leg_price,
                    current_bid=cur_bid,
                    trending_sessions=self.trending_wins,
                    total_sessions=self.sampled_sessions,
                    lot_size=self.lot_size,
                    charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
                )
                self.current_decision = dec
                self._add_trace("shrink", f"p=({self.trending_wins}+{self.shrinkage_k:.0f}*.35)/({self.sampled_sessions}+{self.shrinkage_k:.0f})={dec.shrunk_probability*100:.1f}%", "violet")

                if dec.action == "DUMP":
                    pnl = round((cur_bid - self.open_leg_price) * self.open_leg_lots * self.lot_size, 2)
                    self.risk_mgr.state.daily_pnl += pnl
                    if pnl >= 0:
                        self.risk_mgr.state.wins += 1
                    else:
                        self.risk_mgr.state.losses += 1
                    self._add_trade("DUMP", f"{self.active_index} 0DTE · {self.open_leg_strike} {self.open_leg_side}",
                                    self.open_leg_lots, cur_bid, self.open_leg_lots * self.lot_size * cur_bid,
                                    f"FLATTENED · ₹{pnl:+,.0f}", "red")
                    self._add_trace("dump", f"flattened {self.open_leg_lots}L {self.open_leg_side} @ ₹{cur_bid:.2f} (₹{pnl:+,.0f})", "red")
                    self.open_leg_lots = 0
                    self.risk_mgr.state.open_positions = 0
                else:
                    # Settle held residual positively/negatively on next cycle
                    settled_pnl = round(self.open_leg_lots * self.lot_size * random.uniform(-6.0, 14.0), 2)
                    self.risk_mgr.state.daily_pnl += settled_pnl
                    if settled_pnl >= 0:
                        self.risk_mgr.state.wins += 1
                    else:
                        self.risk_mgr.state.losses += 1
                    self._add_trade("HOLD RESID", f"{self.active_index} 0DTE · {self.open_leg_strike} {self.open_leg_side}",
                                    self.open_leg_lots, cur_bid, self.open_leg_lots * self.lot_size * cur_bid,
                                    f"EV ₹{dec.expected_value:.2f} · SETTLED ₹{settled_pnl:+,.0f}", "cyan")
                    self._add_trace("hold", f"EV ₹{dec.expected_value:.2f} > bid ₹{cur_bid:.2f} -> SETTLED ₹{settled_pnl:+,.0f}", "green")
                    self.open_leg_lots = 0
                    self.risk_mgr.state.open_positions = 0
            else:
                self.risk_mgr.state.open_positions = 0

    def refresh_scanner_and_news(self):
        """Fetches live NSE intraday stocks & real Indian market RSS news outside the lock."""
        try:
            stocks = scan_nse_intraday_universe()
        except Exception as exc:
            logger.error(f"Scanner fetch error: {exc}")
            stocks = []
        try:
            news = fetch_live_indian_news(24)
        except Exception as exc:
            logger.error(f"News fetch error: {exc}")
            news = []

        with self.lock:
            if stocks:
                self.scanner_stocks = stocks
            if news:
                self.live_news = news
            self.scanner_updated_ist = datetime.datetime.now().strftime("%H:%M:%S IST")

    def _find_stock_ltp(self, symbol: str) -> Optional[float]:
        sym = symbol.upper().replace(".NS", "")
        for s in self.scanner_stocks:
            if s["symbol"] == sym:
                return float(s["ltp"])
        return None

    def place_equity_order(self, body: dict) -> dict:
        """Places a simulated intraday/delivery order on any NSE stock."""
        symbol = str(body.get("symbol", "SUZLON")).strip().upper().replace(".NS", "")
        side = str(body.get("side", "BUY")).strip().upper()
        product = str(body.get("product", "MIS")).strip().upper()
        order_type = str(body.get("order_type", "MARKET")).strip().upper()
        qty = max(1, int(body.get("qty", 100)))
        req_price = float(body.get("price") or 0.0)
        stop_loss = float(body.get("stop_loss") or 0.0)
        target = float(body.get("target") or 0.0)

        if side not in ("BUY", "SELL"):
            return {"ok": False, "error": "Invalid side"}
        if product not in ("MIS", "CNC"):
            product = "MIS"

        live_ltp = self._find_stock_ltp(symbol)
        if not live_ltp:
            fetched = fetch_single_nse_stock(symbol)
            if fetched:
                live_ltp = fetched["ltp"]
                with self.lock:
                    self.scanner_stocks.insert(0, fetched)
            else:
                live_ltp = req_price if req_price > 0 else 100.0

        fill_price = round(req_price if (order_type == "LIMIT" and req_price > 0) else live_ltp, 2)
        leverage = 5.0 if product == "MIS" else 1.0
        notional = round(qty * fill_price, 2)
        margin_req = round(notional / leverage, 2)

        with self.lock:
            used_margin = sum(p["margin_used"] for p in self.equity_positions)
            avail_margin = max(0.0, cfg.risk.CAPITAL - used_margin)
            if margin_req > avail_margin:
                return {
                    "ok": False,
                    "error": f"Insufficient margin: need ₹{margin_req:,.2f}, available ₹{avail_margin:,.2f}",
                }

            order_id = f"NSE-{uuid.uuid4().hex[:6].upper()}"
            if stop_loss <= 0:
                stop_loss = round(fill_price * (0.985 if side == "BUY" else 1.015), 2)
            if target <= 0:
                target = round(fill_price * (1.025 if side == "BUY" else 0.975), 2)

            pos = {
                "order_id": order_id,
                "symbol": symbol,
                "side": side,
                "product": product,
                "order_type": order_type,
                "qty": qty,
                "entry_price": fill_price,
                "ltp": fill_price,
                "stop_loss": stop_loss,
                "target": target,
                "margin_used": margin_req,
                "notional": notional,
                "mtm_pnl": 0.0,
                "pct_pnl": 0.0,
                "ts": datetime.datetime.now().strftime("%H:%M:%S"),
            }
            self.equity_positions.insert(0, pos)
            self.equity_orders.insert(0, {**pos, "status": "EXECUTED"})
            if len(self.equity_orders) > 30:
                self.equity_orders.pop()

            self.risk_mgr.state.total_trades_today += 1
            self.risk_mgr.state.open_positions = len(self.equity_positions) + (1 if self.open_leg_lots > 0 else 0)
            self.pulse_event = {"id": self.pulse_event["id"] + 1, "type": f"EQ_{side}"}
            tone = "green" if side == "BUY" else "red"
            self._add_trade(
                f"{side} EQ", f"{symbol} · {product}", qty, fill_price, notional,
                f"SL ₹{stop_loss:.2f} · TGT ₹{target:.2f}", tone
            )
            self._add_trace("fill", f"{side} {qty} {symbol} @ ₹{fill_price:.2f} [{product}/{order_type}]", tone)
            self._add_ticker(f"{side} {qty} {symbol} @ ₹{fill_price:.2f} ({product} · MARGIN ₹{margin_req:,.0f})")
            self.latest_payload = self._build_payload(self.feed.get_snapshot_sync())

        return {"ok": True, "order": pos, "state": self.latest_payload}

    def squareoff_position(self, order_id: Optional[str] = None) -> dict:
        """Exits one or all open equity intraday positions and books realized PnL."""
        with self.lock:
            to_close = (
                [p for p in self.equity_positions if p["order_id"] == order_id]
                if order_id
                else list(self.equity_positions)
            )
            if not to_close:
                return {"ok": False, "error": "No matching open position"}

            closed_pnl_total = 0.0
            for pos in to_close:
                pnl = pos["mtm_pnl"]
                # Deduct realistic NSE intraday charges (~0.05% turnover)
                charges = round(pos["notional"] * 0.0005, 2)
                net_pnl = round(pnl - charges, 2)
                closed_pnl_total += net_pnl

                self.risk_mgr.state.daily_pnl += net_pnl
                if net_pnl >= 0:
                    self.risk_mgr.state.wins += 1
                else:
                    self.risk_mgr.state.losses += 1

                self.equity_positions.remove(pos)
                self.equity_orders.insert(0, {
                    **pos,
                    "status": f"CLOSED ({'WIN' if net_pnl >= 0 else 'LOSS'})",
                    "mtm_pnl": net_pnl,
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                })
                tone = "green" if net_pnl >= 0 else "red"
                self._add_trade(
                    "SETTLED", f"{pos['symbol']} · EXIT", pos["qty"], pos["ltp"],
                    round(pos["qty"] * pos["ltp"], 2), f"NET ₹{net_pnl:+,.2f} (after fees)", tone
                )
                self._add_trace("close", f"CLOSED {pos['qty']} {pos['symbol']} @ ₹{pos['ltp']:.2f} | Net ₹{net_pnl:+,.2f}", tone)

            self.risk_mgr.state.open_positions = len(self.equity_positions) + (1 if self.open_leg_lots > 0 else 0)
            self.pulse_event = {"id": self.pulse_event["id"] + 1, "type": "EQ_EXIT"}
            self.latest_payload = self._build_payload(self.feed.get_snapshot_sync())

        return {"ok": True, "closed_pnl": round(closed_pnl_total, 2), "state": self.latest_payload}

    def _update_equity_positions_mtm(self):
        """Ticks MTM on open equity positions and checks auto SL/Target exits."""
        if not self.equity_positions:
            return
        to_auto_close = []
        for pos in self.equity_positions:
            base_ltp = self._find_stock_ltp(pos["symbol"]) or pos["ltp"]
            # Apply slight simulated tick jitter around live LTP so MTM ticks visibly in simulation
            drift = random.gauss(0, max(0.05, pos["ltp"] * 0.0012))
            new_ltp = round(max(0.05, pos["ltp"] * 0.65 + base_ltp * 0.35 + drift), 2)
            pos["ltp"] = new_ltp
            mult = 1.0 if pos["side"] == "BUY" else -1.0
            pos["mtm_pnl"] = round((new_ltp - pos["entry_price"]) * pos["qty"] * mult, 2)
            pos["pct_pnl"] = round(((new_ltp - pos["entry_price"]) / pos["entry_price"]) * 100.0 * mult, 2)

            if pos["side"] == "BUY":
                if new_ltp <= pos["stop_loss"] or new_ltp >= pos["target"]:
                    to_auto_close.append(pos["order_id"])
            else:
                if new_ltp >= pos["stop_loss"] or new_ltp <= pos["target"]:
                    to_auto_close.append(pos["order_id"])

        for oid in to_auto_close:
            # Close inline without re-acquiring lock
            pos = next((p for p in self.equity_positions if p["order_id"] == oid), None)
            if pos:
                charges = round(pos["notional"] * 0.0005, 2)
                net_pnl = round(pos["mtm_pnl"] - charges, 2)
                self.risk_mgr.state.daily_pnl += net_pnl
                if net_pnl >= 0:
                    self.risk_mgr.state.wins += 1
                else:
                    self.risk_mgr.state.losses += 1
                self.equity_positions.remove(pos)
                self._add_trade("SETTLED", f"{pos['symbol']} · AUTO", pos["qty"], pos["ltp"],
                                round(pos["qty"] * pos["ltp"], 2), f"SL/TGT HIT · ₹{net_pnl:+,.2f}",
                                "green" if net_pnl >= 0 else "red")
                self._add_trace("close", f"AUTO SL/TGT {pos['symbol']} @ ₹{pos['ltp']:.2f} | ₹{net_pnl:+,.2f}",
                                "green" if net_pnl >= 0 else "red")

    def step(self):
        with self.lock:
            self.tick_num += 1
            snap = self.feed.get_snapshot_sync()
            self._append_candle(snap)
            self.last_indicators = self.indicators_eng.compute(self.candle_buf)

            if not self.paused:
                self._run_ladder_cycle(snap, force=False)
                self._update_equity_positions_mtm()

            # Update rolling chart telemetry
            edge_val = round(self.current_pair.locked_profit_per_lot if self.current_pair else random.uniform(2.5, 5.2), 2)
            self.edge_history.append({
                "edge": round(max(0.5, edge_val + random.uniform(-0.8, 0.9)), 2),
                "fast": round(math.sin(self.tick_num * 0.45) * 2.1 + random.uniform(-0.6, 0.6), 2),
                "slow": round(math.cos(self.tick_num * 0.25) * 1.4 + random.uniform(-0.4, 0.4), 2),
            })
            if len(self.edge_history) > 48:
                self.edge_history.pop(0)

            pair_cost = self.current_pair.avg_pair_cost if self.current_pair else self.max_pair_cap * 0.9
            self.late_entry_history.append({
                "pair": round(pair_cost + random.uniform(-2.2, 2.2), 2),
                "cap": self.max_pair_cap,
                "vwap_gap": round((snap.nifty_spot - (self.last_indicators.vwap if self.last_indicators else snap.nifty_spot)) * 0.08, 2),
            })
            if len(self.late_entry_history) > 48:
                self.late_entry_history.pop(0)

            ce_q = sum(b.quantity for b in snap.orderbooks["CE"].bids[:3])
            pe_q = sum(b.quantity for b in snap.orderbooks["PE"].bids[:3])
            self.liquidity_history.append({"ce_depth": ce_q, "pe_depth": pe_q})
            if len(self.liquidity_history) > 40:
                self.liquidity_history.pop(0)

            # Shift heatmap slowly on every 3rd tick
            if self.tick_num % 3 == 0:
                for r in range(6):
                    self.fill_heatmap[r].pop(0)
                    val = round(random.uniform(0.15, 0.98) if random.random() > 0.35 else 0.0, 2)
                    self.fill_heatmap[r].append(val)

            payload = self._build_payload(snap)
            self.latest_payload = payload

        # Broadcast to SSE queues outside lock
        msg = f"data: {json.dumps(payload)}\n\n"
        dead = []
        for q in list(self.clients):
            try:
                q.put_nowait(msg)
            except queue.Full:
                dead.append(q)
        for q in dead:
            if q in self.clients:
                self.clients.remove(q)

    def _build_payload(self, snap) -> dict:
        ind = self.last_indicators
        s = self.risk_mgr.state
        spec = INDEX_SPECS[self.active_index]
        sorted_fills = sorted(self.fill_sizes)
        avg_fill = sum(self.fill_sizes) / len(self.fill_sizes)
        med_fill = sorted_fills[len(sorted_fills) // 2]
        avg_lag = sum(self.second_leg_lags) / len(self.second_leg_lags)

        # Build cumulative Ladder Walk curve from PE asks
        pe_asks = sorted(snap.orderbooks["PE"].asks, key=lambda x: x.price)
        ladder_curve = []
        cum_lots = 0
        for lvl in pe_asks:
            cum_lots += max(1, lvl.quantity // self.lot_size)
            pair_px = round((self.open_leg_price or (self.max_pair_cap * 0.46)) + lvl.price, 2)
            ladder_curve.append({
                "price": lvl.price,
                "pair_cost": pair_px,
                "cum_lots": cum_lots,
                "within_cap": pair_px <= self.max_pair_cap,
            })

        # Build Monte Carlo rainbow fan-out paths from recent spot prices
        hist_spots = [round(c.close, 2) for c in self.candle_buf[-18:]]
        last_spot = hist_spots[-1] if hist_spots else snap.nifty_spot
        vol_step = (ind.atr * 0.45) if ind else 12.0
        mc_drifts = [-1.8, -1.1, -0.45, 0.0, 0.5, 1.15, 1.85]
        mc_paths = []
        for d in mc_drifts:
            path = [last_spot]
            cur = last_spot
            for step_i in range(1, 16):
                cur += d * (vol_step * 0.35) + random.gauss(0, vol_step * 0.25)
                path.append(round(cur, 2))
            mc_paths.append(path)

        # Indicator weights bar chart
        ind_weights = [
            {"label": "ORB",    "val": 0.88 if (ind and ind.orb_high and ind.close > ind.orb_high) else 0.42, "color": "#f59e0b"},
            {"label": "VWAP",   "val": 0.92 if (ind and ind.close > ind.vwap) else 0.38, "color": "#22d3ee"},
            {"label": "EMA",    "val": 0.78 if (ind and ind.ema_fast > ind.ema_slow) else 0.34, "color": "#10f59d"},
            {"label": "SUPERT", "val": 0.84 if (ind and ind.supertrend_direction == 1) else 0.31, "color": "#a78bfa"},
            {"label": "RSI",    "val": round((ind.rsi / 100.0) if ind else 0.55, 2), "color": "#fb7185"},
        ]

        # 4x4 Correlation Matrix
        corr_matrix = [
            [1.00, 0.78, 0.64, 0.52],
            [0.78, 1.00, 0.71, 0.61],
            [0.64, 0.71, 1.00, 0.59],
            [0.52, 0.61, 0.59, 1.00],
        ]

        pair = self.current_pair
        dec = self.current_decision

        return {
            "tick": self.tick_num,
            "paused": self.paused,
            "ist_time": datetime.datetime.now().strftime("%H:%M:%S IST"),
            "pulse": self.pulse_event,
            "market": {
                "index": self.active_index,
                "spot": snap.nifty_spot,
                "change": snap.nifty_change,
                "change_pct": snap.nifty_change_pct,
                "vix": snap.india_vix,
                "lot_size": self.lot_size,
                "strike": self.open_leg_strike,
                "max_pair_cap": self.max_pair_cap,
                "shrinkage_k": self.shrinkage_k,
            },
            "wallet": {
                "capital": cfg.risk.CAPITAL,
                "pnl": round(s.daily_pnl, 2),
                "trades": s.total_trades_today,
                "wins": s.wins,
                "losses": s.losses,
                "win_rate": round(s.win_rate, 1),
                "open_legs": self.open_leg_lots,
                "avg_fill": round(avg_fill, 0),
                "med_fill": round(med_fill, 0),
                "trades_hr": round(180.0 + (s.total_trades_today * 8.4), 1),
                "second_leg_lag": round(avg_lag, 1),
                "pair_ratio": round(1.25 + (pair.matched_lots / max(1, pair.residual_lots + 1)) * 0.12, 2) if pair else 1.43,
            },
            "pair_ladder": {
                "matched_lots": pair.matched_lots if pair else 0,
                "avg_pair_cost": pair.avg_pair_cost if pair else 0.0,
                "pair_gap": round(max(0.0, self.max_pair_cap - pair.avg_pair_cost), 2) if pair else 0.0,
                "locked_per_lot": pair.locked_profit_per_lot if pair else 0.0,
                "total_locked": pair.total_locked_profit if pair else 0.0,
                "residual_lots": pair.residual_lots if pair else 0,
                "rungs": [
                    {
                        "rung": r.rung_num,
                        "opp_price": r.opp_price,
                        "pair_cost": r.pair_cost,
                        "lots": r.lots_matched,
                        "avail": r.lots_available,
                        "status": r.status,
                    }
                    for r in (pair.rungs if pair else [])
                ],
            },
            "bayesian": {
                "action": dec.action if dec else "FLAT",
                "shrunk_prob": round(dec.shrunk_probability * 100, 1) if dec else 49.0,
                "expected_value": dec.expected_value if dec else 0.0,
                "current_bid": dec.current_bid if dec else 0.0,
                "residual_lots": dec.residual_lots if dec else 0,
                "reason": dec.reason if dec else "Awaiting residual exposure",
                "w": self.trending_wins,
                "n": self.sampled_sessions,
                "k": self.shrinkage_k,
            },
            "indicators": {
                "close": ind.close if ind else snap.nifty_spot,
                "vwap": ind.vwap if ind else snap.nifty_spot,
                "ema_fast": ind.ema_fast if ind else snap.nifty_spot,
                "ema_slow": ind.ema_slow if ind else snap.nifty_spot,
                "supertrend": ind.supertrend if ind else snap.nifty_spot,
                "st_dir": ind.supertrend_direction if ind else 1,
                "rsi": ind.rsi if ind else 50.0,
                "atr": ind.atr if ind else 15.0,
                "orb_high": ind.orb_high if ind else snap.nifty_spot + 12,
                "orb_low": ind.orb_low if ind else snap.nifty_spot - 12,
                "signal": ind.signal if ind else 0,
                "reason": ind.signal_reason if ind else "INITIALIZING",
                "weights": ind_weights,
            },
            "orderbooks": {
                "ce_asks": [{"price": l.price, "qty": l.quantity} for l in snap.orderbooks["CE"].asks[:4]],
                "ce_bids": [{"price": l.price, "qty": l.quantity} for l in snap.orderbooks["CE"].bids[:4]],
                "pe_asks": [{"price": l.price, "qty": l.quantity} for l in snap.orderbooks["PE"].asks[:4]],
                "pe_bids": [{"price": l.price, "qty": l.quantity} for l in snap.orderbooks["PE"].bids[:4]],
            },
            "charts": {
                "edge_oscillator": self.edge_history,
                "ladder_walk": ladder_curve,
                "liquidity_capture": self.liquidity_history,
                "late_entry": self.late_entry_history,
                "mc_history": hist_spots,
                "mc_paths": mc_paths,
                "fill_heatmap": self.fill_heatmap,
                "heatmap_rows": self.heatmap_rows,
                "corr_matrix": corr_matrix,
            },
            "live_trades": self.live_trades,
            "decision_trace": self.decision_trace,
            "ticker_items": self.ticker_items,
            "equity_desk": {
                "positions": self.equity_positions,
                "orders": self.equity_orders[:15],
                "used_margin": round(sum(p["margin_used"] for p in self.equity_positions), 2),
                "available_margin": round(max(0.0, cfg.risk.CAPITAL - sum(p["margin_used"] for p in self.equity_positions)), 2),
                "unrealized_mtm": round(sum(p["mtm_pnl"] for p in self.equity_positions), 2),
                "top_movers": self.scanner_stocks[:6],
                "news_count": len(self.live_news),
                "scanner_updated_ist": self.scanner_updated_ist,
            },
        }


ENGINE = QuantWebEngine()
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

# Explicit MIME types for 3D WebGL assets on minimal Linux containers (e.g. Render)
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("model/gltf-binary", ".glb")
mimetypes.add_type("model/gltf+json", ".gltf")
mimetypes.add_type("text/plain", ".obj")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("image/webp", ".webp")


def _engine_loop():
    while ENGINE.running:
        try:
            ENGINE.step()
        except Exception as exc:
            logger.error(f"Engine loop error: {exc}")
        time.sleep(0.75)


def _scanner_loop():
    """Background loop fetching live NSE intraday stocks (every 30s) & RSS news."""
    while ENGINE.running:
        ENGINE.refresh_scanner_and_news()
        for _ in range(30):
            if not ENGINE.running:
                break
            time.sleep(1.0)


class QuantRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass  # Keep console clean

    def _send_json(self, data: dict, status: int = 200, head_only: bool = False):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def do_HEAD(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/healthz":
            self._send_json({"ok": True, "service": "nse-quant-ladder"}, head_only=True)
            return

        if path == "/api/state":
            with ENGINE.lock:
                payload = ENGINE.latest_payload
            self._send_json(payload, head_only=True)
            return

        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        safe_path = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not safe_path.startswith(os.path.normpath(WEB_DIR)) or not os.path.isfile(safe_path):
            self.send_error(404, "Not Found")
            return

        mime = self._guess_mime(safe_path)
        size = os.path.getsize(safe_path)
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _guess_mime(self, safe_path: str) -> str:
        lower = safe_path.lower()
        if lower.endswith(".js") or lower.endswith(".mjs"):
            return "application/javascript; charset=utf-8"
        if lower.endswith(".css"):
            return "text/css; charset=utf-8"
        if lower.endswith(".html"):
            return "text/html; charset=utf-8"
        if lower.endswith(".glb"):
            return "model/gltf-binary"
        if lower.endswith(".gltf"):
            return "model/gltf+json"
        if lower.endswith(".obj"):
            return "text/plain; charset=utf-8"
        if lower.endswith(".webp"):
            return "image/webp"
        if lower.endswith(".wasm"):
            return "application/wasm"
        mime, _ = mimetypes.guess_type(safe_path)
        return mime or "application/octet-stream"

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/healthz":
            self._send_json({"ok": True, "service": "nse-quant-ladder"})
            return

        if path == "/api/state":
            with ENGINE.lock:
                payload = ENGINE.latest_payload
            self._send_json(payload)
            return

        if path == "/api/scanner":
            qs = parse_qs(parsed.query)
            if qs.get("refresh", ["0"])[0] == "1" or not ENGINE.scanner_stocks:
                ENGINE.refresh_scanner_and_news()
            with ENGINE.lock:
                stocks = list(ENGINE.scanner_stocks)
                news = list(ENGINE.live_news)
                updated = ENGINE.scanner_updated_ist
            upcoming = [
                s for s in stocks
                if s["is_upcoming"] or (s["vol_surge"] >= 1.15 and s["upside_pct"] >= 1.0)
            ][:10]
            self._send_json({
                "ok": True,
                "updated_ist": updated,
                "stocks": stocks,
                "upcoming": upcoming,
                "news": news,
            })
            return

        if path == "/api/stock":
            qs = parse_qs(parsed.query)
            sym = (qs.get("symbol", [""])[0] or "").strip().upper()
            if not sym:
                self._send_json({"ok": False, "error": "Missing symbol"}, 400)
                return
            item = fetch_single_nse_stock(sym)
            if not item:
                self._send_json({"ok": False, "error": f"Symbol '{sym}.NS' not found"}, 404)
                return
            with ENGINE.lock:
                existing = [s for s in ENGINE.scanner_stocks if s["symbol"] != item["symbol"]]
                ENGINE.scanner_stocks = [item] + existing
            self._send_json({"ok": True, "stock": item})
            return

        if path == "/api/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()

            client_q: queue.Queue = queue.Queue(maxsize=16)
            ENGINE.clients.append(client_q)
            try:
                with ENGINE.lock:
                    init_msg = f"data: {json.dumps(ENGINE.latest_payload)}\n\n"
                self.wfile.write(init_msg.encode("utf-8"))
                self.wfile.flush()

                while ENGINE.running:
                    try:
                        msg = client_q.get(timeout=5.0)
                        self.wfile.write(msg.encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                if client_q in ENGINE.clients:
                    ENGINE.clients.remove(client_q)
            return

        # Static file serving
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        safe_path = os.path.normpath(os.path.join(WEB_DIR, rel))
        if not safe_path.startswith(os.path.normpath(WEB_DIR)) or not os.path.isfile(safe_path):
            self.send_error(404, "Not Found")
            return

        mime = self._guess_mime(safe_path)

        with open(safe_path, "rb") as f:
            content = f.read()

        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json({"ok": False, "error": "Invalid JSON"}, 400)
            return

        if parsed.path == "/api/order":
            res = ENGINE.place_equity_order(body)
            self._send_json(res, 200 if res.get("ok") else 400)
            return

        if parsed.path == "/api/squareoff":
            res = ENGINE.squareoff_position(body.get("order_id"))
            self._send_json(res, 200 if res.get("ok") else 400)
            return

        if parsed.path != "/api/control":
            self.send_error(404, "Not Found")
            return

        action = body.get("action")
        if action == "toggle_pause":
            ENGINE.paused = not ENGINE.paused
        elif action == "force_cycle":
            ENGINE.trigger_force_cycle()
        elif action == "switch_index":
            ENGINE.switch_index(str(body.get("index", "NIFTY")).upper())
        elif action == "update_params":
            ENGINE.update_params(
                max_pair_cap=body.get("max_pair_cap"),
                shrinkage_k=body.get("shrinkage_k"),
            )
        elif action == "reset":
            with ENGINE.lock:
                ENGINE._init_engine_state()

        with ENGINE.lock:
            payload = ENGINE.latest_payload
        self._send_json({"ok": True, "state": payload})


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def main():
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8765"))
    worker = threading.Thread(target=_engine_loop, daemon=True)
    worker.start()
    scanner_worker = threading.Thread(target=_scanner_loop, daemon=True)
    scanner_worker.start()

    server = ReusableThreadingHTTPServer((host, port), QuantRequestHandler)
    print(f"\n  ⚡ NSE QUANT PAIR LADDER // 3D NEURAL COCKPIT LIVE")
    print(f"  ➜ Listening on http://{host}:{port} (local: http://127.0.0.1:{port})\n", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        ENGINE.running = False
        server.shutdown()


if __name__ == "__main__":
    main()
