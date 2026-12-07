# DHANVIX BY CMS — AWS EC2 Ubuntu + Docker Compose Deployment Guide

Target architecture for initial staging & production cutover:
- **Host OS:** Ubuntu 22.04 LTS / 24.04 LTS on AWS EC2 (**minimum 2 GB RAM**, e.g. `t3.small`, `t2.small`, or `t4g.small`; configure 2 GB swap).
- **Container Stack (`docker-compose.yml`):**
  1. `api` (`web_server.py`) — FastAPI HTTP/SSE cockpit (no PyTorch installed).
  2. `worker` (`worker.py`) — background scanner, news, validation, notification jobs.
  3. `scheduler` (`scheduler.py`) — IST calendar-aware 30s job dispatcher.
  4. `rl-worker` (`rl_worker.py`, `Dockerfile.rl-worker`) — dedicated CPU PyTorch shadow inference & offline training worker.
- **Persistent Database:** PostgreSQL (`DATABASE_URL=postgresql://...`), either managed (AWS RDS / Neon / Supabase) OR self-hosted persistent container via `--profile local-pg`.
- **Safety Posture:** `TRADING_MODE=DECISION_SUPPORT`, `ALLOW_LIVE_ORDERS=false`, `AUTO_EXECUTE=False`. Never places live broker orders.

---

## 1. Empirical Memory Budget & 2 GB RAM Tuning

Local Python process measurements recorded on Windows (`Python 3.13.15`, local `torch 2.14.1+cu132`):
- Base Python process: **~15.8 MB**
- `scheduler` / `worker` (without PyTorch): **~138.4 MB** each
- `api` (`web_server.py` without PyTorch): **~150.0 MB**
- `torch` runtime alone (Windows CUDA wheel baseline): **~525.7 MB** (~630.6 MB combined with orchestrator imports)

> **Important limitation:** `docker` CLI was not present in the local Windows audit environment, so exact Linux x86_64/arm64 CPU-only container RSS under Ubuntu Docker could not be measured live locally. Plan conservatively for Linux OS + Docker daemon (~250–350 MB) + 3 non-RL containers (~430 MB idle) + `rl-worker` (~400–650 MB CPU PyTorch, peaking higher during DQN training) + optional local Postgres (~100–250 MB).

To prevent Linux OOM kills on a 2 GB RAM EC2 host:
1. `docker-compose.yml` enforces container limits:
   - `api`: `448m` | `worker`: `384m` | `scheduler`: `192m` | `rl-worker`: `640m` | `postgres` (`local-pg`): `256m`
2. All Compose services set `OMP_NUM_THREADS=1`, `MKL_NUM_THREADS=1`, `OPENBLAS_NUM_THREADS=1`, `MALLOC_ARENA_MAX=2`.
3. **Create a 2 GB swapfile on EC2 before starting containers** (step below).
4. **Never run heavy multi-day RL training on the 2 GB instance during market hours** — run `rl-worker` for shadow inference (`RL_INFERENCE`) and offload training to a larger temporary compute instance if needed.

---

## 2. EC2 Host Preparation (Ubuntu)

```bash
# 1. Configure 2 GB swapfile cleanly (critical for 2 GB RAM staging)
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
sudo sysctl vm.swappiness=20
echo 'vm.swappiness=20' | sudo tee -a /etc/sysctl.d/99-dhanvix.conf

# 2. Install Docker Engine & Docker Compose v2 plugin (official Ubuntu repo/script)
sudo apt-get update && sudo apt-get install -y ca-certificates curl gnupg nginx ufw
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker
```

### AWS Security Group & Firewall Hygiene
- **Inbound AWS Security Group:**
  - TCP `22` (SSH): **Your admin IP CIDR only** (never `0.0.0.0/0`).
  - TCP `80` / `443`: HTTPS web access via Nginx/Caddy reverse proxy.
  - **Do NOT open TCP `5432` (PostgreSQL) or TCP `8765` directly to `0.0.0.0/0`** unless explicitly testing without Nginx (`API_BIND_IP=127.0.0.1` by default in `docker-compose.yml`).

---

## 3. Environment Configuration (`.env`)

Copy `.env.example` to `.env` inside `nse-quant-ladder/` and fill values cleanly (never commit `.env`):

```dotenv
APP_ENV=production
TRADING_MODE=DECISION_SUPPORT
ALLOW_LIVE_ORDERS=false
ENABLE_EMBEDDED_WORKERS=false

# Bind API only on loopback behind Nginx TLS (or set 0.0.0.0 only for restricted SG testing)
API_BIND_IP=127.0.0.1
PORT=8765
# Set to your EC2/domain origin, e.g. https://dhanvix.example.com (empty = strict same-origin)
ALLOWED_ORIGINS=https://your-domain.example.com

# Strongly recommended on public EC2 to protect mutating POST /api/* endpoints:
DHANVIX_API_TOKEN=replace-with-strong-random-32-byte-secret

# Database Option A: Managed PostgreSQL (AWS RDS / Neon / Supabase)
DATABASE_URL=postgresql://dhanvix:STRONG_PASSWORD@your-pg-host:5432/dhanvix?sslmode=require

# Database Option B: Local Persistent Docker Postgres (`docker compose --profile local-pg up -d --build`)
# POSTGRES_DB=dhanvix
# POSTGRES_USER=dhanvix
# POSTGRES_PASSWORD=STRONG_DB_PASSWORD
# DATABASE_URL=postgresql://dhanvix:STRONG_DB_PASSWORD@postgres:5432/dhanvix
```

---

## 4. Launch & Verify Services

```bash
cd Intraday-Trading-indian-market-AI-automated-bot/nse-quant-ladder

# Option A: External managed PostgreSQL (DATABASE_URL points to RDS/Neon/Supabase)
docker compose up -d --build

# Option B: Self-hosted Persistent PostgreSQL container inside Docker
docker compose --profile local-pg up -d --build

# Check container health & non-root UID
docker compose ps
docker compose logs -n 40 api worker scheduler rl-worker

# Verify API, DB connectivity, and all heartbeats (loopback)
curl -sf http://127.0.0.1:8765/healthz | python3 -m json.tool
curl -sf http://127.0.0.1:8765/api/system-health | python3 -m json.tool
```

Confirm in `/api/system-health`:
- `"database.backend": "postgresql"` and `"database.ok": true`
- `"worker.status": "OPERATIONAL"`
- `"scheduler.status": "OPERATIONAL"`
- `"rl_worker.status": "OPERATIONAL"` (after `~15-30s` startup)

---

## 5. Nginx TLS Reverse Proxy (Recommended for Port 443)

Point Nginx on Ubuntu to `127.0.0.1:8765` (with SSE buffering disabled cleanly):

```nginx
server {
    listen 80;
    server_name your-domain.example.com;

    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;
        proxy_read_timeout 300s;
    }
}
```

Then enable HTTPS via Let's Encrypt:
```bash
sudo certbot --nginx -d your-domain.example.com
```

---

## 6. Persistent PostgreSQL Backup & Restore

### Daily Automated `pg_dump` Backup (for `--profile local-pg`)

```bash
# Manual backup to host backup directory
mkdir -p ~/dhanvix-backups
docker exec dhanvix-postgres pg_dump -U dhanvix -Fc dhanvix > ~/dhanvix-backups/dhanvix_$(date +%F_%H%M).dump

# Cron example (02:00 UTC daily, retain 14 days)
# 0 2 * * * docker exec dhanvix-postgres pg_dump -U dhanvix -Fc dhanvix > ~/dhanvix-backups/dhanvix_$(date +\%F).dump && find ~/dhanvix-backups -name '*.dump' -mtime +14 -delete
```

### Restore Procedure

```bash
docker compose stop api worker scheduler rl-worker
cat ~/dhanvix-backups/dhanvix_YYYY-MM-DD_HHMM.dump | docker exec -i dhanvix-postgres pg_restore -U dhanvix -d dhanvix --clean --if-exists
docker compose start api worker scheduler rl-worker
```

---

## 7. Honest Market Data & Infrastructure Disclaimers

- **Delayed Yahoo Finance Feed:** Public `.NS`/`.BO` data via Yahoo Finance is **delayed/unlicensed** (`is_realtime: false`), never exchange-certified tick/Level-2 depth data. Do not market it as HFT/live tick data.
- **Corporate Actions:** Unadjusted OHLC splits/bonuses may occasionally reflect upstream Yahoo Finance gaps; `core/market_data.py` validates bar monotonicity, finite numbers, and high/low containment but does not auto-reconcile corporate action registers.
- **BSE Fallback Master:** `core/data/bse_equity_fallback.csv` provides a versioned verified snapshot of active BSE EQ scrips when `api.bseindia.com` blocks datacenter IPs; periodic refresh is still needed for newly listed BSE scrips.
- **No Broker Order Execution:** Live broker trading stays disabled (`ALLOW_LIVE_ORDERS=false`).

---

## 8. RL Worker Routing, Database Artifacts & Telegram Production Notes

- **Container RL Routing:** Both `api` and `worker` in `docker-compose.yml` set `RL_INFERENCE_REMOTE=true` so non-PyTorch containers route shadow inference cleanly to `rl-worker` and fall back to deterministic setups whenever no approved RL model exists or `rl-worker` is unreachable.
- **RL Artifacts & Offline Training:** Post-market scheduler (`15:40+ IST`) enqueues `JobType.RL_TRAINING`, which only `rl-worker` claims (`Dockerfile.rl-worker`). Checkpoints are written both to `RL_ARTIFACT_DIR` (`data_store/rl_models`) and persisted as SHA-256 verified blobs inside PostgreSQL (`rl_model_artifacts`) so redeployments/container restarts retain trained models. Explicit operator confirmation (`approve=true` + `DHANVIX_API_TOKEN`) is mandatory before promoting any model.
- **Telegram Interactive Commands & Webhooks:** Set `TELEGRAM_ALLOWED_CHAT_IDS` (or `TELEGRAM_CHAT_ID*`) and `TELEGRAM_WEBHOOK_SECRET` before exposing `/webhooks/telegram` over HTTPS; unauthorized chat IDs are rejected and logged in `telegram_messages`. Use `/api/telegram/status` to audit active user-tracked positions (`user_positions`, isolated from `paper_positions`).
