"""ONNX Runtime loader and pure-numpy YOLO pre/post-processing helpers."""

from __future__ import annotations

import ast
import importlib
import json
import logging
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from inference.schema import (
    binary_mask_to_polygons,
    build_detection,
    build_prediction_result,
)
from loaders.base import BaseLoader
from registry.manager import imgsz_to_hw, normalize_imgsz

logger = logging.getLogger(__name__)


def letterbox_image(
    pil_image: Image.Image,
    target_size: tuple[int, int] | int = (640, 640),
    pad_value: int = 114,
) -> tuple[np.ndarray, float, tuple[float, float]]:
    """Resize with aspect ratio + symmetric padding into [1, 3, H, W] float32 [0, 1]."""
    if isinstance(target_size, int):
        target_h, target_w = target_size, target_size
    else:
        target_h, target_w = int(target_size[0]), int(target_size[1])

    rgb = pil_image.convert("RGB")
    orig_w, orig_h = rgb.size
    if orig_w <= 0 or orig_h <= 0:
        raise ValueError(f"Invalid image size: {rgb.size}")

    scale = min(target_w / orig_w, target_h / orig_h)
    new_w = max(1, int(round(orig_w * scale)))
    new_h = max(1, int(round(orig_h * scale)))

    resized = rgb.resize((new_w, new_h), Image.Resampling.BILINEAR)
    pad_w = (target_w - new_w) / 2.0
    pad_h = (target_h - new_h) / 2.0

    canvas = Image.new("RGB", (target_w, target_h), (pad_value, pad_value, pad_value))
    paste_x = int(round(pad_w - 0.1))
    paste_y = int(round(pad_h - 0.1))
    canvas.paste(resized, (paste_x, paste_y))

    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    chw = np.transpose(arr, (2, 0, 1))[None, ...]
    return np.ascontiguousarray(chw), float(scale), (float(paste_x), float(paste_y))


def unletterbox_xyxy(
    boxes: np.ndarray,
    scale: float,
    pad: tuple[float, float],
    orig_w: int,
    orig_h: int,
) -> np.ndarray:
    """Map xyxy boxes from letterboxed model input coordinates back to original pixels."""
    arr = np.asarray(boxes, dtype=np.float32).copy()
    if arr.size == 0:
        return arr.reshape(0, 4)
    pad_x, pad_y = pad
    arr[:, [0, 2]] = (arr[:, [0, 2]] - pad_x) / scale
    arr[:, [1, 3]] = (arr[:, [1, 3]] - pad_y) / scale
    arr[:, [0, 2]] = np.clip(arr[:, [0, 2]], 0.0, float(orig_w))
    arr[:, [1, 3]] = np.clip(arr[:, [1, 3]], 0.0, float(orig_h))
    return arr


def nms_numpy(
    boxes: np.ndarray,
    scores: np.ndarray,
    iou_threshold: float = 0.45,
) -> list[int]:
    """Pure-numpy Greedy Non-Maximum Suppression on xyxy boxes."""
    if len(boxes) == 0:
        return []

    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 2]
    y2 = boxes[:, 3]
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = np.argsort(scores)[::-1]

    keep: list[int] = []
    while order.size > 0:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[i], x1[rest])
        yy1 = np.maximum(y1[i], y1[rest])
        xx2 = np.minimum(x2[i], x2[rest])
        yy2 = np.minimum(y2[i], y2[rest])

        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[rest] - inter
        ious = np.where(union > 0.0, inter / union, 0.0)
        order = rest[ious <= iou_threshold]
    return keep


def _class_aware_nms(
    boxes: np.ndarray,
    scores: np.ndarray,
    class_ids: np.ndarray,
    iou_threshold: float,
) -> list[int]:
    if len(boxes) == 0:
        return []
    keep_all: list[int] = []
    for cls_id in np.unique(class_ids):
        idxs = np.where(class_ids == cls_id)[0]
        kept_local = nms_numpy(boxes[idxs], scores[idxs], iou_threshold=iou_threshold)
        keep_all.extend(int(idxs[k]) for k in kept_local)
    keep_all.sort(key=lambda idx: float(scores[idx]), reverse=True)
    return keep_all


def _xywh_to_xyxy(xywh: np.ndarray) -> np.ndarray:
    cx, cy, w, h = xywh[:, 0], xywh[:, 1], xywh[:, 2], xywh[:, 3]
    return np.stack([cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0], axis=1)


def _normalize_yolo_preds(raw: np.ndarray, expected_cols: int) -> np.ndarray:
    arr = np.asarray(raw, dtype=np.float32)
    if arr.ndim == 3 and arr.shape[0] == 1:
        arr = arr[0]
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D/3D YOLO output, got shape {raw.shape}")
    if arr.shape[1] == expected_cols:
        return arr
    if arr.shape[0] == expected_cols:
        return arr.T
    # Fallback: transpose when feature dim is smaller than anchor count
    if arr.shape[0] < arr.shape[1]:
        return arr.T
    return arr


def _resolve_label(labels: dict[str, str], class_id: int) -> str:
    return str(labels.get(str(class_id), labels.get(class_id, str(class_id))))  # type: ignore[arg-type]


def _maybe_scale_normalized_boxes(
    boxes: np.ndarray,
    input_size: tuple[int, int],
) -> np.ndarray:
    if boxes.size > 0 and float(np.max(np.abs(boxes))) <= 2.0:
        in_h, in_w = input_size
        scaled = boxes.copy()
        scaled[:, [0, 2]] *= float(in_w)
        scaled[:, [1, 3]] *= float(in_h)
        return scaled
    return boxes


def decode_yolo_det(
    output: np.ndarray,
    *,
    num_classes: int | None,
    conf_threshold: float,
    iou_threshold: float,
    input_size: tuple[int, int],
    scale: float,
    pad: tuple[float, float],
    orig_size: tuple[int, int],
    labels: dict[str, str],
) -> list[dict[str, Any]]:
    """Decode standard YOLO detection output ([1, 4+C, N] or [1, N, 4+C])."""
    expected_cols = (4 + num_classes) if num_classes else -1
    preds = _normalize_yolo_preds(output, expected_cols)
    if preds.shape[1] <= 4:
        return []

    raw_boxes = _maybe_scale_normalized_boxes(preds[:, :4], input_size)
    cls_scores = preds[:, 4:]
    class_ids = np.argmax(cls_scores, axis=1)
    scores = cls_scores[np.arange(len(cls_scores)), class_ids]

    mask = scores >= conf_threshold
    if not np.any(mask):
        return []

    boxes_xyxy = _xywh_to_xyxy(raw_boxes[mask])
    filt_scores = scores[mask]
    filt_cls = class_ids[mask]

    keep = _class_aware_nms(boxes_xyxy, filt_scores, filt_cls, iou_threshold)
    orig_w, orig_h = orig_size
    mapped = unletterbox_xyxy(boxes_xyxy[keep], scale, pad, orig_w, orig_h)

    detections: list[dict[str, Any]] = []
    for i, idx in enumerate(keep):
        cls_id = int(filt_cls[idx])
        det = build_detection(
            class_id=cls_id,
            class_name=_resolve_label(labels, cls_id),
            confidence=float(filt_scores[idx]),
            bbox=mapped[i],
            width=orig_w,
            height=orig_h,
        )
        if det is not None:
            detections.append(det)
    return detections


def decode_yolo_e2e(
    output: np.ndarray,
    *,
    conf_threshold: float,
    input_size: tuple[int, int],
    scale: float,
    pad: tuple[float, float],
    orig_size: tuple[int, int],
    labels: dict[str, str],
) -> list[dict[str, Any]]:
    """Decode NMS-free end-to-end YOLO output ([1, N, 6]: x1, y1, x2, y2, conf, cls)."""
    arr = np.asarray(output, dtype=np.float32)
    if arr.ndim == 3 and arr.shape[0] == 1:
        arr = arr[0]
    if arr.ndim != 2 or arr.shape[1] < 6:
        raise ValueError(f"Expected [N, 6+] e2e output, got shape {output.shape}")

    scores = arr[:, 4]
    mask = scores >= conf_threshold
    if not np.any(mask):
        return []

    filt = arr[mask]
    boxes = _maybe_scale_normalized_boxes(filt[:, :4], input_size)
    orig_w, orig_h = orig_size
    mapped = unletterbox_xyxy(boxes, scale, pad, orig_w, orig_h)

    detections: list[dict[str, Any]] = []
    for i in range(len(filt)):
        cls_id = int(round(float(filt[i, 5])))
        det = build_detection(
            class_id=cls_id,
            class_name=_resolve_label(labels, cls_id),
            confidence=float(filt[i, 4]),
            bbox=mapped[i],
            width=orig_w,
            height=orig_h,
        )
        if det is not None:
            detections.append(det)
    return detections


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -60.0, 60.0)))


def _decode_instance_masks(
    mask_coeffs: np.ndarray,
    proto: np.ndarray,
    boxes_orig: np.ndarray,
    *,
    input_size: tuple[int, int],
    scale: float,
    pad: tuple[float, float],
    orig_size: tuple[int, int],
    mask_threshold: float = 0.5,
) -> list[np.ndarray]:
    """Reconstruct full-resolution binary masks from prototype masks and coeffs."""
    proto_arr = np.asarray(proto, dtype=np.float32)
    if proto_arr.ndim == 4 and proto_arr.shape[0] == 1:
        proto_arr = proto_arr[0]
    if proto_arr.ndim != 3:
        raise ValueError(f"Expected 3D/4D proto tensor, got {proto.shape}")

    nm, mh, mw = proto_arr.shape
    in_h, in_w = input_size
    pad_x, pad_y = pad
    orig_w, orig_h = orig_size

    # Crop region of the unpadded image inside input_size, mapped to proto grid
    unpad_x1 = max(0, int(round(pad_x * mw / in_w)))
    unpad_y1 = max(0, int(round(pad_y * mh / in_h)))
    unpad_x2 = min(mw, int(round((in_w - pad_x) * mw / in_w)))
    unpad_y2 = min(mh, int(round((in_h - pad_y) * mh / in_h)))

    raw_masks = _sigmoid(mask_coeffs @ proto_arr.reshape(nm, -1)).reshape(-1, mh, mw)
    results: list[np.ndarray] = []

    for idx in range(raw_masks.shape[0]):
        m = raw_masks[idx]
        cropped = m[unpad_y1:unpad_y2, unpad_x1:unpad_x2]
        if cropped.size == 0:
            cropped = m
        pil_mask = Image.fromarray((cropped * 255.0).astype(np.uint8), mode="L")
        resized = pil_mask.resize((orig_w, orig_h), Image.Resampling.BILINEAR)
        bin_mask = (np.asarray(resized, dtype=np.uint8) >= int(mask_threshold * 255)).astype(
            np.uint8
        )
        # Clip mask outside instance bbox to suppress stray mask activations
        x1, y1, x2, y2 = boxes_orig[idx]
        bx1 = max(0, int(np.floor(x1)))
        by1 = max(0, int(np.floor(y1)))
        bx2 = min(orig_w, int(np.ceil(x2)))
        by2 = min(orig_h, int(np.ceil(y2)))
        clipped = np.zeros_like(bin_mask)
        if bx2 > bx1 and by2 > by1:
            clipped[by1:by2, bx1:bx2] = bin_mask[by1:by2, bx1:bx2]
        results.append(clipped)
    return results


def decode_yolo_seg(
    det_output: np.ndarray,
    proto_output: np.ndarray,
    *,
    num_classes: int | None,
    conf_threshold: float,
    iou_threshold: float,
    input_size: tuple[int, int],
    scale: float,
    pad: tuple[float, float],
    orig_size: tuple[int, int],
    labels: dict[str, str],
    mask_threshold: float = 0.5,
    polygon_epsilon: float = 1.0,
    e2e: bool = False,
) -> list[dict[str, Any]]:
    """Decode YOLO segmentation ONNX outputs (both standard and e2e)."""
    proto_arr = np.asarray(proto_output, dtype=np.float32)
    if proto_arr.ndim == 4 and proto_arr.shape[0] == 1:
        proto_arr = proto_arr[0]
    mask_dim = int(proto_arr.shape[0])
    orig_w, orig_h = orig_size

    if e2e:
        arr = np.asarray(det_output, dtype=np.float32)
        if arr.ndim == 3 and arr.shape[0] == 1:
            arr = arr[0]
        if arr.shape[1] < 6 + mask_dim:
            raise ValueError(f"Expected [N, 6+{mask_dim}] e2e seg output, got {det_output.shape}")
        mask = arr[:, 4] >= conf_threshold
        if not np.any(mask):
            return []
        filt = arr[mask]
        boxes = _maybe_scale_normalized_boxes(filt[:, :4], input_size)
        mapped = unletterbox_xyxy(boxes, scale, pad, orig_w, orig_h)
        scores = filt[:, 4]
        cls_ids = np.rint(filt[:, 5]).astype(int)
        coeffs = filt[:, 6 : 6 + mask_dim]
    else:
        expected_cols = (4 + num_classes + mask_dim) if num_classes else -1
        preds = _normalize_yolo_preds(det_output, expected_cols)
        if preds.shape[1] <= 4 + mask_dim:
            return []
        cls_cols = preds.shape[1] - 4 - mask_dim
        raw_boxes = _maybe_scale_normalized_boxes(preds[:, :4], input_size)
        cls_scores = preds[:, 4 : 4 + cls_cols]
        all_coeffs = preds[:, 4 + cls_cols :]

        class_ids = np.argmax(cls_scores, axis=1)
        all_scores = cls_scores[np.arange(len(cls_scores)), class_ids]
        mask = all_scores >= conf_threshold
        if not np.any(mask):
            return []

        boxes_xyxy = _xywh_to_xyxy(raw_boxes[mask])
        filt_scores = all_scores[mask]
        filt_cls = class_ids[mask]
        filt_coeffs = all_coeffs[mask]

        keep = _class_aware_nms(boxes_xyxy, filt_scores, filt_cls, iou_threshold)
        mapped = unletterbox_xyxy(boxes_xyxy[keep], scale, pad, orig_w, orig_h)
        scores = filt_scores[keep]
        cls_ids = filt_cls[keep]
        coeffs = filt_coeffs[keep]

    bin_masks = _decode_instance_masks(
        coeffs,
        proto_output,
        mapped,
        input_size=input_size,
        scale=scale,
        pad=pad,
        orig_size=orig_size,
        mask_threshold=mask_threshold,
    )

    detections: list[dict[str, Any]] = []
    for idx in range(len(mapped)):
        cls_id = int(cls_ids[idx])
        polygons = binary_mask_to_polygons(bin_masks[idx], epsilon=polygon_epsilon)
        det = build_detection(
            class_id=cls_id,
            class_name=_resolve_label(labels, cls_id),
            confidence=float(scores[idx]),
            bbox=mapped[idx],
            width=orig_w,
            height=orig_h,
            polygons=polygons or None,
            polygon_epsilon=polygon_epsilon,
        )
        if det is not None:
            detections.append(det)
    return detections


def _parse_embedded_names(raw: str) -> dict[str, str] | None:
    for parser in (json.loads, ast.literal_eval):
        try:
            parsed = parser(raw)
        except Exception:
            continue
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items()}
        if isinstance(parsed, list):
            return {str(i): str(v) for i, v in enumerate(parsed)}
    return None


def inspect_onnx_weights(weights_path: Path | str) -> dict[str, Any]:
    """Inspect ONNX inputs, outputs, and embedded Ultralytics metadata."""
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise RuntimeError(
            "onnxruntime is required to inspect ONNX models"
        ) from exc

    session = ort.InferenceSession(str(weights_path), providers=["CPUExecutionProvider"])
    inputs = [{"name": inp.name, "shape": inp.shape, "type": inp.type} for inp in session.get_inputs()]
    outputs = [{"name": out.name, "shape": out.shape, "type": out.type} for out in session.get_outputs()]
    meta_map = dict(session.get_modelmeta().custom_metadata_map or {})

    info: dict[str, Any] = {
        "inputs": inputs,
        "outputs": outputs,
        "metadata": meta_map,
    }
    if "names" in meta_map:
        parsed_names = _parse_embedded_names(meta_map["names"])
        if parsed_names is not None:
            info["labels"] = parsed_names
    if "task" in meta_map:
        info["task"] = {
            "detect": "detection",
            "segment": "segmentation",
            "pose": "pose",
            "classify": "classification",
        }.get(meta_map["task"], meta_map["task"])
    if "imgsz" in meta_map:
        try:
            parsed_sz = ast.literal_eval(meta_map["imgsz"])
            info["imgsz"] = normalize_imgsz(parsed_sz)
        except Exception:
            pass
    if "imgsz" not in info and inputs:
        in_shape = inputs[0].get("shape") or []
        if len(in_shape) == 4 and isinstance(in_shape[2], int) and isinstance(in_shape[3], int):
            if in_shape[2] >= 32 and in_shape[3] >= 32:
                info["imgsz"] = normalize_imgsz([in_shape[2], in_shape[3]])
    return info


def _select_providers(device: str | None, available: list[str]) -> list[Any]:
    if device is not None and str(device).strip().lower() == "cpu":
        return ["CPUExecutionProvider"]

    wants_cuda = False
    device_id = 0
    if device is not None:
        dev_str = str(device).strip().lower()
        if dev_str.startswith("cuda:"):
            wants_cuda = True
            device_id = int(dev_str.split(":", 1)[1])
        elif dev_str == "cuda":
            wants_cuda = True
        elif dev_str.isdigit():
            wants_cuda = True
            device_id = int(dev_str)
    elif "CUDAExecutionProvider" in available:
        wants_cuda = True

    if wants_cuda and "CUDAExecutionProvider" in available:
        return [("CUDAExecutionProvider", {"device_id": device_id}), "CPUExecutionProvider"]
    return ["CPUExecutionProvider"]


class OnnxLoader(BaseLoader):
    """ONNX Runtime loader supporting YOLO det/seg/e2e presets and custom plugins."""

    def __init__(
        self,
        model_info: dict[str, Any],
        models_dir: Path | str | None = None,
    ) -> None:
        super().__init__(model_info, models_dir=models_dir)
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise RuntimeError(
                "onnxruntime (or onnxruntime-gpu) is required to load ONNX models"
            ) from exc

        self._ort = ort
        self.loader_config = dict(model_info.get("loader_config") or {})
        self.preset = str(self.loader_config.get("preset", "yolo_det")).lower()
        self.plugin = None
        if self.preset == "custom":
            plugin_path = self.loader_config.get("plugin")
            if not plugin_path:
                raise ValueError("ONNX preset 'custom' requires loader_config['plugin']")
            self.plugin = importlib.import_module(str(plugin_path))

        defaults = self.resolve_params()
        available = ort.get_available_providers()
        providers = _select_providers(defaults.get("device"), available)
        logger.info(
            "Loading ONNX model '%s' from %s (preset=%s, providers=%s)",
            model_info["name"],
            self.weights_path,
            self.preset,
            providers,
        )
        self.session = ort.InferenceSession(str(self.weights_path), providers=providers)
        self.input_meta = self.session.get_inputs()[0]
        self.input_name = self.input_meta.name
        self.output_names = [o.name for o in self.session.get_outputs()]
        self._warned_static_shape = False
        logger.info(
            "ONNX model '%s' loaded (active_providers=%s, input=%s %s)",
            model_info["name"],
            self.session.get_providers(),
            self.input_name,
            self.input_meta.shape,
        )

    def _infer_input_hw(self, imgsz: int | list[int] | tuple[int, int]) -> tuple[int, int]:
        req_hw = imgsz_to_hw(imgsz)
        shape = self.input_meta.shape
        if len(shape) == 4 and isinstance(shape[2], int) and isinstance(shape[3], int):
            static_hw = (int(shape[2]), int(shape[3]))
            if static_hw != req_hw and not self._warned_static_shape:
                logger.warning(
                    "ONNX model '%s' has static input shape %s; using %s instead of configured imgsz=%s",
                    self.model_info["name"],
                    shape,
                    static_hw,
                    req_hw,
                )
                self._warned_static_shape = True
            return static_hw
        return req_hw

    def predict_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        filename: str | None = None,
        relative_path: str | None = None,
        conf: float | None = None,
        iou: float | None = None,
        imgsz: int | list[int] | tuple[int, int] | str | None = None,
        device: str | None = None,
        polygon_epsilon: float = 1.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        params = self.resolve_params(conf=conf, iou=iou, imgsz=imgsz, device=device)
        pil_img, default_name = self.load_pil_image(source)
        orig_w, orig_h = pil_img.size
        labels = dict(self.model_info.get("labels") or {})
        task = str(self.model_info.get("task", "detection"))
        input_hw = self._infer_input_hw(params["imgsz"])

        if self.preset == "custom":
            prep_out = self.plugin.preprocess(pil_img, imgsz=input_hw, config=self.loader_config)
            if isinstance(prep_out, dict):
                feed = prep_out
                meta = {}
            else:
                tensor, meta = prep_out
                feed = {self.input_name: tensor}
            outputs = self.session.run(self.output_names, feed)
            raw_dets = self.plugin.postprocess(
                outputs,
                orig_size=(orig_w, orig_h),
                conf=params["conf"],
                iou=params["iou"],
                labels=labels,
                meta=meta,
                config=self.loader_config,
            )
            detections = []
            for item in raw_dets:
                cls_id = int(item["class_id"])
                det = build_detection(
                    class_id=cls_id,
                    class_name=item.get("class_name", _resolve_label(labels, cls_id)),
                    confidence=float(item["confidence"]),
                    bbox=item.get("bbox"),
                    width=orig_w,
                    height=orig_h,
                    polygon=item.get("polygon"),
                    polygons=item.get("polygons"),
                    polygon_epsilon=polygon_epsilon,
                )
                if det is not None:
                    detections.append(det)
        else:
            tensor, scale, pad = letterbox_image(pil_img, input_hw)
            outputs = self.session.run(self.output_names, {self.input_name: tensor})
            num_classes = len(labels) if labels else None

            if self.preset == "yolo_det":
                detections = decode_yolo_det(
                    outputs[0],
                    num_classes=num_classes,
                    conf_threshold=params["conf"],
                    iou_threshold=params["iou"],
                    input_size=input_hw,
                    scale=scale,
                    pad=pad,
                    orig_size=(orig_w, orig_h),
                    labels=labels,
                )
            elif self.preset == "yolo_e2e":
                detections = decode_yolo_e2e(
                    outputs[0],
                    conf_threshold=params["conf"],
                    input_size=input_hw,
                    scale=scale,
                    pad=pad,
                    orig_size=(orig_w, orig_h),
                    labels=labels,
                )
            elif self.preset in ("yolo_seg", "yolo_e2e_seg"):
                if len(outputs) < 2:
                    raise ValueError(
                        f"YOLO segmentation ONNX expected >=2 outputs (det, proto), got {len(outputs)}"
                    )
                detections = decode_yolo_seg(
                    outputs[0],
                    outputs[1],
                    num_classes=num_classes,
                    conf_threshold=params["conf"],
                    iou_threshold=params["iou"],
                    input_size=input_hw,
                    scale=scale,
                    pad=pad,
                    orig_size=(orig_w, orig_h),
                    labels=labels,
                    mask_threshold=float(self.loader_config.get("mask_threshold", 0.5)),
                    polygon_epsilon=polygon_epsilon,
                    e2e=(self.preset == "yolo_e2e_seg"),
                )
            else:
                raise ValueError(f"Unknown ONNX preset: {self.preset}")

        return build_prediction_result(
            model_name=self.model_info["name"],
            task=task,
            filename=filename or default_name,
            width=orig_w,
            height=orig_h,
            detections=detections,
            relative_path=relative_path,
        )

    def close(self) -> None:
        self.session = None
