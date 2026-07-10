# Webcam Image Upscale — Specification  {#SP_WUS}

> **Code:** SP_WUS
> **Status:** draft
> **Created:** 2026-05-20
> **Updated:** 2026-07-10 (v2.5 — StreamConfig.target_fps споживається як стеля fps обробки; попередня v2.4 — retired batch-era error codes)
>
> **Concept:** [C_WUS](./webcam_upscale.concept.md)
> **Depends on specs:** none
> **Used by specs:** [SP_CAM](./camera_configurator.sp.md), [SP_PCR](./pre_correction.sp.md), [SP_MOT](./motion_analysis.sp.md), [SP_TAC](./temporal_accumulation.sp.md), [SP_DBL](./deblur.sp.md), [SP_SUP](./spatial_upscale.sp.md), [SP_FFT](./fft_filter.sp.md), [SP_AIC](./ai_correction.sp.md)
> **Plan:** [webcam_upscale.plan.md](./webcam_upscale.plan.md)
>
> Специфікація структур даних, контрактів та правил валідації для піпелайну
> обробки відео потоку з камер з підвищенням якості зображення.
> Підтримує batch та video stream режими з опціональними етапами обробки.

## 01. Data Structures  {#SP_WUS_01}

> Implements: [C_WUS_02](./webcam_upscale.concept.md#C_WUS_02)

### 01_01. Frame  {#SP_WUS_01_01}

Одиничний кадр зображення — базова одиниця даних у піпелайні.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| pixels | ndarray[H, W, C] | yes | — | dtype: uint8 or float32; C ∈ {1, 3}; H > 0, W > 0 | Піксельні дані (grayscale або RGB) |
| width | int | yes | — | > 0 | Ширина в пікселях |
| height | int | yes | — | > 0 | Висота в пікселях |
| channels | int | yes | — | 1 or 3 | Кількість каналів (1 = grayscale, 3 = RGB) |
| timestamp | float | yes | — | ≥ 0 | Час захоплення (секунди від початку сесії) |
| source_id | string | yes | — | non-empty | Ідентифікатор джерела (камера або файл) |

Invariants:
- `pixels.shape == (height, width, channels)`
- Якщо `dtype == uint8`: значення пікселів ∈ [0, 255]
- Якщо `dtype == float32`: значення пікселів ∈ [0.0, 1.0]
- `width` та `height` відповідають фактичним розмірам `pixels`

### 01_02. FrameBuffer    {#SP_WUS_01_02}

> Див. [SP_TAC](./temporal_accumulation.sp.md) — FrameBuffer

### 01_03. MotionResult    {#SP_WUS_01_03}

> Див. [SP_MOT](./motion_analysis.sp.md) — MotionResult

### 01_04. AccumulationConfig    {#SP_WUS_01_04}

> Див. [SP_TAC](./temporal_accumulation.sp.md) — AccumulationConfig

### 01_05. AccumulationResult    {#SP_WUS_01_05}

> Див. [SP_TAC](./temporal_accumulation.sp.md) — AccumulationResult

### 01_06. UpscaleConfig    {#SP_WUS_01_06}

> Див. [SP_SUP](./spatial_upscale.sp.md) — UpscaleConfig

### 01_07. UpscaleResult    {#SP_WUS_01_07}

> Див. [SP_SUP](./spatial_upscale.sp.md) — UpscaleResult

### 01_08. RestorationConfig    {#SP_WUS_01_08}

> Див. [SP_DBL](./deblur.sp.md) — RestorationConfig

### 01_09. FocusMeasure    {#SP_WUS_01_09}

> Див. [SP_DBL](./deblur.sp.md) — FocusMeasure

### 01_10. PSFEstimate    {#SP_WUS_01_10}

> Див. [SP_DBL](./deblur.sp.md) — PSFEstimate

### 01_11. RestorationResult    {#SP_WUS_01_11}

> Див. [SP_DBL](./deblur.sp.md) — RestorationResult

### 01_12. QualityMetrics  {#SP_WUS_01_12}

Результат оцінки якості зображення.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| psnr | float or null | no | null | > 0.0 dB, якщо задано | Peak Signal-to-Noise Ratio |
| ssim | float or null | no | null | ∈ [0.0, 1.0], якщо задано | Structural Similarity Index |
| lpips | float or null | no | null | ≥ 0.0, якщо задано | Perceptual distance (менше = краще) |
| brisque | float or null | no | null | ≥ 0.0, якщо задано | Blind/Referenceless ISQ (менше = краще) |
| niqe | float or null | no | null | ≥ 0.0, якщо задано | Natural Image Quality (менше = краще) |

Invariants:
- Якщо є reference image: `psnr`, `ssim`, `lpips` обчислюються
- Якщо reference відсутній: `psnr`, `ssim`, `lpips` = null; обчислюються лише `brisque`, `niqe`
- Мінімум одна метрика повинна бути обчислена (не всі null)

### 01_13. PipelineMode  {#SP_WUS_01_13}

Перелік режимів піпелайну для порівняльного дослідження.

Values:
| Value | Temporal stage | Restoration stage | Spatial stage | Description |
|-------|---------------|-------------------|---------------|-------------|
| BASELINE | skip (1 кадр) | skip | BICUBIC | Контрольний рівень |
| SHADER_ONLY | skip (1 кадр) | skip | Shader-compatible SR | Однокадровий shader-compatible baseline |
| TEMPORAL_ONLY | N кадрів → accumulation | skip | BICUBIC | Тільки часове накопичення |
| TEMPORAL_SHADER | N кадрів → accumulation | skip | Shader-compatible SR | Накопичення + shader-compatible upscale |
| NEURAL_ONLY | skip (1 кадр) | skip | Neural SR | Тільки нейромережа |
| HYBRID | N кадрів → accumulation | skip | Neural SR | Накопичення + нейромережа |
| MFSR | N кадрів → subpixel + fusion | skip | — | Класичний мультифреймовий SR |
| MFSR_NEURAL | N кадрів → subpixel | skip | Neural SR | Реєстрація + нейромережа |
| DEBLUR_UPSCALE | N кадрів → accumulation | DeBlur | Neural SR | Відновлення різкості перед SR |
| FFT_UPSCALE | N кадрів → accumulation | FFT enhance | Neural SR | Частотне підсилення перед SR |
| FULL_RESTORE | N кадрів → accumulation | DeBlur + FFT | Neural SR | Максимальний відновлювальний піпелайн |

Invariants:
- BASELINE, SHADER_ONLY та NEURAL_ONLY не використовують FrameBuffer (frame_count = 1)
- SHADER_ONLY та TEMPORAL_SHADER потребують shader-compatible `upscale.method`
- MFSR не має окремого Spatial Upscaler — SR відбувається всередині fusion
- MFSR_NEURAL потребує і субпіксельної реєстрації, і нейромережі
- TEMPORAL_SHADER потребує accumulation і не вимагає restoration
- DEBLUR_UPSCALE потребує accumulation + restoration(deblur_method ≠ NONE)
- FFT_UPSCALE потребує accumulation + restoration(fft_enhance ≠ NONE)
- FULL_RESTORE потребує accumulation + restoration(deblur_method ≠ NONE AND fft_enhance ≠ NONE)

### 01_14. PipelineConfig  {#SP_WUS_01_14}

Повна конфігурація одного запуску піпелайну. Підтримує два механізми конфігурації:
- **Legacy mode** — через `PipelineMode` enum (зворотна сумісність)
- **Flexible stages** — через `PipelineStageFlags` + per-stage configs (новий, рекомендований)

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| mode | PipelineMode or null | no | null | — | Legacy: фіксований режим. null = використовувати stages |
| stages | PipelineStageFlags | no | null | Обов'язковий якщо mode == null | Прапорці увімкнених етапів |
| source | FrameSourceConfig | yes | — | — | Конфігурація джерела кадрів |
| stream | StreamConfig | no | null | — | Конфігурація video stream mode (null = batch) |
| camera | CameraConfig | no | null | Застосовується лише при source.type == CAMERA | Налаштування камери |
| pre_correction | PreCorrectionConfig | no | null | — | Конфігурація software pre-correction [2] |
| motion_threshold | float | yes | 0.02 (MAE) / 0.95 (SSIM) | > 0.0 | Поріг детекції руху |
| motion_method | enum(MAE, SSIM) | no | MAE | — | Метрика руху |
| min_overlap_ratio | float | no | 0.5 | ∈ (0.0, 1.0) | Мін. частка overlap ROI для SHIFTED |
| static_pixel_threshold | float | no | 0.05 | > 0.0 | Поріг різниці пікселів для маски LOCAL_MOTION |
| accumulation | AccumulationConfig | no | null | — | Конфігурація накопичення [4] |
| restoration | RestorationConfig | no | null | — | Конфігурація DeBlur [5] |
| upscale | UpscaleConfig | no | null | — | Конфігурація апскейлу [6] |
| fft_filter | FFTFilterConfig | no | null | — | Конфігурація пост-апскейл FFT [7] |
| ai_correction | AICorrectionConfig | no | null | — | Конфігурація AI корекції [8] |
| reference_image_path | string or null | no | null | Файл має існувати, якщо задано | Ground truth HR зображення |

Invariants:
- `mode != null` XOR `stages != null` — рівно один механізм конфігурації
- **Legacy mode invariants** (коли mode != null):
  - Якщо `mode ∈ {BASELINE, SHADER_ONLY, NEURAL_ONLY}`: `accumulation` та `restoration` ігноруються
  - Якщо `mode` потребує накопичення: `accumulation` обов'язковий
  - Якщо `mode ∈ {MFSR, MFSR_NEURAL}`: `accumulation.strategy == SUBPIXEL`
  - Якщо `mode ∈ {SHADER_ONLY, TEMPORAL_SHADER}`: `upscale.method ∈ {FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT}`
- **Flexible stages invariants** (коли stages != null):
  - `stages.accumulation == true` → `accumulation` config обов'язковий
  - `stages.deblur == true` → `restoration` config обов'язковий з `deblur_method ≠ NONE`
  - `stages.upscale == true` → `upscale` config обов'язковий
  - `stages.fft_filter == true` → `fft_filter` config обов'язковий
  - `stages.ai_correction == true` → `ai_correction` config обов'язковий
  - `stages.pre_correction == true` → `pre_correction` config обов'язковий
  - `stream.enabled == true` → source.type ∈ {CAMERA, IP_CAMERA}

### 01_15. FrameSourceConfig  {#SP_WUS_01_15}

Конфігурація джерела кадрів.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| type | enum(CAMERA, IP_CAMERA, FILE, DIRECTORY) | yes | — | — | Тип джерела |
| camera_index | int | no | 0 | ≥ 0 | Індекс локальної камери (для CAMERA) |
| stream_url | string | no | null | Валідний RTSP або HTTP URL (для IP_CAMERA) | URL потоку IP-камери (напр. `rtsp://user:pass@192.168.1.10:554/stream`, `http://192.168.1.10/video`). URL може містити credentials у userinfo-частині, але в логах, статусах і збережених артефактах має використовуватися лише redacted-подання |
| file_path | string | no | null | Файл має існувати (для FILE) | Шлях до відеофайлу |
| directory_path | string | no | null | Директорія має існувати (для DIRECTORY) | Шлях до директорії з зображеннями |
| max_frames | int | no | 100 | 1..10000 | Максимальна кількість кадрів для захоплення |
| fps_limit | float | no | null | > 0.0, якщо задано | Обмеження FPS (для CAMERA, IP_CAMERA) |
| connection_timeout_sec | float | no | 10.0 | > 0.0 | Таймаут підключення до IP-камери (для IP_CAMERA) |

Invariants:
- Якщо `type == CAMERA`: `camera_index` обов'язковий
- Якщо `type == IP_CAMERA`: `stream_url` обов'язковий, має починатися з `rtsp://` або `http://`
- Якщо `type == FILE`: `file_path` обов'язковий і файл має існувати
- Якщо `type == DIRECTORY`: `directory_path` обов'язковий і директорія має існувати
- Якщо `type == IP_CAMERA` і `stream_url` містить credentials: зовнішні представлення конфігурації (логи, SSE/status payloads, збережені reports/config snapshots) повинні редагувати пароль у вигляді `user:***@host`

### 01_16. CameraConfig    {#SP_WUS_01_16}

> Див. [SP_CAM](./camera_configurator.sp.md) — CameraConfig

### 01_17. CameraCapabilities    {#SP_WUS_01_17}

> Див. [SP_CAM](./camera_configurator.sp.md) — CameraCapabilities

### 01_18. CameraControlInfo    {#SP_WUS_01_18}

> Див. [SP_CAM](./camera_configurator.sp.md) — CameraControlInfo

### 01_19. ComparisonReport  {#SP_WUS_01_19}

Звіт порівняння кількох режимів піпелайну.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| entries | list[ComparisonEntry] | yes | — | ≥ 2 записи | Результати кожного режиму |
| input_description | string | yes | — | non-empty | Опис вхідних даних (джерело, кількість кадрів) |
| primary_metric | enum(PSNR, SSIM, LPIPS, BRISQUE, NIQE) | yes | PSNR | — | Метрика для ранжування |
| best_mode | PipelineMode | yes | — | — | Режим з найкращим значенням primary_metric |

Invariants:
- `len(entries) ≥ 2` (порівняння потребує мінімум двох успішних режимів)
- `best_mode` належить до множини `{e.mode for e in entries}` (best_mode — один з фактично виконаних)
- `input_description` не порожній

### 01_20. ComparisonEntry  {#SP_WUS_01_20}

Один запис у звіті порівняння.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| mode | PipelineMode | yes | — | — | Режим піпелайну |
| metrics | QualityMetrics | yes | — | — | Обчислені метрики |
| processing_time_sec | float | yes | — | ≥ 0.0 | Загальний час обробки |
| output_image_path | string | yes | — | non-empty | Шлях до збереженого HR зображення |

Invariants:
- `processing_time_sec ≥ 0`
- `output_image_path` вказує на фактично збережений файл
- `mode` унікальний в межах одного ComparisonReport (один режим — один запис)

### 01_21. PreCorrectionConfig    {#SP_WUS_01_21}

> Див. [SP_PCR](./pre_correction.sp.md) — PreCorrectionConfig

### 01_22. PreCorrectionResult    {#SP_WUS_01_22}

> Див. [SP_PCR](./pre_correction.sp.md) — PreCorrectionResult

### 01_23. FFTFilterConfig    {#SP_WUS_01_23}

> Див. [SP_FFT](./fft_filter.sp.md) — FFTFilterConfig

### 01_24. FFTFilterResult    {#SP_WUS_01_24}

> Див. [SP_FFT](./fft_filter.sp.md) — FFTFilterResult

### 01_25. AICorrectionConfig    {#SP_WUS_01_25}

> Див. [SP_AIC](./ai_correction.sp.md) — AICorrectionConfig

### 01_26. AICorrectionResult    {#SP_WUS_01_26}

> Див. [SP_AIC](./ai_correction.sp.md) — AICorrectionResult

### 01_27. PipelineStageFlags  {#SP_WUS_01_27}

Прапорці увімкнення/вимкнення етапів піпелайну. Замінює фіксований PipelineMode
гнучкою комбінацією етапів.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| camera_config | bool | no | false | — | [1] Adaptive Camera Configuration |
| pre_correction | bool | no | false | — | [2] Software Pre-Correction |
| motion_analysis | bool | no | true | — | [3] Motion Analysis (вимкнення = single-frame mode) |
| accumulation | bool | no | true | — | [4] Temporal Accumulation (потребує motion_analysis) |
| deblur | bool | no | false | — | [5] DeBlur |
| upscale | bool | no | true | — | [6] Spatial Upscale |
| fft_filter | bool | no | false | — | [7] Post-upscale FFT Filter |
| ai_correction | bool | no | false | — | [8] AI Correction |

Invariants:
- `camera_config == true` → source.type повинен бути CAMERA (для інших типів джерел camera_config ігнорується)
- `accumulation == true` → `motion_analysis` повинен бути `true`
- `deblur == true` → відповідний `RestorationConfig` (без fft_enhance) обов'язковий
- `fft_filter == true` → відповідний `FFTFilterConfig` обов'язковий
- `ai_correction == true` → відповідний `AICorrectionConfig` обов'язковий
- Мінімальний піпелайн (всі false): capture → display (raw passthrough)

### 01_28. StreamConfig  {#SP_WUS_01_28}

Конфігурація режиму обробки відео потоку.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Video stream mode (false = batch mode) |
| accumulation_window | int | no | 6 | 2..30 | Розмір ковзного вікна для stream accumulation |
| accumulation_strategy | enum(EMA, ROLLING_MEAN, ROLLING_WEIGHTED, ROLLING_SUBPIXEL) | no | EMA | — | Стратегія інкрементального накопичення |
| ema_alpha | float | no | 0.3 | ∈ (0.0, 1.0) | Коефіцієнт EMA (більше = більша вага нового кадру) |
| input_queue_capacity | int | no | 3 | 1..10 | Ємність черги між capture та processing threads |
| target_fps | float | no | 15.0 | 0.0 (без стелі) або ≥ 5.0 | [TD_20260710_dead-target-fps] Стеля fps ОБРОБКИ: кадри понад target дропаються до пайплайну (`_processing_loop` пейсинг, hot-updatable; економія CPU на слабких машинах). 0 = без обмеження. Пейсинг захоплення камери — окремо (`source.fps_limit`) 
| motion_gate | MotionGateConfig | no | MotionGateConfig() (all NONE) | — | Опціональний motion-gate для RollingAccumulator. Детальна структура — [SP_MOT_01_02](./motion_analysis.sp.md#SP_MOT_01_02) |
| ema_adaptive_threshold | AdaptiveEmaThresholdConfig | no | AdaptiveEmaThresholdConfig() (enabled=false) | — | Per-pixel адаптивний поріг для EMA-стратегії. Детальна структура — [SP_TAC_01_04](./temporal_accumulation.sp.md#SP_TAC_01_04) |

Invariants:
- `enabled == false` → batch mode, всі інші поля ігноруються
- `accumulation_strategy == EMA` → `accumulation_window` ігнорується (EMA не потребує вікна)
- `ema_alpha` використовується лише при `accumulation_strategy == EMA`
- `accumulation_strategy == ROLLING_SUBPIXEL` → вихідне зображення 2× від вхідного (subpixel SR fusion), потребує `accumulation_window ≥ 2`
- Всі стратегії використовують **chroma-aware denoising**: RGB → YCrCb, luma (Y) акумулюється з α, chroma (Cr, Cb) з α × 0.25 (в 4× сильніше згладжування кольоровості), результат конвертується назад у RGB
- `motion_gate` за замовчуванням has `zone_method=NONE, global_method=NONE` — поведінка не змінюється для існуючих користувачів. Поведінка з активним gate описана в [SP_TAC_02_02](./temporal_accumulation.sp.md#SP_TAC_02_02)
- `ema_adaptive_threshold` застосовується лише при `accumulation_strategy == EMA`; за замовчуванням `enabled=false` (EMA побітово незмінна). Деталі — [SP_TAC_01_04](./temporal_accumulation.sp.md#SP_TAC_01_04)

## 02. Contracts  {#SP_WUS_02}

### 02_01. QueryCameraCapabilities    {#SP_WUS_02_01}

> Див. [SP_CAM](./camera_configurator.sp.md) — QueryCameraCapabilities

### 02_02. ConfigureCamera    {#SP_WUS_02_02}

> Див. [SP_CAM](./camera_configurator.sp.md) — ConfigureCamera

### 02_03. CaptureFrames  {#SP_WUS_02_03}

Purpose: Захоплення послідовності кадрів із джерела.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| config | FrameSourceConfig | yes | Валідна конфігурація |

Output:
| Field | Type | Description |
|-------|------|-------------|
| frames | list[Frame] | Захоплені кадри |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| SOURCE_UNAVAILABLE | Камера не знайдена, файл не існує, або IP-камера недоступна | Перевірити конфігурацію джерела |
| STREAM_CONNECTION_FAILED | Не вдалося підключитися до RTSP/HTTP потоку IP-камери (таймаут або auth error) | Перевірити URL, мережу, логін/пароль |
| CAPTURE_FAILED | Помилка під час захоплення (камера відключена, пошкоджений файл, обрив потоку) | Повторити або змінити джерело |
| EMPTY_SOURCE | Джерело не повернуло жодного кадру | Перевірити, що камера дає зображення або файл не порожній |

Processing logic (pseudocode):

    FUNCTION CaptureFrames(config):
        IF config.type == CAMERA:
            source = OPEN_CAMERA(config.camera_index)
        ELSE IF config.type == IP_CAMERA:
            source = OPEN_STREAM(config.stream_url, timeout=config.connection_timeout_sec)
            IF source IS NULL OR NOT source.IS_OPENED: RAISE STREAM_CONNECTION_FAILED
        ELSE IF config.type == FILE:
            source = OPEN_VIDEO_FILE(config.file_path)
        ELSE IF config.type == DIRECTORY:
            source = OPEN_IMAGE_DIRECTORY(config.directory_path)
        IF source IS NULL: RAISE SOURCE_UNAVAILABLE

        frames = []
        frame_count = 0
        WHILE frame_count < config.max_frames:
            frame = source.READ_NEXT()
            IF frame IS NULL: BREAK
            IF config.fps_limit AND elapsed < 1/fps_limit: WAIT
            frames.APPEND(frame)
            frame_count += 1

        source.CLOSE()
        IF frames IS EMPTY: RAISE EMPTY_SOURCE
        RETURN frames

### 02_04. AnalyzeMotion    {#SP_WUS_02_04}

> Див. [SP_MOT](./motion_analysis.sp.md) — AnalyzeMotion

### 02_05. AccumulateFrames    {#SP_WUS_02_05}

> Див. [SP_TAC](./temporal_accumulation.sp.md) — AccumulateFrames

### 02_06. MeasureFocus    {#SP_WUS_02_06}

> Див. [SP_DBL](./deblur.sp.md) — MeasureFocus

### 02_07. EstimatePSF    {#SP_WUS_02_07}

> Див. [SP_DBL](./deblur.sp.md) — EstimatePSF

### 02_08. RestoreImage    {#SP_WUS_02_08}

> Див. [SP_DBL](./deblur.sp.md) — RestoreImage

### 02_09. UpscaleImage    {#SP_WUS_02_09}

> Див. [SP_SUP](./spatial_upscale.sp.md) — UpscaleImage

### 02_10. EvaluateQuality  {#SP_WUS_02_10}

Purpose: Обчислення метрик якості для результату апскейлу.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| reference | ndarray[H, W, C] or null | no | Якщо задано — ті ж розміри, що й image |

Output:
| Field | Type | Description |
|-------|------|-------------|
| metrics | QualityMetrics | Обчислені метрики |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| DIMENSION_MISMATCH | reference задано, але має інші розміри, ніж image | Переконатися, що reference має ті ж розміри, що й output |

Processing logic (pseudocode):

    FUNCTION EvaluateQuality(image, reference):
        metrics = QualityMetrics()

        IF reference IS NOT NULL:
            IF image.shape != reference.shape: RAISE DIMENSION_MISMATCH
            metrics.psnr = COMPUTE_PSNR(image, reference)
            metrics.ssim = COMPUTE_SSIM(image, reference)
            metrics.lpips = COMPUTE_LPIPS(image, reference)

        metrics.brisque = COMPUTE_BRISQUE(image)
        metrics.niqe = COMPUTE_NIQE(image)

        RETURN metrics

### 02_11. RunPipeline  {#SP_WUS_02_11}

Purpose: Запуск повного піпелайну: захоплення → детекція → накопичення → відновлення → апскейл → оцінка.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| config | PipelineConfig | yes | Валідна конфігурація |

Output:
| Field | Type | Description |
|-------|------|-------------|
| upscale_result | UpscaleResult or null | HR зображення та метадані (null якщо upscale вимкнений) |
| metrics | QualityMetrics | Метрики якості |
| accumulation_result | AccumulationResult or null | Результат накопичення (null для single-frame mode) |
| restoration_result | RestorationResult or null | Результат відновлення (null якщо deblur не задано) |
| fft_result | FFTFilterResult or null | Результат пост-апскейл FFT фільтрації (null якщо fft_filter вимкнений) |
| ai_result | AICorrectionResult or null | Результат AI корекції (null якщо ai_correction вимкнений) |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| ~~INSUFFICIENT_USABLE_FRAMES~~ | _(removed with batch mode 2026-06-07 — RunPipeline has no implementation; no src raises this code)_ | — |
| (all errors from sub-contracts) | — | Помилки з ConfigureCamera, CaptureFrames, AnalyzeMotion, AccumulateFrames, RestoreImage, UpscaleImage, ApplyFFTFilter, AICorrectImage, EvaluateQuality пропагуються |

Processing logic (pseudocode):

    FUNCTION RunPipeline(config):
        // Resolve stage flags (legacy mode → stage flags conversion)
        stages = config.stages
        IF stages IS NULL AND config.mode IS NOT NULL:
            stages = RESOLVE_MODE_TO_STAGES(config.mode)

        // 0. Configure camera (if live source and stage enabled)
        IF config.source.type == CAMERA AND stages.camera_config AND config.camera IS NOT NULL AND config.camera.enabled:
            ConfigureCamera(config.source.camera_index, config.camera)

        // 1. Capture
        frames = CaptureFrames(config.source)

        // 1.5. Pre-correction (stage [2])
        IF stages.pre_correction AND config.pre_correction IS NOT NULL AND config.pre_correction.enabled:
            corrected_frames = []
            FOR frame IN frames:
                pc_result = PreCorrectImage(TO_FLOAT32(frame.pixels), config.pre_correction)
                corrected_frames.APPEND(Frame(pixels=pc_result.image, ...frame))
            frames = corrected_frames

        // 2. Analyze motion & collect usable frames (if accumulation needed)
        IF stages.accumulation AND stages.motion_analysis:
            reference = frames[0]
            accepted = []    // (frame, mask_or_null) tuples
            smallest_roi = null  // track smallest overlap ROI across SHIFTED frames

            // 2a. Classify each frame
            FOR frame IN frames[1:]:
                result = AnalyzeMotion(reference, frame,
                    config.motion_threshold, config.motion_method,
                    config.min_overlap_ratio, config.static_pixel_threshold)

                IF result.motion_class == STATIC:
                    accepted.APPEND((frame, null))

                ELSE IF result.motion_class == SHIFTED:
                    roi = result.overlap_roi
                    // Track the intersection of all SHIFTED ROIs
                    IF smallest_roi IS NULL:
                        smallest_roi = roi
                    ELSE:
                        smallest_roi = INTERSECT_ROIS(smallest_roi, roi)
                    accepted.APPEND((frame, null))  // will be cropped later

                ELSE IF result.motion_class == LOCAL_MOTION:
                    accepted.APPEND((frame, result.static_mask))

            IF len(accepted) < 1: RAISE INSUFFICIENT_USABLE_FRAMES

            // 2b. Normalize dimensions: if any SHIFTED → crop ALL frames to smallest_roi
            masks = []
            IF smallest_roi IS NOT NULL:
                normalized = [Frame(pixels=CROP(reference.pixels, smallest_roi), ...)]
                FOR (frame, mask) IN accepted:
                    cropped = Frame(pixels=CROP(frame.pixels, smallest_roi), ...)
                    normalized.APPEND(cropped)
                    IF mask IS NOT NULL:
                        masks.APPEND(CROP(mask, smallest_roi))
                    ELSE:
                        masks.APPEND(null)
                usable_frames = normalized
            ELSE:
                usable_frames = [reference] + [f FOR (f, _) IN accepted]
                masks = [null] + [m FOR (_, m) IN accepted]

            // Masks: null list if all masks are null (no LOCAL_MOTION)
            IF ALL(m IS NULL FOR m IN masks):
                masks = null

            IF len(usable_frames) < 2: RAISE INSUFFICIENT_USABLE_FRAMES

            // 3. Accumulate (with optional mask awareness)
            accum_result = AccumulateFrames(usable_frames, config.accumulation, masks)
            input_image = accum_result.image
        ELSE:
            accum_result = null
            input_image = TO_FLOAT32(frames[0].pixels)

        // 4. Restore — DeBlur only (stage [5], if configured)
        restoration_result = null
        IF stages.deblur AND config.restoration IS NOT NULL AND config.restoration.enabled:
            psf = null
            IF config.restoration.deblur_method IN {WIENER, RICHARDSON_LUCY}:
                psf = EstimatePSF(input_image, config.restoration.psf_estimation,
                                  config.restoration.psf_kernel_size,
                                  config.restoration.psf_sigma,
                                  config.restoration.psf_radius)
            restoration_result = RestoreImage(input_image, config.restoration, psf)
            input_image = restoration_result.image

        // 5. Upscale (stage [6])
        upscale_result = null
        IF stages.upscale AND config.upscale IS NOT NULL:
            upscale_result = UpscaleImage(input_image, config.upscale)
            input_image = upscale_result.image
        ELSE:
            // No upscale — pass through
            upscale_result = null

        // 6. FFT filter (stage [7], post-upscale)
        fft_result = null
        IF stages.fft_filter AND config.fft_filter IS NOT NULL AND config.fft_filter.enabled:
            fft_result = ApplyFFTFilter(input_image, config.fft_filter)
            input_image = fft_result.image

        // 7. AI correction (stage [8])
        ai_result = null
        IF stages.ai_correction AND config.ai_correction IS NOT NULL AND config.ai_correction.enabled:
            ai_result = AICorrectImage(input_image, config.ai_correction)
            input_image = ai_result.image

        // 8. Evaluate
        reference_image = null
        IF config.reference_image_path IS NOT NULL:
            reference_image = LOAD_IMAGE(config.reference_image_path)
        metrics = EvaluateQuality(input_image, reference_image)

        RETURN (upscale_result, metrics, accum_result, restoration_result, fft_result, ai_result)

### 02_12. CompareModes  {#SP_WUS_02_12}

Purpose: Запуск кількох режимів піпелайну на одних і тих же вхідних даних та порівняння результатів.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| modes | list[PipelineConfig] | yes | ≥ 2 конфігурацій; всі мають однакове source |
| output_dir | string | yes | Директорія для збереження результатів |
| primary_metric | enum(PSNR, SSIM, LPIPS, BRISQUE, NIQE) | no | PSNR | Метрика для ранжування |

Output:
| Field | Type | Description |
|-------|------|-------------|
| report | ComparisonReport | Порівняльний звіт з метриками та best mode |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| TOO_FEW_MODES | len(modes) < 2 | Додати режими для порівняння |
| ~~OUTPUT_DIR_ERROR~~ | _(removed with batch mode 2026-06-07 — CompareModes has no implementation; no src raises this code)_ | — |
| (all errors from RunPipeline) | — | Помилки окремих режимів не зупиняють порівняння — записуються як failed entry |

Processing logic (pseudocode):

    FUNCTION CompareModes(modes, output_dir, primary_metric):
        IF len(modes) < 2: RAISE TOO_FEW_MODES
        ENSURE_DIR(output_dir)

        entries = []
        FOR config IN modes:
            TRY:
                (upscale, metrics, _) = RunPipeline(config)
                path = SAVE_IMAGE(upscale.image, output_dir, config.mode.name)
                entries.APPEND(ComparisonEntry(config.mode, metrics, upscale.processing_time_sec, path))
            CATCH error:
                LOG_WARNING("Mode {config.mode} failed: {error}")

        IF len(entries) < 2: RAISE TOO_FEW_MODES  // all failed

        best = SELECT_BEST(entries, primary_metric)
        description = FORMAT_INPUT_DESCRIPTION(modes[0].source)

        RETURN ComparisonReport(entries, description, primary_metric, best.mode)

### 02_13. PreCorrectImage    {#SP_WUS_02_13}

> Див. [SP_PCR](./pre_correction.sp.md) — PreCorrectImage

### 02_14. ApplyFFTFilter    {#SP_WUS_02_14}

> Див. [SP_FFT](./fft_filter.sp.md) — ApplyFFTFilter

### 02_15. AICorrectImage    {#SP_WUS_02_15}

> Див. [SP_AIC](./ai_correction.sp.md) — AICorrectImage

### 02_16. StartStream  {#SP_WUS_02_16}

Purpose: Запуск режиму обробки відео потоку.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| config | PipelineConfig | yes | stream.enabled == true; source.type ∈ {CAMERA, IP_CAMERA} |

Output:
| Field | Type | Description |
|-------|------|-------------|
| stream_id | string | Ідентифікатор запущеного потоку |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| SOURCE_UNAVAILABLE | Камера недоступна | Перевірити підключення |
| STREAM_ALREADY_RUNNING | Потік вже запущений | Зупинити попередній через StopStream |

Processing logic (pseudocode):

    FUNCTION StartStream(config):
        IF ACTIVE_STREAM EXISTS: RAISE STREAM_ALREADY_RUNNING
        stream_id = GENERATE_ID()

        // Start capture thread
        START_THREAD(CaptureLoop,
            source=config.source,
            queue_capacity=config.stream.input_queue_capacity)

        // Start processing thread
        START_THREAD(ProcessingLoop,
            config=config,
            accumulation_strategy=config.stream.accumulation_strategy,
            window_size=config.stream.accumulation_window)

        // Initialize output double-buffer
        INIT_OUTPUT_BUFFER()

        RETURN stream_id

> **ProcessingLoop per-frame stages.** Each captured frame is processed through the
> configured pipeline stages, with the same `PipelineStageFlags`/config gating as batch
> `RunPipeline`: [2] PreCorrection → [4] rolling accumulation (EMA / window, chroma-aware)
> → **[5] DeBlur** (runs iff `stages.deblur AND config.restoration IS NOT NULL AND
> config.restoration.enabled`; PSF estimated for WIENER/RICHARDSON_LUCY, NONE→GAUSSIAN)
> → [6] Upscale → [7] FFTFilter. Stages not enabled in `PipelineStageFlags` are skipped.
> (Historical note: [5] was once omitted from the stream loop while present in batch —
> this enumeration exists so that drift cannot recur unnoticed.)

### 02_17. StopStream  {#SP_WUS_02_17}

Purpose: Зупинка відео потоку.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| stream_id | string | yes | Має відповідати активному потоку |

Output:
| Field | Type | Description |
|-------|------|-------------|
| stats | StreamStats | Фінальна статистика потоку |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| STREAM_NOT_FOUND | stream_id не відповідає активному потоку | Перевірити ID |

### 02_18. GetStreamFrame  {#SP_WUS_02_18}

Purpose: Неблокуюче отримання поточного обробленого кадру з відео потоку.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| stream_id | string | yes | Має відповідати активному потоку |

Output:
| Field | Type | Description |
|-------|------|-------------|
| frame | ndarray[H, W, C] | Поточний front-buffer кадр (останній повністю оброблений) |
| frame_number | int | Порядковий номер кадру |
| actual_fps | float | Фактична частота виведення (ковзне середнє за останні 30 кадрів) |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| STREAM_NOT_FOUND | stream_id невалідний | Перевірити ID |
| NO_FRAME_YET | Потік запущений, але ще не видав жодного кадру (cold start) | Зачекати або показати raw preview |

## 03. Validation Rules  {#SP_WUS_03}

### 03_01. Input Validation  {#SP_WUS_03_01}

- Frame pixels: dtype повинен бути uint8 або float32; інші типи — reject з INVALID_DTYPE
- Float32 зображення: значення поза [0.0, 1.0] обрізаються (clip) з попередженням в лог
- Uint8 зображення конвертуються в float32 (діапазон [0.0, 1.0]) перед обробкою
- Шляхи до файлів: перевіряються на існування перед обробкою
- PipelineConfig: перехресна валідація mode ↔ accumulation ↔ restoration ↔ upscale (див. invariants у 01_14)

### 03_02. Configuration Validation  {#SP_WUS_03_02}

| Rule | Scope | Severity |
|------|-------|----------|
| mode з накопиченням → accumulation обов'язковий | PipelineConfig | must |
| mode ∈ {MFSR, MFSR_NEURAL} → accumulation.strategy == SUBPIXEL | PipelineConfig | must |
| mode ∈ {DEBLUR_UPSCALE, FFT_UPSCALE, FULL_RESTORE} → restoration обов'язковий, enabled == true | PipelineConfig | must |
| mode ∈ {SHADER_ONLY, TEMPORAL_SHADER} → upscale.method ∈ {FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT} | PipelineConfig | must |
| DEBLUR_UPSCALE → deblur_method ≠ NONE; FFT_UPSCALE → fft_enhance ≠ NONE; FULL_RESTORE → обидва ≠ NONE | PipelineConfig | must |
| method ∈ {REAL_ESRGAN, SWINIR, HAT} → model_path заданий і файл існує | UpscaleConfig | must |
| deblur_method ∈ {NAFNET, RESTORMER} → deblur_model_path заданий і файл існує | RestorationConfig | must |
| deblur_method ∈ {WIENER, RICHARDSON_LUCY} → psf_estimation ≠ NONE (або BLIND) | RestorationConfig | must |
| psf_kernel_size — непарне, 3..51 | RestorationConfig | must |
| homomorphic_gamma_l < homomorphic_gamma_h | RestorationConfig | must |
| bandpass_low_cutoff < bandpass_high_cutoff | RestorationConfig | must |
| frame_count ≥ 2 | AccumulationConfig | must |
| strategy == WEIGHTED → noise_estimation ≠ NONE | AccumulationConfig | must |
| scale_factor ∈ {2, 4} | UpscaleConfig | must |
| enabled == true → model_path заданий і файл існує | AICorrectionConfig | must |
| strength ∈ [0.0, 1.0] | AICorrectionConfig | must |
| homomorphic_gamma_l < homomorphic_gamma_h | FFTFilterConfig | must |
| bandpass_low_cutoff < bandpass_high_cutoff | FFTFilterConfig | must |
| levels_clip_percent ∈ (0.0, 5.0) | PreCorrectionConfig | must |
| stages.accumulation == true → accumulation config обов'язковий | PipelineConfig (flexible) | must |
| stages.deblur == true → restoration config з deblur_method ≠ NONE | PipelineConfig (flexible) | must |
| stream.enabled == true → source.type ∈ {CAMERA, IP_CAMERA} | PipelineConfig | must |
| mode XOR stages — рівно один механізм | PipelineConfig | must |

## 04. State Transitions  {#SP_WUS_04}

### 04_01. FrameBuffer Lifecycle  {#SP_WUS_04_01}

State diagram:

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

### 04_02. Pipeline Execution Lifecycle  {#SP_WUS_04_02}

State diagram (batch mode, кожен етап опціональний):

    [IDLE] --run()--> [CONFIGURING_CAMERA]
    [CONFIGURING_CAMERA] --done/skip()--> [CAPTURING]
    [CAPTURING] --frames_ready()--> [PRE_CORRECTING]
    [PRE_CORRECTING] --done/skip()--> [ANALYZING_MOTION]
    [ANALYZING_MOTION] --usable_frames()--> [ACCUMULATING]
    [ANALYZING_MOTION] --skip/insufficient()--> [DEBLURRING]
    [ACCUMULATING] --done()--> [DEBLURRING]
    [DEBLURRING] --done/skip()--> [UPSCALING]
    [UPSCALING] --done/skip()--> [FFT_FILTERING]
    [FFT_FILTERING] --done/skip()--> [AI_CORRECTING]
    [AI_CORRECTING] --done/skip()--> [EVALUATING]
    [EVALUATING] --done()--> [COMPLETED]
    [any] --error()--> [FAILED]

State diagram (video stream mode):

    [IDLE] --start_stream()--> [STREAM_STARTING]
    [STREAM_STARTING] --capture_thread_ready()--> [STREAMING]
    [STREAMING] --per_frame()--> [STREAMING]  (continuous processing loop)
    [STREAMING] --stop_stream()--> [STREAM_DRAINING]
    [STREAM_DRAINING] --drained()--> [IDLE]
    [STREAMING] --error()--> [STREAM_ERROR]
    [STREAM_ERROR] --recoverable()--> [STREAMING]
    [STREAM_ERROR] --fatal()--> [IDLE]

## 05. Verification Criteria  {#SP_WUS_05}

### 05_01. Functional Expectations  {#SP_WUS_05_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| CaptureFrames | Local camera | Індекс існуючої камери | Список ≥ 1 Frame з валідними полями |
| CaptureFrames | IP camera (RTSP) | Валідний RTSP URL | Список ≥ 1 Frame з валідними полями |
| CaptureFrames | IP camera (HTTP MJPEG) | Валідний HTTP URL потоку | Список ≥ 1 Frame з валідними полями |
| CaptureFrames | IP camera auth failure | Валідний URL з невалідними credentials | STREAM_CONNECTION_FAILED |
| CaptureFrames | IP camera unreachable | Невалідний або недоступний URL | STREAM_CONNECTION_FAILED |
| CaptureFrames | File source | Шлях до відеофайлу | Кадри з файлу у правильному порядку |
| CaptureFrames | Missing source | Неіснуючий файл | SOURCE_UNAVAILABLE |
| AnalyzeMotion | Static scene | Два майже ідентичних кадри | motion_class = STATIC |
| AnalyzeMotion | Global shift | Кадри зі зміщенням 10px вправо | motion_class = SHIFTED, displacement ≈ (10, 0), overlap_roi ≠ null |
| AnalyzeMotion | Local motion | Один об'єкт рухається, фон статичний | motion_class = LOCAL_MOTION, static_mask ≠ null, static_ratio > 0.7 |
| AnalyzeMotion | Shift too large | Зміщення > 50% кадру | overlap_ratio < min_overlap_ratio → кадр не класифікується як SHIFTED, fallback до LOCAL_MOTION |
| AnalyzeMotion | Different sizes | Кадри різних розмірів | DIMENSION_MISMATCH |
| AccumulateFrames | Mean strategy | 16 кадрів статичної сцени з шумом | Зображення з меншим шумом (PSNR вищий за окремий кадр) |
| AccumulateFrames | Median strategy | 16 кадрів, 2 з hot pixels | Hot pixels видалені |
| AccumulateFrames | Subpixel strategy | Кадри з мікрозміщеннями | Зображення з більшою кількістю деталей + offsets != null |
| AccumulateFrames | Too few frames | 1 кадр | INSUFFICIENT_FRAMES |
| UpscaleImage | Bicubic ×4 | 320×240 зображення | 1280×960 зображення |
| UpscaleImage | FSR-compatible ×2 | 320×240 зображення | 640×480 зображення з processing_time > 0 |
| UpscaleImage | FSRCNNX-compatible ×2 | 320×240 зображення | 640×480 зображення з processing_time > 0 |
| UpscaleImage | External OpenGL GLSL runtime | runtime available, `shader_runtime=OPENGL_GLSL`, fallback disabled | HR зображення отримано без fallback через multi-pass GLSL path |
| UpscaleImage | External Vulkan runtime | runtime available, `shader_runtime=VULKAN_WGPU`, fallback disabled | HR зображення отримано без fallback через Vulkan-backed offscreen path |
| UpscaleImage | Neural SR | Зображення + валідна модель | HR зображення з processing_time > 0 |
| UpscaleImage | Model missing | Невірний model_path | MODEL_NOT_FOUND |
| EvaluateQuality | With reference | Output + ground truth HR | psnr, ssim, lpips ≠ null; brisque, niqe ≠ null |
| EvaluateQuality | No reference | Output only | psnr, ssim, lpips = null; brisque, niqe ≠ null |
| MeasureFocus | Sharp image | Чітке зображення | score > 0.15, is_in_focus = true |
| MeasureFocus | Blurred image | Розмите зображення | score < 0.1, is_in_focus = false |
| MeasureFocus | Zero image | Повністю чорне | ZERO_IMAGE |
| EstimatePSF | Gaussian blur | Зображення з gaussian blur σ=3 | blur_type = GAUSSIAN, estimated_radius ≈ 6 |
| EstimatePSF | FFT_AUTO on clean | Чітке зображення (без blur) | PSF_ESTIMATION_FAILED або дуже мале ядро |
| EstimatePSF | Invalid kernel | kernel_size = 4 (парне) | INVALID_KERNEL_SIZE |
| RestoreImage | Wiener deblur | Blur σ=3 зображення + correct PSF | focus_after.score > focus_before.score |
| RestoreImage | RL deblur | Blur зображення + PSF + 30 iterations | Відновлене зображення ближче до оригіналу |
| RestoreImage | Neural deblur | Blur зображення + NAFNet model | Візуально чіткіше, focus_after > focus_before |
| RestoreImage | No PSF for Wiener | deblur_method=WIENER, psf=null | PSF_REQUIRED |
| RestoreImage | FFT high-boost | Низькоконтрастне зображення | Підвищений контраст, focus_after.score > focus_before.score |
| RestoreImage | Homomorphic | Нерівномірне освітлення | Нормалізоване освітлення, кращий контраст |
| RunPipeline | BASELINE | 1 кадр, bicubic ×4 | HR image + metrics; accumulation_result = null, restoration_result = null |
| RunPipeline | HYBRID | 16 кадрів, mean + neural ×4 | HR image + metrics; accumulation_result != null |
| RunPipeline | DEBLUR_UPSCALE | 16 кадрів, mean + wiener + neural ×4 | HR image; restoration_result != null; focus improved |
| RunPipeline | FULL_RESTORE | 16 кадрів, mean + wiener + high-boost + neural ×4 | HR image; restoration applied; best quality expected |
| RunPipeline | Scene with global shift | Відео з вібрацією камери | Кадри класифікуються як SHIFTED, overlap ROI вирізається, accumulation на ROI |
| RunPipeline | Scene with local motion | Об'єкт рухається, фон статичний | LOCAL_MOTION кадри з масками, accumulation з масками |
| RunPipeline | Insufficient usable | Повний рух, мало overlap | INSUFFICIENT_USABLE_FRAMES |
| CompareModes | 7 modes | Baseline, Shader-only, Temporal+Shader, Neural, Hybrid, Deblur+Upscale, Full Restore | Report з ≥ 6 entries, best_mode визначений |
| PreCorrectImage | Auto gamma on dark image | Темне зображення (mean < 0.3) | applied_gamma < 1.0, output brighter |
| PreCorrectImage | White balance on tinted | Зображення з синім відтінком | wb_gains[B] < 1.0, wb_gains[R] > 1.0 |
| PreCorrectImage | Auto levels | Низькоконтрастне зображення (range 0.2-0.8) | Output range ≈ 0.0-1.0 |
| ApplyFFTFilter | High-boost | HR зображення після upscale | Підвищена різкість, dimensions preserved |
| ApplyFFTFilter | Homomorphic | Зображення з нерівномірним освітленням | Нормалізоване освітлення |
| AICorrectImage | General enhance | HR зображення + valid model | Покращена якість, strength applied |
| AICorrectImage | Strength = 0 | Будь-яке зображення | output == input (bypass) |
| AICorrectImage | Model missing | Невірний model_path | AI_MODEL_NOT_FOUND |
| StartStream | Camera available | Локальна камера | stream_id returned, frames start flowing |
| StartStream | Already running | Спроба другого запуску | STREAM_ALREADY_RUNNING |
| GetStreamFrame | Active stream | Після cold start завершено | frame ≠ null, actual_fps > 0 |
| GetStreamFrame | Cold start | Одразу після StartStream | NO_FRAME_YET |
| RunPipeline | Flexible stages: all enabled | stages with all=true, configs provided | All stages executed, all results non-null |
| RunPipeline | Flexible stages: passthrough | stages with all=false | Raw frame returned, no processing |
| RunPipeline | Pre-correction + accumulation | Pre-correction normalizes frames before accumulation | Accumulation на нормалізованих кадрах, менше варіації |

### 05_02. Invariant Checks  {#SP_WUS_05_02}

| Invariant | Verification method |
|-----------|-------------------|
| UpscaleResult dimensions = input × scale_factor | Порівняти output.shape з input.shape × scale |
| AccumulationResult.frame_count = len(input frames) | Перевірити поле після accumulation |
| Float32 output ∈ [0.0, 1.0] | MIN(output) ≥ 0.0 AND MAX(output) ≤ 1.0 |
| FrameBuffer FIFO | Додати max_size+1 кадрів, перевірити що перший видалений |
| QualityMetrics completeness | При reference: psnr, ssim, lpips ≠ null; без reference: brisque, niqe ≠ null |
| MotionResult STATIC consistency | STATIC → displacement == null, static_mask == null |
| MotionResult SHIFTED consistency | SHIFTED → displacement ≠ null, overlap_roi ≠ null, overlap_ratio ≥ min_overlap_ratio |
| MotionResult LOCAL_MOTION consistency | LOCAL_MOTION → static_mask ≠ null, static_mask.shape == frame.shape[:2] |
| MotionResult overlap ROI bounds | overlap_roi (x,y,w,h) — x+w ≤ frame.width, y+h ≤ frame.height |
| RestorationResult dimensions preserved | output.shape == input.shape (restoration не змінює розміри) |
| FocusMeasure score = high/total | score == high_freq_energy / total_energy |
| PSFEstimate normalization | ABS(SUM(kernel) - 1.0) < 1e-6 |
| RestorationResult focus improvement | focus_after.score ≥ focus_before.score (expected outcome, не invariant — логувати WARNING якщо порушено, не зупиняти піпелайн) |

### 05_03. Integration Scenarios  {#SP_WUS_05_03}

| Scenario | Preconditions | Steps | Expected result |
|----------|--------------|-------|-----------------|
| Full pipeline HYBRID mode | Камера доступна або тестовий відеофайл | 1. CaptureFrames 2. AnalyzeMotion filter 3. AccumulateFrames(MEAN) 4. UpscaleImage(REAL_ESRGAN) 5. EvaluateQuality | HR image з PSNR > baseline bicubic PSNR |
| Full pipeline TEMPORAL_SHADER mode | Тестовий відеофайл зі статичною сценою | 1. CaptureFrames 2. AnalyzeMotion filter 3. AccumulateFrames(MEAN) 4. UpscaleImage(FSR_COMPAT або FSRCNNX_COMPAT) 5. EvaluateQuality | HR image отримано; accumulation_result != null |
| Full pipeline HYBRID mode via IP camera | RTSP або HTTP потік доступний, сцена переважно статична | 1. CaptureFrames(IP_CAMERA) 2. AnalyzeMotion filter 3. AccumulateFrames(MEAN) 4. UpscaleImage(REAL_ESRGAN) 5. EvaluateQuality | HR image отримано; статус і звіти містять redacted URL джерела, якщо потік був з credentials |
| Comparison of all modes | Тестовий відеофайл зі статичною сценою | CompareModes з усіма 11 режимами | ComparisonReport з ≥ 8 successful entries |
| Graceful degradation | Відео з частковим рухом | RunPipeline(HYBRID) | Або успіх з меншою кількістю кадрів (SHIFTED ROI / LOCAL_MOTION mask), або INSUFFICIENT_USABLE_FRAMES |
| Full restore pipeline | Тестовий відеофайл + blur + шум | RunPipeline(FULL_RESTORE) з accumulation + wiener + high-boost + neural | PSNR вищий ніж HYBRID (без restoration) |
| DeBlur on pre-denoised | Accumulation result (denoised) | RestoreImage(WIENER) | Якісне відновлення без посилення шуму |

### 05_04. Edge Cases and Boundaries  {#SP_WUS_05_04}

| Case | Input | Expected behavior |
|------|-------|-------------------|
| Мінімальний вхід | 2 кадри для accumulation | Працює (мінімальний frame_count) |
| Максимальний вхід | 1000 кадрів | FrameBuffer утримує max_size, зайві відкидаються FIFO |
| Один канал (grayscale) | Grayscale кадри | Обробляється коректно через весь піпелайн |
| Дуже малий розмір | 32×24 зображення | Upscale працює (32×24 → 128×96 при ×4) |
| Великий розмір | 1920×1080 зображення | Може бути OUT_OF_MEMORY на GPU — fallback на CPU |
| IP camera URL with credentials | `rtsp://user:password@host/stream` | При валідних credentials захоплення працює; у логах та збережених артефактах пароль маскується як `***` |
| Нульовий рух (ідентичні кадри) | Копії одного кадру | Accumulation працює; MEAN = вхідний кадр; SUBPIXEL може знайти offsets (0,0) |
| motion_threshold = 0 | Поріг нуль | Жоден кадр не буде STATIC; всі класифікуються як SHIFTED або LOCAL_MOTION |
| Всі кадри SHIFTED з малим overlap | Великі зсуви, overlap_ratio < min_overlap_ratio | Кадри fallback до LOCAL_MOTION; якщо static_ratio теж низький → INSUFFICIENT_USABLE_FRAMES |
| Змішані типи руху | Частина STATIC, частина SHIFTED, частина LOCAL_MOTION | RunPipeline нормалізує: при наявності SHIFTED — всі кадри кропаються до спільного ROI; LOCAL_MOTION маски кропаються відповідно; AccumulateFrames отримує однорозмірні кадри + masks |
| DeBlur на зашумленому вході (без accumulation) | 1 шумний кадр + WIENER | Деконволюція посилює шум — focus_after може бути ≤ focus_before |
| Невірна PSF | Штучно невірне ядро PSF | Wiener/RL створює ringing artifacts; focus може погіршитись |
| DeBlur на вже різкому | Зображення з focus.score > 0.3 | Over-sharpening — попередження, що deblur не потрібен |
| FFT на стисненому JPEG | Зображення з блоковими артефактами | High-boost може підсилити артефакти — BANDPASS безпечніший |
| RL divergence | 500 ітерацій з поганою PSF | DEBLUR_DIVERGED після перевірки на кожній ітерації |

## 06. Reversibility  {#SP_WUS_06}

### 06_01. Rollback Strategy  {#SP_WUS_06_01}

| Aspect | Rollback approach |
|--------|-------------------|
| Data/state changes | Жодних persistent змін в зовнішніх системах. Вхідні дані не модифікуються. Всі результати — нові файли в output_dir |
| Artifacts | Видалити output_dir та файли конфігурації. Завантажені моделі (SR + DeBlur) — в кешованій директорії, можна видалити |
| Dependent modules | Жодних залежних специфікацій. Дослідницький проєкт — ізольований |
| External contracts | StartStream/StopStream/GetStreamFrame — внутрішній API для UI. Зміна не впливає на зовнішні системи |

Повний rollback = видалення директорії проєкту. Ніяких зовнішніх побічних ефектів.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-20 | Initial version — full data structures, contracts, validation, verification criteria |
| 2026-05-20 | v1.1 — Added restoration stage: RestorationConfig (01_08), FocusMeasure (01_09), PSFEstimate (01_10), RestorationResult (01_11). New contracts: MeasureFocus (02_04), EstimatePSF (02_05), RestoreImage (02_06). 3 new pipeline modes: DEBLUR_UPSCALE, FFT_UPSCALE, FULL_RESTORE. Updated RunPipeline with restoration step. DeBlur methods: Wiener, Richardson-Lucy, Blind, NAFNet, Restormer. FFT methods: High-boost, Homomorphic, Bandpass filtering |
| 2026-05-20 | v1.2 — Review fixes: motion_threshold default per-method (MAE=0.02, SSIM=0.95); MeasureFocus.focus_threshold as explicit parameter; FocusMeasure.score invariant clarified (subset guarantee); RestorationResult focus improvement reclassified from invariant to expected outcome; ComparisonReport/Entry invariants added; MFSR routing documented in UpscaleImage/UpscaleConfig |
| 2026-05-20 | v1.3 — Camera auto-configuration: CameraConfig (01_16), CameraCapabilities (01_17), CameraControlInfo (01_18). Contracts: QueryCameraCapabilities (02_01), ConfigureCamera (02_02). PipelineConfig.camera field added. RunPipeline step 0: configure camera before capture. Pipeline state: CONFIGURING_CAMERA added |
| 2026-05-20 | v1.4 — Motion-aware ROI: MotionResult expanded with tri-state classification (STATIC/SHIFTED/LOCAL_MOTION), displacement vector, overlap_roi, static_mask. DetectMotion → AnalyzeMotion (02_04) with phase correlation and pixel-level mask. RunPipeline step 2 rewritten for adaptive motion handling. PipelineConfig: min_overlap_ratio, static_pixel_threshold added. SCENE_NOT_STATIC → INSUFFICIENT_USABLE_FRAMES |
| 2026-05-20 | v1.5 — Review fixes: AccumulateFrames (02_05) now accepts optional masks parameter for LOCAL_MOTION mask-aware accumulation. RunPipeline step 2 rewritten with ROI normalization (all frames cropped to smallest_roi when SHIFTED present). MotionResult invariants: added mutual exclusivity (SHIFTED → static_mask==null, LOCAL_MOTION → displacement==null). Fixed stale references: DetectMotion→AnalyzeMotion in 05_03, SCENE_NOT_STATIC→INSUFFICIENT_USABLE_FRAMES |
| 2026-05-20 | v1.6 — Clarified IP camera support: `FrameSourceConfig.stream_url` may contain credentials but all externalized representations must redact passwords. Added functional scenarios for HTTP MJPEG and auth failure, plus integration and edge-case coverage for IP camera runs |
| 2026-05-20 | v1.7 — Added shader-compatible spatial support: FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT methods; SHADER_ONLY and TEMPORAL_SHADER pipeline modes; explicit mode-to-shader invariants and verification scenarios |
| 2026-05-20 | v1.8 — Added `shader_runtime` / `allow_shader_fallback` to shader-compatible upscale config and documented optional external `OPENGL_GLSL` runtime selection with explicit availability/error semantics |
| 2026-05-20 | v1.9 — Extended shader runtime selection with `VULKAN_WGPU`, documented `AUTO` precedence (`OPENGL_GLSL` → `VULKAN_WGPU` → `COMPAT`), and specified the multi-pass external shader execution paths |
| 2026-05-20 | v1.10 — Luma-chroma separation in RestoreImage: deblur and FFT enhancement operate on Y channel only (YCrCb), chroma preserved intact. Relaxed neural-only constraint for restoration modes (DEBLUR/FFT/FULL_RESTORE now accept any upscale method). Added camera capabilities/configure API endpoints, live preview frame endpoint, diagnostic logging |
| 2026-05-20 | v1.11 — Added `subpixel_fusion` field to AccumulationConfig with 5 strategies (MEAN, MEDIAN, GEOMETRIC, MAX_OF_MIN, IBP). Lanczos4 interpolation for SUBPIXEL HR grid, pre-clip per frame |
| 2026-05-21 | v1.12 — Video stream mode + flexible pipeline stages. New data structures: PreCorrectionConfig/Result (01_21-22), FFTFilterConfig/Result (01_23-24), AICorrectionConfig/Result (01_25-26), PipelineStageFlags (01_27), StreamConfig (01_28). New contracts: PreCorrectImage (02_13), ApplyFFTFilter (02_14), AICorrectImage (02_15), StartStream (02_16), StopStream (02_17), GetStreamFrame (02_18). CameraConfig: added adaptive mode with target_brightness, adaptation_interval, brightness_change_threshold. PipelineConfig: dual mechanism (legacy PipelineMode + flexible PipelineStageFlags), added stream/pre_correction/fft_filter/ai_correction configs. RunPipeline: updated with pre-correction [2], FFT filter [7], AI correction [8] stages and flexible routing. Pipeline lifecycle: added PRE_CORRECTING, FFT_FILTERING, AI_CORRECTING states and video stream state machine |
| 2026-05-21 | v1.13 — StreamConfig: added ROLLING_SUBPIXEL strategy (2× SR output via rolling phaseCorrelate + HR grid fusion), default ema_alpha changed 0.3→0.1. All stream accumulation strategies now use chroma-aware denoising (YCrCb separation, chroma smoothed 4× stronger than luma). CameraService/CameraPool architecture: dedicated capture thread per camera, thread-safe frame distribution to all consumers (MJPEG preview, pipeline, auto-tune, streaming). Hot-updatable stream config via UpdateStream contract. New API endpoints: /stream/update, /stream/mjpeg, /camera/mjpeg, /camera/auto-tune. V4L2 real control ranges and frame sizes via v4l2-ctl |
| 2026-05-22 | v2.0 — Stage-specific data structures and contracts extracted to separate spec documents (SP_CAM, SP_PCR, SP_MOT, SP_TAC, SP_DBL, SP_SUP, SP_FFT, SP_AIC). Original sections replaced with references. Shared types (Frame, PipelineConfig, QualityMetrics, etc.) and orchestration contracts (RunPipeline, CompareModes, Stream) remain inline |
| 2026-05-27 | v2.1 — StreamConfig [SP_WUS_01_28]: added `ema_adaptive_threshold` field (AdaptiveEmaThresholdConfig, default off) embedding the per-pixel adaptive EMA threshold defined in [SP_TAC_01_04](./temporal_accumulation.sp.md#SP_TAC_01_04). Additive, backward-compatible. Also corrected stale `ema_alpha` default 0.1→0.3 to match code (`models.py`) and C_TAC §3.3 |
| 2026-06-01 | v2.2 — Documented ProcessingLoop per-frame stages in StartStream (SP_WUS_02_16): the stream applies [2]→[4]→[5] DeBlur→[6]→[7] with the same gating as batch RunPipeline. Closes the spec gap that had let the stream loop silently skip [5] DeBlur (code-spec drift, now fixed in `streaming.py`) |
| 2026-06-07 | v2.3 — **Batch mode removed** (early proof-of-concept). The `RunPipeline` contract (SP_WUS_02_*) and `ComparisonReport`/`PrimaryMetric` data structures no longer have an implementation: `pipeline.py`, `metrics.py`, `accumulate_frames`, and `/api/pipeline/run|compare|status` were deleted. `StartStream` (SP_WUS_02_16) is the sole processing contract. `PipelineConfig`, `PipelineMode`, `PipelineStageFlags`, `StreamConfig`, `AccumulationConfig`, `SubpixelFusion` retained (stream uses them). Residual RunPipeline/comparison contract sections are historical — kept for traceability; see [C_WUS v2.1](./webcam_upscale.concept.md) |
| 2026-06-21 | v2.4 — [PL_REFACTOR propagate] Marked dead batch-era error codes as removed: `INSUFFICIENT_USABLE_FRAMES` (RunPipeline 02_11 table) and `OUTPUT_DIR_ERROR` (CompareModes 02_12 table) — neither is raised anywhere in `src/` (batch contracts have no implementation since v2.3). `WRITE_FAILED`/`REGISTRATION_FAILED`/`SCENE_NOT_STATIC` had no live table rows (only historical changelog mentions) — left as-is. `REGISTRATION_FAILED` confirmed absent from src (no subpixel-fusion raise) |
| 2026-07-10 | v2.5 — [TD_20260710_dead-target-fps] `StreamConfig.target_fps` тепер СПОЖИВАЄТЬСЯ: стеля fps обробки у `_processing_loop` (кадри понад target дропаються до пайплайну, лічаться у drop_count; hot-updatable). Раніше поле валідувалось, але не мало ефекту («для діагностики»). Валідатор: 0.0 = без стелі (нове), інакше ≥ 5.0. Дефолт 15.0 незмінний — конфіги за замовчуванням тепер реально обмежені 15 fps обробки (UI завжди шле явне значення). Тести: test_fps_cap_v4l2_cache.py |
