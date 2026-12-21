"""
web_server.py — Unified FastAPI Cockpit Server (Real-Data Cash-Equity Intraday).
Bridges the 8-Agent NSE Cash-Segment backend behind the preserved
NSE-QUANT 3D Neural Cockpit frontend (pure decision-support, zero synthetic/paper simulation).

Run locally or on Render (render.yaml):
    python -u web_server.py
"""

import asyncio
import hmac
import json
import mimetypes
import os
import queue
import re
import time
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import uvicorn

from adapters.alert_adapter import process_whatsapp_webhook, verify_whatsapp_signature, verify_whatsapp_webhook
from adapters.yfinance_adapter import _parse_exchange_and_symbol
from config import BASE_DIR, settings
from core.jobs import build_system_health
from engine.orchestrator import MultiAgentOrchestrator

ORCH = MultiAgentOrchestrator()
WEB_DIR = os.path.join(BASE_DIR, "web")

# Explicit MIME types for 3D WebGL assets on Linux containers (e.g., Render)
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("model/gltf-binary", ".glb")
mimetypes.add_type("model/gltf+json", ".gltf")
mimetypes.add_type("text/plain", ".obj")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("image/webp", ".webp")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        ORCH.storage.upsert_heartbeat(
            "api",
            instance_id=f"api-{os.getpid()}",
            status="OPERATIONAL",
            pid=os.getpid(),
            meta={"role": settings.worker.SERVICE_ROLE, "embedded_workers": settings.worker.ENABLE_EMBEDDED_WORKERS},
        )
    except Exception:
        pass
    if settings.worker.ENABLE_EMBEDDED_WORKERS:
        ORCH.start_background_loops(force_embedded=True)
    else:
        # API-only deployments have no embedded market worker attached. Start
        # scanner warmup and hydrate default symbol analysis in the background.
        ORCH.start_market_data_refresh_loop()
        import threading

        def _hydrate_default_analysis():
            try:
                if not ORCH.latest_analysis:
                    ORCH.analyze_symbol(
                        ORCH.active_symbol or "RELIANCE",
                        timeframe=ORCH.active_timeframe or "5m",
                        enforce_time_rules=True,
                        prefer_cache=True,
                    )
            except Exception:
                pass

        threading.Thread(target=_hydrate_default_analysis, daemon=True, name="api-analysis-warmup").start()
    yield
    ORCH.stop_market_data_refresh_loop()
    ORCH.running = False
    ORCH.alerts.stop_telegram_bot()


app = FastAPI(
    title="DHANVIX // Cash-Equity Multi-Agent Cockpit",
    description="NSE/BSE Cash-Segment Intraday Assistant (NO F&O in main flow, Paper Mode default)",
    lifespan=lifespan,
)

_RAW_ALLOWED_ORIGINS = (os.getenv("ALLOWED_ORIGINS") or "").strip()
_APP_ENV_VAL = (os.getenv("APP_ENV") or os.getenv("ENV") or "development").strip().lower()
if _RAW_ALLOWED_ORIGINS:
    _CORS_ORIGINS = [o.strip() for o in _RAW_ALLOWED_ORIGINS.split(",") if o.strip() and o.strip() != "*"]
elif _APP_ENV_VAL != "production":
    _CORS_ORIGINS = ["http://127.0.0.1:8765", "http://localhost:8765"]
else:
    _CORS_ORIGINS = []

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Broker-Pin-Token"],
)


_PROTECTED_POST_PREFIXES = (
    "/api/capital",
    "/api/alerts/",
    "/api/backtest/",
    "/api/planner/",
    "/api/news/",
    "/api/paper/",
    "/api/validation/",
    "/api/rl/",
    "/api/broker/",
    "/api/daily-reports/",
    "/api/ai-learnings",
    "/api/assistant/push-daily",
    "/api/predictions/",
    "/api/trending/",
)


def _get_session_from_request(request: Request) -> Optional[dict]:
    tok = (request.cookies.get("dhanvix_session") or "").strip()
    if not tok:
        return None
    try:
        return ORCH.storage.get_auth_session(tok)
    except Exception:
        return None


@app.middleware("http")
async def _enforce_optional_api_auth(request: Request, call_next):
    expected = (os.getenv("DHANVIX_API_TOKEN") or os.getenv("API_AUTH_TOKEN") or getattr(settings, "API_AUTH_TOKEN", "") or "").strip()
    path = request.url.path or "/"
    auth_hdr = (request.headers.get("Authorization") or "").strip()
    bearer = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    x_key = (request.headers.get("X-API-Key") or "").strip()
    supplied = bearer or x_key
    token_ok = bool(expected and supplied and hmac.compare_digest(supplied, expected))
    session = _get_session_from_request(request)
    if expected and request.method.upper() == "POST" and any(path.startswith(p) for p in _PROTECTED_POST_PREFIXES):
        if not token_ok and not session:
            return JSONResponse({"ok": False, "detail": "Unauthorized: missing or invalid API token"}, status_code=401)
    if path.startswith("/api/") and not path.startswith("/api/auth/") and path not in ("/api/system-health", "/api/market-status"):
        try:
            has_user = ORCH.storage.has_registered_user()
        except Exception:
            has_user = False
        if has_user and not session and not token_ok:
            return JSONResponse({"ok": False, "detail": "Authentication required"}, status_code=401)
    return await call_next(request)


@app.middleware("http")
async def _no_store_ui_assets(request, call_next):
    response = await call_next(request)
    path = request.url.path or "/"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if path in ("/", "/index.html", "/preview.html") or path.endswith((".css", ".js", ".html")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


class RiskEvaluateRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=24)
    side: str = Field(..., min_length=1, max_length=12)   # BUY | SELL | LONG | SHORT
    entry_price: Optional[float] = Field(default=None, gt=0)
    price: Optional[float] = Field(default=None, gt=0)
    stop_loss: float = Field(default=0.0, ge=0)
    target_1: Optional[float] = Field(default=None, gt=0)
    target: Optional[float] = Field(default=None, gt=0)
    target_2: Optional[float] = Field(default=None, gt=0)
    qty: Optional[int] = Field(default=None, ge=1)
    requested_qty: Optional[int] = Field(default=None, ge=1)
    atr: Optional[float] = Field(default=None, gt=0)
    strategy: str = Field(default="MANUAL_RISK_CHECK", max_length=64)


class AlertTestRequest(BaseModel):
    channel: str = Field(default="ALL", min_length=1, max_length=24)
    symbol: str = Field(default="RELIANCE", min_length=1, max_length=24)
    message: str = Field(default="NSE Cash Assistant alert.", min_length=1, max_length=1000)
    priority: str = Field(default="default", max_length=16)


class CapitalConfigRequest(BaseModel):
    capital_inr: float = Field(..., gt=0, le=100_000_000.0)
    leverage_x: float = Field(default=5.0, ge=1.0, le=5.0)


class TelegramAutoRequest(BaseModel):
    enabled: bool = True


class AssistantChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    capital_inr: Optional[float] = Field(default=None, gt=0)
    max_price: Optional[float] = Field(default=None, gt=0)
    detailed: Optional[bool] = None


class PaperResetRequest(BaseModel):
    capital_inr: float = Field(default=100_000.0, gt=0, le=100_000_000.0)
    initial_capital_inr: Optional[float] = Field(default=None, gt=0, le=100_000_000.0)
    leverage_x: float = Field(default=1.0, ge=1.0, le=5.0)


class RLTrainRequest(BaseModel):
    trigger_mode: str = Field(default="MANUAL", max_length=24)
    symbol: str = Field(default="RELIANCE", max_length=24)
    exchange: str = Field(default="NSE", max_length=8)
    force: bool = False
    min_experiences: int = Field(default=12, ge=2, le=500)
    epochs: int = Field(default=12, ge=2, le=200)


class RLPromoteRequest(BaseModel):
    model_version: str = Field(..., min_length=1, max_length=120)
    approved_by: str = Field(default="operator", min_length=1, max_length=64)
    notes: str = Field(default="", max_length=500)
    approve: bool = False


class RLRollbackRequest(BaseModel):
    target_version: str = Field(..., min_length=1, max_length=120)
    rolled_back_by: str = Field(default="operator", min_length=1, max_length=64)
    reason: str = Field(default="Operator rollback to prior approved model", max_length=500)
    approve: bool = False


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=120)
    password: str = Field(..., min_length=6, max_length=120)
    pin: str = Field(..., min_length=4, max_length=4)


class PinLoginRequest(BaseModel):
    pin: str = Field(..., min_length=4, max_length=4)
    email: Optional[str] = Field(default=None, max_length=120)


class PasswordLoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=120)
    password: str = Field(..., min_length=1, max_length=120)


class TrendingRejectRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=32)
    exchange: Optional[str] = Field(default="NSE", max_length=8)


class TrendingResetRejectRequest(BaseModel):
    symbol: Optional[str] = Field(default=None, max_length=32)


def _set_auth_cookie(response: JSONResponse, token: str) -> JSONResponse:
    response.set_cookie(
        key="dhanvix_session",
        value=token,
        max_age=7 * 86400,
        httponly=True,
        samesite="lax",
        path="/",
    )
    return response


def _set_trusted_device_cookie(response: JSONResponse, device_token: str) -> JSONResponse:
    if device_token:
        response.set_cookie(
            key="dhanvix_device",
            value=device_token,
            max_age=90 * 86400,
            httponly=True,
            samesite="lax",
            path="/",
        )
    return response


def _get_trusted_device_from_request(request: Request) -> Optional[dict]:
    tok = (request.cookies.get("dhanvix_device") or "").strip()
    if not tok:
        return None
    try:
        return ORCH.storage.verify_trusted_device_token(tok)
    except Exception:
        return None


def _mask_email(email: Optional[str]) -> Optional[str]:
    raw = str(email or "").strip()
    if "@" not in raw:
        return None
    local, domain = raw.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


@app.get("/api/auth/status")
def auth_status(request: Request):
    user = ORCH.storage.get_primary_auth_user()
    sess = _get_session_from_request(request)
    dev = _get_trusted_device_from_request(request)
    # Never leak registered email to unauthenticated/untrusted devices;
    # trusted-but-locked devices receive a masked hint only.
    if sess:
        visible_email = sess.get("email")
    elif dev:
        visible_email = _mask_email(dev.get("email"))
    else:
        visible_email = None
    return {
        "ok": True,
        "registered": bool(user),
        "authenticated": bool(sess),
        "device_trusted": bool(dev),
        "email": visible_email,
    }


@app.post("/api/auth/register")
def auth_register(payload: RegisterRequest):
    try:
        user = ORCH.storage.create_auth_user(payload.email, payload.password, payload.pin)
    except ValueError as exc:
        status = 409 if "already exists" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc))
    tok = ORCH.storage.create_auth_session(int(user["id"]), str(user["email"]))
    dev_tok = ORCH.storage.issue_trusted_device_token(int(user["id"]))
    resp = JSONResponse({"ok": True, "authenticated": True, "registered": True, "device_trusted": True, "email": user["email"]})
    _set_auth_cookie(resp, tok)
    return _set_trusted_device_cookie(resp, dev_tok)


@app.post("/api/auth/login-pin")
def auth_login_pin(payload: PinLoginRequest, request: Request):
    if not ORCH.storage.has_registered_user():
        raise HTTPException(status_code=404, detail="No registered user yet. Please register first.")
    dev = _get_trusted_device_from_request(request)
    if not dev:
        raise HTTPException(status_code=401, detail="New device detected. Sign in with your email and password first.")
    user = ORCH.storage.verify_user_pin(payload.pin, email=str(dev.get("email") or payload.email or ""))
    if not user:
        raise HTTPException(status_code=401, detail="Invalid 4-digit PIN.")
    tok = ORCH.storage.create_auth_session(int(user["id"]), str(user["email"]))
    resp = JSONResponse({"ok": True, "authenticated": True, "registered": True, "device_trusted": True, "email": user["email"]})
    return _set_auth_cookie(resp, tok)


@app.post("/api/auth/login-password")
def auth_login_password(payload: PasswordLoginRequest):
    user = ORCH.storage.verify_user_password(payload.email, payload.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    tok = ORCH.storage.create_auth_session(int(user["id"]), str(user["email"]))
    dev_tok = ORCH.storage.issue_trusted_device_token(int(user["id"]))
    resp = JSONResponse({"ok": True, "authenticated": True, "registered": True, "device_trusted": True, "email": user["email"]})
    _set_auth_cookie(resp, tok)
    return _set_trusted_device_cookie(resp, dev_tok)


@app.post("/api/auth/logout")
def auth_logout(request: Request, forget_device: bool = False):
    tok = (request.cookies.get("dhanvix_session") or "").strip()
    if tok:
        ORCH.storage.delete_auth_session(tok)
    resp = JSONResponse({"ok": True, "authenticated": False})
    resp.delete_cookie("dhanvix_session", path="/")
    if forget_device:
        resp.delete_cookie("dhanvix_device", path="/")
    return resp


@app.get("/healthz")
def healthz():
    ms = ORCH.market_calendar.get_market_status(latest_data_ist=ORCH.scanner_updated_ist)
    sys_h = build_system_health(ORCH.storage, orchestrator=ORCH, alerts=ORCH.alerts)
    return {
        "ok": bool(sys_h["database"]["ok"]),
        "overall_status": sys_h["overall_status"],
        "service": "nse-quant-cash-cockpit",
        "segment": "NSE_CASH_EQ",
        "mode": settings.trading.TRADING_MODE,
        "live_orders_enabled": settings.trading.ALLOW_LIVE_ORDERS,
        "api": sys_h["api"],
        "database": sys_h["database"],
        "worker": sys_h["worker"],
        "scheduler": sys_h["scheduler"],
        "rl_worker": sys_h["rl_worker"],
        "channels": sys_h["channels"],
        "market_status": {
            "exchange": ms["exchange"],
            "status": ms["status"],
            "status_label": ms["status_label"],
            "date": ms["date"],
            "timezone": ms["timezone"],
            "calendar_verified": ms["calendar_verified"],
        },
    }


@app.get("/api/system-health")
def get_system_health():
    return build_system_health(ORCH.storage, orchestrator=ORCH, alerts=ORCH.alerts)


@app.get("/webhooks/whatsapp")
def whatsapp_webhook_verify(request: Request):
    params = request.query_params
    challenge = verify_whatsapp_webhook(
        mode=params.get("hub.mode", ""),
        verify_token=params.get("hub.verify_token", ""),
        challenge=params.get("hub.challenge", ""),
        expected_token=settings.alerts.WHATSAPP_WEBHOOK_VERIFY_TOKEN,
    )
    if challenge is None:
        raise HTTPException(status_code=403, detail="WhatsApp webhook verification failed")
    return Response(content=challenge, media_type="text/plain")


@app.post("/webhooks/whatsapp")
async def whatsapp_webhook_events(request: Request):
    raw_body = await request.body()
    sig = request.headers.get("X-Hub-Signature-256", "")
    if not verify_whatsapp_signature(raw_body, sig, settings.alerts.WHATSAPP_APP_SECRET):
        raise HTTPException(status_code=403, detail="Invalid or missing Meta webhook signature")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON webhook payload")
    return process_whatsapp_webhook(payload, ORCH.storage)


@app.get("/api/market-status")
def get_market_status_endpoint(exchange: str = Query("ALL")):
    """Central Asia/Kolkata NSE & BSE market calendar status endpoint."""
    ex = str(exchange or "ALL").upper().strip()
    daily = ORCH._compute_real_daily_risk()
    locked = bool(daily.get("daily_locked", False))
    ms = ORCH.market_calendar.get_market_status(
        daily_locked=locked,
        latest_data_ist=ORCH.scanner_updated_ist,
    )
    if ex in ("NSE", "BSE"):
        chosen = dict(ms["exchanges"][ex])
        chosen["exchanges"] = ms["exchanges"]
        chosen["data_freshness"] = ms["data_freshness"]
        chosen["ok"] = chosen["calendar_verified"]
        return chosen
    ms["ok"] = bool(ms["calendar_verified"])
    return ms


def _safe_web_file(rel: str) -> str:
    clean = rel.lstrip("/\\")
    full = os.path.normpath(os.path.join(WEB_DIR, clean))
    if not full.startswith(os.path.normpath(WEB_DIR)) or not os.path.isfile(full):
        raise HTTPException(status_code=404, detail="File not found")
    return full


@app.get("/")
def serve_home():
    return FileResponse(_safe_web_file("index.html"))


@app.get("/preview.html")
def serve_preview():
    return FileResponse(_safe_web_file("preview.html"))


@app.get("/api/state")
@app.get("/api/dashboard")
def get_state():
    return ORCH.get_dashboard_state()


@app.get("/api/agents")
def get_agents_directory():
    st = ORCH.get_dashboard_state()
    return {
        "ok": True,
        "updated_ist": st["updated_ist"],
        "agents": st.get("agents_directory", []),
        "logs": st.get("agent_logs", []),
    }


_SYMBOL_INPUT_RE = re.compile(r"^(?:(?:NSE|BSE):)?[A-Za-z0-9&._-]{1,24}$")


@app.get("/api/analyze/{symbol}")
def analyze_symbol(symbol: str, timeframe: str = Query("5m", pattern="^(5m|15m|1d)$"), fresh: str = Query("0")):
    raw_sym = symbol.strip().upper()
    if not _SYMBOL_INPUT_RE.match(raw_sym):
        raise HTTPException(status_code=400, detail="Invalid symbol format")
    res = ORCH.analyze_symbol(
        raw_sym,
        timeframe=timeframe,
        enforce_time_rules=False,
        set_active=True,
        prefer_cache=(fresh != "1"),
    )
    ORCH.broadcast_state()
    return {"ok": res.get("error") is None, "analysis": res, "state": ORCH.get_dashboard_state()}


@app.get("/api/trending")
def get_trending_picks(live: int = Query(0)):
    if live:
        picks = ORCH.refresh_top_picks_live_quotes(limit=6, min_ttl_sec=3.5)
    else:
        picks = ORCH.trending_picks or ORCH._build_trending_picks_snapshot(max_picks=12)
    mkt = ORCH.market_calendar.get_market_status(latest_data_ist=ORCH.scanner_updated_ist)
    # Live-quote time, not scanner time: the scanner timestamp only moves on
    # a full scan and made the feed label look stuck while prices ticked.
    quote_times = [str(p.get("quote_updated_ist")) for p in picks if p.get("quote_updated_ist")]
    return {
        "ok": True,
        "updated_ist": ORCH.scanner_updated_ist,
        "live_updated_ist": max(quote_times) if quote_times else ORCH.scanner_updated_ist,
        "rejected_symbols": ORCH.get_rejected_top_symbols(),
        "trending_picks": picks,
        "market_status": mkt,
    }


@app.post("/api/trending/reject")
def reject_trending_pick(req: TrendingRejectRequest):
    sym = req.symbol.strip().upper()
    if not sym or not _SYMBOL_INPUT_RE.match(sym):
        raise HTTPException(status_code=400, detail="Invalid symbol format")
    out = ORCH.reject_top_pick(sym, exchange=req.exchange or "NSE")
    if not out.get("ok"):
        raise HTTPException(status_code=400, detail=out.get("error") or "Unable to reject symbol")
    return {**out, "state": ORCH.get_dashboard_state()}


@app.post("/api/trending/reset-rejected")
def reset_rejected_trending_picks(req: Optional[TrendingResetRejectRequest] = None):
    sym = req.symbol.strip().upper() if (req and req.symbol) else None
    if sym and not _SYMBOL_INPUT_RE.match(sym):
        raise HTTPException(status_code=400, detail="Invalid symbol format")
    out = ORCH.reset_rejected_top_picks(symbol=sym)
    return {**out, "state": ORCH.get_dashboard_state()}


@app.get("/ping")
def keepalive_ping():
    return {"ok": True, "service": "nse-quant", "active_symbol": ORCH.active_symbol}


@app.get("/api/scanner")
def get_scanner(refresh: str = Query("0")):
    stocks = ORCH.refresh_cash_scanner(force=(refresh == "1" or not ORCH.scanner_stocks))
    st = ORCH.get_dashboard_state()
    return {
        "ok": True,
        "updated_ist": st["scanner"]["updated_ist"],
        "error": st["scanner"]["error"],
        "scanning": ORCH._scanner_refresh_lock.locked(),
        "scan_stats": st["scanner"].get("scan_stats") or {},
        "stocks": stocks,
        "upcoming": st["scanner"]["upcoming"],
        "news": st["news"],
    }


@app.get("/api/stock")
def lookup_stock(symbol: str = Query("")):
    sym = symbol.strip().upper()
    if not sym:
        raise HTTPException(status_code=400, detail="Missing symbol")
    if not _SYMBOL_INPUT_RE.match(sym):
        raise HTTPException(status_code=400, detail="Invalid symbol format")
    try:
        ex, clean_sym = _parse_exchange_and_symbol(sym)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    item = ORCH.lookup_stock(sym)
    if not item:
        return {"ok": False, "error": f"Symbol '{ex}:{clean_sym}' not found or feed unavailable."}
    analysis = ORCH.analyze_symbol(item.get("canonical_key") or sym, timeframe=ORCH.active_timeframe, enforce_time_rules=False)
    ORCH.broadcast_state()
    return {"ok": True, "stock": item, "analysis": analysis, "state": ORCH.get_dashboard_state()}


@app.post("/api/news/refresh")
def refresh_news():
    res = ORCH.refresh_news_tracked()
    ORCH.broadcast_state()
    return {"ok": True, "result": res, "news": ORCH.storage.get_recent_news(limit=40), "state": ORCH.get_dashboard_state()}


@app.post("/api/planner/run")
def run_planner(session: str = Query("MANUAL_PLAN"), capital: Optional[float] = None):
    res = ORCH.run_planner_tracked(session_label=session, capital_inr=capital)
    ORCH.broadcast_state()
    return {"ok": True, "result": res, "state": ORCH.get_dashboard_state()}


@app.post("/api/planner/verify-gaps")
def verify_planner_gaps():
    wl = ORCH.storage.get_latest_watchlist()
    items = ORCH.planner_agent.verify_gap_validity(wl.get("items", []), quotes_by_symbol=ORCH.latest_quotes)
    return {"ok": True, "items": items, "state": ORCH.get_dashboard_state()}


@app.post("/api/backtest/run")
def run_backtest(symbol: Optional[str] = None):
    syms = [symbol.upper()] if symbol else None
    res = ORCH.run_backtest_tracked(syms)
    ORCH.broadcast_state()
    return {"ok": True, "result": res, "scoreboard": ORCH.storage.get_strategy_stats(), "state": ORCH.get_dashboard_state()}


@app.post("/api/risk/evaluate")
def evaluate_risk_setup(req: RiskEvaluateRequest):
    """Pure read-only Risk Agent & Position Sizing validator against live NSE cash quotes."""
    sym = req.symbol.strip().upper().replace(".NS", "")
    entry = float(req.entry_price or req.price or 0.0)
    if entry <= 0:
        q = ORCH.latest_quotes.get(sym) or ORCH.market_adapter.get_quote(sym)
        entry = float(q.get("ltp") or 0.0)
    if entry <= 0:
        return {"ok": False, "error": f"Unable to resolve live cash price for {sym}."}

    atr = float(req.atr or 0.0)
    if atr <= 0:
        atr = float((ORCH.latest_quotes.get(sym) or {}).get("atr_14") or max(1.0, entry * 0.015))

    t1 = float(req.target_1 or req.target or 0.0)
    sl = float(req.stop_loss or 0.0)
    _side_raw = req.side.strip().upper()
    if _side_raw not in ("BUY", "LONG", "SELL", "SHORT"):
        return {"ok": False, "error": f"Invalid side '{req.side}': use BUY/LONG or SELL/SHORT."}
    side_norm = "LONG" if _side_raw in ("BUY", "LONG") else "SHORT"
    if sl <= 0:
        sl = round(entry - atr if side_norm == "LONG" else entry + atr, 2)
    if t1 <= 0:
        dist = max(0.5, abs(entry - sl))
        t1 = round(entry + 2.15 * dist if side_norm == "LONG" else max(0.5, entry - 2.15 * dist), 2)
    t2 = float(req.target_2 or 0.0)
    if t2 <= 0:
        dist = max(0.5, abs(entry - sl))
        t2 = round(entry + 3.2 * dist if side_norm == "LONG" else max(0.5, entry - 3.2 * dist), 2)

    daily = ORCH._compute_real_daily_risk()
    req_qty = req.requested_qty if req.requested_qty is not None else req.qty
    risk_res = ORCH.risk_agent.evaluate_trade(
        symbol=sym,
        direction=side_norm,
        entry_price=entry,
        stop_loss=sl,
        target_1=t1,
        atr=atr,
        capital_inr=daily["capital_inr"],
        requested_qty=req_qty,
        trades_today=daily["trades_today"],
        daily_pnl_inr=daily["daily_realized_pnl_inr"],
        enforce_time_rules=False,
    )
    data = dict(risk_res.data)
    data["rr"] = round(abs(t1 - entry) / max(0.01, abs(entry - sl)), 2)
    if not data.get("approved"):
        return {
            "ok": False,
            "error": "; ".join(data.get("veto_reasons") or ["Risk Agent rejected setup."]),
            "evaluation": data,
            "state": ORCH.get_dashboard_state(),
        }
    return {
        "ok": True,
        "symbol": sym,
        "side": side_norm,
        "entry": entry,
        "sl": sl,
        "t1": t1,
        "t2": t2,
        "qty": data["position_size_shares"],
        "charges_inr": data["estimated_brokerage_taxes"],
        "evaluation": data,
        "state": ORCH.get_dashboard_state(),
    }


@app.post("/api/alerts/send")
def send_alert(req: AlertTestRequest):
    up = req.channel.strip().upper()
    if up in ("BOTH", "ALL"):
        ch = ["NTFY", "TELEGRAM"]
    elif up == "WHATSAPP":
        if not settings.alerts.WHATSAPP_ENABLED:
            outcomes = [{"ok": False, "delivered": False, "channel": "WHATSAPP", "note": "WhatsApp disabled (set WHATSAPP_ENABLED=true and Meta Cloud API credentials to send Top 3 Stocks)."}]
            return {"ok": True, "outcomes": outcomes, "alerts": ORCH.storage.get_alerts(limit=25), "state": ORCH.get_dashboard_state()}
        wa_res = ORCH.send_top3_to_whatsapp(force=True)
        ORCH.broadcast_state()
        return {"ok": bool(wa_res.get("delivered")), "outcomes": wa_res.get("outcomes") or [], "picks": wa_res.get("picks") or [], "alerts": ORCH.storage.get_alerts(limit=25), "state": ORCH.get_dashboard_state()}
    else:
        ch = [up]
    outcomes = ORCH.alerts.broadcast(
        req.message,
        symbol=req.symbol,
        channels=ch,
        title=f"DHANVIX {req.symbol}",
        priority=req.priority,
    )
    ORCH.broadcast_state()
    return {"ok": True, "outcomes": outcomes, "alerts": ORCH.storage.get_alerts(limit=25), "state": ORCH.get_dashboard_state()}


@app.post("/api/capital")
def update_user_capital(req: CapitalConfigRequest):
    prof = ORCH.set_user_capital_profile(req.capital_inr, req.leverage_x)
    return {"ok": True, "profile": prof, "state": ORCH.get_dashboard_state()}


@app.post("/api/alerts/pulse-now")
def trigger_5m_telegram_pulse():
    res = ORCH.push_5m_telegram_update(force=True)
    ORCH.broadcast_state()
    return {**res, "state": ORCH.get_dashboard_state()}


@app.post("/api/alerts/telegram-auto")
def toggle_telegram_auto(req: TelegramAutoRequest):
    res = ORCH.set_telegram_auto(req.enabled)
    return {**res, "state": ORCH.get_dashboard_state()}


@app.get("/api/assistant/daily-picks")
def assistant_daily_picks(
    capital: float = Query(settings.trading.ASSISTANT_DEFAULT_CAPITAL_INR, gt=0),
    max_price: float = Query(settings.trading.MAX_AFFORDABLE_PICK_PRICE, gt=0),
    detailed: bool = Query(False),
):
    picks = ORCH.get_daily_affordable_picks(capital_inr=capital, max_price=max_price)
    text = ORCH.assistant.format_daily_0910_alert(picks, capital_inr=capital, max_price=max_price, detailed=detailed)
    return {
        "ok": True,
        "capital_inr": capital,
        "max_price": max_price,
        "picks": picks,
        "summary": text,
        "channels": ORCH.alerts.channel_status(),
    }


@app.post("/api/assistant/send-best-pick-telegram")
def assistant_send_best_pick_telegram():
    """Select the single highest-conviction LONG or SHORT stock across agents and send it to Telegram."""
    picks = ORCH.get_daily_affordable_picks()
    if not picks:
        raise HTTPException(status_code=404, detail="No eligible NSE stock picks available right now.")
    best = picks[0]
    sym = str(best.get("symbol") or "")
    raw_dir = str(best.get("direction") or "").upper()
    if not sym or raw_dir not in ("BUY", "LONG", "SELL", "SHORT"):
        raise HTTPException(status_code=409, detail="Best pick is not a validated LONG/SHORT signal; nothing sent.")
    side = "LONG (BUY)" if raw_dir in ("BUY", "LONG") else "SHORT (SELL)"
    entry = float(best.get("entry") or best.get("ltp") or 0.0)
    sl = float(best.get("sl") or best.get("stop_loss") or 0.0)
    t1 = float(best.get("t1") or best.get("target_1") or 0.0)
    t2 = float(best.get("t2") or best.get("target_2") or 0.0)
    if entry <= 0 or sl <= 0 or t1 <= 0:
        raise HTTPException(status_code=409, detail="Best pick has no valid entry/SL/target; nothing sent.")
    rr = best.get("rr") or best.get("risk_reward") or "-"
    conf = best.get("confidence") or "-"
    setup = best.get("setup") or "MULTI_AGENT"
    msg = (
        f"DHANVIX BEST PICK (1 STOCK)\n"
        f"Symbol: {sym} (NSE)\n"
        f"Action: {side}\n"
        f"Entry: ₹{entry:.2f} | SL: ₹{sl:.2f}\n"
        f"Target 1: ₹{t1:.2f} | Target 2: ₹{t2:.2f}\n"
        f"R:R: {rr} | Confidence: {conf}% | Setup: {setup}\n\n"
        f"Reply 'I bought {sym}' or 'I shorted {sym}' after entering for live monitoring.\n"
        f"(DECISION_SUPPORT / PAPER — no auto-order)"
    )
    outcomes = ORCH.alerts.broadcast(
        msg,
        symbol=sym,
        channels=["TELEGRAM"],
        title=f"DHANVIX Best Pick: {sym}",
        category="DAILY_PICK",
        allow_duplicate=True,
    )
    return {"ok": True, "pick": best, "outcomes": outcomes}


@app.post("/api/assistant/send-top3-whatsapp")
def assistant_send_top3_whatsapp():
    """Send strictly the Top 3 non-penny NSE stocks to configured WhatsApp Cloud API recipients."""
    res = ORCH.send_top3_to_whatsapp(force=True)
    ORCH.broadcast_state()
    if not res.get("delivered"):
        detail = res.get("note") or res.get("reason") or "WhatsApp Top 3 delivery blocked or unconfigured."
        return JSONResponse(
            status_code=200,
            content={"ok": False, "error": detail, "picks": res.get("picks") or [], "outcomes": res.get("outcomes") or [], "message": res.get("message") or ""},
        )
    return {
        "ok": True,
        "delivered": True,
        "picks": res.get("picks") or [],
        "message": res.get("message") or "",
        "outcomes": res.get("outcomes") or [],
        "channels": ORCH.alerts.channel_status(),
    }


@app.post("/api/assistant/push-daily")
def assistant_push_daily(
    capital: float = Query(settings.trading.ASSISTANT_DEFAULT_CAPITAL_INR, gt=0),
    max_price: float = Query(settings.trading.MAX_AFFORDABLE_PICK_PRICE, gt=0),
):
    res = ORCH.send_daily_0910_alert(capital_inr=capital, max_price=max_price)
    ORCH.broadcast_state()
    return res


@app.post("/api/assistant/chat")
def assistant_chat(req: AssistantChatRequest):
    return ORCH.answer_assistant_query(
        req.question,
        capital_inr=req.capital_inr,
        max_price=req.max_price,
        detailed=req.detailed,
    )


@app.get("/api/ema-crossovers")
def get_ema_crossovers(
    event_type: Optional[str] = Query(None),
    timeframe: Optional[str] = Query(None),
    symbol: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    events = ORCH.storage.get_ema_crossover_events(limit=limit, event_type=event_type, timeframe=timeframe, symbol=symbol)
    return {"ok": True, "events": events}


@app.post("/api/ema-crossovers/scan")
def scan_ema_crossovers_endpoint():
    return ORCH.scan_ema_20_200_crossovers()


class GrowwConnectRequest(BaseModel):
    api_key: str = Field(..., min_length=4, max_length=4096)
    api_secret: str = Field(..., min_length=4, max_length=4096)


def _require_broker_pin(request: Request) -> None:
    if not ORCH.storage.has_registered_user():
        return
    tok = (request.headers.get("X-Broker-Pin-Token") or "").strip()
    if not tok or not ORCH.storage.verify_broker_pin_token(tok):
        raise HTTPException(
            status_code=403,
            detail="4-digit PIN verification required to access Groww Broker Integration.",
        )


@app.post("/api/broker/groww/unlock-pin")
def broker_groww_unlock_pin(payload: PinLoginRequest):
    if not ORCH.storage.has_registered_user():
        return {"ok": True, "pin_required": False, "broker_pin_token": ""}
    user = ORCH.storage.verify_user_pin(payload.pin)
    if not user:
        raise HTTPException(status_code=403, detail="Invalid 4-digit PIN.")
    tok = ORCH.storage.issue_broker_pin_token(int(user["id"]))
    return {"ok": True, "pin_required": True, "broker_pin_token": tok}


@app.get("/api/broker/groww/status")
def broker_groww_status(request: Request):
    _require_broker_pin(request)
    conn = ORCH.storage.get_broker_connection("GROWW", include_secrets=False)
    logs = ORCH.storage.get_broker_audit_logs("GROWW", limit=25)
    return {
        "ok": True,
        "read_only": True,
        "live_orders_enabled": False,
        "connection": conn or {
            "broker_name": "GROWW",
            "key_masked": "",
            "status": "DISCONNECTED",
            "subscription_type": "READ_ONLY",
            "permissions": [],
            "account_profile": {},
            "snapshot": {},
            "last_error": "",
            "last_sync_ist": "",
            "updated_ist": "",
        },
        "audit_logs": logs,
    }


@app.post("/api/broker/groww/connect")
def broker_groww_connect(payload: GrowwConnectRequest, request: Request):
    _require_broker_pin(request)
    from adapters.groww_adapter import GrowwBrokerAdapter
    adapter = GrowwBrokerAdapter()
    try:
        token = adapter.authenticate(payload.api_key, payload.api_secret)
        snap = adapter.sync_account(token)
        conn = ORCH.storage.save_broker_connection(
            broker_name="GROWW",
            api_key=payload.api_key,
            api_secret=payload.api_secret,
            access_token=token,
            status="CONNECTED",
            subscription_type="READ_ONLY",
            permissions=["READ_ONLY_FUNDS", "READ_ONLY_HOLDINGS", "READ_ONLY_POSITIONS"],
            account_profile={"provider": "Groww Official SDK", "mode": "READ_ONLY"},
            snapshot=snap,
            last_error="",
        )
        ORCH.storage.record_broker_audit("GROWW", "CONNECT", "OK", f"Connected {conn.get('key_masked')}")
        return {"ok": True, "connection": conn, "audit_logs": ORCH.storage.get_broker_audit_logs("GROWW", limit=25)}
    except Exception as exc:
        err = str(exc)[:240]
        ORCH.storage.record_broker_audit("GROWW", "CONNECT", "ERROR", err)
        raise HTTPException(status_code=400, detail=f"Groww authentication failed: {err}")


@app.post("/api/broker/groww/test")
def broker_groww_test(request: Request):
    _require_broker_pin(request)
    from adapters.groww_adapter import GrowwBrokerAdapter
    conn = ORCH.storage.get_broker_connection("GROWW", include_secrets=True)
    if not conn or not conn.get("api_key"):
        raise HTTPException(status_code=404, detail="Groww is not connected yet.")
    adapter = GrowwBrokerAdapter()
    try:
        token = conn.get("access_token") or ""
        try:
            res = adapter.test_connection(token)
        except Exception:
            token = adapter.authenticate(conn["api_key"], conn["api_secret"])
            res = adapter.test_connection(token)
            ORCH.storage.save_broker_connection(
                broker_name="GROWW",
                api_key=conn["api_key"],
                api_secret=conn["api_secret"],
                access_token=token,
                status="CONNECTED",
                snapshot=conn.get("snapshot") or {},
            )
        ORCH.storage.record_broker_audit("GROWW", "TEST_CONNECTION", "OK", f"Verified at {res.get('checked_ist')}")
        return {"ok": True, "checked_ist": res.get("checked_ist"), "status": "CONNECTED"}
    except Exception as exc:
        err = str(exc)[:240]
        ORCH.storage.save_broker_connection(
            broker_name="GROWW",
            api_key=conn["api_key"],
            api_secret=conn["api_secret"],
            access_token="",
            status="ERROR",
            snapshot=conn.get("snapshot") or {},
            last_error=err,
        )
        ORCH.storage.record_broker_audit("GROWW", "TEST_CONNECTION", "ERROR", err)
        raise HTTPException(status_code=502, detail=f"Groww connection test failed: {err}")


@app.post("/api/broker/groww/sync")
def broker_groww_sync(request: Request):
    _require_broker_pin(request)
    from adapters.groww_adapter import GrowwBrokerAdapter
    conn = ORCH.storage.get_broker_connection("GROWW", include_secrets=True)
    if not conn or not conn.get("api_key"):
        raise HTTPException(status_code=404, detail="Groww is not connected yet.")
    adapter = GrowwBrokerAdapter()
    try:
        token = conn.get("access_token") or adapter.authenticate(conn["api_key"], conn["api_secret"])
        try:
            snap = adapter.sync_account(token)
        except Exception:
            token = adapter.authenticate(conn["api_key"], conn["api_secret"])
            snap = adapter.sync_account(token)
        updated = ORCH.storage.save_broker_connection(
            broker_name="GROWW",
            api_key=conn["api_key"],
            api_secret=conn["api_secret"],
            access_token=token,
            status="CONNECTED",
            snapshot=snap,
            last_error="",
        )
        ORCH.storage.record_broker_audit(
            "GROWW",
            "SYNC",
            "OK",
            f"Synced {len(snap.get('holdings') or [])} holdings, {len(snap.get('positions') or [])} positions",
        )
        return {"ok": True, "connection": updated, "audit_logs": ORCH.storage.get_broker_audit_logs("GROWW", limit=25)}
    except Exception as exc:
        err = str(exc)[:240]
        ORCH.storage.record_broker_audit("GROWW", "SYNC", "ERROR", err)
        raise HTTPException(status_code=502, detail=f"Groww sync failed: {err}")


@app.post("/api/broker/groww/disconnect")
def broker_groww_disconnect(request: Request):
    _require_broker_pin(request)
    ORCH.storage.disconnect_broker("GROWW")
    ORCH.storage.record_broker_audit("GROWW", "DISCONNECT", "OK", "Disconnected and purged encrypted credentials")
    return {"ok": True, "status": "DISCONNECTED"}


@app.get("/api/daily-reports")
def list_daily_reports(
    date: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    limit: int = Query(60, ge=1, le=365),
):
    reports = ORCH.storage.list_daily_ai_reports(limit=limit, date_filter=date, search=q)
    return {
        "ok": True,
        "scheduled_time_ist": os.getenv("DAILY_REPORT_TIME_IST", "17:00"),
        "latest": reports[0] if reports else None,
        "reports": reports,
    }


@app.post("/api/daily-reports/generate")
def generate_daily_report_endpoint(report_date: Optional[str] = Query(None), force: bool = Query(True)):
    from core.daily_report import generate_and_store_daily_report
    rep = generate_and_store_daily_report(
        ORCH.storage,
        orchestrator=ORCH,
        report_date=report_date,
        trigger_mode="MANUAL",
        force=force,
    )
    return {"ok": True, "report": rep}


@app.get("/api/daily-reports/{report_date}/pdf")
def download_daily_report_pdf(report_date: str, download: bool = Query(True)):
    from pathlib import Path
    from fastapi.responses import Response

    rep = ORCH.storage.get_daily_ai_report(report_date, include_pdf=True)
    if not rep:
        raise HTTPException(status_code=404, detail=f"No report found for {report_date}")
    pdf_bytes = rep.get("pdf_bytes")
    if not pdf_bytes and rep.get("pdf_path"):
        p = Path(str(rep["pdf_path"]))
        if p.exists():
            pdf_bytes = p.read_bytes()
    if not pdf_bytes:
        raise HTTPException(status_code=404, detail="PDF file not available for this report")
    disp = "attachment" if download else "inline"
    fname = f"DHANVIX_Daily_AI_Report_{report_date}.pdf"
    return Response(
        content=bytes(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disp}; filename="{fname}"'},
    )


@app.get("/api/ai-learnings")
def get_ai_learnings(status: Optional[str] = Query(None), limit: int = Query(100, ge=1, le=500)):
    return {"ok": True, "learnings": ORCH.storage.list_ai_learnings(status=status, limit=limit)}


@app.get("/api/ai-learning/summary")
def get_ai_learning_summary(report_date: Optional[str] = Query(None)):
    from core.rl.intelligence import build_what_dhanvix_learned_today, compute_strategy_regime_matrix

    summary = build_what_dhanvix_learned_today(ORCH.storage, report_date=report_date)
    matrix = compute_strategy_regime_matrix(ORCH.storage, limit=1500)
    mistakes = ORCH.storage.list_trade_mistake_analyses(limit=50)
    return {
        "ok": True,
        "summary": summary,
        "matrix": matrix,
        "recent_mistakes": mistakes,
        "safety": {"allow_live_orders": False, "auto_execute": False},
    }


@app.post("/api/ai-learnings/refresh")
def post_refresh_ai_learnings(report_date: Optional[str] = Query(None)):
    from core.rl.intelligence import run_daily_learning_intelligence_pipeline

    return run_daily_learning_intelligence_pipeline(ORCH.storage, report_date=report_date)


# ═══════════════ PREDICTIVE CHART ENGINE & EVIDENCE-FIRST RESEARCH API ═══════════════

_PRED_RATE_BUCKETS: dict[str, list[float]] = {}


def _check_prediction_rate_limit(request: Request, max_req: int = 30, window_sec: int = 60) -> None:
    import time as _t
    host = request.client.host if request.client else "local"
    now = _t.time()
    arr = [x for x in _PRED_RATE_BUCKETS.get(host, []) if (now - x) < window_sec]
    if len(arr) >= max_req:
        raise HTTPException(status_code=429, detail="Prediction API rate limit exceeded. Try again shortly.")
    arr.append(now)
    _PRED_RATE_BUCKETS[host] = arr


class PredictionGenerateRequest(BaseModel):
    symbol: str = Field(default="RELIANCE", min_length=1, max_length=24)
    exchange: str = Field(default="NSE", min_length=3, max_length=6)
    timeframe: str = Field(default="15m", min_length=1, max_length=12)
    horizon: Optional[int] = Field(default=None, ge=1, le=24)
    model_family: str = Field(default="ensemble_quantile", max_length=32)
    research_mode: bool = True
    notify_telegram: bool = False


class PredictionPaperTradeRequest(BaseModel):
    forecast_id: str = Field(..., min_length=4, max_length=80)
    direction: str = Field(..., min_length=3, max_length=10)
    entry_price: float = Field(..., gt=0)
    stop_loss: float = Field(..., gt=0)
    target_1: float = Field(..., gt=0)
    target_2: Optional[float] = Field(default=None, gt=0)
    user_confirmed: bool = False


class PredictionModelActionRequest(BaseModel):
    actor: str = Field(default="operator", min_length=1, max_length=64)
    notes: str = Field(default="", max_length=500)
    confirm: bool = False


def _validate_tf_or_400(timeframe: str) -> str:
    from core.predictions.features import normalize_timeframe
    try:
        return normalize_timeframe(timeframe)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/predictions/models")
def get_prediction_models(timeframe: Optional[str] = Query(None), limit: int = Query(40, ge=1, le=200)):
    tf = _validate_tf_or_400(timeframe) if timeframe else None
    models = ORCH.prediction_service.repo.list_model_versions(timeframe=tf, limit=limit)
    audit = ORCH.prediction_service.repo.get_audit_logs(limit=25)
    return {"ok": True, "models": models, "audit_logs": audit}


@app.get("/api/predictions/performance/summary")
def get_prediction_performance_summary(symbol: Optional[str] = Query(None), timeframe: Optional[str] = Query(None)):
    tf = _validate_tf_or_400(timeframe) if timeframe else None
    summary = ORCH.prediction_service.repo.get_performance_summary(symbol=symbol, timeframe=tf)
    return {"ok": True, "summary": summary}


@app.get("/api/predictions/replay")
def get_prediction_replay(
    request: Request,
    symbol: str = Query("RELIANCE", min_length=1, max_length=24),
    replay_date: str = Query(..., min_length=4, max_length=32),
    exchange: str = Query("NSE", min_length=3, max_length=6),
    timeframe: str = Query("15m", min_length=1, max_length=12),
    horizon: Optional[int] = Query(None, ge=1, le=24),
):
    _check_prediction_rate_limit(request)
    tf = _validate_tf_or_400(timeframe)
    res = ORCH.prediction_service.run_historical_replay(
        symbol=symbol,
        replay_date=replay_date,
        exchange=exchange,
        timeframe=tf,
        horizon=horizon,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Historical replay unavailable.")
    return res


@app.get("/api/predictions/data-quality")
def get_prediction_data_quality(
    symbol: str = Query("RELIANCE", min_length=1, max_length=24),
    exchange: str = Query("NSE", min_length=3, max_length=6),
    timeframe: str = Query("15m", min_length=1, max_length=12),
    research_mode: bool = Query(True),
):
    tf = _validate_tf_or_400(timeframe)
    dq = ORCH.prediction_service.assess_prediction_data_quality(
        symbol=symbol.upper(),
        exchange=exchange.upper(),
        timeframe=tf,
        research_mode=research_mode,
    )
    return {"ok": bool(dq.get("ok")), **{k: v for k, v in dq.items() if k != "df"}}


@app.post("/api/predictions/generate")
def generate_prediction_endpoint(req: PredictionGenerateRequest, request: Request):
    _check_prediction_rate_limit(request)
    tf = _validate_tf_or_400(req.timeframe)
    res = ORCH.prediction_service.generate_forecast(
        symbol=req.symbol,
        exchange=req.exchange,
        timeframe=tf,
        horizon=req.horizon,
        model_family=req.model_family,
        research_mode=req.research_mode,
        notify_telegram=req.notify_telegram,
    )
    if not res.get("ok"):
        raise HTTPException(status_code=422, detail=res.get("error") or "Forecast generation blocked by data validation.")
    return res


@app.post("/api/predictions/evaluate")
def evaluate_predictions_endpoint(limit: int = Query(25, ge=1, le=100)):
    return ORCH.prediction_service.evaluate_pending_forecasts(limit=limit)


@app.post("/api/predictions/create-paper-trade")
def create_paper_trade_from_forecast_endpoint(req: PredictionPaperTradeRequest):
    try:
        res = ORCH.prediction_service.create_paper_trade_from_forecast(
            forecast_id=req.forecast_id,
            direction=req.direction,
            entry_price=req.entry_price,
            stop_loss=req.stop_loss,
            target_1=req.target_1,
            target_2=req.target_2,
            user_confirmed=req.user_confirmed,
        )
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/predictions/models/{version}/request-approval")
def request_prediction_model_approval(version: str, req: PredictionModelActionRequest):
    try:
        updated = ORCH.prediction_service.repo.set_model_approval(version, "PENDING_APPROVAL", actor=req.actor)
        return {"ok": True, "model": updated}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/predictions/models/{version}/approve")
def approve_prediction_model(version: str, req: PredictionModelActionRequest):
    if not req.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirm=true is required to approve a forecast model.")
    try:
        updated = ORCH.prediction_service.repo.set_model_approval(version, "APPROVED", actor=req.actor, drift_status="OK")
        return {"ok": True, "model": updated}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/predictions/models/{version}/rollback")
def rollback_prediction_model(version: str, req: PredictionModelActionRequest):
    if not req.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirm=true is required to roll back a forecast model.")
    try:
        updated = ORCH.prediction_service.repo.set_model_approval(version, "ROLLED_BACK", actor=req.actor, drift_status="NEEDS_REVIEW")
        return {"ok": True, "model": updated}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/predictions/{symbol}")
def get_latest_prediction_for_symbol(
    symbol: str,
    exchange: str = Query("NSE", min_length=3, max_length=6),
    timeframe: str = Query("15m", min_length=1, max_length=12),
    auto_generate: bool = Query(False),
):
    tf = _validate_tf_or_400(timeframe)
    sym = symbol.upper()
    ex = exchange.upper()
    fc = ORCH.prediction_service.repo.get_latest_forecast_run(sym, timeframe=tf, exchange=ex)
    if not fc and auto_generate:
        gen = ORCH.prediction_service.generate_forecast(sym, exchange=ex, timeframe=tf, research_mode=True)
        if not gen.get("ok"):
            return {"ok": False, "available": False, "detail": gen.get("error") or f"Forecasting model unavailable or not yet validated for {sym} ({tf})."}
        fc = gen.get("forecast")
    if not fc:
        return {"ok": True, "available": False, "forecast": None, "message": f"Forecasting model unavailable or not yet generated for {sym} ({tf})."}
    return {"ok": True, "available": True, "forecast": fc}


@app.get("/api/predictions/{symbol}/history")
def get_prediction_history_for_symbol(
    symbol: str,
    exchange: Optional[str] = Query(None),
    timeframe: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    tf = _validate_tf_or_400(timeframe) if timeframe else None
    hist = ORCH.prediction_service.repo.list_forecast_history(
        symbol=symbol.upper(),
        timeframe=tf,
        exchange=exchange.upper() if exchange else None,
        limit=limit,
        offset=offset,
    )
    return {"ok": True, **hist}


@app.get("/api/predictions/{symbol}/performance")
def get_prediction_performance_for_symbol(symbol: str, timeframe: Optional[str] = Query(None)):
    tf = _validate_tf_or_400(timeframe) if timeframe else None
    summary = ORCH.prediction_service.repo.get_performance_summary(symbol=symbol.upper(), timeframe=tf)
    return {"ok": True, "symbol": symbol.upper(), "summary": summary}


@app.get("/api/predictions/{symbol}/scenarios")
def get_prediction_scenarios_for_symbol(
    symbol: str,
    exchange: str = Query("NSE", min_length=3, max_length=6),
    timeframe: str = Query("15m", min_length=1, max_length=12),
):
    tf = _validate_tf_or_400(timeframe)
    fc = ORCH.prediction_service.repo.get_latest_forecast_run(symbol.upper(), timeframe=tf, exchange=exchange.upper())
    if not fc:
        return {"ok": True, "available": False, "scenarios": [], "smc_predictions": [], "pattern_predictions": []}
    return {
        "ok": True,
        "available": True,
        "forecast_id": fc["forecast_id"],
        "model_version": fc["model_version"],
        "scenarios": fc.get("scenarios") or [],
        "smc_predictions": fc.get("smc_predictions") or [],
        "pattern_predictions": fc.get("pattern_predictions") or [],
    }


@app.get("/api/predictions/{symbol}/explanation")
def get_prediction_explanation(
    symbol: str,
    timeframe: str = Query("15m", min_length=1, max_length=12),
    element_type: str = Query("candle"),
    step_index: Optional[int] = Query(None, ge=0, le=24),
    scenario_type: Optional[str] = Query(None),
    forecast_id: Optional[str] = Query(None),
):
    tf = _validate_tf_or_400(timeframe)
    return ORCH.prediction_service.explain_element(
        symbol=symbol.upper(),
        timeframe=tf,
        element_type=element_type,
        step_index=step_index,
        scenario_type=scenario_type,
        forecast_id=forecast_id,
    )


@app.get("/api/validation/state")
def get_validation_state_endpoint():
    return {"ok": True, "validation": ORCH.get_validation_state()}


@app.post("/api/validation/run-cycle")
def run_validation_cycle_endpoint(
    symbol: Optional[str] = None,
    timeframe: str = Query("5m", pattern="^(5m|15m)$"),
    enforce_time_rules: bool = True,
):
    syms = [symbol] if symbol else None
    res = ORCH.run_live_validation_cycle(symbols=syms, timeframe=timeframe, enforce_time_rules=enforce_time_rules)
    ORCH.broadcast_state()
    return {"ok": True, "result": res, "validation": ORCH.get_validation_state(), "state": ORCH.get_dashboard_state()}


@app.post("/api/paper/reset")
def reset_paper_account_endpoint(req: PaperResetRequest):
    cap = req.initial_capital_inr if req.initial_capital_inr is not None else req.capital_inr
    acct = ORCH.storage.reset_paper_account(
        account_id="default_paper",
        initial_capital_inr=cap,
        leverage_x=min(1.0, max(1.0, req.leverage_x)),
    )
    ORCH.broadcast_state()
    return {"ok": True, "account": acct, "validation": ORCH.get_validation_state(), "state": ORCH.get_dashboard_state()}


@app.get("/api/opportunities")
def get_live_opportunities(limit: int = Query(30, ge=1, le=100)):
    return {"ok": True, **ORCH.get_opportunities_payload(limit=limit)}


@app.get("/api/paper/performance")
def get_paper_performance(
    strategy: Optional[str] = None,
    symbol: Optional[str] = None,
    exchange: Optional[str] = None,
    outcome: Optional[str] = None,
    limit: int = Query(300, ge=1, le=1000),
):
    return {
        "ok": True,
        **ORCH.get_paper_dashboard_payload(
            strategy=strategy,
            symbol=symbol,
            exchange=exchange,
            outcome=outcome,
            limit=limit,
        ),
    }


@app.get("/api/paper/positions")
def get_paper_positions_endpoint(
    status: Optional[str] = None,
    symbol: Optional[str] = None,
    exchange: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
):
    statuses = [s.strip().upper() for s in status.split(",") if s.strip()] if status else ["PENDING", "OPEN", "PARTIALLY_CLOSED"]
    rows = ORCH.storage.get_paper_positions(
        limit=limit,
        statuses=statuses,
        account_id="default_paper",
        symbol=symbol.upper() if symbol else None,
        exchange=exchange.upper() if exchange else None,
    )
    return {
        "ok": True,
        "simulated": True,
        "allow_live_orders": settings.trading.ALLOW_LIVE_ORDERS,
        "account": ORCH.paper_engine.get_account_summary(),
        "positions": rows,
    }


@app.get("/api/paper/trades")
def get_paper_trades_endpoint(
    strategy: Optional[str] = None,
    symbol: Optional[str] = None,
    exchange: Optional[str] = None,
    outcome: Optional[str] = None,
    limit: int = Query(300, ge=1, le=1000),
):
    payload = ORCH.get_paper_dashboard_payload(
        strategy=strategy,
        symbol=symbol,
        exchange=exchange,
        outcome=outcome,
        limit=limit,
    )
    return {
        "ok": True,
        "simulated": True,
        "kpis": payload["kpis"],
        "trades": payload["trade_history"],
        "closed_trades": payload["closed_trades"],
    }


@app.get("/api/rl/models")
def get_rl_models_endpoint():
    return {"ok": True, **ORCH.get_rl_governance_payload()}


@app.get("/api/ai-model")
def get_ai_model_endpoint():
    """AI Model tab data: shadow learner status, points, daily
    accuracy ledger, and the AI's own top-3 (separate from the main
    top-3). Paper/shadow only; never live orders."""
    from core.ai_learning import AILearningStore

    store = AILearningStore(ORCH.storage.conn)
    candidates = ORCH.trending_picks or []
    return {"ok": True, **store.status(candidates=candidates)}


@app.post("/api/ai-model/train")
def train_ai_model_endpoint():
    """Manual trigger for the same daily training the scheduler runs
    after market close. Ingests resolved paper/journal history first."""
    from core.ai_learning import AILearningStore

    store = AILearningStore(ORCH.storage.conn)
    ingested = store.ingest_resolved_history()
    result = store.train_daily()
    return {"ok": True, "ingested": ingested, **result}


@app.get("/api/rl/training-history")
def get_rl_training_history_endpoint(limit: int = Query(30, ge=1, le=200)):
    return {
        "ok": True,
        "jobs": ORCH.storage.get_rl_training_jobs(limit=limit),
        "models": ORCH.storage.get_rl_models(limit=limit),
    }


@app.post("/api/rl/train")
def trigger_rl_training_endpoint(req: RLTrainRequest):
    from core.jobs import JobQueueService, JobType

    queue_svc = JobQueueService(ORCH.storage)
    bucket = int(time.time() // 15) if req.force else int(time.time() // 300)
    enq = queue_svc.enqueue_job(
        JobType.RL_TRAINING,
        payload={
            "trigger_mode": req.trigger_mode or "MANUAL",
            "symbol": req.symbol.upper(),
            "exchange": req.exchange.upper(),
            "force": req.force,
            "min_experiences": req.min_experiences,
            "epochs": req.epochs,
        },
        idempotency_key=f"rl_manual_{req.symbol.upper()}_{req.exchange.upper()}_{bucket}",
    )
    return {
        "ok": True,
        "queued": enq.get("enqueued", True),
        "duplicate": enq.get("duplicate", False),
        "job_id": enq.get("job_id"),
        "execution_worker": "rl_worker",
        "auto_promotion": False,
    }


@app.post("/api/rl/evaluate")
def evaluate_rl_candidates_endpoint(model_version: Optional[str] = None):
    gov = ORCH.get_rl_governance_payload()
    target = None
    if model_version:
        target = next((m for m in gov["models"] if m.get("model_version") == model_version), None)
        if not target:
            raise HTTPException(status_code=404, detail=f"RL model '{model_version}' not found")
    return {
        "ok": True,
        "target_model": target or gov.get("active_model") or (gov["models"][0] if gov["models"] else None),
        **gov,
    }


@app.post("/api/rl/promote")
def promote_rl_model_endpoint(req: RLPromoteRequest):
    if not req.approve:
        raise HTTPException(
            status_code=400,
            detail="Explicit human confirmation required: pass approve=true to promote an RL model.",
        )
    try:
        promoted = ORCH.storage.promote_rl_model(
            req.model_version,
            approve=True,
            approved_by=req.approved_by,
            notes=req.notes,
        )
        ORCH.rl_shadow._cached_policy = None
        ORCH.rl_shadow._cached_version = None
        ORCH.broadcast_state()
        return {"ok": True, "promoted_model": promoted, "auto_promotion": False}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/rl/rollback")
def rollback_rl_model_endpoint(req: RLRollbackRequest):
    if not req.approve:
        raise HTTPException(
            status_code=400,
            detail="Explicit human confirmation required: pass approve=true to roll back an RL model.",
        )
    try:
        restored = ORCH.storage.rollback_rl_model(
            req.target_version,
            rolled_back_by=req.rolled_back_by,
            reason=req.reason,
        )
        ORCH.rl_shadow._cached_policy = None
        ORCH.rl_shadow._cached_version = None
        ORCH.broadcast_state()
        return {"ok": True, "active_model": restored, "auto_promotion": False}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/telegram/status")
def telegram_status_endpoint(limit: int = Query(30, ge=1, le=200)):
    ch = ORCH.alerts.channel_status()
    return {
        "ok": True,
        "channel_status": ch,
        "allowlist_configured": bool(settings.alerts.allowed_telegram_chat_ids()),
        "user_positions": ORCH.storage.get_active_user_positions(),
        "recent_messages": ORCH.storage.get_telegram_messages(limit=limit),
    }


@app.post("/webhooks/telegram")
async def telegram_webhook_events(request: Request):
    secret = (settings.alerts.TELEGRAM_WEBHOOK_SECRET or "").strip()
    if secret:
        supplied = (request.headers.get("X-Telegram-Bot-Api-Secret-Token") or "").strip()
        if not supplied or not hmac.compare_digest(supplied, secret):
            raise HTTPException(status_code=403, detail="Invalid Telegram webhook secret token")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON Telegram webhook payload")

    msg = payload.get("message") or payload.get("edited_message") or {}
    chat_id = str((msg.get("chat") or {}).get("id") or "")
    text = str(msg.get("text") or "").strip()
    upd_id = str(payload.get("update_id") or "") or None
    sender_name = str((msg.get("from") or {}).get("username") or (msg.get("from") or {}).get("first_name") or "")

    if not chat_id or not text:
        return {"ok": True, "ignored": True, "reason": "No chat message text"}

    res = ORCH.handle_telegram_inbound_event(
        text=text,
        chat_id=chat_id,
        update_id=upd_id,
        sender_name=sender_name,
    )
    reply = str(res.get("reply") or "")
    token = (settings.alerts.TELEGRAM_BOT_TOKEN or "").strip()
    if reply and res.get("authorized") and token:
        try:
            ORCH.alerts.telegram.send_message(reply, symbol="BOT_REPLY", chat_id=chat_id, allow_duplicate=True)
        except Exception:
            pass
    return res


@app.get("/api/stream")
async def stream_updates():
    client_q: queue.Queue = queue.Queue(maxsize=12)
    ORCH.sse_clients.append(client_q)

    async def gen():
        try:
            init_payload = json.dumps(ORCH.get_dashboard_state())
            yield f"data: {init_payload}\n\n"
            while True:
                try:
                    msg = client_q.get_nowait()
                    yield msg
                except queue.Empty:
                    yield ": keepalive\n\n"
                await asyncio.sleep(1.0)
        finally:
            if client_q in ORCH.sse_clients:
                ORCH.sse_clients.remove(client_q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# Mount OLD web static files (vendors, 3D assets, tokens.css, styles.css, preview.js, app.js) cleanly
if os.path.isdir(WEB_DIR):
    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web_static")


if __name__ == "__main__":
    uvicorn.run(app, host=settings.HOST, port=settings.PORT, reload=False, log_level="warning")
