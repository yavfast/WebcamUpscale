from __future__ import annotations

import cv2
import numpy as np

from webcam_upscale.models import Frame, MotionClass, MotionMethod
from webcam_upscale.motion import analyze_motion


def _frame_from(image: np.ndarray) -> Frame:
    return Frame.from_array(image, 0.0, "synthetic")


def test_analyze_motion_static_scene() -> None:
    image = np.zeros((64, 64, 3), dtype=np.uint8)
    cv2.rectangle(image, (12, 12), (52, 52), (255, 255, 255), -1)

    result = analyze_motion(_frame_from(image), _frame_from(image.copy()), 0.02, MotionMethod.MAE)
    assert result.motion_class == MotionClass.STATIC


def test_analyze_motion_shifted_scene() -> None:
    rng = np.random.default_rng(42)
    image = rng.integers(0, 255, size=(64, 64, 3), dtype=np.uint8)
    matrix = np.array([[1, 0, 6], [0, 1, 0]], dtype=np.float32)
    shifted = cv2.warpAffine(image, matrix, (64, 64), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)

    result = analyze_motion(_frame_from(image), _frame_from(shifted), 0.02, MotionMethod.MAE)
    assert result.motion_class == MotionClass.SHIFTED
    assert result.overlap_roi is not None


def test_analyze_motion_local_motion_scene() -> None:
    base = np.zeros((64, 64, 3), dtype=np.uint8)
    cv2.rectangle(base, (8, 8), (56, 56), (120, 120, 120), -1)
    variant = base.copy()
    cv2.rectangle(variant, (24, 24), (36, 36), (255, 0, 0), -1)

    result = analyze_motion(_frame_from(base), _frame_from(variant), 0.01, MotionMethod.MAE)
    assert result.motion_class == MotionClass.LOCAL_MOTION
    assert result.static_mask is not None
    assert result.static_ratio is not None
