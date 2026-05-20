from __future__ import annotations

import numpy as np

from webcam_upscale.models import Frame, FrameBuffer, FrameSourceConfig, FrameSourceType


def test_frame_buffer_fifo() -> None:
    buffer = FrameBuffer(max_size=2)
    for index in range(3):
        pixels = np.full((8, 8, 3), index, dtype=np.uint8)
        buffer.add_frame(Frame.from_array(pixels, float(index), "camera:0"))

    assert len(buffer.frames) == 2
    assert buffer.frames[0].timestamp == 1.0
    assert buffer.frames[1].timestamp == 2.0


def test_ip_camera_config_redacts_password() -> None:
    config = FrameSourceConfig(
        type=FrameSourceType.IP_CAMERA,
        stream_url="rtsp://user:secret@192.168.1.20:554/stream",
        max_frames=2,
    )

    assert config.redacted_stream_url() == "rtsp://user:***@192.168.1.20:554/stream"
