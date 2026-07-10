"""[SP_WUS_02_13] PreCorrectImage — software pre-correction stage [2]."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import cv2
import numpy as np

from .models import NoiseDetectionResult, PreCorrectionConfig, PreCorrectionResult
from .noise_detection import AdaptiveDefectState, detect_and_correct_noise
from .umat_ops import StageOps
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
    # [rule numpy-broadcast-vs-cv2-primitives / spike precorr_accum_30ms] np.take with
    # mode="clip" folds the range clamp into the gather — one full-frame pass fewer than
    # np.clip + fancy-index, index-identical for every sanitized value (trunc(x+0.5) of a
    # negative fraction is 0, matching the old float clip; the sanitize above still runs
    # BEFORE astype per rule lut-perf-safety). Requires values ≲ vmax (the docstring
    # contract): a finite value whose scaled index exceeded int32 would wrap to lut[0],
    # unreachable while callers build vmax from the data max.
    return np.take(lut, idx.astype(np.int32), mode="clip")


def pre_correct_image(
    image: np.ndarray,
    config: PreCorrectionConfig,
    dark_frame: np.ndarray | None = None,
    defect_mask: np.ndarray | None = None,
    flat_field: np.ndarray | None = None,
    *,
    detection_state: "AdaptiveDefectState | None" = None,
    param_state: dict | None = None,
    consume_input: bool = False,
) -> PreCorrectionResult:
    """Apply software pre-correction: [defect removal] → WB → exposure → tone curve → auto-levels.

    All brightness/colour operators are bounded contractions with fixed points at 0 and 1
    (no forced extremes): WB is log-damped + clamped + luma-preserving; exposure uses an
    inverse-exp highlight shoulder; the tone curve is grounded gamma p=ln(t)/ln(m) (damped)
    plus a sine inverse-S; auto-levels uses headroom + a gain cap + a strength blend. [C_PCR_03_01b]

    ``consume_input=True`` transfers ownership of ``image`` to this function: the caller
    guarantees a fresh, normalized float32 frame in [0,1] that nobody else references, and
    the corrections mutate it in place instead of paying a full-frame clip-copy (~1 ms
    @640×480 — [C_PO_03_01_09], spike precorr_accum_30ms). Non-float32 inputs always copy.
    """
    start = time.perf_counter()
    if consume_input and image.dtype == np.float32:
        result = image  # caller-owned fresh float32 in [0,1] — mutate in place
    else:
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
        # [rule numpy-broadcast-vs-cv2-primitives] Per-channel gain via cv2.multiply
        # (4-tuple Scalar), in place — bit-identical to the numpy channel broadcast
        # (`result *= gains[None, None, :]`) and ~6× faster on 2-core CPUs
        # (11.8→1.9 ms @640×480, spike precorr_accum_30ms).
        cv2.multiply(result, (*wb_gains, 1.0), dst=result)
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
            # [rule numpy-broadcast-vs-cv2-primitives] Luma-gain via merge+multiply,
            # in place — bit-identical to `result *= gain[..., None]` (elementwise
            # float32 product), 7.5→~2.3 ms @640×480 (spike precorr_accum_30ms).
            cv2.multiply(result, cv2.merge([gain, gain, gain]), dst=result)  # chroma-preserving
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


# ---------------------------------------------------------------------------
# [PL_PO Phase 6d] [C_PO_DEC_04] Estimate/apply split for the GPU-resident port.
#
# `pre_correct_image` above stays the CPU reference path (bit-exact current
# behavior). The resident stream path splits the stage into:
#   - estimate_pre_correction (CPU prelude): the CPU-only noise steps (dark
#     subtract, selective defect replacement, throttled MAD detection) plus all
#     correction-PARAMETER estimation, replayed on the strided subsample exactly
#     as the reference does it;
#   - apply_correction_plan (ops backend): the full-frame corrections expressed
#     in the StageOps vocabulary — runs on UMat inside the resident zone, or on
#     ndarray as the CPU fallback when the zone declines a frame.
#
# The apply chain uses the ANALYTIC per-pixel math (cv2 pow / polarToCart-sin /
# exp), not the reference's integer LUT: the tone curve is a LUMA-GAIN (a
# per-channel LUT cannot express it), the WB output exceeds the uint8 LUT
# domain, and analytic measured both faster and more exact (≤5e-4 vs the LUT
# path's own ≤1/1024 quantization; gate ≤1/255). Recorded as a deviation from
# the PL_PO 6d letter ("256-entry cv2.LUT") in the plan changelog.
# ---------------------------------------------------------------------------

_TWO_PI = float(2.0 * np.pi)

# Unit-magnitude planes for ops.sin (shape-only, cached per hotpath-shape-derived-cache;
# the resident executor passes its own persistent UMat slot instead). Unlocked shared
# dict: GIL-atomic get/set; a concurrent clear() at worst costs one benign rebuild.
_ONES_CACHE: dict[tuple[int, int], np.ndarray] = {}


def _ones_like_2d(h: int, w: int) -> np.ndarray:
    key = (h, w)
    cached = _ONES_CACHE.get(key)
    if cached is None:
        if len(_ONES_CACHE) >= 4:
            _ONES_CACHE.clear()
        cached = _ONES_CACHE[key] = np.ones((h, w), dtype=np.float32)
    return cached


@dataclass
class PreCorrectionPlan:
    """Per-frame correction parameters from the CPU prelude.

    `frame` already carries the CPU-side noise steps; the remaining fields are
    the full-frame corrections for `apply_correction_plan`, in stage order.
    """

    frame: np.ndarray
    flat_field: np.ndarray | None = None
    banding_matrix: np.ndarray | None = None
    banding_generation: int = 0
    wb_gains: tuple[float, float, float] | None = None
    exposure: tuple[float, float] | None = None  # (factor, knee)
    tone: tuple[float, float] | None = None      # (p_eff, amplitude)
    levels: tuple[float, float] | None = None    # (a_lev, b_lev)
    modified: bool = False
    noise_result: NoiseDetectionResult | None = None
    applied_gamma: float | None = None


def estimate_pre_correction(
    image: np.ndarray,
    config: PreCorrectionConfig,
    dark_frame: np.ndarray | None = None,
    defect_mask: np.ndarray | None = None,
    flat_field: np.ndarray | None = None,
    *,
    detection_state: AdaptiveDefectState | None = None,
    param_state: dict | None = None,
) -> PreCorrectionPlan:
    """CPU prelude of the resident pre-correction port (3-channel RGB only).

    Steps the SAME throttle/smoothing state as `pre_correct_image`, exactly once
    — after calling this, apply the returned plan (on either backend); do NOT
    call `pre_correct_image` for the same frame.
    """
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("estimate_pre_correction requires an (H, W, 3) frame")
    result = to_float32(image)
    plan = PreCorrectionPlan(frame=result)

    # [0] Sensor defect removal — CPU steps run here; flat/banding defer to apply.
    deferred = None
    if config.noise_detection is not None and config.noise_detection.enabled:
        nr, deferred = detect_and_correct_noise(
            result, config.noise_detection, dark_frame, defect_mask, flat_field,
            state=detection_state, defer_full_frame=True,
        )
        result = nr.image
        plan.frame = result
        plan.noise_result = nr
        plan.modified = True
        if deferred is not None:
            plan.flat_field = deferred.flat_field
            plan.banding_matrix = deferred.banding_matrix
            plan.banding_generation = deferred.banding_generation

    # Parameter estimation replays the correction chain on the strided subsample —
    # the same [::step, ::step] slice the reference estimates on. Every correction
    # is per-pixel, so applying it to the slice equals slicing the corrected frame.
    step = max(1, int(config.param_sample_step))
    sub = np.array(result[::step, ::step], dtype=np.float32, copy=True)
    if plan.flat_field is not None:
        np.clip(
            sub / np.maximum(plan.flat_field[::step, ::step], 1e-6),
            0.0, 1.0, out=sub,
        )
    if plan.banding_matrix is not None:
        sub -= plan.banding_matrix[::step, ::step]
    if deferred is not None:
        np.clip(sub, 0.0, 1.0, out=sub)  # the deferred noise-stage final clip

    mean_ch: np.ndarray | None = None
    s_param = float(config.param_smoothing)

    def _smooth(key: str, value):
        # Mirror of pre_correct_image._smooth — same keys, same state dict.
        if param_state is None or s_param <= 0.0:
            return value
        prev = param_state.get(key)
        new = value if prev is None else (1.0 - s_param) * value + s_param * prev
        param_state[key] = new
        return new

    # [1] White balance — identical parameter math to the reference ([C_PCR_03_01b]).
    if config.white_balance:
        mean_ch = np.asarray(sub.mean(axis=(0, 1)))
        gray_mean = float(mean_ch.mean())
        g_full = gray_mean / np.maximum(mean_ch, 1e-6)
        gains = np.power(g_full, config.wb_strength)
        luma_after = float(np.dot(mean_ch * gains, _LUMA))
        if luma_after > 1e-6:
            gains = gains * (float(np.dot(mean_ch, _LUMA)) / luma_after)
        lo, hi = 1.0 / config.wb_gain_limit, config.wb_gain_limit
        gains = np.clip(gains, lo, hi)
        gains = np.asarray(_smooth("wb_gains", gains), dtype=np.float32)
        plan.wb_gains = (float(gains[0]), float(gains[1]), float(gains[2]))
        sub *= gains[np.newaxis, np.newaxis, :]
        mean_ch = mean_ch * gains
        plan.modified = True

    # [2] Exposure shoulder — direct math on the subsample (the reference's LUT is
    # an approximation of this same formula; ≤1/1024 parameter drift).
    if config.exposure_compensation != 0.0:
        factor = 2.0 ** config.exposure_compensation
        knee = config.highlight_knee
        plan.exposure = (float(factor), float(knee))
        xf = sub * factor
        over = xf - knee
        sub = np.where(
            xf <= knee, xf,
            knee + (1.0 - knee) * (1.0 - np.exp(-over / (1.0 - knee))),
        ).astype(np.float32)
        mean_ch = None
        plan.modified = True

    # [3] Adaptive tone curve — identical parameter math to the reference.
    if config.gamma_correction:
        if mean_ch is None:
            mean_ch = np.asarray(sub.mean(axis=(0, 1)))
        m = float(np.clip(np.dot(np.clip(mean_ch, 0.0, 1.0), _LUMA), 1e-4, 1.0 - 1e-4))
        l_samp = sub @ _LUMA
        p = float(np.log(config.tone_target) / np.log(m))
        p_eff = 1.0 + config.tone_strength * (p - 1.0)
        p_eff = float(_smooth("tone_p_eff", float(np.clip(p_eff * config.gamma_target, 0.4, 2.5))))
        plan.applied_gamma = p_eff
        p_dark = float(np.mean(l_samp < 0.15))
        p_bright = float(np.mean(l_samp > 0.85))
        a = float(_smooth("tone_amplitude", config.tone_compression * min(1.0, max(0.0, p_dark + p_bright))))
        plan.tone = (p_eff, a)
        # Apply to the subsample with the reference's OWN gain-LUT construction so
        # [4] sees the same post-tone percentiles (incl. the bucket-0 crush of
        # near-black pixels — see apply_correction_plan). vmax comes from the
        # subsample (the full post-WB luma doesn't exist on CPU): grid spacing
        # deviates only when the true frame max exceeds the subsample max past 1.0
        # — a ≤1-bucket shift on percentile inputs.
        vmax = max(1.0, float(l_samp.max()))
        n_lut = _LUT_SIZE * int(np.ceil(vmax))
        x = np.linspace(0.0, vmax, n_lut, dtype=np.float32)
        t1x = np.clip(x, 0.0, 1.0) ** p_eff
        tcx = np.clip(t1x + (a / _TWO_PI) * np.sin(_TWO_PI * t1x), 0.0, 1.0).astype(np.float32)
        gain_lut = (tcx / np.maximum(x, 1e-6)).astype(np.float32)
        sub *= _lut_map(l_samp, gain_lut, vmax)[..., np.newaxis]
        mean_ch = None
        plan.modified = True

    # [4] Auto-levels — identical parameter math to the reference.
    if config.auto_levels:
        low = float(_smooth("levels_low", float(np.percentile(sub, config.levels_clip_percent))))
        high = float(_smooth("levels_high", float(np.percentile(sub, 100.0 - config.levels_clip_percent))))
        span = high - low
        if span > 1e-6:
            out_lo = config.levels_headroom
            out_hi = 1.0 - out_lo
            scale = min((out_hi - out_lo) / span, config.levels_max_gain)
            s = config.levels_strength
            plan.levels = ((1.0 - s) + s * scale, s * (out_lo - scale * low))
            plan.modified = True

    return plan


def apply_correction_plan(
    ops: StageOps,
    device_frame,
    plan: PreCorrectionPlan,
    *,
    d_flat=None,
    d_banding=None,
    d_ones=None,
):
    """Apply a `PreCorrectionPlan`'s full-frame corrections on an ops backend.

    `device_frame` is `plan.frame` on the backend's device (ndarray for CPU
    `StageOps`, UMat inside the resident zone). The optional `d_*` arguments are
    device-resident cached copies (executor slots) of the plan's flat field,
    banding matrix and the unit plane for `ops.sin`; when omitted they are built
    from the plan per call. Output parity with `pre_correct_image` is ≤1/255 per
    element (enforced by tests); the reference's diagnostic overcorrection scan
    is intentionally not replicated.
    """
    d = device_frame

    if plan.flat_field is not None:
        if d_flat is None:
            d_flat = ops.to_device(np.maximum(plan.flat_field, 1e-6).astype(np.float32))
        d = ops.clip01(ops.divide(d, d_flat))
    if plan.banding_matrix is not None:
        if d_banding is None:
            d_banding = ops.to_device(plan.banding_matrix)
        d = ops.clip01(ops.subtract(d, d_banding))  # noise-stage final clip

    if plan.wb_gains is not None:
        g = plan.wb_gains
        d = ops.multiply(d, (g[0], g[1], g[2], 0.0))

    if plan.exposure is not None:
        factor, knee = plan.exposure
        xf = ops.multiply(d, (factor, factor, factor, 0.0))
        inv = -1.0 / (1.0 - knee)
        e = ops.exp(ops.multiply(ops.subtract(xf, (knee, knee, knee, 0.0)), (inv, inv, inv, 0.0)))
        shoulder = ops.add_weighted(e, -(1.0 - knee), e, 0.0, 1.0)  # 1 − (1−knee)·e
        over = ops.compare(xf, (knee, knee, knee, 0.0), cv2.CMP_GT)
        d = ops.copy_to(shoulder, over, xf)  # identity below knee, shoulder above

    if plan.tone is not None:
        p_eff, a = plan.tone
        lum = ops.cvt_color(d, cv2.COLOR_RGB2GRAY)  # BT.601 — same weights as _LUMA
        # Reference-grid luma quantization (review 2026-06-10 #1): the reference
        # computes the gain through a LUT sampled on [0, vmax] (1024·⌈vmax⌉ entries);
        # gain_lut[0] == 0, so pixels with L below ~half a bucket are crushed to
        # black. The TRUE gain T(L)/L instead diverges as L^(p_eff−1) for L→0
        # (p_eff<1), lifting near-black chroma noise by up to ~60× — measured 0.23..0.61
        # per-element divergence on dark frames. Evaluating the analytic curve at the
        # QUANTIZED luma reproduces the LUT entry at every grid point — including the
        # bucket-0 crush — so dark-scene rendering is identical across backends.
        # (rint vs the reference's trunc(x+0.5) differs only at exact grid ties:
        # ≤1 bucket on ~2e-5 of random pixels.)
        vmax = max(1.0, ops.min_max(lum)[1])
        n_lut = _LUT_SIZE * int(np.ceil(vmax))
        scale = float(n_lut - 1) / vmax
        idx = ops.convert_to(lum, cv2.CV_32S, alpha=scale)
        lq = ops.convert_to(idx, cv2.CV_32F, alpha=1.0 / scale)
        t1 = ops.pow(ops.clip01(lq), p_eff)
        if a != 0.0:
            if d_ones is None:
                h, w = plan.frame.shape[:2]
                d_ones = ops.to_device(_ones_like_2d(h, w))
            sinp = ops.sin(ops.multiply(t1, (_TWO_PI,) * 4), d_ones)
            t1 = ops.add_weighted(t1, 1.0, sinp, a / _TWO_PI, 0.0)
        gain = ops.divide(ops.clip01(t1), ops.elem_max(lq, (1e-6,) * 4))
        d = ops.multiply(d, ops.merge([gain, gain, gain]))

    if plan.levels is not None:
        a_lev, b_lev = plan.levels
        d = ops.add_weighted(d, a_lev, d, 0.0, b_lev)

    if plan.modified:
        d = ops.clip01(d)
    return d
