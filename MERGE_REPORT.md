# MERGE REPORT — NSE-QUANT Cash-Equity 8-Agent Cockpit (`merge-ui`)

**Git Branch**: `merge-ui` (inside `nse-quant-ladder/`; `main` branch preserved untouched)  
**UI Source of Truth**: OLD `NSE-QUANT // 3D NEURAL COCKPIT` ([web/tokens.css](web/tokens.css))  
**Feature Source**: NEW 8-Agent NSE Cash-Segment Multi-Agent Trading Assistant  

---

## 1. What Was Ported

### Backend Modules & Adapters
- **Adapters (`adapters/`)**: Abstract interfaces (`MarketDataAdapter`, `NewsFeedAdapter`, `PublicScraperAdapter`, `AlertAdapter`) backed strictly by free sources (`yfinance`, ET Markets / Moneycontrol / LiveMint / Business Standard RSS, NSE/BSE public corporate announcements, Telegram & CallMeBot/Meta Cloud WhatsApp).
- **8 Independent Agent Modules (`agents/`)**:
  1. `NewsAgent`: Continuous 5m (24x7) RSS + NSE/BSE ingestion, event-type classification, `BULLISH`/`BEARISH`/`NEUTRAL` badge, `1–5` strength, one-line rationale, deduplication.
  2. `PlannerAgent`: Post-market (`15:35 IST`) & Pre-market (`08:30 IST`) + on-demand Top-5 cash watchlist (`R:R >= 1:2`), global cues (`GIFT Nifty`, S&P 500, Nasdaq, Crude, USD/INR), cash share sizing, invalidation, plus **09:15 IST Opening Gap-Up / Gap-Down Verification** (`verify_gap_validity`: `VALID_0915` / `INVALIDATED_GAP` / `PENDING_0915`).
  3. `TechnicalAgent`: `5m`/`15m` VWAP, EMA 9/21/50, RSI(14), MACD, Supertrend, ATR(14), Bollinger Bands, Relative Volume, Volume Profile (`POC`/`VAH`/`VAL`), 15m ORB, Classic Pivots + CPR, PDH/PDL.
  4. `PatternAgent`: ORB breakout/breakdown, bull/bear flags & pennants, double top/bottom, head & shoulders, cup & handle, ascending/descending triangles, engulfing, hammer/shooting star, inside bar, gap fill/continuation.
  5. `SMCAgent`: Market structure (`HH/HL/LH/LL`), BOS, CHoCH, Order Blocks (`OB`), Fair Value Gaps (`FVG`), Liquidity Sweeps (equal highs/lows, `PDH`/`PDL`), Premium/Discount zones, Breaker Blocks.
  6. `RiskAgent` (Absolute Veto): `1%` capital risk/trade cap (including explicit veto if manual qty exceeds `1%` risk budget), max `3` trades/day, `2.5%` daily loss cap lock, `>2.5 ATR` anti-chasing block, `09:15–09:20 IST` & `>=14:45 IST` entry blocks, `15:10 IST` force-exit alert, full NSE cash brokerage + STT + stamp + SEBI + GST math (`<=10%` of expected profit), `1R` breakeven + `1.5x ATR` trailing rules.
  7. `ConfluenceAgent`: 6 weighted factors (trend, momentum, structure, pattern, volume, news), emitting active signal only if `>= 4/6` agree **AND** `RiskAgent` approves.
  8. `BacktestAgent`: Multi-month `5m`/hybrid historical backtest across `ORB_MOMENTUM`, `VWAP_EMA_PULLBACK`, `SMC_OB_REVERSAL`, `SUPERTREND_VOLUME` with automatic disabling below thresholds (`win_rate < 42%`, `avg_r < 0.15`, `max_dd > 18%`), plus Signal Journal & Per-Agent Accuracy.
- **Orchestrator & Storage (`engine/`, `core/`, `web_server.py`)**: FastAPI + Uvicorn server preserving `python -u web_server.py`, `$PORT`, `HOST`, and `/healthz` for Render ([render.yaml](render.yaml)); SQLite persistence across 8 tables; SSE real-time stream (`/api/stream`); Agent Status Strip telemetry (`RUNNING` / `IDLE` / `ERROR` + last run IST).

### UI & Visual Design System
- Extracted all visual tokens into [web/tokens.css](web/tokens.css) directly from the OLD `web/styles.css` (dark obsidian `#03060c` void, `#060b14`/`#08101d` cards, `rgba(56,189,248,0.14)` borders, `--font-mono`, `#10f59d` / `#ff3b5c` / `#ffb830` / `#22d3ee` / `#38bdf8` / `#a78bfa`).
- Replaced top header & 3D scene center with **Cash-Equity Intraday First** workflow:
  - View 1: **3D Cockpit** with `3D Cash Watchlist Topology` (`RelVol × % Change × ATR`, bullish/bearish coloring, drag-to-orbit, scroll-to-zoom, animated Bezier threads linking active fills to 3D nodes).
  - View 2: **Tech · SMC Chart** (`5m`/`15m` candlesticks with VWAP/EMA, BB/Supertrend, ORB/PDH/CPR, SMC zones, Patterns, Volume Profile, Entry/SL/T1 lines, 8-agent meters).
  - View 3: **Planner · Desk · News** (Max-5 Planner + `09:15 Gap` check, Cash Scanner + Lookup, Paper Order Terminal gated behind `ALLOW_LIVE_ORDERS=false`, Open Paper Positions with `1R` trailing SL, Continuous News Agent with `ALL / BULLISH / BEARISH / MACRO`, Strength `1–5`, 1-line reason, ticker chips).
  - View 4: **Backtest · Journal** (Strategy Scoreboard, Per-Agent Accuracy, Signal Journal, Telegram/WhatsApp Alerts, 8-Agent Audit Log Console).
  - Persistent Risk Veto Banner, 8-Agent Status Strip, Mobile (`<=900px`) bottom-tab navigation bar, and mandatory footer: `"Decision-support only. Not financial advice."`

---

## 2. What Was Moved, Replaced, or Dropped (and Why)

| Legacy Item | Disposition | Reason |
|---|---|---|
| Hardcoded fake metrics (`daily_pnl = 14820.50`, `trades = 18`, `wins = 13`, `losses = 5`, `242.5 trades/hr`, `96.4% fill`, random Gauss MTM jitter, hardcoded `corr_matrix`, conflicting `68.4%` vs `72.2%` win rates) | **Removed** | Replaced with single-source-of-truth SQLite/adapter calculations (`"—"` when zero closed trades; `SIMULATED` badges on paper/experimental modules) |
| Primary `NIFTY / BANKNIFTY / SENSEX / FINNIFTY` 0DTE Pair Ladder, Edge Oscillator, Ladder Walk, Fill Heatmap, Monte Carlo Fan-Out | **Isolated to collapsed `EXP (DERIV · SIM)` tab (`engine/experimental_derivatives.py`)** | Keeps main flow strictly NSE Cash-Segment Equities (`NO F&O`), preserves old derivatives logic off by default, clearly badged `SIMULATED` |
| Options 3D Orderbook Sphere geometry inside `#neural-shell-mount` | **Replaced with 3D Cash Watchlist Topology (`web/neural_shell.js`)** | Retains identical WebGL shell aesthetics, radar rings, drag orbit & zoom while visualizing cash `RelVol × % Change × ATR` |
| Raw `ThreadingHTTPServer` in `web_server.py` & unfiltered `MIS 5x` `/api/order` without risk caps | **Replaced by FastAPI/Uvicorn `web_server.py` routed through `RiskAgent` + `PaperTradeManager`** | Integrates 8-agent async warmup, SSE streaming, `ALLOW_LIVE_ORDERS` env gate, and 1% Risk / Cost / IST vetoes while keeping identical Render startup (`python -u web_server.py`) |
| Legacy CLI/scripts (`main.py`, `demo.py`, `data/`, `execution/`, `risk/`, `strategy/`, `ui/`, `web/preview.html`, `web/vendor/*`, `web/assets/*`) | **Preserved untouched** | Complies with `"Never delete old files; replace only after the port works"` |

---

## 3. How to Run

### Local Run
```bash
cd nse-quant-ladder
pip install -r requirements.txt
python -u web_server.py
```
Then open **`http://127.0.0.1:8765`** (or `http://localhost:8765`).

### Environment Configuration (`.env`)
Copy `.env.example` to `.env`:
- `TRADING_MODE=PAPER` (`PAPER` default; `ALLOW_LIVE_ORDERS=false` locks live order routing)
- `CAPITAL_INR=100000`, `MAX_RISK_PER_TRADE_PCT=1.0`, `DAILY_LOSS_CAP_PCT=2.5`, `MAX_TRADES_PER_DAY=3`
- Optional alerts: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, or `WHATSAPP_PROVIDER=CALLMEBOT` / `META_CLOUD`

### Render Deployment ([render.yaml](render.yaml))
- Build Command: `pip install -r requirements.txt`
- Start Command: `python -u web_server.py`
- Health Check Path: `/healthz`

---

## 4. Verification & Known Gaps

### Automated & Live Verification
- **Syntax & Build**: `node --check web/app.js web/charts.js web/neural_shell.js` + DOM ID parity (`168` IDs matched, `0` missing) + `python -m compileall -q` passed.
- **Unit & API Suite**: `python -m pytest -v tests/test_suite.py` — **8 passed** covering all 8 agents, `09:15 IST` gap verification, manual `1%` qty veto, `ALLOW_LIVE_ORDERS=false` block, `/api/derivatives/control`, and `/api/alerts/send`.
- **Headless Chromium Verification (`http://127.0.0.1:8765`)**: Verified zero console/page errors across Desktop (`1280×800`) and Mobile (`390×844`), 3D orbit/zoom, Tech/SMC `5m`/`15m` chart, Next-Day Planner + `09:15 Gap` check, Order Terminal Risk veto & Paper fill + square-off (`Win Rate` transitioning cleanly from `—` to real computed `0%`), News filters, Backtest/Journal/Alerts, `EXP (DERIV · SIM)` step simulation, and Mobile bottom-tab navigation.

### Known Gaps
1. **Free NSE Public Endpoint Throttling**: `nseindia.com/api/corporate-announcements` periodically throttles unauthenticated HTTP sessions or returns empty data outside market hours (`NSE/BSE: WARN` badge), falling back cleanly to BSE public announcements and RSS feeds without crashing.
2. **Free `yfinance` 5m History Depth**: `yfinance` returns up to `60d` of `5m` bars per request; `BacktestAgent` accumulates `5m` bars locally into SQLite `candles_cache` over time and supplements older months with `1h` bars (`Hybrid 1h+5m`).
3. **Broker Live Execution Adapter**: `ALLOW_LIVE_ORDERS=true` unlocks UI mode selection, while live broker API execution remains intentionally unimplemented (all orders execute against `PaperTradeManager` as decision-support paper fills).
4. **Compact Mini-Chart Labels**: On narrower `1280px` desktop widths, long strategy keys in the mini `BACKTEST STRATEGY GUARD` cockpit widget truncate cleanly while full strategy names appear in the View 4 Scoreboard table.
