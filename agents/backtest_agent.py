"""
agents/backtest_agent.py — Agent 8: Multi-Month Intraday Backtester, Strategy Scoreboard & Accuracy Tracker.
Evaluates intraday strategies strictly on validated single-timeframe OHLCV series without look-ahead bias,
models configurable Indian cash-equity transaction costs & slippage, builds chronological combined equity
curves with explicit capital allocation, and enforces strategy activation gates.
"""

import inspect
from typing import Any, Dict, List, Optional
import pandas as pd

from adapters.base import MarketDataAdapter
from agents.base import BaseAgent
from agents.technical_agent import _atr, _ema, _rsi, _session_vwap, _supertrend
from config import settings
from core.backtesting import (
    IndiaEquityCostConfig,
    build_portfolio_summary,
    calculate_trade_costs,
    compute_performance_metrics,
    validate_ohlcv_sequence,
)
from core.models import AgentResult
from core.storage import AssistantStorage
from core.strategy_engine import CORE_STRATEGY_VERSIONS, evaluate_raw_strategy_at_bar


STRATEGIES = [
    "ORB_MOMENTUM",
    "VWAP_EMA_PULLBACK",
    "SMC_OB_REVERSAL",
    "SUPERTREND_VOLUME",
]


class BacktestAgent(BaseAgent):
    agent_name = "backtest_agent"

    def __init__(
        self,
        market_adapter: MarketDataAdapter,
        storage: Optional[AssistantStorage] = None,
        cost_config: Optional[IndiaEquityCostConfig] = None,
    ):
        super().__init__(storage=storage)
        self.market = market_adapter
        self.cost_config = cost_config or IndiaEquityCostConfig(
            exchange=settings.backtest.DEFAULT_EXCHANGE,
            segment_mode=settings.backtest.DEFAULT_SEGMENT_MODE,
            slippage_bps_per_side=settings.backtest.SLIPPAGE_BPS_PER_SIDE,
        )

    @staticmethod
    def _evaluate_signal_at_bar(
        strategy: str,
        i: int,
        opn: pd.Series,
        high: pd.Series,
        low: pd.Series,
        close: pd.Series,
        vol: pd.Series,
        avg_vol: pd.Series,
        vwap: pd.Series,
        ema9: pd.Series,
        ema21: pd.Series,
        rsi: pd.Series,
        atr_val: float,
        st_dir: pd.Series,
    ) -> Optional[str]:
        """Evaluate strategy entry rules using ONLY data up to and including completed bar i."""
        if strategy in CORE_STRATEGY_VERSIONS:
            # Dummy line not needed since _supertrend line passed directly in callers -> handled via helper
            return None
        if strategy == "SMC_OB_REVERSAL":
            # Evaluate genuine unmitigated Order Block displacement + retest reversal strictly on bars <= i
            avg_body = float((close - opn).abs().iloc[max(0, i - 25) : i + 1].mean() or 0.5)
            cls_i = float(close.iloc[i])
            opn_i = float(opn.iloc[i])
            lo_i = float(low.iloc[i])
            hi_i = float(high.iloc[i])
            for b in range(max(1, i - 16), max(1, i - 2)):
                ob_lo, ob_hi = float(low.iloc[b]), float(high.iloc[b])
                # Bullish OB: bearish candle b + strong bullish displacement at b+1 -> unmitigated until bar i retest
                if float(close.iloc[b]) < float(opn.iloc[b]) and (float(close.iloc[b + 1]) - float(opn.iloc[b + 1])) > 1.3 * avg_body and float(close.iloc[b + 2]) > ob_hi:
                    earlier_min = float(close.iloc[b + 2 : i].min()) if i > b + 2 else cls_i
                    if earlier_min >= ob_lo and lo_i <= ob_hi and cls_i > float(opn.iloc[b]) and cls_i > opn_i:
                        return "LONG"
                # Bearish OB: bullish candle b + strong bearish displacement at b+1 -> retest & rejection at i
                if float(close.iloc[b]) > float(opn.iloc[b]) and (float(opn.iloc[b + 1]) - float(close.iloc[b + 1])) > 1.3 * avg_body and float(close.iloc[b + 2]) < ob_lo:
                    earlier_max = float(close.iloc[b + 2 : i].max()) if i > b + 2 else cls_i
                    if earlier_max <= ob_hi and hi_i >= ob_lo and cls_i < float(opn.iloc[b]) and cls_i < opn_i:
                        return "SHORT"
        return None

    def _fetch_history_single_timeframe(self, symbol: str, days: int, interval: str) -> tuple[pd.DataFrame, str]:
        fn = self.market.get_long_history_for_backtest
        sig = inspect.signature(fn)
        if "interval" in sig.parameters:
            return fn(symbol, days=days, interval=interval)
        return fn(symbol, days=days)

    def backtest_strategy_on_df(
        self,
        strategy: str,
        df: Optional[pd.DataFrame],
        symbol: str = "SYMBOL",
        expected_timeframe: Optional[str] = None,
        initial_capital_inr: Optional[float] = None,
        cost_config: Optional[IndiaEquityCostConfig] = None,
        min_bars: Optional[int] = None,
        max_holding_minutes: Optional[int] = None,
        allow_overnight: bool = False,
    ) -> Dict[str, Any]:
        eff_cost = (cost_config or self.cost_config).normalized()
        cap = float(initial_capital_inr or settings.backtest.INITIAL_CAPITAL_INR)
        min_req = int(min_bars if min_bars is not None else settings.backtest.MIN_BARS_REQUIRED)
        hold_limit_mins = int(max_holding_minutes if max_holding_minutes is not None else settings.backtest.MAX_HOLDING_MINUTES)

        validation = validate_ohlcv_sequence(df, expected_timeframe=expected_timeframe, min_bars=min_req)
        period_str = (
            f"{validation.start_ts[:10]} to {validation.end_ts[:10]}"
            if validation.start_ts and validation.end_ts
            else "Unavailable"
        )
        assumptions = eff_cost.to_assumptions_dict()

        if not validation.valid:
            empty_metrics = compute_performance_metrics([], initial_capital_inr=cap)
            return {
                **empty_metrics,
                "strategy": strategy,
                "symbol": symbol.upper(),
                "exchange": eff_cost.exchange,
                "segment_mode": eff_cost.segment_mode,
                "timeframe": validation.timeframe or (expected_timeframe or "UNKNOWN"),
                "historical_period": period_str,
                "timeframe_desc": validation.limitations[0] if validation.limitations else validation.status,
                "bars_tested": validation.bars_count,
                "sample_sufficient": False,
                "aggregation_scope": "SINGLE_SYMBOL",
                "capital_allocation_model": f"SINGLE_SYMBOL (₹{cap:,.2f})",
                "allocated_capital_inr": round(cap, 2),
                "cost_assumptions": assumptions,
                "data_valid": False,
                "data_status": validation.status,
                "data_limitations": validation.limitations,
                "enabled": True,
                "disable_reason": validation.limitations[0] if validation.limitations else "Insufficient data",
                "trades_detail": [],
            }

        df_clean = df.copy()
        if not isinstance(df_clean.index, pd.DatetimeIndex):
            df_clean.index = pd.to_datetime(df_clean.index)

        close = df_clean["Close"].astype(float)
        high = df_clean["High"].astype(float)
        low = df_clean["Low"].astype(float)
        opn = df_clean["Open"].astype(float)
        vol = df_clean["Volume"].astype(float)

        vwap = _session_vwap(df_clean)
        ema9 = _ema(close, 9)
        ema21 = _ema(close, 21)
        rsi = _rsi(close, 14)
        atr = _atr(df_clean, 14)
        st_line, st_dir = _supertrend(df_clean, 10, 3.0)
        avg_vol = vol.rolling(20, min_periods=1).mean().replace(0.0, 1.0)

        n = len(df_clean)
        idx = df_clean.index
        split_idx = max(30, min(n - 2, int(n * 0.6)))
        trades_detail: List[Dict[str, Any]] = []
        risk_budget_inr = cap * (float(settings.backtest.RISK_PER_TRADE_PCT) / 100.0)
        i = 30

        # Require i + 1 to exist so signals observed at completed bar i execute strictly at Open[i + 1] (zero look-ahead)
        while i < n - 1:
            a = max(0.25, float(atr.iloc[i]))
            if strategy in CORE_STRATEGY_VERSIONS:
                raw_cand = evaluate_raw_strategy_at_bar(
                    strategy, df_clean, i, vwap, ema9, ema21, rsi, atr, st_dir, st_line, avg_vol
                )
                signal_dir = raw_cand["direction"] if raw_cand["direction"] in ("LONG", "SHORT") else None
            else:
                signal_dir = self._evaluate_signal_at_bar(
                    strategy=strategy,
                    i=i,
                    opn=opn,
                    high=high,
                    low=low,
                    close=close,
                    vol=vol,
                    avg_vol=avg_vol,
                    vwap=vwap,
                    ema9=ema9,
                    ema21=ema21,
                    rsi=rsi,
                    atr_val=a,
                    st_dir=st_dir,
                )
            if signal_dir is None:
                i += 1
                continue

            entry_idx = i + 1
            entry_ts = idx[entry_idx]
            raw_entry = float(opn.iloc[entry_idx])
            if raw_entry <= 0 or cap < raw_entry:
                i += 1
                continue

            risk_dist = max(0.2, 1.25 * a)
            max_cash_shares = int(cap // raw_entry)
            risk_shares = int(max(1.0, risk_budget_inr / risk_dist))
            qty = max(1, min(max_cash_shares, risk_shares))

            sl = raw_entry - risk_dist if signal_dir == "LONG" else raw_entry + risk_dist
            t1 = raw_entry + 2.15 * risk_dist if signal_dir == "LONG" else raw_entry - 2.15 * risk_dist
            planned_rr = round(abs(t1 - raw_entry) / risk_dist, 2)
            breakeven_triggered = False

            raw_exit = float(close.iloc[entry_idx])
            exit_idx = entry_idx
            exit_reason = "DATA_END"

            j = entry_idx
            while j < n:
                ts_j = idx[j]
                if not allow_overnight and ts_j.date() != entry_ts.date():
                    exit_idx = max(entry_idx, j - 1)
                    raw_exit = float(close.iloc[exit_idx])
                    exit_reason = "EOD_EXIT"
                    break

                hi_j = float(high.iloc[j])
                lo_j = float(low.iloc[j])
                cls_j = float(close.iloc[j])

                # Worst-case intrabar ordering: verify SL before T1 on the same candle
                if signal_dir == "LONG":
                    if lo_j <= sl:
                        raw_exit = sl
                        exit_idx = j
                        exit_reason = "BREAKEVEN_SL" if breakeven_triggered else "STOP_LOSS"
                        break
                    if hi_j >= t1:
                        raw_exit = t1
                        exit_idx = j
                        exit_reason = "TARGET_1"
                        break
                    if not breakeven_triggered and hi_j >= raw_entry + risk_dist:
                        breakeven_triggered = True
                        sl = raw_entry
                else:
                    if hi_j >= sl:
                        raw_exit = sl
                        exit_idx = j
                        exit_reason = "BREAKEVEN_SL" if breakeven_triggered else "STOP_LOSS"
                        break
                    if lo_j <= t1:
                        raw_exit = t1
                        exit_idx = j
                        exit_reason = "TARGET_1"
                        break
                    if not breakeven_triggered and lo_j <= raw_entry - risk_dist:
                        breakeven_triggered = True
                        sl = raw_entry

                elapsed_mins = (ts_j - entry_ts).total_seconds() / 60.0
                if elapsed_mins >= hold_limit_mins:
                    raw_exit = cls_j
                    exit_idx = j
                    exit_reason = "TIME_EXIT"
                    break

                if j == n - 1:
                    raw_exit = cls_j
                    exit_idx = j
                    exit_reason = "DATA_END"
                    break

                j += 1

            exit_ts = idx[exit_idx]
            holding_minutes = round(max(0.0, (exit_ts - entry_ts).total_seconds() / 60.0), 2)
            cost_res = calculate_trade_costs(
                direction=signal_dir,
                raw_entry=raw_entry,
                raw_exit=raw_exit,
                qty=qty,
                cost_config=eff_cost,
            )
            initial_risk_inr = risk_dist * qty
            gross_r = round(cost_res["gross_pnl_inr"] / max(0.01, initial_risk_inr), 4)
            net_r = round(cost_res["net_pnl_inr"] / max(0.01, initial_risk_inr), 4)

            trades_detail.append(
                {
                    "symbol": symbol.upper(),
                    "strategy": strategy,
                    "direction": signal_dir,
                    "signal_time": idx[i].isoformat(),
                    "entry_time": entry_ts.isoformat(),
                    "exit_time": exit_ts.isoformat(),
                    "holding_minutes": holding_minutes,
                    "holding_bars": exit_idx - entry_idx + 1,
                    "raw_entry": round(raw_entry, 4),
                    "raw_exit": round(raw_exit, 4),
                    "fill_entry": cost_res["fill_entry"],
                    "fill_exit": cost_res["fill_exit"],
                    "sl": round(sl, 4),
                    "t1": round(t1, 4),
                    "qty": qty,
                    "planned_rr": planned_rr,
                    "initial_risk_inr": round(initial_risk_inr, 2),
                    "gross_pnl_inr": cost_res["gross_pnl_inr"],
                    "net_pnl_inr": cost_res["net_pnl_inr"],
                    "gross_r": gross_r,
                    "net_r": net_r,
                    "slippage_inr": cost_res["slippage_inr"],
                    "statutory_and_brokerage_inr": cost_res["statutory_and_brokerage_inr"],
                    "total_friction_inr": cost_res["total_friction_inr"],
                    "cost_breakdown": cost_res,
                    "exit_reason": exit_reason,
                    "split": "TRAIN" if i < split_idx else "EVAL",
                }
            )

            i = max(entry_idx + 1, exit_idx + 2)

        metrics = compute_performance_metrics(trades_detail, initial_capital_inr=cap)
        train_trades = [t for t in trades_detail if t.get("split") == "TRAIN"]
        eval_trades = [t for t in trades_detail if t.get("split") == "EVAL"]
        train_metrics = compute_performance_metrics(train_trades, initial_capital_inr=cap)
        eval_metrics = compute_performance_metrics(eval_trades, initial_capital_inr=cap)
        trades = metrics["trades"]
        win_rate = metrics["win_rate_pct"]
        avg_r = metrics["avg_r"]
        max_dd = metrics["max_drawdown_pct"]
        min_sample = int(settings.backtest.MIN_STATISTICAL_SAMPLE)
        sample_sufficient = trades >= min_sample

        # Never enable strategies on small sample or if full/out-of-sample metrics breach existing thresholds
        enabled = False
        disable_reason = ""
        if not sample_sufficient:
            disable_reason = f"DISABLED: Insufficient sample size ({trades} < {min_sample} trades required)."
        else:
            reasons_fail = []
            if win_rate < settings.trading.MIN_BACKTEST_WIN_RATE_PCT:
                reasons_fail.append(f"WinRate {win_rate}% < {settings.trading.MIN_BACKTEST_WIN_RATE_PCT}%")
            if avg_r < settings.trading.MIN_BACKTEST_EXPECTANCY_R:
                reasons_fail.append(f"Expectancy {avg_r}R < {settings.trading.MIN_BACKTEST_EXPECTANCY_R}R")
            if max_dd > settings.trading.MAX_BACKTEST_DRAWDOWN_PCT:
                reasons_fail.append(f"MaxDD {max_dd:.1f}% > {settings.trading.MAX_BACKTEST_DRAWDOWN_PCT}%")
            if eval_metrics["trades"] > 0 and eval_metrics["avg_r"] < settings.trading.MIN_BACKTEST_EXPECTANCY_R:
                reasons_fail.append(f"OOS Eval Expectancy {eval_metrics['avg_r']}R < {settings.trading.MIN_BACKTEST_EXPECTANCY_R}R")
            if reasons_fail:
                disable_reason = "AUTO-DISABLED: " + "; ".join(reasons_fail)
            else:
                enabled = True

        return {
            **metrics,
            "strategy": strategy,
            "strategy_version": CORE_STRATEGY_VERSIONS.get(strategy, "1.0.0-exp"),
            "train_metrics": {k: train_metrics[k] for k in ("trades", "win_rate_pct", "avg_r", "profit_factor", "max_drawdown_pct", "net_return_pct")},
            "eval_metrics": {k: eval_metrics[k] for k in ("trades", "win_rate_pct", "avg_r", "profit_factor", "max_drawdown_pct", "net_return_pct")},
            "symbol": symbol.upper(),
            "exchange": eff_cost.exchange,
            "segment_mode": eff_cost.segment_mode,
            "timeframe": validation.timeframe,
            "historical_period": period_str,
            "timeframe_desc": f"{validation.timeframe} ({period_str} · {n} bars)",
            "bars_tested": n,
            "sample_sufficient": sample_sufficient,
            "aggregation_scope": "SINGLE_SYMBOL",
            "capital_allocation_model": f"SINGLE_SYMBOL (₹{cap:,.2f})",
            "allocated_capital_inr": round(cap, 2),
            "cost_assumptions": assumptions,
            "data_valid": True,
            "data_status": validation.status,
            "data_limitations": validation.limitations,
            "enabled": enabled,
            "disable_reason": disable_reason,
            "trades_detail": trades_detail,
        }

    def run_all_backtests(
        self,
        symbols: Optional[List[str]] = None,
        interval: str = "5m",
        cost_config: Optional[IndiaEquityCostConfig] = None,
        portfolio_capital_inr: Optional[float] = None,
    ) -> AgentResult:
        target_syms = [s.upper().strip() for s in (symbols or ["RELIANCE", "HDFCBANK", "TCS", "ICICIBANK"]) if s and s.strip()]
        eff_cost = (cost_config or self.cost_config).normalized()
        portfolio_cap = float(portfolio_capital_inr or settings.backtest.INITIAL_CAPITAL_INR)
        min_req = int(settings.backtest.MIN_BARS_REQUIRED)

        # Fetch and validate each symbol cleanly BEFORE capital allocation (never mix timeframes)
        validated_series: Dict[str, tuple[pd.DataFrame, str, Any]] = {}
        invalid_runs_base: List[Dict[str, Any]] = []
        tf_descs: List[str] = []

        for sym in target_syms:
            try:
                df_hist, desc = self._fetch_history_single_timeframe(sym, days=240, interval=interval)
            except Exception as exc:
                tf_descs.append(f"{sym}: fetch failed ({exc})")
                invalid_runs_base.append({"sym": sym, "df": None, "val": None, "error": str(exc)})
                continue
            val = validate_ohlcv_sequence(df_hist, expected_timeframe=interval, min_bars=min_req)
            if desc:
                tf_descs.append(f"{sym}: {desc}")
            if val.valid:
                validated_series[sym] = (df_hist, desc, val)
            else:
                invalid_runs_base.append({"sym": sym, "df": df_hist, "val": val})

        valid_count = len(validated_series)
        sleeve_cap = portfolio_cap / valid_count if valid_count > 0 else portfolio_cap

        scoreboard: List[Dict[str, Any]] = []
        disabled_list: List[str] = []

        for strat in STRATEGIES:
            symbol_runs: List[Dict[str, Any]] = []
            for sym in target_syms:
                if sym in validated_series:
                    df_hist, _, _ = validated_series[sym]
                    res = self.backtest_strategy_on_df(
                        strat,
                        df_hist,
                        symbol=sym,
                        expected_timeframe=interval,
                        initial_capital_inr=sleeve_cap,
                        cost_config=eff_cost,
                    )
                else:
                    bad = next(x for x in invalid_runs_base if x["sym"] == sym)
                    res = self.backtest_strategy_on_df(
                        strat,
                        bad["df"],
                        symbol=sym,
                        expected_timeframe=interval,
                        initial_capital_inr=sleeve_cap,
                        cost_config=eff_cost,
                    )
                symbol_runs.append(res)

            portfolio = build_portfolio_summary(symbol_runs, total_portfolio_capital_inr=portfolio_cap)
            tot_trades = portfolio["trades"]
            wr = portfolio["win_rate_pct"]
            avg_r = portfolio["avg_r"]
            max_dd = portfolio["max_drawdown_pct"]
            min_sample = int(settings.backtest.MIN_STATISTICAL_SAMPLE)
            sample_sufficient = tot_trades >= min_sample

            all_detail = [t for r in symbol_runs for t in (r.get("trades_detail") or [])]
            port_train = compute_performance_metrics([t for t in all_detail if t.get("split") == "TRAIN"], initial_capital_inr=portfolio_cap)
            port_eval = compute_performance_metrics([t for t in all_detail if t.get("split") == "EVAL"], initial_capital_inr=portfolio_cap)

            enabled = False
            dis_reason = ""
            if not portfolio["data_valid"]:
                dis_reason = portfolio["data_limitations"][0] if portfolio["data_limitations"] else "Insufficient data"
                disabled_list.append(strat)
            elif not sample_sufficient:
                dis_reason = f"DISABLED: Insufficient sample size ({tot_trades} < {min_sample} trades)."
                disabled_list.append(strat)
            elif (
                wr < settings.trading.MIN_BACKTEST_WIN_RATE_PCT
                or avg_r < settings.trading.MIN_BACKTEST_EXPECTANCY_R
                or max_dd > settings.trading.MAX_BACKTEST_DRAWDOWN_PCT
                or (port_eval["trades"] > 0 and port_eval["avg_r"] < settings.trading.MIN_BACKTEST_EXPECTANCY_R)
            ):
                dis_reason = (
                    f"AUTO-DISABLED: WinRate={wr}%, Expectancy={avg_r}R, MaxDD={max_dd}%, "
                    f"EvalExp={port_eval['avg_r']}R"
                )
                disabled_list.append(strat)
            else:
                enabled = True

            valid_runs_only = [r for r in symbol_runs if r.get("data_valid")]
            total_bars = sum(r["bars_tested"] for r in valid_runs_only)
            starts = [r["historical_period"].split(" to ")[0] for r in valid_runs_only if " to " in r.get("historical_period", "")]
            ends = [r["historical_period"].split(" to ")[1] for r in valid_runs_only if " to " in r.get("historical_period", "")]
            hist_period = f"{min(starts)} to {max(ends)}" if starts and ends else "Unavailable"

            # Summarize each symbol's independent performance separately alongside combined portfolio stats
            symbol_breakdown = [
                {
                    "symbol": r["symbol"],
                    "timeframe": r["timeframe"],
                    "historical_period": r["historical_period"],
                    "bars_tested": r["bars_tested"],
                    "trades": r["trades"],
                    "wins": r["wins"],
                    "win_rate_pct": r["win_rate_pct"],
                    "expectancy_r": r["expectancy_r"],
                    "expectancy_inr": r["expectancy_inr"],
                    "profit_factor": r["profit_factor"],
                    "gross_return_pct": r["gross_return_pct"],
                    "net_return_pct": r["net_return_pct"],
                    "max_drawdown_pct": r["max_drawdown_pct"],
                    "allocated_capital_inr": r["allocated_capital_inr"],
                    "data_valid": r["data_valid"],
                    "data_status": r["data_status"],
                    "data_limitations": r["data_limitations"],
                }
                for r in symbol_runs
            ]

            tf_label = valid_runs_only[0]["timeframe"] if valid_runs_only else interval
            scope_desc = (
                f"{eff_cost.exchange} · {tf_label} · {hist_period} ({len(valid_runs_only)}/{len(target_syms)} sym)"
                if valid_runs_only
                else f"{eff_cost.exchange} · {interval} · Insufficient/Invalid data"
            )

            stat = {
                "strategy": strat,
                "strategy_version": CORE_STRATEGY_VERSIONS.get(strat, "1.0.0-exp"),
                "exchange": eff_cost.exchange,
                "segment_mode": eff_cost.segment_mode,
                "timeframe": tf_label,
                "historical_period": hist_period,
                "timeframe_desc": scope_desc,
                "bars_tested": total_bars,
                "symbols_tested": target_syms,
                "valid_symbols": portfolio["valid_symbols"],
                "invalid_symbols": portfolio["invalid_symbols"],
                "aggregation_scope": portfolio["aggregation_scope"],
                "capital_allocation_model": portfolio["capital_allocation_model"],
                "allocated_capital_inr": portfolio["allocated_capital_inr"],
                "trades": tot_trades,
                "wins": portfolio["wins"],
                "losses": portfolio["losses"],
                "breakevens": portfolio["breakevens"],
                "win_rate_pct": wr,
                "sample_sufficient": sample_sufficient,
                "avg_r": avg_r,
                "expectancy_r": portfolio["expectancy_r"],
                "expectancy_inr": portfolio["expectancy_inr"],
                "avg_win_inr": portfolio["avg_win_inr"],
                "avg_loss_inr": portfolio["avg_loss_inr"],
                "avg_win_r": portfolio["avg_win_r"],
                "avg_loss_r": portfolio["avg_loss_r"],
                "profit_factor": portfolio["profit_factor"],
                "profit_factor_note": portfolio["profit_factor_note"],
                "planned_rr": portfolio["planned_rr"],
                "realized_rr": portfolio["realized_rr"],
                "gross_pnl_inr": portfolio["gross_pnl_inr"],
                "net_pnl_inr": portfolio["net_pnl_inr"],
                "gross_return_pct": portfolio["gross_return_pct"],
                "net_return_pct": portfolio["net_return_pct"],
                "total_return_pct": portfolio["net_return_pct"],
                "total_slippage_inr": portfolio["total_slippage_inr"],
                "total_statutory_brokerage_inr": portfolio["total_statutory_brokerage_inr"],
                "total_costs_inr": portfolio["total_costs_inr"],
                "max_drawdown_pct": max_dd,
                "max_drawdown_inr": portfolio["max_drawdown_inr"],
                "avg_holding_minutes": portfolio["avg_holding_minutes"],
                "cost_assumptions": eff_cost.to_assumptions_dict(),
                "data_valid": portfolio["data_valid"],
                "data_status": portfolio["data_status"],
                "data_limitations": portfolio["data_limitations"],
                "symbol_results": symbol_breakdown,
                "train_metrics": {k: port_train[k] for k in ("trades", "win_rate_pct", "avg_r", "profit_factor", "max_drawdown_pct", "net_return_pct")},
                "eval_metrics": {k: port_eval[k] for k in ("trades", "win_rate_pct", "avg_r", "profit_factor", "max_drawdown_pct", "net_return_pct")},
                "enabled": enabled,
                "disable_reason": dis_reason,
            }
            if self.storage:
                self.storage.upsert_strategy_stat(stat)
            scoreboard.append(stat)

        agent_accuracy = self.compute_per_agent_accuracy()
        enabled_count = sum(1 for s in scoreboard if s["enabled"])
        conf = min(92, 45 + enabled_count * 10) if valid_count > 0 else 25

        return self.build_result(
            symbol="BACKTEST",
            confidence=conf,
            bias="APPROVED" if enabled_count > 0 and valid_count > 0 else "NEUTRAL",
            summary=(
                f"Backtested {len(STRATEGIES)} strategies on {eff_cost.exchange} {interval} bars "
                f"({valid_count}/{len(target_syms)} valid symbols; {enabled_count} enabled, {len(disabled_list)} auto-disabled)."
            ),
            reasons=[
                (
                    f"{s['strategy']}: Net={s['net_return_pct']:+.2f}% (Gross={s['gross_return_pct']:+.2f}%) | "
                    f"Exp={s['expectancy_r']:+.2f}R | PF={s['profit_factor'] if s['profit_factor'] is not None else 'N/A'} | "
                    f"DD={s['max_drawdown_pct']}% | {'ACTIVE' if s['enabled'] else 'DISABLED'}"
                )
                for s in scoreboard
            ],
            data={
                "scoreboard": scoreboard,
                "agent_accuracy": agent_accuracy,
                "disabled": disabled_list,
                "cost_assumptions": eff_cost.to_assumptions_dict(),
                "timeframe_descriptions": tf_descs,
            },
        )

    def compute_per_agent_accuracy(self) -> Dict[str, Dict[str, Any]]:
        if not self.storage:
            return {}
        journal = self.storage.get_signals_journal(limit=200)
        closed = [j for j in journal if j["status"] in ("WIN_T1", "WIN_T2", "STOP_LOSS")]
        agents = ["news", "technical", "pattern", "smc", "risk"]
        acc: Dict[str, Dict[str, Any]] = {}
        for a in agents:
            high_conf_total = 0
            high_conf_wins = 0
            for j in closed:
                sc = j.get("agent_scores", {}).get(a, 50)
                if sc >= 60:
                    high_conf_total += 1
                    if j["status"] in ("WIN_T1", "WIN_T2"):
                        high_conf_wins += 1
            acc[a] = {
                "signals": high_conf_total,
                "wins": high_conf_wins,
                "accuracy_pct": round(high_conf_wins / high_conf_total * 100.0, 1) if high_conf_total > 0 else 0.0,
            }
        return acc
