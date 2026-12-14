import datetime

from config import settings
from core.backtesting import IndiaEquityCostConfig
from core.jobs import JobType, MarketSchedulePlanner
from core.paper_trading import PaperRiskConfig, PaperTradingEngine
from core.storage import AssistantStorage, IST


def test_high_throughput_paper_trading_caps_and_2m_scheduler(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "ht_paper.db"))
    # Simulate production high-throughput paper env settings without touching real orders
    monkeypatch.setattr(settings.trading, "LIVE_VALIDATION_INTERVAL_MINUTES", 2)
    monkeypatch.setattr(settings.trading, "MAX_TRADES_PER_DAY", 60)
    monkeypatch.setattr(settings.trading, "MAX_CONCURRENT_POSITIONS", 10)
    monkeypatch.setattr(settings.trading, "MAX_POSITION_PCT", 10.0)
    monkeypatch.setattr(settings.trading, "PAPER_COOLDOWN_LOSSES_LIMIT", 20)
    monkeypatch.setattr(settings.trading, "MIN_ORDER_QTY", 1)
    monkeypatch.setattr(settings.trading, "MIN_NOTIONAL_INR", 3000.0)

    assert settings.trading.ALLOW_LIVE_ORDERS is False
    assert settings.trading.AUTO_EXECUTE is False
    assert settings.worker.RL_MIN_EXPERIENCES_FOR_TRAIN >= 300

    # 1. Scheduler enqueues LIVE_VALIDATION at 2-minute intervals cleanly
    planner = MarketSchedulePlanner(storage)
    j_1000 = planner.compute_due_jobs(datetime.datetime(2026, 12, 14, 10, 0, tzinfo=IST))
    j_1002 = planner.compute_due_jobs(datetime.datetime(2026, 12, 14, 10, 2, tzinfo=IST))
    k_1000 = next(j["idempotency_key"] for j in j_1000 if j["job_type"] == JobType.LIVE_VALIDATION)
    k_1002 = next(j["idempotency_key"] for j in j_1002 if j["job_type"] == JobType.LIVE_VALIDATION)
    assert k_1000 != k_1002
    assert "_2m_" in k_1000

    # 2. PaperTradingEngine supports > 3 simultaneous trades & higher cooldown limit
    pe = PaperTradingEngine(
        storage,
        risk_config=PaperRiskConfig(
            initial_capital_inr=100_000.0,
            risk_per_trade_pct=0.8,
            daily_loss_cap_pct=15.0,
            max_trades_per_day=60,
            max_open_positions=10,
            max_position_pct=10.0,
            min_order_qty=1,
            min_notional_inr=3000.0,
            cooldown_losses_limit=20,
        ),
        cost_config=IndiaEquityCostConfig(exchange="NSE", segment_mode="INTRADAY"),
    )
    t0 = datetime.datetime(2026, 12, 14, 10, 0, tzinfo=IST)
    # Previously locked at cooldown_losses_limit=3 -> still allowed up to 20
    storage.update_paper_account("default_paper", {"consecutive_losses": 4, "cooldown_active": 1})
    acct = pe.get_account_summary(now_dt=t0)
    assert acct["cooldown_active"] == 0

    accepted_cnt = 0
    for idx, sym in enumerate(["RELIANCE", "TCS", "INFY", "SBIN", "HDFCBANK", "ICICIBANK"]):
        entry_px = 500.0 + idx * 100.0
        res = pe.submit_simulated_entry(
            setup={
                "symbol": sym,
                "exchange": "NSE",
                "timeframe": "5m",
                "strategy_id": "ORB_MOMENTUM",
                "direction": "LONG" if idx % 2 == 0 else "SHORT",
                "entry_price": entry_px,
                "stop_loss": round(entry_px * 0.99, 2) if idx % 2 == 0 else round(entry_px * 1.01, 2),
                "targets": [round(entry_px * 1.03, 2) if idx % 2 == 0 else round(entry_px * 0.97, 2)],
                "data_timestamp": t0.isoformat(timespec="seconds"),
            },
            signal_id=f"sig_ht_{idx}",
            now_dt=t0,
            is_market_open=True,
            enforce_time_rules=True,
            immediate_fill=True,
        )
        if res.get("accepted"):
            accepted_cnt += 1
    assert accepted_cnt == 6
