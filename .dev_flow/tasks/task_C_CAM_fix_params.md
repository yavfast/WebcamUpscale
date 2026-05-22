# Task: Fix C_CAM — add adaptive algorithms for all parameters + ranges/defaults

> **Task ID:** `task_C_CAM_fix_params`
> **Created:** 2026-05-22 18:30
> **Last updated:** 2026-05-22 18:45
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `concept` — [docs/camera_configurator.concept.md](../../docs/camera_configurator.concept.md) |
| **Pipeline phase** | `fix` |
| **Traceable ID** | `C_CAM` |

## Description

Concept C_CAM currently describes adaptive algorithms only for exposure/gain/contrast.
Need to add adaptive correction algorithms for saturation, gamma, white balance,
and backlight compensation. Also need a comprehensive parameter reference table
with V4L2 semantics, typical UVC ranges, defaults, and recommended settings.
— claude-session

## Subtasks

### Subtask: Update concept with parameter reference + adaptive algorithms
> Author: `claude-session` — Created: 18:30 — Last updated: 18:30 — Status: `in-progress`

**Goal:** Add parameter reference table, adaptive algorithms for gamma/saturation/WB/backlight to C_CAM concept.

**Progress:**
- [x] Read current concept, spec, and code
- [x] Research V4L2/UVC standards (kernel docs, UVC spec)
- [x] Research adaptive algorithms (gamma, saturation, AWB)
- [x] Update concept v1.1 — parameter reference, adaptive algorithms (4.2–4.5)
- [x] Update spec v1.1 — expanded invariants, added typical UVC ranges
- [x] Update concept v1.2 — SceneAnalysis pipeline artifact (4.7), data flow diagram
- [x] Update spec v1.2 — SceneAnalysis structure (01_04), AnalyzeScene contract (02_03)
- [x] Update plan v1.2 — 5 phases (model + analysis + algorithms + pipeline)
- [x] **Done:** All three documents consistent

**Activity:**
- 19:10 — Plan v1.2 updated with SceneAnalysis phase, all docs consistent
- 18:55 — Concept v1.2 + Spec v1.2: added SceneAnalysis as pipeline artifact
- 18:45 — Concept v1.1 + Spec v1.1: parameter reference, adaptive algorithms
- 18:30 — Task created, research completed

## Coordination Notes

- 18:30 [claude-session] — Starting fix: extending C_CAM concept with researched V4L2/UVC data

## Blocking Issues

[No blockers yet.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Concept | `docs/camera_configurator.concept.md` | Target document — `claude-session` |
| Spec | `docs/camera_configurator.sp.md` | Must stay in sync — `claude-session` |
| Code | `src/webcam_upscale/capture.py` | Current implementation — `claude-session` |
| Code | `src/webcam_upscale/models.py:616` | CameraConfig model — `claude-session` |

## Shared Activity Log

- 18:30 [claude-session] — created task
