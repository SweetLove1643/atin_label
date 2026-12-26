"""Unit tests for scripts.add_model."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import scripts.add_model as add_model_script


def test_slugify_and_build_standard_model_name():
    assert add_model_script.slugify_token("Giao Thông Đô Thị") == "giao_thong_do_thi"
    assert add_model_script.slugify_token("YOLOv8-seg", allow_underscore=False) == "yolov8seg"

    name = add_model_script.build_standard_model_name(
        "Kho Hàng", "YOLO-v8 seg", "Phát hiện hộp"
    )
    assert name == "kho_hang_model_yolov8seg_phat_hien_hop"

    with pytest.raises(ValueError):
        add_model_script.build_standard_model_name("123bad", "yolo26", "person")


def test_validate_standard_model_name_and_infer_framework():
    ok, _ = add_model_script.validate_standard_model_name("atin_model_yolo26_person_detection")
    assert ok is True

    for invalid in (
        "best",
        "model_yolo26_person_detection",
        "Atin_model_yolo26_person",
        "atin-model-yolo26-person",
        "atin_model_yolo_26_person",
    ):
        valid, msg = add_model_script.validate_standard_model_name(invalid)
        assert valid is False
        assert "quy chuan" in msg

    assert add_model_script.infer_framework_from_path(Path("x.pt")) == "ultralytics"
    assert add_model_script.infer_framework_from_path(Path("x.onnx")) == "onnx"
    assert add_model_script.infer_framework_from_path(Path("x.pth")) == "pytorch"
    assert add_model_script.infer_framework_from_path(Path("x.ts")) == "pytorch"
    with pytest.raises(ValueError):
        add_model_script.infer_framework_from_path(Path("x.bin"))


def test_copy_or_move_weight_behaviors(tmp_path: Path):
    src = tmp_path / "src" / "best.pt"
    src.parent.mkdir()
    src.write_bytes(b"weights-v1")
    dst = tmp_path / "models" / "atin_model_yolo26_person_detection.pt"

    action, existed = add_model_script.copy_or_move_weight(src, dst, move=False, overwrite=False)
    assert action == "copied"
    assert existed is False
    assert src.is_file()
    assert dst.read_bytes() == b"weights-v1"

    assert add_model_script.copy_or_move_weight(dst, dst) == ("in_place", True)

    with pytest.raises(FileExistsError):
        add_model_script.copy_or_move_weight(src, dst, overwrite=False)

    src.write_bytes(b"weights-v2")
    action2, existed2 = add_model_script.copy_or_move_weight(src, dst, move=True, overwrite=True)
    assert action2 == "moved"
    assert existed2 is True
    assert not src.exists()
    assert dst.read_bytes() == b"weights-v2"


def test_run_add_model_dry_run_and_non_standard_guard(tmp_path: Path):
    src = tmp_path / "best.pt"
    src.write_bytes(b"pt")
    models_dir = tmp_path / "models"
    models_dir.mkdir()

    parser = add_model_script.build_parser()
    bad_args = parser.parse_args(["--weights", str(src), "--name", "bad_name"])
    with pytest.raises(ValueError, match="quy chuan"):
        add_model_script.run_add_model(bad_args, models_dir=models_dir)

    dry_args = parser.parse_args(
        [
            "--weights",
            str(src),
            "--project",
            "atin",
            "--arch",
            "yolo26",
            "--purpose",
            "person_detection",
            "--imgsz",
            "736x1280",
            "--conf",
            "0.35",
            "--dry-run",
        ]
    )
    res = add_model_script.run_add_model(dry_args, models_dir=models_dir)
    assert res["dry_run"] is True
    assert res["name"] == "atin_model_yolo26_person_detection"
    assert not (models_dir / "atin_model_yolo26_person_detection.pt").exists()


def test_run_add_model_docker_forwarding_deploy_and_overwrite_reload(tmp_path: Path, monkeypatch):
    src = tmp_path / "raw.onnx"
    src.write_bytes(b"onnx-data")
    labels_txt = tmp_path / "labels.txt"
    labels_txt.write_text("person\nvehicle\n", encoding="utf-8")
    cfg_json = tmp_path / "cfg.json"
    cfg_json.write_text(json.dumps({"preset": "yolo_e2e"}), encoding="utf-8")

    models_dir = tmp_path / "models"
    models_dir.mkdir()

    calls: list[tuple[list[str], str | None]] = []
    monkeypatch.setattr(add_model_script, "_is_container_on_network", lambda c, n: True)
    monkeypatch.setattr(add_model_script, "_check_docker_ready", lambda c: (True, ""))
    monkeypatch.setattr(add_model_script.shutil, "which", lambda cmd: "/usr/local/bin/nuctl")

    def fake_run(cmd, cwd=None, check=False):
        calls.append((cmd, cwd))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(add_model_script.subprocess, "run", fake_run)

    reload_calls: list[str] = []

    class _FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_open(req, timeout=None):
        reload_calls.append(req.full_url)
        return _FakeResp()

    monkeypatch.setattr(add_model_script._HTTP_OPENER, "open", fake_open)

    parser = add_model_script.build_parser()
    args = parser.parse_args(
        [
            "--weights",
            str(src),
            "--project",
            "atin",
            "--arch",
            "onnx",
            "--purpose",
            "vehicle_detection",
            "--labels",
            str(labels_txt),
            "--loader-config",
            str(cfg_json),
            "--imgsz",
            "736x1280",
            "--conf",
            "0.4",
            "--device",
            "0",
            "--overwrite",
        ]
    )
    res = add_model_script.run_add_model(args, models_dir=models_dir)
    assert res["deploy_status"] == "deployed"
    assert (models_dir / "atin_model_onnx_vehicle_detection.onnx").is_file()

    assert len(calls) == 2
    (reg_cmd, reg_cwd), (dep_cmd, dep_cwd) = calls
    assert reg_cwd == str(add_model_script._HUB_ROOT)
    assert dep_cwd == str(add_model_script._HUB_ROOT)
    assert reg_cmd[:8] == [
        "docker",
        "exec",
        "-w",
        "/app",
        "-e",
        "PYTHONPATH=/app",
        "cvat_model_hub",
        "python",
    ]
    assert "--imgsz" in reg_cmd and reg_cmd[reg_cmd.index("--imgsz") + 1] == "736x1280"
    # Host file paths were parsed into inline JSON strings before docker exec
    labels_arg = reg_cmd[reg_cmd.index("--labels") + 1]
    assert json.loads(labels_arg) == {"0": "person", "1": "vehicle"}
    cfg_arg = reg_cmd[reg_cmd.index("--loader-config") + 1]
    assert json.loads(cfg_arg) == {"preset": "yolo_e2e"}

    assert dep_cmd[:4] == [sys.executable, "-m", "scripts.deploy_cvat_model", "--model"]
    assert len(reload_calls) == 1
    assert reload_calls[0].endswith("/v1/models/reload")


def test_run_add_model_rollback_on_register_failure(tmp_path: Path, monkeypatch):
    src = tmp_path / "best.pt"
    src.write_bytes(b"pt-bytes")
    models_dir = tmp_path / "models"
    models_dir.mkdir()

    monkeypatch.setattr(add_model_script, "_is_container_on_network", lambda c, n: False)
    monkeypatch.setattr(
        add_model_script.subprocess,
        "run",
        lambda cmd, cwd=None, check=False: SimpleNamespace(returncode=1),
    )

    parser = add_model_script.build_parser()
    # 1. Copy mode -> failed register rolls back (deletes orphan copied file)
    args_copy = parser.parse_args(
        [
            "--weights",
            str(src),
            "--project",
            "atin",
            "--arch",
            "yolo26",
            "--purpose",
            "person_detection",
            "--no-deploy",
        ]
    )
    with pytest.raises(SystemExit):
        add_model_script.run_add_model(args_copy, models_dir=models_dir)
    assert src.is_file()
    assert not (models_dir / "atin_model_yolo26_person_detection.pt").exists()

    # 2. Move mode -> failed register must NOT delete moved file (avoids data loss)
    args_move = parser.parse_args(
        [
            "--weights",
            str(src),
            "--project",
            "atin",
            "--arch",
            "yolo26",
            "--purpose",
            "person_detection",
            "--move",
            "--no-deploy",
        ]
    )
    with pytest.raises(SystemExit):
        add_model_script.run_add_model(args_move, models_dir=models_dir)
    assert not src.exists()
    assert (models_dir / "atin_model_yolo26_person_detection.pt").is_file()


def test_run_add_model_no_deploy_and_allow_custom_name(tmp_path: Path, monkeypatch):
    src = tmp_path / "legacy.pt"
    src.write_bytes(b"pt-bytes")
    models_dir = tmp_path / "models"
    models_dir.mkdir()

    monkeypatch.setattr(add_model_script, "_is_container_on_network", lambda c, n: False)
    monkeypatch.setattr(
        add_model_script.subprocess,
        "run",
        lambda cmd, cwd=None, check=False: SimpleNamespace(returncode=0),
    )

    parser = add_model_script.build_parser()
    args = parser.parse_args(
        [
            "--weights",
            str(src),
            "--name",
            "legacy_custom_name",
            "--allow-custom-name",
            "--no-deploy",
        ]
    )
    res = add_model_script.run_add_model(args, models_dir=models_dir)
    assert res["name"] == "legacy_custom_name"
    assert res["deploy_status"] == "skipped (--no-deploy)"


def test_run_add_model_by_absolute_path_from_outside_cwd(tmp_path: Path):
    src = tmp_path / "best.pt"
    src.write_bytes(b"pt-bytes")
    script_path = add_model_script._HUB_ROOT / "scripts" / "add_model.py"

    proc = subprocess.run(
        [
            sys.executable,
            str(script_path),
            "--weights",
            str(src),
            "--project",
            "atin",
            "--arch",
            "yolo26",
            "--purpose",
            "person_detection",
            "--dry-run",
        ],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "atin_model_yolo26_person_detection" in proc.stdout


def test_run_add_model_docker_preflight_failure_does_not_move_weight(tmp_path: Path, monkeypatch):
    src = tmp_path / "best.pt"
    src.write_bytes(b"pt-bytes")
    models_dir = tmp_path / "models"
    models_dir.mkdir()

    monkeypatch.setattr(add_model_script, "_is_container_on_network", lambda c, n: True)
    monkeypatch.setattr(
        add_model_script,
        "_check_docker_ready",
        lambda c: (False, "ModuleNotFoundError: No module named 'registry.manager'"),
    )

    parser = add_model_script.build_parser()
    args = parser.parse_args(
        [
            "--weights",
            str(src),
            "--project",
            "tsh",
            "--arch",
            "yolo26",
            "--purpose",
            "person_detection",
            "--move",
        ]
    )
    with pytest.raises(SystemExit):
        add_model_script.run_add_model(args, models_dir=models_dir)

    # Original file must NOT have been moved when preflight failed
    assert src.is_file()
    assert not (models_dir / "tsh_model_yolo26_person_detection.pt").exists()


def test_run_add_model_validates_probs_strips_quotes_and_forwards_container_name(tmp_path: Path):
    src = tmp_path / "best.pt"
    src.write_bytes(b"pt-bytes")
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    parser = add_model_script.build_parser()

    bad_conf = parser.parse_args(
        ["--weights", str(src), "--project", "atin", "--arch", "yolo26", "--purpose", "person", "--conf", "1.5"]
    )
    with pytest.raises(ValueError, match="--conf"):
        add_model_script.run_add_model(bad_conf, models_dir=models_dir)

    bad_iou = parser.parse_args(
        ["--weights", str(src), "--project", "atin", "--arch", "yolo26", "--purpose", "person", "--iou", "-0.1"]
    )
    with pytest.raises(ValueError, match="--iou"):
        add_model_script.run_add_model(bad_iou, models_dir=models_dir)

    quoted_dry = parser.parse_args(
        [
            "--weights",
            f'"{src}"',
            "--project",
            "atin",
            "--arch",
            "yolo26",
            "--purpose",
            "person_detection",
            "--container-name",
            "custom_hub_ctr",
            "--dry-run",
        ]
    )
    res = add_model_script.run_add_model(quoted_dry, models_dir=models_dir)
    assert res["dry_run"] is True
    assert res["deploy_cmd"][:4] == [sys.executable, "-m", "scripts.deploy_cvat_model", "--model"]
    assert res["deploy_cmd"][-2:] == ["--container-name", "custom_hub_ctr"]


@pytest.mark.parametrize(
    "script_name",
    [
        "deploy_cvat_model.py",
        "list_models.py",
        "validate_model.py",
        "update_model.py",
        "unregister_model.py",
        "register_model.py",
        "serve.py",
        "predict.py",
        "annotate_cvat.py",
        "undeploy_cvat_model.py",
    ],
)
def test_all_scripts_run_help_by_absolute_path_outside_repo(tmp_path: Path, script_name: str):
    script_path = add_model_script._HUB_ROOT / "scripts" / script_name
    proc = subprocess.run(
        [sys.executable, str(script_path), "--help"],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"{script_name} failed: {proc.stderr}"


def test_prompt_recovers_from_broken_utf8_surrogates(monkeypatch):
    # Case 1: surrogateescape string (Telex + Backspace over SSH) -> press Enter to accept cleaned text
    answers = iter(["p\udce1\udcbaerson_detection", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    assert add_model_script._prompt("Chuc nang", required=True) == "person_detection"

    # Case 2: UnicodeDecodeError raised directly -> re-prompts cleanly
    def fail_then_ok(_prompt):
        state["calls"] += 1
        if state["calls"] == 1:
            raise UnicodeDecodeError("utf-8", b"\xe1\xba", 0, 2, "invalid continuation byte")
        return "person_detection"

    state = {"calls": 0}
    monkeypatch.setattr("builtins.input", fail_then_ok)
    assert add_model_script._prompt("Chuc nang", required=True) == "person_detection"
