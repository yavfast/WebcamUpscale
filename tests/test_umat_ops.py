"""[PL_PO Phase 5b] [SP_PO_02_02/02_10] UMat hot-path dispatch + numerical validation.

OpenCL-dependent equivalence tests skip cleanly on headless/no-GPU CI (SP_PO_05_03
"degradation without GPU"); the dispatch/fallback/validation logic is exercised
regardless.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from webcam_upscale.acceleration import (
    EffectivePlan,
    clamp_plan_to_implemented,
    validate_numerical_equivalence,
)
from webcam_upscale.exceptions import WebcamUpscaleError
from webcam_upscale.models import (
    AccumulationConfig,
    AccumulationStrategy,
    GpuAccelerationConfig,
    GpuCapabilities,
    GpuMode,
    NumericalValidationConfig,
    NumericalValidationFailureAction,
    OptimizationConfig,
    PipelineConfig,
    PipelineMode,
    PipelineStage,
    StageBackend,
    UpscaleConfig,
    UpscaleMethod,
)
from webcam_upscale.models import FrameSourceConfig, FrameSourceType
from webcam_upscale.pipeline import run_pipeline
from webcam_upscale.umat_ops import StageOps, UMatOps, make_ops, run_with_cpu_fallback

_HAS_OPENCL = cv2.ocl.haveOpenCL()
_needs_opencl = pytest.mark.skipif(not _HAS_OPENCL, reason="OpenCL/UMat backend unavailable")


# --- StageOps (CPU identity) ------------------------------------------------

def test_stage_ops_cpu_is_identity_transfer() -> None:
    ops = StageOps()
    arr = np.random.default_rng(0).random((16, 16, 3), dtype=np.float32)
    assert ops.to_device(arr) is arr
    assert ops.to_host(arr) is arr
    assert ops.backend is StageBackend.CPU
    assert ops.upload_count == 0 and ops.readback_count == 0


def test_stage_ops_cpu_resize_matches_cv2() -> None:
    ops = StageOps()
    arr = np.random.default_rng(1).random((16, 16, 3), dtype=np.float32)
    out = ops.to_host(ops.resize(ops.to_device(arr), (32, 32), cv2.INTER_CUBIC))
    ref = cv2.resize(arr, (32, 32), interpolation=cv2.INTER_CUBIC)
    assert np.array_equal(out, ref)


def test_make_ops_selects_backend() -> None:
    assert isinstance(make_ops(StageBackend.CPU), StageOps)
    assert isinstance(make_ops(StageBackend.CPU_PARALLEL), StageOps)
    assert isinstance(make_ops(StageBackend.UMAT), UMatOps)


# --- UMatOps equivalence + counters (OpenCL) --------------------------------

@_needs_opencl
def test_umat_resize_equivalent_to_cpu() -> None:
    ops = UMatOps()
    arr = np.random.default_rng(2).random((48, 48, 3), dtype=np.float32)
    out = ops.to_host(ops.resize(ops.to_device(arr), (96, 96), cv2.INTER_LANCZOS4))
    ref = cv2.resize(arr, (96, 96), interpolation=cv2.INTER_LANCZOS4)
    assert out.shape == ref.shape
    assert float(np.max(np.abs(out - ref))) <= 1e-4
    assert ops.upload_count == 1 and ops.readback_count == 1
    assert ops.transfer_ms >= 0.0


@_needs_opencl
def test_umat_warp_affine_equivalent_to_cpu() -> None:
    ops = UMatOps()
    arr = np.random.default_rng(3).random((48, 48, 3), dtype=np.float32)
    matrix = np.array([[1.0, 0.0, 1.5], [0.0, 1.0, -2.0]], dtype=np.float32)
    out = ops.to_host(
        ops.warp_affine(ops.to_device(arr), matrix, (48, 48), cv2.INTER_LANCZOS4, cv2.BORDER_REPLICATE)
    )
    ref = cv2.warpAffine(arr, matrix, (48, 48), flags=cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REPLICATE)
    assert float(np.max(np.abs(out - ref))) <= 1e-4


@_needs_opencl
def test_umat_dft_roundtrip_equivalent_to_cpu() -> None:
    ops = UMatOps()
    arr = np.ascontiguousarray(np.random.default_rng(4).random((32, 32), dtype=np.float32))
    spectrum = ops.to_host(ops.dft(ops.to_device(arr), cv2.DFT_COMPLEX_OUTPUT))
    ref = cv2.dft(arr, flags=cv2.DFT_COMPLEX_OUTPUT)
    assert float(np.max(np.abs(spectrum - ref))) <= 1e-3


# --- CPU fallback (SP_PO_02_02) ---------------------------------------------

def test_run_with_cpu_fallback_cpu_backend_passthrough() -> None:
    result, ops = run_with_cpu_fallback(StageBackend.CPU, lambda o: ("ok", o))
    assert result == ("ok", ops)
    assert ops.backend is StageBackend.CPU


def test_run_with_cpu_fallback_recovers_from_cv2_error() -> None:
    calls = {"n": 0}

    def run(ops: StageOps) -> str:
        calls["n"] += 1
        if isinstance(ops, UMatOps):
            raise cv2.error("simulated OpenCL failure")
        return "cpu-result"

    if not _HAS_OPENCL:
        # make_ops returns CPU ops → no UMAT attempt, runs once on CPU.
        result, ops = run_with_cpu_fallback(StageBackend.UMAT, run)
        assert result == "cpu-result"
        return
    result, ops = run_with_cpu_fallback(StageBackend.UMAT, run)
    assert result == "cpu-result"
    assert isinstance(ops, StageOps) and not isinstance(ops, UMatOps)
    assert calls["n"] == 2  # UMAT attempt raised, CPU retry succeeded


# --- validate_numerical_equivalence (SP_PO_02_10) ---------------------------

def _cfg(action: NumericalValidationFailureAction, tol: float = 1e-4) -> NumericalValidationConfig:
    return NumericalValidationConfig(enabled=True, float_tolerance=tol, on_failure=action)


def test_validate_pass_keeps_accel() -> None:
    a = np.zeros((8, 8), dtype=np.float32)
    b = a + 1e-6
    diff, passed, use_accel = validate_numerical_equivalence(
        PipelineStage.UPSCALE, a, b, _cfg(NumericalValidationFailureAction.WARN)
    )
    assert passed and use_accel and diff <= 1e-4


def test_validate_warn_keeps_accel_on_divergence() -> None:
    a = np.zeros((8, 8), dtype=np.float32)
    b = a + 1.0
    diff, passed, use_accel = validate_numerical_equivalence(
        PipelineStage.UPSCALE, a, b, _cfg(NumericalValidationFailureAction.WARN)
    )
    assert not passed and use_accel and diff == pytest.approx(1.0)


def test_validate_fallback_drops_accel_on_divergence() -> None:
    a = np.zeros((8, 8), dtype=np.float32)
    b = a + 1.0
    _diff, passed, use_accel = validate_numerical_equivalence(
        PipelineStage.RESTORATION, a, b, _cfg(NumericalValidationFailureAction.FALLBACK)
    )
    assert not passed and not use_accel


def test_validate_raise_on_divergence() -> None:
    a = np.zeros((8, 8), dtype=np.float32)
    b = a + 1.0
    with pytest.raises(WebcamUpscaleError) as exc:
        validate_numerical_equivalence(
            PipelineStage.ACCUMULATION, a, b, _cfg(NumericalValidationFailureAction.RAISE)
        )
    assert exc.value.code == "NUMERICAL_DIVERGENCE"


# --- clamp_plan_to_implemented (Phase 5b RESIDENT degradation) --------------

def _plan_with(backend: StageBackend) -> EffectivePlan:
    plan = EffectivePlan()
    plan.per_stage_backend[PipelineStage.UPSCALE] = backend
    return plan


def test_clamp_resident_to_umat_when_opencl() -> None:
    caps = GpuCapabilities(opencl_available=True)
    plan = clamp_plan_to_implemented(_plan_with(StageBackend.RESIDENT), caps)
    assert plan.per_stage_backend[PipelineStage.UPSCALE] is StageBackend.UMAT


def test_clamp_resident_to_cpu_without_opencl() -> None:
    caps = GpuCapabilities(opencl_available=False)
    plan = clamp_plan_to_implemented(_plan_with(StageBackend.RESIDENT), caps)
    assert plan.per_stage_backend[PipelineStage.UPSCALE] is StageBackend.CPU


def test_clamp_leaves_umat_and_cpu_untouched() -> None:
    caps = GpuCapabilities(opencl_available=True)
    plan = EffectivePlan()
    plan.per_stage_backend[PipelineStage.UPSCALE] = StageBackend.UMAT
    plan.per_stage_backend[PipelineStage.RESTORATION] = StageBackend.CPU
    clamp_plan_to_implemented(plan, caps)
    assert plan.per_stage_backend[PipelineStage.UPSCALE] is StageBackend.UMAT
    assert plan.per_stage_backend[PipelineStage.RESTORATION] is StageBackend.CPU


# --- pipeline-level UMAT wiring (SP_PO_02_02 transparency) -------------------

def _umat_config(directory: Path) -> PipelineConfig:
    return PipelineConfig(
        mode=PipelineMode.TEMPORAL_ONLY,
        source=FrameSourceConfig(
            type=FrameSourceType.DIRECTORY, directory_path=str(directory), max_frames=4
        ),
        accumulation=AccumulationConfig(
            strategy=AccumulationStrategy.SUBPIXEL, frame_count=4
        ),
        upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
        optimization=OptimizationConfig(gpu=GpuAccelerationConfig(mode=GpuMode.UMAT)),
    )


@_needs_opencl
def test_pipeline_umat_equivalent_to_cpu(synthetic_directory: Path, tmp_path: Path) -> None:
    cpu_cfg = _umat_config(synthetic_directory)
    cpu_cfg = cpu_cfg.model_copy(update={"optimization": None})
    umat_cfg = _umat_config(synthetic_directory)

    cpu = run_pipeline(cpu_cfg, output_dir=tmp_path / "cpu")
    umat = run_pipeline(umat_cfg, output_dir=tmp_path / "umat")

    assert cpu.upscale_result is not None and umat.upscale_result is not None
    diff = float(np.max(np.abs(cpu.upscale_result.image - umat.upscale_result.image)))
    assert diff <= 1e-3  # OpenCL FP divergence within SP_PO_05_02 tolerance


@_needs_opencl
def test_pipeline_umat_tags_backend_and_transfers(synthetic_directory: Path, tmp_path: Path) -> None:
    result = run_pipeline(_umat_config(synthetic_directory), output_dir=tmp_path / "umat-timing")
    assert result.timing is not None
    upscale = next(t for t in result.timing.stages if t.stage == PipelineStage.UPSCALE)
    assert upscale.backend is StageBackend.UMAT
    # UMAT stages perform real CPU↔GPU transfers.
    assert result.timing.upload_count >= 1 and result.timing.readback_count >= 1
    assert result.timing.total_transfer_ms >= 0.0


@_needs_opencl
def test_stream_umat_equivalent_to_cpu() -> None:
    """Stream loop honours optimization.gpu.mode (DeBlur + Upscale) — transparent to CPU."""
    from webcam_upscale.models import (
        DeblurMethod,
        Frame,
        FrameSourceConfig,
        FrameSourceType,
        PipelineStageFlags,
        PSFEstimationMethod,
        RestorationConfig,
        StreamConfig,
    )
    from webcam_upscale.streaming import _StreamContext

    def run_once(gpu_mode):
        cfg = PipelineConfig(
            source=FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=0),
            stages=PipelineStageFlags(
                camera_config=False, pre_correction=False, motion_analysis=False,
                accumulation=False, deblur=True, upscale=True,
                fft_filter=False, ai_correction=False,
            ),
            restoration=RestorationConfig(
                enabled=True, deblur_method=DeblurMethod.WIENER,
                psf_estimation=PSFEstimationMethod.GAUSSIAN, psf_kernel_size=15,
            ),
            upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
            stream=StreamConfig(enabled=True),
            optimization=(
                None if gpu_mode is None
                else OptimizationConfig(gpu=GpuAccelerationConfig(mode=gpu_mode))
            ),
        )
        ctx = _StreamContext("t", cfg, None)
        rng = np.random.default_rng(0)
        px = (np.clip(cv2.GaussianBlur(rng.random((64, 64, 3)).astype(np.float32), (0, 0), 1.8), 0, 1) * 255).astype(np.uint8)
        ctx.input_queue.put(Frame(pixels=px, width=64, height=64, channels=3, timestamp=0.0, source_id="t"))
        ctx.input_queue.put(None)
        ctx._stop_event.set()
        ctx._processing_loop()
        img, _ = ctx.output_buffer.read()
        assert img is not None
        return img

    cpu = run_once(None)
    umat = run_once(GpuMode.UMAT)
    assert cpu.shape == umat.shape
    assert float(np.max(np.abs(cpu - umat))) <= 1e-3


def test_stream_records_stage_timings() -> None:
    """Stream loop populates EMA per-stage timings (CPU backend; no OpenCL needed)."""
    from webcam_upscale.models import (
        DeblurMethod,
        Frame,
        FrameSourceConfig,
        FrameSourceType,
        PipelineStageFlags,
        PSFEstimationMethod,
        RestorationConfig,
        StreamConfig,
    )
    from webcam_upscale.streaming import _StreamContext

    cfg = PipelineConfig(
        source=FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=0),
        stages=PipelineStageFlags(
            camera_config=False, pre_correction=False, motion_analysis=False,
            accumulation=False, deblur=True, upscale=True,
            fft_filter=False, ai_correction=False,
        ),
        restoration=RestorationConfig(
            enabled=True, deblur_method=DeblurMethod.WIENER,
            psf_estimation=PSFEstimationMethod.GAUSSIAN, psf_kernel_size=15,
        ),
        upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
        stream=StreamConfig(enabled=True),
    )
    ctx = _StreamContext("t", cfg, None)
    px = (np.random.default_rng(0).random((64, 64, 3)) * 255).astype(np.uint8)
    ctx.input_queue.put(Frame(pixels=px, width=64, height=64, channels=3, timestamp=0.0, source_id="t"))
    ctx.input_queue.put(None)
    ctx._stop_event.set()
    ctx._processing_loop()

    timings = ctx.stats.stage_timings
    assert "deblur" in timings and "upscale" in timings
    assert timings["upscale"]["backend"] == "CPU"  # no optimization → CPU
    assert timings["deblur"]["ms"] >= 0.0


@_needs_opencl
def test_pipeline_umat_validation_report(synthetic_directory: Path, tmp_path: Path) -> None:
    cfg = _umat_config(synthetic_directory)
    cfg = cfg.model_copy(
        update={
            "optimization": OptimizationConfig(
                gpu=GpuAccelerationConfig(mode=GpuMode.UMAT),
                numerical_validation=NumericalValidationConfig(enabled=True, float_tolerance=1e-3),
            )
        }
    )
    result = run_pipeline(cfg, output_dir=tmp_path / "umat-validate")
    assert result.validation is not None
    assert result.validation.passed
    assert PipelineStage.UPSCALE in result.validation.per_stage
