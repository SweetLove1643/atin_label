"""Regression tests for service.app request schemas and FastAPI body binding."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import service.app as app_module

_HAS_FASTAPI = importlib.util.find_spec("fastapi") is not None


def test_app_avoids_future_annotations_and_exports_schemas():
    src = Path(app_module.__file__).read_text(encoding="utf-8")
    assert "from __future__ import annotations" not in src
    assert app_module.PredictRequest is not None
    assert app_module.ReloadRequest is not None


def test_predict_request_accepts_nuclio_payload_and_ignores_extra():
    req = app_module.PredictRequest(
        image="YWJj",
        threshold=0.35,
        format="cvat",
        output_type="rectangle",
        conv_mask_to_poly=True,
    )
    assert req.image == "YWJj"
    assert req.threshold == 0.35
    assert req.format == "cvat"
    assert req.output_type == "rectangle"


def test_predict_request_accepts_flexible_imgsz_and_rejects_invalid():
    from pydantic import ValidationError

    assert app_module.PredictRequest(image="YWJj", imgsz=1280).imgsz == 1280
    assert app_module.PredictRequest(image="YWJj", imgsz=[736, 1280]).imgsz == [736, 1280]
    assert app_module.PredictRequest(image="YWJj", imgsz="736x1280").imgsz == [736, 1280]

    with pytest.raises(ValidationError):
        app_module.PredictRequest(image="YWJj", imgsz=16)


@pytest.mark.skipif(not _HAS_FASTAPI, reason="fastapi not installed in this environment")
def test_fastapi_predict_reads_json_body_not_query():
    from fastapi.testclient import TestClient

    app = app_module.create_app(preload_models=[])
    client = TestClient(app)
    resp = client.post(
        "/v1/models/nonexistent_model/predict",
        json={
            "image": "YWJj",
            "threshold": 0.35,
            "format": "cvat",
            "output_type": "rectangle",
        },
    )
    # Invalid base64/missing model must NOT fail with 422 missing query payload
    assert resp.status_code != 422
