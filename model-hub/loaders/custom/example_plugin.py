"""Template custom plugin for PyTorch (.pth) and custom ONNX models.

Register a model using this plugin via:
  python -m scripts.register_model \\
    --name my_custom_model \\
    --framework pytorch \\
    --task detection \\
    --weights my_custom_model.pth \\
    --labels person,vehicle \\
    --preset custom \\
    --plugin loaders.custom.example_plugin
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image


def load_model(weights_path: Path, device: Any, config: dict[str, Any]) -> Any:
    """Load and return an eval-mode PyTorch model on `device`."""
    import torch

    checkpoint = torch.load(str(weights_path), map_location=device, weights_only=True)
    # Replace the lines below with your actual model instantiation + load_state_dict().
    raise NotImplementedError(
        f"Implement load_model() in your custom plugin for {weights_path.name} (got {type(checkpoint).__name__})"
    )


def predict(
    model: Any,
    pil_image: Image.Image,
    *,
    conf: float,
    iou: float,
    imgsz: int,
    device: Any,
    labels: dict[str, str],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run inference on `pil_image` (RGB) and return normalized detection dicts.

    Each returned item should contain:
      - class_id: int
      - confidence: float
      - bbox: [x1, y1, x2, y2] in original pixel coordinates
      - polygon / polygons (optional, for segmentation): [[x, y], ...]
    """
    raise NotImplementedError("Implement predict() in your custom plugin")


def preprocess(pil_image: Image.Image, *, imgsz: tuple[int, int], config: dict[str, Any]):
    """Optional hook for ONNX preset='custom' -> returns (input_tensor, meta)."""
    raise NotImplementedError("Implement preprocess() for custom ONNX models")


def postprocess(
    outputs: list[Any],
    *,
    orig_size: tuple[int, int],
    conf: float,
    iou: float,
    labels: dict[str, str],
    meta: dict[str, Any],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """Optional hook for ONNX preset='custom' -> returns list of detection dicts."""
    raise NotImplementedError("Implement postprocess() for custom ONNX models")
