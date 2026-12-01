import { S, selectedSource, sampleSource } from "./state.js?v=4";

const $ = id => document.getElementById(id);
let H = {};
let rendering = false;
let confirmResolve = null;

const fmt = t => {
  t = Math.max(0, t || 0);
  const m = Math.floor(t / 60), s = t - m * 60;
  return `${String(m).padStart(2, "0")}:${s.toFixed(1).padStart(4, "0")}`;
};
const colorOf = s => s.kind === "bed" ? "#F2A65A" : "#4FC3D9";

export function initUI(handlers) {
  H = handlers;
  bindTop(); bindLibrary(); bindInspector(); bindStage(); bindTimeline(); bindDialogs(); bindKeys();
}

function bindTop() {
  $("btnNew").onclick = () => H.onNew?.();
  $("btnOpenVideo").onclick = () => $("videoInput").click();
  $("videoInput").onchange = e => { if (e.target.files[0]) H.onVideo?.(e.target.files[0]); e.target.value = ""; };
  $("btnAddAudio").onclick = () => $("audioInput").click();
  $("audioInput").onchange = e => { if (e.target.files.length) H.onAudio?.([...e.target.files]); e.target.value = ""; };
  $("btnSave").onclick = () => H.onSave?.();
  $("btnLoad").onclick = () => $("projectInput").click();
  $("projectInput").onchange = e => { if (e.target.files[0]) H.onProject?.(e.target.files[0]); e.target.value = ""; };
  $("btnExport").onclick = () => H.onExport?.();

  document.querySelectorAll(".step,.rail-btn[data-step]").forEach(el => {
    el.onclick = () => {
      const step = el.dataset.step;
      if (step === "1") $("audioInput").click();
      if (step === "3") { switchTab("verify"); $("panelVerify").scrollIntoView({ block: "nearest" }); }
      if (step === "4") H.onExport?.();
      setStep(Number(step));
    };
  });
  $("btnHelp").onclick = () => toast("空格播放/暂停 · ←→ 步进 · K 加帧 · Ctrl+Z/Y 撤销重做 · Shift+拖动=转头 · 1/2 切视图");
}

function bindLibrary() {
  $("srcSearch").oninput = () => renderSourceList();
  const dz = $("dropZone");
  ["dragenter", "dragover"].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove("over"); }));
  dz.ondrop = e => { const fs = [...e.dataTransfer.files].filter(f => /\.(wav|mp3|flac|ogg|m4a|aac)$/i.test(f.name)); if (fs.length) H.onAudio?.(fs); };
  $("btnAI").onclick = () => H.onAI?.();
}

function bindInspector() {
  document.querySelectorAll("#inspTabs button").forEach(b => b.onclick = () => switchTab(b.dataset.tab));
  const map = {
    pName: "name", pGain: "gain", pAz: "az", pEl: "el",
    pStart: "start", pEnd: "end", pSpread: "spread", pKind: "kind",
  };
  for (const [id, field] of Object.entries(map)) {
    const ev = $(id).tagName === "SELECT" ? "change" : (id === "pName" ? "change" : "input");
    $(id).addEventListener(ev, e => {
      if (rendering) return;
      const v = ["gain", "az", "el", "start", "end", "spread"].includes(field) ? Number(e.target.value) : e.target.value;
      H.onParam?.(field, v);
    });
  }
  document.querySelectorAll("[data-quick]").forEach(b => b.onclick = () => {
    const [az, el] = b.dataset.quick.split(",").map(Number); H.onQuick?.(az, el);
  });
  $("btnDelSource").onclick = () => { const s = selectedSource(); if (s) confirm(`删除声源「${s.name}」？此操作可撤销。`, () => H.onDeleteSource?.(s.id)); };
  $("btnPlaySource").onclick = () => H.onListenSource?.();
  $("btnAddKey").onclick = () => H.onAddKey?.();
  $("btnAddKey2").onclick = () => H.onAddKey?.();
  $("btnListenSource").onclick = () => H.onListenSource?.();
  $("btnListenFoa").onclick = () => H.onListenFoa?.();
}

function bindStage() {
  document.querySelectorAll("#viewSeg button").forEach(b => b.onclick = () => H.onView?.(b.dataset.view));
  $("bgToggle").onchange = e => H.onBg?.(e.target.checked, Number($("bgBrightness").value));
  $("bgBrightness").addEventListener("input", e => H.onBg?.($("bgToggle").checked, Number(e.target.value)));
  $("headYaw").oninput = e => { H.onHead?.(Number(e.target.value), Number($("headPitch").value)); };
  $("headPitch").oninput = e => { H.onHead?.(Number($("headYaw").value), Number(e.target.value)); };
  $("btnGyro").onclick = () => H.onGyro?.();
  $("monitorMode").onchange = e => H.onMonitor?.(e.target.value);
  $("btnPlay").onclick = () => H.onPlay?.();
  $("seek").oninput = e => H.onSeek?.(Number(e.target.value) / 1000 * (S.duration || 10));
  $("btnFoa").onclick = () => H.onFoa?.();
  $("btnMuteAll").onclick = () => H.onMuteAll?.();
  $("zoomIn").onclick = () => H.onZoom?.(0.15);
  $("zoomOut").onclick = () => H.onZoom?.(-0.15);
  $("zoomFit").onclick = () => H.onZoom?.(0);
}

function bindDialogs() {
  $("btnConfirmNo").onclick = () => { $("confirmDialog").close(); confirmResolve = null; };
  $("btnConfirmYes").onclick = () => { $("confirmDialog").close(); const f = confirmResolve; confirmResolve = null; f?.(); };
  $("btnOkResult").onclick = () => $("resultDialog").close();
  $("btnCopyPath").onclick = () => {
    navigator.clipboard?.writeText($("resultDialog").dataset.path || "");
    toast("路径已复制");
  };
  $("btnCancelRender").onclick = () => H.onCancelRender?.();
}

function globalKey(e) {
  if (/input|select|textarea/i.test(e.target.tagName)) return;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); H.onUndo?.(e.shiftKey ? "redo" : "undo"); return; }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") { e.preventDefault(); H.onUndo?.("redo"); return; }
  if (e.code === "Space") { e.preventDefault(); H.onPlay?.(); }
  if (e.key === "k" || e.key === "K") H.onAddKey?.();
  if (e.key === "Delete") { const s = selectedSource(); if (s) H.onDeleteSource?.(s.id); }
  if (e.key === "1") H.onView?.("3d");
  if (e.key === "2") H.onView?.("equirect");
  if (e.key === "ArrowLeft") H.onSeek?.(S.playhead - (e.shiftKey ? 1 : 0.1));
  if (e.key === "ArrowRight") H.onSeek?.(S.playhead + (e.shiftKey ? 1 : 0.1));
}
function bindKeys() { window.addEventListener("keydown", globalKey); }

export function switchTab(tab) {
  document.querySelectorAll("#inspTabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === tab));
  $("panelSource").hidden = tab !== "source";
  $("panelKeys").hidden = tab !== "keys";
  $("panelVerify").hidden = tab !== "verify";
}
export function setStep(n) {
  document.querySelectorAll(".step").forEach(d => {
    const s = Number(d.dataset.step);
    d.classList.toggle("cur", s === n);
    d.classList.toggle("done", s < n);
  });
  document.querySelectorAll(".rail-btn[data-step]").forEach(d => d.classList.toggle("active", Number(d.dataset.step) === n));
}

export function renderSourceList() {
  const q = ($("srcSearch")?.value || "").toLowerCase();
  const list = $("srcList");
  list.innerHTML = "";
  const shown = S.sources.filter(s => !q || s.name.toLowerCase().includes(q));
  $("srcCount").textContent = `${shown.length}/${S.sources.length}`;
  for (const src of shown) {
    const d = document.createElement("div");
    d.className = "src" + (src.id === S.selectedId ? " sel" : "");
    d.innerHTML = `<span class="sw" style="background:${colorOf(src)}"></span>
      <div><div class="nm">${escapeHtml(src.name)}${src.ai ? '<span class="badge">AI</span>' : ""}</div>
      <div class="meta">${src.kind === "bed" ? `氛围床 · ${src.spread}°` : "点源"} · ${sampleSource(src, S.playhead).az.toFixed(0)}°, ${sampleSource(src, S.playhead).el.toFixed(0)}°</div></div>
      <div class="acts"><button class="mini ${src.muted ? "on" : ""}" title="静音">M</button>
      <button class="mini ${src.solo ? "on" : ""}" title="独奏">S</button>
      <button class="mini del" title="删除声源">×</button></div>`;
    d.onclick = e => {
      if (e.target.classList.contains("mini")) return;
      H.onSelect?.(src.id);
    };
    d.querySelectorAll(".mini")[0].onclick = e => { e.stopPropagation(); H.onMute?.(src.id); };
    d.querySelectorAll(".mini")[1].onclick = e => { e.stopPropagation(); H.onSolo?.(src.id); };
    d.querySelectorAll(".mini")[2].onclick = e => {
      e.stopPropagation();
      confirm(`删除声源「${src.name}」？此操作可撤销。`, () => H.onDeleteSource?.(src.id));
    };
    list.appendChild(d);
  }
}

function escapeHtml(s) { return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }

export function renderInspector() {
  const src = selectedSource();
  $("inspectorName").textContent = src ? src.name : "未选中";
  rendering = true;
  const set = (id, v) => { const el = $(id); if (el && document.activeElement !== el) el.value = v ?? ""; };
  set("pName", src?.name); set("pPath", src?.audioPath);
  set("pKind", src?.kind || "point");
  const p = src ? sampleSource(src, S.playhead) : { gain: 0, az: 0, el: 0 };
  set("pGain", src?.gain ?? 1); set("pAz", p.az.toFixed(0)); set("pEl", p.el.toFixed(0));
  set("pStart", src?.start ?? 0); set("pEnd", src?.end ?? 0); set("pSpread", src?.spread ?? 60);
  $("pGainVal").textContent = `${(src?.gain ?? 1).toFixed(2)}×`;
  $("pAzVal").textContent = `${p.az.toFixed(0)}°`; $("pElVal").textContent = `${p.el.toFixed(0)}°`;
  $("pQuick").textContent = `${p.az.toFixed(0)}°, ${p.el.toFixed(0)}°`;
  $("needle").style.transform = `translate(-50%,-100%) rotate(${p.az}deg)`;
  rendering = false;
  renderKeys();
}

export function renderKeys() {
  const src = selectedSource();
  const list = $("keyList"); list.innerHTML = "";
  const keys = src ? [...src.keyframes].sort((a, b) => a.t - b.t) : [];
  $("keyCount").textContent = `${keys.length} 帧`;
  keys.forEach((k, i) => {
    const row = document.createElement("div");
    row.className = "key-row" + (S.selectedKey === i ? " sel" : "");
    row.innerHTML = ["t", "az", "el", "gain"].map(f =>
      `<input type="number" step="0.01" data-f="${f}" value="${k[f].toFixed(2)}" title="${f}">`).join("") +
      `<button title="删除">×</button>`;
    row.querySelectorAll("input").forEach(inp => inp.onchange = e => H.onKey?.(i, e.target.dataset.f, Number(e.target.value)));
    row.querySelector("button").onclick = () => H.onKeyDelete?.(i);
    row.onclick = e => { if (e.target.tagName !== "INPUT") H.onKeySelect?.(i); };
    list.appendChild(row);
  });
  drawSpark(keys);
}

function drawSpark(keys) {
  const cv = $("keySpark"), g = cv.getContext("2d");
  const w = cv.width, h = cv.height;
  g.clearRect(0, 0, w, h);
  g.strokeStyle = "#2B303C"; g.lineWidth = 1;
  g.beginPath(); g.moveTo(0, h / 2); g.lineTo(w, h / 2); g.stroke();
  if (keys.length < 2) return;
  const t0 = keys[0].t, t1 = keys[keys.length - 1].t || 1;
  g.strokeStyle = "#F2C14E"; g.lineWidth = 2; g.beginPath();
  keys.forEach((k, i) => {
    const x = (k.t - t0) / (t1 - t0 || 1) * (w - 16) + 8;
    const y = h / 2 - (k.el / 180) * (h - 16);
    i ? g.lineTo(x, y) : g.moveTo(x, y);
  });
  g.stroke();
  g.fillStyle = "#F2C14E";
  keys.forEach(k => {
    const x = (k.t - t0) / (t1 - t0 || 1) * (w - 16) + 8;
    const y = h / 2 - (k.el / 180) * (h - 16);
    g.beginPath(); g.arc(x, y, 3, 0, Math.PI * 2); g.fill();
  });
}

export function renderTimeline() {
  const cv = $("timelineCanvas");
  const dpr = Math.min(devicePixelRatio, 2);
  const w = cv.clientWidth || 800;
  const laneH = 24;
  const lanes = Math.max(3, S.sources.length);
  const h = Math.max(118, lanes * laneH);
  if (cv.style.height !== `${h}px`) cv.style.height = `${h}px`;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
    cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
  }
  const g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, w, h);
  const labelW = 50;
  const dur = S.duration || 10;
  const lh = h / lanes;
  S.sources.forEach((src, i) => {
    const y = i * lh;
    g.fillStyle = src.id === S.selectedId ? "rgba(217,75,0,.13)" : "rgba(255,255,255,.025)";
    g.fillRect(labelW, y + 2, w - labelW, lh - 4);
    g.fillStyle = src.id === S.selectedId ? "#F0D8C8" : "#A6ADBD";
    g.font = "10px 'Microsoft YaHei',sans-serif";
    g.fillText(src.name.slice(0, 7), 2, y + lh / 2 + 3);
    const startX = labelW + (src.start / dur) * (w - labelW);
    const endX = labelW + ((src.end > 0 ? src.end : dur) / dur) * (w - labelW);
    g.fillStyle = src.kind === "bed" ? "rgba(242,166,90,.14)" : colorOf(src) + "24";
    g.fillRect(startX, y + 4, Math.max(2, endX - startX), lh - 8);
    // 起始时间把手（可拖拽）
    g.fillStyle = src.id === S.selectedId ? "#F36C00" : "#8A93A6";
    g.fillRect(startX, y + 2, 3, lh - 4);
    g.font = "9px 'Microsoft YaHei',sans-serif";
    g.fillText(`${src.start.toFixed(1)}s`, startX + 5, y + 11);
    // 波形
    const peaks = src.peaks || [];
    if (peaks.length) {
      g.fillStyle = src.kind === "bed" ? "#F2A65A" : "#4FC3D9";
      g.globalAlpha = .75;
      const n = Math.min(peaks.length, 600);
      for (let j = 0; j < n; j++) {
        const p = peaks[Math.floor(j / n * peaks.length)];
        const x = startX + j / n * (endX - startX);
        const hh = Math.max(1, p * (lh - 12));
        g.fillRect(x, y + lh / 2 - hh / 2, 1.5, hh);
      }
      g.globalAlpha = 1;
    }
    [...src.keyframes].sort((a, b) => a.t - b.t).forEach((k, ki) => {
      const x = labelW + (k.t / dur) * (w - labelW);
      g.save(); g.translate(x, y + lh / 2); g.rotate(Math.PI / 4);
      g.fillStyle = (src.id === S.selectedId && ki === S.selectedKey) ? "#F36C00" : "#F2C14E";
      g.fillRect(-3.5, -3.5, 7, 7); g.restore();
    });
  });
  const px = labelW + (S.playhead / dur) * (w - labelW);
  g.strokeStyle = "#F36C00"; g.lineWidth = 2;
  g.beginPath(); g.moveTo(px, 0); g.lineTo(px, h); g.stroke();
  g.fillStyle = "#F36C00"; g.beginPath();
  g.moveTo(px - 5, 0); g.lineTo(px + 5, 0); g.lineTo(px, 6); g.fill();
  // 选中轨道自动滚入可视区
  const sc = $("timelineScroll");
  const idx = S.sources.findIndex(s => s.id === S.selectedId);
  if (sc && idx >= 0) {
    const top = idx * lh, bot = top + lh;
    if (top < sc.scrollTop) sc.scrollTop = top;
    else if (bot > sc.scrollTop + sc.clientHeight) sc.scrollTop = bot - sc.clientHeight;
  }
  drawRuler();
}

function drawRuler() {
  const dur = S.duration || 10;
  const r = $("ruler"); r.innerHTML = "";
  for (let i = 0; i <= 6; i++) {
    const s = document.createElement("span"); s.textContent = `${(dur * i / 6).toFixed(0)}s`; r.appendChild(s);
  }
}

function bindTimeline() {
  // 时间轴不再拖动播放头：播放头由下方滑块/播放器控制。
  // 轨道拖拽用于移动该声源的起始发音时间（整段片段平移）。
  const cv = $("timelineCanvas");
  let mode = null, dragKey = null, grab = null;
  const geom = () => {
    const r = cv.getBoundingClientRect();
    const h = cv.clientHeight || 118;
    return { r, w: r.width, h, labelW: 50, dur: S.duration || 10,
             lh: h / Math.max(3, S.sources.length) };
  };
  const timeAt = e => {
    const g = geom();
    return Math.max(0, Math.min(g.dur, (e.clientX - g.r.left - g.labelW) / Math.max(1, g.w - g.labelW) * g.dur));
  };
  const laneAt = e => {
    const g = geom();
    const y = e.clientY - g.r.top;
    return y < 0 || y > g.h ? -1 : Math.floor(y / g.lh);
  };
  const keyX = (k, g) => g.labelW + (k.t / g.dur) * (g.w - g.labelW);
  const clipRange = src => {
    const end = src.end > 0 ? src.end : src.start + (src.duration || 0);
    return { start: src.start, end: Math.max(end, src.start + 0.01) };
  };
  const round2 = v => Math.round(v * 100) / 100;

  cv.addEventListener("pointerdown", e => {
    const g = geom(), t = timeAt(e), lane = laneAt(e);
    if (lane < 0 || lane >= S.sources.length) return;
    const src = S.sources[lane];
    H.onSelect?.(src.id);
    const keys = [...src.keyframes].sort((a, b) => a.t - b.t);
    const hit = keys.findIndex(k => Math.abs(keyX(k, g) - (e.clientX - g.r.left)) < 7);
    if (hit >= 0) { mode = "key"; dragKey = hit; H.onKeySelect?.(hit); }
    else {
      const { start, end } = clipRange(src);
      if (t >= start - 0.06 && t <= end + 0.06) {
        mode = "clip";
        grab = { id: src.id, grabT: t, origStart: start, origEnd: end };
      }
    }
    if (mode) { try { cv.setPointerCapture(e.pointerId); } catch (err) { /* noop */ } }
  });

  cv.addEventListener("pointermove", e => {
    if (!mode) {
      const g = geom(), t = timeAt(e), lane = laneAt(e);
      const src = S.sources[lane];
      const onKey = src && [...src.keyframes].some(k => Math.abs(keyX(k, g) - (e.clientX - g.r.left)) < 7);
      let onClip = false;
      if (src) { const { start, end } = clipRange(src); onClip = t >= start && t <= end; }
      cv.style.cursor = onKey ? "pointer" : onClip ? "grab" : "default";
      return;
    }
    const t = timeAt(e);
    if (mode === "key") H.onKeyTime?.(dragKey, t);
    if (mode === "clip" && grab) {
      const g = geom();
      const ns = Math.max(0, Math.min(g.dur, grab.origStart + (t - grab.grabT)));
      H.onClipMove?.(grab.id, round2(ns), round2(ns + (grab.origEnd - grab.origStart)));
      cv.style.cursor = "grabbing";
    }
  });

  const up = e => {
    if (mode) { try { cv.releasePointerCapture(e.pointerId); } catch (err) { /* noop */ } }
    mode = null; dragKey = null; grab = null;
    cv.style.cursor = "default";
  };
  cv.addEventListener("pointerup", up);
  cv.addEventListener("pointercancel", up);

  // 双击空白区加关键帧；双击片段不加，避免与拖拽冲突
  cv.addEventListener("dblclick", e => {
    const g = geom(), t = timeAt(e), lane = laneAt(e);
    if (lane < 0 || lane >= S.sources.length) return;
    const src = S.sources[lane];
    const { start, end } = clipRange(src);
    if (t >= start && t <= end) return;
    H.onSelect?.(src.id);
    H.onAddKeyAt?.(t);
  });
}

export function renderChecklist(health) {
  const src = S.sources;
  const missing = src.filter(s => !s.audioPath);
  const items = [
    [!!S.videoName, `视频已载入${S.videoName ? " · " + S.videoName : ""}`],
    [src.length > 0, `声源数量 ${src.length}（至少 1 个）`],
    [!missing.length, missing.length ? `${missing.length} 个声源缺少音频文件` : "全部音频文件有效"],
    [!!health?.ffmpeg, health?.ffmpeg ? "ffmpeg / ffprobe 就绪" : "未找到 ffmpeg，请加入 PATH"],
    [true, "导出时自动注入 sa3d / gvhd 空间元数据"],
    [S.foaReady, S.foaReady ? "FOA 已生成，可戴耳机验收" : "可点击「生成 FOA」进行双耳验收"],
  ];
  $("checklist").innerHTML = items.map(([ok, t]) =>
    `<div class="check"><span class="ic ${ok ? "" : "w"}">${ok ? "✓" : "!"}</span><span>${t}</span></div>`).join("");
}

export function renderTransport() {
  $("timeNow").textContent = fmt(S.playhead);
  $("timeTotal").textContent = fmt(S.duration);
  $("seek").value = S.duration ? String(S.playhead / S.duration * 1000) : "0";
  $("btnPlay").textContent = S.playing ? "❚❚" : "▶";
  $("headYaw").value = S.headYaw; $("headPitch").value = S.headPitch;
  $("headYawVal").textContent = `${S.headYaw}°`; $("headPitchVal").textContent = `${S.headPitch}°`;
  $("headDial").style.transform = `rotate(${S.headYaw}deg)`;
  $("crumbTitle").textContent = S.title;
  $("dirtyDot").hidden = !S.dirty;
  $("monitorMode").value = S.monitorMode;
  $("stLog").textContent = S.playing ? (S.monitorMode === "foa" ? "正在双耳验收 FOA 成品" : "正在预听声源") : "就绪";
}

export function renderAll(reason, health) {
  renderSourceList(); renderInspector(); renderTimeline(); renderChecklist(health); renderTransport();
}

export function toast(msg, err = false) {
  const d = document.createElement("div");
  d.className = "toast" + (err ? " err" : ""); d.textContent = msg;
  $("toastWrap").appendChild(d);
  setTimeout(() => d.remove(), 4200);
}
export function confirm(text, fn) {
  $("confirmText").textContent = text; confirmResolve = fn; $("confirmDialog").showModal();
}
export function showResult(title, body, path) {
  $("resultTitle").textContent = title;
  $("resultBody").innerHTML = body;
  $("resultDialog").dataset.path = path || "";
  $("resultDialog").showModal();
}
export function setProgress(show, pct, detail) {
  $("progressModal").hidden = !show;
  $("progressFill").style.width = `${(pct * 100).toFixed(1)}%`;
  $("progressDetail").textContent = detail || "";
}
export function setStatus(health) {
  $("stFfmpeg").textContent = health.ffmpeg ? "ffmpeg 就绪" : "ffmpeg 未找到";
  $("stModel").textContent = health.model ? "AI 模型就绪" : "AI 模型未找到";
}
