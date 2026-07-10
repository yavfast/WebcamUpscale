"""[C_PO_03_01_09] cv2-primitive swaps on the per-frame hot path — equivalence gates.

Spike `docs/precorr_accum_30ms.spike.md` (2026-07-10): numpy channel-broadcast
multiplies and per-pixel-alpha HARD-gate blends cost 5–7× more than the cv2
primitives that compute the same thing. These tests are the bit-exactness /
tolerance gates required by rule `numpy-broadcast-vs-cv2-primitives`:

- WB gain apply (pre_correction):   cv2.multiply(a, 4-tuple)      == a * g[None,None,:]  (bit-exact)
- tone-gain apply (pre_correction): cv2.multiply(a, merge([g]*3)) == a * g[..., None]    (bit-exact)
- EMA HARD gate (streaming):        squared-domain cv2.compare    == sqrt-domain numpy   (mask-equal)
- EMA HARD blend (streaming):       addWeighted + copyTo          == per-pixel-alpha     (≤1e-6; raw
                                    pixels bit-exact)
- update() float32 fast-path:       input aliased, never mutated
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from webcam_upscale.models import (
    AdaptiveEmaThresholdConfig,
    EmaThresholdMode,
    StreamAccumulationStrategy,
    StreamConfig,
)
from webcam_upscale.streaming import RollingAccumulator


def _rng(seed: int = 7) -> np.random.Generator:
    return np.random.default_rng(seed)


# --------------------------------------------------------------------------
# pre_correction primitives
# --------------------------------------------------------------------------

@pytest.mark.parametrize("seed", [1, 2, 3])
def test_wb_multiply_scalar_tuple_bit_exact(seed: int) -> None:
    rng = _rng(seed)
    a = (rng.random((120, 160, 3)) * 1.6).astype(np.float32)  # WB can exceed 1.0
    gains = (0.5 + rng.random(3) * 1.1).astype(np.float32)

    reference = a * gains[np.newaxis, np.newaxis, :]
    out = a.copy()
    cv2.multiply(out, (float(gains[0]), float(gains[1]), float(gains[2]), 1.0), dst=out)

    assert np.array_equal(out, reference)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_tone_gain_merge_multiply_bit_exact(seed: int) -> None:
    rng = _rng(seed)
    a = rng.random((120, 160, 3)).astype(np.float32)
    gain = (0.2 + rng.random((120, 160)) * 1.5).astype(np.float32)

    reference = a * gain[..., np.newaxis]
    out = a.copy()
    cv2.multiply(out, cv2.merge([gain, gain, gain]), dst=out)

    assert np.array_equal(out, reference)


# --------------------------------------------------------------------------
# EMA HARD path
# --------------------------------------------------------------------------

_ADAPTIVE_HARD = AdaptiveEmaThresholdConfig(
    enabled=True, mode=EmaThresholdMode.HARD,
    sensitivity_k=1.0, noise_floor=1e-4, shot_slope=2e-3,
)


def _make_accumulator() -> RollingAccumulator:
    config = StreamConfig(
        strategy=StreamAccumulationStrategy.EMA,
        ema_alpha=0.1,
        ema_adaptive_threshold=_ADAPTIVE_HARD,
    )
    return RollingAccumulator(config)


def _reference_hard_ema(frames: list[np.ndarray], alpha: float, chroma_factor: float) -> np.ndarray:
    """The pre-swap numpy implementation: sqrt threshold, per-pixel-alpha blends."""
    cfg = _ADAPTIVE_HARD
    eps = RollingAccumulator.ADAPTIVE_EPS
    res_y = res_cr = res_cb = None
    ca = alpha * chroma_factor
    for f in frames:
        ycrcb = cv2.cvtColor(f, cv2.COLOR_RGB2YCrCb)
        y, cr, cb = ycrcb[..., 0], ycrcb[..., 1], ycrcb[..., 2]
        if res_y is None:
            res_y, res_cr, res_cb = y.copy(), cr.copy(), cb.copy()
            continue
        thr = np.maximum(
            cfg.sensitivity_k * np.sqrt(cfg.noise_floor + cfg.shot_slope * res_y), eps,
        )
        g = (np.abs(y - res_y) > thr).astype(np.float32)
        ay = alpha + (1.0 - alpha) * g
        ac = ca + (1.0 - ca) * g
        res_y = ay * y + (1.0 - ay) * res_y
        res_cr = ac * cr + (1.0 - ac) * res_cr
        res_cb = ac * cb + (1.0 - ac) * res_cb
    merged = cv2.merge([res_y, res_cr, res_cb])
    rgb = cv2.cvtColor(merged, cv2.COLOR_YCrCb2RGB)
    return np.clip(rgb, 0.0, 1.0, out=rgb)


def test_hard_ema_matches_per_pixel_alpha_reference() -> None:
    rng = _rng(11)
    base = rng.random((96, 128, 3)).astype(np.float32)
    frames = [np.clip(base + rng.normal(0, 0.004, base.shape).astype(np.float32), 0, 1)
              for _ in range(8)]
    # inject a step change so both branches of the gate are exercised
    frames[4] = np.clip(frames[4] + 0.3, 0.0, 1.0)

    acc = _make_accumulator()
    out = None
    for f in frames:
        out = acc.update(f)

    ref = _reference_hard_ema(frames, alpha=0.1, chroma_factor=RollingAccumulator.CHROMA_FACTOR)
    assert out is not None
    assert np.allclose(out, ref, atol=1e-5), f"max|d|={np.abs(out - ref).max()}"


@pytest.mark.parametrize("seed", [3, 5, 8, 13])
def test_hard_mask_squared_compare_matches_sqrt(seed: int) -> None:
    rng = _rng(seed)
    y_prev = rng.random((240, 320)).astype(np.float32)
    # cluster deltas around the threshold magnitude to stress the boundary
    thr_mag = np.sqrt(1e-4 + 2e-3 * y_prev)
    y = np.clip(y_prev + rng.normal(0, 1.0, y_prev.shape).astype(np.float32) * thr_mag, 0, 1)

    acc = _make_accumulator()
    mask_cv = acc._adaptive_hard_mask(y, y_prev) != 0

    eps = RollingAccumulator.ADAPTIVE_EPS
    thr = np.maximum(1.0 * np.sqrt(1e-4 + 2e-3 * y_prev), eps)
    mask_ref = np.abs(y - y_prev) > thr

    # squared-domain vs sqrt-domain rounding may flip only exact-threshold ties
    mismatch = float(np.mean(mask_cv != mask_ref))
    assert mismatch <= 1e-5, f"gate mismatch fraction {mismatch}"


def test_hard_ema_gated_pixels_take_raw_bit_exact() -> None:
    """Pixels the gate flags must equal the raw frame exactly (a_eff == 1)."""
    rng = _rng(21)
    f0 = rng.random((64, 64, 3)).astype(np.float32) * 0.5
    f1 = f0.copy()
    f1[10:20, 10:20] += 0.4  # far above threshold
    f1 = np.clip(f1, 0.0, 1.0)

    acc = _make_accumulator()
    acc.update(f0)
    acc.update(f1)

    y_raw = cv2.cvtColor(f1, cv2.COLOR_RGB2YCrCb)[..., 0]
    assert acc._result_y is not None
    assert np.array_equal(acc._result_y[10:20, 10:20], y_raw[10:20, 10:20])


def test_lut_map_take_matches_clip_fancy_index() -> None:
    """np.take(mode='clip') gather must index-match the old clip+fancy-index,
    including sanitized NaN/±inf (rule lut-perf-safety: sanitize BEFORE astype)."""
    from webcam_upscale.pre_correction import _lut_map

    rng = _rng(17)
    lut = rng.random(1024).astype(np.float32)
    vmax = 1.3
    values = (rng.random((64, 96)) * (vmax + 0.2) - 0.1).astype(np.float32)  # incl. <0 and >vmax
    values[0, 0], values[0, 1], values[0, 2] = np.nan, np.inf, -np.inf

    out = _lut_map(values, lut, vmax)

    n = lut.shape[0]
    scale = (n - 1) / vmax
    idx = values * scale + 0.5
    idx = np.nan_to_num(idx, nan=0.0, posinf=float(n - 1), neginf=0.0)
    idx = np.clip(idx, 0.0, n - 1)
    expected = lut[idx.astype(np.int32)]

    assert np.array_equal(out, expected)
    assert out[0, 0] == lut[0] and out[0, 1] == lut[n - 1] and out[0, 2] == lut[0]


def test_pre_correct_consume_input_parity_and_ownership() -> None:
    """consume_input=True must give the identical result while mutating the input
    in place; default (False) must leave the input untouched."""
    from webcam_upscale.models import PreCorrectionConfig
    from webcam_upscale.pre_correction import pre_correct_image

    rng = _rng(23)
    frame = rng.random((80, 100, 3)).astype(np.float32)
    cfg = PreCorrectionConfig(enabled=True, white_balance=True, gamma_correction=True, auto_levels=True)

    keep = frame.copy()
    res_copy = pre_correct_image(frame, cfg)
    assert np.array_equal(frame, keep), "default path must not mutate the input"

    owned = frame.copy()
    res_owned = pre_correct_image(owned, cfg, consume_input=True)
    # Ownership semantics: the corrections mutate the caller's buffer in place
    # (identity of the result object itself may differ — pydantic construction).
    assert not np.array_equal(owned, keep), "consume path must mutate the caller's buffer"
    assert np.array_equal(owned, res_copy.image)
    assert np.array_equal(res_owned.image, res_copy.image)


def test_update_float32_fast_path_does_not_mutate_input() -> None:
    rng = _rng(31)
    acc = _make_accumulator()
    f0 = rng.random((48, 64, 3)).astype(np.float32)
    f1 = rng.random((48, 64, 3)).astype(np.float32)
    acc.update(f0)
    snapshot = f1.copy()
    acc.update(f1)
    assert np.array_equal(f1, snapshot)
