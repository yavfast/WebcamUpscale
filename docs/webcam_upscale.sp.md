# Webcam Image Upscale — Specification  {#SP_WUS}

> **Code:** SP_WUS
> **Status:** draft
> **Created:** 2026-05-20
> **Updated:** 2026-05-20 (v1.2 — review fixes)
>
> **Concept:** [C_WUS](./webcam_upscale.concept.md)
> **Depends on specs:** none
> **Used by specs:** —
> **Plan:** [webcam_upscale.plan.md](./webcam_upscale.plan.md)
>
> Специфікація структур даних, контрактів та правил валідації для піпелайну
> підвищення роздільної здатності зображень з веб-камер у статичній сцені.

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

### 01_02. FrameBuffer  {#SP_WUS_01_02}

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

### 01_03. MotionResult  {#SP_WUS_01_03}

Результат детекції руху між двома кадрами.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| is_static | bool | yes | — | — | true = сцена статична, false = виявлено рух |
| score | float | yes | — | ≥ 0.0 | Числова оцінка руху (менше = більш статична) |
| threshold | float | yes | — | > 0.0 | Використаний поріг |
| method | enum(MAE, SSIM) | yes | — | — | Метрика, якою оцінювався рух |

Invariants:
- `is_static == (score < threshold)` для MAE
- `is_static == (score > threshold)` для SSIM (бо SSIM = 1.0 означає ідентичність)

### 01_04. AccumulationConfig  {#SP_WUS_01_04}

Конфігурація стратегії часового накопичення.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| strategy | enum(MEAN, MEDIAN, WEIGHTED, SUBPIXEL) | yes | MEAN | — | Метод накопичення |
| frame_count | int | yes | 16 | 2..1000 | Цільова кількість кадрів для накопичення |
| noise_estimation | enum(MAD, STD, NONE) | no | NONE | Тільки для WEIGHTED | Метод оцінки шуму кадру |

Invariants:
- Якщо `strategy == WEIGHTED`, `noise_estimation` не може бути NONE
- `frame_count ≥ 2` (при 1 кадрі накопичення не має сенсу — fallback до single-frame)

### 01_05. AccumulationResult  {#SP_WUS_01_05}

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

### 01_06. UpscaleConfig  {#SP_WUS_01_06}

Конфігурація просторового апскейлу.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| method | enum(BICUBIC, REAL_ESRGAN, SWINIR, HAT, MFSR) | yes | BICUBIC | — | Метод апскейлу |
| scale_factor | int | yes | 4 | 2 or 4 | Коефіцієнт збільшення |
| model_path | string or null | no | null | Обов'язковий для REAL_ESRGAN, SWINIR, HAT | Шлях до файлу ваг моделі |
| device | enum(CPU, GPU) | no | CPU | — | Пристрій для inference нейромережі |

Invariants:
- Якщо `method ∈ {REAL_ESRGAN, SWINIR, HAT}`, `model_path` обов'язковий і файл повинен існувати
- Якщо `method == MFSR`, UpscaleImage не повинен викликатися безпосередньо — SR виконується в AccumulateFrames(strategy=SUBPIXEL). Pipeline маршрутизує MFSR mode в обхід UpscaleImage. MFSR залишений в enum для єдності типізації конфігурації
- Якщо `method == BICUBIC`, `model_path` та `device` ігноруються

### 01_07. UpscaleResult  {#SP_WUS_01_07}

Результат просторового апскейлу.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H_out, W_out, C] | yes | — | float32; значення ∈ [0.0, 1.0] | HR зображення |
| scale_factor | int | yes | — | 2 or 4 | Застосований коефіцієнт |
| method | enum(BICUBIC, REAL_ESRGAN, SWINIR, HAT, MFSR) | yes | — | — | Використаний метод |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки в секундах |

Invariants:
- `H_out == input_H × scale_factor`
- `W_out == input_W × scale_factor`
- `image.dtype == float32`

### 01_08. RestorationConfig  {#SP_WUS_01_08}

Конфігурація етапу відновлення зображення (DeBlur + FFT).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Чи увімкнений етап відновлення |
| deblur_method | enum(NONE, WIENER, RICHARDSON_LUCY, BLIND, NAFNET, RESTORMER) | yes | NONE | — | Метод деконволюції |
| fft_enhance | enum(NONE, HIGH_BOOST, HOMOMORPHIC, BANDPASS) | yes | NONE | — | Метод FFT-підсилення контрасту |
| psf_estimation | enum(NONE, FFT_AUTO, GAUSSIAN, DISK) | no | NONE | — | Спосіб оцінки PSF |
| psf_kernel_size | int | no | 15 | odd; 3..51 | Розмір ядра PSF |
| psf_sigma | float | no | 2.0 | > 0.0 | Sigma для GAUSSIAN PSF |
| psf_radius | float | no | 5.0 | > 0.0 | Радіус для DISK PSF |
| wiener_snr | float | no | 30.0 | > 0.0 | Estimated SNR для Wiener filter (дБ) |
| rl_iterations | int | no | 30 | 1..500 | Кількість ітерацій Richardson-Lucy |
| deblur_model_path | string or null | no | null | Файл має існувати для NAFNET, RESTORMER | Шлях до ваг нейромережі DeBlur |
| high_boost_factor | float | no | 1.5 | > 1.0 | Коефіцієнт підсилення для HIGH_BOOST |
| homomorphic_gamma_l | float | no | 0.5 | > 0.0; < gamma_h | Low-frequency gain для HOMOMORPHIC |
| homomorphic_gamma_h | float | no | 2.0 | > gamma_l | High-frequency gain для HOMOMORPHIC |
| bandpass_low_cutoff | float | no | 0.05 | ∈ (0.0, 1.0); < high_cutoff | Нижня частота (відносно Nyquist) |
| bandpass_high_cutoff | float | no | 0.8 | ∈ (0.0, 1.0); > low_cutoff | Верхня частота (відносно Nyquist) |
| device | enum(CPU, GPU) | no | CPU | — | Пристрій для neural deblur |

Invariants:
- Якщо `deblur_method ∈ {WIENER, RICHARDSON_LUCY}` та `psf_estimation == NONE`: потрібно задати або GAUSSIAN, або DISK як PSF
- Якщо `deblur_method ∈ {NAFNET, RESTORMER}`: `deblur_model_path` обов'язковий
- Якщо `deblur_method == BLIND`: `psf_estimation` ігнорується (PSF оцінюється автоматично)
- `enabled == false` → весь етап пропускається, інші поля ігноруються
- `deblur_method == NONE AND fft_enhance == NONE AND enabled == true` → warning, фактично no-op

### 01_09. FocusMeasure  {#SP_WUS_01_09}

Результат оцінки фокусу зображення через частотний аналіз.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| score | float | yes | — | ∈ [0.0, 1.0] | Нормалізована оцінка різкості (1.0 = ідеально різке) |
| high_freq_energy | float | yes | — | ≥ 0.0 | Енергія високочастотних компонент |
| total_energy | float | yes | — | > 0.0 | Загальна спектральна енергія |
| is_in_focus | bool | yes | — | — | true якщо score > focus_threshold |

Invariants:
- `score == high_freq_energy / total_energy` (нормалізоване)
- `high_freq_energy ≤ total_energy` (high_freq — підмножина спектру, тому score ∈ [0.0, 1.0])
- `total_energy > 0` (ненульове зображення)

### 01_10. PSFEstimate  {#SP_WUS_01_10}

Оцінка Point Spread Function оптичної системи.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| kernel | ndarray[K, K] | yes | — | float32; сума = 1.0; K = psf_kernel_size | Ядро PSF (нормалізоване) |
| kernel_size | int | yes | — | odd; 3..51 | Розмір ядра |
| estimation_method | enum(FFT_AUTO, GAUSSIAN, DISK, BLIND) | yes | — | — | Метод оцінки |
| blur_type | enum(GAUSSIAN, DISK, MOTION, UNKNOWN) | no | UNKNOWN | — | Виявлений тип розмиття |
| estimated_radius | float | no | null | > 0.0, якщо задано | Оцінений радіус розмиття в пікселях |

Invariants:
- `kernel.shape == (kernel_size, kernel_size)`
- `ABS(SUM(kernel) - 1.0) < EPSILON` (нормалізованість)
- Усі значення `kernel` ≥ 0

### 01_11. RestorationResult  {#SP_WUS_01_11}

Результат етапу відновлення зображення.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Відновлене зображення |
| deblur_method | enum(NONE, WIENER, RICHARDSON_LUCY, BLIND, NAFNET, RESTORMER) | yes | — | — | Застосований метод DeBlur |
| fft_method | enum(NONE, HIGH_BOOST, HOMOMORPHIC, BANDPASS) | yes | — | — | Застосований метод FFT |
| psf_estimate | PSFEstimate or null | no | null | — | Оцінена PSF (якщо використовувалась) |
| focus_before | FocusMeasure | yes | — | — | Різкість до відновлення |
| focus_after | FocusMeasure | yes | — | — | Різкість після відновлення |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки в секундах |

Invariants:
- `image` має ті ж просторові розміри (H, W, C), що й вхідне зображення
- `image.dtype == float32`

Expected outcomes (порушення не є помилкою, але генерує warning у лозі):
- `focus_after.score ≥ focus_before.score` — restoration має покращувати різкість. Порушується при: невірній PSF, deblur на вже різкому зображенні, over-sharpening. Логувати як WARNING, не зупиняти піпелайн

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
| TEMPORAL_ONLY | N кадрів → accumulation | skip | BICUBIC | Тільки часове накопичення |
| NEURAL_ONLY | skip (1 кадр) | skip | Neural SR | Тільки нейромережа |
| HYBRID | N кадрів → accumulation | skip | Neural SR | Накопичення + нейромережа |
| MFSR | N кадрів → subpixel + fusion | skip | — | Класичний мультифреймовий SR |
| MFSR_NEURAL | N кадрів → subpixel | skip | Neural SR | Реєстрація + нейромережа |
| DEBLUR_UPSCALE | N кадрів → accumulation | DeBlur | Neural SR | Відновлення різкості перед SR |
| FFT_UPSCALE | N кадрів → accumulation | FFT enhance | Neural SR | Частотне підсилення перед SR |
| FULL_RESTORE | N кадрів → accumulation | DeBlur + FFT | Neural SR | Максимальний відновлювальний піпелайн |

Invariants:
- BASELINE та NEURAL_ONLY не використовують FrameBuffer (frame_count = 1)
- MFSR не має окремого Spatial Upscaler — SR відбувається всередині fusion
- MFSR_NEURAL потребує і субпіксельної реєстрації, і нейромережі
- DEBLUR_UPSCALE потребує accumulation + restoration(deblur_method ≠ NONE)
- FFT_UPSCALE потребує accumulation + restoration(fft_enhance ≠ NONE)
- FULL_RESTORE потребує accumulation + restoration(deblur_method ≠ NONE AND fft_enhance ≠ NONE)

### 01_14. PipelineConfig  {#SP_WUS_01_14}

Повна конфігурація одного запуску піпелайну.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| mode | PipelineMode | yes | — | — | Режим піпелайну |
| source | FrameSourceConfig | yes | — | — | Конфігурація джерела кадрів |
| motion_threshold | float | yes | 0.02 (MAE) / 0.95 (SSIM) | > 0.0 | Поріг детекції руху. Семантика залежить від motion_method: MAE — максимальна різниця (менше = суворіше); SSIM — мінімальна схожість (більше = суворіше) |
| motion_method | enum(MAE, SSIM) | no | MAE | — | Метрика руху. Default motion_threshold залежить від вибраного методу |
| accumulation | AccumulationConfig | no | null | Обов'язковий для режимів з накопиченням | Конфігурація накопичення |
| restoration | RestorationConfig | no | null | Обов'язковий для DEBLUR_UPSCALE, FFT_UPSCALE, FULL_RESTORE | Конфігурація DeBlur/FFT відновлення |
| upscale | UpscaleConfig | yes | — | — | Конфігурація апскейлу |
| reference_image_path | string or null | no | null | Файл має існувати, якщо задано | Шлях до ground truth HR зображення для обчислення reference-based метрик |

Invariants:
- Якщо `mode ∈ {BASELINE, NEURAL_ONLY}`: `accumulation` та `restoration` ігноруються
- Якщо `mode ∈ {TEMPORAL_ONLY, HYBRID, MFSR, MFSR_NEURAL, DEBLUR_UPSCALE, FFT_UPSCALE, FULL_RESTORE}`: `accumulation` обов'язковий
- Якщо `mode ∈ {MFSR, MFSR_NEURAL}`: `accumulation.strategy` повинен бути SUBPIXEL
- Якщо `mode ∈ {DEBLUR_UPSCALE, FFT_UPSCALE, FULL_RESTORE}`: `restoration` обов'язковий з `enabled == true`
- Якщо `mode == DEBLUR_UPSCALE`: `restoration.deblur_method ≠ NONE`
- Якщо `mode == FFT_UPSCALE`: `restoration.fft_enhance ≠ NONE`
- Якщо `mode == FULL_RESTORE`: `restoration.deblur_method ≠ NONE AND restoration.fft_enhance ≠ NONE`
- `upscale.method` повинен відповідати `mode` (див. таблицю PipelineMode)

### 01_15. FrameSourceConfig  {#SP_WUS_01_15}

Конфігурація джерела кадрів.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| type | enum(CAMERA, FILE, DIRECTORY) | yes | — | — | Тип джерела |
| camera_index | int | no | 0 | ≥ 0 | Індекс камери (для CAMERA) |
| file_path | string | no | null | Файл має існувати (для FILE) | Шлях до відеофайлу |
| directory_path | string | no | null | Директорія має існувати (для DIRECTORY) | Шлях до директорії з зображеннями |
| max_frames | int | no | 100 | 1..10000 | Максимальна кількість кадрів для захоплення |
| fps_limit | float | no | null | > 0.0, якщо задано | Обмеження FPS (для CAMERA) |

Invariants:
- Якщо `type == CAMERA`: `camera_index` обов'язковий
- Якщо `type == FILE`: `file_path` обов'язковий і файл має існувати
- Якщо `type == DIRECTORY`: `directory_path` обов'язковий і директорія має існувати

### 01_16. ComparisonReport  {#SP_WUS_01_16}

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

### 01_17. ComparisonEntry  {#SP_WUS_01_17}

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

## 02. Contracts  {#SP_WUS_02}

### 02_01. CaptureFrames  {#SP_WUS_02_01}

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
| SOURCE_UNAVAILABLE | Камера не знайдена або файл не існує | Перевірити конфігурацію джерела |
| CAPTURE_FAILED | Помилка під час захоплення (камера відключена, пошкоджений файл) | Повторити або змінити джерело |
| EMPTY_SOURCE | Джерело не повернуло жодного кадру | Перевірити, що камера дає зображення або файл не порожній |

Processing logic (pseudocode):

    FUNCTION CaptureFrames(config):
        source = OPEN_SOURCE(config)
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

### 02_02. DetectMotion  {#SP_WUS_02_02}

Purpose: Визначення статичності сцени між двома кадрами.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| frame_a | Frame | yes | — |
| frame_b | Frame | yes | Ті ж розміри, що й frame_a |
| threshold | float | yes | > 0.0 |
| method | enum(MAE, SSIM) | yes | — |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | MotionResult | Результат детекції |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| DIMENSION_MISMATCH | Кадри мають різні розміри (width, height, channels) | Передати кадри одного розміру |

Processing logic (pseudocode):

    FUNCTION DetectMotion(frame_a, frame_b, threshold, method):
        IF frame_a.shape != frame_b.shape: RAISE DIMENSION_MISMATCH

        a = TO_FLOAT32(frame_a.pixels)
        b = TO_FLOAT32(frame_b.pixels)

        IF method == MAE:
            score = MEAN(ABS(a - b))
            is_static = score < threshold
        ELSE IF method == SSIM:
            score = COMPUTE_SSIM(a, b)
            is_static = score > threshold

        RETURN MotionResult(is_static, score, threshold, method)

### 02_03. AccumulateFrames  {#SP_WUS_02_03}

Purpose: Часове накопичення — об'єднання N кадрів статичної сцени.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| frames | list[Frame] | yes | ≥ 2 кадри; всі однакового розміру |
| config | AccumulationConfig | yes | Валідна конфігурація |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | AccumulationResult | Накопичене зображення та метадані |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| INSUFFICIENT_FRAMES | len(frames) < 2 | Передати більше кадрів |
| DIMENSION_MISMATCH | Кадри мають різні розміри | Перевірити або відфільтрувати вхідний набір |
| REGISTRATION_FAILED | Субпіксельна реєстрація не змогла знайти зміщення (низький контраст) | Спробувати інший метод (MEAN, MEDIAN) |

Processing logic (pseudocode):

    FUNCTION AccumulateFrames(frames, config):
        IF len(frames) < 2: RAISE INSUFFICIENT_FRAMES
        VALIDATE_SAME_DIMENSIONS(frames)

        float_frames = [TO_FLOAT32(f.pixels) FOR f IN frames]

        IF config.strategy == MEAN:
            result_image = PIXEL_WISE_MEAN(float_frames)
            offsets = null

        ELSE IF config.strategy == MEDIAN:
            result_image = PIXEL_WISE_MEDIAN(float_frames)
            offsets = null

        ELSE IF config.strategy == WEIGHTED:
            weights = []
            FOR f IN float_frames:
                noise = ESTIMATE_NOISE(f, config.noise_estimation)
                weights.APPEND(1.0 / MAX(noise, EPSILON))
            NORMALIZE(weights)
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

### 02_04. MeasureFocus  {#SP_WUS_02_04}

Purpose: Оцінка різкості зображення через аналіз частотного спектру (FFT).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| high_freq_threshold | float | no | 0.3 | ∈ (0.0, 1.0); частка Nyquist-частоти |
| focus_threshold | float | no | 0.15 | ∈ (0.0, 1.0) | Поріг для класифікації is_in_focus (score > focus_threshold → in focus) |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | FocusMeasure | Оцінка різкості |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| ZERO_IMAGE | Зображення повністю чорне (всі пікселі = 0) | Перевірити вхідні дані |

Processing logic (pseudocode):

    FUNCTION MeasureFocus(image, high_freq_threshold):
        IF MAX(image) == 0: RAISE ZERO_IMAGE

        gray = TO_GRAYSCALE(image) IF image.channels == 3 ELSE image
        spectrum = FFT_2D(gray)
        magnitude = ABS(spectrum)

        total_energy = SUM(magnitude^2)
        // Маска високих частот: відстань від центру > threshold × max_radius
        high_mask = DISTANCE_FROM_CENTER(spectrum.shape) > high_freq_threshold × MAX_RADIUS
        high_freq_energy = SUM(magnitude[high_mask]^2)

        score = high_freq_energy / total_energy
        is_in_focus = score > focus_threshold

        RETURN FocusMeasure(score, high_freq_energy, total_energy, is_in_focus)

### 02_05. EstimatePSF  {#SP_WUS_02_05}

Purpose: Оцінка Point Spread Function (PSF) оптичної системи камери.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| method | enum(FFT_AUTO, GAUSSIAN, DISK) | yes | — |
| kernel_size | int | yes | odd; 3..51 |
| sigma | float | no | > 0.0 | Для GAUSSIAN |
| radius | float | no | > 0.0 | Для DISK |

Output:
| Field | Type | Description |
|-------|------|-------------|
| psf | PSFEstimate | Оцінене ядро PSF |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| PSF_ESTIMATION_FAILED | FFT_AUTO не зміг виявити характерний паттерн blur | Спробувати GAUSSIAN або DISK з ручними параметрами |
| INVALID_KERNEL_SIZE | kernel_size < 3 або парне | Задати непарне значення ≥ 3 |

Processing logic (pseudocode):

    FUNCTION EstimatePSF(image, method, kernel_size, sigma, radius):
        IF kernel_size < 3 OR kernel_size % 2 == 0: RAISE INVALID_KERNEL_SIZE

        IF method == GAUSSIAN:
            kernel = GAUSSIAN_KERNEL(kernel_size, sigma)
            blur_type = GAUSSIAN
            estimated_radius = sigma × 2

        ELSE IF method == DISK:
            kernel = DISK_KERNEL(kernel_size, radius)
            blur_type = DISK
            estimated_radius = radius

        ELSE IF method == FFT_AUTO:
            gray = TO_GRAYSCALE(image)
            spectrum = FFT_2D(gray)
            // Аналіз спаду амплітуди в частотній області
            // Gaussian blur → spectrum спадає як Gaussian
            // Disk blur → spectrum має характерні нулі (Airy pattern)
            (blur_type, estimated_radius) = ANALYZE_SPECTRAL_FALLOFF(spectrum)
            IF blur_type == UNKNOWN: RAISE PSF_ESTIMATION_FAILED
            kernel = RECONSTRUCT_PSF(blur_type, estimated_radius, kernel_size)

        kernel = kernel / SUM(kernel)  // Нормалізація
        RETURN PSFEstimate(kernel, kernel_size, method, blur_type, estimated_radius)

### 02_06. RestoreImage  {#SP_WUS_02_06}

Purpose: Відновлення зображення — DeBlur та/або FFT-підсилення контрасту.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| config | RestorationConfig | yes | enabled == true |
| psf | PSFEstimate or null | no | Обов'язковий для WIENER, RICHARDSON_LUCY |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | RestorationResult | Відновлене зображення та метадані |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| PSF_REQUIRED | deblur_method ∈ {WIENER, RICHARDSON_LUCY} і psf == null | Спершу запустити EstimatePSF або задати PSF вручну |
| DEBLUR_MODEL_NOT_FOUND | deblur_model_path вказує на неіснуючий файл | Завантажити модель |
| DEBLUR_DIVERGED | Richardson-Lucy ітерації не збіглися (значення ростуть) | Зменшити rl_iterations або перевірити PSF |
| GPU_UNAVAILABLE | device = GPU, але GPU недоступний | Перемкнути на CPU |

Processing logic (pseudocode):

    FUNCTION RestoreImage(image, config, psf):
        start_time = NOW()
        focus_before = MeasureFocus(image)
        result = COPY(image)

        // Етап 1: DeBlur (якщо задано)
        IF config.deblur_method != NONE:
            IF config.deblur_method == WIENER:
                IF psf IS NULL: RAISE PSF_REQUIRED
                spectrum = FFT_2D(result)
                psf_spectrum = FFT_2D(PAD_TO(psf.kernel, result.shape))
                // H_wiener = conj(H) / (|H|^2 + 1/SNR)
                snr_linear = 10^(config.wiener_snr / 10)
                result = IFFT_2D(WIENER_FILTER(spectrum, psf_spectrum, snr_linear))

            ELSE IF config.deblur_method == RICHARDSON_LUCY:
                IF psf IS NULL: RAISE PSF_REQUIRED
                FOR i IN 1..config.rl_iterations:
                    estimate = CONVOLVE(result, psf.kernel)
                    ratio = image / MAX(estimate, EPSILON)
                    correction = CORRELATE(ratio, psf.kernel)
                    result = result × correction
                    IF HAS_DIVERGED(result): RAISE DEBLUR_DIVERGED

            ELSE IF config.deblur_method == BLIND:
                (result, estimated_psf) = BLIND_DECONVOLUTION(result)
                psf = estimated_psf

            ELSE IF config.deblur_method IN {NAFNET, RESTORMER}:
                IF NOT FILE_EXISTS(config.deblur_model_path): RAISE DEBLUR_MODEL_NOT_FOUND
                model = LOAD_DEBLUR_MODEL(config.deblur_method, config.deblur_model_path, config.device)
                result = model.INFERENCE(result)

        // Етап 2: FFT enhancement (якщо задано)
        IF config.fft_enhance != NONE:
            IF config.fft_enhance == HIGH_BOOST:
                blurred = GAUSSIAN_BLUR(result, sigma=1.0)
                high_pass = result - blurred
                result = result + config.high_boost_factor × high_pass

            ELSE IF config.fft_enhance == HOMOMORPHIC:
                log_image = LOG(result + EPSILON)
                spectrum = FFT_2D(log_image)
                // Фільтр: gamma_l для низьких частот, gamma_h для високих
                filter = HOMOMORPHIC_FILTER(spectrum.shape, config.homomorphic_gamma_l, config.homomorphic_gamma_h)
                filtered = IFFT_2D(spectrum × filter)
                result = EXP(filtered) - EPSILON

            ELSE IF config.fft_enhance == BANDPASS:
                spectrum = FFT_2D(result)
                mask = BANDPASS_MASK(spectrum.shape, config.bandpass_low_cutoff, config.bandpass_high_cutoff)
                enhanced_spectrum = spectrum × (1 + mask)  // підсилення смуги
                result = IFFT_2D(enhanced_spectrum)

        result = CLIP(result, 0.0, 1.0)
        focus_after = MeasureFocus(result)
        elapsed = NOW() - start_time

        RETURN RestorationResult(result, config.deblur_method, config.fft_enhance,
                                 psf, focus_before, focus_after, elapsed)

### 02_07. UpscaleImage  {#SP_WUS_02_07}

Purpose: Просторове підвищення роздільної здатності одного зображення.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| config | UpscaleConfig | yes | Валідна конфігурація |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | UpscaleResult | HR зображення та метадані |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| MODEL_NOT_FOUND | model_path вказує на неіснуючий файл | Завантажити або вказати правильний шлях до моделі |
| MODEL_LOAD_FAILED | Не вдалося завантажити модель (пошкоджений файл, несумісна архітектура) | Перевірити цілісність моделі |
| GPU_UNAVAILABLE | device = GPU, але GPU недоступний | Перемкнути на CPU |
| OUT_OF_MEMORY | Зображення занадто велике для inference на вибраному пристрої | Зменшити розмір або перемкнути на CPU |
| OFFSETS_REQUIRED | method = MFSR, але offsets не передані | Спершу запустити AccumulateFrames зі стратегією SUBPIXEL |

Processing logic (pseudocode):

    FUNCTION UpscaleImage(image, config):
        start_time = NOW()

        IF config.method == BICUBIC:
            result = BICUBIC_RESIZE(image, config.scale_factor)

        ELSE IF config.method IN {REAL_ESRGAN, SWINIR, HAT}:
            IF NOT FILE_EXISTS(config.model_path): RAISE MODEL_NOT_FOUND
            model = LOAD_MODEL(config.method, config.model_path, config.device)
            IF model IS NULL: RAISE MODEL_LOAD_FAILED
            result = model.INFERENCE(image)

        ELSE IF config.method == MFSR:
            // MFSR не є самостійним Spatial Upscaler — SR виконується
            // всередині AccumulateFrames(strategy=SUBPIXEL) через fusion
            // на HR-сітці. UpscaleImage не викликається для MFSR mode.
            // Pipeline (RunPipeline) маршрутизує MFSR в обхід цього контракту.
            // Якщо UpscaleImage все ж викликано з method=MFSR — це помилка виклику.
            RAISE OFFSETS_REQUIRED

        elapsed = NOW() - start_time
        RETURN UpscaleResult(result, config.scale_factor, config.method, elapsed)

### 02_08. EvaluateQuality  {#SP_WUS_02_08}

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

### 02_09. RunPipeline  {#SP_WUS_02_09}

Purpose: Запуск повного піпелайну: захоплення → детекція → накопичення → відновлення → апскейл → оцінка.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| config | PipelineConfig | yes | Валідна конфігурація |

Output:
| Field | Type | Description |
|-------|------|-------------|
| upscale_result | UpscaleResult | HR зображення та метадані |
| metrics | QualityMetrics | Метрики якості |
| accumulation_result | AccumulationResult or null | Результат накопичення (null для single-frame mode) |
| restoration_result | RestorationResult or null | Результат відновлення (null якщо restoration не задано) |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| SCENE_NOT_STATIC | Детектор руху не знайшов достатньо статичних кадрів | Перевірити стабільність сцени або збільшити threshold |
| (all errors from sub-contracts) | — | Помилки з CaptureFrames, AccumulateFrames, RestoreImage, UpscaleImage, EvaluateQuality пропагуються |

Processing logic (pseudocode):

    FUNCTION RunPipeline(config):
        // 1. Capture
        frames = CaptureFrames(config.source)

        // 2. Filter static frames (if accumulation needed)
        IF config.mode NOT IN {BASELINE, NEURAL_ONLY}:
            static_frames = []
            reference = frames[0]
            FOR frame IN frames[1:]:
                result = DetectMotion(reference, frame, config.motion_threshold, config.motion_method)
                IF result.is_static:
                    static_frames.APPEND(frame)
            IF len(static_frames) < 2: RAISE SCENE_NOT_STATIC
            static_frames.INSERT(0, reference)

            // 3. Accumulate
            accum_result = AccumulateFrames(static_frames, config.accumulation)
            input_image = accum_result.image
        ELSE:
            accum_result = null
            input_image = TO_FLOAT32(frames[0].pixels)

        // 4. Restore (DeBlur / FFT — if configured)
        restoration_result = null
        IF config.restoration IS NOT NULL AND config.restoration.enabled:
            psf = null
            IF config.restoration.deblur_method IN {WIENER, RICHARDSON_LUCY}:
                psf = EstimatePSF(input_image, config.restoration.psf_estimation,
                                  config.restoration.psf_kernel_size,
                                  config.restoration.psf_sigma,
                                  config.restoration.psf_radius)
            restoration_result = RestoreImage(input_image, config.restoration, psf)
            input_image = restoration_result.image

        // 5. Upscale
        upscale_result = UpscaleImage(input_image, config.upscale)

        // 6. Evaluate
        reference_image = null
        IF config.reference_image_path IS NOT NULL:
            reference_image = LOAD_IMAGE(config.reference_image_path)
        metrics = EvaluateQuality(upscale_result.image, reference_image)

        RETURN (upscale_result, metrics, accum_result, restoration_result)

### 02_10. CompareModes  {#SP_WUS_02_10}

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
| OUTPUT_DIR_ERROR | Не вдалося створити або записати в output_dir | Перевірити права доступу |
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

State diagram:

    [IDLE] --run()--> [CAPTURING]
    [CAPTURING] --frames_ready()--> [DETECTING]
    [DETECTING] --static_confirmed()--> [ACCUMULATING]
    [DETECTING] --motion_detected()--> [FALLBACK_SINGLE_FRAME]
    [ACCUMULATING] --accumulated()--> [RESTORING]
    [FALLBACK_SINGLE_FRAME] --> [RESTORING]
    [RESTORING] --restoration_enabled()--> [RESTORING_DEBLUR]
    [RESTORING] --restoration_disabled()--> [UPSCALING]
    [RESTORING_DEBLUR] --deblurred()--> [RESTORING_FFT]
    [RESTORING_FFT] --enhanced()--> [UPSCALING]
    [UPSCALING] --upscaled()--> [EVALUATING]
    [EVALUATING] --done()--> [COMPLETED]
    [any] --error()--> [FAILED]

## 05. Verification Criteria  {#SP_WUS_05}

### 05_01. Functional Expectations  {#SP_WUS_05_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| CaptureFrames | Camera source | Індекс існуючої камери | Список ≥ 1 Frame з валідними полями |
| CaptureFrames | File source | Шлях до відеофайлу | Кадри з файлу у правильному порядку |
| CaptureFrames | Missing source | Неіснуючий файл | SOURCE_UNAVAILABLE |
| DetectMotion | Static scene | Два майже ідентичних кадри | is_static = true, score < threshold |
| DetectMotion | Dynamic scene | Два кадри з різним контентом | is_static = false, score ≥ threshold |
| DetectMotion | Different sizes | Кадри різних розмірів | DIMENSION_MISMATCH |
| AccumulateFrames | Mean strategy | 16 кадрів статичної сцени з шумом | Зображення з меншим шумом (PSNR вищий за окремий кадр) |
| AccumulateFrames | Median strategy | 16 кадрів, 2 з hot pixels | Hot pixels видалені |
| AccumulateFrames | Subpixel strategy | Кадри з мікрозміщеннями | Зображення з більшою кількістю деталей + offsets != null |
| AccumulateFrames | Too few frames | 1 кадр | INSUFFICIENT_FRAMES |
| UpscaleImage | Bicubic ×4 | 320×240 зображення | 1280×960 зображення |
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
| RunPipeline | Scene not static | Відео з рухом | SCENE_NOT_STATIC |
| CompareModes | 5 modes | Baseline, Neural, Hybrid, Deblur+Upscale, Full Restore | Report з ≥ 4 entries, best_mode визначений |

### 05_02. Invariant Checks  {#SP_WUS_05_02}

| Invariant | Verification method |
|-----------|-------------------|
| UpscaleResult dimensions = input × scale_factor | Порівняти output.shape з input.shape × scale |
| AccumulationResult.frame_count = len(input frames) | Перевірити поле після accumulation |
| Float32 output ∈ [0.0, 1.0] | MIN(output) ≥ 0.0 AND MAX(output) ≤ 1.0 |
| FrameBuffer FIFO | Додати max_size+1 кадрів, перевірити що перший видалений |
| QualityMetrics completeness | При reference: psnr, ssim, lpips ≠ null; без reference: brisque, niqe ≠ null |
| MotionResult consistency | is_static відповідає score vs threshold |
| RestorationResult dimensions preserved | output.shape == input.shape (restoration не змінює розміри) |
| FocusMeasure score = high/total | score == high_freq_energy / total_energy |
| PSFEstimate normalization | ABS(SUM(kernel) - 1.0) < 1e-6 |
| RestorationResult focus improvement | focus_after.score ≥ focus_before.score (expected outcome, не invariant — логувати WARNING якщо порушено, не зупиняти піпелайн) |

### 05_03. Integration Scenarios  {#SP_WUS_05_03}

| Scenario | Preconditions | Steps | Expected result |
|----------|--------------|-------|-----------------|
| Full pipeline HYBRID mode | Камера доступна або тестовий відеофайл | 1. CaptureFrames 2. DetectMotion filter 3. AccumulateFrames(MEAN) 4. UpscaleImage(REAL_ESRGAN) 5. EvaluateQuality | HR image з PSNR > baseline bicubic PSNR |
| Comparison of all modes | Тестовий відеофайл зі статичною сценою | CompareModes з усіма 9 режимами | ComparisonReport з ≥ 6 successful entries |
| Graceful degradation | Відео з частковим рухом | RunPipeline(HYBRID) | Або успіх з меншою кількістю кадрів, або SCENE_NOT_STATIC |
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
| Нульовий рух (ідентичні кадри) | Копії одного кадру | Accumulation працює; MEAN = вхідний кадр; SUBPIXEL може знайти offsets (0,0) |
| motion_threshold = 0 | Поріг нуль | Жоден кадр не буде static (score > 0 завжди для реальних кадрів) → SCENE_NOT_STATIC |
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
| External contracts | Жодних. Прототип не надає зовнішнього API |

Повний rollback = видалення директорії проєкту. Ніяких зовнішніх побічних ефектів.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-20 | Initial version — full data structures, contracts, validation, verification criteria |
| 2026-05-20 | v1.1 — Added restoration stage: RestorationConfig (01_08), FocusMeasure (01_09), PSFEstimate (01_10), RestorationResult (01_11). New contracts: MeasureFocus (02_04), EstimatePSF (02_05), RestoreImage (02_06). 3 new pipeline modes: DEBLUR_UPSCALE, FFT_UPSCALE, FULL_RESTORE. Updated RunPipeline with restoration step. DeBlur methods: Wiener, Richardson-Lucy, Blind, NAFNet, Restormer. FFT methods: High-boost, Homomorphic, Bandpass filtering |
| 2026-05-20 | v1.2 — Review fixes: motion_threshold default per-method (MAE=0.02, SSIM=0.95); MeasureFocus.focus_threshold as explicit parameter; FocusMeasure.score invariant clarified (subset guarantee); RestorationResult focus improvement reclassified from invariant to expected outcome; ComparisonReport/Entry invariants added; MFSR routing documented in UpscaleImage/UpscaleConfig |
