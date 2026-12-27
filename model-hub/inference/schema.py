"""Framework-neutral inference output schema (v1.0) and normalization helpers."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np

SCHEMA_VERSION = "1.0"
COORDINATE_FORMAT = "xyxy_absolute_pixels"


def clamp_bbox(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    width: int,
    height: int,
) -> dict[str, float] | None:
    """Clamp xyxy coordinates to image bounds; return None if degenerate."""
    if width <= 0 or height <= 0:
        return None
    left = max(0.0, min(float(x1), float(x2), float(width)))
    top = max(0.0, min(float(y1), float(y2), float(height)))
    right = min(float(width), max(float(x1), float(x2), 0.0))
    bottom = min(float(height), max(float(y1), float(y2), 0.0))

    if right <= left or bottom <= top:
        return None

    return {
        "x1": round(left, 3),
        "y1": round(top, 3),
        "x2": round(right, 3),
        "y2": round(bottom, 3),
    }


def clamp_polygon(
    points: Sequence[Sequence[float]],
    width: int,
    height: int,
) -> list[list[float]]:
    """Clamp polygon vertices to [0, width] x [0, height]."""
    clamped: list[list[float]] = []
    max_w = float(max(0, width))
    max_h = float(max(0, height))
    for pt in points:
        if len(pt) < 2:
            continue
        x = round(max(0.0, min(float(pt[0]), max_w)), 2)
        y = round(max(0.0, min(float(pt[1]), max_h)), 2)
        clamped.append([x, y])
    return clamped


def _point_line_distance(
    pt: Sequence[float],
    start: Sequence[float],
    end: Sequence[float],
) -> float:
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    if dx == 0.0 and dy == 0.0:
        return math.hypot(pt[0] - start[0], pt[1] - start[1])
    num = abs(dy * pt[0] - dx * pt[1] + end[0] * start[1] - end[1] * start[0])
    return num / math.hypot(dx, dy)


def _rdp(pts: list[list[float]], epsilon: float) -> list[list[float]]:
    if len(pts) < 3:
        return pts
    max_dist = -1.0
    index = 0
    start = pts[0]
    end = pts[-1]
    for i in range(1, len(pts) - 1):
        dist = _point_line_distance(pts[i], start, end)
        if dist > max_dist:
            max_dist = dist
            index = i
    if max_dist > epsilon:
        left = _rdp(pts[: index + 1], epsilon)
        right = _rdp(pts[index:], epsilon)
        return left[:-1] + right
    return [start, end]


def simplify_polygon(
    points: Sequence[Sequence[float]],
    epsilon: float = 1.0,
) -> list[list[float]]:
    """Simplify a polygon contour with Ramer-Douglas-Peucker while keeping >= 3 points."""
    pts = [[float(p[0]), float(p[1])] for p in points if len(p) >= 2]
    if len(pts) < 3 or epsilon <= 0.0:
        return pts

    # Split a closed loop at its farthest point from pts[0] so endpoints stay faithful.
    p0 = pts[0]
    split_idx = max(
        range(1, len(pts)),
        key=lambda idx: (pts[idx][0] - p0[0]) ** 2 + (pts[idx][1] - p0[1]) ** 2,
    )
    first_half = _rdp(pts[: split_idx + 1], epsilon)
    second_half = _rdp(pts[split_idx:] + [p0], epsilon)
    simplified = first_half[:-1] + second_half[:-1]

    if len(simplified) < 3:
        return pts
    return [[round(x, 2), round(y, 2)] for x, y in simplified]


def encode_binary_mask_rle(mask: np.ndarray) -> dict[str, Any]:
    """Encode a 2D boolean/binary mask into row-major uncompressed RLE."""
    arr = np.asarray(mask, dtype=np.uint8)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D mask, got shape {arr.shape}")
    height, width = arr.shape
    flat = (arr.reshape(-1) > 0).astype(np.uint8)
    total = flat.size
    if total == 0:
        return {"format": "rle_uncompressed", "width": int(width), "height": int(height), "counts": []}

    changes = np.flatnonzero(flat[1:] != flat[:-1]) + 1
    boundaries = np.concatenate(([0], changes, [total]))
    runs = np.diff(boundaries).tolist()
    if flat[0] == 1:
        runs = [0] + runs
    return {
        "format": "rle_uncompressed",
        "width": int(width),
        "height": int(height),
        "counts": [int(v) for v in runs],
    }


def decode_binary_mask_rle(rle: dict[str, Any]) -> np.ndarray:
    """Decode row-major uncompressed RLE back into a uint8 (0/1) 2D mask."""
    width = int(rle["width"])
    height = int(rle["height"])
    counts = rle["counts"]
    if width == 0 or height == 0:
        return np.zeros((height, width), dtype=np.uint8)
    flat = np.zeros(width * height, dtype=np.uint8)
    pos = 0
    val = 0
    for run in counts:
        run_int = int(run)
        if val == 1 and run_int > 0:
            flat[pos : pos + run_int] = 1
        pos += run_int
        val = 1 - val
    return flat.reshape((height, width))


def _strip_collinear_points(pts: list[list[float]]) -> list[list[float]]:
    if len(pts) < 3:
        return pts
    cleaned: list[list[float]] = []
    total = len(pts)
    for idx in range(total):
        prev_pt = pts[idx - 1]
        curr_pt = pts[idx]
        next_pt = pts[(idx + 1) % total]
        dx1 = curr_pt[0] - prev_pt[0]
        dy1 = curr_pt[1] - prev_pt[1]
        dx2 = next_pt[0] - curr_pt[0]
        dy2 = next_pt[1] - curr_pt[1]
        if dx1 * dy2 - dy1 * dx2 != 0.0:
            cleaned.append(curr_pt)
    return cleaned


def _extract_polygons_without_cv2(
    arr: np.ndarray,
    *,
    epsilon: float = 1.0,
    min_area: float = 4.0,
) -> list[list[list[float]]]:
    """Extract outer polygon contours from a 2D binary mask without OpenCV."""
    height, width = arr.shape
    ys, xs = np.nonzero(arr)
    if ys.size == 0:
        return []

    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def _add_edge(start: tuple[int, int], end: tuple[int, int]) -> None:
        edges.setdefault(start, []).append(end)

    for py, px in zip(ys.tolist(), xs.tolist()):
        if py == 0 or arr[py - 1, px] == 0:
            _add_edge((px, py), (px + 1, py))
        if px + 1 == width or arr[py, px + 1] == 0:
            _add_edge((px + 1, py), (px + 1, py + 1))
        if py + 1 == height or arr[py + 1, px] == 0:
            _add_edge((px + 1, py + 1), (px, py + 1))
        if px == 0 or arr[py, px - 1] == 0:
            _add_edge((px, py + 1), (px, py))

    def _pick_next_vertex(
        curr: tuple[int, int],
        prev_dir: tuple[int, int],
        candidates: list[tuple[int, int]],
    ) -> tuple[int, int]:
        if len(candidates) == 1:
            return candidates.pop()
        dx, dy = prev_dir
        preferred_dirs = ((-dy, dx), (dx, dy), (dy, -dx), (-dx, -dy))
        for pdir in preferred_dirs:
            for idx, nxt in enumerate(candidates):
                if (nxt[0] - curr[0], nxt[1] - curr[1]) == pdir:
                    return candidates.pop(idx)
        return candidates.pop()

    polygons_with_area: list[tuple[float, list[list[float]]]] = []
    start_nodes = sorted(edges.keys())
    for start in start_nodes:
        while edges.get(start):
            nxt = edges[start].pop()
            if not edges[start]:
                edges.pop(start, None)
            loop: list[tuple[int, int]] = [start]
            prev = start
            curr = nxt
            while curr != start:
                loop.append(curr)
                candidates = edges.get(curr)
                if not candidates:
                    break
                prev_dir = (curr[0] - prev[0], curr[1] - prev[1])
                nxt = _pick_next_vertex(curr, prev_dir, candidates)
                if not candidates:
                    edges.pop(curr, None)
                prev = curr
                curr = nxt
            if curr != start or len(loop) < 3:
                continue

            signed_area2 = 0.0
            n_loop = len(loop)
            for idx in range(n_loop):
                x1, y1 = loop[idx]
                x2, y2 = loop[(idx + 1) % n_loop]
                signed_area2 += x1 * y2 - x2 * y1
            area = 0.5 * signed_area2
            if area < min_area:
                continue

            pts = _strip_collinear_points([[float(x), float(y)] for x, y in loop])
            if len(pts) < 3:
                continue
            simplified = simplify_polygon(pts, epsilon=epsilon)
            if len(simplified) >= 3:
                polygons_with_area.append((area, simplified))

    polygons_with_area.sort(key=lambda item: item[0], reverse=True)
    return [pts for _, pts in polygons_with_area]


def binary_mask_to_polygons(
    mask: np.ndarray,
    *,
    epsilon: float = 1.0,
    min_area: float = 4.0,
) -> list[list[list[float]]]:
    """Extract external polygon contours from a 2D binary mask using OpenCV or pure-numpy fallback."""
    arr = (np.asarray(mask) > 0).astype(np.uint8)
    if arr.ndim != 2 or arr.size == 0:
        return []

    try:
        import cv2
    except ImportError:
        return _extract_polygons_without_cv2(arr, epsilon=epsilon, min_area=min_area)

    contours_info = cv2.findContours(arr, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = contours_info[0] if len(contours_info) == 2 else contours_info[1]

    polygons_with_area: list[tuple[float, list[list[float]]]] = []
    for contour in contours:
        if contour is None or len(contour) < 3:
            continue
        area = float(cv2.contourArea(contour))
        if area < min_area:
            continue
        raw_pts = contour.reshape(-1, 2).tolist()
        pts = simplify_polygon(raw_pts, epsilon=epsilon)
        if len(pts) >= 3:
            polygons_with_area.append((area, pts))

    polygons_with_area.sort(key=lambda item: item[0], reverse=True)
    return [pts for _, pts in polygons_with_area]


def _bbox_from_polygons(
    polygons: Sequence[Sequence[Sequence[float]]],
    width: int,
    height: int,
) -> dict[str, float] | None:
    xs = [float(p[0]) for poly in polygons for p in poly]
    ys = [float(p[1]) for poly in polygons for p in poly]
    if not xs or not ys:
        return None
    return clamp_bbox(min(xs), min(ys), max(xs), max(ys), width, height)


def build_detection(
    class_id: int,
    class_name: str,
    confidence: float,
    bbox: Sequence[float] | dict[str, float] | None,
    *,
    width: int,
    height: int,
    polygon: Sequence[Sequence[float]] | None = None,
    polygons: Sequence[Sequence[Sequence[float]]] | None = None,
    mask_rle: dict[str, Any] | None = None,
    polygon_epsilon: float = 1.0,
) -> dict[str, Any] | None:
    """Build and validate a single normalized detection/segmentation entry."""
    valid_polygons: list[list[list[float]]] = []
    if polygons:
        for poly in polygons:
            clamped = clamp_polygon(poly, width, height)
            simplified = simplify_polygon(clamped, epsilon=polygon_epsilon)
            if len(simplified) >= 3:
                valid_polygons.append(simplified)
    elif polygon:
        clamped = clamp_polygon(polygon, width, height)
        simplified = simplify_polygon(clamped, epsilon=polygon_epsilon)
        if len(simplified) >= 3:
            valid_polygons.append(simplified)

    norm_bbox: dict[str, float] | None = None
    if isinstance(bbox, dict):
        norm_bbox = clamp_bbox(
            bbox["x1"], bbox["y1"], bbox["x2"], bbox["y2"], width, height
        )
    elif bbox is not None and len(bbox) >= 4:
        norm_bbox = clamp_bbox(bbox[0], bbox[1], bbox[2], bbox[3], width, height)

    if norm_bbox is None and valid_polygons:
        norm_bbox = _bbox_from_polygons(valid_polygons, width, height)

    if norm_bbox is None:
        return None

    item: dict[str, Any] = {
        "class_id": int(class_id),
        "class_name": str(class_name),
        "confidence": round(float(confidence), 6),
        "bbox": norm_bbox,
    }
    if valid_polygons:
        item["polygon"] = valid_polygons[0]
        if len(valid_polygons) > 1:
            item["polygons"] = valid_polygons
    if mask_rle is not None:
        item["mask"] = mask_rle
    return item


def build_prediction_result(
    *,
    model_name: str,
    task: str,
    filename: str,
    width: int,
    height: int,
    detections: list[dict[str, Any]],
    relative_path: str | None = None,
) -> dict[str, Any]:
    """Assemble a Schema v1.0 prediction dictionary."""
    image_meta: dict[str, Any] = {
        "filename": str(filename),
        "width": int(width),
        "height": int(height),
    }
    if relative_path is not None:
        image_meta["relative_path"] = str(relative_path)

    return {
        "schema_version": SCHEMA_VERSION,
        "model": str(model_name),
        "task": str(task),
        "image": image_meta,
        "coordinate_format": COORDINATE_FORMAT,
        "detections": detections,
        "detection_count": len(detections),
    }


def _to_list(tensor_or_array: Any) -> list[Any]:
    if hasattr(tensor_or_array, "cpu"):
        tensor_or_array = tensor_or_array.cpu()
    if hasattr(tensor_or_array, "tolist"):
        return tensor_or_array.tolist()
    return list(tensor_or_array)


def ultralytics_to_dict(
    result: Any,
    model_name: str,
    *,
    task: str | None = None,
    filename: str | None = None,
    relative_path: str | None = None,
    polygon_epsilon: float = 1.0,
) -> dict[str, Any]:
    """Convert an Ultralytics Results object into Schema v1.0 dictionary."""
    orig_height = int(result.orig_shape[0])
    orig_width = int(result.orig_shape[1])

    masks_obj = getattr(result, "masks", None)
    resolved_task = task or ("segmentation" if masks_obj is not None else "detection")
    resolved_filename = filename or Path(getattr(result, "path", "image.jpg")).name

    mask_polygons: list[Any] | None = None
    if masks_obj is not None and getattr(masks_obj, "xy", None) is not None:
        mask_polygons = list(masks_obj.xy)

    detections: list[dict[str, Any]] = []
    boxes = getattr(result, "boxes", None)
    names = getattr(result, "names", {}) or {}

    if boxes is not None and getattr(boxes, "xyxy", None) is not None:
        xyxy = _to_list(boxes.xyxy)
        confidences = _to_list(boxes.conf)
        class_ids = _to_list(boxes.cls)

        for idx, (bbox, confidence, raw_cls) in enumerate(
            zip(xyxy, confidences, class_ids)
        ):
            class_id = int(raw_cls)
            class_name = str(names.get(class_id, names.get(str(class_id), str(class_id))))

            polygon_pts = None
            if mask_polygons is not None and idx < len(mask_polygons):
                raw_poly = mask_polygons[idx]
                if hasattr(raw_poly, "tolist"):
                    raw_poly = raw_poly.tolist()
                if raw_poly:
                    polygon_pts = raw_poly

            det = build_detection(
                class_id=class_id,
                class_name=class_name,
                confidence=float(confidence),
                bbox=bbox,
                width=orig_width,
                height=orig_height,
                polygon=polygon_pts,
                polygon_epsilon=polygon_epsilon,
            )
            if det is not None:
                detections.append(det)

    return build_prediction_result(
        model_name=model_name,
        task=resolved_task,
        filename=resolved_filename,
        width=orig_width,
        height=orig_height,
        detections=detections,
        relative_path=relative_path,
    )
