# Implementation Plan: Відновлення зображення (DeBlur)  {#PL_DBL}

> **Code:** PL_DBL
> **Status:** in-progress
> **Created:** 2026-05-22
> **Updated:** 2026-06-01 (v1.1 — adaptive auto-stop RL phase reopened)
>
> **Concept:** [C_DBL](./deblur.concept.md)
> **Specification:** [SP_DBL](./deblur.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
>
> Імплементація етапу [5] відновлення зображення: деконволюція (Wiener,
> Richardson-Lucy, Blind, Neural), оцінка PSF та оцінка різкості.

## Goal

Реалізувати модуль `restoration.py` з повним набором функцій відновлення
зображення: оцінка різкості (MeasureFocus), оцінка PSF (EstimatePSF),
та відновлення через деконволюцію та/або FFT-підсилення (RestoreImage).

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| FFT | NumPy FFT (`numpy.fft`) + SciPy (`scipy.fft`, `scipy.signal`) | Зрілі, оптимізовані реалізації |
| Deconvolution — RL | Власний FFT-цикл (`scipy.fft`, кешоване ядро) | Потрібен per-iteration доступ для авто-зупинки (C_DBL §3.1.5) + оптимізація C_PO; skimage RL не дає per-iteration хука. Див. [C_DBL_DEC_04](./deblur.concept.md#C_DBL_DEC_04) |
| Deconvolution — Wiener / Blind | `scipy`, `skimage.restoration.unsupervised_wiener` | Wiener у частотній області; blind — готова реалізація skimage |
| Neural DeBlur | NAFNet, Restormer (PyTorch) | State-of-the-art pretrained deblur моделі |
| Image processing | OpenCV (cv2) + NumPy | De-facto стандарт для CV |

## Progress

- [x] Phase 4 — Image restoration (restoration.py)
- [x] Phase 5 — Adaptive auto-stop Richardson-Lucy (Khetkeeree 2020) — code + functional tests done; review/verify pending

## Phases

### Phase 4 — Image restoration (`restoration.py`) [TODO]

> Origin: [PL_WUS Phase 4](./webcam_upscale.plan.md#PL_WUS)

**Depends on:** Phase 1 (PL_WUS)
**Implements:** [SP_DBL_02_01](./deblur.sp.md#SP_DBL_02_01) MeasureFocus, [SP_DBL_02_02](./deblur.sp.md#SP_DBL_02_02) EstimatePSF, [SP_DBL_02_03](./deblur.sp.md#SP_DBL_02_03) RestoreImage

What to implement:
| Function | Approach | Key dependency |
|----------|----------|---------------|
| measure_focus | FFT spectrum energy ratio | numpy.fft |
| estimate_psf | Gaussian/Disk kernel or FFT spectral analysis | numpy, scipy |
| restore_image | Orchestrates deblur + FFT enhance | All below |
| _wiener_deblur | Frequency-domain Wiener filter | numpy.fft, scipy.signal |
| _richardson_lucy | Iterative RL deconvolution | skimage.restoration.richardson_lucy |
| _blind_deconvolution | Joint PSF+image estimation | skimage.restoration.unsupervised_wiener |
| _neural_deblur | NAFNet / Restormer inference | PyTorch |
| _high_boost | Spatial high-pass amplification | cv2.GaussianBlur |
| _homomorphic_filter | Log → FFT → filter → IFFT → exp | numpy.fft |
| _bandpass_filter | FFT → band mask → IFFT | numpy.fft |

Pseudocode sketch:

    def measure_focus(image: np.ndarray, threshold: float = 0.3) -> FocusMeasure:
        gray = to_gray(image)
        spectrum = np.fft.fft2(gray)
        magnitude = np.abs(np.fft.fftshift(spectrum))
        # Energy ratio: high freq / total
        ...

    def estimate_psf(image, method, kernel_size, sigma, radius) -> PSFEstimate:
        if method == GAUSSIAN:
            kernel = cv2.getGaussianKernel(kernel_size, sigma)
            kernel = kernel @ kernel.T
        elif method == DISK:
            kernel = disk_kernel(kernel_size, radius)
        elif method == FFT_AUTO:
            # Analyze spectral falloff to identify blur type
            ...

    def restore_image(image, config, psf) -> RestorationResult:
        focus_before = measure_focus(image)
        result = image.copy()

        # Step 1: DeBlur
        if config.deblur_method == WIENER:
            result = wiener_deblur(result, psf.kernel, config.wiener_snr)
        elif config.deblur_method == RICHARDSON_LUCY:
            result = richardson_lucy(result, psf.kernel, config.rl_iterations)
        ...

        # Step 2: FFT enhancement
        if config.fft_enhance == HIGH_BOOST:
            result = high_boost(result, config.high_boost_factor)
        ...

        focus_after = measure_focus(result)
        ...

Notes:
- Wiener filter: реалізація через numpy.fft — `H_conj / (|H|^2 + 1/SNR)`
- Richardson-Lucy: **власний FFT-цикл** (`_richardson_lucy` + `_make_rl_convolver`), НЕ `skimage.restoration.richardson_lucy` — потрібен per-iteration доступ для авто-зупинки + збереження C_PO-оптимізації (FFT ядра один раз). skimage лишається лише як reference-еталон у тестах. Див. [C_DBL_DEC_04](./deblur.concept.md#C_DBL_DEC_04).
- Blind deconvolution: `skimage.restoration.unsupervised_wiener`
- Neural deblur (NAFNet/Restormer): завантаження pretrained weights, PyTorch inference
- Homomorphic filter: log → FFT → Butterworth-like filter → IFFT → exp
- Всі результати clip до [0.0, 1.0]

### Phase 5 — Adaptive auto-stop Richardson-Lucy [DONE — review/verify pending]

**Depends on:** Phase 4 (existing `_richardson_lucy` + `_make_rl_convolver`)
**Implements:** [SP_DBL_01_01](./deblur.sp.md#SP_DBL_01_01) RestorationConfig (rl_max_iterations, rl_alpha), [SP_DBL_02_03](./deblur.sp.md#SP_DBL_02_03) RestoreImage RL branch; realises [C_DBL §3.1.5](./deblur.concept.md#C_DBL_03)

What to implement:
| Change | Location | Note |
|--------|----------|------|
| Drop `rl_iterations`; add `rl_max_iterations` (def 50), `rl_alpha` (def 4.0) | `models.py` RestorationConfig | Breaking; research project — no compat shim |
| Auto-stop loop in RL | `restoration.py:_richardson_lucy` | Compute `e(k)=½‖g−p⊗f̂‖²+α‖(f̂−g)/g‖²`; stop on rise, return prev; cap at max_iters. Reuse existing `convolve()` (no extra kernel FFT — forward blur is already computed each iter) |
| Wire new fields through call sites | `pipeline.py`, `streaming.py`, `_apply_deblur` | Replace `config.rl_iterations` reads |
| UI: replace RL iterations field with max-iterations + alpha (advanced) | `static/` + `/api/ui/state` schema | Conditional on RICHARDSON_LUCY |
| Tests | `tests/` | Auto-stop ≤ cap; monotone-decreasing error hits cap cleanly; returns the pre-rise minimum; inexact-PSF still converges |
| Reference test | `tests/` | At fixed N (auto-stop disabled / cap reached before rise), custom `_richardson_lucy` matches `skimage.restoration.richardson_lucy(image, psf, num_iter=N)` to ~1e-6 — guards the custom loop's correctness (see [C_DBL_DEC_04](./deblur.concept.md#C_DBL_DEC_04)) |

Implementation notes:
- The forward blur `p⊗f̂` for the data term is the SAME `convolve(estimate)` already
  computed at the top of each iteration — cache it, do not recompute (keeps the C_PO
  optimization intact; auto-stop adds only the cheap norm reductions per iteration).
- `g` = the luma input to RL (post luma-chroma split), used both as the RL target and
  as the noise-term denominator (`MAX(g, EPS)`).
- Keep the existing `DEBLUR_DIVERGED` guard inside the loop.
- PoC reference (throwaway, not production): `/tmp/rl_autostop_poc.py`, `/tmp/rl_autostop_synth.py`.

## Implementation Notes

- Luma-chroma separation (v1.7): деконволюція виконується лише на Y каналі в YCrCb просторі.
  Cr та Cb залишаються незмінними та об'єднуються назад з відновленим Y.
- Legacy FFT fields в RestorationConfig збережені для legacy PipelineMode. У flexible stages
  mode FFT-фільтрація обробляється окремим етапом [7] (ApplyFFTFilter).
- Model caching: нейромережеві моделі завантажуються один раз, кешуються в пам'яті.
- Device handling: автодетект GPU, fallback на CPU.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
| 2026-06-01 | v1.1 — Reopened (status completed→in-progress); added Phase 5 Adaptive auto-stop Richardson-Lucy (C_DBL §3.1.5 / SP_DBL v1.2) |
| 2026-06-01 | v1.1a — Tech decisions + notes corrected: RL uses custom FFT loop, NOT skimage (C_DBL_DEC_04); added skimage reference-test item to Phase 5 |
