"""[C_CAM_04_03] / [SP_CAM_02_05] Mathematically-grounded auto-exposure — pure functions.

Verifies the photometric-law coarse predictor, the entropy/gradient fine stage, the FPS
ceiling, and the luma_entropy scene metric. All deterministic — no camera, no device.
"""

from __future__ import annotations

import numpy as np

from webcam_upscale.capture import (
    _compute_exposure,
    _exposure_information_metric,
    _histogram_entropy,
    analyze_scene,
)
from webcam_upscale.models import CameraControlInfo, Frame, SceneAnalysis


def _scene(*, median: float, clip_high: float = 0.0, mean: float | None = None) -> SceneAnalysis:
    """SceneAnalysis with the fields ComputeExposure reads; rest are valid placeholders."""
    return SceneAnalysis(
        mean_brightness=mean if mean is not None else median,
        median_brightness=median,
        luma_stddev=40.0,
        hist_start=0,
        hist_end=255,
        clip_low=0.0,
        clip_high=clip_high,
        dynamic_range=1.0,
        luma_entropy=5.0,
        sat_percentiles=(0.0, 100.0, 200.0),
        sat_flatness=0.5,
        sat_entropy=6.0,
        sat_peak_ratio=2.0,
        colorfulness=30.0,
        backlight_ratio=1.0,
        estimated_noise_level=0.1,
        color_cast=(0.0, 0.0),
        num_frames_analyzed=1,
    )


def _exposure_ctrl(mn: int = 8, mx: int = 16384) -> CameraControlInfo:
    return CameraControlInfo(
        name="exposure_time_absolute", min_value=mn, max_value=mx, step=1,
        default_value=512, current_value=512,
    )


def _gray(width: int = 320, height: int = 240, value: int = 120) -> np.ndarray:
    return np.full((height, width), value, dtype=np.uint8)


# --- Level 1: photometric law -------------------------------------------------

def test_underexposed_lengthens_exposure():
    # median far below target → longer integration time
    new_e = _compute_exposure(_scene(median=40.0), _gray(value=40), _exposure_ctrl(),
                              current_e=200, target_brightness=120.0, fps_target=10.0)
    assert new_e > 200
    assert new_e <= int(10000 / 10.0)  # respects ceiling


def test_overexposed_clip_shortens_exposure():
    # blown highlights → shorten regardless of median
    new_e = _compute_exposure(_scene(median=200.0, clip_high=0.2), _gray(value=250),
                              _exposure_ctrl(), current_e=800, target_brightness=120.0,
                              fps_target=10.0)
    assert new_e < 800


def test_ratio_clamped_to_one_stop():
    # extreme darkness must not exceed a 2x step in a single tick
    new_e = _compute_exposure(_scene(median=2.0), _gray(value=2), _exposure_ctrl(),
                              current_e=100, target_brightness=120.0, fps_target=1.0)
    assert new_e <= 200  # current_e * 2.0 cap


# --- FPS ceiling --------------------------------------------------------------

def test_fps_ceiling_caps_exposure():
    # photometric law wants a very long exposure; ceiling = floor(10000/30) = 333
    new_e = _compute_exposure(_scene(median=20.0), _gray(value=20), _exposure_ctrl(),
                              current_e=5000, target_brightness=120.0, fps_target=30.0)
    assert new_e == 333


def test_dark_at_ceiling_holds():
    # already at ceiling and still dark → stays at ceiling (no overshoot, no gain)
    ceiling = int(10000 / 30.0)
    new_e = _compute_exposure(_scene(median=30.0), _gray(value=30), _exposure_ctrl(),
                              current_e=ceiling, target_brightness=120.0, fps_target=30.0)
    assert new_e == ceiling


def test_ceiling_never_below_control_min():
    # absurdly high fps_target → ceiling clamps up to control min, never below
    ctrl = _exposure_ctrl(mn=50, mx=16384)
    new_e = _compute_exposure(_scene(median=120.0), _gray(value=120), ctrl,
                              current_e=50, target_brightness=120.0, fps_target=10000.0)
    assert new_e >= ctrl.min_value


# --- Level 2: entropy/gradient fine stage ------------------------------------

def test_deadband_engages_entropy_stage():
    # within deadband, no clip → result is current_e * one of the candidate gains
    current = 500
    ctrl = _exposure_ctrl()
    # rich-content frame so the metric is well-defined
    rng = np.random.default_rng(0)
    gray = rng.integers(0, 256, size=(240, 320), dtype=np.uint8)
    new_e = _compute_exposure(_scene(median=120.0), gray, ctrl, current_e=current,
                              target_brightness=120.0, fps_target=10.0)
    candidates = {int(round(current * k)) for k in (0.71, 0.84, 1.0, 1.19, 1.41)}
    assert new_e in candidates


def test_information_metric_range_and_monotonic_on_content():
    flat = np.full((100, 100), 128, dtype=np.uint8)
    rng = np.random.default_rng(1)
    rich = rng.integers(0, 256, size=(100, 100), dtype=np.uint8)
    j_flat = _exposure_information_metric(flat)
    j_rich = _exposure_information_metric(rich)
    assert j_flat >= 0.0
    assert j_rich > j_flat  # more information → higher functional


def test_information_metric_empty():
    assert _exposure_information_metric(np.empty((0, 0), dtype=np.uint8)) == 0.0


# --- luma_entropy scene metric -----------------------------------------------

def test_histogram_entropy_bounds():
    uniform = np.full(256, 10.0)
    single = np.zeros(256); single[100] = 1000.0
    assert abs(_histogram_entropy(uniform) - 8.0) < 1e-6   # uniform → max 8 bits
    assert _histogram_entropy(single) == 0.0               # single bin → 0
    assert _histogram_entropy(np.zeros(256)) == 0.0        # empty → 0


def test_analyze_scene_populates_luma_entropy():
    rng = np.random.default_rng(2)
    arr = rng.integers(0, 256, size=(64, 64, 3), dtype=np.uint8)
    scene = analyze_scene([Frame.from_array(arr, 0.0, "test")])
    assert scene is not None
    assert 0.0 < scene.luma_entropy <= 8.0
