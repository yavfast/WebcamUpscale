# Task: C_SND — Sensor Noise Detection & Removal

| Field | Value |
|-------|-------|
| **Task ID** | C_SND |
| **Created** | 2026-05-22 |
| **Last updated** | 2026-05-22 |
| **Status** | in-progress |
| **Contributors** | claude-session |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `docs/sensor_noise_detection.plan.md` |
| **Phase** | plan |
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

*(empty)*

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

## Shared Activity Log

- 2026-05-22: PL_SND written — 9 phases, vectorized detection (cv2.medianBlur + inpaint), integration plan — claude-session
- 2026-05-22: SP_SND written — 12 data structures, 11 contracts, validation rules, state transitions, 20+ verification scenarios, reversibility — claude-session
- 2026-05-22: Concept v1.1 — adaptive map persistence, storage format standards (.badpixels/dcraw, .npy, FITS, JSON metadata), self-healing, export/statistics API — claude-session
- 2026-05-22: Concept C_SND written (draft) — claude-session
- 2026-05-22: Task created — claude-session
