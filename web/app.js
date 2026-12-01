/**
 * web/app.js
 * Connects the 3D Neural Shell, Quant Micro-Charts, and Intraday Desk
 * (Trending Low-Price High-Change Stocks, Order Placement, & Live Internet News)
 * to live NSE Python telemetry.
 */

import { NeuralShell3D } from "/neural_shell.js";
import {
  drawEdgeOscillator,
  drawLadderWalk,
  drawLiquidityCapture,
  drawLateEntry,
  drawQuantBands,
  drawQuantBars,
  drawMonteCarloFan,
  drawFillHeatmap,
  drawCorrelationMatrix,
  drawProbabilityDensity,
} from "/charts.js";

const $ = (id) => document.getElementById(id);

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtINR(v, signed = false) {
  const num = Number(v || 0);
  const absStr = Math.abs(num).toLocaleString("en-IN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (signed) return `${num >= 0 ? "+" : "-"}₹${absStr}`;
  return `₹${absStr}`;
}

class QuantCockpitApp {
  constructor() {
    this.shell3d = new NeuralShell3D(
      $("neural-shell-mount"),
      $("neural-links-canvas")
    );
    this.latestState = null;
    this.activeView = "cockpit";

    // Intraday Desk State
    this.scannerData = { stocks: [], upcoming: [], news: [], updated_ist: "Syncing..." };
    this.scannerFilter = "ALL";
    this.newsFilter = "ALL";
    this.selectedStock = null;
    this.orderSide = "BUY";

    this._bindControls();
    this._bindDeskControls();
    this._connectStream();
    this._loadScanner(false);
    setInterval(() => this._loadScanner(false), 30000);
  }

  _switchView(view) {
    this.activeView = view;
    document.querySelectorAll(".view-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.view === view);
    });

    if (view === "desk") {
      $("view-cockpit").classList.add("hidden");
      $("view-desk").classList.remove("hidden");
      if (!this.scannerData.stocks.length) this._loadScanner(true);
    } else {
      $("view-desk").classList.add("hidden");
      $("view-cockpit").classList.remove("hidden");
      setTimeout(() => {
        this.shell3d.resize();
        if (this.latestState) this._renderCharts(this.latestState);
      }, 30);
    }
  }

  _bindControls() {
    document.querySelectorAll(".view-btn").forEach((btn) => {
      btn.addEventListener("click", () => this._switchView(btn.dataset.view));
    });

    $("btn-quick-order").addEventListener("click", () => {
      this._switchView("desk");
    });

    document.querySelectorAll(".idx-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        document.querySelectorAll(".idx-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        await this._postControl({ action: "switch_index", index: btn.dataset.idx });
      });
    });

    $("btn-force").addEventListener("click", async () => {
      await this._postControl({ action: "force_cycle" });
    });

    $("btn-pause").addEventListener("click", async () => {
      await this._postControl({ action: "toggle_pause" });
    });

    $("input-cap").addEventListener("change", async (e) => {
      await this._postControl({
        action: "update_params",
        max_pair_cap: Number(e.target.value),
      });
    });

    $("input-k").addEventListener("change", async (e) => {
      await this._postControl({
        action: "update_params",
        shrinkage_k: Number(e.target.value),
      });
    });

    window.addEventListener("resize", () => {
      if (this.activeView === "cockpit" && this.latestState) {
        this._renderCharts(this.latestState);
      }
    });
  }

  _bindDeskControls() {
    // Scanner filter pills
    document.querySelectorAll("#scanner-filters .f-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#scanner-filters .f-pill").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        this.scannerFilter = btn.dataset.filter;
        this._renderScannerTable();
      });
    });

    // News filter pills
    document.querySelectorAll("#news-filters .f-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#news-filters .f-pill").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        this.newsFilter = btn.dataset.news;
        this._renderNews();
      });
    });

    $("btn-refresh-scanner").addEventListener("click", () => this._loadScanner(true));

    const doLookup = async () => {
      const raw = $("input-lookup-sym").value.trim().toUpperCase();
      if (!raw) return;
      await this._lookupSymbol(raw);
    };
    $("btn-lookup-sym").addEventListener("click", doLookup);
    $("input-lookup-sym").addEventListener("keydown", (e) => {
      if (e.key === "Enter") doLookup();
    });

    // Order Side Toggle
    $("btn-side-buy").addEventListener("click", () => this._setOrderSide("BUY"));
    $("btn-side-sell").addEventListener("click", () => this._setOrderSide("SELL"));

    // Quick Size Chips
    document.querySelectorAll(".q-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        const amt = Number(chip.dataset.amt || 10000);
        const px = Math.max(1, Number($("ord-price").value) || 50);
        const prod = $("ord-product").value;
        const lev = prod === "MIS" ? 5 : 1;
        const qty = Math.max(1, Math.floor((amt * lev) / px));
        $("ord-qty").value = qty;
        this._updateOrderPreview();
      });
    });

    ["ord-qty", "ord-price", "ord-sl", "ord-tgt", "ord-product", "ord-type"].forEach((id) => {
      $(id).addEventListener("input", () => this._updateOrderPreview());
      $(id).addEventListener("change", () => this._updateOrderPreview());
    });

    $("btn-submit-order").addEventListener("click", () => this._submitOrder());
    $("btn-squareoff-all").addEventListener("click", () => this._squareoffPosition(null));
  }

  _setOrderSide(side) {
    this.orderSide = side;
    $("btn-side-buy").classList.toggle("active", side === "BUY");
    $("btn-side-sell").classList.toggle("active", side === "SELL");

    const submitBtn = $("btn-submit-order");
    submitBtn.className = `place-order-btn ${side === "BUY" ? "buy" : "sell"}`;
    const prod = $("ord-product").value;
    submitBtn.textContent = `⚡ PLACE ${side} ORDER (${prod === "MIS" ? "MIS 5x" : "CNC 1x"})`;

    if (this.selectedStock) {
      const s = this.selectedStock;
      if (side === "BUY") {
        $("ord-sl").value = s.stop_loss.toFixed(2);
        $("ord-tgt").value = s.expected_high.toFixed(2);
      } else {
        $("ord-sl").value = s.expected_high.toFixed(2);
        $("ord-tgt").value = s.expected_low.toFixed(2);
      }
    }
    this._updateOrderPreview();
  }

  _selectStock(stock, side = null) {
    if (!stock) return;
    this.selectedStock = stock;
    $("ord-symbol").value = stock.symbol;
    $("ord-price").value = stock.ltp.toFixed(2);

    // Default intraday sizing ~₹15,000 exposure
    const qty = Math.max(1, Math.round(15000 / Math.max(1, stock.ltp)));
    $("ord-qty").value = qty;

    // Update Selected Stock Cheatsheet HUD
    $("ord-hud-sym").textContent = `${stock.symbol} · ${stock.name.toUpperCase()}`;
    const setupEl = $("ord-hud-setup");
    setupEl.textContent = stock.setup;
    setupEl.className = `badge ${stock.bias === "BULLISH" ? "badge-green" : stock.bias === "BEARISH" ? "badge-red" : "badge-cyan"}`;

    $("ord-hud-ltp").textContent = `₹${stock.ltp.toFixed(2)}`;
    const chgEl = $("ord-hud-chg");
    chgEl.textContent = `${stock.change >= 0 ? "+" : ""}${stock.change.toFixed(2)} (${stock.pct_change >= 0 ? "+" : ""}${stock.pct_change.toFixed(2)}%)`;
    chgEl.className = `sh-chg ${stock.pct_change >= 0 ? "green" : "red"}`;

    $("ord-hud-low").textContent = `LOW ₹${stock.day_low.toFixed(2)}`;
    $("ord-hud-exphi").textContent = `EXP HIGH ₹${stock.expected_high.toFixed(2)} (+${stock.upside_pct.toFixed(1)}%)`;
    $("ord-hud-rangebar").style.width = `${Math.max(5, Math.min(100, stock.range_pos))}%`;

    $("ord-hud-open").textContent = `₹${stock.day_open.toFixed(2)}`;
    $("ord-hud-r1").textContent = `₹${stock.r1.toFixed(2)}`;
    $("ord-hud-s1").textContent = `₹${stock.s1.toFixed(2)}`;
    $("ord-hud-atr").textContent = stock.atr_14.toFixed(2);
    $("ord-hud-rsi").textContent = stock.rsi_14.toFixed(1);
    $("ord-hud-vol").textContent = `${stock.vol_surge.toFixed(2)}x`;

    this._setOrderSide(side || (stock.bias === "BEARISH" ? "SELL" : "BUY"));
    this._renderScannerTable();
  }

  _updateOrderPreview() {
    const qty = Math.max(1, Number($("ord-qty").value) || 1);
    const px = Math.max(0.05, Number($("ord-price").value) || 0);
    const sl = Math.max(0.05, Number($("ord-sl").value) || 0);
    const tgt = Math.max(0.05, Number($("ord-tgt").value) || 0);
    const prod = $("ord-product").value;
    const lev = prod === "MIS" ? 5.0 : 1.0;

    const notional = qty * px;
    const margin = notional / lev;
    const fees = notional * 0.0005;
    const riskPerShare = Math.abs(px - sl);
    const rewardPerShare = Math.abs(tgt - px);
    const maxRisk = qty * riskPerShare;
    const rr = riskPerShare > 0.01 ? (rewardPerShare / riskPerShare).toFixed(1) : "0.0";

    $("ord-req-margin").textContent = `₹${Math.round(margin).toLocaleString("en-IN")}`;
    $("ord-est-fees").textContent = `₹${fees.toFixed(1)}`;
    $("ord-max-risk").textContent = `₹${Math.round(maxRisk).toLocaleString("en-IN")}`;
    $("ord-rr").textContent = `1:${rr}`;

    $("btn-submit-order").textContent = `⚡ PLACE ${this.orderSide} ORDER (${prod === "MIS" ? "MIS 5x" : "CNC 1x"})`;
  }

  async _submitOrder() {
    const payload = {
      symbol: $("ord-symbol").value.trim().toUpperCase(),
      side: this.orderSide,
      product: $("ord-product").value,
      order_type: $("ord-type").value,
      qty: Number($("ord-qty").value),
      price: Number($("ord-price").value),
      stop_loss: Number($("ord-sl").value),
      target: Number($("ord-tgt").value),
    };

    const toast = $("order-toast");
    try {
      const res = await fetch("/api/order", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const json = await res.json();
      if (json.ok) {
        toast.className = "order-toast green";
        toast.textContent = `✓ EXECUTED ${payload.side} ${payload.qty} ${payload.symbol} @ ₹${json.order.entry_price.toFixed(2)} (${json.order.order_id})`;
        if (json.state) this.render(json.state);
      } else {
        toast.className = "order-toast red";
        toast.textContent = `✗ ${json.error || "Order rejected"}`;
      }
    } catch (err) {
      toast.className = "order-toast red";
      toast.textContent = `✗ Network error placing order`;
    }
  }

  async _squareoffPosition(orderId) {
    try {
      const res = await fetch("/api/squareoff", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ order_id: orderId }),
      });
      const json = await res.json();
      if (json.ok && json.state) {
        this.render(json.state);
        const toast = $("order-toast");
        toast.className = `order-toast ${json.closed_pnl >= 0 ? "green" : "red"}`;
        toast.textContent = `✓ CLOSED POSITION · NET REALIZED ${fmtINR(json.closed_pnl, true)}`;
      }
    } catch (err) {
      console.error(err);
    }
  }

  async _loadScanner(forceRefresh = false) {
    try {
      if (forceRefresh) $("scanner-ts").textContent = "REFRESHING...";
      const res = await fetch(`/api/scanner?refresh=${forceRefresh ? "1" : "0"}`);
      const data = await res.json();
      if (!data.ok) return;
      this.scannerData = data;
      $("scanner-ts").textContent = `LIVE · ${data.updated_ist}`;
      if (!this.selectedStock && data.stocks.length) {
        this._selectStock(data.stocks[0], "BUY");
      }
      this._renderScannerTable();
      this._renderUpcoming();
      this._renderNews();
    } catch (err) {
      console.error("Scanner load err:", err);
    }
  }

  async _lookupSymbol(sym) {
    try {
      $("scanner-ts").textContent = `LOOKING UP ${sym}...`;
      const res = await fetch(`/api/stock?symbol=${encodeURIComponent(sym)}`);
      const data = await res.json();
      if (data.ok && data.stock) {
        this.scannerData.stocks = [
          data.stock,
          ...this.scannerData.stocks.filter((s) => s.symbol !== data.stock.symbol),
        ];
        this._selectStock(data.stock, "BUY");
        this._renderScannerTable();
        $("scanner-ts").textContent = `LOADED ${data.stock.symbol} · ₹${data.stock.ltp}`;
      } else {
        $("scanner-ts").textContent = data.error || "Not found";
      }
    } catch (err) {
      console.error(err);
    }
  }

  _renderScannerTable() {
    const tbody = $("scanner-tbody");
    if (!tbody) return;
    let list = [...(this.scannerData.stocks || [])];

    if (this.scannerFilter === "UNDER100") list = list.filter((s) => s.ltp <= 100);
    else if (this.scannerFilter === "UNDER300") list = list.filter((s) => s.ltp <= 300);
    else if (this.scannerFilter === "UPCOMING") list = list.filter((s) => s.is_upcoming || (s.vol_surge >= 1.15 && s.upside_pct >= 1.0));
    else if (this.scannerFilter === "GAINERS") list = list.filter((s) => s.pct_change > 0).sort((a, b) => b.pct_change - a.pct_change);

    tbody.innerHTML = list
      .map((s) => {
        const chgCls = s.pct_change >= 0 ? "green" : "red";
        const setupCls =
          s.setup.includes("BREAKOUT") || s.setup.includes("MOMENTUM") ? "setup-bull" :
          s.setup.includes("UPCOMING") ? "setup-up" :
          s.setup.includes("SHORT") ? "setup-bear" : "setup-neu";
        const isSel = this.selectedStock && this.selectedStock.symbol === s.symbol ? "selected" : "";
        const tierBadge = s.ltp <= 100 ? `<span class="tier-tag">&lt;₹100</span>` : s.ltp <= 250 ? `<span class="tier-tag">&lt;₹250</span>` : "";

        return `
        <tr class="${isSel}" data-sym="${esc(s.symbol)}">
          <td>
            <div class="sym-cell">
              <span class="sym-main">${esc(s.symbol)}${tierBadge}</span>
              <span class="sym-sub">${esc(s.sector)} · Score ${s.priority_score}</span>
            </div>
          </td>
          <td class="num"><strong>₹${s.ltp.toFixed(2)}</strong></td>
          <td class="num ${chgCls}"><strong>${s.pct_change >= 0 ? "+" : ""}${s.pct_change.toFixed(2)}%</strong></td>
          <td class="num cyan">${s.vol_surge.toFixed(2)}x</td>
          <td class="num amber">₹${s.expected_high.toFixed(2)}</td>
          <td class="num red">₹${s.stop_loss.toFixed(2)}</td>
          <td><span class="setup-pill ${setupCls}">${esc(s.setup)}</span></td>
          <td class="act">
            <button class="row-act-btn buy" data-act="BUY" data-sym="${esc(s.symbol)}">B</button>
            <button class="row-act-btn sell" data-act="SELL" data-sym="${esc(s.symbol)}">S</button>
          </td>
        </tr>`;
      })
      .join("");

    tbody.querySelectorAll("tr").forEach((row) => {
      row.addEventListener("click", (e) => {
        const btn = e.target.closest("button");
        const sym = row.dataset.sym;
        const stock = this.scannerData.stocks.find((x) => x.symbol === sym);
        if (!stock) return;
        this._selectStock(stock, btn ? btn.dataset.act : null);
      });
    });
  }

  _renderUpcoming() {
    const grid = $("upcoming-grid");
    if (!grid) return;
    const up = (this.scannerData.upcoming && this.scannerData.upcoming.length
      ? this.scannerData.upcoming
      : (this.scannerData.stocks || []).slice(0, 6)
    ).slice(0, 6);

    grid.innerHTML = up
      .map(
        (s) => `
      <div class="up-card" data-sym="${esc(s.symbol)}">
        <div class="up-top">
          <span class="up-sym">${esc(s.symbol)} <span class="mono-id">₹${s.ltp.toFixed(2)}</span></span>
          <span class="up-chg ${s.pct_change >= 0 ? "green" : "red"}">${s.pct_change >= 0 ? "+" : ""}${s.pct_change.toFixed(2)}%</span>
        </div>
        <div class="up-meta">
          <span>VOL <strong class="cyan">${s.vol_surge.toFixed(2)}x</strong></span>
          <span>RSI <strong>${s.rsi_14.toFixed(0)}</strong></span>
          <span>ATR <strong>${s.atr_14.toFixed(1)}</strong></span>
        </div>
        <div class="up-targets">
          <span>BRK <strong class="green">₹${s.breakout_trigger.toFixed(2)}</strong></span>
          <span>EXP HI <strong class="amber">₹${s.expected_high.toFixed(2)}</strong></span>
        </div>
      </div>`
      )
      .join("");

    grid.querySelectorAll(".up-card").forEach((card) => {
      card.addEventListener("click", () => {
        const stock = this.scannerData.stocks.find((x) => x.symbol === card.dataset.sym);
        if (stock) this._selectStock(stock, "BUY");
      });
    });
  }

  _renderNews() {
    const listEl = $("live-news-list");
    if (!listEl) return;
    let items = this.scannerData.news || [];
    if (this.newsFilter !== "ALL") {
      items = items.filter((n) => n.sentiment === this.newsFilter);
    }
    if (!items.length) {
      listEl.innerHTML = `<div class="pos-empty">Fetching latest Indian market news...</div>`;
      return;
    }

    listEl.innerHTML = items
      .map((n) => {
        const tickersHtml = (n.tickers || [])
          .map((t) => `<button class="news-tkr-btn" data-tkr="${esc(t)}">${esc(t)}</button>`)
          .join("");
        return `
        <article class="news-item n-${n.tone}">
          <div class="news-meta">
            <span><strong>${esc(n.source)}</strong> · ${esc(n.pub_ist)}</span>
            <span class="badge badge-${n.tone}">${esc(n.sentiment)}</span>
          </div>
          <a class="news-title" href="${esc(n.link)}" target="_blank" rel="noopener noreferrer">${esc(n.title)}</a>
          ${tickersHtml ? `<div class="news-tickers">${tickersHtml}</div>` : ""}
        </article>`;
      })
      .join("");

    listEl.querySelectorAll(".news-tkr-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tkr = btn.dataset.tkr;
        if (tkr && !["NIFTY", "SENSEX", "BANKNIFTY"].includes(tkr)) {
          this._lookupSymbol(tkr);
        }
      });
    });
  }

  _renderEquityPositions(equityDesk) {
    if (!equityDesk) return;
    $("ord-avail-margin").textContent = `AVAIL MARGIN: ₹${Math.round(equityDesk.available_margin).toLocaleString("en-IN")}`;
    const mtm = equityDesk.unrealized_mtm || 0;
    const mtmEl = $("pos-total-mtm");
    mtmEl.textContent = `MTM: ${fmtINR(mtm, true)}`;
    mtmEl.className = `mono-id ${mtm >= 0 ? "green" : "red"}`;

    const listEl = $("positions-list");
    if (!listEl) return;
    const positions = equityDesk.positions || [];
    if (!positions.length) {
      listEl.innerHTML = `<div class="pos-empty">No open equity positions. Click any stock on the left and hit PLACE ORDER!</div>`;
      return;
    }

    listEl.innerHTML = positions
      .map((p) => {
        const cls = p.mtm_pnl >= 0 ? "green" : "red";
        return `
        <div class="pos-row">
          <div>
            <strong>${esc(p.symbol)}</strong>
            <span class="badge ${p.side === "BUY" ? "badge-green" : "badge-red"}">${p.side} ${p.qty}</span>
            <span class="mono-id">${p.product} · Avg ₹${p.entry_price.toFixed(2)} → LTP ₹${p.ltp.toFixed(2)}</span>
          </div>
          <div class="${cls}"><strong>${fmtINR(p.mtm_pnl, true)}</strong> (${p.pct_pnl >= 0 ? "+" : ""}${p.pct_pnl.toFixed(2)}%)</div>
          <button class="mini-btn red-btn btn-exit-pos" data-oid="${esc(p.order_id)}">EXIT</button>
        </div>`;
      })
      .join("");

    listEl.querySelectorAll(".btn-exit-pos").forEach((btn) => {
      btn.addEventListener("click", () => this._squareoffPosition(btn.dataset.oid));
    });
  }

  async _postControl(body) {
    try {
      const res = await fetch("/api/control", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const json = await res.json();
      if (json.ok && json.state) this.render(json.state);
    } catch (err) {
      console.error("Control error:", err);
    }
  }

  _connectStream() {
    fetch("/api/state")
      .then((r) => r.json())
      .then((state) => this.render(state))
      .catch(() => {});

    const es = new EventSource("/api/stream");
    es.onmessage = (ev) => {
      try {
        const state = JSON.parse(ev.data);
        this.render(state);
      } catch (e) {
        console.error("SSE parse err:", e);
      }
    };
    es.onerror = () => {
      setTimeout(() => {
        if (es.readyState === EventSource.CLOSED) this._connectStream();
      }, 2000);
    };
  }

  render(state) {
    this.latestState = state;
    const { market, wallet, pair_ladder, bayesian, indicators, equity_desk } = state;

    // 1) Update 3D Neural Shell telemetry
    this.shell3d.updateTelemetry(state);

    // 2) Header KPIs
    $("hdr-spot").textContent = Number(market.spot).toLocaleString("en-IN", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    const chgEl = $("hdr-spot-chg");
    chgEl.textContent = `${market.change >= 0 ? "▲" : "▼"} ${market.change_pct >= 0 ? "+" : ""}${market.change_pct.toFixed(2)}%`;
    chgEl.className = `kpi-lbl ${market.change >= 0 ? "green" : "red"}`;

    $("hdr-ratio").textContent = `${wallet.pair_ratio.toFixed(2)}x`;
    $("hdr-gap").textContent = `₹${pair_ladder.pair_gap.toFixed(2)}`;
    $("hdr-avg-pair").textContent = `₹${pair_ladder.avg_pair_cost.toFixed(2)}`;
    $("hdr-winrate").textContent = `${wallet.win_rate.toFixed(1)}%`;
    $("hdr-clock").textContent = state.ist_time;

    const livePill = $("live-pill");
    const pauseBtn = $("btn-pause");
    if (state.paused) {
      livePill.className = "live-pill paused";
      livePill.innerHTML = "PAUSED";
      pauseBtn.textContent = "▶ RESUME";
    } else {
      livePill.className = "live-pill";
      livePill.innerHTML = '<span class="pulse-dot"></span> LIVE';
      pauseBtn.textContent = "⏸ PAUSE";
    }

    if (document.activeElement !== $("input-cap")) $("input-cap").value = market.max_pair_cap;
    if (document.activeElement !== $("input-k")) $("input-k").value = market.shrinkage_k;

    // 3) Live feed ticker (mixes Pair Ladder + Top Low-Price Trending Stock alerts!)
    if (state.ticker_items && state.ticker_items.length) {
      const moverAlerts = (equity_desk?.top_movers || []).slice(0, 3).map(
        (m) => `🔥 ${m.symbol} ₹${m.ltp} (${m.pct_change >= 0 ? "+" : ""}${m.pct_change}% · VOL ${m.vol_surge}x · EXP HI ₹${m.expected_high})`
      );
      const joined = [...moverAlerts, ...state.ticker_items].join("   •   ");
      $("ticker-content").textContent = `${joined}   •   ${joined}`;
    }

    // 4) Equity Open Positions MTM
    this._renderEquityPositions(equity_desk);

    // Update footer PnL
    $("ftr-pnl").textContent = `SESSION PNL ${fmtINR(wallet.pnl, true)}`;

    if (this.activeView !== "cockpit") return;

    // 5) Wallet / Capital card
    const pnlEl = $("wallet-pnl");
    pnlEl.textContent = fmtINR(wallet.pnl, true);
    pnlEl.className = `pnl-value ${wallet.pnl >= 0 ? "green" : "red"}`;
    $("w-avg-fill").textContent = `₹${Number(wallet.avg_fill).toLocaleString("en-IN")}`;
    $("w-med-fill").textContent = `₹${Number(wallet.med_fill).toLocaleString("en-IN")}`;
    $("w-trades-hr").textContent = wallet.trades_hr.toFixed(1);
    $("w-winrate").textContent = `${wallet.win_rate.toFixed(1)}%`;
    $("w-lag").textContent = `+${wallet.second_leg_lag}s`;
    $("w-vix").textContent = market.vix.toFixed(2);

    // 6) Oscillator & Late Entry side readouts
    $("osc-locked").textContent = `+₹${pair_ladder.locked_per_lot.toFixed(2)}`;
    $("osc-gap").textContent = `₹${pair_ladder.pair_gap.toFixed(2)}`;
    $("osc-ev").textContent = `₹${bayesian.expected_value.toFixed(2)}`;
    $("osc-pnl").textContent = `+₹${Math.round(pair_ladder.total_locked).toLocaleString("en-IN")}`;

    $("lw-sym").textContent = `${market.index} ${market.strike} PE`;
    $("lw-px").textContent = `₹${pair_ladder.avg_pair_cost.toFixed(2)}`;

    const tiersEl = $("ladder-tiers");
    if (pair_ladder.rungs && pair_ladder.rungs.length) {
      const items = pair_ladder.rungs.slice(0, 3).map((r) => {
        const cls = r.status === "MATCHED" ? "green" : "red";
        const lbl = r.status === "MATCHED" ? `${r.lots}L @ ₹${r.opp_price}` : `SKIP ₹${r.opp_price}`;
        return `<div class="tier-row"><span>RUNG 0${r.rung}</span><span class="${cls}">${lbl}</span></div>`;
      });
      items.push(`<div class="tier-row"><span>RESIDUAL</span><span class="amber">${pair_ladder.residual_lots} LOTS</span></div>`);
      tiersEl.innerHTML = items.join("");
    }

    $("liq-ratio").textContent = `${wallet.pair_ratio.toFixed(2)}x`;
    $("liq-atr").textContent = indicators.atr.toFixed(1);
    $("late-vwap").textContent = Math.round(indicators.vwap).toLocaleString("en-IN");
    $("late-rsi").textContent = indicators.rsi.toFixed(1);
    $("late-shrink").textContent = `${bayesian.shrunk_prob.toFixed(1)}%`;

    // 7) Neural Shell HUD Overlays
    $("hud-active-leg").textContent = wallet.open_legs > 0
      ? `${wallet.open_legs}L ${market.index} ${market.strike}`
      : `${market.index} ${market.strike} READY`;
    const bCls = bayesian.action === "HOLD" ? "green" : bayesian.action === "DUMP" ? "red" : "cyan";
    const hudB = $("hud-bayes");
    hudB.textContent = `p = ${bayesian.shrunk_prob.toFixed(1)}% · ${bayesian.action}`;
    hudB.className = `hud-val ${bCls}`;

    $("hud-matched").textContent = `${pair_ladder.matched_lots} LOTS`;
    $("hud-paircost").textContent = `₹${pair_ladder.avg_pair_cost.toFixed(2)}`;
    $("hud-locked").textContent = `+₹${pair_ladder.total_locked.toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
    $("hud-resev").textContent = `₹${bayesian.expected_value.toFixed(2)} (${bayesian.action})`;

    // 8) Live Trades list
    $("lt-count").textContent = `${state.live_trades.length} EVENTS`;
    $("live-trades-list").innerHTML = state.live_trades
      .map(
        (t) => `
      <div class="trade-row tone-${t.tone}" data-tone="${t.tone}">
        <span class="trade-pill pill-${t.tone}">${esc(t.pill)}</span>
        <div class="trade-main">
          <span class="trade-contract">${esc(t.contract)} · ${esc(t.id)}</span>
          <span class="trade-detail">${t.lots} · ${esc(t.detail)}</span>
        </div>
        <div class="trade-right">
          <div class="trade-px">₹${t.price.toFixed(2)}</div>
          <div class="trade-amt">₹${Math.round(t.amount).toLocaleString("en-IN")}</div>
        </div>
      </div>`
      )
      .join("");

    // 9) Decision Trace log
    $("decision-trace-list").innerHTML = state.decision_trace
      .map(
        (d) => `
      <div class="trace-item">
        <span class="trace-ts">${esc(d.ts)}</span>
        <span class="trace-tag t-${esc(d.color)}">${esc(d.tag)}</span>
        <span class="trace-msg">${esc(d.msg)}</span>
      </div>`
      )
      .join("");

    // 10) Fill Arrival & Micro-charts
    $("fa-rate").textContent = `${(wallet.trades_hr / 60).toFixed(1)}/MIN`;
    $("fa-hr").textContent = `${Math.round(wallet.trades_hr)}/HR`;
    $("fa-lot").textContent = String(market.lot_size);

    this._renderCharts(state);
  }

  _renderCharts(state) {
    const { charts, indicators, bayesian, market } = state;
    drawEdgeOscillator($("canvas-edge-osc"), charts.edge_oscillator);
    drawLadderWalk($("canvas-ladder-walk"), charts.ladder_walk, market.max_pair_cap);
    drawLiquidityCapture($("canvas-liq-cap"), charts.liquidity_capture);
    drawLateEntry($("canvas-late-entry"), charts.late_entry);
    drawQuantBands($("canvas-qm-bands"), charts.mc_history);
    drawQuantBars($("canvas-qm-bars"), indicators.weights);
    drawMonteCarloFan($("canvas-mc-fan"), charts.mc_history, charts.mc_paths);
    drawFillHeatmap($("canvas-fill-heatmap"), charts.fill_heatmap, charts.heatmap_rows);
    drawCorrelationMatrix($("canvas-corr-matrix"), charts.corr_matrix);
    drawProbabilityDensity($("canvas-pdf-curve"), bayesian.shrunk_prob);
  }
}

window.addEventListener("DOMContentLoaded", () => {
  new QuantCockpitApp();
});
