"""[C_PO_03_01_10] Temporal parameter reuse: throttled adaptive detection with
selective replacement, banding-offset cache, and opt-in pre-correction parameter
smoothing ([C_PO_DEC_06])."""

import cv2
import numpy as np

from webcam_upscale.models import NoiseDetectionConfig, PreCorrectionConfig
from webcam_upscale.noise_detection import (
    AdaptiveDefectState,
    _median_at,
    detect_and_correct_noise,
)
from webcam_upscale.pre_correction import pre_correct_image


def _frame_with_hot(seed=0, shape=(48, 64, 3), hot=((10, 20),)):
    rng = np.random.default_rng(seed)
    img = (0.4 + 0.02 * rng.standard_normal(shape)).astype(np.float32)
    img = np.clip(img, 0.0, 1.0)
    for (y, x) in hot:
        img[y, x, :] = 1.0
    return img


def test_median_at_matches_medianblur_both_modes():
    rng = np.random.default_rng(1)
    ch = rng.random((40, 50), dtype=np.float32)
    ys = np.array([0, 5, 39, 17])
    xs = np.array([0, 49, 25, 3])
    for k in (3, 5):
        full_u8 = cv2.medianBlur((np.clip(ch, 0, 1) * 255.0).astype(np.uint8), k).astype(np.float32) / 255.0
        assert np.array_equal(_median_at(ch, ys, xs, k, quantize_u8=True), full_u8[ys, xs])
        full_f = cv2.medianBlur(np.clip(ch, 0, 1), k)
        assert np.array_equal(_median_at(ch, ys, xs, k, quantize_u8=False), full_f[ys, xs])


def test_known_defect_map_selective_replacement_matches_medianblur():
    img = _frame_with_hot()
    mask = np.zeros(img.shape, dtype=bool)
    mask[10, 20, :] = True
    cfg = NoiseDetectionConfig(enabled=True, adaptive_detection=False)
    out = detect_and_correct_noise(img, cfg, defect_mask=mask)[0].image
    for ch in range(3):
        expected = cv2.medianBlur(np.clip(img[:, :, ch], 0, 1), cfg.adaptive_window_size)[10, 20]
        assert out[10, 20, ch] == expected


def test_throttled_detection_bit_identical_on_static_frame():
    """Static scene: cached-coords selective replacement reproduces the full
    detection output exactly (same coords, same uint8-median replacement value)."""
    img = _frame_with_hot()
    cfg = NoiseDetectionConfig(enabled=True, adaptive_detection=True, adaptive_detection_interval=10)
    state = AdaptiveDefectState()
    full = detect_and_correct_noise(img, cfg)[0].image  # stateless reference
    for i in range(5):
        out = detect_and_correct_noise(img, cfg, state=state)[0].image
        assert np.array_equal(out, full), f"frame {i} diverged from full detection"
    assert state.frame_index == 5


def test_interval_semantics_skips_and_refreshes():
    """A defect appearing mid-interval is NOT caught until the next refresh frame."""
    cfg = NoiseDetectionConfig(enabled=True, adaptive_detection=True, adaptive_detection_interval=4)
    state = AdaptiveDefectState()
    base = _frame_with_hot(hot=((10, 20),))
    moved = _frame_with_hot(hot=((30, 40),))

    out0 = detect_and_correct_noise(base, cfg, state=state)[0].image  # frame 0: detect
    assert out0[10, 20, 0] < 0.9
    out1 = detect_and_correct_noise(moved, cfg, state=state)[0].image  # frame 1: cached
    assert out1[30, 40, 0] == 1.0  # new defect untouched — detection was skipped
    detect_and_correct_noise(moved, cfg, state=state)  # frame 2
    detect_and_correct_noise(moved, cfg, state=state)  # frame 3
    out4 = detect_and_correct_noise(moved, cfg, state=state)[0].image  # frame 4: refresh
    assert out4[30, 40, 0] < 0.9  # caught on the refresh frame


def test_invalidate_and_shape_change_force_detection():
    cfg = NoiseDetectionConfig(enabled=True, adaptive_detection=True, adaptive_detection_interval=100)
    state = AdaptiveDefectState()
    detect_and_correct_noise(_frame_with_hot(), cfg, state=state)
    moved = _frame_with_hot(hot=((30, 40),))
    # scene-change invalidation → next call re-detects despite the long interval
    state.invalidate()
    out = detect_and_correct_noise(moved, cfg, state=state)[0].image
    assert out[30, 40, 0] < 0.9
    # shape change invalidates implicitly
    small = _frame_with_hot(shape=(24, 32, 3), hot=((5, 6),))
    out_s = detect_and_correct_noise(small, cfg, state=state)[0].image
    assert out_s[5, 6, 0] < 0.9


def test_banding_cache_bit_identical_on_static_frame():
    rng = np.random.default_rng(2)
    img = np.clip(0.5 + 0.01 * rng.standard_normal((40, 50, 3)), 0, 1).astype(np.float32)
    img[7, :, :] += 0.04  # row band
    img = np.clip(img, 0, 1)
    cfg = NoiseDetectionConfig(
        enabled=True, adaptive_detection=False, banding_correction=True,
        banding_refresh_interval=5,
    )
    full = detect_and_correct_noise(img, cfg)[0].image
    state = AdaptiveDefectState()
    for i in range(4):
        out, _ = detect_and_correct_noise(img, cfg, state=state)
        assert np.array_equal(out.image, full), f"frame {i} diverged"
        assert out.banding_corrected and out.row_banding_magnitude > 0


def test_noise_sigma_exported_and_cached():
    img = _frame_with_hot()
    cfg = NoiseDetectionConfig(enabled=True, adaptive_detection=True, adaptive_detection_interval=3)
    state = AdaptiveDefectState()
    r0 = detect_and_correct_noise(img, cfg, state=state)[0]
    assert r0.noise_sigma is not None and r0.noise_sigma > 0
    r1 = detect_and_correct_noise(img, cfg, state=state)[0]
    assert r1.noise_sigma == r0.noise_sigma  # cached frame reuses the detection value


def test_param_smoothing_off_is_bit_exact():
    img = _frame_with_hot()
    cfg = PreCorrectionConfig(enabled=True, white_balance=True, gamma_correction=True, auto_levels=True)
    plain = pre_correct_image(img, cfg).image
    stateful = pre_correct_image(img, cfg, param_state={}).image  # smoothing=0 default
    assert np.array_equal(plain, stateful)


def test_param_smoothing_blends_between_frames():
    cfg = PreCorrectionConfig(enabled=True, gamma_correction=True, param_smoothing=0.5)
    dark = np.full((32, 32, 3), 0.15, dtype=np.float32)
    bright = np.full((32, 32, 3), 0.75, dtype=np.float32)
    g_dark = pre_correct_image(dark, cfg).applied_gamma
    g_bright = pre_correct_image(bright, cfg).applied_gamma
    state: dict = {}
    pre_correct_image(dark, cfg, param_state=state)
    g_smoothed = pre_correct_image(bright, cfg, param_state=state).applied_gamma
    lo, hi = sorted((g_dark, g_bright))
    assert lo < g_smoothed < hi  # history pulls the parameter between the two extremes
    # clearing the state (scene change) re-locks instantly
    state.clear()
    g_relocked = pre_correct_image(bright, cfg, param_state=state).applied_gamma
    assert g_relocked == g_bright
