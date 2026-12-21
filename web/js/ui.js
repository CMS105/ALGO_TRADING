/**
 * web/js/ui.js
 * Shared institutional UI primitives: Toasts, Plain-English (i) Popovers,
 * Top-Pick Setup Detail Sheet, 3-Step First-Visit Onboarding Modal, and Safe Error Boundary.
 */

import { esc, fmtINR, fmtLevel, fmtCompactINR, buildPlainEnglishWhy, JARGON_GLOSSARY, DHANVIX_FULL_LOGO } from "/js/branding.js";

export function showToast(message, tone = "gold") {
  const stack = document.getElementById("dx-toast-stack");
  if (!stack) return;
  const el = document.createElement("div");
  el.className = `dx-toast tone-${tone}`;
  el.setAttribute("role", "status");
  el.textContent = message;
  stack.appendChild(el);
  requestAnimationFrame(() => el.classList.add("show"));
  setTimeout(() => {
    el.classList.remove("show");
    setTimeout(() => el.remove(), 220);
  }, 3400);
}

/** Global lightweight popover for all plain-English (i) jargon tooltips */
export function initTooltips() {
  const pop = document.getElementById("dx-tooltip-pop");
  if (!pop) return;

  const hide = () => pop.classList.add("hidden");
  document.addEventListener("click", (e) => {
    const btn = e.target.closest?.("[data-jargon]");
    if (!btn) {
      if (!e.target.closest?.("#dx-tooltip-pop")) hide();
      return;
    }
    e.stopPropagation();
    const term = btn.dataset.jargon;
    const text = JARGON_GLOSSARY[term] || `${term}: technical indicator metric.`;
    pop.innerHTML = `<div class="dx-pop-title">${esc(term)}</div><div class="dx-pop-body">${esc(text)}</div>`;
    pop.classList.remove("hidden");
    const r = btn.getBoundingClientRect();
    const px = Math.max(12, Math.min(window.innerWidth - 276, r.left - 110));
    const py = Math.min(window.innerHeight - 130, r.bottom + 8);
    pop.style.left = `${px}px`;
    pop.style.top = `${py}px`;
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") hide();
  });
}

/** Resolve live Risk Agent capital, configured risk %, and INR risk budget from backend state. */
export function getRiskSizingProfile(state) {
  const dr = state?.daily_risk || {};
  const cap = Math.max(1000, Number(dr.capital_inr || 100000));
  const rawPct = Number(dr.max_risk_per_trade_pct ?? 1.25);
  const maxRiskPct = Math.min(2.0, Math.max(0.1, Number.isFinite(rawPct) ? rawPct : 1.25));
  const rawBudget = dr.risk_budget_per_trade_inr != null
    ? Number(dr.risk_budget_per_trade_inr)
    : cap * (maxRiskPct / 100);
  const riskBudget = Math.max(1, Number.isFinite(rawBudget) ? rawBudget : cap * (maxRiskPct / 100));
  return { cap, maxRiskPct, riskBudget };
}

/** Compute 1X Cash & Risk-Budget capped safe share quantity matching RiskAgent.evaluate_trade. */
export function computeSafeSetupQty(state, entry, sl) {
  const { cap, riskBudget } = getRiskSizingProfile(state);
  const ePx = Number(entry || 0);
  const slPx = Number(sl || 0);
  const riskPerShare = Math.max(0.05, Math.abs(ePx - slPx));
  return Math.max(
    1,
    Math.min(
      Math.floor(cap / Math.max(1, ePx)),
      Math.floor(riskBudget / riskPerShare)
    )
  );
}

/** Slide-up / Side Sheet inspecting a Top Setup with plain-English "Why?" & actions */
export function openSetupDetailSheet(pick, store, router) {
  const overlay = document.getElementById("dx-detail-overlay");
  const body = document.getElementById("dx-detail-body");
  if (!overlay || !body || !pick) return;

  const { cap, maxRiskPct, riskBudget } = getRiskSizingProfile(store.state);
  const hasLevels = pick.signal_active && Number(pick.entry) > 0;
  const entry = hasLevels ? Number(pick.entry) : null;
  const sl = hasLevels && Number(pick.sl || pick.stop_loss) > 0 ? Number(pick.sl || pick.stop_loss) : null;
  const t1 = hasLevels && Number(pick.t1 || pick.target_1) > 0 ? Number(pick.t1 || pick.target_1) : null;
  const t2 = hasLevels && Number(pick.t2 || pick.target_2) > 0 ? Number(pick.t2 || pick.target_2) : null;
  const rawDir = String(pick.direction || "").toUpperCase();
  const dir = (rawDir === "LONG" || rawDir === "SHORT")
    ? rawDir
    : (String(pick.candidate_direction || (pick.bias === "BEARISH" ? "SHORT" : (t1 > 0 && entry > 0 && t1 < entry ? "SHORT" : "LONG"))).toUpperCase() === "SHORT" ? "SHORT" : "LONG");
  const qtySafe = hasLevels ? computeSafeSetupQty(store.state, entry, sl) : 0;
  const chargesEst = hasLevels ? Math.max(8, Math.round(qtySafe * entry * 0.0008)) : null;
  const analysis = store.state?.analysis?.symbol === pick.symbol ? store.state.analysis : null;
  const whyText = buildPlainEnglishWhy(pick, analysis);

  overlay.dataset.liveSheetSym = String(pick.symbol || "").toUpperCase();
  overlay._livePick = { ...pick };

  body.innerHTML = `
    <div class="dx-sheet-head">
      <div>
        <span class="dx-badge ${dir === "SHORT" ? "neg" : "pos"}">${esc(dir)} ${rawDir === "WAIT" ? "WATCH" : "SETUP"}</span>
        <h2 class="dx-sheet-title">${esc(pick.symbol)} <span class="dx-mono" data-sheet-field="ltp">${fmtINR(pick.ltp)}</span></h2>
        <div class="dx-muted-sm">${esc(pick.name || pick.symbol)} · ${esc(pick.sector || "NSE Cash EQ")}</div>
      </div>
      <button type="button" class="dx-icon-btn" id="btn-sheet-close" aria-label="Close setup details">✕</button>
    </div>

    <div class="dx-why-box">
      <div class="dx-label-sm">PLAIN-ENGLISH SUMMARY · WHY THIS TRADE?</div>
      <p>${esc(whyText)}</p>
    </div>

    <div class="dx-stat-grid">
      <div class="dx-stat"><span class="dx-k">Entry Point (frozen)</span><strong class="dx-v" data-sheet-field="entry">${fmtLevel(entry)}</strong></div>
      <div class="dx-stat"><span class="dx-k">Stop Loss</span><strong class="dx-v neg" data-sheet-field="sl">${fmtLevel(sl)}</strong></div>
      <div class="dx-stat"><span class="dx-k">Target 1</span><strong class="dx-v pos" data-sheet-field="t1">${fmtLevel(t1)}</strong></div>
      <div class="dx-stat"><span class="dx-k">Target 2</span><strong class="dx-v pos" data-sheet-field="t2">${fmtLevel(t2)}</strong></div>
      <div class="dx-stat"><span class="dx-k">${maxRiskPct}% Risk Qty (1X Cash)</span><strong class="dx-v gold" data-sheet-field="qty">${qtySafe ? `${qtySafe} shares` : "—"}</strong></div>
      <div class="dx-stat"><span class="dx-k">Risk : Reward</span><strong class="dx-v" data-sheet-field="rr">${pick.rr ? `1:${pick.rr}` : "—"}</strong></div>
      <div class="dx-stat"><span class="dx-k">Agreement Confidence</span><strong class="dx-v">${pick.confidence ? `${pick.confidence}%` : "—"}</strong></div>
      <div class="dx-stat"><span class="dx-k">Est. Charges (STT/Brok)</span><strong class="dx-v" data-sheet-field="charges">${chargesEst ? fmtCompactINR(chargesEst) : "—"}</strong></div>
    </div>

    <div class="dx-muted-sm">
      Note: ${maxRiskPct}% max risk budget is ${fmtCompactINR(riskBudget)} on ${fmtCompactINR(cap)} capital. Decision-support only — verify chart before placing manual cash order.
    </div>

    <div class="dx-sheet-actions">
      <button type="button" class="dx-btn-gold" id="btn-sheet-validate">Validate setup</button>
      <button type="button" class="dx-btn-outline" id="btn-sheet-chart">Open Pro Chart</button>
    </div>
    <div id="dx-sheet-result" class="dx-muted-sm"></div>
  `;

  overlay.classList.remove("hidden");
  const close = () => {
    overlay.classList.add("hidden");
    delete overlay.dataset.liveSheetSym;
    delete overlay._livePick;
  };
  document.getElementById("btn-sheet-close")?.addEventListener("click", close);
  overlay.onclick = (e) => { if (e.target === overlay) close(); };

  document.getElementById("btn-sheet-validate")?.addEventListener("click", async () => {
    const cur = overlay._livePick || pick;
    const cEntry = Number(cur.entry || cur.ltp || 0);
    const cSl = Number(cur.sl || cur.stop_loss || 0);
    const cT1 = Number(cur.t1 || cur.target_1 || cur.expected_high || 0);
    const cT2 = Number(cur.t2 || cur.target_2 || cT1);
    const cQty = computeSafeSetupQty(store.state, cEntry, cSl);
    const out = await store.evaluateRisk({
      symbol: cur.symbol,
      side: dir,
      entry_price: cEntry,
      stop_loss: cSl,
      target_1: cT1,
      target_2: cT2,
      qty: cQty,
    });
    const el = document.getElementById("dx-sheet-result");
    if (out.ok) {
      el.innerHTML = `<span class="pos">Approved by Risk Agent: ${out.qty} shares · Est Charges ${fmtINR(out.charges_inr)}</span>`;
      showToast(`${cur.symbol} validated (${out.qty} shares)`, "pos");
    } else {
      el.innerHTML = `<span class="neg">Vetoed: ${esc(out.error || "Risk rule violated")}</span>`;
      showToast(`${cur.symbol} blocked by Risk Agent`, "neg");
    }
  });

  document.getElementById("btn-sheet-chart")?.addEventListener("click", async () => {
    close();
    await store.analyzeSymbol(pick.symbol);
    router.navigate("pro-chart");
  });
}

export function syncSetupDetailSheetLive(pick, store) {
  const overlay = document.getElementById("dx-detail-overlay");
  if (!overlay || overlay.classList.contains("hidden") || !pick) return;
  const sym = String(pick.symbol || "").toUpperCase();
  if (!sym || overlay.dataset.liveSheetSym !== sym) return;
  overlay._livePick = { ...pick };
  const hasLevels = pick.signal_active && Number(pick.entry) > 0;
  const entry = hasLevels ? Number(pick.entry) : null;
  const sl = hasLevels && Number(pick.sl || pick.stop_loss) > 0 ? Number(pick.sl || pick.stop_loss) : null;
  const t1 = hasLevels && Number(pick.t1 || pick.target_1) > 0 ? Number(pick.t1 || pick.target_1) : null;
  const t2 = hasLevels && Number(pick.t2 || pick.target_2) > 0 ? Number(pick.t2 || pick.target_2) : null;
  const qtySafe = hasLevels ? computeSafeSetupQty(store.state, entry, sl) : 0;
  const chargesEst = hasLevels ? Math.max(8, Math.round(qtySafe * entry * 0.0008)) : null;
  const setTxt = (field, txt) => {
    const el = overlay.querySelector(`[data-sheet-field="${field}"]`);
    if (el) el.textContent = txt;
  };
  setTxt("ltp", fmtINR(pick.ltp));
  setTxt("entry", fmtLevel(entry));
  setTxt("sl", fmtLevel(sl));
  setTxt("t1", fmtLevel(t1));
  setTxt("t2", fmtLevel(t2));
  setTxt("qty", qtySafe ? `${qtySafe} shares` : "—");
  setTxt("rr", pick.rr ? `1:${pick.rr}` : "—");
  setTxt("charges", chargesEst ? fmtCompactINR(chargesEst) : "—");
}

/** 3-Step First-Visit Onboarding Modal requiring explicit risk disclosure acknowledgment */
export function maybeShowOnboarding(store) {
  if (store.prefs.onboarded) return;
  const overlay = document.getElementById("dx-onboard-overlay");
  const body = document.getElementById("dx-onboard-body");
  if (!overlay || !body) return;

  let step = 1;
  let draftCap = Number(store.state?.daily_risk?.capital_inr || 100000);
  let draftMode = store.prefs.mode || "beginner";
  let draftAck = false;

  const renderStep = () => {
    if (step === 1) {
      body.innerHTML = `
        <div style="display:flex;align-items:center;gap:14px;margin-bottom:10px;">
          ${DHANVIX_FULL_LOGO}
          <div>
            <div class="dx-ob-step">STEP 1 OF 3 · WHAT DHANVIX IS &amp; ISN'T</div>
            <h2 style="margin:4px 0 0;">Institutional Decision Support — Not Auto-Trading</h2>
          </div>
        </div>
        <p class="dx-ob-copy">
          DHANVIX analyzes live NSE Cash Equities (no F&amp;O) across news, chart structure, moving averages, and risk rules.
        </p>
        <ul class="dx-ob-list">
          <li><strong>No automatic order execution:</strong> You remain in 100% control of every trade in your broker.</li>
          <li><strong>Market risk:</strong> Intraday cash trading carries capital loss risk. Past or simulated backtests do not guarantee future results.</li>
        </ul>
        <div class="dx-ob-actions">
          <button type="button" class="dx-btn-gold" id="ob-next">Continue</button>
        </div>
      `;
      document.getElementById("ob-next").onclick = () => { step = 2; renderStep(); };
    } else if (step === 2) {
      body.innerHTML = `
        <div class="dx-ob-step">STEP 2 OF 3 · CAPITAL &amp; SAFETY BUDGET</div>
        <h2>Configure Your Starting Capital (1X Cash Default)</h2>
        <p class="dx-ob-copy">Position sizes cap maximum loss per setup at <strong>1% of your capital</strong>. Cash mode (1X) is selected by default for safety.</p>
        <label class="dx-field">
          <span>Trading Capital (INR ₹)</span>
          <input type="number" id="ob-cap-input" value="${draftCap}" min="1000" step="500"/>
        </label>
        <div class="dx-ob-actions">
          <button type="button" class="dx-btn-ghost" id="ob-back">Back</button>
          <button type="button" class="dx-btn-gold" id="ob-next">Next</button>
        </div>
      `;
      document.getElementById("ob-back").onclick = () => { step = 1; renderStep(); };
      document.getElementById("ob-next").onclick = () => {
        draftCap = Math.max(1000, Number(document.getElementById("ob-cap-input").value) || 100000);
        step = 3;
        renderStep();
      };
    } else {
      body.innerHTML = `
        <div class="dx-ob-step">STEP 3 OF 3 · EXPERIENCE LEVEL &amp; DISCLOSURE</div>
        <h2>Choose View Complexity &amp; Confirm</h2>
        <div class="dx-seg-row">
          <button type="button" class="dx-seg-btn ${draftMode === "beginner" ? "active" : ""}" id="ob-m-beg">
            <strong>Beginner Mode (Recommended)</strong>
            <span>Clear verdicts, 3 key numbers &amp; plain English.</span>
          </button>
          <button type="button" class="dx-seg-btn ${draftMode === "pro" ? "active" : ""}" id="ob-m-pro">
            <strong>Pro Mode</strong>
            <span>Full 6-factor matrix, SMC zones, MA slopes &amp; audit logs.</span>
          </button>
        </div>
        <label class="dx-check-row">
          <input type="checkbox" id="ob-ack-chk" ${draftAck ? "checked" : ""}/>
          <span>I understand DHANVIX is an educational decision-support tool, not registered investment advice, and intraday trading involves risk of capital loss.</span>
        </label>
        <div class="dx-ob-actions">
          <button type="button" class="dx-btn-ghost" id="ob-back">Back</button>
          <button type="button" class="dx-btn-gold" id="ob-finish" ${draftAck ? "" : "disabled"}>Enter Platform</button>
        </div>
      `;
      document.getElementById("ob-m-beg").onclick = () => { draftMode = "beginner"; renderStep(); };
      document.getElementById("ob-m-pro").onclick = () => { draftMode = "pro"; renderStep(); };
      const chk = document.getElementById("ob-ack-chk");
      chk.onchange = () => {
        draftAck = chk.checked;
        document.getElementById("ob-finish").disabled = !draftAck;
      };
      document.getElementById("ob-back").onclick = () => { step = 2; renderStep(); };
      document.getElementById("ob-finish").onclick = async () => {
        if (!draftAck) return;
        store.setPref({ mode: draftMode, onboarded: true, leverageOptIn: false });
        await store.updateCapital(draftCap, 1.0).catch(() => null);
        overlay.classList.add("hidden");
        showToast("Welcome to DHANVIX", "gold");
      };
    }
  };

  overlay.classList.remove("hidden");
  renderStep();
}

/** Global Error Boundary wrapper for any view render function */
export function safeRenderWidget(mountEl, renderFn) {
  if (!mountEl) return;
  try {
    renderFn();
  } catch (err) {
    console.error("Widget error boundary caught:", err);
    mountEl.innerHTML = `
      <div class="dx-card dx-error-card">
        <h3>Unable to display this section</h3>
        <p class="dx-muted-sm">${esc(err?.message || "Unexpected rendering error.")}</p>
        <button type="button" class="dx-btn-gold" onclick="location.reload()">Retry</button>
      </div>`;
  }
}
