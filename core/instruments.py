"""
core/instruments.py — Unified NSE & BSE Cash Equity Instrument Identity Registry.
Tracks exchange-qualified instruments (NSE:<SYMBOL>, BSE:<SYMBOL>), optional verified ISIN /
exchange scrip IDs, security status, duplicate rejection, and verified cross-exchange mapping.
"""

from __future__ import annotations

import csv
import datetime
import io
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Set, Tuple

import requests
from loguru import logger

from config import CASH_UNIVERSE, DATA_DIR
from core.storage import IST, now_ist_str


NSE_EQUITY_CSV_URL = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_CACHE_PATH = os.path.join(DATA_DIR, "nse_equity_list.csv")
BSE_EQUITY_API_URL = (
    "https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w"
    "?Group=&Scripcode=&industry=&segment=Equity&status=Active"
)
BSE_CACHE_PATH = os.path.join(DATA_DIR, "bse_equity_list.csv")
BSE_FALLBACK_PATH = os.path.join(os.path.dirname(__file__), "data", "bse_equity_fallback.csv")
_CACHE_MAX_AGE_SEC = 12 * 3600


class SecurityStatus(str, Enum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"
    DELISTED = "DELISTED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class InstrumentIdentity:
    exchange: str                  # "NSE" | "BSE"
    symbol: str                    # Exchange trading symbol (or BSE scrip ID / symbol)
    company_name: str
    segment: str = "EQ"
    status: str = SecurityStatus.ACTIVE.value
    instrument_id: Optional[str] = None      # ISIN or verified exchange scrip code
    isin: Optional[str] = None
    sector: str = "Cash EQ"
    listing_date: str = ""
    is_new: bool = False
    source: str = "unknown"
    updated_at: str = ""
    provider_symbols: Dict[str, str] = field(default_factory=dict)

    @property
    def canonical_key(self) -> str:
        return f"{self.exchange}:{self.symbol}"

    @property
    def is_eligible_for_scan(self) -> bool:
        return self.status == SecurityStatus.ACTIVE.value and self.segment == "EQ"

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["canonical_key"] = self.canonical_key
        d["is_eligible_for_scan"] = self.is_eligible_for_scan
        return d


def _normalize_status(raw_status: Any) -> str:
    txt = str(raw_status or "ACTIVE").strip().upper()
    if txt in ("SUSPENDED", "SUSPEND", "HALTED", "S"):
        return SecurityStatus.SUSPENDED.value
    if txt in ("DELISTED", "INACTIVE", "D", "CLOSED"):
        return SecurityStatus.DELISTED.value
    if txt in ("UNAVAILABLE", "UNKNOWN"):
        return SecurityStatus.UNAVAILABLE.value
    return SecurityStatus.ACTIVE.value


def _infer_sector(name: str, default: str = "Cash EQ") -> str:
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


def default_yfinance_symbol(exchange: str, symbol: str) -> Optional[str]:
    ex = str(exchange or "").upper().strip()
    sym = str(symbol or "").upper().strip()
    if not sym:
        return None
    if sym.startswith("^") or "=" in sym:
        return sym
    if ex == "NSE":
        return sym if sym.endswith(".NS") else f"{sym.removesuffix('.BO')}.NS"
    if ex == "BSE":
        return sym if sym.endswith(".BO") else f"{sym.removesuffix('.NS')}.BO"
    return None


class InstrumentRegistry:
    """
    Central multi-exchange equity registry preserving strict NSE vs BSE separation.
    Equivalent listings across exchanges are linked ONLY via verified matching ISINs.
    """

    def __init__(self):
        self._by_key: Dict[str, InstrumentIdentity] = {}
        self._isin_links: Dict[str, Dict[str, str]] = {}
        self.duplicates_rejected: int = 0
        self.invalid_rejected: int = 0
        self.sources: Dict[str, Dict[str, Any]] = {}
        self.updated_at: str = now_ist_str()

    def register(self, inst: InstrumentIdentity, allow_override: bool = False) -> Tuple[bool, Optional[str]]:
        ex = str(inst.exchange or "").upper().strip()
        sym = str(inst.symbol or "").strip().upper()
        if ex not in ("NSE", "BSE"):
            self.invalid_rejected += 1
            return False, f"Unsupported exchange '{inst.exchange}'"
        if not sym or not re.match(r"^[A-Z0-9&-]{1,24}$", sym):
            self.invalid_rejected += 1
            return False, f"Invalid symbol '{inst.symbol}' on {ex}"

        key = f"{ex}:{sym}"
        if key in self._by_key and not allow_override:
            self.duplicates_rejected += 1
            return False, f"Duplicate instrument ignored: {key}"

        yf_sym = inst.provider_symbols.get("yfinance") or default_yfinance_symbol(ex, sym)
        providers = dict(inst.provider_symbols)
        if yf_sym:
            providers["yfinance"] = yf_sym

        clean_inst = InstrumentIdentity(
            exchange=ex,
            symbol=sym,
            company_name=str(inst.company_name or sym).strip(),
            segment=str(inst.segment or "EQ").upper().strip(),
            status=_normalize_status(inst.status),
            instrument_id=(str(inst.instrument_id).strip().upper() if inst.instrument_id else None),
            isin=(str(inst.isin).strip().upper() if inst.isin else None),
            sector=str(inst.sector or f"{ex} EQ").strip(),
            listing_date=str(inst.listing_date or "").strip(),
            is_new=bool(inst.is_new),
            source=str(inst.source or "registry").strip(),
            updated_at=str(inst.updated_at or self.updated_at),
            provider_symbols=providers,
        )
        self._by_key[key] = clean_inst

        if clean_inst.isin and re.match(r"^INE[A-Z0-9]{9}$", clean_inst.isin):
            links = self._isin_links.setdefault(clean_inst.isin, {})
            # Do not overwrite different symbol on same exchange silently via ISIN
            links.setdefault(ex, key)

        return True, None

    def get(self, symbol: str, exchange: str = "NSE") -> Optional[InstrumentIdentity]:
        ex = str(exchange or "NSE").upper().strip()
        raw = str(symbol or "").strip().upper()
        if raw.endswith(".NS"):
            if exchange and ex != "NSE":
                return None
            ex = "NSE"
            raw = raw[:-3]
        elif raw.endswith(".BO"):
            if exchange and ex != "BSE":
                return None
            ex = "BSE"
            raw = raw[:-3]
        return self._by_key.get(f"{ex}:{raw}")

    def resolve(self, identifier: str, exchange: Optional[str] = None) -> Dict[str, Any]:
        """
        Resolve symbol/suffix without EVER silently mapping BSE <-> NSE.
        Accepts 'RELIANCE.NS', 'RELIANCE.BO', 'BSE:TCS', 'NSE:TCS', or explicit (symbol, exchange).
        """
        raw = str(identifier or "").strip().upper()
        if not raw:
            return {"ok": False, "error": "Empty symbol identifier", "instrument": None}

        parsed_ex = str(exchange).upper().strip() if exchange else None
        sym = raw

        if ":" in raw and raw.split(":", 1)[0] in ("NSE", "BSE"):
            pref_ex, pref_sym = raw.split(":", 1)
            if parsed_ex and parsed_ex != pref_ex:
                return {
                    "ok": False,
                    "error": f"Exchange mismatch: identifier specifies {pref_ex} but requested {parsed_ex}",
                    "instrument": None,
                }
            parsed_ex = pref_ex
            sym = pref_sym
        elif raw.endswith(".NS"):
            if parsed_ex and parsed_ex != "NSE":
                return {
                    "ok": False,
                    "error": f"Exchange mismatch: '{raw}' is an NSE symbol, cannot map to {parsed_ex}",
                    "instrument": None,
                }
            parsed_ex = "NSE"
            sym = raw[:-3]
        elif raw.endswith(".BO"):
            if parsed_ex and parsed_ex != "BSE":
                return {
                    "ok": False,
                    "error": f"Exchange mismatch: '{raw}' is a BSE symbol, cannot map to {parsed_ex}",
                    "instrument": None,
                }
            parsed_ex = "BSE"
            sym = raw[:-3]

        target_ex = parsed_ex or "NSE"
        if target_ex not in ("NSE", "BSE"):
            return {"ok": False, "error": f"Unsupported exchange '{target_ex}'", "instrument": None}

        inst = self._by_key.get(f"{target_ex}:{sym}")
        if inst is None:
            return {
                "ok": False,
                "error": f"Unverified or missing {target_ex} symbol '{sym}' (no cross-exchange fallback applied).",
                "instrument": None,
            }
        if inst.status != SecurityStatus.ACTIVE.value:
            return {
                "ok": False,
                "error": f"Instrument {inst.canonical_key} is {inst.status}.",
                "instrument": inst,
            }
        return {"ok": True, "error": None, "instrument": inst}

    def get_equivalent_listing(self, exchange: str, symbol: str, target_exchange: str) -> Optional[InstrumentIdentity]:
        """Return equivalent company listing on target_exchange ONLY via verified matching ISIN."""
        src = self.get(symbol, exchange=exchange)
        t_ex = str(target_exchange or "").upper().strip()
        if not src or not src.isin or t_ex not in ("NSE", "BSE"):
            return None
        target_key = self._isin_links.get(src.isin, {}).get(t_ex)
        return self._by_key.get(target_key) if target_key else None

    def list_instruments(
        self,
        exchange: Optional[str] = None,
        eligible_only: bool = True,
    ) -> List[InstrumentIdentity]:
        ex = str(exchange).upper().strip() if exchange else None
        out = [
            inst
            for inst in self._by_key.values()
            if (ex is None or inst.exchange == ex) and (not eligible_only or inst.is_eligible_for_scan)
        ]
        out.sort(key=lambda x: (x.exchange, x.symbol))
        return out

    def coverage_summary(self) -> Dict[str, Any]:
        all_items = list(self._by_key.values())
        by_ex: Dict[str, Dict[str, int]] = {}
        for ex in ("NSE", "BSE"):
            ex_items = [x for x in all_items if x.exchange == ex]
            by_ex[ex] = {
                "total": len(ex_items),
                "active": sum(1 for x in ex_items if x.status == SecurityStatus.ACTIVE.value),
                "inactive": sum(1 for x in ex_items if x.status != SecurityStatus.ACTIVE.value),
            }
        verified_cross_links = sum(1 for links in self._isin_links.values() if "NSE" in links and "BSE" in links)
        return {
            "total_registered": len(all_items),
            "eligible_active": sum(1 for x in all_items if x.is_eligible_for_scan),
            "by_exchange": by_ex,
            "verified_nse_bse_isin_links": verified_cross_links,
            "duplicates_rejected": self.duplicates_rejected,
            "invalid_rejected": self.invalid_rejected,
            "sources": self.sources,
            "updated_at": self.updated_at,
        }


def _read_csv_rows(text: str) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        norm = {str(k).strip().upper(): str(v or "").strip() for k, v in row.items() if k is not None}
        if norm:
            out.append(norm)
    return out


def load_bse_master_rows(force_refresh: bool = False) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    """
    Attempt to load verified BSE Equity Scrip Master rows from cached CSV or public BSE API.
    Never invents BSE scrip IDs when offline or throttled.
    """
    now_ts = datetime.datetime.now().timestamp()
    if (
        not force_refresh
        and os.path.exists(BSE_CACHE_PATH)
        and (now_ts - os.path.getmtime(BSE_CACHE_PATH)) < _CACHE_MAX_AGE_SEC
    ):
        try:
            with open(BSE_CACHE_PATH, "r", encoding="utf-8", errors="ignore") as f:
                rows = _read_csv_rows(f.read())
            if rows:
                return rows, {"status": "OK", "source": "bse_cache_csv", "count": len(rows), "error": None}
        except Exception as exc:
            logger.debug(f"BSE CSV cache read skipped: {exc}")

    try:
        resp = requests.get(
            BSE_EQUITY_API_URL,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/126.0",
                "Referer": "https://www.bseindia.com/",
                "Accept": "application/json",
            },
            timeout=6.0,
        )
        if resp.status_code == 200:
            payload = resp.json()
            raw_list = payload if isinstance(payload, list) else payload.get("Table", []) if isinstance(payload, dict) else []
            norm_rows: List[Dict[str, str]] = []
            for r in raw_list:
                if not isinstance(r, dict):
                    continue
                scrip_id = str(r.get("scrip_id") or r.get("Scrip_Name") or r.get("SYMBOL") or "").strip().upper()
                scrip_cd = str(r.get("SCRIP_CD") or r.get("ScripCode") or r.get("INSTRUMENT_ID") or "").strip()
                name = str(r.get("Issuer_Name") or r.get("LONG_NAME") or r.get("Scrip_Name") or scrip_id).strip()
                isin = str(r.get("ISIN_NUMBER") or r.get("ISIN") or "").strip().upper()
                status = str(r.get("Status") or "ACTIVE").strip().upper()
                sym = scrip_id or scrip_cd
                if sym:
                    norm_rows.append({
                        "SYMBOL": sym,
                        "INSTRUMENT_ID": scrip_cd or isin,
                        "ISIN": isin,
                        "COMPANY_NAME": name,
                        "STATUS": status,
                        "SEGMENT": "EQ",
                    })
            if norm_rows:
                try:
                    with open(BSE_CACHE_PATH, "w", encoding="utf-8", newline="") as f:
                        writer = csv.DictWriter(f, fieldnames=["SYMBOL", "INSTRUMENT_ID", "ISIN", "COMPANY_NAME", "STATUS", "SEGMENT"])
                        writer.writeheader()
                        writer.writerows(norm_rows)
                except Exception:
                    pass
                return norm_rows, {"status": "OK", "source": "bse_public_master_api", "count": len(norm_rows), "error": None}
    except Exception as exc:
        logger.debug(f"BSE scrip master fetch skipped: {exc}")

    if os.path.exists(BSE_CACHE_PATH):
        try:
            with open(BSE_CACHE_PATH, "r", encoding="utf-8", errors="ignore") as f:
                rows = _read_csv_rows(f.read())
            if rows:
                return rows, {"status": "CACHED_STALE", "source": "bse_cache_csv", "count": len(rows), "error": "Live BSE master unreachable; using cached CSV"}
        except Exception:
            pass

    if os.path.exists(BSE_FALLBACK_PATH):
        try:
            with open(BSE_FALLBACK_PATH, "r", encoding="utf-8", errors="ignore") as f:
                rows = _read_csv_rows(f.read())
            if rows:
                return rows, {
                    "status": "FALLBACK_SNAPSHOT",
                    "source": "bse_versioned_fallback_csv",
                    "count": len(rows),
                    "error": "Live BSE master unreachable; using versioned verified BSE equity snapshot",
                }
        except Exception as exc:
            logger.debug(f"BSE bundled fallback snapshot read skipped: {exc}")

    return [], {
        "status": "UNAVAILABLE",
        "source": "none",
        "count": 0,
        "error": "No cached or live BSE equity scrip master available (corporate announcements do not populate price universe).",
    }


def build_instrument_registry(
    nse_rows: List[Dict[str, str]],
    bse_rows: Optional[List[Dict[str, str]]] = None,
    nse_source_meta: Optional[Dict[str, Any]] = None,
    bse_source_meta: Optional[Dict[str, Any]] = None,
) -> InstrumentRegistry:
    reg = InstrumentRegistry()
    now_str = now_ist_str()
    reg.updated_at = now_str

    # 1. Seed core CASH_UNIVERSE as verified NSE baseline equities
    for item in CASH_UNIVERSE:
        reg.register(
            InstrumentIdentity(
                exchange="NSE",
                symbol=item["symbol"].upper(),
                company_name=item["name"],
                segment="EQ",
                status=SecurityStatus.ACTIVE.value,
                sector=item["sector"],
                source="core_cash_universe",
                updated_at=now_str,
            )
        )

    # 2. Load NSE EQUITY_L rows cleanly (updates ISIN/listing metadata where present)
    for row in nse_rows:
        sym = (row.get("SYMBOL") or "").strip().upper()
        series = (row.get("SERIES") or "").strip().upper()
        if not sym or series not in ("EQ", "BE", ""):
            continue
        isin = (row.get("ISIN NUMBER") or row.get("ISIN") or "").strip().upper() or None
        name = " ".join((row.get("NAME OF COMPANY") or row.get("COMPANY_NAME") or sym).split())
        list_dt = (row.get("DATE OF LISTING") or "").strip()
        existing = reg.get(sym, exchange="NSE")
        reg.register(
            InstrumentIdentity(
                exchange="NSE",
                symbol=sym,
                company_name=existing.company_name if existing else name,
                segment="EQ",
                status=_normalize_status(row.get("STATUS") or "ACTIVE"),
                instrument_id=isin or (existing.instrument_id if existing else None),
                isin=isin or (existing.isin if existing else None),
                sector=existing.sector if existing else _infer_sector(name, "NSE EQ"),
                listing_date=list_dt,
                source="nse_equity_l_csv",
                updated_at=now_str,
            ),
            allow_override=existing is not None,
        )

    # 3. Load BSE cash equity rows strictly under exchange="BSE" (never overwriting NSE)
    for row in (bse_rows or []):
        sym = (row.get("SYMBOL") or row.get("SCRIP_ID") or "").strip().upper()
        if not sym:
            continue
        isin = (row.get("ISIN") or row.get("ISIN_NUMBER") or "").strip().upper() or None
        inst_id = (row.get("INSTRUMENT_ID") or row.get("SCRIP_CD") or "").strip() or isin
        name = " ".join((row.get("COMPANY_NAME") or row.get("LONG_NAME") or sym).split())
        seg = (row.get("SEGMENT") or "EQ").strip().upper()
        reg.register(
            InstrumentIdentity(
                exchange="BSE",
                symbol=sym,
                company_name=name,
                segment=seg if seg in ("EQ", "EQUITY") else seg,
                status=_normalize_status(row.get("STATUS") or "ACTIVE"),
                instrument_id=inst_id,
                isin=isin,
                sector=_infer_sector(name, "BSE EQ"),
                source="bse_equity_master",
                updated_at=now_str,
            )
        )

    reg.sources = {
        "NSE": nse_source_meta or {"status": "OK", "count": len(nse_rows)},
        "BSE": bse_source_meta or {"status": "OK" if bse_rows else "UNAVAILABLE", "count": len(bse_rows or [])},
    }
    return reg
