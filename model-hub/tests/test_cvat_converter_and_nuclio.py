"""Unit tests for CVAT converters and generated Nuclio stdlib proxy."""

from __future__ import annotations

import importlib.util
import io
import json
import re
from pathlib import Path
from types import SimpleNamespace

from adapters.cvat.converter import (
    prediction_to_cvat_api_shapes,
    prediction_to_cvat_nuclio,
)
from adapters.cvat.nuclio_generator import (
    build_cvat_spec,
    generate_nuclio_bundle,
    slugify_nuclio_name,
)
import scripts.deploy_cvat_model as deploy_script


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


def test_cvat_nuclio_rectangle_and_polygon_and_fallback():
    pred = _sample_seg_prediction()

    rect_items = prediction_to_cvat_nuclio(pred, output_type="rectangle")
    assert len(rect_items) == 2
    assert rect_items[0]["type"] == "rectangle"
    assert rect_items[0]["confidence"] == "0.912345"
    assert rect_items[0]["points"] == [10.0, 20.0, 100.0, 200.0]

    poly_items = prediction_to_cvat_nuclio(
        pred,
        output_type="auto",
        label_map={"person": "human"},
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


def test_slugify_nuclio_name_constraints():
    s1 = slugify_nuclio_name("model_yolo26_person_detection")
    assert s1 == "mh-model-yolo26-person-detection"
    assert re.fullmatch(r"[a-z][a-z0-9-]{0,62}", s1)

    very_long = "Model_With_Very_Long_Name_" + ("x" * 80)
    s2 = slugify_nuclio_name(very_long)
    s3 = slugify_nuclio_name(very_long + "_2")
    assert len(s2) <= 63
    assert s2 != s3


def test_generate_nuclio_bundle_and_execute_handler(tmp_path: Path, monkeypatch):
    model_info = {
        "name": "model_yolo26_person_detection",
        "display_name": "YOLO26 Person's Detector",
        "framework": "ultralytics",
        "task": "detection",
        "labels": {"0": "person", "1": "shadow"},
    }
    spec = build_cvat_spec(model_info)
    assert spec == [
        {"id": 0, "name": "person", "type": "rectangle"},
        {"id": 1, "name": "shadow", "type": "rectangle"},
    ]

    bundle = generate_nuclio_bundle(
        model_info,
        tmp_path,
        hub_url="http://192.168.1.183:8081/",
        api_key="secret-123",
    )
    yaml_bytes = bundle["function_yaml"].read_bytes()
    main_bytes = bundle["main_py"].read_bytes()
    assert b"\r\n" not in yaml_bytes
    assert b"\r\n" not in main_bytes

    yaml_text = yaml_bytes.decode("utf-8")
    assert "type: 'detector'" in yaml_text
    assert "eventTimeout: '120s'" in yaml_text
    assert "YOLO26 Person''s Detector" in yaml_text
    spec_match = re.search(r"spec: \|\n((?:      .*\n)+)", yaml_text)
    assert spec_match is not None
    spec_json_raw = "\n".join(line[6:] for line in spec_match.group(1).splitlines())
    assert json.loads(spec_json_raw) == spec

    # Load generated main.py and run init_context + handler with mocked opener
    spec_mod = importlib.util.spec_from_file_location("generated_nuclio_main", bundle["main_py"])
    assert spec_mod is not None and spec_mod.loader is not None
    mod = importlib.util.module_from_spec(spec_mod)
    spec_mod.loader.exec_module(mod)

    monkeypatch.setenv("MODEL_HUB_URL", "http://cvat_model_hub:8081")
    monkeypatch.setenv("MODEL_HUB_MODEL", "model_yolo26_person_detection")
    monkeypatch.setenv("MODEL_HUB_OUTPUT_TYPE", "rectangle")
    monkeypatch.setenv("MODEL_HUB_API_KEY", "secret-123")

    class _Resp:
        def __init__(self, body, headers=None, content_type="application/json", status_code=200):
            self.body = body
            self.status_code = status_code
            self.content_type = content_type

    class _Logger:
        def __init__(self):
            self.infos = []
            self.errors = []

        def info(self, msg):
            self.infos.append(msg)

        def error(self, msg):
            self.errors.append(msg)

    logger = _Logger()
    ctx = SimpleNamespace(user_data=SimpleNamespace(), logger=logger, Response=_Resp)
    mod.init_context(ctx)
    assert ctx.user_data.timeout == 120.0

    captured = {}

    class _FakeHTTPResp(io.BytesIO):
        status = 200
        headers = {"X-Request-ID": "abc12345"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_open(req, timeout=None):
        captured["url"] = req.full_url
        captured["headers"] = dict(req.header_items())
        captured["body"] = json.loads(req.data.decode("utf-8"))
        captured["timeout"] = timeout
        return _FakeHTTPResp(b'[{"confidence":"0.9","label":"person","points":[1,2,3,4],"type":"rectangle"}]')

    monkeypatch.setattr(mod._HTTP_OPENER, "open", fake_open)

    # Test with bytes body (as Nuclio passes raw HTTP body) and dict body
    for raw_event_body in (
        json.dumps({"image": "YWJj", "threshold": 0.42}).encode("utf-8"),
        {"image": "YWJj", "threshold": 0.42},
    ):
        resp = mod.handler(ctx, SimpleNamespace(body=raw_event_body))
        assert resp.status_code == 200
        assert json.loads(resp.body)[0]["label"] == "person"
        assert captured["url"] == "http://cvat_model_hub:8081/v1/models/model_yolo26_person_detection/predict"
        assert captured["headers"].get("X-api-key") == "secret-123"
        assert captured["body"]["threshold"] == 0.42
        assert captured["body"]["format"] == "cvat"
        assert captured["body"]["output_type"] == "rectangle"
        assert captured["timeout"] == 120.0

    # Empty threshold "" should be ignored instead of throwing float("") error
    resp_empty_thr = mod.handler(ctx, SimpleNamespace(body={"image": "YWJj", "threshold": ""}))
    assert resp_empty_thr.status_code == 200
    assert "threshold" not in captured["body"]
    assert any("req_id=abc12345" in m for m in logger.infos)

    # Network failure should return 502 and log error
    def fake_open_fail(req, timeout=None):
        raise OSError("connection refused")

    monkeypatch.setattr(mod._HTTP_OPENER, "open", fake_open_fail)
    resp_err = mod.handler(ctx, SimpleNamespace(body={"image": "YWJj"}))
    assert resp_err.status_code == 502
    assert any("Model Hub request failed" in m for m in logger.errors)


def test_detect_hub_url_prefers_running_docker_container(monkeypatch):
    monkeypatch.delenv("MODEL_HUB_URL", raising=False)
    monkeypatch.setattr(deploy_script.sys, "platform", "linux")

    def fake_run(cmd, **kwargs):
        if cmd[:2] == ["docker", "inspect"]:
            payload = [
                {
                    "State": {"Running": True},
                    "NetworkSettings": {"Networks": {"cvat_cvat": {}}},
                }
            ]
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload))
        raise AssertionError(f"Unexpected subprocess call: {cmd}")

    monkeypatch.setattr(deploy_script.subprocess, "run", fake_run)
    url = deploy_script.detect_hub_url(None, "cvat_cvat", port=8081)
    assert url == "http://cvat_model_hub:8081"


def test_detect_hub_url_uses_env_server_host_and_port(monkeypatch):
    monkeypatch.delenv("MODEL_HUB_URL", raising=False)
    monkeypatch.setenv("MODEL_HUB_SERVER_HOST", "10.10.20.30")
    monkeypatch.setattr(deploy_script.sys, "platform", "win32")
    url = deploy_script.detect_hub_url(None, "cvat_cvat", port=8082)
    assert url == "http://10.10.20.30:8082"
