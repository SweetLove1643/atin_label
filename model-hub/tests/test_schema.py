"""Unit tests for inference.schema."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from inference.schema import (
    SCHEMA_VERSION,
    build_detection,
    build_prediction_result,
    clamp_bbox,
    decode_binary_mask_rle,
    encode_binary_mask_rle,
    simplify_polygon,
    ultralytics_to_dict,
)


def test_clamp_bbox_bounds_and_degenerate():
    assert clamp_bbox(-10.0, -5.0, 250.0, 120.0, 200, 100) == {
        "x1": 0.0,
        "y1": 0.0,
        "x2": 200.0,
        "y2": 100.0,
    }
    # Swapped coordinates still clamp cleanly
    assert clamp_bbox(80.0, 60.0, 20.0, 10.0, 100, 100) == {
        "x1": 20.0,
        "y1": 10.0,
        "x2": 80.0,
        "y2": 60.0,
    }
    # Zero-area / outside-image box returns None
    assert clamp_bbox(10.0, 10.0, 10.0, 50.0, 100, 100) is None
    assert clamp_bbox(150.0, 150.0, 200.0, 200.0, 100, 100) is None


def test_simplify_polygon_keeps_valid_ring():
    square_with_collinear = [
        [0, 0],
        [50, 0],
        [100, 0],
        [100, 50],
        [100, 100],
        [50, 100],
        [0, 100],
        [0, 50],
    ]
    simplified = simplify_polygon(square_with_collinear, epsilon=0.5)
    assert len(simplified) == 4
    assert [0.0, 0.0] in simplified
    assert [100.0, 100.0] in simplified


def test_rle_round_trip():
    mask = np.zeros((10, 12), dtype=np.uint8)
    mask[2:6, 3:9] = 1
    mask[0, 0] = 1
    rle = encode_binary_mask_rle(mask)
    assert rle["format"] == "rle_uncompressed"
    assert rle["width"] == 12
    assert rle["height"] == 10
    decoded = decode_binary_mask_rle(rle)
    assert np.array_equal(mask, decoded)


def test_build_detection_and_prediction_result():
    det = build_detection(
        class_id=0,
        class_name="person",
        confidence=0.92,
        bbox=None,
        width=640,
        height=480,
        polygon=[[10, 20], [110, 20], [110, 120], [10, 120]],
    )
    assert det is not None
    assert det["bbox"] == {"x1": 10.0, "y1": 20.0, "x2": 110.0, "y2": 120.0}
    assert len(det["polygon"]) >= 4

    pred = build_prediction_result(
        model_name="demo",
        task="segmentation",
        filename="img.jpg",
        width=640,
        height=480,
        detections=[det],
        relative_path="sub/img.jpg",
    )
    assert pred["schema_version"] == SCHEMA_VERSION
    assert pred["detection_count"] == 1
    assert pred["image"]["relative_path"] == "sub/img.jpg"


def test_ultralytics_to_dict_det_and_seg_and_empty():
    det_res = SimpleNamespace(
        orig_shape=(1080, 1920),
        path="ignored_in_memory.jpg",
        names={0: "person", 1: "shadow"},
        boxes=SimpleNamespace(
            xyxy=np.array([[10.0, 20.0, 100.0, 200.0]], dtype=np.float32),
            conf=np.array([0.929], dtype=np.float32),
            cls=np.array([0.0], dtype=np.float32),
        ),
        masks=None,
    )
    out = ultralytics_to_dict(det_res, "m1", filename="real_frame.jpg")
    assert out["task"] == "detection"
    assert out["image"]["filename"] == "real_frame.jpg"
    assert out["detection_count"] == 1
    assert out["detections"][0]["class_name"] == "person"

    seg_res = SimpleNamespace(
        orig_shape=(200, 300),
        path="/tmp/frame.png",
        names={0: "mask_obj"},
        boxes=SimpleNamespace(
            xyxy=np.array([[10.0, 10.0, 60.0, 60.0]], dtype=np.float32),
            conf=np.array([0.85], dtype=np.float32),
            cls=np.array([0.0], dtype=np.float32),
        ),
        masks=SimpleNamespace(
            xy=[np.array([[10.0, 10.0], [60.0, 10.0], [60.0, 60.0], [10.0, 60.0]])]
        ),
    )
    seg_out = ultralytics_to_dict(seg_res, "m_seg")
    assert seg_out["task"] == "segmentation"
    assert "polygon" in seg_out["detections"][0]

    empty_res = SimpleNamespace(orig_shape=(100, 100), path="empty.jpg", names={}, boxes=None, masks=None)
    empty_out = ultralytics_to_dict(empty_res, "m1")
    assert empty_out["detection_count"] == 0
    assert empty_out["detections"] == []
