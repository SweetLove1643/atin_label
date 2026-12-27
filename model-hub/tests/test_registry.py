"""Unit tests for registry.manager."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from registry.manager import (
    REGISTRY_FILE,
    ensure_registry_file,
    get_default_registry_file,
    get_model,
    get_model_defaults,
    imgsz_to_hw,
    list_models,
    normalize_imgsz,
    parse_labels_spec,
    read_registry,
    register_model,
    unregister_model,
    update_model,
    validate_model_record,
)


def test_read_existing_production_registry(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "model_yolo26_person_detection.pt").write_bytes(b"fake-weights")

    reg_file = tmp_path / "registry" / "models.json"
    reg_file.parent.mkdir(parents=True)
    reg_file.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "id": "adfaca4e-ef92-40cd-a7c8-828cff3087c6",
                        "name": "model_yolo26_person_detection",
                        "framework": "ultralytics",
                        "task": "detection",
                        "weights": "model_yolo26_person_detection.pt",
                        "labels": {"0": "person"},
                        "created_at": "2026-12-07T08:35:50.577802+00:00",
                        "display_name": "Person_Detection",
                        "defaults": {
                            "conf": 0.25,
                            "iou": 0.45,
                            "imgsz": 640,
                            "device": "0",
                        },
                    }
                ]
            },
            indent=4,
        ),
        encoding="utf-8",
    )

    data = read_registry(reg_file)
    assert "models" in data
    assert len(data["models"]) >= 1
    first = get_model("model_yolo26_person_detection", registry_file=reg_file)
    assert first["id"] == "adfaca4e-ef92-40cd-a7c8-828cff3087c6"
    assert first["framework"] == "ultralytics"
    assert first["task"] == "detection"
    assert validate_model_record(first, models_dir=models_dir) == []


def test_register_utf8_and_duplicate_and_overwrite(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    weights = models_dir / "detector_vn.pt"
    weights.write_bytes(b"fake-weights")
    reg_file = tmp_path / "registry" / "models.json"

    rec = register_model(
        name="detector_vn",
        weights=weights,
        framework="ultralytics",
        task="detection",
        labels={"0": "người", "1": "xe máy"},
        display_name="Phát hiện người",
        defaults={"conf": 0.4, "device": "0"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    assert rec["weights"] == "detector_vn.pt"
    assert rec["labels"]["0"] == "người"
    assert len(list_models(registry_file=reg_file)) == 1

    with pytest.raises(ValueError, match="already registered"):
        register_model(
            name="detector_vn",
            weights=weights,
            framework="ultralytics",
            task="detection",
            registry_file=reg_file,
            models_dir=models_dir,
        )

    updated = register_model(
        name="detector_vn",
        weights=weights,
        framework="ultralytics",
        task="segmentation",
        labels={"0": "người"},
        overwrite=True,
        registry_file=reg_file,
        models_dir=models_dir,
    )
    assert updated["id"] == rec["id"]
    assert updated["created_at"] == rec["created_at"]
    assert updated["task"] == "segmentation"
    assert "updated_at" in updated


def test_reject_weights_outside_models_dir(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    outside = tmp_path / "outside.pt"
    outside.write_bytes(b"outside")
    reg_file = tmp_path / "registry" / "models.json"

    with pytest.raises(ValueError, match="centralized models folder"):
        register_model(
            name="bad_model",
            weights=outside,
            framework="ultralytics",
            task="detection",
            registry_file=reg_file,
            models_dir=models_dir,
        )


def test_update_and_unregister_keeps_or_deletes_weights(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w1 = models_dir / "m1.onnx"
    w1.write_bytes(b"onnx")
    reg_file = tmp_path / "models.json"

    register_model(
        name="m1",
        weights=w1,
        framework="onnx",
        task="detection",
        labels={"0": "person"},
        defaults={"conf": 0.3},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    upd = update_model(
        "m1",
        display_name="M1 ONNX",
        defaults={"iou": 0.5},
        loader_config={"preset": "yolo_e2e"},
        registry_file=reg_file,
    )
    assert upd["display_name"] == "M1 ONNX"
    assert get_model_defaults(upd) == {"conf": 0.3, "iou": 0.5, "imgsz": 640, "device": None}
    assert upd["loader_config"] == {"preset": "yolo_e2e"}

    unregister_model("m1", delete_weights=False, registry_file=reg_file, models_dir=models_dir)
    assert w1.is_file()
    with pytest.raises(KeyError):
        get_model("m1", registry_file=reg_file)

    register_model(
        name="m1",
        weights=w1,
        framework="onnx",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    unregister_model("m1", delete_weights=True, registry_file=reg_file, models_dir=models_dir)
    assert not w1.is_file()


def test_validate_and_parse_labels(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    bad_record = {
        "id": "123",
        "name": "missing_w",
        "framework": "unknown_fw",
        "task": "detection",
        "weights": "../escape.pt",
        "labels": {},
    }
    errors = validate_model_record(bad_record, models_dir=models_dir)
    assert any("Unsupported framework" in e for e in errors)
    assert any("escapes centralized models dir" in e for e in errors)

    assert parse_labels_spec("person, car , bike") == {"0": "person", "1": "car", "2": "bike"}
    json_file = tmp_path / "labels.json"
    json_file.write_text(json.dumps(["cat", "dog"]), encoding="utf-8")
    assert parse_labels_spec(str(json_file)) == {"0": "cat", "1": "dog"}

    txt_file = tmp_path / "labels.txt"
    txt_file.write_text("helmet\nvest\n", encoding="utf-8")
    assert parse_labels_spec(str(txt_file)) == {"0": "helmet", "1": "vest"}


def test_imgsz_normalization_validation_and_fallbacks(tmp_path: Path):
    assert normalize_imgsz(640) == 640
    assert normalize_imgsz("1280") == 1280
    assert normalize_imgsz("736x1280") == [736, 1280]
    assert normalize_imgsz("736, 1280") == [736, 1280]
    assert normalize_imgsz("[736, 1280]") == [736, 1280]
    assert normalize_imgsz([640, 640]) == 640
    assert normalize_imgsz([736, 1280]) == [736, 1280]

    assert imgsz_to_hw(1280) == (1280, 1280)
    assert imgsz_to_hw([736, 1280]) == (736, 1280)

    for bad in (16, True, False, None, [640, 640, 3], "abc"):
        with pytest.raises(ValueError):
            normalize_imgsz(bad)

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "rect.pt"
    w.write_bytes(b"pt")
    reg_file = tmp_path / "models.json"

    rec = register_model(
        name="rect_model",
        weights=w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        defaults={"imgsz": [736, 1280], "conf": 0.4},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    assert rec["defaults"]["imgsz"] == [736, 1280]
    assert get_model_defaults(rec)["imgsz"] == [736, 1280]

    # Top-level imgsz fallback when user edits JSON directly
    top_level_rec = {
        "id": "x",
        "name": "manual",
        "framework": "ultralytics",
        "task": "detection",
        "weights": "rect.pt",
        "labels": {"0": "person"},
        "imgsz": 1280,
    }
    assert get_model_defaults(top_level_rec)["imgsz"] == 1280
    assert validate_model_record(top_level_rec, models_dir=models_dir) == []

    bad_defaults_rec = dict(top_level_rec, defaults={"imgsz": 16, "conf": 1.5})
    errs = validate_model_record(bad_defaults_rec, models_dir=models_dir)
    assert any("defaults.imgsz" in e for e in errs)
    assert any("defaults.conf" in e for e in errs)


def test_registry_lock_prevents_concurrent_lost_updates_and_duplicates(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    reg_file = tmp_path / "registry" / "models.json"

    # 1. Parallel distinct registrations -> all records must survive in models.json
    num_models = 8
    barrier_distinct = threading.Barrier(num_models)
    errors_distinct: list[BaseException] = []

    def _register_distinct(idx: int) -> None:
        w = models_dir / f"model_{idx}.pt"
        w.write_bytes(f"w-{idx}".encode("utf-8"))
        barrier_distinct.wait(timeout=5.0)
        try:
            register_model(
                name=f"model_{idx}",
                weights=w,
                framework="ultralytics",
                task="detection",
                labels={"0": "person"},
                registry_file=reg_file,
                models_dir=models_dir,
            )
        except BaseException as exc:
            errors_distinct.append(exc)

    threads = [threading.Thread(target=_register_distinct, args=(i,)) for i in range(num_models)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)
    assert errors_distinct == []
    assert len(list_models(registry_file=reg_file)) == num_models

    # 2. Parallel duplicate registrations -> exactly one succeeds, others raise ValueError
    dup_weight = models_dir / "dup.pt"
    dup_weight.write_bytes(b"dup")
    barrier_dup = threading.Barrier(4)
    outcomes: list[str] = []
    outcomes_lock = threading.Lock()

    def _register_dup() -> None:
        barrier_dup.wait(timeout=5.0)
        try:
            register_model(
                name="race_model",
                weights=dup_weight,
                framework="ultralytics",
                task="detection",
                labels={"0": "person"},
                registry_file=reg_file,
                models_dir=models_dir,
            )
            status = "ok"
        except ValueError:
            status = "duplicate"
        with outcomes_lock:
            outcomes.append(status)

    dup_threads = [threading.Thread(target=_register_dup) for _ in range(4)]
    for t in dup_threads:
        t.start()
    for t in dup_threads:
        t.join(timeout=10.0)
    assert outcomes.count("ok") == 1
    assert outcomes.count("duplicate") == 3


def test_registry_enabled_version_validation_and_move_to_trash(tmp_path: Path):
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "m_trash.pt"
    w.write_bytes(b"pt-bytes")
    reg_file = tmp_path / "models.json"

    rec = register_model(
        name="m_trash",
        weights=w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        enabled=False,
        version=1,
        versions=[{"version": 1, "weights": "m_trash.pt"}],
        sha256="abc123",
        registry_file=reg_file,
        models_dir=models_dir,
    )
    assert rec["enabled"] is False
    assert rec["version"] == 1
    assert rec["sha256"] == "abc123"

    with pytest.raises(ValueError, match="enabled must be a boolean"):
        update_model("m_trash", enabled="yes", registry_file=reg_file)
    with pytest.raises(ValueError, match="defaults.conf"):
        update_model("m_trash", defaults={"conf": 1.5}, registry_file=reg_file)
    with pytest.raises(ValueError, match="defaults.iou"):
        update_model("m_trash", defaults={"iou": True}, registry_file=reg_file)

    upd = update_model("m_trash", enabled=True, registry_file=reg_file)
    assert upd["enabled"] is True

    unregister_model(
        "m_trash",
        delete_weights=True,
        move_to_trash=True,
        registry_file=reg_file,
        models_dir=models_dir,
    )
    assert not w.exists()
    trashed = list((models_dir / ".trash").glob("*_m_trash.pt"))
    assert len(trashed) == 1
    assert trashed[0].read_bytes() == b"pt-bytes"


def test_env_registry_file_default_override_and_ensure(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("MODEL_HUB_REGISTRY_FILE", raising=False)
    assert get_default_registry_file() == REGISTRY_FILE

    monkeypatch.setenv("MODEL_HUB_REGISTRY_FILE", "   ")
    assert get_default_registry_file() == REGISTRY_FILE

    custom_reg = tmp_path / "persistent" / "registry" / "models.json"
    monkeypatch.setenv("MODEL_HUB_REGISTRY_FILE", str(custom_reg))
    assert get_default_registry_file() == custom_reg

    created_path = ensure_registry_file()
    assert created_path == custom_reg
    assert custom_reg.is_file()
    assert read_registry() == {"models": []}

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    w = models_dir / "env_model.pt"
    w.write_bytes(b"pt-data")

    register_model(
        name="env_model",
        weights=w,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        models_dir=models_dir,
    )
    assert [m["name"] for m in list_models()] == ["env_model"]

    # Calling ensure_registry_file again must NOT overwrite existing models
    ensure_registry_file()
    assert get_model("env_model")["name"] == "env_model"

    update_model("env_model", display_name="Env Model")
    assert get_model("env_model")["display_name"] == "Env Model"

    unregister_model("env_model", models_dir=models_dir)
    assert list_models() == []

    dir_path = tmp_path / "dir_as_registry"
    dir_path.mkdir()
    with pytest.raises(IsADirectoryError):
        ensure_registry_file(dir_path)
