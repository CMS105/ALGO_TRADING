"""
config.py — Unified configuration for NSE-QUANT Cash-Equity Multi-Agent Cockpit
and preserved Experimental Derivatives / CLI modules.
Main flow is strictly NSE Cash-Segment Equities (NO F&O); PAPER trading is default.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, List, Tuple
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
    MAX_AFFORDABLE_PICK_PRICE: float = float(os.getenv("MAX_AFFORDABLE_PICK_PRICE", "500"))
    MAX_RISK_PER_TRADE_PCT: float = float(os.getenv("MAX_RISK_PER_TRADE_PCT", "1.25"))
    MAX_POSITION_PCT: float = float(os.getenv("MAX_POSITION_PCT", "25.0"))
    MAX_CONCURRENT_POSITIONS: int = int(os.getenv("MAX_CONCURRENT_POSITIONS", "3"))
    MIN_ORDER_QTY: int = int(os.getenv("MIN_ORDER_QTY", "10"))
    MIN_NOTIONAL_INR: float = float(os.getenv("MIN_NOTIONAL_INR", "5000.0"))
    MIN_STOCK_PRICE_INR: float = float(os.getenv("MIN_STOCK_PRICE_INR", "50.0"))
    MIN_AVG_TURNOVER_INR: float = float(os.getenv("MIN_AVG_TURNOVER_INR", "50000000.0"))
    MIN_STOP_PCT: float = float(os.getenv("MIN_STOP_PCT", "0.5"))
    DAILY_LOSS_CAP_PCT: float = float(os.getenv("DAILY_LOSS_CAP_PCT", "3.0"))
    MAX_TRADES_PER_DAY: int = int(os.getenv("MAX_TRADES_PER_DAY", "3"))
    PAPER_COOLDOWN_LOSSES_LIMIT: int = int(os.getenv("PAPER_COOLDOWN_LOSSES_LIMIT", os.getenv("COOLDOWN_LOSSES_LIMIT", "3")))
    PAPER_MAX_PENDING_BARS: int = int(os.getenv("PAPER_MAX_PENDING_BARS", "3"))
    LIVE_VALIDATION_INTERVAL_MINUTES: int = int(os.getenv("LIVE_VALIDATION_INTERVAL_MINUTES", "5"))
    PAPER_MULTI_TIMEFRAME: bool = os.getenv("PAPER_MULTI_TIMEFRAME", "false").strip().lower() in ("1", "true", "yes")
    MIN_PLANNER_RR: float = float(os.getenv("MIN_PLANNER_RR", "2.0"))
    DEFAULT_TARGET_RR: float = float(os.getenv("DEFAULT_TARGET_RR", "2.15"))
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
    NTFY_ENABLED: bool = os.getenv("NTFY_ENABLED", "true").strip().lower() in ("1", "true", "yes")
    NTFY_SERVER: str = os.getenv("NTFY_SERVER", "https://ntfy.sh").rstrip("/")
    NTFY_TOPIC: str = os.getenv("NTFY_TOPIC", "")
    RENDER_PUBLIC_URL: str = os.getenv("RENDER_EXTERNAL_URL", os.getenv("RENDER_PUBLIC_URL", ""))
    TELEGRAM_ENABLED: bool = os.getenv("TELEGRAM_ENABLED", "true").strip().lower() in ("1", "true", "yes")
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
    TELEGRAM_CHAT_ID2: str = os.getenv("TELEGRAM_CHAT_ID2", os.getenv("TELEGRAM_CHAT_ID_2", ""))
    TELEGRAM_CHAT_ID3: str = os.getenv("TELEGRAM_CHAT_ID3", os.getenv("TELEGRAM_CHAT_ID_3", ""))
    TELEGRAM_CHAT_IDS: str = os.getenv("TELEGRAM_CHAT_IDS", "")
    TELEGRAM_ALLOWED_CHAT_IDS: str = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "")
    TELEGRAM_WEBHOOK_SECRET: str = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
    TELEGRAM_ALERT_COOLDOWN_SECONDS: int = int(os.getenv("TELEGRAM_ALERT_COOLDOWN_SECONDS", "300"))
    USER_POSITION_PULSE_SECONDS: int = int(os.getenv("USER_POSITION_PULSE_SECONDS", "5"))
    ALERT_DEDUP_TTL_SECONDS: int = int(os.getenv("ALERT_DEDUP_TTL_SECONDS", "900"))
    ALERT_MAX_RETRIES: int = int(os.getenv("ALERT_MAX_RETRIES", "2"))

    # Official Meta WhatsApp Business Platform Cloud API (safe defaults: disabled & ₹0 paid budget)
    WHATSAPP_ENABLED: bool = os.getenv("WHATSAPP_ENABLED", "false").strip().lower() in ("1", "true", "yes")
    WHATSAPP_ACCESS_TOKEN: str = os.getenv("WHATSAPP_ACCESS_TOKEN", "")
    WHATSAPP_PHONE_NUMBER_ID: str = os.getenv("WHATSAPP_PHONE_NUMBER_ID", "")
    WHATSAPP_BUSINESS_ACCOUNT_ID: str = os.getenv("WHATSAPP_BUSINESS_ACCOUNT_ID", "")
    WHATSAPP_APP_SECRET: str = os.getenv("WHATSAPP_APP_SECRET", "")
    WHATSAPP_WEBHOOK_VERIFY_TOKEN: str = os.getenv("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "")
    WHATSAPP_API_VERSION: str = os.getenv("WHATSAPP_API_VERSION", "v21.0")
    WHATSAPP_RECIPIENTS: str = os.getenv("WHATSAPP_RECIPIENTS", "")
    WHATSAPP_PAID_MESSAGES_ALLOWED: bool = os.getenv("WHATSAPP_PAID_MESSAGES_ALLOWED", "false").strip().lower() in ("1", "true", "yes")
    WHATSAPP_MONTHLY_BUDGET_INR: float = float(os.getenv("WHATSAPP_MONTHLY_BUDGET_INR", "0"))
    WHATSAPP_MONTHLY_FREE_SERVICE_QUOTA: int = int(os.getenv("WHATSAPP_MONTHLY_FREE_SERVICE_QUOTA", "1000"))
    WHATSAPP_ESTIMATED_MSG_COST_INR: float = float(os.getenv("WHATSAPP_ESTIMATED_MSG_COST_INR", "0.80"))
    WHATSAPP_RATE_LIMIT_PER_MINUTE: int = int(os.getenv("WHATSAPP_RATE_LIMIT_PER_MINUTE", "10"))
    WHATSAPP_TEMPLATE_NAME: str = os.getenv("WHATSAPP_TEMPLATE_NAME", "")
    WHATSAPP_TEMPLATE_LANG: str = os.getenv("WHATSAPP_TEMPLATE_LANG", "en_IN")
    WHATSAPP_TOP3_ONLY: bool = os.getenv("WHATSAPP_TOP3_ONLY", "true").strip().lower() in ("1", "true", "yes")
    WHATSAPP_TOP3_COOLDOWN_SECONDS: int = int(os.getenv("WHATSAPP_TOP3_COOLDOWN_SECONDS", "1800"))
    # Preserved fields kept inert so deprecated unofficial CallMeBot configs never activate
    WHATSAPP_PROVIDER: str = "NONE"
    WHATSAPP_PHONE: str = ""
    WHATSAPP_API_KEY: str = ""
    WHATSAPP_CLOUD_TOKEN: str = ""
    WHATSAPP_CLOUD_PHONE_NUMBER_ID: str = ""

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

    def allowed_telegram_chat_ids(self) -> List[str]:
        """Authorized Telegram sender chat IDs (TELEGRAM_ALLOWED_CHAT_IDS or all configured chat IDs)."""
        raw_allow = (self.TELEGRAM_ALLOWED_CHAT_IDS or "").strip()
        if not raw_allow:
            return self.all_telegram_chat_ids()
        out: List[str] = []
        seen = set()
        for item in raw_allow.replace(";", ",").replace(" ", ",").split(","):
            cid = item.strip()
            if cid and cid not in seen:
                seen.add(cid)
                out.append(cid)
        return out

    def allowed_whatsapp_recipients(self) -> List[str]:
        """Parse & normalize E.164 recipient digits from WHATSAPP_RECIPIENTS."""
        out: List[str] = []
        seen = set()
        for item in str(self.WHATSAPP_RECIPIENTS or "").replace(";", ",").replace(" ", ",").split(","):
            digits = "".join(ch for ch in item.strip() if ch.isdigit())
            if 10 <= len(digits) <= 15 and digits not in seen:
                seen.add(digits)
                out.append(digits)
        return out


@dataclass
class AIConfig:
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen")


@dataclass
class MarketSessionConfig:
    TIMEZONE: str = os.getenv("MARKET_TIMEZONE", "Asia/Kolkata")
    PRE_OPEN_START: str = os.getenv("MARKET_PRE_OPEN_START", "08:30")
    CALL_AUCTION_START: str = os.getenv("MARKET_CALL_AUCTION_START", "09:00")
    REGULAR_OPEN: str = os.getenv("MARKET_REGULAR_OPEN", "09:15")
    REGULAR_CLOSE: str = os.getenv("MARKET_REGULAR_CLOSE", "15:30")
    POST_MARKET_END: str = os.getenv("MARKET_POST_MARKET_END", "16:30")
    CALENDAR_FILE: str = os.getenv(
        "MARKET_CALENDAR_FILE",
        os.path.join(BASE_DIR, "core", "market_calendar_data.json"),
    )
    SUPPORTED_EXCHANGES: Tuple[str, ...] = ("NSE", "BSE")
    FETCH_LIVE_NSE_HOLIDAYS: bool = os.getenv("MARKET_FETCH_LIVE_HOLIDAYS", "false").lower() in ("1", "true", "yes")


@dataclass
class BacktestConfig:
    DEFAULT_EXCHANGE: str = os.getenv("BACKTEST_EXCHANGE", "NSE")
    DEFAULT_SEGMENT_MODE: str = os.getenv("BACKTEST_SEGMENT_MODE", "INTRADAY")
    INITIAL_CAPITAL_INR: float = float(os.getenv("BACKTEST_CAPITAL_INR", "100000"))
    RISK_PER_TRADE_PCT: float = float(os.getenv("BACKTEST_RISK_PCT", "1.25"))
    MAX_HOLDING_MINUTES: int = int(os.getenv("BACKTEST_MAX_HOLDING_MINUTES", "50"))
    MIN_BARS_REQUIRED: int = int(os.getenv("BACKTEST_MIN_BARS", "60"))
    MIN_STATISTICAL_SAMPLE: int = int(os.getenv("BACKTEST_MIN_SAMPLE", "100"))
    STRATEGY_AUTO_DISABLE_ENABLED: bool = os.getenv("STRATEGY_AUTO_DISABLE_ENABLED", "false").strip().lower() in ("1", "true", "yes")
    SLIPPAGE_BPS_PER_SIDE: float = float(os.getenv("BACKTEST_SLIPPAGE_BPS", "5.0"))


@dataclass
class DatabaseConfig:
    ENV: str = os.getenv("APP_ENV", os.getenv("ENV", "development")).strip().lower()
    DATABASE_URL: str = os.getenv("DATABASE_URL", "").strip()
    CONNECT_TIMEOUT_SEC: int = int(os.getenv("DB_CONNECT_TIMEOUT_SEC", "10"))


@dataclass
class WorkerConfig:
    SERVICE_ROLE: str = os.getenv("SERVICE_ROLE", "api").strip().lower()  # api | worker | scheduler | monolith
    ENABLE_EMBEDDED_WORKERS: bool = os.getenv("ENABLE_EMBEDDED_WORKERS", "false").strip().lower() in ("1", "true", "yes")
    WORKER_ID: str = os.getenv("WORKER_ID", f"worker-{os.getpid()}")
    POLL_INTERVAL_SECONDS: int = int(os.getenv("WORKER_POLL_INTERVAL_SECONDS", "5"))
    HEARTBEAT_INTERVAL_SECONDS: int = int(os.getenv("HEARTBEAT_INTERVAL_SECONDS", "15"))
    STUCK_JOB_TIMEOUT_SECONDS: int = int(os.getenv("STUCK_JOB_TIMEOUT_SECONDS", "180"))
    STALE_HEARTBEAT_SECONDS: int = int(os.getenv("STALE_HEARTBEAT_SECONDS", "60"))
    RL_INFERENCE_REMOTE: bool = os.getenv("RL_INFERENCE_REMOTE", "false").strip().lower() in ("1", "true", "yes")
    RL_INFERENCE_TIMEOUT_SECONDS: float = float(os.getenv("RL_INFERENCE_TIMEOUT_SECONDS", "6"))
    RL_ARTIFACT_DIR: str = os.getenv("RL_ARTIFACT_DIR", os.path.join(DATA_DIR, "rl_models"))
    RL_MIN_EXPERIENCES_FOR_TRAIN: int = int(os.getenv("RL_MIN_EXPERIENCES_FOR_TRAIN", "300"))
    RL_MIN_OOS_TRADES: int = int(os.getenv("RL_MIN_OOS_TRADES", "100"))
    RL_PROMOTION_COST_MULT: float = float(os.getenv("RL_PROMOTION_COST_MULT", "2.0"))
    RL_DEV_OVERRIDE: bool = os.getenv("DEV_OVERRIDE_RL_TRAIN", "false").strip().lower() in ("1", "true", "yes")
    VALIDATION_MAX_SYMBOLS: int = int(os.getenv("VALIDATION_MAX_SYMBOLS", "12"))
    VALIDATION_BSE_MAX_SYMBOLS: int = int(os.getenv("VALIDATION_BSE_MAX_SYMBOLS", "4"))
    MAX_JOB_RETRIES: int = int(os.getenv("MAX_JOB_RETRIES", "3"))
    RETRY_BACKOFF_BASE_SECONDS: int = int(os.getenv("RETRY_BACKOFF_BASE_SECONDS", "15"))


@dataclass
class AppConfig:
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8765"))
    DB_PATH: str = os.getenv("DB_PATH", os.path.join(DATA_DIR, "nse_assistant.db"))
    API_AUTH_TOKEN: str = os.getenv("DHANVIX_API_TOKEN", os.getenv("API_AUTH_TOKEN", "")).strip()
    trading: TradingConfig = field(default_factory=TradingConfig)
    alerts: AlertConfig = field(default_factory=AlertConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    market: MarketSessionConfig = field(default_factory=MarketSessionConfig)
    backtest: BacktestConfig = field(default_factory=BacktestConfig)
    db: DatabaseConfig = field(default_factory=DatabaseConfig)
    worker: WorkerConfig = field(default_factory=WorkerConfig)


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
    RISK_PER_TRADE_PCT: float = 0.0125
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
