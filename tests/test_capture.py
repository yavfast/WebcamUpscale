from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pytest

from webcam_upscale.capture import capture_frames
from webcam_upscale.exceptions import WebcamUpscaleError
from webcam_upscale.models import FrameSourceConfig, FrameSourceType


@dataclass
class FakeCapture:
    opened: bool = True
    frames: list[np.ndarray] = field(default_factory=list)

    def isOpened(self) -> bool:
        return self.opened

    def read(self) -> tuple[bool, np.ndarray | None]:
        if not self.frames:
            return False, None
        return True, self.frames.pop(0)

    def release(self) -> None:
        return None

    def set(self, *_args) -> bool:
        return True

    def get(self, *_args) -> float:
        return 0.0


def test_capture_frames_from_ip_camera(monkeypatch: pytest.MonkeyPatch) -> None:
    frames = [np.full((12, 12, 3), 128, dtype=np.uint8), np.full((12, 12, 3), 140, dtype=np.uint8)]
    monkeypatch.setattr(
        "webcam_upscale.capture._open_capture",
        lambda source, timeout_sec=None: FakeCapture(frames=frames.copy()),
    )
    config = FrameSourceConfig(
        type=FrameSourceType.IP_CAMERA,
        stream_url="rtsp://user:pass@camera.local/stream",
        max_frames=2,
    )

    captured = capture_frames(config)
    assert len(captured) == 2
    assert captured[0].source_id == "rtsp://user:***@camera.local/stream"


def test_capture_frames_from_directory(synthetic_directory) -> None:
    config = FrameSourceConfig(
        type=FrameSourceType.DIRECTORY,
        directory_path=str(synthetic_directory),
        max_frames=3,
    )

    captured = capture_frames(config)
    assert len(captured) == 3
    assert captured[0].width == 64


def test_capture_frames_raises_when_stream_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "webcam_upscale.capture._open_capture",
        lambda source, timeout_sec=None: FakeCapture(opened=False),
    )
    config = FrameSourceConfig(
        type=FrameSourceType.IP_CAMERA,
        stream_url="rtsp://broken.local/stream",
        max_frames=1,
    )

    with pytest.raises(WebcamUpscaleError) as error:
        capture_frames(config)

    assert error.value.code == "STREAM_CONNECTION_FAILED"
