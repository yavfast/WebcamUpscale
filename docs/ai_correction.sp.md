# AI Correction — Specification  {#SP_AIC}

> **Code:** SP_AIC
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from SP_WUS)
>
> **Concept:** [C_AIC](./ai_correction.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [ai_correction.plan.md](./ai_correction.plan.md)
>
> Специфікація нейромережевої пост-корекції зображення

## 01. Data Structures  {#SP_AIC_01}

### 01_01. AICorrectionConfig  {#SP_AIC_01_01}

Конфігурація етапу нейромережевої пост-корекції (етап [8]).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Чи увімкнений етап |
| model_type | enum(GENERAL_ENHANCE, DENOISE, FACE_RESTORE, ARTIFACT_REMOVE) | yes | GENERAL_ENHANCE | — | Тип моделі |
| model_path | string | no | null | Файл має існувати, якщо задано | Шлях до ваг моделі |
| strength | float | no | 0.8 | ∈ [0.0, 1.0] | Ступінь корекції (0.0 = bypass, 1.0 = повна заміна на AI output) |
| device | enum(CPU, GPU) | no | CPU | — | Пристрій для inference |

Invariants:
- `enabled == false` → весь етап пропускається
- `strength == 0.0` → фактично bypass (вхід = вихід), але processing_time рахується
- `model_path` обов'язковий якщо `enabled == true`
- Результат: `output = (1 - strength) × input + strength × ai_output`

### 01_02. AICorrectionResult  {#SP_AIC_01_02}

Результат нейромережевої пост-корекції.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Скориговане зображення |
| model_type | enum(GENERAL_ENHANCE, DENOISE, FACE_RESTORE, ARTIFACT_REMOVE) | yes | — | — | Використаний тип моделі |
| strength | float | yes | — | ∈ [0.0, 1.0] | Застосована сила корекції |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки |

Invariants:
- `image` має ті ж розміри, що й вхідне
- `image.dtype == float32`

## 02. Contracts  {#SP_AIC_02}

### 02_01. AICorrectImage  {#SP_AIC_02_01}

Purpose: Нейромережева пост-корекція зображення (етап [8]).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| config | AICorrectionConfig | yes | enabled == true |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | AICorrectionResult | Скориговане зображення |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| AI_MODEL_NOT_FOUND | model_path не існує | Завантажити модель |
| AI_MODEL_LOAD_FAILED | Не вдалося завантажити модель | Перевірити цілісність файлу |
| GPU_UNAVAILABLE | device = GPU, але GPU недоступний | Перемкнути на CPU |
| OUT_OF_MEMORY | Зображення занадто велике для inference | Зменшити розмір або CPU |

Processing logic (pseudocode):

    FUNCTION AICorrectImage(image, config):
        IF NOT FILE_EXISTS(config.model_path): RAISE AI_MODEL_NOT_FOUND
        start_time = NOW()

        model = LOAD_AI_MODEL(config.model_type, config.model_path, config.device)
        IF model IS NULL: RAISE AI_MODEL_LOAD_FAILED

        ai_output = model.INFERENCE(image)
        ai_output = CLIP(ai_output, 0.0, 1.0)

        // Blend with original based on strength
        result = (1.0 - config.strength) × image + config.strength × ai_output

        elapsed = NOW() - start_time
        RETURN AICorrectionResult(result, config.model_type, config.strength, elapsed)

## 03. Validation Rules  {#SP_AIC_03}

### 03_01. Input Validation  {#SP_AIC_03_01}

- Frame pixels: dtype повинен бути float32; інші типи — конвертація або reject
- Float32 зображення: значення поза [0.0, 1.0] обрізаються (clip) з попередженням в лог
- Шляхи до файлів моделей: перевіряються на існування перед завантаженням

### 03_02. Configuration Validation  {#SP_AIC_03_02}

| Rule | Scope | Severity |
|------|-------|----------|
| enabled == true → model_path заданий і файл існує | AICorrectionConfig | must |
| strength ∈ [0.0, 1.0] | AICorrectionConfig | must |
| model_type ∈ {GENERAL_ENHANCE, DENOISE, FACE_RESTORE, ARTIFACT_REMOVE} | AICorrectionConfig | must |
| device ∈ {CPU, GPU} | AICorrectionConfig | must |

## 04. Verification Criteria  {#SP_AIC_04}

### 04_01. Functional Expectations  {#SP_AIC_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| AICorrectImage | General enhance | HR зображення + valid model | Покращена якість, strength applied |
| AICorrectImage | Strength = 0 | Будь-яке зображення | output == input (bypass) |
| AICorrectImage | Model missing | Невірний model_path | AI_MODEL_NOT_FOUND |
| AICorrectImage | GPU unavailable | device=GPU, GPU недоступний | GPU_UNAVAILABLE |
| AICorrectImage | Out of memory | Дуже велике зображення | OUT_OF_MEMORY |

### 04_02. Invariant Checks  {#SP_AIC_04_02}

| Invariant | Verification method |
|-----------|-------------------|
| Output dimensions = input dimensions | Порівняти output.shape з input.shape |
| Float32 output ∈ [0.0, 1.0] | MIN(output) ≥ 0.0 AND MAX(output) ≤ 1.0 |
| output.dtype == float32 | Перевірити dtype результату |
| strength = 0.0 → output == input | Порівняти output з input при bypass |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
