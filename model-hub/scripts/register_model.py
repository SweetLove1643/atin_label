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

from registry.manager import (  # noqa: E402
    DEFAULT_INFERENCE_PARAMS,
    KNOWN_WEIGHT_EXTENSIONS,
    MODELS_DIR,
    SUPPORTED_FRAMEWORKS,
    SUPPORTED_KINDS,
    normalize_imgsz,
    parse_labels_spec,
    register_model,
    resolve_model_kind,
)
from service.inspector import (  # noqa: E402
    _ULTRALYTICS_TASK_MAP,
    _extract_ultralytics_imgsz,
    infer_defaults_for_framework,
)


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


def _infer_defaults_for_framework(
    framework: str,
    weights: Path,
    *,
    requested_task: str,
    labels: dict[str, str],
    skip_inspect: bool,
    preset: str | None,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    if not skip_inspect and framework in ("ultralytics", "onnx"):
        print(f"Inspecting {framework} weights: {weights}")
    return infer_defaults_for_framework(
        framework,
        weights,
        requested_task=requested_task,
        labels=labels,
        skip_inspect=skip_inspect,
        preset=preset,
        use_subprocess=True,
        inspect_pytorch=False,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Register a model in Model Hub")
    parser.add_argument("--name", required=True, help="Unique model name")
    parser.add_argument("--weights", default=None, help="Filename inside models/ or full path")
    parser.add_argument(
        "--framework",
        default="ultralytics",
        choices=list(SUPPORTED_FRAMEWORKS),
    )
    parser.add_argument(
        "--kind",
        default=None,
        choices=list(SUPPORTED_KINDS),
        help="Model kind ('detector' or 'interactor'; defaults to 'interactor' for sam2)",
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
        "imgsz": 1024 if args.framework == "sam2" else DEFAULT_INFERENCE_PARAMS["imgsz"],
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

    resolved_kind = resolve_model_kind(args.kind, framework=args.framework)
    info = register_model(
        name=args.name,
        weights=weights,
        framework=args.framework,
        task=task,
        labels=final_labels,
        kind=resolved_kind,
        display_name=args.display_name,
        description=args.description,
        defaults=defaults or None,
        loader_config=loader_config or None,
        overwrite=args.overwrite,
    )

    print("\nModel registered successfully")
    print(f"Name      : {info['name']}")
    print(f"ID        : {info['id']}")
    print(f"Kind      : {info['kind']}")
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
