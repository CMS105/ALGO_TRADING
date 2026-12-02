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
from core.storage import AssistantStorage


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
    ) -> AgentResult:
        tech_res = self.tech_agent.analyze_from_dfs(symbol, df_5m, df_15m)
        t5 = tech_res.data.get("tf_5m", {})
        if not t5:
            return self.build_result(symbol, 0, "NEUTRAL", f"No 5m bars for {symbol}.")

        pat_res = self.pattern_agent.analyze_df(symbol, df_5m, orb_high=t5.get("orb_high", 0.0), orb_low=t5.get("orb_low", 0.0))
        smc_res = self.smc_agent.analyze_df(symbol, df_5m, pdh=t5.get("pdh", 0.0), pdl=t5.get("pdl", 0.0))
        news_res = self.news_agent.evaluate_symbol(symbol)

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

        # Choose strategy name from strongest signal source
        patterns_list = pat_res.data.get("patterns", [])
        if any(p["name"].startswith("ORB_") for p in patterns_list):
            strategy_name = "ORB_MOMENTUM"
        elif smc_res.bias != "NEUTRAL" and smc_res.confidence >= 65:
            strategy_name = "SMC_OB_REVERSAL"
        elif abs(ltp - t5["vwap"]) <= 1.2 * atr:
            strategy_name = "VWAP_EMA_PULLBACK"
        else:
            strategy_name = "SUPERTREND_VOLUME"

        # Entry, SL, T1, T2 geometry
        top_pattern = patterns_list[0] if patterns_list else None
        trigger_price = float(top_pattern["trigger_price"]) if top_pattern else ltp

        if direction == "LONG":
            entry = round(ltp, 2)
            sl = round(min(entry - 0.9 * atr, t5["supertrend"] if t5["supertrend_dir"] == 1 else entry - 1.0 * atr), 2)
            sl = min(round(entry - 0.5 * atr, 2), max(0.5, sl))
            risk_sh = max(0.2, entry - sl)
            t1 = round(entry + max(1.8 * atr, 2.05 * risk_sh), 2)
            t2 = round(entry + max(3.0 * atr, 3.2 * risk_sh), 2)
        else:
            entry = round(ltp, 2)
            sl = round(max(entry + 0.9 * atr, t5["supertrend"] if t5["supertrend_dir"] == -1 else entry + 1.0 * atr), 2)
            sl = max(round(entry + 0.5 * atr, 2), sl)
            risk_sh = max(0.2, sl - entry)
            t1 = round(max(0.5, entry - max(1.8 * atr, 2.05 * risk_sh)), 2)
            t2 = round(max(0.5, entry - max(3.0 * atr, 3.2 * risk_sh)), 2)

        rr = round(abs(t1 - entry) / max(0.05, risk_sh), 2)

        # Always run Risk Agent gatekeeper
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
        )

        strategy_disabled = bool(disabled_strategies and strategy_name in disabled_strategies)
        factors_ok = agreeing >= settings.trading.MIN_AGREEING_FACTORS
        risk_ok = bool(risk_res.data.get("approved", False))
        signal_active = factors_ok and risk_ok and not strategy_disabled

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

        conf = min(96, max(15, int(weighted_score * 0.65 + (tech_res.confidence + smc_res.confidence + pat_res.confidence) / 3 * 0.35)))
        if not signal_active:
            conf = min(conf, 58)

        agent_scores = {
            "news": news_res.confidence,
            "technical": tech_res.confidence,
            "pattern": pat_res.confidence,
            "smc": smc_res.confidence,
            "risk": risk_res.confidence,
        }

        payload = {
            "signal_active": signal_active,
            "symbol": symbol,
            "strategy": strategy_name,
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
