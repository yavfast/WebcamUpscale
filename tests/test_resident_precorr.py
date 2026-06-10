"""[PL_PO Phase 6d] [C_PO_DEC_04] Resident pre-correction port tests.

The estimate/apply split must reproduce `pre_correct_image` within 1/255 per
element (the stage's display tolerance — gate from the PL_PO 6d row), step the
shared throttle/smoothing state exactly once per frame, and run identically on
the CPU and UMat backends. OpenCL-dependent tests skip cleanly without a GPU.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from webcam_upscale.models import (
    FrameSourceConfig,
    FrameSourceType,
    NoiseDetectionConfig,
    PipelineConfig,
    PipelineStageFlags,
    PreCorrectionConfig,
)
from webcam_upscale.noise_detection import AdaptiveDefectState, detect_and_correct_noise
from webcam_upscale.pre_correction import (
    apply_correction_plan,
    estimate_pre_correction,
    pre_correct_image,
)
from webcam_upscale.resident import ResidentChainExecutor
from webcam_upscale.umat_ops import StageOps, UMatOps

_HAS_OPENCL = cv2.ocl.haveOpenCL()
_needs_opencl = pytest.mark.skipif(not _HAS_OPENCL, reason="OpenCL/UMat backend unavailable")

GATE = 1.0 / 255.0


def _frame(seed: int = 0, shape: tuple[int, int, int] = (96, 128, 3), hot: int = 12) -> np.ndarray:
    rng = np.random.default_rng(seed)
    img = np.clip(0.42 + 0.18 * rng.standard_normal(shape), 0.0, 1.0)
    img += rng.normal(0.0, 0.012, shape)
    img = np.clip(img, 0.0, 1.0).astype(np.float32)
    ys, xs = rng.integers(0, shape[0], hot), rng.integers(0, shape[1], hot)
    img[ys, xs] = 1.0
    return img


def _dark_frame_img(seed: int = 0, shape: tuple[int, int, int] = (96, 128, 3)) -> np.ndarray:
    """Low-light scene (mean ~0.05) with near-black single-channel chroma-noise
    pixels — the regime where the reference tone-gain LUT crushes L < half a
    bucket to black while the raw analytic gain would lift them ~60x (review
    2026-06-10 #1; the gain must be evaluated on reference-grid-quantized luma)."""
    rng = np.random.default_rng(seed)
    img = np.clip(0.05 + 0.03 * rng.standard_normal(shape), 0.0, 1.0).astype(np.float32)
    n = 40
    ys, xs = rng.integers(0, shape[0], n), rng.integers(0, shape[1], n)
    img[ys, xs] = 0.0
    img[ys, xs, rng.integers(0, 3, n)] = 1.0 / 255.0  # pure-chroma near-black noise
    return img


def _calibration(shape=(96, 128, 3)):
    rng = np.random.default_rng(99)
    flat = np.clip(rng.normal(1.0, 0.05, shape), 0.7, 1.3).astype(np.float32)
    dark = np.clip(rng.normal(0.01, 0.005, shape), 0.0, 0.05).astype(np.float32)
    return dark, flat


def _cfg(
    wb=True, tone=True, levels=True, ev=0.0, noise=True, banding=False,
    interval=4, smoothing=0.0,
) -> PreCorrectionConfig:
    return PreCorrectionConfig(
        enabled=True, white_balance=wb, gamma_correction=tone, auto_levels=levels,
        exposure_compensation=ev, param_smoothing=smoothing,
        noise_detection=NoiseDetectionConfig(
            enabled=noise, adaptive_detection=noise, banding_correction=banding,
            adaptive_detection_interval=interval, banding_refresh_interval=interval,
            dark_frame_subtraction=True, flat_field_correction=True,
        ) if noise else None,
    )


def _run_both(cfg, frames, dark=None, mask=None, flat=None):
    """Run the reference and the estimate/apply split over a frame sequence with
    independent-but-identical states; yield (ref_result, plan, applied) per frame."""
    st_ref, st_new = AdaptiveDefectState(), AdaptiveDefectState()
    par_ref, par_new = {}, {}
    for f in frames:
        ref = pre_correct_image(
            f, cfg, dark, mask, flat, detection_state=st_ref, param_state=par_ref,
        )
        plan = estimate_pre_correction(
            f, cfg, dark, mask, flat, detection_state=st_new, param_state=par_new,
        )
        out = apply_correction_plan(StageOps(), plan.frame.copy(), plan)
        yield ref, plan, out


# --- CPU equivalence vs the reference path -------------------------------------------

@pytest.mark.parametrize(
    "cfg",
    [
        _cfg(),                                     # live default mix
        _cfg(banding=True),                         # + banding cache deferral
        _cfg(ev=0.5, banding=True),                 # + exposure shoulder
        _cfg(wb=False, tone=True, levels=False),    # tone only
        _cfg(wb=True, tone=False, levels=False),    # WB only
        _cfg(wb=False, tone=False, levels=True),    # levels only
        _cfg(noise=False),                          # corrections without noise stage
        _cfg(smoothing=0.6),                        # param smoothing engaged
    ],
    ids=["default", "banding", "exposure", "tone", "wb", "levels", "no-noise", "smoothing"],
)
def test_estimate_apply_matches_reference(cfg) -> None:
    dark, flat = _calibration()
    frames = [_frame(seed=i) for i in range(2 * 4 + 1)]  # spans 2 refresh cycles
    for i, (ref, plan, out) in enumerate(_run_both(cfg, frames, dark, None, flat)):
        diff = float(np.abs(out - ref.image).max())
        assert diff <= GATE, f"frame {i}: {diff} > 1/255"
        assert out.dtype == np.float32 and out.min() >= 0.0 and out.max() <= 1.0


@pytest.mark.parametrize("gamma_target", [1.0, 0.5])
def test_estimate_apply_matches_reference_on_dark_scenes(gamma_target: float) -> None:
    # lut-perf-safety §4: the equivalence test must include a representative dark
    # frame — this is where the adaptive tone lift engages (p_eff < 1) and where
    # the unquantized analytic gain diverged (0.23..0.61 measured in review).
    cfg = _cfg().model_copy(update={"gamma_target": gamma_target})
    dark, flat = _calibration()
    frames = [_dark_frame_img(seed=i) for i in range(6)]
    for i, (ref, plan, out) in enumerate(_run_both(cfg, frames, dark, None, flat)):
        diff = float(np.abs(out - ref.image).max())
        assert diff <= GATE, f"dark frame {i}: {diff} > 1/255"


@_needs_opencl
@pytest.mark.parametrize("gamma_target", [1.0, 0.5])
def test_umat_apply_matches_reference_on_dark_scenes(gamma_target: float) -> None:
    cfg = _cfg().model_copy(update={"gamma_target": gamma_target})
    st_ref, st_new = AdaptiveDefectState(), AdaptiveDefectState()  # lockstep throttling
    for i in range(4):
        f = _dark_frame_img(seed=i)
        ref = pre_correct_image(f, cfg, detection_state=st_ref, param_state={})
        plan = estimate_pre_correction(f, cfg, detection_state=st_new, param_state={})
        ops = UMatOps()
        gpu = ops.to_host(apply_correction_plan(ops, ops.to_device(plan.frame), plan))
        assert float(np.abs(gpu - ref.image).max()) <= GATE


def test_estimated_params_equal_reference_params() -> None:
    # The prelude replays the reference's own subsample math — the published
    # parameters (WB gains, applied gamma) must match exactly, not just the output.
    cfg = _cfg(banding=True)
    dark, flat = _calibration()
    for ref, plan, _ in _run_both(cfg, [_frame(seed=i) for i in range(6)], dark, None, flat):
        assert ref.white_balance_gains == pytest.approx(plan.wb_gains, abs=1e-7)
        assert ref.applied_gamma == pytest.approx(plan.applied_gamma, abs=1e-7)


def test_state_steps_once_and_matches_reference_schedule() -> None:
    # estimate_pre_correction must advance the throttle state exactly like the
    # reference: same frame_index, same cached coords, same banding generation use.
    cfg = _cfg(banding=True, interval=3)
    dark, flat = _calibration()
    st_ref, st_new = AdaptiveDefectState(), AdaptiveDefectState()
    for i in range(7):
        f = _frame(seed=i)
        pre_correct_image(f, cfg, dark, None, flat, detection_state=st_ref, param_state={})
        estimate_pre_correction(f, cfg, dark, None, flat, detection_state=st_new, param_state={})
        assert st_new.frame_index == st_ref.frame_index == i + 1
        assert st_new.defect_coords is not None and st_ref.defect_coords is not None
        for (ya, xa), (yb, xb) in zip(st_ref.defect_coords, st_new.defect_coords):
            assert np.array_equal(ya, yb) and np.array_equal(xa, xb)


def test_param_smoothing_state_compatible_across_paths() -> None:
    # Hot-switching gpuMode mid-stream hands the SAME param_state dict to either
    # path — smoothing keys must line up so the EMA continues seamlessly.
    cfg = _cfg(smoothing=0.5)
    state = AdaptiveDefectState()
    params: dict = {}
    pre_correct_image(_frame(seed=0), cfg, detection_state=state, param_state=params)
    keys_ref = set(params)
    estimate_pre_correction(_frame(seed=1), cfg, detection_state=state, param_state=params)
    assert set(params) == keys_ref


def test_deferred_noise_ops_returned_and_image_partial() -> None:
    # On a throttled frame with flat+banding, the noise stage defers both to the
    # caller; applying them reproduces the non-deferred output within float noise.
    cfg_n = NoiseDetectionConfig(
        enabled=True, adaptive_detection=True, banding_correction=True,
        adaptive_detection_interval=4, banding_refresh_interval=4,
        flat_field_correction=True,
    )
    _, flat = _calibration()
    st_a, st_b = AdaptiveDefectState(), AdaptiveDefectState()
    f0, f1 = _frame(seed=0), _frame(seed=1)
    detect_and_correct_noise(f0, cfg_n, None, None, flat, state=st_a)
    detect_and_correct_noise(f0, cfg_n, None, None, flat, state=st_b, defer_full_frame=True)
    full, none_deferred = detect_and_correct_noise(f1, cfg_n, None, None, flat, state=st_a)
    assert none_deferred is None
    part, deferred = detect_and_correct_noise(
        f1, cfg_n, None, None, flat, state=st_b, defer_full_frame=True,
    )
    assert deferred is not None and deferred.flat_field is not None
    assert deferred.banding_matrix is not None and deferred.banding_matrix.shape == f1.shape
    applied = np.clip(
        np.clip(part.image / np.maximum(deferred.flat_field, 1e-6), 0, 1)
        - deferred.banding_matrix,
        0.0, 1.0,
    )
    assert float(np.abs(applied - full.image).max()) <= 1e-6


def test_banding_generation_monotonic_across_invalidate() -> None:
    cfg_n = NoiseDetectionConfig(
        enabled=True, adaptive_detection=True, banding_correction=True,
        adaptive_detection_interval=3, banding_refresh_interval=3,
    )
    st = AdaptiveDefectState()
    gens = []
    for cycle in range(2):
        for i in range(4):
            _, deferred = detect_and_correct_noise(
                _frame(seed=i), cfg_n, state=st, defer_full_frame=True,
            )
            if deferred is not None and deferred.banding_matrix is not None:
                gens.append(deferred.banding_generation)
        st.invalidate()  # scene change must NOT reset the generation counter
    assert gens == sorted(gens) and len(set(gens)) >= 2


def test_nan_input_does_not_crash_apply() -> None:
    cfg = _cfg(noise=False)
    f = _frame(seed=5)
    f[10, 10] = np.nan
    plan = estimate_pre_correction(f, cfg, detection_state=None, param_state=None)
    out = apply_correction_plan(StageOps(), plan.frame.copy(), plan)
    ok = np.isfinite(out)
    assert ok[:9].all() and out[ok].min() >= 0.0 and out[ok].max() <= 1.0


def test_estimate_rejects_non_rgb() -> None:
    with pytest.raises(ValueError):
        estimate_pre_correction(np.zeros((32, 32, 1), np.float32), _cfg())


# --- UMat backend ---------------------------------------------------------------------

@_needs_opencl
def test_apply_umat_matches_cpu_apply() -> None:
    cfg = _cfg(banding=True, ev=0.4)
    dark, flat = _calibration()
    st = AdaptiveDefectState()
    for i in range(5):  # cover refresh + throttle frames
        plan = estimate_pre_correction(
            _frame(seed=i), cfg, dark, None, flat, detection_state=st, param_state={},
        )
        cpu = apply_correction_plan(StageOps(), plan.frame.copy(), plan)
        ops = UMatOps()
        gpu = ops.to_host(apply_correction_plan(ops, ops.to_device(plan.frame), plan))
        # Stage contract is 1/255 (not the generic 1e-4): CPU/GPU luma differ by
        # ~1e-7, which near a tone-LUT bucket boundary flips the bucket — one grid
        # step of gain (~2e-4 output) on isolated pixels.
        assert float(np.abs(gpu - cpu).max()) <= GATE


def _stream_config() -> PipelineConfig:
    return PipelineConfig(
        source=FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=0),
        stages=PipelineStageFlags(
            camera_config=False, pre_correction=True, motion_analysis=False,
            accumulation=False, deblur=False, upscale=False,
            fft_filter=False, ai_correction=False,
        ),
        pre_correction=_cfg(),
    )


@_needs_opencl
def test_executor_precorr_only_one_up_one_down() -> None:
    cfg = _cfg(banding=True)
    dark, flat = _calibration()
    st = AdaptiveDefectState()
    ex = ResidentChainExecutor()
    config = _stream_config()
    for i in range(5):
        f = _frame(seed=i)
        plan = estimate_pre_correction(
            f, cfg, dark, None, flat, detection_state=st, param_state={},
        )
        seg = ex.try_process(
            plan.frame, config, run_deblur=False, run_upscale=False,
            precorr=plan, readback_uint8=False,
            enabled_stages=(True, False, False, False, False),
        )
        assert seg is not None and seg.did_precorr
        assert seg.upload_count == 1 and seg.readback_count == 1
        cpu = apply_correction_plan(StageOps(), plan.frame.copy(), plan)
        assert float(np.abs(seg.image - cpu).max()) <= 1e-4


@_needs_opencl
def test_executor_precorr_banding_slot_follows_generation() -> None:
    # The cached "calib:banding" UMat must be re-uploaded when the plan's
    # generation advances — a stale matrix would silently mis-correct frames.
    cfg = _cfg(banding=True, interval=2, wb=False, tone=False, levels=False)
    st = AdaptiveDefectState()
    ex = ResidentChainExecutor()
    config = _stream_config()
    gens_seen = set()
    for i in range(6):
        plan = estimate_pre_correction(
            _frame(seed=i), cfg, detection_state=st, param_state={},
        )
        if plan.banding_matrix is None:
            continue  # refresh frame — banding applied on CPU
        gens_seen.add(plan.banding_generation)
        seg = ex.try_process(
            plan.frame, config, run_deblur=False, run_upscale=False,
            precorr=plan, readback_uint8=False,
            enabled_stages=(True, False, False, False, False),
        )
        assert seg is not None and seg.did_precorr
        cpu = apply_correction_plan(StageOps(), plan.frame.copy(), plan)
        assert float(np.abs(seg.image - cpu).max()) <= 1e-4
    assert len(gens_seen) >= 2  # the sequence really exercised a generation bump


@_needs_opencl
def test_head_survives_inapplicable_deblur_trim() -> None:
    # Review W3: an out-of-vocabulary deblur (R-L) must trim that stage (gap →
    # later stages drop) instead of rejecting the whole segment — pre-correction
    # at the head stays resident rather than falling to per-frame CPU analytics.
    from webcam_upscale.models import (
        DeblurMethod, PSFEstimationMethod, RestorationConfig,
    )
    cfg = _cfg()
    st = AdaptiveDefectState()
    ex = ResidentChainExecutor()
    config = _stream_config().model_copy(update={
        "stages": PipelineStageFlags(
            camera_config=False, pre_correction=True, motion_analysis=False,
            accumulation=False, deblur=True, upscale=False,
            fft_filter=False, ai_correction=False,
        ),
        "restoration": RestorationConfig(
            enabled=True, deblur_method=DeblurMethod.RICHARDSON_LUCY,
            psf_estimation=PSFEstimationMethod.GAUSSIAN,
        ),
    })
    plan = estimate_pre_correction(_frame(seed=0), cfg, detection_state=st, param_state={})
    seg = ex.try_process(
        plan.frame, config, run_deblur=True, run_upscale=False,
        precorr=plan, readback_uint8=True,
        enabled_stages=(True, False, True, False, False),
    )
    assert seg is not None and seg.did_precorr and not seg.did_deblur
    assert seg.image.dtype == np.float32  # deblur still pending on CPU → no uint8


@_needs_opencl
def test_prefix_invariant_enabled_cpu_accum_keeps_precorr_only() -> None:
    # Pre-correction is the chain HEAD: an enabled-but-CPU accumulation after it
    # must not drop pre-correction (prefix holds), but must drop later stages.
    cfg = _cfg()
    st = AdaptiveDefectState()
    ex = ResidentChainExecutor()
    config = _stream_config()
    plan = estimate_pre_correction(_frame(seed=0), cfg, detection_state=st, param_state={})
    seg = ex.try_process(
        plan.frame, config, run_deblur=False, run_upscale=True,
        precorr=plan, readback_uint8=True,
        enabled_stages=(True, True, False, True, False),  # accum enabled, NOT resident
    )
    assert seg is not None and seg.did_precorr
    assert not seg.did_upscale  # gap after the CPU accumulation
    assert seg.image.dtype == np.float32  # uint8 readback suppressed (not covers_all)
