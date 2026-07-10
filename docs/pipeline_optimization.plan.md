# Implementation Plan: Pipeline Processing Optimization  {#PL_PO}

> **Code:** PL_PO
> **Status:** in-progress
> **Created:** 2026-06-01
> **Updated:** 2026-06-10
>
> **Concept:** [C_PO](./pipeline_optimization.concept.md)
> **Specification:** [SP_PO](./pipeline_optimization.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md), [PL_DBL](./deblur.plan.md) (Level 0 optimizes its restoration code)
> **Used by plans:** —
>
> Інкрементальне впровадження оптимізації піпелайну за рівнями SP_PO: Level 0
> (CPU FFT — landed), Level 0.5 (CPU thread-паралелізм), Level 1 (UMat/OpenCL),
> Level 2 (GPU-resident). Кожен рівень незалежний; CPU fallback завжди доступний.

## Goal

Прискорити CPU-важкі стадії піпелайну без зміни результату (поза числовим допуском
≤1e-4), починаючи з уже наявних CPU-виграшів (Level 0) і CPU-паралелізму (Level 0.5),
із закладеним шляхом до GPU (Levels 1–2).

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Language | Python 3.11+ | Project standard |
| Config models | pydantic v2 `ModelBase` + `model_validator` | Узгоджено з `models.py` (всі конфіги стадій) |
| Concurrency (L0.5) | `concurrent.futures.ThreadPoolExecutor` | numpy/cv2/scipy відпускають GIL → справжній паралелізм; потоки уникають pickling-оверхеду процесів; відповідає [C_PO_03_01_06] (thread-level) та Scope IS NOT (без language-level переписувань). PL_PO_DEC_01 |
| Oversubscription guard | `cv2.setNumThreads(1)` + `scipy.fft.set_workers(1)` у воркерах | Уникнути вкладеного паралелізму FFT-бекенду під верхнім пулом ([SP_PO_04_03]) |
| FFT backends (L0, landed) | `cv2.dft` (Wiener/`measure_focus`), `scipy.fft` pocketfft (R-L) | Найшвидший крос-платформений CPU FFT; уже впроваджено (9fd508a) |
| Parallel helper location | новий модуль `src/webcam_upscale/parallel.py` | Централізує `ParallelMap`/`SelectGrain`/guard; стадії лише викликають. PL_PO_DEC_02 |
| GPU L1 | `cv2.UMat` / `cv2.ocl` | Крос-вендорний OpenCL через OpenCV ([C_PO] Level 1) |
| GPU L2 runtime | розширення `shader_runtime.py` (moderngl/wgpu) | Reuse наявного runtime ([C_PO] Reuse Check) |
| Applicable rules | `server-singleton`, `server-auto-restart` | Зупинити/перезапустити dev-сервер навколо bulk-edit стадій |

## Progress

- [x] Phase 0 — Level 0: CPU FFT backend + cached spectra (landed 9fd508a)
- [x] Phase 1 — Level 0.5: config models
- [x] Phase 2 — Level 0.5: parallel-execution helper (`parallel.py`) + unit tests
- [x] Phase 3 — Level 0.5: wire parallelism into stages (accumulation fusion; see finding)
- [x] Phase 4 — Level 0.5: timing report + integration tests
- [x] Phase 5 — Level 1: UMat/OpenCL — 5a foundation + 5b UMat hot-path wrappers wired into `run_pipeline` (pending review + live verify)
- [x] Phase 7 — Param-reuse + Scene-state axes, first increment (committed 6e0e983)
- [ ] Phase 6 — Level 2: GPU-resident stream pipeline — **перший інкремент landed 2026-06-10**: 6.0+6a+6b+6c(EMA)+6f+6h ✅, 6e закрито гейтом (1.01×<2×, scipy лишається); **6d landed 2026-06-10** (pre-correction hybrid, аналітичні оп замість LUT); відкрито 6g (розблоковано 6d), rolling/SUBPIXEL state, [8] рішення
- [x] Phase 8 — Fusion fix: MAX_OF_MIN O(N²)→O(N) на CPU (біт-точно `array_equal`, 213→77 мс @N=8 HR; 15 тестів)

## Phases

### Phase 0 — Level 0: CPU FFT backend + caches (`restoration.py`) [DONE]

**Depends on:** none
**Implements:** [SP_PO_01_12](./pipeline_optimization.sp.md#SP_PO_01_12), [SP_PO_02_12](./pipeline_optimization.sp.md#SP_PO_02_12)

Landed in commit 9fd508a (pre-dating PL_PO; documented here for completeness):
- Wiener via `cv2.dft` + cached packed filter `_WIENER_FILTER_CACHE`.
- Richardson-Lucy via `scipy.fft` (pocketfft) with precomputed kernel/mirror spectra (`_make_rl_convolver`).
- `measure_focus` via `cv2.dft`.
- Invariant: output ≡ numpy.fft reference within ≤1e-4 (tests assert).

### Phase 1 — Level 0.5: Config models (`models.py`) [DONE]

**Depends on:** none
**Implements:** [SP_PO_01_01](./pipeline_optimization.sp.md#SP_PO_01_01) (partial — cpu+validation), [SP_PO_01_02](./pipeline_optimization.sp.md#SP_PO_01_02), [SP_PO_01_03](./pipeline_optimization.sp.md#SP_PO_01_03), [SP_PO_01_13](./pipeline_optimization.sp.md#SP_PO_01_13), [SP_PO_01_15](./pipeline_optimization.sp.md#SP_PO_01_15)

What to create (in `models.py`):
| Entity | Purpose |
|--------|---------|
| `PipelineStage` (Enum) | MOTION, ACCUMULATION, RESTORATION, UPSCALE, FFT_FILTER ([SP_PO_01_15]) |
| `ParallelGrain` (Enum) | OFF, CHANNEL, FRAME, TILE, AUTO |
| `CpuParallelismConfig` (ModelBase) | enabled, max_workers, default_grain, per_stage, tile_size, min_parallel_pixels + validators |
| `NumericalValidationConfig` (ModelBase) | enabled, float_tolerance, uint8_tolerance_lsb, on_failure |
| `OptimizationConfig` (ModelBase) | cpu_parallelism + numerical_validation (gpu field added in Phase 5) |

Wiring:
- Add `optimization: OptimizationConfig | None = None` to `PipelineConfig` and `StreamConfig` ([SP_PO_DEC_04]).
- Default `None`/`enabled=false` → deterministic single-thread ([SP_PO_DEC_06]).

Notes:
- All fields from SP_PO_01_02/01_13 tables with defaults and validators (ranges per [SP_PO_03_01]).
- `gpu` field on `OptimizationConfig` deferred to Phase 5 (no consumer until Level 1) — minimality.

### Phase 2 — Level 0.5: Parallel-execution helper (`parallel.py`) [DONE]

**Depends on:** Phase 1
**Implements:** [SP_PO_02_03](./pipeline_optimization.sp.md#SP_PO_02_03) (ParallelMap), [SP_PO_02_04](./pipeline_optimization.sp.md#SP_PO_02_04) (SelectGrain), [SP_PO_04_03](./pipeline_optimization.sp.md#SP_PO_04_03) (oversubscription guard), [SP_PO_03_02](./pipeline_optimization.sp.md#SP_PO_03_02) (grain compatibility)

What to implement (new `src/webcam_upscale/parallel.py`):
- `select_grain(stage, shape, frame_count, workers, is_local_op) -> ParallelGrain` ([SP_PO_02_04]); never TILE for global ops.
- `parallel_map(grain, op, data, *, workers, tile_size, halo, min_parallel_pixels) -> result` ([SP_PO_02_03]):
  - CHANNEL: split last axis, map, restack.
  - FRAME: map over frame list.
  - TILE: split into overlapping tiles (halo), map, crop halo, stitch.
  - OFF / below `min_parallel_pixels`: call `op` directly.
- Oversubscription guard: context manager that sets `cv2.setNumThreads(1)` and `scipy.fft.set_workers(1)` inside worker scope, restores after ([SP_PO_04_03]).

Pseudocode sketch:
    def parallel_map(grain, op, data, *, workers, tile_size, halo, min_parallel_pixels):
        if grain == OFF or pixels(data) < min_parallel_pixels: return op(data)
        chunks = split(data, grain, tile_size, halo)
        with ThreadPoolExecutor(workers) as ex, _single_thread_backends():
            results = list(ex.map(op, chunks))
        return merge(results, grain, halo)

### Phase 3 — Level 0.5: Wire parallelism into stages [DONE]

**Depends on:** Phases 1, 2
**Implements:** [SP_PO_01_15](./pipeline_optimization.sp.md#SP_PO_01_15), [SP_PO_02_02](./pipeline_optimization.sp.md#SP_PO_02_02) (CPU_PARALLEL path), [SP_PO_03_02](./pipeline_optimization.sp.md#SP_PO_03_02)

**Done — ACCUMULATION fusion:** `_run_simple_fusion` (`accumulation.py`) runs the
per-pixel fusion reduction (mean/median/geometric/max-of-min) via
`parallel.parallel_tile_reduce` (TILE, halo=0 → bit-exact, [SP_PO_05_02]) when
`CpuParallelismConfig.enabled`. `run_pipeline` passes
`config.optimization.cpu_parallelism` (None → serial, unchanged). IBP stays serial
(global, not pixel-local). Highest-value target: max-of-min is O(n²) across frames.

**Finding — RESTORATION and MOTION offer little CPU-parallel benefit (left serial):**
| Stage | Why not parallelized at Level 0.5 |
|-------|-----------------------------------|
| RESTORATION (Wiener/R-L) | Deblur runs on **luma only** (1 channel) → CHANNEL grain is a no-op; R-L's iteration loop is sequential and its per-iter halo grows with iteration count → tiling not worthwhile. Already relies on multithreaded FFT backend (Level 0). |
| MOTION (phase correlation) | Operates on a single grayscale channel; MAE/SSIM reductions are cheap relative to the FFT. CHANNEL/TILE give negligible gain. |

→ FFT_FILTER (homomorphic/bandpass, per-channel on full RGB) remains a clean future
CHANNEL target; deferred to backlog (optional stage, only when enabled).

Notes:
- No result change beyond tolerance ([SP_PO_05_02]); single-thread path bit-identical to today (tests assert `array_equal`).

### Phase 4 — Level 0.5: Timing report + tests [DONE]

**Depends on:** Phase 3
**Implements:** [SP_PO_01_10](./pipeline_optimization.sp.md#SP_PO_01_10), [SP_PO_01_11](./pipeline_optimization.sp.md#SP_PO_01_11), [SP_PO_02_11](./pipeline_optimization.sp.md#SP_PO_02_11), [SP_PO_05](./pipeline_optimization.sp.md#SP_PO_05)

**Done:**
- `models.py`: `StageBackend`, `StageTiming`, `PipelineTimingReport` ([SP_PO_01_10/01_11]).
- `pipeline.py`: per-stage `compute_ms` recorded for MOTION/ACCUMULATION/RESTORATION/UPSCALE/FFT_FILTER via `_record_stage`; `PipelineTimingReport` attached to `PipelineExecutionResult.timing` ([SP_PO_02_11]). Accumulation backend tagged CPU_PARALLEL + grain when Level 0.5 enabled. CPU-only run → transfer/upload/readback = 0.
- Tests: helper-level in `tests/test_parallel.py` (seam-free TILE, CHANNEL/FRAME equivalence, never-TILE-for-global, worker clamp, guard, config validation); pipeline-level in `tests/test_pipeline.py` (timing report populated, CPU vs CPU_PARALLEL backend labelling). 110 pytest pass.

Note: AI_CORRECTION/PRE_CORRECTION not timed (outside the SP_PO_01_15 accelerated-stage set). `total_ms` = sum of measured stage times (sequential).

### Phase 5 — Level 1: UMat/OpenCL backend [IN PROGRESS]

**Depends on:** Phase 1
**Implements:** [SP_PO_01_04](./pipeline_optimization.sp.md#SP_PO_01_04), [SP_PO_01_05](./pipeline_optimization.sp.md#SP_PO_01_05), [SP_PO_01_14](./pipeline_optimization.sp.md#SP_PO_01_14), [SP_PO_02_01](./pipeline_optimization.sp.md#SP_PO_02_01), [SP_PO_02_09](./pipeline_optimization.sp.md#SP_PO_02_09), [SP_PO_03_03](./pipeline_optimization.sp.md#SP_PO_03_03), [SP_PO_04_01](./pipeline_optimization.sp.md#SP_PO_04_01)

**Phase 5a — Foundation [DONE]:**
- `models.py`: `GpuMode`/`GpuStageBackend` enums, `GpuAccelerationConfig`, `GpuCapabilities`; `gpu` field added to `OptimizationConfig`.
- `acceleration.py` (new): `query_gpu_capabilities` (cv2.ocl + reuse `list_external_shader_runtimes`; cached, never raises) and `resolve_acceleration_plan` → `EffectivePlan` with AUTO→RESIDENT→UMAT→CPU negotiation, fallback, and `GPU_BACKEND_UNAVAILABLE` ([SP_PO_04_01]). CPU stages with cpu-parallelism enabled → CPU_PARALLEL+grain.
- Tests: `tests/test_acceleration.py` (12) — negotiation matrix on synthetic caps, capability query, vram validation. Decision layer only — no hot-path change (dormant, like the Level 0.5 foundation).

**Phase 5b — UMat hot-path wrappers [DONE — pending review + live verify]:**
- `umat_ops.py` (new): `StageOps` (CPU identity) / `UMatOps` (OpenCL) share one cv2-op code path through every stage — only `to_device`/`to_host` differ; `UMatOps` tracks upload/readback/transfer_ms. `run_with_cpu_fallback` re-runs a UMAT stage on CPU on any `cv2.error` ([SP_PO_02_02]).
- Threaded `ops` into UPSCALE (resize + GaussianBlur), ACCUMULATION (`_align_on_hr_grid` resize+warpAffine, `_fuse_ibp` back-projection warps), RESTORATION Wiener (`_wiener_deblur` dft→mulSpectrums→idft). R-L (scipy/pocketfft) + `measure_focus` stay CPU (not cv2/UMat-amenable).
- `run_pipeline`: resolves the plan once (`query_gpu_capabilities` → `resolve_acceleration_plan` → `clamp_plan_to_implemented`), dispatches per-stage UMAT with CPU fallback + opt-in one-shot numerical validation ([SP_PO_02_10], `validate_numerical_equivalence`). UMAT ⊥ CPU_PARALLEL per oversubscription guard ([SP_PO_04_03]). Timing report now carries `transfer_ms`/`upload_count`/`readback_count`; `NumericalValidationReport` attached to `PipelineExecutionResult.validation`.
- RESIDENT (Level 2, unbuilt) degrades in place to UMAT (OpenCL) / CPU via `clamp_plan_to_implemented`.
- Tests: `tests/test_umat_ops.py` (18) — CPU-identity, UMat↔CPU op equivalence (≤1e-4, OpenCL-gated), CPU fallback on cv2.error, validation policy matrix (WARN/FALLBACK/RAISE), RESIDENT clamp, pipeline-level UMAT≡CPU transparency + backend/transfer tagging + validation report. 142 pytest pass.
- **StreamManager wiring [DONE]** — `_processing_loop` resolves the plan per-frame from `self.config.optimization` (hot-updatable) and dispatches DeBlur + Upscale through `run_with_cpu_fallback`; rolling EMA accumulation stays CPU. UI: `gpuMode` select (OFF/AUTO/UMAT) in the Pipeline section → `optimization.gpu.mode`, carried into both batch and stream configs by `buildPipelineConfig()`. Realises SP_PO_05_03 hot-update-stream scenario. Caveat: per-frame UMat transfer may not improve FPS on small frames.
- **Carry-over (Phase 3 review) still deferred:** no `scipy.fft` stage (RESTORATION R-L / MOTION) is CPU-parallelized in this increment, so the inside-the-worker `workers=` fix has no consumer yet — revisit if/when those stages get CHANNEL parallelism.

> **Carry-over from Phase 3 review:** when a `scipy.fft` stage (RESTORATION/MOTION) is
> parallelized under Level 0.5, limit scipy workers *inside the worker op* via the
> `workers=` arg, not via `single_thread_backends`' main-thread `set_workers(1)` context
> (not reliably thread-local across the pool). cv2's `setNumThreads(1)` guard is fine as-is.

### Phase 7 — Param-reuse + Scene-state axes (first increment) [DONE]

**Depends on:** — (orthogonal to Levels 0–2)
**Implements:** [C_PO_03_01_09..11](./pipeline_optimization.concept.md#C_PO_03_01_09), DEC_04=A / DEC_05=B / DEC_06=B (developer-approved 2026-06-10)

- **Copy sweep [DONE]** — `clip_image`/model-validators float32 fast-path (2 приховані копії/кадр), redundant `to_float32` у restoration/shader-compat, `dstack→cv2.merge` ×3, radial-mask cache (restoration + fft_filter), rolling-mean/weighted luma via dot, selective `_median_at` у known-defect replacement, `np.copyto` у block-detector EMA. Bit-exact (183 наявні тести зелені без змін).
- **Defect/banding throttle [DONE]** — `AdaptiveDefectState` (noise_detection.py): детекція раз на `adaptive_detection_interval` (нарешті споживається), між refresh-ами вибіркова заміна за кешованими координатами (статичний кадр → біт-у-біт із повною детекцією); banding-вектори кешуються (`banding_refresh_interval`, default 1 = off). Виміряно: 32.7→8.0 мс @640×480 (4.1×), 272→72 мс @1080p (int=10).
- **StreamSceneState [DONE]** — `scene_state.py` (DEC_04 A): rolling mean_luma/noise_sigma/focus_score/motion_ratio + `scene_change` (luma-jump, motion-spike, config-update, shape-change); wired у `_processing_loop` як інвалідація кешів (DEC_05 B) + `/api/stream/stats.scene_state`. Producers безкоштовні: noise_sigma — байпродукт MAD, focus — з revert-guard, motion_ratio — з блок-гейту.
- **Param smoothing [DONE]** — `PreCorrectionConfig.param_smoothing` (DEC_06 B, default 0.0 = bit-exact off): EMA по WB gains / tone p_eff+amplitude / levels-перцентилях; стан скидається на scene_change.
- Тести: tests/test_param_reuse.py (9) + tests/test_scene_state.py (5); 197 pytest.
- **Deferred у наступні інкременти:** JPEG-кеш per frame_number (multi-client encode), ROLLING_SUBPIXEL інкрементальна фузія, scene-state споживачі №2-4 (Wiener SNR з noise_sigma, PSF throttle, AI-гейтинг), LUT-кеш за квантованим vmax.

### Phase 6 — Level 2: GPU-resident stream pipeline (OpenCL/UMat zone) [IN PROGRESS]

> **Стан 2026-06-10 (другий інкремент):** 6.0 ✅, 6a ✅, 6b ✅, 6c ✅ (EMA; rolling/SUBPIXEL deferred),
> **6d ✅** (pre-correction hybrid: estimate/apply-спліт, аналітичні оп замість 256-LUT,
> tone-gain на лумі квантованій до референс-сітки — див. changelog. **Live-вимір
> (камера 640×480) спростував виграш на capture-роздільності**: RESIDENT 20-24 мс vs
> CPU 15-17 (фіксовані витрати ~20 кернелів + upload + minMaxLoc-sync) → доданий
> **size gate 0.6 MP** (`_PRECORR_RESIDENT_MIN_PIXELS`, streaming.py): виміряний
> crossover 0.81×@0.31 MP / 0.95×@0.52 / **1.30×@0.92** / 1.19×@2.07 — стадія [2] йде
> в резидентну зону лише від ~720p; нижче — CPU-шлях (чесний label, поведінка
> pre-6d). Еквівалентність ≤1.2e-3 ≤ 1/255 по матриці конфігурацій ВКЛЮЧНО з темними
> кадрами, CPU і UMat. Відома девіація: block-motion детектор у resident-режимі бачить
> прелюдію-кадр (до WB/tone), не скоригований — домен консистентний між кадрами,
> один перехідний кадр при hot-switch gpuMode),
> **6e ЗАКРИТО гейтом** (виміряно 1.01× @640×480 < 2× — scipy лишається; деталі нижче), 6f ✅
> (стадія [7] CPU+resident; [5] fft_enhance lишився CPU — follow-up), 6h ✅ (uint8-readback + JPEG-кеш).
> Відкрито: **6g (розблоковано 6d)**, rolling/SUBPIXEL resident state, [5] fft_enhance port.
> **[8] AI-корекція → backlog** (рішення розробника 2026-06-10): матиме власну окрему концепцію;
> GPU-порт поза scope Phase 6 (довідково: bilateral на OpenCL виміряно 2.7× повільніше за CPU).
>
> **Live A/B (6i, перший прохід, 640×480→1280×960 @ камера ~21 fps, hot-switch OK):**
> CPU 38.1 мс | UMAT per-stage 51.0 мс | RESIDENT 40.9 мс (з них transfer 4.9) —
> RESIDENT > UMAT на 10 мс (6b acceptance ✓); на малій роздільності CPU ще нарівні
> (виміряно й офлайн: 1080p→4K: CPU 265 / UMAT 423 / RESIDENT 246 мс).
>
> **6e gate-закриття (PL_PO_DEC_05):** прототип резидентного R-L (повний complex dft-ланцюг,
> кешовані спектри ядер, идентичність ≤2e-6) виміряно @640×480 luma 10 ітер: CPU (scipy) 98.0 мс,
> GPU 97.5 мс = **1.01×** (<2×). Профіль конволюції @675×500: pad 0.29 + dft 0.40 + mul 0.35 +
> idft+split 0.89 мс — Python-диспатч і дрібні кернели з'їдають виграш. @1080p було б ~3×, але
> deblur у стрімі працює ДО апскейлу на capture-роздільності. Рішення per DEC_05: фаза закрита,
> scipy лишається; re-open лише якщо deblur переїде на ≥1080p вхід.

**Depends on:** Phase 5 (UMat ops + acceleration plan), Phase 7 (StreamSceneState — invalidation hub)
**Implements:** [SP_PO_01_06..09](./pipeline_optimization.sp.md#SP_PO_01_06) (rework у 6.0), [SP_PO_02_05..08](./pipeline_optimization.sp.md#SP_PO_02_05) (rework у 6.0), [C_PO] Level 2
**Unblocked:** [SP_PO_DEC_05](./pipeline_optimization.sp.md#SP_PO_DEC_05) resolved 2026-06-10 = B (spike [gpu_fft.spike.md](./gpu_fft.spike.md)). Sub-phase breakdown затверджено 2026-06-10 (PL_PO_DEC_03/04/05).

**Мета:** перенести всю по-піксельну обробку стадій [2]–[8] live-стріму в одну
резидентну OpenCL/UMat-зону: **1 upload після CPU-прелюдії → весь ланцюг на GPU →
1 readback (uint8) перед JPEG-енкодом**. На CPU лишаються (архітектурні межі, не
борг): захоплення (V4L2), оцінка параметрів на субсемплах, вибіркова заміна
дефектів за кешованими координатами, decision-логіка/StreamSceneState (скаляри),
JPEG-енкод і API.

**Цільовий потік кадру:**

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

**Інваріанти (з DEC_05 + spike):** обидва розміри 2/3/5-smooth — інакше **crop**
до `getOptimalDFTSize`-floor на вході (рішення розробника 2026-06-10: crop, не pad);
одноразовий OpenCL dft self-test при старті стріму; будь-який `cv2.error` у
резидентному ланцюгу → CPU-кадр через `run_with_cpu_fallback` (деградація, не збій);
допуск GPU vs CPU ≤1e-3 (FFT-шляхи, SP_PO_05_02), інші оп ≤1e-4.

**Sub-phases** (кожна — окремий інкремент: tests → review → live verify; правило
`hotpath-shape-derived-cache` "measure before optimizing" = бенчмарк-гейт на вході
кожної підфази):

| # | Sub-phase | Зміст | Gate / acceptance |
|---|-----------|-------|-------------------|
| 6.0 | **Docs rework** | C_PO Level 2: одна OpenCL-зона замість shader-compute (DEC_03); SP_PO_01_06..09 + 02_05..08: TexturePool/ComputeProgram/ShaderCache (шейдерні сутності) → звузити до UMat-зони: `ResidentChainExecutor`, життєвий цикл персистентного GPU-стану (інвалідація через StreamSceneState scene_change/shape change), smooth-size-crop контракт, startup self-test контракт | Гейти Concept→Spec→Plan проходять; жодного контракту без споживача |
| 6a | **Ops vocabulary** (`umat_ops.py`) | Додати в `StageOps`/`UMatOps`: `add_weighted`, `multiply`, `divide`, `add`, `subtract`, `copy_to(mask)`, `lut`, `cvt_color`, `split`/`merge`, `convert_to`(dtype/scale), `log`, `exp`, `min`/`max`(clip), `bilateral_filter` — кожен із CPU-двійником | Unit-еквівалентність CPU≡UMat ≤1e-6 на кожен op; перевірка що LUT/copyTo(mask) реально мають OpenCL-шлях (бенчмарк, не припущення) |
| 6b | **Resident chain executor** (`streaming.py`) | `_processing_loop`: один `to_device` після CPU-прелюдії, UMat наскрізь без проміжних `to_host`; readback uint8 перед енкодом; per-stage timing із чесною атрибуцією transfer; smooth-crop guard + startup self-test; `GpuMode.RESIDENT` стає implemented (`clamp_plan_to_implemented` оновити, UI dropdown +RESIDENT) | Ланцюг [5]+[6] (вже UMat-able) резидентно: сумарний transfer = 1 up + 1 down (assert у тесті); live FPS ≥ поточного UMAT-режиму |
| 6c | **Accumulation resident state** | `_result_y/cr/cb` як персистентні UMat (життя = стрім, інвалідація на scene_change/shape); EMA через `add_weighted`; masked reset через `copy_to(mask-UMat)`; rolling mean/weighted через running-sum UMat (add/subtract краю вікна); вікно кадрів = кільцевий буфер попередньо виділених UMat. SUBPIXEL-фузії на GPU через min/max-мережі (**виміряно 2026-06-10, біт-точно**): MEDIAN — сортувальна мережа з `cv2.min`/`cv2.max` (Batcher для довільного N, кеш мережі по N; N=8 @HR 1280×960: 719→23.58 мс, 30×; N=5: 423→8.5 мс); MAX_OF_MIN ≡ по-піксельний **другий максимум** (доведено: max по парах min(fᵢ,fⱼ) = 2-га порядкова статистика) → O(N) два регістри замість O(N²) пар (CPU 195→59 мс, GPU resident 23.61 мс, 8×; збіг із MEDIAN-цифрою не копіпаст — обидві фузії bandwidth-bound із порівнянною кількістю проходів, виміряні окремо) | Біт-еквівалентність EMA ≤1e-4; MEDIAN/MAX_OF_MIN — `array_equal` vs np.median/поточної реалізації; пам'ять: window UMats ≤ `vram_budget_mb`; деградація на CPU при VRAM-тиску |
| 6d ✅ | **Pre-correction hybrid port** (DEC_04) | **Landed 2026-06-10.** Estimate/apply-спліт (pre_correction.py): прелюдія = CPU noise-кроки (dark, selective defect replace, MAD на throttle) + параметри реплеєм ланцюга на субсемплі (степить стан раз/кадр); apply = одне ops-тіло для CPU-фолбеку і резидентної зони. **Відхилення від літери плану (виміряне):** замість 256-entry uint8-LUT — аналітичні оп (`pow`/`polarToCart`-sin/`exp`/`compare`+`copyTo`): tone — luma-gain, який по-канальний LUT не виражає; WB-вихід >1 поза uint8-доменом; аналітика точніша (≤5e-4 vs LUT-шлях) і швидша. dark лишився в CPU-прелюдії (selective replace потребує dark-віднятих значень — порядок [a]→[b] спека). Слоти: `calib:flat`, `calib:banding` (increment-only generation), `ones:HxW`; flat/banding на refresh-кадрах — повністю CPU (медіани мають flat-скоригований вхід). Нові vocabulary-оп: pow/sin/compare | **Виконано:** еквівалентність ≤1.2e-3 (≤1/255) vs CPU-шлях — 8 конфігурацій + темні кадри (review-фікс: квантована лума для tone-gain), refresh+throttle, CPU і UMat; live-вимір → size gate 0.6 MP (резидентно лише ≥~720p: 1.30×@0.92 MP; @640×480 CPU швидший — лишається CPU); live verify: gate працює, чесні label, resident-акумуляція неушкоджена, hot-switch OK, логи чисті; 288 pytest |
| 6e | **R-L resident port** (DEC_05) | `_richardson_lucy` → повний complex `cv2.dft`-ланцюг: kernel/mirror спектри як кешовані UMat (по shape), ітерації `mul_spectrums`/`divide`/`multiply` без CPU-дотиків; luma-only як зараз | **Бенчмарк-гейт: виміряний виграш ≥2× @640×480, інакше фаза закривається з фіксацією результату** (очікування ~3-5× — неміряне); якість ≤1e-3 vs scipy-еталон |
| 6f | **FFT-фільтри на GPU** | `_apply_fft` (restoration) + `fft_filter.py`: np.fft → `cv2.dft`+`mul_spectrums`; радіальні маски/фільтри — кешовані UMat по (shape, params) (правило hotpath-shape-derived-cache); homomorphic через `cv2.log`/`cv2.exp`; high-boost через `gaussian_blur`+`add_weighted` | Еквівалентність ≤1e-3; стадія [7] @1080p швидша за CPU-шлях (бенчмарк) |
| 6g | **Motion на резидентному вході** | `BlockMotionDetector`: cvtColor+resize(downscale) на GPU з резидентного кадру → readback малого кадру (~КБ) → CPU block-логіка (як є) → маска вгору як UMat для 6c | Виміряти: якщо малий readback per frame дорожчий за теперішній CPU-шлях — лишити CPU (фаза-перевірка, не зобов'язання) |
| 6h | **Output path** | `convert_to` uint8 на GPU перед readback (transfer ÷4); інтеграція з відкладеним JPEG-кешем per frame_number (C_PO deferred-інкремент) — енкод раз, роздача всім клієнтам | Виміряний readback-час ÷~4 @1080p; MJPEG-клієнти без візуальних змін |
| 6i | **Verify & acceptance** | Live A/B CPU vs RESIDENT на реальній камері: @640×480 і @1080p; цілі: processing-latency @1080p ≤ кадрового бюджету камери (камера-paced, не processing-bound); transfer-частка ≤10% GPU-часу; всі 197+ pytest зелені; live hot-update mid-stream (RESIDENT↔UMAT↔OFF) | Користувацький visual verify на live UI → commit-гейт |

**Порядок і залежності:** 6.0 → 6a → 6b → далі 6c/6d/6e/6f незалежні інкременти
(будь-який порядок, кожен самостійно мерджиться), → 6g/6h → 6i. Кожна підфаза
проходить test → clean-context review → live verify за загальним циклом.

**Ризики (відстежувати у підфазах):**
- Python-диспатч UMat-оп має накладні ~10-50 мкс/виклик — довгі ланцюги дрібних
  оп можуть з'їсти виграш на 640×480 (бенчмарк-гейти ловлять).
- OpenCL-компіляція кернелів на перших кадрах — прогрів у startup self-test.
- `cv2.LUT`/`copyTo(mask)` OpenCL-шляхи треба підтвердити вимірюванням у 6a
  (не всі cv2-функції мають OpenCL-кернели — як з'ясувалося з dft, наявність
  перевіряється тільки бенчмарком).
- VRAM: персистентні акумулятори + вікно кадрів @4K ≈ сотні МБ — межа через
  `vram_budget_mb` + деградація.
- Правило `server-singleton`/`pre-edit server check`: bulk-edit streaming.py —
  зупиняти dev-сервер.

### Phase 8 — Fusion fix: MAX_OF_MIN O(N²) → O(N) (CPU) [DONE]

**Depends on:** — (незалежний від Levels 0–2; стосується `accumulation.py`, спільної SUBPIXEL-машинерії)
**Implements:** алгоритмічний фікс `_fuse_max_of_min` за тотожністю, доведеною й виміряною 2026-06-10 (див. changelog та [task_C_PO](../.dev_flow/tasks/task_C_PO.md))

**Тотожність:** `max по всіх парах min(fᵢ, fⱼ)` ≡ по-піксельна **2-га порядкова
статистика зверху** (другий максимум). Поточна реалізація перебирає C(N,2) пар —
O(N²) повнокадрових проходів; двохрегістрова форма дає те саме за O(N):

    m1 = frames[0].copy(); m2 = full_like(-inf)
    for f in frames[1:]:
        np.maximum(m2, np.minimum(m1, f), out=m2)   # 2-й максимум
        np.maximum(m1, f, out=m1)                    # 1-й максимум
    return m2

**Виміряно** (N=8, HR 1280×960×3 float32): 194.6 → 58.6 мс (3.3×), `array_equal`
із поточною реалізацією. Семантика фузії незмінна: відкидання одного
найяскравішого викиду на піксель.

**Scope:**
- `_fuse_max_of_min` → O(N) два регістри (з `out=`, без проміжних алокацій);
  гілка `len(frames) <= 2` → mean лишається як є.
- Тести: `array_equal` vs стара реалізація (еталон зберегти в тесті) на випадкових
  стеках N ∈ {3, 4, 5, 8}, включно з NaN-вільними крайніми значеннями 0/1.
- Докстрінг: зафіксувати тотожність «= другий максимум» (пояснює семантику краще
  за назву).
- GPU-версія цієї ж форми — у Phase 6c (не тут).

**Gate:** біт-точність (`array_equal`) обов'язкова — це фікс продуктивності, не зміна поведінки.

## Backlog

- Level 2 GPU-resident pipeline (Phase 6) — DEC_05 resolved (B, spike 2026-06-10); awaiting prioritization.
- FFT_FILTER (homomorphic/bandpass) CHANNEL parallelism — clean per-channel target on full RGB; deferred (optional stage, only when enabled + a measured bottleneck).
- PRE_CORRECTION [DONE — measured bottleneck, 2026-06-01]: MAD medianBlur f32→uint8 (~2.5×/call); debanding (np.median) channel-parallel via `parallel_channels(guard=False)` (cv2 already multi-threads medianBlur, so only the non-cv2 debanding benefits from channel splitting). 640×480 pre_correction ~57→40 ms, bit-exact. **Open follow-ups:** (a) ~~24 ms MAD floor~~ [DONE 2026-06-10 — Phase 7 throttle: detection every N frames + selective replacement]; (b) MAD over-flagging (~92% pixels) is a per-scene threshold tuning issue (quality, not speed).
- CAMERA_CONFIG / AI_CORRECTION parallelism — only if a measured bottleneck appears (minimality).

## Design Decisions  {#PL_PO_DEC}

### DEC_01 — Threads vs processes for Level 0.5  {#PL_PO_DEC_01}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Як досягти CPU-паралелізму — потоки чи процеси?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — ThreadPoolExecutor | numpy/cv2/scipy відпускають GIL → справжній паралелізм; нульовий pickling-оверхед на масивах |
| B — ProcessPoolExecutor | Обходить GIL для pure-Python, але pickling великих масивів дорогий; складніше з shared state |

**Decision:** A — потоки.
**Rationale:** Важка робота стадій — у C-коді (numpy/cv2/scipy), що відпускає GIL; потоки дають паралелізм без копіювання масивів між процесами. Узгоджено з [C_PO_03_01_06].
**Rejected because:** B платить pickling-оверхед на кожному кадрі/тайлі — нівелює виграш для memory-bound стадій.

### DEC_02 — Розташування паралельного хелпера  {#PL_PO_DEC_02}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** `ParallelMap`/`SelectGrain` — окремий модуль чи inline у кожній стадії?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — новий `parallel.py` | Єдина реалізація split/merge/guard; стадії лише викликають; тестується ізольовано |
| B — inline у кожній стадії | Дублювання логіки tiling/oversubscription у 3 модулях |

**Decision:** A — централізований `parallel.py`.
**Rationale:** Tiling, halo-склейка та oversubscription guard — однакові для всіх стадій; одне місце легше тестувати на seam-free та thread-count інваріанти.
**Rejected because:** B дублює складну й помилко-схильну логіку.

### DEC_03 — Upscale у резидентному ланцюгу: одна OpenCL-зона  {#PL_PO_DEC_03}

> **Status:** resolved
> **Date:** 2026-06-10

**Question:** Стадія [6] Upscale в GPU-ланцюгу — cv2.resize у тій самій OpenCL-зоні чи shader_runtime (moderngl/wgpu) як окрема зона?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — одна OpenCL-зона: `cv2.resize(UMat)` у ланцюгу; shader-методи = свідомий opt-out з резидентності | Жодних розривів ланцюга за замовчуванням; FSR/FSRCNNX доступні, але з readback→GL→upload |
| B — дві зони завжди (OpenCL + shader runtime) | Постійний розрив із readback+upload на кожному кадрі |
| C — видалити shader runtime | Втрата FSR/FSRCNNX |

**Decision:** A (developer-approved 2026-06-10).
**Rationale:** З Python нема zero-copy інтеропу OpenCL↔GL/Vulkan (spike gpu_fft) — резидентність можлива лише в межах одного API. cv2.resize/GaussianBlur уже на UMat (Phase 5b). Вибір shader-методу користувачем фіксує межу зон у timing-звіті.
**Rejected because:** B платить транзфер щокадру без потреби; C викидає робочий функціонал.

### DEC_04 — Pre-correction на GPU: гібрид  {#PL_PO_DEC_04}

> **Status:** resolved
> **Date:** 2026-06-10

**Question:** Як перенести стадію [2] (tone LUT по luma, вибіркова заміна дефектів — без прямих UMat-аналогів)?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — гібрид: full-frame ops на GPU + 256-entry `cv2.LUT` (uint8-домен); estimation/selective — CPU-прелюдія | Резидентність одразу після захоплення; точність LUT = display step 1/255 |
| B — стадія [2] повністю CPU, upload після неї | +16 мс CPU/кадр поза GPU; пізніший старт резидентності |
| C — все на GPU включно з MAD-детекцією | Детекція і так тротлиться 1/N кадрів — складність без виграшу |

**Decision:** A (developer-approved 2026-06-10).
**Rationale:** Елементні корекції (WB/exposure/levels/dark/flat/banding) тривіально лягають на UMat-ops; tone curve через квантований uint8 LUT відповідає правилу `lut-perf-safety` (resolution ≥ display step); рідкісні координати дефектів і субсемпл-оцінки — копійчані на CPU.
**Rejected because:** B лишає найбільшу CPU-стадію поза GPU; C оптимізує те, що вже за-throttle-но.

### DEC_05 — Richardson-Lucy: резидентний порт із бенчмарк-гейтом  {#PL_PO_DEC_05}

> **Status:** resolved
> **Date:** 2026-06-10

**Question:** Портувати R-L (105 мс @10 ітер. 640×480, найважча операція) зі scipy на резидентний cv2.dft-ланцюг?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — так, окремою фазою (6e) з гейтом ≥2× | 1 upload → N ітерацій на GPU → 1 readback; очікувано ~3-5× (неміряне) |
| B — лишити scipy | Найважча операція піпелайну назавжди CPU-bound |

**Decision:** A (developer-approved 2026-06-10).
**Rationale:** Ітерації R-L — самодостатній ланцюг без CPU-взаємодії (ідеальна резидентна форма); резидентний dft уже виміряний (0.48 мс @640×480). Гейт: виміряний виграш <2× → фаза закривається з фіксацією результату, scipy лишається.
**Rejected because:** B залишає домінантну вартість деблюру поза Level 2 без спроби.

## Changelog

| Date | Change |
|------|--------|
| 2026-06-10 | **Phase 6d** — pre-correction hybrid port landed. Бенчмарк-гейт (виміряно до коду): CPU throttled-кадр ≈12 мс @640×480, із них ~8.3 мс full-frame ops (портабельні); GPU-прототип ланцюга 5.4 мс resident @640×480 / 8.7 мс @1080p (CPU 85). Реалізація: `estimate_pre_correction` (CPU-прелюдія: dark+selective replace+MAD throttle через `detect_and_correct_noise(defer_full_frame=True)`; параметри WB/exposure/tone/levels — реплей ланцюга на [::step]-субсемплі, ті самі _smooth-ключі) + `apply_correction_plan` (ops-вокабуляр; нові оп pow/sin(polarToCart)/compare) + `ResidentChainExecutor._pre_correct_stage` (слоти calib:flat/calib:banding-by-generation/ones) + streaming-розводка (RESIDENT → прелюдія+сегмент; decline → ТОЙ САМИЙ план через StageOps — стан не подвійностепиться). **Відхилення від DEC_04-літери:** аналітичні оп замість 256-entry uint8-LUT (tone = luma-gain; WB>1 поза uint8-доменом; виміряно точніше й швидше). PipelineStage.PRE_CORRECTION додано в план/негодаційні стадії + STREAM_RESIDENT_STAGES. **Review BLOCK→fixed:** сирий аналітичний tone-gain розходився на темних сценах до 0.61 (LUT занулює gain нижче пів-бакета, аналітика L^(p_eff−1) → ліфт ~60×) → gain рахується на лумі, квантованій до референс-LUT-сітки (vmax = точний minMaxLoc на девайсі; rint vs trunc(x+0.5) — лише ties) — повна парність включно з bucket-0 crush; + warnings: чесний decline-таймінг (prelude+apply, без zone-mask/try_process), inapplicable-стадія тепер трімиться з форс-gap (head-стадії лишаються резидентними замість CPU-аналітики щокадру), VRAM-облік calib:flat за cropped-формою, dark-frame тести (lut-perf-safety §4). Гейти: ≤1.2e-3 ≤ 1/255 (матриця + темні кадри, CPU+UMat), 288 pytest (+24). **Live-вимір на камері (640×480) спростував standalone-виграш** (RESIDENT 20-24 vs CPU 15-17 мс; композитний ланцюг precorr+EMA: 26.7 vs 23.9 — фіксовані витрати дрібних кернелів, ризик із Phase-6 списку підтвердився) → **size gate `_PRECORR_RESIDENT_MIN_PIXELS`=0.6 MP** за виміряним crossover (0.81×@0.31 / 0.95×@0.52 / 1.30×@0.92 / 1.19×@2.07 MP); нижче гейту [2] лишається на CPU (pre-6d поведінка, чесний label), вище — у зоні. Live verify @640×480: gate активний, precorr CPU 14.7 мс + accumulation RESIDENT 8.7, hot-switch AUTO↔OFF багаторазово OK, журнал чистий; high-res резидентний шлях верифіковано офлайн на тому ж GPU (камера підтримує лише 640×480). 6g розблоковано. Відома девіація: block-motion бачить прелюдію-кадр у resident-режимі |
| 2026-06-10 | **Phase 6 перший інкремент** — 6.0 docs rework (C_PO §2.1-2.2 + SP_PO_01_06..09/02_05..08 → UMat-зона); 6a ops vocabulary (15 оп; бенчмарк @1080p resident: copyTo 5.6×, log/exp ~10×, convert_to 9.6×, LUT 0.4×/cvtColor 0.7× — лишаються в ланцюгу бо CPU-детур коштує ~3.4 мс transfer; bilateral 2.7× ПОВІЛЬНІШЕ — [8] під питанням; **знайдено пастку**: cv2.min/max(UMat, bare-скаляр) заповнює лише 1-й канал Scalar — `clip01` із повними 4-кортежами + регресійний тест); 6b `resident.py` (SmoothCropGeometry/self-test/PersistentGpuState/ResidentChainExecutor; [5]Wiener+[6]bicubic, 1 upload+1 readback, RESIDENT у negotiation/UI); 6c EMA-акумуляція резидентно (persistent acc_y/cr/cb, addWeighted+copyTo-маска, scene_change скидає акумулятори; rolling/SUBPIXEL deferred); **6e ЗАКРИТО гейтом** (R-L GPU 1.01× < 2× @640×480 — виміряно, scipy лишається); 6f стадія [7] (np.fft → cv2.dft на CPU теж; shift-folded packed-фільтри кешовані; resident port; [5] fft_enhance — follow-up); 6h uint8-readback (÷4) + JPEG-кеш per frame_number у api. Live A/B: CPU 38.1 / UMAT 51.0 / RESIDENT 40.9 мс @640×480→2× (камера-paced 21 fps, hot-switch OK); 1080p→4K offline: 265/423/246 мс. 259 pytest (+33) |
| 2026-06-10 | Phase 8 DONE — `_fuse_max_of_min` переписано у двохрегістрову O(N)-форму (2-й максимум, out=, без проміжних алокацій); 213→77 мс @N=8 HR 1280×960 на цій машині, `array_equal` vs еталон (збережений у tests/test_fusion_max_of_min.py); 15 тестів (+fuzz рев'юера 350 тріалів byte-exact); 212 pytest. Примітка: live-шлях SUBPIXEL зараз хардкодить MEAN (streaming.py) — MAX_OF_MIN досяжний лише через `_fuse_on_hr_grid` API/тести до Phase 6c |
| 2026-06-10 | Phase 8 added — MAX_OF_MIN O(N²)→O(N) CPU-фікс як окрема фаза (біт-точно, 195→59 мс @N=8 HR; незалежний від Level 2; GPU-версія тієї ж форми — у 6c) |
| 2026-06-10 | 6c exception refuted by measurement: MEDIAN-фузія = сортувальна мережа cv2.min/max (біт-точно vs np.median, 719→23.6 мс @N=8 HR); MAX_OF_MIN ≡ 2-й максимум → O(N) замість O(N²) (біт-точно, CPU 195→59 мс / GPU 23.6 мс). Кандидат на негайний CPU-фікс: O(N) max-of-min незалежно від Phase 6 |
| 2026-06-10 | Phase 6 expanded to full sub-phase plan 6.0–6i (повний перенос по-піксельної обробки [2]–[8] у одну резидентну OpenCL/UMat-зону: 1 upload → ланцюг → 1 uint8-readback). Per-stage portability inventory; DEC_03 (одна OpenCL-зона, shader = opt-out), DEC_04 (pre-correction гібрид: GPU-елементні + uint8 LUT), DEC_05 (R-L резидентний порт, гейт ≥2×). CPU-межі зафіксовано: capture, param estimation на субсемплах, selective defect replace, decision-логіка, JPEG/API |
| 2026-06-10 | Phase 6 unblocked — SP_PO_DEC_05 resolved = B (OpenCV UMat dft chain) per spike [gpu_fft.spike.md](./gpu_fft.spike.md); scope notes added (OpenCL/UMat resident zone, smooth-size guard, startup self-test) |
| 2026-06-10 | Phase 7 (Param-reuse + Scene-state, first increment) — copy sweep + AdaptiveDefectState throttle/selective replacement + StreamSceneState + param_smoothing. DEC_04/05/06 resolved (A/B/B). Noise stage 32.7→8.0 мс @640×480. 197 pytest (+14) |
| 2026-06-01 | Initial plan — 7 phases (0 done, 1–4 Level 0.5, 5 Level 1, 6 Level 2 backlog). Tech decisions: ThreadPoolExecutor, centralized `parallel.py`, oversubscription guard via cv2.setNumThreads/scipy.set_workers. DEC_01 (threads) + DEC_02 (helper module) |
| 2026-06-01 | Phases 1–3 implemented. Phase 3 scope refined by a code finding: RESTORATION is luma-only (CHANNEL no-op) and MOTION is grayscale → wired only ACCUMULATION fusion (TILE, bit-exact); FFT_FILTER CHANNEL moved to backlog. 108 pytest pass |
| 2026-06-01 | Phase 4 implemented — StageBackend/StageTiming/PipelineTimingReport models + per-stage timing in run_pipeline (attached to PipelineExecutionResult.timing); accumulation tagged CPU_PARALLEL+grain when enabled. 110 pytest pass |
| 2026-06-01 | Phase 5a (Level 1 foundation) — GpuMode/GpuStageBackend/GpuAccelerationConfig/GpuCapabilities models + `acceleration.py` (query_gpu_capabilities, resolve_acceleration_plan with negotiation/fallback). Dormant decision layer; UMat hot-path wrappers = 5b. OpenCL present on dev box (RTX 2080 Ti). 122 pytest pass |
| 2026-06-01 | Phase 5b (Level 1 UMat hot-path) — `umat_ops.py` (StageOps/UMatOps dispatch + CPU fallback + transfer counters); UMat wrappers threaded into UPSCALE/ACCUMULATION/RESTORATION-Wiener; `resolve_acceleration_plan` wired into `run_pipeline` with opt-in numerical validation + RESIDENT→UMAT/CPU clamp; NumericalValidationReport model. Scope: all UMat-amenable stages, `run_pipeline` only (stream deferred). 142 pytest pass (+18). Pending review + live verify |
| 2026-07-10 | **CPU-primitives increment (i5-6300U target; spike precorr_accum_30ms)** — pre_correction WB/tone apply → cv2.multiply/merge (біт-у-біт), EMA HARD → squared-compare гейт + scalar addWeighted+copyTo (gated біт-у-біт, blended ≤1e-7), _lut_map → np.take(mode=clip), consume_input= + update() float32 fast-path. Live @640×480: precorr 47→16 мс, accum 29→11 мс, **fps 11→29.8 = camera-paced (нуль дропів)**. 318 pytest (+10 test_cv2_primitive_swaps). Rule numpy-broadcast-vs-cv2-primitives harvested. SOFT/disabled/rolling шляхи незмінні |
