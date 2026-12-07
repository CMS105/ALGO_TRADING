"""
core/market_data.py — Central market-data freshness, validation, and provider compatibility module.
Tracks exchange, symbol, timeframe, provider, source/retrieval timestamps, and validation status.
Explicitly distinguishes FRESH, DELAYED, STALE, MISSING, and INVALID observations so stale or
failed market data never enters strategy calculations silently.
"""

from __future__ import annotations

import datetime
import numpy as np
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, Optional

import pandas as pd

from core.storage import IST


class FreshnessStatus(str, Enum):
    FRESH = "FRESH"
    DELAYED = "DELAYED"
    STALE = "STALE"
    MISSING = "MISSING"
    INVALID = "INVALID"


class ValidationStatus(str, Enum):
    OK = "OK"
    EMPTY = "EMPTY"
    FAILED = "FAILED"
    INVALID_COLUMNS = "INVALID_COLUMNS"
    INVALID_OHLC = "INVALID_OHLC"
    NON_CHRONOLOGICAL = "NON_CHRONOLOGICAL"
    DUPLICATE_TIMESTAMPS = "DUPLICATE_TIMESTAMPS"
    MIXED_TIMEFRAME = "MIXED_TIMEFRAME"
    TIMEFRAME_MISMATCH = "TIMEFRAME_MISMATCH"
    INCOMPATIBLE_FALLBACK = "INCOMPATIBLE_FALLBACK"


@dataclass(frozen=True)
class TimeframeFreshnessThresholds:
    max_fresh_seconds: int
    max_delayed_seconds: int


DEFAULT_FRESHNESS_THRESHOLDS: Dict[str, TimeframeFreshnessThresholds] = {
    "1m": TimeframeFreshnessThresholds(max_fresh_seconds=180, max_delayed_seconds=900),
    "3m": TimeframeFreshnessThresholds(max_fresh_seconds=360, max_delayed_seconds=1200),
    "5m": TimeframeFreshnessThresholds(max_fresh_seconds=600, max_delayed_seconds=1800),
    "15m": TimeframeFreshnessThresholds(max_fresh_seconds=1200, max_delayed_seconds=3600),
    "30m": TimeframeFreshnessThresholds(max_fresh_seconds=2400, max_delayed_seconds=7200),
    "1h": TimeframeFreshnessThresholds(max_fresh_seconds=4200, max_delayed_seconds=14400),
    "1d": TimeframeFreshnessThresholds(max_fresh_seconds=86400, max_delayed_seconds=5 * 86400),
    "quote": TimeframeFreshnessThresholds(max_fresh_seconds=120, max_delayed_seconds=900),
}


@dataclass
class DataQualityReport:
    exchange: str
    symbol: str
    timeframe: str
    provider: str
    source_timestamp: Optional[str]
    retrieval_timestamp: str
    freshness: str
    validation_status: str
    age_seconds: Optional[float] = None
    is_realtime: bool = False
    is_usable_for_strategy: bool = False
    bars_count: int = 0
    error: Optional[str] = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _to_ist_dt(dt: datetime.datetime) -> datetime.datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def classify_timestamp_freshness(
    source_ts: Optional[datetime.datetime],
    timeframe: str,
    now_dt: Optional[datetime.datetime] = None,
    is_market_open: Optional[bool] = None,
    thresholds: Optional[Dict[str, TimeframeFreshnessThresholds]] = None,
) -> tuple[str, Optional[float]]:
    """
    Classify observation age into FRESH / DELAYED / STALE / MISSING.
    Free Yahoo/public observations outside an active session never report FRESH (at most DELAYED).
    """
    if source_ts is None:
        return FreshnessStatus.MISSING.value, None

    ref = _to_ist_dt(now_dt or datetime.datetime.now(IST))
    src = _to_ist_dt(source_ts)
    age_sec = max(0.0, (ref - src).total_seconds())

    tf_key = str(timeframe or "5m").strip().lower()
    table = thresholds or DEFAULT_FRESHNESS_THRESHOLDS
    th = table.get(tf_key, table["5m"])

    if age_sec > th.max_delayed_seconds:
        return FreshnessStatus.STALE.value, round(age_sec, 1)
    if age_sec <= th.max_fresh_seconds:
        # Outside active market hours intraday bars reflect closed-session timestamps, not live ticks
        if is_market_open is False and tf_key != "1d":
            return FreshnessStatus.DELAYED.value, round(age_sec, 1)
        return FreshnessStatus.FRESH.value, round(age_sec, 1)
    return FreshnessStatus.DELAYED.value, round(age_sec, 1)


def assess_dataframe_quality(
    df: Optional[pd.DataFrame],
    symbol: str,
    exchange: str = "NSE",
    timeframe: str = "5m",
    provider: str = "yfinance",
    now_dt: Optional[datetime.datetime] = None,
    is_market_open: Optional[bool] = None,
    thresholds: Optional[Dict[str, TimeframeFreshnessThresholds]] = None,
    error: Optional[str] = None,
    is_realtime: bool = False,
) -> DataQualityReport:
    """Validate OHLCV DataFrame schema, ordering, OHLC integrity, timeframe homogeneity, and freshness."""
    ref = _to_ist_dt(now_dt or datetime.datetime.now(IST))
    ret_iso = ref.isoformat(timespec="seconds")
    ex = str(exchange or "NSE").upper().strip()
    sym = str(symbol or "").upper().strip()
    tf = str(timeframe or "5m").strip().lower()

    if error and (df is None or df.empty):
        return DataQualityReport(
            exchange=ex,
            symbol=sym,
            timeframe=tf,
            provider=provider,
            source_timestamp=None,
            retrieval_timestamp=ret_iso,
            freshness=FreshnessStatus.MISSING.value,
            validation_status=ValidationStatus.FAILED.value,
            error=error,
            notes=[error],
        )

    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return DataQualityReport(
            exchange=ex,
            symbol=sym,
            timeframe=tf,
            provider=provider,
            source_timestamp=None,
            retrieval_timestamp=ret_iso,
            freshness=FreshnessStatus.MISSING.value,
            validation_status=ValidationStatus.EMPTY.value,
            error="No OHLCV rows returned.",
            notes=["Empty market data response."],
        )

    req_cols = {"Open", "High", "Low", "Close", "Volume"}
    if not req_cols.issubset(df.columns):
        return DataQualityReport(
            exchange=ex,
            symbol=sym,
            timeframe=tf,
            provider=provider,
            source_timestamp=None,
            retrieval_timestamp=ret_iso,
            freshness=FreshnessStatus.INVALID.value,
            validation_status=ValidationStatus.INVALID_COLUMNS.value,
            bars_count=len(df),
            error=f"Missing OHLCV columns: {sorted(req_cols - set(df.columns))}",
        )

    idx = df.index if isinstance(df.index, pd.DatetimeIndex) else pd.to_datetime(df.index, errors="coerce")
    if idx.isna().any():
        return DataQualityReport(
            exchange=ex,
            symbol=sym,
            timeframe=tf,
            provider=provider,
            source_timestamp=None,
            retrieval_timestamp=ret_iso,
            freshness=FreshnessStatus.INVALID.value,
            validation_status=ValidationStatus.INVALID_OHLC.value,
            bars_count=len(df),
            error="Index contains unparseable timestamps.",
        )

    if int(idx.duplicated().sum()) > 0:
        return DataQualityReport(
            exchange=ex,
            symbol=sym,
            timeframe=tf,
            provider=provider,
            source_timestamp=_to_ist_dt(idx[-1].to_pydatetime()).isoformat(timespec="seconds"),
            retrieval_timestamp=ret_iso,
            freshness=FreshnessStatus.INVALID.value,
            validation_status=ValidationStatus.DUPLICATE_TIMESTAMPS.value,
            bars_count=len(df),
            error="Duplicate timestamps detected in market feed.",
        )

    if not idx.is_monotonic_increasing:
        return DataQualityReport(
            exchange=ex,
            symbol=sym,
            timeframe=tf,
            provider=provider,
            source_timestamp=_to_ist_dt(idx[-1].to_pydatetime()).isoformat(timespec="seconds"),
            retrieval_timestamp=ret_iso,
            freshness=FreshnessStatus.INVALID.value,
            validation_status=ValidationStatus.NON_CHRONOLOGICAL.value,
            bars_count=len(df),
            error="Candles are not monotonically ordered in time.",
        )

    # Check invalid / non-positive prices or inverted High/Low
    try:
        numeric = df[["Open", "High", "Low", "Close", "Volume"]].apply(pd.to_numeric, errors="coerce")
        opens, highs, lows, closes, volumes = (numeric[c].astype(float) for c in ("Open", "High", "Low", "Close", "Volume"))
        finite = np.isfinite(numeric.to_numpy(dtype=float)).all()
        if (
            not finite
            or (closes <= 0).any()
            or (opens <= 0).any()
            or (highs < lows).any()
            or (highs < pd.concat([opens, closes], axis=1).max(axis=1)).any()
            or (lows > pd.concat([opens, closes], axis=1).min(axis=1)).any()
            or (volumes < 0).any()
        ):
            return DataQualityReport(
                exchange=ex,
                symbol=sym,
                timeframe=tf,
                provider=provider,
                source_timestamp=_to_ist_dt(idx[-1].to_pydatetime()).isoformat(timespec="seconds"),
                retrieval_timestamp=ret_iso,
                freshness=FreshnessStatus.INVALID.value,
                validation_status=ValidationStatus.INVALID_OHLC.value,
                bars_count=len(df),
                error="Invalid OHLCV values detected (non-finite/non-positive prices, High/Low not containing Open/Close, or negative volume).",
            )
    except Exception as exc:
        return DataQualityReport(
            exchange=ex,
            symbol=sym,
            timeframe=tf,
            provider=provider,
            source_timestamp=None,
            retrieval_timestamp=ret_iso,
            freshness=FreshnessStatus.INVALID.value,
            validation_status=ValidationStatus.INVALID_OHLC.value,
            bars_count=len(df),
            error=f"Corrupt numeric OHLC data: {exc}",
        )

    last_ts = _to_ist_dt(idx[-1].to_pydatetime())
    freshness, age_sec = classify_timestamp_freshness(
        last_ts,
        timeframe=tf,
        now_dt=ref,
        is_market_open=is_market_open,
        thresholds=thresholds,
    )
    usable = freshness in (FreshnessStatus.FRESH.value, FreshnessStatus.DELAYED.value)
    notes: list[str] = []
    if not is_realtime:
        notes.append(f"Delayed/unlicensed public feed ({provider}); not real-time exchange tick data.")
    if freshness == FreshnessStatus.STALE.value:
        notes.append(f"Data age {age_sec}s exceeds stale threshold for {tf}.")

    return DataQualityReport(
        exchange=ex,
        symbol=sym,
        timeframe=tf,
        provider=provider,
        source_timestamp=last_ts.isoformat(timespec="seconds"),
        retrieval_timestamp=ret_iso,
        freshness=freshness,
        validation_status=ValidationStatus.OK.value,
        age_seconds=age_sec,
        is_realtime=bool(is_realtime),
        is_usable_for_strategy=usable,
        bars_count=len(df),
        error=None,
        notes=notes,
    )


def is_fallback_compatible(
    expected_exchange: str,
    expected_symbol: str,
    expected_timeframe: str,
    fallback_quality: DataQualityReport,
) -> bool:
    """Reject fallback responses whose exchange, symbol, timeframe, or validation mismatch."""
    return (
        fallback_quality.exchange.upper() == str(expected_exchange).upper().strip()
        and fallback_quality.symbol.upper() == str(expected_symbol).upper().strip()
        and fallback_quality.timeframe.lower() == str(expected_timeframe).lower().strip()
        and fallback_quality.validation_status == ValidationStatus.OK.value
        and fallback_quality.freshness != FreshnessStatus.MISSING.value
        and fallback_quality.freshness != FreshnessStatus.INVALID.value
    )
