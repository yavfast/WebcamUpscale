# Implementation Plan: Software Pre-Correction  {#PL_PCR}

> **Code:** PL_PCR
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from PL_WUS)
>
> **Concept:** [C_PCR](./pre_correction.concept.md)
> **Specification:** [SP_PCR](./pre_correction.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
>
> Реалізація програмної попередньої корекції зображення (gamma, WB, levels, exposure)

## Goal

Реалізувати модуль програмної попередньої корекції зображення, що нормалізує кадри
перед передачею в Motion Analyzer та Accumulator. Модуль виконує white balance,
exposure compensation, gamma correction та auto-levels у float32 просторі.

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Image processing | NumPy | float32 арифметика, percentile, гістограми |
| Color conversion | OpenCV (cv2) | Конвертація RGB ↔ grayscale для аналізу яскравості |
| Language | Python 3.11+ | Стандарт для CV/ML |

## Progress

- [x] Phase 1 — Software Pre-Correction module

## Phases

### Phase 1 — Software Pre-Correction module (`pre_correction.py`)

**Depends on:** Phase 13 (flexible pipeline stages)
**Implements:** [SP_PCR_02_01](./pre_correction.sp.md#SP_PCR_02_01) PreCorrectImage

What to implement:
| Contract | Module | Key dependencies |
|----------|--------|-----------------|
| PreCorrectImage | pre_correction.py | numpy, cv2 (color conversion) |

Notes:
- Processing order: white_balance → exposure_compensation → gamma_correction → auto_levels
- White balance: gray world assumption (mean per channel → normalize to gray mean)
- Gamma: auto-detect from histogram mean brightness (<0.4 → brighten, >0.7 → darken)
- Auto-levels: percentile-based clip + stretch
- Overcorrection warning: if >5% pixels clipped after correction
- All operations in float32 space

## Implementation Notes

**Implementation module:** `src/webcam_upscale/pre_correction.py`

Модуль реалізує контракт PreCorrectImage як окремий Python файл. Інтегрується
з піпелайном через RunPipeline на етапі [2], після захоплення кадру та перед
Motion Analyzer.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
