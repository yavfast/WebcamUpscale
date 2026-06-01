# Task: C_PO — Pipeline Processing Optimization

| Field | Value |
|-------|-------|
| **Task ID** | C_PO |
| **Created** | 2026-05-21 |
| **Last updated** | 2026-06-01 |
| **Status** | in-progress |
| **Contributors** | claude-session |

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
- [ ] Phase 5b — UMat hot-path wrappers + wire resolve into run_pipeline (separate increment, needs live verify)

**Activity:**
- 2026-06-01: Confirmed OpenCL available on dev box (NVIDIA RTX 2080 Ti, 10.8 GB) → Level 1 is live-verifiable. Split Phase 5 into 5a (foundation, this) + 5b (UMat wrappers).
- 2026-06-01: Implemented decision layer (dormant — no runtime consumer yet, mirrors Level 0.5 foundation/wiring split). 122 pytest pass; uncommitted, pending review.

## Coordination Notes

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

- 2026-06-01: PL_PO Phase 5a (Level 1 foundation) — GPU config models + acceleration.py (caps query + plan resolution); dormant decision layer. 122 pytest. Uncommitted, pending review — claude-session
- 2026-06-01: Committed **03b7451** — PL_PO Phase 4 (timing report). Review PASS, 110 pytest. Level 0.5 complete (Phases 1–4). Remaining: Levels 1–2, Incremental SP/PL propagation — claude-session
- 2026-06-01: PL_PO Phase 4 done (uncommitted) — timing report models + per-stage instrumentation in run_pipeline; 110 pytest. Pending pre-commit review + commit. Remaining: Levels 1–2, Incremental SP/PL propagation — claude-session
- 2026-06-01: Committed **75660bc** — C_PO Level 0.5 (Phases 1–3) + SP_PO + PL_PO + Incremental axis. Review WARNINGS-only, 108 pytest. Remaining: PL_PO Phase 4 (timing report), Levels 1–2 — claude-session
- 2026-06-01: Concept C_PO — added Incremental (dirty-region) axis (§3.1.7, DEC_02; reuse C_MOT block mask); concept-only, no spec/plan yet — claude-session
- 2026-06-01: Level 0.5 Phase 3 — accumulation fusion wired (TILE, bit-exact); restoration/motion left serial (low benefit); 108 pytest pass — claude-session
- 2026-06-01: PL_PO authored + Level 0.5 Phases 1–2 implemented (models config + parallel.py + 15 tests); 103 pytest pass; server restarted — claude-session
- 2026-06-01: Subtask "SP_PO specification (Levels 0–2)" → done; SP_PO authored (draft), docs/_index.md + concept Specification link updated — claude-session
- 2026-06-01: Subtask "Concept sync to current state" → done (concept body now reflects landed Level 0) — claude-session

> Older entries (2026-05-21 task-creation + initial analysis) archived to `../session_history/session_2026-06-01.md`.
- 2026-05-21: Concept C_PO written (draft) — claude-session
- 2026-05-21: C_WUS updated to v1.9 — video stream mode, adaptive camera, pre-correction, AI correction, optional stages, UI layout — claude-session
- 2026-05-21: SP_WUS updated to v1.12 — 8 new data structures, 6 new contracts, flexible pipeline stages, video stream API — claude-session
- 2026-05-21: PL_WUS updated to v1.12 — 9 new phases (13-21): models, pre-correction, adaptive camera, FFT filter, AI correction, flexible orchestration, video stream, API, frontend — claude-session
- 2026-05-21: Phases 13-21 implemented — new models, pre_correction.py, fft_filter.py, ai_correction.py, streaming.py, flexible pipeline, API stream endpoints, pipeline-ordered UI — claude-session
