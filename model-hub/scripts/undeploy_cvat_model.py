"""Undeploy a Model Hub Nuclio proxy function from CVAT."""

from __future__ import annotations

import argparse
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.cvat.nuclio_generator import slugify_nuclio_name  # noqa: E402
from service.config import (  # noqa: E402
    DEFAULT_NUCLIO_BIN,
    get_env_str,
    load_env_file,
)

DEFAULT_NUCLIO_ROOT = ROOT / "adapters" / "cvat" / "nuclio_functions"


def main() -> None:
    load_env_file()

    parser = argparse.ArgumentParser(description="Remove a deployed Model Hub function from Nuclio")
    parser.add_argument("--model", required=True, help="Registered model name")
    parser.add_argument(
        "--namespace",
        default=get_env_str("NUCLIO_NAMESPACE", "nuclio"),
        help="Nuclio namespace (default 'nuclio' for --platform local)",
    )
    parser.add_argument(
        "--nuctl",
        default=get_env_str("NUCLIO_BIN", DEFAULT_NUCLIO_BIN),
        help="Path to nuctl binary",
    )
    parser.add_argument("--output-dir", default=str(DEFAULT_NUCLIO_ROOT))
    parser.add_argument("--clean-files", action="store_true", help="Also delete generated bundle folder")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    slug = slugify_nuclio_name(args.model)
    cmd = [
        args.nuctl,
        "delete",
        "function",
        slug,
        "--namespace",
        args.namespace,
        "--platform",
        "local",
    ]
    print("$ " + shlex.join(cmd))
    if not args.dry_run:
        if shutil.which(args.nuctl) is None:
            raise SystemExit(
                f"[ERROR] Khong tim thay binary '{args.nuctl}' tren PATH. "
                "Cai dat nuctl hoac truyen --nuctl /duong/dan/nuctl."
            )
        proc = subprocess.run(cmd, check=False)
        if proc.returncode != 0:
            raise SystemExit(f"nuctl delete function failed with code {proc.returncode}")

    if args.clean_files:
        bundle_dir = Path(args.output_dir).expanduser().resolve() / slug
        if bundle_dir.exists():
            print(f"Removing bundle dir: {bundle_dir}")
            if not args.dry_run:
                shutil.rmtree(bundle_dir)


if __name__ == "__main__":
    main()
