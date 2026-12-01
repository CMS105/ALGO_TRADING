"""
execution/order_manager.py
Order routing, IOC limit order dispatch, and fill tracking.
In simulation mode: logs everything without touching real money.
In live mode: plug in broker SDK here.
"""

import uuid
import datetime
from typing import Optional
from dataclasses import dataclass
from loguru import logger
from risk.manager import Trade


@dataclass
class OrderResult:
    order_id: str
    symbol: str
    side: str
    lots: int
    price: float
    filled_qty: int
    status: str       # SUCCESS | PARTIAL | REJECTED | SIMULATED
    timestamp: datetime.datetime


class SimulatedOrderManager:
    """
    Simulated order manager — paper trading mode.
    All orders succeed instantly with minor simulated slippage.
    Replace class with DhanOrderManager for live trading.
    """

    SLIPPAGE_TICKS = 0.25  # ₹0.25 simulated slippage per option

    def __init__(self, lot_size: int = 25):
        self.lot_size = lot_size
        self.orders: list = []

    def _generate_id(self) -> str:
        return f"SIM-{uuid.uuid4().hex[:8].upper()}"

    def place_ioc_limit(
        self,
        symbol: str,
        side: str,
        lots: int,
        limit_price: float,
    ) -> OrderResult:
        """
        Places an Immediate-or-Cancel (IOC) Limit Order.
        IOC ensures we don't get stuck waiting for fills during fast markets.
        """
        order_id = self._generate_id()
        filled_price = limit_price + (self.SLIPPAGE_TICKS if side == "BUY" else -self.SLIPPAGE_TICKS)
        qty = lots * self.lot_size

        result = OrderResult(
            order_id=order_id,
            symbol=symbol,
            side=side,
            lots=lots,
            price=round(filled_price, 2),
            filled_qty=qty,
            status="SIMULATED",
            timestamp=datetime.datetime.now(),
        )

        self.orders.append(result)
        logger.info(
            f"[ORDER] {side} {lots} lots {symbol} @ ₹{filled_price:.2f} "
            f"[IOC | {result.status}] | ID: {order_id}"
        )
        return result

    def build_trade_from_fill(self, fill: OrderResult) -> Trade:
        """Converts a fill into a Trade object for the risk manager."""
        return Trade(
            id=fill.order_id,
            symbol=fill.symbol,
            side=fill.side,
            lots=fill.lots,
            entry_price=fill.price,
            entry_time=fill.timestamp,
        )

    def square_off_all(self, open_trades: list) -> list:
        """Forces close all open positions at market."""
        closed = []
        for trade in open_trades:
            if trade.status == "OPEN":
                close_price = trade.entry_price * (1 + (0.05 if trade.side == "BUY" else -0.05))
                fill = self.place_ioc_limit(
                    symbol=trade.symbol,
                    side="SELL" if trade.side == "BUY" else "BUY",
                    lots=trade.lots,
                    limit_price=close_price,
                )
                closed.append((trade, fill))
                logger.warning(f"[SQUAREOFF] Force-closed {trade.symbol} @ ₹{fill.price:.2f}")
        return closed
