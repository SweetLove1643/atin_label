"""Convert Model Hub Schema v1.0 predictions into CVAT detector and REST API formats."""

from __future__ import annotations

from typing import Any

import numpy as np

from inference.schema import binary_mask_to_polygons, encode_binary_mask_rle


def resolve_output_type(task: str, output_type: str = "auto") -> str:
    """Resolve CVAT shape type ('rectangle' or 'polygon') from task/override."""
    normalized = str(output_type or "auto").strip().lower()
    if normalized in ("rectangle", "polygon"):
        return normalized
    if normalized != "auto":
        raise ValueError(
            f"Unsupported CVAT output_type '{output_type}' (expected auto, rectangle, polygon)"
        )
    if str(task).strip().lower() == "segmentation":
        return "polygon"
    return "rectangle"


def _flatten_polygon(poly: list[list[float]]) -> list[float]:
    flat: list[float] = []
    for pt in poly:
        if len(pt) >= 2:
            flat.append(round(float(pt[0]), 2))
            flat.append(round(float(pt[1]), 2))
    return flat


def _extract_polygons(det: dict[str, Any]) -> list[list[float]]:
    polys = det.get("polygons")
    if not polys and det.get("polygon"):
        polys = [det["polygon"]]
    if not polys:
        return []
    valid: list[list[float]] = []
    for poly in polys:
        flat = _flatten_polygon(poly)
        if len(flat) >= 6:
            valid.append(flat)
    return valid


def prediction_to_cvat_detections(
    prediction: dict[str, Any],
    *,
    output_type: str = "auto",
    label_map: dict[str, str] | None = None,
    min_confidence: float | None = None,
    fallback_to_bbox: bool = False,
) -> list[dict[str, Any]]:
    """Convert Schema v1.0 prediction dict into CVAT detector response list."""
    shape_type = resolve_output_type(prediction.get("task", "detection"), output_type)
    results: list[dict[str, Any]] = []

    for det in prediction.get("detections", []):
        conf = float(det.get("confidence", 0.0))
        if min_confidence is not None and conf < float(min_confidence):
            continue

        raw_label = str(det.get("class_name", det.get("class_id", "")))
        mapped_label = label_map.get(raw_label, raw_label) if label_map else raw_label
        conf_str = f"{conf:.6f}"

        bbox = det.get("bbox")
        if shape_type == "rectangle":
            if not bbox:
                continue
            results.append(
                {
                    "confidence": conf_str,
                    "label": mapped_label,
                    "points": [
                        round(float(bbox["x1"]), 2),
                        round(float(bbox["y1"]), 2),
                        round(float(bbox["x2"]), 2),
                        round(float(bbox["y2"]), 2),
                    ],
                    "type": "rectangle",
                }
            )
            continue

        # polygon mode
        flat_polys = _extract_polygons(det)
        if flat_polys:
            for pts in flat_polys:
                results.append(
                    {
                        "confidence": conf_str,
                        "label": mapped_label,
                        "points": pts,
                        "type": "polygon",
                    }
                )
        elif fallback_to_bbox and bbox:
            results.append(
                {
                    "confidence": conf_str,
                    "label": mapped_label,
                    "points": [
                        round(float(bbox["x1"]), 2),
                        round(float(bbox["y1"]), 2),
                        round(float(bbox["x2"]), 2),
                        round(float(bbox["y2"]), 2),
                    ],
                    "type": "rectangle",
                }
            )

    return results


def prediction_to_cvat_api_shapes(
    prediction: dict[str, Any],
    *,
    frame: int,
    label_name_to_id: dict[str, int],
    output_type: str = "auto",
    label_map: dict[str, str] | None = None,
    min_confidence: float | None = None,
    fallback_to_bbox: bool = False,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Convert Schema v1.0 prediction dict into CVAT REST API LabeledShape dicts."""
    cvat_items = prediction_to_cvat_detections(
        prediction,
        output_type=output_type,
        label_map=label_map,
        min_confidence=min_confidence,
        fallback_to_bbox=fallback_to_bbox,
    )
    shapes: list[dict[str, Any]] = []
    unmapped: set[str] = set()

    for item in cvat_items:
        label_name = item["label"]
        if label_name not in label_name_to_id:
            unmapped.add(label_name)
            continue
        shapes.append(
            {
                "type": item["type"],
                "frame": int(frame),
                "label_id": int(label_name_to_id[label_name]),
                "points": item["points"],
                "occluded": False,
                "outside": False,
                "z_order": 0,
                "rotation": 0.0,
                "group": 0,
                "source": "auto",
                "attributes": [],
            }
        )

    return shapes, sorted(unmapped)


def binary_mask_to_cvat_interactor_response(
    mask: np.ndarray,
    *,
    output_type: str = "mask",
    polygon_epsilon: float = 1.0,
    min_polygon_area: float = 4.0,
) -> dict[str, Any]:
    """Convert a 2D binary mask into CVAT interactor response (`shapes` of mask RLE or polygon)."""
    normalized = str(output_type or "auto").strip().lower()
    if normalized == "auto":
        normalized = "mask"
    if normalized not in ("mask", "polygon"):
        raise ValueError(
            f"Unsupported interactor output_type '{output_type}' (expected auto, mask, polygon)"
        )

    arr = (np.asarray(mask) > 0).astype(np.uint8)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D mask, got shape {arr.shape}")
    if arr.size == 0 or not np.any(arr):
        return {"shapes": []}

    if normalized == "mask":
        ys, xs = np.nonzero(arr)
        left = int(xs.min())
        right = int(xs.max())
        top = int(ys.min())
        bottom = int(ys.max())
        cropped = arr[top : bottom + 1, left : right + 1]
        rle_counts = encode_binary_mask_rle(cropped)["counts"]
        points = [int(v) for v in rle_counts] + [left, top, right, bottom]
        return {
            "shapes": [
                {
                    "type": "mask",
                    "points": points,
                    "attributes": [],
                }
            ]
        }

    polygons = binary_mask_to_polygons(
        arr,
        epsilon=polygon_epsilon,
        min_area=min_polygon_area,
    )
    shapes: list[dict[str, Any]] = []
    for poly in polygons:
        flat = _flatten_polygon(poly)
        if len(flat) >= 6:
            shapes.append(
                {
                    "type": "polygon",
                    "points": flat,
                    "attributes": [],
                }
            )
    return {"shapes": shapes}
