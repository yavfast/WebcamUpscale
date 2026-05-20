from __future__ import annotations

import cv2
import numpy as np
from skimage.metrics import structural_similarity

from .exceptions import WebcamUpscaleError
from .models import Frame, MotionClass, MotionMethod, MotionResult
from .utils import to_float32, to_gray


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
