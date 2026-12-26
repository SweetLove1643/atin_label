"""Unit tests for inference.visualizer."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from inference.visualizer import render_predictions


def test_visualizer_preserves_resolution_and_saves(tmp_path: Path):
    src = tmp_path / "sample.jpg"
    Image.new("RGB", (320, 240), color=(40, 50, 60)).save(src)

    pred = {
        "schema_version": "1.0",
        "model": "demo",
        "task": "segmentation",
        "image": {"filename": "sample.jpg", "width": 320, "height": 240},
        "coordinate_format": "xyxy_absolute_pixels",
        "detections": [
            {
                "class_id": 0,
                "class_name": "person",
                "confidence": 0.91,
                "bbox": {"x1": 20.0, "y1": 30.0, "x2": 120.0, "y2": 200.0},
                "polygon": [[20.0, 30.0], [120.0, 30.0], [120.0, 200.0], [20.0, 200.0]],
            }
        ],
        "detection_count": 1,
    }

    out_path = tmp_path / "vis" / "sample.jpg"
    rendered = render_predictions(src, pred, output_path=out_path)
    assert rendered.size == (320, 240)
    assert out_path.is_file()
    with Image.open(out_path) as saved:
        assert saved.size == (320, 240)
