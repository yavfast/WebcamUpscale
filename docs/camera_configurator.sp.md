# Adaptive Camera Configuration — Specification  {#SP_CAM}

> **Code:** SP_CAM
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.3 — added GetHistograms contract)
>
> **Concept:** [C_CAM](./camera_configurator.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Depends on concepts:** [C_PO](./pipeline_optimization.concept.md) (optimization principles: cv2.UMat, optimized libraries)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [camera_configurator.plan.md](./camera_configurator.plan.md)
>
> Специфікація структур даних та контрактів для адаптивного налаштування камери

## 01. Data Structures  {#SP_CAM_01}

### 01_01. CameraConfig  {#SP_CAM_01_01}

Конфігурація налаштування параметрів камери. Підтримує фіксований та адаптивний режими.
Застосовується лише для локальної камери (FrameSourceConfig.type == CAMERA); для IP_CAMERA, FILE, DIRECTORY — ігнорується.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | true | — | Чи застосовувати налаштування |
| adaptive | bool | no | false | — | Адаптивний режим: аналіз гістограми та авто-підбір exposure/gain/contrast |
| target_brightness | int | no | 120 | 40..220 | Цільова середня яскравість для adaptive mode (8-bit scale) |
| adaptation_interval_sec | float | no | 5.0 | ≥ 1.0 | Інтервал ре-адаптації у video stream mode (секунди) |
| brightness_change_threshold | float | no | 0.15 | ∈ (0.0, 1.0) | Мін. зміна яскравості для тригеру ре-адаптації (відносно поточної) |
| sharpness | int or null | no | 1 | UVC типово 0..255 або 0..7; default 128 або 3 | Мінімальний hardware sharpening — уникаємо подвійної обробки з DeBlur/SR. Рекомендовано 0 або 1 |
| contrast | int or null | no | null | UVC типово 0..255 або 0..64; default 128 або 32 | Luma gain. null = залишити default камери. В adaptive mode — авто (знижений для збереження dynamic range) |
| brightness | int or null | no | null | UVC типово 0..255 або -64..64; default 128 або 0 | Black level. null = залишити default. В adaptive mode — авто |
| gain | int or null | no | 0 | UVC типово 0..255 або 0..100; default 0 | Signal amplification. Мінімальний за замовчуванням. В adaptive mode: підвищується лише при недостатній exposure |
| saturation | int or null | no | null | UVC типово 0..255 або 0..128; default 128 або 64 | Chroma gain. null = залишити default камери. В adaptive mode — авто на основі colorfulness metric [C_CAM_04_03] |
| gamma | int or null | no | null | UVC типово 72..500 або 100..300; default 100 (=γ1.0 лінійна) | Тональна крива. null = залишити default камери. 100 = γ1.0 (лінійна, оптимально для SR). В adaptive mode — авто [C_CAM_04_02] |
| resolution_width | int or null | no | null | > 0, якщо задано | Бажана ширина. null = залишити поточну |
| resolution_height | int or null | no | null | > 0, якщо задано | Бажана висота. null = залишити поточну |
| backlight_compensation | int or null | no | null | UVC типово 0..2 або 0..10; default 1 | Компенсація контрсвітла. null = залишити default камери. В adaptive mode — авто на основі center/border ratio [C_CAM_04_05] |
| power_line_frequency | enum(DISABLED, 50HZ, 60HZ, AUTO) or null | no | null | DISABLED(0) / 50HZ(1) / 60HZ(2) / AUTO(3) | Антимерехтіння. null = залишити default камери. Рекомендовано AUTO(3) якщо підтримується |

Invariants:
- `enabled == false` → всі інші поля ігноруються, камера використовується з поточними налаштуваннями
- `adaptive == true` → `contrast`, `brightness`, `gain`, `gamma`, `saturation`, `backlight_compensation` можуть автоматично змінюватися на основі аналізу sample frames; явно задані значення використовуються як initial/fallback. Алгоритми: [C_CAM_04_01]–[C_CAM_04_05]
- Параметри `hue`, `white_balance_temperature`, `exposure_auto` не виносяться в user-configurable поля — вони застосовуються внутрішньо ConfigureCamera (hue=0, exposure_auto=AUTO, WB=auto або default). Див. [C_CAM_02_01]
- `adaptive == false` → фіксовані значення, одноразове застосування
- Поля зі значенням `null` залишають поточний параметр камери без змін
- Фактичне значення обмежене діапазоном конкретної камери — якщо задане значення за межами [min, max] камери, застосовується найближче допустиме

### 01_02. CameraCapabilities  {#SP_CAM_01_02}

Перелік підтримуваних параметрів конкретної камери (read-only, заповнюється при опитуванні).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| camera_index | int | yes | — | ≥ 0 | Індекс камери |
| camera_name | string | yes | — | — | Назва камери (Card type з V4L2) |
| supported_resolutions | list[tuple[int, int]] | yes | — | non-empty | Доступні роздільності (width, height) |
| controls | list[CameraControlInfo] | yes | — | — | Список доступних параметрів з їх діапазонами |

### 01_03. CameraControlInfo  {#SP_CAM_01_03}

Інформація про один параметр камери.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| name | string | yes | — | non-empty | Назва параметра (brightness, contrast, ...) |
| min_value | int | yes | — | — | Мінімальне значення |
| max_value | int | yes | — | ≥ min_value | Максимальне значення |
| step | int | yes | 1 | > 0 | Крок зміни |
| default_value | int | yes | — | ∈ [min_value, max_value] | Значення за замовчуванням |
| current_value | int | yes | — | ∈ [min_value, max_value] | Поточне значення |

Invariants:
- `min_value ≤ default_value ≤ max_value`
- `min_value ≤ current_value ≤ max_value`

### 01_04. SceneAnalysis  {#SP_CAM_01_04}

Результат аналізу sample frames — метрики сцени, зібрані Camera Configurator.
Read-only структура, що передається далі в піпелайн для downstream stages.
Збирається **завжди** коли є sample frames, незалежно від `adaptive` mode.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| mean_brightness | float | yes | — | ∈ [0.0, 255.0] | Середня яскравість sample frames (8-bit scale) |
| colorfulness | float | yes | — | ≥ 0.0 | Colorfulness metric (Hasler-Süsstrunk). ~0 = grayscale, ~30 = neutral, >60 = highly colorful |
| backlight_ratio | float | yes | — | > 0.0 | Border/center brightness ratio. <1.0 = center brighter, >1.8 = strong backlight |
| histogram_percentiles | tuple[float, float, float, float, float] | yes | — | All ∈ [0.0, 255.0], monotonically non-decreasing | Перцентилі яскравості: (p1, p5, p50, p95, p99) |
| dynamic_range | float | yes | — | ∈ [0.0, 1.0] | Корисний діапазон: (p99 - p1) / 255 |
| estimated_noise_level | float | yes | — | ∈ [0.0, 1.0] | Попередня оцінка рівня шуму: середня дисперсія в однорідних регіонах (нормалізована) |
| color_cast | tuple[float, float] | yes | — | — | Зміщення кольору: (a_mean, b_mean) в Lab просторі. (0,0) = нейтральний |
| num_frames_analyzed | int | yes | — | > 0 | Кількість проаналізованих sample frames |

Invariants:
- `histogram_percentiles` — p1 ≤ p5 ≤ p50 ≤ p95 ≤ p99
- `dynamic_range == (p99 - p1) / 255.0` (derived field, завжди консистентний з histogram_percentiles)
- Всі поля заповнюються з sample frames; якщо frames відсутні — SceneAnalysis не створюється (None)

## 02. Contracts  {#SP_CAM_02}

### 02_01. QueryCameraCapabilities  {#SP_CAM_02_01}

Purpose: Опитування камери — отримання списку підтримуваних параметрів та їх діапазонів.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| camera_index | int | yes | ≥ 0 |

Output:
| Field | Type | Description |
|-------|------|-------------|
| capabilities | CameraCapabilities | Інформація про камеру та доступні контроли |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| CAMERA_NOT_FOUND | Камера з вказаним індексом не існує | Перевірити підключення камери |
| CAMERA_BUSY | Камера зайнята іншим процесом | Закрити інші програми, що використовують камеру |

Processing logic (pseudocode):

    FUNCTION QueryCameraCapabilities(camera_index):
        device = OPEN_CAMERA(camera_index)
        IF device IS NULL: RAISE CAMERA_NOT_FOUND

        name = GET_CAMERA_NAME(device)
        resolutions = LIST_SUPPORTED_RESOLUTIONS(device)
        controls = []
        FOR ctrl IN LIST_V4L2_CONTROLS(device):
            controls.APPEND(CameraControlInfo(
                name=ctrl.name,
                min_value=ctrl.min, max_value=ctrl.max,
                step=ctrl.step, default_value=ctrl.default,
                current_value=ctrl.current
            ))
        CLOSE(device)

        RETURN CameraCapabilities(camera_index, name, resolutions, controls)

### 02_02. ConfigureCamera  {#SP_CAM_02_02}

Purpose: Застосування оптимальних налаштувань камери для постобробки.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| camera_index | int | yes | ≥ 0 |
| config | CameraConfig | yes | enabled == true |

Output:
| Field | Type | Description |
|-------|------|-------------|
| applied | dict[string, int] | Фактично застосовані параметри (name → value) |
| skipped | list[string] | Параметри, які камера не підтримує (пропущені) |
| clamped | dict[string, tuple[int, int]] | Параметри, значення яких обрізано до діапазону камери (name → (requested, applied)) |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| CAMERA_NOT_FOUND | Камера не існує | Перевірити підключення |
| CAMERA_BUSY | Камера зайнята | Закрити інші програми |

Processing logic (pseudocode):

    FUNCTION ConfigureCamera(camera_index, config):
        IF NOT config.enabled: RETURN ({}, [], {})

        capabilities = QueryCameraCapabilities(camera_index)
        supported = {c.name: c FOR c IN capabilities.controls}

        applied = {}
        skipped = []
        clamped = {}

        FOR (param_name, requested_value) IN config.as_dict():
            IF requested_value IS NULL: CONTINUE
            IF param_name NOT IN supported:
                skipped.APPEND(param_name)
                CONTINUE

            ctrl = supported[param_name]
            actual = CLAMP(requested_value, ctrl.min_value, ctrl.max_value)
            IF actual != requested_value:
                clamped[param_name] = (requested_value, actual)

            SET_CAMERA_CONTROL(camera_index, param_name, actual)
            applied[param_name] = actual

        // Resolution (окремий механізм)
        IF config.resolution_width IS NOT NULL AND config.resolution_height IS NOT NULL:
            SET_RESOLUTION(camera_index, config.resolution_width, config.resolution_height)
            applied["resolution"] = (config.resolution_width, config.resolution_height)

        RETURN (applied, skipped, clamped)

### 02_03. AnalyzeScene  {#SP_CAM_02_03}

Purpose: Аналіз sample frames — збір метрик сцени для адаптивного режиму та downstream stages.
Виконується завжди коли є sample frames, незалежно від adaptive mode.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| frames | list[Frame] | yes | RGB format |

Output:
| Field | Type | Description |
|-------|------|-------------|
| analysis | SceneAnalysis or None | Зібрані метрики сцени. None якщо frames порожній |

Errors: немає — порожній список frames повертає None (не є помилкою,
бо для FILE/DIRECTORY джерел sample frames можуть бути відсутні).

Implementation notes (per [C_PO](./pipeline_optimization.concept.md)):
- Використовувати `cv2.cvtColor` (не ручну конвертацію) для RGB→Lab
- Використовувати `cv2.Laplacian` (не ручну згортку) для noise estimation
- Використовувати `np.percentile` (vectorized) для histogram percentiles
- Де можливо — приймати/передавати `cv2.UMat` для OpenCL-прискорення (C_PO Level 1)
- Не hot path (5–10 frames), але дотримуватись принципу "оптимізовані бібліотеки, не ручний код"

Processing logic (pseudocode):

    FUNCTION AnalyzeScene(frames):
        IF NOT frames: RETURN None

        // Brightness
        brightness_values = [mean_gray(f) FOR f IN frames]
        mean_brightness = mean(brightness_values)

        // Histogram percentiles (aggregated across all frames)
        all_gray_pixels = CONCATENATE([to_gray(f).flatten() FOR f IN frames])
        p1, p5, p50, p95, p99 = PERCENTILE(all_gray_pixels, [1, 5, 50, 95, 99])
        dynamic_range = (p99 - p1) / 255.0

        // Colorfulness (Lab-based, Hasler-Süsstrunk)
        total_c = 0.0
        FOR frame IN frames:
            lab = cvtColor(frame_uint8, RGB2LAB)
            a = lab[:,:,1] - 128.0
            b = lab[:,:,2] - 128.0
            C = sqrt(std(a)² + std(b)²) + 0.3 * sqrt(mean(a)² + mean(b)²)
            total_c += C
        colorfulness = total_c / len(frames)

        // Color cast (mean a, b channels)
        total_a, total_b = 0.0, 0.0
        FOR frame IN frames:
            lab = cvtColor(frame_uint8, RGB2LAB)
            total_a += mean(lab[:,:,1]) - 128.0
            total_b += mean(lab[:,:,2]) - 128.0
        color_cast = (total_a / len(frames), total_b / len(frames))

        // Backlight ratio (center vs border)
        total_ratio = 0.0
        FOR frame IN frames:
            gray = to_gray(frame)
            h, w = gray.shape
            center = gray[h//3 : 2*h//3, w//3 : 2*w//3]
            border_mean = (SUM(gray) - SUM(center)) / (h*w - (h//3)*(w//3))
            center_mean = mean(center)
            total_ratio += border_mean / max(center_mean, 1.0)
        backlight_ratio = total_ratio / len(frames)

        // Noise estimate (variance in smooth patches)
        noise_estimates = []
        FOR frame IN frames:
            gray = to_gray(frame)
            laplacian = Laplacian(gray, CV_32F)
            noise_estimates.APPEND(std(laplacian) / 255.0)
        estimated_noise = mean(noise_estimates)
        estimated_noise = CLAMP(estimated_noise, 0.0, 1.0)

        RETURN SceneAnalysis(
            mean_brightness, colorfulness, backlight_ratio,
            (p1, p5, p50, p95, p99), dynamic_range,
            estimated_noise, color_cast, len(frames))

### 02_04. GetHistograms  {#SP_CAM_02_04}

Purpose: Отримання поточних гістограм яскравості та насиченості з камери для real-time UI.
Non-blocking — повертає останні закешовані значення з capture loop.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| camera_index | int | yes | ≥ 0 |

Output:
| Field | Type | Description |
|-------|------|-------------|
| brightness | list[float] (256) | Гістограма яскравості (grayscale), 256 bins |
| saturation | list[float] (256) | Гістограма насиченості (HSV S channel), 256 bins |

Errors: немає — повертає порожній dict `{}` якщо камера не підключена.

Processing: обчислюється в CameraService capture loop кожні ~500ms через
`cv2.calcHist`. API handler лише читає кешовані значення (instant return).

## 03. Validation Rules  {#SP_CAM_03}

| Rule | Scope | Severity |
|------|-------|----------|
| `camera_config == true` → source.type повинен бути CAMERA | PipelineConfig (flexible) | must |
| Поля CameraConfig зі значенням не-null обмежені діапазоном камери (clamp) | CameraConfig | must |
| `adaptive == true` → target_brightness ∈ [40, 220] | CameraConfig | must |
| `adaptation_interval_sec` ≥ 1.0 | CameraConfig | must |
| `brightness_change_threshold` ∈ (0.0, 1.0) | CameraConfig | must |

## 04. Verification Criteria  {#SP_CAM_04}

### 04_01. Functional Expectations  {#SP_CAM_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| QueryCameraCapabilities | Існуюча камера | Валідний camera_index | CameraCapabilities з non-empty controls |
| QueryCameraCapabilities | Неіснуюча камера | Невалідний camera_index | CAMERA_NOT_FOUND |
| ConfigureCamera | Fixed mode | CameraConfig з adaptive=false | applied містить задані параметри |
| ConfigureCamera | Adaptive mode | CameraConfig з adaptive=true | Параметри підібрані за аналізом sample frames: brightness/gain/contrast за гістограмою, gamma за формулою [C_CAM_04_02], saturation за colorfulness [C_CAM_04_03], backlight за center/border ratio [C_CAM_04_05] |
| ConfigureCamera | Unsupported param | Параметр, якого камера не підтримує | Параметр у skipped, без помилки |
| ConfigureCamera | Out-of-range value | Значення за межами [min, max] | Значення clamped до діапазону камери |
| ConfigureCamera | Disabled | enabled=false | Порожній результат, камера не змінена |
| AnalyzeScene | Normal scene | 5 frames, нормальне освітлення | mean_brightness ∈ [60, 180], colorfulness ∈ [15, 60], backlight_ratio ∈ [0.8, 1.5] |
| AnalyzeScene | Dark scene | 5 frames, темна сцена | mean_brightness < 50, histogram p50 < 80 |
| AnalyzeScene | Oversaturated | 5 frames, яскраві кольори | colorfulness > 60 |
| AnalyzeScene | Backlit scene | 5 frames, контрсвітло | backlight_ratio > 1.8 |
| AnalyzeScene | Empty frames | [] | Returns None |

### 04_02. Pipeline State Transitions  {#SP_CAM_04_02}

```
[IDLE] --run()--> [CONFIGURING_CAMERA]
[CONFIGURING_CAMERA] --done/skip()--> [CAPTURING]
```

- Етап пропускається якщо `source.type != CAMERA` або `camera.enabled == false`
- Помилка на цьому етапі (CAMERA_NOT_FOUND, CAMERA_BUSY) переводить піпелайн у [FAILED]

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.3 — Added GetHistograms contract (02_04) — non-blocking cached histograms for real-time UI |
| 2026-05-22 | v1.2 — Added SceneAnalysis data structure (01_04) with 8 metrics; Added AnalyzeScene contract (02_03) with pseudocode; Added 5 verification scenarios for AnalyzeScene |
| 2026-05-22 | v1.1 — Expanded adaptive mode invariants to include gamma/saturation/backlight_compensation; Added typical UVC ranges to field constraints; Updated test scenario for adaptive mode |
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
