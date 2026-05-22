# Implementation Plan: Adaptive Camera Configuration  {#PL_CAM}

> **Code:** PL_CAM
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from PL_WUS)
>
> **Concept:** [C_CAM](./camera_configurator.concept.md)
> **Specification:** [SP_CAM](./camera_configurator.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
>
> Реалізація адаптивного налаштування камери через V4L2/OpenCV API

## Goal

Розширити існуючий модуль `capture.py` адаптивним режимом камери: аналіз гістограми
початкових кадрів, автоматичний підбір exposure/gain/contrast на основі яскравості сцени,
та періодична ре-адаптація у video stream mode.

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Camera API | OpenCV (cv2) + V4L2 (v4l2-ctl) | Стандарт для доступу до камер; V4L2 для реальних діапазонів контролів |
| Image processing | NumPy | Аналіз гістограми, обчислення середньої яскравості |
| Language | Python 3.11+ | Стандарт для CV/ML |

## Progress

- [x] Phase 1 — Adaptive Camera Configuration

## Phases

### Phase 1 — Adaptive Camera Configuration (`capture.py`)

**Depends on:** Phase 13 (CameraConfig adaptive fields from [SP_CAM_01_01](./camera_configurator.sp.md#SP_CAM_01_01))
**Implements:** [SP_CAM_02_02](./camera_configurator.sp.md#SP_CAM_02_02) ConfigureCamera (adaptive mode extension), [SP_CAM_01_01](./camera_configurator.sp.md#SP_CAM_01_01) CameraConfig adaptive fields

What to implement:
- Extend existing `configure_camera()` with adaptive mode
- Histogram analysis of initial frames (5-10) for brightness estimation
- Auto-selection of exposure/gain/contrast based on scene brightness
- Periodic re-adaptation logic (for video stream mode): timer-based with brightness_change_threshold
- Step-by-step parameter changes (not abrupt) in video stream mode

Notes:
- Existing fixed-mode ConfigureCamera continues to work unchanged
- Adaptive mode: analyze frames → compute target → adjust parameters
- Re-adaptation: compare current brightness with target, adjust if delta > threshold

## Implementation Notes

**Implementation module:** `src/webcam_upscale/capture.py`

Модуль вже містить базову реалізацію `query_camera_capabilities()` та `configure_camera()`.
Адаптивний режим розширює існуючий код, не замінюючи фіксований режим.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
