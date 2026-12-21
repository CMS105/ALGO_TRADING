/**
 * web/js/views_ai_model.js — #/ai-model
 *
 * The AI model's own tab, deliberately separate from Home / Top Picks.
 * Shows: AI top-3 predictions (experimental/shadow), training status,
 * points earned/lost, day-by-day accuracy ledger, and how much weight
 * the model currently gives each agent. Empty states are honest:
 * before enough paper trades resolve, this tab says so instead of
 * inventing accuracy.
 */

import { esc } from "/js/branding.js";

function fmt(v, digits = 2) {
  if (v == null || Number.isNaN(Number(v))) return "—";
  return Number(v).toFixed(digits);
}

export function mountAiModel(mountEl) {
  mountEl.innerHTML = `<div class="dx-card"><p>Loading AI model…</p></div>`;

  fetch("/api/ai-model")
    .then((r) => r.json())
    .then((data) => render(mountEl, data))
    .catch(() => {
      mountEl.innerHTML = `<div class="dx-card"><h1 class="dx-h1">AI Model</h1>
        <p>Could not load AI model data. The main Top Picks are unaffected.</p></div>`;
    });

  return () => {};
}

function render(mountEl, d) {
  const top3 = d.ai_top3 || {};
  const preds = top3.predictions || [];
  const ledger = d.daily_accuracy || [];
  const weights = d.agent_weights || {};
  const promo = d.promotion || {};

  const predRows = preds.length
    ? preds.map((p, i) => `
        <tr>
          <td>${i + 1}</td><td><strong>${esc(p.symbol)}</strong></td>
          <td>${esc(p.direction)}</td>
          <td>${p.predicted_prob == null ? "—" : fmt(p.predicted_prob * 100, 1) + "%"}</td>
          <td>${fmt(p.entry)}</td><td>${fmt(p.sl)}</td><td>${fmt(p.t1)}</td>
        </tr>`).join("")
    : `<tr><td colspan="7">${esc(top3.empty_reason || "No AI predictions yet.")}</td></tr>`;

  const ledgerRows = ledger.length
    ? ledger.map((r) => `
        <tr><td>${esc(r.trade_date)}</td><td>${r.resolved}</td>
        <td>${r.accuracy_pct == null ? "—" : fmt(r.accuracy_pct, 1) + "%"}</td>
        <td>${fmt(r.expectancy_r, 3)}R</td><td>${fmt(r.points, 0)}</td></tr>`).join("")
    : `<tr><td colspan="5">No resolved days yet. Accuracy appears here after paper trades close.</td></tr>`;

  const weightRows = Object.entries(weights).length
    ? Object.entries(weights)
        .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
        .map(([name, w]) => `<tr><td>${esc(name)}</td><td>${fmt(w, 3)}</td></tr>`).join("")
    : `<tr><td colspan="2">Weights appear after first training.</td></tr>`;

  mountEl.innerHTML = `
    <div class="dx-card">
      <h1 class="dx-h1">AI Model <span class="dx-badge gold">EXPERIMENTAL / SHADOW</span></h1>
      <p>${esc(d.how_it_learns || "")}</p>
      <p>Model: <strong>${esc(d.model_version)}</strong> ·
         Last trained: ${esc(d.last_trained_ist || "never")} ·
         Experiences: ${d.experiences_resolved}/${d.experiences_total} resolved ·
         Points today: <strong>${fmt(d.points_today, 0)}</strong> ·
         Points total: <strong>${fmt(d.points_total, 0)}</strong></p>
      <p>Promotion gates: ${promo.promoted ? "PASSED" : "not passed — shadow only, main Top Picks unaffected"}
         (resolved ${promo.resolved ?? 0}/100, expectancy ${fmt(promo.expectancy_r, 3)}R)</p>
    </div>

    <div class="dx-card">
      <h2>AI Top 3 Predictions</h2>
      <p>${esc(top3.label || "")}</p>
      <table class="dx-table"><thead><tr>
        <th>#</th><th>Symbol</th><th>Direction</th><th>Model probability</th>
        <th>Entry</th><th>SL</th><th>Target</th></tr></thead>
        <tbody>${predRows}</tbody></table>
    </div>

    <div class="dx-card">
      <h2>Accuracy, day by day</h2>
      <table class="dx-table"><thead><tr>
        <th>Date</th><th>Resolved</th><th>Accuracy</th><th>Expectancy</th><th>Points</th>
        </tr></thead><tbody>${ledgerRows}</tbody></table>
    </div>

    <div class="dx-card">
      <h2>How much the model trusts each agent</h2>
      <p>Weights are learned from outcomes: agents whose view preceded
         profitable paper trades gain weight, agents linked to losses lose it.</p>
      <table class="dx-table"><thead><tr><th>Agent</th><th>Weight</th></tr></thead>
        <tbody>${weightRows}</tbody></table>
    </div>`;
}
