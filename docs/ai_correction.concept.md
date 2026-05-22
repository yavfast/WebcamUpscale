# AI Correction — Neural Post-Processing  {#C_AIC}

> **Code:** C_AIC
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from C_WUS)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_AIC](./ai_correction.sp.md)
> **Plan:** [ai_correction.plan.md](./ai_correction.plan.md)
>
> Нейромережева пост-корекція — фінальний етап обробки повністю зібраного HR-зображення

## 1. Philosophy  {#C_AIC_01}

### 1.1. Core Principle  {#C_AIC_01_01}

Фінальний опціональний етап обробки (етап [8]) — нейромережева корекція результату.
Працює на повністю обробленому HR-зображенні (після усіх попередніх етапів:
accumulation, deblur, upscale, FFT filter).

AI Correction використовує pretrained моделі, не тренує нових. Це критично важлива
відмінність: модуль є споживачем готових ваг, а не тренувальним pipeline.

Strength parameter (0.0-1.0) контролює ступінь корекції через blending з оригіналом:

```
result = (1 - strength) × input + strength × ai_output
```

Це дозволяє плавно контролювати вплив нейромережі — від повного bypass (strength=0.0)
до повної заміни на AI output (strength=1.0).

### 1.2. Design Constraints  {#C_AIC_01_02}

**Scope:**

| IS | IS NOT |
|----|--------|
| Нейромережева пост-корекція HR-зображення (етап [8]) | Тренування моделей |
| Використання pretrained моделей | Нейромережевий апскейл (етап [6]) |
| Фінальний етап pipeline | Деноізинг на етапі accumulation |
| Blending з оригіналом через strength | Повна заміна без контролю |

**Rollback strategy:** Етап опціональний (`enabled == false` за замовчуванням).
При `strength == 0.0` — фактично bypass (вхід = вихід), але processing_time рахується.
При помилці завантаження моделі — pipeline може продовжити без AI корекції.

## 2. Domain Model  {#C_AIC_02}

### 2.1. Key Entities  {#C_AIC_02_01}

| Entity | Spec ref | Description |
|--------|----------|-------------|
| AICorrectionConfig | [SP_AIC_01_01](./ai_correction.sp.md#SP_AIC_01_01) | Конфігурація: тип моделі, шлях, strength, device |
| AICorrectionResult | [SP_AIC_01_02](./ai_correction.sp.md#SP_AIC_01_02) | Результат: скориговане зображення, метадані |

## 3. Mechanisms  {#C_AIC_03}

### 3.1. Core Algorithm  {#C_AIC_03_01}

**Задачі AI Correction:**
- **Усунення артефактів обробки** — артефакти від accumulation (ghosting),
  DeBlur (ringing), upscale (aliasing, hallucinated details)
- **Підвищення перцептуальної якості** — покращення деталей, текстур,
  натуральності зображення
- **Деноіз залишкового шуму** — шум, що залишився після accumulation
  або був підсилений DeBlur
- **Спеціалізована корекція** — наприклад, покращення облич (GFPGAN-class),
  текстур, тексту

**Типи моделей:**

| Type | Models | Use case |
|------|--------|----------|
| **GENERAL_ENHANCE** | Real-ESRGAN (без апскейлу, scale=1), BSRGAN | Загальне покращення якості |
| **DENOISE** | NAFNet, Restormer | Видалення залишкового шуму |
| **FACE_RESTORE** | GFPGAN, CodeFormer | Покращення облич на зображенні |
| **ARTIFACT_REMOVE** | Pretrained on compression/processing artifacts | Видалення специфічних артефактів |

**Алгоритм:**
1. Перевірити існування файлу ваг моделі
2. Завантажити модель відповідного типу на вибраний device (CPU/GPU)
3. Виконати inference на вхідному HR-зображенні
4. Обмежити вихід: `ai_output = CLIP(ai_output, 0.0, 1.0)`
5. Blending з оригіналом: `result = (1 - strength) × input + strength × ai_output`

## 4. Integration Points  {#C_AIC_04}

### 4.1. Dependencies  {#C_AIC_04_01}

| Dependency | Purpose |
|------------|---------|
| torch (PyTorch) | Завантаження та inference pretrained моделей |
| Model-specific loaders | Завантажувачі для Real-ESRGAN, NAFNet, GFPGAN тощо |
| numpy | Масиви, арифметичні операції (blending) |

### 4.2. API Surface  {#C_AIC_04_02}

Єдиний контракт: [AICorrectImage](./ai_correction.sp.md#SP_AIC_02_01) —
приймає HR-зображення та AICorrectionConfig, повертає AICorrectionResult.

### 4.3. Relationship to Other Stages  {#C_AIC_04_03}

```
... → [6] Upscale → [7] FFT Filter → [8] AI Correction → [Evaluate]
```

- **Вхід:** повністю оброблене HR-зображення (після всіх попередніх етапів)
- **Вихід:** фінальне скориговане зображення для оцінки якості (Evaluate)

AI Correction — фінальний етап обробки в pipeline. Він працює на повністю
зібраному HR-зображенні, що пройшло accumulation, deblur, upscale та
опціонально FFT filter. Це означає, що AI Correction бачить сукупність
всіх артефактів попередніх етапів і може їх компенсувати.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
