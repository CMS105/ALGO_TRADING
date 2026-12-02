"""
adapters/rss_news_adapter.py — Free public RSS feed ingestion for Indian equities.
Pulls Economic Times Markets, Moneycontrol, Business Standard, and LiveMint RSS feeds.
"""

import concurrent.futures
import datetime
import email.utils
import hashlib
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List

import requests
from bs4 import BeautifulSoup
from loguru import logger

from adapters.base import NewsFeedAdapter
from core.storage import IST


RSS_SOURCES = [
    ("ET Markets",        "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
    ("ET Stocks",         "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms"),
    ("Moneycontrol",      "https://www.moneycontrol.com/rss/MCtopnews.xml"),
    ("MC Markets",        "https://www.moneycontrol.com/rss/marketreports.xml"),
    ("Business Standard", "https://www.business-standard.com/rss/markets-106.rss"),
    ("LiveMint Markets",  "https://www.livemint.com/rss/markets"),
]


class RSSNewsAdapter(NewsFeedAdapter):
    def __init__(self, timeout: float = 7.0):
        self.timeout = timeout
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        }

    def _parse_single_feed(self, source_name: str, url: str) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        try:
            resp = requests.get(url, headers=self.headers, timeout=self.timeout)
            if resp.status_code != 200 or not resp.content:
                return rows

            items = []
            try:
                root = ET.fromstring(resp.content)
                for it in root.findall(".//item")[:20]:
                    items.append({
                        "title": (it.findtext("title") or "").strip(),
                        "description": (it.findtext("description") or "").strip(),
                        "link": (it.findtext("link") or "").strip(),
                        "pub": (it.findtext("pubDate") or "").strip(),
                    })
            except ET.ParseError:
                soup = BeautifulSoup(resp.content, "xml")
                for it in soup.find_all("item")[:20]:
                    items.append({
                        "title": (it.title.get_text(strip=True) if it.title else ""),
                        "description": (it.description.get_text(strip=True) if it.description else ""),
                        "link": (it.link.get_text(strip=True) if it.link else ""),
                        "pub": (it.pubDate.get_text(strip=True) if it.pubDate else ""),
                    })

            for raw in items:
                title = BeautifulSoup(raw["title"], "html.parser").get_text(" ", strip=True)
                desc = BeautifulSoup(raw["description"], "html.parser").get_text(" ", strip=True)
                if not title:
                    continue

                ts_epoch = time.time()
                ist_str = datetime.datetime.now(IST).strftime("%d %b %H:%M IST")
                if raw["pub"]:
                    try:
                        dt = email.utils.parsedate_to_datetime(raw["pub"])
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=datetime.timezone.utc)
                        ts_epoch = dt.timestamp()
                        ist_str = dt.astimezone(IST).strftime("%d %b %H:%M IST")
                    except Exception:
                        pass

                uid = hashlib.sha256(f"{source_name}|{title.lower()[:90]}".encode("utf-8")).hexdigest()[:16]
                rows.append({
                    "uid": uid,
                    "title": title,
                    "description": desc[:260],
                    "link": raw["link"],
                    "source": source_name,
                    "published_ist": ist_str,
                    "ts_epoch": ts_epoch,
                })
        except Exception as exc:
            logger.debug(f"RSS fetch skipped for {source_name}: {exc}")
        return rows

    def fetch_rss_items(self) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            futs = [pool.submit(self._parse_single_feed, src, url) for src, url in RSS_SOURCES]
            for fut in concurrent.futures.as_completed(futs):
                results.extend(fut.result())
        results.sort(key=lambda x: x["ts_epoch"], reverse=True)
        return results
