"""
core/market_calendar.py — Centralized, fail-closed Asia/Kolkata market calendar service
for NSE and BSE equity sessions, official exchange holidays, and special sessions.
"""

from __future__ import annotations

import datetime
import json
import os
import threading
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Optional, Set
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from loguru import logger

from config import MarketSessionConfig, TradingConfig, settings


class MarketStatus(str, Enum):
    PRE_OPEN = "PRE_OPEN"
    OPEN = "OPEN"
    POST_MARKET = "POST_MARKET"
    CLOSED = "CLOSED"
    HOLIDAY = "HOLIDAY"
    UNKNOWN = "UNKNOWN"


class CalendarLoadError(RuntimeError):
    """Raised when exchange holiday or session calendar data cannot be loaded or validated."""


def resolve_ist_timezone(tz_name: str = "Asia/Kolkata") -> datetime.tzinfo:
    """Resolve IANA Asia/Kolkata timezone with fixed +05:30 fallback if system tzdata is absent."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        logger.warning(f"ZoneInfo('{tz_name}') unavailable on host; using fixed UTC+05:30 offset.")
        return datetime.timezone(datetime.timedelta(hours=5, minutes=30), name="IST")


IST_ZONE_NAME = "Asia/Kolkata"
IST_TZ = resolve_ist_timezone(IST_ZONE_NAME)


def _parse_hhmm(value: str, label: str = "time") -> datetime.time:
    raw = str(value or "").strip()
    parts = raw.split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        raise CalendarLoadError(f"Invalid {label} '{value}'; expected HH:MM")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise CalendarLoadError(f"Out-of-range {label} '{value}'")
    return datetime.time(hour=hour, minute=minute)


def _add_minutes(base_time: datetime.time, delta_minutes: int) -> datetime.time:
    dt = datetime.datetime.combine(datetime.date(2000, 1, 1), base_time) + datetime.timedelta(minutes=delta_minutes)
    return dt.time()


def _seconds_between(start_dt: datetime.datetime, end_dt: datetime.datetime) -> int:
    return max(0, int((end_dt - start_dt).total_seconds()))


def to_ist(
    dt: Optional[datetime.datetime] = None,
    clock: Optional[Callable[[], datetime.datetime]] = None,
    tz_info: datetime.tzinfo = IST_TZ,
) -> datetime.datetime:
    """Convert any aware/naive datetime (or live clock) into Asia/Kolkata."""
    current = dt if dt is not None else (clock() if clock is not None else datetime.datetime.now(tz_info))
    if current.tzinfo is None:
        return current.replace(tzinfo=tz_info)
    return current.astimezone(tz_info)


@dataclass(frozen=True)
class SessionSchedule:
    pre_open_start: str
    regular_open: str
    regular_close: str
    post_market_end: str
    opening_block_end: str = "09:20"
    no_new_entry_after: str = "14:45"
    force_exit_time: str = "15:10"
    call_auction_start: str = "09:00"

    def validate(self) -> None:
        t_pre = _parse_hhmm(self.pre_open_start, "pre_open_start")
        t_open = _parse_hhmm(self.regular_open, "regular_open")
        t_close = _parse_hhmm(self.regular_close, "regular_close")
        t_post = _parse_hhmm(self.post_market_end, "post_market_end")
        if not (t_pre < t_open < t_close <= t_post):
            raise CalendarLoadError(
                f"Invalid session order: {self.pre_open_start} < {self.regular_open} < "
                f"{self.regular_close} <= {self.post_market_end}"
            )


@dataclass
class ExchangeCalendarData:
    exchange: str
    name: str
    segment: str
    holidays: Dict[str, str]
    special_sessions: Dict[str, Dict[str, Any]]
    covered_years: Set[int]
    default_schedule: SessionSchedule
    source: str


@dataclass
class CalendarDataset:
    source: str
    timezone: str
    covered_years: Set[int]
    exchanges: Dict[str, ExchangeCalendarData]
    loaded_at_ist: str


_STATUS_BADGE_MAP: Dict[str, str] = {
    MarketStatus.PRE_OPEN.value: "PRE-OPEN",
    MarketStatus.OPEN.value: "OPEN",
    MarketStatus.POST_MARKET.value: "POST-MARKET",
    MarketStatus.CLOSED.value: "CLOSED",
    MarketStatus.HOLIDAY.value: "HOLIDAY",
    MarketStatus.UNKNOWN.value: "STATUS UNAVAILABLE",
}


def build_status_label(exchange: str, status: str) -> str:
    ex = str(exchange or "NSE").upper().strip()
    suffix = _STATUS_BADGE_MAP.get(str(status or MarketStatus.UNKNOWN.value).upper(), "STATUS UNAVAILABLE")
    return f"{ex} {suffix}"


def _build_schedule_from_dicts(
    raw_sessions: Dict[str, Any],
    market_cfg: MarketSessionConfig,
    trading_cfg: TradingConfig,
) -> SessionSchedule:
    schedule = SessionSchedule(
        pre_open_start=str(raw_sessions.get("pre_open_start") or market_cfg.PRE_OPEN_START),
        call_auction_start=str(raw_sessions.get("call_auction_start") or market_cfg.CALL_AUCTION_START),
        regular_open=str(raw_sessions.get("regular_open") or market_cfg.REGULAR_OPEN),
        regular_close=str(raw_sessions.get("regular_close") or market_cfg.REGULAR_CLOSE),
        post_market_end=str(raw_sessions.get("post_market_end") or market_cfg.POST_MARKET_END),
        opening_block_end=str(raw_sessions.get("opening_block_end") or trading_cfg.MARKET_OPEN_BLOCK_END),
        no_new_entry_after=str(raw_sessions.get("no_new_entry_after") or trading_cfg.NO_NEW_ENTRY_AFTER),
        force_exit_time=str(raw_sessions.get("force_exit_time") or trading_cfg.FORCE_EXIT_ALERT_TIME),
    )
    schedule.validate()
    return schedule


def validate_and_parse_calendar(
    raw: Any,
    market_cfg: Optional[MarketSessionConfig] = None,
    trading_cfg: Optional[TradingConfig] = None,
) -> CalendarDataset:
    if not isinstance(raw, dict):
        raise CalendarLoadError("Calendar payload must be a JSON object.")

    m_cfg = market_cfg or settings.market
    t_cfg = trading_cfg or settings.trading

    raw_years = raw.get("covered_years")
    if not isinstance(raw_years, list) or not raw_years:
        raise CalendarLoadError("Calendar payload missing valid 'covered_years' list.")
    try:
        global_years = {int(y) for y in raw_years}
    except (TypeError, ValueError) as exc:
        raise CalendarLoadError(f"Invalid year in 'covered_years': {exc}") from exc

    raw_exchanges = raw.get("exchanges")
    if not isinstance(raw_exchanges, dict) or not raw_exchanges:
        raise CalendarLoadError("Calendar payload missing 'exchanges' mapping.")

    default_sessions_raw = raw.get("default_sessions") if isinstance(raw.get("default_sessions"), dict) else {}
    exchanges: Dict[str, ExchangeCalendarData] = {}

    for ex_key, ex_val in raw_exchanges.items():
        ex_code = str(ex_key).upper().strip()
        if not isinstance(ex_val, dict):
            raise CalendarLoadError(f"Exchange entry '{ex_code}' must be an object.")

        ex_years_raw = ex_val.get("covered_years")
        if ex_years_raw is not None:
            if not isinstance(ex_years_raw, list) or not ex_years_raw:
                raise CalendarLoadError(f"Exchange '{ex_code}' has invalid 'covered_years'.")
            try:
                ex_years = {int(y) for y in ex_years_raw}
            except (TypeError, ValueError) as exc:
                raise CalendarLoadError(f"Exchange '{ex_code}' invalid year: {exc}") from exc
        else:
            ex_years = set(global_years)

        holidays_raw = ex_val.get("holidays")
        if not isinstance(holidays_raw, dict):
            raise CalendarLoadError(f"Exchange '{ex_code}' missing 'holidays' mapping.")
        holidays: Dict[str, str] = {}
        for d_key, desc in holidays_raw.items():
            try:
                iso = datetime.date.fromisoformat(str(d_key)).isoformat()
            except ValueError as exc:
                raise CalendarLoadError(f"Invalid holiday date '{d_key}' for {ex_code}") from exc
            holidays[iso] = str(desc or "Exchange Trading Holiday").strip()

        special_raw = ex_val.get("special_sessions") or {}
        if not isinstance(special_raw, dict):
            raise CalendarLoadError(f"Exchange '{ex_code}' 'special_sessions' must be an object.")
        special_sessions: Dict[str, Dict[str, Any]] = {}
        for d_key, sp in special_raw.items():
            try:
                iso = datetime.date.fromisoformat(str(d_key)).isoformat()
            except ValueError as exc:
                raise CalendarLoadError(f"Invalid special session date '{d_key}' for {ex_code}") from exc
            if not isinstance(sp, dict):
                raise CalendarLoadError(f"Special session '{iso}' for {ex_code} must be an object.")
            sp_sched = SessionSchedule(
                pre_open_start=str(sp.get("pre_open_start") or sp.get("regular_open") or "09:00"),
                regular_open=str(sp.get("regular_open") or m_cfg.REGULAR_OPEN),
                regular_close=str(sp.get("regular_close") or m_cfg.REGULAR_CLOSE),
                post_market_end=str(sp.get("post_market_end") or sp.get("regular_close") or m_cfg.POST_MARKET_END),
            )
            sp_sched.validate()
            outside_status = str(sp.get("outside_window_status") or MarketStatus.CLOSED.value).upper()
            if outside_status not in (MarketStatus.CLOSED.value, MarketStatus.HOLIDAY.value):
                raise CalendarLoadError(f"Invalid outside_window_status '{outside_status}' on {iso} for {ex_code}")
            special_sessions[iso] = {
                "name": str(sp.get("name") or "Special Live Trading Session").strip(),
                "pre_open_start": sp_sched.pre_open_start,
                "regular_open": sp_sched.regular_open,
                "regular_close": sp_sched.regular_close,
                "post_market_end": sp_sched.post_market_end,
                "outside_window_status": outside_status,
            }

        ex_sessions_raw = {**default_sessions_raw, **(ex_val.get("sessions") or {})}
        # Configured MarketSessionConfig values win when caller explicitly overrides default session config
        if (
            market_cfg is not None
            and (
                market_cfg.PRE_OPEN_START != MarketSessionConfig.PRE_OPEN_START
                or market_cfg.REGULAR_OPEN != MarketSessionConfig.REGULAR_OPEN
                or market_cfg.REGULAR_CLOSE != MarketSessionConfig.REGULAR_CLOSE
                or market_cfg.POST_MARKET_END != MarketSessionConfig.POST_MARKET_END
            )
        ):
            ex_sessions_raw.update({
                "pre_open_start": market_cfg.PRE_OPEN_START,
                "call_auction_start": market_cfg.CALL_AUCTION_START,
                "regular_open": market_cfg.REGULAR_OPEN,
                "regular_close": market_cfg.REGULAR_CLOSE,
                "post_market_end": market_cfg.POST_MARKET_END,
            })

        default_schedule = _build_schedule_from_dicts(ex_sessions_raw, m_cfg, t_cfg)
        source_label = str(ex_val.get("source") or raw.get("source") or "maintained_official_calendar")
        exchanges[ex_code] = ExchangeCalendarData(
            exchange=ex_code,
            name=str(ex_val.get("name") or ex_code),
            segment=str(ex_val.get("segment") or "EQ"),
            holidays=holidays,
            special_sessions=special_sessions,
            covered_years=ex_years,
            default_schedule=default_schedule,
            source=source_label,
        )

    return CalendarDataset(
        source=str(raw.get("source") or "maintained_official_calendar"),
        timezone=str(raw.get("timezone") or m_cfg.TIMEZONE or IST_ZONE_NAME),
        covered_years=global_years,
        exchanges=exchanges,
        loaded_at_ist=to_ist().isoformat(timespec="seconds"),
    )


def load_calendar_file(calendar_path: str) -> Dict[str, Any]:
    if not calendar_path or not os.path.exists(calendar_path):
        raise CalendarLoadError(f"Market calendar file not found: {calendar_path}")
    try:
        with open(calendar_path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise CalendarLoadError(f"Corrupt market calendar JSON ({calendar_path}): {exc}") from exc
    except OSError as exc:
        raise CalendarLoadError(f"Failed reading market calendar ({calendar_path}): {exc}") from exc


def fetch_nse_live_holidays(timeout: float = 6.0) -> Dict[str, str]:
    """
    Optional helper to fetch official NSE Equity (CM) holidays from nseindia.com/api/holiday-master.
    Raises CalendarLoadError if NSE is unreachable or returns malformed payloads.
    """
    try:
        import requests
    except ImportError as exc:
        raise CalendarLoadError("requests library unavailable for live NSE holiday lookup") from exc

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/javascript, */*; q=0.01",
    }
    try:
        sess = requests.Session()
        sess.get("https://www.nseindia.com", headers=headers, timeout=timeout)
        headers["Referer"] = "https://www.nseindia.com/resources/exchange-communication-holidays"
        resp = sess.get("https://www.nseindia.com/api/holiday-master?type=trading", headers=headers, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
    except Exception as exc:
        raise CalendarLoadError(f"Live NSE holiday fetch failed: {exc}") from exc

    cm_rows = payload.get("CM") if isinstance(payload, dict) else None
    if not isinstance(cm_rows, list) or not cm_rows:
        raise CalendarLoadError("Live NSE holiday response missing 'CM' segment array")

    out: Dict[str, str] = {}
    for row in cm_rows:
        raw_date = str((row or {}).get("tradingDate") or "").strip()
        desc = str((row or {}).get("description") or "NSE Trading Holiday").strip()
        if not raw_date:
            continue
        parsed_date = None
        for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y"):
            try:
                parsed_date = datetime.datetime.strptime(raw_date, fmt).date()
                break
            except ValueError:
                continue
        if parsed_date is None:
            raise CalendarLoadError(f"Unrecognized NSE holiday date format '{raw_date}'")
        out[parsed_date.isoformat()] = desc
    return out


class MarketCalendarService:
    """Centralized market-calendar authority for NSE & BSE status, sessions, and trading guardrails."""

    def __init__(
        self,
        market_config: Optional[MarketSessionConfig] = None,
        trading_config: Optional[TradingConfig] = None,
        calendar_path: Optional[str] = None,
        calendar_data: Optional[Dict[str, Any]] = None,
        calendar_loader: Optional[Callable[[], Dict[str, Any]]] = None,
        clock: Optional[Callable[[], datetime.datetime]] = None,
    ):
        self.market_config = market_config or settings.market
        self.trading_config = trading_config or settings.trading
        self.calendar_path = calendar_path or self.market_config.CALENDAR_FILE
        self._explicit_data = calendar_data
        self._calendar_loader = calendar_loader
        self.clock = clock
        self._lock = threading.RLock()
        self._tz = resolve_ist_timezone(self.market_config.TIMEZONE or IST_ZONE_NAME)
        self._cached_dataset: Optional[CalendarDataset] = None
        self._last_error: Optional[str] = None

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cached_dataset = None
            self._last_error = None

    def _load_dataset(self) -> CalendarDataset:
        with self._lock:
            if self._cached_dataset is not None:
                return self._cached_dataset

            if self._explicit_data is not None:
                raw = self._explicit_data
            elif self._calendar_loader is not None:
                raw = self._calendar_loader()
            else:
                raw = load_calendar_file(self.calendar_path)

            dataset = validate_and_parse_calendar(raw, market_cfg=self.market_config, trading_cfg=self.trading_config)
            self._cached_dataset = dataset
            self._last_error = None
            return dataset

    def _unknown_response(
        self,
        exchange: str,
        now_dt: datetime.datetime,
        error_msg: str,
        daily_locked: bool = False,
    ) -> Dict[str, Any]:
        return {
            "exchange": exchange,
            "segment": "EQ",
            "status": MarketStatus.UNKNOWN.value,
            "status_label": build_status_label(exchange, MarketStatus.UNKNOWN.value),
            "is_open": False,
            "is_trading_day": False,
            "is_weekend": False,
            "is_holiday": False,
            "holiday_name": None,
            "is_special_session": False,
            "special_session_name": None,
            "daily_locked": bool(daily_locked),
            "date": now_dt.date().isoformat(),
            "day": now_dt.strftime("%A"),
            "time_ist": now_dt.strftime("%H:%M:%S"),
            "hhmm": now_dt.strftime("%H:%M"),
            "timezone": self.market_config.TIMEZONE or IST_ZONE_NAME,
            "calculated_at": now_dt.isoformat(timespec="seconds"),
            "calendar_verified": False,
            "holiday_source": "unverified",
            "error": error_msg,
            "session": {
                "name": "UNVERIFIED",
                "window_status": "STATUS_UNAVAILABLE",
                "entry_allowed": False,
                "pre_open_start": self.market_config.PRE_OPEN_START,
                "regular_open": self.market_config.REGULAR_OPEN,
                "regular_close": self.market_config.REGULAR_CLOSE,
                "post_market_end": self.market_config.POST_MARKET_END,
                "seconds_to_close": None,
                "seconds_to_force_exit": None,
                "guidance": (
                    f"{exchange} market status unavailable ({error_msg}). "
                    "Calendar verification failed; do not treat market as open."
                ),
            },
            "next_open": None,
        }

    def _find_next_open(
        self,
        ex_cal: ExchangeCalendarData,
        now_dt: datetime.datetime,
        max_days_ahead: int = 30,
    ) -> Optional[Dict[str, Any]]:
        for offset in range(0, max_days_ahead + 1):
            candidate_date = (now_dt + datetime.timedelta(days=offset)).date()
            if candidate_date.year not in ex_cal.covered_years:
                return None
            iso = candidate_date.isoformat()
            special = ex_cal.special_sessions.get(iso)
            if special:
                open_str = special["regular_open"]
                open_dt = datetime.datetime.combine(candidate_date, _parse_hhmm(open_str), tzinfo=self._tz)
                if open_dt > now_dt:
                    return {
                        "date": iso,
                        "time": open_str,
                        "is_special_session": True,
                        "special_session_name": special["name"],
                        "label": f"{open_dt.strftime('%a %d %b')} · {open_str} IST ({special['name']})",
                    }
                continue

            if candidate_date.weekday() >= 5 or iso in ex_cal.holidays:
                continue

            open_str = ex_cal.default_schedule.regular_open
            open_dt = datetime.datetime.combine(candidate_date, _parse_hhmm(open_str), tzinfo=self._tz)
            if open_dt > now_dt:
                return {
                    "date": iso,
                    "time": open_str,
                    "is_special_session": False,
                    "special_session_name": None,
                    "label": f"{open_dt.strftime('%a %d %b')} · {open_str} IST",
                }
        return None

    def evaluate_exchange(
        self,
        exchange: str = "NSE",
        now: Optional[datetime.datetime] = None,
        daily_locked: bool = False,
    ) -> Dict[str, Any]:
        ex = str(exchange or "NSE").upper().strip()
        now_dt = to_ist(now, clock=self.clock, tz_info=self._tz)

        try:
            dataset = self._load_dataset()
        except Exception as exc:
            err = exc if isinstance(exc, CalendarLoadError) else str(exc)
            logger.warning(f"Market calendar unavailable for {ex}: {err}")
            return self._unknown_response(ex, now_dt, str(err), daily_locked=daily_locked)

        ex_cal = dataset.exchanges.get(ex)
        if ex_cal is None:
            return self._unknown_response(
                ex,
                now_dt,
                f"Exchange '{ex}' calendar is not configured.",
                daily_locked=daily_locked,
            )

        local_date = now_dt.date()
        date_iso = local_date.isoformat()
        if local_date.year not in ex_cal.covered_years:
            return self._unknown_response(
                ex,
                now_dt,
                f"Exchange holiday calendar not verified for year {local_date.year}.",
                daily_locked=daily_locked,
            )

        local_time = now_dt.time().replace(microsecond=0)
        hhmm = now_dt.strftime("%H:%M")
        is_weekend = local_date.weekday() >= 5
        holiday_name = ex_cal.holidays.get(date_iso)
        special = ex_cal.special_sessions.get(date_iso)
        sched = ex_cal.default_schedule

        is_special = special is not None
        special_name = special["name"] if special else None

        if special:
            t_pre = _parse_hhmm(special["pre_open_start"])
            t_open = _parse_hhmm(special["regular_open"])
            t_close = _parse_hhmm(special["regular_close"])
            t_post = _parse_hhmm(special["post_market_end"])
            open_str, close_str = special["regular_open"], special["regular_close"]
            pre_str, post_str = special["pre_open_start"], special["post_market_end"]
            is_trading_day = True

            if t_pre <= local_time < t_open:
                status = MarketStatus.PRE_OPEN.value
            elif t_open <= local_time < t_close:
                status = MarketStatus.OPEN.value
            elif t_close <= local_time < t_post:
                status = MarketStatus.POST_MARKET.value
            else:
                status = special.get("outside_window_status", MarketStatus.CLOSED.value)
        elif holiday_name is not None:
            t_pre = _parse_hhmm(sched.pre_open_start)
            t_open = _parse_hhmm(sched.regular_open)
            t_close = _parse_hhmm(sched.regular_close)
            t_post = _parse_hhmm(sched.post_market_end)
            open_str, close_str = sched.regular_open, sched.regular_close
            pre_str, post_str = sched.pre_open_start, sched.post_market_end
            is_trading_day = False
            status = MarketStatus.HOLIDAY.value
        elif is_weekend:
            t_pre = _parse_hhmm(sched.pre_open_start)
            t_open = _parse_hhmm(sched.regular_open)
            t_close = _parse_hhmm(sched.regular_close)
            t_post = _parse_hhmm(sched.post_market_end)
            open_str, close_str = sched.regular_open, sched.regular_close
            pre_str, post_str = sched.pre_open_start, sched.post_market_end
            is_trading_day = False
            status = MarketStatus.CLOSED.value
        else:
            t_pre = _parse_hhmm(sched.pre_open_start)
            t_open = _parse_hhmm(sched.regular_open)
            t_close = _parse_hhmm(sched.regular_close)
            t_post = _parse_hhmm(sched.post_market_end)
            open_str, close_str = sched.regular_open, sched.regular_close
            pre_str, post_str = sched.pre_open_start, sched.post_market_end
            is_trading_day = True

            if t_pre <= local_time < t_open:
                status = MarketStatus.PRE_OPEN.value
            elif t_open <= local_time < t_close:
                status = MarketStatus.OPEN.value
            elif t_close <= local_time < t_post:
                status = MarketStatus.POST_MARKET.value
            else:
                status = MarketStatus.CLOSED.value

        # Derive intraday execution/guardrail sub-window and human guidance
        is_open = status == MarketStatus.OPEN.value
        entry_allowed = False
        window_status = "MARKET_CLOSED"
        session_name = "Closed"
        seconds_to_close: Optional[int] = None
        seconds_to_force_exit: Optional[int] = None

        if status == MarketStatus.HOLIDAY.value:
            window_status = "MARKET_HOLIDAY"
            session_name = f"Holiday ({holiday_name})" if holiday_name else "Exchange Holiday"
            guidance = (
                f"{ex} is closed on {date_iso} for {holiday_name or 'an exchange holiday'}. "
                "Showing last verified session setups."
            )
        elif status == MarketStatus.CLOSED.value:
            window_status = "MARKET_CLOSED"
            if is_weekend:
                session_name = "Weekend"
                guidance = f"{ex} is closed on {now_dt.strftime('%A')} ({date_iso}). Standard equity hours are Mon–Fri {open_str}–{close_str} IST."
            else:
                session_name = "After Hours"
                guidance = f"{ex} equity session is closed at {hhmm} IST. Standard hours: {open_str}–{close_str} IST."
        elif status == MarketStatus.PRE_OPEN.value:
            window_status = "PRE_OPEN"
            t_call = _parse_hhmm(sched.call_auction_start)
            if is_special:
                session_name = f"Special Pre-Open ({special_name})"
            elif local_time >= t_call:
                session_name = "Pre-Open Call Auction"
            else:
                session_name = "Pre-Market Preparation"
            guidance = (
                f"{ex} {session_name} ({hhmm} IST): wait for {open_str} IST opening gap verification "
                f"before initiating intraday positions."
            )
        elif status == MarketStatus.POST_MARKET.value:
            window_status = "POST_MARKET"
            session_name = f"Post-Market ({special_name})" if is_special else "Post-Market"
            guidance = (
                f"{ex} regular trading closed at {close_str} IST (post-market window until {post_str} IST). "
                "Review closing bars and prepare next-session plan."
            )
        elif is_open:
            close_dt = datetime.datetime.combine(local_date, t_close, tzinfo=self._tz)
            seconds_to_close = _seconds_between(now_dt, close_dt)
            if daily_locked:
                window_status = "DAILY_LOSS_LOCKED"
                session_name = "Daily Risk Locked"
                guidance = "Daily maximum loss limit reached — new entries locked for today."
            elif is_special:
                sp_block_end = min(_add_minutes(t_open, 5), t_close)
                sp_exit_start = max(_add_minutes(t_close, -15), t_open)
                exit_dt = datetime.datetime.combine(local_date, sp_exit_start, tzinfo=self._tz)
                seconds_to_force_exit = _seconds_between(now_dt, exit_dt) if now_dt < exit_dt else 0
                if local_time < sp_block_end and sp_block_end < t_close:
                    window_status = "OPENING_5M_BLOCK"
                    session_name = f"Special Session Opening Wait ({special_name})"
                    guidance = f"{special_name}: waiting for opening 5-minute volatility stabilization ({open_str}–{sp_block_end.strftime('%H:%M')} IST)."
                elif local_time >= sp_exit_start and t_close > sp_exit_start:
                    window_status = "FORCE_EXIT_1510"
                    session_name = f"Special Session Square-Off ({special_name})"
                    guidance = f"{special_name} ending at {close_str} IST: close open MIS intraday positions."
                else:
                    window_status = "ACTIVE_INTRADAY"
                    entry_allowed = True
                    session_name = special_name or "Special Live Trading"
                    guidance = f"{ex} Special Live Session ({special_name}, {open_str}–{close_str} IST)."
            else:
                t_open_block_end = _parse_hhmm(sched.opening_block_end)
                t_late = _parse_hhmm(sched.no_new_entry_after)
                t_exit = _parse_hhmm(sched.force_exit_time)
                exit_dt = datetime.datetime.combine(local_date, t_exit, tzinfo=self._tz)
                seconds_to_force_exit = _seconds_between(now_dt, exit_dt) if now_dt < exit_dt else 0

                if local_time < t_open_block_end:
                    window_status = "OPENING_5M_BLOCK"
                    session_name = "Opening 5m Stabilization"
                    guidance = (
                        f"Time {hhmm} IST is in the {open_str}–{sched.opening_block_end} opening stabilization window: "
                        f"wait until {sched.opening_block_end} IST."
                    )
                elif local_time >= t_exit:
                    window_status = "FORCE_EXIT_1510"
                    session_name = "Intraday Square-Off Window"
                    guidance = (
                        f"Time {hhmm} IST >= {sched.force_exit_time} IST: close open intraday MIS cash positions "
                        f"before {close_str} IST auto square-off."
                    )
                elif local_time >= t_late:
                    window_status = "POST_1445_BLOCK"
                    session_name = "Late-Session No New Entries"
                    guidance = (
                        f"Time {hhmm} IST is after {sched.no_new_entry_after} IST: no fresh intraday entries; "
                        f"manage trailing stops before {sched.force_exit_time} IST exit."
                    )
                else:
                    window_status = "ACTIVE_INTRADAY"
                    entry_allowed = True
                    session_name = "Regular Equity Intraday"
                    guidance = (
                        f"{ex} regular trading active ({hhmm} IST · {open_str}–{close_str} IST). "
                        f"Intraday square-off alert at {sched.force_exit_time} IST."
                    )

        return {
            "exchange": ex,
            "segment": ex_cal.segment,
            "status": status,
            "status_label": build_status_label(ex, status),
            "is_open": is_open,
            "is_trading_day": is_trading_day,
            "is_weekend": is_weekend,
            "is_holiday": holiday_name is not None,
            "holiday_name": holiday_name,
            "is_special_session": is_special,
            "special_session_name": special_name,
            "daily_locked": bool(daily_locked),
            "date": date_iso,
            "day": now_dt.strftime("%A"),
            "time_ist": now_dt.strftime("%H:%M:%S"),
            "hhmm": hhmm,
            "timezone": dataset.timezone,
            "calculated_at": now_dt.isoformat(timespec="seconds"),
            "calendar_verified": True,
            "holiday_source": ex_cal.source,
            "error": None,
            "session": {
                "name": session_name,
                "window_status": window_status,
                "entry_allowed": entry_allowed,
                "pre_open_start": pre_str,
                "regular_open": open_str,
                "regular_close": close_str,
                "post_market_end": post_str,
                "opening_block_end": sched.opening_block_end,
                "no_new_entry_after": sched.no_new_entry_after,
                "force_exit_time": sched.force_exit_time,
                "seconds_to_close": seconds_to_close,
                "seconds_to_force_exit": seconds_to_force_exit,
                "guidance": guidance,
            },
            "next_open": self._find_next_open(ex_cal, now_dt),
        }

    def get_market_status(
        self,
        now: Optional[datetime.datetime] = None,
        daily_locked: bool = False,
        latest_data_ist: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Evaluate both NSE and BSE independently and return unified dashboard/API payload."""
        now_dt = to_ist(now, clock=self.clock, tz_info=self._tz)
        nse = self.evaluate_exchange("NSE", now=now_dt, daily_locked=daily_locked)
        bse = self.evaluate_exchange("BSE", now=now_dt, daily_locked=daily_locked)

        is_live = bool(nse["is_open"])
        if not nse["calendar_verified"]:
            freshness_label = (
                f"Last data as of {latest_data_ist} (market status unverified)"
                if latest_data_ist
                else "Market status unverified"
            )
        elif is_live:
            freshness_label = f"Live session · updated {latest_data_ist}" if latest_data_ist else "Live session active"
        else:
            freshness_label = (
                f"Last data as of {latest_data_ist} (market not live)"
                if latest_data_ist
                else "No live session active"
            )

        out = dict(nse)
        out["exchanges"] = {"NSE": nse, "BSE": bse}
        out["data_freshness"] = {
            "latest_data_ist": latest_data_ist or None,
            "is_live_market": is_live,
            "label": freshness_label,
        }
        return out

    def sync_live_holidays(self, timeout_sec: float = 8.0) -> Dict[str, Any]:
        """
        Attempt non-destructive refresh of NSE/BSE future holidays from NSE public circular endpoint.
        Preserves verified local calendar on failure (never fabricates open status).
        """
        try:
            fetched = fetch_nse_holidays_live(timeout_sec=timeout_sec)
        except Exception as exc:
            return {"ok": False, "updated": 0, "error": str(exc)}

        if not fetched:
            return {"ok": False, "updated": 0, "error": "Empty holiday payload"}

        try:
            raw = load_calendar_file(self.calendar_path)
            years_set = set(int(y) for y in raw.get("covered_years", []) if y is not None)
            added = 0
            for iso_date, desc in fetched.items():
                try:
                    yr = int(str(iso_date)[:4])
                    years_set.add(yr)
                except Exception:
                    continue
                for ex in ("NSE", "BSE"):
                    ex_block = raw.get("exchanges", {}).get(ex)
                    if not isinstance(ex_block, dict):
                        continue
                    ex_holidays = ex_block.setdefault("holidays", {})
                    if iso_date not in ex_holidays:
                        ex_holidays[iso_date] = desc
                        added += 1
                    ex_block["covered_years"] = sorted(set(ex_block.get("covered_years", [])) | years_set)
            raw["covered_years"] = sorted(years_set)
            if added > 0:
                with open(self.calendar_path, "w", encoding="utf-8") as f:
                    json.dump(raw, f, indent=2)
                    f.write("\n")
                self.invalidate_cache()
            return {"ok": True, "updated": added, "covered_years": raw["covered_years"]}
        except Exception as exc:
            return {"ok": False, "updated": 0, "error": str(exc)}


# Shared singleton instance used across backend engines & API
default_market_calendar = MarketCalendarService()


def get_market_status(
    now: Optional[datetime.datetime] = None,
    daily_locked: bool = False,
    latest_data_ist: Optional[str] = None,
) -> Dict[str, Any]:
    return default_market_calendar.get_market_status(
        now=now,
        daily_locked=daily_locked,
        latest_data_ist=latest_data_ist,
    )


def get_exchange_status(
    exchange: str = "NSE",
    now: Optional[datetime.datetime] = None,
    daily_locked: bool = False,
) -> Dict[str, Any]:
    return default_market_calendar.evaluate_exchange(
        exchange=exchange,
        now=now,
        daily_locked=daily_locked,
    )
