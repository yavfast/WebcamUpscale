"""[C_PO_03_01_06] [SP_PO_02_03] CPU thread-level data parallelism (Level 0.5).

Centralized split / merge / oversubscription logic so pipeline stages only pick a
grain and call :func:`parallel_map`. numpy/cv2/scipy release the GIL inside their C
cores, so a ``ThreadPoolExecutor`` gives real parallelism without the array-pickling
overhead of processes (PL_PO_DEC_01). The result is identical to the single-threaded
path within tolerance — parallelism only redistributes the same work (SP_PO_05_02).

``parallel_map`` targets **shape-agnostic image ops** — an ``op`` that accepts an
``HxW`` or ``HxWxC`` ndarray and returns the same shape. That single contract makes
OFF / CHANNEL / TILE consistent (the same ``op`` runs on the whole image, on one
channel, or on one tile). FRAME maps an ``op`` over a list of frames. Stage-specific
reductions that do not fit this contract (e.g. multi-frame fusion) tile themselves and
call the lower-level helpers.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import cast

import cv2
import numpy as np

from .models import ParallelGrain, PipelineStage

try:  # scipy is a hard dep, but stay defensive so import never breaks the pipeline
    import scipy.fft as _scipy_fft
except Exception:  # pragma: no cover
    _scipy_fft = None


# [SP_PO_01_15] Stages whose dominant op is a GLOBAL frequency operation (FFT / Wiener
# deconvolution) — never tileable (SP_PO_03_02); only CHANNEL or OFF.
_GLOBAL_FREQ_STAGES = frozenset({PipelineStage.MOTION, PipelineStage.RESTORATION})

# [SP_PO_01_15] Stages that operate independently per color channel.
_PER_CHANNEL_STAGES = frozenset(
    {PipelineStage.RESTORATION, PipelineStage.FFT_FILTER, PipelineStage.MOTION}
)

# Stages whose dominant op is purely pixel-local (safe to TILE).
_LOCAL_STAGES = frozenset({PipelineStage.ACCUMULATION, PipelineStage.UPSCALE})


def resolve_workers(max_workers: int | None) -> int:
    """Clamp ``max_workers`` to ``[1, cpu_count]``; ``None`` → cpu_count."""
    cpu = os.cpu_count() or 1
    if max_workers is None:
        return cpu
    return max(1, min(int(max_workers), cpu))


def _image_pixels(data: object) -> int:
    if isinstance(data, np.ndarray):
        return int(data.shape[0]) * int(data.shape[1])
    if isinstance(data, (list, tuple)) and data and isinstance(data[0], np.ndarray):
        return int(data[0].shape[0]) * int(data[0].shape[1])
    return 0


# [SP_PO_02_04] SelectGrain — resolve AUTO by locality, size, frame count, workers.
def select_grain(
    stage: PipelineStage,
    image_shape: tuple[int, int],
    frame_count: int,
    workers: int,
    *,
    is_local_op: bool | None = None,
    min_parallel_pixels: int = 262144,
) -> ParallelGrain:
    pixels = int(image_shape[0]) * int(image_shape[1])
    if workers <= 1 or pixels < min_parallel_pixels:
        return ParallelGrain.OFF
    local = is_local_op if is_local_op is not None else stage in _LOCAL_STAGES
    # FRAME is the cheapest grain (no halo) when there are enough independent frames.
    if frame_count >= workers and stage is PipelineStage.ACCUMULATION:
        return ParallelGrain.FRAME
    if local and stage not in _GLOBAL_FREQ_STAGES:
        return ParallelGrain.TILE
    if stage in _PER_CHANNEL_STAGES:
        return ParallelGrain.CHANNEL
    return ParallelGrain.OFF


# [SP_PO_03_02] Grain compatibility — degrade an incompatible explicit grain.
def enforce_grain_compatibility(
    stage: PipelineStage, grain: ParallelGrain
) -> tuple[ParallelGrain, str | None]:
    if grain is ParallelGrain.TILE and stage in _GLOBAL_FREQ_STAGES:
        fallback = (
            ParallelGrain.CHANNEL if stage in _PER_CHANNEL_STAGES else ParallelGrain.OFF
        )
        return fallback, "TILE_INCOMPATIBLE_GLOBAL_OP"
    return grain, None


@contextlib.contextmanager
def single_thread_backends():
    """[SP_PO_04_03] Oversubscription guard.

    Pin inner FFT/cv2 backends to one thread while the outer pool is parallel, so total
    active threads stay ≤ cpu_count.

    `cv2.setNumThreads(1)` is process-global and is the effective lever: worker threads
    inherit it, and it is restored on exit. The `scipy.fft.set_workers(1)` context is
    best-effort only — scipy's worker default is not reliably thread-local across a
    ThreadPoolExecutor (a context entered on the main thread does not cleanly scope to
    worker threads). It is harmless, and the only currently-wired consumer (accumulation
    fusion) is pure-numpy and uses no scipy.fft, so this is moot today. When a scipy.fft
    stage (RESTORATION/MOTION) is parallelized (PL_PO Phase 5), limit scipy workers
    *inside the worker op* (`scipy.fft`'s `workers=` arg) rather than relying on this
    main-thread context.
    """
    prev = cv2.getNumThreads()
    cv2.setNumThreads(1)
    try:
        if _scipy_fft is not None:
            with _scipy_fft.set_workers(1):
                yield
        else:  # pragma: no cover
            yield
    finally:
        cv2.setNumThreads(prev)


# [SP_PO_02_03] Run a per-channel op concurrently and return its results in channel
# order. Unlike `parallel_map` (which restacks an HxW result), `op(ch_index)` may return
# any value — a tuple of (corrected_channel, count, mask) etc. — so multi-output
# per-channel stages (e.g. sensor-noise detection) can parallelize across the 3 RGB
# channels. Bit-exact vs serial: channels are independent. Guarded against
# oversubscription (cv2 pinned to 1 thread inside the pool).
# `guard` pins cv2 to one thread inside the pool (SP_PO_04_03) — REQUIRED when the op
# itself calls a cv2 routine that multithreads internally (else cv2-threads × pool
# oversubscribe). Pass guard=False for pure-numpy ops (e.g. np.median debanding): they
# don't self-thread, so the guard would only forfeit cv2's own parallelism elsewhere and
# give no benefit. (Measured: cv2.medianBlur already saturates cores, so channel-splitting
# it is a wash; np.median does not, so channel-splitting it without the guard is ~3×.)
def parallel_channels(
    op: Callable[[int], object], n_channels: int, *, workers: int, guard: bool = True
) -> list:
    if workers <= 1 or n_channels <= 1:
        return [op(ch) for ch in range(n_channels)]
    ctx = single_thread_backends() if guard else contextlib.nullcontext()
    with ThreadPoolExecutor(max_workers=min(workers, n_channels)) as ex, ctx:
        return list(ex.map(op, range(n_channels)))


# --- split / merge primitives ----------------------------------------------


def _iter_tiles(h: int, w: int, tile: int, halo: int):
    """Yield (core y0,x0,y1,x1) and haloed (yy0,xx0,yy1,xx1) tile bounds."""
    for y0 in range(0, h, tile):
        for x0 in range(0, w, tile):
            y1, x1 = min(y0 + tile, h), min(x0 + tile, w)
            yy0, xx0 = max(0, y0 - halo), max(0, x0 - halo)
            yy1, xx1 = min(h, y1 + halo), min(w, x1 + halo)
            yield (y0, x0, y1, x1, yy0, xx0, yy1, xx1)


def _run_channel(op, image, ex):
    chans = list(ex.map(op, [image[..., c] for c in range(image.shape[2])]))
    return np.stack(chans, axis=-1)


def _run_tile(op, image, ex, tile, halo):
    h, w = image.shape[:2]
    bounds = list(_iter_tiles(h, w, tile, halo))

    def run(b):
        y0, x0, y1, x1, yy0, xx0, yy1, xx1 = b
        out = op(image[yy0:yy1, xx0:xx1])
        cy0, cx0 = y0 - yy0, x0 - xx0
        core = out[cy0 : cy0 + (y1 - y0), cx0 : cx0 + (x1 - x0)]
        return y0, x0, y1, x1, core

    output = np.empty_like(image)
    for y0, x0, y1, x1, core in ex.map(run, bounds):
        output[y0:y1, x0:x1] = core
    return output


# [SP_PO_02_03] ParallelMap — distribute a stage's work by grain; merge to a result
# identical to the single-threaded op within tolerance.
def parallel_map(
    grain: ParallelGrain,
    op: Callable[[np.ndarray], np.ndarray],
    data: np.ndarray | list[np.ndarray],
    *,
    workers: int,
    tile_size: int = 256,
    halo: int = 0,
    min_parallel_pixels: int = 262144,
) -> np.ndarray | list[np.ndarray]:
    workers = max(1, min(int(workers), os.cpu_count() or 1))

    def _serial() -> np.ndarray | list[np.ndarray]:
        if grain is ParallelGrain.FRAME:
            return [op(f) for f in cast("list[np.ndarray]", data)]
        return op(cast(np.ndarray, data))

    # OFF / too-small / single-worker → run the op directly (no threads).
    if grain in (ParallelGrain.OFF, ParallelGrain.AUTO) or workers <= 1:
        return _serial()
    if _image_pixels(data) < min_parallel_pixels:
        return _serial()

    with ThreadPoolExecutor(max_workers=workers) as ex, single_thread_backends():
        if grain is ParallelGrain.FRAME:
            return list(ex.map(op, data))
        image = np.asarray(data)  # ndarray for CHANNEL/TILE
        if grain is ParallelGrain.CHANNEL:
            if image.ndim < 3:
                return op(image)
            return _run_channel(op, image, ex)
        return _run_tile(op, image, ex, tile_size, halo)


# [SP_PO_02_03] Pixel-local reduction across a frame stack, tiled spatially (halo=0).
# `reduce_fn(list[HxW(xC)]) -> HxW(xC)` must be purely per-pixel across the stack (mean,
# median, geometric, max-of-min) — then the tiled result equals the serial result
# bit-for-bit (SP_PO_05_02). Used by accumulation fusion.
def parallel_tile_reduce(
    reduce_fn: Callable[[list[np.ndarray]], np.ndarray],
    frames: list[np.ndarray],
    *,
    workers: int,
    tile_size: int = 256,
    min_parallel_pixels: int = 262144,
) -> np.ndarray:
    workers = max(1, min(int(workers), os.cpu_count() or 1))
    h, w = frames[0].shape[:2]
    if workers <= 1 or (h * w) < min_parallel_pixels:
        return reduce_fn(frames)

    bounds = [
        (y0, x0, min(y0 + tile_size, h), min(x0 + tile_size, w))
        for y0 in range(0, h, tile_size)
        for x0 in range(0, w, tile_size)
    ]

    def run(b):
        y0, x0, y1, x1 = b
        return b, reduce_fn([f[y0:y1, x0:x1] for f in frames])

    output: np.ndarray | None = None
    with ThreadPoolExecutor(max_workers=workers) as ex, single_thread_backends():
        for (y0, x0, y1, x1), res in ex.map(run, bounds):
            if output is None:
                output = np.empty((h, w) + res.shape[2:], dtype=res.dtype)
            output[y0:y1, x0:x1] = res
    assert output is not None
    return output
