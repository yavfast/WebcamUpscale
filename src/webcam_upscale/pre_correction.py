"""[SP_WUS_02_13] PreCorrectImage — software pre-correction stage [2]."""

from __future__ import annotations

import logging
import time

import numpy as np

from .models import PreCorrectionConfig, PreCorrectionResult
from .noise_detection import AdaptiveDefectState, detect_and_correct_noise
from .utils import to_float32

logger = logging.getLogger(__name__)

# ITU-R 601 luma weights (match cv2.COLOR_RGB2GRAY) — lets gamma's brightness be derived
# from the per-channel means instead of a separate cvtColor pass. [C_PCR]
_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)

# [PL_PCR perf] The tone curve and exposure shoulder are smooth 1-D functions of a value
# in [0,1]. Evaluating them per-pixel costs full-frame np.power/np.sin/np.exp (~7 ms at
# 640×480). Instead we sample each into a small LUT once per frame and map every pixel by
# nearest-index lookup — no per-pixel transcendentals. Quantization error ≤ 1/_LUT_SIZE
# (< the 1/255 8-bit step), so the output stays within display tolerance. 1024 = 10-bit.
_LUT_SIZE = 1024


def _lut_map(values: np.ndarray, lut: np.ndarray, vmax: float = 1.0) -> np.ndarray:
    """Map `values` ∈ [0, vmax] through `lut` (sampled over the same [0, vmax]) by
    nearest-index lookup. Returns a fresh float32 array (same dtype as `lut`).

    `vmax` must cover the largest value that can reach this stage — upstream WB can push a
    channel/luma above 1.0, so the caller passes the reachable max; building the LUT over
    the same range keeps the lookup faithful to the reference math instead of clamping
    >1 inputs to the table end. Round-to-nearest avoids crushing very dark non-zero pixels
    into bucket 0. NaN/±inf are sanitized (NaN→0, +inf→last, -inf→0) so a stray non-finite
    pixel can never produce an out-of-bounds index.
    """
    n = lut.shape[0]
    scale = (n - 1) / vmax if vmax > 0.0 else float(n - 1)
    idx = values * scale
    idx += 0.5  # round to nearest bucket
    np.nan_to_num(idx, copy=False, nan=0.0, posinf=float(n - 1), neginf=0.0)
    np.clip(idx, 0.0, n - 1, out=idx)
    return lut[idx.astype(np.int32)]


def pre_correct_image(
    image: np.ndarray,
    config: PreCorrectionConfig,
    dark_frame: np.ndarray | None = None,
    defect_mask: np.ndarray | None = None,
    flat_field: np.ndarray | None = None,
    *,
    detection_state: "AdaptiveDefectState | None" = None,
    param_state: dict | None = None,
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

    # [C_PO_DEC_06] Opt-in EMA smoothing of estimated correction parameters across
    # frames: eff = (1−s)·new + s·prev. Active only when the caller owns a state dict
    # AND param_smoothing > 0 — otherwise a pass-through (bit-exact current behavior).
    # The stream clears the dict on scene_change so the params re-lock immediately.
    s_param = float(config.param_smoothing)

    def _smooth(key: str, value):
        if param_state is None or s_param <= 0.0:
            return value
        prev = param_state.get(key)
        new = value if prev is None else (1.0 - s_param) * value + s_param * prev
        param_state[key] = new
        return new

    # [0] Sensor defect removal — first step, before all other corrections
    if config.noise_detection is not None and config.noise_detection.enabled:
        nr, _ = detect_and_correct_noise(
            result, config.noise_detection, dark_frame, defect_mask, flat_field,
            state=detection_state,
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
        # Smoothing after the clamp: a convex combination of in-bounds gains stays in bounds.
        gains = np.asarray(_smooth("wb_gains", gains), dtype=np.float32)
        wb_gains = (float(gains[0]), float(gains[1]), float(gains[2]))
        result *= gains[np.newaxis, np.newaxis, :]  # in-place — result is ours
        mean_ch = mean_ch * gains  # propagate through the linear gain (mean is linear)
        modified = True

    # [2] Exposure compensation — multiply then INVERSE-EXP soft shoulder (no hard highlight clip).
    # [PL_PCR perf] The combined map x → shoulder(x·2^EV) is a 1-D function of the input value;
    # sample it into a LUT once and apply by index instead of full-frame np.where+np.exp.
    if config.exposure_compensation != 0.0:
        factor = 2.0 ** config.exposure_compensation
        knee = config.highlight_knee
        # LUT domain must cover the reachable input — WB (stage 1) can push a channel up to
        # ~wb_gain_limit, so sample over [0, max(1, actual max)] rather than assuming [0,1].
        vmax = max(1.0, float(result.max()))
        n_lut = _LUT_SIZE * int(np.ceil(vmax))  # keep ≥_LUT_SIZE buckets within [0,1]
        x = np.linspace(0.0, vmax, n_lut, dtype=np.float32)
        xf = x * factor
        over = xf - knee
        # identity below knee, C¹-continuous at knee, asymptotic to 1 above
        elut = np.where(xf <= knee, xf,
                        knee + (1.0 - knee) * (1.0 - np.exp(-over / (1.0 - knee)))).astype(np.float32)
        result = _lut_map(result, elut, vmax)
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
        p_eff = float(_smooth("tone_p_eff", float(np.clip(p_eff * config.gamma_target, 0.4, 2.5))))
        applied_gamma = p_eff
        # sine inverse-S amplitude, adaptive to how much the scene sits at the edges
        p_dark = float(np.mean(l_samp < 0.15))
        p_bright = float(np.mean(l_samp > 0.85))
        a = float(_smooth("tone_amplitude", config.tone_compression * min(1.0, max(0.0, p_dark + p_bright))))
        two_pi = float(2.0 * np.pi)
        # [PL_PCR perf] Sample T(L) into a LUT (1024 power+sin evals, negligible) and map the
        # full frame by index — replaces per-pixel np.power+np.sin over the luma. The curve is
        # defined on [0,1] (clip x), but the LUT domain extends to the reachable input max so a
        # WB-boosted luma/channel >1 maps faithfully (gain = curve(min(L,1))/L < 1), matching
        # the reference's clip-then-divide-by-unclipped-L.
        if result.shape[2] == 3:
            lum = result @ _LUMA
            vmax = max(1.0, float(lum.max()))
            n_lut = _LUT_SIZE * int(np.ceil(vmax))  # keep ≥_LUT_SIZE buckets within [0,1]
            x = np.linspace(0.0, vmax, n_lut, dtype=np.float32)
            t1 = np.clip(x, 0.0, 1.0) ** p_eff
            tcurve = np.clip(t1 + (a / two_pi) * np.sin(two_pi * t1), 0.0, 1.0).astype(np.float32)
            gain_lut = (tcurve / np.maximum(x, 1e-6)).astype(np.float32)  # folds the divide
            gain = _lut_map(lum, gain_lut, vmax)
            result *= gain[..., np.newaxis]  # in-place, chroma-preserving
        else:
            ch = result[..., 0]
            vmax = max(1.0, float(ch.max()))
            n_lut = _LUT_SIZE * int(np.ceil(vmax))
            x = np.linspace(0.0, vmax, n_lut, dtype=np.float32)
            t1 = np.clip(x, 0.0, 1.0) ** p_eff
            tcurve = np.clip(t1 + (a / two_pi) * np.sin(two_pi * t1), 0.0, 1.0).astype(np.float32)
            result[..., 0] = _lut_map(ch, tcurve, vmax)
        modified = True
        mean_ch = None  # tone curve is non-linear → cached mean no longer valid

    # [4] Auto-levels — SOFT: headroom + gain cap + strength blend [C_PCR_03_01b].
    # Plain percentile-stretch forces low→0/high→1 and explodes 1/(high-low) on flat scenes.
    # Here the stretch targets [headroom, 1-headroom], the amplification is capped, and the
    # result is blended with the input by levels_strength.
    # [PL_PCR perf] stretch + blend collapse to one affine map result·A + B, applied in-place.
    if config.auto_levels:
        sample = result[::step, ::step]
        low = float(_smooth("levels_low", float(np.percentile(sample, config.levels_clip_percent))))
        high = float(_smooth("levels_high", float(np.percentile(sample, 100.0 - config.levels_clip_percent))))
        span = high - low
        if span > 1e-6:
            out_lo = config.levels_headroom
            out_hi = 1.0 - out_lo
            scale = min((out_hi - out_lo) / span, config.levels_max_gain)
            s = config.levels_strength
            # (1-s)·x + s·(out_lo + (x-low)·scale)  ==  x·A + B
            a_lev = (1.0 - s) + s * scale
            b_lev = s * (out_lo - scale * low)
            result *= a_lev  # in-place
            result += b_lev
            modified = True

    # Only corrections can push values out of [0,1]; an untouched frame is already a
    # fresh float32 in [0,1] from to_float32 → skip the clip, the overflow scan, and the
    # final astype entirely. The overcorrection warning is diagnostic-only (no effect on
    # output), so compute it solely when something changed AND a logger would consume it.
    if modified:
        if logger.isEnabledFor(logging.WARNING):
            # [PL_PCR perf] diagnostic-only → estimate the clipped fraction on the strided
            # subsample (1/step² of the pixels) instead of scanning the full frame each call.
            samp = result[::step, ::step]
            overflow = float(np.mean((samp < 0.0) | (samp > 1.0)))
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
