"""Unit tests for CVAT prediction converters and function metadata builders."""

from __future__ import annotations

from adapters.cvat.converter import (
    prediction_to_cvat_api_shapes,
    prediction_to_cvat_detections,
)
from service.functions import build_cvat_spec


def _sample_seg_prediction() -> dict:
    return {
        "schema_version": "1.0",
        "model": "yolo_seg_demo",
        "task": "segmentation",
        "image": {"filename": "frame_0.jpg", "width": 640, "height": 480},
        "coordinate_format": "xyxy_absolute_pixels",
        "detections": [
            {
                "class_id": 0,
                "class_name": "person",
                "confidence": 0.912345,
                "bbox": {"x1": 10.0, "y1": 20.0, "x2": 100.0, "y2": 200.0},
                "polygon": [[10.0, 20.0], [100.0, 20.0], [100.0, 200.0], [10.0, 200.0]],
                "polygons": [
                    [[10.0, 20.0], [100.0, 20.0], [100.0, 200.0], [10.0, 200.0]],
                    [[120.0, 20.0], [150.0, 20.0], [150.0, 50.0]],
                ],
            },
            {
                "class_id": 1,
                "class_name": "box_only",
                "confidence": 0.75,
                "bbox": {"x1": 5.0, "y1": 5.0, "x2": 30.0, "y2": 30.0},
            },
        ],
        "detection_count": 2,
    }


def test_cvat_detections_rectangle_polygon_and_fallback():
    pred = _sample_seg_prediction()

    rect_items = prediction_to_cvat_detections(pred, output_type="rectangle")
    assert len(rect_items) == 2
    assert rect_items[0]["type"] == "rectangle"
    assert rect_items[0]["confidence"] == "0.912345"
    assert rect_items[0]["points"] == [10.0, 20.0, 100.0, 200.0]

    poly_items = prediction_to_cvat_detections(
        pred,
        output_type="auto",
        label_map={"person": "human"},
        min_confidence=0.7,
        fallback_to_bbox=True,
    )
    # 2 polygons from det 0 + 1 fallback rectangle from det 1
    assert len(poly_items) == 3
    assert poly_items[0]["type"] == "polygon"
    assert poly_items[0]["label"] == "human"
    assert len(poly_items[0]["points"]) == 8
    assert poly_items[1]["type"] == "polygon"
    assert len(poly_items[1]["points"]) == 6
    assert poly_items[2]["type"] == "rectangle"

    filtered_items = prediction_to_cvat_detections(
        pred,
        output_type="rectangle",
        min_confidence=0.8,
    )
    assert len(filtered_items) == 1
    assert filtered_items[0]["label"] == "person"


def test_cvat_api_shapes_mapped_and_unmapped():
    pred = _sample_seg_prediction()
    shapes, unmapped = prediction_to_cvat_api_shapes(
        pred,
        frame=7,
        label_name_to_id={"person": 42},
        output_type="rectangle",
    )
    assert len(shapes) == 1
    assert shapes[0]["frame"] == 7
    assert shapes[0]["label_id"] == 42
    assert shapes[0]["source"] == "auto"
    assert unmapped == ["box_only"]


def test_build_cvat_spec_orders_numeric_labels():
    model_info = {
        "name": "model_yolo26_person_detection",
        "display_name": "YOLO26 Person Detector",
        "framework": "ultralytics",
        "task": "detection",
        "labels": {"10": "truck", "0": "person", "1": "shadow"},
    }
    assert build_cvat_spec(model_info) == [
        {"id": 0, "name": "person", "type": "rectangle"},
        {"id": 1, "name": "shadow", "type": "rectangle"},
        {"id": 10, "name": "truck", "type": "rectangle"},
    ]
