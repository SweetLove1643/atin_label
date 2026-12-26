"""Ultralytics (.pt and exported .onnx) model loader."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from inference.schema import ultralytics_to_dict
from loaders.base import BaseLoader

logger = logging.getLogger(__name__)

_TASK_TO_ULTRALYTICS = {
    "detection": "detect",
    "segmentation": "segment",
    "pose": "pose",
    "classification": "classify",
}


class UltralyticsLoader(BaseLoader):
    """Loads Ultralytics checkpoints once and returns normalized Schema v1.0 dicts."""

    def __init__(
        self,
        model_info: dict[str, Any],
        models_dir: Path | str | None = None,
    ) -> None:
        super().__init__(model_info, models_dir=models_dir)
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise RuntimeError(
                "The 'ultralytics' package is required to load Ultralytics models"
            ) from exc

        logger.info("Loading Ultralytics model '%s' from %s", model_info["name"], self.weights_path)
        yolo_kwargs: dict[str, Any] = {}
        if self.weights_path.suffix.lower() == ".onnx":
            mapped_task = _TASK_TO_ULTRALYTICS.get(str(model_info.get("task", "")))
            if mapped_task:
                yolo_kwargs["task"] = mapped_task

        self.model = YOLO(str(self.weights_path), **yolo_kwargs)
        logger.info(
            "Model '%s' loaded successfully (task=%s, classes=%s)",
            model_info["name"],
            getattr(self.model, "task", model_info.get("task")),
            getattr(self.model, "names", model_info.get("labels")),
        )

    def predict(
        self,
        source: Path | str | Image.Image | np.ndarray,
        conf: float | None = None,
        iou: float | None = None,
        device: str | None = None,
        imgsz: int | list[int] | tuple[int, int] | str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Low-level Ultralytics prediction call (kept for backward compatibility)."""
        params = self.resolve_params(conf=conf, iou=iou, imgsz=imgsz, device=device)
        effective_imgsz = tuple(params["imgsz"]) if isinstance(params["imgsz"], list) else params["imgsz"]
        predict_kwargs: dict[str, Any] = {
            "source": str(source) if isinstance(source, Path) else source,
            "conf": params["conf"],
            "iou": params["iou"],
            "imgsz": effective_imgsz,
            "verbose": False,
        }
        if params["device"] is not None:
            predict_kwargs["device"] = params["device"]
        predict_kwargs.update(kwargs)
        return self.model.predict(**predict_kwargs)

    def predict_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        filename: str | None = None,
        relative_path: str | None = None,
        conf: float | None = None,
        iou: float | None = None,
        imgsz: int | list[int] | tuple[int, int] | str | None = None,
        device: str | None = None,
        polygon_epsilon: float = 1.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Run inference on one image and normalize output to Schema v1.0."""
        resolved_filename = filename
        if resolved_filename is None and isinstance(source, (str, Path)):
            resolved_filename = Path(source).name
        elif resolved_filename is None and isinstance(source, Image.Image):
            resolved_filename = getattr(source, "filename", None) or "image.jpg"

        predict_source: Any = str(source) if isinstance(source, Path) else source
        if isinstance(source, Image.Image) and source.mode != "RGB":
            predict_source = source.convert("RGB")

        results = self.predict(
            source=predict_source,
            conf=conf,
            iou=iou,
            imgsz=imgsz,
            device=device,
            save=False,
            **kwargs,
        )
        if not results:
            pil_img, default_name = self.load_pil_image(source)
            return ultralytics_to_dict(
                _EmptyUltralyticsResult(pil_img.size),
                self.model_info["name"],
                task=self.model_info.get("task", "detection"),
                filename=resolved_filename or default_name,
                relative_path=relative_path,
                polygon_epsilon=polygon_epsilon,
            )

        return ultralytics_to_dict(
            results[0],
            self.model_info["name"],
            task=self.model_info.get("task"),
            filename=resolved_filename,
            relative_path=relative_path,
            polygon_epsilon=polygon_epsilon,
        )

    def close(self) -> None:
        self.model = None
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


class _EmptyUltralyticsResult:
    """Fallback shim when Ultralytics returns an empty list."""

    def __init__(self, size: tuple[int, int]) -> None:
        w, h = size
        self.orig_shape = (h, w)
        self.boxes = None
        self.masks = None
        self.names = {}
        self.path = "image.jpg"
