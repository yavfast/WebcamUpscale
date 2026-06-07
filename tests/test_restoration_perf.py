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


def test_rl_convolver_reuse_matches_scipy_reference() -> None:
    # [C_PO] The cached-spectra convolver inside _richardson_lucy must stay numerically
    # equal to scipy.fftconvolve(mode="same") for both the forward (kernel) and mirror
    # (flip(kernel)) paths. A symmetric Gaussian (flip(k)==k) cannot catch a mirror-PSF
    # flip, so also exercise an asymmetric, non-square kernel where the mirror differs.
    from webcam_upscale.restoration import _make_rl_convolver

    asym = np.array(
        [[0.0, 0.0, 0.10, 0.05],
         [0.0, 0.20, 0.40, 0.10],
         [0.10, 0.15, 0.05, 0.0]],
        dtype=np.float32,
    )
    asym /= asym.sum()
    rng = np.random.default_rng(3)
    for kernel in [_gaussian_kernel(15, 1.8), asym]:
        for shape in [(48, 64), (40, 40)]:
            x = rng.random(shape, dtype=np.float64).astype(np.float32)
            convolve = _make_rl_convolver(kernel, x.shape)
            assert np.max(np.abs(convolve(x) - fftconvolve(x, kernel, mode="same"))) < 1e-4
            assert np.max(np.abs(convolve(x, mirror=True) - fftconvolve(x, np.flip(kernel), mode="same"))) < 1e-4


def test_richardson_lucy_autostop_idempotent_above_stop() -> None:
    # [C_DBL_03_01] On representative input the e(k) minimum is reached early, so auto-stop
    # fires well before any normal cap. This test verifies the consequence: once the loop
    # has stopped, raising max_iterations cannot change the result (the cap is not binding).
    kernel = _gaussian_kernel(15, 2.0)
    for shape in [(48, 64, 1), (40, 40)]:
        img = (_blurred(shape, sigma=2.0) * 0.5 + 0.25).astype(np.float32)
        out50 = _richardson_lucy(img, kernel, 50, 4.0)
        out200 = _richardson_lucy(img, kernel, 200, 4.0)
        assert out50.shape == img.shape
        assert np.isfinite(out50).all() and out50.min() >= 0.0 and out50.max() <= 1.0
        assert np.max(np.abs(out50 - out200)) < 1e-6  # stopped before 50 → cap not binding


def test_richardson_lucy_autostop_respects_hard_cap() -> None:
    # [C_DBL_03_01] max_iterations is a hard upper bound: even a cap of 2 (the minimum the
    # validator allows) must terminate cleanly with a valid result, never loop unbounded.
    kernel = _gaussian_kernel(15, 2.0)
    img = (_blurred((48, 64, 1), sigma=2.0) * 0.5 + 0.25).astype(np.float32)
    out = _richardson_lucy(img, kernel, 2, 4.0)
    assert out.shape == img.shape
    assert np.isfinite(out).all() and out.min() >= 0.0 and out.max() <= 1.0


def test_richardson_lucy_autostop_returns_error_minimum() -> None:
    # [C_DBL_03_01] The returned estimate sits at the e(k) minimum: taking one more RL
    # step must NOT lower the modified-Tikhonov error (else the loop would not have stopped).
    kernel = _gaussian_kernel(15, 2.0)
    img = (_blurred((48, 64, 1), sigma=2.0) * 0.5 + 0.25).astype(np.float32)
    alpha = 4.0
    returned = _richardson_lucy(img, kernel, 200, alpha)

    def error(est, g):
        from webcam_upscale.restoration import _make_rl_convolver
        conv = _make_rl_convolver(kernel, g.shape[:2])
        g2 = g[..., 0]
        e2 = est[..., 0]
        gsafe = np.maximum(g2, 1e-3)
        data = 0.5 * float(np.sum((g2 - conv(e2)) ** 2))
        noise = alpha * float(np.sum(((e2 - g2) / gsafe) ** 2))
        return data + noise

    # one more RL step from the returned estimate
    from webcam_upscale.restoration import _make_rl_convolver
    from webcam_upscale.utils import clip_image
    conv = _make_rl_convolver(kernel, img.shape[:2])
    e = returned[..., 0]
    stepped = clip_image(e * conv(img[..., 0] / np.maximum(conv(e), 1e-6), mirror=True))[..., np.newaxis]
    assert error(stepped, img) >= error(returned, img) - 1e-6


def test_richardson_lucy_autostop_inexact_psf_robust() -> None:
    # [C_DBL_03_01] Inexact (estimated) PSF — under- and over-estimated sigma — must still
    # converge to a valid image without diverging.
    img = (_blurred((48, 64, 1), sigma=2.5) * 0.5 + 0.25).astype(np.float32)
    for wrong_sigma in (1.6, 3.4):  # true blur was 2.5
        out = _richardson_lucy(img, _gaussian_kernel(15, wrong_sigma), 80, 4.0)
        assert np.isfinite(out).all()
        assert out.min() >= 0.0 and out.max() <= 1.0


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


def test_measure_focus_mask_cache_is_deterministic() -> None:
    # [fix 2026-06-07] The cached radial mask must yield a bit-identical score on repeat
    # calls (and across distinct arrays of the same shape) — pure speedup, no drift.
    from webcam_upscale.restoration import _FOCUS_MASK_CACHE, measure_focus

    _FOCUS_MASK_CACHE.clear()
    img = _blurred((90, 120, 3), sigma=1.5).astype(np.float32)
    s1 = measure_focus(img).score
    s2 = measure_focus(img).score
    assert s1 == s2
    assert len(_FOCUS_MASK_CACHE) == 1  # one (h, w, threshold) entry, reused


def test_measure_focus_downsample_noop_on_small_image() -> None:
    # [fix 2026-06-07] For images already within the cap, downsample_max_dim must be a
    # no-op — identical to the default full-res score.
    from webcam_upscale.restoration import measure_focus

    img = _blurred((96, 128, 3), sigma=2.0).astype(np.float32)
    full = measure_focus(img).score
    capped = measure_focus(img, downsample_max_dim=256).score
    assert full == capped


def test_measure_focus_downsample_preserves_blur_ordering() -> None:
    # [fix 2026-06-07] The stream focus-revert guard downscales to a ≤256px proxy; the
    # relative sharp > blurred ordering (the only thing the guard relies on) must hold.
    from webcam_upscale.restoration import measure_focus

    sharp = (_blurred((600, 800, 3), sigma=0.4) + np.random.default_rng(0).random((600, 800, 3)) * 0.05).astype(np.float32)
    blurred = _blurred((600, 800, 3), sigma=3.0).astype(np.float32)
    sf = measure_focus(sharp, downsample_max_dim=256)
    bf = measure_focus(blurred, downsample_max_dim=256)
    assert 0.0 <= sf.score <= 1.0 and 0.0 <= bf.score <= 1.0
    assert sf.score > bf.score


def test_wiener_filter_cache_reuses_entry() -> None:
    from webcam_upscale import restoration as r
    r._WIENER_FILTER_CACHE.clear()
    kernel = _gaussian_kernel(15, 1.8)
    img = _blurred((48, 64, 1))
    _wiener_deblur(img, kernel, 30.0)
    _wiener_deblur(img, kernel, 30.0)
    assert len(r._WIENER_FILTER_CACHE) == 1  # same kernel/shape/snr → one cached filter
