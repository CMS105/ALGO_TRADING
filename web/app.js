/**
 * web/app.js
 * Unified client controller connecting NSE-QUANT 3D Cockpit UI
 * to the 8-Agent NSE Cash-Segment FastAPI backend + lazy Experimental Derivatives sandbox.
 */

import { NeuralShell3D } from "/neural_shell.js";
import {
  drawConfluenceBars,
  drawTechSpark,
  drawBacktestBars,
  drawUniverseHeatmap,
  drawIntradayStockChart,
  drawExpMonteCarloFan,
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
    this.expLoaded = false;

    this._bindNavigation();
    this._bindHeaderAndCharts();
    this._bindDeskControls();
    this._bindJournalAndExperimental();
    this._connectStream();
  }

  _switchView(view) {
    this.activeView = view;
    document.querySelectorAll(".view-btn, .mob-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === view);
    });

    ["cockpit", "chart", "desk", "journal", "experimental"].forEach((v) => {
      const el = $(`view-${v}`);
      if (el) el.classList.toggle("hidden", v !== view);
    });

    setTimeout(() => {
      if (view === "cockpit") {
        this.shell3d.resize();
        if (this.state) this._renderCockpitCanvases(this.state);
      } else if (view === "chart" && this.state?.analysis) {
        this._drawFullChart();
      } else if (view === "experimental" && !this.expLoaded) {
        this.expLoaded = true;
        this._loadExperimentalState();
      }
    }, 30);
  }

  _bindNavigation() {
    document.querySelectorAll(".view-btn, .mob-btn").forEach((btn) => {
      btn.addEventListener("click", () => this._switchView(btn.dataset.view));
    });
    $("btn-quick-order").addEventListener("click", () => this._switchView("desk"));
  }

  _bindHeaderAndCharts() {
    document.querySelectorAll("#cash-switcher .idx-btn").forEach((btn) => {
      btn.addEventListener("click", () => this.analyzeSymbol(btn.dataset.sym));
    });

    $("hdr-symbol-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const sym = $("hdr-custom-sym").value.trim().toUpperCase().replace(".NS", "");
      if (!sym) return;
      $("hdr-custom-sym").value = "";
      await this.analyzeSymbol(sym);
    });

    $("btn-run-planner-top").addEventListener("click", () => this._triggerPlanner());
    $("btn-sync-news-top").addEventListener("click", () => this._triggerNewsRefresh());

    $("cockpit-log-filter").addEventListener("change", () => {
      if (this.state) this._renderCockpitLogs(this.state.agent_logs || []);
    });
    $("btn-cockpit-bt").addEventListener("click", () => this._triggerBacktest());
    $("btn-cockpit-paper").addEventListener("click", () => this._submitAnalysisPaperOrder());

    // Chart View Controls
    document.querySelectorAll(".tf-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tf-btn").forEach((b) => b.classList.remove("active", "cyan-btn"));
        btn.classList.add("active", "cyan-btn");
        const sym = this.state?.active_symbol || "RELIANCE";
        this.analyzeSymbol(sym, btn.dataset.tf);
      });
    });

    ["chk-vwap", "chk-bb-st", "chk-pivots", "chk-smc", "chk-patterns", "chk-vp"].forEach((id) => {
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

    $("btn-log-paper").addEventListener("click", () => this._submitAnalysisPaperOrder());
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

    $("btn-submit-order").addEventListener("click", () => this._submitDeskOrder());
    $("btn-squareoff-all").addEventListener("click", () => this._squareoffPosition(null));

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

  _bindJournalAndExperimental() {
    $("btn-run-backtest").addEventListener("click", () => this._triggerBacktest());
    $("log-agent-filter").addEventListener("change", () => {
      if (this.state) this._renderFullLogs(this.state.agent_logs || []);
    });

    $("alert-test-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const channel = $("alert-channel").value;
      const message = $("alert-msg").value.trim() || "NSE Cash Cockpit Test Alert";
      const res = await fetch("/api/alerts/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ channel, symbol: this.state?.active_symbol || "RELIANCE", message }),
      });
      const json = await res.json();
      if (json.state) this.render(json.state);
    });

    // Collapsed Experimental Derivatives sandbox controls
    document.querySelectorAll(".exp-idx").forEach((btn) => {
      btn.addEventListener("click", async () => {
        document.querySelectorAll(".exp-idx").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        await this._postExpControl({ action: "switch_index", index: btn.dataset.idx });
      });
    });
    $("exp-btn-step").addEventListener("click", () => this._postExpControl({ action: "force_cycle" }));
    $("exp-btn-reset").addEventListener("click", () => this._postExpControl({ action: "reset" }));
    $("exp-input-cap").addEventListener("change", (e) => this._postExpControl({ action: "update_params", max_pair_cap: Number(e.target.value) }));
    $("exp-input-k").addEventListener("change", (e) => this._postExpControl({ action: "update_params", shrinkage_k: Number(e.target.value) }));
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

  async analyzeSymbol(symbol, tf = null) {
    const activeTf = tf || document.querySelector(".tf-btn.active")?.dataset.tf || "5m";
    $("chart-heading").textContent = `Loading ${symbol} (${activeTf})...`;
    document.querySelectorAll("#cash-switcher .idx-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.sym === symbol);
    });
    try {
      const res = await fetch(`/api/analyze/${encodeURIComponent(symbol)}?timeframe=${activeTf}`);
      const json = await res.json();
      if (json.state) this.render(json.state);
    } catch (err) {
      $("chart-error-box").textContent = `Failed to load ${symbol}: ${err.message}`;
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

  async _submitAnalysisPaperOrder() {
    const d = this.state?.analysis?.decision;
    if (!d || !d.entry) return;
    const res = await fetch("/api/paper/order", {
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
    if (json.state) this.render(json.state);
    if (!json.ok && json.error) {
      $("rb-veto-msg").textContent = `VETO: ${json.error}`;
    }
  }

  _setOrderSide(side) {
    this.orderSide = side;
    $("btn-side-buy").classList.toggle("active", side === "BUY");
    $("btn-side-sell").classList.toggle("active", side === "SELL");
    const btn = $("btn-submit-order");
    btn.className = `place-order-btn ${side === "BUY" ? "buy" : "sell"}`;
    btn.textContent = `SUBMIT PAPER ${side} (RISK VETOED)`;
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

  async _submitDeskOrder() {
    const toast = $("order-toast");
    const payload = {
      symbol: $("ord-symbol").value.trim().toUpperCase(),
      side: this.orderSide,
      order_type: $("ord-type").value,
      execution_mode: $("ord-exec-mode").value,
      requested_qty: Number($("ord-qty").value),
      price: Number($("ord-price").value),
      stop_loss: Number($("ord-sl").value),
      target_1: Number($("ord-tgt").value),
      atr: this.selectedStock?.atr_14 || undefined,
      strategy: "MANUAL_DESK",
    };
    try {
      const res = await fetch("/api/order", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const json = await res.json();
      if (json.state) this.render(json.state);
      if (json.ok) {
        toast.className = "order-toast green";
        toast.textContent = `PAPER FILL #${json.trade_id}: ${payload.side} ${json.qty} ${payload.symbol} @ ₹${json.order.entry_price} (Charges ₹${json.charges_inr})`;
      } else {
        toast.className = "order-toast red";
        toast.textContent = `VETOED: ${json.error || "Risk vetoed trade"}`;
      }
    } catch (err) {
      toast.className = "order-toast red";
      toast.textContent = `Network error: ${err.message}`;
    }
  }

  async _squareoffPosition(tradeId) {
    const res = await fetch("/api/squareoff", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ trade_id: tradeId }),
    });
    const json = await res.json();
    if (json.state) this.render(json.state);
    const toast = $("order-toast");
    if (json.ok) {
      toast.className = `order-toast ${json.closed_pnl >= 0 ? "green" : "red"}`;
      toast.textContent = `CLOSED PAPER · NET ${fmtINR(json.closed_pnl, true)}`;
    } else if (json.error) {
      toast.className = "order-toast red";
      toast.textContent = json.error;
    }
  }

  async _loadExperimentalState() {
    const res = await fetch("/api/derivatives/state");
    const json = await res.json();
    this._renderExperimental(json);
  }

  async _postExpControl(body) {
    const res = await fetch("/api/derivatives/control", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const json = await res.json();
    if (json.state) this._renderExperimental(json.state);
  }

  _renderExperimental(exp) {
    if (!exp) return;
    $("exp-spot").textContent = Number(exp.spot || 0).toLocaleString("en-IN", { minimumFractionDigits: 2 });
    $("exp-vix").textContent = Number(exp.vix || 0).toFixed(2);
    $("exp-matched").textContent = `${exp.pair_ladder?.matched_lots ?? 0} LOTS`;
    $("exp-paircost").textContent = fmtINR(exp.pair_ladder?.avg_pair_cost ?? 0);
    $("exp-locked").textContent = fmtINR(exp.pair_ladder?.total_locked ?? 0, true);
    $("exp-residual").textContent = `${exp.pair_ladder?.residual_lots ?? 0} LOTS`;
    $("exp-bayes-p").textContent = `${exp.bayesian?.shrunk_prob ?? 0}%`;
    $("exp-bayes-act").textContent = exp.bayesian?.action || "FLAT";
    drawExpMonteCarloFan($("canvas-exp-mc"), exp.mc_history || [], exp.mc_paths || []);
    const trace = exp.decision_trace || [];
    $("exp-trace-list").innerHTML = trace.length
      ? trace.map((d) => `<div class="trace-item"><span class="trace-ts">${esc(d.ts)}</span><span class="trace-tag t-amber">${esc(d.tag)}</span><span class="trace-msg">${esc(d.msg)}</span><span>SIM</span></div>`).join("")
      : `<div class="pos-empty">Click STEP SIM CYCLE to inspect simulated derivatives trace.</div>`;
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

    // Highlight active cash symbol button if in switcher
    document.querySelectorAll("#cash-switcher .idx-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.sym === activeSym);
    });

    // Live Mode Lock State
    const liveAllowed = Boolean(state.live_orders_enabled);
    $("opt-live-mode").disabled = !liveAllowed;
    $("ord-live-note").textContent = liveAllowed
      ? "LIVE BROKER FLAG ENABLED (ALLOW_LIVE_ORDERS=true). Verify setup before submission."
      : "Live broker routing disabled (ALLOW_LIVE_ORDERS=false). Paper Portfolio & Risk Veto active.";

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
    livePill.innerHTML = `<span class="pulse-dot"></span> ${rb.daily_locked ? "LOCKED" : (state.mode === "PAPER" ? "PAPER · SIM" : "LIVE")}`;

    // Persistent Top Risk Banner
    this._renderRiskBanner(rb);
    // Adapter Health Badges
    this._renderAdapterHealth(state.adapters_health || {});
    // Ticker Strip
    this._renderTicker(scanner.stocks || [], state.news || [], analysis);
    // 3D Watchlist Topology
    this.shell3d.updateTopology(state.topology_3d || []);
    // Wallet Card
    this._renderWallet(risk);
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
    // Live Signal/Paper Fills (Bezier Anchor List)
    this._renderCockpitTrades(decision, state.paper_trades || [], risk);
    // Paper Positions Desk
    this._renderPaperPositions(state.paper_trades || [], risk);
    // News List
    this._renderNewsList(state.news || []);
    // Backtest Scoreboard & Journal
    this._renderScoreboardAndJournal(state.scoreboard || [], state.agent_accuracy || {}, state.journal || []);
    // Alerts
    this._renderAlerts(state.alerts || []);
    // Logs & Status Strip
    this._renderCockpitLogs(state.agent_logs || []);
    this._renderFullLogs(state.agent_logs || []);
    this._renderAgentStatusStrip(state.agent_status || []);

    // Footer P&L (single source of truth)
    $("ftr-pnl").textContent = `SESSION P&L ${fmtINR(risk.session_total_pnl_inr ?? 0, true)} (PAPER · SIMULATED)`;
    $("ftr-pnl").className = (risk.session_total_pnl_inr ?? 0) >= 0 ? "green" : "red";

    if (this.activeView === "cockpit") this._renderCockpitCanvases(state);
    if (this.activeView === "chart") this._drawFullChart();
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
      MARKET_CLOSED_PAPER: ["MARKET CLOSED · PAPER", "badge-cyan", ""],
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

  _renderWallet(risk) {
    const pnl = risk.session_total_pnl_inr ?? 0;
    const pnlEl = $("wallet-pnl");
    pnlEl.textContent = fmtINR(pnl, true);
    pnlEl.className = `pnl-value ${pnl >= 0 ? "green" : "red"}`;

    $("w-capital").textContent = fmtINR(risk.capital_inr ?? 100000).replace(".00", "");
    $("w-used").textContent = fmtINR(risk.used_capital_inr ?? 0).replace(".00", "");
    $("w-trades").textContent = `${risk.trades_today ?? 0}/${risk.max_trades_per_day ?? 3}`;
    $("w-winrate").textContent = risk.win_rate_pct !== null && risk.win_rate_pct !== undefined ? `${risk.win_rate_pct}%` : "—";
    $("w-wl").textContent = `${risk.wins ?? 0} / ${risk.losses ?? 0}`;
    const mtmEl = $("w-mtm");
    mtmEl.textContent = fmtINR(risk.unrealized_mtm_inr ?? 0, true);
    mtmEl.className = `sub-v ${(risk.unrealized_mtm_inr ?? 0) >= 0 ? "green" : "red"}`;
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

    // Indicator Strip
    const vp = ind.volume_profile || {};
    $("indicator-strip").innerHTML = ind.ltp
      ? `
        <span>LTP: <strong>₹${ind.ltp}</strong></span>
        <span>VWAP: <strong>₹${ind.vwap}</strong></span>
        <span>EMA 9/21/50: <strong>${ind.ema9} / ${ind.ema21} / ${ind.ema50}</strong></span>
        <span>RSI(14): <strong>${ind.rsi}</strong></span>
        <span>MACD Hist: <strong>${ind.macd_hist}</strong></span>
        <span>ATR(14): <strong>₹${ind.atr}</strong></span>
        <span>RelVol: <strong>${ind.rel_volume}x</strong></span>
        <span>POC/VA: <strong>₹${vp.poc || 0} / ${vp.val || 0}–${vp.vah || 0}</strong></span>
        <span>ORB 15m: <strong>₹${ind.orb_low}–₹${ind.orb_high}</strong></span>
        <span>PDH/PDL: <strong>₹${ind.pdh} / ₹${ind.pdl}</strong></span>
        <span>CPR: <strong>₹${ind.cpr?.bc || 0}–₹${ind.cpr?.tc || 0}</strong></span>`
      : `<span>Indicator data unavailable for ${esc(sym)}</span>`;

    // Cockpit Confluence Mini Card
    $("conf-card-title").textContent = `CONFLUENCE (${sym})`;
    const active = Boolean(d.signal_active);
    const hasVetoes = (d.risk_vetoes || []).length > 0;
    const badgeTxt = active ? `${d.direction} SIGNAL` : hasVetoes ? "RISK VETOED" : "WAIT (<4/6)";
    const badgeCls = active ? "badge-green" : hasVetoes ? "badge-red" : "badge-amber";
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
    const canLog = Boolean(d.risk_approved && d.entry);
    $("btn-cockpit-paper").disabled = !canLog;
    $("btn-log-paper").disabled = !canLog;

    $("sig-dir").textContent = active ? d.direction : (d.candidate_direction ? `WAIT (${d.candidate_direction})` : "—");
    $("sig-dir").className = `sub-v ${d.candidate_direction === "LONG" ? "green" : d.candidate_direction === "SHORT" ? "red" : ""}`;
    $("sig-entry").textContent = d.entry ? fmtINR(d.entry) : "—";
    $("sig-sl").textContent = d.sl ? fmtINR(d.sl) : "—";
    $("sig-t1").textContent = d.t1 ? fmtINR(d.t1) : "—";
    $("sig-t2").textContent = d.t2 ? fmtINR(d.t2) : "—";
    $("sig-rr").textContent = d.rr ? `1:${d.rr} · ${d.qty_shares || 0} sh` : "—";
    $("sig-agree").textContent = `${d.agreeing_factors ?? 0}/6 (${analysis.confidence ?? 0}%)`;
    $("sig-cost").textContent = d.brokerage_taxes_inr != null ? `₹${d.brokerage_taxes_inr} (${d.cost_pct_of_profit}%)` : "—";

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
    $("hud-session-pnl").textContent = fmtINR(risk.session_total_pnl_inr ?? 0, true);
    $("hud-session-pnl").className = `hv ${(risk.session_total_pnl_inr ?? 0) >= 0 ? "green" : "red"}`;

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
      el.addEventListener("click", () => this.analyzeSymbol(el.dataset.pick));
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

  _renderCockpitTrades(decision, trades, risk) {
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
    (trades || []).slice(0, 6).forEach((t) => {
      const mtm = t.status === "OPEN" ? t.unrealized_pnl_inr : t.net_pnl_inr;
      rows.push({
        pill: `${t.side} ${t.status === "OPEN" ? "OPEN" : "DONE"}`,
        tone: t.status === "OPEN" ? "amber" : (mtm >= 0 ? "green" : "red"),
        title: `${t.symbol} · ${t.qty} sh (PAPER)`,
        detail: `SL ₹${t.current_sl} ${t.breakeven_moved ? "(1R BE)" : ""} · T1 ₹${t.target_1}`,
        px: fmtINR(t.ltp || t.entry_price),
        sub: fmtINR(mtm, true),
      });
    });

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
      : `<div class="empty-msg">No open signals or paper trades yet.</div>`;
  }

  _renderPaperPositions(trades, risk) {
    $("ord-avail-margin").textContent = `AVAIL CASH: ${fmtINR(risk.available_capital_inr ?? 100000).replace(".00", "")}`;
    const mtmEl = $("pos-total-mtm");
    mtmEl.textContent = `OPEN MTM: ${fmtINR(risk.unrealized_mtm_inr ?? 0, true)}`;
    mtmEl.className = `mono-id ${(risk.unrealized_mtm_inr ?? 0) >= 0 ? "green" : "red"}`;

    const listEl = $("positions-list");
    if (!trades.length) {
      listEl.innerHTML = `<div class="pos-empty">No paper positions recorded yet.</div>`;
      return;
    }
    listEl.innerHTML = trades
      .map((t) => {
        const pnl = t.status === "OPEN" ? (t.unrealized_pnl_inr ?? 0) : (t.net_pnl_inr ?? 0);
        const cls = pnl >= 0 ? "green" : "red";
        return `
        <div class="pos-row">
          <div>
            <strong>${esc(t.symbol)}</strong>
            <span class="badge ${t.side === "LONG" ? "badge-green" : "badge-red"}">${esc(t.side)} ${t.qty}</span>
            <span class="badge badge-amber">SIMULATED</span>
            <div class="mono-id">Entry ${fmtINR(t.entry_price)} → LTP ${fmtINR(t.ltp || t.entry_price)} | SL ₹${t.current_sl}${t.breakeven_moved ? " (1R BE)" : ""} | Fees ₹${t.charges_inr}</div>
          </div>
          <div class="${cls}"><strong>${fmtINR(pnl, true)}</strong><div>${esc(t.status)}</div></div>
          <div>${t.status === "OPEN" ? `<button type="button" class="mini-btn red-btn" data-exit-id="${t.id}">EXIT</button>` : "—"}</div>
        </div>`;
      })
      .join("");

    listEl.querySelectorAll("[data-exit-id]").forEach((btn) => {
      btn.addEventListener("click", () => this._squareoffPosition(Number(btn.dataset.exitId)));
    });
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
          this.analyzeSymbol(sym);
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

  _renderAlerts(alerts) {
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
      : `<div class="pos-empty">No Telegram / WhatsApp alerts sent yet.</div>`;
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
    $("agent-status-strip").innerHTML = (statusList || [])
      .map((ag) => {
        const cls = ag.state === "ERROR" ? "ag-err" : ag.state === "RUNNING" ? "ag-run" : "";
        const tsShort = ag.last_run_ist ? (ag.last_run_ist.split(" ")[1] || "") : "—";
        const confTxt = ag.confidence !== null && ag.confidence !== undefined ? `${ag.confidence}%` : "—";
        return `
        <div class="ag-chip ${cls}" title="${esc(ag.summary || "")}${ag.last_error ? ` | ERROR: ${esc(ag.last_error)}` : ""}">
          <span><span class="ag-dot"></span> ${esc(ag.label.split(". ")[1] || ag.label)}</span>
          <span class="mono-id">${esc(ag.state)} · ${confTxt} · ${esc(tsShort)}</span>
        </div>`;
      })
      .join("");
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
        bbst: $("chk-bb-st").checked,
        pivots: $("chk-pivots").checked,
        smc: $("chk-smc").checked,
        patterns: $("chk-patterns").checked,
        vp: $("chk-vp").checked,
      },
      this.hoverIdx
    );
  }
}

window.addEventListener("DOMContentLoaded", () => {
  new UnifiedCockpitApp();
});
