# Implementation Plan: Motion Analysis  {#PL_MOT}

> **Code:** PL_MOT
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from PL_WUS)
>
> **Concept:** [C_MOT](./motion_analysis.concept.md)
> **Specification:** [SP_MOT](./motion_analysis.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
>
> Імплементація аналізу руху між кадрами з класифікацією типу та виділенням спільного регіону.

## Goal

Реалізувати модуль `motion.py`, який аналізує пари кадрів, класифікує тип руху
(STATIC / SHIFTED / LOCAL_MOTION) та повертає структурований результат з
вектором зміщення (для SHIFTED) або маскою статичних пікселів (для LOCAL_MOTION),
що дозволяє Temporal Accumulator адаптувати стратегію накопичення.

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Phase correlation | `cv2.phaseCorrelate` | Субпіксельна точність оцінки глобального зміщення |
| SSIM metric | `skimage.metrics.structural_similarity` | Стандартна реалізація SSIM |
| Pixel diff / MAE | NumPy operations | Швидкі vectorized обчислення |

## Progress

- [x] Phase 1 — Motion detection (AnalyzeMotion contract)

## Phases

### Phase 1 — Motion detection (`motion.py`)

**Depends on:** Phase 1 (data structures, з PL_WUS)
**Implements:** [SP_MOT_02_01](./motion_analysis.sp.md#SP_MOT_02_01) AnalyzeMotion

What to implement:
| Contract | Module | Key dependencies |
|----------|--------|-----------------|
| AnalyzeMotion | motion.py | cv2.phaseCorrelate, numpy, skimage.metrics |

Pseudocode sketch:

    # motion.py
    def analyze_motion(a: Frame, b: Frame, threshold, method,
                       min_overlap_ratio=0.5, static_pixel_threshold=0.05) -> MotionResult:
        # 1. Global score → STATIC if below threshold
        # 2. Phase correlation → SHIFTED if global displacement + enough overlap
        # 3. Pixel-level diff → LOCAL_MOTION with static_mask
            score = ssim(a_float, b_float, channel_axis=-1)
            is_static = score > threshold
        ...

Notes:
- `cv2.phaseCorrelate` повертає (dx, dy) з субпіксельною точністю та confidence value
- Для MAE: `score = np.mean(np.abs(a - b))`; STATIC коли `score < threshold`
- Для SSIM: `score = ssim(a, b)`; STATIC коли `score > threshold`
- Phase correlation працює на grayscale — конвертація через `cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)`
- Overlap ROI обчислюється з displacement; якщо `overlap_ratio < min_overlap_ratio` — fallback до LOCAL_MOTION
- Static mask: `np.abs(a - b).mean(axis=2) < static_pixel_threshold`
- Конвертація BGR → RGB при захопленні (OpenCV за замовчуванням BGR)

## Implementation Notes

| Module | Source file | Description |
|--------|-----------|-------------|
| motion | `src/webcam_upscale/motion.py` | Аналіз руху: AnalyzeMotion contract |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
