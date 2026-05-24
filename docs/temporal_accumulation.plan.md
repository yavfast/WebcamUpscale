# Implementation Plan: Temporal Accumulation  {#PL_TAC}

> **Code:** PL_TAC
> **Status:** in-progress
> **Created:** 2026-05-22
> **Updated:** 2026-05-24 (v1.2 — Phase 2 reworked to consume BlockMotionDetector)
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
- [ ] Phase 2 — Motion-gated streaming accumulator (consumes [PL_MOT](./motion_analysis.plan.md) Phase 2 detectors)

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

### Phase 2 — Block-motion-gated streaming accumulator (`streaming.py`)

**Depends on:** [PL_MOT](./motion_analysis.plan.md) Phase 2 (`create_block_motion_detector` factory).
**Implements:** [SP_TAC_02_02](./temporal_accumulation.sp.md#SP_TAC_02_02) UpdateRollingAccumulator.

What to implement:
- `RollingAccumulator.__init__` приймає `StreamConfig` (як зараз) і будує детектор
  через `motion.create_block_motion_detector(stream_cfg.block_motion)`. Якщо
  `enabled=False` — детектор `None`, поведінка незмінна.
- `RollingAccumulator.apply_block_motion(cfg)` — hot-update; повна пересоздаваність
  детектора при будь-якій зміні `BlockMotionConfig`.
- `RollingAccumulator.update(frame)`:
  - Виклик `block_detector.apply(frame)` (якщо задано) → отримання `zone_mask`
    (або None при warmup / disabled).
  - Виклик base strategy з опціональною маскою (вже існує); base strategy очищує
    історію в позиціях маски, щоб уникнути ghost trails.
  - Якщо `zone_mask` не None і не warmup → `np.where(mask[:, :, None], frame, blended)`.

Pseudocode sketch — див. [SP_TAC_02_02](./temporal_accumulation.sp.md#SP_TAC_02_02).

Notes:
- Detector lifetime = тривалість stream. При `stop()` детектор GC-ується разом
  з `_StreamContext`.
- Mask broadcasting: вхід `(H, W) bool`, кадр `(H, W, C) uint8` →
  `np.where(mask[..., None], frame, blended)`.
- Single detector (no separate global/zone). Глобальний рух природно дає
  motion_ratio ≈ 1.0 → composite поверне frame.

## Implementation Notes

| Module | Source file | Description |
|--------|-----------|-------------|
| accumulation | `src/webcam_upscale/accumulation.py` | Batch часове накопичення: AccumulateFrames contract |
| streaming | `src/webcam_upscale/streaming.py` | Streaming RollingAccumulator з опціональним motion-gate (Phase 2) |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
| 2026-05-24 | v1.1 — Added Phase 2 (motion-gated streaming accumulator). Status moved completed → in-progress. Depends on PL_MOT Phase 2 detector factories |
| 2026-05-24 | v1.2 — Phase 2 reworked: RollingAccumulator now consumes a single `BlockMotionDetector` (replaces zone + global detector pair). Mask-aware history purge logic moved into base strategy implementations to eliminate buffer ghosting on fast motion |
| 2026-05-24 | v1.3 — RollingAccumulator gained `_window_masks` (parallel FIFO of per-frame masks) and `_make_dead_zone(current_mask)` helper computing the union of every in-buffer mask. Rolling strategies (mean/weighted/subpixel) purge using this union — motion blocks stay sticky for the buffer's lifetime, eliminating residual ghosts in `blended` after a block transitions back to static |
