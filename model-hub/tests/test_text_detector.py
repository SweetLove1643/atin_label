"""Tests for the text detector and the weight download script. No real weights or network."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import threading
import time
import types
from types import SimpleNamespace

import pytest
from PIL import Image

import loaders.yolo_world_loader as yolo_world_module
from loaders import create_loader
from registry.manager import get_model, register_model
from scripts import download_weights
from service.app import create_app
from service.functions import build_cvat_function_metadata


class _FakeWorldModel:
    """Mimics ultralytics.YOLOWorld: results use the class names set on the shared network."""

    instances: list["_FakeWorldModel"] = []

    def __init__(self, path: str) -> None:
        self.model = SimpleNamespace(model=[SimpleNamespace(nc=80)], names={0: "old"}, txt_feats=None)
        self.predictor = None
        self.instances.append(self)

    def set_classes(self, *_args) -> None:
        raise AssertionError("set_classes may download CLIP and must not be called")

    def predict(self, source, **_kwargs):
        before = self.model.names
        time.sleep(0.01)
        assert self.model.names is before, "prompts changed during a prediction"
        assert self.model.model[-1].nc == len(before) == len(self.model.txt_feats)
        count = len(before)
        boxes = SimpleNamespace(
            xyxy=[[1.0 + i, 2.0, 20.0 + i, 30.0] for i in range(count)],
            conf=[0.5] * count,
            cls=list(range(count)),
        )
        return [
            SimpleNamespace(
                orig_shape=(48, 64), boxes=boxes, masks=None, names=before, path="image.jpg"
            )
        ]


@pytest.fixture
def world(tmp_path, monkeypatch):
    encoded: list[tuple[str, ...]] = []

    def fake_encoder(path):
        assert path.name == "clip.pt"

        def encode(prompts):
            encoded.append(tuple(prompts))
            return list(prompts)

        return encode

    monkeypatch.setitem(
        sys.modules, "ultralytics", types.SimpleNamespace(YOLOWorld=_FakeWorldModel, YOLO=None)
    )
    monkeypatch.setattr(yolo_world_module, "ClipTextEncoder", fake_encoder)
    _FakeWorldModel.instances.clear()

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "world.pt").write_bytes(b"x")
    (models_dir / "clip.pt").write_bytes(b"x")
    (models_dir / "plain.pt").write_bytes(b"x")
    registry = tmp_path / "models.json"
    record = register_model(
        "text_model",
        models_dir / "world.pt",
        "yolo_world",
        "detection",
        loader_config={"text_encoder": "clip.pt"},
        registry_file=registry,
        models_dir=models_dir,
    )
    return SimpleNamespace(
        models_dir=models_dir, registry=registry, record=record, encoded=encoded
    )


def _image() -> Image.Image:
    return Image.new("RGB", (64, 48))


def test_metadata_flags_text_detector_only(world):
    metadata = build_cvat_function_metadata(world.record)
    assert metadata["kind"] == "detector"
    assert metadata["supports_text_prompts"] is True
    assert metadata["labels"] == []
    plain = {"name": "p", "framework": "ultralytics", "task": "detection", "labels": {"0": "car"}}
    assert build_cvat_function_metadata(plain)["supports_text_prompts"] is False


def test_loader_labels_results_with_prompts_and_reuses_encoding(world):
    loader = create_loader(world.record, models_dir=world.models_dir)
    for _ in range(2):
        result = loader.predict_image(_image(), text_prompts=["red car", "helmet"])
        assert [d["class_name"] for d in result["detections"]] == ["red car", "helmet"]
    assert world.encoded == [("red car", "helmet")]
    with pytest.raises(ValueError, match="requires text_prompts"):
        loader.predict_image(_image())


def test_concurrent_calls_keep_their_own_prompts(world):
    loader = create_loader(world.record, models_dir=world.models_dir)
    failures: list[object] = []

    def run(prompts):
        try:
            for _ in range(5):
                result = loader.predict_image(_image(), text_prompts=prompts)
                names = [d["class_name"] for d in result["detections"]]
                if names != prompts:
                    failures.append(names)
        except BaseException as exc:
            failures.append(exc)

    threads = [
        threading.Thread(target=run, args=([f"p{i}-{j}" for j in range(i + 1)],)) for i in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failures == []


@pytest.mark.parametrize("encoder", [None, "../clip.pt", "missing.pt"])
def test_loader_requires_local_text_encoder(world, encoder):
    record = {**world.record, "loader_config": {"text_encoder": encoder}}
    with pytest.raises((ValueError, FileNotFoundError)):
        create_loader(record, models_dir=world.models_dir)
    assert _FakeWorldModel.instances == []


def test_predict_file_endpoint_with_text_prompts(world):
    from fastapi.testclient import TestClient

    register_model(
        "plain_model",
        world.models_dir / "plain.pt",
        "ultralytics",
        "detection",
        labels={"0": "car"},
        registry_file=world.registry,
        models_dir=world.models_dir,
    )
    sys.modules["ultralytics"].YOLO = _FakeWorldModel
    app = create_app(
        allow_no_key=True, registry_file=world.registry, models_dir=world.models_dir
    )
    buffer = io.BytesIO()
    _image().save(buffer, format="PNG")

    def post(client, prompts, model="text_model"):
        data = {} if prompts is None else {"text_prompts": prompts}
        return client.post(
            f"/v1/models/{model}/predict-file?format=cvat",
            files={"file": ("frame.png", buffer.getvalue(), "image/png")},
            data=data,
        )

    with TestClient(app) as client:
        response = post(client, json.dumps([" helmet ", "helmet", "dog"]))
        assert response.status_code == 200, response.text
        assert [item["label"] for item in response.json()] == ["helmet", "dog"]
        assert response.json()[0]["confidence"] == "0.500000"

        invalid = [None, "not json", "null", "[]", '"car"', "[1]", '[" "]']
        invalid += [json.dumps(["x" * 65]), json.dumps([f"p{i}" for i in range(11)])]
        for prompts in invalid:
            response = post(client, prompts)
            assert response.status_code == 400, (prompts, response.text)
        response = post(client, '["dog"]', model="plain_model")
        assert response.status_code == 400
        assert "does not support text prompts" in response.text


def _opener(payload: bytes, calls: list[str]):
    def open_url(url):
        calls.append(url)
        return io.BytesIO(payload)

    return open_url


def test_download_checks_published_hash(tmp_path):
    payload = b"weights"
    digest = hashlib.sha256(payload).hexdigest()
    calls: list[str] = []
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        download_weights.fetch_file(
            "a.pt", "http://x/a.pt", "0" * 64, tmp_path, opener=_opener(payload, calls)
        )
    assert list(tmp_path.iterdir()) == []

    args = ("a.pt", "http://x/a.pt", digest, tmp_path)
    assert download_weights.fetch_file(*args, opener=_opener(payload, calls))[2] == "downloaded"
    assert download_weights.fetch_file(*args, opener=_opener(payload, calls))[2] == "verified"
    assert len(calls) == 2


def test_download_records_unpublished_hash_once(tmp_path):
    calls: list[str] = []
    args = ("a.pt", "http://x/a.pt", None, tmp_path)
    download_weights.fetch_file(*args, opener=_opener(b"one", calls))
    assert (tmp_path / "a.pt.sha256").read_text().split()[0] == hashlib.sha256(b"one").hexdigest()
    (tmp_path / "a.pt").write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        download_weights.fetch_file(*args, verify_only=True)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        download_weights.fetch_file(*args, force=True, opener=_opener(b"two", calls))
    assert (tmp_path / "a.pt").read_bytes() == b"changed"


def test_install_bundle_registers_in_the_service_registry(tmp_path, monkeypatch):
    registry = tmp_path / "data" / "models.json"
    monkeypatch.setenv("MODEL_HUB_REGISTRY_FILE", str(registry))
    monkeypatch.setitem(
        download_weights.BUNDLES["text-small"],
        "files",
        [("yolov8s-worldv2.pt", "http://x/w", None), ("ViT-B-32.pt", "http://x/c", None)],
    )
    models_dir = tmp_path / "models"
    result = download_weights.install_bundle(
        "text-small", models_dir=models_dir, opener=_opener(b"w", [])
    )
    record = get_model(result["model"], registry_file=registry)
    assert record["framework"] == "yolo_world"
    assert record["weights"].endswith("yolov8s-worldv2.pt")
    assert record["loader_config"] == {"text_encoder": "ViT-B-32.pt"}
