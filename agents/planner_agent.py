"""
agents/planner_agent.py — Agent 2: Post-Market (15:35 IST) & Pre-Market (08:30 IST) Planner.
Ranks top 5 NSE cash-segment stocks for tomorrow based on:
  - News tags & event strength
  - Daily OHLCV trend & Volume vs 20-day avg
  - Sector relative performance
  - Global cues (GIFT/SGX Nifty, S&P 500, Nasdaq, Crude, USD/INR)
Enforces strict R:R >= 1:2 (rejects any setup with R:R < 2.0) and computes exact cash share sizing.
"""

import datetime
import math
from typing import Any, Dict, List, Optional
import numpy as np

from adapters.base import MarketDataAdapter, PublicScraperAdapter
from agents.base import BaseAgent
from agents.news_agent import NewsAgent
from config import CASH_UNIVERSE, settings
from core.market_calendar import default_market_calendar
from core.market_data import ValidationStatus, assess_dataframe_quality
from core.models import AgentResult, WatchlistPlanItem
from core.storage import AssistantStorage, IST


class PlannerAgent(BaseAgent):
    agent_name = "planner_agent"

    def __init__(
        self,
        market_adapter: MarketDataAdapter,
        scraper_adapter: PublicScraperAdapter,
        news_agent: NewsAgent,
        storage: Optional[AssistantStorage] = None,
    ):
        super().__init__(storage=storage)
        self.market = market_adapter
        self.scraper = scraper_adapter
        self.news_agent = news_agent

    def generate_plan(
        self,
        session_label: str = "POST_MARKET",
        capital_inr: Optional[float] = None,
        risk_pct: Optional[float] = None,
    ) -> AgentResult:
        cap = capital_inr or settings.trading.CAPITAL_INR
        r_pct = risk_pct or settings.trading.MAX_RISK_PER_TRADE_PCT
        risk_budget = cap * (r_pct / 100.0)

        global_cues = self.market.get_global_cues()
        gift = self.scraper.fetch_gift_nifty_and_breadth()
        global_cues["GIFT_NIFTY"] = {"value": 0.0, "pct": gift.get("gift_nifty_change_pct", 0.0)}

        sp_pct = float(global_cues.get("SP_500", {}).get("pct") or 0.0)
        nq_pct = float(global_cues.get("NASDAQ", {}).get("pct") or 0.0)
        crude_pct = float(global_cues.get("CRUDE_WTI", {}).get("pct") or 0.0)
        usdinr_pct = float(global_cues.get("USD_INR", {}).get("pct") or 0.0)
        macro_score = (sp_pct * 0.4 + nq_pct * 0.4 - crude_pct * 0.2 - usdinr_pct * 0.3)
        macro_note = (
            f"S&P {sp_pct:+.2f}%, NQ {nq_pct:+.2f}%, Crude {crude_pct:+.2f}%, "
            f"USD/INR {usdinr_pct:+.2f}%, GIFT {gift.get('gift_nifty_change_pct', 0.0):+.2f}%"
        )

        # Pass 1: pull daily OHLCV and compute sector performance across cash universe
        quotes: List[Dict[str, Any]] = []
        sector_returns: Dict[str, List[float]] = {}

        for meta in CASH_UNIVERSE:
            sym = meta["symbol"]
            sec = meta["sector"]
            try:
                df_1d = self.market.get_ohlcv(sym, interval="1d", period="3mo")
                if df_1d is None or df_1d.empty or len(df_1d) < 22:
                    continue
                q_rep = assess_dataframe_quality(df_1d, symbol=sym, exchange="NSE", timeframe="1d", provider="market_adapter")
                if q_rep.validation_status != ValidationStatus.OK.value:
                    continue

                close = df_1d["Close"].astype(float)
                high = df_1d["High"].astype(float)
                low = df_1d["Low"].astype(float)
                vol = df_1d["Volume"].astype(float)

                ltp = float(close.iloc[-1])
                if not math.isfinite(ltp) or ltp < float(settings.trading.MIN_STOCK_PRICE_INR):
                    continue
                prev = float(close.iloc[-2])
                if not math.isfinite(prev) or prev <= 0:
                    continue
                pct = ((ltp - prev) / prev * 100.0)
                avg_vol_20 = float(vol.iloc[-21:-1].mean()) if len(vol) > 21 else float(vol.mean())
                vol_ratio = float(vol.iloc[-1]) / max(1.0, avg_vol_20)

                tr = np.maximum(
                    high.values[1:] - low.values[1:],
                    np.maximum(np.abs(high.values[1:] - close.values[:-1]), np.abs(low.values[1:] - close.values[:-1])),
                )
                atr = float(np.mean(tr[-14:])) if len(tr) >= 14 else max(ltp * 0.012, float(high.iloc[-1] - low.iloc[-1]))
                if not math.isfinite(atr):
                    continue

                ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
                news_res = self.news_agent.evaluate_symbol(sym)
                news_net = int(news_res.data.get("net_score", 0))
                news_tags = [
                    f"{it['event_type']}({it['sentiment']})"
                    for it in news_res.data.get("items", [])[:2]
                ]

                sector_returns.setdefault(sec, []).append(pct)
                quotes.append({
                    "symbol": sym,
                    "sector": sec,
                    "ltp": ltp,
                    "prev_close": prev,
                    "day_open": float(df_1d["Open"].iloc[-1]),
                    "pct": pct,
                    "vol_ratio": vol_ratio,
                    "atr": max(0.5, atr),
                    "ema20": ema20,
                    "day_high": float(high.iloc[-1]),
                    "day_low": float(low.iloc[-1]),
                    "news_net": news_net,
                    "news_tags": news_tags,
                })
            except Exception:
                continue

        sector_avg = {s: (sum(v) / len(v)) for s, v in sector_returns.items() if v}

        candidates: List[WatchlistPlanItem] = []
        rejected_count = 0

        for q in quotes:
            sec_trend = sector_avg.get(q["sector"], 0.0)
            ltp = q["ltp"]
            atr = q["atr"]

            # Score directional bias
            bull_score = 0.0
            if ltp > q["ema20"]:
                bull_score += 20
            if q["pct"] > 0.4:
                bull_score += 18
            elif q["pct"] < -0.4:
                bull_score -= 18
            if sec_trend > 0.25:
                bull_score += 14
            elif sec_trend < -0.25:
                bull_score -= 14
            if q["vol_ratio"] >= 1.2:
                bull_score += 18 if bull_score >= 0 else -18
            bull_score += q["news_net"] * 5.0
            bull_score += macro_score * 6.0

            bias = "LONG" if bull_score >= 0 else "SHORT"
            if bias == "LONG":
                entry_low = round(ltp - 0.15 * atr, 2)
                entry_high = round(ltp + 0.20 * atr, 2)
                entry_mid = round((entry_low + entry_high) / 2.0, 2)
                stop_loss = round(max(0.5, entry_mid - 0.85 * atr), 2)
                risk_per_share = max(0.25, entry_mid - stop_loss)
                # Original planner targets (ATR or R multiple, whichever is larger)
                target_1 = round(entry_mid + max(1.75 * atr, 2.1 * risk_per_share), 2)
                target_2 = round(entry_mid + max(2.75 * atr, 3.2 * risk_per_share), 2)
                invalidation = f"15m close below ₹{stop_loss:.2f} or sector {q['sector']} turns < -1.0%."
            else:
                entry_high = round(ltp + 0.15 * atr, 2)
                entry_low = round(ltp - 0.20 * atr, 2)
                entry_mid = round((entry_low + entry_high) / 2.0, 2)
                stop_loss = round(entry_mid + 0.85 * atr, 2)
                risk_per_share = max(0.25, stop_loss - entry_mid)
                target_1 = round(max(0.5, entry_mid - max(1.75 * atr, 2.1 * risk_per_share)), 2)
                target_2 = round(max(0.5, entry_mid - max(2.75 * atr, 3.2 * risk_per_share)), 2)
                invalidation = f"15m close above ₹{stop_loss:.2f} or GIFT Nifty surges > +0.8%."

            rr = round(abs(target_1 - entry_mid) / max(0.05, risk_per_share), 2)
            if rr + 1e-6 < settings.trading.MIN_PLANNER_RR:
                rejected_count += 1
                continue

            qty_by_risk = int(risk_budget // risk_per_share)
            max_cash_qty = int(cap // max(1.0, entry_mid))
            qty = max(1, min(qty_by_risk, max_cash_qty))
            conf = int(min(94, max(45, 50 + abs(bull_score) * 0.6 + min(15.0, q["vol_ratio"] * 6.0))))

            candidates.append(
                WatchlistPlanItem(
                    rank=0,
                    symbol=q["symbol"],
                    sector=q["sector"],
                    bias=bias,
                    entry_zone_low=min(entry_low, entry_high),
                    entry_zone_high=max(entry_low, entry_high),
                    stop_loss=stop_loss,
                    target_1=target_1,
                    target_2=target_2,
                    risk_reward=round(rr, 2),
                    position_size_shares=qty,
                    capital_required=round(qty * entry_mid, 2),
                    risk_amount_inr=round(qty * risk_per_share, 2),
                    volume_ratio_20d=round(q["vol_ratio"], 2),
                    global_cue_note=macro_note,
                    news_tags=q["news_tags"] or [f"Sector {sec_trend:+.2f}%"],
                    invalidation=invalidation,
                    confidence=conf,
                )
            )

        # Rank strictly by confidence & volume surge, cap at MAX 5 stocks
        candidates.sort(key=lambda c: (c.confidence, c.volume_ratio_20d), reverse=True)
        top5 = candidates[:5]
        for idx, item in enumerate(top5, 1):
            item.rank = idx

        serialized = [x.to_dict() for x in top5]
        quotes_map = {q["symbol"]: q for q in quotes}
        serialized = self.verify_gap_validity(serialized, quotes_by_symbol=quotes_map)
        if self.storage:
            self.storage.save_watchlist(session_label, serialized, global_cues)

        avg_conf = int(sum(x.confidence for x in top5) / len(top5)) if top5 else 30
        return self.build_result(
            symbol="WATCHLIST",
            confidence=avg_conf,
            bias="BULLISH" if macro_score >= 0 else "BEARISH",
            summary=f"{session_label}: Ranked {len(top5)} cash-segment stocks for tomorrow (rejected {rejected_count} < 1:{settings.trading.MIN_PLANNER_RR:g} R:R).",
            reasons=[
                f"Macro: {macro_note}",
                *[
                    f"#{x['rank']} {x['symbol']} ({x['bias']}) Entry ₹{x['entry_zone_low']}-{x['entry_zone_high']} | R:R 1:{x['risk_reward']} | {x['gap_status']}"
                    for x in serialized
                ],
            ],
            data={"plan_session": session_label, "items": serialized, "global_cues": global_cues, "rejected_low_rr": rejected_count},
        )

    def verify_gap_validity(
        self,
        items: List[Dict[str, Any]],
        quotes_by_symbol: Optional[Dict[str, Dict[str, Any]]] = None,
        now_ist: Optional[datetime.datetime] = None,
    ) -> List[Dict[str, Any]]:
        """
        Verify 09:15 IST opening gap-up/gap-down against Entry Zone, SL, and T1
        before marking any planned setup valid for intraday entry.
        """
        dt = now_ist or datetime.datetime.now(IST)
        cal_st = default_market_calendar.evaluate_exchange("NSE", now=dt)
        hhmm = cal_st["hhmm"]
        reg_open = (cal_st.get("session") or {}).get("regular_open", "09:15")
        after_0915 = bool(cal_st.get("is_trading_day")) and hhmm >= reg_open

        verified: List[Dict[str, Any]] = []
        for raw in items:
            item = dict(raw)
            sym = str(item.get("symbol", "")).upper()
            q = (quotes_by_symbol or {}).get(sym)
            if q is None:
                try:
                    q = self.market.get_quote(sym)
                except Exception:
                    q = {}

            day_open = float((q or {}).get("day_open") or (q or {}).get("ltp") or 0.0)
            prev_close = float((q or {}).get("prev_close") or 0.0)
            if not after_0915 or day_open <= 0 or prev_close <= 0:
                item["open_price"] = round(day_open, 2)
                item["gap_pct"] = 0.0
                item["gap_status"] = "PENDING_0915"
                item["gap_note"] = "Awaiting 09:15 IST opening price verification."
                verified.append(item)
                continue

            gap_pct = round(((day_open - prev_close) / prev_close) * 100.0, 2)
            e_lo = float(item.get("entry_zone_low", day_open))
            e_hi = float(item.get("entry_zone_high", day_open))
            sl = float(item.get("stop_loss", day_open))
            t1 = float(item.get("target_1", day_open))
            bias = str(item.get("bias", "LONG")).upper()
            risk_sp = max(0.5, abs((e_lo + e_hi) / 2.0 - sl))

            item["open_price"] = round(day_open, 2)
            item["gap_pct"] = gap_pct

            if bias == "LONG":
                if day_open <= sl:
                    item["gap_status"] = "INVALIDATED_GAP"
                    item["gap_note"] = f"09:15 gap-down {gap_pct:+.2f}% (open ₹{day_open:.2f}) breached SL ₹{sl:.2f}."
                elif day_open >= t1 * 0.995 or day_open > e_hi + 1.5 * risk_sp:
                    item["gap_status"] = "INVALIDATED_GAP"
                    item["gap_note"] = f"09:15 gap-up {gap_pct:+.2f}% (open ₹{day_open:.2f}) exceeded entry zone / compressed R:R."
                else:
                    item["gap_status"] = "VALID_0915"
                    item["gap_note"] = f"09:15 open ₹{day_open:.2f} ({gap_pct:+.2f}%) verified valid near entry zone."
            else:
                if day_open >= sl:
                    item["gap_status"] = "INVALIDATED_GAP"
                    item["gap_note"] = f"09:15 gap-up {gap_pct:+.2f}% (open ₹{day_open:.2f}) breached SL ₹{sl:.2f}."
                elif day_open <= t1 * 1.005 or day_open < e_lo - 1.5 * risk_sp:
                    item["gap_status"] = "INVALIDATED_GAP"
                    item["gap_note"] = f"09:15 gap-down {gap_pct:+.2f}% (open ₹{day_open:.2f}) exceeded entry zone / compressed R:R."
                else:
                    item["gap_status"] = "VALID_0915"
                    item["gap_note"] = f"09:15 open ₹{day_open:.2f} ({gap_pct:+.2f}%) verified valid near entry zone."
            verified.append(item)
        return verified
