# Tasks Directory Index

This directory holds **per-task context files**.

## Conventions

- `task_<TRACEABLE_ID>.md` for tasks tied to a concept/spec/plan.
- `task_YYYYMMDD_HHMMSS_<slug>.md` otherwise.

## Active Tasks

- [task_C_SND](task_C_SND.md) — `claude-session, claude-fix-noise` — `implement` — Sensor Noise Detection & Removal (paused: subtasks done + committed bc8f734, PL_SND plan still in-progress)
- [task_C_PO](task_C_PO.md) — `claude-session, claude-fable` — `implement/verify` — Pipeline Processing Optimization (L0+L0.5 landed; L1 UMat in verify; PL_PO Phase 7 committed 6e0e983; Phase 6 increments e9bf33a/4d576a5; R-L warm-start закрито гейтом 2026-07-10: нема робастного ≥2×, на шумі регресія 0.12–0.32× + дрейф 0.92, харнес tests/benchmark_rl_warmstart.py; env: .venv/py3.14 відновлено, NVIDIA/OpenCL відсутні → todos)
- [task_C_TAC](task_C_TAC.md) — `claude-session` — `verify` — EMA strategy doc + adaptive-threshold gate (design unit 5fd4867; PL_TAC Phase 3 committed 2738642; automated verify PASS 79/79 — only manual live visual verify by user remains)

## Recently Completed

- [task_20260607_deblur-focus-perf](task_20260607_deblur-focus-perf.md) — `claude-session` — `done` — Deblur FPS: root cause = focus-revert guard (measure_focus ×2/frame), not copies. Shape-keyed radial-mask cache (bit-identical) + opt-in ≤256px downscale for the relative guard + dropped redundant to_float32. Deblur 47.7→27.6ms @640×480, 215→106ms @1080p; output unchanged. SP_DBL v1.3; rule hotpath-shape-derived-cache; parallel pipeline → C_PO increment; commit 4a853ab
- [task_20260607_batch-removal](task_20260607_batch-removal.md) — `claude-session` — `done` — Batch mode removed (sole mode = stream): deleted pipeline.py/metrics.py/accumulate_frames/ComparisonReport/QualityMetrics + /api/pipeline/run\|compare\|status + batch UI; retained shared machinery + /api/pipeline/cancel; 2× clean review, dead code swept; C_WUS v2.1/SP_WUS v2.3/PL_WUS v2.4; 180 pytest; commit 731882f
- [task_20260607_accum-perf](task_20260607_accum-perf.md) — `claude-session` — `done` — Accumulator perf: stream ROLLING_MEAN+block drop redundant buffer-purge (composite owns dead-zone) 92→15ms (≤0.023 transient, approved) + _ycrcb_to_rgb cv2.merge + batch incremental MEAN/WEIGHTED; SP_TAC v1.7; commit 800e4fc
- [task_20260607_pcr-perf](task_20260607_pcr-perf.md) — `claude-session` — `done` — Pre-correction perf regression (~40→~22ms): tone-curve/exposure vmax-domain integer LUT + affine auto-levels + subsample scan; output <1/255; new rule lut-perf-safety; commit 1696cc5
- [task_C_PCR_softening](task_C_PCR_softening.md) — `claude-session` — `done` — Pre-correction adaptive tone curve: grounded γ=ln(t)/ln(m)+sine inverse-S; fixes inverted gamma, unbounded WB, clipping levels/exposure; 9 new fields; user-verified live; commit 6577cf7
- [task_C_CAM_auto_exposure](task_C_CAM_auto_exposure.md) — `claude-session` — `done` — Math-grounded auto-exposure (hybrid photometric law + entropy max; exposure-only, gain=min, FPS ceiling; user-verified live; commit 1fdf7f2)
- [task_C_MOT_stream_gate](task_C_MOT_stream_gate.md) — `claude-session +3` — `commit` — Streaming block-motion gate v1.5 (commit 238b154)
- [task_20260524_ui_cleanup](task_20260524_ui_cleanup.md) — `claude-session` — `propagate` — UI cleanup: two-frame output, auto-run (commit adea70d)
- [task_C_CAM_v2](task_C_CAM_v2.md) — `claude-session` — `propagate` — Histogram-based adaptive camera optimization (commit 80442c1)
- [task_C_CAM_fix_params](task_C_CAM_fix_params.md) — `claude-session` — `fix+plan` — Fix C_CAM adaptive algorithms + parameter reference (commit 54cc343)
- [task_20260520_1734_external-shader-runtime](task_20260520_1734_external-shader-runtime.md) — `claude-session` — `implement` — External OpenGL GLSL shader runtime prototype (commit 36ebb52)

> Older completed task files (`task_20260520_1715_shader-implementation`,
> `task_20260520_1652_shader-path`, `task_C_WUS`) are retained in this directory
> but dropped from the trimmed Recently-Completed list — see
> `../session_history/session_2026-05-27.md`.
