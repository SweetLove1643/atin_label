"""Open-vocabulary detector (YOLO-World v2): finds objects described by text prompts.

Licences: ultralytics code and YOLO-World weights AGPL-3.0, CLIP code and weights MIT.

Ultralytics' own ``set_classes`` installs packages and downloads CLIP when they are missing.
This loader never calls it: it encodes text with a local CLIP file and sets the features itself.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Sequence

from loaders.base import BaseLoader
from loaders.ultralytics_loader import UltralyticsLoader

logger = logging.getLogger(__name__)

_MAX_CACHED_PROMPT_SETS = 64


class ClipTextEncoder:
    """Text half of a local CLIP checkpoint. Runs on CPU to leave the GPU to image models."""

    def __init__(self, weights_path: Path) -> None:
        try:
            import torch
            from clip import tokenize
            from clip.model import build_model
        except ImportError as exc:
            raise RuntimeError(
                "The 'clip' package (openai/CLIP) is required to find objects by text"
            ) from exc

        state = torch.jit.load(str(weights_path), map_location="cpu").state_dict()
        model = build_model(state).float().eval()
        # Text encoding only reads the dtype of the visual part, through its first convolution.
        model.visual.transformer = None
        self._torch = torch
        self._tokenize = tokenize
        self._model = model

    def __call__(self, prompts: Sequence[str]) -> Any:
        """Return unit-length features of shape (1, number of prompts, 512)."""
        with self._torch.no_grad():
            features = self._model.encode_text(self._tokenize(list(prompts), truncate=True))
            features = features / features.norm(dim=-1, keepdim=True)
        return features.unsqueeze(0)


class YoloWorldLoader(UltralyticsLoader):
    def __init__(
        self,
        model_info: dict[str, Any],
        models_dir: Path | str | None = None,
    ) -> None:
        BaseLoader.__init__(self, model_info, models_dir=models_dir)
        encoder_name = str((model_info.get("loader_config") or {}).get("text_encoder") or "")
        if not encoder_name or Path(encoder_name).name != encoder_name:
            raise ValueError("loader_config['text_encoder'] must be a file name next to the weights")
        encoder_path = self.weights_path.parent / encoder_name
        if not encoder_path.is_file():
            raise FileNotFoundError(encoder_path)

        try:
            from ultralytics import YOLOWorld
        except ImportError as exc:
            raise RuntimeError("The 'ultralytics' package is required for YOLO-World") from exc

        self.model = YOLOWorld(str(self.weights_path))
        self._encode_text = ClipTextEncoder(encoder_path)
        self._features: OrderedDict[tuple[str, ...], Any] = OrderedDict()
        # The prompts are state of the shared model: setting them and predicting is one step.
        self._lock = threading.Lock()
        logger.info("Text detector '%s' loaded from %s", model_info["name"], self.weights_path)

    def _set_prompts(self, prompts: tuple[str, ...]) -> None:
        features = self._features.get(prompts)
        if features is None:
            features = self._encode_text(prompts)
            self._features[prompts] = features
            if len(self._features) > _MAX_CACHED_PROMPT_SETS:
                self._features.popitem(last=False)
        else:
            self._features.move_to_end(prompts)

        names = dict(enumerate(prompts))
        network = self.model.model
        network.txt_feats = features
        network.model[-1].nc = len(prompts)
        network.names = names
        predictor = getattr(self.model, "predictor", None)
        if predictor is not None:
            predictor.model.names = names

    def predict_image(
        self,
        source: Any,
        *,
        text_prompts: Sequence[str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if not text_prompts:
            raise ValueError("This model requires text_prompts")
        with self._lock:
            self._set_prompts(tuple(text_prompts))
            return super().predict_image(source, **kwargs)

    def close(self) -> None:
        self._encode_text = None
        self._features.clear()
        super().close()
