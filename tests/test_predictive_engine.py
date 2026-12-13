import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import web_server
from core.daily_report import collect_daily_report_snapshot, generate_and_store_daily_report
from core.jobs import JobType, MarketSchedulePlanner
from core.market_data import FreshnessStatus, ValidationStatus
from core.paper_trading import PaperTradingEngine
from core.predictions import PredictionService
from core.predictions.features import (
    FEATURE_NAMES,
    build_forecast_feature_frame,
    classify_detailed_market_regime,
    normalize_timeframe,
)
from core.rl.experience_adapter import attach_validated_forecast_context
from core.rl.observation import OBSERVATION_DIM
from core.storage import AssistantStorage, IST


def _make_ohlcv_df(
    bars: int = 140,
    freq: str = "15min",
    start_price: float = 2500.0,
    drift: float = 0.0008,
    end_ts: Optional[str] = None,
    seed: int = 42,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    end_dt = pd.Timestamp(end_ts, tz=IST) if end_ts else pd.Timestamp("2026-12-10 15:15:00", tz=IST)
    idx = pd.date_range(end=end_dt, periods=bars, freq=freq)
    closes = [float(start_price)]
    for i in range(1, bars):
        cyc = 0.0012 * np.sin(i / 6.0)
        shock = float(rng.normal(drift + cyc, 0.0045))
        closes.append(max(50.0, closes[-1] * (1.0 + shock)))
    rows = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c * 0.999
        spread = abs(c - o) + c * float(rng.uniform(0.0015, 0.0045))
        h = max(o, c) + spread * 0.55
        l = max(1.0, min(o, c) - spread * 0.55)
        v = float(rng.integers(50_000, 350_000))
        rows.append({"Open": o, "High": h, "Low": l, "Close": c, "Volume": v})
    return pd.DataFrame(rows, index=idx)


def test_data_quality_gates_freshness_and_incomplete_bar_handling(tmp_path):
    storage = AssistantStorage(str(tmp_path / "pred_dq.db"))
    svc = PredictionService(storage)

    # 1. Empty / missing -> UNAVAILABLE
    dq_empty = svc.assess_prediction_data_quality("RELIANCE", df=pd.DataFrame(), quality={"validation_status": "EMPTY"})
    assert not dq_empty["ok"]
    assert dq_empty["data_state"] == "UNAVAILABLE"

    # 2. Invalid OHLC (High < Low) -> rejected
    bad_df = _make_ohlcv_df(90)
    bad_df.iloc[10, bad_df.columns.get_loc("Low")] = float(bad_df.iloc[10]["High"]) + 20.0
    dq_bad = svc.assess_prediction_data_quality(
        "RELIANCE",
        df=bad_df,
        quality={"provider": "yfinance", "freshness": FreshnessStatus.DELAYED.value, "validation_status": ValidationStatus.OK.value},
    )
    assert not dq_bad["ok"]
    assert dq_bad["validation_status"] == "INVALID_OHLC"

    # 3. Insufficient bars (< 65) -> rejected
    short_df = _make_ohlcv_df(40)
    dq_short = svc.assess_prediction_data_quality(
        "RELIANCE",
        df=short_df,
        quality={"provider": "yfinance", "freshness": FreshnessStatus.DELAYED.value, "validation_status": ValidationStatus.OK.value},
    )
    assert not dq_short["ok"]
    assert dq_short["validation_status"] == "INSUFFICIENT_BARS"

    # 4. Yahoo Finance NEVER labeled LIVE even if fresh during market open + incomplete bar stripped unless provisional
    ok_df = _make_ohlcv_df(100)
    dq_yf = svc.assess_prediction_data_quality(
        "RELIANCE",
        timeframe="15m",
        df=ok_df,
        quality={"provider": "yfinance", "freshness": FreshnessStatus.FRESH.value, "validation_status": ValidationStatus.OK.value, "is_realtime": False},
        is_market_open=True,
        provisional_mode=False,
    )
    assert dq_yf["ok"]
    assert dq_yf["data_state"] == "DELAYED"
    assert dq_yf["bars_count"] == 99  # trailing live bar stripped

    dq_prov = svc.assess_prediction_data_quality(
        "RELIANCE",
        timeframe="15m",
        df=ok_df,
        quality={"provider": "yfinance", "freshness": FreshnessStatus.FRESH.value, "validation_status": ValidationStatus.OK.value, "is_realtime": False},
        is_market_open=True,
        provisional_mode=True,
    )
    assert dq_prov["bars_count"] == 100

    # 5. Market closed -> HISTORICAL; STALE blocked unless research_mode=True
    dq_closed = svc.assess_prediction_data_quality(
        "RELIANCE",
        df=ok_df,
        quality={"provider": "yfinance", "freshness": FreshnessStatus.DELAYED.value, "validation_status": ValidationStatus.OK.value},
        is_market_open=False,
    )
    assert dq_closed["ok"]
    assert dq_closed["data_state"] == "HISTORICAL"

    dq_stale_block = svc.assess_prediction_data_quality(
        "RELIANCE",
        df=ok_df,
        quality={"provider": "yfinance", "freshness": FreshnessStatus.STALE.value, "validation_status": ValidationStatus.OK.value, "age_seconds": 9999},
        research_mode=False,
    )
    assert not dq_stale_block["ok"]
    assert dq_stale_block["data_state"] == "STALE"


def test_leakage_free_features_and_replay_invariance(tmp_path):
    storage = AssistantStorage(str(tmp_path / "pred_leak.db"))
    svc = PredictionService(storage)

    df_orig = _make_ohlcv_df(140, freq="1D", end_ts="2026-12-10 15:15:00", seed=7)
    cutoff_date = str(df_orig.index[99])[:10]

    # Mutate all future bars after cutoff wildly (+65% jump)
    df_mut = df_orig.copy()
    for col in ("Open", "High", "Low", "Close"):
        df_mut.iloc[100:, df_mut.columns.get_loc(col)] *= 1.65

    # Explicit causal feature pipeline checks & missing data transparency
    feat_df, missing = build_forecast_feature_frame(df_orig)
    assert len(feat_df) == len(df_orig)
    assert "delivery_volume" in missing
    assert "india_vix" in missing
    assert all(c in feat_df.columns for c in FEATURE_NAMES)

    reg = classify_detailed_market_regime(df_orig)
    assert reg["regime"] in {
        "STRONG_BULLISH", "WEAK_BULLISH", "SIDEWAYS",
        "WEAK_BEARISH", "STRONG_BEARISH", "HIGH_VOLATILITY", "LOW_VOLATILITY",
    }

    rep1 = svc.run_historical_replay("RELIANCE", replay_date=cutoff_date, timeframe="1d", horizon=5, df_override=df_orig)
    rep2 = svc.run_historical_replay("RELIANCE", replay_date=cutoff_date, timeframe="1d", horizon=5, df_override=df_mut)
    assert rep1["ok"] and rep2["ok"]
    assert rep1["predicted_candles"] == rep2["predicted_candles"]
    assert rep1["starting_price"] == rep2["starting_price"]
    assert rep1["actual_future_candles"][0]["close"] != rep2["actual_future_candles"][0]["close"]


def test_numerical_forecast_cones_scenarios_smc_and_disagreements(tmp_path):
    storage = AssistantStorage(str(tmp_path / "pred_gen.db"))
    df = _make_ohlcv_df(140, freq="15min", drift=0.001, seed=99)

    # Inject minimal mock specialist agents with deliberate disagreement
    class _AgentStub:
        def __init__(self, bias, conf, data=None):
            self._r = SimpleNamespace(
                bias=bias,
                confidence=conf,
                data=data or {},
                to_dict=lambda: {"bias": bias, "confidence": conf, "data": data or {}, "reasons": [f"Stub {bias}"]},
            )

        def analyze_df(self, sym, frame):
            return self._r

        def analyze(self, sym):
            return self._r

    mock_orch = SimpleNamespace(
        tech=_AgentStub("BULLISH", 74, {"rsi": 62.5, "vwap": float(df["Close"].iloc[-1]) * 0.995}),
        smc=_AgentStub(
            "BEARISH",
            68,
            {
                "zones": [
                    {
                        "kind": "OB_BEARISH",
                        "direction": "BEARISH",
                        "low": float(df["Close"].iloc[-1]) * 0.996,
                        "high": float(df["Close"].iloc[-1]) * 1.008,
                        "label": "OB Supply",
                    }
                ]
            },
        ),
        pattern=_AgentStub("NEUTRAL", 50, {"patterns": []}),
        news_agent=_AgentStub("NEUTRAL", 45, {}),
        scanner_stocks=[{"symbol": "RELIANCE", "sector": "ENERGY"}],
        latest_quotes={"^NSEI": {"pct_change": 0.45}},
    )
    svc = PredictionService(storage, orchestrator=mock_orch)
    qual = {"provider": "yfinance", "freshness": FreshnessStatus.DELAYED.value, "validation_status": ValidationStatus.OK.value}

    out = svc.generate_forecast(
        "RELIANCE",
        exchange="NSE",
        timeframe="15m",
        horizon=8,
        df_override=df,
        quality_override=qual,
        is_market_open=False,
        research_mode=True,
    )
    assert out["ok"]
    fc = out["forecast"]
    candles = fc["candles"]
    assert len(candles) == 8

    # Probabilities sum cleanly
    prob_sum = fc["prob_bullish"] + fc["prob_sideways"] + fc["prob_bearish"]
    assert 0.98 <= prob_sum <= 1.02

    # Monotonic quantiles + valid OHLC bounds + widening intervals across horizon
    for c in candles:
        assert c["predicted_low"] <= min(c["predicted_open"], c["predicted_close"]) + 1e-6
        assert c["predicted_high"] >= max(c["predicted_open"], c["predicted_close"]) - 1e-6
        assert c["quantile_90_lower"] <= c["quantile_80_lower"] <= c["quantile_50_lower"] <= c["predicted_close"]
        assert c["predicted_close"] <= c["quantile_50_upper"] <= c["quantile_80_upper"] <= c["quantile_90_upper"]
    w1 = candles[0]["quantile_80_upper"] - candles[0]["quantile_80_lower"]
    w8 = candles[-1]["quantile_80_upper"] - candles[-1]["quantile_80_lower"]
    assert w8 >= w1

    # Conditional scenarios + Predictive SMC clearly distinct ([HYPOTHESIS]) + disagreements preserved
    sc_types = {s["scenario_type"] for s in fc["scenarios"]}
    assert sc_types == {"BULLISH", "BASE", "BEARISH"}
    assert all(z["classification"] == "FORECAST_HYPOTHESIS" for z in fc["smc_predictions"])
    assert len(fc["evidence"]["disagreements"]) >= 1
    for section in ("observed_facts", "quantitative_model_outputs", "conditional_scenarios", "ai_generated_interpretation", "unknown_or_unavailable_information"):
        assert section in fc["evidence"]

    # Benchmark comparison must include all 4 naive baselines
    cmp_keys = set(fc["model_comparison"].keys())
    assert {"last_price", "random_walk", "historical_volatility", "simple_trend"}.issubset(cmp_keys)

    # Idempotency: repeat call returns exact existing forecast_id
    out2 = svc.generate_forecast(
        "RELIANCE",
        exchange="NSE",
        timeframe="15m",
        horizon=8,
        df_override=df,
        quality_override=qual,
        is_market_open=False,
        research_mode=True,
    )
    assert out2["forecast"]["forecast_id"] == fc["forecast_id"]

    # Drilldown explanation references forecast_id and model_version
    exp = svc.explain_element("RELIANCE", timeframe="15m", element_type="candle", step_index=2, forecast_id=fc["forecast_id"])
    assert exp["ok"] and exp["forecast_id"] == fc["forecast_id"] and exp["model_version"] == fc["model_version"]


def test_outcome_evaluation_accuracy_and_drift_detection(tmp_path):
    storage = AssistantStorage(str(tmp_path / "pred_eval.db"))
    svc = PredictionService(storage)
    full_df = _make_ohlcv_df(140, freq="15min", drift=-0.001, seed=123)
    train_df = full_df.iloc[:120].copy()
    qual = {"provider": "yfinance", "freshness": FreshnessStatus.DELAYED.value, "validation_status": ValidationStatus.OK.value}

    out = svc.generate_forecast("TCS", timeframe="15m", horizon=12, df_override=train_df, quality_override=qual, is_market_open=False)
    assert out["ok"]
    mver = out["forecast"]["model_version"]

    # Mutate future 12 bars strongly against predictions to trigger calibrated/directional drift
    drift_df = full_df.copy()
    for col in ("Open", "High", "Low", "Close"):
        drift_df.iloc[120:, drift_df.columns.get_loc(col)] *= 1.38

    ev_res = svc.evaluate_pending_forecasts(df_by_symbol_tf={("TCS", "15m"): drift_df}, limit=10)
    assert ev_res["ok"]
    assert ev_res["evaluated"] == 1

    perf = svc.repo.get_performance_summary(symbol="TCS", timeframe="15m")
    assert perf["counts"]["evaluated"] == 1
    assert perf["counts"]["pending_evaluation"] == 0
    assert perf["metrics"]["sample_size"] == 12
    assert perf["metrics"]["mae"] > 0

    mod = svc.repo.get_model_version(mver)
    assert mod["drift_status"] == "NEEDS_REVIEW"
    assert mod["approval_status"] == "NEEDS_REVIEW"


def test_governance_rl_separation_and_manual_paper_trade(tmp_path):
    storage = AssistantStorage(str(tmp_path / "pred_gov.db"))
    paper = PaperTradingEngine(storage)
    from agents.risk_agent import RiskAgent
    risk_ag = RiskAgent()

    class _OrchStub:
        def __init__(self):
            self.storage = storage
            self.risk_agent = risk_ag
            self.paper_engine = paper

    orch = _OrchStub()
    svc = PredictionService(storage, orchestrator=orch)
    df = _make_ohlcv_df(110, freq="15min", start_price=1200.0, seed=55)
    qual = {"provider": "yfinance", "freshness": FreshnessStatus.DELAYED.value, "validation_status": ValidationStatus.OK.value}

    gen = svc.generate_forecast("HDFCBANK", timeframe="15m", horizon=6, df_override=df, quality_override=qual, is_market_open=False)
    fc = gen["forecast"]
    mver = fc["model_version"]

    # Starts EXPERIMENTAL (no auto-promotion) and blocked from RL features
    assert svc.repo.get_model_version(mver)["approval_status"] == "EXPERIMENTAL"
    assert not svc.get_validated_forecast_features("HDFCBANK", timeframe="15m")["available"]

    # Approve via human governance
    svc.repo.set_model_approval(mver, "APPROVED", actor="operator", drift_status="OK")
    rl_feat = svc.get_validated_forecast_features("HDFCBANK", timeframe="15m")
    assert rl_feat["available"] and rl_feat["model_version"] == mver

    # Causal guard rejects forecast generated AFTER decision_ts
    causal_block = svc.get_validated_forecast_features("HDFCBANK", timeframe="15m", decision_ts="2020-01-01 09:15:00 IST")
    assert not causal_block["available"]

    # Attach to RL obs keeps 26-D schema intact
    obs_out = attach_validated_forecast_context({"symbol": "HDFCBANK", "features": [0.0] * OBSERVATION_DIM}, svc, "HDFCBANK", "15m")
    assert len(obs_out["features"]) == OBSERVATION_DIM
    assert obs_out["forecast_context"]["rl_policy_separated"] is True

    # Manual paper trade requires confirmation and RiskAgent approval
    with pytest.raises(ValueError):
        svc.create_paper_trade_from_forecast(fc["forecast_id"], "BUY", 1600.0, 1580.0, 1630.0, user_confirmed=False)

    px = float(fc["starting_price"])
    ok_paper = svc.create_paper_trade_from_forecast(
        fc["forecast_id"],
        "BUY",
        entry_price=px,
        stop_loss=round(px * 0.985, 2),
        target_1=round(px * 1.03, 2),
        target_2=round(px * 1.045, 2),
        user_confirmed=True,
    )
    assert ok_paper["ok"] and ok_paper["approved"]
    assert ok_paper["forecast_id"] == fc["forecast_id"]
    assert ok_paper["paper_result"]["accepted"] is True
    assert ok_paper["paper_result"]["position_id"]


def test_scheduler_daily_report_api_security_and_frontend_assets(tmp_path, monkeypatch):
    storage = AssistantStorage(str(tmp_path / "pred_api.db"))
    monkeypatch.setattr(web_server.ORCH, "storage", storage)
    monkeypatch.setattr(web_server.ORCH, "prediction_service", PredictionService(storage, orchestrator=web_server.ORCH))
    monkeypatch.setattr("core.daily_report.DATA_DIR", tmp_path)

    # 1. JobType enum + scheduler forecast jobs (intraday + post-market)
    planner = MarketSchedulePlanner(storage)
    assert normalize_timeframe("1H") == "1h"
    due_intraday = planner.compute_due_jobs(datetime.datetime(2026, 12, 11, 11, 0, tzinfo=IST))
    due_intraday_types = {j["job_type"] for j in due_intraday}
    assert {JobType.FORECAST_DATA_VALIDATION, JobType.FORECAST_GENERATION, JobType.FORECAST_OUTCOME_EVALUATION}.issubset(due_intraday_types)
    due_post = planner.compute_due_jobs(datetime.datetime(2026, 12, 11, 16, 20, tzinfo=IST))
    due_post_types = {j["job_type"] for j in due_post}
    assert {JobType.FORECAST_OUTCOME_EVALUATION, JobType.FORECAST_MODEL_MONITORING}.issubset(due_post_types)

    # 2. Daily Report snapshot carries separate predictive_analytics section
    snap = collect_daily_report_snapshot(storage, report_date="2026-12-13", trigger_mode="MANUAL")
    assert "predictive_analytics" in snap
    rep = generate_and_store_daily_report(storage, report_date="2026-12-13", trigger_mode="MANUAL", force=True)
    assert rep["status"] == "COMPLETED"

    # 3. API auth, validation, endpoints & UI static bundle serving
    monkeypatch.setenv("API_AUTH_TOKEN", "test_pred_secret")
    client = TestClient(web_server.app)

    assert client.get("/api/predictions/models").status_code == 200
    assert client.get("/api/predictions/performance/summary").status_code == 200
    assert client.get("/api/predictions/RELIANCE?timeframe=invalid_tf").status_code == 400
    assert client.get("/api/predictions/RELIANCE?timeframe=15m").status_code == 200
    assert client.post("/api/predictions/generate", json={"symbol": "RELIANCE", "timeframe": "15m"}).status_code == 401

    # Approve via X-API-Key requires confirm=true
    hdr = {"X-API-Key": "test_pred_secret"}
    assert client.post("/api/predictions/models/v_missing/approve", headers=hdr, json={"confirm": False}).status_code == 400
    assert client.get("/api/predictions/RELIANCE/history?timeframe=15m").status_code == 200
    assert client.get("/api/predictions/RELIANCE/scenarios?timeframe=15m").status_code == 200
    assert client.get("/api/predictions/RELIANCE/performance?timeframe=15m").status_code == 200

    # Rate limit check (populate _PRED_RATE_BUCKETS cleanly, then clear)
    import time as _t
    web_server._PRED_RATE_BUCKETS.clear()
    try:
        web_server._PRED_RATE_BUCKETS["testclient"] = [_t.time()] * 30
        r429 = client.get("/api/predictions/replay?symbol=RELIANCE&replay_date=2026-12-01&timeframe=15m")
        assert r429.status_code == 429
    finally:
        web_server._PRED_RATE_BUCKETS.clear()

    # Serve new JS frontend assets & route registrations
    for asset in ("/js/charts_predictive.js", "/js/views_predictive.js", "/js/router.js", "/app.js", "/js/views_trade.js"):
        r = client.get(asset)
        assert r.status_code == 200, asset

    router_txt = (Path(web_server.__file__).parent / "web" / "js" / "router.js").read_text(encoding="utf-8")
    assert "predictive-analytics" in router_txt
    assert "prediction-performance" in router_txt
    trade_txt = (Path(web_server.__file__).parent / "web" / "js" / "views_trade.js").read_text(encoding="utf-8")
    assert "pro-fc-btn" in trade_txt
    assert "drawProForecastOverlayCanvas" in trade_txt
    assert client.get("/index.html").status_code == 200
    assert "dx-hdr-ticker" in (Path(web_server.__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
    assert "dx-ticker-track" in (Path(web_server.__file__).parent / "web" / "styles.css").read_text(encoding="utf-8")
    assert "updateHeaderTickerTape" in (Path(web_server.__file__).parent / "web" / "app.js").read_text(encoding="utf-8")
