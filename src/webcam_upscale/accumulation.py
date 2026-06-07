from __future__ import annotations

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import (
    AccumulationConfig,
    AccumulationResult,
    AccumulationStrategy,
    CpuParallelismConfig,
    Frame,
    NoiseEstimation,
    ParallelGrain,
    PipelineStage,
    SubpixelFusion,
)
from .parallel import parallel_tile_reduce, resolve_workers
from .umat_ops import StageOps
from .utils import clip_image, to_float32, to_gray


def _validate_frames(frames: list[Frame]) -> tuple[int, int, int]:
    if len(frames) < 2:
        raise WebcamUpscaleError("INSUFFICIENT_FRAMES", "At least two frames are required")
    reference = frames[0]
    dims = (reference.height, reference.width, reference.channels)
    for frame in frames[1:]:
        if (frame.height, frame.width, frame.channels) != dims:
            raise WebcamUpscaleError("DIMENSION_MISMATCH", "Frames must share dimensions")
    return dims


def _prepare_masks(frames: list[Frame], masks: list[np.ndarray | None] | None) -> list[np.ndarray] | None:
    if masks is None:
        return None
    if len(masks) != len(frames):
        raise WebcamUpscaleError("MASK_DIMENSION_MISMATCH", "Mask count must match frame count")

    prepared: list[np.ndarray] = []
    for frame, mask in zip(frames, masks, strict=True):
        if mask is None:
            prepared.append(np.ones((frame.height, frame.width), dtype=bool))
            continue
        array = np.asarray(mask, dtype=bool)
        if array.shape != (frame.height, frame.width):
            raise WebcamUpscaleError("MASK_DIMENSION_MISMATCH", "Mask shape must match frame shape")
        prepared.append(array)
    return prepared


def _estimate_noise(image: np.ndarray, method: NoiseEstimation) -> float:
    gray = to_gray(image)
    if method == NoiseEstimation.STD:
        return float(np.std(gray))
    if method == NoiseEstimation.MAD:
        median = np.median(gray)
        return float(np.median(np.abs(gray - median)) / 0.6745)
    return 1.0


def _masked_stack(float_frames: list[np.ndarray], masks: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    stack = np.stack(float_frames, axis=0)
    mask_stack = np.stack(masks, axis=0)[..., np.newaxis]
    return stack, mask_stack


def _masked_median(float_frames: list[np.ndarray], masks: list[np.ndarray]) -> np.ndarray:
    stack, mask_stack = _masked_stack(float_frames, masks)
    masked = np.where(mask_stack, stack, np.nan)
    result = np.nanmedian(masked, axis=0)
    result = np.nan_to_num(result, nan=0.0)
    return clip_image(result)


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
    if len(frames) <= 2:
        return clip_image(np.mean(np.stack(frames, axis=0), axis=0))
    running_max = np.minimum(frames[0], frames[1])
    for i in range(len(frames)):
        for j in range(i + 1, len(frames)):
            pair_min = np.minimum(frames[i], frames[j])
            running_max = np.maximum(running_max, pair_min)
    return clip_image(running_max)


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


def accumulate_frames(
    frames: list[Frame],
    config: AccumulationConfig,
    masks: list[np.ndarray | None] | None = None,
    cpu: CpuParallelismConfig | None = None,
    ops: StageOps | None = None,
) -> AccumulationResult:
    _validate_frames(frames)
    prepared_masks = _prepare_masks(frames, masks)
    float_frames = [to_float32(frame.pixels) for frame in frames]

    if config.strategy == AccumulationStrategy.MEAN:
        # [PL_TAC perf] Incremental sum into one buffer instead of np.mean(np.stack(...)):
        # np.stack materializes an N×H×W×C temporary (memory-bound, scales linearly with the
        # frame count → ~80 ms at 16 frames @640×480). Accumulating frame-by-frame is ~5–8×
        # cheaper and bit-equivalent within float32 (values ∈ [0,1], small N).
        if prepared_masks is None:
            acc = np.zeros_like(float_frames[0], dtype=np.float32)
            for f in float_frames:
                acc += f
            acc /= len(float_frames)
            image = clip_image(acc)
        else:
            acc = np.zeros_like(float_frames[0], dtype=np.float32)
            count = np.zeros(float_frames[0].shape[:2] + (1,), dtype=np.float32)
            for f, m in zip(float_frames, prepared_masks, strict=True):
                m3 = m[..., np.newaxis]
                acc += f * m3
                count += m3
            image = clip_image(acc / np.maximum(count, 1.0))
        return AccumulationResult(image=image, frame_count=len(frames), strategy=config.strategy)

    if config.strategy == AccumulationStrategy.MEDIAN:
        if prepared_masks is None:
            image = clip_image(np.median(np.stack(float_frames, axis=0), axis=0))
        else:
            image = _masked_median(float_frames, prepared_masks)
        return AccumulationResult(image=image, frame_count=len(frames), strategy=config.strategy)

    if config.strategy == AccumulationStrategy.WEIGHTED:
        weights = np.array([1.0 / max(_estimate_noise(frame, config.noise_estimation), 1e-6) for frame in float_frames], dtype=np.float32)
        weights = weights / weights.sum()
        # [PL_TAC perf] Incremental weighted sum — same np.stack-avoidance as MEAN above.
        if prepared_masks is None:
            acc = np.zeros_like(float_frames[0], dtype=np.float32)
            for w, f in zip(weights, float_frames, strict=True):
                acc += w * f
            image = clip_image(acc)
        else:
            acc = np.zeros_like(float_frames[0], dtype=np.float32)
            count = np.zeros(float_frames[0].shape[:2] + (1,), dtype=np.float32)
            for w, f, m in zip(weights, float_frames, prepared_masks, strict=True):
                wm = m[..., np.newaxis] * np.float32(w)
                acc += f * wm
                count += wm
            image = clip_image(acc / np.maximum(count, 1e-6))
        return AccumulationResult(image=image, frame_count=len(frames), strategy=config.strategy)

    image, offsets = _fuse_on_hr_grid(float_frames, fusion=config.subpixel_fusion, cpu=cpu, ops=ops)
    return AccumulationResult(
        image=image,
        frame_count=len(frames),
        strategy=AccumulationStrategy.SUBPIXEL,
        offsets=offsets,
    )
