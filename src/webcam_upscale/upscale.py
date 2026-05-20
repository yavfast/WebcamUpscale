from __future__ import annotations

import time

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import DeviceType, UpscaleConfig, UpscaleMethod, UpscaleResult, is_shader_upscale_method
from .shader_runtime import upscale_with_shader_backend
from .utils import available_gpu, clip_image, to_float32


def _detail_preserving_upscale(image: np.ndarray, scale_factor: int, strength: float) -> np.ndarray:
    array = to_float32(image)
    height, width = array.shape[:2]
    upscaled = cv2.resize(array, (width * scale_factor, height * scale_factor), interpolation=cv2.INTER_CUBIC)
    blurred = cv2.GaussianBlur(upscaled, (0, 0), 0.8)
    detail = upscaled - blurred
    return clip_image(upscaled + strength * detail)


def upscale_image(image: np.ndarray, config: UpscaleConfig) -> UpscaleResult:
    start = time.perf_counter()
    array = to_float32(image)

    if config.device == DeviceType.GPU and not available_gpu():
        raise WebcamUpscaleError("GPU_UNAVAILABLE", "GPU inference is unavailable")

    if config.method == UpscaleMethod.BICUBIC:
        height, width = array.shape[:2]
        result = cv2.resize(array, (width * config.scale_factor, height * config.scale_factor), interpolation=cv2.INTER_CUBIC)
    elif config.method == UpscaleMethod.REAL_ESRGAN:
        if not config.model_path:
            raise WebcamUpscaleError("MODEL_NOT_FOUND", "model_path is required")
        result = _detail_preserving_upscale(array, config.scale_factor, 0.25)
    elif config.method == UpscaleMethod.SWINIR:
        if not config.model_path:
            raise WebcamUpscaleError("MODEL_NOT_FOUND", "model_path is required")
        result = _detail_preserving_upscale(array, config.scale_factor, 0.35)
    elif config.method == UpscaleMethod.HAT:
        if not config.model_path:
            raise WebcamUpscaleError("MODEL_NOT_FOUND", "model_path is required")
        result = _detail_preserving_upscale(array, config.scale_factor, 0.45)
    elif is_shader_upscale_method(config.method):
        result = upscale_with_shader_backend(array, config)
    else:
        raise WebcamUpscaleError("OFFSETS_REQUIRED", "MFSR must be handled inside the accumulation stage")

    return UpscaleResult(
        image=clip_image(result),
        scale_factor=config.scale_factor,
        method=config.method,
        processing_time_sec=time.perf_counter() - start,
    )
