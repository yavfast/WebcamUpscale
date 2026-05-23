# Task: C_CAM_v2 — Histogram-Based Adaptive Camera Optimization

| Field | Value |
|-------|-------|
| **Task ID** | C_CAM_v2 |
| **Created** | 2026-05-23 |
| **Last updated** | 2026-05-23 |
| **Status** | done |
| **Contributors** | claude-session |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `docs/camera_configurator.concept.md` |
| **Phase** | propagate |
| **Traceable ID** | C_CAM |

## Description

Переосмислення адаптивних алгоритмів Camera Configurator на основі
емпіричних спостережень та наукових досліджень:

1. **Brightness + Contrast** → оптимізація luminance histogram:
   центрована, мінімальні порожні зони, без кліпінгу.
2. **Saturation + Gamma** → оптимізація saturation histogram:
   рівномірний розподіл на всій ширині, без великих піків.

Попередній підхід: gamma для brightness, colorfulness для saturation.
Новий підхід: coupled pairs (brightness+contrast, saturation+gamma)
з histogram feedback + PID convergence.

Обґрунтування: дослідження (percentile auto-levels, KL-divergence,
flatness metric, AGCWD, PID camera control) підтверджують емпіричні
знахідки.

— *claude-session*

## Subtasks

### Subtask: Concept + Spec + Plan update

- **Author:** claude-session
- **Status:** in-progress
- **Goal:** Update C_CAM concept, SP_CAM spec, PL_CAM plan with histogram-based optimization

**Progress:**
- [x] Update concept sections 4.1-4.3 (brightness/contrast + saturation/gamma)
- [x] Update concept section 4.7 (SceneAnalysis — add saturation histogram metrics)
- [x] Update concept section 4.8 (pipeline summary)
- [x] Update spec SceneAnalysis (add saturation metrics)
- [x] Update spec AnalyzeScene contract
- [x] Update plan with new implementation phases
- [x] Implement phase 6 (saturation histogram analysis)
- [x] Implement phase 7 (coupled-pair algorithms)
- [x] Implement phase 8 (updated adaptive pipeline)
- [x] Tests: 42/42 passed
- [x] Review: no blocking bugs
- [x] Verify: smoke test + app import OK

**Activity:**
- 2026-05-23: Verify passed. Smoke test: 3 scenarios (normal/dark/low-sat) correct. App imports OK. 42/42 tests pass. Review: no blocking bugs
- 2026-05-23: Phases 6-8 implemented. models.py: 5 new SceneAnalysis fields. capture.py: _analyze_saturation_histogram, _compute_brightness_contrast, _compute_saturation_gamma, updated adaptive_configure_camera with baseline tracking. camera_service.py: _run_autotune_tick rewritten with coupled pairs
- 2026-05-23: All 3 docs updated (C_CAM v1.4, SP_CAM v1.4, PL_CAM v1.4). Concept: 4.1 rewritten (brightness+contrast coupled pair), 4.2 rewritten (saturation+gamma coupled pair), 4.3 removed. Spec: 5 new SceneAnalysis fields. Plan: 3 new phases (6-8)
- 2026-05-23: Task created. Research completed: percentile auto-levels, KL-divergence, flatness metric, AGCWD, PID feedback loops

## Coordination Notes

*(empty)*

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| Current _compute_adaptive_gamma: log-based from mean brightness | `capture.py:316-320` | claude-session |
| Current _compute_adaptive_saturation: colorfulness thresholds | `capture.py:323-330` | claude-session |
| User finding: brightness+contrast → centered luminance hist | Empirical | claude-session |
| User finding: saturation+gamma → uniform saturation hist | Empirical | claude-session |
| Research: percentile auto-levels (alpha=255/(p99-p1), beta=-p1*alpha) | ImageJ/Photoshop/OpenCV | claude-session |
| Research: flatness = geomean(H)/mean(H), target → 1.0 | Wiener entropy | claude-session |
| Research: KL(P‖U) = log(256) - H(P), minimize → maximize entropy | Information theory | claude-session |
| Research: PID camera control (Kp=0.3, Ki=0.05, Kd=0.1) | IEEE papers | claude-session |

## Shared Activity Log

- 2026-05-23: Task created — claude-session
