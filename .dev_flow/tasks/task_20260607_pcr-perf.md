# Task: Pre-correction perf regression — matrix-work optimization (tone-curve LUT)

> **Task ID:** `task_20260607_pcr-perf`
> **Created:** 2026-06-07 10:30
> **Last updated:** 2026-06-07 11:10
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `code` — `src/webcam_upscale/pre_correction.py` (+ perf note in SP_PCR/C_PCR) |
| **Pipeline phase** | `fix` (analyze → implement → verify → propagate) |
| **Traceable ID** | `PL_PCR` (perf of [C_PCR_03_01b] tone curve); relates to `C_PO` |

## Description

After the v1.1 adaptive tone curve shipped (commit 6577cf7), per-frame pre-correction
time rose to ~40 ms. Profiling (480×640×3) located the cost: per-pixel `np.power`
(4.0 ms) + `np.sin` (2.7 ms) on the luma in the tone curve, `np.where`+`np.exp` on the
full 3-channel array in exposure (16.8 ms), the overcorrection scan running every frame
(default WARNING level, 1.5 ms), and ~3 full-frame temporaries in auto-levels. On this
box each full-frame (H,W,3) pass ≈ 2.3 ms, so the pass/transcendental count drives it.

Fix (output-preserving within <1/255, verified): (1) tone curve → 1024-entry integer
LUT for `gain(L)` (no per-pixel power/sin); (2) exposure shoulder → integer LUT over
input; (3) auto-levels → single fused affine `result·A + B` in-place; (4) overcorrection
scan on the strided subsample; (5) in-place WB + tone-gain multiplies. Measured (proto):
tone 10.2→4.0 ms, exposure 16.8→7.5 ms; max abs diff 0.0012 / 0.0020 vs direct. — `claude-session`

## Subtasks

### Subtask: Integer-LUT + in-place matrix optimization
> Author: `claude-session` — Created: 10:30 — Last updated: 11:10 — Status: `done`

**Goal:** Cut pre-correction per-frame time back down by removing per-pixel
transcendentals and full-frame temporaries, preserving output within display precision.

**Progress:**
- [x] Profile + confirm hotspots (power/sin/exp, overcorrection scan, levels temps)
- [x] Prototype integer-LUT — verified 2.3–2.5× faster, max diff <1/255
- [x] Implement LUT tone + exposure, affine auto-levels, subsample scan, in-place ops
- [x] Re-profile (~40→~22ms worst case) + pytest (200 passed); propagated docs
- [x] Clean-context review → fixed B1 (NaN crash) + W1/W2 (LUT domain >1) + vmax-scaled LUT; re-review clean
- [x] User live-verified + approved commit; added rule lut-perf-safety

**Activity:**
- 11:10 — Review PASS (gates + rules), user verified live + approved commit. Added rule lut-perf-safety. Subtask done; committing.
- 10:55 — Review found B1 NaN crash + W1/W2 domain bugs; fixed via nan_to_num + vmax-scaled LUT; re-review clean; 200 pytest. Server restarted.
- 10:30 — Root cause = per-pixel power/sin/exp + full-frame temps; integer-LUT proto verified.

## Coordination Notes

- 10:30 [claude-session] — fix of the just-shipped C_PCR tone curve (6577cf7); separate task per fix-phase convention.

## Blocking Issues

[No blockers yet.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Code | `src/webcam_upscale/pre_correction.py` | tone curve / exposure / auto-levels / overcorrection (`claude-session`) |
| Spec | `docs/pre_correction.sp.md` | SP_PCR §02_01 pseudocode = reference math; LUT is impl approximation (`claude-session`) |
| Task | `task_C_PCR_softening` | the v1.1 change this optimizes (`claude-session`) |
| Skill | `.dev_flow/skills/` | C_PO perf precedent: param_sample_step subsample + output-within-tolerance (`claude-session`) |

## Shared Activity Log

- 11:10 [claude-session] — task done; review PASS, user verified live + approved commit; rule lut-perf-safety added.
- 10:30 [claude-session] — created fix task; profiled + prototyped integer-LUT.

---

*Shared file. See [phases/status.md](../phases/status.md).*
