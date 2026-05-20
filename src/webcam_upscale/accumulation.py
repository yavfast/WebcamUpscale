from __future__ import annotations

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import AccumulationConfig, AccumulationResult, AccumulationStrategy, Frame, NoiseEstimation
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


def _fuse_on_hr_grid(float_frames: list[np.ndarray], scale: int = 2) -> tuple[np.ndarray, list[tuple[float, float]]]:
    reference = float_frames[0]
    reference_gray = to_gray(reference).astype(np.float32)
    height, width = reference.shape[:2]
    fused: list[np.ndarray] = []
    offsets: list[tuple[float, float]] = []

    for frame in float_frames:
        gray = to_gray(frame).astype(np.float32)
        shift, _ = cv2.phaseCorrelate(reference_gray, gray)
        dx, dy = float(shift[0]), float(shift[1])
        offsets.append((dx, dy))
        upscaled = cv2.resize(frame, (width * scale, height * scale), interpolation=cv2.INTER_CUBIC)
        matrix = np.array([[1.0, 0.0, -dx * scale], [0.0, 1.0, -dy * scale]], dtype=np.float32)
        aligned = cv2.warpAffine(
            upscaled,
            matrix,
            (width * scale, height * scale),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REFLECT,
        )
        fused.append(aligned)

    return clip_image(np.mean(np.stack(fused, axis=0), axis=0)), offsets


def accumulate_frames(
    frames: list[Frame],
    config: AccumulationConfig,
    masks: list[np.ndarray | None] | None = None,
) -> AccumulationResult:
    _validate_frames(frames)
    prepared_masks = _prepare_masks(frames, masks)
    float_frames = [to_float32(frame.pixels) for frame in frames]

    if config.strategy == AccumulationStrategy.MEAN:
        if prepared_masks is None:
            image = clip_image(np.mean(np.stack(float_frames, axis=0), axis=0))
        else:
            stack, mask_stack = _masked_stack(float_frames, prepared_masks)
            weighted_sum = np.sum(stack * mask_stack, axis=0)
            count = np.maximum(np.sum(mask_stack, axis=0), 1.0)
            image = clip_image(weighted_sum / count)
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
        if prepared_masks is None:
            stack = np.stack(float_frames, axis=0)
            image = clip_image(np.sum(stack * weights[:, np.newaxis, np.newaxis, np.newaxis], axis=0))
        else:
            stack, mask_stack = _masked_stack(float_frames, prepared_masks)
            weighted_masks = mask_stack * weights[:, np.newaxis, np.newaxis, np.newaxis]
            weighted_sum = np.sum(stack * weighted_masks, axis=0)
            count = np.maximum(np.sum(weighted_masks, axis=0), 1e-6)
            image = clip_image(weighted_sum / count)
        return AccumulationResult(image=image, frame_count=len(frames), strategy=config.strategy)

    image, offsets = _fuse_on_hr_grid(float_frames)
    return AccumulationResult(
        image=image,
        frame_count=len(frames),
        strategy=AccumulationStrategy.SUBPIXEL,
        offsets=offsets,
    )
