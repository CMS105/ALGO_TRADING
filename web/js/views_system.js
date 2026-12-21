/**
 * web/js/views_system.js
 * Lazy view renderers for INTELLIGENCE, PERFORMANCE, and SYSTEM sections:
 *   #/news, #/assistant, #/backtest, #/journal, #/agents, #/logs, #/alerts, #/settings, #/about
 */

import { esc, fmtINR, fmtCompactINR, infoTip, getDynamicAgentCount, JARGON_GLOSSARY, APP_VERSION, humanizeTag, cleanEngineSummary } from "/js/branding.js";
import { showToast, safeRenderWidget, getRiskSizingProfile } from "/js/ui.js";
import { renderRlGovernanceCard, bindRlGovernanceEvents } from "/js/views_paper.js";

const MIN_WINRATE_SAMPLE = 30;

function renderRlHealthPanel(rl = {}) {
  const h = rl.health || {};
  const worker = h.rl_worker_status || "NOT_DEPLOYED";
  const values = [
    ["PyTorch availability", h.torch_status || "WORKER NOT CONNECTED"],
    ["RL model availability", (h.model_status || "NOT_TRAINED") + (h.active_model_version ? " · " + h.active_model_version : "")],
    ["Last training date", h.last_training_ist || "No training run recorded"],
    ["Model validation", h.validation_status || "NOT VALIDATED"],
    ["Shadow inference", (h.shadow_status || "WORKER NOT CONNECTED") + (h.last_inference_ist ? " · " + h.last_inference_ist : "")],
  ];
  const cls = (v) => (
    ["OPERATIONAL", "ACTIVE", "APPROVED", "AVAILABLE ON RL WORKER"].some((x) => String(v).includes(x)) ? "pos"
      : ["FAILED", "STALE", "REJECTED", "MISSING", "NOT CONNECTED"].some((x) => String(v).includes(x)) ? "neg"
        : "neutral"
  );
  return '<section class="dx-card dx-rl-health">' +
    '<div class="dx-card-head"><div><h2>RL Intelligence Runtime</h2>' +
    '<p class="dx-muted-sm">Dedicated model runtime and validation telemetry · shadow-only</p></div>' +
    '<span class="dx-badge ' + cls(worker) + '">RL WORKER ' + esc(worker) + '</span></div>' +
    '<div class="dx-rl-grid">' +
    values.map((item) => '<div class="dx-stat"><span class="dx-k">' + esc(item[0]) +
      '</span><strong class="' + cls(item[1]) + '">' + esc(item[1]) + '</strong></div>').join("") +
    '</div><div class="dx-muted-sm dx-rl-note">Heartbeat: ' + esc(h.rl_worker_heartbeat_ist || "Not received") +
    ' · Inference jobs: ' + Number(h.processed_inference_jobs || 0) +
    ' · ' + esc(h.inference_mode || "SHADOW ONLY - NO ORDERS") +
    ' · Auto-promotion: disabled</div>' +
    (h.rl_worker_error ? '<p class="dx-muted-sm neg">' + esc(h.rl_worker_error) + '</p>' : '') +
    '</section>';
}

function cleanAlertStatusNote(raw) {
  const s = String(raw || "");
  return s
    .replace(/\(\s*\.env[^)]*\)/gi, "(see Setup Help below)")
    .replace(/\.env\s+[A-Z0-9_\/]+/gi, "channel config");
}

/* ═══════════════ ROUTE 11: NEWS AGENT ═══════════════ */
export function mountNews(mountEl, store, router) {
  let sentFilter = "ALL";
  let query = "";

  const render = () => safeRenderWidget(mountEl, () => {
    const rows = (store.state?.news || []).filter((n) => {
      if (sentFilter === "BULLISH" && n.sentiment !== "BULLISH") return false;
      if (sentFilter === "BEARISH" && n.sentiment !== "BEARISH") return false;
      if (sentFilter === "MACRO" && !(n.tickers || []).includes("MARKET")) return false;
      if (query) {
        const hay = `${n.title || ""} ${(n.tickers || []).join(" ")} ${n.event_type || ""}`.toLowerCase();
        if (!hay.includes(query)) return false;
      }
      return true;
    });

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">News Agent (24x7 RSS &amp; Filings)</h1>
          <p class="dx-sub">Economic Times, Moneycontrol, LiveMint, Business Standard, and NSE/BSE announcements.</p>
        </div>
        <button type="button" class="dx-btn-gold dx-btn-sm" id="nw-sync">↻ Sync Feeds</button>
      </div>

      <section class="dx-card">
        <div class="dx-scanner-bar">
          <div class="dx-seg-pills">
            ${["ALL", "BULLISH", "BEARISH", "MACRO"].map((f) => `<button type="button" class="dx-pill ${sentFilter === f ? "active" : ""}" data-nw-flt="${f}">${f}</button>`).join("")}
          </div>
          <div class="dx-inline-search">
            <input type="search" id="nw-q" value="${esc(query)}" placeholder="Filter ticker or event (e.g. earnings, order_win)..."/>
          </div>
        </div>

        ${rows.length ? `
          <ul class="dx-news-list">
            ${rows.map((n) => `
              <li class="dx-news-card">
                <div class="dx-nc-top">
                  <span class="dx-badge ${n.sentiment === "BULLISH" ? "pos" : n.sentiment === "BEARISH" ? "neg" : "neutral"}">${esc(n.sentiment || "NEUTRAL")}</span>
                  <span class="dx-muted-sm">${esc(n.source || "RSS")} · ${esc(n.published_ist || "")}</span>
                </div>
                <div class="dx-nc-title">${esc(n.title)}</div>
                <div class="dx-nc-tags">
                  ${(n.tickers || []).slice(0, 5).map((t) => t === "MARKET" ? `<span class="dx-badge neutral">MACRO</span>` : `<button type="button" class="dx-pill" data-nw-sym="${esc(t)}">${esc(t)}</button>`).join("")}
                </div>
              </li>`).join("")}
          </ul>` : `
          <div class="dx-empty-wide">
            <h3>No headlines match this filter</h3>
            <button type="button" class="dx-btn-outline" id="nw-reset">Reset Filter</button>
          </div>`}
      </section>
    `;

    mountEl.querySelector("#nw-sync")?.addEventListener("click", async () => {
      showToast("Syncing financial RSS & NSE/BSE filings...", "gold");
      await store.refreshNews();
      showToast("News feeds updated", "pos");
    });
    mountEl.querySelectorAll("[data-nw-flt]").forEach((b) => { b.onclick = () => { sentFilter = b.dataset.nwFlt; render(); }; });
    mountEl.querySelector("#nw-q")?.addEventListener("input", (e) => { query = e.target.value.trim().toLowerCase(); render(); });
    mountEl.querySelector("#nw-reset")?.addEventListener("click", () => { sentFilter = "ALL"; query = ""; render(); });
    mountEl.querySelectorAll("[data-nw-sym]").forEach((b) => {
      b.onclick = async () => { await store.analyzeSymbol(b.dataset.nwSym); router.navigate("pro-chart"); };
    });
  });

  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 12: AI ASSISTANT TAB (SHARED CHAT WITH FLOATING SHEET) ═══════════════ */
export function mountAssistantTab(mountEl, store) {
  const sym = store.state?.active_symbol || "RELIANCE";
  mountEl.innerHTML = `
    <div class="dx-page-head">
      <div>
        <h1 class="dx-h1">DHANVIX AI Trading Assistant</h1>
        <p class="dx-sub">Ask live NSE intraday questions, risk rejection reasons, or request top setups under ₹500.</p>
      </div>
    </div>

    <section class="dx-card">
      <div class="dx-chip-row" aria-label="Quick prompts">
        <button type="button" class="dx-pill" data-chip="Top picks for ₹10k">Top picks for ₹10k</button>
        <button type="button" class="dx-pill" data-chip="Explain forecast and evidence for ${esc(sym)}">Forecast &amp; Evidence (${esc(sym)})</button>
        <button type="button" class="dx-pill" data-chip="Explain this setup">Explain this setup</button>
        <button type="button" class="dx-pill" data-chip="Why was ${esc(sym)} rejected by the Risk agent?">Why was ${esc(sym)} rejected by the Risk agent?</button>
        <button type="button" class="dx-pill" data-chip="more info">More info</button>
      </div>

      <div class="dx-chat-box" id="tab-ai-feed">
        <div class="dx-chat-msg bot"><strong>DHANVIX AI:</strong> Ask naturally about any NSE stock, entry/SL/targets, news, or market phase. Replies stay concise unless you ask for "more info".</div>
      </div>

      <form class="dx-chat-form" id="tab-ai-form">
        <input type="text" id="tab-ai-in" placeholder="Ask DHANVIX AI (e.g. 'Top picks for ₹10k' or 'more info SUZLON')..." autocomplete="off"/>
        <button type="submit" class="dx-btn-gold" id="tab-ai-send">Ask AI</button>
      </form>
    </section>
  `;

  const feed = mountEl.querySelector("#tab-ai-feed");
  const sendQ = async (q) => {
    if (!q.trim()) return;
    const cap = Number(store.state?.daily_risk?.capital_inr || 10000);
    const btn = mountEl.querySelector("#tab-ai-send");
    feed.insertAdjacentHTML("beforeend", `<div class="dx-chat-msg user"><strong>You:</strong> ${esc(q)}</div>`);
    feed.scrollTop = feed.scrollHeight;
    btn.disabled = true;
    try {
      const res = await store.askAssistant(q, cap, 500, q.toLowerCase().includes("more info"));
      feed.insertAdjacentHTML("beforeend", `<div class="dx-chat-msg bot"><div class="dx-muted-sm">${esc(res.engine || "QUANT")} · ${res.more_info ? "Detailed" : "Minimal"}</div><pre class="dx-ai-pre">${esc(res.answer || "No response.")}</pre></div>`);
    } catch (err) {
      feed.insertAdjacentHTML("beforeend", `<div class="dx-chat-msg bot neg">Assistant error: ${esc(err.message)}</div>`);
    } finally {
      btn.disabled = false;
      feed.scrollTop = feed.scrollHeight;
    }
  };

  mountEl.querySelectorAll("[data-chip]").forEach((b) => { b.onclick = () => sendQ(b.dataset.chip); });
  mountEl.querySelector("#tab-ai-form").onsubmit = (e) => {
    e.preventDefault();
    const inp = mountEl.querySelector("#tab-ai-in");
    const q = inp.value.trim();
    inp.value = "";
    sendQ(q);
  };
  return { unmount: () => {} };
}

/* ═══════════════ ROUTE 13: BACKTEST / SCOREBOARD (SAMPLE-SIZE GATED) ═══════════════ */
export function mountBacktest(mountEl, store) {
  let chartsMod = null;
  const render = async () => safeRenderWidget(mountEl, async () => {
    if (!chartsMod) chartsMod = await import("/charts.js");
    const sb = store.state?.scoreboard || [];
    const firstCost = sb.find((x) => x.cost_assumptions)?.cost_assumptions;
    const costNote = firstCost?.rate_note || "Configurable cash-equity brokerage, statutory levies & slippage applied.";

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Backtest / Strategy Scoreboard</h1>
          <p class="dx-sub">Historical simulation results only — not a guarantee of future live returns. Win rates display only at &ge; ${MIN_WINRATE_SAMPLE} trades.</p>
        </div>
        <button type="button" class="dx-btn-gold dx-btn-sm" id="bt-run-btn">Run Historical Backtest</button>
      </div>

      <section class="dx-card">
        <div class="dx-warn-box" style="margin-bottom:12px;">
          <div>Backtest metrics are historical simulations, not a guarantee of future performance. Strategies automatically disable when net expectancy drops below threshold.</div>
          <div class="dx-muted-sm" style="margin-top:4px;">Cost assumptions: ${esc(costNote)}</div>
        </div>
        <div class="dx-canvas-box sm"><canvas id="dx-bt-canvas"></canvas></div>
      </section>

      <section class="dx-card">
        ${sb.length ? `
          <div class="dx-desktop-table dx-table-scroll">
            <table class="dx-table">
              <thead><tr><th class="sticky-col">Strategy</th><th>Scope / TF</th><th>Window</th><th class="num">Trades</th><th class="num">Win Rate</th><th class="num">Expectancy</th><th class="num">Profit Factor</th><th class="num">Max DD</th><th class="num">Gross Ret</th><th class="num">Net Ret</th><th>Status</th></tr></thead>
              <tbody>
                ${sb.map((s) => {
                  const dataValid = s.data_valid !== false && s.data_status !== "INSUFFICIENT_DATA";
                  const trades = Number(s.trades || 0);
                  const hasSample = trades >= MIN_WINRATE_SAMPLE;
                  const wr = Number(s.win_rate_pct ?? s.win_rate ?? 0);
                  const expR = Number(s.expectancy_r ?? s.avg_r ?? 0);
                  const pf = s.profit_factor != null ? Number(s.profit_factor).toFixed(2) : "—";
                  const grossRet = s.gross_return_pct != null ? `${Number(s.gross_return_pct) >= 0 ? "+" : ""}${Number(s.gross_return_pct).toFixed(2)}%` : "—";
                  const netRetNum = Number(s.net_return_pct ?? s.total_return_pct ?? 0);
                  const netRet = s.net_return_pct != null || s.total_return_pct != null ? `${netRetNum >= 0 ? "+" : ""}${netRetNum.toFixed(2)}%` : "—";
                  const maxDdTxt = s.max_drawdown_pct != null ? `${Number(s.max_drawdown_pct).toFixed(1)}%` : "—";
                  const exTf = [s.exchange || "NSE", s.timeframe || "5m"].filter(Boolean).join(" · ");
                  const symsList = Array.isArray(s.valid_symbols) && s.valid_symbols.length ? s.valid_symbols.join(", ") : (s.symbol || "Portfolio");
                  const winTxt = s.historical_period && s.historical_period !== "Unavailable" ? `${s.historical_period} (${s.bars_tested || 0} bars)` : (s.timeframe_desc || "Unavailable");
                  const limTxt = Array.isArray(s.data_limitations) && s.data_limitations.length ? s.data_limitations.join("; ") : "";
                  const stLabel = !dataValid ? "NO DATA" : s.enabled ? "ACTIVE" : "DISABLED";
                  const stCls = !dataValid ? "neutral" : s.enabled ? "pos" : "neg";
                  return `
                    <tr>
                      <td class="sticky-col"><strong>${esc(s.strategy)}</strong>${limTxt ? `<div class="dx-muted-sm">${esc(limTxt)}</div>` : ""}</td>
                      <td><div class="dx-muted-sm">${esc(exTf)}</div><div class="dx-muted-sm">${esc(symsList)}</div></td>
                      <td class="dx-muted-sm">${esc(winTxt)}</td>
                      <td class="num">${dataValid ? trades : "—"}</td>
                      <td class="num">${!dataValid ? "N/A" : hasSample ? `${wr.toFixed(1)}%` : `<span class="dx-muted-sm">Small sample (${trades}/${MIN_WINRATE_SAMPLE})</span>`}</td>
                      <td class="num ${!dataValid || trades === 0 ? "" : expR >= 0 ? "pos" : "neg"}">${!dataValid || trades === 0 ? "N/A" : `${expR >= 0 ? "+" : ""}${expR.toFixed(2)}R`}</td>
                      <td class="num">${dataValid && trades > 0 ? pf : "N/A"}</td>
                      <td class="num ${dataValid ? "neg" : ""}">${dataValid ? maxDdTxt : "N/A"}</td>
                      <td class="num">${dataValid && trades > 0 ? grossRet : "N/A"}</td>
                      <td class="num ${!dataValid || trades === 0 ? "" : netRetNum >= 0 ? "pos" : "neg"}">${dataValid && trades > 0 ? netRet : "N/A"}</td>
                      <td><span class="dx-badge ${stCls}">${stLabel}</span></td>
                    </tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>
          <div class="dx-mob-cards">
            ${sb.map((s) => {
              const dataValid = s.data_valid !== false && s.data_status !== "INSUFFICIENT_DATA";
              const trades = Number(s.trades || 0);
              const hasSample = trades >= MIN_WINRATE_SAMPLE;
              const wr = Number(s.win_rate_pct ?? s.win_rate ?? 0);
              const expR = Number(s.expectancy_r ?? s.avg_r ?? 0);
              const pf = s.profit_factor != null ? Number(s.profit_factor).toFixed(2) : "—";
              const netRetNum = Number(s.net_return_pct ?? s.total_return_pct ?? 0);
              const maxDdTxt = s.max_drawdown_pct != null ? `${Number(s.max_drawdown_pct).toFixed(1)}%` : "—";
              const stLabel = !dataValid ? "NO DATA" : s.enabled ? "ACTIVE" : "DISABLED";
              const stCls = !dataValid ? "neutral" : s.enabled ? "pos" : "neg";
              return `
                <article class="dx-mob-card">
                  <div class="dx-mc-top"><strong>${esc(s.strategy)}</strong><span class="dx-badge ${stCls}">${stLabel}</span></div>
                  <div class="dx-muted-sm">${esc([s.exchange || "NSE", s.timeframe || "5m", s.historical_period || ""].filter(Boolean).join(" · "))}</div>
                  <div class="dx-mc-grid">
                    <div><span class="dx-k">Trades</span><strong>${dataValid ? trades : "N/A"}</strong></div>
                    <div><span class="dx-k">Win Rate</span><strong>${!dataValid ? "N/A" : hasSample ? `${wr.toFixed(1)}%` : `&lt;${MIN_WINRATE_SAMPLE}`}</strong></div>
                    <div><span class="dx-k">Expectancy</span><strong class="${!dataValid || trades === 0 ? "" : expR >= 0 ? "pos" : "neg"}">${!dataValid || trades === 0 ? "N/A" : `${expR >= 0 ? "+" : ""}${expR.toFixed(2)}R`}</strong></div>
                    <div><span class="dx-k">PF / Max DD</span><strong>${dataValid && trades > 0 ? `${pf} / ${maxDdTxt}` : "N/A"}</strong></div>
                    <div><span class="dx-k">Gross / Net</span><strong>${dataValid && trades > 0 ? `${Number(s.gross_return_pct || 0).toFixed(2)}% / ${netRetNum.toFixed(2)}%` : "N/A"}</strong></div>
                  </div>
                </article>`;
            }).join("")}
          </div>` : `
          <div class="dx-empty-wide">
            <h3>No backtest run cached yet</h3>
            <button type="button" class="dx-btn-gold" id="bt-empty-run">Run Historical Backtest</button>
          </div>`}
      </section>
      ${(() => {
        const cat = Array.isArray(store.state?.strategy_catalogue) ? store.state.strategy_catalogue : [];
        if (!cat.length) return "";
        return `
        <details class="dx-card" style="margin-top:12px;">
          <summary style="cursor:pointer;display:flex;align-items:center;justify-content:space-between;gap:12px;list-style:none;">
            <div>
              <strong>12-Setup Intraday Strategy Research Catalogue (v2)</strong>
              <span class="dx-muted-sm" style="margin-left:8px;">Unleveraged 1X cash-equity rules · Strategies #9 (Market Profile) &amp; #12 (L2 Order-Book) disabled where data unavailable</span>
            </div>
            <span class="dx-chip">${cat.length} Setups</span>
          </summary>
          <div class="dx-table-wrap" style="margin-top:12px;">
            <table class="dx-table">
              <thead>
                <tr>
                  <th># / Strategy</th>
                  <th>Source &amp; Evidence</th>
                  <th>Regime &amp; Sessions</th>
                  <th class="num">Tested</th>
                  <th class="num">Win % / Exp</th>
                  <th>Lifecycle</th>
                </tr>
              </thead>
              <tbody>
                ${cat.map((c) => {
                  const tr = Number(c.trades_tested || 0);
                  const wrTxt = c.win_rate_pct != null && tr >= MIN_WINRATE_SAMPLE ? `${Number(c.win_rate_pct).toFixed(1)}%` : (tr > 0 ? `<${MIN_WINRATE_SAMPLE} smpl` : "—");
                  const expTxt = c.expectancy_r != null && tr > 0 ? `${Number(c.expectancy_r) >= 0 ? "+" : ""}${Number(c.expectancy_r).toFixed(2)}R` : "—";
                  const lc = String(c.lifecycle_status || "BACKTESTING");
                  const lcCls = lc === "APPROVED" || lc === "VALIDATING" ? "pos" : lc === "DATA_UNAVAILABLE" || lc === "DISABLED" ? "neg" : "neutral";
                  return `
                    <tr>
                      <td>
                        <strong>#${esc(c.catalogue_number || "—")} · ${esc(c.strategy_id)}</strong>
                        <div class="dx-muted-sm">${esc(c.name)}</div>
                      </td>
                      <td>
                        <div>${esc(c.research_source || "Research")}</div>
                        <div class="dx-muted-sm">${esc(humanizeTag(c.evidence_quality || ""))}</div>
                      </td>
                      <td>
                        <div>${esc(c.intended_regime || "—")}</div>
                        <div class="dx-muted-sm">${esc(Array.isArray(c.allowed_sessions) ? c.allowed_sessions.join(", ") : "")}</div>
                      </td>
                      <td class="num">${tr}</td>
                      <td class="num">${wrTxt} / ${expTxt}</td>
                      <td><span class="dx-badge ${lcCls}">${esc(humanizeTag(lc))}</span></td>
                    </tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>
        </details>`;
      })()}
    `;
    chartsMod.drawBacktestBars(mountEl.querySelector("#dx-bt-canvas"), sb);
    const run = async () => {
      showToast("Running verified single-timeframe historical backtest...", "gold");
      await store.runBacktest();
      showToast("Strategy scoreboard updated", "pos");
    };
    mountEl.querySelector("#bt-run-btn")?.addEventListener("click", run);
    mountEl.querySelector("#bt-empty-run")?.addEventListener("click", run);
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 14: JOURNAL (VERIFIED SAMPLE-GATED ACCURACY) ═══════════════ */
export function mountJournal(mountEl, store) {
  const render = () => safeRenderWidget(mountEl, () => {
    const journal = store.state?.journal || [];
    const acc = store.state?.agent_accuracy || {};
    const dr = store.state?.daily_risk || {};
    const val = store.state?.validation || {};
    const shadow = val.live_shadow || {};
    const shSb = shadow.scoreboard || {};
    const shOv = shSb.overall || {};
    const shSigs = shadow.recent_signals || [];
    const paper = val.paper_trading || {};
    const pAcct = paper.account || {};
    const pSb = paper.scoreboard || {};
    const pOv = pSb.overall || {};
    const pPos = paper.recent_positions || [];
    const heldActual = store.state?.held_positions || [];
    const sysH = store.state?.system_health || {};
    const resolved = Number(dr.resolved_total || 0);
    const winRateShown = resolved >= MIN_WINRATE_SAMPLE && dr.win_rate !== null
      ? `${dr.win_rate}% (${resolved} resolved signals)`
      : `Not enough data yet (${resolved}/${MIN_WINRATE_SAMPLE} resolved signals)`;

    const shResolved = Number(shOv.valid_simulated_trades || 0);
    const shWrTxt = shResolved >= MIN_WINRATE_SAMPLE && shOv.win_rate_pct != null
      ? `${shOv.win_rate_pct}% (${shResolved} trades)`
      : `<${MIN_WINRATE_SAMPLE} sample (${shResolved}/${MIN_WINRATE_SAMPLE})`;
    const pTrades = Number(pOv.trades || 0);
    const pWrTxt = pTrades >= MIN_WINRATE_SAMPLE && pOv.win_rate_pct != null
      ? `${pOv.win_rate_pct}%`
      : `<${MIN_WINRATE_SAMPLE} (${pTrades}/${MIN_WINRATE_SAMPLE})`;

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Live Shadow Validation &amp; Paper Account</h1>
          <p class="dx-sub">Verified signal rate: <strong>${esc(winRateShown)}</strong> · Data update: ${esc(sysH.market_data?.latest_data_ist || "N/A")} (${esc(sysH.market_data?.freshness || "UNVERIFIED")})</p>
        </div>
        <div class="dx-head-meta">
          <button type="button" class="dx-btn-gold dx-btn-sm" id="val-run-btn">Run Validation Cycle</button>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="paper-reset-btn">Reset Paper (₹1L · 1X)</button>
        </div>
      </div>

      <section class="dx-card">
        <div class="dx-card-head">
          <h2>PAPER ACCOUNT (1X SIMULATED — NOT ACTUAL CAPITAL)</h2>
          <span class="dx-badge ${pAcct.daily_loss_locked ? "neg" : pAcct.cooldown_active ? "neutral" : "pos"}">${pAcct.daily_loss_locked ? "DAILY LOSS LOCKED" : pAcct.cooldown_active ? "COOLDOWN (3 LOSSES)" : "SIMULATED ACTIVE"}</span>
        </div>
        <div class="dx-stat-grid">
          <div class="dx-stat"><span class="dx-k">Simulated Capital / Equity</span><strong>${fmtINR(pAcct.initial_capital_inr ?? 100000)} / ${fmtINR(pAcct.equity_inr ?? 100000)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Simulated Net P&amp;L (After Costs)</span><strong class="${Number(pAcct.realized_pnl_inr || 0) >= 0 ? "pos" : "neg"}">${fmtINR(pAcct.realized_pnl_inr ?? 0)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Trades · Win % · Expectancy</span><strong>${pTrades} · ${esc(pWrTxt)} · ${Number(pOv.expectancy_r || 0).toFixed(2)}R</strong></div>
          <div class="dx-stat"><span class="dx-k">Max DD · Leverage · Trades Today</span><strong>${Number(pAcct.max_drawdown_pct || 0).toFixed(2)}% · ${Number(pAcct.leverage_x || 1).toFixed(1)}X · ${pAcct.trades_today ?? 0}/${pAcct.max_trades_per_day ?? 3}</strong></div>
        </div>
        ${pPos.length ? `
          <div class="dx-table-scroll" style="margin-top:12px;">
            <table class="dx-table">
              <thead><tr><th class="sticky-col">Symbol / Exch</th><th>Strategy · Model</th><th>Dir · Variant</th><th>Trigger / Fill / SL / T1</th><th class="num">Qty · Costs</th><th>Net P&amp;L</th><th>Status</th></tr></thead>
              <tbody>
                ${pPos.slice(0, 20).map((p) => {
                  const pnl = Number(p.net_pnl_inr || 0);
                  const stCls = p.status === "OPEN" || p.status === "PARTIALLY_CLOSED" ? "pos" : p.status === "REJECTED" || p.exit_reason === "STOP_LOSS" ? "neg" : "neutral";
                  return `
                    <tr>
                      <td class="sticky-col"><strong>${esc(p.exchange)}:${esc(p.symbol)}</strong><div class="dx-muted-sm">${esc(p.opened_ist || "")}</div></td>
                      <td>${esc(p.strategy_id)}<div class="dx-muted-sm">${esc(p.rl_model_version || "NONE")}</div></td>
                      <td><span class="dx-badge ${p.direction === "LONG" ? "pos" : "neg"}">${esc(p.direction)}</span><div class="dx-muted-sm">${esc(p.session_bucket || "")}</div></td>
                      <td>${fmtINR(p.trigger_price)} / ${p.fill_entry_price != null ? fmtINR(p.fill_entry_price) : "Pending"} / ${fmtINR(p.current_sl)} / ${fmtINR(p.target_1)}</td>
                      <td class="num">${p.qty_remaining}/${p.qty_initial} sh<div class="dx-muted-sm">Cost ${fmtINR((p.charges_inr || 0) + (p.slippage_inr || 0))}</div></td>
                      <td class="${pnl >= 0 ? "pos" : "neg"}">${fmtINR(pnl)} (${Number(p.realized_r || 0).toFixed(2)}R)</td>
                      <td><span class="dx-badge ${stCls}">${esc(p.status)}</span><div class="dx-muted-sm">${esc(p.exit_reason || "SIMULATED")}</div></td>
                    </tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>` : `<p class="dx-muted-sm" style="margin-top:10px;">No simulated paper positions recorded yet.</p>`}
      </section>

      <section class="dx-card">
        <div class="dx-card-head">
          <h2>LIVE SHADOW VALIDATION (IMMUTABLE SIGNALS)</h2>
          <span class="dx-chip">${esc(shSb.validation_period || "No shadow period yet")}</span>
        </div>
        <div class="dx-stat-grid">
          <div class="dx-stat"><span class="dx-k">Evaluated Signals / Trades</span><strong>${shOv.total_signals ?? 0} / ${shResolved}</strong></div>
          <div class="dx-stat"><span class="dx-k">Shadow Win % (Sample Gated)</span><strong>${esc(shWrTxt)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Shadow Net P&amp;L · Expectancy</span><strong class="${Number(shOv.net_pnl_inr || 0) >= 0 ? "pos" : "neg"}">${fmtINR(shOv.net_pnl_inr ?? 0)} · ${Number(shOv.expectancy_r || 0).toFixed(2)}R</strong></div>
          <div class="dx-stat"><span class="dx-k">ACTUAL USER POSITIONS (SEPARATE)</span><strong>${heldActual.length} confirmed holding(s) · Never altered by simulations</strong></div>
        </div>
        ${shSigs.length ? `
          <div class="dx-table-scroll" style="margin-top:12px;">
            <table class="dx-table">
              <thead><tr><th class="sticky-col">Stock · Time</th><th>Strategy · RL</th><th>Regime · Session</th><th>Decision</th><th>Levels (Trig / SL / T1)</th><th>Freshness</th><th>Outcome</th></tr></thead>
              <tbody>
                ${shSigs.slice(0, 20).map((s) => `
                  <tr>
                    <td class="sticky-col"><strong>${esc(s.exchange)}:${esc(s.symbol)}</strong><div class="dx-muted-sm">${esc(s.created_ist || "")}</div></td>
                    <td>${esc(s.strategy_id)}<div class="dx-muted-sm">${esc(s.rl_model_version || "NONE")}</div></td>
                    <td>${esc(s.market_regime)}<div class="dx-muted-sm">${esc(s.session_bucket)}</div></td>
                    <td><span class="dx-badge ${s.decision === "LONG" ? "pos" : s.decision === "SHORT" ? "neg" : "neutral"}">${esc(s.decision)}</span></td>
                    <td>${s.entry_trigger != null ? `${fmtINR(s.entry_trigger)} / ${fmtINR(s.stop_loss)} / ${fmtINR(s.target_1)}` : "—"}</td>
                    <td>${esc(s.data_freshness)} · ${esc(s.validation_status)}</td>
                    <td>${esc(s.evaluation_status)} (${esc(s.outcome_label || "—")}) ${s.evaluation_status === "RESOLVED" ? `${Number(s.realized_r || 0).toFixed(2)}R` : ""}</td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>` : `<p class="dx-muted-sm" style="margin-top:10px;">No immutable shadow signals recorded yet.</p>`}
      </section>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Per-Agent Resolution Tracking &amp; Signal History (${journal.length})</h2></div>
        <div class="dx-stat-grid">
          ${Object.entries(acc).map(([ag, info]) => {
            const tot = Number(info.total || 0);
            const pctTxt = tot >= MIN_WINRATE_SAMPLE ? `${info.win_rate}%` : `Sample ${tot}/${MIN_WINRATE_SAMPLE}`;
            return `<div class="dx-stat"><span class="dx-k">${esc(ag.toUpperCase())}</span><strong>${pctTxt}</strong></div>`;
          }).join("") || `<p class="dx-muted-sm">No resolved agent outcomes yet.</p>`}
        </div>
        ${journal.length ? `
          <div class="dx-table-scroll" style="margin-top:12px;">
            <table class="dx-table">
              <thead><tr><th class="sticky-col">Stock</th><th>Strategy</th><th>Dir</th><th>Levels (E / SL / T1)</th><th class="num">R:R · Conf</th><th>Outcome</th></tr></thead>
              <tbody>
                ${journal.map((j) => `
                  <tr>
                    <td class="sticky-col"><strong>${esc(j.symbol)}</strong><div class="dx-muted-sm">${esc(j.created_ist || "")}</div></td>
                    <td>${esc(j.strategy)}</td>
                    <td><span class="dx-badge ${j.direction === "LONG" ? "pos" : "neg"}">${esc(j.direction)}</span></td>
                    <td>${fmtINR(j.entry)} / ${fmtINR(j.sl)} / ${fmtINR(j.t1)}</td>
                    <td class="num">${j.rr ? `1:${j.rr}` : "—"} · ${j.confidence ? `${j.confidence}%` : "—"}</td>
                    <td>${esc(j.status)} (${j.realized_r}R)</td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>` : `<div class="dx-empty-wide"><h3>No signals logged in journal yet</h3><a href="#/signals" class="dx-btn-outline">View Live Signals</a></div>`}
      </section>
    `;
    mountEl.querySelector("#val-run-btn")?.addEventListener("click", async () => {
      showToast("Running non-executing live shadow & paper validation cycle...", "gold");
      await store.runValidationCycle("5m");
      showToast("Validation cycle updated", "pos");
    });
    mountEl.querySelector("#paper-reset-btn")?.addEventListener("click", async () => {
      showToast("Resetting simulated paper account to ₹1,00,000 (1X)...", "gold");
      await store.resetPaperAccount(100000, 1.0);
      showToast("Paper account reset (actual holdings untouched)", "pos");
    });
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 15: AGENTS (DYNAMIC COUNT) ═══════════════ */
export function mountAgents(mountEl, store) {
  let selAgent = "news_agent";
  let rlGov = null;

  const loadGov = async () => {
    try {
      rlGov = await store.fetchRlGovernance();
    } catch (_) {
      rlGov = null;
    }
    render();
  };

  const render = () => safeRenderWidget(mountEl, () => {
    const dir = store.state?.agents_directory || [];
    const logs = store.state?.agent_logs || [];
    const count = getDynamicAgentCount(store.state);
    const activeAg = dir.find((a) => a.agent_name === selAgent) || dir[0];
    if (activeAg) selAgent = activeAg.agent_name;

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Agents Pipeline Directory</h1>
          <p class="dx-sub">${count} active agents synchronized dynamically with live runtime telemetry.</p>
        </div>
        <span class="dx-badge gold">${count} AGENTS</span>
      </div>

      ${renderRlHealthPanel(store.state?.rl_research || {})}
      ${renderRlGovernanceCard(rlGov)}
      <div class="dx-2col">
        <section class="dx-card">
          <div class="dx-ag-list">
            ${dir.map((a) => `
              <button type="button" class="dx-ag-card ${a.agent_name === selAgent ? "active" : ""}" data-ag-sel="${esc(a.agent_name)}">
                <div class="dx-sc-head"><strong>${esc(a.label)}</strong><span class="dx-badge ${a.state === "ERROR" ? "neg" : a.state === "RUNNING" ? "gold" : "pos"}">${esc(humanizeTag(a.state || "READY"))}</span></div>
                <div class="dx-muted-sm">${esc(cleanEngineSummary(a.currently_doing || a.summary || ""))}</div>
              </button>`).join("") || `<p class="dx-muted-sm">Loading pipeline registry...</p>`}
          </div>
        </section>

        <section class="dx-card">
          ${activeAg ? `
            <div class="dx-card-head"><h2>${esc(activeAg.label)}</h2><span class="dx-badge gold">${esc(activeAg.state)}</span></div>
            <p class="dx-why-box">${esc(activeAg.role || activeAg.currently_doing || "")}</p>
            <div class="dx-kv-list">
              ${Object.entries(activeAg.inputs || {}).map(([k, v]) => `<div><span class="dx-k">${esc(k)}</span><strong>${esc(v)}</strong></div>`).join("")}
            </div>
            <div class="dx-label-sm" style="margin-top:12px;">LIVE OUTPUTS</div>
            <div class="dx-kv-list">
              ${Object.entries(activeAg.outputs || {}).map(([k, v]) => `<div><span class="dx-k">${esc(k)}</span><strong>${esc(v)}</strong></div>`).join("")}
            </div>
            <div class="dx-label-sm" style="margin-top:12px;">RECENT EXECUTION LOGS</div>
            <ul class="dx-clean-list">
              ${logs.filter((l) => l.agent_name === activeAg.agent_name).slice(0, 5).map((l) => `<li><span class="dx-muted-sm">${esc(l.created_ist)}</span> · <strong>${esc(l.symbol)}</strong> — ${esc(cleanEngineSummary(l.summary))}</li>`).join("") || `<li class="dx-muted-sm">No events logged yet.</li>`}
            </ul>` : `<p class="dx-muted-sm">Select an agent on the left to inspect inputs &amp; outputs.</p>`}
        </section>
      </div>
    `;
    mountEl.querySelectorAll("[data-ag-sel]").forEach((b) => { b.onclick = () => { selAgent = b.dataset.agSel; render(); }; });
    bindRlGovernanceEvents(mountEl, store, loadGov);
  });
  loadGov();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 16: AUDIT LOGS ═══════════════ */
export function mountLogs(mountEl, store) {
  let flt = "";
  const render = () => safeRenderWidget(mountEl, () => {
    const dir = store.state?.agents_directory || [];
    const logs = (store.state?.agent_logs || []).filter((l) => !flt || l.agent_name === flt);
    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Agent Execution Audit Logs</h1>
          <p class="dx-sub">Chronological trace across all ${getDynamicAgentCount(store.state)} active agents.</p>
        </div>
        <select id="log-flt" aria-label="Filter by agent">
          <option value="">All Agents</option>
          ${dir.map((a) => `<option value="${esc(a.agent_name)}" ${flt === a.agent_name ? "selected" : ""}>${esc(a.label)}</option>`).join("")}
        </select>
      </div>
      <section class="dx-card">
        ${logs.length ? `
          <div class="dx-table-scroll">
            <table class="dx-table">
              <thead><tr><th>Time (IST)</th><th>Agent</th><th>Symbol</th><th>Bias</th><th class="num">Conf</th><th>Summary</th></tr></thead>
              <tbody>
                ${logs.map((l) => {
                  const agObj = dir.find((x) => x.agent_name === l.agent_name);
                  const agLabel = agObj?.label || humanizeTag(l.agent_name);
                  return `<tr><td class="dx-muted-sm">${esc(l.created_ist)}</td><td>${esc(agLabel)}</td><td><strong>${esc(l.symbol)}</strong></td><td>${esc(humanizeTag(l.bias))}</td><td class="num">${l.confidence ?? 0}%</td><td>${esc(cleanEngineSummary(l.summary))}</td></tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>` : `<div class="dx-empty-wide"><h3>No execution events match</h3></div>`}
      </section>`;
    mountEl.querySelector("#log-flt").onchange = (e) => { flt = e.target.value; render(); };
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 17: ALERTS (AUTOMATIC AUTOPILOT; MANUAL TEST & DEV NOTES IN ACCORDION) ═══════════════ */
export function mountAlerts(mountEl, store) {
  const render = () => safeRenderWidget(mountEl, () => {
    const st = store.state;
    const ch = st?.alert_channels || {};
    const alerts = st?.alerts || [];
    const held = st?.held_positions || [];
    const dr = st?.daily_risk || {};
    const autoOn = Boolean(dr.telegram_live_enabled ?? true);
    const anyChanReady = Boolean(ch.ntfy_configured || ch.telegram_configured);
    const phaseCnt = Number((st?.phase_signals || []).length);
    const lastPulse = dr.last_telegram_pulse_ist || "Automatic during live market (09:15–15:30 IST)";

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Automatic ntfy &amp; Telegram Alerts</h1>
          <p class="dx-sub">Zero manual action required — valid 20/200 MA crossings, market phase shifts, 5m updates, and daily picks push automatically.</p>
        </div>
        <div class="dx-row-gap">
          <span class="dx-badge ${autoOn ? "pos" : "neg"}">${autoOn ? "AUTOPILOT ON" : "AUTOPILOT PAUSED"}</span>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="al-auto-tgl">${autoOn ? "Pause Auto-Alerts" : "Resume Auto-Alerts"}</button>
        </div>
      </div>

      <section class="dx-card">
        <div class="dx-card-head">
          <h2>Automatic Delivery Channels &amp; Schedule</h2>
          <span class="dx-badge ${anyChanReady ? "pos" : "gold"}">${anyChanReady ? "CONNECTED" : "AWAITING CHANNEL SETUP"}</span>
        </div>

        <div class="dx-kv-strip" style="margin-bottom:12px;">
          <span>iPhone Push (ntfy): <strong class="${ch.ntfy_status === "OPERATIONAL" || ch.ntfy_status === "CONNECTED" ? "pos" : ch.ntfy_status === "FAILED" ? "neg" : "neutral"}">${esc(ch.ntfy_status || (ch.ntfy_configured ? "CONFIGURED" : "DISABLED"))}</strong></span>
          <span>Telegram: <strong class="${ch.telegram_status === "OPERATIONAL" || ch.telegram_status === "CONNECTED" ? "pos" : ch.telegram_status === "FAILED" ? "neg" : "neutral"}">${esc(ch.telegram_status || (ch.telegram_configured ? "CONFIGURED" : "DISABLED"))}${ch.telegram_configured ? ` (${ch.telegram_recipients || 1} chat${(ch.telegram_recipients || 1) > 1 ? "s" : ""})` : ""}</strong></span>
          <span>WhatsApp Cloud API: <strong class="${ch.whatsapp_status === "OPERATIONAL" || ch.whatsapp_status === "CONNECTED" ? "pos" : ch.whatsapp_status === "FAILED" ? "neg" : "neutral"}">${esc(ch.whatsapp_status || "DISABLED")}</strong>${ch.whatsapp_top3_only !== false ? " · Top 3 Stocks ONLY" : ""}${ch.whatsapp_enabled ? ` · ${ch.whatsapp_paid_allowed ? `Budget ₹${Number(ch.whatsapp_monthly_budget_inr || 0).toFixed(0)}` : "₹0 Free-Only Guard"}` : ""}</span>
          <span>Last 5m Auto-Pulse: <strong>${esc(lastPulse)}</strong></span>
        </div>

        <div class="dx-kv-list">
          <div>
            <span class="dx-k">60s All-NSE Non-Penny (&ge; ₹90) 20/200 MA &amp; Phase Scanner</span>
            <strong class="pos">Automatic · ${phaseCnt} active signal${phaseCnt === 1 ? "" : "s"}</strong>
          </div>
          <div>
            <span class="dx-k">25s Live Held-Position Monitor (Reply &ldquo;I bought &lt;STOCK&gt;&rdquo; on Telegram)</span>
            <strong class="pos">Automatic · ${held.length} holding${held.length === 1 ? "" : "s"} watched by all agents</strong>
          </div>
          <div>
            <span class="dx-k">Live Intraday 5-Minute Update (09:15–15:30 IST, Exchange Trading Days)</span>
            <strong class="${autoOn ? "pos" : "neg"}">${autoOn ? "Automatic every 5 min" : "Paused"}</strong>
          </div>
          <div>
            <span class="dx-k">Scheduled Pre-Market / 09:10 Top Picks / 15:35 Review</span>
            <strong class="pos">Automatic (08:30 · 09:10 · 15:35 IST)</strong>
          </div>
          <div>
            <span class="dx-k">WhatsApp Top 3 Stocks ONLY (09:10 IST &amp; Live Top 3 Updates)</span>
            <strong class="${ch.whatsapp_configured ? "pos" : "gold"}">${ch.whatsapp_configured ? "Active · Strictly Top 3 (>= ₹90)" : "Top 3 Filter Ready · Add Meta Credentials"}</strong>
          </div>
          <div>
            <span class="dx-k">Urgent &ldquo;SELL ASAP&rdquo; Protection (SL Hit · Negative News · Reversal · 15:10 Exit)</span>
            <strong class="pos">Immediate push to Telegram + ntfy</strong>
          </div>
        </div>

        <p class="dx-muted-sm" style="margin-top:12px;">
          Alerts run automatically on the DHANVIX schedule — no manual push is needed. Keep your iPhone ntfy topic or Telegram bot linked to receive instant notifications even when this website is closed.
        </p>

        <details class="dx-accordion" style="margin-top:14px;">
          <summary>Diagnostic test &amp; channel setup details</summary>
          <div style="margin-top:12px; display:flex; flex-direction:column; gap:12px;">
            <div class="dx-row-gap">
              <button type="button" class="dx-btn-outline dx-btn-sm" id="al-pulse-now">Run One-Off Diagnostic Pulse Now</button>
            </div>
            <form id="al-test-form" class="dx-form-grid">
              <label class="dx-field">
                <span>Channel</span>
                <select id="al-chan">
                  <option value="ALL" selected>iPhone ntfy App + Telegram</option>
                  <option value="NTFY">iPhone ntfy App Only</option>
                  <option value="TELEGRAM">Telegram Only</option>
                  <option value="WHATSAPP">WhatsApp Only (Top 3 Stocks ONLY)</option>
                </select>
              </label>
              <label class="dx-field">
                <span>Test Message</span>
                <input type="text" id="al-msg" value="DHANVIX live alert check"/>
              </label>
              <button type="submit" class="dx-btn-outline">Send Diagnostic Test</button>
            </form>
            <p class="dx-muted-sm" style="margin:0;">
              Alerts are logged in persistent storage and dispatched over HTTPS. For cloud execution independent of your laptop, run separated <code>worker.py</code> and <code>scheduler.py</code> processes alongside <code>web_server.py</code> (with PostgreSQL configured via <code>DATABASE_URL</code>). WhatsApp is locked to Top 3 Stocks ONLY (<code>WHATSAPP_TOP3_ONLY=true</code>) and stays blocked until Meta Cloud API credentials &amp; recipient number are configured.
            </p>
          </div>
        </details>
      </section>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Telegram-Monitored Active Holdings (${held.length})</h2></div>
        ${held.length ? `<ul class="dx-clean-list">${held.map((p) => `<li><span class="dx-badge ${p.status === "SELL_WARNED" ? "neg" : "pos"}">${esc(humanizeTag(p.status))}</span> <strong>${esc(p.side)} ${esc(p.symbol)}</strong> @ ${fmtINR(p.buy_price)} · Target ${fmtINR(p.target_1)} · SL ${fmtINR(p.stop_loss)}${p.warning_reason ? `<div class="neg" style="font-size:12px;">Threat: ${esc(p.warning_reason)}</div>` : `<div class="dx-muted-sm">All agents monitoring continuously every 25s (even when website is closed)</div>`}</li>`).join("")}</ul>` : `<p class="dx-muted-sm">No active holdings registered yet. Message your Telegram bot <strong>&ldquo;I bought TATASTEEL&rdquo;</strong> anytime — all agents will monitor it and send an urgent <strong>SELL ASAP</strong> alert if anything turns wrong.</p>`}
      </section>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Recent Auto-Dispatch Log (${alerts.length})</h2></div>
        ${alerts.length ? `<ul class="dx-clean-list">${alerts.map((x) => `<li><span class="dx-badge ${x.delivered ? "pos" : "gold"}">${esc(x.channel)}</span> <strong>${esc(x.symbol)}</strong> · ${esc(x.created_ist)} — ${esc(cleanAlertStatusNote(x.status_note))}<div class="dx-muted-sm">${esc(cleanEngineSummary(x.message))}</div></li>`).join("")}</ul>` : `<p class="dx-muted-sm">No dispatches logged yet.</p>`}
      </section>
    `;

    mountEl.querySelector("#al-test-form").onsubmit = async (e) => {
      e.preventDefault();
      await store.sendAlert(mountEl.querySelector("#al-chan").value, "DHANVIX", mountEl.querySelector("#al-msg").value);
      showToast("Diagnostic test processed", "gold");
    };
    mountEl.querySelector("#al-pulse-now").onclick = async () => {
      await store.push5mAlerts();
      showToast("Diagnostic pulse processed", "gold");
    };
    mountEl.querySelector("#al-auto-tgl").onclick = async () => {
      await store.toggleAutoAlerts(!autoOn);
      showToast(`Automatic alerts ${!autoOn ? "enabled" : "paused"}`, "gold");
    };
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 18: SETTINGS (CAPITAL, THEME, BEGINNER/PRO, DEV ACCORDION) ═══════════════ */
export function mountSettings(mountEl, store) {
  const render = () => safeRenderWidget(mountEl, () => {
    const st = store.state;
    const dr = st?.daily_risk || {};
    const h = st?.adapters_health || {};
    const cap = Number(dr.capital_inr || 100000);

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Platform Settings</h1>
          <p class="dx-sub">Customize experience complexity, official theme, capital risk budget, and inspect diagnostics.</p>
        </div>
      </div>

      <div class="dx-2col">
        <section class="dx-card">
          <div class="dx-card-head"><h2>Experience &amp; Theme</h2></div>
          <div class="dx-label-sm">View complexity</div>
          <div class="dx-seg-row" style="margin-bottom:14px;">
            <button type="button" class="dx-seg-btn ${store.prefs.mode === "beginner" ? "active" : ""}" id="set-m-beg"><strong>Beginner</strong><span>Clear verdicts &amp; plain English.</span></button>
            <button type="button" class="dx-seg-btn ${store.prefs.mode === "pro" ? "active" : ""}" id="set-m-pro"><strong>Pro</strong><span>Full matrices &amp; audit telemetry.</span></button>
          </div>
          <div class="dx-label-sm">Visual theme</div>
          <div class="dx-seg-row">
            <button type="button" class="dx-seg-btn ${store.prefs.theme === "dark" ? "active" : ""}" id="set-t-dark"><strong>Obsidian &amp; Gold</strong><span>Default DHANVIX dark terminal.</span></button>
            <button type="button" class="dx-seg-btn ${store.prefs.theme === "light" ? "active" : ""}" id="set-t-light"><strong>Ivory &amp; Bronze</strong><span>High-contrast daylight mode.</span></button>
          </div>
        </section>

        <section class="dx-card">
          <div class="dx-card-head"><h2>Capital &amp; Risk Preferences</h2></div>
          <form id="set-cap-form" class="dx-form-grid">
            <label class="dx-field"><span>Trading Capital (INR ₹)</span><input type="number" id="set-cap-in" value="${cap}" min="1000" step="500"/></label>
            <label class="dx-check-row dx-col-span">
              <input type="checkbox" id="set-lev-in" ${store.prefs.leverageOptIn ? "checked" : ""}/>
              <span>Opt in to 5X Intraday Leverage view (Warning: amplifies losses)</span>
            </label>
            <button type="submit" class="dx-btn-gold">Save Settings</button>
          </form>

          <details class="dx-accordion" style="margin-top:14px;">
            <summary>System health, workers &amp; market data feeds</summary>
            ${(() => {
              const sysh = st?.system_health || {};
              const w = sysh.worker || {};
              const sc = sysh.scheduler || {};
              const dbh = sysh.database || {};
              const jbs = sysh.jobs || {};
              const ch = sysh.channels || st?.alert_channels || {};
              const badgeCls = (s) => (s === "OPERATIONAL" || s === "CONNECTED" ? "pos" : s === "FAILED" || s === "STALE" || s === "CRITICAL" ? "neg" : "neutral");
              return `
            <div class="dx-kv-list" style="margin-top:8px;">
              <div><span class="dx-k">System Overall / API</span><strong class="${badgeCls(sysh.overall_status)}">${esc(sysh.overall_status || "UNVERIFIED")} · API ${esc(sysh.api?.status || "OPERATIONAL")}</strong></div>
              <div><span class="dx-k">Background Worker</span><strong class="${badgeCls(w.status)}">${esc(w.status || "NOT_STARTED")}${w.last_heartbeat_ist ? ` (${esc(w.last_heartbeat_ist)})` : ""}</strong></div>
              <div><span class="dx-k">Cloud Scheduler</span><strong class="${badgeCls(sc.status)}">${esc(sc.status || "NOT_STARTED")}${sc.last_heartbeat_ist ? ` (${esc(sc.last_heartbeat_ist)})` : ""}</strong></div>
              <div><span class="dx-k">Database (${esc(dbh.backend || "sqlite")})</span><strong class="${badgeCls(dbh.status)}">${esc(dbh.status || "UNKNOWN")}${dbh.latency_ms != null ? ` · ${dbh.latency_ms}ms` : ""}</strong></div>
              <div><span class="dx-k">Job Activity (Pending / Failed)</span><strong>Pending ${Number(jbs.PENDING || 0)} · Failed ${Number(jbs.DEAD_LETTER || 0)} · Last Scan: ${esc(jbs.last_scan_ist || "—")}</strong></div>
              <div><span class="dx-k">Last Analysis / Position Monitor</span><strong>${esc(jbs.last_analysis_ist || "—")} · PosMon: ${esc(jbs.last_position_monitor_ist || "—")}</strong></div>
              <div><span class="dx-k">Market Calendar (NSE/BSE · IST)</span><strong class="${st?.market_status?.calendar_verified ? "pos" : "neg"}">${esc(st?.market_status?.calendar_verified ? `${st.market_status.status_label} · Verified` : `UNVERIFIED (${st?.market_status?.error || "Check calendar"})`)}</strong></div>
              <div><span class="dx-k">Market Data Freshness (${esc(h.yfinance?.provider || "yfinance")})</span><strong>${esc(sysh.market_data?.freshness || h.yfinance?.status || "IDLE")}</strong></div>
              <div><span class="dx-k">Notification Channels</span><strong>TG: ${esc(ch.telegram_status || "DISABLED")} · WA: ${esc(ch.whatsapp_status || "DISABLED")} · ntfy: ${esc(ch.ntfy_status || "DISABLED")}</strong></div>
              ${(() => { const rh = st?.rl_research?.health || {}; return '<div><span class=\"dx-k\">RL Worker / PyTorch</span><strong>' + esc(rh.rl_worker_status || 'NOT_DEPLOYED') + ' · ' + esc(rh.torch_status || 'UNKNOWN') + '</strong></div><div><span class=\"dx-k\">RL Model / Validation</span><strong>' + esc(rh.model_status || 'NOT_TRAINED') + ' · ' + esc(rh.validation_status || 'NOT VALIDATED') + '</strong></div>'; })()}
              <div><span class="dx-k">Client Version</span><strong>${APP_VERSION}</strong></div>
            </div>`;
            })()}
            <button type="button" class="dx-btn-ghost dx-btn-sm" id="set-reob" style="margin-top:10px;">Replay Welcome Onboarding</button>
          </details>
        </section>
      </div>
    `;

    mountEl.querySelector("#set-m-beg").onclick = () => { store.setPref({ mode: "beginner" }); showToast("Switched to Beginner mode", "gold"); };
    mountEl.querySelector("#set-m-pro").onclick = () => { store.setPref({ mode: "pro" }); showToast("Switched to Pro mode", "gold"); };
    mountEl.querySelector("#set-t-dark").onclick = () => { store.setPref({ theme: "dark" }); showToast("Obsidian & Gold theme active", "gold"); };
    mountEl.querySelector("#set-t-light").onclick = () => { store.setPref({ theme: "light" }); showToast("Light Ivory theme active", "gold"); };
    mountEl.querySelector("#set-reob").onclick = () => { store.setPref({ onboarded: false }); location.reload(); };
    mountEl.querySelector("#set-cap-form").onsubmit = async (e) => {
      e.preventDefault();
      const nextCap = Math.max(1000, Number(mountEl.querySelector("#set-cap-in").value) || 100000);
      const optIn = mountEl.querySelector("#set-lev-in").checked;
      store.setPref({ leverageOptIn: optIn });
      await store.updateCapital(nextCap, optIn ? 5.0 : 1.0);
      showToast("Settings saved", "pos");
    };
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 19: ABOUT / DISCLAIMER & GLOSSARY ═══════════════ */
export function mountAbout(mountEl, store) {
  const { maxRiskPct } = getRiskSizingProfile(store?.state);
  mountEl.innerHTML = `
    <div class="dx-page-head">
      <div>
        <h1 class="dx-h1">About DHANVIX &amp; Risk Disclosure</h1>
        <p class="dx-sub">Cash-equity intraday decision-support architecture, glossary, and compliance boundaries.</p>
      </div>
    </div>

    <div class="dx-2col">
      <section class="dx-card">
        <div class="dx-card-head"><h2>Regulatory &amp; Safety Principles</h2></div>
        <ul class="dx-bullets">
          <li><strong>Educational Decision-Support Only:</strong> DHANVIX does not provide SEBI-registered investment advice or execute orders automatically.</li>
          <li><strong>NSE Cash Equities Only:</strong> Strictly equity cash setups (NO F&amp;O options or futures).</li>
          <li><strong>Capital Protection Guardrails:</strong> Default 1X cash position sizing, maximum ${maxRiskPct}% risk per trade, daily loss cap lock (-3%), 15:10 IST hard exit reminder, and backtest auto-disable if historical expectancy turns negative.</li>
          <li><strong>No Performance Guarantees:</strong> Historical backtests are simulations over past data and never guarantee future profits.</li>
        </ul>
      </section>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Plain-English Glossary</h2></div>
        <div class="dx-glossary-grid">
          ${Object.entries(JARGON_GLOSSARY).map(([term, def]) => `<div class="dx-gl-item"><strong>${esc(term)}</strong><p>${esc(def)}</p></div>`).join("")}
        </div>
      </section>
    </div>
  `;
  return { unmount: () => {} };
}
