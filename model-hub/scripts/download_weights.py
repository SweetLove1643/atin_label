"""Download AI model weights once, verify them, and register the models.

The running engine NEVER downloads weights: it only opens files under ``models/``.
Run this script once, for example as a one-off container of the engine image:

    docker compose run --rm --no-deps ai_engine python -m scripts.download_weights sam2-small text-small

Licences:
- SAM 2 code and SAM 2.1 weights (Meta): Apache-2.0
- YOLO-World v2 weights and the ``ultralytics`` code that runs them: AGPL-3.0
- CLIP code and ViT-B/32 weights (OpenAI), the text encoder of YOLO-World: MIT
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from registry.manager import MODELS_DIR, register_model  # noqa: E402

_SAM2_URL = "https://dl.fbaipublicfiles.com/segment_anything_2/092824/"
_CLIP_SHA256 = "40d365715913c9da98579312b702a82c18be219cc2a73407c4526f58eba950af"
_CHUNK_SIZE = 1024 * 1024

# Each file is (file name, url, sha256 or None). A file whose publisher gives no checksum has None:
# its hash is recorded next to it on the first download and compared from then on.
CLIP_FILE = (
    "ViT-B-32.pt",
    f"https://openaipublic.azureedge.net/clip/models/{_CLIP_SHA256}/ViT-B-32.pt",
    _CLIP_SHA256,  # published by OpenAI as part of the URL
)


def _sam2_bundle(variant: str, filename: str, sha256: str, name: str) -> dict[str, Any]:
    # Checksums are the ones Hugging Face publishes for facebook/sam2.1-hiera-*.
    return {
        "files": [(filename, _SAM2_URL + filename, sha256)],
        "license": "code and weights: Apache-2.0",
        "model": {
            "name": name,
            "framework": "sam2",
            "kind": "interactor",
            "task": "segmentation",
            "display_name": f"SAM 2.1 ({variant})",
            "description": "Meta SAM 2.1 interactive segmentation (code and weights: Apache-2.0)",
            "defaults": {"imgsz": 1024},
            "loader_config": {"variant": variant, "output_type": "mask"},
        },
    }


def _text_bundle(size: str, filename: str) -> dict[str, Any]:
    url = f"https://github.com/ultralytics/assets/releases/download/v8.3.0/{filename}"
    return {
        "files": [(filename, url, None), CLIP_FILE],
        "license": "YOLO-World v2 weights and ultralytics code: AGPL-3.0; CLIP code and weights: MIT",
        "model": {
            "name": f"atin_model_yoloworld_{size}_text",
            "framework": "yolo_world",
            "kind": "detector",
            "task": "detection",
            "display_name": f"Find by text (YOLO-World {size})",
            "description": "Finds objects described in words, YOLO-World v2 (AGPL-3.0) with CLIP (MIT)",
            "defaults": {"conf": 0.1, "iou": 0.5, "imgsz": 640},
            "loader_config": {"text_encoder": CLIP_FILE[0]},
        },
    }


BUNDLES: dict[str, dict[str, Any]] = {
    "sam2-tiny": _sam2_bundle(
        "tiny",
        "sam2.1_hiera_tiny.pt",
        "7402e0d864fa82708a20fbd15bc84245c2f26dff0eb43a4b5b93452deb34be69",
        "atin_model_sam21_tiny_interactor",
    ),
    "sam2-small": _sam2_bundle(
        "small",
        "sam2.1_hiera_small.pt",
        "6d1aa6f30de5c92224f8172114de081d104bbd23dd9dc5c58996f0cad5dc4d38",
        "atin_model_sam21_small_interactor",
    ),
    "sam2-base-plus": _sam2_bundle(
        "base_plus",
        "sam2.1_hiera_base_plus.pt",
        "a2345aede8715ab1d5d31b4a509fb160c5a4af1970f199d9054ccfb746c004c5",
        "atin_model_sam21_baseplus_interactor",
    ),
    "sam2-large": _sam2_bundle(
        "large",
        "sam2.1_hiera_large.pt",
        "2647878d5dfa5098f2f8649825738a9345572bae2d4350a2468587ece47dd318",
        "atin_model_sam21_large_interactor",
    ),
    "text-small": _text_bundle("small", "yolov8s-worldv2.pt"),
    "text-medium": _text_bundle("medium", "yolov8m-worldv2.pt"),
    "text-large": _text_bundle("large", "yolov8l-worldv2.pt"),
}


def compute_sha256(path: Path | str) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(_CHUNK_SIZE):
            hasher.update(chunk)
    return hasher.hexdigest()


def _open_url(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "model-hub-downloader/1.0"})
    return urllib.request.urlopen(request, timeout=120)


def fetch_file(
    filename: str,
    url: str,
    sha256: str | None,
    models_dir: Path,
    *,
    force: bool = False,
    verify_only: bool = False,
    opener: Callable[[str], Any] = _open_url,
) -> tuple[Path, str, str]:
    """Return (path, sha256, status) of a verified local file, downloading it only if absent."""
    target = models_dir / filename
    record = models_dir / f"{filename}.sha256"
    expected = sha256
    if expected is None and record.is_file():
        expected = record.read_text(encoding="utf-8").split()[0]

    if target.is_file() and not (force and not verify_only):
        actual = compute_sha256(target)
        status = "verified"
    elif verify_only:
        raise FileNotFoundError(f"Weight file not found: {target}")
    else:
        part = models_dir / f".{filename}.{uuid.uuid4().hex}.part"
        try:
            with opener(url) as response, open(part, "wb") as out:
                while chunk := response.read(_CHUNK_SIZE):
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            actual = compute_sha256(part)
            if expected is not None and actual != expected:
                raise ValueError(
                    f"SHA-256 mismatch for downloaded '{filename}': expected {expected}, got {actual}"
                )
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
        status = "downloaded"

    if expected is None:
        record.write_text(f"{actual}  {filename}\n", encoding="utf-8")
        status += ", publisher gives no checksum: hash recorded"
    elif actual != expected:
        raise ValueError(
            f"SHA-256 mismatch for '{filename}': expected {expected}, got {actual}; "
            "delete the file or use --force to download it again"
        )
    return target, actual, status


def install_bundle(
    key: str,
    *,
    models_dir: Path | str | None = None,
    registry_file: Path | str | None = None,
    force: bool = False,
    verify_only: bool = False,
    opener: Callable[[str], Any] = _open_url,
) -> dict[str, Any]:
    """Download and verify every file of a bundle, then register its model."""
    bundle = BUNDLES[key]
    directory = Path(models_dir or MODELS_DIR).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    files = [
        fetch_file(*spec, directory, force=force, verify_only=verify_only, opener=opener)
        for spec in bundle["files"]
    ]
    if not verify_only:
        register_model(
            weights=files[0][0],
            sha256=files[0][1],
            labels={},
            overwrite=True,
            # The service reads this variable too; without it the model would be registered
            # in the container's own file system and lost with a one-off container.
            registry_file=registry_file or os.environ.get("MODEL_HUB_REGISTRY_FILE") or None,
            models_dir=directory,
            **bundle["model"],
        )
    return {"model": bundle["model"]["name"], "license": bundle["license"], "files": files}


def main() -> None:
    parser = argparse.ArgumentParser(description="Download, verify and register AI models once")
    parser.add_argument("bundles", nargs="*", metavar="MODEL", help=", ".join(BUNDLES))
    parser.add_argument("--models-dir", default=None)
    parser.add_argument("--registry-file", default=None, help="default: $MODEL_HUB_REGISTRY_FILE")
    parser.add_argument("--force", action="store_true", help="download again even if present")
    parser.add_argument("--verify-only", action="store_true", help="check local files, no network")
    parser.add_argument("--list", action="store_true", help="show models, licences and checksums")
    args = parser.parse_args()

    unknown = [key for key in args.bundles if key not in BUNDLES]
    if unknown:
        parser.error(f"unknown model: {', '.join(unknown)} (choose from {', '.join(BUNDLES)})")
    if args.list or not args.bundles:
        for key, bundle in BUNDLES.items():
            print(f"{key}: {bundle['license']}")
            for filename, _url, sha256 in bundle["files"]:
                print(f"    {filename}  sha256={sha256 or 'not published, recorded on download'}")
        return

    for key in args.bundles:
        result = install_bundle(
            key,
            models_dir=args.models_dir,
            registry_file=args.registry_file,
            force=args.force,
            verify_only=args.verify_only,
        )
        print(f"{key}: {result['license']}")
        for path, sha256, status in result["files"]:
            print(f"    {path}  sha256={sha256}  ({status})")
        if not args.verify_only:
            print(f"    registered as {result['model']}")


if __name__ == "__main__":
    main()
