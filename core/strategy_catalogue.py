"""
core/strategy_catalogue.py — Canonical 12-Setup Indian Intraday Strategy Research Catalogue
(Reference: Indian Intraday Traders Strategy Research, December 2026) and lifecycle governance.

Every setup is treated strictly as an empirical hypothesis requiring chronological
out-of-sample validation after transaction costs & slippage before operator approval.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class StrategyLifecycleStatus(str, Enum):
    RESEARCH = "RESEARCH"
    IMPLEMENTED = "IMPLEMENTED"
    BACKTESTING = "BACKTESTING"
    VALIDATING = "VALIDATING"
    SHADOW_TESTING = "SHADOW_TESTING"
    APPROVED = "APPROVED"
    DISABLED = "DISABLED"
    DATA_UNAVAILABLE = "DATA_UNAVAILABLE"


class ExitVariant(str, Enum):
    VARIANT_A_SINGLE_TARGET = "VARIANT_A_SINGLE_TARGET"   # 100% exit at T1 / SL
    VARIANT_B_PARTIAL_1R_BE = "VARIANT_B_PARTIAL_1R_BE"   # 50% book at +1R, SL->BE, trail rest
    VARIANT_C_ATR_TRAIL = "VARIANT_C_ATR_TRAIL"           # 1.5x ATR trailing exit


class SessionBucket(str, Enum):
    OPENING = "OPENING"          # 09:15 - 09:59 IST
    MORNING = "MORNING"          # 10:00 - 11:59 IST
    MIDDAY = "MIDDAY"            # 12:00 - 13:59 IST
    CLOSING = "CLOSING"          # 14:00 - 15:30 IST
    OFF_SESSION = "OFF_SESSION"


@dataclass(frozen=True)
class StrategyCatalogueEntry:
    strategy_id: str
    catalogue_number: Optional[int]
    name: str
    version: str
    research_source: str
    evidence_quality: str
    priority: int
    supported_timeframes: tuple[str, ...]
    intended_regime: str
    allowed_sessions: tuple[str, ...]
    initial_lifecycle_status: str
    implemented: bool
    requires_index_benchmark: bool = False
    requires_market_profile: bool = False
    requires_order_book_l2: bool = False
    min_rr: float = 2.0
    notes: str = ""
    entry_rules_summary: str = ""
    invalidation_summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


STRATEGY_RESEARCH_CATALOGUE: List[StrategyCatalogueEntry] = [
    StrategyCatalogueEntry(
        strategy_id="STRAT_01_RS_NIFTY",
        catalogue_number=1,
        name="Relative Strength / Weakness vs Nifty",
        version="1.0.0",
        research_source="Indian Intraday Research (G. Bharadwaj)",
        evidence_quality="PRACTITIONER_HYPOTHESIS_UNVERIFIED",
        priority=1,
        supported_timeframes=("5m", "15m"),
        intended_regime="TRENDING_UP / TRENDING_DOWN",
        allowed_sessions=("OPENING", "MORNING", "MIDDAY"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        requires_index_benchmark=True,
        notes="Requires benchmark alignment (Nifty for NSE; documented benchmark for BSE) plus liquidity filter.",
        entry_rules_summary="Break of short-term high/low when rolling 5m/15m stock return outperforms rising (or underperforms falling) index.",
        invalidation_summary="Index diverges against trade side or price closes back inside pre-breakout range.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_02_DAY_HL_BREACH",
        catalogue_number=2,
        name="Day High/Low Breach with Index Agreement",
        version="1.0.0",
        research_source="Indian Intraday Research Catalogue",
        evidence_quality="PRACTITIONER_HYPOTHESIS_UNVERIFIED",
        priority=2,
        supported_timeframes=("5m", "15m"),
        intended_regime="TRENDING_UP / TRENDING_DOWN",
        allowed_sessions=("MORNING", "MIDDAY", "CLOSING"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        requires_index_benchmark=True,
        notes="Avoids late >2 ATR chasing and invalidates immediately if price re-enters session range.",
        entry_rules_summary="Close breaks prior session High/Low with index agreement and relative volume expansion.",
        invalidation_summary="Reversal close back inside broken session high/low range.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_03_5EMA_ALERT",
        catalogue_number=3,
        name="5 EMA Alert-Candle Strategy",
        version="1.0.0",
        research_source="Subasish Pani community-derived summaries",
        evidence_quality="COMMUNITY_DERIVED_UNVERIFIED",
        priority=3,
        supported_timeframes=("5m", "15m"),
        intended_regime="RANGING / OVEREXTENDED_PULLBACK",
        allowed_sessions=("OPENING", "MORNING", "MIDDAY"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        min_rr=2.0,
        notes="Community-derived rule; original research mentions a 1:3 target, DHANVIX applies its standard 2.15R target. Evaluate 5m and 15m separately; carry forward alert candle safely.",
        entry_rules_summary="Candle strictly above EMA5 waits for low break (SHORT); candle strictly below EMA5 waits for high break (LONG).",
        invalidation_summary="Trigger opposite extreme breached before entry or stop-loss at alert candle opposite extreme hit.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_04_INSIDE_CANDLE",
        catalogue_number=4,
        name="Inside-Candle Breakout",
        version="1.0.0",
        research_source="Indian Intraday Research Catalogue",
        evidence_quality="PRACTITIONER_HYPOTHESIS_UNVERIFIED",
        priority=4,
        supported_timeframes=("15m", "5m"),
        intended_regime="RANGING / CONSOLIDATION_BREAKOUT",
        allowed_sessions=("OPENING", "MORNING", "MIDDAY"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        notes="Prioritise 15m liquid equities; stop placed at opposite end of inside candle; tracks mother-bar breakout & index filter.",
        entry_rules_summary="Inside candle contained inside mother candle High/Low; enter on inside-bar boundary breakout.",
        invalidation_summary="Break of opposite inside-candle extreme.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_05_POST_1230_CONSOL",
        catalogue_number=5,
        name="Post-12:30 Consolidation Breakout",
        version="1.0.0",
        research_source="Pani-related summaries",
        evidence_quality="COMMUNITY_DERIVED_UNVERIFIED",
        priority=5,
        supported_timeframes=("5m", "15m"),
        intended_regime="RANGING -> AFTERNOON_TREND",
        allowed_sessions=("MIDDAY", "CLOSING"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        notes="Detects post-12:30 IST tight consolidation breakout with configurable half-size initial exposure.",
        entry_rules_summary="Post-12:30 IST tight consolidation box breaks out on volume expansion and directional alignment.",
        invalidation_summary="Price re-enters consolidation box below stop.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_06_15M_ORB",
        catalogue_number=6,
        name="15-Minute Opening Range Breakout",
        version="1.0.0",
        research_source="Indian Intraday Research (Vendor NIFTY study cautionary note)",
        evidence_quality="EMPIRICALLY_CHALLENGED_NEEDS_TREND_FILTER",
        priority=6,
        supported_timeframes=("5m", "15m"),
        intended_regime="TREND_DAY_EXPANSION",
        allowed_sessions=("OPENING", "MORNING"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        notes="Unfiltered NIFTY futures study showed negative net return after costs; test filtered vs unfiltered trend-day variants separately; time exit <= 15:15 IST.",
        entry_rules_summary="Completed 09:15-09:30 IST OR high/low breakout with optional trend-day filter (gap/width/volume/index/regime).",
        invalidation_summary="Break of opposite opening-range boundary or failed breakout close back inside OR.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_07_FULL_GAP_ORB",
        catalogue_number=7,
        name="Full-Gap Opening Range Breakout",
        version="1.0.0",
        research_source="Indian Intraday Research Catalogue",
        evidence_quality="PRACTITIONER_HYPOTHESIS_UNVERIFIED",
        priority=7,
        supported_timeframes=("5m", "15m"),
        intended_regime="GAP_CONTINUATION",
        allowed_sessions=("OPENING", "MORNING"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        notes="Day open strictly outside PDH/PDL; evaluates OR breakout in gap direction and tracks gap-fill invalidation.",
        entry_rules_summary="Open > PDH or Open < PDL followed by 09:30 OR breakout in gap direction.",
        invalidation_summary="Price fills gap back inside previous day range.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_08_LAST_HOUR_MOM",
        catalogue_number=8,
        name="Last-Hour / Closing Momentum",
        version="1.0.0",
        research_source="Ashwani Gujral technique notes (intraday adaptation)",
        evidence_quality="PRACTITIONER_HYPOTHESIS_UNVERIFIED",
        priority=8,
        supported_timeframes=("5m", "15m"),
        intended_regime="TRENDING_UP / TRENDING_DOWN",
        allowed_sessions=("CLOSING",),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        notes="Intraday-only same-session closing momentum before 14:45 cutoff / 15:10 MIS exit; overnight carry strictly excluded.",
        entry_rules_summary="Sustained late-session trend aligned with VWAP/EMA9 and volume liquidity with same-day exit.",
        invalidation_summary="VWAP/EMA reversal or mandatory intraday MIS close before 15:10 IST.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_09_MARKET_PROFILE",
        catalogue_number=9,
        name="Market Profile / Value-Area Trading",
        version="1.0.0",
        research_source="Indian Intraday Research (Jay Chandran)",
        evidence_quality="REQUIRES_EXTERNAL_MARKET_PROFILE_DATA",
        priority=9,
        supported_timeframes=("5m", "15m"),
        intended_regime="MEAN_REVERSION / VALUE_AREA_REJECTION",
        allowed_sessions=("MORNING", "MIDDAY"),
        initial_lifecycle_status=StrategyLifecycleStatus.DATA_UNAVAILABLE.value,
        implemented=True,
        requires_market_profile=True,
        notes="Remains DATA_UNAVAILABLE/DISABLED unless verified Market Profile VAH/VAL levels are supplied; never fabricates TPO levels.",
        entry_rules_summary="Rejection/reclaim at verified VAH/VAL aligned with prior-day levels; partial profit near 1R + trailing stop.",
        invalidation_summary="Acceptance inside/beyond broken value area without rejection.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_10_MW_REVERSAL",
        catalogue_number=10,
        name="M and W Reversal Patterns",
        version="1.0.0",
        research_source="Pani-related summaries",
        evidence_quality="COMMUNITY_DERIVED_UNVERIFIED",
        priority=10,
        supported_timeframes=("5m", "15m"),
        intended_regime="EXHAUSTION_REVERSAL",
        allowed_sessions=("MORNING", "MIDDAY", "CLOSING"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        notes="Strictly causal swing extremes only; never signals before confirmed neckline break.",
        entry_rules_summary="Double-top (M) or double-bottom (W) confirmed by neckline close break strictly using past swings.",
        invalidation_summary="Reclaim past second peak/trough extreme.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_11_TRAP_REVERSAL",
        catalogue_number=11,
        name="Trap / Stop-Hunt Reversal",
        version="1.0.0",
        research_source="Ashwani Gujral-related technique notes",
        evidence_quality="PRACTITIONER_HYPOTHESIS_UNVERIFIED",
        priority=11,
        supported_timeframes=("5m", "15m"),
        intended_regime="FAILED_BREAKOUT_REVERSAL",
        allowed_sessions=("OPENING", "MORNING", "MIDDAY"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
        notes="Requires objective breakout bar followed within 1-4 bars by decisive close reversal back through the level.",
        entry_rules_summary="Failed breakout above session/PDH or below session/PDL followed by strong reverse close.",
        invalidation_summary="New extreme beyond false-break wick.",
    ),
    StrategyCatalogueEntry(
        strategy_id="STRAT_12_ORDERBOOK_TAPE",
        catalogue_number=12,
        name="Order-Book / Tape Scalping",
        version="1.0.0",
        research_source="Indian Intraday Research Catalogue (L2/Tape)",
        evidence_quality="REQUIRES_L2_DEPTH_AND_TICK_TAPE",
        priority=12,
        supported_timeframes=("1m", "5m"),
        intended_regime="MICROSTRUCTURE_SCALPING",
        allowed_sessions=("OPENING", "MORNING", "MIDDAY", "CLOSING"),
        initial_lifecycle_status=StrategyLifecycleStatus.DATA_UNAVAILABLE.value,
        implemented=False,
        requires_order_book_l2=True,
        notes="Strictly DISABLED / DATA_UNAVAILABLE without timestamped bid/ask depth and tick tape. Never approximated with OHLCV candles.",
        entry_rules_summary="Evaluate L2 order-book depth imbalance and tape velocity around key levels under strict impact-cost filters.",
        invalidation_summary="Order-book depth flips or spread spikes beyond impact limit.",
    ),
]


CORE_LEGACY_STRATEGIES: List[StrategyCatalogueEntry] = [
    StrategyCatalogueEntry(
        strategy_id="VWAP_EMA_PULLBACK",
        catalogue_number=None,
        name="VWAP / EMA Pullback",
        version="1.0.0",
        research_source="DHANVIX Baseline Intraday Core",
        evidence_quality="BASELINE_RULE_HYPOTHESIS",
        priority=1,
        supported_timeframes=("5m", "15m"),
        intended_regime="TRENDING_UP / TRENDING_DOWN",
        allowed_sessions=("OPENING", "MORNING", "MIDDAY"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
    ),
    StrategyCatalogueEntry(
        strategy_id="ORB_MOMENTUM",
        catalogue_number=None,
        name="Short-Term Range Momentum",
        version="1.0.0",
        research_source="DHANVIX Baseline Intraday Core",
        evidence_quality="BASELINE_RULE_HYPOTHESIS",
        priority=2,
        supported_timeframes=("5m", "15m"),
        intended_regime="BREAKOUT_MOMENTUM",
        allowed_sessions=("OPENING", "MORNING", "MIDDAY"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
    ),
    StrategyCatalogueEntry(
        strategy_id="SUPERTREND_VOLUME",
        catalogue_number=None,
        name="Supertrend / Volume Reversal",
        version="1.0.0",
        research_source="DHANVIX Baseline Intraday Core",
        evidence_quality="BASELINE_RULE_HYPOTHESIS",
        priority=3,
        supported_timeframes=("5m", "15m"),
        intended_regime="TREND_FLIP",
        allowed_sessions=("MORNING", "MIDDAY", "CLOSING"),
        initial_lifecycle_status=StrategyLifecycleStatus.BACKTESTING.value,
        implemented=True,
    ),
]

CATALOGUE_BY_ID: Dict[str, StrategyCatalogueEntry] = {
    e.strategy_id: e for e in (STRATEGY_RESEARCH_CATALOGUE + CORE_LEGACY_STRATEGIES)
}

IMPLEMENTED_STRATEGY_IDS: tuple[str, ...] = tuple(
    e.strategy_id for e in (CORE_LEGACY_STRATEGIES + STRATEGY_RESEARCH_CATALOGUE) if e.implemented
)


def classify_session_bucket(ts_ist: Any) -> str:
    """Map an IST datetime/timestamp into Opening, Morning, Midday, Closing, or Off-Session buckets."""
    hhmm = ts_ist.strftime("%H:%M")
    if "09:15" <= hhmm <= "09:59":
        return SessionBucket.OPENING.value
    if "10:00" <= hhmm <= "11:59":
        return SessionBucket.MORNING.value
    if "12:00" <= hhmm <= "13:59":
        return SessionBucket.MIDDAY.value
    if "14:00" <= hhmm <= "15:30":
        return SessionBucket.CLOSING.value
    return SessionBucket.OFF_SESSION.value


def get_strategy_catalogue_summary(
    scoreboard: Optional[List[Dict[str, Any]]] = None,
    has_market_profile_data: bool = False,
    has_order_book_data: bool = False,
) -> List[Dict[str, Any]]:
    """
    Merge static 12-setup catalogue metadata with live backtest validation evidence.
    Never promotes a strategy to APPROVED automatically or displays win rates at <30 samples.
    """
    sb_map = {str(s.get("strategy")): s for s in (scoreboard or []) if s.get("strategy")}
    out: List[Dict[str, Any]] = []
    for entry in STRATEGY_RESEARCH_CATALOGUE:
        d = entry.to_dict()
        stat = sb_map.get(entry.strategy_id) or {}
        if entry.requires_order_book_l2 and not has_order_book_data:
            lifecycle = StrategyLifecycleStatus.DATA_UNAVAILABLE.value
        elif entry.requires_market_profile and not has_market_profile_data:
            lifecycle = StrategyLifecycleStatus.DATA_UNAVAILABLE.value
        elif stat:
            trades = int(stat.get("trades") or 0)
            if stat.get("enabled") and trades >= 30:
                lifecycle = StrategyLifecycleStatus.VALIDATING.value
            elif trades > 0:
                lifecycle = StrategyLifecycleStatus.BACKTESTING.value
            else:
                lifecycle = entry.initial_lifecycle_status
        else:
            lifecycle = entry.initial_lifecycle_status

        trades = int(stat.get("trades") or 0)
        d.update({
            "lifecycle_status": lifecycle,
            "enabled": bool(stat.get("enabled", False)) if stat else False,
            "trades_tested": trades,
            "win_rate_pct": stat.get("win_rate_pct") if trades >= 30 else None,
            "expectancy_r": stat.get("expectancy_r") if trades > 0 else None,
            "net_return_pct": stat.get("net_return_pct") if trades > 0 else None,
            "historical_period": stat.get("historical_period") or "Not backtested yet",
        })
        out.append(d)
    return out
