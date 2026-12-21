/**
 * web/app.js
 * DHANVIX — Institutional Frontend Entry Shell
 * Connects shared Store, Hash Router (lazy route code-splitting + WebGL disposal),
 * Hamburger Slide Drawer with Focus Trap, Onboarding, Floating AI Sheet, and Global Error Boundary.
 */

import { DHANVIX_BULL_SVG, APP_VERSION, esc, getDynamicAgentCount, getExchangeBadge, getMarketFreshnessSummary } from "/js/branding.js";
import { store } from "/js/store.js";
import { DhanvixRouter, NAV_GROUPS } from "/js/router.js";
import { initTooltips, maybeShowOnboarding, showToast } from "/js/ui.js";
import { initBg3D, updateBg3DLiveMarket } from "/js/bg3d.js";

initBg3D("dx-bg3d");

function ensurePaperRlDotStyles() {
  if (document.getElementById("dx-paper-rl-dot-css")) return;
  const st = document.createElement("style");
  st.id = "dx-paper-rl-dot-css";
  st.textContent = `
    .dx-status-dot { display:inline-block; width:8px; height:8px; border-radius:50%; margin-left:auto; flex-shrink:0; }
    .dx-status-dot.is-green-blink { background:#22c55e; box-shadow:0 0 8px #22c55e; animation:dx-dot-blink 1.2s ease-in-out infinite; }
    .dx-status-dot.is-yellow { background:#eab308; box-shadow:0 0 6px rgba(234,179,8,0.65); }
    .dx-status-dot.is-red { background:#ef4444; box-shadow:0 0 8px rgba(239,68,68,0.75); }
    @keyframes dx-dot-blink { 0%,100% { opacity:1; transform:scale(1); } 50% { opacity:0.3; transform:scale(0.85); } }
  `;
  document.head.appendChild(st);
}

async function updatePaperRlDot() {
  ensurePaperRlDotStyles();
  const dots = [
    document.getElementById("dx-paper-rl-dot"),
    document.getElementById("dx-hdr-rl-dot"),
  ].filter(Boolean);
  const chip = document.getElementById("hdr-rl-chip");
  if (!dots.length) return;
  try {
    const r = await fetch("/healthz", { cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const h = await r.json();
    const dbOk = Boolean(h?.database?.ok);
    const workerOk = Boolean(h?.worker?.operational);
    const schedOk = Boolean(h?.scheduler?.operational);
    const rlOk = Boolean(h?.rl_worker?.operational);
    const allReady = dbOk && workerOk && schedOk && rlOk;
    const isOpen = String(h?.market_status?.status || "").toUpperCase() === "OPEN";
    const rlTraining = Boolean(h?.rl_worker?.meta?.training_active);
    const badServices = [];
    if (!dbOk) badServices.push("database");
    if (!workerOk) badServices.push(`worker (${h?.worker?.status || "OFFLINE"})`);
    if (!schedOk) badServices.push(`scheduler (${h?.scheduler?.status || "OFFLINE"})`);
    if (!rlOk) badServices.push(`rl_worker (${h?.rl_worker?.status || "OFFLINE"})`);
    let cls = "is-yellow";
    let title = "All services ready — waiting for market to open";
    if (!allReady) {
      cls = "is-red";
      title = `RL / Paper Trading issue: ${badServices.join(", ")}`;
    } else if (isOpen || rlTraining) {
      cls = "is-green-blink";
      title = rlTraining ? "RL training active" : "RL & Paper Trading running live";
    }
    dots.forEach((dot) => {
      dot.classList.remove("is-green-blink", "is-yellow", "is-red");
      dot.classList.add(cls);
      dot.title = title;
    });
    if (chip) chip.title = title;
  } catch (err) {
    dots.forEach((dot) => {
      dot.classList.remove("is-green-blink", "is-yellow", "is-red");
      dot.classList.add("is-red");
      dot.title = "RL / Paper Trading health check failed";
    });
    if (chip) chip.title = "RL / Paper Trading health check failed";
  }
}

updatePaperRlDot();
setInterval(updatePaperRlDot, 30000);

function renderNavMenus(router) {
  const navEl = document.getElementById("dx-drawer-nav");
  if (navEl) {
    navEl.innerHTML = NAV_GROUPS.map((grp) => `
      <div class="dx-nav-group">
        <div class="dx-nav-group-lbl">${esc(grp.group)}</div>
        ${grp.items.map((it) => `
          <a href="${esc(it.path)}" class="dx-nav-item" data-route-id="${esc(it.id)}">
            <span class="dx-nav-ico" aria-hidden="true">${it.icon}</span>
            <span class="dx-nav-lbl">${esc(it.label)}</span>${it.id === "paper-trading" ? '<span id="dx-paper-rl-dot" class="dx-status-dot is-yellow" title="Checking RL & Paper Trading status..."></span>' : ""}
          </a>`).join("")}
      </div>`).join("");

    navEl.querySelectorAll("[data-route-id]").forEach((a) => {
      a.addEventListener("click", (e) => {
        e.preventDefault();
        router.navigate(a.dataset.routeId);
      });
    });
  }

  // Optional desktop compact rail (>=1200px) mirrors key quick routes
  const railLinks = document.getElementById("dx-rail-links");
  const pinnedIds = ["home", "signals", "pro-chart", "smc-chart", "technical", "planner", "scanner", "risk-desk", "news", "ai-model", "assistant", "paper-trading", "backtest", "journal", "alerts", "settings"];
  const byId = Object.fromEntries(NAV_GROUPS.flatMap((g) => g.items).map((x) => [x.id, x]));
  if (railLinks) {
    railLinks.innerHTML = pinnedIds.map((id) => {
      const it = byId[id];
      return `<a href="${esc(it.path)}" class="dx-rail-btn" data-route-id="${esc(it.id)}" title="${esc(it.label)}"><span class="dx-nav-ico">${it.icon}</span><span class="dx-rail-lbl">${esc(it.short)}</span></a>`;
    }).join("");
    railLinks.querySelectorAll("[data-route-id]").forEach((a) => {
      a.addEventListener("click", (e) => {
        e.preventDefault();
        router.navigate(a.dataset.routeId);
      });
    });
  }
}

function updateHeaderTickerTape(st) {
  const tickerEl = document.getElementById("dx-hdr-ticker");
  if (!tickerEl) return;

  if (!tickerEl.dataset.bound) {
    tickerEl.dataset.bound = "1";
    tickerEl.addEventListener("click", async (e) => {
      const btn = e.target.closest?.("[data-tk-sym]");
      if (!btn) return;
      const sym = btn.dataset.tkSym;
      if (!sym) return;
      if (btn.dataset.tkIndex === "1") {
        window.location.hash = "#/scanner";
        return;
      }
      showToast(`Loading ${sym}...`, "gold");
      try {
        await store.analyzeSymbol(sym);
      } catch (err) {
        showToast(`Could not load ${sym}: ${err.message}`, "neg");
      }
    });
  }

  const items = [];
  const seen = new Set();

  // 1. Real index cues if non-zero
  const cues = st?.watchlist?.global_cues || {};
  const cueMeta = [
    ["NIFTY_50", "NIFTY 50"],
    ["SENSEX", "SENSEX"],
    ["BANKNIFTY", "BANKNIFTY"],
    ["INDIA_VIX", "INDIA VIX"],
  ];
  for (const [k, label] of cueMeta) {
    const q = cues[k];
    const v = Number(q?.value ?? q?.ltp ?? 0);
    const pct = Number(q?.pct ?? q?.pct_change ?? 0);
    if (Number.isFinite(v) && v > 0) {
      seen.add(label);
      items.push({ sym: label, pxText: v.toLocaleString("en-IN", { maximumFractionDigits: 2 }), pct, isIndex: true, meta: label });
    }
  }

  // 2. Real scanner stocks (fallback to trending picks or watchlist items)
  const sources = []
    .concat(Array.isArray(st?.scanner?.stocks) ? st.scanner.stocks : [])
    .concat(Array.isArray(st?.trending_picks) ? st.trending_picks : [])
    .concat(Array.isArray(st?.watchlist?.items) ? st.watchlist.items : []);

  for (const s of sources) {
    const sym = String(s?.symbol || "").trim().toUpperCase();
    const ltp = Number(s?.ltp ?? s?.entry ?? s?.entry_zone_high ?? 0);
    if (!sym || seen.has(sym) || !Number.isFinite(ltp) || ltp <= 0) continue;
    seen.add(sym);
    const pct = Number(s?.pct_change ?? 0);
    const fresh = s?.freshness || st?.market_status?.status || "DELAYED";
    items.push({
      sym,
      pxText: `₹${ltp.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`,
      pct: Number.isFinite(pct) ? pct : 0,
      isIndex: false,
      meta: `${sym} · ${fresh} (click to analyze)`,
    });
    if (items.length >= 20) break;
  }

  if (!items.length) {
    if (tickerEl.dataset.sig !== "__empty__") {
      tickerEl.dataset.sig = "__empty__";
      tickerEl.innerHTML = `<span class="dx-ticker-empty">NSE / BSE · Syncing market quotes…</span>`;
    }
    return;
  }

  const mktLbl = st?.market_status?.status_label || st?.market_status?.status || "";
  updateBg3DLiveMarket(items, mktLbl);

  const sig = items.map((it) => `${it.sym}:${it.pxText}:${it.pct.toFixed(2)}`).join("|");
  if (tickerEl.dataset.sig === sig) return;
  tickerEl.dataset.sig = sig;

  const renderGroup = (ariaHidden) => `
    <div class="dx-ticker-group"${ariaHidden ? ' aria-hidden="true"' : ""}>
      ${items.map((it) => {
        const up = it.pct >= 0;
        const pctStr = `${up ? "▲" : "▼"} ${up ? "+" : ""}${it.pct.toFixed(2)}%`;
        return `<button type="button" class="dx-ticker-item" data-tk-sym="${esc(it.sym)}" data-tk-index="${it.isIndex ? "1" : "0"}" title="${esc(it.meta)}"${ariaHidden ? ' tabindex="-1"' : ""}>
          <span class="dx-ticker-sym">${esc(it.sym)}</span>
          <span class="dx-ticker-px">${esc(it.pxText)}</span>
          <span class="dx-ticker-chg ${up ? "up" : "dn"}">${esc(pctStr)}</span>
        </button>`;
      }).join("")}
    </div>`;

  const dur = Math.max(24, Math.round(items.length * 2.8));
  tickerEl.style.setProperty("--dx-ticker-dur", `${dur}s`);
  tickerEl.innerHTML = `<div class="dx-ticker-track">${renderGroup(false)}${renderGroup(true)}</div>`;
}

function updateChromeFromStore() {
  const st = store.state;
  updateHeaderTickerTape(st);
  const isPro = store.prefs.mode === "pro";

  const modeChip = document.getElementById("hdr-mode-chip");
  const nextModeTxt = isPro ? "Pro Mode" : "Beginner";
  if (modeChip && modeChip.textContent !== nextModeTxt) modeChip.textContent = nextModeTxt;

  const themeChip = document.getElementById("hdr-theme-chip");
  const nextTheme = store.prefs.theme === "light" ? "light" : "dark";
  if (themeChip && themeChip.dataset.renderedTheme !== nextTheme) {
    themeChip.dataset.renderedTheme = nextTheme;
    const isLight = nextTheme === "light";
    themeChip.innerHTML = isLight
      ? `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg><span class="dx-theme-lbl">Light</span>`
      : `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg><span class="dx-theme-lbl">Dark</span>`;
    themeChip.title = isLight ? "Switch to Obsidian Dark theme" : "Switch to Ivory Light theme";
  }

  const drwMode = document.getElementById("drw-mode-toggle");
  if (drwMode) drwMode.textContent = `Mode: ${isPro ? "Pro" : "Beginner"}`;

  const drwTheme = document.getElementById("drw-theme-toggle");
  if (drwTheme) drwTheme.textContent = `Theme: ${nextTheme === "light" ? "Light" : "Dark"}`;

  const agCountEl = document.getElementById("dx-drawer-agent-count");
  if (agCountEl) {
    const cnt = getDynamicAgentCount(st);
    agCountEl.textContent = cnt ? `${cnt} active agents` : "Cash equity pipeline";
  }

  const mChip = document.getElementById("hdr-market-chip");
  if (mChip) {
    const nseBadge = getExchangeBadge(st, "NSE");
    const bseBadge = getExchangeBadge(st, "BSE");
    const ms = st?.market_status;
    mChip.textContent = nseBadge.label;
    mChip.className = `dx-badge ${nseBadge.cls}`;
    if (ms?.date) {
      const bseTxt = bseBadge.label;
      const reason = ms.holiday_name || ms.special_session_name || ms.session?.name || ms.day || "";
      mChip.title = `${nseBadge.label} · ${bseTxt} | ${ms.day || ""} ${ms.date} (${ms.timezone || "Asia/Kolkata"})${reason ? ` · ${reason}` : ""}`;
    } else {
      mChip.title = nseBadge.error || "Syncing NSE/BSE market calendar (Asia/Kolkata)";
    }
  }

  // Drawer footer source status dots
  const h = st?.adapters_health || {};
  const setDot = (id, status) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.className = status === "OK" ? "ok" : status === "ERROR" ? "err" : "idle";
  };
  setDot("dot-yf", h.yfinance?.status);
  setDot("dot-rss", h.rss?.status);
  setDot("dot-nse", h.scraper?.status);

  // Cold-start, Market-closed & Error Banners
  const banners = document.getElementById("dx-banners");
  if (banners) {
    const parts = [];
    if (store.coldStartSlow) {
      parts.push(`
        <div class="dx-banner tone-gold">
          <div><strong>Waking up the server</strong> — this can take up to ~30–50s on first load.</div>
          <div class="dx-progress-bar"><span></span></div>
        </div>`);
    }
    if (st) {
      const ms = st.market_status || {};
      const nseBadge = getExchangeBadge(st, "NSE");
      const bseBadge = getExchangeBadge(st, "BSE");
      const fresh = getMarketFreshnessSummary(st, store.cachedAtIst);
      const nextLbl = ms.next_open?.label ? ` · Next open: <strong>${esc(ms.next_open.label)}</strong>` : "";
      if (!nseBadge.verified || nseBadge.status === "UNKNOWN") {
        const errMsg = String(ms.error || "Market holiday calendar could not be verified.").replace(/[.\s]+$/, "");
        parts.push(`
          <div class="dx-banner tone-neg">
            <span><strong>${esc(nseBadge.label)}</strong> (${esc(bseBadge.label)}) — ${esc(errMsg)}. Latest data: <strong>${esc(fresh.dataTs)}</strong> (not live).</span>
            <button type="button" class="dx-btn-ghost dx-btn-xs" id="bn-refresh">Refresh</button>
          </div>`);
      } else if (store.fromCacheOnly) {
        parts.push(`
          <div class="dx-banner tone-neutral">
            <span>Showing saved snapshot (as of ${esc(fresh.dataTs)} · not live) · syncing current session...</span>
            <button type="button" class="dx-btn-ghost dx-btn-xs" id="bn-refresh">Refresh</button>
          </div>`);
      }
    }
    const failed = store.getFailedSources();
    if (store.lastError || failed.length) {
      const srcTxt = failed.length ? `Data source issue: ${failed.join(", ")}.` : store.lastError;
      parts.push(`
        <div class="dx-banner tone-neg">
          <span>${esc(srcTxt)}</span>
          <button type="button" class="dx-btn-outline dx-btn-xs" id="bn-retry">Retry</button>
        </div>`);
    }
    const nextHtml = parts.join("");
    if (banners.dataset.lastHtml !== nextHtml) {
      banners.dataset.lastHtml = nextHtml;
      banners.innerHTML = nextHtml;
      document.getElementById("bn-refresh")?.addEventListener("click", () => store.fetchState());
      document.getElementById("bn-retry")?.addEventListener("click", () => store.wakeAndLoad());
    }
  }
}

async function loadRouteView(routeId, mountEl, storeRef, routerRef) {
  mountEl.innerHTML = `<div class="dx-card"><div class="dx-skel dx-skel-lg"></div><div class="dx-skel dx-skel-md"></div></div>`;
  switch (routeId) {
    case "live-opportunities":
    case "paper-trading": {
      const mod = await import("/js/views_paper.js");
      if (routeId === "live-opportunities") return mod.mountLiveOpportunities(mountEl, storeRef, routerRef);
      return mod.mountPaperTrading(mountEl, storeRef, routerRef);
    }
    case "home":
    case "signals":
    case "pro-chart":
    case "smc-chart":
    case "technical":
    case "cockpit-3d": {
      const mod = await import("/js/views_trade.js");
      if (routeId === "home") return mod.mountHome(mountEl, storeRef, routerRef);
      if (routeId === "signals") return mod.mountSignals(mountEl, storeRef, routerRef);
      if (routeId === "pro-chart") return mod.mountProChart(mountEl, storeRef);
      if (routeId === "smc-chart") return mod.mountSmcChart(mountEl, storeRef);
      if (routeId === "technical") return mod.mountTechnical(mountEl, storeRef);
      return mod.mountCockpit3D(mountEl, storeRef);
    }
    case "planner":
    case "scanner":
    case "heatmap":
    case "risk-desk": {
      const mod = await import("/js/views_plan.js");
      if (routeId === "planner") return mod.mountPlanner(mountEl, storeRef, routerRef);
      if (routeId === "scanner") return mod.mountScanner(mountEl, storeRef, routerRef);
      if (routeId === "heatmap") return mod.mountHeatmap(mountEl, storeRef, routerRef);
      return mod.mountRiskDesk(mountEl, storeRef);
    }
    case "ema-crossovers":
    case "ai-daily-reports":
    case "broker-integration": {
      const mod = await import("/js/views_ema_broker.js");
      if (routeId === "ema-crossovers") return mod.mountEmaCrossovers(mountEl, storeRef, routerRef);
      if (routeId === "ai-daily-reports") return mod.mountDailyReports(mountEl, storeRef, routerRef);
      return mod.mountBrokerIntegration(mountEl, storeRef, routerRef);
    }
    case "ai-model": {
      const mod = await import("/js/views_ai_model.js");
      return mod.mountAiModel(mountEl, storeRef, routerRef);
    }
    case "predictive-analytics":
    case "prediction-performance": {
      const mod = await import("/js/views_predictive.js");
      if (routeId === "predictive-analytics") return mod.mountPredictiveAnalytics(mountEl, storeRef, routerRef);
      return mod.mountPredictionPerformance(mountEl, storeRef, routerRef);
    }
    default: {
      const mod = await import("/js/views_system.js");
      if (routeId === "news") return mod.mountNews(mountEl, storeRef, routerRef);
      if (routeId === "assistant") return mod.mountAssistantTab(mountEl, storeRef);
      if (routeId === "backtest") return mod.mountBacktest(mountEl, storeRef);
      if (routeId === "journal") return mod.mountJournal(mountEl, storeRef);
      if (routeId === "agents") return mod.mountAgents(mountEl, storeRef);
      if (routeId === "logs") return mod.mountLogs(mountEl, storeRef);
      if (routeId === "alerts") return mod.mountAlerts(mountEl, storeRef);
      if (routeId === "settings") return mod.mountSettings(mountEl, storeRef);
      return mod.mountAbout(mountEl, storeRef);
    }
  }
}

function initFloatingAiSheet() {
  const overlay = document.getElementById("dx-ai-sheet-overlay");
  const feed = document.getElementById("fab-ai-feed");
  const open = () => overlay?.classList.remove("hidden");
  const close = () => overlay?.classList.add("hidden");

  document.getElementById("btn-ai-fab")?.addEventListener("click", open);
  document.getElementById("btn-ai-sheet-close")?.addEventListener("click", close);
  overlay?.addEventListener("click", (e) => { if (e.target === overlay) close(); });

  const ask = async (q) => {
    if (!q.trim()) return;
    const btn = document.getElementById("fab-ai-send");
    const cap = Number(store.state?.daily_risk?.capital_inr || 10000);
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

  document.querySelectorAll("[data-fab-q]").forEach((b) => { b.onclick = () => ask(b.dataset.fabQ); });
  document.getElementById("btn-fab-why-rejected")?.addEventListener("click", () => {
    const sym = store.state?.active_symbol || "RELIANCE";
    ask(`Why was ${sym} rejected or accepted by the Risk agent?`);
  });
  document.getElementById("fab-ai-form")?.addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = document.getElementById("fab-ai-in");
    const q = inp.value.trim();
    inp.value = "";
    ask(q);
  });
}

function boot() {
  // Embed official DHANVIX Golden Bull Logo
  const l1 = document.getElementById("dx-logo-mount");
  const l2 = document.getElementById("dx-drawer-logo");
  const ver = document.getElementById("drw-version");
  if (l1) l1.innerHTML = DHANVIX_BULL_SVG;
  if (l2) l2.innerHTML = DHANVIX_BULL_SVG;
  if (ver) ver.textContent = `DHANVIX v${APP_VERSION}`;

  const mountEl = document.getElementById("app-route-mount");
  const router = new DhanvixRouter({
    onRouteChange: (routeId) => loadRouteView(routeId, mountEl, store, router),
  });

  renderNavMenus(router);
  router.bindDrawerControls();
  document.getElementById("mob-btn-more")?.addEventListener("click", (e) => router.openDrawer(e.currentTarget));

  // Optional desktop rail expand toggle
  const rail = document.getElementById("dx-desktop-rail");
  if (store.prefs.railExpanded) rail?.classList.add("expanded");
  document.getElementById("btn-rail-expand")?.addEventListener("click", () => {
    const next = !store.prefs.railExpanded;
    store.setPref({ railExpanded: next });
    rail?.classList.toggle("expanded", next);
  });

  // Beginner/Pro & Theme Toggles (delegated + direct so SSE/DOM updates never interrupt clicks)
  const toggleTheme = () => {
    const next = store.prefs.theme === "dark" ? "light" : "dark";
    store.setPref({ theme: next });
    showToast(`Theme switched to ${next === "dark" ? "Obsidian Dark" : "Ivory Light"}`, "gold");
  };
  const toggleMode = () => {
    const next = store.prefs.mode === "pro" ? "beginner" : "pro";
    store.setPref({ mode: next });
    showToast(`Switched to ${next === "pro" ? "Pro" : "Beginner"} mode`, "gold");
  };
  document.addEventListener("click", (e) => {
    if (e.target.closest?.("#hdr-theme-chip, #drw-theme-toggle")) {
      toggleTheme();
      return;
    }
    if (e.target.closest?.("#hdr-mode-chip, #drw-mode-toggle")) {
      toggleMode();
    }
  });

  // Live IST Clock (1s tick; compact HH:MM IST below 460px to fit clean header)
  const tickClock = () => {
    const clk = document.getElementById("hdr-clock");
    if (!clk || document.visibilityState === "hidden") return;
    const compact = window.innerWidth < 460;
    const tStr = new Date().toLocaleTimeString("en-IN", {
      timeZone: "Asia/Kolkata",
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      ...(compact ? {} : { second: "2-digit" }),
    });
    clk.textContent = `${tStr} IST`;
  };
  tickClock();
  setInterval(tickClock, 1000);

  initTooltips();
  initFloatingAiSheet();
  store.subscribe(updateChromeFromStore);
  updateChromeFromStore();
  window.addEventListener("resize", () => {
    tickClock();
    updateChromeFromStore();
  });

  function ensureAuthGateStyles() {
    if (document.getElementById("dx-auth-gate-css")) return;
    const st = document.createElement("style");
    st.id = "dx-auth-gate-css";
    st.textContent = `
      .dx-auth-gate { position:fixed; inset:0; z-index:9999; background:rgba(8,10,15,0.94); backdrop-filter:blur(10px); display:flex; align-items:center; justify-content:center; padding:20px; }
      .dx-auth-gate.hidden { display:none !important; }
      .dx-auth-card { width:100%; max-width:400px; background:linear-gradient(165deg,#141926 0%,#0d111a 100%); border:1px solid rgba(212,175,55,0.42); border-radius:18px; padding:26px 24px; box-shadow:0 28px 70px rgba(0,0,0,0.75), 0 0 40px rgba(212,175,55,0.08); color:#f1f5f9; }
      .dx-auth-bull-wrap { display:flex; flex-direction:column; align-items:center; margin-bottom:14px; perspective:600px; }
      .dx-auth-bull-orb { width:72px; height:72px; border-radius:50%; display:flex; align-items:center; justify-content:center; background:radial-gradient(circle at 32% 28%, rgba(212,175,55,0.28), rgba(15,20,32,0.92) 70%); border:1.5px solid rgba(212,175,55,0.55); box-shadow:0 10px 28px rgba(212,175,55,0.22), inset 0 0 16px rgba(212,175,55,0.18); transform-style:preserve-3d; animation:dx-bull-3d 5.5s ease-in-out infinite; }
      .dx-auth-bull-orb svg { width:44px; height:44px; filter:drop-shadow(0 4px 10px rgba(212,175,55,0.55)); transform:translateZ(18px); }
      .dx-auth-bull-tag { margin-top:8px; font-size:0.68rem; letter-spacing:0.18em; text-transform:uppercase; color:#d4af37; font-weight:700; }
      @keyframes dx-bull-3d { 0%,100% { transform:rotateY(-14deg) rotateX(6deg) translateY(0); } 50% { transform:rotateY(14deg) rotateX(-4deg) translateY(-5px); } }
      .dx-auth-title { font-size:1.25rem; font-weight:700; margin:0 0 6px; color:#f8fafc; }
      .dx-auth-sub { font-size:0.85rem; color:#94a3b8; margin:0 0 18px; }
      .dx-auth-field { display:flex; flex-direction:column; gap:6px; margin-bottom:14px; }
      .dx-auth-field label { font-size:0.78rem; color:#cbd5e1; font-weight:600; }
      .dx-auth-field input { background:#0b0e16; border:1px solid rgba(148,163,184,0.28); border-radius:10px; padding:10px 12px; color:#f8fafc; font-size:0.95rem; outline:none; }
      .dx-auth-field input:focus { border-color:#d4af37; }
      .dx-auth-pin { letter-spacing:0.45em; text-align:center; font-size:1.35rem !important; font-weight:700; }
      .dx-auth-err { color:#f87171; font-size:0.82rem; min-height:18px; margin-bottom:10px; }
      .dx-auth-btn { width:100%; padding:11px 14px; border:0; border-radius:10px; background:linear-gradient(135deg,#d4af37,#b8860b); color:#0b0e16; font-weight:700; font-size:0.95rem; cursor:pointer; }
      .dx-auth-btn:disabled { opacity:0.6; cursor:not-allowed; }
      .dx-auth-tabs { display:flex; gap:6px; background:#0b0e16; border:1px solid rgba(148,163,184,0.28); border-radius:10px; padding:4px; margin-bottom:18px; }
      .dx-auth-tab { flex:1; padding:8px 10px; border:0; border-radius:7px; background:none; color:#94a3b8; font-weight:700; font-size:0.9rem; cursor:pointer; }
      .dx-auth-tab.active { background:linear-gradient(135deg,#d4af37,#b8860b); color:#0b0e16; }
      .dx-auth-link { display:inline-block; margin-top:12px; background:none; border:0; color:#d4af37; font-size:0.82rem; cursor:pointer; padding:0; text-decoration:underline; }
    `;
    document.head.appendChild(st);
  }

  let appStarted = false;
  function startDashboard() {
    document.getElementById("dx-auth-gate")?.classList.add("hidden");
    document.getElementById("hdr-lock-btn")?.classList.remove("hidden");
    if (!appStarted) {
      appStarted = true;
      store.init();
      router.start();
      maybeShowOnboarding(store);
    }
  }

  function renderAuthGate(st) {
    ensureAuthGateStyles();
    const gate = document.getElementById("dx-auth-gate");
    if (!gate) return startDashboard();
    document.getElementById("hdr-lock-btn")?.classList.add("hidden");
    gate.classList.remove("hidden");
    const registered = Boolean(st?.registered);
    const deviceTrusted = Boolean(st?.device_trusted);
    let usePasswordFallback = !deviceTrusted;
    // Both tabs are always available: a new person can sign up even when
    // accounts already exist, and an existing user can sign in on a fresh
    // install. Only the starting tab depends on the current state.
    let authMode = registered || deviceTrusted ? "signin" : "signup";
    const authTabs = () => `
      <div class="dx-auth-tabs" role="tablist" aria-label="Sign in or sign up">
        <button type="button" role="tab" data-auth-tab="signin" aria-selected="${authMode === "signin"}" class="dx-auth-tab${authMode === "signin" ? " active" : ""}">Sign In</button>
        <button type="button" role="tab" data-auth-tab="signup" aria-selected="${authMode === "signup"}" class="dx-auth-tab${authMode === "signup" ? " active" : ""}">Sign Up</button>
      </div>`;

    const authBullHeader = `
      <div class="dx-auth-bull-wrap" aria-hidden="true">
        <div class="dx-auth-bull-orb">${DHANVIX_BULL_SVG}</div>
        <span class="dx-auth-bull-tag">DHANVIX QUANT COCKPIT</span>
      </div>`;

    const draw = () => {
      if (authMode === "signup") {
        gate.innerHTML = `
          <form class="dx-auth-card" id="dx-reg-form">
            ${authBullHeader}
            ${authTabs()}
            <h2 class="dx-auth-title">Sign Up for DHANVIX</h2>
            <p class="dx-auth-sub">Create a new account with email, password &amp; a 4-digit PIN. Next time on this device you only need your 4-digit PIN.</p>
            <div class="dx-auth-field"><label for="auth-email">Email</label><input id="auth-email" type="email" required autocomplete="email" placeholder="you@example.com" /></div>
            <div class="dx-auth-field"><label for="auth-pw">Password (min 6 chars)</label><input id="auth-pw" type="password" required minlength="6" autocomplete="new-password" /></div>
            <div class="dx-auth-field"><label for="auth-pin">4-Digit PIN</label><input id="auth-pin" class="dx-auth-pin" type="password" inputmode="numeric" pattern="\\d{4}" maxlength="4" required placeholder="••••" /></div>
            <div class="dx-auth-field"><label for="auth-pin2">Confirm 4-Digit PIN</label><input id="auth-pin2" class="dx-auth-pin" type="password" inputmode="numeric" pattern="\\d{4}" maxlength="4" required placeholder="••••" /></div>
            <div class="dx-auth-err" id="dx-auth-err"></div>
            <button type="submit" class="dx-auth-btn" id="dx-auth-submit">Sign Up &amp; Open Cockpit</button>
          </form>`;
        const form = document.getElementById("dx-reg-form");
        form?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const errEl = document.getElementById("dx-auth-err");
          const btn = document.getElementById("dx-auth-submit");
          const email = document.getElementById("auth-email").value.trim();
          const password = document.getElementById("auth-pw").value;
          const pin = document.getElementById("auth-pin").value.trim();
          const pin2 = document.getElementById("auth-pin2").value.trim();
          if (!/^\d{4}$/.test(pin)) { errEl.textContent = "PIN must be exactly 4 digits."; return; }
          if (pin !== pin2) { errEl.textContent = "PINs do not match."; return; }
          btn.disabled = true; errEl.textContent = "";
          try {
            const r = await fetch("/api/auth/register", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ email, password, pin }),
            });
            const data = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
            startDashboard();
            showToast("Account created & unlocked", "pos");
          } catch (err) {
            errEl.textContent = err.message;
          } finally { btn.disabled = false; }
        });
      } else if (!usePasswordFallback && deviceTrusted) {
        gate.innerHTML = `
          <form class="dx-auth-card" id="dx-pin-form">
            ${authBullHeader}
            ${authTabs()}
            <h2 class="dx-auth-title">Sign In to DHANVIX</h2>
            <p class="dx-auth-sub">${st?.email ? `Account: ${esc(st.email)} · ` : ""}Enter your 4-digit PIN to continue.</p>
            <div class="dx-auth-field"><label for="auth-login-pin">4-Digit PIN</label><input id="auth-login-pin" class="dx-auth-pin" type="password" inputmode="numeric" pattern="\\d{4}" maxlength="4" required autofocus placeholder="••••" /></div>
            <div class="dx-auth-err" id="dx-auth-err"></div>
            <button type="submit" class="dx-auth-btn" id="dx-auth-submit">Unlock</button>
            <button type="button" class="dx-auth-link" id="dx-use-pw-btn">Use Email &amp; Password instead</button>
          </form>`;
        document.getElementById("dx-use-pw-btn")?.addEventListener("click", () => { usePasswordFallback = true; draw(); });
        document.getElementById("dx-pin-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const errEl = document.getElementById("dx-auth-err");
          const btn = document.getElementById("dx-auth-submit");
          const pin = document.getElementById("auth-login-pin").value.trim();
          if (!/^\d{4}$/.test(pin)) { errEl.textContent = "Enter your 4-digit PIN."; return; }
          btn.disabled = true; errEl.textContent = "";
          try {
            const r = await fetch("/api/auth/login-pin", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ pin }),
            });
            const data = await r.json().catch(() => ({}));
            if (!r.ok) {
              if (r.status === 401 && String(data.detail || "").toLowerCase().includes("new device")) {
                usePasswordFallback = true;
                draw();
              }
              throw new Error(data.detail || `HTTP ${r.status}`);
            }
            startDashboard();
          } catch (err) {
            errEl.textContent = err.message;
          } finally { btn.disabled = false; }
        });
      } else {
        gate.innerHTML = `
          <form class="dx-auth-card" id="dx-pw-form">
            ${authBullHeader}
            ${authTabs()}
            <h2 class="dx-auth-title">Sign In to DHANVIX</h2>
            <p class="dx-auth-sub">${deviceTrusted ? "Enter your email and password. Use this to switch to a different account." : "Enter your email and password. On this device, future unlocks will use your 4-digit PIN."}</p>
            <div class="dx-auth-field"><label for="auth-login-email">Email</label><input id="auth-login-email" type="email" required autocomplete="email" placeholder="you@example.com" value="" /></div>
            <div class="dx-auth-field"><label for="auth-login-pw">Password</label><input id="auth-login-pw" type="password" required autocomplete="current-password" /></div>
            <div class="dx-auth-err" id="dx-auth-err"></div>
            <button type="submit" class="dx-auth-btn" id="dx-auth-submit">Sign In</button>
            ${deviceTrusted ? `<button type="button" class="dx-auth-link" id="dx-use-pin-btn">Back to 4-Digit PIN</button>` : ""}
          </form>`;
        document.getElementById("dx-use-pin-btn")?.addEventListener("click", () => { usePasswordFallback = false; draw(); });
        document.getElementById("dx-pw-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const errEl = document.getElementById("dx-auth-err");
          const btn = document.getElementById("dx-auth-submit");
          const email = document.getElementById("auth-login-email").value.trim();
          const password = document.getElementById("auth-login-pw").value;
          btn.disabled = true; errEl.textContent = "";
          try {
            const r = await fetch("/api/auth/login-password", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ email, password }),
            });
            const data = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
            startDashboard();
            showToast("Device verified — future unlocks use 4-digit PIN", "pos");
          } catch (err) {
            errEl.textContent = err.message;
          } finally { btn.disabled = false; }
        });
      }
      gate.querySelectorAll("[data-auth-tab]").forEach((tab) => {
        tab.addEventListener("click", () => { authMode = tab.dataset.authTab; draw(); });
      });
    };
    draw();
  }

  document.getElementById("hdr-lock-btn")?.addEventListener("click", async () => {
    try { await fetch("/api/auth/logout", { method: "POST" }); } catch (_) {}
    try {
      const r = await fetch("/api/auth/status", { cache: "no-store" });
      const st = await r.json();
      renderAuthGate(st);
    } catch (_) {
      renderAuthGate({ registered: true, authenticated: false });
    }
  });

  fetch("/api/auth/status", { cache: "no-store" })
    .then((r) => r.json())
    .then((st) => (st?.authenticated ? startDashboard() : renderAuthGate(st)))
    .catch(() => startDashboard());
}

boot();
