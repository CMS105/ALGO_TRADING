/**
 * web/js/router.js
 * Hash-based router (#/home, #/signals, etc.), accessible slide-in drawer with focus trap,
 * optional desktop collapsible rail, and mobile bottom bar navigation.
 */

function svgIcon(body) {
  return `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

export const ROUTE_ICONS = {
  home: svgIcon(`<path d="M3 9.5 12 3l9 6.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1V9.5z"/>`),
  "live-opportunities": svgIcon(`<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>`),
  signals: svgIcon(`<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>`),
  "pro-chart": svgIcon(`<path d="M6 3v18M12 3v18M18 3v18"/><rect x="4" y="7" width="4" height="8" fill="currentColor" fill-opacity="0.22"/><rect x="10" y="10" width="4" height="6" fill="currentColor" fill-opacity="0.22"/><rect x="16" y="5" width="4" height="8" fill="currentColor" fill-opacity="0.22"/>`),
  "smc-chart": svgIcon(`<polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 12 12 17 22 12"/><polyline points="2 17 12 22 22 17"/>`),
  technical: svgIcon(`<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>`),
  "cockpit-3d": svgIcon(`<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/>`),
  planner: svgIcon(`<rect x="3" y="4" width="18" height="18" rx="1"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/><path d="M8 15h4M15 15h1"/>`),
  scanner: svgIcon(`<circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>`),
  heatmap: svgIcon(`<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="14" y="14" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/>`),
  "risk-desk": svgIcon(`<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><polyline points="9 12 11 14 15 10"/>`),
  news: svgIcon(`<path d="M4 22h16a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2H8a2 2 0 0 0-2 2v16a2 2 0 0 1-2 2Zm0 0a2 2 0 0 1-2-2v-9c0-1.1.9-2 2-2h2"/><path d="M10 6h8M10 10h8M10 14h4"/>`),
  assistant: svgIcon(`<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/><path d="M5 3v4M3 5h4M19 17v4M17 19h4"/>`),
  backtest: svgIcon(`<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><polyline points="12 7 12 12 15 14"/>`),
  "paper-trading": svgIcon(`<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M6 14l4-4 3 3 5-5"/><path d="M15 8h3v3"/>`),
  "ema-crossovers": svgIcon(`<path d="M3 17l6-6 4 4 8-8"/><path d="M17 7h4v4"/>`),
  "predictive-analytics": svgIcon(`<path d="M3 18l5-5 4 3 5-7"/><path d="M17 9l4-3" stroke-dasharray="2 2"/><path d="M17 13l4 2" stroke-dasharray="2 2"/><circle cx="17" cy="9" r="1.5"/>`),
  "prediction-performance": svgIcon(`<path d="M12 20V10"/><path d="M18 20V4"/><path d="M6 20v-4"/>`),
  "ai-daily-reports": svgIcon(`<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/>`),
  "broker-integration": svgIcon(`<path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/>`),
  journal: svgIcon(`<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/><line x1="8" y1="7" x2="16" y2="7"/><line x1="8" y1="11" x2="14" y2="11"/>`),
  agents: svgIcon(`<rect x="4" y="4" width="16" height="16" rx="1"/><rect x="9" y="9" width="6" height="6"/><path d="M9 1v3M15 1v3M9 20v3M15 20v3M20 9h3M20 14h3M1 9h3M1 14h3"/>`),
  logs: svgIcon(`<polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/>`),
  alerts: svgIcon(`<path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>`),
  settings: svgIcon(`<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>`),
  about: svgIcon(`<circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>`),
};

export const NAV_GROUPS = [
  {
    group: "Trade",
    items: [
      { id: "home", path: "#/home", label: "Home / Top Picks", short: "Home", icon: ROUTE_ICONS.home },
      { id: "live-opportunities", path: "#/live-opportunities", label: "Live Opportunities", short: "Live Opps", icon: ROUTE_ICONS["live-opportunities"] },
      { id: "signals", path: "#/signals", label: "Signals", short: "Signals", icon: ROUTE_ICONS.signals },
      { id: "pro-chart", path: "#/pro-chart", label: "Pro Chart", short: "Chart", icon: ROUTE_ICONS["pro-chart"] },
      { id: "smc-chart", path: "#/smc-chart", label: "SMC Chart", short: "SMC", icon: ROUTE_ICONS["smc-chart"] },
      { id: "technical", path: "#/technical", label: "Technical", short: "Tech", icon: ROUTE_ICONS.technical },
      { id: "cockpit-3d", path: "#/cockpit-3d", label: "3D Cockpit", short: "3D", icon: ROUTE_ICONS["cockpit-3d"] },
    ],
  },
  {
    group: "Plan",
    items: [
      { id: "planner", path: "#/planner", label: "Next-Day Planner", short: "Planner", icon: ROUTE_ICONS.planner },
      { id: "scanner", path: "#/scanner", label: "All-NSE Scanner", short: "Scanner", icon: ROUTE_ICONS.scanner },
      { id: "heatmap", path: "#/heatmap", label: "Heatmap", short: "Heat", icon: ROUTE_ICONS.heatmap },
      { id: "risk-desk", path: "#/risk-desk", label: "Risk Desk", short: "Risk", icon: ROUTE_ICONS["risk-desk"] },
    ],
  },
  {
    group: "Intelligence",
    items: [
      { id: "ai-model", path: "#/ai-model", label: "AI Model (Shadow)", short: "AI Model", icon: ROUTE_ICONS.assistant },
      { id: "predictive-analytics", path: "#/predictive-analytics", label: "Predictive Analytics", short: "Predict", icon: ROUTE_ICONS["predictive-analytics"] },
      { id: "news", path: "#/news", label: "News Agent", short: "News", icon: ROUTE_ICONS.news },
      { id: "assistant", path: "#/assistant", label: "AI Assistant", short: "AI", icon: ROUTE_ICONS.assistant },
      { id: "ema-crossovers", path: "#/ema-crossovers", label: "EMA 20/200 Crossovers", short: "EMA", icon: ROUTE_ICONS["ema-crossovers"] },
      { id: "ai-daily-reports", path: "#/ai-daily-reports", label: "AI Daily Reports", short: "Reports", icon: ROUTE_ICONS["ai-daily-reports"] },
    ],
  },
  {
    group: "Performance",
    items: [
      { id: "paper-trading", path: "#/paper-trading", label: "Paper Trading", short: "Paper", icon: ROUTE_ICONS["paper-trading"] },
      { id: "prediction-performance", path: "#/prediction-performance", label: "Prediction Accuracy", short: "Pred Acc", icon: ROUTE_ICONS["prediction-performance"] },
      { id: "backtest", path: "#/backtest", label: "Backtest / Scoreboard", short: "Backtest", icon: ROUTE_ICONS.backtest },
      { id: "journal", path: "#/journal", label: "Journal", short: "Journal", icon: ROUTE_ICONS.journal },
    ],
  },
  {
    group: "System",
    items: [
      { id: "agents", path: "#/agents", label: "Agents", short: "Agents", icon: ROUTE_ICONS.agents },
      { id: "logs", path: "#/logs", label: "Audit Logs", short: "Logs", icon: ROUTE_ICONS.logs },
      { id: "alerts", path: "#/alerts", label: "Alerts", short: "Alerts", icon: ROUTE_ICONS.alerts },
      { id: "broker-integration", path: "#/broker-integration", label: "Broker Integration", short: "Broker", icon: ROUTE_ICONS["broker-integration"] },
      { id: "settings", path: "#/settings", label: "Settings", short: "Settings", icon: ROUTE_ICONS.settings },
      { id: "about", path: "#/about", label: "About / Disclaimer", short: "About", icon: ROUTE_ICONS.about },
    ],
  },
];

export const ALL_ROUTES = NAV_GROUPS.flatMap((g) => g.items);

export class DhanvixRouter {
  constructor({ onRouteChange }) {
    this.onRouteChange = onRouteChange;
    this.currentId = "home";
    this.activeLifecycle = null;
    this.drawerOpen = false;
    this._lastTrigger = null;
  }

  resolveHash(hashStr = window.location.hash) {
    const clean = String(hashStr || "").replace(/^#\/?/, "").split("?")[0].trim().toLowerCase();
    const match = ALL_ROUTES.find((r) => r.id === clean);
    return match ? match.id : "home";
  }

  navigate(routeId) {
    const target = ALL_ROUTES.some((r) => r.id === routeId) ? routeId : "home";
    const nextHash = `#/${target}`;
    if (window.location.hash !== nextHash) {
      window.location.hash = nextHash;
    } else {
      this._activate(target);
    }
    this.closeDrawer();
  }

  start() {
    window.addEventListener("hashchange", () => this._activate(this.resolveHash()));
    const initId = this.resolveHash();
    if (!window.location.hash || window.location.hash === "#") {
      history.replaceState(null, "", `#/${initId}`);
    }
    this._activate(initId);
  }

  async _activate(routeId) {
    if (this.activeLifecycle?.unmount) {
      try {
        this.activeLifecycle.unmount();
      } catch (err) {
        console.warn("Route unmount warning:", err);
      }
      this.activeLifecycle = null;
    }
    this.currentId = routeId;
    this._highlightNav(routeId);
    try {
      this.activeLifecycle = await this.onRouteChange(routeId);
    } catch (err) {
      console.error("Route mount error:", err);
    }
  }

  _highlightNav(routeId) {
    document.querySelectorAll("[data-route-id]").forEach((el) => {
      const on = el.dataset.routeId === routeId;
      el.classList.toggle("active", on);
      el.setAttribute("aria-current", on ? "page" : "false");
    });
    // Highlight mobile "More" when active route isn't one of the 4 pinned tabs
    const pinned = new Set(["home", "signals", "pro-chart", "planner"]);
    const moreBtn = document.getElementById("mob-btn-more");
    if (moreBtn) moreBtn.classList.toggle("active", !pinned.has(routeId));
  }

  bindDrawerControls() {
    const drawer = document.getElementById("nav-drawer");
    const backdrop = document.getElementById("nav-backdrop");
    const btnOpen = document.getElementById("btn-hamburger");
    const btnClose = document.getElementById("btn-drawer-close");

    btnOpen?.addEventListener("click", () => (this.drawerOpen ? this.closeDrawer() : this.openDrawer(btnOpen)));
    btnClose?.addEventListener("click", () => this.closeDrawer());
    backdrop?.addEventListener("click", () => this.closeDrawer());

    document.addEventListener("keydown", (e) => {
      if (!this.drawerOpen) return;
      if (e.key === "Escape") {
        e.preventDefault();
        this.closeDrawer();
        return;
      }
      if (e.key === "Tab" && drawer) {
        const focusables = [...drawer.querySelectorAll('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])')];
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    });
  }

  openDrawer(triggerEl = null) {
    const drawer = document.getElementById("nav-drawer");
    const backdrop = document.getElementById("nav-backdrop");
    const btnOpen = document.getElementById("btn-hamburger");
    if (!drawer || !backdrop) return;
    this._lastTrigger = triggerEl || btnOpen || document.activeElement;
    this.drawerOpen = true;
    drawer.classList.add("open");
    drawer.setAttribute("aria-hidden", "false");
    backdrop.classList.remove("hidden");
    requestAnimationFrame(() => backdrop.classList.add("open"));
    btnOpen?.setAttribute("aria-expanded", "true");
    setTimeout(() => document.getElementById("btn-drawer-close")?.focus(), 40);
  }

  closeDrawer() {
    if (!this.drawerOpen) return;
    const drawer = document.getElementById("nav-drawer");
    const backdrop = document.getElementById("nav-backdrop");
    const btnOpen = document.getElementById("btn-hamburger");
    this.drawerOpen = false;
    drawer?.classList.remove("open");
    drawer?.setAttribute("aria-hidden", "true");
    backdrop?.classList.remove("open");
    setTimeout(() => { if (!this.drawerOpen) backdrop?.classList.add("hidden"); }, 230);
    btnOpen?.setAttribute("aria-expanded", "false");
    const ret = this._lastTrigger && document.contains(this._lastTrigger) ? this._lastTrigger : btnOpen;
    ret?.focus?.();
  }
}
