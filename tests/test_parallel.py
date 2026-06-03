"""[PL_PO Phase 4] [SP_PO_05] Functional tests for the Level 0.5 parallel helper."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from webcam_upscale.accumulation import _run_simple_fusion
from webcam_upscale.models import (
    CpuParallelismConfig,
    ParallelGrain,
    PipelineStage,
    SubpixelFusion,
)
from webcam_upscale.parallel import (
    enforce_grain_compatibility,
    parallel_channels,
    parallel_map,
    parallel_tile_reduce,
    resolve_workers,
    select_grain,
    single_thread_backends,
)


# --- parallel_channels ------------------------------------------------------


def test_parallel_channels_serial_when_single_worker():
    calls = []
    out = parallel_channels(lambda ch: calls.append(ch) or ch * 2, 3, workers=1)
    assert out == [0, 2, 4]
    assert calls == [0, 1, 2]  # order preserved


def test_parallel_channels_preserves_order_and_multi_output():
    # op returns a tuple per channel — results must come back in channel order.
    out = parallel_channels(lambda ch: (ch, ch * ch), 3, workers=4, guard=False)
    assert out == [(0, 0), (1, 1), (2, 4)]


def test_parallel_channels_guarded_runs():
    out = parallel_channels(lambda ch: ch + 1, 3, workers=4, guard=True)
    assert out == [1, 2, 3]


def test_noise_debanding_parallel_bit_exact():
    import webcam_upscale.noise_detection as nd
    from webcam_upscale.models import NoiseDetectionConfig

    cfg = NoiseDetectionConfig(enabled=True, adaptive_detection=True, banding_correction=True)
    img = np.random.default_rng(0).random((220, 240, 3), dtype=np.float32)
    orig = nd.resolve_workers
    try:
        nd.resolve_workers = lambda _m: 1
        serial = nd.detect_and_correct_noise(img, cfg)[0].image
        nd.resolve_workers = lambda _m: 8
        parallel = nd.detect_and_correct_noise(img, cfg)[0].image
    finally:
        nd.resolve_workers = orig
    assert np.array_equal(serial, parallel)  # channel-parallel debanding is bit-exact


@pytest.fixture
def rng():
    return np.random.default_rng(1234)


@pytest.fixture
def image(rng):
    return rng.random((128, 160, 3), dtype=np.float64).astype(np.float32)


# --- resolve_workers --------------------------------------------------------


def test_resolve_workers_none_is_cpu_count():
    import os

    assert resolve_workers(None) == (os.cpu_count() or 1)


def test_resolve_workers_clamps_to_cpu_and_min_one():
    import os

    cpu = os.cpu_count() or 1
    assert resolve_workers(10_000) == cpu
    assert resolve_workers(0) == 1
    assert resolve_workers(-5) == 1


# --- select_grain (SP_PO_02_04) --------------------------------------------


def test_select_grain_never_tile_for_global_freq_stages():
    # RESTORATION / MOTION are global frequency ops → never TILE (SP_PO_03_02).
    for stage in (PipelineStage.RESTORATION, PipelineStage.MOTION):
        grain = select_grain(stage, (2000, 2000), frame_count=1, workers=8, min_parallel_pixels=0)
        assert grain is not ParallelGrain.TILE


def test_select_grain_off_when_single_worker_or_small():
    assert select_grain(PipelineStage.ACCUMULATION, (2000, 2000), 8, workers=1) is ParallelGrain.OFF
    assert (
        select_grain(PipelineStage.ACCUMULATION, (4, 4), 8, workers=8, min_parallel_pixels=262144)
        is ParallelGrain.OFF
    )


def test_select_grain_frame_for_accumulation_with_enough_frames():
    grain = select_grain(
        PipelineStage.ACCUMULATION, (2000, 2000), frame_count=8, workers=4, min_parallel_pixels=0
    )
    assert grain is ParallelGrain.FRAME


def test_select_grain_tile_for_local_stage():
    grain = select_grain(
        PipelineStage.UPSCALE, (2000, 2000), frame_count=1, workers=8, min_parallel_pixels=0
    )
    assert grain is ParallelGrain.TILE


# --- enforce_grain_compatibility (SP_PO_03_02) -----------------------------


def test_enforce_degrades_tile_for_global_stage():
    grain, warn = enforce_grain_compatibility(PipelineStage.RESTORATION, ParallelGrain.TILE)
    assert grain is ParallelGrain.CHANNEL  # RESTORATION is per-channel
    assert warn == "TILE_INCOMPATIBLE_GLOBAL_OP"


def test_enforce_keeps_compatible_grain():
    grain, warn = enforce_grain_compatibility(PipelineStage.ACCUMULATION, ParallelGrain.TILE)
    assert grain is ParallelGrain.TILE
    assert warn is None


# --- parallel_map equivalence (SP_PO_05_02) --------------------------------


def _scale(arr: np.ndarray) -> np.ndarray:
    return arr * 0.5 + 0.1


def test_channel_equivalence(image):
    expected = _scale(image)
    got = parallel_map(
        ParallelGrain.CHANNEL, _scale, image, workers=4, min_parallel_pixels=0
    )
    assert isinstance(got, np.ndarray)
    np.testing.assert_allclose(got, expected, atol=1e-6)


def test_off_grain_runs_serially(image):
    got = parallel_map(ParallelGrain.OFF, _scale, image, workers=4)
    np.testing.assert_allclose(got, _scale(image), atol=1e-6)


def test_tile_pointwise_seam_free_exact(image):
    # Pointwise op with halo=0 must reconstruct the whole result bit-for-bit.
    got = parallel_map(
        ParallelGrain.TILE, _scale, image, workers=4, tile_size=64, halo=0, min_parallel_pixels=0
    )
    assert isinstance(got, np.ndarray)
    np.testing.assert_array_equal(got, _scale(image))


def test_tile_neighborhood_seam_free_with_halo(image):
    # A 3x3 blur tiled with a sufficient halo matches the whole-image blur (SP_PO_05_02).
    def blur(arr: np.ndarray) -> np.ndarray:
        return cv2.GaussianBlur(arr, (3, 3), 0)

    expected = blur(image)
    got = parallel_map(
        ParallelGrain.TILE, blur, image, workers=4, tile_size=48, halo=2, min_parallel_pixels=0
    )
    assert isinstance(got, np.ndarray)
    np.testing.assert_allclose(got, expected, atol=1e-5)


def test_frame_grain_maps_each_frame(rng):
    frames = [rng.random((64, 64, 3)).astype(np.float32) for _ in range(5)]
    got = parallel_map(
        ParallelGrain.FRAME, _scale, frames, workers=4, min_parallel_pixels=0
    )
    assert isinstance(got, list) and len(got) == 5
    for g, f in zip(got, frames):
        np.testing.assert_allclose(g, _scale(f), atol=1e-6)


def test_below_min_parallel_pixels_runs_serial(image):
    # Large min threshold forces the serial path; result still correct.
    got = parallel_map(
        ParallelGrain.CHANNEL, _scale, image, workers=4, min_parallel_pixels=10_000_000
    )
    np.testing.assert_allclose(got, _scale(image), atol=1e-6)


# --- oversubscription guard (SP_PO_04_03) ----------------------------------


def test_single_thread_backends_pins_and_restores():
    prev = cv2.getNumThreads()
    try:
        cv2.setNumThreads(4)
        with single_thread_backends():
            assert cv2.getNumThreads() == 1
        assert cv2.getNumThreads() == 4  # restored
    finally:
        cv2.setNumThreads(prev)


# --- accumulation fusion parallelism (PL_PO Phase 3, SP_PO_05_02) ----------


def _median_reduce(frames):
    return np.median(np.stack(frames, axis=0), axis=0)


def test_parallel_tile_reduce_bit_exact(rng):
    frames = [rng.random((130, 170, 3)).astype(np.float32) for _ in range(7)]
    serial = _median_reduce(frames)
    tiled = parallel_tile_reduce(
        _median_reduce, frames, workers=4, tile_size=48, min_parallel_pixels=0
    )
    np.testing.assert_array_equal(tiled, serial)


@pytest.mark.parametrize(
    "fusion", [SubpixelFusion.MAX_OF_MIN, SubpixelFusion.MEDIAN, SubpixelFusion.MEAN]
)
def test_run_simple_fusion_parallel_equals_serial(rng, fusion):
    aligned = [rng.random((128, 192, 3)).astype(np.float32) for _ in range(6)]
    serial = _run_simple_fusion(fusion, aligned, None)
    cpu = CpuParallelismConfig(
        enabled=True, default_grain=ParallelGrain.TILE, tile_size=64, min_parallel_pixels=0
    )
    parallel = _run_simple_fusion(fusion, aligned, cpu)
    np.testing.assert_array_equal(parallel, serial)


def test_run_simple_fusion_disabled_is_serial(rng):
    aligned = [rng.random((128, 192, 3)).astype(np.float32) for _ in range(4)]
    cpu = CpuParallelismConfig(enabled=False)
    np.testing.assert_array_equal(
        _run_simple_fusion(SubpixelFusion.MEAN, aligned, cpu),
        _run_simple_fusion(SubpixelFusion.MEAN, aligned, None),
    )
