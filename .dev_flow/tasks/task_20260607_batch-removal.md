# Task: Batch mode removal (sole mode = video stream)

| Field | Value |
|-------|-------|
| **Task ID** | 20260607_batch-removal |
| **Created** | 2026-06-07 |
| **Last updated** | 2026-06-07 |
| **Status** | done |
| **Contributors** | claude-session |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `docs/webcam_upscale.{concept,sp,plan}.md` |
| **Phase** | commit |
| **Traceable ID** | C_WUS / SP_WUS / PL_WUS |

## Description

Remove the early proof-of-concept **Batch** mode (fixed-frame-set processing +
metric comparison), leaving the live **video stream** as the sole processing
path. Deleted `pipeline.py` (`run_pipeline`/`compare_modes`), `metrics.py`
(`QualityEvaluator`), `accumulate_frames`, `ComparisonReport`/`PrimaryMetric`,
`QualityMetrics`, `/api/pipeline/run|compare|status`, and batch UI. Retained
shared machinery (`PipelineConfig`, `PipelineMode`/`PipelineStageFlags`, stage
modules, subpixel-fusion helpers) that the stream consumes.

— *claude-session*

## Subtasks

### Subtask: Pre-commit review + leftover sweep

- **Author:** claude-session
- **Status:** done
- **Goal:** Clean-context review of the batch-removal diff; sweep dead-code leftovers

**Progress:**
- [x] Clean-context reviewer subagent on full diff — WARNINGS, no blocking issues
- [x] Swept removal-introduced dead code: app.js orphaned `updateProgress`/`stageOrder`/`progressFill` + `.progress-bar` DOM; dead `QualityMetrics` model; 2 stale "batch" comments
- [x] JS `node --check` OK; no residual dead refs; `models` imports; 180 pytest pass; app.js?v=8→9; server restarted (HTTP 200)
- [x] Committed 731882f (one combined commit: code + docs + tests + context)

**Activity:**
- 2026-06-07: Review (WARNINGS-only). Swept dead `updateProgress`/`stageOrder`/`progressFill`+progress-bar (batch SSE-driven, orphaned), dead `QualityMetrics`, stale comments. 180 pytest still green. Deferred pre-existing (not this change): `GET /api/sources` files/dirs payload now unconsumed by UI; unused `import numpy as np` in api.py:17.
- 2026-06-07: **Re-review** (fresh clean-context subagent) after sweep — WARNINGS, no blocking; confirmed removal complete (no live refs to any removed symbol/route; `/api/pipeline/cancel` retained). Caught one missed orphan: `clearOutputs()` (only caller was deleted batch runPipeline) → removed; callees still used. app.js?v=9→10. 180 pytest green.

## Coordination Notes

- 2026-06-07 [claude-session] — Clean-context reviewer: **WARNINGS, no blocking**. Removal is functionally clean+complete (no dangling imports/routes/DOM-ids; `/api/pipeline/cancel` correctly retained as Stop hook; streaming.py changes comment-only). All flagged leftovers swept except two pre-existing/orthogonal items (sources payload, numpy import). Open: user live verify → commit.

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| Sole processing path = streaming | `src/webcam_upscale/streaming.py` `StreamManager` | claude-session |
| Docs updated: C_WUS v2.1 / SP_WUS v2.3 / PL_WUS v2.4 / CLAUDE.md | `docs/`, `CLAUDE.md` | claude-session |

## Shared Activity Log

- 2026-06-07: **Committed 731882f** — batch mode removed (sole mode = stream). Two clean-context reviews (PASS, warnings-only); dead code swept (`updateProgress`/`stageOrder`/`progressFill`/progress-bar, `QualityMetrics`+dependents, `clearOutputs`); 180 pytest. Docs C_WUS v2.1 / SP_WUS v2.3 / PL_WUS v2.4 / CLAUDE.md. Task done — claude-session
- 2026-06-07: Pre-commit review PASS-with-warnings; dead-code leftovers swept; 180 pytest; server restarted. Awaiting user live verify → commit — claude-session
