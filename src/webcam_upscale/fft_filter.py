"""[SP_WUS_02_14] ApplyFFTFilter — post-upscale FFT filtering stage [7]."""

from __future__ import annotations

import time

import cv2
import numpy as np

from .models import FFTFilterConfig, FFTFilterMethod, FFTFilterResult
from .utils import clip_image, to_float32


def _high_boost_luma(luma: np.ndarray, factor: float) -> np.ndarray:
    blurred = cv2.GaussianBlur(luma, (0, 0), sigmaX=1.0)
    return luma + factor * (luma - blurred)


def _homomorphic_luma(luma: np.ndarray, gamma_l: float, gamma_h: float) -> np.ndarray:
    h, w = luma.shape[:2]
    yy, xx = np.ogrid[:h, :w]
    cy, cx = (h - 1) / 2.0, (w - 1) / 2.0
    radius = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
    normalized = radius / max(radius.max(), 1.0)
    filt = gamma_l + (gamma_h - gamma_l) * (1.0 - np.exp(-5.0 * normalized**2))

    logged = np.log(luma + 1e-6)
    spectrum = np.fft.fftshift(np.fft.fft2(logged))
    restored = np.fft.ifft2(np.fft.ifftshift(spectrum * filt))
    return np.exp(np.real(restored)) - 1e-6


def _bandpass_luma(luma: np.ndarray, low: float, high: float) -> np.ndarray:
    h, w = luma.shape[:2]
    yy, xx = np.ogrid[:h, :w]
    cy, cx = (h - 1) / 2.0, (w - 1) / 2.0
    radius = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
    normalized = radius / max(radius.max(), 1.0)
    band = ((normalized >= low) & (normalized <= high)).astype(np.float32)

    spectrum = np.fft.fftshift(np.fft.fft2(luma))
    restored = np.fft.ifft2(np.fft.ifftshift(spectrum * (1.0 + band)))
    return np.real(restored).astype(np.float32)


def apply_fft_filter(
    image: np.ndarray,
    config: FFTFilterConfig,
) -> FFTFilterResult:
    """Apply FFT filter on luma channel, preserve chroma."""
    start = time.perf_counter()
    array = to_float32(image)

    if array.ndim == 2 or array.shape[2] == 1:
        luma = array if array.ndim == 2 else array[..., 0]
        chroma = None
    else:
        ycrcb = cv2.cvtColor(array, cv2.COLOR_RGB2YCrCb)
        luma = ycrcb[..., 0]
        chroma = ycrcb[..., 1:]

    if config.method == FFTFilterMethod.HIGH_BOOST:
        luma = _high_boost_luma(luma, config.high_boost_factor)
    elif config.method == FFTFilterMethod.HOMOMORPHIC:
        luma = _homomorphic_luma(luma, config.homomorphic_gamma_l, config.homomorphic_gamma_h)
    elif config.method == FFTFilterMethod.BANDPASS:
        luma = _bandpass_luma(luma, config.bandpass_low_cutoff, config.bandpass_high_cutoff)

    luma = np.clip(luma, 0.0, 1.0).astype(np.float32)

    if chroma is not None:
        merged = np.dstack([luma, chroma])
        result = cv2.cvtColor(merged, cv2.COLOR_YCrCb2RGB)
    elif array.ndim == 2:
        result = luma
    else:
        result = luma[..., np.newaxis]

    result = clip_image(result)
    elapsed = time.perf_counter() - start

    return FFTFilterResult(
        image=result,
        method=config.method,
        processing_time_sec=elapsed,
    )
