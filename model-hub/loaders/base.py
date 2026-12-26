"""Abstract base class for Model Hub framework loaders."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Iterable, Iterator

import numpy as np
from PIL import Image, ImageOps

from registry.manager import MODELS_DIR, ImgSize, get_model_defaults, normalize_imgsz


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

    def close(self) -> None:
        """Release model resources (override in subclasses if needed)."""
