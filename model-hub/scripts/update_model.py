"""Update metadata or default inference parameters for a registered model."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from registry.manager import normalize_imgsz, parse_labels_spec, update_model  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Update registered model metadata")
    parser.add_argument("--name", required=True, help="Registered model name")
    parser.add_argument("--display-name", default=None)
    parser.add_argument("--description", default=None)
    parser.add_argument("--task", default=None)
    parser.add_argument("--labels", default=None)
    parser.add_argument("--conf", type=float, default=None)
    parser.add_argument("--iou", type=float, default=None)
    parser.add_argument(
        "--imgsz",
        type=normalize_imgsz,
        default=None,
        help="Default predict image size: int (e.g. 640, 1280) or HxW / H,W (e.g. 736x1280)",
    )
    parser.add_argument("--device", default=None)
    parser.add_argument("--preset", default=None)
    parser.add_argument("--plugin", default=None)
    parser.add_argument("--loader-config", default=None)
    args = parser.parse_args()

    kwargs: dict[str, Any] = {}
    if args.display_name is not None:
        kwargs["display_name"] = args.display_name
    if args.description is not None:
        kwargs["description"] = args.description
    if args.task is not None:
        kwargs["task"] = args.task
    if args.labels is not None:
        kwargs["labels"] = parse_labels_spec(args.labels)

    defaults: dict[str, Any] = {}
    if args.conf is not None:
        defaults["conf"] = args.conf
    if args.iou is not None:
        defaults["iou"] = args.iou
    if args.imgsz is not None:
        defaults["imgsz"] = args.imgsz
    if args.device is not None:
        defaults["device"] = args.device
    if defaults:
        kwargs["defaults"] = defaults

    loader_cfg: dict[str, Any] = {}
    if args.loader_config is not None:
        cfg_path = Path(args.loader_config)
        raw = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else args.loader_config
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("--loader-config must be a JSON object")
        loader_cfg.update(parsed)
    if args.preset is not None:
        loader_cfg["preset"] = args.preset
    if args.plugin is not None:
        loader_cfg["plugin"] = args.plugin
    if loader_cfg:
        kwargs["loader_config"] = loader_cfg

    if not kwargs:
        raise SystemExit("No update fields specified")

    updated = update_model(args.name, **kwargs)
    print(json.dumps(updated, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
