# Implementation Plan: FFT Filters — Post-Upscale Frequency Domain Enhancement  {#PL_FFT}

> **Code:** PL_FFT
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from PL_WUS)
>
> **Concept:** [C_FFT](./fft_filter.concept.md)
> **Specification:** [SP_FFT](./fft_filter.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
>
> Пост-апскейл FFT-фільтрація HR-зображення для підвищення контрасту та деталізації

## Goal

Реалізувати окремий модуль пост-апскейл FFT-фільтрації, що працює на HR-зображенні
після upscale (етап [7]). Модуль підтримує три методи частотної фільтрації: HIGH_BOOST,
HOMOMORPHIC, BANDPASS. Обробка виконується на luma-каналі (Y) для уникнення
хроматичних артефактів.

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| FFT | NumPy FFT (`numpy.fft`) + SciPy (`scipy.fft`, `scipy.signal`) | Зрілі, оптимізовані реалізації |
| Image processing | OpenCV (cv2) + NumPy | De-facto стандарт для CV, конвертація кольорових просторів |
| Language | Python 3.11+ | Стандарт для CV/ML |

## Progress

- [x] Phase 1 — Post-upscale FFT Filter module

## Phases

### Phase 1 — Post-upscale FFT Filter module (`fft_filter.py`) [TODO]

**Depends on:** Phase 13 (PL_WUS — flexible pipeline)
**Implements:** [SP_FFT_02_01](./fft_filter.sp.md#SP_FFT_02_01) ApplyFFTFilter

What to implement:
| Contract | Module | Key dependencies |
|----------|--------|-----------------|
| ApplyFFTFilter | fft_filter.py | numpy.fft, cv2 (color conversion) |

Notes:
- Extract FFT filtering logic from existing `restoration.py` into separate module
- Luma-only processing (Y channel in YCrCb)
- Three methods: HIGH_BOOST, HOMOMORPHIC, BANDPASS
- Works on HR image (after upscale), not LR input
- Reuse existing FFT functions from restoration.py (import, don't duplicate)

## Implementation Notes

Implementation module: `src/webcam_upscale/fft_filter.py`

Key considerations:
- FFT-фільтрація логічно відокремлена від DeBlur (restoration.py) — це пост-апскейл етап
- Допоміжні FFT-функції (PSF estimation, focus measure) залишаються в restoration.py — вони належать до DeBlur [5]
- Модуль може імпортувати спільні FFT-утиліти з restoration.py, але не дублювати їх
- Обробка luma-only: конвертація RGB → YCrCb, фільтрація Y, зворотна конвертація

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
