---
skill: StageAuthoring
domain: pipeline
topics: [stage, StageOps, ops, backend, umat, resident, plan, estimate, apply, scalar, clip01, ownership, consume_input, opt-in, bit-exact, tolerance, probe, capability, validator]
source: implementation
updated: 2026-12-24
kind: procedural
written_against: "master at 46aed1b (2026-12-24); cv2 5.0.0, numpy 2.5.1"
state: current
promotion: candidate
---

# Writing or changing a pipeline stage

## Context

A stage can run on three routes: numpy / cv2 on the CPU, OpenCL `UMat` through `StageOps`, and the GPU-resident chain of `resident.py`. Stage code written for one route silently runs on that route only, or gives a different picture on another. The forms below are the ones the existing stages converged on; follow them when adding a stage or a faster path.

## Key Concepts

1. **One stage body, any backend.** Write the math once against `StageOps` and take `ops` as a parameter; do not call `cv2` / `np` directly for an operation `StageOps` has. A `cv2.error` on a device route is answered by a re-run on the CPU.
2. **Estimate on the CPU, apply on the backend.** A stateful stage is split into a cheap prelude that steps its state once and returns a plan, and a full-frame apply that can run on any route — a frame the GPU route declined included (decision PL_PO_DEC_04).
3. **Full 4-tuple scalars.** In `cv2` arithmetic, compare, `min` or `max` with a constant on a multi-channel array, pass a value for every channel; a bare number reaches channel 0 only.
4. **Declare buffer ownership.** The default is not to mutate the input. In-place work on the caller's array is an opt-in parameter with the transfer of ownership stated in the docstring.
5. **A new numeric behaviour ships off, and off is bit-exact.** An optimisation or an algorithm variant is a config field whose default returns the old result exactly.
6. **A faster path names its reference and tolerance** beside the code. The binding part is in the rules `lut-perf-safety` and `numpy-broadcast-vs-cv2-primitives` (an equality test gates each swap).
7. **Throttle plus invalidation.** A slowly drifting estimate is recomputed every N frames and at once on a scene change, a shape change or a config update; interval 1 is the original behaviour (decision C_PO_DEC_05).
8. **Capability probes report, they do not raise.** A probe returns available / passed with a reason and is cached; the caller degrades. Only an explicit "no fallback" setting raises.
9. **Config is validated in the model.** Range and cross-field checks are `model_validator`s, so stage code trusts its config; a field needs a reader on the live path (rule `ConfigFieldHasALiveReader`).
10. **A constant chosen by a benchmark carries its numbers** — resolution, hardware, the measured values — in the comment beside it.

## Usage in This Project

| Form | Where to look |
|------|---------------|
| 1 | `src/webcam_upscale/umat_ops.py` — `StageOps`, `UMatOps`; `src/webcam_upscale/fft_filter.py` — `filter_luma(luma, height, width, config, ops, …)` |
| 2 | `src/webcam_upscale/pre_correction.py` — `PreCorrectionPlan` and the apply function that takes it |
| 3 | `src/webcam_upscale/umat_ops.py` — the comment in `StageOps.clip01`; the documented single-channel exception in `fft_filter.filter_luma` |
| 4 | `src/webcam_upscale/pre_correction.py` — the `consume_input` parameter |
| 5 | `src/webcam_upscale/models.py` — `banding_refresh_interval: int = 1` |
| 6 | `src/webcam_upscale/pre_correction.py` — the comment above `_LUT_SIZE` |
| 8 | `src/webcam_upscale/acceleration.py` — `query_gpu_capabilities` |

GPU facts and limits of OpenCV's OpenCL route: skill [`gpu/gpu-fft-opencv-opencl`](../gpu/gpu-fft-opencv-opencl.md). Per-frame caches: rule `hotpath-shape-derived-cache`.

## Pitfalls

- There is no stage registry: the order, the gating, the timing and the backend choice are written out in the per-stage loop of `streaming.py` and again in the resident executor. The audit of 2026-12-24 counted about eight edit sites for a new stage (audit plan item CF-05); find them by searching for an existing stage flag before starting.
- `apply_fft_filter` in `fft_filter.py` builds its own `StageOps()`, so on the per-stage route stage [7] runs on the CPU whatever the plan says; only the resident route runs it on the device (CF-05).
- The resident executor uploads with bare `cv2.UMat(...)` in several places; those transfers are missing from the transfer statistics (CF-05).
- Form 3 fails without an error: `cv2.min(x, 1.0)` on an RGB array zeroes two channels.

## Applicability Boundary

- **when_to_use:** adding a stage, a backend route for a stage, or a faster variant of a stage's math under `src/webcam_upscale/`.
- **when_not:** camera control, the API layer, the browser client.
- **version_or_context_scope:** the stage set and `StageOps` interface of commit 46aed1b. Stale once a stage registry replaces the hand-written dispatch (CF-05). Candidate — collected from existing code by one audit, not yet applied in a new stage.
