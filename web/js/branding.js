/**
 * web/js/branding.js
 * Official DHANVIX identity assets, Indian numeric formatting,
 * plain-English jargon glossary, and dynamic pipeline helpers.
 */

export const APP_VERSION = "2.5.0-dhanvix";

/** Official DHANVIX Golden Bull Logo assets (cropped header/drawer emblem + full brand mark) */
export const DHANVIX_BULL_SVG = `<img src="/assets/dhanvix-emblem.png?v=dhanvix28" alt="DHANVIX Bull Logo" class="dx-bull-logo" width="36" height="36" decoding="async" />`;

export const DHANVIX_FULL_LOGO = `<img src="/assets/dhanvix-logo.png?v=dhanvix28" alt="DHANVIX Official Logo" class="dx-full-logo" width="96" height="96" decoding="async" />`;

export function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

/** Format Indian Rupee numbers consistently (₹1,00,000 or ₹1,234.50) */
export function fmtINR(v, signed = false, decimals = 2) {
  if (v === null || v === undefined || v === "") return "—";
  const num = Number(v);
  if (!Number.isFinite(num)) return "—";
  const prefix = signed && num > 0 ? "+" : num < 0 ? "-" : "";
  const formatted = Math.abs(num).toLocaleString("en-IN", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  return `${prefix}₹${formatted}`;
}

/** Trade levels are never zero: a missing level is "—", not ₹0.00.
 *  (fmtINR(0) stays ₹0.00 for genuine zero P&L.) */
export function fmtLevel(v) {
  const num = Number(v);
  return Number.isFinite(num) && num > 0 ? fmtINR(num) : "—";
}

export function fmtCompactINR(v) {
  return fmtINR(v, false, 0);
}

export function fmtPct(v) {
  if (v === null || v === undefined || v === "") return "—";
  const num = Number(v);
  if (!Number.isFinite(num)) return "—";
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

const HUMAN_TAGS = {
  TREND_CONTINUATION: "Trend Continuation",
  VOL_EXPANSION_BREAKOUT: "Volatility Breakout",
  RANGE_MEAN_REVERT: "Mean Reversion",
  VALID_0915: "Confirmed",
  INVALIDATED_GAP: "Gap Rejected",
  MANUAL_PRE_POST: "Manual Plan",
  PRE_OPEN: "Pre-Open",
  POST_CLOSE: "Post-Close",
  PENDING: "Pending Open",
  IMMINENT_BULL_CROSS: "Bullish Cross Near",
  IMMINENT_BEAR_CROSS: "Bearish Cross Near",
  BULLISH_CROSS: "Golden Cross",
  GOLDEN_CROSS: "Golden Cross",
  BEARISH_CROSS: "Bearish Cross",
  DEATH_CROSS: "Bearish Cross",
  ORB_BREAKOUT: "ORB Breakout",
  SELL_WARNED: "Exit Alert",
  ACTIVE: "Monitoring",
  NEUTRAL: "Neutral",
  BULLISH: "Bullish",
  BEARISH: "Bearish",
  LONG: "Long",
  SHORT: "Short",
  NONE: "None",
};

/** Translate internal engine enum/snake_case strings into clean customer labels */
export function humanizeTag(raw, fallback = "—") {
  const s = String(raw || "").trim();
  if (!s) return fallback;
  const upper = s.toUpperCase();
  if (HUMAN_TAGS[upper]) return HUMAN_TAGS[upper];
  return s
    .replaceAll("_", " ")
    .toLowerCase()
    .replace(/\b([a-z])/g, (_, ch) => ch.toUpperCase());
}

/** Sanitize raw backend engine strings (e.g. Regime=TREND_CONTINUATION) into plain English */
export function cleanEngineSummary(raw) {
  let s = String(raw || "").trim();
  if (!s) return "";
  Object.keys(HUMAN_TAGS).forEach((k) => {
    if (k.includes("_") || k === "HORIZONTAL") {
      s = s.replaceAll(k, HUMAN_TAGS[k]);
    }
  });
  s = s.replaceAll("HORIZONTAL/HORIZONTAL", "Flat Posture")
       .replaceAll("SLANT/", "Slant / ")
       .replaceAll("HORIZONTAL", "Flat")
       .replaceAll("Regime=", "Regime: ")
       .replaceAll("WF Acc=", "Validation Acc: ");
  return s;
}

/** Build human-readable plain-English explanation for any setup / trade pick */
export function buildPlainEnglishWhy(pick, analysis = null) {
  const agree = pick?.agreeing_factors ?? analysis?.decision?.agreeing_factors ?? 0;
  const setupRaw = String(pick?.setup || analysis?.decision?.strategy || "intraday setup").replace(/[▲▼]/g, "").trim();
  const setup = humanizeTag(setupRaw, "Intraday Setup");
  const rawDir = String(pick?.direction || "WAIT").toUpperCase();
  const dir = String((rawDir !== "WAIT" ? rawDir : null) || pick?.candidate_direction || analysis?.decision?.candidate_direction || "LONG").toUpperCase();
  const rv = pick?.vol_surge ?? analysis?.indicators?.rel_volume;
  const ltp = pick?.ltp ?? analysis?.indicators?.ltp;
  const vwap = analysis?.indicators?.vwap;
  const mlProb = pick?.ml_prob ?? (analysis?.aiml?.ml_direction ? Math.max(analysis.aiml.ml_bull_prob || 50, analysis.aiml.ml_bear_prob || 50) : null);
  const parts = [];

  if (agree > 0) parts.push(`${agree} of 6 factors favor ${dir}${rawDir === "WAIT" ? " (awaiting confluence)" : ""}`);
  else parts.push(`${dir} bias${rawDir === "WAIT" ? " (watch)" : ""} · ${setup}`);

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

/**
 * Resolve badge label + semantic tone directly from backend market_status.
 * Never infers market open/closed state from client clock or stale caches.
 */
export function getExchangeBadge(state, exchange = "NSE") {
  const ex = String(exchange || "NSE").toUpperCase();
  if (!state) {
    return { label: `${ex} SYNCING`, cls: "neutral", status: "SYNCING", verified: false, isOpen: false };
  }
  const ms = state.market_status;
  const exInfo = ms?.exchanges?.[ex] || (ex === "NSE" ? ms : null);
  const status = String(exInfo?.status || "UNKNOWN").toUpperCase();
  const verified = Boolean(exInfo?.calendar_verified);

  if (!ms || !verified || status === "UNKNOWN") {
    return {
      label: `${ex} STATUS UNAVAILABLE`,
      cls: "neg",
      status: "UNKNOWN",
      verified: false,
      isOpen: false,
      error: exInfo?.error || ms?.error || "Holiday calendar unverified",
    };
  }
  if (status === "OPEN") return { label: `${ex} OPEN`, cls: "pos", status, verified: true, isOpen: true };
  if (status === "PRE_OPEN") return { label: `${ex} PRE-OPEN`, cls: "gold", status, verified: true, isOpen: false };
  if (status === "POST_MARKET") return { label: `${ex} POST-MARKET`, cls: "neutral", status, verified: true, isOpen: false };
  if (status === "HOLIDAY") return { label: `${ex} HOLIDAY`, cls: "gold", status, verified: true, isOpen: false };
  return { label: `${ex} CLOSED`, cls: "neutral", status: "CLOSED", verified: true, isOpen: false };
}

/** Distinguish live session freshness from stale / off-hours snapshot timestamps */
export function getMarketFreshnessSummary(state, cachedAtIst = null) {
  const ms = state?.market_status;
  const scannerTs = ms?.data_freshness?.latest_data_ist || state?.scanner?.updated_ist || state?.updated_ist || null;
  // cachedAtIst carries the live-quote time during market hours; the scanner
  // timestamp only moves on a full scan and looked "stuck" while prices ticked.
  const dataTs = (ms?.is_open && cachedAtIst) ? cachedAtIst : (scannerTs || cachedAtIst || "—");
  const isLive = Boolean(ms?.calendar_verified && ms?.is_open);
  if (!ms || !ms.calendar_verified || ms.status === "UNKNOWN") {
    return {
      dataTs,
      isLive: false,
      shortText: `Last data: ${dataTs} (status unverified)`,
    };
  }
  if (isLive) {
    return {
      dataTs,
      isLive: true,
      shortText: `Live feed · Data ${dataTs}`,
    };
  }
  return {
    dataTs,
    isLive: false,
    shortText: `Last data: ${dataTs} (${ms.status_label || "Not live"})`,
  };
}
