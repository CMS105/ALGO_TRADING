/**
 * bg3d.js — Subtle Apple-grade 3D Quantitative Terrain & Lattice Backdrop.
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
  camera.position.set(0, 6.2, 16.5);
  camera.lookAt(0, -1.2, 0);

  // 1. Undulating 3D market-contour wireframe terrain
  const segX = 56;
  const segZ = 36;
  const planeGeo = new THREE.PlaneGeometry(46, 28, segX, segZ);
  planeGeo.rotateX(-Math.PI / 2);

  const posAttr = planeGeo.attributes.position;
  const baseX = new Float32Array(posAttr.count);
  const baseZ = new Float32Array(posAttr.count);
  for (let i = 0; i < posAttr.count; i++) {
    baseX[i] = posAttr.getX(i);
    baseZ[i] = posAttr.getZ(i);
  }

  const wireMat = new THREE.MeshBasicMaterial({
    color: 0xe38b18,
    wireframe: true,
    transparent: true,
    opacity: 0.14,
  });
  const terrainMesh = new THREE.Mesh(planeGeo, wireMat);
  terrainMesh.position.set(0, -3.4, -4);
  scene.add(terrainMesh);

  // 2. Subtle floating micro-lattice nodes above the terrain
  const nodeCount = 110;
  const nodeGeo = new THREE.BufferGeometry();
  const nodePos = new Float32Array(nodeCount * 3);
  const nodeSeed = new Float32Array(nodeCount);
  for (let i = 0; i < nodeCount; i++) {
    nodePos[i * 3] = (Math.random() - 0.5) * 34;
    nodePos[i * 3 + 1] = (Math.random() - 0.5) * 8 + 0.5;
    nodePos[i * 3 + 2] = (Math.random() - 0.5) * 18 - 4;
    nodeSeed[i] = Math.random() * Math.PI * 2;
  }
  nodeGeo.setAttribute("position", new THREE.BufferAttribute(nodePos, 3));

  const nodeMat = new THREE.PointsMaterial({
    color: 0xfce38e,
    size: 0.085,
    transparent: true,
    opacity: 0.42,
    sizeAttenuation: true,
  });
  const nodes = new THREE.Points(nodeGeo, nodeMat);
  scene.add(nodes);

  // 3. Shiny floating 3D glass-like orbs for iPhone Liquid Glass refraction
  const orbGroup = new THREE.Group();
  const orbSpecs = [
    { r: 2.2, x: -7.5, y: 2.4, z: -9.0, color: 0xe38b18 },
    { r: 1.6, x: 7.8, y: 1.6, z: -7.5, color: 0x38bdf8 },
    { r: 1.2, x: 1.5, y: 4.2, z: -11.0, color: 0xfce38e },
  ];
  const orbGeo = new THREE.IcosahedronGeometry(1, 3);
  const orbMats = [];
  const orbs = orbSpecs.map((s) => {
    const m = new THREE.MeshBasicMaterial({
      color: s.color,
      transparent: true,
      opacity: 0.16,
      wireframe: true,
    });
    orbMats.push(m);
    const mesh = new THREE.Mesh(orbGeo, m);
    mesh.scale.setScalar(s.r);
    mesh.position.set(s.x, s.y, s.z);
    mesh.userData = { baseY: s.y };
    orbGroup.add(mesh);
    return mesh;
  });
  scene.add(orbGroup);

  // Theme sync (Dark Obsidian+Gold vs Light Alabaster+Bronze)
  function applyThemeColors() {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    if (isLight) {
      wireMat.color.setHex(0xb4690e);
      wireMat.opacity = 0.11;
      nodeMat.color.setHex(0x8f4a09);
      nodeMat.opacity = 0.28;
    } else {
      wireMat.color.setHex(0xe38b18);
      wireMat.opacity = 0.14;
      nodeMat.color.setHex(0xfce38e);
      nodeMat.opacity = 0.42;
    }
  }
  applyThemeColors();

  const themeObserver = new MutationObserver(applyThemeColors);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // Gentle pointer parallax
  let targetCamX = 0;
  let targetCamY = 6.2;
  const onPointerMove = (e) => {
    const nx = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2;
    const ny = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 2;
    targetCamX = nx * 1.1;
    targetCamY = 6.2 - ny * 0.55;
  };
  window.addEventListener("pointermove", onPointerMove, { passive: true });

  const onResize = () => {
    camera.aspect = window.innerWidth / Math.max(1, window.innerHeight);
    camera.updateProjectionMatrix();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.setSize(window.innerWidth, window.innerHeight, false);
  };
  window.addEventListener("resize", onResize);

  function updateGeometry(t) {
    for (let i = 0; i < posAttr.count; i++) {
      const x = baseX[i];
      const z = baseZ[i];
      const y =
        Math.sin(x * 0.24 + t * 0.45) * 0.65 +
        Math.cos(z * 0.32 - t * 0.35) * 0.55 +
        Math.sin((x + z) * 0.16 + t * 0.25) * 0.35;
      posAttr.setY(i, y);
    }
    posAttr.needsUpdate = true;

    const np = nodeGeo.attributes.position;
    for (let i = 0; i < nodeCount; i++) {
      const seed = nodeSeed[i];
      np.setY(i, np.getY(i) + Math.sin(t * 0.6 + seed) * 0.0025);
    }
    np.needsUpdate = true;

    orbs.forEach((orb, idx) => {
      orb.rotation.y = t * (0.12 + idx * 0.04);
      orb.rotation.x = t * 0.06;
      orb.position.y = orb.userData.baseY + Math.sin(t * 0.5 + idx * 1.4) * 0.35;
    });
  }

  let rafId = 0;
  const clock = new THREE.Clock();

  function renderFrame() {
    const elapsed = clock.getElapsedTime();
    updateGeometry(elapsed);
    camera.position.x += (targetCamX - camera.position.x) * 0.04;
    camera.position.y += (targetCamY - camera.position.y) * 0.04;
    camera.lookAt(0, -1.2, 0);
    renderer.render(scene, camera);
  }

  function loop() {
    if (!document.hidden && !prefersReducedMotion) {
      renderFrame();
    }
    rafId = requestAnimationFrame(loop);
  }

  // Render initial frame immediately (even under reduced-motion)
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
    planeGeo.dispose();
    wireMat.dispose();
    nodeGeo.dispose();
    nodeMat.dispose();
    orbGeo.dispose();
    orbMats.forEach((m) => m.dispose());
    renderer.dispose();
  };
}
