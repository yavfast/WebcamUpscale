# Adaptive Camera Configuration — Specification  {#SP_CAM}

> **Code:** SP_CAM
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from SP_WUS)
>
> **Concept:** [C_CAM](./camera_configurator.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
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
| sharpness | int or null | no | 1 | Залежить від камери (типово 1..10) | Мінімальний hardware sharpening — уникаємо подвійної обробки з DeBlur/SR |
| contrast | int or null | no | null | Залежить від камери | Нейтральний або стандартний contrast. null = залишити default камери. В adaptive mode — авто |
| brightness_hw | int or null | no | null | Залежить від камери | Hardware brightness. null = залишити default. В adaptive mode — авто |
| gain | int or null | no | 0 | Залежить від камери (типово 0..100) | Мінімальний gain. В adaptive mode: підвищується лише при недостатній exposure |
| saturation | int or null | no | null | Залежить від камери | null = залишити default камери |
| gamma | int or null | no | null | Залежить від камери | null = залишити default камери |
| resolution_width | int or null | no | null | > 0, якщо задано | Бажана ширина. null = залишити поточну |
| resolution_height | int or null | no | null | > 0, якщо задано | Бажана висота. null = залишити поточну |
| backlight_compensation | int or null | no | null | Залежить від камери | null = залишити default камери |
| power_line_frequency | enum(DISABLED, 50HZ, 60HZ) or null | no | null | — | Антимерехтіння. null = залишити default камери |

Invariants:
- `enabled == false` → всі інші поля ігноруються, камера використовується з поточними налаштуваннями
- `adaptive == true` → `contrast`, `brightness_hw`, `gain` можуть автоматично змінюватися; явно задані значення використовуються як initial/fallback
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
| ConfigureCamera | Adaptive mode | CameraConfig з adaptive=true | Параметри підібрані за гістограмою |
| ConfigureCamera | Unsupported param | Параметр, якого камера не підтримує | Параметр у skipped, без помилки |
| ConfigureCamera | Out-of-range value | Значення за межами [min, max] | Значення clamped до діапазону камери |
| ConfigureCamera | Disabled | enabled=false | Порожній результат, камера не змінена |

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
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
