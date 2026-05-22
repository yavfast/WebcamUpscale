# Implementation Plan: Відновлення зображення (DeBlur)  {#PL_DBL}

> **Code:** PL_DBL
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from PL_WUS)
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
| Deconvolution | SciPy (`scipy.signal.wiener`), scikit-image (`skimage.restoration`) | Richardson-Lucy, Wiener — готові реалізації |
| Neural DeBlur | NAFNet, Restormer (PyTorch) | State-of-the-art pretrained deblur моделі |
| Image processing | OpenCV (cv2) + NumPy | De-facto стандарт для CV |

## Progress

- [x] Phase 4 — Image restoration (restoration.py)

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
- Richardson-Lucy: використати `skimage.restoration.richardson_lucy` (готова реалізація)
- Blind deconvolution: `skimage.restoration.unsupervised_wiener`
- Neural deblur (NAFNet/Restormer): завантаження pretrained weights, PyTorch inference
- Homomorphic filter: log → FFT → Butterworth-like filter → IFFT → exp
- Всі результати clip до [0.0, 1.0]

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
