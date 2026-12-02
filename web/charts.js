/**
 * web/charts.js
 * High-DPI 2D HTML5 Canvas charts aligned to NSE-QUANT Obsidian & Bullion Gold theme.
 */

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
  return { ctx, w, h };
}

function drawGrid(ctx, w, h, rows = 3, cols = 5) {
  ctx.strokeStyle = "rgba(255, 255, 255, 0.06)";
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

export function drawConfluenceBars(canvas, votes = {}, candidateDir = "LONG") {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  const rows = [
    { key: "trend",     lbl: "TREND",   wt: 20 },
    { key: "structure", lbl: "SMC",     wt: 20 },
    { key: "pattern",   lbl: "PATTERN", wt: 18 },
    { key: "momentum",  lbl: "MOM",     wt: 16 },
    { key: "volume",    lbl: "VOLUME",  wt: 14 },
    { key: "news",      lbl: "NEWS",    wt: 12 },
  ];
  const rowH = h / rows.length;
  ctx.font = "bold 8.5px 'JetBrains Mono', monospace";

  rows.forEach((r, idx) => {
    const vote = votes[r.key] || "NEUTRAL";
    const y = idx * rowH + 2;
    const bh = Math.max(4, rowH - 4);
    ctx.fillStyle = "#D4AF37";
    ctx.fillText(r.lbl, 2, y + bh * 0.78);

    const tx = 48;
    const tw = Math.max(20, w - 92);
    ctx.fillStyle = "rgba(255, 255, 255, 0.06)";
    ctx.fillRect(tx, y, tw, bh);

    const col = vote === "BULLISH" ? "#10B981" : vote === "BEARISH" ? "#F43F5E" : "#A3A3A3";
    const fillRatio = vote === "NEUTRAL" ? 0.22 : (r.wt / 20) * 0.92 + 0.08;
    ctx.fillStyle = col;
    ctx.fillRect(tx, y, tw * fillRatio, bh);

    ctx.fillStyle = col;
    ctx.fillText(vote.slice(0, 4), tx + tw + 5, y + bh * 0.78);
  });
}

export function drawTechSpark(canvas, candles = [], vwapArr = []) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  if (!candles.length) {
    ctx.fillStyle = "#A3A3A3";
    ctx.font = "9px 'JetBrains Mono', monospace";
    ctx.fillText("Waiting 5m/15m bars...", 6, h / 2);
    return;
  }
  drawGrid(ctx, w, h, 2, 4);
  const sub = candles.slice(-40);
  const vwSub = vwapArr.slice(-sub.length);
  const closes = sub.map((c) => c.close);
  const all = [...closes, ...vwSub.filter((v) => typeof v === "number" && v > 0)];
  const minV = Math.min(...all);
  const maxV = Math.max(...all);
  const range = Math.max(0.05, maxV - minV);
  const toY = (v) => h - 4 - ((v - minV) / range) * (h - 8);
  const toX = (i) => (i / Math.max(1, sub.length - 1)) * w;

  if (vwSub.length === sub.length) {
    ctx.beginPath();
    vwSub.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
    ctx.strokeStyle = "#F59E0B";
    ctx.lineWidth = 1.2;
    ctx.stroke();
  }
  ctx.beginPath();
  closes.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
  ctx.strokeStyle = "#FFD700";
  ctx.lineWidth = 1.6;
  ctx.stroke();
}

export function drawBacktestBars(canvas, scoreboard = []) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  if (!scoreboard.length) {
    ctx.fillStyle = "#A3A3A3";
    ctx.font = "9.5px 'JetBrains Mono', monospace";
    ctx.fillText("Click RUN BACKTEST to evaluate 6-12M strategies...", 8, h / 2 + 3);
    return;
  }
  const rowH = h / scoreboard.length;
  ctx.font = "bold 8.5px 'JetBrains Mono', monospace";
  scoreboard.forEach((s, idx) => {
    const y = idx * rowH + 2;
    const bh = Math.max(5, rowH - 5);
    const label = s.strategy.replaceAll("_", " ").slice(0, 14);
    ctx.fillStyle = s.enabled ? "#10B981" : "#F43F5E";
    ctx.fillText(label, 2, y + bh * 0.78);

    const tx = 114;
    const tw = Math.max(30, w - 204);
    ctx.fillStyle = "rgba(255, 255, 255, 0.06)";
    ctx.fillRect(tx, y, tw, bh);

    const wr = Math.max(0.05, Math.min(1, Number(s.win_rate_pct || 0) / 100));
    ctx.fillStyle = s.enabled ? "#10B981" : "rgba(244, 63, 94, 0.8)";
    ctx.fillRect(tx, y, tw * wr, bh);

    ctx.fillStyle = "#F5F5F5";
    ctx.fillText(`${s.win_rate_pct}% ${s.avg_r}R`, tx + tw + 6, y + bh * 0.78);
  });
}

export function drawUniverseHeatmap(canvas, stocks = []) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  if (!stocks.length) {
    ctx.fillStyle = "#A3A3A3";
    ctx.font = "9.5px 'JetBrains Mono', monospace";
    ctx.fillText("Syncing live NSE cash universe...", 8, h / 2);
    return;
  }
  const items = stocks.slice(0, 12);
  const cols = 4;
  const rows = Math.ceil(items.length / cols);
  const cw = w / cols;
  const ch = h / Math.max(1, rows);
  ctx.font = "bold 8.5px 'JetBrains Mono', monospace";

  items.forEach((s, i) => {
    const r = Math.floor(i / cols);
    const c = i % cols;
    const x = c * cw + 1.5;
    const y = r * ch + 1.5;
    const bw = Math.max(10, cw - 3);
    const bh = Math.max(10, ch - 3);
    const pct = Number(s.pct_change || 0);
    const alpha = Math.min(0.45, 0.12 + Math.abs(pct) * 0.09);

    ctx.fillStyle = pct > 0.1 ? `rgba(16, 185, 129, ${alpha})` : pct < -0.1 ? `rgba(244, 63, 94, ${alpha})` : "rgba(212, 175, 55, 0.1)";
    ctx.fillRect(x, y, bw, bh);
    ctx.strokeStyle = "rgba(56, 56, 56, 0.85)";
    ctx.strokeRect(x, y, bw, bh);

    ctx.fillStyle = "#F5F5F5";
    ctx.fillText(s.symbol.slice(0, 11), x + 4, y + 11);
    ctx.fillStyle = pct >= 0 ? "#10B981" : "#F43F5E";
    ctx.fillText(`${pct >= 0 ? "+" : ""}${pct.toFixed(1)}% ${s.vol_surge}x`, x + 4, y + Math.min(bh - 3, 21));
  });
}

export function drawIntradayStockChart(canvas, analysis, toggles, hoverIdx = -1) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  const candles = analysis?.candles || [];
  if (!candles.length) {
    ctx.fillStyle = "#A3A3A3";
    ctx.font = "11px 'JetBrains Mono', monospace";
    ctx.fillText("Waiting for live or cached 5m/15m bars...", 16, 36);
    return;
  }

  const padL = 56, padR = 92, padT = 18, padB = 24;
  const plotW = Math.max(40, w - padL - padR);
  const plotH = Math.max(40, h - padT - padB);

  let minP = Infinity, maxP = -Infinity;
  for (const c of candles) {
    minP = Math.min(minP, c.low);
    maxP = Math.max(maxP, c.high);
  }
  const ind = analysis.indicators || {};
  if (toggles.pivots) {
    if (ind.pdh) maxP = Math.max(maxP, ind.pdh);
    if (ind.pdl) minP = Math.min(minP, ind.pdl);
  }
  const padPrice = (maxP - minP) * 0.08 || 1.0;
  minP -= padPrice;
  maxP += padPrice;

  const toY = (p) => padT + ((maxP - p) / (maxP - minP)) * plotH;
  const stepX = plotW / candles.length;
  const toX = (i) => padL + (i + 0.5) * stepX;

  // Grid & Price Axis
  ctx.strokeStyle = "rgba(255, 255, 255, 0.06)";
  ctx.fillStyle = "#A3A3A3";
  ctx.font = "9.5px 'JetBrains Mono', monospace";
  for (let g = 0; g <= 5; g++) {
    const p = minP + (g / 5) * (maxP - minP);
    const y = toY(p);
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(w - padR, y);
    ctx.stroke();
    ctx.fillText(p.toFixed(1), 4, y + 3);
  }

  // Volume Profile
  if (toggles.vp && ind.volume_profile?.bins?.length) {
    for (const b of ind.volume_profile.bins) {
      const y1 = toY(b.high);
      const y2 = toY(b.low);
      const bw = b.norm * 54;
      ctx.fillStyle = b.is_poc ? "rgba(255, 215, 0, 0.5)" : "rgba(212, 175, 55, 0.18)";
      ctx.fillRect(w - padR + 4, y1, bw, Math.max(2, y2 - y1 - 1));
    }
    if (ind.volume_profile.poc) {
      const py = toY(ind.volume_profile.poc);
      ctx.strokeStyle = "rgba(255, 215, 0, 0.48)";
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(padL, py);
      ctx.lineTo(w - padR, py);
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }

  // SMC Zones
  if (toggles.smc && analysis.smc_zones?.length) {
    for (const z of analysis.smc_zones) {
      const x1 = toX(Math.max(0, z.start_idx));
      const x2 = Math.min(w - padR, toX(Math.min(candles.length - 1, z.end_idx)) + stepX * 0.5);
      const yHi = toY(z.high);
      const yLo = toY(z.low);
      if (z.kind === "BOS" || z.kind === "CHOCH") {
        ctx.strokeStyle = z.direction === "BULLISH" ? "#10B981" : "#F43F5E";
        ctx.setLineDash([5, 3]);
        ctx.beginPath();
        ctx.moveTo(x1, yHi);
        ctx.lineTo(x2, yHi);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = ctx.strokeStyle;
        ctx.fillText(z.label, x1 + 4, yHi - 3);
      } else if (z.kind === "PREMIUM" || z.kind === "DISCOUNT") {
        ctx.fillStyle = z.kind === "DISCOUNT" ? "rgba(16, 185, 129, 0.045)" : "rgba(244, 63, 94, 0.045)";
        ctx.fillRect(x1, yHi, Math.max(8, x2 - x1), Math.max(4, yLo - yHi));
      } else {
        ctx.fillStyle =
          z.kind === "FVG"
            ? z.direction === "BULLISH" ? "rgba(212, 175, 55, 0.14)" : "rgba(192, 132, 252, 0.15)"
            : z.direction === "BULLISH" ? "rgba(16, 185, 129, 0.16)" : "rgba(244, 63, 94, 0.16)";
        ctx.fillRect(x1, yHi, Math.max(8, x2 - x1), Math.max(4, yLo - yHi));
        ctx.fillStyle = z.direction === "BULLISH" ? "#10B981" : "#F43F5E";
        ctx.fillText(z.label, x1 + 3, yHi + 10);
      }
    }
  }

  // Stacked Pivot / ORB / CPR Lines without label overlap
  if (toggles.pivots) {
    const usedYs = [];
    const drawHLine = (p, col, txt) => {
      if (!p) return;
      const y = toY(p);
      ctx.strokeStyle = col;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(w - padR, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = col;
      let labelY = y + 3;
      while (usedYs.some((uy) => Math.abs(uy - labelY) < 11)) {
        labelY += y > h - 40 ? -11 : 11;
      }
      usedYs.push(labelY);
      ctx.fillText(`${txt} ${p}`, w - padR + 6, labelY);
    };
    drawHLine(ind.pdh, "rgba(244, 63, 94, 0.78)", "PDH");
    drawHLine(ind.pdl, "rgba(16, 185, 129, 0.78)", "PDL");
    drawHLine(ind.orb_high, "rgba(212, 175, 55, 0.82)", "ORB-H");
    drawHLine(ind.orb_low, "rgba(212, 175, 55, 0.82)", "ORB-L");
  }

  const ser = analysis.series || {};
  const drawLine = (arr, col, width = 1.2) => {
    if (!arr?.length) return;
    ctx.strokeStyle = col;
    ctx.lineWidth = width;
    ctx.beginPath();
    arr.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
    ctx.stroke();
    ctx.lineWidth = 1;
  };
  if (toggles.vwap) {
    drawLine(ser.vwap, "#FFD700", 1.7);
    drawLine(ser.ema9, "#D4AF37", 1.1);
    drawLine(ser.ema21, "#C084FC", 1.1);
    drawLine(ser.ema50, "#A3A3A3", 1.0);
  }
  if (toggles.bbst) {
    drawLine(ser.bb_upper, "rgba(163, 163, 163, 0.45)", 0.9);
    drawLine(ser.bb_lower, "rgba(163, 163, 163, 0.45)", 0.9);
    drawLine(ser.supertrend, "#F59E0B", 1.1);
  }

  // Candlesticks
  const bodyW = Math.max(2, stepX * 0.62);
  candles.forEach((c, i) => {
    const x = toX(i);
    const up = c.close >= c.open;
    ctx.strokeStyle = up ? "#10B981" : "#F43F5E";
    ctx.fillStyle = up ? "#10B981" : "#F43F5E";
    ctx.beginPath();
    ctx.moveTo(x, toY(c.high));
    ctx.lineTo(x, toY(c.low));
    ctx.stroke();
    const yTop = toY(Math.max(c.open, c.close));
    const yBot = toY(Math.min(c.open, c.close));
    ctx.fillRect(x - bodyW / 2, yTop, bodyW, Math.max(1.5, yBot - yTop));
  });

  // Patterns
  if (toggles.patterns && analysis.patterns?.length) {
    for (const p of analysis.patterns.slice(0, 4)) {
      const px = toX(Math.min(candles.length - 1, Math.max(0, p.end_idx)));
      const py = toY(p.trigger_price);
      ctx.fillStyle = p.direction === "BULLISH" ? "#10B981" : "#F43F5E";
      ctx.beginPath();
      ctx.arc(px, py, 3.8, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillText(p.name, Math.max(padL, Math.min(w - padR - 80, px - 24)), py - 8);
    }
  }

  // Entry / SL / T1 Lines
  const dec = analysis.decision;
  if (dec?.entry) {
    const drawTradeLvl = (price, col, label) => {
      if (!price) return;
      const y = toY(price);
      ctx.strokeStyle = col;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(w - padR, y);
      ctx.stroke();
      ctx.fillStyle = col;
      ctx.fillText(`${label} ${price}`, padL + 6, y - 3);
    };
    drawTradeLvl(dec.entry, "#FFD700", "ENTRY");
    drawTradeLvl(dec.sl, "#F43F5E", "SL");
    drawTradeLvl(dec.t1, "#10B981", "T1");
  }

  // Crosshair
  if (hoverIdx >= 0 && hoverIdx < candles.length) {
    const hx = toX(hoverIdx);
    ctx.strokeStyle = "rgba(245, 245, 245, 0.35)";
    ctx.setLineDash([2, 2]);
    ctx.beginPath();
    ctx.moveTo(hx, padT);
    ctx.lineTo(hx, h - padB);
    ctx.stroke();
    ctx.setLineDash([]);
  }
}

export function drawExpMonteCarloFan(canvas, hist = [], paths = []) {
  const prep = prepCanvas(canvas);
  if (!prep || !hist.length || !paths.length) return;
  const { ctx, w, h } = prep;
  drawGrid(ctx, w, h, 3, 6);
  const allVals = [...hist, ...paths.flat()];
  const minV = Math.min(...allVals);
  const maxV = Math.max(...allVals);
  const range = Math.max(1, maxV - minV);
  const toY = (v) => h - 5 - ((v - minV) / range) * (h - 10);
  const totalSteps = hist.length + paths[0].length - 1;
  const toX = (idx) => (idx / Math.max(1, totalSteps - 1)) * (w - 4) + 2;

  ctx.beginPath();
  hist.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
  ctx.strokeStyle = "#F5F5F5";
  ctx.lineWidth = 1.8;
  ctx.stroke();

  const colors = ["#F43F5E", "#F59E0B", "#FFD700", "#10B981", "#C084FC"];
  const startIdx = hist.length - 1;
  paths.forEach((p, idx) => {
    ctx.beginPath();
    p.forEach((v, j) => (j === 0 ? ctx.moveTo(toX(startIdx + j), toY(v)) : ctx.lineTo(toX(startIdx + j), toY(v))));
    ctx.strokeStyle = colors[idx % colors.length];
    ctx.lineWidth = 1.2;
    ctx.stroke();
  });
}
