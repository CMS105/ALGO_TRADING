"""
web_server.py — Unified FastAPI Cockpit Server (Cash-Equity Intraday First).
Bridges the 8-Agent NSE Cash-Segment backend behind the preserved
NSE-QUANT 3D Neural Cockpit frontend, while isolating legacy options/pair-ladder
simulation behind /api/derivatives/* (off by default).

Run locally or on Render (render.yaml):
    python -u web_server.py
"""

import asyncio
import json
import mimetypes
import os
import queue
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

from config import BASE_DIR, settings
from engine.experimental_derivatives import ExperimentalDerivativesEngine
from engine.orchestrator import MultiAgentOrchestrator

ORCH = MultiAgentOrchestrator()
EXP_DERIV = ExperimentalDerivativesEngine()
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
    ORCH.start_background_loops()
    yield
    ORCH.running = False


app = FastAPI(
    title="NSE-QUANT // Cash-Equity Multi-Agent Cockpit",
    description="NSE Cash-Segment Intraday Assistant (NO F&O in main flow, Paper Mode default)",
    lifespan=lifespan,
)


@app.middleware("http")
async def _no_store_ui_assets(request, call_next):
    response = await call_next(request)
    path = request.url.path or "/"
    if path in ("/", "/index.html", "/preview.html") or path.endswith((".css", ".js", ".html")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


class UnifiedOrderRequest(BaseModel):
    symbol: str
    side: str                       # BUY | SELL | LONG | SHORT
    entry_price: Optional[float] = None
    price: Optional[float] = None
    stop_loss: float = 0.0
    target_1: Optional[float] = None
    target: Optional[float] = None
    target_2: Optional[float] = None
    qty: Optional[int] = None
    requested_qty: Optional[int] = None
    atr: Optional[float] = None
    strategy: str = "MANUAL_DESK"
    product: str = "MIS"
    order_type: str = "MARKET"
    execution_mode: str = "PAPER"   # PAPER (default) | LIVE (gated by ALLOW_LIVE_ORDERS env)


class SquareOffRequest(BaseModel):
    trade_id: Optional[int] = None
    order_id: Optional[int] = None


class AlertTestRequest(BaseModel):
    channel: str = "BOTH"
    symbol: str = "RELIANCE"
    message: str = "NSE Cash Assistant alert."


@app.get("/healthz")
def healthz():
    return {
        "ok": True,
        "service": "nse-quant-cash-cockpit",
        "segment": "NSE_CASH_EQ",
        "mode": settings.trading.TRADING_MODE,
        "live_orders_enabled": settings.trading.ALLOW_LIVE_ORDERS,
    }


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


@app.get("/api/analyze/{symbol}")
def analyze_symbol(symbol: str, timeframe: str = Query("5m", pattern="^(5m|15m)$")):
    res = ORCH.analyze_symbol(symbol, timeframe=timeframe, enforce_time_rules=False)
    ORCH.broadcast_state()
    return {"ok": res.get("error") is None, "analysis": res, "state": ORCH.get_dashboard_state()}


@app.get("/api/scanner")
def get_scanner(refresh: str = Query("0")):
    stocks = ORCH.refresh_cash_scanner(force=(refresh == "1" or not ORCH.scanner_stocks))
    st = ORCH.get_dashboard_state()
    return {
        "ok": True,
        "updated_ist": st["scanner"]["updated_ist"],
        "error": st["scanner"]["error"],
        "stocks": stocks,
        "upcoming": st["scanner"]["upcoming"],
        "news": st["news"],
    }


@app.get("/api/stock")
def lookup_stock(symbol: str = Query("")):
    sym = symbol.strip().upper()
    if not sym:
        raise HTTPException(status_code=400, detail="Missing symbol")
    item = ORCH.lookup_stock(sym)
    if not item:
        return {"ok": False, "error": f"Symbol '{sym}.NS' not found or feed unavailable."}
    analysis = ORCH.analyze_symbol(sym, timeframe=ORCH.active_timeframe, enforce_time_rules=False)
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


@app.post("/api/order")
@app.post("/api/paper/order")
def place_order(req: UnifiedOrderRequest):
    if req.execution_mode.upper() == "LIVE" and not settings.trading.ALLOW_LIVE_ORDERS:
        return {
            "ok": False,
            "error": "LIVE ORDER BLOCKED: Live order placement is disabled (ALLOW_LIVE_ORDERS=false). Running in PAPER mode.",
        }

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
    side_norm = "LONG" if req.side.strip().upper() in ("BUY", "LONG") else "SHORT"
    if sl <= 0:
        sl = round(entry - atr if side_norm == "LONG" else entry + atr, 2)
    if t1 <= 0:
        dist = max(0.5, abs(entry - sl))
        t1 = round(entry + 2.0 * dist if side_norm == "LONG" else max(0.5, entry - 2.0 * dist), 2)
    t2 = float(req.target_2 or 0.0)
    if t2 <= 0:
        dist = max(0.5, abs(entry - sl))
        t2 = round(entry + 3.0 * dist if side_norm == "LONG" else max(0.5, entry - 3.0 * dist), 2)

    req_qty = req.requested_qty if req.requested_qty is not None else req.qty
    out = ORCH.paper_trader.open_paper_trade(
        symbol=sym,
        side=side_norm,
        entry_price=entry,
        stop_loss=sl,
        target_1=t1,
        target_2=t2,
        atr=atr,
        strategy=req.strategy,
        enforce_time_rules=False,
        requested_qty=req_qty,
    )
    ORCH.broadcast_state()
    if not out.get("ok"):
        return {**out, "state": ORCH.get_dashboard_state()}
    return {**out, "order": {"order_id": out["trade_id"], "entry_price": entry, "symbol": sym}, "state": ORCH.get_dashboard_state()}


@app.post("/api/squareoff")
def squareoff(req: Optional[SquareOffRequest] = None):
    tid = None
    if req is not None:
        tid = req.trade_id if req.trade_id is not None else req.order_id
    if tid is not None:
        return close_paper_order(tid)

    open_trades = ORCH.storage.get_paper_trades(status="OPEN")
    if not open_trades:
        return {"ok": False, "error": "No open paper positions to close.", "state": ORCH.get_dashboard_state()}
    total_net = 0.0
    for t in open_trades:
        sym = t["symbol"]
        ltp = (ORCH.latest_quotes.get(sym) or ORCH.market_adapter.get_quote(sym)).get("ltp") or t["entry_price"]
        res = ORCH.paper_trader.close_manual(t["id"], exit_price=ltp)
        if res.get("ok"):
            total_net += float(res.get("net_pnl_inr", 0.0))
    ORCH.broadcast_state()
    return {"ok": True, "closed_pnl": round(total_net, 2), "state": ORCH.get_dashboard_state()}


@app.post("/api/paper/close/{trade_id}")
def close_paper_order(trade_id: int, exit_price: Optional[float] = None):
    if exit_price is None:
        trades = ORCH.storage.get_paper_trades(status="OPEN")
        t = next((x for x in trades if x["id"] == trade_id), None)
        if t:
            q = ORCH.latest_quotes.get(t["symbol"]) or ORCH.market_adapter.get_quote(t["symbol"])
            exit_price = q.get("ltp") or t["entry_price"]
    res = ORCH.paper_trader.close_manual(trade_id, exit_price=exit_price)
    ORCH.broadcast_state()
    return {**res, "closed_pnl": res.get("net_pnl_inr", 0.0), "state": ORCH.get_dashboard_state()}


@app.post("/api/alerts/send")
def send_alert(req: AlertTestRequest):
    ch = ["TELEGRAM", "WHATSAPP"] if req.channel.upper() == "BOTH" else [req.channel.upper()]
    outcomes = ORCH.alerts.broadcast(req.message, symbol=req.symbol, channels=ch)
    ORCH.broadcast_state()
    return {"ok": True, "outcomes": outcomes, "alerts": ORCH.storage.get_alerts(limit=25), "state": ORCH.get_dashboard_state()}


@app.get("/api/derivatives/state")
def derivatives_state(step: str = Query("0")):
    if step == "1":
        return EXP_DERIV.step_once(force=False)
    return EXP_DERIV.get_state()


@app.post("/api/derivatives/control")
def derivatives_control(body: dict):
    return {"ok": True, "state": EXP_DERIV.control(body)}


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
