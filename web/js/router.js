/**
 * web/js/router.js
 * Hash-based router (#/home, #/signals, etc.), accessible slide-in drawer with focus trap,
 * optional desktop collapsible rail, and mobile bottom bar navigation.
 */

export const NAV_GROUPS = [
  {
    group: "TRADE",
    items: [
      { id: "home", path: "#/home", label: "Home / Top Picks", short: "Home", icon: "◆" },
      { id: "signals", path: "#/signals", label: "Signals", short: "Signals", icon: "⚡" },
      { id: "pro-chart", path: "#/pro-chart", label: "Pro Chart", short: "Chart", icon: "📈" },
      { id: "smc-chart", path: "#/smc-chart", label: "SMC Chart", short: "SMC", icon: "⌖" },
      { id: "technical", path: "#/technical", label: "Technical", short: "Tech", icon: "∿" },
      { id: "cockpit-3d", path: "#/cockpit-3d", label: "3D Cockpit", short: "3D", icon: "◈" },
    ],
  },
  {
    group: "PLAN",
    items: [
      { id: "planner", path: "#/planner", label: "Next-Day Planner", short: "Planner", icon: "⚑" },
      { id: "scanner", path: "#/scanner", label: "All-NSE Scanner", short: "Scanner", icon: "⌕" },
      { id: "heatmap", path: "#/heatmap", label: "Heatmap", short: "Heat", icon: "▦" },
      { id: "risk-desk", path: "#/risk-desk", label: "Risk Desk", short: "Risk", icon: "⚖" },
    ],
  },
  {
    group: "INTELLIGENCE",
    items: [
      { id: "news", path: "#/news", label: "News Agent", short: "News", icon: "▤" },
      { id: "assistant", path: "#/assistant", label: "AI Assistant", short: "AI", icon: "✦" },
    ],
  },
  {
    group: "PERFORMANCE",
    items: [
      { id: "backtest", path: "#/backtest", label: "Backtest / Scoreboard", short: "Backtest", icon: "◷" },
      { id: "journal", path: "#/journal", label: "Journal", short: "Journal", icon: "≣" },
    ],
  },
  {
    group: "SYSTEM",
    items: [
      { id: "agents", path: "#/agents", label: "Agents", short: "Agents", icon: "⚙" },
      { id: "logs", path: "#/logs", label: "Audit Logs", short: "Logs", icon: "⌘" },
      { id: "alerts", path: "#/alerts", label: "Alerts", short: "Alerts", icon: "◔" },
      { id: "settings", path: "#/settings", label: "Settings", short: "Settings", icon: "☰" },
      { id: "about", path: "#/about", label: "About / Disclaimer", short: "About", icon: "ⓘ" },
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
