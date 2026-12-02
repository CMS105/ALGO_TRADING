"""
core/models.py — Structured dataclasses shared across all 8 agents, adapters, and FastAPI UI.
Every agent returns a typed output carrying explicit confidence (0-100), log notes, and rationale.
"""

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional


@dataclass
class AgentResult:
    agent_name: str
    symbol: str
    confidence: int          # Clamped 0..100
    bias: str                # BULLISH | BEARISH | NEUTRAL | APPROVED | VETOED
    summary: str
    reasons: List[str] = field(default_factory=list)
    data: Dict[str, Any] = field(default_factory=dict)
    timestamp_ist: str = ""

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["confidence"] = max(0, min(100, int(self.confidence)))
        return d


@dataclass
class NewsItem:
    uid: str
    title: str
    source: str
    link: str
    published_ist: str
    ts_epoch: float
    tickers: List[str]
    event_type: str          # earnings | order_win | block_deal | rating_change | sebi_action | promoter_pledge | fund_raise | management_change | global_cue | general
    sentiment: str           # BULLISH | BEARISH | NEUTRAL
    strength: int            # 1..5
    reason: str              # One-line reason

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class WatchlistPlanItem:
    rank: int
    symbol: str
    sector: str
    bias: str                # LONG | SHORT
    entry_zone_low: float
    entry_zone_high: float
    stop_loss: float
    target_1: float
    target_2: float
    risk_reward: float       # Always >= 2.0
    position_size_shares: int
    capital_required: float
    risk_amount_inr: float
    volume_ratio_20d: float
    global_cue_note: str
    news_tags: List[str]
    invalidation: str
    confidence: int          # 0..100
    open_price: float = 0.0
    gap_pct: float = 0.0
    gap_status: str = "PENDING_0915"  # PENDING_0915 | VALID_0915 | INVALIDATED_GAP
    gap_note: str = "Awaiting 09:15 IST opening verification"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PatternDetection:
    name: str
    direction: str           # BULLISH | BEARISH | NEUTRAL
    confidence: int          # 0..100
    trigger_price: float
    target_price: float
    stop_price: float
    start_idx: int
    end_idx: int
    note: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SMCZone:
    kind: str                # OB | FVG | BREAKER | LIQUIDITY_SWEEP | BOS | CHOCH | PREMIUM | DISCOUNT
    direction: str           # BULLISH | BEARISH | NEUTRAL
    low: float
    high: float
    start_idx: int
    end_idx: int
    label: str
    mitigated: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RiskVerdict:
    approved: bool
    confidence: int
    veto_reasons: List[str]
    warnings: List[str]
    position_size_shares: int
    risk_amount_inr: float
    estimated_brokerage_taxes: float
    expected_profit_inr: float
    cost_pct_of_profit: float
    trailing_rules: List[str]
    force_exit_alert: bool = False
    daily_locked: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
