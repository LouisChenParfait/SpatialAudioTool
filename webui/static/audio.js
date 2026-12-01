// Web Audio HRTF 双耳预听：声源模式 + FOA 成品验收模式
import { S, sampleSource, ambiDir } from "./state.js?v=4";

const D2R = Math.PI / 180;
let ctx = null, master = null;
const buffers = new Map();
const voices = [];
let foaBuffer = null;
let gyroActive = false;

function ac() {
  if (!ctx) {
    ctx = new (window.AudioContext || window.webkitAudioContext)();
    master = ctx.createGain();
    master.gain.value = 0.9;
    master.connect(ctx.destination);
  }
  if (ctx.state === "suspended") ctx.resume();
  return ctx;
}

export function setMasterMuted(muted) { if (master) master.gain.value = muted ? 0 : 0.9; }

export function listenerYawPitch(yaw, pitch) {
  const c = ac();
  const L = c.listener;
  const y = yaw * D2R, p = pitch * D2R;
  const fx = Math.sin(y) * Math.cos(p), fy = Math.sin(p), fz = Math.cos(y) * Math.cos(p);
  const ux = -Math.sin(y) * Math.sin(p), uy = Math.cos(p), uz = -Math.cos(y) * Math.sin(p);
  const t = c.currentTime;
  if (L.forwardX) {
    L.forwardX.setValueAtTime(fx, t); L.forwardY.setValueAtTime(fy, t); L.forwardZ.setValueAtTime(fz, t);
    L.upX.setValueAtTime(ux, t); L.upY.setValueAtTime(uy, t); L.upZ.setValueAtTime(uz, t);
  } else {
    L.setOrientation(fx, fy, fz, ux, uy, uz);
  }
}

function makePanner() {
  const p = ac().createPanner();
  p.panningModel = "HRTF";
  p.distanceModel = "inverse";
  p.refDistance = 1;
  p.maxDistance = 50;
  p.rolloffFactor = 0;   // 距离不衰减，音量完全由工程增益控制
  return p;
}

export async function loadBuffers(onProgress) {
  const c = ac();
  let done = 0;
  for (const src of S.sources) {
    if (!src.audioUrl || buffers.has(src.audioUrl)) continue;
    try {
      const r = await fetch(src.audioUrl);
      const arr = await r.arrayBuffer();
      buffers.set(src.audioUrl, await c.decodeAudioData(arr));
    } catch (e) {
      console.warn("音频解码失败", src.name, e);
    }
    done++;
    onProgress?.(done, S.sources.length);
  }
}

export function stopAll() {
  while (voices.length) {
    const v = voices.pop();
    try { v.node.stop(); } catch (e) { /* noop */ }
    try { v.node.disconnect(); } catch (e) { /* noop */ }
  }
}

function unwrapKeys(src, t) {
  const keys = [...src.keyframes].sort((a, b) => a.t - b.t);
  const base = sampleSource(src, t);
  let ref = base.az;
  return keys.filter(k => k.t >= t - 0.001).map(k => {
    let d = (k.az - ref + 540) % 360 - 180;
    const az = ref + d;
    ref = k.az;
    return { ...k, az };
  });
}

function playSources(t) {
  const c = ac();
  const anySolo = S.sources.some(s => s.solo);
  const now = c.currentTime;
  for (const src of S.sources) {
    if (src.muted || (anySolo && !src.solo)) continue;
    const buf = buffers.get(src.audioUrl);
    if (!buf) continue;
    const local = t - src.start;
    if (local < 0) continue;
    const when = now;
    const off = Math.min(local, Math.max(0, buf.duration - 0.001));
    if (off >= buf.duration - 0.005) continue;

    const node = c.createBufferSource();
    node.buffer = buf;
    const gain = c.createGain();
    const panner = makePanner();
    node.connect(gain); gain.connect(panner); panner.connect(master);

    const cur = sampleSource(src, t);
    gain.gain.setValueAtTime(cur.gain, now);
    const dir = ambiDir(cur.az, cur.el);
    const pos = { x: dir.y, y: dir.z, z: dir.x };  // three/WebAudio: X=左,Y=上,Z=前
    panner.positionX.setValueAtTime(pos.x, now);
    panner.positionY.setValueAtTime(pos.y, now);
    panner.positionZ.setValueAtTime(pos.z, now);
    // 关键帧自动化
    const keys = unwrapKeys(src, t);
    for (const k of keys) {
      const at = now + Math.max(0, k.t - t);
      const d = ambiDir(k.az, k.el);
      gain.gain.linearRampToValueAtTime(k.gain * src.gain, at);
      panner.positionX.linearRampToValueAtTime(d.y, at);
      panner.positionY.linearRampToValueAtTime(d.z, at);
      panner.positionZ.linearRampToValueAtTime(d.x, at);
    }
    node.start(when, off);
    voices.push({ node, gain, panner });
  }
}

export async function ensureFoa(url) {
  const c = ac();
  const r = await fetch(url);
  foaBuffer = await c.decodeAudioData(await r.arrayBuffer());
  return foaBuffer;
}

function playFoa(t) {
  if (!foaBuffer || foaBuffer.numberOfChannels < 4) return false;
  const c = ac();
  const corners = [[1, 1, 1], [-1, 1, 1], [1, -1, 1], [-1, -1, 1]];
  for (let i = 0; i < 4; i++) {
    const mono = c.createBuffer(1, foaBuffer.length, foaBuffer.sampleRate);
    mono.copyToChannel(foaBuffer.getChannelData(i), 0);
    const node = c.createBufferSource(); node.buffer = mono;
    const gain = c.createGain(); gain.gain.value = 0.55;
    const p = makePanner();
    const [sx, sy, sz] = corners[i];
    const k = 1 / Math.sqrt(3);
    p.positionX.value = sy * k;  // 左
    p.positionY.value = sz * k;  // 上
    p.positionZ.value = sx * k;  // 前
    node.connect(gain); gain.connect(p); p.connect(master);
    node.start(0, Math.min(t, mono.duration - 0.001));
    voices.push({ node, gain, panner: p });
  }
  return true;
}

export async function play(t) {
  stopAll();
  listenerYawPitch(S.headYaw, S.headPitch);
  if (S.monitorMode === "foa") {
    if (!foaBuffer) await ensureFoa(S.foaUrl);
    if (playFoa(t)) return;
  }
  await loadBuffers();
  playSources(t);
}

export function enableGyro(onChange) {
  const c = ac();
  if (gyroActive) { gyroActive = false; window.removeEventListener("deviceorientation", gyroHandler); return false; }
  const attach = () => {
    gyroActive = true;
    window.addEventListener("deviceorientation", gyroHandler);
  };
  function gyroHandler(e) {
    if (e.alpha == null) return;
    const yaw = ((e.alpha + 180) % 360) - 180;
    const pitch = Math.max(-80, Math.min(80, (e.beta || 0) - 90));
    onChange(Math.round(yaw), Math.round(pitch));
  }
  const D = window.DeviceOrientationEvent;
  if (D && typeof D.requestPermission === "function") {
    D.requestPermission().then(r => { if (r === "granted") attach(); }).catch(() => {});
  } else if (D) attach();
  else return false;
  return true;
}
