"""Correctness of the pre_correct_image perf optimizations ([C_PCR]):

  - correction PARAMETERS estimated on a strided subsample (param_sample_step),
  - WB per-channel mean computed once and reused for gamma's brightness.

These change parameter *estimates* slightly (subsampling) but must stay close to the
full-resolution result and preserve the output contract (float32 in [0,1]).
"""

from __future__ import annotations

import cv2
import numpy as np

from webcam_upscale.models import NoiseDetectionConfig, PreCorrectionConfig
from webcam_upscale.pre_correction import _LUMA, pre_correct_image
from webcam_upscale.utils import to_float32


def _smooth_frame(h=480, w=640, seed=5):
    rng = np.random.default_rng(seed)
    base = 0.3 + 0.4 * (np.mgrid[0:h, 0:w][1] / w)
    img = np.repeat(base[:, :, None], 3, axis=2).astype(np.float32)
    img[..., 0] *= 1.15  # a colour cast for WB to correct
    img[..., 2] *= 0.85
    img += rng.normal(0, 0.01, img.shape).astype(np.float32)
    return np.clip(img, 0, 1)


def test_alloff_passthrough_bit_identical():
    cfg = PreCorrectionConfig(white_balance=False, gamma_correction=False, auto_levels=False,
                              noise_detection=NoiseDetectionConfig(enabled=False))
    img = _smooth_frame()
    out = pre_correct_image(img, cfg).image
    assert np.array_equal(out, to_float32(img))


def test_subsample_close_to_fullres():
    """Heavy stride (32) must stay close to no-subsampling (step=1) on a smooth frame."""
    img = _smooth_frame()
    full = pre_correct_image(img, PreCorrectionConfig(
        white_balance=True, gamma_correction=True, auto_levels=True, param_sample_step=1)).image
    sub = pre_correct_image(img, PreCorrectionConfig(
        white_balance=True, gamma_correction=True, auto_levels=True, param_sample_step=32)).image
    assert full.shape == sub.shape == img.shape
    assert float(np.abs(full - sub).max()) < 0.03


def test_output_contract():
    img = _smooth_frame()
    out = pre_correct_image(img, PreCorrectionConfig(white_balance=True, gamma_correction=True)).image
    assert out.dtype == np.float32
    assert out.min() >= 0.0 and out.max() <= 1.0


def test_wb_step_one_matches_fullres_gains():
    """At step=1 the WB per-channel mean is the full-frame mean → gains reproduce the
    damped + luma-preserving + clamped formula (SP_PCR v1.1)."""
    img = _smooth_frame()
    cfg = PreCorrectionConfig(white_balance=True, gamma_correction=False, param_sample_step=1,
                              wb_strength=0.7, wb_gain_limit=2.0)
    res = pre_correct_image(img, cfg)
    mean_ch = to_float32(img).mean(axis=(0, 1))
    gray = float(mean_ch.mean())
    g = np.power(gray / np.maximum(mean_ch, 1e-6), cfg.wb_strength)       # log damping
    luma_after = float(np.dot(mean_ch * g, _LUMA))
    g = g * (float(np.dot(mean_ch, _LUMA)) / luma_after)                 # luma-preserve
    g = np.clip(g, 1.0 / cfg.wb_gain_limit, cfg.wb_gain_limit)           # hard bound last
    assert np.allclose(res.white_balance_gains, tuple(float(x) for x in g), atol=1e-5)
    # invariant: gains bounded, and (clamp not biting here) luma preserved
    assert all(0.5 - 1e-6 <= x <= 2.0 + 1e-6 for x in res.white_balance_gains)


def test_gamma_brightness_reuse_matches_cvtcolor():
    """Analytic luma (dot of channel means) must match cvtColor brightness within tolerance,
    so the gamma branch selection is unchanged."""
    for seed in range(4):
        img = _smooth_frame(seed=seed)
        f = to_float32(img)
        analytic = float(np.dot(np.clip(f.mean(axis=(0, 1)), 0, 1), _LUMA))
        reference = float(cv2.cvtColor(np.clip(f, 0, 1), cv2.COLOR_RGB2GRAY).mean())
        assert abs(analytic - reference) < 0.01
