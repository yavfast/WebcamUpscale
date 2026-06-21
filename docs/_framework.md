# Framework Map — WebcamUpscale

> Living architectural map. Overview only — links *down* to the enforceable detail in
> `.dev_flow/rules/` and `.dev_flow/skills/`; it inlines none of it.
> Created by `/dev-flow audit code` 2026-06-21. Maintained by onboard / audit-code (not hand-authored per feature).

## What this is

Research prototype for static-scene super-resolution from live webcams/IP cameras. FastAPI backend +
browser UI; an 8-stage per-frame pipeline runs on a live video stream with rolling accumulation. Python
3.11+, numpy/OpenCV float32 [0,1] internally, RGB pixel order. See [`webcam_upscale.concept.md`](./webcam_upscale.concept.md).

## Dependency layers (verified clean DAG — no cycles)

| Layer | Modules | Role |
|-------|---------|------|
| L0 | `exceptions`, `utils`, `scene_state` | leaf utilities — no intra-project imports |
| L1 | `models` | all Pydantic entities/configs/enums (god-module by reach — see map note) |
| L2 | `config`, `umat_ops`, `parallel` | device/backend abstractions |
| L3 | `pre_correction`, `restoration`, `fft_filter`, `upscale`, `accumulation`, `motion`, `noise_detection`, `noise_profiles`, `ai_correction`, `shader_runtime`, `acceleration`, `capture` | pipeline-stage modules |
| L4 | `resident` | composite GPU-resident stage executor (pre-corr + deblur + fft) |
| L5 | `streaming`, `camera_service` | orchestrators (per-frame loop, device ownership) |
| L6 | `api` | HTTP entrypoint (FastAPI factory) |

Dependency direction is sane throughout — no leaf imports an orchestrator. Layering established by the
audit-code dependency walk (the [Shared Bottom-Up Analysis](../.dev_flow/skills/_index.yaml) walk).

## Core abstractions

- **`StageOps` / UMat ops** (`umat_ops.py`) — the project's one real DIP seam: stage modules select a
  CPU / OpenCL-UMat backend through this interface instead of hard-calling cv2/OpenCL. Backend swap is
  pluggable *within* a stage.
- **`RollingAccumulator`** (`streaming.py`) — chroma-aware temporal denoiser; YCrCb split, luma α vs
  chroma α×0.25; strategies EMA / rolling-mean / weighted / subpixel-2×SR.
- **Resident executor** (`resident.py`) — keeps frame data GPU-resident across pre-correction + deblur +
  FFT to avoid CPU↔GPU round-trips. Estimate-on-CPU / apply-on-backend split (`PreCorrectionPlan`).
- **`CameraService` / `CameraPool`** (`camera_service.py`) — single owner of `cv2.VideoCapture` per index;
  all property changes go through a command queue on the capture thread (cv2 is not thread-safe).
- **`WebcamUpscaleError`** (`exceptions.py`) — single structured error type (`code`/`message`/`details`) →
  HTTP 400; per-contract codes live in `docs/*.sp.md`.

## Extension points & their health

- **Pipeline stages** are *meant* to be optional/pluggable (8 flags in `PipelineStageFlags`), but the
  executor is a hard-wired `if stages.X:` cascade with no `Stage` interface or registry, duplicated across
  the resident and CPU paths → an **ossified extension point** (refactor item CF-05).
- **Backend selection** (CPU/UMat/resident) is healthy and genuinely pluggable via `StageOps`.
- **Accumulation strategies** are an enum-dispatched set inside `RollingAccumulator` (no strategy seam yet).

## Shared utilities & conventions

- Image I/O: `to_float32` / `to_uint8` (`utils.py`); `bgr_to_rgb` at capture boundaries; float32 [0,1] internal.
- Credential redaction: `redact_stream_url` / `redacted_stream_url` at every external boundary (logs/SSE/saved configs).
- **Hot-path caching convention** → `.dev_flow/rules/hotpath-shape-derived-cache.md` (cache shape/param-derived
  arrays by shape; measure before optimizing).
- **LUT safety** → `.dev_flow/rules/lut-perf-safety.md`.
- **Server/camera lifecycle** → `.dev_flow/rules/server-singleton.md`, `server-auto-restart.md`;
  `.dev_flow/skills/runtime/camera-and-server-lifecycle.md`.
- **GPU/FFT facts** → `.dev_flow/skills/gpu/gpu-fft-opencv-opencl.md`.

## Abstraction candidates surfaced by the audit (detail in the refactoring plan)

- A `Stage` protocol + ordered registry unifying the CPU/resident dispatch (CF-05).
- A `luma_pipeline(array, ops, fn)` helper for the RGB→YCrCb→process-luma→merge envelope repeated in 6 sites (CF-11).
- A `shape_cache` decorator encapsulating the hand-rolled cache+cap+read-only-lock idiom (CF-15) — the
  documented good pattern behind `hotpath-shape-derived-cache`.
- A `require_gpu_available(device)` helper unifying the duplicated GPU-availability guard (CF-10).

> Refactoring backlog and priorities: [`refactoring_20260621_092343.plan.md`](../.dev_flow/audit/refactoring_20260621_092343.plan.md) (PL_REFACTOR — audit artifact under `.dev_flow/audit/`).
</content>
</invoke>
