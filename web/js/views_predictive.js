/**
 * web/js/views_predictive.js
 * Lazy view renderers for DHANVIX Predictive Chart Engine & Evidence-First Research:
 *   - #/predictive-analytics : Future candle chart, cones, Bullish/Base/Bearish scenarios,
 *                              multi-agent evidence, SMC/pattern forecasts, replay & paper confirmation.
 *   - #/prediction-performance : Accuracy metrics, calibration, breakdowns, drift & governance.
 */

import { esc, fmtINR, fmtPct } from "/js/branding.js";
import { showToast, safeRenderWidget } from "/js/ui.js";
import { drawPredictiveCanvasChart } from "/js/charts_predictive.js";

const FRESH_BADGE = {
  LIVE: "pos",
  DELAYED: "gold",
  HISTORICAL: "neutral",
  STALE: "neg",
  UNAVAILABLE: "neg",
};

function statusBadgeCls(st) {
  const s = String(st || "").toUpperCase();
  if (s === "APPROVED" || s === "VALIDATED" || s === "OK" || s === "CONFIRMED_PATTERN") return "pos";
  if (s === "NEEDS_REVIEW" || s === "REJECTED" || s === "ROLLED_BACK" || s === "BEARISH") return "neg";
  if (s === "BULLISH") return "pos";
  return "gold";
}

function fmtNum(v, digits = 2, prefix = "") {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return `${prefix}${Number(v).toFixed(digits)}`;
}

/* ═══════════════ ROUTE: #/predictive-analytics ═══════════════ */
export function mountPredictiveAnalytics(mountEl, store, router) {
  let activeSym = store.state?.active_symbol || "RELIANCE";
  let exchange = store.state?.analysis?.exchange || "NSE";
  let timeframe = "15m";
  let horizon = 8;
  let modelFamily = "ensemble_quantile";
  let researchMode = true;
  let notifyTelegram = false;

  let forecast = null;
  let analysisCandles = [];
  let explanation = null;
  let replayData = null;
  let replayDate = new Date(Date.now() - 86400000).toISOString().slice(0, 10);
  let tabMode = "FORECAST"; // FORECAST | REPLAY
  let overlayOpts = {
    showCones: true,
    showScenarios: true,
    showSmc: true,
    activeScenario: "ALL",
  };
  let hoverKey = null;
  let selectedKey = null;
  let chartLayout = { hitItems: [] };
  let busy = false;
  let paperModalOpen = false;
  let ro = null;

  const drawCanvas = () => {
    const canvas = mountEl.querySelector("#dx-pred-canvas");
    if (!canvas) return;
    if (tabMode === "REPLAY" && replayData) {
      chartLayout = drawPredictiveCanvasChart(canvas, {
        historicalCandles: replayData.historical_candles || [],
        forecastCandles: replayData.predicted_candles || [],
        actualFutureCandles: replayData.actual_future_candles || [],
        scenarios: [],
        smcPredictions: [],
        showCones: overlayOpts.showCones,
        showScenarios: false,
        showSmc: false,
        hoverKey,
        selectedKey,
        replayMode: true,
      });
      return;
    }
    const candles = (analysisCandles && analysisCandles.length)
      ? analysisCandles
      : (store.state?.analysis?.symbol === activeSym ? (store.state?.analysis?.candles || []) : []);
    chartLayout = drawPredictiveCanvasChart(canvas, {
      historicalCandles: candles,
      forecastCandles: forecast?.candles || [],
      scenarios: forecast?.scenarios || [],
      smcPredictions: forecast?.smc_predictions || [],
      showCones: overlayOpts.showCones,
      showScenarios: overlayOpts.showScenarios,
      showSmc: overlayOpts.showSmc,
      activeScenario: overlayOpts.activeScenario,
      hoverKey,
      selectedKey,
      replayMode: false,
    });
  };

  const loadLatest = async (sym = activeSym, tf = timeframe) => {
    busy = true;
    render();
    try {
      const [fcRes, anRes] = await Promise.all([
        store.getPrediction(sym, tf, false, exchange).catch(() => null),
        store._apiJson(`/api/analyze?symbol=${encodeURIComponent(sym)}&tf=${encodeURIComponent(tf === "4h" ? "1h" : tf)}`).catch(() => null),
      ]);
      forecast = fcRes?.forecast || null;
      if (anRes?.candles?.length) analysisCandles = anRes.candles;
      else if (store.state?.analysis?.symbol === sym) analysisCandles = store.state.analysis.candles || [];
      else analysisCandles = [];
      explanation = null;
      selectedKey = null;
    } catch (err) {
      showToast(`Forecast load warning: ${err.message}`, "neg");
    } finally {
      busy = false;
      render();
    }
  };

  const runGenerate = async () => {
    busy = true;
    tabMode = "FORECAST";
    render();
    try {
      const res = await store.generatePrediction({
        symbol: activeSym,
        exchange,
        timeframe,
        horizon: Number(horizon),
        model_family: modelFamily,
        research_mode: researchMode,
        notify_telegram: notifyTelegram,
      });
      if (!res?.ok) {
        showToast(res?.error || "Forecast blocked by data validation", "neg");
      } else {
        forecast = res.forecast;
        explanation = null;
        selectedKey = null;
        if (!analysisCandles.length || store.state?.analysis?.symbol !== activeSym) {
          const anRes = await store._apiJson(`/api/analyze?symbol=${encodeURIComponent(activeSym)}&tf=${encodeURIComponent(timeframe === "4h" ? "1h" : timeframe)}`).catch(() => null);
          if (anRes?.candles?.length) analysisCandles = anRes.candles;
        }
        showToast(`Generated ${horizon}-bar ${timeframe} forecast for ${activeSym} (${res.forecast?.model_version})`, "pos");
      }
    } catch (err) {
      showToast(`Generate failed: ${err.message}`, "neg");
    } finally {
      busy = false;
      render();
    }
  };

  const runReplay = async () => {
    busy = true;
    tabMode = "REPLAY";
    render();
    try {
      const res = await store.getPredictionReplay({
        symbol: activeSym,
        replay_date: replayDate,
        exchange,
        timeframe,
        horizon: Number(horizon),
      });
      if (!res?.ok) {
        showToast(res?.error || "Replay unavailable for this date", "neg");
      } else {
        replayData = res;
        showToast(`Causal replay computed as of ${res.replay_cutoff_ts}`, "gold");
      }
    } catch (err) {
      showToast(`Replay error: ${err.message}`, "neg");
    } finally {
      busy = false;
      render();
    }
  };

  const inspectElement = async (hit) => {
    if (!forecast || !hit) return;
    selectedKey = hit.key;
    drawCanvas();
    try {
      const res = await store.getPredictionExplanation(activeSym, {
        timeframe: forecast.timeframe,
        forecast_id: forecast.forecast_id,
        element_type: hit.type,
        step_index: hit.stepIndex,
        scenario_type: hit.scenarioType,
      });
      if (res?.ok) {
        explanation = res;
        const box = mountEl.querySelector("#pred-drilldown-box");
        if (box) box.innerHTML = renderDrilldownInner(explanation);
      }
    } catch (err) {
      showToast(`Explanation load error: ${err.message}`, "neg");
    }
  };

  const renderDrilldownInner = (exp) => {
    if (!exp) {
      return `<p class="dx-muted-sm">Click any translucent future candle (+1..+N), Bullish/Base/Bearish scenario label, or [HYP] SMC box on the chart to inspect exact model rationale and invalidation conditions.</p>`;
    }
    return `
      <div class="dx-row-gap" style="justify-content:space-between;flex-wrap:wrap;margin-bottom:8px;">
        <strong>${esc(exp.title || "Selected Forecast Element")}</strong>
        <span class="dx-badge gold">ID ${esc(exp.forecast_id)} · ${esc(exp.model_version)}</span>
      </div>
      <p style="margin:4px 0 8px;">${esc(exp.why_estimated || "")}</p>
      <div class="dx-grid-2" style="gap:10px;">
        <div>
          <div class="dx-muted-sm"><strong>Influencing Features:</strong></div>
          <ul class="dx-list" style="margin:4px 0;">
            ${(exp.influencing_features || []).slice(0, 4).map((f) => `<li><code>${esc(f.feature || f.name || "")}</code> = ${esc(String(f.value ?? f.importance ?? ""))}</li>`).join("") || "<li>Quantile baseline features</li>"}
          </ul>
          <div class="dx-muted-sm" style="margin-top:6px;"><strong>Supporting Evidence:</strong></div>
          <ul class="dx-list" style="margin:4px 0;">
            ${(exp.supporting_evidence || []).slice(0, 4).map((s) => `<li>${esc(s)}</li>`).join("") || "<li>None listed</li>"}
          </ul>
        </div>
        <div>
          <div class="dx-muted-sm"><strong>Invalidation Conditions:</strong></div>
          <ul class="dx-list" style="margin:4px 0;">
            ${(exp.invalidation_conditions || []).slice(0, 3).map((x) => `<li class="neg">${esc(x)}</li>`).join("") || "<li>Standard ATR stop bound</li>"}
          </ul>
          <div class="dx-muted-sm" style="margin-top:6px;"><strong>Assumptions That Could Fail:</strong></div>
          <ul class="dx-list" style="margin:4px 0;">
            ${(exp.assumptions_that_could_fail || []).slice(0, 3).map((x) => `<li>${esc(x)}</li>`).join("") || "<li>Regime stability assumption</li>"}
          </ul>
        </div>
      </div>
    `;
  };

  const renderPaperModal = () => {
    if (!paperModalOpen || !forecast) return "";
    const ltp = Number(forecast.starting_price || 0);
    const candles = forecast.candles || [];
    const lastClose = candles.length ? Number(candles[candles.length - 1].predicted_close) : ltp;
    const isBull = (forecast.prob_bullish || 0) >= (forecast.prob_bearish || 0);
    const dir = isBull ? "BUY" : "SELL";
    const bandLo = candles.length ? Number(candles[candles.length - 1].quantile_80_lower) : ltp * 0.99;
    const bandHi = candles.length ? Number(candles[candles.length - 1].quantile_80_upper) : ltp * 1.01;
    const slDefault = isBull ? Math.min(ltp * 0.99, bandLo) : Math.max(ltp * 1.01, bandHi);
    const t1Default = isBull ? Math.max(ltp * 1.015, lastClose) : Math.min(ltp * 0.985, lastClose);
    const t2Default = isBull ? Math.max(t1Default * 1.01, bandHi) : Math.min(t1Default * 0.99, bandLo);

    return `
      <div class="dx-sheet-overlay" id="pred-paper-overlay">
        <div class="dx-modal" role="dialog" aria-modal="true" aria-labelledby="pred-paper-title">
          <div class="dx-card-head">
            <h2 id="pred-paper-title">Create Paper Trade from Validated Forecast</h2>
            <button type="button" class="dx-mini-sq" id="pred-paper-close" aria-label="Close modal">✕</button>
          </div>
          <div class="dx-warn-box" style="margin-bottom:12px;">
            <div><strong>Manual Review Required (ALLOW_LIVE_ORDERS=false):</strong> Proposed levels pass through the DHANVIX Risk Agent &amp; Paper Trading Engine only. Real broker orders are strictly disabled.</div>
            <div class="dx-muted-sm" style="margin-top:4px;">Forecast ID: <code>${esc(forecast.forecast_id)}</code> · Generated: ${esc(forecast.forecast_timestamp)} · Freshness: <strong>${esc(forecast.data_freshness_label)}</strong></div>
          </div>
          <form id="pred-paper-form" class="dx-form-grid">
            <label class="dx-field">
              <span>Direction</span>
              <select id="pp-dir">
                <option value="BUY" ${dir === "BUY" ? "selected" : ""}>LONG (BUY)</option>
                <option value="SELL" ${dir === "SELL" ? "selected" : ""}>SHORT (SELL)</option>
              </select>
            </label>
            <label class="dx-field"><span>Entry Price (₹)</span><input type="number" step="0.05" id="pp-entry" value="${ltp.toFixed(2)}" required/></label>
            <label class="dx-field"><span>Stop Loss (₹)</span><input type="number" step="0.05" id="pp-sl" value="${slDefault.toFixed(2)}" required/></label>
            <label class="dx-field"><span>Target 1 (₹)</span><input type="number" step="0.05" id="pp-t1" value="${t1Default.toFixed(2)}" required/></label>
            <label class="dx-field"><span>Target 2 (₹)</span><input type="number" step="0.05" id="pp-t2" value="${t2Default.toFixed(2)}" required/></label>
            <label class="dx-check-row dx-col-span">
              <input type="checkbox" id="pp-confirm" required/>
              <span>I confirm these manual paper parameters and authorize Risk Agent submission.</span>
            </label>
            <div class="dx-row-gap dx-col-span" style="justify-content:flex-end;">
              <button type="button" class="dx-btn-outline" id="pred-paper-cancel">Cancel</button>
              <button type="submit" class="dx-btn-gold">Submit Paper Position</button>
            </div>
          </form>
        </div>
      </div>
    `;
  };

  const render = () => safeRenderWidget(mountEl, () => {
    const fc = forecast;
    const ev = fc?.evidence || {};
    const obsFacts = ev.observed_facts || {};
    const qOut = ev.quantitative_model_outputs || {};
    const freshCls = FRESH_BADGE[String(fc?.data_freshness_label || "DELAYED").toUpperCase()] || "gold";
    const calibrated = Boolean(qOut.interval_calibrated || (fc?.candles || []).some((c) => c.interval_calibrated));
    const pBull = Number(fc?.prob_bullish || 0) * 100;
    const pSide = Number(fc?.prob_sideways || 0) * 100;
    const pBear = Number(fc?.prob_bearish || 0) * 100;
    const expRetPct = Number(fc?.expected_return || 0) * 100;
    const expVolPct = Number(fc?.expected_volatility || 0) * 100;
    const syms = ["RELIANCE", "TCS", "HDFCBANK", "INFY", "ICICIBANK", "SBIN", "TATAMOTORS", "ADANIPOWER"];
    if (!syms.includes(activeSym)) syms.unshift(activeSym);

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Predictive Chart Engine &amp; Evidence Research</h1>
          <p class="dx-sub">Multi-horizon numerical candlestick forecasts, conformal uncertainty cones, conditional scenarios &amp; multi-agent verification. Decision-support only.</p>
        </div>
        <div class="dx-row-gap" style="flex-wrap:wrap;">
          <a href="#/prediction-performance" class="dx-btn-outline dx-btn-sm">Prediction Performance</a>
          <button type="button" class="dx-btn-outline dx-btn-sm" id="pred-pro-link">Open in Pro Chart</button>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="pred-gen-btn" ${busy ? "disabled" : ""}>${busy ? "Computing..." : "Generate Forecast"}</button>
        </div>
      </div>

      <section class="dx-card" style="margin-bottom:14px;">
        <div class="dx-row-gap" style="flex-wrap:wrap;justify-content:space-between;">
          <div class="dx-row-gap" style="flex-wrap:wrap;">
            ${syms.slice(0, 6).map((s) => `<button type="button" class="dx-pill ${s === activeSym ? "active" : ""}" data-pred-sym="${esc(s)}">${esc(s)}</button>`).join("")}
            <form class="dx-inline-search" id="pred-sym-form">
              <input type="text" id="pred-sym-in" placeholder="Symbol (e.g. HAL)" value="${esc(activeSym)}" maxlength="18"/>
              <button type="submit" class="dx-btn-outline dx-btn-sm">Load</button>
            </form>
          </div>
          <div class="dx-row-gap" style="flex-wrap:wrap;">
            <select id="pred-ex" class="dx-input" style="width:82px;">
              <option value="NSE" ${exchange === "NSE" ? "selected" : ""}>NSE</option>
              <option value="BSE" ${exchange === "BSE" ? "selected" : ""}>BSE</option>
            </select>
            <select id="pred-tf" class="dx-input" style="width:90px;">
              ${["5m", "15m", "30m", "1h", "4h", "1d", "1wk"].map((tf) => `<option value="${tf}" ${timeframe === tf ? "selected" : ""}>${tf.toUpperCase()}</option>`).join("")}
            </select>
            <select id="pred-hor" class="dx-input" style="width:105px;">
              ${[4, 6, 8, 12, 16].map((h) => `<option value="${h}" ${Number(horizon) === h ? "selected" : ""}>${h} bars</option>`).join("")}
            </select>
            <select id="pred-mod" class="dx-input" style="width:170px;">
              <option value="ensemble_quantile" ${modelFamily === "ensemble_quantile" ? "selected" : ""}>Ensemble Quantile</option>
              <option value="gradient_boosting_quantile" ${modelFamily === "gradient_boosting_quantile" ? "selected" : ""}>GBM Quantile</option>
              <option value="random_forest" ${modelFamily === "random_forest" ? "selected" : ""}>Random Forest</option>
              <option value="linear_baseline" ${modelFamily === "linear_baseline" ? "selected" : ""}>Ridge Baseline</option>
            </select>
          </div>
        </div>
        ${fc ? `
        <div class="dx-kv-strip" style="margin-top:10px;">
          <span>Data State: <strong class="dx-badge ${freshCls}">${esc(fc.data_freshness_label || "DELAYED")}</strong></span>
          <span>Source: <strong>${esc(fc.data_provider)}</strong> @ <strong>${esc(fc.data_timestamp)}</strong></span>
          <span>Model: <strong>${esc(fc.model_version)}</strong> <span class="dx-badge ${statusBadgeCls(fc.forecast_status)}">${esc(fc.forecast_status)}</span></span>
          <span>Regime: <strong>${esc(fc.regime)}</strong></span>
          <span>Intervals: <strong class="dx-badge ${calibrated ? "pos" : "gold"}">${calibrated ? "CONFORMAL CALIBRATED" : "EXPERIMENTAL UNVALIDATED"}</strong></span>
          <span>Expires: <strong>${esc(fc.expires_at_ist)}</strong></span>
        </div>` : `<div class="dx-muted-sm" style="margin-top:10px;">No stored forecast loaded for ${esc(activeSym)} (${esc(timeframe)}). Click <strong>Generate Forecast</strong> to train &amp; project chronologically validated candles.</div>`}
      </section>

      ${fc ? `
      <div class="dx-kpi-grid" style="margin-bottom:14px;">
        <div class="dx-kpi"><span>Starting Price</span><strong>${fmtINR(fc.starting_price)}</strong></div>
        <div class="dx-kpi"><span>Expected Move (${fc.horizon} bars)</span><strong class="${expRetPct >= 0 ? "pos" : "neg"}">${expRetPct >= 0 ? "+" : ""}${expRetPct.toFixed(2)}%</strong></div>
        <div class="dx-kpi"><span>Forecast Volatility</span><strong>${expVolPct.toFixed(2)}%</strong></div>
        <div class="dx-kpi"><span>Upward Direction Prob*</span><strong class="pos">${pBull.toFixed(1)}%</strong></div>
        <div class="dx-kpi"><span>Sideways Direction Prob*</span><strong class="gold">${pSide.toFixed(1)}%</strong></div>
        <div class="dx-kpi"><span>Downward Direction Prob*</span><strong class="neg">${pBear.toFixed(1)}%</strong></div>
      </div>
      <div class="dx-muted-sm" style="margin:-8px 0 12px 2px;">*Directional class probabilities estimate outcome likelihood across the forecast horizon — NEVER guaranteed profitable trades.</div>
      ` : ""}

      <section class="dx-card" style="margin-bottom:14px;">
        <div class="dx-card-head" style="flex-wrap:wrap;gap:8px;">
          <div class="dx-row-gap">
            <button type="button" class="dx-pill ${tabMode === "FORECAST" ? "active" : ""}" id="pred-tab-fc">Live Forecast Chart</button>
            <button type="button" class="dx-pill ${tabMode === "REPLAY" ? "active" : ""}" id="pred-tab-rep">Historical Forecast Replay</button>
          </div>
          <div class="dx-row-gap" style="flex-wrap:wrap;">
            <label class="dx-check-row"><input type="checkbox" id="opt-cones" ${overlayOpts.showCones ? "checked" : ""}/><span>50/80/90% Cones</span></label>
            <label class="dx-check-row"><input type="checkbox" id="opt-scen" ${overlayOpts.showScenarios ? "checked" : ""}/><span>Scenarios</span></label>
            <label class="dx-check-row"><input type="checkbox" id="opt-smc" ${overlayOpts.showSmc ? "checked" : ""}/><span>Predicted SMC [HYP]</span></label>
            <select id="opt-sc-filter" class="dx-input" style="width:125px;">
              <option value="ALL" ${overlayOpts.activeScenario === "ALL" ? "selected" : ""}>All Scenarios</option>
              <option value="BULLISH" ${overlayOpts.activeScenario === "BULLISH" ? "selected" : ""}>Bullish Only</option>
              <option value="BASE" ${overlayOpts.activeScenario === "BASE" ? "selected" : ""}>Base Only</option>
              <option value="BEARISH" ${overlayOpts.activeScenario === "BEARISH" ? "selected" : ""}>Bearish Only</option>
            </select>
            ${fc ? `<button type="button" class="dx-btn-gold dx-btn-xs" id="pred-paper-btn">Create Paper Trade from Validated Forecast</button>` : ""}
          </div>
        </div>

        ${tabMode === "REPLAY" ? `
        <div class="dx-row-gap" style="flex-wrap:wrap;margin-bottom:10px;">
          <label class="dx-field" style="flex:0 0 175px;"><span>Historical Cutoff Date</span><input type="date" id="rep-date-in" value="${esc(replayDate)}"/></label>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="rep-run-btn" ${busy ? "disabled" : ""}>Run Causal Replay</button>
          ${replayData?.replay_evaluation ? `
          <div class="dx-kv-strip">
            <span>Causal Guard: <strong class="pos">ZERO FUTURE DATA</strong></span>
            <span>MAE: <strong>₹${Number(replayData.replay_evaluation.mae || 0).toFixed(2)}</strong></span>
            <span>RMSE: <strong>₹${Number(replayData.replay_evaluation.rmse || 0).toFixed(2)}</strong></span>
            <span>80% Cone Coverage: <strong>${replayData.replay_evaluation.coverage_80_pct ?? "—"}%</strong></span>
            <span>Dir Hit: <strong class="${replayData.replay_evaluation.direction_hit ? "pos" : "neg"}">${replayData.replay_evaluation.direction_hit ? "HIT" : "MISS"}</strong></span>
          </div>` : ""}
        </div>` : ""}

        <div class="dx-canvas-box" style="height:370px;"><canvas id="dx-pred-canvas" style="width:100%;height:100%;cursor:pointer;"></canvas></div>
        <div id="pred-drilldown-box" class="dx-why-box" style="margin-top:12px;">${renderDrilldownInner(explanation)}</div>
      </section>

      ${fc ? `
      <div class="dx-grid-3" style="margin-bottom:14px;">
        ${(fc.scenarios || []).map((sc) => `
          <section class="dx-card pred-sc-card" data-sc="${esc(sc.scenario_type)}" style="cursor:pointer;">
            <div class="dx-card-head">
              <h2>${esc(sc.scenario_type)} Scenario</h2>
              <span class="dx-badge ${statusBadgeCls(sc.scenario_type)}">${(Number(sc.calibrated_probability || 0) * 100).toFixed(1)}% ${sc.is_calibrated ? "CAL" : "EXP"}</span>
            </div>
            <div><strong>Range:</strong> ${esc(sc.expected_price_range || "—")}</div>
            <div class="dx-muted-sm" style="margin-top:6px;"><strong>Supporting:</strong> ${(sc.supporting_conditions || [])[0] || "—"}</div>
            <div class="dx-muted-sm neg" style="margin-top:4px;"><strong>Invalidation:</strong> ${(sc.invalidation_conditions || [])[0] || "—"}</div>
          </section>
        `).join("")}
      </div>

      <section class="dx-card" style="margin-bottom:14px;">
        <div class="dx-card-head">
          <h2>Evidence-First AI Research Validation</h2>
          <span class="dx-badge gold">MULTI-AGENT NON-FORCED CONSENSUS</span>
        </div>
        <div class="dx-2col">
          <div>
            <h3>1. Observed Market Facts (${esc(obsFacts.timeframe || fc.timeframe)})</h3>
            <div class="dx-kv-strip" style="margin-bottom:8px;">
              <span>LTP <strong>${fmtINR(obsFacts.starting_price)}</strong></span>
              <span>EMA20 <strong>${fmtINR(obsFacts.ema20)}</strong></span>
              <span>EMA50 <strong>${fmtINR(obsFacts.ema50)}</strong></span>
              <span>VWAP <strong>${fmtINR(obsFacts.vwap)}</strong></span>
              <span>RSI14 <strong>${fmtNum(obsFacts.rsi14, 1)}</strong></span>
              <span>RelVol <strong>${fmtNum(obsFacts.relative_volume, 2)}x</strong></span>
              <span>Daily <strong>${esc(obsFacts.daily_trend || "UNKNOWN")}</strong></span>
            </div>
            <h3>2. Supporting Evidence</h3>
            <ul class="dx-list">${(ev.supporting_evidence || []).map((s) => `<li class="pos">${esc(s)}</li>`).join("") || "<li>None</li>"}</ul>
            <h3>3. Conflicting Evidence &amp; Disagreements</h3>
            <ul class="dx-list">${(ev.conflicting_evidence || []).concat(ev.disagreements || []).map((s) => `<li class="neg">${esc(s)}</li>`).join("") || "<li>No major divergence detected.</li>"}</ul>
          </div>
          <div>
            <h3>4. Multi-Agent Contributions</h3>
            <div class="dx-table-wrap">
              <table class="dx-table">
                <thead><tr><th>Agent</th><th>Stance</th><th>Confidence</th><th>Data Ref</th></tr></thead>
                <tbody>
                  ${(ev.agent_contributions || []).map((ag) => `
                    <tr>
                      <td><strong>${esc(ag.agent)}</strong></td>
                      <td><span class="dx-badge ${statusBadgeCls(ag.bias)}">${esc(ag.bias)}</span></td>
                      <td>${ag.confidence != null ? `${ag.confidence}%` : "N/A"}</td>
                      <td class="dx-muted-sm">${esc(ag.data_reference || ag.summary || "")}</td>
                    </tr>`).join("") || `<tr><td colspan="4" class="dx-muted-sm">No specialist breakdown</td></tr>`}
                </tbody>
              </table>
            </div>
            <h3 style="margin-top:10px;">5. AI Interpretation (Strictly Fact-Grounded)</h3>
            <p class="dx-why-box">${esc(ev.ai_generated_interpretation || "")}</p>
            <h3>Unknown / Unavailable Data</h3>
            <ul class="dx-list dx-muted-sm">${(ev.unknown_or_unavailable_information || []).map((u) => `<li>${esc(u)}</li>`).join("")}</ul>
          </div>
        </div>
      </section>

      <div class="dx-2col">
        <section class="dx-card">
          <div class="dx-card-head">
            <h2>Predictive SMC Events (Hypotheses Only)</h2>
            <span class="dx-badge gold">NOT CONFIRMED</span>
          </div>
          <div class="dx-table-wrap">
            <table class="dx-table">
              <thead><tr><th>Hypothesis</th><th>Zone</th><th>Prob</th><th>Invalidation</th></tr></thead>
              <tbody>
                ${(fc.smc_predictions || []).map((z, idx) => `
                  <tr class="pred-smc-row" data-smc-idx="${idx}" style="cursor:pointer;">
                    <td><strong>${esc(z.event_type)}</strong><div class="dx-muted-sm">${esc(z.direction)} · ${esc(z.classification)}</div></td>
                    <td>${esc(z.price_zone)}</td>
                    <td>${z.scenario_probability != null ? `${(Number(z.scenario_probability) * 100).toFixed(0)}%` : "EXP"}</td>
                    <td class="dx-muted-sm">${esc(z.invalidation)}</td>
                  </tr>`).join("") || `<tr><td colspan="4" class="dx-muted-sm">No SMC zone interactions inside the 80% forecast cone.</td></tr>`}
              </tbody>
            </table>
          </div>
        </section>

        <section class="dx-card">
          <div class="dx-card-head">
            <h2>Chart Pattern Forecasting (3-Stage Lifecycle)</h2>
            <span class="dx-badge neutral">CONFIRMED vs FORMING vs POTENTIAL</span>
          </div>
          <div class="dx-table-wrap">
            <table class="dx-table">
              <thead><tr><th>Pattern</th><th>Stage</th><th>Dir</th><th>Historical Win % (n)</th></tr></thead>
              <tbody>
                ${(fc.pattern_predictions || []).map((p) => `
                  <tr>
                    <td><strong>${esc(p.pattern)}</strong><div class="dx-muted-sm">${esc(p.evidence || "")}</div></td>
                    <td><span class="dx-badge ${statusBadgeCls(p.stage)}">${esc(p.stage)}</span></td>
                    <td>${esc(p.direction)}</td>
                    <td>${p.resolved_expected_rate_pct != null ? `${Number(p.resolved_expected_rate_pct).toFixed(1)}% (n=${p.historical_samples})` : `n=${p.historical_samples || 0}`}</td>
                  </tr>`).join("") || `<tr><td colspan="4" class="dx-muted-sm">No active chart structures forming.</td></tr>`}
              </tbody>
            </table>
          </div>
        </section>
      </div>` : ""}
      ${renderPaperModal()}
    `;

    drawCanvas();

    // Symbol switching
    mountEl.querySelectorAll("[data-pred-sym]").forEach((b) => {
      b.onclick = () => { activeSym = b.dataset.predSym; loadLatest(activeSym, timeframe); };
    });
    mountEl.querySelector("#pred-sym-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      const s = (mountEl.querySelector("#pred-sym-in")?.value || "").trim().toUpperCase();
      if (s) { activeSym = s; loadLatest(activeSym, timeframe); }
    });
    mountEl.querySelector("#pred-ex")?.addEventListener("change", (e) => { exchange = e.target.value; });
    mountEl.querySelector("#pred-tf")?.addEventListener("change", (e) => { timeframe = e.target.value; loadLatest(activeSym, timeframe); });
    mountEl.querySelector("#pred-hor")?.addEventListener("change", (e) => { horizon = Number(e.target.value); });
    mountEl.querySelector("#pred-mod")?.addEventListener("change", (e) => { modelFamily = e.target.value; });
    mountEl.querySelector("#pred-gen-btn")?.addEventListener("click", runGenerate);
    mountEl.querySelector("#pred-pro-link")?.addEventListener("click", async () => {
      await store.analyzeSymbol(activeSym, timeframe === "4h" ? "1h" : timeframe);
      router?.navigate("pro-chart");
    });

    // Tabs & toggles
    mountEl.querySelector("#pred-tab-fc")?.addEventListener("click", () => { tabMode = "FORECAST"; render(); });
    mountEl.querySelector("#pred-tab-rep")?.addEventListener("click", () => { tabMode = "REPLAY"; render(); });
    mountEl.querySelector("#opt-cones")?.addEventListener("change", (e) => { overlayOpts.showCones = e.target.checked; drawCanvas(); });
    mountEl.querySelector("#opt-scen")?.addEventListener("change", (e) => { overlayOpts.showScenarios = e.target.checked; drawCanvas(); });
    mountEl.querySelector("#opt-smc")?.addEventListener("change", (e) => { overlayOpts.showSmc = e.target.checked; drawCanvas(); });
    mountEl.querySelector("#opt-sc-filter")?.addEventListener("change", (e) => { overlayOpts.activeScenario = e.target.value; drawCanvas(); });
    mountEl.querySelector("#rep-date-in")?.addEventListener("change", (e) => { replayDate = e.target.value; });
    mountEl.querySelector("#rep-run-btn")?.addEventListener("click", runReplay);

    // Canvas hover + click hit-testing for candles, scenarios & SMC hypotheses
    const canvas = mountEl.querySelector("#dx-pred-canvas");
    const findHit = (ev) => {
      if (!canvas || !chartLayout?.hitItems?.length) return null;
      const r = canvas.getBoundingClientRect();
      const px = ev.clientX - r.left;
      const py = ev.clientY - r.top;
      return chartLayout.hitItems.find((it) => px >= it.x && px <= it.x + it.w && py >= it.y && py <= it.y + it.h) || null;
    };
    canvas?.addEventListener("mousemove", (ev) => {
      const hit = findHit(ev);
      const nxt = hit ? hit.key : null;
      if (nxt !== hoverKey) {
        hoverKey = nxt;
        drawCanvas();
      }
    });
    canvas?.addEventListener("click", (ev) => {
      const hit = findHit(ev);
      if (hit) inspectElement(hit);
    });

    // Scenario cards & SMC rows also click into explanation
    mountEl.querySelectorAll(".pred-sc-card").forEach((card) => {
      card.addEventListener("click", () => inspectElement({ type: "scenario", key: `scenario:${card.dataset.sc}`, scenarioType: card.dataset.sc }));
    });
    mountEl.querySelectorAll(".pred-smc-row").forEach((row) => {
      row.addEventListener("click", () => inspectElement({ type: "smc", key: `smc:${row.dataset.smcIdx}`, stepIndex: Number(row.dataset.smcIdx) }));
    });

    // Paper Trade confirmation modal
    mountEl.querySelector("#pred-paper-btn")?.addEventListener("click", () => { paperModalOpen = true; render(); });
    mountEl.querySelector("#pred-paper-close")?.addEventListener("click", () => { paperModalOpen = false; render(); });
    mountEl.querySelector("#pred-paper-cancel")?.addEventListener("click", () => { paperModalOpen = false; render(); });
    mountEl.querySelector("#pred-paper-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!forecast) return;
      try {
        const res = await store.createPaperTradeFromForecast({
          forecast_id: forecast.forecast_id,
          direction: mountEl.querySelector("#pp-dir").value,
          entry_price: Number(mountEl.querySelector("#pp-entry").value),
          stop_loss: Number(mountEl.querySelector("#pp-sl").value),
          target_1: Number(mountEl.querySelector("#pp-t1").value),
          target_2: Number(mountEl.querySelector("#pp-t2").value),
          user_confirmed: Boolean(mountEl.querySelector("#pp-confirm").checked),
        });
        if (!res?.ok || !res?.approved) {
          showToast(`Risk Agent vetoed: ${res?.rejection_reason || res?.error || "Rule breach"}`, "neg");
        } else {
          showToast(`Paper position created for ${forecast.symbol} (status: ${res.paper_result?.status})`, "pos");
          paperModalOpen = false;
          await store.refresh?.();
          render();
        }
      } catch (err) {
        showToast(`Paper submission failed: ${err.message}`, "neg");
      }
    });

    if (ro) ro.disconnect();
    const box = mountEl.querySelector("#dx-pred-canvas")?.parentElement;
    if (box && typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(() => drawCanvas());
      ro.observe(box);
    }
  });

  loadLatest(activeSym, timeframe);
  return {
    unmount: () => {
      if (ro) ro.disconnect();
    },
  };
}

/* ═══════════════ ROUTE: #/prediction-performance ═══════════════ */
export function mountPredictionPerformance(mountEl, store) {
  let filterSym = "";
  let filterTf = "";
  let breakdownKey = "by_timeframe";
  let summary = null;
  let models = [];
  let auditLogs = [];
  let busy = false;

  const loadAll = async () => {
    busy = true;
    render();
    try {
      const [perfRes, modRes] = await Promise.all([
        store.getPredictionPerformance(filterSym, filterTf),
        store.getPredictionModels(filterTf),
      ]);
      summary = perfRes?.summary || null;
      models = modRes?.models || [];
      auditLogs = modRes?.audit_logs || [];
    } catch (err) {
      showToast(`Performance load failed: ${err.message}`, "neg");
    } finally {
      busy = false;
      render();
    }
  };

  const renderMetricTable = (bucketsObj) => {
    const entries = Object.entries(bucketsObj || {});
    if (!entries.length) {
      return `<tr><td colspan="9" class="dx-muted-sm">No evaluated outcomes in this grouping yet (unevaluated forecasts are excluded cleanly).</td></tr>`;
    }
    return entries.map(([label, m]) => `
      <tr>
        <td><strong>${esc(label)}</strong></td>
        <td class="num">${m.sample_size}</td>
        <td class="num">${m.directional_accuracy_pct != null ? `${Number(m.directional_accuracy_pct).toFixed(1)}%` : "—"}</td>
        <td class="num">${m.mae != null ? `₹${Number(m.mae).toFixed(2)}` : "—"}</td>
        <td class="num">${m.rmse != null ? `₹${Number(m.rmse).toFixed(2)}` : "—"}</td>
        <td class="num">${m.coverage_50_pct != null ? `${Number(m.coverage_50_pct).toFixed(1)}%` : "—"}</td>
        <td class="num">${m.coverage_80_pct != null ? `${Number(m.coverage_80_pct).toFixed(1)}%` : "—"}</td>
        <td class="num">${m.calibration_error_80_pct != null ? `${Number(m.calibration_error_80_pct).toFixed(1)}%` : "—"}</td>
        <td class="num">${m.brier_score != null ? Number(m.brier_score).toFixed(4) : "—"}</td>
      </tr>`).join("");
  };

  const render = () => safeRenderWidget(mountEl, () => {
    const c = summary?.counts || {};
    const m = summary?.metrics || {};
    const period = summary?.reporting_period || {};
    const defs = summary?.metric_definitions || {};

    mountEl.innerHTML = `
      <div class="dx-page-head">
        <div>
          <h1 class="dx-h1">Prediction Performance &amp; Model Governance</h1>
          <p class="dx-sub">Honest out-of-sample forecast evaluation, probability calibration, benchmark deltas, drift checks &amp; manual approval lifecycle.</p>
        </div>
        <div class="dx-row-gap" style="flex-wrap:wrap;">
          <a href="#/predictive-analytics" class="dx-btn-outline dx-btn-sm">Predictive Chart</a>
          <button type="button" class="dx-btn-gold dx-btn-sm" id="perf-eval-btn" ${busy ? "disabled" : ""}>Evaluate Pending Outcomes</button>
        </div>
      </div>

      <section class="dx-card" style="margin-bottom:14px;">
        <div class="dx-row-gap" style="flex-wrap:wrap;justify-content:space-between;">
          <div class="dx-row-gap" style="flex-wrap:wrap;">
            <input id="perf-sym" class="dx-input" style="width:140px;" placeholder="Symbol (all)" value="${esc(filterSym)}"/>
            <select id="perf-tf" class="dx-input" style="width:120px;">
              <option value="">All TF</option>
              ${["5m", "15m", "30m", "1h", "4h", "1d", "1wk"].map((tf) => `<option value="${tf}" ${filterTf === tf ? "selected" : ""}>${tf.toUpperCase()}</option>`).join("")}
            </select>
            <button type="button" class="dx-btn-outline dx-btn-sm" id="perf-apply-btn">Filter</button>
          </div>
          <div class="dx-muted-sm">Period: <strong>${esc(period.from_date || "—")}</strong> to <strong>${esc(period.to_date || "—")}</strong> · Sample steps: <strong>${m.sample_size || 0}</strong></div>
        </div>
        <div class="dx-kv-strip" style="margin-top:10px;">
          <span>Generated: <strong>${c.generated || 0}</strong></span>
          <span>Evaluated: <strong class="pos">${c.evaluated || 0}</strong></span>
          <span>Pending Evaluation: <strong class="gold">${c.pending_evaluation || 0}</strong></span>
          <span>Expired: <strong>${c.expired || 0}</strong></span>
          <span>Failed: <strong>${c.failed_to_evaluate || 0}</strong></span>
          <span>Invalid Data: <strong class="neg">${c.invalid_bad_data || 0}</strong></span>
        </div>
      </section>

      <div class="dx-kpi-grid" style="margin-bottom:14px;">
        <div class="dx-kpi"><span>Directional Accuracy (n=${m.sample_size || 0})</span><strong>${m.directional_accuracy_pct != null ? `${Number(m.directional_accuracy_pct).toFixed(1)}%` : "—"}</strong></div>
        <div class="dx-kpi"><span>Price MAE / RMSE</span><strong>${m.mae != null ? `₹${Number(m.mae).toFixed(2)}` : "—"} / ${m.rmse != null ? `₹${Number(m.rmse).toFixed(2)}` : "—"}</strong></div>
        <div class="dx-kpi"><span>Mean Return Error</span><strong>${m.mean_return_error != null ? fmtPct(Number(m.mean_return_error) * 100) : "—"}</strong></div>
        <div class="dx-kpi"><span>50% / 80% / 90% Coverage</span><strong>${m.coverage_50_pct ?? "—"}% / ${m.coverage_80_pct ?? "—"}% / ${m.coverage_90_pct ?? "—"}%</strong></div>
        <div class="dx-kpi"><span>Mean 80% Width / Cal Err</span><strong>${m.mean_interval_width_80 != null ? `₹${Number(m.mean_interval_width_80).toFixed(2)}` : "—"} / ${m.calibration_error_80_pct != null ? `${m.calibration_error_80_pct}%` : "—"}</strong></div>
        <div class="dx-kpi"><span>Brier Score</span><strong>${m.brier_score != null ? Number(m.brier_score).toFixed(4) : "—"}</strong></div>
      </div>

      <section class="dx-card" style="margin-bottom:14px;">
        <div class="dx-card-head" style="flex-wrap:wrap;gap:8px;">
          <h2>Accuracy Breakdown (Evaluated Samples Only)</h2>
          <div class="dx-row-gap" style="flex-wrap:wrap;">
            ${[
              ["by_timeframe", "Timeframe"],
              ["by_symbol", "Stock"],
              ["by_sector", "Sector"],
              ["by_regime", "Regime"],
              ["by_model_version", "Model Version"],
            ].map(([k, lbl]) => `<button type="button" class="dx-pill ${breakdownKey === k ? "active" : ""}" data-bk="${k}">${lbl}</button>`).join("")}
          </div>
        </div>
        <div class="dx-table-wrap">
          <table class="dx-table">
            <thead>
              <tr><th>Group</th><th class="num">Steps (n)</th><th class="num">Dir Acc</th><th class="num">MAE</th><th class="num">RMSE</th><th class="num">Cov 50%</th><th class="num">Cov 80%</th><th class="num">Cal Err 80%</th><th class="num">Brier</th></tr>
            </thead>
            <tbody>${renderMetricTable(summary?.[breakdownKey])}</tbody>
          </table>
        </div>
        <div class="dx-muted-sm" style="margin-top:8px;">${esc(defs.directional_accuracy_pct || "")} ${esc(defs.brier_score || "")}</div>
      </section>

      <section class="dx-card" style="margin-bottom:14px;">
        <div class="dx-card-head">
          <h2>Model Versions, Benchmarks &amp; Human Governance</h2>
          <span class="dx-badge neutral">NO AUTO-PROMOTION</span>
        </div>
        <div class="dx-table-wrap">
          <table class="dx-table">
            <thead><tr><th>Version &amp; Model</th><th>TF</th><th>OOS MAE vs Last-Price</th><th>80% Cov</th><th>Drift</th><th>Approval</th><th>Human Governance Actions</th></tr></thead>
            <tbody>
              ${models.map((mod) => {
                const oos = mod.out_of_sample_metrics || {};
                const cmp = mod.benchmark_comparison || {};
                const lp = cmp.last_price || {};
                return `
                  <tr>
                    <td><strong>${esc(mod.version)}</strong><div class="dx-muted-sm">${esc(mod.model_name)} · n_test=${oos.sample_size || 0}</div></td>
                    <td>${esc(mod.timeframe)}</td>
                    <td>₹${fmtNum(oos.mae, 2)} <span class="dx-muted-sm">(LP ₹${fmtNum(lp.mae, 2)})</span></td>
                    <td>${oos.coverage_80_pct != null ? `${Number(oos.coverage_80_pct).toFixed(1)}%` : "—"}</td>
                    <td><span class="dx-badge ${statusBadgeCls(mod.drift_status)}">${esc(mod.drift_status || "OK")}</span></td>
                    <td><span class="dx-badge ${statusBadgeCls(mod.approval_status)}">${esc(mod.approval_status)}</span></td>
                    <td>
                      <div class="dx-row-gap">
                        ${mod.approval_status !== "APPROVED" ? `<button type="button" class="dx-btn-outline dx-btn-xs mod-act" data-ver="${esc(mod.version)}" data-act="request-approval">Request Approval</button>` : ""}
                        ${mod.approval_status !== "APPROVED" ? `<button type="button" class="dx-btn-gold dx-btn-xs mod-act" data-ver="${esc(mod.version)}" data-act="approve">Approve</button>` : ""}
                        ${mod.approval_status !== "ROLLED_BACK" ? `<button type="button" class="dx-btn-ghost dx-btn-xs mod-act" data-ver="${esc(mod.version)}" data-act="rollback">Rollback</button>` : ""}
                      </div>
                    </td>
                  </tr>`;
              }).join("") || `<tr><td colspan="7" class="dx-muted-sm">No trained forecasting model versions yet. Generate a forecast in Predictive Analytics first.</td></tr>`}
            </tbody>
          </table>
        </div>
      </section>

      <section class="dx-card">
        <div class="dx-card-head"><h2>Governance &amp; Forecast Audit Log</h2></div>
        <div class="dx-table-wrap">
          <table class="dx-table">
            <thead><tr><th>Timestamp</th><th>Event</th><th>Model</th><th>Actor</th><th>Detail</th></tr></thead>
            <tbody>
              ${auditLogs.map((l) => `
                <tr>
                  <td class="dx-muted-sm">${esc(l.created_at)}</td>
                  <td>${esc(l.event_type)}</td>
                  <td><code>${esc(l.model_version)}</code></td>
                  <td>${esc(l.actor)}</td>
                  <td class="dx-muted-sm">${esc(l.detail)}</td>
                </tr>`).join("") || `<tr><td colspan="5" class="dx-muted-sm">No audit events recorded yet.</td></tr>`}
            </tbody>
          </table>
        </div>
      </section>
    `;

    mountEl.querySelector("#perf-apply-btn")?.addEventListener("click", () => {
      filterSym = (mountEl.querySelector("#perf-sym")?.value || "").trim().toUpperCase();
      filterTf = mountEl.querySelector("#perf-tf")?.value || "";
      loadAll();
    });
    mountEl.querySelector("#perf-eval-btn")?.addEventListener("click", async () => {
      busy = true; render();
      try {
        const res = await store.evaluatePredictions(25);
        showToast(`Checked ${res.checked}: evaluated=${res.evaluated}, expired=${res.expired}, invalid=${res.invalid}`, "pos");
        await loadAll();
      } catch (err) {
        showToast(`Evaluation error: ${err.message}`, "neg");
      } finally { busy = false; render(); }
    });
    mountEl.querySelectorAll("[data-bk]").forEach((b) => {
      b.onclick = () => { breakdownKey = b.dataset.bk; render(); };
    });
    mountEl.querySelectorAll(".mod-act").forEach((b) => {
      b.onclick = async () => {
        const ver = b.dataset.ver;
        const act = b.dataset.act;
        if (act === "approve" && !window.confirm(`Confirm human approval for forecasting model ${ver}?`)) return;
        if (act === "rollback" && !window.confirm(`Confirm rollback of forecasting model ${ver}?`)) return;
        try {
          await store.governPredictionModel(ver, act, { actor: "operator", confirm: true, notes: `UI ${act}` });
          showToast(`Model ${ver} -> ${act}`, "pos");
          await loadAll();
        } catch (err) {
          showToast(`Governance action failed: ${err.message}`, "neg");
        }
      };
    });
  });

  loadAll();
  return { unmount: () => {} };
}
