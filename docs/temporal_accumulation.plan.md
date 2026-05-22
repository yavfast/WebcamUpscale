# Implementation Plan: Temporal Accumulation  {#PL_TAC}

> **Code:** PL_TAC
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from PL_WUS)
>
> **Concept:** [C_TAC](./temporal_accumulation.concept.md)
> **Specification:** [SP_TAC](./temporal_accumulation.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
>
> Імплементація часового накопичення кадрів з підтримкою 4 стратегій та mask-aware обробки.

## Goal

Реалізувати модуль `accumulation.py`, який об'єднує N кадрів статичної сцени
для зменшення шуму (MEAN, MEDIAN, WEIGHTED) або підвищення просторової
роздільної здатності (SUBPIXEL з phase correlation та HR grid fusion).
Модуль підтримує mask-aware accumulation для кадрів з масками статичних
пікселів від Motion Analyzer.

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Pixel-wise operations | NumPy (`np.mean`, `np.median`, `np.average`) | Vectorized, швидкі |
| Phase correlation | `cv2.phaseCorrelate` | Субпіксельна точність (dx, dy) |
| Noise estimation (MAD) | `median(\|x - median(x)\|) / 0.6745` | Robust estimator, стійкий до викидів |
| HR grid fusion | Custom grid placement + Lanczos4 interpolation | Розміщення пікселів на сітці 2x або 4x |

## Progress

- [x] Phase 1 — Temporal accumulation (4 strategies + mask-aware)

## Phases

### Phase 1 — Temporal accumulation (`accumulation.py`)

**Depends on:** Phase 1 (data structures, з PL_WUS)
**Implements:** [SP_TAC_02_01](./temporal_accumulation.sp.md#SP_TAC_02_01) AccumulateFrames (with ROI/mask-aware accumulation from AnalyzeMotion)

What to implement:
| Strategy | Approach | Key function |
|----------|----------|-------------|
| MEAN | `np.mean(stack, axis=0)` | Pixel-wise average |
| MEDIAN | `np.median(stack, axis=0)` | Pixel-wise median |
| WEIGHTED | Noise estimation → weighted mean | MAD/STD noise, `np.average(stack, weights=w, axis=0)` |
| SUBPIXEL | Phase correlation → HR grid fusion | `cv2.phaseCorrelate`, custom grid placement |

Pseudocode sketch:

    def accumulate_frames(frames: list[Frame], config: AccumulationConfig) -> AccumulationResult:
        stack = np.stack([to_float32(f.pixels) for f in frames])

        if config.strategy == MEAN:
            result = np.mean(stack, axis=0)
        elif config.strategy == MEDIAN:
            result = np.median(stack, axis=0)
        elif config.strategy == WEIGHTED:
            weights = [1.0 / max(estimate_noise(f), eps) for f in stack]
            result = np.average(stack, axis=0, weights=weights)
        elif config.strategy == SUBPIXEL:
            offsets = [cv2.phaseCorrelate(ref_gray, to_gray(f)) for f in stack]
            result = fuse_on_hr_grid(stack, offsets)
        ...

Notes:
- SUBPIXEL: `cv2.phaseCorrelate` повертає (dx, dy) з субпіксельною точністю
- Noise estimation (MAD): `median(|x - median(x)|) / 0.6745` — robust estimator
- HR grid fusion: розміщення пікселів на сітці 2x або 4x з інтерполяцією пропусків
- Mask-aware accumulation: при наявності масок, кожна стратегія враховує лише
  валідні (masked=true) пікселі; `sum(pixel * mask) / sum(mask)` для MEAN
- FrameBuffer lifecycle керується pipeline orchestrator

## Implementation Notes

| Module | Source file | Description |
|--------|-----------|-------------|
| accumulation | `src/webcam_upscale/accumulation.py` | Часове накопичення: AccumulateFrames contract |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
