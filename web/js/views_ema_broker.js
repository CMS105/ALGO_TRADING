/**
 * web/js/views_ema_broker.js
 * - #/ema-crossovers      : EMA 20/200 Crossover Monitor
 * - #/broker-integration  : Read-Only Groww Broker Integration
 */

import { esc, fmtINR } from "/js/branding.js";
import { showToast, safeRenderWidget } from "/js/ui.js";

export function mountEmaCrossovers(mountEl, store, router) {
  let events = [];
  let loading = false;
  let filterType = "";
  let filterTf = "";
  let filterSym = "";
  let filterStrength = "";

  const loadEvents = async () => {
    loading = true;
    render();
    try {
      const qs = new URLSearchParams();
      if (filterType) qs.set("event_type", filterType);
      if (filterTf) qs.set("timeframe", filterTf);
      if (filterSym) qs.set("symbol", filterSym);
      const res = await store._apiJson(`/api/ema-crossovers?${qs.toString()}`);
      events = res?.events || [];
    } catch (err) {
      showToast(`EMA crossover load error: ${err.message}`, "neg");
    } finally {
      loading = false;
      render();
    }
  };

  const render = () => safeRenderWidget(mountEl, () => {
    const filtered = events.filter((ev) => !filterStrength || String(ev.confirmation_strength || "").toUpperCase() === filterStrength);
    const bullish = filtered.filter((e) => e.event_type === "BULLISH_CROSSOVER");
    const bearish = filtered.filter((e) => e.event_type === "BEARISH_CROSSOVER");

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">EMA 20 / 200 Crossover Monitor</h1>
          <p class="dx-sub">Confirmed EMA 20 vs EMA 200 crossovers across NSE/BSE equities (technical event alerts, not auto-orders).</p>
        </div>
        <div class="dx-row-gap">
          <span class="dx-badge pos">Bullish: ${bullish.length}</span>
          <span class="dx-badge neg">Bearish: ${bearish.length}</span>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="ema-scan-btn" ${loading ? "disabled" : ""}>${loading ? "Scanning..." : "Scan Crossovers Now"}</button>
        </div>
      </div>

      <section class="dx-card">
        <div class="dx-row-gap" style="flex-wrap:wrap;margin-bottom:14px;">
          <select id="ema-f-type" class="dx-input" style="max-width:190px;">
            <option value="">All Signals</option>
            <option value="BULLISH_CROSSOVER" ${filterType === "BULLISH_CROSSOVER" ? "selected" : ""}>Bullish Crossover</option>
            <option value="BEARISH_CROSSOVER" ${filterType === "BEARISH_CROSSOVER" ? "selected" : ""}>Bearish Crossover</option>
          </select>
          <select id="ema-f-tf" class="dx-input" style="max-width:130px;">
            <option value="">All Timeframes</option>
            <option value="5m" ${filterTf === "5m" ? "selected" : ""}>5m</option>
            <option value="15m" ${filterTf === "15m" ? "selected" : ""}>15m</option>
            <option value="1h" ${filterTf === "1h" ? "selected" : ""}>1h</option>
            <option value="1d" ${filterTf === "1d" ? "selected" : ""}>1d</option>
          </select>
          <select id="ema-f-str" class="dx-input" style="max-width:160px;">
            <option value="">All Strengths</option>
            <option value="STRONG" ${filterStrength === "STRONG" ? "selected" : ""}>STRONG</option>
            <option value="MODERATE" ${filterStrength === "MODERATE" ? "selected" : ""}>MODERATE</option>
            <option value="WEAK" ${filterStrength === "WEAK" ? "selected" : ""}>WEAK</option>
          </select>
          <input id="ema-f-sym" class="dx-input" style="max-width:180px;" placeholder="Filter symbol..." value="${esc(filterSym)}" />
          <button type="button" class="dx-btn-outline dx-btn-sm" id="ema-apply-btn">Apply</button>
        </div>

        <div class="dx-table-wrap">
          <table class="dx-table">
            <thead>
              <tr>
                <th>Symbol</th><th>Signal</th><th>TF</th><th>Price</th><th>EMA 20</th><th>EMA 200</th><th>Volume</th><th>RSI</th><th>VWAP</th><th>Strength</th><th>Detected (IST)</th><th>Chart</th>
              </tr>
            </thead>
            <tbody>
              ${filtered.length ? filtered.map((ev) => {
                const isBull = ev.event_type === "BULLISH_CROSSOVER";
                return `
                  <tr>
                    <td><strong>${esc(ev.symbol)}</strong><div class="dx-muted-sm">${esc(ev.stock_name || "")}</div></td>
                    <td><span class="dx-badge ${isBull ? "pos" : "neg"}">${isBull ? "BULLISH" : "BEARISH"}</span></td>
                    <td>${esc(String(ev.timeframe || "").toUpperCase())}</td>
                    <td>${fmtINR(ev.price)}</td>
                    <td>${fmtINR(ev.ema_20)}</td>
                    <td>${fmtINR(ev.ema_200)}</td>
                    <td><span class="dx-badge ${ev.volume_confirmed ? "pos" : "neutral"}">${ev.volume_confirmed ? "CONFIRMED" : "LOW VOL"}</span></td>
                    <td>${Number(ev.rsi_14 || 50).toFixed(1)}</td>
                    <td>${esc(ev.vwap_position || "-")}</td>
                    <td>${esc(ev.confirmation_strength || "MODERATE")}</td>
                    <td class="dx-muted-sm">${esc(ev.detected_ist || ev.candle_ts || "")}</td>
                    <td><button type="button" class="dx-btn-ghost dx-btn-xs ema-open-chart" data-sym="${esc(ev.symbol)}" data-tf="${esc(ev.timeframe || "15m")}">Chart</button></td>
                  </tr>`;
              }).join("") : `<tr><td colspan="12" class="dx-muted-sm">No confirmed EMA 20/200 crossovers recorded yet. Click "Scan Crossovers Now" or wait for market scan.</td></tr>`}
            </tbody>
          </table>
        </div>
      </section>`;

    mountEl.querySelector("#ema-apply-btn")?.addEventListener("click", () => {
      filterType = mountEl.querySelector("#ema-f-type")?.value || "";
      filterTf = mountEl.querySelector("#ema-f-tf")?.value || "";
      filterStrength = mountEl.querySelector("#ema-f-str")?.value || "";
      filterSym = (mountEl.querySelector("#ema-f-sym")?.value || "").trim().toUpperCase();
      loadEvents();
    });
    mountEl.querySelector("#ema-scan-btn")?.addEventListener("click", async () => {
      loading = true;
      render();
      try {
        const res = await store._apiJson("/api/ema-crossovers/scan", { method: "POST" });
        showToast(`EMA scan complete: ${(res?.new_events || []).length} new crossover(s)`, "pos");
        await loadEvents();
      } catch (err) {
        showToast(`EMA scan error: ${err.message}`, "neg");
        loading = false;
        render();
      }
    });
    mountEl.querySelectorAll(".ema-open-chart").forEach((btn) => {
      btn.addEventListener("click", () => {
        store.selectSymbol?.(btn.dataset.sym, btn.dataset.tf || "15m");
        router.navigate("pro-chart");
      });
    });
  });

  loadEvents();
  return () => {};
}

export function mountBrokerIntegration(mountEl, store) {
  let state = null;
  let busy = false;
  let authChecked = false;
  let needsPin = true;
  let pinUnlocked = false;
  let brokerPinToken = "";
  let pinError = "";

  const pinHeaders = (extra = {}) => (
    brokerPinToken ? { ...extra, "X-Broker-Pin-Token": brokerPinToken } : { ...extra }
  );

  const loadStatus = async () => {
    try {
      state = await store._apiJson("/api/broker/groww/status", { headers: pinHeaders() });
    } catch (err) {
      if (String(err?.message || "").toLowerCase().includes("pin")) {
        pinUnlocked = false;
        brokerPinToken = "";
        pinError = err.message;
      } else {
        showToast(`Groww status error: ${err.message}`, "neg");
      }
    }
    render();
  };

  const render = () => safeRenderWidget(mountEl, () => {
    if (!authChecked) {
      mountEl.innerHTML = `<section class="dx-card"><p class="dx-muted-sm">Checking Groww Broker security gate...</p></section>`;
      return;
    }

    if (needsPin && !pinUnlocked) {
      mountEl.innerHTML = `
        <div class="dx-page-head">
          <div>
            <h1 class="dx-h1">Broker Integration — Groww</h1>
            <p class="dx-sub">Enter your 4-digit DHANVIX PIN each time you open Groww Broker Integration.</p>
          </div>
          <span class="dx-badge gold">PIN PROTECTED</span>
        </div>
        <section class="dx-card" style="max-width:440px;">
          <div class="dx-card-head"><h2>Unlock Groww Broker Tab</h2></div>
          <p class="dx-muted-sm" style="margin-bottom:12px;">Your Groww API connection, holdings, positions, and funds are locked behind your 4-digit PIN.</p>
          <form id="groww-pin-form" class="dx-col-gap">
            <div class="dx-field">
              <label for="grw-pin-input">4-Digit PIN</label>
              <input id="grw-pin-input" class="dx-input" type="password" inputmode="numeric" pattern="\\d{4}" maxlength="4" required autofocus autocomplete="off" placeholder="••••" />
            </div>
            ${pinError ? `<div class="dx-why-box" style="border-left-color:var(--neg);color:var(--neg);">${esc(pinError)}</div>` : ""}
            <button type="submit" class="dx-btn-gold dx-btn-sm" ${busy ? "disabled" : ""}>Unlock Broker Integration</button>
          </form>
        </section>`;

      mountEl.querySelector("#groww-pin-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const pin = mountEl.querySelector("#grw-pin-input")?.value?.trim() || "";
        if (!/^\d{4}$/.test(pin)) {
          pinError = "Enter your 4-digit PIN.";
          render();
          return;
        }
        busy = true; pinError = ""; render();
        try {
          const res = await fetch("/api/broker/groww/unlock-pin", {
            method: "POST",
            headers: store._authHeaders({ "Content-Type": "application/json" }),
            body: JSON.stringify({ pin }),
          });
          const data = await res.json().catch(() => ({}));
          if (!res.ok) throw new Error(data.detail || "Invalid 4-digit PIN.");
          brokerPinToken = String(data.broker_pin_token || "");
          pinUnlocked = true;
          pinError = "";
          await loadStatus();
        } catch (err) {
          pinError = err.message || "Invalid 4-digit PIN.";
        } finally {
          busy = false;
          render();
        }
      });
      return;
    }

    const conn = state?.connection || {};
    const status = String(conn.status || "DISCONNECTED").toUpperCase();
    const isConn = status === "CONNECTED";
    const snap = conn.snapshot || {};
    const funds = snap.funds || {};
    const holdings = snap.holdings || [];
    const positions = snap.positions || [];
    const logs = state?.audit_logs || [];
    const badgeCls = isConn ? "pos" : (status === "ERROR" ? "neg" : "neutral");

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Broker Integration — Groww</h1>
          <p class="dx-sub">Read-only Groww account connection via official Groww SDK. Strictly separated from DHANVIX paper trading (ALLOW_LIVE_ORDERS=false).</p>
        </div>
        <div class="dx-row-gap">
          <span class="dx-badge gold">READ-ONLY</span>
          <span class="dx-badge ${badgeCls}">${esc(status)}</span>
          ${needsPin ? `<button type="button" class="dx-btn-ghost dx-btn-xs" id="grw-lock-tab">Lock Tab</button>` : ""}
        </div>
      </div>

      <div class="dx-grid-2">
        <section class="dx-card">
          <div class="dx-card-head">
            <h2>Groww Connection</h2>
            <span class="dx-muted-sm">${esc(conn.key_masked || "Not connected")}</span>
          </div>
          <div class="dx-stat-grid" style="margin-bottom:14px;">
            <div class="dx-stat"><span>Status</span><strong>${esc(status)}</strong></div>
            <div class="dx-stat"><span>Plan / Mode</span><strong>${esc(conn.subscription_type || "READ_ONLY")}</strong></div>
            <div class="dx-stat"><span>Last Sync</span><strong>${esc(conn.last_sync_ist || "Never")}</strong></div>
            <div class="dx-stat"><span>Permissions</span><strong>${esc((conn.permissions || []).length ? `${conn.permissions.length} read scopes` : "None")}</strong></div>
          </div>
          ${conn.last_error ? `<div class="dx-why-box" style="margin-bottom:12px;border-left-color:var(--neg);">Last error: ${esc(conn.last_error)}</div>` : ""}

          <form id="groww-connect-form" class="dx-col-gap">
            <div class="dx-field">
              <label for="grw-key">Groww API Key (encrypted at rest on server)</label>
              <input id="grw-key" class="dx-input" type="password" autocomplete="off" placeholder="Enter Groww API Key" />
            </div>
            <div class="dx-field">
              <label for="grw-sec">Groww API Secret</label>
              <input id="grw-sec" class="dx-input" type="password" autocomplete="off" placeholder="Enter Groww API Secret" />
            </div>
            <div class="dx-row-gap" style="flex-wrap:wrap;">
              <button type="submit" class="dx-btn-gold dx-btn-sm" ${busy ? "disabled" : ""}>${isConn ? "Replace & Connect Groww" : "Connect Groww"}</button>
              <button type="button" class="dx-btn-outline dx-btn-sm" id="grw-test" ${busy || !isConn ? "disabled" : ""}>Test Connection</button>
              <button type="button" class="dx-btn-outline dx-btn-sm" id="grw-sync" ${busy || !isConn ? "disabled" : ""}>Sync Account</button>
              <button type="button" class="dx-btn-ghost dx-btn-sm" id="grw-disc" ${busy || !isConn ? "disabled" : ""}>Disconnect</button>
            </div>
          </form>
        </section>

        <section class="dx-card">
          <div class="dx-card-head">
            <h2>Groww Account Summary &amp; Funds</h2>
            <span class="dx-muted-sm">${esc(snap.synced_ist || "Awaiting sync")}</span>
          </div>
          <div class="dx-stat-grid">
            <div class="dx-stat"><span>Available Cash</span><strong>${fmtINR(funds.available_cash || 0)}</strong></div>
            <div class="dx-stat"><span>Used Margin</span><strong>${fmtINR(funds.used_margin || 0)}</strong></div>
            <div class="dx-stat"><span>Holdings Value</span><strong>${fmtINR(funds.holdings_value || 0)}</strong></div>
            <div class="dx-stat"><span>Holdings P&amp;L</span><strong class="${Number(funds.holdings_pnl || 0) >= 0 ? "pos" : "neg"}">${fmtINR(funds.holdings_pnl || 0)}</strong></div>
            <div class="dx-stat"><span>Positions Realized</span><strong>${fmtINR(funds.positions_realized_pnl || 0)}</strong></div>
            <div class="dx-stat"><span>Positions Unrealized</span><strong>${fmtINR(funds.positions_unrealized_pnl || 0)}</strong></div>
          </div>
        </section>
      </div>

      <section class="dx-card" style="margin-top:16px;">
        <div class="dx-card-head"><h2>Groww Holdings (${holdings.length})</h2></div>
        <div class="dx-table-wrap">
          <table class="dx-table">
            <thead><tr><th>Symbol</th><th>Qty</th><th>Avg Price</th><th>LTP</th><th>Current Value</th><th>P&amp;L</th></tr></thead>
            <tbody>
              ${holdings.length ? holdings.map((h) => `
                <tr>
                  <td><strong>${esc(h.symbol)}</strong></td>
                  <td>${h.quantity}</td>
                  <td>${fmtINR(h.average_price)}</td>
                  <td>${fmtINR(h.ltp)}</td>
                  <td>${fmtINR(h.current_value)}</td>
                  <td class="${Number(h.pnl || 0) >= 0 ? "pos" : "neg"}">${fmtINR(h.pnl)}</td>
                </tr>`).join("") : `<tr><td colspan="6" class="dx-muted-sm">No Groww holdings synced yet.</td></tr>`}
            </tbody>
          </table>
        </div>
      </section>

      <section class="dx-card" style="margin-top:16px;">
        <div class="dx-card-head"><h2>Groww Open Positions (${positions.length})</h2></div>
        <div class="dx-table-wrap">
          <table class="dx-table">
            <thead><tr><th>Symbol</th><th>Direction</th><th>Product</th><th>Qty</th><th>Avg Price</th><th>LTP</th><th>Realized</th><th>Unrealized</th></tr></thead>
            <tbody>
              ${positions.length ? positions.map((p) => `
                <tr>
                  <td><strong>${esc(p.symbol)}</strong></td>
                  <td><span class="dx-badge ${p.direction === "LONG" ? "pos" : "neg"}">${esc(p.direction)}</span></td>
                  <td>${esc(p.product)}</td>
                  <td>${p.quantity}</td>
                  <td>${fmtINR(p.average_price)}</td>
                  <td>${fmtINR(p.ltp)}</td>
                  <td>${fmtINR(p.realized_pnl)}</td>
                  <td class="${Number(p.unrealized_pnl || 0) >= 0 ? "pos" : "neg"}">${fmtINR(p.unrealized_pnl)}</td>
                </tr>`).join("") : `<tr><td colspan="8" class="dx-muted-sm">No Groww positions synced yet.</td></tr>`}
            </tbody>
          </table>
        </div>
      </section>

      <section class="dx-card" style="margin-top:16px;">
        <div class="dx-card-head"><h2>API Connection &amp; Sync Logs</h2></div>
        <div class="dx-table-wrap">
          <table class="dx-table">
            <thead><tr><th>Time (IST)</th><th>Event</th><th>Status</th><th>Detail</th></tr></thead>
            <tbody>
              ${logs.length ? logs.map((l) => `
                <tr>
                  <td class="dx-muted-sm">${esc(l.created_ist)}</td>
                  <td>${esc(l.event_type)}</td>
                  <td><span class="dx-badge ${l.status === "OK" ? "pos" : "neg"}">${esc(l.status)}</span></td>
                  <td>${esc(l.detail)}</td>
                </tr>`).join("") : `<tr><td colspan="4" class="dx-muted-sm">No broker audit logs yet.</td></tr>`}
            </tbody>
          </table>
        </div>
      </section>`;

    mountEl.querySelector("#groww-connect-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const api_key = mountEl.querySelector("#grw-key")?.value?.trim() || "";
      const api_secret = mountEl.querySelector("#grw-sec")?.value?.trim() || "";
      if (!api_key || !api_secret) {
        showToast("Enter both Groww API Key and API Secret", "neg");
        return;
      }
      busy = true; render();
      try {
        await store._apiJson("/api/broker/groww/connect", {
          method: "POST",
          headers: pinHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ api_key, api_secret }),
        });
        showToast("Groww connected & synced (read-only)", "pos");
        await loadStatus();
      } catch (err) {
        showToast(`Connect failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });

    mountEl.querySelector("#grw-lock-tab")?.addEventListener("click", () => {
      pinUnlocked = false;
      brokerPinToken = "";
      state = null;
      pinError = "";
      render();
    });

    mountEl.querySelector("#grw-test")?.addEventListener("click", async () => {
      busy = true; render();
      try {
        await store._apiJson("/api/broker/groww/test", { method: "POST", headers: pinHeaders() });
        showToast("Groww connection test OK", "pos");
        await loadStatus();
      } catch (err) {
        showToast(`Test failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });

    mountEl.querySelector("#grw-sync")?.addEventListener("click", async () => {
      busy = true; render();
      try {
        await store._apiJson("/api/broker/groww/sync", { method: "POST", headers: pinHeaders() });
        showToast("Groww account synced", "pos");
        await loadStatus();
      } catch (err) {
        showToast(`Sync failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });

    mountEl.querySelector("#grw-disc")?.addEventListener("click", async () => {
      busy = true; render();
      try {
        await store._apiJson("/api/broker/groww/disconnect", { method: "POST", headers: pinHeaders() });
        showToast("Groww disconnected", "gold");
        await loadStatus();
      } catch (err) {
        showToast(`Disconnect failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });
  });

  render();
  fetch("/api/auth/status", { cache: "no-store" })
    .then((r) => r.json())
    .then((st) => {
      authChecked = true;
      needsPin = Boolean(st?.registered);
      if (!needsPin) {
        pinUnlocked = true;
        loadStatus();
      } else {
        render();
      }
    })
    .catch(() => {
      authChecked = true;
      needsPin = true;
      render();
    });
  return () => {
    pinUnlocked = false;
    brokerPinToken = "";
    state = null;
  };
}


export function mountDailyReports(mountEl, store) {
  let reports = [];
  let latest = null;
  let scheduledTime = "17:00";
  let predSummary = null;
  let aiSummary = null;
  let busy = false;
  let filterDate = "";
  let searchQ = "";

  const loadReports = async () => {
    try {
      const qs = new URLSearchParams();
      if (filterDate) qs.set("date", filterDate);
      if (searchQ) qs.set("q", searchQ);
      const [res, predRes, aiRes] = await Promise.all([
        store._apiJson(`/api/daily-reports?${qs.toString()}`),
        store._apiJson("/api/predictions/performance/summary").catch(() => null),
        store._apiJson("/api/ai-learning/summary").catch(() => null),
      ]);
      reports = res?.reports || [];
      latest = res?.latest || reports[0] || null;
      scheduledTime = res?.scheduled_time_ist || "17:00";
      predSummary = predRes?.summary || null;
      aiSummary = aiRes?.summary || null;
    } catch (err) {
      showToast(`Daily reports load error: ${err.message}`, "neg");
    }
    render();
  };

  const render = () => safeRenderWidget(mountEl, () => {
    const l = latest || {};
    const pnl = Number(l.paper_net_pnl_inr || 0);
    const pa = predSummary || {};
    const paCounts = pa.counts || {};
    const paMet = pa.metrics || {};
    const paEval = Number(paCounts.evaluated || 0);
    const paAcc = paMet.directional_accuracy_pct != null ? `${Number(paMet.directional_accuracy_pct).toFixed(1)}% (n=${paMet.sample_size || paEval})` : `Insufficient (n=${paEval})`;
    const paDrift = Number(paCounts.drift_review_models || 0);
    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">AI Daily Reports</h1>
          <p class="dx-sub">Automated daily Paper Trading, RL Training, Pattern Discovery &amp; Model Improvement PDF reports (auto-scheduled at ${esc(scheduledTime)} IST).</p>
        </div>
        <div class="dx-row-gap">
          <span class="dx-badge gold">AUTO ${esc(scheduledTime)} IST</span>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="rep-gen-btn" ${busy ? "disabled" : ""}>${busy ? "Generating PDF..." : "GENERATE TODAY'S REPORT"}</button>
        </div>
      </div>

      <div class="dx-kpi-grid" style="margin-bottom:16px;">
        <div class="dx-kpi"><span>Latest Report Date</span><strong>${esc(l.report_date || "None yet")}</strong></div>
        <div class="dx-kpi"><span>Paper Trading Daily P&amp;L</span><strong class="${pnl >= 0 ? "pos" : "neg"}">${fmtINR(pnl)}</strong></div>
        <div class="dx-kpi"><span>RL Training Status</span><strong>${esc(l.rl_training_status || "NO_TRAINING")}</strong></div>
        <div class="dx-kpi"><span>Training Steps / Exp</span><strong>${Number(l.rl_training_steps || 0)} steps / ${Number(l.rl_experiences_used || 0)} exp</strong></div>
        <div class="dx-kpi"><span>Model Version</span><strong>${esc(l.model_version || "NONE")}</strong></div>
        <div class="dx-kpi"><span>Model Improvement</span><strong>${esc(l.model_improvement_status || "INSUFFICIENT_EVIDENCE")}</strong></div>
      </div>

      ${(() => {
        const wl = aiSummary || l.snapshot?.what_dhanvix_learned_today || null;
        if (!wl) return "";
        const tiers = wl.knowledge_tiers || {};
        const verdict = (wl.training_status || {}).model_verdict || "NO_VALIDATED_IMPROVEMENT";
        return `
          <section class="dx-card" style="margin-bottom:16px;">
            <div class="dx-card-head">
              <div>
                <h2 class="dx-h2">What Did DHANVIX Learn Today?</h2>
                <p class="dx-muted-sm">Observed vs Discovered vs Validated vs Rejected knowledge (${esc(wl.date || l.report_date || "IST")})</p>
              </div>
              <span class="dx-badge ${verdict === "IMPROVED_CANDIDATE_AWAITING_APPROVAL" ? "pos" : "gold"}">${esc(verdict)}</span>
            </div>
            <div class="dx-kv-strip" style="flex-direction:column;align-items:flex-start;gap:4px;">
              ${["OBSERVED", "DISCOVERED", "VALIDATED", "REJECTED", "IMPLEMENTED"].map((t) => {
                const items = tiers[t] || [];
                return `<div><strong>${t}:</strong> <span class="dx-muted-sm">${items.length ? esc(items.slice(0, 3).join(" | ")) : "None"}</span></div>`;
              }).join("")}
            </div>
          </section>`;
      })()}

      <section class="dx-card" style="margin-bottom:16px;">
        <div class="dx-card-head">
          <h2>Predictive Chart Engine Accuracy (Separate from Paper P&amp;L &amp; RL)</h2>
          <a href="#/prediction-performance" class="dx-btn-outline dx-btn-xs">Open Prediction Performance</a>
        </div>
        <div class="dx-kv-strip">
          <span>Forecasts Generated: <strong>${Number(paCounts.generated || 0)}</strong></span>
          <span>Evaluated / Pending: <strong>${paEval} / ${Number(paCounts.pending_evaluation || 0)}</strong></span>
          <span>Directional Accuracy: <strong>${esc(paAcc)}</strong></span>
          <span>Price MAE: <strong>${paMet.mae != null ? `₹${Number(paMet.mae).toFixed(2)}` : "—"}</strong></span>
          <span>Drift Review Alerts: <strong class="${paDrift > 0 ? "neg" : "pos"}">${paDrift}</strong></span>
        </div>
      </section>

      <section class="dx-card">
        <div class="dx-card-head">
          <h2>Report History (${reports.length})</h2>
          <div class="dx-row-gap" style="flex-wrap:wrap;">
            <input id="rep-f-date" type="date" class="dx-input" style="max-width:165px;" value="${esc(filterDate)}" />
            <input id="rep-f-q" type="text" class="dx-input" style="max-width:185px;" placeholder="Search model/status..." value="${esc(searchQ)}" />
            <button type="button" class="dx-btn-outline dx-btn-sm" id="rep-filter-btn">Filter</button>
          </div>
        </div>
        <div class="dx-table-wrap">
          <table class="dx-table">
            <thead>
              <tr>
                <th>Date</th><th>Paper P&amp;L</th><th>RL Training</th><th>Steps</th><th>Exp Used</th><th>Model Version</th><th>Improvement</th><th>Status</th><th>PDF Actions</th>
              </tr>
            </thead>
            <tbody>
              ${reports.length ? reports.map((r) => {
                const rp = Number(r.paper_net_pnl_inr || 0);
                return `
                  <tr>
                    <td><strong>${esc(r.report_date)}</strong><div class="dx-muted-sm">${esc(r.generated_ist || "")}</div></td>
                    <td class="${rp >= 0 ? "pos" : "neg"}">${fmtINR(rp)}</td>
                    <td>${esc(r.rl_training_status)}</td>
                    <td>${Number(r.rl_training_steps || 0)}</td>
                    <td>${Number(r.rl_experiences_used || 0)}</td>
                    <td>${esc(r.model_version || "-")}</td>
                    <td>${esc(r.model_improvement_status)}</td>
                    <td><span class="dx-badge ${r.status === "COMPLETED" ? "pos" : "gold"}">${esc(r.status)}</span></td>
                    <td>
                      <div class="dx-row-gap">
                        <a class="dx-btn-outline dx-btn-xs" href="/api/daily-reports/${encodeURIComponent(r.report_date)}/pdf?download=false" target="_blank" rel="noopener">Preview</a>
                        <a class="dx-btn-gold dx-btn-xs" href="/api/daily-reports/${encodeURIComponent(r.report_date)}/pdf?download=true">Download PDF</a>
                        <button type="button" class="dx-btn-ghost dx-btn-xs rep-regen" data-date="${esc(r.report_date)}" ${busy ? "disabled" : ""}>Regenerate</button>
                      </div>
                    </td>
                  </tr>`;
              }).join("") : `<tr><td colspan="9" class="dx-muted-sm">No daily reports generated yet. Click "GENERATE TODAY'S REPORT" above.</td></tr>`}
            </tbody>
          </table>
        </div>
      </section>`;

    mountEl.querySelector("#rep-gen-btn")?.addEventListener("click", async () => {
      busy = true; render();
      try {
        await store._apiJson("/api/daily-reports/generate?force=true", { method: "POST" });
        showToast("Today's AI & RL Intelligence PDF generated", "pos");
        await loadReports();
      } catch (err) {
        showToast(`Generate failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });

    mountEl.querySelector("#rep-filter-btn")?.addEventListener("click", () => {
      filterDate = mountEl.querySelector("#rep-f-date")?.value || "";
      searchQ = (mountEl.querySelector("#rep-f-q")?.value || "").trim();
      loadReports();
    });

    mountEl.querySelectorAll(".rep-regen").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const dt = btn.dataset.date;
        busy = true; render();
        try {
          await store._apiJson(`/api/daily-reports/generate?report_date=${encodeURIComponent(dt)}&force=true`, { method: "POST" });
          showToast(`Regenerated report for ${dt}`, "pos");
          await loadReports();
        } catch (err) {
          showToast(`Regenerate failed: ${err.message}`, "neg");
        } finally { busy = false; render(); }
      });
    });
  });

  loadReports();
  return () => {};
}
