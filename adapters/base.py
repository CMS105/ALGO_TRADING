"""
adapters/base.py — Abstract adapter interfaces enforcing strict zero-paid-API boundaries.
All external market data, RSS feeds, public page scrapers, and alert channels sit behind
these contracts so sources can be swapped or mocked cleanly in tests.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, List
import pandas as pd


class MarketDataAdapter(ABC):
    @abstractmethod
    def get_ohlcv(self, symbol: str, interval: str = "5m", period: str = "5d") -> pd.DataFrame:
        """Return OHLCV DataFrame with columns: Open, High, Low, Close, Volume (IST index)."""

    @abstractmethod
    def get_quote(self, symbol: str) -> Dict[str, Any]:
        """Return latest cash-segment quote snapshot for NSE or BSE equity ticker."""

    @abstractmethod
    def get_global_cues(self) -> Dict[str, Any]:
        """Return free global/macro cues (Nifty, US S&P/Nasdaq, Brent/WTI Crude, USD/INR)."""


class NewsFeedAdapter(ABC):
    @abstractmethod
    def fetch_rss_items(self) -> List[Dict[str, Any]]:
        """Pull and normalize RSS articles from public financial feeds."""


class PublicScraperAdapter(ABC):
    @abstractmethod
    def fetch_corporate_announcements(self) -> List[Dict[str, Any]]:
        """Scrape public NSE/BSE corporate announcements without paid APIs."""

    @abstractmethod
    def fetch_gift_nifty_and_breadth(self) -> Dict[str, Any]:
        """Scrape public Gift Nifty / advance-decline snapshot."""


class AlertAdapter(ABC):
    @abstractmethod
    def send_message(self, text: str, symbol: str = "") -> Dict[str, Any]:
        """Dispatch alert via Telegram or WhatsApp behind unified interface."""
