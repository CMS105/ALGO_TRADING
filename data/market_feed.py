"""
data/market_feed.py
Simulates real-time NSE market data feed.
In production: replace SimulatedFeed with DhanFeed or ShoonyaFeed.
"""

import random
import asyncio
from dataclasses import dataclass, field
from typing import List, Dict, Optional
from datetime import datetime, time


@dataclass
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int

    @property
    def hl2(self) -> float:
        return (self.high + self.low) / 2

    @property
    def hlc3(self) -> float:
        return (self.high + self.low + self.close) / 3


@dataclass
class BookLevel:
    price: float
    quantity: int


@dataclass
class OrderBook:
    symbol: str
    timestamp: datetime
    bids: List[BookLevel] = field(default_factory=list)
    asks: List[BookLevel] = field(default_factory=list)

    @property
    def best_bid(self) -> Optional[float]:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Optional[float]:
        return self.asks[0].price if self.asks else None

    @property
    def spread(self) -> Optional[float]:
        if self.best_bid and self.best_ask:
            return self.best_ask - self.best_bid
        return None


@dataclass
class MarketSnapshot:
    """Full market state at a given moment."""
    nifty_spot: float
    nifty_change: float
    nifty_change_pct: float
    india_vix: float
    timestamp: datetime
    candles_5m: List[Candle] = field(default_factory=list)
    orderbooks: Dict[str, OrderBook] = field(default_factory=dict)


class SimulatedFeed:
    """
    Paper-trading market simulator.
    Generates realistic NSE-like tick data for backtesting and paper trading.
    Replace with DhanFeed(config.broker) for live trading.
    """

    BASE_NIFTY = 24_520.0
    BASE_VIX = 14.5

    def __init__(self):
        self.nifty_spot = self.BASE_NIFTY
        self.prev_close = self.BASE_NIFTY
        self.vix = self.BASE_VIX
        self._candles: List[Candle] = []
        self._tick_count = 0

    def _simulate_tick(self) -> float:
        """Random walk with slight mean-reversion."""
        drift = (self.BASE_NIFTY - self.nifty_spot) * 0.0001
        shock = random.gauss(drift, self.vix * 0.5)
        self.nifty_spot = max(self.nifty_spot + shock, self.nifty_spot * 0.95)
        return round(self.nifty_spot, 2)

    def _build_option_book(self, ce_or_pe: str, base_price: float) -> OrderBook:
        """Generates a 5-level option order book with realistic top-of-book depth."""
        bids, asks = [], []
        for i in range(5):
            # Realistic ladder steps so multi-rung pair sweeps & rejections occur
            spread_offset = i * 1.25
            bid_price = round(base_price - 0.35 - spread_offset + random.uniform(-0.1, 0.1), 2)
            ask_price = round(base_price + 0.35 + spread_offset + random.uniform(-0.1, 0.1), 2)
            # Top levels have tighter liquidity (2-5 lots), deeper levels thicker
            lot_mult = random.randint(2, 5) if i < 2 else random.randint(4, 12)
            bids.append(BookLevel(price=max(0.05, bid_price), quantity=lot_mult * 25))
            asks.append(BookLevel(price=max(0.05, ask_price), quantity=lot_mult * 25))

        bids.sort(key=lambda x: x.price, reverse=True)
        asks.sort(key=lambda x: x.price)

        return OrderBook(
            symbol=f"NIFTY {ce_or_pe}",
            timestamp=datetime.now(),
            bids=bids,
            asks=asks
        )

    def get_snapshot_sync(self) -> MarketSnapshot:
        """Synchronous snapshot generator (used by demos & sync backtests)."""
        self._simulate_tick()
        self._tick_count += 1

        change = self.nifty_spot - self.prev_close
        change_pct = (change / self.prev_close) * 100

        # Simulate option premiums based on spot around ATM
        atm_strike = round(self.nifty_spot / 50) * 50
        delta_move = self.nifty_spot - atm_strike
        ce_base = max(4.0, 22.0 + delta_move * 0.45 + random.uniform(-1.5, 1.5))
        pe_base = max(4.0, 22.0 - delta_move * 0.45 + random.uniform(-1.5, 1.5))

        return MarketSnapshot(
            nifty_spot=self.nifty_spot,
            nifty_change=round(change, 2),
            nifty_change_pct=round(change_pct, 2),
            india_vix=round(self.vix + random.uniform(-0.1, 0.1), 2),
            timestamp=datetime.now(),
            orderbooks={
                "CE": self._build_option_book("CE", ce_base),
                "PE": self._build_option_book("PE", pe_base),
            }
        )

    async def get_snapshot(self) -> MarketSnapshot:
        """Returns the current market snapshot (async for WebSocket compat)."""
        await asyncio.sleep(0.3)  # Simulate network latency
        return self.get_snapshot_sync()
