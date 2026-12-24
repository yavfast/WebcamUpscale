# Framework Map

> **Updated:** 2026-12-24
> **Coverage:** `full` — every tracked code, test and data area is in the Layers table (code audit over the whole codebase, 2026-12-24)
>
> What the project is built from: a FastAPI server whose background threads run a per-frame pipeline over a live camera stream — eight stages by design, seven of them wired (stage [8] AI Correction has no caller yet), and a thin browser client. Read this before writing code to find the layer a change belongs to, the extension point to use, and the shared helper that already exists. Overview only — the binding detail is in `.dev_flow/rules/` and `.dev_flow/skills/`.

## Layers

A module's layer is the length of the longest import chain below it, computed from the imports. There are no import cycles: as the code stands, every module imports from lower layers only.

| Layer | Areas (paths) | May depend on | Concepts |
|-------|---------------|---------------|----------|
| 0 — leaves | `src/webcam_upscale/exceptions.py`, `scene_state.py` | — | [C_WUS](webcam_upscale.concept.md) |
| 1 — shared helpers | `src/webcam_upscale/utils.py` | 0 | [C_WUS](webcam_upscale.concept.md) |
| 2 — data model | `src/webcam_upscale/models.py` — every config, enum and result model | 0–1 | [C_WUS](webcam_upscale.concept.md) |
| 3 — seams and standalone stage modules | `umat_ops.py`, `parallel.py`, `capture.py`, `motion.py`, `noise_profiles.py`, `shader_runtime.py`, `ai_correction.py`, `config.py` | 0–2 | [C_PO](pipeline_optimization.concept.md) · [C_CAM](camera_configurator.concept.md) · [C_MOT](motion_analysis.concept.md) · [C_SND](sensor_noise_detection.concept.md) · [C_SUP](spatial_upscale.concept.md) · [C_AIC](ai_correction.concept.md) |
| 4 — stage modules on the seams | `acceleration.py`, `accumulation.py`, `noise_detection.py`, `restoration.py`, `upscale.py`, `camera_service.py` | 0–3 | [C_PO](pipeline_optimization.concept.md) · [C_TAC](temporal_accumulation.concept.md) · [C_SND](sensor_noise_detection.concept.md) · [C_DBL](deblur.concept.md) · [C_SUP](spatial_upscale.concept.md) · [C_CAM](camera_configurator.concept.md) |
| 5 — composite stages | `pre_correction.py`, `fft_filter.py` | 0–4 | [C_PCR](pre_correction.concept.md) · [C_FFT](fft_filter.concept.md) |
| 6 — resident executor | `resident.py` — pre-correction, accumulation, deblur, upscale and FFT filter kept on the GPU | 0–5 | [C_PO](pipeline_optimization.concept.md) |
| 7 — stream orchestrator | `streaming.py` — capture and processing threads, rolling accumulation, the per-frame stage loop | 0–6 | [C_WUS](webcam_upscale.concept.md) · [C_TAC](temporal_accumulation.concept.md) |
| 8 — HTTP entry | `api.py` — the FastAPI factory and every route | 0–7 | [C_WUS](webcam_upscale.concept.md) |
| 9 — package root | `src/webcam_upscale/__init__.py` — re-exports the app | 8 | — |
| Client | `static/app.js`, `static/index.html`, `static/style.css` | the HTTP API of layer 8 | [C_WUS](webcam_upscale.concept.md) |
| Tests | `tests/` | any layer | — |
| Non-code areas | `test/data/` (sample frames and a clip), `reports/` (earlier reports), `ext_docs/` (reference papers) | — | — |

`config.py` and `ai_correction.py` are imported by no other module of the package.

## Core Abstractions

| Abstraction | Where | What it is for | Detail |
|-------------|-------|----------------|--------|
| `PipelineConfig` | `src/webcam_upscale/models.py` | the one config object a stream is started and hot-updated with; legacy mode XOR per-stage flags | [SP_WUS](webcam_upscale.sp.md) · `.dev_flow/rules/config.md` § ConfigFieldHasALiveReader |
| `StageOps` / `UMatOps` | `src/webcam_upscale/umat_ops.py` | the backend seam: one stage body runs on numpy / cv2 or on OpenCL `UMat` | [C_PO](pipeline_optimization.concept.md) · `.dev_flow/skills/pipeline/stage-authoring.md` |
| `EffectivePlan` | `src/webcam_upscale/acceleration.py` | the backend and parallel grain decided per stage for a config and the machine's capabilities | [SP_PO](pipeline_optimization.sp.md) |
| `PreCorrectionPlan` | `src/webcam_upscale/pre_correction.py` | correction parameters estimated on the CPU, applied on any backend | [C_PCR](pre_correction.concept.md) |
| `ResidentChainExecutor`, `PersistentGpuState` | `src/webcam_upscale/resident.py` | runs consecutive stages without leaving the GPU; keeps device-side state across frames | [C_PO](pipeline_optimization.concept.md) · `.dev_flow/skills/gpu/gpu-fft-opencv-opencl.md` |
| `RollingAccumulator` | `src/webcam_upscale/streaming.py` | temporal accumulation: EMA, rolling mean, rolling weighted, rolling subpixel; luma and chroma smoothed separately | [C_TAC](temporal_accumulation.concept.md) |
| `StreamManager`, `_StreamContext` | `src/webcam_upscale/streaming.py` | owns the one active stream and its two threads | [C_WUS](webcam_upscale.concept.md) · `.dev_flow/skills/runtime/thread-model.md` |
| `OutputDoubleBuffer` | `src/webcam_upscale/streaming.py` | hands the newest processed frame to readers | `.dev_flow/skills/runtime/thread-model.md` |
| `StreamSceneState` | `src/webcam_upscale/scene_state.py` | scene-change and parameter-reuse state shared by the stages of one stream | [C_PO](pipeline_optimization.concept.md) |
| `BlockMotionDetector` | `src/webcam_upscale/motion.py` | per-block motion mask for the accumulation gate | [C_MOT](motion_analysis.concept.md) |
| `CameraService`, `CameraPool` | `src/webcam_upscale/camera_service.py` | the single owner of a camera device; one service per camera index | [C_CAM](camera_configurator.concept.md) · `.dev_flow/rules/server-singleton.md` · `.dev_flow/skills/runtime/camera-and-server-lifecycle.md` |
| `WebcamUpscaleError` | `src/webcam_upscale/exceptions.py` | the one error type: `code`, `message`, `details`; error codes are defined per contract in the specs | [SP_WUS](webcam_upscale.sp.md) |

## Extension Points

| Extension point | Where | How to extend | Detail |
|-----------------|-------|---------------|--------|
| Stage backend | `src/webcam_upscale/umat_ops.py` | add the operation to `StageOps` and its `UMatOps` override; stage bodies take `ops` | `.dev_flow/skills/pipeline/stage-authoring.md` |
| Pipeline stage | `src/webcam_upscale/streaming.py`, `resident.py`, `models.py` | no registry yet: the order, gating and backend choice are written out in the per-stage loop and again in the resident executor | `.dev_flow/skills/pipeline/stage-authoring.md` § Pitfalls · audit plan item CF-05 |
| Accumulation strategy | `RollingAccumulator` in `src/webcam_upscale/streaming.py` | an enum value and its branch inside the accumulator | [SP_TAC](temporal_accumulation.sp.md) · audit plan item CF-12 |
| Upscale method, shader runtime | `src/webcam_upscale/upscale.py`, `shader_runtime.py` | an enum value and its dispatch branch; runtimes fall back in the order OpenGL → wgpu → CPU | [SP_SUP](spatial_upscale.sp.md) |
| Frame source | `FrameSourceConfig` in `models.py`; `camera_service.py`, `streaming.py`, `capture.py` | local cameras go through `CameraService`; an IP camera is opened by the stream itself — no common interface yet | audit plan item CF-45 |
| Camera control | `src/webcam_upscale/capture.py`, `camera_service.py` | control ranges come from `v4l2-ctl` with a table of common ranges as the fallback — no public interface yet | [SP_CAM](camera_configurator.sp.md) · audit plan item CF-33 |
| Sensor noise profile | `src/webcam_upscale/noise_profiles.py` | profiles are files per camera id; `get_calibration_arrays` is the one loader the stream uses | [SP_SND](sensor_noise_detection.sp.md) |

Audit plan: [`.dev_flow/audit/whole_20261224_143115.plan.md`](../.dev_flow/audit/whole_20261224_143115.plan.md).

## Shared Utilities

| Utility | Where | Use it for |
|---------|-------|------------|
| `to_float32`, `to_uint8`, `clip_image` | `src/webcam_upscale/utils.py` | conversion between camera bytes and the internal float32 [0, 1] image |
| `bgr_to_rgb`, `rgb_to_bgr`, `to_gray` | `src/webcam_upscale/utils.py` | colour order at the capture and encode boundaries |
| `redact_stream_url` | `src/webcam_upscale/utils.py` | every external form of an IP-camera URL |
| `require_gpu_available` | `src/webcam_upscale/utils.py` | the one GPU-availability guard |
| `parallel_channels`, `parallel_map`, `parallel_tile_reduce`, `single_thread_backends` | `src/webcam_upscale/parallel.py` | CPU parallelism inside one stage call |
| `query_gpu_capabilities`, `resolve_acceleration_plan` | `src/webcam_upscale/acceleration.py` | what the machine can run and which backend each stage gets |
| `get_calibration_arrays` | `src/webcam_upscale/noise_profiles.py` | dark frame, defect mask and flat field of a camera |
| synthetic frame fixtures | `tests/conftest.py` | 64×64 RGB frames with subpixel shifts and noise |

## Conventions

- One dev server at a time; never kill it — `.dev_flow/rules/server-singleton.md`
- Restart the dev server after a server-side source edit — `.dev_flow/rules/server-auto-restart.md`
- Blocking calls of a handler run in the executor; no lock across a join — `.dev_flow/rules/concurrency.md` § BlockingCallsOffTheEventLoop
- Every wait has a deadline and ends with its resource — `.dev_flow/rules/concurrency.md` § WaitsEndWithTheirResource
- Cross-thread change signals are monotonic counters — `.dev_flow/rules/cross-thread-monotonic-flag.md`
- A config field has a reader on the live path — `.dev_flow/rules/config.md` § ConfigFieldHasALiveReader
- Client-built configs are valid for the backend; update errors are shown — `.dev_flow/rules/client-config-validity.md`
- Per-frame arrays that depend on the shape only are cached — `.dev_flow/rules/hotpath-shape-derived-cache.md`
- Lookup tables are NaN-safe and cover the reachable input — `.dev_flow/rules/lut-perf-safety.md`
- cv2 primitives in place of numpy broadcasts on the hot path — `.dev_flow/rules/numpy-broadcast-vs-cv2-primitives.md`
- Thread contexts and shared state — `.dev_flow/skills/runtime/thread-model.md`
- How a stage is written — `.dev_flow/skills/pipeline/stage-authoring.md`

## Not mapped yet

— none
