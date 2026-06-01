# Pipeline Processing Optimization  {#C_PO}

> **Code:** C_PO
> **Status:** draft
> **Created:** 2026-05-21
> **Updated:** 2026-05-27
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** high
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** —
> **Spike:** —
> **Specification:** — (SP_PO not yet created — concept is still `draft`)
> **Plan:** — (PL_PO not yet created — concept is still `draft`)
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
| **Restoration (Wiener)** | 9 операцій FFT2/IFFT2 на зображення | O(W×H×log(W×H)) × 9 | CPU, numpy.fft |
| **Restoration (Richardson-Lucy)** | 2 FFT-згортки × ітерація × канал | O(iter × 3 × W×H×log(W×H)), iter=10-500 | CPU, scipy.fftconvolve |
| **Accumulation (IBP)** | N×warpAffine × 5 ітерацій | O(5 × N × output_pixels) | CPU, cv2.warpAffine |
| **Accumulation (subpixel align)** | warpAffine + Lanczos4 per frame | O(N × output_pixels) | CPU, cv2.warpAffine/resize |
| **Accumulation (max-of-min fusion)** | Попарні мінімуми O(n²) | O(n² × pixels) | CPU, numpy loops |
| **Motion (phase correlation)** | FFT cross-correlation | O(W×H×log(W×H)) | CPU, cv2.phaseCorrelate |
| **Shader runtime** | Bilateral filter, YCrCb conversion | O(pixels × filter²) | CPU fallback, cv2 |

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

**Мета C_PO:** усунути обидва класи втрат через два рівні оптимізації:

**Рівень 1 — OpenCV UMat (OpenCL):** мінімальні зміни коду. Заміна
`numpy.ndarray` на `cv2.UMat` в hot path. OpenCV автоматично виконує
операції на GPU через OpenCL (будь-який вендор: NVIDIA, AMD, Intel).
Більшість використовуваних операцій (`resize`, `warpAffine`,
`phaseCorrelate`, `GaussianBlur`, `bilateralFilter`, `dft`) мають
OpenCL-прискорені реалізації. Виграш ~70% при ~10% зусиль.

**Рівень 2 — GPU-resident pipeline (shader_runtime):** розширення
існуючого OpenGL/Vulkan runtime compute shaders для FFT, accumulation,
motion. Дані залишаються на GPU між стадіями (Texture Pool). Один readback
на виході піпелайну. Виграш ~95% при ~80% зусиль.

### 1.2. Design Constraints  {#C_PO_01_02}

| Constraint | Rationale |
|------------|-----------|
| Якість результату — первинна мета | Оптимізація не має погіршувати якість. Числова точність GPU-реалізацій має бути еквівалентною CPU-версіям (допуск ≤ 1 LSB для 8-bit, ≤ 1e-4 для float32) |
| Алгоритми з C_WUS незмінні | C_PO оптимізує реалізацію, не змінює алгоритмічну суть. Той самий вхід має давати еквівалентний результат |
| CPU fallback обов'язковий | Кожна GPU-оптимізація має CPU-альтернативу. Система працює без GPU, лише повільніше |
| Інкрементальне впровадження | Кожна оптимізація незалежна — можна впровадити одну стадію без решти |
| Shader runtime з C_WUS розширюється, не замінюється | Існуючий OpenGL/Vulkan/WGPU runtime — основа для нових обчислювальних шейдерів |
| libplacebo — джерело архітектурних рішень | Запозичуємо патерни управління ресурсами, не створюємо залежність від libplacebo як бібліотеки |

**Scope — що це IS:**
- Перенос обчислювально важких стадій піпелайну на GPU compute/fragment shaders
- Оптимізація шляху даних: мінімізація CPU↔GPU трансферів
- Архітектурні патерни з mpv/libplacebo для управління GPU-ресурсами
- Кількісне порівняння продуктивності до/після кожної оптимізації

**Scope — що це IS NOT:**
- Не зміна алгоритмів обробки (вони визначені в C_WUS)
- Не залежність від libplacebo як runtime-бібліотеки (лише запозичення ідей)
- Не SIMD/CPU-оптимізації (Cython, Numba) — фокус на GPU
- Не прив'язка до vendor-specific GPU API (CUDA, ROCm) — використовуємо кросс-вендорні рішення

**Rollback strategy:** кожна оптимізація — окремий шлях виконання з
прапорцем вибору. CPU fallback завжди доступний. Видалення будь-якої
GPU-оптимізації повертає стадію на CPU-реалізацію без впливу на інші.

**Reuse Check:** C_WUS має shader_runtime з підтримкою OpenGL GLSL та
Vulkan WGPU для стадії апскейлу (3 проходи: denoise → upscale → sharpen).
C_PO розширює цей runtime для обчислювальних задач інших стадій (FFT,
accumulation, motion), а також оптимізує шлях даних між стадіями.

## 2. Domain Model  {#C_PO_02}

### 2.1. Key Entities  {#C_PO_02_01}

```
┌────────────────────────────────────────────────────────────────────────┐
│                      GPU-Accelerated Pipeline                          │
│                                                                        │
│  ┌──────────┐   ┌──────────┐   ┌──────────┐   ┌──────────┐           │
│  │ Texture  │   │ Compute  │   │ Shader   │   │ Pipeline │           │
│  │ Pool     │   │ Dispatch │   │ Cache    │   │ Executor │           │
│  └────┬─────┘   └────┬─────┘   └────┬─────┘   └────┬─────┘           │
│       │              │              │              │                   │
│       ▼              ▼              ▼              ▼                   │
│  GPU-resident    Compile &     Reuse compiled  Orchestrate            │
│  intermediate    execute       shaders across  stages, manage         │
│  textures        compute       frames          data flow              │
│                  kernels                                               │
└────────────────────────────────────────────────────────────────────────┘
```

**Entities:**

| Entity | Responsibility |
|--------|---------------|
| **Texture Pool** | Управління пулом GPU-текстур для проміжних результатів між стадіями. Текстури виділяються при ініціалізації, перевикористовуються між кадрами. Ключ — (width, height, format, stage). Аналог FBO pool з libplacebo `pl_renderer` |
| **Compute Dispatch** | Компіляція та виконання обчислювальних шейдерів (compute shaders для Vulkan, fragment shaders для OpenGL). Абстрагує різницю між API. Приймає шейдерний код + текстури-входи + параметри, повертає текстуру-результат. Аналог `pl_dispatch` |
| **Shader Cache** | Кеш скомпільованих шейдерних програм за хешем конфігурації (розмір текстури, параметри, послідовність операцій). Уникає перекомпіляції при ідентичних конфігураціях між кадрами. Аналог pass cache з libplacebo |
| **Pipeline Executor** | Оркестрація стадій обробки з мінімальними трансферами. Визначає, які стадії виконуються на GPU, передає дані між ними через Texture Pool без readback на CPU. Один readback — на фінальному виході |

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

**Оптимізований потік (GPU-resident data path):**

```
Camera ──▶ [CPU→GPU] Upload raw frame to GPU texture (one transfer)
                │
                ▼
           [GPU] Color conversion (YUV→RGB→float32 in shader)
                │
                ├──────────────────────────────┐
                ▼                              ▼
           [GPU] Motion Analysis          [Texture Pool]
           (phase correlation via          stores frame
            GPU FFT, difference            for accumulation
            metrics in compute shader)     window
                │
                ▼
           [GPU] Accumulation
           (weighted sum / IBP via compute shader,
            warp via texture sampling with hardware interpolation)
                │
                ▼
           [GPU] Restoration (optional)
           (Wiener: FFT→multiply→IFFT in compute shader,
            R-L: iterative convolution loop on GPU)
                │
                ▼
           [GPU] Spatial Upscale
           (existing shader pipeline: denoise→upscale→sharpen)
                │
                ▼
           [GPU→CPU] Single readback of final result
                │
                ▼
           [CPU] Quality metrics, save
```

**Виграш:** замість N upload + N readback операцій на піпелайн (де N —
кількість стадій з GPU-частиною) — один upload на вході, один readback
на виході. Всі проміжні результати залишаються на GPU як текстури
в Texture Pool.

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

## 4. Integration Points  {#C_PO_04}

### 4.1. Dependencies  {#C_PO_04_01}

**Внутрішні:**
- [C_WUS](./webcam_upscale.concept.md) — алгоритми всіх стадій.
  C_PO реалізує ті самі алгоритми на GPU, CPU-версії з C_WUS стають fallback.
- Існуючий shader_runtime (C_WUS) — розширюється новими compute shaders
  та Texture Pool. Архітектура runtime (OpenGL/Vulkan абстракція) зберігається.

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

## Changelog

| Date | Change |
|------|--------|
| 2026-05-21 | Initial version — GPU acceleration, data path optimization, mpv/libplacebo patterns |
| 2026-05-21 | v1.1 — Two-level optimization: Level 1 (OpenCV UMat/OpenCL, cross-vendor, minimal changes) + Level 2 (GPU-resident shader_runtime pipeline). Removed CUDA dependency — cross-vendor only |
| 2026-05-27 | Fixed dangling cross-references: SP_PO / PL_PO were linked as if they existed; concept remains `draft` (spec/plan not yet authored) |
| 2026-06-01 | Level 0 (CPU-side FFT optimization) landed in `restoration.py` ahead of the GPU levels: Wiener via `cv2.dft` + cached filter, Richardson-Lucy reuses precomputed kernel spectra (scipy.fft), `measure_focus` via `cv2.dft` — ~2× on the deblur stage (720p), behavior-preserving (tests assert ≤1e-4 vs reference). Cheap CPU wins; GPU Levels 1–2 (UMat/OpenCL, shaders) still pending. Concept stays `draft` (SP_PO/PL_PO not authored) |
