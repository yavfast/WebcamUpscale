# Dev-Flow Active Context

A thin index over the task files in [`tasks/`](tasks/) — active and recently completed tasks only; per-task state lives in those files.

## Active Tasks

| Task | Phase | Status | Contributors | Updated |
|------|-------|--------|--------------|---------|
| [task_C_PO](tasks/task_C_PO.md) — Pipeline Processing Optimization | implement | in-progress | claude-session, claude-fable | 2026-07-10 |
| [task_C_TAC](tasks/task_C_TAC.md) — EMA strategy doc + adaptive-threshold gate | verify | in-progress | claude-session | 2026-05-30 |
| [task_C_SND](tasks/task_C_SND.md) — Sensor Noise Detection & Removal | implement | in-progress (all subtasks done; `PL_SND` Phase 6 not wired) | claude-session, claude-fix-noise | 2026-05-23 |

## Recently Completed

| Task | Phase | Completed | Contributors | Result |
|------|-------|-----------|--------------|--------|
| [task_20261224_140702_audit-code](tasks/task_20261224_140702_audit-code.md) — dev-flow code audit (whole codebase) | audit | 2026-12-24 | claude-audit-1224 | Ten lenses over the whole codebase: 210 findings consolidated into a refactoring plan of 38 (20 top, 17 backlog, one security recommendation with a pending check); architecture map rewritten; three `should` rules and two candidate skills harvested. The plan waits for the developer at the Plan→Code gate |
| [task_20261224_132850_audit-all](tasks/task_20261224_132850_audit-all.md) — dev-flow audit (scope all) | audit | 2026-12-24 | claude-audit-1224 | Workspace, docs index and tests reconciled: one task header and one plan status corrected, 16 closed task files archived, rules index regenerated, 10 trivial tests pruned. Eleven proposals wait for the developer. |
| [task_PL_REFACTOR](tasks/task_PL_REFACTOR.md) — Code Audit Refactoring | implement | 2026-06-21 (header reconciled 2026-12-24) | claude-audit | Five passes over the code-audit plan landed: CF-01, CF-02 (WEIGHTED half), CF-03, CF-04, CF-07, CF-10. Nine top items and eight backlog items of the plan stay open. |
| [task_C_MOT_stream_gate](tasks/task_C_MOT_stream_gate.md) — Streaming block-motion gate | implement | 2026-05-24 | claude-session and four more | Block frame-diff motion gate for the rolling accumulator shipped (v1.5). Header `done`, one Subtask block still `in-progress`; review follow-ups W1, W3, W6 are in the todo register. |
| [task_C_CAM_fix_params](tasks/task_C_CAM_fix_params.md) — C_CAM adaptive algorithms + parameter reference | fix | 2026-05-22 | claude-session | Concept, spec and plan for adaptive camera parameters shipped. Header `done`, its one Subtask block still `in-progress`. |

## Deferred (todos)

_3 candidate · 2 queued · 0 contested — see [todos/](todos/_index.md)_

- ⚠ `TD_20261224_133423_closed-task-leftovers` bound to **closed** tasks (`task_C_MOT_stream_gate`, archived `task_20260607_batch-removal`) — won't appear in Active
- Audit plan [refactoring_20260621_092343](audit/refactoring_20260621_092343.plan.md) — 6 of 15 top-N items done, created 2026-06-21; its open items are carried by the plan below
- Audit plan [whole_20261224_143115](audit/whole_20261224_143115.plan.md) — 0 of 20 top-N items done, 17 backlog, 1 security recommendation with a pending check (CF-34), created 2026-12-24

## Notes

2026-12-24: Audit (scope=all, `task_20261224_132850_audit-all`) — `task_PL_REFACTOR` reconciled to `done` (all subtasks done and committed); `task_C_SND` stays `in-progress` until the developer decides on `PL_SND` Phase 6; 16 closed task files older than the 30-day window moved intact to `session_history/session_2026-12-24.md`, so the "task file retained in `tasks/`" remarks in the notes below hold only for `task_C_MOT_stream_gate` and `task_C_CAM_fix_params`; the per-task narrative and the five long Recently Completed rows of the previous dashboard are archived in the same file. Project primer: `.dev_flow/README.md` v7 and `docs/_dev_flow.md` v3 written.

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

---

*Dashboard maintained by dev-flow commands. Each contributor updates only their own row context (e.g., adds itself to Contributors when joining a task). Hygiene: keep under ~80 lines; any contributor may rebuild it from `tasks/*.md` when in doubt. See `phases/status.md` (dev-flow skill).*
