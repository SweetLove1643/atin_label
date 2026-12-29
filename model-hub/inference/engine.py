"""Framework-independent inference engine entrypoint."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Iterator

import numpy as np
from PIL import Image

from loaders import create_loader
from loaders.base import ImageEmbedding
from registry.manager import get_model, resolve_model_kind

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff")


class InferenceEngine:
    """Loads a registered model by name and outputs unified Schema v1.0 predictions."""

    def __init__(
        self,
        model_name: str,
        *,
        registry_file: Path | str | None = None,
        models_dir: Path | str | None = None,
    ) -> None:
        self.model_info = get_model(model_name, registry_file=registry_file)
        self.loader = create_loader(self.model_info, models_dir=models_dir)

    @property
    def kind(self) -> str:
        """Return model kind ('detector' or 'interactor')."""
        return resolve_model_kind(
            self.model_info.get("kind"),
            framework=self.model_info.get("framework"),
        )

    def encode_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        device: str | None = None,
        **kwargs: Any,
    ) -> ImageEmbedding:
        """Encode an image into a reusable embedding via an interactor loader."""
        return self.loader.encode_image(source, device=device, **kwargs)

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
        return self.loader.decode_prompts(
            embedding,
            pos_points=pos_points,
            neg_points=neg_points,
            obj_bbox=obj_bbox,
            multimask_output=multimask_output,
            **kwargs,
        )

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
        """Run inference on a single image and return Schema v1.0 dict."""
        return self.loader.predict_image(
            source,
            filename=filename,
            relative_path=relative_path,
            conf=conf,
            iou=iou,
            imgsz=imgsz,
            device=device,
            polygon_epsilon=polygon_epsilon,
            **kwargs,
        )

    def predict(
        self,
        source: Path | str | Image.Image | np.ndarray,
        **kwargs: Any,
    ) -> dict[str, Any] | list[dict[str, Any]]:
        """Run inference on a single image or directory of images."""
        if isinstance(source, (str, Path)):
            path = Path(source)
            if path.is_dir():
                images = sorted(
                    p
                    for p in path.iterdir()
                    if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS
                )
                return list(self.predict_stream(images, root_dir=path, **kwargs))
        return self.predict_image(source, **kwargs)

    def predict_stream(
        self,
        sources: Iterable[Path | str | Image.Image | np.ndarray],
        *,
        root_dir: Path | None = None,
        **kwargs: Any,
    ) -> Iterator[dict[str, Any]]:
        """Stream predictions one image at a time."""
        return self.loader.predict_stream(sources, root_dir=root_dir, **kwargs)

    def close(self) -> None:
        """Release underlying loader resources."""
        self.loader.close()
