# Webcam Image Upscale — Static Scene Super-Resolution  {#C_WUS}

> **Code:** C_WUS
> **Status:** draft
> **Created:** 2026-05-20
> **Updated:** 2026-06-07 (v2.1 — Batch mode removed; sole mode = Video stream)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** high
>
> **Depends on:** none
> **Used by:** [C_PO](./pipeline_optimization.concept.md), [C_CAM](./camera_configurator.concept.md), [C_PCR](./pre_correction.concept.md), [C_MOT](./motion_analysis.concept.md), [C_TAC](./temporal_accumulation.concept.md), [C_DBL](./deblur.concept.md), [C_SUP](./spatial_upscale.concept.md), [C_FFT](./fft_filter.concept.md), [C_AIC](./ai_correction.concept.md)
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

**Режим роботи: один — Video stream:**
- **Video stream** — безперервна обробка відео потоку з камери в реальному часі
  з відображенням покращеного результату (rolling accumulation).

> **Зміна (2026-06-07):** ранній **Batch** режим (обробка фіксованого набору
> кадрів фото/директорії для дослідження та порівняння метрик) був proof-of-concept
> на початку проєкту і **видалений**. Лишився єдиний шлях — обробка живого потоку.
> Спільні етапи [1]–[8], `PipelineConfig`, `PipelineMode`/`PipelineStageFlags`
> збережені (їх використовує stream). Прибрано: `run_pipeline`/`compare_modes`
> (orchestrator), `QualityEvaluator` (метрики порівняння), `accumulate_frames`
> (batch-акумуляція; subpixel-fusion helpers лишились для `ROLLING_SUBPIXEL`),
> `/api/pipeline/run|compare|status`, batch UI. Нижче можуть лишатись історичні
> згадки batch — вони стосуються видаленого режиму.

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
- Video stream режим для обробки в реальному часі (єдиний режим; batch видалено 2026-06-07)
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

Піпелайн складається з 8 послідовних, опціональних етапів обробки.
Детальний опис кожного етапу винесений в окремі концептуальні документи:

| Етап | Код | Назва | Документ |
|------|-----|-------|----------|
| [1] | C_CAM | Адаптивне налаштування камери | [camera_configurator.concept.md](./camera_configurator.concept.md) |
| [2] | C_PCR | Програмна попередня корекція | [pre_correction.concept.md](./pre_correction.concept.md) |
| [3] | C_MOT | Аналіз руху та виділення спільного регіону | [motion_analysis.concept.md](./motion_analysis.concept.md) |
| [4] | C_TAC | Часове накопичення | [temporal_accumulation.concept.md](./temporal_accumulation.concept.md) |
| [5] | C_DBL | Відновлення зображення — DeBlur | [deblur.concept.md](./deblur.concept.md) |
| [6] | C_SUP | Просторовий апскейл | [spatial_upscale.concept.md](./spatial_upscale.concept.md) |
| [7] | C_FFT | FFT-фільтри (пост-апскейл) | [fft_filter.concept.md](./fft_filter.concept.md) |
| [8] | C_AIC | Нейромережева пост-корекція | [ai_correction.concept.md](./ai_correction.concept.md) |

> Також: [C_SND](./sensor_noise_detection.concept.md) — розширення етапу [2]
> для детекції та видалення сенсорного шуму.

**3.1.6. Метрики якості**

| Metric | Type | Measures |
|--------|------|----------|
| **PSNR** | Reference-based | Піксельна точність (дБ) |
| **SSIM** | Reference-based | Структурна схожість |
| **LPIPS** | Reference-based, perceptual | Перцептуальна відстань (нейромережна) |
| **BRISQUE / NIQE** | No-reference | Натуральність зображення (коли ground truth відсутній) |

Для отримання ground truth: знімок високоякісною камерою з тієї ж позиції,
або синтетична деградація (downscale + noise + compression) відомого HR зображення.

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
| 2026-05-22 | v2.0 — Detailed stage descriptions [1]-[8] extracted into separate concept documents (C_CAM, C_PCR, C_MOT, C_TAC, C_DBL, C_SUP, C_FFT, C_AIC). Original sections replaced with reference table. Metrics (3.1.6) and Video Stream Mode (3.1.8) remain inline |
| 2026-06-07 | v2.1 — **Batch mode removed** (was an early proof-of-concept). Sole mode now = Video stream. Code: deleted `pipeline.py` (`run_pipeline`/`compare_modes`), `metrics.py` (`QualityEvaluator`), `accumulate_frames`, `ComparisonReport`/`PrimaryMetric`, `/api/pipeline/run|compare|status`, batch UI + tests. Retained shared: `PipelineConfig`, `PipelineMode`/`PipelineStageFlags`/`resolve_mode_to_stages`, all stage modules, subpixel-fusion helpers (`_fuse_on_hr_grid`). Mode statement (§1.1) + Scope updated; residual inline "batch"/"Compare modes"/metrics mentions are historical (kept for traceability) |
