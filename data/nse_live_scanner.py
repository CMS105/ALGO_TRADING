"""
data/nse_live_scanner.py
Real-time Indian NSE Intraday Stock Scanner + Upcoming Breakout Radar + Live Internet News.

Fetches live quotes and historical daily OHLCV from Yahoo Finance (.NS)
and real-time market news directly from Economic Times & LiveMint RSS feeds.
Ranks stocks prioritizing:
  - Low/affordable share price (easy intraday sizing)
  - High % change & strong volume surge vs 20-day average
  - Remaining upside toward quantitative ATR/Pivot Expected Day High
"""

import json
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
import concurrent.futures
import datetime
import email.utils
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional


# Curated 36-stock high-liquidity affordable/mid-priced NSE intraday universe
NSE_INTRADAY_UNIVERSE = [
    ("SUZLON",     "Suzlon Energy",        "Renewables"),
    ("YESBANK",    "Yes Bank",             "Banking"),
    ("IDEA",       "Vodafone Idea",        "Telecom"),
    ("RPOWER",     "Reliance Power",       "Power"),
    ("NHPC",       "NHPC Ltd",             "Power"),
    ("SJVN",       "SJVN Ltd",             "Power"),
    ("IRFC",       "Indian Railway Fin",   "Railways"),
    ("RVNL",       "Rail Vikas Nigam",     "Railways"),
    ("NBCC",       "NBCC (India)",         "Infra"),
    ("HUDCO",      "HUDCO",                "Finance"),
    ("PNB",        "Punjab National Bank", "PSU Bank"),
    ("BANKBARODA", "Bank of Baroda",       "PSU Bank"),
    ("CANBK",      "Canara Bank",          "PSU Bank"),
    ("IOB",        "Indian Overseas Bank", "PSU Bank"),
    ("UCOBANK",    "UCO Bank",             "PSU Bank"),
    ("UNIONBANK",  "Union Bank of India",  "PSU Bank"),
    ("SAIL",       "Steel Authority",      "Metals"),
    ("NMDC",       "NMDC Ltd",             "Metals"),
    ("NATIONALUM", "NALCO",                "Metals"),
    ("BEL",        "Bharat Electronics",   "Defence"),
    ("BHEL",       "BHEL",                 "Capital Goods"),
    ("TATASTEEL",  "Tata Steel",           "Metals"),
    ("TATAPOWER",  "Tata Power",           "Power"),
    ("IDFCFIRSTB", "IDFC First Bank",      "Banking"),
    ("FEDERALBNK", "Federal Bank",         "Banking"),
    ("MANAPPURAM", "Manappuram Fin",       "NBFC"),
    ("RECLTD",     "REC Ltd",              "Finance"),
    ("PFC",        "Power Finance Corp",   "Finance"),
    ("ASHOKLEY",   "Ashok Leyland",        "Auto"),
    ("EXIDEIND",   "Exide Industries",     "Auto Anc"),
    ("GMRAIRPORT", "GMR Airports",         "Infra"),
    ("JPPOWER",    "Jaiprakash Power",     "Power"),
    ("HFCL",       "HFCL Ltd",             "Telecom"),
    ("TRIDENT",    "Trident Ltd",          "Textiles"),
    ("IREDA",      "IREDA",                "Finance"),
    ("IRB",        "IRB Infrastructure",   "Infra"),
]

RSS_SOURCES = [
    ("ET Markets", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms"),
    ("ET Stocks",  "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms"),
    ("LiveMint",   "https://www.livemint.com/rss/markets"),
]


def _compute_rsi(closes: List[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 52.0
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    recent = deltas[-period:]
    gains = sum(d for d in recent if d > 0) / period
    losses = sum(-d for d in recent if d < 0) / period
    if losses == 0:
        return 78.0 if gains > 0 else 50.0
    rs = gains / losses
    return round(100.0 - (100.0 / (1.0 + rs)), 1)


def _compute_atr(highs: List[float], lows: List[float], closes: List[float], period: int = 14) -> float:
    n = min(len(highs), len(lows), len(closes))
    if n < 3:
        return max(0.5, (closes[-1] * 0.025) if closes else 1.0)
    trs = []
    for i in range(1, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    window = trs[-period:] if len(trs) >= period else trs
    return max(0.25, sum(window) / len(window))


def fetch_single_nse_stock(symbol: str, name: str = "", sector: str = "NSE") -> Optional[dict]:
    """
    Fetches 1-month daily OHLCV + live meta quote from Yahoo Finance (.NS)
    and computes intraday levels (Expected High/Low, Pivots, ATR, RSI, Vol Surge, Priority Score).
    """
    clean_sym = symbol.strip().upper().replace(".NS", "")
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(clean_sym)}.NS?interval=1d&range=1mo"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            raw = json.loads(resp.read().decode("utf-8"))

        res = raw["chart"]["result"][0]
        meta = res["meta"]
        quote = res["indicators"]["quote"][0]
        timestamps = res.get("timestamp", [])

        ltp = float(meta.get("regularMarketPrice") or 0.0)
        if ltp <= 0:
            return None

        mkt_ts = meta.get("regularMarketTime") or (timestamps[-1] if timestamps else int(time.time()))
        mkt_date = datetime.datetime.fromtimestamp(mkt_ts).date()

        # Extract completed bars prior to regularMarketTime date for accurate prev_close & ATR
        hist_highs, hist_lows, hist_closes, hist_vols = [], [], [], []
        for t, h, l, c, v in zip(
            timestamps,
            quote.get("high", []),
            quote.get("low", []),
            quote.get("close", []),
            quote.get("volume", []),
        ):
            if c is None or h is None or l is None:
                continue
            bar_date = datetime.datetime.fromtimestamp(t).date()
            if bar_date < mkt_date:
                hist_highs.append(float(h))
                hist_lows.append(float(l))
                hist_closes.append(float(c))
                if v is not None:
                    hist_vols.append(int(v))

        prev_close = hist_closes[-1] if hist_closes else float(meta.get("chartPreviousClose") or ltp)
        prev_high = hist_highs[-1] if hist_highs else ltp * 1.015
        prev_low = hist_lows[-1] if hist_lows else ltp * 0.985

        day_high = float(meta.get("regularMarketDayHigh") or ltp)
        day_low = float(meta.get("regularMarketDayLow") or ltp)
        day_open = float((quote.get("open", [None])[-1]) or prev_close)
        vol = int(meta.get("regularMarketVolume") or (hist_vols[-1] if hist_vols else 0))

        avg_vol = (sum(hist_vols[-20:]) / max(1, len(hist_vols[-20:]))) if hist_vols else max(1, vol)
        vol_surge = round(vol / max(1.0, avg_vol), 2)

        change = round(ltp - prev_close, 2)
        pct_change = round((change / prev_close) * 100.0, 2) if prev_close > 0 else 0.0

        atr = round(_compute_atr(hist_highs, hist_lows, hist_closes, 14), 2)
        rsi = _compute_rsi(hist_closes + [ltp], 14)

        # Classic Floor Pivots + Quantitative ATR Expected Intraday Range
        pivot = round((prev_high + prev_low + prev_close) / 3.0, 2)
        r1 = round(2 * pivot - prev_low, 2)
        s1 = round(2 * pivot - prev_high, 2)
        r2 = round(pivot + (prev_high - prev_low), 2)

        expected_high = round(max(day_high, day_open + 1.2 * atr, ltp + 0.65 * atr, r1), 2)
        expected_low = round(min(day_low, day_open - 1.2 * atr, ltp - 0.65 * atr, s1), 2)
        breakout_trigger = round(max(day_high, pivot) * 1.002, 2)
        stop_loss = round(max(0.05, min(day_low, ltp - 0.6 * atr)), 2)
        target_1 = round(ltp + 0.75 * atr, 2)
        upside_pct = round(((expected_high - ltp) / ltp) * 100.0, 2) if ltp > 0 else 0.0

        # Intraday Range Position (0 = Day Low, 100 = Day High)
        day_span = max(0.05, day_high - day_low)
        range_pos = round(min(100.0, max(0.0, ((ltp - day_low) / day_span) * 100.0)), 1)

        # Classify Intraday Setup & Upcoming Momentum Flag
        is_upcoming = (vol_surge >= 1.15 and 0.3 <= pct_change <= 4.2 and upside_pct >= 1.2 and range_pos >= 52.0)
        if pct_change >= 2.2 and vol_surge >= 1.3 and range_pos >= 70.0:
            setup = "BREAKOUT ▲"
            bias = "BULLISH"
        elif is_upcoming:
            setup = "UPCOMING SURGE"
            bias = "BULLISH"
        elif pct_change >= 1.5:
            setup = "MOMENTUM ▲"
            bias = "BULLISH"
        elif pct_change <= -2.0 and vol_surge >= 1.25:
            setup = "SHORT FADE ▼"
            bias = "BEARISH"
        elif pct_change <= -1.0 and rsi < 42.0:
            setup = "REVERSAL WATCH"
            bias = "NEUTRAL"
        else:
            setup = "RANGE BUILD"
            bias = "BULLISH" if pct_change >= 0 else "BEARISH"

        # Priority Score favoring: Low Share Price + High % Change + Volume Surge + Upside Room
        if ltp <= 100:
            price_bonus = 28.0
            price_tier = "UNDER ₹100"
        elif ltp <= 250:
            price_bonus = 22.0
            price_tier = "UNDER ₹250"
        elif ltp <= 500:
            price_bonus = 14.0
            price_tier = "UNDER ₹500"
        else:
            price_bonus = 6.0
            price_tier = "MID/LARGE"

        chg_score = min(36.0, abs(pct_change) * 6.5)
        vol_score = min(24.0, vol_surge * 9.5)
        upside_score = min(12.0, max(0.0, upside_pct) * 3.5)
        priority_score = round(price_bonus + chg_score + vol_score + upside_score, 1)

        return {
            "symbol": clean_sym,
            "name": name or meta.get("shortName") or clean_sym,
            "sector": sector,
            "ltp": round(ltp, 2),
            "prev_close": round(prev_close, 2),
            "change": change,
            "pct_change": pct_change,
            "day_open": round(day_open, 2),
            "day_high": round(day_high, 2),
            "day_low": round(day_low, 2),
            "volume": vol,
            "avg_vol_20d": int(avg_vol),
            "vol_surge": vol_surge,
            "atr_14": atr,
            "rsi_14": rsi,
            "pivot": pivot,
            "r1": r1,
            "r2": r2,
            "s1": s1,
            "expected_high": expected_high,
            "expected_low": expected_low,
            "breakout_trigger": breakout_trigger,
            "target_1": target_1,
            "stop_loss": stop_loss,
            "upside_pct": upside_pct,
            "range_pos": range_pos,
            "setup": setup,
            "bias": bias,
            "is_upcoming": is_upcoming,
            "price_tier": price_tier,
            "priority_score": priority_score,
            "updated_at": datetime.datetime.now().strftime("%H:%M:%S"),
        }
    except Exception:
        return None


def scan_nse_intraday_universe() -> List[dict]:
    """Concurrently scans all 36 NSE intraday stocks and sorts by Intraday Priority Score."""
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(fetch_single_nse_stock, sym, name, sec) for sym, name, sec in NSE_INTRADAY_UNIVERSE]
        for f in concurrent.futures.as_completed(futs):
            item = f.result()
            if item:
                results.append(item)

    results.sort(key=lambda x: x["priority_score"], reverse=True)
    return results


def _classify_news(title: str) -> tuple[str, str]:
    low = title.lower()
    bull_kw = ["surge", "jump", "rally", "gain", "high", "boom", "buy", "upgrade", "profit", "beat", "roar", "soar", "breakout", "up "]
    bear_kw = ["fall", "drop", "crash", "slump", "sell", "loss", "cut", "downgrade", "offload", "plunge", "decline", "weak", "down "]
    if any(k in low for k in bull_kw):
        return "BULLISH", "green"
    if any(k in low for k in bear_kw):
        return "BEARISH", "red"
    if any(k in low for k in ["rbi", "fed", "gdp", "inflation", "ipo", "sebi", "nifty", "sensex"]):
        return "MACRO", "cyan"
    return "STOCKS", "amber"


def _extract_tickers(title: str) -> List[str]:
    upper = title.upper()
    hits = []
    for sym, name, _ in NSE_INTRADAY_UNIVERSE:
        if sym in upper or name.split()[0].upper() in upper:
            hits.append(sym)
    for extra in ["NIFTY", "SENSEX", "BANKNIFTY", "RELIANCE", "TCS", "INFY", "HDFC", "ICICI", "ITC", "TATA", "ADANI"]:
        if extra in upper and extra not in hits:
            hits.append(extra)
    return hits[:3]


def fetch_live_indian_news(limit: int = 24) -> List[dict]:
    """
    Fetches real-time Indian market news directly from Economic Times & LiveMint RSS feeds.
    Sorted newest-first in IST.
    """
    all_items = []
    seen_titles = set()

    def _pull(source_name: str, url: str) -> List[dict]:
        rows = []
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                root = ET.fromstring(resp.read())
            for it in root.findall("./channel/item")[:18]:
                title = (it.findtext("title") or "").strip()
                link = (it.findtext("link") or "").strip()
                pub = (it.findtext("pubDate") or "").strip()
                if not title:
                    continue
                ts_epoch = time.time()
                ist_str = datetime.datetime.now().strftime("%d %b · %H:%M")
                if pub:
                    try:
                        dt = email.utils.parsedate_to_datetime(pub)
                        ts_epoch = dt.timestamp()
                        ist_dt = dt.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
                        ist_str = ist_dt.strftime("%d %b · %H:%M IST")
                    except Exception:
                        pass
                sentiment, tone = _classify_news(title)
                rows.append({
                    "title": title,
                    "link": link,
                    "source": source_name,
                    "pub_ist": ist_str,
                    "ts_epoch": ts_epoch,
                    "sentiment": sentiment,
                    "tone": tone,
                    "tickers": _extract_tickers(title),
                })
        except Exception:
            pass
        return rows

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_pull, src, u) for src, u in RSS_SOURCES]
        for f in concurrent.futures.as_completed(futs):
            for item in f.result():
                key = item["title"].lower()[:70]
                if key not in seen_titles:
                    seen_titles.add(key)
                    all_items.append(item)

    all_items.sort(key=lambda x: x["ts_epoch"], reverse=True)
    return all_items[:limit]
