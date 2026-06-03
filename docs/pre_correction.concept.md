# Software Pre-Correction  {#C_PCR}

> **Code:** C_PCR
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from C_WUS)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md), [C_SND](./sensor_noise_detection.concept.md)
> **Specification:** [SP_PCR](./pre_correction.sp.md)
> **Plan:** [pre_correction.plan.md](./pre_correction.plan.md)
>
> Програмна попередня корекція зображення для оптимальної роботи наступних етапів

## 1. Philosophy  {#C_PCR_01}

### 1.1. Core Principle  {#C_PCR_01_01}

Після захоплення кадру (та опціональної hardware auto-config) — програмна
нормалізація зображення для оптимальної роботи наступних етапів. Це окремий
етап [2], незалежний від Camera Configurator.

Pre-correction працює на рівні software — обробка пікселів у float32 просторі,
на відміну від Camera Configurator (етап [1]), який працює на рівні hardware
через V4L2/OpenCV API.

### 1.2. Design Constraints  {#C_PCR_01_02}

- Кожен метод корекції вмикається/вимикається незалежно
- Порядок застосування фіксований: white_balance → exposure_compensation → gamma_correction → auto_levels
- Всі операції виконуються у float32 просторі [0.0, 1.0]
- Overcorrection warning: якщо >5% пікселів обрізано після корекції

**Scope:**
- **IS:** програмна нормалізація зображення — gamma, white balance, levels, exposure compensation;
  підготовка кадру для Accumulator та Motion Analyzer.
- **IS NOT:** hardware налаштування камери (це Camera Configurator, етап [1]);
  частотна фільтрація (це FFT Filter, етап [7]); нейронна корекція (це AI Correction, етап [8]).

**Rollback strategy:** Pre-correction не модифікує вхідне зображення. Оригінальний кадр
завжди доступний. Результат — нове зображення в PreCorrectionResult.

## 2. Domain Model  {#C_PCR_02}

### 2.1. Key Entities  {#C_PCR_02_01}

| Entity | Spec reference | Опис |
|--------|---------------|------|
| PreCorrectionConfig | [SP_PCR_01_01](./pre_correction.sp.md#SP_PCR_01_01) | Конфігурація етапу програмної попередньої корекції |
| PreCorrectionResult | [SP_PCR_01_02](./pre_correction.sp.md#SP_PCR_01_02) | Результат програмної попередньої корекції |

## 3. Mechanisms  {#C_PCR_03}

### 3.1. Core Algorithm  {#C_PCR_03_01}

**Методи корекції:**

| Method | Purpose | Adaptive behavior |
|--------|---------|-------------------|
| **Gamma correction** | Нормалізація тонального розподілу. Компенсація нелінійності сенсора | Автоматичний підбір γ за формою гістограми (target: рівномірний розподіл) |
| **White balance** | Усунення колірного відтінку від джерела освітлення | Оцінка по gray world assumption або по найяскравішій ділянці кадру |
| **Levels / Curves** | Розтягування динамічного діапазону на повний 0-255 | Auto-levels: clip 0.5% з кожного краю гістограми |
| **Exposure compensation** | Програмна компенсація, коли hardware exposure недостатня | На основі відхилення mean brightness від цільового значення |

**Порядок застосування:**
1. White balance (колірна корекція)
2. Exposure compensation (яскравість)
3. Gamma correction (тональний розподіл)
4. Levels (динамічний діапазон)

### 3.1a. Performance: parameter estimation  {#C_PCR_03_01a}

Параметри кожної корекції — це **глобальні статистики** (WB: поканальне середнє;
gamma: середня яскравість; auto-levels: перцентилі), а не попіксельні величини. Тому:

- **Підвибірка для оцінки** (`param_sample_step`, дефолт 8): статистики рахуються на
  `result[::N,::N]` (1/N² пікселів) — оцінка майже не змінюється (тисячі семплів), а
  редукції/перцентилі дешевшають у ~N². **Сама корекція застосовується до всіх пікселів.**
  Перцентилі auto-levels (сортування) виграють найбільше.
- **Одне середнє на WB+gamma:** яскравість для gamma — це luma-комбінація поканальних
  середніх (`dot(mean_ch, [0.299,0.587,0.114])`), тож WB-середнє рахується раз і
  пропагується крізь лінійні WB/exposure замість окремого `cvtColor`.
- **No-op коли вимкнено:** незмінений кадр повертається без clip/scan/astype;
  overcorrection-warning діагностична й умовна (не впливає на результат).

Заміряно ~1.8× (WB+gamma) / ~2.6× (з auto-levels) @640×480; вихід лишається float32∈[0,1]
в межах допуску повнокадрового розрахунку.

> **Нюанс (сатурація):** яскравість для gamma тепер = `dot(clip(mean_ch), luma)` (кліп
> *середнього*), а раніше — середнє *кліпнутої* luma. Коли WB/exposure виганяють канальне
> середнє >1 (дуже яскрава сцена + сильний gain), оцінки розходяться і авто-вибір gamma-гілки
> (brighten/target/darken) може відрізнятись. Це адаптивна евристика — вихід завжди валідний;
> у типових конфігах (середні ≤1) збіг ~0.01.

### 3.2. Integration Effects  {#C_PCR_03_02}

**Зв'язок з наступними етапами:**
- Pre-correction полегшує роботу Accumulator (менше варіації між кадрами)
- Нормалізований вхід покращує точність Motion Analyzer (менше хибних детекцій через зміну освітлення)

## 4. Integration Points  {#C_PCR_04}

### 4.1. Dependencies  {#C_PCR_04_01}

| Залежність | Тип | Опис |
|-----------|-----|------|
| NumPy | library | float32 арифметика, гістограми, percentile |
| OpenCV (cv2) | library | Color conversion (для gray world WB) |
| [C_SND](./sensor_noise_detection.concept.md) | extension | Sensor noise detection — розширення pre-correction для оцінки шуму сенсора |

### 4.2. API Surface  {#C_PCR_04_02}

| Contract | Spec reference | Опис |
|----------|---------------|------|
| PreCorrectImage | [SP_PCR_02_01](./pre_correction.sp.md#SP_PCR_02_01) | Програмна попередня корекція зображення |

### 4.3. Relationship to Other Stages  {#C_PCR_04_03}

- **Preceding:** етап [1] Camera Configurator ([C_CAM](./camera_configurator.concept.md)) — hardware
  налаштування камери. Pre-correction доповнює hardware config програмною нормалізацією.
- **Following:** етап [3] Motion Analyzer — аналіз руху між кадрами. Нормалізовані кадри
  дають точніші результати аналізу руху.
- **Extension:** [C_SND](./sensor_noise_detection.concept.md) — Sensor Noise Detection
  розширює Pre-Correction додатковим аналізом шуму сенсора камери.
- Pre-correction є етапом [2] у піпелайні і виконується на кожному кадрі перед
  передачею в Accumulator.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
| 2026-06-03 | Added §3.1a Performance — correction parameters estimated on a strided subsample (`param_sample_step`), single shared per-channel mean for WB+gamma, no-op passthrough when disabled. Optimization only; correction semantics unchanged ([C_PO] data-path work) |
