"""Unit and HTTP integration tests for SAM 2 interactor, EmbeddingCache, and downloader."""

from __future__ import annotations

import hashlib
import io
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from PIL import Image

import service.app as app_module
from adapters.cvat.converter import binary_mask_to_cvat_interactor_response
from inference.engine import InferenceEngine
from inference.schema import binary_mask_to_polygons, decode_binary_mask_rle
from loaders import _CUSTOM_LOADERS, create_loader, register_loader
from loaders.base import (
    BaseInteractorLoader,
    BaseLoader,
    ImageEmbedding,
    detect_gpu_tensor,
    estimate_tensor_bytes,
    normalize_interactor_prompts,
)
from loaders.sam2_loader import SAM2_MODEL_CONFIGS, Sam2Loader, infer_sam2_model_cfg
from registry.manager import get_model, register_model, update_model, validate_model_record
from scripts.download_sam2_weights import (
    INTEGRATION_CODE_LICENSE,
    SAM2_CODE_LICENSE,
    SAM2_VARIANTS,
    SAM2_WEIGHTS_LICENSE,
    compute_sha256,
    download_sam2_weights,
)
from service.functions import build_cvat_function_metadata
from service.inspector import inspect_weights_in_process
from service.runtime import (
    EmbeddingCache,
    EmbeddingNotFoundError,
    ModelCache,
    PredictionService,
)


def _make_png_bytes(width: int = 64, height: int = 48) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(30, 60, 90)).save(buf, format="PNG")
    return buf.getvalue()


class _FakeInteractorLoader(BaseInteractorLoader):
    """Deterministic fake interactor loader tracking encoder/decoder call counts."""

    encode_calls: int = 0
    decode_calls: int = 0
    embedding_nbytes: int = 1024
    embedding_is_gpu: bool = False

    def __init__(self, model_info: dict[str, Any], models_dir: Path | str | None = None) -> None:
        super().__init__(model_info, models_dir=models_dir)
        self.closed = False

    def encode_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        device: str | None = None,
        **kwargs: Any,
    ) -> ImageEmbedding:
        type(self).encode_calls += 1
        pil_img, _ = self.load_pil_image(source)
        w, h = pil_img.size
        feat = np.zeros((1, 16, 16), dtype=np.float32)
        return ImageEmbedding(
            features={"image_embed": feat},
            orig_hw=(h, w),
            nbytes=type(self).embedding_nbytes,
            device=device or "cpu",
            is_gpu=type(self).embedding_is_gpu,
        )

    def decode_prompts(
        self,
        embedding: ImageEmbedding,
        *,
        pos_points: Any = None,
        neg_points: Any = None,
        obj_bbox: Any = None,
        multimask_output: bool | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        type(self).decode_calls += 1
        norm_pos, norm_neg, norm_bbox = normalize_interactor_prompts(
            pos_points=pos_points,
            neg_points=neg_points,
            obj_bbox=obj_bbox,
        )
        h, w = embedding.orig_hw
        mask = np.zeros((h, w), dtype=np.uint8)

        if norm_bbox is not None:
            x1 = max(0, int(round(norm_bbox[0])))
            y1 = max(0, int(round(norm_bbox[1])))
            x2 = min(w, int(round(norm_bbox[2])))
            y2 = min(h, int(round(norm_bbox[3])))
            if x2 > x1 and y2 > y1:
                mask[y1:y2, x1:x2] = 1

        for px, py in norm_pos:
            cx, cy = int(round(px)), int(round(py))
            x1, x2 = max(0, cx - 5), min(w, cx + 6)
            y1, y2 = max(0, cy - 5), min(h, cy + 6)
            if x2 > x1 and y2 > y1:
                mask[y1:y2, x1:x2] = 1

        for nx, ny in norm_neg:
            cx, cy = int(round(nx)), int(round(ny))
            x1, x2 = max(0, cx - 2), min(w, cx + 3)
            y1, y2 = max(0, cy - 2), min(h, cy + 3)
            if x2 > x1 and y2 > y1:
                mask[y1:y2, x1:x2] = 0

        return {"mask": mask, "score": 0.97, "width": w, "height": h}

    def close(self) -> None:
        self.closed = True


def _reset_fake_loader(
    *,
    nbytes: int = 1024,
    is_gpu: bool = False,
) -> None:
    _FakeInteractorLoader.encode_calls = 0
    _FakeInteractorLoader.decode_calls = 0
    _FakeInteractorLoader.embedding_nbytes = nbytes
    _FakeInteractorLoader.embedding_is_gpu = is_gpu


def test_registry_and_function_metadata_for_interactor_and_detector(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    sam_w = models_dir / "sam2.1_hiera_tiny.pt"
    sam_w.write_bytes(b"PK\x03\x04fake-sam")
    det_w = models_dir / "det.pt"
    det_w.write_bytes(b"fake-det")
    reg_file = tmp_path / "models.json"

    sam_rec = register_model(
        name="atin_model_sam21_tiny_interactor",
        weights=sam_w,
        framework="sam2",
        task="segmentation",
        labels={},
        defaults={"imgsz": 1024, "device": "0"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    assert sam_rec["kind"] == "interactor"
    assert validate_model_record(sam_rec, models_dir=models_dir) == []

    det_rec = register_model(
        name="atin_model_yolo26_det",
        weights=det_w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    assert det_rec["kind"] == "detector"

    sam_fn = build_cvat_function_metadata(sam_rec)
    assert sam_fn["kind"] == "interactor"
    assert sam_fn["output_type"] == "mask"
    assert sam_fn["labels"] == []
    assert sam_fn["min_pos_points"] == 0
    assert sam_fn["min_neg_points"] == 0
    assert sam_fn["startswith_box"] is False
    assert sam_fn["startswith_box_optional"] is True

    det_fn = build_cvat_function_metadata(det_rec)
    assert det_fn["kind"] == "detector"
    assert det_fn["output_type"] == "rectangle"

    with pytest.raises(ValueError, match="Unsupported model kind"):
        update_model("atin_model_sam21_tiny_interactor", kind="unknown", registry_file=reg_file)


def test_converter_mask_rle_and_polygon_fallback_without_cv2(monkeypatch):
    mask = np.zeros((40, 50), dtype=np.uint8)
    mask[10:25, 15:35] = 1
    mask[15:20, 22:28] = 0  # interior hole

    # 1. CVAT mask RLE format: [...rle, left, top, right, bottom]
    mask_resp = binary_mask_to_cvat_interactor_response(mask, output_type="mask")
    assert len(mask_resp["shapes"]) == 1
    shape = mask_resp["shapes"][0]
    assert shape["type"] == "mask"
    assert shape["attributes"] == []
    pts = shape["points"]
    assert len(pts) >= 6
    left, top, right, bottom = pts[-4:]
    assert (left, top, right, bottom) == (15, 10, 34, 24)
    decoded_crop = decode_binary_mask_rle(
        {
            "width": right - left + 1,
            "height": bottom - top + 1,
            "counts": pts[:-4],
        }
    )
    assert np.array_equal(decoded_crop, mask[top : bottom + 1, left : right + 1])

    # 2. Pure-numpy polygon fallback when cv2 is absent
    monkeypatch.setitem(sys.modules, "cv2", None)
    polys = binary_mask_to_polygons(mask, epsilon=1.0, min_area=4.0)
    assert len(polys) == 1
    assert len(polys[0]) >= 4

    poly_resp = binary_mask_to_cvat_interactor_response(mask, output_type="polygon")
    assert len(poly_resp["shapes"]) == 1
    assert poly_resp["shapes"][0]["type"] == "polygon"
    assert len(poly_resp["shapes"][0]["points"]) >= 6

    empty_resp = binary_mask_to_cvat_interactor_response(np.zeros((10, 10), dtype=np.uint8))
    assert empty_resp == {"shapes": []}


def test_http_split_encode_and_decode_endpoints(tmp_path: Path):
    from fastapi.testclient import TestClient

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    sam_w = models_dir / "sam2.1_hiera_tiny.pt"
    sam_w.write_bytes(b"sam2-weights")
    det_w = models_dir / "det.pt"
    det_w.write_bytes(b"det-weights")
    reg_file = tmp_path / "models.json"

    register_model(
        name="sam2_demo",
        weights=sam_w,
        framework="sam2",
        kind="interactor",
        task="segmentation",
        labels={},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    register_model(
        name="det_demo",
        weights=det_w,
        framework="ultralytics",
        kind="detector",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )

    _reset_fake_loader()
    register_loader("sam2", _FakeInteractorLoader)
    try:
        app = app_module.create_app(
            api_key="test-key",
            registry_file=reg_file,
            models_dir=models_dir,
            preload_models=[],
            idle_unload_seconds=0,
            max_embeddings=8,
            max_embedding_mb=10.0,
        )
        headers = {"X-API-Key": "test-key"}
        png_bytes = _make_png_bytes(64, 48)

        with TestClient(app) as client:
            # 1. /interact before encoding -> 428 embedding_not_found
            r_miss = client.post(
                "/v1/models/sam2_demo/interact",
                headers=headers,
                json={"frame_key": "task:1:frame:0:full", "pos_points": [[20, 20]]},
            )
            assert r_miss.status_code == 428
            assert r_miss.json()["detail"]["code"] == "embedding_not_found"
            assert _FakeInteractorLoader.encode_calls == 0

            # 2. /encode caches embedding once
            r_enc = client.post(
                "/v1/models/sam2_demo/encode",
                headers=headers,
                params={"frame_key": "task:1:frame:0:full"},
                files={"file": ("frame.png", png_bytes, "image/png")},
            )
            assert r_enc.status_code == 200
            enc_body = r_enc.json()
            assert enc_body["cached"] is True
            assert enc_body["reused"] is False
            assert (enc_body["width"], enc_body["height"]) == (64, 48)
            assert _FakeInteractorLoader.encode_calls == 1

            # Repeat /encode reuses cached embedding without re-encoding
            r_enc_2 = client.post(
                "/v1/models/sam2_demo/encode",
                headers=headers,
                params={"frame_key": "task:1:frame:0:full"},
                files={"file": ("frame.png", png_bytes, "image/png")},
            )
            assert r_enc_2.status_code == 200
            assert r_enc_2.json()["reused"] is True
            assert _FakeInteractorLoader.encode_calls == 1

            # 3. Click 1 (pos point) + Click 2 (pos + neg point) + Click 3 (box) -> ONLY decode runs
            r_pos = client.post(
                "/v1/models/sam2_demo/interact",
                headers=headers,
                json={
                    "frame_key": "task:1:frame:0:full",
                    "pos_points": [[20, 20]],
                    "neg_points": [],
                },
            )
            assert r_pos.status_code == 200
            pos_shape = r_pos.json()["shapes"][0]
            assert pos_shape["type"] == "mask"
            pts_pos = pos_shape["points"]
            mask_pos = decode_binary_mask_rle(
                {
                    "width": pts_pos[-2] - pts_pos[-4] + 1,
                    "height": pts_pos[-1] - pts_pos[-3] + 1,
                    "counts": pts_pos[:-4],
                }
            )
            assert int(mask_pos.sum()) == 121  # 11x11 square

            r_neg = client.post(
                "/v1/models/sam2_demo/interact",
                headers=headers,
                json={
                    "frame_key": "task:1:frame:0:full",
                    "pos_points": [[20, 20]],
                    "neg_points": [[20, 20]],
                },
            )
            assert r_neg.status_code == 200
            pts_neg = r_neg.json()["shapes"][0]["points"]
            mask_neg = decode_binary_mask_rle(
                {
                    "width": pts_neg[-2] - pts_neg[-4] + 1,
                    "height": pts_neg[-1] - pts_neg[-3] + 1,
                    "counts": pts_neg[:-4],
                }
            )
            assert int(mask_neg.sum()) == 121 - 25  # 5x5 negative patch punched out

            r_box = client.post(
                "/v1/models/sam2_demo/interact",
                headers=headers,
                json={
                    "frame_key": "task:1:frame:0:full",
                    "pos_points": [],
                    "neg_points": [],
                    "obj_bbox": [[5, 6], [25, 26]],
                    "output_type": "polygon",
                },
            )
            assert r_box.status_code == 200
            assert r_box.json()["shapes"][0]["type"] == "polygon"
            assert _FakeInteractorLoader.encode_calls == 1
            assert _FakeInteractorLoader.decode_calls == 3

            # 4. /interact-file encodes+caches+decodes on new frame, then /interact hits cache
            r_ifile = client.post(
                "/v1/models/sam2_demo/interact-file",
                headers=headers,
                params={"frame_key": "task:1:frame:1:full"},
                data={"prompts": json.dumps({"pos_points": [[30, 20]], "neg_points": []})},
                files={"file": ("frame1.png", png_bytes, "image/png")},
            )
            assert r_ifile.status_code == 200
            assert len(r_ifile.json()["shapes"]) == 1
            assert _FakeInteractorLoader.encode_calls == 2
            assert _FakeInteractorLoader.decode_calls == 4

            r_hit_after_ifile = client.post(
                "/v1/models/sam2_demo/interact",
                headers=headers,
                json={"frame_key": "task:1:frame:1:full", "pos_points": [[30, 20]], "neg_points": [[30, 20]]},
            )
            assert r_hit_after_ifile.status_code == 200
            assert _FakeInteractorLoader.encode_calls == 2
            assert _FakeInteractorLoader.decode_calls == 5

            # 5. Empty prompts -> {"shapes": []}; invalid prompts / wrong kinds / missing / disabled
            assert (
                client.post(
                    "/v1/models/sam2_demo/interact",
                    headers=headers,
                    json={"frame_key": "task:1:frame:1:full", "pos_points": [], "neg_points": []},
                ).json()
                == {"shapes": []}
            )
            assert (
                client.post(
                    "/v1/models/sam2_demo/interact",
                    headers=headers,
                    json={"frame_key": "task:1:frame:1:full", "pos_points": [[1]]},
                ).status_code
                == 400
            )
            assert (
                client.post(
                    "/v1/models/sam2_demo/predict-file",
                    headers=headers,
                    files={"file": ("frame.png", png_bytes, "image/png")},
                ).status_code
                == 400
            )
            assert (
                client.post(
                    "/v1/models/det_demo/interact",
                    headers=headers,
                    json={"frame_key": "f0", "pos_points": [[1, 1]]},
                ).status_code
                == 400
            )
            assert (
                client.post(
                    "/v1/models/det_demo/encode",
                    headers=headers,
                    params={"frame_key": "f0"},
                    files={"file": ("frame.png", png_bytes, "image/png")},
                ).status_code
                == 400
            )
            assert (
                client.post(
                    "/v1/models/does_not_exist/interact",
                    headers=headers,
                    json={"frame_key": "f0", "pos_points": [[1, 1]]},
                ).status_code
                == 404
            )

            # Disabled interactor returns 404 (not 428)
            assert (
                client.patch(
                    "/v1/models/sam2_demo",
                    headers=headers,
                    json={"enabled": False},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/v1/models/sam2_demo/interact",
                    headers=headers,
                    json={"frame_key": "task:1:frame:1:full", "pos_points": [[1, 1]]},
                ).status_code
                == 404
            )

            # /v1/system & /health stats + unauthenticated /health redaction
            sys_resp = client.get("/v1/system", headers=headers).json()
            assert "embeddings" in sys_resp
            assert sys_resp["embeddings"]["max_entries"] == 8

            h_auth = client.get("/health", headers=headers).json()
            assert "embedding_cache" in h_auth
            h_anon = client.get("/health").json()
            assert "embedding_cache" not in h_anon
            assert "loaded_models" not in h_anon
    finally:
        _CUSTOM_LOADERS.pop("sam2", None)


def test_embedding_cache_bounds_vram_cap_idle_and_model_lifecycle(tmp_path: Path, monkeypatch):
    cleared: list[str] = []
    fake_torch = SimpleNamespace(
        cuda=SimpleNamespace(
            is_available=lambda: True,
            empty_cache=lambda: cleared.append("empty"),
            ipc_collect=lambda: cleared.append("ipc"),
        )
    )
    monkeypatch.setitem(sys.modules, "torch", fake_torch)

    now = [100.0]
    vram_state = {"other_used": 0, "total": 1000}

    # 1. Count & byte bounds with LRU ordering
    emb_cache = EmbeddingCache(
        max_entries=2,
        max_bytes=250,
        idle_unload_seconds=10.0,
        vram_fraction=0.5,  # 500 bytes shared VRAM cap
        vram_probe=lambda: (vram_state["other_used"], vram_state["total"]),
        clock=lambda: now[0],
    )
    emb_100 = ImageEmbedding(features="a", orig_hw=(10, 10), nbytes=100, is_gpu=False)
    assert emb_cache.put("sam", "f1", emb_100) is True
    assert emb_cache.put("sam", "f2", emb_100) is True
    # Touch f1 so f2 becomes LRU; adding f3 evicts f2
    assert emb_cache.get("sam", "f1") is emb_100
    assert emb_cache.put("sam", "f3", emb_100) is True
    assert emb_cache.get("sam", "f2") is None
    assert emb_cache.get("sam", "f1") is emb_100
    assert emb_cache.get("sam", "f3") is emb_100
    assert emb_cache.stats()["bytes"] == 200

    # Adding 120-byte embedding exceeds max_bytes=250 with f3 (100), so evicts f1 and keeps f3+f4
    emb_120 = ImageEmbedding(features="b", orig_hw=(10, 10), nbytes=120, is_gpu=False)
    assert emb_cache.put("sam", "f4", emb_120) is True
    assert emb_cache.get("sam", "f1") is None
    assert emb_cache.stats()["bytes"] == 220

    # Oversized single embedding > max_bytes is rejected without wiping existing cache
    emb_huge = ImageEmbedding(features="huge", orig_hw=(10, 10), nbytes=300, is_gpu=False)
    assert emb_cache.put("sam", "f_huge", emb_huge) is False
    assert emb_cache.stats()["count"] == 2

    # 2. Shared VRAM cap enforcement with GPU embeddings
    emb_cache.clear()
    vram_state["other_used"] = 350  # cap=500 -> headroom=150
    gpu_100 = ImageEmbedding(features="g1", orig_hw=(10, 10), nbytes=100, device="cuda:0", is_gpu=True)
    assert emb_cache.put("sam", "g1", gpu_100) is True
    assert emb_cache.stats()["vram_bytes"] == 100
    assert emb_cache.stats()["vram_cap_bytes"] == 150

    # Detector loads -> other_used jumps to 460 (headroom=40 < 100) -> enforce_vram_cap evicts g1
    cleared.clear()
    vram_state["other_used"] = 460
    assert emb_cache.enforce_vram_cap() == 1
    assert emb_cache.get("sam", "g1") is None
    assert "empty" in cleared

    # 3. ModelCache integration: model eviction, reload, idle unload, and OOM invalidate embeddings
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    sam_w = models_dir / "sam2.1.pt"
    sam_w.write_bytes(b"sam")
    det_w = models_dir / "det.pt"
    det_w.write_bytes(b"det")
    reg_file = tmp_path / "models.json"
    register_model(
        name="sam_a",
        weights=sam_w,
        framework="sam2",
        kind="interactor",
        task="segmentation",
        labels={},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    register_model(
        name="det_b",
        weights=det_w,
        framework="ultralytics",
        kind="detector",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )

    _reset_fake_loader(nbytes=1024, is_gpu=True)
    register_loader("sam2", _FakeInteractorLoader)
    try:
        vram_state["other_used"] = 0
        vram_state["total"] = 10_000_000
        model_cache = ModelCache(
            max_models=1,
            registry_file=reg_file,
            models_dir=models_dir,
            idle_unload_seconds=5.0,
            idle_check_interval=60.0,
            clock=lambda: now[0],
            max_embeddings=8,
            max_embedding_mb=1.0,
            vram_fraction=0.5,
            vram_probe=lambda: (vram_state["other_used"], vram_state["total"]),
        )
        # Replace det_b engine factory behavior via _FakeInteractorLoader only for sam2; det_b uses lightweight mock
        orig_factory = model_cache._engine_factory

        def mixed_factory(name: str, **kwargs):
            if name == "det_b":
                return SimpleNamespace(
                    model_info=get_model("det_b", registry_file=reg_file),
                    kind="detector",
                    predict_image=lambda img, **kw: {},
                    close=lambda: None,
                )
            return orig_factory(name, **kwargs)

        model_cache._engine_factory = mixed_factory
        svc = PredictionService(model_cache, registry_file=reg_file)
        png = _make_png_bytes()

        # Encode sam_a frame
        svc.encode_image_bytes("sam_a", png, frame_key="k1")
        assert model_cache.embedding_cache.stats()["count"] == 1

        # Idle unload clears both sam_a and its cached GPU embedding
        now[0] += 6.0
        assert model_cache.evict_idle(now=now[0]) == ["sam_a"]
        assert model_cache.embedding_cache.stats()["count"] == 0

        # Evicting sam_a via max_models=1 when det_b loads also invalidates sam_a embeddings
        svc.encode_image_bytes("sam_a", png, frame_key="k2")
        assert model_cache.embedding_cache.stats()["count"] == 1
        model_cache.acquire("det_b")
        assert model_cache.embedding_cache.stats()["count"] == 0

        # OOM clears all cached embeddings
        svc.encode_image_bytes("sam_a", png, frame_key="k3")
        assert model_cache.embedding_cache.stats()["count"] == 1
        model_cache.handle_oom()
        assert model_cache.embedding_cache.stats()["count"] == 0

        # Reload clears embeddings
        svc.encode_image_bytes("sam_a", png, frame_key="k4")
        assert model_cache.embedding_cache.stats()["count"] == 1
        model_cache.reload("sam_a")
        assert model_cache.embedding_cache.stats()["count"] == 0

        model_cache.close()
    finally:
        _CUSTOM_LOADERS.pop("sam2", None)


def test_sam2_loader_local_only_mocked_runtime_and_inspector(tmp_path: Path, monkeypatch):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    missing_info = {
        "name": "sam2_missing",
        "kind": "interactor",
        "framework": "sam2",
        "task": "segmentation",
        "weights": "does_not_exist.pt",
        "labels": {},
    }
    # Never attempts runtime download when local weights file is absent
    with pytest.raises(FileNotFoundError):
        Sam2Loader(missing_info, models_dir=models_dir)

    assert infer_sam2_model_cfg(Path("sam2.1_hiera_tiny.pt")) == SAM2_MODEL_CONFIGS["tiny"]
    assert infer_sam2_model_cfg(Path("custom.pt"), {"variant": "base_plus"}) == SAM2_MODEL_CONFIGS["base_plus"]
    with pytest.raises(ValueError):
        infer_sam2_model_cfg(Path("ambiguous.pt"))

    # Create valid zip checkpoint so inspector passes without downloading or importing sam2
    import zipfile

    ckpt = models_dir / "sam2.1_hiera_tiny.pt"
    with zipfile.ZipFile(ckpt, "w") as zf:
        zf.writestr("data.pkl", b"weights")
    insp = inspect_weights_in_process(ckpt, framework="sam2")
    assert insp["framework"] == "sam2"
    assert insp["task"] == "segmentation"
    assert insp["imgsz"] == 1024

    # Mock torch + sam2 modules to test Sam2Loader encode_image / decode_prompts
    events: list[str] = []

    class _FakeTensor:
        def __init__(self, shape: tuple[int, ...], *, is_cuda: bool = True) -> None:
            self._shape = shape
            self.is_cuda = is_cuda
            self.device = "cuda:0" if is_cuda else "cpu"

        def element_size(self) -> int:
            return 4

        def nelement(self) -> int:
            n = 1
            for dim in self._shape:
                n *= dim
            return n

        def detach(self):
            return self

    class _FakePredictor:
        def __init__(self, model) -> None:
            self.model = model
            self._features = None
            self._orig_hw = None
            self._is_image_set = False
            self._is_batch = False

        def set_image(self, image_np) -> None:
            events.append("set_image")
            h, w = image_np.shape[:2]
            self._orig_hw = [(h, w)]
            self._features = {
                "image_embed": _FakeTensor((1, 256, 64, 64)),
                "high_res_feats": [_FakeTensor((1, 32, 256, 256))],
            }
            self._is_image_set = True

        def predict(self, *, point_coords=None, point_labels=None, box=None, multimask_output=True):
            events.append(f"predict:pts={0 if point_coords is None else len(point_coords)}:box={box is not None}")
            assert self._is_image_set is True
            h, w = self._orig_hw[0]
            mask = np.zeros((1, h, w), dtype=bool)
            mask[0, 5:15, 6:18] = True
            return mask, np.array([0.94], dtype=np.float32), np.zeros((1, 256, 256), dtype=np.float32)

        def reset_predictor(self) -> None:
            events.append("reset")
            self._features = None
            self._orig_hw = None
            self._is_image_set = False

    fake_torch = types.ModuleType("torch")
    fake_torch.device = lambda d: d
    fake_torch.cuda = SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None)

    class _NoGrad:
        def __enter__(self):
            return None

        def __exit__(self, *args):
            return False

    fake_torch.inference_mode = lambda: _NoGrad()
    fake_sam2 = types.ModuleType("sam2")
    fake_build_sam = types.ModuleType("sam2.build_sam")
    fake_build_sam.build_sam2 = lambda cfg, ckpt_path, device=None: {"cfg": cfg, "ckpt": ckpt_path, "device": device}
    fake_pred_mod = types.ModuleType("sam2.sam2_image_predictor")
    fake_pred_mod.SAM2ImagePredictor = _FakePredictor

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "sam2", fake_sam2)
    monkeypatch.setitem(sys.modules, "sam2.build_sam", fake_build_sam)
    monkeypatch.setitem(sys.modules, "sam2.sam2_image_predictor", fake_pred_mod)

    rec = {
        "name": "sam2_mocked",
        "kind": "interactor",
        "framework": "sam2",
        "task": "segmentation",
        "weights": "sam2.1_hiera_tiny.pt",
        "labels": {},
        "defaults": {"imgsz": 1024, "device": "cpu"},
    }
    loader = create_loader(rec, models_dir=models_dir)
    assert isinstance(loader, Sam2Loader)

    img = Image.new("RGB", (32, 24), color=(0, 0, 0))
    emb = loader.encode_image(img)
    assert emb.orig_hw == (24, 32)
    assert emb.is_gpu is True
    assert emb.nbytes == (256 * 64 * 64 + 32 * 256 * 256) * 4
    assert detect_gpu_tensor(emb.features) is True
    assert estimate_tensor_bytes(emb.features) == emb.nbytes

    out1 = loader.decode_prompts(emb, pos_points=[[10, 10]], neg_points=[[2, 2]])
    out2 = loader.decode_prompts(emb, obj_bbox=[[5, 5], [20, 20]])
    assert out1["mask"].shape == (24, 32)
    assert int(out1["mask"].sum()) == 120
    assert int(out2["mask"].sum()) == 120
    assert events == [
        "set_image",
        "reset",
        "predict:pts=2:box=False",
        "reset",
        "predict:pts=0:box=True",
        "reset",
    ]
    loader.close()

    # Non-interactor BaseLoader cannot encode/decode; InferenceEngine delegates kind
    det_loader = _FakeInteractorLoader(rec, models_dir=models_dir)
    assert isinstance(det_loader, BaseLoader)
    reg_file = tmp_path / "eng_reg.json"
    register_model(
        name="sam2_eng",
        weights=ckpt,
        framework="sam2",
        kind="interactor",
        task="segmentation",
        labels={},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    register_loader("sam2", _FakeInteractorLoader)
    try:
        eng = InferenceEngine("sam2_eng", registry_file=reg_file, models_dir=models_dir)
        assert eng.kind == "interactor"
        eng.close()
    finally:
        _CUSTOM_LOADERS.pop("sam2", None)


def test_download_sam2_weights_verify_idempotent_mismatch_and_register(tmp_path: Path):
    assert SAM2_CODE_LICENSE.startswith("Apache-2.0")
    assert SAM2_WEIGHTS_LICENSE.startswith("Apache-2.0")
    assert INTEGRATION_CODE_LICENSE.startswith("MIT")
    assert set(SAM2_VARIANTS) == {"tiny", "small", "base_plus", "large"}

    models_dir = tmp_path / "models"
    reg_file = tmp_path / "models.json"
    payload = b"fake-sam2-checkpoint-payload"
    good_sha = hashlib.sha256(payload).hexdigest()
    opener_calls: list[str] = []

    class _FakeHttpResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()
            return False

    def fake_opener(url: str):
        opener_calls.append(url)
        return _FakeHttpResp(payload)

    # 1. Checksum mismatch deletes .part and leaves no target file
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        download_sam2_weights(
            variant="tiny",
            models_dir=models_dir,
            expected_sha256="0" * 64,
            opener=fake_opener,
        )
    assert not (models_dir / "sam2.1_hiera_tiny.pt").exists()
    assert list(models_dir.glob(".*.part")) == []

    # 2. First valid download + registration
    opener_calls.clear()
    res1 = download_sam2_weights(
        variant="tiny",
        models_dir=models_dir,
        expected_sha256=good_sha,
        register=True,
        registry_file=reg_file,
        opener=fake_opener,
    )
    assert res1["status"] == "downloaded"
    assert len(opener_calls) == 1
    assert compute_sha256(res1["path"]) == good_sha
    rec = get_model(res1["registered_model"], registry_file=reg_file)
    assert rec["kind"] == "interactor"
    assert rec["framework"] == "sam2"

    # 3. Repeat call skips network download cleanly
    res2 = download_sam2_weights(
        variant="tiny",
        models_dir=models_dir,
        expected_sha256=good_sha,
        opener=lambda _url: (_ for _ in ()).throw(AssertionError("Should not re-download")),
    )
    assert res2["status"] == "already_verified"

    # 4. --verify-only verifies existing file without network
    res3 = download_sam2_weights(
        variant="tiny",
        models_dir=models_dir,
        expected_sha256=good_sha,
        verify_only=True,
    )
    assert res3["status"] == "verified"
