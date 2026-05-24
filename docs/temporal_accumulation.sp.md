# Temporal Accumulation — Specification  {#SP_TAC}

> **Code:** SP_TAC
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-24 (v1.5 — composite uses buffer-lifetime dead-zone for rolling strategies; chroma EMA mask-aware)
>
> **Concept:** [C_TAC](./temporal_accumulation.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig), [SP_MOT](./motion_analysis.sp.md) (BlockMotionConfig, BlockMaskResult)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [temporal_accumulation.plan.md](./temporal_accumulation.plan.md)
>
> Специфікація структур даних та контрактів для часового накопичення кадрів з підтримкою mask-aware обробки.

## 01. Data Structures  {#SP_TAC_01}

### 01_01. FrameBuffer  {#SP_TAC_01_01}

Буфер кадрів для часового накопичення. Зберігає послідовність кадрів статичної сцени.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| frames | list[Frame] | yes | [] | 0..max_size elements; всі Frame однакового розміру | Упорядкована послідовність кадрів |
| max_size | int | yes | 30 | 1..1000 | Максимальна кількість кадрів у буфері |
| reference_frame | Frame or null | no | null | Якщо не null — має ті ж розміри, що й frames | Якірний кадр для реєстрації |

Invariants:
- `len(frames) ≤ max_size`
- Усі кадри в `frames` мають однакові `width`, `height`, `channels`
- При додаванні кадру зверх `max_size` — найстаріший кадр видаляється (FIFO)
- `reference_frame`, якщо задано, має ті ж розміри, що й кадри в `frames`

State diagram (FrameBuffer Lifecycle):

    [EMPTY] --add_frame()--> [COLLECTING]
    [COLLECTING] --add_frame() && len < max--> [COLLECTING]
    [COLLECTING] --add_frame() && len == max--> [FULL]
    [FULL] --add_frame()--> [FULL]  (FIFO: oldest removed)
    [COLLECTING | FULL] --motion_detected()--> [RESET → EMPTY]
    [COLLECTING | FULL] --accumulate()--> [CONSUMED]
    [CONSUMED] --reset()--> [EMPTY]

Transition rules:
| From | To | Condition | Side effects |
|------|----|-----------|-------------|
| EMPTY | COLLECTING | add_frame() | frame додано, reference_frame = перший кадр |
| COLLECTING | COLLECTING | add_frame(), len < max_size | frame додано |
| COLLECTING | FULL | add_frame(), len == max_size | frame додано, буфер повний |
| FULL | FULL | add_frame() | найстаріший кадр видалено, новий додано (FIFO) |
| COLLECTING, FULL | EMPTY | motion_detected() | всі кадри видалено, reference_frame = null |
| COLLECTING, FULL | CONSUMED | accumulate() | кадри передані в AccumulateFrames |
| CONSUMED | EMPTY | reset() | готовий до нового циклу |

### 01_02. AccumulationConfig  {#SP_TAC_01_02}

Конфігурація стратегії часового накопичення.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| strategy | enum(MEAN, MEDIAN, WEIGHTED, SUBPIXEL) | yes | MEAN | — | Метод накопичення |
| frame_count | int | yes | 16 | 2..1000 | Цільова кількість кадрів для накопичення |
| noise_estimation | enum(MAD, STD, NONE) | no | NONE | Тільки для WEIGHTED | Метод оцінки шуму кадру |
| subpixel_fusion | enum(MEAN, MEDIAN, GEOMETRIC, MAX_OF_MIN, IBP) | no | MEAN | Тільки для SUBPIXEL | Стратегія злиття вирівняних HR кадрів |

Invariants:
- Якщо `strategy == WEIGHTED`, `noise_estimation` не може бути NONE
- `frame_count ≥ 2` (при 1 кадрі накопичення не має сенсу — fallback до single-frame)
- `subpixel_fusion` використовується лише при `strategy == SUBPIXEL`, інакше ігнорується

### 01_03. AccumulationResult  {#SP_TAC_01_03}

Результат часового накопичення.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Накопичене зображення |
| frame_count | int | yes | — | ≥ 1 | Кількість використаних кадрів |
| strategy | enum(MEAN, MEDIAN, WEIGHTED, SUBPIXEL) | yes | — | — | Використана стратегія |
| offsets | list[tuple[float, float]] or null | no | null | Тільки для SUBPIXEL; len == frame_count | Субпіксельні зміщення (dx, dy) для кожного кадру |

Invariants:
- `image.dtype == float32`
- `image` має ті ж просторові розміри (H, W), що й вхідні кадри (для MEAN, MEDIAN, WEIGHTED)
- Для SUBPIXEL: `image` може мати розміри (H×scale, W×scale) якщо виконано SR-fusion
- `offsets` заповнений тільки при `strategy == SUBPIXEL`

## 02. Contracts  {#SP_TAC_02}

### 02_02. UpdateRollingAccumulator  {#SP_TAC_02_02}

Streaming-режимний контракт (per-frame). На відміну від [SP_TAC_02_01](#SP_TAC_02_01),
кадри обробляються одиночно. Опціональний block-motion-gate з
[SP_MOT_01_02](./motion_analysis.sp.md#SP_MOT_01_02) визначає, у яких блоках
змішування акумулятором тимчасово вимикається.

Input (per-frame):
| Parameter | Type | Required | Default | Constraints | Description |
|-----------|------|----------|---------|-------------|-------------|
| frame | ndarray[H, W, C] | yes | — | uint8 RGB; стабільний (H, W, C) протягом стріму | Поточний кадр |
| block_detector | BlockMotionDetector or null | no | null | per-stream stateful instance from [SP_MOT_02_02](./motion_analysis.sp.md#SP_MOT_02_02) | Якщо задано — викликати `apply(frame)` для отримання блочної маски |

Output:
| Field | Type | Description |
|-------|------|-------------|
| accumulated | ndarray[H, W, C] | Результат: blended або mask-blended (motion-блоки = raw current frame) |

Processing logic (pseudocode):

    FUNCTION update(frame, block_detector?):
        zone_mask = None
        IF block_detector IS NOT NULL:
            result = block_detector.apply(frame)
            IF NOT result.is_warmup:
                zone_mask = result.mask

        // base strategy receives the mask. For rolling buffer strategies
        // (MEAN/WEIGHTED/SUBPIXEL) it builds a dead_zone = OR(zone_mask,
        // every mask still in _window_masks) and overwrites all in-buffer
        // frames at dead_zone with `frame` before computing the blend.
        // Then it appends `frame` to _window AND `zone_mask` to _window_masks
        // in lockstep (both FIFO with maxlen = window_size). The strategy
        // also stashes dead_zone on self._last_dead_zone for the composite
        // phase below.
        blended = base_strategy.update(frame, zone_mask)

        // [SP_TAC_02_02 v1.5] Composite mask selection:
        //   - EMA: current-frame mask only (no buffer history to mind).
        //   - Rolling: buffer-lifetime dead_zone — overrides EVERY pixel
        //     that has been flagged motion within the last window_size
        //     frames. Fixes chroma ghost (chroma-EMA carries old colour
        //     for ~24 frames in MEAN/WEIGHTED) and subpixel-fusion
        //     smearing (purged-but-warped pixels in SUBPIXEL).
        composite_mask = self._last_dead_zone IF rolling ELSE zone_mask

        IF composite_mask IS NOT NULL:
            mask_3d = composite_mask[:, :, NEWAXIS]
            np.copyto(blended, frame, where=mask_3d)  // in-place
            RETURN blended
        RETURN blended

Invariants:
- Якщо `block_detector` is null → результат побітово такий же, як
  `base_strategy.update(frame)` (zero-change for existing users).
- На першому кадрі (`is_warmup=True`) маска ігнорується, працює лише base strategy.
- Глобальний рух (вся сцена змінилася) природно дає mask ≈ all-True; composite
  поверне `frame` як є — окремий global-shift детектор не потрібен.
- **Buffer-lifetime mask history**: `_window_masks` is a deque parallel to
  `_window` with identical `maxlen`. A motion block stays in the dead-zone of
  every subsequent purge until its mask falls out of `_window_masks` via FIFO.
  This eliminates residual ghosts in `blended` after a block returns from motion
  to static — its buffer entries have already been overwritten with successive
  current frames.
- EMA strategy has no multi-frame buffer; mask history does not apply. EMA
  relies on its exponential decay to forget pre-motion state.
- **Composite mask is dead-zone for rolling strategies (v1.5)**: rolling
  strategies stash `_last_dead_zone` after each call; `update()` uses it
  (not just the current-frame mask) so motion-history pixels show the raw
  current frame. Required because: (a) chroma EMA in MEAN/WEIGHTED has a
  ~24-frame time constant and would leak old colour onto pixels that just
  exited motion; (b) SUBPIXEL fusion warps purged frames by their estimated
  subpixel shift, smearing the "frame N value at slightly different HR-grid
  positions" — bypassing fused output at the dead-zone removes the smear.
- **Chroma EMA mask-aware reset (v1.5)**: rolling-mean and rolling-weighted
  apply `np.copyto(result_cr, cr_cur, where=dead_zone)` on each update, so
  the chroma state at history pixels never drifts away from current frame
  chroma. Matches EMA strategy's existing mask-aware reset semantics.

### 02_01. AccumulateFrames  {#SP_TAC_02_01}

Purpose: Часове накопичення — об'єднання N кадрів. Підтримує mask-aware accumulation
для кадрів з масками статичних пікселів (від AnalyzeMotion LOCAL_MOTION).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| frames | list[Frame] | yes | ≥ 2 кадри; всі однакового розміру (caller відповідає за ROI-нормалізацію) |
| config | AccumulationConfig | yes | Валідна конфігурація |
| masks | list[ndarray[H, W] or null] or null | no | null | Якщо задано: len == len(frames); кожна маска — bool ndarray або null (null = всі пікселі валідні). Використовується для LOCAL_MOTION кадрів |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | AccumulationResult | Накопичене зображення та метадані |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| INSUFFICIENT_FRAMES | len(frames) < 2 | Передати більше кадрів |
| DIMENSION_MISMATCH | Кадри мають різні розміри | Caller повинен нормалізувати розміри (ROI-crop) перед викликом |
| REGISTRATION_FAILED | Субпіксельна реєстрація не змогла знайти зміщення (низький контраст) | Спробувати інший метод (MEAN, MEDIAN) |
| MASK_DIMENSION_MISMATCH | Маска має інші розміри, ніж кадр | Перевірити формування масок |

Processing logic (pseudocode):

    FUNCTION AccumulateFrames(frames, config, masks):
        IF len(frames) < 2: RAISE INSUFFICIENT_FRAMES
        VALIDATE_SAME_DIMENSIONS(frames)
        IF masks IS NOT NULL AND len(masks) != len(frames): RAISE MASK_DIMENSION_MISMATCH

        float_frames = [TO_FLOAT32(f.pixels) FOR f IN frames]

        // Build combined mask: per-pixel count of valid contributions
        IF masks IS NOT NULL:
            combined_masks = []
            FOR i, m IN ENUMERATE(masks):
                IF m IS NOT NULL:
                    VALIDATE(m.shape == float_frames[i].shape[:2])
                    combined_masks.APPEND(m)
                ELSE:
                    combined_masks.APPEND(ONES(float_frames[i].shape[:2], dtype=bool))
            has_masks = true
        ELSE:
            has_masks = false

        IF config.strategy == MEAN:
            IF has_masks:
                // Masked mean: sum(pixel × mask) / sum(mask) per pixel
                weighted_sum = ZEROS_LIKE(float_frames[0])
                count = ZEROS(float_frames[0].shape[:2])
                FOR i, f IN ENUMERATE(float_frames):
                    mask_3c = EXPAND_MASK_TO_CHANNELS(combined_masks[i], f.channels)
                    weighted_sum += f × mask_3c
                    count += combined_masks[i]
                result_image = weighted_sum / MAX(count, 1)[..., NEWAXIS]
            ELSE:
                result_image = PIXEL_WISE_MEAN(float_frames)
            offsets = null

        ELSE IF config.strategy == MEDIAN:
            IF has_masks:
                // Masked median: per-pixel median only over valid frames
                result_image = MASKED_PIXEL_WISE_MEDIAN(float_frames, combined_masks)
            ELSE:
                result_image = PIXEL_WISE_MEDIAN(float_frames)
            offsets = null

        ELSE IF config.strategy == WEIGHTED:
            weights = []
            FOR f IN float_frames:
                noise = ESTIMATE_NOISE(f, config.noise_estimation)
                weights.APPEND(1.0 / MAX(noise, EPSILON))
            NORMALIZE(weights)
            IF has_masks:
                result_image = MASKED_WEIGHTED_MEAN(float_frames, weights, combined_masks)
            ELSE:
                result_image = WEIGHTED_MEAN(float_frames, weights)
            offsets = null

        ELSE IF config.strategy == SUBPIXEL:
            reference = float_frames[0]
            offsets = []
            FOR f IN float_frames:
                shift = PHASE_CORRELATION(reference, f)
                IF shift IS NULL: RAISE REGISTRATION_FAILED
                offsets.APPEND(shift)
            result_image = FUSE_ON_HR_GRID(float_frames, offsets)

        RETURN AccumulationResult(result_image, len(frames), config.strategy, offsets)

## 03. Validation Rules  {#SP_TAC_03}

### 03_01. Input Validation  {#SP_TAC_03_01}

- Frame pixels: dtype повинен бути uint8 або float32; інші типи — reject з INVALID_DTYPE
- Float32 зображення: значення поза [0.0, 1.0] обрізаються (clip) з попередженням в лог
- Uint8 зображення конвертуються в float32 (діапазон [0.0, 1.0]) перед обробкою
- Усі кадри повинні мати однакові (width, height, channels)
- Маски (якщо задані) повинні мати ті ж просторові розміри, що й кадри

### 03_02. Configuration Validation  {#SP_TAC_03_02}

| Rule | Scope | Severity |
|------|-------|----------|
| frame_count ≥ 2 | AccumulationConfig | must |
| strategy == WEIGHTED → noise_estimation ≠ NONE | AccumulationConfig | must |
| subpixel_fusion використовується лише при strategy == SUBPIXEL | AccumulationConfig | must |
| stages.accumulation == true → accumulation config обов'язковий | PipelineConfig (flexible) | must |
| mode з накопиченням → accumulation обов'язковий | PipelineConfig | must |
| mode ∈ {MFSR, MFSR_NEURAL} → accumulation.strategy == SUBPIXEL | PipelineConfig | must |

## 04. Verification Criteria  {#SP_TAC_04}

### 04_01. Functional Expectations  {#SP_TAC_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| AccumulateFrames | Mean strategy | 16 кадрів статичної сцени з шумом | Зображення з меншим шумом (PSNR вищий за окремий кадр) |
| AccumulateFrames | Median strategy | 16 кадрів, 2 з hot pixels | Hot pixels видалені |
| AccumulateFrames | Subpixel strategy | Кадри з мікрозміщеннями | Зображення з більшою кількістю деталей + offsets != null |
| AccumulateFrames | Too few frames | 1 кадр | INSUFFICIENT_FRAMES |

### 04_02. Invariant Checks  {#SP_TAC_04_02}

| Invariant | Verification method |
|-----------|-------------------|
| AccumulationResult.frame_count = len(input frames) | Перевірити поле після accumulation |
| Float32 output ∈ [0.0, 1.0] | MIN(output) ≥ 0.0 AND MAX(output) ≤ 1.0 |
| FrameBuffer FIFO | Додати max_size+1 кадрів, перевірити що перший видалений |
| AccumulationResult dimensions (non-SUBPIXEL) | output.shape[:2] == input.shape[:2] |
| AccumulationResult offsets (SUBPIXEL only) | offsets ≠ null AND len(offsets) == frame_count |

### 04_03. Edge Cases  {#SP_TAC_04_03}

| Case | Input | Expected behavior |
|------|-------|-------------------|
| Мінімальний вхід | 2 кадри для accumulation | Працює (мінімальний frame_count) |
| Максимальний вхід | 1000 кадрів | FrameBuffer утримує max_size, зайві відкидаються FIFO |
| Нульовий рух (ідентичні кадри) | Копії одного кадру | Accumulation працює; MEAN = вхідний кадр; SUBPIXEL може знайти offsets (0,0) |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
| 2026-05-24 | v1.1 — Added streaming-mode contract UpdateRollingAccumulator [SP_TAC_02_02] consuming optional ZoneMotionDetector/GlobalMotionDetector from [SP_MOT](./motion_analysis.sp.md). Backwards-compatible: both detectors default null |
| 2026-05-24 | v1.2 — UpdateRollingAccumulator [SP_TAC_02_02] reworked to consume a single optional `BlockMotionDetector` (replaces ZoneMotionDetector + GlobalMotionDetector). Same contract shape (returns ndarray); composite phase replaces motion blocks with raw current frame |
| 2026-05-24 | v1.3 — UpdateRollingAccumulator [SP_TAC_02_02] now maintains a parallel `_window_masks` deque (FIFO of per-frame motion masks). Purge dead-zone is the union of every mask still in the buffer plus the current one — so motion is sticky for the buffer's lifetime. Composite phase unchanged |
| 2026-05-24 | v1.4 — Detector dependency upgraded to [SP_MOT v1.3](./motion_analysis.sp.md): `BlockMotionDetector` now tracks scene via self-maintained EMA reference (catches slow sub-threshold drift). No accumulator code change — contract surface stable, ghost-reduction is purely a detector-side fix |
| 2026-05-24 | v1.5 — `UpdateRollingAccumulator` composite now uses the buffer-lifetime `dead_zone` (not just the current frame's mask) for **rolling** strategies (MEAN, WEIGHTED, SUBPIXEL). Fixes chroma-EMA ghost on MEAN/WEIGHTED (chroma had a ~24-frame time constant and was not mask-aware) and subpixel-fusion smearing on SUBPIXEL (warped past frames' purged pixels landed at fractional positions, blurring after MEAN fuse). Chroma EMA in MEAN/WEIGHTED is also mask-aware now (`np.copyto(result_cr, cr_cur, where=dead_zone)`). Latency-side optimizations included: buffer purge uses `np.copyto` in-place instead of `np.where`-with-alloc, and composite likewise — eliminates one (H,W,3) float32 allocation per past frame per call. EMA strategy unchanged. Contract surface unchanged |
