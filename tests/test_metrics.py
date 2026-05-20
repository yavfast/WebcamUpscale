from __future__ import annotations

import numpy as np

from webcam_upscale.metrics import evaluate_quality


def test_evaluate_quality_with_reference() -> None:
    reference = np.full((32, 32, 3), 0.5, dtype=np.float32)
    image = reference.copy()
    image[0, 0, 0] = 0.4

    metrics = evaluate_quality(image, reference)
    assert metrics.psnr is not None
    assert metrics.ssim is not None
    assert metrics.lpips is not None
    assert metrics.brisque is not None
    assert metrics.niqe is not None


def test_evaluate_quality_without_reference() -> None:
    image = np.full((32, 32, 3), 0.5, dtype=np.float32)
    metrics = evaluate_quality(image)
    assert metrics.psnr is None
    assert metrics.ssim is None
    assert metrics.lpips is None
    assert metrics.brisque is not None
    assert metrics.niqe is not None
