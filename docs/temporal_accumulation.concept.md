# Temporal Accumulation  {#C_TAC}

> **Code:** C_TAC
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from C_WUS)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_TAC](./temporal_accumulation.sp.md)
> **Plan:** [temporal_accumulation.plan.md](./temporal_accumulation.plan.md)
>
> Часове накопичення N кадрів статичної сцени для зменшення шуму та підвищення деталізації.

## 1. Philosophy  {#C_TAC_01}

### 1.1. Core Principle  {#C_TAC_01_01}

Часове накопичення (Temporal Accumulation) є ключовим етапом піпелайну, який
використовує послідовність кадрів однієї сцени для зменшення шуму та, в режимі
субпіксельної реєстрації, для підвищення просторової роздільної здатності.
Кожен окремий кадр з дешевої камери містить значний шум — усереднення по N кадрам
зменшує гаусів шум у sqrt(N) разів, а медіана ефективно видаляє одиничні викиди
(hot pixels, артефакти стиснення).

Для MFSR-режиму кадри з мікро-зміщеннями (від вібрації камери або природного
тремтіння) дають субпіксельну інформацію, яка при правильній реєстрації та злитті
дозволяє реконструювати зображення вищої роздільної здатності без neural upscaler.

Етап підтримує mask-aware накопичення: коли Motion Analyzer [3] класифікує кадри
як LOCAL_MOTION, Accumulator використовує маски статичних пікселів для накопичення
лише стабільних областей, ігноруючи зони руху.

### 1.2. Design Constraints  {#C_TAC_01_02}

**Scope:**

| IS | IS NOT |
|----|--------|
| Pixel-wise накопичення N кадрів (mean, median, weighted, subpixel) | Neural denoising або AI-based super-resolution |
| Mask-aware accumulation для кадрів з локальним рухом | Часова фільтрація відеопотоку (temporal filtering) |
| Субпіксельна реєстрація через phase correlation | Оптичний потік або dense alignment |
| Fusion на HR-сітці з 5 стратегіями злиття | Генеративне заповнення (inpainting) пропущених пікселів |

**Rollback strategy:** При недостатній кількості кадрів — graceful degradation:
використовуємо стільки кадрів, скільки є; мінімум = 1 (single-frame fallback).
При помилці субпіксельної реєстрації (низький контраст) — fallback на MEAN або MEDIAN стратегію.

## 2. Domain Model  {#C_TAC_02}

### 2.1. Key Entities  {#C_TAC_02_01}

| Entity | Spec reference | Description |
|--------|---------------|-------------|
| Frame | [SP_WUS_01_01](./webcam_upscale.sp.md#SP_WUS_01_01) | Вхідний кадр зображення |
| FrameBuffer | [SP_TAC_01_01](./temporal_accumulation.sp.md#SP_TAC_01_01) | Буфер кадрів для часового накопичення (FIFO) |
| AccumulationConfig | [SP_TAC_01_02](./temporal_accumulation.sp.md#SP_TAC_01_02) | Конфігурація стратегії накопичення |
| AccumulationResult | [SP_TAC_01_03](./temporal_accumulation.sp.md#SP_TAC_01_03) | Результат накопичення: зображення та метадані |
| MotionResult | [SP_MOT_01_01](./motion_analysis.sp.md#SP_MOT_01_01) | Результат аналізу руху (маски для mask-aware accumulation) |

## 3. Mechanisms  {#C_TAC_03}

### 3.1. Core Algorithm  {#C_TAC_03_01}

Стратегії накопичення:

**Просте усереднення (MEAN):**
Pixel-wise mean по N кадрам. Зменшує гаусів шум у sqrt(N) разів.
При наявності масок — masked mean: `sum(pixel * mask) / sum(mask)` per pixel.

**Медіана (MEDIAN):**
Pixel-wise median. Стійкий до одиничних викидів (hot pixels, рідкісні артефакти).
При наявності масок — per-pixel median тільки по валідних кадрах.

**Зважене усереднення (WEIGHTED):**
Вага кожного кадру обернено пропорційна його оцінці шуму.
Noise estimation: MAD (`median(|x - median(x)|) / 0.6745`) — robust estimator.
При наявності масок — masked weighted mean.

**Субпіксельна реєстрація (SUBPIXEL):**
Оцінка зміщення кадрів з субпіксельною точністю (phase-correlation) з подальшим
розміщенням пікселів на сітці вищої роздільної здатності (Lanczos4 інтерполяція).
HR grid fusion: розміщення пікселів на сітці 2x або 4x з інтерполяцією пропусків.

### 3.2. Subpixel Fusion Strategies  {#C_TAC_03_02}

Етап fusion підтримує 5 стратегій злиття вирівняних HR кадрів:

| Strategy | Principle | Strengths | Weaknesses |
|----------|-----------|-----------|------------|
| **Mean** | Просте усереднення | Добре для шуму | Втрачає темні деталі на світлому фоні через asymmetric clipping |
| **Median** | Медіанне злиття | Стійкий до викидів, краще зберігає екстремальні значення | Менш ефективний для шуму ніж mean |
| **Geometric mean** | Логарифмічна шкала | Краще зберігає темні деталі | Чутливий до нульових значень |
| **Max-of-min** | Максимум з попарних мінімумів | Зберігає і темні, і світлі деталі одночасно | Вищий шум у результаті |
| **IBP (Iterative Back-Projection)** | Ітеративна мінімізація помилки реконструкції | Найвища якість | Обчислювально найдорожчий |

### 3.3. Edge Cases  {#C_TAC_03_03}

| Scenario | Behaviour |
|----------|-----------|
| Зміна освітлення (повільна) | Зважене усереднення з більшою вагою останніх кадрів; або адаптивний поріг статичності |
| Камера з дуже сильним стисненням (MJPEG low quality) | Артефакти стиснення — окремий виклик; медіана може частково зняти блокові артефакти |
| Камера з фіксованим паттерном шуму (hot pixels) | Медіана ефективно видаляє; або окремий етап калібровки (dark frame subtraction) |
| Недостатня кількість кадрів для накопичення | Graceful degradation — використовуємо стільки кадрів, скільки є; мінімум = 1 (single-frame fallback) |
| Субпіксельне зміщення відсутнє (камера ідеально стабільна) | MFSR не дає виграшу; temporal averaging все ще зменшує шум |
| Нульовий рух (ідентичні кадри) | Accumulation працює; MEAN = вхідний кадр; SUBPIXEL може знайти offsets (0,0) |
| Різка зміна освітлення під час video stream | Camera Configurator та Pre-Corrector адаптуються. Accumulator скидає вікно при детекції зміни >15% по гістограмі |

## 4. Integration Points  {#C_TAC_04}

### 4.1. Dependencies  {#C_TAC_04_01}

| Dependency | Purpose |
|-----------|---------|
| NumPy | Vectorized pixel-wise operations: mean, median, weighted average |
| OpenCV (`cv2.phaseCorrelate`) | Субпіксельна реєстрація для SUBPIXEL стратегії |
| SciPy (optional) | Альтернативні реалізації для noise estimation |

### 4.2. API Surface  {#C_TAC_04_02}

Єдиний контракт: **AccumulateFrames** — приймає список кадрів, конфігурацію та
опціональні маски, повертає AccumulationResult.
Детальна специфікація: [SP_TAC_02_01](./temporal_accumulation.sp.md#SP_TAC_02_01).

### 4.3. Relationship to Other Stages  {#C_TAC_04_03}

```
[3] Motion Analysis → [4] Temporal Accumulation → [5] DeBlur
      │                       ▲
      │                       │
      └── MotionResult ───────┘
          (masks, ROI)
```

- **Вхід від [3] Motion Analysis:** MotionResult визначає, як накопичувати:
  - STATIC — всі пікселі валідні, накопичення без масок
  - SHIFTED — caller вирізає overlap ROI та вирівнює кадри перед передачею
  - LOCAL_MOTION — маски статичних пікселів передаються як `masks` параметр
- **Вхід від [1] Capture:** список Frame об'єктів (після ROI-нормалізації caller'ом)
- **Вихід до [5] DeBlur:** накопичене зображення зі зменшеним шумом — ідеальний
  вхід для деконволюції, яка б інакше посилювала шум
- **FrameBuffer lifecycle:** керується pipeline orchestrator — скидається при
  детекції значного руху, передає кадри в AccumulateFrames при достатній кількості

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
