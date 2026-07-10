# Pipeline Processing Optimization  {#C_PO}

> **Code:** C_PO
> **Status:** draft
> **Created:** 2026-05-21
> **Updated:** 2026-06-10
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** high
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** —
> **Spike:** —
> **Specification:** [SP_PO](./pipeline_optimization.sp.md) (draft — covers Levels 0–2)
> **Plan:** [PL_PO](./pipeline_optimization.plan.md) (in-progress — L0+L0.5 done, L1 Phase 5 in verify, L2 backlog)
>
> Оптимізація обчислювального піпелайну [C_WUS] з метою підвищення якості
> результату та скорочення часу обробки. Три напрямки: перенос важких
> обчислень з CPU на GPU шейдери, мінімізація операцій копіювання даних
> між CPU та GPU, запозичення архітектурних рішень з mpv/libplacebo
> для ефективного управління GPU-ресурсами.

## 1. Philosophy  {#C_PO_01}

### 1.1. Core Principle  {#C_PO_01_01}

Піпелайн [C_WUS] реалізований переважно на CPU через інтерпретовану мову
та бібліотеки загального призначення. Профіль обчислювального навантаження
показує чіткі вузькі місця:

| Stage | Домінуюча операція | Складність | Поточний стан |
|-------|--------------------|-----------|---------------|
| **Restoration (Wiener)** | FFT2/IFFT2 на канал + element-wise filter | O(W×H×log(W×H)) × каналів | ✅ Level 0: `cv2.dft` + кешований packed-filter H |
| **Restoration (Richardson-Lucy)** | 2 FFT-згортки × ітерація × канал | O(iter × W×H×log(W×H)), iter — adaptive auto-stop ([C_DBL](./deblur.concept.md)) | ✅ Level 0: `scipy.fft` (pocketfft) + кешовані спектри ядер |
| **Accumulation (IBP)** | N×warpAffine × 5 ітерацій | O(5 × N × output_pixels) | CPU, cv2.warpAffine — pending L1/L2 |
| **Accumulation (subpixel align)** | warpAffine + Lanczos4 per frame | O(N × output_pixels) | CPU, cv2.warpAffine/resize — pending L1/L2 |
| **Accumulation (max-of-min fusion)** | Попарні мінімуми O(n²) | O(n² × pixels) | CPU, numpy loops — pending L1/L2 |
| **Motion (phase correlation)** | FFT cross-correlation | O(W×H×log(W×H)) | CPU, cv2.phaseCorrelate — pending L1/L2 |
| **Pre-correction (MAD hot/dead)** | `cv2.medianBlur` + `cv2.blur` (scale) | O(W×H)/канал | ✅ алгоритм оптимізовано ([C_SND_DEC_01](./sensor_noise_detection.concept.md#C_SND_DEC_01)): float box mean-AD замість 2-ї uint8-медіани — over-flag 14.4%→0.18%, трохи швидше. Наступний важіль для стріму: throttle детекції раз на N кадрів (статичні дефекти) |
| **Shader runtime** | Bilateral filter, YCrCb conversion | O(pixels × filter²) | CPU fallback, cv2 — pending L2 |

**Ключове спостереження:** найважчі операції — FFT, згортки, афінні
трансформації, попіксельна арифметика — є масивно паралельними та ідеально
підходять для GPU. Перенос на GPU дає виграш 10-100× на цих операціях.

Другий клас втрат — зайві копіювання даних. Поточний потік даних:

```
Camera → CPU (numpy BGR) → RGB conversion (CPU) → float32 (CPU)
  → GPU texture upload → Shader processing → GPU readback (CPU)
    → numpy operations (CPU) → GPU upload → next shader stage → ...
```

Кожен етап піпелайну виконує цикл «upload → process → readback», навіть
коли наступний етап теж потребує GPU. Це «пінг-понг» між CPU і GPU,
де час трансферу часто перевищує час обчислень.

**Мета C_PO:** усунути обидва класи втрат. Оптимізація розгортається **рівнями**
(0 → 0.5 → 1 → 2) зі зростанням зусиль та виграшу — кожен наступний будується на
попередньому:

**Рівень 0 — CPU-side алгоритмічна оптимізація:** усунення зайвої роботи в
межах CPU, без GPU. Вибір швидшого FFT-бекенду (`cv2.dft` / pocketfft замість
`numpy.fft`), кешування інваріантних до контенту спектрів (Wiener-фільтр H,
спектри ядер Richardson-Lucy), уникнення повторних трансформацій незмінних
даних. Виграш ~2× на стадії deblur (720p) при ~5% зусиль, поведінка незмінна
(тести: ≤1e-4 від еталона). Дешева база, на якій будуються GPU-рівні.

**Рівень 0.5 — CPU-паралелізм (thread-level data parallelism):** використати
всі ядра CPU, доки обчислення лишається на CPU. Застосовується **вибірково — лише
там, де приносить виграш**, бо ефективність залежить від локальності операції:

- **Локальні операції** (Gaussian/bilateral, median hot/dead, banding, sharpen,
  per-iteration згортка Richardson-Lucy із support = розмір PSF) — тайляться на
  блоки з halo (перекриттям) = радіус фільтра. Embarrassingly parallel; склейка
  без шва. Працює через пул потоків, бо numpy/cv2/scipy відпускають GIL у C-коді.
- **Глобальні операції** (сам FFT, Wiener-деконволюція — глобальне ділення в
  частотній області) **не тайляться** наївно: FFT блоку ≠ блок FFT кадру, а
  деконволюція має фактично необмежений spatial support → шви на межах. Замість
  тайлення — паралелізм **по каналах** (R/G/B обробляються незалежно) та **по
  кадрах** (у batch-режимі кадри незалежні), плюс уже багатопотоковий FFT-бекенд
  (pocketfft / `cv2.dft`).

Найдешевша зернистість — channel-level і frame-level (halo не потрібен зовсім).
Виграш до ~(кількість ядер)×, але обмежений двома чинниками (див. §3.1.6):
oversubscription, коли верхній пул потоків і внутрішній паралелізм FFT конкурують
за ядра; та memory-bound характер багатьох стадій. Кросплатформений, без GPU/драйверів.

**Рівень 1 — OpenCV UMat (OpenCL):** мінімальні зміни коду. Заміна
`numpy.ndarray` на `cv2.UMat` в hot path. OpenCV автоматично виконує
операції на GPU через OpenCL (будь-який вендор: NVIDIA, AMD, Intel).
Більшість використовуваних операцій (`resize`, `warpAffine`,
`phaseCorrelate`, `GaussianBlur`, `bilateralFilter`, `dft`) мають
OpenCL-прискорені реалізації. Виграш ~70% при ~10% зусиль.

**Рівень 2 — GPU-resident pipeline (одна OpenCL/UMat-зона):** вся
по-піксельна обробка стадій [2]–[8] live-стріму виконується в одній
резидентній OpenCL/UMat-зоні ([PL_PO_DEC_03](./pipeline_optimization.plan.md#PL_PO_DEC_03)):
**1 upload після CPU-прелюдії → весь ланцюг на UMat → 1 readback (uint8)**
перед JPEG-енкодом. Підстава — spike [gpu_fft.spike.md](./gpu_fft.spike.md):
з Python нема zero-copy інтеропу OpenCL↔GL/Vulkan, тож резидентність можлива
лише в межах одного GPU API; cv2 T-API покриває весь словник операцій (dft,
warp, resize, LUT, арифметика). Shader-методи апскейлу (FSR/FSRCNNX) лишаються
як свідомий opt-out з резидентності (межа зон видима в timing-звіті).
На CPU залишаються архітектурні межі, не борг: захоплення (V4L2), оцінка
параметрів на субсемплах, вибіркова заміна дефектів за кешованими координатами,
decision-логіка/StreamSceneState (скаляри), JPEG-енкод і API. Виграш ~95%
при ~80% зусиль.

**Поточний стан реалізації:**

| Level | Scope | Status |
|-------|-------|--------|
| **Level 0** | CPU FFT-бекенд + кеш спектрів (Wiener, Richardson-Lucy, `measure_focus`) у `restoration.py` | ✅ landed (9fd508a; продовження: to_uint8 single-pass, param subsample, MAD float fix — c627542) |
| **Level 0.5** | CPU thread-паралелізм — channel/frame/tile, вибірково там, де приносить виграш | ✅ landed (PL_PO Phases 1–4, 75660bc/03b7451) — accumulation TILE + debanding channel-parallel; restoration/motion лишені серійними (виміряно low-benefit) |
| **Level 1** | OpenCV UMat/OpenCL у hot path (resize, warpAffine, dft, фільтри) | 🔄 in verify (PL_PO Phase 5a/5b, 63c3767/c627542) — UMat у UPSCALE/ACCUMULATION/Wiener, batch+stream; UMAT≡CPU 1.3e-6; на малих кадрах transfer-bound (повільніше за CPU — виграш чекає residency L2) |
| **Level 2** | GPU-resident pipeline (одна OpenCL/UMat-зона, персистентний GPU-стан, single readback) | 🔄 in progress (PL_PO Phase 6, sub-phases 6.0–6i; [SP_PO_DEC_05](./pipeline_optimization.sp.md#SP_PO_DEC_05)=B + PL_PO_DEC_03/04/05 resolved 2026-06-10) |

Рівні 0–0.5 впроваджені; Level 1 (UMat) впроваджено в batch і stream, але на
кадрах ≤1080p він transfer-bound — підтверджує, що справжній GPU-виграш вимагає
резидентності даних (Level 2). Концепт лишається `draft` до завершення verify L1.

**Ортогональна вісь — Incremental (dirty-region) processing.** Рівні 0–2 пришвидшують
*однакову* повнокадрову роботу. Незалежна від них вісь зменшує *обсяг* роботи: у
стрім-режимі сусідні кадри статичної сцени майже не відрізняються, тож **локальні**
стадії можна перераховувати лише на змінених блоках, а для незмінних блоків — брати
кешований результат попереднього кадру. Джерело "dirtiness" уже існує — блокова маска
`BlockMotionDetector` ([C_MOT]); ця вісь **перевикористовує** її, не дублює. Деталі та
обмеження — §3.1.7; рішення про межі scope — DEC_02.

| Axis | Optimization | Status |
|------|--------------|--------|
| **Incremental** | Per-block dirty-skip + result-cache для локальних стадій стрім-режиму (reuse `BlockMotionDetector` mask) — §3.1.7 | ⏳ proposed (not started) |
| **Stage-pipelining** | Перекриття стадій між кадрами у `_processing_loop` (throughput → `1/max(stage)`) — §3.1.8 | ⏳ proposed ([DEC_03](#C_PO_DEC_03) open) |
| **Param-reuse** | Темпоральне перевикористання обчислених *параметрів* (defect mask, banding, tone-curve, PSF) + вибіркове застосування — §3.1.10 | 🔄 first increment landed 2026-06-10 (defect throttle + selective replacement + banding cache + opt-in param EMA; виміряно: noise-стадія 32.7→8.0 мс @640×480, 272→72 мс @1080p). PSF/LUT-кеші — наступні |
| **Scene-state** | Спільні rolling-характеристики потоку (noise σ, focus, motion ratio, luma) як вхід складних стадій + сигнал інвалідації — §3.1.11 | 🔄 minimal hub landed 2026-06-10 (`scene_state.py`; споживач №1 — інвалідація кешів; експорт у /api/stream/stats). SNR/PSF/AI-споживачі — наступні |

### 1.2. Design Constraints  {#C_PO_01_02}

| Constraint | Rationale |
|------------|-----------|
| Якість результату — первинна мета | Оптимізація не має погіршувати якість. Числова точність GPU-реалізацій має бути еквівалентною CPU-версіям (допуск ≤ 1 LSB для 8-bit, ≤ 1e-4 для float32) |
| Алгоритми з C_WUS незмінні | C_PO оптимізує реалізацію, не змінює алгоритмічну суть. Той самий вхід має давати еквівалентний результат |
| CPU fallback обов'язковий | Кожна GPU-оптимізація має CPU-альтернативу. Система працює без GPU, лише повільніше |
| Інкрементальне впровадження | Кожна оптимізація незалежна — можна впровадити одну стадію без решти |
| Одна GPU-API-зона на резидентний ланцюг | З Python нема zero-copy інтеропу OpenCL↔GL/Vulkan (spike gpu_fft) — резидентна зона живе на cv2 T-API/UMat (OpenCL). Shader runtime (OpenGL/Vulkan) лишається для FSR/FSRCNNX-апскейлу як свідомий opt-out з резидентності ([PL_PO_DEC_03](./pipeline_optimization.plan.md#PL_PO_DEC_03)) |
| libplacebo — джерело архітектурних рішень | Запозичуємо патерни управління ресурсами (персистентні буфери, кеш по shape, мінімум синхронізацій), не створюємо залежність від libplacebo як бібліотеки |

**Scope — що це IS:**
- Алгоритмічна оптимізація CPU-реалізацій без зміни результату (Level 0)
- CPU thread-паралелізм (channel/frame/tile) там, де приносить виграш (Level 0.5)
- Incremental (dirty-region) processing — перерахунок лише змінених блоків + result-cache для локальних стадій стрім-режиму (ортогональна вісь, reuse [C_MOT] block mask)
- Темпоральне перевикористання обчислених параметрів (defect mask, banding offsets, tone-curve, PSF) з вибірковим застосуванням та політикою інвалідації (вісь Param-reuse, §3.1.10)
- Спільний об'єкт характеристик потоку (StreamSceneState) як вхід для складних стадій (deblur SNR/PSF, FFT, AI-гейтинг) та сигнал інвалідації кешів (вісь Scene-state, §3.1.11)
- Перенос по-піксельної обробки стадій [2]–[8] в одну резидентну OpenCL/UMat-зону (Level 2)
- Оптимізація шляху даних: мінімізація CPU↔GPU трансферів (ціль Level 2: 1 upload + 1 readback на кадр)
- Архітектурні патерни з mpv/libplacebo для управління GPU-ресурсами
- Кількісне порівняння продуктивності до/після кожної оптимізації

**Scope — що це IS NOT:**
- Не зміна алгоритмів обробки (вони визначені в C_WUS)
- Не залежність від libplacebo як runtime-бібліотеки (лише запозичення ідей)
- Не language-level CPU-переписування (Cython, Numba, SIMD-інтринсики) — паралелізм
  Level 0.5 досягається лише розподілом даних між потоками поверх існуючих numpy/cv2/scipy
- Не прив'язка до vendor-specific GPU API (CUDA, ROCm) — використовуємо кросс-вендорні рішення

**Rollback strategy:** кожна оптимізація — окремий шлях виконання з
прапорцем вибору. CPU fallback завжди доступний. Видалення будь-якої
GPU-оптимізації повертає стадію на CPU-реалізацію без впливу на інші.

**Reuse Check:** C_WUS має shader_runtime з підтримкою OpenGL GLSL та
Vulkan WGPU для стадії апскейлу (3 проходи: denoise → upscale → sharpen) —
він зберігається як opt-out-шлях для FSR/FSRCNNX. Резидентна зона Level 2
**перевикористовує** UMat-машинерію Phase 5b (`umat_ops.StageOps`/`UMatOps`,
`acceleration.resolve_acceleration_plan`) та StreamSceneState (Phase 7) як
сигнал інвалідації персистентного GPU-стану — нових ресурс-менеджерів
не створюється.

## 2. Domain Model  {#C_PO_02}

### 2.1. Key Entities  {#C_PO_02_01}

```
┌────────────────────────────────────────────────────────────────────────┐
│              GPU-Resident Zone (OpenCL/UMat, cv2 T-API)               │
│                                                                        │
│  ┌────────────┐   ┌────────────┐   ┌────────────┐   ┌────────────┐   │
│  │ Resident   │   │ Persistent │   │ Smooth-Crop│   │ Startup    │   │
│  │ Chain      │   │ GPU State  │   │ Guard      │   │ Self-Test  │   │
│  │ Executor   │   │            │   │            │   │            │   │
│  └─────┬──────┘   └─────┬──────┘   └─────┬──────┘   └─────┬──────┘   │
│        │                │                │                │           │
│        ▼                ▼                ▼                ▼           │
│  1 upload →        Калібрування,   2/3/5-smooth     Одноразовий      │
│  ланцюг [2]–[8]    акумулятори,    crop на вході    OpenCL dft       │
│  на UMat →         спектри, маски  FFT-стадій       roundtrip +      │
│  1 readback        (життя=стрім)   (ніколи silent   прогрів кернелів │
│  (uint8)                           CPU fallback)    per resolution    │
└────────────────────────────────────────────────────────────────────────┘
```

**Entities:**

| Entity | Responsibility |
|--------|---------------|
| **Resident Chain Executor** | Оркестрація стадій [2]–[8] на UMat без проміжних readback: один `to_device` після CPU-прелюдії, ланцюг через `umat_ops`, `convertTo` uint8 на GPU, один `to_host` перед JPEG. Будь-який `cv2.error` у ланцюгу → CPU-кадр через `run_with_cpu_fallback` (деградація, не збій). Чесна per-stage атрибуція compute/transfer у timing-звіті |
| **Persistent GPU State** | Іменовані UMat-буфери з життям = стрім: калібрувальні масиви (dark/flat/banding-матриця), акумулятори (Y/Cr/Cb, running-sum), кешовані спектри ядер та радіальні маски (ключ — shape+params, правило `hotpath-shape-derived-cache`), кільцевий буфер вікна кадрів. Інвалідація — через StreamSceneState `scene_change` / зміну shape / config-version (Phase 7 hub); межа — `vram_budget_mb` з деградацією на UMAT/CPU. Аналог FBO pool з libplacebo, але без окремого менеджера — словник за іменем слота |
| **Smooth-Crop Guard** | На вході FFT-стадій обидва розміри мають бути 2/3/5-smooth — інакше OpenCL dft мовчки падає на CPU (~40×, виміряно). Guard відрізає кадр до `getOptimalDFTSize`-floor (рішення розробника 2026-06-10: crop, не pad); ніколи не допускає silent fallback |
| **Startup Self-Test** | Одноразовий на старт стріму + на зміну роздільності: upload → dft → mulSpectrums → idft → readback, порівняння з CPU-еталоном (≤1e-3) + прогрів OpenCL-кернелів (перша компіляція — кілька мс). Провал → RESIDENT недоступний, clamp до UMAT/CPU |

### 2.2. Data Flows  {#C_PO_02_02}

**Поточний потік (з CPU↔GPU пінг-понгом):**

```
Camera ──▶ [CPU] BGR→RGB→float32
              │
              ▼
         [CPU] Motion Analysis (numpy, cv2.phaseCorrelate)
              │
              ▼
         [CPU] Accumulation (numpy stack, warpAffine, fusion)
              │
              ▼
         [CPU→GPU] Upload accumulated frame
              │
              ▼
         [GPU] Shader upscale (denoise→upscale→sharpen)
              │
              ▼
         [GPU→CPU] Readback result
              │
              ▼
         [CPU] Quality metrics, save
```

**Оптимізований потік (GPU-resident data path, одна OpenCL/UMat-зона):**

```
CPU:  capture → bgr_to_rgb → to_float32
      → noise: selective defect replace (cached coords) + MAD-детекція (лише на throttle-кадрах)
      → param estimation на subsample (WB/tone/levels) → LUT-білд (256-entry)
UPLOAD (1×, float32)
GPU:  [2] dark-subtract → flat-divide → banding-subtract (кешовані UMat-калібрування)
      → WB multiply → exposure+tone via cv2.LUT(uint8-домен) → levels affine
      [3] motion: cvtColor+resize (downscale на GPU) → малий readback → CPU block-логіка → upload маски
      [4] accumulation: YCrCb cvtColor → EMA addWeighted на персистентних UMat → masked copyTo
      [5] deblur: Wiener dft→mulSpectrums→idft / R-L резидентні ітерації
      [6] upscale: resize INTER_CUBIC/LANCZOS4 + GaussianBlur detail-blend
      [7] fft_filter: dft → mulSpectrums(кешована радіальна маска-UMat) → idft; log/exp через cv2.log/cv2.exp
      [8] ai_correction stubs: bilateralFilter / addWeighted
      → convertTo uint8 (на GPU — readback у 4 рази менший)
READBACK (1×, uint8) → JPEG encode → клієнти
```

**Виграш:** замість N upload + N readback операцій на піпелайн (де N —
кількість стадій з GPU-частиною) — один upload на вході, один readback
на виході. Всі проміжні результати залишаються на GPU як UMat;
персистентний стан (калібрування, акумулятори, спектри) живе на GPU
між кадрами. Винятки з резидентності — малий motion-readback ([3],
фаза-перевірка PL_PO 6g) і свідомий opt-out на shader-апскейл
([PL_PO_DEC_03](./pipeline_optimization.plan.md#PL_PO_DEC_03)).

## 3. Mechanisms  {#C_PO_03}

### 3.1. Core Algorithm  {#C_PO_03_01}

**3.1.1. GPU-обчислення для стадії Restoration (FFT)**  {#C_PO_03_01_01}

Restoration — найважча стадія піпелайну. Wiener filter потребує 9 операцій
FFT/IFFT, Richardson-Lucy — до 500 ітерацій з FFT-згорткою кожна.

Стратегія GPU-реалізації:

```
         Input texture (accumulated, GPU-resident)
                    │
                    ▼
            [Compute shader] FFT2
            (Stockham / Cooley-Tukey по рядках, потім по стовпцях)
                    │
                    ▼
            Frequency-domain texture (complex float32)
                    │
         ┌──────────┴──────────┐
         ▼                     ▼
    Wiener path           Richardson-Lucy path
    [Compute shader]      [Loop on GPU]
    H* / (|H|² + 1/SNR)   for i in iterations:
    element-wise             conv = FFT_convolve(estimate, PSF)
    division                 ratio = observed / conv
                             correction = FFT_convolve(ratio, PSF_mirror)
                             estimate *= correction
         │                     │
         └──────────┬──────────┘
                    ▼
            [Compute shader] IFFT2
                    │
                    ▼
            Restored texture (spatial domain, GPU-resident)
```

FFT на GPU реалізується через послідовність compute shader dispatch:
кожен прохід — одна butterfly стадія алгоритму Stockham. Для зображення
W×H потрібно log2(W) + log2(H) dispatch-ів. Проміжні дані залишаються
в GPU storage buffers.

Альтернативний підхід: якщо GPU API надає вбудовану FFT (наприклад,
через розширення або бібліотеку), використовувати її замість ручної
реалізації.

**Luma-only обробка** (C_WUS_03_01 — luma-chroma separation):
restoration виконується лише на Y-каналі. На GPU це ефективно: один
compute shader витягує Y з GPU-текстури, обробляє, записує назад.
Cr, Cb канали залишаються незмінними в тій самій текстурі.

**3.1.2. GPU-обчислення для стадії Accumulation**  {#C_PO_03_01_02}

Найважчі операції accumulation:

**a) Субпіксельне вирівнювання (align on HR grid):**

Поточна реалізація: cv2.resize(Lanczos4) + cv2.warpAffine per frame.
На GPU: текстурне семплювання з апаратною білінійною інтерполяцією
(або custom Lanczos4 в fragment shader) + матрична трансформація через
vertex/compute shader. Апаратне текстурне семплювання — одна з найбільш
оптимізованих операцій на GPU.

```
Frame texture ──▶ [Fragment shader]
                   uniform mat3 warp_matrix;
                   uniform sampler2D frame;
                   // GPU hardware interpolation при texture sample
                   // з трансформованими координатами
                   ──▶ Aligned HR texture (GPU-resident)
```

**b) IBP (Iterative Back-Projection):**

Поточна реалізація: 5 ітерацій × N кадрів × 2 warpAffine на ітерацію.
На GPU: кожна ітерація — один dispatch compute shader, який обробляє
всі пікселі паралельно. warpAffine замінюється текстурним семплюванням
з матрицею трансформації.

```
for iteration in 1..5:
    [Compute shader] Forward project estimate → simulated LR frames
    [Compute shader] Compute residuals (observed - simulated)
    [Compute shader] Back-project residuals → HR correction
    [Compute shader] Update estimate += correction / N
```

Всі проміжні текстури (estimate, simulated, correction) — в Texture Pool,
GPU-resident.

**c) Fusion strategies (mean, median, geometric, max-of-min):**

| Strategy | GPU implementation |
|----------|-------------------|
| Mean | Compute shader: running sum texture, divide by count |
| Median | Compute shader: sort N values per pixel (bitonic sort для N≤16) |
| Geometric | Compute shader: running log-sum, exp at output |
| Max-of-min | Compute shader: N*(N-1)/2 pairwise min, then max (vectorized) |

Max-of-min на GPU особливо виграє: замість O(n²) послідовних операцій —
масивно паралельне порівняння за один dispatch.

**3.1.3. GPU-обчислення для стадії Motion Analysis**  {#C_PO_03_01_03}

Phase correlation через GPU FFT:

```
Frame A texture, Frame B texture
         │              │
         ▼              ▼
    [Compute] Grayscale conversion (single channel extract)
         │              │
         ▼              ▼
    [Compute] FFT2(A)   [Compute] FFT2(B)
         │              │
         └──────┬───────┘
                ▼
    [Compute] Cross-power spectrum:
              (FA × conj(FB)) / |FA × conj(FB)|
                │
                ▼
    [Compute] IFFT2 → correlation surface
                │
                ▼
    [CPU readback: тільки peak position, ~16 bytes]
                │
                ▼
    Shift vector (dx, dy) + correlation peak value
```

Ключова оптимізація: readback лише координат піку (одна точка),
не всієї correlation surface. Peak detection виконується на GPU через
parallel reduction shader.

MAE/SSIM метрики — також compute shader з parallel reduction для
обчислення суми/середнього.

**3.1.4. Мінімізація CPU↔GPU трансферів**  {#C_PO_03_01_04}

**Патерн 1 — Upload raw, convert on GPU:**

Камера видає кадри у форматі BGR (uint8). Замість конвертації на CPU
(BGR→RGB→float32 = 2 проходи по пам'яті) — upload uint8 BGR та
конвертація в першому GPU shader:

```glsl
// Fragment/compute shader: combined upload + conversion
vec3 bgr = texelFetch(raw_frame, ivec2(gl_FragCoord.xy), 0).rgb;
vec3 rgb = bgr.bgr;  // swizzle, zero cost
float3 linear = rgb;  // already 0-1 if using normalized texture
```

**Патерн 2 — Texture Pool (запозичення з libplacebo FBO pool):**

Пул GPU-текстур, організований за ключем (width, height, format):

```
Pool:
  (640, 480, RGBA32F) → [tex_0, tex_1, tex_2]  (free list)
  (1280, 960, RGBA32F) → [tex_3]                (free list)
  (640, 480, R32F)     → [tex_4, tex_5]         (free list)

Checkout: pool.acquire(640, 480, RGBA32F) → tex_0 (marked busy)
Return:   pool.release(tex_0) → back to free list
```

Текстури виділяються один раз при ініціалізації або при першому запиті
нового розміру. Між кадрами перевикористовуються без виділення/звільнення.

**Патерн 3 — Shader Cache (запозичення з libplacebo pl_dispatch):**

Шейдерні програми кешуються за хешем конфігурації:

```
hash = H(shader_source, texture_formats, uniform_layout)
if hash in cache:
    program = cache[hash]
else:
    program = compile(shader_source)
    cache[hash] = program
```

Компіляція шейдерів дорога (особливо SPIR-V для Vulkan). Кеш усуває
перекомпіляцію при ідентичних конфігураціях між кадрами.

**Патерн 4 — Single readback at pipeline end:**

Весь ланцюг стадій виконується на GPU без повернення на CPU:

```
Upload → [Motion] → [Accumulation] → [Restoration] → [Upscale] → Readback
   ↑                                                                 ↑
   └── єдиний CPU→GPU трансфер                     єдиний GPU→CPU трансфер
```

Стадії передають дані через текстури в Texture Pool. Executor зв'язує
вихідну текстуру однієї стадії з вхідною наступної без readback.

**Патерн 5 — Асинхронне виконання команд (запозичення з libplacebo/mpv):**

GPU-команди ставляться в чергу без негайного виконання. Flush відбувається
лише перед readback або при заповненні черги. Це дозволяє GPU конвеєрити
виконання кількох dispatch-ів та overlap з CPU-роботою.

**3.1.5. Запозичення архітектурних рішень з mpv/libplacebo**  {#C_PO_03_01_05}

| Патерн libplacebo | Адаптація для C_PO |
|-------------------|--------------------|
| **4-tier API** (algorithms → gpu abstraction → dispatch → renderer) | Розділити: чисті алгоритми (формули FFT, ваги) → GPU-абстракція (texture/buffer ops) → dispatch (compile + execute) → pipeline executor |
| **FBO pool per stage** (pl_renderer) | Texture Pool з ключем (stage, width, height, format) |
| **Shader builder + signature hash** (pl_shader, pl_dispatch) | Генерація GLSL/WGSL коду з параметрами, кеш за хешем |
| **DR (Direct Rendering) buffers** (mpv vo_gpu) | Upload камерних кадрів у pre-allocated GPU buffer pool (ring buffer) |
| **Async command queuing** (libplacebo flush model) | Batch GPU commands, single flush before readback |
| **Pass chaining without readback** (libplacebo renderer) | Текстура-результат однієї стадії → текстура-вхід наступної, без CPU detour |
| **Capability negotiation** (pl_gpu) | Перевірка GPU можливостей при ініціалізації, graceful degradation до CPU |

**3.1.6. CPU-паралелізм (Level 0.5)**  {#C_PO_03_01_06}

Доки стадія лишається на CPU, її можна розподілити між ядрами. Працює, бо
numpy/cv2/scipy виконують важку роботу в C та **відпускають GIL** — потоки дають
справжній паралелізм. Стратегія обирається за **локальністю операції**:

| Зернистість | Коли застосовна | Halo | Примітка |
|-------------|-----------------|------|----------|
| **Frame-level** | Batch-режим: кадри незалежні | — | Найдешевша, без перекриттів. Найкраща за наявності багатьох кадрів |
| **Channel-level** | Будь-яка поканальна стадія (Wiener, R-L, FFT-фільтри) | — | R/G/B як 3 незалежні задачі; тривіальний win для глобальних операцій, що не тайляться |
| **Tile-level** | Лише **локальні** операції (Gaussian/bilateral, median, banding, sharpen, per-iter R-L blur) | = радіус фільтра/PSF | Розбиття на блоки з перекриттям, склейка без шва |

**Що НЕ тайлиться:** глобальні частотні операції — сам FFT та Wiener-деконволюція
(глобальне ділення `H = conj(K)/(|K|²+1/snr)`). FFT блоку ≠ блок FFT кадру;
деконволюція має фактично необмежений spatial support. Для них — лише channel/frame
паралелізм + внутрішній багатопотоковий FFT-бекенд.

**Два обмеження, які роблять Level 0.5 умовним (а не безумовним):**

1. **Oversubscription.** Якщо FFT-бекенд (pocketfft / `cv2.dft`) уже зайняв усі ядра,
   а зверху додати пул потоків по каналах/тайлах — потоки конкурують за ті самі ядра,
   виграшу немає або стає гірше. Правило: паралелити на одному рівні, фіксуючи
   `threads=1` на іншому (напр. зовнішній пул по кадрах + однопотоковий FFT всередині).
2. **Memory-bound стадії.** Багато операцій впираються в пропускну здатність пам'яті,
   не в CPU; там додаткові потоки не дають пропорційного прискорення.

Тому Level 0.5 застосовується **вибірково**: для кожної стадії рішення «паралелити чи ні
і на якій зернистості» приймається за вимірюванням, не за замовчуванням. CPU fallback
(однопотоковий шлях) лишається завжди доступним.

**3.1.7. Incremental / dirty-region processing (стрім-вісь)**  {#C_PO_03_01_07}

Рівні 0–2 пришвидшують повнокадрову роботу; ця вісь **уникає** частини роботи. У
стрім-режимі статичної сцени між сусідніми кадрами змінюється лише мала частка кадру
(локальний рух, шум у частині кадру) — решта блоків ідентична попередньому виходу.

Механізм:

```
Кадр N ──▶ [BlockMotionDetector] dirty-mask по блоках (вже існує, C_MOT)
              │
              ▼
       для кожного блоку локальної стадії:
         dirty?  ──так──▶ перерахувати блок (з halo на межах)──▶ оновити result-cache[блок]
                 ──ні───▶ взяти result-cache[блок] (вихід попереднього кадру)
              │
              ▼
       зібрати вихідний кадр з блоків (cached + recomputed)
```

**Source of dirtiness — без дублювання:** блокова маса змінених ділянок уже
обчислюється `BlockMotionDetector.apply` ([C_MOT], `streaming.py`) для гейту акумуляції.
Ця вісь **читає ту саму маску**, додаючи поверх неї per-block **result-cache** та
інвалідацію.

Застосовність (ті самі межі локальності, що й TILE у §3.1.6):

| Стадія | Dirty-skip? | Причина |
|--------|-------------|---------|
| Локальні (upscale, sharpen, local-filter, per-iter blur) | ✅ так (halo на межах блоку) | Вихід пікселя залежить лише від околу → блок можна перерахувати ізольовано |
| Глобальні частотні (Wiener, phase-corr, FFT-фільтри) | ❌ ні | Вихід кожного пікселя залежить від усього кадру → блок не можна ізолювати без швів |
| Accumulation | частково | EMA для статичних блоків і так конвергує; gate вже обробляє рух — виграш менший |

Обмеження:
- **Лише стрім-режим.** У batch відмінність між кадрами статичної сцени — це *шум*,
  потрібний для денойзингу; dirty-skip там зруйнував би накопичення.
- **Лише локальні стадії** (глобальні FFT — поза, як і для TILE).
- **Halo на межах блоку** для локальних операцій (= радіус ядра), інакше шви.
- **Кеш + інвалідація:** зберігання вихідних блоків + скидання при зміні розміру кадру
  чи рестарті стріму (warmup-кадр → усе dirty).
- Сам block-diff уже сплачено гейтом; додаткова вартість — лише bookkeeping кешу.

Найбільший виграш: дорогі локальні стадії на сцені, де змінюється 5–20% кадру
(типова статична вебкам-сцена) → перерахунок лише ~20% блоків.

**3.1.8. Stream stage-pipelining (стрім-вісь)**  {#C_PO_03_01_08}

Ортогонально до §3.1.6 (паралелізм *усередині* стадії) та §3.1.7 (*уникнення* роботи):
ця вісь **перекриває стадії між кадрами**. Зараз `StreamManager._processing_loop`
виконує всі стадії **серійно в одному потоці** → пропускна = `1/Σ(латентності стадій)`,
зайнято лише одне ядро. Вимір (640×480→1280×960, pre+deblur+upscale): ланцюг ≈119 мс →
~8 fps, одне ядро ~100%, решта простоюють — «idle» це ілюзія одного ядра.

Механізм — кожна стадія (або збалансована група) у власному потоці; між ними **обмежені
впорядковані черги**; кадр тече крізь конвеєр:

```
capture ─▶[q]─▶ stageA(thread) ─▶[q]─▶ stageB(thread) ─▶[q]─▶ … ─▶ encode/output
            (кадр N+2 в A,  кадр N+1 в B,  кадр N в C — одночасно)
```

Пропускна → `1/max(латентність стадії)` замість суми. Працює з тієї ж причини, що й
§3.1.6: cv2/numpy/scipy відпускають GIL, тож потоки стадій реально перекриваються на
різних ядрах. Приклад: серійні 119 мс (pre 38 + deblur 42 + upscale 21 + accum 8 + …) →
конвеєр ≈ max(42) → **~24 fps**. **Стеля конвеєра = найповільніша стадія** → має сенс у
парі з її оптимізацією (тому MAD-фікс зроблено першим).

**Обмеження та інваріанти:**
- **Впорядкований потік.** Кадри проходять кожну стадію в порядку. **Stateful-стадія
  (rolling accumulation / EMA — кадр N залежить від N−1)** лишається **однією
  стадією в одному потоці**, що отримує кадри по порядку — її стан не дублюється.
- **Back-pressure.** Обмежені черги між стадіями + drop-oldest на переповненні
  (дзеркало існуючої `input_queue` capture→processing), щоб повільна стадія не роздувала
  пам'ять і латентність.
- **Throughput↑, але latency↑.** Кадр тепер проходить N стадій через черги послідовно →
  наскрізна затримка зростає (для live-прев'ю це видно). Класичний компроміс конвеєра.
- **Пам'ять:** до N проміжних кадрів «у польоті» (1080p×float32 ≈ 25 МБ кожен).
- **Hot config-update атомарно.** Зміна конфіга має застосовуватись узгоджено по всіх
  стадіях (інакше кадр обробляється напів-старим-напів-новим конфігом).
- **Warmup/resize:** очищення черг і стану при рестарті/зміні розміру.

Залишається **вибірковою**: для дешевого ланцюга (capture-bound, як поточний 640×480
pre+accum ~48 мс < бюджет камери) конвеєр не потрібен; вмикається коли обчислення —
вузьке місце (важкі конфіги deblur+upscale). Однопотоковий шлях лишається fallback.

Розвилки гранулярності / латентності — [DEC_03](#C_PO_DEC_03).

**3.1.9. Аудит шляху даних — кандидати продовження Level 0 (2026-06-10)**  {#C_PO_03_01_09}

Систематичний перегляд hot-path на зайві перетворення/копії (запит developer-а).
Оцінки вартості — *неміряні орієнтири з code review*; перед впровадженням кожен
пункт міряється (правило `hotpath-shape-derived-cache`: measure before optimizing).

| # | Місце | Знахідка | Оцінка виграшу |
|---|-------|----------|----------------|
| 1 | `streaming.py` `_update_rolling_mean` | Кадр розкладається RGB→YCrCb **двічі** в одному виклику (mean + поточний кадр) | 1 cvtColor/кадр |
| 2 | `restoration.py` `_wiener_deblur` / `restore_image` | Повторний `to_float32` на вже нормалізованій лумі (для float32 це повнокадрова clip-копія); зайвий `.astype(float32)` після `np.dstack`; `ascontiguousarray(dtype=...)` на вже-float32 | 2–3 повних проходи/кадр |
| 3 | `shader_runtime.py` compat-ланцюг (`_luma_upscale`→`_detail_boost`→`_edge_weight`) | Потрійний `to_float32` на одному масиві вздовж ланцюга | 2 clip-копії/кадр |
| 4 | `noise_detection.py` `detect_and_correct_noise` | Захисна `astype(copy=True)` на вже свіжому float32-буфері від `pre_correct_image` (функція мутує in-place — зняття копії потребує контракту "вхід споживається") | 1 повна копія/кадр |
| 5 | `api.py` `/stream/frame`, `/stream/mjpeg` | Кожен клієнт/запит окремо платить `to_uint8`+RGB→BGR+`imencode` за **той самий** кадр | кеш JPEG за `frame_number` у `OutputDoubleBuffer`; ~10–20 мс/кадр на кожного додаткового клієнта |
| 6 | `accumulation.py` `_fuse_on_hr_grid` | ROLLING_SUBPIXEL щокадру робить `np.stack` усього вікна + повну редукцію (MEAN/WEIGHTED у стрімі вже інкрементальні) | O(window)→O(1) для mean-сімейства |
| 7 | `restoration.py` `_homomorphic/_bandpass` + `fft_filter.py` | Content-незалежна радіальна маска (ogrid+sqrt+exp) будується щовиклику — той самий клас, що вже кешований `_FOCUS_MASK_CACHE` | кеш за (H, W, params) |
| 8 | `motion.py` `BlockMotionDetector.apply` | `np.where`-алокація при EMA-оновленні референсу → `np.copyto` in-place (downscaled-маленька, low) | minor |

**Закриті/спростовані під час аудиту** (щоб не пере-пропонувати): `estimate_psf`
GAUSSIAN/DISK — виміряно 0.07 мс (не важіль; throttle потрібен лише content-driven
FFT_AUTO/BLIND); `restore_image` FFT-enhance вже luma-only (3× per-channel FFT — хибна
гіпотеза); `analyze_motion` із зайвими `astype` — не на stream-шляху (batch-era, лише
тести); `to_uint8`/`pre_correct` копії — вже усунені (c627542).

**3.1.10. Темпоральне перевикористання параметрів + вибіркове застосування (стрім-вісь)**  {#C_PO_03_01_10}

Параметричний аналог §3.1.7: там перевикористовуються *піксельні результати*
незмінних блоків, тут — *обчислені параметри* стадій, які у статичній сцені
стабільні між кадрами, але сьогодні переоцінюються щокадру з повнокадрових
статистик.

| Параметр | Де обчислюється | Темпоральна природа | Політика перевикористання |
|----------|-----------------|---------------------|---------------------------|
| **Defect mask (hot/dead)** | `noise_detection` step [c]: 3×`medianBlur` + 3×`cv2.blur` щокадру (~найдорожча частина pre-correction) | Дефекти сенсора статичні (дрейф — температура/expo) | Детекція раз на N кадрів (поле `adaptive_detection_interval=10` **вже існує в конфігу, але не споживається кодом**). Між оновленнями — **вибіркова заміна**: median околу обчислюється лише в кешованих дефектних координатах (типово сотні пікселів), без повнокадрових фільтрів |
| **Banding offsets (row/col)** | `_debande_channel`: 2 повні `np.median`/канал щокадру | Readout FPN — повільний дрейф | Refresh раз на N кадрів або за сигналом scene-change (§3.1.11) |
| **Tone-curve params (p_eff, a), WB gains, auto-levels percentiles** | `pre_correction`, вже на subsample (`param_sample_step`) | Повільні функції сцени | EMA-згладжування параметрів (бонус — менше міжкадрового мерехтіння корекції; змінює поведінку → [DEC_06](#C_PO_DEC_06)) |
| **Exposure/tone LUT** | Перебудова щокадру, бо `vmax = result.max()` | vmax стабільний у статичній сцені | Кеш LUT за квантованим (vmax-bucket, config) |
| **PSF (FFT_AUTO / BLIND)** | `estimate_psf` щокадру в deblur-гілці | Блюр стабільний між кадрами статичної сцени | Throttle N кадрів + інвалідація on scene-change. GAUSSIAN/DISK не чіпати (0.07 мс) |
| **R-L warm-start** — **закрито гейтом** (виміряно 2026-07-10) | `_richardson_lucy` щокадру стартує з плаского наближення (0.5) | Деблюрений попередній кадр статичної сцени ≈ готовий розв'язок для поточного | **Передумову «~10 ітерацій від плаского старту» спростовано виміром**: adaptive auto-stop ([C_DBL] §3.1.5) зупиняється за **2–3 ітерації вже від плаского старту** по всій сітці параметрів (α∈[0.5, 8], PSF σ∈[1, 3.5], шум 0.003–0.01; 640×480, синтетичний статичний потік). Warm-start економить ≤1 ітерацію (3→2; 2 — мінімум циклу auto-stop) → виміряно **1.01× < гейт 2×**, і дрейф ланцюга накопичується (max\|Δ\| 0.75 vs flat). Код не пишеться (прецедент PL_PO 6e). Реальний CPU-важіль для деблюру — **deblur full-skip** (рядок нижче): при 2 ітераціях R-L все одно коштує ~60 мс/кадр @640×480 (5 повнокадрових FFT-згорток), і скіп прибирає їх усі. **Домір на реальному кадрі** (2026-07-10, [tests/benchmark_rl_warmstart.py](../tests/benchmark_rl_warmstart.py)): при шумі 0.003–0.01 на реальному контенті flat-start ганяє в середньому 5–16 ітерацій (per-frame піки до 29; передумова «~10» частково справджується — синтетична сітка це не ловила), але warm-start **регресує у 3 з 4 шумних конфігурацій до 0.12–0.34×** (четверта, in-focus/0.003, дає 1.4× — все одно < гейта) — критерій auto-stop міряє відхилення від *поточного спостереження*, тож різка попередня оцінка задовольняє його повільніше: ітерації ростуть до капу 50, дрейф max\|Δ\| до 0.92. Єдина конфігурація на межі гейта (нерозмита база, шум 0.001) — ~2× із дрейфом 0.70, не робастно. Отже warm-start не лише без виграшу, а й з ризиком ×3–8 регресії на шумному вході |
| **Deblur full-skip на сконвергованому потоці** (запропоновано 2026-06-10) | Wiener/R-L щокадру, навіть коли вхід (вихід EMA-акумуляції) між кадрами майже не змінився | EMA на статичній сцені сходиться → сусідні входи деблюру ≈ ідентичні → і виходи теж | Якщо `mean|Δ|` входу деблюру < поріг → віддати кешований результат попереднього кадру (100% економії стадії на таких кадрах). Деблюр глобальний (FFT) — тайлити не можна, але скіпнути цілком можна; той самий патерн, що довів себе на defect-throttle. Поріг — config; скидання на scene-change |

Спільна вимога всіх рядків — **сигнал інвалідації**: коли сцена змінилась
(експозиція, освітлення, рух камери), кешовані параметри треба скинути.
Джерело сигналу — §3.1.11; політика — [DEC_05](#C_PO_DEC_05). Обидва нові
deblur-рядки **не bit-exact** (результат залежить від історії) → opt-in
прапорці за конвенцією DEC_06, як `param_smoothing`.

Відмінність від §3.1.7 (Incremental): та вісь потребує block-cache піксельних
виходів і halo-обробку; ця — лише скалярні/розріджені параметри, тож дешевша
у впровадженні й застосовна навіть до глобальних стадій (Wiener SNR, PSF), де
dirty-region неможливий.

**3.1.11. StreamSceneState — спільні характеристики потоку (стрім-вісь)**  {#C_PO_03_01_11}

Стадії піпелайну вже обчислюють глобальні характеристики кадру/потоку — і
викидають їх по використанню:

| Характеристика | Хто вже платить за обчислення | Поточний споживач |
|----------------|-------------------------------|-------------------|
| Шумова σ-карта (abs_dev / local_mad) | MAD-детектор, щокадру | ніхто (проміжний буфер) |
| Focus score (×2/кадр) | deblur revert-guard (`measure_focus`, ≤256px proxy) | лише revert-рішення |
| Motion ratio + block mask | `BlockMotionDetector`, щокадру | лише гейт акумуляції |
| Mean luma / percentiles (subsample) | pre-correction (WB/tone/levels) | лише власна стадія |
| SceneAnalysis (histogram, noise, colorfulness…) | один раз на старті стріму; частина полів взагалі не споживається | конфігуратор камери |

Пропозиція: легкий об'єкт **StreamSceneState** у `StreamManager` — rolling-агрегати
(EMA / медіана за вікно ~30 кадрів) уже сплачених величин: `noise_sigma`,
`focus_score`, `motion_ratio`, `mean_luma`, плюс похідний прапорець
**`scene_change`** (стрибок motion_ratio / mean_luma / зміна capture-конфігурації).

Споживачі (кожен — окремий інкремент, вісь не вимагає «все одразу»):

1. **Інвалідація кешів §3.1.10** — єдиний сигнал замість per-stage евристик.
2. **Wiener SNR з виміряного `noise_sigma`** замість статичного `wiener_snr` з
   конфіга — деконволюція адаптується до фактичного шуму потоку.
3. **PSF throttle** — переоцінка лише на scene_change (content-driven методи).
4. **FFT-filter / AI-гейтинг** — важкі стадії вмикаються, лише коли сцена
   стабільна (motion_ratio низький N кадрів поспіль), і пропускаються під час
   руху, де їхній результат однаково зітреться.
5. **Діагностика** — експорт у `/api/stream/stats` поряд із `stage_timings`.

Принцип мінімальності: state **не обчислює нічого нового** — лише агрегує те,
за що стадії вже заплатили; вартість = bookkeeping скалярів. Scope-розвилка —
[DEC_04](#C_PO_DEC_04).

### 3.2. Edge Cases  {#C_PO_03_02}

| Scenario | Behaviour |
|----------|-----------|
| GPU відсутній або драйвер не підтримує compute shaders | Повний fallback на CPU-реалізацію (поточний код C_WUS). Діагностичне повідомлення |
| Недостатньо GPU-пам'яті для Texture Pool | Зменшення розміру пулу. При критичній нестачі — fallback на CPU для окремих стадій (гібридний режим: частина на GPU, частина на CPU з readback між ними) |
| Числова розбіжність GPU vs CPU (floating-point precision) | Валідація при першому запуску: порівняння результатів GPU та CPU шляхів на тестовому зображенні. Допуск: ≤ 1e-4 для float32. При перевищенні — warning з метрикою розбіжності |
| Зміна розміру кадру під час роботи (camera resolution change) | Texture Pool: invalidate текстури старого розміру, lazy allocation нових. Shader Cache залишається валідним (розмір — частина hash) |
| OpenGL backend не підтримує compute shaders (ES 2.0 / WebGL) | Реалізація через fragment shaders з render-to-texture (повільніше, але функціонально еквівалентно) |
| FFT для не-степеня-двійки розмірів | Padding до найближчого степеня двійки, crop після IFFT. Або Bluestein/chirp-z алгоритм через compute shader |
| Конкурентний доступ до Texture Pool з різних потоків | Pool ownership: лише Pipeline Executor thread виділяє та повертає текстури. Інші потоки не мають прямого доступу |
| Shader compilation failure (driver bug, unsupported feature) | Catch, log, fallback до CPU для цієї стадії. Retry з спрощеним шейдером (без оптимізацій) |
| Incremental: warmup / зміна розміру кадру в стрімі | Перший кадр (немає референсу) → усі блоки dirty (повний перерахунок); зміна розміру → скидання result-cache |
| Incremental: increase у частці руху до ~100% кадру | Усі блоки dirty → деградація до повного перерахунку (не гірше за вимкнений dirty-skip + вартість bookkeeping) |
| Param-reuse: новий дефект з'являється між refresh-ами (нагрів сенсора) | Видимий до наступної детекції — interval обмежено (≤~60 кадрів); scene_change (зміна expo/gain) форсує refresh |
| Param-reuse: scene_change під час throttled-вікна | Прапорець §3.1.11 скидає всі параметричні кеші → повна переоцінка на наступному кадрі |
| Scene-state: warmup (<вікна агрегації) | Споживачі отримують `None`/fallback на поточну поведінку (статичний конфіг, щокадрова оцінка) — state лише розблоковує оптимізації, не є залежністю |

## 4. Integration Points  {#C_PO_04}

### 4.1. Dependencies  {#C_PO_04_01}

**Внутрішні:**
- [C_WUS](./webcam_upscale.concept.md) — алгоритми всіх стадій.
  C_PO реалізує ті самі алгоритми на GPU, CPU-версії з C_WUS стають fallback.
- Існуючий shader_runtime (C_WUS) — розширюється новими compute shaders
  та Texture Pool. Архітектура runtime (OpenGL/Vulkan абстракція) зберігається.
- [C_MOT](./motion_analysis.concept.md) — Incremental-вісь (§3.1.7) **перевикористовує**
  блокову маску змінених ділянок `BlockMotionDetector` як джерело dirtiness; не дублює
  виявлення руху.

**Зовнішні:**
- OpenCV з OpenCL support (cv2.UMat) — для Рівня 1
- GPU з підтримкою OpenCL 1.2+ (для UMat) або compute shaders (OpenGL 4.3+ / Vulkan 1.0+) — для Рівня 2
- Для fragment-shader fallback: OpenGL 3.0+ / OpenGL ES 3.0+

**Джерела архітектурних рішень (reference, не runtime dependency):**
- libplacebo — патерни FBO pool, shader dispatch, pass chaining, capability negotiation
- mpv vo_gpu — патерни DR buffers, texture upload, async command queuing

### 4.2. API Surface  {#C_PO_04_02}

C_PO не змінює зовнішній API піпелайну. Оптимізація прозора для споживача:
той самий `run_pipeline()` з тими самими параметрами дає той самий результат,
але швидше.

| Contract | Description |
|----------|-------------|
| **GPU acceleration toggle** | Прапорець увімкнення/вимкнення GPU-прискорення per-stage (motion, accumulation, restoration, upscale). За замовчуванням — auto (GPU якщо доступний) |
| **Pipeline timing report** | Розширений звіт часу виконання: per-stage breakdown з розділенням на compute time та transfer time. Дозволяє ідентифікувати залишкові вузькі місця |
| **GPU capabilities query** | Інформація про доступний GPU backend, compute shader support, available VRAM, текстурні ліміти |
| **Numerical validation** | Одноразова перевірка еквівалентності GPU та CPU шляхів на тестовому зображенні з report розбіжності |
| **CPU parallelism strategy** | Per-stage вибір зернистості CPU-паралелізму (off / channel / frame / tile), за замовчуванням auto — обирається за локальністю операції та доступними ядрами. Діє, коли стадія виконується на CPU; незалежний від GPU-toggle |
| **Incremental processing toggle** | Прапорець dirty-region обробки для стрім-режиму (default off). Коли увімкнено — локальні стадії перераховують лише змінені блоки (джерело — `BlockMotionDetector` mask, [C_MOT]) і кешують вихід незмінних блоків. Прозоро для результату (поза halo-tolerance) |
| **Parameter reuse policy** | Per-параметр інтервали refresh (defect detection, banding, PSF) + політика інвалідації (інтервал / scene-change / обидва — [DEC_05](#C_PO_DEC_05)). `adaptive_detection_interval` нарешті споживається. Default — поточна поведінка (щокадрова переоцінка) |
| **Stream scene state** | Read-only знімок rolling-характеристик потоку (noise σ, focus, motion ratio, mean luma, scene_change) у `/api/stream/stats`; внутрішньо — вхід для Wiener SNR / PSF throttle / AI-гейтингу ([DEC_04](#C_PO_DEC_04)) |

## 5. Design Decisions  {#C_PO_DEC}

### DEC_01 — Чи входить CPU-паралелізм у scope C_PO?  {#C_PO_DEC_01}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Початковий C_PO явно виключав CPU-оптимізації («фокус на GPU»).
Чи додавати thread-level CPU-паралелізм (channel/frame/tile) як легітимний рівень?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — лишити GPU-фокус; CPU-паралелізм поза C_PO | Концепт вузький; дешевий кросплатформений win або не документується, або живе в окремому концепті |
| B — розширити C_PO: CPU-паралелізм як Level 0.5 | C_PO покриває весь спектр CPU→GPU; thread-паралелізм отримує специфікацію перед впровадженням |

**Decision:** B — додано Level 0.5 (CPU thread-паралелізм), вибірково «там, де приносить виграш».
**Rationale:** Це дешевший за GPU, кросплатформений (без драйверів) виграш, що логічно
лягає між Level 0 (алгоритмічний) і Level 1 (OpenCL); тримати його в одному концепті з
рештою CPU→GPU-оптимізацій узгодженіше, ніж заводити окремий документ.
**Rejected because:** A штучно розриває споріднені CPU-оптимізації між двома документами і
залишає очевидний дешевий win недокументованим.
**Scope guard:** виключення лишається для *language-level* переписувань (Cython/Numba/SIMD) —
Level 0.5 досягається лише розподілом даних поверх існуючих numpy/cv2/scipy.

### DEC_02 — Куди винести Incremental (dirty-region) processing?  {#C_PO_DEC_02}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Темпоральне per-block dirty-skip + result-cache — додати в C_PO як окрему
вісь, чи завести окремий концепт (напр. C_INC)?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — окрема вісь у C_PO, scope = локальні стадії стрім-режиму, reuse [C_MOT] mask | Примітив виявлення вже живе в C_MOT/streaming; одне місце для всіх оптимізацій піпелайну |
| B — окремий концепт C_INC | Дублює зв'язок із block-mask та піпелайном; зайва крос-документна координація для однієї ідеї |

**Decision:** A — окрема (ортогональна Level 0–2) вісь усередині C_PO.
**Rationale:** Dirtiness-маска вже обчислюється `BlockMotionDetector` ([C_MOT]) для гейту
акумуляції — ця вісь лише надбудовує result-cache поверх неї; тримати поряд з рештою
оптимізацій піпелайну узгодженіше, ніж новий документ.
**Rejected because:** B дублює інтеграцію з block-mask і піпелайном без виграшу в ізоляції.
**Scope guard:** **лише стрім-режим** (у batch міжкадрова відмінність — корисний шум для
денойзингу) і **лише локальні стадії** (глобальні FFT/Wiener — поза, як і для TILE §3.1.6).

### DEC_03 — Гранулярність stream stage-pipeline (§3.1.8)  {#C_PO_DEC_03}

- **Status:** OPEN — вирішується перед впровадженням §3.1.8.
- **Context:** як саме розрізати серійний `_processing_loop` на конвеєрні потоки. Stateful
  accumulation = одна впорядкована стадія в усіх варіантах. Компроміс: дрібніше → вища
  пропускна (ближче до `max(stage)`), але більше хендофів/черг, більше кадрів у польоті
  (пам'ять) і вища наскрізна латентність.

**Options considered:**
| Option | Throughput-стеля* | Латентність / складність |
|--------|-------------------|--------------------------|
| A — потік на кожну стадію (pre, accum, deblur, upscale, fft, encode) | ~`max(stage)` ≈ 42 мс → ~24 fps | Найвища пропускна; найбільше черг/пам'яті; найскладніше (race, hot-config по N потоках) |
| B — 2–3 збалансовані групи за латентністю (напр. [pre+accum] \| [deblur+upscale] \| [encode]) | ~`max(group)` ≈ 63 мс → ~16 fps | Помірна складність; менше кадрів у польоті; легше балансувати |
| C — винести лише encode (to_uint8+imencode) в окремий потік | мінімальна (знімає лише output з критичного шляху) | Найпростіше; малий виграш на важких конфігах |

`*` за поточними вимірами (640×480→1280×960, після MAD-фіксу).

- **Tentative lean:** **B** — найкраще співвідношення виграш/ризик: відчутний приріст
  (~8→16 fps) при поміркованій складності й латентності; межі груп тюняться за виміряними
  латентностями стадій. A лишається наступним кроком, якщо 16 fps замало.
- **Resolution trigger:** рішення developer-а (нижче) → потім SP_PO-контракт на чергу/
  back-pressure/порядок + PL_PO-фаза.

### DEC_04 — Scope StreamSceneState (§3.1.11)  {#C_PO_DEC_04}

- **Status:** resolved — **A** (developer approved the recommended option, 2026-06-10).
- **Context:** скільки відповідальності дати об'єкту характеристик потоку.

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — мінімальний stats-hub: 4 rolling-агрегати + `scene_change`; споживачі підключаються інкрементально | Дешевий bookkeeping; кожен споживач (SNR, throttle, гейтинг) — окреме рішення/інкремент |
| B — повний telemetry-hub: A + експорт усіх полів у UI + історія | Більше API/UI-поверхні одразу; частина полів без споживача (порушує мінімальність) |
| C — не будувати: кожна стадія тримає локальні кеші/евристики | Немає нового об'єкта, але N приватних сигналів інвалідації та дубльована агрегація |

- **Decision:** **A** — мінімальний hub (`scene_state.StreamSceneState`): 4 rolling-агрегати
  (mean_luma, noise_sigma, focus_score, motion_ratio) + `scene_change`; перший споживач —
  інвалідація параметричних кешів (§3.1.10); read-only знімок у `/api/stream/stats`.
  Споживачі Wiener-SNR / PSF-throttle / AI-гейтинг — наступні інкременти.
- **Rationale:** producers уже сплачені; hub — лише скалярний bookkeeping (~0.1 мс/кадр).

### DEC_05 — Політика інвалідації параметричних кешів (§3.1.10)  {#C_PO_DEC_05}

- **Status:** resolved — **B** (developer approved the recommended option, 2026-06-10).
- **Context:** коли скидати кешовані defect mask / banding / LUT / PSF.

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — лише інтервал (раз на N кадрів) | Найпростіше, без залежності від §3.1.11; стейл-вікно до N кадрів при зміні сцени |
| B — інтервал + scene_change (форс-refresh) | Обмежений стейл і за раптових змін; потребує мінімального scene-state (DEC_04 ≠ C) |
| C — лише scene_change | Без періодичного refresh повільний дрейф (нагрів сенсора) не ловиться |

- **Decision:** **B** — інтервал (`adaptive_detection_interval`, `banding_refresh_interval`)
  + форс-refresh на `scene_change` (luma-jump / motion-spike / hot config-update / зміна
  розміру кадру). Реалізовано в `AdaptiveDefectState` + `_processing_loop`.
- **Rationale:** обмежує stale-вікно при раптових змінах, а періодичний refresh ловить
  повільний дрейф (нагрів сенсора), якого scene_change не бачить.

### DEC_06 — EMA-згладжування корекційних параметрів (§3.1.10)  {#C_PO_DEC_06}

- **Status:** resolved — **B** (developer approved the recommended option, 2026-06-10).
- **Context:** tone-curve/WB/auto-levels параметри сьогодні переоцінюються щокадру
  з subsample-статистик → виходи між кадрами «дихають» разом із шумом статистик.
  EMA по *параметрах* зменшує і обчислення, і міжкадрове мерехтіння корекції, але
  результат кадру перестає бути чистою функцією цього кадру (порушує de-facto
  bit-exact очікування тестів; повільніша реакція на реальну зміну освітлення).

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — не згладжувати (статус-кво) | Параметри щокадру; мерехтіння корекції лишається |
| B — EMA параметрів (α≈0.1–0.2) + reset on scene_change, opt-in прапорець | Менше мерехтіння + менше обчислень; output залежить від історії — тести порівнюють у режимі off |
| C — згладжувати лише найдорожчі (banding), решту лишити | Половинчасто: виграш малий, складність та сама |

- **Decision:** **B** — `PreCorrectionConfig.param_smoothing` (default 0.0 = off, bit-exact;
  >0 → EMA по WB gains / tone p_eff+amplitude / auto-levels percentiles), стан скидається
  на `scene_change`. Тести фіксують: off ≡ біт-у-біт поточній поведінці.
- **Rationale:** opt-in зберігає відтворюваність за замовчуванням; увімкнений режим дає
  менше обчислювального і візуального «дихання» корекції у стрімі.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-21 | Initial version — GPU acceleration, data path optimization, mpv/libplacebo patterns |
| 2026-05-21 | v1.1 — Two-level optimization: Level 1 (OpenCV UMat/OpenCL, cross-vendor, minimal changes) + Level 2 (GPU-resident shader_runtime pipeline). Removed CUDA dependency — cross-vendor only |
| 2026-05-27 | Fixed dangling cross-references: SP_PO / PL_PO were linked as if they existed; concept remains `draft` (spec/plan not yet authored) |
| 2026-06-01 | Level 0 (CPU-side FFT optimization) landed in `restoration.py` ahead of the GPU levels: Wiener via `cv2.dft` + cached filter, Richardson-Lucy reuses precomputed kernel spectra (scipy.fft), `measure_focus` via `cv2.dft` — ~2× on the deblur stage (720p), behavior-preserving (tests assert ≤1e-4 vs reference). Cheap CPU wins; GPU Levels 1–2 (UMat/OpenCL, shaders) still pending. Concept stays `draft` (SP_PO/PL_PO not authored) |
| 2026-06-01 | Concept body synced to current state: Level 0 promoted from a changelog note to a first-class optimization level in §1.1 (two-level → three-level taxonomy); added "Поточний стан реалізації" status table (L0 landed / L1–L2 not started); refreshed §1.1.1 hotspot-table "Поточний стан" column (Wiener → `cv2.dft` + cached packed filter, R-L → pocketfft + cached kernel spectra, iter now adaptive auto-stop per [C_DBL]; CPU stages annotated pending L1/L2) |
| 2026-06-01 | Added **Level 0.5 — CPU thread-паралелізм** (channel/frame/tile) as a conditional optimization level (DEC_01): §1.1 level taxonomy + status-table row (proposed), Scope IS updated and IS NOT narrowed to language-level CPU rewrites only, new mechanism §3.1.6 (locality-driven grain selection, what does/doesn't tile, oversubscription + memory-bound limits), new API contract "CPU parallelism strategy", new Design Decisions §5/DEC_01 |
| 2026-06-01 | Added **Incremental (dirty-region) processing** as an orthogonal optimization axis (DEC_02, variant A): §1.1 axis intro + status row, Scope IS bullet, new mechanism §3.1.7 (per-block dirty-skip + result-cache, reuse [C_MOT] `BlockMotionDetector` mask; stream-only + local-stages-only constraints), [C_MOT] internal dependency, edge cases (warmup/resize/full-motion), API contract "Incremental processing toggle". SP_PO/PL_PO links updated to created (concept stays `draft`) |
| 2026-06-03 | Added **§3.1.8 Stream stage-pipelining** (new stream-axis: overlap stages across frames in `StreamManager._processing_loop`; throughput → `1/max(stage)` vs `1/Σ`, ordered bounded queues, stateful accumulation = single ordered stage, throughput↑/latency↑ trade-off) + **DEC_03** (granularity fork: per-stage / balanced-groups / encode-only — OPEN, lean B). Motivated by live profiling (serial chain ~119ms→8fps, single-core-idle illusion) |
| 2026-06-03 | Added **Pre-correction (MAD hot/dead)** row to §1.1.1 hotspot table — the dual-`medianBlur` detector is the dominant pre-correction cost (~24ms @ 640×480), an *algorithmic* lever (not GPU). Benchmark [tests/benchmark_mad_alternatives.py] measured alternatives; the decision + measured table live in [C_SND_DEC_01](./sensor_noise_detection.concept.md#C_SND_DEC_01) (owner concept is C_SND). Cross-ref only — no scope change here |
| 2026-06-10 | **Implementation increment** (developer approved DEC_04=A / DEC_05=B / DEC_06=B): (1) §3.1.9 sweep — clip_image/validators float32 fast-path (2 приховані копії/кадр), redundant to_float32 у restoration/shader-compat, dstack→cv2.merge ×3, radial-mask cache (restoration+fft_filter, спільний), rolling-mean/weighted luma через dot замість повного cvtColor, selective `_median_at` замість повнокадрового medianBlur у known-defect replacement (і batch), copyto в block-detector. (2) §3.1.10 — `AdaptiveDefectState`: detection throttle (нарешті споживає `adaptive_detection_interval`) + вибіркова заміна за кешованими координатами (біт-у-біт із повною детекцією на статичному кадрі), banding cache (`banding_refresh_interval`), opt-in `param_smoothing` (DEC_06). (3) §3.1.11 — `scene_state.StreamSceneState` (DEC_04 A): rolling noise σ/focus/motion ratio/mean luma + `scene_change` (luma-jump/motion-spike/config-update), wired як інвалідація кешів (DEC_05 B) + `/api/stream/stats.scene_state`. Виміряно: noise-стадія 32.7→8.0 мс @640×480 (4.1×), 272→72 мс @1080p. 197 pytest (+14). Deferred: JPEG-кеш на клієнта, ROLLING_SUBPIXEL інкрементальна фузія, SNR/PSF-споживачі scene-state |
| 2026-06-10 | **Algorithm-review increment** (developer request: менше конвертацій/копій, вибіркові операції, перевикористання параметрів, спільні характеристики потоку). (1) Status sync: L0.5 → landed, L1 → in verify (концепт відставав від PL_PO Phases 1–5b). (2) New §3.1.9 — data-path audit: 8 verified findings (double YCrCb у rolling-mean, надлишкові to_float32 у deblur/shader-compat, copy у noise path, per-client JPEG re-encode, ROLLING_SUBPIXEL restack, некешовані радіальні маски) + спростовані гіпотези зафіксовано. (3) New axis **Param-reuse** §3.1.10 — темпоральні кеші параметрів (defect mask через невикористовуваний `adaptive_detection_interval` + вибіркова заміна за координатами, banding, tone/WB EMA, LUT-кеш, PSF throttle) + DEC_05 (інвалідація), DEC_06 (EMA, не bit-exact). (4) New axis **Scene-state** §3.1.11 — StreamSceneState: rolling-агрегати вже сплачених величин (noise σ, focus, motion ratio, luma) + `scene_change`; споживачі: інвалідація кешів, Wiener SNR з виміряного шуму, PSF throttle, FFT/AI-гейтинг + DEC_04 (scope). Axis-таблиця §1.1, Scope IS, edge cases, API contracts розширені. Оцінки §3.1.9–10 неміряні — gate перед кодом: benchmark per item |
| 2026-06-10 | **Level 2 docs rework (PL_PO Phase 6.0, DEC_03):** Level 2 переозначено з «compute shaders поверх shader_runtime» на **одну резидентну OpenCL/UMat-зону** (cv2 T-API): §1.1 Level-2 опис + status row (in progress, 6.0–6i), §1.2 constraint «Shader runtime розширюється» → «Одна GPU-API-зона» (shader = opt-out для FSR/FSRCNNX), Scope IS, Reuse Check (перевикористання umat_ops/acceleration/StreamSceneState — нових менеджерів нема). §2.1 entities: Texture Pool / Compute Dispatch / Shader Cache / Pipeline Executor → **Resident Chain Executor / Persistent GPU State / Smooth-Crop Guard / Startup Self-Test**. §2.2 optimized flow → цільовий покадровий потік (CPU-прелюдія → 1 upload → [2]–[8] → uint8-readback). Підстава: spike gpu_fft (нема zero-copy інтеропу між GPU-API з Python) |
| 2026-06-10 | **§3.1.10 +2 deblur-кандидати** (developer-приоритезовано після обговорення доцільності R-L): (1) **R-L warm-start** — ініціалізація ітерацій деблюреним попереднім кадром статичної сцени (~3-5× очікувано, неміряне; CPU-альтернатива GPU-порту, закритому гейтом у PL_PO 6e); (2) **deblur full-skip** — кешований результат, коли вхід деблюру (вихід EMA) між кадрами не змінився понад поріг. Обидва opt-in (не bit-exact, історія-залежні), скидання на scene_change, бенчмарк-гейт перед реалізацією |
| 2026-07-10 | **R-L warm-start закрито бенчмарк-гейтом** (§3.1.10, без коду): виміряний виграш **1.01× < 2×**. Ключова знахідка — передумова хибна: auto-stop сходиться за **2–3 ітерації вже від плаского старту** по всій сітці (α 0.5–8 × PSF σ 1–3.5 × шум 0.003–0.01), а не ~10; warm-start економить ≤1 ітерацію і додає дрейф ланцюга (max\|Δ\| 0.75 vs flat-еталон). Третє підтвердження правила `hotpath-shape-derived-cache` (measure-first: 6e 1.01×, deblur-copies 2026-06-07, тепер warm-start). Наслідок для §3.1.10: CPU-важіль деблюру — **deblur full-skip** (R-L @2 ітерації все одно ~60 мс/кадр @640×480 — 5 повнокадрових FFT-згорток, скіп прибирає всі). Бенчмарк: синтетичний статичний потік 30 кадрів, прототип-копія `_richardson_lucy` з warm-init |
| 2026-07-10 | **R-L warm-start: домір на реальному кадрі + відтворюваний харнес** ([tests/benchmark_rl_warmstart.py](../tests/benchmark_rl_warmstart.py), прецедент benchmark_mad_alternatives; попередній запис «1.01×» — синтетичний scratchpad-прототип, харнес міряє реальний кадр). Вердикт гейта підтверджено й **посилено**: на реальному кадрі (test/data/frame_00) при шумі 0.003–0.01 flat-start ганяє в середньому **5–16 ітерацій** (per-frame піки до 29; передумова «~10» частково справджується на реальному контенті — синтетична сітка це не ловила), але warm-start **регресує у 3 з 4 шумних конфігурацій до 0.12–0.34×** (четверта дає 1.4× — все одно < гейта): ітерації ростуть до капу 50, дрейф max\|Δ\| до 0.92 — критерій auto-stop міряє відхилення від поточного спостереження, тож різка попередня оцінка задовольняє його *повільніше*. Єдиний випадок на межі (нерозмита база, шум 0.001): ~2× із дрейфом 0.70 — не робастно (стабільні цитати — ітерації/дрейф; таймінги run-залежні). Висновок незмінний: код не пишеться; CPU-важіль — deblur full-skip, для якого шумні режими дають додатковий аргумент (flat-start R-L там коштує ~120–400 мс/кадр; відкинутий warm-шлях на капі 50 — до ~1.2 с) |
| 2026-07-10 | **Implementation increment «cv2-примітиви на гарячому шляху» (COMBO A+ зі spike [precorr_accum_30ms](./precorr_accum_30ms.spike.md))** — ціль розробника «precorr+accum ≤30 мс/кадр @640×480 на i5-6300U (без втрати кадрів)» **досягнута**: live 47+29→**16+11 мс**, fps обробки **11→29.8 = camera fps (нуль дропів)**. Зміни (§3.1.9-клас, вихід точний): WB-гейни й tone-luma-gain через `cv2.multiply`/`merge` (біт-у-біт ≡ numpy broadcast); EMA HARD-гейт у квадратній області + скалярний `addWeighted`+`copyTo` (gated біт-у-біт, blended ≤1e-7); `_lut_map` через `np.take(mode="clip")` (індекс-ідентично, санітизація збережена); `consume_input=` у `pre_correct_image` + float32 fast-path в `update()` (мінус 2 повнокадрові clip-копії). SOFT/disabled-гілки EMA і решта стратегій не змінені. Нове правило `numpy-broadcast-vs-cv2-primitives` (should). SP_PCR/SP_TAC v1.9 changelog-и. Тести: `test_cv2_primitive_swaps.py` (10), повна свита 318 green. Залишок швидкодії (COMBO B: uint8-LUT фолд WB, param-reuse N кадрів) — у беклозі, потреба відпала після досягнення цілі |
