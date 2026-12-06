/**
 * web/neural_shell.js
 * DHANVIX BY CMS — Three.js WebGL 3D Watchlist Telemetry Topology:
 * Plots Relative Volume x % Change x ATR across the NSE Cash Watchlist
 * in Metallic Gold (#E38B18), Champagne (#FCE38E), Dark Bronze (#301807),
 * and Semantic Green/Red (#16A36A / #E05252), with full WebGL lifecycle disposal.
 */

import * as THREE from "/vendor/three.module.min.js";

export function detectWebGLSupport() {
  try {
    const c = document.createElement("canvas");
    return Boolean(window.WebGLRenderingContext && (c.getContext("webgl2") || c.getContext("webgl") || c.getContext("experimental-webgl")));
  } catch (_) {
    return false;
  }
}

function createGlowSpriteTexture() {
  const size = 64;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const ctx = c.getContext("2d");
  const grad = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  grad.addColorStop(0.0, "rgba(252, 227, 142, 0.95)");
  grad.addColorStop(0.3, "rgba(227, 139, 24, 0.65)");
  grad.addColorStop(0.65, "rgba(165, 91, 17, 0.22)");
  grad.addColorStop(1.0, "rgba(5, 4, 6, 0.0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

function makeLabelSprite(text, colorHex = "#EFEDE6") {
  const c = document.createElement("canvas");
  c.width = 168;
  c.height = 42;
  const ctx = c.getContext("2d");
  ctx.font = "bold 15px 'JetBrains Mono', Consolas, monospace";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillStyle = "rgba(17, 9, 6, 0.88)";
  ctx.fillRect(8, 6, 152, 30);
  ctx.strokeStyle = "rgba(227, 139, 24, 0.45)";
  ctx.strokeRect(8, 6, 152, 30);
  ctx.fillStyle = colorHex;
  ctx.fillText(text, 84, 21);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  const mat = new THREE.SpriteMaterial({ map: tex, transparent: true, depthWrite: false });
  const sp = new THREE.Sprite(mat);
  sp.scale.set(0.68, 0.18, 1);
  return sp;
}

export class NeuralShell3D {
  constructor(mountEl) {
    this.mount = mountEl;
    this.disposed = false;
    this._rafId = null;

    this.scene = new THREE.Scene();
    const w = mountEl?.clientWidth || 720;
    const h = mountEl?.clientHeight || 420;

    this.camera = new THREE.PerspectiveCamera(42, w / h, 0.1, 100);
    this.camera.position.set(0, 1.45, 6.1);
    this.camera.lookAt(0, 0.0, 0);

    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: true,
      powerPreference: "low-power",
    });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h);
    this.renderer.setClearColor(0x000000, 0);
    if (mountEl) {
      mountEl.innerHTML = "";
      mountEl.appendChild(this.renderer.domElement);
    }

    this.rootGroup = new THREE.Group();
    this.scene.add(this.rootGroup);
    this.barsGroup = new THREE.Group();
    this.rootGroup.add(this.barsGroup);

    this.spriteTex = createGlowSpriteTexture();
    this.activeRing = null;
    this.lastTopologyKey = "";
    this.isDragging = false;
    this.prevPtr = { x: 0, y: 0 };
    this.targetRot = { x: 0.24, y: -0.32 };
    this.reducedMotion = Boolean(window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches);

    this._buildRadarReticle();
    this._buildAmbientShell();
    this.updateTopology([]);
    this._bindEvents();

    this.clock = new THREE.Clock();
    this._animate();
  }

  resetView() {
    this.targetRot = { x: 0.24, y: -0.32 };
    this.camera.position.set(0, 1.45, 6.1);
    this.camera.lookAt(0, 0, 0);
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
        color: idx === 1 ? 0xE38B18 : 0xA55B11,
        transparent: true,
        opacity: idx === 1 ? 0.42 : 0.24,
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
    this.reticleGroup.add(
      new THREE.LineSegments(
        new THREE.BufferGeometry().setFromPoints(tickPts),
        new THREE.LineBasicMaterial({ color: 0xFCE38E, transparent: true, opacity: 0.35 })
      )
    );
    this.rootGroup.add(this.reticleGroup);
  }

  _buildAmbientShell() {
    const ico = new THREE.IcosahedronGeometry(2.35, 1);
    const wire = new THREE.WireframeGeometry(ico);
    ico.dispose();
    const mat = new THREE.LineBasicMaterial({
      color: 0xA55B11,
      transparent: true,
      opacity: 0.14,
      depthWrite: false,
    });
    this.shellWire = new THREE.LineSegments(wire, mat);
    this.rootGroup.add(this.shellWire);
  }

  updateTopology(items) {
    if (this.disposed) return;
    const list = items && items.length
      ? items.slice(0, 18)
      : [{ symbol: "CACHE", pct_change: 0, rel_volume: 1.0, atr_pct: 1.0, is_active: true, placeholder: true }];

    const sigKey = list.map((x) => `${x.symbol}:${x.pct_change}:${x.rel_volume}:${x.atr_pct}:${x.is_active ? 1 : 0}`).join("|");
    if (sigKey === this.lastTopologyKey) return;
    this.lastTopologyKey = sigKey;

    while (this.barsGroup.children.length > 0) {
      const ch = this.barsGroup.children.pop();
      if (ch.geometry) ch.geometry.dispose();
      if (ch.material) {
        if (ch.material.map && ch.material.map !== this.spriteTex) ch.material.map.dispose();
        ch.material.dispose();
      }
    }
    this.activeRing = null;

    const count = list.length;
    const meshPts = [];

    list.forEach((item, idx) => {
      const angle = (idx / Math.max(1, count)) * Math.PI * 2;
      const pct = Number(item.pct_change || 0);
      const relVol = Math.max(0.2, Math.min(4.0, Number(item.rel_volume || 1.0)));
      const atrPct = Math.max(0.3, Math.min(4.0, Number(item.atr_pct || 1.2)));
      const orbitR = 1.15 + Math.min(1.15, atrPct * 0.35);
      const x = Math.cos(angle) * orbitR;
      const z = Math.sin(angle) * orbitR;
      const metricMag = Math.max(0.28, Math.min(1.75, relVol * atrPct * 0.42 + Math.abs(pct) * 0.14));
      const isUp = pct >= 0.15;
      const isDown = pct <= -0.15;
      const colorHex = item.placeholder ? 0xA69B8D : isUp ? 0x16A36A : isDown ? 0xE05252 : 0xE38B18;
      const dirSign = isDown ? -1 : 1;

      const barW = item.is_active ? 0.13 : 0.085;
      const bar = new THREE.Mesh(
        new THREE.BoxGeometry(barW, metricMag, barW),
        new THREE.MeshBasicMaterial({ color: colorHex, transparent: true, opacity: item.is_active ? 0.92 : 0.76 })
      );
      bar.position.set(x, dirSign * (metricMag * 0.5) - 0.12, z);
      this.barsGroup.add(bar);

      const tipY = dirSign * metricMag - 0.12;
      const tipSprite = new THREE.Sprite(
        new THREE.SpriteMaterial({ map: this.spriteTex, color: colorHex, transparent: true, opacity: 0.85, depthWrite: false })
      );
      tipSprite.position.set(x, tipY, z);
      tipSprite.scale.setScalar(item.is_active ? 0.28 : 0.18);
      this.barsGroup.add(tipSprite);
      meshPts.push(new THREE.Vector3(x, tipY, z));

      if (!item.placeholder && (item.is_active || idx < 6)) {
        const lblCol = isUp ? "#16A36A" : isDown ? "#E05252" : "#FCE38E";
        const sp = makeLabelSprite(`${item.symbol} ${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`, lblCol);
        sp.position.set(x, tipY + dirSign * 0.22, z);
        this.barsGroup.add(sp);
      }

      if (item.is_active && !item.placeholder) {
        const ringPts = [];
        for (let s = 0; s <= 40; s++) {
          const a = (s / 40) * Math.PI * 2;
          ringPts.push(new THREE.Vector3(Math.cos(a) * 0.24, 0, Math.sin(a) * 0.24));
        }
        this.activeRing = new THREE.Line(
          new THREE.BufferGeometry().setFromPoints(ringPts),
          new THREE.LineBasicMaterial({ color: 0xFCE38E, transparent: true, opacity: 0.9 })
        );
        this.activeRing.position.set(x, -0.1, z);
        this.barsGroup.add(this.activeRing);
      }
    });

    if (meshPts.length >= 2) {
      this.barsGroup.add(
        new THREE.Line(
          new THREE.BufferGeometry().setFromPoints([...meshPts, meshPts[0]]),
          new THREE.LineBasicMaterial({ color: 0xE38B18, transparent: true, opacity: 0.36 })
        )
      );
    }
  }

  _bindEvents() {
    const dom = this.renderer.domElement;
    this._onDown = (e) => {
      this.isDragging = true;
      this.prevPtr = { x: e.clientX, y: e.clientY };
    };
    this._onUp = () => { this.isDragging = false; };
    this._onMove = (e) => {
      if (!this.isDragging) return;
      const dx = e.clientX - this.prevPtr.x;
      const dy = e.clientY - this.prevPtr.y;
      this.prevPtr = { x: e.clientX, y: e.clientY };
      this.targetRot.y += dx * 0.008;
      this.targetRot.x = Math.max(-0.65, Math.min(0.85, this.targetRot.x + dy * 0.007));
    };
    this._onWheel = (e) => {
      e.preventDefault();
      this.camera.position.z = Math.max(3.9, Math.min(8.8, this.camera.position.z + e.deltaY * 0.003));
    };
    this._onResize = () => this.resize();

    dom.addEventListener("pointerdown", this._onDown);
    window.addEventListener("pointerup", this._onUp);
    window.addEventListener("pointermove", this._onMove);
    dom.addEventListener("wheel", this._onWheel, { passive: false });
    window.addEventListener("resize", this._onResize);
  }

  resize() {
    if (this.disposed || !this.mount) return;
    const w = this.mount.clientWidth || 720;
    const h = this.mount.clientHeight || 420;
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
  }

  _animate() {
    if (this.disposed) return;
    this._rafId = requestAnimationFrame(() => this._animate());
    const elapsed = this.clock.getElapsedTime();

    if (!this.isDragging && !this.reducedMotion) {
      this.targetRot.y += 0.002;
    }
    this.rootGroup.rotation.y += (this.targetRot.y - this.rootGroup.rotation.y) * 0.08;
    this.rootGroup.rotation.x += (this.targetRot.x - this.rootGroup.rotation.x) * 0.08;
    this.reticleGroup.rotation.y = this.reducedMotion ? 0 : elapsed * 0.035;
    if (this.activeRing && !this.reducedMotion) {
      this.activeRing.rotation.y = elapsed * 1.1;
    }

    const r = this.mount?.getBoundingClientRect();
    if (r && r.width > 10 && r.height > 10) {
      this.renderer.render(this.scene, this.camera);
    }
  }

  dispose() {
    this.disposed = true;
    if (this._rafId !== null) {
      cancelAnimationFrame(this._rafId);
      this._rafId = null;
    }
    const dom = this.renderer?.domElement;
    if (dom) {
      dom.removeEventListener("pointerdown", this._onDown);
      dom.removeEventListener("wheel", this._onWheel);
    }
    window.removeEventListener("pointerup", this._onUp);
    window.removeEventListener("pointermove", this._onMove);
    window.removeEventListener("resize", this._onResize);

    this.scene?.traverse((obj) => {
      if (obj.geometry) obj.geometry.dispose();
      if (obj.material) {
        const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
        mats.forEach((m) => {
          if (m.map) m.map.dispose();
          m.dispose();
        });
      }
    });
    if (this.spriteTex) this.spriteTex.dispose();
    try {
      this.renderer?.dispose();
      this.renderer?.forceContextLoss?.();
    } catch (_) {}
    if (this.mount) this.mount.innerHTML = "";
  }
}
