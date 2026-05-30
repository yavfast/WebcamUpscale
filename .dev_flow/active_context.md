# Dev-Flow Active Context

This file is a **dashboard** — a thin index over the task files in
[`tasks/`](tasks/). Detailed per-task state lives in those files; this file
only lists what is active and what has recently completed.

## Active Tasks

| Task | Phase | Status | Contributors | Updated |
|------|-------|--------|--------------|---------|
| [task_C_SND](tasks/task_C_SND.md) — Sensor Noise Detection & Removal | implement | in-progress ⏸ | claude-session, claude-fix-noise | 2026-05-23 |
| [task_C_PO](tasks/task_C_PO.md) — Pipeline Processing Optimization | implement | in-progress | claude-session | 2026-05-22 |
| [task_C_TAC](tasks/task_C_TAC.md) — EMA strategy doc + adaptive-threshold gate | verify | in-progress | claude-session | 2026-05-30 |

> ⏸ **C_SND** is paused: all subtasks done + committed (bc8f734), but `PL_SND`
> plan is still `in-progress` (remaining phases incl. calibration UI wiring).
> **C_PO** concept is still `draft`; `SP_PO`/`PL_PO` not yet created; GPU-offload
> implementation not started (its `implement` activity log is PL_WUS 13-21 work).

## Recently Completed

| Task | Phase | Completed | Contributors | Result |
|------|-------|-----------|--------------|--------|
| [task_C_MOT_stream_gate](tasks/task_C_MOT_stream_gate.md) — Streaming motion gate (block frame-diff v1.5) | commit | 2026-05-24 | claude-session +3 | Block-motion gate v1.2→v1.5; 63/63 pytest; commit 238b154 |
| [task_20260524_ui_cleanup](tasks/task_20260524_ui_cleanup.md) — UI cleanup: two-frame output, auto-run | propagate | 2026-05-24 | claude-session | Two-frame Processed Output; auto-run; PL_WUS v2.1; commit adea70d |
| [task_C_CAM_v2](tasks/task_C_CAM_v2.md) — Histogram-Based Adaptive Camera Optimization | propagate | 2026-05-23 | claude-session | Coupled-pair brightness+contrast / saturation+gamma; C_CAM v1.4→v1.6; 42/42 tests; commit 80442c1 |
| [task_C_CAM_fix_params](tasks/task_C_CAM_fix_params.md) — Fix C_CAM: adaptive algorithms + parameter reference | fix+plan | 2026-05-22 | claude-session | Concept/Spec/Plan v1.1; commit 54cc343 |
| [task_20260520_1734_external-shader-runtime](tasks/task_20260520_1734_external-shader-runtime.md) — External OpenGL GLSL shader runtime prototype | implement | 2026-05-20 | claude-session | moderngl/glcontext runtime; EGL smoke-test OK; commit 36ebb52 |

## Notes

2026-05-30: Audit (scope=all) — C_TAC phase reconciled to `verify` across dashboard/catalog/task (review passed; awaiting verify + commit of uncommitted PL_TAC Phase 3 code). C_SND + C_PO flags persist (unchanged — see below). Rules/skills indexes ↔ disk: clean. No glossary. Open: `task_C_MOT_stream_gate` is `done` but follow-ups W1/W3/W6 remain unimplemented in code (ref_alpha UI knob, PATCH key whitelist, dead startStream/stopStream path).

2026-05-27: Audit (scope=all) — C_CAM_v2 reconciled Active→Recently Completed (done, committed 80442c1; subtask block status aligned to done). Recently Completed trimmed to latest 5; rows for `task_20260520_1715_shader-implementation`, `task_20260520_1652_shader-path`, `task_C_WUS` dropped from the dashboard (task files retained in `tasks/`; see `session_history/session_2026-05-27.md`). C_SND + C_PO flagged (left unchanged — see session history). Rules/skills indexes ↔ disk: clean. No glossary.

2026-05-22: Stage descriptions extracted from monolithic C_WUS/SP_WUS/PL_WUS into 24 separate files (8 stages × concept+spec+plan). Original files updated with references.
