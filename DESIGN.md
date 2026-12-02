# Design System: NSE-QUANT Obsidian Gold Cockpit

High-density NSE cash-equity intraday multi-agent trading terminal inspired by institutional command terminals (`OpenTerminalUI`, `OpenBB Workspace`) with a zero-blue obsidian/carbon surface stack and Brushed Bullion Gold interactive hierarchy.

## 1. Visual Theme & Atmosphere

Dark institutional quant workstation (`#0B0B0B` obsidian canvas with `#121212` chrome, `#1A1A1A` cards, and `#262626` elevated surfaces). Zero-blue warm neutral temperature engineered to reduce eye strain during continuous NSE market hours (`09:15–15:30 IST`), paired with crisp `1px` `#383838` structural hairlines, tabular monospace precision telemetry, and restrained Brushed Bullion Gold (`#D4AF37` / `#FFD700`) focal highlights over a live 3D WebGL Watchlist Topology canvas.

## 2. Color Palette & Roles

### Primary Foundation
- **Obsidian Void (`#0B0B0B` / `--background`)**: Deepest viewport backdrop and recessed chart plot ground.
- **Carbon Chrome (`#121212` / `--sidebar`)**: Top bar, ticker strip, persistent risk banner, agent status strip, and footer chrome.
- **Elevated Card (`#1A1A1A` / `--card`)**: Bento modules, data tables, scanner panels, and intraday chart container.
- **Charcoal Surface (`#262626` / `--surface`)**: Control hover fills, progress/range tracks, and secondary recessed wells.
- **Structural Graphite (`#383838` / `--border`)**: Crisp `1px` card borders, table dividers, and input frames.

### Accent & Interactive
- **Brushed Bullion Gold (`#D4AF37` / `--primary`)**: Card titles, primary interactive borders, active symbol pills, 3D geodesic shell wireframe, VWAP/EMA9 lines, and quick qty chips.
- **Gold Glow (`#FFD700` / `--gold-glow`)**: Active view indicators, active 3D target ring, VWAP emphasis, and active tab highlights.

### Typography & Text Hierarchy
- **Ivory Ink (`#F5F5F5` / `--text-primary`)**: Primary numeric figures, prices, active headings, and table symbols.
- **Ash Muted (`#A3A3A3` / `--text-secondary`)**: Field labels, secondary descriptions, axes, timestamps, and metadata.
- **Dim Graphite (`#6E6E6E` / `--text-muted`)**: Inactive legacy tab text and disabled states.

### Functional States
- **Bullish Emerald (`#10B981` / `--green`)**: Long signals, bullish candlesticks, profit P&L, approved status, and Paper Buy action.
- **Bearish Crimson (`#F43F5E` / `--red`)**: Short signals, bearish candlesticks, stop-loss levels, Risk Agent veto lock, and Paper Sell action.
- **Warning Amber (`#F59E0B` / `--amber`)**: Paper simulation badge, Supertrend line, caution states, and collapsed experimental derivatives warning bar.
- **Amethyst (`#C084FC` / `--violet`)**: Secondary EMA-21 moving average and bearish FVG chart differentiation.

## 3. Typography Rules

- **Inter (`--font-ui`)**: Structural panel titles (`9.5px`, `700` weight, `0.08em` tracking), brand header (`12.5px`, `800` weight), news headlines (`9.5px`, `700` weight, `1.35` line-height), risk status notes, and disclaimer footer.
- **JetBrains Mono (`--font-mono`, `tabular-nums`)**: All price telemetry, P&L hero figures (`20px`, `800` weight), top KPI readouts (`11.5px`, `800` weight), order ticket inputs, 8-agent status chips (`8.5px`), and scanner table cells (`9.5px`–`10px`).

## 4. Component Stylings

- **Top Command Bar & Navigation Tabs**: Full-width `#121212` bar with metallic Brushed Gold `NSE` badge (`#0B0B0B` label text), pill-grouped view tabs (`4px` outer radius, `#D4AF37`–`#FFD700` active wash with `rgba(255, 215, 0, 0.52)` inset border), quick symbol selector (`RELIANCE`, `TCS`, `HDFCBANK`, `BEL`, `HAL`, `TATASTEEL`), inline ticker search form, and KPI strip.
- **Persistent Risk Veto Banner**: Full-width `#161616` strip anchored with a `3px` left accent bar (`#D4AF37` normal, `#F59E0B` caution, `#F43F5E` veto/locked) summarizing daily trades (`X/3`), daily loss cap, and live Risk Agent gate reasons.
- **Cards & Panels**: `linear-gradient(180deg, rgba(26, 26, 26, 0.96), rgba(18, 18, 18, 0.99))`, `1px` `#383838` border (`rgba(212, 175, 55, 0.34)` on hover), `6px` corner radius (`--r-4`), subtle top specular inset highlight, and compact `5px–8px` internal padding.
- **3D Watchlist Topology Hero**: Two-column spanning WebGL viewport (`radial-gradient` `#1D180F` -> `#0B0B0B`) framed by `rgba(212, 175, 55, 0.44)` hairline glow, rendering Relative Volume × % Change × ATR bars, Gold geodesic dome, concentric radar reticle, and live Bezier signal filaments.
- **Order Desk & Scanner Controls**: `#0F0F0F` inputs with `#383838` border, sticky `#1A1A1A` table header with `rgba(212, 175, 55, 0.25)` underline, and Emerald/Crimson split execution toggles (`SIMULATED` badge honesty enforced across all simulated figures).

## 5. Layout Principles

- **Desktop Viewport (`1280×800+`)**: Full-height flex cockpit with top header bar, persistent risk banner, scrolling live news ticker, bento grid (`1.08fr 1.12fr 1.12fr` across 3 rows for Paper Equity + Confluence + Risk Budget, 3D Watchlist Topology, Watchlist Feed, and Quick Strategy Scoreboard), 8-agent status strip (`repeat(8, minmax(0, 1fr))`), and `"Decision-support only. Not financial advice."` disclaimer footer.
- **Secondary Views**: Tab-switched Chart/SMC Workstation, Next-Day Planner + Order Desk + Live RSS News, Backtest + Signal Journal + Telegram/WhatsApp Dispatch, and collapsed Experimental Derivatives (`EXP (DERIV · SIM)` off by default).
- **Responsive Mobile (`<= 900px`)**: Single-column scroll stack with `4`-column / `2`-column agent grid wrap and fixed `5`-tab bottom navigation bar (`#1A1A1A` surface with Gold `#FFD700` active tab indicator).

## 6. Design System Notes for Stitch Generation

- **Atmosphere keywords**: Obsidian carbon cockpit, zero blue backgrounds, Brushed Bullion Gold (`#D4AF37`, `#FFD700`) structural glow, `#0B0B0B`/`#121212`/`#1A1A1A`/`#262626` charcoal hierarchy, `#383838` crisp hairline borders, institutional Indian equities terminal (`NSE-QUANT`).
- **Component prompts**:
  1. Multi-panel NSE cash-equity intraday dashboard on `#0B0B0B` obsidian ground with `#1A1A1A` cards bordered in `1px` `#383838`, gold `#D4AF37` section headers, persistent top Risk Agent veto bar, and central 3D Watchlist Topology cylinder field with Emerald `#10B981` and Crimson `#F43F5E` telemetry pillars connected by glowing gold Bezier filaments.
  2. Technical + Smart Money Concepts (SMC) intraday candlestick chart workstation on `#0E0E0E` plot canvas displaying Gold `#FFD700` VWAP, EMA overlays, Emerald/Crimson Order Blocks & Fair Value Gaps, Volume Profile POC histogram, and tabular confluence breakdown cards.
