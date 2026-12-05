/**
 * web/app.js
 * Unified client controller connecting NSE-QUANT 3D Cockpit UI
 * to the 8-Agent NSE Cash-Segment FastAPI backend (pure real market data).
 */

import { NeuralShell3D } from "/neural_shell.js";
import {
  drawConfluenceBars,
  drawTechSpark,
  drawBacktestBars,
  drawUniverseHeatmap,
  drawIntradayStockChart,
  drawProInteractiveChart,
} from "/charts.js";

const $ = (id) => document.getElementById(id);

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function fmtINR(v, signed = false) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const num = Number(v);
  const absStr = Math.abs(num).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (signed) return `${num >= 0 ? "+" : "-"}₹${absStr}`;
  return `₹${absStr}`;
}

function fmtPct(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const num = Number(v);
  return `${num >= 0 ? "+" : ""}${num.toFixed(2)}%`;
}

class UnifiedCockpitApp {
  constructor() {
    this.shell3d = new NeuralShell3D($("neural-shell-mount"), $("neural-links-canvas"));
    this.state = null;
    this.activeView = "cockpit";
    this.hoverIdx = -1;

    this.scannerFilter = "ALL";
    this.newsFilter = "ALL";
    this.selectedStock = null;
    this.orderSide = "BUY";
    this.aiHasCustomQuery = false;
    this.selectedAgentName = "news_agent";

    this._initExtendableCards();
    this._bindNavigation();
    this._bindHeaderAndCharts();
    this._initProChartWorkspace();
    this._bindDeskControls();
    this._bindJournalControls();
    this._bindAgentsView();
    this._bindAssistantDrawer();
    this._initMagneticHapticsAndBurst();
    this._connectStream();
  }

  _initMagneticHapticsAndBurst() {
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    const finePointer = window.matchMedia?.("(pointer: fine)")?.matches;
    const selector = ".mini-btn, .ctrl-btn, .view-btn, .mob-btn, .f-pill, .nav-tab";

    if (!reduced && finePointer) {
      document.addEventListener("pointermove", (e) => {
        const btn = e.target?.closest?.(selector);
        document.querySelectorAll(`${selector}[data-mag]`).forEach((el) => {
          if (el !== btn) {
            el.style.transform = "";
            el.removeAttribute("data-mag");
          }
        });
        if (!btn || btn.disabled) return;
        const rect = btn.getBoundingClientRect();
        const dx = Math.max(-4, Math.min(4, ((e.clientX - (rect.left + rect.width / 2)) / Math.max(1, rect.width / 2)) * 3.5));
        const dy = Math.max(-3, Math.min(3, ((e.clientY - (rect.top + rect.height / 2)) / Math.max(1, rect.height / 2)) * 3.0));
        btn.setAttribute("data-mag", "1");
        btn.style.transform = `translate3d(${dx.toFixed(1)}px, ${dy.toFixed(1)}px, 0)`;
      }, { passive: true });
    }

    document.addEventListener("click", (e) => {
      const btn = e.target?.closest?.(selector);
      if (!btn || btn.disabled) return;
      if (typeof navigator.vibrate === "function") {
        try { navigator.vibrate(12); } catch (_) {}
      }
      if (reduced) return;
      btn.classList.add("is-pressed");
      setTimeout(() => btn.classList.remove("is-pressed"), 115);

      const cx = e.clientX || (btn.getBoundingClientRect().left + btn.getBoundingClientRect().width / 2);
      const cy = e.clientY || (btn.getBoundingClientRect().top + btn.getBoundingClientRect().height / 2);
      const colors = ["#22d3ee", "#10f59d", "#38bdf8", "#facc15"];
      for (let i = 0; i < 6; i++) {
        const dot = document.createElement("span");
        dot.className = "ux-burst-spark";
        const ang = (Math.PI * 2 * i) / 6 + (Math.random() * 0.35 - 0.17);
        const dist = 14 + Math.random() * 12;
        dot.style.left = `${cx}px`;
        dot.style.top = `${cy}px`;
        dot.style.background = colors[i % colors.length];
        dot.style.setProperty("--dx", `${(Math.cos(ang) * dist).toFixed(1)}px`);
        dot.style.setProperty("--dy", `${(Math.sin(ang) * dist).toFixed(1)}px`);
        document.body.appendChild(dot);
        setTimeout(() => dot.remove(), 440);
      }
    });
  }

  _switchView(view) {
    this.activeView = view;
    document.querySelectorAll(".view-btn, .mob-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === view);
    });

    ["cockpit", "signals", "chart", "prochart", "desk", "journal", "agents"].forEach((v) => {
      const el = $(`view-${v}`);
      if (el) el.classList.toggle("hidden", v !== view);
    });

    setTimeout(() => {
      if (view === "cockpit") {
        this.shell3d.resize();
        if (this.state) this._renderCockpitCanvases(this.state);
      } else if (view === "signals" && this.state) {
        this._renderCockpitCanvases(this.state);
      } else if (view === "chart" && this.state?.analysis) {
        this._drawFullChart();
      } else if (view === "prochart" && this.state?.analysis) {
        this._drawProChart();
      } else if (view === "agents" && this.state) {
        this._renderAgentsDirectory(this.state.agents_directory || [], this.state.agent_logs || []);
      }
    }, 30);
  }

  _renderTrendingSwitcher(picks, activeSym) {
    const box = $("cash-switcher");
    if (!box) return;
    const rows = Array.isArray(picks) ? picks.slice(0, 6) : [];
    if (!rows.length) {
      box.innerHTML = `<button type="button" class="idx-btn active" data-sym="${esc(activeSym)}">${esc(activeSym)}</button>`;
      return;
    }
    box.innerHTML = rows
      .map((p) => {
        const isActive = p.symbol === activeSym;
        const dir = String(p.direction || (p.bias === "BEARISH" ? "SHORT" : "LONG")).toUpperCase();
        const arrow = dir === "SHORT" || dir === "SELL" ? "▼" : "▲";
        const arrowCls = dir === "SHORT" || dir === "SELL" ? "red" : "green";
        const confTxt = p.confidence !== undefined ? `${p.confidence}%` : "";
        const tip = p.entry
          ? `${p.symbol} ${dir} | Entry ₹${p.entry} | SL ₹${p.sl} | T1 ₹${p.t1} | T2 ₹${p.t2} | R:R 1:${p.rr} | Conf ${confTxt} — Click to open Chart & Full Setup`
          : `Click to analyze ${p.symbol} Chart, Entry, SL & Targets`;
        return `<button type="button" class="idx-btn ${isActive ? "active" : ""}" data-sym="${esc(p.symbol)}" title="${esc(tip)}">${esc(p.symbol)} <span class="${arrowCls}">${arrow}${confTxt ? ` ${confTxt}` : ""}</span></button>`;
      })
      .join("");
  }

  _bindNavigation() {
    document.querySelectorAll(".view-btn, .mob-btn").forEach((btn) => {
      btn.addEventListener("click", () => this._switchView(btn.dataset.view));
    });
    $("btn-quick-order").addEventListener("click", () => this._switchView("desk"));
    const mobToolsBtn = $("btn-mob-tools");
    if (mobToolsBtn) {
      mobToolsBtn.addEventListener("click", () => {
        const topBar = document.querySelector(".top-bar");
        const on = topBar?.classList.toggle("mob-tools-open");
        mobToolsBtn.classList.toggle("active", !!on);
        mobToolsBtn.setAttribute("aria-expanded", on ? "true" : "false");
      });
    }
  }

  _bindHeaderAndCharts() {
    $("cash-switcher").addEventListener("click", (e) => {
      const btn = e.target.closest(".idx-btn");
      if (!btn || !btn.dataset.sym) return;
      this.analyzeSymbol(btn.dataset.sym, null, true);
    });

    $("hdr-symbol-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const sym = $("hdr-custom-sym").value.trim().toUpperCase().replace(".NS", "");
      if (!sym) return;
      $("hdr-custom-sym").value = "";
      await this.analyzeSymbol(sym, null, true);
    });

    $("btn-run-planner-top").addEventListener("click", () => this._triggerPlanner());
    $("btn-sync-news-top").addEventListener("click", () => this._triggerNewsRefresh());

    $("cockpit-log-filter").addEventListener("change", () => {
      if (this.state) this._renderCockpitLogs(this.state.agent_logs || []);
    });
    $("btn-cockpit-bt").addEventListener("click", () => this._triggerBacktest());
    $("btn-cockpit-paper").addEventListener("click", () => this._switchView("chart"));

    // Chart View Controls
    document.querySelectorAll(".tf-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tf-btn").forEach((b) => b.classList.remove("active", "cyan-btn"));
        btn.classList.add("active", "cyan-btn");
        const sym = this.state?.active_symbol || "RELIANCE";
        this.analyzeSymbol(sym, btn.dataset.tf);
      });
    });

    ["chk-vwap", "chk-ma200", "chk-fib", "chk-bb-st", "chk-pivots", "chk-smc", "chk-patterns", "chk-vp"].forEach((id) => {
      $(id).addEventListener("change", () => this._drawFullChart());
    });

    const canvas = $("stock-chart");
    canvas.addEventListener("mousemove", (e) => {
      const candles = this.state?.analysis?.candles || [];
      if (!candles.length) return;
      const rect = canvas.getBoundingClientRect();
      const plotL = 56;
      const plotW = Math.max(40, rect.width - 148);
      const idx = Math.max(0, Math.min(candles.length - 1, Math.floor(((e.clientX - rect.left - plotL) / plotW) * candles.length)));
      this.hoverIdx = idx;
      const c = candles[idx];
      const s = this.state.analysis.series || {};
      if (c) {
        $("chart-hover-readout").textContent = `${c.time} | O:${c.open} H:${c.high} L:${c.low} C:${c.close} V:${c.volume} | VWAP:${s.vwap?.[idx] ?? "—"} EMA9:${s.ema9?.[idx] ?? "—"} EMA21:${s.ema21?.[idx] ?? "—"}`;
      }
      this._drawFullChart();
    });
    canvas.addEventListener("mouseleave", () => {
      this.hoverIdx = -1;
      this._drawFullChart();
    });

    $("btn-log-paper").addEventListener("click", () => this._validateAnalysisWithRisk());
    $("btn-alert-signal").addEventListener("click", async () => {
      const d = this.state?.analysis?.decision;
      if (!d || !d.symbol) return;
      const msg = `${d.candidate_direction || d.direction} ${d.symbol} @ ₹${d.entry} | SL ₹${d.sl} | T1 ₹${d.t1} | T2 ₹${d.t2} (R:R 1:${d.rr})`;
      await fetch("/api/alerts/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel: "BOTH", symbol: d.symbol, message: msg }),
      });
      await this.refreshState();
    });

    window.addEventListener("resize", () => {
      if (this.activeView === "cockpit" && this.state) this._renderCockpitCanvases(this.state);
      if (this.activeView === "chart" && this.state) this._drawFullChart();
    });
  }

  _bindDeskControls() {
    $("btn-run-planner").addEventListener("click", () => this._triggerPlanner());
    $("btn-verify-gaps").addEventListener("click", async () => {
      const btn = $("btn-verify-gaps");
      btn.disabled = true;
      btn.textContent = "CHECKING...";
      try {
        const res = await fetch("/api/planner/verify-gaps", { method: "POST" });
        const json = await res.json();
        if (json.state) this.render(json.state);
      } finally {
        btn.disabled = false;
        btn.textContent = "CHECK 09:15 GAP";
      }
    });

    $("btn-refresh-scanner").addEventListener("click", async () => {
      $("scanner-ts").textContent = "REFRESHING...";
      const res = await fetch("/api/scanner?refresh=1");
      const json = await res.json();
      if (json.ok) await this.refreshState();
    });

    document.querySelectorAll("#scanner-filters .f-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#scanner-filters .f-pill").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        this.scannerFilter = btn.dataset.filter;
        this._renderScannerTable(this.state?.scanner || {});
      });
    });

    const lookupSym = async () => {
      const sym = $("input-lookup-sym").value.trim().toUpperCase();
      if (!sym) return;
      $("scanner-ts").textContent = `LOOKING UP ${sym}...`;
      const res = await fetch(`/api/stock?symbol=${encodeURIComponent(sym)}`);
      const json = await res.json();
      if (json.ok && json.stock) {
        if (json.state) this.render(json.state);
        this._selectStock(json.stock, "BUY");
      } else {
        $("scanner-ts").textContent = json.error || "Lookup failed";
      }
    };
    $("btn-lookup-sym").addEventListener("click", lookupSym);
    $("input-lookup-sym").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); lookupSym(); }
    });

    $("btn-side-buy").addEventListener("click", () => this._setOrderSide("BUY"));
    $("btn-side-sell").addEventListener("click", () => this._setOrderSide("SELL"));

    $("btn-auto-size").addEventListener("click", () => {
      const px = Number($("ord-price").value) || 0;
      const sl = Number($("ord-sl").value) || 0;
      const riskBudget = Number(this.state?.daily_risk?.risk_budget_per_trade_inr || 1000);
      const cap = Number(this.state?.daily_risk?.available_capital_inr || 100000);
      const dist = Math.abs(px - sl);
      if (px > 0 && dist > 0.05) {
        const qty = Math.max(1, Math.min(Math.floor(riskBudget / dist), Math.floor(cap / px)));
        $("ord-qty").value = qty;
        this._updateOrderPreview();
      }
    });

    ["ord-qty", "ord-price", "ord-sl", "ord-tgt", "ord-exec-mode", "ord-type"].forEach((id) => {
      $(id).addEventListener("input", () => this._updateOrderPreview());
      $(id).addEventListener("change", () => this._updateOrderPreview());
    });

    $("btn-submit-order").addEventListener("click", () => this._validateDeskSetup());

    $("btn-refresh-news").addEventListener("click", () => this._triggerNewsRefresh());
    document.querySelectorAll("#news-filters .f-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#news-filters .f-pill").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        this.newsFilter = btn.dataset.news;
        this._renderNewsList(this.state?.news || []);
      });
    });
    $("news-filter-input").addEventListener("input", () => this._renderNewsList(this.state?.news || []));
  }

  _bindJournalControls() {
    $("btn-run-backtest").addEventListener("click", () => this._triggerBacktest());
    $("log-agent-filter").addEventListener("change", () => {
      if (this.state) this._renderFullLogs(this.state.agent_logs || []);
    });

    $("alert-test-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const channel = $("alert-channel").value;
      const message = $("alert-msg").value.trim() || "NSE Cash Cockpit Alert";
      const res = await fetch("/api/alerts/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel, symbol: this.state?.active_symbol || "RELIANCE", message }),
      });
      const json = await res.json();
      if (json.state) this.render(json.state);
    });

    $("wallet-cap-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const capital_inr = Math.max(1000, Number($("w-cap-input").value) || 10000);
      const leverage_x = Math.max(1, Math.min(5, Number($("w-lev-select").value) || 5));
      $("btn-w-apply").disabled = true;
      try {
        const res = await fetch("/api/capital", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ capital_inr, leverage_x }),
        });
        const json = await res.json();
        if ($("ai-capital-input")) $("ai-capital-input").value = capital_inr;
        if (json.state) this.render(json.state);
      } finally {
        $("btn-w-apply").disabled = false;
      }
    });

    $("w-top-5x-row").addEventListener("click", () => {
      const sym = $("w-top-5x-sym").dataset.sym;
      if (sym) this.analyzeSymbol(sym, null, true);
    });

    $("btn-tg-pulse-now").addEventListener("click", async () => {
      $("btn-tg-pulse-now").disabled = true;
      try {
        const res = await fetch("/api/alerts/pulse-now", { method: "POST" });
        const json = await res.json();
        if (json.state) this.render(json.state);
      } finally {
        $("btn-tg-pulse-now").disabled = false;
      }
    });

    $("btn-tg-auto-toggle").addEventListener("click", async () => {
      const cur = Boolean(this.state?.daily_risk?.telegram_live_enabled ?? true);
      const res = await fetch("/api/alerts/telegram-auto", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !cur }),
      });
      const json = await res.json();
      if (json.state) this.render(json.state);
    });
  }

  async _connectStream() {
    await this.refreshState();
    const es = new EventSource("/api/stream");
    es.onmessage = (ev) => {
      try {
        const st = JSON.parse(ev.data);
        this.render(st);
      } catch {}
    };
  }

  async refreshState() {
    try {
      const res = await fetch("/api/state");
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const st = await res.json();
      this.render(st);
    } catch (err) {
      $("rb-veto-msg").textContent = `Backend sync error: ${err.message}`;
    }
  }

  async analyzeSymbol(symbol, tf = null, openChart = false) {
    const sym = String(symbol || "").replace(".NS", "").trim().toUpperCase();
    if (!sym) return;
    if (openChart && this.activeView !== "chart") {
      this._switchView("chart");
    }
    const activeTf = tf || document.querySelector(".tf-btn.active")?.dataset.tf || "5m";
    $("chart-heading").textContent = `Loading ${sym} (${activeTf}) — Chart, Entry, SL, Targets & R:R...`;
    $("chart-error-box").classList.add("hidden");
    document.querySelectorAll("#cash-switcher .idx-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.sym === sym);
    });
    try {
      const res = await fetch(`/api/analyze/${encodeURIComponent(sym)}?timeframe=${activeTf}`);
      const json = await res.json();
      if (json.state) this.render(json.state);
      if (this.activeView === "chart") this._drawFullChart();
    } catch (err) {
      $("chart-error-box").textContent = `Failed to load ${sym}: ${err.message}`;
      $("chart-error-box").classList.remove("hidden");
    }
  }

  async _triggerNewsRefresh() {
    $("btn-sync-news-top").disabled = true;
    $("btn-refresh-news").disabled = true;
    try {
      const res = await fetch("/api/news/refresh", { method: "POST" });
      const json = await res.json();
      if (json.state) this.render(json.state);
    } finally {
      $("btn-sync-news-top").disabled = false;
      $("btn-refresh-news").disabled = false;
    }
  }

  async _triggerPlanner() {
    $("btn-run-planner-top").disabled = true;
    $("btn-run-planner").disabled = true;
    $("btn-run-planner-top").textContent = "PLANNING...";
    try {
      const res = await fetch("/api/planner/run?session=MANUAL_PRE_POST", { method: "POST" });
      const json = await res.json();
      if (json.state) this.render(json.state);
    } finally {
      $("btn-run-planner-top").disabled = false;
      $("btn-run-planner").disabled = false;
      $("btn-run-planner-top").textContent = "PLAN TOP 5";
    }
  }

  async _triggerBacktest() {
    $("btn-run-backtest").disabled = true;
    $("btn-cockpit-bt").disabled = true;
    $("btn-run-backtest").textContent = "BACKTESTING...";
    try {
      const res = await fetch("/api/backtest/run", { method: "POST" });
      const json = await res.json();
      if (json.state) this.render(json.state);
    } finally {
      $("btn-run-backtest").disabled = false;
      $("btn-cockpit-bt").disabled = false;
      $("btn-run-backtest").textContent = "RUN 6–12M BACKTEST";
    }
  }

  async _validateAnalysisWithRisk() {
    const d = this.state?.analysis?.decision;
    if (!d || !d.entry) return;
    const res = await fetch("/api/risk/evaluate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        symbol: d.symbol,
        side: d.candidate_direction || "LONG",
        entry_price: d.entry,
        stop_loss: d.sl,
        target_1: d.t1,
        target_2: d.t2,
        atr: this.state?.analysis?.indicators?.atr || 5.0,
        strategy: d.strategy || "CONFLUENCE",
      }),
    });
    const json = await res.json();
    if (json.ok) {
      $("rb-veto-msg").textContent = `RISK APPROVED ${json.symbol}: ${json.qty} sh @ ₹${json.entry} · Charges ₹${json.charges_inr} · 1:R trailing guard active`;
      $("rb-veto-msg").className = "rb-veto-text green";
    } else if (json.error) {
      $("rb-veto-msg").textContent = `VETO: ${json.error}`;
      $("rb-veto-msg").className = "rb-veto-text red";
    }
  }

  _setOrderSide(side) {
    this.orderSide = side;
    $("btn-side-buy").classList.toggle("active", side === "BUY");
    $("btn-side-sell").classList.toggle("active", side === "SELL");
    const btn = $("btn-submit-order");
    btn.className = `place-order-btn ${side === "BUY" ? "buy" : "sell"}`;
    btn.textContent = `VALIDATE ${side === "BUY" ? "LONG" : "SHORT"} WITH RISK AGENT`;
    if (this.selectedStock) {
      const s = this.selectedStock;
      const atr = Math.max(0.5, Number(s.atr_14 || s.ltp * 0.015));
      if (side === "BUY") {
        $("ord-sl").value = (s.ltp - atr).toFixed(2);
        $("ord-tgt").value = (s.ltp + 2.1 * atr).toFixed(2);
      } else {
        $("ord-sl").value = (s.ltp + atr).toFixed(2);
        $("ord-tgt").value = Math.max(0.5, s.ltp - 2.1 * atr).toFixed(2);
      }
    }
    this._updateOrderPreview();
  }

  _selectStock(stock, side = null) {
    if (!stock) return;
    this.selectedStock = stock;
    $("ord-symbol").value = stock.symbol;
    $("ord-price").value = stock.ltp.toFixed(2);
    const atr = Math.max(0.5, Number(stock.atr_14 || stock.ltp * 0.015));
    const riskBudget = Number(this.state?.daily_risk?.risk_budget_per_trade_inr || 1000);
    const cap = Number(this.state?.daily_risk?.available_capital_inr || 100000);
    const safeQty = Math.max(1, Math.min(Math.floor(riskBudget / atr), Math.floor(cap / Math.max(1, stock.ltp))));
    $("ord-qty").value = safeQty;

    $("ord-hud-sym").textContent = `${stock.symbol} · ${String(stock.name || stock.symbol).toUpperCase()}`;
    const setupEl = $("ord-hud-setup");
    setupEl.textContent = stock.setup || "NSE CASH";
    setupEl.className = `badge ${stock.bias === "BULLISH" ? "badge-green" : stock.bias === "BEARISH" ? "badge-red" : "badge-cyan"}`;

    $("ord-hud-ltp").textContent = fmtINR(stock.ltp);
    const chgEl = $("ord-hud-chg");
    chgEl.textContent = `${stock.change >= 0 ? "+" : ""}${Number(stock.change || 0).toFixed(2)} (${fmtPct(stock.pct_change)})`;
    chgEl.className = `sh-chg ${stock.pct_change >= 0 ? "green" : "red"}`;

    $("ord-hud-low").textContent = `LOW ${fmtINR(stock.day_low)}`;
    $("ord-hud-exphi").textContent = `EXP HI ${fmtINR(stock.expected_high)}`;
    $("ord-hud-rangebar").style.width = `${Math.max(5, Math.min(100, Number(stock.range_pos || 50)))}%`;

    $("ord-hud-open").textContent = fmtINR(stock.day_open);
    $("ord-hud-r1").textContent = fmtINR(stock.r1);
    $("ord-hud-s1").textContent = fmtINR(stock.s1);
    $("ord-hud-atr").textContent = Number(stock.atr_14 || 0).toFixed(2);
    $("ord-hud-rsi").textContent = Number(stock.rsi_14 || 0).toFixed(1);
    $("ord-hud-vol").textContent = `${Number(stock.vol_surge || 0).toFixed(2)}x`;

    this._setOrderSide(side || (stock.bias === "BEARISH" ? "SELL" : "BUY"));
    this._renderScannerTable(this.state?.scanner || {});
  }

  _updateOrderPreview() {
    const qty = Math.max(1, Number($("ord-qty").value) || 1);
    const px = Number($("ord-price").value) || 0;
    const sl = Number($("ord-sl").value) || 0;
    const tgt = Number($("ord-tgt").value) || 0;
    if (px <= 0) {
      $("ord-req-margin").textContent = "—";
      $("ord-est-fees").textContent = "—";
      $("ord-max-risk").textContent = "—";
      $("ord-rr").textContent = "—";
      return;
    }
    const notional = qty * px;
    const estFees = Math.min(40, notional * 0.0006) + notional * 0.00032;
    const riskSh = Math.abs(px - sl);
    const rewSh = Math.abs(tgt - px);
    const maxRisk = qty * riskSh;
    const rr = riskSh > 0.05 ? (rewSh / riskSh).toFixed(2) : "0.00";

    $("ord-req-margin").textContent = fmtINR(notional);
    $("ord-est-fees").textContent = fmtINR(estFees);
    $("ord-max-risk").textContent = fmtINR(maxRisk);
    $("ord-rr").textContent = `1:${rr}`;
  }

  async _validateDeskSetup() {
    const toast = $("order-toast");
    const payload = {
      symbol: $("ord-symbol").value.trim().toUpperCase(),
      side: this.orderSide,
      requested_qty: Number($("ord-qty").value),
      price: Number($("ord-price").value),
      stop_loss: Number($("ord-sl").value),
      target_1: Number($("ord-tgt").value),
      atr: this.selectedStock?.atr_14 || undefined,
      strategy: "MANUAL_RISK_CHECK",
    };
    try {
      const res = await fetch("/api/risk/evaluate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const json = await res.json();
      if (json.ok) {
        toast.className = "order-toast green";
        toast.textContent = `APPROVED SETUP: ${json.side} ${json.qty} ${json.symbol} @ ₹${json.entry} (Charges ₹${json.charges_inr} · R:R 1:${json.evaluation?.rr || "—"})`;
      } else {
        toast.className = "order-toast red";
        toast.textContent = `VETOED: ${json.error || "Risk Agent rejected setup"}`;
      }
    } catch (err) {
      toast.className = "order-toast red";
      toast.textContent = `Network error: ${err.message}`;
    }
  }

  render(state) {
    this.state = state;
    const analysis = state.analysis || {};
    const decision = analysis.decision || {};
    const ind = analysis.indicators || {};
    const risk = state.daily_risk || {};
    const rb = state.risk_banner || {};
    const scanner = state.scanner || {};
    const activeSym = analysis.symbol || state.active_symbol || "RELIANCE";

    // Auto-updating Top Trending/Upcoming Intraday Stocks Switcher
    this._renderTrendingSwitcher(state.trending_picks || (scanner.stocks || []).slice(0, 6), activeSym);

    $("ord-live-note").textContent =
      "Live Risk Agent sizing & cost validation against real NSE prices. No auto-execution.";

    // Single Source of Truth Top KPIs
    const qRow = (scanner.stocks || []).find((s) => s.symbol === activeSym);
    const ltpVal = ind.ltp || qRow?.ltp || null;
    $("hdr-ltp").textContent = ltpVal ? fmtINR(ltpVal) : "—";
    const chgEl = $("hdr-ltp-chg");
    chgEl.textContent = qRow ? `${activeSym} ${fmtPct(qRow.pct_change)}` : `${activeSym} LTP`;
    chgEl.className = `kpi-lbl ${qRow ? (qRow.pct_change >= 0 ? "green" : "red") : ""}`;

    $("hdr-relvol").textContent = ind.rel_volume ? `${ind.rel_volume}x` : (qRow?.vol_surge ? `${qRow.vol_surge}x` : "—");
    $("hdr-conf").textContent = decision.agreeing_factors !== undefined ? `${decision.agreeing_factors}/6 · ${analysis.confidence ?? 0}%` : "—";
    $("hdr-risk-cap").textContent = risk.risk_budget_per_trade_inr ? fmtINR(risk.risk_budget_per_trade_inr).replace(".00", "") : "—";
    $("hdr-winrate").textContent = risk.win_rate_pct !== null && risk.win_rate_pct !== undefined ? `${risk.win_rate_pct}%` : "—";

    const istClock = (state.updated_ist || "--").split(" ").slice(1).join(" ") || "--:--:-- IST";
    $("hdr-clock").textContent = istClock;
    const livePill = $("live-pill");
    livePill.className = `live-pill ${rb.daily_locked ? "locked" : ""}`;
    livePill.innerHTML = `<span class="pulse-dot"></span> ${rb.daily_locked ? "LOCKED" : "REAL DATA"}`;

    // Persistent Top Risk Banner
    this._renderRiskBanner(rb);
    // Adapter Health Badges
    this._renderAdapterHealth(state.adapters_health || {});
    // Ticker Strip
    this._renderTicker(scanner.stocks || [], state.news || [], analysis);
    // 3D Watchlist Topology
    this.shell3d.updateTopology(state.topology_3d || []);
    // Capital & Risk Budget Card
    this._renderWallet(risk, state.daily_picks || []);
    // Confluence Mini + Decision Card + Charts
    this._renderDecisionViews(analysis, decision, ind, risk);
    // Planner Mini & Full
    this._renderPlanner(state.watchlist || {});
    // Scanner + Stock HUD
    this._renderScannerTable(scanner);
    if (!this.selectedStock && (scanner.stocks || []).length) {
      const match = scanner.stocks.find((x) => x.symbol === activeSym) || scanner.stocks[0];
      this._selectStock(match, match.bias === "BEARISH" ? "SELL" : "BUY");
    }
    // Live Confluence Signals & Scanner Triggers (Bezier Anchor List)
    this._renderCockpitTrades(decision, state.journal || [], scanner.stocks || []);
    // Key Levels & Trailing Rules Card
    this._renderSetupLevelsAndRules(analysis, decision, ind, risk);
    // News List
    this._renderNewsList(state.news || []);
    // Backtest Scoreboard & Journal
    this._renderScoreboardAndJournal(state.scoreboard || [], state.agent_accuracy || {}, state.journal || []);
    // Alerts & AI Assistant Picks
    this._renderAlerts(state.alerts || [], state.alert_channels || {});
    if ($("ai-engine-badge")) {
      $("ai-engine-badge").textContent = state.gemini_enabled ? "GEMINI + QUANT" : "QUANT ENGINE";
    }
    if (!this.aiHasCustomQuery && Array.isArray(state.daily_picks)) {
      this._renderAssistantPicks(state.daily_picks);
    }
    // Logs & Status Strip & Agents Directory
    this._renderCockpitLogs(state.agent_logs || []);
    this._renderFullLogs(state.agent_logs || []);
    this._renderAgentStatusStrip(state.agent_status || []);
    this._renderAgentsDirectory(state.agents_directory || [], state.agent_logs || []);

    // Footer Live Telemetry
    $("ftr-pnl").textContent = `LIVE FEED · ${activeSym} ${decision.agreeing_factors ?? "—"}/6 (${analysis.confidence ?? 0}%) · ${state.updated_ist || ""}`;
    $("ftr-pnl").className = "cyan";

    if (this.activeView === "cockpit" || this.activeView === "signals") this._renderCockpitCanvases(state);
    if (this.activeView === "chart") this._drawFullChart();
    if (this.activeView === "prochart") this._drawProChart();
  }

  _renderRiskBanner(rb) {
    const banner = $("risk-banner");
    const badge = $("rb-window-badge");
    const statusMap = {
      DAILY_LOSS_LOCKED: ["DAILY LOSS LOCKED", "badge-red", "banner-locked"],
      FORCE_EXIT_1510: ["15:10 FORCE EXIT ALERT", "badge-red", "banner-locked"],
      OPENING_5M_BLOCK: ["09:15–09:20 BLOCKED", "badge-amber", "banner-warn"],
      POST_1445_BLOCK: ["POST-14:45 BLOCKED", "badge-amber", "banner-warn"],
      ACTIVE_INTRADAY: ["WINDOW ACTIVE", "badge-green", ""],
      MARKET_CLOSED: ["MARKET CLOSED · REAL DATA", "badge-cyan", ""],
    };
    const [txt, bCls, wrapCls] = statusMap[rb.window_status] || ["ACTIVE", "badge-cyan", ""];
    badge.textContent = txt;
    badge.className = `badge ${bCls}`;
    banner.className = `risk-banner ${wrapCls || (rb.active_vetoes?.length ? "banner-warn" : "")}`;

    $("rb-max-risk").textContent = `${rb.max_risk_per_trade_pct ?? 1}% (${fmtINR(rb.risk_budget_per_trade_inr ?? 1000).replace(".00", "")})`;
    $("rb-trades").textContent = `${rb.trades_today ?? 0}/${rb.max_trades_per_day ?? 3}`;
    const pnlEl = $("rb-pnl");
    pnlEl.textContent = fmtINR(rb.daily_realized_pnl_inr ?? 0, true);
    pnlEl.className = (rb.daily_realized_pnl_inr ?? 0) >= 0 ? "green" : "red";
    $("rb-loss-cap").textContent = `(CAP ${fmtINR(rb.daily_loss_cap_inr ?? -2500).replace(".00", "")})`;

    const vetoes = rb.active_vetoes || [];
    $("rb-veto-msg").textContent = vetoes.length
      ? `ACTIVE VETO: ${vetoes[0]}`
      : "Risk Gate OK · Anti-chasing <=2.5 ATR · Costs <=10% profit · Trailing SL: BE at +1R, 1.5x ATR trail";
    $("rb-veto-msg").className = `rb-veto-text ${vetoes.length ? "red" : ""}`;
  }

  _renderAdapterHealth(health) {
    const mapBadge = (elId, label, info) => {
      const el = $(elId);
      if (!el || !info) return;
      const st = info.status || "IDLE";
      el.textContent = `${label}: ${st}`;
      el.className = `badge ${st === "OK" ? "badge-green" : st === "ERROR" ? "badge-red" : "badge-amber"}`;
      if (info.error) el.title = info.error;
    };
    mapBadge("adp-yf", "YF", health.yfinance);
    mapBadge("adp-rss", "RSS", health.rss);
    mapBadge("adp-nse", "NSE/BSE", health.scraper);
  }

  _renderTicker(stocks, news, analysis) {
    const movers = (stocks || []).slice(0, 4).map(
      (s) => `${s.symbol} ₹${s.ltp.toFixed(2)} (${fmtPct(s.pct_change)} · VOL ${s.vol_surge}x · ATR ${s.atr_14})`
    );
    const dec = analysis?.decision;
    if (dec?.symbol) {
      movers.unshift(`${dec.symbol} ${dec.signal_active ? `${dec.direction} TRIGGERED` : "WAIT"} ${dec.agreeing_factors}/6 (${analysis.confidence}%)`);
    }
    const headlines = (news || []).slice(0, 3).map((n) => `[${n.sentiment}] ${n.title}`);
    const joined = [...movers, ...headlines].join("   •   ");
    if (joined) $("ticker-content").textContent = `${joined}   •   ${joined}`;
  }

  _renderWallet(risk, dailyPicks = []) {
    const budget = risk.risk_budget_per_trade_inr ?? 1000;
    const cap = risk.capital_inr ?? 100000;
    const lev = risk.leverage_x ?? 5;
    const bp = risk.buying_power_inr ?? (cap * lev);

    $("wallet-mode-label").textContent = `NSE EQ · ${Math.round(lev)}X ${lev > 1 ? "MIS" : "CASH"}`;
    const pnlEl = $("wallet-pnl");
    pnlEl.textContent = fmtINR(budget);
    pnlEl.className = "pnl-value cyan";
    $("w-buying-power").textContent = fmtINR(bp).replace(".00", "");

    if (document.activeElement !== $("w-cap-input")) $("w-cap-input").value = Math.round(cap);
    if (document.activeElement !== $("w-lev-select")) $("w-lev-select").value = String(Math.round(lev));
    if ($("ai-capital-input") && document.activeElement !== $("ai-capital-input") && !this.aiHasCustomQuery) {
      $("ai-capital-input").value = Math.round(cap);
    }

    const best5x = [...(dailyPicks || [])].sort((a, b) => (b.est_profit_5x_inr || 0) - (a.est_profit_5x_inr || 0))[0];
    const symEl = $("w-top-5x-sym");
    if (best5x) {
      symEl.dataset.sym = best5x.symbol;
      const aiTxt = best5x.ml_prob ? ` · AI ${best5x.ml_prob}%` : "";
      symEl.textContent = `${best5x.symbol} ₹${best5x.ltp} ${best5x.direction} · ${best5x.qty_5x || best5x.qty} sh (+₹${Math.round(best5x.est_profit_5x_inr || 0)})${aiTxt}`;
      symEl.className = best5x.direction === "SELL" ? "red" : "green";
    } else {
      symEl.textContent = "SCANNING <=₹500...";
      symEl.className = "cyan";
    }

    const tgAutoBtn = $("btn-tg-auto-toggle");
    if (tgAutoBtn) {
      const tgOn = Boolean(risk.telegram_live_enabled ?? true);
      tgAutoBtn.textContent = `AUTO 5M TG+NTFY: ${tgOn ? "ON" : "PAUSED"}`;
      tgAutoBtn.className = `mini-btn ${tgOn ? "accent" : ""}`;
    }

    $("w-capital").textContent = fmtINR(cap).replace(".00", "");
    $("w-used").textContent = fmtINR(risk.daily_loss_cap_inr ?? -2500).replace(".00", "");
    $("w-trades").textContent = `${risk.trades_today ?? 0}/${risk.max_trades_per_day ?? 3}`;
    $("w-winrate").textContent = risk.win_rate_pct !== null && risk.win_rate_pct !== undefined ? `${risk.win_rate_pct}%` : "—";
    $("w-wl").textContent = `${risk.wins ?? 0} / ${risk.losses ?? 0}`;
    $("w-mtm").textContent = String(risk.signals_total ?? 0);
  }

  _renderDecisionViews(analysis, d, ind, risk) {
    const sym = analysis.symbol || "RELIANCE";
    const tf = analysis.timeframe || "5m";
    $("chart-heading").textContent = `${sym} · ${tf} INTRADAY CASH CHART + VWAP + SMC + PATTERNS`;
    if (analysis.error) {
      $("chart-error-box").textContent = analysis.error;
      $("chart-error-box").classList.remove("hidden");
    } else {
      $("chart-error-box").classList.add("hidden");
    }

    // Indicator Strip (includes MA 20/200 posture, Fibonacci Golden Ratio zone & Market Phase ETA)
    const vp = ind.volume_profile || {};
    const ma = analysis.ma20_200 || ind.ma20_200 || {};
    const fib = analysis.fibonacci || ind.fibonacci || {};
    const ph = analysis.market_phase || ind.market_phase || {};
    const maTxt = ma.available
      ? `MA20 ₹${ma.ma20} (${ma.ma20_posture}) / MA200 ₹${ma.ma200} (${ma.ma200_posture}) · ${ma.posture_valid ? "VALID" : "STEEP"}`
      : (ind.ma20 ? `MA20 ₹${ind.ma20}` : "Warming <200 bars");
    const fibTxt = fib.levels
      ? `${fib.nearest_level} ₹${fib.nearest_price} (GP ₹${fib.golden_pocket?.[0]}–${fib.golden_pocket?.[1]})`
      : "—";
    const phTxt = ph.expected_change
      ? `${ph.expected_change} · ${ph.expected_time_ist || "Live"}`
      : "—";
    $("indicator-strip").innerHTML = ind.ltp
      ? `
        <span>LTP: <strong>₹${ind.ltp}</strong></span>
        <span>VWAP: <strong>₹${ind.vwap}</strong></span>
        <span>MA 20/200: <strong>${esc(maTxt)}</strong></span>
        <span>FIB 0.618: <strong>${esc(fibTxt)}</strong></span>
        <span>PHASE: <strong>${esc(phTxt)}</strong></span>
        <span>RSI(14): <strong>${ind.rsi}</strong></span>
        <span>ATR(14): <strong>₹${ind.atr}</strong></span>
        <span>RelVol: <strong>${ind.rel_volume}x</strong></span>
        <span>POC/VA: <strong>₹${vp.poc || 0} / ${vp.val || 0}–${vp.vah || 0}</strong></span>`
      : `<span>Indicator data unavailable for ${esc(sym)}</span>`;

    // Cockpit Confluence Mini Card
    $("conf-card-title").textContent = `CONFLUENCE (${sym})`;
    const active = Boolean(d.signal_active);
    const hasVetoes = (d.risk_vetoes || []).length > 0;
    const badgeTxt = active
      ? `${d.direction} SIGNAL`
      : d.strategy_disabled
      ? "BT DISABLED"
      : hasVetoes
      ? "RISK VETOED"
      : "WAIT (<4/6)";
    const badgeCls = active ? "badge-green" : hasVetoes || d.strategy_disabled ? "badge-red" : "badge-amber";
    $("conf-status-badge").textContent = badgeTxt;
    $("conf-status-badge").className = `badge ${badgeCls}`;
    $("sig-status-badge").textContent = badgeTxt;
    $("sig-status-badge").className = `badge ${badgeCls}`;

    $("c-agree").textContent = d.agreeing_factors !== undefined ? `${d.agreeing_factors}/6` : "—";
    $("c-score").textContent = analysis.confidence !== undefined ? `${analysis.confidence}/100` : "—";
    $("c-rr").textContent = d.rr ? `1:${d.rr}` : "—";
    $("c-cost").textContent = d.cost_pct_of_profit !== undefined ? `${d.cost_pct_of_profit}%` : "—";

    // Cockpit Tech + SMC mini readouts
    $("tm-vwap").textContent = ind.vwap ? `₹${ind.vwap}` : "—";
    $("tm-rsi").textContent = ind.rsi ? String(ind.rsi) : "—";
    $("tm-atr").textContent = ind.atr ? `₹${ind.atr}` : "—";
    const scores = d.agent_scores || {};
    $("tech-mini-bias").textContent = `${scores.technical ?? "—"}/100`;
    $("smc-mini-bias").textContent = `${scores.smc ?? "—"}/100`;
    $("sp-pat-cnt").textContent = String((analysis.patterns || []).length);
    $("sp-smc-cnt").textContent = String((analysis.smc_zones || []).length);
    $("sp-orb").textContent = ind.orb_high ? `${ind.orb_low}–${ind.orb_high}` : "—";
    $("sp-poc").textContent = vp.poc ? `₹${vp.poc}` : "—";

    // Cockpit & Chart Trade Ticket
    $("ct-entry").textContent = d.entry ? fmtINR(d.entry) : "—";
    $("ct-sl").textContent = d.sl ? fmtINR(d.sl) : "—";
    $("ct-t1").textContent = d.t1 ? fmtINR(d.t1) : "—";
    $("ct-qty").textContent = d.qty_shares ? `${d.qty_shares} sh` : "—";
    $("btn-cockpit-paper").disabled = false;
    $("btn-log-paper").disabled = !d.entry;

    $("sig-dir").textContent = active ? d.direction : (d.candidate_direction ? `${d.candidate_direction} (SETUP)` : "—");
    $("sig-dir").className = `sub-v ${d.candidate_direction === "LONG" ? "green" : d.candidate_direction === "SHORT" ? "red" : ""}`;
    $("sig-conf").textContent = analysis.confidence !== undefined ? `${analysis.confidence}%` : "—";
    $("sig-entry").textContent = d.entry ? fmtINR(d.entry) : "—";
    $("sig-sl").textContent = d.sl ? fmtINR(d.sl) : "—";
    $("sig-t1").textContent = d.t1 ? fmtINR(d.t1) : "—";
    $("sig-t2").textContent = d.t2 ? fmtINR(d.t2) : "—";
    $("sig-rr").textContent = d.rr ? `1:${d.rr} · ${d.qty_shares || 0} sh` : "—";
    $("sig-agree").textContent = `${d.agreeing_factors ?? 0}/6 (${analysis.confidence ?? 0}%)`;
    $("sig-cost").textContent = d.brokerage_taxes_inr != null ? `₹${d.brokerage_taxes_inr} (${d.cost_pct_of_profit}%)` : "—";
    const ml = analysis.aiml || {};
    const mlProb = ml.ml_direction ? Math.max(ml.ml_bull_prob || 50, ml.ml_bear_prob || 50) : null;
    $("sig-aiml").textContent = mlProb ? `${ml.ml_direction} ${mlProb}% (${(ml.regime || "ML").split("_")[0]})` : "—";

    const reasons = [...(analysis.reasons || []), ...((d.trailing_rules || []).slice(0, 2))];
    $("sig-reasons").innerHTML = reasons.length
      ? reasons.map((r) => `<li>${esc(r)}</li>`).join("")
      : "<li>Awaiting factor evaluation...</li>";

    // Hero 3D Overlays
    $("hud-active-stock").textContent = `${sym} · ${ind.ltp ? fmtINR(ind.ltp) : "—"}`;
    const vEl = $("hud-verdict");
    vEl.textContent = active ? `${d.direction} ${d.agreeing_factors}/6 (${analysis.confidence}%)` : `${d.agreeing_factors ?? 0}/6 WAIT`;
    vEl.className = `hud-val ${active ? (d.direction === "LONG" ? "green" : "red") : "amber"}`;
    $("hud-rel-atr").textContent = `${ind.rel_volume ?? "—"}x · ATR ₹${ind.atr ?? "—"}`;
    const rSt = $("hud-risk-state");
    rSt.textContent = d.risk_approved ? "APPROVED" : (hasVetoes ? "VETOED" : "—");
    rSt.className = `hv ${d.risk_approved ? "green" : "red"}`;
    $("hud-session-pnl").textContent = d.rr ? `1:${d.rr}` : "—";
    $("hud-session-pnl").className = `hv ${d.rr >= 2 ? "green" : "cyan"}`;

    // 8 Agent Matrix inside Chart view
    const votes = d.factor_votes || {};
    const tiles = [
      { name: "1. News Agent", score: scores.news ?? 0, sub: `Vote: ${votes.news || "NEUTRAL"}` },
      { name: "2. Planner Agent", score: this.state?.watchlist?.items?.[0]?.confidence ?? 0, sub: `${(this.state?.watchlist?.items || []).length} picks` },
      { name: "3. Technical (5/15m)", score: scores.technical ?? 0, sub: `Trend=${votes.trend || "—"}, Mom=${votes.momentum || "—"}` },
      { name: "4. Pattern Agent", score: scores.pattern ?? 0, sub: `${(analysis.patterns || []).length} active patterns` },
      { name: "5. SMC Agent", score: scores.smc ?? 0, sub: `${(analysis.smc_zones || []).length} SMC zones` },
      { name: "6. Risk [VETO]", score: scores.risk ?? 0, sub: d.risk_approved ? "APPROVED (<=1%)" : "VETO ACTIVE" },
      { name: "7. Confluence", score: analysis.confidence ?? 0, sub: `${d.agreeing_factors ?? 0}/6 (${d.weighted_score || 0} pts)` },
      { name: "8. Backtest Guard", score: (this.state?.scoreboard?.length ? 80 : 0), sub: d.strategy_disabled ? "Strategy Auto-Disabled" : "Evaluated" },
    ];
    $("agent-matrix").innerHTML = tiles
      .map(
        (t) => `
      <div class="agent-tile">
        <div class="agent-top"><span>${esc(t.name)}</span><span>${t.score}/100</span></div>
        <div class="conf-bar-track"><div class="conf-bar-fill" style="width:${t.score}%"></div></div>
        <div class="agent-sum">${esc(t.sub)}</div>
      </div>`
      )
      .join("");
  }

  _renderPlanner(wl) {
    const items = wl.items || [];
    $("planner-mini-session").textContent = wl.plan_session || "PENDING";
    $("wl-meta").textContent = `${wl.plan_session || "NONE"} (${wl.created_ist || "—"})`;

    if (items.length) {
      const topValid = items.find((x) => x.gap_status !== "INVALIDATED_GAP") || items[0];
      $("hud-top-plan").textContent = `#${topValid.rank} ${topValid.symbol} (${topValid.bias} 1:${topValid.risk_reward})`;
    } else {
      $("hud-top-plan").textContent = "Run Planner";
    }

    const cues = wl.global_cues || {};
    $("wl-global-cues").textContent = Object.keys(cues).length
      ? `Global Cues: ${Object.entries(cues).map(([k, v]) => `${k} ${v.pct >= 0 ? "+" : ""}${v.pct}%`).join(" · ")}`
      : "Global Cues: Click PLAN to pull GIFT Nifty, S&P 500, Nasdaq, Crude & USD/INR.";

    // Cockpit Top-5 Mini List
    $("mini-planner-list").innerHTML = items.length
      ? items
          .map((w) => {
            const gCls = w.gap_status === "VALID_0915" ? "badge-green" : w.gap_status === "INVALIDATED_GAP" ? "badge-red" : "badge-amber";
            const gLbl = w.gap_status === "VALID_0915" ? "VALID 09:15" : w.gap_status === "INVALIDATED_GAP" ? "GAP INV" : "PEND 09:15";
            return `
          <div class="mp-row" data-pick="${esc(w.symbol)}">
            <strong>#${w.rank} ${esc(w.symbol)}</strong>
            <span class="${w.bias === "LONG" ? "green" : "red"}">${w.bias} 1:${w.risk_reward}</span>
            <span class="mono-id">₹${w.entry_zone_low}–${w.entry_zone_high} (${w.position_size_shares}sh)</span>
            <span class="badge ${gCls}">${gLbl}</span>
          </div>`;
          })
          .join("")
      : `<div class="empty-msg">No watchlist generated yet.</div>`;

    $("mini-planner-list").querySelectorAll("[data-pick]").forEach((el) => {
      el.addEventListener("click", () => this.analyzeSymbol(el.dataset.pick, null, true));
    });

    // Desk Full Planner Table
    $("watchlist-tbody").innerHTML = items.length
      ? items
          .map((w) => {
            const gCls = w.gap_status === "VALID_0915" ? "badge-green" : w.gap_status === "INVALIDATED_GAP" ? "badge-red" : "badge-amber";
            return `
          <tr data-pick="${esc(w.symbol)}" title="${esc(w.invalidation)} | ${esc(w.gap_note || "")}">
            <td><span class="sym-main">#${w.rank} ${esc(w.symbol)}</span><span class="sym-sub">${esc(w.sector)} · ${esc((w.news_tags || []).join(", "))}</span></td>
            <td class="${w.bias === "LONG" ? "green" : "red"}"><strong>${esc(w.bias)}</strong></td>
            <td>₹${w.entry_zone_low}–₹${w.entry_zone_high}</td>
            <td class="num red">₹${w.stop_loss}</td>
            <td class="num green">₹${w.target_1} / ${w.target_2}</td>
            <td class="num">1:${w.risk_reward} · ${w.position_size_shares}sh</td>
            <td class="num"><strong>${w.confidence}%</strong></td>
            <td><span class="badge ${gCls}">${esc(w.gap_status || "PENDING_0915")}</span></td>
          </tr>`;
          })
          .join("")
      : `<tr><td colspan="8" class="pos-empty">No ranked setups yet. Click PLAN to rank top 5 cash equities (R:R &ge; 1:2).</td></tr>`;

    $("watchlist-tbody").querySelectorAll("[data-pick]").forEach((row) => {
      row.addEventListener("click", () => {
        const sym = row.dataset.pick;
        this.analyzeSymbol(sym);
        const stRow = (this.state?.scanner?.stocks || []).find((s) => s.symbol === sym);
        if (stRow) this._selectStock(stRow);
      });
    });
  }

  _renderScannerTable(scanner) {
    const stocks = scanner.stocks || [];
    $("scanner-ts").textContent = scanner.error
      ? `ERROR: ${scanner.error}`
      : (scanner.updated_ist ? `LIVE · ${scanner.updated_ist}` : "SYNCING...");

    const tbody = $("scanner-tbody");
    if (scanner.error && !stocks.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="pos-empty red">${esc(scanner.error)}</td></tr>`;
      return;
    }

    let list = [...stocks];
    if (this.scannerFilter === "UNDER250") list = list.filter((s) => s.ltp <= 250);
    else if (this.scannerFilter === "UNDER500") list = list.filter((s) => s.ltp <= 500);
    else if (this.scannerFilter === "UPCOMING") list = list.filter((s) => s.is_upcoming || (s.vol_surge >= 1.15 && s.upside_pct >= 1.0));
    else if (this.scannerFilter === "GAINERS") list = list.filter((s) => s.pct_change > 0).sort((a, b) => b.pct_change - a.pct_change);

    tbody.innerHTML = list.length
      ? list
          .map((s) => {
            const chgCls = s.pct_change >= 0 ? "green" : "red";
            const setupCls = s.setup.includes("BREAKOUT") || s.setup.includes("MOMENTUM")
              ? "setup-bull" : s.setup.includes("UPCOMING") ? "setup-up" : s.setup.includes("SHORT") || s.setup.includes("WEAK") ? "setup-bear" : "setup-neu";
            const isSel = this.selectedStock && this.selectedStock.symbol === s.symbol ? "selected" : "";
            return `
          <tr class="${isSel}" data-sym="${esc(s.symbol)}">
            <td><div class="sym-cell"><span class="sym-main">${esc(s.symbol)}</span><span class="sym-sub">${esc(s.sector)} · Score ${s.priority_score}</span></div></td>
            <td class="num"><strong>₹${s.ltp.toFixed(2)}</strong></td>
            <td class="num ${chgCls}"><strong>${fmtPct(s.pct_change)}</strong></td>
            <td class="num cyan">${s.vol_surge.toFixed(2)}x</td>
            <td class="num amber">₹${s.expected_high.toFixed(2)}</td>
            <td class="num red">₹${s.stop_loss.toFixed(2)}</td>
            <td><span class="setup-pill ${setupCls}">${esc(s.setup)}</span></td>
            <td class="act">
              <button type="button" class="row-act-btn buy" data-act="BUY">B</button>
              <button type="button" class="row-act-btn sell" data-act="SELL">S</button>
            </td>
          </tr>`;
          })
          .join("")
      : `<tr><td colspan="8" class="pos-empty">No stocks match current filter.</td></tr>`;

    tbody.querySelectorAll("tr[data-sym]").forEach((row) => {
      row.addEventListener("click", (e) => {
        const btn = e.target.closest("button");
        const stock = stocks.find((x) => x.symbol === row.dataset.sym);
        if (!stock) return;
        this._selectStock(stock, btn ? btn.dataset.act : null);
        this.analyzeSymbol(stock.symbol);
      });
    });
  }

  _renderCockpitTrades(decision, journal, stocks) {
    const rows = [];
    if (decision?.symbol && decision?.entry) {
      rows.push({
        pill: decision.signal_active ? `${decision.direction} SIG` : "CANDIDATE",
        tone: decision.signal_active ? (decision.direction === "LONG" ? "green" : "red") : "cyan",
        title: `${decision.symbol} · ${decision.strategy || "CONFLUENCE"}`,
        detail: `${decision.agreeing_factors}/6 Agree · R:R 1:${decision.rr} · Costs ${decision.cost_pct_of_profit}%`,
        px: fmtINR(decision.entry),
        sub: `${decision.qty_shares || 0} sh`,
      });
    }
    (journal || []).slice(0, 3).forEach((j) => {
      rows.push({
        pill: `${j.direction} LOG`,
        tone: j.direction === "LONG" ? "green" : "red",
        title: `${j.symbol} · ${j.strategy || "CONFLUENCE"}`,
        detail: `SL ₹${j.stop_loss} · T1 ₹${j.target_1} · R:R 1:${j.risk_reward}`,
        px: fmtINR(j.entry_price),
        sub: `${j.confidence ?? 0}% CONF`,
      });
    });
    if (rows.length < 4) {
      (stocks || []).slice(0, 4).forEach((s) => {
        if (rows.length >= 4) return;
        rows.push({
          pill: s.pct_change >= 0 ? "SCAN BULL" : "SCAN BEAR",
          tone: s.pct_change >= 0 ? "green" : "red",
          title: `${s.symbol} · ${s.setup || "NSE CASH"}`,
          detail: `RelVol ${Number(s.vol_surge || 0).toFixed(2)}x · ATR ₹${s.atr_14 ?? 0} · RSI ${s.rsi_14 ?? 50}`,
          px: fmtINR(s.ltp),
          sub: fmtPct(s.pct_change),
        });
      });
    }

    $("live-trades-list").innerHTML = rows.length
      ? rows
          .map(
            (r) => `
        <div class="trade-row tone-${r.tone}" data-tone="${r.tone}">
          <span class="trade-pill pill-${r.tone}">${esc(r.pill)}</span>
          <div class="trade-main">
            <span class="trade-contract">${esc(r.title)}</span>
            <span class="trade-detail">${esc(r.detail)}</span>
          </div>
          <div class="trade-right">
            <div class="trade-px">${esc(r.px)}</div>
            <div class="trade-amt">${esc(r.sub)}</div>
          </div>
        </div>`
          )
          .join("")
      : `<div class="empty-msg">Waiting for live NSE cash confluence signals...</div>`;
  }

  _renderSetupLevelsAndRules(analysis, decision, ind, risk) {
    $("ord-avail-margin").textContent = `CAPITAL: ${fmtINR(risk.capital_inr ?? 100000).replace(".00", "")}`;
    const hdrEl = $("pos-total-mtm");
    const sym = analysis.symbol || "RELIANCE";
    hdrEl.textContent = `${sym} ATR: ₹${ind.atr ?? "—"}`;
    hdrEl.className = "mono-id cyan";

    const listEl = $("positions-list");
    const cards = [];
    if (decision?.trailing_rules?.length) {
      decision.trailing_rules.forEach((rule, idx) => {
        cards.push(`
        <div class="pos-row">
          <div>
            <strong>TRAILING RULE #${idx + 1}</strong>
            <span class="badge badge-cyan">RISK GUARD</span>
            <div class="mono-id">${esc(rule)}</div>
          </div>
          <div class="cyan"><strong>${decision.rr ? `1:${decision.rr}` : "—"}</strong></div>
          <div><span class="badge badge-green">LIVE</span></div>
        </div>`);
      });
    }
    if (ind?.ltp) {
      const vp = ind.volume_profile || {};
      cards.push(`
      <div class="pos-row">
        <div>
          <strong>${esc(sym)} KEY LEVELS</strong>
          <span class="badge badge-amber">CPR + ORB + POC</span>
          <div class="mono-id">VWAP ₹${ind.vwap ?? "—"} · ORB ₹${ind.orb_low ?? "—"}–₹${ind.orb_high ?? "—"} · POC ₹${vp.poc ?? "—"}</div>
        </div>
        <div class="green"><strong>PDH ₹${ind.pdh ?? "—"}</strong><div>PDL ₹${ind.pdl ?? "—"}</div></div>
        <div><span class="badge badge-cyan">${esc(analysis.timeframe || "5m")}</span></div>
      </div>`);
    }
    (analysis.smc_zones || []).slice(0, 3).forEach((z) => {
      cards.push(`
      <div class="pos-row">
        <div>
          <strong>${esc(z.kind)} · ${esc(z.label)}</strong>
          <span class="badge ${z.direction === "BULLISH" ? "badge-green" : "badge-red"}">${esc(z.direction)}</span>
          <div class="mono-id">Zone ₹${z.low} – ₹${z.high}</div>
        </div>
        <div class="${z.direction === "BULLISH" ? "green" : "red"}"><strong>SMC</strong></div>
        <div><span class="badge badge-violet">CHARTED</span></div>
      </div>`);
    });

    listEl.innerHTML = cards.length
      ? cards.join("")
      : `<div class="pos-empty">Select a stock to inspect trailing SL rules &amp; real SMC levels.</div>`;
  }

  _renderNewsList(news) {
    const q = $("news-filter-input").value.trim().toUpperCase();
    let list = news || [];
    if (this.newsFilter === "BULLISH") list = list.filter((n) => n.sentiment === "BULLISH");
    else if (this.newsFilter === "BEARISH") list = list.filter((n) => n.sentiment === "BEARISH");
    else if (this.newsFilter === "MACRO") {
      list = list.filter((n) => n.event_type === "global_cue" || (n.tickers || []).includes("MARKET") || n.event_type === "sebi_action");
    }
    if (q) {
      list = list.filter(
        (n) =>
          n.title.toUpperCase().includes(q) ||
          n.event_type.toUpperCase().includes(q) ||
          (n.tickers || []).some((t) => t.toUpperCase().includes(q))
      );
    }

    $("live-news-list").innerHTML = list.length
      ? list
          .map((n) => {
            const tone = n.sentiment === "BULLISH" ? "green" : n.sentiment === "BEARISH" ? "red" : "cyan";
            const tkrs = (n.tickers || []).map((t) => `<button type="button" class="news-tkr-btn" data-tkr="${esc(t)}">${esc(t)}</button>`).join("");
            return `
          <article class="news-item n-${tone}">
            <div class="news-meta">
              <span><strong>${esc(n.source)}</strong> · ${esc(n.published_ist)}</span>
              <span>
                <span class="badge badge-${tone}">${esc(n.sentiment)} · STR ${n.strength}/5</span>
              </span>
            </div>
            <a class="news-title" href="${esc(n.link || "#")}" target="_blank" rel="noopener noreferrer">${esc(n.title)}</a>
            <div class="news-reason">${esc(n.reason)}</div>
            <div class="news-tickers">${tkrs}<span class="badge badge-amber">${esc(n.event_type)}</span></div>
          </article>`;
          })
          .join("")
      : `<div class="pos-empty">No matching RSS or NSE/BSE corporate news items.</div>`;

    $("live-news-list").querySelectorAll(".news-tkr-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sym = btn.dataset.tkr;
        if (sym && sym !== "MARKET") {
          this.analyzeSymbol(sym, null, true);
          const row = (this.state?.scanner?.stocks || []).find((x) => x.symbol === sym);
          if (row) this._selectStock(row);
        }
      });
    });
  }

  _renderScoreboardAndJournal(sb, acc, journal) {
    $("scoreboard-tbody").innerHTML = sb.length
      ? sb
          .map(
            (s) => `
        <tr>
          <td><strong>${esc(s.strategy)}</strong></td>
          <td class="num">${s.trades}</td>
          <td class="num">${s.win_rate_pct}%</td>
          <td class="num ${s.avg_r >= 0 ? "green" : "red"}">${s.avg_r}R</td>
          <td class="num">${s.max_drawdown_pct}%</td>
          <td>${esc(s.timeframe_desc || "5m/1h Hybrid")}</td>
          <td><span class="badge ${s.enabled ? "badge-green" : "badge-red"}">${s.enabled ? "ENABLED" : "AUTO-DISABLED"}</span></td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="7" class="pos-empty">No backtest stats yet.</td></tr>`;

    const accEntries = Object.entries(acc || {});
    $("agent-accuracy-grid").innerHTML = accEntries.map(
      ([k, v]) => `
      <div class="acc-card">
        <div class="cyan"><strong>${esc(k.toUpperCase())}</strong></div>
        <div>Acc: <strong>${v.signals > 0 ? `${v.accuracy_pct}%` : "—"}</strong> (${v.wins}/${v.signals})</div>
      </div>`
    ).join("");

    $("jr-count").textContent = `${journal.length} SIGNALS`;
    $("acc-count-badge").textContent = `${journal.length} SIGNALS`;
    $("cockpit-acc-grid").innerHTML = accEntries.length
      ? accEntries
          .map(
            ([k, v]) => `
        <div class="acc-mini-card">
          <span class="sub-k">${esc(k.toUpperCase())}</span>
          <span class="sub-v cyan">${v.signals > 0 ? `${v.accuracy_pct}%` : "—"}</span>
          <span class="mono-id">${v.wins}/${v.signals} wins</span>
        </div>`
          )
          .join("")
      : `<div class="empty-msg">No journal accuracy recorded yet.</div>`;

    $("journal-tbody").innerHTML = journal.length
      ? journal
          .map(
            (j) => `
        <tr>
          <td><strong>${esc(j.symbol)}</strong></td>
          <td>${esc(j.strategy)}</td>
          <td class="${j.direction === "LONG" ? "green" : "red"}">${esc(j.direction)}</td>
          <td>₹${j.entry_price} / ₹${j.stop_loss} / ₹${j.target_1}</td>
          <td class="num">1:${j.risk_reward} · ${j.confidence}%</td>
          <td>${esc(j.status)} (${j.realized_r}R)</td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="pos-empty">No confluence signals triggered yet (requires &ge;4/6 agreement + Risk approval).</td></tr>`;
  }

  _renderAlerts(alerts, channels = {}) {
    const hintEl = $("alert-channel-hint");
    if (hintEl) {
      const ntfyTxt = channels.ntfy_configured ? `iPhone ntfy: ${channels.ntfy_topic}` : "iPhone ntfy: set NTFY_TOPIC";
      const tgCount = Number(channels.telegram_recipients || 0);
      const tgTxt = channels.telegram_configured ? (tgCount > 1 ? `Telegram: READY (${tgCount} chats)` : "Telegram: READY") : "Telegram: unset";
      hintEl.textContent = `${ntfyTxt} · ${tgTxt}`;
    }
    $("alerts-list").innerHTML = alerts.length
      ? alerts
          .map(
            (x) => `
        <div class="alert-item">
          <div><strong class="cyan">[${esc(x.channel)}]</strong> ${esc(x.symbol)} · ${esc(x.created_ist)} (${x.delivered ? "Delivered" : "Logged Locally"})</div>
          <div class="mono-id">${esc(x.message)} — ${esc(x.status_note)}</div>
        </div>`
          )
          .join("")
      : `<div class="pos-empty">No iPhone ntfy / Telegram alerts sent yet.</div>`;
  }

  _renderCockpitLogs(logs) {
    const flt = $("cockpit-log-filter").value;
    const rows = (logs || []).filter((l) => !flt || l.agent_name === flt).slice(0, 18);
    $("decision-trace-list").innerHTML = rows.length
      ? rows
          .map((l) => {
            const cls = l.bias === "BULLISH" || l.bias === "APPROVED" ? "t-green" : l.bias === "BEARISH" || l.bias === "VETOED" ? "t-red" : "t-amber";
            const ts = (l.created_ist || "").split(" ")[1] || "--:--";
            return `
          <div class="trace-item">
            <span class="trace-ts">${esc(ts)}</span>
            <span class="trace-tag ${cls}">${esc(l.agent_name.replace("_agent", ""))}</span>
            <span class="trace-msg">${esc(l.summary)}</span>
            <span class="cyan">${l.confidence}%</span>
          </div>`;
          })
          .join("")
      : `<div class="empty-msg">No matching agent logs.</div>`;
  }

  _renderFullLogs(logs) {
    const flt = $("log-agent-filter").value;
    const rows = (logs || []).filter((l) => !flt || l.agent_name === flt);
    $("logs-tbody").innerHTML = rows.length
      ? rows
          .map(
            (l) => `
        <tr>
          <td>${esc(l.created_ist)}</td>
          <td>${esc(l.agent_name)}</td>
          <td><strong>${esc(l.symbol)}</strong></td>
          <td class="${l.bias === "BULLISH" || l.bias === "APPROVED" ? "green" : l.bias === "BEARISH" || l.bias === "VETOED" ? "red" : "cyan"}">${esc(l.bias)}</td>
          <td class="num">${l.confidence}</td>
          <td>${esc(l.summary)}</td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="pos-empty">No logs recorded for filter.</td></tr>`;
  }

  _renderAgentStatusStrip(statusList) {
    const strip = $("agent-status-strip");
    strip.innerHTML = (statusList || [])
      .map((ag) => {
        const cls = ag.state === "ERROR" ? "ag-err" : ag.state === "RUNNING" ? "ag-run" : "";
        const tsShort = ag.last_run_ist ? (ag.last_run_ist.split(" ")[1] || "") : "—";
        const confTxt = ag.confidence !== null && ag.confidence !== undefined ? `${ag.confidence}%` : "—";
        return `
        <div class="ag-chip ${cls}" data-agent="${esc(ag.agent_name)}" style="cursor:pointer" title="${esc(ag.summary || "")} · Click to inspect in AGENTS tab">
          <span><span class="ag-dot"></span> ${esc(ag.label.split(". ")[1] || ag.label)}</span>
          <span class="mono-id">${esc(ag.state)} · ${confTxt} · ${esc(tsShort)}</span>
        </div>`;
      })
      .join("");
    strip.querySelectorAll(".ag-chip[data-agent]").forEach((chip) => {
      chip.addEventListener("click", () => {
        this.selectedAgentName = chip.dataset.agent;
        this._switchView("agents");
      });
    });
  }

  _renderCockpitCanvases(state) {
    const a = state.analysis || {};
    const d = a.decision || {};
    drawConfluenceBars($("canvas-conf-bars"), d.factor_votes || {}, d.candidate_direction || "LONG");
    drawTechSpark($("canvas-tech-spark"), a.candles || [], a.series?.vwap || []);
    drawBacktestBars($("canvas-bt-bars"), state.scoreboard || []);
    const stocks = state.scanner?.stocks || [];
    $("hm-count").textContent = `${stocks.length} STOCKS`;
    drawUniverseHeatmap($("canvas-sector-heatmap"), stocks);
  }

  _drawFullChart() {
    if (!this.state?.analysis) return;
    drawIntradayStockChart(
      $("stock-chart"),
      this.state.analysis,
      {
        vwap: $("chk-vwap").checked,
        ma200: $("chk-ma200")?.checked ?? true,
        fib: $("chk-fib")?.checked ?? true,
        bbst: $("chk-bb-st").checked,
        pivots: $("chk-pivots").checked,
        smc: $("chk-smc").checked,
        patterns: $("chk-patterns").checked,
        vp: $("chk-vp").checked,
      },
      this.hoverIdx
    );
  }

  _initProChartWorkspace() {
    this.proViewport = { count: 72, offsetRight: 0 };
    this.proHoverIdx = -1;
    this.proLastLayout = { start: 0, count: 0, plotL: 14, plotR: 86, plotW: 100 };
    this.proIndicators = [
      { key: "ma200", label: "MA 20 / 200", color: "#facc15", on: true },
      { key: "fib", label: "Fibonacci 0.618", color: "#ffb830", on: true },
      { key: "vwap", label: "VWAP & EMA 9/21", color: "#22d3ee", on: true },
      { key: "rsiVol", label: "RSI(14) + Volume", color: "#38bdf8", on: true },
      { key: "smc", label: "SMC Zones (OB/FVG)", color: "#10f59d", on: true },
      { key: "patterns", label: "Candlestick Patterns", color: "#10f59d", on: true },
      { key: "pivots", label: "ORB / PDH / PDL", color: "#ff3b5c", on: true },
      { key: "bbst", label: "BB + Supertrend", color: "#38bdf8", on: false },
      { key: "vp", label: "Volume Profile", color: "#ffb830", on: true },
    ];

    // Timeframe buttons (5M, 15M, 1D)
    document.querySelectorAll(".pro-tf-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".pro-tf-btn").forEach((b) => b.classList.remove("active", "cyan-btn"));
        btn.classList.add("active", "cyan-btn");
        this.proViewport.offsetRight = 0;
        const sym = this.state?.active_symbol || "RELIANCE";
        this.analyzeSymbol(sym, btn.dataset.tf);
      });
    });

    const zoomBy = (delta) => {
      const total = (this.state?.analysis?.candles || []).length || 120;
      const cur = Math.max(16, Math.min(total, this.proViewport.count + delta));
      this.proViewport.count = cur;
      this.proViewport.offsetRight = Math.max(0, Math.min(Math.max(0, total - cur), this.proViewport.offsetRight));
      this._drawProChart();
    };
    const panBy = (bars) => {
      const total = (this.state?.analysis?.candles || []).length || 120;
      const maxOff = Math.max(0, total - Math.min(total, this.proViewport.count));
      this.proViewport.offsetRight = Math.max(0, Math.min(maxOff, this.proViewport.offsetRight + bars));
      this._drawProChart();
    };

    $("btn-pro-zoom-in").addEventListener("click", () => zoomBy(-14));
    $("btn-pro-zoom-out").addEventListener("click", () => zoomBy(14));
    $("btn-pro-pan-left").addEventListener("click", () => panBy(12));
    $("btn-pro-pan-right").addEventListener("click", () => panBy(-12));
    $("btn-pro-fit").addEventListener("click", () => {
      this.proViewport = { count: 72, offsetRight: 0 };
      this._drawProChart();
    });

    // Expand / Fullscreen Toggle
    const container = $("pro-chart-container");
    const syncExpandBtn = () => {
      const expanded = container.classList.contains("pro-chart-expanded");
      $("btn-pro-expand").textContent = expanded ? "✕ EXIT FULL" : "⊡ EXPAND";
      setTimeout(() => this._drawProChart(), 35);
    };
    $("btn-pro-expand").addEventListener("click", () => {
      container.classList.toggle("pro-chart-expanded");
      syncExpandBtn();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && container.classList.contains("pro-chart-expanded")) {
        container.classList.remove("pro-chart-expanded");
        syncExpandBtn();
      }
    });

    // Interactive Wheel Zoom & Drag Pan on Pro Chart Canvas
    const canvas = $("pro-stock-chart");
    let dragging = false;
    let dragStartX = 0;
    let dragStartOffset = 0;

    canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      zoomBy(e.deltaY > 0 ? 10 : -10);
    }, { passive: false });

    canvas.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.pointerType === "mouse") return;
      dragging = true;
      dragStartX = e.clientX;
      dragStartOffset = this.proViewport.offsetRight;
      canvas.setPointerCapture?.(e.pointerId);
    });
    canvas.addEventListener("pointermove", (e) => {
      const allCandles = this.state?.analysis?.candles || [];
      if (!allCandles.length) return;
      const rect = canvas.getBoundingClientRect();
      if (dragging) {
        const dx = e.clientX - dragStartX;
        const barsPerPx = (this.proLastLayout.count || 72) / Math.max(40, this.proLastLayout.plotW || rect.width);
        const shift = Math.round(dx * barsPerPx);
        const maxOff = Math.max(0, allCandles.length - Math.min(allCandles.length, this.proViewport.count));
        this.proViewport.offsetRight = Math.max(0, Math.min(maxOff, dragStartOffset + shift));
        this._drawProChart();
        return;
      }
      const plotL = this.proLastLayout.plotL || 14;
      const plotW = Math.max(40, this.proLastLayout.plotW || rect.width - 100);
      const count = this.proLastLayout.count || 1;
      const localIdx = Math.max(0, Math.min(count - 1, Math.floor(((e.clientX - rect.left - plotL) / plotW) * count)));
      this.proHoverIdx = localIdx;
      const globalIdx = (this.proLastLayout.start || 0) + localIdx;
      const c = allCandles[globalIdx];
      const s = this.state.analysis.series || {};
      if (c) {
        $("pro-ohlc-hud").textContent =
          `${c.time} | O:${c.open} H:${c.high} L:${c.low} C:${c.close} | MA20:${s.ma20?.[globalIdx] ?? "—"} MA200:${s.ma200?.[globalIdx] ?? "—"} RSI:${s.rsi?.[globalIdx] ?? "—"} VWAP:${s.vwap?.[globalIdx] ?? "—"}`;
      }
      this._drawProChart();
    });
    const endPan = () => { dragging = false; };
    canvas.addEventListener("pointerup", endPan);
    canvas.addEventListener("pointercancel", endPan);
    canvas.addEventListener("mouseleave", () => {
      dragging = false;
      this.proHoverIdx = -1;
      this._drawProChart();
    });

    // Moveable / Draggable Floating Indicator Dock
    const dock = $("pro-ind-dock");
    const stage = $("pro-chart-stage");
    const grip = $("pro-ind-drag-handle");
    try {
      const saved = JSON.parse(localStorage.getItem("dhanvix_ind_dock_pos") || "null");
      if (saved && typeof saved.x === "number" && typeof saved.y === "number") {
        dock.style.left = `${saved.x}px`;
        dock.style.top = `${saved.y}px`;
      }
    } catch (_) {}

    let dockDrag = false;
    let dOffX = 0;
    let dOffY = 0;
    grip.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button")) return;
      dockDrag = true;
      const dRect = dock.getBoundingClientRect();
      dOffX = e.clientX - dRect.left;
      dOffY = e.clientY - dRect.top;
      grip.setPointerCapture?.(e.pointerId);
    });
    grip.addEventListener("pointermove", (e) => {
      if (!dockDrag) return;
      const sRect = stage.getBoundingClientRect();
      const dRect = dock.getBoundingClientRect();
      const nx = Math.max(6, Math.min(Math.max(6, sRect.width - dRect.width - 6), e.clientX - sRect.left - dOffX));
      const ny = Math.max(6, Math.min(Math.max(6, sRect.height - dRect.height - 6), e.clientY - sRect.top - dOffY));
      dock.style.left = `${Math.round(nx)}px`;
      dock.style.top = `${Math.round(ny)}px`;
    });
    const stopDockDrag = () => {
      if (!dockDrag) return;
      dockDrag = false;
      try {
        localStorage.setItem("dhanvix_ind_dock_pos", JSON.stringify({
          x: parseInt(dock.style.left || "14", 10),
          y: parseInt(dock.style.top || "34", 10),
        }));
      } catch (_) {}
    };
    grip.addEventListener("pointerup", stopDockDrag);
    grip.addEventListener("pointercancel", stopDockDrag);

    $("btn-pro-dock-snap").addEventListener("click", () => {
      dock.style.left = "14px";
      dock.style.top = "34px";
      localStorage.removeItem("dhanvix_ind_dock_pos");
    });
    $("btn-pro-dock-collapse").addEventListener("click", () => {
      dock.classList.toggle("collapsed");
      $("btn-pro-dock-collapse").textContent = dock.classList.contains("collapsed") ? "▸" : "▾";
    });
    $("btn-pro-dock-toggle").addEventListener("click", () => {
      dock.classList.toggle("hidden");
    });

    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => {
        if (this.activeView === "prochart" && this.state?.analysis) this._drawProChart();
      }).observe(stage);
    }
    this._renderProIndDock();
  }

  _renderProIndDock() {
    const listEl = $("pro-ind-list");
    if (!listEl) return;
    const analysis = this.state?.analysis || {};
    const ind = analysis.indicators || {};
    const ma = analysis.ma20_200 || ind.ma20_200 || {};
    const fib = analysis.fibonacci || ind.fibonacci || {};

    const liveVal = {
      ma200: ma.available ? `${ma.ma20}/${ma.ma200} (${ma.posture_valid ? "SLANT/HORIZ" : "STEEP"})` : (ind.ma20 ? `MA20 ₹${ind.ma20}` : "Warming"),
      fib: fib.levels ? `GP ₹${fib.golden_pocket?.[0]}–${fib.golden_pocket?.[1]}` : "Swing Auto",
      vwap: ind.vwap ? `VWAP ₹${ind.vwap}` : "—",
      rsiVol: ind.rsi ? `RSI ${ind.rsi} · ${ind.rel_volume}x` : "—",
      smc: `${(analysis.smc_zones || []).length} Zones`,
      patterns: `${(analysis.patterns || []).length} Found`,
      pivots: ind.orb_high ? `${ind.orb_low}–${ind.orb_high}` : "—",
      bbst: ind.supertrend ? `ST ₹${ind.supertrend}` : "—",
      vp: ind.volume_profile?.poc ? `POC ₹${ind.volume_profile.poc}` : "—",
    };

    listEl.innerHTML = this.proIndicators
      .map((item, idx) => `
        <div class="pro-ind-item ${item.on ? "" : "off"}" data-idx="${idx}">
          <button type="button" class="pro-ind-toggle" data-toggle-key="${esc(item.key)}">
            <span class="pro-ind-dot" style="background:${item.color}"></span>
            <span class="pro-ind-txt">
              <span>${esc(item.label)} ${item.on ? "✓" : "○"}</span>
              <span class="pro-ind-val">${esc(liveVal[item.key] || "")}</span>
            </span>
          </button>
          <span class="pro-ind-move">
            <button type="button" class="pro-move-btn" data-move="-1" data-idx="${idx}" title="Move Up">▲</button>
            <button type="button" class="pro-move-btn" data-move="1" data-idx="${idx}" title="Move Down">▼</button>
          </span>
        </div>`)
      .join("");

    listEl.querySelectorAll("[data-toggle-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const found = this.proIndicators.find((x) => x.key === btn.dataset.toggleKey);
        if (!found) return;
        found.on = !found.on;
        this._renderProIndDock();
        this._drawProChart();
      });
    });
    listEl.querySelectorAll("[data-move]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const i = Number(btn.dataset.idx);
        const dir = Number(btn.dataset.move);
        const j = i + dir;
        if (j < 0 || j >= this.proIndicators.length) return;
        const tmp = this.proIndicators[i];
        this.proIndicators[i] = this.proIndicators[j];
        this.proIndicators[j] = tmp;
        this._renderProIndDock();
      });
    });
  }

  _drawProChart() {
    const analysis = this.state?.analysis;
    if (!analysis) return;
    const enabled = {};
    this.proIndicators.forEach((it) => { enabled[it.key] = it.on; });

    const sym = analysis.symbol || "RELIANCE";
    const tf = String(analysis.timeframe || "5m").toUpperCase();
    const ind = analysis.indicators || {};
    const ma = analysis.ma20_200 || ind.ma20_200 || {};
    const fib = analysis.fibonacci || ind.fibonacci || {};
    const ph = analysis.market_phase || ind.market_phase || {};

    $("pro-chart-heading").textContent = `${sym} · ${tf} PRO INTERACTIVE CHART (${ind.ltp ? `₹${ind.ltp}` : "LIVE"})`;
    $("pro-phase-badge").textContent = ph.expected_change ? `PHASE: ${ph.expected_change}` : `PHASE: ${ph.current_phase || "SCANNING"}`;
    $("pro-ma-badge").textContent = ma.available
      ? `MA20/200: ${ma.cross_status !== "NONE" ? ma.cross_status : ma.ma20_posture} (${ma.posture_valid ? "VALID" : "STEEP"})`
      : `MA20: ${ind.ma20 || "—"}`;

    $("pr-ma").textContent = ma.available ? `${ma.ma20} (${ma.ma20_posture}) / ${ma.ma200} (${ma.ma200_posture})` : `${ind.ma20 || "Warming"}`;
    $("pr-fib").textContent = fib.levels ? `${fib.nearest_level} ₹${fib.nearest_price} (0.618 GP ₹${fib.golden_pocket?.[0]}–${fib.golden_pocket?.[1]})` : "—";
    $("pr-phase").textContent = ph.expected_change ? `${ph.expected_change} · ${ph.expected_time_ist || ""}` : "—";
    $("pr-rsi").textContent = ind.rsi ? `${ind.rsi} · RelVol ${ind.rel_volume}x` : "—";
    $("pr-vwap").textContent = ind.vwap ? `₹${ind.vwap} / ATR ₹${ind.atr}` : "—";

    const errEl = $("pro-chart-error");
    if (analysis.error) {
      errEl.textContent = analysis.error;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }

    document.querySelectorAll(".pro-tf-btn").forEach((b) => {
      const on = b.dataset.tf === String(analysis.timeframe || "5m").toLowerCase();
      b.classList.toggle("active", on);
      b.classList.toggle("cyan-btn", on);
    });

    this._renderProIndDock();
    this.proLastLayout = drawProInteractiveChart(
      $("pro-stock-chart"),
      analysis,
      enabled,
      this.proViewport,
      this.proHoverIdx
    );
  }

  _bindAssistantDrawer() {
    const overlay = $("ai-drawer-overlay");
    const openDrawer = () => {
      overlay.classList.remove("hidden");
      if (!this.aiHasCustomQuery) this._fetchDailyPicks();
      $("ai-question-input").focus();
    };
    const closeDrawer = () => overlay.classList.add("hidden");

    $("btn-ai-bot").addEventListener("click", openDrawer);
    $("btn-ai-close").addEventListener("click", closeDrawer);
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) closeDrawer();
    });

    $("btn-ai-0910").addEventListener("click", () => this._fetchDailyPicks(true));
    $("btn-ai-0924").addEventListener("click", () => {
      const cap = Math.max(1000, Number($("ai-capital-input").value) || 10000);
      const q = `now it is 9:24 am and ${Math.round(cap / 1000)}k capital which stock to buy for intraday entry target sl`;
      this._askAssistant(q, false);
    });
    $("btn-ai-more").addEventListener("click", () => this._askAssistant("more info", true));
    $("btn-ai-push-iphone").addEventListener("click", () => this._pushDailyAlertToIphone());

    $("ai-chat-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const q = $("ai-question-input").value.trim();
      if (!q) return;
      $("ai-question-input").value = "";
      await this._askAssistant(q, q.toLowerCase().includes("more info"));
    });
  }

  _appendAiMessage(role, meta, text) {
    const feed = $("ai-chat-feed");
    const el = document.createElement("div");
    el.className = `ai-msg ${role}`;
    el.innerHTML = `<div class="ai-msg-meta">${esc(meta)}</div><div class="ai-msg-body">${esc(text)}</div>`;
    feed.appendChild(el);
    feed.scrollTop = feed.scrollHeight;
  }

  _renderAssistantPicks(picks) {
    const strip = $("ai-picks-strip");
    if (!strip) return;
    const rows = Array.isArray(picks) ? picks : [];
    strip.innerHTML = rows.length
      ? rows
          .map((p) => {
            const dir = String(p.direction || p.side || "BUY").toUpperCase();
            const sideCls = dir === "SELL" ? "red" : "green";
            const chgCls = Number(p.pct_change || 0) >= 0 ? "green" : "red";
            const setupShort = String(p.setup || "INTRADAY").replace(/[▲▼]/g, "").trim().slice(0, 14);
            const mlTag = p.ml_prob ? `AI ${p.ml_prob}%` : `${p.confidence || 0}%`;
            const confHtml = `<span class="cyan">${mlTag} · ${esc(setupShort)}</span>`;
            const qtyTxt = p.qty_5x ? `5x:${p.qty_5x} (+₹${Math.round(p.est_profit_5x_inr || 0)})` : `${p.qty} sh`;
            return `
          <div class="ai-pick-card" data-sym="${esc(p.symbol)}" title="Safe 1% Qty: ${p.qty} · Click to open Chart">
            <div class="ai-pick-top">
              <strong>${esc(p.symbol)}</strong>
              <span class="${chgCls}">${fmtINR(p.ltp)}</span>
            </div>
            <div class="ai-pick-top">
              <span class="${sideCls}">${esc(dir)} · ${qtyTxt}</span>
              <span class="cyan">1:${p.rr}</span>
            </div>
            <div class="mono-id">E ${p.entry} · SL ${p.sl} · T1 ${p.t1}</div>
            <div class="ai-pick-top">${confHtml}<span class="mono-id">${p.pct_change >= 0 ? "+" : ""}${p.pct_change}%</span></div>
          </div>`;
          })
          .join("")
      : `<div class="pos-empty">No qualifying stocks &le; ₹${Number($("ai-max-price")?.value || 500)} loaded yet.</div>`;

    strip.querySelectorAll(".ai-pick-card").forEach((card) => {
      card.addEventListener("click", async () => {
        const sym = card.dataset.sym;
        if (!sym) return;
        const match = (this.state?.scanner?.stocks || []).find((x) => x.symbol === sym);
        if (match) this._selectStock(match, match.bias === "BEARISH" ? "SELL" : "BUY");
        $("ai-drawer-overlay").classList.add("hidden");
        await this.analyzeSymbol(sym, null, true);
      });
    });
  }

  async _fetchDailyPicks(logMessage = false) {
    const cap = Math.max(1000, Number($("ai-capital-input").value) || 10000);
    const maxP = Math.max(20, Number($("ai-max-price").value) || 500);
    try {
      const res = await fetch(`/api/assistant/daily-picks?capital=${encodeURIComponent(cap)}&max_price=${encodeURIComponent(maxP)}&detailed=0`);
      const json = await res.json();
      if (json.ok) {
        this.aiHasCustomQuery = true;
        this._renderAssistantPicks(json.picks || []);
        $("ai-window-status").textContent = `Asc <= ₹${maxP} · Cap ${fmtINR(cap).replace(".00", "")} · Minimal`;
        if (logMessage) this._appendAiMessage("bot", "09:10 DAILY PICKS", json.summary || "No picks ready.");
      }
    } catch (err) {
      if (logMessage) this._appendAiMessage("bot", "ERROR", `Failed loading picks: ${err.message}`);
    }
  }

  async _askAssistant(question, detailed = false) {
    const cap = Math.max(1000, Number($("ai-capital-input").value) || 10000);
    const maxP = Math.max(20, Number($("ai-max-price").value) || 500);
    this.aiHasCustomQuery = true;
    this._appendAiMessage("user", `YOU · ₹${cap} (<= ₹${maxP})`, question);
    $("btn-ai-send").disabled = true;
    $("ai-window-status").textContent = "Querying live market data & AI engine...";
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 18000);
    try {
      const res = await fetch("/api/assistant/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, capital_inr: cap, max_price: maxP, detailed }),
        signal: ctrl.signal,
      });
      const json = await res.json();
      if (Array.isArray(json.picks)) this._renderAssistantPicks(json.picks);
      const syncTs = json.live_updated_ist ? `LIVE ${json.live_updated_ist}` : (json.window?.hhmm_ist || "");
      const modeLbl = `${String(json.engine || "quant").toUpperCase()} · ${json.more_info ? "DETAILED" : "MINIMAL"} · ${syncTs}`;
      $("ai-window-status").textContent = json.window?.note || "Ready";
      this._appendAiMessage("bot", modeLbl, json.answer || "No response.");
    } catch (err) {
      const msg = err.name === "AbortError" ? "Request timed out after 18s — please retry." : `Assistant request failed: ${err.message}`;
      $("ai-window-status").textContent = "Ready";
      this._appendAiMessage("bot", "ERROR", msg);
    } finally {
      clearTimeout(timer);
      $("btn-ai-send").disabled = false;
    }
  }

  async _pushDailyAlertToIphone() {
    const cap = Math.max(1000, Number($("ai-capital-input").value) || 10000);
    const maxP = Math.max(20, Number($("ai-max-price").value) || 500);
    $("btn-ai-push-iphone").disabled = true;
    try {
      const res = await fetch(`/api/assistant/push-daily?capital=${encodeURIComponent(cap)}&max_price=${encodeURIComponent(maxP)}`, {
        method: "POST",
      });
      const json = await res.json();
      const summary = (json.outcomes || [])
        .map((o) => `${o.channel}: ${o.delivered ? "DELIVERED" : `LOGGED (${o.note})`}`)
        .join(" | ");
      this._appendAiMessage("bot", "PUSH DISPATCH", `${summary || "Dispatched"}\n\n${json.message || ""}`);
      if (Array.isArray(json.picks)) this._renderAssistantPicks(json.picks);
      await this.refreshState();
    } catch (err) {
      this._appendAiMessage("bot", "PUSH ERROR", `Push failed: ${err.message}`);
    } finally {
      $("btn-ai-push-iphone").disabled = false;
    }
  }

  _initExtendableCards() {
    const rootCockpit = document.querySelector(".cockpit");
    const syncCockpitScroll = () => {
      if (!rootCockpit) return;
      const anyExt = !!document.querySelector(".card.card-tall, .card.card-wide");
      rootCockpit.classList.toggle("has-extended-card", anyExt);
    };
    const redrawCardVisuals = (card) => {
      if (card.querySelector("#neural-canvas") && this.shell3d) this.shell3d.resize();
      if (card.querySelector("#stock-chart")) this._drawFullChart();
      if (this.state && (card.querySelector("#canvas-conf-bars") || card.querySelector("#canvas-tech-spark") || card.querySelector("#canvas-bt-bars") || card.querySelector("#canvas-sector-heatmap"))) {
        this._renderCockpitCanvases(this.state);
      }
    };

    const ro = typeof ResizeObserver !== "undefined"
      ? new ResizeObserver((entries) => {
          for (const ent of entries) redrawCardVisuals(ent.target);
        })
      : null;

    document.querySelectorAll(".cockpit > main .card").forEach((card) => {
      const head = card.querySelector(".card-head");
      if (!head || head.querySelector(".card-ext-bar")) return;

      const actions = document.createElement("div");
      actions.className = "card-head-actions";
      const childrenAfterFirst = Array.from(head.children).slice(1);
      childrenAfterFirst.forEach((el) => actions.appendChild(el));

      const extBar = document.createElement("div");
      extBar.className = "card-ext-bar";
      extBar.innerHTML = `
        <button type="button" class="card-ext-btn card-btn-wide" title="Extend Horizontally" aria-label="Extend Horizontally">↔</button>
        <button type="button" class="card-ext-btn card-btn-tall" title="Extend Vertically" aria-label="Extend Vertically">↕</button>
        <button type="button" class="card-ext-btn card-btn-full" title="Expand Fullscreen (H + V)" aria-label="Expand Fullscreen">⤢</button>`;
      actions.appendChild(extBar);
      head.appendChild(actions);

      const btnW = extBar.querySelector(".card-btn-wide");
      const btnT = extBar.querySelector(".card-btn-tall");
      const btnF = extBar.querySelector(".card-btn-full");

      btnW.addEventListener("click", (e) => {
        e.stopPropagation();
        card.classList.remove("card-expanded");
        btnF.classList.remove("active");
        const on = card.classList.toggle("card-wide");
        btnW.classList.toggle("active", on);
        syncCockpitScroll();
        setTimeout(() => redrawCardVisuals(card), 20);
      });
      btnT.addEventListener("click", (e) => {
        e.stopPropagation();
        card.classList.remove("card-expanded");
        btnF.classList.remove("active");
        const on = card.classList.toggle("card-tall");
        btnT.classList.toggle("active", on);
        syncCockpitScroll();
        setTimeout(() => redrawCardVisuals(card), 20);
      });
      btnF.addEventListener("click", (e) => {
        e.stopPropagation();
        const on = card.classList.toggle("card-expanded");
        btnF.classList.toggle("active", on);
        if (on) {
          card.classList.remove("card-wide", "card-tall");
          btnW.classList.remove("active");
          btnT.classList.remove("active");
        }
        syncCockpitScroll();
        setTimeout(() => redrawCardVisuals(card), 20);
      });
      if (ro) ro.observe(card);
    });

    window.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.querySelectorAll(".card.card-expanded").forEach((c) => {
          c.classList.remove("card-expanded");
          c.querySelector(".card-btn-full")?.classList.remove("active");
          redrawCardVisuals(c);
        });
      }
    });
  }

  _bindAgentsView() {
    const btn = $("btn-ag-run-action");
    if (!btn) return;
    btn.addEventListener("click", async () => {
      const actionId = btn.dataset.actionId || "";
      const note = $("ag-insp-action-note");
      btn.disabled = true;
      if (note) note.textContent = "Running agent action...";
      try {
        if (actionId === "sync_news") await this._triggerNewsRefresh();
        else if (actionId === "run_planner") await this._triggerPlanner();
        else if (actionId === "run_backtest") await this._triggerBacktest();
        else if (actionId === "validate_risk") await this._validateAnalysisWithRisk();
        else if (actionId === "analyze_active") await this.analyzeSymbol(this.state?.active_symbol || "RELIANCE");
        else if (actionId === "open_chart") this._switchView("chart");
        else if (actionId === "open_ai_bot") $("btn-ai-bot").click();
        if (note) note.textContent = "Completed.";
      } catch (err) {
        if (note) note.textContent = `Error: ${err.message}`;
      } finally {
        btn.disabled = false;
      }
    });
  }

  _renderAgentsDirectory(directory, logs) {
    const listEl = $("agents-dir-list");
    if (!listEl) return;
    const agents = Array.isArray(directory) ? directory : [];
    $("agents-dir-count").textContent = `${agents.length} AGENTS`;
    if (!agents.length) {
      listEl.innerHTML = `<div class="pos-empty">Loading live agent pipeline...</div>`;
      return;
    }
    if (!agents.some((a) => a.agent_name === this.selectedAgentName)) {
      this.selectedAgentName = agents[0].agent_name;
    }
    listEl.innerHTML = agents
      .map((ag) => {
        const activeCls = ag.agent_name === this.selectedAgentName ? "active" : "";
        const bCls = ag.state === "ERROR" ? "badge-red" : ag.state === "RUNNING" ? "badge-green" : "badge-cyan";
        const confTxt = ag.confidence !== null && ag.confidence !== undefined ? `${ag.confidence}%` : "—";
        const tsShort = ag.last_run_ist ? (ag.last_run_ist.split(" ")[1] || ag.last_run_ist) : "—";
        return `
        <div class="agent-dir-item ${activeCls}" data-agent="${esc(ag.agent_name)}">
          <div class="agent-dir-top">
            <span class="agent-dir-name">${esc(ag.label)}</span>
            <span class="badge ${bCls}">${esc(ag.state)} · ${confTxt}</span>
          </div>
          <div class="mono-id">${esc(ag.currently_doing || ag.summary)}</div>
          <div class="agent-dir-top">
            <span class="mono-id">${esc(ag.data_sources || "")}</span>
            <span class="mono-id">${esc(tsShort)}</span>
          </div>
        </div>`;
      })
      .join("");

    listEl.querySelectorAll(".agent-dir-item").forEach((row) => {
      row.addEventListener("click", () => {
        this.selectedAgentName = row.dataset.agent;
        this._renderAgentsDirectory(agents, logs);
      });
    });

    const selected = agents.find((a) => a.agent_name === this.selectedAgentName) || agents[0];
    this._renderAgentInspector(selected, logs || []);
  }

  _renderAgentInspector(ag, logs) {
    if (!ag) return;
    $("ag-insp-title").textContent = ag.label;
    const stBadge = $("ag-insp-state");
    stBadge.textContent = `${ag.state}${ag.confidence !== null && ag.confidence !== undefined ? ` · ${ag.confidence}%` : ""}`;
    stBadge.className = `badge ${ag.state === "ERROR" ? "badge-red" : ag.state === "RUNNING" ? "badge-green" : "badge-cyan"}`;

    $("ag-insp-meta").textContent = `${ag.role || ""} · Sources: ${ag.data_sources || "Live"} · Last run: ${ag.last_run_ist || "—"}`;
    $("ag-insp-doing").textContent = ag.currently_doing || ag.summary || "Active and monitoring live NSE data.";

    const renderKv = (obj) => {
      const entries = Object.entries(obj || {});
      return entries.length
        ? entries.map(([k, v]) => `<div class="ag-kv-row"><span class="ag-kv-k">${esc(k)}</span><span class="ag-kv-v">${esc(String(v ?? "—"))}</span></div>`).join("")
        : `<div class="mono-id">—</div>`;
    };
    $("ag-insp-inputs").innerHTML = renderKv(ag.inputs);
    $("ag-insp-outputs").innerHTML = renderKv(ag.outputs);

    const actionBtn = $("btn-ag-run-action");
    if (ag.action?.id) {
      actionBtn.classList.remove("hidden");
      actionBtn.dataset.actionId = ag.action.id;
      actionBtn.textContent = ag.action.label || "RUN ACTION";
    } else {
      actionBtn.classList.add("hidden");
    }

    const filteredLogs = (logs || []).filter((l) => l.agent_name === ag.agent_name);
    $("ag-insp-log-count").textContent = `${filteredLogs.length} EVENTS`;
    $("ag-insp-logs-tbody").innerHTML = filteredLogs.length
      ? filteredLogs
          .slice(0, 20)
          .map(
            (l) => `
        <tr>
          <td>${esc(l.created_ist)}</td>
          <td><strong>${esc(l.symbol)}</strong></td>
          <td class="${l.bias === "BULLISH" || l.bias === "APPROVED" ? "green" : l.bias === "BEARISH" || l.bias === "VETOED" ? "red" : "cyan"}">${esc(l.bias)}</td>
          <td class="num">${l.confidence}</td>
          <td>${esc(l.summary)}</td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="pos-empty">No execution logs recorded yet for ${esc(ag.agent_name)}.</td></tr>`;
  }
}

window.addEventListener("DOMContentLoaded", () => {
  new UnifiedCockpitApp();
});
