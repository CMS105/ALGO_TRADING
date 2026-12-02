/**
 * web/neural_shell.js
 * Three.js WebGL 3D Cash Watchlist Telemetry Topology:
 * Plots Relative Volume x % Change x ATR across the NSE Cash Watchlist
 * with bullish/bearish coloring, concentric radar HUD rings, drag-to-orbit,
 * scroll-to-zoom, and live Bezier filaments linking Signal/Paper Fills -> 3D Nodes.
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
  grad.addColorStop(0.25, "rgba(255, 215, 0, 0.85)");
  grad.addColorStop(0.55, "rgba(212, 175, 55, 0.28)");
  grad.addColorStop(1.0, "rgba(0, 0, 0, 0.0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

function makeLabelSprite(text, colorHex = "#F5F5F5") {
  const c = document.createElement("canvas");
  c.width = 160;
  c.height = 42;
  const ctx = c.getContext("2d");
  ctx.font = "bold 16px 'JetBrains Mono', Consolas, monospace";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = "rgba(18, 18, 18, 0.88)";
  ctx.fillRect(10, 6, 140, 28);
  ctx.strokeStyle = "rgba(212, 175, 55, 0.42)";
  ctx.strokeRect(10, 6, 140, 28);
  ctx.fillStyle = colorHex;
  ctx.fillText(text, 80, 20);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false });
  const sp = new THREE.Sprite(mat);
  sp.scale.set(0.68, 0.18, 1);
  return sp;
}

export class NeuralShell3D {
  constructor(mountEl, overlayCanvasEl) {
    this.mount = mountEl;
    this.overlay = overlayCanvasEl;
    this.overlayCtx = overlayCanvasEl ? overlayCanvasEl.getContext("2d") : null;

    this.scene = new THREE.Scene();
    const w = mountEl?.clientWidth || 720;
    const h = mountEl?.clientHeight || 420;

    this.camera = new THREE.PerspectiveCamera(42, w / h, 0.1, 100);
    this.camera.position.set(0, 1.55, 6.45);
    this.camera.lookAt(0, -0.05, 0);

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h);
    this.renderer.setClearColor(0x000000, 0);
    if (mountEl) mountEl.appendChild(this.renderer.domElement);

    this.rootGroup = new THREE.Group();
    this.scene.add(this.rootGroup);
    this.barsGroup = new THREE.Group();
    this.rootGroup.add(this.barsGroup);

    this.spriteTex = createGlowSpriteTexture();
    this.anchorNodes = [
      new THREE.Vector3(-1.62, 0.65, 0.35),
      new THREE.Vector3(-1.72, 0.25, 0.42),
      new THREE.Vector3(-1.70, -0.15, 0.38),
      new THREE.Vector3(-1.55, -0.55, 0.28),
    ];
    this.lastTopologyKey = "";
    this.activeRing = null;

    // Orbit state
    this.isDragging = false;
    this.prevPtr = { x: 0, y: 0 };
    this.targetRot = { x: 0.24, y: -0.32 };

    this._buildRadarReticle();
    this._buildAmbientShell();
    this.updateTopology([]);
    this._bindEvents();

    this.clock = new THREE.Clock();
    this._animate();
  }

  _buildRadarReticle() {
    this.reticleGroup = new THREE.Group();
    const ringRadii = [1.55, 2.08, 2.58];
    ringRadii.forEach((r, idx) => {
      const segs = 96;
      const pts = [];
      for (let i = 0; i <= segs; i++) {
        const a = (i / segs) * Math.PI * 2;
        pts.push(new THREE.Vector3(Math.cos(a) * r, -0.12, Math.sin(a) * r));
      }
      const geom = new THREE.BufferGeometry().setFromPoints(pts);
      const mat = new THREE.LineBasicMaterial({
        color: idx === 1 ? 0xd4af37 : 0x383838,
        transparent: true,
        opacity: idx === 1 ? 0.36 : 0.28,
      });
      this.reticleGroup.add(new THREE.Line(geom, mat));
    });

    const tickPts = [];
    for (let i = 0; i < 64; i++) {
      const a = (i / 64) * Math.PI * 2;
      const rIn = i % 4 === 0 ? 2.46 : 2.52;
      const rOut = 2.62;
      tickPts.push(
        new THREE.Vector3(Math.cos(a) * rIn, -0.12, Math.sin(a) * rIn),
        new THREE.Vector3(Math.cos(a) * rOut, -0.12, Math.sin(a) * rOut)
      );
    }
    const tickGeom = new THREE.BufferGeometry().setFromPoints(tickPts);
    this.reticleGroup.add(
      new THREE.LineSegments(
        tickGeom,
        new THREE.LineBasicMaterial({ color: 0xd4af37, transparent: true, opacity: 0.36 })
      )
    );
    this.rootGroup.add(this.reticleGroup);
  }

  _buildAmbientShell() {
    // Subtle wireframe geodesic dome in Obsidian & Gold to elevate cockpit depth
    const ico = new THREE.IcosahedronGeometry(2.35, 1);
    const wire = new THREE.WireframeGeometry(ico);
    const mat = new THREE.LineBasicMaterial({
      color: 0xd4af37,
      transparent: true,
      opacity: 0.1,
      blending: THREE.AdditiveBlending,
      depthWrite: false,
    });
    this.shellWire = new THREE.LineSegments(wire, mat);
    this.rootGroup.add(this.shellWire);
  }

  /**
   * Updates 3D pillars representing Watchlist RelVol x % Change x ATR.
   */
  updateTopology(items) {
    const list = (items && items.length)
      ? items.slice(0, 18)
      : [
          { symbol: "SYNC", pct_change: 0, rel_volume: 1.0, atr_pct: 1.0, is_active: true, placeholder: true },
        ];

    const sigKey = list
      .map((x) => `${x.symbol}:${x.pct_change}:${x.rel_volume}:${x.atr_pct}:${x.is_active ? 1 : 0}`)
      .join("|");
    if (sigKey === this.lastTopologyKey) return;
    this.lastTopologyKey = sigKey;

    while (this.barsGroup.children.length > 0) {
      const ch = this.barsGroup.children.pop();
      if (ch.geometry) ch.geometry.dispose();
      if (ch.material) ch.material.dispose();
    }
    this.anchorNodes = [];
    this.activeRing = null;

    const count = list.length;
    const meshPts = [];

    list.forEach((item, idx) => {
      const angle = (idx / Math.max(1, count)) * Math.PI * 2;
      const pct = Number(item.pct_change || 0);
      const relVol = Math.max(0.2, Math.min(4.0, Number(item.rel_volume || 1.0)));
      const atrPct = Math.max(0.3, Math.min(4.0, Number(item.atr_pct || 1.2)));

      // Radial orbit offset driven by ATR%; Pillar height driven by RelVol x ATR%
      const orbitR = 1.15 + Math.min(1.15, atrPct * 0.35);
      const x = Math.cos(angle) * orbitR;
      const z = Math.sin(angle) * orbitR;

      const metricMag = Math.max(0.28, Math.min(1.75, (relVol * atrPct * 0.42) + Math.abs(pct) * 0.14));
      const isUp = pct >= 0.15;
      const isDown = pct <= -0.15;
      const colorHex = item.placeholder ? 0x6e6e6e : (isUp ? 0x10b981 : isDown ? 0xf43f5e : 0xd4af37);
      const dirSign = isDown ? -1 : 1;

      const barW = item.is_active ? 0.13 : 0.085;
      const geom = new THREE.BoxGeometry(barW, metricMag, barW);
      const mat = new THREE.MeshBasicMaterial({
        color: colorHex,
        transparent: true,
        opacity: item.is_active ? 0.92 : 0.72,
      });
      const bar = new THREE.Mesh(geom, mat);
      const centerY = dirSign * (metricMag * 0.5) - 0.12;
      bar.position.set(x, centerY, z);
      this.barsGroup.add(bar);

      // Tip glow sprite on top/bottom of each telemetry pillar
      const tipY = dirSign * metricMag - 0.12;
      const tipMat = new THREE.SpriteMaterial({
        map: this.spriteTex,
        color: colorHex,
        transparent: true,
        opacity: 0.9,
        blending: THREE.AdditiveBlending,
        depthWrite: false,
      });
      const tipSprite = new THREE.Sprite(tipMat);
      tipSprite.position.set(x, tipY, z);
      tipSprite.scale.setScalar(item.is_active ? 0.28 : 0.18);
      this.barsGroup.add(tipSprite);

      meshPts.push(new THREE.Vector3(x, tipY, z));
      if (this.anchorNodes.length < 4 && !item.placeholder) {
        this.anchorNodes.push(new THREE.Vector3(x, tipY, z));
      }

      // Label top movers & active stock cleanly without dipping below bottom HUD
      if (!item.placeholder && (item.is_active || idx < 5)) {
        const lblCol = isUp ? "#10B981" : isDown ? "#F43F5E" : "#D4AF37";
        const sp = makeLabelSprite(`${item.symbol} ${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`, lblCol);
        const lblY = isDown ? Math.max(-0.92, tipY - 0.14) : tipY + 0.21;
        sp.position.set(x, lblY, z);
        this.barsGroup.add(sp);
      }

      if (item.is_active && !item.placeholder) {
        const ringPts = [];
        for (let s = 0; s <= 40; s++) {
          const a = (s / 40) * Math.PI * 2;
          ringPts.push(new THREE.Vector3(Math.cos(a) * 0.24, 0, Math.sin(a) * 0.24));
        }
        const rGeom = new THREE.BufferGeometry().setFromPoints(ringPts);
        this.activeRing = new THREE.Line(
          rGeom,
          new THREE.LineBasicMaterial({ color: 0xffd700, transparent: true, opacity: 0.92 })
        );
        this.activeRing.position.set(x, -0.10, z);
        this.barsGroup.add(this.activeRing);
      }
    });

    // Connect pillar tips with glowing Bullion Gold topological ridge web
    if (meshPts.length >= 2) {
      const linePts = [...meshPts, meshPts[0]];
      const webGeom = new THREE.BufferGeometry().setFromPoints(linePts);
      this.barsGroup.add(
        new THREE.Line(
          webGeom,
          new THREE.LineBasicMaterial({ color: 0xd4af37, transparent: true, opacity: 0.36 })
        )
      );
    }

    if (!this.anchorNodes.length) {
      this.anchorNodes = [
        new THREE.Vector3(-1.4, 0.4, 0.3),
        new THREE.Vector3(-1.5, 0.1, 0.2),
      ];
    }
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
      this.targetRot.x = Math.max(-0.65, Math.min(0.85, this.targetRot.x + dy * 0.007));
    });
    dom.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        this.camera.position.z = Math.max(3.9, Math.min(8.8, this.camera.position.z + e.deltaY * 0.003));
      },
      { passive: false }
    );
    window.addEventListener("resize", () => this.resize());
  }

  resize() {
    if (!this.mount) return;
    const w = this.mount.clientWidth || 720;
    const h = this.mount.clientHeight || 420;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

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

    const cockpitEl = document.getElementById("view-cockpit");
    if (!cockpitEl || cockpitEl.classList.contains("hidden")) return;

    const tradeRows = document.querySelectorAll("#live-trades-list .trade-row");
    const canvasRect = this.renderer.domElement.getBoundingClientRect();
    if (!tradeRows.length || canvasRect.width < 20 || !this.anchorNodes.length) return;

    const maxLinks = Math.min(3, tradeRows.length, this.anchorNodes.length);
    this.rootGroup.updateMatrixWorld();

    for (let i = 0; i < maxLinks; i++) {
      const row = tradeRows[i];
      const rowRect = row.getBoundingClientRect();
      const containerRect = document.getElementById("live-trades-list")?.getBoundingClientRect();
      if (containerRect && (rowRect.top < containerRect.top - 4 || rowRect.bottom > containerRect.bottom + 4)) {
        continue;
      }
      const startX = rowRect.right - 2;
      const startY = rowRect.top + rowRect.height / 2;

      const worldPt = this.anchorNodes[i].clone().applyMatrix4(this.rootGroup.matrixWorld);
      const proj = worldPt.project(this.camera);
      const endX = canvasRect.left + ((proj.x + 1) / 2) * canvasRect.width;
      const endY = canvasRect.top + ((-proj.y + 1) / 2) * canvasRect.height;

      const tone = row.dataset.tone || "green";
      const strokeCol =
        tone === "amber" ? "rgba(255, 215, 0, 0.72)" :
        tone === "red"   ? "rgba(244, 63, 94, 0.6)" :
        tone === "cyan"  ? "rgba(212, 175, 55, 0.7)" :
                           "rgba(16, 185, 129, 0.68)";

      const cp1X = startX + (endX - startX) * 0.42;
      const cp1Y = startY + Math.sin(elapsed * 1.4 + i) * 12;
      const cp2X = startX + (endX - startX) * 0.72;
      const cp2Y = endY + Math.cos(elapsed * 1.1 + i) * 14;

      ctx.save();
      ctx.beginPath();
      ctx.moveTo(startX, startY);
      ctx.bezierCurveTo(cp1X, cp1Y, cp2X, cp2Y, endX, endY);
      ctx.strokeStyle = strokeCol;
      ctx.lineWidth = 1.25;
      ctx.shadowBlur = 7;
      ctx.shadowColor = strokeCol;
      ctx.stroke();

      const t = (elapsed * 0.5 + i * 0.25) % 1.0;
      const mt = 1 - t;
      const px = mt * mt * mt * startX + 3 * mt * mt * t * cp1X + 3 * mt * t * t * cp2X + t * t * t * endX;
      const py = mt * mt * mt * startY + 3 * mt * mt * t * cp1Y + 3 * mt * t * t * cp2Y + t * t * t * endY;

      ctx.beginPath();
      ctx.arc(px, py, 2.2, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.fill();
      ctx.restore();
    }
  }

  _animate() {
    requestAnimationFrame(() => this._animate());
    const elapsed = this.clock.getElapsedTime();

    if (!this.isDragging) {
      this.targetRot.y += 0.0022;
    }
    this.rootGroup.rotation.y += (this.targetRot.y - this.rootGroup.rotation.y) * 0.08;
    this.rootGroup.rotation.x += (this.targetRot.x - this.rootGroup.rotation.x) * 0.08;
    this.reticleGroup.rotation.y = elapsed * 0.04;
    if (this.activeRing) {
      this.activeRing.rotation.y = elapsed * 1.2;
    }

    const mountRect = this.mount?.getBoundingClientRect();
    if (mountRect && mountRect.width > 10 && mountRect.height > 10) {
      this.renderer.render(this.scene, this.camera);
    }
    this._drawBezierLinks(elapsed);
  }
}
