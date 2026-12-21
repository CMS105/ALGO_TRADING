"""
agents/confluence_agent.py — Agent 7: Weighted 6-Factor Confluence Decision Engine.
Combines:
  1. Trend (VWAP + EMA 9/21/50 + Supertrend)
  2. Momentum (RSI 14 + MACD)
  3. Structure (SMC BOS / CHoCH / Order Blocks / FVG / Sweeps)
  4. Pattern (10 technical chart & candlestick patterns)
  5. Volume (Relative Volume >= 1.15x + Volume Profile alignment)
  6. News Sentiment (Agent 1 event catalyst)

Emits an actionable decision-support signal ONLY IF >= 4 of 6 factors agree AND RiskAgent approves.
Auto-execution is strictly disabled; decision-support only (NO F&O).
"""

from typing import Any, Dict, List, Optional

from agents.base import BaseAgent
from agents.news_agent import NewsAgent
from agents.pattern_agent import PatternAgent
from agents.risk_agent import RiskAgent
from agents.smc_agent import SMCAgent
from agents.technical_agent import TechnicalAgent
from config import settings
from core.models import AgentResult
from core.storage import AssistantStorage, now_ist_str
from core.strategy_engine import (
    CORE_STRATEGY_VERSIONS,
    SHORT_CASH_CONSTRAINT,
    StrategyDirection,
    evaluate_all_core_strategies,
)


FACTOR_WEIGHTS = {
    "trend": 20,
    "momentum": 16,
    "structure": 20,
    "pattern": 18,
    "volume": 14,
    "news": 12,
}


class ConfluenceAgent(BaseAgent):
    agent_name = "confluence_agent"

    def __init__(
        self,
        news_agent: NewsAgent,
        tech_agent: TechnicalAgent,
        pattern_agent: PatternAgent,
        smc_agent: SMCAgent,
        risk_agent: RiskAgent,
        storage: Optional[AssistantStorage] = None,
    ):
        super().__init__(storage=storage)
        self.news_agent = news_agent
        self.tech_agent = tech_agent
        self.pattern_agent = pattern_agent
        self.smc_agent = smc_agent
        self.risk_agent = risk_agent

    def evaluate(
        self,
        symbol: str,
        df_5m,
        df_15m,
        trades_today: int = 0,
        daily_pnl_inr: float = 0.0,
        disabled_strategies: Optional[set[str]] = None,
        enforce_time_rules: bool = True,
        exchange: str = "NSE",
        timeframe: str = "5m",
        provider: str = "yfinance",
        is_market_open: Optional[bool] = None,
        scoreboard_by_strategy: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> AgentResult:
        tech_res = self.tech_agent.analyze_from_dfs(symbol, df_5m, df_15m)
        t5 = tech_res.data.get("tf_5m", {})
        if not t5:
            return self.build_result(symbol, 0, "NEUTRAL", f"No 5m bars for {symbol}.")

        def _safe_sub_eval(agent_label: str, fn, *args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as exc:
                return self.build_result(
                    symbol=symbol,
                    confidence=50,
                    bias="NEUTRAL",
                    summary=f"{agent_label} fallback ({exc})",
                    reasons=[f"{agent_label} unavailable: {exc}"],
                    data={},
                )

        pat_res = _safe_sub_eval(
            "PatternAgent",
            self.pattern_agent.analyze_df,
            symbol,
            df_5m,
            orb_high=t5.get("orb_high", 0.0),
            orb_low=t5.get("orb_low", 0.0),
        )
        smc_res = _safe_sub_eval(
            "SMCAgent",
            self.smc_agent.analyze_df,
            symbol,
            df_5m,
            pdh=t5.get("pdh", 0.0),
            pdl=t5.get("pdl", 0.0),
        )
        news_res = _safe_sub_eval("NewsAgent", self.news_agent.evaluate_symbol, symbol)

        votes = dict(tech_res.data.get("factor_votes", {}))
        factor_votes = {
            "trend": votes.get("trend", "NEUTRAL"),
            "momentum": votes.get("momentum", "NEUTRAL"),
            "structure": smc_res.bias if smc_res.bias in ("BULLISH", "BEARISH") else "NEUTRAL",
            "pattern": pat_res.bias if pat_res.bias in ("BULLISH", "BEARISH") else "NEUTRAL",
            "volume": votes.get("volume", "NEUTRAL"),
            "news": news_res.bias if news_res.bias in ("BULLISH", "BEARISH") else "NEUTRAL",
        }

        bull_factors = [k for k, v in factor_votes.items() if v == "BULLISH"]
        bear_factors = [k for k, v in factor_votes.items() if v == "BEARISH"]

        if len(bull_factors) >= len(bear_factors):
            direction = "LONG"
            agreeing = len(bull_factors)
            agree_names = bull_factors
        else:
            direction = "SHORT"
            agreeing = len(bear_factors)
            agree_names = bear_factors

        weighted_score = sum(FACTOR_WEIGHTS[f] for f in agree_names)
        ltp = t5["ltp"]
        atr = max(0.5, t5["atr"])

        # Select verified core strategy without mislabeling non-OB patterns as SMC_OB_REVERSAL
        patterns_list = pat_res.data.get("patterns", [])
        if any(p["name"].startswith("ORB_") for p in patterns_list):
            strategy_name = "ORB_MOMENTUM"
        elif abs(ltp - t5["vwap"]) <= 1.2 * atr:
            strategy_name = "VWAP_EMA_PULLBACK"
        else:
            strategy_name = "SUPERTREND_VOLUME"

        eff_disabled = set(disabled_strategies or ()) | {
            k for k, v in (scoreboard_by_strategy or {}).items()
            if isinstance(v, dict) and v.get("enabled") is False
        }
        strat_eval = evaluate_all_core_strategies(
            df=df_5m,
            symbol=symbol,
            exchange=exchange,
            timeframe="5m" if timeframe not in ("5m", "15m") else timeframe,
            provider=provider,
            is_market_open=is_market_open,
            disabled_strategies=eff_disabled,
            scoreboard_by_strategy=scoreboard_by_strategy,
        )
        sel_setup = strat_eval["selected_setup"]
        if sel_setup.direction in (StrategyDirection.LONG.value, StrategyDirection.SHORT.value) and sel_setup.strategy_name in CORE_STRATEGY_VERSIONS:
            strategy_name = sel_setup.strategy_name

        # Entry, SL, T1, T2 geometry
        top_pattern = patterns_list[0] if patterns_list else None
        trigger_price = float(top_pattern["trigger_price"]) if top_pattern else ltp

        max_sl_dist = round(max(1.8 * atr, ltp * 0.015), 2)
        if direction == "LONG":
            entry = round(ltp, 2)
            sl = round(min(entry - 0.9 * atr, t5["supertrend"] if t5["supertrend_dir"] == 1 else entry - 1.0 * atr), 2)
            sl = min(round(entry - 0.5 * atr, 2), max(0.5, sl))
            sl = max(round(max(0.5, entry - max_sl_dist), 2), sl)
            risk_sh = max(0.2, round(entry - sl, 2))
            t1 = round(entry + 2.15 * risk_sh, 2)
            t2 = round(entry + 3.2 * risk_sh, 2)
        else:
            entry = round(ltp, 2)
            sl = round(max(entry + 0.9 * atr, t5["supertrend"] if t5["supertrend_dir"] == -1 else entry + 1.0 * atr), 2)
            sl = max(round(entry + 0.5 * atr, 2), sl)
            sl = min(round(entry + max_sl_dist, 2), sl)
            risk_sh = max(0.2, round(sl - entry, 2))
            t1 = round(max(0.5, entry - 2.15 * risk_sh), 2)
            t2 = round(max(0.5, entry - 3.2 * risk_sh), 2)

        rr = round(abs(t1 - entry) / max(0.05, risk_sh), 2)

        # Always run Risk Agent gatekeeper (fail-closed if RiskAgent raises unexpectedly)
        try:
            risk_res = self.risk_agent.evaluate_trade(
                symbol=symbol,
                direction=direction,
                entry_price=entry,
                stop_loss=sl,
                target_1=t1,
                atr=atr,
                trigger_price=trigger_price,
                trades_today=trades_today,
                daily_pnl_inr=daily_pnl_inr,
                enforce_time_rules=enforce_time_rules,
                exchange=exchange,
            )
        except Exception as exc:
            risk_res = self.build_result(
                symbol=symbol,
                confidence=10,
                bias="NEUTRAL",
                summary=f"RiskAgent fail-closed veto ({exc})",
                reasons=[f"RiskAgent error: {exc}"],
                data={
                    "approved": False,
                    "veto_reasons": [f"RISK AGENT ERROR (FAIL-CLOSED): {exc}"],
                    "warnings": [],
                    "position_size_shares": 0,
                    "risk_amount_inr": 0.0,
                    "estimated_brokerage_taxes": 0.0,
                    "cost_pct_of_profit": 0.0,
                    "trailing_rules": [],
                    "force_exit_alert": False,
                },
            )

        strategy_disabled = bool(eff_disabled and strategy_name in eff_disabled)
        factors_ok = agreeing >= settings.trading.MIN_AGREEING_FACTORS
        risk_ok = bool(risk_res.data.get("approved", False))
        core_agrees = str(getattr(sel_setup, "direction", "") or "").upper() == direction
        signal_active = factors_ok and risk_ok and not strategy_disabled and core_agrees

        reasons: List[str] = []
        reasons.append(f"Confluence {agreeing}/6 factors ({', '.join(agree_names) or 'none'}) -> weighted score {weighted_score}/100.")
        reasons.extend(tech_res.reasons[:2])
        reasons.extend(pat_res.reasons[:1])
        reasons.extend(smc_res.reasons[:1])
        if strategy_disabled:
            reasons.append(f"BLOCKED BY BACKTEST AGENT: Strategy '{strategy_name}' auto-disabled below threshold.")
        if not risk_ok:
            reasons.extend([f"RISK VETO: {v}" for v in risk_res.data.get("veto_reasons", [])])
        if not factors_ok:
            reasons.append(f"Awaiting confluence: only {agreeing}/6 agree (requires >= {settings.trading.MIN_AGREEING_FACTORS}/6).")

        conf = (
            int(round(sel_setup.calibrated_probability))
            if (sel_setup.calibrated_probability is not None and core_agrees)
            else min(92, max(15, int(weighted_score * 0.65 + (tech_res.confidence + smc_res.confidence + pat_res.confidence) / 3 * 0.35)))
        )
        if not factors_ok:
            conf = min(conf, 58)

        agent_scores = {
            "news": news_res.confidence,
            "technical": tech_res.confidence,
            "pattern": pat_res.confidence,
            "smc": smc_res.confidence,
            "risk": risk_res.confidence,
        }

        trade_decision = direction if signal_active else StrategyDirection.NO_TRADE.value
        short_note = SHORT_CASH_CONSTRAINT if trade_decision == StrategyDirection.SHORT.value else None
        inval_conds = list(sel_setup.invalidation_conditions) if sel_setup.invalidation_conditions else (
            [f"Break below stop-loss ₹{sl:.2f}", "Loss of intraday VWAP & confluence"]
            if direction == "LONG"
            else [f"Break above stop-loss ₹{sl:.2f}", "Reclaim of intraday VWAP & confluence"]
        )
        sig_ts = now_ist_str()

        payload = {
            "signal_active": signal_active,
            "trade_decision": trade_decision,
            "exchange": exchange,
            "timeframe": timeframe,
            "symbol": symbol,
            "strategy": strategy_name,
            "strategy_version": CORE_STRATEGY_VERSIONS.get(strategy_name, "1.0.0"),
            "direction": direction if signal_active else "WAIT",
            "candidate_direction": direction,
            "entry": entry,
            "sl": sl,
            "t1": t1,
            "t2": t2,
            "rr": rr,
            "agreeing_factors": agreeing,
            "factor_votes": factor_votes,
            "weighted_score": weighted_score,
            "calibrated_probability": sel_setup.calibrated_probability,
            "market_regime": sel_setup.market_regime,
            "data_timestamp": sel_setup.data_timestamp,
            "data_provider": provider,
            "signal_timestamp": sig_ts,
            "short_constraint_note": short_note,
            "invalidation_conditions": inval_conds,
            "manual_only": True,
            "qty_shares": risk_res.data.get("position_size_shares", 0),
            "risk_amount_inr": risk_res.data.get("risk_amount_inr", 0.0),
            "brokerage_taxes_inr": risk_res.data.get("estimated_brokerage_taxes", 0.0),
            "cost_pct_of_profit": risk_res.data.get("cost_pct_of_profit", 0.0),
            "trailing_rules": risk_res.data.get("trailing_rules", []),
            "risk_approved": risk_ok,
            "risk_vetoes": risk_res.data.get("veto_reasons", []),
            "force_exit_alert": risk_res.data.get("force_exit_alert", False),
            "strategy_disabled": strategy_disabled,
            "agent_scores": agent_scores,
            "tech_snapshot": t5,
            "patterns": pat_res.data.get("patterns", []),
            "smc": smc_res.data,
            "strategy_setup": sel_setup.to_dict(),
            "all_strategy_evaluations": strat_eval["all_evaluations"],
            "rl_observation": {
                **sel_setup.rl_observation,
                "selected_action": trade_decision,
                "signal_timestamp": sig_ts,
                "entry": entry if signal_active else None,
                "stop_loss": sl if signal_active else None,
                "targets": [t1, t2] if signal_active else [],
                "qty_shares": risk_res.data.get("position_size_shares", 0) if signal_active else 0,
                "risk_inr": risk_res.data.get("risk_amount_inr", 0.0) if signal_active else 0.0,
            },
        }

        return self.build_result(
            symbol=symbol,
            confidence=conf,
            bias=direction if signal_active else "NEUTRAL",
            summary=(
                f"SIGNAL {direction} {symbol} @ ₹{entry} | SL ₹{sl} | T1 ₹{t1} | R:R 1:{rr} | {agreeing}/6 ({conf}%)"
                if signal_active
                else f"NO SIGNAL {symbol}: {agreeing}/6 factors, risk_ok={risk_ok}"
            ),
            reasons=reasons,
            data=payload,
        )
