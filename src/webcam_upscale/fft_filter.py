"""[SP_WUS_02_14] ApplyFFTFilter — post-upscale FFT filtering stage [7].

[PL_PO Phase 6f] The luma helpers are written in the umat_ops vocabulary so one body
serves three backends: CPU (StageOps — cv2.dft replaces np.fft, a Level-0-style ~5-10x
win on its own), per-stage UMAT, and the resident chain (the executor calls the helpers
with device-resident luma). The radial filters are content-independent: they are built
once per (shape, params) with the fftshift FOLDED INTO the cached filter
(spec_shifted * filt == spec * ifftshift(filt)), packed as 2-channel complex for
cv2.mulSpectrums. Numerics: cv2.dft float32 vs the previous np.fft complex128 path —
<=1e-3 (SP_PO_DEC_01 FFT tolerance; measured ~1e-6).
"""

from __future__ import annotations

import time
from functools import lru_cache
from typing import Any

import cv2
import numpy as np

from .models import FFTFilterConfig, FFTFilterMethod, FFTFilterResult
from .restoration import bandpass_radial_mask, homomorphic_radial_filter
from .umat_ops import StageOps
from .utils import clip_image, to_float32


# [C_PO_03_01_09] [hotpath-shape-derived-cache] Shift-folded packed-complex filters,
# cached by shape+params. Imag plane is zero: mulSpectrums((a,b),(f,0)) == (af, bf).
@lru_cache(maxsize=4)
def _homomorphic_packed(height: int, width: int, gamma_l: float, gamma_h: float) -> np.ndarray:
    filt = np.fft.ifftshift(homomorphic_radial_filter(height, width, gamma_l, gamma_h))
    filt32 = filt.astype(np.float32)
    return np.ascontiguousarray(np.dstack([filt32, np.zeros_like(filt32)]))


@lru_cache(maxsize=4)
def _bandpass_packed(height: int, width: int, low: float, high: float) -> np.ndarray:
    band = np.fft.ifftshift(1.0 + bandpass_radial_mask(height, width, low, high))
    band32 = band.astype(np.float32)
    return np.ascontiguousarray(np.dstack([band32, np.zeros_like(band32)]))


def _high_boost_luma(luma: Any, factor: float, ops: StageOps) -> Any:
    blurred = ops.gaussian_blur(luma, (0, 0), 1.0)
    # luma + factor*(luma - blurred) == (1+factor)*luma - factor*blurred
    return ops.add_weighted(luma, 1.0 + factor, blurred, -factor, 0.0)


def _filtered_spectrum(luma: Any, filt_d: Any, ops: StageOps) -> Any:
    spectrum = ops.dft(luma, cv2.DFT_COMPLEX_OUTPUT)
    product = ops.mul_spectrums(spectrum, filt_d, 0)
    return ops.split(ops.idft(product, cv2.DFT_SCALE))[0]


def _homomorphic_luma(
    luma: Any, height: int, width: int, gamma_l: float, gamma_h: float,
    ops: StageOps, filt_d: Any = None,
) -> Any:
    if filt_d is None:
        filt_d = ops.to_device(_homomorphic_packed(height, width, gamma_l, gamma_h))
    logged = ops.log(ops.add(luma, 1e-6))
    restored = _filtered_spectrum(logged, filt_d, ops)
    return ops.subtract(ops.exp(restored), 1e-6)


def _bandpass_luma(
    luma: Any, height: int, width: int, low: float, high: float,
    ops: StageOps, filt_d: Any = None,
) -> Any:
    if filt_d is None:
        filt_d = ops.to_device(_bandpass_packed(height, width, low, high))
    return _filtered_spectrum(luma, filt_d, ops)


def filter_luma(
    luma: Any, height: int, width: int, config: FFTFilterConfig,
    ops: StageOps, filt_d: Any = None,
) -> Any:
    """Backend-agnostic luma filter body — shared by apply_fft_filter (CPU) and the
    resident chain executor ([PL_PO Phase 6f]). Result is unclipped.

    `luma` MUST be a single-channel plane: the scalar cv2.add/subtract inside use a
    bare scalar, which fills only channel 0 of the implicit Scalar on multi-channel
    inputs (the clip01 trap — see umat_ops.clip01)."""
    if config.method == FFTFilterMethod.HIGH_BOOST:
        return _high_boost_luma(luma, config.high_boost_factor, ops)
    if config.method == FFTFilterMethod.HOMOMORPHIC:
        return _homomorphic_luma(
            luma, height, width, config.homomorphic_gamma_l, config.homomorphic_gamma_h,
            ops, filt_d,
        )
    if config.method == FFTFilterMethod.BANDPASS:
        return _bandpass_luma(
            luma, height, width, config.bandpass_low_cutoff, config.bandpass_high_cutoff,
            ops, filt_d,
        )
    return luma


def packed_filter_for(config: FFTFilterConfig, height: int, width: int) -> np.ndarray | None:
    """The cacheable packed-complex filter for a config, or None for non-spectral methods.
    The resident executor uploads this once into a persistent UMat slot."""
    if config.method == FFTFilterMethod.HOMOMORPHIC:
        return _homomorphic_packed(height, width, config.homomorphic_gamma_l, config.homomorphic_gamma_h)
    if config.method == FFTFilterMethod.BANDPASS:
        return _bandpass_packed(height, width, config.bandpass_low_cutoff, config.bandpass_high_cutoff)
    return None


def apply_fft_filter(
    image: np.ndarray,
    config: FFTFilterConfig,
) -> FFTFilterResult:
    """Apply FFT filter on luma channel, preserve chroma."""
    start = time.perf_counter()
    ops = StageOps()
    # [C_PO_03_01_09] Post-upscale input is already normalized float32 → skip the clip-copy.
    array = image if image.dtype == np.float32 else to_float32(image)

    if array.ndim == 2 or array.shape[2] == 1:
        luma = array if array.ndim == 2 else array[..., 0]
        chroma = None
    else:
        ycrcb = cv2.cvtColor(array, cv2.COLOR_RGB2YCrCb)
        luma = ycrcb[..., 0]
        chroma = ycrcb[..., 1:]

    h, w = luma.shape[:2]
    luma = np.asarray(
        filter_luma(np.ascontiguousarray(luma, dtype=np.float32), h, w, config, ops)
    )
    luma = np.clip(luma, 0.0, 1.0).astype(np.float32)

    if chroma is not None:
        # [C_PO_03_01_09] cv2.merge — same assembly as dstack, fewer passes/copies.
        merged = cv2.merge([luma, chroma[..., 0], chroma[..., 1]])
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
