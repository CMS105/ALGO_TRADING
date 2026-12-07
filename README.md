# DHANVIX BY CMS

**AI-powered algorithmic decision-support platform for Indian cash-equity markets.**

DHANVIX is a research, market-monitoring, technical-analysis and risk-management cockpit designed around NSE/BSE cash equities. It combines a multi-agent analysis pipeline, charting and market-structure tools, a stock scanner, next-day planning, backtesting, paper-trade journaling, alerts and a 3D market-visualization interface.

> **Trading mode:** Decision-support / paper-first. Broker order execution is disabled by default. DHANVIX does not promise returns, prediction accuracy or profitable trades.

---

## Live application

- **DHANVIX Quant Cockpit:** https://nse-quant-3d-cockpit.onrender.com

The Render web service uses the free plan configuration in this repository. Free web services may spin down after inactivity and take time to wake up. A live URL does not imply an always-on service or a licensed real-time exchange feed.

---

## What DHANVIX includes

### Market overview and stock discovery
- NSE cash-equity stock scanning, symbol lookup and ranked watchlists.
- Market-session and exchange-calendar context in IST.
- Market freshness and data-quality states to distinguish fresh, delayed, stale, missing and invalid observations.
- News and corporate-announcement monitoring through configured public sources.
- Global-market cues used as context by the planner.

### Charts and technical analysis
- Interactive Pro Chart and Smart Money Concepts (SMC) chart views.
- Candlestick analysis on supported intraday intervals, including 5-minute and 15-minute analysis.
- Technical overlays and readouts including VWAP, EMA 9/21/50, RSI, MACD, Supertrend, ATR, Bollinger Bands and relative volume.
- Market-structure analysis: swing highs/lows, BOS, CHoCH, order blocks, fair-value gaps, liquidity sweeps and premium/discount zones.
- Chart patterns and opening-range levels.
- Volume Profile levels (POC, VAH and VAL), previous-day levels, pivots and CPR where data is available.
- Trade-plan overlays for entry, stop-loss and targets when a validated setup exists.

**Chart-data limitation:** The current free-source market-data adapter uses Yahoo Finance/yfinance for OHLCV and quote/history requests, with public NSE/BSE sources for selected exchange context and announcements. These sources are not a substitute for a licensed exchange feed or broker-provided tick-by-tick data. Availability, latency, historical depth, corporate-action treatment and intraday coverage can vary. DHANVIX tracks provider and data freshness; users should check the displayed data status before relying on a chart or analysis. Do not interpret a delayed public quote as real-time execution data.


### Strategy research catalogue

DHANVIX combines a small baseline strategy set with a broader 12-setup research catalogue. These are rule-based hypotheses for Indian cash-equity intraday research—not recommendations and not claims of proven profitability. The catalogue records the intended market regime, session, timeframe, entry concept, invalidation condition, data dependencies and evidence status.

#### Baseline strategy set

| Strategy | Core idea | Typical confirmation |
|---|---|---|
| VWAP / EMA Pullback | Join an established intraday trend after a pullback toward VWAP or a short EMA | EMA 9/21 direction, price reclaim/hold around VWAP, RSI and relative-volume confirmation |
| ORB Momentum | Trade a confirmed break from an opening or short-term consolidation range | Completed range, candle close beyond range, volume expansion and broader index direction |
| Supertrend / Volume Reversal | Evaluate a Supertrend direction change with participation confirmation | Supertrend flip, relative volume and VWAP alignment |

#### Extended 12-setup catalogue

| # | Setup | Research hypothesis | Main filter / invalidation |
|---:|---|---|---|
| 1 | Relative Strength / Weakness vs Nifty | Prefer stocks outperforming a rising benchmark or underperforming a falling benchmark | Benchmark agreement and liquidity; invalidate if the index diverges or price returns inside the breakout range |
| 2 | Day High / Low Breach with Index Agreement | Trade a break of the developing session high/low in the direction of the index | Relative-volume expansion; avoid late chasing and invalidate on a close back inside the range |
| 3 | 5 EMA Alert-Candle | Use an alert candle around EMA 5 and trigger on a break of its opposite extreme | Explicit alert-candle high/low and stop; test the 5m and 15m variants separately |
| 4 | Inside-Candle Breakout | Trade expansion from a candle contained within the prior mother candle | Break of the inside-bar boundary; opposite boundary is the invalidation reference |
| 5 | Post-12:30 Consolidation Breakout | Look for an afternoon expansion after a tight midday range | Volume expansion and directional alignment; invalidate if price re-enters the box |
| 6 | 15-Minute Opening Range Breakout | Trade a break of the completed 09:15–09:30 IST range | Test trend-day filters separately; failed close back inside the range invalidates the setup |
| 7 | Full-Gap Opening Range Breakout | Look for opening-range continuation when the open is beyond the previous day's high/low | Gap direction and OR breakout must agree; gap fill invalidates continuation |
| 8 | Last-Hour / Closing Momentum | Participate in a sustained late-session trend | VWAP/EMA and volume alignment; same-session exit rules apply |
| 9 | Market Profile / Value-Area Trading | Evaluate rejection or reclaim around verified VAH/VAL levels | Requires genuine Market Profile/TPO inputs; remains unavailable when those inputs are absent |
| 10 | M and W Reversal Patterns | Evaluate double-top/double-bottom structures after neckline confirmation | No signal before a confirmed neckline break; invalidate on a reclaim of the pattern extreme |
| 11 | Trap / Stop-Hunt Reversal | Evaluate a failed breakout followed by a decisive close back through the level | Objective false-break level and wick-based invalidation |
| 12 | Order-Book / Tape Scalping | Research bid/ask depth imbalance and trade-flow velocity near key levels | Requires timestamped L2 depth and tick data; disabled when those data are unavailable |

**Implementation and lifecycle status:** The catalogue metadata and causal evaluators are in `core/strategy_catalogue.py` and `core/strategy_catalogue_rules.py`. A strategy being present in the catalogue or having an evaluator does not mean it is approved for use. The application distinguishes research, backtesting, validation, shadow testing, approved, disabled and data-unavailable states. The Market Profile setup must remain unavailable without verified profile data; the order-book/tape setup is not implemented and must remain unavailable without genuine L2/tick data. Never synthesize either data type from ordinary OHLCV candles.

#### Chart patterns and price-action structures

The pattern layer also detects or evaluates ORB breakouts/breakdowns, bull/bear flags, pennants, double tops/bottoms, head-and-shoulders and inverse head-and-shoulders, cup-and-handle, ascending/descending triangles, bullish/bearish engulfing candles, hammer/shooting-star candles, inside bars and gap-fill/continuation structures. SMC overlays include swing structure (HH/HL/LH/LL), Break of Structure (BOS), Change of Character (CHoCH), order blocks, fair-value gaps, liquidity sweeps, breaker blocks and premium/discount zones.

These are descriptive features and candidate conditions. A detected pattern is not a standalone trade instruction; confirmation, data quality, risk approval and out-of-sample testing still apply.

#### How the strategies are researched and evaluated

The research workflow is designed to reduce hindsight bias and overfitting:

1. **Define the hypothesis before testing:** document market regime, timeframe, session window, entry trigger, stop/invalidation, exit logic and required data.
2. **Use time-ordered data:** construct signals only from information available at that bar. Do not use future candles to confirm a swing or pattern.
3. **Separate development and evaluation:** use chronological training/development, validation and untouched out-of-sample periods; use walk-forward tests when enough history is available.
4. **Model realistic frictions:** include brokerage, STT, exchange transaction charges, GST, stamp duty, spread, slippage, partial fills and liquidity constraints where data permits.
5. **Measure more than win rate:** report trade count, expectancy in R, average win/loss, profit factor, maximum drawdown, exposure, turnover and performance by symbol, regime, session and year.
6. **Check robustness:** compare parameter variants, benchmark-relative results and buy-and-hold or simple baseline comparisons; test sensitivity to costs and missing data.
7. **Paper/shadow test before approval:** record live-time signals without placing orders, compare expected and observed fills, monitor drift and require explicit human approval. No strategy is promoted automatically.

A backtest is only as credible as its data and assumptions. Survivorship bias, look-ahead bias, overfitting, corporate actions, stale instruments, missing candles and optimistic fills can materially distort results. Results from US-market academic studies do not establish an edge in Indian equities; every rule must be re-tested on the relevant NSE/BSE universe and period.

#### Research foundations and source transparency

The strategy ideas are drawn from a mixture of peer-reviewed technical-analysis research, exchange data documentation, established indicator/market-structure concepts and practitioner-originated Indian intraday hypotheses. The exact thresholds, combinations, session filters, risk rules and code in DHANVIX are project-specific implementations and should not be attributed to any paper unless that paper explicitly specifies them.

- **Lo, Mamaysky & Wang (2000), “Foundations of Technical Analysis: Computational Algorithms, Statistical Inference, and Empirical Implementation,” *The Journal of Finance*.** Research on systematic/algorithmic recognition of chart patterns and whether patterns add information. It motivates objective, reproducible pattern definitions; it does not validate DHANVIX's individual pattern thresholds or Indian intraday profitability. [NBER working paper](https://www.nber.org/papers/w7613) · [Journal of Finance version](https://doi.org/10.1111/0022-1082.00265)
- **Brock, Lakonishok & LeBaron (1992), “Simple Technical Trading Rules and the Stochastic Properties of Stock Returns,” *The Journal of Finance*.** Examines moving-average and trading-range-break rules on historical Dow Jones data using statistical tests. It is relevant background for trend and breakout hypotheses, not evidence that those rules work today in NSE/BSE cash equities. [Journal article](https://doi.org/10.1111/j.1540-6261.1992.tb04681.x)
- **NSE Data & Analytics — Historical Data Dissemination, Capital Market Segment.** Describes exchange historical datasets such as bhavcopy, index data, security masters, order-book snapshots and trades. This is a reference for the types of primary-market data needed for stronger research; access, licensing and completeness must be checked before use. [NSE historical-data documentation](https://nsearchives.nseindia.com/web/sites/default/files/inline-files/Data_details_CM_1.pdf)
- **Practitioner-originated Indian intraday material.** The 12-setup catalogue records practitioner/community attributions (including Indian intraday research summaries and technique notes) alongside an evidence-quality label. These are treated as hypothesis sources, not peer-reviewed proof. Where the repository does not contain a verifiable public bibliographic reference, the attribution is intentionally kept broad rather than inventing a citation.

**Important distinction:** Research references inform the design of hypotheses and testing discipline. They do not certify the strategies, imply endorsement by the cited authors/exchanges, or guarantee performance. DHANVIX's own backtests and paper/shadow records must provide the evidence for any future approval.

### Multi-agent analysis
The cash-equity analysis pipeline is organized into eight specialist agents:

1. **News Agent** — collects and classifies market news and corporate events, with deduplication and symbol association.
2. **Planner Agent** — prepares a limited ranked watchlist using relative volume, sector strength and global cues; includes an opening-gap validity check.
3. **Technical Agent** — calculates technical indicators and chart-ready series.
4. **Pattern Agent** — detects configured candlestick and chart patterns.
5. **SMC Agent** — evaluates price structure, liquidity and Smart Money Concepts zones.
6. **Risk Agent** — independently evaluates position risk, timing, costs and risk limits; can veto a setup.
7. **Confluence Agent** — combines trend, structure, pattern, momentum, volume and news evidence into a decision ticket.
8. **Backtest Agent** — evaluates supported strategy variants and maintains strategy statistics and journal metrics.

Agent outputs are decision-support evidence, not guarantees. A signal can correctly resolve to WAIT / NO_TRADE when the data is stale, invalid, incomplete, outside an allowed session or rejected by risk controls.

### Risk controls and paper trading
- Configurable per-trade risk and daily loss limits.
- Maximum-trades-per-day controls and time-of-day restrictions.
- Anti-chasing checks and risk/reward validation.
- Estimated Indian cash-equity transaction charges in trade evaluation.
- Paper positions, mark-to-market tracking, journal and alert history.
- Breakeven and trailing-stop logic for paper-trade management.
- Live order execution remains disabled by default and is not the normal operating mode.

### Backtesting and research
- Strategy evaluation for configured cash-equity approaches such as ORB momentum, VWAP/EMA pullback, SMC order-block reversal and Supertrend/volume.
- Strategy statistics including trade count, win rate, average R and drawdown where available.
- Strategy gating and journal-based agent evaluation.
- Historical-data quality and transaction-cost assumptions remain important limitations; backtest output should be treated as research, not a live-performance guarantee.

### 3D visualization and interface
- 3D Cash Watchlist / Neural Cockpit visualization.
- Responsive route-based interface with Home, Signals, Pro Chart, SMC Chart, Technical Analysis, Planner, Scanner, Risk Desk, News, Assistant, Backtest, Journal, Agents, Logs, Alerts, Settings and About views (availability depends on the deployed build).
- Dark Obsidian and Light Ivory themes, Beginner/Pro presentation modes and mobile navigation.

---

## Architecture overview

```text
DHANVIX
├── web_server.py             FastAPI application and web/API host
├── engine/
│   └── orchestrator.py       Coordinates agents, analysis and market refresh
├── agents/                   Eight specialist analysis agents
├── adapters/
│   ├── base.py               Provider interface contracts
│   ├── market-data adapter   OHLCV, quotes and global cues
│   ├── news adapter          RSS/news ingestion
│   ├── public scraper        Public NSE/BSE context and announcements
│   └── alert adapters        Telegram / WhatsApp integrations
├── core/
│   ├── market_data.py        OHLCV validation and freshness classification
│   ├── market_calendar.py    Exchange-session calendar
│   ├── storage.py            SQLite / PostgreSQL persistence
│   └── jobs.py               Job queue, scheduling and system health
├── strategy/                 Indicators and strategy components
├── risk/                     Risk and paper-trade controls
├── data/                     Market-feed and data utilities
├── web/
│   ├── index.html            Main application shell
│   ├── js/                   Route views, state, chart and UI modules
│   ├── charts.js             Chart rendering
│   ├── styles.css            Application styling
│   └── assets/               3D assets and static resources
├── worker.py                 Independent background job worker
├── scheduler.py              Exchange-calendar-aware job scheduler
├── rl_worker.py              Separate optional RL inference worker
├── Dockerfile
├── Dockerfile.rl-worker
├── docker-compose.yml
├── render.yaml
└── requirements.txt
```

The exact repository may contain additional modules and tests beyond this high-level map.

### Market-data quality pipeline

The market-data quality layer records the exchange, symbol, timeframe, provider, source timestamp, retrieval timestamp and validation outcome. It distinguishes:

- `FRESH`
- `DELAYED`
- `STALE`
- `MISSING`
- `INVALID`

OHLCV checks include required columns, parseable and unique timestamps, chronological ordering, finite numeric values, positive prices, valid high/low relationships and non-negative volume. Strategy consumers should reject unusable observations rather than silently treating missing or stale data as current.

The adapter interface is designed so that a broker or licensed exchange-data provider can be integrated without rewriting the analysis agents. A provider change must still be validated for symbol mapping, exchange, interval, timestamp convention, session boundaries, adjustments and data entitlements.

---

## Local setup

### Requirements
- Python 3.11.x (the Render blueprint pins Python 3.11.9).
- Git.
- A supported SQLite setup for local development; PostgreSQL is recommended for split cloud services and shared persistent state.
- Optional API credentials only for integrations you choose to enable.

### 1. Clone the repository

```bash
git clone https://github.com/CMS105/ALGO_TRADING.git
cd ALGO_TRADING
```

### 2. Create and activate a virtual environment

**Windows PowerShell**
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux**
```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### 4. Configure environment

```bash
# Windows PowerShell
Copy-Item .env.example .env

# macOS / Linux
cp .env.example .env
```

Edit `.env` and set only the credentials and configuration you actually use. Never commit real API keys, broker tokens, database passwords or alert credentials.

### 5. Start the web application

```bash
python -u web_server.py
```

Open:

- http://127.0.0.1:8765/

The server port can be configured with the `PORT` environment variable.

### Optional processes

For a split deployment, the API, background worker and scheduler can run independently:

```bash
python -u worker.py
python -u scheduler.py
```

The optional RL inference process is separate:

```bash
python -u rl_worker.py
```

Use the Docker Compose configuration for the coordinated multi-service deployment:

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f
```

### AWS EC2 Staging & Acceptance Deployment

For staging validation on an AWS EC2 Ubuntu instance (recommended minimum: `t3.small` 2 GB RAM + 2 GB swapfile):

```bash
# 1. Start the 5-service staging stack (PostgreSQL + API + Worker + Scheduler + RL Worker)
docker compose -f docker-compose.staging.yml up -d --build

# 2. Verify container health
docker compose -f docker-compose.staging.yml ps

# 3. Run the automated staging acceptance suite against PostgreSQL
DATABASE_URL=postgresql://dhanvix:dhanvix_staging_pass@127.0.0.1:5432/dhanvix_staging \
  python scripts/acceptance_test.py
```

Keep `ALLOW_LIVE_ORDERS=false`, `AUTO_EXECUTE=false`, and `TRADING_MODE=DECISION_SUPPORT` in `.env`. All services share the persistent `dhanvix_staging_pg` PostgreSQL volume and `dhanvix_staging_data` artifact volume.

All services that share jobs or state must use the same persistent database configuration. Do not rely on an ephemeral container filesystem for production data.

---

## Configuration

See [`.env.example`](./.env.example) for the full list of supported settings. Important settings include:

| Variable | Purpose |
|---|---|
| `APP_ENV` | Development or production environment |
| `SERVICE_ROLE` | API, worker, scheduler or RL worker role |
| `TRADING_MODE` | Defaults to decision-support mode |
| `ALLOW_LIVE_ORDERS` | Defaults to `false`; keep disabled unless a separately reviewed and compliant execution integration is deliberately enabled |
| `CAPITAL_INR` | Capital assumption used by risk calculations |
| `MAX_RISK_PER_TRADE_PCT` | Per-trade risk ceiling |
| `DAILY_LOSS_CAP_PCT` | Daily loss lock threshold |
| `MAX_TRADES_PER_DAY` | Daily trade-count limit |
| `DB_PATH` | Local SQLite database path |
| `DATABASE_URL` | Optional shared PostgreSQL connection |
| `NTFY_TOPIC` | Optional ntfy notification topic |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional Telegram integration |
| `GEMINI_API_KEY` | Optional Gemini assistant integration |
| `DHANVIX_API_TOKEN` | Optional token protecting selected state-changing API routes |

Do not publish populated environment files or screenshots containing secrets.

---

## Deployment

### Render

The repository includes [`render.yaml`](./render.yaml) for the web/API service:

- Runtime: Python
- Build: `pip install -r requirements.txt`
- Start: `python -u web_server.py`
- Health check: `/healthz`
- Decision-support mode with live orders disabled by default.
- Optional secrets and database URL are configured as environment variables.

**Render Free is not a 24×7 compute guarantee.** Free web services can spin down after inactivity, and free background workers are not available. A persistent database is required for durable state across restarts and split services.

### Always-on self-hosted deployment

For an independently running API, worker, scheduler and optional RL worker, the included `docker-compose.yml` can be deployed on a suitable always-on VM (such as AWS EC2 Ubuntu with Persistent PostgreSQL; see [`DEPLOYMENT_AWS.md`](./DEPLOYMENT_AWS.md) for swap tuning, 2 GB RAM limits, Nginx TLS, `--profile local-pg`, and `pg_dump` backups). Configure a persistent database and storage, secure inbound access, backups, monitoring, resource limits and restart policies before exposing the service publicly.

The RL worker uses a separate CPU-only PyTorch dependency set. The web/API service intentionally keeps PyTorch optional to avoid increasing its memory footprint. RL inference is shadow-only and must not be described as live trading execution or an automatically promoted strategy.

---

## Testing

Run the test suite from the repository root:

```bash
python -m pytest -q
```

For a verbose run:

```bash
python -m pytest -v
```

Run the relevant regression tests after changing data validation, candle construction, indicators, signal generation, risk controls, storage or worker behavior.

---

## Chart accuracy and data limitations

A chart is only as reliable as the data behind it. Before using a chart for research or decisions, verify:

1. The selected symbol maps to the correct exchange instrument.
2. The provider and latest source timestamp are visible.
3. The requested timeframe matches the returned candle interval.
4. Candle timestamps use the expected timezone and NSE session boundaries.
5. Candles are chronologically ordered and contain no duplicate timestamps.
6. OHLC values are internally consistent and volume is non-negative.
7. Historical and intraday series use consistent adjustment conventions.
8. Indicators are calculated from the same validated candle series shown on the chart.
9. Incomplete current candles are distinguished from completed candles.
10. Fallback data is compatible with the requested symbol, exchange and timeframe.

The current public/free data setup is suitable for prototyping and research but should not be represented as exchange-grade real-time data. For execution-sensitive use, integrate an appropriately licensed broker/exchange feed and independently test its latency, completeness and reliability.

---

## Regulatory, safety and use disclaimer

DHANVIX is software for educational use, market research and decision support. It is not investment advice, a broker, an exchange or a portfolio-management service. It does not guarantee accuracy, profits or protection from loss.

The main workflow is focused on Indian cash equities; derivatives functionality, if present in the repository, is isolated as experimental/simulated functionality and is not part of the primary cash-equity workflow.

Before adding broker order placement or distributing algorithmic signals to other users, independently review applicable SEBI, NSE, BSE and broker requirements, including retail algorithmic-trading rules, API controls, static-IP requirements where applicable, approvals, audit trails and security obligations. Obtain professional compliance guidance where needed.

Never enable live order execution with real capital until the complete order lifecycle, risk controls, failure handling, broker integration, monitoring and regulatory requirements have been reviewed and tested.

---

## Project status

DHANVIX is under active development. Features and integrations can differ between the default branch, local development, and the currently deployed Render build. Consult the source code, changelog and deployment health before assuming a feature is available in production.

- [Source repository](https://github.com/CMS105/ALGO_TRADING)
- [Changelog](./CHANGELOG.md)
- [Design system](./DESIGN.md)
- [Technical audit notes](./AUDIT.md)


---

## Future development roadmap

The following items are planned or in progress. They are not presented as completed features; availability will depend on implementation, testing, data access and deployment validation.

### 1. Frontend quality assurance
- Complete browser-based end-to-end testing of all application routes on desktop and mobile.
- Validate chart interactions, navigation, responsive layouts, loading states and error handling using Playwright or an equivalent browser test runner.

### 2. Quantitative research and portfolio analytics
- Extend the research engine with additional risk and performance measures, including Sharpe ratio, Sortino ratio, Calmar ratio, Value at Risk (VaR), Conditional Value at Risk (CVaR), correlation and regression analysis.
- Validate calculations against independently reproducible datasets and document assumptions, sample sizes and limitations.

### 3. Reinforcement-learning governance
- Add controlled training and evaluation workflows for the optional RL research worker.
- Introduce model evaluation records, versioning, approval gates and explicit manual promotion controls.
- Keep RL outputs in research/shadow mode; do not allow automatic promotion to live trading.

### 4. Market-data and strategy coverage
- Maintain and refresh verified NSE/BSE instrument reference data, with tests for symbol mapping and exchange separation.
- Improve market-data quality monitoring and prepare an integration boundary for an appropriately licensed broker or exchange-data provider.
- Keep strategies that require unavailable order-book, market-depth or time-and-sales data clearly marked as unavailable until suitable data access exists.

### 5. Market calendar and operational readiness
- Incorporate and verify the official 2027 NSE/BSE trading holiday calendar when published.
- Complete real-browser UI validation, live PostgreSQL validation, Docker Compose build/start testing and resource monitoring on the target Linux environment.
- Prepare persistent database backups, restore testing, HTTPS, monitoring and recovery procedures for AWS staging.

### 6. Cloud deployment and reliability
- Validate the API, background worker, scheduler and optional RL worker as separate services.
- Verify persistent shared state, restart behavior, health checks, logs, memory limits and recovery after instance restarts.
- Automate repeatable, reviewed deployments from GitHub after staging acceptance.

### 7. Recent Cloud Paper-Trading, RL & Telegram Enhancements (`fix/paper-trading-rl-cloud-readiness`)
- **Unified Simulated Paper Pipeline (`core/signal_pipeline.py`, `core/paper_trading.py`):** Converged `ConfluenceAgent` and `ShadowValidationEngine` into a single normalized paper-trading gateway with DB-level partial unique active position guards (`idx_paper_pos_unique_active`), `VARIANT_C_ATR_TRAIL` +1R breakeven activation fix, atomic `reset_paper_account` cleanup, and multi-exchange NSE + BSE intraday coverage (`^NSEI` / `^BSESN`). Live broker orders remain strictly disabled (`ALLOW_LIVE_ORDERS=false`, `TRADING_MODE=DECISION_SUPPORT`).
- **End-to-End RL Training & Governance (`core/rl/experience_adapter.py`, `core/rl/artifacts.py`, `core/rl/trainer.py`, `rl_worker.py`):** Canonicalized 26-D `schema_version="2.0.0"` experience capture for both `PAPER` and `SHADOW` trades, added scheduled/manual `JobType.RL_TRAINING` inside `rl-worker`, persisted PyTorch checkpoints in `rl_model_artifacts` DB blobs with SHA-256 verification, and added authenticated `/api/rl/*` promotion/rollback endpoints (never auto-promoted).
- **Interactive UI Views (`web/js/views_paper.js`):** Added **Live Opportunities** (`#/live-opportunities`), **Paper Trading Command Center** (`#/paper-trading` with KPI cards, 10 database-backed Canvas charts, open positions, and filterable trade history), and **RL Governance Controls** inside Agents.
- **Telegram Position Tracking (`core/telegram_monitor.py`, `/webhooks/telegram`):** Added allowlist security (`TELEGRAM_ALLOWED_CHAT_IDS`), concise finalized signal alerts, strict commands (`BOUGHT SYMBOL PRICE`, `SOLD SYMBOL PRICE`, `STATUS`, `MY POSITIONS`, `CLOSE SYMBOL`, `HELP`) isolated in `user_positions`, and hysteresis/cooldown risk monitoring.
- **Extended Market Calendar (`core/market_calendar_data.json`):** Extended holiday coverage cleanly through `2027–2028` alongside non-destructive live NSE holiday sync (`sync_live_holidays`).

**Roadmap principle:** DHANVIX will remain a decision-support and paper-trading platform by default. Live order execution, if ever considered, requires a separately reviewed broker integration, explicit authorization, comprehensive testing and applicable regulatory/compliance review.


**Built by CMS105 — DHANVIX BY CMS.**
