/**
 * bg3d.js — Photorealistic 3D Indian Stock Market (Dalal Street NSE / BSE) Environment.
 * Features procedural atmospheric sky dome, Mumbai BSE Phiroze Jeejeebhoy Tower & glass
 * financial skyline with illuminated architectural curtain walls, scrolling 3D curved
 * NSE/BSE ticker arc, reflective floor, 3D lit OHLC candlesticks, volume depth pillars,
 * and brushed metallic-gold TubeGeometry trend ribbons.
 * Uses locally bundled Three.js (/vendor/three.module.min.js).
 */

import * as THREE from "/vendor/three.module.min.js";

function createSkyTexture(isLight) {
  const c = document.createElement("canvas");
  c.width = 16;
  c.height = 512;
  const ctx = c.getContext("2d");
  const g = ctx.createLinearGradient(0, 0, 0, c.height);
  if (isLight) {
    // Rich Mumbai coastal morning sky -> warm Dalal Street golden horizon -> slate floor glow
    g.addColorStop(0.0, "#7fa2c9");
    g.addColorStop(0.32, "#adc5df");
    g.addColorStop(0.50, "#e6d7c3");
    g.addColorStop(0.60, "#f2c68a");
    g.addColorStop(0.75, "#cfd9e6");
    g.addColorStop(1.0, "#9fb1c7");
  } else {
    // Midnight Dalal Street obsidian indigo -> warm bronze/gold city skyline haze
    g.addColorStop(0.0, "#04060d");
    g.addColorStop(0.38, "#091020");
    g.addColorStop(0.54, "#1c1512");
    g.addColorStop(0.62, "#2f1e0e");
    g.addColorStop(0.78, "#0b0e17");
    g.addColorStop(1.0, "#05070c");
  }
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, c.width, c.height);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

function createFacadeTextures(isLight) {
  const w = 512;
  const h = 512;
  const diff = document.createElement("canvas");
  diff.width = w;
  diff.height = h;
  const dctx = diff.getContext("2d");

  const emis = document.createElement("canvas");
  emis.width = w;
  emis.height = h;
  const ectx = emis.getContext("2d");

  dctx.fillStyle = isLight ? "#4b627d" : "#0b111e";
  dctx.fillRect(0, 0, w, h);
  ectx.fillStyle = "#000000";
  ectx.fillRect(0, 0, w, h);

  const cols = 10;
  const rows = 20;
  const cw = w / cols;
  const rh = h / rows;

  let seed = 42;
  const rnd = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    return seed / 4294967296;
  };

  for (let r = 0; r < rows; r++) {
    for (let c = 0; c < cols; c++) {
      const x = c * cw + 4;
      const y = r * rh + 4;
      const bw = cw - 8;
      const bh = rh - 7;
      const p = rnd();
      if (isLight) {
        const g = dctx.createLinearGradient(x, y, x, y + bh);
        g.addColorStop(0, p > 0.65 ? "#dce9f7" : "#7b97b8");
        g.addColorStop(1, p > 0.65 ? "#9cb8d6" : "#4b6685");
        dctx.fillStyle = g;
        dctx.fillRect(x, y, bw, bh);
        if (p > 0.72) {
          ectx.fillStyle = p > 0.88 ? "rgba(255, 224, 150, 0.55)" : "rgba(210, 232, 255, 0.35)";
          ectx.fillRect(x, y, bw, bh);
        }
      } else {
        dctx.fillStyle = p > 0.55 ? "#1b273b" : "#111827";
        dctx.fillRect(x, y, bw, bh);
        if (p > 0.58) {
          ectx.fillStyle = p > 0.86 ? "#fbbf24" : p > 0.72 ? "#fde68a" : "#38bdf8";
          ectx.globalAlpha = p > 0.86 ? 0.82 : 0.42;
          ectx.fillRect(x, y, bw, bh);
          ectx.globalAlpha = 1.0;
        }
      }
    }
  }

  // Crisp steel floor bands
  dctx.fillStyle = isLight ? "#334155" : "#070a12";
  for (let r = 0; r <= rows; r++) {
    dctx.fillRect(0, r * rh - 1.5, w, 3);
  }

  const diffTex = new THREE.CanvasTexture(diff);
  diffTex.wrapS = THREE.RepeatWrapping;
  diffTex.wrapT = THREE.RepeatWrapping;
  const emisTex = new THREE.CanvasTexture(emis);
  emisTex.wrapS = THREE.RepeatWrapping;
  emisTex.wrapT = THREE.RepeatWrapping;
  return { diffTex, emisTex };
}

function createIndianTickerTexture(isLight) {
  const c = document.createElement("canvas");
  c.width = 2048;
  c.height = 128;
  const ctx = c.getContext("2d");

  ctx.fillStyle = isLight ? "rgba(18, 25, 38, 0.86)" : "rgba(8, 11, 20, 0.88)";
  ctx.fillRect(0, 0, c.width, c.height);

  // Top & bottom brushed gold hairline
  ctx.fillStyle = "#d99b26";
  ctx.fillRect(0, 0, c.width, 4);
  ctx.fillRect(0, c.height - 4, c.width, 4);

  const items = [
    { sym: "NIFTY 50", tag: "▲ NSE BENCHMARK", up: true },
    { sym: "SENSEX", tag: "▲ BSE 30 INDEX", up: true },
    { sym: "BANKNIFTY", tag: "▲ FINANCIALS", up: true },
    { sym: "RELIANCE ₹", tag: "▲ ENERGY · TELECOM", up: true },
    { sym: "TCS ₹", tag: "▲ IT SERVICES", up: true },
    { sym: "HDFCBANK ₹", tag: "● BANKING CORE", up: true },
    { sym: "ICICIBANK ₹", tag: "▲ PRIVATE BANK", up: true },
    { sym: "INFY ₹", tag: "▼ TECH ADR", up: false },
    { sym: "SBIN ₹", tag: "▲ PSU BANKING", up: true },
    { sym: "TATAMOTORS ₹", tag: "▲ AUTO EV", up: true },
  ];

  ctx.font = "700 32px 'JetBrains Mono', 'Segoe UI', monospace";
  ctx.textBaseline = "middle";
  let x = 28;
  const y = c.height / 2;
  items.forEach((it) => {
    ctx.fillStyle = "#f8fafc";
    ctx.fillText(it.sym, x, y);
    x += ctx.measureText(it.sym).width + 14;

    ctx.font = "600 24px 'JetBrains Mono', 'Segoe UI', monospace";
    ctx.fillStyle = it.up ? "#34d399" : "#f87171";
    ctx.fillText(it.tag, x, y);
    x += ctx.measureText(it.tag).width + 30;

    ctx.fillStyle = "rgba(217, 155, 38, 0.65)";
    ctx.fillText("◆", x, y);
    x += 36;
    ctx.font = "700 32px 'JetBrains Mono', 'Segoe UI', monospace";
  });

  const tex = new THREE.CanvasTexture(c);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.ClampToEdgeWrapping;
  tex.repeat.set(1.35, 1);
  return tex;
}

export function initBg3D(canvasId = "dx-bg3d") {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return null;

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas,
      alpha: false,
      antialias: true,
      powerPreference: "low-power",
    });
  } catch {
    return null;
  }

  const prefersReducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches ?? false;
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
  renderer.setSize(window.innerWidth, window.innerHeight, false);

  const scene = new THREE.Scene();
  scene.fog = new THREE.FogExp2(0x0b0e17, 0.015);

  const camera = new THREE.PerspectiveCamera(44, window.innerWidth / Math.max(1, window.innerHeight), 0.1, 160);
  camera.position.set(0, 2.6, 20.5);
  camera.lookAt(0, 0.4, -4);

  // Studio + Golden-Hour Mumbai Lighting
  const hemiLight = new THREE.HemisphereLight(0xdbeafe, 0x332418, 0.95);
  const sunLight = new THREE.DirectionalLight(0xffe6b3, 1.85);
  sunLight.position.set(14, 22, 16);
  const rimLight = new THREE.DirectionalLight(0x38bdf8, 0.85);
  rimLight.position.set(-16, 10, -14);
  const bseAccent = new THREE.PointLight(0xf59e0b, 2.2, 26);
  bseAccent.position.set(-8.5, 5.5, -9.5);
  scene.add(hemiLight, sunLight, rimLight, bseAccent);

  // 1. Atmospheric Gradient Sky Dome (100% full-bleed backdrop — zero empty void)
  const skyGeo = new THREE.SphereGeometry(85, 32, 24);
  const skyMat = new THREE.MeshBasicMaterial({ side: THREE.BackSide, depthWrite: false });
  const skyDome = new THREE.Mesh(skyGeo, skyMat);
  scene.add(skyDome);

  // 2. Reflective Dalal Street Trading Floor + Perspective Architectural Grid
  const floorGeo = new THREE.PlaneGeometry(90, 60);
  floorGeo.rotateX(-Math.PI / 2);
  const floorMat = new THREE.MeshStandardMaterial({
    color: 0x0d1320,
    roughness: 0.22,
    metalness: 0.65,
  });
  const floorMesh = new THREE.Mesh(floorGeo, floorMat);
  floorMesh.position.set(0, -4.6, -10);
  scene.add(floorMesh);

  const floorGrid = new THREE.GridHelper(80, 56, 0xd4af37, 0x475569);
  floorGrid.position.set(0, -4.57, -10);
  floorGrid.material.transparent = true;
  floorGrid.material.opacity = 0.28;
  scene.add(floorGrid);

  // 3. Mumbai Dalal Street Skyline: BSE Phiroze Jeejeebhoy Tower + NSE/BKC Skyscrapers
  const skylineGroup = new THREE.Group();
  const facadeMat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    roughness: 0.24,
    metalness: 0.72,
    emissive: new THREE.Color(0xffffff),
    emissiveIntensity: 0.55,
  });
  const trimGoldMat = new THREE.MeshStandardMaterial({
    color: 0xe39b24,
    emissive: 0x7c4a08,
    emissiveIntensity: 0.45,
    roughness: 0.22,
    metalness: 0.88,
  });

  // Hero Landmark: BSE Phiroze Jeejeebhoy Tower (tiered cylinder + iconic cantilevered crown)
  const towerGeos = [];
  const bseGroup = new THREE.Group();
  bseGroup.position.set(-8.8, -4.6, -13.5);
  const bsePodiumGeo = new THREE.CylinderGeometry(2.6, 2.9, 2.2, 8);
  const bseShaftGeo = new THREE.CylinderGeometry(1.55, 1.85, 11.2, 24);
  const bseCrownGeo = new THREE.CylinderGeometry(2.55, 2.15, 0.9, 32);
  const bseHaloGeo = new THREE.TorusGeometry(2.68, 0.08, 12, 48);
  const bseSpireGeo = new THREE.CylinderGeometry(0.06, 0.32, 3.2, 12);
  towerGeos.push(bsePodiumGeo, bseShaftGeo, bseCrownGeo, bseHaloGeo, bseSpireGeo);

  const bsePodium = new THREE.Mesh(bsePodiumGeo, facadeMat);
  bsePodium.position.y = 1.1;
  const bseShaft = new THREE.Mesh(bseShaftGeo, facadeMat);
  bseShaft.position.y = 6.8;
  const bseCrown = new THREE.Mesh(bseCrownGeo, trimGoldMat);
  bseCrown.position.y = 11.6;
  const bseHalo = new THREE.Mesh(bseHaloGeo, trimGoldMat);
  bseHalo.rotation.x = Math.PI / 2;
  bseHalo.position.y = 11.8;
  const bseSpire = new THREE.Mesh(bseSpireGeo, trimGoldMat);
  bseSpire.position.y = 13.7;
  bseGroup.add(bsePodium, bseShaft, bseCrown, bseHalo, bseSpire);
  skylineGroup.add(bseGroup);

  // Flanking NSE / BKC Financial District Glass Towers
  const towerSpecs = [
    { x: -24, z: -18, w: 3.4, h: 12.5, d: 3.4 },
    { x: -19.5, z: -15, w: 3.0, h: 15.2, d: 3.0 },
    { x: -14.8, z: -16.5, w: 3.6, h: 10.8, d: 3.6 },
    { x: -3.2, z: -17.5, w: 3.2, h: 13.8, d: 3.2 },
    { x: 2.0, z: -19, w: 3.8, h: 16.4, d: 3.8 },
    { x: 7.4, z: -14.5, w: 3.2, h: 14.6, d: 3.2 },
    { x: 12.6, z: -16.0, w: 3.5, h: 12.0, d: 3.5 },
    { x: 17.8, z: -14.5, w: 3.1, h: 15.8, d: 3.1 },
    { x: 23.0, z: -17.5, w: 3.6, h: 11.4, d: 3.6 },
    { x: -11.5, z: -22, w: 4.2, h: 17.0, d: 4.2 },
    { x: 11.0, z: -22, w: 4.4, h: 18.2, d: 4.4 },
  ];
  towerSpecs.forEach((t, idx) => {
    const g = new THREE.BoxGeometry(t.w, t.h, t.d);
    towerGeos.push(g);
    const mesh = new THREE.Mesh(g, facadeMat);
    mesh.position.set(t.x, -4.6 + t.h * 0.5, t.z);
    skylineGroup.add(mesh);

    // Architectural rooftop trim band
    const capG = new THREE.BoxGeometry(t.w + 0.14, 0.24, t.d + 0.14);
    towerGeos.push(capG);
    const cap = new THREE.Mesh(capG, trimGoldMat);
    cap.position.set(t.x, -4.6 + t.h + 0.1, t.z);
    skylineGroup.add(cap);

    if (idx % 3 === 1) {
      const antG = new THREE.CylinderGeometry(0.03, 0.08, 2.2, 8);
      towerGeos.push(antG);
      const ant = new THREE.Mesh(antG, trimGoldMat);
      ant.position.set(t.x, -4.6 + t.h + 1.2, t.z);
      skylineGroup.add(ant);
    }
  });
  scene.add(skylineGroup);

  // 4. Scrolling 3D Panoramic Indian Market Ticker Arc (NIFTY 50, SENSEX, RELIANCE ₹, TCS ₹...)
  const tickerGeo = new THREE.CylinderGeometry(18.5, 18.5, 1.35, 64, 1, true, -0.78, 1.56);
  const tickerMat = new THREE.MeshBasicMaterial({
    transparent: true,
    opacity: 0.92,
    side: THREE.FrontSide,
  });
  const tickerArc = new THREE.Mesh(tickerGeo, tickerMat);
  tickerArc.position.set(0, 4.7, -26.5);
  scene.add(tickerArc);

  // 5. Realistic Lit 3D Stock Candlesticks & Brushed-Gold TubeGeometry Trend Ribbon
  const candleCount = 34;
  const spanX = 34;
  const candles = [];
  const marketGroup = new THREE.Group();
  marketGroup.position.set(0, -1.1, -3.5);

  const boxGeo = new THREE.BoxGeometry(0.46, 1, 0.46);
  const bullMat = new THREE.MeshStandardMaterial({
    color: 0x16a34a,
    emissive: 0x052e16,
    emissiveIntensity: 0.35,
    roughness: 0.22,
    metalness: 0.32,
  });
  const bearMat = new THREE.MeshStandardMaterial({
    color: 0xdc2626,
    emissive: 0x450a0a,
    emissiveIntensity: 0.32,
    roughness: 0.22,
    metalness: 0.32,
  });
  const wickPositions = new Float32Array(candleCount * 6);
  const wickGeo = new THREE.BufferGeometry();
  wickGeo.setAttribute("position", new THREE.BufferAttribute(wickPositions, 3));
  const wickMat = new THREE.LineBasicMaterial({ color: 0xe39b24, transparent: true, opacity: 0.72 });
  marketGroup.add(new THREE.LineSegments(wickGeo, wickMat));

  const volGeo = new THREE.BoxGeometry(0.44, 1, 0.44);
  const volMatBull = new THREE.MeshStandardMaterial({ color: 0x10b981, roughness: 0.35, metalness: 0.25, transparent: true, opacity: 0.55 });
  const volMatBear = new THREE.MeshStandardMaterial({ color: 0xf43f5e, roughness: 0.35, metalness: 0.25, transparent: true, opacity: 0.50 });

  for (let i = 0; i < candleCount; i++) {
    const frac = i / (candleCount - 1);
    const x = (frac - 0.5) * spanX;
    const isBull = Math.sin(i * 1.18 + 0.5) >= -0.22;
    const bodyH = 0.65 + Math.abs(Math.sin(i * 1.85)) * 1.65;
    const z = Math.sin(frac * Math.PI * 2.0) * 1.4;

    const mesh = new THREE.Mesh(boxGeo, isBull ? bullMat : bearMat);
    mesh.scale.set(1, bodyH, 1);
    mesh.position.set(x, 0, z);
    marketGroup.add(mesh);

    const vh = 0.45 + Math.abs(Math.cos(i * 1.45)) * 1.45;
    const vmesh = new THREE.Mesh(volGeo, isBull ? volMatBull : volMatBear);
    vmesh.scale.set(1, vh, 1);
    vmesh.position.set(x, -3.5 + vh * 0.5, z - 0.6);
    marketGroup.add(vmesh);

    candles.push({ mesh, vmesh, x, z, bodyH, vh, wickHalf: bodyH * 0.7 + 0.4, phase: i * 0.25 });
  }

  // Sculpted 3D Brushed-Gold EMA Trend Tube
  const curvePts = [];
  for (let i = 0; i < 36; i++) {
    const frac = i / 35;
    const x = (frac - 0.5) * spanX;
    const z = Math.sin(frac * Math.PI * 2.0) * 1.4 + 0.6;
    curvePts.push(new THREE.Vector3(x, 0, z));
  }
  let goldTube = null;
  function rebuildGoldTube(t) {
    for (let i = 0; i < curvePts.length; i++) {
      const x = curvePts[i].x;
      curvePts[i].y = priceCurve(x, t) + 0.35;
    }
    const curve = new THREE.CatmullRomCurve3(curvePts);
    const nextGeo = new THREE.TubeGeometry(curve, 84, 0.065, 8, false);
    if (!goldTube) {
      goldTube = new THREE.Mesh(nextGeo, trimGoldMat);
      marketGroup.add(goldTube);
    } else {
      goldTube.geometry.dispose();
      goldTube.geometry = nextGeo;
    }
  }
  scene.add(marketGroup);

  let skyTex = null;
  let facadeTexPair = null;
  let tickerTex = null;

  function applyThemeTextures() {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    if (skyTex) skyTex.dispose();
    if (facadeTexPair) {
      facadeTexPair.diffTex.dispose();
      facadeTexPair.emisTex.dispose();
    }
    if (tickerTex) tickerTex.dispose();

    skyTex = createSkyTexture(isLight);
    skyMat.map = skyTex;
    skyMat.needsUpdate = true;

    facadeTexPair = createFacadeTextures(isLight);
    facadeMat.map = facadeTexPair.diffTex;
    facadeMat.emissiveMap = facadeTexPair.emisTex;
    facadeMat.emissiveIntensity = isLight ? 0.35 : 0.75;
    facadeMat.needsUpdate = true;

    tickerTex = createIndianTickerTexture(isLight);
    tickerMat.map = tickerTex;
    tickerMat.needsUpdate = true;

    if (isLight) {
      scene.fog.color.setHex(0xdbe5f1);
      scene.fog.density = 0.012;
      floorMat.color.setHex(0x8ea3bd);
      floorMat.roughness = 0.28;
      floorGrid.material.opacity = 0.25;
      sunLight.intensity = 2.05;
      hemiLight.intensity = 1.15;
    } else {
      scene.fog.color.setHex(0x0a0e18);
      scene.fog.density = 0.015;
      floorMat.color.setHex(0x0b111e);
      floorMat.roughness = 0.20;
      floorGrid.material.opacity = 0.28;
      sunLight.intensity = 1.65;
      hemiLight.intensity = 0.85;
    }
  }
  applyThemeTextures();

  const themeObserver = new MutationObserver(applyThemeTextures);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // Composed architectural camera parallax
  let targetCamX = 0;
  let targetCamY = 2.6;
  let pointerX = 0;
  let smoothPX = 0;

  const onPointerMove = (e) => {
    const nx = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2;
    const ny = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 2;
    targetCamX = nx * 2.2;
    targetCamY = 2.6 - ny * 0.85;
    pointerX = nx * 15.0;
  };
  window.addEventListener("pointermove", onPointerMove, { passive: true });

  const onResize = () => {
    camera.aspect = window.innerWidth / Math.max(1, window.innerHeight);
    camera.updateProjectionMatrix();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.setSize(window.innerWidth, window.innerHeight, false);
  };
  window.addEventListener("resize", onResize);

  function priceCurve(x, t) {
    return (
      Math.sin(x * 0.19 - t * 0.16) * 1.45 +
      Math.cos(x * 0.09 + t * 0.11) * 1.05 +
      x * 0.055
    );
  }

  let frameCounter = 0;
  function updateScene(t, dt) {
    smoothPX += (pointerX - smoothPX) * 0.05;
    if (tickerTex) {
      tickerTex.offset.x = (tickerTex.offset.x + dt * 0.028) % 1;
    }
    bseHalo.rotation.z = t * 0.18;

    const wP = wickGeo.attributes.position;
    for (let i = 0; i < candles.length; i++) {
      const c = candles[i];
      const dx = c.x - smoothPX;
      const focus = Math.exp(-(dx * dx) / 16.0) * 0.42;
      const baseY = priceCurve(c.x, t) + focus;
      const liveH = c.bodyH * (1 + Math.sin(t * 0.45 + c.phase) * 0.07 + focus * 0.15);
      c.mesh.position.y = baseY;
      c.mesh.scale.y = liveH;
      wP.setXYZ(i * 2, c.x, baseY - liveH * 0.5 - c.wickHalf * 0.4, c.z);
      wP.setXYZ(i * 2 + 1, c.x, baseY + liveH * 0.5 + c.wickHalf * 0.4, c.z);

      const vh = c.vh * (1 + Math.sin(t * 0.5 + c.phase) * 0.1);
      c.vmesh.scale.y = vh;
      c.vmesh.position.y = -3.5 + vh * 0.5;
    }
    wP.needsUpdate = true;

    if (frameCounter % 3 === 0) {
      rebuildGoldTube(t);
    }
    frameCounter++;
  }

  let rafId = 0;
  const clock = new THREE.Clock();
  let lastT = 0;

  function renderFrame() {
    const elapsed = clock.getElapsedTime();
    const dt = Math.min(0.05, Math.max(0.001, elapsed - lastT));
    lastT = elapsed;
    updateScene(elapsed, dt);
    camera.position.x += (targetCamX - camera.position.x) * 0.045;
    camera.position.y += (targetCamY - camera.position.y) * 0.045;
    camera.lookAt(smoothPX * 0.04, 0.3, -6);
    renderer.render(scene, camera);
  }

  function loop() {
    if (!document.hidden && !prefersReducedMotion) {
      renderFrame();
    }
    rafId = requestAnimationFrame(loop);
  }

  updateScene(0, 0.016);
  rebuildGoldTube(0);
  renderer.render(scene, camera);
  if (!prefersReducedMotion) {
    rafId = requestAnimationFrame(loop);
  }

  return () => {
    cancelAnimationFrame(rafId);
    themeObserver.disconnect();
    window.removeEventListener("pointermove", onPointerMove);
    window.removeEventListener("resize", onResize);
    if (skyTex) skyTex.dispose();
    if (facadeTexPair) {
      facadeTexPair.diffTex.dispose();
      facadeTexPair.emisTex.dispose();
    }
    if (tickerTex) tickerTex.dispose();
    skyGeo.dispose();
    skyMat.dispose();
    floorGeo.dispose();
    floorMat.dispose();
    floorGrid.geometry.dispose();
    floorGrid.material.dispose();
    tickerGeo.dispose();
    tickerMat.dispose();
    boxGeo.dispose();
    volGeo.dispose();
    wickGeo.dispose();
    if (goldTube) goldTube.geometry.dispose();
    towerGeos.forEach((g) => g.dispose());
    facadeMat.dispose();
    trimGoldMat.dispose();
    bullMat.dispose();
    bearMat.dispose();
    volMatBull.dispose();
    volMatBear.dispose();
    wickMat.dispose();
    renderer.dispose();
  };
}
