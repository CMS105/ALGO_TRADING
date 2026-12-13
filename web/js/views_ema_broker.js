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

  const loadStatus = async () => {
    try {
      state = await store._apiJson("/api/broker/groww/status");
    } catch (err) {
      showToast(`Groww status error: ${err.message}`, "neg");
    }
    render();
  };

  const render = () => safeRenderWidget(mountEl, () => {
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
          body: JSON.stringify({ api_key, api_secret }),
        });
        showToast("Groww connected & synced (read-only)", "pos");
        await loadStatus();
      } catch (err) {
        showToast(`Connect failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });

    mountEl.querySelector("#grw-test")?.addEventListener("click", async () => {
      busy = true; render();
      try {
        await store._apiJson("/api/broker/groww/test", { method: "POST" });
        showToast("Groww connection test OK", "pos");
        await loadStatus();
      } catch (err) {
        showToast(`Test failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });

    mountEl.querySelector("#grw-sync")?.addEventListener("click", async () => {
      busy = true; render();
      try {
        await store._apiJson("/api/broker/groww/sync", { method: "POST" });
        showToast("Groww account synced", "pos");
        await loadStatus();
      } catch (err) {
        showToast(`Sync failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });

    mountEl.querySelector("#grw-disc")?.addEventListener("click", async () => {
      busy = true; render();
      try {
        await store._apiJson("/api/broker/groww/disconnect", { method: "POST" });
        showToast("Groww disconnected", "gold");
        await loadStatus();
      } catch (err) {
        showToast(`Disconnect failed: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });
  });

  loadStatus();
  return () => {};
}
