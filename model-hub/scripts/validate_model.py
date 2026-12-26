"""Validate registered model metadata, weight files, and optionally test loading."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from registry.manager import get_model, list_models, validate_model_record  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate Model Hub registry entries")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--model", help="Validate a single model by name")
    group.add_argument("--all", action="store_true", help="Validate all registered models")
    parser.add_argument(
        "--load",
        action="store_true",
        help="Also instantiate InferenceEngine to verify checkpoint loading",
    )
    args = parser.parse_args()

    records = list_models() if args.all else [get_model(args.model)]
    if not records:
        print("No registered models to validate")
        return

    failures = 0
    for record in records:
        name = record.get("name", "<unnamed>")
        errors = validate_model_record(record)
        if not errors and args.load:
            try:
                from inference.engine import InferenceEngine

                engine = InferenceEngine(name)
                engine.close()
            except Exception as exc:
                errors.append(f"Load failed: {exc}")

        if errors:
            failures += 1
            print(f"[FAIL] {name}")
            for err in errors:
                print(f"  - {err}")
        else:
            print(f"[OK]   {name} ({record['framework']} / {record['task']} -> {record['weights']})")

    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
