/**
 * bg3d.js — Live 3D Photorealistic Mumbai BKC Financial District Backdrop.
 * Renders the authentic BKC night glass skyscrapers (/assets/bkc-night-bg.jpg)
 * inside a Three.js 3D depth-parallax shader scene with:
 *   1. Real architectural 3D depth parallax relief + smooth camera motion.
 *   2. Individual office window bays across 7 tower facades switching ON and OFF.
 *   3. Curved atrium LED stock ticker mapped directly onto the building fascia,
 *      fed by real live market data via updateBg3DLiveMarket().
 *   4. Subtle atrium glass / wet-asphalt live ticker reflections & skyline beacons.
 */

import * as THREE from "/vendor/three.module.min.js";

const IMG_W = 1344;
const IMG_H = 756;
const TOTAL_BAYS = 149;

const DEFAULT_TICKER_ITEMS = [
  { sym: "NSE / BSE", pxText: "BKC LIVE FEED", pct: 0, neutral: true },
  { sym: "DHANVIX", pxText: "SYNCING QUOTES", pct: 0, neutral: true },
];

let activeItems = DEFAULT_TICKER_ITEMS;
let activeMarketStatus = "";
let activeTickerCanvas = null;
let activeTickerTex = null;
let activeTickerWidthRatio = 1.0;

function drawLiveTickerCanvas(items, marketStatus) {
  if (!activeTickerCanvas) {
    activeTickerCanvas = document.createElement("canvas");
    activeTickerCanvas.width = 2048;
    activeTickerCanvas.height = 96;
  }
  const c = activeTickerCanvas;
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, c.width, c.height);

  // Subtle dark LED module substrate gradient
  const bgGrad = ctx.createLinearGradient(0, 0, 0, c.height);
  bgGrad.addColorStop(0, "#070b12");
  bgGrad.addColorStop(0.5, "#0b111c");
  bgGrad.addColorStop(1, "#060910");
  ctx.fillStyle = bgGrad;
  ctx.fillRect(0, 0, c.width, c.height);

  const feed = Array.isArray(items) && items.length ? items : DEFAULT_TICKER_ITEMS;
  const segments = [];
  if (marketStatus) {
    segments.push({ sym: String(marketStatus).toUpperCase(), pxText: "●", pct: 0, neutral: true });
  }
  for (let i = 0; i < Math.min(feed.length, 16); i++) {
    segments.push(feed[i]);
  }

  ctx.textBaseline = "middle";
  const cy = c.height * 0.52;

  // Measure one complete cycle so we tile cleanly for seamless wrap-around scrolling
  const measurePass = () => {
    let w = 0;
    for (const it of segments) {
      ctx.font = "800 34px 'JetBrains Mono', 'Segoe UI', sans-serif";
      w += ctx.measureText(String(it.sym || "")).width + 14;
      if (it.pxText) {
        ctx.font = "600 30px 'JetBrains Mono', 'Segoe UI', sans-serif";
        w += ctx.measureText(String(it.pxText)).width + 12;
      }
      if (!it.neutral) {
        const up = Number(it.pct || 0) >= 0;
        const pctTxt = `${up ? "▲" : "▼"} ${up ? "+" : ""}${Number(it.pct || 0).toFixed(2)}%`;
        ctx.font = "700 28px 'JetBrains Mono', 'Segoe UI', sans-serif";
        w += ctx.measureText(pctTxt).width + 18;
      }
      w += 42; // separator diamond gap
    }
    return Math.max(420, w);
  };

  const cycleW = measurePass();
  const reps = Math.max(1, Math.ceil(c.width / cycleW) + 1);
  // Compute scale factor so exact integer cycles fill 2048px seamlessly with zero seam jump
  const targetCycles = Math.max(1, Math.round(c.width / cycleW));
  const scaleX = c.width / (targetCycles * cycleW);
  activeTickerWidthRatio = 1.0;

  ctx.save();
  ctx.scale(scaleX, 1);
  let x = 20;
  for (let r = 0; r < targetCycles + 1; r++) {
    if (x * scaleX > c.width + 64) break;
    for (const it of segments) {
      const sym = String(it.sym || "").toUpperCase();
      ctx.font = "800 34px 'JetBrains Mono', 'Segoe UI', sans-serif";
      ctx.fillStyle = it.neutral ? "#fbbf24" : "#f8fafc";
      ctx.fillText(sym, x, cy);
      x += ctx.measureText(sym).width + 14;

      if (it.pxText) {
        ctx.font = "600 30px 'JetBrains Mono', 'Segoe UI', sans-serif";
        ctx.fillStyle = it.neutral ? "#e2e8f0" : "#cbd5e1";
        ctx.fillText(String(it.pxText), x, cy);
        x += ctx.measureText(String(it.pxText)).width + 12;
      }

      if (!it.neutral) {
        const pctNum = Number(it.pct || 0);
        const up = pctNum >= 0;
        const pctTxt = `${up ? "▲" : "▼"} ${up ? "+" : ""}${pctNum.toFixed(2)}%`;
        ctx.font = "700 28px 'JetBrains Mono', 'Segoe UI', sans-serif";
        ctx.fillStyle = up ? "#34f59a" : "#ff5a5f";
        ctx.fillText(pctTxt, x, cy);
        x += ctx.measureText(pctTxt).width + 18;
      }

      ctx.font = "700 22px 'Segoe UI', sans-serif";
      ctx.fillStyle = "rgba(245, 184, 65, 0.72)";
      ctx.fillText("◆", x, cy);
      x += 42;
    }
  }
  ctx.restore();

  if (activeTickerTex) {
    activeTickerTex.needsUpdate = true;
  }
}

export function updateBg3DLiveMarket(items, marketStatus = "") {
  if (!Array.isArray(items) || !items.length) return;
  const sig = items.map((i) => `${i.sym}:${i.pxText}:${Number(i.pct || 0).toFixed(2)}`).join("|") + "|" + marketStatus;
  if (updateBg3DLiveMarket._lastSig === sig) return;
  updateBg3DLiveMarket._lastSig = sig;
  activeItems = items;
  activeMarketStatus = marketStatus || "";
  if (activeTickerTex) {
    drawLiveTickerCanvas(activeItems, activeMarketStatus);
  }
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
  const camera = new THREE.PerspectiveCamera(36, window.innerWidth / Math.max(1, window.innerHeight), 0.1, 100);
  camera.position.set(0, 0, 10);

  // Build initial Live LED Ticker Texture
  drawLiveTickerCanvas(activeItems, activeMarketStatus);
  activeTickerTex = new THREE.CanvasTexture(activeTickerCanvas);
  activeTickerTex.wrapS = THREE.RepeatWrapping;
  activeTickerTex.wrapT = THREE.ClampToEdgeWrapping;
  activeTickerTex.minFilter = THREE.LinearFilter;
  activeTickerTex.magFilter = THREE.LinearFilter;
  activeTickerTex.needsUpdate = true;

  // Per-bay dynamic office lighting state (256 x 1 RGBA DataTexture)
  // R: lighting level (0.50 = baseline, <0.48 = dimmed OFF, >0.52 = lit ON)
  // G: color temperature (0 = warm tungsten gold, 255 = cool daylight fluorescent)
  const bayData = new Uint8Array(256 * 4);
  const bayStates = [];
  for (let i = 0; i < 256; i++) {
    const baseState = 0.5;
    const warmCool = ((i * 73) % 100) / 100.0;
    bayStates.push({
      cur: baseState,
      target: baseState,
      warm: warmCool,
      nextChange: 0.4 + ((i * 37) % 100) * 0.09,
      speed: 3.5 + ((i * 19) % 5),
    });
    bayData[i * 4 + 0] = Math.round(baseState * 255);
    bayData[i * 4 + 1] = Math.round(warmCool * 255);
    bayData[i * 4 + 2] = 255;
    bayData[i * 4 + 3] = 255;
  }

  // Kick off initial varied office states immediately so the towers look alive on first frame
  for (let i = 1; i <= TOTAL_BAYS; i++) {
    const r = ((i * 1103515245 + 12345) >>> 16) % 100;
    if (r < 24) {
      bayStates[i].target = 0.90 + (r % 10) * 0.01;
      bayStates[i].cur = bayStates[i].target;
    } else if (r < 42) {
      bayStates[i].target = 0.14 + (r % 8) * 0.01;
      bayStates[i].cur = bayStates[i].target;
    }
    bayData[i * 4 + 0] = Math.round(bayStates[i].cur * 255);
  }

  const bayStateTex = new THREE.DataTexture(bayData, 256, 1, THREE.RGBAFormat);
  bayStateTex.minFilter = THREE.NearestFilter;
  bayStateTex.magFilter = THREE.NearestFilter;
  bayStateTex.needsUpdate = true;

  // Placeholder 1x1 dark texture before real BKC photo finishes streaming
  const placeholderTex = new THREE.DataTexture(new Uint8Array([8, 12, 20, 255]), 1, 1, THREE.RGBAFormat);
  placeholderTex.needsUpdate = true;

  const uniforms = {
    uPhoto: { value: placeholderTex },
    uMeta: { value: placeholderTex },
    uBayTex: { value: bayStateTex },
    uTickerTex: { value: activeTickerTex },
    uImgSize: { value: new THREE.Vector2(IMG_W, IMG_H) },
    uViewAspect: { value: window.innerWidth / Math.max(1, window.innerHeight) },
    uParallax: { value: new THREE.Vector2(0, 0) },
    uTime: { value: 0 },
    uTickerScroll: { value: 0 },
    uLightMode: { value: document.documentElement.getAttribute("data-theme") === "light" ? 1.0 : 0.0 },
    uReady: { value: 0.0 },
  };

  const vertexShader = /* glsl */ `
    varying vec2 vUv;
    void main() {
      vUv = uv;
      gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
    }
  `;

  const fragmentShader = /* glsl */ `
    precision highp float;
    uniform sampler2D uPhoto;
    uniform sampler2D uMeta;
    uniform sampler2D uBayTex;
    uniform sampler2D uTickerTex;
    uniform vec2 uImgSize;
    uniform float uViewAspect;
    uniform vec2 uParallax;
    uniform float uTime;
    uniform float uTickerScroll;
    uniform float uLightMode;
    uniform float uReady;

    varying vec2 vUv;

    float yTopPx(float x) {
      return 0.000438869438 * x * x - 0.586014408 * x + 614.777675 - 0.8;
    }

    float yBotPx(float x) {
      return 0.000381342758 * x * x - 0.509411642 * x + 615.449066 + 1.4;
    }

    vec2 toCoverUv(vec2 screenUv) {
      float imgAspect = uImgSize.x / uImgSize.y;
      vec2 uv = screenUv - 0.5;
      // Zoom slightly (1.06) to prevent border clamping under 3D parallax & tilt
      uv /= 1.06;
      if (uViewAspect > imgAspect) {
        uv.y *= imgAspect / uViewAspect;
      } else {
        uv.x *= uViewAspect / imgAspect;
      }
      return uv + 0.5;
    }

    void main() {
      if (uReady < 0.5) {
        vec3 fallback = mix(vec3(0.025, 0.038, 0.065), vec3(0.75, 0.82, 0.90), uLightMode);
        gl_FragColor = vec4(fallback, 1.0);
        return;
      }

      vec2 baseUv = toCoverUv(vUv);

      // 4-step iterative depth-parallax mapping so towers shift forward in 3D space
      vec2 pUv = baseUv;
      for (int i = 0; i < 4; i++) {
        float d = texture2D(uMeta, clamp(pUv, 0.002, 0.998)).b;
        pUv = baseUv - uParallax * (d - 0.22);
      }
      pUv = clamp(pUv, 0.001, 0.999);

      vec3 col = texture2D(uPhoto, pUv).rgb;
      vec4 meta = texture2D(uMeta, pUv);
      float bayId = floor(meta.r * 255.0 + 0.5);
      float bayMask = meta.g;
      float depthVal = meta.b;

      // 1. Dynamic Office Window Lights (ON and OFF states per indexed room bay)
      if (bayId > 0.5 && bayMask > 0.01) {
        vec4 bState = texture2D(uBayTex, vec2((bayId + 0.5) / 256.0, 0.5));
        float st = bState.r;
        if (st < 0.47) {
          float offAmt = clamp((0.47 - st) / 0.40, 0.0, 1.0);
          vec3 darkGlass = col * 0.22 + vec3(0.012, 0.022, 0.038);
          col = mix(col, darkGlass, offAmt * bayMask * 0.88);
        } else if (st > 0.53) {
          float onAmt = clamp((st - 0.53) / 0.44, 0.0, 1.0);
          vec3 warmHue = vec3(1.00, 0.78, 0.44);
          vec3 coolHue = vec3(0.80, 0.91, 1.00);
          vec3 roomTint = mix(warmHue, coolHue, bState.g);
          float luma = dot(col, vec3(0.299, 0.587, 0.114));
          // Multiply existing glass & office interior detail while warming/cooling gently (no milky flat blocks)
          vec3 exposedGlass = col * (1.85 + 1.35 * (1.0 - smoothstep(0.05, 0.45, luma)));
          vec3 ceilingBounce = roomTint * (0.08 + 0.22 * smoothstep(0.03, 0.22, luma));
          vec3 litRoom = exposedGlass * mix(vec3(1.0), roomTint * 1.15, 0.65) + ceilingBounce;
          col = mix(col, litRoom, onAmt * bayMask * 0.82);
        }
      }

      // 2. Curved Concave Atrium LED Ticker Tape (live quotes scrolling across facade)
      vec2 px = vec2(pUv.x * uImgSize.x, (1.0 - pUv.y) * uImgSize.y);
      if (px.x >= 380.0 && px.x <= 978.0) {
        float yt = yTopPx(px.x);
        float yb = yBotPx(px.x);
        if (px.y >= yt && px.y <= yb) {
          float tx = (px.x - 380.0) / 598.0;
          float ty = (px.y - yt) / max(1.0, yb - yt);
          // Concave cylindrical perspective foreshortening along atrium bowl
          float cx = (tx - 0.5) * 2.0;
          float arcTx = 0.5 + 0.5 * (cx * 0.84 + cx * cx * cx * 0.16);
          float ledU = fract(arcTx * 0.88 + uTickerScroll);
          float ledV = clamp(1.0 - ty, 0.02, 0.98);
          vec3 ledSample = texture2D(uTickerTex, vec2(ledU, ledV)).rgb;

          // Subtle physical SMD LED pixel pitch & architectural glass sheen
          float diodeGrid = 0.90 + 0.10 * sin(px.x * 2.6) * sin(px.y * 2.6);
          float sheenPos = fract(uTime * 0.08);
          float glassSheen = exp(-pow((tx - sheenPos) * 7.0, 2.0)) * 0.07;

          // Soft anti-aliased blending inside bezel trim
          float edgeY = smoothstep(0.0, 0.09, ty) * smoothstep(1.0, 0.91, ty);
          float edgeX = smoothstep(0.0, 0.015, tx) * smoothstep(1.0, 0.985, tx);
          vec3 finalLed = ledSample * diodeGrid * 1.16 + vec3(0.75, 0.88, 1.0) * glassSheen;
          col = mix(col, finalLed, edgeX * edgeY * 0.97);
        }

        // 3. Real-time Ticker Light Spill & Reflection on Glass Lobby Canopy & Wet Plaza below
        float distBelow = px.y - yb;
        if (distBelow > 2.0 && distBelow < 96.0 && px.x > 395.0 && px.x < 965.0) {
          float tx = (px.x - 380.0) / 598.0;
          float cx = (tx - 0.5) * 2.0;
          float arcTx = 0.5 + 0.5 * (cx * 0.84 + cx * cx * cx * 0.16);
          float ledU = fract(arcTx * 0.88 + uTickerScroll);
          vec3 glowSample = texture2D(uTickerTex, vec2(ledU, 0.5)).rgb;
          float lobbyMask = smoothstep(2.0, 12.0, distBelow) * smoothstep(96.0, 16.0, distBelow);
          float wingMask = smoothstep(395.0, 440.0, px.x) * smoothstep(965.0, 920.0, px.x);
          col += glowSample * lobbyMask * wingMask * 0.15;
        }
      }

      // 4. Wet Asphalt Street Shimmer + Distant Aviation Skyline Beacons
      if (px.y > 630.0) {
        float shimmer = sin(px.x * 0.08 + uTime * 0.9) * cos(px.y * 0.14 - uTime * 0.6);
        float puddle = smoothstep(630.0, 745.0, px.y) * smoothstep(0.18, 0.45, dot(col, vec3(0.3, 0.5, 0.2)));
        col += vec3(0.10, 0.08, 0.05) * puddle * max(0.0, shimmer) * 0.14;
      }

      // Twin aviation red beacons atop high corner roofs + far tower
      float b1 = exp(-dot(px - vec2(408.0, 62.0), px - vec2(408.0, 62.0)) / 18.0);
      float b2 = exp(-dot(px - vec2(948.0, 108.0), px - vec2(948.0, 108.0)) / 18.0);
      float pulse1 = pow(0.5 + 0.5 * sin(uTime * 2.4), 6.0);
      float pulse2 = pow(0.5 + 0.5 * sin(uTime * 2.4 + 1.4), 6.0);
      col += vec3(1.0, 0.18, 0.12) * (b1 * pulse1 * 0.65 + b2 * pulse2 * 0.65);

      // Subtle drifting Mumbai upper coastal atmospheric haze
      if (depthVal < 0.22) {
        float haze = (sin(pUv.x * 4.2 + uTime * 0.045) * 0.5 + 0.5) * (1.0 - smoothstep(0.0, 0.22, depthVal));
        col += vec3(0.025, 0.045, 0.075) * haze * 0.22;
      }

      // Gentle entrance atrium lobby warm breathing
      float atriumDist = length((px - vec2(680.0, 520.0)) / vec2(260.0, 75.0));
      float lobbyPulse = (1.0 - smoothstep(0.2, 1.0, atriumDist)) * (0.04 * sin(uTime * 0.85));
      col += vec3(1.0, 0.85, 0.55) * lobbyPulse;

      // Support Ivory Light theme smoothly without hiding the building or live ticker
      if (uLightMode > 0.01) {
        float luma = dot(col, vec3(0.299, 0.587, 0.114));
        vec3 daylightMist = mix(vec3(0.76, 0.83, 0.91), vec3(0.92, 0.95, 0.98), clamp(luma * 1.4, 0.0, 1.0));
        col = mix(col, daylightMist, 0.42 * uLightMode);
      }

      gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
    }
  `;

  // Perspective plane sized dynamically to fill camera frustum edge-to-edge
  const planeGeo = new THREE.PlaneGeometry(1, 1, 1, 1);
  const planeMat = new THREE.ShaderMaterial({
    uniforms,
    vertexShader,
    fragmentShader,
    depthWrite: false,
    depthTest: false,
  });
  const bgMesh = new THREE.Mesh(planeGeo, planeMat);
  scene.add(bgMesh);

  function fitPlaneToFrustum() {
    const dist = camera.position.z - bgMesh.position.z;
    const vFov = THREE.MathUtils.degToRad(camera.fov);
    const visH = 2 * Math.tan(vFov / 2) * dist;
    const visW = visH * camera.aspect;
    // Slight 1.03 overscan so subtle 3D mesh tilt never reveals black edge gap
    bgMesh.scale.set(visW * 1.03, visH * 1.03, 1);
    uniforms.uViewAspect.value = camera.aspect;
  }
  fitPlaneToFrustum();

  // Load clean BKC image + architectural bay/depth meta texture
  let photoTex = null;
  let metaTex = null;
  let loadedCount = 0;
  const loader = new THREE.TextureLoader();

  const onTexReady = () => {
    loadedCount += 1;
    if (loadedCount >= 2) {
      uniforms.uReady.value = 1.0;
      renderer.render(scene, camera);
    }
  };

  loader.load("/assets/bkc-night-bg.jpg?v=2", (tex) => {
    photoTex = tex;
    photoTex.minFilter = THREE.LinearFilter;
    photoTex.magFilter = THREE.LinearFilter;
    photoTex.colorSpace = THREE.NoColorSpace;
    uniforms.uPhoto.value = photoTex;
    onTexReady();
  }, undefined, () => onTexReady());

  loader.load("/assets/bkc-meta.png?v=2", (tex) => {
    metaTex = tex;
    metaTex.minFilter = THREE.NearestFilter;
    metaTex.magFilter = THREE.NearestFilter;
    uniforms.uMeta.value = metaTex;
    onTexReady();
  }, undefined, () => onTexReady());

  const updateTheme = () => {
    const isLight = document.documentElement.getAttribute("data-theme") === "light";
    uniforms.uLightMode.value = isLight ? 1.0 : 0.0;
    renderer.render(scene, camera);
  };
  const themeObserver = new MutationObserver(updateTheme);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  let pointerNX = 0;
  let pointerNY = 0;
  let smoothPX = 0;
  let smoothPY = 0;

  const onPointerMove = (e) => {
    pointerNX = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2;
    pointerNY = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 2;
  };
  window.addEventListener("pointermove", onPointerMove, { passive: true });

  const onResize = () => {
    camera.aspect = window.innerWidth / Math.max(1, window.innerHeight);
    camera.updateProjectionMatrix();
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
    renderer.setSize(window.innerWidth, window.innerHeight, false);
    fitPlaneToFrustum();
  };
  window.addEventListener("resize", onResize);

  function updateOfficeLights(dt) {
    let changed = false;
    for (let i = 1; i <= TOTAL_BAYS; i++) {
      const b = bayStates[i];
      b.nextChange -= dt;
      if (b.nextChange <= 0) {
        const roll = Math.random();
        if (roll < 0.34) {
          // Switch office ON brightly
          b.target = 0.85 + Math.random() * 0.14;
          b.warm = Math.random() < 0.62 ? Math.random() * 0.25 : 0.72 + Math.random() * 0.28;
          b.speed = 6.5; // crisp switch-on
        } else if (roll < 0.66) {
          // Switch office OFF to dark smoked glass
          b.target = 0.12 + Math.random() * 0.10;
          b.speed = 3.2;
        } else {
          // Return to natural baseline
          b.target = 0.50;
          b.speed = 2.8;
        }
        b.nextChange = 2.4 + Math.random() * 11.0;
      }
      const diff = b.target - b.cur;
      if (Math.abs(diff) > 0.004) {
        b.cur += diff * Math.min(1.0, dt * b.speed);
        bayData[i * 4 + 0] = Math.round(b.cur * 255);
        bayData[i * 4 + 1] = Math.round(b.warm * 255);
        changed = true;
      }
    }
    if (changed) {
      bayStateTex.needsUpdate = true;
    }
  }

  let rafId = 0;
  const clock = new THREE.Clock();
  let lastT = 0;

  function renderFrame() {
    const elapsed = clock.getElapsedTime();
    const dt = Math.min(0.05, Math.max(0.001, elapsed - lastT));
    lastT = elapsed;

    // Combine user pointer parallax with gentle ambient 3D architectural breathing
    const autoX = Math.sin(elapsed * 0.22) * 0.22;
    const autoY = Math.cos(elapsed * 0.17) * 0.16;
    const targetX = pointerNX * 0.78 + autoX;
    const targetY = pointerNY * 0.62 + autoY;

    smoothPX += (targetX - smoothPX) * 0.055;
    smoothPY += (targetY - smoothPY) * 0.055;

    uniforms.uTime.value = elapsed;
    uniforms.uTickerScroll.value = (uniforms.uTickerScroll.value + dt * 0.036) % 1.0;
    uniforms.uParallax.value.set(smoothPX * 0.017, -smoothPY * 0.012);

    // Subtle real 3D plane tilt in perspective frustum
    bgMesh.rotation.y = smoothPX * 0.014;
    bgMesh.rotation.x = -smoothPY * 0.010;

    updateOfficeLights(dt);
    renderer.render(scene, camera);
  }

  function loop() {
    if (!document.hidden && !prefersReducedMotion) {
      renderFrame();
    }
    rafId = requestAnimationFrame(loop);
  }

  if (!prefersReducedMotion) {
    rafId = requestAnimationFrame(loop);
  } else {
    renderer.render(scene, camera);
  }

  return () => {
    cancelAnimationFrame(rafId);
    themeObserver.disconnect();
    window.removeEventListener("pointermove", onPointerMove);
    window.removeEventListener("resize", onResize);
    if (photoTex) photoTex.dispose();
    if (metaTex) metaTex.dispose();
    if (activeTickerTex) activeTickerTex.dispose();
    bayStateTex.dispose();
    placeholderTex.dispose();
    planeGeo.dispose();
    planeMat.dispose();
    renderer.dispose();
  };
}
