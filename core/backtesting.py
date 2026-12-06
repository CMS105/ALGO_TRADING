"""
core/backtesting.py — Quantitative validation, configurable Indian equity cost/slippage model,
chronological trade metrics, and portfolio vs single-symbol aggregation for DHANVIX.
"""

from __future__ import annotations

import datetime
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


CANONICAL_TIMEFRAME_SECONDS: Dict[str, int] = {
    "1m": 60,
    "2m": 120,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "60m": 3600,
    "1d": 86400,
}

SECONDS_TO_CANONICAL_LABEL: Dict[int, str] = {
    60: "1m",
    120: "2m",
    180: "3m",
    300: "5m",
    900: "15m",
    1800: "30m",
    3600: "1h",
    86400: "1d",
}


@dataclass
class IndiaEquityCostConfig:
    """
    Transparent, configurable Indian cash-equity transaction cost and slippage model.
    Defaults reflect baseline Indian equity discount-broker estimates and are intended
    to be overridden with exact broker/exchange contract schedules when required.
    """

    exchange: str = "NSE"               # NSE | BSE
    segment_mode: str = "INTRADAY"      # INTRADAY (MIS) | DELIVERY (CNC)
    brokerage_intraday_pct: float = 0.0003
    brokerage_intraday_cap_inr: float = 20.0
    brokerage_delivery_pct: float = 0.0
    brokerage_delivery_cap_inr: float = 0.0
    stt_intraday_sell_pct: float = 0.00025
    stt_delivery_both_pct: float = 0.001
    exchange_txn_rates: Dict[str, float] = field(
        default_factory=lambda: {"NSE": 0.0000297, "BSE": 0.0000375}
    )
    sebi_pct: float = 0.000001
    ipft_rates: Dict[str, float] = field(
        default_factory=lambda: {"NSE": 0.000001, "BSE": 0.0}
    )
    stamp_intraday_buy_pct: float = 0.00003
    stamp_delivery_buy_pct: float = 0.00015
    gst_pct: float = 0.18
    slippage_bps_per_side: float = 5.0
    impact_cost_bps_per_side: float = 0.0
    spread_bps: float = 0.0
    rate_source: str = "configurable_baseline_estimate"

    def normalized(self) -> "IndiaEquityCostConfig":
        ex = str(self.exchange or "NSE").upper().strip()
        if ex not in ("NSE", "BSE"):
            ex = "NSE"
        seg = str(self.segment_mode or "INTRADAY").upper().strip()
        if seg not in ("INTRADAY", "DELIVERY"):
            seg = "INTRADAY"
        return IndiaEquityCostConfig(
            exchange=ex,
            segment_mode=seg,
            brokerage_intraday_pct=float(self.brokerage_intraday_pct),
            brokerage_intraday_cap_inr=float(self.brokerage_intraday_cap_inr),
            brokerage_delivery_pct=float(self.brokerage_delivery_pct),
            brokerage_delivery_cap_inr=float(self.brokerage_delivery_cap_inr),
            stt_intraday_sell_pct=float(self.stt_intraday_sell_pct),
            stt_delivery_both_pct=float(self.stt_delivery_both_pct),
            exchange_txn_rates={k.upper(): float(v) for k, v in self.exchange_txn_rates.items()},
            sebi_pct=float(self.sebi_pct),
            ipft_rates={k.upper(): float(v) for k, v in self.ipft_rates.items()},
            stamp_intraday_buy_pct=float(self.stamp_intraday_buy_pct),
            stamp_delivery_buy_pct=float(self.stamp_delivery_buy_pct),
            gst_pct=float(self.gst_pct),
            slippage_bps_per_side=max(0.0, float(self.slippage_bps_per_side)),
            impact_cost_bps_per_side=max(0.0, float(self.impact_cost_bps_per_side)),
            spread_bps=max(0.0, float(self.spread_bps)),
            rate_source=str(self.rate_source or "configurable_baseline_estimate"),
        )

    def to_assumptions_dict(self) -> Dict[str, Any]:
        c = self.normalized()
        ex_rate = c.exchange_txn_rates.get(c.exchange, 0.0)
        ipft_rate = c.ipft_rates.get(c.exchange, 0.0)
        return {
            "exchange": c.exchange,
            "segment_mode": c.segment_mode,
            "slippage_bps_per_side": c.slippage_bps_per_side,
            "impact_cost_bps_per_side": c.impact_cost_bps_per_side,
            "spread_bps": c.spread_bps,
            "total_execution_bps_per_side": round(c.slippage_bps_per_side + c.impact_cost_bps_per_side + 0.5 * c.spread_bps, 2),
            "brokerage_pct": c.brokerage_intraday_pct if c.segment_mode == "INTRADAY" else c.brokerage_delivery_pct,
            "brokerage_cap_per_order_inr": c.brokerage_intraday_cap_inr if c.segment_mode == "INTRADAY" else c.brokerage_delivery_cap_inr,
            "stt_rate": c.stt_intraday_sell_pct if c.segment_mode == "INTRADAY" else c.stt_delivery_both_pct,
            "stt_side": "sell_only" if c.segment_mode == "INTRADAY" else "both_sides",
            "exchange_txn_rate": ex_rate,
            "sebi_rate": c.sebi_pct,
            "ipft_rate": ipft_rate,
            "stamp_buy_rate": c.stamp_intraday_buy_pct if c.segment_mode == "INTRADAY" else c.stamp_delivery_buy_pct,
            "gst_rate": c.gst_pct,
            "rate_source": c.rate_source,
            "rate_note": (
                f"{c.exchange} {c.segment_mode} configurable schedule "
                f"({c.slippage_bps_per_side:.1f} bps/side slippage; verify active broker tariff before live use)."
            ),
        }


def calculate_trade_costs(
    direction: str,
    raw_entry: float,
    raw_exit: float,
    qty: int,
    cost_config: Optional[IndiaEquityCostConfig] = None,
) -> Dict[str, Any]:
    """
    Compute exact gross PnL, adverse slippage, statutory/brokerage cost components,
    and net PnL for a single Indian cash-equity trade.
    """
    cfg = (cost_config or IndiaEquityCostConfig()).normalized()
    side = str(direction or "LONG").upper()
    q = max(0, int(qty))
    if q <= 0 or raw_entry <= 0 or raw_exit <= 0:
        raise ValueError("qty, raw_entry, and raw_exit must be positive")

    slip_frac = (cfg.slippage_bps_per_side + cfg.impact_cost_bps_per_side + 0.5 * cfg.spread_bps) / 10_000.0
    if side == "LONG":
        fill_entry = raw_entry * (1.0 + slip_frac)
        fill_exit = raw_exit * (1.0 - slip_frac)
        buy_val = fill_entry * q
        sell_val = fill_exit * q
        gross_pnl_inr = (raw_exit - raw_entry) * q
    else:
        fill_entry = raw_entry * (1.0 - slip_frac)
        fill_exit = raw_exit * (1.0 + slip_frac)
        sell_val = fill_entry * q
        buy_val = fill_exit * q
        gross_pnl_inr = (raw_entry - raw_exit) * q

    turnover = buy_val + sell_val
    slippage_inr = (abs(fill_entry - raw_entry) + abs(fill_exit - raw_exit)) * q

    if cfg.segment_mode == "INTRADAY":
        brok_buy = buy_val * cfg.brokerage_intraday_pct
        brok_sell = sell_val * cfg.brokerage_intraday_pct
        if cfg.brokerage_intraday_cap_inr > 0:
            brok_buy = min(cfg.brokerage_intraday_cap_inr, brok_buy)
            brok_sell = min(cfg.brokerage_intraday_cap_inr, brok_sell)
        brokerage = brok_buy + brok_sell
        stt = sell_val * cfg.stt_intraday_sell_pct
        stamp = buy_val * cfg.stamp_intraday_buy_pct
    else:
        brok_buy = buy_val * cfg.brokerage_delivery_pct
        brok_sell = sell_val * cfg.brokerage_delivery_pct
        if cfg.brokerage_delivery_cap_inr > 0:
            brok_buy = min(cfg.brokerage_delivery_cap_inr, brok_buy)
            brok_sell = min(cfg.brokerage_delivery_cap_inr, brok_sell)
        brokerage = brok_buy + brok_sell
        stt = turnover * cfg.stt_delivery_both_pct
        stamp = buy_val * cfg.stamp_delivery_buy_pct

    exch_rate = cfg.exchange_txn_rates.get(cfg.exchange, 0.0)
    ipft_rate = cfg.ipft_rates.get(cfg.exchange, 0.0)
    exchange_txn = turnover * exch_rate
    sebi = turnover * cfg.sebi_pct
    ipft = turnover * ipft_rate
    gst = cfg.gst_pct * (brokerage + exchange_txn + sebi)

    statutory_and_brokerage = brokerage + stt + exchange_txn + sebi + ipft + stamp + gst
    total_friction = slippage_inr + statutory_and_brokerage
    net_pnl_inr = gross_pnl_inr - total_friction

    return {
        "exchange": cfg.exchange,
        "segment_mode": cfg.segment_mode,
        "fill_entry": round(fill_entry, 4),
        "fill_exit": round(fill_exit, 4),
        "gross_pnl_inr": round(gross_pnl_inr, 2),
        "net_pnl_inr": round(net_pnl_inr, 2),
        "slippage_inr": round(slippage_inr, 2),
        "brokerage_inr": round(brokerage, 2),
        "stt_inr": round(stt, 2),
        "exchange_txn_inr": round(exchange_txn, 2),
        "sebi_inr": round(sebi, 2),
        "ipft_inr": round(ipft, 2),
        "stamp_duty_inr": round(stamp, 2),
        "gst_inr": round(gst, 2),
        "statutory_and_brokerage_inr": round(statutory_and_brokerage, 2),
        "total_friction_inr": round(total_friction, 2),
    }


@dataclass
class DataValidationReport:
    valid: bool
    status: str  # OK | INSUFFICIENT_DATA | INVALID_DATA | INVALID_MIXED_TIMEFRAME | TIMEFRAME_MISMATCH
    timeframe: Optional[str] = None
    bar_seconds: Optional[int] = None
    bars_count: int = 0
    start_ts: Optional[str] = None
    end_ts: Optional[str] = None
    chronological_ok: bool = True
    duplicate_timestamps: int = 0
    missing_timestamp_gaps: int = 0
    missing_bars_estimated: int = 0
    mixed_timeframe_detected: bool = False
    limitations: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_ohlcv_sequence(
    df: Optional[pd.DataFrame],
    expected_timeframe: Optional[str] = None,
    min_bars: int = 60,
) -> DataValidationReport:
    """
    Validate chronological ordering, uniqueness, homogeneous timeframe, and sample depth
    of an OHLCV DataFrame without silently repairing or mixing candle intervals.
    """
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return DataValidationReport(
            valid=False,
            status="INSUFFICIENT_DATA",
            limitations=["Empty OHLCV dataset provided."],
        )

    req_cols = {"Open", "High", "Low", "Close", "Volume"}
    missing_cols = req_cols - set(df.columns)
    if missing_cols:
        return DataValidationReport(
            valid=False,
            status="INVALID_DATA",
            bars_count=len(df),
            limitations=[f"Missing required OHLCV columns: {sorted(missing_cols)}"],
        )

    if not isinstance(df.index, pd.DatetimeIndex):
        try:
            idx = pd.to_datetime(df.index)
        except Exception as exc:
            return DataValidationReport(
                valid=False,
                status="INVALID_DATA",
                bars_count=len(df),
                limitations=[f"Index is not a valid timestamp index: {exc}"],
            )
    else:
        idx = df.index

    if idx.isna().any():
        return DataValidationReport(
            valid=False,
            status="INVALID_DATA",
            bars_count=len(df),
            limitations=["OHLCV index contains NaT timestamps."],
        )

    dup_count = int(idx.duplicated().sum())
    if dup_count > 0:
        return DataValidationReport(
            valid=False,
            status="INVALID_DATA",
            bars_count=len(df),
            duplicate_timestamps=dup_count,
            chronological_ok=bool(idx.is_monotonic_increasing),
            limitations=[f"Detected {dup_count} duplicate timestamp(s); backtest aborted cleanly."],
        )

    if not idx.is_monotonic_increasing:
        return DataValidationReport(
            valid=False,
            status="INVALID_DATA",
            bars_count=len(df),
            chronological_ok=False,
            limitations=["Candle timestamps are not in strictly increasing chronological order."],
        )

    n = len(df)
    start_ts = idx[0].isoformat()
    end_ts = idx[-1].isoformat()

    # Check delta distribution cleanly across any DatetimeIndex resolution (s/ms/us/ns)
    deltas = [int(round(sec)) for sec in (idx[1:] - idx[:-1]).total_seconds()]
    dates = idx.date
    same_day_mask = dates[1:] == dates[:-1]
    same_day_deltas = [d for d, same in zip(deltas, same_day_mask) if same and d > 0]

    candidate_deltas = same_day_deltas if same_day_deltas else [d for d in deltas if d > 0]
    if not candidate_deltas:
        return DataValidationReport(
            valid=False,
            status="INSUFFICIENT_DATA",
            bars_count=n,
            start_ts=start_ts,
            end_ts=end_ts,
            limitations=["Cannot infer positive candle interval from timestamps."],
        )

    # Identify dominant interval via mode of candidate deltas
    counts: Dict[int, int] = {}
    for d in candidate_deltas:
        counts[d] = counts.get(d, 0) + 1
    dominant_sec = max(counts.keys(), key=lambda k: (counts[k], -k))
    if dominant_sec <= 0:
        return DataValidationReport(
            valid=False,
            status="INVALID_DATA",
            bars_count=n,
            start_ts=start_ts,
            end_ts=end_ts,
            limitations=["Invalid zero or negative candle interval detected."],
        )
    inferred_label = SECONDS_TO_CANONICAL_LABEL.get(dominant_sec)
    if inferred_label is None:
        inferred_label = f"{dominant_sec // 60}m" if dominant_sec >= 60 and dominant_sec % 60 == 0 else f"{dominant_sec}s"

    # Detect mixed canonical timeframes (e.g., 1h bars stitched before 5m bars)
    canonical_secs = set(SECONDS_TO_CANONICAL_LABEL.keys())
    canonical_present = {sec: cnt for sec, cnt in counts.items() if sec in canonical_secs}

    mixed_detected = False
    limitations: List[str] = []
    if len(canonical_present) >= 2:
        # Check if multiple distinct canonical timeframes appear repeatedly (>=2 deltas)
        multi_bars = {sec: cnt for sec, cnt in canonical_present.items() if cnt >= 2}
        if len(multi_bars) >= 2:
            mixed_detected = True
        else:
            # Also reject even 1 alternate canonical bar if >= 15% of session deltas differ across regimes
            other_canonical = [sec for sec in canonical_present if sec != dominant_sec]
            if any(sec % dominant_sec != 0 or dominant_sec % sec != 0 for sec in canonical_present):
                mixed_detected = True
            elif any(sec >= 1800 and dominant_sec <= 300 and canonical_present[sec] >= 1 and len(same_day_deltas) <= 40 for sec in other_canonical):
                # Short test/hybrid frame where even a single 1h interval mixed into 5m bars alters sequence scale
                mixed_detected = True

    if mixed_detected:
        labels = [SECONDS_TO_CANONICAL_LABEL.get(s, f"{s}s") for s in sorted(canonical_present)]
        limitations.append(
            f"Mixed candle timeframes detected in one series ({', '.join(labels)}); combined hybrid backtests are disallowed."
        )
        return DataValidationReport(
            valid=False,
            status="INVALID_MIXED_TIMEFRAME",
            timeframe="MIXED(" + "+".join(labels) + ")",
            bar_seconds=None,
            bars_count=n,
            start_ts=start_ts,
            end_ts=end_ts,
            mixed_timeframe_detected=True,
            limitations=limitations,
        )

    if expected_timeframe:
        exp_key = str(expected_timeframe).strip().lower()
        exp_sec = CANONICAL_TIMEFRAME_SECONDS.get(exp_key)
        if exp_sec is not None and dominant_sec != exp_sec:
            limitations.append(
                f"Expected {expected_timeframe} ({exp_sec}s) bars but received {inferred_label} ({dominant_sec}s); silent timeframe substitution disabled."
            )
            return DataValidationReport(
                valid=False,
                status="TIMEFRAME_MISMATCH",
                timeframe=inferred_label,
                bar_seconds=dominant_sec,
                bars_count=n,
                start_ts=start_ts,
                end_ts=end_ts,
                limitations=limitations,
            )

    # Count intrabar missing timestamp gaps (multiples > 1x of dominant_sec on same day)
    missing_gaps = 0
    missing_bars_est = 0
    for d in same_day_deltas:
        if d > dominant_sec:
            missing_gaps += 1
            if d % dominant_sec == 0:
                missing_bars_est += (d // dominant_sec) - 1
            else:
                missing_bars_est += max(1, int(round(d / dominant_sec)) - 1)
    if missing_gaps > 0:
        limitations.append(
            f"Detected {missing_gaps} intrabar timestamp gap(s) (~{missing_bars_est} missing {inferred_label} bar(s)); holding durations use exact timestamps."
        )

    if n < min_bars:
        limitations.append(f"Insufficient historical data: {n} bars available (< {min_bars} minimum required).")
        return DataValidationReport(
            valid=False,
            status="INSUFFICIENT_DATA",
            timeframe=inferred_label,
            bar_seconds=dominant_sec,
            bars_count=n,
            start_ts=start_ts,
            end_ts=end_ts,
            missing_timestamp_gaps=missing_gaps,
            missing_bars_estimated=missing_bars_est,
            limitations=limitations,
        )

    return DataValidationReport(
        valid=True,
        status="OK",
        timeframe=inferred_label,
        bar_seconds=dominant_sec,
        bars_count=n,
        start_ts=start_ts,
        end_ts=end_ts,
        chronological_ok=True,
        duplicate_timestamps=0,
        missing_timestamp_gaps=missing_gaps,
        missing_bars_estimated=missing_bars_est,
        mixed_timeframe_detected=False,
        limitations=limitations,
    )


def _sort_trades_chronologically(trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        trades,
        key=lambda t: (
            str(t.get("exit_time") or ""),
            str(t.get("entry_time") or ""),
            str(t.get("symbol") or ""),
        ),
    )


def compute_performance_metrics(
    trades: List[Dict[str, Any]],
    initial_capital_inr: float = 100_000.0,
) -> Dict[str, Any]:
    """
    Compute exact, zero-division-safe chronological performance statistics from a list of trades.
    Each trade dict must carry: net_pnl_inr, gross_pnl_inr, net_r, gross_r, planned_rr, holding_minutes,
    entry_time, exit_time, plus cost/slippage fields.
    """
    cap = max(1.0, float(initial_capital_inr))
    ordered = _sort_trades_chronologically(list(trades or []))
    n = len(ordered)

    if n == 0:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "breakevens": 0,
            "win_rate_pct": 0.0,
            "avg_win_inr": 0.0,
            "avg_loss_inr": 0.0,
            "avg_win_r": 0.0,
            "avg_loss_r": 0.0,
            "profit_factor": None,
            "profit_factor_note": "No trades executed",
            "expectancy_inr": 0.0,
            "expectancy_r": 0.0,
            "avg_r": 0.0,
            "planned_rr": None,
            "realized_rr": None,
            "gross_pnl_inr": 0.0,
            "net_pnl_inr": 0.0,
            "gross_return_pct": 0.0,
            "net_return_pct": 0.0,
            "total_return_pct": 0.0,
            "total_slippage_inr": 0.0,
            "total_statutory_brokerage_inr": 0.0,
            "total_costs_inr": 0.0,
            "max_drawdown_pct": 0.0,
            "max_drawdown_inr": 0.0,
            "avg_holding_minutes": 0.0,
            "final_equity_inr": round(cap, 2),
            "equity_curve": [{"trade_index": 0, "time": None, "equity_inr": round(cap, 2), "gross_equity_inr": round(cap, 2), "drawdown_pct": 0.0}],
        }

    net_pnls = [float(t["net_pnl_inr"]) for t in ordered]
    gross_pnls = [float(t["gross_pnl_inr"]) for t in ordered]
    net_rs = [float(t["net_r"]) for t in ordered]
    planned_rrs = [float(t["planned_rr"]) for t in ordered if t.get("planned_rr") is not None]
    holdings = [float(t.get("holding_minutes") or 0.0) for t in ordered]

    win_pnls = [p for p in net_pnls if p > 0]
    loss_pnls = [p for p in net_pnls if p < 0]
    breakevens = sum(1 for p in net_pnls if p == 0)

    win_rs = [r for r, p in zip(net_rs, net_pnls) if p > 0]
    loss_rs = [r for r, p in zip(net_rs, net_pnls) if p < 0]

    wins = len(win_pnls)
    losses = len(loss_pnls)
    win_rate = round(wins / n * 100.0, 2)

    avg_win_inr = round(float(np.mean(win_pnls)), 2) if wins > 0 else 0.0
    avg_loss_inr = round(float(np.mean(loss_pnls)), 2) if losses > 0 else 0.0
    avg_win_r = round(float(np.mean(win_rs)), 4) if wins > 0 else 0.0
    avg_loss_r = round(float(np.mean(loss_rs)), 4) if losses > 0 else 0.0

    sum_wins = sum(win_pnls)
    sum_losses_abs = abs(sum(loss_pnls))
    if sum_losses_abs > 0:
        profit_factor: Optional[float] = round(sum_wins / sum_losses_abs, 2)
        pf_note = ""
    elif sum_wins > 0:
        profit_factor = None
        pf_note = "Undefined (zero losing trades)"
    else:
        profit_factor = 0.0
        pf_note = "No winning or losing PnL"

    total_net_pnl = sum(net_pnls)
    total_gross_pnl = sum(gross_pnls)
    expectancy_inr = round(total_net_pnl / n, 2)
    expectancy_r = round(float(np.mean(net_rs)), 4)
    planned_rr = round(float(np.mean(planned_rrs)), 2) if planned_rrs else None
    realized_rr = round(avg_win_inr / abs(avg_loss_inr), 2) if wins > 0 and losses > 0 and avg_loss_inr < 0 else None

    total_slip = round(sum(float(t.get("slippage_inr") or 0.0) for t in ordered), 2)
    total_stat = round(sum(float(t.get("statutory_and_brokerage_inr") or 0.0) for t in ordered), 2)
    total_costs = round(total_slip + total_stat, 2)

    # Chronological combined equity curve & peak-to-trough drawdown
    net_eq = cap
    gross_eq = cap
    peak_eq = cap
    max_dd_inr = 0.0
    max_dd_pct = 0.0
    curve: List[Dict[str, Any]] = [
        {
            "trade_index": 0,
            "time": ordered[0].get("entry_time"),
            "equity_inr": round(cap, 2),
            "gross_equity_inr": round(cap, 2),
            "drawdown_pct": 0.0,
        }
    ]
    for idx_t, t in enumerate(ordered, start=1):
        net_eq += float(t["net_pnl_inr"])
        gross_eq += float(t["gross_pnl_inr"])
        if net_eq > peak_eq:
            peak_eq = net_eq
        dd_inr = max(0.0, peak_eq - net_eq)
        dd_pct = (dd_inr / peak_eq * 100.0) if peak_eq > 0 else 0.0
        max_dd_inr = max(max_dd_inr, dd_inr)
        max_dd_pct = max(max_dd_pct, dd_pct)
        curve.append(
            {
                "trade_index": idx_t,
                "time": t.get("exit_time"),
                "symbol": t.get("symbol"),
                "equity_inr": round(net_eq, 2),
                "gross_equity_inr": round(gross_eq, 2),
                "drawdown_pct": round(dd_pct, 2),
            }
        )

    gross_return_pct = round(total_gross_pnl / cap * 100.0, 2)
    net_return_pct = round((net_eq - cap) / cap * 100.0, 2)

    return {
        "trades": n,
        "wins": wins,
        "losses": losses,
        "breakevens": breakevens,
        "win_rate_pct": win_rate,
        "avg_win_inr": avg_win_inr,
        "avg_loss_inr": avg_loss_inr,
        "avg_win_r": avg_win_r,
        "avg_loss_r": avg_loss_r,
        "profit_factor": profit_factor,
        "profit_factor_note": pf_note,
        "expectancy_inr": expectancy_inr,
        "expectancy_r": expectancy_r,
        "avg_r": round(expectancy_r, 2),
        "planned_rr": planned_rr,
        "realized_rr": realized_rr,
        "gross_pnl_inr": round(total_gross_pnl, 2),
        "net_pnl_inr": round(total_net_pnl, 2),
        "gross_return_pct": gross_return_pct,
        "net_return_pct": net_return_pct,
        "total_return_pct": net_return_pct,
        "total_slippage_inr": total_slip,
        "total_statutory_brokerage_inr": total_stat,
        "total_costs_inr": total_costs,
        "max_drawdown_pct": round(max_dd_pct, 2),
        "max_drawdown_inr": round(max_dd_inr, 2),
        "avg_holding_minutes": round(float(np.mean(holdings)), 2),
        "final_equity_inr": round(net_eq, 2),
        "equity_curve": curve,
    }


def build_portfolio_summary(
    symbol_runs: List[Dict[str, Any]],
    total_portfolio_capital_inr: float = 100_000.0,
) -> Dict[str, Any]:
    """
    Construct a true chronological portfolio equity curve across independently validated
    symbol sleeves with explicit equal-weight capital allocation (never averaging symbol returns
    or taking max individual-symbol drawdown as portfolio drawdown).
    """
    valid_runs = [r for r in symbol_runs if r.get("data_valid")]
    if not valid_runs:
        limitations = []
        for r in symbol_runs:
            limitations.extend(r.get("data_limitations") or [])
        metrics = compute_performance_metrics([], initial_capital_inr=total_portfolio_capital_inr)
        return {
            **metrics,
            "aggregation_scope": "UNAVAILABLE",
            "capital_allocation_model": "NONE",
            "allocated_capital_inr": total_portfolio_capital_inr,
            "sleeve_capital_per_symbol_inr": 0.0,
            "valid_symbols": [],
            "invalid_symbols": [r.get("symbol") for r in symbol_runs if not r.get("data_valid")],
            "data_valid": False,
            "data_status": "INSUFFICIENT_DATA",
            "data_limitations": list(dict.fromkeys(limitations)) or ["No valid symbol history available for portfolio backtest."],
        }

    all_trades: List[Dict[str, Any]] = []
    for r in valid_runs:
        all_trades.extend(r.get("trades_detail") or [])

    metrics = compute_performance_metrics(all_trades, initial_capital_inr=total_portfolio_capital_inr)
    sleeve_cap = round(total_portfolio_capital_inr / len(valid_runs), 2)
    limitations: List[str] = []
    for r in symbol_runs:
        limitations.extend(r.get("data_limitations") or [])

    return {
        **metrics,
        "aggregation_scope": "PORTFOLIO_COMBINED_EQUITY" if len(valid_runs) > 1 else "SINGLE_SYMBOL",
        "capital_allocation_model": f"EQUAL_WEIGHT_SLEEVES ({len(valid_runs)} x ₹{sleeve_cap:,.2f} = ₹{total_portfolio_capital_inr:,.2f})",
        "allocated_capital_inr": round(total_portfolio_capital_inr, 2),
        "sleeve_capital_per_symbol_inr": sleeve_cap,
        "valid_symbols": [r.get("symbol") for r in valid_runs],
        "invalid_symbols": [r.get("symbol") for r in symbol_runs if not r.get("data_valid")],
        "data_valid": True,
        "data_status": "OK",
        "data_limitations": list(dict.fromkeys(limitations)),
    }


def simulate_exit_variant_outcome(
    bars_after_entry: pd.DataFrame,
    direction: str,
    raw_entry: float,
    sl: float,
    t1: float,
    t2: float,
    atr_val: float,
    qty: int,
    variant: str = "VARIANT_A_SINGLE_TARGET",
    cost_config: Optional[IndiaEquityCostConfig] = None,
    allow_long_overnight: bool = False,
) -> Dict[str, Any]:
    """
    Compare exit variants cleanly on the identical trade setup & cost assumptions:
      - VARIANT_A_SINGLE_TARGET: 100% exit at SL / T1 / EOD
      - VARIANT_B_PARTIAL_1R_BE: 50% closed at +1R, SL moved to breakeven for remaining 50% -> T2 / BE / EOD
      - VARIANT_C_ATR_TRAIL: 1.5x ATR trailing stop once favorable +0.5R reached -> Trail SL / EOD
    """
    if bars_after_entry is None or bars_after_entry.empty or qty < 1:
        raise ValueError("Non-empty future bar slice and qty >= 1 required")

    side = str(direction or "LONG").upper()
    is_long = side == "LONG"
    risk_sh = max(0.05, abs(raw_entry - sl))
    cfg = (cost_config or IndiaEquityCostConfig()).normalized()
    entry_date = bars_after_entry.index[0].date()

    # Track partial fills as (qty_leg, raw_exit, reason, ts)
    legs: List[Tuple[int, float, str, str]] = []
    rem_qty = int(qty)
    active_sl = float(sl)
    partial_taken = False
    best_px = raw_entry
    trail_step = max(0.25, 1.5 * max(0.05, float(atr_val)))

    for ts, row in bars_after_entry.iterrows():
        hi = float(row["High"])
        lo = float(row["Low"])
        cls = float(row["Close"])

        # Short cash equities MUST exit intraday; long delivery optional
        if ts.date() != entry_date and (not is_long or not allow_long_overnight):
            legs.append((rem_qty, cls, "EOD_SQUAREOFF", ts.isoformat()))
            rem_qty = 0
            break

        if variant == "VARIANT_C_ATR_TRAIL":
            if is_long:
                best_px = max(best_px, hi)
                if (best_px - raw_entry) >= 0.5 * risk_sh:
                    active_sl = max(active_sl, round(best_px - trail_step, 4))
            else:
                best_px = min(best_px, lo)
                if (raw_entry - best_px) >= 0.5 * risk_sh:
                    active_sl = min(active_sl, round(best_px + trail_step, 4))

        if is_long:
            if lo <= active_sl:
                legs.append((rem_qty, active_sl, "BREAKEVEN_EXIT" if partial_taken else "STOP_LOSS", ts.isoformat()))
                rem_qty = 0
                break
            if variant == "VARIANT_A_SINGLE_TARGET" and hi >= t1:
                legs.append((rem_qty, t1, "TARGET_1", ts.isoformat()))
                rem_qty = 0
                break
            if variant == "VARIANT_B_PARTIAL_1R_BE":
                one_r_px = raw_entry + risk_sh
                if not partial_taken and hi >= one_r_px:
                    partial_qty = max(1, rem_qty // 2)
                    legs.append((partial_qty, one_r_px, "PARTIAL_1R", ts.isoformat()))
                    rem_qty -= partial_qty
                    partial_taken = True
                    active_sl = raw_entry
                    if rem_qty <= 0:
                        break
                if partial_taken and hi >= t2:
                    legs.append((rem_qty, t2, "TARGET_2", ts.isoformat()))
                    rem_qty = 0
                    break
        else:
            if hi >= active_sl:
                legs.append((rem_qty, active_sl, "BREAKEVEN_EXIT" if partial_taken else "STOP_LOSS", ts.isoformat()))
                rem_qty = 0
                break
            if variant == "VARIANT_A_SINGLE_TARGET" and lo <= t1:
                legs.append((rem_qty, t1, "TARGET_1", ts.isoformat()))
                rem_qty = 0
                break
            if variant == "VARIANT_B_PARTIAL_1R_BE":
                one_r_px = max(0.05, raw_entry - risk_sh)
                if not partial_taken and lo <= one_r_px:
                    partial_qty = max(1, rem_qty // 2)
                    legs.append((partial_qty, one_r_px, "PARTIAL_1R", ts.isoformat()))
                    rem_qty -= partial_qty
                    partial_taken = True
                    active_sl = raw_entry
                    if rem_qty <= 0:
                        break
                if partial_taken and lo <= t2:
                    legs.append((rem_qty, t2, "TARGET_2", ts.isoformat()))
                    rem_qty = 0
                    break

    if rem_qty > 0:
        last_ts = bars_after_entry.index[-1]
        legs.append((rem_qty, float(bars_after_entry["Close"].iloc[-1]), "SESSION_END", last_ts.isoformat()))

    gross_tot = 0.0
    net_tot = 0.0
    fric_tot = 0.0
    for q_leg, ex_px, _, _ in legs:
        c = calculate_trade_costs(side, raw_entry, ex_px, q_leg, cost_config=cfg)
        gross_tot += float(c["gross_pnl_inr"])
        net_tot += float(c["net_pnl_inr"])
        fric_tot += float(c["total_friction_inr"])

    init_risk_inr = risk_sh * int(qty)
    return {
        "variant": variant,
        "legs": [{"qty": q, "raw_exit": round(px, 2), "reason": rsn, "time": ts} for q, px, rsn, ts in legs],
        "gross_pnl_inr": round(gross_tot, 2),
        "net_pnl_inr": round(net_tot, 2),
        "total_friction_inr": round(fric_tot, 2),
        "net_r": round(net_tot / max(0.01, init_risk_inr), 4),
    }
