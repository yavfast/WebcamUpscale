"""[SP_TAC_01_04] [SP_TAC_02_02] Adaptive-threshold EMA gate tests.

Covers the per-pixel adaptive threshold for the EMA streaming strategy:
config validation, the disabled bit-exact path, HARD step response, shadow
no-false-trigger, SOFT black-pixel ÷0 guard, and union with the block-motion
gate. Maps to [SP_TAC_04_01] / [SP_TAC_04_03].
"""
from __future__ import annotations

import numpy as np
import pytest

from webcam_upscale.models import (
    AdaptiveEmaThresholdConfig,
    BlockMotionConfig,
    EmaThresholdMode,
    StreamAccumulationStrategy,
    StreamConfig,
)
from webcam_upscale.streaming import RollingAccumulator
from webcam_upscale.utils import to_float32


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _gray_frame(h: int, w: int, fill: int = 100) -> np.ndarray:
    return np.full((h, w, 3), fill, dtype=np.uint8)


def _ema_config(adaptive: AdaptiveEmaThresholdConfig | None = None, **overrides) -> StreamConfig:
    kwargs: dict = dict(
        enabled=True,
        accumulation_strategy=StreamAccumulationStrategy.EMA,
        ema_alpha=0.3,
        accumulation_window=4,
    )
    if adaptive is not None:
        kwargs["ema_adaptive_threshold"] = adaptive
    kwargs.update(overrides)
    return StreamConfig(**kwargs)


def _reference_ema_output(frames_uint8: list[np.ndarray], alpha: float) -> np.ndarray:
    """Canonical chroma-aware EMA, reusing the accumulator's exact YCrCb
    conversion so only the blend (the part the adaptive path wraps) is
    reimplemented. The disabled adaptive path must match this bit-for-bit."""
    chroma = RollingAccumulator.CHROMA_FACTOR
    ry = rcr = rcb = None
    out = None
    for fu in frames_uint8:
        f = to_float32(fu)
        y, cr, cb = RollingAccumulator._rgb_to_ycrcb(f)
        if ry is None:
            ry, rcr, rcb = y.copy(), cr.copy(), cb.copy()
        else:
            assert rcr is not None and rcb is not None
            ca = alpha * chroma
            ry = alpha * y + (1.0 - alpha) * ry
            rcr = ca * cr + (1.0 - ca) * rcr
            rcb = ca * cb + (1.0 - ca) * rcb
        out = RollingAccumulator._ycrcb_to_rgb(ry, rcr, rcb)
    assert out is not None
    return out


# ---------------------------------------------------------------------------
# AdaptiveEmaThresholdConfig validation  [SP_TAC_03_02]
# ---------------------------------------------------------------------------

def test_adaptive_config_defaults_are_off() -> None:
    cfg = AdaptiveEmaThresholdConfig()
    assert cfg.enabled is False
    assert cfg.mode == EmaThresholdMode.HARD
    assert cfg.sensitivity_k == 1.0
    assert cfg.noise_floor == pytest.approx(1.0e-4)
    assert cfg.shot_slope == pytest.approx(2.0e-3)


def test_stream_config_embeds_adaptive_threshold_default_off() -> None:
    sc = StreamConfig()
    assert isinstance(sc.ema_adaptive_threshold, AdaptiveEmaThresholdConfig)
    assert sc.ema_adaptive_threshold.enabled is False


def test_adaptive_config_rejects_non_positive_sensitivity() -> None:
    with pytest.raises(ValueError):
        AdaptiveEmaThresholdConfig(sensitivity_k=0.0)
    with pytest.raises(ValueError):
        AdaptiveEmaThresholdConfig(sensitivity_k=-1.0)


def test_adaptive_config_rejects_negative_noise_params() -> None:
    with pytest.raises(ValueError):
        AdaptiveEmaThresholdConfig(noise_floor=-1e-5)
    with pytest.raises(ValueError):
        AdaptiveEmaThresholdConfig(shot_slope=-1e-5)


def test_adaptive_config_rejects_degenerate_when_enabled() -> None:
    """[SP_TAC_04_03] enabled + noise_floor=0 + shot_slope=0 → thr ≡ 0 → reject."""
    with pytest.raises(ValueError, match="ADAPTIVE_THRESHOLD_DEGENERATE"):
        AdaptiveEmaThresholdConfig(enabled=True, noise_floor=0.0, shot_slope=0.0)


def test_adaptive_config_degenerate_allowed_when_disabled() -> None:
    """Degenerate noise model is harmless while disabled (gate never runs)."""
    cfg = AdaptiveEmaThresholdConfig(enabled=False, noise_floor=0.0, shot_slope=0.0)
    assert cfg.enabled is False


# ---------------------------------------------------------------------------
# Disabled path — bit-exact regression  [SP_TAC_04_01]
# ---------------------------------------------------------------------------

def test_disabled_adaptive_is_bit_exact_canonical_ema() -> None:
    """Default (adaptive disabled) EMA output must equal the canonical EMA —
    proves the gate refactor did not perturb the existing blend."""
    rng = np.random.default_rng(0)
    base = _gray_frame(48, 48, fill=128)
    frames = [
        np.clip(base.astype(np.int16) + rng.integers(-3, 4, base.shape), 0, 255).astype(np.uint8)
        for _ in range(8)
    ]
    acc = RollingAccumulator(_ema_config())  # adaptive default-off
    out = None
    for fr in frames:
        out = acc.update(fr)
    ref = _reference_ema_output(frames, alpha=0.3)
    assert out is not None
    assert np.allclose(out, ref, atol=1e-6)


def test_static_noise_smoothed_like_plain_ema_when_enabled() -> None:
    """[SP_TAC_04_01] Static mid-brightness noisy scene: the gate must NOT fire
    on sensor noise, so an enabled HARD gate tracks the plain EMA output."""
    rng = np.random.default_rng(1)
    base = _gray_frame(48, 48, fill=128)
    frames = [
        np.clip(base.astype(np.int16) + rng.integers(-1, 2, base.shape), 0, 255).astype(np.uint8)
        for _ in range(10)
    ]
    adaptive = AdaptiveEmaThresholdConfig(enabled=True, mode=EmaThresholdMode.HARD)
    acc_on = RollingAccumulator(_ema_config(adaptive))
    acc_off = RollingAccumulator(_ema_config())
    out_on = out_off = None
    for fr in frames:
        out_on = acc_on.update(fr)
        out_off = acc_off.update(fr)
    # noise luma delta (~1/255) << thr(y≈0.5)=√(1e-4+2e-3·0.5)≈0.033 → g≡0.
    assert out_on is not None and out_off is not None
    assert np.allclose(out_on, out_off, atol=1e-5)


# ---------------------------------------------------------------------------
# HARD step response  [SP_TAC_04_01]
# ---------------------------------------------------------------------------

def test_hard_step_change_takes_raw_immediately() -> None:
    """A sharp brightness jump exceeds thr → HARD gain g=1 → output = raw,
    while plain EMA lags well behind."""
    adaptive = AdaptiveEmaThresholdConfig(enabled=True, mode=EmaThresholdMode.HARD)
    acc_on = RollingAccumulator(_ema_config(adaptive))
    acc_off = RollingAccumulator(_ema_config())

    dark = _gray_frame(32, 32, fill=40)
    for _ in range(5):                 # settle EMA state at ~40
        acc_on.update(dark)
        acc_off.update(dark)

    bright = _gray_frame(32, 32, fill=200)
    out_on = acc_on.update(bright)
    out_off = acc_off.update(bright)

    # HARD: pixel jumps straight to raw (~200/255 ≈ 0.784).
    assert float(out_on[16, 16, 0]) > 0.75
    assert np.allclose(out_on, to_float32(bright), atol=0.01)
    # Plain EMA still lags far behind the step.
    assert float(out_off[16, 16, 0]) < 0.55


def test_soft_step_ramps_between_plain_ema_and_raw() -> None:
    """SOFT ramps the effective α up past threshold → it moves further toward
    the new value than plain EMA, but (for a mid-size step that keeps g strictly
    in (0,1)) it does NOT jump straight to raw like HARD would."""
    adaptive = AdaptiveEmaThresholdConfig(enabled=True, mode=EmaThresholdMode.SOFT)
    acc_soft = RollingAccumulator(_ema_config(adaptive))
    acc_off = RollingAccumulator(_ema_config())

    base = _gray_frame(32, 32, fill=100)
    for _ in range(5):                 # settle state at y≈0.392
        acc_soft.update(base)
        acc_off.update(base)

    # +12 uint8 step: Δ_luma≈0.047, thr(0.392)≈0.030 → r≈1.58 → g≈0.58 ∈ (0,1).
    stepped = _gray_frame(32, 32, fill=112)
    out_soft = acc_soft.update(stepped)
    out_off = acc_off.update(stepped)
    raw = float(to_float32(stepped)[16, 16, 0])

    soft_v = float(out_soft[16, 16, 0])
    # Faster than plain EMA, but a partial ramp — strictly below raw (not HARD).
    assert float(out_off[16, 16, 0]) < soft_v < raw - 0.005


def test_grayscale_path_is_also_gated() -> None:
    """[PL_TAC 3.2] The grayscale (non-3-channel) EMA branch is gated too: a
    HARD step on a 2-D frame jumps to raw instead of EMA-lagging."""
    adaptive = AdaptiveEmaThresholdConfig(enabled=True, mode=EmaThresholdMode.HARD)
    acc_on = RollingAccumulator(_ema_config(adaptive))
    acc_off = RollingAccumulator(_ema_config())

    dark = np.full((16, 16), 40, dtype=np.uint8)
    for _ in range(5):                 # settle 2-D state at ~0.157
        acc_on.update(dark)
        acc_off.update(dark)

    bright = np.full((16, 16), 200, dtype=np.uint8)
    out_on = acc_on.update(bright)
    out_off = acc_off.update(bright)
    assert out_on.ndim == 2 and out_off.ndim == 2
    assert float(out_on[8, 8]) > 0.75          # HARD → raw immediately
    assert float(out_off[8, 8]) < 0.55         # plain EMA lags


# ---------------------------------------------------------------------------
# Shadow no-false-trigger  [SP_TAC_04_01]
# ---------------------------------------------------------------------------

def test_shadow_noise_does_not_trigger_gate() -> None:
    """[SP_TAC_04_01] In shadows thr → k·√a (>0); sub-floor noise must not fire
    the gate, so HARD output matches the plain-EMA smoothing of the same noise."""
    rng = np.random.default_rng(2)
    base = _gray_frame(48, 48, fill=12)          # deep shadow
    frames = [
        np.clip(base.astype(np.int16) + rng.integers(-1, 2, base.shape), 0, 255).astype(np.uint8)
        for _ in range(10)
    ]
    # k=2 → thr(y≈0.05) ≈ 2·√(1e-4+2e-3·0.05) ≈ 0.022; noise delta ~1/255 ≈ 0.004.
    adaptive = AdaptiveEmaThresholdConfig(
        enabled=True, mode=EmaThresholdMode.HARD, sensitivity_k=2.0
    )
    acc_on = RollingAccumulator(_ema_config(adaptive))
    acc_off = RollingAccumulator(_ema_config())
    out_on = out_off = None
    for fr in frames:
        out_on = acc_on.update(fr)
        out_off = acc_off.update(fr)
    assert out_on is not None and out_off is not None
    assert np.allclose(out_on, out_off, atol=1e-5)


# ---------------------------------------------------------------------------
# SOFT black-pixel ÷0 guard  [SP_TAC_04_03]
# ---------------------------------------------------------------------------

def test_soft_black_pixel_no_division_by_zero() -> None:
    """[SP_TAC_04_03] mode=SOFT, noise_floor=0, y_prev=0 → thr floored at ε; no
    ÷0 / NaN, and a real change still drives the pixel toward raw (g→1)."""
    adaptive = AdaptiveEmaThresholdConfig(
        enabled=True, mode=EmaThresholdMode.SOFT, noise_floor=0.0, shot_slope=2e-3
    )
    acc = RollingAccumulator(_ema_config(adaptive))

    black = _gray_frame(32, 32, fill=0)
    for _ in range(3):                 # settle state at exactly 0
        out = acc.update(black)
        assert np.all(np.isfinite(out))

    brighter = _gray_frame(32, 32, fill=100)
    out = acc.update(brighter)
    assert np.all(np.isfinite(out))
    # thr→ε so Δ/ε is huge → g clamps to 1 → pixel takes (almost) the raw value.
    assert float(out[16, 16, 0]) > 0.30


# ---------------------------------------------------------------------------
# Union with block-motion gate  [SP_TAC_04_03]
# ---------------------------------------------------------------------------

def test_adaptive_fires_independently_of_block_gate() -> None:
    """[SP_TAC_04_03] Both gates on. A uniform step too small to trip the block
    gate but above the adaptive threshold must still take raw — proving the
    pixel resets on (block mask OR Δ>thr), not block alone."""
    # Block needs a 0.3·255 ≈ 76 uint8 block-diff to fire; our step is 30.
    block = BlockMotionConfig(
        enabled=True, block_size=8, downscale=2, diff_threshold=0.3, blur_sigma=0.0,
    )
    adaptive = AdaptiveEmaThresholdConfig(enabled=True, mode=EmaThresholdMode.HARD)
    acc_both = RollingAccumulator(_ema_config(adaptive, block_motion=block))
    acc_block_only = RollingAccumulator(_ema_config(block_motion=block))

    base = _gray_frame(64, 64, fill=100)
    for _ in range(5):                 # settle EMA + detector reference at 100
        acc_both.update(base)
        acc_block_only.update(base)

    stepped = _gray_frame(64, 64, fill=130)   # +30 uint8, below block threshold
    out_both = acc_both.update(stepped)
    out_block_only = acc_block_only.update(stepped)

    raw = float(to_float32(stepped)[32, 32, 0])      # ≈ 0.51
    # Adaptive fired where the block gate did not → near-raw.
    assert float(out_both[32, 32, 0]) > raw - 0.05
    # Block-only (adaptive off) lags: the block gate saw no motion → plain EMA.
    assert float(out_block_only[32, 32, 0]) < raw - 0.05


def test_block_gate_still_forces_raw_with_adaptive_enabled() -> None:
    """Union the other way: a strong local change trips the block gate; output
    is raw there regardless of the adaptive path running alongside."""
    block = BlockMotionConfig(
        enabled=True, block_size=8, downscale=2, diff_threshold=0.02, blur_sigma=0.0,
    )
    adaptive = AdaptiveEmaThresholdConfig(enabled=True, mode=EmaThresholdMode.HARD)
    acc = RollingAccumulator(_ema_config(adaptive, block_motion=block))

    base = _gray_frame(64, 64, fill=80)
    acc.update(base)
    acc.update(base)
    moving = base.copy()
    moving[8:24, 8:24, :] = 220
    out = acc.update(moving)
    assert float(out[14, 14, 0]) > 0.78          # motion block reads raw
    assert float(out[60, 60, 0]) < 0.55          # static region stays EMA


# ---------------------------------------------------------------------------
# Hot-update
# ---------------------------------------------------------------------------

def test_hot_update_adaptive_config_field_present() -> None:
    """The accumulator exposes _ema_adaptive so the processing loop can hot-swap
    it mid-stream (see streaming.py processing loop)."""
    acc = RollingAccumulator(_ema_config())
    assert acc._ema_adaptive.enabled is False
    acc._ema_adaptive = AdaptiveEmaThresholdConfig(enabled=True)
    assert acc._ema_adaptive.enabled is True
