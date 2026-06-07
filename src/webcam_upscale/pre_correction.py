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
    """Apply software pre-correction: [defect removal] → WB → exposure → tone curve → auto-levels.

    All brightness/colour operators are bounded contractions with fixed points at 0 and 1
    (no forced extremes): WB is log-damped + clamped + luma-preserving; exposure uses an
    inverse-exp highlight shoulder; the tone curve is grounded gamma p=ln(t)/ln(m) (damped)
    plus a sine inverse-S; auto-levels uses headroom + a gain cap + a strength blend. [C_PCR_03_01b]
    """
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

    # [1] White balance — gray world, LOG-DAMPED + CLAMPED + LUMA-PRESERVING [C_PCR_03_01b]
    # Raw gray-world (gray_mean/mean_ch) is unbounded: a near-zero channel mean blows the
    # gain up to ~1e5. We damp in the log domain (g**s pulls the gain toward 1), clamp to
    # [1/limit, limit], then renormalize so the luma is unchanged — WB stays purely chromatic.
    if config.white_balance and result.shape[2] == 3:
        mean_ch = _subsample_mean()
        gray_mean = float(mean_ch.mean())
        g_full = gray_mean / np.maximum(mean_ch, 1e-6)
        gains = np.power(g_full, config.wb_strength)  # log-domain damping toward 1
        # Luma-preserving renorm (keep WB purely chromatic), THEN clamp as the hard safety
        # bound — clamp last so a heavy tint can never blow a channel past wb_gain_limit.
        # Luma is preserved exactly while the clamp is inactive; when it bites, the bound
        # wins (small luma drift, which the tone curve then corrects).
        luma_after = float(np.dot(mean_ch * gains, _LUMA))
        if luma_after > 1e-6:
            gains = gains * (float(np.dot(mean_ch, _LUMA)) / luma_after)
        lo, hi = 1.0 / config.wb_gain_limit, config.wb_gain_limit
        gains = np.clip(gains, lo, hi)
        wb_gains = (float(gains[0]), float(gains[1]), float(gains[2]))
        result = result * gains[np.newaxis, np.newaxis, :]
        mean_ch = mean_ch * gains  # propagate through the linear gain (mean is linear)
        modified = True

    # [2] Exposure compensation — multiply then INVERSE-EXP soft shoulder (no hard highlight clip)
    if config.exposure_compensation != 0.0:
        factor = 2.0 ** config.exposure_compensation
        result = result * factor
        # Soft-shoulder: identity below knee, C¹-continuous at knee, asymptotic to 1 above.
        # Highlights roll off smoothly instead of slamming to white.
        knee = config.highlight_knee
        over = result - knee
        result = np.where(result <= knee, result,
                          knee + (1.0 - knee) * (1.0 - np.exp(-over / (1.0 - knee))))
        result = result.astype(np.float32, copy=False)
        mean_ch = None  # shoulder is non-linear → cached mean invalid
        modified = True

    # [3] Adaptive tone curve — grounded midtone gamma + sine inverse-S [C_PCR_03_01b].
    # Replaces the old inverted 3-step gamma. T(L)=L^p_eff then +(a/2π)·sin(2π·T1); applied to
    # luma with chroma scaled by T(L)/L. Fixed points T(0)=0, T(1)=1 → never forces extremes.
    if config.gamma_correction:
        sample = result[::step, ::step]
        if result.shape[2] == 3:
            if mean_ch is None:
                mean_ch = _subsample_mean()
            m = float(np.clip(np.dot(np.clip(mean_ch, 0.0, 1.0), _LUMA), 1e-4, 1.0 - 1e-4))
            l_samp = sample @ _LUMA
        else:
            l_samp = np.clip(sample[..., 0], 0.0, 1.0)
            m = float(np.clip(l_samp.mean(), 1e-4, 1.0 - 1e-4))
        # grounded gamma to map mean luma m → target t (T(m)=m^p=t ⇒ p=ln(t)/ln(m)),
        # damped toward identity and with manual gamma folded in, then clamped.
        p = float(np.log(config.tone_target) / np.log(m))
        p_eff = 1.0 + config.tone_strength * (p - 1.0)
        p_eff = float(np.clip(p_eff * config.gamma_target, 0.4, 2.5))
        applied_gamma = p_eff
        # sine inverse-S amplitude, adaptive to how much the scene sits at the edges
        p_dark = float(np.mean(l_samp < 0.15))
        p_bright = float(np.mean(l_samp > 0.85))
        a = config.tone_compression * min(1.0, max(0.0, p_dark + p_bright))
        two_pi = float(2.0 * np.pi)
        if result.shape[2] == 3:
            lum = result @ _LUMA
            t1 = np.power(np.clip(lum, 0.0, 1.0), p_eff)
            tcurve = np.clip(t1 + (a / two_pi) * np.sin(two_pi * t1), 0.0, 1.0)
            gain = tcurve / np.maximum(lum, 1e-6)
            result = result * gain[..., np.newaxis]
        else:
            lc = np.clip(result[..., 0], 0.0, 1.0)
            t1 = np.power(lc, p_eff)
            result[..., 0] = np.clip(t1 + (a / two_pi) * np.sin(two_pi * t1), 0.0, 1.0)
        result = result.astype(np.float32, copy=False)
        modified = True
        mean_ch = None  # tone curve is non-linear → cached mean no longer valid

    # [4] Auto-levels — SOFT: headroom + gain cap + strength blend [C_PCR_03_01b].
    # Plain percentile-stretch forces low→0/high→1 and explodes 1/(high-low) on flat scenes.
    # Here the stretch targets [headroom, 1-headroom], the amplification is capped, and the
    # result is blended with the input by levels_strength.
    if config.auto_levels:
        sample = result[::step, ::step]
        low = float(np.percentile(sample, config.levels_clip_percent))
        high = float(np.percentile(sample, 100.0 - config.levels_clip_percent))
        span = high - low
        if span > 1e-6:
            out_lo = config.levels_headroom
            out_hi = 1.0 - out_lo
            scale = min((out_hi - out_lo) / span, config.levels_max_gain)
            stretched = out_lo + (result - low) * scale
            s = config.levels_strength
            result = (1.0 - s) * result + s * stretched
            result = result.astype(np.float32, copy=False)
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
