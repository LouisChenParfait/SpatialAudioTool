"""AI 预定位：YOLOv8n ONNX 检测全景帧中的鸟/猫/狗，换算为球面方位。"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

COCO_NAMES = {14: "鸟", 15: "猫", 16: "狗"}
MODEL_NAME = "yolov8n.onnx"


def model_path(base: str | Path | None = None) -> Path:
    base = Path(base) if base else Path(__file__).resolve().parent.parent / "assets"
    return base / MODEL_NAME


def extract_frame(video: str | Path, out_png: str | Path, seek: float = 0.0) -> bool:
    """用 ffmpeg 从视频抽取一帧。"""
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]
    if seek > 0:
        cmd += ["-ss", str(seek)]
    cmd += ["-i", str(video), "-frames:v", "1", str(out_png)]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        return Path(out_png).is_file()
    except Exception:
        return False


def letterbox(img: Image.Image, size: int = 640):
    w, h = img.size
    scale = min(size / w, size / h)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = img.convert("RGB").resize((nw, nh), Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", (size, size), (114, 114, 114))
    px, py = (size - nw) // 2, (size - nh) // 2
    canvas.paste(resized, (px, py))
    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    arr = np.ascontiguousarray(arr.transpose(2, 0, 1)[None, ...])
    return arr, scale, px, py


def nms(boxes: np.ndarray, scores: np.ndarray, threshold: float = 0.45) -> list[int]:
    if len(boxes) == 0:
        return []
    order = scores.argsort()[::-1]
    keep = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(boxes[i, 0], boxes[rest, 0])
        yy1 = np.maximum(boxes[i, 1], boxes[rest, 1])
        xx2 = np.minimum(boxes[i, 2], boxes[rest, 2])
        yy2 = np.minimum(boxes[i, 3], boxes[rest, 3])
        iw, ih = np.maximum(0, xx2 - xx1), np.maximum(0, yy2 - yy1)
        inter = iw * ih
        area_i = max(0.0, boxes[i, 2] - boxes[i, 0]) * max(0.0, boxes[i, 3] - boxes[i, 1])
        area_r = np.maximum(0, boxes[rest, 2] - boxes[rest, 0]) * np.maximum(0, boxes[rest, 3] - boxes[rest, 1])
        iou = inter / (area_i + area_r - inter + 1e-6)
        order = rest[iou <= threshold]
    return keep


def detect_image(img: Image.Image, session, conf_threshold: float = 0.25) -> list[dict]:
    """检测单帧，返回 [{'name','az','el','conf','bbox'}]。"""
    inp, scale, px, py = letterbox(img)
    input_name = session.get_inputs()[0].name
    outputs = session.run(None, {input_name: inp})
    pred = outputs[0]
    if pred.ndim == 3:
        pred = pred[0]
    pred = pred.T  # [N, 85]
    boxes_cxcywh = pred[:, :4]
    cls_scores = pred[:, 4:]
    cls_ids = cls_scores.argmax(axis=1)
    confs = cls_scores.max(axis=1)
    mask = (confs >= conf_threshold) & np.isin(cls_ids, list(COCO_NAMES))
    pred = pred[mask]
    if len(pred) == 0:
        return []
    boxes = pred[:, :4].copy()
    confs = pred[:, 4:].max(axis=1)
    cls_ids = pred[:, 4:].argmax(axis=1)
    # cxcywh -> xyxy（640 空间）
    xyxy = np.empty_like(boxes)
    xyxy[:, 0] = boxes[:, 0] - boxes[:, 2] / 2
    xyxy[:, 1] = boxes[:, 1] - boxes[:, 3] / 2
    xyxy[:, 2] = boxes[:, 0] + boxes[:, 2] / 2
    xyxy[:, 3] = boxes[:, 1] + boxes[:, 3] / 2
    keep = nms(xyxy, confs, 0.45)
    w, h = img.size
    results = []
    for i in keep:
        x1, y1, x2, y2 = xyxy[i]
        x1 = (x1 - px) / scale
        y1 = (y1 - py) / scale
        x2 = (x2 - px) / scale
        y2 = (y2 - py) / scale
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        az = cx / w * 360.0 - 180.0
        el = 90.0 - cy / h * 180.0
        results.append({
            "name": COCO_NAMES[int(cls_ids[i])],
            "az": round(float(az), 1),
            "el": round(float(el), 1),
            "conf": round(float(confs[i]), 3),
            "bbox": [round(float(v), 1) for v in (x1, y1, x2, y2)],
        })
    return results


def prelocate(video: str | Path, seek: float = 0.0,
              model: str | Path | None = None, conf: float = 0.25) -> dict:
    """完整预定位流程：抽帧 -> 推理 -> 返回候选。"""
    import onnxruntime as ort
    mp = Path(model) if model else model_path()
    if not mp.is_file():
        raise FileNotFoundError(f"找不到 AI 模型：{mp}")
    with tempfile.TemporaryDirectory() as td:
        frame = Path(td) / "frame.png"
        if not extract_frame(video, frame, seek):
            raise RuntimeError("视频抽帧失败，请检查视频路径与 ffmpeg")
        img = Image.open(frame)
        sess = ort.InferenceSession(str(mp), providers=["CPUExecutionProvider"])
        return {"frame_size": list(img.size), "detections": detect_image(img, sess, conf)}
