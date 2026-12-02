"""
engine/experimental_derivatives.py — Isolated Derivatives Simulation Module (OFF BY DEFAULT).
Preserves legacy NIFTY/BANKNIFTY/SENSEX/FINNIFTY 0DTE Pair Ladder + Bayesian Residual
simulation for the collapsed "Experimental (Derivatives · SIMULATED)" tab without
polluting main Cash-Equity stats or seeding hardcoded fake profit/win-rate numbers.
"""

import datetime
import random
import threading
from typing import Any, Dict, Optional

import config as cfg
from data.market_feed import BookLevel, Candle, OrderBook, SimulatedFeed
from execution.order_manager import SimulatedOrderManager
from risk.manager import RiskManager
from strategy.indicators import IndicatorEngine
from strategy.pair_ladder import BayesianResidualManager, PairLadderEngine


INDEX_SPECS = {
    "NIFTY":     {"base_spot": 24520.0, "lot_size": 25, "strike_step": 50,  "cap": 50.0},
    "BANKNIFTY": {"base_spot": 52180.0, "lot_size": 15, "strike_step": 100, "cap": 110.0},
    "SENSEX":    {"base_spot": 80450.0, "lot_size": 20, "strike_step": 100, "cap": 140.0},
    "FINNIFTY":  {"base_spot": 23640.0, "lot_size": 40, "strike_step": 50,  "cap": 45.0},
}


class ExperimentalDerivativesEngine:
    """Lazy-evaluated simulated derivatives engine behind Experimental tab (SIMULATED badge)."""

    def __init__(self):
        self.lock = threading.RLock()
        self.active_index = "NIFTY"
        self.shrinkage_k = cfg.strategy.SHRINKAGE_K
        self._initialized = False

    def ensure_initialized(self):
        if not self._initialized:
            self._init_engine_state()
            self._initialized = True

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
        self.bayes = BayesianResidualManager(k=self.shrinkage_k, base_trend_prob=cfg.strategy.BASE_TREND_PROB)
        self.oms = SimulatedOrderManager(lot_size=self.lot_size)
        self.risk_mgr = RiskManager(
            max_loss=cfg.risk.MAX_DAILY_LOSS,
            max_profit=cfg.risk.MAX_DAILY_PROFIT_TARGET,
            max_positions=cfg.risk.MAX_OPEN_POSITIONS,
            capital=cfg.risk.CAPITAL,
        )

        # Honest zeroed initial session counters (no hardcoded fake wins or fake PnL)
        self.tick_num = 0
        self.candle_buf: list[Candle] = []
        self.open_leg_side: Optional[str] = None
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
        self.live_trades: list[dict] = []
        self.decision_trace: list[dict] = []

        for i in range(24):
            snap = self.feed.get_snapshot_sync()
            self._append_candle(snap, offset_mins=24 - i)
            self.liquidity_history.append({
                "ce_depth": sum(b.quantity for b in snap.orderbooks["CE"].bids[:3]),
                "pe_depth": sum(b.quantity for b in snap.orderbooks["PE"].bids[:3]),
            })
        self.last_indicators = self.indicators_eng.compute(self.candle_buf)

    def _append_candle(self, snap, offset_mins: int = 0):
        ts = snap.timestamp - datetime.timedelta(minutes=offset_mins)
        self.candle_buf.append(Candle(
            timestamp=ts,
            open=snap.nifty_spot,
            high=snap.nifty_spot * 1.0004,
            low=snap.nifty_spot * 0.9996,
            close=snap.nifty_spot,
            volume=getattr(snap, "volume", 150_000) or 150_000,
        ))
        if len(self.candle_buf) > 120:
            self.candle_buf.pop(0)

    def step_once(self, force: bool = False) -> Dict[str, Any]:
        with self.lock:
            self.ensure_initialized()
            self.tick_num += 1
            snap = self.feed.get_snapshot_sync()
            self._append_candle(snap)
            self.last_indicators = self.indicators_eng.compute(self.candle_buf)
            spec = INDEX_SPECS[self.active_index]
            self.open_leg_strike = round(snap.nifty_spot / spec["strike_step"]) * spec["strike_step"]

            if force or self.open_leg_lots == 0:
                base_ce = round(self.max_pair_cap * 0.45, 2)
                opp_book = OrderBook(
                    symbol=f"{self.active_index} PE",
                    timestamp=snap.timestamp,
                    bids=[BookLevel(base_ce - 1.0, 4 * self.lot_size)],
                    asks=[
                        BookLevel(round(self.max_pair_cap * 0.42, 2), 4 * self.lot_size),
                        BookLevel(round(self.max_pair_cap * 0.46, 2), 4 * self.lot_size),
                        BookLevel(round(self.max_pair_cap * 0.57, 2), 6 * self.lot_size),
                    ],
                )
                self.current_pair = self.pair_engine.sweep_ladder(base_ce, 8, opp_book)
                self.open_leg_lots = self.current_pair.residual_lots
                self.open_leg_price = base_ce
                ce_bid = round(base_ce * 0.94, 2)
                wins_observed = self.risk_mgr.state.wins
                total_observed = self.risk_mgr.state.wins + self.risk_mgr.state.losses
                self.current_decision = self.bayes.evaluate(
                    residual_lots=self.open_leg_lots,
                    entry_premium=base_ce,
                    current_bid=ce_bid,
                    trending_sessions=wins_observed,
                    total_sessions=max(1, total_observed),
                    lot_size=self.lot_size,
                    charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
                )
                self.risk_mgr.state.total_trades_today += 1
                self.live_trades.insert(0, {
                    "contract": f"{self.active_index} 0DTE {self.open_leg_strike}",
                    "pill": "SIM PAIR",
                    "lots": self.current_pair.matched_lots,
                    "price": round(self.current_pair.avg_pair_cost, 2),
                    "detail": f"LOCKED +₹{self.current_pair.total_locked_profit:,.0f} (SIMULATED)",
                })
                self.live_trades = self.live_trades[:8]
                self.decision_trace.insert(0, {
                    "ts": datetime.datetime.now().strftime("%H:%M:%S"),
                    "tag": "SIM",
                    "msg": f"{self.active_index} {self.open_leg_strike} | Pair ₹{self.current_pair.avg_pair_cost:.2f} | Bayes p={self.current_decision.shrunk_probability*100:.1f}%",
                })
                self.decision_trace = self.decision_trace[:15]

            self.liquidity_history.append({
                "ce_depth": sum(b.quantity for b in snap.orderbooks["CE"].bids[:3]),
                "pe_depth": sum(b.quantity for b in snap.orderbooks["PE"].bids[:3]),
            })
            if len(self.liquidity_history) > 32:
                self.liquidity_history.pop(0)
            return self.get_state(step_snap=snap)

    def control(self, body: Dict[str, Any]) -> Dict[str, Any]:
        action = body.get("action")
        if action == "switch_index":
            idx = str(body.get("index", "NIFTY")).upper()
            if idx in INDEX_SPECS:
                with self.lock:
                    self.active_index = idx
                    self._init_engine_state()
                    self._initialized = True
        elif action == "update_params":
            with self.lock:
                self.ensure_initialized()
                cap = body.get("max_pair_cap")
                k = body.get("shrinkage_k")
                if cap is not None and 15.0 <= float(cap) <= 300.0:
                    self.max_pair_cap = float(cap)
                    self.pair_engine.max_pair_cap = self.max_pair_cap
                if k is not None and 1.0 <= float(k) <= 60.0:
                    self.shrinkage_k = float(k)
                    self.bayes.k = self.shrinkage_k
        elif action == "force_cycle":
            return self.step_once(force=True)
        elif action == "reset":
            with self.lock:
                self._init_engine_state()
                self._initialized = True
        return self.get_state()

    def get_state(self, step_snap=None) -> Dict[str, Any]:
        with self.lock:
            self.ensure_initialized()
            snap = step_snap or self.feed.get_snapshot_sync()
            s = self.risk_mgr.state
            pair = self.current_pair
            dec = self.current_decision
            hist_spots = [round(c.close, 2) for c in self.candle_buf[-18:]]
            last_spot = hist_spots[-1] if hist_spots else snap.nifty_spot
            vol_step = (self.last_indicators.atr * 0.45) if self.last_indicators else 12.0
            mc_paths = []
            for d in (-1.6, -0.8, 0.0, 0.8, 1.6):
                path = [last_spot]
                cur = last_spot
                for _ in range(12):
                    cur += d * (vol_step * 0.35) + random.gauss(0, vol_step * 0.25)
                    path.append(round(cur, 2))
                mc_paths.append(path)

            return {
                "simulated": True,
                "badge": "SIMULATED EXPERIMENTAL",
                "index": self.active_index,
                "lot_size": self.lot_size,
                "spot": snap.nifty_spot,
                "change_pct": snap.nifty_change_pct,
                "vix": snap.india_vix,
                "max_pair_cap": self.max_pair_cap,
                "shrinkage_k": self.shrinkage_k,
                "trades_count": s.total_trades_today,
                "win_rate_pct": round(s.win_rate, 1) if (s.wins + s.losses) > 0 else None,
                "pair_ladder": {
                    "matched_lots": pair.matched_lots if pair else 0,
                    "avg_pair_cost": pair.avg_pair_cost if pair else 0.0,
                    "total_locked": pair.total_locked_profit if pair else 0.0,
                    "residual_lots": pair.residual_lots if pair else 0,
                },
                "bayesian": {
                    "action": dec.action if dec else "FLAT",
                    "shrunk_prob": round(dec.shrunk_probability * 100, 1) if dec else 35.0,
                    "expected_value": dec.expected_value if dec else 0.0,
                },
                "mc_history": hist_spots,
                "mc_paths": mc_paths,
                "live_trades": self.live_trades,
                "decision_trace": self.decision_trace,
            }
