# Task: PL_REFACTOR — Code Audit Refactoring

- **Task ID:** PL_REFACTOR
- **Created:** 2026-06-21
- **Last updated:** 2026-12-24 13:34 (audit: Status reconciled to done)
- **Status:** done
- **Contributors:** claude-audit

## Current Work Item

- **Document:** [refactoring_20260621_092343.plan.md](../audit/refactoring_20260621_092343.plan.md) (PL_REFACTOR)
- **Phase:** implement
- **Traceable ID:** PL_REFACTOR

## Description

_(claude-audit)_ Plan produced by `/dev-flow audit code` (2026-06-21): 15 active items + 8 backlog.
This task executes selected items through the standard implement → review → verify → commit pipeline.
Pass 1 scope (user-selected "low-risk trivial batch"): **CF-01** (event-loop fix), **CF-10** (GPU
error-code + helper), **CF-07b** (monotonic dark-frame dirty flag).

## Subtasks

### Subtask: low-risk trivial batch (CF-01 + CF-10 + CF-07b)

- **Author:** claude-audit
- **Status:** done
- **Goal:** Implement the 3 contained fixes, run functional tests, clean-context review, verify, commit.
- **Progress:**
  - [x] CF-01 — `camera_configure` → `run_in_executor`
  - [x] CF-10 — `require_gpu_available` helper + rename `GPU_UNAVAILABLE` → `GPU_BACKEND_UNAVAILABLE` (4 sites)
  - [x] CF-07b — `_dark_frame_dirty` bool → `_calibration_version` monotonic counter
  - [x] Functional tests — full suite 288 passed, 0 fail
  - [x] Clean-context review — PASS (nits only)
  - [x] Verify (live) + commit approval — L1+L3 pass, user live-verified, commit approved
- **Activity:**
  - 2026-06-21 — scope confirmed (low-risk batch); read all edit sites; verified no test references GPU_UNAVAILABLE / _dark_frame_dirty.
  - 2026-06-21 — implemented all 3; 288 pytest pass; clean-context review PASS (no blocking). Server restart + manual live-verify pending before commit.
  - 2026-06-21 — verify: L1 regression 288 pass; L3 read-only live smoke all HTTP 200 (server serving patched code; camera at index 0 present). Manual live checks (CF-01 non-blocking configure, CF-07b hot calibration) handed to user; awaiting confirmation before commit.

### Subtask: CF-07a — set_resolution thread-restart lock

- **Author:** claude-audit
- **Status:** done
- **Goal:** Close the other half of CF-07 — the unsynchronized `set_resolution` restart race. Implement, test, review, verify, commit.
- **Progress:**
  - [x] CF-07a — restart via lock-guarded `stop()`/`start()` (camera_service.py)
  - [x] Functional tests — full suite 288 passed, 0 fail
  - [x] Clean-context review — PASS (1 out-of-scope residual-window note)
  - [x] Verify (live smoke + restart) + commit approval — approved
- **Activity:**
  - 2026-06-21 — continued from `do continue`; implemented CF-07a by delegating to existing lock-guarded stop()/start() (non-reentrant lock can't wrap the sequence); 288 pytest pass; clean review PASS.

### Subtask: CF-04 — StreamManager + noise_profiles test coverage

- **Author:** claude-audit
- **Status:** done
- **Goal:** Close the zero-coverage `must` gap with new test files (test-only, no src change).
- **Progress:**
  - [x] tests/test_streaming.py — 7 tests: StreamManager start/get_frame/stop happy path, double-start (STREAM_ALREADY_RUNNING), stale-id ×3 (STREAM_NOT_FOUND), get-after-stop, hot update_config; fake duck-typed camera service, guaranteed teardown.
  - [x] tests/test_noise_profiles.py — 6 tests: save/load round-trip + array equality, missing→None, list/delete (both branches), get_calibration_arrays (present+absent), PROFILE_CORRUPTED + graceful list.
  - [x] Full suite 301 passed; clean-context review PASS (2 LOW nits applied).
  - [x] Verify — regression suite (test-only change, no live needed).
- **Activity:**
  - 2026-06-21 — authoring delegated (threaded run-fix loop); reviewed both files as genuine; applied 2 review nits; 301 pytest pass. Awaiting commit approval.

### Subtask: CF-03 — accumulation shape-change guard + SP_TAC propagate

- **Author:** claude-audit
- **Status:** done
- **Goal:** Close CF-03. Investigation showed the spec'd batch contract is doc-stale → reframed (user-approved) to a live guard + propagate.
- **Progress:**
  - [x] Investigated: SP_TAC §02_01 AccumulateFrames = removed batch API (no live entry point); live path is RollingAccumulator.update.
  - [x] Code: `_frame_shape` guard in `RollingAccumulator.update` → `reset_state()` on mid-stream shape change (prevents np.stack/running-sum crash swallowed by CF-06 catch-all).
  - [x] Test: test_rolling_accumulator_resets_on_frame_shape_change (reviewer-confirmed fails without guard).
  - [x] Propagate: SP_TAC v1.8 — §02_01 flagged removed-batch; §03_01 documents rolling shape-reset.
  - [x] Full suite 302 pass; clean-context review PASS; server restarted.
- **Activity:**
  - 2026-06-21 — Upstream Escalation: surfaced doc-staleness as a fork; user chose reframe (guard + propagate). Implemented both; 302 pytest; review PASS.

### Subtask: CF-02 — incremental rolling-weighted sum (+ SUBPIXEL fork)

- **Author:** claude-audit
- **Status:** done
- **Goal:** Stop ROLLING_WEIGHTED rescanning the whole window each frame; implement an exact incremental positional-weighted running sum. Surface the SUBPIXEL half as a design decision (sliding-reference re-alignment can't be cached without changing output).
- **Progress:**
  - [x] WEIGHTED — two float64 running sums (`Σi·fᵢ`, `Σfᵢ`); O(1) full-frame ops/frame vs O(window). Staleness-safe via deque-identity + last-newest-frame check (handles hot strategy switch + window resize → rebuild).
  - [x] Bench: parity max-abs-diff 1.2e-7; speedup 1.4×/2.6×/4.6× @ n=8/16/30 (cost flat in n).
  - [x] Functional tests (parity + window-resize + strategy-excursion rebuild) — 3 added, 305 pytest pass.
  - [x] Propagate SP_TAC v1.9 (live positional-weight algorithm + incremental invariant §02_02; flagged stale `1/noise` §03 batch pseudocode).
  - [x] Clean-context review — PASS (no blocking; reviewer hand-verified algebra + all 4 rebuild-trigger edge cases incl. excursion+eviction & SUBPIXEL in-place purge; chroma equivalence; no output aliasing; tests genuine).
  - [x] Verify — L1 regression 305 pytest pass; L2 live end-to-end: ROLLING_WEIGHTED stream (camera 0, window 16) ran 126 frames @ ~30 fps, 0 drops, err=None, clean stop — frames 17+ exercised the `was_full` eviction-delta path in production. L3 smoke (/, /api/sources, /api/ui/state → 200). Only the user's manual visual-quality check remains before commit.
  - [x] SUBPIXEL: fork presented; user chose **defer to C_PO increment** (re-anchoring changes output; overlaps C_PO "SUBPIXEL incremental fusion"). Plan CF-02 annotated.
- **Activity:**
  - 2026-06-21 — continued from `do continue`; scope = CF-02 (P1). Derived exact incremental algebra (verified worked example a..e, window 3). SUBPIXEL: sliding-oldest-reference defeats identity caching → behavior decision required.
  - 2026-06-21 — implemented WEIGHTED incremental + 3 tests; bench parity 1.2e-7, flat-cost speedup; SP_TAC v1.9. 305 pytest pass. Clean review PASS. Server restarted, L3 smoke 200. Awaiting user live-verify before commit.

## Coordination Notes

- 2026-12-24 13:34 _(claude-audit-1224)_: audit — header Status `in-progress` → `done`. Evidence: all 5 subtasks are `done` with no open Progress item, and their commits e649071, 38e4710, 0b15f09, b8fd2cf, 92033a7 are in master. The plan PL_REFACTOR itself stays `in-progress` with 9 open top items (CF-05, CF-06, CF-08, CF-09, CF-11…CF-15) and 8 backlog items; whether to run, defer or close it is the developer's decision (audit report of 2026-12-24).
- 2026-06-21 _(claude-audit)_: CF-02 SUBPIXEL half handed to C_PO. The audited "cache alignment offsets + warped HR frames" fix is infeasible without re-anchoring the sliding oldest-frame reference, which changes output → belongs with the existing C_PO "SUBPIXEL incremental fusion" backlog increment (needs a reference-anchoring design decision), not this refactoring pass. CF-02 in this task = WEIGHTED only.
- 2026-06-21 _(claude-audit)_: CF-03's audited contract was doc-stale (batch API removed). Handled via Upstream Escalation — guard (code) + SP_TAC v1.8 (propagate), per user decision. The broader CF-06 (narrow the swallowing except) is the proper home for surfacing this class of crash; CF-03 only prevents the specific shape-mismatch one.

## Relevant Context

| Item | Note | Added by |
|------|------|----------|
| utils layer | `require_gpu_available` placed in utils.py (L0); takes device duck-typed via `.value=="GPU"` to avoid importing models into a Layer-0 util; imports `WebcamUpscaleError` (exceptions.py is L0, no cycle) | claude-audit |
| CF-07b pattern | mirror the existing `_param_caches_version` monotonic-counter idiom (streaming.py:620/764/824) | claude-audit |

## Shared Activity Log

- 2026-06-21 — CF-02 (WEIGHTED incremental) done: review PASS, verify green (305 pytest + live 126-frame WEIGHTED run, 0 err), SP_TAC v1.9; SUBPIXEL deferred → C_PO (claude-audit).
- 2026-06-21 — Task created; pass-1 batch CF-01/CF-10/CF-07b started (claude-audit).
