"""Loader registry and factory for Model Hub frameworks."""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

from loaders.base import BaseInteractorLoader, BaseLoader, ImageEmbedding

SUPPORTED_FRAMEWORKS = ("ultralytics", "onnx", "pytorch", "sam2", "yolo_world")

_BUILTIN_LOADER_PATHS: dict[str, tuple[str, str]] = {
    "ultralytics": ("loaders.ultralytics_loader", "UltralyticsLoader"),
    "onnx": ("loaders.onnx_loader", "OnnxLoader"),
    "pytorch": ("loaders.pytorch_loader", "PyTorchLoader"),
    "sam2": ("loaders.sam2_loader", "Sam2Loader"),
    "yolo_world": ("loaders.yolo_world_loader", "YoloWorldLoader"),
}

_CUSTOM_LOADERS: dict[str, type[BaseLoader]] = {}


def register_loader(framework: str, loader_cls: type[BaseLoader]) -> None:
    """Register or override a loader class for a framework name."""
    if not issubclass(loader_cls, BaseLoader):
        raise TypeError(f"{loader_cls} must inherit from BaseLoader")
    _CUSTOM_LOADERS[framework.strip().lower()] = loader_cls


def get_loader_class(framework: str) -> type[BaseLoader]:
    """Resolve loader class by framework key using lazy imports."""
    key = framework.strip().lower()
    if key in _CUSTOM_LOADERS:
        return _CUSTOM_LOADERS[key]
    if key in _BUILTIN_LOADER_PATHS:
        module_name, attr_name = _BUILTIN_LOADER_PATHS[key]
        module = importlib.import_module(module_name)
        return getattr(module, attr_name)
    raise NotImplementedError(
        f"Unsupported framework '{framework}'. Supported: {', '.join(SUPPORTED_FRAMEWORKS)}"
    )


def create_loader(
    model_info: dict[str, Any],
    *,
    models_dir: Path | str | None = None,
) -> BaseLoader:
    """Instantiate the appropriate loader for a registered model record."""
    framework = model_info.get("framework")
    if not framework:
        raise ValueError("Model metadata missing 'framework'")
    loader_cls = get_loader_class(str(framework))
    return loader_cls(model_info, models_dir=models_dir)


__all__ = [
    "BaseLoader",
    "BaseInteractorLoader",
    "ImageEmbedding",
    "SUPPORTED_FRAMEWORKS",
    "register_loader",
    "get_loader_class",
    "create_loader",
]
