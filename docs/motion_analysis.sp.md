# Motion Analysis — Specification  {#SP_MOT}

> **Code:** SP_MOT
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-06-21 (v1.4 — Added MOTION_DETECTOR_UNAVAILABLE to CreateBlockMotionDetector errors; fixed SHIFTED prose to >=)
>
> **Concept:** [C_MOT](./motion_analysis.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md), [SP_TAC](./temporal_accumulation.sp.md) (consumes `BlockMotionConfig` + `BlockMaskResult`)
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
- `overlap_ratio >= min_overlap_ratio` (інакше кадр відкидається, не класифікується як SHIFTED)

### 01_02. BlockMotionConfig  {#SP_MOT_01_02}

Конфігурація streaming block-motion-gate. Дефолтний стан — `enabled=False` (no-op),
поточна поведінка `RollingAccumulator` зберігається.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Майстер-вимикач детектора. Якщо false — детектор не створюється, акумулятор працює як раніше |
| block_size | int | yes | 8 | ∈ {4, 8, 16, 32} | Розмір блока (у downscaled-пікселях). Менший = детальніша маска, більший = швидше і стабільніше |
| downscale | int | yes | 4 | ∈ {1, 2, 4, 8} | Фактор зменшення кадру перед blur+diff. Маска апсемплиться NEAREST до повного розміру |
| diff_threshold | float | yes | 0.04 | 0.001..0.5 | Поріг для block-mean absolute difference (на нормалізованій grayscale-шкалі [0,1]). Блок > поріг → motion |
| blur_sigma | float | yes | 1.0 | 0.0..3.0 | σ Gaussian-блюру перед diff (давить сенсорний шум). 0.0 — без блюру |
| dilate_blocks | int | yes | 1 | 0..4 | Радіус морфологічної дилатації блочної маски (на блочній сітці, не пікселях). 0 — без дилатації; 1 — на один блок з усіх боків (запобігає leakage руху через межу блока в сусідній static-блок) |
| ref_alpha | float | yes | 0.1 | 0.001..1.0 | Швидкість адаптації внутрішнього EMA-reference у static-блоках. Менше = повільніше згладжування (краще ловить slow drift), більше = швидше (terпиміше до плавних змін освітлення) |

Invariants:
- Якщо `enabled == false` — інші поля валідуються, але детектор не створюється.
- Усі операції — чиста NumPy + OpenCV core. Залежність від `opencv-contrib-python` не потрібна.
- Зміна будь-якого поля під час активного streaming → пересоздання детектора з нуля
  (`small_ref` скидається, перший кадр після зміни віддає порожню маску).

### 01_03. BlockMaskResult  {#SP_MOT_01_03}

Streaming per-frame результат block-motion-детектора.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| mask | ndarray[H, W] | yes | — | dtype: bool; shape == frame.shape[:2] | True = піксель належить блоку з виявленим рухом; False = static-блок |
| motion_ratio | float | yes | — | ∈ [0.0, 1.0] | Частка motion-блоків у кадрі (для діагностики / UI) |
| is_warmup | bool | yes | — | — | True лише для першого кадру (нема `small_prev`); споживач має проігнорувати маску |

Invariants:
- `mask.shape == (H, W)`, де H, W — розмір вхідного кадру (не downscaled).
- Якщо `is_warmup == True` — `mask` повертається повністю false (порожня), споживач так само повинен її проігнорувати або трактувати як «нічого не рухається». Warmup триває рівно один кадр (поки `small_ref` не ініціалізовано).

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

### 02_02. CreateBlockMotionDetector  {#SP_MOT_02_02}

Purpose: Фабрика per-stream stateful блочного frame-diff детектора. Виклик
відбувається раз на старт стріму; повертається об'єкт із методом
`apply(frame) → BlockMaskResult`.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| config | BlockMotionConfig | yes | `config.enabled == true` |

Output:
| Field | Type | Description |
|-------|------|-------------|
| detector | BlockMotionDetector | Stateful об'єкт із method `apply(frame: ndarray) → BlockMaskResult` |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| MOTION_DETECTOR_UNAVAILABLE | `BlockMotionDetector` сконструйовано з `config.enabled == false` (guard у конструкторі) | Не створювати детектор при вимкненому гейті — фабрика повертає None для `enabled == false` |

Processing logic (pseudocode):

    FUNCTION CreateBlockMotionDetector(config):
        IF NOT config.enabled:
            RETURN None
        RETURN BlockMotionDetector(config, small_prev=None)

BlockMotionDetector.apply(frame) pseudocode:

    FUNCTION apply(frame_rgb_uint8):
        H, W = frame.shape[:2]

        # 1) preprocess: gray → blur → downscale
        gray = cv2.cvtColor(frame, COLOR_RGB2GRAY)          # uint8 (H, W)
        IF config.blur_sigma > 0:
            gray = cv2.GaussianBlur(gray, ksize=0,
                                    sigmaX=config.blur_sigma)
        D = config.downscale
        IF D > 1:
            small = cv2.resize(gray, (W // D, H // D),
                               interpolation=INTER_AREA)
        ELSE:
            small = gray
        # small : uint8 (Hs, Ws) where Hs = H // D, Ws = W // D
        small_f = small.astype(float32)

        # 2) first frame — initialize EMA reference, return empty mask
        IF small_ref IS None:
            small_ref = small_f                              # float32 (Hs, Ws)
            empty = np.zeros((H, W), dtype=bool)
            RETURN BlockMaskResult(mask=empty, motion_ratio=0.0,
                                   is_warmup=True)

        # 3) diff current vs EMA reference (NOT previous frame)
        diff = ABS(small_f - small_ref)                     # float32 (Hs, Ws)
        B = config.block_size
        # Trim to B-aligned grid so each output cell averages a full block.
        Hb, Wb = Hs // B, Ws // B
        diff_trim = diff[:Hb*B, :Wb*B]
        block_mean = cv2.resize(diff_trim, (Wb, Hb),
                                interpolation=INTER_AREA)   # exact block mean

        # 4) threshold (compare on 0..1 scale)
        threshold_pixel = config.diff_threshold * 255
        block_mask = block_mean > threshold_pixel           # bool (Hb, Wb)

        # 5) optional dilation on block grid (default 1: prevents leakage
        #    of edge-of-motion ghosts into the static-side neighbour block)
        IF config.dilate_blocks > 0:
            k = config.dilate_blocks
            kern = np.ones((2k+1, 2k+1), dtype=uint8)
            block_mask = cv2.dilate(block_mask.astype(uint8), kern) > 0

        # 6) update reference:
        #    - motion blocks  → ref hard-resets to current (no contamination
        #      from the moving object)
        #    - static blocks  → ref slowly tracks scene via EMA with
        #      α = ref_alpha (so slow drift accumulates in `diff` until it
        #      crosses threshold — catches sub-threshold creep that
        #      previous-frame-only could not see)
        mask_small = cv2.resize(block_mask.astype(uint8), (Ws, Hs),
                                interpolation=INTER_NEAREST).astype(bool)
        α = config.ref_alpha
        ema = (1 - α) * small_ref + α * small_f
        small_ref = WHERE(mask_small, small_f, ema)         # float32 (Hs, Ws)

        # 7) upscale block mask back to full resolution (NEAREST)
        mask = cv2.resize(block_mask.astype(uint8), (W, H),
                          interpolation=INTER_NEAREST).astype(bool)

        RETURN BlockMaskResult(mask=mask,
                               motion_ratio=float(block_mask.mean()),
                               is_warmup=False)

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
| block_size ∈ {4, 8, 16, 32} | BlockMotionConfig | must |
| downscale ∈ {1, 2, 4, 8} | BlockMotionConfig | must |
| diff_threshold ∈ [0.001, 0.5] | BlockMotionConfig | must |
| blur_sigma ∈ [0.0, 3.0] | BlockMotionConfig | must |
| dilate_blocks ∈ [0, 4] | BlockMotionConfig | must |
| ref_alpha ∈ [0.001, 1.0] | BlockMotionConfig | must |

## 04. Verification Criteria  {#SP_MOT_04}

### 04_01. Functional Expectations  {#SP_MOT_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| AnalyzeMotion | Static scene | Два майже ідентичних кадри | motion_class = STATIC |
| AnalyzeMotion | Global shift | Кадри зі зміщенням 10px вправо | motion_class = SHIFTED, displacement ≈ (10, 0), overlap_roi ≠ null |
| AnalyzeMotion | Local motion | Один об'єкт рухається, фон статичний | motion_class = LOCAL_MOTION, static_mask ≠ null, static_ratio > 0.7 |
| AnalyzeMotion | Shift too large | Зміщення > 50% кадру | overlap_ratio < min_overlap_ratio → кадр не класифікується як SHIFTED, fallback до LOCAL_MOTION |
| AnalyzeMotion | Different sizes | Кадри різних розмірів | DIMENSION_MISMATCH |
| CreateBlockMotionDetector | Disabled | config.enabled = false | Повертає None |
| CreateBlockMotionDetector | Enabled | config.enabled = true | Повертає `BlockMotionDetector` instance |
| BlockMotionDetector.apply | First frame | `small_ref` відсутній | mask = all-False, is_warmup = True; `small_ref` ініціалізується поточним кадром |
| BlockMotionDetector.apply | Identical frames | Той самий кадр двічі | motion_ratio ≈ 0.0, is_warmup = False (з другого кадру) |
| BlockMotionDetector.apply | Local motion | Між кадрами рухається об'єкт у частині сцени | motion_ratio > 0; mask покриває область об'єкта (з точністю до блока + dilate) |
| BlockMotionDetector.apply | Whole-scene change | Кадри зі значним глобальним зсувом / зміною освітлення | motion_ratio близько до 1.0 (всі блоки motion) |
| BlockMotionDetector.apply | Mask shape | будь-який кадр | mask.shape == frame.shape[:2] незалежно від downscale/block_size |
| BlockMotionDetector.apply | Slow sub-threshold drift | Сцена повільно дрейфує на 0.5 px/frame протягом N кадрів | EMA-reference відстає від поточного → кумулятивна різниця перевищує threshold; mask вмикається. Previous-frame-only детектор такий рух не помічав |
| BlockMotionDetector.apply | Reference recovery after motion | Після кількох motion-кадрів сцена стає статичною | `small_ref` був скинутий до `small_f` у motion-блоках; одразу після стабілізації motion_ratio → 0 без затримки |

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
| 2026-05-24 | v1.1 — Added Streaming Motion Gate: MotionGateConfig [SP_MOT_01_02], ZoneMaskResult [SP_MOT_01_03], GlobalMotionFlag [SP_MOT_01_04]; new contracts CreateZoneMotionDetector [SP_MOT_02_02] and CreateGlobalMotionDetector [SP_MOT_02_03]; validation rules and verification criteria for the new entities |
| 2026-05-24 | v1.2 — **Replaced** streaming motion-gate entirely with a single block frame-diff detector. Old structures `MotionGateConfig`, `ZoneMaskResult`, `GlobalMotionFlag` and contracts `CreateZoneMotionDetector` / `CreateGlobalMotionDetector` removed. New structures `BlockMotionConfig` [SP_MOT_01_02], `BlockMaskResult` [SP_MOT_01_03]; new contract `CreateBlockMotionDetector` [SP_MOT_02_02]. SP_MOT_01_04 / SP_MOT_02_03 deleted (IDs not reused). Drops dependency on `opencv-contrib-python` and on `cv2.bgsegm`. Trade-off: rough block boundaries on block grid are acceptable per task framing |
| 2026-05-24 | v1.3 — Reference switched from "previous frame" to a self-maintained EMA reference (`small_ref`): static blocks slowly track scene via α=`ref_alpha`, motion blocks hard-reset ref to current. Catches slow sub-threshold drift that previous-frame-only diff missed (root cause of residual ghosting in accumulator output). New config field `ref_alpha` (default 0.1). `dilate_blocks` default 0 → 1 to suppress edge-leakage of motion into static-side neighbour blocks. State field renamed `small_prev` → `small_ref` |
| 2026-06-21 | v1.4 — [PL_REFACTOR propagate] Added `MOTION_DETECTOR_UNAVAILABLE` to the CreateBlockMotionDetector (SP_MOT_02_02) Errors table — raised by the `BlockMotionDetector` constructor guard when `config.enabled == false` (`motion.py:124-127`); table previously stated "no errors". Fixed SHIFTED-classification prose (SP_MOT_01_01 §rules) from strict `overlap_ratio > min_overlap_ratio` to `>=`, matching `motion.py:64` and the spec's own verification table |
