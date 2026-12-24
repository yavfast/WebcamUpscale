# Implementation Plan: Temporal Accumulation  {#PL_TAC}

> **Code:** PL_TAC
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-12-24 (v1.6 — status → completed: all three phases done)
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
| Adaptive threshold compute | NumPy vectorized (`np.sqrt`, `np.abs`, `np.clip`) на luma-площині | Per-pixel, один `sqrt`/кадр; перевикористовує Y, вже пораховану в `_update_ema` |
| Per-pixel blend gain | `(H, W)` масив `α_eff` транслюється у наявний EMA-бленд | Без per-pixel control-flow; той самий код, що й скалярний α |
| Config validation | Pydantic v2 `model_validator` (ValueError на degenerate) | Консистентно з наявними валідаторами StreamConfig |

## Progress

- [x] Phase 1 — Temporal accumulation (4 strategies + mask-aware)
- [x] Phase 2 — Motion-gated streaming accumulator (consumes [PL_MOT](./motion_analysis.plan.md) Phase 2 detectors)
- [x] Phase 3 — Adaptive-threshold EMA gate (SP_TAC_01_04 + SP_TAC_02_02 EMA path)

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

### Phase 3 — Adaptive-threshold EMA gate (`models.py`, `streaming.py`, `static/`, `tests/`) [DONE]

**Depends on:** Phase 2 (RollingAccumulator); PL_WUS (StreamConfig у `models.py`).
**Implements:** [SP_TAC_01_04](./temporal_accumulation.sp.md#SP_TAC_01_04) AdaptiveEmaThresholdConfig; [SP_TAC_02_02](./temporal_accumulation.sp.md#SP_TAC_02_02) EMA adaptive path; [SP_WUS_01_28](./webcam_upscale.sp.md#SP_WUS_01_28) StreamConfig field.

**3.1 — Data model (`models.py`)**
- `EmaThresholdMode(str, Enum)`: `HARD`, `SOFT`.
- `AdaptiveEmaThresholdConfig(ModelBase)`: `enabled=False`, `mode=HARD`, `sensitivity_k=1.0`, `noise_floor=1e-4`, `shot_slope=2e-3`.
- `model_validator`: `sensitivity_k > 0`; `noise_floor ≥ 0`; `shot_slope ≥ 0`; `enabled → noise_floor + shot_slope > 0` else `ValueError("ADAPTIVE_THRESHOLD_DEGENERATE: …")`.
- `StreamConfig`: add `ema_adaptive_threshold: AdaptiveEmaThresholdConfig = Field(default_factory=AdaptiveEmaThresholdConfig)`.

**3.2 — EMA gate (`streaming.py:RollingAccumulator`)**
- `__init__`: `self._ema_adaptive = config.ema_adaptive_threshold`.
- `_update_ema`: compute per-pixel gain `g` and apply per SP_TAC_02_02 — both the YCrCb path (≈ lines 236–252) and the grayscale path (≈ 227–234).
- The existing block-mask reset stays; the adaptive `g` is independent and combines as union (block mask OR `Δ>thr`).

Pseudocode sketch — див. [SP_TAC_02_02](./temporal_accumulation.sp.md#SP_TAC_02_02):

    αc = α · 0.25
    if cfg.enabled:
        thr   = np.maximum(cfg.sensitivity_k * np.sqrt(cfg.noise_floor + cfg.shot_slope * y_prev), EPS)  # floor → avoid ÷0
        delta = np.abs(y - y_prev)
        g = (delta > thr) if HARD else np.clip(delta/thr - 1.0, 0.0, 1.0)
    else: g = 0.0
    ay = α  + (1-α )*g          # (H,W) arrays broadcast into the blend
    ac = αc + (1-αc)*g
    result_y  = ay*y  + (1-ay)*y_prev
    result_cr = ac*cr + (1-ac)*cr_prev   # same for cb

**3.3 — Hot-update (`streaming.py:update_config`, ≈ line 638)**
- Add `accumulator._ema_adaptive = sc.ema_adaptive_threshold` beside the `_alpha`/`_strategy` updates so mid-stream changes apply without restart.

**3.4 — UI (`static/index.html`, `static/app.js`)**
- Under the EMA α control (`index.html:125`) add a collapsible "Adaptive threshold" group: enable, mode (HARD/SOFT), `sensitivity_k`, `noise_floor`, `shot_slope`; visible only when strategy == EMA.
- `buildStreamConfig()` (`app.js:777`) emits `ema_adaptive_threshold: {…}`; wire the field ids into the `/api/ui/state` mirror like the other controls.

**3.5 — Tests (`tests/test_motion_gate.py` or new `tests/test_adaptive_ema.py`)**
- disabled → bit-exact vs current EMA (regression); HARD step change → raw immediately; shadow (dark + sub-`k√a` noise) → no trigger; degenerate config (enabled, a=b=0) → ValueError at construction; SOFT + black pixel (noise_floor=0) → no ÷0 (thr floored at ε); both gates on → union reset. Maps to [SP_TAC_04_01](./temporal_accumulation.sp.md#SP_TAC_04_01) / [SP_TAC_04_03](./temporal_accumulation.sp.md#SP_TAC_04_03).

Notes:
- `noise_floor`/`shot_slope` defaults are starting values; calibrated per-pixel σ from C_SND (Phase 6) can later replace `√(a+b·y)` — see [SP_TAC_DEC_01](./temporal_accumulation.sp.md#SP_TAC_DEC_01).

## Implementation Notes

| Module | Source file | Description |
|--------|-----------|-------------|
| accumulation | `src/webcam_upscale/accumulation.py` | Batch часове накопичення: AccumulateFrames contract |
| streaming | `src/webcam_upscale/streaming.py` | Streaming RollingAccumulator з опціональним motion-gate (Phase 2) + adaptive-threshold EMA (Phase 3) |
| models | `src/webcam_upscale/models.py` | AdaptiveEmaThresholdConfig + StreamConfig field (Phase 3) |
| ui | `static/index.html`, `static/app.js` | Adaptive-threshold EMA controls (Phase 3) |
| tests | `tests/test_motion_gate.py` / `tests/test_adaptive_ema.py` | Adaptive-threshold EMA gate tests (Phase 3) |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
| 2026-05-24 | v1.1 — Added Phase 2 (motion-gated streaming accumulator). Status moved completed → in-progress. Depends on PL_MOT Phase 2 detector factories |
| 2026-05-24 | v1.2 — Phase 2 reworked: RollingAccumulator now consumes a single `BlockMotionDetector` (replaces zone + global detector pair). Mask-aware history purge logic moved into base strategy implementations to eliminate buffer ghosting on fast motion |
| 2026-05-24 | v1.3 — RollingAccumulator gained `_window_masks` (parallel FIFO of per-frame masks) and `_make_dead_zone(current_mask)` helper computing the union of every in-buffer mask. Rolling strategies (mean/weighted/subpixel) purge using this union — motion blocks stay sticky for the buffer's lifetime, eliminating residual ghosts in `blended` after a block transitions back to static |
| 2026-05-27 | v1.4 — Added Phase 3 (adaptive-threshold EMA gate): `AdaptiveEmaThresholdConfig` model + `StreamConfig.ema_adaptive_threshold`, vectorized per-pixel gate in `_update_ema` (HARD/SOFT via gain `g`, `thr = k·√(a+b·y)`), hot-update wiring, UI controls, tests. Implements [SP_TAC_01_04] + [SP_TAC_02_02] EMA path. Phase 2 marked done (block-motion gate landed, commit 238b154) |
| 2026-05-27 | v1.5 — Phase 3 **implemented**: `EmaThresholdMode` + `AdaptiveEmaThresholdConfig` (models.py); `RollingAccumulator._adaptive_ema_gain` + gated `_update_ema` (YCrCb + grayscale paths) + `_ema_adaptive` hot-update (streaming.py); `emaAdaptive*` UI group + `buildAdaptiveEmaConfig()` (static/); `tests/test_adaptive_ema.py` (16 tests, all green; full suite 79 passed). Phase 3 [TODO]→[DONE] |
| 2026-06-07 | Perf ([PL_TAC perf], task_20260607_accum-perf): streaming RollingAccumulator — `_ycrcb_to_rgb` uses `cv2.merge` (was dstack+astype; all chroma strategies); MEAN/WEIGHTED drop the redundant buffer purge + running_sum rebuild (composite owns the dead-zone) → ROLLING_MEAN+block-motion ~83→~15 ms/frame (≈6×); batch MEAN/WEIGHTED use incremental sum (no np.stack) → 80→23 ms. SP_TAC v1.7. Output: stream MEAN/WEIGHTED differ by a motion-edge transient ≤0.023; else bit-identical |
| 2026-12-24 | v1.6 — Status `in-progress` → `completed` (audit): all three phases are checked in Progress and their code is in master (238b154, 5fd4867, 2738642). The developer's manual live check of the HARD/SOFT gate remains open in the task file, not in this plan. |
