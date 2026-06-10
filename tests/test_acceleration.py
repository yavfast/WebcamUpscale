"""[PL_PO Phase 5a] [SP_PO_02_01/02_09/04_01] GPU capability query + plan resolution."""

from __future__ import annotations

import pytest

from webcam_upscale.acceleration import query_gpu_capabilities, resolve_acceleration_plan
from webcam_upscale.exceptions import WebcamUpscaleError
from webcam_upscale.models import (
    CpuParallelismConfig,
    GpuAccelerationConfig,
    GpuCapabilities,
    GpuMode,
    GpuStageBackend,
    OptimizationConfig,
    ParallelGrain,
    PipelineStage,
    ShaderRuntimeType,
    StageBackend,
)


def _caps(opencl=False, compute=False, runtime=ShaderRuntimeType.COMPAT) -> GpuCapabilities:
    return GpuCapabilities(
        opencl_available=opencl, compute_shaders=compute, best_runtime=runtime
    )


def _opt(mode=GpuMode.OFF, *, per_stage=None, allow_fallback=True, cpu_enabled=False, grain=ParallelGrain.AUTO):
    return OptimizationConfig(
        cpu_parallelism=CpuParallelismConfig(enabled=cpu_enabled, default_grain=grain),
        gpu=GpuAccelerationConfig(
            mode=mode, per_stage=per_stage or {}, allow_fallback=allow_fallback
        ),
    )


# --- query_gpu_capabilities (SP_PO_02_09) ----------------------------------


def test_query_gpu_capabilities_never_raises_and_typed():
    caps = query_gpu_capabilities(force=True)
    assert isinstance(caps, GpuCapabilities)
    assert isinstance(caps.opencl_available, bool)
    assert isinstance(caps.compute_shaders, bool)
    # best_runtime is always a valid enum; COMPAT when nothing better is present.
    assert caps.best_runtime in set(ShaderRuntimeType)


def test_query_gpu_capabilities_is_cached():
    a = query_gpu_capabilities(force=True)
    b = query_gpu_capabilities()
    assert a is b  # same cached instance


# --- resolve_acceleration_plan (SP_PO_02_01 / 04_01) -----------------------


def test_mode_off_all_cpu():
    plan = resolve_acceleration_plan(_opt(GpuMode.OFF), _caps(opencl=True, compute=True))
    assert set(plan.per_stage_backend.values()) == {StageBackend.CPU}


def test_mode_off_with_cpu_parallel_becomes_cpu_parallel():
    plan = resolve_acceleration_plan(
        _opt(GpuMode.OFF, cpu_enabled=True, grain=ParallelGrain.TILE),
        _caps(opencl=True),
    )
    acc = plan.per_stage_backend[PipelineStage.ACCUMULATION]
    assert acc is StageBackend.CPU_PARALLEL
    assert plan.per_stage_grain[PipelineStage.ACCUMULATION] is ParallelGrain.TILE


def test_mode_umat_with_opencl():
    plan = resolve_acceleration_plan(_opt(GpuMode.UMAT), _caps(opencl=True))
    assert set(plan.per_stage_backend.values()) == {StageBackend.UMAT}


def test_mode_umat_no_opencl_falls_back_to_cpu():
    plan = resolve_acceleration_plan(_opt(GpuMode.UMAT, allow_fallback=True), _caps(opencl=False))
    assert set(plan.per_stage_backend.values()) == {StageBackend.CPU}


def test_mode_umat_no_opencl_no_fallback_raises():
    with pytest.raises(WebcamUpscaleError) as exc:
        resolve_acceleration_plan(_opt(GpuMode.UMAT, allow_fallback=False), _caps(opencl=False))
    assert exc.value.code == "GPU_BACKEND_UNAVAILABLE"


# [SP_PO_04_01 reworked 6.0] RESIDENT lives in the OpenCL/UMat zone (PL_PO_DEC_03):
# negotiation keys on opencl_available, NOT compute_shaders (those only gate the
# shader-runtime upscale opt-out). The per-resolution dft self-test is applied later
# by the stream executor.
def test_mode_auto_prefers_resident_then_cpu():
    with_opencl = _caps(opencl=True, compute=False)
    assert resolve_acceleration_plan(_opt(GpuMode.AUTO), with_opencl).per_stage_backend[
        PipelineStage.UPSCALE
    ] is StageBackend.RESIDENT
    none = _caps(opencl=False, compute=False)
    assert resolve_acceleration_plan(_opt(GpuMode.AUTO), none).per_stage_backend[
        PipelineStage.UPSCALE
    ] is StageBackend.CPU


def test_mode_resident_ignores_compute_shaders_requires_opencl():
    plan = resolve_acceleration_plan(
        _opt(GpuMode.RESIDENT, allow_fallback=True), _caps(opencl=True, compute=False)
    )
    assert set(plan.per_stage_backend.values()) == {StageBackend.RESIDENT}
    degraded = resolve_acceleration_plan(
        _opt(GpuMode.RESIDENT, allow_fallback=True),
        _caps(opencl=False, compute=True, runtime=ShaderRuntimeType.OPENGL_GLSL),
    )
    assert set(degraded.per_stage_backend.values()) == {StageBackend.CPU}


def test_mode_resident_no_fallback_raises_without_opencl():
    with pytest.raises(WebcamUpscaleError) as exc:
        resolve_acceleration_plan(
            _opt(GpuMode.RESIDENT, allow_fallback=False), _caps(opencl=False, compute=True)
        )
    assert exc.value.code == "GPU_BACKEND_UNAVAILABLE"


def test_per_stage_override_cpu_while_mode_umat():
    opt = _opt(GpuMode.UMAT, per_stage={PipelineStage.MOTION: GpuStageBackend.CPU})
    plan = resolve_acceleration_plan(opt, _caps(opencl=True))
    assert plan.per_stage_backend[PipelineStage.MOTION] is StageBackend.CPU
    assert plan.per_stage_backend[PipelineStage.UPSCALE] is StageBackend.UMAT


def test_mode_off_with_explicit_per_stage_warns(caplog):
    # [SP_PO_03_01] mode==OFF + explicit per_stage → ignored, with a warning.
    opt = _opt(GpuMode.OFF, per_stage={PipelineStage.UPSCALE: GpuStageBackend.UMAT})
    with caplog.at_level("WARNING"):
        plan = resolve_acceleration_plan(opt, _caps(opencl=True))
    assert plan.per_stage_backend[PipelineStage.UPSCALE] is StageBackend.CPU
    assert any("mode is OFF" in r.message for r in caplog.records)


def test_mode_off_no_overrides_no_warning(caplog):
    with caplog.at_level("WARNING"):
        resolve_acceleration_plan(_opt(GpuMode.OFF), _caps())
    assert not any("mode is OFF" in r.message for r in caplog.records)


def test_vram_budget_validation():
    with pytest.raises(ValueError):
        GpuAccelerationConfig(vram_budget_mb=32)
    GpuAccelerationConfig(vram_budget_mb=64)  # ok
    GpuAccelerationConfig(vram_budget_mb=None)  # ok
