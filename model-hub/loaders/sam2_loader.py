"""SAM 2 / SAM 2.1 interactive image segmentation loader for Model Hub.

Licences:
- Meta SAM 2 code (``facebookresearch/sam2``): Apache License 2.0.
- Meta SAM 2.1 checkpoints (``sam2.1_hiera_*.pt``): Apache License 2.0.
- This Model Hub integration: MIT License.

Checkpoints are NEVER downloaded at run time. Download them once using
``python -m scripts.download_sam2_weights`` before loading a ``sam2`` model.
"""

from __future__ import annotations

import importlib
import logging
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from loaders.base import (
    BaseInteractorLoader,
    ImageEmbedding,
    detect_gpu_tensor,
    estimate_tensor_bytes,
    normalize_interactor_prompts,
)

logger = logging.getLogger(__name__)

SAM2_MODEL_CONFIGS: dict[str, str] = {
    "tiny": "configs/sam2.1/sam2.1_hiera_t.yaml",
    "small": "configs/sam2.1/sam2.1_hiera_s.yaml",
    "base_plus": "configs/sam2.1/sam2.1_hiera_b+.yaml",
    "large": "configs/sam2.1/sam2.1_hiera_l.yaml",
}


def infer_sam2_model_cfg(
    weights_path: Path,
    loader_config: dict[str, Any] | None = None,
) -> str:
    """Resolve the Hydra config path for a local SAM 2 / SAM 2.1 checkpoint."""
    cfg = loader_config or {}
    if cfg.get("model_cfg"):
        return str(cfg["model_cfg"])

    variant = cfg.get("variant")
    if variant is not None:
        key = str(variant).strip().lower()
        if key in SAM2_MODEL_CONFIGS:
            return SAM2_MODEL_CONFIGS[key]
        raise ValueError(
            f"Unsupported SAM 2 variant '{variant}'. Supported: {', '.join(SAM2_MODEL_CONFIGS)}"
        )

    stem = Path(weights_path).stem.lower()
    if "tiny" in stem or stem.endswith("_t"):
        return SAM2_MODEL_CONFIGS["tiny"]
    if "small" in stem or stem.endswith("_s"):
        return SAM2_MODEL_CONFIGS["small"]
    if "base_plus" in stem or "baseplus" in stem or "bplus" in stem or stem.endswith("_b+"):
        return SAM2_MODEL_CONFIGS["base_plus"]
    if "large" in stem or stem.endswith("_l"):
        return SAM2_MODEL_CONFIGS["large"]

    raise ValueError(
        f"Could not infer SAM 2 model_cfg from '{Path(weights_path).name}'; "
        "set loader_config['model_cfg'] or loader_config['variant'] (tiny, small, base_plus, large)"
    )


def _resolve_torch_device(torch_mod: Any, device: str | None) -> Any:
    if device is None:
        return torch_mod.device("cuda:0" if torch_mod.cuda.is_available() else "cpu")
    dev_str = str(device).strip()
    if dev_str.isdigit():
        return torch_mod.device(f"cuda:{dev_str}")
    return torch_mod.device(dev_str)


def _detach_features(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _detach_features(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_detach_features(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_detach_features(v) for v in obj)
    detach = getattr(obj, "detach", None)
    if callable(detach):
        return detach()
    return obj


def _clone_feature_containers(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _clone_feature_containers(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clone_feature_containers(v) for v in obj]
    if isinstance(obj, tuple):
        return tuple(_clone_feature_containers(v) for v in obj)
    return obj


class Sam2Loader(BaseInteractorLoader):
    """Loads a local SAM 2 checkpoint once and splits image encoding from prompt decoding."""

    def __init__(
        self,
        model_info: dict[str, Any],
        models_dir: Path | str | None = None,
    ) -> None:
        super().__init__(model_info, models_dir=models_dir)
        self.loader_config = dict(model_info.get("loader_config") or {})
        self.plugin = None
        self._torch: Any = None
        self.model: Any = None
        self.predictor: Any = None

        plugin_path = self.loader_config.get("plugin")
        if plugin_path:
            self.plugin = importlib.import_module(str(plugin_path))
            self.predictor = self.plugin.load_predictor(
                self.weights_path,
                self.resolve_params().get("device"),
                self.loader_config,
            )
            return

        try:
            import torch
        except ImportError as exc:
            raise RuntimeError("PyTorch ('torch') is required to load SAM 2 models") from exc

        try:
            from sam2.build_sam import build_sam2
            from sam2.sam2_image_predictor import SAM2ImagePredictor
        except ImportError as exc:
            raise RuntimeError(
                "The 'sam2' package (facebookresearch/sam2, Apache-2.0) is required to load SAM 2 models"
            ) from exc

        self._torch = torch
        defaults = self.resolve_params()
        self.device = _resolve_torch_device(torch, defaults.get("device"))
        self.model_cfg = infer_sam2_model_cfg(self.weights_path, self.loader_config)

        logger.info(
            "Loading local SAM 2 model '%s' from %s (cfg=%s, device=%s)",
            model_info["name"],
            self.weights_path,
            self.model_cfg,
            self.device,
        )
        # Checkpoint must exist locally on disk (checked in super().__init__); never downloads at runtime.
        self.model = build_sam2(
            self.model_cfg,
            str(self.weights_path),
            device=self.device,
        )
        self.predictor = SAM2ImagePredictor(self.model)

    def encode_image(
        self,
        source: Path | str | Image.Image | np.ndarray,
        *,
        device: str | None = None,
        **kwargs: Any,
    ) -> ImageEmbedding:
        """Run only the SAM 2 image encoder and return an ImageEmbedding for caching."""
        if self.plugin is not None and hasattr(self.plugin, "encode_image"):
            pil_img, _ = self.load_pil_image(source)
            return self.plugin.encode_image(
                self.predictor,
                pil_img,
                device=device,
                config=self.loader_config,
                **kwargs,
            )

        pil_img, _ = self.load_pil_image(source)
        orig_w, orig_h = pil_img.size
        img_np = np.asarray(pil_img, dtype=np.uint8)

        with self._torch.inference_mode():
            self.predictor.set_image(img_np)
            raw_features = getattr(self.predictor, "_features", None)
            features = _detach_features(raw_features)
            orig_hw_list = getattr(self.predictor, "_orig_hw", None)
            if orig_hw_list and isinstance(orig_hw_list[0], (list, tuple)) and len(orig_hw_list[0]) == 2:
                orig_hw = (int(orig_hw_list[0][0]), int(orig_hw_list[0][1]))
            else:
                orig_hw = (orig_h, orig_w)
            reset = getattr(self.predictor, "reset_predictor", None)
            if callable(reset):
                reset()

        return ImageEmbedding(
            features=features,
            orig_hw=orig_hw,
            nbytes=estimate_tensor_bytes(features),
            device=str(self.device),
            is_gpu=detect_gpu_tensor(features),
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
        """Run only the SAM 2 prompt encoder + mask decoder against a cached embedding."""
        norm_pos, norm_neg, norm_bbox = normalize_interactor_prompts(
            pos_points=pos_points,
            neg_points=neg_points,
            obj_bbox=obj_bbox,
        )
        orig_h, orig_w = int(embedding.orig_hw[0]), int(embedding.orig_hw[1])
        if not norm_pos and not norm_neg and norm_bbox is None:
            return {
                "mask": np.zeros((orig_h, orig_w), dtype=np.uint8),
                "score": 0.0,
                "width": orig_w,
                "height": orig_h,
            }

        if self.plugin is not None and hasattr(self.plugin, "decode_prompts"):
            return self.plugin.decode_prompts(
                self.predictor,
                embedding,
                pos_points=norm_pos,
                neg_points=norm_neg,
                obj_bbox=norm_bbox,
                multimask_output=multimask_output,
                config=self.loader_config,
                **kwargs,
            )

        coords_list = norm_pos + norm_neg
        labels_list = [1] * len(norm_pos) + [0] * len(norm_neg)
        point_coords = (
            np.asarray(coords_list, dtype=np.float32) if coords_list else None
        )
        point_labels = (
            np.asarray(labels_list, dtype=np.int32) if labels_list else None
        )
        box = np.asarray(norm_bbox, dtype=np.float32) if norm_bbox is not None else None

        if multimask_output is None:
            use_multimask = box is None and len(labels_list) == 1
        else:
            use_multimask = bool(multimask_output)

        reset = getattr(self.predictor, "reset_predictor", None)
        try:
            self.predictor._features = _clone_feature_containers(embedding.features)
            self.predictor._orig_hw = [(orig_h, orig_w)]
            self.predictor._is_image_set = True
            self.predictor._is_batch = False

            with self._torch.inference_mode():
                masks, scores, _logits = self.predictor.predict(
                    point_coords=point_coords,
                    point_labels=point_labels,
                    box=box,
                    multimask_output=use_multimask,
                )
        finally:
            if callable(reset):
                reset()

        masks_arr = np.asarray(masks)
        scores_arr = np.asarray(scores, dtype=np.float32).reshape(-1)
        if masks_arr.ndim == 2:
            best_mask = (masks_arr > 0).astype(np.uint8)
            best_score = float(scores_arr[0]) if scores_arr.size else 1.0
        elif masks_arr.shape[0] == 0:
            best_mask = np.zeros((orig_h, orig_w), dtype=np.uint8)
            best_score = 0.0
        else:
            best_idx = int(np.argmax(scores_arr)) if scores_arr.size else 0
            best_mask = (masks_arr[best_idx] > 0).astype(np.uint8)
            best_score = float(scores_arr[best_idx]) if scores_arr.size else 1.0

        return {
            "mask": best_mask,
            "score": best_score,
            "width": orig_w,
            "height": orig_h,
        }

    def close(self) -> None:
        if self.predictor is not None:
            reset = getattr(self.predictor, "reset_predictor", None)
            if callable(reset):
                try:
                    reset()
                except Exception:
                    pass
        if self.plugin is not None and hasattr(self.plugin, "close"):
            try:
                self.plugin.close(self.predictor)
            except Exception:
                pass
        self.predictor = None
        self.model = None
        if self._torch is not None:
            cuda = getattr(self._torch, "cuda", None)
            if cuda is not None and cuda.is_available():
                cuda.empty_cache()
