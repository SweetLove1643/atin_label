"""Unit tests for loaders, ONNX numpy decoders, PyTorch loader validation, and InferenceEngine."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from inference.engine import InferenceEngine
from inference.schema import build_prediction_result
from loaders import get_loader_class, register_loader
from loaders.base import BaseLoader
from loaders.onnx_loader import (
    decode_yolo_det,
    decode_yolo_e2e,
    letterbox_image,
    nms_numpy,
    unletterbox_xyxy,
)
from loaders.pytorch_loader import PyTorchLoader
from registry.manager import register_model


class _MockLoader(BaseLoader):
    def __init__(self, model_info, models_dir=None):
        super().__init__(model_info, models_dir=models_dir)
        self.closed = False

    def predict_image(
        self,
        source,
        *,
        filename=None,
        relative_path=None,
        conf=None,
        iou=None,
        imgsz=None,
        device=None,
        polygon_epsilon=1.0,
        **kwargs,
    ):
        pil_img, default_name = self.load_pil_image(source)
        w, h = pil_img.size
        params = self.resolve_params(conf=conf, iou=iou, imgsz=imgsz, device=device)
        return build_prediction_result(
            model_name=self.model_info["name"],
            task=self.model_info["task"],
            filename=filename or default_name,
            width=w,
            height=h,
            detections=[
                {
                    "class_id": 0,
                    "class_name": "person",
                    "confidence": params["conf"],
                    "bbox": {"x1": 1.0, "y1": 2.0, "x2": 10.0, "y2": 20.0},
                }
            ],
            relative_path=relative_path,
        )

    def close(self):
        self.closed = True


def test_loader_factory_and_engine_with_mock_framework(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "mock_model.bin"
    w.write_bytes(b"123")
    reg_file = tmp_path / "models.json"

    # Register via custom loader framework key
    register_loader("ultralytics", _MockLoader)
    try:
        register_model(
            name="mock_model",
            weights=w,
            framework="ultralytics",
            task="detection",
            labels={"0": "person"},
            defaults={"conf": 0.37},
            registry_file=reg_file,
            models_dir=models_dir,
        )
        img_dir = tmp_path / "imgs"
        img_dir.mkdir()
        img_path = img_dir / "sample.jpg"
        Image.new("RGB", (120, 80)).save(img_path)

        engine = InferenceEngine("mock_model", registry_file=reg_file, models_dir=models_dir)
        out = engine.predict_image(img_path)
        assert out["detections"][0]["confidence"] == 0.37

        batch_out = engine.predict(img_dir)
        assert len(batch_out) == 1
        assert batch_out[0]["image"]["filename"] == "sample.jpg"
        engine.close()
        assert engine.loader.closed is True
    finally:
        # Restore built-in lookup by removing override
        from loaders import _CUSTOM_LOADERS

        _CUSTOM_LOADERS.pop("ultralytics", None)


def test_letterbox_and_unletterbox_round_trip():
    img = Image.new("RGB", (1920, 1080), color=(10, 20, 30))
    tensor, scale, pad = letterbox_image(img, (640, 640))
    assert tensor.shape == (1, 3, 640, 640)
    assert tensor.dtype == np.float32
    assert np.isclose(scale, 640 / 1920)

    # Box in original coords: [100, 200, 500, 800] -> letterbox -> unletterbox
    orig = np.array([[100.0, 200.0, 500.0, 800.0]], dtype=np.float32)
    lb = orig.copy()
    lb[:, [0, 2]] = lb[:, [0, 2]] * scale + pad[0]
    lb[:, [1, 3]] = lb[:, [1, 3]] * scale + pad[1]

    restored = unletterbox_xyxy(lb, scale, pad, 1920, 1080)
    assert np.allclose(restored, orig, atol=1e-3)


def test_nms_and_decode_yolo_det_both_orientations():
    boxes = np.array(
        [
            [10, 10, 50, 50],
            [12, 12, 52, 52],  # high overlap with box 0
            [100, 100, 150, 150],
        ],
        dtype=np.float32,
    )
    scores = np.array([0.9, 0.8, 0.7], dtype=np.float32)
    kept = nms_numpy(boxes, scores, iou_threshold=0.5)
    assert kept == [0, 2]

    # Output in [1, 4+C, N] format (C=2, N=3)
    raw_ch_first = np.array(
        [
            [
                [320.0, 322.0, 100.0],  # cx
                [320.0, 322.0, 100.0],  # cy
                [100.0, 100.0, 40.0],   # w
                [200.0, 200.0, 60.0],   # h
                [0.92, 0.80, 0.10],     # class 0
                [0.05, 0.05, 0.75],     # class 1
            ]
        ],
        dtype=np.float32,
    )
    dets_a = decode_yolo_det(
        raw_ch_first,
        num_classes=2,
        conf_threshold=0.5,
        iou_threshold=0.45,
        input_size=(640, 640),
        scale=1.0,
        pad=(0.0, 0.0),
        orig_size=(640, 640),
        labels={"0": "person", "1": "shadow"},
    )
    assert len(dets_a) == 2
    assert dets_a[0]["class_name"] == "person"
    assert dets_a[1]["class_name"] == "shadow"

    # Transposed [1, N, 4+C]
    raw_ch_last = np.transpose(raw_ch_first, (0, 2, 1))
    dets_b = decode_yolo_det(
        raw_ch_last,
        num_classes=2,
        conf_threshold=0.5,
        iou_threshold=0.45,
        input_size=(640, 640),
        scale=1.0,
        pad=(0.0, 0.0),
        orig_size=(640, 640),
        labels={"0": "person", "1": "shadow"},
    )
    assert dets_a == dets_b


def test_decode_yolo_e2e_normalized_and_pixel():
    # Normalized [0..1] coords in [1, 2, 6]
    e2e_out = np.array(
        [
            [
                [0.1, 0.2, 0.5, 0.6, 0.88, 0.0],
                [0.2, 0.2, 0.4, 0.4, 0.20, 1.0],
            ]
        ],
        dtype=np.float32,
    )
    dets = decode_yolo_e2e(
        e2e_out,
        conf_threshold=0.5,
        input_size=(640, 640),
        scale=1.0,
        pad=(0.0, 0.0),
        orig_size=(640, 640),
        labels={"0": "person", "1": "shadow"},
    )
    assert len(dets) == 1
    assert dets[0]["bbox"] == {"x1": 64.0, "y1": 128.0, "x2": 320.0, "y2": 384.0}


def test_pytorch_loader_requires_plugin_for_custom_preset(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "custom.pth"
    w.write_bytes(b"pth")

    model_info = {
        "id": "1",
        "name": "custom_pth",
        "framework": "pytorch",
        "task": "detection",
        "weights": "custom.pth",
        "labels": {"0": "obj"},
        "loader_config": {"preset": "custom"},
    }
    with pytest.raises(ValueError, match="requires loader_config\\['plugin'\\]"):
        PyTorchLoader(model_info, models_dir=models_dir)

    assert get_loader_class("pytorch") is PyTorchLoader


def test_base_loader_resolve_params_and_extract_ultralytics_imgsz(tmp_path: Path):
    from types import SimpleNamespace
    from scripts.register_model import _extract_ultralytics_imgsz

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "m.pt"
    w.write_bytes(b"pt")

    loader = _MockLoader(
        {
            "name": "m",
            "framework": "ultralytics",
            "task": "detection",
            "weights": "m.pt",
            "labels": {"0": "person"},
            "defaults": {"imgsz": [736, 1280], "conf": 0.4},
        },
        models_dir=models_dir,
    )
    assert loader.resolve_params()["imgsz"] == [736, 1280]
    assert loader.resolve_params(imgsz="1024")["imgsz"] == 1024

    fake_yolo = SimpleNamespace(
        ckpt={"train_args": {"imgsz": 1280}},
        overrides={"imgsz": 640},
    )
    assert _extract_ultralytics_imgsz(fake_yolo) == 1280

    fake_rect_yolo = SimpleNamespace(
        ckpt={},
        overrides={"imgsz": [736, 1280]},
    )
    assert _extract_ultralytics_imgsz(fake_rect_yolo) == [736, 1280]
