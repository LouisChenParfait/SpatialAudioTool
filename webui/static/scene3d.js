import * as THREE from "three";
import { OrbitControls } from "three/addons/OrbitControls.js";
import { GLTFLoader } from "three/addons/GLTFLoader.js";
import { S, sampleSource, threeDir } from "./state.js?v=4";

const R = 1.0;
let renderer, scene, camera, controls, pickSphere, markerGroup, trajLine, headGroup;
let host, eqHost, eqMarkers, frameImg;
let cb = {};
let dragging = null;
let headDragging = null;
const markers = new Map();
const ray = new THREE.Raycaster();
const ndc = new THREE.Vector2();

const COL = { point: 0x4FC3D9, bed: 0xF2A65A, sel: 0xF36C00, dim: 0x697386 };

function labelSprite(text) {
  const c = document.createElement("canvas");
  c.width = 320; c.height = 64;
  const g = c.getContext("2d");
  g.fillStyle = "rgba(8,10,15,0.82)";
  g.beginPath(); g.roundRect(2, 6, 316, 50, 10); g.fill();
  g.font = "600 26px 'Microsoft YaHei', sans-serif";
  g.fillStyle = "#FFE0C8";
  g.textBaseline = "middle";
  g.fillText(text.slice(0, 18), 14, 32);
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, depthTest: false, transparent: true }));
  sp.scale.set(0.62, 0.124, 1);
  sp.position.set(0.36, 0.10, 0);
  sp.userData.text = text;
  return sp;
}

function makeGrid() {
  const group = new THREE.Group();
  const mat = new THREE.LineBasicMaterial({ color: 0x6E7C94, transparent: true, opacity: 0.34 });
  const strong = new THREE.LineBasicMaterial({ color: 0xF36C00, transparent: true, opacity: 0.55 });
  for (const el of [-60, -30, 0, 30, 60]) {
    const pts = [];
    for (let a = 0; a <= 360; a += 3) {
      const p = threeDir(a, el);
      pts.push(new THREE.Vector3(p.x * R, p.y * R, p.z * R));
    }
    const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts),
      el === 0 ? strong : mat);
    group.add(line);
  }
  for (let az = 0; az < 180; az += 30) {
    const pts = [];
    for (let e = -90; e <= 90; e += 3) {
      const p = threeDir(az, e);
      pts.push(new THREE.Vector3(p.x * R, p.y * R, p.z * R));
    }
    group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat));
  }
  scene.add(group);
  return group;
}

function makeAxes() {
  const defs = [
    ["前 0°", 0, 0], ["后 180°", 180, 0], ["左 90°", 90, 0],
    ["右 -90°", -90, 0], ["上 +90°", 0, 90], ["下 -90°", 0, -90],
  ];
  for (const [text, az, el] of defs) {
    const sp = labelSprite(text);
    const p = threeDir(az, el);
    sp.position.set(p.x * 1.16, p.y * 1.16, p.z * 1.16);
    sp.scale.set(0.42, 0.09, 1);
    sp.material.opacity = 0.85;
    scene.add(sp);
  }
}

function setPointer(e) {
  const r = renderer.domElement.getBoundingClientRect();
  ndc.x = ((e.clientX - r.left) / r.width) * 2 - 1;
  ndc.y = -((e.clientY - r.top) / r.height) * 2 + 1;
  ray.setFromCamera(ndc, camera);
}

function spherePoint() {
  const hits = ray.intersectObject(pickSphere, false);
  if (!hits.length) return null;
  const p = hits[0].point.clone().normalize();
  // three: X=左, Y=上, Z=前  →  AmbiX: X=前, Y=左, Z=上
  const az = Math.atan2(-p.x, p.z) * 180 / Math.PI;
  const el = Math.asin(THREE.MathUtils.clamp(p.y, -1, 1)) * 180 / Math.PI;
  return { az: Math.round(az * 10) / 10, el: Math.round(el * 10) / 10 };
}

function onDown(e) {
  setPointer(e);
  const hits = ray.intersectObjects(markerGroup.children, true);
  let obj = hits.length ? hits[0].object : null;
  while (obj && !obj.userData.sourceId) obj = obj.parent;
  if (obj) {
    dragging = obj.userData.sourceId;
    controls.enabled = false;
    cb.onSelect?.(dragging);
    renderer.domElement.setPointerCapture(e.pointerId);
    return;
  }
  if (e.shiftKey) {
    headDragging = { x: e.clientX, y: e.clientY };
    controls.enabled = false;
    renderer.domElement.setPointerCapture(e.pointerId);
  }
}

function onMove(e) {
  if (dragging) {
    setPointer(e);
    const p = spherePoint();
    if (p) cb.onMove?.(dragging, p.az, p.el);
    return;
  }
  if (headDragging) {
    const dx = e.clientX - headDragging.x, dy = e.clientY - headDragging.y;
    headDragging = { x: e.clientX, y: e.clientY };
    cb.onHeadDrag?.(-dx * 0.45, dy * 0.45);
  }
}

function onUp(e) {
  if (dragging || headDragging) {
    try { renderer.domElement.releasePointerCapture(e.pointerId); } catch (err) { /* noop */ }
  }
  dragging = null; headDragging = null; controls.enabled = true;
}

function onDouble(e) {
  setPointer(e);
  const p = spherePoint();
  if (p) cb.onPlace?.(p.az, p.el);
}

export function initScene(opts) {
  cb = opts.callbacks || {};
  host = document.getElementById("threeHost");
  eqHost = document.getElementById("equirectHost");
  eqMarkers = document.getElementById("eqMarkers");
  frameImg = document.getElementById("frameImg");

  scene = new THREE.Scene();
  scene.background = new THREE.Color(0x0B0D12);
  camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100);
  camera.position.set(0.15, 0.25, 2.9);
  renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  host.appendChild(renderer.domElement);

  controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.minDistance = 1.6;
  controls.maxDistance = 5;
  controls.enablePan = false;

  scene.add(new THREE.AmbientLight(0x6E7C94, 0.85));
  const key = new THREE.DirectionalLight(0xFFC7A6, 1.15);
  key.position.set(2, 3, 3); scene.add(key);

  makeGrid();
  makeAxes();

  pickSphere = new THREE.Mesh(new THREE.SphereGeometry(R, 32, 24),
    new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.025, side: THREE.DoubleSide,
      depthWrite: false, color: 0x223044 }));
  scene.add(pickSphere);

  markerGroup = new THREE.Group();
  scene.add(markerGroup);

  const loader = new GLTFLoader();
  loader.load("/static/assets/stage.glb", (g) => {
    const obj = g.scene;
    // Blender 5.2 的 glTF 导出器未带出材质色，这里按名称补上品牌配色
    obj.traverse(o => {
      if (!o.isMesh || !o.material) return;
      const n = o.material.name || "";
      if (n.includes("Ember")) {
        o.material.color.set(0xF0600A);
        if (o.material.emissive) { o.material.emissive.set(0xB43A00); o.material.emissiveIntensity = 0.45; }
      } else if (n.includes("Deep")) {
        o.material.color.set(0x93300E);
        if (o.material.emissive) { o.material.emissive.set(0x5C1B04); o.material.emissiveIntensity = 0.3; }
      } else if (n.includes("Avatar")) {
        o.material.color.set(0xC4A992);
        o.material.metalness = 0.12;
        o.material.roughness = 0.62;
      } else {
        o.material.color.set(0x252B36);
      }
      o.material.roughness = 0.55;
    });
    obj.scale.setScalar(1.0);
    headGroup = new THREE.Group();
    const headNames = ["ListenerAvatar", "HeadingRing"];
    for (const child of [...obj.children]) {
      if (headNames.some(n => child.name.includes(n))) headGroup.add(child);
    }
    scene.add(obj);
    if (headGroup.children.length) scene.add(headGroup); else headGroup = null;
  }, undefined, (err) => console.warn("GLB 加载失败，使用程序化听者", err));

  renderer.domElement.addEventListener("pointerdown", onDown);
  renderer.domElement.addEventListener("pointermove", onMove);
  renderer.domElement.addEventListener("pointerup", onUp);
  renderer.domElement.addEventListener("dblclick", onDouble);

  new ResizeObserver(resize).observe(host);
  resize();
  return { controls, camera };
}

function resize() {
  if (!renderer || !host.clientWidth) return;
  const w = host.clientWidth, h = host.clientHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}

export function syncScene() {
  const ids = new Set(S.sources.map(s => s.id));
  for (const [id, m] of markers) {
    if (!ids.has(id)) { markerGroup.remove(m); markers.delete(id); }
  }
  for (const src of S.sources) {
    let m = markers.get(src.id);
    if (!m) {
      const color = src.kind === "bed" ? COL.bed : COL.point;
      const g = new THREE.Mesh(new THREE.SphereGeometry(0.042, 20, 14),
        new THREE.MeshBasicMaterial({ color }));
      const halo = new THREE.Mesh(new THREE.SphereGeometry(0.075, 20, 14),
        new THREE.MeshBasicMaterial({ color, transparent: true, opacity: 0.18,
          side: THREE.BackSide, depthWrite: false }));
      g.add(halo);
      g.userData.sourceId = src.id;
      g.userData.halo = halo;
      const label = labelSprite(src.name);
      g.userData.label = label;
      g.add(label);
      markerGroup.add(g);
      m = g; markers.set(src.id, m);
    }
    const pos = sampleSource(src, S.playhead);
    const p = threeDir(pos.az, pos.el);
    m.position.set(p.x * (R + 0.01), p.y * (R + 0.01), p.z * (R + 0.01));
    const isSel = src.id === S.selectedId;
    const col = isSel ? COL.sel : (src.kind === "bed" ? COL.bed : COL.point);
    m.material.color.setHex(src.muted ? COL.dim : col);
    m.userData.halo.material.color.setHex(col);
    m.userData.halo.material.opacity = src.muted ? 0.06 : 0.18;
    if (m.userData.label.userData.text !== src.name) {
      const fresh = labelSprite(src.name);
      m.userData.label.material.map.dispose();
      m.userData.label.material.map = fresh.material.map;
      m.userData.label.material.needsUpdate = true;
      m.userData.label.userData.text = src.name;
    }
    if (src.kind === "bed") {
      const rr = Math.max(0.1, src.spread / 360 * Math.PI * 2 * 0.16);
      m.scale.setScalar(Math.max(1, rr / 0.1));
    } else m.scale.setScalar(1);
  }
  updateTraj();
  syncEquirect();
}

function updateTraj() {
  if (trajLine) { scene.remove(trajLine); trajLine.geometry.dispose(); trajLine = null; }
  const src = S.sources.find(s => s.id === S.selectedId);
  if (!src || src.keyframes.length < 2) return;
  const pts = [...src.keyframes].sort((a, b) => a.t - b.t).map(k => {
    const p = threeDir(k.az, k.el);
    return new THREE.Vector3(p.x * (R + 0.025), p.y * (R + 0.025), p.z * (R + 0.025));
  });
  const curve = new THREE.CatmullRomCurve3(pts);
  const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(curve.getPoints(80)),
    new THREE.LineDashedMaterial({ color: 0xF2C14E, dashSize: 0.05, gapSize: 0.035,
      transparent: true, opacity: 0.85 }));
  line.computeLineDistances();
  trajLine = line; scene.add(line);
}

export function setView(view) {
  S.view = view;
  host.hidden = view !== "3d";
  eqHost.hidden = view !== "equirect";
  if (view === "3d") resize();
  syncEquirect();
}

function syncEquirect() {
  if (!eqMarkers || S.view !== "equirect") return;
  eqMarkers.innerHTML = "";
  for (const src of S.sources) {
    const p = sampleSource(src, S.playhead);
    const x = (((p.az + 180) % 360 + 360) % 360) / 360 * 100;
    const y = (90 - p.el) / 180 * 100;
    const d = document.createElement("div");
    d.className = "eq-marker" + (src.id === S.selectedId ? " sel" : "") + (src.kind === "bed" ? " bed" : "");
    d.style.left = x + "%"; d.style.top = y + "%";
    d.dataset.id = src.id;
    d.title = src.name;
    let drag = false;
    d.addEventListener("pointerdown", (e) => {
      drag = true; d.setPointerCapture(e.pointerId); cb.onSelect?.(src.id); e.stopPropagation();
    });
    d.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const r = eqMarkers.getBoundingClientRect();
      const az = (e.clientX - r.left) / r.width * 360 - 180;
      const el = 90 - (e.clientY - r.top) / r.height * 180;
      cb.onMove?.(src.id, Math.round(az), Math.round(el));
    });
    d.addEventListener("pointerup", () => { drag = false; });
    eqMarkers.appendChild(d);
  }
}

export function setHead(yaw, pitch) {
  if (headGroup) {
    headGroup.rotation.y = yaw * Math.PI / 180;
    headGroup.rotation.x = -pitch * Math.PI / 180 * 0.5;
  }
}

export function setFrame(url) {
  if (!frameImg) return;
  frameImg.src = url + `&v=${Date.now()}`;
}
export function setFrameStyle(show, brightness) {
  if (!frameImg) return;
  frameImg.style.display = show ? "block" : "none";
  frameImg.style.filter = `brightness(${brightness / 100})`;
}
export function render() { if (renderer && S.view === "3d") { controls.update(); renderer.render(scene, camera); } }
export function zoom(delta) {
  const d = camera.position.length();
  camera.position.multiplyScalar(THREE.MathUtils.clamp(1 + delta, 0.7, 1.4));
  camera.position.setLength(THREE.MathUtils.clamp(d * (1 + delta), 1.6, 5));
}
export function resetCamera() { camera.position.set(0.15, 0.25, 2.9); controls.target.set(0, 0, 0); }
