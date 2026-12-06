# DHANVIX BY CMS — UX & Brand Architecture Changelog

All changes below are strictly front-end and UX refactors inside `web/`. Zero backend endpoints, FastAPI routes, SQLite schemas, quantitative agent pipelines, or Telegram/ntfy alert senders were altered (`web_server.py`, `engine/`, `agents/`, and `adapters/` remain untouched).

---

## 1. Old Section -> New Route Mapping

| Legacy Section / DOM Surface | New Destination & Behavior |
|---|---|
| Monolithic header + 15+ dense simultaneously rendered panels | Slim sticky header (`hamburger`, bull emblem + **DHANVIX BY CMS**, market status chip + IST clock) + slide-in navigation drawer + hash router |
| `CUSTOM WORKSPACE SLOT EMPTY · RESERVED` placeholder | Removed; replaced by focused route-based views |
| Confluence Queue / Market Signals (`#confl-table`) + Execution Ticket (`#exec-symbol`, `#exec-qty`, `#exec-submit`) + KPI Summary | `#/home` (default Top-3 actionable setups with plain-English "Why" summary, Market Status Strip, and tap-to-open Setup Detail Sheet) & `#/signals` |
| Interactive Pro Chart (`#pro-chart-panel`, `#pro-canvas`, indicator toggles) | `#/pro-chart` (expandable canvas with draggable/accessible Indicator Dock — bottom sheet on mobile — plus horizontal/slanting EMA 20/200 & Fibonacci controls) |
| Smart Money Chart & Market Profile (`#sec-smc`) | `#/smc-chart` (lazy canvas chart + Beginner jargon tooltips) |
| Technical Analysis Card (`#sec-tech`) | `#/technical` (regime, phase, MAs, trend transition context, confluence breakdown) |
| 3D Neural Vortex Cockpit (`#neural-stage`, `#three-root`) | `#/cockpit-3d` (lazy-loaded Three.js WebGL stage with Reset View, WebGL error fallback to 2D Table View, reduced-motion support, and full `dispose()` on route exit) + `/preview.html` |
| Next-Day Execution Planner (`#planner-body`, `#plan-refresh`) | `#/planner` (Top-5 high-R:R shortlist, gap risk re-check, card layout on small viewports) |
| All-NSE Equity Scanner (`#scanner-body`) | `#/scanner` (search, signal filter, responsive card-stack below 768px) |
| Universe Relative Strength Heatmap (`#heatmap-canvas`) | `#/heatmap` |
| Capital, Risk & Leverage Allocator (`#inp-capital`, `#inp-risk`, `#risk-decision-badge`) | `#/risk-desk` (Cash Equity 1X default; 5X MIS opt-in behind explicit leverage warning toggle) |
| Live News Agent (`#news-feed`) | `#/news` |
| Quantitative AI Assistant (`#assistant-panel`) | `#/assistant` route + always-accessible Floating AI Assistant FAB & modal sheet |
| Backtest & Strategy Scoreboard (`#bt-grid`, `#bt-canvas`) | `#/backtest` (hides misleading % win rate when sample size `N < 30`) |
| Trade Journal & Agent Accuracy (`#journal-body`, `#journal-accuracy`) | `#/journal` (sample-size `N >= 30` gating for accuracy readouts) |
| Pipeline Agents Directory | `#/agents` (live dynamic agent count badge & per-agent telemetry cards) |
| Live Telemetry Audit Stream (`#audit-logs`) | `#/logs` |
| Telegram & ntfy Alerts (`#sec-alerts`) | `#/alerts` (developer `.env` / SQLite hints collapsed inside `<details>` accordion) |
| Preferences & Theme Controls | `#/settings` (Dark Obsidian vs Light Ivory theme toggle, Beginner vs Pro toggle, Capital & Risk prefs) |
| Compliance & Documentation | `#/about` (SEBI cash-equity decision-support disclaimer, glossary overview, no auto-execution statement) |

---

## 2. Official DHANVIX Brand Identity & Design Tokens (`web/tokens.css`, `web/styles.css`, `web/js/branding.js`)
- Replaced legacy neon cyan palette across `index.html`, `tokens.css`, `styles.css`, `charts.js`, `neural_shell.js`, `preview.html`, and `preview.js`.
- Applied the official palette tokens:
  - Obsidian Black `#050406`, Deep Charcoal `#110906`, Dark Bronze `#301807`, Metallic Gold `#E38B18`, Rich Bronze `#A55B11`, Champagne Gold `#FCE38E`, Platinum White `#EFEDE6`.
  - Supporting UI surfaces: Sidebar `#0B0908`, Card `#110906`, Elevated `#1A100A`, Border `#302014`, Primary `#EFEDE6`, Secondary `#A69B8D`, Muted `#766B60` (`--text-muted: #8E8275` for AA body legibility), plus `[data-theme="light"]` Light Ivory theme.
  - Preserved strict semantic financial clarity: `#16A36A` positive, `#E05252` negative, `#E38B18` primary chart series, `#FCE38E` secondary series, `#A69B8D` neutral.
- Added crisp inline `DHANVIX_BULL_SVG` bull emblem in header, drawer, and onboarding.

---

## 3. Navigation, State & Performance (`web/index.html`, `web/app.js`, `web/js/router.js`, `web/js/store.js`, `web/js/ui.js`)
- Implemented accessible slide-in hamburger drawer (`role="dialog"`, focus trap, `ESC`/backdrop/route close, focus return to `#btn-hamburger`), desktop collapsible rail (`>= 1200px`), and 5-tab mobile bottom bar (`Home`, `Signals`, `Chart`, `Planner`, `More`).
- Hash-based routing (`#/home` through `#/about`) with lazy module imports (`views_trade.js`, `views_plan.js`, `views_system.js`) and deterministic `unmount()` lifecycle hooks so Three.js WebGL renderers, rAF loops, and intervals are cleanly disposed when switching tabs.
- Reactive `DhanvixStore` with:
  - `/healthz` cold-start detection (>3s wait banner + exponential backoff retries) so Render spin-ups never look broken.
  - Last-session `localStorage` snapshot cache (`dhanvix_last_snapshot_v1`) with "Cached · Last Updated" indicator when offline or booting, eliminating blank `"—"` states.
  - Page Visibility API pause/resume for polling timers when tabs are hidden.
- Added 3-step First-Visit Onboarding Modal requiring risk acknowledgement before first entry, Beginner vs Pro toggle with `(i)` plain-English jargon tooltips, Cash Equity 1X default with opt-in 5X MIS warning, and `N >= 30` win-rate gating.
