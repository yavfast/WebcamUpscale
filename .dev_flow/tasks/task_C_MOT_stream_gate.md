# Task: C_MOT v2 — Streaming Motion Gate (zone bg-subtractors + optional global-shift detector)

- Task ID: C_MOT_stream_gate
- Created: 2026-05-24
- Last updated: 2026-05-24 (v1.5 committed as 238b154; 7 non-blocking follow-ups recorded)
- Status: done
- Contributors: claude-session, claude-block-motion-rework, claude-emaref-fix, claude-deadzone-composite, claude-reviewer-clean

## Current Work Item

- Document: docs/motion_analysis.{concept,sp,plan}.md, docs/temporal_accumulation.{concept,sp,plan}.md
- Phase: fix → concept/spec/plan/implement
- Traceable ID: C_MOT, C_TAC

## Description

User-requested (2026-05-24): the live-stream RollingAccumulator currently smears moving objects because it has no motion gating. Add:

1. Optional **zone-based motion detector** in streaming that produces an approximate per-pixel mask (precision-to-pixel not required). Methods: `MOG2`, `KNN`, plus the contrib quartet `GMG`, `LSBP`, `CNT`, `GSOC`. The accumulator must blend only static pixels and pass-through current frame in moving zones.
2. Optional **global (whole-frame) motion detector** as a separate toggle (user is not yet confident per-zone gating handles sensor regions well). When global motion is detected, the accumulator bypasses blending entirely for that frame.

Docs first, then implementation. Backend gating must mirror UI: both toggles default off (no behavior change for current users).

## Subtasks

### Subtask: Implement streaming motion gate

- Author: claude-session
- Status: in-progress
- Goal: Update C_MOT/SP_MOT/PL_MOT and C_TAC/SP_TAC/PL_TAC; add MotionGateConfig model; introduce ZoneMotionDetector and GlobalMotionDetector in motion.py; wire into RollingAccumulator; surface controls in UI; switch dep to opencv-contrib-python-headless; add tests.
- Progress:
  - [x] Docs updated (C_MOT v1.1, SP_MOT v1.1, PL_MOT v1.1, C_TAC v1.1, SP_TAC v1.1, PL_TAC v1.1, PL_WUS v2.3)
  - [x] models.py — `ZoneMotionMethod`, `GlobalMotionMethod`, `MotionGateConfig`; embedded in `StreamConfig.motion_gate`
  - [x] motion.py — `ZoneMotionDetector` + 6 backends, `GlobalMotionDetector` + 2 methods, factories with contrib fallback
  - [x] streaming.py — `RollingAccumulator.apply_motion_gate` + gated `update` (global-bypass + zone mask blend)
  - [x] pyproject.toml — `opencv-python-headless` → `opencv-contrib-python-headless`
  - [x] UI (index.html, app.js) — controls inside Accumulation → Motion Analysis subsection
  - [x] Tests — 16 new in `tests/test_motion_gate.py`; full suite 58/58 pass
  - [ ] Manual verify: user must reload browser tab — dev-reload is hung on persistent MJPEG/SSE connection (typical `--reload` quirk, not a code issue)
- Activity:
  - 2026-05-24: task created, scope outlined
  - 2026-05-24: docs + code + tests done; 58/58 pytest pass

### Subtask: Replace bg-subtractor stack with simple block-diff detector

- Author: claude-block-motion-rework
- Status: done (pending manual verify in live stream)
- Goal: User asked to simplify — accumulator's purpose is refining static-scene pixels under thermal sensor drift; we just need to find regions with substantial change between frames and bypass the accumulator there. Drop the 6-backend bg-subtractor stack and the separate global-shift detector entirely. Replace with a single block frame-diff detector (gray → blur → downscale → per-block absdiff → threshold).
- Progress:
  - [x] Docs reworked (C_MOT v1.2, SP_MOT v1.2, PL_MOT v1.2, C_TAC v1.2, SP_TAC v1.2, PL_TAC v1.2)
  - [x] models.py — `ZoneMotionMethod`, `GlobalMotionMethod`, `MotionGateConfig` removed; `BlockMotionConfig` added (`enabled`, `block_size`, `downscale`, `diff_threshold`, `blur_sigma`, `dilate_blocks`)
  - [x] motion.py — `ZoneMotionDetector` + bg-subtractor backends + `GlobalMotionDetector` removed; `BlockMotionDetector` + `create_block_motion_detector` factory + `BlockMaskResult` added
  - [x] streaming.py — `RollingAccumulator.apply_motion_gate` → `apply_block_motion`; `update()` simplified to single detector path
  - [x] pyproject.toml — `opencv-contrib-python-headless` → `opencv-python-headless` (contrib stack no longer needed)
  - [x] UI (index.html, app.js) — old `Stream zone detector` + `Stream global detector` collapsibles replaced by single `Stream block-motion gate` with enable + block_size + downscale + diff_threshold + blur_sigma + dilate_blocks
  - [x] tests — `tests/test_motion_gate.py` rewritten (~12 tests covering config validation, factory, first-frame warmup, identical frames, local change, whole-scene change, mask shape invariants, dilate, accumulator integration, hot-swap); stale `test_bgsegm_fallback_to_mog2_when_contrib_unavailable` removed from `tests/test_api.py`
  - [x] pytest run — 59/59 pass; needed to fix per-block mean impl (boxFilter+subsample → `cv2.resize INTER_AREA` for exact block-area mean)
- Activity:
  - 2026-05-24: docs/code/UI/tests reworked from scratch following user's "simple block algorithm" request; no backwards compatibility needed (research project)

### Subtask: Fix residual accumulator ghosting + UI restart bug (v1.3)

- Author: claude-emaref-fix
- Status: done (pending manual verify in live stream)
- Goal: Two issues reported by user after v1.2 landed.
  (1) Accumulator still shows ghost artifacts even when block-motion fires — root cause is the previous-frame-only diff missing slow sub-threshold drift. Fix: switch detector reference from `small_prev` to a self-maintained EMA (`small_ref`), so cumulative drift eventually crosses threshold; default `dilate_blocks` 0 → 1 to kill block-boundary leakage into the static-side neighbour.
  (2) On the first Start after a server restart, the block-motion gate is silently dead until the user re-toggles the checkbox. Root cause: `buildStreamConfig()` returned null when `streamEnabled` checkbox was off, then `startProcessingStream` filled the gap with `{ enabled: true }` and lost `block_motion`. Fix: `buildStreamConfig()` always returns a fully populated payload; caller forces `enabled: true`.
- Progress:
  - [x] Docs reworked (C_MOT v1.3, SP_MOT v1.3, PL_MOT v1.3, SP_TAC note v1.4)
  - [x] models.py — `BlockMotionConfig.dilate_blocks` default 0 → 1; new field `ref_alpha` (default 0.1, range [0.001, 1.0])
  - [x] motion.py — `BlockMotionDetector` state renamed `_small_prev` → `_small_ref` (float32 EMA); motion-block hard-reset + static-block EMA update inside `apply()`
  - [x] static/app.js — `buildStreamConfig()` no longer returns null; `startProcessingStream` / `startStream` updated; default `dilate_blocks` UI value 1
  - [x] static/index.html — `blockMotionDilateBlocks` input default `value="1"`
  - [x] tests/test_motion_gate.py — new tests for `ref_alpha` validation, drift-detection (positive + premise) and the new `dilate_blocks` default; existing tests updated for the new default
  - [x] pytest — 62/62 pass; only motion-gate tests rerun first (16/16), then full suite green
  - [x] dev server — `systemctl --user restart webcam-upscale` (active); persisted UI state has `blockMotionEnabled=True`, `streamEnabled=None` — exactly the scenario the restart bug used to hit
  - [ ] Manual verify: user reloads browser tab, clicks Start; expect block-motion gate active on first run (no need to re-toggle), and visibly less text-edge ghosting vs v1.2

### Subtask: Non-EMA strategy chroma ghost + composite latency (v1.5)

- Author: claude-deadzone-composite
- Status: done (pending manual verify in live stream)
- Goal: User reports v1.3 EMA strategy works well but ROLLING_MEAN / ROLLING_WEIGHTED / ROLLING_SUBPIXEL still show artifacts, plus the corrected stream lags the original by several frames when block-motion gate is on. Root causes diagnosed:
  (1) MEAN/WEIGHTED's chroma path is a SEPARATE EMA (τ≈24 frames) that was NOT mask-aware — luma got purged via the buffer dead-zone, chroma did not → visible chroma ghost.
  (2) SUBPIXEL's `_fuse_on_hr_grid` warps each frame by its phase-correlation offset. After buffer purge, past frames have current-frame values at motion pixels — but the warp lands them on fractional HR-grid positions, then MEAN-fuse blurs same-value samples → smearing.
  (3) Per-frame overhead from the gate tips processing past the 33 ms / 30 fps budget; frames pile up in `input_queue` (capacity 3, drop-oldest) → corrected stream runs N frames behind live. Main cost drivers: GaussianBlur at full res, and `np.where(mask, frame, past)` allocating a fresh (H,W,3) per past frame per call.
- Progress:
  - [x] streaming.py — `_last_dead_zone` snapshot stored by each rolling strategy; `update()` composite uses it (not just current-frame mask) for non-EMA paths. Single change fixes both chroma ghost (MEAN/WEIGHTED) and subpixel smearing (SUBPIXEL).
  - [x] streaming.py — MEAN/WEIGHTED chroma EMA mask-aware: `np.copyto(result_cr, cr_cur, where=dead_zone)`. EMA strategy already had this; consistency now across all strategies.
  - [x] streaming.py — `_purge_window_dead_zone()` helper using `np.copyto` in-place. Was `self._window[i] = np.where(...)` allocating fresh (H,W,3) float32 per past frame — now overwrites in place. For window=6 / 1280×720 saves ~66 MB alloc per call.
  - [x] streaming.py — final composite also uses `np.copyto` (was `np.where`). Saves one more (H,W,3) alloc per call.
  - [x] motion.py — GaussianBlur moved AFTER downscale; σ scaled by 1/downscale to preserve effective bandwidth. INTER_AREA already covers anti-alias for the downscale step. Roughly 16× cheaper on a 4×-downscaled frame.
  - [x] Docs — C_TAC v1.5, SP_TAC v1.5 (composite mask + chroma mask-aware). C_MOT/SP_MOT unchanged at v1.3 — detector logic same, only the perf bit in `_preprocess()` changed.
  - [x] tests — `tests/test_motion_gate.py` `test_rolling_mean_chroma_ghost_cleared_after_motion_clears` regression (motion at red patch → return to green bg → motion-region R must drop near bg, not linger at red); pytest 17/17 motion-gate + 63/63 full suite.
  - [x] dev server — `systemctl --user restart webcam-upscale`, active.
  - [x] Manual verify (user, 2026-05-24): non-EMA strategies confirmed clean, lag gone.
  - [x] Pre-commit review (claude-reviewer-clean): PASS with 7 non-blocking warnings — see Follow-ups below.

## Follow-ups (post-review TODO — non-blocking for this commit)

Recorded from clean-context reviewer 2026-05-24 (`task_C_MOT_stream_gate.md` v1.5 review).

| # | Severity | Item | Where |
|---|----------|------|-------|
| W1 | should | Expose `ref_alpha` as a UI control + add to `_STATE_FIELDS` so it persists. Spec lists it as a tunable; currently no knob. | `static/index.html`, `static/app.js` |
| W2 | nit | `_update_rolling_mean` discards stale `_running_sum` on purge — relies on ordering of `self._running_sum = None` (line ~280) before the `if is None` rebuild check (line ~284). Add a defensive comment or assertion. | `src/webcam_upscale/streaming.py:277-294` |
| W3 | should | `PATCH /api/ui/state` no longer whitelists keys (`_UI_STATE_KEYS` removed). Restore whitelist with block-motion fields included to keep `.ui_state.json` from accumulating stale keys. | `src/webcam_upscale/api.py:~1038-1045` |
| W4 | prefer | `_update_rolling_weighted` recomputes weights O(n) every frame; could be O(1) with incremental sum like rolling-mean. Negligible at 30 fps; cleanup only. | `src/webcam_upscale/streaming.py:332-337` |
| W5 | nit | SUBPIXEL composite-mask code has a fall-through `return blended` when HR scale ratio mismatches — currently unreachable but undocumented. Add assertion / comment. | `src/webcam_upscale/streaming.py:195-218` |
| W6 | should | Dead `startStream` / `stopStream` / `_activeStreamId` code path in `app.js` alongside the new `startProcessingStream` flow. Delete. | `static/app.js:1339-1370` |
| W7 | nit | EMA composite path relies on implicit invariant "EMA never writes `_last_dead_zone`". Add comment or assertion in `update()`. | `src/webcam_upscale/streaming.py:186-190` |

## Coordination Notes

- 2026-05-24 — claude-deadzone-composite — User confirmed v1.3 fixed EMA strategy but reported MEAN/WEIGHTED/SUBPIXEL still ghosted AND any block-motion-enabled run lagged behind the live original. Root-caused to (a) chroma-EMA in MEAN/WEIGHTED ignoring the mask while luma was purged, (b) SUBPIXEL fusion blurring purged-then-warped pixels, (c) detector + composite alloc churn pushing per-frame cost above the 30 fps budget. Single composite-mask change (use buffer-lifetime `dead_zone` instead of current-frame mask for non-EMA) addresses (a) and (b) in one place; chroma EMA mask-aware reset added for belt-and-braces; `np.copyto` (in place of `np.where`) and blur-after-downscale shave the per-frame cost so the input queue stops backing up.
- 2026-05-24 — claude-emaref-fix — User reported residual ghost artifacts even when block-motion fires, plus a UX bug where the gate is dead on the first Start after a server restart until re-toggled. Root-caused (a) to previous-frame-only diff missing slow sub-threshold drift, and (b) to `buildStreamConfig()` returning null when the `streamEnabled` checkbox is off (a flag that is effectively obsolete now that auto-run is the only flow). v1.3 detector reference upgraded to self-maintained EMA; UI fix makes `buildStreamConfig()` always return a populated payload. `dilate_blocks` default bumped 0 → 1 to handle block-boundary leakage.
- 2026-05-24 — claude-block-motion-rework — Per user direction, the v1.1 streaming-motion-gate (6 bg-subtractors + global-shift detector) was **deleted**, not deprecated. Replacement is a single block frame-diff detector. The trade-off (rough block boundaries, possible single-frame flicker) is acceptable per user framing: "З дуже паганого зображення зробити щось краще, тому ідеальна якість і не очікується. Якщо будуть якісь додаткові артефакти, то будемо щось вирішувати по факту їх появи."

## Blocking Issues

_(none)_

## Relevant Context

| File | Why | Added by |
|------|-----|----------|
| src/webcam_upscale/streaming.py | RollingAccumulator host | claude-session |
| src/webcam_upscale/motion.py | new detector classes live here | claude-session |
| src/webcam_upscale/models.py | new config types | claude-session |
| static/index.html, static/app.js | UI controls | claude-session |

## Shared Activity Log

- 2026-05-24 — claude-deadzone-composite — v1.5 landed: composite-mask = dead_zone (rolling strategies only), chroma EMA mask-aware in MEAN/WEIGHTED, np.copyto purge + composite (alloc savings), detector GaussianBlur moved after downscale. Docs SP_TAC + C_TAC v1.5. 63/63 pytest, server restarted active.
- 2026-05-24 — claude-emaref-fix — fix landed: motion.py EMA-reference detector, models.py `ref_alpha` + new `dilate_blocks` default, app.js / index.html UI restart-bug fix, docs v1.3 across C_MOT/SP_MOT/PL_MOT (+ SP_TAC v1.4 note), test_motion_gate.py +3 tests; 62/62 pytest pass; systemctl restart confirmed active
- 2026-05-24 — claude-session — review fix-ups (ROLLING_SUBPIXEL zone-gate, GMG warmup, anchor rename, 4 new tests, exec-offload of cancel endpoint); 67/67 pytest pass. Bulk source edits triggered uvicorn `--reload` wedge → orphan PID 58964 holding `/dev/video0` → recovered per skill procedure. Skill updated with new pitfall #7 documenting the AI-self-trigger pattern.
- 2026-05-24 — claude-session — task created for streaming motion-gate feature
