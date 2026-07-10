"""[TD_20260710_dead-target-fps] + [TD_20260710_v4l2ctl-fork-storm]

1. `StreamConfig.target_fps` is the processing fps ceiling (was validated but
   consumed by nothing): frames above the target are dropped before the pipeline;
   0 = uncapped.
2. v4l2-ctl enumeration is TTL-cached (the UI's 500 ms control-sync used to fork
   3 subprocesses per tick); writing a control invalidates the cache.
"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from webcam_upscale import capture
from webcam_upscale.models import (
    FrameSourceConfig,
    FrameSourceType,
    PipelineConfig,
    PipelineStageFlags,
    StreamConfig,
)
from webcam_upscale.streaming import StreamManager


# --------------------------------------------------------------------------
# target_fps ceiling
# --------------------------------------------------------------------------

class _FakeCameraService:
    def __init__(self) -> None:
        self._num = 0
        self._lock = threading.Lock()

    def get_frame_rgb(self):
        with self._lock:
            self._num += 1
            num = self._num
        rng = np.random.default_rng(num)
        return rng.integers(0, 256, size=(24, 32, 3), dtype=np.uint8), num


def _passthrough(target_fps: float) -> PipelineConfig:
    return PipelineConfig(
        stages=PipelineStageFlags(
            camera_config=False, pre_correction=False, motion_analysis=False,
            accumulation=False, deblur=False, upscale=False, fft_filter=False,
            ai_correction=False,
        ),
        source=FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=0),
        stream=StreamConfig(enabled=True, target_fps=target_fps),
    )


def _run_stream_for(config: PipelineConfig, seconds: float) -> int:
    mgr = StreamManager()
    stream_id = mgr.start(config, camera_service=_FakeCameraService())
    time.sleep(seconds)
    stats = mgr.stop(stream_id)
    return stats.frame_number


def test_target_fps_caps_processing_rate() -> None:
    frames = _run_stream_for(_passthrough(target_fps=5.0), 1.2)
    # Schedule allows the first frame immediately, then one per 200 ms → ≤ ~7;
    # generous margin for scheduler jitter.
    assert 1 <= frames <= 10, f"expected ≤10 processed frames at 5 fps cap, got {frames}"


def test_target_fps_zero_means_uncapped() -> None:
    frames = _run_stream_for(_passthrough(target_fps=0.0), 1.2)
    assert frames > 30, f"uncapped passthrough should process many frames, got {frames}"


def test_target_fps_validator_allows_zero_rejects_below_five() -> None:
    StreamConfig(enabled=True, target_fps=0.0)   # uncapped — valid
    StreamConfig(enabled=True, target_fps=15.0)  # valid
    with pytest.raises(ValueError):
        StreamConfig(enabled=True, target_fps=4.0)


# --------------------------------------------------------------------------
# v4l2 enumeration TTL cache
# --------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _clean_v4l2_cache():
    capture.invalidate_v4l2_cache()
    yield
    capture.invalidate_v4l2_cache()


def test_v4l2_controls_cached_within_ttl(monkeypatch) -> None:
    calls = {"n": 0}

    def fake_uncached(device_path: str) -> dict:
        calls["n"] += 1
        return {"brightness": {"type": "int", "min": 0, "max": 255, "step": 1,
                               "default": 128, "value": calls["n"], "active": True, "menu": None}}

    monkeypatch.setattr(capture, "_query_v4l2_controls_full_uncached", fake_uncached)

    first = capture._query_v4l2_controls_full("/dev/videoT")
    second = capture._query_v4l2_controls_full("/dev/videoT")
    assert calls["n"] == 1, "second query within TTL must hit the cache"
    assert second == first

    capture.invalidate_v4l2_cache("/dev/videoT")
    third = capture._query_v4l2_controls_full("/dev/videoT")
    assert calls["n"] == 2, "invalidation must force a re-query"
    assert third["brightness"]["value"] == 2


def test_v4l2_cache_expires_after_ttl(monkeypatch) -> None:
    calls = {"n": 0}
    monkeypatch.setattr(capture, "_V4L2_CACHE_TTL", 0.05)
    monkeypatch.setattr(
        capture, "_query_v4l2_framesizes_uncached",
        lambda dp: (calls.__setitem__("n", calls["n"] + 1) or [(640, 480)]),
    )
    capture._query_v4l2_framesizes("/dev/videoT")
    time.sleep(0.08)
    capture._query_v4l2_framesizes("/dev/videoT")
    assert calls["n"] == 2, "expired TTL must re-query"


def test_v4l2_cache_is_per_device(monkeypatch) -> None:
    calls = {"n": 0}
    monkeypatch.setattr(
        capture, "_query_v4l2_framesizes_uncached",
        lambda dp: (calls.__setitem__("n", calls["n"] + 1) or [(640, 480)]),
    )
    capture._query_v4l2_framesizes("/dev/videoA")
    capture._query_v4l2_framesizes("/dev/videoB")
    capture._query_v4l2_framesizes("/dev/videoA")
    assert calls["n"] == 2
    capture.invalidate_v4l2_cache("/dev/videoA")
    capture._query_v4l2_framesizes("/dev/videoB")  # still cached
    assert calls["n"] == 2
