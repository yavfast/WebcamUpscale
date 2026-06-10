"""[PL_PO Phase 8] Bit-exactness gate for the O(N) `_fuse_max_of_min` rewrite.

The reference below is the original O(N^2) pairwise implementation (pre-Phase 8),
preserved verbatim so the identity `max over pairwise minima == per-pixel second
maximum` stays verifiable against the shipped two-register form.
"""

import numpy as np
import pytest

from webcam_upscale.accumulation import _fuse_max_of_min
from webcam_upscale.utils import clip_image


def _fuse_max_of_min_reference(frames: list[np.ndarray]) -> np.ndarray:
    if len(frames) <= 2:
        return clip_image(np.mean(np.stack(frames, axis=0), axis=0))
    running_max = np.minimum(frames[0], frames[1])
    for i in range(len(frames)):
        for j in range(i + 1, len(frames)):
            pair_min = np.minimum(frames[i], frames[j])
            running_max = np.maximum(running_max, pair_min)
    return clip_image(running_max)


def _random_stack(n: int, shape: tuple[int, ...], seed: int) -> list[np.ndarray]:
    rng = np.random.default_rng(seed)
    return [rng.random(shape, dtype=np.float32) for _ in range(n)]


@pytest.mark.parametrize("n", [3, 4, 5, 8])
def test_bit_exact_vs_reference_random(n: int) -> None:
    frames = _random_stack(n, (24, 32, 3), seed=n)
    assert np.array_equal(_fuse_max_of_min(frames), _fuse_max_of_min_reference(frames))


@pytest.mark.parametrize("n", [3, 4, 5, 8])
def test_bit_exact_vs_reference_grayscale(n: int) -> None:
    frames = _random_stack(n, (16, 16), seed=100 + n)
    assert np.array_equal(_fuse_max_of_min(frames), _fuse_max_of_min_reference(frames))


@pytest.mark.parametrize("n", [3, 4, 5, 8])
def test_bit_exact_with_01_extremes(n: int) -> None:
    rng = np.random.default_rng(200 + n)
    frames = []
    for _ in range(n):
        frame = rng.random((16, 16, 3), dtype=np.float32)
        frame[rng.random(frame.shape) < 0.2] = 0.0
        frame[rng.random(frame.shape) < 0.2] = 1.0
        frames.append(frame)
    assert np.array_equal(_fuse_max_of_min(frames), _fuse_max_of_min_reference(frames))


def test_result_is_second_maximum() -> None:
    # The identity itself: per pixel, the fusion equals the 2nd-largest sample.
    frames = _random_stack(6, (8, 8, 3), seed=42)
    expected = clip_image(np.sort(np.stack(frames, axis=0), axis=0)[-2])
    assert np.array_equal(_fuse_max_of_min(frames), expected)


def test_two_frames_falls_back_to_mean() -> None:
    frames = _random_stack(2, (8, 8, 3), seed=7)
    expected = clip_image(np.mean(np.stack(frames, axis=0), axis=0))
    assert np.array_equal(_fuse_max_of_min(frames), expected)


def test_inputs_not_mutated() -> None:
    frames = _random_stack(4, (8, 8, 3), seed=9)
    originals = [f.copy() for f in frames]
    _fuse_max_of_min(frames)
    for frame, original in zip(frames, originals):
        assert np.array_equal(frame, original)
