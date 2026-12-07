"""
main.py — Legacy Phase-1 Terminal Pair Ladder Simulator (Research/Demo Only)

NOTE: The main DHANVIX web & API entry point is `web_server.py`.
This CLI script remains strictly simulation/paper only unless explicit opt-in
live controls (`ALLOW_LIVE_ORDERS=true` and `TRADING_MODE=LIVE`) are set.

Usage:
  Paper trading (default):
    python main.py
"""

import asyncio
import sys
import datetime
import random
from typing import Optional
from loguru import logger
from rich.live import Live

import config as cfg
from data.market_feed import SimulatedFeed, MarketSnapshot
from strategy.indicators import IndicatorEngine
from strategy.pair_ladder import PairLadderEngine, BayesianResidualManager, PairExecution, ResidualDecision
from execution.order_manager import SimulatedOrderManager
from risk.manager import RiskManager, RiskState
from ui.dashboard import QuantDashboard

# Configure logger to write to file (not to stdout — Rich owns the terminal)
logger.remove()
logger.add("logs/bot_{time:YYYY-MM-DD}.log", rotation="1 day",
           format="{time:HH:mm:ss} | {level} | {message}", level="INFO")

LIVE_MODE = "--live" in sys.argv
if LIVE_MODE and (not cfg.settings.trading.ALLOW_LIVE_ORDERS or cfg.settings.trading.TRADING_MODE != "LIVE"):
    raise RuntimeError(
        "Refusing `--live`: live order execution is disabled in DHANVIX "
        "(TRADING_MODE=DECISION_SUPPORT, ALLOW_LIVE_ORDERS=false)."
    )


async def main():
    logger.info("=" * 60)
    logger.info("NSE INTRADAY QUANT PAIR LADDER BOT STARTING")
    logger.info(f"Mode: {'LIVE' if LIVE_MODE else 'SIMULATION'}")
    logger.info("=" * 60)

    # ── Initialize components ───────────────────────────────────
    feed = SimulatedFeed()
    indicator_engine = IndicatorEngine(
        ema_fast=cfg.strategy.EMA_FAST,
        ema_slow=cfg.strategy.EMA_SLOW,
        st_period=cfg.strategy.SUPERTREND_PERIOD,
        st_mult=cfg.strategy.SUPERTREND_MULT,
        rsi_period=cfg.strategy.RSI_PERIOD,
        atr_period=cfg.strategy.ATR_PERIOD,
        orb_minutes=cfg.strategy.ORB_MINUTES,
        vol_mult=cfg.strategy.VOLUME_MULT,
    )
    pair_engine = PairLadderEngine(
        lot_size=cfg.instrument.LOT_SIZE,
        max_pair_cap=cfg.strategy.MAX_PAIR_PREMIUM,
        min_locked_profit=cfg.strategy.MIN_LOCKED_PROFIT,
        charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
    )
    bayes = BayesianResidualManager(
        k=cfg.strategy.SHRINKAGE_K,
        base_trend_prob=cfg.strategy.BASE_TREND_PROB,
    )
    oms = SimulatedOrderManager(lot_size=cfg.instrument.LOT_SIZE)
    risk_mgr = RiskManager(
        max_loss=cfg.risk.MAX_DAILY_LOSS,
        max_profit=cfg.risk.MAX_DAILY_PROFIT_TARGET,
        max_positions=cfg.risk.MAX_OPEN_POSITIONS,
        capital=cfg.risk.CAPITAL,
    )
    dashboard = QuantDashboard()

    # ── State ───────────────────────────────────────────────────
    candle_buffer = []
    current_pair: Optional[PairExecution] = None
    current_decision: Optional[ResidualDecision] = None
    last_snap: Optional[MarketSnapshot] = None

    # Simulated historical context for Bayesian
    trending_sessions = 5
    total_sessions = 10

    # Open leg tracking (when we hold CE/PE waiting for pair match)
    open_ce_lots = 0
    open_ce_price = 0.0
    open_pe_lots = 0
    open_pe_price = 0.0
    tick_count = 0

    # ── Live dashboard rendering ────────────────────────────────
    with Live(
        dashboard.build_layout(mode="LIVE" if LIVE_MODE else "SIMULATION"),
        console=None,  # Let Rich manage it
        refresh_per_second=4,
        screen=True,
    ) as live:
        try:
            while True:
                tick_count += 1

                # ── 1. Fetch market snapshot ────────────────────
                snap = await feed.get_snapshot()
                last_snap = snap

                # Build a synthetic candle from each tick for indicator use
                synthetic_candle_data = {
                    "timestamp": snap.timestamp,
                    "open": snap.nifty_spot * (1 - random.uniform(0, 0.0003)),
                    "high": snap.nifty_spot * (1 + random.uniform(0, 0.0005)),
                    "low":  snap.nifty_spot * (1 - random.uniform(0, 0.0005)),
                    "close": snap.nifty_spot,
                    "volume": random.randint(80_000, 450_000),
                }
                from data.market_feed import Candle
                candle_buffer.append(Candle(**synthetic_candle_data))
                if len(candle_buffer) > 200:
                    candle_buffer.pop(0)

                # ── 2. Compute indicators ───────────────────────
                indicators = indicator_engine.compute(candle_buffer) if len(candle_buffer) >= 25 else None

                # ── 3. Risk check ───────────────────────────────
                can_trade, risk_reason = risk_mgr.can_trade(
                    snap.india_vix, ignore_market_hours=not LIVE_MODE
                )

                # ── 4. Strategy: Entry Logic ────────────────────
                if can_trade and indicators and indicators.signal != 0:
                    if indicators.signal == 1 and open_ce_lots == 0:
                        # Bullish signal — buy CE (Leg 1)
                        ce_ask = snap.orderbooks["CE"].best_ask or 25.0
                        lots = risk_mgr.calculate_lot_size(indicators.atr)
                        fill = oms.place_ioc_limit("NIFTY CE", "BUY", lots, ce_ask)
                        open_ce_lots = lots
                        open_ce_price = fill.price
                        risk_mgr.state.open_positions += 1
                        dashboard.add_log(
                            f"[TRADE] BUY {lots}L NIFTY CE @ ₹{fill.price:.2f} | Signal: ORB+VWAP+ST"
                        )
                        logger.info(f"CE Leg opened: {lots}L @ ₹{fill.price:.2f}")

                    elif indicators.signal == -1 and open_pe_lots == 0:
                        # Bearish signal — buy PE (Leg 1)
                        pe_ask = snap.orderbooks["PE"].best_ask or 25.0
                        lots = risk_mgr.calculate_lot_size(indicators.atr)
                        fill = oms.place_ioc_limit("NIFTY PE", "BUY", lots, pe_ask)
                        open_pe_lots = lots
                        open_pe_price = fill.price
                        risk_mgr.state.open_positions += 1
                        dashboard.add_log(
                            f"[TRADE] BUY {lots}L NIFTY PE @ ₹{fill.price:.2f} | Signal: ORB+VWAP+ST"
                        )
                        logger.info(f"PE Leg opened: {lots}L @ ₹{fill.price:.2f}")

                # ── 5. Pair Ladder Sweep (Leg 2 hedge) ─────────
                if open_ce_lots > 0 and snap.orderbooks.get("PE"):
                    result = pair_engine.sweep_ladder(
                        c_open_premium=open_ce_price,
                        open_lots=open_ce_lots,
                        opp_book=snap.orderbooks["PE"],
                    )
                    if result.matched_lots > 0 and result.locked_profit_per_lot >= cfg.strategy.MIN_LOCKED_PROFIT:
                        current_pair = result
                        dashboard.add_log(
                            f"[LOCKED] 🪜 Swept {result.matched_lots}L PE | "
                            f"Cost: ₹{result.avg_pair_cost:.2f} | "
                            f"Profit: ₹{result.total_locked_profit:,.2f}"
                        )
                        risk_mgr.record_pair_lock(result.matched_lots, result.total_locked_profit)
                        open_ce_lots = result.residual_lots
                        if open_ce_lots == 0:
                            risk_mgr.state.open_positions = max(0, risk_mgr.state.open_positions - 1)

                elif open_pe_lots > 0 and snap.orderbooks.get("CE"):
                    result = pair_engine.sweep_ladder(
                        c_open_premium=open_pe_price,
                        open_lots=open_pe_lots,
                        opp_book=snap.orderbooks["CE"],
                    )
                    if result.matched_lots > 0 and result.locked_profit_per_lot >= cfg.strategy.MIN_LOCKED_PROFIT:
                        current_pair = result
                        dashboard.add_log(
                            f"[LOCKED] 🪜 Swept {result.matched_lots}L CE | "
                            f"Cost: ₹{result.avg_pair_cost:.2f} | "
                            f"Profit: ₹{result.total_locked_profit:,.2f}"
                        )
                        risk_mgr.record_pair_lock(result.matched_lots, result.total_locked_profit)
                        open_pe_lots = result.residual_lots
                        if open_pe_lots == 0:
                            risk_mgr.state.open_positions = max(0, risk_mgr.state.open_positions - 1)

                # ── 6. Bayesian Residual Decision ───────────────
                if open_ce_lots > 0:
                    ce_bid = snap.orderbooks["CE"].best_bid or 15.0
                    current_decision = bayes.evaluate(
                        residual_lots=open_ce_lots,
                        entry_premium=open_ce_price,
                        current_bid=ce_bid,
                        trending_sessions=trending_sessions,
                        total_sessions=total_sessions,
                        lot_size=cfg.instrument.LOT_SIZE,
                        charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
                    )
                    if current_decision.action == "DUMP":
                        pnl = (ce_bid - open_ce_price) * open_ce_lots * cfg.instrument.LOT_SIZE
                        dashboard.add_log(
                            f"[DUMP] Residual {open_ce_lots}L CE flattened @ ₹{ce_bid:.2f} (PnL ₹{pnl:+,.0f})"
                        )
                        risk_mgr.state.daily_pnl += pnl
                        risk_mgr.state.total_trades_today += 1
                        if pnl >= 0:
                            risk_mgr.state.wins += 1
                        else:
                            risk_mgr.state.losses += 1
                        risk_mgr.state.open_positions = max(0, risk_mgr.state.open_positions - 1)
                        open_ce_lots = 0
                        current_decision = None
                elif open_pe_lots > 0:
                    pe_bid = snap.orderbooks["PE"].best_bid or 15.0
                    current_decision = bayes.evaluate(
                        residual_lots=open_pe_lots,
                        entry_premium=open_pe_price,
                        current_bid=pe_bid,
                        trending_sessions=trending_sessions,
                        total_sessions=total_sessions,
                        lot_size=cfg.instrument.LOT_SIZE,
                        charges_per_lot=cfg.risk.STT_AND_CHARGES_PER_LOT,
                    )
                    if current_decision.action == "DUMP":
                        pnl = (pe_bid - open_pe_price) * open_pe_lots * cfg.instrument.LOT_SIZE
                        dashboard.add_log(
                            f"[DUMP] Residual {open_pe_lots}L PE flattened @ ₹{pe_bid:.2f} (PnL ₹{pnl:+,.0f})"
                        )
                        risk_mgr.state.daily_pnl += pnl
                        risk_mgr.state.total_trades_today += 1
                        if pnl >= 0:
                            risk_mgr.state.wins += 1
                        else:
                            risk_mgr.state.losses += 1
                        risk_mgr.state.open_positions = max(0, risk_mgr.state.open_positions - 1)
                        open_pe_lots = 0
                        current_decision = None
                else:
                    current_decision = None

                # ── 7. Auto square-off at 3:10 PM ───────────────
                if LIVE_MODE and risk_mgr.should_squareoff() and (open_ce_lots > 0 or open_pe_lots > 0):
                    dashboard.add_log("[SQUAREOFF] ⏰ 15:10 reached — force-closing all positions!")
                    logger.warning("3:10 PM force square-off triggered")
                    open_ce_lots = 0
                    open_pe_lots = 0
                    risk_mgr.state.open_positions = 0

                # ── 8. Update spinner / progress ────────────────
                if indicators:
                    desc = f"{'▲ BULLISH' if indicators.signal == 1 else ('▼ BEARISH' if indicators.signal == -1 else '◉ NEUTRAL')} | RSI {indicators.rsi:.0f} | VIX {snap.india_vix:.1f}"
                else:
                    desc = f"Warming up indicators ({len(candle_buffer)}/25 candles)..."
                dashboard.tick(desc)

                # Periodic status log
                if tick_count % 20 == 0:
                    dashboard.add_log(f"[STATUS] {risk_mgr.state.session_summary}")

                # ── 9. Render dashboard ──────────────────────────
                live.update(
                    dashboard.build_layout(
                        snap=snap,
                        pair=current_pair,
                        decision=current_decision,
                        indicators=indicators,
                        risk=risk_mgr.state,
                        mode="LIVE" if LIVE_MODE else "SIMULATION",
                    )
                )

        except KeyboardInterrupt:
            dashboard.add_log("[EXIT] Ctrl+C received. Shutting down gracefully...")
            logger.info("Bot shut down by user.")

    # ── Final summary ────────────────────────────────────────────
    print("\n")
    print(f"{'='*55}")
    print(f" SESSION SUMMARY — NSE QUANT PAIR LADDER")
    print(f"{'='*55}")
    s = risk_mgr.state
    print(f"  Total Trades  : {s.total_trades_today}")
    print(f"  Win / Loss    : {s.wins}W / {s.losses}L")
    print(f"  Win Rate      : {s.win_rate:.1f}%")
    print(f"  Daily PnL     : ₹{s.daily_pnl:+,.2f}")
    print(f"{'='*55}\n")


if __name__ == "__main__":
    asyncio.run(main())
