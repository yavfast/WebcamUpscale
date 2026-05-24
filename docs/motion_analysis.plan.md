# Implementation Plan: Motion Analysis  {#PL_MOT}

> **Code:** PL_MOT
> **Status:** in-progress
> **Created:** 2026-05-22
> **Updated:** 2026-05-24 (v1.3 — Phase 2 detector reference upgraded to self-maintained EMA; dilate_blocks default 0 → 1)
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
- [ ] Phase 2 — Streaming block-motion gate (`BlockMotionDetector`)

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

### Phase 2 — Streaming block-motion gate (`motion.py`)

**Depends on:** Phase 1; PL_TAC Phase 2 consumes the output.
**Implements:** [SP_MOT_02_02](./motion_analysis.sp.md#SP_MOT_02_02) CreateBlockMotionDetector,
[SP_MOT_01_02](./motion_analysis.sp.md#SP_MOT_01_02) BlockMotionConfig,
[SP_MOT_01_03](./motion_analysis.sp.md#SP_MOT_01_03) BlockMaskResult.

What to implement:
| Class | Module | Backend |
|-------|--------|---------|
| `BlockMotionDetector` | motion.py | `cv2.cvtColor` + `cv2.GaussianBlur` + `cv2.resize` + NumPy abs/where + (default) `cv2.dilate` |
| `create_block_motion_detector(config) -> BlockMotionDetector \| None` | motion.py | factory; returns None when `enabled=False` |

Pseudocode sketch — see [SP_MOT_02_02](./motion_analysis.sp.md#SP_MOT_02_02).

Notes (v1.3):
- Single stateful field: `small_ref` (**float32** (Hs, Ws) — downscaled+blurred grayscale EMA reference).
- On first frame, `small_ref is None` → initialize with the current frame (as float32), return empty mask + `is_warmup=True`; from the second frame onwards `is_warmup=False`.
- Reference update lives in the detector (not the accumulator) — keeps the
  accumulator decoupled from detector internals; detector is fully self-contained.
- Reference update rule per frame:
  - Compute `mask_small = upscale(block_mask, NEAREST → (Hs, Ws))`.
  - `small_ref = where(mask_small, small_curr_float, (1 − α) * small_ref + α * small_curr_float)`.
  - Hard-reset at motion blocks prevents the moving-object pixels from
    contaminating the reference; EMA at static blocks slowly tracks scene drift.
- Threshold operates on float diff `|small_curr − small_ref|` compared to
  `diff_threshold * 255` (uint8 pixel scale, so the user-facing knob stays in
  normalized `[0, 1]` units).
- All compute on float32 / OpenCV core paths — no `cv2.bgsegm`, no
  `opencv-contrib-python` requirement.
- Detector instance is **stateful** and **per-stream**; pipeline must recreate it on
  any config change (warmup restarts) — simple and safe, no caching across edits.

### Phase 2.removed — old bg-subtractor stack (deprecated)

The previous Phase 2 (v1.1) wired six OpenCV background subtractors
(MOG2/KNN/GMG/LSBP/CNT/GSOC) plus a separate global-shift detector
(PHASE_CORRELATE / MAE) into the streaming pipeline. That stack has been
**deleted** in v1.2 along with `cv2.bgsegm` detection and the
`opencv-contrib-python-headless` runtime requirement. The replacement (above)
is intentionally cruder; if real-world artifacts emerge we re-evaluate then.

## Implementation Notes

| Module | Source file | Description |
|--------|-----------|-------------|
| motion | `src/webcam_upscale/motion.py` | Аналіз руху: AnalyzeMotion (batch) + streaming detectors |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
| 2026-05-24 | v1.1 — Added Phase 2 (Streaming Motion Gate). Status moved completed → in-progress. Requires `opencv-contrib-python-headless` for GMG/LSBP/CNT/GSOC (graceful fallback to MOG2 if missing) |
| 2026-05-24 | v1.2 — Phase 2 reworked: replaced ZoneMotionDetector (6 bg-subtractors) + GlobalMotionDetector with a single `BlockMotionDetector` (gray→blur→downscale→block-MAD vs previous frame). Drops `opencv-contrib-python` dependency. Old wiring removed entirely (research-mode, no backwards compatibility). |
| 2026-05-24 | v1.3 — Phase 2 detector reference upgraded from previous-frame to self-maintained EMA reference (`small_ref`); state field renamed `small_prev` → `small_ref`. New `BlockMotionConfig.ref_alpha` (default 0.1). `dilate_blocks` default 0 → 1. Root-cause fix for residual accumulator ghosting from slow sub-threshold drift |
