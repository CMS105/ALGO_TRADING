/**
 * web/js/ui.js
 * Shared institutional UI primitives: Toasts, Plain-English (i) Popovers,
 * Top-Pick Setup Detail Sheet, 3-Step First-Visit Onboarding Modal, and Safe Error Boundary.
 */

import { esc, fmtINR, fmtCompactINR, buildPlainEnglishWhy, JARGON_GLOSSARY, DHANVIX_FULL_LOGO } from "/js/branding.js";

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

/** Slide-up / Side Sheet inspecting a Top Setup with plain-English "Why?" & actions */
export function openSetupDetailSheet(pick, store, router) {
  const overlay = document.getElementById("dx-detail-overlay");
  const body = document.getElementById("dx-detail-body");
  if (!overlay || !body || !pick) return;

  const cap = Number(store.state?.daily_risk?.capital_inr || 100000);
  const riskBudget = cap * 0.01;
  const entry = Number(pick.entry || pick.ltp || 0);
  const sl = Number(pick.sl || pick.stop_loss || 0);
  const t1 = Number(pick.t1 || pick.target_1 || pick.expected_high || 0);
  const t2 = Number(pick.t2 || pick.target_2 || t1);
  const dir = String(pick.direction || (pick.bias === "BEARISH" ? "SHORT" : "LONG")).toUpperCase();
  const riskPerShare = Math.max(0.05, Math.abs(entry - sl));
  const qty1Pct = Math.max(1, Math.min(Math.floor(cap / Math.max(1, entry)), Math.floor(riskBudget / riskPerShare)));
  const chargesEst = Math.max(8, Math.round(qty1Pct * entry * 0.0008));
  const analysis = store.state?.analysis?.symbol === pick.symbol ? store.state.analysis : null;
  const whyText = buildPlainEnglishWhy(pick, analysis);

  body.innerHTML = `
    <div class="dx-sheet-head">
      <div>
        <span class="dx-badge ${dir === "SHORT" ? "neg" : "pos"}">${esc(dir)} SETUP</span>
        <h2 class="dx-sheet-title">${esc(pick.symbol)} <span class="dx-mono">${fmtINR(pick.ltp || entry)}</span></h2>
        <div class="dx-muted-sm">${esc(pick.name || pick.symbol)} · ${esc(pick.sector || "NSE Cash EQ")}</div>
      </div>
      <button type="button" class="dx-icon-btn" id="btn-sheet-close" aria-label="Close setup details">✕</button>
    </div>

    <div class="dx-why-box">
      <div class="dx-label-sm">PLAIN-ENGLISH SUMMARY · WHY THIS TRADE?</div>
      <p>${esc(whyText)}</p>
    </div>

    <div class="dx-stat-grid">
      <div class="dx-stat"><span class="dx-k">Entry Point</span><strong class="dx-v">${fmtINR(entry)}</strong></div>
      <div class="dx-stat"><span class="dx-k">Stop Loss</span><strong class="dx-v neg">${fmtINR(sl)}</strong></div>
      <div class="dx-stat"><span class="dx-k">Target 1</span><strong class="dx-v pos">${fmtINR(t1)}</strong></div>
      <div class="dx-stat"><span class="dx-k">Target 2</span><strong class="dx-v pos">${fmtINR(t2)}</strong></div>
      <div class="dx-stat"><span class="dx-k">1% Risk Qty (1X Cash)</span><strong class="dx-v gold">${qty1Pct} shares</strong></div>
      <div class="dx-stat"><span class="dx-k">Risk : Reward</span><strong class="dx-v">1:${pick.rr || "2.0"}</strong></div>
      <div class="dx-stat"><span class="dx-k">Agreement Confidence</span><strong class="dx-v">${pick.confidence || 65}%</strong></div>
      <div class="dx-stat"><span class="dx-k">Est. Charges (STT/Brok)</span><strong class="dx-v">${fmtCompactINR(chargesEst)}</strong></div>
    </div>

    <div class="dx-muted-sm">
      Note: 1% max risk budget is ${fmtCompactINR(riskBudget)} on ${fmtCompactINR(cap)} capital. Decision-support only — verify chart before placing manual cash order.
    </div>

    <div class="dx-sheet-actions">
      <button type="button" class="dx-btn-gold" id="btn-sheet-validate">Validate setup</button>
      <button type="button" class="dx-btn-outline" id="btn-sheet-chart">Open Pro Chart</button>
    </div>
    <div id="dx-sheet-result" class="dx-muted-sm"></div>
  `;

  overlay.classList.remove("hidden");
  const close = () => overlay.classList.add("hidden");
  document.getElementById("btn-sheet-close")?.addEventListener("click", close);
  overlay.onclick = (e) => { if (e.target === overlay) close(); };

  document.getElementById("btn-sheet-validate")?.addEventListener("click", async () => {
    const out = await store.evaluateRisk({
      symbol: pick.symbol,
      side: dir,
      entry_price: entry,
      stop_loss: sl,
      target_1: t1,
      target_2: t2,
      qty: qty1Pct,
    });
    const el = document.getElementById("dx-sheet-result");
    if (out.ok) {
      el.innerHTML = `<span class="pos">Approved by Risk Agent: ${out.qty} shares · Est Charges ${fmtINR(out.charges_inr)}</span>`;
      showToast(`${pick.symbol} validated (${out.qty} shares)`, "pos");
    } else {
      el.innerHTML = `<span class="neg">Vetoed: ${esc(out.error || "Risk rule violated")}</span>`;
      showToast(`${pick.symbol} blocked by Risk Agent`, "neg");
    }
  });

  document.getElementById("btn-sheet-chart")?.addEventListener("click", async () => {
    close();
    await store.analyzeSymbol(pick.symbol);
    router.navigate("pro-chart");
  });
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
          DHANVIX BY CMS analyzes live NSE Cash Equities (no F&amp;O) across news, chart structure, moving averages, and risk rules.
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
          <span>I understand DHANVIX BY CMS is an educational decision-support tool, not registered investment advice, and intraday trading involves risk of capital loss.</span>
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
        showToast("Welcome to DHANVIX BY CMS", "gold");
      };
    }
  };

  overlay.classList.remove("hidden");
  renderStep();
}

/** Subtle magnetic tilt, haptic feedback & sharp gold burst animation on interactive controls */
export function initInteractiveShine() {
  document.addEventListener("pointermove", (e) => {
    const btn = e.target.closest?.(".dx-btn-gold");
    if (!btn || e.pointerType !== "mouse") return;
    const r = btn.getBoundingClientRect();
    const dx = Math.max(-3, Math.min(3, ((e.clientX - r.left) / Math.max(1, r.width) - 0.5) * 6));
    const dy = Math.max(-2, Math.min(2, ((e.clientY - r.top) / Math.max(1, r.height) - 0.5) * 4));
    btn.style.setProperty("--dx-mx", `${dx.toFixed(1)}px`);
    btn.style.setProperty("--dx-my", `${dy.toFixed(1)}px`);
  });

  document.addEventListener("pointerout", (e) => {
    const btn = e.target.closest?.(".dx-btn-gold");
    if (btn) {
      btn.style.removeProperty("--dx-mx");
      btn.style.removeProperty("--dx-my");
    }
  });

  document.addEventListener("click", (e) => {
    const interactive = e.target.closest?.(".dx-btn-gold, .dx-btn-outline, .dx-pill, .dx-ai-fab, .dx-mode-badge");
    if (!interactive || interactive.disabled) return;
    if (typeof navigator !== "undefined" && typeof navigator.vibrate === "function") {
      try { navigator.vibrate(8); } catch (_) {}
    }
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) return;
    if (typeof e.clientX === "number" && typeof e.clientY === "number" && (e.clientX || e.clientY)) {
      const fx = document.createElement("span");
      fx.className = "dx-tap-burst";
      fx.style.left = `${e.clientX}px`;
      fx.style.top = `${e.clientY}px`;
      document.body.appendChild(fx);
      setTimeout(() => fx.remove(), 380);
    }
  });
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
