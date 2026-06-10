"""[C_PO_03_01_11] StreamSceneState — rolling stream statistics + scene_change."""

import numpy as np

from webcam_upscale.scene_state import StreamSceneState


def _flat(value: float, shape=(64, 64, 3)) -> np.ndarray:
    return np.full(shape, value, dtype=np.float32)


def test_warmup_no_change_and_fields_none():
    s = StreamSceneState()
    assert s.begin_frame(_flat(0.5)) is False
    assert s.frames_seen == 1
    assert s.mean_luma is not None
    assert s.noise_sigma is None and s.focus_score is None and s.motion_ratio is None
    snap = s.snapshot()
    assert snap["scene_change"] is False and snap["frames_seen"] == 1


def test_luma_jump_triggers_scene_change_and_ema_reset():
    s = StreamSceneState()
    s.begin_frame(_flat(0.2))
    assert s.begin_frame(_flat(0.21)) is False  # below LUMA_JUMP
    assert s.begin_frame(_flat(0.8)) is True    # lighting flip
    # EMA restarted from the new scene — next similar frame is NOT a change
    assert s.begin_frame(_flat(0.8)) is False


def test_motion_spike_flags_next_frame():
    s = StreamSceneState()
    s.begin_frame(_flat(0.5))
    s.report_motion_ratio(0.9)  # above MOTION_SPIKE — mid-pipeline, affects next frame
    assert s.begin_frame(_flat(0.5)) is True
    assert s.begin_frame(_flat(0.5)) is False  # one-shot


def test_force_change_one_shot():
    s = StreamSceneState()
    s.begin_frame(_flat(0.5))
    s.force_change()
    assert s.begin_frame(_flat(0.5)) is True
    assert s.begin_frame(_flat(0.5)) is False


def test_reports_aggregate_ema():
    s = StreamSceneState()
    s.begin_frame(_flat(0.5))
    s.report_noise_sigma(0.01)
    assert s.noise_sigma == 0.01  # first sample seeds the EMA
    s.report_noise_sigma(0.03)
    assert 0.01 < s.noise_sigma < 0.03
    s.report_focus(0.4)
    s.report_motion_ratio(0.1)
    snap = s.snapshot()
    assert snap["focus_score"] == 0.4
    assert snap["motion_ratio"] == 0.1
    # None reports are ignored
    s.report_focus(None)
    assert s.focus_score == 0.4
