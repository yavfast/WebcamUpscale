"""[SP_WUS_02_13] PreCorrectImage — software pre-correction stage [2]."""

from __future__ import annotations

import logging
import time

import cv2
import numpy as np

from .models import PreCorrectionConfig, PreCorrectionResult
from .noise_detection import detect_and_correct_noise
from .utils import to_float32

logger = logging.getLogger(__name__)


def pre_correct_image(
    image: np.ndarray,
    config: PreCorrectionConfig,
    dark_frame: np.ndarray | None = None,
    defect_mask: np.ndarray | None = None,
    flat_field: np.ndarray | None = None,
) -> PreCorrectionResult:
    """Apply software pre-correction: [defect removal] → WB → exposure → gamma → auto-levels."""
    start = time.perf_counter()
    result = to_float32(image).copy()
    wb_gains: tuple[float, float, float] | None = None
    applied_gamma: float | None = None
    # [0] Sensor defect removal — first step, before all other corrections
    noise_result = None
    if config.noise_detection is not None and config.noise_detection.enabled:
        nr, _ = detect_and_correct_noise(
            result, config.noise_detection, dark_frame, defect_mask, flat_field
        )
        result = nr.image
        noise_result = nr

    # [1] White balance — gray world assumption
    if config.white_balance and result.shape[2] == 3:
        mean_per_ch = result.mean(axis=(0, 1))
        gray_mean = float(mean_per_ch.mean())
        safe = np.maximum(mean_per_ch, 1e-6)
        gains = gray_mean / safe
        wb_gains = (float(gains[0]), float(gains[1]), float(gains[2]))
        result = result * gains[np.newaxis, np.newaxis, :]

    # [2] Exposure compensation
    if config.exposure_compensation != 0.0:
        factor = 2.0 ** config.exposure_compensation
        result = result * factor

    # [3] Gamma correction
    if config.gamma_correction:
        gray = cv2.cvtColor(
            np.clip(result, 0, 1).astype(np.float32), cv2.COLOR_RGB2GRAY
        ) if result.shape[2] == 3 else result[..., 0]
        mean_brightness = float(gray.mean())
        if mean_brightness < 0.4:
            applied_gamma = 0.7
        elif mean_brightness > 0.7:
            applied_gamma = 1.5
        else:
            applied_gamma = config.gamma_target
        if applied_gamma != 1.0:
            result = np.power(np.clip(result, 0, 1), 1.0 / applied_gamma)

    # [4] Auto-levels — percentile stretch
    if config.auto_levels:
        low = np.percentile(result, config.levels_clip_percent)
        high = np.percentile(result, 100.0 - config.levels_clip_percent)
        if high - low > 1e-6:
            result = (result - low) / (high - low)

    # Overcorrection warning
    result_clipped = np.clip(result, 0.0, 1.0)
    overflow = float(np.mean((result < 0) | (result > 1.0)))
    if overflow > 0.05:
        logger.warning("OVERCORRECTION: %.1f%% pixels clipped after pre-correction", overflow * 100)

    result = result_clipped.astype(np.float32)
    elapsed = time.perf_counter() - start

    return PreCorrectionResult(
        image=result,
        applied_gamma=applied_gamma,
        white_balance_gains=wb_gains,
        noise_result=noise_result,
        processing_time_sec=elapsed,
    )
