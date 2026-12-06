/**
 * web/js/views_system.js
 * Lazy view renderers for INTELLIGENCE, PERFORMANCE, and SYSTEM sections:
 *   #/news, #/assistant, #/backtest, #/journal, #/agents, #/logs, #/alerts, #/settings, #/about
 */

import { esc, fmtINR, fmtCompactINR, infoTip, getDynamicAgentCount, JARGON_GLOSSARY, APP_VERSION, humanizeTag, cleanEngineSummary } from "/js/branding.js";
import { showToast, safeRenderWidget } from "/js/ui.js";

const MIN_WINRATE_SAMPLE = 30;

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

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Backtest / Strategy Scoreboard</h1>
          <p class="dx-sub">Historical simulation results only — not a guarantee of future live returns. Win rates display only at &ge; ${MIN_WINRATE_SAMPLE} trades.</p>
        </div>
        <button type="button" class="dx-btn-gold dx-btn-sm" id="bt-run-btn">Run 6–12M Backtest</button>
      </div>

      <section class="dx-card">
        <div class="dx-warn-box" style="margin-bottom:12px;">Backtest metrics are historical simulations, not a guarantee of future performance. Strategies automatically disable when expectancy drops below threshold.</div>
        <div class="dx-canvas-box sm"><canvas id="dx-bt-canvas"></canvas></div>
      </section>

      <section class="dx-card">
        ${sb.length ? `
          <div class="dx-desktop-table dx-table-scroll">
            <table class="dx-table">
              <thead><tr><th class="sticky-col">Strategy</th><th class="num">Trades</th><th class="num">Win Rate</th><th class="num">Avg R</th><th class="num">Max DD</th><th>Date Window</th><th>Status</th></tr></thead>
              <tbody>
                ${sb.map((s) => {
                  const trades = Number(s.trades || 0);
                  const hasSample = trades >= MIN_WINRATE_SAMPLE;
                  const wr = Number(s.win_rate_pct ?? s.win_rate ?? 0);
                  const avgR = Number(s.avg_r ?? s.expectancy_r ?? 0);
                  const maxDdTxt = s.max_drawdown_pct != null ? `${Number(s.max_drawdown_pct).toFixed(1)}%` : `${Number(s.max_drawdown_r ?? 0).toFixed(2)}R`;
                  const winTxt = s.timeframe_desc || s.data_window || "6–12m";
                  return `
                    <tr>
                      <td class="sticky-col"><strong>${esc(s.strategy)}</strong></td>
                      <td class="num">${trades}</td>
                      <td class="num">${hasSample ? `${wr.toFixed(1)}%` : `<span class="dx-muted-sm">Not enough data yet (${trades}/${MIN_WINRATE_SAMPLE})</span>`}</td>
                      <td class="num ${avgR >= 0 ? "pos" : "neg"}">${avgR >= 0 ? "+" : ""}${avgR.toFixed(2)}R</td>
                      <td class="num neg">${maxDdTxt}</td>
                      <td class="dx-muted-sm">${esc(winTxt)}</td>
                      <td><span class="dx-badge ${s.enabled ? "pos" : "neg"}">${s.enabled ? "ACTIVE" : "DISABLED"}</span></td>
                    </tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>
          <div class="dx-mob-cards">
            ${sb.map((s) => {
              const trades = Number(s.trades || 0);
              const hasSample = trades >= MIN_WINRATE_SAMPLE;
              const wr = Number(s.win_rate_pct ?? s.win_rate ?? 0);
              const avgR = Number(s.avg_r ?? s.expectancy_r ?? 0);
              const maxDdTxt = s.max_drawdown_pct != null ? `${Number(s.max_drawdown_pct).toFixed(1)}%` : `${Number(s.max_drawdown_r ?? 0).toFixed(2)}R`;
              return `
                <article class="dx-mob-card">
                  <div class="dx-mc-top"><strong>${esc(s.strategy)}</strong><span class="dx-badge ${s.enabled ? "pos" : "neg"}">${s.enabled ? "ACTIVE" : "DISABLED"}</span></div>
                  <div class="dx-mc-grid">
                    <div><span class="dx-k">Trades</span><strong>${trades}</strong></div>
                    <div><span class="dx-k">Win Rate</span><strong>${hasSample ? `${wr.toFixed(1)}%` : `&lt;${MIN_WINRATE_SAMPLE}`}</strong></div>
                    <div><span class="dx-k">Avg R</span><strong class="${avgR >= 0 ? "pos" : "neg"}">${avgR >= 0 ? "+" : ""}${avgR.toFixed(2)}R</strong></div>
                    <div><span class="dx-k">Max DD</span><strong class="neg">${maxDdTxt}</strong></div>
                  </div>
                </article>`;
            }).join("")}
          </div>` : `
          <div class="dx-empty-wide">
            <h3>No backtest run cached yet</h3>
            <button type="button" class="dx-btn-gold" id="bt-empty-run">Run Historical Backtest</button>
          </div>`}
      </section>
    `;
    chartsMod.drawBacktestBars(mountEl.querySelector("#dx-bt-canvas"), sb);
    const run = async () => {
      showToast("Running 6–12m historical backtest...", "gold");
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
    const resolved = Number(dr.resolved_total || 0);
    const winRateShown = resolved >= MIN_WINRATE_SAMPLE && dr.win_rate !== null
      ? `${dr.win_rate}% (${resolved} resolved signals)`
      : `Not enough data yet (${resolved}/${MIN_WINRATE_SAMPLE} resolved signals)`;

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Signal Journal &amp; Per-Agent Accuracy</h1>
          <p class="dx-sub">Verified win rate: <strong>${esc(winRateShown)}</strong> · Recorded from live signals.</p>
        </div>
      </div>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Per-Agent Resolution Tracking</h2></div>
        <div class="dx-stat-grid">
          ${Object.entries(acc).map(([ag, info]) => {
            const tot = Number(info.total || 0);
            const pctTxt = tot >= MIN_WINRATE_SAMPLE ? `${info.win_rate}%` : `Sample ${tot}/${MIN_WINRATE_SAMPLE}`;
            return `<div class="dx-stat"><span class="dx-k">${esc(ag.toUpperCase())}</span><strong>${pctTxt}</strong></div>`;
          }).join("") || `<p class="dx-muted-sm">No resolved agent outcomes yet.</p>`}
        </div>
      </section>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Signal History (${journal.length})</h2></div>
        ${journal.length ? `
          <div class="dx-table-scroll">
            <table class="dx-table">
              <thead><tr><th class="sticky-col">Stock</th><th>Strategy</th><th>Dir</th><th>Levels (E / SL / T1)</th><th class="num">R:R · Conf</th><th>Outcome</th></tr></thead>
              <tbody>
                ${journal.map((j) => `
                  <tr>
                    <td class="sticky-col"><strong>${esc(j.symbol)}</strong><div class="dx-muted-sm">${esc(j.created_ist || "")}</div></td>
                    <td>${esc(j.strategy)}</td>
                    <td><span class="dx-badge ${j.direction === "LONG" ? "pos" : "neg"}">${esc(j.direction)}</span></td>
                    <td>${fmtINR(j.entry)} / ${fmtINR(j.sl)} / ${fmtINR(j.t1)}</td>
                    <td class="num">1:${j.rr} · ${j.confidence}%</td>
                    <td>${esc(j.status)} (${j.realized_r}R)</td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>` : `<div class="dx-empty-wide"><h3>No signals logged in journal yet</h3><a href="#/signals" class="dx-btn-outline">View Live Signals</a></div>`}
      </section>
    `;
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 15: AGENTS (DYNAMIC COUNT) ═══════════════ */
export function mountAgents(mountEl, store) {
  let selAgent = "news_agent";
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
        <span class="dx-badge gold">${count} AGENTS ACTIVE</span>
      </div>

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
  });
  render();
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
          <span>iPhone Push (ntfy): <strong class="${ch.ntfy_configured ? "pos" : "neutral"}">${ch.ntfy_configured ? "Connected" : "Not configured on this host"}</strong></span>
          <span>Telegram: <strong class="${ch.telegram_configured ? "pos" : "neutral"}">${ch.telegram_configured ? `Connected (${ch.telegram_recipients || 1} chat${(ch.telegram_recipients || 1) > 1 ? "s" : ""})` : "Not configured on this host"}</strong></span>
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
            <span class="dx-k">Live Intraday 5-Minute Update (09:15–15:30 IST, Mon–Fri)</span>
            <strong class="${autoOn ? "pos" : "neg"}">${autoOn ? "Automatic every 5 min" : "Paused"}</strong>
          </div>
          <div>
            <span class="dx-k">Scheduled Pre-Market / 09:10 Top Picks / 15:35 Review</span>
            <strong class="pos">Automatic (08:30 · 09:10 · 15:35 IST)</strong>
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
                </select>
              </label>
              <label class="dx-field">
                <span>Test Message</span>
                <input type="text" id="al-msg" value="DHANVIX live alert check"/>
              </label>
              <button type="submit" class="dx-btn-outline">Send Diagnostic Test</button>
            </form>
            <p class="dx-muted-sm" style="margin:0;">
              Alerts are logged in SQLite and dispatched over HTTPS. On free cloud hosting that sleeps after idle periods, configure an uptime monitor on <code>/ping</code> every 5 minutes during market hours, set <code>NTFY_TOPIC</code>, <code>TELEGRAM_BOT_TOKEN</code>, and <code>TELEGRAM_CHAT_ID</code>, and send <code>/start</code> to your Telegram bot once.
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
    const dr = store.state?.daily_risk || {};
    const h = store.state?.adapters_health || {};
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
            <summary>System health &amp; market data feeds</summary>
            <div class="dx-kv-list" style="margin-top:8px;">
              <div><span class="dx-k">YFinance Market Feed</span><strong>${esc(h.yfinance?.status || "IDLE")}</strong></div>
              <div><span class="dx-k">RSS Financial Feeds</span><strong>${esc(h.rss?.status || "IDLE")}</strong></div>
              <div><span class="dx-k">NSE/BSE Scraper</span><strong>${esc(h.scraper?.status || "IDLE")}</strong></div>
              <div><span class="dx-k">Client Version</span><strong>${APP_VERSION}</strong></div>
            </div>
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
  mountEl.innerHTML = `
    <div class="dx-page-head">
      <div>
        <h1 class="dx-h1">About DHANVIX BY CMS &amp; Risk Disclosure</h1>
        <p class="dx-sub">Cash-equity intraday decision-support architecture, glossary, and compliance boundaries.</p>
      </div>
    </div>

    <div class="dx-2col">
      <section class="dx-card">
        <div class="dx-card-head"><h2>Regulatory &amp; Safety Principles</h2></div>
        <ul class="dx-bullets">
          <li><strong>Educational Decision-Support Only:</strong> DHANVIX BY CMS does not provide SEBI-registered investment advice or execute orders automatically.</li>
          <li><strong>NSE Cash Equities Only:</strong> Strictly equity cash setups (NO F&amp;O options or futures).</li>
          <li><strong>Capital Protection Guardrails:</strong> Default 1X cash position sizing, maximum 1% risk per trade, daily loss cap lock (-2.5%), 15:10 IST hard exit reminder, and backtest auto-disable if historical expectancy turns negative.</li>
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
