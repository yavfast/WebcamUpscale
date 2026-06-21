# Task: PL_REFACTOR — Code Audit Refactoring

- **Task ID:** PL_REFACTOR
- **Created:** 2026-06-21
- **Last updated:** 2026-06-21
- **Status:** in-progress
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

## Coordination Notes

_(none yet)_

## Relevant Context

| Item | Note | Added by |
|------|------|----------|
| utils layer | `require_gpu_available` placed in utils.py (L0); takes device duck-typed via `.value=="GPU"` to avoid importing models into a Layer-0 util; imports `WebcamUpscaleError` (exceptions.py is L0, no cycle) | claude-audit |
| CF-07b pattern | mirror the existing `_param_caches_version` monotonic-counter idiom (streaming.py:620/764/824) | claude-audit |

## Shared Activity Log

- 2026-06-21 — Task created; pass-1 batch CF-01/CF-10/CF-07b started (claude-audit).
</content>
