# DHANVIX

**AI & Reinforcement Learning Decision-Support Platform for Indian Cash Equities (NSE / BSE)**

> Honest status, December 2026: the rule-based analysis, paper trading and
> validation systems are implemented and tested. The AI/RL layer is
> **experimental and shadow-only** — it is learning from paper trades and
> has not yet earned influence over the main picks. Trading is manual.
> DHANVIX is not SEBI-registered and makes no return guarantees.

[![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](#requirements)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?logo=fastapi&logoColor=white)](#api-endpoints)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)](#cloud-architecture)
[![PyTorch](https://img.shields.io/badge/PyTorch-DoubleDQN_Shadow-EE4C2C?logo=pytorch&logoColor=white)](#reinforcement-learning--empirical-calibration)
[![Trading Mode](https://img.shields.io/badge/Mode-DECISION__SUPPORT_%7C_NO__LIVE__ORDERS-F59E0B)](#regulatory-safety-and-use-disclaimer)

**DHANVIX** is a modular market-intelligence, charting, multi-agent signal validation, paper-trading, and reinforcement-learning research platform built specifically for **Indian cash equities (NSE & BSE)**. It combines deterministic technical/SMC analysis with continuous paper-trade experience capture, Double DQN policy training, automated daily intelligence PDF reporting, read-only Groww portfolio synchronization, and direction-aware Telegram monitoring inside a responsive web workspace.

> **Trading Safety Default:** DHANVIX runs strictly in `TRADING_MODE=DECISION_SUPPORT` with `ALLOW_LIVE_ORDERS=false` and `AUTO_EXECUTE=false`. Live broker order placement is disabled by design, and neither rule updates nor RL checkpoints are ever auto-promoted to real-capital execution.

---

## Live Deployments & Documentation

- **Primary AWS EC2 Stack:** private deployment (URL not published; serve behind HTTPS + domain)
- **Render Blueprint:** [`render.yaml`](./render.yaml)
- **Additional Docs:** [`DEPLOYMENT_AWS.md`](./DEPLOYMENT_AWS.md) · [`CHANGELOG.md`](./CHANGELOG.md)

---

## Interface Preview

Screenshots captured 20 December 2026 from the local build, market
closed (Sunday). Values shown are the last session's / paper-trading
simulation state, not live market data.

| Home / Top Picks | AI Model (Shadow) |
|---|---|
| ![Home top picks, market closed](./docs/screenshots/home-top-picks.png) | ![AI Model shadow tab](./docs/screenshots/ai-model.png) |

| All-NSE Scanner | Paper Trading Analytics |
|---|---|
| ![All-NSE scanner](./docs/screenshots/scanner.png) | ![Paper Trading Command Center](./docs/screenshots/paper-trading.png) |

| Settings / Health | Technical & SMC Pro Chart |
|---|---|
| ![Settings and health](./docs/screenshots/health.png) | ![Technical and SMC Pro Chart](./docs/screenshots/pro-chart.png) |

| RL Runtime & Training Governance |
|---|
| ![RL Runtime and Training Governance](./docs/screenshots/rl-governance.png) |

---

## Status: implemented / tested / deployed / experimental

| Area | Status |
|---|---|
| Multi-agent analysis (11 agents), scanner, charts, planner | Implemented, tested |
| Top Picks with frozen entry/SL/target (WAIT picks included) | Implemented, tested (profit-days geometry restored 21 Dec 2026) |
| Paper trading + shadow validation, charges modelled | Implemented, tested; simulation only |
| Daily-learning AI model, points, accuracy ledger, AI Model tab | Implemented, tested, **shadow/experimental** |
| Double DQN reinforcement learning | Implemented, **shadow-only, previously rejected by its own gates** |
| Groww integration | Read-only sync implemented; live data API planned |
| Live order execution | **Disabled by design** (`ALLOW_LIVE_ORDERS=false`, `AUTO_EXECUTE=false`) |
| AWS deployment | Running (private URL); rectification branch deployment in progress |

## December 2026 rectification

A live audit found the Top Picks geometry had regressed on 15 Dec 2026
(entry re-anchoring to live price, ~0.5% stops inside noise, forced
1:3 risk-reward). Fixes, each with regression tests:

- Entry/SL/target **freeze** at first display; quote refresh updates
  only last price and distance.
- WAIT picks show entry/SL/target levels again, as they did before
  15 Dec (owner decision 21 Dec 2026, reverting to the profit-days
  behaviour). WAIT still means the validation gates did not confirm
  the setup, and the card shows the gate-by-gate "Why WAIT" reasons.
  Levels on a WAIT pick are therefore **not** a validated signal.
- ATR-based stops, original ~2.15R target, minimum R:R back to 1:2
  everywhere (planner, assistant, UI gates included).
- False-live displays removed: no LIVE badge while market closed,
  missing values show "—", no invented defaults.
- Daily P&L / daily-loss-lock status bug fixed; AI Assistant abort,
  backtest isolation, chart navigation and journal zero-level fixes.

---

## Core Capabilities

### 1. Multi-Agent Cash-Equity Analysis & Stock Discovery
- **Specialist Agents (`agents/`):**
  - `news_agent.py` — NSE/BSE filings, RSS corporate announcements, deduplication, and sentiment tagging.
  - `planner_agent.py` — Ranked next-day watchlists, opening-gap validation, relative volume, and benchmark alignment (`^NSEI` / `^BSESN`).
  - `technical_agent.py` — EMA 9/20/21/50/200, VWAP, RSI, MACD, Supertrend, ATR, Bollinger Bands, Volume Profile, CPR/pivots.
  - `pattern_agent.py` — Candlestick & classical chart structure (ORB, engulfing, hammer/shooting star, morning/evening star, flags, M/W reversals, H&S).
  - `smc_agent.py` — Smart Money Concepts (BOS, CHoCH, order blocks, fair-value gaps, liquidity sweeps, premium/discount zones).
  - `ma_phase_agent.py` — Multi-timeframe **EMA 20 / EMA 200 Crossover** engine (`5m`, `15m`, `1h`, `1d`) with volume/RSI/VWAP confirmation and idempotent alert deduplication.
  - `risk_agent.py` — Hard gatekeeper enforcing India statutory intraday charges/slippage checks, 1% trade risk, daily loss lock, trade caps, and valid `Entry / SL / T1 / T2` geometry for both `LONG` and `SHORT`.
  - `confluence_agent.py`, `aiml_agent.py`, `backtest_agent.py`, and `assistant_agent.py` — Multi-agent consensus, symmetric `LONG`/`SHORT` Top 3 setup validation, and natural-language Q&A.
- **Data Quality Guard (`core/market_data.py`):** Every OHLCV request is classified as `FRESH`, `DELAYED`, `STALE`, `MISSING`, or `INVALID` with IST session awareness (`core/market_calendar.py` covering through 2027–2028) and mixed-timeframe protection.

### 2. Interactive Charts, 12-Setup Research Catalogue & Paper Trading
- **Modular Hash-Routed Workspace (`web/js/router.js`):** Dedicated views for Home / Top Picks, Live Opportunities (`#/live-opportunities`), Signals, Pro Chart, SMC Chart, Technical Analysis, Planner, All-NSE Scanner, Heatmap, Risk Desk, News, AI Assistant, **EMA 20/200 Crossovers** (`#/ema-crossovers`), **AI Daily Reports** (`#/ai-daily-reports`), **Paper Trading Command Center** (`#/paper-trading`), Backtest / Scoreboard (`#/backtest`), Journal, Agents Pipeline & RL Governance (`#/agents`), Audit Logs, Alerts, **Broker Integration** (`#/broker-integration`), Settings, and About.
- **12-Setup Strategy Research Catalogue (`core/strategy_catalogue.py`, `core/strategy_catalogue_rules.py`):** Structured hypothesis catalogue (`STRAT_01_RS_NIFTY` through `STRAT_12_ORDERBOOK_TAPE`), keeping unavailable-data setups (Market Profile / L2 Tape) strictly marked `Data Unavailable`.
- **Unified Paper Trading Ledger (`core/paper_trading.py`, `core/signal_pipeline.py`):** DB-level partial unique active position protection, NSE/BSE brokerage & slippage deduction, `VARIANT_C_ATR_TRAIL` +1R breakeven activation, 10 analytical Canvas charts, and full strategy/symbol performance attribution.

### 3. Daily-Learning AI Model (Shadow)

Every paper/shadow trade becomes an **experience**: all 11 agents'
scores at decision time, the action (long/short/wait), frozen
entry/SL/target, and the outcome net of charges. Profit earns
**points** (+100 per +1R, capped ±350), loss loses points. After
market close the model retrains daily; agents whose view preceded
profit gain weight, agents linked to losses lose weight. Its own
**AI Top 3** appears in the separate **AI Model (Shadow)** tab
(`#/ai-model`) with a day-by-day accuracy ledger (accuracy,
expectancy in R, points, calibration error). It stays shadow-only —
no influence on main Top Picks, never live orders — until promotion
gates pass (≥100 resolved, expectancy > 0 after charges, calibrated).
Plain-language explanation: [`docs/AI_MODEL_LEARNING.md`](./docs/AI_MODEL_LEARNING.md).

### 4. Reinforcement Learning & Empirical Calibration
- **Isolated PyTorch CPU Worker (`rl_worker.py`, `Dockerfile.rl-worker`):** Runs Masked Double DQN off-line training inside its own container so the web API stays lightweight.
- **Canonical 26-D State Space (`core/rl/observation.py`, `core/rl/experience_adapter.py`):** Captures finalized `PAPER` and `SHADOW` outcomes (`status="FINALIZED"` only — open positions never enter replay) under `schema_version="2.0.0"` with cost- and MAE-aware reward calculation (`core/rl/reward.py`).
- **Strict Promotion Gates (`core/rl/trainer.py`, `core/rl/artifacts.py`):** Chronological 70% Train / 15% Validation / 15% Test splits, SHA-256 verified binary checkpoints persisted in PostgreSQL (`rl_model_artifacts`), baseline comparisons (`NoTradeBaselinePolicy`, `RuleStrategyBaselinePolicy` at 2x friction), `100`-trade OOS sample gate, and explicit human approval required via `/api/rl/promote` (`auto_promotion=false`).
- **Empirical Calibration & Pattern Research (`core/adaptive_calibration.py`, `core/rl/pattern_research.py`):** Beta-Binomial win-rate smoothing, bounded symbol affinity adjustments, and chronological OOS pattern evaluation.

### 5. Automated Daily AI & RL Intelligence PDFs
- **Scheduled Daily Generator (`core/daily_report.py`, `scheduler.py`):** Runs daily at **17:00 IST** (and on demand via `#/ai-daily-reports`) to generate persistent multi-page PDF reports covering daily Paper Trading P&L, RL Training status/steps (never conflating paper profits with RL rewards), regime observations, tracked `ai_learnings` implementation status, OOS model comparisons, Top 3 picks, dead-letter issues, and tomorrow's research plan.

### 6. Read-Only Groww Broker Integration
- **Official Groww SDK Adapter (`adapters/groww_adapter.py`, `#/broker-integration`):** Connects personal Groww API Key & Secret in strictly **READ-ONLY** mode (`ALLOW_LIVE_ORDERS=false`), encrypts credentials at rest using server-side Fernet encryption (`DHANVIX_CREDENTIAL_KEY`), masks secrets in all UI/API responses, logs connection/sync audits (`broker_audit_logs`), and synchronizes account funds, holdings, and positions completely separately from paper/shadow positions.

### 7. Direction-Aware Telegram Bot & Web Auth
- **Telegram Monitoring (`core/telegram_monitor.py`, `/webhooks/telegram`):**
  - Allowlisted chat enforcement (`TELEGRAM_ALLOWED_CHAT_IDS`) and structured bullet-point alerts for Top 3 Picks, 09:15 Best Pick, EMA 20/200 Crossovers, and SL/Target alerts.
  - Natural-language `LONG`, `SHORT`, and `EXIT` intent classification (`"I bought RELIANCE"`, `"I shorted ADANIPOWER"`, `"Close my short position"`) stored in `user_positions` with direction-correct P&L and SL/Target tracking (plus clarification prompts on ambiguous `"I sold..."` messages).
- **Web Authentication (`web_server.py`, `web/app.js`):** Sign Up and Sign In tabs on the opening gate. Multiple email/password accounts are supported (duplicate email is rejected); each account has its own 4-digit PIN quick-unlock on trusted devices, and optional `X-API-Key` (`DHANVIX_API_TOKEN`) protection covers mutating endpoints. **Accounts are not data-isolated yet:** cockpit data (scanner, paper trading, journal, settings) is shared between accounts, so anyone who can sign up can see the shared cockpit. Keep sign-up private (HTTPS + restricted access) until per-user isolation is built.

---

## Cloud Architecture

```text
                       ┌───────────────────────────────────────────┐
                       │   Web Dashboard / Telegram Webhook        │
                       │   PIN Auth · REST API · Real-Time SSE     │
                       └─────────────────────┬─────────────────────┘
                                             │ HTTP / REST / SSE
                                             ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│  dhanvix-api (web_server.py · FastAPI · 448 MB limit)                            │
│  Orchestrator, Signal Views, Groww Read-Only Sync, Daily PDFs, Auth, /healthz   │
└───────────────────────────────┬───────────────────────────────┬──────────────────┘
                                │                               │
                                ▼                               ▼
┌─────────────────────────────────────────┐   ┌────────────────────────────────────┐
│  dhanvix-postgres (PostgreSQL 16)       │   │  dhanvix-scheduler (scheduler.py)  │
│  rl_experiences, rl_models, artifacts   │◄──┤  Market Scan, Position Monitor,    │
│  paper_positions, shadow_*, ai_learnings│   │  Post-Market Eval, 17:00 PDF,      │
│  ema_crossover_events, daily_ai_reports │   │  15:40+ RL Training & Recovery     │
└────────────────────┬────────────────────┘   └────────────────────────────────────┘
                     │
       ┌─────────────┴──────────────────────┐
       ▼                                    ▼
┌──────────────────────────────────┐  ┌────────────────────────────────────────────┐
│ dhanvix-worker (worker.py)       │  │ dhanvix-rl-worker (rl_worker.py · PyTorch) │
│ MARKET_SCAN, NEWS_REFRESH,       │  │ Isolated Queue Consumer: RL_INFERENCE &    │
│ POSITION_MONITOR, EMA Crossovers │  │ RL_TRAINING (DoubleDQN · Shadow Only)      │
└──────────────────────────────────┘  └────────────────────────────────────────────┘
```

### Repository Structure

```text
.
├── web_server.py                 # FastAPI web host, auth middleware, REST endpoints & SSE stream
├── worker.py                     # Background job runner (scans, news, monitor, EMA crossovers, PDFs)
├── scheduler.py                  # IST exchange-calendar scheduler & crash recovery
├── rl_worker.py                  # Dedicated PyTorch CPU worker for RL_INFERENCE & RL_TRAINING
├── config.py                     # Centralized runtime & risk settings
├── adapters/
│   ├── base.py                   # Adapter contracts
│   ├── yfinance_adapter.py       # Public NSE/BSE OHLCV, quotes & global cue fetcher
│   ├── groww_adapter.py          # Official Groww SDK read-only integration
│   ├── rss_news_adapter.py       # Financial RSS & corporate news ingestion
│   ├── public_scraper_adapter.py # Exchange announcements & holiday calendar sync
│   └── alert_adapter.py          # Telegram / ntfy / optional WhatsApp Cloud dispatch
├── agents/                       # Specialist analysis, EMA crossover, risk gatekeeper & assistant agents
├── core/
│   ├── ai_learning.py            # Daily-learning shadow AI: experiences, points, accuracy ledger
│   ├── storage.py                # Unified SQLite / PostgreSQL persistence & migrations
│   ├── db_compat.py              # PostgreSQL/SQLite query compatibility layer
│   ├── paper_trading.py          # Simulated order ledger, charges, stops & resolution
│   ├── shadow_validation.py      # Shadow signal tracking & live validation cycles
│   ├── adaptive_calibration.py   # Empirical Bayesian win-rate & symbol affinity calibration
│   ├── daily_report.py           # Daily AI & RL Intelligence collector & fpdf2 PDF builder
│   ├── telegram_monitor.py       # Natural-language LONG/SHORT position parser & tracker
│   ├── market_data.py            # OHLCV validation & freshness classification
│   ├── market_calendar.py        # Exchange calendar through 2027–2028 (Asia/Kolkata)
│   ├── jobs.py                   # Idempotent job queue & dead-letter handling
│   └── rl/                       # DoubleDQN, 26-D observations, rewards, pattern research, artifacts
├── engine/                       # Orchestrator & execution lifecycle managers
├── web/                          # Responsive web UI (`index.html`, `app.js`, `js/*`)
├── tests/                        # Unit, integration, RL, broker, PDF, auth & regression suites
├── docker-compose.yml            # Multi-service production compose (with `--profile local-pg`)
├── docker-compose.staging.yml    # 5-service staging stack with acceptance verification
└── scripts/acceptance_test.py    # Live PostgreSQL staging acceptance suite
```

---

## API Endpoints Overview

| Group | Endpoints | Purpose |
|---|---|---|
| **Auth & Health** | `/healthz`, `/api/system-health`, `/api/market-status`, `/api/auth/{status,register,login-pin,login-password,logout}` | Service heartbeats, exchange session clock, email+PIN authentication |
| **Market & Agents** | `/api/state`, `/api/stream`, `/api/analyze/{symbol}`, `/api/scanner`, `/api/stock`, `/api/trending`, `/api/agents` | Real-time SSE dashboard state, multi-agent stock analysis, NSE/BSE scanner |
| **Planner & Risk** | `/api/planner/run`, `/api/planner/verify-gaps`, `/api/backtest/run`, `/api/risk/evaluate`, `/api/capital` | Pre/post-market planning, strategy evaluation, capital & risk sizing |
| **Paper & Shadow** | `/api/opportunities`, `/api/paper/{performance,positions,trades,reset}`, `/api/validation/{state,run-cycle}` | Ranked setups, paper account analytics, non-executing validation cycles |
| **RL Governance** | `/api/rl/models`, `/api/rl/training-history`, `/api/rl/{train,evaluate,promote,rollback}` | Experience quality, candidate models, OOS metrics, manual gate controls |
| **EMA Crossovers** | `/api/ema-crossovers`, `/api/ema-crossovers/scan` | Multi-timeframe confirmed EMA 20/200 crossover events & manual scans |
| **AI Daily Reports** | `/api/daily-reports`, `/api/daily-reports/generate`, `/api/daily-reports/{report_date}/pdf`, `/api/ai-learnings` | Report history, on-demand generation, persistent PDF streaming, learnings tracker |
| **Groww Broker** | `/api/broker/groww/{status,connect,test,sync,disconnect}` | Read-only Groww authentication, encrypted storage, funds/holdings/positions sync |
| **Alerts & Assistant** | `/api/alerts/{send,pulse-now,telegram-auto}`, `/api/assistant/{daily-picks,send-best-pick-telegram,push-daily,chat}`, `/webhooks/telegram` | Telegram / ntfy delivery, 09:15 Best Pick push, interactive trade NLP bot |

---

## Local Development Setup

### Requirements
- **Python 3.11.x** (production containers & `render.yaml` target Python 3.11)
- **Git**
- **SQLite** (zero-config local default) or **PostgreSQL 16** (recommended for split multi-worker deployments)

### Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/CMS105/ALGO_TRADING.git
cd ALGO_TRADING
```

**Windows PowerShell:**
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
python -u web_server.py
```

**macOS / Linux:**
```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
python -u web_server.py
```

Open `http://127.0.0.1:8765/` in your browser (override port with `PORT`).

To run the split workers locally against a shared `DATABASE_URL`:
```bash
python -u worker.py
python -u scheduler.py
python -u rl_worker.py   # Optional CPU PyTorch RL worker
```

---

## Deployment

### Docker Compose (AWS EC2 / Linux VM)
Recommended minimum host: **2 GB RAM + 2 GB swapfile** (see [`DEPLOYMENT_AWS.md`](./DEPLOYMENT_AWS.md)).

```bash
# Start all 5 containers with bundled persistent PostgreSQL
docker compose --profile local-pg up -d --build
docker compose --profile local-pg ps
docker compose --profile local-pg logs -f api
```

For staging validation with `docker-compose.staging.yml`:
```bash
docker compose -f docker-compose.staging.yml up -d --build
DATABASE_URL=postgresql://dhanvix:dhanvix_staging_pass@127.0.0.1:5432/dhanvix_staging \
  python scripts/acceptance_test.py
```

### Essential Environment Variables
Configure `.env` using [`.env.example`](./.env.example) (never commit `.env` or secrets):

| Variable | Description |
|---|---|
| `TRADING_MODE` / `ALLOW_LIVE_ORDERS` | Keep `DECISION_SUPPORT` and `false` to ensure zero live broker orders |
| `DATABASE_URL` / `DB_PATH` | PostgreSQL DSN for production/cloud workers or local SQLite path |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Credentials for Docker `--profile local-pg` |
| `DHANVIX_API_TOKEN` / `DHANVIX_CREDENTIAL_KEY` | Protects mutating API endpoints and encrypts Groww credentials at rest |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `TELEGRAM_ALLOWED_CHAT_IDS` | Telegram Bot API alerts and allowlisted interactive trade commands |
| `NTFY_TOPIC` | Optional zero-cost push alerts via ntfy.sh |
| `GEMINI_API_KEY` | Optional AI Assistant LLM integration |
| `RL_INFERENCE_REMOTE`, `RL_ARTIFACT_DIR`, `RL_MIN_EXPERIENCES_FOR_TRAIN` | Remote `rl-worker` RPC routing, checkpoint path, and training gate |

---

## Testing

Run the full test suite or targeted regression suites from the repository root:

```bash
python -m pytest -v
```

Key test modules in `tests/` cover:
- RL DoubleDQN pipeline, experience adaptation & cloud routing (`test_rl_engine.py`, `test_rl_cloud_pipeline.py`, `test_always_on_cloud_rl.py`)
- Automated Daily PDF reports, EMA 20/200 crossovers & Groww integration (`test_daily_reports.py`, `test_dhanvix_upgrades.py`)
- Telegram LONG/SHORT NLP & position monitoring (`test_telegram_monitoring.py`, `test_cloud_notifications.py`)
- Auth PIN security, market calendar, data quality & PostgreSQL concurrency (`test_auth_pin.py`, `test_market_calendar.py`, `test_market_data_reliability.py`, `test_postgres_concurrency_and_api.py`)

---

## Roadmap

1. **Now:** profit-days Top Picks geometry, frozen-level accuracy ledger,
   daily-learning AI in shadow, paper-trading evidence building.
2. **Next:** relative-strength ranking, market-regime filter
   (index/breadth/VIX), strategy validation gates (≥30 frozen
   signals, expectancy > 0 after charges) before any strategy
   influences picks.
3. **Later:** Groww Pro live data (quotes, depth, circuit limits,
   1-minute candles), gradient-boosting model on archived data with
   triple-barrier labels, HTTPS + domain for the deployment.
4. **Not planned:** automated live execution. Trading stays manual.

## Data Accuracy, Limitations & Research Integrity

- **Market Data Scope:** Free/public feeds (`yfinance` + public NSE/BSE sources) are suitable for research and prototyping but can experience latency, rate limits, missing bars, or corporate-action discrepancies. DHANVIX labels delayed/stale feeds explicitly and suppresses signals on invalid data. Read-only Groww sync uses the user's own Groww API permissions and does not simulate paid tick feeds.
- **Statistical Discipline:** Strategies in `core/strategy_catalogue.py` are hypotheses, not proven edge. Backtests apply NSE statutory cost & slippage modeling (`5.0 bps/side` default) and strict chronological splits without look-ahead leakage; candidate RL models require out-of-sample evaluation (`>= 100` OOS test trades) plus manual human approval before advisory promotion.
- **Selected Research Background:**
  - Lo, Mamaysky & Wang (2000), *"Foundations of Technical Analysis: Computational Algorithms, Statistical Inference, and Empirical Implementation,"* *The Journal of Finance*.
  - Brock, Lakonishok & LeBaron (1992), *"Simple Technical Trading Rules and the Stochastic Properties of Stock Returns,"* *The Journal of Finance*.
  - NSE Data & Analytics, *Historical Data Dissemination — Capital Market Segment* (`Data_details_CM_1.pdf`).

---

## Regulatory, Safety and Use Disclaimer

DHANVIX is built strictly for **education, quantitative market research, and decision support**. It is **not** a SEBI-registered investment advisor, portfolio manager, broker, or exchange, and makes no guarantee of accuracy, win rate, or financial return. Before deploying any live execution or distributing signals externally, independently verify compliance with applicable **SEBI, NSE, BSE, and broker algorithmic trading regulations** (including static-IP rules, API audit trails, order-to-trade controls, and broker approvals).

---

**Built by CMS105 — [DHANVIX Repository](https://github.com/CMS105/ALGO_TRADING)**
