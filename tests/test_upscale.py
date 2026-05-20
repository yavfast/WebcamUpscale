from __future__ import annotations

import numpy as np
import pytest

from webcam_upscale.exceptions import WebcamUpscaleError
from webcam_upscale.models import DeviceType, UpscaleConfig, UpscaleMethod
from webcam_upscale.upscale import upscale_image


def test_upscale_image_bicubic_changes_dimensions() -> None:
    image = np.full((20, 30, 3), 0.5, dtype=np.float32)
    config = UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=4, device=DeviceType.CPU)

    result = upscale_image(image, config)
    assert result.image.shape[:2] == (80, 120)


def test_upscale_image_neural_wrapper_requires_model(dummy_model_path: str) -> None:
    image = np.full((20, 20, 3), 0.4, dtype=np.float32)
    config = UpscaleConfig(
        method=UpscaleMethod.REAL_ESRGAN,
        scale_factor=2,
        model_path=dummy_model_path,
        device=DeviceType.CPU,
    )

    result = upscale_image(image, config)
    assert result.image.shape[:2] == (40, 40)


def test_upscale_image_mfsr_raises() -> None:
    image = np.full((20, 20, 3), 0.4, dtype=np.float32)
    config = UpscaleConfig(method=UpscaleMethod.MFSR, scale_factor=2, device=DeviceType.CPU)

    with pytest.raises(WebcamUpscaleError) as error:
        upscale_image(image, config)

    assert error.value.code == "OFFSETS_REQUIRED"
