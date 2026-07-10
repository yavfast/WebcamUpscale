# Dev-Flow Active Context

This file is a **dashboard** — a thin index over the task files in
[`tasks/`](tasks/). Detailed per-task state lives in those files; this file
only lists what is active and what has recently completed.

## Active Tasks

| Task | Phase | Status | Contributors | Updated |
|------|-------|--------|--------------|---------|
| [task_C_SND](tasks/task_C_SND.md) — Sensor Noise Detection & Removal | implement | in-progress ⏸ | claude-session, claude-fix-noise | 2026-05-23 |
| [task_C_PO](tasks/task_C_PO.md) — Pipeline Processing Optimization | implement | in-progress | claude-session, claude-fable | 2026-07-10 |
| [task_C_TAC](tasks/task_C_TAC.md) — EMA strategy doc + adaptive-threshold gate | verify | in-progress | claude-session | 2026-05-30 |
| [task_PL_REFACTOR](tasks/task_PL_REFACTOR.md) — Code Audit Refactoring (CF-01/02/03/04/07/10 done) | commit | in-progress | claude-audit | 2026-06-21 |

> ⏸ **C_SND** is paused: all subtasks done + committed (bc8f734), but `PL_SND`
> plan is still `in-progress` (remaining phases incl. calibration UI wiring).
> **C_PO**: L0+L0.5 landed, L1 (UMat) in verify (Phase 5b, c627542), L2 backlog.
> PL_PO Phase 7 (axes §3.1.9–11, DEC_04/05/06 = A/B/B) **committed 6e0e983** (2026-06-10):
> copy sweep + defect/banding throttle + StreamSceneState + param_smoothing; live
> pre_correction 37.3→16.5 ms, fps 20.8→29.7. Open increments: scene-state consumers
> #2-4 (Wiener SNR / PSF throttle / AI gating), JPEG cache, SUBPIXEL incremental
> fusion, DEC_03 stage-pipelining. Spike gpu_fft (2026-06-10) closed SP_PO_DEC_05 = B
> (OpenCV UMat dft) → PL_PO Phase 6 (Level 2) unblocked; full sub-phase plan 6.0–6i
> authored 2026-06-10 (PL_PO_DEC_03/04/05 resolved) — next: Phase 6.0 docs rework.
> Phase 8 (O(N) max-of-min) **committed 08b64e9** (2026-06-10): bit-exact, 213→77 мс
> @N=8 HR, review PASS, 212 pytest. **Phase 6 перший інкремент committed e9bf33a**
> (2026-06-10; 6.0+6a+6b+6c-EMA+6f+6h; 6e gate-closed 1.01×<2×): резидентна
> OpenCL/UMat-зона [4]EMA+[5]Wiener+[6]bicubic+[7]fft у стрімі, uint8-readback,
> JPEG-кеш; live RESIDENT 31.7 мс vs UMAT 51 / CPU 38 @640×480→2×; review
> BLOCK→fixed→PASS; 264 pytest; user-verified. **6d pre-correction hybrid
> committed 4d576a5** (2026-06-10): estimate/apply-спліт, аналітичні оп замість
> 256-LUT, квантована лума після review BLOCK→PASS, парність ≤1.2e-3 вкл. темні
> кадри; live-вимір → size gate 0.6 MP (@640×480 CPU швидший, ≥720p RESIDENT
> 1.3×); 288 pytest. Відкрито: 6g (розблоковано), rolling/SUBPIXEL resident,
> deblur full-skip (§3.1.10), [8] → backlog (окрема концепція).
> **R-L warm-start закрито гейтом 2026-07-10** (нема робастного ≥2×: реалістичний
> кейс 1.4×; на шумі 0.003–0.01 warm-start **регресує 0.12–0.32×** — кап 50 ітерацій,
> дрейф до 0.92; харнес `tests/benchmark_rl_warmstart.py`). CPU-важіль деблюру
> тепер — deblur full-skip.
> **Env 2026-07-10:** відновлено `.venv` (system python→3.14 стер site-packages;
> cv2 5.0/scipy 1.18; 260 pytest green); **NVIDIA-драйвер/OpenCL відсутні** →
> RESIDENT/UMAT деградують у CPU, 45 GPU-тестів skipped (див. todos).

## Deferred (todos)

> 1 candidate: [TD_20260710_nvidia-opencl-missing](todos/_index.md) — відновити
> NVIDIA-драйвер/OpenCL після апгрейду ОС (розблоковує GPU-трек C_PO Level 1–2).

## Recently Completed

| Task | Phase | Completed | Contributors | Result |
|------|-------|-----------|--------------|--------|
| [task_20260607_deblur-focus-perf](tasks/task_20260607_deblur-focus-perf.md) — Deblur FPS: focus-guard cost | commit | 2026-06-07 | claude-session | Root cause (measured, not copies): restore_image ran measure_focus ×2/frame (full-frame to_gray+cv2.dft+radial-mask rebuild) for the focus-revert guard. Fix: cache shape-only radial mask (bit-identical, read-only) + opt-in `downsample_max_dim` (guard uses ≤256px proxy; focus is a relative ratio so before/after comparison preserved; FFT_AUTO stays full-res) + drop redundant to_float32 in _wiener_deblur. Deblur 47.7→27.6ms @640×480 (1.7×), 215→106ms @1080p (2×); output unchanged. Parallel per-stage pipeline deferred to C_PO increment. SP_DBL v1.3; rule hotpath-shape-derived-cache; 2× clean review PASS; 183 pytest; user-verified live; commit 4a853ab |
| [task_20260607_batch-removal](tasks/task_20260607_batch-removal.md) — Batch mode removal (sole mode = stream) | commit | 2026-06-07 | claude-session | Removed early proof-of-concept batch mode: deleted `pipeline.py` (`run_pipeline`/`compare_modes`), `metrics.py` (`QualityEvaluator`), `accumulate_frames`, `ComparisonReport`/`PrimaryMetric`/`QualityMetrics` + `config.save_comparison_report`, `/api/pipeline/run\|compare\|status`, batch UI + tests. Retained shared machinery (`PipelineConfig`, `PipelineMode`/`PipelineStageFlags`, stage modules, subpixel-fusion helpers) + `/api/pipeline/cancel` (Stop hook). 2× clean-context review (PASS, warnings-only); swept dead code (`updateProgress`/`stageOrder`/`progressFill`/progress-bar, `clearOutputs`); C_WUS v2.1 / SP_WUS v2.3 / PL_WUS v2.4 / CLAUDE.md; 180 pytest; commit 731882f |
| [task_20260607_accum-perf](tasks/task_20260607_accum-perf.md) — Accumulator perf (stream + batch) | commit | 2026-06-07 | claude-session | Live 83ms = stream ROLLING_MEAN+block-motion buffer-purge + float64 running_sum rebuild (O(window)/frame). Fix: MEAN/WEIGHTED drop redundant purge (composite owns dead-zone) → 92→15ms (6×); diff = motion-edge transient ≤0.023 decaying to 0 (user-approved). Also _ycrcb_to_rgb cv2.merge (9.4→6.4 all chroma) + batch incremental MEAN/WEIGHTED (no np.stack, 80→23ms, bit-identical). SP_TAC v1.7; 3× clean review; 200 pytest; commit 800e4fc |
| [task_20260607_pcr-perf](tasks/task_20260607_pcr-perf.md) — Pre-correction perf: tone-curve integer LUT | commit | 2026-06-07 | claude-session | Perf regression (~40ms) from v1.1 per-pixel power/sin/exp. Fix: tone curve + exposure shoulder → vmax-domain integer LUT (`_lut_map`); auto-levels → fused affine in-place; overcorrection scan on subsample; in-place WB/gain. ~40→~22ms (defaults 23→11.5). Output ≤0.0009 vs exact (<1/255). Review caught+fixed NaN-crash + LUT-domain bugs. New rule lut-perf-safety. 200 pytest; user-verified live; commit 1696cc5 |
| [task_C_PCR_softening](tasks/task_C_PCR_softening.md) — Pre-correction adaptive tone curve (anti-clipping) | commit | 2026-06-07 | claude-session | Root-cause: inverted adaptive-gamma branches (dark→darker). Replaced with grounded tone curve γ=ln(t)/ln(m) (damped) + sine inverse-S; WB log-damp+clamp+luma-preserve; exposure inverse-exp shoulder; soft auto-levels (headroom+cap+blend). 9 new config fields. C_PCR §3.1b+DEC_01/02, SP_PCR v1.1, PL_PCR Phase 2; 196 pytest; user-verified live; commit 6577cf7 |

## Notes

2026-06-10: C_PO algorithm-review increment (doc-only, concept v: §3.1.9–11). Developer's 5 axes mapped: (1) copies/conversions → §3.1.9 audit of 8 verified residual findings (double YCrCb rolling-mean, redundant to_float32 in deblur/shader-compat, noise-path copy, per-client JPEG re-encode, ROLLING_SUBPIXEL restack, uncached radial masks); (2) selective ops → defect replacement at cached coords; (3) param reuse → §3.1.10 (wire unused `adaptive_detection_interval`, banding/LUT/PSF caches, tone/WB EMA); (4) stream characteristics → §3.1.11 StreamSceneState (noise σ/focus/motion ratio/luma + scene_change; consumers: Wiener SNR, PSF throttle, FFT/AI gating, cache invalidation). Status table synced (L0.5 landed, L1 in verify). DEC_04/05/06 OPEN. Task log overflow archived to session_2026-06-10.md.

2026-06-07: Deblur focus-guard perf (C_DBL/C_PO, task_20260607_deblur-focus-perf) shipped — commit 4a853ab. Measurement overturned the "copies" hypothesis: deblur cost was measure_focus ×2/frame (full-frame to_gray+cv2.dft+radial-mask rebuild). Fix: shape-keyed mask cache (bit-identical) + opt-in ≤256px downscale for the relative revert guard + dropped redundant to_float32. Deblur 47.7→27.6ms @640×480, 215→106ms @1080p; output unchanged. SP_DBL v1.3; new rule hotpath-shape-derived-cache. Parallel per-stage pipeline deferred to a C_PO concept/spec increment (user-approved direction). Recently Completed trimmed to latest 5; row for `task_C_CAM_auto_exposure` (1fdf7f2) dropped from the dashboard (task file retained in `tasks/`).

2026-06-07: Batch mode removed (C_WUS/SP_WUS/PL_WUS, task_20260607_batch-removal) shipped — commit 731882f; moved to Recently Completed. Sole processing path is now the live video stream. Two clean-context pre-commit reviews (PASS, warnings-only); dead code swept; 180 pytest. Recently Completed trimmed to latest 5; row for `task_20260601_ui-state-restore` (33fefa8) dropped from the dashboard (task file retained in `tasks/`).

2026-06-07: Accumulator perf (PL_TAC, task_20260607_accum-perf) shipped — commit 800e4fc. Real cause of live 83ms was stream ROLLING_MEAN+block-motion buffer-purge + float64 running_sum rebuild (O(window)/frame); dropped the redundant purge (composite owns dead-zone) → 92→15ms, motion-edge transient ≤0.023 (user-approved). Also cv2.merge + batch incremental MEAN/WEIGHTED. SP_TAC v1.7. Recently Completed trimmed to latest 5; row for `task_C_DBL` (a86d115) dropped from the dashboard (task file retained in `tasks/`).

2026-06-07: Pre-correction perf (PL_PCR, tone-curve integer LUT) shipped — commit 1696cc5; moved to Recently Completed. Added rule `lut-perf-safety`. Recently Completed trimmed to latest 5; row for `task_20260601_deblur-tuning-perf` (9fd508a) dropped from the dashboard (task file retained in `tasks/`).

2026-06-07: Pre-correction adaptive tone curve (C_PCR Phase 2) shipped — commit 6577cf7; moved to Recently Completed. Recently Completed trimmed to latest 5; row for `task_20260601_fix-stream-deblur` (9fd508a) dropped from the dashboard (task file retained in `tasks/`).

2026-06-07: Auto-exposure (C_CAM Phase 11) shipped — commit 1fdf7f2; moved to Recently Completed. Recently Completed trimmed to latest 5; rows for `task_C_MOT_stream_gate` (238b154) and `task_20260524_ui_cleanup` (adea70d) dropped from the dashboard (task files retained in `tasks/`).

2026-06-01: DeBlur work shipped (commit 9fd508a) — two tasks done & moved to Recently Completed: `fix-stream-deblur` (stream now runs [5] DeBlur; SP_WUS v2.2) and `deblur-tuning-perf` (UI params + Level-0 CPU FFT opt + 422 silent-no-op fix). Added rule `client-config-validity`. Recently Completed trimmed to latest 5; rows for `task_C_CAM_fix_params` (54cc343) and `task_20260520_1734_external-shader-runtime` (36ebb52) dropped from the dashboard (task files retained in `tasks/`; archived to `session_history/session_2026-06-01.md`).

2026-06-01: Audit (scope=all) — C_TAC catalog line reconciled: PL_TAC Phase 3 is now committed (2738642) and automated verify PASSed (79/79 pytest), so the 05-30 "awaiting verify + commit of uncommitted code" wording is superseded — the only remaining gate is the manual live visual verify by the user. Rules/skills indexes ↔ disk: clean. No glossary. **Applied (user-approved):** (1) reclassified C_PO Current-Work-Item phase `implement`→`concept` + traceable ID `PL_WUS (13-21)`→`C_PO` (own GPU-offload deliverable is still concept-`draft`; no SP_PO/PL_PO exist — old label tracked C_WUS work); (2) propagated C_SND concept `draft`→`active` (validated through gate, SP+PL authored, core impl landed 2e2d384/bc8f734; remaining PL_SND phases are plan-level). C_SND task stays paused/in-progress (plan still in-progress: calibration UI wiring).

2026-05-30: Audit (scope=all) — C_TAC phase reconciled to `verify` across dashboard/catalog/task (review passed; awaiting verify + commit of uncommitted PL_TAC Phase 3 code). C_SND + C_PO flags persist (unchanged — see below). Rules/skills indexes ↔ disk: clean. No glossary. Open: `task_C_MOT_stream_gate` is `done` but follow-ups W1/W3/W6 remain unimplemented in code (ref_alpha UI knob, PATCH key whitelist, dead startStream/stopStream path).

2026-05-27: Audit (scope=all) — C_CAM_v2 reconciled Active→Recently Completed (done, committed 80442c1; subtask block status aligned to done). Recently Completed trimmed to latest 5; rows for `task_20260520_1715_shader-implementation`, `task_20260520_1652_shader-path`, `task_C_WUS` dropped from the dashboard (task files retained in `tasks/`; see `session_history/session_2026-05-27.md`). C_SND + C_PO flagged (left unchanged — see session history). Rules/skills indexes ↔ disk: clean. No glossary.

2026-05-22: Stage descriptions extracted from monolithic C_WUS/SP_WUS/PL_WUS into 24 separate files (8 stages × concept+spec+plan). Original files updated with references.
