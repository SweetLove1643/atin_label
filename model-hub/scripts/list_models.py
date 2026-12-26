"""List all models registered in the Model Hub."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from registry.manager import get_model_defaults, list_models  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="List registered models")
    parser.add_argument("--json", action="store_true", help="Print raw JSON output")
    args = parser.parse_args()

    models = list_models()
    if args.json:
        print(json.dumps({"models": models, "count": len(models)}, indent=2, ensure_ascii=False))
        return

    if not models:
        print("No registered models")
        return

    print(f"\nRegistered models: {len(models)}\n")
    for model in models:
        print("-" * 60)
        print(f"Name      : {model['name']}")
        if model.get("display_name"):
            print(f"Display   : {model['display_name']}")
        print(f"ID        : {model['id']}")
        print(f"Framework : {model['framework']}")
        print(f"Task      : {model['task']}")
        print(f"Weights   : {model['weights']}")
        print(f"Labels    : {model['labels']}")
        print(f"Defaults  : {get_model_defaults(model)}")
        if model.get("loader_config"):
            print(f"LoaderCfg : {model['loader_config']}")


if __name__ == "__main__":
    main()
