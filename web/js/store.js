/**
 * web/js/store.js
 * Centralized client state, localStorage snapshot caching, cold-start wake detection,
 * Page Visibility throttling, and shared FastAPI data actions (unchanged backend endpoints).
 */

const CACHE_KEY = "dhanvix_last_snapshot_v1";
const PREFS_KEY = "dhanvix_prefs_v1";

function loadPrefs() {
  try {
    const raw = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
    return {
      mode: raw.mode === "pro" ? "pro" : "beginner",
      theme: raw.theme === "light" ? "light" : "dark",
      leverageOptIn: Boolean(raw.leverageOptIn), // Default false -> 1X Cash default!
      onboarded: Boolean(raw.onboarded),
      railExpanded: Boolean(raw.railExpanded),
      c2dFallback: Boolean(raw.c2dFallback),
    };
  } catch (_) {
    return { mode: "beginner", theme: "dark", leverageOptIn: false, onboarded: false, railExpanded: false, c2dFallback: false };
  }
}

function loadCachedSnapshot() {
  try {
    const raw = JSON.parse(localStorage.getItem(CACHE_KEY) || "null");
    if (raw && raw.data && typeof raw.data === "object") return raw;
  } catch (_) {}
  return null;
}

class DhanvixStore {
  constructor() {
    this.prefs = loadPrefs();
    const cached = loadCachedSnapshot();
    this.state = cached?.data || null;
    this.cachedAtIst = cached?.savedIst || null;
    this.fromCacheOnly = Boolean(cached?.data);
    this.loading = !this.state;
    this.coldStartSlow = false;
    this.lastError = null;
    this.es = null;
    this._retryDelay = 2000;
    this._retryTimer = null;
    this._coldTimer = null;
    this._listeners = new Set();
    this._pausedByVisibility = false;
  }

  subscribe(fn) {
    this._listeners.add(fn);
    return () => this._listeners.delete(fn);
  }

  emit() {
    for (const fn of this._listeners) {
      try {
        fn(this);
      } catch (err) {
        console.error("Store subscriber error:", err);
      }
    }
  }

  setPref(patch) {
    this.prefs = { ...this.prefs, ...patch };
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(this.prefs));
    } catch (_) {}
    document.documentElement.dataset.theme = this.prefs.theme;
    document.documentElement.dataset.mode = this.prefs.mode;
    this.emit();
  }

  _persistSnapshot(data) {
    if (!data || typeof data !== "object") return;
    this.state = data;
    this.fromCacheOnly = false;
    this.loading = false;
    this.coldStartSlow = false;
    this.lastError = null;
    this.cachedAtIst = data.updated_ist || new Date().toLocaleTimeString("en-IN", { hour12: false }) + " IST";
    try {
      localStorage.setItem(CACHE_KEY, JSON.stringify({ data, savedIst: this.cachedAtIst, savedTs: Date.now() }));
    } catch (_) {}
    this.emit();
  }

  getActiveLeverage() {
    if (!this.prefs.leverageOptIn) return 1;
    const srvLev = Number(this.state?.daily_risk?.leverage_x || 5);
    return Math.max(1, Math.min(5, srvLev));
  }

  isMarketClosed() {
    const ms = this.state?.market_status;
    if (ms && typeof ms.is_open === "boolean") {
      return !ms.is_open;
    }
    const win = this.state?.risk_banner?.window_status;
    return !win || win !== "ACTIVE_INTRADAY";
  }

  getFailedSources() {
    const h = this.state?.adapters_health || {};
    const out = [];
    if (h.yfinance?.status === "ERROR") out.push("YF (Yahoo Finance)");
    if (h.rss?.status === "ERROR") out.push("RSS News");
    if (h.scraper?.status === "ERROR") out.push("NSE/BSE Filings");
    return out;
  }

  async init() {
    document.documentElement.dataset.theme = this.prefs.theme;
    document.documentElement.dataset.mode = this.prefs.mode;
    // Schedule cold-start warning if initial wake takes > 3s
    this._coldTimer = setTimeout(() => {
      if (this.loading || this.fromCacheOnly) {
        this.coldStartSlow = true;
        this.emit();
      }
    }, 3000);

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") {
        this._pausedByVisibility = true;
        this.disconnectStream();
      } else if (this._pausedByVisibility) {
        this._pausedByVisibility = false;
        this.fetchState();
        if (!this.isMarketClosed()) this.connectStream();
      }
    });

    await this.wakeAndLoad();
  }

  async wakeAndLoad() {
    try {
      // Lightweight existing health ping
      const pingCtrl = new AbortController();
      const tPing = setTimeout(() => pingCtrl.abort(), 12000);
      await fetch("/healthz", { signal: pingCtrl.signal }).catch(() => null);
      clearTimeout(tPing);
    } catch (_) {}

    await this.fetchState();
    if (document.visibilityState !== "hidden") {
      this.connectStream();
    }
  }

  async fetchState() {
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 20000);
      const res = await fetch("/api/state", { signal: ctrl.signal });
      clearTimeout(t);
      if (!res.ok) throw new Error(`Server HTTP ${res.status}`);
      const data = await res.json();
      clearTimeout(this._coldTimer);
      this._retryDelay = 2000;
      this._persistSnapshot(data);
      return data;
    } catch (err) {
      this.loading = false;
      this.lastError = `Live sync paused (${err.message || "network timeout"})`;
      this.emit();
      this._scheduleRetry();
      return null;
    }
  }

  _scheduleRetry() {
    clearTimeout(this._retryTimer);
    if (document.visibilityState === "hidden") return;
    const wait = this._retryDelay;
    this._retryDelay = Math.min(16000, this._retryDelay * 2);
    this._retryTimer = setTimeout(() => this.fetchState(), wait);
  }

  connectStream() {
    if (this.es || typeof EventSource === "undefined") return;
    try {
      const es = new EventSource("/api/stream");
      this.es = es;
      let lastPush = 0;
      es.onmessage = (ev) => {
        const now = Date.now();
        if (now - lastPush < 800) return; // Throttle rapid SSE bursts cleanly
        lastPush = now;
        try {
          const data = JSON.parse(ev.data);
          clearTimeout(this._coldTimer);
          this._retryDelay = 2000;
          this._persistSnapshot(data);
        } catch (_) {}
      };
      es.onerror = () => {
        this.disconnectStream();
        if (document.visibilityState !== "hidden") {
          setTimeout(() => this.connectStream(), 6000);
        }
      };
    } catch (_) {}
  }

  disconnectStream() {
    if (this.es) {
      try { this.es.close(); } catch (_) {}
      this.es = null;
    }
  }

  // ─── Preserved FastAPI Endpoint Actions (Zero Backend Modification) ───
  async analyzeSymbol(sym, timeframe = null, fresh = false) {
    const tf = timeframe || this.state?.active_timeframe || "5m";
    const res = await fetch(`/api/analyze/${encodeURIComponent(sym)}?timeframe=${encodeURIComponent(tf)}&fresh=${fresh ? "1" : "0"}`);
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async lookupStock(sym) {
    const res = await fetch(`/api/stock?symbol=${encodeURIComponent(sym)}`);
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async refreshScanner() {
    const res = await fetch("/api/scanner?refresh=1");
    const json = await res.json();
    await this.fetchState();
    return json;
  }

  async runPlanner() {
    const res = await fetch("/api/planner/run?session=MANUAL_PRE_POST", { method: "POST" });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async verifyGaps() {
    const res = await fetch("/api/planner/verify-gaps", { method: "POST" });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async runBacktest(symbol = null) {
    const q = symbol ? `?symbol=${encodeURIComponent(symbol)}` : "";
    const res = await fetch(`/api/backtest/run${q}`, { method: "POST" });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async refreshNews() {
    const res = await fetch("/api/news/refresh", { method: "POST" });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async evaluateRisk(payload) {
    const res = await fetch("/api/risk/evaluate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async sendAlert(channel, symbol, message, priority = "default") {
    const res = await fetch("/api/alerts/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ channel, symbol, message, priority }),
    });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async push5mAlerts() {
    const res = await fetch("/api/alerts/pulse-now", { method: "POST" });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async toggleAutoAlerts(enabled) {
    const res = await fetch("/api/alerts/telegram-auto", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled }),
    });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async updateCapital(capitalInr, leverageX) {
    const res = await fetch("/api/capital", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ capital_inr: Number(capitalInr), leverage_x: Number(leverageX) }),
    });
    const json = await res.json();
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async runValidationCycle(timeframe = "5m") {
    const json = await this._apiJson(`/api/validation/run-cycle?timeframe=${encodeURIComponent(timeframe)}`, { method: "POST" });
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async resetPaperAccount(capitalInr = 100000, leverageX = 1.0) {
    const json = await this._apiJson("/api/paper/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ capital_inr: Number(capitalInr), leverage_x: Number(leverageX) }),
    });
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async fetchDailyPicks(capital, maxPrice = 500) {
    const res = await fetch(`/api/assistant/daily-picks?capital=${encodeURIComponent(capital)}&max_price=${encodeURIComponent(maxPrice)}&detailed=0`);
    return res.json();
  }

  async pushDailyIphone(capital, maxPrice = 500) {
    const res = await fetch(`/api/assistant/push-daily?capital=${encodeURIComponent(capital)}&max_price=${encodeURIComponent(maxPrice)}`, { method: "POST" });
    return res.json();
  }

  async fetchLiveTrending() {
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 8000);
      const res = await fetch("/api/trending?live=1", {
        headers: this._authHeaders(),
        signal: ctrl.signal,
      });
      clearTimeout(t);
      if (!res.ok) return null;
      const json = await res.json().catch(() => null);
      if (json && json.ok && Array.isArray(json.trending_picks)) {
        if (this.state && typeof this.state === "object") {
          this.state.trending_picks = json.trending_picks;
          if (Array.isArray(json.rejected_symbols)) {
            this.state.rejected_top_symbols = json.rejected_symbols;
          }
          if (json.market_status) {
            this.state.market_status = json.market_status;
          }
        }
        if (json.live_updated_ist) this.cachedAtIst = json.live_updated_ist;
        return json;
      }
      return null;
    } catch (_) {
      return null;
    }
  }

  async rejectTopPick(symbol, exchange = "NSE") {
    const json = await this._apiJson("/api/trending/reject", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbol, exchange }),
    });
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  async resetRejectedTopPicks(symbol = null) {
    const json = await this._apiJson("/api/trending/reset-rejected", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(symbol ? { symbol } : {}),
    });
    if (json.state) this._persistSnapshot(json.state);
    return json;
  }

  _authHeaders(extra = {}) {
    const headers = { ...extra };
    try {
      const tok = window.localStorage.getItem("dx_api_token") || "";
      if (tok) headers["X-API-Key"] = tok;
    } catch (_) {}
    return headers;
  }

  async _apiJson(url, opts = {}) {
    const baseHeaders = { ...(opts.headers || {}) };
    if (typeof opts.body === "string" && !baseHeaders["Content-Type"] && !baseHeaders["content-type"]) {
      baseHeaders["Content-Type"] = "application/json";
    }
    const res = await fetch(url, {
      ...opts,
      headers: this._authHeaders(baseHeaders),
    });
    const json = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 401) {
        const entered = window.prompt("Enter DHANVIX API token to authorize this action:");
        if (entered && entered.trim()) {
          window.localStorage.setItem("dx_api_token", entered.trim());
          return this._apiJson(url, opts);
        }
      }
      let msg = `HTTP ${res.status}`;
      if (Array.isArray(json.detail)) {
        msg = json.detail.map((d) => (typeof d === "string" ? d : (d?.msg || JSON.stringify(d)))).join("; ");
      } else if (json.detail && typeof json.detail === "object") {
        msg = json.detail.message || json.detail.error || JSON.stringify(json.detail);
      } else if (json.detail) {
        msg = String(json.detail);
      }
      throw new Error(msg);
    }
    return json;
  }

  async fetchOpportunities(limit = 30) {
    return this._apiJson(`/api/opportunities?limit=${encodeURIComponent(limit)}`);
  }

  async fetchPaperPerformance(filters = {}) {
    const q = new URLSearchParams();
    if (filters.exchange) q.set("exchange", filters.exchange);
    if (filters.strategy) q.set("strategy", filters.strategy);
    if (filters.symbol) q.set("symbol", filters.symbol);
    if (filters.outcome) q.set("outcome", filters.outcome);
    return this._apiJson(`/api/paper/performance?${q.toString()}`);
  }

  async fetchRlGovernance() {
    return this._apiJson("/api/rl/models");
  }

  async triggerRlTraining(payload = {}) {
    return this._apiJson("/api/rl/train", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  async promoteRlModel(modelVersion, approvedBy = "operator", notes = "") {
    return this._apiJson("/api/rl/promote", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model_version: modelVersion, approved_by: approvedBy, notes, approve: true }),
    });
  }

  async rollbackRlModel(targetVersion, reason = "Manual operator rollback") {
    return this._apiJson("/api/rl/rollback", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target_version: targetVersion, reason, approve: true }),
    });
  }

  async askAssistant(question, capital, maxPrice = 500, detailed = false) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 45000);
    try {
      const res = await fetch("/api/assistant/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, capital_inr: capital, max_price: maxPrice, detailed }),
        signal: ctrl.signal,
      });
      if (!res.ok) throw new Error(`Assistant request failed (${res.status}). Please retry.`);
      return await res.json();
    } catch (err) {
      if (err && err.name === "AbortError") throw new Error("Assistant timed out after 45s. Please retry — market data may be refreshing in the background.");
      throw err;
    } finally {
      clearTimeout(timer);
    }
  }

  async getPrediction(symbol, timeframe = "15m", autoGenerate = false, exchange = "NSE") {
    const qs = new URLSearchParams({
      timeframe,
      exchange,
      auto_generate: String(Boolean(autoGenerate)),
    });
    return this._apiJson(`/api/predictions/${encodeURIComponent(symbol)}?${qs.toString()}`);
  }

  async generatePrediction(payload) {
    return this._apiJson("/api/predictions/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  async getPredictionModels(timeframe = "") {
    const qs = timeframe ? `?timeframe=${encodeURIComponent(timeframe)}` : "";
    return this._apiJson(`/api/predictions/models${qs}`);
  }

  async getPredictionPerformance(symbol = "", timeframe = "") {
    const qs = new URLSearchParams();
    if (symbol) qs.set("symbol", symbol);
    if (timeframe) qs.set("timeframe", timeframe);
    const tail = qs.toString() ? `?${qs.toString()}` : "";
    return this._apiJson(`/api/predictions/performance/summary${tail}`);
  }

  async evaluatePredictions(limit = 25) {
    return this._apiJson(`/api/predictions/evaluate?limit=${Number(limit || 25)}`, { method: "POST" });
  }

  async getPredictionReplay({ symbol, replay_date, exchange = "NSE", timeframe = "1d", horizon = 5 }) {
    const qs = new URLSearchParams({
      symbol,
      replay_date,
      exchange,
      timeframe,
      horizon: String(Number(horizon || 5)),
    });
    return this._apiJson(`/api/predictions/replay?${qs.toString()}`);
  }

  async getPredictionExplanation(symbol, { timeframe = "15m", element_type = "candle", step_index = null, scenario_type = null, forecast_id = null } = {}) {
    const qs = new URLSearchParams({ timeframe, element_type });
    if (step_index != null) qs.set("step_index", String(step_index));
    if (scenario_type) qs.set("scenario_type", String(scenario_type));
    if (forecast_id) qs.set("forecast_id", String(forecast_id));
    return this._apiJson(`/api/predictions/${encodeURIComponent(symbol)}/explanation?${qs.toString()}`);
  }

  async createPaperTradeFromForecast(payload) {
    return this._apiJson("/api/predictions/create-paper-trade", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  async governPredictionModel(version, action, payload = {}) {
    return this._apiJson(`/api/predictions/models/${encodeURIComponent(version)}/${encodeURIComponent(action)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }
}

export const store = new DhanvixStore();
