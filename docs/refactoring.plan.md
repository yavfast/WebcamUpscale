# PL_REFACTOR — Code Audit Refactoring Plan

- **Status:** in-progress
- **Created:** 2026-06-21
- **Source:** `/dev-flow audit code` (whole codebase, full mode, 9 base lenses)
- **Provenance:** every item below links ≥1 ConsolidatedFinding (CF-NN). No orphan refactors.
- **Gate:** this is a read-only audit artifact. Execution = standard pipeline (implement → review → verify → commit). Audit changed no source and commits nothing.

## Run summary

- **Scope:** `src/webcam_upscale/` — 24 modules, ~10.4k LOC.
- **Mode:** full (docs/ + `.dev_flow/rules/` + SOLID baseline present → conformance lenses active).
- **Lenses:** standards · architecture · specifications · patterns · duplication · security · correctness · performance · tests.
- **Assumptions (defaulted, not prompted):** scope=whole, lenses=all-base, depth=standard, mode=full, preview_only=false.
- **Excluded / sampled:** the `specifications` lens spot-checked 5 highest-value stages (pre_correction, temporal_accumulation/streaming, motion, noise_detection, pipeline_optimization/resident) + a cross-cutting error-code sweep — not every spec×module pair. Nothing else narrowed.
- **No fast-tracked security:** no `must`-severity exploitable vuln (server binds 127.0.0.1); the real security items are P2/backlog below.

## Priority ranking

`priority = f(severity, blast_radius, effort)`. Quick high-impact wins first; large architectural items ranked by value/effort. Change-class drives the hand-off route (`trivial` → implement→review→commit; `standard` → +spec touch/test/verify; `architectural` → full pipeline).

---

## Top items (active)

### P1 — high impact, do first

**CF-01 — Event-loop-blocking camera-configure handler** · `must` · change-class: **trivial** · ✅ **implemented (pass 1)**
- Source: ARC-1. Location: `api.py:349-358`, `camera_service.py:325,345`.
- `async def camera_configure` calls `svc.set_resolution()` (does `_thread.join(timeout=5)` + busy wait) and `svc.set_control()` (`subprocess.run(timeout=3)`) **directly on the event loop** — blocks it up to ~8s, freezing MJPEG/SSE/UI-state polling for *all* clients. Every other heavy handler uses `run_in_executor`. **Verified.**
- Fix: wrap the resolution/control body in `await loop.run_in_executor(None, _do)` like `camera_capabilities`/calibrate handlers.

**CF-02 — Rolling weighted/subpixel rescan the whole window every frame** · `must` · change-class: **standard**
- Source: PERF-1, PERF-9. Location: `streaming.py:457-514`, `accumulation.py:29`.
- ROLLING_WEIGHTED rebuilds weights + O(window) accumulation each frame; ROLLING_SUBPIXEL re-runs `phaseCorrelate` + Lanczos `warpAffine` for **all N** buffered frames and a full fusion reduction each frame → per-frame cost O(window·HW), scaling with `accumulation_window`. (EMA/ROLLING_MEAN are correctly incremental.)
- Fix: cache per-frame alignment offsets + warped HR frames by frame identity; keep a running weighted sum. Cite `hotpath-shape-derived-cache`.

**CF-03 — Temporal accumulation validation contract absent** · `must` · change-class: **standard**
- Source: SPEC-1. Location: `accumulation.py`, `streaming.py:RollingAccumulator` vs SP_TAC §269-282.
- `INSUFFICIENT_FRAMES` (len<2), `DIMENSION_MISMATCH`, `MASK_DIMENSION_MISMATCH` are specified but raised nowhere → mismatched-size/single-frame inputs crash with raw numpy errors instead of structured 400s.
- Fix: add dimension + frame-count + mask-length guards at the accumulation entry point.

**CF-04 — No tests for StreamManager lifecycle + noise_profiles persistence** · `must` · change-class: **standard**
- Source: TST-1, TST-2. The sole processing entry point (`StreamManager` start/stop/update_config/get_frame, `STREAM_ALREADY_RUNNING`/`STREAM_NOT_FOUND`) and the calibration loader (`noise_profiles` save/load/delete/list/`get_calibration_arrays`, `PROFILE_CORRUPTED`) have **zero** coverage.
- Fix: `test_streaming.py` (fake CameraService: start→get_frame→stop + double-start/stale-id guards); `test_noise_profiles.py` (round-trip into tmp_path + truncated-file → `PROFILE_CORRUPTED`).

### P2 — high value

**CF-05 — Pipeline stage dispatch is ossified + the processing loop is a god method** · `must`/`should` · change-class: **architectural**
- Source: PAT-1 (`must`), ARC-3, PAT-2, PAT-6, PAT-7. Location: `streaming.py:755-1090`.
- `_processing_loop` is a 371-line method doing ≥8 responsibilities; the stage cascade is a hard-wired `if stages.X:` chain with each concrete stage function inlined; the resident path uses a *second*, monolithic `try_process(...)` mechanism that the loop reconciles with repeated `did_<stage>` boolean guards; the "is stage active?" predicate is re-derived inline at 6+ sites with divergent spellings (upscale omits the `.enabled` check others have).
- Fix: introduce a `Stage` protocol (`run(ops, frame, cfg) -> frame`) + ordered registry keyed by `PipelineStageFlags`; make resident just another backend returning `list[StageTiming]`; centralize `config.stage_active(stage)`. **Architectural → start at the pipeline_optimization concept/spec.** This is the headline maintainability item; high effort.

**CF-06 — Blanket `except` in the frame loop swallows per-stage failures** · `should` · change-class: **standard**
- Source: PAT-4, COR-7, COR-4. Location: `streaming.py:1125` (+ `noise_detection.py:157`, `camera_service.py:255`).
- `except Exception: logger.error(...); continue` makes a real per-stage crash (shape mismatch; `ZERO_IMAGE` from `measure_focus` on an all-black intermediate, COR-7) indistinguishable from a transient — the stream "runs" while silently dropping output, no error code surfaced. Capture-open failures (COR-4) also never surface `STREAM_CONNECTION_FAILED`; user sees `NO_FRAME_YET` forever.
- Fix: narrow expected exceptions, count consecutive failures → surface a stream-error state after N; treat `ZERO_IMAGE` in the focus-revert guard as degraded→revert; record capture-open failure reason in stats.

**CF-07 — Camera-lifecycle thread races** · `should` · change-class: **standard** · ⚙️ **CF-07b (dirty-flag) implemented (pass 1); CF-07a (set_resolution lock) remains**
- Source: COR-1, COR-2. Location: `camera_service.py:345-353`; `streaming.py:615` vs `770-775`.
- `set_resolution` writes `self._running`/reassigns `self._thread` **without `self._lock`** (start/stop hold it) → can leave two capture loops on one `cv2.VideoCapture`, defeating the single-owner invariant. **Verified.** Separately, `_dark_frame_dirty` is a plain bool with read→reload→clear; a hot `update_config` landing mid-sequence is silently lost (unlike `_param_caches_version`, deliberately a monotonic counter).
- Fix: take `self._lock` around the `set_resolution` restart; make `_dark_frame_dirty` a monotonic version counter.

**CF-08 — Private cross-module imports (the `_`-prefix leak)** · `should` · change-class: **standard**
- Source: STD-1, ARC-2. `resident.py` imports `_FOCUS_GUARD_MAX_DIM`/`_wiener_filter_packed` from `restoration.py`; `api.py:418` imports `_query_v4l2_controls` from `capture.py`; `streaming.py:510` imports `_fuse_on_hr_grid` from `accumulation.py`. The underscore-contract (don't import) is silently violated — any rename breaks the importer with no public-API guard.
- Fix: promote the genuinely-shared symbols to public names / facade functions in the owning module.

**CF-09 — Security: unconfined file/URL inputs + implicit pickle default** · `should` · change-class: **standard** (SEC-3 trivial)
- Source: SEC-1, SEC-2, SEC-3. Not fast-track (127.0.0.1 bind, no `must`-exploitable), but real:
  - SEC-1 `POST /api/capture` `file_path`/`directory_path` validated for existence only → arbitrary local-file read (`api.py:595-608`).
  - SEC-2 `stream_url` → `cv2.VideoCapture` with only a scheme check → SSRF to internal hosts (`capture.py:720-729`).
  - SEC-3 all 8 `np.load` calls rely on numpy's *implicit* `allow_pickle=False` default (`noise_profiles.py`).
- Fix: confine file/dir paths to an allowlisted base (`Path.resolve()` + `is_relative_to`); deny private/link-local ranges for `stream_url`; pass `allow_pickle=False` explicitly.

**CF-10 — Duplicated GPU-availability guard with the wrong error code** · `should` · change-class: **trivial→standard** · ✅ **implemented (pass 1)**
- Source: SPEC-3, DUP-3. 4 sites (`ai_correction.py:33,71`, `upscale.py:39`, `restoration.py:427`) raise `GPU_UNAVAILABLE` — a code in **no** spec table; the spec code is `GPU_BACKEND_UNAVAILABLE` (correct in `acceleration.py`). **Verified.** Guard is also copy-pasted (restoration even hand-writes `.value == "GPU"`).
- Fix: extract `require_gpu_available(device)` in `utils.py` raising the spec code; replace the 4 sites.

### P3 — worthwhile, schedule after P1/P2

**CF-11 — Luma-pipeline envelope duplicated across 6 sites** · `should` · change-class: **standard**
- Source: DUP-1. `streaming.py`, `fft_filter.py`, `restoration.py`, `shader_runtime.py`, `resident.py` (×3) each reimplement RGB→YCrCb→process-luma→merge-chroma→clip. Fix: a `luma_pipeline(array, ops, fn)` helper shared by CPU + resident.

**CF-12 — Accumulator encapsulation & hot-update safety** · `should` · change-class: **standard**
- Source: PAT-8, PAT-9, COR-3, COR-8. The loop mutates `accumulator._alpha/_strategy/_window*` privates directly; `_window`/`_window_masks` deques must be appended in lockstep (enforced only by docstring); a strategy switch leaves stale chroma EMA state; `config`/`config.stream` are dereferenced at different points within a frame. Fix: `RollingAccumulator.apply_config(stream_config)`; single `(frame,mask)` deque; reset chroma state on strategy change; snapshot config once per frame.

**CF-13 — Error-contract & boundary test gaps** · `should` · change-class: **standard/trivial**
- Source: TST-3,4,6,7,8 + SEC-5. Untested: `ai_correction` error branches; `config` save/load + redaction (assert saved JSON has `***`, not the password); `api` `WebcamUpscaleError`→HTTP-400 mapping + `/api/ui/state` round-trip; `restoration` (`DEBLUR_DIVERGED`/`PSF_REQUIRED`/`INVALID_KERNEL_SIZE`/`ZERO_IMAGE`) and `capture` (`CAPTURE_FAILED`/`EMPTY_SOURCE`/`SOURCE_UNAVAILABLE`/`CAMERA_BUSY`) error codes.

**CF-14 — Per-frame repeated work (cacheable)** · `should` · change-class: **standard**
- Source: PERF-2,3,4,6,7. PSF GAUSSIAN/DISK kernel rebuilt each frame (only FFT_AUTO is content-dependent); pre-correction exposure/tone LUTs rebuilt each frame though `(factor,knee)`/`(p_eff,a,vmax)` are near-constant; acceleration plan re-resolved each frame though invalidated only by `_param_caches_version`; block-motion does a full-res float→uint8 before downscaling; Wiener does per-channel device transfers. Fix: memoize by rounded params / cache by version; downscale before the uint8 cast; hoist transfers out of the channel loop.

**CF-15 — Shape-cache eviction thrash + extract the `shape_cache` helper** · `prefer`/`should` · change-class: **standard**
- Source: DUP-4, DUP-5, PERF-8. The shape-keyed caches (`_FOCUS_MASK_CACHE`, `_RADIAL_FILTER_CACHE`, `_WIENER_FILTER_CACHE`, `_ONES_CACHE`) `clear()` *everything* on overflow → under a param/resolution sweep a churning key evicts the hot stable key (degrades to no-cache); the cache+cap+`writeable=False` idiom is hand-rolled in every builder; `_radial_normalized` grid is recomputed 3× in restoration. Fix: a `@shape_cache(maxsize=N)` decorator (pop-oldest/LRU) reused everywhere; derive disk/high-freq masks from the cached radial grid. (Strengthens `hotpath-shape-derived-cache`.)

---

## Backlog (each carries a return trigger)

| ID | Item | Sev | Class | Return trigger |
|----|------|-----|-------|----------------|
| CF-16 | `models.py` (1592 LOC) split into a per-stage `models/` package (ARC-4, PAT-10) | prefer | standard | when a `models.py` merge-conflict or stage-config change recurs |
| CF-17 | Missing authz + permissive CORS on mutating/shutdown endpoints (SEC-4) | prefer | standard | if the server is ever bound beyond 127.0.0.1 |
| CF-18 | `np.load`/`save_profile` `WRITE_FAILED` not wrapped (SPEC-8); `DARK_FRAME_MISSING`/`FLAT_FIELD_MISSING` warnings not emitted (SPEC-9) | prefer | trivial | next noise-calibration work |
| CF-19 | Remaining duplication: neural-stub branches (DUP-2), resident VRAM-fallback (DUP-6), `_as_float01`→utils (DUP-7), timing boilerplate decorator (DUP-8) | prefer | trivial→arch | when a stage/neural method is next added |
| CF-20 | `camera_service` test (needs a `cv2.VideoCapture` injection seam) (TST-5) | should | architectural | when CameraService internals next change |
| CF-21 | Standards/style nits: logger naming `_logger`→`logger` (STD-2), no logger in shader_runtime (STD-3), import ordering (STD-5), bare `ValueError`→`WebcamUpscaleError` (STD-4/SPEC-6), param tuples→dataclasses (PAT-5), `mask.ndim` log guard (COR-6) | prefer | trivial | fold into any edit touching the file |
| CF-22 | Off-hot-path perf: input_queue latency clamp (PERF-5), RTS-detection vectorize (PERF-10) | prefer | standard | if calibration latency is reported |
| CF-23 | Deferred in-function imports — hoist where no cycle (ARC-5); fusion-strategy tests (TST-9); benchmark file collected by pytest (TST-10) | prefer | trivial | housekeeping pass |

---

## Route to Upstream Escalation (doc-faults — NOT refactoring; → `/dev-flow propagate`)

These are cases where **code is right and the spec is stale** — fix the document, do not bend the code:

- **SPEC-7** — `SP_WUS` still lists batch-era error codes (`OUTPUT_DIR_ERROR`, `WRITE_FAILED`, `INSUFFICIENT_USABLE_FRAMES`, `REGISTRATION_FAILED`, `SCENE_NOT_STATIC`) with zero implementations — stale since batch-mode removal (2026-06-07). Prune.
- **SPEC-4** — `MOTION_DETECTOR_UNAVAILABLE` raised in `motion.py:125` but absent from SP_MOT error table.
- **SPEC-5** — `BRIGHT_DARK_FRAME` / `DARK_FLAT_FIELD` raised in `noise_detection.py` but not in the SP_SND CalibrateDarkFrame/FlatField error tables.
- **SPEC-10** — cluster of internal control-flow codes (`SCENE_CHANGE`, `SHAPE_CHANGE`, `NUMERICAL_DIVERGENCE`) not in their stage error tables.
- **COR-5** — `motion.py` uses `overlap_ratio >= min_overlap_ratio` matching SP_MOT's *verification table* but contradicting its *prose* (`>`). Reconcile prose to `>=`.
- **SPEC-2** (open decision) — `to_float32` silently coerces any dtype, but 3 specs mandate rejecting non-{uint8,float32} with `INVALID_DTYPE`. **Decide:** enforce the invariant (code change) *or* relax the specs (doc change). Record as a `DEC` with a trigger.

## Harvested — proposed rules/skills (propose, never auto-applied → `/dev-flow rule` / `skill`)

- **rule (proposed):** "Cross-thread dirty flags use a monotonic version counter, not a bool" — generalizes the `_param_caches_version` idiom; would have prevented COR-2. Severity should.
- **rule/helper (proposed):** extend `hotpath-shape-derived-cache` with a canonical `shape_cache` decorator (cap + read-only lock + pop-oldest eviction) — see CF-15.
- **skill (proposed, gpu domain):** "GPU-resident stage = estimate-on-CPU / apply-on-backend split (`PreCorrectionPlan` template)" — the canonical pattern for porting a stage to the resident path.
- **helper (proposed):** promote `_as_float01` (float32 fast-path) to `utils.py` (CF-19/DUP-7).

## Cross-lens conflicts

None material. Minor tension: ARC-5 (hoist deferred imports to module top) vs the cycle-avoidance/lazy-load reason some are deferred — resolve per-site during CF-23, not globally.

## Changelog

- 2026-06-21 — Created by `/dev-flow audit code` (whole-codebase, full mode, 9 lenses). 23 consolidated findings from 74 lens findings; 15 active items (P1–P3) + 8 backlog; 6 doc-faults routed to propagate; 4 rule/skill proposals.
- 2026-06-21 — Pass 1 implemented: **CF-01**, **CF-10**, **CF-07b** (low-risk batch). 288 pytest pass; clean-context review PASS; L1+L3 verify pass; user live-verified. CF-07a (set_resolution lock) still open under CF-07.
</content>
