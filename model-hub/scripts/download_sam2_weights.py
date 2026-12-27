"""One-time downloader and SHA-256 verifier for Meta SAM 2.1 checkpoints.

SAM 2 weights are NEVER downloaded at inference/run time. Run this script once
to fetch and verify a checkpoint into ``model-hub/models/`` before registering
or loading a ``sam2`` interactor model.

Licences:
- Meta SAM 2 code (``facebookresearch/sam2``): Apache License 2.0
- Meta SAM 2.1 model weights (``sam2.1_hiera_*.pt``): Apache License 2.0
- Model Hub & CVAT integration code: MIT License

Examples:
    python -m scripts.download_sam2_weights --list
    python -m scripts.download_sam2_weights --variant tiny --register
    python -m scripts.download_sam2_weights --variant small --verify-only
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

SAM2_CODE_LICENSE = "Apache-2.0 (facebookresearch/sam2)"
SAM2_WEIGHTS_LICENSE = "Apache-2.0 (Meta SAM 2.1 checkpoints)"
INTEGRATION_CODE_LICENSE = "MIT (CVAT Model Hub integration)"

SAM2_VARIANTS: dict[str, dict[str, Any]] = {
    "tiny": {
        "filename": "sam2.1_hiera_tiny.pt",
        "model_cfg": "configs/sam2.1/sam2.1_hiera_t.yaml",
        "url": "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_tiny.pt",
        "sha256": "7402e0d864fa82708a20fbd15bc84245c2f26dff0eb43a4b5b93452deb34be69",
        "approx_size_mb": 156,
        "recommended_model_name": "atin_model_sam21_tiny_interactor",
    },
    "small": {
        "filename": "sam2.1_hiera_small.pt",
        "model_cfg": "configs/sam2.1/sam2.1_hiera_s.yaml",
        "url": "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_small.pt",
        "sha256": "6d1aa6f30de5c92224f8172114de081d104bbd23dd9dc5c58996f0cad5dc4d38",
        "approx_size_mb": 184,
        "recommended_model_name": "atin_model_sam21_small_interactor",
    },
    "base_plus": {
        "filename": "sam2.1_hiera_base_plus.pt",
        "model_cfg": "configs/sam2.1/sam2.1_hiera_b+.yaml",
        "url": "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_base_plus.pt",
        "sha256": "a2345aede8715ab1d5d31b4a509fb160c5a4af1970f199d9054ccfb746c004c5",
        "approx_size_mb": 324,
        "recommended_model_name": "atin_model_sam21_baseplus_interactor",
    },
    "large": {
        "filename": "sam2.1_hiera_large.pt",
        "model_cfg": "configs/sam2.1/sam2.1_hiera_l.yaml",
        "url": "https://dl.fbaipublicfiles.com/segment_anything_2/092824/sam2.1_hiera_large.pt",
        "sha256": "2647878d5dfa5098f2f8649825738a9345572bae2d4350a2468587ece47dd318",
        "approx_size_mb": 898,
        "recommended_model_name": "atin_model_sam21_large_interactor",
    },
}

_CHUNK_SIZE = 1024 * 1024


def compute_sha256(path: Path | str) -> str:
    """Compute lowercase hexadecimal SHA-256 checksum of *path*."""
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def _default_url_opener(url: str):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "cvat-model-hub-sam2-downloader/1.0"},
    )
    return urllib.request.urlopen(req, timeout=120)


def download_sam2_weights(
    *,
    variant: str = "tiny",
    models_dir: Path | str | None = None,
    filename: str | None = None,
    url: str | None = None,
    expected_sha256: str | None = None,
    force: bool = False,
    verify_only: bool = False,
    register: bool = False,
    model_name: str | None = None,
    registry_file: Path | str | None = None,
    opener: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Download once (if needed), verify SHA-256 checksum, and optionally register SAM 2 weights."""
    key = str(variant).strip().lower()
    if key not in SAM2_VARIANTS:
        raise ValueError(
            f"Unsupported SAM 2.1 variant '{variant}'. Supported: {', '.join(SAM2_VARIANTS)}"
        )

    spec = SAM2_VARIANTS[key]
    resolved_dir = Path(models_dir).resolve() if models_dir is not None else MODELS_DIR.resolve()
    resolved_dir.mkdir(parents=True, exist_ok=True)

    target_filename = str(filename or spec["filename"])
    if Path(target_filename).name != target_filename:
        raise ValueError(f"filename must be a basename without directories, got {target_filename!r}")
    target_path = (resolved_dir / target_filename).resolve()
    target_path.relative_to(resolved_dir)

    resolved_url = str(url or spec["url"])
    resolved_sha = str(expected_sha256 or spec["sha256"]).strip().lower()
    resolved_model_name = str(model_name or spec["recommended_model_name"])
    url_opener = opener or _default_url_opener

    if verify_only:
        if not target_path.is_file():
            raise FileNotFoundError(f"SAM 2 checkpoint not found for verification: {target_path}")
        actual_sha = compute_sha256(target_path)
        if actual_sha != resolved_sha:
            raise ValueError(
                f"SHA-256 mismatch for '{target_path.name}': expected {resolved_sha}, got {actual_sha}"
            )
        status = "verified"
    elif target_path.is_file() and not force:
        actual_sha = compute_sha256(target_path)
        if actual_sha != resolved_sha:
            raise ValueError(
                f"Existing checkpoint '{target_path.name}' failed SHA-256 check "
                f"(expected {resolved_sha}, got {actual_sha}); re-run with --force to replace it"
            )
        status = "already_verified"
    else:
        part_path = resolved_dir / f".{target_path.name}.{uuid.uuid4().hex}.part"
        hasher = hashlib.sha256()
        try:
            with url_opener(resolved_url) as resp, open(part_path, "wb") as out:
                while True:
                    chunk = resp.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            actual_sha = hasher.hexdigest().lower()
            if actual_sha != resolved_sha:
                raise ValueError(
                    f"Downloaded checkpoint '{target_path.name}' SHA-256 mismatch: "
                    f"expected {resolved_sha}, got {actual_sha}"
                )
            part_path.replace(target_path)
        except BaseException:
            part_path.unlink(missing_ok=True)
            raise
        status = "downloaded"

    registered_record: dict[str, Any] | None = None
    if register:
        registered_record = register_model(
            name=resolved_model_name,
            weights=target_path,
            framework="sam2",
            kind="interactor",
            task="segmentation",
            labels={},
            display_name=f"SAM 2.1 ({key})",
            description=(
                f"Meta SAM 2.1 Hiera-{key} interactive segmentation "
                f"(code: {SAM2_CODE_LICENSE}; weights: {SAM2_WEIGHTS_LICENSE})"
            ),
            defaults={"imgsz": 1024, "device": "0"},
            loader_config={
                "variant": key,
                "model_cfg": spec["model_cfg"],
                "output_type": "mask",
            },
            sha256=resolved_sha,
            overwrite=True,
            registry_file=registry_file,
            models_dir=resolved_dir,
        )

    return {
        "variant": key,
        "status": status,
        "path": str(target_path),
        "size_bytes": int(target_path.stat().st_size),
        "sha256": resolved_sha,
        "model_cfg": spec["model_cfg"],
        "code_license": SAM2_CODE_LICENSE,
        "weights_license": SAM2_WEIGHTS_LICENSE,
        "integration_license": INTEGRATION_CODE_LICENSE,
        "registered_model": registered_record["name"] if registered_record else None,
    }


def _print_variants() -> None:
    print("Available SAM 2.1 checkpoints:")
    print(f"  Code license        : {SAM2_CODE_LICENSE}")
    print(f"  Weights license     : {SAM2_WEIGHTS_LICENSE}")
    print(f"  Integration license : {INTEGRATION_CODE_LICENSE}")
    print()
    for variant, spec in SAM2_VARIANTS.items():
        print(
            f"  - {variant:9s} | {spec['filename']:28s} | ~{spec['approx_size_mb']} MB | "
            f"sha256={spec['sha256']} | cfg={spec['model_cfg']}"
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download Meta SAM 2.1 weights once with SHA-256 verification"
    )
    parser.add_argument(
        "--variant",
        default="tiny",
        choices=list(SAM2_VARIANTS),
        help="SAM 2.1 model size variant (default: tiny)",
    )
    parser.add_argument("--models-dir", default=None, help="Target models/ directory")
    parser.add_argument("--filename", default=None, help="Override target checkpoint filename")
    parser.add_argument("--url", default=None, help="Override checkpoint download URL")
    parser.add_argument("--sha256", default=None, help="Override expected SHA-256 hex digest")
    parser.add_argument("--force", action="store_true", help="Re-download even if verified file exists")
    parser.add_argument("--verify-only", action="store_true", help="Only verify existing file SHA-256 without downloading")
    parser.add_argument("--list", action="store_true", help="List supported variants, SHA-256 checksums, and licences")
    parser.add_argument("--register", action="store_true", help="Register the verified checkpoint in registry/models.json as kind=interactor")
    parser.add_argument("--name", default=None, help="Model registry name when --register is set")
    parser.add_argument("--registry-file", default=None, help="Optional registry JSON path when --register is set")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.list:
        _print_variants()
        return

    result = download_sam2_weights(
        variant=args.variant,
        models_dir=args.models_dir,
        filename=args.filename,
        url=args.url,
        expected_sha256=args.sha256,
        force=args.force,
        verify_only=args.verify_only,
        register=args.register,
        model_name=args.name,
        registry_file=args.registry_file,
    )
    print(f"SAM 2.1 checkpoint ({result['variant']}): {result['status']}")
    print(f"  Path                : {result['path']}")
    print(f"  SHA-256             : {result['sha256']}")
    print(f"  Size (bytes)        : {result['size_bytes']}")
    print(f"  Model config        : {result['model_cfg']}")
    print(f"  Code license        : {result['code_license']}")
    print(f"  Weights license     : {result['weights_license']}")
    print(f"  Integration license : {result['integration_license']}")
    if result["registered_model"]:
        print(f"  Registered model    : {result['registered_model']} (kind=interactor)")


if __name__ == "__main__":
    main()
