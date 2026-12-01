"""
config.py — Central configuration for NSE Intraday Quant Pair Ladder Bot
Adjust ALL parameters here. Never hardcode in strategy files.
"""

import os
from dataclasses import dataclass, field
from typing import List
from dotenv import load_dotenv

load_dotenv()


@dataclass
class BrokerConfig:
    # ─────────────────────────────────────────────
    # Set these in your .env file, never in code
    # ─────────────────────────────────────────────
    CLIENT_ID: str = os.getenv("CLIENT_ID", "DEMO_CLIENT")
    ACCESS_TOKEN: str = os.getenv("ACCESS_TOKEN", "DEMO_TOKEN")
    BROKER: str = os.getenv("BROKER", "SIMULATION")  # DHAN | SHOONYA | ZERODHA | SIMULATION


@dataclass
class InstrumentConfig:
    INDEX: str = "NIFTY"           # NIFTY | BANKNIFTY | FINNIFTY | MIDCPNIFTY | SENSEX
    LOT_SIZE: int = 25             # Nifty=25, BankNifty=15, FinNifty=40, Sensex=20
    EXPIRY_DAY: str = "THURSDAY"   # Day of weekly expiry for chosen index

    # 0DTE expiry schedule (runs strategy on expiry day of respective index)
    EXPIRY_SCHEDULE: dict = field(default_factory=lambda: {
        "MONDAY":    "MIDCPNIFTY",
        "TUESDAY":   "FINNIFTY",
        "WEDNESDAY": "BANKNIFTY",
        "THURSDAY":  "NIFTY",
        "FRIDAY":    "SENSEX",
    })

    # Stock universe for cash/futures ladder (high liquidity only)
    STOCK_UNIVERSE: List[str] = field(default_factory=lambda: [
        "RELIANCE", "HDFCBANK", "INFY", "TCS",
        "ICICIBANK", "TATASTEEL", "SBIN", "AXISBANK",
        "WIPRO", "BAJFINANCE"
    ])


@dataclass
class StrategyConfig:
    # ─── Opening Range Breakout ───
    ORB_MINUTES: int = 30          # 09:15 to 09:45 AM defines the opening range
    SIGNAL_START: str = "09:45"   # Earliest entry time
    SIGNAL_END: str = "13:30"     # Last entry — no new trades after this
    SQUAREOFF_TIME: str = "15:10" # Hard auto square-off time (before broker MIS cutoff)

    # ─── Pair Ladder Thresholds (for Options) ───
    MAX_PAIR_PREMIUM: float = 50.0   # Max combined CE + PE premium (₹) to lock a pair
    MIN_LOCKED_PROFIT: float = 3.5   # Minimum ₹ profit per pair after fees to execute
    MAX_LOTS_PER_LEG: int = 10       # Max lots for any single leg

    # ─── Indicator Settings ───
    EMA_FAST: int = 9
    EMA_SLOW: int = 21
    VWAP_ANCHOR: str = "DAY_OPEN"    # DAY_OPEN | PREV_CLOSE | SWING_LOW
    SUPERTREND_PERIOD: int = 10
    SUPERTREND_MULT: float = 3.0
    RSI_PERIOD: int = 14
    RSI_LONG_MIN: float = 50.0       # RSI must be > 50 for longs
    RSI_SHORT_MAX: float = 50.0      # RSI must be < 50 for shorts
    ATR_PERIOD: int = 14
    VOLUME_MULT: float = 1.5         # Breakout volume must be > 1.5x 20-bar average

    # ─── Bayesian Shrinkage (Residual Engine) ───
    SHRINKAGE_K: float = 15.0        # Weight on the prior (higher = more conservative)
    BASE_TREND_PROB: float = 0.35    # Long-run probability of 2:30 PM gamma breakout


@dataclass
class RiskConfig:
    MAX_DAILY_LOSS: float = 7_000.0        # Circuit breaker (₹) — halt all trading
    MAX_DAILY_PROFIT_TARGET: float = 15_000.0  # Lock profits, stop trading
    MAX_OPEN_POSITIONS: int = 3            # Max concurrent trades
    RISK_PER_TRADE_PCT: float = 0.02       # 2% of capital at risk per trade
    CAPITAL: float = 200_000.0            # Total allocated capital (₹2 Lakh)
    BROKERAGE_PER_LOT: float = 0.0        # ₹0 for Shoonya, ₹20 for Dhan/Zerodha
    STT_AND_CHARGES_PER_LOT: float = 9.0  # Realistic NSE charges estimate

    # ─── Position Sizing ───
    @property
    def max_risk_per_trade(self) -> float:
        return self.CAPITAL * self.RISK_PER_TRADE_PCT


# ─── Singleton Config ───────────────────────────────────────────────
broker = BrokerConfig()
instrument = InstrumentConfig()
strategy = StrategyConfig()
risk = RiskConfig()
