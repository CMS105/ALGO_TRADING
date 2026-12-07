# DHANVIX BY CMS — Master Task Tracker & Recovery Audit

**Repository:** `c:\Users\dell\OneDrive\Desktop\YT STREAMING\nse-quant-ladder`
**GitHub Remote:** `https://github.com/CMS105/Intraday-Trading-indian-market-AI-automated-bot` (redirect notice to `https://github.com/CMS105/ALGO_TRADING.git`)
**Live Deployment Audited:** `https://nse-quant-3d-cockpit.onrender.com/`
**Audited Git Base:** `main` at `fa504d0` (with local verified P2 changes uncommitted, awaiting review/approval before push)
**Last Updated (IST):** `2026-12-07 08:10 IST`

> **Status Legend:** `COMPLETED` | `IN PROGRESS` | `BLOCKED` | `NOT STARTED` | `NEEDS VERIFICATION`

---

## 1. Recovered Previous Antigravity Tasks

| Task / Workstream | Origin & Evidence | Current Status | Notes & Verified Reality |
|---|---|---|---|
| **Pre-Work 01: Gen-Z Stitch Bento UI/UX & 3D Studio** | Commits `5ff6b21..10bfb07`, `DESIGN.md`, `CHANGELOG.md`, `3d_neural_shell_concepts.md`, Stitch project `6826380464105731394`, subagent `da5dd2be-6ed1-4be5-b10a-6be9cbf467aa` | **NEEDS VERIFICATION** | Core 19-route Bento UI shipped, but subagent `Gen-Z Stitch Live UI Verifier` hit `429 RESOURCE_EXHAUSTED` during Dark/Light/Pro Chart/Signals/Planner/`360x800` live UI verification. `.stitch.json` is empty `{}`, `/preview.html` is unlinked from main nav, and ambient glassy/3D background animations were omitted in favor of flat `--shadow-card: none`. |
| **Task 01: Market Calendar & Fail-Closed Status** | `core/market_calendar.py`, `core/market_calendar_data.json`, `/api/market-status`, `tests/test_market_calendar.py` | **COMPLETED** | Fixed weekend/holiday bug (verified live on Render returning `NSE CLOSED` / `2026-12-07`). Covers `2025` & `2026` circulars (will need 2027 holiday update before Jan 2027). |
| **Work 02: Backtesting Engine Accuracy & Reliability** | `core/backtesting.py`, `agents/backtest_agent.py`, `tests/test_backtest_engine.py`, `a1f3981` | **IN PROGRESS** | Engine accuracy/slippage/costs complete and stale local `"Hybrid 1h+5m"` rows now auto-purged (`strategy_stats` = 0 locally). Live Render `scoreboard` is still `[]`, and institutional quant metrics (`VaR`, `Expected Shortfall`, `Sharpe/Sortino`) await P5. |
| **Work 03: Market Data Reliability & NSE/BSE Coverage** | `adapters/yfinance_adapter.py`, `core/market_data.py`, `core/instruments.py`, `core/nse_universe.py`, `88e5332`, `fa504d0`, `tests/test_market_data_reliability.py` | **IN PROGRESS** | Strict `np.isfinite` & OHLC validation, fail-closed `15m`/`1d` checks, Yahoo HTTP chart fallback, and 401 screener cooldown are built & tested. Yet live Render shows `screener_status: "HTTP_401_COOLDOWN"`, `by_exchange: {"NSE": 132, "BSE": 0}` (`bse_equity_list.csv` is gitignored and not bundled), and delayed/unofficial Yahoo data only (next priority: **P3**). |
| **Work 04: Initial Trading Strategy Engine** | `core/strategy_engine.py`, `tests/test_strategy_engine.py` | **COMPLETED** | Deterministic `VWAP_EMA_PULLBACK`, `ORB_MOMENTUM`, `SUPERTREND_VOLUME` rules with `LONG`/`SHORT`/`NO_TRADE`, MIS intraday constraint notes, and strict `RiskAgent` approval gate. |
| **Work 05 (RL) + Work 06: 12-Setup Research Catalogue & RL Engine** | `core/strategy_catalogue.py`, `core/strategy_catalogue_rules.py`, `core/rl/*`, `rl_worker.py`, `Dockerfile.rl-worker`, `render.rl-worker.yaml`, `56a2fb6`, `ac6d481`, `a19c6d0` | **IN PROGRESS** | Code, gym-like env, observation/reward schema v2, Double-DQN trainer, optional PyTorch worker routing, and 10/12 catalogue rules exist. In reality: `0` trained models (`rl_models: 0`), `rl_worker` is `NOT_DEPLOYED`, Render reports `model_status: "NOT_TRAINED"`, `STRAT_09`/`STRAT_12` remain `DATA_UNAVAILABLE`, and no `/api/rl/*` management routes exist. |
| **Work 05 (Cloud): 24×7 Infrastructure & Multi-Channel Alerts** | `worker.py`, `scheduler.py`, `core/jobs.py`, `core/db_compat.py`, `adapters/alert_adapter.py`, `docker-compose.yml`, `render.yaml`, `tests/test_cloud_notifications.py` | **IN PROGRESS** | P2 resolved `ntfy_topic` leak, added URL normalization, `RATE_LIMITED` mapping, optional `DHANVIX_API_TOKEN` auth guard, DB retention pruning, and `rl_worker` in `/healthz`. Cloud still awaits persistent Postgres (`DATABASE_URL`) and live worker/scheduler hosts (`P7`). |
| **Work 07: Live Shadow & Paper Validation Engine** | `core/shadow_validation.py`, `core/paper_trading.py`, `web_server.py` (`/api/validation/*`, `/api/paper/reset`), `web/js/views_system.js` (`#/journal`), `tests/test_work07_shadow_paper.py` | **NEEDS VERIFICATION** | Isolated paper-account & immutable shadow signal recording engine + UI view implemented & unit-tested. Live & local DBs still have `shadow_signals: 0`, `paper_positions: 0`. |

---

## 2. Completed Tasks (Verified in Code + Current Tests)

- **COMPLETED** — **P0 & P1**: Recovered Antigravity history, verified commit `fa504d0` integrity, probed live Render deployment, created tracker.
- **COMPLETED** — **P2: Fix Existing Bugs & Incomplete Implementations** (local workspace verified, pending commit/push approval):
  - `agents/technical_agent.py` now exports `sma50` (with strict `>=50` bar guard) and full `macd`, `macd_signal`, `macd_hist` series arrays alongside `ema50`.
  - `web/charts.js` & `web/js/views_trade.js` plot `EMA 50`, `SMA 50`, `T2` target line, synchronized lower `MACD(12,26,9)` histogram/curve pane, indicator dock values, and Technical panel `EMA 9/21/50` + `MACD` readouts.
  - `adapters/alert_adapter.py` redacts plaintext `ntfy_topic` from `channel_status()` & logs (exposing masked `ntfy_topic_masked` + sanitized `ntfy_last_note` on errors), normalizes accidental URL prefixes in `NTFY_TOPIC`, and separates `RATE_LIMITED` / `COOLDOWN` from `FAILED`.
  - `web_server.py` & `config.py` clean duplicate `AlertConfig` attributes, add optional timing-safe `DHANVIX_API_TOKEN` auth middleware on state-mutating `/api/*` POST routes (documented in `.env.example`), and expose `rl_worker` health in `build_system_health()` & `/healthz`.
  - `core/storage.py` & `core/jobs.py` add automatic purge of legacy `"Hybrid 1h+5m"` `strategy_stats` rows (local DB verified `0` rows remaining), add cross-SQLite/PostgreSQL `prune_operational_history()` hooked into `RL_RESEARCH_MAINTENANCE`, and annotate deprecated legacy `engine/paper_trader.py`.
  - `tests/conftest.py` & `tests/test_suite.py` isolate pytest runs onto an ephemeral temporary database (`0` workspace DB mutations verified across full `133`-test run).
- **COMPLETED** — Centralized Asia/Kolkata NSE & BSE exchange calendar (`core/market_calendar.py`, `core/market_calendar_data.json` for 2025–2026) with fail-closed `UNKNOWN` handling and live `/api/market-status` accuracy (`NSE CLOSED` confirmed live on Render).
- **COMPLETED** — Strict OHLCV frame quality & anti-timeframe-mixing validation (`core/market_data.py`, `adapters/yfinance_adapter.py`, `fa504d0`).
- **COMPLETED** — Core cash-equity Risk Gatekeeper (`agents/risk_agent.py`), initial core strategies (`core/strategy_engine.py`), and PyTorch worker separation (`56a2fb6`, `ac6d481`).

---

## 3. Partially Completed Tasks

- **IN PROGRESS** — **Market Data & Dual Exchange Coverage (P3)**: NSE `EQUITY_L.csv` works locally, but live Render scans `NSE: 132, BSE: 0` (`screener_status: "HTTP_401_COOLDOWN"`), `bse_equity_list.csv` is excluded via `.gitignore`, `nseindia.com` announcements throttle periodically, and `yfinance` remains an unofficial delayed feed (`auto_adjust=False`).
- **IN PROGRESS** — **Interactive Charting Evaluation & Overlays (P4)**: Canvas `drawProInteractiveChart` now supports candlesticks, Volume, VWAP, EMA 9/21/50, SMA 20/50/200, BB + Supertrend, Fib 0.618, SMC, Patterns, ORB/PDH/PDL, Entry/SL/T1/T2, Volume Profile, RSI(14), and MACD(12,26,9); TradingView Lightweight Charts evaluation, dedicated Support/Resistance zone overlays, and live browser visual inspection remain for P4/P8.
- **IN PROGRESS** — **Reinforcement Learning Lifecycle (`core/rl/*`, `rl_worker.py`)**: Architecture, env, trainer, and worker split exist, but `0` models trained/validated (`rl_models: 0`), `rl_worker` is `NOT_DEPLOYED`, and `/api/rl/*` management routes await P6.
- **IN PROGRESS** — **Cloud 24×7 Architecture & Notification Delivery (P7)**: Worker/scheduler/Postgres compat + P2 security/health fixes exist locally, while live Render still runs un-updated pre-P2 code on ephemeral SQLite with `worker: NOT_STARTED`, `scheduler: NOT_STARTED`, `ntfy_status: "FAILED"`.

---

## 4. Interrupted Tasks

- **NEEDS VERIFICATION** — **Live Browser End-to-End Verification (`Gen-Z Stitch Live UI Verifier`)**: Terminated previously on `429 RESOURCE_EXHAUSTED` during Dark/Light/Pro Chart/Signals/Planner/`360x800` checks. Scheduled after P4/P8 chart & UI work.
- **NOT STARTED** — **Continuous Cloud Shadow & RL Data Collection**: Awaits P7 worker/scheduler deployment (`shadow_signals: 0`, `paper_positions: 0`).

---

## 5. Pending Tasks

- **NOT STARTED** — **P3: Market-Data Reliability & BSE Cloud Coverage**: Bundle cloud fallback BSE equity list in `core/` (or reliable source), allocate guaranteed BSE slots in `refresh_cash_scanner()`, verify `.BO` intraday behavior, check corporate-action handling notes (`auto_adjust`), and define optional authorized broker API interface.
- **NOT STARTED** — **P4: Complete Accurate Charting & Indicators**: Benchmark TradingView Lightweight Charts (Apache-2.0) vs upgraded `<canvas>`, add explicit Support & Resistance zones and responsive crosshair tooltip box cleanly.
- **NOT STARTED** — **P5: Institutional Quantitative & Statistical Engine + Strategy/ML Governance**: Build `core/quant_stats.py` (distributions/skew/kurtosis, variance/std, covariance/correlation matrix, linear regression/beta, hypothesis tests `t`/`p`-value, volatility estimators, Sharpe/Sortino/Calmar, `VaR`, `Expected Shortfall`), exchange-aware BSE vs NSE costs in `RiskAgent`, `aiml_agent` probability calibration, and offline RL candidate training/evaluation benchmark.
- **NOT STARTED** — **P6: Paper Trading & Live Monitoring Completion**: Expose safe `/api/rl/*` training/gate-inspection/manual-approval APIs and verify end-to-end shadow + paper cycles.
- **BLOCKED** — **P7: Reliable 24×7 Cloud Infrastructure**: Requires Neon/Postgres `DATABASE_URL`, Always-Free VM/worker host, and pushing P2+ cloud hardening fixes.
- **NOT STARTED** — **P8: Stitch Glassy UI + Ambient 3D Market Background + Full 19-Route Browser Audit**: Add tasteful glassmorphic surfaces & subtle GPU-safe 3D market background (`prefers-reduced-motion` compliant), link `/preview.html`, update `README.md` / `.stitch.json`, clean legacy `merge-ui` branch, and verify all 19 routes (`1280x800` & `360x800`).

---

## 6. Existing Bugs & Defects

1. **RESOLVED LOCALLY (P2; Pending Push/Deploy)** — Stale pre-Work-02 `"Hybrid 1h+5m"` `strategy_stats` rows purged (`0` in local DB); `ntfy_topic` redacted from `/healthz` & channel status; missing `EMA 50`, `SMA 50`, `MACD`, `T2` series & plots wired; duplicate `AlertConfig` fields cleaned; optional `DHANVIX_API_TOKEN` auth added on mutating POST endpoints; `rl_worker` added to `build_system_health()`; pytest DB mutations isolated via `tests/conftest.py`.
2. **CRITICAL / LIVE (Awaiting P7 + Deploy)** — **Live Render Backend Still Runs Pre-P2 Code with `sqlite` Ephemeral DB & Zero Workers**: Live `/healthz` reports `overall_status: "DEGRADED"`, `worker: NOT_STARTED`, `scheduler: NOT_STARTED`, `rl_worker: NOT_DEPLOYED`, `news_count: 0`, `ntfy_status: "FAILED"` (needs topic inspection/rotation & cloud deployment approval).
3. **HIGH / LIVE (Scheduled P3)** — **BSE Scan Blind Spot in Live Cloud (`by_exchange: {"NSE": 132, "BSE": 0}`)**: `data_store/bse_equity_list.csv` is `.gitignore`d and `bse_active[:40]` trails NSE batches in `refresh_cash_scanner()`.
4. **MEDIUM / QUANT (Scheduled P5)** — **Missing Institutional Quant Metrics & BSE Fee Branching**: `core/backtesting.py` & `risk_agent.py` lack `VaR`, `Expected Shortfall`, `Sharpe/Sortino`, covariance/correlation, regression, and hypothesis testing; `RiskAgent` uses NSE fee constants regardless of exchange.
5. **LOW / CALENDAR & DOCS (Scheduled P8 / Maintenance)** — `core/market_calendar_data.json` covers only `[2025, 2026]` (needs 2027 holiday circular before Jan 2027); `README.md` still highlights legacy options engine; `.stitch.json` is empty `{}`.

---

## 7. Current Architecture

- **Web/API Process (`web_server.py`)**: FastAPI + Uvicorn serving 31 REST/SSE/static routes + SPA frontend (`web/index.html`, 19 hash routes across `web/js/views_trade.js`, `views_plan.js`, `views_system.js`) + standalone `web/preview.html` 3D Studio, with optional `DHANVIX_API_TOKEN` write-route guard. PyTorch optional (`TORCH_AVAILABLE=False` supported).
- **8+2 Analytical Pipeline (`engine/orchestrator.py`)**: `NewsAgent`, `PlannerAgent`, `TechnicalAgent` (now exporting full `ema50`, `sma50`, `macd*` series), `PatternAgent`, `SMCAgent`, `RiskAgent` (absolute veto), `ConfluenceAgent`, `BacktestAgent` + `AssistantAdvisorAgent`, `AimlPredictorAgent`.
- **Strategy, Backtest & Validation (`core/`)**: `market_calendar.py`, `market_data.py`, `instruments.py` + `nse_universe.py`, `strategy_engine.py`, `strategy_catalogue.py` (12 setups + 3 core), `backtesting.py`, `shadow_validation.py`, `paper_trading.py`, `storage.py` (now with operational pruning & legacy stat cleanup), `db_compat.py`.
- **RL & Cloud Multi-Process Topology (`core/rl/`, `worker.py`, `scheduler.py`, `rl_worker.py`, `core/jobs.py`)**: Shared DB job queue (`RL_RESEARCH_MAINTENANCE` now prunes operational logs/candles/alerts alongside old jobs), heartbeats (`worker`, `scheduler`, `rl_worker`), Double-DQN offline trainer & shadow runner.

---

## 8. Current Deployment Status (`nse-quant-3d-cockpit.onrender.com` vs Local)

| Component | Local Workspace (Post-P2 Verified) | Live Render (`nse-quant-3d-cockpit.onrender.com` pre-P2) | Gap |
|---|---|---|---|
| **API Web Service** | P2 fixes verified locally; uncommitted | `HTTP 200`, `overall_status: "DEGRADED"`, pre-P2 code | P2 fixes not pushed/deployed yet; Render sleeps after 15m idle |
| **Database** | Local SQLite cleanly pruned `strategy_stats: 0`; pytest isolated | `backend: "sqlite"` (ephemeral container disk) | No persistent Neon/Postgres `DATABASE_URL` configured |
| **Worker, Scheduler, RL** | Code updated (`prune_operational_history`, `rl_worker` health) | `worker: NOT_STARTED`, `scheduler: NOT_STARTED`, `rl_worker: NOT_DEPLOYED` | No 24×7 background runtime active in cloud |
| **Notifications** | `ntfy_topic` redacted locally; auth middleware ready | `telegram: OPERATIONAL (2 recipients)`, `ntfy: FAILED`, `ntfy_topic` exposed | Live Render awaits P2 deploy & `NTFY_TOPIC` rotation/diagnosis |

---

## 9. Testing Status (Verified Post-P2 Edit `2026-12-07 08:09 IST`)

- **Full Pytest Suite**: `python -B -m pytest -q nse-quant-ladder\tests\` -> **`133 passed in 163.13s (0:02:43)`**, exit code `0` (`0` failed, `0` skipped across 12 test files including 4 new tests in `tests/test_p2_bugfixes.py`).
- **Workspace DB Isolation Check**: `data_store/nse_assistant.db` pre-test watermark `(alert_history max id=1074, agent_logs max id=41642, strategy_stats count=0)` remained **identical** post-pytest `(1074, 41642, 0)`.
- **Syntax & Git Hygiene**:
  - `node --check` on all 11 first-party JS modules -> **`11/11 passed (rc=0)`**.
  - `python -m compileall -q nse-quant-ladder` -> **`exit 0`**.
  - `git diff --check` -> **`exit 0`**.
- **Coverage Caveats**: Unit/API suites rely on synthetic/mocked market & HTTP fixtures; live browser rendering (`1280x800` Dark/Light & `360x800` mobile) and live cloud worker execution remain **`NEEDS VERIFICATION`**.

---

## 10. Next Implementation Priorities (`P0` -> `P8` Execution Order)

- **P0 (`COMPLETED`)** — Task recovery & master tracker established.
- **P1 (`COMPLETED`)** — Verified & preserved baseline `fa504d0`.
- **P2 (`COMPLETED` locally; awaiting git/deploy approval later)** — Fixed chart series/plot gaps (`EMA 50`, `SMA 50`, `MACD`, `T2`), `ntfy` privacy leak & status mapping, `rl_worker` health exposure, optional `DHANVIX_API_TOKEN` write auth, `config.py` duplicates, DB pruning & stale row cleanup, and pytest DB isolation (`133 passed`).
- **P3 (`NEXT UPCOMING TASK`) — Complete Market-Data Reliability**:
  1. Add resilient cloud BSE scrip fallback & balanced BSE/NSE rotating scan allocation in `engine/orchestrator.py` so cloud scans no longer return `BSE: 0`.
  2. Audit `.BO` intraday bar fidelity, corporate-action handling notes (`auto_adjust=False`), and define a clean optional Indian broker API adapter interface (gated strictly on user credentials).
- **P4 — Complete Accurate Charting & Indicator Calculations**: Evaluate TradingView Lightweight Charts vs upgraded `<canvas>`, add explicit Support/Resistance zones and crisp tooltip/error polish.
- **P5 — Quantitative & Statistical Engine + Strategy/ML Governance**: `core/quant_stats.py` (`VaR`, `CVaR`, `Sharpe`/`Sortino`, covariance/correlation, regression, hypothesis tests, distributions), BSE charges in `RiskAgent`, `aiml_agent` calibration, offline RL benchmark run.
- **P6 — Paper Trading & Live Monitoring**: Add `/api/rl/*` governance routes + live shadow/paper end-to-end validation verification.
- **P7 — Reliable Cloud & 24×7 Infrastructure (`BLOCKED` on user credentials/hosting)** — Neon Postgres + cloud workers.
- **P8 — UI/UX (`Glassy + Ambient 3D`) & Full 19-Route Live Browser Verification** — Stitch glassy surfaces, subtle GPU-safe 3D market background, `/preview.html` link, docs/branch cleanup, and Chromium audit.

---

## 11. External Dependencies

| Dependency | Current State | Impact / Cost |
|---|---|---|
| **Neon / Supabase PostgreSQL (`DATABASE_URL`)** | Not configured (`Render` uses ephemeral SQLite) | Required for persistent cloud storage shared across API, worker, scheduler, RL worker (₹0 Free tier available). |
| **Always-Free Cloud Worker Host (Oracle Cloud Always Free VM / VPS)** | Not provisioned (Render Free lacks background workers & sleeps after 15m) | Required for genuine 24×7 scheduled scans, news polling, shadow validation, and RL worker without laptop/paid Render (~$7–$25/mo on Render). |
| **Licensed NSE/BSE Market Data or Authorized Broker API** | Not configured (uses public `yfinance` / Yahoo chart JSON + NSE/BSE web JSON) | Current free feeds are delayed and rate-limited (`401` screener cooldown). Live L2 depth (`STRAT_12`) & TPO (`STRAT_09`) remain `DATA_UNAVAILABLE`. |
| **Secrets & Alert Channels (`.env` / Render Env)** | Local `.env` absent; Render has `TELEGRAM` operational, `ntfy` failing (`chirag_nse_alerts_2026` — recommend rotating after P2 deploy), `DHANVIX_API_TOKEN` unset on Render | Needed for cloud API auth, working private `ntfy` push, and Gemini AI responses. |
| **Holiday Calendar Circular Update (`2027`)** | Covered years `[2025, 2026]` | Must append official NSE/BSE 2027 circular dates before Jan 2027 so fail-closed calendar does not enter `UNKNOWN`. |

---

## 12. Tasks Requiring User Approval

- **APPROVAL REQUIRED** — **Git Commit/Push & Live Deployment (`git push`, Render / Neon / Oracle cutover)**: Must be reviewed carefully before pushing P2 changes or deploying.
- **APPROVAL REQUIRED** — **External Credentials & Hosting Tier Choice**: Provisioning Neon Postgres, Oracle Cloud VM (₹0) vs paid Render workers, rotating exposed `NTFY_TOPIC`, and setting `DHANVIX_API_TOKEN` in Render env.
- **APPROVAL REQUIRED** — **Promotion of Any Trained RL Policy (`ACTIVE` / `APPROVED`)**: Auto-promotion remains disabled; operator review required.
- **APPROVAL REQUIRED** — **Live Broker Execution & Real Money Trading**: Hard-disabled (`ALLOW_LIVE_ORDERS=false`, `AUTO_EXECUTE=False`) unless explicitly approved.
- **APPROVAL REQUIRED** — **Paid Market-Data Feed / Paid WhatsApp Tier**: Switching from `₹0` feeds or enabling paid WhatsApp utility templates (`WHATSAPP_PAID_MESSAGES_ALLOWED=false`, `₹0` cap).
