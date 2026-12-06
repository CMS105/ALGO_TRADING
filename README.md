# Intraday Trading — Indian Market AI Assistant Bot (`NSE-QUANT`)

A quantitative intraday trading cockpit and live WebGL 3D visualization suite tailored for Indian markets (**NIFTY**, **BANKNIFTY**, **SENSEX**, and **FINNIFTY**), featuring a **Pair Ladder Execution Engine**, **Bayesian Residual Decision Manager**, real-time **NSE Intraday Stock Scanner**, and an interactive **360° Holographic Charging Bull vs Bear 3D Studio**.

---

## Live Demo (Render)

- **Main 3D Quant Cockpit:** https://nse-quant-3d-cockpit.onrender.com
- **360° Charging Bull vs Bear 3D Studio:** https://nse-quant-3d-cockpit.onrender.com/preview.html

> **Note:** The live demo runs on Render's Free tier (`PYTHON_VERSION: 3.11.9`) and may take ~30–50 seconds to wake up after 15 minutes of inactivity.

---

## Key Features

### 1. 3D Quant Cockpit (`/`)
- **3D WebGL Neural Shell (`web/neural_shell.js`):** Interactive 2,200-node toroidal vortex topology with live 3D-projected Bezier neural filaments linking active trade executions into the core.
- **Pair Ladder & Bayesian Shrinkage (`strategy/pair_ladder.py`):** Sweeps option order books (`CE` + `PE`) under configurable combined premium caps (`MAX_PAIR_PREMIUM`) and evaluates residual directional risk using Bayesian probability shrinkage (`SHRINKAGE_K`).
- **Multi-Indicator Signal Engine (`strategy/indicators.py`):** Opening Range Breakout (ORB), VWAP, fast/slow EMA (`9`/`21`), Supertrend (`10`, `3.0`), RSI (`14`), ATR (`14`), and breakout volume filtering.
- **Orders, NSE Stock Scanner & News Desk (`data/nse_live_scanner.py`):** Scans a curated 36-stock NSE intraday universe via Yahoo Finance (`.NS`) alongside live Economic Times & LiveMint RSS news, with paper equity order placement and square-off controls.
- **Real-Time Telemetry Stream:** Streams tick updates over Server-Sent Events (`/api/stream`) into 12 HTML5/WebGL `<canvas>` visualizations.

### 2. 360° Muscular Hologram Bull Studio (`/preview.html`)
- **Three Interactive 3D Concepts (`web/preview.js`):**
  1. **Concept 01 — 360° Neural Vortex · Muscular Charging Bull:** Vertex-sculpted holographic Charging Bull (`bull.glb`) with skull-swept 24K gold horns and continuous 360° rotation inside the neural sphere.
  2. **Concept 02 — 360° Wall Street Muscular Hologram Sculpt:** Arturo Di Modica Wall Street Charging Bull (`wall_street_bull.obj`) rendered in dynamic emerald-gold (`BULL`) and crimson (`BEAR`) hologram shading.
  3. **Concept 03 — 360° 24K Gold Chakra & Muscular Titan:** Animated Charging Bull orbiting stacked 24K gold bullion (`gold_bars.glb`, `coin_pile.glb`) and a spinning `₹` coin seal.
- **Market Regime Switching:**
  - **Growing Market (`BULL`):** Full-speed galloping Charge (`AnimalArmature|Gallop`), emerald/cyan/gold palette, and bone-locked S-curve trajectory conduits.
  - **Weak Market (`BEAR`):** Bull drops into a sad head-low posture (`AnimalArmature|Idle_Headlow`) while the holographic Grizzly Bear (`bear.glb`) steps forward in a crimson/violet palette.

---

## Project Structure

```text
nse-quant-ladder/
├── web_server.py            # HTTP/SSE server, background simulation & scanner loops
├── render.yaml              # Render Blueprint configuration (Python Web Service)
├── requirements.txt         # Runtime dependencies
├── config.py                # Central strategy, instrument, risk & broker configuration
├── main.py                  # Terminal Rich live trading loop
├── demo.py                  # Synchronous terminal showcase (8 ticks)
├── .env.example             # Sample broker/environment config
├── data/
│   ├── market_feed.py       # Simulated NIFTY/index option order book & candle generator
│   └── nse_live_scanner.py  # 36-stock .NS scanner & ET/LiveMint RSS news fetcher
├── strategy/
│   ├── indicators.py        # ORB, VWAP, EMA, Supertrend, RSI, ATR indicators
│   └── pair_ladder.py       # PairLadderEngine & BayesianResidualManager
├── execution/
│   └── order_manager.py     # SimulatedOrderManager (paper execution)
├── risk/
│   └── manager.py           # Daily loss/profit limits, position cap & circuit breaker
├── ui/
│   └── dashboard.py         # Rich terminal TUI dashboard
└── web/
    ├── index.html           # Main 3D Quant Cockpit UI
    ├── preview.html         # 360° Bull vs Bear 3D Studio UI
    ├── app.js               # SSE consumer, order desk & state management
    ├── charts.js            # 2D quant charts (oscillator, ladder walk, fan-out, heatmaps)
    ├── neural_shell.js      # Three.js WebGL Neural Shell + Bezier links
    ├── preview.js           # Three.js 3D Studio (GLB/OBJ loaders, shaders, conduits)
    ├── styles.css           # Cockpit styling
    ├── assets/models/       # Self-hosted .glb & .obj 3D models
    └── vendor/              # Self-hosted Three.js (r170) & addons (MeshoptDecoder, etc.)
```

---

## Local Setup & Running

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Run the Web Server (Cockpit + 3D Studio)
```bash
python -u web_server.py
```
Then open in your browser:
- Main Cockpit: `http://127.0.0.1:8765/`
- 3D Bull Studio: `http://127.0.0.1:8765/preview.html`

### 3. Alternative Terminal Modes
```bash
# Terminal live dashboard
python main.py

# Deterministic demo run
python demo.py --color
```

---

## Configuration & Environment Variables

Copy `.env.example` to `.env` if you want to customize broker settings (defaults to `SIMULATION` mode with no credentials required):

| Variable | Default | Description |
|---|---|---|
| `HOST` | `0.0.0.0` | Server bind address |
| `PORT` | `8765` | Server listening port (Render sets this automatically) |
| `BROKER` | `SIMULATION` | `SIMULATION`, `DHAN`, `SHOONYA`, or `ZERODHA` |
| `CLIENT_ID` | `DEMO_CLIENT` | Optional broker client ID |
| `ACCESS_TOKEN` | `DEMO_TOKEN` | Optional broker access token |

---

## HTTP & Streaming Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Serves the main 3D Quant Cockpit (`web/index.html`) |
| `GET` | `/preview.html` | Serves the 360° Holographic Bull vs Bear Studio |
| `GET` | `/healthz` | Render health check endpoint (`{"ok": true, "service": "nse-quant-ladder"}`) |
| `GET` | `/api/state` | Latest telemetry snapshot JSON |
| `GET` | `/api/stream` | Real-time SSE (`text/event-stream`) updates |
| `GET` | `/api/scanner` | Curated NSE intraday movers & RSS news (`?refresh=1` to force refresh) |
| `GET` | `/api/stock?symbol=SYM` | Fetch single `.NS` stock telemetry |
| `POST` | `/api/control` | `toggle_pause`, `force_cycle`, `switch_index`, `update_params`, `reset` |
| `POST` | `/api/order` | Place paper intraday equity order |
| `POST` | `/api/squareoff` | Square off simulated position |

---

## Deploying on Render

This repository includes [`render.yaml`](./render.yaml) configured for one-click Blueprint deployment:
- **Runtime:** Python `3.11.9`
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `python -u web_server.py`
- **Health Check Path:** `/healthz`

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/CMS105/Intraday-Trading-indian-market-AI-assistant-bot)

---

## Disclaimer

This project runs in **simulation/paper mode** by default for educational, quantitative research, and visualization purposes. Do not deploy with real capital or live broker credentials without thorough independent testing and risk validation.


## Dedicated RL inference worker

DHANVIX keeps the web/API process lightweight. When 'RL_INFERENCE_REMOTE=true',
the API submits validated OHLCV bars to the durable 'RL_INFERENCE' queue and
waits for a bounded response. 'rl_worker.py' claims only these jobs, loads the
optional PyTorch runtime, performs **shadow-only** inference, and stores the
result in the shared database. The ordinary 'worker.py' explicitly excludes
these jobs. No worker path places broker orders or auto-promotes a model.

### Docker Compose (recommended for a self-hosted always-on VM)

1. Configure '.env' with the same persistent PostgreSQL 'DATABASE_URL' for all services.
2. Keep the database external/persistent; do not use a container-local SQLite file for split services.
3. Run 'docker compose up -d --build'.
4. Check 'rl_worker' heartbeat in Settings → System Health and the RL status card under Agents.

The RL worker image installs CPU-only PyTorch independently of the web/API image.
The API container forwards RL inference only when 'RL_INFERENCE_REMOTE=true'.
A missing/stale worker, invalid payload, timeout, or unavailable approved model
fails closed to 'NO_TRADE'; the deterministic non-RL selector and actual user
positions remain separate.

### Optional Render Background Worker

Render Background Workers are not included in the free service types. The 2 GB worker plan in this blueprint is currently listed at US$25/month, before any separate persistent-disk or database costs. The separate
'render.rl-worker.yaml' blueprint is intentionally not included in the live
'render.yaml', so a normal web deployment cannot unexpectedly create a bill.
To deploy on Render, create the worker from that blueprint, give it the same
persistent PostgreSQL 'DATABASE_URL' as the API service, then set
'RL_INFERENCE_REMOTE=true' on the API service. Do not enable remote inference
until the worker heartbeat is healthy.

### RL governance

Training creates a candidate/rejected model record. A candidate is never
automatically promoted. Only a model whose validation gate passes can be
promoted, and promotion still requires an explicit operator approval.
