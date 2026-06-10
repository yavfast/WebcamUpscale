"""[C_PO_03_01_05] [SP_PO_02_01] [SP_PO_02_09] GPU backend capability query + plan resolution.

Level 1/2 foundation: probe what the machine can do (`query_gpu_capabilities`) and turn an
`OptimizationConfig` into a concrete per-stage backend/grain plan (`resolve_acceleration_plan`)
with the AUTO→RESIDENT→UMAT→CPU negotiation and fallback rules (SP_PO_04_01). This module makes
no hot-path changes — it is the decision layer the UMat/resident executors (PL_PO Phase 5b/6)
will consume.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import (
    GpuAccelerationConfig,
    GpuCapabilities,
    GpuMode,
    GpuStageBackend,
    NumericalValidationConfig,
    NumericalValidationFailureAction,
    OptimizationConfig,
    ParallelGrain,
    PipelineStage,
    ShaderRuntimeType,
    StageBackend,
)
from .shader_runtime import list_external_shader_runtimes

logger = logging.getLogger(__name__)

# Stages addressable by the acceleration plan (SP_PO_01_15).
_PLAN_STAGES: tuple[PipelineStage, ...] = (
    PipelineStage.PRE_CORRECTION,
    PipelineStage.MOTION,
    PipelineStage.ACCUMULATION,
    PipelineStage.RESTORATION,
    PipelineStage.UPSCALE,
    PipelineStage.FFT_FILTER,
)

_CAPS_CACHE: GpuCapabilities | None = None


# [SP_PO_02_09] QueryGpuCapabilities — probe OpenCL + shader runtimes. Never raises; absent
# GPU → opencl_available=False, compute_shaders=False, best_runtime=COMPAT. Cached for the
# process lifetime (SP_PO_01_14); pass force=True to re-probe.
def query_gpu_capabilities(force: bool = False) -> GpuCapabilities:
    global _CAPS_CACHE
    if _CAPS_CACHE is not None and not force:
        return _CAPS_CACHE

    opencl = False
    vendor: str | None = None
    device_name: str | None = None
    vram_total_mb: int | None = None
    max_texture_size: int | None = None
    try:
        if cv2.ocl.haveOpenCL():
            opencl = True
            cv2.ocl.setUseOpenCL(True)
            device = cv2.ocl.Device_getDefault()  # type: ignore[attr-defined]
            vendor = device.vendorName() or None
            device_name = device.name() or None
            vram_total_mb = int(device.globalMemSize() // (1024 * 1024)) or None
            try:
                max_texture_size = int(min(device.image2DMaxWidth(), device.image2DMaxHeight()))
            except Exception:
                max_texture_size = None
    except Exception:
        opencl = False

    best_runtime = ShaderRuntimeType.COMPAT
    compute_shaders = False
    try:
        for probe in list_external_shader_runtimes():
            if probe.get("available"):
                best_runtime = ShaderRuntimeType(probe["runtime"])
                compute_shaders = True
                break
    except Exception:
        pass

    _CAPS_CACHE = GpuCapabilities(
        opencl_available=opencl,
        compute_shaders=compute_shaders,
        best_runtime=best_runtime,
        vram_total_mb=vram_total_mb,
        vram_free_mb=None,  # not exposed by the OpenCL/shader probes
        max_texture_size=max_texture_size,
        vendor=vendor,
        device_name=device_name,
    )
    return _CAPS_CACHE


# [SP_PO_02_01] Output of ResolveAccelerationPlan — concrete backend + grain per stage.
@dataclass
class EffectivePlan:
    per_stage_backend: dict[PipelineStage, StageBackend] = field(default_factory=dict)
    per_stage_grain: dict[PipelineStage, ParallelGrain] = field(default_factory=dict)


def _resident_available(caps: GpuCapabilities) -> bool:
    # [SP_PO_04_01 reworked 6.0] The resident zone lives on OpenCL/UMat (PL_PO_DEC_03),
    # not on shader_runtime — RESIDENT requires OpenCL; the per-resolution dft self-test
    # (SP_PO_02_06) is applied later by the stream executor at shape granularity.
    return caps.opencl_available


# [SP_PO_04_01] Backend negotiation for one stage: requested → concrete GPU/CPU backend,
# degrading RESIDENT→UMAT→CPU when allowed, or raising when fallback is forbidden.
def _negotiate(
    requested: GpuStageBackend | None, gpu: GpuAccelerationConfig, caps: GpuCapabilities
) -> StageBackend:
    if gpu.mode is GpuMode.OFF:
        return StageBackend.CPU
    # Effective target: explicit per-stage override (unless AUTO) else the global mode.
    if requested is not None and requested is not GpuStageBackend.AUTO:
        target = requested.value  # CPU | UMAT | RESIDENT
    else:
        target = gpu.mode.value  # AUTO | UMAT | RESIDENT (OFF handled above)

    if target == "CPU":
        return StageBackend.CPU
    if target == "AUTO":
        if _resident_available(caps):
            return StageBackend.RESIDENT
        if caps.opencl_available:
            return StageBackend.UMAT
        return StageBackend.CPU
    if target == "RESIDENT":
        if _resident_available(caps):
            return StageBackend.RESIDENT
        if not gpu.allow_fallback:
            raise WebcamUpscaleError(
                "GPU_BACKEND_UNAVAILABLE",
                "RESIDENT backend requested but OpenCL is unavailable",
                details={"best_runtime": caps.best_runtime.value},
            )
        return StageBackend.UMAT if caps.opencl_available else StageBackend.CPU
    # target == "UMAT"
    if caps.opencl_available:
        return StageBackend.UMAT
    if not gpu.allow_fallback:
        raise WebcamUpscaleError(
            "GPU_BACKEND_UNAVAILABLE", "UMAT backend requested but OpenCL is unavailable"
        )
    return StageBackend.CPU


# [SP_PO_02_01] ResolveAccelerationPlan — config + capabilities → per-stage backend & grain.
# A stage that lands on CPU with cpu_parallelism enabled becomes CPU_PARALLEL with its grain.
def resolve_acceleration_plan(
    config: OptimizationConfig, caps: GpuCapabilities
) -> EffectivePlan:
    plan = EffectivePlan()
    cpu = config.cpu_parallelism
    gpu = config.gpu
    # [SP_PO_03_01] mode==OFF makes per_stage / runtime_preference a no-op — warn if set.
    if gpu.mode is GpuMode.OFF and (
        gpu.per_stage or gpu.runtime_preference is not ShaderRuntimeType.AUTO
    ):
        logger.warning(
            "GPU acceleration mode is OFF; per_stage/runtime_preference overrides are ignored"
        )
    for stage in _PLAN_STAGES:
        backend = _negotiate(gpu.per_stage.get(stage), gpu, caps)
        if backend is StageBackend.CPU and cpu.enabled:
            grain = cpu.per_stage.get(stage, cpu.default_grain)
            plan.per_stage_backend[stage] = StageBackend.CPU_PARALLEL
            plan.per_stage_grain[stage] = grain
        else:
            plan.per_stage_backend[stage] = backend
            plan.per_stage_grain[stage] = ParallelGrain.OFF
    return plan


# [PL_PO Phase 6b] Stages outside `implemented` that the negotiation placed on RESIDENT
# are degraded in place to the best implemented GPU backend (UMAT if OpenCL, else CPU).
# The stream executor implements RESIDENT for RESTORATION+UPSCALE (Phase 6b; more stages
# land in 6c-6f); batch run_pipeline has no resident executor → implemented=None clamps
# everything (pre-6b behavior). Allow_fallback-style degradation, logged, not an error.
def clamp_plan_to_implemented(
    plan: EffectivePlan,
    caps: GpuCapabilities,
    implemented: frozenset[PipelineStage] | None = None,
) -> EffectivePlan:
    downgraded = [
        s for s, b in plan.per_stage_backend.items()
        if b is StageBackend.RESIDENT and (implemented is None or s not in implemented)
    ]
    if downgraded:
        target = StageBackend.UMAT if caps.opencl_available else StageBackend.CPU
        logger.info(
            "RESIDENT (Level 2) not implemented for %d stage(s); degrading to %s",
            len(downgraded), target.value,
        )
        for stage in downgraded:
            plan.per_stage_backend[stage] = target
    return plan


# [PL_PO Phase 6b/6c/6d/6f] Resident coverage of the stream executor.
STREAM_RESIDENT_STAGES: frozenset[PipelineStage] = frozenset(
    {
        PipelineStage.PRE_CORRECTION,
        PipelineStage.ACCUMULATION,
        PipelineStage.RESTORATION,
        PipelineStage.UPSCALE,
        PipelineStage.FFT_FILTER,
    }
)


# [SP_PO_02_10] ValidateNumericalEquivalence — compare an accelerated stage output against
# its CPU reference and apply the on_failure policy. Returns (report-tuple, use_accel):
#   - (max_abs_diff, passed): the per-stage diff and whether it is within tolerance
#   - use_accel: whether the caller should keep the accelerated result (False only for
#     FALLBACK on a failed check). RAISE raises NUMERICAL_DIVERGENCE on failure.
def validate_numerical_equivalence(
    stage: PipelineStage,
    cpu_output: np.ndarray,
    accel_output: np.ndarray,
    cfg: NumericalValidationConfig,
) -> tuple[float, bool, bool]:
    diff = float(np.max(np.abs(cpu_output.astype(np.float32) - accel_output.astype(np.float32))))
    passed = diff <= cfg.float_tolerance
    if passed:
        return diff, True, True
    if cfg.on_failure is NumericalValidationFailureAction.RAISE:
        raise WebcamUpscaleError(
            "NUMERICAL_DIVERGENCE",
            f"{stage.value} accelerated output diverged from CPU by {diff:.3e}",
            details={"stage": stage.value, "max_abs_diff": diff, "tolerance": cfg.float_tolerance},
        )
    if cfg.on_failure is NumericalValidationFailureAction.FALLBACK:
        logger.warning(
            "%s diverged by %.3e > %.3e; using CPU result (FALLBACK)",
            stage.value, diff, cfg.float_tolerance,
        )
        return diff, False, False
    logger.warning(
        "%s diverged by %.3e > %.3e (WARN; keeping accelerated result)",
        stage.value, diff, cfg.float_tolerance,
    )
    return diff, False, True
