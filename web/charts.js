/**
 * web/charts.js
 * High-DPI 2D HTML5 Canvas charts strictly aligned to OLD NSE-QUANT cockpit colors.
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
  ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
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
  ctx.font = "bold 8.5px monospace";

  rows.forEach((r, idx) => {
    const vote = votes[r.key] || "NEUTRAL";
    const y = idx * rowH + 2;
    const bh = Math.max(4, rowH - 4);
    ctx.fillStyle = "#7dd3fc";
    ctx.fillText(r.lbl, 2, y + bh * 0.78);

    const tx = 48;
    const tw = Math.max(20, w - 92);
    ctx.fillStyle = "rgba(56, 189, 248, 0.08)";
    ctx.fillRect(tx, y, tw, bh);

    const col = vote === "BULLISH" ? "#10f59d" : vote === "BEARISH" ? "#ff3b5c" : "#5d7392";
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
    ctx.fillStyle = "#5d7392";
    ctx.font = "9px monospace";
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
    ctx.strokeStyle = "#ffb830";
    ctx.lineWidth = 1.2;
    ctx.stroke();
  }
  ctx.beginPath();
  closes.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
  ctx.strokeStyle = "#22d3ee";
  ctx.lineWidth = 1.6;
  ctx.stroke();
}

export function drawBacktestBars(canvas, scoreboard = []) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  if (!scoreboard.length) {
    ctx.fillStyle = "#5d7392";
    ctx.font = "9.5px monospace";
    ctx.fillText("Click RUN BACKTEST to evaluate 6-12M strategies...", 8, h / 2 + 3);
    return;
  }
  const rowH = h / scoreboard.length;
  ctx.font = "bold 8.5px monospace";
  scoreboard.forEach((s, idx) => {
    const y = idx * rowH + 2;
    const bh = Math.max(5, rowH - 5);
    const label = s.strategy.replaceAll("_", " ").slice(0, 16);
    ctx.fillStyle = s.enabled ? "#10f59d" : "#ff3b5c";
    ctx.fillText(label, 2, y + bh * 0.78);

    const tx = 108;
    const tw = Math.max(30, w - 196);
    ctx.fillStyle = "rgba(56, 189, 248, 0.08)";
    ctx.fillRect(tx, y, tw, bh);

    const wr = Math.max(0.05, Math.min(1, Number(s.win_rate_pct || 0) / 100));
    ctx.fillStyle = s.enabled ? "#10f59d" : "rgba(255, 59, 92, 0.78)";
    ctx.fillRect(tx, y, tw * wr, bh);

    ctx.fillStyle = "#d8e6f8";
    ctx.fillText(`${s.win_rate_pct}% ${s.avg_r}R`, tx + tw + 6, y + bh * 0.78);
  });
}

export function drawUniverseHeatmap(canvas, stocks = []) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  if (!stocks.length) {
    ctx.fillStyle = "#5d7392";
    ctx.font = "9.5px monospace";
    ctx.fillText("Syncing live NSE cash universe...", 8, h / 2);
    return;
  }
  const items = stocks.slice(0, 12);
  const cols = 4;
  const rows = Math.ceil(items.length / cols);
  const cw = w / cols;
  const ch = h / Math.max(1, rows);
  ctx.font = "bold 8.5px monospace";

  items.forEach((s, i) => {
    const r = Math.floor(i / cols);
    const c = i % cols;
    const x = c * cw + 1.5;
    const y = r * ch + 1.5;
    const bw = Math.max(10, cw - 3);
    const bh = Math.max(10, ch - 3);
    const pct = Number(s.pct_change || 0);
    const alpha = Math.min(0.45, 0.1 + Math.abs(pct) * 0.09);

    ctx.fillStyle = pct > 0.1 ? `rgba(16, 245, 157, ${alpha})` : pct < -0.1 ? `rgba(255, 59, 92, ${alpha})` : "rgba(34, 211, 238, 0.1)";
    ctx.fillRect(x, y, bw, bh);
    ctx.strokeStyle = "rgba(56, 189, 248, 0.16)";
    ctx.strokeRect(x, y, bw, bh);

    ctx.fillStyle = "#f8fafc";
    ctx.fillText(s.symbol.slice(0, 11), x + 4, y + 11);
    ctx.fillStyle = pct >= 0 ? "#10f59d" : "#ff3b5c";
    ctx.fillText(`${pct >= 0 ? "+" : ""}${pct.toFixed(1)}% ${s.vol_surge}x`, x + 4, y + Math.min(bh - 3, 21));
  });
}

export function drawIntradayStockChart(canvas, analysis, toggles, hoverIdx = -1) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  const candles = analysis?.candles || [];
  if (!candles.length) {
    ctx.fillStyle = "#5d7392";
    ctx.font = "11px monospace";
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
  ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
  ctx.fillStyle = "#5d7392";
  ctx.font = "9.5px monospace";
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
      ctx.fillStyle = b.is_poc ? "rgba(255, 184, 48, 0.48)" : "rgba(56, 189, 248, 0.18)";
      ctx.fillRect(w - padR + 4, y1, bw, Math.max(2, y2 - y1 - 1));
    }
    if (ind.volume_profile.poc) {
      const py = toY(ind.volume_profile.poc);
      ctx.strokeStyle = "rgba(255, 184, 48, 0.45)";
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
        ctx.strokeStyle = z.direction === "BULLISH" ? "#10f59d" : "#ff3b5c";
        ctx.setLineDash([5, 3]);
        ctx.beginPath();
        ctx.moveTo(x1, yHi);
        ctx.lineTo(x2, yHi);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = ctx.strokeStyle;
        ctx.fillText(z.label, x1 + 4, yHi - 3);
      } else if (z.kind === "PREMIUM" || z.kind === "DISCOUNT") {
        ctx.fillStyle = z.kind === "DISCOUNT" ? "rgba(16, 245, 157, 0.04)" : "rgba(255, 59, 92, 0.04)";
        ctx.fillRect(x1, yHi, Math.max(8, x2 - x1), Math.max(4, yLo - yHi));
      } else {
        ctx.fillStyle =
          z.kind === "FVG"
            ? z.direction === "BULLISH" ? "rgba(34, 211, 238, 0.14)" : "rgba(167, 139, 250, 0.16)"
            : z.direction === "BULLISH" ? "rgba(16, 245, 157, 0.16)" : "rgba(255, 59, 92, 0.16)";
        ctx.fillRect(x1, yHi, Math.max(8, x2 - x1), Math.max(4, yLo - yHi));
        ctx.fillStyle = z.direction === "BULLISH" ? "#10f59d" : "#ff3b5c";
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
    drawHLine(ind.pdh, "rgba(255, 59, 92, 0.72)", "PDH");
    drawHLine(ind.pdl, "rgba(16, 245, 157, 0.72)", "PDL");
    drawHLine(ind.orb_high, "rgba(34, 211, 238, 0.75)", "ORB-H");
    drawHLine(ind.orb_low, "rgba(34, 211, 238, 0.75)", "ORB-L");
  }

  const ser = analysis.series || {};
  const drawLine = (arr, col, width = 1.2) => {
    if (!arr?.length) return;
    ctx.strokeStyle = col;
    ctx.lineWidth = width;
    ctx.beginPath();
    let started = false;
    arr.forEach((v, i) => {
      if (v === null || v === undefined || Number.isNaN(Number(v)) || Number(v) <= 0) return;
      if (!started) {
        ctx.moveTo(toX(i), toY(Number(v)));
        started = true;
      } else {
        ctx.lineTo(toX(i), toY(Number(v)));
      }
    });
    if (started) ctx.stroke();
    ctx.lineWidth = 1;
  };
  if (toggles.fib && analysis.fibonacci?.levels) {
    const fib = analysis.fibonacci;
    const lvls = fib.levels;
    if (fib.golden_pocket?.length === 2) {
      const yTop = toY(Math.max(fib.golden_pocket[0], fib.golden_pocket[1]));
      const yBot = toY(Math.min(fib.golden_pocket[0], fib.golden_pocket[1]));
      ctx.fillStyle = "rgba(255, 184, 48, 0.08)";
      ctx.fillRect(padL, yTop, w - padL - padR, Math.max(3, yBot - yTop));
    }
    const fibColors = {
      "38.2%": "rgba(56, 189, 248, 0.65)",
      "50.0%": "rgba(255, 184, 48, 0.78)",
      "61.8%": "#ffb830",
      "78.6%": "rgba(167, 139, 250, 0.65)",
    };
    Object.entries(lvls).forEach(([k, p]) => {
      if (p < minP || p > maxP) return;
      const y = toY(p);
      ctx.strokeStyle = fibColors[k] || "rgba(148, 163, 184, 0.35)";
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(w - padR, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = ctx.strokeStyle;
      ctx.fillText(`FIB ${k} ${p}`, padL + 6, y - 3);
    });
  }
  if (toggles.ma200) {
    drawLine(ser.ma20, "#facc15", 1.55);
    drawLine(ser.ma200, "#f8fafc", 1.9);
    if (analysis.ma20_200?.cross_alert_valid && candles.length > 2) {
      const cx = toX(candles.length - 1);
      const cy = toY(analysis.ma20_200.ma20 || candles[candles.length - 1].close);
      ctx.strokeStyle = "#10f59d";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, 7, 0, Math.PI * 2);
      ctx.stroke();
      ctx.lineWidth = 1;
    }
  }
  if (toggles.vwap) {
    drawLine(ser.vwap, "#ffb830", 1.7);
    drawLine(ser.ema9, "#22d3ee", 1.1);
    drawLine(ser.ema21, "#a78bfa", 1.1);
    drawLine(ser.ema50, "#5d7392", 1.0);
  }
  if (toggles.bbst) {
    drawLine(ser.bb_upper, "rgba(93, 115, 146, 0.45)", 0.9);
    drawLine(ser.bb_lower, "rgba(93, 115, 146, 0.45)", 0.9);
    drawLine(ser.supertrend, "#38bdf8", 1.1);
  }

  // Candlesticks
  const bodyW = Math.max(2, stepX * 0.62);
  candles.forEach((c, i) => {
    const x = toX(i);
    const up = c.close >= c.open;
    ctx.strokeStyle = up ? "#10f59d" : "#ff3b5c";
    ctx.fillStyle = up ? "#10f59d" : "#ff3b5c";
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
      ctx.fillStyle = p.direction === "BULLISH" ? "#10f59d" : "#ff3b5c";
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
    drawTradeLvl(dec.entry, "#22d3ee", "ENTRY");
    drawTradeLvl(dec.sl, "#ff3b5c", "SL");
    drawTradeLvl(dec.t1, "#10f59d", "T1");
    if (dec.t2) drawTradeLvl(dec.t2, "#10f59d", "T2");
  }

    // Crosshair
  if (hoverIdx >= 0 && hoverIdx < candles.length) {
    const hx = toX(hoverIdx);
    ctx.strokeStyle = "rgba(216, 230, 248, 0.35)";
    ctx.setLineDash([2, 2]);
    ctx.beginPath();
    ctx.moveTo(hx, padT);
    ctx.lineTo(hx, h - padB);
    ctx.stroke();
    ctx.setLineDash([]);
  }
}
