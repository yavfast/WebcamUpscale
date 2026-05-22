# Motion Analysis — Specification  {#SP_MOT}

> **Code:** SP_MOT
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from SP_WUS)
>
> **Concept:** [C_MOT](./motion_analysis.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [motion_analysis.plan.md](./motion_analysis.plan.md)
>
> Специфікація структур даних та контрактів для аналізу руху між кадрами з класифікацією типу руху.

## 01. Data Structures  {#SP_MOT_01}

### 01_01. MotionResult  {#SP_MOT_01_01}

Результат аналізу руху між двома кадрами. Підтримує три класи: повна статичність,
глобальний зсув з overlap ROI, та локальний рух з маскою статичних пікселів.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| motion_class | enum(STATIC, SHIFTED, LOCAL_MOTION) | yes | — | — | Класифікація типу руху |
| score | float | yes | — | ≥ 0.0 | Числова оцінка руху (MAE: менше = статичніше; SSIM: більше = статичніше) |
| threshold | float | yes | — | > 0.0 | Використаний поріг |
| method | enum(MAE, SSIM) | yes | — | — | Метрика, якою оцінювався рух |
| displacement | tuple[float, float] or null | no | null | Заповнюється при SHIFTED | Вектор зміщення (dx, dy) в пікселях |
| overlap_roi | tuple[int, int, int, int] or null | no | null | (x, y, w, h); w > 0, h > 0. Заповнюється при SHIFTED | Спільний регіон у координатах reference frame |
| overlap_ratio | float or null | no | null | ∈ (0.0, 1.0]. Заповнюється при SHIFTED | Частка площі overlap ROI від повного кадру |
| static_mask | ndarray[H, W] or null | no | null | dtype: bool; shape == frame shape. Заповнюється при LOCAL_MOTION | Маска статичних пікселів (true = статичний, false = рух) |
| static_ratio | float or null | no | null | ∈ [0.0, 1.0]. Заповнюється при LOCAL_MOTION | Частка статичних пікселів |

Invariants:
- `motion_class == STATIC` → `displacement == null`, `overlap_roi == null`, `overlap_ratio == null`, `static_mask == null`, `static_ratio == null`
- `motion_class == SHIFTED` → `displacement ≠ null`, `overlap_roi ≠ null`, `overlap_ratio ≠ null`, `static_mask == null`, `static_ratio == null`
- `motion_class == LOCAL_MOTION` → `static_mask ≠ null`, `static_ratio ≠ null`, `displacement == null`, `overlap_roi == null`, `overlap_ratio == null`
- Для MAE: `STATIC` коли `score < threshold`; `SHIFTED`/`LOCAL_MOTION` коли `score ≥ threshold`
- Для SSIM: `STATIC` коли `score > threshold`; `SHIFTED`/`LOCAL_MOTION` коли `score ≤ threshold`
- `overlap_ratio > min_overlap_ratio` (інакше кадр відкидається, не класифікується як SHIFTED)

## 02. Contracts  {#SP_MOT_02}

### 02_01. AnalyzeMotion  {#SP_MOT_02_01}

Purpose: Аналіз руху між двома кадрами з класифікацією типу та виділенням спільного регіону.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| frame_a | Frame | yes | Reference frame |
| frame_b | Frame | yes | Ті ж розміри, що й frame_a |
| threshold | float | yes | > 0.0 |
| method | enum(MAE, SSIM) | yes | — |
| min_overlap_ratio | float | no | 0.5 | ∈ (0.0, 1.0); мін. частка overlap для SHIFTED |
| static_pixel_threshold | float | no | 0.05 | > 0.0; поріг різниці для маски статичних пікселів |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | MotionResult | Результат аналізу з класифікацією, зміщенням або маскою |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| DIMENSION_MISMATCH | Кадри мають різні розміри (width, height, channels) | Передати кадри одного розміру |

Processing logic (pseudocode):

    FUNCTION AnalyzeMotion(frame_a, frame_b, threshold, method, min_overlap_ratio, static_pixel_threshold):
        IF frame_a.shape != frame_b.shape: RAISE DIMENSION_MISMATCH

        a = TO_FLOAT32(frame_a.pixels)
        b = TO_FLOAT32(frame_b.pixels)

        // 1. Global score
        IF method == MAE:
            score = MEAN(ABS(a - b))
            is_below_threshold = score < threshold
        ELSE IF method == SSIM:
            score = COMPUTE_SSIM(a, b)
            is_below_threshold = score > threshold

        // 2. STATIC — нижче порогу
        IF is_below_threshold:
            RETURN MotionResult(STATIC, score, threshold, method)

        // 3. Motion detected — classify type
        // Estimate global displacement via phase correlation
        (dx, dy), confidence = PHASE_CORRELATE(TO_GRAY(a), TO_GRAY(b))

        // Check if displacement explains most of the difference (global shift)
        IF confidence > 0.5 AND (ABS(dx) > 0.5 OR ABS(dy) > 0.5):
            // Compute overlap ROI
            H, W = a.shape[:2]
            x = MAX(0, ROUND(dx))
            y = MAX(0, ROUND(dy))
            w = W - ABS(ROUND(dx))
            h = H - ABS(ROUND(dy))
            overlap_ratio = (w × h) / (W × H)

            IF overlap_ratio >= min_overlap_ratio:
                RETURN MotionResult(SHIFTED, score, threshold, method,
                    displacement=(dx, dy),
                    overlap_roi=(x, y, w, h),
                    overlap_ratio=overlap_ratio)

        // 4. LOCAL_MOTION — build static pixel mask
        diff = ABS(a - b)
        IF a.channels == 3:
            diff_gray = MEAN(diff, axis=2)
        ELSE:
            diff_gray = diff
        static_mask = diff_gray < static_pixel_threshold
        static_ratio = MEAN(static_mask)

        RETURN MotionResult(LOCAL_MOTION, score, threshold, method,
            static_mask=static_mask,
            static_ratio=static_ratio)

## 03. Validation Rules  {#SP_MOT_03}

### 03_01. Input Validation  {#SP_MOT_03_01}

- Frame pixels: dtype повинен бути uint8 або float32; інші типи — reject з INVALID_DTYPE
- Float32 зображення: значення поза [0.0, 1.0] обрізаються (clip) з попередженням в лог
- Uint8 зображення конвертуються в float32 (діапазон [0.0, 1.0]) перед обробкою
- Кадри frame_a та frame_b повинні мати однакові (width, height, channels)

### 03_02. Parameter Validation  {#SP_MOT_03_02}

| Rule | Scope | Severity |
|------|-------|----------|
| threshold > 0.0 | AnalyzeMotion | must |
| method ∈ {MAE, SSIM} | AnalyzeMotion | must |
| min_overlap_ratio ∈ (0.0, 1.0) | AnalyzeMotion | must |
| static_pixel_threshold > 0.0 | AnalyzeMotion | must |

## 04. Verification Criteria  {#SP_MOT_04}

### 04_01. Functional Expectations  {#SP_MOT_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| AnalyzeMotion | Static scene | Два майже ідентичних кадри | motion_class = STATIC |
| AnalyzeMotion | Global shift | Кадри зі зміщенням 10px вправо | motion_class = SHIFTED, displacement ≈ (10, 0), overlap_roi ≠ null |
| AnalyzeMotion | Local motion | Один об'єкт рухається, фон статичний | motion_class = LOCAL_MOTION, static_mask ≠ null, static_ratio > 0.7 |
| AnalyzeMotion | Shift too large | Зміщення > 50% кадру | overlap_ratio < min_overlap_ratio → кадр не класифікується як SHIFTED, fallback до LOCAL_MOTION |
| AnalyzeMotion | Different sizes | Кадри різних розмірів | DIMENSION_MISMATCH |

### 04_02. Invariant Checks  {#SP_MOT_04_02}

| Invariant | Verification method |
|-----------|-------------------|
| MotionResult STATIC consistency | STATIC → displacement == null, static_mask == null |
| MotionResult SHIFTED consistency | SHIFTED → displacement ≠ null, overlap_roi ≠ null, overlap_ratio ≥ min_overlap_ratio |
| MotionResult LOCAL_MOTION consistency | LOCAL_MOTION → static_mask ≠ null, static_mask.shape == frame.shape[:2] |
| MotionResult overlap ROI bounds | overlap_roi (x,y,w,h) — x+w ≤ frame.width, y+h ≤ frame.height |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
