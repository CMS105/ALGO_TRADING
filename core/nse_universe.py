"""
core/nse_universe.py — Complete NSE Cash Equity Registry (Small-Cap, Mid-Cap, Large-Cap, & New IPOs).
Downloads and caches official NSE EQUITY_L.csv (~2,600+ listed EQ/BE stocks) locally so:
1. NewsAgent matches ANY listed Indian equity (not just top 40 blue-chips).
2. Market Scanner sweeps live exchange-wide gainers/losers/volume + news catalysts + new IPOs + rolling 2,600+ equity coverage.
"""

import csv
import datetime
import io
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from loguru import logger

from config import CASH_UNIVERSE, DATA_DIR, SYMBOL_ALIASES
from core.instruments import (
    InstrumentRegistry,
    build_instrument_registry,
    load_bse_master_rows,
)
from core.storage import IST

NSE_EQUITY_CSV_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_CACHE_PATH = os.path.join(DATA_DIR, "nse_equity_list.csv")
_CACHE_MAX_AGE_SEC = 12 * 3600  # Refresh official NSE master list twice daily at most

# Ambiguous short words that happen to be valid NSE tickers or uppercase words in English headlines
_AMBIGUOUS_TICKERS = {
    "IT", "ON", "OR", "IN", "AT", "BY", "AS", "AI", "BE", "SO", "TO", "DO", "NO", "IF",
    "UP", "HE", "WE", "ME", "MY", "OF", "IS", "AM", "PM", "AN", "ALL", "ARE", "CAN", "FOR",
    "THE", "NEW", "TOP", "LOW", "HIGH", "BUY", "SELL", "HOLD", "NEWS", "INDIA", "DATA", "LIVE",
    "BANK", "AUTO", "GAS", "OIL", "POWER", "GOLD", "SILVER", "STAR", "PLUS", "FAST", "GOOD",
    "BEST", "NEXT", "ONE", "TWO", "MAX", "MIN", "CARE", "LIFE", "HOME", "TECH", "SOFT",
    "NET", "WEB", "APP", "TAX", "GST", "RBI", "SEBI", "NSE", "BSE", "IPO", "FII", "DII",
}

_STOP_COMPANY_WORDS = {"LIMITED", "LTD", "INDIA", "INDUSTRIES", "CORPORATION", "ENTERPRISES", "SERVICES", "FINANCE", "SOLUTIONS", "SYSTEMS", "GLOBAL", "TECH", "INFRA", "CAPITAL", "HOLDINGS"}

_lock = threading.Lock()
_cached_registry: Optional[Dict[str, Any]] = None
_cached_unified_registry: Optional[InstrumentRegistry] = None
_cached_loaded_ts: float = 0.0


def _infer_sector(name: str, default: str = "NSE EQ") -> str:
    up = (name or "").upper()
    if any(k in up for k in ("BANK", "FINANC", "FINSERV", "HOUSING", "CAPITAL", "CREDIT", "LEASING", "INSUR")):
        return "Finance"
    if any(k in up for k in ("PHARMA", "LAB", "HEALTH", "HOSPITAL", "BIO", "MED")):
        return "Pharma"
    if any(k in up for k in ("TECH", "SOFT", "INFO", "SYSTEMS", "CYBER", "DIGITAL")):
        return "IT"
    if any(k in up for k in ("POWER", "ENERGY", "SOLAR", "RENEW", "WIND", "GRID", "ELECTRIC")):
        return "Power"
    if any(k in up for k in ("STEEL", "METAL", "ALUMIN", "COPPER", "MINING", "COAL", "MINERAL", "ZINC")):
        return "Metals"
    if any(k in up for k in ("AUTO", "MOTOR", "TYRE", "FORG", "GEAR", "TRAC")):
        return "Auto"
    if any(k in up for k in ("DEFEN", "AERO", "DYNAM", "SHIP", "RAIL", "WAGON")):
        return "Defence/Rail"
    if any(k in up for k in ("INFRA", "CONST", "CEMENT", "ENGIN", "PROJ", "BUILD", "REALTY", "ESTATE")):
        return "Infra"
    if any(k in up for k in ("CHEM", "FERT", "AGRO", "POLY", "PLAST")):
        return "Chemicals"
    if any(k in up for k in ("FOOD", "BEVER", "SUGAR", "TEA", "HOTEL", "RETAIL", "FASHION", "APPAREL", "TEXTIL", "CONSUME")):
        return "Consumer"
    return default


def _parse_listing_days_ago(raw_date: str, today_date: datetime.date) -> Optional[int]:
    txt = (raw_date or "").strip()
    if not txt:
        return None
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d"):
        try:
            d = datetime.datetime.strptime(txt, fmt).date()
            return (today_date - d).days
        except ValueError:
            continue
    return None


def _build_registry_from_rows(rows: List[Dict[str, str]]) -> Dict[str, Any]:
    symbols: List[str] = []
    eq_set: Set[str] = set()
    meta_by_sym: Dict[str, Dict[str, Any]] = {}
    name_phrases: List[Tuple[str, str]] = []
    recent_ipos: List[Dict[str, Any]] = []
    today_date = datetime.datetime.now(IST).date()

    # Seed curated CASH_UNIVERSE first so known sectors/names take precedence cleanly
    for item in CASH_UNIVERSE:
        sym = item["symbol"].upper()
        eq_set.add(sym)
        meta_by_sym[sym] = {
            "symbol": sym,
            "name": item["name"],
            "sector": item["sector"],
            "listing_date": "",
            "is_new": False,
        }

    for row in rows:
        sym = (row.get("SYMBOL") or "").strip().upper()
        series = (row.get("SERIES") or "").strip().upper()
        name = " ".join((row.get("NAME OF COMPANY") or "").split())
        list_dt = (row.get("DATE OF LISTING") or "").strip()
        isin = (row.get("ISIN NUMBER") or row.get("ISIN") or "").strip().upper()
        if not sym or series not in ("EQ", "BE", "") or not re.match(r"^[A-Z0-9&-]{2,20}$", sym):
            continue
        days_listed = _parse_listing_days_ago(list_dt, today_date)
        is_new = days_listed is not None and 0 <= days_listed <= 180
        eq_set.add(sym)
        if sym not in meta_by_sym:
            meta_by_sym[sym] = {
                "symbol": sym,
                "name": name or sym,
                "sector": _infer_sector(name, "New IPO" if is_new else "NSE EQ"),
                "listing_date": list_dt,
                "is_new": is_new,
                "isin": isin or None,
            }
        else:
            meta_by_sym[sym]["listing_date"] = list_dt
            meta_by_sym[sym]["is_new"] = is_new
            if isin:
                meta_by_sym[sym]["isin"] = isin
        if is_new:
            recent_ipos.append({**meta_by_sym[sym], "_days_listed": days_listed})

        # Index distinctive company names (>= 6 chars after stripping LTD/INDIA boilerplate) for news matching
        clean_words = [w for w in re.sub(r"[^A-Z0-9\s]", " ", name.upper()).split() if w not in _STOP_COMPANY_WORDS]
        phrase = " ".join(clean_words[:2]).strip()
        if len(phrase) >= 6 and phrase not in _AMBIGUOUS_TICKERS:
            name_phrases.append((f" {phrase} ", sym))

    symbols = sorted(eq_set)
    recent_ipos.sort(key=lambda x: x.get("_days_listed", 999))
    # Sort longer phrases first so multi-word company names match cleanly before shorter words
    name_phrases.sort(key=lambda p: len(p[0]), reverse=True)

    return {
        "symbols": symbols,
        "eq_set": eq_set,
        "meta_by_sym": meta_by_sym,
        "name_phrases": name_phrases,
        "recent_ipos": recent_ipos[:40],
        "count": len(symbols),
    }


def _read_csv_text(text: str) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        norm = {str(k).strip().upper(): str(v or "").strip() for k, v in row.items() if k is not None}
        if norm.get("SYMBOL"):
            out.append(norm)
    return out


def get_nse_universe(force_refresh: bool = False) -> Dict[str, Any]:
    """Return cached official NSE all-equities registry + unified NSE/BSE InstrumentRegistry."""
    global _cached_registry, _cached_unified_registry, _cached_loaded_ts
    now_ts = time.time()
    with _lock:
        if not force_refresh and _cached_registry is not None and (now_ts - _cached_loaded_ts) < _CACHE_MAX_AGE_SEC:
            return _cached_registry

    rows: List[Dict[str, str]] = []
    nse_src_meta: Dict[str, Any] = {"status": "CORE_ONLY", "source": "core_cash_universe", "count": len(CASH_UNIVERSE), "error": None}
    cache_fresh = (
        os.path.exists(NSE_CACHE_PATH)
        and (now_ts - os.path.getmtime(NSE_CACHE_PATH)) < _CACHE_MAX_AGE_SEC
        and not force_refresh
    )
    if cache_fresh:
        try:
            with open(NSE_CACHE_PATH, "r", encoding="utf-8", errors="ignore") as f:
                rows = _read_csv_text(f.read())
            if rows:
                nse_src_meta = {"status": "OK", "source": "nse_cache_csv", "count": len(rows), "error": None}
        except Exception as exc:
            logger.debug(f"NSE CSV disk cache read skipped: {exc}")

    if not rows:
        try:
            resp = requests.get(
                NSE_EQUITY_CSV_URL,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0"},
                timeout=8.0,
            )
            if resp.status_code == 200 and "SYMBOL" in resp.text[:200]:
                rows = _read_csv_text(resp.text)
                if len(rows) > 100:
                    try:
                        with open(NSE_CACHE_PATH, "w", encoding="utf-8") as f:
                            f.write(resp.text)
                    except Exception:
                        pass
                    nse_src_meta = {"status": "OK", "source": "nse_equity_l_csv", "count": len(rows), "error": None}
                    logger.info(f"Loaded full NSE equity universe: {len(rows)} stocks (Small/Mid/Large/New IPOs)")
        except Exception as exc:
            nse_src_meta = {"status": "FALLBACK", "source": "core_cash_universe", "count": len(CASH_UNIVERSE), "error": str(exc)}
            logger.debug(f"NSE EQUITY_L download fallback to disk/core list: {exc}")

    if not rows and os.path.exists(NSE_CACHE_PATH):
        try:
            with open(NSE_CACHE_PATH, "r", encoding="utf-8", errors="ignore") as f:
                rows = _read_csv_text(f.read())
            if rows:
                nse_src_meta = {"status": "CACHED_STALE", "source": "nse_cache_csv", "count": len(rows), "error": None}
        except Exception:
            rows = []

    bse_rows, bse_src_meta = load_bse_master_rows(force_refresh=force_refresh)
    reg = _build_registry_from_rows(rows)
    unified = build_instrument_registry(
        nse_rows=rows,
        bse_rows=bse_rows,
        nse_source_meta=nse_src_meta,
        bse_source_meta=bse_src_meta,
    )
    reg["registry"] = unified
    reg["coverage"] = unified.coverage_summary()
    with _lock:
        _cached_registry = reg
        _cached_unified_registry = unified
        _cached_loaded_ts = now_ts
    return reg


def get_unified_instrument_registry(force_refresh: bool = False) -> InstrumentRegistry:
    """Return central NSE/BSE InstrumentRegistry."""
    reg = get_nse_universe(force_refresh=force_refresh)
    return reg["registry"]


def match_tickers_in_text(text: str, explicit: str = "") -> List[str]:
    """Match any of the 2,600+ NSE cash stocks or company names inside news/announcements."""
    reg = get_nse_universe()
    eq_set: Set[str] = reg["eq_set"]
    found: List[str] = []

    exp = (explicit or "").strip().upper().replace(".NS", "")
    if exp and (exp in eq_set or re.match(r"^[A-Z0-9&-]{2,18}$", exp)):
        found.append(exp)

    upper = re.sub(r"[^A-Z0-9&\s]", " ", (text or "").upper())
    padded = f" {upper} "

    # 1. Token scan against all 2,600+ NSE symbols (O(words) in headline — ultra fast!)
    for tok in upper.split():
        if len(tok) < 3 or tok in _AMBIGUOUS_TICKERS:
            continue
        if tok in eq_set and tok not in found:
            found.append(tok)
            if len(found) >= 6:
                return found[:6]

    # 2. Aliases & distinctive company names across the whole NSE market
    for alias, sym in SYMBOL_ALIASES.items():
        if alias in upper and sym not in found:
            found.append(sym)
            if len(found) >= 6:
                return found[:6]

    for phrase, sym in reg["name_phrases"]:
        if phrase in padded and sym not in found:
            found.append(sym)
            if len(found) >= 6:
                return found[:6]

    if not found:
        for macro in ("NIFTY", "SENSEX", "BANKING", "INDIA", "RBI"):
            if macro in upper:
                found.append("MARKET")
                break
    return (found or ["MARKET"])[:6]
