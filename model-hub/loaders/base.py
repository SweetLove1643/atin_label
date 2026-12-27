"""Abstract base class for Model Hub framework loaders."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

import numpy as np
from PIL import Image, ImageOps

from registry.manager import MODELS_DIR, ImgSize, get_model_defaults, normalize_imgsz


@dataclass
class ImageEmbedding:
    """Cached encoded image representation produced by an interactor encoder."""

    features: Any
    orig_hw: tuple[int, int]
    nbytes: int
    device: str = "cpu"
    is_gpu: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


def estimate_tensor_bytes(obj: Any, *, _seen: set[int] | None = None) -> int:
    """Estimate memory footprint in bytes for nested numpy arrays, tensors, and byte buffers."""
    if obj is None:
        return 0
    seen = _seen if _seen is not None else set()
    obj_id = id(obj)
    if obj_id in seen:
        return 0
    seen.add(obj_id)

    if isinstance(obj, np.ndarray):
        return int(obj.nbytes)
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return int(len(obj))
    if hasattr(obj, "element_size") and hasattr(obj, "nelement"):
        try:
            return int(obj.element_size()) * int(obj.nelement())
        except Exception:
            pass
    if isinstance(obj, dict):
        return sum(
            estimate_tensor_bytes(k, _seen=seen) + estimate_tensor_bytes(v, _seen=seen)
            for k, v in obj.items()
        )
    if isinstance(obj, (list, tuple, set)):
        return sum(estimate_tensor_bytes(item, _seen=seen) for item in obj)
    if isinstance(obj, ImageEmbedding):
        return max(0, int(obj.nbytes))
    return 0


def detect_gpu_tensor(obj: Any, *, _seen: set[int] | None = None) -> bool:
    """Return True if *obj* or any nested element resides on a CUDA device."""
    if obj is None:
        return False
    seen = _seen if _seen is not None else set()
    obj_id = id(obj)
    if obj_id in seen:
        return False
    seen.add(obj_id)

    if getattr(obj, "is_cuda", False) is True:
        return True
    dev = getattr(obj, "device", None)
    if dev is not None and str(dev).strip().lower().startswith("cuda"):
        return True
    if isinstance(obj, dict):
        return any(detect_gpu_tensor(v, _seen=seen) for v in obj.values())
    if isinstance(obj, (list, tuple, set)):
        return any(detect_gpu_tensor(item, _seen=seen) for item in obj)
    return False


def _validate_point_pair(point: Any, *, name: str) -> list[float]:
    if not isinstance(point, Sequence) or isinstance(point, (str, bytes, bytearray)) or len(point) != 2:
        raise ValueError(f"{name} entries must be [x, y] pairs, got {point!r}")
    coords: list[float] = []
    for raw in point:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ValueError(f"{name} coordinates must be numbers, got {raw!r}")
        val = float(raw)
        if not math.isfinite(val):
            raise ValueError(f"{name} coordinates must be finite, got {raw!r}")
        coords.append(val)
    return coords


def normalize_interactor_prompts(
    *,
    pos_points: Any = None,
    neg_points: Any = None,
    obj_bbox: Any = None,
) -> tuple[list[list[float]], list[list[float]], list[float] | None]:
    """Validate and normalize interactor prompts into (pos_points, neg_points, xyxy_bbox)."""
    norm_pos: list[list[float]] = []
    if pos_points is not None:
        if not isinstance(pos_points, Sequence) or isinstance(pos_points, (str, bytes, bytearray)):
            raise ValueError("pos_points must be a list of [x, y] pairs")
        norm_pos = [_validate_point_pair(pt, name="pos_points") for pt in pos_points]

    norm_neg: list[list[float]] = []
    if neg_points is not None:
        if not isinstance(neg_points, Sequence) or isinstance(neg_points, (str, bytes, bytearray)):
            raise ValueError("neg_points must be a list of [x, y] pairs")
        norm_neg = [_validate_point_pair(pt, name="neg_points") for pt in neg_points]

    norm_bbox: list[float] | None = None
    if obj_bbox is not None:
        if not isinstance(obj_bbox, Sequence) or isinstance(obj_bbox, (str, bytes, bytearray)):
            raise ValueError("obj_bbox must be [[x1, y1], [x2, y2]] or [x1, y1, x2, y2]")
        if len(obj_bbox) == 0:
            norm_bbox = None
        elif len(obj_bbox) == 2 and isinstance(obj_bbox[0], Sequence) and isinstance(obj_bbox[1], Sequence):
            p1 = _validate_point_pair(obj_bbox[0], name="obj_bbox")
            p2 = _validate_point_pair(obj_bbox[1], name="obj_bbox")
            norm_bbox = [
                min(p1[0], p2[0]),
                min(p1[1], p2[1]),
                max(p1[0], p2[0]),
                max(p1[1], p2[1]),
            ]
        elif len(obj_bbox) == 4 and all(
            not isinstance(v, bool) and isinstance(v, (int, float)) for v in obj_bbox
        ):
            vals = [float(v) for v in obj_bbox]
            if not all(math.isfinite(v) for v in vals):
                raise ValueError("obj_bbox coordinates must be finite")
            norm_bbox = [
                min(vals[0], vals[2]),
                min(vals[1], vals[3]),
                max(vals[0], vals[2]),
                max(vals[1], vals[3]),
            ]
        else:
            raise ValueError("obj_bbox must be [[x1, y1], [x2, y2]] or [x1, y1, x2, y2]")

    return norm_pos, norm_neg, norm_bbox


class BaseLoader(ABC):
    """Base interface that all framework-specific model loaders implement."""

    def __init__(
        self,
        model_info: dict[str, Any],
        models_dir: Path | str | None = None,
    ) -> None:
        self.model_info = model_info
        base_dir = Path(models_dir) if models_dir is not None else MODELS_DIR
        self.weights_path = (base_dir / str(model_info["weights"])).resolve()
        if not self.weights_path.is_file():
            raise FileNotFoundError(self.weights_path)

    def resolve_params(
        self,
        *,
        conf: float | None = None,
        iou: float | None = None,
        imgsz: ImgSize | tuple[int, int] | str | None = None,
        device: str | None = None,
    ) -> dict[str, Any]:
        """Merge explicit per-call overrides onto model registry defaults."""
        params = get_model_defaults(self.model_info)
        if conf is not None:
            params["conf"] = float(conf)
        if iou is not None:
            params["iou"] = float(iou)
        if imgsz is not None:
            params["imgsz"] = normalize_imgsz(imgsz)
        if device is not None:
            params["device"] = device
        return params

    @staticmethod
    def load_pil_image(
        source: Path | str | Image.Image | np.ndarray,
    ) -> tuple[Image.Image, str]:
        """Load an image source into an EXIF-oriented RGB PIL Image and filename."""
        if isinstance(source, Image.Image):
            rgb = ImageOps.exif_transpose(source).convert("RGB")
            return rgb, getattr(source, "filename", None) or "image.jpg"

        if isinstance(source, np.ndarray):
            arr = source
            if arr.ndim == 2:
                pil = Image.fromarray(arr).convert("RGB")
            elif arr.ndim == 3:
                pil = Image.fromarray(arr).convert("RGB")
            else:
                raise ValueError(f"Unsupported ndarray image shape: {arr.shape}")
            return pil, "image.jpg"

        path = Path(source)
        if not path.is_file():
            raise FileNotFoundError(path)
        with Image.open(path) as img:
            rgb = ImageOps.exif_transpose(img).convert("RGB")
        return rgb, path.name

    @abstractmethod
    def predict_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        filename: str | None = None,
        relative_path: str | None = None,
        conf: float | None = None,
        iou: float | None = None,
        imgsz: ImgSize | tuple[int, int] | str | None = None,
        device: str | None = None,
        polygon_epsilon: float = 1.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Run inference on one image and return Schema v1.0 dictionary."""

    def predict_stream(
        self,
        sources: Iterable[Path | str | Image.Image | np.ndarray],
        *,
        root_dir: Path | None = None,
        **kwargs: Any,
    ) -> Iterator[dict[str, Any]]:
        """Yield Schema v1.0 prediction dicts one image at a time."""
        resolved_root = root_dir.resolve() if root_dir is not None else None
        for src in sources:
            rel_path = None
            filename = None
            if isinstance(src, (str, Path)):
                p = Path(src).resolve()
                filename = p.name
                if resolved_root is not None:
                    try:
                        rel_path = p.relative_to(resolved_root).as_posix()
                    except ValueError:
                        rel_path = p.name
            yield self.predict_image(
                src,
                filename=filename,
                relative_path=rel_path,
                **kwargs,
            )

    def encode_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        device: str | None = None,
        **kwargs: Any,
    ) -> ImageEmbedding:
        """Encode an image into a reusable embedding (supported by interactor loaders)."""
        raise NotImplementedError(
            f"Loader '{type(self).__name__}' does not support image encoding"
        )

    def decode_prompts(
        self,
        embedding: ImageEmbedding,
        *,
        pos_points: Any = None,
        neg_points: Any = None,
        obj_bbox: Any = None,
        multimask_output: bool | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Decode interactive prompts against a cached ImageEmbedding."""
        raise NotImplementedError(
            f"Loader '{type(self).__name__}' does not support prompt decoding"
        )

    def close(self) -> None:
        """Release model resources (override in subclasses if needed)."""


class BaseInteractorLoader(BaseLoader):
    """Abstract base class for split-encode/decode interactive segmentation loaders."""

    def predict_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        filename: str | None = None,
        relative_path: str | None = None,
        conf: float | None = None,
        iou: float | None = None,
        imgsz: ImgSize | tuple[int, int] | str | None = None,
        device: str | None = None,
        polygon_epsilon: float = 1.0,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raise NotImplementedError(
            "Interactor models require encode_image() and decode_prompts()"
        )

    @abstractmethod
    def encode_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        device: str | None = None,
        **kwargs: Any,
    ) -> ImageEmbedding:
        """Compute and return a reusable ImageEmbedding for *source*."""

    @abstractmethod
    def decode_prompts(
        self,
        embedding: ImageEmbedding,
        *,
        pos_points: Any = None,
        neg_points: Any = None,
        obj_bbox: Any = None,
        multimask_output: bool | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Decode point/box prompts using a precomputed ImageEmbedding."""
