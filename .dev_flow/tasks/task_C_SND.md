# Task: C_SND — Sensor Noise Detection & Removal

| Field | Value |
|-------|-------|
| **Task ID** | C_SND |
| **Created** | 2026-05-22 |
| **Last updated** | 2026-12-24 13:52 |
| **Status** | in-progress |
| **Contributors** | claude-session, claude-fix-noise |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `docs/sensor_noise_detection.plan.md` |
| **Phase** | implement |
| **Traceable ID** | PL_SND |

## Description

Виявлення та видалення шуму сенсора камери на початку етапу Software
Pre-Corrector [2]. Адаптивна детекція hot/dead пікселів per-channel,
dark frame калібровка, flat-field корекція, temporal noise profiling,
row/column banding correction. Per-camera зберігання калібровочних профілів.

— *claude-session*

## Subtasks

### Subtask: Concept authoring

- **Author:** claude-session
- **Status:** done
- **Goal:** Write concept document C_SND

**Progress:**
- [x] Pre-concept checklist and reuse check
- [x] Research noise detection approaches (5 methods identified)
- [x] Analyze existing Pre-Corrector code and integration points
- [x] Write concept document with all mechanisms and edge cases

**Activity:**
- 2026-05-22: Pre-concept checklist completed. Reuse check: C_WUS mentions hot pixels only as edge case, no overlap
- 2026-05-22: Identified 5 correction methods: adaptive hot/dead detection, dark frame, flat-field, temporal profiling, row/column banding
- 2026-05-22: Concept C_SND written (draft) — all mechanisms, camera fingerprinting, per-camera storage, integration with Pre-Corrector [2]

### Subtask: Specification authoring

- **Author:** claude-session
- **Status:** done
- **Goal:** Write specification document SP_SND

**Progress:**
- [x] Read SP_WUS pattern (data structures, contracts, validation, verification)
- [x] Define 12 data structures (DefectType, NoiseCorrectionMethod, CameraIdentity, DefectMap, DarkFrameData, FlatFieldData, TemporalNoiseProfile, CalibrationProfile, NoiseDetectionConfig, NoiseDetectionResult, CalibrationRequest, DefectStatistics)
- [x] Define 11 contracts (IdentifyCamera, DetectAndCorrectNoise, CalibrateDarkFrame, CalibrateFlatField, UpdateTemporalProfile, LoadProfile, SaveProfile, ListProfiles, DeleteProfile, ExportDefectList, GetDefectStatistics)
- [x] Write validation rules, state transitions, verification criteria, reversibility

**Activity:**
- 2026-05-22: SP_SND written — 12 data structures, 11 contracts, full verification criteria with 20+ scenarios

### Subtask: Plan authoring

- **Author:** claude-session
- **Status:** done
- **Goal:** Write implementation plan PL_SND

**Progress:**
- [x] Read PL_WUS pattern (technology decisions, project structure, phase format)
- [x] Design 9 implementation phases with dependencies
- [x] Key tech decision: vectorized detection via cv2.medianBlur + cv2.inpaint (no per-pixel loops)
- [x] Write plan with pseudocode sketches, integration strategy, backlog

**Activity:**
- 2026-05-22: PL_SND written — 9 phases, vectorized strategy, integration with Pre-Corrector [2]

## Coordination Notes

- 2026-12-24 13:52 [claude-audit-1224] — audit: header left `in-progress`. All 5 subtasks are `done` and their work is in master (2e2d384, bc8f734, and the MAD fix in c627542), but `PL_SND` is still `in-progress`: its Progress list keeps "Phase 6 — Temporal profiling (code exists, not wired)" unchecked while the Phase 6 heading says `[DONE]`, and `update_temporal_profile` has no caller in `src/`. Closing the task is the developer's decision (wire Phase 6, or move it to the plan Backlog); proposed in the audit report of 2026-12-24.

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| Pre-Corrector: WB → exposure → gamma → levels | `src/webcam_upscale/pre_correction.py` | claude-session |
| PreCorrectionConfig: enabled, gamma, WB, auto_levels, exposure_comp | `src/webcam_upscale/models.py:725` | claude-session |
| CameraCapabilities: camera_name, controls, resolutions (no serial) | `src/webcam_upscale/models.py:672` | claude-session |
| Frame.source_id used as camera identifier | `src/webcam_upscale/models.py:237` | claude-session |
| C_WUS edge case: hot pixels → median or dark frame subtraction | `docs/webcam_upscale.concept.md:542` | claude-session |

### Subtask: Implementation phases 1-7

- **Author:** claude-session
- **Status:** done
- **Goal:** Implement PL_SND phases 1-7 (core modules, no API/UI)

**Progress:**
- [x] Phase 1: 12 data models + 3 enums added to models.py, PreCorrectionConfig/Result extended
- [x] Phase 2: identify_camera() — sysfs serial, USB path, fingerprint, IP alias, EXIF, directory
- [x] Phase 3: detect_and_correct_noise() — vectorized scipy.ndimage.median_filter, per-channel defect replacement
- [x] Phase 4: calibrate_dark_frame(), calibrate_flat_field()
- [x] Phase 5: noise_profiles.py — load/save/list/delete/export/statistics, .badpixels export
- [x] Phase 6: update_temporal_profile() — variance map, stuck/RTS detection, incremental merge
- [x] Phase 7: pre_correct_image() extended, pipeline.py loads profile once

**Activity:**
- 2026-05-23: Phases 1-7 implemented. 42 existing tests pass, functional smoke tests pass (hot pixel detection, banding correction, dead pixel, profile round-trip, pre-correction integration)

### Subtask: Fix sensor noise algorithm for closed-lens scenario

- **Author:** claude-fix-noise
- **Status:** done
- **Goal:** Restore spec-compliant algorithm so closed-lens frames come out clean

**Progress:**
- [x] Diagnosed: impl used absolute threshold (`hot_threshold/255`), no MAD, no banding, no flat-field
- [x] Rewrote `detect_and_correct_noise` per SP_SND_02_02: vectorized MAD-relative hot/dead detection, flat-field, row/col banding
- [x] Added `get_calibration_arrays()` helper in `noise_profiles.py`
- [x] Wired `flat_field` parameter through `pre_correct_image`, `pipeline.py`, `streaming.py`
- [x] UI: threshold slider rescaled to MAD multiplier (2–10, default 5); added banding + flat-field toggles
- [x] All 42 tests pass; synthetic closed-lens smoke shows hot pixels eliminated and std reduced 40%

**Activity:**
- 2026-05-23: Algorithm restored to spec; Phase 4 + Phase 10 of PL_SND now done

## Shared Activity Log

- 2026-05-23: Propagate — SP_SND changelog (impl alignment), SP_PCR inputs (flat_field), CLAUDE.md (UI state mirror, hardened shutdown, restored noise pipeline). PL_SND Phases 4 + 10 marked done. .gitignore += .ui_state.json — claude-fix-noise
- 2026-05-23: UI state sync added — server-canonical form state with GET/PATCH /api/ui/state, persisted to .ui_state.json. localStorage removed from app.js. Shutdown hardened with os._exit fallback after 3 s — claude-fix-noise
- 2026-05-23: Fix — sensor noise compensation restored to SP_SND_02_02 (MAD-adaptive + banding + flat-field); 42 tests pass — claude-fix-noise
- 2026-05-23: Propagate — CLAUDE.md updated (noise_detection, shutdown endpoint, no-kill rule). Plan status corrected to in-progress. Calibration wiring is Phase 10 (next step) — claude-session
- 2026-05-23: Review fixes — ksize validator restricted to (3,5), NoiseCalibrateRequest validation, dead params removed from detect_and_correct_noise — claude-session
- 2026-05-23: Core algorithm simplified: median compare+replace via cv2.medianBlur, ~12ms/frame. Fixed frame_index crash, added /api/shutdown. Threshold UI 0-255 scale — claude-session
- 2026-05-23: Phases 8-9 implemented — 8 API endpoints + UI noise controls in Pre-Correction panel, 42 tests pass — claude-session
- 2026-05-23: Phases 1-7 implemented — core modules noise_detection.py + noise_profiles.py, 42 tests pass, integration verified — claude-session
- 2026-05-22: PL_SND written — 9 phases, vectorized detection (cv2.medianBlur + inpaint), integration plan — claude-session
- 2026-05-22: SP_SND written — 12 data structures, 11 contracts, validation rules, state transitions, 20+ verification scenarios, reversibility — claude-session

*(2 older entries from 2026-05-22 archived to `.dev_flow/session_history/session_2026-05-23.md`)*
