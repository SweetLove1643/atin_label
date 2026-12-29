"""CVAT function metadata builders for registered Model Hub models."""

from __future__ import annotations

from typing import Any

from adapters.cvat.converter import resolve_output_type
from registry.manager import (
    TEXT_PROMPT_FRAMEWORKS,
    get_model_defaults,
    is_model_code,
    resolve_model_kind,
)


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
    kind = resolve_model_kind(model_info.get("kind"), framework=framework)
    defaults = get_model_defaults(model_info)
    raw_version = model_info.get("version")
    version = 1 if raw_version is None else int(raw_version)
    code_field = {"code": model_info["code"]} if is_model_code(model_info.get("code")) else {}

    if kind == "interactor":
        loader_cfg = dict(model_info.get("loader_config") or {})
        raw_out = str(
            loader_cfg.get("output_type") or ("mask" if output_type == "auto" else output_type)
        ).strip().lower()
        resolved_output_type = raw_out if raw_out in ("mask", "polygon") else "mask"
        labels = [
            {**item, "attributes": []}
            for item in build_cvat_spec(model_info, output_type="polygon")
        ]
        description = str(
            model_info.get("description")
            or f"Model Hub interactor {model_name} ({framework}/{task})"
        )
        help_message = str(
            model_info.get("help_message")
            or loader_cfg.get("help_message")
            or (
                "Left click: positive point. Right click: negative point. "
                "Or draw a bounding box around the object."
            )
        )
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
            "min_pos_points": int(model_info.get("min_pos_points", loader_cfg.get("min_pos_points", 0))),
            "min_neg_points": int(model_info.get("min_neg_points", loader_cfg.get("min_neg_points", 0))),
            "startswith_box": bool(model_info.get("startswith_box", loader_cfg.get("startswith_box", False))),
            "startswith_box_optional": bool(
                model_info.get("startswith_box_optional", loader_cfg.get("startswith_box_optional", True))
            ),
            "animated_gif": str(model_info.get("animated_gif", loader_cfg.get("animated_gif", ""))),
            "labels": labels,
            "defaults": defaults,
            **code_field,
        }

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
        "supports_text_prompts": framework in TEXT_PROMPT_FRAMEWORKS,
        "labels": labels,
        "defaults": defaults,
        **code_field,
    }
