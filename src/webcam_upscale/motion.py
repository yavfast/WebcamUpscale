from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np
from skimage.metrics import structural_similarity

from .exceptions import WebcamUpscaleError
from .models import (
    BlockMotionConfig,
    Frame,
    MotionClass,
    MotionMethod,
    MotionResult,
)
from .utils import to_float32, to_gray

logger = logging.getLogger(__name__)


def analyze_motion(
    frame_a: Frame,
    frame_b: Frame,
    threshold: float,
    method: MotionMethod,
    min_overlap_ratio: float = 0.5,
    static_pixel_threshold: float = 0.05,
) -> MotionResult:
    if (frame_a.width, frame_a.height, frame_a.channels) != (frame_b.width, frame_b.height, frame_b.channels):
        raise WebcamUpscaleError("DIMENSION_MISMATCH", "Frames must have equal dimensions")

    a = to_float32(frame_a.pixels)
    b = to_float32(frame_b.pixels)

    if method == MotionMethod.MAE:
        score = float(np.mean(np.abs(a - b)))
        is_static = score < threshold
    else:
        score = float(structural_similarity(a, b, channel_axis=-1 if a.shape[2] == 3 else None, data_range=1.0))
        is_static = score > threshold

    if is_static:
        return MotionResult(
            motion_class=MotionClass.STATIC,
            score=score,
            threshold=threshold,
            method=method,
        )

    gray_a = to_gray(a)
    gray_b = to_gray(b)
    (dx, dy), confidence = cv2.phaseCorrelate(gray_a.astype(np.float32), gray_b.astype(np.float32))
    shift_x = int(round(dx))
    shift_y = int(round(dy))

    if confidence > 0.5 and (abs(dx) > 0.5 or abs(dy) > 0.5):
        overlap_width = frame_a.width - abs(shift_x)
        overlap_height = frame_a.height - abs(shift_y)
        if overlap_width > 0 and overlap_height > 0:
            overlap_ratio = (overlap_width * overlap_height) / (frame_a.width * frame_a.height)
            if overlap_ratio >= min_overlap_ratio:
                roi_x = max(0, shift_x)
                roi_y = max(0, shift_y)
                return MotionResult(
                    motion_class=MotionClass.SHIFTED,
                    score=score,
                    threshold=threshold,
                    method=method,
                    displacement=(float(dx), float(dy)),
                    overlap_roi=(roi_x, roi_y, overlap_width, overlap_height),
                    overlap_ratio=float(overlap_ratio),
                )

    diff = np.abs(a - b)
    if diff.ndim == 3 and diff.shape[2] == 3:
        diff = diff.mean(axis=2)
    static_mask = diff < static_pixel_threshold
    static_ratio = float(static_mask.mean())
    return MotionResult(
        motion_class=MotionClass.LOCAL_MOTION,
        score=score,
        threshold=threshold,
        method=method,
        static_mask=static_mask,
        static_ratio=static_ratio,
    )


# ---------------------------------------------------------------------------
# [SP_MOT_02_02] Streaming Block-Motion Detector (block frame-diff gate)
# ---------------------------------------------------------------------------


@dataclass
class BlockMaskResult:
    """[SP_MOT_01_03] Per-frame block-motion detector output."""

    mask: np.ndarray  # bool (H, W); True = block flagged as motion, False = static
    motion_ratio: float
    is_warmup: bool


class BlockMotionDetector:
    """[SP_MOT_02_02] Stateful per-stream block frame-diff motion gate.

    Compares the current grayscale-blurred-downscaled frame against a
    self-maintained EMA reference (`small_ref`). Blocks whose mean absolute
    difference exceeds `diff_threshold` are flagged as motion; the
    accumulator then bypasses blending in those blocks and uses the raw
    current frame.

    Why an EMA reference instead of just the previous frame? Slow drift
    (e.g. hand-held subject vibrating at 0.5 px/frame) keeps the per-frame
    diff under threshold yet accumulates into visible ghost trails in the
    rolling accumulator. The EMA reference adapts slowly to truly static
    scene; cumulative drift eventually diverges from it and trips the gate
    before the accumulator buffer has time to smear.
    """

    def __init__(self, config: BlockMotionConfig) -> None:
        if not config.enabled:
            raise WebcamUpscaleError(
                "MOTION_DETECTOR_UNAVAILABLE",
                "BlockMotionDetector cannot be constructed with enabled=False",
            )
        self._cfg = config
        # `small_ref` stays in float32 so the EMA update doesn't quantize
        # away sub-step drift between frames.
        self._small_ref: Optional[np.ndarray] = None
        self._threshold_pixel = max(1.0, float(config.diff_threshold) * 255.0)
        self._ref_alpha = float(config.ref_alpha)
        self._dilate_kernel: Optional[np.ndarray] = None
        if config.dilate_blocks > 0:
            k = config.dilate_blocks
            self._dilate_kernel = np.ones((2 * k + 1, 2 * k + 1), dtype=np.uint8)

    def _preprocess(self, frame: np.ndarray) -> np.ndarray:
        # Downscale FIRST, blur on the small frame — INTER_AREA already does
        # the necessary low-pass for aliasing, and Gaussian on a 16x-smaller
        # array is roughly 16x cheaper than at full resolution. We scale σ by
        # 1/downscale so the user-facing knob still maps to "effective σ at
        # full-resolution pixels" — important for ~33 ms-budget per frame.
        gray = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
        ds = self._cfg.downscale
        if ds > 1:
            h, w = gray.shape
            gray = cv2.resize(gray, (w // ds, h // ds), interpolation=cv2.INTER_AREA)
        if self._cfg.blur_sigma > 0.0:
            sigma_small = max(self._cfg.blur_sigma / max(ds, 1), 0.5)
            gray = cv2.GaussianBlur(gray, ksize=(0, 0), sigmaX=sigma_small)
        return gray

    def apply(self, frame: np.ndarray) -> BlockMaskResult:
        h, w = frame.shape[:2]
        small_curr_u8 = self._preprocess(frame)
        small_curr = small_curr_u8.astype(np.float32)
        if self._small_ref is None or self._small_ref.shape != small_curr.shape:
            self._small_ref = small_curr.copy()
            return BlockMaskResult(
                mask=np.zeros((h, w), dtype=bool),
                motion_ratio=0.0,
                is_warmup=True,
            )

        diff = np.abs(small_curr - self._small_ref)
        b = self._cfg.block_size
        sh, sw = diff.shape
        hb, wb = sh // b, sw // b
        if hb == 0 or wb == 0:
            self._small_ref = small_curr.copy()
            return BlockMaskResult(
                mask=np.zeros((h, w), dtype=bool),
                motion_ratio=0.0,
                is_warmup=False,
            )
        # Per-block mean via cv2.resize INTER_AREA on a B-aligned crop.
        diff_trim = diff[: hb * b, : wb * b]
        block_mean = cv2.resize(diff_trim, (wb, hb), interpolation=cv2.INTER_AREA)
        block_mask = block_mean > self._threshold_pixel
        if self._dilate_kernel is not None:
            block_mask = cv2.dilate(
                block_mask.astype(np.uint8), self._dilate_kernel,
            ).astype(bool)

        # Reference update — motion blocks hard-reset to current frame so the
        # next frame doesn't see a stale "moving object" baseline; static
        # blocks track scene via EMA so slow drift accumulates in `diff`
        # until it crosses threshold (catches sub-threshold drift that
        # previous-frame-only diff missed).
        mask_small = cv2.resize(
            block_mask.astype(np.uint8), (sw, sh), interpolation=cv2.INTER_NEAREST,
        ).astype(bool)
        # [C_PO_03_01_09] `ema` is already a fresh float32 array — write the motion
        # pixels into it in place instead of allocating a third array via np.where.
        ema = (1.0 - self._ref_alpha) * self._small_ref + self._ref_alpha * small_curr
        np.copyto(ema, small_curr, where=mask_small)
        self._small_ref = ema.astype(np.float32, copy=False)

        # Upscale block-mask to full frame resolution (NEAREST keeps it sharp
        # on the block grid; any edge slack from B-alignment gets the nearest
        # block's value, which is fine for the gate's purpose).
        mask_full = cv2.resize(
            block_mask.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST,
        ).astype(bool)

        return BlockMaskResult(
            mask=mask_full,
            motion_ratio=float(block_mask.mean()),
            is_warmup=False,
        )


def create_block_motion_detector(config: BlockMotionConfig) -> BlockMotionDetector | None:
    """Factory. Returns None when block-motion gate is disabled."""
    if not config.enabled:
        return None
    return BlockMotionDetector(config)
