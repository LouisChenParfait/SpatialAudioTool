"""Spatial Audio Tool —— 360° 全景视频空间音频定位与合成工具。"""
from __future__ import annotations

import math
import os
import sys
import threading
import traceback
from pathlib import Path

import dearpygui.dearpygui as dpg

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.project import Project, Source, Keyframe, pixel_to_sphere, sphere_to_pixel
from core.ambisonics import encode_project, probe_duration
from core.mux import mux
from core.detect import prelocate, model_path

APP_TITLE = "Spatial Audio Tool - 360 Spatial Audio"
CANVAS_W, CANVAS_H = 900, 450
TIMELINE_W, TIMELINE_H = 900, 110

# 视图模式：equirect=全景展开图（默认，与视频帧对应）；spatial=3D 空间轴测图
VIEW_EQUIRECT = "全景展开图"
VIEW_SPATIAL = "空间轴测图 (3D)"
view_mode = VIEW_EQUIRECT
sphere_side = "front"   # 轴测图当前编辑半区：front=前半球, back=后半球
# 轴测图布局
SPHERE_CX, SPHERE_CY = CANVAS_W // 2, CANVAS_H // 2 + 4
SPHERE_R = 165
SPHERE_PITCH = math.radians(27.0)   # 从正前上方俯视的倾角


# ---------- 空间轴测图投影 ----------
def view_yaw(side: str | None = None) -> float:
    """当前视图绕竖轴旋转角度：前半球 0°，后半球 180°。"""
    s = side or sphere_side
    return 0.0 if s == "front" else math.pi


def azel_to_world(az: float, el: float) -> tuple[float, float, float]:
    """方位/仰角 -> 单位球面坐标 (X=前, Y=左, Z=上)，与 AmbiX 一致。"""
    a, e = math.radians(az), math.radians(el)
    ce = math.cos(e)
    return ce * math.cos(a), ce * math.sin(a), math.sin(e)


def world_to_screen(x: float, y: float, z: float,
                    side: str | None = None) -> tuple[float, float, float]:
    """球面点 -> 画布像素，返回 (px, py, depth)。depth>0 表示在当前视图可见。

    后半球视图把球体绕竖轴转 180°，于是真正的后半球朝观察者，屏幕左右也随之镜像，
    与"转身看后方"的直觉一致。
    """
    yaw = view_yaw(side)
    c, s = math.cos(yaw), math.sin(yaw)
    xr, yr = x * c + y * s, -x * s + y * c
    sx = -yr * SPHERE_R
    sy = (xr * math.sin(SPHERE_PITCH) - z * math.cos(SPHERE_PITCH)) * SPHERE_R
    depth = xr * math.cos(SPHERE_PITCH) + z * math.sin(SPHERE_PITCH)
    return SPHERE_CX + sx, SPHERE_CY + sy, depth


def azel_to_screen(az: float, el: float,
                   side: str | None = None) -> tuple[float, float, float]:
    return world_to_screen(*azel_to_world(az, el), side=side)


def screen_to_azel(px: float, py: float, side: str | None = None) -> tuple[float, float] | None:
    """画布像素 -> 方位/仰角。在当前视图可见半球上数值搜索最近点。"""
    sx = (px - SPHERE_CX) / SPHERE_R
    sy = (py - SPHERE_CY) / SPHERE_R
    if sx * sx + sy * sy > 1.2 * 1.2:
        return None
    cp, sp = math.cos(SPHERE_PITCH), math.sin(SPHERE_PITCH)
    yaw = view_yaw(side)
    c, s = math.cos(yaw), math.sin(yaw)

    def evaluate(az: int, el: int):
        wx, wy, wz = azel_to_world(az, el)
        xr = wx * c + wy * s
        yr = -wx * s + wy * c
        ex, ey = -yr, xr * sp - wz * cp
        d = (ex - sx) ** 2 + (ey - sy) ** 2
        dep = xr * cp + wz * sp
        if dep <= 0:
            d += 10.0   # 只接受当前视图可见的半球
        return d, dep

    best_d, best_dep, best_az, best_el = 1e9, -1e9, 0, 0
    for az in range(-180, 180, 4):
        for el in range(-90, 91, 4):
            d, dep = evaluate(az, el)
            if d < best_d - 1e-6 or (abs(d - best_d) <= 1e-6 and dep > best_dep):
                best_d, best_dep, best_az, best_el = d, dep, az, el
    for az in range(best_az - 5, best_az + 6):
        for el in range(max(-90, best_el - 5), min(90, best_el + 5) + 1):
            d, dep = evaluate(az, el)
            if d < best_d - 1e-7 or (abs(d - best_d) <= 1e-7 and dep > best_dep):
                best_d, best_dep, best_az, best_el = d, dep, az, el
    az = ((best_az + 180) % 360) - 180
    return float(az), float(best_el)


def source_canvas_pos(az: float, el: float) -> tuple[float, float]:
    """声源在当前视图模式下的画布坐标（供绘制与命中检测共用）。"""
    if view_mode == VIEW_SPATIAL:
        px, py, _ = azel_to_screen(az, el)
        return px, py
    return sphere_to_pixel(az, el, CANVAS_W, CANVAS_H)

project = Project()
selected_source: int | None = None
selected_key: int | None = None
playhead = 0.0
frame_image = None          # PIL.Image 原始视频帧
frame_brightness = 30       # 底图亮度百分比（默认压暗，避免白底盖住坐标网格）
show_frame = True           # 是否显示视频底图
dragging_source: int | None = None
log_lines: list[str] = []
last_dir = str(Path.home())   # 文件对话框上次所在目录（记住用户选择）
KIND_POINT = "点源 (精确定位)"
KIND_BED = "氛围床 (漫射)"
KIND_ITEMS = [KIND_POINT, KIND_BED]
FILE_EXT = {".wav", ".mp3", ".flac", ".ogg", ".mp4", ".mov", ".mkv", ".json", ".m4a", ".aac"}

# 合成进度状态：worker 线程写入，主线程帧回调读取（DPG 要求 UI 更新在主线程）
render_state = {"running": False, "phase": "", "pct": 0.0,
                "detail": "", "result": None, "error": None, "out": ""}


def ui_tick():
    """每帧从 render_state 同步进度到 UI（主线程调用）。"""
    if not dpg.does_item_exist("render_progress"):
        return
    st = render_state
    dpg.configure_item("render_progress", show=st["running"])
    if st["running"]:
        dpg.set_value("render_progress", max(0.0, min(1.0, st["pct"])))
        parts = [st["phase"]]
        if st["detail"]:
            parts.append(st["detail"])
        dpg.set_value("render_status", " · ".join(parts))
    if st.get("error") and not st.get("_error_shown"):
        st["_error_shown"] = True
        show_result_popup(False, st["error"])
    if st.get("result") and not st.get("_result_shown"):
        st["_result_shown"] = True
        show_result_popup(True, st["result"])


def show_result_popup(ok: bool, info):
    """合成结束弹窗：明确告知路径、大小、时长。"""
    if dpg.does_item_exist("result_popup"):
        dpg.delete_item("result_popup")
    with dpg.window(label="合成结果", tag="result_popup", modal=True,
                    width=600, height=260, no_resize=True):
        if ok:
            dpg.add_text("合成完成！", color=(120, 230, 140))
            dpg.add_text(f"文件：{info['out']}", wrap=560)
            dpg.add_text(f"大小：{info['size']:.1f} MB   时长：{info['duration']:.2f} s", wrap=560)
            meta = info.get("metadata") or {}
            dpg.add_text(f"空间元数据：sa3d={meta.get('sa3d')}, gvhd={meta.get('gvhd')}")
            dpg.add_spacer(height=6)
            dpg.add_text("文件名含 _SPATIAL_AMBIX_4（SKYBOX 官方标识符，勿改名）。", wrap=560)
        else:
            dpg.add_text("合成失败", color=(255, 120, 120))
            dpg.add_text(str(info), wrap=560)
        dpg.add_button(label="知道了", width=120,
                       callback=lambda: dpg.delete_item("result_popup"))


def log(msg: str) -> None:
    log_lines.append(msg)
    if len(log_lines) > 200:
        log_lines.pop(0)
    if dpg.does_item_exist("log"):
        dpg.set_value("log", "\n".join(log_lines[-40:]))
    print(msg)


# ---------- DearPyGui 兼容性辅助 ----------
def add_child(*a, **kw):
    return dpg.child_window(*a, **kw)


def _walk_strings(obj):
    """递归收集任意嵌套结构里的所有字符串。"""
    out = []
    if isinstance(obj, dict):
        for v in obj.values():
            out.extend(_walk_strings(v))
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            out.extend(_walk_strings(v))
    elif isinstance(obj, str):
        out.append(obj)
    return out


def dialog_paths(app_data):
    """从 DPG 文件对话框 app_data 中提取所有选中的真实文件路径。

    DPG 多选时 file_path_name 常是提示文本 "N files Selected"，真正的文件
    藏在嵌套 dict/list 里（多为纯文件名）。策略：只认带媒体扩展名的字符串
    为文件；目录字符串仅用于把相对文件名补成完整路径。
    """
    global last_dir
    if not app_data:
        return []
    strings = [s.strip() for s in _walk_strings(app_data) if s and s.strip()]

    # 找目录基准：优先 current_path/current_directory 字段，其次任意现存目录
    base = last_dir
    if isinstance(app_data, dict):
        for key in ("current_path", "current_directory", "file_path_name"):
            v = app_data.get(key)
            if isinstance(v, str) and ("/" in v or "\\" in v) and Path(v).is_dir():
                base = v
                break
    if base == last_dir:
        for s in strings:
            if ("/" in s or "\\" in s) and Path(s).is_dir():
                base = s
                break

    results = []
    for s in strings:
        low = s.lower()
        if "file" in low and "selected" in low:      # 排除 "3 files Selected"
            continue
        if Path(s).suffix.lower() not in FILE_EXT:   # 只认带扩展名的文件
            continue
        if "/" in s or "\\" in s:
            results.append(str(Path(s)))             # 已是完整路径
        else:
            results.append(str(Path(base) / s))      # 相对文件名 + 目录基准

    seen, paths = set(), []
    for s in results:
        if s in seen:
            continue
        seen.add(s)
        paths.append(s)
    if paths:
        last_dir = str(Path(paths[0]).parent)
    return paths


def show_file_dialog(tag):
    """打开对话框前把默认路径设为上次选择的目录。"""
    if dpg.does_item_exist(tag):
        try:
            dpg.configure_item(tag, default_path=last_dir)
        except Exception:
            pass
        dpg.show_item(tag)


# ---------- 绘制 ----------
def make_frame_texture():
    """按当前亮度设置重建视频帧纹理（暗化底图，避免白底盖住网格）。"""
    global frame_image
    if frame_image is None or not dpg.does_item_exist("tex_registry"):
        return
    from PIL import ImageEnhance
    try:
        # 先清掉画布上引用旧纹理的绘制指令，再替换纹理
        if dpg.does_item_exist("canvas"):
            dpg.delete_item("canvas", children_only=True)
        base = frame_image.convert("RGB")
        dim = ImageEnhance.Brightness(base).enhance(max(0.0, frame_brightness / 100.0))
        data = dim.convert("RGBA").tobytes()
        if dpg.does_item_exist("frame_tex"):
            dpg.delete_item("frame_tex")
        dpg.add_static_texture(width=dim.width, height=dim.height,
                               default_value=data, tag="frame_tex",
                               parent="tex_registry")
    except Exception as e:
        log(f"底图纹理生成失败（网格仍可用）：{e}")


def draw_grid_line(p1, p2, major=False):
    """深色描边 + 亮色细线，保证在任何底图亮度下都能看清。"""
    dpg.draw_line(p1, p2, color=(10, 12, 18, 210), thickness=4 if major else 3,
                  parent="canvas")
    dpg.draw_line(p1, p2, color=(255, 255, 255, 235) if major else (215, 225, 245, 150),
                  thickness=1, parent="canvas")


def draw_grid_label(pos, text):
    """带深色底衬的坐标文字。"""
    x, y = pos
    w = 9 * len(text) + 6
    dpg.draw_rectangle((x - 2, y - 2), (x + w, y + 17),
                       fill=(10, 12, 18, 190), parent="canvas")
    dpg.draw_text((x, y), text, color=(255, 255, 255, 240), size=13, parent="canvas")


def draw_projected_ring(points3, front_color, back_color, thickness=1):
    """按当前视图可见性给球面网格分段着色：可见半区亮，背面暗。"""
    for (x1, y1, d1), (x2, y2, d2) in zip(points3, points3[1:]):
        col = front_color if (d1 + d2) >= 0 else back_color
        dpg.draw_line((x1, y1), (x2, y2), color=col, thickness=thickness,
                      parent="canvas")


def draw_sources_common():
    """在当前视图上画声源标记；轴测图只把当前可见半球的声源作为可编辑标记。"""
    visible, hidden = 0, 0
    for i, src in enumerate(project.sources):
        az, el, _ = _sample(src)
        px, py, depth = azel_to_screen(az, el) if view_mode == VIEW_SPATIAL else (
            *sphere_to_pixel(az, el, CANVAS_W, CANVAS_H), 1.0)
        x = max(8, min(CANVAS_W - 8, px))
        y = max(8, min(CANVAS_H - 8, py))
        if view_mode == VIEW_SPATIAL and depth <= 0:
            # 当前视图背面的声源：只留一个极淡的小点，提示"切半区可编辑"
            dpg.draw_circle((x, y), 3, color=(150, 150, 170, 80),
                            fill=(150, 150, 170, 40), parent="canvas")
            hidden += 1
            continue
        visible += 1
        col = (255, 90, 90, 255) if i == selected_source else (90, 220, 255, 255)
        if src.kind == "bed":
            col = (200, 160, 255, 255) if i != selected_source else (255, 200, 90, 255)
        dpg.draw_circle((x, y), 8, color=col, fill=(*col[:3], 60), thickness=2,
                        parent="canvas")
        # 标签加深色底衬，避免与网格/底图混在一起
        lw = 9 * len(src.name) + 6
        dpg.draw_rectangle((x + 8, y - 10), (x + lw + 10, y + 7),
                           fill=(10, 12, 18, 170), parent="canvas")
        dpg.draw_text((x + 10, y - 8), src.name, color=(255, 255, 255, 255),
                      size=14, parent="canvas")
        if src.kind == "bed":
            r = max(14, src.spread / 180 * SPHERE_R) if view_mode == VIEW_SPATIAL \
                else max(12, src.spread / 360 * CANVAS_W)
            dpg.draw_circle((x, y), r, color=(200, 160, 255, 100),
                            thickness=1, parent="canvas")
    if view_mode == VIEW_SPATIAL:
        info = f"当前可见 {visible} 个声源；另一侧 {hidden} 个（切换半区查看）"
        dpg.draw_text((12, CANVAS_H - 22), info, color=(180, 195, 215, 230),
                      size=13, parent="canvas")


def draw_spatial_view():
    """3D 空间轴测图：球体轮廓 + 经纬网 + 六向标注 + 当前半球声源。"""
    front = sphere_side == "front"
    outline = (120, 205, 255, 230) if front else (255, 180, 110, 230)
    grid_front = (150, 195, 240, 170) if front else (245, 190, 130, 170)
    grid_back = (110, 125, 150, 55)
    # 球体轮廓（颜色随半球变化，一眼可辨）
    dpg.draw_circle((SPHERE_CX, SPHERE_CY), SPHERE_R,
                    color=outline, thickness=2, parent="canvas")
    # 赤道与纬线
    draw_projected_ring([azel_to_screen(az, 0) for az in range(-180, 181, 4)],
                        grid_front, grid_back)
    for lat in (-45, 45):
        draw_projected_ring([azel_to_screen(az, lat) for az in range(-180, 181, 4)],
                            (grid_front[0], grid_front[1], grid_front[2], 90), grid_back)
    for az in (0, 90):
        draw_projected_ring([azel_to_screen(az, el) for el in range(-90, 91, 3)],
                            (grid_front[0], grid_front[1], grid_front[2], 90), grid_back)
    # 听者中心点
    dpg.draw_circle((SPHERE_CX, SPHERE_CY), 4, color=(120, 255, 140, 255),
                    fill=(120, 255, 140, 255), parent="canvas")
    dpg.draw_text((SPHERE_CX + 8, SPHERE_CY + 4), "听者", color=(160, 255, 180, 255),
                  size=12, parent="canvas")
    # 半区提示 + 球内水印
    side_txt = "编辑：前半球（正前 ±90°）" if front else "编辑：后半球（±90°~180°）"
    dpg.draw_text((12, 8), side_txt,
                  color=(140, 215, 255, 255) if front else (255, 185, 110, 255),
                  size=14, parent="canvas")
    mark = "前  FRONT" if front else "后  BACK"
    dpg.draw_text((SPHERE_CX - 52, SPHERE_CY + 55), mark,
                  color=(140, 215, 255, 70) if front else (255, 185, 110, 70),
                  size=24, parent="canvas")
    # 六向标注：用当前视图投影，随球体旋转
    for label, az, el in (
        ("前 0°", 0, 0), ("后 180°", 180, 0),
        ("左 90°", 90, 0), ("右 -90°", -90, 0),
        ("上 +90°", 0, 90), ("下 -90°", 0, -90),
    ):
        px, py, depth = azel_to_screen(az, el)
        dx, dy = px - SPHERE_CX, py - SPHERE_CY
        n = math.hypot(dx, dy) or 1.0
        lx, ly = px + dx / n * 20 - 14, py + dy / n * 20 - 8
        col = (235, 240, 250, 255) if depth > 0 else (150, 160, 180, 150)
        dpg.draw_text((lx, ly), label, color=col, size=13, parent="canvas")
    draw_sources_common()


def draw_equirect_view():
    dpg.draw_rectangle((0, 0), (CANVAS_W, CANVAS_H), fill=(24, 26, 32, 255),
                       parent="canvas")
    if show_frame and frame_image is not None:
        try:
            dpg.draw_image("frame_tex", pmin=(0, 0), pmax=(CANVAS_W, CANVAS_H),
                           parent="canvas")
        except Exception:
            pass
    for deg in range(-180, 181, 30):
        x = (deg + 180) / 360 * CANVAS_W
        major = deg % 90 == 0
        draw_grid_line((x, 0), (x, CANVAS_H), major)
        if major:
            draw_grid_label((x + 3, 3), f"{deg}°")
    for deg in range(-60, 91, 30):
        y = (90 - deg) / 180 * CANVAS_H
        major = deg == 0
        draw_grid_line((0, y), (CANVAS_W, y), major)
        draw_grid_label((3, y + 2), f"{deg}°")
    draw_sources_common()


def draw_canvas():
    if not dpg.does_item_exist("canvas"):
        return
    dpg.delete_item("canvas", children_only=True)
    if view_mode == VIEW_SPATIAL:
        draw_spatial_view()
    else:
        draw_equirect_view()


def _sample(src: Source):
    from core.project import sample_source
    return sample_source(src, playhead)


def draw_timeline():
    if not dpg.does_item_exist("timeline"):
        return
    dpg.delete_item("timeline", children_only=True)
    dur = project.duration or 10.0
    dpg.draw_rectangle((0, 0), (TIMELINE_W, TIMELINE_H), color=(60, 60, 70, 255),
                       fill=(35, 35, 45, 255), parent="timeline")
    # 秒刻度
    step = dur / 10 if dur > 0 else 1.0
    for i in range(11):
        x = i / 10 * TIMELINE_W
        dpg.draw_line((x, 0), (x, TIMELINE_H), color=(100, 100, 120, 120), thickness=1, parent="timeline")
        dpg.draw_text((x + 2, TIMELINE_H - 16), f"{i * step:.1f}s",
                      color=(180, 180, 190, 255), size=11, parent="timeline")
    for i, src in enumerate(project.sources):
        y0 = 8 + i * 16
        if y0 > TIMELINE_H - 20:
            break
        col = (90, 200, 255, 255) if i == selected_source else (120, 120, 140, 255)
        x0 = src.start / dur * TIMELINE_W
        x1 = (src.end if src.end > 0 else dur) / dur * TIMELINE_W
        dpg.draw_rectangle((x0, y0), (x1, y0 + 10), color=col, fill=(*col[:3], 60), parent="timeline")
        for j, k in enumerate(src.sorted_keys()):
            kx = k.t / dur * TIMELINE_W
            kcol = (255, 200, 70, 255) if (i == selected_source and j == selected_key) else (255, 120, 120, 255)
            dpg.draw_circle((kx, y0 + 5), 4, color=kcol, fill=kcol, parent="timeline")
    px = playhead / dur * TIMELINE_W
    dpg.draw_line((px, 0), (px, TIMELINE_H), color=(120, 255, 140, 255), thickness=2, parent="timeline")


def redraw():
    draw_canvas()
    draw_timeline()


source_labels: list[str] = []
key_labels: list[str] = []


def kind_label(kind: str) -> str:
    return KIND_BED if kind == "bed" else KIND_POINT


def refresh_source_list():
    """DPG 2.x 的 listbox 用 items= 参数填内容，不支持 add_selectable 子项。"""
    global source_labels
    if not dpg.does_item_exist("src_list"):
        return
    source_labels = [f"{i + 1}. {s.name}  [{kind_label(s.kind)}]" for i, s in enumerate(project.sources)]
    dpg.configure_item("src_list", items=source_labels)
    if selected_source is not None and selected_source < len(source_labels):
        dpg.set_value("src_list", source_labels[selected_source])
    draw_canvas()


def refresh_params():
    if selected_source is None or selected_source >= len(project.sources):
        return
    src = project.sources[selected_source]
    vals = {
        "p_name": src.name, "p_path": src.audio_path, "p_gain": src.gain,
        "p_az": src.az, "p_el": src.el, "p_start": src.start, "p_end": src.end,
        "p_spread": src.spread,
    }
    for tag, v in vals.items():
        if dpg.does_item_exist(tag):
            dpg.set_value(tag, v)
    # combo 必须用字符串项赋值，传数字会被转成 "1" 导致显示异常
    if dpg.does_item_exist("p_kind"):
        dpg.set_value("p_kind", kind_label(src.kind))
    refresh_key_list()


def refresh_key_list():
    global key_labels
    if not dpg.does_item_exist("key_list"):
        return
    key_labels = []
    if selected_source is not None and selected_source < len(project.sources):
        src = project.sources[selected_source]
        key_labels = [f"t={k.t:.2f}s  方位 {k.az:.0f}°  仰角 {k.el:.0f}°  音量 {k.gain:.2f}"
                      for k in src.sorted_keys()]
    dpg.configure_item("key_list", items=key_labels)
    if selected_key is not None and selected_key < len(key_labels):
        dpg.set_value("key_list", key_labels[selected_key])
    redraw()


def on_select_source(sender, app_data, user_data):
    global selected_source, selected_key
    if isinstance(app_data, str) and app_data in source_labels:
        selected_source = source_labels.index(app_data)
        selected_key = None
        refresh_params()
        redraw()


def on_select_key(sender, app_data, user_data):
    global selected_key
    if isinstance(app_data, str) and app_data in key_labels:
        selected_key = key_labels.index(app_data)
        if selected_source is not None and selected_source < len(project.sources):
            keys = project.sources[selected_source].sorted_keys()
            if 0 <= selected_key < len(keys):
                k = keys[selected_key]
                for tag, v in {"k_t": k.t, "k_az": k.az, "k_el": k.el, "k_gain": k.gain}.items():
                    if dpg.does_item_exist(tag):
                        dpg.set_value(tag, v)
        refresh_key_list()


# ---------- 文件对话框回调 ----------
def on_video_selected(sender, app_data, user_data):
    paths = dialog_paths(app_data)
    if paths:
        load_video(paths[0])


def on_save_selected(sender, app_data, user_data):
    paths = dialog_paths(app_data)
    if paths:
        project.save(paths[0])
        log(f"工程已保存：{paths[0]}")


def on_load_selected(sender, app_data, user_data):
    paths = dialog_paths(app_data)
    if paths:
        load_project(paths[0])


def on_source_selected(sender, app_data, user_data):
    for p in dialog_paths(app_data):
        add_source(p)


# ---------- 菜单回调 ----------
def cb_open_video(sender, app_data, user_data):
    show_file_dialog("dlg_video")


def load_video(p):
    if not p:
        return
    project.video_path = str(p)
    project.duration = probe_duration(project.video_path)
    log(f"视频：{p}  时长 {project.duration:.2f}s")
    global frame_image
    from core.detect import extract_frame
    from PIL import Image
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "frame.png"
        if extract_frame(project.video_path, f, 0):
            frame_image = Image.open(f).convert("RGBA")
            make_frame_texture()
            log(f"已载入全景帧 {frame_image.size}（已压暗至 {frame_brightness}% 亮度，可在下方调节）")
        else:
            log("抽帧失败，请检查视频路径")
    redraw()


def cb_new_project(sender, app_data, user_data):
    global project, selected_source, selected_key
    project = Project()
    selected_source = None
    selected_key = None
    refresh_source_list()
    redraw()
    log("已新建工程")


def cb_save_project(sender, app_data, user_data):
    show_file_dialog("dlg_save")


def cb_load_project(sender, app_data, user_data):
    show_file_dialog("dlg_load")


def load_project(p):
    if not p:
        return
    global project, selected_source, selected_key
    try:
        project = Project.load(p)
        selected_source = 0 if project.sources else None
        selected_key = None
        refresh_source_list()
        refresh_params()
        redraw()
        log(f"工程已载入：{p}，{len(project.sources)} 个声源")
    except Exception as e:
        log(f"载入失败：{e}")


def cb_add_source(sender, app_data, user_data):
    show_file_dialog("dlg_source")


def add_source(p):
    if not p:
        return
    name = Path(p).stem
    src = Source(name=name, audio_path=p)
    duration = probe_duration(p)
    if duration > 0:
        src.end = duration
    project.sources.append(src)
    global selected_source, selected_key
    selected_source = len(project.sources) - 1
    selected_key = None
    refresh_source_list()
    refresh_params()
    redraw()
    log(f"添加声源：{name}（{duration:.2f}s）")


def cb_remove_source(sender, app_data, user_data):
    global selected_source, selected_key
    if selected_source is None or not project.sources:
        return
    name = project.sources[selected_source].name
    project.sources.pop(selected_source)
    selected_source = None if not project.sources else min(selected_source, len(project.sources) - 1)
    selected_key = None
    refresh_source_list()
    refresh_params()
    redraw()
    log(f"已删除声源：{name}")


def cb_ai_prelocate(sender, app_data, user_data):
    if not project.video_path:
        log("请先打开视频")
        return
    log("AI 预定位中（首次运行会加载模型）…")
    def worker():
        try:
            res = prelocate(project.video_path, seek=playhead)
            dets = res["detections"]
            if not dets:
                log("未检测到鸟/猫/狗。可稍后把播放头移到有声源的时间再试。")
                return
            for d in dets:
                src = Source(name=f"{d['name']} ({d['conf']:.2f})", kind="point",
                             az=d["az"], el=d["el"])
                project.sources.append(src)
            log(f"AI 预定位完成，添加 {len(dets)} 个候选声源：{[(d['name'], d['az'], d['el']) for d in dets]}")
            refresh_source_list()
            redraw()
        except Exception as e:
            log(f"AI 预定位失败：{e}")
    threading.Thread(target=worker, daemon=True).start()


def _set_render(phase=None, pct=None, detail=None):
    if phase is not None:
        render_state["phase"] = phase
    if pct is not None:
        render_state["pct"] = pct
    if detail is not None:
        render_state["detail"] = detail


def cb_render(sender, app_data, user_data):
    if render_state["running"]:
        log("合成正在进行中，请等待完成")
        return
    if not project.video_path or not Path(project.video_path).is_file():
        log("请先打开视频")
        return
    if not project.sources:
        log("请先添加至少一个声源")
        return

    out = Path(project.video_path).with_name(Path(project.video_path).stem + "_SPATIAL_AMBIX_4.mp4")
    wav = out.with_suffix(".ambisonic.wav")
    render_state.update(running=True, phase="准备中", pct=0.0, detail="",
                        result=None, error=None,
                        _result_shown=False, _error_shown=False, out=str(out))
    log("=" * 50)
    log(f"开始合成，目标文件：{out}")
    log(f"（输出目录：{out.parent}）")

    def worker():
        try:
            _set_render("编码 Ambisonics 声场", 0.02, f"{len(project.sources)} 个声源")
            log("步骤 1/2：正在编码 Ambisonics 声场…")
            info = encode_project(project, wav)
            log(f"  编码完成：{info['channels']}ch / {info['sample_rate']}Hz / "
                f"{info['duration']:.2f}s，源 {len(info['sources'])} 个")
            skipped = [s["name"] for s in info["sources"] if s.get("status") != "ok"]
            if skipped:
                log(f"  警告：以下声源文件不存在已跳过：{skipped}")

            _set_render("封装音画并注入元数据", 0.35, "大文件需要一些时间")
            log(f"步骤 2/2：正在封装音画并注入空间元数据 → {out.name}")
            def mux_progress(frac, detail):
                _set_render("封装音画并注入元数据", 0.35 + 0.60 * frac, detail)
            res = mux(project.video_path, wav, out, container="mp4", codec="aac",
                      inject=True, progress=mux_progress,
                      total_duration=info["duration"])

            _set_render("完成", 1.0, "")
            size_mb = res["size"] / 1048576
            log(f"合成完成：{out}")
            log(f"  大小 {size_mb:.1f} MB，时长 {res['duration']:.2f}s，"
                f"元数据 {res.get('metadata')}")
            render_state["result"] = {
                "out": str(out), "size": size_mb,
                "duration": res["duration"], "metadata": res.get("metadata"),
            }
            try:
                wav.unlink()
            except Exception:
                pass
        except Exception as e:
            log(f"合成失败：{e}")
            log(traceback.format_exc()[-600:])
            render_state["error"] = f"{e}"
        finally:
            render_state["running"] = False
    threading.Thread(target=worker, daemon=True).start()


# ---------- 画布交互 ----------
def canvas_pos_to_sphere():
    p = dpg.get_mouse_pos(local=False)
    rect = dpg.get_item_rect_min("canvas")
    x = p[0] - rect[0]
    y = p[1] - rect[1]
    if not (0 <= x <= CANVAS_W and 0 <= y <= CANVAS_H):
        return None
    if view_mode == VIEW_SPATIAL:
        azel = screen_to_azel(x, y, side=sphere_side)
        if azel is None:
            return None
        return azel, (x, y)
    return pixel_to_sphere(x, y, CANVAS_W, CANVAS_H), (x, y)


def on_canvas_click(sender, app_data):
    global dragging_source
    hit = canvas_pos_to_sphere()
    if hit is None:
        return
    (az, el), (x, y) = hit
    # 优先命中已有标记
    if selected_source is not None and selected_source < len(project.sources):
        src = project.sources[selected_source]
        az_s, el_s, _ = _sample(src)
        if view_mode == VIEW_SPATIAL and azel_to_screen(az_s, el_s)[2] <= 0:
            pass   # 选中的声源在另一侧，不可拖动
        else:
            sx, sy = source_canvas_pos(az_s, el_s)
            if (x - sx) ** 2 + (y - sy) ** 2 < 400:
                dragging_source = selected_source
                return
    if selected_source is None or selected_source >= len(project.sources):
        return
    src = project.sources[selected_source]
    if selected_key is not None and selected_key < len(src.keyframes):
        # 更新选中关键帧
        keys = src.sorted_keys()
        k = keys[selected_key]
        k.az, k.el = az, el
        log(f"关键帧 t={k.t:.2f}s → 方位 {az:.1f}° 仰角 {el:.1f}°")
    else:
        src.az, src.el = az, el
        log(f"{src.name} → 方位 {az:.1f}° 仰角 {el:.1f}°")
    refresh_params()
    redraw()


def on_canvas_drag(sender, app_data):
    if dragging_source is None or dragging_source >= len(project.sources):
        return
    hit = canvas_pos_to_sphere()
    if hit is None:
        return
    (az, el), _ = hit
    src = project.sources[dragging_source]
    if selected_key is not None and selected_key < len(src.keyframes):
        keys = src.sorted_keys()
        keys[selected_key].az, keys[selected_key].el = az, el
    else:
        src.az, src.el = az, el
    refresh_params()
    redraw()


def on_canvas_release(sender, app_data):
    global dragging_source
    dragging_source = None


def on_timeline_click(sender, app_data):
    global playhead, selected_key
    p = dpg.get_mouse_pos(local=False)
    rect = dpg.get_item_rect_min("timeline")
    x = p[0] - rect[0]
    if not (0 <= x <= TIMELINE_W):
        return
    dur = project.duration or 10.0
    t = x / TIMELINE_W * dur
    playhead = t
    if dpg.does_item_exist("head_slider"):
        dpg.set_value("head_slider", t)
    # 命中已有关键帧则选中，否则在选中源上新增关键帧
    if selected_source is not None and selected_source < len(project.sources):
        src = project.sources[selected_source]
        hit = None
        for j, k in enumerate(src.sorted_keys()):
            kx = k.t / dur * TIMELINE_W
            if abs(kx - x) < 8:
                hit = j
                break
        if hit is not None:
            selected_key = hit
            refresh_key_list()
            k = src.sorted_keys()[hit]
            for tag, v in {"k_t": k.t, "k_az": k.az, "k_el": k.el, "k_gain": k.gain}.items():
                if dpg.does_item_exist(tag):
                    dpg.set_value(tag, v)
            return
        az, el, gain = _sample(src)
        src.keyframes.append(Keyframe(t=round(t, 2), az=az, el=el, gain=gain))
        selected_key = len(src.sorted_keys()) - 1
        refresh_key_list()
        log(f"{src.name} 在 {t:.2f}s 添加关键帧")
    redraw()


def cb_slider(sender, app_data):
    global playhead
    playhead = app_data
    redraw()


def cb_view_changed(sender, app_data, user_data):
    global view_mode
    view_mode = app_data
    hint = ("空间轴测图：切换半区会把球体转到该侧，只显示该侧声源；在球面上点击/拖拽定位。"
            if view_mode == VIEW_SPATIAL else
            "全景展开图：点击/拖拽标记定位；方位 0°=正前，90°=左。底图可在下方调暗或隐藏。")
    if dpg.does_item_exist("canvas_hint"):
        dpg.set_value("canvas_hint", hint)
    if dpg.does_item_exist("side_radio"):
        dpg.configure_item("side_radio", show=(view_mode == VIEW_SPATIAL))
    redraw()
    log(f"视图已切换：{view_mode}")


def cb_side_changed(sender, app_data, user_data):
    global sphere_side
    sphere_side = "front" if "前" in app_data else "back"
    redraw()
    log("视角已转到" + ("前半球（正前 ±90°）" if sphere_side == "front"
                  else "后半球（±90°~180°）"))


def cb_show_frame(sender, app_data, user_data):
    global show_frame
    show_frame = bool(app_data)
    redraw()


def cb_brightness(sender, app_data, user_data):
    global frame_brightness
    frame_brightness = int(round(app_data))
    if frame_image is not None:
        make_frame_texture()
    redraw()


# ---------- 参数改动回调 ----------
def on_kind_changed(sender, value, user_data):
    """类型下拉：按字符串项判断，不再用 int() 强转。"""
    if selected_source is None or selected_source >= len(project.sources):
        return
    src = project.sources[selected_source]
    src.kind = "bed" if value == KIND_BED else "point"
    refresh_source_list()
    redraw()


def make_param_callback(field: str, cast=float):
    def cb(sender, value, user_data):
        if selected_source is None or selected_source >= len(project.sources):
            return
        src = project.sources[selected_source]
        if field == "name":
            src.name = str(value)
            refresh_source_list()
        elif field == "path":
            src.audio_path = str(value)
        else:
            v = cast(value)
            setattr(src, field, v)
        redraw()
    return cb


def make_key_callback(field: str):
    def cb(sender, value, user_data):
        if selected_source is None or selected_key is None:
            return
        src = project.sources[selected_source]
        keys = src.sorted_keys()
        if 0 <= selected_key < len(keys):
            setattr(keys[selected_key], field, float(value))
            refresh_key_list()
    return cb


def cb_del_key(sender, app_data, user_data):
    global selected_key
    if selected_source is None or selected_key is None:
        return
    src = project.sources[selected_source]
    keys = src.sorted_keys()
    if 0 <= selected_key < len(keys):
        src.keyframes.remove(keys[selected_key])
        selected_key = None
        refresh_key_list()
        log("关键帧已删除")


# ---------- 构建界面 ----------
def resource_path(name: str) -> Path:
    """兼容 PyInstaller 打包后的资源路径。"""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / name if base else Path(__file__).resolve().parent / name


def build_ui():
    dpg.create_context()
    # 中文字体：优先项目内自带字体，回到系统字体
    font_file = resource_path("assets/simhei.ttf")
    if not font_file.is_file():
        font_file = Path("C:/Windows/Fonts/simhei.ttf")
    if font_file.is_file():
        try:
            with dpg.font_registry():
                font = dpg.add_font(str(font_file), 18)
            dpg.bind_font(font)
        except Exception as e:
            print("字体加载失败：", e)
    with dpg.texture_registry(tag="tex_registry"):
        pass
    # 文件对话框（DPG 内置，无外部依赖）
    home = str(Path.home())
    with dpg.file_dialog(label="选择 360 视频", show=False, tag="dlg_video",
                         callback=on_video_selected, width=750, height=480,
                         default_path=home, min_size=(500, 300)):
        dpg.add_file_extension(".mp4", color=(0, 200, 255, 255))
        dpg.add_file_extension(".mov", color=(0, 200, 255, 255))
        dpg.add_file_extension(".mkv", color=(0, 200, 255, 255))
        dpg.add_file_extension(".*")
    with dpg.file_dialog(label="选择声音素材（可多选）", show=False, tag="dlg_source",
                         callback=on_source_selected, width=750, height=480,
                         default_path=home, min_size=(500, 300)):
        dpg.add_file_extension(".wav", color=(255, 180, 80, 255))
        dpg.add_file_extension(".mp3", color=(255, 180, 80, 255))
        dpg.add_file_extension(".flac", color=(255, 180, 80, 255))
        dpg.add_file_extension(".ogg", color=(255, 180, 80, 255))
        dpg.add_file_extension(".*")
    with dpg.file_dialog(label="保存工程", show=False, tag="dlg_save",
                         callback=on_save_selected, width=700, height=460,
                         default_path=home, default_filename="project.spatial.json",
                         min_size=(500, 300)):
        dpg.add_file_extension(".json", color=(120, 220, 160, 255))
    with dpg.file_dialog(label="载入工程", show=False, tag="dlg_load",
                         callback=on_load_selected, width=700, height=460,
                         default_path=home, min_size=(500, 300)):
        dpg.add_file_extension(".json", color=(120, 220, 160, 255))
    dpg.create_viewport(title=APP_TITLE, width=1440, height=960, resizable=True)
    # 应用图标：方形画布等比内缩，避免标志被上下压扁
    icon_file = resource_path("assets/appicon.ico")
    if icon_file.is_file():
        try:
            dpg.set_viewport_small_icon(str(icon_file))
            dpg.set_viewport_large_icon(str(icon_file))
        except Exception:
            pass
    dpg.setup_dearpygui()
    if True:
        with dpg.window(tag="main", label=APP_TITLE, width=1440, height=960):
            with dpg.menu_bar():
                with dpg.menu(label="文件"):
                    dpg.add_menu_item(label="打开 360 视频", callback=cb_open_video)
                    dpg.add_menu_item(label="新建工程", callback=cb_new_project)
                    dpg.add_menu_item(label="保存工程 (JSON)", callback=cb_save_project)
                    dpg.add_menu_item(label="载入工程 (JSON)", callback=cb_load_project)
                with dpg.menu(label="工具"):
                    dpg.add_menu_item(label="添加声音素材…", callback=cb_add_source)
                    dpg.add_menu_item(label="AI 预定位（鸟/猫/狗）", callback=cb_ai_prelocate)
                    dpg.add_menu_item(label="合成导出 MP4", callback=cb_render)
            dpg.add_text("① 打开全景视频 → ② 添加声音素材 → ③ 在画面上定位、调轨迹 → ④ 合成导出")
            with dpg.group(horizontal=True):
                # 左侧：画布 + 时间轴
                with add_child(width=CANVAS_W + 20, height=CANVAS_H + TIMELINE_H + 140):
                    with dpg.group(horizontal=True):
                        dpg.add_text("定位视图：")
                        dpg.add_radio_button(items=[VIEW_EQUIRECT, VIEW_SPATIAL],
                                             default_value=VIEW_EQUIRECT,
                                             callback=cb_view_changed, horizontal=True)
                        dpg.add_text("半区：")
                        dpg.add_radio_button(items=["前半球", "后半球"], default_value="前半球",
                                             callback=cb_side_changed, horizontal=True,
                                             tag="side_radio", show=False)
                    dpg.add_text("全景展开图：点击/拖拽标记定位；方位 0°=正前，90°=左。底图可在下方调暗或隐藏。",
                                 tag="canvas_hint")
                    with dpg.group(horizontal=True):
                        dpg.add_checkbox(label="显示视频底图", tag="show_frame_cb",
                                         default_value=True, callback=cb_show_frame)
                        dpg.add_slider_int(label="底图亮度 %", tag="frame_brightness",
                                           min_value=0, max_value=100, default_value=30,
                                           width=280, callback=cb_brightness)
                    with dpg.drawlist(width=CANVAS_W, height=CANVAS_H, tag="canvas"):
                        pass
                    dpg.add_text("时间轴：点击空白处为选中声源添加关键帧；红点为关键帧")
                    with dpg.drawlist(width=TIMELINE_W, height=TIMELINE_H, tag="timeline"):
                        pass
                    dpg.add_slider_float(label="播放头 (s)", tag="head_slider", min_value=0.0,
                                         max_value=10.0, default_value=0.0, width=TIMELINE_W - 90,
                                         callback=cb_slider)
                # 右侧：参数面板
                with add_child(width=430, height=CANVAS_H + TIMELINE_H + 140):
                    dpg.add_text("声源列表")
                    dpg.add_listbox(tag="src_list", items=[], width=410, num_items=8,
                                    callback=on_select_source)
                    with dpg.group(horizontal=True):
                        dpg.add_button(label="＋ 添加素材", callback=cb_add_source, width=195)
                        dpg.add_button(label="－ 删除", callback=cb_remove_source, width=195)
                    dpg.add_separator()
                    dpg.add_text("声源参数")
                    dpg.add_input_text(label="名称", tag="p_name", width=300, callback=make_param_callback("name", str))
                    dpg.add_input_text(label="音频文件", tag="p_path", width=300, callback=make_param_callback("path", str))
                    dpg.add_combo(label="类型", tag="p_kind", items=KIND_ITEMS,
                                  default_value=KIND_POINT, width=300, callback=on_kind_changed)
                    dpg.add_slider_float(label="音量", tag="p_gain", min_value=0.0, max_value=3.0,
                                         default_value=1.0, width=300, callback=make_param_callback("gain"))
                    dpg.add_slider_float(label="方位角 °", tag="p_az", min_value=-180.0, max_value=180.0,
                                         default_value=0.0, width=300, callback=make_param_callback("az"))
                    dpg.add_slider_float(label="仰角 °", tag="p_el", min_value=-90.0, max_value=90.0,
                                         default_value=0.0, width=300, callback=make_param_callback("el"))
                    dpg.add_input_float(label="起始 (s)", tag="p_start", default_value=0.0, width=150,
                                        callback=make_param_callback("start"))
                    dpg.add_input_float(label="结束 (s, 0=全长)", tag="p_end", default_value=0.0, width=150,
                                        callback=make_param_callback("end"))
                    dpg.add_slider_float(label="扩散角 °(氛围床)", tag="p_spread", min_value=10.0,
                                         max_value=180.0, default_value=60.0, width=300,
                                         callback=make_param_callback("spread"))
                    dpg.add_separator()
                    dpg.add_text("关键帧（运动轨迹）")
                    dpg.add_listbox(tag="key_list", items=[], width=410, num_items=5,
                                    callback=on_select_key)
                    with dpg.group(horizontal=True):
                        dpg.add_input_float(label="t", tag="k_t", default_value=0.0, width=90,
                                            callback=make_key_callback("t"))
                        dpg.add_input_float(label="方位", tag="k_az", default_value=0.0, width=90,
                                            callback=make_key_callback("az"))
                        dpg.add_input_float(label="仰角", tag="k_el", default_value=0.0, width=90,
                                            callback=make_key_callback("el"))
                        dpg.add_input_float(label="音量", tag="k_gain", default_value=1.0, width=90,
                                            callback=make_key_callback("gain"))
                    dpg.add_button(label="删除选中关键帧", callback=cb_del_key, width=200)
            with dpg.group(horizontal=True):
                dpg.add_button(label="▶ 合成导出 MP4", callback=cb_render, width=180)
                dpg.add_progress_bar(tag="render_progress", default_value=0.0,
                                     width=560, show=False, overlay="")
                dpg.add_text(tag="render_status", default_value="", wrap=560)
            with dpg.collapsing_header(label="运行日志", default_open=True):
                dpg.add_input_text(tag="log", multiline=True, readonly=True, width=1380, height=170)
            with dpg.handler_registry():
                dpg.add_mouse_down_handler(callback=on_canvas_click, button=dpg.mvMouseButton_Left)
                dpg.add_mouse_drag_handler(callback=on_canvas_drag, button=dpg.mvMouseButton_Left)
                dpg.add_mouse_release_handler(callback=on_canvas_release, button=dpg.mvMouseButton_Left)
        dpg.set_primary_window("main", True)
        dpg.show_viewport()
        if os.environ.get("SAT_NO_REDRAW") != "1":
            redraw()
        # 每帧把 worker 线程的进度同步到 UI
        dpg.set_frame_callback(1, _frame_tick)
        log("就绪。AI 模型：" + ("已找到" if model_path().is_file() else "未找到，AI 预定位不可用"))
        dpg.start_dearpygui()
    dpg.destroy_context()


def _frame_tick():
    """主线程帧回调：同步进度并重新注册下一帧。"""
    try:
        ui_tick()
    except Exception:
        pass
    dpg.set_frame_callback(dpg.get_frame_count() + 1, _frame_tick)


if __name__ == "__main__":
    build_ui()
