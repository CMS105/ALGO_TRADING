# STEP 0 AUDIT — Merging New Cash-Equity 8-Agent Features into Old `NSE-QUANT // 3D NEURAL COCKPIT`

**Branch**: `merge-ui` (inside `c:\Users\dell\OneDrive\Desktop\YT STREAMING\nse-quant-ladder`)  
**OLD Project (Visual Source of Truth)**: `c:\Users\dell\OneDrive\Desktop\YT STREAMING\nse-quant-ladder` (deployed on Render at `https://nse-quant-3d-cockpit.onrender.com`)  
**NEW Project (Feature & Agent Source)**: `C:\Users\dell\OneDrive\Desktop\TRADING BOT` (originally generated as `nse-cash-assistant/` in this workspace)  
**Design Tokens Extracted**: [web/tokens.css](web/tokens.css) (strictly mirrors `web/styles.css`; zero unapproved colors, fonts, or layout styles)

---

## 1. NEW Project Inventory (`C:\Users\dell\OneDrive\Desktop\TRADING BOT`)

### 1A. Core Capabilities & Constraints
- **Scope**: Strictly **NSE Cash-Segment Equities ONLY (`.NS`)** — NO F&O.
- **Cost & Execution Constraints**: Zero paid APIs; decision-support only (`AUTO_EXECUTE = False`, `TRADING_MODE = PAPER` by default unless explicitly overridden via environment variables).
- **Confidence & Auditability**: Every agent inherits `BaseAgent` ([agents/base.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/base.py)), emits `AgentResult(agent_name, symbol, confidence 0..100, bias, summary, reasons, data, timestamp_ist)`, logs to both `logs/<agent>.log` and SQLite `agent_logs`.

### 1B. All 8 Agents
| # | Agent Class / Module | Role & Computation | Inputs | Outputs |
|---|---|---|---|---|
| 1 | `NewsAgent` ([agents/news_agent.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/news_agent.py)) | 24x7 polling every `300s`; extracts tickers + 9 event rules (`earnings`, `order_win`, `block_deal`, `rating_change`, `sebi_action`, `promoter_pledge`, `fund_raise`, `management_change`, `global_cue`); classifies `BULLISH` / `BEARISH` / `NEUTRAL` + strength `1–5` + 1-line reason; deduplicates via SHA-256 `uid` | `RSSNewsAdapter`, `NSEPublicScraperAdapter`, `CASH_UNIVERSE`, `SYMBOL_ALIASES` | Deduplicated `NewsItem` rows in SQLite `news_items`, per-symbol sentiment score |
| 2 | `PlannerAgent` ([agents/planner_agent.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/planner_agent.py)) | Scheduled at `08:30 IST` & `15:35 IST` + on-demand; evaluates `CASH_UNIVERSE`, 20d relative volume, sector relative strength, global cues (`^GSPC`, `^IXIC`, `CL=F`, `INR=X`, GIFT Nifty); outputs max `5` setups (`R:R >= 2.0`), cash qty for 1% risk, invalidation, confidence *(Gap: does not yet check 09:15 IST opening gap-up/down validity dynamically before marking an entry valid — must add in Step 3b)* | `YFinanceMarketAdapter`, `NSEPublicScraperAdapter`, `NewsAgent` | Ranked `WatchlistPlanItem` list stored in `planner_watchlist` |
| 3 | `TechnicalAgent` ([agents/technical_agent.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/technical_agent.py)) | Computes on `5m` and `15m` candles: session `VWAP`, `EMA 9/21/50`, `RSI(14)`, `MACD` + signal + hist, `Supertrend(10,3)`, `ATR(14)`, `Bollinger Bands`, Relative Volume, `Volume Profile` (`POC/VAH/VAL`), 15m Opening Range (`orb_high/orb_low`), Classic Pivots (`pivot/r1/s1`), `CPR` (`tc/ pivot/ bc`), `PDH/PDL` | `5m` & `15m` OHLCV DataFrames | Indicator dict, series arrays for charting, trend/momentum/volume votes |
| 4 | `PatternAgent` ([agents/pattern_agent.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/pattern_agent.py)) | Detects 10 chart/candlestick patterns: `ORB_BREAKOUT`/`ORB_BREAKDOWN`, `BULL_FLAG`/`BEAR_FLAG`, `PENNANT`, `DOUBLE_TOP`/`DOUBLE_BOTTOM`, `HEAD_AND_SHOULDERS`/`INV_HEAD_AND_SHOULDERS`, `CUP_AND_HANDLE`, `ASCENDING_TRIANGLE`/`DESCENDING_TRIANGLE`, `BULLISH_ENGULFING`/`BEARISH_ENGULFING`, `HAMMER`/`SHOOTING_STAR`, `INSIDE_BAR`, gap-up/gap-down fill/continuation | OHLCV `5m` / `15m` + ORB levels | `PatternDetection` markers with `trigger_price`, `target_price`, `stop_price`, `start_idx`, `end_idx` |
| 5 | `SMCAgent` ([agents/smc_agent.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/smc_agent.py)) | Detects HH/HL/LH/LL swing points, `BOS`, `CHOCH`, Order Blocks (`OB`), Fair Value Gaps (`FVG`), Liquidity Sweeps (equal H/L & `PDH`/`PDL`), Premium/Discount equilibrium zones, Breaker Blocks | OHLCV DataFrame + `PDH`/`PDL` | Chart-ready `SMCZone` boxes/lines + swing structure list |
| 6 | `RiskAgent` ([agents/risk_agent.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/risk_agent.py)) | Absolute **veto power**: max `1%` risk/trade, max `3` trades/day, `2.5%` daily loss cap lock, anti-chasing veto (`> 2.5 ATR` from trigger), time blocks (`09:15–09:20 IST` opening 5m & `>= 14:45 IST`), `15:10 IST` force-exit warning, full NSE intraday charges (`compute_nse_cash_intraday_charges`: brokerage + `0.025%` STT + NSE txn + SEBI + IPFT + stamp + `18%` GST) vetoing if cost `> 10%` of expected profit, `1R` BE + `1.5x ATR` trail rules | Trade params, `ATR`, daily stats, IST time | `RiskVerdict` (`approved`, `veto_reasons`, `warnings`, `position_size_shares`, `trailing_rules`, `force_exit_alert`, `daily_locked`) |
| 7 | `ConfluenceAgent` ([agents/confluence_agent.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/confluence_agent.py)) | Weighted score (`trend: 20`, `structure: 20`, `pattern: 18`, `momentum: 16`, `volume: 14`, `news: 12` = 100); requires `>= 4/6` factors agreeing **AND** `RiskAgent` approval | Outputs from Agents 1, 3, 4, 5, 6 | Signal decision ticket (`entry`, `sl`, `t1`, `t2`, `rr`, `qty_shares`, `agent_scores`) |
| 8 | `BacktestAgent` ([agents/backtest_agent.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/agents/backtest_agent.py)) | Tests 4 strategies (`ORB_MOMENTUM`, `VWAP_EMA_PULLBACK`, `SMC_OB_REVERSAL`, `SUPERTREND_VOLUME`) on multi-month `1h` + cached `5m` history using `1.25x ATR` stop, `2R` target, and `1R` breakeven trailing; computes trades, win rate, avg R, max DD; auto-disables if win rate `< 42%`, avg R `< 0.15`, or max DD `> 18%`; computes per-agent journal accuracy | `YFinanceMarketAdapter.get_long_history_for_backtest` + SQLite `signals_journal` | `strategy_stats` scoreboard, auto-disable gate, `agent_accuracy` |

### 1C. Data Sources & Adapters (`adapters/`)
All sources sit behind ABC contracts in [adapters/base.py](C:/Users/dell/OneDrive/Desktop/TRADING%20BOT/adapters/base.py):
- `MarketDataAdapter` -> `YFinanceMarketAdapter`: `get_ohlcv()`, `get_quote()`, `get_global_cues()`, `get_long_history_for_backtest()`. Includes SQLite candle caching (`candles_cache`) and TTL in-memory cache.
- `NewsFeedAdapter` -> `RSSNewsAdapter`: pulls ET Markets, ET Stocks, Moneycontrol Top/Markets, Business Standard, LiveMint Markets.
- `PublicScraperAdapter` -> `NSEPublicScraperAdapter`: scrapes NSE equities corporate announcements JSON (session cookie warm-up), BSE public announcements API, and public GIFT Nifty / advance-decline cues.
- `AlertAdapter` -> `TelegramAlertAdapter` (Bot API) & `WhatsAppAlertAdapter` (CallMeBot / Meta Cloud API) + `AlertDispatcher`, persisting all alerts to SQLite `alert_history`.

### 1D. Storage & Engine (`core/storage.py`, `engine/`)
- **8 SQLite Tables**: `news_items`, `agent_logs`, `planner_watchlist`, `signals_journal`, `paper_trades`, `strategy_stats`, `alert_history`, `candles_cache`.
- **`PaperTradeManager`**: enforces `RiskAgent` before opening trades, tracks MTM, executes `1R` breakeven move & `1.5x ATR` trailing stop updates, raises `15:10 IST` square-off alert, computes net realized P&L after NSE cash charges.
- **`MultiAgentOrchestrator`**: manages background warmup, `300s` 24x7 news polling, `08:30`/`15:35 IST` planner triggers, `60s` active analysis + MTM loop, and SSE queue broadcast. *(Should also track running/idle/error + last_run_ist per agent for the new Agent Status Strip.)*

### 1E. NEW Project API Endpoints (`app.py`, FastAPI)
| Method | Path | Behavior |
|---|---|---|
| `GET` | `/healthz` | Service health + segment (`NSE_CASH_EQ`) + trading mode |
| `GET` | `/` | Serves HTML dashboard |
| `GET` | `/api/dashboard` | Full state snapshot (analysis, universe, news, watchlist, scoreboard, agent_accuracy, journal, paper_trades, daily_risk, agent_logs, alerts) |
| `GET` | `/api/analyze/{symbol}?timeframe=5m\|15m` | Runs 8-agent analysis on NSE cash ticker + returns OHLCV, indicators, series, SMC zones, patterns, confluence decision |
| `POST` | `/api/news/refresh` | Refreshes RSS + NSE/BSE announcements via `NewsAgent` |
| `POST` | `/api/planner/run?session=...&capital=...` | Runs `PlannerAgent` ranking |
| `POST` | `/api/backtest/run?symbol=...` | Runs `BacktestAgent` scoreboard evaluation |
| `POST` | `/api/paper/order` | Opens Risk-vetoed cash paper position via `PaperTradeManager` |
| `POST` | `/api/paper/close/{trade_id}` | Closes open paper position at exit/LTP with full charge accounting |
| `POST` | `/api/alerts/send` | Sends/logs Telegram/WhatsApp alert |
| `GET` | `/api/stream` | SSE continuous JSON dashboard state stream |

---

## 2. OLD Project Inventory (`c:\Users\dell\OneDrive\Desktop\YT STREAMING\nse-quant-ladder`)

### 2A. Server, CLI & Hosting
- **Web Server**: [web_server.py](web_server.py) (`ThreadingHTTPServer`, `HOST=0.0.0.0`, `PORT` env default `8765`), Render config in [render.yaml](render.yaml) (`startCommand: python -u web_server.py`, `healthCheckPath: /healthz`, Python `3.11.9`).
- **Derivative Simulation Engine** (to move into **Experimental (derivatives)** off by default): `SimulatedFeed`, `IndicatorEngine`, `PairLadderEngine`, `BayesianResidualManager`, `SimulatedOrderManager`, `RiskManager`.
- **Legacy Equity Scanner**: `data/nse_live_scanner.py` (36 stocks fetched via raw Yahoo Chart JSON + ET/LiveMint RSS).
- **Standalone Console & 3D Studio Routes**: `main.py`, `demo.py`, `ui/dashboard.py`, `/preview.html` + `/preview.js` (Holographic Charging Bull vs Bear 3D Studio), plus local `web/vendor/three.module.min.js` & `web/assets/models/*`.

### 2B. Every Panel & Component in OLD `web/index.html`
| Area | ID / Class | Existing Components & Controls |
|---|---|---|
| Global Overlay | `#neural-links-canvas` | 2D fixed canvas drawing animated Bezier filaments between `#live-trades-list` rows and 3D anchor nodes |
| Top Header | `.top-bar` | Brand badge `NSE`, `NSE-QUANT // ...`, `.view-tabs` (`3D COCKPIT`, `ORDERS · STOCKS · NEWS`), `.index-switcher` (`NIFTY`, `BANKNIFTY`, `SENSEX`, `FINNIFTY`), `.top-kpis` (`SPOT`, `PAIR RATIO`, `PAIR GAP`, `AVG PAIR`, `WIN RATE`), `.top-controls` (`ORDER`, `FORCE PAIR`, `PAUSE`, `#hdr-clock`, `#live-pill`) |
| Live Ticker Bar | `.ticker-strip` | `LIVE FEED` red badge, scrolling marquee `#ticker-content`, `#input-cap` & `#input-k` inputs |
| Cockpit Row 1 Left | `.card-wallet` | `CAPITAL / WALLET`, `#wallet-pnl`, 6 sub-stats (`AVG FILL`, `MED FILL`, `TRADES/HR`, `WIN RATE`, `2ND LEG LAG`, `INDIA VIX`) |
| Cockpit Row 1 Mid | `.card-oscillator` | `EDGE OSCILLATOR`, `#canvas-edge-osc`, 4 side readouts (`LOCKED`, `AVG GAP`, `EV EDGE`, `SET PNL`) |
| Cockpit Row 1 Right | `.card-ladder-walk` | `WHERE A BUY LANDS`, `#canvas-ladder-walk`, `#ladder-tiers` (Rung 01–03, Residual) |
| Cockpit Mid-Left Top | `.card-liq` & `.card-late` | `LIQUIDITY CAPTURE` (`#canvas-liq-cap` + `CE/PE`, `FILL%`, `ATR`) & `LATE ENTRY` (`#canvas-late-entry` + `VWAP`, `RSI14`, `SHRINK`) |
| Cockpit Mid-Left Bot | `.card-live-trades` & `.card-quant-metrics` | `LIVE TRADES` (`#live-trades-list`) & `QUANT METRICS` (`#canvas-qm-bands`, `#canvas-qm-bars`, `#canvas-mc-fan`) |
| Cockpit Hero Center | `.card-neural-shell` | Three.js WebGL sphere (`#neural-shell-mount`, drag to orbit, scroll to zoom) + radar reticle + HUD corners (`.top-left`, `.top-right`) + `.hud-bottom-panel` |
| Cockpit Bottom Row | `.card-fill-arrival`, `.card-decision-trace`, `.card-edge-sig` | `FILL ARRIVAL` (`#canvas-fill-heatmap`), `DECISION TRACE` (`#decision-trace-list`), `EDGE SIGNIFICANCE` (`#canvas-corr-matrix`, `#canvas-pdf-curve`) |
| Desk Left Column | `.desk-scanner-card` & `.desk-upcoming-card` | Trending Intraday Stocks table (`#scanner-tbody`, filter pills `PRIORITY/UNDER100/UNDER300/UPCOMING/GAINERS`, symbol lookup `#input-lookup-sym`) & `UPCOMING WATCHLIST` (`#upcoming-grid`) |
| Desk Center Column | `.desk-stock-hud`, `.desk-order-ticket`, `.desk-positions-card` | Selected stock HUD (`#ord-hud-*`, range bar, 6 metrics), Order Placement Terminal (`BUY/SELL`, `SYMBOL`, `MIS/CNC`, `MARKET/LIMIT/SL-LMT`, `QTY`, `PRICE`, `SL`, `TGT`, `₹5K/15K/30K`, preview bar, submit), Open Positions & MTM (`#positions-list`, `SQUARE OFF ALL`) |
| Desk Right Column | `.desk-news-card` | `LIVE INDIAN MARKET NEWS` (`ALL / BULLISH / BEARISH / MACRO` filters, `#live-news-list` with clickable ticker buttons) |
| Footer | `.bottom-bar` | Bottom status bar (`#ftr-pnl`, disclaimer) |

### 2C. Hard-Coded / Fake / Simulated Stats Identified in OLD Codebase (Must Fix in Step 4)
1. [web_server.py:125-128](web_server.py#L125-L128): Seeded fake intraday stats (`daily_pnl = 14820.50`, `total_trades_today = 18`, `wins = 13`, `losses = 5`, plus `trending_wins = 7`, `sampled_sessions = 10` on lines 167–168).
2. [web_server.py:770](web_server.py#L770): Fabricated `trades_hr = round(180.0 + (s.total_trades_today * 8.4), 1)`.
3. [web_server.py:145-165](web_server.py#L145-L165): Fake initial `fill_sizes`, `second_leg_lags`, and randomized `fill_heatmap` (`random.uniform`), random `edge_history` (`175-188`).
4. [web_server.py:714-739](web_server.py#L714-L739): Random Gaussian Monte Carlo paths (`mc_paths`) and static hardcoded 4x4 `corr_matrix`.
5. [web_server.py:596-599](web_server.py#L596-L599): Random Gaussian price jitter applied to equity MTM around `ltp`.
6. [web/index.html:106,159](web/index.html#L106): Static HTML defaults (`+₹14,820.50`, `242.5`, `72.2%`, `96.4%`, `68.4%`, `14.50`) visible before SSE hydration, plus two conflicting win rates (`hdr-winrate: 68.4%` vs `w-winrate: 72.2%`).
7. **Remediation Rule**: Every cockpit & desk number must compute from real SQLite/agent/yfinance telemetry or render `"—"`; all simulated derivatives/paper feeds must carry an explicit `SIMULATED` badge; single source of truth for win rate & P&L; live order placement disabled unless an explicit env flag (e.g., `ALLOW_LIVE_ORDERS=true`) is set, defaulting strictly to `PAPER` mode.

---

## 3. Extracted Design System (`web/tokens.css`)
All visual tokens from `web/styles.css` are captured in [web/tokens.css](web/tokens.css) (`--bg-void: #03060c`, `--bg-card`, `--bg-card-inner`, `--border-dim`, `--border-glow`, `--font-mono`, `--text-main: #d8e6f8`, `--green: #10f59d`, `--red: #ff3b5c`, `--amber: #ffb830`, `--cyan: #22d3ee`, `--blue: #38bdf8`, `--violet: #a78bfa`, radii `2px/3px/4px/50%`, spacing `2px–11px`, shadows/blurs, and animations `pulseDot` / `tickerScroll`).

---

## 4. Integration Mapping Table (NEW Feature -> OLD UI Destination)

| NEW Feature / Agent | Target OLD UI Panel / New Tab (using OLD tokens only) | Notes / Behavior Changes |
|---|---|---|
| **Global Cash-First Top Bar** | `.top-bar` + persistent **Risk Veto Banner** directly under `.top-bar` | Replace `NIFTY/BANKNIFTY` index switcher & `PAIR RATIO/GAP/AVG PAIR` KPIs in primary top bar with **Active Cash Symbol (`RELIANCE`, `TCS`, etc. + lookup)**, `CASH EQ · PAPER MODE` badge, real KPIs (`LTP`, `DAY %`, `RELVOL`, `CONFLUENCE`, `WIN RATE`), and a persistent full-width Risk Banner (capital risk `1%`, `trades/3`, daily loss cap / lock state, timing window & `15:10 IST` alert) |
| **3D Hero Sphere (`NEURAL SHELL`)** | `.card-neural-shell` (same WebGL orbit/zoom, concentric radar rings, Bezier threads `#neural-links-canvas`) | Replace options pair-ladder topology with **3D Cash Watchlist Topology**: 3D pillars/nodes arranged in orbital shell representing watchlist stocks plotted by **Relative Volume × % Change × ATR** with bullish (`--green`) / bearish (`--red`) / neutral (`--cyan`) coloring, hover/HUD telemetry for the selected stock (`Entry / SL / T1 / Conf`), and Bezier signal threads linking live Signals/Paper Trades into active 3D nodes |
| **Agent 1: News Agent** | `.desk-news-card` (and cockpit ticker strip `.ticker-strip`) | Upgrade OLD `LIVE INDIAN MARKET NEWS` with multi-source RSS (`ET`, `Moneycontrol`, `LiveMint`, `Business Standard`) + `NSE/BSE` corporate filings, `ALL / BULLISH / BEARISH / MACRO` filters, ticker chips, sentiment badge, **strength `1–5`**, **1-line reason**, and IST timestamp |
| **Agent 2: Next-Day Planner Agent** | Replaces/upgrades `.desk-upcoming-card` + dedicated **Planner View/Panel** (`POST/PRE PLANNER`) | Rank max `5` setups (`08:30 IST` / `15:35 IST` + manual trigger) with bias, entry zone, SL, T1, T2, R:R (`>= 1:2` enforced), cash share qty for `1%` risk, invalidation condition, global cues strip, AND **09:15 IST opening gap-up/gap-down validity check** before marking an entry valid |
| **Agent 3 + 4 + 5: Tech + Pattern + SMC** | New **Technical & SMC Chart** card in primary Cash Intraday view + `.card-quant-metrics` factor bars | Interactive `5m`/`15m` Candlestick Chart styled with OLD cockpit tokens & grid: toggles for `VWAP + EMA 9/21/50`, `BB + Supertrend`, `ORB + PDH/L + CPR + Pivots`, `SMC Zones (BOS/CHoCH/OB/FVG/Sweeps/Breaker/Prem-Disc)`, `Patterns`, `Vol Profile (POC/VAH/VAL)`, plus **Entry / SL / T1 / T2 horizontal lines**. Real technical indicator readouts replace random quant bands/correlation noise |
| **Agent 6: Risk Agent (Veto)** | **Persistent Top Risk Banner** + `.desk-order-ticket` Pre-Trade Veto Check + `.card-wallet` real metrics | Enforces `1%` risk cap, `3` trades/day, daily loss cap lock, anti-chasing `>2.5 ATR`, no entry `<09:20` or `>14:45 IST`, `15:10` exit alert, NSE brokerage+STT+taxes (`veto if >10% profit`), `1R BE` + ATR trail rules. `.card-wallet` shows honest SQLite P&L, Win Rate (single source of truth), Risk Cap, and `PAPER` (or `SIMULATED`) badge |
| **Agent 7: Confluence Agent** | Cockpit `.card-live-trades` (re-titled **Confluence Signals & Executions**) + **Confluence Breakdown Card** inside Desk / Strategy panel | Displays the 6 weighted factor votes (`trend`, `momentum`, `structure`, `pattern`, `volume`, `news`), requires `>= 4/6` agree **AND** `RiskAgent` approval; logs `SIGNAL` vs `WAIT` + exact reasons & R:R |
| **Agent 8: Backtest + Journal** | Dedicated **Backtest & Journal** view tab (accessible alongside `COCKPIT`, `CASH DESK`, `EXPERIMENTAL`) + `.card-edge-sig` real scoreboard preview | Runs `6–12mo` backtesting on cached `5m`/hybrid history (`ORB_MOMENTUM`, `VWAP_EMA_PULLBACK`, `SMC_OB_REVERSAL`, `SUPERTREND_VOLUME`), displays per-strategy Trades / Win % / Avg R / Max DD / `ENABLED` or `AUTO-DISABLED`, Per-Agent journal accuracy, and full Decision Signal Journal table |
| **Agent Status Strip** | Persistent compact strip above bottom bar (or docked under Risk Banner) + `.card-decision-trace` Log Console tab/filter | Shows all 8 agents' status (`RUNNING` / `IDLE` / `ERROR`), confidence `0–100`, last run IST timestamp, plus filterable real agent log console in `.card-decision-trace` |
| **Paper Order Desk & Alerts** | `.desk-order-ticket` & `.desk-positions-card` + **Telegram / WhatsApp Alert Card** | Connects OLD Order Placement Terminal & Open Positions MTM cleanly to SQLite `PaperTradeManager` (respecting Risk veto, real MTM + `1R` trailing SL, brokerage/STT charges; live execution gated behind `ALLOW_LIVE_ORDERS=true` env flag, disabled by default). Adds Telegram/WhatsApp alert test & log history using OLD `.card` styles |
| **OLD Derivatives / Pair Ladder** | Collapsed **`Experimental (Derivatives · SIMULATED)`** tab (off by default) | Preserves `SimulatedFeed`, `PairLadderEngine`, `BayesianResidualManager`, NIFTY/BANKNIFTY/SENSEX/FINNIFTY index switcher, Edge Oscillator, Ladder Walk, Fill Heatmap, and Monte Carlo Fan inside a collapsed/isolated Experimental tab clearly badged `SIMULATED` |
