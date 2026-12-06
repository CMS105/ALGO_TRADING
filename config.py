"""
config.py — Unified configuration for NSE-QUANT Cash-Equity Multi-Agent Cockpit
and preserved Experimental Derivatives / CLI modules.
Main flow is strictly NSE Cash-Segment Equities (NO F&O); PAPER trading is default.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, List
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

LOG_DIR = os.path.join(BASE_DIR, "logs")
DATA_DIR = os.path.join(BASE_DIR, "data_store")
os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)


# Curated high-liquidity NSE Cash-Segment Equities (Strictly Equity / EQ series — NO F&O)
CASH_UNIVERSE: List[Dict[str, str]] = [
    {"symbol": "IDEA",       "name": "Vodafone Idea",          "sector": "Telecom"},
    {"symbol": "YESBANK",    "name": "Yes Bank",               "sector": "Banking"},
    {"symbol": "SUZLON",     "name": "Suzlon Energy",          "sector": "Renewables"},
    {"symbol": "NMDC",       "name": "NMDC Ltd",               "sector": "Metals"},
    {"symbol": "NHPC",       "name": "NHPC Ltd",               "sector": "Power"},
    {"symbol": "IRFC",       "name": "Indian Railway Fin",     "sector": "Railways"},
    {"symbol": "IDFCFIRSTB", "name": "IDFC First Bank",        "sector": "Banking"},
    {"symbol": "IREDA",      "name": "IREDA",                  "sector": "Finance"},
    {"symbol": "CANBK",      "name": "Canara Bank",            "sector": "PSU Bank"},
    {"symbol": "IOC",        "name": "Indian Oil Corp",        "sector": "Energy"},
    {"symbol": "PNB",        "name": "Punjab National Bank",   "sector": "PSU Bank"},
    {"symbol": "ASHOKLEY",   "name": "Ashok Leyland",          "sector": "Auto"},
    {"symbol": "TATASTEEL",  "name": "Tata Steel",             "sector": "Metals"},
    {"symbol": "SAIL",       "name": "Steel Authority",        "sector": "Metals"},
    {"symbol": "RVNL",       "name": "Rail Vikas Nigam",       "sector": "Railways"},
    {"symbol": "WIPRO",      "name": "Wipro Ltd",              "sector": "IT"},
    {"symbol": "ONGC",       "name": "Oil & Natural Gas",      "sector": "Energy"},
    {"symbol": "TMPV",       "name": "Tata Motors PV",         "sector": "Auto"},
    {"symbol": "POWERGRID",  "name": "Power Grid Corp",        "sector": "Power"},
    {"symbol": "BANKBARODA", "name": "Bank of Baroda",         "sector": "PSU Bank"},
    {"symbol": "ITC",        "name": "ITC Ltd",                "sector": "FMCG"},
    {"symbol": "NTPC",       "name": "NTPC Ltd",               "sector": "Power"},
    {"symbol": "TATAPOWER",  "name": "Tata Power",             "sector": "Power"},
    {"symbol": "FEDERALBNK", "name": "Federal Bank",           "sector": "Banking"},
    {"symbol": "ETERNAL",    "name": "Eternal (Zomato)",       "sector": "Consumer"},
    {"symbol": "COALINDIA",  "name": "Coal India Ltd",         "sector": "Energy"},
    {"symbol": "TMCV",       "name": "Tata Motors CV",         "sector": "Auto"},
    {"symbol": "BHEL",       "name": "Bharat Heavy Elec",      "sector": "Infra"},
    {"symbol": "BEL",        "name": "Bharat Electronics",     "sector": "Defence"},
    {"symbol": "SBIN",       "name": "State Bank of India",    "sector": "PSU Bank"},
    {"symbol": "HDFCBANK",   "name": "HDFC Bank",              "sector": "Banking"},
    {"symbol": "ICICIBANK",  "name": "ICICI Bank",             "sector": "Banking"},
    {"symbol": "AXISBANK",   "name": "Axis Bank",              "sector": "Banking"},
    {"symbol": "RELIANCE",   "name": "Reliance Industries",    "sector": "Energy"},
    {"symbol": "INFY",       "name": "Infosys Ltd",            "sector": "IT"},
    {"symbol": "SUNPHARMA",  "name": "Sun Pharma",             "sector": "Pharma"},
    {"symbol": "ADANIPORTS", "name": "Adani Ports",            "sector": "Infra"},
    {"symbol": "TCS",        "name": "Tata Consultancy Svcs",  "sector": "IT"},
    {"symbol": "LT",         "name": "Larsen & Toubro",        "sector": "Infra"},
    {"symbol": "HAL",        "name": "Hindustan Aeronautics",  "sector": "Defence"},
]

SYMBOL_TO_SECTOR: Dict[str, str] = {x["symbol"]: x["sector"] for x in CASH_UNIVERSE}
SYMBOL_TO_NAME: Dict[str, str] = {x["symbol"]: x["name"] for x in CASH_UNIVERSE}
SYMBOL_ALIASES: Dict[str, str] = {
    "RELIANCE INDUSTRIES": "RELIANCE",
    "TATA CONSULTANCY": "TCS",
    "HDFC BANK": "HDFCBANK",
    "INFOSYS": "INFY",
    "ICICI BANK": "ICICIBANK",
    "STATE BANK": "SBIN",
    "LARSEN": "LT",
    "L&T": "LT",
    "AXIS BANK": "AXISBANK",
    "TATA STEEL": "TATASTEEL",
    "TATA MOTORS": "TMPV",
    "ZOMATO": "ETERNAL",
    "ETERNAL": "ETERNAL",
    "VODAFONE IDEA": "IDEA",
    "YES BANK": "YESBANK",
    "IDFC FIRST": "IDFCFIRSTB",
    "CANARA BANK": "CANBK",
    "ASHOK LEYLAND": "ASHOKLEY",
    "INDIAN OIL": "IOC",
    "POWER GRID": "POWERGRID",
    "COAL INDIA": "COALINDIA",
    "FEDERAL BANK": "FEDERALBNK",
    "SUN PHARMA": "SUNPHARMA",
    "BHARAT ELECTRONICS": "BEL",
    "HINDUSTAN AERONAUTICS": "HAL",
    "RAIL VIKAS": "RVNL",
    "ADANI PORTS": "ADANIPORTS",
    "BANK OF BARODA": "BANKBARODA",
    "WIPRO": "WIPRO",
    "ITC": "ITC",
    "SUZLON": "SUZLON",
    "PUNJAB NATIONAL BANK": "PNB",
    "TATA POWER": "TATAPOWER",
    "IREDA": "IREDA",
}


@dataclass
class TradingConfig:
    ALLOW_LIVE_ORDERS: bool = os.getenv("ALLOW_LIVE_ORDERS", "false").strip().lower() == "true"
    TRADING_MODE: str = "LIVE_ARMED" if ALLOW_LIVE_ORDERS else os.getenv("TRADING_MODE", "DECISION_SUPPORT")
    AUTO_EXECUTE: bool = False  # Hard guard: decision-support only, no auto-execution
    SEGMENT: str = "NSE_CASH_EQ"
    CAPITAL_INR: float = float(os.getenv("CAPITAL_INR", "100000"))
    INTRADAY_LEVERAGE_X: float = float(os.getenv("INTRADAY_LEVERAGE_X", "5.0"))
    ASSISTANT_DEFAULT_CAPITAL_INR: float = float(os.getenv("ASSISTANT_DEFAULT_CAPITAL_INR", "10000"))
    MIN_STOCK_PRICE_INR: float = float(os.getenv("MIN_STOCK_PRICE_INR", "90.0"))
    MAX_AFFORDABLE_PICK_PRICE: float = float(os.getenv("MAX_AFFORDABLE_PICK_PRICE", "500"))
    MAX_RISK_PER_TRADE_PCT: float = float(os.getenv("MAX_RISK_PER_TRADE_PCT", "1.0"))
    DAILY_LOSS_CAP_PCT: float = float(os.getenv("DAILY_LOSS_CAP_PCT", "2.5"))
    MAX_TRADES_PER_DAY: int = int(os.getenv("MAX_TRADES_PER_DAY", "3"))
    MIN_PLANNER_RR: float = 2.0
    MAX_CHASE_ATR: float = 2.5
    MAX_COST_PCT_OF_PROFIT: float = 10.0

    # Market hour guards (IST HH:MM)
    MARKET_OPEN_BLOCK_END: str = "09:20"    # Block first 5 min (09:15 - 09:20)
    NO_NEW_ENTRY_AFTER: str = "14:45"       # Block entries after 2:45 PM
    FORCE_EXIT_ALERT_TIME: str = "15:10"    # Alert to exit before 3:20 PM broker MIS auto-squareoff

    # Scheduler windows
    NEWS_POLL_SECONDS: int = 300            # Every 5 min, 24x7
    TELEGRAM_PULSE_SECONDS: int = 300       # Continuous 5m AI/ML + Pattern Telegram update interval
    PLANNER_PREMARKET_IST: str = "08:30"
    DAILY_TOP_PICKS_IST: str = "09:10"      # Daily automated top intraday picks alert before open
    PLANNER_POSTMARKET_IST: str = "15:35"

    # Confluence thresholds
    MIN_AGREEING_FACTORS: int = 4           # >= 4 of 6 factors must agree

    # Backtest auto-disable thresholds
    MIN_BACKTEST_WIN_RATE_PCT: float = 42.0
    MIN_BACKTEST_EXPECTANCY_R: float = 0.15
    MAX_BACKTEST_DRAWDOWN_PCT: float = 18.0


@dataclass
class AlertConfig:
    NTFY_SERVER: str = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    NTFY_TOPIC: str = os.getenv("NTFY_TOPIC", "")
    RENDER_PUBLIC_URL: str = os.getenv("RENDER_EXTERNAL_URL", os.getenv("RENDER_PUBLIC_URL", ""))
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
    TELEGRAM_CHAT_ID2: str = os.getenv("TELEGRAM_CHAT_ID2", os.getenv("TELEGRAM_CHAT_ID_2", ""))
    TELEGRAM_CHAT_ID3: str = os.getenv("TELEGRAM_CHAT_ID3", os.getenv("TELEGRAM_CHAT_ID_3", ""))
    TELEGRAM_CHAT_IDS: str = os.getenv("TELEGRAM_CHAT_IDS", "")
    WHATSAPP_PROVIDER: str = os.getenv("WHATSAPP_PROVIDER", "NONE")  # NONE | CALLMEBOT | META_CLOUD

    def all_telegram_chat_ids(self) -> List[str]:
        """Collect all configured Telegram chat IDs (primary, comma-separated, TELEGRAM_CHAT_ID2/3, etc.)."""
        raw_parts = [
            self.TELEGRAM_CHAT_ID,
            self.TELEGRAM_CHAT_ID2,
            self.TELEGRAM_CHAT_ID3,
            self.TELEGRAM_CHAT_IDS,
        ]
        out: List[str] = []
        seen = set()
        for chunk in raw_parts:
            for item in str(chunk or "").replace(";", ",").replace(" ", ",").split(","):
                cid = item.strip()
                if cid and cid not in seen:
                    seen.add(cid)
                    out.append(cid)
        return out
    WHATSAPP_PHONE: str = os.getenv("WHATSAPP_PHONE", "")
    WHATSAPP_API_KEY: str = os.getenv("WHATSAPP_API_KEY", "")
    WHATSAPP_CLOUD_TOKEN: str = os.getenv("WHATSAPP_CLOUD_TOKEN", "")
    WHATSAPP_PHONE_NUMBER_ID: str = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")


@dataclass
class AIConfig:
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")


@dataclass
class AppConfig:
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8765"))
    DB_PATH: str = os.getenv("DB_PATH", os.path.join(DATA_DIR, "nse_assistant.db"))
    trading: TradingConfig = field(default_factory=TradingConfig)
    alerts: AlertConfig = field(default_factory=AlertConfig)
    ai: AIConfig = field(default_factory=AIConfig)


settings = AppConfig()


# ═══════════════════════════════════════════════════════════════════════════
# Preserved Legacy CLI / Experimental Derivatives Configuration (Off by Default)
# ═══════════════════════════════════════════════════════════════════════════

@dataclass
class BrokerConfig:
    CLIENT_ID: str = os.getenv("CLIENT_ID", "DEMO_CLIENT")
    ACCESS_TOKEN: str = os.getenv("ACCESS_TOKEN", "DEMO_TOKEN")
    BROKER: str = os.getenv("BROKER", "SIMULATION")


@dataclass
class InstrumentConfig:
    INDEX: str = "NIFTY"
    LOT_SIZE: int = 25
    EXPIRY_DAY: str = "THURSDAY"
    EXPIRY_SCHEDULE: dict = field(default_factory=lambda: {
        "MONDAY": "MIDCPNIFTY",
        "TUESDAY": "FINNIFTY",
        "WEDNESDAY": "BANKNIFTY",
        "THURSDAY": "NIFTY",
        "FRIDAY": "SENSEX",
    })
    STOCK_UNIVERSE: List[str] = field(default_factory=lambda: [x["symbol"] for x in CASH_UNIVERSE[:10]])


@dataclass
class StrategyConfig:
    ORB_MINUTES: int = 30
    SIGNAL_START: str = "09:45"
    SIGNAL_END: str = "13:30"
    SQUAREOFF_TIME: str = "15:10"
    MAX_PAIR_PREMIUM: float = 50.0
    MIN_LOCKED_PROFIT: float = 3.5
    MAX_LOTS_PER_LEG: int = 10
    EMA_FAST: int = 9
    EMA_SLOW: int = 21
    VWAP_ANCHOR: str = "DAY_OPEN"
    SUPERTREND_PERIOD: int = 10
    SUPERTREND_MULT: float = 3.0
    RSI_PERIOD: int = 14
    RSI_LONG_MIN: float = 50.0
    RSI_SHORT_MAX: float = 50.0
    ATR_PERIOD: int = 14
    VOLUME_MULT: float = 1.5
    SHRINKAGE_K: float = 15.0
    BASE_TREND_PROB: float = 0.35


@dataclass
class RiskConfig:
    MAX_DAILY_LOSS: float = 7_000.0
    MAX_DAILY_PROFIT_TARGET: float = 15_000.0
    MAX_OPEN_POSITIONS: int = 3
    RISK_PER_TRADE_PCT: float = 0.01
    CAPITAL: float = settings.trading.CAPITAL_INR
    BROKERAGE_PER_LOT: float = 0.0
    STT_AND_CHARGES_PER_LOT: float = 9.0

    @property
    def max_risk_per_trade(self) -> float:
        return self.CAPITAL * self.RISK_PER_TRADE_PCT


broker = BrokerConfig()
instrument = InstrumentConfig()
strategy = StrategyConfig()
risk = RiskConfig()
