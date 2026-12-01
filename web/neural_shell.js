/**
 * web/neural_shell.js
 * Three.js WebGL 3D Neural Shell + Pinched Toroidal Vortex + Radial Vector Spikes
 * + Live 3D-projected Bezier Neural Threads linking LIVE TRADES to the 3D Sphere.
 */

import * as THREE from "/vendor/three.module.min.js";

function createGlowSpriteTexture() {
  const size = 64;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const ctx = c.getContext("2d");
  const grad = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  grad.addColorStop(0.0, "rgba(255, 255, 255, 1.0)");
  grad.addColorStop(0.25, "rgba(165, 243, 252, 0.85)");
  grad.addColorStop(0.55, "rgba(56, 189, 248, 0.28)");
  grad.addColorStop(1.0, "rgba(0, 0, 0, 0.0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

export class NeuralShell3D {
  constructor(mountEl, overlayCanvasEl) {
    this.mount = mountEl;
    this.overlay = overlayCanvasEl;
    this.overlayCtx = overlayCanvasEl ? overlayCanvasEl.getContext("2d") : null;

    this.scene = new THREE.Scene();
    const w = mountEl.clientWidth || 720;
    const h = mountEl.clientHeight || 440;

    this.camera = new THREE.PerspectiveCamera(42, w / h, 0.1, 100);
    this.camera.position.set(0, 0.15, 6.2);

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h);
    this.renderer.setClearColor(0x000000, 0);
    mountEl.appendChild(this.renderer.domElement);

    this.rootGroup = new THREE.Group();
    this.scene.add(this.rootGroup);

    this.spriteTex = createGlowSpriteTexture();
    this.anchorNodes = [];       // Local 3D anchor points on left hemisphere for Bezier links
    this.basePositions = null;
    this.spikeBase = null;
    this.spikeTipBase = null;

    this.vix = 14.5;
    this.rsi = 55.0;
    this.pulseEnergy = 0.0;
    this.lastPulseId = 0;

    // Smooth pointer orbit state
    this.isDragging = false;
    this.prevPtr = { x: 0, y: 0 };
    this.rotVel = { x: 0.0012, y: 0.0032 };
    this.targetRot = { x: 0.18, y: -0.25 };

    this._buildRadarReticle();
    this._buildNeuralSphere();
    this._bindEvents();

    this.clock = new THREE.Clock();
    this._animate();
  }

  /**
   * Concentric circular radar/reticle HUD rings behind/around the 3D sphere
   */
  _buildRadarReticle() {
    this.reticleGroup = new THREE.Group();
    const ringRadii = [2.25, 2.55, 2.82];
    ringRadii.forEach((r, idx) => {
      const segs = 128;
      const pts = [];
      for (let i = 0; i <= segs; i++) {
        const a = (i / segs) * Math.PI * 2;
        pts.push(new THREE.Vector3(Math.cos(a) * r, Math.sin(a) * r, -0.4));
      }
      const geom = new THREE.BufferGeometry().setFromPoints(pts);
      const mat = new THREE.LineBasicMaterial({
        color: idx === 1 ? 0x22d3ee : 0x1e3a5f,
        transparent: true,
        opacity: idx === 1 ? 0.28 : 0.2,
      });
      this.reticleGroup.add(new THREE.Line(geom, mat));
    });

    // Tick marks around outer ring
    const tickPts = [];
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2;
      const rIn = i % 6 === 0 ? 2.46 : 2.51;
      const rOut = 2.59;
      tickPts.push(
        new THREE.Vector3(Math.cos(a) * rIn, Math.sin(a) * rIn, -0.4),
        new THREE.Vector3(Math.cos(a) * rOut, Math.sin(a) * rOut, -0.4)
      );
    }
    const tickGeom = new THREE.BufferGeometry().setFromPoints(tickPts);
    const tickMat = new THREE.LineBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.35,
    });
    this.reticleGroup.add(new THREE.LineSegments(tickGeom, tickMat));
    this.scene.add(this.reticleGroup);
  }

  /**
   * Builds the iconic 3D toroidal-spherical neural network with:
   * - Pinched off-center vortex core (bright cyan-white concentration)
   * - Dense filament web (icy white, cyan, cobalt blue, violet, green/amber nodes)
   * - Radial vector spikes & tip nodes
   */
  _buildNeuralSphere() {
    const N = 2200;
    const pts = [];
    const colors = [];

    const palette = [
      new THREE.Color(0xeefaff), // silky icy white
      new THREE.Color(0x38bdf8), // icy cyan-blue
      new THREE.Color(0x60a5fa), // sky cobalt
      new THREE.Color(0x9d7ff7), // soft lavender-violet
      new THREE.Color(0x10f59d), // emerald accent
      new THREE.Color(0xffb830), // amber accent
    ];

    // Torus-warped spherical distribution creating a true hollow pinched vortex cavity
    const golden = Math.PI * (3 - Math.sqrt(5));
    const vortexAxis = new THREE.Vector3(0.38, 0.06, 0.92).normalize();

    for (let i = 0; i < N; i++) {
      const t = i / N;
      const y = 1 - t * 2;
      const rad = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = golden * i;

      const dir = new THREE.Vector3(Math.cos(theta) * rad, y, Math.sin(theta) * rad);
      const dot = dir.dot(vortexAxis);

      // Smooth organic harmonic surface ripples (no jagged spikes inside core)
      const wave =
        1.0 +
        0.04 * Math.sin(theta * 4.0 + y * 3.0) +
        0.03 * Math.cos(y * 6.0 - theta * 2.0);

      // Push points radially away from the vortex axis in a smooth funnel torus
      const perp = dir.clone().addScaledVector(vortexAxis, -dot);
      const perpLen = perp.length();
      let p;
      if (dot > 0.45 && perpLen < 0.62) {
        // Funnel into a silky pinched toroidal hole rather than collapsing into a flat blob
        const rimDir = perpLen > 0.001 ? perp.normalize() : new THREE.Vector3(1, 0, 0);
        const holeRadius = 0.42 + (1.0 - dot) * 1.1;
        const depth = 0.72 + (dot - 0.45) * 0.45;
        p = rimDir.multiplyScalar(holeRadius).addScaledVector(vortexAxis, depth);
      } else {
        const radius = 1.72 * wave * (0.94 + 0.1 * ((i * 53) % 10) / 10);
        p = dir.multiplyScalar(radius);
      }

      pts.push(p);

      // Silky gradient: bright icy white-cyan around the pinched vortex rim, cobalt/violet outer shell
      let col;
      if (dot > 0.48) {
        col = palette[0].clone().lerp(palette[1], 0.42);
      } else {
        const rPick = (i * 19) % 100;
        if (rPick < 34) col = palette[1];
        else if (rPick < 64) col = palette[2];
        else if (rPick < 84) col = palette[3];
        else if (rPick < 93) col = palette[0];
        else if (rPick < 97) col = palette[4];
        else col = palette[5];
      }
      colors.push(col);
    }

    // 1) Fine glowing particle nodes (delicate stardust, not large blobs)
    const nodePos = new Float32Array(N * 3);
    const nodeCol = new Float32Array(N * 3);
    for (let i = 0; i < N; i++) {
      nodePos[i * 3] = pts[i].x;
      nodePos[i * 3 + 1] = pts[i].y;
      nodePos[i * 3 + 2] = pts[i].z;
      nodeCol[i * 3] = colors[i].r;
      nodeCol[i * 3 + 1] = colors[i].g;
      nodeCol[i * 3 + 2] = colors[i].b;
    }
    this.basePositions = new Float32Array(nodePos);

    const nodeGeom = new THREE.BufferGeometry();
    nodeGeom.setAttribute("position", new THREE.BufferAttribute(nodePos, 3));
    nodeGeom.setAttribute("color", new THREE.BufferAttribute(nodeCol, 3));

    const nodeMat = new THREE.PointsMaterial({
      size: 0.048,
      map: this.spriteTex,
      vertexColors: true,
      transparent: true,
      opacity: 0.86,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    this.nodePoints = new THREE.Points(nodeGeom, nodeMat);
    this.rootGroup.add(this.nodePoints);

    // 2) Soft radial atmospheric glow at vortex focal cavity (no star/blob outline)
    const glowMat = new THREE.SpriteMaterial({
      map: this.spriteTex,
      color: 0xbae6fd,
      transparent: true,
      opacity: 0.32,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    const coreGlow = new THREE.Sprite(glowMat);
    coreGlow.position.copy(vortexAxis).multiplyScalar(0.82);
    coreGlow.scale.set(1.15, 1.15, 1.0);
    this.rootGroup.add(coreGlow);

    // 3) Dense silky filament threads connecting nearby neighbors
    const linePos = [];
    const lineCol = [];
    const maxDistSq = 0.34 * 0.34;

    for (let i = 0; i < N; i += 1) {
      let links = 0;
      const pi = pts[i];
      for (let j = i + 1; j < Math.min(N, i + 150); j++) {
        const pj = pts[j];
        const dx = pi.x - pj.x;
        const dy = pi.y - pj.y;
        const dz = pi.z - pj.z;
        const d2 = dx * dx + dy * dy + dz * dz;
        if (d2 < maxDistSq) {
          linePos.push(pi.x, pi.y, pi.z, pj.x, pj.y, pj.z);
          lineCol.push(
            colors[i].r, colors[i].g, colors[i].b,
            colors[j].r, colors[j].g, colors[j].b
          );
          links++;
          if (links >= 3) break;
        }
      }
    }

    const lineGeom = new THREE.BufferGeometry();
    lineGeom.setAttribute("position", new THREE.Float32BufferAttribute(linePos, 3));
    lineGeom.setAttribute("color", new THREE.Float32BufferAttribute(lineCol, 3));
    const lineMat = new THREE.LineBasicMaterial({
      vertexColors: true,
      transparent: true,
      opacity: 0.24,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    this.filaments = new THREE.LineSegments(lineGeom, lineMat);
    this.rootGroup.add(this.filaments);

    // 4) Fine radial outward vector needles + micro endpoint dots
    const spikeCount = 240;
    const spikePos = new Float32Array(spikeCount * 6);
    const spikeCol = new Float32Array(spikeCount * 6);
    const tipPos = new Float32Array(spikeCount * 3);
    const tipCol = new Float32Array(spikeCount * 3);

    for (let k = 0; k < spikeCount; k++) {
      const idx = Math.floor((k / spikeCount) * N);
      const base = pts[idx];
      const norm = base.clone().normalize();
      const len = 0.16 + ((k * 17) % 10) * 0.025;
      const tip = base.clone().addScaledVector(norm, len);

      spikePos[k * 6] = base.x;
      spikePos[k * 6 + 1] = base.y;
      spikePos[k * 6 + 2] = base.z;
      spikePos[k * 6 + 3] = tip.x;
      spikePos[k * 6 + 4] = tip.y;
      spikePos[k * 6 + 5] = tip.z;

      const c = colors[idx];
      spikeCol[k * 6] = c.r;
      spikeCol[k * 6 + 1] = c.g;
      spikeCol[k * 6 + 2] = c.b;
      spikeCol[k * 6 + 3] = 0.85;
      spikeCol[k * 6 + 4] = 0.96;
      spikeCol[k * 6 + 5] = 1.0;

      tipPos[k * 3] = tip.x;
      tipPos[k * 3 + 1] = tip.y;
      tipPos[k * 3 + 2] = tip.z;
      tipCol[k * 3] = c.r;
      tipCol[k * 3 + 1] = c.g;
      tipCol[k * 3 + 2] = c.b;
    }

    this.spikeBase = new Float32Array(spikePos);
    const spikeGeom = new THREE.BufferGeometry();
    spikeGeom.setAttribute("position", new THREE.BufferAttribute(spikePos, 3));
    spikeGeom.setAttribute("color", new THREE.BufferAttribute(spikeCol, 3));
    this.spikes = new THREE.LineSegments(
      spikeGeom,
      new THREE.LineBasicMaterial({
        vertexColors: true,
        transparent: true,
        opacity: 0.42,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      })
    );
    this.rootGroup.add(this.spikes);

    const tipGeom = new THREE.BufferGeometry();
    tipGeom.setAttribute("position", new THREE.BufferAttribute(tipPos, 3));
    tipGeom.setAttribute("color", new THREE.BufferAttribute(tipCol, 3));
    this.spikeTips = new THREE.Points(
      tipGeom,
      new THREE.PointsMaterial({
        size: 0.042,
        map: this.spriteTex,
        vertexColors: true,
        transparent: true,
        opacity: 0.9,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      })
    );
    this.rootGroup.add(this.spikeTips);

    // 5) Anchor nodes on the left hemisphere for live Bezier threads
    this.anchorNodes = [
      new THREE.Vector3(-1.62, 0.72, 0.35),
      new THREE.Vector3(-1.74, 0.32, 0.42),
      new THREE.Vector3(-1.76, -0.08, 0.38),
      new THREE.Vector3(-1.65, -0.52, 0.28),
      new THREE.Vector3(-1.42, -0.92, 0.22),
    ];
  }

  _bindEvents() {
    const dom = this.renderer.domElement;
    dom.addEventListener("pointerdown", (e) => {
      this.isDragging = true;
      this.prevPtr = { x: e.clientX, y: e.clientY };
    });
    window.addEventListener("pointerup", () => {
      this.isDragging = false;
    });
    window.addEventListener("pointermove", (e) => {
      if (!this.isDragging) return;
      const dx = e.clientX - this.prevPtr.x;
      const dy = e.clientY - this.prevPtr.y;
      this.prevPtr = { x: e.clientX, y: e.clientY };
      this.targetRot.y += dx * 0.008;
      this.targetRot.x += dy * 0.008;
      this.rotVel.y = dx * 0.002;
      this.rotVel.x = dy * 0.002;
    });
    dom.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        this.camera.position.z = Math.max(4.1, Math.min(8.8, this.camera.position.z + e.deltaY * 0.003));
      },
      { passive: false }
    );

    window.addEventListener("resize", () => this.resize());
  }

  resize() {
    const w = this.mount.clientWidth || 720;
    const h = this.mount.clientHeight || 440;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  updateTelemetry(state) {
    if (!state || !state.market) return;
    this.vix = state.market.vix || 14.5;
    this.rsi = state.indicators ? state.indicators.rsi : 50.0;
    if (state.pulse && state.pulse.id !== this.lastPulseId) {
      this.lastPulseId = state.pulse.id;
      this.pulseEnergy = 1.0;
    }
  }

  /**
   * Draws glowing curved green & amber Bezier filaments from active trade cards
   * in LIVE TRADES directly into moving 3D-projected points on the Neural Shell.
   */
  _drawBezierLinks(elapsed) {
    if (!this.overlay || !this.overlayCtx) return;
    const ow = window.innerWidth;
    const oh = window.innerHeight;
    if (this.overlay.width !== ow || this.overlay.height !== oh) {
      this.overlay.width = ow;
      this.overlay.height = oh;
    }
    const ctx = this.overlayCtx;
    ctx.clearRect(0, 0, ow, oh);

    const tradeRows = document.querySelectorAll("#live-trades-list .trade-row");
    const canvasRect = this.renderer.domElement.getBoundingClientRect();
    if (!tradeRows.length || canvasRect.width < 10) return;

    const maxLinks = Math.min(4, tradeRows.length, this.anchorNodes.length);
    this.rootGroup.updateMatrixWorld();

    for (let i = 0; i < maxLinks; i++) {
      const row = tradeRows[i];
      const rowRect = row.getBoundingClientRect();
      // Skip if scrolled out of live trades container
      const containerRect = document.getElementById("live-trades-list")?.getBoundingClientRect();
      if (containerRect && (rowRect.top < containerRect.top - 4 || rowRect.bottom > containerRect.bottom + 4)) {
        continue;
      }

      const startX = rowRect.right - 2;
      const startY = rowRect.top + rowRect.height / 2;

      // Project 3D anchor node into viewport pixel coordinates
      const worldPt = this.anchorNodes[i].clone().applyMatrix4(this.rootGroup.matrixWorld);
      const proj = worldPt.project(this.camera);
      const endX = canvasRect.left + ((proj.x + 1) / 2) * canvasRect.width;
      const endY = canvasRect.top + ((-proj.y + 1) / 2) * canvasRect.height;

      const tone = row.dataset.tone || "green";
      const strokeCol =
        tone === "amber" ? "rgba(255, 184, 48, 0.65)" :
        tone === "red"   ? "rgba(255, 59, 92, 0.55)" :
        tone === "cyan"  ? "rgba(34, 211, 238, 0.65)" :
                           "rgba(16, 245, 157, 0.65)";

      const cp1X = startX + (endX - startX) * 0.42;
      const cp1Y = startY + Math.sin(elapsed * 1.4 + i) * 14;
      const cp2X = startX + (endX - startX) * 0.72;
      const cp2Y = endY + Math.cos(elapsed * 1.1 + i) * 18;

      ctx.save();
      ctx.beginPath();
      ctx.moveTo(startX, startY);
      ctx.bezierCurveTo(cp1X, cp1Y, cp2X, cp2Y, endX, endY);
      ctx.strokeStyle = strokeCol;
      ctx.lineWidth = 1.35;
      ctx.shadowBlur = 8;
      ctx.shadowColor = strokeCol;
      ctx.stroke();

      // Animated traveling signal packet along the Bezier thread
      const t = (elapsed * 0.55 + i * 0.27) % 1.0;
      const mt = 1 - t;
      const px =
        mt * mt * mt * startX +
        3 * mt * mt * t * cp1X +
        3 * mt * t * t * cp2X +
        t * t * t * endX;
      const py =
        mt * mt * mt * startY +
        3 * mt * mt * t * cp1Y +
        3 * mt * t * t * cp2Y +
        t * t * t * endY;

      ctx.beginPath();
      ctx.arc(px, py, 2.4, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.shadowBlur = 10;
      ctx.shadowColor = strokeCol;
      ctx.fill();

      // Glowing endpoint dot on the 3D sphere
      ctx.beginPath();
      ctx.arc(endX, endY, 3.0, 0, Math.PI * 2);
      ctx.fillStyle = strokeCol;
      ctx.fill();
      ctx.restore();
    }
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const elapsed = this.clock.getElapsedTime();

    // Gentle auto rotation + inertia when not dragging
    if (!this.isDragging) {
      const speedBoost = 1.0 + this.pulseEnergy * 1.6;
      this.targetRot.y += 0.0028 * speedBoost;
      this.targetRot.x = 0.16 + Math.sin(elapsed * 0.35) * 0.12;
    }

    this.rootGroup.rotation.y += (this.targetRot.y - this.rootGroup.rotation.y) * 0.08;
    this.rootGroup.rotation.x += (this.targetRot.x - this.rootGroup.rotation.x) * 0.08;

    // Subtle radar reticle rotation
    this.reticleGroup.rotation.z = elapsed * 0.06;

    // Breathing / pulse reaction on trades & VIX
    this.pulseEnergy *= 0.94;
    const breath = 1.0 + Math.sin(elapsed * 1.8) * 0.015 + this.pulseEnergy * 0.055;
    this.rootGroup.scale.setScalar(breath);

    // Subtle shimmer on spike tips
    this.spikeTips.material.size = 0.042 + this.pulseEnergy * 0.032;
    this.filaments.material.opacity = 0.24 + this.pulseEnergy * 0.22;

    const mountRect = this.mount.getBoundingClientRect();
    if (mountRect.width > 10 && mountRect.height > 10) {
      this.renderer.render(this.scene, this.camera);
    }
    this._drawBezierLinks(elapsed);
  }
}
