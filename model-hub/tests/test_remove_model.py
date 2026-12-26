"""Unit tests for scripts.remove_model."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.remove_model as remove_model_script
from registry.manager import list_models, register_model


def _setup_sample_model(tmp_path: Path, name: str = "atin_model_yolo26_person_detection"):
    models_dir = tmp_path / "models"
    models_dir.mkdir(exist_ok=True)
    weights = models_dir / f"{name}.pt"
    weights.write_bytes(b"pt-data")
    reg_file = tmp_path / "registry" / "models.json"
    register_model(
        name=name,
        weights=weights,
        framework="ultralytics",
        task="detection",
        labels={"0": "person"},
        registry_file=reg_file,
        models_dir=models_dir,
    )
    nuclio_root = tmp_path / "nuclio_functions"
    bundle_dir = nuclio_root / f"mh-{name.replace('_', '-')}"
    bundle_dir.mkdir(parents=True, exist_ok=True)
    (bundle_dir / "function.yaml").write_text("metadata:\n", encoding="utf-8")
    return reg_file, models_dir, nuclio_root, weights, bundle_dir


def test_refuses_delete_weights_without_yes_and_dry_run_is_safe(tmp_path: Path):
    reg_file, models_dir, nuclio_root, weights, bundle_dir = _setup_sample_model(tmp_path)
    parser = remove_model_script.build_parser()

    args_no_yes = parser.parse_args(
        ["--model", "atin_model_yolo26_person_detection", "--delete-weights"]
    )
    with pytest.raises(SystemExit):
        remove_model_script.run_remove_model(
            args_no_yes,
            registry_file=reg_file,
            models_dir=models_dir,
            nuclio_root=nuclio_root,
        )
    assert weights.is_file()
    assert len(list_models(registry_file=reg_file)) == 1

    args_dry = parser.parse_args(
        ["--model", "atin_model_yolo26_person_detection", "--delete-weights", "--dry-run"]
    )
    res = remove_model_script.run_remove_model(
        args_dry,
        registry_file=reg_file,
        models_dir=models_dir,
        nuclio_root=nuclio_root,
    )
    assert res["dry_run"] is True
    assert res["delete_weights"] is True
    assert weights.is_file()
    assert bundle_dir.is_dir()
    assert len(list_models(registry_file=reg_file)) == 1


def test_remove_model_default_keeps_weights_and_auto_fallbacks_namespace(
    tmp_path: Path, monkeypatch
):
    reg_file, models_dir, nuclio_root, weights, bundle_dir = _setup_sample_model(tmp_path)
    calls: list[list[str]] = []

    monkeypatch.setattr(remove_model_script.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")

    def fake_run(cmd, cwd=None, capture_output=False, text=False, check=False):
        calls.append(cmd)
        # Simulate function not in 'nuclio' namespace, found in 'cvat' namespace
        if cmd[:3] == ["nuctl", "delete", "function"] and "nuclio" in cmd:
            return SimpleNamespace(returncode=1, stdout="", stderr="not found")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(remove_model_script.subprocess, "run", fake_run)

    reload_urls: list[str] = []

    class _FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_open(req, timeout=None):
        reload_urls.append(req.full_url)
        assert list_models(registry_file=reg_file) == []
        return _FakeResp()

    monkeypatch.setattr(remove_model_script._HTTP_OPENER, "open", fake_open)

    parser = remove_model_script.build_parser()
    args = parser.parse_args(["--model", "atin_model_yolo26_person_detection"])
    res = remove_model_script.run_remove_model(
        args,
        registry_file=reg_file,
        models_dir=models_dir,
        nuclio_root=nuclio_root,
    )

    assert res["nuclio_status"] == "deleted (namespace=cvat)"
    assert "removed" in res["image_status"]
    assert res["registry_status"] == "removed"
    assert "kept" in res["weights_status"]
    assert weights.is_file()
    assert not bundle_dir.exists()
    assert list_models(registry_file=reg_file) == []
    assert any(c[:2] == ["docker", "rmi"] for c in calls)
    assert len(reload_urls) == 1


def test_remove_model_delete_weights_yes_and_keep_registry(tmp_path: Path, monkeypatch):
    reg_file, models_dir, nuclio_root, weights, bundle_dir = _setup_sample_model(tmp_path)

    monkeypatch.setattr(remove_model_script.shutil, "which", lambda cmd: None)
    monkeypatch.setattr(
        remove_model_script._HTTP_OPENER,
        "open",
        lambda req, timeout=None: (_ for _ in ()).throw(OSError("offline")),
    )

    parser = remove_model_script.build_parser()
    # First test --keep-registry --keep-files keeps everything
    args_keep = parser.parse_args(
        [
            "--model",
            "atin_model_yolo26_person_detection",
            "--keep-registry",
            "--keep-image",
            "--keep-files",
        ]
    )
    res_keep = remove_model_script.run_remove_model(
        args_keep,
        registry_file=reg_file,
        models_dir=models_dir,
        nuclio_root=nuclio_root,
    )
    assert res_keep["registry_status"].startswith("kept")
    assert weights.is_file()
    assert bundle_dir.is_dir()

    # Now delete weights with --delete-weights --yes
    args_del = parser.parse_args(
        [
            "--model",
            "atin_model_yolo26_person_detection",
            "--delete-weights",
            "--yes",
        ]
    )
    res_del = remove_model_script.run_remove_model(
        args_del,
        registry_file=reg_file,
        models_dir=models_dir,
        nuclio_root=nuclio_root,
    )
    assert res_del["registry_status"] == "removed"
    assert res_del["weights_status"].startswith("DELETED")
    assert not weights.exists()
    assert not bundle_dir.exists()
    assert list_models(registry_file=reg_file) == []


def test_run_remove_model_by_absolute_path_from_outside_cwd(tmp_path: Path):
    reg_file, _models_dir, _nuclio_root, _weights, _bundle_dir = _setup_sample_model(
        tmp_path,
        name="model_yolo26_person_detection",
    )
    outside_cwd = tmp_path / "outside"
    outside_cwd.mkdir()

    script_path = remove_model_script._HUB_ROOT / "scripts" / "remove_model.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--model",
            "model_yolo26_person_detection",
            "--registry-file",
            str(reg_file),
            "--dry-run",
        ],
        cwd=str(outside_cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "model_yolo26_person_detection" in proc.stdout
    assert "[DRY-RUN]" in proc.stdout
    assert len(list_models(registry_file=reg_file)) == 1


def test_safe_input_recovers_from_broken_utf8_surrogates(monkeypatch):
    answers = iter(["m\udce1\udcbaodel", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    assert remove_model_script._safe_input("Chon model: ") == "model"
