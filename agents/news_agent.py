"""
agents/news_agent.py — Agent 1: 24x7 News Ingestion, Event Tagging, Sentiment & Deduplication.
Pulls ET Markets, Moneycontrol, Business Standard, LiveMint RSS + NSE/BSE public corporate filings.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from adapters.base import NewsFeedAdapter, PublicScraperAdapter
from agents.base import BaseAgent
from config import CASH_UNIVERSE, SYMBOL_ALIASES
from core.models import AgentResult, NewsItem
from core.storage import AssistantStorage

KNOWN_SYMBOLS = {x["symbol"] for x in CASH_UNIVERSE}

EVENT_RULES: List[Tuple[str, List[str], int]] = [
    ("earnings",          ["q1", "q2", "q3", "q4", "profit", "revenue", "ebitda", "pat ", "net profit", "results", "margin", "guidance"], 4),
    ("order_win",         ["order win", "bagged", "bags order", "contract worth", "loa ", "work order", "awarded", "crore order", "defense order"], 4),
    ("block_deal",        ["block deal", "bulk deal", "stake sale", "equity shares change hands"], 3),
    ("rating_change",     ["upgrade", "downgrade", "target price", "buy rating", "sell rating", "brokerage", "jefferies", "morgan stanley", "clsa", "goldman", "motilal"], 3),
    ("sebi_action",       ["sebi", "show cause", "penalty", "regulatory", "ban ", "adjudication", "settlement order"], 5),
    ("promoter_pledge",   ["promoter pledge", "pledged shares", "pledge creation", "pledge revoked", "promoter holding"], 4),
    ("fund_raise",        ["qip", "fund raise", "fundraise", "rights issue", "preferential", "ncd", "debt raise"], 3),
    ("management_change", ["resigns", "resignation", "appointed", "ceo ", "cfo ", "md ", "managing director", "step down"], 4),
    ("global_cue",        ["fed ", "us market", "nasdaq", "s&p", "crude", "brent", "usdinr", "rupee", "rbi", "inflation", "tariff", "treasury", "china"], 3),
]

BULLISH_KW = [
    "surge", "jump", "rally", "profit rises", "net profit up", "beat", "order win", "bagged",
    "awarded", "upgrade", "buy rating", "record high", "strong growth", "expansion",
    "pledge revoked", "margin expands", "outperform", "approved", "boost", "bullish",
]
BEARISH_KW = [
    "fall", "drop", "slump", "crash", "loss", "net profit down", "miss", "downgrade",
    "sell rating", "sebi", "penalty", "promoter pledge", "resigns", "resignation", "probe",
    "investigation", "default", "weak", "decline", "cut", "bearish", "recall", "fire",
]


class NewsAgent(BaseAgent):
    agent_name = "news_agent"

    def __init__(
        self,
        rss_adapter: NewsFeedAdapter,
        scraper_adapter: PublicScraperAdapter,
        storage: Optional[AssistantStorage] = None,
    ):
        super().__init__(storage=storage)
        self.rss_adapter = rss_adapter
        self.scraper_adapter = scraper_adapter

    @staticmethod
    def extract_tickers(text: str, explicit: str = "") -> List[str]:
        found: List[str] = []
        if explicit and explicit.upper() in KNOWN_SYMBOLS:
            found.append(explicit.upper())

        upper = re.sub(r"[^A-Z0-9&\s]", " ", text.upper())
        padded = f" {upper} "
        for sym in KNOWN_SYMBOLS:
            if f" {sym} " in padded and sym not in found:
                found.append(sym)
        for alias, sym in SYMBOL_ALIASES.items():
            if alias in upper and sym not in found:
                found.append(sym)

        if not found:
            for macro in ["NIFTY", "SENSEX", "BANKING", "INDIA", "RBI"]:
                if macro in upper:
                    found.append("MARKET")
                    break
        return (found or ["MARKET"])[:4]

    @staticmethod
    def classify_event_and_sentiment(text: str) -> Tuple[str, str, int, str]:
        low = text.lower()
        event_type = "general"
        base_strength = 2
        for etype, kws, default_str in EVENT_RULES:
            if any(k in low for k in kws):
                event_type = etype
                base_strength = default_str
                break

        bull_hits = sum(1 for k in BULLISH_KW if k in low)
        bear_hits = sum(1 for k in BEARISH_KW if k in low)

        if event_type == "sebi_action" and "penalty" in low:
            bear_hits += 2
        if event_type == "order_win":
            bull_hits += 1
        if event_type == "promoter_pledge" and "revoked" in low:
            bull_hits += 2
        elif event_type == "promoter_pledge":
            bear_hits += 1

        if bull_hits > bear_hits:
            sentiment = "BULLISH"
            strength = min(5, max(2, base_strength + (1 if bull_hits >= 2 else 0)))
            reason = f"Positive {event_type.replace('_', ' ')} catalyst detected ({bull_hits} bullish cues)."
        elif bear_hits > bull_hits:
            sentiment = "BEARISH"
            strength = min(5, max(2, base_strength + (1 if bear_hits >= 2 else 0)))
            reason = f"Negative {event_type.replace('_', ' ')} risk detected ({bear_hits} bearish cues)."
        else:
            sentiment = "NEUTRAL"
            strength = max(1, min(3, base_strength - 1))
            reason = f"Informational {event_type.replace('_', ' ')} update; await price confirmation."

        return event_type, sentiment, strength, reason

    def refresh_news(self) -> AgentResult:
        raw_items = []
        raw_items.extend(self.rss_adapter.fetch_rss_items())
        raw_items.extend(self.scraper_adapter.fetch_corporate_announcements())

        deduped: Dict[str, NewsItem] = {}
        for r in raw_items:
            uid = r["uid"]
            if uid in deduped:
                continue
            combined = f"{r.get('title', '')} {r.get('description', '')}"
            tickers = self.extract_tickers(combined, r.get("explicit_ticker", ""))
            event_type, sentiment, strength, reason = self.classify_event_and_sentiment(combined)
            deduped[uid] = NewsItem(
                uid=uid,
                title=r.get("title", ""),
                source=r.get("source", "RSS"),
                link=r.get("link", ""),
                published_ist=r.get("published_ist", ""),
                ts_epoch=float(r.get("ts_epoch", 0)),
                tickers=tickers,
                event_type=event_type,
                sentiment=sentiment,
                strength=strength,
                reason=reason,
            )

        items_list = sorted([it.to_dict() for it in deduped.values()], key=lambda x: x["ts_epoch"], reverse=True)
        inserted = self.storage.upsert_news(items_list) if self.storage else len(items_list)

        bull_n = sum(1 for x in items_list if x["sentiment"] == "BULLISH")
        bear_n = sum(1 for x in items_list if x["sentiment"] == "BEARISH")
        bias = "BULLISH" if bull_n > bear_n + 2 else ("BEARISH" if bear_n > bull_n + 2 else "NEUTRAL")
        conf = min(92, max(35, 50 + abs(bull_n - bear_n) * 3))

        return self.build_result(
            symbol="NEWS_FEED",
            confidence=conf,
            bias=bias,
            summary=f"Ingested {len(items_list)} deduplicated headlines ({inserted} new). Bull={bull_n}, Bear={bear_n}.",
            reasons=[f"ET/Moneycontrol/BS/LiveMint RSS + NSE/BSE filings synced ({inserted} new items)."],
            data={"total": len(items_list), "inserted": inserted, "bullish": bull_n, "bearish": bear_n},
        )

    def evaluate_symbol(self, symbol: str) -> AgentResult:
        sym = symbol.upper()
        items = self.storage.get_recent_news(limit=30, symbol=sym) if self.storage else []
        if not items:
            return self.build_result(
                symbol=sym,
                confidence=50,
                bias="NEUTRAL",
                summary=f"No direct company news catalysts in DB for {sym}; neutral macro weighting.",
                reasons=["Zero stock-specific RSS/corporate filing hits in current window."],
                data={"items": [], "net_score": 0},
                persist_log=False,
            )

        net = 0
        reasons = []
        for it in items[:5]:
            s = int(it.get("strength", 2))
            if it["sentiment"] == "BULLISH":
                net += s
            elif it["sentiment"] == "BEARISH":
                net -= s
            reasons.append(f"[{it['sentiment']} · {it['event_type']}] {it['title'][:85]}")

        if net >= 2:
            bias = "BULLISH"
        elif net <= -2:
            bias = "BEARISH"
        else:
            bias = "NEUTRAL"

        conf = min(95, max(40, 52 + abs(net) * 6))
        return self.build_result(
            symbol=sym,
            confidence=conf,
            bias=bias,
            summary=f"{sym} news score={net:+d} across {len(items)} items ({bias}).",
            reasons=reasons,
            data={"items": items[:5], "net_score": net},
        )
