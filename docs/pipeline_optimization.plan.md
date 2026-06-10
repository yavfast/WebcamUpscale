# Implementation Plan: Pipeline Processing Optimization  {#PL_PO}

> **Code:** PL_PO
> **Status:** in-progress
> **Created:** 2026-06-01
> **Updated:** 2026-06-01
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
- [backlog] Phase 6 — Level 2: GPU-resident pipeline (blocked on SP_PO_DEC_05)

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

### Phase 6 — Level 2: GPU-resident pipeline [BACKLOG]

**Depends on:** Phase 5
**Implements:** [SP_PO_01_06..09](./pipeline_optimization.sp.md#SP_PO_01_06), [SP_PO_02_05..08](./pipeline_optimization.sp.md#SP_PO_02_05)

**Blocked on:** [SP_PO_DEC_05](./pipeline_optimization.sp.md#SP_PO_DEC_05) (GPU FFT implementation — open). Texture Pool, Compute Dispatch, Shader Cache, Pipeline Executor; single-readback chain. Starts when DEC_05 resolves with target-GPU benchmarks.

## Backlog

- Level 2 GPU-resident pipeline (Phase 6) — research-stage, behind DEC_05.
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

## Changelog

| Date | Change |
|------|--------|
| 2026-06-10 | Phase 7 (Param-reuse + Scene-state, first increment) — copy sweep + AdaptiveDefectState throttle/selective replacement + StreamSceneState + param_smoothing. DEC_04/05/06 resolved (A/B/B). Noise stage 32.7→8.0 мс @640×480. 197 pytest (+14) |
| 2026-06-01 | Initial plan — 7 phases (0 done, 1–4 Level 0.5, 5 Level 1, 6 Level 2 backlog). Tech decisions: ThreadPoolExecutor, centralized `parallel.py`, oversubscription guard via cv2.setNumThreads/scipy.set_workers. DEC_01 (threads) + DEC_02 (helper module) |
| 2026-06-01 | Phases 1–3 implemented. Phase 3 scope refined by a code finding: RESTORATION is luma-only (CHANNEL no-op) and MOTION is grayscale → wired only ACCUMULATION fusion (TILE, bit-exact); FFT_FILTER CHANNEL moved to backlog. 108 pytest pass |
| 2026-06-01 | Phase 4 implemented — StageBackend/StageTiming/PipelineTimingReport models + per-stage timing in run_pipeline (attached to PipelineExecutionResult.timing); accumulation tagged CPU_PARALLEL+grain when enabled. 110 pytest pass |
| 2026-06-01 | Phase 5a (Level 1 foundation) — GpuMode/GpuStageBackend/GpuAccelerationConfig/GpuCapabilities models + `acceleration.py` (query_gpu_capabilities, resolve_acceleration_plan with negotiation/fallback). Dormant decision layer; UMat hot-path wrappers = 5b. OpenCL present on dev box (RTX 2080 Ti). 122 pytest pass |
| 2026-06-01 | Phase 5b (Level 1 UMat hot-path) — `umat_ops.py` (StageOps/UMatOps dispatch + CPU fallback + transfer counters); UMat wrappers threaded into UPSCALE/ACCUMULATION/RESTORATION-Wiener; `resolve_acceleration_plan` wired into `run_pipeline` with opt-in numerical validation + RESIDENT→UMAT/CPU clamp; NumericalValidationReport model. Scope: all UMat-amenable stages, `run_pipeline` only (stream deferred). 142 pytest pass (+18). Pending review + live verify |
