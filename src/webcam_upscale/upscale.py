from __future__ import annotations

import time

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import DeviceType, UpscaleConfig, UpscaleMethod, UpscaleResult, is_shader_upscale_method
from .shader_runtime import upscale_with_shader_backend
from .umat_ops import StageOps
from .utils import available_gpu, clip_image, to_float32


# [SP_PO_02_02] resize + GaussianBlur run on the stage's ops backend (UMat when planned);
# the detail subtraction/add stays on host numpy.
def _detail_preserving_upscale(
    image: np.ndarray, scale_factor: int, strength: float, ops: StageOps
) -> np.ndarray:
    array = to_float32(image)
    height, width = array.shape[:2]
    src = ops.to_device(array)
    upscaled_d = ops.resize(src, (width * scale_factor, height * scale_factor), cv2.INTER_CUBIC)
    blurred_d = ops.gaussian_blur(upscaled_d, (0, 0), 0.8)
    upscaled = ops.to_host(upscaled_d)
    blurred = ops.to_host(blurred_d)
    detail = upscaled - blurred
    return clip_image(upscaled + strength * detail)


def upscale_image(
    image: np.ndarray, config: UpscaleConfig, *, ops: StageOps | None = None
) -> UpscaleResult:
    start = time.perf_counter()
    array = to_float32(image)
    ops = ops or StageOps()

    if config.device == DeviceType.GPU and not available_gpu():
        raise WebcamUpscaleError("GPU_UNAVAILABLE", "GPU inference is unavailable")

    if config.method == UpscaleMethod.BICUBIC:
        height, width = array.shape[:2]
        src = ops.to_device(array)
        upscaled = ops.resize(src, (width * config.scale_factor, height * config.scale_factor), cv2.INTER_CUBIC)
        result = ops.to_host(upscaled)
    elif config.method == UpscaleMethod.REAL_ESRGAN:
        if not config.model_path:
            raise WebcamUpscaleError("MODEL_NOT_FOUND", "model_path is required")
        result = _detail_preserving_upscale(array, config.scale_factor, 0.25, ops)
    elif config.method == UpscaleMethod.SWINIR:
        if not config.model_path:
            raise WebcamUpscaleError("MODEL_NOT_FOUND", "model_path is required")
        result = _detail_preserving_upscale(array, config.scale_factor, 0.35, ops)
    elif config.method == UpscaleMethod.HAT:
        if not config.model_path:
            raise WebcamUpscaleError("MODEL_NOT_FOUND", "model_path is required")
        result = _detail_preserving_upscale(array, config.scale_factor, 0.45, ops)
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
