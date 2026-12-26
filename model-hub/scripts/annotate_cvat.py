"""Batch auto-annotate a CVAT Task or Job via local Model Hub or HTTP API."""

from __future__ import annotations

import argparse
import base64
import io
import json
import logging
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests  # noqa: E402
from PIL import Image, ImageOps  # noqa: E402

from adapters.cvat.client import CvatClient  # noqa: E402
from adapters.cvat.converter import prediction_to_cvat_api_shapes  # noqa: E402
from inference.engine import InferenceEngine  # noqa: E402
from registry.manager import normalize_imgsz  # noqa: E402
from service.config import (  # noqa: E402
    DEFAULT_CVAT_URL,
    get_env_optional_str,
    get_env_str,
    load_env_file,
)
from service.logging_config import setup_logging  # noqa: E402

logger = logging.getLogger("scripts.annotate_cvat")


def _parse_label_map(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    path = Path(raw)
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("--label-map file must contain a JSON object")
        return {str(k): str(v) for k, v in data.items()}
    if raw.strip().startswith("{"):
        data = json.loads(raw)
        return {str(k): str(v) for k, v in data.items()}
    mapping: dict[str, str] = {}
    for pair in raw.split(","):
        if "=" in pair:
            src, dst = pair.split("=", 1)
            mapping[src.strip()] = dst.strip()
    return mapping


def _predict_remote(
    hub_url: str,
    model_name: str,
    frame_bytes: bytes,
    *,
    conf: float | None,
    iou: float | None,
    imgsz: int | None,
    device: str | None,
    api_key: str,
    timeout: int = 60,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "image": base64.b64encode(frame_bytes).decode("ascii"),
        "format": "standard",
    }
    if conf is not None:
        payload["conf"] = conf
    if iou is not None:
        payload["iou"] = iou
    if imgsz is not None:
        payload["imgsz"] = imgsz
    if device is not None:
        payload["device"] = device

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key

    url = f"{hub_url.rstrip('/')}/v1/models/{model_name}/predict"
    resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def main() -> None:
    load_env_file()

    parser = argparse.ArgumentParser(description="Batch auto-annotate a CVAT Task or Job")
    parser.add_argument(
        "--cvat-url",
        default=get_env_str("CVAT_URL", DEFAULT_CVAT_URL),
        help="CVAT base URL (default from CVAT_URL in .env)",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--task-id", type=int)
    target.add_argument("--job-id", type=int)

    parser.add_argument("--model", required=True, help="Registered Model Hub model name")
    parser.add_argument("--hub-url", default=None, help="Optional running Model Hub FastAPI URL; uses local InferenceEngine if omitted")
    parser.add_argument("--hub-api-key", default=get_env_str("MODEL_HUB_API_KEY", ""))

    parser.add_argument("--token", default=get_env_optional_str("CVAT_TOKEN"), help="CVAT API token")
    parser.add_argument("--username", default=get_env_optional_str("CVAT_USER"))
    parser.add_argument("--password", default=get_env_optional_str("CVAT_PASSWORD"))

    parser.add_argument("--conf", type=float, default=None)
    parser.add_argument("--iou", type=float, default=None)
    parser.add_argument("--imgsz", type=normalize_imgsz, default=None)
    parser.add_argument("--device", default=None)
    parser.add_argument("--output-type", default="auto", choices=["auto", "rectangle", "polygon"])
    parser.add_argument("--label-map", default=None, help="model_label=cvat_label pairs or JSON file")
    parser.add_argument("--quality", default="original", choices=["original", "compressed"])
    parser.add_argument("--start-frame", type=int, default=None)
    parser.add_argument("--stop-frame", type=int, default=None)
    parser.add_argument("--batch-upload", type=int, default=200, help="Upload annotations every N shapes")
    parser.add_argument("--log-dir", default=None, help="Optional directory to write annotate-cvat.log")
    parser.add_argument("--dry-run", action="store_true", help="Run inference without uploading shapes to CVAT")
    args = parser.parse_args()

    if args.log_dir:
        setup_logging(log_dir=args.log_dir, log_file="annotate-cvat.log", error_log_file="annotate-cvat-error.log")

    if not args.token and not (args.username and args.password):
        raise SystemExit("Provide --token (or CVAT_TOKEN) or --username/--password")

    client = CvatClient(
        args.cvat_url,
        token=args.token,
        username=args.username,
        password=args.password,
    )

    if args.job_id is not None:
        job_info = client.get_job(args.job_id)
        task_id = int(job_info["task_id"])
        default_start = int(job_info.get("start_frame", 0))
        default_stop = int(job_info.get("stop_frame", 0))
    else:
        task_id = int(args.task_id)
        meta = client.get_task_meta(task_id)
        default_start = int(meta.get("start_frame", 0))
        default_stop = int(meta.get("stop_frame", int(meta.get("size", 1)) - 1))

    start_frame = args.start_frame if args.start_frame is not None else default_start
    stop_frame = args.stop_frame if args.stop_frame is not None else default_stop
    label_name_to_id = client.get_task_labels(task_id)
    label_map = _parse_label_map(args.label_map)

    if not label_name_to_id:
        raise SystemExit(f"Task {task_id} has no labels defined in CVAT")

    engine = None if args.hub_url else InferenceEngine(args.model)
    pending_shapes: list[dict[str, Any]] = []
    total_shapes = 0
    unmapped_all: set[str] = set()

    try:
        for frame_idx in range(start_frame, stop_frame + 1):
            frame_bytes = client.get_frame_bytes(task_id, frame_idx, quality=args.quality)
            if args.hub_url:
                prediction = _predict_remote(
                    args.hub_url,
                    args.model,
                    frame_bytes,
                    conf=args.conf,
                    iou=args.iou,
                    imgsz=args.imgsz,
                    device=args.device,
                    api_key=args.hub_api_key,
                )
            else:
                with Image.open(io.BytesIO(frame_bytes)) as img:
                    pil_img = ImageOps.exif_transpose(img).convert("RGB")
                prediction = engine.predict_image(  # type: ignore[union-attr]
                    pil_img,
                    filename=f"frame_{frame_idx:06d}.jpg",
                    conf=args.conf,
                    iou=args.iou,
                    imgsz=args.imgsz,
                    device=args.device,
                )

            shapes, unmapped = prediction_to_cvat_api_shapes(
                prediction,
                frame=frame_idx,
                label_name_to_id=label_name_to_id,
                output_type=args.output_type,
                label_map=label_map,
                fallback_to_bbox=True,
            )
            unmapped_all.update(unmapped)
            pending_shapes.extend(shapes)
            total_shapes += len(shapes)
            print(f"Frame {frame_idx}: {len(shapes)} shapes")

            if not args.dry_run and len(pending_shapes) >= args.batch_upload:
                client.upload_annotations(
                    shapes=pending_shapes,
                    task_id=None if args.job_id is not None else task_id,
                    job_id=args.job_id,
                    action="create",
                )
                pending_shapes.clear()

        if not args.dry_run and pending_shapes:
            client.upload_annotations(
                shapes=pending_shapes,
                task_id=None if args.job_id is not None else task_id,
                job_id=args.job_id,
                action="create",
            )
    finally:
        if engine is not None:
            engine.close()

    print("\n===== CVAT AUTO-ANNOTATE SUMMARY =====")
    print(f"Task/Job       : task={task_id}" + (f", job={args.job_id}" if args.job_id is not None else ""))
    print(f"Frames         : {start_frame}..{stop_frame}")
    print(f"Shapes created : {total_shapes}" + (" (dry-run)" if args.dry_run else ""))
    if unmapped_all:
        print(f"Unmapped labels (missing in CVAT task): {sorted(unmapped_all)}")


if __name__ == "__main__":
    main()
