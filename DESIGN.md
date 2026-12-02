# Design System: NSE-QUANT 3D Neural Cockpit

Dark cyber-quant NSE cash-equity intraday multi-agent trading terminal preserving the original `NSE-QUANT // 3D NEURAL COCKPIT` aesthetic (`#03060c` void, `#0a1528` radial core, `#22d3ee` cyan telemetry accents, `#38bdf8` structural hairlines, and `JetBrains Mono` tabular precision).

## 1. Visual Theme & Atmosphere

High-density dark cybernetic mission-control cockpit (`#03060c`–`#07101f` deep space surfaces) with subtle electric-cyan atmospheric glow (`rgba(34, 211, 238, 0.35)` hero border and `rgba(56, 189, 248, 0.14)` panel hairlines). Monospaced tabular typography throughout for aligned prices, timestamps, indicators, and 8-agent statuses during active NSE cash market hours (`09:15–15:30 IST`).

## 2. Color Palette & Roles

### Primary Foundation
- **Deep Void (`#03060c` / `--bg-void`)**: Root viewport backdrop and `--bg-body-radial` (`#0a1528` -> `#03060c`) ambient halo.
- **Cockpit Chrome (`#050911` to `#07101f`)**: Top header bar gradient, ticker strip, table headers, and bottom disclaimer bar.
- **Panel Glass (`rgba(8, 14, 26, 0.96)` -> `rgba(4, 8, 15, 0.98)`)**: Card containers (`#060b14` solid, `#08101d` inner wells, `#091322` controls).
- **Hairline Frame (`rgba(56, 189, 248, 0.14)` / `--border-dim`)**: Crisp semi-translucent cyan-slate dividers and card edges (`rgba(34, 211, 238, 0.35)` on hero 3D panel).

### Accent & Interactive
- **Electric Cyan (`#22d3ee` / `--cyan`)**: Active tabs, active symbol pills, confluence highlights, ORB bounds, EMA-9 line, and radar inner reticle (`0x22d3ee`).
- **Sky Telemetry (`#38bdf8` / `--blue`)**: Geodesic 3D wireframe dome (`0x38bdf8`), topological ridge web, Supertrend line, and scrollbars.
- **Brand Badge Gradient (`linear-gradient(135deg, #0ea5e9, #2563eb)`)**: `NSE` brand badge fill with subtle glow.

### Typography & Text Hierarchy
- **Ice White (`#d8e6f8` / `#f8fafc` / `--text-main`)**: Primary figures, LTP prices, table values, and headings (`#f0f7ff`).
- **Sky Label (`#7dd3fc` / `#93c5fd`)**: Card titles and scrolling LIVE FEED ticker copy.
- **Slate Muted (`#5d7392` / `#3d506b`)**: Field labels, axes, timestamps, and collapsed tab text.

### Functional States
- **Signal Emerald (`#10f59d` / `--green`)**: Bullish setups, LONG candles, T1 target, approved status, Paper Buy button, and profit P&L.
- **Alert Crimson (`#ff3b5c` / `--red`)**: Bearish setups, SHORT candles, stop-loss line, Risk Agent veto lock, Paper Sell button, and live feed badge.
- **Warning Amber (`#ffb830` / `--amber`)**: VWAP overlay, Paper Simulation pill, POC highlights, active 3D target ring, and experimental warning strip.
- **Amethyst (`#a78bfa` / `--violet`)**: Secondary EMA-21 average and bearish FVG zone fill.

## 3. Typography Rules

- **JetBrains Mono (`'JetBrains Mono', 'Cascadia Mono', 'Fira Code', 'Consolas', monospace`, `tabular-nums`)**: Unified terminal font family across headers (`12.5px`, `800` weight), hero P&L (`20px`, `800` weight), KPIs (`11.5px`), card headers (`9.5px`, `0.09em` tracking), scanner tables (`9.5px`), and micro labels (`7.5px–8.5px`).

## 4. Component Stylings

- **Top Command Bar & View Switcher**: Full-width `#07101f`–`#050a14` bar with `NSE` cyan-blue gradient badge, bordered tab switcher (`4px` radius, `#22d3ee`–`#10f59d` active gradient wash), quick NSE symbol bar (`RELIANCE`, `TCS`, `HDFCBANK`, `BEL`, `HAL`, `TATASTEEL`), inline ticker lookup, KPI strip, and `PAPER · SIM` pulse indicator.
- **Persistent Risk Veto Banner**: `#08101d` banner with `3px` cyan left accent bar (`#ff3b5c` when locked, `#ffb830` when cautioned) enforcing Risk Agent limits (`1%` risk cap, max `3/day`, `<=2.5 ATR` anti-chasing, `<=10%` cost cap, `15:10 IST` square-off guard).
- **3D Watchlist Topology Hero**: Two-column WebGL scene (`#09172e` -> `#040811` -> `#02050a` radial backdrop) bordered in `rgba(34, 211, 238, 0.35)` plotting Relative Volume × % Change × ATR pillars, cyan geodesic dome, radar reticle, and Bezier filaments linking Signal/Paper Fills to 3D nodes.
- **Intraday Chart & Scanner Cards**: Crisp `3px–4px` sharp corners, sticky `#07101f` table headers, `#040912` inputs, and high-contrast Emerald/Crimson split paper execution buttons.

## 5. Layout Principles

- **Desktop Bento Cockpit (`100vh`)**: Three-column grid (`1.08fr 1.12fr 1.12fr`) across three rows (`118px minmax(0, 1fr) 136px`) housing Paper Wallet, Confluence, Planner Top 5, Technical/SMC micro-cards, Confluence Ticket & Paper Fills, 3D Watchlist Topology, Backtest Guard, Universe Heatmap, Agent Log Console, Journal Accuracy, 8-Agent Status Strip, and `"Decision-support only. Not financial advice."` footer.
- **Multi-View Tabs & Responsive Mobile (`<= 900px`)**: Switched views (`3D COCKPIT`, `TECH · SMC CHART`, `PLANNER · DESK · NEWS`, `BACKTEST · JOURNAL`, and collapsed `EXP (DERIV · SIM)`) stacking to single column on mobile with fixed 5-tab `.mobile-bottom-nav`.

## 6. Design System Notes for Stitch Generation

- **Atmosphere keywords**: Deep-space cyber cockpit, `#03060c` void, `#0a1528` radial core, electric cyan `#22d3ee` and sky `#38bdf8` wireframes, Emerald `#10f59d` / Crimson `#ff3b5c` signals, monospace `JetBrains Mono` telemetry.
- **Component prompts**:
  1. Multi-agent NSE cash-equity 3D trading cockpit on `#03060c` dark radial backdrop with `#07101f` top header, glowing `rgba(34, 211, 238, 0.35)` central Three.js topology orb connected via Bezier curves to Paper Fill rows.
  2. Intraday Smart Money Concepts (SMC) chart panel displaying candlesticks (`#10f59d`/`#ff3b5c`), amber VWAP (`#ffb830`), cyan ORB levels (`#22d3ee`), Volume Profile histogram, and confluence factor bars.
