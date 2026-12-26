"""CVAT function metadata builders for registered Model Hub models."""

from __future__ import annotations

from typing import Any

from adapters.cvat.converter import resolve_output_type
from registry.manager import get_model_defaults


def build_cvat_spec(
    model_info: dict[str, Any],
    *,
    output_type: str = "auto",
) -> list[dict[str, Any]]:
    """Build CVAT serverless label spec from model metadata."""
    shape_type = resolve_output_type(model_info.get("task", "detection"), output_type)
    labels = dict(model_info.get("labels") or {})

    def _sort_key(item: tuple[str, str]) -> tuple[int, Any]:
        k = item[0]
        return (0, int(k)) if str(k).isdigit() else (1, str(k))

    spec: list[dict[str, Any]] = []
    for idx, (raw_id, label_name) in enumerate(sorted(labels.items(), key=_sort_key)):
        id_val = int(raw_id) if str(raw_id).isdigit() else idx
        spec.append(
            {
                "id": id_val,
                "name": str(label_name),
                "type": shape_type,
            }
        )
    return spec


def build_cvat_function_metadata(
    model_info: dict[str, Any],
    *,
    output_type: str = "auto",
) -> dict[str, Any]:
    """Build CVAT-compatible function metadata dict for a registered model."""
    model_name = str(model_info["name"])
    display_name = str(model_info.get("display_name") or model_name)
    framework = str(model_info.get("framework", "ultralytics"))
    task = str(model_info.get("task", "detection"))
    kind = str(model_info.get("kind") or "detector")
    resolved_output_type = resolve_output_type(task, output_type)
    labels = [
        {**item, "attributes": []}
        for item in build_cvat_spec(model_info, output_type=resolved_output_type)
    ]
    description = str(
        model_info.get("description")
        or f"Model Hub model {model_name} ({framework}/{task})"
    )
    help_message = str(model_info.get("help_message") or description)
    defaults = get_model_defaults(model_info)
    raw_version = model_info.get("version")
    version = 1 if raw_version is None else int(raw_version)

    return {
        "id": model_name,
        "name": display_name,
        "kind": kind,
        "version": version,
        "framework": framework,
        "task": task,
        "output_type": resolved_output_type,
        "description": description,
        "help_message": help_message,
        "labels": labels,
        "defaults": defaults,
    }
