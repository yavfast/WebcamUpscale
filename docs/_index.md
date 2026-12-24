# Documentation Index

## Concepts

| Code | Name | Status | File |
|------|------|--------|------|
| C_WUS | Webcam Image Upscale — Static Scene Super-Resolution | draft | [webcam_upscale.concept.md](./webcam_upscale.concept.md) |
| C_CAM | Camera Configurator (Adaptive) — Stage [1] | active | [camera_configurator.concept.md](./camera_configurator.concept.md) |
| C_PCR | Software Pre-Correction — Stage [2] | active | [pre_correction.concept.md](./pre_correction.concept.md) |
| C_MOT | Motion Analysis — Stage [3] | active | [motion_analysis.concept.md](./motion_analysis.concept.md) |
| C_TAC | Temporal Accumulation — Stage [4] | active | [temporal_accumulation.concept.md](./temporal_accumulation.concept.md) |
| C_DBL | DeBlur (Image Restoration) — Stage [5] | active | [deblur.concept.md](./deblur.concept.md) |
| C_SUP | Spatial Upscale — Stage [6] | active | [spatial_upscale.concept.md](./spatial_upscale.concept.md) |
| C_FFT | FFT Filters (Post-Upscale) — Stage [7] | active | [fft_filter.concept.md](./fft_filter.concept.md) |
| C_AIC | AI Correction (Neural Post-Processing) — Stage [8] | active | [ai_correction.concept.md](./ai_correction.concept.md) |
| C_SND | Sensor Noise Detection & Removal | active | [sensor_noise_detection.concept.md](./sensor_noise_detection.concept.md) |
| C_PO | Pipeline Processing Optimization | draft | [pipeline_optimization.concept.md](./pipeline_optimization.concept.md) |

## Specifications

| Code | Name | Status | File |
|------|------|--------|------|
| SP_WUS | Webcam Image Upscale | draft | [webcam_upscale.sp.md](./webcam_upscale.sp.md) |
| SP_CAM | Camera Configurator — Stage [1] | active | [camera_configurator.sp.md](./camera_configurator.sp.md) |
| SP_PCR | Software Pre-Correction — Stage [2] | active | [pre_correction.sp.md](./pre_correction.sp.md) |
| SP_MOT | Motion Analysis — Stage [3] | active | [motion_analysis.sp.md](./motion_analysis.sp.md) |
| SP_TAC | Temporal Accumulation — Stage [4] | active | [temporal_accumulation.sp.md](./temporal_accumulation.sp.md) |
| SP_DBL | DeBlur (Image Restoration) — Stage [5] | active | [deblur.sp.md](./deblur.sp.md) |
| SP_SUP | Spatial Upscale — Stage [6] | active | [spatial_upscale.sp.md](./spatial_upscale.sp.md) |
| SP_FFT | FFT Filters — Stage [7] | active | [fft_filter.sp.md](./fft_filter.sp.md) |
| SP_AIC | AI Correction — Stage [8] | active | [ai_correction.sp.md](./ai_correction.sp.md) |
| SP_SND | Sensor Noise Detection & Removal | draft | [sensor_noise_detection.sp.md](./sensor_noise_detection.sp.md) |
| SP_PO | Pipeline Processing Optimization (Levels 0–2) | draft | [pipeline_optimization.sp.md](./pipeline_optimization.sp.md) |

## Plans

| Code | Name | Status | File |
|------|------|--------|------|
| PL_WUS | Webcam Image Upscale | in-progress | [webcam_upscale.plan.md](./webcam_upscale.plan.md) |
| PL_CAM | Camera Configurator — Stage [1] | in-progress | [camera_configurator.plan.md](./camera_configurator.plan.md) |
| PL_PCR | Software Pre-Correction — Stage [2] | in-progress | [pre_correction.plan.md](./pre_correction.plan.md) |
| PL_MOT | Motion Analysis — Stage [3] | in-progress | [motion_analysis.plan.md](./motion_analysis.plan.md) |
| PL_TAC | Temporal Accumulation — Stage [4] | completed | [temporal_accumulation.plan.md](./temporal_accumulation.plan.md) |
| PL_DBL | DeBlur (Image Restoration) — Stage [5] | in-progress | [deblur.plan.md](./deblur.plan.md) |
| PL_SUP | Spatial Upscale — Stage [6] | completed | [spatial_upscale.plan.md](./spatial_upscale.plan.md) |
| PL_FFT | FFT Filters — Stage [7] | completed | [fft_filter.plan.md](./fft_filter.plan.md) |
| PL_AIC | AI Correction — Stage [8] | completed | [ai_correction.plan.md](./ai_correction.plan.md) |
| PL_SND | Sensor Noise Detection & Removal | in-progress | [sensor_noise_detection.plan.md](./sensor_noise_detection.plan.md) |
| PL_PO | Pipeline Processing Optimization (Levels 0–2) | in-progress | [pipeline_optimization.plan.md](./pipeline_optimization.plan.md) |

## Architecture Map

| Doc | Purpose | File |
|-----|---------|------|
| _framework | Living architectural map (layers · abstractions · extension points) | [_framework.md](./_framework.md) |

## Adoption notes

Advisory analyses of external repositories — outside the concept → spec → plan pipeline, no traceable ID.

| Source | Brings | Outcome | File |
|--------|--------|---------|------|
| Intel Open Image Denoise (`oidn`) | Tiling with receptive-field overlap, quality presets, log-average auto-exposure as input normalization, async execution with cancellation, transfer-function seam | Analysis of 2026-06-05, advisory only; nothing adopted through the pipeline yet. The source-side concept file was kept outside the project and its recorded path no longer exists. | [ext_adoption/oidn.md](./ext_adoption/oidn.md) |

## Service files

| File | Purpose |
|------|---------|
| [_dev_flow.md](./_dev_flow.md) | Project primer — the development process and the rules of `docs/` for an agent without the dev-flow skill (generated, do not edit) |

## Audit Artifacts

Refactoring plans from `/dev-flow audit code` live under `.dev_flow/audit/` (timestamped), not in `docs/`:

| Plan | Generated | File |
|------|-----------|------|
| PL_REFACTOR — Code Audit Refactoring Plan | 2026-06-21 09:23:43 | `.dev_flow/audit/refactoring_20260621_092343.plan.md` |

## Spikes

| Topic | Status | Serves | File |
|-------|--------|--------|------|
| GPU 2D-FFT — OpenCV capability + alternatives | concluded | SP_PO_DEC_05 (Level 2 FFT) | [gpu_fft.spike.md](./gpu_fft.spike.md) |
| Pre-correction + accumulation ≤30 мс/кадр на i5-6300U | concluded | C_PO §3.1.9 (наступний CPU-інкремент) | [precorr_accum_30ms.spike.md](./precorr_accum_30ms.spike.md) |
