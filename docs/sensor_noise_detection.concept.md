# Sensor Noise Detection & Removal  {#C_SND}

> **Code:** C_SND
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-06-01
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** — (modifies [C_WUS](./webcam_upscale.concept.md) PreCorrectionConfig/Result)
> **Spike:** —
> **Specification:** [SP_SND](./sensor_noise_detection.sp.md)
> **Plan:** [sensor_noise_detection.plan.md](./sensor_noise_detection.plan.md)
>
> Виявлення та видалення шуму сенсора камери на початку етапу Software
> Pre-Corrector [2]. Включає адаптивну детекцію дефектних пікселів
> по кожному кольоровому каналу, калібровку через dark frame з закритим
> об'єктивом, зберігання карт шуму для кожної камери окремо, та додаткові
> методи корекції (flat-field, temporal profiling, row/column banding).

## 1. Philosophy  {#C_SND_01}

### 1.1. Core Principle  {#C_SND_01_01}

Матриці дешевих веб-камер та IoT-сенсорів мають систематичні дефекти,
які деградують якість зображення ще до того, як піпелайн почне обробку:

- **Hot pixels** — пікселі, які завжди яскравіші за сусідів через
  підвищений темновий струм (dark current). Видимі як білі або кольорові
  точки навіть при повній темряві.
- **Dead pixels** — пікселі, які не реагують на світло (завжди чорні
  або фіксовані на мінімумі). Протилежність hot pixels.
- **Fixed-pattern noise (FPN)** — систематичне відхилення рівня сигналу
  кожного пікселя від ідеального. Складається з offset FPN (постійне
  зміщення) та gain FPN (різна чутливість пікселів). Не усувається
  часовим усередненням, бо паттерн стабільний між кадрами.
- **Column/row banding** — CMOS сенсори часто мають систематичний зсув
  по рядках або стовпцях через спільні підсилювачі. Видимий як
  горизонтальні або вертикальні смуги (stripe noise).

**Ключова проблема:** ці артефакти є систематичними (повторюються
кадр за кадром) і не усуваються часовим накопиченням в Accumulator [4].
Навпаки — Accumulator зберігає та підсилює FPN, бо інтерпретує його
як стабільний сигнал. Hot pixels створюють хибні спрацювання в
Motion Analyzer [3]. DeBlur [5] посилює всі типи шуму.

**Рішення:** виявлення та корекція шуму сенсора на самому початку
Pre-Corrector [2], ДО gamma correction, white balance та інших корекцій.
Це нормалізує вхідний сигнал і покращує роботу всіх наступних етапів.

### 1.2. Design Constraints  {#C_SND_01_02}

| Constraint | Rationale |
|------------|-----------|
| Корекція — перший крок Pre-Corrector [2] | Шум сенсора — найбільш «сирий» артефакт. Всі інші корекції (gamma, WB) мають працювати з уже очищеним сигналом |
| Per-channel обробка | Hot pixels та FPN проявляються по-різному в R, G, B каналах через Bayer-мозаїку та різну чутливість фотодіодів |
| Калібровка — окрема процедура | Dark frame / flat-field калібровка виконується явно (за запитом користувача), а не автоматично. Адаптивна детекція працює без калібровки |
| Per-camera зберігання | Кожна камера має свій унікальний паттерн дефектів. Карти шуму зберігаються і завантажуються за ідентифікатором камери |
| Вебкамери не дають raw Bayer | Більшість вебкамер видають демозаїковане зображення (RGB/YUV). Per-channel обробка виконується на R, G, B каналах демозаїкованого кадру |
| Кожен метод — опціональний | Користувач вмикає/вимикає методи незалежно: hot pixel detection, dark frame subtraction, flat-field, temporal profiling |
| Адаптивна детекція працює без калібровки | Hot/dead pixel detection по сусідах працює на кожному кадрі без попередньої калібровки |

**Scope — що це IS:**
- Виявлення hot/dead пікселів адаптивно по кожному R, G, B каналу
- Формування та збереження dark frame карти шуму (калібровка на закритому об'єктиві)
- Формування та збереження flat-field карти (калібровка на рівномірному освітленні)
- Per-camera ідентифікація та зберігання калібровочних профілів
- Часове профілювання шуму (temporal noise profiling) через аналіз варіації пікселів
- Корекція row/column banding
- Інтеграція з етапом Pre-Corrector [2] як перший крок обробки

**Scope — що це IS NOT:**
- Не доступ до raw Bayer даних сенсора (працюємо з демозаїкованим RGB)
- Не просторовий або часовий деноіз (це задачі Accumulator [4] та AI Corrector [8])
- Не корекція оптичних аберацій (хроматичні аберації, дисторсія)
- Не thermal noise compensation з зовнішнім температурним сенсором

**Rollback strategy:** кожен метод корекції має toggle. Вимкнення
повертає поведінку Pre-Corrector до стану без цього концепту.
Калібровочні профілі зберігаються окремо і не впливають на код.

**Reuse Check:** C_WUS згадує hot pixels лише як edge case для
Accumulator (медіана видаляє) та як можливу окрему калібровку
(dark frame subtraction). Ці підходи реактивні та пізні.
C_SND пропонує проактивне виявлення на ранньому етапі —
комплементарно до накопичення, не дублює його.

## 2. Domain Model  {#C_SND_02}

### 2.1. Key Entities  {#C_SND_02_01}

```
┌───────────────────────────────────────────────────────────────────────┐
│                   Sensor Noise Detection (within Pre-Corrector [2])    │
│                                                                       │
│  ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌────────────┐     │
│  │ Camera     │  │ Defect     │  │ Noise Map  │  │ Noise      │     │
│  │ Identifier │  │ Detector   │  │ Storage    │  │ Corrector  │     │
│  └─────┬──────┘  └─────┬──────┘  └─────┬──────┘  └─────┬──────┘     │
│        │               │               │               │             │
│        ▼               ▼               ▼               ▼             │
│   Unique camera   Detect hot/dead   Load/save       Apply noise      │
│   fingerprint     pixels, build     per-camera      correction       │
│   for storage     noise profiles    profiles        to frame         │
│   association                                                        │
└───────────────────────────────────────────────────────────────────────┘
```

**Entities:**

| Entity | Responsibility |
|--------|---------------|
| **Camera Identifier** | Формування унікального ідентифікатора камери для зв'язку з калібровочним профілем. Для локальних камер: USB vendor:product ID + серійний номер (якщо доступний через sysfs/udev) або fingerprint (назва + resolution capabilities). Для IP-камер: URL хост або user-defined name |
| **Defect Detector** | Виявлення дефектних пікселів. Реалізує різні методи: адаптивне порівняння з сусідами (per-channel), аналіз dark frame, аналіз flat-field, часове профілювання. Результат — бінарна карта дефектів (defect map) |
| **Noise Map Storage** | Зберігання та завантаження калібровочних профілів (dark frame, flat-field, defect map) у файловій системі. Кожен профіль прив'язаний до camera_id |
| **Noise Corrector** | Застосування корекції до кадру: заміна дефектних пікселів інтерполяцією від сусідів, віднімання dark frame, нормалізація по flat-field, корекція row/column banding |

### 2.2. Data Flows  {#C_SND_02_02}

**Потік обробки кадру (runtime):**

```
Raw Frame (from Camera / File)
        │
        ▼
   Camera Identifier
   │ → camera_id (fingerprint)
   │
   ▼
   Noise Map Storage
   │ → load calibration profile for camera_id (if exists)
   │    ├── dark_frame_map (optional)
   │    ├── flat_field_map (optional)
   │    └── known_defect_map (optional)
   │
   ▼
   ┌─────────────────────────────────────────────────────┐
   │ Noise Corrector (послідовність, кожен крок optional) │
   │                                                      │
   │  [a] Dark frame subtraction                          │
   │       frame = frame - dark_frame_map                 │
   │                                                      │
   │  [b] Adaptive hot/dead pixel detection (per R,G,B)   │
   │       detect outliers vs neighbors → runtime defects │
   │       merge with known_defect_map                    │
   │                                                      │
   │  [c] Defect pixel replacement                        │
   │       replace defect pixels with neighbor median     │
   │       (per-channel, using same-channel neighbors)    │
   │                                                      │
   │  [d] Flat-field normalization                        │
   │       frame = frame / flat_field_map (per-channel)   │
   │                                                      │
   │  [e] Row/column banding correction                   │
   │       estimate per-row and per-column offset          │
   │       subtract banding pattern                       │
   └─────────────────────────────────────────────────────┘
        │
        ▼
   Corrected Frame → далі до WB → Exposure → Gamma → Levels
```

**Потік калібровки (окрема процедура, за запитом):**

```
Calibration Request (user initiates)
        │
   ┌────┴─────────────────────────────────────┐
   │                                           │
   ▼                                           ▼
Dark Frame Calibration               Flat-Field Calibration
(lens cap on, capture N frames)      (uniform illumination, N frames)
   │                                           │
   ▼                                           ▼
Average N frames → dark_frame_map    Average N frames → flat_field_map
   │                                   Normalize to mean=1.0
   │                                           │
   ▼                                           ▼
Detect hot pixels from dark frame    Detect gain defects from flat field
(threshold on dark_frame_map)        (deviation > threshold from mean)
   │                                           │
   └────────────────┬──────────────────────────┘
                    │
                    ▼
            Calibration Profile
            {camera_id, dark_frame, flat_field, defect_map, timestamp}
                    │
                    ▼
            Noise Map Storage → save to filesystem
```

## 3. Mechanisms  {#C_SND_03}

### 3.1. Core Algorithm  {#C_SND_03_01}

**3.1.1. Адаптивне виявлення hot/dead пікселів (Adaptive Defect Detection)**  {#C_SND_03_01_01}

Працює на кожному кадрі без попередньої калібровки. Виявляє пікселі,
значення яких різко відрізняються від сусідів. Обробка виконується
незалежно по кожному кольоровому каналу (R, G, B), оскільки hot pixel
може бути дефектним лише в одному каналі.

```
For each channel C ∈ {R, G, B}:
    For each pixel P(x, y):
        neighbors = values of same-channel pixels in window (e.g., 5×5)
                    excluding P itself
        local_median = median(neighbors)                  // uint8 median (baseline + replacement)
        local_mad = 0.845 * mean(|x - local_median|)       // [C_SND_DEC_01] float box mean-AD ≈ MAD
                                                           //   (NOT a 2nd median — see §3.1.1a)
        if local_mad < min_mad_threshold:
            local_mad = min_mad_threshold  // flat region safety

        deviation = |P - local_median| / local_mad

        if deviation > hot_threshold:
            mark P as HOT in channel C
        elif deviation > dead_threshold AND P < dark_level:
            mark P as DEAD in channel C
```

**Чому per-channel:**
- Bayer-мозаїка сенсора означає, що дефектний фотодіод впливає лише
  на один колір. Після демозаїки hot pixel в R-каналі залишає
  R-only артефакт.
- Деякі дефекти залежать від довжини хвилі: blue фотодіоди деградують
  швидше через вищу енергію фотонів.
- Аналіз по кожному каналу окремо дає вищу чутливість, ніж аналіз
  по яскравості (де R-only defect розмивається).

**Збереження адаптивної карти для повторного використання:**

Адаптивна defect map, побудована runtime, також зберігається в калібровочному
профілі камери. Це дає:
- **Швидкий старт** — при наступному сеансі відома карта завантажується
  одразу, без повторного сканування кожного пікселя
- **Аналіз деградації** — порівняння карт дефектів за різні дати показує,
  чи зростає кількість hot pixels (деградація сенсора)
- **Merge з калібровочними картами** — runtime-виявлені дефекти доповнюють
  dark frame / flat-field карти, утворюючи комбіновану defect map

Адаптивна карта оновлюється інкрементально: нові дефекти додаються,
пікселі, що перестали бути аномальними після K послідовних перевірок,
знімаються з карти (self-healing для транзієнтних дефектів).

**Заміна дефектних пікселів:**
Медіана сусідів того ж каналу (з виключенням інших відомих дефектів):

```
P_corrected(C) = median(valid_neighbors(C))
```

де valid_neighbors — сусіди у вікні, які не позначені як дефектні.
Якщо всі сусіди дефектні (кластер) — розширити вікно до 7×7, 9×9.

**3.1.1a. Оптимізація оцінки масштабу (MAD) — виміряні варіанти**  {#C_SND_03_01_01a}

**Історія:** до 2026-06-03 крок [c] виконував **2× `cv2.medianBlur` на канал** — `local_med`
(базова лінія + значення заміни) і `local_mad` (масштаб) — 6 медіанних фільтрів/кадр,
**~24 мс @ 640×480, ~64 мс @ 1280×720** (а не «~12 мс» застарілого [PL_SND](./sensor_noise_detection.plan.md)).
[C_PO] позначив це домінантою. **Тепер** `local_mad` рахується float box mean-AD
(`cv2.blur`), `local_med` лишається uint8-медіаною — деталі та вимір нижче.

Бенчмарк [tests/benchmark_mad_alternatives.py](../tests/benchmark_mad_alternatives.py)
порівняв кандидатів на синтетичній сцені з відомими дефектами (час + precision/recall/F1
проти ground truth). Виміряно (640×480, median з 9 прогонів, RTX-бокс):

| Варіант | мс/кадр | speedup | precision | recall | F1 | flagged % |
|---------|--------:|--------:|----------:|-------:|---:|----------:|
| **current** (2× medianBlur uint8) | 23.8 | 1.00× | 0.010 | 1.00 | 0.021 | **12.5 %** |
| **A** local median + глобальний MAD (`np.median`) | 24.5 | 0.97× | 0.235 | 1.00 | 0.381 | 0.55 % |
| **B** local median + box mean-abs-dev (`cv2.blur`, float) | **18.1** | **1.32×** | 0.298 | 1.00 | 0.460 | 0.44 % |
| **C** morphological open/close (float32) | 32.1 | 0.75× | **0.897** | 1.00 | **0.946** | 0.15 % |
| **C2** morphological open/close (uint8) | 33.4 | 0.73× | 0.692 | 1.00 | 0.818 | 0.19 % |

**Ключові висновки (виміряні, дещо спростовують початкову інтуїцію):**

1. **Головна проблема — не швидкість, а якість.** Поточний детектор флагує **12.5 %
   пікселів на чистій сцені** (precision 0.01). Корінь — **uint8-квантування
   MAD-масштабу** (`mad_u8`): у шумній області abs-dev квантується до ~0, впирається
   в `min_mad`-підлогу → масштаб мікроскопічний → майже кожен піксель читається як
   величезне відхилення. Обчислення масштабу **у float** (варіант B) усуває це.
2. **«Дешевий глобальний MAD» (A) насправді повільніший** — `np.median` по всьому
   каналу це O(n log n) і дорожче за uint8-`medianBlur`. Інтуїцію спростовано виміром.
3. **B (float box mean-abs-dev)** — найкращий баланс: одночасно **швидше (1.3×)** і
   ×30 краща precision. Найнижчий ризик.
4. **Морфологія (C)** дає найвищу якість (F1 0.95), але **повільніша** (4 morph-проходи
   + `np.median`/канал; uint8 не рятує). Кандидат, коли якість важливіша за швидкість.

> Абсолютні precision A/B (0.23–0.30) сценарно-залежні; робастні висновки —
> *відносний* порядок, ефект uint8-квантування та перевага float-масштабу. Будь-яке
> рішення вимагає **перетюнення `hot_threshold`/`dead_threshold`** і ламає поточну
> bit-exact еквівалентність → окремий `fix`-цикл з quality-тестами (precision/recall),
> а не лише регресія.

Див. Design Decision [C_SND_DEC_01](#C_SND_DEC_01).

**3.1.2. Dark Frame Calibration (карта шуму на закритому об'єктиві)**  {#C_SND_03_01_02}

Калібровка виконується одноразово для кожної камери (або періодично
для компенсації температурного дрейфу). Процедура:

```
1. Закрити об'єктив камери (або затемнити повністю)
2. Захопити N кадрів (N ≥ 16 для зменшення випадкового шуму)
3. Обчислити per-pixel per-channel середнє:
   dark_frame[c][y][x] = mean(frames[0..N-1][c][y][x])
4. Виявити hot pixels з dark frame:
   hot_from_dark = pixels where dark_frame > hot_threshold_dark
5. Зберегти: {dark_frame, hot_from_dark, N, timestamp, camera_id}
```

**Застосування при обробці:**

```
corrected_frame = raw_frame - dark_frame
clip to [0, max]
```

Віднімання dark frame усуває:
- Offset FPN (постійне зміщення кожного пікселя)
- Hot pixels (пікселі з аномально високим dark current)
- Dark current noise (temperature-dependent baseline)

**Обмеження:** dark frame залежить від температури сенсора та часу
експозиції. Для вебкамер з фіксованим або автоматичним exposure
вплив обмежений, але для довгих експозицій dark frame має оновлюватись.

**3.1.3. Flat-Field Calibration (корекція нерівномірності чутливості)**  {#C_SND_03_01_03}

Компенсує gain FPN — різну чутливість пікселів до однакового
рівня освітлення. Також коригує вінʼєтування (vignetting) оптики.

```
1. Направити камеру на рівномірно освітлену білу поверхню
2. Захопити N кадрів
3. Обчислити per-pixel per-channel середнє:
   flat_field[c][y][x] = mean(frames[0..N-1][c][y][x])
4. Нормалізувати до mid-level per channel:
   flat_norm[c] = flat_field[c] / mean(flat_field[c])
   (кожен піксель стає множником ~1.0)
5. Виявити gain defects:
   gain_defect = pixels where |flat_norm - 1.0| > gain_threshold
6. Зберегти: {flat_norm, gain_defects, timestamp, camera_id}
```

**Застосування (після dark frame subtraction):**

```
corrected_frame[c] = (raw_frame[c] - dark_frame[c]) / flat_norm[c]
```

**3.1.4. Часове профілювання шуму (Temporal Noise Profiling)**  {#C_SND_03_01_04}

Використовує багатокадрову природу піпелайну для виявлення пікселів
з аномальною часовою поведінкою. Не потребує спеціальної калібровки —
працює на звичайних кадрах зі статичної сцени.

```
Після накопичення K кадрів (K ≥ 8) статичної сцени:
    For each channel C:
        For each pixel P(x, y):
            temporal_variance = var(frames[0..K-1][c][y][x])

            // Stuck pixel: zero or near-zero variance
            if temporal_variance < stuck_threshold:
                mark P as STUCK (hot or dead depending on level)

            // RTS (Random Telegraph Signal) pixel:
            // pixel toggles between two discrete levels
            values = frames[0..K-1][c][y][x]
            if bimodal_test(values):
                mark P as RTS

Update defect map with temporal findings
```

**Переваги temporal profiling:**
- Виявляє stuck pixels, які адаптивний детектор може пропустити
  (якщо значення hot pixel близьке до сусідів, наприклад у яскравій
  області кадру)
- Виявляє RTS noise (пікселі, що випадково переключаються між рівнями)
- Не потребує спеціальної калібровки — використовує робочі кадри

**Обмеження:** потребує статичної сцени і кількох кадрів. Ефективний
лише при увімкненому Motion Analyzer [3] і наявності статичних кадрів.

**3.1.5. Корекція row/column banding (Stripe Noise Removal)**  {#C_SND_03_01_05}

CMOS сенсори використовують рядкові та стовпцеві підсилювачі, кожен
з яких має невелике, але стабільне зміщення. Це створює горизонтальні
та вертикальні смуги (banding/stripe noise).

```
For each channel C:
    // Row banding: estimate per-row offset
    row_medians[y] = median(frame[c][y][:])  // median across all columns in row y
    global_median = median(row_medians)
    row_offsets[y] = row_medians[y] - global_median

    // Column banding: estimate per-column offset
    col_medians[x] = median(frame[c][:][x])  // median across all rows in column x
    global_median = median(col_medians)
    col_offsets[x] = col_medians[x] - global_median

    // Apply correction
    frame_corrected[c][y][x] = frame[c][y][x] - row_offsets[y] - col_offsets[x]
```

**Захист від помилкової корекції:**
- Якщо row/column offset < мінімального порогу (min_banding_threshold) —
  не коригувати (немає banding)
- Обмежити максимальну корекцію (max_banding_correction) для захисту
  від overcorrection на кадрах з домінуючими горизонтальними/вертикальними
  структурами (текст, штрих-коди)

**3.1.6. Ідентифікація камери (Camera Fingerprinting)**  {#C_SND_03_01_06}

Калібровочні профілі прив'язуються до камери. Стратегія ідентифікації:

```
┌─────────────────────────────────────────────┐
│        Camera Identification Sources         │
│                                              │
│  Priority 1: USB Serial Number               │
│    /sys/class/video4linux/videoN/device/     │
│    ../serial                                 │
│    Unique per device, but not always present  │
│                                              │
│  Priority 2: USB Vendor:Product + Bus:Port   │
│    /sys/class/video4linux/videoN/device/     │
│    ../idVendor, idProduct, busnum, devpath   │
│    Unique per USB port, not per device        │
│                                              │
│  Priority 3: Camera Name + Resolution Set    │
│    v4l2-ctl --info + --list-formats-ext      │
│    Fingerprint of capabilities               │
│    Not unique, but good fallback              │
│                                              │
│  IP Camera: hostname or user-defined alias   │
│    Derived from stream URL or user input      │
└─────────────────────────────────────────────┘
```

Результуючий `camera_id` — стабільний хеш найвищого доступного рівня.
Якщо серійний номер доступний — використовується він. Інакше —
комбінація vendor:product + bus path. Fallback — fingerprint
назви та можливостей.

Для IP-камер: hostname частина URL (без credentials) або
user-defined name, заданий при конфігурації джерела.

**Формат зберігання:**

```
{data_dir}/noise_profiles/
├── {camera_id_1}/
│   ├── profile.json              # metadata (see below)
│   ├── dark_frame.npy            # dark frame map (float32, H×W×C)
│   ├── flat_field.npy            # flat-field map (float32, H×W×C)
│   ├── defect_map.npy            # combined defect map (bool, H×W×C)
│   ├── defect_list.badpixels     # coordinate list (text, dcraw-compatible)
│   ├── adaptive_map.npy          # runtime-виявлені дефекти (bool, H×W×C)
│   ├── adaptive_history.json     # history of adaptive map updates
│   └── temporal_profile.npy      # temporal statistics (optional)
├── {camera_id_2}/
│   └── ...
└── index.json                    # camera_id → name mapping
```

**Формати зберігання та галузеві стандарти:**  {#C_SND_03_01_06a}

Єдиного універсального стандарту для карт шуму немає. Проєкт використовує
комбінацію підходів, сумісних з прийнятими галузевими практиками:

| Тип даних | Формат | Обґрунтування |
|-----------|--------|---------------|
| **Defect pixel list** | `.badpixels` (text: `x y timestamp` per line) | Сумісний з dcraw/RawTherapee. Людиночитний, легко порівнювати між версіями, підтримується більшістю raw-процесорів |
| **Dark frame / flat-field** | `.npy` (NumPy float32 array, H×W×C) | Lossless, зберігає точну числову інформацію. Для інтероперабельності — можливий експорт у FITS (астрономічний стандарт) або TIFF (float32) |
| **Defect map (бінарна)** | `.npy` (NumPy bool array, H×W×C) | Per-channel бінарна карта. Експорт у PNG (uint8, 0/255) для візуального аналізу |
| **Metadata** | `.json` (sidecar) | Стандартний підхід для metadata, аналогічний до Adobe XMP sidecar |
| **Adaptive map history** | `.json` (append-log) | Дозволяє аналіз деградації: коли з'явився кожен дефект, чи зникав він (self-healing) |

**Обов'язкові metadata в profile.json** (на основі EMVA 1288 рекомендацій):

```json
{
  "camera_id": "sha256:...",
  "camera_name": "Logitech C920",
  "camera_serial": "A1B2C3D4 (if available)",
  "vendor_id": "046d",
  "product_id": "082d",
  "resolution": [1920, 1080],
  "bit_depth": 8,
  "created": "2026-05-22T14:30:00Z",
  "updated": "2026-05-22T14:30:00Z",
  "calibrations": {
    "dark_frame": {
      "timestamp": "2026-05-22T14:30:00Z",
      "frame_count": 32,
      "exposure_ms": null,
      "gain": 0,
      "hot_pixels_found": 47,
      "sensor_temperature_c": null
    },
    "flat_field": {
      "timestamp": "2026-05-22T14:35:00Z",
      "frame_count": 32,
      "gain_defects_found": 12,
      "coefficient_of_variation": 0.08
    },
    "adaptive": {
      "last_updated": "2026-05-22T15:00:00Z",
      "total_defects": 53,
      "per_channel": {"R": 22, "G": 14, "B": 17},
      "update_count": 5,
      "self_healed": 2
    }
  }
}
```

**Сумісність з зовнішніми інструментами:**
- `.badpixels` → імпортується в dcraw, RawTherapee, darktable
- Dark/flat `.npy` → конвертуються в FITS для використання в
  астрономічному ПЗ (AstroImageJ, PixInsight, SIRIL)
- Metadata JSON → сумісний з OpenCV FileStorage конвенціями

### 3.2. Edge Cases  {#C_SND_03_02}

| Scenario | Behaviour |
|----------|-----------|
| Камера без серійного номера | Fallback на vendor:product + bus path. При зміні USB порту — новий профіль. UI показує попередження |
| Dark frame з невірним exposure (відрізняється від робочого) | Зберігати exposure setting разом з dark frame. При великому розходженні — попередження, рекомендація рекалібрувати |
| Hot pixel у кластері (кілька сусідніх) | Розширювати вікно пошуку valid neighbors. Якщо кластер > 5×5 — позначити як «damaged region», не коригувати (може бути реальна деталь) |
| Flat-field з нерівномірним освітленням (помилка користувача) | Перевірити коефіцієнт варіації flat-field. Якщо > 30% — попередження «нерівномірне освітлення, рекалібруйте» |
| Зміна роздільної здатності камери після калібровки | Профіль прив'язаний до resolution. При зміні — масштабувати карту (nearest-neighbor для defect map) або рекалібрувати |
| Дуже яскравий кадр (hot pixel не відрізняється від сусідів) | Адаптивний detector з MAD-нормалізацією працює навіть при високій загальній яскравості. Temporal profiling допомагає виявити такі випадки |
| Кадр з домінуючою горизонтальною структурою (текст) | Row banding correction може прийняти текстову рядок за banding. Max correction limit + перевірка на periodic vs random pattern |
| Калібровочний профіль застарів (температурний дрейф) | Зберігати timestamp калібровки. UI показує вік профілю. Рекомендація рекалібрувати після значних змін температури |
| IP-камера: URL змінився, але камера та ж | User-defined alias прив'язує профіль до камери незалежно від URL |
| Batch mode з директорією файлів | Camera ID витягується з EXIF (якщо є) або використовується шлях директорії як fallback ID |
| Video stream: адаптивна детекція на кожному кадрі повільна | Адаптивну детекцію запускати раз на N кадрів (або при зміні умов), а не per-frame. Cached defect map використовувати між запусками |
| Temporal profiling на сцені з рухом | Temporal profiling працює лише на пікселях, класифікованих Motion Analyzer [3] як статичні. Рухомі пікселі — виключити |
| Усі методи корекції вимкнені | Bypass — кадр передається далі без змін (існуюча поведінка Pre-Corrector) |

## 4. Integration Points  {#C_SND_04}

### 4.1. Dependencies  {#C_SND_04_01}

**Внутрішні:**
- [C_WUS](./webcam_upscale.concept.md) — етап Pre-Corrector [2], в який
  інтегрується noise detection як перший крок. Також використовує
  Frame, FrameSourceConfig, CameraCapabilities.
- Motion Analyzer [3] з C_WUS — temporal profiling використовує
  результат класифікації руху для фільтрації рухомих пікселів.

**Зовнішні:**
- V4L2 / sysfs (Linux) — для отримання USB serial number та
  device info камери.
- Файлова система — зберігання калібровочних профілів.

### 4.2. API Surface  {#C_SND_04_02}

| Contract | Description |
|----------|-------------|
| **Noise correction (runtime)** | Застосування noise correction до кадру з використанням калібровочного профілю (якщо є) та адаптивної детекції. Результат: очищений кадр + статистика (кількість виявлених/скоригованих дефектів per channel) |
| **Calibrate dark frame** | Процедура калібровки: захопити N кадрів з закритим об'єктивом, обчислити dark frame map, зберегти в профіль. Input: camera source, N frames. Output: dark frame map + hot pixel count |
| **Calibrate flat-field** | Процедура калібровки: захопити N кадрів з рівномірним освітленням, обчислити flat-field map, зберегти в профіль. Input: camera source, N frames. Output: flat-field map + gain defect count |
| **Get camera ID** | Ідентифікація камери: повернути camera_id та доступну інформацію (serial, vendor, name) |
| **List profiles** | Список збережених калібровочних профілів з metadata |
| **Delete profile** | Видалення калібровочного профілю для камери |
| **Update temporal profile** | Оновлення часового профілю шуму на основі нових статичних кадрів (інкрементальне оновлення) |
| **Save adaptive map** | Збереження поточної адаптивної defect map у калібровочний профіль для повторного використання та аналізу деградації |
| **Get defect statistics** | Статистика дефектів per-channel: кількість, класифікація (hot/dead/stuck/RTS), порівняння з попередніми картами (деградація) |
| **Export defect list** | Експорт defect map у `.badpixels` формат (dcraw-сумісний) або FITS для зовнішніх інструментів |

## Design Decisions  {#C_SND_DEC}

### C_SND_DEC_01 — Заміна dual-medianBlur MAD-детектора  {#C_SND_DEC_01}

- **Status:** RESOLVED — варіант **B (float box mean-AD)** реалізовано 2026-06-03 (`noise_detection.py` крок [c]); регресійні тести [tests/test_noise_detection_quality.py]. Перетюнення порогів не знадобилось — float-масштаб повернув `hot/dead_threshold=5` їхній правильний MAD-сенс.
- **Context:** [C_PO] позначив крок [c] (2× `cv2.medianBlur`/канал = 6 медіан/кадр)
  домінантою вартості pre-correction (~24 мс @ 640×480). Бенчмарк
  [tests/benchmark_mad_alternatives.py](../tests/benchmark_mad_alternatives.py)
  виміряв 4 кандидати — таблиця та аналіз у [§3.1.1a](#C_SND_03_01_01a).
- **Виміряні факти:** (1) поточний детектор переоцінює дефекти — 12.5 % флагів,
  precision 0.01 — через **uint8-квантування MAD-масштабу**; (2) «дешевий глобальний
  MAD» (A) виявився **повільнішим** (`np.median` O(n log n)); (3) **B** (float box
  mean-abs-dev) одночасно швидший (1.3×) і ×30 точніший; (4) **морфологія (C)** дає
  найвищу якість (F1 0.95), але повільніша.
- **Рішення:** **B (float box mean-AD)** — реалізовано. Заміряний результат на
  **реальному кадрі камери**: флагованість дефектів **14.4 % → 0.18 %**; на синтетиці з
  реалістичними дефектами (hot~1.0, dead~0.0) recall лишається **1.0** при flagged 0.4 %.
  Виявилось, що мистюнінг порогів був **наслідком** uint8-квантування масштабу, а не
  окремою проблемою — float-масштаб усунув і переоцінку, без зміни порогів.
- **Не обрано C (morphology):** найвища якість на синтетиці, але вимірювання показало, що
  вона **повільніша** (4 morph-проходи/канал) — лишається опцією, якщо B виявиться
  недостатнім на реальних сенсорах.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | Initial version — 5 noise detection/correction methods, per-camera calibration profiles, camera fingerprinting |
| 2026-06-03 | §3.1.1a + DEC_01 — measured benchmark of MAD-detector alternatives ([tests/benchmark_mad_alternatives.py]). Key finding: current detector over-flags (12.5 %, precision 0.01) due to uint8-quantised MAD scale; float box mean-abs-dev (B) is both faster (1.3×) and far more precise; morphology (C) best quality but slower. Proposal only — not implemented (breaks bit-exact, needs threshold re-tune). Cross-ref [C_PO] |
| 2026-06-03 | **DEC_01 RESOLVED — variant B implemented.** `local_mad` now float box mean-AD (`cv2.blur`×0.845), `local_med` stays uint8 median. Real-frame over-flagging **14.4 % → 0.18 %**; synthetic recall stays 1.0 on realistic hot/dead defects. No threshold re-tune needed. §3.1.1 pseudocode + §3.1.1a updated; regression tests [tests/test_noise_detection_quality.py]. Research project — bit-exact not required |
| 2026-05-22 | v1.1 — Adaptive defect map persistence for reuse and degradation analysis. Storage format standards: .badpixels (dcraw-compatible), .npy (NumPy), FITS export, sidecar JSON metadata (EMVA 1288 inspired). Self-healing for transient defects. Export/statistics contracts added |
| 2026-06-01 | Status `draft`→`active` — concept validated through the pipeline gate; SP_SND + PL_SND authored and core implementation landed (phases 1-7 + algorithm restore, committed 2e2d384/bc8f734). Remaining PL_SND phases (calibration UI wiring) are plan-level work, not concept changes |
