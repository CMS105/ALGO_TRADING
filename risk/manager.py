"""
risk/manager.py
Hard risk controls, circuit breakers, and position sizing.
This module acts as the gatekeeper before ANY order is sent.
"""

import datetime
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from loguru import logger
from core.market_calendar import default_market_calendar, to_ist


@dataclass
class Trade:
    id: str
    symbol: str
    side: str           # BUY | SELL
    lots: int
    entry_price: float
    entry_time: datetime.datetime
    exit_price: Optional[float] = None
    exit_time: Optional[datetime.datetime] = None
    pnl: float = 0.0
    status: str = "OPEN"  # OPEN | CLOSED | CANCELLED


@dataclass
class RiskState:
    daily_pnl: float = 0.0
    open_positions: int = 0
    total_trades_today: int = 0
    wins: int = 0
    losses: int = 0
    circuit_broken: bool = False
    profit_target_hit: bool = False
    trade_history: List[Trade] = field(default_factory=list)

    @property
    def win_rate(self) -> float:
        total = self.wins + self.losses
        return (self.wins / total * 100) if total > 0 else 0.0

    @property
    def session_summary(self) -> str:
        status = "🔴 CIRCUIT" if self.circuit_broken else ("🟢 ACTIVE" if not self.profit_target_hit else "🏆 TARGET HIT")
        return f"{status} | PnL: ₹{self.daily_pnl:+,.2f} | Trades: {self.total_trades_today} | WR: {self.win_rate:.1f}%"


class RiskManager:
    """
    Multi-layer risk control system.

    Checks (in order):
    1. Circuit breaker — halt if daily loss exceeds limit
    2. Profit target — stop after target hit
    3. Time window — no trades outside 09:45–13:30
    4. Max positions — cap concurrent open trades
    5. VIX filter — avoid extreme volatility environments
    """

    TRADE_START = datetime.time(9, 45, 0)
    TRADE_END = datetime.time(13, 30, 0)
    SQUAREOFF = datetime.time(15, 10, 0)

    def __init__(self, max_loss: float, max_profit: float,
                 max_positions: int, capital: float):
        self.max_loss = max_loss
        self.max_profit = max_profit
        self.max_positions = max_positions
        self.capital = capital
        self.state = RiskState()

    def can_trade(self, india_vix: float = 14.0, ignore_market_hours: bool = False) -> Tuple[bool, str]:
        """
        Returns (can_trade: bool, reason: str).
        Call this before every new position.
        """
        if self.state.circuit_broken:
            return False, f"🔴 Circuit breaker active. Loss limit ₹{self.max_loss:,.0f} hit."

        if self.state.profit_target_hit:
            return False, f"🏆 Daily profit target ₹{self.max_profit:,.0f} achieved. Rest."

        if not ignore_market_hours:
            now_dt = to_ist()
            cal_st = default_market_calendar.evaluate_exchange("NSE", now=now_dt)
            if not cal_st["is_open"]:
                return False, f"⏰ {cal_st['status_label']} ({cal_st['hhmm']} IST): outside live trading session."
            now = now_dt.time().replace(microsecond=0)
            if not (self.TRADE_START <= now <= self.TRADE_END):
                return False, f"⏰ Outside strategy window ({self.TRADE_START}–{self.TRADE_END} IST)."

        if self.state.open_positions >= self.max_positions:
            return False, f"📊 Max concurrent positions ({self.max_positions}) reached."

        if india_vix > 25.0:
            return False, f"⚡ India VIX {india_vix:.1f} too high (>25). Avoid trading."

        return True, "✅ All risk checks passed."

    def record_pair_lock(self, matched_lots: int, locked_profit: float):
        """Records a completed hedged pair ladder trade."""
        self.state.daily_pnl += locked_profit
        self.state.total_trades_today += 1
        self.state.wins += 1
        if self.state.daily_pnl >= self.max_profit:
            self.state.profit_target_hit = True

    def should_squareoff(self) -> bool:
        """Force exit all positions before 3:10 PM."""
        return datetime.datetime.now().time() >= self.SQUAREOFF

    def calculate_lot_size(self, atr: float, lot_size: int = 25) -> int:
        """
        ATR-based position sizing.
        Risk per trade = 2% of capital.
        Lots = (Capital × Risk%) / (ATR × lot_size)
        """
        if atr <= 0:
            return 1
        risk_amount = self.capital * 0.02
        lots = int(risk_amount / (atr * lot_size))
        return max(1, min(lots, 10))  # Clamp between 1 and 10 lots

    def record_fill(self, trade: Trade):
        self.state.trade_history.append(trade)
        self.state.total_trades_today += 1
        self.state.open_positions += 1
        logger.info(f"[FILL] {trade.symbol} | {trade.side} | {trade.lots} lots @ ₹{trade.entry_price}")

    def record_close(self, trade_id: str, exit_price: float):
        for t in self.state.trade_history:
            if t.id == trade_id and t.status == "OPEN":
                t.exit_price = exit_price
                t.exit_time = datetime.datetime.now()
                t.pnl = (exit_price - t.entry_price) * t.lots * 25  # Nifty lot
                t.status = "CLOSED"

                self.state.daily_pnl += t.pnl
                self.state.open_positions = max(0, self.state.open_positions - 1)

                if t.pnl > 0:
                    self.state.wins += 1
                else:
                    self.state.losses += 1

                # Check circuit breakers
                if self.state.daily_pnl <= -self.max_loss:
                    self.state.circuit_broken = True
                    logger.critical(f"🔴 CIRCUIT BREAKER: Daily loss ₹{self.state.daily_pnl:,.2f} breached limit!")

                if self.state.daily_pnl >= self.max_profit:
                    self.state.profit_target_hit = True
                    logger.success(f"🏆 PROFIT TARGET: Daily PnL ₹{self.state.daily_pnl:,.2f} target achieved!")

                logger.info(f"[CLOSE] Trade {trade_id} | PnL ₹{t.pnl:+,.2f}")
                return t

        logger.warning(f"[RISK] Trade {trade_id} not found for closing.")
        return None
