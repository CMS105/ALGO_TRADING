"""
core/storage.py — SQLite persistence for deduplicated news, agent logs, watchlists,
signals/journal, paper trades, strategy scoreboard, and multi-month 5m candle cache.
"""

import json
import os
import threading
import datetime
import time
from typing import Any, Dict, List, Optional

from core.db_compat import DBConnectionCompat, is_postgres_url


IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def now_ist_str() -> str:
    return datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")


class AssistantStorage:
    def __init__(self, db_path: str = "", database_url: Optional[str] = None):
        target = (database_url or "").strip() or (db_path or "").strip()
        if not target:
            target = os.getenv("DATABASE_URL", "").strip() or os.getenv("DB_PATH", "data_store/nse_assistant.db")
        self.db_path = target
        self.is_postgres = is_postgres_url(target)
        self.backend_name = "postgresql" if self.is_postgres else "sqlite"
        self.lock = threading.Lock()
        self.conn = DBConnectionCompat(target)
        self._init_tables()

    def _init_tables(self):
        with self.lock:
            cur = self.conn.cursor()
            if self.is_postgres:
                try:
                    cur.execute("SELECT pg_advisory_lock(876543)")
                except Exception:
                    pass
            try:
                self._exec_schema_ddl(cur)
                if self.is_postgres:
                    self._upgrade_pg_real_columns(cur)
            finally:
                if self.is_postgres:
                    try:
                        cur.execute("SELECT pg_advisory_unlock(876543)")
                        self.conn.commit()
                    except Exception:
                        pass
        self.migrate_recalculate_r_multiple()

    def _upgrade_pg_real_columns(self, cur) -> None:
        """Upgrade legacy PostgreSQL float4 (REAL) epoch columns to float8 DOUBLE PRECISION."""
        try:
            rows = cur.execute(
                """
                SELECT table_name, column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND data_type = 'real'
                  AND column_name LIKE '%_epoch'
                """
            ).fetchall()
        except Exception:
            return
        for row in rows or []:
            tbl = str(row["table_name"] if isinstance(row, dict) else row[0] or "")
            col = str(row["column_name"] if isinstance(row, dict) else row[1] or "")
            if not (tbl.isidentifier() and col.isidentifier()):
                continue
            try:
                cur.execute(f'ALTER TABLE "{tbl}" ALTER COLUMN "{col}" TYPE DOUBLE PRECISION')
            except Exception:
                try:
                    self.conn.rollback()
                except Exception:
                    pass

    def _exec_schema_ddl(self, cur):
        if True:
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS news_items (
                    uid TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    source TEXT NOT NULL,
                    link TEXT,
                    published_ist TEXT,
                    ts_epoch REAL,
                    tickers_json TEXT,
                    event_type TEXT,
                    sentiment TEXT,
                    strength INTEGER,
                    reason TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS agent_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    agent_name TEXT NOT NULL,
                    symbol TEXT,
                    confidence INTEGER NOT NULL,
                    bias TEXT,
                    summary TEXT,
                    reasons_json TEXT,
                    payload_json TEXT,
                    created_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS planner_watchlist (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plan_session TEXT NOT NULL,
                    created_ist TEXT NOT NULL,
                    items_json TEXT NOT NULL,
                    global_cues_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signals_journal (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    strategy TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    risk_reward REAL NOT NULL,
                    confidence INTEGER NOT NULL,
                    qty_shares INTEGER NOT NULL,
                    agreeing_factors INTEGER NOT NULL,
                    reasons_json TEXT,
                    agent_scores_json TEXT,
                    status TEXT DEFAULT 'OPEN',
                    exit_price REAL,
                    realized_r REAL DEFAULT 0.0,
                    net_pnl_inr REAL DEFAULT 0.0,
                    created_ist TEXT NOT NULL,
                    closed_ist TEXT
                );

                CREATE TABLE IF NOT EXISTS paper_trades (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signal_id INTEGER,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL,
                    qty INTEGER NOT NULL,
                    entry_price REAL NOT NULL,
                    initial_sl REAL NOT NULL,
                    current_sl REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    breakeven_moved INTEGER DEFAULT 0,
                    trail_active INTEGER DEFAULT 0,
                    charges_inr REAL DEFAULT 0.0,
                    status TEXT DEFAULT 'OPEN',
                    exit_price REAL,
                    net_pnl_inr REAL DEFAULT 0.0,
                    opened_ist TEXT NOT NULL,
                    closed_ist TEXT,
                    notes TEXT
                );

                CREATE TABLE IF NOT EXISTS strategy_stats (
                    strategy TEXT PRIMARY KEY,
                    trades INTEGER DEFAULT 0,
                    wins INTEGER DEFAULT 0,
                    win_rate_pct REAL DEFAULT 0.0,
                    avg_r REAL DEFAULT 0.0,
                    max_drawdown_pct REAL DEFAULT 0.0,
                    total_return_pct REAL DEFAULT 0.0,
                    bars_tested INTEGER DEFAULT 0,
                    timeframe_desc TEXT DEFAULT '',
                    enabled INTEGER DEFAULT 1,
                    disable_reason TEXT DEFAULT '',
                    updated_ist TEXT
                );

                CREATE TABLE IF NOT EXISTS alert_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    channel TEXT NOT NULL,
                    symbol TEXT,
                    message TEXT NOT NULL,
                    delivered INTEGER DEFAULT 0,
                    status_note TEXT,
                    created_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS candles_cache (
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    ts_epoch INTEGER NOT NULL,
                    open REAL NOT NULL,
                    high REAL NOT NULL,
                    low REAL NOT NULL,
                    close REAL NOT NULL,
                    volume REAL NOT NULL,
                    PRIMARY KEY (symbol, timeframe, ts_epoch)
                );

                CREATE TABLE IF NOT EXISTS monitored_picks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trade_date TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    direction TEXT NOT NULL,
                    entry_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    risk_reward REAL NOT NULL,
                    ltp_at_pick REAL NOT NULL,
                    status TEXT DEFAULT 'ACTIVE',
                    notified_events_json TEXT DEFAULT '[]',
                    created_ist TEXT NOT NULL,
                    updated_ist TEXT,
                    UNIQUE(trade_date, symbol)
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS user_positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL DEFAULT 'BUY',
                    qty INTEGER DEFAULT 1,
                    buy_price REAL NOT NULL,
                    stop_loss REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'HOLDING',
                    notified_events_json TEXT DEFAULT '{}',
                    last_warning_ist TEXT DEFAULT '',
                    warning_reason TEXT DEFAULT '',
                    opened_ist TEXT NOT NULL,
                    updated_ist TEXT NOT NULL,
                    closed_ist TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS rl_experiences (
                    decision_id TEXT PRIMARY KEY,
                    timestamp_ist TEXT NOT NULL,
                    data_timestamp TEXT,
                    symbol TEXT NOT NULL,
                    exchange TEXT NOT NULL DEFAULT 'NSE',
                    timeframe TEXT NOT NULL DEFAULT '5m',
                    mode TEXT NOT NULL DEFAULT 'SHADOW',
                    model_version TEXT NOT NULL,
                    strategy_context TEXT DEFAULT '',
                    market_regime TEXT DEFAULT 'UNVERIFIED',
                    observation_json TEXT NOT NULL,
                    selected_action TEXT NOT NULL,
                    decision_explanation TEXT DEFAULT '',
                    entry_price REAL,
                    stop_loss REAL,
                    target_1 REAL,
                    qty_shares INTEGER DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    outcome_status TEXT,
                    exit_price REAL,
                    exit_timestamp TEXT,
                    gross_pnl_inr REAL DEFAULT 0.0,
                    net_pnl_inr REAL DEFAULT 0.0,
                    transaction_costs_inr REAL DEFAULT 0.0,
                    mae_r REAL DEFAULT 0.0,
                    mfe_r REAL DEFAULT 0.0,
                    reward_components_json TEXT DEFAULT '{}',
                    final_reward REAL,
                    finalized_ist TEXT
                );

                CREATE TABLE IF NOT EXISTS rl_oos_evaluations (
                    eval_id TEXT PRIMARY KEY,
                    model_version TEXT NOT NULL,
                    dataset_hash TEXT NOT NULL,
                    eval_ist TEXT NOT NULL,
                    test_trades INTEGER DEFAULT 0,
                    expectancy_r REAL DEFAULT 0.0,
                    bootstrap_ci_low REAL DEFAULT 0.0,
                    hit_count INTEGER DEFAULT 1,
                    notes TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS rl_models (
                    model_version TEXT PRIMARY KEY,
                    algorithm TEXT NOT NULL,
                    feature_schema_version TEXT NOT NULL,
                    artifact_path TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'CANDIDATE',
                    gate_passed INTEGER NOT NULL DEFAULT 0,
                    approved_by TEXT DEFAULT '',
                    created_ist TEXT NOT NULL,
                    promoted_ist TEXT DEFAULT '',
                    train_metrics_json TEXT DEFAULT '{}',
                    val_metrics_json TEXT DEFAULT '{}',
                    test_metrics_json TEXT DEFAULT '{}',
                    baseline_comparison_json TEXT DEFAULT '{}',
                    promotion_notes TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    applied_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS background_jobs (
                    job_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    job_type TEXT NOT NULL,
                    payload_json TEXT DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_retries INTEGER NOT NULL DEFAULT 3,
                    available_after_epoch REAL NOT NULL,
                    timeout_seconds INTEGER NOT NULL DEFAULT 180,
                    worker_id TEXT DEFAULT '',
                    started_ist TEXT DEFAULT '',
                    completed_ist TEXT DEFAULT '',
                    last_error TEXT DEFAULT '',
                    result_summary TEXT DEFAULT '',
                    created_ist TEXT NOT NULL,
                    updated_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS service_heartbeats (
                    service_name TEXT PRIMARY KEY,
                    instance_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    pid INTEGER DEFAULT 0,
                    last_heartbeat_epoch REAL NOT NULL,
                    last_heartbeat_ist TEXT NOT NULL,
                    meta_json TEXT DEFAULT '{}',
                    last_error TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS whatsapp_registry (
                    phone TEXT PRIMARY KEY,
                    opted_in INTEGER NOT NULL DEFAULT 1,
                    opted_out INTEGER NOT NULL DEFAULT 0,
                    last_inbound_epoch REAL DEFAULT 0.0,
                    window_expires_epoch REAL DEFAULT 0.0,
                    updated_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS shadow_signals (
                    signal_id TEXT PRIMARY KEY,
                    created_ist TEXT NOT NULL,
                    exchange TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    strategy_id TEXT NOT NULL,
                    strategy_version TEXT NOT NULL,
                    rl_model_version TEXT NOT NULL DEFAULT 'NONE_UNAPPROVED',
                    market_regime TEXT NOT NULL,
                    session_bucket TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    entry_trigger REAL,
                    stop_loss REAL,
                    target_1 REAL,
                    target_2 REAL,
                    invalidation_conditions_json TEXT DEFAULT '[]',
                    observation_json TEXT DEFAULT '{}',
                    data_provider TEXT NOT NULL,
                    data_timestamp TEXT,
                    data_freshness TEXT NOT NULL,
                    decision_explanation TEXT DEFAULT '',
                    validation_status TEXT NOT NULL,
                    rl_decision_id TEXT DEFAULT '',
                    is_shadow INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS shadow_outcomes (
                    signal_id TEXT PRIMARY KEY,
                    evaluation_status TEXT NOT NULL DEFAULT 'PENDING',
                    outcome_label TEXT DEFAULT '',
                    outcome_origin TEXT NOT NULL DEFAULT 'SHADOW_HYPOTHETICAL',
                    last_evaluated_ist TEXT NOT NULL,
                    resolved_ist TEXT DEFAULT '',
                    exit_price REAL,
                    exit_timestamp TEXT DEFAULT '',
                    holding_minutes INTEGER DEFAULT 0,
                    mae_r REAL DEFAULT 0.0,
                    mfe_r REAL DEFAULT 0.0,
                    gross_pnl_inr REAL DEFAULT 0.0,
                    charges_inr REAL DEFAULT 0.0,
                    slippage_inr REAL DEFAULT 0.0,
                    net_pnl_inr REAL DEFAULT 0.0,
                    realized_r REAL DEFAULT 0.0,
                    reward_final REAL,
                    reward_components_json TEXT DEFAULT '{}',
                    cost_model_version TEXT DEFAULT '',
                    ambiguous_bar_assumption TEXT DEFAULT '',
                    evaluation_note TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS paper_accounts (
                    account_id TEXT PRIMARY KEY,
                    initial_capital_inr REAL NOT NULL,
                    cash_available_inr REAL NOT NULL,
                    realized_pnl_inr REAL NOT NULL DEFAULT 0.0,
                    unrealized_pnl_inr REAL NOT NULL DEFAULT 0.0,
                    equity_inr REAL NOT NULL,
                    peak_equity_inr REAL NOT NULL,
                    max_drawdown_pct REAL NOT NULL DEFAULT 0.0,
                    leverage_x REAL NOT NULL DEFAULT 1.0,
                    daily_realized_pnl_inr REAL NOT NULL DEFAULT 0.0,
                    trades_today INTEGER NOT NULL DEFAULT 0,
                    consecutive_losses INTEGER NOT NULL DEFAULT 0,
                    daily_loss_locked INTEGER NOT NULL DEFAULT 0,
                    cooldown_active INTEGER NOT NULL DEFAULT 0,
                    last_reset_date TEXT NOT NULL,
                    updated_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS paper_positions (
                    position_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT 'default_paper',
                    signal_id TEXT DEFAULT '',
                    exchange TEXT NOT NULL DEFAULT 'NSE',
                    symbol TEXT NOT NULL,
                    timeframe TEXT NOT NULL DEFAULT '5m',
                    strategy_id TEXT NOT NULL,
                    strategy_version TEXT NOT NULL DEFAULT '1.0.0',
                    rl_model_version TEXT NOT NULL DEFAULT 'NONE_UNAPPROVED',
                    session_bucket TEXT NOT NULL DEFAULT 'MIDDAY',
                    market_regime TEXT NOT NULL DEFAULT 'UNVERIFIED',
                    direction TEXT NOT NULL,
                    status TEXT NOT NULL,
                    trigger_price REAL NOT NULL,
                    fill_entry_price REAL,
                    qty_initial INTEGER NOT NULL,
                    qty_remaining INTEGER NOT NULL,
                    initial_sl REAL NOT NULL,
                    current_sl REAL NOT NULL,
                    target_1 REAL NOT NULL,
                    target_2 REAL NOT NULL,
                    atr_at_entry REAL DEFAULT 0.0,
                    partial_1r_taken INTEGER NOT NULL DEFAULT 0,
                    breakeven_moved INTEGER NOT NULL DEFAULT 0,
                    trail_active INTEGER NOT NULL DEFAULT 0,
                    exit_variant TEXT NOT NULL DEFAULT 'VARIANT_B_PARTIAL_1R_BE',
                    simulated_fill_assumption TEXT DEFAULT '',
                    cost_model_version TEXT NOT NULL DEFAULT '',
                    gross_pnl_inr REAL NOT NULL DEFAULT 0.0,
                    charges_inr REAL NOT NULL DEFAULT 0.0,
                    slippage_inr REAL NOT NULL DEFAULT 0.0,
                    net_pnl_inr REAL NOT NULL DEFAULT 0.0,
                    realized_r REAL NOT NULL DEFAULT 0.0,
                    unrealized_pnl_inr REAL NOT NULL DEFAULT 0.0,
                    last_mark_price REAL DEFAULT 0.0,
                    pending_bars INTEGER NOT NULL DEFAULT 0,
                    data_timestamp TEXT DEFAULT '',
                    opened_ist TEXT NOT NULL,
                    filled_ist TEXT DEFAULT '',
                    closed_ist TEXT DEFAULT '',
                    exit_reason TEXT DEFAULT '',
                    rl_decision_id TEXT DEFAULT '',
                    simulated INTEGER NOT NULL DEFAULT 1,
                    notes TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS paper_position_events (
                    event_id TEXT PRIMARY KEY,
                    position_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    event_ist TEXT NOT NULL,
                    data_timestamp TEXT DEFAULT '',
                    price REAL,
                    qty INTEGER DEFAULT 0,
                    pnl_delta_inr REAL DEFAULT 0.0,
                    charges_delta_inr REAL DEFAULT 0.0,
                    details TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS paper_equity_curve (
                    point_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT 'default_paper',
                    timestamp_ist TEXT NOT NULL,
                    cash_available_inr REAL NOT NULL,
                    realized_pnl_inr REAL NOT NULL,
                    unrealized_pnl_inr REAL NOT NULL,
                    equity_inr REAL NOT NULL,
                    drawdown_pct REAL NOT NULL,
                    open_positions_count INTEGER NOT NULL DEFAULT 0,
                    note TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS rl_training_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_queue_id INTEGER,
                    trigger_mode TEXT NOT NULL DEFAULT 'SCHEDULED',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    experience_count INTEGER NOT NULL DEFAULT 0,
                    new_experience_count INTEGER NOT NULL DEFAULT 0,
                    train_steps INTEGER NOT NULL DEFAULT 0,
                    model_version TEXT,
                    eval_win_rate_pct REAL,
                    eval_profit_factor REAL,
                    eval_expectancy_r REAL,
                    promotion_eligible INTEGER NOT NULL DEFAULT 0,
                    metrics_json TEXT DEFAULT '{}',
                    error TEXT DEFAULT '',
                    started_epoch REAL NOT NULL DEFAULT 0.0,
                    finished_epoch REAL,
                    started_ist TEXT NOT NULL DEFAULT '',
                    finished_ist TEXT DEFAULT '',
                    worker_id TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS rl_model_artifacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    model_version TEXT NOT NULL UNIQUE,
                    algorithm TEXT NOT NULL DEFAULT 'DoubleDQN',
                    schema_version TEXT NOT NULL DEFAULT '2.0.0',
                    artifact_path TEXT NOT NULL DEFAULT '',
                    checksum_sha256 TEXT NOT NULL DEFAULT '',
                    byte_size INTEGER NOT NULL DEFAULT 0,
                    weights_blob BLOB,
                    metadata_json TEXT DEFAULT '{}',
                    created_ist TEXT NOT NULL DEFAULT '',
                    created_epoch REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS telegram_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    update_id TEXT UNIQUE,
                    chat_id TEXT NOT NULL,
                    sender_name TEXT DEFAULT '',
                    direction TEXT NOT NULL DEFAULT 'INBOUND',
                    command TEXT DEFAULT '',
                    raw_text TEXT NOT NULL,
                    response_text TEXT DEFAULT '',
                    symbol TEXT,
                    exchange TEXT,
                    authorized INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'PROCESSED',
                    created_ist TEXT NOT NULL,
                    created_epoch REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS auth_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    pin_hash TEXT NOT NULL,
                    created_ist TEXT NOT NULL,
                    last_login_ist TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    email TEXT NOT NULL,
                    created_ist TEXT NOT NULL,
                    expires_epoch REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS ema_crossover_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT UNIQUE NOT NULL,
                    symbol TEXT NOT NULL,
                    stock_name TEXT DEFAULT '',
                    timeframe TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    trend TEXT NOT NULL,
                    price REAL NOT NULL DEFAULT 0.0,
                    ema_20 REAL NOT NULL DEFAULT 0.0,
                    ema_200 REAL NOT NULL DEFAULT 0.0,
                    volume_confirmed INTEGER NOT NULL DEFAULT 0,
                    rsi_14 REAL DEFAULT 50.0,
                    vwap_position TEXT DEFAULT 'NEUTRAL',
                    market_trend TEXT DEFAULT 'NEUTRAL',
                    confirmation_strength TEXT DEFAULT 'MODERATE',
                    freshness TEXT DEFAULT 'CONFIRMED',
                    candle_ts TEXT NOT NULL,
                    detected_ist TEXT NOT NULL,
                    created_epoch REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS broker_connections (
                    broker_name TEXT PRIMARY KEY,
                    api_key_enc TEXT DEFAULT '',
                    api_secret_enc TEXT DEFAULT '',
                    access_token_enc TEXT DEFAULT '',
                    key_masked TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'DISCONNECTED',
                    subscription_type TEXT DEFAULT 'READ_ONLY',
                    permissions_json TEXT DEFAULT '[]',
                    account_profile_json TEXT DEFAULT '{}',
                    snapshot_json TEXT DEFAULT '{}',
                    last_error TEXT DEFAULT '',
                    last_sync_ist TEXT DEFAULT '',
                    updated_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS broker_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    broker_name TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT DEFAULT '',
                    created_ist TEXT NOT NULL,
                    created_epoch REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS daily_ai_reports (
                    report_id TEXT PRIMARY KEY,
                    report_date TEXT UNIQUE NOT NULL,
                    status TEXT NOT NULL DEFAULT 'COMPLETED',
                    trigger_mode TEXT NOT NULL DEFAULT 'SCHEDULED',
                    paper_net_pnl_inr REAL NOT NULL DEFAULT 0.0,
                    rl_training_status TEXT NOT NULL DEFAULT 'NO_TRAINING',
                    rl_training_steps INTEGER NOT NULL DEFAULT 0,
                    rl_experiences_used INTEGER NOT NULL DEFAULT 0,
                    model_version TEXT DEFAULT '',
                    model_improvement_status TEXT NOT NULL DEFAULT 'INSUFFICIENT_EVIDENCE',
                    patterns_count INTEGER NOT NULL DEFAULT 0,
                    strategies_evaluated INTEGER NOT NULL DEFAULT 0,
                    pdf_path TEXT DEFAULT '',
                    pdf_bytes BLOB,
                    snapshot_json TEXT DEFAULT '{}',
                    error_text TEXT DEFAULT '',
                    generated_ist TEXT NOT NULL,
                    created_epoch REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS ai_learnings (
                    learning_id TEXT PRIMARY KEY,
                    discovery_date TEXT NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    supporting_evidence TEXT DEFAULT '',
                    proposed_improvement TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'DISCOVERED',
                    related_module TEXT DEFAULT '',
                    implementation_date TEXT DEFAULT '',
                    validation_status TEXT DEFAULT 'PENDING',
                    performance_after TEXT DEFAULT '',
                    updated_ist TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS forecast_model_versions (
                    version TEXT PRIMARY KEY,
                    model_name TEXT NOT NULL,
                    timeframe TEXT NOT NULL,
                    horizon INTEGER NOT NULL DEFAULT 8,
                    feature_schema_version TEXT NOT NULL DEFAULT '1.0.0',
                    target_definition_json TEXT DEFAULT '{}',
                    training_data_range TEXT DEFAULT '',
                    dataset_hash TEXT DEFAULT '',
                    params_json TEXT DEFAULT '{}',
                    train_metrics_json TEXT DEFAULT '{}',
                    validation_metrics_json TEXT DEFAULT '{}',
                    out_of_sample_metrics_json TEXT DEFAULT '{}',
                    benchmark_comparison_json TEXT DEFAULT '{}',
                    calibration_metrics_json TEXT DEFAULT '{}',
                    model_artifact_location TEXT DEFAULT '',
                    artifact_sha256 TEXT DEFAULT '',
                    approval_status TEXT NOT NULL DEFAULT 'EXPERIMENTAL',
                    approved_by TEXT DEFAULT '',
                    drift_status TEXT NOT NULL DEFAULT 'OK',
                    creation_timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS forecast_runs (
                    forecast_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE,
                    symbol TEXT NOT NULL,
                    exchange TEXT NOT NULL DEFAULT 'NSE',
                    sector TEXT DEFAULT 'UNKNOWN',
                    timeframe TEXT NOT NULL,
                    horizon INTEGER NOT NULL DEFAULT 8,
                    forecast_timestamp TEXT NOT NULL,
                    starting_price REAL NOT NULL DEFAULT 0.0,
                    data_provider TEXT NOT NULL DEFAULT 'yfinance',
                    data_timestamp TEXT DEFAULT '',
                    data_quality_status TEXT NOT NULL DEFAULT 'HISTORICAL',
                    data_freshness_label TEXT NOT NULL DEFAULT 'DELAYED',
                    model_name TEXT NOT NULL,
                    model_version TEXT NOT NULL,
                    dataset_version TEXT DEFAULT '',
                    feature_version TEXT NOT NULL DEFAULT '1.0.0',
                    regime TEXT NOT NULL DEFAULT 'SIDEWAYS',
                    expected_return REAL NOT NULL DEFAULT 0.0,
                    expected_volatility REAL NOT NULL DEFAULT 0.0,
                    prob_bullish REAL NOT NULL DEFAULT 0.33,
                    prob_bearish REAL NOT NULL DEFAULT 0.33,
                    prob_sideways REAL NOT NULL DEFAULT 0.34,
                    forecast_status TEXT NOT NULL DEFAULT 'EXPERIMENTAL',
                    invalidation_json TEXT DEFAULT '[]',
                    features_snapshot_json TEXT DEFAULT '{}',
                    smc_predictions_json TEXT DEFAULT '[]',
                    pattern_predictions_json TEXT DEFAULT '[]',
                    evidence_json TEXT DEFAULT '{}',
                    model_comparison_json TEXT DEFAULT '{}',
                    expires_at_ist TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    created_epoch REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS forecast_candles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    forecast_id TEXT NOT NULL,
                    step_index INTEGER NOT NULL,
                    predicted_timestamp TEXT NOT NULL,
                    predicted_open REAL NOT NULL,
                    predicted_high REAL NOT NULL,
                    predicted_low REAL NOT NULL,
                    predicted_close REAL NOT NULL,
                    forecasted_volatility REAL NOT NULL DEFAULT 0.0,
                    quantile_50_lower REAL NOT NULL,
                    quantile_50_upper REAL NOT NULL,
                    quantile_80_lower REAL NOT NULL,
                    quantile_80_upper REAL NOT NULL,
                    quantile_90_lower REAL NOT NULL,
                    quantile_90_upper REAL NOT NULL,
                    interval_calibrated INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS forecast_scenarios (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    forecast_id TEXT NOT NULL,
                    scenario_type TEXT NOT NULL,
                    expected_return REAL NOT NULL DEFAULT 0.0,
                    expected_price_range TEXT DEFAULT '',
                    calibrated_probability REAL NOT NULL DEFAULT 0.33,
                    path_json TEXT DEFAULT '[]',
                    supporting_conditions_json TEXT DEFAULT '[]',
                    invalidation_conditions_json TEXT DEFAULT '[]'
                );

                CREATE TABLE IF NOT EXISTS forecast_outcomes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    forecast_id TEXT NOT NULL,
                    step_index INTEGER NOT NULL DEFAULT 1,
                    actual_open REAL,
                    actual_high REAL,
                    actual_low REAL,
                    actual_close REAL,
                    realized_return REAL,
                    prediction_error REAL,
                    mae_error REAL,
                    rmse_sq_error REAL,
                    direction_hit INTEGER,
                    covered_50 INTEGER,
                    covered_80 INTEGER,
                    covered_90 INTEGER,
                    interval_width_80 REAL,
                    brier_score REAL,
                    outcome_timestamp TEXT DEFAULT '',
                    evaluation_status TEXT NOT NULL DEFAULT 'PENDING'
                );

                CREATE TABLE IF NOT EXISTS forecast_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    model_version TEXT DEFAULT '',
                    actor TEXT DEFAULT 'system',
                    detail TEXT DEFAULT '',
                    created_ist TEXT NOT NULL,
                    created_epoch REAL NOT NULL DEFAULT 0.0
                );
                """
            )
            cols_stats = self.conn.table_columns("strategy_stats")
            if "metrics_json" not in cols_stats:
                self.conn.execute("ALTER TABLE strategy_stats ADD COLUMN metrics_json TEXT DEFAULT ''")
            cols_sig = self.conn.table_columns("signals_journal")
            if "meta_json" not in cols_sig:
                self.conn.execute("ALTER TABLE signals_journal ADD COLUMN meta_json TEXT DEFAULT ''")
            cols_alerts = self.conn.table_columns("alert_history")
            for col_name, ddl_suffix in (
                ("dedup_key", "TEXT DEFAULT ''"),
                ("priority", "TEXT DEFAULT 'default'"),
                ("category", "TEXT DEFAULT 'GENERAL'"),
                ("provider_msg_id", "TEXT DEFAULT ''"),
                ("delivery_status", "TEXT DEFAULT 'LOGGED'"),
                ("billable", "INTEGER DEFAULT 0"),
                ("estimated_cost_inr", "REAL DEFAULT 0.0"),
                ("usage_month", "TEXT DEFAULT ''"),
                ("created_epoch", "REAL DEFAULT 0.0"),
            ):
                if col_name not in cols_alerts:
                    self.conn.execute(f"ALTER TABLE alert_history ADD COLUMN {col_name} {ddl_suffix}")
            cols_ppos = self.conn.table_columns("paper_positions")
            for col_name, ddl_suffix in (
                ("source_agent", "TEXT DEFAULT 'shadow_validation'"),
                ("signal_source", "TEXT DEFAULT 'SHADOW'"),
                ("confluence_signal_id", "INTEGER"),
                ("reasoning_summary", "TEXT DEFAULT ''"),
                ("exit_reason", "TEXT DEFAULT ''"),
                ("experience_recorded", "INTEGER DEFAULT 0"),
                ("r_multiple", "REAL DEFAULT 0.0"),
                ("same_bar_exit", "INTEGER DEFAULT 0"),
            ):
                if col_name not in cols_ppos:
                    self.conn.execute(f"ALTER TABLE paper_positions ADD COLUMN {col_name} {ddl_suffix}")
            cols_rlexp = self.conn.table_columns("rl_experiences")
            for col_name, ddl_suffix in (
                ("r_multiple", "REAL DEFAULT 0.0"),
                ("validity_status", "TEXT DEFAULT 'TRAINABLE'"),
                ("validity_reason", "TEXT DEFAULT ''"),
            ):
                if col_name not in cols_rlexp:
                    self.conn.execute(f"ALTER TABLE rl_experiences ADD COLUMN {col_name} {ddl_suffix}")
            cols_shd = self.conn.table_columns("shadow_signals")
            for col_name, ddl_suffix in (
                ("dedup_key", "TEXT DEFAULT ''"),
                ("source_agent", "TEXT DEFAULT 'shadow_validation'"),
            ):
                if col_name not in cols_shd:
                    self.conn.execute(f"ALTER TABLE shadow_signals ADD COLUMN {col_name} {ddl_suffix}")
            cols_upos = self.conn.table_columns("user_positions")
            for col_name, ddl_suffix in (
                ("exchange", "TEXT DEFAULT 'NSE'"),
                ("trade_source", "TEXT DEFAULT 'TELEGRAM'"),
                ("linked_signal_id", "INTEGER"),
                ("linked_paper_position_id", "TEXT DEFAULT ''"),
                ("monitoring_state", "TEXT DEFAULT 'HOLD'"),
                ("last_alert_state", "TEXT DEFAULT ''"),
                ("last_alert_epoch", "REAL DEFAULT 0.0"),
                ("last_ltp", "REAL DEFAULT 0.0"),
                ("unrealized_pnl_inr", "REAL DEFAULT 0.0"),
                ("realized_pnl_inr", "REAL DEFAULT 0.0"),
                ("exit_price", "REAL"),
                ("exit_reason", "TEXT DEFAULT ''"),
                ("closed_ist", "TEXT DEFAULT ''"),
                ("chat_id", "TEXT DEFAULT ''"),
            ):
                if col_name not in cols_upos:
                    self.conn.execute(f"ALTER TABLE user_positions ADD COLUMN {col_name} {ddl_suffix}")
            # Resolve any pre-existing active duplicate paper_positions before enforcing partial unique index
            self.conn.execute(
                """
                UPDATE paper_positions
                SET status = 'CANCELLED', closed_ist = ?, exit_reason = 'SCHEMA_DEDUP', notes = 'Deduplicated on schema migration'
                WHERE status IN ('PENDING', 'OPEN', 'PARTIALLY_CLOSED')
                  AND position_id NOT IN (
                      SELECT MIN(position_id)
                      FROM paper_positions
                      WHERE status IN ('PENDING', 'OPEN', 'PARTIALLY_CLOSED')
                      GROUP BY account_id, exchange, symbol, direction
                  )
                """,
                (now_ist_str(),),
            )
            for mig_ver in (
                "2026_12_w05_base_schema",
                "2026_12_w05_cloud_jobs_alerts",
                "2026_12_w07_shadow_paper_validation",
                "2026_12_p2_cleanup_legacy_stats",
                "2026_12_p3_db_indexes_pg_compat",
                "2026_12_p4_cloud_paper_rl_telegram",
                "2026_12_p5_r_multiple_and_validity",
                "2026_12_p6_predictive_chart_and_evidence",
            ):
                self.conn.execute(
                    "INSERT OR IGNORE INTO schema_migrations (version, applied_ist) VALUES (?, ?)",
                    (mig_ver, now_ist_str()),
                )
            for idx_sql in (
                "CREATE INDEX IF NOT EXISTS idx_news_items_ts ON news_items(ts_epoch DESC)",
                "CREATE INDEX IF NOT EXISTS idx_agent_logs_agent_id ON agent_logs(agent_name, id DESC)",
                "CREATE INDEX IF NOT EXISTS idx_signals_journal_sym_status ON signals_journal(symbol, status, id DESC)",
                "CREATE INDEX IF NOT EXISTS idx_alert_history_epoch_dedup ON alert_history(created_epoch DESC, dedup_key)",
                "CREATE INDEX IF NOT EXISTS idx_candles_cache_lookup ON candles_cache(symbol, timeframe, ts_epoch)",
                "CREATE INDEX IF NOT EXISTS idx_background_jobs_claim ON background_jobs(status, available_after_epoch, job_type)",
                "CREATE INDEX IF NOT EXISTS idx_rl_exp_status_sym ON rl_experiences(status, symbol, decision_id)",
                "CREATE INDEX IF NOT EXISTS idx_shadow_signals_sym_created ON shadow_signals(symbol, exchange, created_ist DESC)",
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_shadow_signals_dedup ON shadow_signals(dedup_key) WHERE dedup_key IS NOT NULL AND dedup_key != ''",
                "CREATE INDEX IF NOT EXISTS idx_shadow_outcomes_eval ON shadow_outcomes(evaluation_status, signal_id)",
                "CREATE INDEX IF NOT EXISTS idx_paper_positions_acct_status ON paper_positions(account_id, status, symbol)",
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_paper_pos_unique_active ON paper_positions(account_id, exchange, symbol, direction) WHERE status IN ('PENDING', 'OPEN', 'PARTIALLY_CLOSED')",
                "CREATE INDEX IF NOT EXISTS idx_paper_events_pos ON paper_position_events(position_id, event_ist)",
                "CREATE INDEX IF NOT EXISTS idx_paper_equity_acct ON paper_equity_curve(account_id, timestamp_ist)",
                "CREATE INDEX IF NOT EXISTS idx_rl_train_jobs_status ON rl_training_jobs(status, started_epoch DESC)",
                "CREATE INDEX IF NOT EXISTS idx_tg_msg_chat_ts ON telegram_messages(chat_id, created_epoch DESC)",
                "CREATE INDEX IF NOT EXISTS idx_forecast_runs_sym_tf_ts ON forecast_runs(symbol, timeframe, created_epoch DESC)",
                "CREATE INDEX IF NOT EXISTS idx_forecast_runs_status ON forecast_runs(forecast_status, created_epoch DESC)",
                "CREATE INDEX IF NOT EXISTS idx_forecast_candles_fid ON forecast_candles(forecast_id, step_index)",
                "CREATE INDEX IF NOT EXISTS idx_forecast_scenarios_fid ON forecast_scenarios(forecast_id, scenario_type)",
                "CREATE INDEX IF NOT EXISTS idx_forecast_outcomes_fid ON forecast_outcomes(forecast_id, step_index, evaluation_status)",
                "CREATE INDEX IF NOT EXISTS idx_forecast_models_ver ON forecast_model_versions(timeframe, approval_status, creation_timestamp DESC)",
            ):
                self.conn.execute(idx_sql)
            # Clean pre-Work-02 mixed-timeframe backtest rows that poison live scoreboards
            self.conn.execute("DELETE FROM strategy_stats WHERE timeframe_desc LIKE ?", ("%Hybrid 1h+5m%",))
            self.conn.commit()

    def upsert_news(self, items: List[Dict[str, Any]]) -> int:
        inserted = 0
        with self.lock:
            cur = self.conn.cursor()
            for it in items:
                cur.execute(
                    """
                    INSERT OR IGNORE INTO news_items
                    (uid, title, source, link, published_ist, ts_epoch, tickers_json, event_type, sentiment, strength, reason)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        it["uid"],
                        it["title"],
                        it["source"],
                        it.get("link", ""),
                        it.get("published_ist", ""),
                        float(it.get("ts_epoch", 0)),
                        json.dumps(it.get("tickers", [])),
                        it.get("event_type", "general"),
                        it.get("sentiment", "NEUTRAL"),
                        int(it.get("strength", 1)),
                        it.get("reason", ""),
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
            self.conn.commit()
        return inserted

    def get_recent_news(self, limit: int = 40, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.lock:
            cur = self.conn.cursor()
            rows = cur.execute(
                "SELECT * FROM news_items ORDER BY ts_epoch DESC LIMIT ?", (limit * 2,)
            ).fetchall()
        out = []
        sym_up = symbol.upper() if symbol else None
        for r in rows:
            tickers = json.loads(r["tickers_json"] or "[]")
            if sym_up and sym_up not in tickers:
                continue
            out.append({
                "uid": r["uid"],
                "title": r["title"],
                "source": r["source"],
                "link": r["link"],
                "published_ist": r["published_ist"],
                "ts_epoch": r["ts_epoch"],
                "tickers": tickers,
                "event_type": r["event_type"],
                "sentiment": r["sentiment"],
                "strength": r["strength"],
                "reason": r["reason"],
            })
            if len(out) >= limit:
                break
        return out

    def log_agent_run(self, result_dict: Dict[str, Any]):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO agent_logs
                (agent_name, symbol, confidence, bias, summary, reasons_json, payload_json, created_ist)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result_dict["agent_name"],
                    result_dict.get("symbol", ""),
                    int(result_dict.get("confidence", 0)),
                    result_dict.get("bias", "NEUTRAL"),
                    result_dict.get("summary", ""),
                    json.dumps(result_dict.get("reasons", [])),
                    json.dumps(result_dict.get("data", {})),
                    result_dict.get("timestamp_ist") or now_ist_str(),
                ),
            )
            self.conn.commit()

    def get_agent_logs(self, limit: int = 40, agent_name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.lock:
            cur = self.conn.cursor()
            if agent_name:
                rows = cur.execute(
                    "SELECT * FROM agent_logs WHERE agent_name = ? ORDER BY id DESC LIMIT ?",
                    (agent_name, limit),
                ).fetchall()
            else:
                rows = cur.execute(
                    "SELECT * FROM agent_logs ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
        return [
            {
                "id": r["id"],
                "agent_name": r["agent_name"],
                "symbol": r["symbol"],
                "confidence": r["confidence"],
                "bias": r["bias"],
                "summary": r["summary"],
                "reasons": json.loads(r["reasons_json"] or "[]"),
                "created_ist": r["created_ist"],
            }
            for r in rows
        ]

    def save_watchlist(self, session: str, items: List[Dict[str, Any]], global_cues: Dict[str, Any]):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO planner_watchlist (plan_session, created_ist, items_json, global_cues_json)
                VALUES (?, ?, ?, ?)
                """,
                (session, now_ist_str(), json.dumps(items), json.dumps(global_cues)),
            )
            self.conn.commit()

    def get_latest_watchlist(self) -> Dict[str, Any]:
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM planner_watchlist ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if not row:
            return {"plan_session": "NONE", "created_ist": "", "items": [], "global_cues": {}}
        return {
            "plan_session": row["plan_session"],
            "created_ist": row["created_ist"],
            "items": json.loads(row["items_json"]),
            "global_cues": json.loads(row["global_cues_json"]),
        }

    def save_signal(self, sig: Dict[str, Any]) -> int:
        meta_keys = (
            "exchange", "timeframe", "strategy_version", "data_timestamp",
            "signal_timestamp", "market_regime", "short_constraint_note",
            "invalidation_conditions", "data_provider", "calibrated_probability",
            "rl_observation", "entry_zone", "trade_decision",
        )
        meta_payload = {k: sig[k] for k in meta_keys if k in sig}
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO signals_journal
                (symbol, strategy, direction, entry_price, stop_loss, target_1, target_2, risk_reward,
                 confidence, qty_shares, agreeing_factors, reasons_json, agent_scores_json, status, created_ist, meta_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)
                """,
                (
                    sig["symbol"],
                    sig["strategy"],
                    sig["direction"],
                    sig["entry"],
                    sig["sl"],
                    sig["t1"],
                    sig["t2"],
                    sig["rr"],
                    int(sig.get("confidence") or 0),
                    int(sig.get("qty_shares") or 0),
                    int(sig.get("agreeing_factors") or 0),
                    json.dumps(sig.get("reasons", [])),
                    json.dumps(sig.get("agent_scores", {})),
                    sig.get("signal_timestamp") or now_ist_str(),
                    json.dumps(meta_payload),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def get_signals_journal(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM signals_journal ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            item: Dict[str, Any] = {
                "id": r["id"],
                "symbol": r["symbol"],
                "strategy": r["strategy"],
                "direction": r["direction"],
                "entry_price": r["entry_price"],
                "stop_loss": r["stop_loss"],
                "target_1": r["target_1"],
                "target_2": r["target_2"],
                "risk_reward": r["risk_reward"],
                "confidence": r["confidence"],
                "qty_shares": r["qty_shares"],
                "agreeing_factors": r["agreeing_factors"],
                "reasons": json.loads(r["reasons_json"] or "[]"),
                "agent_scores": json.loads(r["agent_scores_json"] or "{}"),
                "status": r["status"],
                "exit_price": r["exit_price"],
                "realized_r": r["realized_r"],
                "net_pnl_inr": r["net_pnl_inr"],
                "created_ist": r["created_ist"],
                "closed_ist": r["closed_ist"],
            }
            raw_meta = r["meta_json"] if "meta_json" in r.keys() else ""
            if raw_meta:
                try:
                    parsed = json.loads(raw_meta)
                    if isinstance(parsed, dict):
                        item.update(parsed)
                except Exception:
                    pass
            out.append(item)
        return out

    def close_signal(
        self,
        signal_id: int,
        status: str,
        exit_price: float,
        realized_r: float,
        net_pnl: float,
        outcome_note: Optional[str] = None,
    ):
        with self.lock:
            row = self.conn.execute("SELECT meta_json FROM signals_journal WHERE id = ?", (signal_id,)).fetchone()
            meta: Dict[str, Any] = {}
            if row and row["meta_json"]:
                try:
                    meta = json.loads(row["meta_json"])
                except Exception:
                    meta = {}
            if isinstance(meta, dict):
                rl = dict(meta.get("rl_observation") or {})
                rl["outcome"] = status
                rl["exit_price"] = round(float(exit_price), 4)
                rl["realized_r"] = round(float(realized_r), 4)
                rl["net_pnl_inr"] = round(float(net_pnl), 2)
                if outcome_note:
                    rl["outcome_note"] = outcome_note
                meta["rl_observation"] = rl
                if outcome_note:
                    meta["outcome_note"] = outcome_note
            self.conn.execute(
                """
                UPDATE signals_journal
                SET status = ?, exit_price = ?, realized_r = ?, net_pnl_inr = ?, closed_ist = ?, meta_json = ?
                WHERE id = ?
                """,
                (status, exit_price, realized_r, net_pnl, now_ist_str(), json.dumps(meta), signal_id),
            )
            self.conn.commit()

    def upsert_strategy_stat(self, stat: Dict[str, Any]):
        extra_keys = (
            "losses", "breakevens", "avg_win_inr", "avg_loss_inr", "avg_win_r", "avg_loss_r",
            "profit_factor", "profit_factor_note", "expectancy_r", "expectancy_inr",
            "planned_rr", "realized_rr", "gross_pnl_inr", "net_pnl_inr",
            "gross_return_pct", "net_return_pct", "total_slippage_inr",
            "total_statutory_brokerage_inr", "total_costs_inr", "max_drawdown_inr",
            "avg_holding_minutes", "exchange", "segment_mode", "timeframe",
            "historical_period", "aggregation_scope", "capital_allocation_model",
            "allocated_capital_inr", "data_valid", "data_status", "data_limitations",
            "cost_assumptions", "symbol_results", "sample_sufficient", "valid_symbols",
            "invalid_symbols", "symbols_tested", "strategy_version", "train_metrics", "eval_metrics",
        )
        metrics_payload = {k: stat[k] for k in extra_keys if k in stat}
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO strategy_stats
                (strategy, trades, wins, win_rate_pct, avg_r, max_drawdown_pct, total_return_pct,
                 bars_tested, timeframe_desc, enabled, disable_reason, updated_ist, metrics_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(strategy) DO UPDATE SET
                    trades=excluded.trades,
                    wins=excluded.wins,
                    win_rate_pct=excluded.win_rate_pct,
                    avg_r=excluded.avg_r,
                    max_drawdown_pct=excluded.max_drawdown_pct,
                    total_return_pct=excluded.total_return_pct,
                    bars_tested=excluded.bars_tested,
                    timeframe_desc=excluded.timeframe_desc,
                    enabled=excluded.enabled,
                    disable_reason=excluded.disable_reason,
                    updated_ist=excluded.updated_ist,
                    metrics_json=excluded.metrics_json
                """,
                (
                    stat["strategy"],
                    stat["trades"],
                    stat["wins"],
                    stat["win_rate_pct"],
                    stat["avg_r"],
                    stat["max_drawdown_pct"],
                    stat["total_return_pct"],
                    stat.get("bars_tested", 0),
                    stat.get("timeframe_desc", ""),
                    1 if stat.get("enabled", True) else 0,
                    stat.get("disable_reason", ""),
                    now_ist_str(),
                    json.dumps(metrics_payload),
                ),
            )
            self.conn.commit()

    def get_strategy_stats(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM strategy_stats ORDER BY avg_r DESC").fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            item: Dict[str, Any] = {
                "strategy": r["strategy"],
                "trades": r["trades"],
                "wins": r["wins"],
                "win_rate_pct": r["win_rate_pct"],
                "avg_r": r["avg_r"],
                "max_drawdown_pct": r["max_drawdown_pct"],
                "total_return_pct": r["total_return_pct"],
                "bars_tested": r["bars_tested"],
                "timeframe_desc": r["timeframe_desc"],
                "enabled": bool(r["enabled"]),
                "disable_reason": r["disable_reason"],
                "updated_ist": r["updated_ist"],
            }
            raw_extra = r["metrics_json"] if "metrics_json" in r.keys() else ""
            if raw_extra:
                try:
                    parsed = json.loads(raw_extra)
                    if isinstance(parsed, dict):
                        item.update(parsed)
                except Exception:
                    pass
            out.append(item)
        return out

    @staticmethod
    def _candle_cache_key(symbol: str, exchange: Optional[str] = None) -> str:
        clean = str(symbol or "").strip().upper()
        ex = str(exchange or "").strip().upper()
        if clean.endswith(".BO"):
            return f"BSE:{clean[:-3]}"
        clean = clean.removesuffix(".NS")
        if ex == "BSE":
            return f"BSE:{clean}"
        return clean

    def cache_candles(self, symbol: str, timeframe: str, df, exchange: Optional[str] = None) -> int:
        if df is None or df.empty:
            return 0
        key_sym = self._candle_cache_key(symbol, exchange)
        count = 0
        with self.lock:
            cur = self.conn.cursor()
            for idx, row in df.iterrows():
                ts = int(idx.timestamp()) if hasattr(idx, "timestamp") else int(idx)
                cur.execute(
                    """
                    INSERT INTO candles_cache (symbol, timeframe, ts_epoch, open, high, low, close, volume)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol, timeframe, ts_epoch) DO UPDATE SET
                        open = excluded.open,
                        high = excluded.high,
                        low = excluded.low,
                        close = excluded.close,
                        volume = excluded.volume
                    """,
                    (
                        key_sym,
                        timeframe,
                        ts,
                        float(row["Open"]),
                        float(row["High"]),
                        float(row["Low"]),
                        float(row["Close"]),
                        float(row["Volume"]),
                    ),
                )
                count += 1
            self.conn.commit()
        return count

    def load_cached_candles(self, symbol: str, timeframe: str, days_back: int = 365, exchange: Optional[str] = None):
        import pandas as pd

        key_sym = self._candle_cache_key(symbol, exchange)
        cutoff = int((datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days_back)).timestamp())
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT ts_epoch, open, high, low, close, volume
                FROM candles_cache
                WHERE symbol = ? AND timeframe = ? AND ts_epoch >= ?
                ORDER BY ts_epoch ASC
                """,
                (key_sym, timeframe, cutoff),
            ).fetchall()
        if not rows:
            return pd.DataFrame()
        df = pd.DataFrame(
            [
                {
                    "Datetime": datetime.datetime.fromtimestamp(r["ts_epoch"], tz=IST),
                    "Open": r["open"],
                    "High": r["high"],
                    "Low": r["low"],
                    "Close": r["close"],
                    "Volume": r["volume"],
                }
                for r in rows
            ]
        ).set_index("Datetime")
        return df

    def log_alert(
        self,
        channel: str,
        symbol: str,
        message: str,
        delivered: bool,
        note: str = "",
        dedup_key: str = "",
        priority: str = "default",
        category: str = "GENERAL",
        provider_msg_id: str = "",
        delivery_status: Optional[str] = None,
        billable: bool = False,
        estimated_cost_inr: float = 0.0,
        usage_month: Optional[str] = None,
    ):
        now_ep = time.time()
        mo = usage_month or datetime.datetime.now(IST).strftime("%Y-%m")
        d_status = delivery_status or ("SENT" if delivered else "FAILED")
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO alert_history
                (channel, symbol, message, delivered, status_note, created_ist,
                 dedup_key, priority, category, provider_msg_id, delivery_status, billable, estimated_cost_inr, usage_month, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    channel, symbol, message, 1 if delivered else 0, note, now_ist_str(),
                    dedup_key or "", priority or "default", category or "GENERAL", provider_msg_id or "",
                    d_status, 1 if billable else 0, float(estimated_cost_inr or 0.0), mo, now_ep,
                ),
            )
            self.conn.commit()

    def update_alert_delivery_status(
        self,
        provider_msg_id: str,
        delivery_status: str,
        status_note: Optional[str] = None,
        billable: Optional[bool] = None,
        estimated_cost_inr: Optional[float] = None,
    ) -> bool:
        if not provider_msg_id:
            return False
        with self.lock:
            row = self.conn.execute(
                "SELECT id, status_note, billable, estimated_cost_inr FROM alert_history WHERE provider_msg_id = ? ORDER BY id DESC LIMIT 1",
                (provider_msg_id,),
            ).fetchone()
            if not row:
                return False
            self.conn.execute(
                """
                UPDATE alert_history
                SET delivery_status = ?, status_note = ?, billable = ?, estimated_cost_inr = ?
                WHERE id = ?
                """,
                (
                    str(delivery_status).upper(),
                    status_note if status_note is not None else row["status_note"],
                    (1 if billable else 0) if billable is not None else row["billable"],
                    float(estimated_cost_inr) if estimated_cost_inr is not None else row["estimated_cost_inr"],
                    row["id"],
                ),
            )
            self.conn.commit()
            return True

    def get_recent_dedup_alert(self, channel: str, dedup_key: str, within_seconds: int = 900) -> Optional[Dict[str, Any]]:
        if not dedup_key:
            return None
        cutoff = time.time() - max(1, int(within_seconds))
        with self.lock:
            row = self.conn.execute(
                """
                SELECT * FROM alert_history
                WHERE channel = ? AND dedup_key = ? AND delivered = 1 AND created_epoch >= ?
                ORDER BY id DESC LIMIT 1
                """,
                (channel.upper(), dedup_key, cutoff),
            ).fetchone()
        return dict(row) if row else None

    def get_monthly_whatsapp_usage(self, usage_month: Optional[str] = None) -> Dict[str, Any]:
        mo = usage_month or datetime.datetime.now(IST).strftime("%Y-%m")
        with self.lock:
            rows = self.conn.execute(
                "SELECT billable, estimated_cost_inr, delivery_status FROM alert_history WHERE channel = 'WHATSAPP' AND usage_month = ? AND delivered = 1",
                (mo,),
            ).fetchall()
        free_cnt = sum(1 for r in rows if int(r["billable"] or 0) == 0)
        bill_cnt = sum(1 for r in rows if int(r["billable"] or 0) == 1)
        tot_cost = round(sum(float(r["estimated_cost_inr"] or 0.0) for r in rows), 4)
        return {
            "usage_month": mo,
            "total_sent": len(rows),
            "free_service_sent": free_cnt,
            "billable_sent": bill_cnt,
            "total_estimated_cost_inr": tot_cost,
        }

    def upsert_whatsapp_contact(
        self,
        phone: str,
        opted_in: Optional[bool] = None,
        opted_out: Optional[bool] = None,
        last_inbound_epoch: Optional[float] = None,
    ):
        digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
        if not digits:
            return
        with self.lock:
            cur_row = self.conn.execute("SELECT * FROM whatsapp_registry WHERE phone = ?", (digits,)).fetchone()
            in_val = (1 if opted_in else 0) if opted_in is not None else (int(cur_row["opted_in"]) if cur_row else 1)
            out_val = (1 if opted_out else 0) if opted_out is not None else (int(cur_row["opted_out"]) if cur_row else 0)
            inb = float(last_inbound_epoch) if last_inbound_epoch is not None else (float(cur_row["last_inbound_epoch"] or 0.0) if cur_row else 0.0)
            win_exp = (inb + 86400.0) if inb > 0 else 0.0
            self.conn.execute(
                """
                INSERT INTO whatsapp_registry (phone, opted_in, opted_out, last_inbound_epoch, window_expires_epoch, updated_ist)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(phone) DO UPDATE SET
                    opted_in = excluded.opted_in,
                    opted_out = excluded.opted_out,
                    last_inbound_epoch = excluded.last_inbound_epoch,
                    window_expires_epoch = excluded.window_expires_epoch,
                    updated_ist = excluded.updated_ist
                """,
                (digits, in_val, out_val, inb, win_exp, now_ist_str()),
            )
            self.conn.commit()

    def get_whatsapp_contact(self, phone: str) -> Optional[Dict[str, Any]]:
        digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
        if not digits:
            return None
        with self.lock:
            row = self.conn.execute("SELECT * FROM whatsapp_registry WHERE phone = ?", (digits,)).fetchone()
        return dict(row) if row else None

    def get_alerts(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM alert_history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                "id": r["id"],
                "channel": r["channel"],
                "symbol": r["symbol"],
                "message": r["message"],
                "delivered": bool(r["delivered"]),
                "status_note": r["status_note"],
                "created_ist": r["created_ist"],
                "category": r["category"] if "category" in r.keys() else "GENERAL",
                "priority": r["priority"] if "priority" in r.keys() else "default",
                "delivery_status": r["delivery_status"] if "delivery_status" in r.keys() else "LOGGED",
                "provider_msg_id": r["provider_msg_id"] if "provider_msg_id" in r.keys() else "",
                "billable": bool(r["billable"]) if "billable" in r.keys() else False,
                "estimated_cost_inr": float(r["estimated_cost_inr"] or 0.0) if "estimated_cost_inr" in r.keys() else 0.0,
            }
            for r in rows
        ]

    def ping_db(self) -> Dict[str, Any]:
        with self.lock:
            return self.conn.ping()

    def upsert_heartbeat(
        self,
        service_name: str,
        instance_id: str,
        status: str = "OPERATIONAL",
        pid: int = 0,
        meta: Optional[Dict[str, Any]] = None,
        last_error: str = "",
    ):
        now_ep = time.time()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO service_heartbeats
                (service_name, instance_id, status, pid, last_heartbeat_epoch, last_heartbeat_ist, meta_json, last_error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(service_name) DO UPDATE SET
                    instance_id = excluded.instance_id,
                    status = excluded.status,
                    pid = excluded.pid,
                    last_heartbeat_epoch = excluded.last_heartbeat_epoch,
                    last_heartbeat_ist = excluded.last_heartbeat_ist,
                    meta_json = excluded.meta_json,
                    last_error = excluded.last_error
                """,
                (
                    str(service_name).lower(),
                    str(instance_id),
                    str(status).upper(),
                    int(pid or os.getpid()),
                    now_ep,
                    now_ist_str(),
                    json.dumps(meta or {}),
                    str(last_error or ""),
                ),
            )
            self.conn.commit()

    def get_heartbeats(self) -> Dict[str, Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM service_heartbeats").fetchall()
        out: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = json.loads(d.pop("meta_json", "{}") or "{}")
            except Exception:
                d["meta"] = {}
            out[d["service_name"]] = d
        return out

    # Paper Trades CRUD
    def add_paper_trade(self, trade: Dict[str, Any]) -> int:
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                """
                INSERT INTO paper_trades
                (signal_id, symbol, side, qty, entry_price, initial_sl, current_sl, target_1, target_2,
                 charges_inr, status, opened_ist, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)
                """,
                (
                    trade.get("signal_id"),
                    trade["symbol"],
                    trade["side"],
                    int(trade["qty"]),
                    float(trade["entry_price"]),
                    float(trade["initial_sl"]),
                    float(trade["current_sl"]),
                    float(trade["target_1"]),
                    float(trade["target_2"]),
                    float(trade.get("charges_inr", 0.0)),
                    now_ist_str(),
                    trade.get("notes", "PAPER DECISION-SUPPORT FILL"),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def get_paper_trades(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.lock:
            if status:
                rows = self.conn.execute(
                    "SELECT * FROM paper_trades WHERE status = ? ORDER BY id DESC", (status,)
                ).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM paper_trades ORDER BY id DESC LIMIT 60").fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _broker_fernet():
        import base64
        import hashlib
        from cryptography.fernet import Fernet
        raw_key = (
            os.getenv("DHANVIX_CREDENTIAL_KEY")
            or os.getenv("DHANVIX_API_TOKEN")
            or os.getenv("DATABASE_URL")
            or "dhanvix-local-dev-key"
        )
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    @classmethod
    def _encrypt_val(cls, plain: str) -> str:
        txt = str(plain or "")
        if not txt:
            return ""
        return cls._broker_fernet().encrypt(txt.encode("utf-8")).decode("utf-8")

    @classmethod
    def _decrypt_val(cls, token_str: str) -> str:
        txt = str(token_str or "")
        if not txt:
            return ""
        try:
            return cls._broker_fernet().decrypt(txt.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""

    @staticmethod
    def mask_api_key(api_key: str) -> str:
        k = str(api_key or "").strip()
        if len(k) <= 6:
            return "****"
        return f"{k[:4]}****{k[-4:]}"

    def record_broker_audit(self, broker_name: str, event_type: str, status: str, detail: str = "") -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_audit_logs (broker_name, event_type, status, detail, created_ist, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(broker_name).upper(), str(event_type).upper(), str(status).upper(), str(detail)[:400], now_ist_str(), time.time()),
            )
            self.conn.commit()

    def get_broker_audit_logs(self, broker_name: str = "GROWW", limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, broker_name, event_type, status, detail, created_ist FROM broker_audit_logs WHERE broker_name = ? ORDER BY id DESC LIMIT ?",
                (str(broker_name).upper(), max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_broker_connection(
        self,
        broker_name: str,
        api_key: str,
        api_secret: str,
        access_token: str,
        status: str = "CONNECTED",
        subscription_type: str = "READ_ONLY",
        permissions: Optional[List[str]] = None,
        account_profile: Optional[Dict[str, Any]] = None,
        snapshot: Optional[Dict[str, Any]] = None,
        last_error: str = "",
    ) -> Dict[str, Any]:
        bname = str(broker_name).upper()
        now_s = now_ist_str()
        masked = self.mask_api_key(api_key)
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_connections (
                    broker_name, api_key_enc, api_secret_enc, access_token_enc, key_masked,
                    status, subscription_type, permissions_json, account_profile_json,
                    snapshot_json, last_error, last_sync_ist, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(broker_name) DO UPDATE SET
                    api_key_enc = excluded.api_key_enc,
                    api_secret_enc = excluded.api_secret_enc,
                    access_token_enc = excluded.access_token_enc,
                    key_masked = excluded.key_masked,
                    status = excluded.status,
                    subscription_type = excluded.subscription_type,
                    permissions_json = excluded.permissions_json,
                    account_profile_json = excluded.account_profile_json,
                    snapshot_json = excluded.snapshot_json,
                    last_error = excluded.last_error,
                    last_sync_ist = excluded.last_sync_ist,
                    updated_ist = excluded.updated_ist
                """,
                (
                    bname,
                    self._encrypt_val(api_key),
                    self._encrypt_val(api_secret),
                    self._encrypt_val(access_token),
                    masked,
                    status,
                    subscription_type,
                    json.dumps(permissions or ["READ_ONLY_HOLDINGS", "READ_ONLY_POSITIONS", "READ_ONLY_MARGIN"]),
                    json.dumps(account_profile or {}),
                    json.dumps(snapshot or {}),
                    str(last_error or "")[:300],
                    now_s if status == "CONNECTED" else "",
                    now_s,
                ),
            )
            self.conn.commit()
        return self.get_broker_connection(bname, include_secrets=False) or {}

    def get_broker_connection(self, broker_name: str = "GROWW", include_secrets: bool = False) -> Optional[Dict[str, Any]]:
        bname = str(broker_name).upper()
        with self.lock:
            row = self.conn.execute("SELECT * FROM broker_connections WHERE broker_name = ?", (bname,)).fetchone()
        if not row:
            return None
        d = dict(row)
        out: Dict[str, Any] = {
            "broker_name": d.get("broker_name"),
            "key_masked": d.get("key_masked") or "",
            "status": d.get("status") or "DISCONNECTED",
            "subscription_type": d.get("subscription_type") or "READ_ONLY",
            "permissions": json.loads(d.get("permissions_json") or "[]"),
            "account_profile": json.loads(d.get("account_profile_json") or "{}"),
            "snapshot": json.loads(d.get("snapshot_json") or "{}"),
            "last_error": d.get("last_error") or "",
            "last_sync_ist": d.get("last_sync_ist") or "",
            "updated_ist": d.get("updated_ist") or "",
        }
        if include_secrets:
            out["api_key"] = self._decrypt_val(d.get("api_key_enc") or "")
            out["api_secret"] = self._decrypt_val(d.get("api_secret_enc") or "")
            out["access_token"] = self._decrypt_val(d.get("access_token_enc") or "")
        return out

    def disconnect_broker(self, broker_name: str = "GROWW") -> None:
        bname = str(broker_name).upper()
        with self.lock:
            self.conn.execute("DELETE FROM broker_connections WHERE broker_name = ?", (bname,))
            self.conn.commit()

    def upsert_daily_ai_report(
        self,
        report_id: str,
        report_date: str,
        status: str,
        trigger_mode: str,
        paper_net_pnl_inr: float,
        rl_training_status: str,
        rl_training_steps: int,
        rl_experiences_used: int,
        model_version: str,
        model_improvement_status: str,
        patterns_count: int,
        strategies_evaluated: int,
        pdf_path: str,
        pdf_bytes: bytes,
        snapshot: Dict[str, Any],
        error_text: str = "",
    ) -> Dict[str, Any]:
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO daily_ai_reports (
                    report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                    rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                    model_improvement_status, patterns_count, strategies_evaluated,
                    pdf_path, pdf_bytes, snapshot_json, error_text, generated_ist, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    report_id = excluded.report_id,
                    status = excluded.status,
                    trigger_mode = excluded.trigger_mode,
                    paper_net_pnl_inr = excluded.paper_net_pnl_inr,
                    rl_training_status = excluded.rl_training_status,
                    rl_training_steps = excluded.rl_training_steps,
                    rl_experiences_used = excluded.rl_experiences_used,
                    model_version = excluded.model_version,
                    model_improvement_status = excluded.model_improvement_status,
                    patterns_count = excluded.patterns_count,
                    strategies_evaluated = excluded.strategies_evaluated,
                    pdf_path = excluded.pdf_path,
                    pdf_bytes = excluded.pdf_bytes,
                    snapshot_json = excluded.snapshot_json,
                    error_text = excluded.error_text,
                    generated_ist = excluded.generated_ist,
                    created_epoch = excluded.created_epoch
                """,
                (
                    str(report_id),
                    str(report_date),
                    str(status),
                    str(trigger_mode),
                    float(paper_net_pnl_inr or 0.0),
                    str(rl_training_status),
                    int(rl_training_steps or 0),
                    int(rl_experiences_used or 0),
                    str(model_version or ""),
                    str(model_improvement_status),
                    int(patterns_count or 0),
                    int(strategies_evaluated or 0),
                    str(pdf_path or ""),
                    bytes(pdf_bytes or b""),
                    json.dumps(snapshot or {}, default=str),
                    str(error_text or "")[:400],
                    now_s,
                    time.time(),
                ),
            )
            self.conn.commit()
        return self.get_daily_ai_report(report_date, include_pdf=False) or {}

    def get_daily_ai_report(self, report_date: str, include_pdf: bool = False) -> Optional[Dict[str, Any]]:
        cols = (
            "report_id, report_date, status, trigger_mode, paper_net_pnl_inr, "
            "rl_training_status, rl_training_steps, rl_experiences_used, model_version, "
            "model_improvement_status, patterns_count, strategies_evaluated, pdf_path, "
            "snapshot_json, error_text, generated_ist, created_epoch"
        )
        if include_pdf:
            cols += ", pdf_bytes"
        with self.lock:
            row = self.conn.execute(f"SELECT {cols} FROM daily_ai_reports WHERE report_date = ?", (str(report_date),)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["snapshot"] = json.loads(d.pop("snapshot_json", "{}") or "{}")
        return d

    def list_daily_ai_reports(self, limit: int = 60, date_filter: Optional[str] = None, search: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if date_filter:
            clauses.append("report_date = ?")
            params.append(str(date_filter).strip())
        if search:
            q = f"%{str(search).strip()}%"
            clauses.append("(report_date LIKE ? OR rl_training_status LIKE ? OR model_version LIKE ? OR model_improvement_status LIKE ?)")
            params.extend([q, q, q, q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 365)))
        with self.lock:
            rows = self.conn.execute(
                f"""
                SELECT report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                       rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                       model_improvement_status, patterns_count, strategies_evaluated, pdf_path,
                       error_text, generated_ist, created_epoch
                FROM daily_ai_reports {where}
                ORDER BY report_date DESC, created_epoch DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_ai_learning(self, item: Dict[str, Any]) -> Dict[str, Any]:
        lid = str(item.get("learning_id") or "").strip()
        if not lid:
            raise ValueError("learning_id is required")
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO ai_learnings (
                    learning_id, discovery_date, title, description, supporting_evidence,
                    proposed_improvement, status, related_module, implementation_date,
                    validation_status, performance_after, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(learning_id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    supporting_evidence = excluded.supporting_evidence,
                    proposed_improvement = excluded.proposed_improvement,
                    status = excluded.status,
                    related_module = excluded.related_module,
                    implementation_date = excluded.implementation_date,
                    validation_status = excluded.validation_status,
                    performance_after = excluded.performance_after,
                    updated_ist = excluded.updated_ist
                """,
                (
                    lid,
                    str(item.get("discovery_date") or datetime.datetime.now(IST).strftime("%Y-%m-%d")),
                    str(item.get("title") or ""),
                    str(item.get("description") or ""),
                    str(item.get("supporting_evidence") or ""),
                    str(item.get("proposed_improvement") or ""),
                    str(item.get("status") or "DISCOVERED").upper(),
                    str(item.get("related_module") or ""),
                    str(item.get("implementation_date") or ""),
                    str(item.get("validation_status") or "PENDING").upper(),
                    str(item.get("performance_after") or ""),
                    now_s,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM ai_learnings WHERE learning_id = ?", (lid,)).fetchone()
        return dict(row) if row else {}

    def list_ai_learnings(self, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if status:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings WHERE status = ? ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (str(status).upper(), max(1, min(int(limit), 500))),
                ).fetchall()
        else:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_paper_trade_sl(self, trade_id: int, new_sl: float, breakeven_moved: bool, trail_active: bool):
        with self.lock:
            self.conn.execute(
                """
                UPDATE paper_trades
                SET current_sl = ?, breakeven_moved = ?, trail_active = ?
                WHERE id = ?
                """,
                (round(new_sl, 2), 1 if breakeven_moved else 0, 1 if trail_active else 0, trade_id),
            )
            self.conn.commit()

    def close_paper_trade(self, trade_id: int, exit_price: float, net_pnl: float, note: str = ""):
        with self.lock:
            self.conn.execute(
                """
                UPDATE paper_trades
                SET status = 'CLOSED', exit_price = ?, net_pnl_inr = ?, closed_ist = ?, notes = ?
                WHERE id = ?
                """,
                (round(exit_price, 2), round(net_pnl, 2), now_ist_str(), note, trade_id),
            )
            self.conn.commit()

    # Daily Monitored Picks & Deduplicated Push / Terminate Tracking
    def upsert_monitored_picks(self, trade_date: str, picks: List[Dict[str, Any]]):
        with self.lock:
            now_s = now_ist_str()
            for p in picks:
                self.conn.execute(
                    """
                    INSERT INTO monitored_picks
                    (trade_date, symbol, direction, entry_price, stop_loss, target_1, target_2, risk_reward, ltp_at_pick, status, created_ist, updated_ist)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?)
                    ON CONFLICT(trade_date, symbol) DO UPDATE SET
                        direction = excluded.direction,
                        entry_price = excluded.entry_price,
                        stop_loss = excluded.stop_loss,
                        target_1 = excluded.target_1,
                        target_2 = excluded.target_2,
                        risk_reward = excluded.risk_reward,
                        ltp_at_pick = excluded.ltp_at_pick,
                        updated_ist = excluded.updated_ist
                    """,
                    (
                        trade_date,
                        p["symbol"],
                        p["direction"],
                        float(p["entry"]),
                        float(p["sl"]),
                        float(p["t1"]),
                        float(p["t2"]),
                        float(p["rr"]),
                        float(p.get("ltp") or p["entry"]),
                        now_s,
                        now_s,
                    ),
                )
            self.conn.commit()

    def get_monitored_picks(self, trade_date: str) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM monitored_picks WHERE trade_date = ? ORDER BY ltp_at_pick ASC",
                (trade_date,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["notified_events"] = json.loads(d.pop("notified_events_json", "[]") or "[]")
            out.append(d)
        return out

    def record_monitored_pick_event(self, trade_date: str, symbol: str, event_key: str, new_status: Optional[str] = None):
        with self.lock:
            row = self.conn.execute(
                "SELECT notified_events_json, status FROM monitored_picks WHERE trade_date = ? AND symbol = ?",
                (trade_date, symbol),
            ).fetchone()
            if not row:
                return
            evts = json.loads(row["notified_events_json"] or "[]")
            if event_key not in evts:
                evts.append(event_key)
            status = new_status or row["status"]
            self.conn.execute(
                "UPDATE monitored_picks SET notified_events_json = ?, status = ?, updated_ist = ? WHERE trade_date = ? AND symbol = ?",
                (json.dumps(evts), status, now_ist_str(), trade_date, symbol),
            )
            self.conn.commit()

    def set_setting(self, key: str, value: Any):
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO app_settings (key, value, updated_ist)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_ist = excluded.updated_ist
                """,
                (str(key), str(value), now_ist_str()),
            )
            self.conn.commit()

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self.lock:
            row = self.conn.execute("SELECT value FROM app_settings WHERE key = ?", (str(key),)).fetchone()
        return row["value"] if row else default

    # Interactive Telegram User-Bought Positions (24x7/Intraday All-Agent Monitoring)
    def upsert_user_position(
        self,
        symbol: str,
        side: str,
        qty: int,
        buy_price: float,
        stop_loss: float,
        target_1: float,
        target_2: float,
        exchange: str = "NSE",
        trade_source: str = "TELEGRAM",
        linked_signal_id: Optional[int] = None,
        chat_id: str = "",
    ) -> Dict[str, Any]:
        raw_sym = symbol.strip().upper()
        ex = str(exchange or "NSE").upper().strip()
        if raw_sym.startswith("BSE:") or raw_sym.endswith(".BO"):
            ex = "BSE"
        elif raw_sym.startswith("NSE:") or raw_sym.endswith(".NS"):
            ex = "NSE"
        sym = raw_sym.replace("NSE:", "").replace("BSE:", "").replace(".NS", "").replace(".BO", "")
        side_norm = "SELL" if str(side).upper() in ("SELL", "SHORT") else "BUY"
        now_s = now_ist_str()
        with self.lock:
            existing = self.conn.execute(
                """
                SELECT id FROM user_positions
                WHERE symbol = ? AND COALESCE(exchange, 'NSE') = ?
                  AND status IN ('HOLDING', 'SELL_WARNED')
                ORDER BY id DESC LIMIT 1
                """,
                (sym, ex),
            ).fetchone()
            if existing:
                pos_id = int(existing["id"])
                self.conn.execute(
                    """
                    UPDATE user_positions
                    SET side = ?, qty = ?, buy_price = ?, stop_loss = ?, target_1 = ?, target_2 = ?,
                        status = 'HOLDING', monitoring_state = 'HOLD', last_alert_state = '',
                        last_alert_epoch = 0.0, notified_events_json = '{}', warning_reason = '',
                        exchange = ?, trade_source = ?, linked_signal_id = ?, chat_id = ?, updated_ist = ?
                    WHERE id = ?
                    """,
                    (
                        side_norm,
                        max(1, int(qty)),
                        float(buy_price),
                        float(stop_loss),
                        float(target_1),
                        float(target_2),
                        ex,
                        str(trade_source or "TELEGRAM"),
                        linked_signal_id,
                        str(chat_id or ""),
                        now_s,
                        pos_id,
                    ),
                )
            else:
                cur = self.conn.execute(
                    """
                    INSERT INTO user_positions
                    (symbol, side, qty, buy_price, stop_loss, target_1, target_2, status,
                     monitoring_state, notified_events_json, exchange, trade_source,
                     linked_signal_id, chat_id, opened_ist, updated_ist)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'HOLDING', 'HOLD', '{}', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sym,
                        side_norm,
                        max(1, int(qty)),
                        float(buy_price),
                        float(stop_loss),
                        float(target_1),
                        float(target_2),
                        ex,
                        str(trade_source or "TELEGRAM"),
                        linked_signal_id,
                        str(chat_id or ""),
                        now_s,
                        now_s,
                    ),
                )
                pos_id = int(cur.lastrowid)
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM user_positions WHERE id = ?", (pos_id,)).fetchone()
        res = dict(row)
        res["notified_events"] = json.loads(res.pop("notified_events_json", "{}") or "{}")
        return res

    def get_active_user_positions(self) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM user_positions WHERE status IN ('HOLDING', 'SELL_WARNED') ORDER BY id DESC"
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            raw = d.pop("notified_events_json", "{}") or "{}"
            try:
                d["notified_events"] = json.loads(raw)
            except Exception:
                d["notified_events"] = {}
            out.append(d)
        return out

    def record_user_position_event(
        self,
        pos_id: int,
        event_key: str,
        ts_epoch: float,
        new_status: Optional[str] = None,
        warning_reason: Optional[str] = None,
    ):
        now_s = now_ist_str()
        with self.lock:
            row = self.conn.execute(
                "SELECT notified_events_json, status, warning_reason FROM user_positions WHERE id = ?",
                (int(pos_id),),
            ).fetchone()
            if not row:
                return
            try:
                evts = json.loads(row["notified_events_json"] or "{}")
                if not isinstance(evts, dict):
                    evts = {}
            except Exception:
                evts = {}
            evts[event_key] = float(ts_epoch)
            status = new_status or row["status"]
            reason = warning_reason if warning_reason is not None else row["warning_reason"]
            self.conn.execute(
                """
                UPDATE user_positions
                SET notified_events_json = ?, status = ?, last_warning_ist = ?, warning_reason = ?, updated_ist = ?
                WHERE id = ?
                """,
                (json.dumps(evts), status, now_s, reason, now_s, int(pos_id)),
            )
            self.conn.commit()

    def close_user_position(self, symbol: Optional[str] = None) -> List[str]:
        now_s = now_ist_str()
        with self.lock:
            if symbol:
                sym = symbol.strip().upper().replace(".NS", "")
                rows = self.conn.execute(
                    "SELECT id, symbol FROM user_positions WHERE symbol = ? AND status IN ('HOLDING', 'SELL_WARNED')",
                    (sym,),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT id, symbol FROM user_positions WHERE status IN ('HOLDING', 'SELL_WARNED')"
                ).fetchall()
            closed_syms = [r["symbol"] for r in rows]
            if closed_syms:
                if symbol:
                    self.conn.execute(
                        "UPDATE user_positions SET status = 'EXITED', closed_ist = ?, updated_ist = ? WHERE symbol = ? AND status IN ('HOLDING', 'SELL_WARNED')",
                        (now_s, now_s, symbol.strip().upper().replace(".NS", "")),
                    )
                else:
                    self.conn.execute(
                        "UPDATE user_positions SET status = 'EXITED', closed_ist = ?, updated_ist = ? WHERE status IN ('HOLDING', 'SELL_WARNED')",
                        (now_s, now_s),
                    )
                self.conn.commit()
        return closed_syms

    # ── Reinforcement Learning Immutable Experiences & Model Governance ──────────────────────────
    def record_rl_decision(self, record: Dict[str, Any]) -> str:
        """Persist an immutable-intent RL decision (never overwrites existing decision_id)."""
        import uuid

        dec_id = str(record.get("decision_id") or f"rl_{record.get('symbol', 'SYM')}_{uuid.uuid4().hex[:10]}")
        ts_ist = str(record.get("timestamp_ist") or now_ist_str())
        obs_json = json.dumps(record.get("observation") or {})
        reward_json = json.dumps(record.get("reward_components") or {})
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO rl_experiences
                (decision_id, timestamp_ist, data_timestamp, symbol, exchange, timeframe, mode, model_version,
                 strategy_context, market_regime, observation_json, selected_action, decision_explanation,
                 entry_price, stop_loss, target_1, qty_shares, status, outcome_status, exit_price,
                 exit_timestamp, gross_pnl_inr, net_pnl_inr, transaction_costs_inr, mae_r, mfe_r,
                 reward_components_json, final_reward, finalized_ist)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dec_id,
                    ts_ist,
                    record.get("data_timestamp"),
                    str(record.get("symbol") or "").upper(),
                    str(record.get("exchange") or "NSE").upper(),
                    str(record.get("timeframe") or "5m").lower(),
                    str(record.get("mode") or "SHADOW").upper(),
                    str(record.get("model_version") or "UNVERIFIED"),
                    str(record.get("strategy_context") or ""),
                    str(record.get("market_regime") or "UNVERIFIED"),
                    obs_json,
                    str(record.get("selected_action") or "NO_TRADE").upper(),
                    str(record.get("decision_explanation") or ""),
                    record.get("entry_price"),
                    record.get("stop_loss"),
                    record.get("target_1"),
                    int(record.get("qty_shares") or 0),
                    str(record.get("status") or "OPEN").upper(),
                    record.get("outcome_status"),
                    record.get("exit_price"),
                    record.get("exit_timestamp"),
                    float(record.get("gross_pnl_inr") or 0.0),
                    float(record.get("net_pnl_inr") or 0.0),
                    float(record.get("transaction_costs_inr") or 0.0),
                    float(record.get("mae_r") or 0.0),
                    float(record.get("mfe_r") or 0.0),
                    reward_json,
                    record.get("final_reward"),
                    record.get("finalized_ist"),
                ),
            )
            self.conn.commit()
        return dec_id

    def migrate_recalculate_r_multiple(self) -> int:
        """Recalculate r_multiple & realized_r for existing closed paper positions and linked RL experiences."""
        updated = 0
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT position_id, fill_entry_price, trigger_price, initial_sl, qty_initial, net_pnl_inr, r_multiple, realized_r, rl_decision_id
                FROM paper_positions
                WHERE status = 'CLOSED'
                """
            ).fetchall()
            for r in rows:
                net_pnl = float(r["net_pnl_inr"] or 0.0)
                cur_rm = float(r["r_multiple"] or 0.0)
                cur_rr = float(r["realized_r"] or 0.0)
                if net_pnl == 0.0 and cur_rm == 0.0 and cur_rr == 0.0:
                    continue
                if cur_rm != 0.0 and cur_rr != 0.0:
                    continue
                entry = float(r["fill_entry_price"] or r["trigger_price"] or 0.0)
                sl = float(r["initial_sl"] or 0.0)
                qty = max(1, int(r["qty_initial"] or 1))
                init_risk = max(0.01, abs(entry - sl) * qty)
                calc_r = round(net_pnl / init_risk, 4)
                self.conn.execute(
                    "UPDATE paper_positions SET r_multiple = ?, realized_r = ? WHERE position_id = ?",
                    (calc_r, calc_r, r["position_id"]),
                )
                did = str(r["rl_decision_id"] or "").strip()
                if did:
                    self.conn.execute(
                        "UPDATE rl_experiences SET r_multiple = ? WHERE decision_id = ?",
                        (calc_r, did),
                    )
                updated += 1
            if updated:
                self.conn.commit()
        return updated

    def finalize_rl_experience(
        self,
        decision_id: str,
        outcome_status: str,
        exit_price: Optional[float],
        exit_timestamp: str,
        gross_pnl_inr: float,
        net_pnl_inr: float,
        transaction_costs_inr: float,
        mae_r: float,
        mfe_r: float,
        reward_components: Dict[str, Any],
        final_reward: float,
        r_multiple: Optional[float] = None,
        validity_status: str = "TRAINABLE",
        validity_reason: str = "",
    ) -> bool:
        """
        Finalize an OPEN RL experience with realized outcome and reward components.
        Once FINALIZED, the record is strictly immutable: attempting re-finalization raises ValueError.
        """
        now_s = now_ist_str()
        with self.lock:
            existing = self.conn.execute(
                "SELECT status, selected_action, observation_json, entry_price, stop_loss, qty_shares FROM rl_experiences WHERE decision_id = ?",
                (str(decision_id),),
            ).fetchone()
            if not existing:
                raise KeyError(f"Unknown RL decision_id '{decision_id}'.")
            if existing["status"] == "FINALIZED":
                raise ValueError(f"RL experience '{decision_id}' is already FINALIZED and immutable.")

            if r_multiple is None:
                ent = float(existing["entry_price"] or 0.0)
                sl = float(existing["stop_loss"] or 0.0)
                q = max(1, int(existing["qty_shares"] or 1))
                risk_d = abs(ent - sl) * q
                eff_r = round(float(net_pnl_inr) / max(0.01, risk_d), 4) if risk_d > 0 else 0.0
            else:
                eff_r = round(float(r_multiple), 4)

            if validity_status == "TRAINABLE":
                from core.rl.experience_adapter import validate_experience_record

                validity_status, validity_reason = validate_experience_record(
                    {
                        "selected_action": existing["selected_action"],
                        "observation_json": existing["observation_json"],
                        "entry_price": existing["entry_price"],
                        "stop_loss": existing["stop_loss"],
                        "qty_shares": existing["qty_shares"],
                        "transaction_costs_inr": transaction_costs_inr,
                        "mae_r": mae_r,
                        "mfe_r": mfe_r,
                        "net_pnl_inr": net_pnl_inr,
                        "r_multiple": eff_r,
                        "final_reward": final_reward,
                    }
                )

            cur = self.conn.execute(
                """
                UPDATE rl_experiences
                SET status = 'FINALIZED',
                    outcome_status = ?,
                    exit_price = ?,
                    exit_timestamp = ?,
                    gross_pnl_inr = ?,
                    net_pnl_inr = ?,
                    transaction_costs_inr = ?,
                    mae_r = ?,
                    mfe_r = ?,
                    r_multiple = ?,
                    reward_components_json = ?,
                    final_reward = ?,
                    validity_status = ?,
                    validity_reason = ?,
                    finalized_ist = ?
                WHERE decision_id = ? AND status = 'OPEN'
                """,
                (
                    str(outcome_status),
                    float(exit_price) if exit_price is not None else None,
                    str(exit_timestamp),
                    round(float(gross_pnl_inr), 2),
                    round(float(net_pnl_inr), 2),
                    round(float(transaction_costs_inr), 2),
                    round(float(mae_r), 4),
                    round(float(mfe_r), 4),
                    eff_r,
                    json.dumps(reward_components or {}),
                    round(float(final_reward), 4),
                    str(validity_status or "TRAINABLE"),
                    str(validity_reason or ""),
                    now_s,
                    str(decision_id),
                ),
            )
            self.conn.commit()
            return cur.rowcount == 1

    def get_rl_experiences(
        self,
        limit: int = 100,
        mode: Optional[str] = None,
        status: Optional[str] = None,
        symbol: Optional[str] = None,
        exchange: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if mode:
            clauses.append("mode = ?")
            params.append(mode.upper())
        if status:
            clauses.append("status = ?")
            params.append(status.upper())
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.upper())
        if exchange:
            clauses.append("exchange = ?")
            params.append(exchange.upper())
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(int(limit))
        with self.lock:
            rows = self.conn.execute(
                f"SELECT * FROM rl_experiences{where_sql} ORDER BY timestamp_ist DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["observation"] = json.loads(d.pop("observation_json", "{}") or "{}")
            d["reward_components"] = json.loads(d.pop("reward_components_json", "{}") or "{}")
            out.append(d)
        return out

    def record_oos_evaluation(
        self,
        model_version: str,
        dataset_hash: str,
        test_trades: int,
        expectancy_r: float,
        bootstrap_ci_low: float,
        notes: str = "",
    ) -> Dict[str, Any]:
        import uuid
        from loguru import logger

        with self.lock:
            prev = self.conn.execute(
                "SELECT COUNT(*) AS cnt FROM rl_oos_evaluations WHERE model_version = ?",
                (str(model_version),),
            ).fetchone()
            hit_count = int(prev["cnt"] if prev else 0) + 1
            if hit_count > 1:
                logger.warning(
                    f"[OOS_LOCK] Model '{model_version}' evaluated on OOS test set {hit_count} times!"
                )
            eid = f"oos_{uuid.uuid4().hex[:12]}"
            eval_ist = now_ist_str()
            self.conn.execute(
                """
                INSERT INTO rl_oos_evaluations
                (eval_id, model_version, dataset_hash, eval_ist, test_trades, expectancy_r, bootstrap_ci_low, hit_count, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (eid, str(model_version), str(dataset_hash), eval_ist, int(test_trades), float(expectancy_r), float(bootstrap_ci_low), hit_count, str(notes or "")),
            )
            self.conn.commit()
        return {"eval_id": eid, "hit_count": hit_count, "oos_reused_warning": hit_count > 1}

    def get_oos_evaluations(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM rl_oos_evaluations ORDER BY eval_ist DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _broker_fernet():
        import base64
        import hashlib
        from cryptography.fernet import Fernet
        raw_key = (
            os.getenv("DHANVIX_CREDENTIAL_KEY")
            or os.getenv("DHANVIX_API_TOKEN")
            or os.getenv("DATABASE_URL")
            or "dhanvix-local-dev-key"
        )
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    @classmethod
    def _encrypt_val(cls, plain: str) -> str:
        txt = str(plain or "")
        if not txt:
            return ""
        return cls._broker_fernet().encrypt(txt.encode("utf-8")).decode("utf-8")

    @classmethod
    def _decrypt_val(cls, token_str: str) -> str:
        txt = str(token_str or "")
        if not txt:
            return ""
        try:
            return cls._broker_fernet().decrypt(txt.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""

    @staticmethod
    def mask_api_key(api_key: str) -> str:
        k = str(api_key or "").strip()
        if len(k) <= 6:
            return "****"
        return f"{k[:4]}****{k[-4:]}"

    def record_broker_audit(self, broker_name: str, event_type: str, status: str, detail: str = "") -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_audit_logs (broker_name, event_type, status, detail, created_ist, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(broker_name).upper(), str(event_type).upper(), str(status).upper(), str(detail)[:400], now_ist_str(), time.time()),
            )
            self.conn.commit()

    def get_broker_audit_logs(self, broker_name: str = "GROWW", limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, broker_name, event_type, status, detail, created_ist FROM broker_audit_logs WHERE broker_name = ? ORDER BY id DESC LIMIT ?",
                (str(broker_name).upper(), max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_broker_connection(
        self,
        broker_name: str,
        api_key: str,
        api_secret: str,
        access_token: str,
        status: str = "CONNECTED",
        subscription_type: str = "READ_ONLY",
        permissions: Optional[List[str]] = None,
        account_profile: Optional[Dict[str, Any]] = None,
        snapshot: Optional[Dict[str, Any]] = None,
        last_error: str = "",
    ) -> Dict[str, Any]:
        bname = str(broker_name).upper()
        now_s = now_ist_str()
        masked = self.mask_api_key(api_key)
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_connections (
                    broker_name, api_key_enc, api_secret_enc, access_token_enc, key_masked,
                    status, subscription_type, permissions_json, account_profile_json,
                    snapshot_json, last_error, last_sync_ist, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(broker_name) DO UPDATE SET
                    api_key_enc = excluded.api_key_enc,
                    api_secret_enc = excluded.api_secret_enc,
                    access_token_enc = excluded.access_token_enc,
                    key_masked = excluded.key_masked,
                    status = excluded.status,
                    subscription_type = excluded.subscription_type,
                    permissions_json = excluded.permissions_json,
                    account_profile_json = excluded.account_profile_json,
                    snapshot_json = excluded.snapshot_json,
                    last_error = excluded.last_error,
                    last_sync_ist = excluded.last_sync_ist,
                    updated_ist = excluded.updated_ist
                """,
                (
                    bname,
                    self._encrypt_val(api_key),
                    self._encrypt_val(api_secret),
                    self._encrypt_val(access_token),
                    masked,
                    status,
                    subscription_type,
                    json.dumps(permissions or ["READ_ONLY_HOLDINGS", "READ_ONLY_POSITIONS", "READ_ONLY_MARGIN"]),
                    json.dumps(account_profile or {}),
                    json.dumps(snapshot or {}),
                    str(last_error or "")[:300],
                    now_s if status == "CONNECTED" else "",
                    now_s,
                ),
            )
            self.conn.commit()
        return self.get_broker_connection(bname, include_secrets=False) or {}

    def get_broker_connection(self, broker_name: str = "GROWW", include_secrets: bool = False) -> Optional[Dict[str, Any]]:
        bname = str(broker_name).upper()
        with self.lock:
            row = self.conn.execute("SELECT * FROM broker_connections WHERE broker_name = ?", (bname,)).fetchone()
        if not row:
            return None
        d = dict(row)
        out: Dict[str, Any] = {
            "broker_name": d.get("broker_name"),
            "key_masked": d.get("key_masked") or "",
            "status": d.get("status") or "DISCONNECTED",
            "subscription_type": d.get("subscription_type") or "READ_ONLY",
            "permissions": json.loads(d.get("permissions_json") or "[]"),
            "account_profile": json.loads(d.get("account_profile_json") or "{}"),
            "snapshot": json.loads(d.get("snapshot_json") or "{}"),
            "last_error": d.get("last_error") or "",
            "last_sync_ist": d.get("last_sync_ist") or "",
            "updated_ist": d.get("updated_ist") or "",
        }
        if include_secrets:
            out["api_key"] = self._decrypt_val(d.get("api_key_enc") or "")
            out["api_secret"] = self._decrypt_val(d.get("api_secret_enc") or "")
            out["access_token"] = self._decrypt_val(d.get("access_token_enc") or "")
        return out

    def disconnect_broker(self, broker_name: str = "GROWW") -> None:
        bname = str(broker_name).upper()
        with self.lock:
            self.conn.execute("DELETE FROM broker_connections WHERE broker_name = ?", (bname,))
            self.conn.commit()

    def upsert_daily_ai_report(
        self,
        report_id: str,
        report_date: str,
        status: str,
        trigger_mode: str,
        paper_net_pnl_inr: float,
        rl_training_status: str,
        rl_training_steps: int,
        rl_experiences_used: int,
        model_version: str,
        model_improvement_status: str,
        patterns_count: int,
        strategies_evaluated: int,
        pdf_path: str,
        pdf_bytes: bytes,
        snapshot: Dict[str, Any],
        error_text: str = "",
    ) -> Dict[str, Any]:
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO daily_ai_reports (
                    report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                    rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                    model_improvement_status, patterns_count, strategies_evaluated,
                    pdf_path, pdf_bytes, snapshot_json, error_text, generated_ist, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    report_id = excluded.report_id,
                    status = excluded.status,
                    trigger_mode = excluded.trigger_mode,
                    paper_net_pnl_inr = excluded.paper_net_pnl_inr,
                    rl_training_status = excluded.rl_training_status,
                    rl_training_steps = excluded.rl_training_steps,
                    rl_experiences_used = excluded.rl_experiences_used,
                    model_version = excluded.model_version,
                    model_improvement_status = excluded.model_improvement_status,
                    patterns_count = excluded.patterns_count,
                    strategies_evaluated = excluded.strategies_evaluated,
                    pdf_path = excluded.pdf_path,
                    pdf_bytes = excluded.pdf_bytes,
                    snapshot_json = excluded.snapshot_json,
                    error_text = excluded.error_text,
                    generated_ist = excluded.generated_ist,
                    created_epoch = excluded.created_epoch
                """,
                (
                    str(report_id),
                    str(report_date),
                    str(status),
                    str(trigger_mode),
                    float(paper_net_pnl_inr or 0.0),
                    str(rl_training_status),
                    int(rl_training_steps or 0),
                    int(rl_experiences_used or 0),
                    str(model_version or ""),
                    str(model_improvement_status),
                    int(patterns_count or 0),
                    int(strategies_evaluated or 0),
                    str(pdf_path or ""),
                    bytes(pdf_bytes or b""),
                    json.dumps(snapshot or {}, default=str),
                    str(error_text or "")[:400],
                    now_s,
                    time.time(),
                ),
            )
            self.conn.commit()
        return self.get_daily_ai_report(report_date, include_pdf=False) or {}

    def get_daily_ai_report(self, report_date: str, include_pdf: bool = False) -> Optional[Dict[str, Any]]:
        cols = (
            "report_id, report_date, status, trigger_mode, paper_net_pnl_inr, "
            "rl_training_status, rl_training_steps, rl_experiences_used, model_version, "
            "model_improvement_status, patterns_count, strategies_evaluated, pdf_path, "
            "snapshot_json, error_text, generated_ist, created_epoch"
        )
        if include_pdf:
            cols += ", pdf_bytes"
        with self.lock:
            row = self.conn.execute(f"SELECT {cols} FROM daily_ai_reports WHERE report_date = ?", (str(report_date),)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["snapshot"] = json.loads(d.pop("snapshot_json", "{}") or "{}")
        return d

    def list_daily_ai_reports(self, limit: int = 60, date_filter: Optional[str] = None, search: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if date_filter:
            clauses.append("report_date = ?")
            params.append(str(date_filter).strip())
        if search:
            q = f"%{str(search).strip()}%"
            clauses.append("(report_date LIKE ? OR rl_training_status LIKE ? OR model_version LIKE ? OR model_improvement_status LIKE ?)")
            params.extend([q, q, q, q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 365)))
        with self.lock:
            rows = self.conn.execute(
                f"""
                SELECT report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                       rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                       model_improvement_status, patterns_count, strategies_evaluated, pdf_path,
                       error_text, generated_ist, created_epoch
                FROM daily_ai_reports {where}
                ORDER BY report_date DESC, created_epoch DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_ai_learning(self, item: Dict[str, Any]) -> Dict[str, Any]:
        lid = str(item.get("learning_id") or "").strip()
        if not lid:
            raise ValueError("learning_id is required")
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO ai_learnings (
                    learning_id, discovery_date, title, description, supporting_evidence,
                    proposed_improvement, status, related_module, implementation_date,
                    validation_status, performance_after, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(learning_id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    supporting_evidence = excluded.supporting_evidence,
                    proposed_improvement = excluded.proposed_improvement,
                    status = excluded.status,
                    related_module = excluded.related_module,
                    implementation_date = excluded.implementation_date,
                    validation_status = excluded.validation_status,
                    performance_after = excluded.performance_after,
                    updated_ist = excluded.updated_ist
                """,
                (
                    lid,
                    str(item.get("discovery_date") or datetime.datetime.now(IST).strftime("%Y-%m-%d")),
                    str(item.get("title") or ""),
                    str(item.get("description") or ""),
                    str(item.get("supporting_evidence") or ""),
                    str(item.get("proposed_improvement") or ""),
                    str(item.get("status") or "DISCOVERED").upper(),
                    str(item.get("related_module") or ""),
                    str(item.get("implementation_date") or ""),
                    str(item.get("validation_status") or "PENDING").upper(),
                    str(item.get("performance_after") or ""),
                    now_s,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM ai_learnings WHERE learning_id = ?", (lid,)).fetchone()
        return dict(row) if row else {}

    def list_ai_learnings(self, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if status:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings WHERE status = ? ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (str(status).upper(), max(1, min(int(limit), 500))),
                ).fetchall()
        else:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
        return [dict(r) for r in rows]

    def get_rl_data_quality_summary(self) -> Dict[str, Any]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT mode, status, validity_status, validity_reason FROM rl_experiences"
            ).fetchall()
        trainable = 0
        invalid = 0
        paper_trainable = 0
        shadow_trainable = 0
        reasons: Dict[str, int] = {}
        for r in rows:
            if str(r["status"] or "").upper() != "FINALIZED":
                continue
            vs = str(r["validity_status"] or "TRAINABLE").upper()
            md = str(r["mode"] or "SHADOW").upper()
            if vs == "TRAINABLE":
                trainable += 1
                if md == "PAPER":
                    paper_trainable += 1
                elif md == "SHADOW":
                    shadow_trainable += 1
            else:
                invalid += 1
                rk = str(r["validity_reason"] or "UNKNOWN_INVALID")
                reasons[rk] = reasons.get(rk, 0) + 1
        return {
            "trainable_count": trainable,
            "invalid_count": invalid,
            "paper_trainable": paper_trainable,
            "shadow_trainable": shadow_trainable,
            "invalid_reasons": reasons,
        }

    def register_rl_model(self, model_info: Dict[str, Any]) -> str:
        """Register a trained RL model version without ever auto-promoting it to APPROVED."""
        ver = str(model_info["model_version"])
        gate_passed = 1 if model_info.get("gate_passed") else 0
        init_status = "CANDIDATE" if gate_passed else "REJECTED"
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO rl_models
                (model_version, algorithm, feature_schema_version, artifact_path, status, gate_passed,
                 approved_by, created_ist, promoted_ist, train_metrics_json, val_metrics_json,
                 test_metrics_json, baseline_comparison_json, promotion_notes)
                VALUES (?, ?, ?, ?, ?, ?, '', ?, '', ?, ?, ?, ?, ?)
                ON CONFLICT(model_version) DO UPDATE SET
                    artifact_path = excluded.artifact_path,
                    status = excluded.status,
                    gate_passed = excluded.gate_passed,
                    train_metrics_json = excluded.train_metrics_json,
                    val_metrics_json = excluded.val_metrics_json,
                    test_metrics_json = excluded.test_metrics_json,
                    baseline_comparison_json = excluded.baseline_comparison_json,
                    promotion_notes = excluded.promotion_notes
                """,
                (
                    ver,
                    str(model_info.get("algorithm") or "DoubleDQN"),
                    str(model_info.get("feature_schema_version") or "1.0.0"),
                    str(model_info.get("artifact_path") or ""),
                    init_status,
                    gate_passed,
                    str(model_info.get("created_ist") or now_ist_str()),
                    json.dumps(model_info.get("train_metrics") or {}),
                    json.dumps(model_info.get("val_metrics") or {}),
                    json.dumps(model_info.get("test_metrics") or {}),
                    json.dumps(model_info.get("baseline_comparison") or {}),
                    str(model_info.get("promotion_notes") or ""),
                ),
            )
            self.conn.commit()
        return ver

    def _hydrate_rl_model(self, r: Any) -> Dict[str, Any]:
        d = dict(r)
        d["gate_passed"] = bool(d.get("gate_passed"))
        for jk in ("train_metrics", "val_metrics", "test_metrics", "baseline_comparison"):
            d[jk] = json.loads(d.pop(f"{jk}_json", "{}") or "{}")
        return d

    def get_rl_models(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM rl_models ORDER BY created_ist DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [self._hydrate_rl_model(r) for r in rows]

    def get_active_rl_model(self) -> Optional[Dict[str, Any]]:
        active_ver = self.get_setting("active_rl_model_version")
        with self.lock:
            if active_ver:
                row = self.conn.execute(
                    "SELECT * FROM rl_models WHERE model_version = ? AND status = 'APPROVED'",
                    (active_ver,),
                ).fetchone()
                if row:
                    return self._hydrate_rl_model(row)
            row = self.conn.execute(
                "SELECT * FROM rl_models WHERE status = 'APPROVED' ORDER BY promoted_ist DESC LIMIT 1"
            ).fetchone()
        return self._hydrate_rl_model(row) if row else None

    def promote_rl_model(
        self,
        model_version: str,
        approve: bool = False,
        approved_by: str = "operator",
        notes: str = "",
    ) -> Dict[str, Any]:
        """Promote a gate-verified CANDIDATE/ARCHIVED model ONLY when explicitly approved."""
        if not approve:
            raise ValueError("Explicit approve=True authorization is required before promoting any RL model.")
        now_s = now_ist_str()
        with self.lock:
            row = self.conn.execute("SELECT * FROM rl_models WHERE model_version = ?", (str(model_version),)).fetchone()
            if not row:
                raise KeyError(f"Unknown RL model version '{model_version}'.")
            if int(row["gate_passed"] or 0) != 1:
                raise ValueError(
                    f"Cannot promote RL model '{model_version}': evaluation gate did not pass ({row['promotion_notes']})."
                )
            self.conn.execute("UPDATE rl_models SET status = 'ARCHIVED' WHERE status = 'APPROVED'")
            self.conn.execute(
                """
                UPDATE rl_models
                SET status = 'APPROVED', approved_by = ?, promoted_ist = ?, promotion_notes = ?
                WHERE model_version = ?
                """,
                (str(approved_by), now_s, notes or row["promotion_notes"], str(model_version)),
            )
            self.conn.commit()
            updated = self.conn.execute("SELECT * FROM rl_models WHERE model_version = ?", (str(model_version),)).fetchone()
        self.set_setting("active_rl_model_version", str(model_version))
        return self._hydrate_rl_model(updated)

    def rollback_rl_model(
        self,
        target_version: str,
        rolled_back_by: str = "operator",
        reason: str = "rollback to prior approved model",
    ) -> Dict[str, Any]:
        """Roll back active RL model cleanly to an earlier gate-passed model version."""
        now_s = now_ist_str()
        with self.lock:
            target = self.conn.execute("SELECT * FROM rl_models WHERE model_version = ?", (str(target_version),)).fetchone()
            if not target:
                raise KeyError(f"Cannot rollback: target model '{target_version}' not found.")
            if int(target["gate_passed"] or 0) != 1 or target["status"] == "REJECTED":
                raise ValueError(f"Cannot rollback to unapproved/rejected model '{target_version}'.")
            self.conn.execute(
                "UPDATE rl_models SET status = 'ROLLED_BACK', promotion_notes = ? WHERE status = 'APPROVED' AND model_version != ?",
                (f"Rolled back by {rolled_back_by}: {reason}", str(target_version)),
            )
            self.conn.execute(
                "UPDATE rl_models SET status = 'APPROVED', promoted_ist = ? WHERE model_version = ?",
                (now_s, str(target_version)),
            )
            self.conn.commit()
            restored = self.conn.execute("SELECT * FROM rl_models WHERE model_version = ?", (str(target_version),)).fetchone()
        self.set_setting("active_rl_model_version", str(target_version))
        return self._hydrate_rl_model(restored)

    # ═══════════════ WORK 07: IMMUTABLE SHADOW SIGNALS & OUTCOMES ═══════════════
    def record_shadow_signal(self, sig: Dict[str, Any]) -> str:
        """Append-only immutable shadow signal recording. Rejects overwriting an existing signal_id."""
        import uuid

        sid = str(sig.get("signal_id") or f"shd_{sig.get('symbol', 'SYM')}_{uuid.uuid4().hex[:10]}")
        created = str(sig.get("created_ist") or now_ist_str())
        with self.lock:
            existing = self.conn.execute(
                "SELECT signal_id FROM shadow_signals WHERE signal_id = ?",
                (sid,),
            ).fetchone()
            if existing:
                raise ValueError(f"Shadow signal '{sid}' already exists and is immutable.")
            self.conn.execute(
                """
                INSERT INTO shadow_signals
                (signal_id, created_ist, exchange, symbol, timeframe, strategy_id, strategy_version,
                 rl_model_version, market_regime, session_bucket, decision, entry_trigger, stop_loss,
                 target_1, target_2, invalidation_conditions_json, observation_json, data_provider,
                 data_timestamp, data_freshness, decision_explanation, validation_status, rl_decision_id, is_shadow)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    sid,
                    created,
                    str(sig.get("exchange") or "NSE").upper(),
                    str(sig.get("symbol") or "").upper(),
                    str(sig.get("timeframe") or "5m").lower(),
                    str(sig.get("strategy_id") or sig.get("strategy") or "UNKNOWN"),
                    str(sig.get("strategy_version") or "1.0.0"),
                    str(sig.get("rl_model_version") or "NONE_UNAPPROVED"),
                    str(sig.get("market_regime") or "UNVERIFIED"),
                    str(sig.get("session_bucket") or "OFF_SESSION"),
                    str(sig.get("decision") or "NO_TRADE").upper(),
                    sig.get("entry_trigger"),
                    sig.get("stop_loss"),
                    sig.get("target_1"),
                    sig.get("target_2"),
                    json.dumps(sig.get("invalidation_conditions") or []),
                    json.dumps(sig.get("observation") or {}),
                    str(sig.get("data_provider") or "unknown"),
                    sig.get("data_timestamp"),
                    str(sig.get("data_freshness") or "MISSING"),
                    str(sig.get("decision_explanation") or ""),
                    str(sig.get("validation_status") or "RECORDED"),
                    str(sig.get("rl_decision_id") or ""),
                ),
            )
            eval_status = "RESOLVED" if str(sig.get("decision") or "NO_TRADE").upper() == "NO_TRADE" else "PENDING"
            self.conn.execute(
                """
                INSERT INTO shadow_outcomes
                (signal_id, evaluation_status, outcome_label, outcome_origin, last_evaluated_ist,
                 resolved_ist, evaluation_note)
                VALUES (?, ?, ?, 'SHADOW_HYPOTHETICAL', ?, ?, ?)
                """,
                (
                    sid,
                    eval_status,
                    "NO_TRADE_RECORDED" if eval_status == "RESOLVED" else "",
                    created,
                    created if eval_status == "RESOLVED" else "",
                    str(sig.get("evaluation_note") or ("No directional entry generated." if eval_status == "RESOLVED" else "Awaiting subsequent market bars.")),
                ),
            )
            self.conn.commit()
        return sid

    def update_shadow_signal(self, signal_id: str, **_: Any):
        """Explicit safeguard: historical shadow signal definitions can never be mutated."""
        raise PermissionError(f"Shadow signal '{signal_id}' is strictly immutable and cannot be modified.")

    def finalize_shadow_outcome(self, outcome: Dict[str, Any]) -> bool:
        """Finalize or update a PENDING shadow_outcomes row without touching shadow_signals."""
        sid = str(outcome["signal_id"])
        now_s = now_ist_str()
        ev_status = str(outcome.get("evaluation_status") or "RESOLVED").upper()
        with self.lock:
            row = self.conn.execute(
                "SELECT evaluation_status FROM shadow_outcomes WHERE signal_id = ?",
                (sid,),
            ).fetchone()
            if not row:
                raise KeyError(f"Unknown shadow signal_id '{sid}'.")
            if row["evaluation_status"] in ("RESOLVED", "INVALIDATED", "EXPIRED"):
                raise ValueError(f"Shadow outcome '{sid}' is already '{row['evaluation_status']}' and immutable.")
            cur = self.conn.execute(
                """
                UPDATE shadow_outcomes
                SET evaluation_status = ?, outcome_label = ?, last_evaluated_ist = ?, resolved_ist = ?,
                    exit_price = ?, exit_timestamp = ?, holding_minutes = ?, mae_r = ?, mfe_r = ?,
                    gross_pnl_inr = ?, charges_inr = ?, slippage_inr = ?, net_pnl_inr = ?,
                    realized_r = ?, reward_final = ?, reward_components_json = ?, cost_model_version = ?,
                    ambiguous_bar_assumption = ?, evaluation_note = ?
                WHERE signal_id = ? AND evaluation_status = 'PENDING'
                """,
                (
                    ev_status,
                    str(outcome.get("outcome_label") or ""),
                    now_s,
                    now_s if ev_status in ("RESOLVED", "INVALIDATED", "EXPIRED") else "",
                    outcome.get("exit_price"),
                    str(outcome.get("exit_timestamp") or ""),
                    int(outcome.get("holding_minutes") or 0),
                    round(float(outcome.get("mae_r") or 0.0), 4),
                    round(float(outcome.get("mfe_r") or 0.0), 4),
                    round(float(outcome.get("gross_pnl_inr") or 0.0), 2),
                    round(float(outcome.get("charges_inr") or 0.0), 2),
                    round(float(outcome.get("slippage_inr") or 0.0), 2),
                    round(float(outcome.get("net_pnl_inr") or 0.0), 2),
                    round(float(outcome.get("realized_r") or 0.0), 4),
                    outcome.get("reward_final"),
                    json.dumps(outcome.get("reward_components") or {}),
                    str(outcome.get("cost_model_version") or ""),
                    str(outcome.get("ambiguous_bar_assumption") or ""),
                    str(outcome.get("evaluation_note") or ""),
                    sid,
                ),
            )
            self.conn.commit()
            return cur.rowcount == 1

    def touch_shadow_outcome_evaluation(self, signal_id: str, mae_r: float, mfe_r: float, note: str = ""):
        """Update running evaluation timestamp / excursion on a PENDING shadow outcome cleanly."""
        with self.lock:
            self.conn.execute(
                """
                UPDATE shadow_outcomes
                SET last_evaluated_ist = ?, mae_r = ?, mfe_r = ?, evaluation_note = ?
                WHERE signal_id = ? AND evaluation_status = 'PENDING'
                """,
                (now_ist_str(), round(float(mae_r), 4), round(float(mfe_r), 4), note, str(signal_id)),
            )
            self.conn.commit()

    def get_shadow_signals(
        self,
        limit: int = 100,
        evaluation_status: Optional[str] = None,
        symbol: Optional[str] = None,
        exchange: Optional[str] = None,
        strategy_id: Optional[str] = None,
        decision: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if evaluation_status:
            clauses.append("o.evaluation_status = ?")
            params.append(evaluation_status.upper())
        if symbol:
            clauses.append("s.symbol = ?")
            params.append(symbol.upper())
        if exchange:
            clauses.append("s.exchange = ?")
            params.append(exchange.upper())
        if strategy_id:
            clauses.append("s.strategy_id = ?")
            params.append(strategy_id)
        if decision:
            clauses.append("s.decision = ?")
            params.append(decision.upper())
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(int(limit))
        with self.lock:
            rows = self.conn.execute(
                f"""
                SELECT s.*,
                       o.evaluation_status, o.outcome_label, o.outcome_origin, o.last_evaluated_ist,
                       o.resolved_ist, o.exit_price, o.exit_timestamp, o.holding_minutes,
                       o.mae_r, o.mfe_r, o.gross_pnl_inr, o.charges_inr, o.slippage_inr,
                       o.net_pnl_inr, o.realized_r, o.reward_final, o.reward_components_json,
                       o.cost_model_version, o.ambiguous_bar_assumption, o.evaluation_note
                FROM shadow_signals s
                LEFT JOIN shadow_outcomes o ON s.signal_id = o.signal_id
                {where_sql}
                ORDER BY s.created_ist DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d["invalidation_conditions"] = json.loads(d.pop("invalidation_conditions_json", "[]") or "[]")
            d["observation"] = json.loads(d.pop("observation_json", "{}") or "{}")
            d["reward_components"] = json.loads(d.pop("reward_components_json", "{}") or "{}")
            d["is_shadow"] = bool(d.get("is_shadow", 1))
            out.append(d)
        return out

    # ═══════════════ WORK 07: SEPARATE PAPER ACCOUNT & POSITIONS ═══════════════
    def get_or_create_paper_account(
        self,
        account_id: str = "default_paper",
        initial_capital_inr: float = 100_000.0,
        leverage_x: float = 1.0,
    ) -> Dict[str, Any]:
        today_str = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        now_s = now_ist_str()
        with self.lock:
            row = self.conn.execute("SELECT * FROM paper_accounts WHERE account_id = ?", (account_id,)).fetchone()
            if not row:
                cap = round(max(1_000.0, float(initial_capital_inr)), 2)
                lev = round(max(1.0, float(leverage_x)), 2)
                self.conn.execute(
                    """
                    INSERT INTO paper_accounts
                    (account_id, initial_capital_inr, cash_available_inr, realized_pnl_inr, unrealized_pnl_inr,
                     equity_inr, peak_equity_inr, max_drawdown_pct, leverage_x, daily_realized_pnl_inr,
                     trades_today, consecutive_losses, daily_loss_locked, cooldown_active, last_reset_date, updated_ist)
                    VALUES (?, ?, ?, 0.0, 0.0, ?, ?, 0.0, ?, 0.0, 0, 0, 0, 0, ?, ?)
                    """,
                    (account_id, cap, cap, cap, cap, lev, today_str, now_s),
                )
                self.conn.commit()
                row = self.conn.execute("SELECT * FROM paper_accounts WHERE account_id = ?", (account_id,)).fetchone()
        return self._hydrate_paper_account(row)

    def update_paper_account(self, account_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        if not fields:
            return self.get_or_create_paper_account(account_id)
        allowed = {
            "initial_capital_inr", "cash_available_inr", "realized_pnl_inr", "unrealized_pnl_inr",
            "equity_inr", "peak_equity_inr", "max_drawdown_pct", "leverage_x", "daily_realized_pnl_inr",
            "trades_today", "consecutive_losses", "daily_loss_locked", "cooldown_active", "last_reset_date",
        }
        assigns: List[str] = []
        vals: List[Any] = []
        for k, v in fields.items():
            if k in allowed:
                assigns.append(f"{k} = ?")
                vals.append(1 if (isinstance(v, bool)) else v)
        assigns.append("updated_ist = ?")
        vals.append(now_ist_str())
        vals.append(account_id)
        with self.lock:
            self.conn.execute(
                f"UPDATE paper_accounts SET {', '.join(assigns)} WHERE account_id = ?",
                tuple(vals),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM paper_accounts WHERE account_id = ?", (account_id,)).fetchone()
        return self._hydrate_paper_account(row)

    def reset_paper_account(
        self,
        account_id: str = "default_paper",
        initial_capital_inr: Optional[float] = None,
        leverage_x: Optional[float] = None,
    ) -> Dict[str, Any]:
        cur = self.get_or_create_paper_account(account_id)
        cap = round(max(1_000.0, float(initial_capital_inr if initial_capital_inr is not None else cur["initial_capital_inr"])), 2)
        lev = round(max(1.0, float(leverage_x if leverage_x is not None else 1.0)), 2)
        now_s = now_ist_str()
        today_str = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        with self.lock:
            active_rows = self.conn.execute(
                "SELECT position_id FROM paper_positions WHERE account_id = ? AND status IN ('PENDING', 'OPEN', 'PARTIALLY_CLOSED')",
                (str(account_id),),
            ).fetchall()
            if active_rows:
                self.conn.execute(
                    """
                    UPDATE paper_positions
                    SET status = 'CANCELLED',
                        qty_remaining = 0,
                        unrealized_pnl_inr = 0.0,
                        exit_reason = 'ACCOUNT_RESET',
                        closed_ist = ?,
                        notes = 'Closed on paper account reset'
                    WHERE account_id = ? AND status IN ('PENDING', 'OPEN', 'PARTIALLY_CLOSED')
                    """,
                    (now_s, str(account_id)),
                )
                for r in active_rows:
                    pid = r["position_id"] if isinstance(r, dict) or hasattr(r, "keys") else r[0]
                    self.conn.execute(
                        """
                        INSERT INTO paper_position_events (event_id, position_id, event_type, event_ist, data_timestamp, price, details)
                        VALUES (?, ?, 'ACCOUNT_RESET', ?, ?, NULL, 'Position cancelled atomically during paper account reset.')
                        """,
                        (f"evt_rst_{pid}_{int(time.time()*1000)}", str(pid), now_s, now_s),
                    )
            self.conn.execute("DELETE FROM paper_equity_curve WHERE account_id = ?", (str(account_id),))
            self.conn.execute(
                """
                INSERT INTO paper_equity_curve
                (point_id, account_id, timestamp_ist, cash_available_inr, realized_pnl_inr,
                 unrealized_pnl_inr, equity_inr, drawdown_pct, open_positions_count, note)
                VALUES (?, ?, ?, ?, 0.0, 0.0, ?, 0.0, 0, 'Account Reset')
                """,
                (f"pt_reset_{account_id}_{int(time.time()*1000)}", str(account_id), now_s, cap, cap),
            )
            self.conn.commit()
        return self.update_paper_account(
            account_id,
            {
                "initial_capital_inr": cap,
                "cash_available_inr": cap,
                "realized_pnl_inr": 0.0,
                "unrealized_pnl_inr": 0.0,
                "equity_inr": cap,
                "peak_equity_inr": cap,
                "max_drawdown_pct": 0.0,
                "leverage_x": lev,
                "daily_realized_pnl_inr": 0.0,
                "trades_today": 0,
                "consecutive_losses": 0,
                "daily_loss_locked": 0,
                "cooldown_active": 0,
                "last_reset_date": today_str,
            },
        )

    def _hydrate_paper_account(self, row: Any) -> Dict[str, Any]:
        d = dict(row)
        d["daily_loss_locked"] = bool(d.get("daily_loss_locked"))
        d["cooldown_active"] = bool(d.get("cooldown_active"))
        return d

    def create_paper_position(self, pos: Dict[str, Any]) -> str:
        import uuid

        pid = str(pos.get("position_id") or f"ppr_{pos.get('symbol', 'SYM')}_{uuid.uuid4().hex[:10]}")
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO paper_positions
                (position_id, account_id, signal_id, exchange, symbol, timeframe, strategy_id,
                 strategy_version, rl_model_version, session_bucket, market_regime, direction, status,
                 trigger_price, fill_entry_price, qty_initial, qty_remaining, initial_sl, current_sl,
                 target_1, target_2, atr_at_entry, partial_1r_taken, breakeven_moved, trail_active,
                 exit_variant, simulated_fill_assumption, cost_model_version, gross_pnl_inr, charges_inr,
                 slippage_inr, net_pnl_inr, realized_r, unrealized_pnl_inr, last_mark_price, pending_bars,
                 data_timestamp, opened_ist, filled_ist, closed_ist, exit_reason, rl_decision_id, simulated, notes,
                 source_agent, signal_source, confluence_signal_id, reasoning_summary, experience_recorded)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    str(pos.get("account_id") or "default_paper"),
                    str(pos.get("signal_id") or ""),
                    str(pos.get("exchange") or "NSE").upper(),
                    str(pos.get("symbol") or "").upper(),
                    str(pos.get("timeframe") or "5m").lower(),
                    str(pos.get("strategy_id") or "UNKNOWN"),
                    str(pos.get("strategy_version") or "1.0.0"),
                    str(pos.get("rl_model_version") or "NONE_UNAPPROVED"),
                    str(pos.get("session_bucket") or "MIDDAY"),
                    str(pos.get("market_regime") or "UNVERIFIED"),
                    str(pos.get("direction") or "LONG").upper(),
                    str(pos.get("status") or "PENDING").upper(),
                    round(float(pos.get("trigger_price") or 0.0), 4),
                    pos.get("fill_entry_price"),
                    int(pos.get("qty_initial") or 0),
                    int(pos.get("qty_remaining") or 0),
                    round(float(pos.get("initial_sl") or 0.0), 4),
                    round(float(pos.get("current_sl") or 0.0), 4),
                    round(float(pos.get("target_1") or 0.0), 4),
                    round(float(pos.get("target_2") or 0.0), 4),
                    round(float(pos.get("atr_at_entry") or 0.0), 4),
                    1 if pos.get("partial_1r_taken") else 0,
                    1 if pos.get("breakeven_moved") else 0,
                    1 if pos.get("trail_active") else 0,
                    str(pos.get("exit_variant") or "VARIANT_B_PARTIAL_1R_BE"),
                    str(pos.get("simulated_fill_assumption") or ""),
                    str(pos.get("cost_model_version") or ""),
                    round(float(pos.get("gross_pnl_inr") or 0.0), 2),
                    round(float(pos.get("charges_inr") or 0.0), 2),
                    round(float(pos.get("slippage_inr") or 0.0), 2),
                    round(float(pos.get("net_pnl_inr") or 0.0), 2),
                    round(float(pos.get("realized_r") or 0.0), 4),
                    round(float(pos.get("unrealized_pnl_inr") or 0.0), 2),
                    round(float(pos.get("last_mark_price") or 0.0), 4),
                    int(pos.get("pending_bars") or 0),
                    str(pos.get("data_timestamp") or ""),
                    str(pos.get("opened_ist") or now_ist_str()),
                    str(pos.get("filled_ist") or ""),
                    str(pos.get("closed_ist") or ""),
                    str(pos.get("exit_reason") or ""),
                    str(pos.get("rl_decision_id") or ""),
                    str(pos.get("notes") or ""),
                    str(pos.get("source_agent") or "shadow_validation"),
                    str(pos.get("signal_source") or "SHADOW"),
                    pos.get("confluence_signal_id"),
                    str(pos.get("reasoning_summary") or ""),
                    1 if pos.get("experience_recorded") else 0,
                ),
            )
            self.conn.commit()
        return pid

    def update_paper_position(self, position_id: str, fields: Dict[str, Any]):
        if not fields:
            return
        allowed = {
            "status", "fill_entry_price", "qty_remaining", "current_sl", "partial_1r_taken",
            "breakeven_moved", "trail_active", "simulated_fill_assumption", "gross_pnl_inr",
            "charges_inr", "slippage_inr", "net_pnl_inr", "realized_r", "r_multiple",
            "same_bar_exit", "unrealized_pnl_inr",
            "last_mark_price", "pending_bars", "filled_ist", "closed_ist", "exit_reason",
            "rl_decision_id", "notes", "source_agent", "signal_source", "confluence_signal_id",
            "reasoning_summary", "experience_recorded",
        }
        assigns: List[str] = []
        vals: List[Any] = []
        for k, v in fields.items():
            if k in allowed:
                assigns.append(f"{k} = ?")
                vals.append(1 if isinstance(v, bool) else v)
        if not assigns:
            return
        vals.append(position_id)
        with self.lock:
            self.conn.execute(
                f"UPDATE paper_positions SET {', '.join(assigns)} WHERE position_id = ?",
                tuple(vals),
            )
            self.conn.commit()

    def get_paper_positions(
        self,
        limit: int = 100,
        status: Optional[str] = None,
        statuses: Optional[List[str]] = None,
        account_id: Optional[str] = "default_paper",
        symbol: Optional[str] = None,
        exchange: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if account_id:
            clauses.append("account_id = ?")
            params.append(account_id)
        if status:
            clauses.append("status = ?")
            params.append(status.upper())
        elif statuses:
            qs = ", ".join(["?"] * len(statuses))
            clauses.append(f"status IN ({qs})")
            params.extend([s.upper() for s in statuses])
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.upper())
        if exchange:
            clauses.append("exchange = ?")
            params.append(exchange.upper())
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(int(limit))
        with self.lock:
            rows = self.conn.execute(
                f"SELECT * FROM paper_positions{where_sql} ORDER BY opened_ist DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            for bkey in ("partial_1r_taken", "breakeven_moved", "trail_active", "simulated"):
                d[bkey] = bool(d.get(bkey))
            out.append(d)
        return out

    def add_paper_position_event(self, event: Dict[str, Any]) -> str:
        import uuid

        eid = str(event.get("event_id") or f"pevt_{uuid.uuid4().hex[:12]}")
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO paper_position_events
                (event_id, position_id, event_type, event_ist, data_timestamp, price, qty,
                 pnl_delta_inr, charges_delta_inr, details)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    str(event["position_id"]),
                    str(event["event_type"]).upper(),
                    str(event.get("event_ist") or now_ist_str()),
                    str(event.get("data_timestamp") or ""),
                    event.get("price"),
                    int(event.get("qty") or 0),
                    round(float(event.get("pnl_delta_inr") or 0.0), 2),
                    round(float(event.get("charges_delta_inr") or 0.0), 2),
                    str(event.get("details") or ""),
                ),
            )
            self.conn.commit()
        return eid

    def get_paper_position_events(self, position_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        with self.lock:
            if position_id:
                rows = self.conn.execute(
                    "SELECT * FROM paper_position_events WHERE position_id = ? ORDER BY event_ist ASC LIMIT ?",
                    (position_id, int(limit)),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM paper_position_events ORDER BY event_ist DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _broker_fernet():
        import base64
        import hashlib
        from cryptography.fernet import Fernet
        raw_key = (
            os.getenv("DHANVIX_CREDENTIAL_KEY")
            or os.getenv("DHANVIX_API_TOKEN")
            or os.getenv("DATABASE_URL")
            or "dhanvix-local-dev-key"
        )
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    @classmethod
    def _encrypt_val(cls, plain: str) -> str:
        txt = str(plain or "")
        if not txt:
            return ""
        return cls._broker_fernet().encrypt(txt.encode("utf-8")).decode("utf-8")

    @classmethod
    def _decrypt_val(cls, token_str: str) -> str:
        txt = str(token_str or "")
        if not txt:
            return ""
        try:
            return cls._broker_fernet().decrypt(txt.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""

    @staticmethod
    def mask_api_key(api_key: str) -> str:
        k = str(api_key or "").strip()
        if len(k) <= 6:
            return "****"
        return f"{k[:4]}****{k[-4:]}"

    def record_broker_audit(self, broker_name: str, event_type: str, status: str, detail: str = "") -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_audit_logs (broker_name, event_type, status, detail, created_ist, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(broker_name).upper(), str(event_type).upper(), str(status).upper(), str(detail)[:400], now_ist_str(), time.time()),
            )
            self.conn.commit()

    def get_broker_audit_logs(self, broker_name: str = "GROWW", limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, broker_name, event_type, status, detail, created_ist FROM broker_audit_logs WHERE broker_name = ? ORDER BY id DESC LIMIT ?",
                (str(broker_name).upper(), max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_broker_connection(
        self,
        broker_name: str,
        api_key: str,
        api_secret: str,
        access_token: str,
        status: str = "CONNECTED",
        subscription_type: str = "READ_ONLY",
        permissions: Optional[List[str]] = None,
        account_profile: Optional[Dict[str, Any]] = None,
        snapshot: Optional[Dict[str, Any]] = None,
        last_error: str = "",
    ) -> Dict[str, Any]:
        bname = str(broker_name).upper()
        now_s = now_ist_str()
        masked = self.mask_api_key(api_key)
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_connections (
                    broker_name, api_key_enc, api_secret_enc, access_token_enc, key_masked,
                    status, subscription_type, permissions_json, account_profile_json,
                    snapshot_json, last_error, last_sync_ist, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(broker_name) DO UPDATE SET
                    api_key_enc = excluded.api_key_enc,
                    api_secret_enc = excluded.api_secret_enc,
                    access_token_enc = excluded.access_token_enc,
                    key_masked = excluded.key_masked,
                    status = excluded.status,
                    subscription_type = excluded.subscription_type,
                    permissions_json = excluded.permissions_json,
                    account_profile_json = excluded.account_profile_json,
                    snapshot_json = excluded.snapshot_json,
                    last_error = excluded.last_error,
                    last_sync_ist = excluded.last_sync_ist,
                    updated_ist = excluded.updated_ist
                """,
                (
                    bname,
                    self._encrypt_val(api_key),
                    self._encrypt_val(api_secret),
                    self._encrypt_val(access_token),
                    masked,
                    status,
                    subscription_type,
                    json.dumps(permissions or ["READ_ONLY_HOLDINGS", "READ_ONLY_POSITIONS", "READ_ONLY_MARGIN"]),
                    json.dumps(account_profile or {}),
                    json.dumps(snapshot or {}),
                    str(last_error or "")[:300],
                    now_s if status == "CONNECTED" else "",
                    now_s,
                ),
            )
            self.conn.commit()
        return self.get_broker_connection(bname, include_secrets=False) or {}

    def get_broker_connection(self, broker_name: str = "GROWW", include_secrets: bool = False) -> Optional[Dict[str, Any]]:
        bname = str(broker_name).upper()
        with self.lock:
            row = self.conn.execute("SELECT * FROM broker_connections WHERE broker_name = ?", (bname,)).fetchone()
        if not row:
            return None
        d = dict(row)
        out: Dict[str, Any] = {
            "broker_name": d.get("broker_name"),
            "key_masked": d.get("key_masked") or "",
            "status": d.get("status") or "DISCONNECTED",
            "subscription_type": d.get("subscription_type") or "READ_ONLY",
            "permissions": json.loads(d.get("permissions_json") or "[]"),
            "account_profile": json.loads(d.get("account_profile_json") or "{}"),
            "snapshot": json.loads(d.get("snapshot_json") or "{}"),
            "last_error": d.get("last_error") or "",
            "last_sync_ist": d.get("last_sync_ist") or "",
            "updated_ist": d.get("updated_ist") or "",
        }
        if include_secrets:
            out["api_key"] = self._decrypt_val(d.get("api_key_enc") or "")
            out["api_secret"] = self._decrypt_val(d.get("api_secret_enc") or "")
            out["access_token"] = self._decrypt_val(d.get("access_token_enc") or "")
        return out

    def disconnect_broker(self, broker_name: str = "GROWW") -> None:
        bname = str(broker_name).upper()
        with self.lock:
            self.conn.execute("DELETE FROM broker_connections WHERE broker_name = ?", (bname,))
            self.conn.commit()

    def upsert_daily_ai_report(
        self,
        report_id: str,
        report_date: str,
        status: str,
        trigger_mode: str,
        paper_net_pnl_inr: float,
        rl_training_status: str,
        rl_training_steps: int,
        rl_experiences_used: int,
        model_version: str,
        model_improvement_status: str,
        patterns_count: int,
        strategies_evaluated: int,
        pdf_path: str,
        pdf_bytes: bytes,
        snapshot: Dict[str, Any],
        error_text: str = "",
    ) -> Dict[str, Any]:
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO daily_ai_reports (
                    report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                    rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                    model_improvement_status, patterns_count, strategies_evaluated,
                    pdf_path, pdf_bytes, snapshot_json, error_text, generated_ist, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    report_id = excluded.report_id,
                    status = excluded.status,
                    trigger_mode = excluded.trigger_mode,
                    paper_net_pnl_inr = excluded.paper_net_pnl_inr,
                    rl_training_status = excluded.rl_training_status,
                    rl_training_steps = excluded.rl_training_steps,
                    rl_experiences_used = excluded.rl_experiences_used,
                    model_version = excluded.model_version,
                    model_improvement_status = excluded.model_improvement_status,
                    patterns_count = excluded.patterns_count,
                    strategies_evaluated = excluded.strategies_evaluated,
                    pdf_path = excluded.pdf_path,
                    pdf_bytes = excluded.pdf_bytes,
                    snapshot_json = excluded.snapshot_json,
                    error_text = excluded.error_text,
                    generated_ist = excluded.generated_ist,
                    created_epoch = excluded.created_epoch
                """,
                (
                    str(report_id),
                    str(report_date),
                    str(status),
                    str(trigger_mode),
                    float(paper_net_pnl_inr or 0.0),
                    str(rl_training_status),
                    int(rl_training_steps or 0),
                    int(rl_experiences_used or 0),
                    str(model_version or ""),
                    str(model_improvement_status),
                    int(patterns_count or 0),
                    int(strategies_evaluated or 0),
                    str(pdf_path or ""),
                    bytes(pdf_bytes or b""),
                    json.dumps(snapshot or {}, default=str),
                    str(error_text or "")[:400],
                    now_s,
                    time.time(),
                ),
            )
            self.conn.commit()
        return self.get_daily_ai_report(report_date, include_pdf=False) or {}

    def get_daily_ai_report(self, report_date: str, include_pdf: bool = False) -> Optional[Dict[str, Any]]:
        cols = (
            "report_id, report_date, status, trigger_mode, paper_net_pnl_inr, "
            "rl_training_status, rl_training_steps, rl_experiences_used, model_version, "
            "model_improvement_status, patterns_count, strategies_evaluated, pdf_path, "
            "snapshot_json, error_text, generated_ist, created_epoch"
        )
        if include_pdf:
            cols += ", pdf_bytes"
        with self.lock:
            row = self.conn.execute(f"SELECT {cols} FROM daily_ai_reports WHERE report_date = ?", (str(report_date),)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["snapshot"] = json.loads(d.pop("snapshot_json", "{}") or "{}")
        return d

    def list_daily_ai_reports(self, limit: int = 60, date_filter: Optional[str] = None, search: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if date_filter:
            clauses.append("report_date = ?")
            params.append(str(date_filter).strip())
        if search:
            q = f"%{str(search).strip()}%"
            clauses.append("(report_date LIKE ? OR rl_training_status LIKE ? OR model_version LIKE ? OR model_improvement_status LIKE ?)")
            params.extend([q, q, q, q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 365)))
        with self.lock:
            rows = self.conn.execute(
                f"""
                SELECT report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                       rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                       model_improvement_status, patterns_count, strategies_evaluated, pdf_path,
                       error_text, generated_ist, created_epoch
                FROM daily_ai_reports {where}
                ORDER BY report_date DESC, created_epoch DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_ai_learning(self, item: Dict[str, Any]) -> Dict[str, Any]:
        lid = str(item.get("learning_id") or "").strip()
        if not lid:
            raise ValueError("learning_id is required")
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO ai_learnings (
                    learning_id, discovery_date, title, description, supporting_evidence,
                    proposed_improvement, status, related_module, implementation_date,
                    validation_status, performance_after, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(learning_id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    supporting_evidence = excluded.supporting_evidence,
                    proposed_improvement = excluded.proposed_improvement,
                    status = excluded.status,
                    related_module = excluded.related_module,
                    implementation_date = excluded.implementation_date,
                    validation_status = excluded.validation_status,
                    performance_after = excluded.performance_after,
                    updated_ist = excluded.updated_ist
                """,
                (
                    lid,
                    str(item.get("discovery_date") or datetime.datetime.now(IST).strftime("%Y-%m-%d")),
                    str(item.get("title") or ""),
                    str(item.get("description") or ""),
                    str(item.get("supporting_evidence") or ""),
                    str(item.get("proposed_improvement") or ""),
                    str(item.get("status") or "DISCOVERED").upper(),
                    str(item.get("related_module") or ""),
                    str(item.get("implementation_date") or ""),
                    str(item.get("validation_status") or "PENDING").upper(),
                    str(item.get("performance_after") or ""),
                    now_s,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM ai_learnings WHERE learning_id = ?", (lid,)).fetchone()
        return dict(row) if row else {}

    def list_ai_learnings(self, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if status:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings WHERE status = ? ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (str(status).upper(), max(1, min(int(limit), 500))),
                ).fetchall()
        else:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
        return [dict(r) for r in rows]

    def append_paper_equity_point(self, point: Dict[str, Any]) -> str:
        import uuid

        pt_id = str(point.get("point_id") or f"eq_{uuid.uuid4().hex[:12]}")
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO paper_equity_curve
                (point_id, account_id, timestamp_ist, cash_available_inr, realized_pnl_inr,
                 unrealized_pnl_inr, equity_inr, drawdown_pct, open_positions_count, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pt_id,
                    str(point.get("account_id") or "default_paper"),
                    str(point.get("timestamp_ist") or now_ist_str()),
                    round(float(point.get("cash_available_inr") or 0.0), 2),
                    round(float(point.get("realized_pnl_inr") or 0.0), 2),
                    round(float(point.get("unrealized_pnl_inr") or 0.0), 2),
                    round(float(point.get("equity_inr") or 0.0), 2),
                    round(float(point.get("drawdown_pct") or 0.0), 2),
                    int(point.get("open_positions_count") or 0),
                    str(point.get("note") or ""),
                ),
            )
            self.conn.commit()
        return pt_id

    def get_paper_equity_curve(self, account_id: str = "default_paper", limit: int = 120) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM paper_equity_curve WHERE account_id = ? ORDER BY timestamp_ist ASC LIMIT ?",
                (account_id, int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _broker_fernet():
        import base64
        import hashlib
        from cryptography.fernet import Fernet
        raw_key = (
            os.getenv("DHANVIX_CREDENTIAL_KEY")
            or os.getenv("DHANVIX_API_TOKEN")
            or os.getenv("DATABASE_URL")
            or "dhanvix-local-dev-key"
        )
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    @classmethod
    def _encrypt_val(cls, plain: str) -> str:
        txt = str(plain or "")
        if not txt:
            return ""
        return cls._broker_fernet().encrypt(txt.encode("utf-8")).decode("utf-8")

    @classmethod
    def _decrypt_val(cls, token_str: str) -> str:
        txt = str(token_str or "")
        if not txt:
            return ""
        try:
            return cls._broker_fernet().decrypt(txt.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""

    @staticmethod
    def mask_api_key(api_key: str) -> str:
        k = str(api_key or "").strip()
        if len(k) <= 6:
            return "****"
        return f"{k[:4]}****{k[-4:]}"

    def record_broker_audit(self, broker_name: str, event_type: str, status: str, detail: str = "") -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_audit_logs (broker_name, event_type, status, detail, created_ist, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(broker_name).upper(), str(event_type).upper(), str(status).upper(), str(detail)[:400], now_ist_str(), time.time()),
            )
            self.conn.commit()

    def get_broker_audit_logs(self, broker_name: str = "GROWW", limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, broker_name, event_type, status, detail, created_ist FROM broker_audit_logs WHERE broker_name = ? ORDER BY id DESC LIMIT ?",
                (str(broker_name).upper(), max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_broker_connection(
        self,
        broker_name: str,
        api_key: str,
        api_secret: str,
        access_token: str,
        status: str = "CONNECTED",
        subscription_type: str = "READ_ONLY",
        permissions: Optional[List[str]] = None,
        account_profile: Optional[Dict[str, Any]] = None,
        snapshot: Optional[Dict[str, Any]] = None,
        last_error: str = "",
    ) -> Dict[str, Any]:
        bname = str(broker_name).upper()
        now_s = now_ist_str()
        masked = self.mask_api_key(api_key)
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_connections (
                    broker_name, api_key_enc, api_secret_enc, access_token_enc, key_masked,
                    status, subscription_type, permissions_json, account_profile_json,
                    snapshot_json, last_error, last_sync_ist, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(broker_name) DO UPDATE SET
                    api_key_enc = excluded.api_key_enc,
                    api_secret_enc = excluded.api_secret_enc,
                    access_token_enc = excluded.access_token_enc,
                    key_masked = excluded.key_masked,
                    status = excluded.status,
                    subscription_type = excluded.subscription_type,
                    permissions_json = excluded.permissions_json,
                    account_profile_json = excluded.account_profile_json,
                    snapshot_json = excluded.snapshot_json,
                    last_error = excluded.last_error,
                    last_sync_ist = excluded.last_sync_ist,
                    updated_ist = excluded.updated_ist
                """,
                (
                    bname,
                    self._encrypt_val(api_key),
                    self._encrypt_val(api_secret),
                    self._encrypt_val(access_token),
                    masked,
                    status,
                    subscription_type,
                    json.dumps(permissions or ["READ_ONLY_HOLDINGS", "READ_ONLY_POSITIONS", "READ_ONLY_MARGIN"]),
                    json.dumps(account_profile or {}),
                    json.dumps(snapshot or {}),
                    str(last_error or "")[:300],
                    now_s if status == "CONNECTED" else "",
                    now_s,
                ),
            )
            self.conn.commit()
        return self.get_broker_connection(bname, include_secrets=False) or {}

    def get_broker_connection(self, broker_name: str = "GROWW", include_secrets: bool = False) -> Optional[Dict[str, Any]]:
        bname = str(broker_name).upper()
        with self.lock:
            row = self.conn.execute("SELECT * FROM broker_connections WHERE broker_name = ?", (bname,)).fetchone()
        if not row:
            return None
        d = dict(row)
        out: Dict[str, Any] = {
            "broker_name": d.get("broker_name"),
            "key_masked": d.get("key_masked") or "",
            "status": d.get("status") or "DISCONNECTED",
            "subscription_type": d.get("subscription_type") or "READ_ONLY",
            "permissions": json.loads(d.get("permissions_json") or "[]"),
            "account_profile": json.loads(d.get("account_profile_json") or "{}"),
            "snapshot": json.loads(d.get("snapshot_json") or "{}"),
            "last_error": d.get("last_error") or "",
            "last_sync_ist": d.get("last_sync_ist") or "",
            "updated_ist": d.get("updated_ist") or "",
        }
        if include_secrets:
            out["api_key"] = self._decrypt_val(d.get("api_key_enc") or "")
            out["api_secret"] = self._decrypt_val(d.get("api_secret_enc") or "")
            out["access_token"] = self._decrypt_val(d.get("access_token_enc") or "")
        return out

    def disconnect_broker(self, broker_name: str = "GROWW") -> None:
        bname = str(broker_name).upper()
        with self.lock:
            self.conn.execute("DELETE FROM broker_connections WHERE broker_name = ?", (bname,))
            self.conn.commit()

    def upsert_daily_ai_report(
        self,
        report_id: str,
        report_date: str,
        status: str,
        trigger_mode: str,
        paper_net_pnl_inr: float,
        rl_training_status: str,
        rl_training_steps: int,
        rl_experiences_used: int,
        model_version: str,
        model_improvement_status: str,
        patterns_count: int,
        strategies_evaluated: int,
        pdf_path: str,
        pdf_bytes: bytes,
        snapshot: Dict[str, Any],
        error_text: str = "",
    ) -> Dict[str, Any]:
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO daily_ai_reports (
                    report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                    rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                    model_improvement_status, patterns_count, strategies_evaluated,
                    pdf_path, pdf_bytes, snapshot_json, error_text, generated_ist, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    report_id = excluded.report_id,
                    status = excluded.status,
                    trigger_mode = excluded.trigger_mode,
                    paper_net_pnl_inr = excluded.paper_net_pnl_inr,
                    rl_training_status = excluded.rl_training_status,
                    rl_training_steps = excluded.rl_training_steps,
                    rl_experiences_used = excluded.rl_experiences_used,
                    model_version = excluded.model_version,
                    model_improvement_status = excluded.model_improvement_status,
                    patterns_count = excluded.patterns_count,
                    strategies_evaluated = excluded.strategies_evaluated,
                    pdf_path = excluded.pdf_path,
                    pdf_bytes = excluded.pdf_bytes,
                    snapshot_json = excluded.snapshot_json,
                    error_text = excluded.error_text,
                    generated_ist = excluded.generated_ist,
                    created_epoch = excluded.created_epoch
                """,
                (
                    str(report_id),
                    str(report_date),
                    str(status),
                    str(trigger_mode),
                    float(paper_net_pnl_inr or 0.0),
                    str(rl_training_status),
                    int(rl_training_steps or 0),
                    int(rl_experiences_used or 0),
                    str(model_version or ""),
                    str(model_improvement_status),
                    int(patterns_count or 0),
                    int(strategies_evaluated or 0),
                    str(pdf_path or ""),
                    bytes(pdf_bytes or b""),
                    json.dumps(snapshot or {}, default=str),
                    str(error_text or "")[:400],
                    now_s,
                    time.time(),
                ),
            )
            self.conn.commit()
        return self.get_daily_ai_report(report_date, include_pdf=False) or {}

    def get_daily_ai_report(self, report_date: str, include_pdf: bool = False) -> Optional[Dict[str, Any]]:
        cols = (
            "report_id, report_date, status, trigger_mode, paper_net_pnl_inr, "
            "rl_training_status, rl_training_steps, rl_experiences_used, model_version, "
            "model_improvement_status, patterns_count, strategies_evaluated, pdf_path, "
            "snapshot_json, error_text, generated_ist, created_epoch"
        )
        if include_pdf:
            cols += ", pdf_bytes"
        with self.lock:
            row = self.conn.execute(f"SELECT {cols} FROM daily_ai_reports WHERE report_date = ?", (str(report_date),)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["snapshot"] = json.loads(d.pop("snapshot_json", "{}") or "{}")
        return d

    def list_daily_ai_reports(self, limit: int = 60, date_filter: Optional[str] = None, search: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if date_filter:
            clauses.append("report_date = ?")
            params.append(str(date_filter).strip())
        if search:
            q = f"%{str(search).strip()}%"
            clauses.append("(report_date LIKE ? OR rl_training_status LIKE ? OR model_version LIKE ? OR model_improvement_status LIKE ?)")
            params.extend([q, q, q, q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 365)))
        with self.lock:
            rows = self.conn.execute(
                f"""
                SELECT report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                       rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                       model_improvement_status, patterns_count, strategies_evaluated, pdf_path,
                       error_text, generated_ist, created_epoch
                FROM daily_ai_reports {where}
                ORDER BY report_date DESC, created_epoch DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_ai_learning(self, item: Dict[str, Any]) -> Dict[str, Any]:
        lid = str(item.get("learning_id") or "").strip()
        if not lid:
            raise ValueError("learning_id is required")
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO ai_learnings (
                    learning_id, discovery_date, title, description, supporting_evidence,
                    proposed_improvement, status, related_module, implementation_date,
                    validation_status, performance_after, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(learning_id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    supporting_evidence = excluded.supporting_evidence,
                    proposed_improvement = excluded.proposed_improvement,
                    status = excluded.status,
                    related_module = excluded.related_module,
                    implementation_date = excluded.implementation_date,
                    validation_status = excluded.validation_status,
                    performance_after = excluded.performance_after,
                    updated_ist = excluded.updated_ist
                """,
                (
                    lid,
                    str(item.get("discovery_date") or datetime.datetime.now(IST).strftime("%Y-%m-%d")),
                    str(item.get("title") or ""),
                    str(item.get("description") or ""),
                    str(item.get("supporting_evidence") or ""),
                    str(item.get("proposed_improvement") or ""),
                    str(item.get("status") or "DISCOVERED").upper(),
                    str(item.get("related_module") or ""),
                    str(item.get("implementation_date") or ""),
                    str(item.get("validation_status") or "PENDING").upper(),
                    str(item.get("performance_after") or ""),
                    now_s,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM ai_learnings WHERE learning_id = ?", (lid,)).fetchone()
        return dict(row) if row else {}

    def list_ai_learnings(self, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if status:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings WHERE status = ? ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (str(status).upper(), max(1, min(int(limit), 500))),
                ).fetchall()
        else:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
        return [dict(r) for r in rows]

    def purge_legacy_strategy_stats(self) -> int:
        """Remove pre-Work-02 mixed-timeframe ('Hybrid 1h+5m') rows from strategy_stats."""
        with self.lock:
            cur = self.conn.execute(
                "DELETE FROM strategy_stats WHERE timeframe_desc LIKE ?",
                ("%Hybrid 1h+5m%",),
            )
            self.conn.commit()
            return int(cur.rowcount or 0)

    def prune_operational_history(
        self,
        agent_logs_days: int = 14,
        agent_logs_max_rows: int = 15_000,
        candles_days: int = 120,
        alerts_days: int = 30,
        vacuum: bool = False,
    ) -> Dict[str, int]:
        """Bound high-growth operational tables safely across both SQLite and PostgreSQL."""
        now_dt = datetime.datetime.now(IST)
        logs_cutoff = (now_dt - datetime.timedelta(days=max(1, int(agent_logs_days)))).strftime("%Y-%m-%d")
        alerts_cutoff = (now_dt - datetime.timedelta(days=max(1, int(alerts_days)))).strftime("%Y-%m-%d")
        candles_cutoff_ep = int((datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=max(1, int(candles_days)))).timestamp())

        with self.lock:
            c1 = self.conn.execute(
                "DELETE FROM agent_logs WHERE substr(created_ist, 1, 10) < ?",
                (logs_cutoff,),
            )
            deleted_logs = int(c1.rowcount or 0)
            if int(agent_logs_max_rows) > 0:
                c1b = self.conn.execute(
                    "DELETE FROM agent_logs WHERE id NOT IN (SELECT id FROM agent_logs ORDER BY id DESC LIMIT ?)",
                    (int(agent_logs_max_rows),),
                )
                deleted_logs += int(c1b.rowcount or 0)

            c2 = self.conn.execute(
                "DELETE FROM candles_cache WHERE ts_epoch < ?",
                (candles_cutoff_ep,),
            )
            deleted_candles = int(c2.rowcount or 0)

            c3 = self.conn.execute(
                "DELETE FROM alert_history WHERE substr(created_ist, 1, 10) < ?",
                (alerts_cutoff,),
            )
            deleted_alerts = int(c3.rowcount or 0)
            self.conn.commit()

            if vacuum and not self.is_postgres:
                try:
                    self.conn.execute("VACUUM")
                except Exception:
                    pass

        return {
            "agent_logs_deleted": deleted_logs,
            "candles_cache_deleted": deleted_candles,
            "alert_history_deleted": deleted_alerts,
        }

    # ═══════════════ CLOUD CONCURRENCY, RL ARTIFACTS & TELEGRAM STORE ═══════════════
    def acquire_pg_advisory_lock(self, lock_key: str) -> None:
        """Acquire transaction-scoped advisory lock when running on PostgreSQL."""
        if not self.is_postgres:
            return
        try:
            self.conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (str(lock_key),))
        except Exception:
            pass

    def create_rl_training_job(self, job: Dict[str, Any]) -> int:
        now_s = now_ist_str()
        ep = float(job.get("started_epoch") or time.time())
        with self.lock:
            cur = self.conn.execute(
                """
                INSERT INTO rl_training_jobs
                (job_queue_id, trigger_mode, status, experience_count, new_experience_count,
                 train_steps, model_version, promotion_eligible, metrics_json, error,
                 started_epoch, started_ist, worker_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.get("job_queue_id"),
                    str(job.get("trigger_mode") or "SCHEDULED"),
                    str(job.get("status") or "RUNNING"),
                    int(job.get("experience_count") or 0),
                    int(job.get("new_experience_count") or 0),
                    int(job.get("train_steps") or 0),
                    job.get("model_version"),
                    1 if job.get("promotion_eligible") else 0,
                    json.dumps(job.get("metrics") or {}),
                    str(job.get("error") or ""),
                    ep,
                    str(job.get("started_ist") or now_s),
                    str(job.get("worker_id") or ""),
                ),
            )
            self.conn.commit()
            return int(cur.lastrowid or 0)

    def update_rl_training_job(self, job_id: int, updates: Dict[str, Any]) -> None:
        if not updates:
            return
        sets = []
        vals: List[Any] = []
        for k, v in updates.items():
            if k == "metrics":
                sets.append("metrics_json = ?")
                vals.append(json.dumps(v or {}))
            elif k == "promotion_eligible":
                sets.append("promotion_eligible = ?")
                vals.append(1 if v else 0)
            else:
                sets.append(f"{k} = ?")
                vals.append(v)
        vals.append(int(job_id))
        with self.lock:
            self.conn.execute(f"UPDATE rl_training_jobs SET {', '.join(sets)} WHERE id = ?", tuple(vals))
            self.conn.commit()

    def get_rl_training_jobs(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM rl_training_jobs ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["metrics"] = json.loads(d.get("metrics_json") or "{}")
            except Exception:
                d["metrics"] = {}
            d["promotion_eligible"] = bool(d.get("promotion_eligible"))
            out.append(d)
        return out

    def save_rl_model_artifact(
        self,
        model_version: str,
        algorithm: str,
        schema_version: str,
        artifact_path: str,
        checksum_sha256: str,
        weights_blob: bytes,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        now_s = now_ist_str()
        ep = time.time()
        with self.lock:
            existing = self.conn.execute(
                "SELECT id FROM rl_model_artifacts WHERE model_version = ?",
                (str(model_version),),
            ).fetchone()
            if existing:
                self.conn.execute(
                    """
                    UPDATE rl_model_artifacts
                    SET algorithm = ?, schema_version = ?, artifact_path = ?, checksum_sha256 = ?,
                        byte_size = ?, weights_blob = ?, metadata_json = ?, created_ist = ?, created_epoch = ?
                    WHERE model_version = ?
                    """,
                    (
                        str(algorithm),
                        str(schema_version),
                        str(artifact_path),
                        str(checksum_sha256),
                        len(weights_blob),
                        weights_blob,
                        json.dumps(metadata or {}),
                        now_s,
                        ep,
                        str(model_version),
                    ),
                )
            else:
                self.conn.execute(
                    """
                    INSERT INTO rl_model_artifacts
                    (model_version, algorithm, schema_version, artifact_path, checksum_sha256,
                     byte_size, weights_blob, metadata_json, created_ist, created_epoch)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(model_version),
                        str(algorithm),
                        str(schema_version),
                        str(artifact_path),
                        str(checksum_sha256),
                        len(weights_blob),
                        weights_blob,
                        json.dumps(metadata or {}),
                        now_s,
                        ep,
                    ),
                )
            self.conn.commit()

    def get_rl_model_artifact(self, model_version: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM rl_model_artifacts WHERE model_version = ?",
                (str(model_version),),
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["metadata"] = json.loads(d.get("metadata_json") or "{}")
        except Exception:
            d["metadata"] = {}
        return d

    def has_telegram_update_id(self, update_id: str) -> bool:
        if not update_id:
            return False
        with self.lock:
            row = self.conn.execute(
                "SELECT id FROM telegram_messages WHERE update_id = ?",
                (str(update_id),),
            ).fetchone()
        return row is not None

    def record_telegram_message(
        self,
        *,
        chat_id: str,
        raw_text: str,
        response_text: str = "",
        direction: str = "INBOUND",
        command: str = "",
        update_id: Optional[str] = None,
        sender_name: str = "",
        symbol: Optional[str] = None,
        exchange: Optional[str] = None,
        authorized: bool = True,
        status: str = "PROCESSED",
    ) -> Dict[str, Any]:
        now_s = now_ist_str()
        ep = time.time()
        uid = str(update_id).strip() if update_id else None
        with self.lock:
            if uid:
                existing = self.conn.execute(
                    "SELECT id FROM telegram_messages WHERE update_id = ?",
                    (uid,),
                ).fetchone()
                if existing:
                    return {"inserted": False, "duplicate": True, "id": existing["id"] if hasattr(existing, "keys") else existing[0]}
            cur = self.conn.execute(
                """
                INSERT INTO telegram_messages
                (update_id, chat_id, sender_name, direction, command, raw_text, response_text,
                 symbol, exchange, authorized, status, created_ist, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    str(chat_id),
                    str(sender_name or ""),
                    str(direction or "INBOUND"),
                    str(command or ""),
                    str(raw_text or ""),
                    str(response_text or ""),
                    symbol.upper() if symbol else None,
                    exchange.upper() if exchange else None,
                    1 if authorized else 0,
                    str(status or "PROCESSED"),
                    now_s,
                    ep,
                ),
            )
            self.conn.commit()
            return {"inserted": True, "duplicate": False, "id": int(cur.lastrowid or 0)}

    def get_telegram_messages(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM telegram_messages ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["authorized"] = bool(d.get("authorized"))
            out.append(d)
        return out

    def find_user_positions_by_symbol(
        self,
        symbol: str,
        exchange: Optional[str] = None,
        statuses: tuple[str, ...] = ("HOLDING", "SELL_WARNED"),
    ) -> List[Dict[str, Any]]:
        sym = str(symbol or "").upper().strip().replace(".NS", "").replace(".BO", "")
        ex = str(exchange or "").upper().strip()
        marks = ", ".join(["?"] * len(statuses))
        with self.lock:
            if ex:
                rows = self.conn.execute(
                    f"SELECT * FROM user_positions WHERE symbol = ? AND COALESCE(exchange, 'NSE') = ? AND status IN ({marks}) ORDER BY id DESC",
                    (sym, ex, *statuses),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    f"SELECT * FROM user_positions WHERE symbol = ? AND status IN ({marks}) ORDER BY id DESC",
                    (sym, *statuses),
                ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _broker_fernet():
        import base64
        import hashlib
        from cryptography.fernet import Fernet
        raw_key = (
            os.getenv("DHANVIX_CREDENTIAL_KEY")
            or os.getenv("DHANVIX_API_TOKEN")
            or os.getenv("DATABASE_URL")
            or "dhanvix-local-dev-key"
        )
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    @classmethod
    def _encrypt_val(cls, plain: str) -> str:
        txt = str(plain or "")
        if not txt:
            return ""
        return cls._broker_fernet().encrypt(txt.encode("utf-8")).decode("utf-8")

    @classmethod
    def _decrypt_val(cls, token_str: str) -> str:
        txt = str(token_str or "")
        if not txt:
            return ""
        try:
            return cls._broker_fernet().decrypt(txt.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""

    @staticmethod
    def mask_api_key(api_key: str) -> str:
        k = str(api_key or "").strip()
        if len(k) <= 6:
            return "****"
        return f"{k[:4]}****{k[-4:]}"

    def record_broker_audit(self, broker_name: str, event_type: str, status: str, detail: str = "") -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_audit_logs (broker_name, event_type, status, detail, created_ist, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(broker_name).upper(), str(event_type).upper(), str(status).upper(), str(detail)[:400], now_ist_str(), time.time()),
            )
            self.conn.commit()

    def get_broker_audit_logs(self, broker_name: str = "GROWW", limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, broker_name, event_type, status, detail, created_ist FROM broker_audit_logs WHERE broker_name = ? ORDER BY id DESC LIMIT ?",
                (str(broker_name).upper(), max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_broker_connection(
        self,
        broker_name: str,
        api_key: str,
        api_secret: str,
        access_token: str,
        status: str = "CONNECTED",
        subscription_type: str = "READ_ONLY",
        permissions: Optional[List[str]] = None,
        account_profile: Optional[Dict[str, Any]] = None,
        snapshot: Optional[Dict[str, Any]] = None,
        last_error: str = "",
    ) -> Dict[str, Any]:
        bname = str(broker_name).upper()
        now_s = now_ist_str()
        masked = self.mask_api_key(api_key)
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_connections (
                    broker_name, api_key_enc, api_secret_enc, access_token_enc, key_masked,
                    status, subscription_type, permissions_json, account_profile_json,
                    snapshot_json, last_error, last_sync_ist, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(broker_name) DO UPDATE SET
                    api_key_enc = excluded.api_key_enc,
                    api_secret_enc = excluded.api_secret_enc,
                    access_token_enc = excluded.access_token_enc,
                    key_masked = excluded.key_masked,
                    status = excluded.status,
                    subscription_type = excluded.subscription_type,
                    permissions_json = excluded.permissions_json,
                    account_profile_json = excluded.account_profile_json,
                    snapshot_json = excluded.snapshot_json,
                    last_error = excluded.last_error,
                    last_sync_ist = excluded.last_sync_ist,
                    updated_ist = excluded.updated_ist
                """,
                (
                    bname,
                    self._encrypt_val(api_key),
                    self._encrypt_val(api_secret),
                    self._encrypt_val(access_token),
                    masked,
                    status,
                    subscription_type,
                    json.dumps(permissions or ["READ_ONLY_HOLDINGS", "READ_ONLY_POSITIONS", "READ_ONLY_MARGIN"]),
                    json.dumps(account_profile or {}),
                    json.dumps(snapshot or {}),
                    str(last_error or "")[:300],
                    now_s if status == "CONNECTED" else "",
                    now_s,
                ),
            )
            self.conn.commit()
        return self.get_broker_connection(bname, include_secrets=False) or {}

    def get_broker_connection(self, broker_name: str = "GROWW", include_secrets: bool = False) -> Optional[Dict[str, Any]]:
        bname = str(broker_name).upper()
        with self.lock:
            row = self.conn.execute("SELECT * FROM broker_connections WHERE broker_name = ?", (bname,)).fetchone()
        if not row:
            return None
        d = dict(row)
        out: Dict[str, Any] = {
            "broker_name": d.get("broker_name"),
            "key_masked": d.get("key_masked") or "",
            "status": d.get("status") or "DISCONNECTED",
            "subscription_type": d.get("subscription_type") or "READ_ONLY",
            "permissions": json.loads(d.get("permissions_json") or "[]"),
            "account_profile": json.loads(d.get("account_profile_json") or "{}"),
            "snapshot": json.loads(d.get("snapshot_json") or "{}"),
            "last_error": d.get("last_error") or "",
            "last_sync_ist": d.get("last_sync_ist") or "",
            "updated_ist": d.get("updated_ist") or "",
        }
        if include_secrets:
            out["api_key"] = self._decrypt_val(d.get("api_key_enc") or "")
            out["api_secret"] = self._decrypt_val(d.get("api_secret_enc") or "")
            out["access_token"] = self._decrypt_val(d.get("access_token_enc") or "")
        return out

    def disconnect_broker(self, broker_name: str = "GROWW") -> None:
        bname = str(broker_name).upper()
        with self.lock:
            self.conn.execute("DELETE FROM broker_connections WHERE broker_name = ?", (bname,))
            self.conn.commit()

    def upsert_daily_ai_report(
        self,
        report_id: str,
        report_date: str,
        status: str,
        trigger_mode: str,
        paper_net_pnl_inr: float,
        rl_training_status: str,
        rl_training_steps: int,
        rl_experiences_used: int,
        model_version: str,
        model_improvement_status: str,
        patterns_count: int,
        strategies_evaluated: int,
        pdf_path: str,
        pdf_bytes: bytes,
        snapshot: Dict[str, Any],
        error_text: str = "",
    ) -> Dict[str, Any]:
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO daily_ai_reports (
                    report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                    rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                    model_improvement_status, patterns_count, strategies_evaluated,
                    pdf_path, pdf_bytes, snapshot_json, error_text, generated_ist, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    report_id = excluded.report_id,
                    status = excluded.status,
                    trigger_mode = excluded.trigger_mode,
                    paper_net_pnl_inr = excluded.paper_net_pnl_inr,
                    rl_training_status = excluded.rl_training_status,
                    rl_training_steps = excluded.rl_training_steps,
                    rl_experiences_used = excluded.rl_experiences_used,
                    model_version = excluded.model_version,
                    model_improvement_status = excluded.model_improvement_status,
                    patterns_count = excluded.patterns_count,
                    strategies_evaluated = excluded.strategies_evaluated,
                    pdf_path = excluded.pdf_path,
                    pdf_bytes = excluded.pdf_bytes,
                    snapshot_json = excluded.snapshot_json,
                    error_text = excluded.error_text,
                    generated_ist = excluded.generated_ist,
                    created_epoch = excluded.created_epoch
                """,
                (
                    str(report_id),
                    str(report_date),
                    str(status),
                    str(trigger_mode),
                    float(paper_net_pnl_inr or 0.0),
                    str(rl_training_status),
                    int(rl_training_steps or 0),
                    int(rl_experiences_used or 0),
                    str(model_version or ""),
                    str(model_improvement_status),
                    int(patterns_count or 0),
                    int(strategies_evaluated or 0),
                    str(pdf_path or ""),
                    bytes(pdf_bytes or b""),
                    json.dumps(snapshot or {}, default=str),
                    str(error_text or "")[:400],
                    now_s,
                    time.time(),
                ),
            )
            self.conn.commit()
        return self.get_daily_ai_report(report_date, include_pdf=False) or {}

    def get_daily_ai_report(self, report_date: str, include_pdf: bool = False) -> Optional[Dict[str, Any]]:
        cols = (
            "report_id, report_date, status, trigger_mode, paper_net_pnl_inr, "
            "rl_training_status, rl_training_steps, rl_experiences_used, model_version, "
            "model_improvement_status, patterns_count, strategies_evaluated, pdf_path, "
            "snapshot_json, error_text, generated_ist, created_epoch"
        )
        if include_pdf:
            cols += ", pdf_bytes"
        with self.lock:
            row = self.conn.execute(f"SELECT {cols} FROM daily_ai_reports WHERE report_date = ?", (str(report_date),)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["snapshot"] = json.loads(d.pop("snapshot_json", "{}") or "{}")
        return d

    def list_daily_ai_reports(self, limit: int = 60, date_filter: Optional[str] = None, search: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if date_filter:
            clauses.append("report_date = ?")
            params.append(str(date_filter).strip())
        if search:
            q = f"%{str(search).strip()}%"
            clauses.append("(report_date LIKE ? OR rl_training_status LIKE ? OR model_version LIKE ? OR model_improvement_status LIKE ?)")
            params.extend([q, q, q, q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 365)))
        with self.lock:
            rows = self.conn.execute(
                f"""
                SELECT report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                       rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                       model_improvement_status, patterns_count, strategies_evaluated, pdf_path,
                       error_text, generated_ist, created_epoch
                FROM daily_ai_reports {where}
                ORDER BY report_date DESC, created_epoch DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_ai_learning(self, item: Dict[str, Any]) -> Dict[str, Any]:
        lid = str(item.get("learning_id") or "").strip()
        if not lid:
            raise ValueError("learning_id is required")
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO ai_learnings (
                    learning_id, discovery_date, title, description, supporting_evidence,
                    proposed_improvement, status, related_module, implementation_date,
                    validation_status, performance_after, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(learning_id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    supporting_evidence = excluded.supporting_evidence,
                    proposed_improvement = excluded.proposed_improvement,
                    status = excluded.status,
                    related_module = excluded.related_module,
                    implementation_date = excluded.implementation_date,
                    validation_status = excluded.validation_status,
                    performance_after = excluded.performance_after,
                    updated_ist = excluded.updated_ist
                """,
                (
                    lid,
                    str(item.get("discovery_date") or datetime.datetime.now(IST).strftime("%Y-%m-%d")),
                    str(item.get("title") or ""),
                    str(item.get("description") or ""),
                    str(item.get("supporting_evidence") or ""),
                    str(item.get("proposed_improvement") or ""),
                    str(item.get("status") or "DISCOVERED").upper(),
                    str(item.get("related_module") or ""),
                    str(item.get("implementation_date") or ""),
                    str(item.get("validation_status") or "PENDING").upper(),
                    str(item.get("performance_after") or ""),
                    now_s,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM ai_learnings WHERE learning_id = ?", (lid,)).fetchone()
        return dict(row) if row else {}

    def list_ai_learnings(self, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if status:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings WHERE status = ? ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (str(status).upper(), max(1, min(int(limit), 500))),
                ).fetchall()
        else:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_user_position_fields(self, pos_id: int, updates: Dict[str, Any]) -> None:
        if not updates:
            return
        sets = ", ".join(f"{k} = ?" for k in updates.keys())
        vals = list(updates.values()) + [int(pos_id)]
        with self.lock:
            self.conn.execute(f"UPDATE user_positions SET {sets} WHERE id = ?", tuple(vals))
            self.conn.commit()

    def close_user_position_by_id(
        self,
        pos_id: int,
        exit_price: Optional[float] = None,
        exit_reason: str = "USER_CLOSED",
        realized_pnl_inr: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        now_s = now_ist_str()
        with self.lock:
            row = self.conn.execute("SELECT * FROM user_positions WHERE id = ?", (int(pos_id),)).fetchone()
            if not row:
                return None
            pos = dict(row)
            entry = float(pos.get("buy_price") or 0.0)
            qty = int(pos.get("qty") or 1)
            side = str(pos.get("side") or "BUY").upper()
            ex_px = float(exit_price if exit_price is not None else (pos.get("last_ltp") or entry))
            if realized_pnl_inr is None:
                pnl = (ex_px - entry) * qty if side in ("BUY", "LONG") else (entry - ex_px) * qty
            else:
                pnl = float(realized_pnl_inr)
            self.conn.execute(
                """
                UPDATE user_positions
                SET status = 'CLOSED', monitoring_state = 'POSITION_CLOSED',
                    exit_price = ?, exit_reason = ?, realized_pnl_inr = ?,
                    unrealized_pnl_inr = 0.0, closed_ist = ?, updated_ist = ?
                WHERE id = ?
                """,
                (round(ex_px, 2), str(exit_reason), round(pnl, 2), now_s, now_s, int(pos_id)),
            )
            self.conn.commit()
            updated = self.conn.execute("SELECT * FROM user_positions WHERE id = ?", (int(pos_id),)).fetchone()
        return dict(updated) if updated else None

    @staticmethod
    def _hash_secret(secret: str) -> str:
        import hashlib
        import secrets
        salt = secrets.token_hex(16)
        dk = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt.encode("utf-8"), 120000).hex()
        return f"pbkdf2_sha256${salt}${dk}"

    @staticmethod
    def _verify_secret(secret: str, stored_hash: str) -> bool:
        import hashlib
        import hmac
        try:
            algo, salt, expected = str(stored_hash or "").split("$", 2)
            if algo != "pbkdf2_sha256":
                return False
            dk = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt.encode("utf-8"), 120000).hex()
            return hmac.compare_digest(dk, expected)
        except Exception:
            return False

    def has_registered_user(self) -> bool:
        with self.lock:
            row = self.conn.execute("SELECT id FROM auth_users LIMIT 1").fetchone()
        return bool(row)

    def get_primary_auth_user(self) -> Optional[Dict[str, Any]]:
        with self.lock:
            row = self.conn.execute("SELECT id, email, created_ist, last_login_ist FROM auth_users ORDER BY id ASC LIMIT 1").fetchone()
        return dict(row) if row else None

    def create_auth_user(self, email: str, password: str, pin: str) -> Dict[str, Any]:
        import re as _re
        clean_email = str(email or "").strip().lower()
        if not _re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", clean_email):
            raise ValueError("Please enter a valid email address.")
        if len(str(password or "")) < 6:
            raise ValueError("Password must be at least 6 characters.")
        clean_pin = str(pin or "").strip()
        if not _re.match(r"^\d{4}$", clean_pin):
            raise ValueError("PIN must be exactly 4 digits.")
        now_s = now_ist_str()
        pw_hash = self._hash_secret(password)
        pin_hash = self._hash_secret(clean_pin)
        with self.lock:
            existing = self.conn.execute("SELECT id FROM auth_users LIMIT 1").fetchone()
            if existing:
                raise ValueError("Account already registered. Please log in with your 4-digit PIN.")
            self.conn.execute(
                """
                INSERT INTO auth_users (email, password_hash, pin_hash, created_ist, last_login_ist)
                VALUES (?, ?, ?, ?, ?)
                """,
                (clean_email, pw_hash, pin_hash, now_s, now_s),
            )
            self.conn.commit()
            row = self.conn.execute(
                "SELECT id, email, created_ist, last_login_ist FROM auth_users WHERE email = ?",
                (clean_email,),
            ).fetchone()
        return dict(row)

    def verify_user_password(self, email: str, password: str) -> Optional[Dict[str, Any]]:
        clean_email = str(email or "").strip().lower()
        with self.lock:
            row = self.conn.execute("SELECT * FROM auth_users WHERE email = ?", (clean_email,)).fetchone()
            if not row:
                return None
            user = dict(row)
            if not self._verify_secret(str(password or ""), user.get("password_hash", "")):
                return None
            now_s = now_ist_str()
            self.conn.execute("UPDATE auth_users SET last_login_ist = ? WHERE id = ?", (now_s, int(user["id"])))
            self.conn.commit()
        return {"id": user["id"], "email": user["email"], "created_ist": user["created_ist"], "last_login_ist": now_s}

    def verify_user_pin(self, pin: str, email: Optional[str] = None) -> Optional[Dict[str, Any]]:
        import re as _re
        clean_pin = str(pin or "").strip()
        if not _re.match(r"^\d{4}$", clean_pin):
            return None
        with self.lock:
            if email:
                row = self.conn.execute("SELECT * FROM auth_users WHERE email = ?", (str(email).strip().lower(),)).fetchone()
            else:
                row = self.conn.execute("SELECT * FROM auth_users ORDER BY id ASC LIMIT 1").fetchone()
            if not row:
                return None
            user = dict(row)
            if not self._verify_secret(clean_pin, user.get("pin_hash", "")):
                return None
            now_s = now_ist_str()
            self.conn.execute("UPDATE auth_users SET last_login_ist = ? WHERE id = ?", (now_s, int(user["id"])))
            self.conn.commit()
        return {"id": user["id"], "email": user["email"], "created_ist": user["created_ist"], "last_login_ist": now_s}

    def create_auth_session(self, user_id: int, email: str, ttl_seconds: int = 7 * 86400) -> str:
        import secrets
        token = secrets.token_urlsafe(32)
        now_s = now_ist_str()
        exp = time.time() + max(300, int(ttl_seconds))
        with self.lock:
            self.conn.execute("DELETE FROM auth_sessions WHERE expires_epoch < ?", (time.time(),))
            self.conn.execute(
                """
                INSERT INTO auth_sessions (token, user_id, email, created_ist, expires_epoch)
                VALUES (?, ?, ?, ?, ?)
                """,
                (token, int(user_id), str(email), now_s, exp),
            )
            self.conn.commit()
        return token

    def get_auth_session(self, token: str) -> Optional[Dict[str, Any]]:
        tok = str(token or "").strip()
        if not tok:
            return None
        with self.lock:
            row = self.conn.execute("SELECT * FROM auth_sessions WHERE token = ?", (tok,)).fetchone()
            if not row:
                return None
            sess = dict(row)
            if float(sess.get("expires_epoch") or 0.0) < time.time():
                self.conn.execute("DELETE FROM auth_sessions WHERE token = ?", (tok,))
                self.conn.commit()
                return None
        return sess

    def delete_auth_session(self, token: str) -> None:
        tok = str(token or "").strip()
        if not tok:
            return
        with self.lock:
            self.conn.execute("DELETE FROM auth_sessions WHERE token = ?", (tok,))
            self.conn.commit()

    def _trusted_device_hmac_key(self, password_hash: str) -> bytes:
        import hashlib
        base = (
            os.getenv("DHANVIX_CREDENTIAL_KEY")
            or os.getenv("DHANVIX_API_TOKEN")
            or "dhanvix-trusted-device-salt-v1"
        )
        return hashlib.sha256(f"{base}:{password_hash}".encode("utf-8")).digest()

    def issue_trusted_device_token(self, user_id: int, ttl_seconds: int = 90 * 86400) -> str:
        import hmac
        import hashlib
        with self.lock:
            row = self.conn.execute(
                "SELECT id, email, password_hash FROM auth_users WHERE id = ?",
                (int(user_id),),
            ).fetchone()
        if not row:
            return ""
        user = dict(row)
        exp = int(time.time()) + max(3600, int(ttl_seconds))
        payload = f"{int(user['id'])}.{exp}"
        sig = hmac.new(
            self._trusted_device_hmac_key(str(user.get("password_hash") or "")),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"{payload}.{sig}"

    def verify_trusted_device_token(self, token: str) -> Optional[Dict[str, Any]]:
        import hmac
        import hashlib
        raw = str(token or "").strip()
        parts = raw.split(".")
        if len(parts) != 3:
            return None
        try:
            uid = int(parts[0])
            exp = int(parts[1])
            sig = parts[2]
        except Exception:
            return None
        if exp < int(time.time()):
            return None
        with self.lock:
            row = self.conn.execute(
                "SELECT id, email, password_hash FROM auth_users WHERE id = ?",
                (uid,),
            ).fetchone()
        if not row:
            return None
        user = dict(row)
        expected = hmac.new(
            self._trusted_device_hmac_key(str(user.get("password_hash") or "")),
            f"{uid}.{exp}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        return {"id": int(user["id"]), "email": str(user["email"])}

    def _broker_pin_hmac_key(self, pin_hash: str) -> bytes:
        import hashlib
        base = (
            os.getenv("DHANVIX_CREDENTIAL_KEY")
            or os.getenv("DHANVIX_API_TOKEN")
            or "dhanvix-broker-pin-salt-v1"
        )
        return hashlib.sha256(f"broker-pin:{base}:{pin_hash}".encode("utf-8")).digest()

    def issue_broker_pin_token(self, user_id: int, ttl_seconds: int = 900) -> str:
        import hmac
        import hashlib
        with self.lock:
            row = self.conn.execute(
                "SELECT id, email, pin_hash FROM auth_users WHERE id = ?",
                (int(user_id),),
            ).fetchone()
        if not row:
            return ""
        user = dict(row)
        exp = int(time.time()) + max(60, int(ttl_seconds))
        payload = f"brk.{int(user['id'])}.{exp}"
        sig = hmac.new(
            self._broker_pin_hmac_key(str(user.get("pin_hash") or "")),
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"{payload}.{sig}"

    def verify_broker_pin_token(self, token: str) -> Optional[Dict[str, Any]]:
        import hmac
        import hashlib
        raw = str(token or "").strip()
        parts = raw.split(".")
        if len(parts) != 4 or parts[0] != "brk":
            return None
        try:
            uid = int(parts[1])
            exp = int(parts[2])
            sig = parts[3]
        except Exception:
            return None
        if exp < int(time.time()):
            return None
        with self.lock:
            row = self.conn.execute(
                "SELECT id, email, pin_hash FROM auth_users WHERE id = ?",
                (uid,),
            ).fetchone()
        if not row:
            return None
        user = dict(row)
        expected = hmac.new(
            self._broker_pin_hmac_key(str(user.get("pin_hash") or "")),
            f"brk.{uid}.{exp}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        return {"id": int(user["id"]), "email": str(user["email"])}

    def record_ema_crossover_event(self, ev: Dict[str, Any]) -> bool:
        """Persist confirmed EMA 20/200 crossover event. Returns True if newly inserted, False if duplicate."""
        eid = str(ev.get("event_id") or "").strip()
        if not eid:
            return False
        with self.lock:
            exists = self.conn.execute("SELECT id FROM ema_crossover_events WHERE event_id = ?", (eid,)).fetchone()
            if exists:
                return False
            self.conn.execute(
                """
                INSERT INTO ema_crossover_events (
                    event_id, symbol, stock_name, timeframe, event_type, trend,
                    price, ema_20, ema_200, volume_confirmed, rsi_14, vwap_position,
                    market_trend, confirmation_strength, freshness, candle_ts, detected_ist, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    eid,
                    str(ev.get("symbol") or "").upper(),
                    str(ev.get("stock_name") or ev.get("symbol") or ""),
                    str(ev.get("timeframe") or "15m"),
                    str(ev.get("event_type") or ""),
                    str(ev.get("trend") or ""),
                    float(ev.get("price") or 0.0),
                    float(ev.get("ema_20") or 0.0),
                    float(ev.get("ema_200") or 0.0),
                    1 if ev.get("volume_confirmed") else 0,
                    float(ev.get("rsi_14") or 50.0),
                    str(ev.get("vwap_position") or "NEUTRAL"),
                    str(ev.get("market_trend") or "NEUTRAL"),
                    str(ev.get("confirmation_strength") or "MODERATE"),
                    str(ev.get("freshness") or "CONFIRMED"),
                    str(ev.get("candle_ts") or ""),
                    str(ev.get("detected_ist") or now_ist_str()),
                    time.time(),
                ),
            )
            self.conn.commit()
        return True

    def get_ema_crossover_events(
        self,
        limit: int = 100,
        event_type: Optional[str] = None,
        timeframe: Optional[str] = None,
        symbol: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if event_type:
            clauses.append("event_type = ?")
            params.append(str(event_type).upper())
        if timeframe:
            clauses.append("timeframe = ?")
            params.append(str(timeframe).lower())
        if symbol:
            clauses.append("symbol LIKE ?")
            params.append(f"%{str(symbol).strip().upper()}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 500)))
        with self.lock:
            rows = self.conn.execute(
                f"SELECT * FROM ema_crossover_events {where} ORDER BY created_epoch DESC, id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _broker_fernet():
        import base64
        import hashlib
        from cryptography.fernet import Fernet
        raw_key = (
            os.getenv("DHANVIX_CREDENTIAL_KEY")
            or os.getenv("DHANVIX_API_TOKEN")
            or os.getenv("DATABASE_URL")
            or "dhanvix-local-dev-key"
        )
        digest = hashlib.sha256(raw_key.encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    @classmethod
    def _encrypt_val(cls, plain: str) -> str:
        txt = str(plain or "")
        if not txt:
            return ""
        return cls._broker_fernet().encrypt(txt.encode("utf-8")).decode("utf-8")

    @classmethod
    def _decrypt_val(cls, token_str: str) -> str:
        txt = str(token_str or "")
        if not txt:
            return ""
        try:
            return cls._broker_fernet().decrypt(txt.encode("utf-8")).decode("utf-8")
        except Exception:
            return ""

    @staticmethod
    def mask_api_key(api_key: str) -> str:
        k = str(api_key or "").strip()
        if len(k) <= 6:
            return "****"
        return f"{k[:4]}****{k[-4:]}"

    def record_broker_audit(self, broker_name: str, event_type: str, status: str, detail: str = "") -> None:
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_audit_logs (broker_name, event_type, status, detail, created_ist, created_epoch)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (str(broker_name).upper(), str(event_type).upper(), str(status).upper(), str(detail)[:400], now_ist_str(), time.time()),
            )
            self.conn.commit()

    def get_broker_audit_logs(self, broker_name: str = "GROWW", limit: int = 30) -> List[Dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, broker_name, event_type, status, detail, created_ist FROM broker_audit_logs WHERE broker_name = ? ORDER BY id DESC LIMIT ?",
                (str(broker_name).upper(), max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in rows]

    def save_broker_connection(
        self,
        broker_name: str,
        api_key: str,
        api_secret: str,
        access_token: str,
        status: str = "CONNECTED",
        subscription_type: str = "READ_ONLY",
        permissions: Optional[List[str]] = None,
        account_profile: Optional[Dict[str, Any]] = None,
        snapshot: Optional[Dict[str, Any]] = None,
        last_error: str = "",
    ) -> Dict[str, Any]:
        bname = str(broker_name).upper()
        now_s = now_ist_str()
        masked = self.mask_api_key(api_key)
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO broker_connections (
                    broker_name, api_key_enc, api_secret_enc, access_token_enc, key_masked,
                    status, subscription_type, permissions_json, account_profile_json,
                    snapshot_json, last_error, last_sync_ist, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(broker_name) DO UPDATE SET
                    api_key_enc = excluded.api_key_enc,
                    api_secret_enc = excluded.api_secret_enc,
                    access_token_enc = excluded.access_token_enc,
                    key_masked = excluded.key_masked,
                    status = excluded.status,
                    subscription_type = excluded.subscription_type,
                    permissions_json = excluded.permissions_json,
                    account_profile_json = excluded.account_profile_json,
                    snapshot_json = excluded.snapshot_json,
                    last_error = excluded.last_error,
                    last_sync_ist = excluded.last_sync_ist,
                    updated_ist = excluded.updated_ist
                """,
                (
                    bname,
                    self._encrypt_val(api_key),
                    self._encrypt_val(api_secret),
                    self._encrypt_val(access_token),
                    masked,
                    status,
                    subscription_type,
                    json.dumps(permissions or ["READ_ONLY_HOLDINGS", "READ_ONLY_POSITIONS", "READ_ONLY_MARGIN"]),
                    json.dumps(account_profile or {}),
                    json.dumps(snapshot or {}),
                    str(last_error or "")[:300],
                    now_s if status == "CONNECTED" else "",
                    now_s,
                ),
            )
            self.conn.commit()
        return self.get_broker_connection(bname, include_secrets=False) or {}

    def get_broker_connection(self, broker_name: str = "GROWW", include_secrets: bool = False) -> Optional[Dict[str, Any]]:
        bname = str(broker_name).upper()
        with self.lock:
            row = self.conn.execute("SELECT * FROM broker_connections WHERE broker_name = ?", (bname,)).fetchone()
        if not row:
            return None
        d = dict(row)
        out: Dict[str, Any] = {
            "broker_name": d.get("broker_name"),
            "key_masked": d.get("key_masked") or "",
            "status": d.get("status") or "DISCONNECTED",
            "subscription_type": d.get("subscription_type") or "READ_ONLY",
            "permissions": json.loads(d.get("permissions_json") or "[]"),
            "account_profile": json.loads(d.get("account_profile_json") or "{}"),
            "snapshot": json.loads(d.get("snapshot_json") or "{}"),
            "last_error": d.get("last_error") or "",
            "last_sync_ist": d.get("last_sync_ist") or "",
            "updated_ist": d.get("updated_ist") or "",
        }
        if include_secrets:
            out["api_key"] = self._decrypt_val(d.get("api_key_enc") or "")
            out["api_secret"] = self._decrypt_val(d.get("api_secret_enc") or "")
            out["access_token"] = self._decrypt_val(d.get("access_token_enc") or "")
        return out

    def disconnect_broker(self, broker_name: str = "GROWW") -> None:
        bname = str(broker_name).upper()
        with self.lock:
            self.conn.execute("DELETE FROM broker_connections WHERE broker_name = ?", (bname,))
            self.conn.commit()

    def upsert_daily_ai_report(
        self,
        report_id: str,
        report_date: str,
        status: str,
        trigger_mode: str,
        paper_net_pnl_inr: float,
        rl_training_status: str,
        rl_training_steps: int,
        rl_experiences_used: int,
        model_version: str,
        model_improvement_status: str,
        patterns_count: int,
        strategies_evaluated: int,
        pdf_path: str,
        pdf_bytes: bytes,
        snapshot: Dict[str, Any],
        error_text: str = "",
    ) -> Dict[str, Any]:
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO daily_ai_reports (
                    report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                    rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                    model_improvement_status, patterns_count, strategies_evaluated,
                    pdf_path, pdf_bytes, snapshot_json, error_text, generated_ist, created_epoch
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    report_id = excluded.report_id,
                    status = excluded.status,
                    trigger_mode = excluded.trigger_mode,
                    paper_net_pnl_inr = excluded.paper_net_pnl_inr,
                    rl_training_status = excluded.rl_training_status,
                    rl_training_steps = excluded.rl_training_steps,
                    rl_experiences_used = excluded.rl_experiences_used,
                    model_version = excluded.model_version,
                    model_improvement_status = excluded.model_improvement_status,
                    patterns_count = excluded.patterns_count,
                    strategies_evaluated = excluded.strategies_evaluated,
                    pdf_path = excluded.pdf_path,
                    pdf_bytes = excluded.pdf_bytes,
                    snapshot_json = excluded.snapshot_json,
                    error_text = excluded.error_text,
                    generated_ist = excluded.generated_ist,
                    created_epoch = excluded.created_epoch
                """,
                (
                    str(report_id),
                    str(report_date),
                    str(status),
                    str(trigger_mode),
                    float(paper_net_pnl_inr or 0.0),
                    str(rl_training_status),
                    int(rl_training_steps or 0),
                    int(rl_experiences_used or 0),
                    str(model_version or ""),
                    str(model_improvement_status),
                    int(patterns_count or 0),
                    int(strategies_evaluated or 0),
                    str(pdf_path or ""),
                    bytes(pdf_bytes or b""),
                    json.dumps(snapshot or {}, default=str),
                    str(error_text or "")[:400],
                    now_s,
                    time.time(),
                ),
            )
            self.conn.commit()
        return self.get_daily_ai_report(report_date, include_pdf=False) or {}

    def get_daily_ai_report(self, report_date: str, include_pdf: bool = False) -> Optional[Dict[str, Any]]:
        cols = (
            "report_id, report_date, status, trigger_mode, paper_net_pnl_inr, "
            "rl_training_status, rl_training_steps, rl_experiences_used, model_version, "
            "model_improvement_status, patterns_count, strategies_evaluated, pdf_path, "
            "snapshot_json, error_text, generated_ist, created_epoch"
        )
        if include_pdf:
            cols += ", pdf_bytes"
        with self.lock:
            row = self.conn.execute(f"SELECT {cols} FROM daily_ai_reports WHERE report_date = ?", (str(report_date),)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["snapshot"] = json.loads(d.pop("snapshot_json", "{}") or "{}")
        return d

    def list_daily_ai_reports(self, limit: int = 60, date_filter: Optional[str] = None, search: Optional[str] = None) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if date_filter:
            clauses.append("report_date = ?")
            params.append(str(date_filter).strip())
        if search:
            q = f"%{str(search).strip()}%"
            clauses.append("(report_date LIKE ? OR rl_training_status LIKE ? OR model_version LIKE ? OR model_improvement_status LIKE ?)")
            params.extend([q, q, q, q])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(int(limit), 365)))
        with self.lock:
            rows = self.conn.execute(
                f"""
                SELECT report_id, report_date, status, trigger_mode, paper_net_pnl_inr,
                       rl_training_status, rl_training_steps, rl_experiences_used, model_version,
                       model_improvement_status, patterns_count, strategies_evaluated, pdf_path,
                       error_text, generated_ist, created_epoch
                FROM daily_ai_reports {where}
                ORDER BY report_date DESC, created_epoch DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def upsert_ai_learning(self, item: Dict[str, Any]) -> Dict[str, Any]:
        lid = str(item.get("learning_id") or "").strip()
        if not lid:
            raise ValueError("learning_id is required")
        now_s = now_ist_str()
        with self.lock:
            self.conn.execute(
                """
                INSERT INTO ai_learnings (
                    learning_id, discovery_date, title, description, supporting_evidence,
                    proposed_improvement, status, related_module, implementation_date,
                    validation_status, performance_after, updated_ist
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(learning_id) DO UPDATE SET
                    title = excluded.title,
                    description = excluded.description,
                    supporting_evidence = excluded.supporting_evidence,
                    proposed_improvement = excluded.proposed_improvement,
                    status = excluded.status,
                    related_module = excluded.related_module,
                    implementation_date = excluded.implementation_date,
                    validation_status = excluded.validation_status,
                    performance_after = excluded.performance_after,
                    updated_ist = excluded.updated_ist
                """,
                (
                    lid,
                    str(item.get("discovery_date") or datetime.datetime.now(IST).strftime("%Y-%m-%d")),
                    str(item.get("title") or ""),
                    str(item.get("description") or ""),
                    str(item.get("supporting_evidence") or ""),
                    str(item.get("proposed_improvement") or ""),
                    str(item.get("status") or "DISCOVERED").upper(),
                    str(item.get("related_module") or ""),
                    str(item.get("implementation_date") or ""),
                    str(item.get("validation_status") or "PENDING").upper(),
                    str(item.get("performance_after") or ""),
                    now_s,
                ),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM ai_learnings WHERE learning_id = ?", (lid,)).fetchone()
        return dict(row) if row else {}

    def list_ai_learnings(self, status: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if status:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings WHERE status = ? ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (str(status).upper(), max(1, min(int(limit), 500))),
                ).fetchall()
        else:
            with self.lock:
                rows = self.conn.execute(
                    "SELECT * FROM ai_learnings ORDER BY discovery_date DESC, updated_ist DESC LIMIT ?",
                    (max(1, min(int(limit), 500)),),
                ).fetchall()
        return [dict(r) for r in rows]
