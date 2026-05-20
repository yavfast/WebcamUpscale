from __future__ import annotations

import numpy as np

from webcam_upscale.accumulation import accumulate_frames
from webcam_upscale.models import AccumulationConfig, AccumulationStrategy, Frame, NoiseEstimation


def _frame_from(image: np.ndarray, timestamp: float) -> Frame:
    return Frame.from_array(image, timestamp, "synthetic")


def test_accumulate_frames_mean_reduces_noise() -> None:
    base = np.full((32, 32, 3), 120, dtype=np.uint8)
    noisy_a = np.clip(base.astype(np.int16) + 10, 0, 255).astype(np.uint8)
    noisy_b = np.clip(base.astype(np.int16) - 10, 0, 255).astype(np.uint8)
    config = AccumulationConfig(strategy=AccumulationStrategy.MEAN, frame_count=2)

    result = accumulate_frames([_frame_from(noisy_a, 0.0), _frame_from(noisy_b, 1.0)], config)
    assert np.isclose(float(result.image.mean()), 120 / 255.0, atol=0.02)


def test_accumulate_frames_masked_mean_ignores_motion() -> None:
    frame_a = np.zeros((16, 16, 3), dtype=np.uint8)
    frame_b = frame_a.copy()
    frame_b[4:8, 4:8] = 255
    mask_b = np.ones((16, 16), dtype=bool)
    mask_b[4:8, 4:8] = False
    config = AccumulationConfig(strategy=AccumulationStrategy.MEAN, frame_count=2)

    result = accumulate_frames(
        [_frame_from(frame_a, 0.0), _frame_from(frame_b, 1.0)],
        config,
        masks=[None, mask_b],
    )
    assert float(result.image[5, 5, 0]) == 0.0


def test_accumulate_frames_subpixel_returns_offsets() -> None:
    rng = np.random.default_rng(0)
    frame_a = rng.integers(0, 255, size=(24, 24, 3), dtype=np.uint8)
    frame_b = np.roll(frame_a, 1, axis=1)
    config = AccumulationConfig(
        strategy=AccumulationStrategy.SUBPIXEL,
        frame_count=2,
        noise_estimation=NoiseEstimation.NONE,
    )

    result = accumulate_frames([_frame_from(frame_a, 0.0), _frame_from(frame_b, 1.0)], config)
    assert result.offsets is not None
    assert len(result.offsets) == 2
    assert result.image.shape[0] == 48
