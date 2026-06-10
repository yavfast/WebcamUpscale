from __future__ import annotations

import logging
import time

import cv2
import numpy as np
from scipy.fft import irfftn, next_fast_len, rfftn

from .exceptions import WebcamUpscaleError
from .models import BlurType, DeblurMethod, FFTEnhanceMethod, FocusMeasure, PSFEstimate, PSFEstimationMethod, RestorationConfig, RestorationResult
from .umat_ops import StageOps
from .utils import available_gpu, clip_image, to_float32, to_gray

_logger = logging.getLogger(__name__)


# scipy.fft is the multithreaded pocketfft backend (notably faster than numpy.fft
# for the Richardson-Lucy inner loop). Its type stubs are incomplete — next_fast_len
# is typed as returning None and rfftn/irfftn as a generic Dispatchable — so these
# thin wrappers localize the (stub-only) type suppressions and return real arrays.
def _fast_len(n: int) -> int:
    return int(next_fast_len(n))  # type: ignore[arg-type]


def _rfft2(arr: np.ndarray, shape: list[int]) -> np.ndarray:
    return np.asarray(rfftn(arr, shape))  # type: ignore[arg-type]


def _irfft2(spectrum: np.ndarray, shape: list[int]) -> np.ndarray:
    return np.asarray(irfftn(spectrum, shape))  # type: ignore[arg-type]


# [C_PO/fix 2026-06-07] The radial high-freq mask depends only on (height, width,
# threshold) — never on pixel content — but was rebuilt (ogrid + sqrt over the whole
# frame) on every call. measure_focus runs twice per frame on the stream hot path, so
# cache the mask by shape. Pure speedup: the returned mask is bit-identical to the
# inline build, so focus scores are unchanged.
_FOCUS_MASK_CACHE: dict[tuple[int, int, float], np.ndarray] = {}

# Longest-side cap for the restore_image focus-revert guard's relative measurement.
_FOCUS_GUARD_MAX_DIM = 256


def _as_float01(image: np.ndarray) -> np.ndarray:
    """[C_PO_03_01_09] float32 fast-path for internal hot-path helpers: inputs from
    the pipeline are already normalized float32 in [0,1]; `to_float32` on them is a
    redundant full-frame clip-copy. Non-float32 inputs keep the full conversion."""
    return image if image.dtype == np.float32 else to_float32(image)


# [C_PO_03_01_09] Homomorphic/bandpass radial frequency masks depend only on shape +
# filter params — never on pixel content (same class as _FOCUS_MASK_CACHE, rule
# hotpath-shape-derived-cache). Cached read-only, shared with fft_filter.py stage [7].
_RADIAL_FILTER_CACHE: dict[tuple, np.ndarray] = {}


def _radial_normalized(height: int, width: int) -> np.ndarray:
    key = (height, width, "radial")
    norm = _RADIAL_FILTER_CACHE.get(key)
    if norm is None:
        yy, xx = np.ogrid[:height, :width]
        cy = (height - 1) / 2.0
        cx = (width - 1) / 2.0
        radius = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
        norm = radius / max(radius.max(), 1.0)
        norm.flags.writeable = False
        _RADIAL_FILTER_CACHE[key] = norm
    return norm


# Small cap: entries are full-res (float64 at post-upscale sizes, ~66 MB at 4K) and
# keyed by params too — a user sweeping UI sliders would otherwise accumulate them.
_RADIAL_CACHE_MAX = 4


def homomorphic_radial_filter(height: int, width: int, gamma_l: float, gamma_h: float) -> np.ndarray:
    """Cached homomorphic emphasis filter (read-only)."""
    key = (height, width, "homo", round(float(gamma_l), 6), round(float(gamma_h), 6))
    filt = _RADIAL_FILTER_CACHE.get(key)
    if filt is None:
        normalized = _radial_normalized(height, width)
        filt = gamma_l + (gamma_h - gamma_l) * (1.0 - np.exp(-5.0 * normalized ** 2))
        filt.flags.writeable = False
        if len(_RADIAL_FILTER_CACHE) >= _RADIAL_CACHE_MAX:
            _RADIAL_FILTER_CACHE.clear()
        _RADIAL_FILTER_CACHE[key] = filt
    return filt


def bandpass_radial_mask(height: int, width: int, low: float, high: float) -> np.ndarray:
    """Cached bandpass ring mask (read-only)."""
    key = (height, width, "band", round(float(low), 6), round(float(high), 6))
    band = _RADIAL_FILTER_CACHE.get(key)
    if band is None:
        normalized = _radial_normalized(height, width)
        band = ((normalized >= low) & (normalized <= high)).astype(np.float32)
        band.flags.writeable = False
        if len(_RADIAL_FILTER_CACHE) >= _RADIAL_CACHE_MAX:
            _RADIAL_FILTER_CACHE.clear()
        _RADIAL_FILTER_CACHE[key] = band
    return band


def _high_freq_mask(height: int, width: int, high_freq_threshold: float) -> np.ndarray:
    key = (height, width, round(float(high_freq_threshold), 6))
    mask = _FOCUS_MASK_CACHE.get(key)
    if mask is None:
        yy, xx = np.ogrid[:height, :width]
        cy = (height - 1) / 2.0
        cx = (width - 1) / 2.0
        distance = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
        max_radius = max(float(distance.max()), 1.0)
        mask = distance > (high_freq_threshold * max_radius)
        # Returned to callers and shared across frames — lock it read-only so a stray
        # in-place write can never corrupt every subsequent cached read.
        mask.flags.writeable = False
        if len(_FOCUS_MASK_CACHE) >= 16:
            _FOCUS_MASK_CACHE.clear()
        _FOCUS_MASK_CACHE[key] = mask
    return mask


def measure_focus(
    image: np.ndarray,
    high_freq_threshold: float = 0.3,
    focus_threshold: float = 0.15,
    *,
    downsample_max_dim: int | None = None,
) -> FocusMeasure:
    array = to_float32(image)
    if float(np.max(array)) == 0.0:
        raise WebcamUpscaleError("ZERO_IMAGE", "Focus cannot be measured on an empty image")

    # [C_PO/fix 2026-06-07] Optional ≤downsample_max_dim downscale for the stream
    # focus-revert guard. The focus score is a relative high-freq-energy ratio used
    # comparatively (before vs after deblur), so a low-res proxy preserves the
    # comparison at a fraction of the full-frame to_gray + cv2.dft cost. Downscale the
    # RGB array *before* to_gray so the colour conversion is cheap too. Default None =
    # full-res, bit-identical to the numpy DFT reference (test_restoration_perf).
    if downsample_max_dim is not None:
        longest = max(array.shape[0], array.shape[1])
        if longest > downsample_max_dim:
            scale = downsample_max_dim / longest
            array = cv2.resize(
                array,
                (max(1, round(array.shape[1] * scale)), max(1, round(array.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )

    # [C_PO] cv2.dft magnitude is ~2× faster than np.abs(np.fft.fft2(...)) and
    # numerically identical for this energy ratio. measure_focus runs twice per
    # restore_image (before/after), so it is on the stream hot path.
    gray = np.ascontiguousarray(to_gray(array), dtype=np.float32)
    dft = cv2.dft(gray, flags=cv2.DFT_COMPLEX_OUTPUT)
    magnitude = np.fft.fftshift(cv2.magnitude(dft[..., 0], dft[..., 1]))
    energy = magnitude ** 2
    total_energy = float(np.sum(energy))

    high_mask = _high_freq_mask(gray.shape[0], gray.shape[1], high_freq_threshold)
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


# [C_PO] Wiener restoration filter H = conj(K)/(|K|² + 1/snr) depends only on the
# kernel, image shape and SNR — not on pixel content. In a stream the kernel/shape/snr
# are stable frame-to-frame, so cache H once and reuse it. Stored cv2-packed (H,W,2)
# float32 for use with cv2.dft/mulSpectrums, which is ~5× faster than numpy.fft here.
_WIENER_FILTER_CACHE: dict[tuple, np.ndarray] = {}


def _wiener_filter_packed(kernel: np.ndarray, shape: tuple[int, int], snr_db: float) -> np.ndarray:
    key = (kernel.tobytes(), shape, round(float(snr_db), 6))
    packed = _WIENER_FILTER_CACHE.get(key)
    if packed is None:
        snr_linear = 10 ** (snr_db / 10.0)
        padded_kernel = _pad_kernel(kernel, shape)
        kernel_fft = np.fft.fft2(padded_kernel)
        denominator = np.abs(kernel_fft) ** 2 + (1.0 / snr_linear)
        h = (np.conj(kernel_fft) / denominator).astype(np.complex64)
        packed = np.ascontiguousarray(np.dstack([h.real, h.imag]), dtype=np.float32)
        if len(_WIENER_FILTER_CACHE) >= 8:
            _WIENER_FILTER_CACHE.clear()
        _WIENER_FILTER_CACHE[key] = packed
    return packed


# [SP_PO_02_02] Wiener's per-channel dft → mulSpectrums → idft chain runs on the stage
# backend (UMat when planned); the cached packed filter is uploaded once. The [...,0]
# real-part slice happens on host after readback (UMat has no fancy indexing).
def _wiener_deblur(
    image: np.ndarray, kernel: np.ndarray, snr_db: float, ops: StageOps | None = None
) -> np.ndarray:
    ops = ops or StageOps()
    # [fix 2026-06-07] restore_image already normalised to float32 in [0,1] and the
    # output is clipped below, so re-running to_float32 here only burns a redundant
    # full-plane clip-copy each frame. Accept the float32 luma directly.
    array = image if image.dtype == np.float32 else to_float32(image)
    filt = _wiener_filter_packed(kernel, array.shape[:2], snr_db)
    filt_d = ops.to_device(filt)
    restored_channels = []

    for channel in range(array.shape[2]):
        chan = np.ascontiguousarray(array[..., channel], dtype=np.float32)
        spectrum = ops.dft(ops.to_device(chan), cv2.DFT_COMPLEX_OUTPUT)
        product = ops.mul_spectrums(spectrum, filt_d, 0)
        restored = ops.to_host(ops.idft(product, cv2.DFT_SCALE))[..., 0]
        restored_channels.append(restored)

    return clip_image(np.stack(restored_channels, axis=-1))


# [C_PO] Richardson-Lucy runs the SAME two convolutions (with the PSF and its mirror)
# every iteration. scipy.signal.fftconvolve re-transforms the kernel on every call, so an
# N-iteration run pays 2N kernel FFTs that never change. Precompute both kernel spectra
# once at a fixed fft size and reuse them across all iterations (the image spectrum still
# changes each iteration). Numerically equivalent to fftconvolve(mode="same") to ~1e-6.
def _make_rl_convolver(kernel: np.ndarray, image_shape: tuple[int, int]):
    kh, kw = kernel.shape
    full = (image_shape[0] + kh - 1, image_shape[1] + kw - 1)
    fshape = [_fast_len(int(d)) for d in full]
    full_slice = (slice(0, full[0]), slice(0, full[1]))
    kernel_fft = _rfft2(kernel, fshape)
    mirror_fft = _rfft2(np.flip(kernel), fshape)
    sy, sx = (kh - 1) // 2, (kw - 1) // 2
    h, w = image_shape

    def convolve(arr: np.ndarray, mirror: bool = False) -> np.ndarray:
        spectrum = _rfft2(arr, fshape) * (mirror_fft if mirror else kernel_fft)
        full_conv = _irfft2(spectrum, fshape)[full_slice]
        return np.ascontiguousarray(full_conv[sy:sy + h, sx:sx + w], dtype=np.float32)

    return convolve


# [C_DBL_03_01] §3.1.5 Adaptive auto-stop Richardson-Lucy (Khetkeeree 2020).
# Iterations are not fixed: each step is scored by the modified-Tikhonov error
#   e(k) = ½·‖g − p⊗f̂⁽ᵏ⁾‖²  +  α·‖(f̂⁽ᵏ⁾ − g) / g‖²
# (data fidelity + noise-amplification penalty). We stop as soon as e(k) rises and
# return the previous (minimum-error) estimate; max_iterations caps the worst case.
# Cost note: the forward blur p⊗f̂ needed for the data term is carried as `conv` into
# the next iteration's RL update, so scoring adds no extra kernel FFT — the loop runs
# the same two convolutions per iteration as the fixed-N version did (preserves C_PO).
def _richardson_lucy(image: np.ndarray, kernel: np.ndarray, max_iterations: int, alpha: float) -> np.ndarray:
    if image.ndim == 3:
        channels = [_richardson_lucy(image[..., idx], kernel, max_iterations, alpha) for idx in range(image.shape[2])]
        return np.stack(channels, axis=-1)

    convolve = _make_rl_convolver(kernel, image.shape)
    g_safe = np.maximum(image, 1e-3)  # noise-term denominator (stable on dark pixels)
    estimate = np.full_like(image, 0.5, dtype=np.float32)
    conv = convolve(estimate)  # p⊗f̂ for the current estimate; reused by RL update + error

    prev_estimate = estimate
    prev_error = float("inf")
    for _ in range(max_iterations):
        relative_blur = image / np.maximum(conv, 1e-6)
        estimate = estimate * convolve(relative_blur, mirror=True)
        if not np.isfinite(estimate).all() or float(np.max(estimate)) > 20.0:
            raise WebcamUpscaleError("DEBLUR_DIVERGED", "Richardson-Lucy deconvolution diverged")
        estimate = clip_image(estimate)
        conv = convolve(estimate)  # p⊗f̂⁽ᵏ⁾ — used for this step's error and next step's update
        data_term = 0.5 * float(np.sum((image - conv) ** 2))
        noise_term = alpha * float(np.sum(((estimate - image) / g_safe) ** 2))
        error = data_term + noise_term
        if error > prev_error:
            return prev_estimate  # minimum-error estimate (before the rise)
        prev_error = error
        prev_estimate = estimate
    return estimate


def _safe_blur(image: np.ndarray, sigma: float) -> np.ndarray:
    blurred = cv2.GaussianBlur(_as_float01(image), (0, 0), sigma)
    if blurred.ndim == 2 and image.ndim == 3:
        blurred = blurred[..., np.newaxis]
    return blurred


def _compat_neural_deblur(image: np.ndarray, method: DeblurMethod) -> np.ndarray:
    sharpen = 1.35 if method == DeblurMethod.NAFNET else 1.5
    array = _as_float01(image)
    blurred = _safe_blur(array, 1.1)
    return clip_image(array + sharpen * (array - blurred))


def _high_boost(image: np.ndarray, factor: float) -> np.ndarray:
    array = _as_float01(image)
    blurred = _safe_blur(array, 1.0)
    return clip_image(array + factor * (array - blurred))


def _homomorphic_filter(image: np.ndarray, gamma_l: float, gamma_h: float) -> np.ndarray:
    array = _as_float01(image)
    output = np.empty_like(array)
    height, width = array.shape[:2]
    filt = homomorphic_radial_filter(height, width, gamma_l, gamma_h)

    for channel in range(array.shape[2]):
        logged = np.log(array[..., channel] + 1e-6)
        spectrum = np.fft.fftshift(np.fft.fft2(logged))
        restored = np.fft.ifft2(np.fft.ifftshift(spectrum * filt))
        output[..., channel] = np.exp(np.real(restored)) - 1e-6
    return clip_image(output)


def _bandpass_filter(image: np.ndarray, low_cutoff: float, high_cutoff: float) -> np.ndarray:
    array = _as_float01(image)
    output = np.empty_like(array)
    height, width = array.shape[:2]
    band = bandpass_radial_mask(height, width, low_cutoff, high_cutoff)

    for channel in range(array.shape[2]):
        spectrum = np.fft.fftshift(np.fft.fft2(array[..., channel]))
        restored = np.fft.ifft2(np.fft.ifftshift(spectrum * (1.0 + band)))
        output[..., channel] = np.real(restored)
    return clip_image(output)


def _ensure_3d(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image[..., np.newaxis]
    return image


def _apply_deblur(luma: np.ndarray, config: RestorationConfig, psf_estimate: PSFEstimate | None, ops: StageOps | None = None) -> tuple[np.ndarray, PSFEstimate | None]:
    work = _ensure_3d(luma)
    if config.deblur_method == DeblurMethod.WIENER:
        if psf_estimate is None:
            raise WebcamUpscaleError("PSF_REQUIRED", "Wiener deblur requires PSF")
        return _ensure_3d(_wiener_deblur(work, psf_estimate.kernel, config.wiener_snr, ops)), psf_estimate
    if config.deblur_method == DeblurMethod.RICHARDSON_LUCY:
        if psf_estimate is None:
            raise WebcamUpscaleError("PSF_REQUIRED", "Richardson-Lucy deblur requires PSF")
        # R-L uses the scipy (pocketfft) backend, not cv2 → stays on CPU (no UMat path).
        return _ensure_3d(_richardson_lucy(work, psf_estimate.kernel, config.rl_max_iterations, config.rl_alpha)), psf_estimate
    if config.deblur_method == DeblurMethod.BLIND:
        psf_estimate = estimate_psf(work, PSFEstimationMethod.FFT_AUTO, config.psf_kernel_size)
        return _ensure_3d(_wiener_deblur(work, psf_estimate.kernel, config.wiener_snr, ops)), psf_estimate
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
    *,
    ops: StageOps | None = None,
) -> RestorationResult:
    if config.device.value == "GPU" and not available_gpu():
        raise WebcamUpscaleError("GPU_UNAVAILABLE", "GPU inference is unavailable")

    start = time.perf_counter()
    # [C_PO_03_01_09] Stream input is already normalized float32 → skip the clip-copy.
    # The revert path may return `array` itself; clip_image() below still produces a
    # fresh output array, so the caller's input is never aliased by the result.
    array = _as_float01(image)
    # [C_PO/fix 2026-06-07] The before/after focus comparison only needs a relative
    # sharpness measure, so run it on a ≤256px proxy — this is the dominant deblur cost
    # at full res (full-frame to_gray + cv2.dft ×2). Both sides use the same downscale,
    # so the revert decision is preserved.
    focus_before = measure_focus(array, downsample_max_dim=_FOCUS_GUARD_MAX_DIM)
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
        luma, psf_estimate = _apply_deblur(luma, config, psf_estimate, ops)

    if config.fft_enhance != FFTEnhanceMethod.NONE:
        luma = _apply_fft(luma, config)

    if is_color and chroma is not None:
        luma_2d = clip_image(luma)
        if luma_2d.ndim == 3:
            luma_2d = luma_2d[..., 0]
        # [C_PO_03_01_09] cv2.merge instead of dstack + a redundant astype copy
        # (all channels are already float32) — same assembly, fewer full-frame passes.
        result = cv2.cvtColor(
            cv2.merge([luma_2d, chroma[..., 0], chroma[..., 1]]),
            cv2.COLOR_YCrCb2RGB,
        )
    else:
        result = luma

    focus_after = measure_focus(result, downsample_max_dim=_FOCUS_GUARD_MAX_DIM)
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
