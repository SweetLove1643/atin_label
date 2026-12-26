"""Remove a model from registry/models.json (keeps weight file by default)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from registry.manager import unregister_model  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Unregister a model from Model Hub")
    parser.add_argument("--name", required=True, help="Registered model name")
    parser.add_argument(
        "--delete-weights",
        action="store_true",
        help="Also delete the weights file inside models/ (requires --yes)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm destructive weight file deletion",
    )
    args = parser.parse_args()

    if args.delete_weights and not args.yes:
        raise SystemExit(
            "Refusing to delete weights without --yes confirmation. "
            "Omit --delete-weights to remove metadata only."
        )

    removed = unregister_model(args.name, delete_weights=args.delete_weights)
    print(f"Unregistered model: {removed['name']} (weights kept: {not args.delete_weights})")


if __name__ == "__main__":
    main()
