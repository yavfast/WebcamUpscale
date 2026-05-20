# Webcam Image Upscale — Static Scene Super-Resolution  {#C_WUS}

> **Code:** C_WUS
> **Status:** draft
> **Created:** 2026-05-20
> **Updated:** 2026-05-20 (v1.8 — subpixel fusion variants: Mean/Median/Geometric/Max-of-min/IBP)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** high
>
> **Depends on:** none
> **Used by:** —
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
що використовують статичність сцени, та побудувати прототип піпелайну, який
демонструє найкращу комбінацію методів.

### 1.2. Design Constraints  {#C_WUS_01_02}

| Constraint | Rationale |
|------------|-----------|
| Статична сцена — обов'язкова передумова | Всі методи часового накопичення припускають мінімальний рух у сцені |
| Вхід — реальний потік з камери | Робота з синтетичними даними лише для калібровки, основна оцінка — на реальному вході |
| IP-камера — runtime-джерело | RTSP/HTTP URL може містити credentials, тому вони мають залишатися лише в runtime-конфігурації та не потрапляти у звіти, статус-події чи збережені конфіги без явної дії користувача |
| Дослідницький, не продакшн контекст | Пріоритет — якість результату та розуміння trade-offs, не latency чи throughput |
| Shader backends are optional | FSR/FSRCNNX/VSR-class paths залежать від GPU, renderer та driver capabilities, тому portable fallback залишається обов'язковим |
| Third-party shaders stay external | Проєкт адаптує й порівнює shader backends, але не робить сторонній shader code обов'язковою частиною core algorithm |
| Модульність піпелайну | Кожен етап обробки — незалежний, замінний блок для порівняння альтернатив |
| Кількісна оцінка якості | Кожен підхід оцінюється метриками (PSNR, SSIM, LPIPS), а не лише візуально |

**Scope — що це IS:**
- Дослідження методів підвищення роздільної здатності в умовах статичної сцени
- Побудова модульного прототипу для порівняння підходів
- Порівняння portable shader upscalers та vendor-specific video enhancement backends як допоміжних spatial paths
- Кількісна та візуальна оцінка результатів

**Scope — що це IS NOT:**
- Не система реального часу для продакшн-використання
- Не обробка відео з рухомими об'єктами (motion estimation/compensation)
- Не тренування нових нейромережевих моделей (використовуємо pretrained)
- Не жорстка залежність від vendor-exclusive video enhancement stack або пропрієтарного shader runtime

**Rollback strategy:** дослідницький проєкт без зовнішніх залежностей —
будь-який етап можна відкинути без наслідків для інших систем.

**Reuse Check:** проєкт greenfield, існуючих рішень у кодовій базі немає.

## 2. Domain Model  {#C_WUS_02}

### 2.1. Key Entities  {#C_WUS_02_01}

```
┌──────────────────────────────────────────────────────────────────────────┐
│                          Processing Pipeline                             │
│                                                                          │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐  │
│  │  Frame   │─▶│ Motion   │─▶│ Temporal  │─▶│  Image   │─▶│ Spatial  │  │
│  │  Source  │  │ Analyzer │  │ Accumu-   │  │ Restorer │  │ Upscaler │  │
│  │          │  │          │  │ lator     │  │(DeBlur/  │  │          │  │
│  │          │  │          │  │           │  │ FFT)     │  │          │  │
│  └──────────┘  └──────────┘  └──────────┘  └──────────┘  └──────────┘  │
│       │             │             │             │              │         │
│       ▼             ▼             ▼             ▼              ▼         │
│  Raw frames   STATIC/SHIFTED Accumulated   Restored       Upscaled     │
│  (LR, noisy)  /LOCAL_MOTION  frame (LR,   frame (LR,     frame (HR)   │
│               + ROI/mask     denoised)    sharp, enhanced)             │
└──────────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
                            ┌──────────────┐
                            │   Quality    │
                            │   Evaluator  │
                            └──────────────┘
```

**Entities:**

| Entity | Responsibility |
|--------|---------------|
| **Camera Configurator** | Автоматичне налаштування параметрів камери перед захопленням для оптимальних умов постобробки. Встановлює sharpness, contrast, gain та інші параметри через V4L2/OpenCV API |
| **Frame Source** | Захоплення кадрів з локальної камери, IP-камери (RTSP/HTTP потік) або файлу. Абстрагує джерело вхідних даних |
| **Motion Analyzer** | Аналізує рух між кадрами. У режимі strict — бінарна класифікація static/dynamic. У режимі adaptive — при виявленні глобального зсуву оцінює вектор зміщення та виділяє спільний регіон (overlap ROI) для накопичення; при локальному русі — будує маску статичних пікселів |
| **Temporal Accumulator** | Накопичує інформацію з N кадрів статичної сцени. Може реалізовувати різні стратегії: усереднення, медіану, зважене усереднення, субпіксельну реєстрацію |
| **Image Restorer** | Відновлення різкості та підвищення контрасту зображення перед апскейлом. Включає DeBlur (деконволюція — Wiener, Richardson-Lucy, blind, neural) та FFT-обробку (аналіз спектру, фільтрація частот, PSF estimation) |
| **Spatial Upscaler** | Підвищує роздільну здатність одного зображення. Реалізує конкретний метод SR: інтерполяцію, класичний MFSR, нейромережу або спеціалізований shader backend |
| **Shader Runtime Adapter** | Виконує спеціалізовані GPU shader chains (FSR-class, FSRCNNX-class, Anime4K-like або vendor VSR analogs), керує multi-pass OpenGL GLSL та Vulkan/wgpu offscreen runtimes, compatibility backend'у, scale limits, luma/chroma path та fallback'ами |
| **Quality Evaluator** | Обчислює метрики якості, зберігає результати для порівняння |
| **Pipeline** | Оркестрація: пов'язує етапи в ланцюг, керує конфігурацією |

### 2.2. Data Flows  {#C_WUS_02_02}

**Основний потік (з адаптивним аналізом руху):**

```
Camera ──[frame]──▶ Motion Analyzer
                         │
                ┌────────┼────────────┐
                │        │            │
              STATIC   SHIFTED    LOCAL_MOTION
              (full    (crop ROI,  (build static
               frame)   align)     pixel mask)
                │        │            │
                ▼        ▼            ▼
              Temporal Accumulator
              (full frames / aligned ROIs / masked pixels)
                │
                ▼
        Accumulated Frame or ROI
        (denoised, LR)
                │
                ▼
         Image Restorer
         (DeBlur / FFT)
                │
                ▼
         Restored Frame
         (sharp, enhanced)
                │
                ▼
         Spatial Upscaler
                │
                ▼
          HR Output Image
                │
                ▼
         Quality Evaluator
                │
                ▼
        Metrics + Visual Report
```

**Режими піпелайну для порівняння:**

| Mode | Temporal | Restoration | Spatial | Description |
|------|----------|-------------|---------|-------------|
| **Baseline** | skip (1 кадр) | skip | Bicubic | Контрольний рівень |
| **Shader-only** | skip (1 кадр) | skip | Shader SR | Однокадровий GPU shader baseline (FSR/FSRCNNX/Anime4K-like) |
| **Temporal-only** | N кадрів → accumulation | skip | Bicubic | Виграш від часового накопичення |
| **Neural-only** | skip (1 кадр) | skip | Neural SR | Можливості нейромережі на сирому вході |
| **Temporal+Shader** | N кадрів → accumulation | skip | Shader SR | Накопичення + portable shader upscaling |
| **Hybrid** | N кадрів → accumulation | skip | Neural SR | Накопичення + нейромережний апскейл |
| **MFSR** | N кадрів → subpixel + fusion | skip | — | Класичний мультифреймовий SR |
| **MFSR+Neural** | N кадрів → subpixel | skip | Neural SR | Реєстрація + нейромережа |
| **Deblur+Upscale** | N кадрів → accumulation | DeBlur | Neural SR | Відновлення різкості перед SR |
| **FFT+Upscale** | N кадрів → accumulation | FFT enhance | Neural SR | Частотне підсилення перед SR |
| **Full Restore** | N кадрів → accumulation | DeBlur + FFT | Neural SR | Максимальний відновлювальний піпелайн |

## 3. Mechanisms  {#C_WUS_03}

### 3.1. Core Algorithm  {#C_WUS_03_01}

**3.1.0. Автоматичне налаштування камери (Camera Auto-Configuration)**

Перед початком захоплення піпелайн автоматично налаштовує доступні параметри
камери для оптимальних умов постобробки. Мета — отримати «чистий» вхідний сигнал
з мінімальною апаратною обробкою, щоб алгоритми піпелайну працювали з сирими
даними без подвійної обробки (камера + софт).

Принципи налаштування:
- **Мінімальний hardware sharpening** — камера не повинна додавати штучну різкість,
  бо це створює артефакти, які заважають DeBlur та SR. Sharpness → мінімум.
- **Нейтральний контраст** — стандартний або знижений contrast для збереження
  динамічного діапазону. Підвищення контрасту виконується на етапі FFT.
- **Мінімальний gain** — зменшує електронний шум сенсора. Gain → 0 або мінімум.
- **Збереження оригінальних кольорів** — saturation та hue залишаються за замовчуванням.
- **Роздільна здатність** — вибір мінімальної для дослідження (320×240, 640×480)
  або максимальної (1280×720) залежно від мети експерименту.

Налаштування є опціональним і застосовується лише для live-камери.
Для файлового або директорного джерела — пропускається.

Підтримка параметрів залежить від конкретної камери — конфігуратор опитує
доступні контроли і застосовує лише ті, які підтримуються.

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

**3.1.4. Відновлення зображення — FFT-обробка (Frequency Domain)**

Аналіз у частотній області дає інструменти, які доповнюють просторові методи:

- **Оцінка PSF через FFT** — аналіз спектру зображення дозволяє оцінити характер
  розмиття (радіус, тип — gaussian, motion, defocus). Використовується як вхід
  для Wiener та Richardson-Lucy.
- **Частотна фільтрація для підвищення контрасту** — підсилення високочастотних
  компонент (деталі, краї) та придушення низькочастотного шуму. Методи:
  - High-boost filtering: підсилення частот вище порогу
  - Homomorphic filtering: нормалізація освітлення та підвищення контрасту
  - Band-pass filtering: вибіркове підсилення частотного діапазону деталей
- **Оцінка фокусу (Focus Measure)** — аналіз спектру як метрика різкості:
  відношення енергії високих частот до загальної енергії. Використовується для
  вибору найкращого кадру з буфера або для оцінки ефективності DeBlur.
- **Spectral деконволюція** — ділення спектру зображення на спектр PSF
  (з регуляризацією). Це, по суті, узагальнення Wiener Filter.

Зв'язок між DeBlur та FFT: FFT-аналіз надає оцінку PSF та метрики фокусу,
які використовуються як вхід для деконволюційних алгоритмів. FFT-фільтрація
може застосовуватись як самостійний крок підвищення контрасту або як
пост-обробка після DeBlur.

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
- GPU shader execution backend для offscreen-проходів (OpenGL, Vulkan, libplacebo/mpv-style shader pipeline або еквівалент)
- Optional vendor video enhancement backend для RTX Video Super Resolution-class експериментів
- Third-party shader assets, що постачаються окремо відповідно до власних ліцензій
- Pretrained DeBlur моделі (NAFNet, Restormer — публічно доступні weights)
- FFT-бібліотека для частотного аналізу та фільтрації
- Бібліотека для обчислення метрик якості (PSNR, SSIM, LPIPS)

Концептуальних залежностей на інші внутрішні модулі немає.

### 4.2. API Surface  {#C_WUS_04_02}

Прототип надає:

| Contract | Description |
|----------|-------------|
| **Capture → Accumulate → Restore → Upscale** | Основний піпелайн: від захоплення кадрів через відновлення до HR результату |
| **Compare modes** | Запуск усіх режимів піпелайну, включно з classical, neural та shader-based spatial backends, на одному наборі кадрів з порівнянням метрик |
| **Evaluate** | Обчислення метрик якості для довільного зображення або пари (output, reference) |
| **Configure** | Налаштування параметрів кожного етапу й джерела: локальна камера, IP-камера, файл або директорія; для IP-камери окремо задаються URL потоку, timeout та fps-limit; для shader backend'ів окремо задаються тип backend'у, профіль sharpen/fallback і допустимий scale band |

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
