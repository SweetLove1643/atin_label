"""Generate and deploy thin Nuclio proxy functions for registered Model Hub models."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.cvat.nuclio_generator import generate_nuclio_bundle  # noqa: E402
from registry.manager import get_model, list_models  # noqa: E402
from service.config import (  # noqa: E402
    DEFAULT_CONTAINER_NAME,
    DEFAULT_CVAT_NETWORK,
    DEFAULT_HUB_PORT,
    DEFAULT_NUCLIO_BASE_IMAGE,
    DEFAULT_NUCLIO_BIN,
    DEFAULT_NUCLIO_MAX_BODY_BYTES,
    DEFAULT_NUCLIO_MAX_WORKERS,
    DEFAULT_NUCLIO_PROJECT,
    DEFAULT_NUCLIO_RUNTIME,
    DEFAULT_NUCLIO_TIMEOUT,
    DEFAULT_SERVER_HOST,
    get_env_int,
    get_env_optional_str,
    get_env_str,
    load_env_file,
)

DEFAULT_NUCLIO_ROOT = ROOT / "adapters" / "cvat" / "nuclio_functions"


def _is_container_on_network(container_name: str, network: str) -> bool:
    try:
        res = subprocess.run(
            ["docker", "inspect", container_name],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return False
        info = json.loads(res.stdout)
        if not info or not isinstance(info, list):
            return False
        state = info[0].get("State") or {}
        if not state.get("Running"):
            return False
        networks = (info[0].get("NetworkSettings") or {}).get("Networks") or {}
        return not network or network in networks
    except Exception:
        return False


def detect_hub_url(
    explicit_url: str | None,
    network: str,
    port: int = DEFAULT_HUB_PORT,
    container_name: str = DEFAULT_CONTAINER_NAME,
    server_host: str | None = None,
) -> str:
    """Resolve Model Hub URL reachable from inside CVAT's Docker/Nuclio network."""
    if explicit_url:
        return explicit_url.rstrip("/")

    env_url = get_env_optional_str("MODEL_HUB_URL")
    if env_url:
        return env_url.rstrip("/")

    if sys.platform.startswith("linux"):
        if _is_container_on_network(container_name, network):
            return f"http://{container_name}:{port}"

        if network:
            try:
                res = subprocess.run(
                    [
                        "docker",
                        "network",
                        "inspect",
                        network,
                        "--format",
                        "{{(index .IPAM.Config 0).Gateway}}",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                gateway = res.stdout.strip()
                if res.returncode == 0 and gateway:
                    return f"http://{gateway}:{port}"
            except Exception:
                pass

    resolved_host = server_host or get_env_str("MODEL_HUB_SERVER_HOST", DEFAULT_SERVER_HOST)
    return f"http://{resolved_host}:{port}"


def _run_nuctl(cmd: list[str], *, dry_run: bool) -> int:
    print("$ " + shlex.join(cmd))
    if dry_run:
        return 0
    proc = subprocess.run(cmd, check=False)
    return proc.returncode


def main() -> None:
    load_env_file()

    parser = argparse.ArgumentParser(
        description="Deploy Model Hub model(s) to CVAT via lightweight Nuclio proxies"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--model", help="Registered model name to deploy")
    group.add_argument("--all", action="store_true", help="Deploy all registered models")

    parser.add_argument("--hub-url", default=None, help="Model Hub URL reachable by Nuclio containers")
    parser.add_argument(
        "--hub-port",
        type=int,
        default=get_env_int("MODEL_HUB_PORT", DEFAULT_HUB_PORT),
        help="Model Hub port (default from MODEL_HUB_PORT in .env)",
    )
    parser.add_argument(
        "--container-name",
        default=get_env_str("MODEL_HUB_CONTAINER_NAME", DEFAULT_CONTAINER_NAME),
        help="Docker container name for Model Hub",
    )
    parser.add_argument("--api-key", default=get_env_str("MODEL_HUB_API_KEY", ""))
    parser.add_argument("--output-type", default="auto", choices=["auto", "rectangle", "polygon"])
    parser.add_argument(
        "--network",
        default=get_env_str("CVAT_NETWORK", DEFAULT_CVAT_NETWORK),
        help="Docker network shared with CVAT/Nuclio",
    )
    parser.add_argument(
        "--project-name",
        default=get_env_str("NUCLIO_PROJECT_NAME", DEFAULT_NUCLIO_PROJECT),
        help="Nuclio project name",
    )
    parser.add_argument("--runtime", default=get_env_str("NUCLIO_RUNTIME", DEFAULT_NUCLIO_RUNTIME))
    parser.add_argument("--base-image", default=get_env_str("NUCLIO_BASE_IMAGE", DEFAULT_NUCLIO_BASE_IMAGE))
    parser.add_argument(
        "--timeout",
        type=int,
        default=get_env_int("NUCLIO_TIMEOUT", DEFAULT_NUCLIO_TIMEOUT),
        help="Per-frame timeout in seconds",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=get_env_int("NUCLIO_MAX_WORKERS", DEFAULT_NUCLIO_MAX_WORKERS),
    )
    parser.add_argument(
        "--max-body-size",
        type=int,
        default=get_env_int("NUCLIO_MAX_REQUEST_BODY_SIZE", DEFAULT_NUCLIO_MAX_BODY_BYTES),
    )
    parser.add_argument("--nuctl", default=get_env_str("NUCLIO_BIN", DEFAULT_NUCLIO_BIN), help="Path to nuctl binary")
    parser.add_argument("--output-dir", default=str(DEFAULT_NUCLIO_ROOT))
    parser.add_argument("--generate-only", action="store_true", help="Only write function.yaml + main.py")
    parser.add_argument("--dry-run", action="store_true", help="Generate files and print nuctl commands without executing")

    args = parser.parse_args()
    models: list[dict[str, Any]] = list_models() if args.all else [get_model(args.model)]
    if not models:
        print("No registered models found")
        return

    hub_url = detect_hub_url(
        args.hub_url,
        args.network,
        port=args.hub_port,
        container_name=args.container_name,
    )
    output_root = Path(args.output_dir).expanduser().resolve()

    print(f"Using Model Hub URL: {hub_url}")
    bundles = []
    for model_info in models:
        bundle = generate_nuclio_bundle(
            model_info,
            output_root,
            hub_url=hub_url,
            api_key=args.api_key,
            timeout_sec=args.timeout,
            output_type=args.output_type,
            network=args.network,
            namespace=args.project_name,
            runtime=args.runtime,
            base_image=args.base_image,
            max_request_body_size=args.max_body_size,
            max_workers=args.max_workers,
        )
        bundles.append((model_info, bundle))
        print(f"Generated bundle: {bundle['bundle_dir']} (slug={bundle['slug']})")

    if args.generate_only:
        return

    if not args.dry_run and shutil.which(args.nuctl) is None:
        raise SystemExit(
            f"[ERROR] Khong tim thay binary '{args.nuctl}' tren PATH. "
            "Cai dat nuctl hoac truyen --nuctl /duong/dan/nuctl (hoac dung --generate-only)."
        )

    _run_nuctl(
        [args.nuctl, "create", "project", args.project_name, "--platform", "local"],
        dry_run=args.dry_run,
    )

    for model_info, bundle in bundles:
        deploy_cmd = [
            args.nuctl,
            "deploy",
            "--project-name",
            args.project_name,
            "--path",
            str(bundle["bundle_dir"]),
            "--file",
            str(bundle["function_yaml"]),
            "--platform",
            "local",
        ]
        rc = _run_nuctl(deploy_cmd, dry_run=args.dry_run)
        if rc != 0:
            raise SystemExit(
                f"nuctl deploy failed for {model_info['name']} (exit code {rc})"
            )

    print("\nLog check commands:")
    print("  Model Hub logs : tail -f logs/model-hub.log logs/model-hub-error.log")
    for _, bundle in bundles:
        print(f"  Nuclio logs    : docker logs -f nuclio-nuclio-{bundle['slug']}")


if __name__ == "__main__":
    main()
