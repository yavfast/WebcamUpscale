# Software Pre-Correction — Specification  {#SP_PCR}

> **Code:** SP_PCR
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from SP_WUS)
>
> **Concept:** [C_PCR](./pre_correction.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [pre_correction.plan.md](./pre_correction.plan.md)
>
> Специфікація структур даних та контрактів для програмної попередньої корекції зображення

## 01. Data Structures  {#SP_PCR_01}

### 01_01. PreCorrectionConfig  {#SP_PCR_01_01}

Конфігурація етапу програмної попередньої корекції зображення (етап [2]).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Чи увімкнений етап |
| gamma_correction | bool | no | true | — | Автоматична gamma-корекція за формою гістограми |
| gamma_target | float | no | 1.0 | ∈ (0.1, 5.0) | Цільове значення gamma (1.0 = без зміни, < 1.0 = яскравіше, > 1.0 = темніше). Ігнорується якщо gamma_correction = false |
| white_balance | bool | no | true | — | Автоматичний баланс білого (gray world assumption) |
| auto_levels | bool | no | false | — | Автоматичне розтягування динамічного діапазону |
| levels_clip_percent | float | no | 0.5 | ∈ (0.0, 5.0) | Відсоток відсікання з кожного краю гістограми для auto_levels |
| exposure_compensation | float | no | 0.0 | ∈ (-2.0, 2.0) | Програмна компенсація експозиції (EV). 0.0 = без зміни |

Invariants:
- `enabled == false` → весь етап пропускається, інші поля ігноруються
- Порядок застосування: white_balance → exposure_compensation → gamma_correction → auto_levels
- Кожен підметод незалежний: можна увімкнути лише white_balance без gamma

### 01_02. PreCorrectionResult  {#SP_PCR_01_02}

Результат програмної попередньої корекції.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Скориговане зображення |
| applied_gamma | float | no | null | > 0.0 | Фактично застосоване gamma (null якщо gamma_correction = false) |
| white_balance_gains | tuple[float, float, float] or null | no | null | — | RGB gains для WB (null якщо white_balance = false) |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки в секундах |

Invariants:
- `image` має ті ж просторові розміри (H, W, C), що й вхідне зображення
- `image.dtype == float32`

## 02. Contracts  {#SP_PCR_02}

### 02_01. PreCorrectImage  {#SP_PCR_02_01}

Purpose: Програмна попередня корекція зображення (етап [2]).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| config | PreCorrectionConfig | yes | enabled == true |
| dark_frame | ndarray[H, W, C] or null | no | float32; той самий shape; пробрасується у DetectAndCorrectNoise [SP_SND_02_02] |
| defect_mask | ndarray[H, W, C] or null | no | bool; той самий shape; пробрасується у DetectAndCorrectNoise |
| flat_field | ndarray[H, W, C] or null | no | float32 > 0; той самий shape; пробрасується у DetectAndCorrectNoise |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | PreCorrectionResult | Скориговане зображення та метадані |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| (none) | — | PreCorrectImage не генерує помилок, лише попередження |

Warnings (non-halting):
| Code | Condition | Guidance |
|------|-----------|----------|
| OVERCORRECTION | Після корекції > 5% пікселів обрізано (clipped) | Зменшити strength або вимкнути окремі методи. Логується як WARNING |

Processing logic (pseudocode):

    FUNCTION PreCorrectImage(image, config):
        start_time = NOW()
        result = COPY(image)
        wb_gains = null
        applied_gamma = null

        // 1. White balance (gray world assumption)
        IF config.white_balance:
            mean_per_channel = MEAN(result, axis=(0,1))  // [mean_R, mean_G, mean_B]
            gray_mean = MEAN(mean_per_channel)
            wb_gains = (gray_mean / mean_per_channel[R],
                        gray_mean / mean_per_channel[G],
                        gray_mean / mean_per_channel[B])
            result = result * wb_gains

        // 2. Exposure compensation
        IF config.exposure_compensation != 0.0:
            factor = 2.0 ^ config.exposure_compensation
            result = result * factor

        // 3. Gamma correction
        IF config.gamma_correction:
            // Auto-gamma: аналіз гістограми для підбору gamma
            mean_brightness = MEAN(TO_GRAYSCALE(result))
            IF mean_brightness < 0.4:
                applied_gamma = 0.7  // brighten
            ELSE IF mean_brightness > 0.7:
                applied_gamma = 1.5  // darken
            ELSE:
                applied_gamma = config.gamma_target
            result = POWER(result, 1.0 / applied_gamma)

        // 4. Auto-levels
        IF config.auto_levels:
            low = PERCENTILE(result, config.levels_clip_percent)
            high = PERCENTILE(result, 100 - config.levels_clip_percent)
            result = (result - low) / (high - low)

        result = CLIP(result, 0.0, 1.0)

        // Check overcorrection
        clipped_ratio = MEAN(image != CLIP(result_unclipped, 0, 1))
        IF clipped_ratio > 0.05: LOG_WARNING("OVERCORRECTION")

        elapsed = NOW() - start_time
        RETURN PreCorrectionResult(result, applied_gamma, wb_gains, elapsed)

## 03. Validation Rules  {#SP_PCR_03}

| Rule | Scope | Severity |
|------|-------|----------|
| `levels_clip_percent` ∈ (0.0, 5.0) | PreCorrectionConfig | must |
| `gamma_target` ∈ (0.1, 5.0) | PreCorrectionConfig | must |
| `exposure_compensation` ∈ (-2.0, 2.0) | PreCorrectionConfig | must |
| `stages.pre_correction == true` → `pre_correction` config обов'язковий | PipelineConfig (flexible) | must |
| Input image dtype == float32 | PreCorrectImage | must |
| Input image values ∈ [0.0, 1.0] | PreCorrectImage | must (clip з попередженням) |

## 04. Verification Criteria  {#SP_PCR_04}

### 04_01. Functional Expectations  {#SP_PCR_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| PreCorrectImage | Auto gamma on dark image | Темне зображення (mean < 0.3) | applied_gamma < 1.0, output brighter |
| PreCorrectImage | White balance on tinted | Зображення з синім відтінком | wb_gains[B] < 1.0, wb_gains[R] > 1.0 |
| PreCorrectImage | Auto levels | Низькоконтрастне зображення (range 0.2-0.8) | Output range ≈ 0.0-1.0 |
| PreCorrectImage | Disabled | enabled=false | Етап пропускається, кадр без змін |
| PreCorrectImage | Overcorrection | Зображення з екстремальними значеннями | OVERCORRECTION warning, >5% clipped |

### 04_02. Invariant Checks  {#SP_PCR_04_02}

| Invariant | Verification method |
|-----------|-------------------|
| Float32 output ∈ [0.0, 1.0] | MIN(output) ≥ 0.0 AND MAX(output) ≤ 1.0 |
| Output dimensions == input dimensions | output.shape == input.shape |
| Output dtype == float32 | output.dtype == np.float32 |

### 04_03. Pipeline Integration  {#SP_PCR_04_03}

| Scenario | Preconditions | Steps | Expected result |
|----------|--------------|-------|-----------------|
| Pre-correction + accumulation | Pre-correction normalizes frames before accumulation | Pre-correct → Accumulate | Accumulation на нормалізованих кадрах, менше варіації |
| Flexible stages: pre_correction enabled | stages.pre_correction=true, config provided | RunPipeline з pre-correction | Pre-correction applied before motion analysis |

### 04_04. Pipeline State Transitions  {#SP_PCR_04_04}

```
[CAPTURING] --frames_ready()--> [PRE_CORRECTING]
[PRE_CORRECTING] --done/skip()--> [ANALYZING_MOTION]
```

- Етап пропускається якщо `pre_correction.enabled == false` або конфігурація не задана
- Pre-correction не генерує fatal errors — лише warnings (OVERCORRECTION)

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
