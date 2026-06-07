# Task: Streaming accumulator matrix-work optimization (_ycrcb_to_rgb)

> **Task ID:** `task_20260607_accum-perf`
> **Created:** 2026-06-07 11:40
> **Last updated:** 2026-06-07 12:40
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `code` — `src/webcam_upscale/streaming.py::RollingAccumulator` |
| **Pipeline phase** | `fix` (analyze → implement → verify) |
| **Traceable ID** | `PL_TAC` (streaming accumulator perf); relates to `C_PO` |

## Description

Follow-up to the pre-correction perf work: user asked whether the accumulator can be
optimized for matrix work by analogy. Measure-first profiling of the streaming
`RollingAccumulator` (640×480, EMA default ~9 ms/frame) located the real hotspot in
`_ycrcb_to_rgb` (shared by EMA / rolling-mean / rolling-weighted): `np.dstack([y,cr,cb])
.astype(np.float32)` = **3.85 ms/frame** — the `.astype` is a redundant copy (blend
results are already float32) and `np.dstack` is slower than `cv2.merge`. Replacing with
`cv2.merge([y,cr,cb])` + in-place clip → **0.30 ms** (measured), behaviour-preserving
(bit-identical channel assembly).

Notes: the LUT trick from pre-correction does NOT transfer (no per-pixel transcendentals
here); `cv2.addWeighted` barely helps (0.35→0.31); a single (H,W,3) blend is *slower*
than 3 contiguous-channel blends (extra 920k temporaries). So the analogy holds only for
the "avoid redundant full-frame allocation/copy" principle — realized here via cv2.merge.
— `claude-session`

## Subtasks

### Subtask: cv2.merge in _ycrcb_to_rgb
> Author: `claude-session` — Created: 11:40 — Last updated: 12:40 — Status: `done`

**Goal:** Remove the dstack+astype reassembly cost in the shared YCrCb→RGB path.

**Progress:**
- [x] Stream: _ycrcb_to_rgb cv2.merge + in-place clip (9.4→6.4ms/frame, bit-identical); reviewed clean
- [x] Diagnosed user-reported 80ms stage → batch MEAN `np.mean(np.stack(...))` (np.stack temporary, linear in frame count)
- [x] Batch: incremental MEAN + WEIGHTED (±mask) — no np.stack; MEAN 80→23ms, bit-identical (0.0); reviewed clean
- [x] pytest 200 passed; server restarted
- [x] Diagnosed REAL 83ms = stream ROLLING_MEAN+block-motion buffer-purge + float64 running_sum rebuild (O(window)/frame) — NOT batch MEAN (earlier match was coincidence)
- [x] Redesign: drop redundant buffer purge for MEAN/WEIGHTED (composite owns dead-zone) → 92→15ms (6×); empirically verified output diff = motion-edge transient ≤0.023 decaying to 0 within window; user accepted
- [x] Propagated SP_TAC v1.7 + plan; clean-context review of drop-purge — clean (1 nit fixed: stale docstrings)
- [x] Committing all together (PL_TAC)

**Activity:**
- 12:40 — REAL cause = stream ROLLING_MEAN+block buffer-purge/rebuild; dropped purge (composite owns dead-zone) 92→15ms; diff ≤0.023 transient (verified); SP_TAC v1.7; review clean; committing all.
- 12:10 — Incremental MEAN/WEIGHTED implemented; bit-identical; MEAN 80→23ms; review clean; 200 pytest.
- 11:55 — Diagnosed 80ms = batch MEAN np.stack (camera 640×480; SUBPIXEL config would be ~1.5s).
- 11:40 — Profiled; identified _ycrcb_to_rgb as the hotspot (~3.85ms of ~9ms/frame).

## Coordination Notes

- 11:40 [claude-session] — standalone fix on streaming.py; measure-first redirected from addWeighted to cv2.merge.

## Blocking Issues

[No blockers yet.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Code | `src/webcam_upscale/streaming.py:167` `_ycrcb_to_rgb` | the hotspot (`claude-session`) |
| Task | `task_20260607_pcr-perf` | sibling perf work that prompted this (`claude-session`) |

## Shared Activity Log

- 12:40 [claude-session] — task done; real cause was stream ROLLING_MEAN+block purge/rebuild; drop-purge 92→15ms; SP_TAC v1.7; user-approved; committing.
- 11:40 [claude-session] — created fix task; profiled streaming accumulator.

---

*Shared file. See [phases/status.md](../phases/status.md).*
