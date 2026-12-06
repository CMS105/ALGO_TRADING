"""
tests/test_market_calendar.py — Deterministic controllable-clock tests for
core.market_calendar, orchestrator risk banner, agents, and FastAPI endpoints.
"""

import datetime
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import MarketSessionConfig
from core.market_calendar import (
    CalendarLoadError,
    IST_TZ,
    MarketCalendarService,
    MarketStatus,
)
from core.storage import AssistantStorage


def _ist(year: int, month: int, day: int, hour: int, minute: int = 0, second: int = 0) -> datetime.datetime:
    return datetime.datetime(year, month, day, hour, minute, second, tzinfo=IST_TZ)


def test_sunday_and_saturday_closed():
    # Regression test for reported live bug: Sunday Dec 6, 2026 displayed NSE OPEN at 10:44 IST
    cal_sun_morning = MarketCalendarService(clock=lambda: _ist(2026, 12, 6, 10, 0))
    res_sun_nse = cal_sun_morning.evaluate_exchange("NSE")
    res_sun_bse = cal_sun_morning.evaluate_exchange("BSE")

    assert res_sun_nse["status"] == MarketStatus.CLOSED.value
    assert res_sun_nse["status_label"] == "NSE CLOSED"
    assert res_sun_nse["is_open"] is False
    assert res_sun_nse["is_weekend"] is True
    assert res_sun_nse["calendar_verified"] is True
    assert res_sun_nse["session"]["window_status"] == "MARKET_CLOSED"

    assert res_sun_bse["status"] == MarketStatus.CLOSED.value
    assert res_sun_bse["status_label"] == "BSE CLOSED"
    assert res_sun_bse["is_open"] is False

    # Exact reported timestamp Sunday 2026-12-06 10:44 IST
    res_1044 = cal_sun_morning.get_market_status(now=_ist(2026, 12, 6, 10, 44))
    assert res_1044["status"] == MarketStatus.CLOSED.value
    assert res_1044["status_label"] == "NSE CLOSED"
    assert res_1044["data_freshness"]["is_live_market"] is False

    # Saturday at 11:00 IST -> CLOSED
    cal_sat = MarketCalendarService(clock=lambda: _ist(2026, 12, 5, 11, 0))
    sat_nse = cal_sat.evaluate_exchange("NSE")
    sat_bse = cal_sat.evaluate_exchange("BSE")
    assert sat_nse["status"] == MarketStatus.CLOSED.value
    assert sat_nse["is_weekend"] is True
    assert sat_bse["status"] == MarketStatus.CLOSED.value


def test_normal_trading_weekday_sessions():
    # Thursday Dec 3, 2026 (verified normal trading weekday)
    svc = MarketCalendarService()

    # Early morning 07:30 IST -> CLOSED
    early = svc.evaluate_exchange("NSE", now=_ist(2026, 12, 3, 7, 30))
    assert early["status"] == MarketStatus.CLOSED.value
    assert early["status_label"] == "NSE CLOSED"
    assert early["is_open"] is False

    # Normal trading weekday at 08:45 IST -> PRE_OPEN
    pre = svc.evaluate_exchange("NSE", now=_ist(2026, 12, 3, 8, 45))
    assert pre["status"] == MarketStatus.PRE_OPEN.value
    assert pre["status_label"] == "NSE PRE-OPEN"
    assert pre["is_open"] is False
    assert pre["session"]["entry_allowed"] is False

    # Normal trading weekday at 10:30 IST -> OPEN
    live = svc.evaluate_exchange("NSE", now=_ist(2026, 12, 3, 10, 30))
    assert live["status"] == MarketStatus.OPEN.value
    assert live["status_label"] == "NSE OPEN"
    assert live["is_open"] is True
    assert live["session"]["window_status"] == "ACTIVE_INTRADAY"
    assert live["session"]["entry_allowed"] is True

    # Normal trading weekday at 16:00 IST -> POST_MARKET
    post = svc.evaluate_exchange("NSE", now=_ist(2026, 12, 3, 16, 0))
    assert post["status"] == MarketStatus.POST_MARKET.value
    assert post["status_label"] == "NSE POST-MARKET"
    assert post["is_open"] is False

    # Late night 21:00 IST -> CLOSED
    night = svc.evaluate_exchange("NSE", now=_ist(2026, 12, 3, 21, 0))
    assert night["status"] == MarketStatus.CLOSED.value

    # Custom session timing configuration overrides defaults cleanly
    custom_cfg = MarketSessionConfig(
        PRE_OPEN_START="09:00",
        REGULAR_OPEN="09:15",
        REGULAR_CLOSE="15:30",
        POST_MARKET_END="16:00",
    )
    custom_svc = MarketCalendarService(market_config=custom_cfg)
    assert custom_svc.evaluate_exchange("NSE", now=_ist(2026, 12, 3, 8, 45))["status"] == MarketStatus.CLOSED.value
    assert custom_svc.evaluate_exchange("NSE", now=_ist(2026, 12, 3, 9, 5))["status"] == MarketStatus.PRE_OPEN.value


def test_official_exchange_holidays():
    svc = MarketCalendarService()

    for d_tuple, expected_desc in [
        ((2026, 1, 15, 10, 30), "Election"),
        ((2026, 1, 26, 11, 0), "Republic Day"),
        ((2026, 12, 25, 10, 30), "Christmas"),
    ]:
        st_nse = svc.evaluate_exchange("NSE", now=_ist(*d_tuple))
        st_bse = svc.evaluate_exchange("BSE", now=_ist(*d_tuple))
        assert st_nse["status"] == MarketStatus.HOLIDAY.value
        assert st_nse["status_label"] == "NSE HOLIDAY"
        assert st_nse["is_open"] is False
        assert st_nse["is_holiday"] is True
        assert expected_desc in (st_nse["holiday_name"] or "")
        assert st_bse["status"] == MarketStatus.HOLIDAY.value
        assert st_bse["status_label"] == "BSE HOLIDAY"


def test_calendar_failure_returns_unknown_and_never_open(tmp_path):
    # 1. Missing calendar file at active weekday hours
    missing_svc = MarketCalendarService(
        calendar_path=str(tmp_path / "does_not_exist.json"),
        clock=lambda: _ist(2026, 12, 3, 10, 30),
    )
    res_missing = missing_svc.evaluate_exchange("NSE")
    assert res_missing["status"] == MarketStatus.UNKNOWN.value
    assert res_missing["status_label"] == "NSE STATUS UNAVAILABLE"
    assert res_missing["is_open"] is False
    assert res_missing["calendar_verified"] is False
    assert res_missing["error"]

    # 2. Corrupt JSON calendar
    bad_file = tmp_path / "corrupt.json"
    bad_file.write_text("{broken json", encoding="utf-8")
    corrupt_svc = MarketCalendarService(calendar_path=str(bad_file), clock=lambda: _ist(2026, 12, 3, 10, 30))
    res_corrupt = corrupt_svc.evaluate_exchange("NSE")
    assert res_corrupt["status"] == MarketStatus.UNKNOWN.value
    assert res_corrupt["is_open"] is False
    assert res_corrupt["calendar_verified"] is False

    # 3. Failing loader exception
    def failing_loader():
        raise CalendarLoadError("NSE holiday upstream HTTP 503")

    loader_svc = MarketCalendarService(calendar_loader=failing_loader, clock=lambda: _ist(2026, 12, 3, 10, 30))
    res_loader = loader_svc.evaluate_exchange("NSE")
    assert res_loader["status"] == MarketStatus.UNKNOWN.value
    assert res_loader["is_open"] is False
    assert "503" in (res_loader["error"] or "")

    # 4. Uncovered year (e.g. 2030 when only 2025-2026 verified) fails closed to UNKNOWN
    uncovered_svc = MarketCalendarService(clock=lambda: _ist(2030, 5, 14, 11, 0))
    res_uncovered = uncovered_svc.evaluate_exchange("NSE")
    assert res_uncovered["status"] == MarketStatus.UNKNOWN.value
    assert res_uncovered["calendar_verified"] is False
    assert "2030" in (res_uncovered["error"] or "")


def test_nse_and_bse_independent_holiday_differences():
    custom_calendar = {
        "schema_version": 1,
        "source": "Synthetic Exchange Divergence Test Calendar",
        "timezone": "Asia/Kolkata",
        "covered_years": [2026],
        "exchanges": {
            "NSE": {
                "name": "NSE",
                "segment": "EQ",
                "holidays": {"2026-07-10": "NSE Clearing Migration Holiday"},
                "special_sessions": {},
            },
            "BSE": {
                "name": "BSE",
                "segment": "EQ",
                "holidays": {"2026-07-13": "BSE Regional Bank Holiday"},
                "special_sessions": {},
            },
        },
    }
    svc = MarketCalendarService(calendar_data=custom_calendar)

    # On 2026-07-10 (Friday): NSE is HOLIDAY, BSE is OPEN
    res_fri = svc.get_market_status(now=_ist(2026, 7, 10, 10, 30))
    assert res_fri["exchanges"]["NSE"]["status"] == MarketStatus.HOLIDAY.value
    assert res_fri["exchanges"]["NSE"]["status_label"] == "NSE HOLIDAY"
    assert res_fri["exchanges"]["BSE"]["status"] == MarketStatus.OPEN.value
    assert res_fri["exchanges"]["BSE"]["status_label"] == "BSE OPEN"

    # On 2026-07-13 (Monday): NSE is OPEN, BSE is HOLIDAY
    res_mon = svc.get_market_status(now=_ist(2026, 7, 13, 10, 30))
    assert res_mon["exchanges"]["NSE"]["status"] == MarketStatus.OPEN.value
    assert res_mon["exchanges"]["BSE"]["status"] == MarketStatus.HOLIDAY.value
    assert res_mon["exchanges"]["BSE"]["status_label"] == "BSE HOLIDAY"


def test_timezone_conversion_and_date_boundaries():
    svc = MarketCalendarService()

    # Exact IST open/close boundary converted from UTC
    # 03:44:59 UTC == 09:14:59 IST on Fri 2026-12-04 -> PRE_OPEN
    dt_0914 = datetime.datetime(2026, 12, 4, 3, 44, 59, tzinfo=datetime.timezone.utc)
    assert svc.evaluate_exchange("NSE", now=dt_0914)["status"] == MarketStatus.PRE_OPEN.value

    # 03:45:00 UTC == 09:15:00 IST on Fri 2026-12-04 -> OPEN
    dt_0915 = datetime.datetime(2026, 12, 4, 3, 45, 0, tzinfo=datetime.timezone.utc)
    assert svc.evaluate_exchange("NSE", now=dt_0915)["status"] == MarketStatus.OPEN.value

    # 09:59:59 UTC == 15:29:59 IST on Fri 2026-12-04 -> OPEN
    dt_1529 = datetime.datetime(2026, 12, 4, 9, 59, 59, tzinfo=datetime.timezone.utc)
    assert svc.evaluate_exchange("NSE", now=dt_1529)["status"] == MarketStatus.OPEN.value

    # 10:00:00 UTC == 15:30:00 IST on Fri 2026-12-04 -> POST_MARKET
    dt_1530 = datetime.datetime(2026, 12, 4, 10, 0, 0, tzinfo=datetime.timezone.utc)
    assert svc.evaluate_exchange("NSE", now=dt_1530)["status"] == MarketStatus.POST_MARKET.value

    # Date boundary across midnight IST:
    # Sun Dec 6 18:35 UTC == Mon Dec 7 00:05 IST (date should roll to 2026-12-07 Monday, is_weekend=False)
    dt_mon_early_utc = datetime.datetime(2026, 12, 6, 18, 35, tzinfo=datetime.timezone.utc)
    st_mon = svc.evaluate_exchange("NSE", now=dt_mon_early_utc)
    assert st_mon["date"] == "2026-12-07"
    assert st_mon["day"] == "Monday"
    assert st_mon["is_weekend"] is False
    assert st_mon["status"] == MarketStatus.CLOSED.value

    # Fri Dec 25 holiday boundary from Dec 24 19:00 UTC == Dec 25 00:30 IST -> HOLIDAY
    dt_xmas_utc = datetime.datetime(2026, 12, 24, 19, 0, tzinfo=datetime.timezone.utc)
    st_xmas = svc.evaluate_exchange("NSE", now=dt_xmas_utc)
    assert st_xmas["date"] == "2026-12-25"
    assert st_xmas["status"] == MarketStatus.HOLIDAY.value


def test_special_trading_sessions():
    svc = MarketCalendarService()

    # 1. Union Budget 2026 Special Live Trading Session (Sunday Feb 1, 2026)
    budget_pre = svc.evaluate_exchange("NSE", now=_ist(2026, 2, 1, 9, 5))
    budget_open = svc.evaluate_exchange("NSE", now=_ist(2026, 2, 1, 11, 30))
    budget_post = svc.evaluate_exchange("NSE", now=_ist(2026, 2, 1, 15, 45))
    budget_closed = svc.evaluate_exchange("NSE", now=_ist(2026, 2, 1, 18, 0))
    assert budget_pre["status"] == MarketStatus.PRE_OPEN.value
    assert budget_open["status"] == MarketStatus.OPEN.value
    assert budget_open["is_special_session"] is True
    assert "Budget" in (budget_open["special_session_name"] or "")
    assert budget_post["status"] == MarketStatus.POST_MARKET.value
    assert budget_closed["status"] == MarketStatus.CLOSED.value

    # 2. Diwali Muhurat Trading on Sunday Nov 8, 2026 (14:20-15:30 IST)
    assert svc.evaluate_exchange("NSE", now=_ist(2026, 11, 8, 11, 0))["status"] == MarketStatus.CLOSED.value
    assert svc.evaluate_exchange("NSE", now=_ist(2026, 11, 8, 14, 10))["status"] == MarketStatus.PRE_OPEN.value
    assert svc.evaluate_exchange("NSE", now=_ist(2026, 11, 8, 14, 45))["status"] == MarketStatus.OPEN.value

    # 3. Weekday Diwali Holiday + Muhurat Trading on Tue Oct 21, 2025
    assert svc.evaluate_exchange("NSE", now=_ist(2025, 10, 21, 11, 0))["status"] == MarketStatus.HOLIDAY.value
    assert svc.evaluate_exchange("NSE", now=_ist(2025, 10, 21, 14, 0))["status"] == MarketStatus.OPEN.value


def test_orchestrator_and_api_market_status_integration(tmp_path, monkeypatch):
    from engine.orchestrator import MultiAgentOrchestrator
    import web_server as fastapi_app

    db_file = tmp_path / "cal_test.db"
    storage = AssistantStorage(str(db_file))

    # Controlled Sunday Dec 6, 2026 10:44 IST clock inside Orchestrator
    sun_cal = MarketCalendarService(clock=lambda: _ist(2026, 12, 6, 10, 44))
    orch = MultiAgentOrchestrator(storage=storage, market_calendar=sun_cal)
    orch.scanner_updated_ist = "2026-12-04 15:30:00 IST"
    banner = orch._compute_risk_banner({"daily_locked": False, "trades_today": 0}, {})
    assert banner["window_status"] == "MARKET_CLOSED"
    assert banner["market_status"] == MarketStatus.CLOSED.value
    assert banner["status_label"] == "NSE CLOSED"
    assert banner["market_open"] is False
    assert banner["exchanges"]["BSE"]["status_label"] == "BSE CLOSED"
    assert banner["data_freshness"]["is_live_market"] is False

    # FastAPI endpoint integration on patched orchestrator calendar
    monkeypatch.setattr(fastapi_app.ORCH, "market_calendar", sun_cal)
    client = TestClient(fastapi_app.app)

    r_ms = client.get("/api/market-status")
    assert r_ms.status_code == 200
    body = r_ms.json()
    assert body["exchange"] == "NSE"
    assert body["status"] == MarketStatus.CLOSED.value
    assert body["status_label"] == "NSE CLOSED"
    assert body["timezone"] == "Asia/Kolkata"
    assert body["date"] == "2026-12-06"
    assert body["calendar_verified"] is True
    assert body["exchanges"]["BSE"]["status"] == MarketStatus.CLOSED.value
    assert "calculated_at" in body and "session" in body

    # Simulate holiday-calendar failure through API -> must return UNKNOWN & error cleanly
    broken_cal = MarketCalendarService(
        calendar_loader=lambda: json.loads("{invalid"),
        clock=lambda: _ist(2026, 12, 3, 10, 30),
    )
    monkeypatch.setattr(fastapi_app.ORCH, "market_calendar", broken_cal)
    r_fail = client.get("/api/market-status")
    assert r_fail.status_code == 200
    fail_body = r_fail.json()
    assert fail_body["status"] == MarketStatus.UNKNOWN.value
    assert fail_body["status_label"] == "NSE STATUS UNAVAILABLE"
    assert fail_body["is_open"] is False
    assert fail_body["calendar_verified"] is False
    assert fail_body["error"]
    assert fail_body["data_freshness"]["is_live_market"] is False

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    st = r_state.json()
    assert st["market_status"]["status"] == MarketStatus.UNKNOWN.value
    assert st["risk_banner"]["window_status"] == "STATUS_UNAVAILABLE"
    assert st["risk_banner"]["market_open"] is False
