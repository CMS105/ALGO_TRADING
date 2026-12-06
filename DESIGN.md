# Design System: DHANVIX Gen-Z Cockpit

Modern Gen-Z Indian NSE cash-equity intraday decision-support platform (`DHANVIX by CMS`) built on a warm obsidian-and-gold dark fintech foundation with rounded bento hierarchy (`12px–16px` cards, `8px` buttons and tabs), approachable micro-copy, scannable visual confidence bars, and tabular mono telemetry (`09:15–15:30 IST`).

## 1. Visual Theme & Atmosphere

Confident, high-clarity modern neo-fintech terminal designed for young Indian cash-equity traders who value zero-clutter decisions over noisy legacy broker screens. Deep Obsidian (`#050406`) backdrop pairs with Deep Charcoal (`#110906`) bento modules, Elevated Espresso (`#1A100A`) interactive inner wells, subtle Warm Bronze hairlines (`#302014`), selective Metallic Gold (`#E38B18`) action focal points, and readable Daylight Ivory (`#FAF7F2`) light mode parity.

## 2. Color Palette & Roles

### Primary Foundation
- **Obsidian Black (`#050406`)**: Primary canvas backdrop and chart plot background (`#FAF7F2` in Light mode).
- **Sidebar Espresso (`#0B0908`)**: Slim sticky header, navigation drawer, and bottom mobile bar (`#F3EDE2` in Light mode).
- **Deep Charcoal (`#110906`)**: Bento card surface (`#FFFFFF` in Light mode).
- **Elevated Surface (`#1A100A`)**: Inner numeric wells, inputs, segmented controls, and hover fill (`#EFE7DA` in Light mode).
- **Bronze Hairline (`#302014`)**: Restrained 1px structural card and button borders (`#DDD0BE` in Light mode).

### Accent & Interactive
- **Metallic Gold (`#E38B18`)**: Primary action CTAs, active nav highlights, rank accents, and analytical series (`#C2710C` in Light mode).
- **Rich Bronze (`#A55B11`)**: Subtle border accents and pressed CTA borders.
- **Champagne Gold (`#FCE38E`)**: High-emphasis highlights, active indicators, and dark-mode gold labels (`#8F4A09` in Light mode).

### Typography & Text Hierarchy
- **Platinum White (`#EFEDE6`)**: Primary headings, wordmark, ticker symbols, and key numeric values (`#1A120B` in Light mode).
- **Warm Sand (`#A69B8D`)**: Secondary body explanations, subtitles, and neutral data (`#4E4237` in Light mode).
- **Muted Umber (`#8E8275`)**: Timestamps, captions, and table column headers (`#65594D` in Light mode).

### Functional Market States
- **Signal Emerald (`#16A36A`)**: Long setups, positive returns, target levels, and open market indicators.
- **Alert Crimson (`#E05252`)**: Short setups, negative changes, stop-loss levels, and risk veto alerts.

## 3. Typography Rules

- **Bricolage Grotesque**: Expressive, modern display headers (`DHANVIX` wordmark at `20px` `600`, `h1` titles at `28px–36px` `600` weight, `-0.02em` tracking; setup ticker symbols at `20px` `600`).
- **DM Sans**: Crisp modern interface sans-serif (`14px` base body copy, `1.55` line-height, `500–600` button/nav weight, sentence case across headers and tabs).
- **JetBrains Mono**: Tabular monospace numerals (`tabular-nums`) for prices (`₹1,341.60`), percentage changes, R:R ratios, countdown timers, and chart axes (`12px–14px` `500–600` weight).

## 4. Component Stylings

- **Bento Cards & Inner Wells**: `12px–16px` (`--r-md` / `--r-lg`) rounded bento cards on `#110906` with `1px solid #302014` border and `20px–28px` internal breathing room; inner price/SL/target wells use `8px` (`--r-sm`) radius on `#1A100A`.
- **Buttons, Tabs & Chips**: `8px` rounded-rectangle geometry (`ROUND_EIGHT` nested inside `ROUND_TWELVE` bento cards); primary CTAs use solid Metallic Gold `#E38B18` with `#050406` ink and calm `#EE9B2B` hover shift (no glowing halos or neon sweeps).
- **Visual Micro-Widgets**: Inline AI confidence meters / progress bars inside top setup cards, clean Lucide 1.5px stroke icons in navigation, and slide-in drawer (`280px–300px`).
- **Inputs & Dropdowns**: `40px–44px` height, `8px` radius, `#1A100A` inset surface with `#E38B18` focus border.

## 5. Layout Principles

- **Desktop Viewport (`1280px–1440px`)**: `58px` optional icon rail + centered fluid bento workspace (`max-width: 1260px`) anchored by golden-ratio `1fr : 1.618fr` desktop splits and a 4-stat KPI bento strip (`min-height` matched).
- **Mobile First (`360px+`)**: Sticky compact header (`hamburger + bull emblem + DHANVIX wordmark | theme switch + live status + clock`), single-column stacked bento cards, and persistent 5-tab mobile bottom dock (`Home`, `Signals`, `Chart`, `Planner`, `More`).

## 6. Design System Notes for Stitch Generation

- **Atmosphere keywords**: Modern Gen-Z Indian neo-fintech bento UI, confident and approachable, Obsidian `#050406` canvas, Deep Charcoal `#110906` 12px bento cards, Metallic Gold `#E38B18` 8px primary buttons, Champagne `#FCE38E`, Emerald `#16A36A` / Crimson `#E05252` market semantics.
- **Component prompts**:
  1. Gen-Z Indian NSE cash-equity intraday decision dashboard with slim header, 4 bento session KPI tiles, Top 3 Setup bento cards featuring inline confidence progress meters, Long/Short semantic chips, Entry/SL/Target grid, and conversational "Why this trade?" summaries.
  2. Interactive candlestick & SMC pro-chart workspace with 61.8% chart stage, draggable glass-free overlay dock, AI conviction bars, and mobile sticky trade validation sheet.
