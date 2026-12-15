/**
 * web/js/views_paper.js
 * Lazy view renderers for:
 *   - #/live-opportunities : Multi-exchange (NSE & BSE) ranked opportunities & multi-agent explainability
 *   - #/paper-trading      : Database-backed Paper Trading KPIs, 10 analytical charts, Open Positions & History
 *   - RL Governance Widget : Experience pipeline, RL training jobs, Candidate Gate evaluation & Promote/Rollback
 */

import { esc, fmtINR, fmtCompactINR, fmtPct, humanizeTag, getExchangeBadge } from "/js/branding.js";
import { showToast, safeRenderWidget } from "/js/ui.js";

function chartColors() {
  const cs = getComputedStyle(document.documentElement);
  const v = (k, fb) => cs.getPropertyValue(k).trim() || fb;
  return {
    bg: v("--chart-bg", "#050406"),
    grid: v("--chart-grid", "rgba(48, 32, 20, 0.65)"),
    axis: v("--chart-axis", "#A69B8D"),
    gold: v("--chart-primary", "#E38B18"),
    champagne: v("--chart-secondary", "#FCE38E"),
    up: v("--chart-up", "#16A36A"),
    down: v("--chart-down", "#E05252"),
    neutral: v("--chart-neutral", "#A69B8D"),
    text: v("--text-primary", "#EFEDE6"),
  };
}

function initHiDpiCanvas(canvas) {
  if (!canvas) return null;
  const rect = canvas.getBoundingClientRect();
  const w = Math.max(240, Math.floor(rect.width || 320));
  const h = Math.max(150, Math.floor(rect.height || 180));
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
    canvas.width = w * dpr;
    canvas.height = h * dpr;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h, col: chartColors() };
}

function drawEmptyNotice(ctx, w, h, col, label = "No database records yet") {
  ctx.strokeStyle = col.grid;
  ctx.strokeRect(8, 8, w - 16, h - 16);
  ctx.fillStyle = col.axis;
  ctx.font = "500 11px 'Inter', sans-serif";
  ctx.textAlign = "center";
  ctx.fillText(label, w / 2, h / 2);
  ctx.textAlign = "left";
}

function drawLineChart(canvas, points, valKey, { colorKey = "gold", area = false, suffix = "", emptyText = "No equity points yet" } = {}) {
  const prep = initHiDpiCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h, col } = prep;
  if (!Array.isArray(points) || points.length === 0) {
    drawEmptyNotice(ctx, w, h, col, emptyText);
    return;
  }
  const vals = points.map((p) => Number(p?.[valKey] ?? 0));
  let minV = Math.min(...vals);
  let maxV = Math.max(...vals);
  if (minV === maxV) { minV -= 1; maxV += 1; }
  const padL = 52, padR = 12, padT = 14, padB = 22;
  const pw = Math.max(40, w - padL - padR);
  const ph = Math.max(40, h - padT - padB);

  ctx.strokeStyle = col.grid;
  ctx.lineWidth = 1;
  for (let i = 0; i <= 3; i++) {
    const y = padT + (ph / 3) * i;
    ctx.beginPath(); ctx.moveTo(padL, y); ctx.lineTo(padL + pw, y); ctx.stroke();
    const lv = maxV - ((maxV - minV) / 3) * i;
    ctx.fillStyle = col.axis;
    ctx.font = "500 10px 'JetBrains Mono', monospace";
    ctx.fillText(`${lv.toFixed(0)}${suffix}`, 4, y + 3);
  }

  const coords = vals.map((v, idx) => ({
    x: padL + (vals.length === 1 ? pw / 2 : (idx / (vals.length - 1)) * pw),
    y: padT + ((maxV - v) / (maxV - minV)) * ph,
  }));

  const strokeCol = col[colorKey] || col.gold;
  if (area && coords.length > 1) {
    ctx.beginPath();
    ctx.moveTo(coords[0].x, padT + ph);
    coords.forEach((c) => ctx.lineTo(c.x, c.y));
    ctx.lineTo(coords[coords.length - 1].x, padT + ph);
    ctx.closePath();
    ctx.fillStyle = colorKey === "down" ? "rgba(224,82,82,0.16)" : "rgba(227,139,24,0.16)";
    ctx.fill();
  }

  ctx.beginPath();
  coords.forEach((c, idx) => (idx === 0 ? ctx.moveTo(c.x, c.y) : ctx.lineTo(c.x, c.y)));
  ctx.strokeStyle = strokeCol;
  ctx.lineWidth = 2;
  ctx.stroke();

  coords.forEach((c) => {
    ctx.beginPath();
    ctx.arc(c.x, c.y, 2.5, 0, Math.PI * 2);
    ctx.fillStyle = col.champagne;
    ctx.fill();
  });
}

function drawBarChart(canvas, entries, { valueKey = "net_pnl_inr", emptyText = "No trades recorded yet", absGold = false } = {}) {
  const prep = initHiDpiCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h, col } = prep;
  if (!Array.isArray(entries) || entries.length === 0) {
    drawEmptyNotice(ctx, w, h, col, emptyText);
    return;
  }
  const items = entries.slice(0, 10);
  const vals = items.map((e) => Number(e?.[valueKey] ?? 0));
  const maxAbs = Math.max(1, ...vals.map((v) => Math.abs(v)));
  const hasNeg = vals.some((v) => v < 0);
  const padL = 46, padR = 10, padT = 14, padB = 28;
  const pw = Math.max(40, w - padL - padR);
  const ph = Math.max(40, h - padT - padB);
  const zeroY = hasNeg ? padT + ph * 0.55 : padT + ph;

  ctx.strokeStyle = col.grid;
  ctx.beginPath(); ctx.moveTo(padL, zeroY); ctx.lineTo(padL + pw, zeroY); ctx.stroke();

  const bw = Math.max(10, Math.min(36, (pw / items.length) * 0.65));
  const step = pw / items.length;
  items.forEach((it, i) => {
    const v = vals[i];
    const x = padL + step * i + (step - bw) / 2;
    const scale = hasNeg ? ph * 0.48 : ph * 0.9;
    const barH = Math.max(2, (Math.abs(v) / maxAbs) * scale);
    const y = v >= 0 ? zeroY - barH : zeroY;
    ctx.fillStyle = absGold ? col.gold : (v >= 0 ? col.up : col.down);
    ctx.fillRect(x, y, bw, barH);

    ctx.fillStyle = col.axis;
    ctx.font = "500 9.5px 'JetBrains Mono', monospace";
    const lbl = String(it.label || "").slice(0, 9);
    ctx.fillText(lbl, x, h - 8);
  });
}

/* ═══════════════ ROUTE: LIVE OPPORTUNITIES ═══════════════ */
export function mountLiveOpportunities(mountEl, store, router) {
  let filters = { exchange: "ALL", direction: "ALL", approvedOnly: false };
  let payload = null;
  let loading = false;
  let expandedIdx = -1;

  const loadData = async () => {
    loading = true;
    render();
    try {
      payload = await store.fetchOpportunities(40);
    } catch (err) {
      showToast(`Failed loading opportunities: ${err.message}`, "neg");
    } finally {
      loading = false;
      render();
    }
  };

  const render = () => safeRenderWidget(mountEl, () => {
    const data = payload || { opportunities: [], market_status: store.state?.market_status };
    const nseB = getExchangeBadge({ market_status: data.market_status }, "NSE");
    const bseB = getExchangeBadge({ market_status: data.market_status }, "BSE");
    const allOps = Array.isArray(data.opportunities) ? data.opportunities : [];
    const shown = allOps.filter((o) => {
      if (filters.exchange !== "ALL" && o.exchange !== filters.exchange) return false;
      if (filters.direction !== "ALL" && o.direction !== filters.direction) return false;
      if (filters.approvedOnly && !o.risk_approved) return false;
      return true;
    });

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Live Opportunities (NSE &amp; BSE)</h1>
          <p class="dx-sub">Ranked multi-agent intraday setups with RL advisory probability, risk approval status &amp; full agent explainability.</p>
        </div>
        <div class="dx-row-gap">
          <span class="dx-badge ${nseB.cls}">${esc(nseB.label)}</span>
          <span class="dx-badge ${bseB.cls}">${esc(bseB.label)}</span>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="opp-refresh" ${loading ? "disabled" : ""}>${loading ? "Refreshing..." : "Refresh"}</button>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="opp-run-cycle">Run Validation Cycle</button>
        </div>
      </div>

      <section class="dx-card">
        <div class="dx-kv-strip">
          <span>Ranked Setups: <strong>${allOps.length}</strong></span>
          <span>NSE: <strong>${data.nse_count ?? 0}</strong></span>
          <span>BSE: <strong>${data.bse_count ?? 0}</strong></span>
          <span>Mode: <strong class="gold">SIMULATED PAPER / DECISION SUPPORT ONLY</strong></span>
        </div>
        <div class="dx-row-gap" style="margin-top:10px;flex-wrap:wrap;">
          <select id="opp-ex-filter" class="dx-input" style="max-width:140px;">
            <option value="ALL" ${filters.exchange === "ALL" ? "selected" : ""}>All Exchanges</option>
            <option value="NSE" ${filters.exchange === "NSE" ? "selected" : ""}>NSE Only</option>
            <option value="BSE" ${filters.exchange === "BSE" ? "selected" : ""}>BSE Only</option>
          </select>
          <select id="opp-dir-filter" class="dx-input" style="max-width:140px;">
            <option value="ALL" ${filters.direction === "ALL" ? "selected" : ""}>All Directions</option>
            <option value="LONG" ${filters.direction === "LONG" ? "selected" : ""}>LONG Only</option>
            <option value="SHORT" ${filters.direction === "SHORT" ? "selected" : ""}>SHORT Only</option>
          </select>
          <label class="dx-row-gap" style="cursor:pointer;font-size:12px;">
            <input type="checkbox" id="opp-app-filter" ${filters.approvedOnly ? "checked" : ""} /> Risk-Approved Only
          </label>
        </div>
      </section>

      <section class="dx-card">
        ${shown.length ? `
          <div class="dx-table-scroll">
            <table class="dx-table">
              <thead>
                <tr>
                  <th class="sticky-col">Symbol</th>
                  <th>Dir</th>
                  <th>Strategy</th>
                  <th class="num">Entry / LTP</th>
                  <th class="num">SL</th>
                  <th class="num">T1 / T2</th>
                  <th class="num">R:R</th>
                  <th>Confidence / RL</th>
                  <th>Agents Support</th>
                  <th>Risk Status</th>
                </tr>
              </thead>
              <tbody>
                ${shown.map((o, idx) => {
                  const rl = o.rl_recommendation || {};
                  const confStr = o.confidence != null ? `${Number(o.confidence).toFixed(1)}%` : "Uncalibrated";
                  const expRow = expandedIdx === idx ? `
                    <tr>
                      <td colspan="10" style="background:rgba(227,139,24,0.05);padding:12px;">
                        <div class="dx-2col">
                          <div>
                            <div class="dx-label-sm">SUPPORTING AGENTS (${(o.supporting_agents || []).length})</div>
                            <div>${(o.supporting_agents || []).map((a) => `<span class="dx-badge pos" style="margin:2px;">${esc(a)}</span>`).join("") || "None"}</div>
                            <div class="dx-label-sm" style="margin-top:8px;">DISAGREEING AGENTS (${(o.disagreeing_agents || []).length})</div>
                            <div>${(o.disagreeing_agents || []).map((a) => `<span class="dx-badge neg" style="margin:2px;">${esc(a)}</span>`).join("") || "None"}</div>
                          </div>
                          <div>
                            <div class="dx-label-sm">RL &amp; RISK EXPLAINABILITY</div>
                            <p class="dx-muted-sm">RL Model: <strong>${esc(rl.model_version || "NONE")}</strong> · Action: <strong>${esc(rl.selected_action || "—")}</strong></p>
                            <p class="dx-muted-sm">${esc(rl.explanation || o.rejection_reason || "Deterministic risk rules satisfied.")}</p>
                            <button type="button" class="dx-btn-outline dx-btn-sm" data-opp-chart="${esc(o.symbol)}">Open ${esc(o.symbol)} Chart →</button>
                          </div>
                        </div>
                      </td>
                    </tr>` : "";
                  return `
                    <tr class="dx-click-row" data-opp-idx="${idx}">
                      <td class="sticky-col"><strong>${esc(o.exchange)}:${esc(o.symbol)}</strong><div class="dx-muted-sm">${esc(humanizeTag(o.market_regime))}</div></td>
                      <td><span class="dx-badge ${o.direction === "LONG" ? "pos" : "neg"}">${esc(o.direction)}</span></td>
                      <td>${esc(o.strategy)}</td>
                      <td class="num">${fmtINR(o.entry_price)}<div class="dx-muted-sm">LTP ${fmtINR(o.ltp)}</div></td>
                      <td class="num neg">${fmtINR(o.stop_loss)}</td>
                      <td class="num pos">${fmtINR(o.target_1)} / ${fmtINR(o.target_2)}</td>
                      <td class="num">1:${o.risk_reward || "—"}</td>
                      <td>${esc(confStr)}<div class="dx-muted-sm">RL: ${esc(rl.selected_action || "FALLBACK")}</div></td>
                      <td><span class="pos">${(o.supporting_agents || []).length}✓</span> / <span class="neg">${(o.disagreeing_agents || []).length}✗</span></td>
                      <td><span class="dx-badge ${o.risk_approved ? "pos" : "neg"}">${o.risk_approved ? "APPROVED" : "VETOED"}</span></td>
                    </tr>${expRow}`;
                }).join("")}
              </tbody>
            </table>
          </div>` : `
          <div class="dx-empty-wide">
            <h3>No active opportunities match the selected filter</h3>
            <p class="dx-muted-sm">Run a validation cycle or relax exchange/direction filters to inspect live multi-agent setups.</p>
          </div>`}
      </section>
    `;

    mountEl.querySelector("#opp-refresh")?.addEventListener("click", loadData);
    mountEl.querySelector("#opp-run-cycle")?.addEventListener("click", async () => {
      try {
        await store.runValidationCycle("5m");
        showToast("Validation cycle executed", "pos");
        loadData();
      } catch (e) {
        showToast(`Validation cycle failed: ${e.message}`, "neg");
      }
    });
    mountEl.querySelector("#opp-ex-filter")?.addEventListener("change", (e) => { filters.exchange = e.target.value; render(); });
    mountEl.querySelector("#opp-dir-filter")?.addEventListener("change", (e) => { filters.direction = e.target.value; render(); });
    mountEl.querySelector("#opp-app-filter")?.addEventListener("change", (e) => { filters.approvedOnly = e.target.checked; render(); });
    mountEl.querySelectorAll("[data-opp-idx]").forEach((row) => {
      row.addEventListener("click", () => {
        const i = Number(row.dataset.oppIdx);
        expandedIdx = expandedIdx === i ? -1 : i;
        render();
      });
    });
    mountEl.querySelectorAll("[data-opp-chart]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        ev.stopPropagation();
        await store.selectSymbol(btn.dataset.oppChart, "5m");
        router.navigate("pro-chart");
      });
    });
  });

  loadData();
  const unsub = store.subscribe(() => { if (!loading) render(); });
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE: PAPER TRADING DASHBOARD ═══════════════ */
export function mountPaperTrading(mountEl, store) {
  let filters = { exchange: "", strategy: "", symbol: "", outcome: "" };
  let perf = null;
  let loading = false;

  const loadPerf = async () => {
    loading = true;
    render();
    try {
      perf = await store.fetchPaperPerformance(filters);
    } catch (err) {
      showToast(`Paper trading load error: ${err.message}`, "neg");
    } finally {
      loading = false;
      render();
    }
  };

  const renderCharts = (p) => {
    const ch = p?.charts || {};
    drawLineChart(mountEl.querySelector("#dx-pp-ch-equity"), ch.equity_curve || [], "equity_inr", { colorKey: "gold", area: true, emptyText: "No paper equity curve points yet" });
    drawLineChart(mountEl.querySelector("#dx-pp-ch-dd"), ch.drawdown_curve || [], "dd_pct", { colorKey: "down", area: true, suffix: "%", emptyText: "No drawdown samples yet" });
    drawBarChart(mountEl.querySelector("#dx-pp-ch-daily"), (ch.daily_pnl || []).map((d) => ({ label: d.date.slice(5), net_pnl_inr: d.net_pnl_inr })), { emptyText: "No closed trade days yet" });
    drawBarChart(mountEl.querySelector("#dx-pp-ch-strategy"), Object.entries(ch.by_strategy || {}).map(([k, v]) => ({ label: k, net_pnl_inr: v.net_pnl_inr })), { emptyText: "No strategy trades yet" });
    drawBarChart(mountEl.querySelector("#dx-pp-ch-rl"), Object.entries(ch.by_rl_model || {}).map(([k, v]) => ({ label: k, net_pnl_inr: v.net_pnl_inr })), { emptyText: "No RL model trades yet" });
    drawBarChart(mountEl.querySelector("#dx-pp-ch-symbol"), Object.entries(ch.by_symbol || {}).map(([k, v]) => ({ label: k, net_pnl_inr: v.net_pnl_inr })), { emptyText: "No stock P&L yet" });
    drawBarChart(mountEl.querySelector("#dx-pp-ch-exits"), Object.entries(ch.exit_reasons || {}).map(([k, cnt]) => ({ label: k, cnt })), { valueKey: "cnt", absGold: true, emptyText: "No exit events yet" });
    drawBarChart(mountEl.querySelector("#dx-pp-ch-side"), Object.entries(ch.long_vs_short || {}).map(([k, v]) => ({ label: k, net_pnl_inr: v.net_pnl_inr })), { emptyText: "No LONG/SHORT outcomes yet" });
    drawBarChart(mountEl.querySelector("#dx-pp-ch-variant"), Object.entries(ch.by_exit_variant || {}).map(([k, v]) => ({ label: k.replace("VARIANT_", ""), net_pnl_inr: v.net_pnl_inr })), { emptyText: "No exit variant trades yet" });
    drawBarChart(mountEl.querySelector("#dx-pp-ch-hourly"), Object.entries(ch.hourly_performance || {}).map(([k, v]) => ({ label: k, net_pnl_inr: v.net_pnl_inr })), { emptyText: "No hourly samples yet" });
  };

  const render = () => safeRenderWidget(mountEl, () => {
    const p = perf || {};
    const acct = p.account || {};
    const kpis = p.kpis || {};
    const openPos = p.open_positions || [];
    const history = p.trade_history || [];
    const winRateStr = kpis.sample_sufficient && kpis.win_rate_pct != null
      ? `${kpis.win_rate_pct}%`
      : `${kpis.raw_win_rate_pct ?? 0}% (n=${kpis.trades ?? 0})`;

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Paper Trading Command Center</h1>
          <p class="dx-sub">Simulated internal execution ledger · ALLOW_LIVE_ORDERS=false · Zero real broker orders ever placed.</p>
        </div>
        <div class="dx-row-gap">
          <span class="dx-badge gold">SIMULATED ONLY</span>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="pp-refresh" ${loading ? "disabled" : ""}>${loading ? "Loading..." : "Refresh DB"}</button>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="pp-run-cycle">Run Paper Cycle</button>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="pp-reset">Reset Paper Account</button>
        </div>
      </div>

      <section class="dx-card">
        <div class="dx-stat-grid">
          <div class="dx-stat"><span class="dx-k">Account Equity</span><strong class="dx-v gold">${fmtINR(acct.equity_inr ?? 100000)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Net P&amp;L (Closed)</span><strong class="dx-v ${(kpis.net_pnl_inr ?? 0) >= 0 ? "pos" : "neg"}">${fmtINR(kpis.net_pnl_inr ?? 0, true)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Total Return %</span><strong class="dx-v ${(kpis.net_return_pct ?? 0) >= 0 ? "pos" : "neg"}">${fmtPct(kpis.net_return_pct ?? 0)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Free Cash</span><strong class="dx-v">${fmtINR(acct.cash_available_inr ?? 100000)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Unrealized P&amp;L</span><strong class="dx-v ${(acct.unrealized_pnl_inr ?? 0) >= 0 ? "pos" : "neg"}">${fmtINR(acct.unrealized_pnl_inr ?? 0, true)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Daily Realized P&amp;L</span><strong class="dx-v">${fmtINR(acct.daily_realized_pnl_inr ?? 0, true)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Profit Factor</span><strong class="dx-v">${kpis.profit_factor ?? 0}</strong></div>
          <div class="dx-stat"><span class="dx-k">Expectancy (R)</span><strong class="dx-v">${kpis.expectancy_r ?? 0}R</strong></div>
          <div class="dx-stat"><span class="dx-k">Win Rate</span><strong class="dx-v">${esc(winRateStr)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Max Drawdown %</span><strong class="dx-v neg">${kpis.max_drawdown_pct ?? 0}%</strong></div>
          <div class="dx-stat"><span class="dx-k">Closed / Open</span><strong class="dx-v">${kpis.trades ?? 0} / ${kpis.open_positions_count ?? 0}</strong></div>
          <div class="dx-stat"><span class="dx-k">Wins / Losses</span><strong class="dx-v">${kpis.winning_trades ?? 0}W / ${kpis.losing_trades ?? 0}L</strong></div>
          <div class="dx-stat"><span class="dx-k">Avg Win</span><strong class="dx-v pos">${fmtINR(kpis.avg_win_inr ?? 0, true)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Avg Loss</span><strong class="dx-v neg">${fmtINR(kpis.avg_loss_inr ?? 0, true)}</strong></div>
          <div class="dx-stat"><span class="dx-k">Charges &amp; Slippage</span><strong class="dx-v">${fmtCompactINR((kpis.charges_inr ?? 0) + (kpis.slippage_inr ?? 0))}</strong></div>
          <div class="dx-stat"><span class="dx-k">Risk Lock / Cooldown</span><strong class="dx-v ${(kpis.daily_loss_locked || kpis.cooldown_active) ? "neg" : "pos"}">${kpis.daily_loss_locked ? "LOSS LOCKED" : kpis.cooldown_active ? "COOLDOWN" : "NORMAL"}</strong></div>
        </div>
      </section>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Database Filters</h2><span class="dx-muted-sm">Filter history &amp; charts by exchange, strategy, symbol or outcome</span></div>
        <div class="dx-row-gap" style="flex-wrap:wrap;">
          <select id="pp-f-ex" class="dx-input" style="max-width:130px;">
            <option value="">All Exchanges</option>
            <option value="NSE" ${filters.exchange === "NSE" ? "selected" : ""}>NSE</option>
            <option value="BSE" ${filters.exchange === "BSE" ? "selected" : ""}>BSE</option>
          </select>
          <input id="pp-f-sym" class="dx-input" placeholder="Symbol (e.g. RELIANCE)" value="${esc(filters.symbol)}" style="max-width:170px;" />
          <input id="pp-f-strat" class="dx-input" placeholder="Strategy ID" value="${esc(filters.strategy)}" style="max-width:170px;" />
          <select id="pp-f-out" class="dx-input" style="max-width:140px;">
            <option value="">All Statuses</option>
            <option value="WIN" ${filters.outcome === "WIN" ? "selected" : ""}>Closed WIN</option>
            <option value="LOSS" ${filters.outcome === "LOSS" ? "selected" : ""}>Closed LOSS</option>
            <option value="OPEN" ${filters.outcome === "OPEN" ? "selected" : ""}>OPEN</option>
            <option value="PENDING" ${filters.outcome === "PENDING" ? "selected" : ""}>PENDING</option>
          </select>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="pp-f-apply">Apply Filters</button>
        </div>
      </section>

      <div class="dx-2col">
        <section class="dx-card"><div class="dx-card-head"><h2>1. Paper Equity Curve (INR)</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-equity"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>2. Portfolio Drawdown (%)</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-dd"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>3. Daily Realized P&amp;L</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-daily"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>4. Strategy Performance</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-strategy"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>5. RL Model Performance</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-rl"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>6. Stock P&amp;L Breakdown</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-symbol"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>7. Exit Reason Distribution</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-exits"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>8. Long vs Short Outcomes</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-side"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>9. Exit Variant Comparison</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-variant"></canvas></div></section>
        <section class="dx-card"><div class="dx-card-head"><h2>10. Hourly IST Performance</h2></div><div class="dx-canvas-box sm"><canvas id="dx-pp-ch-hourly"></canvas></div></section>
      </div>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Open &amp; Pending Paper Positions (${openPos.length})</h2></div>
        ${openPos.length ? `
          <div class="dx-table-scroll">
            <table class="dx-table">
              <thead><tr><th class="sticky-col">Symbol</th><th>Status</th><th>Dir</th><th>Strategy</th><th class="num">Trigger / Fill</th><th class="num">SL</th><th class="num">T1</th><th class="num">Qty</th><th class="num">Unrealized P&amp;L</th><th>Variant</th></tr></thead>
              <tbody>
                ${openPos.map((r) => `
                  <tr>
                    <td class="sticky-col"><strong>${esc(r.exchange)}:${esc(r.symbol)}</strong></td>
                    <td><span class="dx-badge gold">${esc(r.status)}</span></td>
                    <td><span class="dx-badge ${r.direction === "LONG" ? "pos" : "neg"}">${esc(r.direction)}</span></td>
                    <td>${esc(r.strategy_id)}</td>
                    <td class="num">${fmtINR(r.fill_entry_price || r.trigger_price)}</td>
                    <td class="num neg">${fmtINR(r.current_sl)}</td>
                    <td class="num pos">${fmtINR(r.target_1)}</td>
                    <td class="num">${r.qty_remaining}/${r.qty_initial}</td>
                    <td class="num ${(r.unrealized_pnl_inr || 0) >= 0 ? "pos" : "neg"}">${fmtINR(r.unrealized_pnl_inr || 0, true)}</td>
                    <td class="dx-muted-sm">${esc(r.exit_variant)}</td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>` : `<p class="dx-muted-sm">No open or pending paper positions right now.</p>`}
      </section>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Paper Trade History (${history.length})</h2></div>
        ${history.length ? `
          <div class="dx-table-scroll">
            <table class="dx-table">
              <thead><tr><th class="sticky-col">Symbol</th><th>Source</th><th>Strategy</th><th>Dir</th><th>Status</th><th class="num">Entry</th><th class="num">Net P&amp;L</th><th class="num">R</th><th>Exit Reason</th><th>Opened IST</th></tr></thead>
              <tbody>
                ${history.slice(0, 80).map((t) => `
                  <tr>
                    <td class="sticky-col"><strong>${esc(t.exchange)}:${esc(t.symbol)}</strong></td>
                    <td class="dx-muted-sm">${esc(t.source_agent || t.signal_source || "SHADOW")}</td>
                    <td>${esc(t.strategy_id)}</td>
                    <td><span class="dx-badge ${t.direction === "LONG" ? "pos" : "neg"}">${esc(t.direction)}</span></td>
                    <td><span class="dx-badge ${t.status === "CLOSED" ? ((t.net_pnl_inr || 0) > 0 ? "pos" : "neg") : "neutral"}">${esc(t.status)}</span></td>
                    <td class="num">${fmtINR(t.fill_entry_price || t.trigger_price)}</td>
                    <td class="num ${(t.net_pnl_inr || 0) >= 0 ? "pos" : "neg"}">${fmtINR(t.net_pnl_inr || 0, true)}</td>
                    <td class="num">${t.realized_r ?? 0}R</td>
                    <td class="dx-muted-sm">${esc(t.exit_reason || "—")}</td>
                    <td class="dx-muted-sm">${esc((t.opened_ist || "").slice(0, 19))}</td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>` : `<p class="dx-muted-sm">No paper trade history rows match the current filter.</p>`}
      </section>
    `;

    renderCharts(p);
    mountEl.querySelector("#pp-refresh")?.addEventListener("click", loadPerf);
    mountEl.querySelector("#pp-run-cycle")?.addEventListener("click", async () => {
      try {
        await store.runValidationCycle("5m");
        showToast("Paper cycle completed", "pos");
        loadPerf();
      } catch (e) {
        showToast(`Cycle error: ${e.message}`, "neg");
      }
    });
    mountEl.querySelector("#pp-reset")?.addEventListener("click", async () => {
      const capStr = window.prompt("Reset simulated paper account capital (INR):", String(acct.initial_capital_inr || 100000));
      if (!capStr) return;
      const cap = Number(capStr);
      if (!Number.isFinite(cap) || cap < 1000) {
        showToast("Enter valid capital >= 1000 INR", "neg");
        return;
      }
      try {
        await store.resetPaperAccount(cap, 1.0);
        showToast(`Paper account reset to ${fmtINR(cap)}`, "gold");
        loadPerf();
      } catch (e) {
        showToast(`Reset failed: ${e.message}`, "neg");
      }
    });
    mountEl.querySelector("#pp-f-apply")?.addEventListener("click", () => {
      filters.exchange = mountEl.querySelector("#pp-f-ex")?.value || "";
      filters.symbol = (mountEl.querySelector("#pp-f-sym")?.value || "").trim().toUpperCase();
      filters.strategy = (mountEl.querySelector("#pp-f-strat")?.value || "").trim().toUpperCase();
      filters.outcome = mountEl.querySelector("#pp-f-out")?.value || "";
      loadPerf();
    });
  });

  loadPerf();
  const unsub = store.subscribe(() => { if (!loading) render(); });
  return { unmount: () => unsub() };
}

/* ═══════════════ RL GOVERNANCE SECTION (USED IN AGENTS PANEL) ═══════════════ */
export function renderRlGovernanceCard(gov) {
  const g = gov || {};
  const active = g.active_model;
  const models = g.models || [];
  const jobs = g.training_jobs || [];
  const exp = g.experience_stats || {};
  const regimes = Object.entries(g.regime_performance || {});
  const detAlerts = g.deterioration_alerts || [];
  const comparisons = g.candidate_vs_approved || [];
  const cmpByVer = Object.fromEntries(comparisons.map((c) => [c.model_version, c.vs_approved || {}]));
  const hbs = g.worker_health || {};
  const dh = g.data_health || {};
  const dq = g.data_quality || {};
  const pt = g.promotion_thresholds || {};
  const invReasons = Object.entries(dq.invalid_reasons || {});
  const intel = g.what_dhanvix_learned_today || {};
  const intelCounts = intel.counts || {};
  const intelTiers = intel.knowledge_tiers || {};
  const topMistakes = intel.common_mistakes || [];
  const stratMatrix = ((g.strategy_regime_matrix || {}).strategy_regime_matrix) || [];
  const noTradeRecs = ((g.strategy_regime_matrix || {}).recommended_no_trade_conditions) || [];
  const intelVerdict = (intel.training_status || {}).model_verdict || "NO_VALIDATED_IMPROVEMENT";
  const intelUncertainties = intel.uncertainties || [];
  const intelTomorrow = intel.tomorrow_plan || [];

  return `
    <section class="dx-card" id="dx-rl-gov-card" style="margin-bottom:14px;">
      <div class="dx-card-head">
        <h2>RL Training &amp; Governance (Manual Approval Only)</h2>
        <div class="dx-row-gap">
          <button type="button" class="dx-btn-outline dx-btn-sm" id="rl-gov-refresh">Refresh Models</button>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="rl-gov-intel-refresh">Refresh AI Intelligence</button>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="rl-gov-train">Queue RL Training Job</button>
        </div>
      </div>
      <div class="dx-kv-strip">
        <span>Active Approved Model: <strong class="gold">${esc(active?.model_version || "NONE (Deterministic Fallback)")}</strong></span>
        <span>Finalized Experiences: <strong>${exp.total_finalized ?? 0}</strong> (Paper ${exp.paper_finalized ?? 0} · Shadow ${exp.shadow_finalized ?? 0})</span>
        <span>Last Successful Train: <strong>${esc(g.last_successful_training_ist || "None yet")}</strong></span>
        <span>Auto-Promotion: <strong class="pos">DISABLED (Explicit Human Approval)</strong></span>
      </div>
      <div class="dx-kv-strip" style="margin-top:6px;">
        <span>Worker Health: <strong>${esc((hbs.worker || {}).status || "UNKNOWN")}</strong> · Scheduler: <strong>${esc((hbs.scheduler || {}).status || "UNKNOWN")}</strong> · RL Worker: <strong>${esc((hbs.rl_worker || {}).status || "UNKNOWN")}</strong></span>
        <span>Data Health: <strong>${dh.scanner_symbols_count ?? 0} symbols</strong> (Updated ${esc(dh.scanner_updated_ist || "N/A")})</span>
      </div>
      <div class="dx-kv-strip" style="margin-top:6px;">
        <span><strong>Data Quality:</strong> Trainable <strong>${dq.trainable_count ?? 0}</strong> (Paper ${dq.paper_trainable ?? 0} · Shadow ${dq.shadow_trainable ?? 0}) · Invalid <strong>${dq.invalid_count ?? 0}</strong></span>
        <span>Min Train Threshold: <strong>${pt.min_trainable_experiences ?? 300}</strong> · Min OOS Trades: <strong>${pt.min_oos_trades ?? 100}</strong> (2x Costs, 95% CI &gt; 0)</span>
      </div>
      ${invReasons.length ? `<div class="dx-muted-sm" style="margin-top:4px;">Invalid Reasons: ${invReasons.map(([k, v]) => `${esc(k)} (${v})`).join(" · ")}</div>` : ""}
      ${detAlerts.length ? `
        <div class="dx-alert neg" style="margin-top:10px;padding:8px 10px;border:1px solid rgba(239,68,68,0.4);border-radius:6px;">
          <strong>Performance Deterioration Alerts (${detAlerts.length}):</strong>
          <ul class="dx-clean-list" style="margin-top:4px;">
            ${detAlerts.map((a) => `<li><strong>${esc(a.kind)}</strong>: ${esc(a.message)}</li>`).join("")}
          </ul>
        </div>` : ""}
      ${models.length ? `
        <div class="dx-table-scroll" style="margin-top:10px;">
          <table class="dx-table">
            <thead><tr><th>Model Version</th><th>Status</th><th>Gate</th><th class="num">Test WR</th><th class="num">Test PF</th><th class="num">Exp R</th><th class="num">Ret %</th><th class="num">vs Approved</th><th>Action</th></tr></thead>
            <tbody>
              ${models.slice(0, 8).map((m) => {
                const tm = m.test_metrics || {};
                const vs = cmpByVer[m.model_version] || {};
                const canPromote = Boolean(m.gate_passed) && m.status !== "APPROVED";
                const canRollback = Boolean(m.gate_passed) && m.status !== "APPROVED" && active;
                const vsTxt = vs.approved_version ? `${vs.expectancy_r_delta >= 0 ? "+" : ""}${vs.expectancy_r_delta}R / ${vs.net_return_delta_pct >= 0 ? "+" : ""}${vs.net_return_delta_pct}%` : "—";
                return `
                  <tr>
                    <td><strong>${esc(m.model_version)}</strong></td>
                    <td><span class="dx-badge ${m.status === "APPROVED" ? "pos" : m.status === "CANDIDATE" ? "gold" : "neg"}">${esc(m.status)}</span></td>
                    <td>${m.gate_passed ? "PASSED" : "FAILED"}</td>
                    <td class="num">${tm.win_rate_pct ?? "—"}%</td>
                    <td class="num">${tm.profit_factor ?? "—"}</td>
                    <td class="num">${tm.expectancy_r ?? "—"}R</td>
                    <td class="num">${tm.net_return_pct ?? "—"}%</td>
                    <td class="num">${esc(vsTxt)}</td>
                    <td>
                      ${canPromote ? `<button type="button" class="dx-btn-gold dx-btn-sm" data-rl-promote="${esc(m.model_version)}">Promote</button>` : ""}
                      ${canRollback && m.status === "ARCHIVED" ? `<button type="button" class="dx-btn-outline dx-btn-sm" data-rl-rollback="${esc(m.model_version)}">Rollback</button>` : ""}
                      ${!canPromote && m.status === "APPROVED" ? `<span class="dx-muted-sm">Active</span>` : ""}
                    </td>
                  </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>` : `<p class="dx-muted-sm" style="margin-top:8px;">No RL candidate models trained yet. Queue a training job once finalized PAPER/SHADOW experiences accumulate.</p>`}
      ${regimes.length ? `
        <div class="dx-label-sm" style="margin-top:10px;">PERFORMANCE BY MARKET REGIME</div>
        <div class="dx-table-scroll" style="margin-top:4px;">
          <table class="dx-table">
            <thead><tr><th>Regime</th><th class="num">Trades</th><th class="num">Raw WR</th><th class="num">PF</th><th class="num">Exp R</th><th class="num">Net P&amp;L</th></tr></thead>
            <tbody>
              ${regimes.map(([rk, rv]) => `<tr><td><strong>${esc(rk)}</strong></td><td class="num">${rv.trades ?? 0}</td><td class="num">${rv.raw_win_rate_pct ?? "—"}%</td><td class="num">${rv.profit_factor ?? "—"}</td><td class="num">${rv.expectancy_r ?? "—"}R</td><td class="num ${Number(rv.net_pnl_inr) >= 0 ? "pos" : "neg"}">₹${Number(rv.net_pnl_inr || 0).toFixed(2)}</td></tr>`).join("")}
            </tbody>
          </table>
        </div>` : ""}
      ${jobs.length ? `
        <div class="dx-label-sm" style="margin-top:10px;">RECENT RL TRAINING JOBS (${jobs.length})</div>
        <ul class="dx-clean-list">
          ${jobs.slice(0, 5).map((j) => `<li><span class="dx-muted-sm">${esc(j.started_ist)}</span> · <strong>${esc(j.status)}</strong> (${esc(j.trigger_mode)}) · exp=${j.experience_count} · ${esc(j.model_version || j.error || "done")}</li>`).join("")}
        </ul>` : ""}

      <div style="margin-top:14px;padding-top:12px;border-top:1px solid rgba(255,255,255,0.08);">
        <div class="dx-card-head" style="margin-bottom:8px;">
          <div>
            <div class="dx-label-sm">WHAT DID DHANVIX LEARN TODAY? (${esc(intel.date || "IST")})</div>
            <p class="dx-muted-sm" style="margin:2px 0 0;">Observed vs Discovered vs Validated vs Rejected knowledge — strictly never promotes unvalidated observations.</p>
          </div>
          <span class="dx-badge ${intelVerdict === "IMPROVED_CANDIDATE_AWAITING_APPROVAL" ? "pos" : "gold"}">${esc(intelVerdict)}</span>
        </div>
        <div class="dx-kpi-grid" style="margin-bottom:10px;">
          <div class="dx-kpi"><span>Total Experiences</span><strong>${intelCounts.total_experiences ?? exp.total_finalized ?? 0}</strong></div>
          <div class="dx-kpi"><span>Finalized</span><strong>${intelCounts.finalized_experiences ?? exp.total_finalized ?? 0}</strong></div>
          <div class="dx-kpi"><span>Awaiting Outcomes</span><strong>${intelCounts.awaiting_outcomes ?? exp.awaiting_outcomes ?? 0}</strong></div>
          <div class="dx-kpi"><span>Learned Today</span><strong>+${intelCounts.today_newly_learned ?? exp.today_newly_learned ?? 0}</strong></div>
          <div class="dx-kpi"><span>Mistakes Analyzed</span><strong>${intelCounts.total_mistakes_analyzed ?? 0}</strong></div>
        </div>
        <div class="dx-kv-strip" style="flex-direction:column;align-items:flex-start;gap:4px;">
          ${["OBSERVED", "DISCOVERED", "VALIDATED", "REJECTED", "IMPLEMENTED"].map((tier) => {
            const arr = intelTiers[tier] || [];
            return `<div><strong>${tier}:</strong> <span class="dx-muted-sm">${arr.length ? esc(arr.slice(0, 3).join(" | ")) : "None recorded yet"}</span></div>`;
          }).join("")}
        </div>
        ${topMistakes.length ? `
          <div class="dx-label-sm" style="margin-top:10px;">MOST COMMON TRADING MISTAKES (${topMistakes.length})</div>
          <div class="dx-table-scroll" style="margin-top:4px;">
            <table class="dx-table">
              <thead><tr><th>Category</th><th class="num">Count</th><th>Attribution</th><th class="num">Mean R</th></tr></thead>
              <tbody>
                ${topMistakes.slice(0, 6).map((m) => `<tr><td><strong>${esc(m.mistake_category)}</strong></td><td class="num">${m.count ?? 0}</td><td>${esc(m.attribution || "—")}</td><td class="num ${(Number(m.avg_r_multiple) >= 0) ? "pos" : "neg"}">${m.avg_r_multiple ?? 0}R</td></tr>`).join("")}
              </tbody>
            </table>
          </div>` : ""}
        ${stratMatrix.length ? `
          <div class="dx-label-sm" style="margin-top:10px;">STRATEGY × REGIME WIN RATE &amp; EXPECTANCY</div>
          <div class="dx-table-scroll" style="margin-top:4px;">
            <table class="dx-table">
              <thead><tr><th>Strategy</th><th>Regime</th><th class="num">N</th><th class="num">WR</th><th class="num">PF</th><th class="num">Exp R</th></tr></thead>
              <tbody>
                ${stratMatrix.slice(0, 10).map((r) => `<tr><td><strong>${esc(r.strategy_id)}</strong></td><td>${esc(r.market_regime)}</td><td class="num">${r.sample_size ?? 0}</td><td class="num">${r.win_rate_pct ?? 0}%</td><td class="num">${r.profit_factor ?? 0}</td><td class="num ${(Number(r.expectancy_r) >= 0) ? "pos" : "neg"}">${r.expectancy_r ?? 0}R</td></tr>`).join("")}
              </tbody>
            </table>
          </div>` : ""}
        ${noTradeRecs.length ? `
          <div class="dx-label-sm" style="margin-top:10px;">FLAGGED ADVERSE NO_TRADE HYPOTHESES (${noTradeRecs.length})</div>
          <ul class="dx-clean-list">
            ${noTradeRecs.slice(0, 4).map((nt) => `<li><strong>${esc(nt.strategy_id)}</strong> × ${esc(nt.market_regime)} (n=${nt.sample_size}, ${esc(nt.status)}): ${esc(nt.reason)}</li>`).join("")}
          </ul>` : ""}
        ${intelUncertainties.length ? `
          <div class="dx-label-sm" style="margin-top:10px;">WHAT REMAINS UNCERTAIN</div>
          <ul class="dx-clean-list">${intelUncertainties.slice(0, 4).map((u) => `<li>${esc(u)}</li>`).join("")}</ul>` : ""}
        ${intelTomorrow.length ? `
          <div class="dx-label-sm" style="margin-top:10px;">TOMORROW'S INVESTIGATION PLAN</div>
          <ul class="dx-clean-list">${intelTomorrow.slice(0, 4).map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
      </div>
    </section>
  `;
}

export function bindRlGovernanceEvents(mountEl, store, onUpdated) {
  mountEl.querySelector("#rl-gov-refresh")?.addEventListener("click", onUpdated);
  mountEl.querySelector("#rl-gov-intel-refresh")?.addEventListener("click", async () => {
    try {
      const res = await store._apiJson("/api/ai-learnings/refresh", { method: "POST" });
      showToast(`AI Intelligence refreshed (${res.learnings_updated ?? 0} learnings, ${res.mistakes_analyzed ?? 0} mistakes analyzed)`, "pos");
      onUpdated();
    } catch (e) {
      showToast(`Intelligence refresh error: ${e.message}`, "neg");
    }
  });
  mountEl.querySelector("#rl-gov-train")?.addEventListener("click", async () => {
    try {
      const res = await store.triggerRlTraining({ force: true });
      showToast(res.queued ? `RL training job queued (${res.job_id})` : "Training request processed", "gold");
      onUpdated();
    } catch (e) {
      showToast(`RL train error: ${e.message}`, "neg");
    }
  });
  mountEl.querySelectorAll("[data-rl-promote]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const ver = btn.dataset.rlPromote;
      if (!window.confirm(`Approve and promote RL model ${ver} for advisory live shadow evaluation?`)) return;
      try {
        await store.promoteRlModel(ver);
        showToast(`Promoted ${ver}`, "pos");
        onUpdated();
      } catch (e) {
        showToast(`Promote error: ${e.message}`, "neg");
      }
    });
  });
  mountEl.querySelectorAll("[data-rl-rollback]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const ver = btn.dataset.rlRollback;
      if (!window.confirm(`Roll back active RL model to ${ver}?`)) return;
      try {
        await store.rollbackRlModel(ver);
        showToast(`Rolled back to ${ver}`, "gold");
        onUpdated();
      } catch (e) {
        showToast(`Rollback error: ${e.message}`, "neg");
      }
    });
  });
}
