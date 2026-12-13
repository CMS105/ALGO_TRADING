"""
core/predictions/service.py — End-to-End Predictive Chart & Evidence Service.

Handles strict input data validation (LIVE / DELAYED / STALE / HISTORICAL / UNAVAILABLE),
idempotent forecast generation, outcome evaluation, leakage-free historical replay,
model drift monitoring, governance approval/rollback, Telegram alert integration, and
explicit user-confirmed paper-trade routing through existing RiskAgent + PaperTradingEngine.
"""

from __future__ import annotations

import datetime
import hashlib
import uuid
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from core.market_data import FreshnessStatus, ValidationStatus, assess_dataframe_quality
from core.predictions.evidence import build_evidence_research, explain_forecast_element
from core.predictions.features import (
    FEATURE_SCHEMA_VERSION,
    SUPPORTED_TIMEFRAMES,
    normalize_timeframe,
    resample_1h_to_4h,
)
from core.predictions.models import train_evaluate_and_forecast
from core.predictions.repository import PredictionRepository
from core.predictions.scenarios import (
    build_pattern_forecasts,
    build_predictive_smc_events,
    build_price_scenarios,
)
from core.storage import AssistantStorage, IST, now_ist_str


class PredictionService:
    def __init__(
        self,
        storage: AssistantStorage,
        orchestrator: Optional[Any] = None,
    ):
        self.storage = storage
        self.repo = PredictionRepository(storage)
        self.orchestrator = orchestrator
        self._tg_cooldown_cache: Dict[str, float] = {}

    def _resolve_orchestrator_df(
        self,
        symbol: str,
        exchange: str,
        timeframe: str,
        allow_stale_cache: bool = False,
    ) -> Dict[str, Any]:
        spec = SUPPORTED_TIMEFRAMES[timeframe]
        fetch_tf = spec["interval"]
        fetch_period = spec["period"]
        orch = self.orchestrator
        if orch is None:
            from adapters.yfinance_adapter import YFinanceMarketAdapter
            adapter = YFinanceMarketAdapter(storage=self.storage)
            is_open = None
        else:
            adapter = getattr(orch, "market_adapter", None) or getattr(orch, "market", None)
            ms = orch.market_calendar.get_market_status()
            is_open = bool(ms.get("is_open"))

        res = adapter.get_ohlcv_with_meta(
            symbol,
            interval=fetch_tf,
            period=fetch_period,
            exchange=exchange,
            allow_stale_cache=allow_stale_cache,
            is_market_open=is_open,
        )
        df = res.get("df")
        quality = dict(res.get("quality") or {})
        if timeframe == "4h" and df is not None and not df.empty:
            df = resample_1h_to_4h(df)
            quality["timeframe"] = "4h"
            quality["bars_count"] = len(df)
        return {"df": df, "quality": quality, "is_market_open": is_open}

    def assess_prediction_data_quality(
        self,
        symbol: str,
        exchange: str = "NSE",
        timeframe: str = "15m",
        df: Optional[pd.DataFrame] = None,
        quality: Optional[Dict[str, Any]] = None,
        is_market_open: Optional[bool] = None,
        research_mode: bool = False,
        provisional_mode: bool = False,
    ) -> Dict[str, Any]:
        """
        Classify OHLCV data strictly into LIVE | DELAYED | STALE | HISTORICAL | UNAVAILABLE
        and reject invalid/incomplete/corrupt series before forecasting.
        """
        tf = normalize_timeframe(timeframe)
        if df is None:
            fetched = self._resolve_orchestrator_df(symbol, exchange, tf, allow_stale_cache=research_mode)
            df = fetched.get("df")
            quality = fetched.get("quality") or {}
            if is_market_open is None:
                is_market_open = fetched.get("is_market_open")

        if quality is None:
            quality = assess_dataframe_quality(
                df,
                symbol=symbol,
                exchange=exchange,
                timeframe=tf,
                provider="yfinance",
                is_market_open=is_market_open,
                is_realtime=False,
            ).to_dict()

        if df is None or df.empty:
            return {
                "ok": False,
                "data_state": "UNAVAILABLE",
                "validation_status": quality.get("validation_status") or "EMPTY",
                "data_provider": quality.get("provider") or "yfinance",
                "data_timestamp": quality.get("source_timestamp") or "",
                "bars_count": 0,
                "error": quality.get("error") or f"No {tf} market data available for {exchange}:{symbol}.",
                "quality": quality,
            }

        val_st = str(quality.get("validation_status") or ValidationStatus.OK.value)
        fresh = str(quality.get("freshness") or FreshnessStatus.DELAYED.value)
        provider = str(quality.get("provider") or "yfinance")
        age_sec = quality.get("age_seconds")

        # Validate OHLC integrity explicitly even for injected test DataFrames
        if any(col not in df.columns for col in ("Open", "High", "Low", "Close", "Volume")):
            return {
                "ok": False,
                "data_state": "UNAVAILABLE",
                "validation_status": "INVALID_COLUMNS",
                "data_provider": provider,
                "data_timestamp": quality.get("source_timestamp") or "",
                "bars_count": len(df),
                "error": "Missing required OHLCV columns.",
                "quality": quality,
            }

        c_vals = df["Close"].astype(float).values
        h_vals = df["High"].astype(float).values
        l_vals = df["Low"].astype(float).values
        if not np.all(np.isfinite(c_vals)) or np.any(c_vals <= 0) or np.any(h_vals < l_vals):
            return {
                "ok": False,
                "data_state": "UNAVAILABLE",
                "validation_status": "INVALID_OHLC",
                "data_provider": provider,
                "data_timestamp": quality.get("source_timestamp") or "",
                "bars_count": len(df),
                "error": "OHLC consistency check failed (non-finite, <=0, or High < Low).",
                "quality": quality,
            }

        if len(df) < 65:
            return {
                "ok": False,
                "data_state": "UNAVAILABLE",
                "validation_status": "INSUFFICIENT_BARS",
                "data_provider": provider,
                "data_timestamp": quality.get("source_timestamp") or "",
                "bars_count": len(df),
                "error": f"Insufficient completed {tf} candles ({len(df)} < 65 required).",
                "quality": quality,
            }

        # Strict Rule: Yahoo Finance / free historical feeds are NEVER labelled LIVE
        is_yf = "yfinance" in provider.lower() or "yahoo" in provider.lower() or "cache" in provider.lower()
        if fresh == FreshnessStatus.INVALID.value or val_st not in (ValidationStatus.OK.value,):
            return {
                "ok": False,
                "data_state": "UNAVAILABLE",
                "validation_status": val_st,
                "data_provider": provider,
                "data_timestamp": quality.get("source_timestamp") or "",
                "bars_count": len(df),
                "error": f"Data validation failed ({val_st}).",
                "quality": quality,
            }

        if fresh == FreshnessStatus.STALE.value:
            if not research_mode:
                return {
                    "ok": False,
                    "data_state": "STALE",
                    "validation_status": val_st,
                    "data_provider": provider,
                    "data_timestamp": quality.get("source_timestamp") or "",
                    "bars_count": len(df),
                    "error": f"Market data is STALE (age={age_sec}s); forecasting blocked unless research_mode=true.",
                    "quality": quality,
                }
            data_state = "HISTORICAL"
        elif is_market_open is False:
            data_state = "HISTORICAL"
        elif is_yf:
            data_state = "DELAYED"
        elif fresh == FreshnessStatus.FRESH.value and bool(quality.get("is_realtime")):
            data_state = "LIVE"
        else:
            data_state = "DELAYED"

        # Exclude potentially incomplete latest intrabar when market is live unless provisional_mode=True
        clean_df = df.copy()
        if is_market_open and not provisional_mode and tf in ("5m", "15m", "30m", "1h", "4h") and len(clean_df) > 66:
            clean_df = clean_df.iloc[:-1].copy()

        latest_ts = str(clean_df.index[-1]) if not clean_df.empty else str(quality.get("source_timestamp") or "")
        return {
            "ok": True,
            "data_state": data_state,
            "validation_status": val_st,
            "data_provider": provider,
            "data_timestamp": latest_ts,
            "bars_count": len(clean_df),
            "df": clean_df,
            "quality": quality,
        }

    def generate_forecast(
        self,
        symbol: str,
        exchange: str = "NSE",
        timeframe: str = "15m",
        horizon: Optional[int] = None,
        model_family: str = "ensemble_quantile",
        df_override: Optional[pd.DataFrame] = None,
        df_daily_override: Optional[pd.DataFrame] = None,
        quality_override: Optional[Dict[str, Any]] = None,
        is_market_open: Optional[bool] = None,
        research_mode: bool = True,
        provisional_mode: bool = False,
        notify_telegram: bool = False,
    ) -> Dict[str, Any]:
        """Validate data, run numerical models & multi-agent evidence, and persist in DB."""
        sym = str(symbol or "RELIANCE").strip().upper()
        ex = str(exchange or "NSE").strip().upper()
        tf = normalize_timeframe(timeframe)
        spec = SUPPORTED_TIMEFRAMES[tf]
        h = max(1, min(int(horizon or spec["default_horizon"]), 24))

        dq = self.assess_prediction_data_quality(
            sym,
            exchange=ex,
            timeframe=tf,
            df=df_override,
            quality=quality_override,
            is_market_open=is_market_open,
            research_mode=research_mode,
            provisional_mode=provisional_mode,
        )
        if not dq["ok"]:
            return {
                "ok": False,
                "symbol": sym,
                "exchange": ex,
                "timeframe": tf,
                "data_state": dq["data_state"],
                "error": dq["error"],
                "data_quality": dq,
            }

        clean_df: pd.DataFrame = dq["df"]

        # Optional daily frame & Nifty trend context
        df_daily = df_daily_override
        market_ctx: Dict[str, Any] = {}
        sector_name = "UNKNOWN"
        if self.orchestrator is not None:
            for item in getattr(self.orchestrator, "scanner_stocks", []) or []:
                if str(item.get("symbol") or "").upper() == sym:
                    sector_name = str(item.get("sector") or "UNKNOWN")
                    break
            if df_daily is None and tf != "1d":
                try:
                    d_res = self._resolve_orchestrator_df(sym, ex, "1d", allow_stale_cache=True)
                    df_daily = d_res.get("df")
                except Exception:
                    df_daily = None
            idx_sym = "^BSESN" if ex == "BSE" else "^NSEI"
            idx_q = (getattr(self.orchestrator, "latest_quotes", {}) or {}).get(idx_sym) or {}
            if idx_q.get("pct_change") is not None:
                market_ctx["nifty_trend_norm"] = float(np.clip(float(idx_q["pct_change"]) / 2.0, -1.0, 1.0))

        ml_out = train_evaluate_and_forecast(
            symbol=sym,
            df=clean_df,
            timeframe=tf,
            horizon=h,
            model_family=model_family,
            market_context=market_ctx,
        )
        if not ml_out.get("ok"):
            return {"ok": False, "symbol": sym, "exchange": ex, "timeframe": tf, "error": ml_out.get("error")}

        model_meta = ml_out["model_meta"]
        existing_m = self.repo.get_model_version(model_meta["version"])
        if existing_m and existing_m.get("approval_status") in ("APPROVED", "NEEDS_REVIEW", "REJECTED", "ROLLED_BACK"):
            model_meta["approval_status"] = existing_m["approval_status"]
            model_meta["approved_by"] = existing_m.get("approved_by") or ""
            model_meta["drift_status"] = existing_m.get("drift_status") or "OK"
        stored_model = self.repo.upsert_model_version(model_meta)

        # Specialist agent evidence reuse (zero duplicate agent pipeline)
        agent_outputs: Dict[str, Any] = {}
        observed_zones: List[Dict[str, Any]] = []
        confirmed_pats: List[Dict[str, Any]] = []
        assistant_agent = None
        if self.orchestrator is not None:
            assistant_agent = getattr(self.orchestrator, "assistant", None)
            try:
                tech_res = self.orchestrator.tech.analyze_df(sym, clean_df)
                agent_outputs["technical"] = tech_res.to_dict() if hasattr(tech_res, "to_dict") else tech_res
            except Exception:
                pass
            try:
                smc_res = self.orchestrator.smc.analyze_df(sym, clean_df)
                smc_dict = smc_res.to_dict() if hasattr(smc_res, "to_dict") else smc_res
                agent_outputs["smc"] = smc_dict
                observed_zones = (smc_dict.get("data") or {}).get("zones") or []
            except Exception:
                pass
            try:
                pat_res = self.orchestrator.pattern.analyze_df(sym, clean_df)
                pat_dict = pat_res.to_dict() if hasattr(pat_res, "to_dict") else pat_res
                agent_outputs["pattern"] = pat_dict
                confirmed_pats = (pat_dict.get("data") or {}).get("patterns") or []
            except Exception:
                pass
            try:
                news_res = self.orchestrator.news_agent.analyze(sym)
                agent_outputs["news"] = news_res.to_dict() if hasattr(news_res, "to_dict") else news_res
            except Exception:
                pass

        if not observed_zones:
            try:
                from agents.smc_agent import SMCAgent
                from adapters.yfinance_adapter import YFinanceMarketAdapter
                s_ag = SMCAgent(YFinanceMarketAdapter(storage=self.storage), storage=self.storage)
                sr = s_ag.analyze_df(sym, clean_df).to_dict()
                agent_outputs.setdefault("smc", sr)
                observed_zones = (sr.get("data") or {}).get("zones") or []
            except Exception:
                pass

        scenarios = build_price_scenarios(clean_df, ml_out)
        smc_preds = build_predictive_smc_events(
            clean_df,
            observed_zones=observed_zones,
            forecast_candles=ml_out["candles"],
            calibrated_probs=ml_out,
        )
        pat_preds = build_pattern_forecasts(clean_df, confirmed_patterns=confirmed_pats)

        data_meta = {
            "data_provider": dq["data_provider"],
            "data_timestamp": dq["data_timestamp"],
            "data_quality_status": dq["validation_status"],
            "data_freshness_label": dq["data_state"],
        }
        evidence = build_evidence_research(
            symbol=sym,
            timeframe=tf,
            df=clean_df,
            df_daily=df_daily,
            data_meta=data_meta,
            forecast_out=ml_out,
            scenarios=scenarios,
            smc_predictions=smc_preds,
            pattern_predictions=pat_preds,
            agent_outputs=agent_outputs,
            assistant_agent=assistant_agent,
        )

        # Idempotent key prevents duplicate forecast runs on identical bar, model & horizon
        idem_seed = f"{ex}:{sym}:{tf}:h{h}:{dq['data_timestamp']}:{stored_model['version']}"
        idem_key = f"pred_{hashlib.sha256(idem_seed.encode('utf-8')).hexdigest()[:20]}"
        fid = f"fc_{sym.lower()}_{tf}_{uuid.uuid4().hex[:10]}"
        now_s = now_ist_str()

        f_status = "VALIDATED" if stored_model.get("approval_status") == "APPROVED" else str(stored_model.get("approval_status") or "EXPERIMENTAL")
        bundle = {
            "forecast_id": fid,
            "idempotency_key": idem_key,
            "symbol": sym,
            "exchange": ex,
            "sector": sector_name,
            "timeframe": tf,
            "horizon": h,
            "forecast_timestamp": now_s,
            "starting_price": ml_out["starting_price"],
            "data_provider": dq["data_provider"],
            "data_timestamp": dq["data_timestamp"],
            "data_quality_status": dq["validation_status"],
            "data_freshness_label": dq["data_state"],
            "model_name": stored_model["model_name"],
            "model_version": stored_model["version"],
            "dataset_version": stored_model["dataset_hash"],
            "feature_version": FEATURE_SCHEMA_VERSION,
            "regime": (ml_out.get("regime_info") or {}).get("regime") or "SIDEWAYS",
            "expected_return": ml_out["expected_return"],
            "expected_volatility": ml_out["expected_volatility"],
            "prob_bullish": ml_out["prob_bullish"],
            "prob_bearish": ml_out["prob_bearish"],
            "prob_sideways": ml_out["prob_sideways"],
            "forecast_status": f_status,
            "invalidation_conditions": evidence.get("invalidation_conditions") or [],
            "features_snapshot": ml_out.get("features_snapshot") or {},
            "smc_predictions": smc_preds,
            "pattern_predictions": pat_preds,
            "evidence": evidence,
            "model_comparison": stored_model.get("benchmark_comparison") or {},
            "expires_at_ist": ml_out["candles"][-1]["predicted_timestamp"] if ml_out.get("candles") else now_s,
            "created_at": now_s,
            "candles": ml_out["candles"],
            "scenarios": scenarios,
        }
        saved = self.repo.save_forecast_run(bundle)
        if not saved.get("outcomes"):
            pending_rows = [{"step_index": c["step_index"], "evaluation_status": "PENDING"} for c in ml_out["candles"]]
            saved["outcomes"] = self.repo.save_outcomes(saved["forecast_id"], pending_rows)

        if notify_telegram and self.orchestrator is not None:
            self._maybe_send_telegram_forecast_alert(saved)

        return {"ok": True, "forecast": saved, "model": stored_model}

    def _maybe_send_telegram_forecast_alert(self, forecast: Dict[str, Any], event_label: str = "NEW_FORECAST") -> bool:
        if self.orchestrator is None or getattr(self.orchestrator, "alerts", None) is None:
            return False
        sym = forecast.get("symbol", "")
        tf = forecast.get("timeframe", "")
        dedup_k = f"pred_tg_{event_label}_{sym}_{tf}"
        now_t = datetime.datetime.now(IST).timestamp()
        if (now_t - self._tg_cooldown_cache.get(dedup_k, 0.0)) < 1800.0:
            return False
        self._tg_cooldown_cache[dedup_k] = now_t

        p_bull = float(forecast.get("prob_bullish") or 0.33)
        p_bear = float(forecast.get("prob_bearish") or 0.33)
        p_side = float(forecast.get("prob_sideways") or 0.34)
        top_sc = "BULLISH" if p_bull >= max(p_bear, p_side) else ("BEARISH" if p_bear >= p_side else "BASE / SIDEWAYS")
        cal_note = "Calibrated" if any(c.get("interval_calibrated") for c in (forecast.get("candles") or [])) else "Experimental (Unvalidated)"
        msg = "\n".join([
            f"🔮 DHANVIX — FORECAST [{event_label}] {sym} ({tf})",
            f"• Generated: {forecast.get('forecast_timestamp')}",
            f"• Source / Freshness: {forecast.get('data_provider')} / {forecast.get('data_freshness_label')} ({forecast.get('data_timestamp')})",
            f"• Model: {forecast.get('model_version')} ({forecast.get('forecast_status')})",
            f"• Scenario: {top_sc} ({cal_note}) | Bull {p_bull:.0%} · Side {p_side:.0%} · Bear {p_bear:.0%}",
            f"• Note: Probabilistic research estimate only — NOT a guaranteed trade signal.",
            f"• View: #/predictive-analytics",
        ])
        self.orchestrator.alerts.broadcast(
            msg,
            symbol=sym,
            channels=["TELEGRAM"],
            title=f"DHANVIX Forecast {sym}",
            category="FORECAST_ALERT",
            dedup_key=f"{dedup_k}_{datetime.datetime.now(IST).strftime('%Y%m%d%H')}",
        )
        return True

    def evaluate_pending_forecasts(
        self,
        df_by_symbol_tf: Optional[Dict[tuple, pd.DataFrame]] = None,
        limit: int = 25,
    ) -> Dict[str, Any]:
        """Compare stored forecast candles strictly against actual subsequent realized OHLCV bars."""
        pending_runs = self.repo.list_pending_forecast_runs(limit=limit)
        evaluated_count = 0
        invalid_count = 0
        expired_count = 0

        for run in pending_runs:
            sym = str(run["symbol"]).upper()
            ex = str(run.get("exchange") or "NSE").upper()
            tf = str(run["timeframe"]).lower()
            candles = run.get("candles") or []
            if not candles:
                continue

            df = None
            if df_by_symbol_tf and (sym, tf) in df_by_symbol_tf:
                df = df_by_symbol_tf[(sym, tf)]
            else:
                try:
                    fetched = self._resolve_orchestrator_df(sym, ex, tf, allow_stale_cache=True)
                    df = fetched.get("df")
                except Exception:
                    df = None

            if df is None or df.empty:
                continue

            # Map actual bars cleanly by rounded minute timestamp string & raw Timestamp
            start_px = float(run.get("starting_price") or 0.0)
            data_ts_raw = str(run.get("data_timestamp") or "")
            try:
                cutoff_dt = pd.Timestamp(data_ts_raw)
                if cutoff_dt.tzinfo is None:
                    cutoff_dt = cutoff_dt.tz_localize(IST)
                else:
                    cutoff_dt = cutoff_dt.astimezone(IST)
            except Exception:
                cutoff_dt = None

            df_idx = df.index
            if df_idx.tz is None:
                df_ist = df.copy()
                df_ist.index = df_idx.tz_localize(IST)
            else:
                df_ist = df.copy()
                df_ist.index = df_idx.tz_convert(IST)

            future_bars = df_ist[df_ist.index > cutoff_dt] if cutoff_dt is not None else df_ist.tail(len(candles))
            if future_bars.empty:
                age_sec = max(0.0, datetime.datetime.now(IST).timestamp() - float(run.get("created_epoch") or 0.0))
                if age_sec > 7 * 86400:
                    self.repo.save_outcomes(run["forecast_id"], [{"step_index": 1, "evaluation_status": "EXPIRED"}])
                    expired_count += 1
                continue

            out_rows: List[Dict[str, Any]] = []
            any_evaluated = False
            for idx, fc in enumerate(candles):
                step = int(fc.get("step_index") or (idx + 1))
                if idx >= len(future_bars):
                    out_rows.append({"step_index": step, "evaluation_status": "PENDING"})
                    continue

                bar = future_bars.iloc[idx]
                ao, ah, al, ac = float(bar["Open"]), float(bar["High"]), float(bar["Low"]), float(bar["Close"])
                if not np.isfinite(ac) or ac <= 0 or ah < al:
                    out_rows.append({"step_index": step, "evaluation_status": "INVALID_DATA"})
                    invalid_count += 1
                    continue

                pc = float(fc["predicted_close"])
                pred_ret = (pc - start_px) / max(1e-6, start_px) if start_px > 0 else 0.0
                real_ret = (ac - start_px) / max(1e-6, start_px) if start_px > 0 else 0.0
                err_px = ac - pc
                mae_e = abs(err_px)
                rmse_sq = err_px ** 2
                dir_hit = 1 if (pred_ret > 0 and real_ret > 0) or (pred_ret < 0 and real_ret < 0) or (abs(pred_ret) < 1e-6 and abs(real_ret) < 1e-6) else 0
                c50 = 1 if float(fc["quantile_50_lower"]) <= ac <= float(fc["quantile_50_upper"]) else 0
                c80 = 1 if float(fc["quantile_80_lower"]) <= ac <= float(fc["quantile_80_upper"]) else 0
                c90 = 1 if float(fc["quantile_90_lower"]) <= ac <= float(fc["quantile_90_upper"]) else 0
                w80 = float(fc["quantile_80_upper"]) - float(fc["quantile_80_lower"])
                p_bull = float(run.get("prob_bullish") or 0.33)
                y_bin = 1.0 if real_ret > 0 else 0.0
                brier = round((p_bull - y_bin) ** 2, 5)

                out_rows.append({
                    "step_index": step,
                    "actual_open": round(ao, 2),
                    "actual_high": round(ah, 2),
                    "actual_low": round(al, 2),
                    "actual_close": round(ac, 2),
                    "realized_return": round(real_ret, 5),
                    "prediction_error": round(real_ret - pred_ret, 5),
                    "mae_error": round(mae_e, 4),
                    "rmse_sq_error": round(rmse_sq, 4),
                    "direction_hit": dir_hit,
                    "covered_50": c50,
                    "covered_80": c80,
                    "covered_90": c90,
                    "interval_width_80": round(w80, 4),
                    "brier_score": brier,
                    "outcome_timestamp": str(future_bars.index[idx]),
                    "evaluation_status": "EVALUATED",
                })
                any_evaluated = True

            if out_rows:
                self.repo.save_outcomes(run["forecast_id"], out_rows)
                if any_evaluated:
                    evaluated_count += 1

        drift_warnings = self.check_model_drift()
        return {
            "ok": True,
            "checked": len(pending_runs),
            "evaluated": evaluated_count,
            "expired": expired_count,
            "invalid": invalid_count,
            "drift_warnings": drift_warnings,
        }

    def check_model_drift(self) -> List[Dict[str, Any]]:
        """Monitor evaluated models vs baseline expectation and flag NEEDS_REVIEW on degradation."""
        perf = self.repo.get_performance_summary()
        by_ver = perf.get("by_model_version") or {}
        warnings: List[Dict[str, Any]] = []
        for ver, stats in by_ver.items():
            n = int(stats.get("sample_size") or 0)
            dir_acc = stats.get("directional_accuracy_pct")
            cov80 = stats.get("coverage_80_pct")
            model = self.repo.get_model_version(ver)
            if not model or n < 10:
                continue
            oos_mae = float((model.get("out_of_sample_metrics") or {}).get("mae") or 0.0)
            live_mae = float(stats.get("mae") or 0.0)
            drifted = (dir_acc is not None and dir_acc < 38.0) or (oos_mae > 0 and live_mae > oos_mae * 1.85) or (cov80 is not None and cov80 < 45.0)
            if drifted and model.get("drift_status") != "NEEDS_REVIEW":
                self.repo.set_model_approval(ver, "NEEDS_REVIEW", actor="drift_monitor", drift_status="NEEDS_REVIEW")
                warnings.append({"model_version": ver, "sample_size": n, "dir_acc": dir_acc, "live_mae": live_mae, "cov80": cov80})
        return warnings

    def run_historical_replay(
        self,
        symbol: str,
        replay_date: str,
        exchange: str = "NSE",
        timeframe: str = "15m",
        horizon: Optional[int] = None,
        df_override: Optional[pd.DataFrame] = None,
    ) -> Dict[str, Any]:
        """
        Reconstruct point-in-time forecast strictly using bars <= `replay_date` end-of-day/timestamp
        and reveal actual subsequent candles side-by-side without look-ahead leakage.
        """
        sym = str(symbol or "RELIANCE").strip().upper()
        ex = str(exchange or "NSE").strip().upper()
        tf = normalize_timeframe(timeframe)
        spec = SUPPORTED_TIMEFRAMES[tf]
        h = max(1, min(int(horizon or spec["default_horizon"]), 24))

        if df_override is not None:
            full_df = df_override.copy()
        else:
            res = self._resolve_orchestrator_df(sym, ex, tf, allow_stale_cache=True)
            full_df = res.get("df")
        if full_df is None or full_df.empty or len(full_df) < 80:
            return {"ok": False, "error": f"Insufficient historical {tf} bars for replay."}

        # Locate cutoff index strictly <= replay_date (supports YYYY-MM-DD or full timestamp)
        date_str = str(replay_date or "").strip()
        idx_str = [str(ts) for ts in full_df.index]
        matches = [i for i, s in enumerate(idx_str) if s[: len(date_str)] <= date_str]
        if not matches:
            return {"ok": False, "error": f"No historical candles available on or before '{date_str}'."}
        cutoff_idx = matches[-1] + 1
        if cutoff_idx < 65:
            return {"ok": False, "error": f"Need >=65 bars before '{date_str}' for causal replay training (found {cutoff_idx})."}

        hist_slice = full_df.iloc[:cutoff_idx].copy()
        actual_future = full_df.iloc[cutoff_idx : cutoff_idx + h].copy()

        ml_out = train_evaluate_and_forecast(
            symbol=sym,
            df=hist_slice,
            timeframe=tf,
            horizon=h,
        )
        if not ml_out.get("ok"):
            return {"ok": False, "error": ml_out.get("error")}

        pred_candles = ml_out["candles"]
        actual_rows: List[Dict[str, Any]] = []
        abs_errs: List[float] = []
        sq_errs: List[float] = []
        hits: List[int] = []
        cov80s: List[int] = []
        start_px = float(ml_out["starting_price"])

        for i, fc in enumerate(pred_candles):
            if i < len(actual_future):
                b = actual_future.iloc[i]
                ao, ah, al, ac = float(b["Open"]), float(b["High"]), float(b["Low"]), float(b["Close"])
                pc = float(fc["predicted_close"])
                err = ac - pc
                abs_errs.append(abs(err))
                sq_errs.append(err ** 2)
                pred_r = pc - start_px
                real_r = ac - start_px
                hits.append(1 if (pred_r >= 0 and real_r >= 0) or (pred_r < 0 and real_r < 0) else 0)
                cov80s.append(1 if float(fc["quantile_80_lower"]) <= ac <= float(fc["quantile_80_upper"]) else 0)
                actual_rows.append({
                    "step_index": fc["step_index"],
                    "timestamp": str(actual_future.index[i]),
                    "open": round(ao, 2),
                    "high": round(ah, 2),
                    "low": round(al, 2),
                    "close": round(ac, 2),
                    "error_px": round(err, 2),
                    "inside_80_cone": cov80s[-1] == 1,
                })

        return {
            "ok": True,
            "symbol": sym,
            "exchange": ex,
            "timeframe": tf,
            "horizon": h,
            "replay_cutoff_ts": str(hist_slice.index[-1]),
            "model_version": ml_out["model_meta"]["version"],
            "starting_price": start_px,
            "historical_candles": [
                {
                    "timestamp": str(ts),
                    "open": round(float(r["Open"]), 2),
                    "high": round(float(r["High"]), 2),
                    "low": round(float(r["Low"]), 2),
                    "close": round(float(r["Close"]), 2),
                    "volume": float(r["Volume"]),
                }
                for ts, r in hist_slice.tail(60).iterrows()
            ],
            "predicted_candles": pred_candles,
            "actual_future_candles": actual_rows,
            "replay_evaluation": {
                "steps_observed": len(actual_rows),
                "mae": round(sum(abs_errs) / len(abs_errs), 4) if abs_errs else None,
                "rmse": round((sum(sq_errs) / len(sq_errs)) ** 0.5, 4) if sq_errs else None,
                "directional_accuracy_pct": round((sum(hits) / len(hits)) * 100.0, 2) if hits else None,
                "coverage_80_pct": round((sum(cov80s) / len(cov80s)) * 100.0, 2) if cov80s else None,
            },
            "leakage_guarantee": f"Zero bars after {hist_slice.index[-1]} entered feature calculation or model training.",
        }

    def create_paper_trade_from_forecast(
        self,
        forecast_id: str,
        direction: str,
        entry_price: float,
        stop_loss: float,
        target_1: float,
        target_2: Optional[float] = None,
        user_confirmed: bool = False,
    ) -> Dict[str, Any]:
        """
        Explicit human-confirmed paper trade creation from a stored forecast.
        Routes through RiskAgent + PaperTradingEngine without bypassing risk gates.
        Never places real broker orders.
        """
        if not user_confirmed:
            raise ValueError("Explicit user confirmation is required before submitting a paper trade from a forecast.")
        if self.orchestrator is None:
            raise RuntimeError("Orchestrator required for RiskAgent and PaperTradingEngine routing.")
        fc = self.repo.get_forecast_run(forecast_id)
        if not fc:
            raise ValueError(f"Forecast '{forecast_id}' not found.")

        norm_dir = "LONG" if str(direction).upper() in ("LONG", "BUY") else "SHORT"
        sym = str(fc["symbol"]).upper()
        ex = str(fc.get("exchange") or "NSE").upper()

        # Pass through existing RiskAgent gatekeeper
        t1_val = float(target_1)
        t2_val = float(target_2) if target_2 is not None else t1_val
        eff_atr = max(0.5, float(entry_price) * max(0.004, float(fc.get("expected_volatility") or 0.01)))
        rk = self.orchestrator.risk_agent.evaluate_trade(
            symbol=sym,
            direction=norm_dir,
            entry_price=float(entry_price),
            stop_loss=float(stop_loss),
            target_1=t1_val,
            atr=eff_atr,
            trigger_price=float(entry_price),
            exchange=ex,
            enforce_time_rules=False,  # manual paper review allowed off-hours; 1% & cost caps still enforced
        )
        r_data = rk.data if hasattr(rk, "data") else (rk.get("data") or {})
        if not bool(r_data.get("approved")):
            vetos = r_data.get("veto_reasons") or []
            return {
                "ok": False,
                "approved": False,
                "rejection_reason": "; ".join(str(v) for v in vetos) if vetos else "Rejected by RiskAgent.",
                "risk": r_data,
            }

        sig_payload = {
            "symbol": sym,
            "exchange": ex,
            "timeframe": fc["timeframe"],
            "strategy_id": f"FORECAST_{str(fc.get('model_name') or 'PRED')[:18].upper()}",
            "direction": norm_dir,
            "entry_price": float(entry_price),
            "stop_loss": float(stop_loss),
            "targets": [t1_val, t2_val],
            "market_regime": fc.get("regime") or "SIDEWAYS",
            "data_timestamp": fc.get("data_timestamp") or "",
            "source_agent": "predictive_chart_manual",
            "signal_source": f"FORECAST:{forecast_id}",
            "explanation": f"Manual paper entry from forecast {forecast_id} (model {fc.get('model_version')}, freshness {fc.get('data_freshness_label')})",
        }
        paper_res = self.orchestrator.paper_engine.submit_simulated_entry(
            sig_payload,
            signal_id=forecast_id,
            rl_model_version="NONE_FORECAST_ORIGIN",
            atr_val=eff_atr,
            enforce_time_rules=False,
        )
        if not paper_res.get("accepted"):
            return {
                "ok": False,
                "approved": False,
                "forecast_id": forecast_id,
                "rejection_reason": paper_res.get("veto_reason") or "Rejected by PaperTradingEngine.",
                "paper_result": paper_res,
                "risk": r_data,
            }
        self.repo.record_audit("PAPER_TRADE_FROM_FORECAST", fc.get("model_version") or "", "operator", f"{forecast_id} -> {paper_res.get('status')}")
        return {
            "ok": True,
            "approved": True,
            "forecast_id": forecast_id,
            "paper_result": paper_res,
            "risk": r_data,
        }

    def get_validated_forecast_features(
        self,
        symbol: str,
        timeframe: str = "15m",
        decision_ts: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Optional read-only forecast summary for RL research ONLY when approved & leak-free."""
        fc = self.repo.get_latest_forecast_run(symbol, timeframe=timeframe)
        if not fc:
            return {"available": False, "reason": "No stored forecast"}
        if not (fc.get("candles") or []):
            return {"available": False, "reason": "Incomplete forecast (no projected candles)."}
        if decision_ts and str(fc.get("forecast_timestamp") or "") > str(decision_ts):
            return {"available": False, "reason": "Causal guard: forecast timestamp exceeds decision_ts."}
        model = self.repo.get_model_version(fc.get("model_version") or "")
        if not model or model.get("approval_status") != "APPROVED":
            return {"available": False, "reason": "Only APPROVED forecast models may supply optional RL features."}
        return {
            "available": True,
            "forecast_id": fc["forecast_id"],
            "forecast_timestamp": fc.get("forecast_timestamp"),
            "model_version": model["version"],
            "approval_status": "APPROVED",
            "feature_version": fc.get("feature_version"),
            "expected_return": fc.get("expected_return"),
            "expected_volatility": fc.get("expected_volatility"),
            "prob_bullish": fc.get("prob_bullish"),
            "prob_bearish": fc.get("prob_bearish"),
            "prob_sideways": fc.get("prob_sideways"),
            "regime": fc.get("regime"),
        }

    def explain_element(
        self,
        symbol: str,
        timeframe: str = "15m",
        element_type: str = "candle",
        step_index: Optional[int] = None,
        scenario_type: Optional[str] = None,
        forecast_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        fc = self.repo.get_forecast_run(forecast_id) if forecast_id else self.repo.get_latest_forecast_run(symbol, timeframe=timeframe)
        if not fc:
            return {"ok": False, "error": f"No forecast available for {symbol} ({timeframe})."}
        return explain_forecast_element(fc, element_type=element_type, step_index=step_index, scenario_type=scenario_type)
