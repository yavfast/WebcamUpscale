# Task: C_PO — Pipeline Processing Optimization

| Field | Value |
|-------|-------|
| **Task ID** | C_PO |
| **Created** | 2026-05-21 |
| **Last updated** | 2026-07-10 |
| **Status** | in-progress |
| **Contributors** | claude-session, claude-fable |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `docs/pipeline_optimization.plan.md` |
| **Phase** | implement |
| **Traceable ID** | PL_PO |

## Description

Оптимізація обчислювального піпелайну C_WUS: перенос важких операцій на GPU,
мінімізація CPU↔GPU копіювань, запозичення архітектурних рішень з mpv/libplacebo.

— *claude-session*

## Subtasks

### Subtask: Concept authoring

- **Author:** claude-session
- **Status:** done
- **Goal:** Write concept document C_PO

**Progress:**
- [x] Analyze codebase compute hotspots (restoration FFT, accumulation IBP, motion phaseCorrelate)
- [x] Research mpv/libplacebo GPU pipeline architecture
- [x] Pre-concept checklist and reuse check
- [x] Write concept document

**Activity:**
- 2026-05-21: Analyzed all pipeline stages — identified restoration (FFT, R-L) and accumulation (IBP, max-of-min) as top GPU targets
- 2026-05-21: Researched libplacebo 4-tier API, FBO pool, shader dispatch, DR buffers, async queuing
- 2026-05-21: Concept C_PO created with 3 optimization directions: GPU offload, data path optimization, mpv/libplacebo patterns

### Subtask: Concept sync to current state

- **Author:** claude-session
- **Status:** done
- **Goal:** Update `pipeline_optimization.concept.md` to reflect what actually landed (Level 0)

**Progress:**
- [x] Audit code vs concept (restoration.py FFT backends; confirm no UMat/shader-compute landed)
- [x] Promote Level 0 to a first-class level in §1.1 (two→three-level taxonomy)
- [x] Add "Поточний стан реалізації" status table (L0 landed / L1–L2 not started)
- [x] Refresh §1.1.1 hotspot-table "Поточний стан" column; note R-L adaptive auto-stop ([C_DBL])
- [x] Changelog entry

**Activity:**
- 2026-06-01: Verified Level 0 in restoration.py (cv2.dft Wiener + cached packed H; pocketfft R-L + cached kernel spectra; cv2.dft measure_focus); confirmed Levels 1–2 (UMat/OpenCL, compute shaders) still absent from code
- 2026-06-01: Concept body synced — three-level taxonomy + implementation-status table + refreshed hotspot states. Concept stays `draft` (SP_PO/PL_PO not authored)
- 2026-06-01: Added Level 0.5 (CPU thread-паралелізм: channel/frame/tile) per user request — §1.1 level + status row, Scope IS/IS NOT revised, mechanism §3.1.6, API contract, Design Decision DEC_01. Locality-driven, conditional ("where it brings benefit")

### Subtask: SP_PO specification (Levels 0–2)

- **Author:** claude-session
- **Status:** done
- **Goal:** Author full SP_PO covering all four optimization levels (user chose full scope)

**Progress:**
- [x] Read spec phase guidance + house style (deblur.sp.md) + ground in models.py/shader_runtime.py
- [x] Settle scope via interview → user: Full SP_PO (Levels 0–2)
- [x] Author SP_PO: data structures, contracts, validation, state machines, verification, rollback, decisions
- [x] Wire cross-refs: concept Specification link, docs/_index.md SP row

**Activity:**
- 2026-06-01: Grounded contracts in real code — PipelineConfig/StageFlags/UpscaleConfig/ShaderRuntimeType (models.py), probe_shader_runtime (shader_runtime.py), landed Level-0 caches (restoration.py)
- 2026-06-01: Wrote SP_PO (draft) — OptimizationConfig tree, ParallelGrain/GpuMode, Texture Pool/Compute Dispatch/Shader Cache (L2), timing report, GpuCapabilities, Level-0 invariants; 12 contracts; DEC_01..06 (DEC_05 open: GPU FFT impl → resolves at PL_PO L2)

### Subtask: PL_PO plan + Level 0.5 impl (Phases 1–2)

- **Author:** claude-session
- **Status:** in-progress
- **Goal:** Author PL_PO, then build Level 0.5 foundation (config + parallel helper)

**Progress:**
- [x] Author PL_PO (7 phases; L0 done, L0.5 = P1–4, L1 = P5, L2 backlog behind DEC_05)
- [x] Phase 1 — config models in models.py (OptimizationConfig/CpuParallelism/NumericalValidation, ParallelGrain, PipelineStage; optional `optimization` on PipelineConfig+StreamConfig)
- [x] Phase 2 — parallel.py helper (select_grain, parallel_map CHANNEL/TILE/FRAME, oversubscription guard) + 15 unit tests
- [x] Phase 3 — wired ACCUMULATION fusion (TILE, bit-exact via parallel_tile_reduce); restoration/motion found low-benefit (luma-only / grayscale) → left serial; FFT_FILTER → backlog
- [x] Phase 4 — timing report (StageTiming/PipelineTimingReport + per-stage timing in run_pipeline, CPU_PARALLEL labelling) + pipeline-level tests

**Activity:**
- 2026-06-01: User chose "plan first, then build L0.5". Authored PL_PO (in-progress); tech decisions ThreadPoolExecutor (DEC_01) + centralized parallel.py (DEC_02)
- 2026-06-01: Implemented Phases 1–2. Stopped dev server for bulk edit (3 files), restarted after. Full suite 103 passed (was 88; +15). New code dormant by default (optimization=None)
- 2026-06-01: Phase 3 — added parallel_tile_reduce; wired accumulation fusion + pipeline passes cpu config. Finding: restoration deblur is luma-only (CHANNEL no-op), R-L loop sequential, motion grayscale → only accumulation worth parallelizing. 108 pytest pass (+5); server restarted. Bit-exact (array_equal) tiled vs serial

### Subtask: Level 1 Phase 5a foundation (UMat/OpenCL decision layer)

- **Author:** claude-session
- **Status:** done
- **Goal:** GPU config models + capabilities query + acceleration-plan resolution (no hot-path change)

**Progress:**
- [x] models.py: GpuMode/GpuStageBackend/GpuAccelerationConfig/GpuCapabilities; gpu field on OptimizationConfig
- [x] acceleration.py: query_gpu_capabilities (cv2.ocl + shader probes, cached) + resolve_acceleration_plan (negotiation/fallback)
- [x] tests/test_acceleration.py (12) — negotiation matrix on synthetic caps
- [x] Phase 5b — UMat hot-path wrappers + wire resolve into run_pipeline (done in the Phase 5b subtask below; pending review + live verify)

**Activity:**
- 2026-06-01: Confirmed OpenCL available on dev box (NVIDIA RTX 2080 Ti, 10.8 GB) → Level 1 is live-verifiable. Split Phase 5 into 5a (foundation, this) + 5b (UMat wrappers).
- 2026-06-01: Implemented decision layer (dormant — no runtime consumer yet, mirrors Level 0.5 foundation/wiring split). 122 pytest pass; uncommitted, pending review.

### Subtask: Level 1 Phase 5b — UMat hot-path wrappers + pipeline wiring

- **Author:** claude-session
- **Status:** in-progress
- **Goal:** Wrap UMat-amenable ops for UPSCALE/ACCUMULATION/RESTORATION, wire `resolve_acceleration_plan` into `run_pipeline` (batch only), CPU fallback + numerical validation

**Scope (user-decided 2026-06-01):** *all* UMat-amenable stages (UPSCALE resize/blur, ACCUMULATION align+IBP warps, RESTORATION Wiener dft chain); wired into `run_pipeline` only (StreamManager = follow-up). R-L (scipy) + measure_focus stay CPU.

**Progress:**
- [x] NumericalValidationReport model + PipelineExecutionResult.validation field
- [x] umat_ops.py — StageOps/UMatOps dispatch + transfer counters + CPU fallback
- [x] Thread ops into upscale / accumulation / restoration Wiener
- [x] acceleration.py: clamp_plan_to_implemented (RESIDENT→UMAT/CPU) + validate_numerical_equivalence
- [x] Wire plan + per-stage UMAT dispatch into run_pipeline
- [x] tests/test_umat_ops.py + pipeline-level UMAT equivalence tests (18; OpenCL-gated skip cleanly)
- [x] pytest green (142 pass, +18) + dev server restarted
- [x] pre-commit review (clean-context subagent) — PASS, warnings only; 3 applied
- [x] user live verify on RTX 2080 Ti (accepted via commit c627542)

**Activity:**
- 2026-06-01: Scoped UMat-amenable ops per stage (grep); stopped dev server for bulk edit. OpenCL confirmed available on dev box.
- 2026-06-01: pre_correction perf (user: "30ms на прості операції — багато"). Profiled: it's not simple ops — MAD hot/dead = 6× medianBlur/frame + debanding = 6× np.median/frame, per channel. **Measured-driven** fixes (chose parallel+uint8, but measurement corrected the lever): (1) MAD medianBlur f32→**uint8** (~2.5×/call: 5.9→2.35ms) — kept cv2-internal-threaded, NOT channel-parallel (cv2 already saturates cores → splitting is a wash). (2) Debanding (np.median, GIL-releasing) **channel-parallel WITHOUT cv2 guard** → 31→11ms isolated. Added `parallel.parallel_channels(op, n, workers, guard=False)` (guard pins cv2 only when the op self-threads). Full pipeline 640×480: 57.5→40ms serial→parallel, **bit-exact** (array_equal). Gated <100k px → serial (no pool overhead). 148 pytest (+4 parallel_channels/debanding bit-exact). **Finding for future:** the ~24ms MAD floor needs an algorithmic change (downscaled detection / throttle every N frames), not threading. Also flagged separately: 92% pixels flagged as defects = MAD threshold mistuned for the scene (quality, not speed).
- 2026-06-01: Per-stage profiling (user request) + answered "чому FPS однаковий CPU vs UMat": FPS is **capture-bound** (capture loop paced by camera/`fps_limit`; processing waits on input_queue), so backend doesn't move FPS unless compute is the bottleneck — need per-stage compute, not FPS. Added: stream EMA per-stage timing (`StreamStats.stage_timings`, `_record_stage_timing`, α=0.25) for pre_correction/accumulation/deblur/upscale/fft + backend label via `_dispatch`; `/api/stream/stats` exposes `stage_timings`; batch `_pipeline_result_payload` now returns `timing` (PipelineTimingReport serialized). UI: `#stageProfile` panel (table: stage/backend-badge/compute+xfer) rendered live in stream poll + after batch run; app.js?v=4. 144 pytest (+1 stream-timings). Server restarted.
- 2026-06-01: Stream UMat wiring (user report: "FPS не змінюється" — gpu mode was inert in live stream). Root cause: `StreamManager._processing_loop` called restore_image/upscale_image without `ops=` and never read `optimization.gpu`. Fixed: loop now resolves the plan per-frame from `self.config.optimization` (hot-updatable; query cached) and dispatches DeBlur + Upscale via `run_with_cpu_fallback` (rolling EMA accumulation stays CPU). No app.js change — stream start/update already POST `buildPipelineConfig()` which carries `optimization`. Stream-loop equivalence test added (UMAT≡CPU ≤1e-3). 143 pytest. Caveat surfaced to user: per-frame UMat transfer may not raise FPS on small frames.
- 2026-06-01: UI knob added (user request) — `gpuMode` select (OFF/AUTO/UMAT) in the Pipeline section ([static/index.html]); app.js `buildOptimizationConfig()` attaches `optimization.gpu.mode` to both config builders (flexible + legacy), OFF → key omitted → `optimization=None` (pre-C_PO path). Registered in `_STATE_FIELDS` (persists/restores). Found+fixed a latent gap: `optimization` was previously **never** mapped from UI → `PipelineConfig` (only reachable via curl). RESIDENT omitted from the dropdown (Level 2 unbuilt). Batch-only (stream doesn't consume gpu yet). Static-only edit (no server restart); JS `node --check` OK; payload parse verified (UMAT→GpuMode.UMAT, OFF→None).
- 2026-06-01: Implemented full Phase 5b. `umat_ops.StageOps`/`UMatOps` (shared cv2-op bodies, only to_device/to_host differ; UMatOps tracks upload/readback/transfer_ms). Threaded `ops` into upscale (resize+blur), accumulation align+IBP warps, Wiener dft chain (R-L/measure_focus stay CPU). `run_pipeline` resolves the plan once, dispatches per-stage UMAT with CPU fallback (`run_with_cpu_fallback`) + opt-in one-shot validation; UMAT⊥CPU_PARALLEL (oversubscription guard). RESIDENT degrades via `clamp_plan_to_implemented`. Timing report now carries transfer_ms/upload/readback. 142 pytest pass. Server back up on :8000.
- 2026-06-03: **Automated live verify** (server launched via systemd, :8000 active). Confirmed live: OpenCL/RTX 2080 Ti detected by `query_gpu_capabilities` (10820 MB, OPENGL_GLSL best); `gpuMode` field present in `/api/ui/state`. Batch run (test/data ×5, ACCUM+WIENER+UPSCALE) via `/api/pipeline/run` → `/api/results`: UMAT mode dispatched RESTORATION+UPSCALE on **UMAT** (xfer_ms 4.1 / 31.9), MOTION+ACCUMULATION stayed **CPU** (xfer 0); OFF baseline all-CPU — backend/transfer labelling honest. **UMAT≡CPU equivalence confirmed in-process** on real frames upscaled to 1920×2560: max abs diff **1.3e-6** (≤ 1e-3 tol). Caveat reproduced: on these frames UMAT total 335 ms > CPU 239 ms (UPSCALE 156 vs 89) — transfer overhead, as previously flagged. **Remaining gate: user manual visual verify on the live UI.**

### Subtask: MAD-detector alternatives — benchmark + doc proposals

- **Author:** claude-session
- **Status:** done
- **Goal:** Benchmark replacements for the dual-`medianBlur` MAD hot/dead detector; record measured proposals in the right docs

**Progress:**
- [x] Build benchmark harness ([tests/benchmark_mad_alternatives.py]) — synthetic frame w/ known defects, time + precision/recall/F1
- [x] Measure current + 4 variants (A global MAD, B box mean-AD, C morph f32, C2 morph u8) at 640×480 + 1280×720
- [x] Write proposals into **C_SND** (concept §3.1.1a + DEC_01; plan: fix stale ~12ms + backlog item) + **C_PO** (hotspot row cross-ref) — per user decision
- [x] Correctness gate [tests/test_mad_alternatives.py] (12 tests); full suite 160 pass

**Activity:**
- 2026-06-03: User asked for a faster `cv2.medianBlur` alternative + docs + benchmark. Surfaced placement fork (MAD detector is C_SND-owned, not C_PCR which scopes noise out); user chose **C_SND + C_PO cross-ref**. Left pre_correction.*.md untouched (avoids contradicting C_PCR scope).
- 2026-06-03: Benchmark **overturned intuition**: (1) `current` over-flags 12.5% @ precision 0.01 on a *clean* frame — root cause is **uint8 quantisation of the MAD scale** collapsing to the `min_mad` floor; (2) "cheap global MAD" (A) is *slower* (`np.median` O(n log n)); (3) **B** (float box mean-AD) is the sweet spot — 1.3× faster AND ×30 precision; (4) morphology (C) best F1 0.95 but slower (uint8 doesn't help). Recorded measured table + DEC_01 (status OPEN, proposal only — breaks bit-exact, needs threshold re-tune via a dedicated fix cycle).

### Subtask: Stream data-path profiling + cheap copy wins (Increment 1)

- **Author:** claude-session
- **Status:** done
- **Goal:** Investigate user's "FPS drops while CPU/GPU idle" hypothesis (copies + single-thread); land safe copy-reduction wins

**Progress:**
- [x] Map stream data path (capture/processing/MJPEG threads, queue, double-buffer)
- [x] Live gap analysis (`/api/stream/stats`) + full instrumented chain on a real camera frame (CPU vs UMAT)
- [x] Increment 1: `to_uint8` single-pass + drop redundant `pre_correct` copy (bit-identical, 160 pytest)
- [ ] Increment 2: cross-stage pipelining (needs concept/spec — separate increment)

**Activity:**
- 2026-06-03: User pushed back on the MAD micro-opt framing — suspects copies + single-threadedness (FPS drops while CPU/GPU idle). **Confirmed with measurement** (research project — bit-exact not required). Full chain @ 640×480→1280×960: processing-thread serial chain ≈119ms CPU → ~8.4 fps; UMAT ≈140ms (WORSE — per-stage upload/readback, no residency). **"Not loaded" = single-core illusion** (1 core ~100%, ~12% aggregate). Dominant = compute stages (pre_correction MAD 47ms + Wiener 42ms + upscale 21ms), copies secondary @ 640×480 but balloon @ 1080p (to_float32 27ms, to_uint8 39ms). Live current config (precorrect+accum) is pre_correction-bound (41ms of 60ms budget). estimate_psf negligible for Gaussian (0.07ms — my earlier flag overblown).
- 2026-06-03: Increment 1 landed — `utils.to_uint8` single-pass (no redundant `to_float32` astype+double-clip; bit-identical; 23% faster @1080p, ~0 @640×480) + removed redundant `.copy()` in `pre_correct_image` (to_float32 already fresh; −1 full-frame copy/frame). 160 pytest pass; server restarted. Honest impact: resolution-scaling, small @640×480. Real levers remain pipeline (#1) + MAD (#2). UMAT size-gate deferred to GPU/residency track (threshold = a design decision).

### Subtask: pre_correct_image param-estimation optimization (fix)

- **Author:** claude-session
- **Status:** done
- **Goal:** Cut pre_correction overhead — subsample correction-parameter estimation + reuse one mean for WB+gamma

**Progress:**
- [x] `param_sample_step` field on PreCorrectionConfig (default 8, ≥1)
- [x] WB/gamma/auto-levels params estimated on `result[::N,::N]`; corrections still full-frame
- [x] WB per-channel mean computed once, propagated through linear WB/exposure, reused for gamma luma (drop cvtColor)
- [x] Tests (5) + 167 pytest; review PASS; docs propagated (C_PCR concept §3.1a, SP_PCR field/pseudocode); live verify

**Activity:**
- 2026-06-03: User asked (ask) why WB & gamma recompute means separately and whether params can be estimated on a pixel subset. Measured: WB mean full 32ms@1080p vs [::8] 0.58ms; auto-levels percentile 128ms→2.8ms; gamma luma analytic = dot(channel means, ITU-R 601) Δ≈0. Implemented both (fix). Live pre_correction WB+gamma+noise ~35→27ms @640×480; tests assert subsample within tol of full-res + analytic luma within 0.01 of cvtColor. Review PASS — non-blocking: gamma branch can flip under saturation (mean>1); documented in C_PCR §3.1a caveat (heuristic, output valid).

### Subtask: Algorithm review — copies/selective/param-reuse/scene-state (concept increment)

- **Author:** claude-session
- **Status:** done
- **Goal:** Systematic algorithm review per developer's 5 axes (менше конвертацій/копій; вибіркові операції; перевикористання параметрів з попередніх кадрів; спільні характеристики потоку для deblur/FFT/AI; інші) → C_PO concept increment

**Progress:**
- [x] 4 parallel read-only module analyses (streaming/accumulation, restoration/fft/shader-compat, pre-correction/noise, motion/capture/infra) + claim verification against source and task history
- [x] Filter out already-landed/refuted items (to_uint8, pre_correct copy, param subsample, GAUSSIAN PSF 0.07ms, luma-only FFT, analyze_motion off-hot-path)
- [x] Concept: status sync (L0.5 landed, L1 in verify) + §3.1.9 data-path audit (8 findings) + §3.1.10 Param-reuse axis + §3.1.11 StreamSceneState axis + DEC_04/05/06 (open) + edge cases/API/Scope/changelog
- [x] Developer resolved DEC_04/05/06 (approved recommended A/B/B) → implemented in the next subtask

**Activity:**
- 2026-06-10: Review done; concept updated (doc-only, no code). Key new findings: `adaptive_detection_interval` defined but never consumed (defect detection full-frame every frame); selective defect replacement at cached coords can replace 3× full-frame medianBlur between refreshes; per-client JPEG re-encode; double YCrCb in rolling-mean; radial FFT masks uncached (rule hotpath-shape-derived-cache applies); StreamSceneState aggregates already-paid stats (noise σ from MAD, focus, motion_ratio, luma) → Wiener SNR / PSF throttle / AI-gating / cache invalidation. All §3.1.9–10 costs are unmeasured estimates — benchmark gate before each implementation

### Subtask: PL_PO Phase 7 — Param-reuse + Scene-state implementation (DEC_04/05/06 = A/B/B)

- **Author:** claude-session
- **Status:** done
- **Goal:** Implement the developer-approved recommendations: copy sweep (§3.1.9 items 1–3, 7–8), AdaptiveDefectState throttle + selective `_median_at`, StreamSceneState hub + invalidation wiring, opt-in `param_smoothing`

**Progress:**
- [x] Copy sweep: clip_image/model-validator float32 fast-paths (2 hidden copies/frame), redundant to_float32 in restoration/shader-compat, dstack→cv2.merge ×3, shared radial-mask cache (restoration+fft_filter), rolling mean/weighted luma via dot, selective median in known-defect replacement (batch too), copyto in block-detector
- [x] noise_detection: AdaptiveDefectState — detection throttle (consumes `adaptive_detection_interval`), selective replacement at cached coords (bit-exact vs full detection on static frame), banding-vector cache (`banding_refresh_interval`), noise_sigma export
- [x] scene_state.py StreamSceneState (DEC_04 A) + streaming wiring (invalidation DEC_05 B, monotonic config-version counter) + /api/stream/stats.scene_state
- [x] pre_correction: `param_smoothing` (DEC_06 B, default 0 = bit-exact) + detection_state/param_state passthrough
- [x] Tests: +14 (test_param_reuse.py 9, test_scene_state.py 5); 197 pytest green; selective median bit-exact vs cv2.medianBlur (exhaustive, reviewer-verified)
- [x] Docs: C_PO DECs resolved + changelog; SP_SND contract (state param, selective pseudocode); SP_PCR (param_smoothing); PL_PO Phase 7
- [x] Clean-context review: PASS-with-warnings; applied 4 (dirty-flag race → monotonic counter, radial-cache cap 16→4, noise_sigma docstring, dropped redundant clip)
- [x] Automated live verify: stream @ camera 0, interval=10 → pre_correction 16.5–18 ms @ 29.7 fps (camera-paced); interval=1 (old behavior) → 37.3 ms @ 20.8 fps (processing-bound); scene_state live (noise_sigma 0.0063 from MAD byproduct); hot-update mid-stream OK
- [x] User approved → **committed 6e0e983**

**Activity:**
- 2026-06-10: Formal /dev-flow review (2nd clean-context pass, post-fix tree): **PASS, no blocking**. All 4 applied fixes independently verified (monotonic counter race-free under GIL + lock-serialized writer; radial-cache cap functional; removed banding clip provably output-neutral). Spec/plan/rules compliance confirmed (hotpath-shape-derived-cache satisfied incl. measure-first). 5 cosmetic warnings (bare asserts on throttled paths, cap evicts shared base radial entry, throttled defects_found shows cached count in stats, compat-helpers contract narrowed to normalized-float32, changelog row ordering) — acknowledged, not blocking. 197 pytest re-confirmed
- 2026-06-10: Implemented all 4 increments, review PASS (warnings applied), bench: noise stage 32.7→8.0 ms @640×480 (4.1×), 272→72 ms @1080p; live: pre_correction 37.3→16.5 ms, fps 20.8→29.7. Deferred: JPEG per-client cache, ROLLING_SUBPIXEL incremental fusion, scene-state consumers #2-4 (Wiener SNR / PSF throttle / AI gating). Known by-design: sustained motion (ratio>0.5) re-invalidates caches every frame (cost = pre-change level)

### Subtask: Research spike — GPU 2D-FFT (closes SP_PO_DEC_05 evidence gap)

- **Author:** claude-session
- **Status:** done
- **Goal:** Answer "чи має OpenCV GPU 2D-FFT; якщо ні — які готові альтернативи" → `docs/gpu_fft.spike.md`, unblock Phase 6 (Level 2) decision DEC_05

**Progress:**
- [x] Local probe: cv2 4.11 T-API `dft(UMat)` runs on OpenCL (RTX 2080 Ti); cv2.cuda wheel has no CUDA
- [x] Benchmark: GPU-resident 0.48/4.2/2.2 ms vs CPU 1.8/19.3/123.7 ms (640×480/1080p/4K), rel-err ~1e-7
- [x] Delegated external research (~10 sources): ocl_dft limits, pyvkfft/CuPy/torch/gpyfft/reikna/WGSL landscape, interop
- [x] Verified silent CPU fallback: non-smooth 1913×1087 → 73.4 ms (~40×, no error) vs 1.8 ms smooth
- [x] Spike concluded + skill `gpu/gpu-fft-opencv-opencl` persisted
- [x] DEC_05 options presented to developer → **resolved = B** (cv2 UMat dft chain); SP_PO DEC_05 flipped + PL_PO Phase 6 unblocked (stays backlog until prioritized)

**Activity:**
- 2026-06-10: Spike `docs/gpu_fft.spike.md` concluded. Verdict: OpenCV МАЄ GPU FFT (T-API/OpenCL, вже використовується Phase 5b Wiener-ланцюгом). Key constraints: 2/3/5-smooth sizes or silent ×40 CPU fallback (pad-guard обов'язковий); resident chain must stay in ONE GPU API (no Python interop between UMat/GL/wgpu) → FFT-стадії Level 2 = OpenCL/UMat зона, shader_runtime лишається для upscale. Escalation path: pyvkfft (OpenCL backend, active, MIT). Rejected: CUDA routes, clFFT/reikna (dead), hand-written WGSL Stockham

### Subtask: Phase 6 full plan — GPU-resident stream pipeline (all stages)

- **Author:** claude-session
- **Status:** done
- **Goal:** "Перевести весь функціонал всіх етапів на GPU" → повний план: інвентаризація портабельності per-stage + розгортання PL_PO Phase 6 у підфази 6.0–6i

**Progress:**
- [x] Delegated per-stage hot-path inventory (10 modules): cv2-op vs numpy/scipy vs scalar/control + inter-frame state map
- [x] Interview: 3 forks resolved (DEC_03 одна OpenCL-зона / DEC_04 pre-corr гібрид / DEC_05 R-L порт із гейтом ≥2×)
- [x] PL_PO Phase 6 → sub-phases 6.0 (docs rework) → 6a (ops vocabulary) → 6b (resident executor) → 6c-6f (accumulation state / pre-corr / R-L / FFT-фільтри) → 6g-6h (motion / output uint8-readback + JPEG cache) → 6i (live A/B acceptance)
- [ ] Next: Phase 6.0 (C_PO Level 2 + SP_PO_01_06..09/02_05..08 rework під UMat-зону) — після пріоритезації розробником

**Activity:**
- 2026-06-10: Plan authored. Key architecture: 1 upload після CPU-прелюдії (defect replace + param estimation на subsample) → [2]-[8] резидентно на UMat → convertTo uint8 на GPU → 1 readback → JPEG. CPU-межі: capture, param estimation, decision-логіка, JPEG/API. Винятки зафіксовано: SUBPIXEL MEDIAN/MAX_OF_MIN фузії (нема cv2-op), motion block-логіка (малий readback, фаза-перевірка 6g). Ризики: Python-диспатч overhead на дрібних оп, LUT/copyTo OpenCL-наявність перевіряється бенчмарком у 6a, VRAM-бюджет вікна кадрів
- 2026-06-10: 6c-виняток спростовано виміром (user query «детальніше про MEDIAN/MAX_OF_MIN»): (1) **MAX_OF_MIN ≡ по-піксельний 2-й максимум** (доведено еквівалентність) → O(N) два регістри замість O(N²) пар: CPU 195→59 мс @N=8 HR 1280×960 біт-точно — кандидат на негайний CPU-фікс; GPU resident 23.6 мс (8×). (2) **MEDIAN = сортувальна мережа cv2.min/max** (Knuth N=8: 19 компараторів; Batcher для довільного N): біт-точно vs np.median, 719→23.6 мс (30×), N=5: 423→8.5 мс. Обидві фузії тепер у 6c як GPU-портовані, не винятки
- 2026-06-10: User approved → **PL_PO Phase 8 added**: O(N) max-of-min CPU-фікс як окрема фаза (scope: `_fuse_max_of_min` два регістри з out=, array_equal-тести N∈{3,4,5,8}, докстрінг-тотожність; gate = біт-точність). Готовий до /dev-flow implement

### Subtask: PL_PO Phase 8 — MAX_OF_MIN O(N²)→O(N) CPU fix

- **Author:** claude-session
- **Status:** done
- **Goal:** Replace `_fuse_max_of_min` pair loop with the bit-exact two-register second-maximum form (out=, no intermediate allocations); array_equal gate vs reference implementation

**Progress:**
- [x] Read plan Phase 8 + current `_fuse_max_of_min` (accumulation.py:64) + call sites (single: `_FUSION_SIMPLE` dispatch)
- [x] Implement O(N) form + identity comment (matches neighbor-helper style, [PL_PO Phase 8] marker)
- [x] Tests: tests/test_fusion_max_of_min.py (15) — array_equal vs preserved O(N²) reference, N ∈ {3,4,5,8} color+gray, 0/1 extremes, sort-identity, mean fallback, no-mutation
- [x] Full pytest 212 green; bench on this box 213→77 мс (2.8×) @N=8 HR 1280×960, array_equal
- [x] Clean-context review PASS (350-trial byte-exact fuzz incl. ties/aliased/non-contiguous; tiled path confirmed pixel-local); 2 nits applied (N=4 extremes, checklist)
- [x] Plan: Phase 8 → DONE + changelog; server restarted (rule server-auto-restart)

**Activity:**
- 2026-06-10: Phase 8 done. Gate met: bit-exact (`array_equal`) vs preserved reference. Verify note: live SUBPIXEL path hardcodes MEAN fusion (streaming.py:481) → MAX_OF_MIN has no live-reachable path until Phase 6c; verification = bit-exactness tests + 212-test regression suite (no behavior change possible by construction). Awaiting commit approval
- 2026-06-10: Started Phase 8 implement (developer pre-approved scope; identity + 3.3× speedup measured 2026-06-10)

### Subtask: PL_PO Phase 6 — GPU-resident pipeline (sub-phases 6.0–6i)

- **Author:** claude-session
- **Status:** in-progress
- **Goal:** Execute the full Level 2 plan: docs rework (6.0) → ops vocabulary (6a) → resident executor (6b) → stage ports 6c–6f → motion/output 6g–6h → live A/B acceptance (6i). Developer prioritized 2026-06-10 ("повна підтримка GPU для всіх етапів")

**Progress:**
- [x] 6.0 Docs rework: C_PO §2.1/2.2 entities → Resident Chain Executor / Persistent GPU State / Smooth-Crop Guard / Startup Self-Test; SP_PO_01_06..09 + 02_05..08 + 04_01/04_02/03_03/05_xx/06_01 → UMat-зона
- [x] 6a Ops vocabulary (15 оп) + CPU≡UMat tests + benchmark (copyTo 5.6×, log/exp 10×; LUT/cvtColor повільніші але residency win; bilateral 2.7× SLOWER; знайдено Scalar-пастку cv2.min(UMat, скаляр) → clip01)
- [x] 6b resident.py: SmoothCropGeometry (crop 1913×1087→1875×1080 centered), self-test (kompile warm-up 623мс!), PersistentGpuState (slots+budget+triggers), executor [5]Wiener+[6]bicubic; RESIDENT negotiation (opencl, не compute_shaders) + clamp(implemented) + UI dropdown
- [x] 6c EMA акумуляція резидентно (acc_y/cr/cb slots, addWeighted, copyTo mask reset, composite parity, scene_change reset); rolling/SUBPIXEL **deferred**
- [x] 6e **closed by gate**: GPU R-L 1.01× < 2× @640×480 (прототип біт-вірний 2e-6; профіль записано в плані) — scipy лишається per PL_PO_DEC_05
- [x] 6f стадія [7]: np.fft → ops vocabulary (CPU тепер cv2.dft; shift-folded packed-фільтри @lru_cache; resident port із slot-кешем); [5] fft_enhance — deferred
- [x] 6h uint8 GPU convert_to перед readback (біт-точно vs to_uint8) + JPEG-кеш per frame_number (api, multi-client)
- [x] 6i перший прохід: live A/B CPU 38.1 / UMAT 51.0 / RESIDENT 40.9 мс @640×480→2× камера-paced; hot-switch OFF↔UMAT↔RESIDENT mid-stream OK; після review-фіксів: 27.4 fps, total 31.7 мс, deblur 8.1 мс (чесний таймінг)
- [x] Clean-context review: **BLOCK → 3 blocking зафіксовано** (FFT_AUTO stale slot maxdiff~1.0; stage-order inversion при CPU-стадії перед резидентною; подвійний крок block-детектора) → всі виправлено (FFT_AUTO unconditional decline; prefix invariant + enabled_stages + covers_all-гейт uint8; _ZONE_UNSET sentinel) + 6 warnings виправлено (reset_state, deblur_ms, JPEG eviction обидва stop-шляхи, mask crop, self-test retry, VRAM pre-check) + 5 регресійних тестів → **re-review PASS-with-warnings** (3 залишкові nits застосовано). 264 pytest (+38 до інкременту)
- [x] **6d pre-correction hybrid (2026-06-10)**: estimate/apply-спліт (прелюдія степить стан раз/кадр; decline → той самий план через StageOps), `defer_full_frame` у noise stage (flat/banding → DeferredNoiseOps, refresh-кадри повністю CPU), нові оп pow/sin/compare/min_max, слоти calib:flat/calib:banding(generation)/ones, PRE_CORRECTION у негодації+STREAM_RESIDENT_STAGES. **Відхилення від DEC_04-літери (виміряне): аналітичні оп замість 256-LUT** (tone = luma-gain; WB>1 поза uint8-доменом). Review **BLOCK→fixed→PASS**: темні сцени — сирий аналітичний tone-gain розходився до 0.61 → лума квантована до референс-LUT-сітки (повна парність із bucket-0 crush); + W2-W6 (чесний decline-таймінг, trim-із-gap замість whole-segment reject, VRAM-облік, dark-тести). **Live-вимір спростував виграш @640×480** (RESIDENT 20-24 vs CPU 15-17 мс) → size gate 0.6 MP за виміряним crossover (1.30×@0.92 MP); live verify: gate активний, чесні label, hot-switch OK. ≤1.2e-3 ≤1/255 вкл. темні кадри; 288 pytest (+24); docs: SP_PO 02_08 + SP_SND 02_02 + PL_PO. **Committed 4d576a5**
- [ ] Наступний інкремент: 6g motion probe (розблоковано 6d), rolling/SUBPIXEL resident state, [5] fft_enhance
- [ ] §3.1.10 нові кандидати (записано 2026-06-10, "Ок" розробника): **R-L warm-start** (старт з деблюреного попереднього кадру, очікувано ~3-5×, бенчмарк-гейт) + **deblur full-skip** (кешований вихід при незмінному вході EMA); обидва opt-in, reset on scene_change. [8] AI-корекція → backlog, окрема концепція
- [ ] User visual verify на live UI → commit

**Activity:**
- 2026-06-10: 6d завершено: review BLOCK (темні сцени) → квантована лума → re-review PASS; live-вимір на реальній камері спростував standalone-виграш на 640×480 → size gate `_PRECORR_RESIDENT_MIN_PIXELS`=0.6 MP (виміряний crossover; ризик «Python-диспатч дрібних кернелів» із Phase-6 списку підтвердився вдруге після 6e). Камера підтримує лише 640×480 → high-res резидентний шлях верифіковано офлайн на тому ж GPU (1.30×@0.92 MP, 1.19×@2.07 MP). Сервер перезапущено, стрім зупинено чисто, журнал без помилок
- 2026-06-10: 6d реалізовано (бенчмарк-гейт → прототип → код → 19 тестів, 283 pytest). Ключові знахідки: (1) план-літера «exposure+tone через 256-entry uint8-LUT» не виживає контакт — tone-крива є luma-gain (по-канальний LUT її не виражає), а WB-вихід >1 поза uint8-доменом; аналітичний ланцюг (pow/polarToCart-sin/exp/compare+copyTo — всі мають OpenCL-шлях, проба ≤6e-8 CPU≡UMat) точніший (≤5e-4) і з меншою кількістю кернелів; (2) прелюдія мусить степити throttle/smoothing-стан рівно раз — decline-шлях застосовує ТОЙ САМИЙ план через StageOps, а не повторний pre_correct_image; (3) refresh-кадри banding не можна деферити (медіани мають міряти flat-скоригований кадр) — тому на них noise-стадія повністю CPU; (4) banding_generation increment-only навіть через invalidate() — інакше кешований UMat міг би заалізитись на stale-покоління
- 2026-06-10: Перший інкремент Phase 6 реалізовано (6.0/6a/6b/6c-EMA/6f/6h + 6e gate-closed + 6i перший A/B). Ключові знахідки: (1) cv2.min/max(UMat, bare-скаляр) на 3-канальному зображенні заповнює лише перший канал Scalar — chroma зануляється; vocabulary дає clip01 з 4-кортежами + регресійний тест; (2) перші OpenCL-виклики на роздільності компілюють кернели ~620 мс — startup self-test гріє їх до першого live-кадру; (3) R-L gate-closure: Python-диспатч + дрібні кернели з'їдають виграш на capture-роздільності. Очікує review → user verify
- 2026-06-10: Started Phase 6 (developer prioritization). Order: 6.0 → 6a → 6b → 6c/6d/6e/6f → 6g/6h → 6i

### Subtask: R-L warm-start з попереднього кадру (§3.1.10, бенчмарк-гейт)

- **Author:** claude-fable
- **Status:** done
- **Goal:** Виконати беклог-пункт C_PO §3.1.10 «R-L warm-start»: бенчмарк-гейт (≥2×, прецедент PL_PO 6e/DEC_05) → якщо пройдено: opt-in прапорець (конвенція DEC_06), стан у stream-петлі, reset on scene_change, тести, docs. Референс: відкритий пункт у блоці «PL_PO Phase 6» (claude-session), запуск розробником 2026-07-10.

**Intent:** прискорити R-L деблюр на статичній сцені (CPU-шлях після gate-closure GPU-порту 6e); очікуваний результат — виміряний виграш ≥2× на стрім-сценарії, off-режим біт-у-біт. **Вердикт: intent partially met** — виміряно чесно, але гейт FAIL (1.01×), тож прискорення цим шляхом не існує; результат = закриття пункту + спростована передумова, зафіксовані в C_PO.

**Progress:**
- [x] Бенчмарк-гейт: прототип warm-start vs flat-start на синтетичному статичному потоці (640×480 luma) — **FAIL 1.01× < 2×**; розгортка α×PSF×шум (24 конфігурації): flat-start auto-stop = 2–3 ітерації скрізь (передумова «~10» хибна), warm економить ≤1 ітерацію, дрейф ланцюга max|Δ| 0.75
- [x] Docs: C_PO §3.1.10 рядок → закрито гейтом + changelog 2026-07-10 (SP/PL правки не потрібні — код не пишеться, у плані пункт фазою не був)
- [x] Impl/тести/review — N/A за гейтом (код не пишеться; прецедент 6e)
- [x] Побічно: відновлено dev-середовище (`.venv`, python 3.14, cv2 5.0/scipy 1.18 — системний апгрейд ОС стер старі site-packages) — 260 pytest passed, 0 failed; знахідка: NVIDIA-драйвер/OpenCL відсутні (45 skipped GPU-тестів) → spotted-defect todo

**Activity:**
- 2026-07-10 (2-й прохід): Домір на реальному кадрі (test/data/frame_00) + відтворюваний харнес `tests/benchmark_rl_warmstart.py` (прецедент benchmark_mad_alternatives; import-safe, pytest його не збирає). Вердикт посилено: при шумі 0.003–0.01 flat-start = 5–16 ітерацій у середньому (піки до 29), warm-start регресує у 3 з 4 конфігурацій до 0.12–0.34× (кап 50 ітерацій, дрейф max|Δ| 0.92); єдиний випадок на межі — ~2× з дрейфом 0.70 (не робастно). C_PO рядок §3.1.10 + changelog доповнено. Clean-context review: **PASS-with-warnings** — W1/W2 (завищені діапазони) виправлено, N1 (походження 1.01×) уточнено в changelog; незалежний прогін рев'ювера відтворив закриття (ітерації/дрейф точно, таймінги run-залежні)
- 2026-07-10: Гейт FAIL → пункт закрито в C_PO (рядок §3.1.10 + changelog). Бенчмарк: scratchpad bench_rl_warmstart.py + sweep_rl.py; 30-кадровий синтетичний статичний потік, warm-up виключено, steady-state зріз
- 2026-07-10: Відновлено середовище: `python3 -m venv .venv && pip install -e '.[dev]'` (система оновилась до python 3.14, залежності проєкту зникли). Повний pytest 260 pass / 45 skip (усі скіпи — OpenCL/UMat unavailable: NVIDIA-драйвер відсутній у системі, `cv2.ocl.haveOpenCL()==False`)
- 2026-07-10: Subtask створено (запуск `/dev-flow do` розробником). Контекст зібрано: DEC_05=B/DEC_06=B реалізовані, deblur call-site streaming.py:1140-1173, _richardson_lucy стартує з 0.5 (restoration.py:314)

### Subtask: CPU-примітиви precorr+accum (spike precorr_accum_30ms → COMBO A+)

- **Author:** claude-fable
- **Status:** done (committed f44a0f9)
- **Goal:** Досягти цілі розробника «pre-correction + accumulation ≤30 мс/кадр @640×480 на i5-6300U, без втрати кадрів» імплементацією COMBO A зі спайку + два відкладені біт-безпечні важелі (np.take LUT, consume_input).

**Intent:** 30 fps обробки без дропів на новій машині. **Вердикт: intent met** — live fps 29.8 = camera fps (нуль дропів), стадії 47+29→16+11 мс.

**Progress:**
- [x] Імплементація: WB/tone apply → cv2.multiply/merge (біт-у-біт); EMA HARD → squared-compare гейт + scalar addWeighted+copyTo (gated біт-у-біт, blended ≤1e-7; SOFT/disabled/gray незмінні); _lut_map → np.take(mode=clip) із збереженою санітизацією (lut-perf-safety); `consume_input=` kwarg + float32 fast-path у update()
- [x] Тести: tests/test_cv2_primitive_swaps.py (10) — property-еквівалентність примітивів, HARD-EMA vs numpy-референс, fuzz гейта, ownership/no-mutate; повна свита 318 passed / 2 skipped (з RUSTICL_ENABLE=iris)
- [x] Live-верифікація: systemd restart → стрім EMA HARD: precorr 16-20 мс, accum 11 мс, fps 29.8 @ cam 29.8
- [x] Docs: SP_PCR (consume_input контракт + changelog), SP_TAC v1.9, C_PO/PL_PO/spike changelog-и
- [x] Clean-context review: PASS-with-warnings (аліасинг/ownership/HARD-семантика верифіковані незалежно; 3 зауваження застосовано) → commit approval: **розробник утримав** (зміни лишаються в дереві, як і R-L-пакет)

**Activity:**
- 2026-07-10: Review PASS → 3 findings застосовано (ownership-контракт update(), int32-нотатка, SP_TAC v2.0). Commit withheld розробником — обидва пакети (R-L гейт-закриття + cv2-примітиви) готові до коміту з дерева, повторний review не потрібен без нових змін
- 2026-07-10: Імплементовано + тести + live-вимір за одну сесію після спайку. Знахідка (deferred → todo): без RUSTICL_ENABLE=iris resident-тести ПАДАЮТЬ замість скіпу — rusticl-платформа без пристрою обманює haveOpenCL()-guard

### Subtask: Camera idle-stop watchdog + client stopped-state (fix, C_CAM)

- **Author:** claude-fable
- **Status:** done (committed f44a0f9)
- **Goal:** Закрити TD_20260710_camera-idle-stop за запитом розробника: (1) сервер — CameraService самозупиняється без споживачів; (2) клієнт — після зовнішньої зупинки стріму UI переходить у stopped і не шле зайвих запитів.

**Intent:** фонове CPU-навантаження від застосунку ≈ 0, коли ніхто не працює з камерою/стрімом; зайві клієнтські запити після зупинки процесу відсутні. **Live-верифіковано: met** (85%→1% CPU після idle-release; камера відроджується на вимогу за ~1.1 с).

**Progress:**
- [x] Root-cause: (а) будь-який дотик cam_pool.get стартує камеру назавжди (capture-петля + 3 cv2/V4L2-потоки ≈ ядро CPU); (б) pollFps при active:false нічого не робив → клієнт назавжди лишався в running-режимі (500ms control-sync capabilities, гістограми, MJPEG)
- [x] Server: IDLE_STOP_SEC=10 watchdog у _capture_loop (споживачі: get_frame_bgr funnel + histograms; property/capabilities-проби свідомо не рахуються; auto-tune пригнічує); CameraPool.get вже вмів відроджувати
- [x] Client: `_onStreamGone()` у pollFps else-гілці (freeze кадрів, стоп таймерів, uiRunning=false); app.js?v=11
- [x] Тести test_camera_idle_stop.py (4, fake VideoCapture: fire/keep-alive/autotune-suppress/pool-restart); повна свита 322 passed / 2 skipped
- [x] Live: capabilities-дотик → камера piднялась → 10 с idle → «camera 0 idle >10s — releasing», CPU 1.0%; /api/camera/frame → відродження 1.1 с
- [x] Docs: SP_CAM v1.8 (header + changelog); todo закрито
- [x] Clean-context review: PASS-with-warnings → усі W1–W3 виправлено: (W1) гейт isUiRunning у control-sync + _stopControlSync у stopProcessingStream + **read-only проби capabilities/auto-tune-state більше не стартують камеру** (auto_start=False — захист від stale-вкладок з кешованим старим JS, які циклили open/release ~100% CPU); (W2) CameraPool.get переносить requested resolution на відроджений сервіс (+тест, разом 5); (W3) stale.stop() перед створенням заміни (EBUSY-вікно). 323 pytest; live: idle CPU 0–0.5% ЗІ stale-вкладкою, що полить щосекунди
- [x] Delta re-review: **PASS** (усі W1–W3 верифіковано незалежно, cycling зник з live-логу); нове W (unguarded get_property у fallback-гілці capabilities при svc=None → 500 для відключеної камери) + NIT (shape parity auto-tune/state) — обидва застосовано; фінально 323 pytest green, smoke OK
- [ ] Commit approval

**Activity:**
- 2026-07-10: Delta-review PASS → 2 останні знахідки застосовано; сервер перезапущено, smoke-check OK. Готово до коміту
- 2026-07-10: W1–W3 застосовано + серверне посилення проти stale-клієнтів; live-верифіковано (0–0.5% idle). Дельта-рев'ю відправлено тому ж рев'юверу
- 2026-07-10: Реалізовано і live-верифіковано за запитом розробника (продовження діагностики «потоки 18605-09»)

### Subtask: v4l2 TTL-кеш + споживання target_fps (fix ×2, C_CAM/C_WUS)

- **Author:** claude-fable
- **Status:** done (committed f44a0f9)
- **Goal:** Закрити TD_20260710_v4l2ctl-fork-storm і TD_20260710_dead-target-fps одним інкрементом (запит розробника після діагностики «CPU 100% @ 18 fps»).

**Intent:** (1) прибрати fork-шторм v4l2-ctl (~15-20% ядра під стрімом); (2) щоб `streamTargetFps` в UI реально обмежував fps обробки (економія CPU).

**Progress:**
- [x] TTL-кеш 1.0 с v4l2-енумерації (capture.py: controls_full/framesizes/шим controls; unlocked dict, GIL-atomic) + `invalidate_v4l2_cache(device)` при `CameraService.set_control` (шлях configure покритий)
- [x] `_processing_loop` споживає `stream.target_fps` як стелю fps обробки: кадри понад target дропаються до пайплайну (drop_count++), hot-updatable; валідатор: 0 = без стелі, інакше ≥5; дефолт 15 незмінний (тепер реально діє)
- [x] Тести test_fps_cap_v4l2_cache.py (6: cap/uncapped/validator + TTL hit/expiry/per-device/invalidate); повна свита 329 passed / 2 skipped
- [x] Docs: SP_CAM v1.9, SP_WUS v2.5 (target_fps row + changelog); todos закриті
- [x] Live verify: cap працює (fps ≈ 12.4 @ target 15); capabilities 36 мс cold → 2.9 мс cached; знахідка → todo TD_20260710_camera-decode-cost (камерний стек ≈ 1 повне ядро на цій машині — тепер домінуюча вартість стріму)
- [x] Review: PASS-with-warnings → W1 (квантування пейсингу → credit-based schedule) і W2 (гонка ітерації dict при інвалідації → list()-знімок) застосовано; NIT-лічильники виправлено; 329 pytest green
- [ ] Commit approval

**Activity:**
- 2026-07-10: Review PASS → W1/W2 застосовано, 329 green, сервер перезапущено. Готово до коміту
- 2026-07-10: Обидва фікси реалізовано; діагностична передумова — стрім 13-18 fps при 100% CPU: обробка 57% + камера 45% + fork-шторм capabilities 2/с

## Coordination Notes

- 2026-12-24 13:34 [claude-audit-1224] — audit: the hash `f44a0f9` recorded in three Subtask Status lines and in the Shared Activity Log is the pre-amend commit and is not in master; the commit that landed is `4d867ab` (same subject, amended 2026-07-10 19:17). The two unchecked "Commit approval" items (idle-stop and v4l2 TTL-cache blocks) describe work that this commit contains; both blocks are left to their author. This file is 441 lines (cap ~300) with 16 `done` Subtask blocks — archiving them is proposed in the audit report, not done.
- 2026-07-10 [claude-fable] — **Spike «precorr+accum ≤30 мс» CONCLUDED** ([docs/precorr_accum_30ms.spike.md](../../docs/precorr_accum_30ms.spike.md)): ціль досяжна БЕЗ зміни семантики стадій. Корінь повільності на i5-6300U — numpy channel-broadcast множення (60% вартості pre-correction: 19.3 з 33 мс in-process) + per-pixel-alpha бленди бінарного HARD-гейта в EMA (~9 мс). COMBO A (cv2-примітиви, вихід біт-у-біт): 50.1→24.4 мс; COMBO B (+uint8-LUT фолд WB + param-reuse N=4): 19.3 мс ≈ live ~29 ≤ 30 ✅. Config-only недосяжно. Спростовано: threads tuning, float16, RGB-EMA, повний uint8-LUT (tone=luma-gain, Δ=0.55). Нове правило `numpy-broadcast-vs-cv2-primitives` (should). Block-motion у live-конфігу вимкнений (припущення 29 мс «через детектор» — хибне). Live-множник ×1.5 тред-конкуренції на 2C/4T. Наступний крок: `/dev-flow do` інкремент COMBO A (біт-точний, без конфіг-змін), потім B (opt-in per DEC_06).
- 2026-07-10 [claude-fable] — **systemd --user юніт відтворено на новій машині** (запит розробника; спосіб A з rule server-auto-restart): `~/.config/systemd/user/webcam-upscale.service` — WorkingDirectory `~/Projects/WebcamUpscale`, ExecStart через `.venv/bin/uvicorn`, `Environment=RUSTICL_ENABLE=iris`, KillSignal=SIGINT + cgroup-kill (проти orphan-камер). Ручний background-сервер зупинено через `/api/shutdown`, юніт `active`, smoke-check `/api/sources` OK, камера видима. Шаблон у rule оновлено під нові шляхи (був pyenv + стара тека). Керування: `systemctl --user restart|stop|status webcam-upscale`; автозапуск при логіні — `enable` (не вмикав).
- 2026-07-10 [claude-fable] — **Live verify на новій машині: PASS.** Сервер `:8000` (uvicorn без --reload, `RUSTICL_ENABLE=iris`), камера Venus USB2.0 640×480 @ ~30 fps camera-paced. Стрім (pre-corr+motion+accum+R-L) працює; браузерний UI під'єднався і гаряче оновив конфіг (hot-update OK). Backend-мітки чесні: accumulation/upscale на **RESIDENT (rusticl!)** — GPU-зона живе на iGPU; pre_correction CPU ~50 мс; upscale RESIDENT 118 мс (на HD 520, ймовірно, повільніше за CPU — узгоджено з dft-профілем 1.06×). `/api/stream/frame` віддає валідний JPEG. **Живе спостереження:** коли R-L деблюр працював, EMA-таймінг ≈ **921 мс/кадр** — узгоджено з бенчмарк-знахідкою «шумний вхід жене ітерації до капу» (350–1100 мс) → ще один живий аргумент за deblur full-skip і, можливо, за нижчий дефолт `rl_max_iterations` у стрімі. Сервер залишено запущеним для ручної перевірки розробником.
- 2026-07-10 [claude-fable] — **Нове dev-середовище охарактеризовано (розробник: «це інша система, не апгрейд»):** ноутбук Intel HD Graphics 520 (Skylake GT2, 3 CU), NVIDIA немає. OpenCL встановлено (`opencl-mesa` → rusticl; пристрій видно лише з **`RUSTICL_ENABLE=iris`** — потрібен і для pytest, і для uvicorn; системно не персистовано). Повний pytest із GPU: **303 passed / 2 skipped** (усі 43 OpenCL/UMat-тести пройшли — числова еквівалентність тримається на rusticl). R-L warm-start харнес перезапущено: вердикт відтворився (ітерації/дрейф точно, гейт FAIL стоїть). GPU-профіль: resident dft **1.06× @640×480 / 1.19× @1080p** vs CPU (на RTX 2080 Ti було 3.75×/35×) → **на цій машині RESIDENT/UMAT виграшу не дають, CPU — правильний бекенд**; size gate/негодація працюють. Всі абсолютні GPU-цифри в PL_PO Phase 6 і skill gpu/ — RTX-специфічні (freshness-нотатку додано в skill; todo TD_20260710 закрито). GPU-роботу (6g, rolling resident) на цьому залізі мірятиме нема сенсу — виграшів не буде.
- 2026-07-10 [claude-fable] — **Commit withheld розробником** (рішення 2026-07-10 після review PASS): гейт-закриття warm-start + харнес + контекст лишаються НЕЗАКОМІЧЕНИМИ в робочому дереві (docs/pipeline_optimization.concept.md, tests/benchmark_rl_warmstart.py, .dev_flow/*). Наступний контриб'ютор: зміни готові до коміту як `[C_PO]`, повторний review не потрібен, якщо дерево не змінилось.
- 2026-07-10 [claude-fable] — **Домір (2-й прохід) підтвердив і посилив закриття warm-start:** на реальному кадрі при шумі 0.003–0.01 flat-start = 5–16 ітерацій у середньому, піки до 29 (не «2–3 скрізь» — то був артефакт синтетики), і warm-start **регресує у 3 з 4 шумних конфігурацій до 0.12–0.34×** (кап 50 ітерацій, дрейф 0.92; четверта дає 1.4× — < гейта). Тобто закриваємо не лише за «немає виграшу», а й за «є ризик ×3–8 регресії». Відтворюваний харнес: `tests/benchmark_rl_warmstart.py` (review PASS-with-warnings; W1 guard-note + W2/W3-діапазони виправлено). Для deblur full-skip додатковий аргумент: у шумних режимах flat-start R-L = ~120–400 мс/кадр (відкинутий warm-шлях на капі 50 — до ~1.2 с), скіп прибирає все.
- 2026-07-10 [claude-fable] — **R-L warm-start (§3.1.10) закрито бенчмарк-гейтом: 1.01× < 2×.** Для блоку «PL_PO Phase 6» (claude-session): у відкритому пункті «§3.1.10 нові кандидати» половина *R-L warm-start* більше не актуальна — передумова «~10 ітерацій від плаского старту» спростована виміром (auto-stop = 2–3 ітерації скрізь по сітці α×PSF×шум). *Deblur full-skip* лишається відкритим і тепер є єдиним CPU-важелем деблюру (R-L @2 ітерації ≈ 60 мс/кадр @640×480 — скіп прибирає все). Env-нотатки: проєкт тепер має власний `.venv` (системний python → 3.14 стер старі пакети; cv2 5.0/scipy 1.18, 260 pytest green); **NVIDIA-драйвер/OpenCL відсутні в системі** — RESIDENT/UMAT-шляхи тихо деградують у CPU, 45 GPU-тестів skipped (зафіксовано в todos).
- 2026-06-03 [claude-session] — **MAD fix-cycle done (C_SND_DEC_01 resolved → variant B).** `noise_detection.py` step [c]: `local_mad` now float box mean-AD (`cv2.blur`×0.845) instead of uint8 median-of-abs-dev; `local_med` unchanged. **Live verify:** defects 44316→3078 (~14%→~1%), pre_correction 41→35ms, fps 16.7 (capture-bound at this config). Synthetic recall 1.0 on realistic hot/dead. +2 regression tests; 162 pytest. Docs propagated: C_SND concept §3.1.1/§3.1.1a/DEC_01, SP_SND_02_02 pseudocode, PL_SND backlog→done, C_PO hotspot row. **Pre-commit review (clean-context subagent): PASS** — bit-identical to_uint8 confirmed, .copy() removal safe (no in-place mutation; noise path copies input), box mean-AD sound (0.845, min_mad floor, per-channel determinism preserved). 2 cosmetic warnings applied (to_uint8 aliasing docstring; benchmark dead const). **Open:** user manual live verify → commit. Next speed lever for stream: throttle detection every N frames (static defects).
- 2026-06-03 [claude-session] — Phase 5b automated live verify PASS (see Phase 5b Activity). **Finding (minor, deferred):** when `numerical_validation.enabled=true`, the `NumericalValidationReport` is computed in `run_pipeline` and set on `PipelineExecutionResult.validation`, but `_pipeline_result_payload` does **not** serialize it → the report never reaches the API/UI (`/api/results` shows `validation: <none>`). Defaults off; equivalence is covered by 18 pytest. Candidate for a propagate/follow-up (surface validation in the batch payload + stream stats). Does not block commit.
- 2026-06-01 [claude-session] — Phase 5b pre-commit review (clean-context subagent): **PASS** (no blocking). Confirmed UMAT results genuinely used, honest backend/transfer reporting (no-op UMAT stage → CPU), cv2.error CPU fallback, UMAT⊥CPU_PARALLEL, Wiener post-readback `[...,0]` slice correct, `compute_ms=max(total−transfer,0)`, `optimization=None`/`OFF` bit-identical. **Applied 3 of 5 warnings:** (1) reordered validation double-run to run UMAT first → CPU reference skipped entirely for no-op stages; (2) reuse `passed` from `validate_numerical_equivalence` instead of recomputing; (3) SP_PO_05_02 note that UMat FFT paths use relaxed ≤1e-3. **Deferred (recorded):** MOTION/FFT_FILTER inert plan entries (in `_PLAN_STAGES` but not dispatch-routed — out of Phase 5b scope, report CPU honestly); RESIDENT→CPU clamp drops CPU_PARALLEL for restoration/upscale (edge-only, those stages aren't parallelized). 142 pytest pass after fixes.
- 2026-06-01 [claude-session] — Phase 5b started. User chose full UMat scope (all 3 stages) + run_pipeline-only wiring. Design: `umat_ops.StageOps`/`UMatOps` (cv2 ops dispatch on ndarray vs cv2.UMat, identical method bodies — only to_device/to_host differ); CPU fallback on cv2.error re-runs the stage with CPU ops; transfer/upload/readback counters tracked on the ops instance for the timing report. RESIDENT (Level 2, unbuilt) degrades to UMAT/CPU via clamp_plan_to_implemented. scipy carry-over (Phase 3 review) stays deferred — no scipy stage is parallelized in this increment.
- 2026-06-01 [claude-session] — Phase 5a pre-commit review (clean-context subagent): **PASS** (no blocking, no warnings). Full negotiation matrix traced clean; enum-identity risk sidestepped via `.value` comparison; query never raises; cache+force sound; `gpu` default_factory no regression. Closed nit: added SP_PO_03_01 warning (mode==OFF + explicit per_stage/runtime_preference ignored) + 2 tests → 124 pytest. Deferred (recorded): vram auto-detect → Level 2, runtime_preference → Phase 6.
- 2026-06-01 [claude-session] — Phase 4 pre-commit review (clean-context subagent): **PASS** (no blocking, no warnings). Verified all `_*_t0` markers defined before use, type-ignore on grain access is sound (short-circuited by `_acc_parallel`), models match SP_PO_01_10/01_11, CPU-run zero-transfer invariant holds, no regression from defaulted `timing` dataclass field. Closed one nit: added MOTION assertion to the timing test. 110 pytest pass.
- 2026-06-01 [claude-session] — Pre-commit review (clean-context subagent): **WARNINGS, no blocking issues**. Verified bit-exact TILE reduction (2D+3D), edge-tile halo math, ex.map order-preserving merge, pydantic enum-key round-trip, cpu=None ≡ serial. One non-blocking warning: scipy half of oversubscription guard is inert for the wired (numpy) accumulation path and not reliably thread-local — cv2 half is the effective lever. Fixed docstring to state this accurately + recorded PL_PO Phase 5 carry-over (limit scipy workers inside the worker op for RESTORATION/MOTION). No code-behavior change.
- 2026-06-01 [claude-session] — Concept-only increment: added **Incremental (dirty-region) processing** as an orthogonal axis to C_PO (DEC_02, variant A) — stream-only, local-stages-only, reuses [C_MOT] `BlockMotionDetector` mask. §3.1.7 + §1.1 axis + Scope/deps/edge/API. **Not yet propagated to SP_PO/PL_PO** (proposed; spec/plan when it moves to implementation). Concept stays `draft`.
- 2026-06-01 [claude-session] — L0.5 split into foundation (P1–2, landed, fully unit-tested, dormant) and wiring (P3, next). P3 changes hot-path signatures across the orchestrator and will need live verify on the running app, so it's a separate increment. Levels 1–2 unchanged (planned/backlog).
- 2026-06-01 [claude-session] — Spec scope decided by user: **Full SP_PO (Levels 0–2)** (not just L0.5). GPU Levels 1–2 written at ComputeDispatch-abstraction altitude with DEC_05 (GPU FFT implementation) left OPEN until PL_PO Level 2 phase — keeps the spec honest for research-stage GPU work while passing the gate. Concept + spec both stay `draft`.
- 2026-06-01 [claude-session] — Concept sync (separate increment from original authoring): the original "Concept authoring" subtask stays `done`; this synced the body to match landed code rather than re-opening it. No GPU work landed since — only Level 0 (CPU FFT) shipped, so SP_PO/PL_PO remain unwarranted and concept stays `draft`.
- 2026-06-01 [claude-audit] — Reconciled Current Work Item: phase `implement`→`concept`, traceable ID `PL_WUS (phases 13-21)`→`C_PO`. Evidence: C_PO's own deliverable (GPU offload) concept is still `draft` and no `SP_PO`/`PL_PO` exist on disk; the old `implement` label tracked PL_WUS phases 13-21, which are C_WUS work already shipped (5349972/ec364e8), not C_PO's. No subtask block touched.

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| Restoration: 9 FFT ops (Wiener), up to 500 iter (R-L) | `src/webcam_upscale/restoration.py` | claude-session |
| Accumulation: IBP 5 iter × N warpAffine, max-of-min O(n²) | `src/webcam_upscale/accumulation.py` | claude-session |
| Motion: phaseCorrelate FFT-based | `src/webcam_upscale/motion.py` | claude-session |
| Shader runtime: OpenGL + Vulkan, 3-pass upscale pipeline | `src/webcam_upscale/shader_runtime.py` | claude-session |
| libplacebo: FBO pool, pl_dispatch, shader cache, DR buffers | Web research (deepwiki) | claude-session |
| mpv: vo_gpu texture upload, async cmd queue, zero-copy DR | Web research (deepwiki) | claude-session |

## Shared Activity Log

- 2026-07-10: **Committed f44a0f9** — обʼєднаний інкремент (рішення розробника: один коміт): R-L warm-start гейт-закриття + cv2-примітиви ≤30 мс (fps 11→29.8) + camera idle-stop watchdog (idle 85%→0.5%) + v4l2 TTL-кеш + target_fps consumption. 4× clean-context review PASS, 329 pytest, live-верифіковано на i5-6300U — claude-fable

- 2026-07-10: **R-L warm-start закрито гейтом** (1.01× < 2×, передумову «~10 ітерацій» спростовано: auto-stop = 2–3 ітерації від плаского старту). C_PO §3.1.10 + changelog оновлено, коду немає. Side: відновлено `.venv` (python 3.14), 260 pytest green; NVIDIA/OpenCL зникли з системи → todo — claude-fable
- 2026-06-10: **Committed 4d576a5** — PL_PO Phase 6d: resident pre-correction hybrid (DEC_04). Estimate/apply-спліт + аналітичні оп (виміряне відхилення від 256-LUT-літери) + квантована лума (review BLOCK→PASS, парність ≤1.2e-3 вкл. темні кадри) + size gate 0.6 MP (live-вимір: @640×480 CPU швидший; ≥720p RESIDENT 1.3×). 288 pytest (+24). User-approved — claude-session
- 2026-06-10: **Committed e9bf33a** — PL_PO Phase 6 перший інкремент: 6.0 docs rework + 6a vocabulary (15 оп, Scalar-пастка clip01) + 6b ResidentChainExecutor + 6c EMA resident + 6e gate-closed (R-L 1.01×<2×) + 6f стадія [7] + 6h uint8-readback/JPEG-кеш + §3.1.10 нові кандидати (R-L warm-start, deblur full-skip) + [8]→backlog. Review BLOCK→fixed→PASS. Live: 27 fps, RESIDENT 31.7 мс vs UMAT 51 / CPU 38. 264 pytest. User-verified — claude-session
- 2026-06-10: **Committed 08b64e9** — PL_PO Phase 8: `_fuse_max_of_min` O(N²)→O(N) two-register second-maximum form, bit-exact (`array_equal`) vs preserved reference; 213→77 мс @N=8 HR; review PASS (350-trial fuzz); 212 pytest (+15) — claude-session
- 2026-06-10: **Committed b0b897c** — GPU FFT spike + SP_PO_DEC_05=B + PL_PO Phase 6 sub-phases 6.0–6i + PL_PO_DEC_03/04/05 + Phase 8 (O(N) max-of-min) + skill gpu/. Review: BLOCK→fixed (pad-vs-crop уніфіковано до crop; 1080p ремір ~0.55 мс steady-state; typo/Progress) → PASS — claude-session
- 2026-06-10: **Phase 6 full plan authored** — PL_PO Phase 6 розгорнуто в підфази 6.0–6i (вся по-піксельна обробка [2]–[8] в одну резидентну OpenCL/UMat-зону, 1 upload → 1 uint8-readback). Per-stage inventory (delegated), 3 нові DEC resolved (DEC_03 одна зона / DEC_04 pre-corr гібрид / DEC_05 R-L порт ≥2× гейт). Наступний крок: Phase 6.0 docs rework — claude-session
- 2026-06-10: **Spike gpu_fft concluded** (docs/gpu_fft.spike.md) — OpenCV HAS GPU 2D-FFT (T-API/OpenCL `dft(UMat)`: 0.48 ms @640×480 resident vs 1.8 CPU; rel-err 1e-7); silent ×40 CPU fallback on non-2/3/5-smooth sizes (measured); resident chain must stay in one GPU API. Skill `gpu/gpu-fft-opencv-opencl` persisted. **SP_PO_DEC_05 resolved = B** (developer-approved): cv2 UMat dft chain; PL_PO Phase 6 unblocked (backlog, awaiting prioritization) — claude-session
- 2026-06-10: **Committed 6e0e983** — PL_PO Phase 7 (copy sweep + defect/banding throttle + StreamSceneState + param_smoothing). 2× review PASS, 197 pytest, live 37.3→16.5 ms / 20.8→29.7 fps. Next C_PO increments: scene-state consumers #2-4, JPEG cache, SUBPIXEL incremental fusion, DEC_03 stage-pipelining — claude-session
- 2026-06-10: **PL_PO Phase 7 implemented** (DEC_04/05/06 resolved A/B/B per developer approval) — copy sweep + AdaptiveDefectState throttle/selective median + scene_state.py + param_smoothing. Review PASS (4 warnings applied), 197 pytest (+14), bench 32.7→8.0 ms @640×480, live 37.3→16.5 ms / 20.8→29.7 fps. Open: user manual visual verify → commit — claude-session
- 2026-06-10: Algorithm-review concept increment (doc-only): C_PO status sync (L0.5 landed / L1 in verify) + new §3.1.9 data-path audit + §3.1.10 Param-reuse axis + §3.1.11 StreamSceneState axis + DEC_04/05/06 open → awaiting developer decisions. Log overflow archived to session_history/session_2026-06-10.md — claude-session
- 2026-06-03: **Committed ad4672f** — [C_CAM] Phase 10 (full V4L2 control enumeration + auto-exposure). Review PASS, 173 pytest, live FPS 8.3→17.7 — claude-session
- 2026-06-03: **C_CAM Phase 10 implemented** (the TODO filed earlier) — full typed V4L2 control enumeration (`_query_v4l2_controls_full`/`_parse_v4l2_ctrls_menus`, 12 vs 7 controls), `CameraControlInfo` +control_type/menu_items/active, `CameraService.set_control` (v4l2-ctl --set-ctrl), api capabilities/configure by-name, typed UI (app.js?v=6). **Live: auto_exposure=Manual → camera_fps 8.3→17.7** (solves the FPS finding). 173 pytest (+6), review PASS. Docs: PL_CAM Phase 10 DONE + C_CAM §2.1. Uncommitted — awaiting commit — claude-session
- 2026-06-03: **Committed c627542** — Phase 5b UMat + C_SND MAD fix + C_PCR pre-correction perf + UI FPS badge + C_CAM TODO (one combined commit; tree entangled Phase 5b with session work in shared files). 167 pytest, all reviewed. Open: DEC_03 (pipeline granularity) → Increment 2 — claude-session
> Older entries (2026-05-21 … 2026-06-03) archived to `../session_history/session_2026-06-01.md`, `../session_history/session_2026-06-10.md`, and `../session_history/session_2026-07-10.md`.
