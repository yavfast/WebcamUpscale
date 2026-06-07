# Implementation Plan: Software Pre-Correction  {#PL_PCR}

> **Code:** PL_PCR
> **Status:** in-progress
> **Created:** 2026-05-22
> **Updated:** 2026-06-07 (v1.1 — Phase 2: bounded corrections + adaptive tone curve)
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
- [ ] Phase 2 — Bounded corrections + adaptive tone curve (anti-clipping)

## Phases

### Phase 2 — Bounded corrections + adaptive tone curve (`pre_correction.py`, `models.py`)

**Depends on:** Phase 1
**Implements:** [SP_PCR_02_01](./pre_correction.sp.md#SP_PCR_02_01) (revised pseudocode), [C_PCR_03_01b](./pre_correction.concept.md#C_PCR_03_01b), [C_PCR_DEC_01](./pre_correction.concept.md#C_PCR_DEC_01), [C_PCR_DEC_02](./pre_correction.concept.md#C_PCR_DEC_02)

What to implement:
| Item | Module | Notes |
|------|--------|-------|
| New config fields + validators | models.py | `tone_target`, `tone_strength`, `tone_compression`, `wb_strength`, `wb_gain_limit`, `levels_strength`, `levels_max_gain`, `levels_headroom`, `highlight_knee` |
| Adaptive tone curve | pre_correction.py | grounded `p=ln(t)/ln(m)`, damp+clamp, sine inverse-S amplitude `a=tone_compression·(p_dark+p_bright)`; apply to luma, scale chroma `T(L)/L` |
| WB log-damp + clamp + luma-preserve | pre_correction.py | `g^s`, clip to `[1/limit,limit]`, renorm to keep luma |
| Exposure inverse-exp shoulder | pre_correction.py | C¹ soft-knee, asymptotic to 1 |
| Soft auto-levels | pre_correction.py | headroom + gain cap + strength blend |
| UI knobs | static/index.html, static/app.js | sliders for the strength/target params |

Decisions:
- Root-cause fix: previous adaptive gamma branches were **inverted** (dark→darker). Grounded
  `γ=ln(t)/ln(m)` gets direction right by construction.
- All operators are contractions with fixed points {0,1} and bounded gain → no forced extremes.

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
| 2026-06-07 | v1.1 — Reopened (`completed`→`in-progress`); added Phase 2 — bounded corrections + adaptive tone curve (anti-clipping). Fixes inverted adaptive-gamma branches |
| 2026-06-07 | Phase 2 perf follow-up ([PL_PCR perf], task_20260607_pcr-perf): tone curve + exposure shoulder → integer LUT, auto-levels → fused affine in-place, overcorrection → subsample. ~2× faster (~40→~16 ms worst case), output ≤1/1024 of reference math |
