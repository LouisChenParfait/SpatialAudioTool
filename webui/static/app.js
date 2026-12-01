import { S, subscribe, notify, mutate, undo, redo, selectedSource, sampleSource,
         addSource, removeSource, fromProject, toProject, api } from "./state.js?v=4";
import { initScene, syncScene, setView, setFrame, setFrameStyle, setHead, render as renderScene,
         zoom, resetCamera } from "./scene3d.js?v=4";
import * as Audio from "./audio.js?v=4";
import { initUI, renderAll, renderTransport, toast, confirm, showResult, setProgress,
         setStatus, setStep, switchTab } from "./ui.js?v=4";

let health = { ffmpeg: "", ffprobe: "", model: false };
let bgShow = true, bgBrightness = 32;
let lastFrameKey = -1;
let lastTick = performance.now();
let polling = null;

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

function currentKeys(src) { return [...src.keyframes].sort((a, b) => a.t - b.t); }
function keyObject(src, i) { return currentKeys(src)[i] || null; }

function editAtPlayhead(az, el) {
  const src = selectedSource();
  if (!src) return;
  mutate(() => {
    if (S.selectedKey != null && keyObject(src, S.selectedKey)) {
      const k = keyObject(src, S.selectedKey);
      k.az = Math.round(az * 10) / 10; k.el = Math.round(el * 10) / 10;
    } else {
      src.az = Math.round(az * 10) / 10; src.el = Math.round(el * 10) / 10;
    }
  }, "position");
}

function refreshFrame(force = false) {
  const key = Math.round(S.playhead * 2);
  if (!force && key === lastFrameKey) return;
  lastFrameKey = key;
  setFrame(`/api/frame?t=${(key / 2).toFixed(2)}`);
}

async function seek(t, restartAudio = true) {
  S.playhead = clamp(t, 0, S.duration || 10);
  refreshFrame();
  notify("seek");
  if (S.playing && restartAudio) await Audio.play(S.playhead);
}

async function togglePlay() {
  if (!S.sources.length) { toast("请先添加声源", true); return; }
  S.playing = !S.playing;
  if (S.playing) await Audio.play(S.playhead);
  else Audio.stopAll();
  notify("play");
}

function addKey(at = S.playhead) {
  const src = selectedSource();
  if (!src) { toast("请先选中一个声源", true); return; }
  const t = Math.round(clamp(at, 0, S.duration || 10) * 100) / 100;
  const existing = currentKeys(src).findIndex(k => Math.abs(k.t - t) < 0.06);
  mutate(() => {
    if (existing >= 0) {
      const k = keyObject(src, existing);
      const p = sampleSource(src, t);
      k.az = Math.round(p.az); k.el = Math.round(p.el); k.gain = p.gain;
      S.selectedKey = existing;
    } else {
      const p = sampleSource(src, t);
      src.keyframes.push({ t, az: Math.round(p.az * 10) / 10, el: Math.round(p.el * 10) / 10,
        gain: Math.round(p.gain * 100) / 100 });
      S.selectedKey = currentKeys(src).findIndex(k => Math.abs(k.t - t) < 1e-6);
    }
  }, "key-add");
  toast(`已在 ${t.toFixed(2)}s 添加关键帧`);
}

const H = {
  onSelect(id) { S.selectedId = id; S.selectedKey = null; notify("select"); },
  onMove(id, az, el) {
    S.selectedId = id;
    if (S.selectedKey != null) {
      const src = S.sources.find(s => s.id === id);
      const k = src && keyObject(src, S.selectedKey);
      if (k) { mutate(() => { k.az = az; k.el = el; }, "drag-key"); return; }
    }
    mutate(() => {
      const src = S.sources.find(s => s.id === id);
      if (src) { src.az = az; src.el = el; }
    }, "drag");
  },
  onPlace(az, el) { editAtPlayhead(az, el); },
  onHeadDrag(dyaw, dpitch) {
    S.headYaw = Math.round(clamp(S.headYaw + dyaw, -180, 180));
    S.headPitch = Math.round(clamp(S.headPitch + dpitch, -80, 80));
    Audio.listenerYawPitch(S.headYaw, S.headPitch); setHead(S.headYaw, S.headPitch);
    notify("head");
  },
  onHead(yaw, pitch) {
    S.headYaw = clamp(yaw, -180, 180); S.headPitch = clamp(pitch, -80, 80);
    Audio.listenerYawPitch(S.headYaw, S.headPitch); setHead(S.headYaw, S.headPitch);
    notify("head");
  },
  onParam(field, value) {
    const src = selectedSource(); if (!src) return;
    mutate(() => { src[field] = value; }, "param");
  },
  onQuick(az, el) { editAtPlayhead(az, el); },
  onDeleteSource(id) { removeSource(id); toast("声源已删除（可 Ctrl+Z 撤销）"); },
  onMute(id) { mutate(() => { const s = S.sources.find(x => x.id === id); if (s) s.muted = !s.muted; }, "mute"); },
  onSolo(id) { mutate(() => { const s = S.sources.find(x => x.id === id); if (s) s.solo = !s.solo; }, "solo"); },
  onKey(i, field, value) {
    const src = selectedSource(); if (!src) return;
    mutate(() => { const k = keyObject(src, i); if (k) k[field] = value; }, "key-edit");
  },
  onKeyTime(i, t) {
    if (i < 0) return;
    const src = selectedSource(); if (!src) return;
    mutate(() => { const k = keyObject(src, i); if (k) k.t = Math.round(t * 100) / 100; }, "key-time");
  },
  onKeyDelete(i) {
    const src = selectedSource(); if (!src) return;
    mutate(() => { const k = keyObject(src, i); if (k) src.keyframes.splice(src.keyframes.indexOf(k), 1); S.selectedKey = null; }, "key-del");
  },
  onKeySelect(i) { S.selectedKey = i; notify("key-select"); },
  onAddKey() { addKey(); },
  onAddKeyAt(t) { addKey(t); },
  onClipMove(id, start, end) {
    const src = S.sources.find(s => s.id === id);
    if (!src) return;
    mutate(() => { src.start = start; src.end = end; }, "clip-move");
  },
  onSeek: seek,
  onPlay: togglePlay,
  onView(view) {
    setView(view);
    document.querySelectorAll("#viewSeg button").forEach(b => b.classList.toggle("on", b.dataset.view === view));
    notify("view");
  },
  onBg(show, brightness) { bgShow = show; bgBrightness = brightness; setFrameStyle(bgShow, bgBrightness); },
  onMonitor(mode) {
    S.monitorMode = mode; notify("monitor");
    if (S.playing) Audio.play(S.playhead);
  },
  onGyro() {
    const on = Audio.enableGyro((y, p) => H.onHead(y, p));
    toast(on ? "陀螺仪已开启：转动手机即可模拟转头" : "当前浏览器不支持陀螺仪", !on);
  },
  onZoom(d) { d === 0 ? resetCamera() : zoom(d); },
  onMuteAll() { S.mutedAll = !S.mutedAll; Audio.setMasterMuted(S.mutedAll); notify("muteall"); },
  onUndo(which) {
    const ok = which === "redo" ? redo() : undo();
    if (!ok) toast("没有更多可" + (which === "redo" ? "重做" : "撤销") + "的操作", true);
  },
  async onListenSource() {
    S.monitorMode = "source"; setStep(3); switchTab("verify");
    if (!S.playing) await togglePlay(); else await Audio.play(S.playhead);
    notify("listen");
  },
  onListenFoa() { H.onFoa().then(() => {
      S.monitorMode = "foa"; setStep(3); switchTab("verify");
      Audio.ensureFoa(S.foaUrl).then(() => {
        if (!S.playing) togglePlay(); else Audio.play(S.playhead);
        notify("listen");
      }).catch(e => toast("FOA 加载失败：" + e.message, true));
    });
  },
  async onFoa() {
    try {
      const r = await api("/api/foa", { method: "POST", json: toProject() });
      S.foaUrl = r.url; S.foaReady = true; toast("FOA 已生成，可切换「FOA 成品验收」试听");
      notify("foa");
    } catch (e) { toast("FOA 生成失败：" + e.message, true); }
  },
  async onVideo(file) {
    const fd = new FormData(); fd.append("file", file);
    try {
      const r = await api("/api/video", { method: "POST", body: fd });
      S.duration = r.duration; S.videoName = r.videoName; refreshFrame(true);
      toast(`视频已载入：${r.videoName} · ${r.duration.toFixed(1)}s`);
      setStep(2); notify("video");
    } catch (e) { toast("视频载入失败：" + e.message, true); }
  },
  async onAudio(files) {
    const fd = new FormData(); files.forEach(f => fd.append("files", f));
    try {
      const r = await api("/api/audio", { method: "POST", body: fd });
      r.sources.forEach(addSource);
      toast(`已添加 ${r.sources.length} 个声源`);
      setStep(2); notify("audio");
    } catch (e) { toast("素材添加失败：" + e.message, true); }
  },
  async onProject(file) {
    const fd = new FormData(); fd.append("file", file);
    try {
      const r = await api("/api/project/upload", { method: "POST", body: fd });
      fromProject(r.state); toast("工程已载入"); notify("load");
    } catch (e) { toast("载入失败：" + e.message, true); }
  },
  async onSave() {
    const data = toProject();
    try {
      await api("/api/project", { method: "POST", json: data });
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob); a.download = `${S.title || "project"}.spatial.json`; a.click();
      URL.revokeObjectURL(a.href);
      S.dirty = false; toast("工程已保存"); notify("save");
    } catch (e) { toast("保存失败：" + e.message, true); }
  },
  onNew() {
    confirm("新建工程会清空当前所有声源（可撤销）。继续？", () => {
      mutate(() => {
        S.title = "Spatial Audio Project"; S.sources = []; S.selectedId = null;
        S.selectedKey = null; S.playhead = 0; S.foaReady = false;
      }, "new");
      toast("已新建工程");
    });
  },
  async onAI() {
    if (!S.videoName) { toast("请先打开视频", true); return; }
    try {
      const r = await api("/api/ai", { method: "POST", json: { t: S.playhead } });
      const dets = r.detections || [];
      if (!dets.length) { toast("当前帧未检测到鸟/猫/狗", true); return; }
      const text = "检测到 " + dets.length + " 个候选：\n" +
        dets.map(d => `· ${d.name} 置信度 ${d.conf}  方位 ${d.az}° 仰角 ${d.el}°`).join("\n") + "\n\n点击确定全部加入声源库。";
      confirm(text, () => {
        mutate(() => {
          dets.forEach((d, i) => S.sources.push({
            id: "ai" + Date.now() + i, name: `${d.name} (${d.conf})`, audioPath: "", audioUrl: "",
            kind: "point", gain: 1, az: d.az, el: d.el, spread: 60, start: S.playhead,
            end: 0, keyframes: [], peaks: [], duration: 0, muted: false, solo: false, ai: true,
          }));
          S.selectedId = S.sources[S.sources.length - 1].id;
        }, "ai");
        toast(`已加入 ${dets.length} 个 AI 候选`);
      });
    } catch (e) { toast("AI 预定位失败：" + e.message, true); }
  },
  async onExport() {
    setStep(4);
    const missing = S.sources.filter(s => !s.audioPath).length;
    if (missing) { toast(`有 ${missing} 个声源没有音频文件，请先补齐`, true); return; }
    const proceed = await new Promise(res => {
      confirm("将生成同名成品并覆盖已有文件，且文件名中的 _SPATIAL_AMBIX_4 不可更改。继续合成？", () => res(true));
      document.getElementById("btnConfirmNo").addEventListener("click", () => res(false), { once: true });
    });
    if (!proceed) return;
    try {
      await api("/api/render", { method: "POST", json: toProject() });
      setProgress(true, 0, "准备中");
      if (polling) clearInterval(polling);
      polling = setInterval(async () => {
        try {
          const st = await api("/api/render/status");
          setProgress(true, st.pct, `${st.phase} · ${st.detail || ""} ${st.elapsed ? st.elapsed + "s" : ""}`);
          if (!st.running && (st.result || st.error)) {
            clearInterval(polling); polling = null;
            setTimeout(() => setProgress(false, 0, ""), 600);
            if (st.error) {
              showResult("合成失败", `<p>${st.error}</p><pre class="mono">${st.trace || ""}</pre>`, "");
              toast("合成失败：" + st.error, true);
            } else {
              const r = st.result;
              showResult("合成完成",
                `<p>文件：<span class="mono">${r.out}</span></p><p>大小 ${r.size} MB · 时长 ${r.duration.toFixed(2)}s</p>
                 <p>文件名中的 <b>_SPATIAL_AMBIX_4</b> 是 SKYBOX 官方识别符，请勿改名。</p>`, r.out);
              toast("合成完成");
            }
          }
        } catch (e) { clearInterval(polling); polling = null; setProgress(false, 0, ""); toast(e.message, true); }
      }, 400);
    } catch (e) { toast("无法开始合成：" + e.message, true); }
  },
  onCancelRender() { api("/api/render/cancel", { method: "POST" }).then(() => toast("已请求取消")); },
};

function tick(now) {
  const dt = Math.min(0.1, (now - lastTick) / 1000); lastTick = now;
  if (S.playing && S.duration > 0) {
    S.playhead += dt;
    if (S.playhead >= S.duration) { S.playhead = S.duration; S.playing = false; Audio.stopAll(); }
    renderTransport(); syncScene(); refreshFrame();
  }
  renderScene();
  requestAnimationFrame(tick);
}

async function boot() {
  initUI(H);
  initScene({
    callbacks: {
      onSelect: H.onSelect, onMove: H.onMove, onPlace: H.onPlace, onHeadDrag: H.onHeadDrag,
    },
  });
  subscribe(() => { syncScene(); renderAll("", health); });
  setFrameStyle(bgShow, bgBrightness);
  try {
    const b = await api("/api/bootstrap");
    health = b.health || health;
    setStatus(health);
    if (b.state && b.state.sources?.length) { fromProject(b.state); toast("已恢复上次工程"); }
    if (b.videoName) { S.videoName = b.videoName; S.duration = b.duration || 0; refreshFrame(true); }
  } catch (e) { console.warn(e); }
  renderAll("boot", health);
  requestAnimationFrame(tick);
}

boot();
