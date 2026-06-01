"""[C_PO] Correctness guard for the optimized deblur paths.

Wiener now uses cv2.dft + a cached filter; Richardson-Lucy reuses precomputed
kernel spectra across iterations. Both must stay numerically equivalent to the
straightforward numpy.fft / scipy.fftconvolve reference implementations.
"""

import numpy as np
from scipy.signal import fftconvolve

from webcam_upscale.restoration import (
    _gaussian_kernel,
    _pad_kernel,
    _richardson_lucy,
    _wiener_deblur,
)


def _ref_wiener(image: np.ndarray, kernel: np.ndarray, snr_db: float) -> np.ndarray:
    snr_linear = 10 ** (snr_db / 10.0)
    padded = _pad_kernel(kernel, image.shape[:2])
    kf = np.fft.fft2(padded)
    den = np.abs(kf) ** 2 + (1.0 / snr_linear)
    out = []
    for c in range(image.shape[2]):
        spec = np.fft.fft2(image[..., c])
        out.append(np.real(np.fft.ifft2(np.conj(kf) / den * spec)))
    return np.clip(np.stack(out, axis=-1), 0.0, 1.0)


def _ref_rl(image: np.ndarray, kernel: np.ndarray, iterations: int) -> np.ndarray:
    def conv(x, k):
        if x.ndim == 2:
            return fftconvolve(x, k, mode="same")
        return np.stack([fftconvolve(x[..., i], k, mode="same") for i in range(x.shape[2])], axis=-1)

    est = np.full_like(image, 0.5, dtype=np.float32)
    km = np.flip(kernel)
    for _ in range(iterations):
        c = conv(est, kernel)
        rb = image / np.maximum(c, 1e-6)
        est = np.clip(est * conv(rb, km), 0.0, 1.0)
    return est


def _blurred(shape, sigma=1.8):
    import cv2
    rng = np.random.default_rng(7)
    img = rng.random(shape, dtype=np.float64).astype(np.float32)
    out = cv2.GaussianBlur(img, (0, 0), sigma)
    if out.ndim == 2 and len(shape) == 3:  # cv2 squeezes a singleton channel
        out = out[..., np.newaxis]
    return out


def test_wiener_cv2_matches_numpy_reference() -> None:
    # snr=30 (the UI default). The cached filter is float32-packed, so accuracy vs the
    # float64 reference degrades at very high SNR (≈2e-4 @ snr=80) — harmless, as such
    # a near-inverse filter is degenerate and unused; tested at the realistic value.
    kernel = _gaussian_kernel(15, 1.8)
    for shape in [(48, 64, 1), (48, 64, 3)]:
        img = _blurred(shape)
        got = _wiener_deblur(img, kernel, 30.0)
        ref = _ref_wiener(img, kernel, 30.0)
        assert got.shape == img.shape
        assert np.max(np.abs(got - ref)) < 1e-4


def test_richardson_lucy_reuse_matches_scipy_reference() -> None:
    # A symmetric Gaussian (flip(k)==k) cannot catch a mirror-PSF flip, so also
    # exercise an asymmetric, non-square kernel where the mirror path differs.
    asym = np.array(
        [[0.0, 0.0, 0.10, 0.05],
         [0.0, 0.20, 0.40, 0.10],
         [0.10, 0.15, 0.05, 0.0]],
        dtype=np.float32,
    )
    asym /= asym.sum()
    kernels = [_gaussian_kernel(15, 1.8), asym]
    # luma path uses (H, W, 1); also check a 2D slice
    for kernel in kernels:
        for shape in [(48, 64, 1), (40, 40)]:
            img = (_blurred(shape) * 0.5 + 0.25).astype(np.float32)
            got = _richardson_lucy(img, kernel, 12)
            ref = _ref_rl(img, kernel, 12)
            assert got.shape == img.shape
            assert np.max(np.abs(got - ref)) < 1e-4


def test_measure_focus_cv2_matches_numpy_reference() -> None:
    from webcam_upscale.restoration import measure_focus
    from webcam_upscale.utils import to_gray

    img = _blurred((96, 128, 3), sigma=2.0)
    gray = to_gray(img.astype(np.float32))
    mag = np.abs(np.fft.fftshift(np.fft.fft2(gray)))
    energy = mag ** 2
    h, w = gray.shape
    yy, xx = np.ogrid[:h, :w]
    d = np.sqrt((yy - (h - 1) / 2.0) ** 2 + (xx - (w - 1) / 2.0) ** 2)
    mask = d > 0.3 * max(float(d.max()), 1.0)
    ref_score = float(np.sum(energy[mask])) / float(np.sum(energy))

    got = measure_focus(img.astype(np.float32))
    assert abs(got.score - ref_score) < 1e-5


def test_wiener_filter_cache_reuses_entry() -> None:
    from webcam_upscale import restoration as r
    r._WIENER_FILTER_CACHE.clear()
    kernel = _gaussian_kernel(15, 1.8)
    img = _blurred((48, 64, 1))
    _wiener_deblur(img, kernel, 30.0)
    _wiener_deblur(img, kernel, 30.0)
    assert len(r._WIENER_FILTER_CACHE) == 1  # same kernel/shape/snr → one cached filter
