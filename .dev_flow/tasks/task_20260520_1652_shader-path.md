# Task: Shader-Based Upscaling Concept Extension

> **Task ID:** `task_20260520_1652_shader-path`
> **Created:** 2026-05-20 16:52
> **Last updated:** 2026-05-20 16:52
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | concept — [docs/webcam_upscale.concept.md](../../docs/webcam_upscale.concept.md) |
| **Pipeline phase** | concept |
| **Traceable ID** | C_WUS |

## Description

Concept follow-up to decide how specialized GPU shaders fit into the Webcam
Upscale research project. The update distinguishes portable shader upscalers
(FSR-class, FSRCNNX-class, Anime4K-like) from vendor-specific VSR backends and
keeps them as optional spatial paths rather than replacements for temporal SR. — claude-session

## Subtasks

### Subtask: Extend concept for shader backends
> Author: `claude-session` — Created: 16:52 — Last updated: 16:52 — Status: `done`

**Goal:** Update the concept so shader-based upscalers and RTX VSR-class analogs have a clear architectural role, limits, and comparison scope.

**Progress:**
- [x] Verify that the existing concept lacks a dedicated shader-based spatial path
- [x] Classify FSR-class, FSRCNNX-class, and vendor VSR analogs conceptually
- [x] Update concept modes, constraints, dependencies, and edge cases

**Activity:**
- 16:52 — Updated `docs/webcam_upscale.concept.md` with optional shader backend framing, new comparison modes, and explicit limits for temporal game upscalers

## Coordination Notes

- 16:52 [claude-session] — Concept refined: shader backends are now modeled as optional spatial stages with graceful fallback and no change to temporal SR invariants

## Blocking Issues

[No blockers.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Concept | `docs/webcam_upscale.concept.md` | Added shader-based upscale direction and RTX VSR-class framing — `claude-session` |
| External refs | `FSR.glsl`, `FSRCNNX_x2_16-0-4-1.glsl` | Treated as single-frame shader backends, not temporal SR replacements — `claude-session` |

## Shared Activity Log

- 16:52 [claude-session] — task completed: concept updated for shader-based upscaling options