# Task: Mathematically-grounded auto-exposure method

> **Task ID:** `task_C_CAM_auto_exposure`
> **Created:** 2026-06-07 08:20
> **Last updated:** 2026-06-07 08:20
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `concept` — [C_CAM §4.3](../../docs/camera_configurator.concept.md) Mathematically-Grounded Auto-Exposure |
| **Pipeline phase** | `do` → concept → spec → plan → implement |
| **Traceable ID** | `C_CAM` / `SP_CAM` / `PL_CAM` |

## Description

Add a mathematically-grounded auto-exposure (AE) method to the Camera
Configurator [1]. Phase 10 added *control* of exposure (V4L2 `auto_exposure`
menu + manual `exposure_time_absolute`), but no algorithm picks the optimal
exposure time. The existing adaptive loop tunes brightness/contrast/saturation/
gain via histogram proportional control; gain is only a "last resort" for dark
scenes, and integration time is never optimized.

**Design decisions (user, 2026-06-07):**
- **Objective:** hybrid — photometric reciprocity law (luminance ∝ exposure
  time at fixed gain → closed-form predictor) combined with Shannon-entropy
  information maximization over an exposure family (Shim 2014). — `claude-session`
- **Control variables:** `exposure_time_absolute` only; `gain` pinned to min
  (lowest read noise). Dark scenes at the FPS ceiling are left to soft
  correction in Pre-Correction [C_PCR], not gain compensation. — `claude-session`
- **FPS guard:** exposure capped at `t ≤ 10000 / fps_target` (units of 100µs),
  resolving the C_PO finding that auto-exposure stretches integration in dim
  light and caps FPS (8→18 fps when disabled). — `claude-session`

## Subtasks

### Subtask: AE method through concept→spec→plan→implement
> Author: `claude-session` — Created: 08:20 — Last updated: 09:20 — Status: `done`

**Goal:** Author C_CAM §4.3 (concept), extend SP_CAM (CameraConfig fields,
SceneAnalysis.luma_entropy, ConfigureCamera AE behavior, verification), add
PL_CAM Phase 11, then implement pure AE functions + wire the live autotune tick
+ batch path + API/UI toggle. Test, review, verify.

**Progress:**
- [x] Load context: C_CAM concept/spec/plan, capture.py + camera_service.py paths, rules/skills
- [x] Resolve design forks (objective + control vars) via interview
- [x] C_CAM §4.3 concept mechanism + DEC_01 + changelog (v1.7)
- [x] SP_CAM: CameraConfig fields, SceneAnalysis.luma_entropy, ComputeExposure 02_05, validation + 6 verification scenarios (v1.7)
- [x] PL_CAM Phase 11 (11a–11g; 11f batch deferred w/ rationale) (v1.8)
- [x] Implement: capture.py `_exposure_information_metric`/`_compute_exposure`/`_histogram_entropy`; SceneAnalysis.luma_entropy; models fields+validators
- [x] Wire camera_service `_autotune_exposure` tick + set_autotune + API + UI (app.js?v=7)
- [x] Test: tests/test_auto_exposure.py (11) — 184 pytest pass, no regressions
- [x] Review (clean subagent): PASS, no blocking. Applied W1 (removed dead CameraConfig fields → AE autotune-only) + W2 (gray inside exposure branch)
- [x] Verify (automated): 184 pytest green; live endpoint smoke-test OK; dev camera exposes auto_exposure + exposure_time_absolute
- [x] Verify (live, USER): "Цей функціонал працює нормально" — AE confirmed working
- [x] UI cleanup (user request): removed "FPS target" (Camera Settings) + "FPS"/"Timeout" (Source); fps_target now fixed server default (30), API override kept; backend fps_limit/connection_timeout_sec retained with defaults
- [x] Committed 1fdf7f2 (PL_CAM Phase 11 DONE)

**Activity:**
- 08:20 — task created; design forks resolved (hybrid photometric+entropy; exposure-only, gain=min, FPS ceiling)
- 08:40 — concept/spec/plan authored; pure AE fns + live tick + API + UI implemented; 184 pytest pass
- 08:55 — review PASS; removed dead CameraConfig fields (AE now autotune-only via AutoTuneRequest), moved gray into exposure branch; 184 pytest re-pass; server restarted; endpoint smoke-test green
- 09:10 — user confirmed AE works live; UI cleanup per request: removed FPS target (Camera) + FPS/Timeout (Source); app.js?v=8; 184 pytest; server restarted; served HTML clean
- 09:20 — committed 1fdf7f2 (13 files, +732/-41); PL_CAM Phase 11 DONE; task done

## Coordination Notes

- 08:20 [claude-session] — starting concept §4.3; reusing the slot 4.3 left free after the v1.4 merge.

## Blocking Issues

[No blockers yet.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Concept | `docs/camera_configurator.concept.md` | §4.1/4.8 adaptive loop; §4.3 free slot for AE — `claude-session` |
| Spec | `docs/camera_configurator.sp.md` | CameraConfig 01_01, SceneAnalysis 01_04, ConfigureCamera 02_02 — `claude-session` |
| Plan | `docs/camera_configurator.plan.md` | Phase 10 exposure control done; add Phase 11 — `claude-session` |
| Code | `src/webcam_upscale/capture.py:554` | `adaptive_configure_camera` batch path + `_compute_*` pure fns — `claude-session` |
| Code | `src/webcam_upscale/camera_service.py:82` | `_run_autotune_tick` live loop (0.3s); `set_control` (v4l2-ctl) for exposure — `claude-session` |
| Rule | `.dev_flow/rules/client-config-validity.md` | UI numerics must coerce so configs never 422 — `claude-session` |

## Shared Activity Log

- 08:20 [claude-session] — created task; design forks resolved via interview

---

*This is a shared file. See [phases/status.md](../phases/status.md) for the protocol.*
