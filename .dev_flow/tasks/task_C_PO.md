# Task: C_PO — Pipeline Processing Optimization

| Field | Value |
|-------|-------|
| **Task ID** | C_PO |
| **Created** | 2026-05-21 |
| **Last updated** | 2026-06-01 |
| **Status** | in-progress |
| **Contributors** | claude-session |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `docs/pipeline_optimization.concept.md` |
| **Phase** | concept |
| **Traceable ID** | C_PO |

## Description

Оптимізація обчислювального піпелайну C_WUS: перенос важких операцій на GPU,
мінімізація CPU↔GPU копіювань, запозичення архітектурних рішень з mpv/libplacebo.

— *claude-session*

## Subtasks

### Subtask: Concept authoring

- **Author:** claude-session
- **Status:** done
- **Goal:** Write concept document C_PO

**Progress:**
- [x] Analyze codebase compute hotspots (restoration FFT, accumulation IBP, motion phaseCorrelate)
- [x] Research mpv/libplacebo GPU pipeline architecture
- [x] Pre-concept checklist and reuse check
- [x] Write concept document

**Activity:**
- 2026-05-21: Analyzed all pipeline stages — identified restoration (FFT, R-L) and accumulation (IBP, max-of-min) as top GPU targets
- 2026-05-21: Researched libplacebo 4-tier API, FBO pool, shader dispatch, DR buffers, async queuing
- 2026-05-21: Concept C_PO created with 3 optimization directions: GPU offload, data path optimization, mpv/libplacebo patterns

## Coordination Notes

- 2026-06-01 [claude-audit] — Reconciled Current Work Item: phase `implement`→`concept`, traceable ID `PL_WUS (phases 13-21)`→`C_PO`. Evidence: C_PO's own deliverable (GPU offload) concept is still `draft` and no `SP_PO`/`PL_PO` exist on disk; the old `implement` label tracked PL_WUS phases 13-21, which are C_WUS work already shipped (5349972/ec364e8), not C_PO's. No subtask block touched.

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| Restoration: 9 FFT ops (Wiener), up to 500 iter (R-L) | `src/webcam_upscale/restoration.py` | claude-session |
| Accumulation: IBP 5 iter × N warpAffine, max-of-min O(n²) | `src/webcam_upscale/accumulation.py` | claude-session |
| Motion: phaseCorrelate FFT-based | `src/webcam_upscale/motion.py` | claude-session |
| Shader runtime: OpenGL + Vulkan, 3-pass upscale pipeline | `src/webcam_upscale/shader_runtime.py` | claude-session |
| libplacebo: FBO pool, pl_dispatch, shader cache, DR buffers | Web research (deepwiki) | claude-session |
| mpv: vo_gpu texture upload, async cmd queue, zero-copy DR | Web research (deepwiki) | claude-session |

## Shared Activity Log

- 2026-05-21: Task created — claude-session
- 2026-05-21: Codebase analysis and mpv/libplacebo research completed — claude-session
- 2026-05-21: Concept C_PO written (draft) — claude-session
- 2026-05-21: C_WUS updated to v1.9 — video stream mode, adaptive camera, pre-correction, AI correction, optional stages, UI layout — claude-session
- 2026-05-21: SP_WUS updated to v1.12 — 8 new data structures, 6 new contracts, flexible pipeline stages, video stream API — claude-session
- 2026-05-21: PL_WUS updated to v1.12 — 9 new phases (13-21): models, pre-correction, adaptive camera, FFT filter, AI correction, flexible orchestration, video stream, API, frontend — claude-session
- 2026-05-21: Phases 13-21 implemented — new models, pre_correction.py, fft_filter.py, ai_correction.py, streaming.py, flexible pipeline, API stream endpoints, pipeline-ordered UI — claude-session
