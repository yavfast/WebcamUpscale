"""[SP_WUS_02_13] PreCorrectImage — software pre-correction stage [2]."""

from __future__ import annotations

import logging
import time

import numpy as np

from .models import PreCorrectionConfig, PreCorrectionResult
from .noise_detection import detect_and_correct_noise
from .utils import to_float32

logger = logging.getLogger(__name__)

# ITU-R 601 luma weights (match cv2.COLOR_RGB2GRAY) — lets gamma's brightness be derived
# from the per-channel means instead of a separate cvtColor pass. [C_PCR]
_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


def pre_correct_image(
    image: np.ndarray,
    config: PreCorrectionConfig,
    dark_frame: np.ndarray | None = None,
    defect_mask: np.ndarray | None = None,
    flat_field: np.ndarray | None = None,
) -> PreCorrectionResult:
    """Apply software pre-correction: [defect removal] → WB → exposure → gamma → auto-levels."""
    start = time.perf_counter()
    result = to_float32(image)  # fresh float32 already in [0,1] (uint8→/255 or clip-copy)
    wb_gains: tuple[float, float, float] | None = None
    applied_gamma: float | None = None
    noise_result = None
    modified = False  # has any stage actually touched the pixels? gates the final clip/scan

    # Correction PARAMETERS are global statistics → estimate them on a strided subsample
    # (param_sample_step), not the full frame. The corrections themselves still touch every
    # pixel. `mean_ch` holds a running subsampled per-channel mean, computed once and
    # propagated through the LINEAR stages (WB gains, exposure factor) so White Balance and
    # Gamma share a single reduction; a non-linear stage (gamma power) invalidates it.
    step = max(1, int(config.param_sample_step))
    mean_ch: np.ndarray | None = None

    def _subsample_mean() -> np.ndarray:
        return result[::step, ::step].mean(axis=(0, 1))

    # [0] Sensor defect removal — first step, before all other corrections
    if config.noise_detection is not None and config.noise_detection.enabled:
        nr, _ = detect_and_correct_noise(
            result, config.noise_detection, dark_frame, defect_mask, flat_field
        )
        result = nr.image
        noise_result = nr
        modified = True

    # [1] White balance — gray world assumption (subsampled per-channel mean)
    if config.white_balance and result.shape[2] == 3:
        mean_ch = _subsample_mean()
        gray_mean = float(mean_ch.mean())
        gains = gray_mean / np.maximum(mean_ch, 1e-6)
        wb_gains = (float(gains[0]), float(gains[1]), float(gains[2]))
        result = result * gains[np.newaxis, np.newaxis, :]
        mean_ch = mean_ch * gains  # propagate through the linear gain (mean is linear)
        modified = True

    # [2] Exposure compensation
    if config.exposure_compensation != 0.0:
        factor = 2.0 ** config.exposure_compensation
        result = result * factor
        if mean_ch is not None:
            mean_ch = mean_ch * factor
        modified = True

    # [3] Gamma correction — brightness reuses mean_ch (luma = dot(channel means, weights))
    if config.gamma_correction:
        if result.shape[2] == 3:
            if mean_ch is None:
                mean_ch = _subsample_mean()
            mean_brightness = float(np.dot(np.clip(mean_ch, 0.0, 1.0), _LUMA))
        else:
            mean_brightness = float(np.clip(result[::step, ::step, 0], 0.0, 1.0).mean())
        if mean_brightness < 0.4:
            applied_gamma = 0.7
        elif mean_brightness > 0.7:
            applied_gamma = 1.5
        else:
            applied_gamma = config.gamma_target
        if applied_gamma != 1.0:
            result = np.power(np.clip(result, 0, 1), 1.0 / applied_gamma)
            modified = True
        mean_ch = None  # gamma is non-linear → cached mean no longer valid

    # [4] Auto-levels — percentile stretch (percentiles from the subsample — sort is costly)
    if config.auto_levels:
        sample = result[::step, ::step]
        low = np.percentile(sample, config.levels_clip_percent)
        high = np.percentile(sample, 100.0 - config.levels_clip_percent)
        if high - low > 1e-6:
            result = (result - low) / (high - low)
            modified = True

    # Only corrections can push values out of [0,1]; an untouched frame is already a
    # fresh float32 in [0,1] from to_float32 → skip the clip, the overflow scan, and the
    # final astype entirely. The overcorrection warning is diagnostic-only (no effect on
    # output), so compute it solely when something changed AND a logger would consume it.
    if modified:
        if logger.isEnabledFor(logging.WARNING):
            overflow = float(np.mean((result < 0.0) | (result > 1.0)))
            if overflow > 0.05:
                logger.warning("OVERCORRECTION: %.1f%% pixels clipped after pre-correction", overflow * 100)
        np.clip(result, 0.0, 1.0, out=result)  # in-place — result is ours after any stage
    elapsed = time.perf_counter() - start

    return PreCorrectionResult(
        image=result,
        applied_gamma=applied_gamma,
        white_balance_gains=wb_gains,
        noise_result=noise_result,
        processing_time_sec=elapsed,
    )
