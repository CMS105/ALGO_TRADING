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

**Roadmap principle:** DHANVIX will remain a decision-support and paper-trading platform by default. Live order execution, if ever considered, requires a separately reviewed broker integration, explicit authorization, comprehensive testing and applicable regulatory/compliance review.


**Built by CMS105 — DHANVIX BY CMS.**
