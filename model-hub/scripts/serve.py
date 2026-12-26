"""Start the FastAPI Model Hub HTTP server."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from service.app import create_app  # noqa: E402
from service.config import (  # noqa: E402
    DEFAULT_HUB_HOST,
    DEFAULT_HUB_PORT,
    DEFAULT_LOG_LEVEL,
    DEFAULT_MAX_MODELS,
    get_env_int,
    get_env_optional_str,
    get_env_str,
    load_env_file,
)
from service.logging_config import setup_logging  # noqa: E402
from service.runtime import collect_cuda_diagnostics  # noqa: E402


def main() -> None:
    load_env_file()

    parser = argparse.ArgumentParser(description="Start Model Hub FastAPI server")
    parser.add_argument("--host", default=get_env_str("MODEL_HUB_HOST", DEFAULT_HUB_HOST))
    parser.add_argument("--port", type=int, default=get_env_int("MODEL_HUB_PORT", DEFAULT_HUB_PORT))
    parser.add_argument("--max-models", type=int, default=None, help="Max models cached in GPU/RAM (default from .env)")
    parser.add_argument("--device", default=None, help="Default device override (e.g. 0 or cpu)")
    parser.add_argument("--api-key", default=None, help="Optional X-API-Key required on /v1/* endpoints")
    parser.add_argument("--log-dir", default=get_env_optional_str("MODEL_HUB_LOG_DIR"), help="Directory for rotating log files")
    parser.add_argument("--preload", default=get_env_str("MODEL_HUB_PRELOAD_MODELS", ""), help="Comma-separated model names to preload")
    parser.add_argument("--log-level", default=get_env_str("MODEL_HUB_LOG_LEVEL", DEFAULT_LOG_LEVEL))
    args = parser.parse_args()

    log_paths = setup_logging(log_dir=args.log_dir, level=args.log_level.upper())
    logger = logging.getLogger("scripts.serve")

    try:
        import uvicorn
    except ImportError as exc:
        logger.error("uvicorn is not installed: %s", exc)
        raise RuntimeError("uvicorn is required to start the Model Hub HTTP server") from exc

    effective_device = args.device if args.device is not None else (get_env_optional_str("MODEL_HUB_DEVICE") or "auto")
    cuda_info = collect_cuda_diagnostics()
    if cuda_info.get("torch_installed"):
        if cuda_info.get("cuda_available"):
            logger.info(
                "CUDA available: torch=%s torch_cuda=%s devices=%s",
                cuda_info.get("torch_version"),
                cuda_info.get("torch_cuda_version"),
                cuda_info.get("devices"),
            )
        elif str(effective_device).lower() != "cpu":
            logger.error(
                "CUDA NOT AVAILABLE while device=%s! torch=%s torch_cuda=%s device_count=%s init_error=%s. "
                "Check `nvidia-smi` on host and set MODEL_HUB_BASE_IMAGE in .env to a compatible CUDA tag (e.g. pytorch/pytorch:2.5.1-cuda12.1-cudnn9-runtime).",
                effective_device,
                cuda_info.get("torch_version"),
                cuda_info.get("torch_cuda_version"),
                cuda_info.get("device_count"),
                cuda_info.get("init_error"),
            )

    preload_list = [m.strip() for m in args.preload.split(",") if m.strip()] if args.preload else None
    app = create_app(
        max_cached_models=args.max_models,
        default_device=args.device,
        api_key=args.api_key,
        preload_models=preload_list,
        log_dir=log_paths["log_dir"],
        cuda_info=cuda_info,
    )

    logger.info(
        "Starting Model Hub API on %s:%s (max_models=%s, device=%s, api_key=%s, log_file=%s, error_log=%s)",
        args.host,
        args.port,
        args.max_models if args.max_models is not None else get_env_int("MODEL_HUB_MAX_MODELS", DEFAULT_MAX_MODELS),
        effective_device,
        bool(args.api_key if args.api_key is not None else get_env_str("MODEL_HUB_API_KEY", "")),
        log_paths["log_file"],
        log_paths.get("error_log_file"),
    )

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        log_level=args.log_level.lower(),
        log_config=None,
    )


if __name__ == "__main__":
    main()
