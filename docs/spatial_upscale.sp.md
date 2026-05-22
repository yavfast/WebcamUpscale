# Просторовий апскейл (Spatial Upscale) — Specification  {#SP_SUP}

> **Code:** SP_SUP
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from SP_WUS)
>
> **Concept:** [C_SUP](./spatial_upscale.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [spatial_upscale.plan.md](./spatial_upscale.plan.md)
>
> Специфікація структур даних та контрактів для етапу [6] просторового
> підвищення роздільної здатності: інтерполяція, neural SR, shader-compatible backend'и.

## 01. Data Structures  {#SP_SUP_01}

> Extracted from: [SP_WUS_01](./webcam_upscale.sp.md#SP_WUS_01) (01_06..01_07)

### 01_01. UpscaleConfig  {#SP_SUP_01_01}

> Origin: [SP_WUS_01_06](./webcam_upscale.sp.md#SP_WUS_01_06)

Конфігурація просторового апскейлу.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| method | enum(BICUBIC, REAL_ESRGAN, SWINIR, HAT, MFSR, FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT) | yes | BICUBIC | — | Метод апскейлу |
| scale_factor | int | yes | 4 | 2 or 4 | Коефіцієнт збільшення |
| model_path | string or null | no | null | Обов'язковий для REAL_ESRGAN, SWINIR, HAT | Шлях до файлу ваг моделі |
| device | enum(CPU, GPU) | no | CPU | — | Пристрій для inference нейромережі |
| shader_sharpness | float or null | no | null | ∈ [0.0, 2.0], якщо задано | Override для shader-compatible sharpening profile. `null` = backend default |
| shader_denoise | bool | no | true | — | Чи застосовувати lightweight denoise перед shader-compatible upscale |
| shader_runtime | enum(AUTO, COMPAT, OPENGL_GLSL, VULKAN_WGPU) | no | AUTO | — | Preferred runtime для shader-compatible methods |
| allow_shader_fallback | bool | no | true | — | Дозволяє fallback на compatibility runtime при недоступності зовнішнього runtime |

Invariants:
- Якщо `method ∈ {REAL_ESRGAN, SWINIR, HAT}`, `model_path` обов'язковий і файл повинен існувати
- Якщо `method == MFSR`, UpscaleImage не повинен викликатися безпосередньо — SR виконується в AccumulateFrames(strategy=SUBPIXEL). Pipeline маршрутизує MFSR mode в обхід UpscaleImage. MFSR залишений в enum для єдності типізації конфігурації
- Якщо `method ∈ {FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT}`, `model_path` ігнорується; runtime обирається через `shader_runtime`: `AUTO` намагається використати `OPENGL_GLSL`, потім `VULKAN_WGPU`, і лише потім переходить на `COMPAT`
- Якщо явно запитано `shader_runtime ∈ {OPENGL_GLSL, VULKAN_WGPU}` і runtime недоступний, UpscaleImage або переходить на `COMPAT` при `allow_shader_fallback == true`, або повертає `SHADER_RUNTIME_UNAVAILABLE`
- Якщо `method ∉ {FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT}`, `shader_sharpness`, `shader_denoise`, `shader_runtime` та `allow_shader_fallback` ігноруються
- Якщо `method == BICUBIC`, `model_path`, `shader_sharpness`, `shader_denoise`, `shader_runtime` та `allow_shader_fallback` ігноруються

### 01_02. UpscaleResult  {#SP_SUP_01_02}

> Origin: [SP_WUS_01_07](./webcam_upscale.sp.md#SP_WUS_01_07)

Результат просторового апскейлу.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H_out, W_out, C] | yes | — | float32; значення ∈ [0.0, 1.0] | HR зображення |
| scale_factor | int | yes | — | 2 or 4 | Застосований коефіцієнт |
| method | enum(BICUBIC, REAL_ESRGAN, SWINIR, HAT, MFSR, FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT) | yes | — | — | Використаний метод |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки в секундах |

Invariants:
- `H_out == input_H × scale_factor`
- `W_out == input_W × scale_factor`
- `image.dtype == float32`

## 02. Contracts  {#SP_SUP_02}

> Extracted from: [SP_WUS_02](./webcam_upscale.sp.md#SP_WUS_02) (02_09)

### 02_01. UpscaleImage  {#SP_SUP_02_01}

> Origin: [SP_WUS_02_09](./webcam_upscale.sp.md#SP_WUS_02_09)

Purpose: Просторове підвищення роздільної здатності одного зображення, включно з neural та shader-compatible backend'ами.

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
| SHADER_RUNTIME_UNAVAILABLE | Явно запитаний зовнішній shader runtime недоступний, а fallback вимкнено | Увімкнути fallback або перемкнутися на COMPAT |
| SHADER_BACKEND_FAILED | Shader-compatible backend не зміг завершити обробку | Перемкнутися на BICUBIC або neural method |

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

        ELSE IF config.method IN {FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT}:
            runtime = SELECT_SHADER_RUNTIME(config.shader_runtime,
                                            config.allow_shader_fallback)

            IF runtime == OPENGL_GLSL:
                result = DISPATCH_EXTERNAL_GLSL_SHADER_MULTIPASS(image, config.method,
                                                                 config.scale_factor,
                                                                 config.shader_sharpness,
                                                                 config.shader_denoise)
            ELSE IF runtime == VULKAN_WGPU:
                result = DISPATCH_EXTERNAL_VULKAN_SHADER(image, config.method,
                                                         config.scale_factor,
                                                         config.shader_sharpness,
                                                         config.shader_denoise)
            ELSE IF runtime == COMPAT:
                result = DISPATCH_COMPAT_SHADER_BACKEND(image, config.method,
                                                        config.scale_factor,
                                                        config.shader_sharpness,
                                                        config.shader_denoise)
            ELSE:
                RAISE SHADER_RUNTIME_UNAVAILABLE

        ELSE IF config.method == MFSR:
            // MFSR не є самостійним Spatial Upscaler — SR виконується
            // всередині AccumulateFrames(strategy=SUBPIXEL) через fusion
            // на HR-сітці. UpscaleImage не викликається для MFSR mode.
            // Pipeline (RunPipeline) маршрутизує MFSR в обхід цього контракту.
            // Якщо UpscaleImage все ж викликано з method=MFSR — це помилка виклику.
            RAISE OFFSETS_REQUIRED

        elapsed = NOW() - start_time
        RETURN UpscaleResult(result, config.scale_factor, config.method, elapsed)

## 03. Validation Rules  {#SP_SUP_03}

- Neural methods (REAL_ESRGAN, SWINIR, HAT): `model_path` обов'язковий, файл має існувати
- MFSR: UpscaleImage не викликається напряму — pipeline маршрутизує через AccumulateFrames
- Shader methods: `model_path` ігнорується; runtime обирається через `shader_runtime`
- BICUBIC: всі shader та model параметри ігноруються
- `scale_factor` тільки 2 або 4
- Shader fallback: при `allow_shader_fallback == false` та недоступному runtime — помилка

## 04. Verification Criteria  {#SP_SUP_04}

- `H_out == input_H × scale_factor` та `W_out == input_W × scale_factor`
- `image.dtype == float32` та значення ∈ [0.0, 1.0]
- Час обробки `processing_time_sec ≥ 0.0`
- Для neural methods: модель завантажується один раз та кешується
- Shader runtime fallback: AUTO → OPENGL_GLSL → VULKAN_WGPU → COMPAT
- MFSR через UpscaleImage завжди повертає OFFSETS_REQUIRED

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
