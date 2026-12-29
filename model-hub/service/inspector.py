"""Isolated weight file structure validation and metadata inspection."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any, Callable

from registry.manager import (
    SUPPORTED_FRAMEWORKS,
    ImgSize,
    normalize_imgsz,
)
from service.config import (
    DEFAULT_INSPECT_MEMORY_MB,
    DEFAULT_INSPECT_TIMEOUT_SECONDS,
)
from service.naming import infer_framework_from_path

HUB_ROOT = Path(__file__).resolve().parents[1]

ULTRALYTICS_TASK_MAP = {
    "detect": "detection",
    "segment": "segmentation",
    "pose": "pose",
    "classify": "classification",
}
_ULTRALYTICS_TASK_MAP = ULTRALYTICS_TASK_MAP
_TASK_TO_ULTRALYTICS = {v: k for k, v in ULTRALYTICS_TASK_MAP.items()}


class InspectionError(RuntimeError):
    """Base error raised when inspecting a weight file fails."""


class DamagedWeightFileError(InspectionError):
    """Raised when a weight file is empty, truncated, corrupt, or unreadable."""


class InspectionTimeoutError(InspectionError):
    """Raised when weight inspection exceeds its configured wall-clock timeout."""


class InspectionMemoryError(InspectionError):
    """Raised when weight inspection exhausts its configured memory limit."""


class InspectionRuntimeUnavailableError(RuntimeError):
    """Raised when the required ML runtime package for inspection is not installed."""


def _extract_ultralytics_imgsz(model: Any) -> ImgSize | None:
    """Extract training/override imgsz from an Ultralytics YOLO object."""
    candidates: list[Any] = []
    ckpt = getattr(model, "ckpt", None)
    if isinstance(ckpt, dict):
        train_args = ckpt.get("train_args")
        if isinstance(train_args, dict) and "imgsz" in train_args:
            candidates.append(train_args["imgsz"])
    overrides = getattr(model, "overrides", None)
    if isinstance(overrides, dict) and "imgsz" in overrides:
        candidates.append(overrides["imgsz"])

    for cand in candidates:
        if cand is None:
            continue
        try:
            return normalize_imgsz(cand)
        except ValueError:
            continue
    return None


def validate_weight_file_structure(weights_path: Path, framework: str) -> None:
    """Perform fast structural checks on a weight file before deep loading."""
    path = Path(weights_path)
    if not path.is_file():
        raise FileNotFoundError(f"Weight file not found: {path}")

    size = path.stat().st_size
    if size <= 0:
        raise DamagedWeightFileError(f"Weight file '{path.name}' is empty (0 bytes)")

    suffix = path.suffix.lower()
    if framework == "onnx" or suffix == ".onnx":
        return

    if framework in ("ultralytics", "pytorch", "sam2"):
        with open(path, "rb") as f:
            header = f.read(16)

        if header.startswith(b"PK\x03\x04") or zipfile.is_zipfile(path):
            try:
                with zipfile.ZipFile(path, "r") as zf:
                    names = zf.namelist()
                    if not names:
                        raise DamagedWeightFileError(
                            f"Checkpoint archive '{path.name}' contains no entries"
                        )
                    bad_member = zf.testzip()
                    if bad_member is not None:
                        raise DamagedWeightFileError(
                            f"Corrupt ZIP member '{bad_member}' in '{path.name}'"
                        )
            except DamagedWeightFileError:
                raise
            except (zipfile.BadZipFile, EOFError, OSError, zlib.error) as exc:
                raise DamagedWeightFileError(
                    f"Damaged checkpoint archive '{path.name}': {exc}"
                ) from exc
            return

        if tarfile.is_tarfile(path):
            try:
                with tarfile.open(path, "r:*") as tf:
                    members = tf.getmembers()
                    if not members:
                        raise DamagedWeightFileError(
                            f"Checkpoint tar archive '{path.name}' contains no entries"
                        )
            except DamagedWeightFileError:
                raise
            except (tarfile.TarError, EOFError, OSError, zlib.error) as exc:
                raise DamagedWeightFileError(
                    f"Damaged tar checkpoint archive '{path.name}': {exc}"
                ) from exc
            return

        # Legacy PyTorch pickle file magic (pickle protocol 2..5)
        if len(header) >= 2 and header[0] == 0x80 and header[1] in (2, 3, 4, 5):
            return

        raise DamagedWeightFileError(
            f"Damaged or unrecognized checkpoint format in '{path.name}'"
        )


def _normalize_labels_mapping(raw_labels: Any) -> dict[str, str]:
    if isinstance(raw_labels, dict):
        return {str(k): str(v) for k, v in raw_labels.items()}
    if isinstance(raw_labels, (list, tuple)):
        return {str(idx): str(val) for idx, val in enumerate(raw_labels)}
    return {}


def inspect_weights_in_process(
    weights_path: Path | str,
    *,
    framework: str = "auto",
    task: str = "auto",
) -> dict[str, Any]:
    """Validate and inspect a weight file in the current Python process."""
    path = Path(weights_path).resolve()
    resolved_framework = (
        infer_framework_from_path(path) if framework == "auto" else str(framework)
    )
    if resolved_framework not in SUPPORTED_FRAMEWORKS:
        raise ValueError(
            f"Unsupported framework '{resolved_framework}'. Supported: {', '.join(SUPPORTED_FRAMEWORKS)}"
        )

    validate_weight_file_structure(path, resolved_framework)

    inferred_task: str | None = None
    labels: dict[str, str] = {}
    imgsz: ImgSize | None = None
    warnings: list[str] = []

    if resolved_framework == "ultralytics":
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise InspectionRuntimeUnavailableError(
                "The 'ultralytics' package is required to inspect Ultralytics weights"
            ) from exc

        yolo_kwargs: dict[str, Any] = {}
        if path.suffix.lower() == ".onnx" and task != "auto":
            mapped = _TASK_TO_ULTRALYTICS.get(str(task))
            if mapped:
                yolo_kwargs["task"] = mapped

        try:
            model = YOLO(str(path), **yolo_kwargs)
        except MemoryError:
            raise
        except InspectionError:
            raise
        except Exception as exc:
            raise DamagedWeightFileError(
                f"Failed to load Ultralytics checkpoint '{path.name}': {exc}"
            ) from exc

        raw_task = getattr(model, "task", None)
        if raw_task is not None:
            inferred_task = ULTRALYTICS_TASK_MAP.get(str(raw_task), str(raw_task))
        labels = _normalize_labels_mapping(getattr(model, "names", None))
        imgsz = _extract_ultralytics_imgsz(model)

    elif resolved_framework == "onnx":
        from loaders.onnx_loader import inspect_onnx_weights

        try:
            info = inspect_onnx_weights(path)
        except MemoryError:
            raise
        except RuntimeError as exc:
            if "onnxruntime is required" in str(exc):
                raise InspectionRuntimeUnavailableError(str(exc)) from exc
            raise DamagedWeightFileError(
                f"Failed to inspect ONNX model '{path.name}': {exc}"
            ) from exc
        except Exception as exc:
            raise DamagedWeightFileError(
                f"Failed to inspect ONNX model '{path.name}': {exc}"
            ) from exc

        inferred_task = info.get("task")
        labels = _normalize_labels_mapping(info.get("labels"))
        if info.get("imgsz") is not None:
            try:
                imgsz = normalize_imgsz(info["imgsz"])
            except ValueError:
                imgsz = None

    elif resolved_framework == "pytorch":
        try:
            import torch
        except ImportError as exc:
            raise InspectionRuntimeUnavailableError(
                "PyTorch ('torch') is required to inspect PyTorch weights"
            ) from exc

        try:
            if path.suffix.lower() in (".ts", ".torchscript"):
                ckpt = torch.jit.load(str(path), map_location="cpu")
            else:
                try:
                    ckpt = torch.load(str(path), map_location="cpu", weights_only=True)
                except MemoryError:
                    raise
                except Exception:
                    ckpt = torch.load(str(path), map_location="cpu", weights_only=False)
        except MemoryError:
            raise
        except Exception as exc:
            raise DamagedWeightFileError(
                f"Failed to load PyTorch checkpoint '{path.name}': {exc}"
            ) from exc

        if isinstance(ckpt, dict):
            raw_names = ckpt.get("names") if "names" in ckpt else ckpt.get("labels")
            labels = _normalize_labels_mapping(raw_names)
            raw_task = ckpt.get("task")
            if raw_task is not None:
                inferred_task = ULTRALYTICS_TASK_MAP.get(str(raw_task), str(raw_task))
            if ckpt.get("imgsz") is not None:
                try:
                    imgsz = normalize_imgsz(ckpt["imgsz"])
                except ValueError:
                    imgsz = None

        if not labels:
            warnings.append(
                "PyTorch checkpoint does not expose class names; provide labels explicitly"
            )

    elif resolved_framework == "sam2":
        # Checkpoints are loaded only from local files; no runtime download happens here.
        inferred_task = "segmentation"
        imgsz = 1024
        warnings.append(
            "SAM 2 interactor predicts class-agnostic masks from point/box prompts"
        )

    return {
        "framework": resolved_framework,
        "task": inferred_task,
        "labels": labels,
        "imgsz": imgsz,
        "warnings": warnings,
    }


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except ProcessLookupError:
            return
        except Exception:
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass


def _resident_mb(pid: int) -> float:
    """Return resident memory of a process in MB, or 0 when it is unknown."""
    try:
        with open(f"/proc/{pid}/status", encoding="ascii", errors="replace") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def _watch_memory(
    proc: subprocess.Popen[str],
    memory_limit_mb: int,
    exceeded: threading.Event,
) -> None:
    """Kill the worker when its resident memory passes the limit.

    RLIMIT_AS is not usable here: importing the CUDA build of PyTorch alone maps about 13 GB of
    address space while using less than 0.5 GB of RAM.
    """
    if memory_limit_mb <= 0:
        return
    while proc.poll() is None:
        if _resident_mb(proc.pid) > memory_limit_mb:
            exceeded.set()
            _kill_process_tree(proc)
            return
        time.sleep(0.05)


def inspect_weights_in_subprocess(
    weights_path: Path | str,
    *,
    framework: str = "auto",
    task: str = "auto",
    timeout_seconds: float = DEFAULT_INSPECT_TIMEOUT_SECONDS,
    memory_limit_mb: int = DEFAULT_INSPECT_MEMORY_MB,
    extra_env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Inspect a weight file inside a short-lived isolated subprocess."""
    if float(timeout_seconds) <= 0.0:
        raise ValueError("timeout_seconds must be > 0")
    if int(memory_limit_mb) < 0:
        raise ValueError("memory_limit_mb must be >= 0")

    path = Path(weights_path).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Weight file not found: {path}")

    resolved_framework = (
        infer_framework_from_path(path) if framework == "auto" else str(framework)
    )
    if resolved_framework not in SUPPORTED_FRAMEWORKS:
        raise ValueError(
            f"Unsupported framework '{resolved_framework}'. Supported: {', '.join(SUPPORTED_FRAMEWORKS)}"
        )

    # Loading a checkpoint can run code from the file, so do not hand it our secrets.
    sub_env = {
        key: value
        for key, value in os.environ.items()
        if not re.search(r"KEY|TOKEN|SECRET|PASSWORD", key, re.IGNORECASE)
    }
    sub_env["CUDA_VISIBLE_DEVICES"] = ""
    sub_env["OMP_NUM_THREADS"] = "1"
    sub_env["OPENBLAS_NUM_THREADS"] = "1"
    sub_env["MKL_NUM_THREADS"] = "1"
    sub_env["NUMEXPR_NUM_THREADS"] = "1"
    if extra_env:
        sub_env.update(extra_env)

    pp_parts = [p for p in sub_env.get("PYTHONPATH", "").split(os.pathsep) if p]
    hub_str = str(HUB_ROOT)
    if hub_str not in pp_parts:
        pp_parts.append(hub_str)
    sub_env["PYTHONPATH"] = os.pathsep.join(pp_parts)

    with tempfile.TemporaryDirectory(prefix="mh_inspect_") as tmp_dir:
        result_file = Path(tmp_dir) / "inspect_result.json"
        cmd = [
            sys.executable,
            "-m",
            "service._inspect_worker",
            "--weights",
            str(path),
            "--framework",
            resolved_framework,
            "--task",
            str(task),
            "--memory-limit-mb",
            str(int(memory_limit_mb)),
            "--result-file",
            str(result_file),
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(HUB_ROOT),
            env=sub_env,
            start_new_session=(os.name != "nt"),
        )
        memory_exceeded = threading.Event()
        watchdog = threading.Thread(
            target=_watch_memory,
            args=(proc, int(memory_limit_mb), memory_exceeded),
            name="model-hub-inspect-watchdog",
            daemon=True,
        )
        watchdog.start()
        try:
            stdout, stderr = proc.communicate(timeout=float(timeout_seconds))
        except subprocess.TimeoutExpired as exc:
            _kill_process_tree(proc)
            try:
                proc.communicate(timeout=5.0)
            except Exception:
                pass
            raise InspectionTimeoutError(
                f"Weight inspection timed out after {timeout_seconds}s"
            ) from exc

        if memory_exceeded.is_set():
            raise InspectionMemoryError(
                f"Weight inspection exceeded memory limit ({int(memory_limit_mb)} MB)"
            )

        if result_file.is_file():
            try:
                payload = json.loads(result_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                raise InspectionError(
                    f"Weight inspection wrote malformed result JSON: {exc}"
                ) from exc

            if payload.get("ok"):
                result = payload.get("result")
                if not isinstance(result, dict):
                    raise InspectionError("Weight inspection returned malformed result payload")
                return result

            err_type = str(payload.get("error_type") or "inspection_error")
            err_msg = str(payload.get("error") or "Weight inspection failed")
            if err_type == "damaged_file":
                raise DamagedWeightFileError(err_msg)
            if err_type == "memory_limit":
                raise InspectionMemoryError(err_msg)
            if err_type == "missing_runtime":
                raise InspectionRuntimeUnavailableError(err_msg)
            if err_type == "invalid_argument":
                raise ValueError(err_msg)
            raise InspectionError(err_msg)

        excerpt = (stderr or stdout or "").strip()[-500:]
        if proc.returncode in (-9, 137):
            raise InspectionMemoryError(
                f"Weight inspection subprocess was killed (code={proc.returncode}): {excerpt}"
            )
        raise InspectionError(
            f"Weight inspection subprocess failed unexpectedly (code={proc.returncode}): {excerpt}"
        )


def infer_defaults_for_framework(
    framework: str,
    weights: Path,
    *,
    requested_task: str = "auto",
    labels: dict[str, str] | None = None,
    skip_inspect: bool = False,
    preset: str | None = None,
    use_subprocess: bool = True,
    inspector: Callable[..., dict[str, Any]] | None = None,
    timeout_seconds: float = DEFAULT_INSPECT_TIMEOUT_SECONDS,
    memory_limit_mb: int = DEFAULT_INSPECT_MEMORY_MB,
    inspect_pytorch: bool = False,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Resolve task, labels, and default imgsz for a model registration."""
    inferred_task: str | None = None
    inferred_labels = dict(labels or {})
    extra_defaults: dict[str, Any] = {}

    should_inspect = not skip_inspect and (
        framework in ("ultralytics", "onnx", "sam2")
        or (framework == "pytorch" and inspect_pytorch)
    )
    if should_inspect:
        if inspector is not None:
            info = inspector(weights, framework=framework, task=requested_task)
        elif use_subprocess:
            info = inspect_weights_in_subprocess(
                weights,
                framework=framework,
                task=requested_task,
                timeout_seconds=timeout_seconds,
                memory_limit_mb=memory_limit_mb,
            )
        else:
            info = inspect_weights_in_process(
                weights,
                framework=framework,
                task=requested_task,
            )

        inferred_task = info.get("task")
        if not inferred_labels and info.get("labels"):
            inferred_labels = _normalize_labels_mapping(info["labels"])
        if info.get("imgsz") is not None:
            extra_defaults["imgsz"] = normalize_imgsz(info["imgsz"])

    if requested_task == "auto":
        if inferred_task:
            task = str(inferred_task)
        elif framework == "sam2" or preset in ("yolo_seg", "yolo_e2e_seg", "torchvision_seg"):
            task = "segmentation"
        else:
            task = "detection"
    else:
        if inferred_task and requested_task != inferred_task:
            raise ValueError(
                f"Task mismatch: requested '{requested_task}', checkpoint reports '{inferred_task}'"
            )
        task = requested_task

    if not inferred_labels and framework in ("onnx", "pytorch"):
        raise ValueError(
            "Labels could not be auto-detected from weights; pass --labels (e.g. --labels person,car or labels.json)"
        )
    return task, inferred_labels, extra_defaults
