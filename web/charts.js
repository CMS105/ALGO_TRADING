/**
 * web/charts.js
 * High-DPI HTML5 Canvas micro-charts for the NSE Quant Pair Ladder Cockpit.
 */

function prepCanvas(canvas) {
  if (!canvas) return null;
  const rect = canvas.getBoundingClientRect();
  const w = Math.max(60, Math.floor(rect.width));
  const h = Math.max(36, Math.floor(rect.height));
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

export function drawEdgeOscillator(canvas, data) {
  const prep = prepCanvas(canvas);
  if (!prep || !data || data.length < 2) return;
  const { ctx, w, h } = prep;
  drawGrid(ctx, w, h, 3, 6);

  const vals = data.flatMap((d) => [d.edge, d.fast, d.slow]);
  const minV = Math.min(...vals, -2.5);
  const maxV = Math.max(...vals, 6.0);
  const range = Math.max(1, maxV - minV);
  const toY = (v) => h - 6 - ((v - minV) / range) * (h - 12);
  const toX = (i) => (i / (data.length - 1)) * w;

  // Shaded cyan/red fill around zero line
  const zeroY = toY(0);
  ctx.beginPath();
  ctx.moveTo(0, zeroY);
  data.forEach((d, i) => ctx.lineTo(toX(i), toY(d.fast)));
  ctx.lineTo(w, zeroY);
  ctx.closePath();
  const grad = ctx.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, "rgba(34, 211, 238, 0.25)");
  grad.addColorStop(0.6, "rgba(34, 211, 238, 0.05)");
  grad.addColorStop(1, "rgba(255, 59, 92, 0.2)");
  ctx.fillStyle = grad;
  ctx.fill();

  // Slow line (crimson)
  ctx.beginPath();
  data.forEach((d, i) => (i === 0 ? ctx.moveTo(toX(i), toY(d.slow)) : ctx.lineTo(toX(i), toY(d.slow))));
  ctx.strokeStyle = "#ff3b5c";
  ctx.lineWidth = 1.25;
  ctx.stroke();

  // Fast line (cyan)
  ctx.beginPath();
  data.forEach((d, i) => (i === 0 ? ctx.moveTo(toX(i), toY(d.fast)) : ctx.lineTo(toX(i), toY(d.fast))));
  ctx.strokeStyle = "#22d3ee";
  ctx.lineWidth = 1.3;
  ctx.stroke();

  // Upper edge capture curve (amber)
  ctx.beginPath();
  data.forEach((d, i) => (i === 0 ? ctx.moveTo(toX(i), toY(d.edge)) : ctx.lineTo(toX(i), toY(d.edge))));
  ctx.strokeStyle = "#ffb830";
  ctx.lineWidth = 1.8;
  ctx.stroke();
}

export function drawLadderWalk(canvas, ladderCurve, cap) {
  const prep = prepCanvas(canvas);
  if (!prep || !ladderCurve || ladderCurve.length === 0) return;
  const { ctx, w, h } = prep;
  drawGrid(ctx, w, h, 2, 4);

  const maxLots = Math.max(...ladderCurve.map((p) => p.cum_lots), 10);
  const pts = ladderCurve.map((p, i) => ({
    x: 6 + (i / Math.max(1, ladderCurve.length - 1)) * (w - 14),
    y: h - 5 - (p.cum_lots / maxLots) * (h - 12),
    within: p.within_cap,
    pairCost: p.pair_cost,
  }));

  // Gradient fill under cumulative ask depth curve
  ctx.beginPath();
  ctx.moveTo(pts[0].x, h);
  pts.forEach((pt) => ctx.lineTo(pt.x, pt.y));
  ctx.lineTo(pts[pts.length - 1].x, h);
  ctx.closePath();
  const grad = ctx.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, "rgba(56, 189, 248, 0.38)");
  grad.addColorStop(1, "rgba(56, 189, 248, 0.02)");
  ctx.fillStyle = grad;
  ctx.fill();

  ctx.beginPath();
  pts.forEach((pt, i) => (i === 0 ? ctx.moveTo(pt.x, pt.y) : ctx.lineTo(pt.x, pt.y)));
  ctx.strokeStyle = "#38bdf8";
  ctx.lineWidth = 1.8;
  ctx.stroke();

  // Cutoff amber marker where pair_cost crosses cap
  let cutoffIdx = pts.findLastIndex((pt) => pt.within);
  if (cutoffIdx < 0) cutoffIdx = 0;
  const cutPt = pts[cutoffIdx];

  ctx.beginPath();
  ctx.arc(cutPt.x, cutPt.y, 4, 0, Math.PI * 2);
  ctx.fillStyle = "#ffb830";
  ctx.shadowBlur = 8;
  ctx.shadowColor = "#ffb830";
  ctx.fill();
  ctx.shadowBlur = 0;
}

export function drawLiquidityCapture(canvas, data) {
  const prep = prepCanvas(canvas);
  if (!prep || !data || data.length < 2) return;
  const { ctx, w, h } = prep;
  drawGrid(ctx, w, h, 2, 4);

  const maxD = Math.max(...data.flatMap((d) => [d.ce_depth, d.pe_depth]), 200);
  const toY = (v) => h - 4 - (v / maxD) * (h - 10);
  const toX = (i) => (i / (data.length - 1)) * w;

  // CE depth (emerald fill)
  ctx.beginPath();
  ctx.moveTo(0, h);
  data.forEach((d, i) => ctx.lineTo(toX(i), toY(d.ce_depth)));
  ctx.lineTo(w, h);
  ctx.closePath();
  ctx.fillStyle = "rgba(16, 245, 157, 0.16)";
  ctx.fill();

  ctx.beginPath();
  data.forEach((d, i) => (i === 0 ? ctx.moveTo(toX(i), toY(d.ce_depth)) : ctx.lineTo(toX(i), toY(d.ce_depth))));
  ctx.strokeStyle = "#10f59d";
  ctx.lineWidth = 1.4;
  ctx.stroke();

  // PE depth (crimson)
  ctx.beginPath();
  data.forEach((d, i) => (i === 0 ? ctx.moveTo(toX(i), toY(d.pe_depth)) : ctx.lineTo(toX(i), toY(d.pe_depth))));
  ctx.strokeStyle = "#ff3b5c";
  ctx.lineWidth = 1.3;
  ctx.stroke();
}

export function drawLateEntry(canvas, data) {
  const prep = prepCanvas(canvas);
  if (!prep || !data || data.length < 2) return;
  const { ctx, w, h } = prep;
  drawGrid(ctx, w, h, 2, 4);

  const vals = data.flatMap((d) => [d.pair, d.cap]);
  const minV = Math.min(...vals) * 0.92;
  const maxV = Math.max(...vals) * 1.06;
  const range = Math.max(1, maxV - minV);
  const toY = (v) => h - 4 - ((v - minV) / range) * (h - 8);
  const toX = (i) => (i / (data.length - 1)) * w;

  // Dashed Pair Cap reference
  const capY = toY(data[data.length - 1].cap);
  ctx.setLineDash([4, 3]);
  ctx.beginPath();
  ctx.moveTo(0, capY);
  ctx.lineTo(w, capY);
  ctx.strokeStyle = "rgba(255, 184, 48, 0.55)";
  ctx.lineWidth = 1;
  ctx.stroke();
  ctx.setLineDash([]);

  // Pair cost curve
  ctx.beginPath();
  data.forEach((d, i) => (i === 0 ? ctx.moveTo(toX(i), toY(d.pair)) : ctx.lineTo(toX(i), toY(d.pair))));
  ctx.strokeStyle = "#22d3ee";
  ctx.lineWidth = 1.5;
  ctx.stroke();
}

export function drawQuantBands(canvas, hist) {
  const prep = prepCanvas(canvas);
  if (!prep || !hist || hist.length < 3) return;
  const { ctx, w, h } = prep;
  drawGrid(ctx, w, h, 2, 4);

  const minV = Math.min(...hist) - 10;
  const maxV = Math.max(...hist) + 10;
  const range = Math.max(1, maxV - minV);
  const toY = (v) => h - 4 - ((v - minV) / range) * (h - 8);
  const toX = (i) => (i / (hist.length - 1)) * w;

  // Upper/Lower band envelope
  ctx.beginPath();
  hist.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v + 6)) : ctx.lineTo(toX(i), toY(v + 6))));
  for (let i = hist.length - 1; i >= 0; i--) ctx.lineTo(toX(i), toY(hist[i] - 6));
  ctx.closePath();
  ctx.fillStyle = "rgba(167, 139, 250, 0.14)";
  ctx.fill();

  ctx.beginPath();
  hist.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
  ctx.strokeStyle = "#10f59d";
  ctx.lineWidth = 1.5;
  ctx.stroke();
}

export function drawQuantBars(canvas, weights) {
  const prep = prepCanvas(canvas);
  if (!prep || !weights) return;
  const { ctx, w, h } = prep;

  const rowH = h / weights.length;
  ctx.font = "bold 8px monospace";
  weights.forEach((item, idx) => {
    const y = idx * rowH + 2;
    const barH = Math.max(4, rowH - 5);
    ctx.fillStyle = "#7dd3fc";
    ctx.fillText(item.label, 2, y + barH - 1);

    const trackX = 38;
    const trackW = Math.max(20, w - 42);
    ctx.fillStyle = "rgba(56, 189, 248, 0.08)";
    ctx.fillRect(trackX, y, trackW, barH);

    ctx.fillStyle = item.color;
    ctx.fillRect(trackX, y, trackW * Math.max(0.08, Math.min(1, item.val)), barH);
  });
}

export function drawMonteCarloFan(canvas, hist, paths) {
  const prep = prepCanvas(canvas);
  if (!prep || !hist || !paths || !paths.length) return;
  const { ctx, w, h } = prep;
  drawGrid(ctx, w, h, 3, 6);

  const allVals = [...hist, ...paths.flat()];
  const minV = Math.min(...allVals);
  const maxV = Math.max(...allVals);
  const range = Math.max(1, maxV - minV);
  const toY = (v) => h - 5 - ((v - minV) / range) * (h - 10);

  const totalSteps = hist.length + paths[0].length - 1;
  const toX = (idx) => (idx / Math.max(1, totalSteps - 1)) * (w - 4) + 2;

  const fanColors = [
    "#ff3b5c", "#fb7185", "#ffb830", "#f8fafc", "#22d3ee", "#10f59d", "#a78bfa"
  ];

  // Draw historical solid white trajectory
  ctx.beginPath();
  hist.forEach((v, i) => (i === 0 ? ctx.moveTo(toX(i), toY(v)) : ctx.lineTo(toX(i), toY(v))));
  ctx.strokeStyle = "#f1f5f9";
  ctx.lineWidth = 1.8;
  ctx.stroke();

  // Draw rainbow fan-out branches from last historical point
  const startIdx = hist.length - 1;
  paths.forEach((p, pIdx) => {
    ctx.beginPath();
    p.forEach((v, j) => {
      const x = toX(startIdx + j);
      const y = toY(v);
      if (j === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = fanColors[pIdx % fanColors.length];
    ctx.lineWidth = 1.25;
    ctx.globalAlpha = 0.85;
    ctx.stroke();
  });
  ctx.globalAlpha = 1.0;
}

export function drawFillHeatmap(canvas, matrix, rowLabels) {
  const prep = prepCanvas(canvas);
  if (!prep || !matrix || !matrix.length) return;
  const { ctx, w, h } = prep;

  const rows = matrix.length;
  const cols = matrix[0].length;
  const labelW = 68;
  const cellW = (w - labelW - 4) / cols;
  const cellH = (h - 4) / rows;

  ctx.font = "bold 8px monospace";
  for (let r = 0; r < rows; r++) {
    const y = 2 + r * cellH;
    ctx.fillStyle = "#7dd3fc";
    ctx.fillText((rowLabels[r] || "").slice(0, 11), 2, y + cellH * 0.68);

    for (let c = 0; c < cols; c++) {
      const val = matrix[r][c];
      const x = labelW + c * cellW;
      if (val <= 0.02) {
        ctx.fillStyle = "#0b1424";
      } else if (val < 0.45) {
        ctx.fillStyle = `rgba(34, 211, 238, ${0.25 + val})`;
      } else if (val < 0.75) {
        ctx.fillStyle = `rgba(16, 245, 157, ${0.3 + val * 0.6})`;
      } else {
        ctx.fillStyle = `rgba(255, 184, 48, ${0.4 + val * 0.6})`;
      }
      ctx.fillRect(x + 1, y + 1, Math.max(2, cellW - 2), Math.max(2, cellH - 2));
    }
  }
}

export function drawCorrelationMatrix(canvas, matrix) {
  const prep = prepCanvas(canvas);
  if (!prep || !matrix) return;
  const { ctx, w, h } = prep;
  const labels = ["ORB", "VWAP", "ST", "RSI"];
  const n = matrix.length;
  const padL = 28;
  const padT = 12;
  const cw = (w - padL - 2) / n;
  const ch = (h - padT - 2) / n;

  ctx.font = "bold 8px monospace";
  for (let i = 0; i < n; i++) {
    ctx.fillStyle = "#5d7392";
    ctx.fillText(labels[i], padL + i * cw + cw * 0.2, 9);
    ctx.fillText(labels[i], 2, padT + i * ch + ch * 0.65);
    for (let j = 0; j < n; j++) {
      const v = matrix[i][j];
      const x = padL + j * cw;
      const y = padT + i * ch;
      if (v > 0.85) ctx.fillStyle = "rgba(16, 245, 157, 0.85)";
      else if (v > 0.68) ctx.fillStyle = "rgba(34, 211, 238, 0.55)";
      else ctx.fillStyle = "rgba(255, 184, 48, 0.45)";
      ctx.fillRect(x + 1, y + 1, cw - 2, ch - 2);
      ctx.fillStyle = "#03060c";
      ctx.fillText(v.toFixed(2), x + 3, y + ch * 0.68);
    }
  }
}

export function drawProbabilityDensity(canvas, shrunkProb = 49.0) {
  const prep = prepCanvas(canvas);
  if (!prep) return;
  const { ctx, w, h } = prep;
  drawGrid(ctx, w, h, 2, 4);

  const gauss = (x, mu, sig) => Math.exp(-0.5 * Math.pow((x - mu) / sig, 2));
  const steps = 60;
  const muHold = Math.min(0.75, Math.max(0.35, shrunkProb / 100));
  const muDecay = 0.32;

  // Decay bell (crimson)
  ctx.beginPath();
  ctx.moveTo(0, h - 4);
  for (let i = 0; i <= steps; i++) {
    const xNorm = i / steps;
    const yVal = gauss(xNorm, muDecay, 0.14);
    ctx.lineTo(xNorm * w, h - 4 - yVal * (h - 14));
  }
  ctx.lineTo(w, h - 4);
  ctx.closePath();
  ctx.fillStyle = "rgba(255, 59, 92, 0.22)";
  ctx.fill();
  ctx.strokeStyle = "#ff3b5c";
  ctx.lineWidth = 1.4;
  ctx.stroke();

  // Hold EV bell (emerald)
  ctx.beginPath();
  ctx.moveTo(0, h - 4);
  for (let i = 0; i <= steps; i++) {
    const xNorm = i / steps;
    const yVal = gauss(xNorm, muHold, 0.13);
    ctx.lineTo(xNorm * w, h - 4 - yVal * (h - 14));
  }
  ctx.lineTo(w, h - 4);
  ctx.closePath();
  ctx.fillStyle = "rgba(16, 245, 157, 0.22)";
  ctx.fill();
  ctx.strokeStyle = "#10f59d";
  ctx.lineWidth = 1.5;
  ctx.stroke();
}
