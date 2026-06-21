"""[SP_WUS_02_15] AICorrectImage — neural post-correction stage [8]."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np

from .exceptions import WebcamUpscaleError
from .models import AICorrectionConfig, AICorrectionModelType, AICorrectionResult, DeviceType
from .utils import clip_image, require_gpu_available, to_float32

logger = logging.getLogger(__name__)

_model_cache: dict[str, object] = {}


def _load_model(config: AICorrectionConfig) -> object:
    cache_key = f"{config.model_type.value}:{config.model_path}:{config.device.value}"
    if cache_key in _model_cache:
        return _model_cache[cache_key]

    if not config.model_path or not Path(config.model_path).exists():
        raise WebcamUpscaleError("AI_MODEL_NOT_FOUND", f"Model not found: {config.model_path}")

    try:
        import torch

        device_str = "cuda" if config.device == DeviceType.GPU else "cpu"
        if config.device == DeviceType.GPU and not torch.cuda.is_available():
            # [PL_REFACTOR CF-10] spec code (see require_gpu_available); torch.cuda checked
            # directly here since torch is already imported in this load path.
            raise WebcamUpscaleError("GPU_BACKEND_UNAVAILABLE", "GPU inference is unavailable")

        state = torch.load(config.model_path, map_location=device_str, weights_only=True)
        _model_cache[cache_key] = state
        logger.info("AI correction model loaded: %s (%s)", config.model_type.value, config.model_path)
        return state
    except WebcamUpscaleError:
        raise
    except ImportError:
        raise WebcamUpscaleError("AI_MODEL_LOAD_FAILED", "PyTorch is required for AI correction")
    except Exception as exc:
        raise WebcamUpscaleError("AI_MODEL_LOAD_FAILED", f"Failed to load model: {exc}") from exc


def _inference_stub(image: np.ndarray, config: AICorrectionConfig) -> np.ndarray:
    """Stub inference — applies mild enhancement without actual neural network.

    Real implementation would route to model-specific inference:
    GENERAL_ENHANCE → Real-ESRGAN (scale=1), DENOISE → NAFNet,
    FACE_RESTORE → GFPGAN, ARTIFACT_REMOVE → model-specific.
    """
    if config.model_type == AICorrectionModelType.DENOISE:
        import cv2
        return cv2.bilateralFilter(image, d=5, sigmaColor=0.05, sigmaSpace=5.0)
    if config.model_type == AICorrectionModelType.GENERAL_ENHANCE:
        mean = image.mean()
        if mean < 0.45:
            return np.clip(image * 1.1, 0, 1).astype(np.float32)
        return image
    return image


def ai_correct_image(
    image: np.ndarray,
    config: AICorrectionConfig,
) -> AICorrectionResult:
    """Apply neural post-correction with strength blending."""
    require_gpu_available(config.device)

    start = time.perf_counter()
    array = to_float32(image)

    if config.strength == 0.0:
        return AICorrectionResult(
            image=array,
            model_type=config.model_type,
            strength=config.strength,
            processing_time_sec=time.perf_counter() - start,
        )

    try:
        _load_model(config)
    except WebcamUpscaleError:
        raise
    except Exception as exc:
        raise WebcamUpscaleError("AI_MODEL_LOAD_FAILED", str(exc)) from exc

    ai_output = clip_image(_inference_stub(array, config))

    # [SP_WUS_01_25] output = (1 - strength) * input + strength * ai_output
    result = (1.0 - config.strength) * array + config.strength * ai_output
    result = clip_image(result)
    elapsed = time.perf_counter() - start

    return AICorrectionResult(
        image=result,
        model_type=config.model_type,
        strength=config.strength,
        processing_time_sec=elapsed,
    )
