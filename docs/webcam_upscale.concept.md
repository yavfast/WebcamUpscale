# Webcam Image Upscale — Static Scene Super-Resolution  {#C_WUS}

> **Code:** C_WUS
> **Status:** draft
> **Created:** 2026-05-20
> **Updated:** 2026-05-21 (v1.9 — video stream mode, adaptive camera, software pre-correction, AI correction, optional pipeline stages)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** high
>
> **Depends on:** none
> **Used by:** [C_PO](./pipeline_optimization.concept.md)
> **Spike:** —
> **Specification:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [webcam_upscale.plan.md](./webcam_upscale.plan.md)
>
> Дослідницький проєкт з підвищення роздільної здатності зображень з веб-камер
> та сенсорів з низькою роздільною здатністю. Використовує умову статичності
> сцени для накопичення інформації з множини кадрів та досягнення якості,
> недоступної при обробці одиночного кадру.

## 1. Philosophy  {#C_WUS_01}

### 1.1. Core Principle  {#C_WUS_01_01}

Дешеві веб-камери та IoT-сенсори дають зображення низької роздільної здатності
(320×240 — 1280×720) зі значним шумом та артефактами стиснення. В багатьох
сценаріях (відеоспостереження, моніторинг приміщень, контроль обладнання,
сканування документів з фіксованої камери) сцена залишається переважно
статичною протягом тривалого часу.

**Ключове спостереження:** статична сцена породжує високу часову надлишковість.
Кожен наступний кадр несе ту саму інформацію про сцену, але з різним паттерном
шуму, різним кодуванням та потенційно різним субпіксельним зміщенням. Це дозволяє:

- Зменшити шум шляхом часового усереднення
- Реконструювати деталі вищої роздільної здатності через субпіксельну реєстрацію
- Відновити різкість через деконволюцію (DeBlur) та частотний аналіз (FFT)
- Покращити вхідні дані для нейромережевого апскейлу

Мета проєкту — дослідити та порівняти підходи до підвищення роздільної здатності,
що використовують статичність сцени, та побудувати піпелайн обробки відео потоку,
який демонструє найкращу комбінацію методів.

**Два режими роботи:**
- **Batch** — обробка набору кадрів (фото/директорія) для дослідження та порівняння
- **Video stream** — безперервна обробка відео потоку з камери в реальному часі
  з відображенням покращеного результату

Обидва режими використовують ті самі етапи обробки. Різниця — в оркестрації:
batch обробляє фіксований набір, stream обробляє безперервний потік з
адаптацією до поточних умов.

### 1.2. Design Constraints  {#C_WUS_01_02}

| Constraint | Rationale |
|------------|-----------|
| Статична або повільно змінна сцена — базовий сценарій | Часове накопичення найефективніше при мінімальному русі, але повільна зміна сцени допускається — Motion Analyzer адаптує поведінку (скидання вікна, маскування рухомих областей) |
| Вхід — реальний потік з камери | Робота з синтетичними даними лише для калібровки, основна оцінка — на реальному вході |
| IP-камера — runtime-джерело | RTSP/HTTP URL може містити credentials, тому вони мають залишатися лише в runtime-конфігурації та не потрапляти у звіти, статус-події чи збережені конфіги без явної дії користувача |
| Пріоритет якості над швидкістю | Основна мета — максимальна якість результату. Оптимізація швидкості — засіб, не ціль |
| Кожен етап обробки — опціональний | Користувач вмикає/вимикає етапи та їхні опції через UI. Мінімальний піпелайн — capture → display |
| Адаптивність до умов | Camera auto-config та software pre-correction адаптуються до поточного освітлення та характеристик сцени |
| UI відображає порядок етапів | Панелі налаштувань у UI розташовані у порядку обробки піпелайну, згруповані по етапах |
| Shader backends are optional | FSR/FSRCNNX/VSR-class paths залежать від GPU, renderer та driver capabilities, тому portable fallback залишається обов'язковим |
| Third-party shaders stay external | Проєкт адаптує й порівнює shader backends, але не робить сторонній shader code обов'язковою частиною core algorithm |
| Модульність піпелайну | Кожен етап обробки — незалежний, замінний блок для порівняння альтернатив |
| Кількісна оцінка якості | Кожен підхід оцінюється метриками (PSNR, SSIM, LPIPS), а не лише візуально |

**Scope — що це IS:**
- Обробка відео потоку з камери з підвищенням якості зображення
- Модульний піпелайн з опціональними етапами: camera config → pre-correction → accumulation → deblur → upscale → FFT filters → AI correction
- Адаптивне налаштування камери та software pre-correction під поточні умови
- Batch режим для дослідження та порівняння методів
- Video stream режим для обробки в реальному часі
- Порівняння portable shader upscalers та vendor-specific video enhancement backends як допоміжних spatial paths
- Кількісна та візуальна оцінка результатів

**Scope — що це IS NOT:**
- Не motion estimation/compensation для відстеження рухомих об'єктів (tracking, optical flow). Рухомі об'єкти обробляються через маску: статичні області — накопичення, рухомі — single-frame path
- Не тренування нових нейромережевих моделей (використовуємо pretrained)
- Не жорстка залежність від vendor-exclusive video enhancement stack або пропрієтарного shader runtime
- Не потокове відео через мережу (RTP/RTMP стрімінг) — обробка та відображення локальні

**Rollback strategy:** дослідницький проєкт без зовнішніх залежностей —
будь-який етап можна відкинути без наслідків для інших систем.

**Reuse Check:** проєкт greenfield, існуючих рішень у кодовій базі немає.

## 2. Domain Model  {#C_WUS_02}

### 2.1. Key Entities  {#C_WUS_02_01}

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                    Processing Pipeline (кожен етап опціональний)                 │
│                                                                                 │
│  ┌────────┐  ┌────────┐  ┌────────┐  ┌────────┐  ┌────────┐  ┌────────┐       │
│  │Camera  │  │Software│  │ Motion │  │Temporal│  │ DeBlur │  │Spatial │       │
│  │Config  │─▶│Pre-    │─▶│Analyzer│─▶│Accumu- │─▶│        │─▶│Upscaler│──┐    │
│  │(adapt.)│  │Correct.│  │        │  │lator   │  │        │  │        │  │    │
│  └────────┘  └────────┘  └────────┘  └────────┘  └────────┘  └────────┘  │    │
│  [1]         [2]         [3]         [4]         [5]         [6]         │    │
│                                                                          │    │
│      ┌───────────────────────────────────────────────────────────────────┘    │
│      │                                                                        │
│      ▼                                                                        │
│  ┌────────┐  ┌────────┐  ┌────────────┐                                      │
│  │  FFT   │  │  AI    │  │  Quality   │                                      │
│  │Filters │─▶│Correct.│─▶│  Evaluator │                                      │
│  │        │  │        │  │            │                                      │
│  └────────┘  └────────┘  └────────────┘                                      │
│  [7]         [8]         [metrics]                                            │
└─────────────────────────────────────────────────────────────────────────────────┘
```

**Порядок етапів у UI (відповідає порядку обробки):**

```
┌─ Settings Panel ──────────────────────────┐
│ [1] Camera Config     ▸ auto-exposure,    │
│                         gain, sharpness   │
│ [2] Pre-Correction    ▸ gamma, WB, levels │
│ [3] Motion Analysis   ▸ threshold, method │
│ [4] Accumulation      ▸ strategy, window  │
│ [5] DeBlur            ▸ method, PSF, iter │
│ [6] Upscale           ▸ method, scale     │
│ [7] FFT Filters       ▸ filter type, freq │
│ [8] AI Correction     ▸ model, strength   │
└───────────────────────────────────────────┘
```

**Entities:**

| Entity | Responsibility |
|--------|---------------|
| **[1] Camera Configurator** | Адаптивне налаштування параметрів камери під поточні умови освітлення. Аналізує гістограму та яскравість кадрів, автоматично коригує exposure, gain, sharpness, contrast через V4L2/OpenCV API. Працює безперервно у video stream режимі, одноразово у batch |
| **Frame Source** | Захоплення кадрів з локальної камери, IP-камери (RTSP/HTTP потік) або файлу. Абстрагує джерело вхідних даних |
| **[2] Software Pre-Corrector** | Програмна попередня корекція зображення перед основною обробкою: gamma correction, баланс білого (white balance), корекція рівнів (levels/curves), компенсація експозиції. Мета — нормалізувати вхідний сигнал для оптимальної роботи наступних етапів. Адаптується до характеристик поточного кадру |
| **[3] Motion Analyzer** | Аналізує рух між кадрами. У режимі strict — бінарна класифікація static/dynamic. У режимі adaptive — при виявленні глобального зсуву оцінює вектор зміщення та виділяє спільний регіон (overlap ROI) для накопичення; при локальному русі — будує маску статичних пікселів |
| **[4] Temporal Accumulator** | Накопичує інформацію з N кадрів статичної сцени. Може реалізовувати різні стратегії: усереднення, медіану, зважене усереднення, субпіксельну реєстрацію |
| **[5] DeBlur (Image Restorer)** | Відновлення різкості зображення перед апскейлом. Деконволюція: Wiener, Richardson-Lucy, blind, neural. PSF estimation для визначення характеру розмиття |
| **[6] Spatial Upscaler** | Підвищує роздільну здатність одного зображення. Реалізує конкретний метод SR: інтерполяцію, класичний MFSR, нейромережу або спеціалізований shader backend |
| **[7] FFT Filter** | Частотна фільтрація після апскейлу: high-boost, homomorphic, bandpass filtering. Підсилення деталей та контрасту у частотній області. Окремий етап від DeBlur — працює на апскейленому зображенні |
| **[8] AI Corrector** | Нейромережева пост-корекція результату: усунення артефактів обробки, підвищення перцептуальної якості, деноіз, покращення деталей. Використовує pretrained моделі (GFPGAN-class для облич, general enhancement моделі) |
| **Shader Runtime Adapter** | Виконує спеціалізовані GPU shader chains (FSR-class, FSRCNNX-class, Anime4K-like або vendor VSR analogs), керує multi-pass OpenGL GLSL та Vulkan/wgpu offscreen runtimes, compatibility backend'у, scale limits, luma/chroma path та fallback'ами |
| **Quality Evaluator** | Обчислює метрики якості, зберігає результати для порівняння |
| **Pipeline Orchestrator** | Оркестрація: пов'язує обрані етапи в ланцюг, керує конфігурацією. Підтримує batch та video stream режими. Кожен етап [1]-[8] опціональний та вмикається/вимикається незалежно |

### 2.2. Data Flows  {#C_WUS_02_02}

**Повний потік (кожен етап опціональний, позначений [N]):**

```
Camera / File ──[raw frame]──▶ [1] Camera Configurator (adaptive)
                                    │ auto-exposure, gain, WB per conditions
                                    ▼
                               [2] Software Pre-Corrector
                                    │ gamma, white balance, levels, exposure comp
                                    ▼
                               Corrected Frame (normalized)
                                    │
                                    ▼
                               [3] Motion Analyzer
                                    │
                           ┌────────┼────────────┐
                           │        │            │
                         STATIC   SHIFTED    LOCAL_MOTION
                           │        │            │
                           ▼        ▼            ▼
                       [4] Temporal Accumulator
                           │
                           ▼
                       Accumulated Frame (denoised, LR)
                           │
                           ▼
                       [5] DeBlur
                           │ Wiener / Richardson-Lucy / blind / neural
                           ▼
                       Restored Frame (sharp)
                           │
                           ▼
                       [6] Spatial Upscaler
                           │ bicubic / shader SR / neural SR / MFSR
                           ▼
                       HR Output Image
                           │
                           ▼
                       [7] FFT Filters
                           │ high-boost / homomorphic / bandpass
                           ▼
                       [8] AI Corrector
                           │ neural post-processing
                           ▼
                       Final Output
                           │
                           ▼
                       Quality Evaluator
                           │
                           ▼
                       Metrics + Visual Report
```

**Мінімальний потік (всі етапи вимкнені):**

```
Camera ──[frame]──▶ Display (raw passthrough)
```

**Приклади комбінацій етапів (кожен етап вмикається незалежно):**

| Preset | [1] Cam | [2] Pre | [3] Mot | [4] Acc | [5] DeB | [6] Up | [7] FFT | [8] AI | Description |
|--------|---------|---------|---------|---------|---------|--------|---------|--------|-------------|
| **Raw** | — | — | — | — | — | — | — | — | Passthrough, необроблений кадр |
| **Baseline** | — | — | — | — | — | Bicubic | — | — | Контрольний рівень — лише інтерполяція |
| **Quick enhance** | auto | gamma+WB | — | — | — | Shader | — | — | Швидке покращення одного кадру |
| **Temporal** | auto | gamma+WB | on | Mean W=8 | — | Bicubic | — | — | Часове накопичення, базовий апскейл |
| **Full pipeline** | auto | gamma+WB | on | Subpixel | Wiener | Shader | High-boost | on | Всі етапи увімкнені |
| **AI-focused** | auto | gamma+WB | — | — | — | Neural SR | — | on | Нейромережний шлях без накопичення |

Користувач не обмежений пресетами — комбінує етапи довільно через UI.

## 3. Mechanisms  {#C_WUS_03}

### 3.1. Core Algorithm  {#C_WUS_03_01}

**3.1.0. Адаптивне налаштування камери (Adaptive Camera Configuration)**  {#C_WUS_03_01_00}

Піпелайн автоматично налаштовує параметри камери, адаптуючись до поточних
умов освітлення. Мета — отримати оптимальний вхідний сигнал для подальшої
обробки.

**Фіксовані принципи (не залежать від умов):**
- **Мінімальний hardware sharpening** — камера не повинна додавати штучну різкість,
  бо це створює артефакти, які заважають DeBlur та SR. Sharpness → мінімум.
- **Збереження оригінальних кольорів** — saturation та hue залишаються за замовчуванням.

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

**Режими роботи:**
- **Batch:** одноразовий аналіз перших кадрів, фіксація параметрів.
- **Video stream:** періодична ре-оцінка (кожні N секунд або при детекції
  зміни освітлення >15% по гістограмі). Зміна параметрів — плавна (step-by-step),
  щоб уникнути різких стрибків яскравості.

Налаштування є опціональним (етап [1]) і застосовується лише для live-камери.
Для файлового або директорного джерела — пропускається.

Підтримка параметрів залежить від конкретної камери — конфігуратор опитує
доступні контроли і застосовує лише ті, які підтримуються.

**3.1.0a. Програмна попередня корекція (Software Pre-Correction)**  {#C_WUS_03_01_00a}

Після захоплення кадру (та опціональної hardware auto-config) — програмна
нормалізація зображення для оптимальної роботи наступних етапів. Це окремий
етап [2], незалежний від Camera Configurator.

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

Кожен метод вмикається/вимикається незалежно.

**Зв'язок з наступними етапами:**
- Pre-correction полегшує роботу Accumulator (менше варіації між кадрами)
- Нормалізований вхід покращує точність Motion Analyzer (менше хибних детекцій через зміну освітлення)
- DeBlur та FFT працюють ефективніше на кадрі з правильним тональним розподілом

**3.1.1. Аналіз руху та виділення спільного регіону (Motion-Aware ROI)**

Замість бінарного рішення «статична / нестатична сцена» Motion Analyzer
класифікує тип руху і адаптує поведінку піпелайну:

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

Градація SHIFTED дозволяє використовувати кадри з мікро-зміщеннями, які
раніше відкидались, збільшуючи ефективну кількість кадрів для накопичення.
Для MFSR-режиму ці зміщення є не артефактом, а корисною інформацією —
різниця в субпіксельній позиції дає додаткову просторову інформацію.

Поріг калібрується з урахуванням рівня шуму камери.

**3.1.2. Часове накопичення (Temporal Accumulation)**

Стратегії:
- **Просте усереднення:** pixel-wise mean по N кадрам. Зменшує гаусів шум у √N разів.
- **Медіана:** pixel-wise median. Стійкий до одиничних викидів (hot pixels, рідкісні артефакти).
- **Зважене усереднення:** вага кожного кадру обернено пропорційна його оцінці шуму.
- **Субпіксельна реєстрація:** оцінка зміщення кадрів з субпіксельною точністю
  (phase-correlation) з подальшим розміщенням пікселів на сітці вищої роздільної
  здатності (Lanczos4 інтерполяція). Етап fusion підтримує 5 стратегій злиття
  вирівняних HR кадрів:
  - **Mean** — просте усереднення, добре для шуму, але втрачає темні деталі на світлому фоні через asymmetric clipping
  - **Median** — стійкий до викидів, краще зберігає екстремальні значення
  - **Geometric mean** — логарифмічна шкала, краще зберігає темні деталі
  - **Max-of-min** — максимум з попарних мінімумів, зберігає і темні, і світлі деталі одночасно
  - **IBP (Iterative Back-Projection)** — ітеративно мінімізує помилку реконструкції, найвища якість

**3.1.3. Відновлення зображення — DeBlur (Deconvolution)**

Дешеві камери часто мають неідеальну оптику: невірний фокус, хроматичні аберації,
дифракційне розмиття. Навіть при статичній сцені кадр вже деградований оптичним blur.
Деконволюція дозволяє частково відновити різкість, якщо відомо або оцінено
Point Spread Function (PSF) оптичної системи.

Методи для дослідження:
- **Wiener Filter** — класичний підхід у частотній області. Потребує оцінку PSF
  та відношення сигнал/шум (SNR). Ефективний при відомій PSF, чутливий до шуму.
- **Richardson-Lucy Deconvolution** — ітеративний метод на основі Байєсівського
  підходу. Добре працює з Пуасонівським шумом, потребує PSF та кількість ітерацій.
- **Blind Deconvolution** — одночасна оцінка PSF та відновлення зображення.
  Не потребує апріорної PSF, але обчислювально дорожчий та менш стабільний.
- **Neural Deblur** — pretrained нейромережі (NAFNet, Restormer, DeblurGAN-v2).
  Не потребують явної PSF, навчені на парах blur/sharp зображень.

Важливо: DeBlur найефективніший після часового накопичення — на зображенні
зі зменшеним шумом, бо деконволюція посилює високочастотні компоненти
(включаючи шум).

**Luma-Chroma Separation (v1.7):** Деконволюція та FFT-обробка виконуються
виключно на каналі яскравості (Y) в просторі YCrCb. Хроматичні канали (Cr, Cb)
залишаються незмінними та об'єднуються з відновленим Y назад у RGB. Це усуває
хроматичні артефакти (кольоровий fringing), які виникають при поканальній RGB
деконволюції через різний характер blur у кожному каналі. Аналогічний підхід
застосовується для shader-compatible upscalers (FSR_COMPAT, FSRCNNX_COMPAT,
VSR_COMPAT) — detail boost виконується лише по luma каналу.

**3.1.4. FFT-фільтри — пост-апскейл обробка у частотній області (етап [7])**  {#C_WUS_03_01_04}

FFT-обробка виконується після апскейлу (етап [7]) як окремий опціональний
етап підвищення контрасту та деталізації на HR-зображенні.

Методи фільтрації:
- **High-boost filtering** — підсилення частот вище порогу. Ефективно підкреслює
  краї та дрібні деталі на апскейленому зображенні.
- **Homomorphic filtering** — нормалізація освітлення та підвищення контрасту.
  Розділяє зображення на illumination (НЧ) та reflectance (ВЧ) компоненти.
- **Band-pass filtering** — вибіркове підсилення частотного діапазону деталей.
  Дозволяє точніше контролювати, які масштаби деталей підсилюються.

**Допоміжні FFT-функції для інших етапів:**
- **Оцінка PSF через FFT** — аналіз спектру зображення для визначення характеру
  розмиття. Використовується як вхід для DeBlur (етап [5]), але не є частиною
  етапу [7].
- **Оцінка фокусу (Focus Measure)** — відношення енергії високих частот до
  загальної. Використовується для вибору найкращого кадру або оцінки DeBlur.

**Зв'язок з іншими етапами:**
- PSF estimation та focus measure — сервісні функції для DeBlur [5]
- Частотна фільтрація [7] — самостійний пост-апскейл етап для підвищення
  контрасту та деталізації HR-зображення
- Працює на luma-каналі (Y) для уникнення хроматичних артефактів (v1.7)

**3.1.5. Просторовий апскейл (Spatial Upscaling)**

Методи для порівняння:
- **Bicubic interpolation** — baseline, без навчання
- **FSR-class shader** — швидкий single-frame edge-adaptive upscaler з вбудованим sharpening. Корисний як дешевий GPU baseline або post-accumulation enhancer, але не додає нової часової інформації
- **FSRCNNX / Anime4K-like shader** — важчі single-frame shader pipelines з вищою суб'єктивною якістю, часто орієнтовані на luma plane та фіксований scale factor
- **Real-ESRGAN** — нейромережа, тренована на реальних деградаціях (шум, стиснення, blur)
- **SwinIR / HAT** — transformer-based SR моделі з високою якістю
- **Multi-frame SR (MFSR)** — класичний підхід: shift-and-add або iterative
  back-projection на основі субпіксельних зміщень

Shader-based path є допоміжним, а не альтернативою motion-aware temporal частині.
Він може працювати:
- як single-frame baseline на одному вибраному кадрі
- як fast post-processing поверх accumulated/restored LR зображення
- як optional vendor-specific benchmark path (RTX Video Super Resolution-class)

Практичне трактування:
- **FSR.glsl-подібні шейдери** належать до просторового класу. Вони можуть
  замінити bicubic у single-frame або post-accumulation режимі, але не
  замінюють Motion Analyzer / Temporal Accumulator.
- **FSRCNNX-подібні шейдери** розглядаються як shader-embedded neural upscale:
  якісніші за FSR-class, але жорсткіше прив'язані до render backend, scale band
  і порядку проходів.
- **RTX VSR аналоги** моделюються як opaque optional backend того самого
  Spatial Upscaler stage. Вони корисні для benchmark comparison на підтримуваних
  GPU, але не входять до обов'язкових інваріантів core pipeline.
- **FSR2/FSR3/DLSS-class temporal game upscalers** не вважаються plain-shader
  рішенням для webcam streams, бо покладаються на motion vectors / depth buffers,
  яких камера не надає. Часовий виграш у цьому проєкті має походити з власної
  multi-frame registration, а не з зовнішнього game-style temporal upscaler.

**3.1.6. Метрики якості**

| Metric | Type | Measures |
|--------|------|----------|
| **PSNR** | Reference-based | Піксельна точність (дБ) |
| **SSIM** | Reference-based | Структурна схожість |
| **LPIPS** | Reference-based, perceptual | Перцептуальна відстань (нейромережна) |
| **BRISQUE / NIQE** | No-reference | Натуральність зображення (коли ground truth відсутній) |

Для отримання ground truth: знімок високоякісною камерою з тієї ж позиції,
або синтетична деградація (downscale + noise + compression) відомого HR зображення.

**3.1.7. Нейромережева пост-корекція (AI Correction, етап [8])**  {#C_WUS_03_01_07}

Фінальний опціональний етап обробки — нейромережева корекція результату.
Працює на повністю обробленому HR-зображенні (після усіх попередніх етапів).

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
| **General enhancement** | Real-ESRGAN (без апскейлу, scale=1), BSRGAN | Загальне покращення якості |
| **Denoising** | NAFNet, Restormer | Видалення залишкового шуму |
| **Face restoration** | GFPGAN, CodeFormer | Покращення облич на зображенні |
| **Artifact removal** | Pretrained on compression/processing artifacts | Видалення специфічних артефактів |

**Важливо:** AI Correction використовує pretrained моделі, не тренує нових.
Strength parameter (0.0-1.0) контролює ступінь корекції через blending
з оригіналом: `result = (1 - strength) * input + strength * ai_output`.

**3.1.8. Режим обробки відео потоку (Video Stream Mode)**  {#C_WUS_03_01_08}

Перехід від batch-обробки фіксованого набору кадрів до безперервної обробки
відео потоку з камери.

**Два режими виконання:**

| Aspect | Batch mode | Video stream mode |
|--------|-----------|-------------------|
| Джерело | Файл, директорія, фіксований набір кадрів | Live камера (local / IP) |
| Кількість кадрів | Фіксована (max_frames) | Безперервна |
| Accumulation | Збір N кадрів → обробка всіх | Ковзне вікно W останніх кадрів |
| Camera Config | Одноразовий | Періодична ре-адаптація |
| Pre-Correction | Одноразовий | Per-frame |
| Вивід | Один результат + метрики | Безперервний потік оброблених кадрів |
| Мета | Дослідження якості, порівняння | Перегляд в реальному часі |

**Ковзне вікно для video stream:**

Замість збору N кадрів і подальшої пакетної обробки — підтримується
ковзне вікно розміром W останніх кадрів. При надходженні нового кадру:
1. Додати кадр до вікна, видалити найстаріший
2. Оновити накопичений результат інкрементально
3. Передати оновлений результат далі по піпелайну

Інкрементальні стратегії:
- **EMA (Exponential Moving Average)** — result = α·new + (1-α)·result.
  Найшвидший, не потребує зберігання вікна.
- **Rolling Mean** — running sum, add new, subtract oldest.
  Потребує зберігання одного (найстарішого) кадру.
- **Rolling Weighted** — зважена сума з оновленням ваг.

**Конкурентна модель:**
- Capture thread: безперервне захоплення кадрів у bounded queue
- Processing thread: забирає кадри, проводить через увімкнені етапи
- Output: подвійний буфер (front = для відображення, back = обчислюється)

### 3.2. Edge Cases  {#C_WUS_03_02}

| Scenario | Behaviour |
|----------|-----------|
| Глобальний зсув камери (вібрація) | Motion Analyzer класифікує як SHIFTED, оцінює зміщення, вирізає overlap ROI. Accumulator працює з вирівняними кропами |
| Локальний рух об'єкта у сцені | Motion Analyzer класифікує як LOCAL_MOTION, будує маску статичних пікселів. Accumulator накопичує лише замасковані пікселі |
| Overlap ROI занадто малий після зсуву | Якщо спільний регіон < 50% від вихідного кадру — кадр відкидається (недостатньо overlap для корисного накопичення) |
| Зміна освітлення (повільна) | Зважене усереднення з більшою вагою останніх кадрів; або адаптивний поріг статичності |
| Камера з дуже сильним стисненням (MJPEG low quality) | Артефакти стиснення — окремий виклик; медіана може частково зняти блокові артефакти |
| Камера з фіксованим паттерном шуму (hot pixels) | Медіана ефективно видаляє; або окремий етап калібровки (dark frame subtraction) |
| Недостатня кількість кадрів для накопичення | Graceful degradation — використовуємо стільки кадрів, скільки є; мінімум = 1 (single-frame fallback) |
| Субпіксельне зміщення відсутнє (камера ідеально стабільна) | MFSR не дає виграшу; temporal averaging все ще зменшує шум |
| DeBlur на зашумленому зображенні (без попереднього накопичення) | Деконволюція посилює шум — результат може бути гіршим за вхід. Рекомендується: спершу accumulation, потім deblur |
| Різка зміна освітлення під час video stream | Camera Configurator та Pre-Corrector адаптуються. Accumulator скидає вікно при детекції зміни >15% по гістограмі |
| AI Correction погіршує якість (hallucinations) | Strength parameter дозволяє зменшити вплив. При strength=0 — bypass. UI показує side-by-side порівняння |
| Pre-Correction overcorrects (пересвітлення після gamma) | Кожен метод pre-correction має ліміти та auto-detection. Якщо histogram clipping > 5% — зменшити корекцію |
| Video stream з камерою < 15 fps | Працювати на фактичному fps камери. Діагностичне повідомлення в UI |
| Всі етапи вимкнені (Raw passthrough) | Кадр з камери відображається без обробки. Quality Evaluator показує baseline метрики |
| Зміна набору увімкнених етапів під час video stream | Перебудова ланцюга обробки на льоту. Скидання accumulation window. Попередній кадр залишається на дисплеї під час ре-ініціалізації |
| Невірна оцінка PSF | Wiener/RL з неправильною PSF створює артефакти (ringing). Blind deconvolution або neural deblur як fallback |
| Зображення вже в фокусі (немає blur) | FFT focus measure показує високу різкість → DeBlur пропускається (no-op). Уникаємо over-sharpening |
| Сильне стиснення деградує частотний спектр | FFT-аналіз бачить артефакти стиснення як фальшиві високочастотні компоненти. Потребує попередньої фільтрації або обережного порогу |
| GPU shader backend unavailable або несумісний з renderer | Pipeline повертається до bicubic або model-based upscaler; shader mode не блокує виконання |
| Shader має вбудований sharpen після DeBlur/FFT | Застосовується lower-sharpness profile або вимикається додатковий sharpen, щоб уникнути halos та over-sharpening |
| Shader обмежений x2/luma-only path | Пайплайн використовує shader тільки в підтримуваному scale band, а chroma / решту масштабу делегує стандартному scaler |
| Vendor VSR backend відсутній поза підтримуваним GPU/driver stack | Розглядається як optional benchmark path; відсутність підтримки не змінює core pipeline |

## 4. Integration Points  {#C_WUS_04}

### 4.1. Dependencies  {#C_WUS_04_01}

Зовнішні:
- Бібліотека комп'ютерного зору для захоплення кадрів та базових операцій
- V4L2 API (Linux) для низькорівневого налаштування параметрів камери
- Pretrained SR моделі (Real-ESRGAN, SwinIR, HAT — публічно доступні weights)
- Pretrained AI correction моделі (GFPGAN, CodeFormer, NAFNet — публічно доступні weights)
- GPU shader execution backend для offscreen-проходів (OpenGL, Vulkan, libplacebo/mpv-style shader pipeline або еквівалент)
- Optional vendor video enhancement backend для RTX Video Super Resolution-class експериментів
- Third-party shader assets, що постачаються окремо відповідно до власних ліцензій
- Pretrained DeBlur моделі (NAFNet, Restormer — публічно доступні weights)
- FFT-бібліотека для частотного аналізу та фільтрації
- Бібліотека для обчислення метрик якості (PSNR, SSIM, LPIPS)

Внутрішні:
- [C_PO](./pipeline_optimization.concept.md) — GPU-оптимізація обчислень піпелайну (окремий концепт)

### 4.2. API Surface  {#C_WUS_04_02}

Прототип надає:

| Contract | Description |
|----------|-------------|
| **Run pipeline (batch)** | Запуск піпелайну на фіксованому наборі кадрів з обраними етапами [1]-[8]. Результат: оброблене зображення + метрики |
| **Start/Stop stream** | Запуск/зупинка video stream режиму з безперервною обробкою та відображенням |
| **Get frame** | Неблокуюче отримання поточного обробленого кадру (для video stream) |
| **Configure stage** | Увімкнення/вимкнення та налаштування параметрів кожного етапу [1]-[8] незалежно. Зміна на льоту у video stream |
| **Configure source** | Налаштування джерела: локальна камера, IP-камера, файл або директорія; для IP-камери — URL, timeout, fps-limit |
| **Compare modes** | Запуск піпелайну з різними комбінаціями етапів на одному наборі кадрів з порівнянням метрик |
| **Evaluate** | Обчислення метрик якості для довільного зображення або пари (output, reference) |
| **Get pipeline stats** | Діагностика: фактичний fps, час кожного етапу, розмір accumulation window, GPU utilization |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-20 | Initial version — research concept for static-scene webcam upscaling |
| 2026-05-20 | v1.1 — Added Image Restorer entity (DeBlur + FFT): Wiener, Richardson-Lucy, blind deconvolution, neural deblur, FFT-based PSF estimation, frequency filtering, focus measure. 3 new pipeline modes (Deblur+Upscale, FFT+Upscale, Full Restore) |
| 2026-05-20 | v1.2 — Added Camera Configurator entity and mechanism 3.1.0 (auto-configuration of camera parameters for optimal post-processing: min sharpness, min gain, neutral contrast). V4L2 dependency added |
| 2026-05-20 | v1.3 — Motion Detector → Motion Analyzer: tri-state classification (STATIC/SHIFTED/LOCAL_MOTION). SHIFTED: displacement estimation + overlap ROI extraction. LOCAL_MOTION: static pixel mask. Updated data flow diagram and edge cases |
| 2026-05-20 | v1.4 — Frame Source: added IP camera support (RTSP/HTTP streams) alongside local camera |
| 2026-05-20 | v1.5 — Clarified IP camera operational model: stream credentials stay runtime-only, Configure contract now explicitly covers manual browser/API entry of IP camera URL, timeout, and fps limit |
| 2026-05-20 | v1.6 — Added specialized shader upscaling track: FSR-class and FSRCNNX-class shaders as optional spatial backends, RTX VSR-class systems as optional vendor-specific benchmark path, and explicit exclusion of game-style temporal upscalers from the webcam concept |
| 2026-05-20 | v1.7 — Luma-chroma separation: restoration (DeBlur, FFT) and shader-compat upscalers (FSR/FSRCNNX/VSR) now operate on Y channel only, preserving chroma intact to eliminate chromatic artifacts |
| 2026-05-20 | v1.8 — Subpixel fusion variants: 5 strategies (Mean, Median, Geometric, Max-of-min, IBP) for HR grid fusion. Lanczos4 interpolation, pre-clip per frame, BORDER_REPLICATE |
| 2026-05-21 | v1.9 — Video stream mode: two execution modes (batch + video stream). Adaptive Camera Configuration: auto-adjust exposure/gain/contrast per lighting conditions. Software Pre-Correction stage [2]: gamma, white balance, levels, exposure compensation. AI Correction stage [8]: neural post-processing (GFPGAN, NAFNet, etc.). FFT Filters [7] separated as post-upscale stage. All 8 pipeline stages optional and independently configurable. UI layout mirrors pipeline stage order. Pipeline modes table replaced with flexible preset system |
