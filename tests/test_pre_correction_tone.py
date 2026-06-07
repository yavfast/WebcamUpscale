"""[SP_PCR_04] Bounded/damped pre-correction & adaptive tone curve (v1.1).

Verifies the mathematically-grounded operators introduced to stop the
"strongly over-exposes / strongly darkens" behaviour:

  - adaptive tone curve direction (dark→brighter, bright→darker) — fixes the old
    inverted hard-step gamma,
  - fixed points T(0)=0, T(1)=1 (no forced extremes),
  - monotonicity,
  - WB log-damped + clamped + luma-preserving,
  - exposure inverse-exp soft shoulder (no hard highlight clip),
  - soft auto-levels (headroom + gain cap),
  - strength=0 ⇒ identity.
"""

from __future__ import annotations

import numpy as np

from webcam_upscale.models import PreCorrectionConfig
from webcam_upscale.pre_correction import _LUMA, pre_correct_image


def _flat(mean: float, h: int = 48, w: int = 48) -> np.ndarray:
    return np.full((h, w, 3), mean, np.float32)


def _luma(img: np.ndarray) -> float:
    return float((img.reshape(-1, 3).mean(axis=0) @ _LUMA))


# --- Adaptive tone curve: direction (the inverted-gamma root cause) -----------

def test_tone_curve_brightens_dark_image():
    cfg = PreCorrectionConfig(enabled=True, gamma_correction=True, white_balance=False,
                              auto_levels=False, tone_target=0.45)
    out = pre_correct_image(_flat(0.15), cfg)
    assert out.image.mean() > 0.15            # brighter, toward target
    assert out.applied_gamma is not None and out.applied_gamma < 1.0


def test_tone_curve_darkens_bright_image():
    cfg = PreCorrectionConfig(enabled=True, gamma_correction=True, white_balance=False,
                              auto_levels=False, tone_target=0.45)
    out = pre_correct_image(_flat(0.85), cfg)
    assert out.image.mean() < 0.85            # darker, toward target
    assert out.applied_gamma is not None and out.applied_gamma > 1.0


def test_tone_curve_moves_mean_toward_target():
    cfg = PreCorrectionConfig(enabled=True, gamma_correction=True, white_balance=False,
                              auto_levels=False, tone_target=0.45, tone_strength=1.0,
                              tone_compression=0.0)
    for start in (0.15, 0.8):
        out = pre_correct_image(_flat(start), cfg).image
        assert abs(out.mean() - 0.45) < abs(start - 0.45)   # closer to target than before


# --- Fixed points & monotonicity (no forced extremes) ------------------------

def test_tone_curve_fixed_points():
    cfg = PreCorrectionConfig(enabled=True, gamma_correction=True, white_balance=False,
                              auto_levels=False)
    black = pre_correct_image(_flat(0.0), cfg).image
    white = pre_correct_image(_flat(1.0), cfg).image
    assert black.max() == 0.0
    assert np.allclose(white, 1.0, atol=1e-6)


def test_tone_curve_monotonic_and_no_forced_extremes():
    grad = np.tile(np.linspace(0.0, 1.0, 64, dtype=np.float32), (16, 1))[..., None].repeat(3, axis=2)
    cfg = PreCorrectionConfig(enabled=True, gamma_correction=True, white_balance=False,
                              auto_levels=False, tone_strength=0.7, tone_compression=0.5)
    out = pre_correct_image(grad, cfg).image
    lum = out @ _LUMA
    row = lum[0]
    assert np.all(np.diff(row) >= -1e-6)              # monotonic non-decreasing
    # interior pixels stay strictly interior — the curve does not slam to 0/1
    interior = grad[0, 1:-1, 0]
    out_interior = lum[0, 1:-1]
    assert out_interior.min() > 0.0 and out_interior.max() < 1.0
    assert interior.size > 0


def test_tone_strength_zero_is_identity():
    cfg = PreCorrectionConfig(enabled=True, gamma_correction=True, white_balance=False,
                              auto_levels=False, tone_strength=0.0, tone_compression=0.0,
                              gamma_target=1.0)
    img = _flat(0.2)
    out = pre_correct_image(img, cfg).image
    assert np.allclose(out, 0.2, atol=1e-4)


# --- White balance: bounded + luma-preserving --------------------------------

def test_wb_gains_bounded_on_extreme_tint():
    tint = _flat(0.4)
    tint[..., 2] *= 0.05                       # almost no blue → raw gray-world would explode
    cfg = PreCorrectionConfig(enabled=True, white_balance=True, gamma_correction=False,
                              auto_levels=False, wb_gain_limit=2.0)
    g = pre_correct_image(tint, cfg).white_balance_gains
    assert g is not None
    assert all(0.5 - 1e-6 <= x <= 2.0 + 1e-6 for x in g)


def test_wb_preserves_luma_when_clamp_not_biting():
    tint = _flat(0.4)
    tint[..., 0] *= 1.1
    tint[..., 2] *= 0.9                        # mild cast → clamp won't bite
    cfg = PreCorrectionConfig(enabled=True, white_balance=True, gamma_correction=False,
                              auto_levels=False, wb_gain_limit=2.0)
    out = pre_correct_image(tint, cfg).image
    assert abs(_luma(out) - _luma(tint)) < 1e-3


def test_wb_strength_zero_is_identity():
    tint = _flat(0.4)
    tint[..., 2] *= 0.6
    cfg = PreCorrectionConfig(enabled=True, white_balance=True, gamma_correction=False,
                              auto_levels=False, wb_strength=0.0)
    g = pre_correct_image(tint, cfg).white_balance_gains
    assert g is not None and np.allclose(g, 1.0, atol=1e-4)


# --- Exposure soft shoulder ---------------------------------------------------

def test_exposure_soft_shoulder_no_hard_clip():
    """ev=+1 on a moderately bright frame: highlights roll off below 1, not slammed flat."""
    img = np.tile(np.linspace(0.5, 0.95, 64, dtype=np.float32), (16, 1))[..., None].repeat(3, axis=2)
    cfg = PreCorrectionConfig(enabled=True, exposure_compensation=1.0, gamma_correction=False,
                              white_balance=False, auto_levels=False, highlight_knee=0.8)
    out = pre_correct_image(img, cfg).image
    assert out.max() <= 1.0
    lum = (out @ _LUMA)[0]
    # shoulder is monotonic → distinct bright inputs stay distinguishable (detail preserved)
    assert np.all(np.diff(lum) >= -1e-6)
    assert float(np.mean(lum >= 1.0 - 1e-6)) < 0.5   # not a flat blown-out block


# --- Soft auto-levels ---------------------------------------------------------

def test_auto_levels_respects_headroom_and_gain_cap():
    low_contrast = np.tile(np.linspace(0.45, 0.55, 64, dtype=np.float32), (16, 1))[..., None].repeat(3, axis=2)
    cfg = PreCorrectionConfig(enabled=True, auto_levels=True, gamma_correction=False,
                              white_balance=False, levels_headroom=0.03, levels_strength=1.0,
                              levels_max_gain=3.0)
    out = pre_correct_image(low_contrast, cfg).image
    assert out.min() >= 0.03 - 1e-3            # headroom honoured (never pure black)
    # gain capped at 3 → 0.1 span maps to ≤0.3, far from the full [0,1] a raw stretch forces
    assert out.max() < 0.9


def test_output_contract_all_stages():
    img = np.tile(np.linspace(0.1, 0.9, 64, dtype=np.float32), (16, 1))[..., None].repeat(3, axis=2)
    cfg = PreCorrectionConfig(enabled=True, white_balance=True, gamma_correction=True,
                              auto_levels=True, exposure_compensation=0.5)
    out = pre_correct_image(img, cfg).image
    assert out.dtype == np.float32
    assert out.min() >= 0.0 and out.max() <= 1.0
    assert out.shape == img.shape


# --- LUT perf optimization: output within display tolerance of the exact math ----------

def test_tone_curve_lut_matches_direct_math():
    """[PL_PCR perf] The integer-LUT tone curve must reproduce the exact per-pixel
    power+sin math within the 8-bit display step (1/255 ≈ 0.0039)."""
    rng = np.random.default_rng(3)
    img = np.clip(0.25 + 0.4 * rng.random((96, 96, 3), dtype=np.float32), 0, 1).astype(np.float32)
    cfg = PreCorrectionConfig(enabled=True, gamma_correction=True, white_balance=False,
                              auto_levels=False, tone_target=0.45, tone_strength=0.7,
                              tone_compression=0.5)
    res = pre_correct_image(img, cfg)
    # recompute the curve directly (no LUT) using the reported applied_gamma
    w = _LUMA
    lum = img @ w
    p_eff = res.applied_gamma
    assert p_eff is not None
    sample = img[::cfg.param_sample_step, ::cfg.param_sample_step] @ w
    p_dark = float(np.mean(sample < 0.15))
    p_bright = float(np.mean(sample > 0.85))
    a = cfg.tone_compression * min(1.0, max(0.0, p_dark + p_bright))
    two_pi = float(2.0 * np.pi)
    t1 = np.power(np.clip(lum, 0, 1), p_eff)
    tcurve = np.clip(t1 + (a / two_pi) * np.sin(two_pi * t1), 0, 1)
    gain = tcurve / np.maximum(lum, 1e-6)
    direct = np.clip(img * gain[..., None], 0, 1)
    assert float(np.abs(res.image - direct).max()) < 1.0 / 255.0


def test_exposure_lut_matches_direct_math():
    """[PL_PCR perf] LUT exposure shoulder within the 8-bit step of the direct map."""
    rng = np.random.default_rng(4)
    img = np.clip(0.3 + 0.5 * rng.random((96, 96, 3), dtype=np.float32), 0, 1).astype(np.float32)
    cfg = PreCorrectionConfig(enabled=True, exposure_compensation=1.0, gamma_correction=False,
                              white_balance=False, auto_levels=False, highlight_knee=0.8)
    res = pre_correct_image(img, cfg)
    factor = 2.0 ** cfg.exposure_compensation
    knee = cfg.highlight_knee
    xf = img * factor
    over = xf - knee
    direct = np.clip(np.where(xf <= knee, xf,
                              knee + (1 - knee) * (1 - np.exp(-over / (1 - knee)))), 0, 1)
    assert float(np.abs(res.image - direct).max()) < 1.0 / 255.0


def test_lut_handles_nan_without_crashing():
    """[PL_PCR perf] A stray NaN pixel must not blow up the integer-index LUT
    (nan.astype(int) would be an out-of-bounds index). Output must be finite + in range."""
    img = np.full((32, 32, 3), 0.5, np.float32)
    img[0, 0, 0] = np.nan
    cfg = PreCorrectionConfig(enabled=True, white_balance=True, gamma_correction=True,
                              auto_levels=True, exposure_compensation=0.5)
    out = pre_correct_image(img, cfg).image  # must not raise
    assert np.all(np.isfinite(out))
    assert out.min() >= 0.0 and out.max() <= 1.0


def test_exposure_lut_matches_direct_on_wb_boosted_over_one():
    """[PL_PCR perf] WB (stage 1) can push a channel >1 before exposure; the exposure LUT
    domain must cover it so a negative-EV shoulder stays faithful to the reference."""
    tint = np.full((48, 48, 3), 0.9, np.float32)
    tint[..., 2] = 0.45  # low blue → WB boosts blue gain → blue channel >1 before exposure
    cfg = PreCorrectionConfig(enabled=True, white_balance=True, gamma_correction=False,
                              auto_levels=False, exposure_compensation=-1.0,
                              wb_gain_limit=2.0, highlight_knee=0.8)
    res = pre_correct_image(tint, cfg)
    # reference WB then exposure shoulder, exactly
    w = _LUMA
    mean = tint.reshape(-1, 3).mean(0)
    g = (mean.mean() / np.maximum(mean, 1e-6)) ** cfg.wb_strength
    g = g * (float(np.dot(mean, w)) / float(np.dot(mean * g, w)))
    g = np.clip(g, 1.0 / cfg.wb_gain_limit, cfg.wb_gain_limit)
    r = tint * g
    factor = 2.0 ** cfg.exposure_compensation
    knee = cfg.highlight_knee
    xf = r * factor
    over = xf - knee
    ref = np.clip(np.where(xf <= knee, xf,
                           knee + (1 - knee) * (1 - np.exp(-over / (1 - knee)))), 0, 1)
    assert float(np.abs(res.image - ref).max()) < 1.0 / 255.0
