"""
adapters/yfinance_adapter.py — Free market data adapter powered strictly by yfinance.
Fetches NSE cash-segment equity OHLCV (.NS — NO F&O), quotes, and global cues.
Persists fetched 5m/15m bars into SQLite cache so BacktestAgent builds up multi-month history.
"""

import datetime
from typing import Any, Dict, Optional
import pandas as pd
import yfinance as yf
from loguru import logger

from adapters.base import MarketDataAdapter
from core.storage import AssistantStorage, IST


class YFinanceMarketAdapter(MarketDataAdapter):
    def __init__(self, storage: Optional[AssistantStorage] = None):
        self.storage = storage
        self._cache: Dict[str, tuple[float, pd.DataFrame]] = {}

    @staticmethod
    def _ns_ticker(symbol: str) -> str:
        s = symbol.strip().upper()
        if s.startswith("^") or "=" in s or s.endswith(".NS") or s.endswith(".BO"):
            return s
        return f"{s}.NS"

    @staticmethod
    def _normalize_df(df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame()
        # Handle yfinance >=0.2.5x MultiIndex columns
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        keep = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in df.columns]
        if len(keep) < 5:
            return pd.DataFrame()
        out = df[keep].copy().dropna(subset=["Open", "High", "Low", "Close"])
        if out.index.tz is None:
            out.index = out.index.tz_localize("UTC").tz_convert(IST)
        else:
            out.index = out.index.tz_convert(IST)
        out = out[out["Volume"] >= 0]
        return out

    def get_ohlcv(self, symbol: str, interval: str = "5m", period: str = "5d") -> pd.DataFrame:
        ns_sym = self._ns_ticker(symbol)
        cache_key = f"{ns_sym}:{interval}:{period}"
        now_ts = datetime.datetime.now().timestamp()

        if cache_key in self._cache:
            ts, cached_df = self._cache[cache_key]
            ttl = 45.0 if interval in ("5m", "15m") else 300.0
            if (now_ts - ts) < ttl and not cached_df.empty:
                return cached_df.copy()

        try:
            df = yf.download(
                tickers=ns_sym,
                period=period,
                interval=interval,
                progress=False,
                auto_adjust=True,
                threads=False,
            )
            norm = self._normalize_df(df)
            if not norm.empty:
                self._cache[cache_key] = (now_ts, norm)
                if self.storage and interval in ("5m", "15m") and not ns_sym.startswith("^"):
                    clean_sym = ns_sym.replace(".NS", "")
                    self.storage.cache_candles(clean_sym, interval, norm)
                return norm.copy()
        except Exception as exc:
            logger.warning(f"yfinance get_ohlcv failed for {ns_sym} ({interval}/{period}): {exc}")

        # Fallback cleanly to cached bars in SQLite if available
        if self.storage and not ns_sym.startswith("^"):
            clean_sym = ns_sym.replace(".NS", "")
            cached = self.storage.load_cached_candles(clean_sym, interval, days_back=365)
            if not cached.empty:
                return cached
        return pd.DataFrame()

    def get_long_history_for_backtest(self, symbol: str, days: int = 240) -> tuple[pd.DataFrame, str]:
        """
        Loads multi-month intraday bars cleanly within free yfinance limits:
        - Combines cached SQLite 5m bars (accumulated across days/months) + live yfinance 60d 5m bars
        - Also fetches 1h bars (up to ~730d = 12 months) when >60d 5m cache isn't yet populated.
        Returns (df, description_string).
        """
        clean_sym = symbol.replace(".NS", "").upper()
        df_5m_live = self.get_ohlcv(clean_sym, interval="5m", period="60d")
        df_5m_cached = self.storage.load_cached_candles(clean_sym, "5m", days_back=365) if self.storage else pd.DataFrame()

        if not df_5m_cached.empty and not df_5m_live.empty:
            merged_5m = pd.concat([df_5m_cached, df_5m_live])
            merged_5m = merged_5m[~merged_5m.index.duplicated(keep="last")].sort_index()
        else:
            merged_5m = df_5m_live if not df_5m_live.empty else df_5m_cached

        # Check span of merged 5m bars
        span_days = 0
        if not merged_5m.empty:
            span_days = (merged_5m.index[-1] - merged_5m.index[0]).days

        if span_days >= 165:  # ~6+ months of real 5m bars accumulated
            return merged_5m, f"5m ({span_days}d / {len(merged_5m)} bars)"

        # Combine 60d 5m bars + 180d 1h bars (or full 1y 1h fallback cleanly)
        period_1h = f"{max(180, min(365, days))}d"
        df_1h = self.get_ohlcv(clean_sym, interval="1h", period=period_1h)
        if not merged_5m.empty and not df_1h.empty:
            cutoff_5m = merged_5m.index[0]
            older_1h = df_1h[df_1h.index < cutoff_5m]
            combined = pd.concat([older_1h, merged_5m]).sort_index()
            total_days = max(span_days, (combined.index[-1] - combined.index[0]).days)
            return combined, f"Hybrid 1h+5m ({total_days}d, {len(merged_5m)} 5m bars + {len(older_1h)} 1h bars)"
        if not df_1h.empty:
            total_days = (df_1h.index[-1] - df_1h.index[0]).days
            return df_1h, f"1h ({total_days}d / {len(df_1h)} bars)"
        return merged_5m, f"5m ({span_days}d / {len(merged_5m)} bars)"

    def get_quote(self, symbol: str) -> Dict[str, Any]:
        df_1d = self.get_ohlcv(symbol, interval="1d", period="1mo")
        if df_1d.empty:
            return {"symbol": symbol.upper(), "ltp": 0.0, "prev_close": 0.0, "pct_change": 0.0, "volume_ratio_20d": 1.0}
        ltp = float(df_1d["Close"].iloc[-1])
        prev_close = float(df_1d["Close"].iloc[-2]) if len(df_1d) >= 2 else ltp
        vol = float(df_1d["Volume"].iloc[-1])
        avg_vol = float(df_1d["Volume"].tail(20).mean()) if len(df_1d) >= 2 else max(1.0, vol)
        pct_chg = ((ltp - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        return {
            "symbol": symbol.upper(),
            "ltp": round(ltp, 2),
            "prev_close": round(prev_close, 2),
            "day_open": round(float(df_1d["Open"].iloc[-1]), 2),
            "day_high": round(float(df_1d["High"].iloc[-1]), 2),
            "day_low": round(float(df_1d["Low"].iloc[-1]), 2),
            "prev_day_high": round(float(df_1d["High"].iloc[-2]) if len(df_1d) >= 2 else float(df_1d["High"].iloc[-1]), 2),
            "prev_day_low": round(float(df_1d["Low"].iloc[-2]) if len(df_1d) >= 2 else float(df_1d["Low"].iloc[-1]), 2),
            "pct_change": round(pct_chg, 2),
            "volume": int(vol),
            "avg_vol_20d": int(avg_vol),
            "volume_ratio_20d": round(vol / max(1.0, avg_vol), 2),
        }

    def get_global_cues(self) -> Dict[str, Any]:
        proxies = {
            "NIFTY_50": "^NSEI",
            "SP_500": "^GSPC",
            "NASDAQ": "^IXIC",
            "CRUDE_WTI": "CL=F",
            "USD_INR": "INR=X",
            "INDIA_VIX": "^INDIAVIX",
        }
        cues: Dict[str, Any] = {}
        for key, yf_sym in proxies.items():
            try:
                df = self.get_ohlcv(yf_sym, interval="1d", period="5d")
                if not df.empty:
                    last = float(df["Close"].iloc[-1])
                    prev = float(df["Close"].iloc[-2]) if len(df) >= 2 else last
                    pct = ((last - prev) / prev * 100.0) if prev > 0 else 0.0
                    cues[key] = {"value": round(last, 2), "pct": round(pct, 2)}
                else:
                    cues[key] = {"value": 0.0, "pct": 0.0}
            except Exception:
                cues[key] = {"value": 0.0, "pct": 0.0}
        return cues
