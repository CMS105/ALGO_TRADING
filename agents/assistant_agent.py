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
from core.models import AgentResult
from core.storage import AssistantStorage, IST

try:
    from google import genai
except Exception:
    genai = None  # type: ignore

KNOWN_SYMBOLS = {x["symbol"] for x in CASH_UNIVERSE}


def parse_natural_query(question: str, default_capital: float = 10_000.0, default_max_price: float = 500.0) -> Dict[str, Any]:
    """Extracts capital (e.g. '10k'), IST time (e.g. '9:24 am'), max price, tickers, and detail intent."""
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
    max_price = float(default_max_price)
    m_px = re.search(r"(?:under|below|less\s*than|within|max\s*price|<|<=)\s*(?:₹|rs\.?)?\s*(\d{2,4})", low)
    if m_px:
        max_price = max(50.0, float(m_px.group(1)))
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

    # Symbols mentioned
    up = re.sub(r"[^A-Z0-9&\s]", " ", q.upper())
    padded = f" {up} "
    symbols = [s for s in KNOWN_SYMBOLS if f" {s} " in padded]
    for alias, sym in SYMBOL_ALIASES.items():
        if alias in up and sym not in symbols:
            symbols.append(sym)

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


def evaluate_nse_window(hhmm: str) -> Tuple[str, bool, str]:
    """Returns (status_code, entry_allowed, guidance_note) for an HH:MM IST time."""
    if hhmm < "09:15":
        return "PRE_OPEN", False, "Pre-open before 09:15 IST: wait for 09:15 gap verification and avoid chasing opening 5m noise until 09:20 IST."
    if "09:15" <= hhmm < settings.trading.MARKET_OPEN_BLOCK_END:
        return "OPENING_5M_BLOCK", False, f"Time {hhmm} IST is in the 09:15–09:20 opening volatility block: wait until 09:20 IST for 1st 5m stabilization."
    if settings.trading.MARKET_OPEN_BLOCK_END <= hhmm < settings.trading.NO_NEW_ENTRY_AFTER:
        return "ACTIVE_INTRADAY", True, f"Time {hhmm} IST is inside the active intraday entry window (09:20–14:45 IST). Hard exit before 15:10 IST."
    if settings.trading.NO_NEW_ENTRY_AFTER <= hhmm < settings.trading.FORCE_EXIT_ALERT_TIME:
        return "POST_1445_BLOCK", False, f"Time {hhmm} IST is after 14:45 IST: no fresh intraday entries allowed; tighten stops before 15:10 IST exit."
    if settings.trading.FORCE_EXIT_ALERT_TIME <= hhmm <= "15:30":
        return "FORCE_EXIT_1510", False, f"Time {hhmm} IST >= 15:10 IST: close open MIS cash positions immediately before broker auto square-off."
    return "AFTER_HOURS", False, f"Market closed ({hhmm} IST): showing next-session setups grounded in latest closing bars (verify opening gap at 09:15 IST)."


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
    ) -> List[Dict[str, Any]]:
        """
        Selects high single-day movement NSE Cash candidates priced <= max_price (default ₹500),
        computes exact entry/SL/T1/T2/R:R/charges/qty for capital_inr, and sorts ASCENDING by LTP.
        """
        cap = float(capital_inr or settings.trading.ASSISTANT_DEFAULT_CAPITAL_INR)
        ceiling = float(max_price or settings.trading.MAX_AFFORDABLE_PICK_PRICE)
        risk_budget = cap * (settings.trading.MAX_RISK_PER_TRADE_PCT / 100.0)

        eligible = [s for s in (scanner_stocks or []) if 0 < float(s.get("ltp") or 0.0) <= min(ceiling, cap)]
        if not eligible and scanner_stocks:
            eligible = [s for s in scanner_stocks if 0 < float(s.get("ltp") or 0.0) <= cap]

        scored: List[Dict[str, Any]] = []
        for s in eligible:
            ltp = float(s.get("ltp") or 0.0)
            atr = max(0.25, float(s.get("atr_14") or max(0.5, ltp * 0.015)))
            atr_pct = float(s.get("atr_pct") or ((atr / ltp) * 100.0 if ltp > 0 else 0.0))
            vol_surge = float(s.get("vol_surge") or 1.0)
            pct = float(s.get("pct_change") or 0.0)
            upside_pct = float(s.get("upside_pct") or 0.0)
            rsi = float(s.get("rsi_14") or 50.0)

            bias = str(s.get("bias") or ("BULLISH" if pct >= 0 else "BEARISH")).upper()
            direction = "BUY" if bias != "BEARISH" else "SELL"

            # Entry, tight ATR-scaled SL, and guaranteed >= 1:2 R:R targets
            risk_dist = round(max(0.2, 0.85 * atr), 2)
            if direction == "BUY":
                entry = round(ltp, 2)
                sl = round(max(0.5, entry - risk_dist), 2)
                actual_risk = max(0.15, entry - sl)
                t1 = round(entry + max(1.85 * atr, 2.15 * actual_risk), 2)
                t2 = round(entry + max(2.85 * atr, 3.20 * actual_risk), 2)
            else:
                entry = round(ltp, 2)
                sl = round(entry + risk_dist, 2)
                actual_risk = max(0.15, sl - entry)
                t1 = round(max(0.5, entry - max(1.85 * atr, 2.15 * actual_risk)), 2)
                t2 = round(max(0.5, entry - max(2.85 * atr, 3.20 * actual_risk)), 2)

            rr = round(abs(t1 - entry) / max(0.05, actual_risk), 2)
            if rr < settings.trading.MIN_PLANNER_RR:
                continue

            max_cash_qty = int(cap // max(0.5, entry))
            qty_1pct = max(1, int(risk_budget // max(0.1, actual_risk))) if max_cash_qty >= 1 else 0
            qty = min(qty_1pct, max_cash_qty)
            if qty < 1:
                continue

            charges = compute_nse_cash_intraday_charges(entry, t1, qty)["total"]
            gross_profit = abs(t1 - entry) * qty
            cost_pct = round((charges / max(0.01, gross_profit)) * 100.0, 2)

            rally_score = (
                atr_pct * 20.0
                + min(4.0, vol_surge) * 18.0
                + abs(pct) * 8.0
                + max(0.0, upside_pct) * 6.0
                + (8.0 if "BREAKOUT" in str(s.get("setup", "")) or "UPCOMING" in str(s.get("setup", "")) else 0.0)
                - (8.0 if cost_pct > settings.trading.MAX_COST_PCT_OF_PROFIT else 0.0)
            )
            conf = int(min(94, max(45, 42 + rally_score * 0.45)))

            scored.append({
                "symbol": s["symbol"],
                "name": s.get("name", s["symbol"]),
                "sector": s.get("sector", "NSE"),
                "ltp": round(ltp, 2),
                "pct_change": round(pct, 2),
                "direction": direction,
                "setup": s.get("setup", "MOMENTUM"),
                "entry": entry,
                "sl": sl,
                "t1": t1,
                "t2": t2,
                "rr": rr,
                "qty": qty,
                "capital_used": round(qty * entry, 2),
                "risk_inr": round(qty * actual_risk, 2),
                "charges_inr": charges,
                "cost_pct_of_profit": cost_pct,
                "atr_14": round(atr, 2),
                "atr_pct": round(atr_pct, 2),
                "vol_surge": round(vol_surge, 2),
                "rsi_14": round(rsi, 1),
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

        # Select top N highest single-day rally potential, then sort strictly ASCENDING by price
        scored.sort(key=lambda x: (x["rally_score"], x["vol_surge"]), reverse=True)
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
    ) -> str:
        """Concise iPhone push digest sorted ascending by stock price (expanded when asked)."""
        if not picks:
            return f"NSE-QUANT 09:10 AM: No cash setups <= ₹{max_price:.0f} passed R:R >= 1:2 & Risk checks."

        lines = [
            f"NSE-QUANT TOP INTRADAY PICKS (Cap ₹{capital_inr:,.0f} · <=₹{max_price:.0f} Asc)",
            "Entry: Wait 09:20 IST after 09:15 gap check · Exit by 15:10 IST",
            "",
        ]
        for p in picks:
            head = (
                f"{p['rank']}. {p['symbol']} ₹{p['ltp']:.2f} | {p['direction']} | "
                f"Entry ₹{p['entry']:.2f} | SL ₹{p['sl']:.2f} | "
                f"T1 ₹{p['t1']:.2f} (1:{p['rr']}) | Qty {p['qty']} | Exit {p['exit_time']}"
            )
            lines.append(head)
            if detailed:
                lines.append(
                    f"   Setup: {p['setup']} ({p['sector']}) · Move {p['pct_change']:+.2f}% · "
                    f"RelVol {p['vol_surge']}x · ATR ₹{p['atr_14']} ({p['atr_pct']}%) · RSI {p['rsi_14']}\n"
                    f"   T2 ₹{p['t2']:.2f} · Cash Used ₹{p['capital_used']:,.0f} · Max Risk ₹{p['risk_inr']:.0f} · "
                    f"Charges ₹{p['charges_inr']:.2f} ({p['cost_pct_of_profit']}%)\n"
                    f"   Rule: {p['invalidation']}"
                )
        if not detailed:
            lines.append("")
            lines.append("Ask MORE INFO <SYMBOL> or chat with the AI Bot for full Tech/SMC/News analysis.")
        return "\n".join(lines)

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
            "You are NSE-QUANT AI, an intraday NSE cash-equity decision-support assistant (NO F&O, decision-support only). "
            "Use ONLY the exact live prices, indicators, picks, and RiskAgent calculations provided in the JSON context. Never invent prices or tickers. "
            f"{style}"
        )
        try:
            client = genai.Client(api_key=api_key)
            interaction = client.interactions.create(
                model=settings.ai.GEMINI_MODEL or "gemini-4-hydrogen",
                system_instruction=system_inst,
                input=f"LIVE_CONTEXT:\n{prompt_context}\n\nUSER_QUESTION: {question}",
                store=False,
            )
            txt = getattr(interaction, "output_text", None)
            if txt and txt.strip():
                return txt.strip()
        except Exception as exc:
            logger.warning(f"Gemini interaction fallback to local quant response: {exc}")
        return None

    def answer_query(
        self,
        question: str,
        state: Dict[str, Any],
        symbol_analysis_fn=None,
        capital_override: Optional[float] = None,
        max_price_override: Optional[float] = None,
        detailed_override: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Answers natural user queries using real scanner, confluence, news, and RiskAgent math."""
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
        win_code, entry_ok, win_note = evaluate_nse_window(hhmm)

        stocks = (state.get("scanner") or {}).get("stocks") or []
        picks = self.build_affordable_rally_picks(stocks, capital_inr=cap, max_price=max_px, top_n=5)

        focused_analysis = None
        if parsed["symbols"] and symbol_analysis_fn is not None:
            try:
                focused_analysis = symbol_analysis_fn(parsed["symbols"][0])
            except Exception:
                focused_analysis = state.get("analysis")
        elif more_info:
            if picks and symbol_analysis_fn is not None:
                try:
                    focused_analysis = symbol_analysis_fn(picks[0]["symbol"])
                except Exception:
                    focused_analysis = state.get("analysis")
            if not focused_analysis or focused_analysis.get("error"):
                focused_analysis = state.get("analysis")

        # Build concise JSON context strictly from observed real numbers
        compact_ctx = {
            "ist_time_evaluated": hhmm,
            "window_status": win_code,
            "entry_allowed": entry_ok,
            "window_note": win_note,
            "capital_inr": cap,
            "max_stock_price": max_px,
            "risk_per_trade_inr": round(cap * (settings.trading.MAX_RISK_PER_TRADE_PCT / 100.0), 2),
            "top_picks_ascending_price": picks,
            "watchlist_top_5": (state.get("watchlist") or {}).get("items", [])[:5],
            "top_news": [
                {"title": n.get("title"), "sentiment": n.get("sentiment"), "tickers": n.get("tickers")}
                for n in (state.get("news") or [])[:5]
            ],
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
            lines = [
                f"[{hhmm} IST · {win_code}] {win_note}",
                f"Capital: ₹{cap:,.0f} (1% Risk = ₹{compact_ctx['risk_per_trade_inr']:,.0f}) · Stocks <=₹{max_px:.0f} (Ascending Price):",
                "",
            ]
            if picks:
                for p in picks:
                    lines.append(
                        f"{p['rank']}. {p['symbol']} (₹{p['ltp']:.2f}) · {p['direction']} | "
                        f"Entry ₹{p['entry']:.2f} | SL ₹{p['sl']:.2f} | T1 ₹{p['t1']:.2f} | T2 ₹{p['t2']:.2f} | "
                        f"R:R 1:{p['rr']} | Qty {p['qty']} | Exit {p['exit_time']}"
                    )
                    if more_info:
                        lines.append(
                            f"   -> {p['setup']} ({p['sector']}) · RelVol {p['vol_surge']}x · ATR ₹{p['atr_14']} ({p['atr_pct']}%) · "
                            f"Charges ₹{p['charges_inr']:.2f} ({p['cost_pct_of_profit']}%) · {p['invalidation']}"
                        )
            else:
                lines.append(f"No live stocks under ₹{max_px:.0f} currently meet R:R >= 1:2 criteria.")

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
                lines.extend(["", "Ask MORE INFO or click a stock for full Technical + SMC + Pattern + News reasons."])
            lines.append("Decision-support only. Not financial advice.")
            ai_text = "\n".join(lines)

        return {
            "ok": True,
            "answer": ai_text,
            "engine": settings.ai.GEMINI_MODEL if used_gemini else "QUANT_LOCAL_ENGINE",
            "parsed": parsed,
            "window": {"code": win_code, "entry_allowed": entry_ok, "note": win_note, "hhmm_ist": hhmm},
            "picks": picks,
            "more_info": more_info,
        }
