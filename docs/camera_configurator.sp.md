# Adaptive Camera Configuration — Specification  {#SP_CAM}

> **Code:** SP_CAM
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-07-10 (v1.9 — TTL-кеш v4l2-ctl енумерації + інвалідація на set_control; v1.8 — CameraService idle-stop watchdog + client stopped-state transition)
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
- Math-grounded auto-exposure [C_CAM_04_03] **не** є полем CameraConfig — це окремий
  autotune-режим, керований через `POST /api/camera/auto-tune` (`exposure`, `fps_target`) →
  `CameraService.set_autotune` у live capture loop. Параметри методу (`target_brightness`,
  `fps_target`) передаються контракту ComputeExposure [SP_CAM_02_05] викликачем.
  CameraConfig лишається digital-only (brightness/contrast/saturation/gamma/...)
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
| median_brightness | float | yes | — | ∈ [0.0, 255.0] | Медіана яскравості |
| luma_stddev | float | yes | — | ∈ [0.0, 128.0] | Стандартне відхилення яскравості |
| hist_start | int | yes | — | ∈ [0, 255] | Перший bin гістограми з ≥ 0.1% пікселів (де гістограма реально починається) |
| hist_end | int | yes | — | ∈ [0, 255] | Останній bin з ≥ 0.1% пікселів (де гістограма закінчується) |
| clip_low | float | yes | — | ∈ [0.0, 1.0] | Частка пікселів у bins 0-2 (затемнення / crushed blacks) |
| clip_high | float | yes | — | ∈ [0.0, 1.0] | Частка пікселів у bins 253-255 (засвітка / blown highlights) |
| dynamic_range | float | yes | — | ∈ [0.0, 1.0] | Корисний діапазон: (hist_end - hist_start) / 255 |
| luma_entropy | float | no | 0.0 | ∈ [0.0, 8.0] | Shannon entropy гістограми яскравості (256 bins). Інформаційна ціль auto-exposure [C_CAM_04_03]. 8.0 = max (рівномірний розподіл) |
| sat_percentiles | tuple[float, float, float] | yes | — | All ∈ [0.0, 255.0], monotonically non-decreasing | Перцентилі насиченності (HSV S channel): (p5, p50, p95) |
| sat_flatness | float | yes | — | ∈ [0.0, 1.0] | Flatness гістограми насиченності: geomean(H)/mean(H). 1.0 = ідеально рівномірна |
| sat_entropy | float | yes | — | ∈ [0.0, 8.0] | Shannon entropy гістограми насиченності. 8.0 = max (рівномірна по 256 bins) |
| sat_peak_ratio | float | yes | — | ≥ 1.0 | max(H_sat) / mean(H_sat). 1.0 = ідеально рівномірна, > 5.0 = є великий пік |
| colorfulness | float | yes | — | ≥ 0.0 | Colorfulness metric (Hasler-Süsstrunk). Інформаційна метрика для downstream stages |
| backlight_ratio | float | yes | — | > 0.0 | Border/center brightness ratio. <1.0 = center brighter, >1.8 = strong backlight |
| estimated_noise_level | float | yes | — | ∈ [0.0, 1.0] | Попередня оцінка рівня шуму (нормалізована) |
| color_cast | tuple[float, float] | yes | — | — | Зміщення кольору: (a_mean, b_mean) в Lab просторі. (0,0) = нейтральний |
| num_frames_analyzed | int | yes | — | > 0 | Кількість проаналізованих sample frames |

Invariants:
- `0 ≤ hist_start ≤ hist_end ≤ 255`
- `dynamic_range == (hist_end - hist_start) / 255.0`
- `sat_percentiles` — p5 ≤ p50 ≤ p95
- `luma_entropy ∈ [0.0, 8.0]` — Shannon entropy гістограми яскравості (база для auto-exposure)
- `sat_flatness ∈ [0.0, 1.0]` — 0 означає один домінантний bin, 1 — рівномірний розподіл
- `sat_peak_ratio ≥ 1.0` — відношення найбільшого bin до середнього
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

        // Luminance histogram — direct analysis (no percentiles)
        all_gray = CONCATENATE([to_gray(f).flatten() FOR f IN frames])
        mean_brightness = mean(all_gray)
        median_brightness = median(all_gray)
        luma_stddev = stddev(all_gray)
        hist = HISTOGRAM(all_gray, bins=256, range=[0,256])
        threshold = len(all_gray) * 0.001
        significant_bins = WHERE(hist >= threshold)
        hist_start = significant_bins[0]    // перший bin з ≥0.1% пікселів
        hist_end = significant_bins[-1]     // останній
        clip_low = SUM(hist[0:3]) / len(all_gray)     // bins 0-2
        clip_high = SUM(hist[253:256]) / len(all_gray) // bins 253-255
        dynamic_range = (hist_end - hist_start) / 255.0

        // Luminance entropy (information content — auto-exposure target [C_CAM_04_03])
        luma_probs = hist[hist > 0] / len(all_gray)
        luma_entropy = -SUM(luma_probs * log2(luma_probs))   // ∈ [0, 8]

        // Saturation histogram analysis (HSV S channel)
        all_sat = CONCATENATE([cvtColor(f, RGB2HSV)[:,:,1].flatten() FOR f IN frames])
        p5_s, p50_s, p95_s = PERCENTILE(all_sat, [5, 50, 95])
        sat_hist = HISTOGRAM(all_sat, bins=256, range=[0,256])
        nonzero = sat_hist[sat_hist > 0]; K = len(nonzero)
        sat_flatness = CLAMP(exp(sum(log(nonzero))/K) / (sum(nonzero)/K), 0, 1)
        probs = nonzero / sum(sat_hist)
        sat_entropy = -sum(probs * log2(probs))
        sat_peak_ratio = max(sat_hist) / max(mean(sat_hist), 1)

        // Colorfulness, color cast, backlight, noise — unchanged
        ...

        RETURN SceneAnalysis(
            mean_brightness, median_brightness, luma_stddev,
            hist_start, hist_end, clip_low, clip_high, dynamic_range, luma_entropy,
            (p5_s, p50_s, p95_s), sat_flatness, sat_entropy, sat_peak_ratio,
            colorfulness, backlight_ratio,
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

### 02_05. ComputeExposure  {#SP_CAM_02_05}

Purpose: Обчислити наступне значення `exposure_time_absolute` за math-grounded
методом [C_CAM_04_03] — фотометричний закон (груба наводка) + максимізація
ентропії (точна наводка), під FPS-стелею. **Pure-функція** (без побічних ефектів,
без доступу до камери) — застосовується викликачем (live autotune tick / batch).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| scene | SceneAnalysis | yes | non-None (інакше експозиція не змінюється) |
| gray_frame | uint8 ndarray | yes | grayscale кадру (для метрики градієнта/ентропії кандидатів) |
| ctrl_e | CameraControlInfo | yes | name == "exposure_time_absolute" |
| current_e | int | yes | ∈ [ctrl_e.min_value, ctrl_e.max_value] |
| target_brightness | float | yes | ∈ [40, 220] |
| fps_target | float | yes | ≥ 1.0 |

Output:
| Field | Type | Description |
|-------|------|-------------|
| new_exposure | int | Нова витримка ∈ [ctrl_e.min_value, min(ctrl_e.max_value, floor(10000/fps_target))] |

Errors: немає — повертає `current_e` без змін, якщо метрики недоступні
(scene None / порожній gray_frame) або витримка вже в deadband при локальному максимумі.

Processing logic (pseudocode):

    FUNCTION ComputeExposure(scene, gray, ctrl_e, current_e, target_brightness, fps_target):
        t_ceiling = MIN(ctrl_e.max_value, FLOOR(10000 / fps_target))
        L = scene.median_brightness

        // Level 1 — photometric law (coarse), clip-guarded
        IF scene.clip_high > 0.01:
            ratio = 1.0 - MIN(0.5, scene.clip_high * 3.0)        // blown highlights → shorten
        ELSE:
            ratio = target_brightness / MAX(L, 1.0)
        ratio = CLAMP(ratio, 0.5, 2.0)                            // ≤ ±1 stop / tick

        // Level 2 — entropy/gradient max (fine), engaged inside luma deadband
        IF ABS(L - target_brightness) < 6.0 AND scene.clip_high <= 0.01:
            band = [target_brightness - 32, target_brightness + 32]
            best_k, best_J = 1.0, -inf
            FOR k IN {0.71, 0.84, 1.0, 1.19, 1.41}:
                scaled = CLIP(gray * k, 0, 255)
                IF MEAN(scaled) NOT IN band: CONTINUE          // band guard
                H = entropy(histogram(scaled, 256)) / 8.0
                G = MEAN(|Sobel(scaled)|) / 255.0
                J = H + 0.5 * G
                IF J > best_J: best_J, best_k = J, k
            IF best_J > -inf: ratio = best_k                    // else keep L1 ratio

        new_exposure = ROUND(current_e * ratio)
        new_exposure = CLAMP(new_exposure, ctrl_e.min_value, t_ceiling)
        RETURN new_exposure

Implementation notes (per [C_PO]):
- `cv2.Sobel` / `np.histogram` — vectorized бібліотечні реалізації, не ручний код
- Метрика обчислюється на зменшеному кадрі (≤ ~320px по ширині), щоб 5 кандидатів
  лишались дешевими у tick-loop (не hot path, але кожні 300ms)
- Closed-loop: апроксимація digital-scaling Рівня 2 самокоригується на реально
  захопленому кадрі наступного тіку

## 03. Validation Rules  {#SP_CAM_03}

| Rule | Scope | Severity |
|------|-------|----------|
| `camera_config == true` → source.type повинен бути CAMERA | PipelineConfig (flexible) | must |
| Поля CameraConfig зі значенням не-null обмежені діапазоном камери (clamp) | CameraConfig | must |
| `adaptive == true` → target_brightness ∈ [40, 220] | CameraConfig | must |
| `adaptation_interval_sec` ≥ 1.0 | CameraConfig | must |
| `brightness_change_threshold` ∈ (0.0, 1.0) | CameraConfig | must |
| ComputeExposure `fps_target` ≥ 1.0 (clamp у викликача/UI) | ComputeExposure | must |
| ComputeExposure result ∈ [ctrl.min, floor(10000 / fps_target)] | ComputeExposure | must |
| auto-exposure режим → gain тримається на min, auto_exposure→Manual | CameraService autotune | must |

## 04. Verification Criteria  {#SP_CAM_04}

### 04_01. Functional Expectations  {#SP_CAM_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| QueryCameraCapabilities | Існуюча камера | Валідний camera_index | CameraCapabilities з non-empty controls |
| QueryCameraCapabilities | Неіснуюча камера | Невалідний camera_index | CAMERA_NOT_FOUND |
| ConfigureCamera | Fixed mode | CameraConfig з adaptive=false | applied містить задані параметри |
| ConfigureCamera | Adaptive mode | CameraConfig з adaptive=true | Параметри підібрані за аналізом sample frames: brightness+contrast за luminance histogram (p50→128, spread→220) [C_CAM_04_01]; saturation за p50 медіаною saturation histogram (target p50≈100, gamma не змінюється) [C_CAM_04_02]; backlight за center/border ratio [C_CAM_04_05] |
| ConfigureCamera | Unsupported param | Параметр, якого камера не підтримує | Параметр у skipped, без помилки |
| ConfigureCamera | Out-of-range value | Значення за межами [min, max] | Значення clamped до діапазону камери |
| ConfigureCamera | Disabled | enabled=false | Порожній результат, камера не змінена |
| AnalyzeScene | Normal scene | 5 frames, нормальне освітлення | mean_brightness ∈ [60, 180], colorfulness ∈ [15, 60], backlight_ratio ∈ [0.8, 1.5] |
| AnalyzeScene | Dark scene | 5 frames, темна сцена | mean_brightness < 50, histogram p50 < 80 |
| AnalyzeScene | Oversaturated | 5 frames, яскраві кольори | colorfulness > 60, sat_peak_ratio < 3.0 |
| AnalyzeScene | Low saturation | 5 frames, бліда сцена | sat_flatness < 0.3, sat_percentiles spread < 100 |
| AnalyzeScene | Good saturation | 5 frames, нормальні кольори | sat_flatness > 0.5, sat_entropy > 6.5, spread > 200 |
| AnalyzeScene | Backlit scene | 5 frames, контрсвітло | backlight_ratio > 1.8 |
| AnalyzeScene | Empty frames | [] | Returns None |
| AnalyzeScene | luma_entropy | 5 frames, нормальна сцена | luma_entropy ∈ (0, 8], більший для багатотонових сцен |
| ComputeExposure | Underexposed | median=40, target=120, current_e=200, no clip | new_exposure > current_e (триваліша витримка), ≤ ceiling |
| ComputeExposure | Overexposed (clip) | clip_high=0.2, current_e=800 | new_exposure < current_e (коротша витримка) |
| ComputeExposure | FPS ceiling | photometric хоче t=5000, fps_target=30 | new_exposure == 333 (=floor(10000/30)), не перевищує стелю |
| ComputeExposure | In deadband | \|median-target\|<6, no clip | Рівень 2 (entropy): обирає k з найбільшим J у смузі; інакше тримає current_e |
| ComputeExposure | Dark at ceiling | median<target, current_e==ceiling | new_exposure == ceiling (не перевищує; яскравість лишається нижчою — компроміс) |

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
| 2026-07-10 | v1.9 — [TD_20260710_v4l2ctl-fork-storm] TTL-кеш (1.0 с) v4l2-ctl енумерації (`_query_v4l2_controls_full`, `_query_v4l2_framesizes`, шим `_query_v4l2_controls`): UI control-sync у running-стані полить capabilities 2/с, і кожен виклик форкав 3 субпроцеси — ~15-20% ядра на 2-ядерній машині, вкрадені у processing-петлі. Запис контролю (`CameraService.set_control`, шлях configure) інвалідує кеш (`invalidate_v4l2_cache(device)`), тож щойно виставлене значення видиме наступному читанню одразу; auto-tune-зміни видимі зі стейлом ≤ TTL. Тести: test_fps_cap_v4l2_cache.py (TTL hit/expiry/per-device/invalidate) |
| 2026-07-10 | v1.8 — **Idle-stop watchdog** на `CameraService` [TD_20260710_camera-idle-stop]: capture-петля самозупиняється (release камери), якщо `IDLE_STOP_SEC=10` с ніхто не читав кадри/гістограми і auto-tune неактивний — раніше будь-який дотик (probe capabilities, один preview) розкручував камеру назавжди (~1 ядро CPU: cv2/V4L2 decode-потоки) без жодного споживача. Споживачі: `get_frame_bgr` (funnel для rgb/jpeg/grab/MJPEG/stream) і `histograms` штампують активність; property/capabilities-проби — свідомо ні. `CameraPool.get()` прозоро відроджує зупинений сервіс на наступну вимогу (~1 с cold-start, без помилок для споживача). Клієнт: `pollFps` при `active:false` (зовнішня зупинка стріму) переводить UI у stopped-стан (`_onStreamGone`) — нуль подальших запитів замість вічного control-sync/histograms поллінгу; app.js?v=11. Після review (W1–W3): read-only проби `/api/camera/capabilities` та `/api/camera/auto-tune/state` більше **не стартують камеру** (`auto_start=False`; дані з v4l2-ctl, live-властивості — лише коли справжній споживач уже тримає камеру) — інакше stale/чужі клієнти циклили open/release; `stopProcessingStream` теж зупиняє control-sync + гейт `isUiRunning` у самому синку; `CameraPool.get` join-ить stale-потік перед відкриттям (EBUSY-вікно) і переносить user-requested resolution на відроджений сервіс. Тести: test_camera_idle_stop.py (5, fake VideoCapture) |
| 2026-06-07 | v1.7 — **Auto-exposure** [C_CAM_04_03]: SceneAnalysis += `luma_entropy` (∈[0,8], optional default 0.0); new contract **02_05 ComputeExposure** (pure: photometric law + entropy/Sobel max, FPS ceiling); AE is an autotune-only mode (`POST /api/camera/auto-tune` exposure/fps_target → CameraService), **not** a CameraConfig field — CameraConfig stays digital-only; AnalyzeScene pseudocode += luma_entropy; 3 validation rules + 6 verification scenarios |
| 2026-05-23 | v1.6 — Saturation auto-tune: p50 proportional control (target≈100, deadband±8), gamma decoupled; histogram outlier filtering (5-bin median); adaptive mode spec updated |
| 2026-05-23 | v1.5 — SceneAnalysis: replaced histogram_percentiles with hist_start/hist_end/clip_low/clip_high/median_brightness; removed p1/p5/p50/p95/p99; dynamic_range now based on hist_start/hist_end; AnalyzeScene pseudocode updated to direct histogram analysis |
| 2026-05-23 | v1.4 — SceneAnalysis: added luma_stddev, sat_percentiles (p5/p50/p95), sat_flatness, sat_entropy, sat_peak_ratio; AnalyzeScene pseudocode updated with saturation histogram analysis (HSV S channel, flatness via Wiener entropy, Shannon entropy, peak ratio); adaptive mode verification updated to reference coupled pairs [C_CAM_04_01]+[C_CAM_04_02]; added 2 new verification scenarios (low/good saturation) |
| 2026-05-22 | v1.3 — Added GetHistograms contract (02_04) — non-blocking cached histograms for real-time UI |
| 2026-05-22 | v1.2 — Added SceneAnalysis data structure (01_04) with 8 metrics; Added AnalyzeScene contract (02_03) with pseudocode; Added 5 verification scenarios for AnalyzeScene |
| 2026-05-22 | v1.1 — Expanded adaptive mode invariants to include gamma/saturation/backlight_compensation; Added typical UVC ranges to field constraints; Updated test scenario for adaptive mode |
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
