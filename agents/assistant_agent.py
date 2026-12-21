"""
agents/assistant_agent.py — Grounded NSE Intraday AI Advisor, Under-500 Rally Selector,
Progressive Detail Responder ("minimal" by default, "more info" on demand), and Gemini 4 Hybrid Engine.
"""

import datetime
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from loguru import logger

from agents.base import BaseAgent
from agents.risk_agent import compute_nse_cash_intraday_charges
from config import CASH_UNIVERSE, SYMBOL_ALIASES, settings
from core.market_calendar import IST_TZ, default_market_calendar, to_ist
from core.models import AgentResult
from core.nse_universe import get_nse_universe
from core.storage import AssistantStorage, IST

try:
    from google import genai
except Exception:
    genai = None  # type: ignore

KNOWN_SYMBOLS = {x["symbol"] for x in CASH_UNIVERSE}

_TICKER_STOPWORDS = {
    "AM", "PM", "IST", "NSE", "BSE", "RSS", "BUY", "SELL", "HOLD", "SHORT", "LONG",
    "INR", "RS", "SL", "T1", "T2", "TP", "RR", "QTY", "ATR", "RSI", "EMA", "MACD",
    "VWAP", "SMC", "BOS", "FVG", "ORB", "PDH", "PDL", "CPR", "AI", "BOT", "ALL",
    "MORE", "INFO", "WHY", "HOW", "WHAT", "WHEN", "WHICH", "WHERE", "WHO", "NOW",
    "TODAY", "FOR", "WITH", "AND", "THE", "YOU", "CAN", "STOCK", "STOCKS", "SHARE",
    "SHARES", "INTRADAY", "MARKET", "OPEN", "CLOSE", "HIGH", "LOW", "TOP", "BEST",
    "WORST", "UNDER", "BELOW", "LESS", "THAN", "ABOVE", "OVER", "NEWS", "LATEST",
    "SECTOR", "SECTORS", "AGENT", "AGENTS", "RISK", "VETO", "BACKTEST", "PLANNER",
    "TRENDING", "UPCOMING", "ENTRY", "TARGET", "PRICE", "CAPITAL", "COMPARE", "VS",
    "BETWEEN", "ABOUT", "CHECK", "SHOW", "TELL", "ME", "GIVE", "EXPLAIN", "FULL",
    "DETAILS", "DETAIL", "WILL", "IT", "IS", "ON", "IN", "AT", "TO", "OF", "FROM",
    "GOOD", "BAD", "STRONG", "WEAK", "GAINERS", "LOSERS", "MOVERS", "IPHONE", "PUSH",
}

_EXTRA_ALIASES = {
    "ZOMATO": "ETERNAL",
    "TATAMOTORS": "TMPV",
    "BAJAJ FINANCE": "BAJFINANCE",
    "IRCTC": "IRCTC",
    "DIXON": "DIXON",
    "TRENT": "TRENT",
    "JIOFIN": "JIOFIN",
    "JIO FINANCIAL": "JIOFIN",
    "CDSL": "CDSL",
    "MRF": "MRF",
    "PAYTM": "PAYTM",
    "ADANIENT": "ADANIENT",
    "ADANI ENTERPRISES": "ADANIENT",
    "TITAN": "TITAN",
    "MARUTI": "MARUTI",
    "ASIANPAINT": "ASIANPAINT",
    "ASIAN PAINTS": "ASIANPAINT",
    "BAJAJ AUTO": "BAJAJ-AUTO",
    "MAZDOCK": "MAZDOCK",
    "PERSISTENT": "PERSISTENT",
    "KPITTECH": "KPITTECH",
}


def parse_natural_query(question: str, default_capital: float = 10_000.0, default_max_price: float = 500.0) -> Dict[str, Any]:
    """Extracts capital (e.g. '10k'), IST time (e.g. '9:24 am'), max price, ANY NSE tickers, and detail intent."""
    q = (question or "").strip()
    low = q.lower()

    # Capital extraction: "10k", "₹10,000", "25000 capital", "1 lakh", "1L"
    capital = float(default_capital)
    m_lakh = re.search(r"(\d+(?:\.\d+)?)\s*(?:lakh|lac|l\b)", low)
    m_k = re.search(r"(?:₹|rs\.?\s*)?(\d+(?:\.\d+)?)\s*k\b", low)
    m_num = re.search(r"(?:capital|budget|with|have|invest|rs\.?|₹)\s*[:=]?\s*(?:₹|rs\.?)?\s*([\d,]{3,9})", low)
    if m_lakh:
        capital = max(1000.0, float(m_lakh.group(1)) * 100_000.0)
    elif m_k:
        capital = max(1000.0, float(m_k.group(1)) * 1000.0)
    elif m_num:
        capital = max(1000.0, float(m_num.group(1).replace(",", "")))

    # Max stock price filter: "under 300", "less than 500", "below 200", "< 400"
    min_floor = float(settings.trading.MIN_STOCK_PRICE_INR)
    max_price = max(min_floor, float(default_max_price))
    m_px = re.search(r"(?:under|below|less\s*than|within|max\s*price|<|<=)\s*(?:₹|rs\.?)?\s*(\d{2,4})", low)
    if m_px:
        max_price = max(min_floor, float(m_px.group(1)))
    elif any(w in low for w in ("all stocks", "any price", "high price", "bluechip")):
        max_price = 50_000.0

    # Time extraction: "9:24 am", "09:15", "2:50 pm", "15:12"
    query_hhmm: Optional[str] = None
    m_t = re.search(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm)?\b", low)
    if m_t:
        hr = int(m_t.group(1))
        mn = int(m_t.group(2))
        ampm = (m_t.group(3) or "").lower()
        if ampm == "pm" and hr < 12:
            hr += 12
        elif ampm == "am" and hr == 12:
            hr = 0
        if 0 <= hr <= 23 and 0 <= mn <= 59:
            query_hhmm = f"{hr:02d}:{mn:02d}"

    # Match known symbols + aliases + arbitrary NSE tickers mentioned after stock cues or in uppercase
    up = re.sub(r"[^A-Z0-9&\-\s]", " ", q.upper())
    padded = f" {up} "
    symbols: List[str] = [s for s in KNOWN_SYMBOLS if f" {s} " in padded]
    for alias, sym in {**SYMBOL_ALIASES, **_EXTRA_ALIASES}.items():
        if f" {alias} " in padded and sym not in symbols:
            symbols.append(sym)
    # Any explicit ticker-style uppercase token (e.g. "IRCTC", "M&M", "BAJAJ-AUTO") or after buy/sell/check/about
    for m_tok in re.finditer(r"(?:^|\s)([A-Z][A-Z0-9&-]{2,14})(?=\s|$)", q):
        tok = m_tok.group(1).replace(".NS", "")
        if tok not in _TICKER_STOPWORDS and tok not in symbols:
            symbols.append(tok)
    for m_cue in re.finditer(
        r"\b(?:buy|sell|short|check|analy[sz]e|about|compare|vs|price\s+of|news\s+(?:on|for|about)|target\s+(?:of|for))\s+([A-Za-z][A-Za-z0-9&-]{2,14})\b",
        low,
    ):
        tok = m_cue.group(1).upper().replace(".NS", "")
        if tok not in _TICKER_STOPWORDS and tok not in symbols:
            symbols.append(tok)

    # Progressive disclosure: minimal by default unless user asks for details
    more_info = any(
        kw in low
        for kw in (
            "more", "detail", "explain", "why", "reason", "smc", "indicator", "vwap",
            "rsi", "ema", "macd", "pattern", "news", "charge", "tax", "brokerage",
            "invalidation", "full", "breakdown", "deep",
        )
    )

    return {
        "capital_inr": round(capital, 2),
        "max_price": round(max_price, 2),
        "query_hhmm": query_hhmm,
        "symbols": symbols[:4],
        "more_info": more_info,
    }


def evaluate_nse_window(
    hhmm: str,
    now_ist: Optional[datetime.datetime] = None,
) -> Tuple[str, bool, str]:
    """Returns (status_code, entry_allowed, guidance_note) using the central NSE market calendar."""
    base_dt = to_ist(now_ist, tz_info=IST_TZ)
    target_dt = base_dt
    raw_hhmm = str(hhmm or "").strip()
    if ":" in raw_hhmm:
        parts = raw_hhmm.split(":")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            h, m = int(parts[0]), int(parts[1])
            if 0 <= h <= 23 and 0 <= m <= 59:
                target_dt = base_dt.replace(hour=h, minute=m, second=0, microsecond=0)

    cal_st = default_market_calendar.evaluate_exchange("NSE", now=target_dt)
    sess = cal_st.get("session") or {}
    return (
        str(sess.get("window_status") or "MARKET_CLOSED"),
        bool(sess.get("entry_allowed", False)),
        str(sess.get("guidance") or cal_st.get("status_label") or "Market status unavailable."),
    )


class AssistantAdvisorAgent(BaseAgent):
    agent_name = "assistant_advisor"

    def __init__(self, storage: Optional[AssistantStorage] = None):
        super().__init__(storage=storage)

    def build_affordable_rally_picks(
        self,
        scanner_stocks: List[Dict[str, Any]],
        capital_inr: Optional[float] = None,
        max_price: Optional[float] = None,
        top_n: int = 5,
        leverage_x: float = 5.0,
        aiml_by_symbol: Optional[Dict[str, Dict[str, Any]]] = None,
        min_price: Optional[float] = None,
        validated_signals: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Selects non-penny NSE Cash candidates >= min_price (default ₹90) and <= max_price (default ₹500),
        computes BOTH 5x MIS Buying Power qty/profit AND 1% Risk Cap qty, blends 5m AI/ML probability,
        and sorts ASCENDING by LTP.
        """
        cap = float(capital_inr or settings.trading.ASSISTANT_DEFAULT_CAPITAL_INR)
        lev = max(1.0, float(leverage_x or settings.trading.INTRADAY_LEVERAGE_X))
        buying_power = round(cap * lev, 2)
        floor = float(settings.trading.MIN_STOCK_PRICE_INR if min_price is None else min_price)
        ceiling = max(floor, float(max_price or settings.trading.MAX_AFFORDABLE_PICK_PRICE))
        risk_budget = cap * (settings.trading.MAX_RISK_PER_TRADE_PCT / 100.0)

        eligible = [s for s in (scanner_stocks or []) if floor <= float(s.get("ltp") or 0.0) <= min(ceiling, buying_power)]
        if not eligible and scanner_stocks and validated_signals is None:
            eligible = [s for s in scanner_stocks if floor <= float(s.get("ltp") or 0.0) <= buying_power]

        aiml_map = aiml_by_symbol or {}
        validated_map = validated_signals or {}
        if validated_signals is not None:
            eligible = [s for s in eligible if s.get("symbol") in validated_map]
        scored: List[Dict[str, Any]] = []
        for s in eligible:
            ltp = float(s.get("ltp") or 0.0)
            if ltp <= 0:
                continue
            freshness = str(s.get("freshness") or s.get("data_freshness") or "DELAYED").upper()
            if freshness in ("MISSING", "INVALID"):
                continue
            atr = max(0.25, float(s.get("atr_14") or max(0.5, ltp * 0.015)))
            atr_pct = float(s.get("atr_pct") or ((atr / ltp) * 100.0 if ltp > 0 else 0.0))
            if atr_pct > 9.0:
                continue  # Reject excessive volatility spikes
            vol_surge = float(s.get("vol_surge") or 1.0)
            if "vol_surge" in s and vol_surge < 0.45:
                continue  # Reject poor liquidity candidates
            pct = float(s.get("pct_change") or 0.0)
            upside_pct = float(s.get("upside_pct") or 0.0)
            rsi = float(s.get("rsi_14") or 50.0)

            ml_info = aiml_map.get(s["symbol"]) or {}
            ml_dir = str(ml_info.get("ml_direction") or "").upper()
            ml_bull = float(ml_info.get("ml_bull_prob") or 50.0)
            ml_bear = float(ml_info.get("ml_bear_prob") or 50.0)
            ml_prob = round(max(ml_bull, ml_bear), 1) if ml_info else None
            ml_regime = ml_info.get("regime") or "MOMENTUM_SCAN"

            validated = validated_map.get(s["symbol"])
            if validated:
                direction = "BUY" if str(validated["direction"]).upper() == "LONG" else "SELL"
            else:
                bias = str(s.get("bias") or ("BULLISH" if pct >= 0 else "BEARISH")).upper()
                if ml_dir in ("LONG", "SHORT") and (ml_prob or 0.0) >= 60.0:
                    direction = "BUY" if ml_dir == "LONG" else "SELL"
                else:
                    direction = "BUY" if bias != "BEARISH" else "SELL"

            # Alert path reuses exact validated Confluence prices; research callers retain ATR scenarios.
            risk_dist = round(max(0.2, 0.85 * atr), 2)
            if validated:
                entry = round(float(validated["entry"]), 2)
                sl = round(float(validated["sl"]), 2)
                t1 = round(float(validated["t1"]), 2)
                t2 = round(float(validated.get("t2") or t1), 2)
                actual_risk = (entry - sl) if direction == "BUY" else (sl - entry)
            elif direction == "BUY":
                entry = round(ltp, 2)
                sl = round(max(0.5, entry - risk_dist), 2)
                actual_risk = max(0.15, entry - sl)
                t1 = round(entry + max(1.85 * atr, 2.15 * actual_risk), 2)
                t2 = round(entry + max(2.85 * atr, 3.20 * actual_risk), 2)
            elif direction == "SELL":
                entry = round(ltp, 2)
                sl = round(entry + risk_dist, 2)
                actual_risk = max(0.15, sl - entry)
                t1 = round(max(0.5, entry - max(1.85 * atr, 2.15 * actual_risk)), 2)
                t2 = round(max(0.5, entry - max(2.85 * atr, 3.20 * actual_risk)), 2)

            rr = round(abs(t1 - entry) / max(0.05, actual_risk), 2)
            if rr + 1e-6 < settings.trading.MIN_PLANNER_RR:
                continue
            if direction == "BUY" and not (0 < sl < entry < t1 <= t2):
                continue
            if direction == "SELL" and not (0 < t2 <= t1 < entry < sl):
                continue

            max_5x_qty = int(buying_power // max(0.5, entry))
            if max_5x_qty < 1:
                continue
            max_cash_qty = max(1, int(cap // max(0.5, entry)))
            qty_1pct = max(1, int(risk_budget // max(0.1, actual_risk)))
            qty = min(qty_1pct, max_cash_qty)

            charges_1pct = compute_nse_cash_intraday_charges(entry, t1, qty)["total"]
            charges_5x = compute_nse_cash_intraday_charges(entry, t1, max_5x_qty)["total"]
            gross_profit_1pct = abs(t1 - entry) * qty
            cost_pct = round((charges_1pct / max(0.01, gross_profit_1pct)) * 100.0, 2)
            est_profit_5x = round(max(0.0, abs(t1 - entry) * max_5x_qty - charges_5x), 2)
            risk_5x_inr = round(actual_risk * max_5x_qty, 2)

            low_price_rally_bonus = 10.0 if 90.0 <= ltp <= 250.0 else (5.0 if ltp <= 400.0 else 0.0)
            ml_bonus = ((ml_prob - 50.0) * 0.45) if ml_prob is not None else 0.0
            rally_score = (
                atr_pct * 20.0
                + min(4.0, vol_surge) * 18.0
                + abs(pct) * 8.0
                + max(0.0, upside_pct) * 6.0
                + low_price_rally_bonus
                + ml_bonus
                + (8.0 if "BREAKOUT" in str(s.get("setup", "")) or "UPCOMING" in str(s.get("setup", "")) else 0.0)
                - (8.0 if cost_pct > settings.trading.MAX_COST_PCT_OF_PROFIT else 0.0)
            )
            conf = int(min(95, max(45, 42 + rally_score * 0.45)))

            scored.append({
                "symbol": s["symbol"],
                "name": s.get("name", s["symbol"]),
                "sector": s.get("sector", "NSE"),
                "ltp": round(ltp, 2),
                "pct_change": round(pct, 2),
                "direction": direction,
                "direction_label": "LONG" if direction == "BUY" else "SHORT",
                "timeframe": str((validated or {}).get("timeframe") or s.get("timeframe") or "15m"),
                "setup": s.get("setup", "MOMENTUM"),
                "market_regime": ml_regime,
                "supporting_agents": (validated or {}).get("supporting_agents") or ["technical", "aiml", "risk"],
                "data_timestamp": s.get("updated_ist") or datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
                "freshness": freshness,
                "reason": (
                    f"{'Bullish' if direction == 'BUY' else 'Bearish'} {s.get('setup', 'MOMENTUM')} "
                    f"(RelVol {vol_surge:.2f}x, RSI {rsi:.1f}, ATR {atr_pct:.2f}%)"
                ),
                "entry": entry,
                "sl": sl,
                "t1": t1,
                "t2": t2,
                "rr": rr,
                "qty": qty,
                "qty_5x": max_5x_qty,
                "leverage_x": lev,
                "buying_power_inr": buying_power,
                "est_profit_5x_inr": est_profit_5x,
                "risk_5x_inr": risk_5x_inr,
                "capital_used": round(qty * entry, 2),
                "risk_inr": round(qty * actual_risk, 2),
                "charges_inr": charges_1pct,
                "charges_5x_inr": charges_5x,
                "cost_pct_of_profit": cost_pct,
                "atr_14": round(atr, 2),
                "atr_pct": round(atr_pct, 2),
                "vol_surge": round(vol_surge, 2),
                "rsi_14": round(rsi, 1),
                "ml_prob": ml_prob,
                "ml_regime": ml_regime,
                "pivot": s.get("pivot"),
                "r1": s.get("r1"),
                "s1": s.get("s1"),
                "exit_time": f"{settings.trading.FORCE_EXIT_ALERT_TIME} IST",
                "invalidation": (
                    f"Exit immediately if 5m closes {'below' if direction == 'BUY' else 'above'} ₹{sl:.2f} "
                    f"or {s.get('symbol')} loses VWAP / reverses structure."
                ),
                "confidence": conf,
                "rally_score": round(rally_score, 2),
            })

        # Select top N highest single-day 5x rally potential, then sort strictly ASCENDING by price
        scored.sort(key=lambda x: (x["rally_score"], x["est_profit_5x_inr"]), reverse=True)
        top_picks = scored[: max(1, min(top_n, 8))]
        top_picks.sort(key=lambda x: x["ltp"])
        for i, p in enumerate(top_picks, 1):
            p["rank"] = i
        return top_picks

    def format_daily_0910_alert(
        self,
        picks: List[Dict[str, Any]],
        capital_inr: float,
        max_price: float = 500.0,
        detailed: bool = False,
        leverage_x: float = 5.0,
    ) -> str:
        """Simple, direct action notification: BUY/SELL, Target, SL, and Exit time (stocks >= ₹90)."""
        min_px = float(settings.trading.MIN_STOCK_PRICE_INR)
        if not picks:
            ts_now = datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
            return "\n".join([
                "📊 DHANVIX — TOP OPPORTUNITIES",
                f"• Checked: {ts_now}",
                f"• Filter: Cash Equities ₹{min_px:.0f}–₹{max_price:,.0f}",
                "• Status: No setups passed Risk/Reward & Target/SL checks right now.",
                "• Monitoring: Live 5m/15m scanner continues watching active breakouts.",
            ])

        buying_power = capital_inr * max(1.0, leverage_x)
        ts_now = datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
        lines = [
            f"📊 DHANVIX — TOP {len(picks)} OPPORTUNITIES",
            f"• Capital: ₹{capital_inr:,.0f} ({leverage_x:.0f}x ₹{buying_power:,.0f}) | Min Price: ₹{min_px:.0f}",
            f"• Updated: {ts_now}",
            "",
        ]
        for p in picks:
            dir_lbl = "LONG" if str(p.get("direction", "BUY")).upper() in ("BUY", "LONG") else "SHORT"
            lines.extend([
                f"{p['rank']}. {p['symbol']}",
                f"• Direction: {dir_lbl}",
                f"• Current Price: ₹{p['ltp']:.2f}",
                f"• Entry: ₹{p['entry']:.2f}",
                f"• Stop Loss: ₹{p['sl']:.2f}",
                f"• Target 1: ₹{p['t1']:.2f}",
                f"• Target 2: ₹{p['t2']:.2f}",
                f"• Risk/Reward: 1:{p.get('rr', '-')}",
                f"• Conviction: {p.get('confidence', '-')}%",
                f"• Timeframe: {p.get('timeframe', '15m')}",
                f"• Qty ({leverage_x:.0f}x / 1%): {p.get('qty_5x', p['qty'])} / {p['qty']} sh",
                f"• Reason: {p.get('reason') or p.get('setup', 'Aligned multi-agent structure')}",
                "",
            ])
        lines.append("Reply 'I bought <STOCK>' or 'I shorted <STOCK>' for live monitoring.")
        return "\n".join(lines)

    def format_5m_telegram_pulse(
        self,
        picks: List[Dict[str, Any]],
        active_analysis: Dict[str, Any],
        capital_inr: float,
        leverage_x: float = 5.0,
    ) -> str:
        """Clean bullet-point 5m automatic Telegram + ntfy update."""
        ts_ist = (active_analysis or {}).get("updated_ist") or datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
        bp = capital_inr * max(1.0, leverage_x)
        min_px = float(settings.trading.MIN_STOCK_PRICE_INR)

        lines = [
            f"📊 DHANVIX — 5m OPPORTUNITIES ({ts_ist})",
            f"• Capital: ₹{capital_inr:,.0f} ({leverage_x:.0f}x ₹{bp:,.0f}) | Non-Penny ≥ ₹{min_px:.0f}",
            "",
        ]
        if picks:
            for p in picks[:3]:
                dir_lbl = "LONG" if str(p.get("direction", "BUY")).upper() in ("BUY", "LONG") else "SHORT"
                lines.extend([
                    f"{p['rank']}. {p['symbol']}",
                    f"• Direction: {dir_lbl}",
                    f"• Current Price: ₹{p.get('ltp', p['entry']):.2f}",
                    f"• Entry: ₹{p['entry']:.2f}",
                    f"• Stop Loss: ₹{p['sl']:.2f}",
                    f"• Target 1: ₹{p['t1']:.2f}",
                    f"• Target 2: ₹{p.get('t2', p['t1']):.2f}",
                    f"• Qty ({leverage_x:.0f}x): {p.get('qty_5x', p['qty'])} sh",
                    "",
                ])
        else:
            lines.append(f"• Status: No clean setups ≥ ₹{min_px:.0f} with safe R:R right now.")
        lines.append("Reply 'I bought <SYMBOL>' or 'I shorted <SYMBOL>' for live monitoring.")
        return "\n".join(lines)

    def _get_genai_client(self, api_key: str):
        cached_key = getattr(self, "_genai_api_key", None)
        cached_client = getattr(self, "_genai_client", None)
        if cached_client is not None and cached_key == api_key:
            return cached_client
        # http_options.timeout is in MILLISECONDS; retry attempts=1 avoids slow stalls before local quant fallback
        client = genai.Client(
            api_key=api_key,
            http_options={"timeout": 8_000, "retry_options": {"attempts": 1}},
        )
        self._genai_api_key = api_key
        self._genai_client = client
        return client

    def _call_gemini(self, prompt_context: str, question: str, more_info: bool) -> Optional[str]:
        api_key = (settings.ai.GEMINI_API_KEY or "").strip()
        if not api_key or genai is None:
            return None
        style = (
            "Give a thorough breakdown covering Technicals (VWAP/EMA/RSI/MACD/ATR), Patterns, SMC zones, News, Charges, and exact invalidation rules."
            if more_info
            else "Keep the response MINIMAL, clean, and scannable in bullet points: Symbol, Price (ascending order), BUY/SELL, Entry, SL, T1/T2, R:R, Qty for user's capital, and Exit time. End with one line: 'Ask MORE INFO <SYMBOL> for full technical/SMC breakdown.'"
        )
        system_inst = (
            "You are DHANVIX AI, an intraday NSE cash-equity decision-support assistant (NO F&O, decision-support only). "
            "Use ONLY the exact live prices, indicators, picks, and RiskAgent calculations provided in the JSON context. Never invent prices or tickers. "
            f"{style}"
        )
        try:
            client = self._get_genai_client(api_key)
            interaction = client.interactions.create(
                model=settings.ai.GEMINI_MODEL or "gemini-4-hydrogen",
                system_instruction=system_inst,
                input=f"LIVE_CONTEXT:\n{prompt_context}\n\nUSER_QUESTION: {question}",
                store=False,
                timeout=7.5,
            )
            txt = getattr(interaction, "output_text", None)
            if not (txt and str(txt).strip()):
                for step in reversed(getattr(interaction, "steps", None) or []):
                    val = getattr(step, "text", None) or getattr(step, "content", None)
                    if isinstance(val, str) and val.strip():
                        txt = val
                        break
            if txt and str(txt).strip():
                return str(txt).strip()
        except Exception as exc:
            logger.warning(f"Gemini interaction fallback to local quant response: {exc}")
        return None

    def _detect_intent(self, question: str, symbols: List[str]) -> str:
        low = (question or "").lower()
        if any(k in low for k in ("news", "headline", "catalyst", "announcement", "filings", "why falling", "why rising")):
            return "compare" if len(symbols) >= 2 else ("stock_news" if symbols else "news")
        if len(symbols) >= 2 and any(k in low for k in ("compare", "vs", "or ", "better", "between")):
            return "compare"
        if symbols:
            return "stock"
        if any(k in low for k in ("sector", "gainer", "loser", "top mover", "volume", "trending", "upcoming", "strong", "weak")):
            return "screener"
        if any(k in low for k in ("agent", "what are they doing", "pipeline", "log")):
            return "agents"
        if any(k in low for k in ("risk", "veto", "block", "daily loss", "cap", "window", "market open", "market closed", "time")):
            return "risk"
        if any(k in low for k in ("planner", "watchlist", "09:15", "gap check", "tomorrow", "next day")):
            return "planner"
        if any(k in low for k in ("backtest", "win rate", "journal", "strategy")):
            return "backtest"
        if any(k in low for k in ("what is", "explain", "how does", "how to", "formula", "meaning", "iphone", "ntfy", "telegram", "render", "help")):
            if not any(k in low for k in ("which stock", "pick", "buy", "sell", "intraday stock", "10k")):
                return "concept"
        if any(k in low for k in ("buy", "sell", "pick", "stock", "trade", "entry", "target", "sl", "more info", "intraday", "capital", "09:10", "9:24")):
            return "picks"
        return "general"

    def _summarize_stock_analysis(self, sym: str, bundle: Dict[str, Any], cap: float, more_info: bool, live_news: List[Dict[str, Any]]) -> str:
        ind = bundle.get("indicators") or {}
        dec = bundle.get("decision") or {}
        ltp = float(ind.get("ltp") or dec.get("entry") or 0.0)
        direction = dec.get("direction") if dec.get("signal_active") else (dec.get("candidate_direction") or "NEUTRAL")
        entry = float(dec.get("entry") or ltp)
        sl = float(dec.get("sl") or 0.0)
        t1 = float(dec.get("t1") or 0.0)
        t2 = float(dec.get("t2") or 0.0)
        rr = float(dec.get("rr") or 0.0)
        risk_sh = max(0.05, abs(entry - sl)) if sl else max(0.5, entry * 0.01)
        qty_cap = min(max(1, int((cap * (settings.trading.MAX_RISK_PER_TRADE_PCT / 100.0)) // risk_sh)), max(1, int(cap // max(1.0, entry))))
        status_note = "SIGNAL ACTIVE" if dec.get("signal_active") else ("BT DISABLED" if dec.get("strategy_disabled") else ("RISK VETOED" if (dec.get("risk_vetoes") or []) else "WAIT (<4/6)"))
        out = [
            f"{sym} · LTP ₹{ltp:.2f} | {direction} [{status_note}] | Conf {bundle.get('confidence', 0)}% ({dec.get('agreeing_factors', 0)}/6)",
            f"Entry ₹{entry:.2f} | SL ₹{sl:.2f} | T1 ₹{t1:.2f} | T2 ₹{t2:.2f} | R:R 1:{rr:.2f} | Qty {qty_cap} (for ₹{cap:,.0f}) | Exit 15:10 IST",
        ]
        if more_info:
            pats = ", ".join(p.get("name", "") for p in (bundle.get("patterns") or [])[:4]) or "None"
            smcs = ", ".join(
                f"{z.get('kind')} {z.get('direction')} {float(z.get('low') or 0):.2f}-{float(z.get('high') or 0):.2f}"
                for z in (bundle.get("smc_zones") or [])[:4]
            ) or "Neutral"
            chg = compute_nse_cash_intraday_charges(entry, t1 or entry, qty_cap)["total"]
            out.append(f"Tech: VWAP ₹{ind.get('vwap', '—')} · EMA9/21/50 {ind.get('ema9', '—')}/{ind.get('ema21', '—')}/{ind.get('ema50', '—')} · RSI {ind.get('rsi', '—')} · ATR ₹{ind.get('atr', '—')} · RelVol {ind.get('rel_volume', '—')}x")
            out.append(f"Patterns: {pats} | SMC: {smcs} | Est Charges: ₹{chg:.2f}")
            for r in (bundle.get("reasons") or [])[:3]:
                out.append(f" - {r}")
        matching_news = [n for n in live_news if sym in (n.get("tickers") or []) or sym.lower() in str(n.get("title", "")).lower()]
        if matching_news:
            out.append(f"News: [{matching_news[0].get('sentiment', 'NEUTRAL')}] {matching_news[0].get('title', '')[:110]}")
        return "\n".join(out)

    def _answer_open_quant_query(
        self,
        question: str,
        intent: str,
        parsed: Dict[str, Any],
        win_code: str,
        win_note: str,
        hhmm: str,
        cap: float,
        max_px: float,
        more_info: bool,
        picks: List[Dict[str, Any]],
        analyzed_symbols: Dict[str, Dict[str, Any]],
        state: Dict[str, Any],
        compact_ctx: Dict[str, Any],
    ) -> str:
        live_news = state.get("news") or []
        stocks = (state.get("scanner") or {}).get("stocks") or []
        updated_stamp = state.get("updated_ist") or f"{hhmm} IST"
        header = f"[LIVE SYNC {updated_stamp} · {win_code}]"

        if intent in ("stock", "compare", "stock_news") and analyzed_symbols:
            blocks = [header]
            for sym, bundle in analyzed_symbols.items():
                if bundle.get("error"):
                    blocks.append(f"{sym}: {bundle['error']}")
                else:
                    blocks.append(self._summarize_stock_analysis(sym, bundle, cap, more_info or intent == "compare", live_news))
            if not more_info and intent == "stock":
                blocks.append(f"Ask 'more info {next(iter(analyzed_symbols))}' for VWAP/EMA/RSI/Patterns/SMC & charges.")
            blocks.append("Decision-support only. Not financial advice.")
            return "\n\n".join(blocks)

        if intent == "news":
            lines = [header, "Latest Live RSS & NSE Corporate Headlines:", ""]
            if live_news:
                for n in live_news[: (8 if more_info else 5)]:
                    tkrs = ", ".join(n.get("tickers") or []) or "MARKET"
                    lines.append(f"- [{n.get('sentiment', 'NEUTRAL')} {n.get('strength', 1)}/5] ({tkrs}) {n.get('title', '')}")
            else:
                lines.append("No live news items returned yet.")
            lines.append("Decision-support only. Not financial advice.")
            return "\n".join(lines)

        if intent == "screener":
            by_sec: Dict[str, List[float]] = {}
            for s in stocks:
                sec = s.get("sector") or "NSE"
                by_sec.setdefault(sec, []).append(float(s.get("pct_change") or 0.0))
            sec_rank = sorted(((sec, sum(v) / len(v)) for sec, v in by_sec.items()), key=lambda x: x[1], reverse=True)
            gainers = sorted(stocks, key=lambda x: float(x.get("pct_change") or 0.0), reverse=True)[:4]
            losers = sorted(stocks, key=lambda x: float(x.get("pct_change") or 0.0))[:4]
            trending = (state.get("trending_picks") or [])[:5]
            lines = [header, "Live Market Breadth & Trending Stocks:", ""]
            if sec_rank:
                lines.append("Strongest Sectors: " + " | ".join(f"{sec} {avg:+.2f}%" for sec, avg in sec_rank[:4]))
            if trending:
                lines.append("Top Trending Setups: " + " | ".join(f"{t['symbol']} {t['direction']} ₹{t['ltp']} ({t['confidence']}%)" for t in trending))
            if gainers:
                lines.append("Top Gainers: " + " | ".join(f"{g['symbol']} {g['pct_change']:+.2f}% (Vol {g['vol_surge']}x)" for g in gainers))
            if losers:
                lines.append("Top Weak/Short Candidates: " + " | ".join(f"{l['symbol']} {l['pct_change']:+.2f}% (Vol {l['vol_surge']}x)" for l in losers))
            lines.append("Ask about any symbol name (e.g. 'check IRCTC' or 'should I buy SUZLON') for Entry/SL/Targets.")
            return "\n".join(lines)

        if intent == "agents":
            dirs = state.get("agents_directory") or []
            lines = [header, f"Live 9-Agent Pipeline ({len(dirs)} active modules):", ""]
            for ag in dirs:
                lines.append(f"- {ag['label']} [{ag['state']}]: {ag.get('currently_doing') or ag.get('summary')}")
            return "\n".join(lines)

        if intent == "risk":
            rb = state.get("risk_banner") or {}
            vetoes = rb.get("active_vetoes") or []
            lines = [
                header,
                f"Window Status: {win_note}",
                f"Rules: Max {rb.get('max_risk_per_trade_pct', 1.0)}% risk (₹{rb.get('risk_budget_per_trade_inr', 1000):,.0f}) | Max {rb.get('max_trades_per_day', 3)} signals/day | Daily Loss Cap ₹{rb.get('daily_loss_cap_inr', -2500)} | Exit Guard 15:10 IST",
                f"Active Symbol Vetoes: {'; '.join(vetoes) if vetoes else 'None'}",
            ]
            return "\n".join(lines)

        if intent == "planner":
            wl_items = (state.get("watchlist") or {}).get("items") or []
            lines = [header, f"Planner Top-5 Watchlist ({len(wl_items)} setups):", ""]
            for w in wl_items[:5]:
                lines.append(f"#{w['rank']} {w['symbol']} {w['bias']} | Entry ₹{w['entry_zone_low']}–{w['entry_zone_high']} | SL ₹{w['stop_loss']} | T1 ₹{w['target_1']} (1:{w['risk_reward']}) | Gap: {w.get('gap_status', 'PENDING_0915')}")
            if not wl_items:
                lines.append("No planner setups saved yet — click PLAN TOP 5 to run right now.")
            return "\n".join(lines)

        if intent == "backtest":
            sb = state.get("scoreboard") or []
            lines = [header, "6–12M Historical Strategy Scoreboard:", ""]
            for st_row in sb:
                status = "DISABLED" if st_row.get("auto_disabled") else "ACTIVE"
                lines.append(f"- {st_row.get('strategy')}: Win {st_row.get('win_rate_pct')}% | AvgR {st_row.get('avg_r')}R | MaxDD {st_row.get('max_drawdown_pct')}% [{status}]")
            if not sb:
                lines.append("Backtest not run yet — click RUN BACKTEST in Journal tab.")
            return "\n".join(lines)

        if intent == "concept":
            risk_1pct = cap * (settings.trading.MAX_RISK_PER_TRADE_PCT / 100.0)
            return "\n".join([
                header,
                f"NSE-QUANT Intraday Guide (Capital ₹{cap:,.0f}):",
                f"- Position Sizing Formula: Qty = min(floor({settings.trading.MAX_RISK_PER_TRADE_PCT:g}% Risk ₹{risk_1pct:,.0f} / |Entry - SL|), floor(Capital ₹{cap:,.0f} / Entry)).",
                f"- Key Indicators: VWAP = intraday institutional fair price; SMC Order Block / FVG = institutional supply/demand imbalances; R:R >= 1:{settings.trading.MIN_PLANNER_RR:g} enforces reward >= {settings.trading.MIN_PLANNER_RR:g}x risk.",
                "- Hard Timing Rules: Skip 09:15–09:20 opening noise, verify 09:15 gap, allow entries 09:20–14:45 IST, force square-off before 15:10 IST.",
                "- iPhone Live Alerts: Set NTFY_TOPIC + GEMINI_API_KEY + TELEGRAM_BOT_TOKEN on Render for live push & unrestricted Gemini 4 chat.",
            ])

        if intent == "general":
            top_t = (state.get("trending_picks") or picks)[:3]
            snap = " | ".join(f"{t['symbol']} ₹{t['ltp']} ({t['direction']} {t['confidence']}%)" for t in top_t) or "Syncing"
            lines = [
                header,
                f"Live Snapshot: {win_note}",
                f"Top Trending Right Now: {snap}",
                "",
                "Ask me any live NSE question such as:",
                "- 'should I buy IRCTC with 20k?' or 'compare SUZLON and IDEA'",
                "- 'latest news' or 'news on TATASTEEL'",
                "- 'which sector is strongest?' or 'what are the agents doing?'",
                "- 'now 9:24 am 10k capital which stock to buy intraday entry target sl'",
            ]
            if not (settings.ai.GEMINI_API_KEY or "").strip():
                lines.append("(Note: running live real-time Quant Engine; add GEMINI_API_KEY in .env/Render for Gemini 4 free-form answers.)")
            return "\n".join(lines)

        # Default "picks" flow (non-penny >=90 to max_px ascending)
        min_px = float(settings.trading.MIN_STOCK_PRICE_INR)
        lines = [
            f"[{hhmm} IST · {win_code}] {win_note}",
            f"Capital: ₹{cap:,.0f} (5x BP ₹{cap * 5:,.0f}) · Stocks ₹{min_px:.0f}–₹{max_px:.0f} · Updated {updated_stamp}:",
            "",
        ]
        if picks:
            for p in picks:
                lines.append(
                    f"{p['rank']}. {p['direction']} {p['symbol']} @ ₹{p['entry']:.2f} (LTP ₹{p['ltp']:.2f}) | "
                    f"Target ₹{p['t1']:.2f} (T2 ₹{p['t2']:.2f}) | SL ₹{p['sl']:.2f} | "
                    f"5xQty {p.get('qty_5x', p['qty'])}sh · Safe1% {p['qty']}sh | Exit {p['exit_time']}"
                )
                if more_info:
                    lines.append(
                        f"   -> {p['setup']} ({p['sector']}) · RelVol {p['vol_surge']}x · ATR ₹{p['atr_14']} ({p['atr_pct']}%) · "
                        f"Charges ₹{p['charges_inr']:.2f} ({p['cost_pct_of_profit']}%) · {p['invalidation']}"
                    )
        else:
            lines.append(f"No live non-penny stocks (₹{min_px:.0f}–₹{max_px:.0f}) currently meet R:R >= 1:{settings.trading.MIN_PLANNER_RR:g} criteria.")

        if more_info and compact_ctx.get("detailed_symbol"):
            ds = compact_ctx["detailed_symbol"]
            d_ind = ds["indicators"]
            d_dec = ds["decision"]
            lines.extend([
                "",
                f"--- FULL {ds['symbol']} BREAKDOWN ---",
                f"Tech: LTP ₹{d_ind.get('ltp')} · VWAP ₹{d_ind.get('vwap')} · EMA9/21/50 {d_ind.get('ema9')}/{d_ind.get('ema21')}/{d_ind.get('ema50')} · RSI {d_ind.get('rsi')} · RelVol {d_ind.get('rel_volume')}x",
                f"Patterns: {', '.join(ds['patterns']) or 'None'} | SMC: {', '.join(ds['smc_zones']) or 'Neutral'}",
                f"8-Agent Confluence: {d_dec.get('agreeing_factors')}/6 ({d_dec.get('candidate_direction') or d_dec.get('direction')}) · Est Charges ₹{d_dec.get('brokerage_taxes_inr')}",
            ])
        elif not more_info:
            lines.extend(["", "Ask MORE INFO, name any stock (e.g. 'buy DIXON?'), or ask about news/sectors/agents."])
        lines.append("Decision-support only. Not financial advice.")
        return "\n".join(lines)

    def answer_query(
        self,
        question: str,
        state: Dict[str, Any],
        symbol_analysis_fn=None,
        symbol_lookup_fn=None,
        capital_override: Optional[float] = None,
        max_price_override: Optional[float] = None,
        detailed_override: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Answers ANY live trading question using fresh scanner, chart/SMC analysis, news, and RiskAgent math."""
        parsed = parse_natural_query(
            question,
            default_capital=capital_override or settings.trading.ASSISTANT_DEFAULT_CAPITAL_INR,
            default_max_price=max_price_override or settings.trading.MAX_AFFORDABLE_PICK_PRICE,
        )
        cap = float(capital_override or parsed["capital_inr"])
        max_px = float(max_price_override or parsed["max_price"])
        more_info = bool(detailed_override) if detailed_override is not None else parsed["more_info"]

        now_ist = datetime.datetime.now(IST)
        hhmm = parsed["query_hhmm"] or now_ist.strftime("%H:%M")
        win_code, entry_ok, win_note = evaluate_nse_window(hhmm, now_ist=now_ist)

        stocks = (state.get("scanner") or {}).get("stocks") or []
        lev = float(capital_override and (state.get("daily_risk") or {}).get("leverage_x") or (state.get("daily_risk") or {}).get("leverage_x") or settings.trading.INTRADAY_LEVERAGE_X)
        aiml_by_sym = {t["symbol"]: {"ml_bull_prob": t.get("ml_prob", 50.0), "ml_direction": t.get("ml_direction"), "regime": t.get("ml_regime")} for t in (state.get("trending_picks") or []) if t.get("ml_prob")}
        picks = self.build_affordable_rally_picks(stocks, capital_inr=cap, max_price=max_px, top_n=5, leverage_x=lev, aiml_by_symbol=aiml_by_sym)

        analyzed_symbols: Dict[str, Dict[str, Any]] = {}
        valid_symbols: List[str] = []
        known_set = {s.get("symbol") for s in stocks} | KNOWN_SYMBOLS | get_nse_universe()["eq_set"]
        for raw_sym in parsed["symbols"]:
            sym = raw_sym.upper()
            is_known = sym in known_set
            if not is_known and symbol_lookup_fn is not None:
                try:
                    found = symbol_lookup_fn(sym)
                    is_known = bool(found)
                except Exception:
                    is_known = False
            if is_known:
                valid_symbols.append(sym)
                if symbol_analysis_fn is not None:
                    try:
                        analyzed_symbols[sym] = symbol_analysis_fn(sym)
                    except Exception:
                        pass
        parsed["symbols"] = valid_symbols

        focused_analysis = None
        if valid_symbols and valid_symbols[0] in analyzed_symbols:
            focused_analysis = analyzed_symbols[valid_symbols[0]]
        elif more_info:
            if picks and symbol_analysis_fn is not None:
                try:
                    focused_analysis = symbol_analysis_fn(picks[0]["symbol"])
                except Exception:
                    focused_analysis = state.get("analysis")
            if not focused_analysis or focused_analysis.get("error"):
                focused_analysis = state.get("analysis")

        intent = self._detect_intent(question, valid_symbols)

        compact_ctx = {
            "live_updated_ist": state.get("updated_ist"),
            "ist_time_evaluated": hhmm,
            "window_status": win_code,
            "entry_allowed": entry_ok,
            "window_note": win_note,
            "capital_inr": cap,
            "max_stock_price": max_px,
            "risk_per_trade_inr": round(cap * (settings.trading.MAX_RISK_PER_TRADE_PCT / 100.0), 2),
            "trending_picks": (state.get("trending_picks") or [])[:6],
            "top_picks_ascending_price": picks,
            "watchlist_top_5": (state.get("watchlist") or {}).get("items", [])[:5],
            "top_news": [
                {"title": n.get("title"), "sentiment": n.get("sentiment"), "tickers": n.get("tickers")}
                for n in (state.get("news") or [])[:8]
            ],
            "agents_summary": [
                {"agent": ag.get("label"), "state": ag.get("state"), "doing": ag.get("currently_doing")}
                for ag in (state.get("agents_directory") or [])
            ],
            "scoreboard": (state.get("scoreboard") or [])[:4],
        }
        if focused_analysis and not focused_analysis.get("error"):
            dec = focused_analysis.get("decision") or {}
            ind = focused_analysis.get("indicators") or {}
            compact_ctx["detailed_symbol"] = {
                "symbol": focused_analysis.get("symbol"),
                "indicators": {
                    k: ind.get(k)
                    for k in ("ltp", "vwap", "ema9", "ema21", "ema50", "rsi", "macd_hist", "atr", "rel_volume", "orb_low", "orb_high", "pdh", "pdl")
                },
                "patterns": [p.get("name") for p in (focused_analysis.get("patterns") or [])[:4]],
                "smc_zones": [
                    f"{z.get('kind')} {z.get('direction')} {float(z.get('low') or 0):.2f}-{float(z.get('high') or 0):.2f}"
                    for z in (focused_analysis.get("smc_zones") or [])[:4]
                ],
                "decision": {
                    k: dec.get(k)
                    for k in ("direction", "candidate_direction", "entry", "sl", "t1", "t2", "rr", "agreeing_factors", "brokerage_taxes_inr", "cost_pct_of_profit", "trailing_rules", "risk_vetoes")
                },
                "reasons": focused_analysis.get("reasons", [])[:6],
            }

        ai_text = self._call_gemini(json.dumps(compact_ctx, default=str), question, more_info)
        used_gemini = bool(ai_text)

        if not ai_text:
            ai_text = self._answer_open_quant_query(
                question=question,
                intent=intent,
                parsed=parsed,
                win_code=win_code,
                win_note=win_note,
                hhmm=hhmm,
                cap=cap,
                max_px=max_px,
                more_info=more_info,
                picks=picks,
                analyzed_symbols=analyzed_symbols,
                state=state,
                compact_ctx=compact_ctx,
            )

        return {
            "ok": True,
            "answer": ai_text,
            "intent": intent,
            "engine": settings.ai.GEMINI_MODEL if used_gemini else "LIVE_QUANT_ENGINE",
            "live_updated_ist": state.get("updated_ist"),
            "parsed": parsed,
            "window": {"code": win_code, "entry_allowed": entry_ok, "note": win_note, "hhmm_ist": hhmm},
            "picks": picks,
            "more_info": more_info,
        }

    def explain_grounded_forecast(
        self,
        symbol: str,
        timeframe: str,
        model_version: str,
        factual_summary: str,
        supporting: List[str],
        conflicting: List[str],
        invalidation: List[str],
        missing: List[str],
    ) -> str:
        """
        Optionally enrich stored numerical forecast evidence using the configured LLM.
        Never invent numbers, prices, indicators, or claims absent from input facts.
        """
        ctx = {
            "symbol": symbol,
            "timeframe": timeframe,
            "model_version": model_version,
            "factual_summary": factual_summary,
            "supporting_evidence": supporting[:5],
            "conflicting_evidence": conflicting[:5],
            "invalidation_conditions": invalidation[:4],
            "missing_or_unavailable": missing[:6],
            "rule": "STRICTLY summarize ONLY the supplied numbers & facts. Do NOT invent prices or trade calls.",
        }
        prompt = (
            "Write a concise 3-4 sentence evidence-first research note referencing model_version, "
            "supporting evidence, conflicting evidence, and invalidation conditions using ONLY the JSON values provided."
        )
        llm_txt = self._call_gemini(json.dumps(ctx, default=str), prompt, more_info=True)
        return llm_txt or factual_summary
