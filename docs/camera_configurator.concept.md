# Adaptive Camera Configuration  {#C_CAM}

> **Code:** C_CAM
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-06-07 (v1.7 — §4.3 mathematically-grounded auto-exposure: photometric law + entropy max)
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
| **exposure_time_absolute** | V4L2_CID_EXPOSURE_ABSOLUTE | Integration time (одиниці 100µs) | 8..16384 | 512 | Manual + math-grounded auto-exposure [C_CAM_04_03]: photometric law + entropy max, clamp ≤ 10000/fps_target | Так (AE) |

**Важливо:** діапазони в таблиці — типові для UVC-камер (Logitech C920/C922, Microsoft LifeCam тощо).
Фактичний діапазон завжди визначається через `v4l2-ctl --list-ctrls` або OpenCV `cap.get()`.
Якщо запитане значення виходить за межі [min, max] камери — clamp до найближчого допустимого.

> **✅ DONE (Phase 10, 2026-06-03) [C_CAM] — повна експозиція V4L2-контролів + ручний режим експозиції.**
> Реалізовано: `_query_v4l2_controls_full` динамічно перелічує ВСІ контролі (`--list-ctrls-menus`),
> типізовані (int/menu/bool) через `CameraControlInfo.control_type/menu_items/active`; set-by-name через
> `v4l2-ctl --set-ctrl`; типізований UI (слайдер/дропдаун/чекбокс). Живо підтверджено: вимкнення
> авто-експозиції підняло FPS 8.3→17.7. Деталі — [PL_CAM Phase 10](./camera_configurator.plan.md).
> *(Історичний контекст вимоги нижче.)* Поточна реалізація раніше експонувала
> лише **жорстко зашитий підмножину 7 контролів** (brightness, contrast, saturation, gain,
> sharpness, gamma, backlight_compensation). Контролі, що були відсутні:
> `auto_exposure`, `exposure_time_absolute`, `white_balance_temperature` (+ auto-WB), `power_line_frequency`.
> Зроблено:
> 1. **Динамічно перелічувати ВСІ контролі**, які камера реально повідомляє (`v4l2-ctl --list-ctrls`),
>    а не фіксований мапінг — з типами (int-слайдер / menu-дропдаун / bool-тоглер) і прапорцями
>    (inactive/disabled), щоб у налаштуваннях камери були **всі доступні опції**.
> 2. **Додати керування авто-експозицією** (`exposure_auto` menu + `exposure_time_absolute`) — зокрема
>    **можливість вимкнути авто-експозицію** (Manual) і обмежити витримку, бо Aperture-Priority подовжує
>    інтеграцію в тьмяному світлі й **роняє FPS з 30 до ~12** (фізичне обмеження, не софт — підтверджено
>    `v4l2-ctl`: `auto_exposure=3`, `exposure_time_absolute≈2407×100µs`). Компроміс FPS↔яскравість — за
>    користувачем.
> 3. Враховувати **залежність auto/manual** (наприклад, `exposure_time_absolute` inactive поки
>    `exposure_auto ≠ Manual`) у UI та при застосуванні. Деталі плану — [PL_CAM Phase 10](./camera_configurator.plan.md).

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

### 4.2. Saturation Optimization (Median-Based Proportional Control)  {#C_CAM_04_02}

Saturation (chroma gain) — єдиний контроль для оптимізації насиченності.
Gamma **не використовується** для корекції сатурації, оскільки V4L2 gamma
застосовується однаково до всіх RGB каналів (output = input^(1/γ)) і
нероздільно впливає на яскравість та сатурацію одночасно.

**Емпіричне обґрунтування (V4L2 saturation → HSV S histogram):**
V4L2 saturation є лінійним chroma gain (множник Cb/Cr в YCbCr). Збільшення
saturation зсуває медіану HSV S вправо (більше насичених пікселів) і створює
кліпінг на bin 255 при високих значеннях. Зменшення — зсуває вліво.
Зв'язок sat→p50 приблизно лінійний в робочому діапазоні.

**Алгоритм — P50 Proportional Control:**

```
Capture frame → compute saturation histogram (HSV S channel, 256 bins)
        │
        ▼
Outlier rejection:
  Apply 5-bin median filter to histogram before computing
  flatness/peak_ratio (filters sensor defect spikes).
  Percentiles computed from raw pixel data (inherently robust).
        │
        ▼
Saturation control:
  error = 100 - p50_s                ← цільова медіана ≈ 100
  IF |error| < 8: error = 0         ← deadband
  step = round(0.10 * error)
  step = clamp(step, ±8% of control range)
  new_sat = current_sat + step
  new_sat = clamp(new_sat, default ± 35% range, [min, max])
        │
        ▼
Gamma: NOT adjusted (залишається під керуванням Auto Brightness)
```

**Чому p50, а не spread:**
Spread (P95-P5) є нестійким сигналом — при кліпінгу на 255 spread виглядає
"широким" хоча розподіл нездоровий. P50 (медіана) монотонно пов'язана з
V4L2 saturation і робастна до кліпінгу та викидів сенсора.

**Чому gamma не використовується:**
Емпірично підтверджено: V4L2 gamma одночасно змінює яскравість і сатурацію.
Наприклад, gamma=150 прибирає кліпінг (clip 19%→0.9%), але затемнює
зображення (p50_luma знижується). Для незалежного керування сатурацією
потрібен тільки chroma gain (saturation), а gamma залишається інструментом
Auto Brightness.

**Конвергенція:**
- Пропорційний контролер: крок пропорційний помилці, зменшується при наближенні
- Deadband ±8: запобігає мікроосциляціям навколо цілі
- Типова конвергенція: 6-11 тіків (1.8-3.3с при інтервалі 300ms)
- Монотонне наближення без осциляцій (підтверджено емпірично)

**Метрики якості saturation histogram (моніторинг):**

| Метрика | Формула | Оптимум |
|---------|---------|---------|
| P50 (медіана) | percentile(S, 50) | ≈ 100 |
| Flatness | geomean(H) / mean(H) | > 0.3 |
| Entropy | -Σ p(i)·log₂(p(i)) | > 6.5 |
| Peak ratio | max(H_smoothed) / mean(H_smoothed) | < 5.0 |

**Зв'язок з Colorfulness (Hasler-Süsstrunk):**
Метрика colorfulness зберігається в SceneAnalysis для інформаційних цілей
та downstream stages, але **не використовується** для керування camera saturation.
Замість неї — прямий аналіз saturation histogram.

### 4.3. Mathematically-Grounded Auto-Exposure  {#C_CAM_04_03}

Експозиція (integration time, `exposure_time_absolute`) — найпотужніший важіль
яскравості сигналу: на відміну від `brightness`/`contrast` (це post-sensor
digital gain, що не додає нової інформації), збільшення часу інтеграції збирає
**більше фотонів** і підвищує SNR. Метод обирає експозицію на двох математично
обґрунтованих рівнях — фотометричному (груба наводка) та інформаційному (точна
наводка), — під фізичним обмеженням FPS.

**Керовані змінні (рішення [C_CAM_DEC_01]):**
- `exposure_time_absolute` — **єдина** керована змінна.
- `gain` — зафіксований на мінімумі (найчистіший сигнал, мінімум read noise).
  Темні сцени на стелі FPS **не** компенсуються посиленням — залишковa корекція
  виконується софтверно на Pre-Correction [C_PCR].
- Передумова: `auto_exposure = Manual(1)` (інакше `exposure_time_absolute`
  inactive). Метод спершу переводить камеру в Manual, потім керує витримкою.

**Рівень 1 — фотометричний закон (closed-form груба наводка).**
При фіксованому gain записана яскравість лінійна за часом інтеграції
(photometric reciprocity):

```
L  ∝  t · g        (g = const → L ∝ t)
```

Звідси one-step предиктор, що виводить виміряну яскравість на setpoint:

```
t_new = t_cur · (L_target / L_current)
```

де `L_current` — медіана яскравості кадру (`median_brightness`, робастна до
викидів), `L_target` — цільова яскравість (`target_brightness`). Крок обмежено
одним «стопом» за тік: `ratio = clamp(L_target / L_current, 0.5, 2.0)` —
запобігає overshoot та осциляціям. Захист від кліпінгу: при `clip_high > 1%`
(засвітка) виміряна медіана **занижує** істинну яскравість, тож ratio
примусово зменшується пропорційно `clip_high`.

**Рівень 2 — максимізація інформації (entropy, точна наводка).**
Коли яскравість уже в околі цілі (deadband), оптимальною є експозиція, що
максимізує **кількість інформації** в кадрі. Використовується Shannon-ентропія
гістограми яскравості (Shim et al. 2014, "Auto-adjusting Camera Exposure"):

```
H(t) = − Σ_i  p_i(t) · log₂ p_i(t)
t*   = argmax_t  H(t)        (subject to FPS ceiling та luma-band)
```

Замість захоплення кожної кандидатної витримки окремо, ефект масштабування
експозиції на гістограму **передбачається аналітично** з поточного кадру:
для родини множників `k ∈ {0.71, 0.84, 1.0, 1.19, 1.41}` (≈ ±½ стопа)
гістограма ремапиться (bin `i → clip(round(i·k))`), і обчислюється `H(k)`.
Обирається `k* = argmax_k J(k)`, де інформаційний функціонал

```
J(k) = H_norm(k)  +  λ · G_norm(k)        λ ≈ 0.5
```

`H_norm = H/8` (нормована ентропія, ∈[0,1]); `G_norm` — нормована середня
величина градієнта Tenengrad (`mean|∇I|/255`) на масштабованому кадрі — додає
чутливість до контрасту/деталей понад чисту ентропію. Кандидати, чия
прогнозована середня яскравість виходить за безпечну смугу `[L_target−32,
L_target+32]`, відкидаються (захист від навмисної пере-/недо-експозиції заради
ентропії). Якщо в смузі кандидатів немає (сцена надто темна/світла) — Рівень 2
вимикається, працює лише фотометричний закон. Підсумок: `t_new = t_cur · k*`.

**FPS-стеля (фізичне обмеження [C_PO]).** Час інтеграції напряму обмежує
кадрову частоту: `fps ≤ 1 / t`. Витримка обмежується стелею

```
t_ceiling = ⌊ 10000 / fps_target ⌋        (одиниці exposure_time_absolute = 100µs)
t_new = clamp(t_new, ctrl.min, min(ctrl.max, t_ceiling))
```

`fps_target` — фіксований серверний дефолт (30; `CameraService._exposure_fps_target`),
**не** виноситься в UI: авто-режими вмикають тимчасово до стабілізації якості, тож стеля
не є користувацьким регулятором (API `POST /api/camera/auto-tune` все ж приймає `fps_target`
як опційний override для зовнішніх агентів). Це безпосередньо знімає знахідку [C_PO]:
Aperture-Priority auto-exposure подовжував інтеграцію в тьмяному світлі й ронив FPS
(8→18 при вимкненні).
Якщо при `t = t_ceiling` сцена все одно темна — яскравість лишається нижчою за
ціль (свідомий компроміс FPS↔яскравість на користь FPS; gain не піднімається).

**Збіжність.** Це closed-loop контролер: кожен тік (≈300ms) працює на **реально
захопленому** при поточній витримці кадрі, тож аналітична апроксимація Рівня 2
(digital scaling ≠ точна сенсорна відповідь у тінях/шумі) самокоригується за
кілька ітерацій. Фотометричний закон збігається за 1–3 тіки (геометрично);
ентропійна наводка — за ще 2–4 тіки до локального максимуму, після чого витримка
тримається (deadband). При зміні сцени Рівень 1 знову перехоплює керування.

**Інтеграція з [4.1].** Авто-експозиція й auto-brightness — **незалежні** режими.
Коли увімкнено авто-експозицію, керування яскравістю сигналу переходить до
витримки; «gain last resort» з [4.1]/[4.8] деактивується (gain тримається на
min). `brightness`/`contrast` лишаються під auto-brightness (digital, post-sensor).

**Метрики стану (моніторинг):**

| Метрика | Джерело | Призначення |
|---------|---------|-------------|
| `median_brightness` | SceneAnalysis | L_current для фотометричного закону |
| `clip_high` | SceneAnalysis | Захист від засвітки (примусове ↓ ratio) |
| `luma_entropy` | SceneAnalysis (нова) | Базова `H(k=1)`; ціль Рівня 2 |
| `exposure_time_absolute` | Камера (current) | t_cur — точка старту предиктора |
| `t_ceiling` | 10000 / fps_target | Стеля під FPS-гарантію |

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
| `luma_entropy` (0..8) | Shannon entropy гістограми яскравості | Adaptive: auto-exposure [4.3] — інформаційна ціль (база `H(k=1)`) | Інформаційна (оцінка корисного вмісту кадру) |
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
  4. IF (auto_exposure OR auto_brightness OR auto_saturation) AND interval elapsed (≥300ms):
     a) Analyze scene → SceneAnalysis
        - luminance: hist_start, hist_end, clip_low, clip_high, median, stddev, entropy
        - saturation: p5_s, p50_s, p95_s, flatness, entropy, peak_ratio
        - + backlight_ratio, noise, color_cast, colorfulness

     b) IF auto_exposure [4.3]:
        Ensure auto_exposure = Manual(1); pin gain = min
        L1 photometric: t ← t·clamp(L_target/median, 0.5, 2.0); clip_high>1% → force ↓
        L2 entropy (if |median−target|<deadband): t ← t·argmax_k J(k), band-guarded
        Clamp: t ≤ min(ctrl.max, 10000/fps_target)   ← FPS ceiling
        (when auto_exposure ON, the [4.1]/[4.8] "gain last resort" is disabled)

     c) IF auto_brightness:
        Brightness (priority-based) [4.1]:
          P1: clip_high>1% → DOWN / clip_low>1% → UP
          P2: center (hist_start+hist_end)/2 → 128
        Contrast (clipping-aware) [4.1]:
          clipping → DECREASE / empty margins → INCREASE
        Gain: only if hist_end < 80 (last resort, skipped if auto_exposure ON)
        Backlight: center/border ratio [4.5]

     d) IF auto_saturation:
        Saturation (one-sided) [4.2]:
          spread < 160 → INCREASE / spread ≥ 160 → no change
        Gamma: only if flatness < 0.3 AND peak_ratio > 5.0

     e) Sharpness: always minimum [C_CAM_01_02]
     f) Apply via cap.set() / v4l2-ctl --set-ctrl (exposure) (in same thread — thread-safe)
     g) Update cached state for API
```

**Три незалежні режими auto-tune:** auto-exposure, brightness і saturation
вмикаються/вимикаються окремо через UI. При ручній зміні відповідного слайдера —
auto-tune вимикається автоматично (manual override). Авто-експозиція керує
часом інтеграції (`exposure_time_absolute`) через `v4l2-ctl --set-ctrl`,
brightness/saturation — digital-контролями через `cap.set()`.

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

## Design Decisions  {#C_CAM_DEC}

### C_CAM_DEC_01 — Auto-exposure objective & control variables  {#C_CAM_DEC_01}

> **Status:** resolved (2026-06-07) — **Decided by:** yavfast (interview)

**Fork:** which mathematical criterion defines "optimal exposure", and which
camera variables the method controls.

**Decision:** (1) **Hybrid objective** — photometric reciprocity law (closed-form
coarse predictor, `t_new = t_cur·L_target/L_current`) plus Shannon-entropy
information maximization over an exposure family (fine, Shim et al. 2014).
(2) **Control `exposure_time_absolute` only; pin `gain` to minimum** — exposure
adds real signal/SNR whereas gain only amplifies noise; dark scenes at the FPS
ceiling are left to software correction in Pre-Correction [C_PCR] rather than
gain compensation.

**Rationale:** the project targets super-resolution, where genuine photon
collection (exposure) maximizes recoverable detail and minimizes noise; entropy
maximization is the established information-theoretic AE objective; the FPS
ceiling directly resolves the [C_PO] finding that uncapped auto-exposure halves
capture rate in dim light. Pure photometric law (rejected as sole criterion) is
simpler but ignores detail content; pure entropy search (rejected) needs
multi-frame probing and converges slower in stream mode.

## Changelog

| Date | Change |
|------|--------|
| 2026-06-07 | v1.7 — **§4.3 Mathematically-Grounded Auto-Exposure** (new): hybrid photometric-law coarse predictor + Shannon-entropy/Tenengrad information-max fine tuning over an exposure family `k∈{0.71..1.41}`; controls `exposure_time_absolute` only (gain pinned to min); FPS ceiling `t ≤ 10000/fps_target` (resolves [C_PO] FPS finding); requires `auto_exposure=Manual`. §4.7 += `luma_entropy`; §4.8 cycle += auto_exposure stage (3 independent auto-tune modes); §2.1 exposure row → AE method; added Design Decisions §C_CAM_DEC_01 |
| 2026-06-03 | §2.1 — added `exposure_time_absolute` row + **TODO callout**: surface ALL camera-reported V4L2 controls (currently a hardcoded 7-control subset) + add an auto-exposure off switch / manual exposure. Motivated by the [C_PO] FPS finding (Aperture-Priority auto-exposure caps capture to ~12 fps in dim light, no UI to disable). Plan: [PL_CAM Phase 10](./camera_configurator.plan.md) |
| 2026-06-03 | §2.1 TODO callout → **DONE (Phase 10)**: full typed V4L2 enumeration (int/menu/bool) + `v4l2-ctl --set-ctrl` set-by-name + typed UI; live-verified auto-exposure disable raised camera_fps 8.3→17.7 |
| 2026-05-23 | v1.5 — 4.1: replaced percentiles with direct histogram analysis (hist_start/hist_end/clip_low/clip_high); priority-based brightness (clipping → range centering); contrast reduces on clipping; 4.2: one-sided saturation spread (only increase, target 160); gamma activation: flatness<0.3 + peak>5.0; 4.7: SceneAnalysis fields updated (removed histogram_percentiles, added hist_start/hist_end/clip_low/clip_high/median_brightness); 4.8: two independent auto-tune modes (brightness/saturation); v4l2-based control detection |
| 2026-05-23 | v1.4 — **Breaking rewrite of 4.1-4.3:** 4.1 now Brightness+Contrast coupled pair (percentile auto-levels + PID, targets: p50≈128, spread≈220); 4.2 now Saturation+Gamma coupled pair (flatness/entropy/spread PID, targets: spread>200, flatness>0.5); removed old 4.3 (colorfulness-based), merged into 4.2; 4.7 SceneAnalysis: added sat_percentiles, sat_flatness, sat_entropy, sat_peak_ratio, luma_stddev; 4.8 updated to two independent PID loops with coupled pairs and explicit apply order |
| 2026-05-22 | v1.3 — Updated: 4.1 rewritten to histogram-adaptive proportional controller (p5/p50/p95 targets instead of fixed brightness=120); 4.3 rewritten to colorfulness-target (C≈40) instead of default-relative; 4.8 updated to command-queue architecture in CameraService capture loop; Added: 4.9 Real-Time Histogram Visualization — UI layout, percentile markers (p5 blue, p50 green, p95 red), gradient fill, HiDPI, saturation histogram |
| 2026-05-22 | v1.2 — Added: SceneAnalysis as pipeline artifact (4.7) — always-collected metrics forwarded to downstream stages (Pre-Correction, SND); Added histogram_percentiles, dynamic_range, estimated_noise_level, color_cast to analysis; Added AnalyzeScene contract; Updated data flow diagram |
| 2026-05-22 | v1.1 — Added: Parameter Reference table (Section 2) with V4L2 semantics, UVC ranges, defaults; Adaptive algorithms for gamma (4.2), saturation (4.3), white balance (4.4), backlight compensation (4.5); Adaptive pipeline summary (4.8); Updated Design Constraints for gamma/saturation/hue |
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
