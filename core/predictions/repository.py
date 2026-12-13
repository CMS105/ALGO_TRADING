"""
core/predictions/repository.py — Persistent SQLite & PostgreSQL storage operations
for Predictive Chart runs, future candles, conditional scenarios, model versions,
out-of-sample outcomes, performance metrics, and governance audit logs.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from core.storage import AssistantStorage, now_ist_str


class PredictionRepository:
    def __init__(self, storage: AssistantStorage):
        self.storage = storage

    def record_audit(self, event_type: str, model_version: str = "", actor: str = "system", detail: str = "") -> None:
        now_s = now_ist_str()
        with self.storage.lock:
            self.storage.conn.execute(
                """
                INSERT INTO forecast_audit_logs (event_type, model_version, actor, detail, created_ist, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(event_type)[:64], str(model_version)[:120], str(actor)[:64], str(detail)[:1000], now_s, time.time()),
            )
            self.storage.conn.commit()

    def get_audit_logs(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.storage.lock:
            rows = self.storage.conn.execute(
                "SELECT * FROM forecast_audit_logs ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _decode_model_row(row: Dict[str, Any]) -> Dict[str, Any]:
        for k_src, k_dst in (
            ("target_definition_json", "target_definition"),
            ("params_json", "params"),
            ("train_metrics_json", "train_metrics"),
            ("validation_metrics_json", "validation_metrics"),
            ("out_of_sample_metrics_json", "out_of_sample_metrics"),
            ("benchmark_comparison_json", "benchmark_comparison"),
            ("calibration_metrics_json", "calibration_metrics"),
        ):
            try:
                row[k_dst] = json.loads(row.get(k_src) or "{}")
            except Exception:
                row[k_dst] = {}
        return row

    def upsert_model_version(self, model: Dict[str, Any]) -> Dict[str, Any]:
        ver = str(model.get("version") or "").strip()
        if not ver:
            raise ValueError("model version is required")
        now_s = str(model.get("creation_timestamp") or now_ist_str())
        with self.storage.lock:
            self.storage.conn.execute(
                """
                INSERT INTO forecast_model_versions (
                    version, model_name, timeframe, horizon, feature_schema_version,
                    target_definition_json, training_data_range, dataset_hash, params_json,
                    train_metrics_json, validation_metrics_json, out_of_sample_metrics_json,
                    benchmark_comparison_json, calibration_metrics_json, model_artifact_location,
                    artifact_sha256, approval_status, approved_by, drift_status, creation_timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(version) DO UPDATE SET
                    model_name = excluded.model_name,
                    training_data_range = excluded.training_data_range,
                    dataset_hash = excluded.dataset_hash,
                    params_json = excluded.params_json,
                    train_metrics_json = excluded.train_metrics_json,
                    validation_metrics_json = excluded.validation_metrics_json,
                    out_of_sample_metrics_json = excluded.out_of_sample_metrics_json,
                    benchmark_comparison_json = excluded.benchmark_comparison_json,
                    calibration_metrics_json = excluded.calibration_metrics_json,
                    model_artifact_location = excluded.model_artifact_location,
                    artifact_sha256 = excluded.artifact_sha256,
                    drift_status = excluded.drift_status
                """,
                (
                    ver,
                    str(model.get("model_name") or "EnsembleQuantileForecaster"),
                    str(model.get("timeframe") or "15m").lower(),
                    int(model.get("horizon") or 8),
                    str(model.get("feature_schema_version") or "1.0.0"),
                    json.dumps(model.get("target_definition") or {}),
                    str(model.get("training_data_range") or ""),
                    str(model.get("dataset_hash") or ""),
                    json.dumps(model.get("params") or {}),
                    json.dumps(model.get("train_metrics") or {}),
                    json.dumps(model.get("validation_metrics") or {}),
                    json.dumps(model.get("out_of_sample_metrics") or {}),
                    json.dumps(model.get("benchmark_comparison") or {}),
                    json.dumps(model.get("calibration_metrics") or {}),
                    str(model.get("model_artifact_location") or ""),
                    str(model.get("artifact_sha256") or ""),
                    str(model.get("approval_status") or "EXPERIMENTAL").upper(),
                    str(model.get("approved_by") or ""),
                    str(model.get("drift_status") or "OK").upper(),
                    now_s,
                ),
            )
            self.storage.conn.commit()
            row = self.storage.conn.execute("SELECT * FROM forecast_model_versions WHERE version = ?", (ver,)).fetchone()
        return self._decode_model_row(dict(row)) if row else {}

    def list_model_versions(self, timeframe: Optional[str] = None, limit: int = 40) -> List[Dict[str, Any]]:
        with self.storage.lock:
            if timeframe:
                rows = self.storage.conn.execute(
                    "SELECT * FROM forecast_model_versions WHERE timeframe = ? ORDER BY creation_timestamp DESC LIMIT ?",
                    (str(timeframe).lower(), max(1, min(int(limit), 200))),
                ).fetchall()
            else:
                rows = self.storage.conn.execute(
                    "SELECT * FROM forecast_model_versions ORDER BY creation_timestamp DESC LIMIT ?",
                    (max(1, min(int(limit), 200)),),
                ).fetchall()
        return [self._decode_model_row(dict(r)) for r in rows]

    def get_model_version(self, version: str) -> Optional[Dict[str, Any]]:
        with self.storage.lock:
            row = self.storage.conn.execute("SELECT * FROM forecast_model_versions WHERE version = ?", (str(version),)).fetchone()
        return self._decode_model_row(dict(row)) if row else None

    def set_model_approval(
        self,
        version: str,
        approval_status: str,
        actor: str = "operator",
        drift_status: Optional[str] = None,
    ) -> Dict[str, Any]:
        ver = str(version or "").strip()
        st = str(approval_status or "").upper().strip()
        valid = ("EXPERIMENTAL", "PENDING_APPROVAL", "CANDIDATE", "APPROVED", "NEEDS_REVIEW", "REJECTED", "ROLLED_BACK")
        if st not in valid:
            raise ValueError(f"Unsupported approval_status: {st}")
        with self.storage.lock:
            cur_row = self.storage.conn.execute("SELECT * FROM forecast_model_versions WHERE version = ?", (ver,)).fetchone()
            if not cur_row:
                raise ValueError(f"Forecast model version '{ver}' not found")
            if st == "APPROVED":
                self.storage.conn.execute(
                    "UPDATE forecast_model_versions SET approval_status = 'CANDIDATE' WHERE timeframe = ? AND approval_status = 'APPROVED' AND version != ?",
                    (cur_row["timeframe"], ver),
                )
            self.storage.conn.execute(
                "UPDATE forecast_model_versions SET approval_status = ?, approved_by = ?, drift_status = COALESCE(?, drift_status) WHERE version = ?",
                (st, str(actor or "operator")[:64], str(drift_status).upper() if drift_status else None, ver),
            )
            self.storage.conn.commit()
            updated = self.storage.conn.execute("SELECT * FROM forecast_model_versions WHERE version = ?", (ver,)).fetchone()
        self.record_audit("MODEL_APPROVAL_CHANGE", ver, actor, f"Status -> {st}")
        return self._decode_model_row(dict(updated))

    def save_forecast_run(self, bundle: Dict[str, Any]) -> Dict[str, Any]:
        fid = str(bundle.get("forecast_id") or "").strip()
        if not fid:
            raise ValueError("forecast_id is required")
        idem = str(bundle.get("idempotency_key") or "").strip() or None
        candles = bundle.get("candles") or []
        scenarios = bundle.get("scenarios") or []
        now_s = str(bundle.get("created_at") or now_ist_str())
        now_ep = float(bundle.get("created_epoch") or time.time())
        with self.storage.lock:
            if idem:
                ex = self.storage.conn.execute("SELECT forecast_id FROM forecast_runs WHERE idempotency_key = ?", (idem,)).fetchone()
                if ex:
                    existing = self._hydrate_forecast_row_locked(ex["forecast_id"])
                    if existing:
                        return existing

            self.storage.conn.execute(
                """
                INSERT INTO forecast_runs (
                    forecast_id, idempotency_key, symbol, exchange, sector, timeframe, horizon,
                    forecast_timestamp, starting_price, data_provider, data_timestamp,
                    data_quality_status, data_freshness_label, model_name, model_version,
                    dataset_version, feature_version, regime, expected_return, expected_volatility,
                    prob_bullish, prob_bearish, prob_sideways, forecast_status, invalidation_json,
                    features_snapshot_json, smc_predictions_json, pattern_predictions_json,
                    evidence_json, model_comparison_json, expires_at_ist, created_at, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(forecast_id) DO NOTHING
                """,
                (
                    fid,
                    idem,
                    str(bundle.get("symbol") or "").upper(),
                    str(bundle.get("exchange") or "NSE").upper(),
                    str(bundle.get("sector") or "UNKNOWN"),
                    str(bundle.get("timeframe") or "15m").lower(),
                    int(bundle.get("horizon") or len(candles) or 8),
                    str(bundle.get("forecast_timestamp") or now_s),
                    float(bundle.get("starting_price") or 0.0),
                    str(bundle.get("data_provider") or "yfinance"),
                    str(bundle.get("data_timestamp") or ""),
                    str(bundle.get("data_quality_status") or "HISTORICAL"),
                    str(bundle.get("data_freshness_label") or "DELAYED"),
                    str(bundle.get("model_name") or ""),
                    str(bundle.get("model_version") or ""),
                    str(bundle.get("dataset_version") or ""),
                    str(bundle.get("feature_version") or "1.0.0"),
                    str(bundle.get("regime") or "SIDEWAYS"),
                    float(bundle.get("expected_return") or 0.0),
                    float(bundle.get("expected_volatility") or 0.0),
                    float(bundle.get("prob_bullish") or 0.33),
                    float(bundle.get("prob_bearish") or 0.33),
                    float(bundle.get("prob_sideways") or 0.34),
                    str(bundle.get("forecast_status") or "EXPERIMENTAL"),
                    json.dumps(bundle.get("invalidation_conditions") or []),
                    json.dumps(bundle.get("features_snapshot") or {}),
                    json.dumps(bundle.get("smc_predictions") or []),
                    json.dumps(bundle.get("pattern_predictions") or []),
                    json.dumps(bundle.get("evidence") or {}),
                    json.dumps(bundle.get("model_comparison") or {}),
                    str(bundle.get("expires_at_ist") or ""),
                    now_s,
                    now_ep,
                ),
            )
            self.storage.conn.execute("DELETE FROM forecast_candles WHERE forecast_id = ?", (fid,))
            for c in candles:
                self.storage.conn.execute(
                    """
                    INSERT INTO forecast_candles (
                        forecast_id, step_index, predicted_timestamp,
                        predicted_open, predicted_high, predicted_low, predicted_close,
                        forecasted_volatility, quantile_50_lower, quantile_50_upper,
                        quantile_80_lower, quantile_80_upper, quantile_90_lower, quantile_90_upper,
                        interval_calibrated
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fid,
                        int(c.get("step_index") or 1),
                        str(c.get("predicted_timestamp") or ""),
                        float(c.get("predicted_open") or 0.0),
                        float(c.get("predicted_high") or 0.0),
                        float(c.get("predicted_low") or 0.0),
                        float(c.get("predicted_close") or 0.0),
                        float(c.get("forecasted_volatility") or 0.0),
                        float(c.get("quantile_50_lower") or 0.0),
                        float(c.get("quantile_50_upper") or 0.0),
                        float(c.get("quantile_80_lower") or 0.0),
                        float(c.get("quantile_80_upper") or 0.0),
                        float(c.get("quantile_90_lower") or 0.0),
                        float(c.get("quantile_90_upper") or 0.0),
                        1 if c.get("interval_calibrated") else 0,
                    ),
                )
            self.storage.conn.execute("DELETE FROM forecast_scenarios WHERE forecast_id = ?", (fid,))
            for sc in scenarios:
                self.storage.conn.execute(
                    """
                    INSERT INTO forecast_scenarios (
                        forecast_id, scenario_type, expected_return, expected_price_range,
                        calibrated_probability, path_json, supporting_conditions_json,
                        invalidation_conditions_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fid,
                        str(sc.get("scenario_type") or "BASE").upper(),
                        float(sc.get("expected_return") or 0.0),
                        str(sc.get("expected_price_range") or ""),
                        float(sc.get("calibrated_probability") or 0.33),
                        json.dumps(sc.get("path") or []),
                        json.dumps(sc.get("supporting_conditions") or []),
                        json.dumps(sc.get("invalidation_conditions") or []),
                    ),
                )
            self.storage.conn.commit()
            return self._hydrate_forecast_row_locked(fid) or {}

    def _hydrate_forecast_row_locked(self, forecast_id: str) -> Optional[Dict[str, Any]]:
        row = self.storage.conn.execute("SELECT * FROM forecast_runs WHERE forecast_id = ?", (str(forecast_id),)).fetchone()
        if not row:
            return None
        d = dict(row)
        for k_src, k_dst in (
            ("invalidation_json", "invalidation_conditions"),
            ("features_snapshot_json", "features_snapshot"),
            ("smc_predictions_json", "smc_predictions"),
            ("pattern_predictions_json", "pattern_predictions"),
            ("evidence_json", "evidence"),
            ("model_comparison_json", "model_comparison"),
        ):
            try:
                d[k_dst] = json.loads(d.get(k_src) or ("[]" if k_dst.endswith("s") else "{}"))
            except Exception:
                d[k_dst] = [] if k_dst.endswith("s") else {}
        c_rows = self.storage.conn.execute(
            "SELECT * FROM forecast_candles WHERE forecast_id = ? ORDER BY step_index ASC",
            (d["forecast_id"],),
        ).fetchall()
        s_rows = self.storage.conn.execute(
            "SELECT * FROM forecast_scenarios WHERE forecast_id = ? ORDER BY id ASC",
            (d["forecast_id"],),
        ).fetchall()
        o_rows = self.storage.conn.execute(
            "SELECT * FROM forecast_outcomes WHERE forecast_id = ? ORDER BY step_index ASC",
            (d["forecast_id"],),
        ).fetchall()
        d["candles"] = [dict(r) for r in c_rows]
        scenarios = []
        for sr in s_rows:
            sd = dict(sr)
            for src_k, dst_k in (
                ("path_json", "path"),
                ("supporting_conditions_json", "supporting_conditions"),
                ("invalidation_conditions_json", "invalidation_conditions"),
            ):
                try:
                    sd[dst_k] = json.loads(sd.get(src_k) or "[]")
                except Exception:
                    sd[dst_k] = []
            scenarios.append(sd)
        d["scenarios"] = scenarios
        d["outcomes"] = [dict(r) for r in o_rows]
        return d

    def get_forecast_run(self, forecast_id: str) -> Optional[Dict[str, Any]]:
        with self.storage.lock:
            return self._hydrate_forecast_row_locked(forecast_id)

    def get_latest_forecast_run(
        self,
        symbol: str,
        timeframe: Optional[str] = None,
        exchange: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        clauses = ["symbol = ?"]
        params: List[Any] = [str(symbol).upper()]
        if timeframe:
            clauses.append("timeframe = ?")
            params.append(str(timeframe).lower())
        if exchange:
            clauses.append("exchange = ?")
            params.append(str(exchange).upper())
        sql = f"SELECT forecast_id FROM forecast_runs WHERE {' AND '.join(clauses)} ORDER BY created_epoch DESC LIMIT 1"
        with self.storage.lock:
            row = self.storage.conn.execute(sql, tuple(params)).fetchone()
            if not row:
                return None
            return self._hydrate_forecast_row_locked(row["forecast_id"])

    def list_forecast_history(
        self,
        symbol: Optional[str] = None,
        timeframe: Optional[str] = None,
        exchange: Optional[str] = None,
        limit: int = 20,
        offset: int = 0,
    ) -> Dict[str, Any]:
        clauses: List[str] = []
        params: List[Any] = []
        if symbol:
            clauses.append("symbol = ?")
            params.append(str(symbol).upper())
        if timeframe:
            clauses.append("timeframe = ?")
            params.append(str(timeframe).lower())
        if exchange:
            clauses.append("exchange = ?")
            params.append(str(exchange).upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(int(limit), 100))
        off = max(0, int(offset))
        with self.storage.lock:
            tot_row = self.storage.conn.execute(f"SELECT COUNT(*) AS cnt FROM forecast_runs {where}", tuple(params)).fetchone()
            rows = self.storage.conn.execute(
                f"SELECT * FROM forecast_runs {where} ORDER BY created_epoch DESC LIMIT ? OFFSET ?",
                tuple(params + [lim, off]),
            ).fetchall()
            items = []
            for r in rows:
                d = dict(r)
                o_rows = self.storage.conn.execute(
                    "SELECT step_index, actual_close, realized_return, prediction_error, mae_error, direction_hit, covered_80, evaluation_status FROM forecast_outcomes WHERE forecast_id = ? ORDER BY step_index ASC",
                    (d["forecast_id"],),
                ).fetchall()
                d["outcomes"] = [dict(o) for o in o_rows]
                items.append(d)
        return {"total": int((dict(tot_row) if tot_row else {}).get("cnt") or 0), "limit": lim, "offset": off, "items": items}

    def list_pending_forecast_runs(self, limit: int = 40) -> List[Dict[str, Any]]:
        with self.storage.lock:
            rows = self.storage.conn.execute(
                """
                SELECT r.forecast_id FROM forecast_runs r
                WHERE NOT EXISTS (
                    SELECT 1 FROM forecast_outcomes o
                    WHERE o.forecast_id = r.forecast_id AND o.evaluation_status IN ('EVALUATED', 'INVALID_DATA', 'EXPIRED')
                )
                ORDER BY r.created_epoch ASC
                LIMIT ?
                """,
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            return [x for x in (self._hydrate_forecast_row_locked(r["forecast_id"]) for r in rows) if x]

    def save_outcomes(self, forecast_id: str, outcomes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        fid = str(forecast_id)
        with self.storage.lock:
            self.storage.conn.execute("DELETE FROM forecast_outcomes WHERE forecast_id = ?", (fid,))
            for o in outcomes:
                self.storage.conn.execute(
                    """
                    INSERT INTO forecast_outcomes (
                        forecast_id, step_index, actual_open, actual_high, actual_low, actual_close,
                        realized_return, prediction_error, mae_error, rmse_sq_error, direction_hit,
                        covered_50, covered_80, covered_90, interval_width_80, brier_score,
                        outcome_timestamp, evaluation_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fid,
                        int(o.get("step_index") or 1),
                        o.get("actual_open"),
                        o.get("actual_high"),
                        o.get("actual_low"),
                        o.get("actual_close"),
                        o.get("realized_return"),
                        o.get("prediction_error"),
                        o.get("mae_error"),
                        o.get("rmse_sq_error"),
                        o.get("direction_hit"),
                        o.get("covered_50"),
                        o.get("covered_80"),
                        o.get("covered_90"),
                        o.get("interval_width_80"),
                        o.get("brier_score"),
                        str(o.get("outcome_timestamp") or ""),
                        str(o.get("evaluation_status") or "PENDING"),
                    ),
                )
            self.storage.conn.commit()
            rows = self.storage.conn.execute(
                "SELECT * FROM forecast_outcomes WHERE forecast_id = ? ORDER BY step_index ASC",
                (fid,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_performance_summary(
        self,
        symbol: Optional[str] = None,
        timeframe: Optional[str] = None,
    ) -> Dict[str, Any]:
        clauses: List[str] = []
        params: List[Any] = []
        if symbol:
            clauses.append("r.symbol = ?")
            params.append(str(symbol).upper())
        if timeframe:
            clauses.append("r.timeframe = ?")
            params.append(str(timeframe).lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.storage.lock:
            runs = self.storage.conn.execute(
                f"SELECT r.forecast_id, r.symbol, r.sector, r.timeframe, r.regime, r.model_version, r.forecast_status, r.created_at FROM forecast_runs r {where} ORDER BY r.created_epoch DESC",
                tuple(params),
            ).fetchall()
            outcomes = self.storage.conn.execute(
                f"""
                SELECT o.*, r.symbol, r.sector, r.timeframe, r.regime, r.model_version
                FROM forecast_outcomes o
                JOIN forecast_runs r ON r.forecast_id = o.forecast_id
                {where}
                ORDER BY o.id DESC
                """,
                tuple(params),
            ).fetchall()

        run_list = [dict(r) for r in runs]
        out_list = [dict(o) for o in outcomes]
        evaluated_fids = {o["forecast_id"] for o in out_list if o.get("evaluation_status") == "EVALUATED"}
        failed_fids = {o["forecast_id"] for o in out_list if o.get("evaluation_status") == "FAILED"}
        expired_fids = {o["forecast_id"] for o in out_list if o.get("evaluation_status") == "EXPIRED"}
        invalid_fids = {o["forecast_id"] for o in out_list if o.get("evaluation_status") == "INVALID_DATA"}
        eval_rows = [o for o in out_list if o.get("evaluation_status") == "EVALUATED"]

        def _agg(rows_sub: List[Dict[str, Any]]) -> Dict[str, Any]:
            n = len(rows_sub)
            if not n:
                return {
                    "sample_size": 0,
                    "directional_accuracy_pct": None,
                    "mae": None,
                    "rmse": None,
                    "mean_return_error": None,
                    "coverage_50_pct": None,
                    "coverage_80_pct": None,
                    "coverage_90_pct": None,
                    "mean_interval_width_80": None,
                    "brier_score": None,
                    "calibration_error_80_pct": None,
                }
            maes = [float(x["mae_error"]) for x in rows_sub if x.get("mae_error") is not None]
            rmses = [float(x["rmse_sq_error"]) for x in rows_sub if x.get("rmse_sq_error") is not None]
            hits = [int(x["direction_hit"]) for x in rows_sub if x.get("direction_hit") is not None]
            c50 = [int(x["covered_50"]) for x in rows_sub if x.get("covered_50") is not None]
            c80 = [int(x["covered_80"]) for x in rows_sub if x.get("covered_80") is not None]
            c90 = [int(x["covered_90"]) for x in rows_sub if x.get("covered_90") is not None]
            w80 = [float(x["interval_width_80"]) for x in rows_sub if x.get("interval_width_80") is not None]
            brs = [float(x["brier_score"]) for x in rows_sub if x.get("brier_score") is not None]
            ret_errs = [abs(float(x["prediction_error"])) for x in rows_sub if x.get("prediction_error") is not None]
            cov80_val = round((sum(c80) / len(c80)) * 100.0, 2) if c80 else None
            return {
                "sample_size": n,
                "directional_accuracy_pct": round((sum(hits) / len(hits)) * 100.0, 2) if hits else None,
                "mae": round(sum(maes) / len(maes), 4) if maes else None,
                "rmse": round((sum(rmses) / len(rmses)) ** 0.5, 4) if rmses else None,
                "mean_return_error": round(sum(ret_errs) / len(ret_errs), 5) if ret_errs else None,
                "coverage_50_pct": round((sum(c50) / len(c50)) * 100.0, 2) if c50 else None,
                "coverage_80_pct": cov80_val,
                "coverage_90_pct": round((sum(c90) / len(c90)) * 100.0, 2) if c90 else None,
                "mean_interval_width_80": round(sum(w80) / len(w80), 4) if w80 else None,
                "brier_score": round(sum(brs) / len(brs), 4) if brs else None,
                "calibration_error_80_pct": round(abs(cov80_val - 80.0), 2) if cov80_val is not None else None,
            }

        def _group_by(field: str) -> Dict[str, Any]:
            buckets: Dict[str, List[Dict[str, Any]]] = {}
            for row in eval_rows:
                buckets.setdefault(str(row.get(field) or "UNKNOWN"), []).append(row)
            return {k: _agg(v) for k, v in sorted(buckets.items())}

        dates = [str(r.get("created_at") or "")[:10] for r in run_list if r.get("created_at")]
        with self.storage.lock:
            drift_row = self.storage.conn.execute(
                "SELECT COUNT(*) AS cnt FROM forecast_model_versions WHERE drift_status = 'NEEDS_REVIEW' OR approval_status = 'NEEDS_REVIEW'"
            ).fetchone()
        return {
            "counts": {
                "generated": len(run_list),
                "evaluated": len(evaluated_fids),
                "pending_evaluation": max(0, len(run_list) - len(evaluated_fids) - len(failed_fids) - len(expired_fids) - len(invalid_fids)),
                "failed_to_evaluate": len(failed_fids),
                "expired": len(expired_fids),
                "invalid_bad_data": len(invalid_fids),
                "evaluated_steps": len(eval_rows),
                "drift_review_models": int((dict(drift_row) if drift_row else {}).get("cnt") or 0),
            },
            "reporting_period": {
                "from_date": min(dates) if dates else None,
                "to_date": max(dates) if dates else None,
            },
            "metrics": _agg(eval_rows),
            "by_timeframe": _group_by("timeframe"),
            "by_symbol": _group_by("symbol"),
            "by_sector": _group_by("sector"),
            "by_regime": _group_by("regime"),
            "by_model_version": _group_by("model_version"),
            "metric_definitions": {
                "directional_accuracy_pct": "Percentage of evaluated forecast steps where sign(predicted_return) == sign(realized_return); unevaluated/expired/invalid forecasts excluded.",
                "mae": "Mean Absolute Error across evaluated step Close prices.",
                "rmse": "Root Mean Squared Error across evaluated step Close prices.",
                "brier_score": "Mean squared error between calibrated upside probability and realized binary upside outcome.",
                "calibration_error_80_pct": "|empirical_80%_coverage - 80.0%|.",
            },
        }
