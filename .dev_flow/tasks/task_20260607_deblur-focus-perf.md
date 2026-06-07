# Task: Deblur FPS — focus-guard cost (downscale + mask cache)

| Field | Value |
|-------|-------|
| **Task ID** | 20260607_deblur-focus-perf |
| **Created** | 2026-06-07 |
| **Last updated** | 2026-06-07 |
| **Status** | done |
| **Contributors** | claude-session |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `docs/deblur.{concept,sp,plan}.md` |
| **Phase** | fix |
| **Traceable ID** | C_DBL / C_PO |

## Description

User reported FPS просідає на етапі deblur. In-process benchmark of `restore_image`
(Wiener+Gaussian) overturned the "redundant copies" hypothesis: the dominant cost is
the **focus-revert guard** — `measure_focus` runs twice per frame (sharpness before vs
after) and each call does a full-frame `to_gray` + `cv2.dft` + rebuilds a radial
high-freq mask. Measured: deblur total 47.7 ms @640×480 / 215 ms @1080p, of which
`measure_focus`×2 = 25.6 ms / 168 ms; the Wiener deblur itself is only 6 ms / 31 ms;
redundant `to_float32` copies are 0.3 / 2.3 ms (negligible).

Fix (user-approved scope): accelerate `measure_focus` for the guard (≤256px downscale +
cache the shape-only radial mask) and drop the redundant `to_float32` in `_wiener_deblur`.
Parallel per-stage pipeline (user-approved direction) deferred to a separate C_PO
concept/spec increment.

— *claude-session*

## Subtasks

### Subtask: measure_focus downscale + mask cache + copy cleanup

- **Author:** claude-session
- **Status:** done
- **Goal:** Cut deblur per-frame cost without changing deblur output or the measure_focus default contract

**Progress:**
- [x] Root-cause via in-process benchmark (measure_focus×2 dominates, not copies)
- [x] Cache radial high-freq mask by (h,w,threshold) — full-res score bit-identical
- [x] Opt-in `downsample_max_dim` on measure_focus; restore_image guard passes 256
- [x] Drop redundant `to_float32` in `_wiener_deblur`
- [x] Tests (full-res 1e-5 reference still passes + 3 new) — 183 pytest pass
- [x] Propagate (SP_DBL v1.3) + new rule hotpath-shape-derived-cache + clean-context review PASS
- [x] User live verify → committed 4a853ab

**Activity:**
- 2026-06-07: Benchmarked deblur path; measure_focus×2 = 54%/78% of deblur time (640/1080p), to_gray alone 6.8/28ms, full-frame DFT 2.3/14ms, radial-mask rebuild 1.3/5.8ms; 256px downscale → DFT 0.4ms. Copies negligible (corrects user hypothesis; user accepted measured lever).

## Coordination Notes

- 2026-06-07 [claude-session] — Interview: user chose (1) accelerate measure_focus + remove copies; (2) parallel per-stage pipeline → separate concept/spec increment later (C_PO Increment 2). Must keep measure_focus default bit-identical (test_restoration_perf asserts ≤1e-5 vs numpy DFT) → downscale is opt-in, cache is deterministic.

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| Focus guard = measure_focus×2/frame, dominant deblur cost | `restoration.py` restore_image:336/365 | claude-session |
| measure_focus: to_gray + cv2.dft + radial-mask rebuild per call | `restoration.py:34-66` | claude-session |
| Parallel per-stage pipeline = separate C_PO increment (deferred) | [task_C_PO](task_C_PO.md) | claude-session |

## Shared Activity Log

- 2026-06-07: **Committed 4a853ab** — deblur focus-guard perf (downscale + mask cache + drop redundant to_float32). 47.7→27.6ms @640×480, 215→106ms @1080p; output unchanged. 2× clean review PASS; 183 pytest; SP_DBL v1.3; rule hotpath-shape-derived-cache. User-verified live. Task done — claude-session
- 2026-06-07: Implemented — `_FOCUS_MASK_CACHE`/`_high_freq_mask` (shape-keyed, bit-identical), opt-in `downsample_max_dim` (restore_image guard=256, FFT_AUTO stays full-res), dropped redundant `to_float32` in `_wiener_deblur`. Deblur 47.7→27.6ms @640×480, 215→106ms @1080p. SP_DBL v1.3; rule hotpath-shape-derived-cache. 183 pytest. Clean-context review PASS (2 minor non-blocking notes: coarse cache eviction never engages; narrow cache test). Server restarted. Awaiting user live verify → commit — claude-session
- 2026-06-07: Fix started — root cause = focus-revert guard (measure_focus×2), not copies. Scope: downscale guard + cache mask + drop redundant to_float32. Parallel pipeline deferred to C_PO increment — claude-session
