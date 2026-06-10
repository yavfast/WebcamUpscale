"""[PL_PO Phase 5b] [SP_PO_02_02/02_10] UMat hot-path dispatch + numerical validation.

OpenCL-dependent equivalence tests skip cleanly on headless/no-GPU CI (SP_PO_05_03
"degradation without GPU"); the dispatch/fallback/validation logic is exercised
regardless.
"""

from __future__ import annotations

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
    GpuAccelerationConfig,
    GpuCapabilities,
    GpuMode,
    NumericalValidationConfig,
    NumericalValidationFailureAction,
    OptimizationConfig,
    PipelineConfig,
    PipelineStage,
    StageBackend,
    UpscaleConfig,
    UpscaleMethod,
)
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


# --- stream-level UMAT wiring (SP_PO_02_02 transparency) ---------------------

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


# --- [PL_PO Phase 6a] Resident-chain op vocabulary: CPU == UMat equivalence ---

def _rng_frame(seed: int, shape: tuple = (48, 64, 3)) -> np.ndarray:
    return np.random.default_rng(seed).random(shape, dtype=np.float32)


def _run_both(op_name: str, *args_builders) -> tuple[np.ndarray, np.ndarray]:
    """Run an op on StageOps and UMatOps with identical inputs; return both host results."""
    results = []
    for ops in (StageOps(), UMatOps()):
        args = [b(ops) for b in args_builders]
        out = getattr(ops, op_name)(*args)
        if isinstance(out, (list, tuple)):
            out = ops.merge([c for c in out])
        results.append(ops.to_host(out))
    return results[0], results[1]


_VOCAB_CASES = [
    ("add", lambda o: o.to_device(_rng_frame(10)), lambda o: o.to_device(_rng_frame(11))),
    ("subtract", lambda o: o.to_device(_rng_frame(12)), lambda o: o.to_device(_rng_frame(13))),
    ("multiply", lambda o: o.to_device(_rng_frame(14)), lambda o: o.to_device(_rng_frame(15))),
    ("divide", lambda o: o.to_device(_rng_frame(16)), lambda o: o.to_device(_rng_frame(17) + 0.5)),
    ("log", lambda o: o.to_device(_rng_frame(18) + 0.1),),
    ("exp", lambda o: o.to_device(_rng_frame(19)),),
    ("elem_min", lambda o: o.to_device(_rng_frame(20)), lambda o: o.to_device(_rng_frame(21))),
    ("elem_max", lambda o: o.to_device(_rng_frame(22)), lambda o: o.to_device(_rng_frame(23))),
]


@_needs_opencl
@pytest.mark.parametrize("case", _VOCAB_CASES, ids=lambda c: c[0])
def test_vocab_op_cpu_umat_equivalence(case) -> None:
    cpu, gpu = _run_both(case[0], *case[1:])
    assert np.max(np.abs(cpu.astype(np.float64) - gpu.astype(np.float64))) <= 1e-6


@_needs_opencl
def test_vocab_add_weighted_equivalence() -> None:
    a, b = _rng_frame(30), _rng_frame(31)
    cpu = StageOps().add_weighted(a, 0.8, b, 0.2, 0.01)
    ops = UMatOps()
    gpu = ops.to_host(ops.add_weighted(ops.to_device(a), 0.8, ops.to_device(b), 0.2, 0.01))
    assert np.max(np.abs(cpu - gpu)) <= 1e-6


@_needs_opencl
def test_vocab_copy_to_mask_equivalence() -> None:
    src, dst = _rng_frame(32), _rng_frame(33)
    mask = ((np.random.default_rng(34).random((48, 64)) > 0.5) * 255).astype(np.uint8)
    cpu_dst = dst.copy()
    StageOps().copy_to(src, mask, cpu_dst)
    ops = UMatOps()
    gpu_dst = ops.to_device(dst.copy())
    ops.copy_to(ops.to_device(src), ops.to_device(mask), gpu_dst)
    assert np.max(np.abs(cpu_dst - ops.to_host(gpu_dst))) <= 1e-6


@_needs_opencl
def test_vocab_lut_equivalence_bit_exact() -> None:
    src = (np.random.default_rng(35).random((48, 64, 3)) * 255).astype(np.uint8)
    table = np.clip(np.rint(np.linspace(0, 255, 256) ** 1.1 / 255 ** 0.1), 0, 255).astype(np.uint8)
    cpu = StageOps().lut(src, table)
    ops = UMatOps()
    gpu = ops.to_host(ops.lut(ops.to_device(src), table))
    assert np.array_equal(cpu, gpu)


@_needs_opencl
def test_vocab_cvt_color_split_merge_equivalence() -> None:
    frame = _rng_frame(36)
    cpu_ops = StageOps()
    cpu = cpu_ops.merge(cpu_ops.split(cpu_ops.cvt_color(frame, cv2.COLOR_RGB2YCrCb)))
    ops = UMatOps()
    gpu = ops.to_host(ops.merge(ops.split(ops.cvt_color(ops.to_device(frame), cv2.COLOR_RGB2YCrCb))))
    assert np.max(np.abs(cpu - gpu)) <= 1e-6


@_needs_opencl
def test_vocab_convert_to_uint8_bit_exact() -> None:
    frame = _rng_frame(37)
    cpu = StageOps().convert_to(frame, cv2.CV_8UC3, alpha=255.0)
    ops = UMatOps()
    gpu = ops.to_host(ops.convert_to(ops.to_device(frame), cv2.CV_8UC3, alpha=255.0))
    ref = np.clip(np.rint(frame * 255.0), 0, 255).astype(np.uint8)
    assert cpu.dtype == np.uint8
    assert np.array_equal(cpu, ref)
    assert np.array_equal(gpu, cpu)


@_needs_opencl
def test_vocab_bilateral_filter_equivalence() -> None:
    plane = _rng_frame(38, (48, 64))
    cpu = StageOps().bilateral_filter(plane, 5, 0.1, 5.0)
    ops = UMatOps()
    gpu = ops.to_host(ops.bilateral_filter(ops.to_device(plane), 5, 0.1, 5.0))
    assert np.max(np.abs(cpu - gpu)) <= 1e-4  # filter accumulation order differs on GPU


@_needs_opencl
def test_vocab_clip01_multichannel_matches_np_clip() -> None:
    # Regression: cv2.min(src, bare_scalar) on a 3-channel image fills only the FIRST
    # channel of the implicit Scalar — channels 2-3 get min(x, 0) and are zeroed.
    # clip01 uses full 4-tuple scalars; must equal np.clip on every channel.
    frame = (_rng_frame(40) - 0.25) * 2.0  # values in [-0.5, 1.5] — both clip sides hit
    ref = np.clip(frame, 0.0, 1.0)
    cpu = StageOps().clip01(frame)
    ops = UMatOps()
    gpu = ops.to_host(ops.clip01(ops.to_device(frame)))
    assert np.array_equal(cpu, ref)
    assert np.array_equal(gpu, ref)
