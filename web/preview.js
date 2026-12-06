/**
 * web/preview.js
 * 360° MUSCULAR HOLOGRAPHIC CHARGING BULL STUDIO // QUANT NEURAL MATRIX
 *
 * - Vertex-sculpted muscular Bull anatomy (brahma shoulder hump, deep barrel chest,
 *   armored neck, wide curved skull-anchored 24K gold horns — zero fake nose tusks)
 * - Wall Street Charging Bull sculpt synced with dynamic Emerald-Gold / Crimson-Violet hologram
 * - Crisp freshly-parsed Bear SkinnedMesh (fixed frustum culling & bone-synced sparks)
 * - Continuous 360° rotation + drag-to-orbit
 * - Bone-locked, S-curve Color-Matched Trajectory Energy Conduits (smooth gradients into Bull core)
 */

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OBJLoader } from "three/addons/loaders/OBJLoader.js";
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";

const gltfLoader = new GLTFLoader();
gltfLoader.setMeshoptDecoder(MeshoptDecoder);
const objLoader = new OBJLoader();

async function fetchBuffer(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`Failed to fetch ${url}: ${res.status}`);
  return res.arrayBuffer();
}

function parseGLBBuffer(buf) {
  return new Promise((resolve, reject) => {
    gltfLoader.parse(buf.slice(0), "", resolve, reject);
  });
}

function loadOBJ(url) {
  return new Promise((resolve, reject) => {
    objLoader.load(url, resolve, undefined, reject);
  });
}

function smoothstep(edge0, edge1, x) {
  const t = Math.max(0, Math.min(1, (x - edge0) / (edge1 - edge0)));
  return t * t * (3 - 2 * t);
}

function createGlowSpriteTexture() {
  const size = 64;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const ctx = c.getContext("2d");
  const grad = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  grad.addColorStop(0.0, "rgba(255, 255, 255, 1.0)");
  grad.addColorStop(0.25, "rgba(165, 243, 252, 0.85)");
  grad.addColorStop(0.55, "rgba(56, 189, 248, 0.25)");
  grad.addColorStop(1.0, "rgba(0, 0, 0, 0.0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(c);
  tex.needsUpdate = true;
  return tex;
}

const GLOW_TEX = createGlowSpriteTexture();
const _tmpVec = new THREE.Vector3();

/**
 * Normalizes a scene using world bounds (safe for SkinnedMesh + Skeletons).
 */
function normalizeModel(obj, targetSize = 1.65, centerY = 0) {
  obj.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(obj);
  const size = new THREE.Vector3();
  box.getSize(size);
  const maxDim = Math.max(size.x, size.y, size.z, 0.001);
  const scale = targetSize / maxDim;
  obj.scale.multiplyScalar(scale);

  obj.updateMatrixWorld(true);
  const scaledBox = new THREE.Box3().setFromObject(obj);
  const scaledCenter = new THREE.Vector3();
  scaledBox.getCenter(scaledCenter);

  obj.position.x -= scaledCenter.x;
  obj.position.z -= scaledCenter.z;
  obj.position.y += centerY - scaledCenter.y;

  const wrapper = new THREE.Group();
  wrapper.add(obj);
  return wrapper;
}

/**
 * Directly sculpts bull.glb vertex buffers into a heavy, muscular Fighting Bull:
 * - Raised muscular Brahman/Wall Street shoulder crest
 * - Deep wide barrel chest / brisket
 * - Thick armored fighting-bull neck
 * - Extended wide, forward-sweeping razor-sharp skull horns (from Primitive 6!)
 */
function sculptMuscularBullVertices(gltfScene) {
  gltfScene.traverse((c) => {
    if (!c.isMesh || !c.geometry) return;
    const matName = c.material ? (c.material.name || "") : "";
    const pos = c.geometry.attributes.position;
    if (!pos) return;

    if (matName.includes("Horns")) {
      // Primitive 6: Horns sit at X:[-0.0114..0.0114], Y:[-0.0450..-0.0381], Z:[0.0407..0.0447]
      for (let i = 0; i < pos.count; i++) {
        let x = pos.getX(i);
        let y = pos.getY(i);
        let z = pos.getZ(i);

        const tipT = smoothstep(0.0042, 0.0114, Math.abs(x));
        // Widen span aggressively, sweep forward and sharply up into razor charging tips
        x *= 1.0 + 0.68 * tipT;
        y -= 0.0078 * Math.pow(tipT, 1.15);
        z += 0.0052 * Math.pow(tipT, 1.35);

        // Taper near very tip for menacing horn point
        const pinch = smoothstep(0.65, 1.0, tipT);
        y += ( -0.049 - y ) * 0.18 * pinch;
        z += ( 0.0495 - z ) * 0.22 * pinch;

        pos.setXYZ(i, x, y, z);
      }
      pos.needsUpdate = true;
      c.geometry.computeVertexNormals();
      c.geometry.computeBoundingBox();
      c.geometry.computeBoundingSphere();
    } else if (matName.includes("Main") || matName.includes("Muzzle")) {
      // Heavy bull body sculpting: X=[-0.0126..0.0126], Y=[-0.050..0.0295], Z=[0..0.0453]
      for (let i = 0; i < pos.count; i++) {
        let x = pos.getX(i);
        let y = pos.getY(i);
        let z = pos.getZ(i);

        // 1. Contoured muscular Shoulder Hump / Fighting Crest (rounded profile, no blocky flat ridge)
        const humpY = Math.max(0, 1 - Math.pow((y - (-0.021)) / 0.016, 2));
        const humpZ = smoothstep(0.026, 0.044, z);
        const crestArch = Math.max(0.25, 1.0 - Math.abs(x) / 0.014);
        const humpW = humpY * humpY * humpZ;
        z += 0.0046 * humpW * crestArch;
        x *= 1.0 + 0.34 * humpW;

        // 2. Deep Barrel Chest & Brisket Muscle (Y: -0.038 .. -0.006, Z: 0.012 .. 0.029)
        const chestY = Math.max(0, 1 - Math.pow((y - (-0.023)) / 0.016, 2));
        const chestZ = smoothstep(0.030, 0.016, z) * smoothstep(0.008, 0.015, z);
        const chestW = chestY * chestZ;
        z -= 0.0040 * chestW;
        x *= 1.0 + 0.30 * chestW;

        // 3. Thick Armored Neck Muscle (Y: -0.042 .. -0.027)
        const neckW = Math.max(0, 1 - Math.pow((y - (-0.034)) / 0.009, 2)) * smoothstep(0.022, 0.040, z);
        x *= 1.0 + 0.30 * neckW;
        z += 0.0042 * neckW;

        // 4. Muscular Forequarters & Haunches width boost
        const limbW = smoothstep(0.006, 0.028, z);
        x *= 1.0 + 0.16 * limbW;

        pos.setXYZ(i, x, y, z);
      }
      pos.needsUpdate = true;
      c.geometry.computeVertexNormals();
      c.geometry.computeBoundingBox();
      c.geometry.computeBoundingSphere();
    }
  });
}

/**
 * Subtle compact skeletal tuning (no giraffe neck stretching!)
 */
function tuneMuscularBullBones(gltfScene) {
  const torso = gltfScene.getObjectByName("Torso");
  if (torso) torso.scale.set(1.16, 0.98, 1.18);

  const torso2 = gltfScene.getObjectByName("Torso2");
  if (torso2) torso2.scale.set(1.18, 0.95, 1.20);

  const neck1 = gltfScene.getObjectByName("Neck1");
  if (neck1) neck1.scale.set(1.12, 0.90, 1.15);

  const head = gltfScene.getObjectByName("Head");
  if (head) head.scale.set(0.84, 0.95, 0.84);

  const legFL = gltfScene.getObjectByName("FrontUpperLeg.L");
  if (legFL) legFL.scale.set(1.18, 1.0, 1.18);

  const legFR = gltfScene.getObjectByName("FrontUpperLeg.R");
  if (legFR) legFR.scale.set(1.18, 1.0, 1.18);
}

/**
 * Builds a Holographic Skinned Rig with crisp wireframe, semi-opaque core,
 * optional separate Gold Horn material, and bone-synced stardust sparks.
 */
function createHoloBullRig(gltf, targetSize = 1.8, centerY = 0) {
  sculptMuscularBullVertices(gltf.scene);
  tuneMuscularBullBones(gltf.scene);

  const wrapper = normalizeModel(gltf.scene, targetSize, centerY);

  // Matte translucent inner core (prevents flat white specular glare on rotated facets)
  const coreMat = new THREE.MeshBasicMaterial({
    color: 0x031813,
    transparent: true,
    opacity: 0.78,
    depthWrite: true,
  });

  const wireMat = new THREE.MeshBasicMaterial({
    color: 0x16a36a,
    wireframe: true,
    transparent: true,
    opacity: 0.85,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });

  const hornCoreMat = new THREE.MeshBasicMaterial({
    color: 0x6b4506,
    transparent: true,
    opacity: 0.88,
    depthWrite: true,
  });

  const hornWireMat = new THREE.MeshBasicMaterial({
    color: 0xffd152,
    wireframe: true,
    transparent: true,
    opacity: 0.92,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });

  const ptsMat = new THREE.PointsMaterial({
    size: 0.022,
    map: GLOW_TEX,
    color: 0x6ee7b7,
    transparent: true,
    opacity: 0.68,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });

  const existingMeshes = [];
  wrapper.traverse((c) => {
    if (c.isMesh) existingMeshes.push(c);
  });

  const particleUpdaters = [];

  for (const m of existingMeshes) {
    const isHorns = m.material && m.material.name && m.material.name.includes("Horns");
    m.material = isHorns ? hornCoreMat : coreMat;
    m.frustumCulled = false;

    const wMat = isHorns ? hornWireMat : wireMat;
    let wireMesh;
    if (m.isSkinnedMesh && m.skeleton) {
      wireMesh = new THREE.SkinnedMesh(m.geometry, wMat);
      wireMesh.bind(m.skeleton, m.bindMatrix);
      wireMesh.frustumCulled = false;
    } else {
      wireMesh = new THREE.Mesh(m.geometry, wMat);
    }
    wireMesh.position.copy(m.position);
    wireMesh.rotation.copy(m.rotation);
    wireMesh.scale.copy(m.scale);
    if (m.parent) m.parent.add(wireMesh);

    // Synced surface micro-sparks (sampled cleanly)
    const posAttr = m.geometry.attributes.position;
    if (posAttr && posAttr.count > 20) {
      const stride = Math.max(1, Math.floor(posAttr.count / 160));
      const indices = [];
      for (let i = 0; i < posAttr.count; i += stride) indices.push(i);
      const pArr = new Float32Array(indices.length * 3);
      const pGeom = new THREE.BufferGeometry();
      const pBuf = new THREE.BufferAttribute(pArr, 3);
      pGeom.setAttribute("position", pBuf);
      const pts = new THREE.Points(pGeom, ptsMat);
      pts.frustumCulled = false;
      m.add(pts);
      particleUpdaters.push({ mesh: m, posAttr, indices, pBuf });
    }
  }

  // Bone-locked target nodes for color-matched conduits
  const headBone = gltf.scene.getObjectByName("Head");
  const chestBone = gltf.scene.getObjectByName("Torso2");

  const hornTarget = new THREE.Object3D();
  hornTarget.position.set(0, 0.002, 0.004);
  if (headBone) headBone.add(hornTarget);
  else wrapper.add(hornTarget);

  const chestTarget = new THREE.Object3D();
  chestTarget.position.set(0, 0.002, 0.002);
  if (chestBone) chestBone.add(chestTarget);
  else wrapper.add(chestTarget);

  const mixer = new THREE.AnimationMixer(gltf.scene);
  const actions = {};
  for (const clip of gltf.animations) actions[clip.name] = mixer.clipAction(clip);

  const gallopAction = actions["AnimalArmature|Gallop"];
  if (gallopAction) gallopAction.timeScale = 1.38;

  const sadAction = actions["AnimalArmature|Idle_Headlow"] || actions["AnimalArmature|Idle_2"];
  if (sadAction) sadAction.timeScale = 0.65;

  let currentAction = gallopAction;
  if (currentAction) currentAction.play();

  return {
    wrapper,
    hornTarget,
    chestTarget,
    wireMat,
    coreMat,
    hornWireMat,
    ptsMat,
    mixer,
    setMarketMode(mode) {
      if (mode === "BULL") {
        this.wireMat.color.setHex(0x16a36a);
        this.ptsMat.color.setHex(0x6ee7b7);
        this.coreMat.color.setHex(0x041d17);
        this.hornWireMat.color.setHex(0xffd152);
        if (sadAction && sadAction.isRunning()) sadAction.fadeOut(0.35);
        if (gallopAction) {
          gallopAction.reset().fadeIn(0.35).play();
          currentAction = gallopAction;
        }
      } else {
        this.wireMat.color.setHex(0xe05252);
        this.ptsMat.color.setHex(0xfda4af);
        this.coreMat.color.setHex(0x28050e);
        this.hornWireMat.color.setHex(0xff9f1c);
        if (gallopAction && gallopAction.isRunning()) gallopAction.fadeOut(0.35);
        if (sadAction) {
          sadAction.reset().fadeIn(0.35).play();
          currentAction = sadAction;
        }
      }
    },
    update(dt) {
      mixer.update(dt);
      for (const u of particleUpdaters) {
        if (u.mesh.isSkinnedMesh && u.mesh.skeleton) {
          for (let k = 0; k < u.indices.length; k++) {
            const vi = u.indices[k];
            _tmpVec.fromBufferAttribute(u.posAttr, vi);
            u.mesh.applyBoneTransform(vi, _tmpVec);
            u.pBuf.setXYZ(k, _tmpVec.x, _tmpVec.y, _tmpVec.z);
          }
          u.pBuf.needsUpdate = true;
        }
      }
    },
  };
}

/**
 * Builds the Holographic Bear directly from a freshly parsed gltf.scene
 * so the complex double-scaled metarig skinning renders at full proper volumetric scale.
 */
function createHoloBearRig(gltf, targetSize = 1.48, centerY = 0) {
  const wrapper = normalizeModel(gltf.scene, targetSize, centerY);

  const coreMat = new THREE.MeshBasicMaterial({
    color: 0x20050e,
    transparent: true,
    opacity: 0.78,
    depthWrite: true,
  });

  const wireMat = new THREE.MeshBasicMaterial({
    color: 0xe05252,
    wireframe: true,
    transparent: true,
    opacity: 0.84,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });

  const ptsMat = new THREE.PointsMaterial({
    size: 0.022,
    map: GLOW_TEX,
    color: 0xf472b6,
    transparent: true,
    opacity: 0.65,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });

  const existingMeshes = [];
  wrapper.traverse((c) => {
    if (c.isMesh) existingMeshes.push(c);
  });

  const particleUpdaters = [];

  for (const m of existingMeshes) {
    m.material = coreMat;
    m.frustumCulled = false;

    let wireMesh;
    if (m.isSkinnedMesh && m.skeleton) {
      wireMesh = new THREE.SkinnedMesh(m.geometry, wireMat);
      wireMesh.bind(m.skeleton, m.bindMatrix);
      wireMesh.frustumCulled = false;
    } else {
      wireMesh = new THREE.Mesh(m.geometry, wireMat);
    }
    wireMesh.position.copy(m.position);
    wireMesh.rotation.copy(m.rotation);
    wireMesh.scale.copy(m.scale);
    if (m.parent) m.parent.add(wireMesh);

    const posAttr = m.geometry.attributes.position;
    if (posAttr && posAttr.count > 20) {
      const stride = Math.max(1, Math.floor(posAttr.count / 140));
      const indices = [];
      for (let i = 0; i < posAttr.count; i += stride) indices.push(i);
      const pArr = new Float32Array(indices.length * 3);
      const pGeom = new THREE.BufferGeometry();
      const pBuf = new THREE.BufferAttribute(pArr, 3);
      pGeom.setAttribute("position", pBuf);
      const pts = new THREE.Points(pGeom, ptsMat);
      pts.frustumCulled = false;
      m.add(pts);
      particleUpdaters.push({ mesh: m, posAttr, indices, pBuf });
    }
  }

  const headBone = gltf.scene.getObjectByName("face_011") || gltf.scene.getObjectByName("spine.011_010");
  const chestBone = gltf.scene.getObjectByName("spine.006_05");

  const headTarget = new THREE.Object3D();
  if (headBone) headBone.add(headTarget);
  else wrapper.add(headTarget);

  const chestTarget = new THREE.Object3D();
  if (chestBone) chestBone.add(chestTarget);
  else wrapper.add(chestTarget);

  const mixer = new THREE.AnimationMixer(gltf.scene);
  const actions = {};
  for (const clip of gltf.animations) actions[clip.name] = mixer.clipAction(clip);

  const strideAction = actions["metarig|metarigAction"] || Object.values(actions)[0];
  if (strideAction) {
    strideAction.timeScale = 1.05;
    strideAction.play();
  }

  return {
    wrapper,
    headTarget,
    chestTarget,
    wireMat,
    coreMat,
    mixer,
    update(dt) {
      mixer.update(dt);
      for (const u of particleUpdaters) {
        if (u.mesh.isSkinnedMesh && u.mesh.skeleton) {
          for (let k = 0; k < u.indices.length; k++) {
            const vi = u.indices[k];
            _tmpVec.fromBufferAttribute(u.posAttr, vi);
            u.mesh.applyBoneTransform(vi, _tmpVec);
            u.pBuf.setXYZ(k, _tmpVec.x, _tmpVec.y, _tmpVec.z);
          }
          u.pBuf.needsUpdate = true;
        }
      }
    },
  };
}

/**
 * Wall Street Bronze Charging Bull Hologram Sculpt (harmonizes colors with regime!)
 */
function createHoloWallStreetBull(obj, targetSize = 1.95, centerY = 0) {
  const clonedObj = obj.clone(true);
  clonedObj.rotation.x = -Math.PI / 2;

  const coreMat = new THREE.MeshBasicMaterial({
    color: 0x052017,
    transparent: true,
    opacity: 0.80,
    depthWrite: true,
  });

  const wireMat = new THREE.MeshBasicMaterial({
    color: 0x16a36a,
    wireframe: true,
    transparent: true,
    opacity: 0.82,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });

  const existingMeshes = [];
  clonedObj.traverse((c) => {
    if (c.isMesh) existingMeshes.push(c);
  });

  for (const m of existingMeshes) {
    m.geometry.computeVertexNormals();
    m.material = coreMat;

    const wireMesh = new THREE.Mesh(m.geometry, wireMat);
    wireMesh.scale.setScalar(1.003);
    m.add(wireMesh);
  }

  const wrapper = normalizeModel(clonedObj, targetSize, centerY);

  // Target nodes attached to normalized wrapper (+X is head/horns, center is chest/hump)
  const hornTarget = new THREE.Object3D();
  hornTarget.position.set(0.68, 0.36, 0.0);
  wrapper.add(hornTarget);

  const chestTarget = new THREE.Object3D();
  chestTarget.position.set(0.28, 0.25, 0.0);
  wrapper.add(chestTarget);

  return {
    wrapper,
    hornTarget,
    chestTarget,
    wireMat,
    coreMat,
    setMarketMode(mode) {
      if (mode === "BULL") {
        // Warm 24K Gold + Emerald holographic sculpt
        wireMat.color.setHex(0xffd152);
        coreMat.color.setHex(0x06291e);
      } else {
        wireMat.color.setHex(0xe05252);
        coreMat.color.setHex(0x280612);
      }
    },
  };
}

/**
 * Silky 2,200-Node Neural Sphere (tighter chord threshold for sleek silky curves, zero spiky clutter)
 */
function buildNeuralSphere(radius = 1.9, spikeCount = 190) {
  const group = new THREE.Group();
  const N = 2200;
  const pts = [];
  const colors = [];

  const palette = [
    new THREE.Color(0xeefaff), // icy white
    new THREE.Color(0x38bdf8), // cyan blue
    new THREE.Color(0x60a5fa), // sky cobalt
    new THREE.Color(0x9d7ff7), // lavender violet
    new THREE.Color(0x16a36a), // emerald accent
    new THREE.Color(0xffd152), // warm gold accent
  ];

  const golden = Math.PI * (3 - Math.sqrt(5));
  const vortexAxis = new THREE.Vector3(0.38, 0.06, 0.92).normalize();

  for (let i = 0; i < N; i++) {
    const t = i / N;
    const y = 1 - t * 2;
    const rad = Math.sqrt(Math.max(0, 1 - y * y));
    const theta = golden * i;

    const dir = new THREE.Vector3(Math.cos(theta) * rad, y, Math.sin(theta) * rad);
    const dot = dir.dot(vortexAxis);
    const wave = 1.0 + 0.03 * Math.sin(theta * 4.0 + y * 3.0);

    const perp = dir.clone().addScaledVector(vortexAxis, -dot);
    const perpLen = perp.length();
    let p;

    if (dot > 0.45 && perpLen < 0.62) {
      const rimDir = perpLen > 0.001 ? perp.normalize() : new THREE.Vector3(1, 0, 0);
      const holeRadius = 0.44 + (1.0 - dot) * 1.15;
      const depth = 0.78 + (dot - 0.45) * 0.45;
      p = rimDir.multiplyScalar(holeRadius).addScaledVector(vortexAxis, depth);
    } else {
      const r = radius * wave * (0.96 + 0.06 * ((i * 53) % 10) / 10);
      p = dir.multiplyScalar(r);
    }

    pts.push(p);

    let col;
    if (dot > 0.48) col = palette[0].clone().lerp(palette[1], 0.42);
    else {
      const rPick = (i * 19) % 100;
      if (rPick < 36) col = palette[1];
      else if (rPick < 68) col = palette[2];
      else if (rPick < 86) col = palette[3];
      else if (rPick < 94) col = palette[0];
      else if (rPick < 97) col = palette[4];
      else col = palette[5];
    }
    colors.push(col);
  }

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

  const nodeGeom = new THREE.BufferGeometry();
  nodeGeom.setAttribute("position", new THREE.BufferAttribute(nodePos, 3));
  nodeGeom.setAttribute("color", new THREE.BufferAttribute(nodeCol, 3));

  const nodeMat = new THREE.PointsMaterial({
    size: 0.042,
    map: GLOW_TEX,
    vertexColors: true,
    transparent: true,
    opacity: 0.80,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });
  group.add(new THREE.Points(nodeGeom, nodeMat));

  // Silky fine connecting web (short neighbor radius = smooth shell, no harsh zig-zags)
  const linePos = [];
  const lineCol = [];
  const maxDistSq = 0.25 * 0.25;

  for (let i = 0; i < N; i += 1) {
    let links = 0;
    const pi = pts[i];
    for (let j = i + 1; j < Math.min(N, i + 120); j++) {
      const pj = pts[j];
      const dx = pi.x - pj.x;
      const dy = pi.y - pj.y;
      const dz = pi.z - pj.z;
      const d2 = dx * dx + dy * dy + dz * dz;
      if (d2 < maxDistSq) {
        linePos.push(pi.x, pi.y, pi.z, pj.x, pj.y, pj.z);
        lineCol.push(colors[i].r, colors[i].g, colors[i].b, colors[j].r, colors[j].g, colors[j].b);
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
    opacity: 0.14,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });
  group.add(new THREE.LineSegments(lineGeom, lineMat));

  // Delicate radial vector needles
  const spikePos = new Float32Array(spikeCount * 6);
  const spikeCol = new Float32Array(spikeCount * 6);
  const tipPos = new Float32Array(spikeCount * 3);

  for (let k = 0; k < spikeCount; k++) {
    const idx = Math.floor((k / spikeCount) * N);
    const base = pts[idx];
    const norm = base.clone().normalize();
    const len = 0.14 + ((k * 17) % 10) * 0.022;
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
    spikeCol[k * 6 + 4] = 0.95;
    spikeCol[k * 6 + 5] = 1.0;

    tipPos[k * 3] = tip.x;
    tipPos[k * 3 + 1] = tip.y;
    tipPos[k * 3 + 2] = tip.z;
  }

  const spikeGeom = new THREE.BufferGeometry();
  spikeGeom.setAttribute("position", new THREE.BufferAttribute(spikePos, 3));
  spikeGeom.setAttribute("color", new THREE.BufferAttribute(spikeCol, 3));
  const spikeMat = new THREE.LineBasicMaterial({
    vertexColors: true,
    transparent: true,
    opacity: 0.32,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });
  group.add(new THREE.LineSegments(spikeGeom, spikeMat));

  const tipGeom = new THREE.BufferGeometry();
  tipGeom.setAttribute("position", new THREE.BufferAttribute(tipPos, 3));
  const tipMat = new THREE.PointsMaterial({
    size: 0.032,
    map: GLOW_TEX,
    color: 0x38bdf8,
    transparent: true,
    opacity: 0.78,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
  });
  group.add(new THREE.Points(tipGeom, tipMat));

  return group;
}

function buildRadarReticle(radius = 2.48) {
  const group = new THREE.Group();

  const ringRadii = [radius * 0.92, radius, radius * 1.08];
  ringRadii.forEach((r, idx) => {
    const pts = [];
    for (let i = 0; i <= 96; i++) {
      const a = (i / 96) * Math.PI * 2;
      pts.push(new THREE.Vector3(Math.cos(a) * r, Math.sin(a) * r, 0));
    }
    const geom = new THREE.BufferGeometry().setFromPoints(pts);
    const mat = new THREE.LineBasicMaterial({
      color: idx === 1 ? 0xe38b18 : 0x302014,
      transparent: true,
      opacity: idx === 1 ? 0.34 : 0.18,
    });
    group.add(new THREE.Line(geom, mat));
  });

  const tickPts = [];
  for (let i = 0; i < 72; i++) {
    const a = (i / 72) * Math.PI * 2;
    const rIn = i % 6 === 0 ? radius * 0.96 : radius * 0.98;
    const rOut = radius * 1.02;
    tickPts.push(
      new THREE.Vector3(Math.cos(a) * rIn, Math.sin(a) * rIn, 0),
      new THREE.Vector3(Math.cos(a) * rOut, Math.sin(a) * rOut, 0)
    );
  }
  const tickGeom = new THREE.BufferGeometry().setFromPoints(tickPts);
  const tickMat = new THREE.LineBasicMaterial({
    color: 0x38bdf8,
    transparent: true,
    opacity: 0.38,
  });
  group.add(new THREE.LineSegments(tickGeom, tickMat));

  return group;
}

/**
 * 24K Gold Bullion Vault + Minted Rupee Seal
 */
function createGoldVaultCore(goldBarsGltf, coinPileGltf) {
  const group = new THREE.Group();

  if (goldBarsGltf) {
    const bars = goldBarsGltf.scene.clone(true);
    bars.traverse((c) => {
      if (c.isMesh) {
        c.material = new THREE.MeshStandardMaterial({
          color: 0xffd700,
          emissive: 0x553300,
          metalness: 0.92,
          roughness: 0.16,
        });
      }
    });
    const barsNorm = normalizeModel(bars, 0.85, 0);
    barsNorm.position.set(0, 0, -0.05);
    group.add(barsNorm);
  }

  if (coinPileGltf) {
    const coins = coinPileGltf.scene.clone(true);
    coins.traverse((c) => {
      if (c.isMesh) {
        c.material = new THREE.MeshStandardMaterial({
          color: 0xf5b838,
          emissive: 0x442800,
          metalness: 0.88,
          roughness: 0.22,
        });
      }
    });
    const coinsNorm = normalizeModel(coins, 0.75, 0);
    coinsNorm.position.set(0.18, 0, 0.32);
    group.add(coinsNorm);
  }

  const rupeeCanvas = document.createElement("canvas");
  rupeeCanvas.width = 256;
  rupeeCanvas.height = 256;
  const ctx = rupeeCanvas.getContext("2d");

  const g = ctx.createRadialGradient(128, 128, 20, 128, 128, 128);
  g.addColorStop(0, "#ffe866");
  g.addColorStop(0.7, "#f5b838");
  g.addColorStop(1, "#c48810");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 256, 256);

  ctx.fillStyle = "#1e1302";
  ctx.font = "600 160px 'JetBrains Mono', Consolas, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("₹", 128, 136);

  const rupeeTex = new THREE.CanvasTexture(rupeeCanvas);
  const coinGeom = new THREE.CylinderGeometry(0.35, 0.35, 0.05, 32);
  const coinMatSide = new THREE.MeshStandardMaterial({ color: 0xffb800, metalness: 0.9, roughness: 0.2 });
  const coinMatFace = new THREE.MeshStandardMaterial({
    map: rupeeTex,
    color: 0xffdf55,
    metalness: 0.88,
    roughness: 0.2,
  });
  const rupeeMesh = new THREE.Mesh(coinGeom, [coinMatSide, coinMatFace, coinMatFace]);
  rupeeMesh.rotation.x = Math.PI / 4;
  rupeeMesh.position.set(0, 0.72, 0);
  group.add(rupeeMesh);

  return { group, rupeeMesh };
}

// =========================================================================
// STUDIO SCENE BASE CLASS (360° ROTATION + COLOR-MATCHED S-CURVE CONDUITS)
// =========================================================================
class BaseStudioScene {
  constructor(mountId, overlayId, footId, baseFov = 42, baseCamPos = new THREE.Vector3(0, 0.85, 5.2)) {
    this.mount = document.getElementById(mountId);
    this.overlay = document.getElementById(overlayId);
    this.footEl = document.getElementById(footId);
    this.ctx = this.overlay ? this.overlay.getContext("2d") : null;
    this.baseFov = baseFov;
    this.baseCamPos = baseCamPos;

    const w = Math.max(200, this.mount.clientWidth || 460);
    const h = Math.max(200, this.mount.clientHeight || 420);

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x050406);

    this.camera = new THREE.PerspectiveCamera(this.baseFov, w / h, 0.1, 100);
    this.camera.position.copy(this.baseCamPos);

    this.renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.renderer.setSize(w, h, true);
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1.22;
    this.renderer.domElement.style.width = "100%";
    this.renderer.domElement.style.height = "100%";
    this.renderer.domElement.style.display = "block";
    this.mount.appendChild(this.renderer.domElement);

    const rt = new THREE.WebGLRenderTarget(w, h, { type: THREE.HalfFloatType, samples: 4 });
    this.composer = new EffectComposer(this.renderer, rt);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    this.bloomPass = new UnrealBloomPass(new THREE.Vector2(w, h), 0.34, 0.22, 0.50);
    this.composer.addPass(this.bloomPass);
    this.composer.addPass(new OutputPass());

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.enableDamping = true;
    this.controls.dampingFactor = 0.06;
    this.controls.minDistance = 2.4;
    this.controls.maxDistance = 12.0;
    this.controls.target.set(0, 0, 0);

    this.keyLight = new THREE.DirectionalLight(0xfffaed, 2.8);
    this.keyLight.position.set(4, 6, 4.5);
    this.scene.add(this.keyLight);

    this.fillLight = new THREE.DirectionalLight(0x38bdf8, 1.8);
    this.fillLight.position.set(-4, 3.5, 3);
    this.scene.add(this.fillLight);

    this.rimLight = new THREE.DirectionalLight(0x16a36a, 2.8);
    this.rimLight.position.set(0, 3, -4.5);
    this.scene.add(this.rimLight);

    this.ambientLight = new THREE.AmbientLight(0x0a1628, 1.8);
    this.scene.add(this.ambientLight);

    this.rootGroup = new THREE.Group();
    this.scene.add(this.rootGroup);

    this.reticle = buildRadarReticle(2.45);
    this.reticle.position.z = -0.35;
    this.scene.add(this.reticle);

    // Override per scene with live bone/sculpt Object3D targets!
    this.activeTargetA = null; // Horn / Head target
    this.activeTargetB = null; // Chest / Shoulder crest target
    this.bullAccentColor = "#16A36A";
    this.mode = "BULL";

    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(this.mount);
    this.resize();
  }

  resize() {
    const w = Math.max(120, this.mount.clientWidth || 460);
    const h = Math.max(120, this.mount.clientHeight || 420);
    const aspect = w / h;

    this.camera.fov = aspect < 1.0 ? Math.min(62, this.baseFov / Math.max(0.62, aspect)) : this.baseFov;
    this.camera.aspect = aspect;
    this.camera.updateProjectionMatrix();

    this.renderer.setSize(w, h, true);
    this.composer.setSize(w, h);
  }

  setMarketMode(mode) {
    this.mode = mode;
    if (mode === "BULL") {
      this.rimLight.color.setHex(0x16a36a);
      this.fillLight.color.setHex(0x38bdf8);
    } else {
      this.rimLight.color.setHex(0xe05252);
      this.fillLight.color.setHex(0xa855f7);
    }
  }

  /**
   * Draws upper trajectory chart + harmonious, color-matched S-curve conduits
   * flowing seamlessly from node joints on the trajectory curves right into
   * the live 3D rotating anatomical targets (Horn Apex & Muscular Shoulder/Chest).
   */
  _drawConduitsOverlay(elapsed) {
    if (!this.overlay || !this.ctx) return;
    const w = this.mount.clientWidth || 460;
    const h = this.mount.clientHeight || 420;

    if (this.overlay.width !== w || this.overlay.height !== h) {
      this.overlay.width = w;
      this.overlay.height = h;
    }
    const ctx = this.ctx;
    ctx.clearRect(0, 0, w, h);

    // 1) Top Trajectory Curve Chart (Harmonized with regime colors!)
    const chartY = h * 0.145;
    const startChartX = w * 0.04;
    const splitX = w * 0.50;
    const endChartX = w * 0.96;

    ctx.save();

    ctx.strokeStyle = "rgba(56, 189, 248, 0.08)";
    ctx.lineWidth = 1;
    for (let gy = chartY - 22; gy <= chartY + 22; gy += 11) {
      ctx.beginPath();
      ctx.moveTo(startChartX, gy);
      ctx.lineTo(endChartX, gy);
      ctx.stroke();
    }

    // Smooth white historical trace
    ctx.beginPath();
    ctx.moveTo(startChartX, chartY - 6);
    ctx.lineTo(w * 0.16, chartY - 12);
    ctx.lineTo(w * 0.27, chartY - 3);
    ctx.lineTo(w * 0.37, chartY - 15);
    ctx.lineTo(w * 0.44, chartY - 7);
    ctx.lineTo(splitX, chartY);
    ctx.strokeStyle = "rgba(226, 232, 240, 0.85)";
    ctx.lineWidth = 1.6;
    ctx.stroke();

    // Harmonized fan-out curves depending on active hologram color!
    const isBull = this.mode === "BULL";
    const c1 = isBull ? "#E38B18" : "#A55B11"; // Cyan / Violet
    const c2 = isBull ? this.bullAccentColor : "#E05252"; // Matches Bull Emerald or Gold / Bear Crimson
    const c3 = isBull ? "#ffd152" : "#ff9f1c"; // 24K Gold horns / Amber warning

    const branches = [
      { col: c1, yOff: -18, width: 1.3 },
      { col: c2, yOff: -6,  width: 1.5 },
      { col: c3, yOff: 8,   width: 1.5 },
      { col: "rgba(148, 163, 184, 0.45)", yOff: 18, width: 1.0 },
    ];

    function evalBranchY(b, u) {
      // Smooth cubic ease out
      const e = 1 - Math.pow(1 - u, 2.2);
      return chartY + b.yOff * e + Math.sin(elapsed * 1.4 + u * 4 + b.yOff) * 1.2;
    }

    branches.forEach((b) => {
      ctx.beginPath();
      ctx.moveTo(splitX, chartY);
      const cp1X = splitX + (endChartX - splitX) * 0.35;
      const cp2X = splitX + (endChartX - splitX) * 0.72;
      ctx.bezierCurveTo(cp1X, chartY + b.yOff * 0.45, cp2X, chartY + b.yOff, endChartX, chartY + b.yOff);
      ctx.strokeStyle = b.col;
      ctx.lineWidth = b.width;
      ctx.stroke();
    });

    ctx.fillStyle = "rgba(148, 163, 184, 0.65)";
    ctx.font = "500 8px 'JetBrains Mono', Consolas, monospace";
    ctx.fillText("3D ORDERBOOK TOPOLOGY · 360° ROTATION · NEURAL CONDUIT SYNC", w * 0.08, chartY + 33);

    // 2) Color-Matched S-Curve Energy Conduits into REAL Animated Bone Targets
    this.rootGroup.updateMatrixWorld(true);

    const conduitSpecs = [
      {
        targetObj: this.activeTargetA, // Horn / Head Crest
        branch: branches[2],           // Gold / Amber curve
        uLaunch: 0.42,
        startColor: c3,
        endColor: c3,
        curveBias: -1,
      },
      {
        targetObj: this.activeTargetB, // Muscular Shoulder / Chest Core
        branch: branches[1],           // Emerald / Crimson curve (color matches Bull/Bear body!)
        uLaunch: 0.64,
        startColor: c2,
        endColor: c2,
        curveBias: 1,
      },
      {
        targetObj: this.activeTargetB, // Harmonic secondary filament from Cyan/Violet telemetry
        branch: branches[0],
        uLaunch: 0.28,
        startColor: c1,
        endColor: c2,
        curveBias: -0.5,
      },
    ];

    conduitSpecs.forEach((cs, idx) => {
      if (!cs.targetObj) return;
      cs.targetObj.getWorldPosition(_tmpVec);
      const proj = _tmpVec.project(this.camera);
      if (proj.z > 1) return;

      const endX = ((proj.x + 1) / 2) * w;
      const endY = ((-proj.y + 1) / 2) * h;

      const startX = splitX + (endChartX - splitX) * cs.uLaunch;
      const startY = evalBranchY(cs.branch, cs.uLaunch);

      // Sleek launch junction dot directly ON the top trajectory line
      ctx.beginPath();
      ctx.arc(startX, startY, 2.5, 0, Math.PI * 2);
      ctx.fillStyle = cs.startColor;
      ctx.shadowColor = cs.startColor;
      ctx.shadowBlur = 8;
      ctx.fill();

      // Graceful sweeping S-curve tangent flow (never an awkward straight diagonal stick!)
      const dx = endX - startX;
      const dy = endY - startY;
      const cp1X = startX + 36;
      const cp1Y = startY + dy * 0.28 + cs.curveBias * 16;
      const cp2X = endX - dx * 0.22 + cs.curveBias * 28;
      const cp2Y = endY - Math.max(28, Math.abs(dy) * 0.25);

      const grad = ctx.createLinearGradient(startX, startY, endX, endY);
      grad.addColorStop(0.0, cs.startColor);
      grad.addColorStop(0.55, cs.endColor);
      grad.addColorStop(1.0, cs.endColor);

      // Soft ambient plasma ribbon
      ctx.beginPath();
      ctx.moveTo(startX, startY);
      ctx.bezierCurveTo(cp1X, cp1Y, cp2X, cp2Y, endX, endY);
      ctx.strokeStyle = grad;
      ctx.globalAlpha = 0.26;
      ctx.lineWidth = 4.2;
      ctx.shadowColor = cs.endColor;
      ctx.shadowBlur = 12;
      ctx.stroke();

      // Sharp glowing core filament
      ctx.globalAlpha = 0.92;
      ctx.lineWidth = 1.45;
      ctx.shadowBlur = 6;
      ctx.stroke();

      // Traveling energy pulses racing down the S-curve into the bull's muscles
      for (let p = 0; p < 2; p++) {
        const t = (elapsed * 0.52 + idx * 0.34 + p * 0.5) % 1.0;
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
        ctx.arc(px, py, 2.3, 0, Math.PI * 2);
        ctx.fillStyle = "#ffffff";
        ctx.shadowColor = cs.endColor;
        ctx.shadowBlur = 10;
        ctx.fill();
      }

      // Clean lock-on bio-energy ring right on the Bull's muscle / horn target
      ctx.globalAlpha = 0.85;
      ctx.beginPath();
      ctx.arc(endX, endY, 3.8 + Math.sin(elapsed * 5 + idx) * 1.1, 0, Math.PI * 2);
      ctx.strokeStyle = cs.endColor;
      ctx.lineWidth = 1.3;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(endX, endY, 1.8, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.fill();
    });

    ctx.restore();
  }

  render() {
    this.composer.render();
  }
}

// =========================================================================
// CONCEPT 01: 360° NEURAL VORTEX · MUSCULAR CHARGING BULL
// =========================================================================
class Concept1Scene extends BaseStudioScene {
  constructor(bullGltf, bearGltf) {
    super("mount-1", "overlay-1", "foot-1", 42, new THREE.Vector3(0, 0.55, 5.1));
    this.bullAccentColor = "#16A36A";

    this.neuralSphere = buildNeuralSphere(1.9, 190);
    this.rootGroup.add(this.neuralSphere);

    this.bullRig = createHoloBullRig(bullGltf, 1.85, -0.05);
    this.bullGroup = new THREE.Group();
    this.bullGroup.add(this.bullRig.wrapper);
    this.rootGroup.add(this.bullGroup);

    this.bearRig = createHoloBearRig(bearGltf, 1.55, -0.05);
    this.bearGroup = new THREE.Group();
    this.bearGroup.add(this.bearRig.wrapper);
    this.bearGroup.visible = false;
    this.rootGroup.add(this.bearGroup);

    this.setMarketMode("BULL");
  }

  setMarketMode(mode) {
    super.setMarketMode(mode);
    this.bullRig.setMarketMode(mode);

    if (mode === "BULL") {
      this.bullGroup.visible = true;
      this.bearGroup.visible = false;
      this.activeTargetA = this.bullRig.hornTarget;
      this.activeTargetB = this.bullRig.chestTarget;
      if (this.footEl) {
        this.footEl.className = "regime-readout";
        this.footEl.textContent = "360° ROTATING // GROWING: MUSCULAR CHARGING BULL (GALLOP)";
      }
    } else {
      this.bearGroup.visible = true;
      this.activeTargetA = this.bearRig.headTarget;
      this.activeTargetB = this.bearRig.chestTarget;
      if (this.footEl) {
        this.footEl.className = "regime-readout bear";
        this.footEl.textContent = "360° ROTATING // WEAK MARKET: GRIZZLY BEAR DOMINANT (SAD BULL)";
      }
    }
  }

  update(dt, elapsed) {
    this.bullRig.update(dt);
    this.bearRig.update(dt);
    this.controls.update();

    this.rootGroup.rotation.y += dt * 0.42;
    this.rootGroup.rotation.x = 0.11 + Math.sin(elapsed * 0.5) * 0.05;
    this.reticle.rotation.z = elapsed * 0.06;

    if (this.mode === "BULL") {
      this.bullGroup.position.set(0, -0.05, 0.1);
      this.bearGroup.visible = false;
    } else {
      this.bullGroup.position.set(0.68, -0.1, -0.45);
      this.bearGroup.visible = true;
      this.bearGroup.position.set(-0.22, -0.05, 0.25);
    }

    this.render();
    this._drawConduitsOverlay(elapsed);
  }
}

// =========================================================================
// CONCEPT 02: 360° WALL STREET MUSCULAR HOLOGRAM SCULPT
// =========================================================================
class Concept2Scene extends BaseStudioScene {
  constructor(bullObj, bearGltf) {
    super("mount-2", "overlay-2", "foot-2", 40, new THREE.Vector3(0, 0.55, 5.0));
    this.bullAccentColor = "#ffd152";

    this.neuralSphere = buildNeuralSphere(1.9, 160);
    this.rootGroup.add(this.neuralSphere);

    this.wallStreetBull = createHoloWallStreetBull(bullObj, 2.0, -0.05);
    this.sculptGroup = new THREE.Group();
    this.sculptGroup.add(this.wallStreetBull.wrapper);
    this.rootGroup.add(this.sculptGroup);

    this.bearRig = createHoloBearRig(bearGltf, 1.5, -0.05);
    this.bearGroup = new THREE.Group();
    this.bearGroup.add(this.bearRig.wrapper);
    this.bearGroup.visible = false;
    this.rootGroup.add(this.bearGroup);

    this.setMarketMode("BULL");
  }

  setMarketMode(mode) {
    super.setMarketMode(mode);
    this.wallStreetBull.setMarketMode(mode);

    if (mode === "BULL") {
      this.sculptGroup.visible = true;
      this.bearGroup.visible = false;
      this.activeTargetA = this.wallStreetBull.hornTarget;
      this.activeTargetB = this.wallStreetBull.chestTarget;
      if (this.footEl) {
        this.footEl.className = "regime-readout";
        this.footEl.textContent = "360° ROTATING // GROWING: WALL STREET POWER BULL";
      }
    } else {
      this.bearGroup.visible = true;
      this.activeTargetA = this.bearRig.headTarget;
      this.activeTargetB = this.bearRig.chestTarget;
      if (this.footEl) {
        this.footEl.className = "regime-readout bear";
        this.footEl.textContent = "360° ROTATING // WEAK MARKET: BEAR RESISTANCE (SAD BULL)";
      }
    }
  }

  update(dt, elapsed) {
    this.bearRig.update(dt);
    this.controls.update();

    this.rootGroup.rotation.y += dt * 0.42;
    this.rootGroup.rotation.x = 0.1 + Math.sin(elapsed * 0.45) * 0.05;
    this.reticle.rotation.z = -elapsed * 0.06;

    if (this.mode === "BULL") {
      // Dynamic muscular surge motion so Wall Street sculpt feels alive & charging!
      const surge = Math.sin(elapsed * 3.4);
      this.sculptGroup.position.set(0, -0.05 + Math.abs(surge) * 0.035, 0.12);
      this.sculptGroup.rotation.z = surge * 0.025;
      this.bearGroup.visible = false;
    } else {
      this.sculptGroup.position.set(0.65, -0.1, -0.35);
      this.sculptGroup.rotation.z = -0.05;
      this.bearGroup.visible = true;
      this.bearGroup.position.set(-0.32, -0.05, 0.25);
    }

    this.render();
    this._drawConduitsOverlay(elapsed);
  }
}

// =========================================================================
// CONCEPT 03: 360° 24K GOLD CHAKRA & MUSCULAR TITAN
// =========================================================================
class Concept3Scene extends BaseStudioScene {
  constructor(bullGltf, bearGltf, goldBarsGltf, coinPileGltf) {
    super("mount-3", "overlay-3", "foot-3", 42, new THREE.Vector3(0, 0.65, 5.2));
    this.bullAccentColor = "#16A36A";

    this.neuralSphere = buildNeuralSphere(1.9, 175);
    this.rootGroup.add(this.neuralSphere);

    const { group: vault, rupeeMesh } = createGoldVaultCore(goldBarsGltf, coinPileGltf);
    this.vault = vault;
    this.rupeeMesh = rupeeMesh;
    this.vault.position.y = -0.25;
    this.rootGroup.add(this.vault);

    this.bullRig = createHoloBullRig(bullGltf, 1.65, 0);
    this.bullGroup = new THREE.Group();
    this.bullGroup.add(this.bullRig.wrapper);
    this.rootGroup.add(this.bullGroup);

    this.bearRig = createHoloBearRig(bearGltf, 1.48, 0);
    this.bearGroup = new THREE.Group();
    this.bearGroup.add(this.bearRig.wrapper);
    this.bearGroup.visible = false;
    this.rootGroup.add(this.bearGroup);

    this.bullAngle = Math.PI * 0.5;
    this.setMarketMode("BULL");
  }

  setMarketMode(mode) {
    super.setMarketMode(mode);
    this.bullRig.setMarketMode(mode);

    if (mode === "BULL") {
      this.bullGroup.visible = true;
      this.bearGroup.visible = false;
      this.activeTargetA = this.bullRig.hornTarget;
      this.activeTargetB = this.bullRig.chestTarget;
      if (this.footEl) {
        this.footEl.className = "regime-readout";
        this.footEl.textContent = "360° ROTATING // GROWING: TITAN BULL ORBITING VAULT";
      }
    } else {
      this.bearGroup.visible = true;
      this.activeTargetA = this.bearRig.headTarget;
      this.activeTargetB = this.bearRig.chestTarget;
      if (this.footEl) {
        this.footEl.className = "regime-readout bear";
        this.footEl.textContent = "360° ROTATING // WEAK MARKET: BEAR SEIZES GOLD VAULT";
      }
    }
  }

  update(dt, elapsed) {
    this.bullRig.update(dt);
    this.bearRig.update(dt);
    this.controls.update();

    this.rootGroup.rotation.y += dt * 0.42;
    this.rootGroup.rotation.x = 0.12 + Math.sin(elapsed * 0.5) * 0.05;
    this.reticle.rotation.z = elapsed * 0.07;

    if (this.rupeeMesh) {
      this.rupeeMesh.rotation.y = elapsed * 1.4;
      this.rupeeMesh.position.y = 0.72 + Math.sin(elapsed * 2.5) * 0.04;
    }

    if (this.mode === "BULL") {
      this.bullAngle += dt * 0.95;
      const radius = 1.15;
      this.bullGroup.position.set(Math.cos(this.bullAngle) * radius, -0.05, Math.sin(this.bullAngle) * radius);
      this.bullGroup.rotation.y = -this.bullAngle + Math.PI / 2;
      this.bearGroup.visible = false;
    } else {
      this.bearGroup.visible = true;
      this.bearGroup.position.set(-0.1, -0.08, 0.35);
      this.bullGroup.position.set(1.05, -0.18, -0.4);
      this.bullGroup.rotation.y = -Math.PI * 0.3;
    }

    this.render();
    this._drawConduitsOverlay(elapsed);
  }
}

// =========================================================================
// STUDIO INITIALIZATION
// =========================================================================
async function initStudio() {
  // Fetch GLBs once into buffers (zero duplicate HTTP requests, clean independent skeleton instances)
  const [bullBuf, bearBuf, bullObj, goldBarsGltf, coinPileGltf] = await Promise.all([
    fetchBuffer("/assets/models/bull.glb"),
    fetchBuffer("/assets/models/bear.glb"),
    loadOBJ("/assets/models/wall_street_bull.obj").catch(() => null),
    fetchBuffer("/assets/models/gold_bars.glb").then(parseGLBBuffer).catch(() => null),
    fetchBuffer("/assets/models/coin_pile.glb").then(parseGLBBuffer).catch(() => null),
  ]);

  const [bull1, bear1, bull3, bear3, bear2] = await Promise.all([
    parseGLBBuffer(bullBuf),
    parseGLBBuffer(bearBuf),
    parseGLBBuffer(bullBuf),
    parseGLBBuffer(bearBuf),
    parseGLBBuffer(bearBuf),
  ]);

  const scenes = [
    new Concept1Scene(bull1, bear1),
    bullObj ? new Concept2Scene(bullObj, bear2) : new Concept1Scene(bull1, bear2),
    new Concept3Scene(bull3, bear3, goldBarsGltf, coinPileGltf),
  ];

  let currentMode = "BULL";
  let autoCycle = true;
  let cycleTimer = 0;
  const CYCLE_INTERVAL = 7.0;

  function setGlobalMode(mode) {
    currentMode = mode;
    cycleTimer = 0;
    scenes.forEach((s) => s.setMarketMode(mode));
    document.querySelectorAll(".r-btn[data-regime]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.regime === mode);
    });
  }

  document.querySelector(".r-btn.bull")?.addEventListener("click", () => setGlobalMode("BULL"));
  document.querySelector(".r-btn.bear")?.addEventListener("click", () => setGlobalMode("BEAR"));

  const btnAuto = document.getElementById("btn-auto");
  btnAuto?.addEventListener("click", () => {
    autoCycle = !autoCycle;
    btnAuto.classList.toggle("active", autoCycle);
    btnAuto.textContent = autoCycle ? "🔁 AUTO CYCLE: ON" : "🔁 AUTO CYCLE: OFF";
  });

  const gridEl = document.getElementById("studio-grid");
  document.querySelectorAll(".expand-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cardId = btn.dataset.card;
      const cardEl = document.getElementById(cardId);
      if (!cardEl) return;

      const isExpanded = cardEl.classList.contains("expanded");
      if (isExpanded) {
        cardEl.classList.remove("expanded");
        gridEl.classList.remove("solo");
        btn.textContent = "⛶ EXPAND";
      } else {
        document.querySelectorAll(".model-card").forEach((c) => c.classList.remove("expanded"));
        cardEl.classList.add("expanded");
        gridEl.classList.add("solo");
        document.querySelectorAll(".expand-btn").forEach((b) => (b.textContent = "⛶ EXPAND"));
        btn.textContent = "⛶ GRID";
      }
      setTimeout(() => scenes.forEach((s) => s.resize()), 30);
      setTimeout(() => scenes.forEach((s) => s.resize()), 160);
    });
  });

  const clock = new THREE.Clock();

  function animate() {
    requestAnimationFrame(animate);
    const dt = Math.min(0.1, clock.getDelta());
    const elapsed = clock.getElapsedTime();

    if (autoCycle) {
      cycleTimer += dt;
      if (cycleTimer >= CYCLE_INTERVAL) {
        cycleTimer = 0;
        setGlobalMode(currentMode === "BULL" ? "BEAR" : "BULL");
      }
    }

    scenes.forEach((s) => s.update(dt, elapsed));
  }

  animate();
}

initStudio().catch((err) => {
  console.error("Studio init failed:", err);
});
