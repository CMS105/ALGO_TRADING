"""
adapters/public_scraper_adapter.py — Free public-page scraping adapter for NSE/BSE corporate
announcements and Gift Nifty / market breadth cues (no paid APIs).
Includes clean HTTP session warm-up and resilient fallbacks.
"""

import datetime
import hashlib
import time
from typing import Any, Dict, List

import requests
from bs4 import BeautifulSoup
from loguru import logger

from adapters.base import PublicScraperAdapter
from core.storage import IST


class NSEPublicScraperAdapter(PublicScraperAdapter):
    def __init__(self, timeout: float = 6.0):
        self.timeout = timeout
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://www.nseindia.com/",
        }

    def fetch_corporate_announcements(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []

        # 1) Try NSE public equity corporate announcements API (requires homepage cookie warm-up)
        try:
            sess = requests.Session()
            sess.get("https://www.nseindia.com", headers=self.headers, timeout=self.timeout)
            r = sess.get(
                "https://www.nseindia.com/api/corporate-announcements?index=equities",
                headers={**self.headers, "Accept": "application/json"},
                timeout=self.timeout,
            )
            if r.status_code == 200 and r.text.strip().startswith("["):
                for row in r.json()[:20]:
                    sym = (row.get("symbol") or "").strip().upper()
                    desc = (row.get("desc") or row.get("attchmntText") or "").strip()
                    comp = (row.get("sm_name") or "").strip()
                    dt_str = (row.get("an_dt") or "").strip()
                    if not desc and not sym:
                        continue
                    title = f"{sym}: {desc}" if sym else desc
                    uid = hashlib.sha256(f"NSE_CORP|{sym}|{desc[:80]}".encode("utf-8")).hexdigest()[:16]
                    items.append({
                        "uid": uid,
                        "title": title,
                        "description": f"{comp} — {desc}".strip(" —"),
                        "link": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
                        "source": "NSE Corp Filings",
                        "published_ist": dt_str or datetime.datetime.now(IST).strftime("%d %b %H:%M IST"),
                        "ts_epoch": time.time(),
                        "explicit_ticker": sym,
                    })
        except Exception as exc:
            logger.debug(f"NSE public corporate filings fallback triggered: {exc}")

        # 2) Fallback / supplement: BSE public corporate announcement RSS/JSON endpoint
        try:
            today = datetime.datetime.now(IST).strftime("%Y%m%d")
            bse_url = (
                f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
                f"?pageno=1&strCat=-1&strPrevDate={today}&strScrip=&strSearch=P&strToDate={today}&strType=C&subcategory=-1"
            )
            r = requests.get(
                bse_url,
                headers={
                    "User-Agent": self.headers["User-Agent"],
                    "Referer": "https://www.bseindia.com/",
                    "Accept": "application/json",
                },
                timeout=self.timeout,
            )
            if r.status_code == 200:
                table = (r.json() or {}).get("Table", [])
                for row in table[:15]:
                    headline = (row.get("NEWSSUB") or row.get("HEADLINE") or "").strip()
                    comp = (row.get("SLONGNAME") or "").strip()
                    if not headline:
                        continue
                    uid = hashlib.sha256(f"BSE_CORP|{headline[:90]}".encode("utf-8")).hexdigest()[:16]
                    items.append({
                        "uid": uid,
                        "title": headline,
                        "description": comp,
                        "link": "https://www.bseindia.com/corporates/ann.html",
                        "source": "BSE Corp Filings",
                        "published_ist": datetime.datetime.now(IST).strftime("%d %b %H:%M IST"),
                        "ts_epoch": time.time(),
                    })
        except Exception as exc:
            logger.debug(f"BSE public corporate filings skipped: {exc}")

        return items

    def fetch_gift_nifty_and_breadth(self) -> Dict[str, Any]:
        """Scrapes public Gift Nifty / NSE breadth pages gracefully."""
        data: Dict[str, Any] = {"gift_nifty_change_pct": 0.0, "source": "fallback"}
        try:
            r = requests.get(
                "https://www.moneycontrol.com/indian-indices/gift-nifty-9.html",
                headers={"User-Agent": self.headers["User-Agent"]},
                timeout=self.timeout,
            )
            if r.status_code == 200:
                soup = BeautifulSoup(r.text, "html.parser")
                txt = soup.get_text(" ", strip=True)
                import re
                m = re.search(r"([+-]?\d+\.\d+)%", txt)
                if m:
                    data["gift_nifty_change_pct"] = float(m.group(1))
                    data["source"] = "moneycontrol_public_scrape"
        except Exception:
            pass
        return data
