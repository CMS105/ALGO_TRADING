/**
 * bg3d.js — Full-Bleed Realistic 3D Institutional Market Depth, Lit Candlesticks,
 * Bollinger/EMA Ribbons & Architectural Price Grid.
 * Uses locally bundled Three.js (/vendor/three.module.min.js).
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
  scene.fog = new THREE.FogExp2(0x0b0e16, 0.022);

  const camera = new THREE.PerspectiveCamera(50, window.innerWidth / Math.max(1, window.innerHeight), 0.1, 140);
  camera.position.set(0, 2.8, 19.5);
  camera.lookAt(0, -0.4, 0);

  // Realistic 3-point studio lighting for 3D candlesticks & volume pillars
  const ambientLight = new THREE.AmbientLight(0xffffff, 0.75);
  const keyLight = new THREE.DirectionalLight(0xfff3d6, 1.35);
  keyLight.position.set(10, 18, 14);
  const rimLight = new THREE.DirectionalLight(0x38bdf8, 0.75);
  rimLight.position.set(-14, 8, -10);
  scene.add(ambientLight, keyLight, rimLight);

  // 1. Full-bleed architectural financial price-level grid (eliminates empty voids)
  const gridFloor = new THREE.GridHelper(64, 48, 0xd4af37, 0x64748b);
  gridFloor.position.set(0, -4.6, -4);
  gridFloor.material.transparent = true;
  gridFloor.material.opacity = 0.18;

  const gridCeiling = new THREE.GridHelper(64, 36, 0x38bdf8, 0x64748b);
  gridCeiling.position.set(0, 7.6, -10);
  gridCeiling.material.transparent = true;
  gridCeiling.material.opacity = 0.09;
  scene.add(gridFloor, gridCeiling);

  // 2. Realistic 3D Lit Candlesticks across full viewport width
  const candleCount = 58;
  const spanX = 44;
  const candles = [];
  const marketGroup = new THREE.Group();
  marketGroup.position.set(0, -0.4, -3.5);

  const boxGeo = new THREE.BoxGeometry(0.42, 1, 0.42);
  const bullMat = new THREE.MeshStandardMaterial({
    color: 0x16a34a,
    emissive: 0x064e3b,
    emissiveIntensity: 0.35,
    roughness: 0.28,
    metalness: 0.25,
    transparent: true,
    opacity: 0.72,
  });
  const bearMat = new THREE.MeshStandardMaterial({
    color: 0xdc2626,
    emissive: 0x7f1d1d,
    emissiveIntensity: 0.32,
    roughness: 0.28,
    metalness: 0.25,
    transparent: true,
    opacity: 0.68,
  });

  const wickPositions = new Float32Array(candleCount * 6);
  const wickGeo = new THREE.BufferGeometry();
  wickGeo.setAttribute("position", new THREE.BufferAttribute(wickPositions, 3));
  const wickMat = new THREE.LineBasicMaterial({ color: 0x94a3b8, transparent: true, opacity: 0.45 });
  const wickLines = new THREE.LineSegments(wickGeo, wickMat);
  marketGroup.add(wickLines);

  for (let i = 0; i < candleCount; i++) {
    const frac = i / (candleCount - 1);
    const x = (frac - 0.5) * spanX;
    const isBull = Math.sin(i * 1.28 + 0.4) >= -0.1;
    const bodyH = 0.65 + Math.abs(Math.sin(i * 1.93)) * 1.9;
    const z = Math.sin(frac * Math.PI * 2.5) * 2.4;

    const mesh = new THREE.Mesh(boxGeo, isBull ? bullMat : bearMat);
    mesh.scale.set(1, bodyH, 1);
    mesh.position.set(x, 0, z);
    marketGroup.add(mesh);

    candles.push({ mesh, x, z, bodyH, wickHalf: bodyH * 0.75 + 0.45, phase: i * 0.22, isBull });
  }

  // 3. Full-width Depth-of-Market Volume Histogram along the lower plane
  const volCount = 64;
  const volGeo = new THREE.BoxGeometry(0.48, 1, 0.48);
  const volBullMat = new THREE.MeshStandardMaterial({ color: 0x10b981, roughness: 0.4, metalness: 0.2, transparent: true, opacity: 0.38 });
  const volBearMat = new THREE.MeshStandardMaterial({ color: 0xf43f5e, roughness: 0.4, metalness: 0.2, transparent: true, opacity: 0.34 });
  const volBars = [];
  for (let i = 0; i < volCount; i++) {
    const frac = i / (volCount - 1);
    const x = (frac - 0.5) * 48;
    const h = 0.4 + Math.abs(Math.cos(i * 1.7)) * 2.1;
    const isBull = i % 3 !== 0;
    const m = new THREE.Mesh(volGeo, isBull ? volBullMat : volBearMat);
    m.scale.set(1, h, 1);
    m.position.set(x, -4.6 + h * 0.5, -5.5 + Math.cos(frac * Math.PI * 3) * 1.5);
    scene.add(m);
    volBars.push({ mesh: m, h, phase: i * 0.19, z: m.position.z });
  }

  // 4. Institutional EMA-20 (Gold) & EMA-50 (Slate-Blue) Trend Lines + Upper/Lower Envelope
  const maCount = 110;
  const maPosGold = new Float32Array(maCount * 3);
  const maPosCyan = new Float32Array(maCount * 3);
  const maPosBandHi = new Float32Array(maCount * 3);
  const maPosBandLo = new Float32Array(maCount * 3);
  const maGeoGold = new THREE.BufferGeometry();
  const maGeoCyan = new THREE.BufferGeometry();
  const bandHiGeo = new THREE.BufferGeometry();
  const bandLoGeo = new THREE.BufferGeometry();
  maGeoGold.setAttribute("position", new THREE.BufferAttribute(maPosGold, 3));
  maGeoCyan.setAttribute("position", new THREE.BufferAttribute(maPosCyan, 3));
  bandHiGeo.setAttribute("position", new THREE.BufferAttribute(maPosBandHi, 3));
  bandLoGeo.setAttribute("position", new THREE.BufferAttribute(maPosBandLo, 3));

  const maMatGold = new THREE.LineBasicMaterial({ color: 0xd97706, transparent: true, opacity: 0.72 });
  const maMatCyan = new THREE.LineBasicMaterial({ color: 0x0284c7, transparent: true, opacity: 0.55 });
  const bandMat = new THREE.LineBasicMaterial({ color: 0x94a3b8, transparent: true, opacity: 0.25 });

  marketGroup.add(
    new THREE.Line(maGeoGold, maMatGold),
    new THREE.Line(maGeoCyan, maMatCyan),
    new THREE.Line(bandHiGeo, bandMat),
    new THREE.Line(bandLoGeo, bandMat),
  );
  scene.add(marketGroup);

  function applyThemeColors() {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    if (isLight) {
      scene.fog.color.setHex(0xeef2f7);
      scene.fog.density = 0.016;
      gridFloor.material.opacity = 0.22;
      gridCeiling.material.opacity = 0.12;
      bullMat.opacity = 0.62;
      bearMat.opacity = 0.56;
      volBullMat.opacity = 0.34;
      volBearMat.opacity = 0.30;
      wickMat.color.setHex(0x475569);
      wickMat.opacity = 0.42;
      maMatGold.color.setHex(0xb45309);
      maMatCyan.color.setHex(0x0369a1);
      bandMat.color.setHex(0x64748b);
      bandMat.opacity = 0.28;
    } else {
      scene.fog.color.setHex(0x0b0e16);
      scene.fog.density = 0.022;
      gridFloor.material.opacity = 0.18;
      gridCeiling.material.opacity = 0.09;
      bullMat.opacity = 0.72;
      bearMat.opacity = 0.68;
      volBullMat.opacity = 0.38;
      volBearMat.opacity = 0.34;
      wickMat.color.setHex(0x94a3b8);
      wickMat.opacity = 0.45;
      maMatGold.color.setHex(0xf5b942);
      maMatCyan.color.setHex(0x38bdf8);
      bandMat.color.setHex(0x94a3b8);
      bandMat.opacity = 0.22;
    }
  }
  applyThemeColors();

  const themeObserver = new MutationObserver(applyThemeColors);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // Subtle composed cursor parallax (institutional feel, not arcade-bouncy)
  let targetCamX = 0;
  let targetCamY = 2.8;
  let pointerX = 0;
  let smoothPX = 0;

  const onPointerMove = (e) => {
    const nx = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2;
    const ny = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 2;
    targetCamX = nx * 1.8;
    targetCamY = 2.8 - ny * 0.85;
    pointerX = nx * 16.0;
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
      Math.sin(x * 0.18 - t * 0.18) * 1.9 +
      Math.cos(x * 0.09 + t * 0.12) * 1.35 +
      x * 0.045
    );
  }

  function updateGeometry(t) {
    smoothPX += (pointerX - smoothPX) * 0.05;
    const wP = wickGeo.attributes.position;
    for (let i = 0; i < candles.length; i++) {
      const c = candles[i];
      const dx = c.x - smoothPX;
      const focus = Math.exp(-(dx * dx) / 18.0) * 0.45;
      const baseY = priceCurve(c.x, t) + focus;
      const liveH = c.bodyH * (1 + Math.sin(t * 0.45 + c.phase) * 0.08 + focus * 0.18);
      c.mesh.position.y = baseY;
      c.mesh.scale.y = liveH;
      wP.setXYZ(i * 2, c.x, baseY - liveH * 0.5 - c.wickHalf * 0.42, c.z);
      wP.setXYZ(i * 2 + 1, c.x, baseY + liveH * 0.5 + c.wickHalf * 0.42, c.z);
    }
    wP.needsUpdate = true;

    for (let i = 0; i < volBars.length; i++) {
      const v = volBars[i];
      const liveH = v.h * (1 + Math.sin(t * 0.5 + v.phase) * 0.12);
      v.mesh.scale.y = liveH;
      v.mesh.position.y = -4.6 + liveH * 0.5;
    }

    const gP = maGeoGold.attributes.position;
    const cP = maGeoCyan.attributes.position;
    const hiP = bandHiGeo.attributes.position;
    const loP = bandLoGeo.attributes.position;
    for (let i = 0; i < maCount; i++) {
      const frac = i / (maCount - 1);
      const x = (frac - 0.5) * spanX;
      const z = Math.sin(frac * Math.PI * 2.5) * 2.4;
      const mid = priceCurve(x, t);
      gP.setXYZ(i, x, mid + 0.3, z + 0.3);
      cP.setXYZ(i, x, priceCurve(x - 2.2, t * 0.85) - 0.55, z - 0.3);
      hiP.setXYZ(i, x, mid + 2.35, z);
      loP.setXYZ(i, x, mid - 2.35, z);
    }
    gP.needsUpdate = true;
    cP.needsUpdate = true;
    hiP.needsUpdate = true;
    loP.needsUpdate = true;
  }

  let rafId = 0;
  const clock = new THREE.Clock();

  function renderFrame() {
    const elapsed = clock.getElapsedTime();
    updateGeometry(elapsed);
    camera.position.x += (targetCamX - camera.position.x) * 0.04;
    camera.position.y += (targetCamY - camera.position.y) * 0.04;
    camera.lookAt(smoothPX * 0.04, -0.4, 0);
    renderer.render(scene, camera);
  }

  function loop() {
    if (!document.hidden && !prefersReducedMotion) {
      renderFrame();
    }
    rafId = requestAnimationFrame(loop);
  }

  updateGeometry(0);
  renderer.render(scene, camera);
  if (!prefersReducedMotion) {
    rafId = requestAnimationFrame(loop);
  }

  return () => {
    cancelAnimationFrame(rafId);
    themeObserver.disconnect();
    window.removeEventListener("pointermove", onPointerMove);
    window.removeEventListener("resize", onResize);
    boxGeo.dispose();
    volGeo.dispose();
    wickGeo.dispose();
    maGeoGold.dispose();
    maGeoCyan.dispose();
    bandHiGeo.dispose();
    bandLoGeo.dispose();
    bullMat.dispose();
    bearMat.dispose();
    volBullMat.dispose();
    volBearMat.dispose();
    wickMat.dispose();
    maMatGold.dispose();
    maMatCyan.dispose();
    bandMat.dispose();
    renderer.dispose();
  };
}
