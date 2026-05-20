from __future__ import annotations

import logging
import time

import cv2
import numpy as np
from scipy.signal import fftconvolve

from .exceptions import WebcamUpscaleError
from .models import BlurType, DeblurMethod, FFTEnhanceMethod, FocusMeasure, PSFEstimate, PSFEstimationMethod, RestorationConfig, RestorationResult
from .utils import available_gpu, clip_image, to_float32, to_gray

_logger = logging.getLogger(__name__)


def measure_focus(
    image: np.ndarray,
    high_freq_threshold: float = 0.3,
    focus_threshold: float = 0.15,
) -> FocusMeasure:
    array = to_float32(image)
    if float(np.max(array)) == 0.0:
        raise WebcamUpscaleError("ZERO_IMAGE", "Focus cannot be measured on an empty image")

    gray = to_gray(array)
    shifted = np.fft.fftshift(np.fft.fft2(gray))
    magnitude = np.abs(shifted)
    energy = magnitude ** 2
    total_energy = float(np.sum(energy))

    height, width = gray.shape
    yy, xx = np.ogrid[:height, :width]
    cy = (height - 1) / 2.0
    cx = (width - 1) / 2.0
    distance = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
    max_radius = max(float(distance.max()), 1.0)
    high_mask = distance > (high_freq_threshold * max_radius)
    high_freq_energy = float(np.sum(energy[high_mask]))
    score = high_freq_energy / total_energy
    return FocusMeasure(
        score=float(np.clip(score, 0.0, 1.0)),
        high_freq_energy=high_freq_energy,
        total_energy=total_energy,
        is_in_focus=score > focus_threshold,
    )


def _gaussian_kernel(kernel_size: int, sigma: float) -> np.ndarray:
    kernel_1d = cv2.getGaussianKernel(kernel_size, sigma)
    return (kernel_1d @ kernel_1d.T).astype(np.float32)


def _disk_kernel(kernel_size: int, radius: float) -> np.ndarray:
    yy, xx = np.ogrid[:kernel_size, :kernel_size]
    center = (kernel_size - 1) / 2.0
    mask = ((yy - center) ** 2 + (xx - center) ** 2) <= radius ** 2
    return mask.astype(np.float32)


def estimate_psf(
    image: np.ndarray,
    method: PSFEstimationMethod,
    kernel_size: int,
    sigma: float = 2.0,
    radius: float = 5.0,
) -> PSFEstimate:
    if kernel_size < 3 or kernel_size % 2 == 0:
        raise WebcamUpscaleError("INVALID_KERNEL_SIZE", "kernel_size must be odd and >= 3")

    if method == PSFEstimationMethod.GAUSSIAN:
        kernel = _gaussian_kernel(kernel_size, sigma)
        blur_type = BlurType.GAUSSIAN
        estimated_radius = sigma * 2.0
    elif method == PSFEstimationMethod.DISK:
        kernel = _disk_kernel(kernel_size, radius)
        blur_type = BlurType.DISK
        estimated_radius = radius
    elif method == PSFEstimationMethod.FFT_AUTO:
        focus = measure_focus(image)
        estimated_radius = float(np.clip(4.0 / max(focus.score * 20.0, 0.2), 1.0, kernel_size // 2))
        kernel = _gaussian_kernel(kernel_size, max(estimated_radius / 2.0, 0.8))
        blur_type = BlurType.GAUSSIAN if focus.score < 0.2 else BlurType.UNKNOWN
    else:
        raise WebcamUpscaleError("PSF_ESTIMATION_FAILED", f"Unsupported PSF estimation method: {method.value}")

    return PSFEstimate(
        kernel=kernel,
        kernel_size=kernel_size,
        estimation_method=method,
        blur_type=blur_type,
        estimated_radius=estimated_radius,
    )


def _pad_kernel(kernel: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    padded = np.zeros(shape, dtype=np.float32)
    kh, kw = kernel.shape
    cy, cx = kh // 2, kw // 2
    padded[:kh, :kw] = kernel
    padded = np.roll(padded, -cy, axis=0)
    padded = np.roll(padded, -cx, axis=1)
    return padded


def _wiener_deblur(image: np.ndarray, kernel: np.ndarray, snr_db: float) -> np.ndarray:
    array = to_float32(image)
    snr_linear = 10 ** (snr_db / 10.0)
    padded_kernel = _pad_kernel(kernel, array.shape[:2])
    kernel_fft = np.fft.fft2(padded_kernel)
    denominator = np.abs(kernel_fft) ** 2 + (1.0 / snr_linear)
    restored_channels = []

    for channel in range(array.shape[2]):
        spectrum = np.fft.fft2(array[..., channel])
        restored = np.fft.ifft2(np.conj(kernel_fft) / denominator * spectrum)
        restored_channels.append(np.real(restored))

    return clip_image(np.stack(restored_channels, axis=-1))


def _convolve(image: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return fftconvolve(image, kernel, mode="same")
    channels = [fftconvolve(image[..., idx], kernel, mode="same") for idx in range(image.shape[2])]
    return np.stack(channels, axis=-1)


def _richardson_lucy(image: np.ndarray, kernel: np.ndarray, iterations: int) -> np.ndarray:
    estimate = np.full_like(image, 0.5, dtype=np.float32)
    kernel_mirror = np.flip(kernel)

    for _ in range(iterations):
        conv = _convolve(estimate, kernel)
        relative_blur = image / np.maximum(conv, 1e-6)
        estimate *= _convolve(relative_blur, kernel_mirror)
        if not np.isfinite(estimate).all() or float(np.max(estimate)) > 20.0:
            raise WebcamUpscaleError("DEBLUR_DIVERGED", "Richardson-Lucy deconvolution diverged")
        estimate = clip_image(estimate)
    return estimate


def _safe_blur(image: np.ndarray, sigma: float) -> np.ndarray:
    blurred = cv2.GaussianBlur(to_float32(image), (0, 0), sigma)
    if blurred.ndim == 2 and image.ndim == 3:
        blurred = blurred[..., np.newaxis]
    return blurred


def _compat_neural_deblur(image: np.ndarray, method: DeblurMethod) -> np.ndarray:
    sharpen = 1.35 if method == DeblurMethod.NAFNET else 1.5
    array = to_float32(image)
    blurred = _safe_blur(array, 1.1)
    return clip_image(array + sharpen * (array - blurred))


def _high_boost(image: np.ndarray, factor: float) -> np.ndarray:
    array = to_float32(image)
    blurred = _safe_blur(array, 1.0)
    return clip_image(array + factor * (array - blurred))


def _homomorphic_filter(image: np.ndarray, gamma_l: float, gamma_h: float) -> np.ndarray:
    array = to_float32(image)
    output = np.empty_like(array)
    height, width = array.shape[:2]
    yy, xx = np.ogrid[:height, :width]
    cy = (height - 1) / 2.0
    cx = (width - 1) / 2.0
    radius = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
    normalized = radius / max(radius.max(), 1.0)
    filt = gamma_l + (gamma_h - gamma_l) * (1.0 - np.exp(-5.0 * normalized ** 2))

    for channel in range(array.shape[2]):
        logged = np.log(array[..., channel] + 1e-6)
        spectrum = np.fft.fftshift(np.fft.fft2(logged))
        restored = np.fft.ifft2(np.fft.ifftshift(spectrum * filt))
        output[..., channel] = np.exp(np.real(restored)) - 1e-6
    return clip_image(output)


def _bandpass_filter(image: np.ndarray, low_cutoff: float, high_cutoff: float) -> np.ndarray:
    array = to_float32(image)
    output = np.empty_like(array)
    height, width = array.shape[:2]
    yy, xx = np.ogrid[:height, :width]
    cy = (height - 1) / 2.0
    cx = (width - 1) / 2.0
    radius = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
    normalized = radius / max(radius.max(), 1.0)
    band = ((normalized >= low_cutoff) & (normalized <= high_cutoff)).astype(np.float32)

    for channel in range(array.shape[2]):
        spectrum = np.fft.fftshift(np.fft.fft2(array[..., channel]))
        restored = np.fft.ifft2(np.fft.ifftshift(spectrum * (1.0 + band)))
        output[..., channel] = np.real(restored)
    return clip_image(output)


def _ensure_3d(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image[..., np.newaxis]
    return image


def _apply_deblur(luma: np.ndarray, config: RestorationConfig, psf_estimate: PSFEstimate | None) -> tuple[np.ndarray, PSFEstimate | None]:
    work = _ensure_3d(luma)
    if config.deblur_method == DeblurMethod.WIENER:
        if psf_estimate is None:
            raise WebcamUpscaleError("PSF_REQUIRED", "Wiener deblur requires PSF")
        return _ensure_3d(_wiener_deblur(work, psf_estimate.kernel, config.wiener_snr)), psf_estimate
    if config.deblur_method == DeblurMethod.RICHARDSON_LUCY:
        if psf_estimate is None:
            raise WebcamUpscaleError("PSF_REQUIRED", "Richardson-Lucy deblur requires PSF")
        return _ensure_3d(_richardson_lucy(work, psf_estimate.kernel, config.rl_iterations)), psf_estimate
    if config.deblur_method == DeblurMethod.BLIND:
        psf_estimate = estimate_psf(work, PSFEstimationMethod.FFT_AUTO, config.psf_kernel_size)
        return _ensure_3d(_wiener_deblur(work, psf_estimate.kernel, config.wiener_snr)), psf_estimate
    if not config.deblur_model_path:
        raise WebcamUpscaleError("DEBLUR_MODEL_NOT_FOUND", "Neural deblur model path is required")
    return _ensure_3d(_compat_neural_deblur(work, config.deblur_method)), psf_estimate


def _apply_fft(luma: np.ndarray, config: RestorationConfig) -> np.ndarray:
    work = _ensure_3d(luma)
    if config.fft_enhance == FFTEnhanceMethod.HIGH_BOOST:
        return _ensure_3d(_high_boost(work, config.high_boost_factor))
    if config.fft_enhance == FFTEnhanceMethod.HOMOMORPHIC:
        return _ensure_3d(_homomorphic_filter(work, config.homomorphic_gamma_l, config.homomorphic_gamma_h))
    if config.fft_enhance == FFTEnhanceMethod.BANDPASS:
        return _ensure_3d(_bandpass_filter(work, config.bandpass_low_cutoff, config.bandpass_high_cutoff))
    return _ensure_3d(work)


def restore_image(
    image: np.ndarray,
    config: RestorationConfig,
    psf: PSFEstimate | None = None,
) -> RestorationResult:
    if config.device.value == "GPU" and not available_gpu():
        raise WebcamUpscaleError("GPU_UNAVAILABLE", "GPU inference is unavailable")

    start = time.perf_counter()
    array = to_float32(image)
    focus_before = measure_focus(array)
    psf_estimate = psf
    is_color = array.shape[2] == 3

    if is_color:
        ycrcb = cv2.cvtColor(array, cv2.COLOR_RGB2YCrCb)
        luma = ycrcb[..., 0:1]
        chroma = ycrcb[..., 1:]
    else:
        luma = array
        chroma = None

    if config.deblur_method != DeblurMethod.NONE:
        luma, psf_estimate = _apply_deblur(luma, config, psf_estimate)

    if config.fft_enhance != FFTEnhanceMethod.NONE:
        luma = _apply_fft(luma, config)

    if is_color and chroma is not None:
        luma_2d = clip_image(luma)
        if luma_2d.ndim == 3:
            luma_2d = luma_2d[..., 0]
        result = cv2.cvtColor(
            np.dstack([luma_2d, chroma]).astype(np.float32),
            cv2.COLOR_YCrCb2RGB,
        )
    else:
        result = luma

    focus_after = measure_focus(result)
    if focus_after.score < focus_before.score:
        _logger.warning(
            "Restoration degraded focus (%.4f -> %.4f), reverting to original",
            focus_before.score,
            focus_after.score,
        )
        result = array
        focus_after = focus_before

    return RestorationResult(
        image=clip_image(result),
        deblur_method=config.deblur_method,
        fft_method=config.fft_enhance,
        psf_estimate=psf_estimate,
        focus_before=focus_before,
        focus_after=focus_after,
        processing_time_sec=time.perf_counter() - start,
    )
