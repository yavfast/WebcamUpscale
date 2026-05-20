from __future__ import annotations

import cv2
import numpy as np
import pytest

from webcam_upscale.exceptions import WebcamUpscaleError
from webcam_upscale.models import DeblurMethod, FFTEnhanceMethod, PSFEstimationMethod, RestorationConfig
from webcam_upscale.restoration import estimate_psf, measure_focus, restore_image


def _checkerboard(size: int = 64) -> np.ndarray:
    pattern = (np.indices((size, size)).sum(axis=0) % 2) * 255
    return np.repeat(pattern[..., np.newaxis].astype(np.uint8), 3, axis=2)


def test_measure_focus_distinguishes_blur() -> None:
    sharp = _checkerboard()
    blurred = cv2.GaussianBlur(sharp, (0, 0), 2.0)

    sharp_focus = measure_focus(sharp.astype(np.float32) / 255.0)
    blurred_focus = measure_focus(blurred.astype(np.float32) / 255.0)
    assert sharp_focus.score > blurred_focus.score


def test_estimate_psf_gaussian_returns_normalized_kernel() -> None:
    image = _checkerboard().astype(np.float32) / 255.0
    psf = estimate_psf(image, PSFEstimationMethod.GAUSSIAN, 15, sigma=2.0)

    assert psf.kernel.shape == (15, 15)
    assert np.isclose(float(psf.kernel.sum()), 1.0, atol=1e-6)


def test_restore_image_requires_psf_for_wiener() -> None:
    image = _checkerboard().astype(np.float32) / 255.0
    config = RestorationConfig(
        enabled=True,
        deblur_method=DeblurMethod.WIENER,
        fft_enhance=FFTEnhanceMethod.NONE,
        psf_estimation=PSFEstimationMethod.GAUSSIAN,
    )

    with pytest.raises(WebcamUpscaleError) as error:
        restore_image(image, config, None)

    assert error.value.code == "PSF_REQUIRED"


def test_restore_image_wiener_preserves_shape() -> None:
    image = _checkerboard().astype(np.float32) / 255.0
    blurred = cv2.GaussianBlur(image, (0, 0), 1.8)
    config = RestorationConfig(
        enabled=True,
        deblur_method=DeblurMethod.WIENER,
        fft_enhance=FFTEnhanceMethod.HIGH_BOOST,
        psf_estimation=PSFEstimationMethod.GAUSSIAN,
    )
    psf = estimate_psf(blurred, PSFEstimationMethod.GAUSSIAN, 15, sigma=1.8)

    result = restore_image(blurred, config, psf)
    assert result.image.shape == blurred.shape
    assert result.focus_after.score >= result.focus_before.score
