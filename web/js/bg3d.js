/**
 * bg3d.js — Interactive 3D Quant Order-Flow Helix, Gyroscopic Rings & Neural Constellation.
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
  const camera = new THREE.PerspectiveCamera(48, window.innerWidth / Math.max(1, window.innerHeight), 0.1, 120);
  camera.position.set(0, 0.8, 17.5);
  camera.lookAt(0, 0, 0);

  // 1. Twin 3D Quantum Order-Flow Helices (Gold & Cyan) + Energy Rungs
  const helixCount = 72;
  const helixSpan = 28;
  const helixPosA = new Float32Array(helixCount * 3);
  const helixPosB = new Float32Array(helixCount * 3);
  const rungPos = new Float32Array(helixCount * 6);

  const helixGeoA = new THREE.BufferGeometry();
  helixGeoA.setAttribute("position", new THREE.BufferAttribute(helixPosA, 3));
  const helixGeoB = new THREE.BufferGeometry();
  helixGeoB.setAttribute("position", new THREE.BufferAttribute(helixPosB, 3));
  const rungGeo = new THREE.BufferGeometry();
  rungGeo.setAttribute("position", new THREE.BufferAttribute(rungPos, 3));

  const helixMatA = new THREE.PointsMaterial({ color: 0xf5b942, size: 0.16, transparent: true, opacity: 0.65, sizeAttenuation: true });
  const helixMatB = new THREE.PointsMaterial({ color: 0x38bdf8, size: 0.14, transparent: true, opacity: 0.58, sizeAttenuation: true });
  const rungMat = new THREE.LineBasicMaterial({ color: 0xe38b18, transparent: true, opacity: 0.16 });

  const helixPointsA = new THREE.Points(helixGeoA, helixMatA);
  const helixPointsB = new THREE.Points(helixGeoB, helixMatB);
  const rungLines = new THREE.LineSegments(rungGeo, rungMat);

  const helixGroup = new THREE.Group();
  helixGroup.rotation.z = -0.22;
  helixGroup.position.set(0, -0.4, -3.5);
  helixGroup.add(helixPointsA, helixPointsB, rungLines);
  scene.add(helixGroup);

  // 2. 3D Gyroscopic Quant Rings
  const ringGroup = new THREE.Group();
  ringGroup.position.set(0, 0.2, -6.5);
  const ringSpecs = [
    { r: 4.8, tube: 0.028, color: 0xe38b18, opacity: 0.22, rx: 1.05, ry: 0.25 },
    { r: 6.4, tube: 0.022, color: 0x38bdf8, opacity: 0.18, rx: 0.65, ry: -0.75 },
    { r: 8.1, tube: 0.018, color: 0xfce38e, opacity: 0.14, rx: -0.85, ry: 0.55 },
  ];
  const ringGeos = [];
  const ringMats = [];
  const rings = ringSpecs.map((s) => {
    const g = new THREE.TorusGeometry(s.r, s.tube, 10, 96);
    const m = new THREE.MeshBasicMaterial({ color: s.color, transparent: true, opacity: s.opacity, wireframe: true });
    ringGeos.push(g);
    ringMats.push(m);
    const mesh = new THREE.Mesh(g, m);
    mesh.rotation.set(s.rx, s.ry, 0);
    mesh.userData = { baseRx: s.rx, baseRy: s.ry };
    ringGroup.add(mesh);
    return mesh;
  });
  scene.add(ringGroup);

  // 3. Interactive Neural Constellation Particles
  const nodeCount = 140;
  const nodeGeo = new THREE.BufferGeometry();
  const nodePos = new Float32Array(nodeCount * 3);
  const nodeBase = new Float32Array(nodeCount * 3);
  const nodeSeed = new Float32Array(nodeCount);
  for (let i = 0; i < nodeCount; i++) {
    const x = (Math.random() - 0.5) * 32;
    const y = (Math.random() - 0.5) * 16;
    const z = (Math.random() - 0.5) * 14 - 3;
    nodePos[i * 3] = nodeBase[i * 3] = x;
    nodePos[i * 3 + 1] = nodeBase[i * 3 + 1] = y;
    nodePos[i * 3 + 2] = nodeBase[i * 3 + 2] = z;
    nodeSeed[i] = Math.random() * Math.PI * 2;
  }
  nodeGeo.setAttribute("position", new THREE.BufferAttribute(nodePos, 3));
  const nodeMat = new THREE.PointsMaterial({ color: 0xfce38e, size: 0.095, transparent: true, opacity: 0.45, sizeAttenuation: true });
  const nodes = new THREE.Points(nodeGeo, nodeMat);
  scene.add(nodes);

  // Theme sync
  function applyThemeColors() {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    if (isLight) {
      helixMatA.color.setHex(0xb4690e);
      helixMatA.opacity = 0.45;
      helixMatB.color.setHex(0x0284c7);
      helixMatB.opacity = 0.40;
      rungMat.color.setHex(0x9a5808);
      rungMat.opacity = 0.12;
      nodeMat.color.setHex(0x8f4a09);
      nodeMat.opacity = 0.28;
    } else {
      helixMatA.color.setHex(0xf5b942);
      helixMatA.opacity = 0.65;
      helixMatB.color.setHex(0x38bdf8);
      helixMatB.opacity = 0.58;
      rungMat.color.setHex(0xe38b18);
      rungMat.opacity = 0.16;
      nodeMat.color.setHex(0xfce38e);
      nodeMat.opacity = 0.45;
    }
  }
  applyThemeColors();

  const themeObserver = new MutationObserver(applyThemeColors);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // Pointer & Click Interaction
  let targetCamX = 0;
  let targetCamY = 0.8;
  let pointerX = 0;
  let pointerY = 0;
  let smoothPX = 0;
  let smoothPY = 0;
  let pulseAge = 99;
  let spinBoost = 0;

  const onPointerMove = (e) => {
    const nx = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2;
    const ny = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 2;
    targetCamX = nx * 2.5;
    targetCamY = 0.8 - ny * 1.4;
    pointerX = nx * 13.0;
    pointerY = -ny * 7.0;
  };
  const onPointerDown = () => {
    pulseAge = 0;
    spinBoost = 1.0;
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

  function updateGeometry(t, dt) {
    smoothPX += (pointerX - smoothPX) * 0.08;
    smoothPY += (pointerY - smoothPY) * 0.08;
    pulseAge += dt;
    spinBoost *= 0.965;

    const pulseWave = pulseAge < 2.0 ? Math.exp(-pulseAge * 1.5) * 1.4 : 0;

    // Animate double helix
    const pA = helixGeoA.attributes.position;
    const pB = helixGeoB.attributes.position;
    const rP = rungGeo.attributes.position;
    for (let i = 0; i < helixCount; i++) {
      const frac = i / (helixCount - 1);
      const x = (frac - 0.5) * helixSpan;
      const distCursor = Math.hypot(x - smoothPX, smoothPY);
      const radiusMod = 2.3 + Math.exp(-(distCursor * distCursor) / 28.0) * 1.15 + pulseWave * Math.sin(frac * 10.0 - pulseAge * 8.0) * 0.6;
      const angle = frac * Math.PI * 5.5 - t * (0.75 + spinBoost * 1.1);

      const yA = Math.sin(angle) * radiusMod;
      const zA = Math.cos(angle) * radiusMod;
      const yB = Math.sin(angle + Math.PI) * radiusMod;
      const zB = Math.cos(angle + Math.PI) * radiusMod;

      pA.setXYZ(i, x, yA, zA);
      pB.setXYZ(i, x, yB, zB);
      rP.setXYZ(i * 2, x, yA, zA);
      rP.setXYZ(i * 2 + 1, x, yB, zB);
    }
    pA.needsUpdate = true;
    pB.needsUpdate = true;
    rP.needsUpdate = true;

    helixGroup.rotation.x = smoothPY * 0.03;

    // Animate gyroscopic rings
    rings.forEach((ring, idx) => {
      const dir = idx % 2 === 0 ? 1 : -1;
      const speed = (0.14 + idx * 0.06 + spinBoost * 0.55) * dir;
      ring.rotation.x = ring.userData.baseRx + t * speed * 0.6 + smoothPY * 0.03;
      ring.rotation.y = ring.userData.baseRy + t * speed + smoothPX * 0.03;
      ring.scale.setScalar(1 + pulseWave * 0.05);
    });

    // Animate constellation nodes with cursor magnetic drift
    const np = nodeGeo.attributes.position;
    for (let i = 0; i < nodeCount; i++) {
      const bx = nodeBase[i * 3];
      const by = nodeBase[i * 3 + 1];
      const bz = nodeBase[i * 3 + 2];
      const seed = nodeSeed[i];
      const dx = smoothPX - bx;
      const dy = smoothPY - by;
      const dSq = dx * dx + dy * dy;
      const pull = Math.exp(-dSq / 26.0) * 0.45;
      np.setXYZ(
        i,
        bx + dx * pull + Math.cos(t * 0.4 + seed) * 0.22,
        by + dy * pull + Math.sin(t * 0.5 + seed) * 0.22,
        bz + Math.sin(t * 0.35 + seed) * 0.25,
      );
    }
    np.needsUpdate = true;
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
    camera.lookAt(smoothPX * 0.06, smoothPY * 0.04, 0);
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
    helixGeoA.dispose();
    helixGeoB.dispose();
    rungGeo.dispose();
    helixMatA.dispose();
    helixMatB.dispose();
    rungMat.dispose();
    ringGeos.forEach((g) => g.dispose());
    ringMats.forEach((m) => m.dispose());
    nodeGeo.dispose();
    nodeMat.dispose();
    renderer.dispose();
  };
}
