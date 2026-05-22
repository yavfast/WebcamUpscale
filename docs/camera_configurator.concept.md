# Adaptive Camera Configuration  {#C_CAM}

> **Code:** C_CAM
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.2 — added SceneAnalysis as pipeline artifact for downstream stages)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md), [C_PO](./pipeline_optimization.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_CAM](./camera_configurator.sp.md)
> **Plan:** [camera_configurator.plan.md](./camera_configurator.plan.md)
>
> Адаптивне налаштування параметрів камери для оптимального вхідного сигналу

## 1. Philosophy  {#C_CAM_01}

### 1.1. Core Principle  {#C_CAM_01_01}

Піпелайн автоматично налаштовує параметри камери, адаптуючись до поточних
умов освітлення. Мета — отримати оптимальний вхідний сигнал для подальшої
обробки.

Етап [1] є опціональним і застосовується лише для live-камери (локальної).
Для файлового або директорного джерела — пропускається. Підтримка параметрів
залежить від конкретної камери — конфігуратор опитує доступні контроли і
застосовує лише ті, які підтримуються.

### 1.2. Design Constraints  {#C_CAM_01_02}

**Фіксовані принципи (не залежать від умов):**
- **Мінімальний hardware sharpening** — камера не повинна додавати штучну різкість,
  бо це створює артефакти, які заважають DeBlur та SR. Sharpness → мінімум.
- **Нейтральний hue** — зміщення відтінку (hue) залишається на default (0).
  Корекція відтінку виконується програмно на етапі Pre-Correction при потребі.
- **Лінійна або близька до лінійної gamma** — для пост-обробки (SR, DeBlur) краще
  мати максимум деталей у тінях і світлах. Gamma → 100 (1.0, лінійна) або
  default камери. Адаптивна корекція можлива в adaptive mode.
- **Нейтральна saturation** — надмірна насиченість створює артефакти при SR.
  Saturation → default камери або трохи нижче. Адаптивна корекція можлива
  в adaptive mode на основі аналізу колориметрії.

**Scope:**
- **IS:** налаштування параметрів локальної камери через V4L2/OpenCV API; опитування
  можливостей камери; адаптивний режим з аналізом гістограми; відкат до default.
- **IS NOT:** програмна корекція зображення (це Pre-Correction, етап [2]);
  підтримка IP-камер (для них camera config ігнорується).

**Rollback strategy:** параметри камери можна повернути до default значень
з CameraControlInfo.default_value. Камера зберігає стан лише протягом сесії.

## 2. Parameter Reference  {#C_CAM_02}

### 2.1. V4L2 Controls — Semantics and Ranges  {#C_CAM_02_01}

Кожен параметр камери відповідає стандартному V4L2 User Control з визначеною
семантикою. Фактичні діапазони залежать від конкретної камери — конфігуратор
опитує їх через V4L2 API. Нижче наведено типові діапазони UVC-камер та
рекомендовані значення для нашого піпелайну.

| Параметр | V4L2 CID | V4L2 Semantics | Типовий діапазон UVC | Типовий default | Наша рекомендація | Adaptive? |
|----------|----------|----------------|---------------------|----------------|-------------------|-----------|
| **brightness** | V4L2_CID_BRIGHTNESS | Black level (зміщення рівня чорного) | 0..255 або -64..64 | 128 або 0 | default камери; в adaptive — авто | Так |
| **contrast** | V4L2_CID_CONTRAST | Luma gain (посилення яскравості) | 0..255 або 0..64 | 128 або 32 | Нейтральний або знижений; в adaptive — авто | Так |
| **saturation** | V4L2_CID_SATURATION | Chroma gain (посилення кольору) | 0..255 або 0..128 | 128 або 64 | default або -10..15% від default; в adaptive — авто | Так |
| **hue** | V4L2_CID_HUE | Color balance (зміщення відтінку) | -40..40 або -180..180 | 0 | 0 (завжди нейтральний) | Ні |
| **gamma** | V4L2_CID_GAMMA | Gamma adjust (тональна крива) | 72..500 або 100..300 | 100 (= γ1.0, лінійна) | 100 (лінійна); в adaptive — авто | Так |
| **sharpness** | V4L2_CID_SHARPNESS | Edge enhancement filter | 0..255 або 0..7 | 128 або 3 | Мінімум (0 або 1) — завжди | Ні |
| **gain** | V4L2_CID_GAIN | Signal amplification | 0..255 або 0..100 | 0 | 0 (мінімум); в adaptive — авто | Так |
| **backlight_compensation** | V4L2_CID_BACKLIGHT_COMPENSATION | Backlight compensation | 0..2 або 0..10 | 1 | default; в adaptive — авто | Так |
| **white_balance_temperature** | V4L2_CID_WHITE_BALANCE_TEMPERATURE | Color temperature (K) | 2800..6500 | 4600 | Auto WB preferred; fallback 4600K | Так |
| **power_line_frequency** | V4L2_CID_POWER_LINE_FREQUENCY | Anti-flicker filter | DISABLED(0) / 50HZ(1) / 60HZ(2) / AUTO(3) | 1 (50Hz) | AUTO(3) якщо підтримується, інакше 50Hz | Ні |
| **exposure_auto** | V4L2_CID_EXPOSURE_AUTO | Auto exposure mode | AUTO(3) / MANUAL(1) / SHUTTER_PRIORITY / APERTURE_PRIORITY | 3 (AUTO) | AUTO як відправна точка; в adaptive — fine-tune | Так |

**Важливо:** діапазони в таблиці — типові для UVC-камер (Logitech C920/C922, Microsoft LifeCam тощо).
Фактичний діапазон завжди визначається через `v4l2-ctl --list-ctrls` або OpenCV `cap.get()`.
Якщо запитане значення виходить за межі [min, max] камери — clamp до найближчого допустимого.

### 2.2. Gamma — інтерпретація значень  {#C_CAM_02_02}

V4L2 gamma зберігається як ціле число, де значення інтерпретується як γ × 100:
- **100** → γ = 1.0 — лінійна передаточна функція (без корекції)
- **220** → γ = 2.2 — sRGB-подібна крива (стандарт для дисплеїв)
- **72** → γ = 0.72 — підвищений контраст у тінях
- **500** → γ = 5.0 — сильне стиснення діапазону (рідко корисно)

Для пост-обробки (SR, DeBlur, FFT) оптимально γ = 1.0 (100), оскільки це
зберігає максимум інформації в тінях і світлах без нелінійних спотворень.

### 2.3. Saturation — інтерпретація значень  {#C_CAM_02_03}

V4L2 saturation = chroma gain. Значення залежить від діапазону камери:
- **Діапазон 0..255:** default=128 означає нейтральну насиченість. Менше 128 —
  зменшена, більше — підвищена. 0 = повна десатурація (grayscale).
- **Діапазон 0..128:** default=64 — аналогічна логіка.

Для пост-обробки рекомендується default або трохи нижче (90–100% від default),
щоб уникнути oversaturation артефактів у SR-алгоритмах.

## 3. Domain Model  {#C_CAM_03}

### 3.1. Key Entities  {#C_CAM_03_01}

| Entity | Spec reference | Опис |
|--------|---------------|------|
| CameraConfig | [SP_CAM_01_01](./camera_configurator.sp.md#SP_CAM_01_01) | Конфігурація налаштування параметрів камери |
| CameraCapabilities | [SP_CAM_01_02](./camera_configurator.sp.md#SP_CAM_01_02) | Перелік підтримуваних параметрів конкретної камери |
| CameraControlInfo | [SP_CAM_01_03](./camera_configurator.sp.md#SP_CAM_01_03) | Інформація про один параметр камери |

## 4. Mechanisms  {#C_CAM_04}

### 4.1. Core Algorithm — Exposure/Gain/Contrast  {#C_CAM_04_01}

**Адаптивні параметри (змінюються під умови):**

```
Capture initial frames (5-10)
        │
        ▼
Analyze histogram + mean brightness
        │
  ┌─────┴──────────────┐──────────────────────┐
  │ Dark scene         │ Normal scene          │ Bright / overexposed
  │ (mean < 40)        │ (40 ≤ mean ≤ 200)    │ (mean > 200)
  ▼                    ▼                       ▼
Increase exposure    Neutral exposure        Decrease exposure
Moderate gain        Minimal gain (→ 0)      Minimal gain
Lower contrast       Neutral contrast        Lower contrast
  │                    │                       │
  └────────────────────┴───────────────────────┘
                       │
                       ▼
              Apply via V4L2/OpenCV API
```

- **Exposure** — підбирається для цільової середньої яскравості (target: ~120 для 8-bit).
  Якщо камера підтримує auto-exposure — може використовуватись як відправна точка
  з подальшою fine-tune корекцією.
- **Gain** — мінімальний за можливості. Підвищується лише коли exposure на максимумі,
  а сцена залишається темною.
- **Contrast** — знижений для збереження динамічного діапазону.
  Підвищення контрасту виконується програмно на етапі FFT або Pre-Correction.

### 4.2. Adaptive Gamma Correction  {#C_CAM_04_02}

Gamma впливає на тональну криву зображення. Для пост-обробки оптимально мати
лінійну передачу (γ=1.0), але при занадто темній або світлій сцені адаптивна
gamma може покращити якість вхідного сигналу.

**Алгоритм:**

```
Analyze mean brightness of sample frames (L_mean, 0..255 scale)
        │
  ┌─────┴──────────────────┐──────────────────────┐
  │ Very dark scene        │ Normal scene          │ Very bright / washed out
  │ (L_mean < 50)          │ (50 ≤ L_mean ≤ 180)  │ (L_mean > 180)
  ▼                        ▼                       ▼
gamma = 80..90             gamma = 100             gamma = 110..130
(γ=0.8..0.9 — підсилює    (γ=1.0 — лінійна,      (γ=1.1..1.3 — стискає
 тіні, розкриває деталі)    оптимально для SR)      highlights, зменшує
                                                    пересвіти)
```

**Формула адаптивної gamma:**
```
target_mean = 120  (цільова яскравість)
gamma_value = round(100 * (log(target_mean / 255) / log(L_mean / 255)))
gamma_value = clamp(gamma_value, 72, 200)
```

Ця формула обчислює gamma, яка транспортує поточну середню яскравість до
цільової. Базується на підході "Automatic Gamma Correction Based on Average
of Brightness" (Babakhani & Zaeri, 2015).

### 4.3. Adaptive Saturation Correction  {#C_CAM_04_03}

Saturation (chroma gain) визначає інтенсивність кольорів. Надмірна насиченість
створює кольорові артефакти при SR; недостатня — втрачає кольорову інформацію.

**Алгоритм аналізу колориметрії:**

```
Convert sample frames to Lab color space
Compute colorfulness metric:
    C = sqrt(σ²_a + σ²_b) + 0.3 * sqrt(μ²_a + μ²_b)
    де σ_a, σ_b — стандартні відхилення каналів a, b
       μ_a, μ_b — середні значення каналів a, b
        │
  ┌─────┴──────────────────┐──────────────────────┐
  │ Low colorfulness       │ Normal colorfulness   │ High colorfulness
  │ (C < 15)               │ (15 ≤ C ≤ 60)        │ (C > 60)
  ▼                        ▼                       ▼
Keep default saturation    Keep default saturation  Reduce saturation to
(або +5..10% від default — (без змін)              85..95% від default
 розкрити кольори у                                 (уникнути oversaturation
 тьмяних сценах)                                    артефактів у SR)
```

**Формула:**
```
sat_default = camera default saturation
IF C > 60:   sat = round(sat_default * 0.90)
ELIF C < 15: sat = round(sat_default * 1.05)
ELSE:        sat = sat_default
sat = clamp(sat, camera.min, camera.max)
```

Метрика Colorfulness базується на Hasler & Süsstrunk (2003) "Measuring
Colourfulness in Natural Images".

### 4.4. White Balance Management  {#C_CAM_04_04}

Баланс білого визначає, який колір камера інтерпретує як нейтральний білий.
Неправильний WB спотворює всі кольори зображення.

**Стратегія:**

```
Query camera: supports auto_white_balance?
        │
  ┌─────┴──────────────────┐
  │ Yes (AWB available)    │ No (manual only)
  ▼                        ▼
Enable AWB                 Estimate color temperature:
(V4L2_CID_AUTO_WHITE_      1. Convert sample to Lab
 BALANCE = true)           2. Compute avg(a), avg(b)
                           3. If a>0, b>0 → warm (↑ temp)
Leave WB temperature          If a<0, b<0 → cool (↓ temp)
at camera default          4. Map to temperature:
                              warm → 5500..6500K
                              neutral → 4600K (default)
                              cool → 2800..4000K
```

**Пріоритет:** Auto WB є найкращим варіантом, бо камера має доступ до RAW
даних сенсора. Ручна корекція — лише як fallback.

**Діапазон:** V4L2 рекомендує min=2800K (incandescent), max=6500K (daylight).
Типовий default для UVC-камер: 4600K (neutral daylight).

### 4.5. Adaptive Backlight Compensation  {#C_CAM_04_05}

Backlight compensation допомагає при контрсвітлі — коли фон значно яскравіший
за основний об'єкт.

**Алгоритм детекції контрсвітла:**

```
Analyze histogram of sample frames:
    Split frame into 3x3 grid
    Compute mean brightness for each cell
    center_brightness = mean(center cells [1,1])
    border_brightness = mean(border cells)
    ratio = border_brightness / max(center_brightness, 1)
        │
  ┌─────┴──────────────────┐──────────────────────┐
  │ Strong backlight       │ Mild / no backlight   │ Center brighter
  │ (ratio > 1.8)          │ (1.0 ≤ ratio ≤ 1.8)  │ (ratio < 1.0)
  ▼                        ▼                       ▼
backlight_comp = max       backlight_comp =        backlight_comp = 0
(увімкнути максимальну     default камери          (вимкнути — не потрібно)
 компенсацію)
```

**Альтернативний індикатор:** бімодальна гістограма (два піки — один у тінях,
другий у світлах) також вказує на контрсвітло.

### 4.6. Operating Modes  {#C_CAM_04_06}

**Режими роботи:**
- **Batch:** одноразовий аналіз перших кадрів, фіксація параметрів.
- **Video stream:** періодична ре-оцінка (кожні N секунд або при детекції
  зміни освітлення >15% по гістограмі). Зміна параметрів — плавна (step-by-step),
  щоб уникнути різких стрибків яскравості.

### 4.7. Scene Analysis — Pipeline Artifact  {#C_CAM_04_07}

Camera Configurator аналізує sample frames для адаптивного режиму. Ці метрики
корисні не лише для налаштування hardware-параметрів, а й для наступних етапів
піпелайну (Pre-Correction, Accumulator, тощо). Тому аналіз виконується **завжди**
коли є sample frames — незалежно від `adaptive` mode.

**Збирається:**

| Метрика | Джерело | Споживач на етапі [1] | Споживач на наступних етапах |
|---------|---------|----------------------|----------------------------|
| `mean_brightness` (0..255) | Середнє яскравості по всіх sample frames | Adaptive: exposure/gain/contrast/gamma [4.1, 4.2] | Pre-Correction: gamma_correction, exposure_compensation [C_PCR] |
| `colorfulness` (0..100+) | Hasler-Süsstrunk metric в Lab просторі [4.3] | Adaptive: saturation correction | Pre-Correction: колориметрична інформація для WB |
| `backlight_ratio` (0..∞) | Center/border brightness ratio [4.5] | Adaptive: backlight_compensation | Pre-Correction: адаптація auto_levels, tone mapping |
| `histogram_percentiles` (p1, p5, p50, p95, p99) | Перцентилі гістограми яскравості | — | Pre-Correction: auto_levels clipping, exposure compensation |
| `dynamic_range` (0..1) | (p99 - p1) / 255, де p = percentiles | — | Pre-Correction/FFT: оцінка корисного діапазону, homomorphic filtering |
| `estimated_noise_level` (0..1) | Середня дисперсія в однорідних регіонах | — | SND [C_SND]: попередня оцінка шуму до деnoising |
| `color_cast` (a_mean, b_mean) | Середні a,b каналів Lab простору | Adaptive: WB estimation [4.4] | Pre-Correction: більш точна white_balance корекція |

**Результат аналізу** повертається як `SceneAnalysis` — read-only структура,
що передається далі в піпелайн. Кожен наступний етап може використовувати або
ігнорувати ці дані за потребою.

**Відмінність від software-корекції:** Camera Configurator лише **збирає**
інформацію про сцену. Корекція зображення виконується на наступних етапах.
Етап [1] лише налаштовує hardware-параметри камери та передає зібрані метрики далі.

**Обчислювальний підхід ([C_PO](./pipeline_optimization.concept.md)):**
SceneAnalysis виконується на 5–10 sample frames (не на кожному кадрі), тому це
**не hot path** піпелайну. Проте, згідно з принципами C_PO:
- Використовувати оптимізовані бібліотеки: `cv2.cvtColor` (RGB→Lab), `cv2.Laplacian`
  (noise estimation), `np.percentile` (histogram) — а не ручні реалізації.
- Де можливо — використовувати `cv2.UMat` (OpenCL, рівень 1 за C_PO) для
  автоматичного прискорення cv2-операцій.
- У video stream mode (ре-адаптація кожні N секунд) — аналіз може оброблятися
  асинхронно, щоб не блокувати основний потік захоплення.

### 4.8. Adaptive Pipeline — Summary  {#C_CAM_04_08}

Повний цикл Camera Configurator:

```
1. Capture 5-10 sample frames
2. Analyze scene (ALWAYS — regardless of adaptive mode):
   a) Mean brightness → L_mean
   b) Colorfulness metric → C
   c) Center/border brightness ratio → R
   d) Histogram percentiles → p1, p5, p50, p95, p99
   e) Dynamic range → DR
   f) Estimated noise level → σ_noise
   g) Color cast → (a_mean, b_mean)
   → Package into SceneAnalysis
3. IF adaptive mode:
   Compute adjusted parameters:
   - exposure/gain/brightness  ← L_mean vs target  [4.1]
   - contrast                  ← L_mean zones      [4.1]
   - gamma                    ← adaptive formula   [4.2]
   - saturation               ← colorfulness C     [4.3]
   - white_balance             ← AWB або estimate  [4.4]
   - backlight_compensation   ← ratio R            [4.5]
   Apply all via V4L2/OpenCV API (clamp to camera ranges)
4. RETURN SceneAnalysis + applied parameters
5. In video stream mode: re-evaluate every N seconds or on >15% brightness change
```

**Порядок застосування (adaptive mode):** sharpness (фіксований) → gamma →
white_balance → exposure/gain/brightness → contrast → saturation →
backlight_compensation. Gamma і WB застосовуються першими, бо вони впливають
на результат аналізу інших параметрів.

## 5. Integration Points  {#C_CAM_05}

### 5.1. Dependencies  {#C_CAM_05_01}

| Залежність | Тип | Опис |
|-----------|-----|------|
| OpenCV (cv2) | library | Доступ до камери, встановлення параметрів, cvtColor (RGB→Lab), Laplacian (noise). UMat для GPU-прискорення [C_PO] |
| V4L2 (v4l2-ctl) | system | Опитування реальних діапазонів контролів камери |
| NumPy | library | Аналіз гістограми, percentile, статистичні операції (std, mean). Оптимізовані vectorized операції |
| [C_PO](./pipeline_optimization.concept.md) | concept | Принципи оптимізації: cv2.UMat (OpenCL Level 1), оптимізовані бібліотеки замість ручних реалізацій |

### 5.2. API Surface  {#C_CAM_05_02}

| Contract | Spec reference | Опис |
|----------|---------------|------|
| QueryCameraCapabilities | [SP_CAM_02_01](./camera_configurator.sp.md#SP_CAM_02_01) | Опитування камери — отримання підтримуваних параметрів |
| ConfigureCamera | [SP_CAM_02_02](./camera_configurator.sp.md#SP_CAM_02_02) | Застосування оптимальних налаштувань камери |
| AnalyzeScene | [SP_CAM_02_03](./camera_configurator.sp.md#SP_CAM_02_03) | Аналіз sample frames — збір метрик сцени для downstream stages |

### 5.3. Relationship to Other Stages  {#C_CAM_05_03}

- **Preceding:** немає (перший етап піпелайну)
- **Following:** етап [2] Pre-Correction ([C_PCR](./pre_correction.concept.md)) — програмна
  нормалізація після захоплення кадру
- Camera Configurator працює на рівні hardware (V4L2 API), Pre-Correction —
  на рівні software (обробка пікселів). Вони доповнюють один одного.

**Data flow to downstream stages:**
```
Camera Configurator [1]                    Pre-Correction [2]
┌──────────────────────┐                   ┌──────────────────────┐
│ sample frames        │                   │ SceneAnalysis        │
│   ↓                  │                   │   ↓                  │
│ SceneAnalysis        │ ──────────────→   │ Informed decisions:  │
│   • brightness       │                   │   • gamma target     │
│   • colorfulness     │                   │   • WB gains         │
│   • backlight ratio  │                   │   • auto_levels clip │
│   • histogram        │                   │   • exposure comp    │
│   • dynamic range    │                   └──────────────────────┘
│   • noise estimate   │
│   • color cast       │                   SND [C_SND]
│                      │                   ┌──────────────────────┐
│ + hardware params    │ ──────────────→   │ noise_estimate hint  │
│   applied to camera  │                   └──────────────────────┘
└──────────────────────┘
```

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.2 — Added: SceneAnalysis as pipeline artifact (4.7) — always-collected metrics forwarded to downstream stages (Pre-Correction, SND); Added histogram_percentiles, dynamic_range, estimated_noise_level, color_cast to analysis; Added AnalyzeScene contract; Updated data flow diagram |
| 2026-05-22 | v1.1 — Added: Parameter Reference table (Section 2) with V4L2 semantics, UVC ranges, defaults; Adaptive algorithms for gamma (4.2), saturation (4.3), white balance (4.4), backlight compensation (4.5); Adaptive pipeline summary (4.8); Updated Design Constraints for gamma/saturation/hue |
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
