/**
 * web/js/views_plan.js
 * Lazy view renderers for PLAN section:
 *   #/planner, #/scanner, #/heatmap, #/risk-desk
 */

import { esc, fmtINR, fmtCompactINR, fmtPct, infoTip, humanizeTag, getMarketFreshnessSummary } from "/js/branding.js";
import { openSetupDetailSheet, showToast, safeRenderWidget, getRiskSizingProfile } from "/js/ui.js";

/* ═══════════════ ROUTE 7: NEXT-DAY PLANNER ═══════════════ */
export function mountPlanner(mountEl, store, router) {
  const render = () => safeRenderWidget(mountEl, () => {
    const st = store.state;
    const wl = st?.watchlist || {};
    const items = wl.items || [];
    const cues = wl.global_cues || {};

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Next-Day Planner (R:R &ge; 1:2) ${infoTip("R:R")}</h1>
          <p class="dx-sub">Up to 5 high-conviction cash equity setups verified against global cues &amp; 09:15 IST gap rules.</p>
        </div>
        <div class="dx-row-gap">
          <button type="button" class="dx-btn-gold dx-btn-sm" id="pl-run-btn">Plan Top 5</button>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="pl-gap-btn">Check 09:15 Gap</button>
        </div>
      </div>

      <section class="dx-card">
        <div class="dx-kv-strip">
          <span>Session: <strong>${esc(humanizeTag(wl.plan_session || "PENDING"))}</strong></span>
          <span>Prepared: <strong>${esc(wl.created_ist || store.cachedAtIst || "—")}</strong></span>
          <span>NIFTY: <strong>${cues.NIFTY_50?.value ?? "—"}</strong></span>
          <span>S&amp;P 500: <strong>${cues.SP_500?.value ?? "—"}</strong></span>
          <span>USD/INR: <strong>${cues.USD_INR?.value ?? "—"}</strong></span>
        </div>
      </section>

      <section class="dx-card">
        ${items.length ? `
          <div class="dx-desktop-table dx-table-scroll">
            <table class="dx-table">
              <thead>
                <tr>
                  <th class="sticky-col">Rank / Stock</th>
                  <th>Bias</th>
                  <th>Entry Zone</th>
                  <th class="num">SL ₹</th>
                  <th class="num">Targets</th>
                  <th class="num">R:R · Qty</th>
                  <th class="num">Conf</th>
                  <th>09:15 Gap</th>
                </tr>
              </thead>
              <tbody>
                ${items.map((w) => `
                  <tr class="dx-click-row" data-pl-sym="${esc(w.symbol)}">
                    <td class="sticky-col"><strong>#${w.rank} ${esc(w.symbol)}</strong><div class="dx-muted-sm">${esc(w.sector || "")}</div></td>
                    <td><span class="dx-badge ${w.bias === "LONG" ? "pos" : "neg"}">${esc(w.bias)}</span></td>
                    <td>${fmtINR(w.entry_zone_low)}–${fmtINR(w.entry_zone_high)}</td>
                    <td class="num neg">${fmtINR(w.stop_loss)}</td>
                    <td class="num pos">${fmtINR(w.target_1)} / ${fmtINR(w.target_2)}</td>
                    <td class="num">${w.risk_reward ? `1:${w.risk_reward}` : "—"} · ${w.position_size_shares ?? "—"}sh</td>
                    <td class="num"><strong>${w.confidence}%</strong></td>
                    <td><span class="dx-badge ${w.gap_status === "INVALIDATED_GAP" ? "neg" : w.gap_status === "VALID_0915" ? "pos" : "gold"}">${esc(humanizeTag(w.gap_status || "PENDING"))}</span></td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>
          <div class="dx-mob-cards">
            ${items.map((w) => `
              <article class="dx-mob-card dx-click-row" data-pl-sym="${esc(w.symbol)}">
                <div class="dx-mc-top">
                  <div><strong>#${w.rank} ${esc(w.symbol)}</strong><span class="dx-muted-sm"> · ${esc(w.sector || "NSE EQ")}</span></div>
                  <span class="dx-badge ${w.bias === "LONG" ? "pos" : "neg"}">${esc(w.bias)}</span>
                </div>
                <div class="dx-mc-grid">
                  <div><span class="dx-k">Entry Zone</span><strong>${fmtINR(w.entry_zone_low)}–${fmtINR(w.entry_zone_high)}</strong></div>
                  <div><span class="dx-k">Stop Loss</span><strong class="neg">${fmtINR(w.stop_loss)}</strong></div>
                  <div><span class="dx-k">Targets</span><strong class="pos">${fmtINR(w.target_1)} / ${fmtINR(w.target_2)}</strong></div>
                  <div><span class="dx-k">R:R · Conf</span><strong>${w.risk_reward ? `1:${w.risk_reward}` : "—"} · ${w.confidence ? `${w.confidence}%` : "—"}</strong></div>
                </div>
                <div class="dx-mc-foot">
                  <span class="dx-muted-sm">${w.position_size_shares} shares</span>
                  <span class="dx-badge ${w.gap_status === "INVALIDATED_GAP" ? "neg" : w.gap_status === "VALID_0915" ? "pos" : "gold"}">${esc(humanizeTag(w.gap_status || "PENDING"))}</span>
                </div>
              </article>`).join("")}
          </div>` : `
          <div class="dx-empty-wide">
            <h3>No planned setups meet R:R &ge; 1:2 yet</h3>
            <p class="dx-muted-sm">Click <strong>Plan Top 5</strong> to rank candidates or explore live intraday movers in the Scanner.</p>
            <div class="dx-row-gap">
              <button type="button" class="dx-btn-gold" id="pl-empty-run">Run Planner Now</button>
              <a href="#/scanner" class="dx-btn-outline">Try All-NSE Scanner</a>
            </div>
          </div>`}
      </section>
    `;

    mountEl.querySelector("#pl-run-btn")?.addEventListener("click", async () => {
      showToast("Running Next-Day Planner...", "gold");
      await store.runPlanner();
      showToast("Planner Top 5 updated", "pos");
    });
    mountEl.querySelector("#pl-empty-run")?.addEventListener("click", async () => {
      await store.runPlanner();
    });
    mountEl.querySelector("#pl-gap-btn")?.addEventListener("click", async () => {
      await store.verifyGaps();
      showToast("09:15 IST gap validity verified", "gold");
    });
    mountEl.querySelectorAll("[data-pl-sym]").forEach((row) => {
      row.onclick = () => {
        const w = items.find((x) => x.symbol === row.dataset.plSym);
        if (w) openSetupDetailSheet({ symbol: w.symbol, direction: w.bias, entry: w.entry_zone_high, sl: w.stop_loss, t1: w.target_1, t2: w.target_2, rr: w.risk_reward, confidence: w.confidence, ltp: w.entry_zone_high }, store, router);
      };
    });
  });

  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 8: ALL-NSE CASH SCANNER ═══════════════ */
export function mountScanner(mountEl, store, router) {
  let flt = "ALL";
  const render = () => safeRenderWidget(mountEl, () => {
    const st = store.state;
    const sc = st?.scanner || {};
    const stocks = (sc.stocks || []).filter((s) => Number(s.ltp || 0) >= 90);
    let list = [...stocks];
    if (flt === "UNDER250") list = list.filter((s) => s.ltp <= 250);
    else if (flt === "UNDER500") list = list.filter((s) => s.ltp <= 500);
    else if (flt === "UPCOMING") list = list.filter((s) => s.is_upcoming || (s.vol_surge >= 1.15 && s.upside_pct >= 1.0));
    else if (flt === "GAINERS") list = list.filter((s) => s.pct_change > 0).sort((a, b) => b.pct_change - a.pct_change);

    const stats = sc.scan_stats || {};
    const cov = sc.coverage || {};
    const regNse = cov.by_exchange?.NSE?.active ?? stats.by_exchange?.NSE ?? 0;
    const regBse = cov.by_exchange?.BSE?.active ?? stats.by_exchange?.BSE ?? 0;
    const scanNse = stats.by_exchange?.NSE ?? regNse;
    const scanBse = stats.by_exchange?.BSE ?? regBse;
    const covSummary = stats.attempted
      ? `${stats.scan_mode === "COMPLETE" ? "Complete scan" : "Partial rotating scan"}: ${stats.attempted}/${stats.eligible || stats.instruments_available || stats.attempted} checked (${stats.failed || 0} failed) · Scanned NSE: ${scanNse} · BSE: ${scanBse} (Registry ${regNse}/${regBse}) · Source: ${stats.provider || "yfinance"} (delayed)`
      : `Registry: NSE ${regNse} · BSE ${regBse} (${cov.sources?.BSE?.status || "prices unavailable offline"})`;

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">NSE / BSE Cash Scanner</h1>
          <p class="dx-sub">${esc(covSummary)}</p>
        </div>
        <div class="dx-head-meta">
          <span class="dx-muted-sm">${esc(getMarketFreshnessSummary(st, store.cachedAtIst).shortText)}</span>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="sc-refresh">↻ Refresh Scan</button>
        </div>
      </div>

      <section class="dx-card">
        ${sc.error ? `<div class="dx-banner tone-neg" style="margin-bottom:10px;"><span><strong>Feed error:</strong> ${esc(sc.error)}</span></div>` : ""}
        <div class="dx-scanner-bar">
          <div class="dx-seg-pills">
            ${["ALL", "UNDER250", "UNDER500", "UPCOMING", "GAINERS"].map((f) => `<button type="button" class="dx-pill ${flt === f ? "active" : ""}" data-sc-flt="${f}">${f === "ALL" ? "Priority All (₹90+)" : f === "UNDER250" ? "₹90–₹250" : f === "UNDER500" ? "₹90–₹500" : f}</button>`).join("")}
          </div>
          <form class="dx-inline-search" id="sc-lookup-form">
            <input type="text" id="sc-lookup-in" placeholder="Search NSE/BSE (e.g. TATASTEEL or RELIANCE.BO)" maxlength="24"/>
            <button type="submit" class="dx-btn-gold dx-btn-sm">Lookup</button>
          </form>
        </div>

        ${list.length ? `
          <div class="dx-desktop-table dx-table-scroll">
            <table class="dx-table">
              <thead>
                <tr>
                  <th class="sticky-col">Stock</th>
                  <th class="num">LTP ₹</th>
                  <th class="num">% Chg</th>
                  <th class="num">RelVol ${infoTip("RelVol")}</th>
                  <th class="num">Exp High</th>
                  <th class="num">SL ₹</th>
                  <th>Setup / Freshness</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                ${list.slice(0, 60).map((s) => {
                  const sKey = s.canonical_key || (s.exchange ? `${s.exchange}:${s.symbol}` : s.symbol);
                  return `
                  <tr>
                    <td class="sticky-col"><strong>${esc(s.symbol)}</strong><div class="dx-muted-sm">${esc(s.exchange || "NSE")} · ${esc(s.sector || "Cash EQ")}${s.is_new ? " · NEW IPO" : ""}</div></td>
                    <td class="num"><strong>${fmtINR(s.ltp)}</strong></td>
                    <td class="num ${s.pct_change >= 0 ? "pos" : "neg"}"><strong>${fmtPct(s.pct_change)}</strong></td>
                    <td class="num gold">${Number(s.vol_surge || 1).toFixed(2)}x</td>
                    <td class="num">${fmtINR(s.expected_high)}</td>
                    <td class="num neg">${fmtINR(s.stop_loss)}</td>
                    <td>
                      <span class="dx-badge ${s.bias === "BEARISH" ? "neg" : "pos"}">${esc(s.setup)}</span>
                      <div class="dx-muted-sm">${esc(s.freshness || "DELAYED")} · ${esc(s.provider || "yfinance")}</div>
                    </td>
                    <td>
                      <button type="button" class="dx-btn-outline dx-btn-xs" data-sc-chart="${esc(sKey)}">Chart</button>
                      <button type="button" class="dx-btn-gold dx-btn-xs" data-sc-pick="${esc(sKey)}">Inspect</button>
                    </td>
                  </tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>
          <div class="dx-mob-cards">
            ${list.slice(0, 60).map((s) => {
              const sKey = s.canonical_key || (s.exchange ? `${s.exchange}:${s.symbol}` : s.symbol);
              return `
              <article class="dx-mob-card">
                <div class="dx-mc-top">
                  <div>
                    <strong>${esc(s.symbol)}</strong>
                    <div class="dx-muted-sm">${esc(s.exchange || "NSE")} · ${esc(s.sector || "Cash EQ")}${s.is_new ? " · NEW IPO" : ""} · ${esc(s.freshness || "DELAYED")}</div>
                  </div>
                  <div style="text-align:right;">
                    <strong>${fmtINR(s.ltp)}</strong>
                    <div class="${s.pct_change >= 0 ? "pos" : "neg"}" style="font-size:12px;font-weight:700;">${fmtPct(s.pct_change)}</div>
                  </div>
                </div>
                <div class="dx-mc-grid">
                  <div><span class="dx-k">RelVol ${infoTip("RelVol")}</span><strong class="gold">${Number(s.vol_surge || 1).toFixed(2)}x</strong></div>
                  <div><span class="dx-k">Exp High</span><strong>${fmtINR(s.expected_high)}</strong></div>
                  <div><span class="dx-k">Stop Loss</span><strong class="neg">${fmtINR(s.stop_loss)}</strong></div>
                  <div><span class="dx-k">Setup</span><span class="dx-badge ${s.bias === "BEARISH" ? "neg" : "pos"}">${esc(s.setup)}</span></div>
                </div>
                <div class="dx-mc-actions">
                  <button type="button" class="dx-btn-outline dx-btn-sm" data-sc-chart="${esc(sKey)}">Chart</button>
                  <button type="button" class="dx-btn-gold dx-btn-sm" data-sc-pick="${esc(sKey)}">Inspect</button>
                </div>
              </article>`;
            }).join("")}
          </div>` : `
          <div class="dx-empty-wide">
            <h3>No stocks match this filter yet</h3>
            <p class="dx-muted-sm">Switch filter to <strong>Priority All</strong> or click Refresh Scan to sweep the NSE &amp; BSE markets.</p>
            <button type="button" class="dx-btn-gold" id="sc-reset-flt">Show All Stocks</button>
          </div>`}
      </section>
    `;

    mountEl.querySelectorAll("[data-sc-flt]").forEach((b) => { b.onclick = () => { flt = b.dataset.scFlt; render(); }; });
    mountEl.querySelector("#sc-reset-flt")?.addEventListener("click", () => { flt = "ALL"; render(); });
    mountEl.querySelector("#sc-refresh")?.addEventListener("click", async () => {
      showToast("Sweeping NSE & BSE cash stocks...", "gold");
      await store.refreshScanner();
      showToast("Scanner refreshed", "pos");
    });
    mountEl.querySelector("#sc-lookup-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const sym = (mountEl.querySelector("#sc-lookup-in")?.value || "").trim().toUpperCase();
      if (!sym) return;
      const out = await store.lookupStock(sym);
      if (!out.ok) showToast(out.error || `Could not find ${sym}`, "neg");
      else { showToast(`Loaded ${sym}`, "pos"); router.navigate("pro-chart"); }
    });
    mountEl.querySelectorAll("[data-sc-chart]").forEach((b) => {
      b.onclick = () => { router.navigate("pro-chart"); store.analyzeSymbol(b.dataset.scChart).catch(() => {}); };
    });
    mountEl.querySelectorAll("[data-sc-pick]").forEach((b) => {
      b.onclick = async () => {
        const s = stocks.find((x) => (x.canonical_key || (x.exchange ? `${x.exchange}:${x.symbol}` : x.symbol)) === b.dataset.scPick || x.symbol === b.dataset.scPick);
        if (!s) return;
        const sKey = s.canonical_key || (s.exchange ? `${s.exchange}:${s.symbol}` : s.symbol);
        showToast("Validating " + sKey + " with fresh 5m data...", "gold");
        try {
          const response = await store.analyzeSymbol(sKey, "5m", true);
          const bundle = response?.analysis || response?.result || response?.state?.analysis || store.state?.analysis;
          const q = bundle?.data_quality || {};
          const d = bundle?.decision || {};
          const direction = String(d.trade_decision || d.direction || "").toUpperCase();
          const valid = q.is_usable_for_strategy === true
            && String(q.freshness || "").toUpperCase() !== "STALE"
            && d.signal_active === true
            && d.risk_approved === true
            && !d.strategy_disabled
            && !(d.risk_vetoes || []).length
            && ["LONG", "SHORT"].includes(direction);
          if (!valid) {
            showToast(s.symbol + ": no fresh, risk-approved intraday signal. Daily scanner bias is not a trade call.", "neg");
            return;
          }
          const entry = Number(d.entry || bundle.indicators?.ltp || s.ltp);
          const sl = Number(d.sl || 0);
          const t1 = Number(d.t1 || 0);
          const t2 = Number(d.t2 || t1);
          const risk = direction === "LONG" ? entry - sl : sl - entry;
          const reward = direction === "LONG" ? t1 - entry : entry - t1;
          const rr = risk > 0 && reward > 0 ? (reward / risk).toFixed(2) : "0.00";
          if (Number(rr) < 2) {
            showToast(s.symbol + ": recalculated reward/risk is below 1:2. Setup blocked.", "neg");
            return;
          }
          openSetupDetailSheet({
            symbol: s.symbol, name: s.name, sector: s.sector,
            direction: direction, ltp: bundle.indicators?.ltp || entry,
            entry: entry, sl: sl, t1: t1, t2: t2, rr: rr,
            confidence: bundle.confidence, agreeing_factors: d.agreeing_factors,
            vol_surge: s.vol_surge, setup: d.strategy || s.setup,
          }, store, router);
        } catch (err) {
          showToast(s.symbol + ": fresh analysis unavailable. No trade call generated.", "neg");
        }
      };
    });
  });

  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 9: HEATMAP ═══════════════ */
export function mountHeatmap(mountEl, store, router) {
  let chartsMod = null;
  const render = async () => safeRenderWidget(mountEl, async () => {
    if (!chartsMod) chartsMod = await import("/charts.js");
    const stocks = store.state?.scanner?.stocks || [];

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Universe Relative Strength Heatmap</h1>
          <p class="dx-sub">Visual map of top ${stocks.length} active NSE &amp; BSE cash stocks weighted by % change &amp; Relative Volume.</p>
        </div>
      </div>
      <section class="dx-card">
        <div class="dx-canvas-box md"><canvas id="dx-hm-canvas"></canvas></div>
      </section>
      <section class="dx-card">
        <div class="dx-card-head"><h2>Sector &amp; Movers Tiles</h2></div>
        <div class="dx-hm-tiles">
          ${stocks.slice(0, 18).map((s) => {
            const sKey = s.canonical_key || (s.exchange ? `${s.exchange}:${s.symbol}` : s.symbol);
            return `
            <button type="button" class="dx-hm-tile ${s.pct_change > 0.1 ? "pos" : s.pct_change < -0.1 ? "neg" : ""}" data-hm-sym="${esc(sKey)}">
              <strong>${esc(s.symbol)}</strong>
              <span class="dx-muted-sm">${esc(s.exchange || "NSE")}</span>
              <span>${fmtINR(s.ltp)}</span>
              <span class="${s.pct_change >= 0 ? "pos" : "neg"}">${fmtPct(s.pct_change)}</span>
            </button>`;
          }).join("") || `<p class="dx-muted-sm">No heatmap tiles loaded yet.</p>`}
        </div>
      </section>
    `;
    chartsMod.drawUniverseHeatmap(mountEl.querySelector("#dx-hm-canvas"), stocks);
    mountEl.querySelectorAll("[data-hm-sym]").forEach((b) => {
      b.onclick = async () => { await store.analyzeSymbol(b.dataset.hmSym); router.navigate("pro-chart"); };
    });
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 10: RISK DESK (1X CASH DEFAULT, OPT-IN 5X WARNING) ═══════════════ */
export function mountRiskDesk(mountEl, store) {
  const render = () => safeRenderWidget(mountEl, () => {
    const st = store.state;
    const a = st?.analysis || {};
    const sym = a.symbol || st?.active_symbol || "RELIANCE";
    const ind = a.indicators || {};
    const { cap, maxRiskPct } = getRiskSizingProfile(st);
    const lev = store.getActiveLeverage();
    const buyingPower = cap * lev;

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Risk Desk &amp; Margin Budget</h1>
          <p class="dx-sub">Verify position sizing, brokerage + STT charges, and strict ${maxRiskPct}% max risk per trade.</p>
        </div>
      </div>

      <div class="dx-2col">
        <section class="dx-card">
          <div class="dx-card-head"><h2>Capital &amp; Exposure Settings</h2><span class="dx-badge ${lev > 1 ? "gold" : "pos"}">${lev === 1 ? "1X CASH (DEFAULT)" : `${lev}X MIS OPT-IN`}</span></div>
          <form id="rd-cap-form" class="dx-form-grid">
            <label class="dx-field">
              <span>Your Capital (INR ₹)</span>
              <input type="number" id="rd-cap-in" value="${cap}" min="1000" step="500"/>
            </label>
            <div class="dx-field">
              <span>Buying Power (${lev}X)</span>
              <div class="dx-big-num gold">${fmtCompactINR(buyingPower)}</div>
            </div>
            <label class="dx-check-row dx-col-span">
              <input type="checkbox" id="rd-lev-optin" ${store.prefs.leverageOptIn ? "checked" : ""}/>
              <span>Enable 5X Intraday MIS Leverage View (Opt-in) ${infoTip("MIS")}</span>
            </label>
            <div class="dx-warn-box dx-col-span">
              <strong>Risk Warning:</strong> Leverage magnifies losses. Most retail intraday traders lose money. DHANVIX defaults strictly to 1X Cash unless you opt in above.
            </div>
            <button type="submit" class="dx-btn-gold">Save Capital Budget</button>
          </form>
        </section>

        <section class="dx-card">
          <div class="dx-card-head"><h2>Position Size Validator · ${esc(sym)}</h2></div>
          <form id="rd-val-form" class="dx-form-grid">
            <label class="dx-field"><span>Symbol</span><input type="text" id="rd-sym" value="${esc(sym)}"/></label>
            <label class="dx-field"><span>Direction</span><select id="rd-side"><option value="LONG">LONG (Buy)</option><option value="SHORT">SHORT (Sell)</option></select></label>
            <label class="dx-field"><span>Entry ₹</span><input type="number" id="rd-entry" step="0.05" value="${ind.ltp || 0}"/></label>
            <label class="dx-field"><span>Stop Loss ₹</span><input type="number" id="rd-sl" step="0.05" value="${a.decision?.sl || 0}"/></label>
            <label class="dx-field"><span>Target 1 ₹</span><input type="number" id="rd-t1" step="0.05" value="${a.decision?.t1 || 0}"/></label>
            <label class="dx-field"><span>Requested Qty</span><input type="number" id="rd-qty" min="1" value="${a.decision?.qty_shares || 10}"/></label>
            <button type="submit" class="dx-btn-gold dx-col-span">Validate Setup With Risk Agent</button>
          </form>
          <div id="rd-val-out" class="dx-why-box" style="margin-top:12px;">Enter prices above and click Validate to compute brokerage, STT, and ${maxRiskPct}% veto checks.</div>
          <div id="rd-forecast-risk" class="dx-muted-sm" style="margin-top:8px;">Loading validated forecast context for ${esc(sym)}...</div>
        </section>
      </div>
    `;

    store.getPrediction(sym, a.timeframe || "15m", false).then((pRes) => {
      const box = mountEl.querySelector("#rd-forecast-risk");
      if (!box) return;
      const fc = pRes?.forecast;
      if (!fc) {
        box.textContent = `No saved quantitative forecast for ${sym} yet (generate in Predictive Analytics).`;
        return;
      }
      const pBull = Number(fc.prob_bullish || 0) * 100;
      const pBear = Number(fc.prob_bearish || 0) * 100;
      const pSide = Number(fc.prob_sideways || 0) * 100;
      const expVol = Number(fc.expected_volatility || 0) * 100;
      const invArr = fc.invalidation_conditions || (fc.scenarios || []).find((s) => s.scenario_type === "BULLISH")?.invalidation_conditions || [];
      const inv = Array.isArray(invArr) ? (invArr[0] || "Monitor support breach") : String(invArr || "Monitor support breach");
      box.innerHTML = `<strong>Forecast Risk Context (${esc(fc.timeframe)} · ${esc(fc.model_version)}):</strong> Bull ${pBull.toFixed(0)}% / Bear ${pBear.toFixed(0)}% / Side ${pSide.toFixed(0)}% · Expected Vol ${expVol.toFixed(2)}% · Freshness: <strong>${esc(fc.data_freshness_label || fc.data_quality_status || "DELAYED")}</strong> · Invalidation: ${esc(inv)}`;
    }).catch(() => {
      const box = mountEl.querySelector("#rd-forecast-risk");
      if (box) box.textContent = "Forecast risk telemetry unavailable.";
    });

    mountEl.querySelector("#rd-lev-optin")?.addEventListener("change", async (e) => {
      const optIn = e.target.checked;
      store.setPref({ leverageOptIn: optIn });
      await store.updateCapital(cap, optIn ? 5.0 : 1.0).catch(() => null);
      showToast(optIn ? "5X MIS opt-in enabled (manage risk strictly)" : "Reset safely to 1X Cash mode", optIn ? "gold" : "pos");
    });

    mountEl.querySelector("#rd-cap-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const nextCap = Math.max(1000, Number(mountEl.querySelector("#rd-cap-in").value) || 100000);
      await store.updateCapital(nextCap, store.prefs.leverageOptIn ? 5.0 : 1.0);
      showToast(`Capital updated to ${fmtCompactINR(nextCap)}`, "gold");
    });

    mountEl.querySelector("#rd-val-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const out = await store.evaluateRisk({
        symbol: mountEl.querySelector("#rd-sym").value,
        side: mountEl.querySelector("#rd-side").value,
        entry_price: Number(mountEl.querySelector("#rd-entry").value),
        stop_loss: Number(mountEl.querySelector("#rd-sl").value),
        target_1: Number(mountEl.querySelector("#rd-t1").value),
        requested_qty: Number(mountEl.querySelector("#rd-qty").value),
      });
      const box = mountEl.querySelector("#rd-val-out");
      if (out.ok) {
        box.innerHTML = `<strong class="pos">APPROVED</strong> · Safe Qty: <strong>${out.qty} shares</strong> · Charges: <strong>${fmtINR(out.charges_inr)}</strong> · Entry ${fmtINR(out.entry)} → T1 ${fmtINR(out.t1)}`;
        showToast("Risk Agent approved setup", "pos");
      } else {
        box.innerHTML = `<strong class="neg">VETOED BY RISK AGENT:</strong> ${esc(out.error || "Rule breach")}`;
        showToast("Setup vetoed by Risk Agent", "neg");
      }
    });
  });

  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}
