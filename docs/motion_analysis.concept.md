# Motion Analysis (Motion-Aware ROI)  {#C_MOT}

> **Code:** C_MOT
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from C_WUS)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_MOT](./motion_analysis.sp.md)
> **Plan:** [motion_analysis.plan.md](./motion_analysis.plan.md)
>
> Аналіз руху між кадрами з класифікацією типу та виділенням спільного регіону для адаптивного накопичення.

## 1. Philosophy  {#C_MOT_01}

### 1.1. Core Principle  {#C_MOT_01_01}

Замість бінарного рішення «статична / нестатична сцена» Motion Analyzer
класифікує тип руху і адаптує поведінку піпелайну. Це дозволяє максимально
використовувати кадри навіть при наявності руху — глобальні зсуви камери
(вібрація) перетворюються на корисну інформацію для субпіксельної реконструкції,
а локальний рух об'єктів ізолюється маскою, залишаючи статичний фон доступним
для накопичення.

Градація SHIFTED дозволяє використовувати кадри з мікро-зміщеннями, які
раніше відкидались, збільшуючи ефективну кількість кадрів для накопичення.
Для MFSR-режиму ці зміщення є не артефактом, а корисною інформацією —
різниця в субпіксельній позиції дає додаткову просторову інформацію.

Поріг калібрується з урахуванням рівня шуму камери.

### 1.2. Design Constraints  {#C_MOT_01_02}

**Scope:**

| IS | IS NOT |
|----|--------|
| Класифікація руху між парою кадрів (STATIC / SHIFTED / LOCAL_MOTION) | Трекінг об'єктів або оптичний потік |
| Оцінка глобального зміщення через phase correlation | Стабілізація відео (warp/transform) |
| Побудова маски статичних пікселів для LOCAL_MOTION | Сегментація або розпізнавання об'єктів |
| Визначення overlap ROI при глобальному зсуві | Компенсація перспективних спотворень |

**Rollback strategy:** При помилці phase correlation або неможливості класифікації —
fallback до LOCAL_MOTION з побудовою маски статичних пікселів через попіксельну
різницю.

## 2. Domain Model  {#C_MOT_02}

### 2.1. Key Entities  {#C_MOT_02_01}

| Entity | Spec reference | Description |
|--------|---------------|-------------|
| Frame | [SP_WUS_01_01](./webcam_upscale.sp.md#SP_WUS_01_01) | Вхідний кадр зображення |
| MotionResult | [SP_MOT_01_01](./motion_analysis.sp.md#SP_MOT_01_01) | Результат аналізу руху з класифікацією, зміщенням або маскою |

## 3. Mechanisms  {#C_MOT_03}

### 3.1. Core Algorithm  {#C_MOT_03_01}

Motion Analyzer приймає два кадри та класифікує тип руху між ними:

```
Frame A, Frame B
       │
       ▼
  Compute global metric (MAE / SSIM)
       │
  ┌────┴──────────────┐
  │ score < threshold  │ score ≥ threshold
  │ (static)           │ (motion detected)
  ▼                    ▼
  STATIC          Estimate displacement
  (use full       (phase correlation /
   frame)          feature matching)
                       │
                  ┌────┴─────────────┐
                  │ displacement      │ displacement
                  │ is global shift   │ is complex/local
                  ▼                   ▼
             SHIFTED              LOCAL_MOTION
             Crop overlap ROI     Build static pixel mask
             Align & accumulate   Accumulate only masked pixels
```

**Три класи результату:**
- **STATIC** — різниця в межах порогу. Кадри використовуються повністю.
- **SHIFTED** — глобальний зсув камери (вібрація, легкий нахил). Вектор
  зміщення (dx, dy) оцінюється через phase correlation або feature matching.
  Спільний регіон (overlap ROI) вирізається з обох кадрів, вирівнюється
  та передається в Temporal Accumulator.
- **LOCAL_MOTION** — локальний рух об'єктів у сцені (людина пройшла, щось
  впало). Статичні пікселі визначаються порогуванням абсолютної різниці
  кадрів. Маска статичних пікселів передається в Accumulator, який
  накопичує лише замасковану область.

### 3.2. Edge Cases  {#C_MOT_03_02}

| Scenario | Behaviour |
|----------|-----------|
| Глобальний зсув камери (вібрація) | Motion Analyzer класифікує як SHIFTED, оцінює зміщення, вирізає overlap ROI. Accumulator працює з вирівняними кропами |
| Локальний рух об'єкта у сцені | Motion Analyzer класифікує як LOCAL_MOTION, будує маску статичних пікселів. Accumulator накопичує лише замасковані пікселі |
| Overlap ROI занадто малий після зсуву | Якщо спільний регіон < 50% від вихідного кадру — кадр відкидається (недостатньо overlap для корисного накопичення) |
| Субпіксельне зміщення відсутнє (камера ідеально стабільна) | MFSR не дає виграшу; temporal averaging все ще зменшує шум |

## 4. Integration Points  {#C_MOT_04}

### 4.1. Dependencies  {#C_MOT_04_01}

| Dependency | Purpose |
|-----------|---------|
| OpenCV (`cv2.phaseCorrelate`) | Оцінка глобального зміщення через phase correlation |
| NumPy | Обчислення MAE, попіксельних різниць, масок |
| scikit-image (`skimage.metrics`) | Обчислення SSIM |

### 4.2. API Surface  {#C_MOT_04_02}

Єдиний контракт: **AnalyzeMotion** — приймає два кадри, поріг та метод,
повертає MotionResult з класифікацією, зміщенням або маскою.
Детальна специфікація: [SP_MOT_02_01](./motion_analysis.sp.md#SP_MOT_02_01).

### 4.3. Relationship to Other Stages  {#C_MOT_04_03}

```
[1] Capture → [2] Pre-Correction → [3] Motion Analysis → [4] Temporal Accumulation
                                          ▲                        │
                                          │                        ▼
                                     frame pairs            accumulated image
                                     від capture            → [5] DeBlur
```

- **Вхід:** пари кадрів від етапу Capture [1] (після опціональної Pre-Correction [2])
- **Вихід:** MotionResult з класифікацією для кожної пари кадрів:
  - STATIC — кадри передаються повністю в Temporal Accumulation [4]
  - SHIFTED — overlap ROI та зміщення передаються в [4] для вирівняного накопичення
  - LOCAL_MOTION — маска статичних пікселів передається в [4] для mask-aware накопичення
- **Зв'язок із [4] Temporal Accumulation:** Motion Analysis визначає, які пікселі/регіони
  можна безпечно накопичувати. Accumulator використовує MotionResult для адаптації стратегії.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
