"""Benchmark: Richardson-Lucy warm-start from the previous frame's estimate.

Context — [C_PO_03_01_10] proposed (2026-06-10, unmeasured) warm-starting
`_richardson_lucy` with the previous frame's deblurred output on a static scene,
expecting the adaptive auto-stop ([C_DBL] §3.1.5) to converge in 1–3 iterations
instead of ~10 (~3–5× hoped). Gate per PL_PO 6e / DEC_05 precedent: measured
speedup >= 2x on a simulated static stream, else the item is closed with the
result recorded.

Measured verdict (2026-07-10, this harness, 640×480 luma, PSF 15×15 σ=2.0) — **gate FAILED**
(no robust ≥2×; the single case that grazes 2× carries disqualifying drift):

  - realistic stream input (blurred base + EMA-residual noise 0.001): flat start
    already auto-stops after ~3 iterations → warm start saves ~1 iteration = 1.39×;
  - the one case at the threshold (in-focus base, noise 0.001 — the likely source
    of the "~10 iterations" observation): 2.02×, but max|warm−flat| = 0.70 on [0,1];
  - noisier regimes (0.003–0.01): warm start **regresses in 3 of 4 configs**
    (0.12×–0.34×, iterations grow to the 50-cap; the fourth — in-focus base,
    noise 0.003 — gains 1.4×, still < gate) and drift reaches 0.92 — the
    auto-stop error is measured against the *current observation*, so an
    already sharpened initial estimate does not satisfy it sooner; it iterates
    longer and accumulates over-sharpening. The concept's "drift is controlled
    by the existing error criterion" assumption is refuted by measurement.

Conclusion: the residual win belongs to the separate §3.1.10 item **deblur
full-skip** (return the cached output when the deblur input is ~unchanged),
which saves 100% of the stage on converged static frames without touching the
R-L iteration dynamics.

Run standalone:
    python tests/benchmark_rl_warmstart.py
    python tests/benchmark_rl_warmstart.py --frames 30 --noise 0.003

The module is import-safe (no work at import) so a thin pytest can reuse
`rl_instrumented` / `make_stream` without paying the timing cost.
"""

from __future__ import annotations

import argparse
import time

import cv2
import numpy as np

from webcam_upscale.restoration import _gaussian_kernel, _make_rl_convolver
from webcam_upscale.utils import clip_image


def rl_instrumented(
    image: np.ndarray,
    kernel: np.ndarray,
    max_iterations: int,
    alpha: float,
    initial: np.ndarray | None = None,
) -> tuple[np.ndarray, int]:
    """Copy of `_richardson_lucy` (restoration.py) + iteration counter + optional
    warm-start initial estimate. Kept in sync manually — this is a measurement
    harness for a *rejected* proposal, not production code.

    Known deliberate divergence: the production divergence guard
    (`isfinite`/`max>20` -> DEBLUR_DIVERGED, restoration.py) is omitted.
    Verified non-firing on every benchmark case (max pre-clip estimate ~1.14,
    all finite) and its cost is symmetric across flat/warm, so timings are
    unaffected (2026-07-10 review)."""
    convolve = _make_rl_convolver(kernel, image.shape)
    g_safe = np.maximum(image, 1e-3)
    estimate = (
        np.full_like(image, 0.5, dtype=np.float32)
        if initial is None
        else initial.astype(np.float32, copy=True)
    )
    conv = convolve(estimate)
    prev_estimate = estimate
    prev_error = float("inf")
    iters = 0
    for _ in range(max_iterations):
        relative_blur = image / np.maximum(conv, 1e-6)
        estimate = estimate * convolve(relative_blur, mirror=True)
        estimate = clip_image(estimate)
        conv = convolve(estimate)
        error = 0.5 * float(np.sum((image - conv) ** 2)) + alpha * float(
            np.sum(((estimate - image) / g_safe) ** 2)
        )
        iters += 1
        if error > prev_error:
            return prev_estimate, iters
        prev_error = error
        prev_estimate = estimate
    return estimate, iters


def make_stream(
    base_luma: np.ndarray, noise_sigma: float, n_frames: int, seed: int = 11
) -> list[np.ndarray]:
    """Static-scene stream: one base luma + per-frame Gaussian noise (the residual
    left on the EMA-accumulated frame that feeds the deblur stage)."""
    rng = np.random.default_rng(seed)
    return [
        clip_image(base_luma + rng.normal(0.0, noise_sigma, base_luma.shape).astype(np.float32))
        for _ in range(n_frames)
    ]


def _real_base_luma(width: int, height: int) -> np.ndarray:
    bgr = cv2.imread("test/data/frame_00.png")
    if bgr is None:
        raise FileNotFoundError("test/data/frame_00.png (run from the project root)")
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    luma = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)[..., 0]
    return cv2.resize(luma, (width, height), interpolation=cv2.INTER_AREA)


def run_case(
    name: str,
    frames: list[np.ndarray],
    kernel: np.ndarray,
    alpha: float,
    steady_from: int = 5,
) -> None:
    rl_instrumented(frames[0], kernel, 50, alpha)  # FFT warm-up, not measured

    flat_t: list[float] = []
    flat_it: list[int] = []
    flat_out: list[np.ndarray] = []
    for frame in frames:
        t0 = time.perf_counter()
        out, iters = rl_instrumented(frame, kernel, 50, alpha)
        flat_t.append(time.perf_counter() - t0)
        flat_it.append(iters)
        flat_out.append(out)

    warm_t: list[float] = []
    warm_it: list[int] = []
    warm_out: list[np.ndarray] = []
    prev: np.ndarray | None = None
    for frame in frames:
        t0 = time.perf_counter()
        out, iters = rl_instrumented(frame, kernel, 50, alpha, initial=prev)
        warm_t.append(time.perf_counter() - t0)
        warm_it.append(iters)
        warm_out.append(out)
        prev = out

    ss = slice(steady_from, None)
    flat_ms = 1000 * float(np.mean(flat_t[ss]))
    warm_ms = 1000 * float(np.mean(warm_t[ss]))
    drift = float(np.max([np.abs(a - b).max() for a, b in zip(flat_out[ss], warm_out[ss])]))
    print(
        f"{name:42s} flat {np.mean(flat_it[ss]):5.1f} it {flat_ms:7.1f} ms | "
        f"warm {np.mean(warm_it[ss]):5.1f} it {warm_ms:7.1f} ms | "
        f"{flat_ms / warm_ms:4.2f}x | max|warm-flat|={drift:.4f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--frames", type=int, default=30)
    parser.add_argument("--noise", type=float, default=None, help="single sigma; default sweeps")
    args = parser.parse_args()

    base = _real_base_luma(640, 480)
    kernel = _gaussian_kernel(15, 2.0)
    conv = _make_rl_convolver(kernel, base.shape)
    blurred = clip_image(conv(base))

    noises = [args.noise] if args.noise is not None else [0.001, 0.003, 0.01]
    print(f"{'case (640x480 luma, PSF 15x15 s=2.0, a=4.0)':42s} "
          f"{'flat-start':>24s} | {'warm-start':>24s} | gain | drift")
    for noise in noises:
        run_case(f"blurred base   noise={noise}", make_stream(blurred, noise, args.frames), kernel, 4.0)
        run_case(f"in-focus base  noise={noise}", make_stream(base, noise, args.frames), kernel, 4.0)


if __name__ == "__main__":
    main()
