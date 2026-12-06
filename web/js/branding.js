/**
 * web/js/branding.js
 * Official DHANVIX BY CMS identity assets, Indian numeric formatting,
 * plain-English jargon glossary, and dynamic pipeline helpers.
 */

export const APP_VERSION = "2.5.0-dhanvix";

/** Inline bespoke SVG DHANVIX Golden Bull Emblem matching official #050406 / #E38B18 / #FCE38E palette */
export const DHANVIX_BULL_SVG = `
<svg viewBox="0 0 40 40" width="32" height="32" fill="none" aria-hidden="true" class="dx-bull-logo">
  <defs>
    <linearGradient id="dxGoldGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#A55B11"/>
      <stop offset="45%" stop-color="#E38B18"/>
      <stop offset="80%" stop-color="#F7BD41"/>
      <stop offset="100%" stop-color="#FCE38E"/>
    </linearGradient>
  </defs>
  <rect x="1.5" y="1.5" width="37" height="37" rx="9" fill="#110906" stroke="url(#dxGoldGrad)" stroke-width="1.6"/>
  <path d="M9 14C9.5 10.2 13 8 15.5 8.5C13.5 10.6 13.6 13 15.2 14.5L20 13.4L24.8 14.5C26.4 13 26.5 10.6 24.5 8.5C27 8 30.5 10.2 31 14C29.4 15.6 27.8 16.5 26 17L24.5 25L20 31.5L15.5 25L14 17C12.2 16.5 10.6 15.6 9 14Z" fill="url(#dxGoldGrad)"/>
  <path d="M16.3 20.2L18.6 21.3L16.7 22.4Z" fill="#050406"/>
  <path d="M23.7 20.2L21.4 21.3L23.3 22.4Z" fill="#050406"/>
  <path d="M17.5 27.2H22.5" stroke="#050406" stroke-width="1.5" stroke-linecap="round"/>
</svg>`;

export function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

/** Format Indian Rupee numbers consistently (₹1,00,000 or ₹1,234.50) */
export function fmtINR(v, signed = false, decimals = 2) {
  const num = Number(v || 0);
  if (Number.isNaN(num)) return "₹0";
  const prefix = signed && num > 0 ? "+" : num < 0 ? "-" : "";
  const formatted = Math.abs(num).toLocaleString("en-IN", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  return `${prefix}₹${formatted}`;
}

export function fmtCompactINR(v) {
  return fmtINR(v, false, 0);
}

export function fmtPct(v) {
  const num = Number(v || 0);
  if (Number.isNaN(num)) return "0.00%";
  return `${num >= 0 ? "+" : ""}${num.toFixed(2)}%`;
}

/** Plain-English glossary shown in Beginner/Pro (i) tooltips */
export const JARGON_GLOSSARY = {
  VWAP: "Volume Weighted Average Price — institutional fair-value anchor. Prices above VWAP reflect buyer control.",
  ATR: "Average True Range — measures a stock's typical intraday price swing for placing realistic stop-losses.",
  RelVol: "Relative Volume — today's trading volume compared to its 20-day average. Above 1.5x shows unusual interest.",
  SMC: "Smart Money Concepts — Order Blocks (OB), Fair Value Gaps (FVG), and structure breaks (BOS/CHoCH).",
  ORB: "Opening Range Breakout — high/low established during the first 15 minutes (09:15–09:30 IST).",
  "POC/VA": "Point of Control & Value Area — the price level with highest traded volume and the 70% value zone.",
  CPR: "Central Pivot Range — key intraday support/resistance band computed from yesterday's high, low, and close.",
  "R:R": "Risk-to-Reward Ratio — potential profit to Target 1 vs risk to Stop Loss. Setups enforce at least 1:2.",
  Confluence: "Signal Agreement — count of independent analytical agents (Technical, SMC, Pattern, News, Risk, AI/ML) aligned in one direction.",
  MIS: "Margin Intraday Square-off — broker intraday leverage (up to 5X). Amplifies both profits and losses; positions auto-close before market close.",
  "MA 20/200": "20-bar vs 200-bar Moving Average. Validated ONLY when moving in a smooth slanting or horizontal posture (steep spikes excluded).",
  "Fib 0.618": "Fibonacci Golden Ratio retracement level where pullbacks frequently stall before resuming the primary trend.",
};

export function infoTip(term) {
  const key = esc(term);
  return `<button type="button" class="dx-info-btn" data-jargon="${key}" aria-label="Explain ${key}" title="Tap for plain-English explanation">i</button>`;
}

/** Dynamically compute active agent count from backend payload rather than hardcoding 8 or 9 */
export function getDynamicAgentCount(state) {
  const dir = Array.isArray(state?.agents_directory) ? state.agents_directory : [];
  if (dir.length) return dir.length;
  const st = Array.isArray(state?.agent_status) ? state.agent_status : [];
  return st.length || 0;
}

/** Build human-readable plain-English explanation for any setup / trade pick */
export function buildPlainEnglishWhy(pick, analysis = null) {
  const agree = pick?.agreeing_factors ?? analysis?.decision?.agreeing_factors ?? 0;
  const setup = String(pick?.setup || analysis?.decision?.strategy || "intraday setup").replace(/[▲▼]/g, "").trim();
  const dir = String(pick?.direction || analysis?.decision?.candidate_direction || "LONG").toUpperCase();
  const rv = pick?.vol_surge ?? analysis?.indicators?.rel_volume;
  const ltp = pick?.ltp ?? analysis?.indicators?.ltp;
  const vwap = analysis?.indicators?.vwap;
  const mlProb = pick?.ml_prob ?? (analysis?.aiml?.ml_direction ? Math.max(analysis.aiml.ml_bull_prob || 50, analysis.aiml.ml_bear_prob || 50) : null);
  const parts = [];

  if (agree > 0) parts.push(`${agree} of 6 factors agree (${dir})`);
  else parts.push(`${dir} bias via ${setup}`);

  if (vwap && ltp) {
    parts.push(Number(ltp) >= Number(vwap) ? "trading above VWAP" : "trading below VWAP");
  }
  if (rv && Number(rv) >= 1.2) {
    parts.push(`volume ${Number(rv).toFixed(1)}x average`);
  }
  if (pick?.news_hits > 0 && pick?.catalyst) {
    parts.push(`news catalyst: "${String(pick.catalyst).slice(0, 65)}"`);
  }
  if (mlProb) {
    parts.push(`5m AI probability ${mlProb}%`);
  }
  return parts.join("; ") + ".";
}
