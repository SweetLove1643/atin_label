"""Subprocess worker entrypoint for isolated model weight inspection."""

from __future__ import annotations

import argparse
import gc
import json
import sys
import uuid
from pathlib import Path
from typing import Any

_HUB_ROOT = Path(__file__).resolve().parents[1]
if str(_HUB_ROOT) not in sys.path:
    sys.path.insert(0, str(_HUB_ROOT))


def _disable_core_dumps() -> None:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ImportError, OSError, ValueError):
        pass


def _write_result(result_file: Path, payload: dict[str, Any]) -> None:
    result_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = result_file.with_name(f".{result_file.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp_path.replace(result_file)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Isolated weight inspection worker")
    parser.add_argument("--weights", required=True)
    parser.add_argument("--framework", default="auto")
    parser.add_argument("--task", default="auto")
    parser.add_argument("--memory-limit-mb", type=int, default=2048)
    parser.add_argument("--result-file", required=True)
    args = parser.parse_args(argv)

    result_file = Path(args.result_file)

    try:
        _disable_core_dumps()
        from service.inspector import (
            DamagedWeightFileError,
            InspectionError,
            InspectionRuntimeUnavailableError,
            inspect_weights_in_process,
        )

        result = inspect_weights_in_process(
            Path(args.weights),
            framework=args.framework,
            task=args.task,
        )
        _write_result(result_file, {"ok": True, "result": result})
        return 0
    except MemoryError as exc:
        gc.collect()
        _write_result(
            result_file,
            {
                "ok": False,
                "error_type": "memory_limit",
                "error": f"Weight inspection exceeded memory limit ({args.memory_limit_mb} MB): {exc}",
            },
        )
        return 1
    except Exception as exc:
        from service.inspector import (
            DamagedWeightFileError,
            InspectionError,
            InspectionRuntimeUnavailableError,
        )

        if isinstance(exc, DamagedWeightFileError):
            error_type = "damaged_file"
        elif isinstance(exc, InspectionRuntimeUnavailableError):
            error_type = "missing_runtime"
        elif isinstance(exc, ValueError):
            error_type = "invalid_argument"
        elif isinstance(exc, InspectionError):
            error_type = "inspection_error"
        else:
            error_type = "damaged_file"

        _write_result(
            result_file,
            {
                "ok": False,
                "error_type": error_type,
                "error": str(exc) or exc.__class__.__name__,
            },
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
