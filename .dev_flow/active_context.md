# Dev-Flow Active Context

This file is a **dashboard** — a thin index over the task files in
[`tasks/`](tasks/). Detailed per-task state lives in those files; this file
only lists what is active and what has recently completed.

## Active Tasks

| Task | Phase | Status | Contributors | Updated |
|------|-------|--------|--------------|---------|
| [task_C_CAM_v2](tasks/task_C_CAM_v2.md) — Histogram-Based Adaptive Camera Optimization | propagate | done | claude-session | 2026-05-23 |
| [task_C_SND](tasks/task_C_SND.md) — Sensor Noise Detection & Removal | propagate | in-progress | claude-session, claude-fix-noise | 2026-05-23 |
| [task_C_PO](tasks/task_C_PO.md) — Pipeline Processing Optimization | implement | in-progress | claude-session | 2026-05-21 |

## Recently Completed

| Task | Phase | Completed | Contributors | Result |
|------|-------|-----------|--------------|--------|
| [task_C_MOT_stream_gate](tasks/task_C_MOT_stream_gate.md) — Streaming motion gate (block frame-diff v1.5) | commit | 2026-05-24 | claude-session, claude-block-motion-rework, claude-emaref-fix, claude-deadzone-composite | Block-motion gate landed v1.2→v1.5: simple block frame-diff detector with EMA reference, dead-zone composite, chroma mask-aware, np.copyto perf. 63/63 pytest. Commit 238b154. 7 non-blocking follow-ups recorded |
| [task_20260524_ui_cleanup](tasks/task_20260524_ui_cleanup.md) — UI cleanup: original+corrected only, auto-run, no client logs | propagate | 2026-05-24 | claude-session | UI reduced to two-frame Processed Output; metrics/eventlog/compare/test removed; auto-run on bootstrap; PL_WUS v2.1 |
| [task_C_CAM_fix_params](tasks/task_C_CAM_fix_params.md) — Fix C_CAM: adaptive algorithms + parameter reference | fix+plan | 2026-05-22 19:00 | claude-session | Concept v1.1 + Spec v1.1 + Plan v1.1: added 3 new phases for gamma/saturation/WB/backlight adaptive algorithms |
| [task_20260520_1734_external-shader-runtime](tasks/task_20260520_1734_external-shader-runtime.md) — External OpenGL GLSL shader runtime prototype | implement | 2026-05-20 17:34 | claude-session | Optional `moderngl`/`glcontext` runtime added, UI/API runtime selection exposed, EGL smoke-test succeeded |
| [task_20260520_1715_shader-implementation](tasks/task_20260520_1715_shader-implementation.md) — Shader-compatible SR spec/plan/implement | implement | 2026-05-20 17:15 | claude-session | Spec and plan synchronized; shader-compatible methods/modes implemented; focused backend tests passed; FidelityFX-SDK adoption report saved |
| [task_20260520_1652_shader-path](tasks/task_20260520_1652_shader-path.md) — Shader-based SR concept extension | concept | 2026-05-20 16:52 | claude-session | Concept updated: added optional FSR/FSRCNNX/VSR-style shader backend framing and constraints |
| [task_C_WUS](tasks/task_C_WUS.md) — Webcam Upscale concept+spec+plan | propagate | 2026-05-20 16:34 | claude-session | Full prototype implemented; `pytest` passed; review and live verify reports saved in `reports/` |

## Notes

2026-05-22: Stage descriptions extracted from monolithic C_WUS/SP_WUS/PL_WUS into 24 separate files (8 stages × concept+spec+plan). Original files updated with references.
