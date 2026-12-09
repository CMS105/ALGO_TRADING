/**
 * bg3d.js — Interactive 3D Stock Market Candlestick Wave, Moving-Average Ribbons & Ticker Sparks.
 * Uses locally bundled Three.js (/vendor/three.module.min.js).
 * Respects prefers-reduced-motion, pauses on hidden tab, and adapts to Dark/Light themes.
 */

import * as THREE from "/vendor/three.module.min.js";

export function initBg3D(canvasId = "dx-bg3d") {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return null;

  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({
      canvas,
      alpha: true,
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
  const camera = new THREE.PerspectiveCamera(46, window.innerWidth / Math.max(1, window.innerHeight), 0.1, 120);
  camera.position.set(0, 2.2, 18.0);
  camera.lookAt(0, -0.3, 0);

  // 1. 3D Stock Candlestick Array (Bullish Emerald + Bearish Crimson)
  const candleCount = 46;
  const spanX = 32;
  const candles = [];
  const candleGroup = new THREE.Group();
  candleGroup.position.set(0, -0.6, -4.5);
  candleGroup.rotation.x = 0.08;

  const boxGeo = new THREE.BoxGeometry(0.36, 1, 0.36);
  const bullMat = new THREE.MeshBasicMaterial({ color: 0x22c55e, transparent: true, opacity: 0.34, wireframe: false });
  const bearMat = new THREE.MeshBasicMaterial({ color: 0xef4444, transparent: true, opacity: 0.30, wireframe: false });
  const bullEdgeMat = new THREE.LineBasicMaterial({ color: 0x4ade80, transparent: true, opacity: 0.52 });
  const bearEdgeMat = new THREE.LineBasicMaterial({ color: 0xf87171, transparent: true, opacity: 0.48 });

  const wickPositions = new Float32Array(candleCount * 6);
  const wickGeo = new THREE.BufferGeometry();
  wickGeo.setAttribute("position", new THREE.BufferAttribute(wickPositions, 3));
  const wickMat = new THREE.LineBasicMaterial({ color: 0xfce38e, transparent: true, opacity: 0.28 });
  const wickLines = new THREE.LineSegments(wickGeo, wickMat);
  candleGroup.add(wickLines);

  const edgeGeo = new THREE.EdgesGeometry(boxGeo);
  for (let i = 0; i < candleCount; i++) {
    const frac = i / (candleCount - 1);
    const x = (frac - 0.5) * spanX;
    const isBull = Math.sin(i * 1.35) >= -0.15;
    const bodyH = 0.55 + Math.abs(Math.sin(i * 2.17)) * 1.65;
    const z = Math.sin(frac * Math.PI * 2.0) * 2.2;

    const mesh = new THREE.Mesh(boxGeo, isBull ? bullMat : bearMat);
    const wire = new THREE.LineSegments(edgeGeo, isBull ? bullEdgeMat : bearEdgeMat);
    mesh.add(wire);
    mesh.scale.set(1, bodyH, 1);
    mesh.position.set(x, 0, z);
    candleGroup.add(mesh);

    candles.push({ mesh, x, z, bodyH, wickHalf: bodyH * 0.85 + 0.45, phase: i * 0.28, isBull });
  }
  scene.add(candleGroup);

  // 2. Glowing Moving-Average Trend Ribbons (Golden EMA-20 & Cyan EMA-50)
  const maPointsCount = 90;
  const maPosGold = new Float32Array(maPointsCount * 3);
  const maPosCyan = new Float32Array(maPointsCount * 3);
  const maGeoGold = new THREE.BufferGeometry();
  maGeoGold.setAttribute("position", new THREE.BufferAttribute(maPosGold, 3));
  const maGeoCyan = new THREE.BufferGeometry();
  maGeoCyan.setAttribute("position", new THREE.BufferAttribute(maPosCyan, 3));

  const maMatGold = new THREE.LineBasicMaterial({ color: 0xf5b942, transparent: true, opacity: 0.55 });
  const maMatCyan = new THREE.LineBasicMaterial({ color: 0x38bdf8, transparent: true, opacity: 0.42 });
  const maLineGold = new THREE.Line(maGeoGold, maMatGold);
  const maLineCyan = new THREE.Line(maGeoCyan, maMatCyan);
  candleGroup.add(maLineGold, maLineCyan);

  // 3. Subtle Price-Level Reference Grid & Floating Ticker Sparks
  const sparkCount = 110;
  const sparkGeo = new THREE.BufferGeometry();
  const sparkPos = new Float32Array(sparkCount * 3);
  const sparkBase = new Float32Array(sparkCount * 3);
  const sparkSeed = new Float32Array(sparkCount);
  for (let i = 0; i < sparkCount; i++) {
    const x = (Math.random() - 0.5) * 34;
    const y = (Math.random() - 0.5) * 14;
    const z = (Math.random() - 0.5) * 14 - 4;
    sparkPos[i * 3] = sparkBase[i * 3] = x;
    sparkPos[i * 3 + 1] = sparkBase[i * 3 + 1] = y;
    sparkPos[i * 3 + 2] = sparkBase[i * 3 + 2] = z;
    sparkSeed[i] = Math.random() * Math.PI * 2;
  }
  sparkGeo.setAttribute("position", new THREE.BufferAttribute(sparkPos, 3));
  const sparkMat = new THREE.PointsMaterial({ color: 0xfce38e, size: 0.085, transparent: true, opacity: 0.40, sizeAttenuation: true });
  const sparks = new THREE.Points(sparkGeo, sparkMat);
  scene.add(sparks);

  function applyThemeColors() {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    if (isLight) {
      bullMat.opacity = 0.24;
      bearMat.opacity = 0.22;
      maMatGold.color.setHex(0xb4690e);
      maMatGold.opacity = 0.45;
      maMatCyan.color.setHex(0x0284c7);
      maMatCyan.opacity = 0.35;
      wickMat.color.setHex(0x8f4a09);
      wickMat.opacity = 0.22;
      sparkMat.color.setHex(0x8f4a09);
      sparkMat.opacity = 0.25;
    } else {
      bullMat.opacity = 0.34;
      bearMat.opacity = 0.30;
      maMatGold.color.setHex(0xf5b942);
      maMatGold.opacity = 0.55;
      maMatCyan.color.setHex(0x38bdf8);
      maMatCyan.opacity = 0.42;
      wickMat.color.setHex(0xfce38e);
      wickMat.opacity = 0.28;
      sparkMat.color.setHex(0xfce38e);
      sparkMat.opacity = 0.40;
    }
  }
  applyThemeColors();

  const themeObserver = new MutationObserver(applyThemeColors);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // Interactive Pointer + Click Shockwave
  let targetCamX = 0;
  let targetCamY = 2.2;
  let pointerX = 0;
  let pointerY = 0;
  let smoothPX = 0;
  let smoothPY = 0;
  let pulseX = 0;
  let pulseAge = 99;

  const onPointerMove = (e) => {
    const nx = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2;
    const ny = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 2;
    targetCamX = nx * 2.3;
    targetCamY = 2.2 - ny * 1.1;
    pointerX = nx * 15.0;
    pointerY = -ny * 6.5;
  };
  const onPointerDown = (e) => {
    const nx = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2;
    pulseX = nx * 15.0;
    pulseAge = 0;
  };
  window.addEventListener("pointermove", onPointerMove, { passive: true });
  window.addEventListener("pointerdown", onPointerDown, { passive: true });

  const onResize = () => {
    camera.aspect = window.innerWidth / Math.max(1, window.innerHeight);
    camera.updateProjectionMatrix();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.setSize(window.innerWidth, window.innerHeight, false);
  };
  window.addEventListener("resize", onResize);

  function priceCurve(x, t) {
    return Math.sin(x * 0.24 - t * 0.55) * 1.75 + Math.cos(x * 0.11 + t * 0.32) * 1.1;
  }

  function updateGeometry(t, dt) {
    smoothPX += (pointerX - smoothPX) * 0.08;
    smoothPY += (pointerY - smoothPY) * 0.08;
    pulseAge += dt;
    const pulseR = pulseAge * 14.0;
    const pulseAmp = pulseAge < 2.0 ? Math.exp(-pulseAge * 1.5) * 1.55 : 0;

    const wP = wickGeo.attributes.position;
    for (let i = 0; i < candles.length; i++) {
      const c = candles[i];
      const dx = c.x - smoothPX;
      const hoverBoost = Math.exp(-(dx * dx) / 14.0) * 1.15;
      let shock = 0;
      if (pulseAmp > 0.01) {
        const pd = Math.abs(c.x - pulseX);
        shock = Math.exp(-Math.pow(pd - pulseR, 2) / 5.0) * pulseAmp;
      }
      const baseY = priceCurve(c.x, t) + hoverBoost + shock;
      const liveH = c.bodyH * (1 + Math.sin(t * 1.1 + c.phase) * 0.14 + hoverBoost * 0.22);
      c.mesh.position.y = baseY;
      c.mesh.scale.y = liveH;
      c.mesh.rotation.y = Math.sin(t * 0.35 + c.phase) * 0.18 + hoverBoost * 0.35;

      const wickTop = baseY + liveH * 0.5 + c.wickHalf * 0.45;
      const wickBot = baseY - liveH * 0.5 - c.wickHalf * 0.45;
      wP.setXYZ(i * 2, c.x, wickBot, c.z);
      wP.setXYZ(i * 2 + 1, c.x, wickTop, c.z);
    }
    wP.needsUpdate = true;

    const gP = maGeoGold.attributes.position;
    const cP = maGeoCyan.attributes.position;
    for (let i = 0; i < maPointsCount; i++) {
      const frac = i / (maPointsCount - 1);
      const x = (frac - 0.5) * spanX;
      const z = Math.sin(frac * Math.PI * 2.0) * 2.2;
      const dx = x - smoothPX;
      const hoverBoost = Math.exp(-(dx * dx) / 16.0) * 0.95;
      gP.setXYZ(i, x, priceCurve(x, t) + 0.35 + hoverBoost, z + 0.35);
      cP.setXYZ(i, x, priceCurve(x - 1.8, t * 0.85) - 0.65 + hoverBoost * 0.6, z - 0.35);
    }
    gP.needsUpdate = true;
    cP.needsUpdate = true;

    const sp = sparkGeo.attributes.position;
    for (let i = 0; i < sparkCount; i++) {
      const bx = sparkBase[i * 3];
      const by = sparkBase[i * 3 + 1];
      const bz = sparkBase[i * 3 + 2];
      const seed = sparkSeed[i];
      const dx = smoothPX - bx;
      const dy = smoothPY - by;
      const pull = Math.exp(-(dx * dx + dy * dy) / 28.0) * 0.38;
      sp.setXYZ(
        i,
        bx + dx * pull + Math.cos(t * 0.38 + seed) * 0.18,
        by + dy * pull + Math.sin(t * 0.48 + seed) * 0.22,
        bz,
      );
    }
    sp.needsUpdate = true;
  }

  let rafId = 0;
  const clock = new THREE.Clock();
  let lastT = 0;

  function renderFrame() {
    const elapsed = clock.getElapsedTime();
    const dt = Math.min(0.05, Math.max(0.001, elapsed - lastT));
    lastT = elapsed;
    updateGeometry(elapsed, dt);
    camera.position.x += (targetCamX - camera.position.x) * 0.055;
    camera.position.y += (targetCamY - camera.position.y) * 0.055;
    camera.lookAt(smoothPX * 0.06, -0.3 + smoothPY * 0.04, 0);
    renderer.render(scene, camera);
  }

  function loop() {
    if (!document.hidden && !prefersReducedMotion) {
      renderFrame();
    }
    rafId = requestAnimationFrame(loop);
  }

  updateGeometry(0, 0.016);
  renderer.render(scene, camera);
  if (!prefersReducedMotion) {
    rafId = requestAnimationFrame(loop);
  }

  return () => {
    cancelAnimationFrame(rafId);
    themeObserver.disconnect();
    window.removeEventListener("pointermove", onPointerMove);
    window.removeEventListener("pointerdown", onPointerDown);
    window.removeEventListener("resize", onResize);
    boxGeo.dispose();
    edgeGeo.dispose();
    wickGeo.dispose();
    maGeoGold.dispose();
    maGeoCyan.dispose();
    sparkGeo.dispose();
    bullMat.dispose();
    bearMat.dispose();
    bullEdgeMat.dispose();
    bearEdgeMat.dispose();
    wickMat.dispose();
    maMatGold.dispose();
    maMatCyan.dispose();
    sparkMat.dispose();
    renderer.dispose();
  };
}
