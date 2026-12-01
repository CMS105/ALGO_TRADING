"""
demo.py — Non-interactive / Synchronous live demo of the NSE Quant Pair Ladder Bot.
Runs 8 simulated ticks, rendering the full Rich dashboard cleanly with all panels
exercised (Signal Entry -> Multi-rung Pair Ladder Sweep -> Bayesian Residual Decision).

Usage:
    python demo.py            # Clean plain-text dashboard frames (great for logs/CI)
    python demo.py --color    # Full 24-bit color frames for terminal display
"""
import sys
import os
import time
import random
import datetime

sys.path.insert(0, os.path.dirname(__file__))

# Ensure UTF-8 stdout on Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from loguru import logger
logger.remove()
logger.add("logs/demo.log", level="DEBUG",
           format="{time:HH:mm:ss} | {level} | {message}")

from rich.console import Console

USE_COLOR = "--color" in sys.argv
console = Console(
    width=148,
    height=46,
    force_terminal=USE_COLOR,
    color_system="truecolor" if USE_COLOR else None,
    record=True,
)

import config as cfg
from data.market_feed import SimulatedFeed, Candle, BookLevel, OrderBook
from strategy.indicators import IndicatorEngine
from strategy.pair_ladder import PairLadderEngine, BayesianResidualManager
from execution.order_manager import SimulatedOrderManager
from risk.manager import RiskManager
from ui.dashboard import QuantDashboard


def run_demo():
    random.seed(42)  # Deterministic demo progression for clear showcase
    feed = SimulatedFeed()
    indicators_eng = IndicatorEngine(
        ema_fast=cfg.strategy.EMA_FAST, ema_slow=cfg.strategy.EMA_SLOW,
        st_period=cfg.strategy.SUPERTREND_PERIOD, st_mult=cfg.strategy.SUPERTREND_MULT,
        rsi_period=cfg.strategy.RSI_PERIOD, atr_period=cfg.strategy.ATR_PERIOD,
        orb_minutes=cfg.strategy.ORB_MINUTES, vol_mult=cfg.strategy.VOLUME_MULT,
    )
    pair_engine = PairLadderEngine(
        lot_size=cfg.instrument.LOT_SIZE, max_pair_cap=cfg.strategy.MAX_PAIR_PREMIUM,
        min_locked_profit=cfg.strategy.MIN_LOCKED_PROFIT,
        charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
    )
    bayes = BayesianResidualManager(
        k=cfg.strategy.SHRINKAGE_K, base_trend_prob=cfg.strategy.BASE_TREND_PROB,
    )
    oms = SimulatedOrderManager(lot_size=cfg.instrument.LOT_SIZE)
    risk_mgr = RiskManager(
        max_loss=cfg.risk.MAX_DAILY_LOSS, max_profit=cfg.risk.MAX_DAILY_PROFIT_TARGET,
        max_positions=cfg.risk.MAX_OPEN_POSITIONS, capital=cfg.risk.CAPITAL,
    )
    dashboard = QuantDashboard()

    candle_buf = []
    current_pair = None
    current_decision = None
    open_ce_lots = 0
    open_ce_price = 0.0

    # Pre-warm 30 candles so indicators are ready on tick 1
    console.print("\n  ⚡ PRE-WARMING 30 CANDLES FOR INDICATOR ENGINE...\n")
    for i in range(30):
        snap = feed.get_snapshot_sync()
        candle_buf.append(Candle(
            timestamp=snap.timestamp - datetime.timedelta(minutes=30 - i),
            open=snap.nifty_spot * (1 - random.uniform(0, 0.0003)),
            high=snap.nifty_spot * (1 + random.uniform(0, 0.0005)),
            low=snap.nifty_spot * (1 - random.uniform(0, 0.0005)),
            close=snap.nifty_spot,
            volume=random.randint(80_000, 450_000),
        ))

    TICKS = 6
    for tick in range(1, TICKS + 1):
        snap = feed.get_snapshot_sync()
        # Drive slight realistic upward swing on ticks 2-4
        if tick in (2, 3):
            feed.nifty_spot += 18.0
            snap.nifty_spot = round(feed.nifty_spot, 2)
            snap.nifty_change = round(snap.nifty_spot - feed.prev_close, 2)
            snap.nifty_change_pct = round((snap.nifty_change / feed.prev_close) * 100, 2)

        candle_buf.append(Candle(
            timestamp=snap.timestamp,
            open=snap.nifty_spot * (1 - random.uniform(0, 0.0003)),
            high=snap.nifty_spot * (1 + random.uniform(0, 0.0005)),
            low=snap.nifty_spot * (1 - random.uniform(0, 0.0005)),
            close=snap.nifty_spot,
            volume=random.randint(150_000, 520_000),
        ))
        if len(candle_buf) > 200:
            candle_buf.pop(0)

        indicators = indicators_eng.compute(candle_buf)

        # --- Tick 2: Leg 1 entry (10 lots CE on morning dip / breakout) ---
        if tick == 2 and open_ce_lots == 0:
            ce_ask = min(23.50, snap.orderbooks["CE"].best_ask or 22.50)
            lots = 10
            fill = oms.place_ioc_limit("NIFTY 24500 CE", "BUY", lots, ce_ask)
            open_ce_lots = lots
            open_ce_price = fill.price
            risk_mgr.state.total_trades_today += 1
            risk_mgr.state.open_positions += 1
            dashboard.add_log(f"[SIGNAL] ORB + VWAP + Supertrend confluence triggered ▲")
            dashboard.add_log(f"[TRADE] BUY {lots}L NIFTY 24500 CE @ ₹{fill.price:.2f} [IOC]")

        # --- Tick 4: Pair Ladder Sweep across tiered PE asks ---
        if open_ce_lots > 0 and tick == 4:
            # Realistic tiered PE book showing multi-rung match + cap rejection
            snap.orderbooks["PE"] = OrderBook(
                symbol="NIFTY PE",
                timestamp=snap.timestamp,
                bids=[
                    BookLevel(price=19.25, quantity=4 * 25),
                    BookLevel(price=18.50, quantity=6 * 25),
                    BookLevel(price=17.75, quantity=8 * 25),
                ],
                asks=[
                    BookLevel(price=20.10, quantity=4 * 25),  # Rung 1: ~43.85 <= 49.64 (MATCH 4L)
                    BookLevel(price=22.40, quantity=4 * 25),  # Rung 2: ~46.15 <= 49.64 (MATCH 4L)
                    BookLevel(price=28.80, quantity=10 * 25), # Rung 3: ~52.55 >  49.64 (SKIP!)
                ],
            )
            result = pair_engine.sweep_ladder(
                c_open_premium=open_ce_price,
                open_lots=open_ce_lots,
                opp_book=snap.orderbooks["PE"],
            )
            if result.matched_lots > 0:
                current_pair = result
                risk_mgr.record_pair_lock(result.matched_lots, result.total_locked_profit)
                dashboard.add_log(
                    f"[LOCKED] 🪜 Swept {result.matched_lots}L PE across {result.levels_swept} rungs | "
                    f"Pair ₹{result.avg_pair_cost:.2f} | +₹{result.total_locked_profit:,.2f}"
                )
                open_ce_lots = result.residual_lots
                if open_ce_lots > 0:
                    dashboard.add_log(
                        f"[HOLD] {open_ce_lots}L CE residual unhedged — passing to Bayesian Shrinkage"
                    )

        # --- Tick 5-6: Bayesian residual check ---
        if open_ce_lots > 0 and tick >= 5:
            ce_bid = snap.orderbooks["CE"].best_bid or 21.0
            current_decision = bayes.evaluate(
                residual_lots=open_ce_lots,
                entry_premium=open_ce_price,
                current_bid=ce_bid,
                trending_sessions=7,
                total_sessions=10,
                lot_size=cfg.instrument.LOT_SIZE,
                charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
            )
            if current_decision.action == "HOLD" and tick == 5:
                dashboard.add_log(f"[HOLD] Bayesian EV ₹{current_decision.expected_value:.2f} > Bid ₹{ce_bid:.2f}")
            elif current_decision.action == "DUMP" and tick == 6:
                pnl = (ce_bid - open_ce_price) * open_ce_lots * cfg.instrument.LOT_SIZE
                risk_mgr.state.daily_pnl += pnl
                risk_mgr.state.open_positions = max(0, risk_mgr.state.open_positions - 1)
                if pnl >= 0:
                    risk_mgr.state.wins += 1
                else:
                    risk_mgr.state.losses += 1
                dashboard.add_log(f"[DUMP] Flattened {open_ce_lots}L CE @ ₹{ce_bid:.2f} | {current_decision.reason}")
                open_ce_lots = 0
        elif open_ce_lots == 0:
            current_decision = None

        if tick % 2 == 0:
            dashboard.add_log(f"[STATUS] {risk_mgr.state.session_summary}")

        if indicators:
            sig_label = "▲ BULLISH" if indicators.signal == 1 else ("▼ BEARISH" if indicators.signal == -1 else "◉ NEUTRAL")
            desc = f"{sig_label} | RSI {indicators.rsi:.0f} | VIX {snap.india_vix:.1f}"
        else:
            desc = "Warming up..."
        dashboard.tick(desc)

        # Render key frames (Tick 2 entry, Tick 4 ladder sweep, Tick 6 final Bayesian state)
        if tick in (2, 4, 6):
            console.print(f"\n{'━'*146}")
            console.print(f"  TICK {tick}/{TICKS}  —  Simulated Time: {snap.timestamp.strftime('%H:%M:%S')}")
            console.print(f"{'━'*146}")
            layout = dashboard.build_layout(
                snap=snap,
                pair=current_pair,
                decision=current_decision,
                indicators=indicators,
                risk=risk_mgr.state,
                mode="SIMULATION",
            )
            console.print(layout)

        time.sleep(0.05)

    # === SESSION SUMMARY ===
    s = risk_mgr.state
    console.print(f"\n{'═'*60}")
    console.print("  SESSION SUMMARY — NSE QUANT PAIR LADDER DEMO")
    console.print(f"{'═'*60}")
    console.print(f"  Total Trades  : {s.total_trades_today}")
    console.print(f"  Win / Loss    : {s.wins}W / {s.losses}L")
    console.print(f"  Win Rate      : {s.win_rate:.1f}%")
    console.print(f"  Daily PnL     : ₹{s.daily_pnl:+,.2f}")
    console.print(f"{'═'*60}\n")


if __name__ == "__main__":
    run_demo()
