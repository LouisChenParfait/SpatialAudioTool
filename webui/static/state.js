// 单一状态源 + 撤销栈 + 与 core/project.py 一致的插值
export const S = {
  title: "Spatial Audio Project",
  duration: 0,
  sampleRate: 48000,
  videoName: "",
  sources: [],
  selectedId: null,
  selectedKey: null,
  playhead: 0,
  playing: false,
  view: "3d",
  headYaw: 0,
  headPitch: 0,
  monitorMode: "source",
  mutedAll: false,
  foaUrl: "",
  foaReady: false,
  dirty: false,
  aiResults: null,
};

const listeners = new Set();
const undoStack = [];
const redoStack = [];
let lastCommit = 0;

export function subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); }
export function notify(reason = "") { listeners.forEach(fn => fn(S, reason)); }
const HIST_KEYS = ["title", "duration", "sources", "selectedId"];
function snapshot() { return JSON.stringify(Object.fromEntries(HIST_KEYS.map(k => [k, S[k]]))); }
function restore(json) { const d = JSON.parse(json); HIST_KEYS.forEach(k => { S[k] = d[k]; }); }

export function pushHistory() {
  const now = Date.now();
  if (now - lastCommit < 250) return;   // 滑块连续拖动合并为一步
  lastCommit = now;
  undoStack.push(snapshot());
  if (undoStack.length > 80) undoStack.shift();
  redoStack.length = 0;
}
export function undo() {
  if (!undoStack.length) return false;
  redoStack.push(snapshot()); restore(undoStack.pop()); S.dirty = true; notify("undo"); return true;
}
export function redo() {
  if (!redoStack.length) return false;
  undoStack.push(snapshot()); restore(redoStack.pop()); S.dirty = true; notify("redo"); return true;
}
export function mutate(fn, reason = "") { pushHistory(); fn(); S.dirty = true; notify(reason); }

export function selectedSource() {
  return S.sources.find(s => s.id === S.selectedId) || null;
}

export function addSource(desc) {
  const src = {
    id: desc.id, name: desc.name, audioPath: desc.audioPath, audioUrl: desc.audioUrl,
    kind: "point", gain: 1.0, az: 0, el: 0, spread: 60,
    start: 0, end: desc.duration || 0,
    keyframes: [], peaks: desc.peaks || [], duration: desc.duration || 0,
    muted: false, solo: false, ai: false,
  };
  mutate(() => { S.sources.push(src); S.selectedId = src.id; }, "source-add");
  return src;
}

export function removeSource(id) {
  mutate(() => {
    const i = S.sources.findIndex(s => s.id === id);
    if (i >= 0) S.sources.splice(i, 1);
    if (S.selectedId === id) S.selectedId = S.sources.length ? S.sources[0].id : null;
  }, "source-remove");
}

// 与 core/project.py::sample_source 保持一致
function wrapDelta(a, b) { let d = (b - a) % 360; if (d > 180) d -= 360; return d; }
export function sampleSource(src, t) {
  const keys = [...src.keyframes].sort((a, b) => a.t - b.t);
  if (!keys.length) return { az: src.az, el: src.el, gain: src.gain };
  if (t <= keys[0].t) return { az: keys[0].az, el: keys[0].el, gain: keys[0].gain * src.gain };
  if (t >= keys[keys.length - 1].t) {
    const k = keys[keys.length - 1];
    return { az: k.az, el: k.el, gain: k.gain * src.gain };
  }
  for (let i = 0; i < keys.length - 1; i++) {
    const a = keys[i], b = keys[i + 1];
    if (a.t <= t && t <= b.t) {
      const u = (t - a.t) / (b.t - a.t);
      return {
        az: a.az + wrapDelta(a.az, b.az) * u,
        el: a.el + (b.el - a.el) * u,
        gain: (a.gain + (b.gain - a.gain) * u) * src.gain,
      };
    }
  }
  return { az: keys[keys.length - 1].az, el: keys[keys.length - 1].el, gain: keys[keys.length - 1].gain * src.gain };
}

// AmbiX 约定：X=前, Y=左, Z=上。three.js 约定：X=左, Y=上, Z=前。
export function ambiDir(az, el) {
  const a = az * Math.PI / 180, e = el * Math.PI / 180, ce = Math.cos(e);
  return { x: ce * Math.cos(a), y: ce * Math.sin(a), z: Math.sin(e) };
}
// 屏幕约定：+az(左) 显示在屏幕左侧，因此 X 取负；Y 向上，Z 向前
export function threeDir(az, el) {
  const d = ambiDir(az, el);
  return { x: -d.y, y: d.z, z: d.x };
}

export function toProject() {
  return {
    schema_version: 2, title: S.title, video_path: "", duration: S.duration, sample_rate: S.sampleRate,
    sources: S.sources.map(s => ({
      name: s.name, audio_path: s.audioPath, kind: s.kind === "bed" ? "bed" : "point",
      gain: s.gain, az: s.az, el: s.el, spread: s.spread,
      start: s.start, end: s.end,
      keyframes: s.keyframes.map(k => ({ t: k.t, az: k.az, el: k.el, gain: k.gain })),
      peaks: s.peaks, duration: s.duration, audioUrl: s.audioUrl, id: s.id,
    })),
  };
}

export function fromProject(d) {
  mutate(() => {
    if (d.schema_version && d.schema_version > 2) throw new Error("工程版本高于当前程序，请升级");
    S.title = d.title || "Spatial Audio Project";
    S.duration = Number(d.duration || 0);
    S.sources = (d.sources || []).map((s, i) => ({
      id: s.id || `p${i}_${Math.random().toString(36).slice(2, 7)}`,
      name: s.name || `声源 ${i + 1}`, audioPath: s.audio_path || "",
      audioUrl: s.audioUrl || (s.audio_path ? `/api/audio/${s.audio_path.split(/[\\/]/).pop().split("_")[0]}` : ""),
      kind: s.kind === "bed" ? "bed" : "point",
      gain: Number(s.gain ?? 1), az: Number(s.az ?? 0), el: Number(s.el ?? 0),
      spread: Number(s.spread ?? 60), start: Number(s.start ?? 0), end: Number(s.end ?? 0),
      keyframes: (s.keyframes || []).map(k => ({ t: +k.t, az: +k.az, el: +k.el, gain: +(k.gain ?? 1) })),
      peaks: s.peaks || [], duration: Number(s.duration || 0),
      muted: false, solo: false, ai: false,
    }));
    S.selectedId = S.sources.length ? S.sources[0].id : null;
    S.playhead = 0;
  }, "project-load");
}

export async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.headers = { "Content-Type": "application/json" };
    init.body = JSON.stringify(opts.json);
    delete init.json;
  }
  const r = await fetch(path, init);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).error || msg; } catch (e) { /* noop */ }
    throw new Error(msg);
  }
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r;
}
