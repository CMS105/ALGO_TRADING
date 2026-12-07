/**
 * web/charts.js
 * High-DPI 2D HTML5 Canvas charts aligned strictly to the DHANVIX BY CMS Brand & Financial Palette:
 *   Positive: #16A36A | Negative: #E05252 | Primary Analytical: #E38B18 | Secondary: #FCE38E | Neutral: #A69B8D
 */

function palette() {
  const cs = getComputedStyle(document.documentElement);
  const v = (k, fallback) => cs.getPropertyValue(k).trim() || fallback;
  return {
    bg: v("--chart-bg", "#050406"),
    grid: v("--chart-grid", "rgba(48, 32, 20, 0.65)"),
    axis: v("--chart-axis", "#A69B8D"),
    gold: v("--chart-primary", "#E38B18"),
    champagne: v("--chart-secondary", "#FCE38E"),
    bronze: v("--bronze", "#A55B11"),
    up: v("--chart-up", "#16A36A"),
    down: v("--chart-down", "#E05252"),
    neutral: v("--chart-neutral", "#A69B8D"),
    platinum: v("--text-primary", "#EFEDE6"),
    inkDark: "#050406",
  };
}

function prepCanvas(canvas) {
  if (!canvas) return null;
  const rect = canvas.getBoundingClientRect();
  if (rect.width < 30 || rect.height < 24) return null;
  const w = Math.floor(rect.width);
  const h = Math.floor(rect.height);
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
    canvas.width = w * dpr;
    canvas.height = h * dpr;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h, col: palette() };
}

function drawGrid(ctx, w, h, col, rows = 3, cols = 5) {
  ctx.strokeStyle = col.grid;
  ctx.lineWidth = 1;
  for (let r = 1; r < rows; r++) {
    const y = Math.round((h / rows) * r) + 0.5;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
    ctx.stroke();
  }
  for (let c = 1; c < cols; c++) {
    const x = Math.round((w / cols) * c) + 0.5;
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, h);
    ctx.stroke();
  }
}

export function drawConfluenceBars(canvas, votes = {}) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h, col } = prep;
  const rows = [
    { key: "trend",     lbl: "TREND",   wt: 20 },
    { key: "structure", lbl: "SMC",     wt: 20 },
    { key: "pattern",   lbl: "PATTERN", wt: 18 },
    { key: "momentum",  lbl: "MOM",     wt: 16 },
    { key: "volume",    lbl: "VOLUME",  wt: 14 },
    { key: "news",      lbl: "NEWS",    wt: 12 },
  ];
  const rowH = h / rows.length;
  ctx.font = "600 10.5px 'JetBrains Mono', monospace";

  rows.forEach((r, idx) => {
    const vote = votes[r.key] || "NEUTRAL";
    const y = idx * rowH + 3;
    const bh = Math.max(8, rowH - 6);
    ctx.fillStyle = col.axis;
    ctx.fillText(r.lbl, 2, y + bh * 0.72);

    const tx = 60;
    const tw = Math.max(30, w - 116);
    ctx.fillStyle = col.grid;
    ctx.fillRect(tx, y, tw, bh);

    const barCol = vote === "BULLISH" ? col.up : vote === "BEARISH" ? col.down : col.neutral;
    const fillRatio = vote === "NEUTRAL" ? 0.22 : (r.wt / 20) * 0.92 + 0.08;
    ctx.fillStyle = barCol;
    ctx.fillRect(tx, y, tw * fillRatio, bh);

    ctx.fillStyle = barCol;
    ctx.fillText(vote.slice(0, 4), tx + tw + 8, y + bh * 0.72);
  });
}

export function drawTechSpark(canvas, candles = [], vwapArr = []) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h, col } = prep;
  if (!candles.length) {
    ctx.fillStyle = col.neutral;
    ctx.font = "11px 'JetBrains Mono', monospace";
    ctx.fillText("No intraday bars loaded yet.", 10, h / 2);
    return;
  }
  drawGrid(ctx, w, h, col, 2, 4);
  const sub = candles.slice(-40);
  const vwSub = vwapArr.slice(-sub.length);
  const closes = sub.map((c) => c.close);
  const all = [...closes, ...vwSub.filter((v) => typeof v === "number" && v > 0)];
  const minV = Math.min(...all);
  const maxV = Math.max(...all);
  const range = Math.max(0.05, maxV - minV);
  const toY = (v) => h - 6 - ((v - minV) / range) * (h - 12);
  const toX = (i) => (i / Math.max(1, sub.length - 1)) * w;

  if (vwSub.length === sub.length) {
    ctx.beginPath();
    vwSub.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
    ctx.strokeStyle = col.champagne;
    ctx.lineWidth = 1.4;
    ctx.stroke();
  }
  ctx.beginPath();
  closes.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
  ctx.strokeStyle = col.gold;
  ctx.lineWidth = 2;
  ctx.stroke();
}

export function drawBacktestBars(canvas, scoreboard = []) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h, col } = prep;
  if (!scoreboard.length) {
    ctx.fillStyle = col.neutral;
    ctx.font = "11px 'JetBrains Mono', monospace";
    ctx.fillText("Run Backtest in Strategy Scoreboard to inspect win rates.", 10, h / 2);
    return;
  }
  const items = scoreboard.slice(0, 6);
  const rowH = h / items.length;
  ctx.font = "600 10.5px 'JetBrains Mono', monospace";

  items.forEach((s, i) => {
    const y = i * rowH + 3;
    const bh = Math.max(9, rowH - 6);
    const lbl = s.strategy.replaceAll("_", " ").slice(0, 14);
    ctx.fillStyle = col.platinum;
    ctx.fillText(lbl, 2, y + bh * 0.72);

    const bx = 110;
    const bw = Math.max(30, w - 232);
    ctx.fillStyle = col.grid;
    ctx.fillRect(bx, y, bw, bh);

    const wr = Math.max(0, Math.min(100, Number(s.win_rate_pct ?? s.win_rate ?? 0)));
    const avgR = Number(s.expectancy_r ?? s.avg_r ?? 0);
    const trades = Number(s.trades || 0);
    const dataValid = s.data_valid !== false;
    const barCol = !dataValid ? col.neutral : !s.enabled ? col.down : wr >= 55 ? col.up : col.gold;
    ctx.fillStyle = barCol;
    ctx.fillRect(bx, y, dataValid ? bw * (wr / 100) : 0, bh);

    ctx.fillStyle = barCol;
    const wrTxt = !dataValid ? "Data unavailable" : trades === 0 ? "0 trades" : trades < 30 ? `${trades}/30 tr (${avgR.toFixed(2)}R)` : `${wr.toFixed(1)}% (${avgR.toFixed(2)}R)`;
    ctx.fillText(wrTxt, bx + bw + 8, y + bh * 0.72);
  });
}

export function drawUniverseHeatmap(canvas, stocks = []) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h, col } = prep;
  if (!stocks.length) {
    ctx.fillStyle = col.neutral;
    ctx.font = "11px 'JetBrains Mono', monospace";
    ctx.fillText("No scanner telemetry loaded yet.", 12, h / 2);
    return;
  }
  const items = stocks.slice(0, 16);
  const cols = w > 520 ? 4 : 3;
  const rows = Math.ceil(items.length / cols);
  const cw = w / cols;
  const ch = h / Math.max(1, rows);
  ctx.font = "700 10.5px 'JetBrains Mono', monospace";

  items.forEach((s, i) => {
    const r = Math.floor(i / cols);
    const c = i % cols;
    const x = c * cw + 3;
    const y = r * ch + 3;
    const bw = Math.max(20, cw - 6);
    const bh = Math.max(20, ch - 6);
    const pct = Number(s.pct_change || 0);
    const alpha = Math.min(0.42, 0.14 + Math.abs(pct) * 0.08);

    ctx.fillStyle = pct > 0.1 ? `rgba(22, 163, 106, ${alpha})` : pct < -0.1 ? `rgba(224, 82, 82, ${alpha})` : "rgba(227, 139, 24, 0.12)";
    ctx.fillRect(x, y, bw, bh);
    ctx.strokeStyle = col.grid;
    ctx.strokeRect(x, y, bw, bh);

    ctx.fillStyle = col.platinum;
    ctx.fillText(String(s.symbol).slice(0, 11), x + 7, y + 16);
    ctx.fillStyle = pct > 0.05 ? col.up : pct < -0.05 ? col.down : col.neutral;
    ctx.fillText(`${pct >= 0 ? "+" : ""}${pct.toFixed(1)}% · ${s.vol_surge}x`, x + 7, y + Math.min(bh - 6, 32));
  });
}

function drawCommonCandles(ctx, candles, toX, toY, bodyW, col) {
  candles.forEach((c, i) => {
    const x = toX(i);
    const up = c.close >= c.open;
    const tone = up ? col.up : col.down;
    ctx.strokeStyle = tone;
    ctx.fillStyle = tone;
    ctx.lineWidth = Math.max(1.2, Math.min(2.2, bodyW * 0.16));
    ctx.beginPath();
    ctx.moveTo(x, toY(c.high));
    ctx.lineTo(x, toY(c.low));
    ctx.stroke();
    const yTop = toY(Math.max(c.open, c.close));
    const yBot = toY(Math.min(c.open, c.close));
    ctx.fillRect(x - bodyW / 2, yTop, bodyW, Math.max(2, yBot - yTop));
  });
  ctx.lineWidth = 1;
}

export function drawIntradayStockChart(canvas, analysis, toggles = {}, hoverIdx = -1) {
  return drawProInteractiveChart(
    canvas,
    analysis,
    {
      vwap: toggles.vwap ?? true,
      ema50: toggles.ema50 ?? true,
      ma200: toggles.ma200 ?? true,
      fib: toggles.fib ?? true,
      bbst: toggles.bbst ?? false,
      pivots: toggles.pivots ?? true,
      smc: toggles.smc ?? true,
      patterns: toggles.patterns ?? true,
      vp: toggles.vp ?? true,
      rsiVol: toggles.rsiVol ?? true,
      macd: toggles.macd ?? false,
    },
    { count: (analysis?.candles || []).length || 120, offsetRight: 0 },
    hoverIdx
  );
}

export function drawProInteractiveChart(canvas, analysis, enabled = {}, viewport = {}, hoverLocalIdx = -1) {
  const prep = prepCanvas(canvas);
  if (!prep) return { start: 0, count: 0, plotL: 14, plotR: 88, plotW: 100 };
  const { ctx, w, h, col } = prep;
  const allCandles = analysis?.candles || [];
  if (!allCandles.length) {
    ctx.fillStyle = col.neutral;
    ctx.font = "600 12px 'JetBrains Mono', monospace";
    ctx.fillText("No candle bars loaded for this symbol yet.", 20, h / 2);
    return { start: 0, count: 0, plotL: 14, plotR: 88, plotW: 100 };
  }

  const total = allCandles.length;
  const reqCount = Math.max(16, Math.min(total, Number(viewport.count) || Math.min(total, 72)));
  const maxOffset = Math.max(0, total - reqCount);
  const offsetRight = Math.max(0, Math.min(maxOffset, Number(viewport.offsetRight) || 0));
  const start = Math.max(0, total - reqCount - offsetRight);
  const end = Math.min(total, start + reqCount);
  const candles = allCandles.slice(start, end);
  const count = candles.length;

  const padL = 14;
  const padR = 88;
  const padT = 26;
  const padB = 26;
  const showRsiVol = enabled.rsiVol !== false;
  const showMacd = enabled.macd === true;
  const showSub = showRsiVol || showMacd;
  const gapPane = showSub ? 14 : 0;
  const availH = Math.max(120, h - padT - padB);
  const subH = showSub
    ? (showRsiVol && showMacd ? Math.max(96, Math.floor(availH * 0.32)) : Math.max(66, Math.floor(availH * 0.24)))
    : 0;
  const mainH = Math.max(90, availH - subH - gapPane);
  const mainBot = padT + mainH;
  const subTop = mainBot + gapPane;
  const subBot = h - padB;
  const plotW = Math.max(80, w - padL - padR);
  const plotRight = w - padR;

  let minP = Infinity;
  let maxP = -Infinity;
  for (const c of candles) {
    minP = Math.min(minP, c.low);
    maxP = Math.max(maxP, c.high);
  }
  const ind = analysis.indicators || {};
  const ser = analysis.series || {};
  if (enabled.ma200 !== false) {
    [...(ser.ma20 || []).slice(start, end), ...(ser.sma50 || []).slice(start, end), ...(ser.ma200 || []).slice(start, end)].forEach((v) => {
      if (v != null && v > 0) {
        minP = Math.min(minP, v);
        maxP = Math.max(maxP, v);
      }
    });
  }
  if (enabled.ema50 !== false) {
    (ser.ema50 || []).slice(start, end).forEach((v) => {
      if (v != null && v > 0) {
        minP = Math.min(minP, v);
        maxP = Math.max(maxP, v);
      }
    });
  }
  if (enabled.pivots) {
    if (ind.pdh) maxP = Math.max(maxP, ind.pdh);
    if (ind.pdl) minP = Math.min(minP, ind.pdl);
  }
  const padPrice = (maxP - minP) * 0.08 || 1.0;
  minP -= padPrice;
  maxP += padPrice;

  const toY = (p) => padT + ((maxP - p) / (maxP - minP)) * mainH;
  const stepX = plotW / Math.max(1, count);
  const toX = (i) => padL + (i + 0.5) * stepX;

  // Grid & Accessible Right Price Axis
  ctx.font = "11px 'JetBrains Mono', monospace";
  for (let g = 0; g <= 5; g++) {
    const p = minP + (g / 5) * (maxP - minP);
    const y = Math.round(toY(p)) + 0.5;
    ctx.strokeStyle = col.grid;
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(plotRight, y);
    ctx.stroke();
    ctx.fillStyle = col.axis;
    ctx.fillText(`₹${p.toFixed(2)}`, plotRight + 8, y + 4);
  }

  ctx.strokeStyle = col.grid;
  ctx.beginPath();
  ctx.moveTo(plotRight, padT);
  ctx.lineTo(plotRight, subBot);
  ctx.stroke();

  const timeTicks = Math.min(6, count);
  for (let t = 0; t < timeTicks; t++) {
    const idx = Math.min(count - 1, Math.floor((t / Math.max(1, timeTicks - 1)) * (count - 1)));
    const x = toX(idx);
    ctx.strokeStyle = col.grid;
    ctx.beginPath();
    ctx.moveTo(x, padT);
    ctx.lineTo(x, subBot);
    ctx.stroke();
    ctx.fillStyle = col.neutral;
    ctx.fillText(candles[idx].time || "", Math.max(padL, Math.min(plotRight - 72, x - 28)), h - 7);
  }

  // Volume Profile
  if (enabled.vp && ind.volume_profile?.bins?.length) {
    for (const b of ind.volume_profile.bins) {
      if (b.high < minP || b.low > maxP) continue;
      const y1 = toY(Math.min(maxP, b.high));
      const y2 = toY(Math.max(minP, b.low));
      const bw = b.norm * Math.min(64, plotW * 0.14);
      ctx.fillStyle = b.is_poc ? "rgba(227, 139, 24, 0.34)" : "rgba(166, 155, 141, 0.14)";
      ctx.fillRect(plotRight - bw, y1, bw, Math.max(2, y2 - y1 - 1));
    }
  }

  // Fibonacci Retracement & Golden Pocket
  if (enabled.fib !== false && analysis.fibonacci?.levels) {
    const fib = analysis.fibonacci;
    if (fib.golden_pocket?.length === 2) {
      const yTop = Math.max(padT, toY(Math.max(fib.golden_pocket[0], fib.golden_pocket[1])));
      const yBot = Math.min(mainBot, toY(Math.min(fib.golden_pocket[0], fib.golden_pocket[1])));
      if (yBot > yTop) {
        ctx.fillStyle = "rgba(227, 139, 24, 0.08)";
        ctx.fillRect(padL, yTop, plotW, yBot - yTop);
      }
    }
    const fCols = { "38.2%": col.neutral, "50.0%": col.gold, "61.8%": col.champagne, "78.6%": col.bronze };
    Object.entries(fib.levels).forEach(([k, p]) => {
      if (p < minP || p > maxP) return;
      const y = toY(p);
      ctx.strokeStyle = fCols[k] || col.neutral;
      ctx.setLineDash([5, 4]);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(plotRight, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = fCols[k] || col.neutral;
      ctx.fillText(`FIB ${k} ₹${p}`, padL + 8, Math.max(padT + 11, y - 4));
    });
  }

  // SMC Zones
  if (enabled.smc && analysis.smc_zones?.length) {
    for (const z of analysis.smc_zones) {
      const sIdx = Math.max(0, z.start_idx - start);
      const eIdx = Math.min(count - 1, z.end_idx - start);
      if (z.end_idx < start || z.start_idx >= end || z.high < minP || z.low > maxP) continue;
      const x1 = toX(sIdx);
      const x2 = Math.min(plotRight, toX(eIdx) + stepX * 0.5);
      const yHi = Math.max(padT, toY(z.high));
      const yLo = Math.min(mainBot, toY(z.low));
      if (z.kind === "BOS" || z.kind === "CHOCH") {
        ctx.strokeStyle = z.direction === "BULLISH" ? col.up : col.down;
        ctx.setLineDash([6, 3]);
        ctx.beginPath();
        ctx.moveTo(x1, yHi);
        ctx.lineTo(x2, yHi);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = ctx.strokeStyle;
        ctx.fillText(z.label, x1 + 4, Math.max(padT + 12, yHi - 4));
      } else if (z.kind !== "PREMIUM" && z.kind !== "DISCOUNT") {
        ctx.fillStyle = z.direction === "BULLISH" ? "rgba(22, 163, 106, 0.14)" : "rgba(224, 82, 82, 0.14)";
        ctx.fillRect(x1, yHi, Math.max(10, x2 - x1), Math.max(5, yLo - yHi));
        ctx.fillStyle = z.direction === "BULLISH" ? col.up : col.down;
        ctx.fillText(z.label, x1 + 4, Math.min(mainBot - 4, yHi + 13));
      }
    }
  }

  // Pivots / ORB / PDH / PDL
  if (enabled.pivots) {
    const drawLvl = (p, cHex, lbl) => {
      if (!p || p < minP || p > maxP) return;
      const y = toY(p);
      ctx.strokeStyle = cHex;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(plotRight, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = cHex;
      ctx.fillText(`${lbl} ₹${p}`, Math.max(padL, plotRight - 108), Math.max(padT + 12, y - 4));
    };
    drawLvl(ind.pdh, col.down, "PDH");
    drawLvl(ind.pdl, col.up, "PDL");
    drawLvl(ind.orb_high, col.gold, "ORB-H");
    drawLvl(ind.orb_low, col.champagne, "ORB-L");
  }

  const drawSliceLine = (fullArr, strokeCol, width = 1.6, dash = []) => {
    if (!fullArr?.length) return;
    const sub = fullArr.slice(start, end);
    ctx.strokeStyle = strokeCol;
    ctx.lineWidth = width;
    if (dash.length) ctx.setLineDash(dash);
    ctx.beginPath();
    let started = false;
    sub.forEach((v, i) => {
      if (v == null || Number.isNaN(Number(v)) || Number(v) <= 0) return;
      const x = toX(i);
      const y = Math.max(padT, Math.min(mainBot, toY(Number(v))));
      if (!started) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
    });
    if (started) ctx.stroke();
    if (dash.length) ctx.setLineDash([]);
    ctx.lineWidth = 1;
  };

  if (enabled.vwap !== false) {
    drawSliceLine(ser.vwap, col.gold, 2.0);
    drawSliceLine(ser.ema9, col.champagne, 1.3);
    drawSliceLine(ser.ema21, col.neutral, 1.2);
  }
  if (enabled.ema50 !== false) {
    drawSliceLine(ser.ema50, "#F7BD41", 1.7);
  }
  if (enabled.bbst) {
    drawSliceLine(ser.bb_upper, col.neutral, 1.0);
    drawSliceLine(ser.bb_lower, col.neutral, 1.0);
    drawSliceLine(ser.supertrend, col.bronze, 1.5);
  }
  if (enabled.ma200 !== false) {
    drawSliceLine(ser.ma20, col.gold, 1.9);
    drawSliceLine(ser.sma50, col.bronze, 1.5, [4, 3]);
    drawSliceLine(ser.ma200, col.platinum, 2.1);
  }

  // Candlesticks
  ctx.save();
  ctx.beginPath();
  ctx.rect(padL, padT, plotW, mainH);
  ctx.clip();
  const bodyW = Math.max(3, Math.min(22, stepX * 0.66));
  drawCommonCandles(ctx, candles, toX, toY, bodyW, col);

  // Pattern Dots
  if (enabled.patterns && analysis.patterns?.length) {
    for (const p of analysis.patterns) {
      const idx = p.end_idx - start;
      if (idx < 0 || idx >= count) continue;
      const px = toX(idx);
      const py = toY(p.trigger_price);
      ctx.fillStyle = p.direction === "BULLISH" ? col.up : col.down;
      ctx.beginPath();
      ctx.arc(px, py, 4.4, 0, Math.PI * 2);
      ctx.fill();
      ctx.font = "bold 10.5px 'JetBrains Mono', monospace";
      ctx.fillText(p.name, Math.max(padL + 4, Math.min(plotRight - 95, px - 26)), Math.max(padT + 14, py - 9));
    }
  }
  ctx.restore();

  // Entry / SL / T1 / T2 Lines
  const dec = analysis.decision;
  if (dec?.entry) {
    const drawTradeLvl = (price, cHex, lbl, dash = []) => {
      if (!price || price < minP || price > maxP) return;
      const y = toY(price);
      ctx.strokeStyle = cHex;
      ctx.lineWidth = 1.2;
      if (dash.length) ctx.setLineDash(dash);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(plotRight, y);
      ctx.stroke();
      if (dash.length) ctx.setLineDash([]);
      ctx.fillStyle = cHex;
      ctx.fillText(`${lbl} ₹${price}`, padL + 8, y - 4);
    };
    drawTradeLvl(dec.entry, col.gold, "ENTRY");
    drawTradeLvl(dec.sl, col.down, "SL");
    drawTradeLvl(dec.t1, col.up, "T1");
    if (dec.t2 && Number(dec.t2) !== Number(dec.t1)) {
      drawTradeLvl(dec.t2, col.up, "T2", [4, 4]);
    }
  }

  // Live Last Price Pill on Right Price Axis (Metallic Gold CTA tag)
  const lastC = candles[count - 1];
  if (lastC) {
    const ly = Math.max(padT + 10, Math.min(mainBot - 10, toY(lastC.close)));
    ctx.fillStyle = col.gold;
    ctx.fillRect(plotRight + 2, ly - 10, padR - 6, 20);
    ctx.fillStyle = col.inkDark;
    ctx.font = "bold 11px 'JetBrains Mono', monospace";
    ctx.fillText(`₹${lastC.close.toFixed(2)}`, plotRight + 7, ly + 4);
  }

  // Lower Sub-Pane(s): Volume + RSI(14) and/or MACD(12,26,9)
  if (showSub) {
    const paneGap = (showRsiVol && showMacd) ? 8 : 0;
    const rsiH = showRsiVol ? (showMacd ? Math.floor((subH - paneGap) * 0.52) : subH) : 0;
    const macdTop = showRsiVol ? (subTop + rsiH + paneGap) : subTop;
    const macdH = showMacd ? Math.max(24, subBot - macdTop) : 0;

    if (showRsiVol) {
      const rsiBot = subTop + rsiH;
      ctx.strokeStyle = col.grid;
      ctx.beginPath();
      ctx.moveTo(padL, subTop);
      ctx.lineTo(plotRight, subTop);
      ctx.stroke();

      const maxVol = Math.max(1, ...candles.map((c) => Number(c.volume || 0)));
      candles.forEach((c, i) => {
        const x = toX(i);
        const vh = (Number(c.volume || 0) / maxVol) * (rsiH * 0.72);
        ctx.fillStyle = c.close >= c.open ? "rgba(22, 163, 106, 0.30)" : "rgba(224, 82, 82, 0.30)";
        ctx.fillRect(x - bodyW / 2, rsiBot - vh, bodyW, Math.max(1, vh));
      });

      const rsiSlice = (ser.rsi || []).slice(start, end);
      const toRsiY = (rVal) => subTop + 4 + ((100 - Math.max(0, Math.min(100, rVal))) / 100) * (rsiH - 8);
      [70, 30].forEach((lvl) => {
        const ry = toRsiY(lvl);
        ctx.strokeStyle = lvl === 70 ? "rgba(224, 82, 82, 0.36)" : "rgba(22, 163, 106, 0.36)";
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(padL, ry);
        ctx.lineTo(plotRight, ry);
        ctx.stroke();
        ctx.setLineDash([]);
      });

      if (rsiSlice.length) {
        ctx.strokeStyle = col.gold;
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        let started = false;
        rsiSlice.forEach((v, i) => {
          if (v == null || Number.isNaN(Number(v))) return;
          const x = toX(i);
          const y = toRsiY(Number(v));
          if (!started) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
        });
        if (started) ctx.stroke();
        ctx.lineWidth = 1;
        const lastRsi = rsiSlice[rsiSlice.length - 1];
        ctx.fillStyle = col.gold;
        ctx.font = "bold 10.5px 'JetBrains Mono', monospace";
        ctx.fillText(`RSI ${lastRsi ?? "—"}`, plotRight + 8, subTop + rsiH * 0.56);
      }
      ctx.fillStyle = col.neutral;
      ctx.font = "10px 'JetBrains Mono', monospace";
      ctx.fillText("VOL + RSI(14)", padL + 6, subTop + 12);
    }

    if (showMacd) {
      ctx.strokeStyle = col.grid;
      ctx.beginPath();
      ctx.moveTo(padL, macdTop);
      ctx.lineTo(plotRight, macdTop);
      ctx.stroke();

      const mLine = (ser.macd || []).slice(start, end);
      const mSig = (ser.macd_signal || []).slice(start, end);
      const mHist = (ser.macd_hist || []).slice(start, end);
      const vals = [...mLine, ...mSig, ...mHist].map((v) => Number(v)).filter((v) => Number.isFinite(v));
      const maxAbs = Math.max(0.05, ...vals.map((v) => Math.abs(v)));
      const zeroY = macdTop + macdH * 0.5;
      const toMacdY = (v) => zeroY - (v / maxAbs) * Math.max(8, macdH * 0.42);

      ctx.strokeStyle = col.grid;
      ctx.setLineDash([2, 3]);
      ctx.beginPath();
      ctx.moveTo(padL, zeroY);
      ctx.lineTo(plotRight, zeroY);
      ctx.stroke();
      ctx.setLineDash([]);

      mHist.forEach((v, i) => {
        if (v == null || !Number.isFinite(Number(v))) return;
        const n = Number(v);
        const x = toX(i);
        const y = toMacdY(n);
        ctx.fillStyle = n >= 0 ? "rgba(22, 163, 106, 0.45)" : "rgba(224, 82, 82, 0.45)";
        ctx.fillRect(x - bodyW / 2, Math.min(y, zeroY), bodyW, Math.max(1, Math.abs(y - zeroY)));
      });

      const drawSubCurve = (arr, color) => {
        if (!arr.length) return;
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        let started = false;
        arr.forEach((v, i) => {
          if (v == null || !Number.isFinite(Number(v))) return;
          const x = toX(i);
          const y = toMacdY(Number(v));
          if (!started) { ctx.moveTo(x, y); started = true; } else ctx.lineTo(x, y);
        });
        if (started) ctx.stroke();
        ctx.lineWidth = 1;
      };
      drawSubCurve(mSig, col.champagne);
      drawSubCurve(mLine, col.gold);

      const lastMacd = mLine.length ? mLine[mLine.length - 1] : ind.macd;
      ctx.fillStyle = col.champagne;
      ctx.font = "bold 10.5px 'JetBrains Mono', monospace";
      ctx.fillText(lastMacd != null ? `MACD ${Number(lastMacd).toFixed(2)}` : "MACD —", plotRight + 8, zeroY + 4);
      ctx.fillStyle = col.neutral;
      ctx.font = "10px 'JetBrains Mono', monospace";
      ctx.fillText("MACD(12,26,9)", padL + 6, macdTop + 11);
    }
  }

  // Interactive Crosshair
  if (hoverLocalIdx >= 0 && hoverLocalIdx < count) {
    const hx = toX(hoverLocalIdx);
    const hc = candles[hoverLocalIdx];
    const hy = toY(hc.close);
    ctx.strokeStyle = col.champagne;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(hx, padT);
    ctx.lineTo(hx, subBot);
    ctx.moveTo(padL, hy);
    ctx.lineTo(plotRight, hy);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = col.champagne;
    ctx.fillRect(plotRight + 2, Math.max(padT, Math.min(mainBot - 18, hy - 9)), padR - 6, 18);
    ctx.fillStyle = col.inkDark;
    ctx.font = "bold 10.5px 'JetBrains Mono', monospace";
    ctx.fillText(`₹${hc.close.toFixed(2)}`, plotRight + 6, Math.max(padT + 12, Math.min(mainBot - 5, hy + 4)));
  }

  return { start, count, plotL: padL, plotR: padR, plotW };
}
