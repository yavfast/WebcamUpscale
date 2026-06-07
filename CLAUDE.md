# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Research prototype for static-scene super-resolution from live webcams and IP cameras. Exploits temporal redundancy of static scenes: multiple frames carry the same scene information but with different noise patterns and subpixel offsets, enabling denoising, detail reconstruction, and quality beyond single-frame processing. Python 3.11+, FastAPI backend with a browser UI.

**This is a research project — no backward compatibility constraints. Breaking changes are fine.**

**Single execution mode: video stream** — continuous real-time processing from a live camera with rolling accumulation. (A batch mode — processing a fixed set of frames for offline comparison — existed early as a proof-of-concept and was removed 2026-06-07; only the live stream path remains.)

## Commands

```bash
pip install -e .[dev]           # Install with dev dependencies
pip install -e .[dev,shader]    # Also install GPU shader runtimes (moderngl, wgpu)
uvicorn webcam_upscale.api:app --reload  # Dev server at http://127.0.0.1:8000/
pytest                          # Run all tests
pytest tests/test_adaptive_ema.py  # Single test file
pytest -k test_name             # Single test by name
```

## Documentation (primary source of truth)

The `docs/` directory follows concept → spec → plan convention (see `docs/_index.md` for the full index):

| Code | Stage | Document set |
|------|-------|-------------|
| C_WUS / SP_WUS / PL_WUS | Overall pipeline | `webcam_upscale.{concept,sp,plan}.md` |
| C_CAM / SP_CAM / PL_CAM | [1] Camera Configurator | `camera_configurator.{concept,sp,plan}.md` |
| C_PCR / SP_PCR / PL_PCR | [2] Pre-Correction | `pre_correction.{concept,sp,plan}.md` |
| C_MOT / SP_MOT / PL_MOT | [3] Motion Analysis | `motion_analysis.{concept,sp,plan}.md` |
| C_TAC / SP_TAC / PL_TAC | [4] Temporal Accumulation | `temporal_accumulation.{concept,sp,plan}.md` |
| C_DBL / SP_DBL / PL_DBL | [5] DeBlur | `deblur.{concept,sp,plan}.md` |
| C_SUP / SP_SUP / PL_SUP | [6] Spatial Upscale | `spatial_upscale.{concept,sp,plan}.md` |
| C_FFT / SP_FFT / PL_FFT | [7] FFT Filters | `fft_filter.{concept,sp,plan}.md` |
| C_AIC / SP_AIC / PL_AIC | [8] AI Correction | `ai_correction.{concept,sp,plan}.md` |
| C_SND / SP_SND / PL_SND | Sensor Noise Detection | `sensor_noise_detection.{concept,sp,plan}.md` |
| C_PO | Pipeline Optimization | `pipeline_optimization.concept.md` |

**Before modifying a pipeline stage, read its concept and spec documents first.** Concepts define the "why" and domain model; specs define data structures, contracts (input/output/errors), validation rules, and verification criteria; plans define implementation phases and technology decisions.

## Architecture

### 8-Stage Processing Pipeline

`streaming.py:StreamManager` runs the 8-stage pipeline per frame on the live stream. Every stage is optional and independently enabled. Stages are controlled via two XOR mechanisms in `PipelineConfig` (the shared config object the stream is started with):
- **Legacy mode** — `PipelineMode` enum (11 predefined combinations like BASELINE, HYBRID, FULL_RESTORE) → `resolve_mode_to_stages`
- **Flexible stages** — `PipelineStageFlags` (8 booleans, one per stage — recommended)

```
Camera → [1]CameraConfig → [2]PreCorrection → [3]MotionAnalysis → [4]Accumulation (rolling)
       → [5]DeBlur → [6]Upscale → [7]FFTFilter → [8]AICorrection → display
```

| Stage | Module | Key algorithms |
|-------|--------|---------------|
| [1] Camera Config | `capture.py` | V4L2 adaptive: histogram-based coupled pairs (brightness+contrast, saturation+gamma) |
| [2] Pre-Correction | `pre_correction.py`, `noise_detection.py` | Sensor defect removal: MAD-relative adaptive hot/dead detection (vectorized via cv2.medianBlur on |x − local_median|), dark frame subtraction, flat-field normalization, row/column banding correction (~12 ms); plus gamma correction, white balance, auto-levels, exposure compensation |
| [3] Motion Analysis | `motion.py` | Tri-state classification: STATIC / SHIFTED (phase correlation + overlap ROI) / LOCAL_MOTION (static pixel mask) |
| [4] Accumulation | `streaming.py` `RollingAccumulator` | Rolling strategies: EMA, rolling mean, rolling weighted, rolling subpixel (2× SR). Subpixel fusion helpers (`_fuse_on_hr_grid`: Mean/Median/Geometric/MaxOfMin/IBP) live in `accumulation.py` |
| [5] DeBlur | `restoration.py` | Wiener, Richardson-Lucy, blind deconvolution, neural stubs; PSF estimation (FFT/Gaussian/Disk/Blind) |
| [6] Upscale | `upscale.py` | Bicubic, shader-compat (FSR/FSRCNNX/VSR), neural stubs (Real-ESRGAN/SwinIR/HAT), MFSR |
| [7] FFT Filter | `fft_filter.py` | Post-upscale: high-boost, homomorphic, bandpass |
| [8] AI Correction | `ai_correction.py` | Neural post-processing stubs (general enhance, denoise, face restore, artifact remove) |

Minimum pipeline: capture → display (all stages disabled = raw passthrough).

### API Layer

`api.py:create_app` — FastAPI factory. Stream processing runs in background capture/processing threads (not async).

**API handlers must never block** — they only read cached state or start/stop background tasks.

Key endpoint groups:
- `/api/stream/start`, `/api/stream/stop`, `/api/stream/update`, `/api/stream/frame`, `/api/stream/mjpeg`, `/api/stream/stats` — video stream mode (the sole processing mode)
- `/api/pipeline/cancel` — stops the active stream (retained as the UI "Stop" hook; batch run/compare/status endpoints were removed with batch mode)
- `/api/camera/frame`, `/api/camera/mjpeg`, `/api/camera/capabilities`, `/api/camera/configure`, `/api/camera/auto-tune` — camera management
- `/api/noise/identify`, `/api/noise/calibrate/*`, `/api/noise/profiles/*` — sensor noise calibration & profiles
- `/api/ui/state` — GET full UI form state, PATCH partial update. Server is the single source of truth; state persisted to `.ui_state.json` in project root (gitignored). UI bootstraps from server, sends PATCH on field change (debounced 250 ms), polls every 3 s for external edits.
- `/api/shutdown` — graceful server shutdown. Releases cameras in a daemon thread, sends SIGINT to itself, then `os._exit(0)` after 3 s as hard-exit fallback if cv2 is wedged inside `cap.read()`.
- `/api/sources`, `/api/models`, `/api/logs` — discovery and diagnostics

### Camera Subsystem

- `camera_service.py:CameraService` — single owner of `cv2.VideoCapture` per camera. All property changes go through a command queue processed in the capture loop thread (cv2 is not thread-safe). `CameraPool` manages per-index singletons. All consumers (MJPEG preview, pipeline capture, auto-tune, streaming) read from this service — no V4L2 device contention.
- `capture.py` — frame capture from all source types, scene analysis (`SceneAnalysis` with histogram/colorfulness/noise metrics), adaptive camera configuration with histogram-based coupled-pair algorithms.
- **Never use `kill` to stop the server** — use `curl -X POST http://127.0.0.1:PORT/api/shutdown` which releases cameras gracefully. Any form of kill leaves V4L2 buffers locked in the kernel until physical USB reconnect.

### Video Stream Mode

`streaming.py:StreamManager` — real-time processing with capture thread, processing thread, rolling accumulation, and double-buffered output.
- `RollingAccumulator` — chroma-aware denoising: RGB→YCrCb, luma accumulated with α, chroma with α×0.25 (4× stronger smoothing)
- Strategies: EMA, rolling mean, rolling weighted, rolling subpixel (2× SR output)
- Hot-updatable config: stages/params change mid-stream without restart

### UI State Sync

`api.py` keeps the canonical UI form state in-memory (mirrored to `.ui_state.json` in project root). `static/app.js` is a thin client: on bootstrap it does `GET /api/ui/state` and applies the snapshot to the form; on every change/input it sends a debounced (250 ms) `PATCH /api/ui/state` with just the changed field(s); every 3 s it polls and re-applies if the revision advanced from another writer (e.g. an external agent like Claude). No browser localStorage. Single-client model — no session id. Useful for letting an external agent read or modify the running form state via `curl -X PATCH /api/ui/state -d '{"noiseBanding": true}'`.

### Models & Config

`models.py` — Pydantic v2 models with `model_validator` for cross-field constraints. All spec invariants are encoded as validators. Key types: `Frame`, `PipelineConfig` (XOR mode/stages), `FrameSourceConfig`, `CameraConfig`, `SceneAnalysis`, `QualityMetrics`.

`config.py` — JSON serialization for pipeline configs and comparison reports.

### Shader Upscaling

`shader_runtime.py` — GPU shader upscaling (FSR, FSRCNNX, VSR). Runtimes: COMPAT (CPU fallback, always available), OPENGL_GLSL (moderngl), VULKAN_WGPU (wgpu). AUTO precedence: OPENGL_GLSL → VULKAN_WGPU → COMPAT.

### Error Handling

`exceptions.py:WebcamUpscaleError` — single error type with structured `code`/`message`/`details` dict, surfaced as HTTP 400. Error codes defined per contract in spec documents (e.g., `INSUFFICIENT_USABLE_FRAMES`, `STREAM_CONNECTION_FAILED`, `CAPTURE_FAILED`).

## Key Conventions

- All images flow as `np.ndarray` in float32 [0.0, 1.0] range internally; `to_float32`/`to_uint8` in `utils.py`.
- Frame pixels are RGB order (not BGR); `bgr_to_rgb` at capture boundaries.
- IP camera `stream_url` may contain credentials — all external representations (logs, SSE, saved configs) must use redacted form (`user:***@host`).
- Neural upscale/deblur paths are compatibility wrappers (stubs) — validate model presence, apply deterministic enhancement without ML runtimes.
- Test fixtures in `conftest.py` create synthetic 64×64 RGB frames with subpixel shifts and noise.
- `output/` contains run results keyed by UUID; `test/data/` holds test images; `models/` holds pretrained weights (gitignored).
- `noise_detection.py` — sensor noise compensation pipeline (`detect_and_correct_noise`): dark frame subtraction → known-defect replacement → MAD-relative adaptive hot/dead detection (vectorized) → flat-field normalization → row/column banding correction. Camera identification (sysfs serial → USB vendor+product+bus_path → fingerprint). Calibration procedures (`calibrate_dark_frame`, `calibrate_flat_field`, `update_temporal_profile`). `noise_profiles.py` — profile persistence (.npy + JSON), `get_calibration_arrays(camera_id) → (dark, mask, flat)` is the unified loader used by `streaming.py`.
- Spec document IDs (e.g., `[SP_WUS_01_14]`, `[C_CAM_04_01]`) are used as traceability markers in code comments.
