"""Run standalone single-image or batch directory inference using Model Hub."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from inference.engine import IMAGE_EXTENSIONS, InferenceEngine  # noqa: E402
from inference.visualizer import render_predictions  # noqa: E402
from registry.manager import normalize_imgsz  # noqa: E402
from service.logging_config import setup_logging  # noqa: E402

logger = logging.getLogger("scripts.predict")


def collect_input_images(source: Path, *, recursive: bool = False) -> tuple[list[Path], Path]:
    """Collect image files from a single file path or directory."""
    resolved = source.expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(resolved)

    if resolved.is_file():
        return [resolved], resolved.parent

    iterator = resolved.rglob("*") if recursive else resolved.iterdir()
    images = sorted(
        p for p in iterator if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
    )
    return images, resolved


def resolve_output_rel_path(
    image_path: Path,
    root_dir: Path,
    stem_counts: Counter[tuple[Path, str]],
) -> Path:
    """Compute collision-free relative output path without suffix (keeps <stem> when unique)."""
    rel = image_path.relative_to(root_dir)
    key = (rel.parent, image_path.stem)
    if stem_counts[key] > 1:
        ext_tag = image_path.suffix.lstrip(".").lower() or "img"
        name = f"{image_path.stem}_{ext_tag}"
    else:
        name = image_path.stem
    return rel.parent / name


def run_predict_cli(args: argparse.Namespace) -> dict[str, Any]:
    """Execute prediction pipeline and write JSON/JSONL/visualized outputs."""
    if getattr(args, "log_dir", None):
        setup_logging(log_dir=args.log_dir, log_file="predict.log", error_log_file="predict-error.log")

    source = Path(args.input).expanduser().resolve()
    images, root_dir = collect_input_images(source, recursive=args.recursive)

    output_dir = (
        Path(args.output).expanduser().resolve()
        if args.output
        else ROOT / "outputs" / args.model
    )
    image_dir = output_dir / "images" / "predict"
    json_dir = output_dir / "json"

    if not args.no_vis:
        image_dir.mkdir(parents=True, exist_ok=True)
    json_dir.mkdir(parents=True, exist_ok=True)

    stem_counts: Counter[tuple[Path, str]] = Counter(
        (img.relative_to(root_dir).parent, img.stem) for img in images
    )

    engine = InferenceEngine(args.model)
    jsonl_handle = None
    if args.jsonl:
        jsonl_path = output_dir / "predictions.jsonl"
        jsonl_handle = open(jsonl_path, "w", encoding="utf-8", newline="\n")

    all_results: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    total_detections = 0
    skipped = 0
    processed = 0
    start_time = time.perf_counter()

    try:
        for img_path in images:
            rel_base = resolve_output_rel_path(img_path, root_dir, stem_counts)
            rel_posix = img_path.relative_to(root_dir).as_posix()
            json_path = json_dir / rel_base.with_suffix(".json")
            vis_path = image_dir / rel_base.with_suffix(img_path.suffix)

            if args.skip_existing and json_path.is_file():
                skipped += 1
                try:
                    existing = json.loads(json_path.read_text(encoding="utf-8"))
                    if not args.no_summary:
                        all_results.append(existing)
                    if jsonl_handle is not None:
                        jsonl_handle.write(json.dumps(existing, ensure_ascii=False) + "\n")
                    total_detections += int(existing.get("detection_count", 0))
                except Exception:
                    pass
                continue

            try:
                data = engine.predict_image(
                    img_path,
                    filename=img_path.name,
                    relative_path=rel_posix,
                    conf=args.conf,
                    iou=args.iou,
                    imgsz=args.imgsz,
                    device=args.device,
                    polygon_epsilon=args.polygon_epsilon,
                )
                json_path.parent.mkdir(parents=True, exist_ok=True)
                with open(json_path, "w", encoding="utf-8", newline="\n") as f:
                    json.dump(data, f, indent=4, ensure_ascii=False)
                    f.write("\n")

                if not args.no_vis:
                    render_predictions(img_path, data, output_path=vis_path)

                if jsonl_handle is not None:
                    jsonl_handle.write(json.dumps(data, ensure_ascii=False) + "\n")

                if not args.no_summary:
                    all_results.append(data)

                processed += 1
                det_count = int(data["detection_count"])
                total_detections += det_count
                print(f"{rel_posix}: {det_count} detections")
            except Exception as exc:
                failed.append({"image": rel_posix, "error": str(exc)})
                logger.exception("Failed predicting image %s", rel_posix)
                print(f"[ERROR] {rel_posix}: {exc}")
    finally:
        if jsonl_handle is not None:
            jsonl_handle.close()
        engine.close()

    elapsed = max(1e-6, time.perf_counter() - start_time)
    throughput = processed / elapsed

    summary: dict[str, Any] = {
        "model": args.model,
        "task": engine.model_info.get("task", "detection"),
        "images_total": len(images),
        "images_processed": processed,
        "images_skipped": skipped,
        "images_failed": len(failed),
        "total_detections": total_detections,
        "elapsed_sec": round(elapsed, 3),
        "throughput_ips": round(throughput, 3),
    }
    if failed:
        summary["failed"] = failed
    if not args.no_summary:
        summary["results"] = all_results

    summary_path = output_dir / "predictions.json"
    with open(summary_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(summary, f, indent=4, ensure_ascii=False)
        f.write("\n")

    print("\n===== SUMMARY =====")
    print(f"Model            : {args.model}")
    print(f"Images processed : {processed} (skipped: {skipped}, failed: {len(failed)})")
    print(f"Total detections : {total_detections}")
    print(f"Elapsed          : {elapsed:.2f}s ({throughput:.2f} img/s)")
    if not args.no_vis:
        print(f"Images           : {image_dir}")
    print(f"JSON             : {json_dir}")
    print(f"Summary          : {summary_path}")
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Model Hub inference")
    parser.add_argument("--model", required=True)
    parser.add_argument("--input", required=True)
    parser.add_argument("--conf", type=float, default=None)
    parser.add_argument("--iou", type=float, default=None)
    parser.add_argument("--imgsz", type=normalize_imgsz, default=None)
    parser.add_argument("--device", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--recursive", action="store_true", help="Scan subdirectories recursively")
    parser.add_argument("--skip-existing", action="store_true", help="Skip images whose JSON already exists")
    parser.add_argument("--no-vis", action="store_true", help="Disable saving visualized images")
    parser.add_argument("--jsonl", action="store_true", help="Also write predictions.jsonl")
    parser.add_argument("--no-summary", action="store_true", help="Omit full per-image list in predictions.json")
    parser.add_argument("--polygon-epsilon", type=float, default=1.0)
    parser.add_argument("--log-dir", default=None, help="Optional directory to write predict.log")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    run_predict_cli(args)


if __name__ == "__main__":
    main()
