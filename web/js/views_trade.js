/**
 * web/js/views_trade.js
 * Lazy view renderers for TRADE section:
 *   #/home (default), #/signals, #/pro-chart, #/smc-chart, #/technical, #/cockpit-3d
 */

import {
  esc, fmtINR, fmtCompactINR, fmtPct, infoTip, buildPlainEnglishWhy, humanizeTag, cleanEngineSummary,
  getExchangeBadge, getMarketFreshnessSummary, fmtLevel,
} from "/js/branding.js";
import { openSetupDetailSheet, syncSetupDetailSheetLive, showToast, safeRenderWidget, getRiskSizingProfile, computeSafeSetupQty } from "/js/ui.js";

function skelCards(n = 3) {
  return Array.from({ length: n }, () => `
    <div class="dx-card dx-skel-card" aria-busy="true">
      <div class="dx-skel dx-skel-sm"></div>
      <div class="dx-skel dx-skel-lg"></div>
      <div class="dx-skel dx-skel-md"></div>
      <div class="dx-skel dx-skel-md"></div>
    </div>`).join("");
}

function formatSessionGuard(state) {
  const ms = state?.market_status;
  const fresh = getMarketFreshnessSummary(state);
  if (!ms || !ms.calendar_verified || ms.status === "UNKNOWN") {
    return {
      kLabel: "Calendar Check",
      vText: "Status Unavailable",
      cls: "neg",
      metaText: ms?.error || "Verify exchange calendar before trading",
    };
  }
  const sess = ms.session || {};
  const win = sess.window_status || "";
  if (ms.is_open) {
    const exitLbl = sess.force_exit_time || "15:10";
    const closeLbl = sess.regular_close || "15:30";
    const sec = Number(sess.seconds_to_force_exit);
    if (win === "FORCE_EXIT_1510" || (!Number.isNaN(sec) && sec <= 0)) {
      return {
        kLabel: "Exit Guard",
        vText: `Exit Window (${exitLbl} IST)`,
        cls: "neg",
        metaText: `Square off before ${closeLbl} IST close`,
      };
    }
    let vText = `Exit ${exitLbl} IST`;
    if (!Number.isNaN(sec) && sec > 0) {
      const totalMin = Math.ceil(sec / 60);
      const h = Math.floor(totalMin / 60);
      const m = totalMin % 60;
      vText = h > 0 ? `${h}h ${m}m to ${exitLbl} IST` : `${m}m to ${exitLbl} IST`;
    }
    return {
      kLabel: "Exit Guard",
      vText,
      cls: "gold",
      metaText: `${sess.name || "Live Session"} · Closes ${closeLbl} IST`,
    };
  }
  return {
    kLabel: ms.status === "PRE_OPEN" ? "Opening Bell" : "Next Session",
    vText: ms.next_open?.label || "Awaiting Schedule",
    cls: ms.status === "PRE_OPEN" || ms.status === "HOLIDAY" ? "gold" : "",
    metaText: fresh.shortText,
  };
}

function stockQuickBar(state) {
  const picks = (state?.trending_picks || []).slice(0, 6);
  const active = state?.active_symbol || "RELIANCE";
  const syms = picks.length ? picks.map((p) => p.symbol) : ["RELIANCE", "TCS", "HDFCBANK", "SUZLON", "IDEA"];
  if (!syms.includes(active)) syms.unshift(active);
  return `
    <div class="dx-stock-strip" role="group" aria-label="Switch analyzed stock">
      ${syms.map((s) => `<button type="button" class="dx-pill ${s === active ? "active" : ""}" data-switch-sym="${esc(s)}">${esc(s)}</button>`).join("")}
      <form class="dx-inline-search" id="dx-quick-sym-form">
        <input type="text" id="dx-quick-sym-in" placeholder="Any NSE symbol (e.g. HAL)" maxlength="18" aria-label="Search NSE stock symbol"/>
        <button type="submit" class="dx-btn-outline dx-btn-sm">Load</button>
      </form>
    </div>`;
}

function bindStockQuickBar(root, store, onDone) {
  root.querySelectorAll("[data-switch-sym]").forEach((b) => {
    b.addEventListener("click", async () => {
      const sym = b.dataset.switchSym;
      showToast(`Loading ${sym}...`, "gold");
      await store.analyzeSymbol(sym);
      if (onDone) onDone();
    });
  });
  const form = root.querySelector("#dx-quick-sym-form");
  form?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const sym = (root.querySelector("#dx-quick-sym-in")?.value || "").trim().toUpperCase();
    if (!sym) return;
    showToast(`Fetching live NSE data for ${sym}...`, "gold");
    const res = await store.lookupStock(sym);
    if (!res.ok) showToast(res.error || `Symbol ${sym} unavailable`, "neg");
    else if (onDone) onDone();
  });
}

/* ═══════════════ ROUTE 1: HOME / TOP PICKS ═══════════════ */
function filterHomeTopPicks(st) {
  const rejectedSet = new Set(
    (Array.isArray(st?.rejected_top_symbols) ? st.rejected_top_symbols : []).map((s) => String(s || "").toUpperCase())
  );
  let picks = (st?.trending_picks || [])
    .filter((p) => Number(p.ltp || p.entry || 0) >= 90 && !rejectedSet.has(String(p.symbol || "").toUpperCase()))
    .slice(0, 3);
  // Profit-days fallback: planner watchlist fills Top 3 when trending is empty.
  if (!picks.length && st?.watchlist?.items?.length) {
    picks = st.watchlist.items.filter((w) => Number(w.entry_zone_high || 0) >= 90).slice(0, 3).map((w) => ({
      symbol: w.symbol, sector: w.sector, ltp: w.entry_zone_high,
      direction: w.bias, candidate_direction: w.bias,
      entry: w.entry_zone_high, sl: w.stop_loss,
      t1: w.target_1, t2: w.target_2, rr: w.risk_reward,
      confidence: w.confidence, setup: w.gap_status || "PLANNER",
    }));
  }
  return picks;
}

export function mountHome(mountEl, store, router) {
  let renderedSyms = [];
  let currentPicks = [];

  const render = () => safeRenderWidget(mountEl, () => {
    const st = store.state;
    const loading = store.loading && !st;
    const rb = st?.risk_banner || {};
    const { cap, maxRiskPct } = getRiskSizingProfile(st);
    const lev = store.getActiveLeverage();
    const isPro = store.prefs.mode === "pro";
    const ms = st?.market_status || {};
    const nseBadge = getExchangeBadge(st, "NSE");
    const bseBadge = getExchangeBadge(st, "BSE");
    const fresh = getMarketFreshnessSummary(st, store.cachedAtIst);
    const guardInfo = formatSessionGuard(st);
    const scannerCount = (st?.scanner?.stocks || []).length;
    const scannerMode = st?.scanner?.scan_stats?.scan_mode || "LOADING";
    const scannerLoading = scannerCount === 0 && scannerMode === "LOADING";
    const reasonTxt = ms.holiday_name || ms.special_session_name || ms.session?.name || ms.day || "";
    const mktMeta = !nseBadge.verified || nseBadge.status === "UNKNOWN"
      ? `${ms.error || "Holiday calendar unverified"} · ${ms.timezone || "Asia/Kolkata"}`
      : ms.date
        ? `${ms.day || ""}, ${ms.date} · ${reasonTxt} (IST)`
        : `${ms.timezone || "Asia/Kolkata"}`;

    const rejectedSyms = Array.isArray(st?.rejected_top_symbols) ? st.rejected_top_symbols : [];
    const picks = filterHomeTopPicks(st);
    currentPicks = picks;
    renderedSyms = picks.map((p) => String(p.symbol || "").toUpperCase());
    const liveMarketActive = !store.isMarketClosed();

    const cues = st?.watchlist?.global_cues || {};
    const nifty = cues.NIFTY_50 || {};
    const vix = cues.INDIA_VIX || {};
    const newsTop = (st?.news || []).slice(0, 3);

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Today's Top Picks</h1>
          <p class="dx-sub">Non-penny NSE setups (&ge; ₹90). Entry/SL/Target are frozen when a pick is generated — they do not chase the live price.</p>
        </div>
        <div class="dx-head-meta">
          <button type="button" class="dx-btn-gold dx-btn-sm" id="home-send-tg-pick">Send Best Pick to Telegram</button>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="home-send-wa-top3">Send Top 3 to WhatsApp</button>
          ${rejectedSyms.length > 0 ? `<button type="button" class="dx-btn-ghost dx-btn-sm" id="home-restore-rejected" title="Restore skipped Top 3 stocks">Restore Rejected (${rejectedSyms.length})</button>` : ""}
          <span class="dx-muted-sm" id="home-fresh-lbl">${esc(fresh.shortText)}</span>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="home-refresh-btn">↻ Refresh</button>
        </div>
      </div>

      <!-- Compact Hero Status Strip (Strict 4 Metrics Only) -->
      <section class="dx-status-strip" aria-label="Session status summary">
        <div class="dx-ss-item">
          <span class="dx-k">Market Status</span>
          <div class="dx-badge-row">
            <span class="dx-badge ${nseBadge.cls}">${esc(nseBadge.label)}</span>
            <span class="dx-badge ${bseBadge.cls}">${esc(bseBadge.label)}</span>
          </div>
          <span class="dx-ss-meta">${esc(mktMeta)}</span>
        </div>
        <div class="dx-ss-item">
          <span class="dx-k">Signals Today</span>
          <strong class="dx-v">${rb.trades_today ?? 0} / ${rb.max_trades_per_day ?? 3}</strong>
          <span class="dx-ss-meta">${rb.daily_locked ? "Daily cap locked" : "Read-only risk guard"}</span>
        </div>
        <div class="dx-ss-item">
          <span class="dx-k">Daily P&amp;L vs Cap</span>
          <strong class="dx-v ${(rb.daily_realized_pnl_inr ?? 0) >= 0 ? "pos" : "neg"}">${fmtCompactINR(rb.daily_realized_pnl_inr ?? 0)} <span class="dx-muted-sm">/ ${fmtCompactINR(rb.daily_loss_cap_inr ?? -2500)}</span></strong>
          <span class="dx-ss-meta">${maxRiskPct}% max risk per trade</span>
        </div>
        <div class="dx-ss-item">
          <span class="dx-k">${esc(guardInfo.kLabel)}</span>
          <strong class="dx-v ${guardInfo.cls}">${esc(guardInfo.vText)}</strong>
          <span class="dx-ss-meta">${esc(guardInfo.metaText)}</span>
        </div>
      </section>

      <!-- Top 3 Setup Cards (Gen-Z Bento) -->
      <section class="dx-top3-grid" aria-label="Top 3 Setups">
        ${loading ? skelCards(3) : picks.length ? picks.map((p, i) => {
          const dir = String(p.direction || "WAIT").toUpperCase();
          const entry = p.entry ? Number(p.entry) : null;
          const sl = p.sl ? Number(p.sl) : null;
          const t1 = p.t1 ? Number(p.t1) : null;
          const biasDir = String(p.candidate_direction || (t1 > 0 && entry > 0 && t1 < entry ? "SHORT" : "LONG")).toUpperCase();
          const dirCls = (dir === "SHORT" || dir === "SELL" || (dir === "WAIT" && biasDir === "SHORT")) ? "neg" : "pos";
          const dirLabel = dir === "WAIT" ? `Wait · ${biasDir === "SHORT" ? "Short" : "Long"}` : humanizeTag(dir);
          const conf = p.confidence ? Math.max(0, Math.min(100, Math.round(Number(p.confidence)))) : null;
          const safeQty = computeSafeSetupQty(st, entry, sl);
          const why = buildPlainEnglishWhy(p);
          return `
            <article class="dx-card dx-setup-card" data-pick-idx="${i}" data-sym="${esc(p.symbol)}" tabindex="0" role="button" aria-label="Inspect ${esc(p.symbol)} setup details">
              <div class="dx-sc-head">
                <div class="dx-sc-id">
                  <div class="dx-sc-title-row">
                    <span class="dx-rank-chip">#${i + 1}</span>
                    <strong class="dx-sc-sym">${esc(p.symbol)}</strong>
                  </div>
                  <div class="dx-sc-ltp" data-live-field="ltp">${fmtINR(p.ltp)} ${liveMarketActive ? '<span class="dx-live-pill">LIVE</span>' : ""}</div>
                </div>
                <span class="dx-badge ${dirCls}">${esc(dirLabel)}</span>
              </div>
              <div class="dx-sc-nums">
                <div><span class="dx-k">Entry (frozen)</span><strong data-live-field="entry">${fmtLevel(entry)}</strong></div>
                <div><span class="dx-k">Stop Loss</span><strong class="neg" data-live-field="sl">${fmtLevel(sl)}</strong></div>
                <div><span class="dx-k">Target 1</span><strong class="pos" data-live-field="t1">${fmtLevel(t1)}</strong></div>
              </div>
              <div class="dx-conviction">
                <div class="dx-conv-top">
                  <span><strong>${conf !== null ? `${conf}% Confidence` : `Momentum score ${p.momentum_score ?? "—"} (uncalibrated)`}</strong> ${infoTip("R:R")}</span>
                  <span>R:R <strong>${p.rr ? `1:${p.rr}` : "—"}</strong>${entry && sl ? ` · 1X <strong class="gold" data-live-field="qty">${safeQty} sh</strong>` : " · watch only"}</span>
                </div>
                ${conf !== null ? `<div class="dx-conv-track" role="progressbar" aria-valuenow="${conf}" aria-valuemin="0" aria-valuemax="100" aria-label="Confidence ${conf} percent"><span class="dx-conv-fill" style="width:${conf}%"></span></div>` : ""}
              </div>
              ${isPro && p.ml_prob ? `<div class="dx-muted-sm">AI Model: ${esc(humanizeTag(p.ml_direction || "NEUTRAL"))} ${p.ml_prob}%${p.ml_regime ? ` · ${esc(humanizeTag(p.ml_regime))}` : ""}</div>` : ""}
              <p class="dx-sc-why">${esc(why)}</p>
              ${dir === "WAIT" && p.wait_reason ? `<p class="dx-muted-sm">Why WAIT: ${esc(p.wait_reason)}</p>` : ""}
              <div class="dx-sc-actions">
                <button type="button" class="dx-btn-gold dx-btn-sm" data-val-idx="${i}">Check Setup</button>
                <button type="button" class="dx-btn-outline dx-btn-sm" data-chart-idx="${i}">Open Chart</button>
                <button type="button" class="dx-btn-reject dx-btn-sm" data-reject-idx="${i}" data-reject-sym="${esc(p.symbol)}" title="Reject ${esc(p.symbol)} and show next stock">✕ Reject</button>
              </div>
            </article>`;
        }).join("") : `
          <div class="dx-card dx-empty-wide">
            <h3>${scannerLoading ? "Loading NSE stocks..." : scannerCount === 0 ? "Market data unavailable" : rejectedSyms.length > 0 ? "All matching Top Picks rejected for today" : "No validated setups right now"}</h3>
            <p class="dx-muted-sm">${scannerLoading
              ? "DHANVIX is fetching the NSE/BSE cash-equity universe. Stock cards will appear automatically when the first scan completes."
              : scannerCount === 0
                ? esc(st?.scanner?.error || "The market-data provider has not returned usable prices yet. Check System Health or retry the scan.")
                : rejectedSyms.length > 0
                  ? `You skipped ${rejectedSyms.length} setup${rejectedSyms.length === 1 ? "" : "s"} for today's session. Restore rejected stocks to bring candidates back into Top 3.`
                  : "The scanner loaded " + scannerCount + " stocks, but none currently passed the high-conviction setup filter. Open the scanner to inspect the full ranked list."}</p>
            <div class="dx-row-gap">
              ${rejectedSyms.length > 0 ? `<button type="button" class="dx-btn-gold" id="empty-restore-rejected">Restore Rejected Stocks (${rejectedSyms.length})</button>` : ""}
              <button type="button" class="${rejectedSyms.length > 0 ? "dx-btn-outline" : "dx-btn-gold"}" id="empty-go-scanner">Open All-NSE Scanner</button>
              <button type="button" class="dx-btn-outline" id="empty-run-plan">Run Planner</button>
            </div>
          </div>`}
      </section>

      <!-- Market Pulse (3-Tile Sub-Bento) + Latest Catalysts (1fr : 1.618fr) -->
      <div class="dx-home-bottom">
        <section class="dx-card">
          <div class="dx-card-head">
            <h2>Market Pulse</h2>
            <a href="#/heatmap" class="dx-link">Heatmap →</a>
          </div>
          ${nifty.value ? `
            <div class="dx-pulse-grid">
              <div class="dx-pulse-tile">
                <span class="dx-k">Nifty 50</span>
                <strong>${Number(nifty.value).toLocaleString("en-IN")}</strong>
                <span class="${nifty.pct >= 0 ? "pos" : "neg"}" style="font-size:12px;">${fmtPct(nifty.pct)}</span>
              </div>
              <div class="dx-pulse-tile">
                <span class="dx-k">India VIX</span>
                <strong>${vix.value ?? "—"}</strong>
                <span class="dx-muted-sm">Volatility</span>
              </div>
              <div class="dx-pulse-tile">
                <span class="dx-k">Universe</span>
                <strong>${(st?.scanner?.stocks || []).length}</strong>
                <span class="dx-muted-sm">NSE stocks</span>
              </div>
            </div>` : `<p class="dx-pulse-line">Loading Nifty 50 &amp; global macro cues...</p>`}
          <div class="dx-row-gap">
            <a href="#/pro-chart" class="dx-btn-outline dx-btn-sm">Pro Chart →</a>
            <a href="#/risk-desk" class="dx-btn-ghost dx-btn-sm">Risk Desk (${lev}X · ${fmtCompactINR(cap)})</a>
          </div>
        </section>

        <section class="dx-card">
          <div class="dx-card-head">
            <h2>Latest Catalysts</h2>
            <a href="#/news" class="dx-link">All news →</a>
          </div>
          ${newsTop.length ? `
            <ul class="dx-news-preview">
              ${newsTop.map((n) => `
                <li>
                  <span class="dx-np-title">${esc(n.title)}</span>
                  <span class="dx-badge ${n.sentiment === "BULLISH" ? "pos" : n.sentiment === "BEARISH" ? "neg" : "neutral"}">${esc(humanizeTag(n.sentiment || "NEUTRAL"))}</span>
                </li>`).join("")}
            </ul>` : `<p class="dx-muted-sm">No recent headlines fetched yet. Visit News Agent to sync RSS &amp; NSE filings.</p>`}
        </section>
      </div>
    `;

    mountEl.querySelector("#home-send-wa-top3")?.addEventListener("click", async (event) => {
      const btn = event.currentTarget;
      btn.disabled = true;
      btn.textContent = "Sending...";
      try {
        const res = await store._apiJson("/api/assistant/send-top3-whatsapp", { method: "POST" });
        const syms = (res?.picks || []).map((x) => x.symbol).filter(Boolean).join(", ");
        if (res?.ok && res?.delivered) {
          showToast(`Sent Top 3 Stocks to WhatsApp: ${syms || "TOP3"}`, "pos");
        } else {
          showToast(`WhatsApp Top 3: ${res?.error || "Configure Meta WhatsApp credentials first"}`, "neg");
        }
      } catch (err) {
        showToast(`WhatsApp error: ${err.message}`, "neg");
      } finally {
        btn.disabled = false;
        btn.textContent = "Send Top 3 to WhatsApp";
      }
    });

    mountEl.querySelector("#home-send-tg-pick")?.addEventListener("click", async (event) => {
      const btn = event.currentTarget;
      btn.disabled = true;
      btn.textContent = "Analyzing...";
      try {
        const res = await store._apiJson("/api/assistant/send-best-pick-telegram", { method: "POST" });
        const p = res?.pick || {};
        showToast(`Sent 09:15 pick to Telegram: ${p.direction || "BUY"} ${p.symbol || ""}`, "pos");
      } catch (err) {
        showToast(`Telegram pick error: ${err.message}`, "neg");
      } finally {
        btn.disabled = false;
        btn.textContent = "Send Best Pick to Telegram";
      }
    });

    mountEl.querySelector("#home-refresh-btn")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      if (button?.disabled) return;
      if (button) {
        button.disabled = true;
        button.textContent = "↻ Scanning...";
      }
      showToast("Scanning NSE/BSE stocks and rebuilding today's picks...", "gold");
      try {
        const result = await store.refreshScanner();
        const count = Array.isArray(result?.stocks) ? result.stocks.length : 0;
        if (count > 0) {
          showToast(String(count) + " stocks loaded · picks refreshed", "gold");
        } else if (result?.scanning) {
          showToast("The market scan is already running. Stocks will appear as soon as it completes.", "gold");
        } else {
          showToast(result?.error || "No usable market data returned. Check Settings → System Health.", "neg");
        }
      } catch (err) {
        showToast("Market scan failed: " + (err?.message || "network error"), "neg");
        await store.fetchState();
      } finally {
        if (button) {
          button.disabled = false;
          button.textContent = "↻ Refresh";
        }
      }
    });
    mountEl.querySelector("#empty-go-scanner")?.addEventListener("click", () => router.navigate("scanner"));
    mountEl.querySelector("#empty-run-plan")?.addEventListener("click", async () => {
      await store.runPlanner();
      showToast("Planner updated", "gold");
    });

    const handleRestoreRejected = async (btn) => {
      if (btn) {
        btn.disabled = true;
        btn.textContent = "Restoring...";
      }
      try {
        await store.resetRejectedTopPicks();
        showToast("Restored rejected Top 3 stocks", "pos");
      } catch (err) {
        showToast(`Restore failed: ${err?.message || "error"}`, "neg");
        if (btn) btn.disabled = false;
      }
    };
    mountEl.querySelector("#home-restore-rejected")?.addEventListener("click", (e) => handleRestoreRejected(e.currentTarget));
    mountEl.querySelector("#empty-restore-rejected")?.addEventListener("click", (e) => handleRestoreRejected(e.currentTarget));

    mountEl.querySelectorAll("[data-pick-idx]").forEach((card) => {
      const i = Number(card.dataset.pickIdx);
      card.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        const pick = currentPicks[i];
        if (pick) openSetupDetailSheet(pick, store, router);
      });
      card.addEventListener("keydown", (e) => {
        if ((e.key === "Enter" || e.key === " ") && !e.target.closest("button")) {
          e.preventDefault();
          const pick = currentPicks[i];
          if (pick) openSetupDetailSheet(pick, store, router);
        }
      });
    });

    mountEl.querySelectorAll("[data-val-idx]").forEach((b) => {
      b.addEventListener("click", () => {
        const pick = currentPicks[Number(b.dataset.valIdx)];
        if (pick) openSetupDetailSheet(pick, store, router);
      });
    });
    mountEl.querySelectorAll("[data-chart-idx]").forEach((b) => {
      b.addEventListener("click", async () => {
        const p = currentPicks[Number(b.dataset.chartIdx)];
        if (!p) return;
        router.navigate("pro-chart");
        store.analyzeSymbol(p.symbol).catch(() => {});
      });
    });
    mountEl.querySelectorAll("[data-reject-idx]").forEach((b) => {
      b.addEventListener("click", async (e) => {
        e.stopPropagation();
        const idx = Number(b.dataset.rejectIdx);
        const p = currentPicks[idx];
        const sym = p?.symbol || b.dataset.rejectSym;
        if (!sym || b.disabled) return;
        b.disabled = true;
        b.textContent = "Skipping...";
        try {
          const res = await store.rejectTopPick(sym, p?.exchange || "NSE");
          const nextPicks = filterHomeTopPicks(res?.state || store.state);
          const nextReplacement = nextPicks.find((np) => !renderedSyms.includes(String(np.symbol || "").toUpperCase()));
          showToast(
            nextReplacement
              ? `Rejected ${sym} · Loaded ${nextReplacement.symbol}`
              : `Rejected ${sym}`,
            "gold"
          );
        } catch (err) {
          showToast(`Reject failed: ${err?.message || "error"}`, "neg");
          b.disabled = false;
          b.textContent = "✕ Reject";
        }
      });
    });
  });

  render();
  const unsub = store.subscribe(render);

  let liveBusy = false;
  const applyLiveTick = async () => {
    if (liveBusy || !mountEl.isConnected || document.visibilityState !== "visible") return;
    if (!store.state) return;
    liveBusy = true;
    try {
      const res = await store.fetchLiveTrending();
      if (!res || !mountEl.isConnected) return;
      const nextPicks = filterHomeTopPicks(store.state);
      const nextSyms = nextPicks.map((p) => String(p.symbol || "").toUpperCase());
      if (nextSyms.join("|") !== renderedSyms.join("|")) {
        render();
        return;
      }
      nextPicks.forEach((p, idx) => {
        const prev = currentPicks[idx] || {};
        // Levels come from the backend pick (WAIT picks included, as on
        // the profit days). Never fall back entry->live price or levels->0:
        // that was the ₹0.00 flip-flop bug, and fmtLevel shows — if absent.
        const prevEntry = Number(prev.entry) > 0 ? Number(prev.entry) : null;
        const entry = Number(p.entry) > 0 ? Number(p.entry) : null;
        const sl = Number(p.sl) > 0 ? Number(p.sl) : null;
        const t1 = Number(p.t1) > 0 ? Number(p.t1) : null;
        const safeQty = computeSafeSetupQty(store.state, entry, sl);
        currentPicks[idx] = p;

        const card = Array.from(mountEl.querySelectorAll(".dx-setup-card")).find((el) => el.dataset.sym === String(p.symbol || ""));
        if (card) {
          const ltpEl = card.querySelector('[data-live-field="ltp"]');
          const enEl = card.querySelector('[data-live-field="entry"]');
          const slEl = card.querySelector('[data-live-field="sl"]');
          const t1El = card.querySelector('[data-live-field="t1"]');
          const qtyEl = card.querySelector('[data-live-field="qty"]');
          if (ltpEl) ltpEl.textContent = fmtINR(p.ltp);
          if (enEl) enEl.textContent = fmtLevel(entry);
          if (slEl) slEl.textContent = fmtLevel(sl);
          if (t1El) t1El.textContent = fmtLevel(t1);
          if (qtyEl) qtyEl.textContent = `${safeQty} sh`;
          if (prevEntry && entry && Math.abs(entry - prevEntry) >= 0.01) {
            const tickCls = entry > prevEntry ? "dx-tick-up" : "dx-tick-down";
            [ltpEl, enEl].forEach((el) => {
              if (!el) return;
              el.classList.remove("dx-tick-up", "dx-tick-down");
              void el.offsetWidth;
              el.classList.add(tickCls);
            });
          }
        }
        syncSetupDetailSheetLive(p, store);
      });
      const freshEl = mountEl.querySelector("#home-fresh-lbl");
      if (freshEl && res.live_updated_ist) {
        freshEl.textContent = getMarketFreshnessSummary(store.state, store.cachedAtIst).shortText;
      }
    } finally {
      liveBusy = false;
    }
  };

  const initialTickTimer = setTimeout(() => applyLiveTick(), 500);
  const liveInterval = setInterval(() => {
    if (!store.isMarketClosed()) applyLiveTick();
  }, 5000);

  return {
    unmount: () => {
      clearTimeout(initialTickTimer);
      clearInterval(liveInterval);
      unsub();
    },
  };
}

/* ═══════════════ ROUTE 2: SIGNALS (CONFLUENCE + TICKET) ═══════════════ */
export function mountSignals(mountEl, store, router) {
  let chartsMod = null;
  const render = async () => safeRenderWidget(mountEl, async () => {
    if (!chartsMod) chartsMod = await import("/charts.js");
    const st = store.state;
    const a = st?.analysis || {};
    const d = a.decision || {};
    const ind = a.indicators || {};
    const sym = a.symbol || st?.active_symbol || "RELIANCE";
    const { maxRiskPct } = getRiskSizingProfile(st);
    const isPro = store.prefs.mode === "pro";
    const tradeDec = d.trade_decision || (d.signal_active ? d.direction : "NO_TRADE");
    const isShort = tradeDec === "SHORT";
    const verdictLbl = d.signal_active
      ? `${tradeDec}${isShort ? " (Intraday)" : ""}`
      : `NO TRADE (${d.agreeing_factors ?? 0}/6)`;
    const verdictCls = d.signal_active ? (tradeDec === "LONG" ? "pos" : "neg") : "gold";
    const confLbl = d.calibrated_probability != null
      ? `${Number(d.calibrated_probability).toFixed(1)}% (Calibrated)`
      : (d.agreeing_factors != null ? `${a.confidence ?? 0}% (Factor score)` : "—");
    const dataTsLbl = d.data_timestamp || a.data_quality?.source_timestamp || "—";
    const sigTsLbl = d.signal_timestamp || a.updated_ist || "—";

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Live Signals &amp; Agreement ${infoTip("Confluence")}</h1>
          <p class="dx-sub">Manual decision-support ticket for ${esc(d.exchange || a.exchange || "NSE")}:${esc(sym)} (${esc(a.timeframe || "5m")}) · ${esc(d.strategy || "—")} v${esc(d.strategy_version || "1.0.0")}.</p>
        </div>
        <button type="button" class="dx-btn-outline dx-btn-sm" id="sig-to-chart">Open Pro Chart →</button>
      </div>
      ${stockQuickBar(st)}

      <div class="dx-2col">
        <section class="dx-card">
          <div class="dx-card-head">
            <h2>Signal Verdict · ${esc(sym)}</h2>
            <span class="dx-badge ${verdictCls}">${esc(verdictLbl)}</span>
          </div>
          ${d.short_constraint_note ? `<div class="dx-warn-box" style="margin-bottom:10px;">${esc(d.short_constraint_note)}</div>` : ""}
          <div class="dx-stat-grid">
            <div class="dx-stat"><span class="dx-k">Entry Point</span><strong class="dx-v">${d.signal_active && d.entry ? fmtINR(d.entry) : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">Stop Loss</span><strong class="dx-v neg">${d.signal_active && d.sl ? fmtINR(d.sl) : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">Target 1 / 2</span><strong class="dx-v pos">${d.signal_active && d.t1 ? `${fmtINR(d.t1)} / ${fmtINR(d.t2 || d.t1)}` : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">Safe Qty (${maxRiskPct}% Risk)</span><strong class="dx-v gold">${d.signal_active && d.qty_shares ? `${d.qty_shares} sh` : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">R:R Ratio ${infoTip("R:R")}</span><strong class="dx-v">${d.signal_active && d.rr ? `1:${d.rr}` : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">Confidence / Prob</span><strong class="dx-v">${esc(confLbl)}</strong></div>
          </div>
          <div class="dx-kv-strip" style="margin-top:10px;">
            <span>Regime <strong>${esc(humanizeTag(d.market_regime || "UNVERIFIED"))}</strong></span>
            ${(() => {
              const rls = a?.rl_shadow || d?.rl_shadow || null;
              if (!rls) return "";
              const counts = rls.candidate_counts || {};
              const candTotal = Number(counts.long_eligible || 0) + Number(counts.short_eligible || 0);
              const actLbl = rls.rl_action_label || rls.selected_action || "NO_TRADE";
              const stratLbl = rls.selected_strategy_id ? ` · ${rls.selected_strategy_id}` : "";
              return `<span>RL Selector <strong>${esc(humanizeTag(actLbl))}${esc(stratLbl)} (${candTotal} eligible)</strong></span>`;
            })()}
            <span>Data TS <strong>${esc(dataTsLbl)}</strong></span>
            <span>Signal TS <strong>${esc(sigTsLbl)}</strong></span>
          </div>
          <div class="dx-why-box">
            <div class="dx-label-sm">Rationale &amp; Invalidation</div>
            <ul class="dx-bullets">
              ${(a.reasons || ["Select or search an active NSE/BSE stock to evaluate strategy setup."]).map((r) => `<li>${esc(cleanEngineSummary(r))}</li>`).join("")}
              ${Array.isArray(d.invalidation_conditions) && d.invalidation_conditions.length ? `<li><strong>Invalidation:</strong> ${esc(d.invalidation_conditions.join(" · "))}</li>` : ""}
            </ul>
          </div>
          <div class="dx-row-gap">
            <button type="button" class="dx-btn-gold" id="sig-btn-validate" ${d.entry ? "" : "disabled"}>Validate setup</button>
            <button type="button" class="dx-btn-outline" id="sig-btn-chart">Open Pro Chart</button>
          </div>
        </section>

        ${isPro ? `
        <section class="dx-card">
          <div class="dx-card-head">
            <h2>6-Factor Agreement Matrix</h2>
            <span class="dx-muted-sm">Costs: ${d.brokerage_taxes_inr != null ? `${fmtINR(d.brokerage_taxes_inr)} (${d.cost_pct_of_profit}%)` : "—"}</span>
          </div>
          <div class="dx-canvas-box sm"><canvas id="dx-sig-conf-canvas"></canvas></div>
          <div class="dx-kv-strip">
            <span>LTP <strong>${ind.ltp ? fmtINR(ind.ltp) : "—"}</strong></span>
            <span>VWAP <strong>${ind.vwap ? fmtINR(ind.vwap) : "—"}</strong></span>
            <span>RSI(14) <strong>${ind.rsi ?? "—"}</strong></span>
            <span>MA20/200 Cross <strong>${esc(humanizeTag(a.ma20_200?.cross_status || "NONE"))}</strong></span>
            <span>Phase <strong>${esc(a.market_phase?.expected_change || "—")}</strong></span>
          </div>
        </section>` : `
        <section class="dx-card">
          <div class="dx-card-head"><h2>Beginner Clarity Summary</h2></div>
          <p class="dx-ob-copy">Beginner mode displays essential Entry, Stop-Loss, Targets, and safe ${maxRiskPct}% share quantity without noisy technical tables. Switch to <strong>Pro Mode</strong> in the drawer footer anytime to inspect the full 6-factor matrix.</p>
          <div class="dx-stat-grid">
            <div class="dx-stat"><span class="dx-k">Market Phase</span><strong class="dx-v">${esc(a.market_phase?.current_phase || "Monitoring")}</strong></div>
            <div class="dx-stat"><span class="dx-k">Phase Timing (IST)</span><strong class="dx-v gold">${esc(a.market_phase?.expected_time_ist || "Live")}</strong></div>
          </div>
        </section>`}
      </div>
    `;

    bindStockQuickBar(mountEl, store);
    mountEl.querySelector("#sig-to-chart")?.addEventListener("click", () => router.navigate("pro-chart"));
    mountEl.querySelector("#sig-btn-validate")?.addEventListener("click", () => openSetupDetailSheet({ ...d, symbol: sym, ltp: ind.ltp }, store, router));
    mountEl.querySelector("#sig-btn-chart")?.addEventListener("click", () => router.navigate("pro-chart"));

    if (isPro) {
      chartsMod.drawConfluenceBars(mountEl.querySelector("#dx-sig-conf-canvas"), d.factor_votes || {});
    }
  });

  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 3: PRO CHART (ZOOM/PAN/EXPAND + BOTTOM SHEET ON MOBILE) ═══════════════ */
export function mountProChart(mountEl, store) {
  let chartsMod = null;
  let viewport = { count: 72, offsetRight: 0 };
  let hoverIdx = -1;
  let layout = { start: 0, count: 0, plotL: 14, plotW: 100 };
  let dockOpen = window.innerWidth >= 900;
  let expanded = false;
  let ro = null;

  const indicators = [
    { key: "ma200", label: "SMA 20 / 50 / 200", color: "#E38B18", on: true },
    { key: "ema50", label: "EMA 50", color: "#F7BD41", on: true },
    { key: "fib", label: "Fibonacci 0.618", color: "#FCE38E", on: true },
    { key: "vwap", label: "VWAP & EMA 9/21", color: "#A55B11", on: true },
    { key: "rsiVol", label: "RSI(14) + Volume", color: "#E38B18", on: true },
    { key: "macd", label: "MACD (12,26,9)", color: "#FCE38E", on: true },
    { key: "smc", label: "SMC Zones (OB/FVG)", color: "#16A36A", on: true },
    { key: "patterns", label: "Candlestick Patterns", color: "#16A36A", on: true },
    { key: "pivots", label: "ORB / PDH / PDL", color: "#E05252", on: true },
    { key: "bbst", label: "BB + Supertrend", color: "#A69B8D", on: false },
    { key: "vp", label: "Volume Profile", color: "#E38B18", on: true },
  ];

  let predChartsMod = null;
  const fcState = {
    on: false,
    horizon: 8,
    intervals: true,
    scenarios: true,
    smc: true,
    activeScenario: "ALL",
    selectedKey: null,
    hoverKey: null,
    data: null,
    loading: false,
    explain: "",
  };

  const ensureForecast = async (forceGen = false) => {
    const a = store.state?.analysis;
    const sym = a?.symbol || store.state?.active_symbol || "RELIANCE";
    const tf = a?.timeframe || "15m";
    if (fcState.loading) return;
    fcState.loading = true;
    try {
      if (!predChartsMod) predChartsMod = await import("/js/charts_predictive.js");
      const res = forceGen
        ? await store.generatePrediction({ symbol: sym, exchange: a?.exchange || "NSE", timeframe: tf, horizon: fcState.horizon })
        : await store.getPrediction(sym, tf, true, a?.exchange || "NSE");
      fcState.data = res?.forecast || null;
      if (!fcState.data && res?.error) showToast(res.error, "neg");
    } catch (err) {
      showToast(`Forecast overlay error: ${err.message}`, "neg");
    } finally {
      fcState.loading = false;
      drawCanvas();
    }
  };

  const drawCanvas = () => {
    if (!chartsMod || !store.state?.analysis) return;
    const enabled = {};
    indicators.forEach((it) => { enabled[it.key] = it.on; });
    const canvas = mountEl.querySelector("#dx-pro-canvas");
    if (fcState.on && predChartsMod && fcState.data?.candles?.length && fcState.data?.symbol === store.state.analysis.symbol) {
      layout = predChartsMod.drawProForecastOverlayCanvas(
        canvas,
        store.state.analysis,
        fcState.data,
        {
          intervals: fcState.intervals,
          scenarios: fcState.scenarios,
          smc: fcState.smc,
          activeScenario: fcState.activeScenario,
          selectedKey: fcState.selectedKey,
        },
        viewport,
        fcState.hoverKey
      );
      return;
    }
    layout = chartsMod.drawProInteractiveChart(
      canvas,
      store.state.analysis,
      enabled,
      viewport,
      hoverIdx
    );
  };

  const renderDockList = () => {
    const list = mountEl.querySelector("#dx-ind-list");
    if (!list) return;
    const a = store.state?.analysis || {};
    const ind = a.indicators || {};
    const ma = a.ma20_200 || ind.ma20_200 || {};
    const fib = a.fibonacci || ind.fibonacci || {};
    const vals = {
      ma200: ma.available ? `${ma.ma20}/${ind.sma50 || "—"}/${ma.ma200} (${ma.posture_valid ? "Valid" : "Steep"})` : `SMA20 ₹${ind.ma20 || "—"}${ind.sma50 ? ` · SMA50 ₹${ind.sma50}` : ""}`,
      ema50: ind.ema50 ? `₹${ind.ema50}` : "—",
      fib: fib.levels ? `GP ₹${fib.golden_pocket?.[0]}–${fib.golden_pocket?.[1]}` : "Auto Swing",
      vwap: ind.vwap ? `₹${ind.vwap}` : "—",
      rsiVol: ind.rsi ? `RSI ${ind.rsi}` : "—",
      macd: ind.macd != null ? `${ind.macd} / ${ind.macd_signal ?? "—"}` : "—",
      smc: `${(a.smc_zones || []).length} Zones`,
      patterns: `${(a.patterns || []).length} Found`,
      pivots: ind.orb_high ? `${ind.orb_low}–${ind.orb_high}` : "—",
      bbst: ind.supertrend ? `₹${ind.supertrend}` : "—",
      vp: ind.volume_profile?.poc ? `POC ₹${ind.volume_profile.poc}` : "—",
    };

    list.innerHTML = indicators.map((it, idx) => `
      <div class="dx-ind-row ${it.on ? "" : "off"}">
        <button type="button" class="dx-ind-btn" data-ind-key="${esc(it.key)}">
          <span class="dx-dot" style="background:${it.color}"></span>
          <span class="dx-ind-name">${esc(it.label)} <small>${it.on ? "ON" : "OFF"} · ${esc(vals[it.key] || "")}</small></span>
        </button>
        <div class="dx-ind-arrows">
          <button type="button" class="dx-mini-sq" data-mv="-1" data-idx="${idx}" aria-label="Move up">▲</button>
          <button type="button" class="dx-mini-sq" data-mv="1" data-idx="${idx}" aria-label="Move down">▼</button>
        </div>
      </div>`).join("");

    list.querySelectorAll("[data-ind-key]").forEach((b) => {
      b.onclick = () => {
        const item = indicators.find((x) => x.key === b.dataset.indKey);
        if (item) { item.on = !item.on; renderDockList(); drawCanvas(); }
      };
    });
    list.querySelectorAll("[data-mv]").forEach((b) => {
      b.onclick = () => {
        const i = Number(b.dataset.idx);
        const j = i + Number(b.dataset.mv);
        if (j < 0 || j >= indicators.length) return;
        [indicators[i], indicators[j]] = [indicators[j], indicators[i]];
        renderDockList();
      };
    });
  };

  const renderShell = async () => {
    if (!chartsMod) chartsMod = await import("/charts.js");
    const st = store.state;
    const a = st?.analysis || {};
    const ind = a.indicators || {};
    const tf = String(a.timeframe || "5m").toLowerCase();
    const sym = a.symbol || st?.active_symbol || "RELIANCE";
    const ex = a.exchange || "NSE";
    const symKey = ex === "BSE" ? `BSE:${sym}` : sym;

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">${esc(sym)} (${esc(ex)}) · Interactive Pro Chart</h1>
          <p class="dx-sub">${ind.ltp ? fmtINR(ind.ltp) : "—"} · Scroll or pinch to zoom · Drag to pan</p>
        </div>
      </div>
      ${stockQuickBar(st)}

      <section class="dx-card dx-pro-wrap ${expanded ? "is-expanded" : ""}" id="dx-pro-card">
        <div class="dx-pro-toolbar">
          <div class="dx-seg-pills">
            <button type="button" class="dx-pill ${tf === "5m" ? "active" : ""}" data-ptf="5m">5M</button>
            <button type="button" class="dx-pill ${tf === "15m" ? "active" : ""}" data-ptf="15m">15M</button>
            <button type="button" class="dx-pill ${tf === "1d" ? "active" : ""}" data-ptf="1d">1D</button>
          </div>
          <div class="dx-seg-pills">
            <button type="button" class="dx-btn-outline dx-btn-sm" id="pro-pan-l" aria-label="Pan left">◀</button>
            <button type="button" class="dx-btn-outline dx-btn-sm" id="pro-pan-r" aria-label="Pan right">▶</button>
            <button type="button" class="dx-btn-outline dx-btn-sm" id="pro-zin">Zoom +</button>
            <button type="button" class="dx-btn-outline dx-btn-sm" id="pro-zout">Zoom -</button>
            <button type="button" class="dx-btn-outline dx-btn-sm" id="pro-fit">Fit</button>
          </div>
          <div class="dx-seg-pills">
            <button type="button" class="dx-btn-outline dx-btn-sm ${fcState.on ? "active" : ""}" id="pro-fc-btn">${fcState.on ? "Hide Forecast" : "Show Forecast"}</button>
            <button type="button" class="dx-btn-outline dx-btn-sm" id="pro-dock-btn">Indicators ${infoTip("Fib 0.618")}</button>
            <button type="button" class="dx-btn-gold dx-btn-sm" id="pro-exp-btn">${expanded ? "✕ Exit Full" : "⊡ Expand"}</button>
          </div>
        </div>

        <div class="dx-kv-strip ${fcState.on ? "" : "hidden"}" id="pro-fc-bar" style="margin-bottom:8px;flex-wrap:wrap;gap:8px;align-items:center;">
          <label class="dx-muted-sm">Horizon:
            <select id="pro-fc-hor" class="dx-input" style="width:82px;display:inline-block;">
              ${[4, 8, 12].map((h) => `<option value="${h}" ${fcState.horizon === h ? "selected" : ""}>${h} bars</option>`).join("")}
            </select>
          </label>
          <label class="dx-muted-sm">Scenario:
            <select id="pro-fc-sc" class="dx-input" style="width:102px;display:inline-block;">
              ${["ALL", "BULLISH", "BASE", "BEARISH"].map((s) => `<option value="${s}" ${fcState.activeScenario === s ? "selected" : ""}>${s}</option>`).join("")}
            </select>
          </label>
          <label class="dx-check-row"><input type="checkbox" id="pro-fc-int" ${fcState.intervals ? "checked" : ""}/><span>Intervals</span></label>
          <label class="dx-check-row"><input type="checkbox" id="pro-fc-smc" ${fcState.smc ? "checked" : ""}/><span>Predicted SMC</span></label>
          <button type="button" class="dx-btn-outline dx-btn-xs" id="pro-fc-gen">${fcState.loading ? "..." : "Refresh Forecast"}</button>
          <a href="#/predictive-analytics" class="dx-btn-outline dx-btn-xs">Evidence &amp; Replay</a>
        </div>

        <div class="dx-pro-stage" id="dx-pro-stage">
          <canvas id="dx-pro-canvas"></canvas>
          <div class="dx-ohlc-bar" id="dx-ohlc-bar">LTP ${ind.ltp ? fmtINR(ind.ltp) : "—"} · VWAP ${ind.vwap ? fmtINR(ind.vwap) : "—"} · RSI ${ind.rsi ?? "—"}</div>

          <!-- Moveable dock on desktop / Bottom sheet on mobile -->
          <aside class="dx-ind-dock ${dockOpen ? "" : "hidden"}" id="dx-ind-dock" aria-label="Chart indicators">
            <div class="dx-dock-head" id="dx-dock-grip">
              <span>⋮⋮ Indicators &amp; Overlays</span>
              <button type="button" class="dx-mini-sq" id="dx-dock-close" aria-label="Close indicator panel">✕</button>
            </div>
            <div class="dx-ind-list" id="dx-ind-list"></div>
          </aside>
        </div>

        <div class="dx-kv-strip">
          <span>MA 20/200 ${infoTip("MA 20/200")}: <strong>${esc(a.ma20_200?.available ? `${a.ma20_200.ma20}/${a.ma20_200.ma200} (${humanizeTag(a.ma20_200.cross_status)})` : "Needs >=200 bars (try 1D)")}</strong></span>
          <span>Fibonacci: <strong>${esc(a.fibonacci?.levels ? `${a.fibonacci.nearest_level} ${fmtINR(a.fibonacci.nearest_price)}` : "—")}</strong></span>
          <span>Phase Shift: <strong>${esc(a.market_phase?.expected_change ? `${a.market_phase.expected_change} · ${a.market_phase.expected_time_ist}` : "—")}</strong></span>
        </div>
        <div id="pro-fc-explain" class="dx-why-box ${fcState.on ? "" : "hidden"}" style="margin-top:8px;">
          ${fcState.explain ? esc(fcState.explain) : "Forecast overlay active: translucent candles show projected steps; click any projected candle, scenario label, or [HYP] SMC zone on the chart to inspect supporting evidence."}
        </div>
      </section>
    `;

    bindStockQuickBar(mountEl, store);

    mountEl.querySelectorAll("[data-ptf]").forEach((b) => {
      b.onclick = async () => {
        viewport.offsetRight = 0;
        await store.analyzeSymbol(symKey, b.dataset.ptf);
      };
    });
    const zoom = (d) => {
      const tot = (store.state?.analysis?.candles || []).length || 120;
      viewport.count = Math.max(16, Math.min(tot, viewport.count + d));
      viewport.offsetRight = Math.max(0, Math.min(Math.max(0, tot - viewport.count), viewport.offsetRight));
      drawCanvas();
    };
    const pan = (bars) => {
      const tot = (store.state?.analysis?.candles || []).length || 120;
      viewport.offsetRight = Math.max(0, Math.min(Math.max(0, tot - viewport.count), viewport.offsetRight + bars));
      drawCanvas();
    };
    mountEl.querySelector("#pro-zin").onclick = () => zoom(-14);
    mountEl.querySelector("#pro-zout").onclick = () => zoom(14);
    mountEl.querySelector("#pro-pan-l").onclick = () => pan(12);
    mountEl.querySelector("#pro-pan-r").onclick = () => pan(-12);
    mountEl.querySelector("#pro-fit").onclick = () => { viewport = { count: 72, offsetRight: 0 }; drawCanvas(); };
    mountEl.querySelector("#pro-exp-btn").onclick = () => { expanded = !expanded; renderShell(); };
    mountEl.querySelector("#pro-fc-btn").onclick = async () => {
      fcState.on = !fcState.on;
      renderShell();
      if (fcState.on) await ensureForecast(false);
    };
    mountEl.querySelector("#pro-fc-hor")?.addEventListener("change", async (e) => {
      fcState.horizon = Number(e.target.value);
      if (fcState.on) await ensureForecast(true);
    });
    mountEl.querySelector("#pro-fc-sc")?.addEventListener("change", (e) => { fcState.activeScenario = e.target.value; drawCanvas(); });
    mountEl.querySelector("#pro-fc-int")?.addEventListener("change", (e) => { fcState.intervals = e.target.checked; drawCanvas(); });
    mountEl.querySelector("#pro-fc-smc")?.addEventListener("change", (e) => { fcState.smc = e.target.checked; drawCanvas(); });
    mountEl.querySelector("#pro-fc-gen")?.addEventListener("click", () => ensureForecast(true));
    mountEl.querySelector("#pro-dock-btn").onclick = () => {
      dockOpen = !dockOpen;
      mountEl.querySelector("#dx-ind-dock")?.classList.toggle("hidden", !dockOpen);
    };
    mountEl.querySelector("#dx-dock-close").onclick = () => {
      dockOpen = false;
      mountEl.querySelector("#dx-ind-dock")?.classList.add("hidden");
    };

    const canvas = mountEl.querySelector("#dx-pro-canvas");
    let panDrag = false, startX = 0, startOff = 0, pinchDist = 0;
    canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoom(e.deltaY > 0 ? 10 : -10); }, { passive: false });
    canvas.addEventListener("pointerdown", (e) => {
      panDrag = true; startX = e.clientX; startOff = viewport.offsetRight;
      canvas.setPointerCapture?.(e.pointerId);
    });
    canvas.addEventListener("pointermove", (e) => {
      const all = store.state?.analysis?.candles || [];
      if (!all.length) return;
      const r = canvas.getBoundingClientRect();
      if (panDrag) {
        const pxPerBar = (layout.plotW || r.width) / Math.max(1, layout.count || 72);
        const shift = Math.round((e.clientX - startX) / Math.max(2, pxPerBar));
        viewport.offsetRight = Math.max(0, Math.min(Math.max(0, all.length - viewport.count), startOff + shift));
        drawCanvas();
        return;
      }
      hoverIdx = Math.max(0, Math.min((layout.count || 1) - 1, Math.floor(((e.clientX - r.left - layout.plotL) / Math.max(40, layout.plotW)) * (layout.count || 1))));
      const c = all[(layout.start || 0) + hoverIdx];
      if (c) mountEl.querySelector("#dx-ohlc-bar").textContent = `${c.time} · O ${c.open} · H ${c.high} · L ${c.low} · C ${c.close} · Vol ${c.volume}`;
      drawCanvas();
    });
    const endDrag = () => { panDrag = false; };
    canvas.addEventListener("pointerup", endDrag);
    canvas.addEventListener("pointercancel", endDrag);
    canvas.addEventListener("click", async (e) => {
      if (!fcState.on || !layout?.hitItems?.length || !fcState.data) return;
      const r = canvas.getBoundingClientRect();
      const px = e.clientX - r.left;
      const py = e.clientY - r.top;
      const hit = layout.hitItems.find((it) => px >= it.x && px <= it.x + it.w && py >= it.y && py <= it.y + it.h);
      if (!hit) return;
      fcState.selectedKey = hit.key;
      drawCanvas();
      try {
        const res = await store.getPredictionExplanation(fcState.data.symbol, {
          timeframe: fcState.data.timeframe,
          forecast_id: fcState.data.forecast_id,
          element_type: hit.type,
          step_index: hit.stepIndex,
          scenario_type: hit.scenarioType,
        });
        if (res?.ok) {
          fcState.explain = `${res.title} · ${res.why_estimated} | Regime: ${res.market_regime} | Invalidation: ${(res.invalidation_conditions || [])[0] || "ATR bound"}`;
          const exBox = mountEl.querySelector("#pro-fc-explain");
          if (exBox) exBox.textContent = fcState.explain;
        }
      } catch (_) {}
    });

    canvas.addEventListener("touchstart", (e) => {
      if (e.touches.length === 2) {
        pinchDist = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
      }
    }, { passive: true });
    canvas.addEventListener("touchmove", (e) => {
      if (e.touches.length === 2 && pinchDist > 0) {
        const d = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
        if (Math.abs(d - pinchDist) > 12) { zoom(d > pinchDist ? -8 : 8); pinchDist = d; }
      }
    }, { passive: true });

    // Draggable dock on desktop only (>=900px); mobile automatically docks as clean bottom sheet
    const dock = mountEl.querySelector("#dx-ind-dock");
    const grip = mountEl.querySelector("#dx-dock-grip");
    const stage = mountEl.querySelector("#dx-pro-stage");
    let dDrag = false, ox = 0, oy = 0;
    grip?.addEventListener("pointerdown", (e) => {
      if (window.innerWidth < 900 || e.target.closest("button")) return;
      dDrag = true;
      const dr = dock.getBoundingClientRect();
      ox = e.clientX - dr.left; oy = e.clientY - dr.top;
      grip.setPointerCapture?.(e.pointerId);
    });
    grip?.addEventListener("pointermove", (e) => {
      if (!dDrag) return;
      const sr = stage.getBoundingClientRect();
      dock.style.left = `${Math.max(8, Math.min(sr.width - 260, e.clientX - sr.left - ox))}px`;
      dock.style.top = `${Math.max(8, Math.min(sr.height - 140, e.clientY - sr.top - oy))}px`;
    });
    grip?.addEventListener("pointerup", () => { dDrag = false; });

    renderDockList();
    drawCanvas();

    let rafResize = 0;
    if (ro) ro.disconnect();
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(() => {
        cancelAnimationFrame(rafResize);
        rafResize = requestAnimationFrame(() => drawCanvas());
      });
      ro.observe(stage);
    }
  };

  renderShell();
  const unsub = store.subscribe(() => { renderDockList(); drawCanvas(); });
  return {
    unmount: () => {
      unsub();
      if (ro) ro.disconnect();
    },
  };
}

/* ═══════════════ ROUTE 4: SMC CHART (PATTERNS & SMART MONEY ZONES) ═══════════════ */
export function mountSmcChart(mountEl, store) {
  let chartsMod = null;
  const render = async () => safeRenderWidget(mountEl, async () => {
    if (!chartsMod) chartsMod = await import("/charts.js");
    const st = store.state;
    const a = st?.analysis || {};
    const sym = a.symbol || st?.active_symbol || "RELIANCE";
    const zones = a.smc_zones || [];
    const pats = a.patterns || [];

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">SMC Chart &amp; Price Action ${infoTip("SMC")}</h1>
          <p class="dx-sub">Order Blocks, Fair Value Gaps, Break of Structure, and Candlestick Patterns on ${esc(sym)}.</p>
        </div>
      </div>
      ${stockQuickBar(st)}
      <section class="dx-card">
        <div class="dx-canvas-box lg"><canvas id="dx-smc-canvas"></canvas></div>
      </section>
      <div class="dx-2col">
        <section class="dx-card">
          <div class="dx-card-head"><h2>Active SMC Zones (${zones.length})</h2></div>
          ${zones.length ? `<ul class="dx-clean-list">${zones.slice(0, 8).map((z) => `<li><span class="dx-badge ${z.direction === "BULLISH" ? "pos" : "neg"}">${esc(z.kind)}</span> <strong>${esc(z.label)}</strong> (${fmtINR(z.low)}–${fmtINR(z.high)})</li>`).join("")}</ul>` : `<p class="dx-muted-sm">No active SMC Order Blocks or Fair Value Gaps detected on current bars.</p>`}
        </section>
        <section class="dx-card">
          <div class="dx-card-head"><h2>Candlestick Patterns (${pats.length})</h2></div>
          ${pats.length ? `<ul class="dx-clean-list">${pats.slice(0, 8).map((p) => `<li><span class="dx-badge ${p.direction === "BULLISH" ? "pos" : "neg"}">${esc(p.direction)}</span> <strong>${esc(p.name)}</strong> @ ${fmtINR(p.trigger_price)}</li>`).join("")}</ul>` : `<p class="dx-muted-sm">No textbook breakout or reversal patterns detected right now.</p>`}
        </section>
      </div>
    `;
    bindStockQuickBar(mountEl, store);
    chartsMod.drawIntradayStockChart(mountEl.querySelector("#dx-smc-canvas"), a, { smc: true, patterns: true, vwap: false, fib: false, ma200: false, pivots: true, vp: false });
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 5: TECHNICAL INDICATORS ═══════════════ */
export function mountTechnical(mountEl, store) {
  let chartsMod = null;
  const render = async () => safeRenderWidget(mountEl, async () => {
    if (!chartsMod) chartsMod = await import("/charts.js");
    const st = store.state;
    const a = st?.analysis || {};
    const ind = a.indicators || {};
    const ma = a.ma20_200 || ind.ma20_200 || {};
    const fib = a.fibonacci || ind.fibonacci || {};
    const ph = a.market_phase || ind.market_phase || {};
    const vp = ind.volume_profile || {};
    const sym = a.symbol || st?.active_symbol || "RELIANCE";

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Technical Analysis · ${esc(sym)}</h1>
          <p class="dx-sub">Trend, momentum, Fibonacci retracements, MA 20/200 posture, and key intraday levels.</p>
        </div>
      </div>
      ${stockQuickBar(st)}

      <div class="dx-2col">
        <section class="dx-card">
          <div class="dx-card-head"><h2>Price &amp; VWAP Sparkline</h2></div>
          <div class="dx-canvas-box sm"><canvas id="dx-tech-spark"></canvas></div>
          <div class="dx-stat-grid">
            <div class="dx-stat"><span class="dx-k">VWAP ${infoTip("VWAP")}</span><strong>${ind.vwap ? fmtINR(ind.vwap) : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">EMA 9 / 21 / 50</span><strong>${ind.ema9 ? `₹${ind.ema9} / ₹${ind.ema21} / ₹${ind.ema50 ?? "—"}` : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">RSI(14) · MACD</span><strong>${ind.rsi ?? "—"} · ${ind.macd != null ? `${ind.macd} (H ${ind.macd_hist ?? "—"})` : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">ATR(14) ${infoTip("ATR")}</span><strong>${ind.atr ? fmtINR(ind.atr) : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">RelVol ${infoTip("RelVol")}</span><strong>${ind.rel_volume ?? "—"}x</strong></div>
            <div class="dx-stat"><span class="dx-k">15m ORB ${infoTip("ORB")}</span><strong>${ind.orb_high ? `${fmtINR(ind.orb_low)}–${fmtINR(ind.orb_high)}` : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">POC / VA ${infoTip("POC/VA")}</span><strong>${vp.poc ? fmtINR(vp.poc) : "—"}</strong></div>
          </div>
        </section>

        <section class="dx-card">
          <div class="dx-card-head"><h2>MA 20/200, Fibonacci &amp; Market Phase</h2></div>
          <div class="dx-stat-grid">
            <div class="dx-stat"><span class="dx-k">MA 20/200 ${infoTip("MA 20/200")}</span><strong>${ma.available ? `${ma.ma20} (${ma.ma20_posture}) / ${ma.ma200} (${ma.ma200_posture})` : "Switch to 1D Chart for 200-bar history"}</strong></div>
            <div class="dx-stat"><span class="dx-k">Crossing Status</span><strong class="${ma.cross_alert_valid ? "gold" : ""}">${esc(humanizeTag(ma.cross_status || "NONE"))} ${ma.posture_valid ? "(Slant/Horiz Valid)" : ""}</strong></div>
            <div class="dx-stat"><span class="dx-k">Fib Golden Pocket ${infoTip("Fib 0.618")}</span><strong>${fib.golden_pocket?.length === 2 ? `${fmtINR(fib.golden_pocket[0])}–${fmtINR(fib.golden_pocket[1])}` : "—"}</strong></div>
            <div class="dx-stat"><span class="dx-k">Phase Change</span><strong>${esc(ph.expected_change || ph.current_phase || "Monitoring")}</strong></div>
            <div class="dx-stat"><span class="dx-k">Expected IST Window</span><strong class="gold">${esc(ph.expected_time_ist || "—")}</strong></div>
            <div class="dx-stat"><span class="dx-k">CPR Band ${infoTip("CPR")}</span><strong>${ind.cpr ? `${fmtINR(ind.cpr.bc)}–${fmtINR(ind.cpr.tc)}` : "—"}</strong></div>
          </div>
        </section>
      </div>
    `;
    bindStockQuickBar(mountEl, store);
    chartsMod.drawTechSpark(mountEl.querySelector("#dx-tech-spark"), a.candles || [], a.series?.vwap || []);
  });
  render();
  const unsub = store.subscribe(render);
  return { unmount: () => unsub() };
}

/* ═══════════════ ROUTE 6: 3D COCKPIT (LAZY WEBGL + RESET VIEW + 2D FALLBACK) ═══════════════ */
export function mountCockpit3D(mountEl, store) {
  let shell = null;
  let unsub = null;

  const render2DTable = (items) => `
    <div class="dx-table-scroll">
      <table class="dx-table">
        <thead><tr><th class="sticky-col">Symbol</th><th class="num">LTP</th><th class="num">% Chg</th><th class="num">RelVol</th><th class="num">ATR %</th><th>Setup</th></tr></thead>
        <tbody>
          ${items.length ? items.map((s) => `
            <tr>
              <td class="sticky-col"><strong>${esc(s.symbol)}</strong></td>
              <td class="num">${fmtINR(s.ltp)}</td>
              <td class="num ${s.pct_change >= 0 ? "pos" : "neg"}">${fmtPct(s.pct_change)}</td>
              <td class="num">${s.vol_surge ?? s.rel_volume ?? 1}x</td>
              <td class="num">${s.atr_pct ?? "—"}%</td>
              <td>${esc(s.setup || "NSE")}</td>
            </tr>`).join("") : `<tr><td colspan="6" class="dx-muted-sm">No watchlist telemetry loaded yet.</td></tr>`}
        </tbody>
      </table>
    </div>`;

  const init = async () => {
    const items = store.state?.topology_3d || store.state?.scanner?.stocks?.slice(0, 18) || [];
    const reduced = Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);
    let mod3d = null;
    if (!store.prefs.c2dFallback && !reduced) {
      try {
        mod3d = await import("/neural_shell.js");
      } catch (_) { mod3d = null; }
    }
    const webglOk = mod3d?.detectWebGLSupport?.() && !store.prefs.c2dFallback && !reduced;

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">3D Watchlist Topology</h1>
          <p class="dx-sub">Spatial view of Relative Volume &times; Price Change &times; Volatility (optional companion view).</p>
        </div>
        <div class="dx-row-gap">
          <button type="button" class="dx-btn-outline dx-btn-sm" id="c3d-reset" ${webglOk ? "" : "disabled"}>Reset view</button>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="c3d-toggle">${store.prefs.c2dFallback ? "Enable 3D View" : "2D Table View"}</button>
        </div>
      </div>

      <section class="dx-card">
        ${webglOk ? `<div class="dx-3d-stage" id="dx-3d-mount"></div>` : `
          <div class="dx-muted-sm" style="margin-bottom:8px;">Showing accessible 2D table view ${reduced ? "(Reduced motion preference active)" : !mod3d?.detectWebGLSupport?.() ? "(WebGL unavailable on this device)" : ""}.</div>
          <div id="dx-2d-fallback">${render2DTable(items)}</div>`}
      </section>
    `;

    mountEl.querySelector("#c3d-toggle").onclick = () => {
      if (shell) { shell.dispose(); shell = null; }
      store.setPref({ c2dFallback: !store.prefs.c2dFallback });
      init();
    };

    if (webglOk && mod3d) {
      try {
        shell = new mod3d.NeuralShell3D(mountEl.querySelector("#dx-3d-mount"));
        shell.updateTopology(items);
        mountEl.querySelector("#c3d-reset").onclick = () => shell?.resetView();
      } catch (err) {
        console.warn("WebGL initialization failed, falling back to 2D table:", err);
        store.setPref({ c2dFallback: true });
        init();
        return;
      }
    }

    if (unsub) unsub();
    unsub = store.subscribe(() => {
      const next = store.state?.topology_3d || [];
      if (shell) shell.updateTopology(next);
      else {
        const box = mountEl.querySelector("#dx-2d-fallback");
        if (box) box.innerHTML = render2DTable(next);
      }
    });
  };

  init();
  return {
    unmount: () => {
      if (unsub) unsub();
      if (shell) { shell.dispose(); shell = null; }
    },
  };
}
