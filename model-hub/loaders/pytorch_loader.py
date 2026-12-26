"""PyTorch (.pth / .pt / TorchScript) model loader supporting torchvision & custom plugins."""

from __future__ import annotations

import importlib
import logging
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from inference.schema import (
    binary_mask_to_polygons,
    build_detection,
    build_prediction_result,
)
from loaders.base import BaseLoader

logger = logging.getLogger(__name__)


def _load_plugin(module_path: str) -> Any:
    try:
        return importlib.import_module(module_path)
    except ImportError as exc:
        raise ImportError(
            f"Could not import PyTorch custom plugin '{module_path}'"
        ) from exc


def _resolve_torch_device(torch_mod: Any, device: str | None) -> Any:
    if device is None:
        return torch_mod.device("cuda:0" if torch_mod.cuda.is_available() else "cpu")
    dev_str = str(device).strip()
    if dev_str.isdigit():
        return torch_mod.device(f"cuda:{dev_str}")
    return torch_mod.device(dev_str)


def _extract_state_dict(checkpoint: Any) -> dict[str, Any]:
    if isinstance(checkpoint, dict):
        for key in ("model_state_dict", "state_dict", "model", "net"):
            if key in checkpoint and isinstance(checkpoint[key], dict):
                checkpoint = checkpoint[key]
                break
        if isinstance(checkpoint, dict):
            cleaned: dict[str, Any] = {}
            for k, v in checkpoint.items():
                new_k = k[7:] if k.startswith("module.") else k
                cleaned[new_k] = v
            return cleaned
    raise ValueError(
        "Checkpoint could not be unpacked into a state_dict; use a custom plugin for non-standard checkpoints"
    )


class PyTorchLoader(BaseLoader):
    """Loads TorchScript, torchvision det/seg checkpoints, or custom .pth plugins."""

    def __init__(
        self,
        model_info: dict[str, Any],
        models_dir: Path | str | None = None,
    ) -> None:
        super().__init__(model_info, models_dir=models_dir)
        self.loader_config = dict(model_info.get("loader_config") or {})
        self.preset = str(self.loader_config.get("preset", "custom")).lower()
        self.plugin = None

        if self.preset == "custom":
            plugin_path = self.loader_config.get("plugin")
            if not plugin_path:
                raise ValueError(
                    "PyTorch preset 'custom' requires loader_config['plugin'] "
                    "(e.g. 'loaders.custom.example_plugin')"
                )
            self.plugin = _load_plugin(str(plugin_path))
        elif self.preset not in ("torchscript", "torchvision_det", "torchvision_seg"):
            raise ValueError(f"Unsupported PyTorch preset: {self.preset}")

        try:
            import torch
        except ImportError as exc:
            raise RuntimeError(
                "PyTorch ('torch') is required to load PyTorch models"
            ) from exc

        self._torch = torch
        defaults = self.resolve_params()
        self.device = _resolve_torch_device(torch, defaults.get("device"))
        logger.info(
            "Loading PyTorch model '%s' from %s (preset=%s, device=%s)",
            model_info["name"],
            self.weights_path,
            self.preset,
            self.device,
        )

        if self.preset == "custom":
            self.model = self.plugin.load_model(
                self.weights_path,
                self.device,
                self.loader_config,
            )
            return

        if self.preset == "torchscript":
            plugin_path = self.loader_config.get("plugin")
            if plugin_path:
                self.plugin = _load_plugin(str(plugin_path))
            self.model = torch.jit.load(str(self.weights_path), map_location=self.device)
            self.model.eval()
            return

        # torchvision_det / torchvision_seg
        try:
            import torchvision.models.detection as tv_det
        except ImportError as exc:
            raise RuntimeError(
                "torchvision is required for torchvision_det / torchvision_seg presets"
            ) from exc

        arch = str(self.loader_config.get("arch", "")).strip()
        if not arch or not hasattr(tv_det, arch):
            raise ValueError(
                "torchvision presets require loader_config['arch'] matching a factory in torchvision.models.detection "
                "(e.g. 'fasterrcnn_resnet50_fpn' or 'maskrcnn_resnet50_fpn')"
            )

        labels = model_info.get("labels") or {}
        num_classes = int(self.loader_config.get("num_classes", len(labels) + 1))
        builder = getattr(tv_det, arch)
        model = builder(weights=None, weights_backbone=None, num_classes=num_classes)

        weights_only = bool(self.loader_config.get("weights_only", True))
        try:
            checkpoint = torch.load(
                str(self.weights_path),
                map_location=self.device,
                weights_only=weights_only,
            )
        except TypeError:
            checkpoint = torch.load(str(self.weights_path), map_location=self.device)

        if hasattr(checkpoint, "state_dict") and not isinstance(checkpoint, dict):
            model = checkpoint
        else:
            state_dict = _extract_state_dict(checkpoint)
            model.load_state_dict(state_dict)

        model.to(self.device)
        model.eval()
        self.model = model
        logger.info("PyTorch model '%s' loaded successfully (arch=%s)", model_info["name"], arch)

    def _normalize_detections(
        self,
        raw_items: list[dict[str, Any]],
        *,
        orig_w: int,
        orig_h: int,
        labels: dict[str, str],
        polygon_epsilon: float,
    ) -> list[dict[str, Any]]:
        detections: list[dict[str, Any]] = []
        for item in raw_items:
            cls_id = int(item["class_id"])
            cls_name = item.get(
                "class_name",
                str(labels.get(str(cls_id), labels.get(cls_id, str(cls_id)))),  # type: ignore[arg-type]
            )
            det = build_detection(
                class_id=cls_id,
                class_name=cls_name,
                confidence=float(item["confidence"]),
                bbox=item.get("bbox"),
                width=orig_w,
                height=orig_h,
                polygon=item.get("polygon"),
                polygons=item.get("polygons"),
                polygon_epsilon=polygon_epsilon,
            )
            if det is not None:
                detections.append(det)
        return detections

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
        params = self.resolve_params(conf=conf, iou=iou, imgsz=imgsz, device=device)
        pil_img, default_name = self.load_pil_image(source)
        orig_w, orig_h = pil_img.size
        labels = dict(self.model_info.get("labels") or {})
        task = str(self.model_info.get("task", "detection"))
        infer_device = _resolve_torch_device(self._torch, params.get("device"))

        if self.preset == "custom":
            raw_items = self.plugin.predict(
                self.model,
                pil_img,
                conf=params["conf"],
                iou=params["iou"],
                imgsz=params["imgsz"],
                device=infer_device,
                labels=labels,
                config=self.loader_config,
            )
        elif self.preset == "torchscript" and self.plugin is not None:
            raw_items = self.plugin.predict(
                self.model,
                pil_img,
                conf=params["conf"],
                iou=params["iou"],
                imgsz=params["imgsz"],
                device=infer_device,
                labels=labels,
                config=self.loader_config,
            )
        else:
            img_np = np.asarray(pil_img, dtype=np.float32) / 255.0
            tensor = self._torch.from_numpy(np.transpose(img_np, (2, 0, 1))).to(infer_device)
            with self._torch.inference_mode():
                outputs = self.model([tensor])
                if isinstance(outputs, tuple) and len(outputs) == 2 and isinstance(outputs[1], list):
                    outputs = outputs[1]
            pred = outputs[0]
            boxes = pred["boxes"].detach().cpu().numpy()
            scores = pred["scores"].detach().cpu().numpy()
            cls_ids = pred["labels"].detach().cpu().numpy()
            masks_tensor = pred.get("masks")
            masks_np = masks_tensor.detach().cpu().numpy() if masks_tensor is not None else None

            label_offset = int(self.loader_config.get("label_offset", 1))
            mask_threshold = float(self.loader_config.get("mask_threshold", 0.5))
            raw_items = []
            for idx in range(len(scores)):
                score = float(scores[idx])
                if score < params["conf"]:
                    continue
                raw_cls = int(cls_ids[idx]) - label_offset
                entry: dict[str, Any] = {
                    "class_id": raw_cls,
                    "confidence": score,
                    "bbox": boxes[idx].tolist(),
                }
                if masks_np is not None:
                    bin_mask = (masks_np[idx, 0] >= mask_threshold).astype(np.uint8)
                    polygons = binary_mask_to_polygons(bin_mask, epsilon=polygon_epsilon)
                    if polygons:
                        entry["polygons"] = polygons
                raw_items.append(entry)

        detections = self._normalize_detections(
            raw_items,
            orig_w=orig_w,
            orig_h=orig_h,
            labels=labels,
            polygon_epsilon=polygon_epsilon,
        )
        return build_prediction_result(
            model_name=self.model_info["name"],
            task=task,
            filename=filename or default_name,
            width=orig_w,
            height=orig_h,
            detections=detections,
            relative_path=relative_path,
        )

    def close(self) -> None:
        self.model = None
        if getattr(self, "_torch", None) is not None and self._torch.cuda.is_available():
            self._torch.cuda.empty_cache()
