# Task: External OpenGL GLSL Shader Runtime Prototype

> **Task ID:** `task_20260520_1734_external-shader-runtime`
> **Created:** 2026-05-20 17:34
> **Last updated:** 2026-05-20 17:34
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Documents** | implementation + spec/plan sync |
| **Pipeline phase** | implement |
| **Traceable ID** | C_WUS / SP_WUS / PL_WUS |

## Description

Follow-up implementation for option 1: add a real optional external shader
runtime behind the existing `shader_runtime.py` seam, expose runtime selection
through API/UI, install optional dependencies, and validate the path with an
actual EGL-backed smoke-test. — claude-session

## Subtasks

### Subtask: Add runtime selection to config and adapter
> Author: `claude-session` — Created: 17:34 — Last updated: 17:34 — Status: `done`

**Goal:** Allow shader-compatible methods to choose between compatibility and real external runtime execution.

**Progress:**
- [x] Add `ShaderRuntimeType` enum
- [x] Extend `UpscaleConfig` with `shader_runtime` and `allow_shader_fallback`
- [x] Implement external runtime probe and selection logic

**Activity:**
- 17:34 — Added optional `OPENGL_GLSL` runtime selection and fallback semantics in `models.py` and `shader_runtime.py`

### Subtask: Implement real external OpenGL GLSL path
> Author: `claude-session` — Created: 17:34 — Last updated: 17:34 — Status: `done`

**Goal:** Prototype a real shader execution path rather than only CPU/OpenCV compatibility filters.

**Progress:**
- [x] Add optional dependency group `shader = [moderngl, glcontext]`
- [x] Implement standalone OpenGL context creation with backend probing
- [x] Render upscale pass through GLSL shaders and read back float32 output

**Activity:**
- 17:34 — Implemented external fragment-shader upscale path using `moderngl` and standalone EGL context creation

### Subtask: Expose runtime metadata and validate
> Author: `claude-session` — Created: 17:34 — Last updated: 17:34 — Status: `done`

**Goal:** Make runtime selection visible and verify the real path in this environment.

**Progress:**
- [x] Expose runtime availability in `/api/models`
- [x] Add runtime selector and fallback checkbox to UI
- [x] Add runtime unit tests and environment-aware integration test
- [x] Smoke-test explicit external path with `allow_shader_fallback=false`

**Activity:**
- 17:34 — Installed optional deps and confirmed `probe_external_shader_runtime()` returns available on backend `egl`
- 17:34 — Explicit `OPENGL_GLSL` upscale succeeded without fallback; result recorded in `reports/external_shader_runtime_smoke.md`

## Coordination Notes

- 17:34 [claude-session] — External runtime is now a real optional path, but still a prototype single-pass GLSL backend rather than a full FidelityFX-class multi-input temporal integration

## Blocking Issues

[No blockers.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Runtime | `src/webcam_upscale/shader_runtime.py` | Added external OpenGL GLSL path and capability probe — `claude-session` |
| Config | `src/webcam_upscale/models.py` | Added `ShaderRuntimeType`, `shader_runtime`, `allow_shader_fallback` — `claude-session` |
| Report | `reports/external_shader_runtime_smoke.md` | Installed deps, EGL probe, explicit no-fallback smoke success — `claude-session` |

## Shared Activity Log

- 17:34 [claude-session] — task completed: optional external OpenGL GLSL runtime prototyped, exposed, tested, and documented