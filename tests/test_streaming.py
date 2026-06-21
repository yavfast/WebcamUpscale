"""[CF-04] StreamManager lifecycle coverage.

Exercises StreamManager.start/stop/update_config/get_frame and its
active_stream_id property through a fake (duck-typed) camera service so no
real cv2/V4L2 device is touched. RollingAccumulator already has dedicated
coverage elsewhere — these tests target the manager + context lifecycle.
"""

from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from webcam_upscale.exceptions import WebcamUpscaleError
from webcam_upscale.models import (
    FrameSourceConfig,
    FrameSourceType,
    PipelineConfig,
    PipelineStageFlags,
    StreamAccumulationStrategy,
    StreamConfig,
)
from webcam_upscale.streaming import RollingAccumulator, StreamManager, StreamStats


class FakeCameraService:
    """Duck-typed stand-in for CameraService.

    The stream capture loop only calls ``get_frame_rgb()`` and expects either
    ``None`` or ``(rgb_ndarray, frame_num: int)``. We hand out a fresh synthetic
    uint8 RGB frame with a monotonically increasing frame number on each call.
    """

    def __init__(self, height: int = 32, width: int = 48) -> None:
        self.height = height
        self.width = width
        self._num = 0
        self._lock = threading.Lock()

    def get_frame_rgb(self) -> tuple[np.ndarray, int] | None:
        with self._lock:
            self._num += 1
            num = self._num
        rng = np.random.default_rng(num)
        rgb = rng.integers(0, 256, size=(self.height, self.width, 3), dtype=np.uint8)
        return rgb, num


def _passthrough_config() -> PipelineConfig:
    """Stream-enabled config with all 8 stages disabled (raw passthrough)."""
    return PipelineConfig(
        stages=PipelineStageFlags(
            camera_config=False,
            pre_correction=False,
            motion_analysis=False,
            accumulation=False,
            deblur=False,
            upscale=False,
            fft_filter=False,
            ai_correction=False,
        ),
        source=FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=0),
        stream=StreamConfig(enabled=True),
    )


@pytest.fixture
def manager():
    mgr = StreamManager()
    yield mgr
    # Teardown: ensure no stream thread leaks between tests.
    sid = mgr.active_stream_id
    if sid is not None:
        try:
            mgr.stop(sid)
        except WebcamUpscaleError:
            pass


def _wait_for_frame(mgr: StreamManager, stream_id: str, timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            return mgr.get_frame(stream_id)
        except WebcamUpscaleError as exc:
            if exc.code != "NO_FRAME_YET":
                raise
            time.sleep(0.02)
    raise AssertionError("no frame produced within timeout")


def test_start_get_frame_stop_happy_path(manager):
    svc = FakeCameraService(height=32, width=48)
    stream_id = manager.start(_passthrough_config(), camera_service=svc)
    assert isinstance(stream_id, str) and stream_id
    assert manager.active_stream_id == stream_id

    frame, frame_num, fps = _wait_for_frame(manager, stream_id)
    assert isinstance(frame, np.ndarray)
    # Raw passthrough: shape preserved; loop converts to float32 [0,1] internally.
    assert frame.shape == (32, 48, 3)
    assert frame.dtype == np.float32
    assert 0.0 <= float(frame.min()) and float(frame.max()) <= 1.0
    assert frame_num >= 1
    assert isinstance(fps, float) and fps >= 0.0

    # Frame number should advance as more frames flow through.
    first_num = frame_num
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        _f, n, _fps = manager.get_frame(stream_id)
        if n > first_num:
            break
        time.sleep(0.02)
    else:
        raise AssertionError("frame_num did not increment")

    stats = manager.stop(stream_id)
    assert isinstance(stats, StreamStats)
    assert stats.frame_number >= 1
    assert stats.active is False
    assert manager.active_stream_id is None


def test_double_start_raises_already_running(manager):
    svc = FakeCameraService()
    manager.start(_passthrough_config(), camera_service=svc)
    with pytest.raises(WebcamUpscaleError) as exc:
        manager.start(_passthrough_config(), camera_service=FakeCameraService())
    assert exc.value.code == "STREAM_ALREADY_RUNNING"


def test_stop_bogus_id_raises_not_found(manager):
    svc = FakeCameraService()
    manager.start(_passthrough_config(), camera_service=svc)
    with pytest.raises(WebcamUpscaleError) as exc:
        manager.stop("deadbeef0000")
    assert exc.value.code == "STREAM_NOT_FOUND"


def test_update_config_bogus_id_raises_not_found(manager):
    svc = FakeCameraService()
    manager.start(_passthrough_config(), camera_service=svc)
    with pytest.raises(WebcamUpscaleError) as exc:
        manager.update_config("deadbeef0000", _passthrough_config())
    assert exc.value.code == "STREAM_NOT_FOUND"


def test_get_frame_bogus_id_raises_not_found(manager):
    svc = FakeCameraService()
    manager.start(_passthrough_config(), camera_service=svc)
    with pytest.raises(WebcamUpscaleError) as exc:
        manager.get_frame("deadbeef0000")
    assert exc.value.code == "STREAM_NOT_FOUND"


def test_get_frame_after_stop_raises_not_found(manager):
    svc = FakeCameraService()
    stream_id = manager.start(_passthrough_config(), camera_service=svc)
    _wait_for_frame(manager, stream_id)
    manager.stop(stream_id)
    # After stop the stream is cleared → stale id is now unknown.
    with pytest.raises(WebcamUpscaleError) as exc:
        manager.get_frame(stream_id)
    assert exc.value.code == "STREAM_NOT_FOUND"


def test_update_config_hot_swap_keeps_stream_running(manager):
    svc = FakeCameraService()
    stream_id = manager.start(_passthrough_config(), camera_service=svc)
    _wait_for_frame(manager, stream_id)
    # Hot config update must not raise and must keep the stream active.
    manager.update_config(stream_id, _passthrough_config())
    assert manager.active_stream_id == stream_id
    # Still producing frames after the swap.
    _wait_for_frame(manager, stream_id)


def test_rolling_accumulator_resets_on_frame_shape_change():
    # [PL_REFACTOR CF-03] A mid-stream resolution change feeds the shape-bound
    # rolling state a differently-shaped frame. Without the guard, np.stack /
    # running-sum would raise; with it, the accumulator resets and keeps going.
    acc = RollingAccumulator(
        StreamConfig(
            enabled=True,
            accumulation_strategy=StreamAccumulationStrategy.ROLLING_MEAN,
            accumulation_window=4,
        )
    )
    small = (np.ones((8, 8, 3), dtype=np.float32) * 0.5)
    out = small
    for _ in range(3):
        out = acc.update(small)
    assert out.shape == (8, 8, 3)

    # Resolution change → differently-shaped frame must not raise.
    big = (np.ones((12, 16, 3), dtype=np.float32) * 0.5)
    out2 = acc.update(big)
    assert out2.shape == (12, 16, 3)
    # State was reset to the new shape: the window restarted from this frame.
    assert len(acc._window) == 1
    assert acc._frame_shape == (12, 16, 3)
