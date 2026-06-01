"""Stream path must apply the [5] DeBlur stage (regression guard).

DeBlur was originally wired only into the batch pipeline; the stream
`_processing_loop` silently skipped it. This drives the loop directly (no camera
threads) and asserts that enabling deblur changes the stream output.
"""

import cv2
import numpy as np

from webcam_upscale.models import (
    DeblurMethod,
    Frame,
    FrameSourceConfig,
    FrameSourceType,
    PipelineConfig,
    PipelineStageFlags,
    PSFEstimationMethod,
    RestorationConfig,
    StreamConfig,
)
from webcam_upscale.streaming import _StreamContext


def _blurred_frame():
    rng = np.random.default_rng(0)
    px = cv2.GaussianBlur(rng.random((64, 64, 3)).astype(np.float32), (0, 0), 1.8)
    return (np.clip(px, 0, 1) * 255).astype(np.uint8)


def _run_stream_once(deblur_on: bool) -> np.ndarray:
    stages = PipelineStageFlags(
        camera_config=False, pre_correction=False, motion_analysis=False,
        accumulation=False, deblur=deblur_on, upscale=False,
        fft_filter=False, ai_correction=False,
    )
    restoration = (
        RestorationConfig(
            enabled=True, deblur_method=DeblurMethod.WIENER,
            psf_estimation=PSFEstimationMethod.GAUSSIAN, psf_kernel_size=15,
        )
        if deblur_on else None
    )
    cfg = PipelineConfig(
        source=FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=0),
        stages=stages, restoration=restoration, stream=StreamConfig(enabled=True),
    )
    ctx = _StreamContext("test", cfg, None)
    px = _blurred_frame()
    ctx.input_queue.put(Frame(pixels=px, width=64, height=64, channels=3, timestamp=0.0, source_id="t"))
    ctx.input_queue.put(None)  # sentinel → loop exits
    ctx._stop_event.set()
    ctx._processing_loop()
    image, _ = ctx.output_buffer.read()
    assert image is not None
    return image


def test_stream_applies_deblur_when_enabled() -> None:
    off = _run_stream_once(deblur_on=False)
    on = _run_stream_once(deblur_on=True)
    # With deblur off the stream is a passthrough of the input frame; with deblur on
    # the Wiener stage must measurably change the pixels.
    assert float(np.abs(on.astype(np.float32) - off.astype(np.float32)).mean()) > 1e-3
