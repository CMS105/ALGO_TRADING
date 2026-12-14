"""
adapters/yfinance_adapter.py — Resilient market data adapter for NSE (.NS) and BSE (.BO) cash equities.
Separates Yahoo Finance provider transport from core analysis, enforces exchange identity separation,
handles HTTP 401/429/timeouts with bounded backoff + compatible HTTP chart fallback, tracks freshness/
timestamps accurately, and never silently substitutes stale prices or mixed-timeframe series.
"""

import datetime
import inspect
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

import pandas as pd
import requests
import yfinance as yf
from loguru import logger

from adapters.base import MarketDataAdapter
from core.instruments import default_yfinance_symbol
from core.market_data import (
    FreshnessStatus,
    ValidationStatus,
    assess_dataframe_quality,
    is_fallback_compatible,
)
from core.nse_universe import get_nse_universe, get_unified_instrument_registry
from core.storage import AssistantStorage, IST


_TRANSIENT_MARKERS = ("timeout", "timed out", "429", "too many requests", "401", "unauthorized", "connection", "502", "503", "504")


def _parse_exchange_and_symbol(symbol: str, exchange: Optional[str] = None) -> Tuple[str, str]:
    raw = str(symbol or "").strip().upper()
    ex = str(exchange).strip().upper() if exchange else ""
    if ":" in raw and raw.split(":", 1)[0] in ("NSE", "BSE"):
        ex_part, sym_part = raw.split(":", 1)
        if ex and ex != ex_part:
            raise ValueError(f"Exchange conflict: identifier '{raw}' does not match exchange '{ex}'")
        return ex_part, sym_part
    if raw.endswith(".BO"):
        if ex and ex != "BSE":
            raise ValueError(f"Exchange conflict: '{raw}' is a BSE ticker, cannot map silently to {ex}")
        return "BSE", raw[:-3]
    if raw.endswith(".NS"):
        if ex and ex != "NSE":
            raise ValueError(f"Exchange conflict: '{raw}' is an NSE ticker, cannot map silently to {ex}")
        return "NSE", raw[:-3]
    if raw.startswith("^") or "=" in raw:
        return "GLOBAL", raw
    return (ex or "NSE"), raw


class YFinanceMarketAdapter(MarketDataAdapter):
    def __init__(
        self,
        storage: Optional[AssistantStorage] = None,
        fallback_adapter: Optional[MarketDataAdapter] = None,
        max_retries: int = 2,
        backoff_base: float = 0.25,
        request_timeout: float = 8.0,
        clock: Optional[Callable[[], datetime.datetime]] = None,
    ):
        self.storage = storage
        self.fallback_adapter = fallback_adapter
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = max(0.0, float(backoff_base))
        self.request_timeout = max(1.0, float(request_timeout))
        self.clock = clock
        self._cache: Dict[str, tuple[float, pd.DataFrame, str]] = {}
        self._rt_quote_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
        self._cache_lock = threading.Lock()
        self._screener_cooldown_until: float = 0.0
        self.screener_status: str = "IDLE"
        self.last_provider_error: Optional[str] = None
        self.last_provider_name: str = "yfinance"

    def _now_dt(self) -> datetime.datetime:
        return self.clock() if self.clock is not None else datetime.datetime.now(IST)

    @staticmethod
    def _ns_ticker(symbol: str, exchange: Optional[str] = None) -> str:
        ex, sym = _parse_exchange_and_symbol(symbol, exchange)
        if ex == "GLOBAL":
            return sym
        mapped = default_yfinance_symbol(ex, sym)
        return mapped or f"{sym}.NS"

    @staticmethod
    def _normalize_df(df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
        keep = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in df.columns]
        if len(keep) < 5:
            return pd.DataFrame()
        out = df[keep].copy().dropna(subset=["Open", "High", "Low", "Close"])
        if out.empty:
            return out
        if out.index.tz is None:
            out.index = out.index.tz_localize("UTC").tz_convert(IST)
        else:
            out.index = out.index.tz_convert(IST)
        out = out[
            (out["Volume"] >= 0)
            & (out["Close"].astype(float) > 0)
            & (out["Open"].astype(float) > 0)
            & (out["High"].astype(float) >= out["Low"].astype(float))
        ]
        out = out[~out.index.duplicated(keep="last")].sort_index()
        return out

    @staticmethod
    def _is_transient_error(exc: Exception) -> bool:
        if isinstance(exc, (TimeoutError, requests.exceptions.Timeout, requests.exceptions.ConnectionError)):
            return True
        msg = str(exc or "").lower()
        return any(m in msg for m in _TRANSIENT_MARKERS)

    def _fetch_yahoo_chart_http(self, yf_sym: str, interval: str, period: str) -> pd.DataFrame:
        """Direct Yahoo v8 chart JSON endpoint used strictly as same-ticker/same-interval fallback."""
        url = (
            f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(yf_sym)}"
            f"?interval={quote(interval)}&range={quote(period)}"
        )
        resp = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"},
            timeout=self.request_timeout,
        )
        if resp.status_code == 401:
            raise RuntimeError("Yahoo Finance HTTP 401 Unauthorized")
        if resp.status_code == 429:
            raise RuntimeError("Yahoo Finance HTTP 429 Rate Limited")
        resp.raise_for_status()
        payload = resp.json()
        res_list = ((payload or {}).get("chart") or {}).get("result") or []
        if not res_list:
            err = ((payload or {}).get("chart") or {}).get("error")
            raise RuntimeError(f"Yahoo chart missing result: {err}")
        r0 = res_list[0]
        timestamps = r0.get("timestamp") or []
        q0 = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
        if not timestamps:
            return pd.DataFrame()
        df = pd.DataFrame(
            {
                "Open": q0.get("open"),
                "High": q0.get("high"),
                "Low": q0.get("low"),
                "Close": q0.get("close"),
                "Volume": q0.get("volume"),
            },
            index=pd.to_datetime(timestamps, unit="s", utc=True).tz_convert(IST),
        )
        return self._normalize_df(df)

    def _download_single_with_retry(self, yf_sym: str, interval: str, period: str) -> Tuple[pd.DataFrame, str, Optional[str]]:
        last_err: Optional[str] = None
        for attempt in range(self.max_retries + 1):
            try:
                raw = yf.download(
                    tickers=yf_sym,
                    period=period,
                    interval=interval,
                    progress=False,
                    auto_adjust=False,
                    threads=False,
                    timeout=self.request_timeout,
                )
                norm = self._normalize_df(raw)
                if not norm.empty:
                    return norm, "yfinance", None
                last_err = f"yfinance returned empty rows for {yf_sym} ({interval}/{period})"
                break  # Empty symbol frame usually isn't transient
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
                logger.warning(f"yfinance attempt {attempt + 1} failed for {yf_sym} ({interval}/{period}): {last_err}")
                if attempt < self.max_retries and self._is_transient_error(exc) and self.backoff_base > 0:
                    time.sleep(self.backoff_base * (2 ** attempt))
                elif not self._is_transient_error(exc):
                    break
        return pd.DataFrame(), "yfinance", last_err

    def get_ohlcv_with_meta(
        self,
        symbol: str,
        interval: str = "5m",
        period: str = "5d",
        exchange: Optional[str] = None,
        allow_stale_cache: bool = False,
        is_market_open: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Fetch single-timeframe OHLCV + structured freshness & validation telemetry."""
        now_dt = self._now_dt()
        now_ts = now_dt.timestamp()
        try:
            ex, clean_sym = _parse_exchange_and_symbol(symbol, exchange)
        except ValueError as exc:
            q = assess_dataframe_quality(
                pd.DataFrame(),
                symbol=str(symbol or ""),
                exchange=str(exchange or "NSE"),
                timeframe=interval,
                provider="registry_guard",
                now_dt=now_dt,
                error=str(exc),
            )
            return {"df": pd.DataFrame(), "quality": q.to_dict()}

        yf_sym = self._ns_ticker(f"{ex}:{clean_sym}" if ex in ("NSE", "BSE") else clean_sym)
        cache_key = f"{yf_sym}:{interval}:{period}"
        ttl = 45.0 if interval in ("1m", "3m", "5m", "15m") else 300.0

        cache_lock = getattr(self, "_cache_lock", None)
        if cache_lock is not None:
            with cache_lock:
                cached_entry = self._cache.get(cache_key)
        else:
            cached_entry = self._cache.get(cache_key)
        if cached_entry is not None:
            ts, cached_df, cached_provider = cached_entry
            if (now_ts - ts) < ttl and not cached_df.empty:
                q = assess_dataframe_quality(
                    cached_df,
                    symbol=clean_sym,
                    exchange=ex,
                    timeframe=interval,
                    provider=cached_provider,
                    now_dt=now_dt,
                    is_market_open=is_market_open,
                    is_realtime=False,
                )
                return {"df": cached_df.copy(), "quality": q.to_dict()}

        norm, provider_used, err_msg = self._download_single_with_retry(yf_sym, interval=interval, period=period)

        # Fallback only if primary failed and fallback matches exact exchange, symbol & timeframe
        if norm.empty:
            fb_df = pd.DataFrame()
            fb_provider = None
            if self.fallback_adapter is not None and ex in ("NSE", "BSE"):
                try:
                    fb_raw = self.fallback_adapter.get_ohlcv(yf_sym, interval=interval, period=period)
                    fb_df = self._normalize_df(fb_raw)
                    fb_provider = getattr(self.fallback_adapter, "provider_name", "fallback_adapter")
                except Exception as fb_exc:
                    err_msg = f"{err_msg}; fallback failed: {fb_exc}" if err_msg else str(fb_exc)
            elif ex in ("NSE", "BSE", "GLOBAL"):
                try:
                    fb_df = self._fetch_yahoo_chart_http(yf_sym, interval=interval, period=period)
                    fb_provider = "yahoo_chart_http"
                except Exception as http_exc:
                    err_msg = f"{err_msg}; chart HTTP fallback failed: {http_exc}" if err_msg else str(http_exc)

            if not fb_df.empty and fb_provider:
                fb_q = assess_dataframe_quality(
                    fb_df,
                    symbol=clean_sym,
                    exchange=ex,
                    timeframe=interval,
                    provider=fb_provider,
                    now_dt=now_dt,
                    is_market_open=is_market_open,
                    is_realtime=False,
                )
                if is_fallback_compatible(ex, clean_sym, interval, fb_q):
                    norm = fb_df
                    provider_used = fb_provider
                    err_msg = None

        if not norm.empty:
            if cache_lock is not None:
                with cache_lock:
                    self._cache[cache_key] = (now_ts, norm, provider_used)
            else:
                self._cache[cache_key] = (now_ts, norm, provider_used)
            self.last_provider_error = None
            self.last_provider_name = provider_used
            if self.storage and interval in ("5m", "15m") and ex in ("NSE", "BSE"):
                self.storage.cache_candles(clean_sym, interval, norm, exchange=ex)
            q = assess_dataframe_quality(
                norm,
                symbol=clean_sym,
                exchange=ex,
                timeframe=interval,
                provider=provider_used,
                now_dt=now_dt,
                is_market_open=is_market_open,
                is_realtime=False,
            )
            return {"df": norm.copy(), "quality": q.to_dict()}

        self.last_provider_error = err_msg

        # NEVER silently pass old cached bars as live data; only return cached bars if explicitly permitted
        if allow_stale_cache and self.storage and ex in ("NSE", "BSE"):
            cached = self.storage.load_cached_candles(clean_sym, interval, days_back=365, exchange=ex)
            if not cached.empty:
                q = assess_dataframe_quality(
                    cached,
                    symbol=clean_sym,
                    exchange=ex,
                    timeframe=interval,
                    provider="sqlite_cache",
                    now_dt=now_dt,
                    is_market_open=is_market_open,
                    is_realtime=False,
                )
                q.notes.append(f"Live provider failed ({err_msg or 'unavailable'}); served from local SQLite cache.")
                return {"df": cached, "quality": q.to_dict()}

        q = assess_dataframe_quality(
            pd.DataFrame(),
            symbol=clean_sym,
            exchange=ex,
            timeframe=interval,
            provider=provider_used,
            now_dt=now_dt,
            error=err_msg or f"No market data returned for {yf_sym}",
        )
        return {"df": pd.DataFrame(), "quality": q.to_dict()}

    def get_ohlcv(
        self,
        symbol: str,
        interval: str = "5m",
        period: str = "5d",
        exchange: Optional[str] = None,
        allow_stale_cache: bool = False,
    ) -> pd.DataFrame:
        return self.get_ohlcv_with_meta(
            symbol=symbol,
            interval=interval,
            period=period,
            exchange=exchange,
            allow_stale_cache=allow_stale_cache,
        )["df"]

    def get_historical_data_with_meta(
        self,
        symbol: str,
        interval: str = "5m",
        period: str = "5d",
        exchange: Optional[str] = None,
        allow_stale_cache: bool = False,
        is_market_open: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Compatibility alias for get_ohlcv_with_meta returning df, quality, and provider."""
        res = self.get_ohlcv_with_meta(
            symbol=symbol,
            interval=interval,
            period=period,
            exchange=exchange,
            allow_stale_cache=allow_stale_cache,
            is_market_open=is_market_open,
        )
        if isinstance(res, dict) and "provider" not in res:
            res = dict(res)
            res["provider"] = str((res.get("quality") or {}).get("provider") or "yfinance")
        return res

    def _call_get_ohlcv_compat(
        self,
        symbol: str,
        interval: str,
        period: str,
        exchange: str,
        allow_stale_cache: bool,
    ) -> pd.DataFrame:
        sig = inspect.signature(self.get_ohlcv)
        kwargs: Dict[str, Any] = {"interval": interval, "period": period}
        if "exchange" in sig.parameters:
            kwargs["exchange"] = exchange
            target_sym = symbol
        elif exchange == "BSE":
            target_sym = f"{symbol}.BO"
        else:
            target_sym = symbol
        if "allow_stale_cache" in sig.parameters:
            kwargs["allow_stale_cache"] = allow_stale_cache
        return self.get_ohlcv(target_sym, **kwargs)

    def get_long_history_for_backtest(
        self,
        symbol: str,
        days: int = 240,
        interval: str = "5m",
        exchange: Optional[str] = None,
    ) -> tuple[pd.DataFrame, str]:
        """
        Loads multi-month single-timeframe intraday bars without mixing timeframes:
        - When interval == '5m': combines accumulated SQLite cached 5m bars + live yfinance 60d 5m bars.
        - When another homogeneous interval (e.g. '1h', '15m') is explicitly requested: loads only that interval.
        Never concatenates 1h and 5m candles into one DataFrame or silently substitutes another interval.
        """
        ex, clean_sym = _parse_exchange_and_symbol(symbol, exchange)
        req_tf = str(interval or "5m").strip().lower()

        if req_tf != "5m":
            period = f"{max(30, min(730, int(days)))}d" if req_tf in ("1h", "60m") else f"{min(60, int(days))}d"
            df_tf = self._call_get_ohlcv_compat(clean_sym, interval=req_tf, period=period, exchange=ex, allow_stale_cache=True)
            if df_tf.empty:
                return df_tf, f"{ex} {req_tf} (0 bars — insufficient history)"
            df_tf = df_tf[~df_tf.index.duplicated(keep="last")].sort_index()
            span_days = max(0, (df_tf.index[-1] - df_tf.index[0]).days)
            return df_tf, f"{ex} {req_tf} ({span_days}d / {len(df_tf)} bars)"

        df_5m_live = self._call_get_ohlcv_compat(clean_sym, interval="5m", period="60d", exchange=ex, allow_stale_cache=False)
        df_5m_cached = (
            self.storage.load_cached_candles(clean_sym, "5m", days_back=max(365, int(days)), exchange=ex)
            if self.storage and ex in ("NSE", "BSE")
            else pd.DataFrame()
        )

        if not df_5m_cached.empty and not df_5m_live.empty:
            merged_5m = pd.concat([df_5m_cached, df_5m_live])
            merged_5m = merged_5m[~merged_5m.index.duplicated(keep="last")].sort_index()
        else:
            merged_5m = df_5m_live if not df_5m_live.empty else df_5m_cached
            if not merged_5m.empty:
                merged_5m = merged_5m[~merged_5m.index.duplicated(keep="last")].sort_index()

        if merged_5m.empty:
            return pd.DataFrame(), f"{ex} 5m (0 bars — insufficient history)"

        span_days = max(0, (merged_5m.index[-1] - merged_5m.index[0]).days)
        return merged_5m, f"{ex} 5m ({span_days}d / {len(merged_5m)} bars)"

    def get_quote(self, symbol: str, exchange: Optional[str] = None) -> Dict[str, Any]:
        res = self.get_ohlcv_with_meta(symbol, interval="1d", period="1mo", exchange=exchange, allow_stale_cache=False)
        df_1d = res["df"]
        q_meta = res["quality"]
        ex = q_meta["exchange"]
        sym = q_meta["symbol"]

        if df_1d.empty:
            return {
                "symbol": sym,
                "exchange": ex,
                "status": "MISSING",
                "ltp": None,
                "prev_close": None,
                "pct_change": None,
                "volume_ratio_20d": None,
                "provider": q_meta["provider"],
                "source_timestamp": None,
                "retrieval_timestamp": q_meta["retrieval_timestamp"],
                "freshness": FreshnessStatus.MISSING.value,
                "is_realtime": False,
                "error": q_meta.get("error"),
            }

        ltp = float(df_1d["Close"].iloc[-1])
        prev_close = float(df_1d["Close"].iloc[-2]) if len(df_1d) >= 2 else ltp
        vol = float(df_1d["Volume"].iloc[-1])
        avg_vol = float(df_1d["Volume"].tail(20).mean()) if len(df_1d) >= 2 else max(1.0, vol)
        pct_chg = ((ltp - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        return {
            "symbol": sym,
            "exchange": ex,
            "status": "OK",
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
            "provider": q_meta["provider"],
            "source_timestamp": q_meta["source_timestamp"],
            "retrieval_timestamp": q_meta["retrieval_timestamp"],
            "freshness": q_meta["freshness"],
            "is_realtime": False,
            "error": None,
        }

    def get_realtime_poll_quote(
        self,
        symbol: str,
        exchange: Optional[str] = None,
        ttl_sec: float = 4.0,
    ) -> Dict[str, Any]:
        """Fast 5-second poll quote via Yahoo v8 1m chart endpoint with safe fallback to get_quote."""
        now_dt = self._now_dt()
        now_ts = now_dt.timestamp()
        try:
            ex, clean_sym = _parse_exchange_and_symbol(symbol, exchange)
        except ValueError:
            ex, clean_sym = (str(exchange or "NSE").upper(), str(symbol or "").upper())

        yf_sym = self._ns_ticker(f"{ex}:{clean_sym}" if ex in ("NSE", "BSE") else clean_sym)
        cache_key = f"rt:{yf_sym}"
        cache_lock = getattr(self, "_cache_lock", None)
        rt_cache = getattr(self, "_rt_quote_cache", None)
        if rt_cache is not None:
            if cache_lock is not None:
                with cache_lock:
                    hit = rt_cache.get(cache_key)
            else:
                hit = rt_cache.get(cache_key)
            if hit is not None and (now_ts - hit[0]) < max(1.0, float(ttl_sec)):
                return dict(hit[1])

        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(yf_sym)}?interval=1m&range=1d"
            resp = requests.get(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"},
                timeout=min(4.0, self.request_timeout),
            )
            if resp.status_code == 200:
                payload = resp.json() or {}
                res_list = (payload.get("chart") or {}).get("result") or []
                if res_list:
                    meta = res_list[0].get("meta") or {}
                    closes = (((res_list[0].get("indicators") or {}).get("quote") or [{}])[0].get("close")) or []
                    valid_closes = [float(c) for c in closes if c is not None]
                    reg_px = meta.get("regularMarketPrice")
                    ltp = float(reg_px) if reg_px is not None else (valid_closes[-1] if valid_closes else 0.0)
                    prev_close = float(meta.get("previousClose") or meta.get("chartPreviousClose") or ltp or 0.0)
                    if ltp > 0:
                        quote_out = {
                            "symbol": clean_sym,
                            "exchange": ex,
                            "status": "OK",
                            "ltp": round(ltp, 2),
                            "prev_close": round(prev_close, 2),
                            "provider": "yahoo_chart_1m_rt",
                            "retrieval_timestamp": now_dt.strftime("%Y-%m-%d %H:%M:%S IST"),
                            "freshness": FreshnessStatus.DELAYED.value,
                            "is_realtime": False,
                            "error": None,
                        }
                        if rt_cache is not None:
                            if cache_lock is not None:
                                with cache_lock:
                                    rt_cache[cache_key] = (now_ts, dict(quote_out))
                            else:
                                rt_cache[cache_key] = (now_ts, dict(quote_out))
                        return quote_out
        except Exception:
            pass
        return self.get_quote(clean_sym, exchange=ex)

    def get_global_cues(self) -> Dict[str, Any]:
        proxies = {
            "NIFTY_50": "^NSEI",
            "BSE_SENSEX": "^BSESN",
            "SP_500": "^GSPC",
            "NASDAQ": "^IXIC",
            "CRUDE_WTI": "CL=F",
            "USD_INR": "INR=X",
            "INDIA_VIX": "^INDIAVIX",
        }
        cues: Dict[str, Any] = {}
        for key, yf_sym in proxies.items():
            try:
                res = self.get_ohlcv_with_meta(yf_sym, interval="1d", period="5d")
                df = res["df"]
                q = res["quality"]
                if not df.empty:
                    last = float(df["Close"].iloc[-1])
                    prev = float(df["Close"].iloc[-2]) if len(df) >= 2 else last
                    pct = ((last - prev) / prev * 100.0) if prev > 0 else 0.0
                    cues[key] = {
                        "value": round(last, 2),
                        "pct": round(pct, 2),
                        "status": "OK",
                        "provider": q["provider"],
                        "source_timestamp": q["source_timestamp"],
                        "freshness": q["freshness"],
                        "is_realtime": False,
                    }
                else:
                    cues[key] = {
                        "value": None,
                        "pct": None,
                        "status": "MISSING",
                        "provider": q["provider"],
                        "freshness": FreshnessStatus.MISSING.value,
                        "is_realtime": False,
                        "error": q.get("error"),
                    }
            except Exception as exc:
                cues[key] = {"value": None, "pct": None, "status": "MISSING", "freshness": FreshnessStatus.MISSING.value, "is_realtime": False, "error": str(exc)}
        return cues

    def discover_nse_market_symbols(self, max_per_bucket: int = 80) -> List[str]:
        """
        Attempt Yahoo Finance exchange-wide NSI screener with explicit 401 cooldown protection.
        When screener fails (HTTP 401 / crumb / rate limit), skips cleanly for 15 minutes so
        the central InstrumentRegistry handles deterministic symbol rotation instead.
        """
        now_ts = time.time()
        if now_ts < self._screener_cooldown_until:
            self.screener_status = "DISABLED_401_COOLDOWN"
            return []

        eq_set = get_nse_universe()["eq_set"]
        discovered: List[str] = []
        seen = set()
        try:
            q_active = yf.EquityQuery("and", [yf.EquityQuery("is-in", ["exchange", "NSI"]), yf.EquityQuery("gt", ["dayvolume", 75000])])
            buckets = [
                ("percentchange", False, max_per_bucket),
                ("dayvolume", False, max_per_bucket),
                ("percentchange", True, max(40, max_per_bucket // 2)),
            ]
            any_ok = False
            saw_401 = False
            for sort_field, sort_asc, sz in buckets:
                try:
                    res = yf.screen(q_active, size=sz, sortField=sort_field, sortAsc=sort_asc)
                    any_ok = True
                    for row in (res or {}).get("quotes", []):
                        raw = str(row.get("symbol") or "").upper()
                        if not raw.endswith(".NS"):
                            continue
                        sym = raw[:-3]
                        if sym.endswith(("-SM", "-BL", "-IT", "-BZ")):
                            continue
                        if not re.match(r"^[A-Z0-9&-]{2,20}$", sym):
                            continue
                        if eq_set and len(eq_set) > 100 and sym not in eq_set:
                            continue
                        if sym not in seen:
                            seen.add(sym)
                            discovered.append(sym)
                except Exception as b_exc:
                    if "401" in str(b_exc) or "unauthorized" in str(b_exc).lower():
                        saw_401 = True
                    logger.debug(f"NSI screener bucket {sort_field} skipped: {b_exc}")
            if saw_401 and not any_ok:
                self._screener_cooldown_until = now_ts + 900.0
                self.screener_status = "HTTP_401_COOLDOWN"
            elif any_ok:
                self.screener_status = "OK"
            else:
                self.screener_status = "EMPTY"
        except Exception as exc:
            if "401" in str(exc) or "unauthorized" in str(exc).lower():
                self._screener_cooldown_until = now_ts + 900.0
                self.screener_status = "HTTP_401_COOLDOWN"
            else:
                self.screener_status = "ERROR"
            logger.debug(f"NSI screener skipped ({self.screener_status}): {exc}")
        return discovered

    def get_batch_daily_frames_with_meta(
        self,
        symbols: List[str],
        period: str = "1mo",
        default_exchange: str = "NSE",
    ) -> Dict[str, Any]:
        """
        Vectorized batch daily download supporting explicit exchange separation ('NSE:TCS', 'BSE:TCS', etc.),
        bounded backoff retries, and structured per-symbol failure/freshness counts.
        """
        now_dt = self._now_dt()
        now_ts = now_dt.timestamp()
        parsed_targets: List[Tuple[str, str, str]] = []  # (canonical_key, yf_ticker, orig_input)
        seen_keys = set()

        for raw in symbols:
            if not raw or not str(raw).strip():
                continue
            try:
                ex, sym = _parse_exchange_and_symbol(str(raw), default_exchange)
            except ValueError:
                continue
            key = f"{ex}:{sym}"
            if key in seen_keys:
                continue
            seen_keys.add(key)
            yf_sym = self._ns_ticker(key)
            parsed_targets.append((key, yf_sym, str(raw).strip()))

        frames_by_key: Dict[str, pd.DataFrame] = {}
        qualities: Dict[str, Dict[str, Any]] = {}
        failed: Dict[str, str] = {}
        missing: List[Tuple[str, str]] = []

        for key, yf_sym, _ in parsed_targets:
            ex, sym = key.split(":", 1)
            cache_key = f"{yf_sym}:1d:{period}"
            if cache_key in self._cache:
                ts, cached_df, prov = self._cache[cache_key]
                if (now_ts - ts) < 300.0 and not cached_df.empty:
                    frames_by_key[key] = cached_df.copy()
                    qualities[key] = assess_dataframe_quality(
                        cached_df, symbol=sym, exchange=ex, timeframe="1d", provider=prov, now_dt=now_dt, is_realtime=False
                    ).to_dict()
                    continue
            missing.append((key, yf_sym))

        for i in range(0, len(missing), 90):
            chunk = missing[i : i + 90]
            tickers = [t for _, t in chunk]
            raw = None
            chunk_err: Optional[str] = None

            for attempt in range(self.max_retries + 1):
                try:
                    raw = yf.download(
                        tickers=tickers,
                        period=period,
                        interval="1d",
                        group_by="ticker",
                        progress=False,
                        auto_adjust=False,
                        threads=True,
                        timeout=self.request_timeout,
                    )
                    if raw is not None and not raw.empty:
                        chunk_err = None
                        break
                    chunk_err = "yfinance batch returned empty dataframe"
                    break
                except Exception as exc:
                    chunk_err = f"{type(exc).__name__}: {exc}"
                    logger.warning(f"Batch download attempt {attempt + 1} failed: {chunk_err}")
                    if attempt < self.max_retries and self._is_transient_error(exc) and self.backoff_base > 0:
                        time.sleep(self.backoff_base * (2 ** attempt))
                    elif not self._is_transient_error(exc):
                        break

            if raw is None or raw.empty:
                for key, yf_sym in chunk:
                    # Compatible single-ticker fallback for failed batch entries up to small count
                    ex, sym = key.split(":", 1)
                    if len(chunk) <= 5:
                        fb = self.get_ohlcv_with_meta(key, interval="1d", period=period, allow_stale_cache=False)
                        if not fb["df"].empty:
                            frames_by_key[key] = fb["df"]
                            qualities[key] = fb["quality"]
                            continue
                    failed[key] = chunk_err or f"Empty data for {yf_sym}"
                continue

            if len(chunk) == 1:
                key, yf_sym = chunk[0]
                ex, sym = key.split(":", 1)
                norm = self._normalize_df(raw)
                if not norm.empty:
                    self._cache[f"{yf_sym}:1d:{period}"] = (now_ts, norm, "yfinance")
                    frames_by_key[key] = norm.copy()
                    qualities[key] = assess_dataframe_quality(
                        norm, symbol=sym, exchange=ex, timeframe="1d", provider="yfinance", now_dt=now_dt, is_realtime=False
                    ).to_dict()
                else:
                    failed[key] = "Empty or invalid OHLC rows"
            elif isinstance(raw.columns, pd.MultiIndex):
                top_level = set(raw.columns.get_level_values(0))
                for key, yf_sym in chunk:
                    ex, sym = key.split(":", 1)
                    if yf_sym not in top_level:
                        failed[key] = f"Ticker {yf_sym} absent in batch response"
                        continue
                    norm = self._normalize_df(raw[yf_sym])
                    if not norm.empty:
                        self._cache[f"{yf_sym}:1d:{period}"] = (now_ts, norm, "yfinance")
                        frames_by_key[key] = norm.copy()
                        qualities[key] = assess_dataframe_quality(
                            norm, symbol=sym, exchange=ex, timeframe="1d", provider="yfinance", now_dt=now_dt, is_realtime=False
                        ).to_dict()
                    else:
                        failed[key] = "Empty or invalid OHLC rows"

        return {
            "frames": frames_by_key,
            "qualities": qualities,
            "failed": failed,
            "provider": self.last_provider_name,
            "screener_status": self.screener_status,
            "retrieval_timestamp": now_dt.isoformat(timespec="seconds"),
        }

    def get_batch_daily_frames(self, symbols: List[str], period: str = "1mo") -> Dict[str, pd.DataFrame]:
        """Backward-compatible wrapper returning symbol-keyed frames cleanly."""
        res = self.get_batch_daily_frames_with_meta(symbols, period=period, default_exchange="NSE")
        out: Dict[str, pd.DataFrame] = {}
        for key, df in res["frames"].items():
            ex, sym = key.split(":", 1)
            out[sym if ex == "NSE" else key] = df
        return out
