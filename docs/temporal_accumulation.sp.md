# Temporal Accumulation — Specification  {#SP_TAC}

> **Code:** SP_TAC
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from SP_WUS)
>
> **Concept:** [C_TAC](./temporal_accumulation.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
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
