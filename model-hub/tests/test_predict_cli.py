"""Unit tests for scripts.predict batch processing, collision safety, JSONL, and skip-existing."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

import scripts.predict as predict_script
from inference.schema import build_prediction_result


class _FakeEngine:
    calls = 0

    def __init__(self, model_name: str):
        self.model_info = {"name": model_name, "task": "detection"}

    def predict_image(self, img_path: Path, *, filename=None, relative_path=None, **kwargs):
        if "corrupt" in img_path.name:
            raise ValueError("Simulated corrupt image")
        _FakeEngine.calls += 1
        with Image.open(img_path) as img:
            w, h = img.size
        return build_prediction_result(
            model_name="demo",
            task="detection",
            filename=filename or img_path.name,
            width=w,
            height=h,
            detections=[
                {
                    "class_id": 0,
                    "class_name": "person",
                    "confidence": 0.9,
                    "bbox": {"x1": 5.0, "y1": 5.0, "x2": 25.0, "y2": 25.0},
                }
            ],
            relative_path=relative_path,
        )

    def close(self):
        pass


def test_predict_cli_recursive_collisions_jsonl_and_skip_existing(tmp_path: Path, monkeypatch):
    _FakeEngine.calls = 0
    monkeypatch.setattr(predict_script, "InferenceEngine", _FakeEngine)

    in_dir = tmp_path / "inputs"
    sub_dir = in_dir / "sub"
    sub_dir.mkdir(parents=True)

    Image.new("RGB", (64, 64)).save(in_dir / "a.jpg")
    Image.new("RGB", (64, 64)).save(in_dir / "a.png")
    Image.new("RGB", (64, 64)).save(sub_dir / "a.jpg")
    (in_dir / "corrupt.jpg").write_bytes(b"not-an-image")

    out_dir = tmp_path / "outputs"
    parser = predict_script.build_parser()
    args = parser.parse_args(
        [
            "--model",
            "demo",
            "--input",
            str(in_dir),
            "--output",
            str(out_dir),
            "--recursive",
            "--jsonl",
        ]
    )
    summary = predict_script.run_predict_cli(args)

    assert summary["images_total"] == 4
    assert summary["images_processed"] == 3
    assert summary["images_failed"] == 1
    assert summary["total_detections"] == 3

    # Collision-free JSON paths: a_jpg.json, a_png.json, and unique sub/a.json
    assert (out_dir / "json" / "a_jpg.json").is_file()
    assert (out_dir / "json" / "a_png.json").is_file()
    assert (out_dir / "json" / "sub" / "a.json").is_file()

    # Visualized images saved too
    assert (out_dir / "images" / "predict" / "a_jpg.jpg").is_file()
    assert (out_dir / "images" / "predict" / "a_png.png").is_file()
    assert (out_dir / "images" / "predict" / "sub" / "a.jpg").is_file()

    # JSONL contains 3 valid lines
    jsonl_lines = (out_dir / "predictions.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(jsonl_lines) == 3
    assert json.loads(jsonl_lines[0])["schema_version"] == "1.0"

    # Re-run with --skip-existing: valid 3 images skipped, only corrupt image attempted
    _FakeEngine.calls = 0
    args_skip = parser.parse_args(
        [
            "--model",
            "demo",
            "--input",
            str(in_dir),
            "--output",
            str(out_dir),
            "--recursive",
            "--skip-existing",
        ]
    )
    summary2 = predict_script.run_predict_cli(args_skip)
    assert summary2["images_skipped"] == 3
    assert summary2["images_processed"] == 0
    assert summary2["images_failed"] == 1
    assert _FakeEngine.calls == 0
