"""
agents/backtest_agent.py — Agent 8: Multi-Month Intraday Backtester, Strategy Scoreboard & Accuracy Tracker.
Tests each intraday cash strategy on 6-12 months of cached 5-min / hybrid intraday data,
logs outcomes, computes Win Rate, Avg R, Max Drawdown, Per-Agent Accuracy,
and AUTO-DISABLES strategies falling below quantitative thresholds.
"""

from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd

from adapters.base import MarketDataAdapter
from agents.base import BaseAgent
from agents.technical_agent import _atr, _ema, _rsi, _session_vwap, _supertrend
from config import settings
from core.models import AgentResult
from core.storage import AssistantStorage


STRATEGIES = [
    "ORB_MOMENTUM",
    "VWAP_EMA_PULLBACK",
    "SMC_OB_REVERSAL",
    "SUPERTREND_VOLUME",
]


class BacktestAgent(BaseAgent):
    agent_name = "backtest_agent"

    def __init__(self, market_adapter: MarketDataAdapter, storage: Optional[AssistantStorage] = None):
        super().__init__(storage=storage)
        self.market = market_adapter

    def backtest_strategy_on_df(self, strategy: str, df: pd.DataFrame) -> Dict[str, Any]:
        if df is None or df.empty or len(df) < 60:
            return {
                "strategy": strategy,
                "trades": 0,
                "wins": 0,
                "win_rate_pct": 0.0,
                "avg_r": 0.0,
                "max_drawdown_pct": 0.0,
                "total_return_pct": 0.0,
                "bars_tested": 0,
                "enabled": True,
                "disable_reason": "Insufficient bars for statistical gate",
            }

        close = df["Close"].astype(float)
        high = df["High"].astype(float)
        low = df["Low"].astype(float)
        opn = df["Open"].astype(float)
        vol = df["Volume"].astype(float)

        vwap = _session_vwap(df)
        ema9 = _ema(close, 9)
        ema21 = _ema(close, 21)
        rsi = _rsi(close, 14)
        atr = _atr(df, 14)
        _, st_dir = _supertrend(df, 10, 3.0)
        avg_vol = vol.rolling(20, min_periods=1).mean().replace(0.0, 1.0)

        r_outcomes: List[float] = []
        equity = 100.0
        peak = 100.0
        max_dd = 0.0
        n = len(df)
        i = 30

        while i < n - 8:
            ltp = float(close.iloc[i])
            a = max(0.25, float(atr.iloc[i]))
            rel_v = float(vol.iloc[i] / avg_vol.iloc[i])
            r_val = float(rsi.iloc[i])

            signal_dir: Optional[str] = None
            if strategy == "ORB_MOMENTUM":
                # Breakout of prior 3-bar range with relative volume >= 1.15x
                prev_hi = float(high.iloc[i - 4 : i].max())
                prev_lo = float(low.iloc[i - 4 : i].min())
                if ltp > prev_hi and rel_v >= 1.15 and ltp > float(vwap.iloc[i]):
                    signal_dir = "LONG"
                elif ltp < prev_lo and rel_v >= 1.15 and ltp < float(vwap.iloc[i]):
                    signal_dir = "SHORT"

            elif strategy == "VWAP_EMA_PULLBACK":
                if float(ema9.iloc[i]) > float(ema21.iloc[i]) and float(low.iloc[i]) <= float(vwap.iloc[i]) * 1.002 and ltp > float(vwap.iloc[i]) and 48 <= r_val <= 68:
                    signal_dir = "LONG"
                elif float(ema9.iloc[i]) < float(ema21.iloc[i]) and float(high.iloc[i]) >= float(vwap.iloc[i]) * 0.998 and ltp < float(vwap.iloc[i]) and 32 <= r_val <= 52:
                    signal_dir = "SHORT"

            elif strategy == "SMC_OB_REVERSAL":
                # Reversal candle reclaiming after swing sweep
                body = abs(ltp - float(opn.iloc[i]))
                if float(low.iloc[i]) < float(low.iloc[i - 5 : i].min()) and ltp > float(opn.iloc[i]) and body > 0.35 * a:
                    signal_dir = "LONG"
                elif float(high.iloc[i]) > float(high.iloc[i - 5 : i].max()) and ltp < float(opn.iloc[i]) and body > 0.35 * a:
                    signal_dir = "SHORT"

            elif strategy == "SUPERTREND_VOLUME":
                if int(st_dir.iloc[i]) == 1 and int(st_dir.iloc[i - 1]) == -1 and rel_v >= 1.05:
                    signal_dir = "LONG"
                elif int(st_dir.iloc[i]) == -1 and int(st_dir.iloc[i - 1]) == 1 and rel_v >= 1.05:
                    signal_dir = "SHORT"

            if signal_dir is None:
                i += 1
                continue

            entry = ltp
            risk_dist = max(0.2, 1.25 * a)
            sl = entry - risk_dist if signal_dir == "LONG" else entry + risk_dist
            t1 = entry + 2.0 * risk_dist if signal_dir == "LONG" else entry - 2.0 * risk_dist
            breakeven_triggered = False

            # Walk forward up to 10 bars cleanly with RiskAgent 1R-to-breakeven rule
            realized_r = 0.0
            exit_j = min(n - 1, i + 10)
            for j in range(i + 1, min(n, i + 11)):
                hi_j = float(high.iloc[j])
                lo_j = float(low.iloc[j])
                if signal_dir == "LONG":
                    if lo_j <= sl:
                        realized_r = 0.0 if breakeven_triggered else -1.0
                        exit_j = j
                        break
                    if hi_j >= t1:
                        realized_r = 2.0
                        exit_j = j
                        break
                    if not breakeven_triggered and hi_j >= entry + risk_dist:
                        breakeven_triggered = True
                        sl = entry
                else:
                    if hi_j >= sl:
                        realized_r = 0.0 if breakeven_triggered else -1.0
                        exit_j = j
                        break
                    if lo_j <= t1:
                        realized_r = 2.0
                        exit_j = j
                        break
                    if not breakeven_triggered and lo_j <= entry - risk_dist:
                        breakeven_triggered = True
                        sl = entry
                if j == min(n - 1, i + 10):
                    cls_j = float(close.iloc[j])
                    realized_r = ((cls_j - entry) / risk_dist) if signal_dir == "LONG" else ((entry - cls_j) / risk_dist)

            # Subtract realistic ~0.08R slippage + STT/brokerage drag
            realized_r = round(realized_r - 0.08, 2)
            r_outcomes.append(realized_r)
            equity *= 1.0 + (realized_r * 0.01)  # 1% risk per trade
            peak = max(peak, equity)
            dd = (peak - equity) / peak * 100.0
            max_dd = max(max_dd, dd)

            i = exit_j + 2

        trades = len(r_outcomes)
        wins = sum(1 for r in r_outcomes if r > 0)
        win_rate = round((wins / trades * 100.0), 1) if trades > 0 else 0.0
        avg_r = round(float(np.mean(r_outcomes)), 2) if trades > 0 else 0.0
        tot_ret = round(equity - 100.0, 2)

        enabled = True
        disable_reason = ""
        if trades >= 6:
            reasons_fail = []
            if win_rate < settings.trading.MIN_BACKTEST_WIN_RATE_PCT:
                reasons_fail.append(f"WinRate {win_rate}% < {settings.trading.MIN_BACKTEST_WIN_RATE_PCT}%")
            if avg_r < settings.trading.MIN_BACKTEST_EXPECTANCY_R:
                reasons_fail.append(f"AvgR {avg_r}R < {settings.trading.MIN_BACKTEST_EXPECTANCY_R}R")
            if max_dd > settings.trading.MAX_BACKTEST_DRAWDOWN_PCT:
                reasons_fail.append(f"MaxDD {max_dd:.1f}% > {settings.trading.MAX_BACKTEST_DRAWDOWN_PCT}%")
            if reasons_fail:
                enabled = False
                disable_reason = "AUTO-DISABLED: " + "; ".join(reasons_fail)

        return {
            "strategy": strategy,
            "trades": trades,
            "wins": wins,
            "win_rate_pct": win_rate,
            "avg_r": avg_r,
            "max_drawdown_pct": round(max_dd, 2),
            "total_return_pct": tot_ret,
            "bars_tested": n,
            "enabled": enabled,
            "disable_reason": disable_reason,
        }

    def run_all_backtests(self, symbols: Optional[List[str]] = None) -> AgentResult:
        target_syms = symbols or ["RELIANCE", "HDFCBANK", "TCS", "ICICIBANK"]
        agg: Dict[str, List[Dict[str, Any]]] = {s: [] for s in STRATEGIES}
        tf_descs: List[str] = []

        for sym in target_syms:
            df_hist, desc = self.market.get_long_history_for_backtest(sym, days=240)
            if desc:
                tf_descs.append(f"{sym}: {desc}")
            for strat in STRATEGIES:
                res = self.backtest_strategy_on_df(strat, df_hist)
                if res["trades"] > 0:
                    agg[strat].append(res)

        scoreboard: List[Dict[str, Any]] = []
        disabled_list: List[str] = []

        for strat in STRATEGIES:
            runs = agg[strat]
            if not runs:
                stat = {
                    "strategy": strat,
                    "trades": 0,
                    "wins": 0,
                    "win_rate_pct": 0.0,
                    "avg_r": 0.0,
                    "max_drawdown_pct": 0.0,
                    "total_return_pct": 0.0,
                    "bars_tested": 0,
                    "timeframe_desc": tf_descs[0] if tf_descs else "Pending data",
                    "enabled": True,
                    "disable_reason": "",
                }
            else:
                tot_trades = sum(r["trades"] for r in runs)
                tot_wins = sum(r["wins"] for r in runs)
                wr = round(tot_wins / max(1, tot_trades) * 100.0, 1)
                avg_r = round(sum(r["avg_r"] * r["trades"] for r in runs) / max(1, tot_trades), 2)
                max_dd = round(max(r["max_drawdown_pct"] for r in runs), 2)
                tot_ret = round(sum(r["total_return_pct"] for r in runs) / len(runs), 2)
                bars = sum(r["bars_tested"] for r in runs)
                enabled = True
                dis_reason = ""
                if tot_trades >= 8 and (
                    wr < settings.trading.MIN_BACKTEST_WIN_RATE_PCT
                    or avg_r < settings.trading.MIN_BACKTEST_EXPECTANCY_R
                    or max_dd > settings.trading.MAX_BACKTEST_DRAWDOWN_PCT
                ):
                    enabled = False
                    dis_reason = f"AUTO-DISABLED: WinRate={wr}%, AvgR={avg_r}, MaxDD={max_dd}%"
                    disabled_list.append(strat)
                stat = {
                    "strategy": strat,
                    "trades": tot_trades,
                    "wins": tot_wins,
                    "win_rate_pct": wr,
                    "avg_r": avg_r,
                    "max_drawdown_pct": max_dd,
                    "total_return_pct": tot_ret,
                    "bars_tested": bars,
                    "timeframe_desc": tf_descs[0] if tf_descs else "Multi-month intraday",
                    "enabled": enabled,
                    "disable_reason": dis_reason,
                }
            if self.storage:
                self.storage.upsert_strategy_stat(stat)
            scoreboard.append(stat)

        # Compute per-agent empirical accuracy from journaled closed signals
        agent_accuracy = self.compute_per_agent_accuracy()
        enabled_count = sum(1 for s in scoreboard if s["enabled"])
        conf = min(92, 45 + enabled_count * 10)

        return self.build_result(
            symbol="BACKTEST",
            confidence=conf,
            bias="APPROVED" if enabled_count > 0 else "NEUTRAL",
            summary=f"Backtested {len(STRATEGIES)} strategies on multi-month intraday bars ({enabled_count} enabled, {len(disabled_list)} auto-disabled).",
            reasons=[
                f"{s['strategy']}: Win={s['win_rate_pct']}% | AvgR={s['avg_r']} | DD={s['max_drawdown_pct']}% | {'ON' if s['enabled'] else 'DISABLED'}"
                for s in scoreboard
            ],
            data={"scoreboard": scoreboard, "agent_accuracy": agent_accuracy, "disabled": disabled_list},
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
