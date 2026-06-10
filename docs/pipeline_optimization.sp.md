# Pipeline Processing Optimization — Specification  {#SP_PO}

> **Code:** SP_PO
> **Status:** draft
> **Created:** 2026-06-01
> **Updated:** 2026-06-01
>
> **Concept:** [C_PO](./pipeline_optimization.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: `Frame`, `PipelineConfig`, `StreamConfig`, `UpscaleConfig`, `ShaderRuntimeType`), [SP_DBL](./deblur.sp.md) (Wiener/Richardson-Lucy contracts that Level 0 optimizes)
> **Used by specs:** —
> **Plan:** — (PL_PO not yet created)
>
> Специфікація структур даних та контрактів для оптимізації обчислювального
> піпелайну [C_WUS]. Покриває чотири рівні: **Level 0** (CPU-side алгоритмічна
> оптимізація — landed), **Level 0.5** (CPU thread-паралелізм), **Level 1**
> (OpenCV UMat/OpenCL), **Level 2** (GPU-resident pipeline). Оптимізація **прозора
> для споживача**: той самий `run_pipeline()` дає еквівалентний результат (у межах
> числового допуску), але швидше. CPU fallback завжди доступний.

> **Прозорість API:** SP_PO не вводить нових стадій піпелайну і не змінює
> результат обробки поза числовим допуском (SP_PO_05_02). Усі структури нижче —
> це **конфігурація прискорення** та **внутрішні runtime-сутності**, а не нові
> кроки обробки даних.

## 01. Data Structures  {#SP_PO_01}

> Implements: [C_PO_02](./pipeline_optimization.concept.md#C_PO_02) (Domain Model),
> [C_PO_04_02](./pipeline_optimization.concept.md#C_PO_04_02) (API Surface)

### 01_01. OptimizationConfig  {#SP_PO_01_01}

Кореневий контейнер налаштувань прискорення. Опціональне поле `PipelineConfig`
та `StreamConfig` (SP_PO_01_14). `None` → усе типово (Level 0 завжди активний як
реалізація; 0.5/1/2 вимкнені) — поведінка біт-у-біт як до C_PO.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| cpu_parallelism | CpuParallelismConfig | no | default | — | Level 0.5 — CPU thread-паралелізм (SP_PO_01_02) |
| gpu | GpuAccelerationConfig | no | default | — | Level 1+2 — GPU прискорення (SP_PO_01_04) |
| numerical_validation | NumericalValidationConfig | no | default | — | Перевірка еквівалентності GPU/CPU (SP_PO_01_13) |

Invariants:
- Level 0 (CPU FFT-бекенд + кеші, SP_PO_01_12) не керується цим конфігом — це базова
  реалізація стадій, завжди активна. `OptimizationConfig` керує лише рівнями 0.5/1/2.
- `cpu_parallelism.enabled == false AND gpu.mode == OFF` → детермінований однопотоковий
  CPU-шлях (еквівалент відсутності `OptimizationConfig`).

### 01_02. CpuParallelismConfig  {#SP_PO_01_02}

> Implements: [C_PO_01_01](./pipeline_optimization.concept.md#C_PO_01_01) (Level 0.5),
> [C_PO_03_01_06](./pipeline_optimization.concept.md#C_PO_03_01_06)

Конфігурація CPU thread-паралелізму. **Opt-in** (default off) — щоб типова поведінка
лишалася детермінованою та біт-ідентичною однопотоковій.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Чи увімкнений CPU-паралелізм |
| max_workers | int or null | no | null | null → auto (= cpu_count); ≥ 1 | Розмір пулу потоків верхнього рівня |
| default_grain | ParallelGrain | no | AUTO | — | Зернистість за замовчуванням для стадій без override |
| per_stage | map<PipelineStage, ParallelGrain> | no | {} | ключі ∈ SP_PO_01_15 | Per-stage перевизначення зернистості |
| tile_size | int | no | 256 | 64..1024; для TILE grain | Сторона блоку (px) при тайленні |
| min_parallel_pixels | int | no | 262144 | ≥ 0 | Поріг: нижче цього розміру стадія рахується однопотоково (overhead guard) |

Invariants:
- `enabled == false` → решта полів ігноруються; усі стадії однопотокові.
- `max_workers` після резолву ∈ [1, cpu_count]; `1` фактично вимикає паралелізм.
- `tile_size` застосовний лише до `TILE` grain; для CHANNEL/FRAME ігнорується.
- Зміна `CpuParallelismConfig` **не змінює результат** поза числовим допуском
  (SP_PO_05_02) — паралелізм лише розподіляє ту саму роботу.

### 01_03. ParallelGrain  {#SP_PO_01_03}

Зернистість CPU-паралелізму для стадії.

| Value | Meaning | Застосовність |
|-------|---------|---------------|
| OFF | Однопотоково | Будь-яка стадія |
| CHANNEL | Паралелізм по каналах R/G/B | Поканальні стадії (Wiener, R-L, FFT-фільтри) |
| FRAME | Паралелізм по кадрах | Batch-режим (кадри незалежні) |
| TILE | Тайлення з halo = радіус фільтра/PSF | Лише **локальні** операції (Gaussian/bilateral, median, banding, sharpen, per-iter R-L blur) |
| AUTO | Обирається `SelectGrain` (SP_PO_02_04) за локальністю операції, розміром, кількістю кадрів та воркерів | Будь-яка стадія |

Invariants:
- `TILE` заборонений для глобальних частотних операцій (FFT, Wiener-деконволюція) —
  `SelectGrain`/валідація (SP_PO_03_02) деградує його до `CHANNEL`/`OFF` із warning.

### 01_04. GpuAccelerationConfig  {#SP_PO_01_04}

> Implements: [C_PO_01_01](./pipeline_optimization.concept.md#C_PO_01_01) (Level 1, Level 2)

Конфігурація GPU-прискорення (Level 1 = UMat/OpenCL, Level 2 = GPU-resident).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| mode | GpuMode | yes | OFF | — | Глобальний режим GPU-прискорення (SP_PO_01_05) |
| per_stage | map<PipelineStage, GpuStageBackend> | no | {} | ключі ∈ SP_PO_01_15 | Per-stage перевизначення бекенду |
| runtime_preference | ShaderRuntimeType | no | AUTO | reuse SP_WUS | Бажаний shader runtime для RESIDENT (OPENGL_GLSL/VULKAN_WGPU/AUTO) |
| vram_budget_mb | int or null | no | null | null → auto-detect; ≥ 64 | Верхня межа VRAM під Texture Pool |
| allow_fallback | bool | no | true | — | Дозволити деградацію до нижчого рівня/CPU при недоступності |

Invariants:
- `mode == OFF` → жодна стадія не йде на GPU незалежно від `per_stage` (глобальний вимикач).
- `allow_fallback == false AND` обраний бекенд недоступний → помилка `GPU_BACKEND_UNAVAILABLE`
  (SP_PO_02_02), а не тихий CPU-шлях.
- `runtime_preference` діє лише для бекенду `RESIDENT`; для `UMAT` ігнорується (OpenCL через OpenCV).

### 01_05. GpuMode / GpuStageBackend  {#SP_PO_01_05}

**GpuMode** (глобальний режим):
| Value | Meaning |
|-------|---------|
| OFF | Лише CPU (рівні 0/0.5) |
| AUTO | Найкращий доступний: RESIDENT → UMAT → CPU (за `GpuCapabilities`) |
| UMAT | Level 1 — OpenCV UMat/OpenCL |
| RESIDENT | Level 2 — GPU-resident shader pipeline |

**GpuStageBackend** (per-stage override): `AUTO | CPU | UMAT | RESIDENT` — та сама семантика
для окремої стадії; `AUTO` успадковує рішення від глобального `mode`.

### 01_06. TextureDescriptor  {#SP_PO_01_06}

> Implements: [C_PO_02_01](./pipeline_optimization.concept.md#C_PO_02_01) (Texture Pool)

Ключ ідентифікації GPU-текстури в пулі.

Fields:
| Field | Type | Required | Constraints | Description |
|-------|------|----------|-------------|-------------|
| stage | PipelineStage | yes | ∈ SP_PO_01_15 | Стадія-власник проміжного результату |
| width | int | yes | ≥ 1 | Ширина в пікселях |
| height | int | yes | ≥ 1 | Висота в пікселях |
| channels | int | yes | ∈ {1, 2, 4} | 1=luma/real, 2=complex (FFT), 4=RGBA |
| dtype | enum(F32, F16) | yes | — | Формат компонента |

Invariants:
- `TextureDescriptor` є **value-ключем** (рівність за всіма полями); два дескриптори з
  однаковими полями адресують один клас текстур у пулі.

### 01_07. TextureHandle  {#SP_PO_01_07}

Посилання на конкретну GPU-текстуру, видане пулом.

Fields:
| Field | Type | Description |
|-------|------|-------------|
| id | int | Унікальний ідентифікатор у межах пулу |
| descriptor | TextureDescriptor | Опис текстури |
| state | enum(FREE, BUSY) | Поточний стан (SP_PO_04_02) |

Invariants:
- `id` незмінний від виділення до інвалідації.
- Текстура в стані `BUSY` не може бути видана повторно (`Acquire`).

### 01_08. ComputeProgram  {#SP_PO_01_08}

> Implements: [C_PO_02_01](./pipeline_optimization.concept.md#C_PO_02_01) (Shader Cache, Compute Dispatch)

Скомпільована шейдерна програма.

Fields:
| Field | Type | Description |
|-------|------|-------------|
| program_hash | string | Хеш конфігурації: H(shader_source, texture_formats, uniform_layout) |
| backend | ShaderRuntimeType | Runtime, для якого скомпільовано (OPENGL_GLSL / VULKAN_WGPU) |
| handle | opaque | Непрозоре посилання на GPU-програму (FBO program / SPIR-V pipeline) |

Invariants:
- `program_hash` детермінований і не залежить від розміру кадру **поза** тими полями, що
  входять у хеш (формати/uniform layout) — зміна лише вмісту текстури не інвалідує програму.

### 01_09. ShaderCache  {#SP_PO_01_09}

Кеш скомпільованих програм за `program_hash`.

Fields:
| Field | Type | Constraints | Description |
|-------|------|-------------|-------------|
| entries | map<string, ComputeProgram> | — | hash → program |
| max_entries | int | ≥ 1; default 64 | Межа кешу; при переповненні — LRU-витіснення |

Invariants:
- Промах кешу → компіляція + вставка; влучення → повернення без перекомпіляції.
- Інваліднення за зміни розміру кадру **не потрібне** (розмір не входить у hash напряму,
  лише формати) — пор. [C_PO_03_02](./pipeline_optimization.concept.md#C_PO_03_02).

### 01_10. StageTiming  {#SP_PO_01_10}

> Implements: [C_PO_04_02](./pipeline_optimization.concept.md#C_PO_04_02) (Pipeline timing report)

Розклад часу однієї стадії.

Fields:
| Field | Type | Constraints | Description |
|-------|------|-------------|-------------|
| stage | PipelineStage | ∈ SP_PO_01_15 | Стадія |
| backend | enum(CPU, CPU_PARALLEL, UMAT, RESIDENT) | — | Фактично використаний бекенд |
| grain | ParallelGrain | — | Для CPU_PARALLEL; інакше OFF |
| compute_ms | float | ≥ 0 | Час обчислень |
| transfer_ms | float | ≥ 0 | Час CPU↔GPU трансферів (0 для CPU/CPU_PARALLEL) |
| total_ms | float | ≥ 0; ≥ compute_ms | Сумарний час стадії |

### 01_11. PipelineTimingReport  {#SP_PO_01_11}

Зведений звіт продуктивності прогону.

Fields:
| Field | Type | Constraints | Description |
|-------|------|-------------|-------------|
| stages | list<StageTiming> | — | Per-stage розклад у порядку виконання |
| total_ms | float | ≥ 0 | Загальний час піпелайну |
| total_transfer_ms | float | ≥ 0 | Сумарний час трансферів |
| upload_count | int | ≥ 0 | Кількість CPU→GPU завантажень |
| readback_count | int | ≥ 0 | Кількість GPU→CPU зчитувань |

Invariants:
- Для повністю GPU-resident прогону (Level 2, усі стадії RESIDENT): `upload_count == 1`
  та `readback_count == 1` — пор. [C_PO_03_01_04](./pipeline_optimization.concept.md#C_PO_03_01_04)
  (Pattern 4). За гібридного режиму ці лічильники зростають на кожен CPU↔GPU перехід.

### 01_12. Level-0 Cached Spectra (landed)  {#SP_PO_01_12}

> Implements: [C_PO_01_01](./pipeline_optimization.concept.md#C_PO_01_01) (Level 0).
> Optimizes [SP_DBL_02](./deblur.sp.md) Wiener/Richardson-Lucy contracts. Реалізовано в
> `restoration.py` (commit 9fd508a) — специфікується тут пост-фактум як інваріанти.

**WienerFilterCache** — кеш частотного фільтра Wiener:
| Field | Type | Constraints | Description |
|-------|------|-------------|-------------|
| key | (kernel_bytes, shape, snr_rounded) | snr округлений до 6 знаків | Ключ: ядро + форма зображення + SNR |
| value | packed array (H, W, 2) F32 | cv2-packed real/imag | Фільтр `H = conj(K)/(|K|² + 1/snr)` |
| max_entries | int | 8; clear-on-overflow | Межа кешу |

**RLConvolver** — попередньо обчислені спектри ядра R-L:
| Field | Type | Description |
|-------|------|-------------|
| kernel_fft | complex spectrum at fixed fft size | Спектр PSF |
| mirror_fft | complex spectrum at fixed fft size | Спектр дзеркаленого PSF |
| fft_shape | (H', W') | next-fast-len padded форма |

Invariants:
- **Інваріантність до вмісту:** Wiener-фільтр `H` залежить лише від (kernel, shape, snr),
  не від пікселів → кешується раз і перевикористовується між кадрами стрім-режиму.
- **Стабільність спектрів ядра:** R-L виконує ті самі 2 згортки (з PSF та дзеркальним PSF)
  кожну ітерацію → `kernel_fft`/`mirror_fft` обчислюються раз і перевикористовуються в усіх
  ітераціях; змінюється лише спектр зображення.
- **Числова еквівалентність:** результат Level-0 шляху ≡ референсу (numpy.fft / scipy
  `fftconvolve(mode="same")`) у межах ≤1e-4 (float32). FFT-бекенд: `cv2.dft` для Wiener та
  `measure_focus`, `scipy.fft` (pocketfft, багатопотоковий) для R-L.

### 01_13. NumericalValidationConfig / NumericalValidationReport  {#SP_PO_01_13}

> Implements: [C_PO_04_02](./pipeline_optimization.concept.md#C_PO_04_02) (Numerical validation),
> [C_PO_03_02](./pipeline_optimization.concept.md#C_PO_03_02) (precision divergence)

**NumericalValidationConfig:**
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Запускати разову перевірку GPU↔CPU на тестовому зображенні |
| float_tolerance | float | no | 1e-4 | > 0 | Допуск для float32 шляхів |
| uint8_tolerance_lsb | int | no | 1 | ≥ 0 | Допуск для 8-bit виходу (LSB) |
| on_failure | enum(WARN, FALLBACK, RAISE) | no | WARN | — | Дія при перевищенні допуску |

**NumericalValidationReport:**
| Field | Type | Description |
|-------|------|-------------|
| per_stage | map<PipelineStage, float> | max abs diff GPU vs CPU на стадію |
| max_abs_diff | float | Максимум по всіх стадіях |
| tolerance_used | float | Застосований допуск |
| passed | bool | `max_abs_diff ≤ tolerance_used` |

### 01_14. GpuCapabilities  {#SP_PO_01_14}

> Implements: [C_PO_04_02](./pipeline_optimization.concept.md#C_PO_04_02) (GPU capabilities query),
> [C_PO_03_01_05](./pipeline_optimization.concept.md#C_PO_03_01_05) (capability negotiation)

Результат опитування GPU при ініціалізації.

Fields:
| Field | Type | Description |
|-------|------|-------------|
| opencl_available | bool | Чи доступний OpenCL (для UMAT/Level 1) |
| compute_shaders | bool | Чи підтримуються compute shaders (для RESIDENT/Level 2) |
| best_runtime | ShaderRuntimeType | Найкращий доступний runtime (AUTO-резолв: OPENGL_GLSL → VULKAN_WGPU → COMPAT) |
| vram_total_mb | int or null | Загальний VRAM (null якщо невизначено) |
| vram_free_mb | int or null | Вільний VRAM |
| max_texture_size | int or null | Максимальна сторона текстури |
| vendor | string or null | Виробник GPU |
| device_name | string or null | Назва пристрою |

Invariants:
- Редагований/серіалізований без секретів; кешується на час життя процесу (повторне
  опитування лише за явного запиту).

### 01_15. PipelineStage (key enum)  {#SP_PO_01_15}

Перелік стадій, що адресуються per-stage картами (`per_stage`) та timing-звітом.
Дзеркалить `PipelineStageFlags` (SP_WUS), плюс прискорювані під-операції:

| Value | Стадія C_WUS | Прискорювані операції |
|-------|--------------|-----------------------|
| MOTION | [3] Motion Analysis | phase correlation (FFT), MAE/SSIM reductions |
| ACCUMULATION | [4] Accumulation | subpixel align (warp/resize), IBP, fusion (mean/median/geometric/max-of-min) |
| RESTORATION | [5] DeBlur | Wiener (FFT), Richardson-Lucy (FFT-згортки) |
| UPSCALE | [6] Spatial Upscale | shader pipeline (denoise→upscale→sharpen) |
| FFT_FILTER | [7] FFT Filter | high-boost / homomorphic / bandpass |

> CAMERA_CONFIG / PRE_CORRECTION / AI_CORRECTION не входять у початковий набір
> прискорення (легкі або I/O-bound стадії) — додаються лише за наявності стейтового
> споживача (мінімальність).

## 02. Contracts  {#SP_PO_02}

> Implements: [C_PO_03](./pipeline_optimization.concept.md#C_PO_03) (Mechanisms),
> [C_PO_04_02](./pipeline_optimization.concept.md#C_PO_04_02)

### 02_01. ResolveAccelerationPlan  {#SP_PO_02_01}

Purpose: за `OptimizationConfig` + `GpuCapabilities` обчислити **EffectivePlan** —
конкретний бекенд та зернистість на кожну стадію (з урахуванням fallback).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| config | OptimizationConfig | yes | валідний (SP_PO_03) |
| capabilities | GpuCapabilities | yes | результат `QueryGpuCapabilities` |

Output:
| Field | Type | Description |
|-------|------|-------------|
| per_stage_backend | map<PipelineStage, {CPU, CPU_PARALLEL, UMAT, RESIDENT}> | Фактичний бекенд на стадію |
| per_stage_grain | map<PipelineStage, ParallelGrain> | Для CPU_PARALLEL стадій |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| GPU_BACKEND_UNAVAILABLE | обраний бекенд недоступний AND `allow_fallback == false` | Увімкнути fallback або змінити mode |

Processing logic (pseudocode):
    FUNCTION ResolveAccelerationPlan(config, caps):
        plan = {}
        FOR stage IN PipelineStage:
            backend = config.gpu.per_stage[stage] OR config.gpu.mode
            backend = NEGOTIATE(backend, caps)        // SP_PO_04_01
            IF backend == CPU AND config.cpu_parallelism.enabled:
                grain = config.cpu_parallelism.per_stage[stage] OR config.cpu_parallelism.default_grain
                IF grain == AUTO: grain = SelectGrain(stage, ...)   // SP_PO_02_04
                plan[stage] = (CPU_PARALLEL, grain)
            ELSE:
                plan[stage] = (backend, OFF)
        RETURN plan

### 02_02. ExecuteAccelerated  {#SP_PO_02_02}

Purpose: прозоро виконати піпелайн за EffectivePlan; результат еквівалентний CPU-шляху
в межах числового допуску.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| pipeline_config | PipelineConfig | yes | містить `optimization` (SP_PO_01_14 integration) |
| frames | list<Frame> | yes | ≥ 1 |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | Frame | Оброблений кадр (як у `run_pipeline` без C_PO) |
| timing | PipelineTimingReport | Розклад продуктивності |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| GPU_BACKEND_UNAVAILABLE | див. SP_PO_02_01 | — |
| SHADER_COMPILATION_FAILED | компіляція шейдера не вдалась AND fallback заборонений | Перевірити драйвер; увімкнути fallback |
| NUMERICAL_DIVERGENCE | validation enabled AND перевищено допуск AND `on_failure == RAISE` | Перевірити GPU-реалізацію стадії |

Invariants:
- **Прозорість результату:** для будь-якого валідного `EffectivePlan` вихід відрізняється
  від однопотокового CPU-еталона не більше ніж на допуск (SP_PO_05_02).
- При помилці GPU-стадії та `allow_fallback == true` — стадія тихо переходить на CPU,
  фіксується в `StageTiming.backend` та логі.

### 02_03. ParallelMap (Level 0.5)  {#SP_PO_02_03}

Purpose: розподілити роботу стадії між потоками за обраною зернистістю; склеїти результат.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| grain | ParallelGrain | yes | ≠ AUTO (резолвиться раніше) |
| op | callable(chunk) → chunk_result | yes | чиста функція над фрагментом |
| data | image or frame_list | yes | — |
| workers | int | yes | ∈ [1, cpu_count] |
| tile_size, halo | int | для TILE | halo = радіус фільтра/PSF |

Output: зібраний результат, ідентичний `op` над повними даними (у межах допуску).

Processing logic (pseudocode):
    FUNCTION ParallelMap(grain, op, data, workers, tile_size, halo):
        IF grain == OFF OR pixels(data) < min_parallel_pixels: RETURN op(data)
        chunks = SPLIT(data, grain, tile_size, halo)   // CHANNEL|FRAME|TILE
        results = THREAD_POOL(workers).map(op, chunks)
        RETURN MERGE(results, grain, halo)              // TILE: crop halo, stitch

Invariants:
- **Seam-free:** для `TILE`, halo ≥ радіус ядра гарантує відсутність швів — результат
  збігається з нетайленим у межах допуску (SP_PO_05_02).
- **Oversubscription guard:** якщо стадія вже виконується під GPU або всередині іншого
  паралельного рівня, внутрішній FFT-бекенд фіксується на 1 потік (SP_PO_04_03).

### 02_04. SelectGrain (AUTO)  {#SP_PO_02_04}

Purpose: для `grain == AUTO` обрати зернистість за локальністю стадії, розміром даних,
кількістю кадрів та воркерів.

Input: `stage`, `image_shape`, `frame_count`, `workers`, `is_local_op` (з таблиці локальності).

Output: `ParallelGrain ∈ {OFF, CHANNEL, FRAME, TILE}`.

Processing logic (pseudocode):
    FUNCTION SelectGrain(stage, shape, frame_count, workers, is_local_op):
        IF workers <= 1 OR pixels(shape) < min_parallel_pixels: RETURN OFF
        IF frame_count >= workers AND stage_is_per_frame(stage): RETURN FRAME   // найдешевше
        IF is_local_op: RETURN TILE
        IF stage_is_per_channel(stage): RETURN CHANNEL                          // глобальні FFT
        RETURN OFF

Invariants:
- Для глобальних частотних стадій (`MOTION` phase-corr, `RESTORATION` Wiener) ніколи не
  повертає `TILE`.

### 02_05. TexturePool.Acquire / Release (Level 2)  {#SP_PO_02_05}

Purpose: видати/повернути GPU-текстуру для проміжного результату.

Input (Acquire): `descriptor: TextureDescriptor`. Output: `TextureHandle` (state=BUSY).
Input (Release): `handle: TextureHandle`. Output: — (state→FREE).

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| VRAM_EXHAUSTED | немає вільної текстури AND виділення нової перевищує `vram_budget_mb` | Зменшити budget або перейти на гібрид/CPU |

Processing logic (pseudocode):
    FUNCTION Acquire(desc):
        free = pool[desc].find(state == FREE)
        IF free: free.state = BUSY; RETURN free
        IF allocated_mb + size(desc) > vram_budget_mb: RAISE VRAM_EXHAUSTED
        tex = ALLOCATE(desc); pool[desc].append(tex); tex.state = BUSY; RETURN tex

Invariants:
- Власник пулу — лише `PipelineExecutor` thread; інші потоки не виділяють/не звільняють
  ([C_PO_03_02](./pipeline_optimization.concept.md#C_PO_03_02)).
- Між кадрами текстури перевикористовуються без re-allocate (free-list).

### 02_06. ShaderCache.GetOrCompile (Level 2)  {#SP_PO_02_06}

Purpose: повернути скомпільовану `ComputeProgram` за специфікацією, компілюючи лише при промаху.

Input: `shader_source`, `texture_formats`, `uniform_layout`, `backend`.
Output: `ComputeProgram`.

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| SHADER_COMPILATION_FAILED | драйвер відхилив компіляцію | Retry зі спрощеним шейдером; інакше fallback CPU |

Invariants:
- Однаковий вхід → той самий `program_hash` → влучення кешу (без перекомпіляції).

### 02_07. ComputeDispatch.Execute (Level 2)  {#SP_PO_02_07}

Purpose: виконати шейдерну програму над вхідними текстурами, повернути текстуру-результат.

Input: `program: ComputeProgram`, `inputs: list<TextureHandle>`, `params: map`, `output: TextureDescriptor`.
Output: `TextureHandle` (результат, GPU-resident).

Invariants:
- Команди можуть **батчитися** без негайного flush; flush — лише перед readback або при
  заповненні черги ([C_PO_03_01_04](./pipeline_optimization.concept.md#C_PO_03_01_04) Pattern 5).
- Виходи лишаються на GPU; readback не виконується тут.

### 02_08. PipelineExecutor.ExecuteResident (Level 2)  {#SP_PO_02_08}

Purpose: виконати ланцюг стадій повністю на GPU з одним upload та одним readback.

Input: `plan: EffectivePlan` (стадії з backend=RESIDENT), `input_frame: Frame`.
Output: `output_frame: Frame`, `timing: PipelineTimingReport`.

Processing logic (pseudocode):
    FUNCTION ExecuteResident(plan, frame):
        tex_in = UPLOAD(frame)                       // upload_count = 1
        cur = tex_in
        FOR stage IN plan WHERE backend == RESIDENT:
            prog = ShaderCache.GetOrCompile(stage.shader_spec)
            out  = TexturePool.Acquire(stage.output_desc)
            cur  = ComputeDispatch.Execute(prog, [cur], stage.params, out)
        FLUSH()
        result = READBACK(cur)                        // readback_count = 1
        RELEASE_ALL()
        RETURN result, timing

Invariants:
- За суцільного RESIDENT-ланцюга: рівно 1 upload + 1 readback (SP_PO_01_11).
- Розрив ланцюга (стадія CPU/UMAT посеред RESIDENT) додає по одному readback+upload на межі;
  фіксується в `timing`.

### 02_09. QueryGpuCapabilities  {#SP_PO_02_09}

Purpose: опитати доступні GPU-бекенди при ініціалізації. Output: `GpuCapabilities`.
Re-uses існуючий `probe_shader_runtime` / `list_external_shader_runtimes` (shader_runtime.py).

Invariants:
- Не кидає виключень за відсутності GPU — повертає `opencl_available=false`,
  `compute_shaders=false`, `best_runtime=COMPAT`.

### 02_10. ValidateNumericalEquivalence  {#SP_PO_02_10}

Purpose: разово порівняти GPU- та CPU-шляхи стадії на тестовому зображенні.

Input: `cpu_fn`, `accel_fn`, `test_image`, `tolerance: NumericalValidationConfig`.
Output: `NumericalValidationReport`.

Processing logic (pseudocode):
    diff = max_abs(cpu_fn(test_image) − accel_fn(test_image))
    passed = diff <= tolerance.float_tolerance
    IF NOT passed: APPLY tolerance.on_failure   // WARN | FALLBACK(stage→CPU) | RAISE NUMERICAL_DIVERGENCE

### 02_11. BuildTimingReport  {#SP_PO_02_11}

Purpose: зібрати `PipelineTimingReport` з per-stage вимірів compute/transfer.
Output: `PipelineTimingReport`. Розширює наявний `processing_time_sec` (UpscaleResult/ComparisonReport, SP_WUS).

### 02_12. Level-0 Cached Filters (landed)  {#SP_PO_02_12}

> Документує вже реалізовані контракти `restoration.py` (commit 9fd508a).

- **WienerFilterPacked(kernel, shape, snr) → packed (H,W,2) F32** — кешований за
  (kernel_bytes, shape, snr); повертає той самий фільтр між кадрами (SP_PO_01_12).
- **RLConvolver(kernel, image_shape) → convolve(arr, mirror)** — замикає попередньо
  обчислені `kernel_fft`/`mirror_fft`; кожен виклик трансформує лише `arr`.

Invariants: див. SP_PO_01_12 (інваріантність до вмісту, числова еквівалентність ≤1e-4).

## 03. Validation Rules  {#SP_PO_03}

### 03_01. Config Validation  {#SP_PO_03_01}

- `OptimizationConfig` поля валідуються незалежно; невідомі ключі `per_stage` (поза
  SP_PO_01_15) → помилка валідації з переліком допустимих.
- `cpu_parallelism.max_workers`: null → cpu_count; інакше затискається у [1, cpu_count].
- `cpu_parallelism.tile_size ∈ [64, 1024]`; `min_parallel_pixels ≥ 0`.
- `gpu.vram_budget_mb`: null → auto-detect з `GpuCapabilities.vram_free_mb`; інакше ≥ 64.
- `gpu.mode == OFF` робить `gpu.per_stage` та `runtime_preference` фактично no-op (warning,
  якщо їх задано явно).

### 03_02. Grain Compatibility  {#SP_PO_03_02}

- `TILE` для стадій з глобальними частотними операціями (MOTION phase-corr, RESTORATION
  Wiener) → деградація до `CHANNEL` (якщо поканальна) або `OFF`, з warning
  `TILE_INCOMPATIBLE_GLOBAL_OP`.
- `FRAME` у стрім-режимі (один кадр на крок) → деградація до `CHANNEL`/`TILE`/`OFF`.
- `halo` для `TILE` обчислюється як радіус ядра/PSF стадії; якщо невідомий → `TILE`
  заборонений (деградація).

### 03_03. Backend Validation  {#SP_PO_03_03}

- `backend == UMAT` за `opencl_available == false` → fallback CPU (або
  `GPU_BACKEND_UNAVAILABLE` якщо `allow_fallback == false`).
- `backend == RESIDENT` за `compute_shaders == false` → спроба fragment-shader шляху;
  якщо й він недоступний → fallback CPU/UMAT за політикою.

## 04. State Transitions  {#SP_PO_04}

### 04_01. Backend Negotiation  {#SP_PO_04_01}

State diagram (на стадію):
    [requested] --negotiate(caps)--> [RESIDENT] --fail/allow_fallback--> [UMAT] --fail--> [CPU]
                                  \--unavailable, !allow_fallback--> (GPU_BACKEND_UNAVAILABLE)

Transition rules:
| From | To | Condition | Side effects |
|------|----|-----------|-------------|
| AUTO | RESIDENT | compute_shaders AND best_runtime ≠ COMPAT | — |
| AUTO | UMAT | NOT compute_shaders AND opencl_available | — |
| AUTO | CPU | ні GPU-можливостей | — |
| RESIDENT | UMAT/CPU | shader compile fail AND allow_fallback | StageTiming.backend оновлюється, лог |
| будь-який | (error) | бекенд недоступний AND NOT allow_fallback | RAISE GPU_BACKEND_UNAVAILABLE |

### 04_02. Texture Lifecycle  {#SP_PO_04_02}

State diagram:
    [ALLOCATED] --> [FREE] <--Acquire/Release--> [BUSY]
                      \--invalidate(size change)--> [DROPPED]

Transition rules:
| From | To | Condition | Side effects |
|------|----|-----------|-------------|
| FREE | BUSY | Acquire(descriptor match) | mark busy |
| BUSY | FREE | Release(handle) | back to free-list |
| FREE | DROPPED | invalidate: розмір кадру змінився | звільнення VRAM; lazy re-alloc нового розміру |

### 04_03. Oversubscription Guard  {#SP_PO_04_03}

> Implements: [C_PO_03_01_06](./pipeline_optimization.concept.md#C_PO_03_01_06) (limit 1)

Rule: одночасний паралелізм лише на одному рівні.
- Якщо `ParallelMap` активний на верхньому рівні (FRAME/CHANNEL/TILE pool) → внутрішній
  FFT-бекенд (pocketfft/cv2) фіксується `threads=1`.
- Якщо стадія йде на GPU → CPU worker pool для цієї стадії не запускається.
- Порушення (сумарна кількість активних потоків > cpu_count) — заборонене інваріантом
  (SP_PO_05_02 перевіряє).

## 05. Verification Criteria  {#SP_PO_05}

### 05_01. Functional Expectations  {#SP_PO_05_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| ResolveAccelerationPlan | GPU present, mode=AUTO | caps.compute_shaders=true | усі прискорювані стадії → RESIDENT |
| ResolveAccelerationPlan | No GPU, mode=AUTO | caps усе false | усі стадії → CPU (або CPU_PARALLEL якщо enabled) |
| ResolveAccelerationPlan | mode=UMAT, no OpenCL, fallback=false | — | GPU_BACKEND_UNAVAILABLE |
| ExecuteAccelerated | Transparent equivalence | будь-який валідний plan | вихід = CPU-еталон у межах допуску |
| ExecuteAccelerated | Shader fail + fallback | RESIDENT, compile fail | стадія → CPU, результат коректний, лог |
| ParallelMap | TILE seam-free | локальна op, halo=радіус | = нетайлений результат (допуск) |
| SelectGrain | Global op | RESTORATION Wiener, AUTO | ніколи TILE (CHANNEL або OFF) |
| TexturePool.Acquire | VRAM over budget | budget малий | VRAM_EXHAUSTED |
| ShaderCache.GetOrCompile | Cache hit | той самий spec двічі | друга компіляція не виконується |
| ExecuteResident | Single readback | усі стадії RESIDENT | upload_count=1, readback_count=1 |
| QueryGpuCapabilities | No GPU | — | не кидає; COMPAT, усе false |
| ValidateNumericalEquivalence | Divergence + RAISE | штучна розбіжність | NUMERICAL_DIVERGENCE |

### 05_02. Invariant Checks  {#SP_PO_05_02}

| Invariant | Verification method |
|-----------|-------------------|
| **Числова еквівалентність** GPU/0.5 vs CPU | max abs diff ≤ 1e-4 (float32) / ≤ 1 LSB (uint8) на тестовому зображенні. **Виняток:** UMat FFT-шляхи (`cv2.dft`/Wiener на OpenCL) використовують послаблений поріг ≤ 1e-3 — крос-вендорний OpenCL FFT не дає 1e-4 (PL_PO Phase 5b) |
| Level-0 ≡ референс numpy.fft | порівняти `_wiener_deblur`/`_richardson_lucy` з numpy-еталоном (≤1e-4) |
| Прозорість результату | `ExecuteAccelerated` вихід = `run_pipeline` без `optimization` (допуск) |
| TILE seam-free | різниця тайленого vs нетайленого = 0 у внутрішніх пікселях, ≤ допуск на межах |
| Oversubscription | замір: пік активних потоків ≤ cpu_count при будь-якій конфігурації |
| Cache hit (Wiener/RL/Shader) | лічильник компіляцій/обчислень фільтра не зростає за стабільних (kernel,shape,snr) |
| Single readback | `readback_count == 1` для суцільного RESIDENT-ланцюга |

### 05_03. Integration Scenarios  {#SP_PO_05_03}

| Scenario | Preconditions | Steps | Expected result |
|----------|--------------|-------|-----------------|
| Стрім із CPU-паралелізмом | `cpu_parallelism.enabled`, multi-core | Запустити стрім, deblur on | той самий вихід, нижчий per-frame час; потоки ≤ cpu_count |
| Гібрид GPU/CPU при браку VRAM | малий vram_budget | Запустити full pipeline | частина стадій RESIDENT, частина CPU; коректний результат; readback>1 |
| Деградація без GPU | headless/no-GPU CI | mode=AUTO | усе на CPU, тести проходять, без помилок |
| Hot-update стрім-конфіга | стрім активний | змінити `optimization` через `/api/stream/update` | новий plan застосовано без рестарту |

### 05_04. Edge Cases and Boundaries  {#SP_PO_05_04}

| Case | Input | Expected behavior |
|------|-------|-------------------|
| FFT не-степінь-2 | W,H не 2^n | padding до next-fast-len, crop після (як Level 0) |
| Зміна розміру кадру в стрімі | resolution change | Texture Pool invalidate старого розміру; Shader Cache валідний |
| `max_workers=1` | enabled, 1 worker | фактично OFF — однопотоково |
| Дуже малий кадр | pixels < min_parallel_pixels | OFF незалежно від grain |
| `mode=OFF` із заданим `per_stage` | суперечливий конфіг | per_stage ігнорується, warning |
| Compute shaders відсутні (ES/WebGL) | RESIDENT requested | fragment-shader render-to-texture шлях |

## 06. Reversibility  {#SP_PO_06}

### 06_01. Rollback Strategy  {#SP_PO_06_01}

| Aspect | Rollback approach |
|--------|-------------------|
| Data/state changes | `OptimizationConfig` — опціональне поле; видалення/`None` → детермінований однопотоковий CPU. Жодних персистентних даних. |
| Level 0 (landed) | Кеші (Wiener/RL) — суто прискорення; очищення кешів або повернення до numpy.fft не змінює результат (еталон). |
| Level 0.5 | `enabled=false` → однопотоково; зняття коду пулу потоків не впливає на інші рівні. |
| Level 1 (UMat) | `mode≠UMAT` → numpy-шлях; UMat-обгортки незалежні per-stage. |
| Level 2 (resident) | Окремий `PipelineExecutor`; вимкнення (`mode≠RESIDENT`) повертає per-stage CPU/UMAT без впливу на решту. Texture Pool/Shader Cache звільняються при teardown. |
| Dependent specs | SP_WUS (інтеграція через `PipelineConfig.optimization`), SP_DBL (Level 0 інваріанти). Видалення поля → дефолтна поведінка; SP_DBL контракти незмінні. |
| External contracts | API `/api/pipeline/*`, `/api/stream/update` — `optimization` опціональний; відсутність = поточна поведінка. Timing report — адитивне розширення. |

Мінімальний безпечний стан: `OptimizationConfig=None` (або відсутнє) — піпелайн працює як до C_PO (Level 0 лишається як базова реалізація стадій).

## 07. Design Decisions  {#SP_PO_DEC}

### DEC_01 — Числовий допуск еквівалентності GPU/CPU  {#SP_PO_DEC_01}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Який допуск вважати "еквівалентним результатом" для прискорених шляхів?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — ≤1e-4 float32 / ≤1 LSB uint8 | Узгоджено з C_PO_01_02; практично непомітно візуально |
| B — біт-у-біт | Недосяжно для GPU FP та різних FFT-бекендів |

**Decision:** A.
**Rationale:** GPU FP та різні FFT-бекенди не дають біт-ідентичності; допуск з C_PO_01_02 — найжорсткіший досяжний без втрати продуктивності.
**Rejected because:** B недосяжний для крос-вендорного GPU.

### DEC_02 — Модель конфігурації CPU-паралелізму  {#SP_PO_DEC_02}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Один глобальний рівень паралелізму чи per-stage вибір зернистості?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — per-stage grain map + AUTO + default | Гнучкість; відповідає C_PO_03_01_06 ("вибірково, за вимірюванням") |
| B — один глобальний grain | Простіше, але не враховує різну локальність стадій |

**Decision:** A — `default_grain` + `per_stage` overrides + `AUTO` резолвер.
**Rationale:** Локальність операцій різна (TILE для локальних, CHANNEL/FRAME для глобальних) — єдиний grain був би неоптимальним; AUTO дає розумний дефолт.
**Rejected because:** B ігнорує різницю локальності.

### DEC_03 — Форма конфігурації GPU-бекенду  {#SP_PO_DEC_03}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Незалежні per-level прапорці чи єдиний enum режиму + per-stage override?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — `mode` enum (OFF/AUTO/UMAT/RESIDENT) + per_stage override | Один зрозумілий глобальний перемикач + точкове налаштування; чисте AUTO-degradation |
| B — окремі булеві `use_umat`, `use_resident` per stage | Комбінаторно неоднозначно (обидва true?), важче валідувати |

**Decision:** A.
**Rationale:** Рівні впорядковані за можливостями (RESIDENT > UMAT > CPU) — enum природно кодує цей порядок і AUTO-fallback; per_stage покриває інкрементальне впровадження (C_PO_01_02).
**Rejected because:** B створює суперечливі комбінації без чіткого порядку деградації.

### DEC_04 — Точка інтеграції OptimizationConfig  {#SP_PO_DEC_04}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Куди прикріпити `OptimizationConfig`?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — опціональне поле `PipelineConfig.optimization` (+ `StreamConfig`) | Прозоро; `None` = поточна поведінка; hot-update у стрімі |
| B — окремий глобальний singleton/env | Прихований стан, погано тестується, не серіалізується з конфігом |

**Decision:** A.
**Rationale:** Узгоджено з наявним патерном конфігів (всі стадії — поля `PipelineConfig`); серіалізується, hot-updatable, легко rollback (`None`).
**Rejected because:** B вводить прихований глобальний стан.

### DEC_05 — Реалізація FFT на GPU (Level 2)  {#SP_PO_DEC_05}

> **Status:** resolved
> **Date:** 2026-06-10 (opened 2026-06-01)
> **Spike:** [gpu_fft.spike.md](./gpu_fft.spike.md)

**Question:** Як реалізувати 2D-FFT у GPU-resident шляху?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — ручні Stockham compute-shader проходи (log2(W)+log2(H) dispatch) | Крос-вендорно, повний контроль; більше коду |
| B — вбудована FFT GPU-бібліотеки/розширення | Менше коду; залежить від доступності на бекенді |
| C — fragment-shader render-to-texture (для ES/WebGL) | Працює без compute; повільніше |

**Decision:** B — вбудований OpenCL-шлях OpenCV: `cv2.dft`/`cv2.mulSpectrums`/`cv2.idft` поверх UMat (T-API) — розширення наявного Phase 5b UMat-шляху до резидентного ланцюга. Developer-approved 2026-06-10.
**Rationale:** Spike виміряв на цільовому GPU (RTX 2080 Ti): T-API dft виконується на OpenCL — 0.48 мс @640×480 / ~0.55 мс @1080p резидентно (steady-state; перші виклики на новому розмірі дорожчі через компіляцію кернела) проти 1.8 / 19.3 мс CPU, похибка ~1e-7 (допуск ≤1e-4); нуль нових залежностей; увесь FFT-ланцюг лишається в одному GPU-API з рештою UMat-ops. Супровідні вимоги до Level 2-контрактів: (1) **smooth-size guard** — обидва розміри 2/3/5-smooth, інакше тихий CPU-відкат ~40× (виміряно: 1913×1087 → 73 мс без жодної помилки); механізм — **crop до найбільшого smooth-розміру ≤ N** (рішення розробника 2026-06-10, заміняє pad-рекомендацію spike: кадри з камер і так стандартних розмірів, обрізання простіше й без крайових артефактів паддінгу); (2) одноразовий OpenCL dft **self-test при старті** (відомий NVIDIA-збій компіляції кернела на розмірностях ≳8000; також прогріває кернели цільового розміру). Escalation path для довільних розмірів/батчів: pyvkfft (VkFFT, OpenCL backend, активний, MIT) — через окремий pyopencl-контекст і копії на межі UMat.
**Rejected because:** A — готових WGSL/GLSL FFT-бібліотек не існує; ручний Stockham = багато коду без виграшу, поки OpenCL-шлях вкладається в бюджет. C — повільніший і так само ізольований. CUDA-шляхи (CuPy/torch/самозбірка cv2.cuda) — другий GPU-API без інтеропу з UMat/GL/wgpu + важкі залежності. Наслідок для Level 2: FFT-важкі стадії (RESTORATION Wiener, FFT_FILTER) живуть у OpenCL/UMat-зоні; shader_runtime (moderngl/wgpu) лишається для upscale-шейдерів — резидентний ланцюг не перетинає межу GPU-API (з Python zero-copy інтеропу між ними нема).

### DEC_06 — Default Level 0.5: opt-in чи auto-on  {#SP_PO_DEC_06}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Чи вмикати CPU-паралелізм за замовчуванням?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — opt-in (default off) | Детермінований, біт-ідентичний дефолт; паралелізм свідомо вмикається |
| B — auto-on на multi-core | Швидше "з коробки", але недетермінований дефолт, ризик oversubscription із внутрішнім FFT |

**Decision:** A — `enabled=false` за замовчуванням.
**Rationale:** Дефолтна поведінка має лишатися передбачуваною та біт-сумісною; oversubscription з уже багатопотоковим FFT-бекендом — реальний ризик (C_PO_03_01_06), тож вмикати свідомо.
**Rejected because:** B робить дефолт недетермінованим і ризикує деградацією через oversubscription.

## Changelog

| Date | Change |
|------|--------|
| 2026-06-10 | DEC_05 resolved = B (OpenCV T-API `cv2.dft/mulSpectrums/idft` на UMat) per spike [gpu_fft.spike.md](./gpu_fft.spike.md): виміряно OpenCL dft на RTX 2080 Ti (0.48 мс @640×480 резидентно, похибка 1e-7), тихий CPU-відкат на не-smooth розмірах (~40×). Нові вимоги Level 2: smooth-size guard + startup dft self-test; pyvkfft = escalation path |
| 2026-06-01 | Initial version — full SP_PO covering Levels 0–2: OptimizationConfig + CpuParallelism/Gpu/NumericalValidation configs, ParallelGrain/GpuMode enums, Texture Pool / Compute Dispatch / Shader Cache / Pipeline Executor entities (Level 2), timing report, GPU capabilities, Level-0 cached-spectra invariants (landed). 12 contracts, backend-negotiation + texture-lifecycle + oversubscription state machines, verification criteria, rollback per level. Design decisions DEC_01..06 (DEC_05 open — GPU FFT impl, resolves at PL_PO Level 2 phase) |
