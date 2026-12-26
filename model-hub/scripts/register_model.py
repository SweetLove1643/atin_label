"""Register a model weight file in the centralized Model Hub registry."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from loaders.onnx_loader import inspect_onnx_weights  # noqa: E402
from registry.manager import (  # noqa: E402
    DEFAULT_INFERENCE_PARAMS,
    KNOWN_WEIGHT_EXTENSIONS,
    MODELS_DIR,
    SUPPORTED_FRAMEWORKS,
    ImgSize,
    normalize_imgsz,
    parse_labels_spec,
    register_model,
)

_ULTRALYTICS_TASK_MAP = {
    "detect": "detection",
    "segment": "segmentation",
    "pose": "pose",
    "classify": "classification",
}


def _discover_weights(name: str, models_dir: Path) -> Path:
    candidates = [
        p
        for p in sorted(models_dir.glob(f"{name}.*"))
        if p.is_file() and p.suffix.lower() in KNOWN_WEIGHT_EXTENSIONS
    ]
    if len(candidates) != 1:
        raise RuntimeError(
            f"Expected exactly one weights file for '{name}' in {models_dir} "
            f"(extensions {KNOWN_WEIGHT_EXTENSIONS}), found: {[c.name for c in candidates]}"
        )
    return candidates[0]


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


def _infer_defaults_for_framework(
    framework: str,
    weights: Path,
    *,
    requested_task: str,
    labels: dict[str, str],
    skip_inspect: bool,
    preset: str | None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    inferred_task: str | None = None
    inferred_labels = dict(labels)
    extra_defaults: dict[str, Any] = {}

    if not skip_inspect:
        if framework == "ultralytics":
            from ultralytics import YOLO

            print(f"Inspecting Ultralytics checkpoint: {weights}")
            yolo_kwargs: dict[str, Any] = {}
            if weights.suffix.lower() == ".onnx" and requested_task != "auto":
                mapped = {v: k for k, v in _ULTRALYTICS_TASK_MAP.items()}.get(requested_task)
                if mapped:
                    yolo_kwargs["task"] = mapped
            model = YOLO(str(weights), **yolo_kwargs)
            inferred_task = _ULTRALYTICS_TASK_MAP.get(model.task, str(model.task))
            if not inferred_labels:
                inferred_labels = {str(k): str(v) for k, v in model.names.items()}
            inferred_imgsz = _extract_ultralytics_imgsz(model)
            if inferred_imgsz is not None:
                extra_defaults["imgsz"] = inferred_imgsz
        elif framework == "onnx":
            print(f"Inspecting ONNX model: {weights}")
            info = inspect_onnx_weights(weights)
            inferred_task = info.get("task")
            if not inferred_labels and info.get("labels"):
                inferred_labels = dict(info["labels"])
            if info.get("imgsz") is not None:
                extra_defaults["imgsz"] = normalize_imgsz(info["imgsz"])

    if requested_task == "auto":
        if inferred_task:
            task = inferred_task
        elif preset in ("yolo_seg", "yolo_e2e_seg", "torchvision_seg"):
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Register a model in Model Hub")
    parser.add_argument("--name", required=True, help="Unique model name")
    parser.add_argument("--weights", default=None, help="Filename inside models/ or full path")
    parser.add_argument(
        "--framework",
        default="ultralytics",
        choices=list(SUPPORTED_FRAMEWORKS),
    )
    parser.add_argument("--task", default="auto", help="auto, detection, segmentation, pose, classification")
    parser.add_argument("--display-name", default=None, help="Human-friendly name shown in CVAT")
    parser.add_argument("--description", default=None)
    parser.add_argument("--labels", default=None, help="Comma-separated labels or path to .json/.txt")
    parser.add_argument("--conf", type=float, default=None, help="Default confidence threshold")
    parser.add_argument("--iou", type=float, default=None, help="Default IoU threshold")
    parser.add_argument(
        "--imgsz",
        type=normalize_imgsz,
        default=None,
        help="Default predict image size: int (e.g. 640, 1280) or HxW / H,W (e.g. 736x1280)",
    )
    parser.add_argument("--device", default=None, help="Default device (e.g. 0 or cpu)")
    parser.add_argument("--preset", default=None, help="Loader preset (e.g. yolo_det, yolo_e2e, yolo_seg, torchscript, torchvision_det, custom)")
    parser.add_argument("--plugin", default=None, help="Dotted Python module path for custom loader plugin")
    parser.add_argument("--loader-config", default=None, help="JSON string or path to JSON loader config")
    parser.add_argument("--overwrite", action="store_true", help="Update existing entry if name already exists")
    parser.add_argument("--skip-inspect", action="store_true", help="Skip loading weights during registration")

    args = parser.parse_args()

    if args.weights:
        weights = Path(args.weights)
        if not weights.is_absolute():
            weights = MODELS_DIR / weights
    else:
        weights = _discover_weights(args.name, MODELS_DIR)

    weights = weights.resolve()
    if args.framework == "ultralytics" and weights.suffix.lower() not in (".pt", ".onnx"):
        raise ValueError("Ultralytics loader expects .pt or .onnx weights")

    user_labels = parse_labels_spec(args.labels) if args.labels else {}

    loader_config: dict[str, Any] = {}
    if args.loader_config:
        cfg_path = Path(args.loader_config)
        raw_cfg = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else args.loader_config
        parsed_cfg = json.loads(raw_cfg)
        if not isinstance(parsed_cfg, dict):
            raise ValueError("--loader-config must be a JSON object")
        loader_config.update(parsed_cfg)
    if args.preset:
        loader_config["preset"] = args.preset
    if args.plugin:
        loader_config["plugin"] = args.plugin

    task, final_labels, inspected_defaults = _infer_defaults_for_framework(
        args.framework,
        weights,
        requested_task=args.task,
        labels=user_labels,
        skip_inspect=args.skip_inspect,
        preset=loader_config.get("preset"),
    )

    defaults: dict[str, Any] = {
        "conf": DEFAULT_INFERENCE_PARAMS["conf"],
        "iou": DEFAULT_INFERENCE_PARAMS["iou"],
        "imgsz": DEFAULT_INFERENCE_PARAMS["imgsz"],
    }
    defaults.update(inspected_defaults)
    if args.conf is not None:
        defaults["conf"] = args.conf
    if args.iou is not None:
        defaults["iou"] = args.iou
    if args.imgsz is not None:
        defaults["imgsz"] = args.imgsz
    if args.device is not None:
        defaults["device"] = args.device

    info = register_model(
        name=args.name,
        weights=weights,
        framework=args.framework,
        task=task,
        labels=final_labels,
        display_name=args.display_name,
        description=args.description,
        defaults=defaults or None,
        loader_config=loader_config or None,
        overwrite=args.overwrite,
    )

    print("\nModel registered successfully")
    print(f"Name      : {info['name']}")
    print(f"ID        : {info['id']}")
    print(f"Framework : {info['framework']}")
    print(f"Task      : {info['task']}")
    print(f"Weights   : {info['weights']}")
    print(f"Labels    : {info['labels']}")
    if info.get("defaults"):
        print(f"Defaults  : {info['defaults']}")
    if info.get("loader_config"):
        print(f"LoaderCfg : {info['loader_config']}")


if __name__ == "__main__":
    main()
