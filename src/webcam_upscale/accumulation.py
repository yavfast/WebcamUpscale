from __future__ import annotations

import cv2
import numpy as np

from .models import (
    CpuParallelismConfig,
    ParallelGrain,
    PipelineStage,
    SubpixelFusion,
)
from .parallel import parallel_tile_reduce, resolve_workers
from .umat_ops import StageOps
from .utils import clip_image, to_gray


def _align_on_hr_grid(
    float_frames: list[np.ndarray], scale: int = 2, ops: StageOps | None = None
) -> tuple[list[np.ndarray], list[tuple[float, float]]]:
    ops = ops or StageOps()
    reference = float_frames[0]
    reference_gray = to_gray(reference).astype(np.float32)
    height, width = reference.shape[:2]
    aligned: list[np.ndarray] = []
    offsets: list[tuple[float, float]] = []

    # [SP_PO_02_02] phaseCorrelate stays on host (reduction, not UMat-amenable); the
    # resize+warpAffine chain runs on the stage backend, one upload/readback per frame.
    for frame in float_frames:
        gray = to_gray(frame).astype(np.float32)
        shift, _ = cv2.phaseCorrelate(reference_gray, gray)
        dx, dy = float(shift[0]), float(shift[1])
        offsets.append((dx, dy))
        src = ops.to_device(frame)
        upscaled = ops.resize(src, (width * scale, height * scale), cv2.INTER_LANCZOS4)
        matrix = np.array([[1.0, 0.0, -dx * scale], [0.0, 1.0, -dy * scale]], dtype=np.float32)
        warped = ops.warp_affine(
            upscaled,
            matrix,
            (width * scale, height * scale),
            cv2.INTER_LANCZOS4,
            cv2.BORDER_REPLICATE,
        )
        aligned.append(clip_image(ops.to_host(warped)))

    return aligned, offsets


def _fuse_mean(frames: list[np.ndarray]) -> np.ndarray:
    return clip_image(np.mean(np.stack(frames, axis=0), axis=0))


def _fuse_median(frames: list[np.ndarray]) -> np.ndarray:
    return clip_image(np.median(np.stack(frames, axis=0), axis=0))


def _fuse_geometric(frames: list[np.ndarray]) -> np.ndarray:
    eps = 1e-6
    stack = np.stack(frames, axis=0)
    log_sum = np.sum(np.log(stack + eps), axis=0)
    return clip_image(np.exp(log_sum / len(frames)))


def _fuse_max_of_min(frames: list[np.ndarray]) -> np.ndarray:
    # [PL_PO Phase 8] Max over all pairwise minima ≡ per-pixel SECOND maximum:
    # the largest min(f_i, f_j) is attained by the pair holding the two largest
    # values, and their min is the second-largest. Fusion semantics: discard the
    # single brightest outlier per pixel. Two running registers give the identical
    # (bit-exact) result in O(N) full-frame passes instead of C(N,2) pairs.
    if len(frames) <= 2:
        return clip_image(np.mean(np.stack(frames, axis=0), axis=0))
    first = np.maximum(frames[0], frames[1])   # running 1st maximum
    second = np.minimum(frames[0], frames[1])  # running 2nd maximum
    scratch = np.empty_like(first)
    for frame in frames[2:]:
        np.minimum(first, frame, out=scratch)
        np.maximum(second, scratch, out=second)
        np.maximum(first, frame, out=first)
    return clip_image(second)


def _fuse_ibp(
    frames: list[np.ndarray],
    offsets: list[tuple[float, float]],
    scale: int,
    iterations: int = 5,
    ops: StageOps | None = None,
) -> np.ndarray:
    ops = ops or StageOps()
    estimate = clip_image(np.mean(np.stack(frames, axis=0), axis=0))
    height, width = frames[0].shape[:2]

    # [SP_PO_02_02] Both back-projection warps run on the stage backend; the estimate is
    # uploaded once per iteration and reused across frames for the forward warp.
    for _ in range(iterations):
        correction = np.zeros_like(estimate)
        estimate_d = ops.to_device(estimate)
        for frame, (dx, dy) in zip(frames, offsets):
            hr_dx, hr_dy = dx * scale, dy * scale
            shift_back = np.array([[1.0, 0.0, hr_dx], [0.0, 1.0, hr_dy]], dtype=np.float32)
            simulated = ops.to_host(
                ops.warp_affine(estimate_d, shift_back, (width, height),
                                cv2.INTER_LANCZOS4, cv2.BORDER_REPLICATE)
            )
            diff = frame - simulated
            shift_fwd = np.array([[1.0, 0.0, -hr_dx], [0.0, 1.0, -hr_dy]], dtype=np.float32)
            back_projected = ops.to_host(
                ops.warp_affine(ops.to_device(diff), shift_fwd, (width, height),
                                cv2.INTER_LANCZOS4, cv2.BORDER_REPLICATE)
            )
            if back_projected.ndim == 2 and estimate.ndim == 3:
                back_projected = back_projected[..., np.newaxis]
            correction += back_projected
        estimate = clip_image(estimate + correction / len(frames))

    return estimate


_FUSION_SIMPLE = {
    SubpixelFusion.MEAN: _fuse_mean,
    SubpixelFusion.MEDIAN: _fuse_median,
    SubpixelFusion.GEOMETRIC: _fuse_geometric,
    SubpixelFusion.MAX_OF_MIN: _fuse_max_of_min,
}


# [SP_PO_02_03] [PL_PO Phase 3] Run a pixel-local fusion reduction over the frame stack,
# tiled across CPU threads when Level 0.5 parallelism is enabled. halo=0 → bit-exact
# (each output pixel depends only on that pixel across frames). IBP is global → never tiled.
def _run_simple_fusion(
    fusion: SubpixelFusion,
    aligned: list[np.ndarray],
    cpu: CpuParallelismConfig | None,
) -> np.ndarray:
    reduce_fn = _FUSION_SIMPLE[fusion]
    if cpu is None or not cpu.enabled:
        return reduce_fn(aligned)
    grain = cpu.per_stage.get(PipelineStage.ACCUMULATION, cpu.default_grain)
    if grain not in (ParallelGrain.AUTO, ParallelGrain.TILE):  # only TILE fits a reduction
        return reduce_fn(aligned)
    return parallel_tile_reduce(
        reduce_fn,
        aligned,
        workers=resolve_workers(cpu.max_workers),
        tile_size=cpu.tile_size,
        min_parallel_pixels=cpu.min_parallel_pixels,
    )


def _fuse_on_hr_grid(
    float_frames: list[np.ndarray],
    fusion: SubpixelFusion = SubpixelFusion.MEAN,
    scale: int = 2,
    cpu: CpuParallelismConfig | None = None,
    ops: StageOps | None = None,
) -> tuple[np.ndarray, list[tuple[float, float]]]:
    aligned, offsets = _align_on_hr_grid(float_frames, scale, ops)
    if fusion == SubpixelFusion.IBP:
        return _fuse_ibp(aligned, offsets, scale, ops=ops), offsets
    return _run_simple_fusion(fusion, aligned, cpu), offsets
