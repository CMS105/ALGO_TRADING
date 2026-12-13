/**
 * web/js/charts_predictive.js
 * Canvas renderer for DHANVIX Predictive Chart Engine:
 *   - Historical candles (opaque) strictly separated from Future projected candles (translucent + dashed)
 *   - 50% / 80% / 90% Probability Cones (clearly marked if experimental/unvalidated)
 *   - Conditional Bullish / Base / Bearish scenario trajectories
 *   - Predictive SMC Overlays ([HYPOTHESIS] tags, never confused with confirmed SMC zones)
 *   - Historical Forecast Replay overlay (Predicted cone vs Realized actual path)
 *   - Clickable hit targets for candles, scenarios, and SMC hypothesis zones
 */

function prepPredCanvas(canvas) {
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(300, canvas.clientWidth || canvas.parentElement?.clientWidth || 720);
  const h = Math.max(220, canvas.clientHeight || canvas.parentElement?.clientHeight || 400);
  if (canvas.width !== Math.floor(w * dpr) || canvas.height !== Math.floor(h * dpr)) {
    canvas.width = Math.floor(w * dpr);
    canvas.height = Math.floor(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);

  const isLight = document.documentElement.dataset.theme === "light";
  const col = isLight
    ? {
        bg: "rgba(255,255,255,0.45)",
        up: "#16A36A",
        down: "#D93838",
        upSoft: "rgba(22, 163, 106, 0.28)",
        downSoft: "rgba(217, 56, 56, 0.28)",
        gold: "#C47408",
        champagne: "#92570A",
        bronze: "#8D561C",
        platinum: "#1F2937",
        neutral: "#5B6472",
        axis: "#374151",
        grid: "rgba(15,23,42,0.08)",
        actualLine: "#0284C7",
        actualFill: "rgba(2, 132, 199, 0.30)",
        cone90: "rgba(196, 116, 8, 0.08)",
        cone80: "rgba(196, 116, 8, 0.14)",
        cone50: "rgba(196, 116, 8, 0.22)",
        divider: "rgba(196, 116, 8, 0.55)",
      }
    : {
        bg: "rgba(8,9,12,0.35)",
        up: "#30D158",
        down: "#FF453A",
        upSoft: "rgba(48, 209, 88, 0.32)",
        downSoft: "rgba(255, 69, 58, 0.32)",
        gold: "#E38B18",
        champagne: "#FCE38E",
        bronze: "#A55B11",
        platinum: "#EFEDE6",
        neutral: "#9CA3AF",
        axis: "#D1D5DB",
        grid: "rgba(255,255,255,0.06)",
        actualLine: "#38BDF8",
        actualFill: "rgba(56, 189, 248, 0.28)",
        cone90: "rgba(227, 139, 24, 0.07)",
        cone80: "rgba(227, 139, 24, 0.14)",
        cone50: "rgba(252, 227, 142, 0.20)",
        divider: "rgba(252, 227, 142, 0.55)",
      };
  return { ctx, w, h, col };
}

function formatShortTime(tsStr) {
  if (!tsStr) return "";
  const s = String(tsStr);
  if (s.includes(" ")) return s.slice(5, 16);
  if (s.includes("T")) return s.slice(5, 16).replace("T", " ");
  return s.slice(0, 16);
}

function drawPolygonBand(ctx, upperPts, lowerPts, fillStyle, strokeStyle = null, dash = []) {
  if (!upperPts.length || upperPts.length !== lowerPts.length) return;
  ctx.save();
  ctx.beginPath();
  upperPts.forEach((p, idx) => (idx === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
  for (let i = lowerPts.length - 1; i >= 0; i--) {
    ctx.lineTo(lowerPts[i].x, lowerPts[i].y);
  }
  ctx.closePath();
  ctx.fillStyle = fillStyle;
  ctx.fill();
  if (strokeStyle) {
    ctx.strokeStyle = strokeStyle;
    ctx.lineWidth = 1;
    if (dash.length) ctx.setLineDash(dash);
    ctx.beginPath();
    upperPts.forEach((p, idx) => (idx === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
    ctx.stroke();
    ctx.beginPath();
    lowerPts.forEach((p, idx) => (idx === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
    ctx.stroke();
    ctx.setLineDash([]);
  }
  ctx.restore();
}

export function drawPredictiveCanvasChart(canvas, opts = {}) {
  const prep = prepPredCanvas(canvas);
  if (!prep) return { hitItems: [] };
  const { ctx, w, h, col } = prep;

  const hist = (opts.historicalCandles || []).slice(-60);
  const future = opts.forecastCandles || [];
  const actualFuture = opts.actualFutureCandles || [];
  const scenarios = opts.scenarios || [];
  const smcPreds = opts.smcPredictions || [];
  const showCones = opts.showCones !== false;
  const showScenarios = opts.showScenarios !== false;
  const showSmc = opts.showSmc !== false;
  const selectedScenario = String(opts.activeScenario || "ALL").toUpperCase();
  const hoverKey = opts.hoverKey || null;
  const selectedKey = opts.selectedKey || null;
  const replayMode = Boolean(opts.replayMode);

  if (!hist.length && !future.length) {
    ctx.fillStyle = col.neutral;
    ctx.font = "12px 'JetBrains Mono', monospace";
    ctx.fillText("Select a symbol and click Generate Forecast to view projected candles & probability cones.", 16, h / 2);
    return { hitItems: [] };
  }

  const totalFuture = Math.max(future.length, actualFuture.length);
  const totalSlots = hist.length + totalFuture;
  const padL = 10;
  const padR = 76;
  const padT = 26;
  const padB = 26;
  const plotW = Math.max(80, w - padL - padR);
  const plotRight = padL + plotW;
  const plotH = Math.max(120, h - padT - padB);
  const plotBot = padT + plotH;

  let minP = Infinity;
  let maxP = -Infinity;
  const expand = (val) => {
    const n = Number(val);
    if (Number.isFinite(n) && n > 0) {
      if (n < minP) minP = n;
      if (n > maxP) maxP = n;
    }
  };
  hist.forEach((c) => { expand(c.high); expand(c.low); });
  future.forEach((c) => {
    expand(c.predicted_high);
    expand(c.predicted_low);
    if (showCones) {
      expand(c.quantile_90_upper || c.quantile_80_upper);
      expand(c.quantile_90_lower || c.quantile_80_lower);
    }
  });
  actualFuture.forEach((c) => { expand(c.high); expand(c.low); });
  if (showScenarios) {
    scenarios.forEach((sc) => {
      if (selectedScenario !== "ALL" && sc.scenario_type !== selectedScenario) return;
      (sc.path || []).forEach((pt) => expand(pt.price));
    });
  }
  if (!Number.isFinite(minP) || !Number.isFinite(maxP) || maxP <= minP) {
    minP = 90;
    maxP = 110;
  }
  const padPrice = (maxP - minP) * 0.08 || 1.0;
  minP -= padPrice;
  maxP += padPrice;

  const toY = (p) => padT + ((maxP - Number(p)) / (maxP - minP)) * plotH;
  const stepX = plotW / Math.max(1, totalSlots);
  const toX = (i) => padL + (i + 0.5) * stepX;

  // Background grid + right INR price axis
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
    ctx.fillText(`₹${p.toFixed(1)}`, plotRight + 6, y + 4);
  }
  ctx.strokeStyle = col.grid;
  ctx.beginPath();
  ctx.moveTo(plotRight, padT);
  ctx.lineTo(plotRight, plotBot);
  ctx.stroke();

  const hitItems = [];
  const histCount = hist.length;
  const bodyW = Math.max(3, Math.min(18, stepX * 0.62));

  // Optional Predicted SMC Hypothesis Bands on future region
  if (showSmc && future.length && smcPreds.length) {
    const fX0 = Math.max(padL, toX(histCount) - stepX * 0.45);
    const fX1 = plotRight - 2;
    smcPreds.slice(0, 4).forEach((z, idx) => {
      const lo = Number(z.zone_low || 0);
      const hi = Number(z.zone_high || lo);
      if (lo <= 0 || hi < minP || lo > maxP) return;
      const yTop = Math.max(padT, toY(Math.max(lo, hi)));
      const yBot = Math.min(plotBot, toY(Math.min(lo, hi)));
      const boxH = Math.max(10, yBot - yTop);
      const key = `smc:${idx}`;
      const isActive = hoverKey === key || selectedKey === key;
      ctx.save();
      ctx.fillStyle = z.direction === "BULLISH" ? "rgba(48, 209, 88, 0.10)" : "rgba(255, 69, 58, 0.10)";
      ctx.fillRect(fX0, yTop, Math.max(24, fX1 - fX0), boxH);
      ctx.strokeStyle = z.direction === "BULLISH" ? col.up : col.down;
      ctx.lineWidth = isActive ? 1.8 : 1.0;
      ctx.setLineDash([4, 3]);
      ctx.strokeRect(fX0, yTop, Math.max(24, fX1 - fX0), boxH);
      ctx.setLineDash([]);
      ctx.fillStyle = z.direction === "BULLISH" ? col.up : col.down;
      ctx.font = "600 9.5px 'JetBrains Mono', monospace";
      const lbl = `[HYP] ${String(z.event_type || "").replace("POTENTIAL_", "").replaceAll("_", " ")}`;
      ctx.fillText(lbl, fX0 + 4, Math.max(padT + 10, yTop + 11));
      ctx.restore();
      hitItems.push({
        type: "smc",
        key,
        stepIndex: idx,
        x: fX0,
        y: yTop,
        w: Math.max(24, fX1 - fX0),
        h: boxH,
        label: lbl,
        data: z,
      });
    });
  }

  // Historical confirmed candlesticks (opaque)
  hist.forEach((c, i) => {
    const x = toX(i);
    const up = Number(c.close) >= Number(c.open);
    const clr = up ? col.up : col.down;
    ctx.strokeStyle = clr;
    ctx.fillStyle = clr;
    ctx.lineWidth = 1.1;
    ctx.beginPath();
    ctx.moveTo(x, toY(c.high));
    ctx.lineTo(x, toY(c.low));
    ctx.stroke();
    const yO = toY(c.open);
    const yC = toY(c.close);
    ctx.fillRect(x - bodyW / 2, Math.min(yO, yC), bodyW, Math.max(1.5, Math.abs(yC - yO)));
  });

  // Boundary vertical divider separating actual vs forecast
  if (histCount > 0 && totalFuture > 0) {
    const divX = padL + histCount * stepX;
    ctx.save();
    ctx.strokeStyle = col.divider;
    ctx.lineWidth = 1.4;
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(divX, padT);
    ctx.lineTo(divX, plotBot);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = col.champagne;
    ctx.font = "700 10px 'JetBrains Mono', monospace";
    ctx.fillText(replayMode ? "REPLAY CUTOFF | REALIZED vs FORECAST" : "ACTUAL | FORECAST HORIZON", Math.max(padL + 4, divX - 96), padT - 8);
    ctx.restore();
  }

  // Probability cones anchored from last historical close (or step 1 open)
  if (showCones && future.length) {
    const anchorX = histCount > 0 ? toX(histCount - 1) : toX(0);
    const anchorPrice = histCount > 0 ? Number(hist[histCount - 1].close) : Number(future[0].predicted_open);
    const anchorPt = { x: anchorX, y: toY(anchorPrice) };

    const buildBand = (hiKey, loKey) => {
      const up = [anchorPt];
      const lo = [anchorPt];
      future.forEach((c, j) => {
        const fx = toX(histCount + j);
        up.push({ x: fx, y: Math.max(padT, toY(c[hiKey] ?? c.predicted_high)) });
        lo.push({ x: fx, y: Math.min(plotBot, toY(c[loKey] ?? c.predicted_low)) });
      });
      return { up, lo };
    };

    const calibrated = future.some((c) => Boolean(c.interval_calibrated));
    const b90 = buildBand("quantile_90_upper", "quantile_90_lower");
    const b80 = buildBand("quantile_80_upper", "quantile_80_lower");
    const b50 = buildBand("quantile_50_upper", "quantile_50_lower");

    drawPolygonBand(ctx, b90.up, b90.lo, col.cone90, calibrated ? "rgba(227,139,24,0.28)" : "rgba(227,139,24,0.18)", [3, 4]);
    drawPolygonBand(ctx, b80.up, b80.lo, col.cone80, "rgba(227,139,24,0.38)", [5, 3]);
    drawPolygonBand(ctx, b50.up, b50.lo, col.cone50);
  }

  // Conditional Scenario Paths (Bullish / Base / Bearish)
  if (showScenarios && scenarios.length && future.length) {
    const scStyle = {
      BULLISH: { color: col.up, dash: [6, 3] },
      BASE: { color: col.champagne, dash: [2, 3] },
      BEARISH: { color: col.down, dash: [6, 3] },
    };
    const anchorX = histCount > 0 ? toX(histCount - 1) : toX(0);
    const anchorY = toY(histCount > 0 ? Number(hist[histCount - 1].close) : Number(future[0].predicted_open));
    scenarios.forEach((sc) => {
      const stype = String(sc.scenario_type || "BASE").toUpperCase();
      if (selectedScenario !== "ALL" && stype !== selectedScenario) return;
      const sty = scStyle[stype] || scStyle.BASE;
      const key = `scenario:${stype}`;
      const isActive = hoverKey === key || selectedKey === key;
      const pts = [{ x: anchorX, y: anchorY }];
      (sc.path || []).forEach((pt, idx) => {
        pts.push({ x: toX(histCount + idx), y: Math.max(padT, Math.min(plotBot, toY(pt.price))) });
      });
      ctx.save();
      ctx.strokeStyle = sty.color;
      ctx.lineWidth = isActive ? 2.6 : 1.5;
      ctx.setLineDash(sty.dash);
      ctx.beginPath();
      pts.forEach((p, idx) => (idx === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
      ctx.stroke();
      ctx.setLineDash([]);
      const lastPt = pts[pts.length - 1];
      if (lastPt) {
        ctx.fillStyle = sty.color;
        ctx.font = "700 9.5px 'JetBrains Mono', monospace";
        ctx.fillText(stype, Math.min(plotRight - 48, lastPt.x - 16), Math.max(padT + 10, lastPt.y - 4));
        hitItems.push({
          type: "scenario",
          key,
          scenarioType: stype,
          x: lastPt.x - 24,
          y: lastPt.y - 14,
          w: 52,
          h: 22,
          label: `${stype} Scenario`,
          data: sc,
        });
      }
      ctx.restore();
    });
  }

  // Translucent Projected Future Candlesticks (NEVER confused with confirmed candles)
  future.forEach((c, j) => {
    const x = toX(histCount + j);
    const o = Number(c.predicted_open);
    const hi = Number(c.predicted_high);
    const lo = Number(c.predicted_low);
    const cl = Number(c.predicted_close);
    const up = cl >= o;
    const strokeClr = up ? col.up : col.down;
    const fillClr = up ? col.upSoft : col.downSoft;
    const key = `candle:${c.step_index || j + 1}`;
    const isActive = hoverKey === key || selectedKey === key;

    ctx.save();
    ctx.strokeStyle = strokeClr;
    ctx.lineWidth = isActive ? 1.8 : 1.1;
    ctx.setLineDash([2, 2]);
    ctx.beginPath();
    ctx.moveTo(x, toY(hi));
    ctx.lineTo(x, toY(lo));
    ctx.stroke();

    const yO = toY(o);
    const yC = toY(cl);
    const topY = Math.min(yO, yC);
    const rectH = Math.max(3, Math.abs(yC - yO));
    ctx.fillStyle = fillClr;
    ctx.fillRect(x - bodyW / 2, topY, bodyW, rectH);
    ctx.strokeStyle = isActive ? col.champagne : strokeClr;
    ctx.setLineDash(isActive ? [] : [3, 2]);
    ctx.strokeRect(x - bodyW / 2, topY, bodyW, rectH);
    ctx.setLineDash([]);

    ctx.fillStyle = isActive ? col.champagne : col.neutral;
    ctx.font = "600 9px 'JetBrains Mono', monospace";
    ctx.fillText(`+${c.step_index || j + 1}`, x - 6, Math.max(padT + 10, toY(hi) - 4));
    ctx.restore();

    hitItems.push({
      type: "candle",
      key,
      stepIndex: Number(c.step_index || j + 1),
      x: x - Math.max(10, stepX * 0.45),
      y: Math.min(toY(hi), topY) - 6,
      w: Math.max(20, stepX * 0.9),
      h: Math.max(24, Math.abs(toY(lo) - toY(hi)) + 12),
      label: `Projected +${c.step_index || j + 1}`,
      data: c,
    });
  });

  // Historical Replay Actual Realized Candlesticks/Path
  if (actualFuture.length) {
    ctx.save();
    ctx.strokeStyle = col.actualLine;
    ctx.lineWidth = 2.0;
    ctx.beginPath();
    actualFuture.forEach((ac, j) => {
      const x = toX(histCount + j);
      const yC = toY(ac.close);
      if (j === 0) ctx.moveTo(x, yC);
      else ctx.lineTo(x, yC);
      // Thin actual candle wick + marker
      ctx.fillStyle = col.actualFill;
      const yO = toY(ac.open);
      ctx.fillRect(x - bodyW * 0.25, Math.min(yO, yC), Math.max(2, bodyW * 0.5), Math.max(2, Math.abs(yC - yO)));
    });
    ctx.stroke();
    actualFuture.forEach((ac, j) => {
      const x = toX(histCount + j);
      const yC = toY(ac.close);
      ctx.fillStyle = col.actualLine;
      ctx.beginPath();
      ctx.arc(x, yC, 3.2, 0, Math.PI * 2);
      ctx.fill();
    });
    const lastAc = actualFuture[actualFuture.length - 1];
    ctx.fillStyle = col.actualLine;
    ctx.font = "700 10px 'JetBrains Mono', monospace";
    ctx.fillText("ACTUAL", Math.min(plotRight - 46, toX(histCount + actualFuture.length - 1) - 18), Math.max(padT + 11, toY(lastAc.close) - 7));
    ctx.restore();
  }

  // Bottom time labels
  ctx.fillStyle = col.neutral;
  ctx.font = "10px 'JetBrains Mono', monospace";
  const timeAnchors = [0, Math.max(0, histCount - 1), totalSlots - 1];
  [...new Set(timeAnchors)].forEach((idx) => {
    const rawC = idx < histCount ? hist[idx] : (future[idx - histCount] || actualFuture[idx - histCount]);
    if (!rawC) return;
    const ts = rawC.time || rawC.timestamp || rawC.predicted_timestamp || "";
    const x = toX(idx);
    ctx.fillText(formatShortTime(ts), Math.max(padL, Math.min(plotRight - 84, x - 28)), h - 7);
  });

  return { hitItems, plotL: padL, plotW, plotRight, padT, plotBot, minP, maxP };
}

/**
 * Draw Pro Chart WITH optional integrated Forecast Overlay (when Show Forecast toggle is active).
 * Leaves standard Pro Chart completely untouched when forecast overlay is disabled.
 */
export function drawProForecastOverlayCanvas(canvas, analysis, forecast, overlayOpts = {}, viewport = {}, hoverKey = null) {
  const histAll = analysis?.candles || [];
  const count = Math.max(16, Math.min(histAll.length || 60, Number(viewport.count || 60)));
  const offR = Math.max(0, Math.min(Math.max(0, histAll.length - count), Number(viewport.offsetRight || 0)));
  const end = Math.max(0, histAll.length - offR);
  const start = Math.max(0, end - count);
  const histSlice = histAll.slice(start, end);

  const layout = drawPredictiveCanvasChart(canvas, {
    historicalCandles: histSlice,
    forecastCandles: forecast?.candles || [],
    scenarios: forecast?.scenarios || [],
    smcPredictions: forecast?.smc_predictions || [],
    showCones: overlayOpts.intervals !== false,
    showScenarios: overlayOpts.scenarios !== false,
    showSmc: overlayOpts.smc !== false,
    activeScenario: overlayOpts.activeScenario || "ALL",
    hoverKey,
    selectedKey: overlayOpts.selectedKey || null,
    replayMode: false,
  });
  return { ...layout, start, end, count: histSlice.length };
}
