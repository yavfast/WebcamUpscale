# Adaptive Camera Configuration  {#C_CAM}

> **Code:** C_CAM
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-23 (v1.5 — direct histogram analysis: clipping detection, range centering, priority-based brightness, two independent auto-tune modes)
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

### 4.1. Brightness + Contrast Optimization (Luminance Histogram)  {#C_CAM_04_01}

Brightness і Contrast — пов'язана пара, що разом оптимізують гістограму яскравості.
Brightness зсуває гістограму (black level offset), Contrast масштабує її (luma gain).
Мета: діапазон гістограми відцентрований з мінімальними порожніми краями і без кліпінгу.

**Аналіз гістограми — прямі метрики (не percentiles):**
- `hist_start` — перший bin з ≥0.1% пікселів (де гістограма реально починається)
- `hist_end` — останній такий bin (де гістограма закінчується)
- `clip_low` — частка пікселів у bins 0-2 (затемнення/crushed blacks)
- `clip_high` — частка пікселів у bins 253-255 (засвітка/blown highlights)
- `median` — медіана яскравості

Percentiles (p5/p95) НЕ використовуються — вони приховують кліпінг, який
є прямою ознакою засвітки або затемнення.

**Brightness — пріоритетне керування:**

```
Capture frame → compute luminance histogram
        │
        ▼
Priority 1 — Fix clipping (найвищий пріоритет):
  IF clip_high > 1% → brightness DOWN (засвітка, відступити)
  IF clip_low > 1%  → brightness UP (затемнення, відступити)
        │
        ▼
Priority 2 — Center histogram range:
  range_midpoint = (hist_start + hist_end) / 2
  error = (128 - range_midpoint) / 128
  IF |error| < 0.03 → deadband, не рухати
  Це одночасно мінімізує порожні зони з обох боків
```

**Contrast — баланс між розтягуванням і кліпінгом:**

```
IF clip_low > 1% OR clip_high > 1%:
  → ЗМЕНШИТИ contrast (кліпінг = завищений контраст)
ELSE:
  empty_low = max(0, hist_start - 10)
  empty_high = max(0, 245 - hist_end)
  IF (empty_low + empty_high) / 255 > 0.04:
    → ЗБІЛЬШИТИ contrast (порожні краї без кліпінгу)
  ELSE:
    → deadband, не рухати
```

**Gain** — допоміжний, лише коли hist_end < 80 (дуже темна сцена).
В нормальних умовах → мінімум.

**Sharpness** — завжди мінімум (фіксований) [C_CAM_01_02].

**Конвергенція:** пропорційний контролер, max step = 4-5% діапазону за тік,
max deviation від default = 30-35%. Оновлення кожні 300ms.

**Метрики стану luminance histogram:**

| Метрика | Джерело | Призначення |
|---------|---------|-------------|
| hist_start | Перший bin ≥ 0.1% | Порожня зона зліва |
| hist_end | Останній bin ≥ 0.1% | Порожня зона справа |
| clip_low | % пікселів у bins 0-2 | Детекція затемнення |
| clip_high | % пікселів у bins 253-255 | Детекція засвітки |
| median | Медіана яскравості | Інформаційна |
| dynamic_range | (hist_end - hist_start) / 255 | Корисний діапазон |

### 4.2. Saturation + Gamma Optimization (Saturation Histogram)  {#C_CAM_04_02}

Saturation і Gamma — пов'язана пара, що разом оптимізують гістограму
насиченності (HSV S channel). Saturation (chroma gain) масштабує насиченість
лінійно. Gamma (тональна крива) нелінійно перерозподіляє значення,
впливаючи на форму розподілу насиченності.

**Цільові характеристики saturation histogram:**
- Заповнення ширини діапазону: spread (P95-P5) > 160
- Відсутність великих піків: peak_ratio < 5.0
- Рівномірний розподіл: flatness > 0.3

**Обґрунтування зв'язку gamma ↔ saturation histogram:**
V4L2 gamma змінює тональну криву (output = input^γ), що впливає на
співвідношення RGB каналів. Оскільки S = (max-min)/max в HSV, зміна
тональної кривої змінює відстань між каналами і, відповідно, розподіл
насиченності. Gamma < 1.0 розтягує тіні (де різниця між каналами мала),
збільшуючи apparent saturation в тінях. Gamma > 1.0 стискає тіні,
зменшуючи apparent saturation.

**Алгоритм — Flatness + Entropy + Spread PID:**

```
Capture frame → compute saturation histogram (HSV S channel, 256 bins)
        │
        ▼
Compute saturation metrics:
  sat_hist = calcHist(HSV[:,:,1])
  p5_s, p50_s, p95_s = percentiles(S_channel, [5, 50, 95])
  spread_s = p95_s - p5_s
  flatness = geometric_mean(sat_hist) / arithmetic_mean(sat_hist)
  entropy = -sum(p(i) * log2(p(i)))   for p(i) > 0
  peak_ratio = max(sat_hist) / mean(sat_hist)
        │
        ▼
Saturation control (linear gain):
  spread_error = 200 - spread_s           ← цільовий spread
  sat_step = Kp_s * spread_error          (Kp_s ≈ 0.15)
  Позитивний → збільшити saturation, негативний → зменшити
        │
        ▼
Gamma control (curve reshaping):
  IF flatness < 0.4 AND peak_ratio > 4.0:
    ← гістограма має великий пік, потрібно перерозподілити
    IF p50_s < 80:
      gamma_step = -5    ← gamma↓ (< 1.0) — підсилити низьку saturation
    ELIF p50_s > 180:
      gamma_step = +5    ← gamma↑ (> 1.0) — стиснути високу saturation
    ELSE:
      gamma_step = 0     ← медіана нормальна, gamma не потрібна
  ELSE:
    gamma_step = 0       ← розподіл вже прийнятний
        │
        ▼
  Clamp steps to max 15% of parameter range
  Apply: saturation += sat_step, gamma += gamma_step
```

**Saturation (chroma gain):** масштабує ширину розподілу.
Основний інструмент для досягнення spread > 200.

**Gamma (тональна крива):** перерозподіляє форму гістограми.
Допоміжний інструмент — застосовується лише коли flatness дуже низька
(великий пік). Gamma не повинна різко відхилятися від 100 (γ=1.0),
бо це впливає і на luminance.

**Порядок застосування:** saturation → gamma (спочатку масштабувати
ширину, потім коригувати форму).

**Конвергенція:** пропорційний контролер з deadband:
- spread deadband: |error| < 10 → не рухати saturation
- flatness deadband: flatness > 0.4 → не рухати gamma
- EMA-фільтрація (α=0.2), оновлення кожні 300ms

**Метрики якості saturation histogram:**

| Метрика | Формула | Оптимум |
|---------|---------|---------|
| Spread | P95 - P5 | > 160 |
| Flatness | geomean(H) / mean(H) | > 0.3 |
| Entropy | -Σ p(i)·log₂(p(i)) | > 6.5 |
| Peak ratio | max(H) / mean(H) | < 5.0 |

**Зв'язок з Colorfulness (Hasler-Süsstrunk):**
Метрика colorfulness зберігається в SceneAnalysis для інформаційних цілей
та downstream stages, але **не використовується** для керування camera saturation.
Замість неї — прямий аналіз saturation histogram.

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
| `mean_brightness` (0..255) | Середнє яскравості по всіх sample frames | Інформаційна | Pre-Correction: exposure_compensation [C_PCR] |
| `median_brightness` (0..255) | Медіана яскравості | Інформаційна | Pre-Correction: gamma target |
| `luma_stddev` (0..128) | Стандартне відхилення яскравості | Інформаційна | Pre-Correction: оцінка контрастності |
| `hist_start` (0..255) | Перший bin гістограми з ≥0.1% пікселів | Adaptive: brightness/contrast [4.1] — порожня зона зліва | — |
| `hist_end` (0..255) | Останній bin з ≥0.1% пікселів | Adaptive: brightness/contrast [4.1] — порожня зона справа | — |
| `clip_low` (0..1) | Частка пікселів у bins 0-2 | Adaptive: brightness↑/contrast↓ [4.1] — детекція затемнення | — |
| `clip_high` (0..1) | Частка пікселів у bins 253-255 | Adaptive: brightness↓/contrast↓ [4.1] — детекція засвітки | — |
| `dynamic_range` (0..1) | (hist_end - hist_start) / 255 | Adaptive: contrast [4.1] | Pre-Correction/FFT: оцінка корисного діапазону |
| `sat_percentiles` (p5, p50, p95) | Перцентилі гістограми насиченності (HSV S) | Adaptive: saturation/gamma [4.2] | — |
| `sat_flatness` (0..1) | geomean(H_sat) / mean(H_sat), Wiener entropy | Adaptive: gamma [4.2] | — |
| `sat_entropy` (0..8) | Shannon entropy гістограми насиченності | Adaptive: saturation/gamma [4.2] — якість розподілу | — |
| `sat_peak_ratio` (≥1) | max(H_sat) / mean(H_sat) | Adaptive: gamma [4.2] — детекція піків | — |
| `colorfulness` (0..100+) | Hasler-Süsstrunk metric в Lab просторі | Інформаційна (не для керування) | Pre-Correction: колориметрична інформація для WB |
| `backlight_ratio` (0..∞) | Center/border brightness ratio [4.5] | Adaptive: backlight_compensation | Pre-Correction: адаптація auto_levels, tone mapping |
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

Повний цикл Camera Configurator (виконується в capture loop thread CameraService):

```
Capture loop thread (кожен кадр):
  1. Process command queue (manual parameter changes from UI)
  2. cap.read() → frame
  3. Compute histograms (brightness + saturation) for UI visualization
  4. IF (auto_brightness OR auto_saturation) AND interval elapsed (≥300ms):
     a) Analyze scene → SceneAnalysis
        - luminance: hist_start, hist_end, clip_low, clip_high, median, stddev
        - saturation: p5_s, p50_s, p95_s, flatness, entropy, peak_ratio
        - + backlight_ratio, noise, color_cast, colorfulness

     b) IF auto_brightness:
        Brightness (priority-based) [4.1]:
          P1: clip_high>1% → DOWN / clip_low>1% → UP
          P2: center (hist_start+hist_end)/2 → 128
        Contrast (clipping-aware) [4.1]:
          clipping → DECREASE / empty margins → INCREASE
        Gain: only if hist_end < 80 (last resort)
        Backlight: center/border ratio [4.5]

     c) IF auto_saturation:
        Saturation (one-sided) [4.2]:
          spread < 160 → INCREASE / spread ≥ 160 → no change
        Gamma: only if flatness < 0.3 AND peak_ratio > 5.0

     d) Sharpness: always minimum [C_CAM_01_02]
     e) Apply via cap.set() (in same thread — thread-safe)
     f) Update cached state for API
```

**Два незалежні режими auto-tune:** brightness і saturation вмикаються/вимикаються
окремо через UI. При ручній зміні слайдера — відповідний auto-tune вимикається
автоматично (manual override).

**Thread-safety:** всі `cap.set()` і `cap.read()` відбуваються в одному потоці
(capture loop CameraService). Manual changes з UI йдуть через command queue.
Жодних блокуючих операцій в API handlers.

**Визначення підтримки контролів:** через V4L2 дані (`v4l2-ctl`), а не через
`cap.get() == -1`, оскільки -1 може бути валідним значенням для камер
з від'ємними діапазонами (наприклад brightness [-127..127]).

**Convergence:** пропорційний контролер, max step = 4-5% діапазону за тік,
max deviation від default = 30-35%. Оновлення кожні 300ms.

### 4.9. Real-Time Histogram Visualization  {#C_CAM_04_09}

UI відображає гістограми яскравості та насиченості в реальному часі для
візуального контролю якості зображення з камери.

**Layout:**

```
┌─────────── Original ───────────┐  ┌────────── Corrected ──────────┐
│ [Brightness hist] [Saturation] │  │ [Brightness hist] [Saturation]│
└────────────────────────────────┘  └────────────────────────────────┘
```

**Гістограма яскравості** (brightness, 256 bins):
- Горизонтальна вісь: значення пікселів 0 (чорний) → 255 (білий)
- Вертикальна вісь: кількість пікселів з цим значенням
- Gradient fill: яскравий зверху → темний знизу
- Горизонтальна сітка для оцінки амплітуди

**Percentile маркери** (пунктирні вертикальні лінії):
- **p5 (синя)** — 5-й перцентиль. Показує нижню межу тіней.
  Target: p5 ≈ 15. Якщо p5 < 15 → тіні обрізані (shadow clipping).
- **p50 (зелена)** — медіана. Показує "центр мас" зображення.
  Target: p50 ≈ 128. Якщо зміщена вліво → зображення темне, вправо → світле.
- **p95 (червона)** — 95-й перцентиль. Показує верхню межу світлих ділянок.
  Target: p95 ≈ 240. Якщо p95 > 240 → highlights кліпнуті (overexposure).

**Гістограма насиченості** (saturation, HSV S channel, 256 bins):
- Горизонтальна вісь: насиченість 0 (сірий) → 255 (максимально насичений)
- Показує розподіл кольорової інтенсивності
- Перші ж percentile маркери — для швидкої оцінки colorfulness

**Оновлення:** кожні ~600ms з `/api/camera/histograms` (server обчислює в
capture loop через `cv2.calcHist`, non-blocking). Corrected histograms
обчислюються client-side з pipeline result image.

**HiDPI:** canvas масштабується через `devicePixelRatio` для чіткості на Retina.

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
| 2026-05-23 | v1.5 — 4.1: replaced percentiles with direct histogram analysis (hist_start/hist_end/clip_low/clip_high); priority-based brightness (clipping → range centering); contrast reduces on clipping; 4.2: one-sided saturation spread (only increase, target 160); gamma activation: flatness<0.3 + peak>5.0; 4.7: SceneAnalysis fields updated (removed histogram_percentiles, added hist_start/hist_end/clip_low/clip_high/median_brightness); 4.8: two independent auto-tune modes (brightness/saturation); v4l2-based control detection |
| 2026-05-23 | v1.4 — **Breaking rewrite of 4.1-4.3:** 4.1 now Brightness+Contrast coupled pair (percentile auto-levels + PID, targets: p50≈128, spread≈220); 4.2 now Saturation+Gamma coupled pair (flatness/entropy/spread PID, targets: spread>200, flatness>0.5); removed old 4.3 (colorfulness-based), merged into 4.2; 4.7 SceneAnalysis: added sat_percentiles, sat_flatness, sat_entropy, sat_peak_ratio, luma_stddev; 4.8 updated to two independent PID loops with coupled pairs and explicit apply order |
| 2026-05-22 | v1.3 — Updated: 4.1 rewritten to histogram-adaptive proportional controller (p5/p50/p95 targets instead of fixed brightness=120); 4.3 rewritten to colorfulness-target (C≈40) instead of default-relative; 4.8 updated to command-queue architecture in CameraService capture loop; Added: 4.9 Real-Time Histogram Visualization — UI layout, percentile markers (p5 blue, p50 green, p95 red), gradient fill, HiDPI, saturation histogram |
| 2026-05-22 | v1.2 — Added: SceneAnalysis as pipeline artifact (4.7) — always-collected metrics forwarded to downstream stages (Pre-Correction, SND); Added histogram_percentiles, dynamic_range, estimated_noise_level, color_cast to analysis; Added AnalyzeScene contract; Updated data flow diagram |
| 2026-05-22 | v1.1 — Added: Parameter Reference table (Section 2) with V4L2 semantics, UVC ranges, defaults; Adaptive algorithms for gamma (4.2), saturation (4.3), white balance (4.4), backlight compensation (4.5); Adaptive pipeline summary (4.8); Updated Design Constraints for gamma/saturation/hue |
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
