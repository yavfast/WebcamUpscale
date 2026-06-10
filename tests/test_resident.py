"""[PL_PO Phase 6b] [SP_PO_01_06..09 / SP_PO_02_05..08] Resident chain executor tests.

OpenCL-dependent tests skip cleanly on headless/no-GPU CI; the crop guard, persistent
state lifecycle, and applicability logic are exercised regardless.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from webcam_upscale.acceleration import (
    STREAM_RESIDENT_STAGES,
    EffectivePlan,
    clamp_plan_to_implemented,
    query_gpu_capabilities,
)
from webcam_upscale.models import (
    DeblurMethod,
    FFTEnhanceMethod,
    FrameSourceConfig,
    FrameSourceType,
    PipelineConfig,
    PipelineStage,
    PipelineStageFlags,
    PSFEstimationMethod,
    RestorationConfig,
    StageBackend,
    UpscaleConfig,
    UpscaleMethod,
)
from webcam_upscale.resident import (
    InvalidateTrigger,
    PersistentGpuState,
    ResidentChainExecutor,
    apply_smooth_crop,
    compute_smooth_crop,
    run_startup_self_test,
)
from webcam_upscale.restoration import restore_image
from webcam_upscale.upscale import upscale_image

_HAS_OPENCL = cv2.ocl.haveOpenCL()
_needs_opencl = pytest.mark.skipif(not _HAS_OPENCL, reason="OpenCL/UMat backend unavailable")


# --- [SP_PO_02_07] Smooth-size crop guard -------------------------------------------

@pytest.mark.parametrize("w,h", [(640, 480), (1280, 720), (1920, 1080), (64, 48)])
def test_smooth_crop_noop_on_standard_sizes(w: int, h: int) -> None:
    geom = compute_smooth_crop(w, h)
    assert geom.is_noop and geom.offset == (0, 0)


@pytest.mark.parametrize("w,h", [(1913, 1087), (641, 479), (997, 503)])
def test_smooth_crop_floor_properties(w: int, h: int) -> None:
    geom = compute_smooth_crop(w, h)
    out_w, out_h = geom.out_size
    assert out_w <= w and out_h <= h
    # Both output dims are 2/3/5-smooth (fixed point of getOptimalDFTSize)...
    assert cv2.getOptimalDFTSize(out_w) == out_w
    assert cv2.getOptimalDFTSize(out_h) == out_h
    # ...and maximal: no smooth size exists in (out, in].
    assert cv2.getOptimalDFTSize(out_w + 1) > w
    assert cv2.getOptimalDFTSize(out_h + 1) > h
    # Centered.
    assert geom.offset == ((w - out_w) // 2, (h - out_h) // 2)


def test_apply_smooth_crop_extracts_centered_window() -> None:
    frame = np.random.default_rng(0).random((479, 641, 3), dtype=np.float32)
    cropped, geom = apply_smooth_crop(frame)
    out_w, out_h = geom.out_size
    x, y = geom.offset
    assert cropped.shape == (out_h, out_w, 3)
    assert np.array_equal(cropped, frame[y:y + out_h, x:x + out_w])


# --- [SP_PO_02_06] Startup self-test --------------------------------------------------

def test_self_test_never_raises_and_is_cached() -> None:
    r1 = run_startup_self_test(64, 48)
    r2 = run_startup_self_test(64, 48)
    assert r1 is r2  # cached by resolution
    assert isinstance(r1.passed, bool)


@_needs_opencl
def test_self_test_passes_on_opencl_box() -> None:
    report = run_startup_self_test(640, 480)
    assert report.passed and report.max_abs_diff <= 1e-3


# --- [SP_PO_02_05] Persistent GPU state ----------------------------------------------

def test_persistent_state_acquire_builds_once() -> None:
    state = PersistentGpuState()
    calls = []
    for _ in range(3):
        state.acquire("wiener_h:64x48", 1.0, lambda: calls.append(1) or "slot")
    assert len(calls) == 1
    assert state.allocated_mb == 1.0


def test_persistent_state_vram_budget_returns_none() -> None:
    state = PersistentGpuState(vram_budget_mb=2)
    assert state.acquire("acc_y", 1.5, lambda: "a") == "a"
    assert state.acquire("acc_cr", 1.5, lambda: "b") is None  # over budget, no raise


def test_persistent_state_invalidation_classes() -> None:
    state = PersistentGpuState()
    state.acquire("acc_y", 1.0, lambda: "acc")
    state.acquire("window:0", 1.0, lambda: "win")
    state.acquire("wiener_h:64", 1.0, lambda: "filt")
    state.acquire("dark", 1.0, lambda: "cal")

    state.invalidate(InvalidateTrigger.SCENE_CHANGE)
    assert set(state.slots) == {"wiener_h:64", "dark"}  # accumulators+window dropped

    state.invalidate(InvalidateTrigger.CONFIG_VERSION)
    assert set(state.slots) == {"dark"}  # config-derived dropped, calibration lives

    state.invalidate(InvalidateTrigger.SHAPE_CHANGE)
    assert not state.slots and state.allocated_mb == 0.0


# --- [SP_PO_02_01/04_01] RESIDENT clamping -------------------------------------------

def test_clamp_keeps_resident_only_for_implemented_stages() -> None:
    caps = query_gpu_capabilities()
    plan = EffectivePlan(
        per_stage_backend={s: StageBackend.RESIDENT for s in PipelineStage},
    )
    clamped = clamp_plan_to_implemented(plan, caps, implemented=STREAM_RESIDENT_STAGES)
    for stage, backend in clamped.per_stage_backend.items():
        if stage in STREAM_RESIDENT_STAGES:
            assert backend is StageBackend.RESIDENT
        else:
            assert backend is not StageBackend.RESIDENT


def test_clamp_default_degrades_everything() -> None:
    caps = query_gpu_capabilities()
    plan = EffectivePlan(
        per_stage_backend={PipelineStage.RESTORATION: StageBackend.RESIDENT},
    )
    clamped = clamp_plan_to_implemented(plan, caps)
    assert clamped.per_stage_backend[PipelineStage.RESTORATION] is not StageBackend.RESIDENT


# --- [SP_PO_02_08] Resident chain executor -------------------------------------------

def _config(deblur: bool = True, upscale: bool = True,
            method: DeblurMethod = DeblurMethod.WIENER,
            upscale_method: UpscaleMethod = UpscaleMethod.BICUBIC,
            fft: FFTEnhanceMethod = FFTEnhanceMethod.NONE) -> PipelineConfig:
    return PipelineConfig(
        source=FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=0),
        stages=PipelineStageFlags(
            camera_config=False, pre_correction=False, motion_analysis=False,
            accumulation=False, deblur=deblur, upscale=upscale,
            fft_filter=False, ai_correction=False,
        ),
        restoration=RestorationConfig(
            enabled=deblur, deblur_method=method, fft_enhance=fft,
            psf_estimation=PSFEstimationMethod.GAUSSIAN,
        ) if deblur else None,
        upscale=UpscaleConfig(method=upscale_method, scale_factor=2) if upscale else None,
    )


def test_executor_declines_out_of_vocabulary_methods() -> None:
    ex = ResidentChainExecutor()
    frame = np.random.default_rng(1).random((48, 64, 3), dtype=np.float32)
    # R-L → Phase 6e; fft_enhance → 6f; non-bicubic → zone opt-out (PL_PO_DEC_03)
    # An inapplicable stage forces a gap (it WILL run on the caller's per-stage
    # path) — every later stage drops; with nothing applicable ahead of it the
    # segment degenerates to a full decline (None). [PL_PO Phase 6d review W3]
    assert ex.try_process(frame, _config(method=DeblurMethod.RICHARDSON_LUCY),
                          run_deblur=True, run_upscale=True) is None
    assert ex.try_process(frame, _config(fft=FFTEnhanceMethod.HIGH_BOOST),
                          run_deblur=True, run_upscale=True) is None
    # FSR = conscious zone opt-out; alone (no applicable head stage) → None.
    assert ex.try_process(frame, _config(deblur=False, upscale_method=UpscaleMethod.FSR_COMPAT),
                          run_deblur=False, run_upscale=True) is None
    assert ex.try_process(frame, _config(deblur=False, upscale=False),
                          run_deblur=False, run_upscale=False) is None


@_needs_opencl
def test_executor_wiener_upscale_equivalent_to_cpu_path() -> None:
    frame = np.random.default_rng(2).random((48, 64, 3), dtype=np.float32)
    config = _config()
    ex = ResidentChainExecutor()
    seg = ex.try_process(frame, config, run_deblur=True, run_upscale=True)
    assert seg is not None and seg.did_deblur and seg.did_upscale

    assert config.restoration is not None and config.upscale is not None
    cpu_restored = restore_image(frame, config.restoration, seg.psf_estimate)
    cpu_out = upscale_image(cpu_restored.image, config.upscale).image
    assert seg.image.shape == cpu_out.shape
    # SP_PO_DEC_01: FFT paths tolerate <=1e-3 (cross-vendor OpenCL dft).
    assert float(np.max(np.abs(seg.image - cpu_out))) <= 1e-3


@_needs_opencl
def test_executor_single_upload_single_full_readback() -> None:
    frame = np.random.default_rng(3).random((48, 64, 3), dtype=np.float32)
    ex = ResidentChainExecutor()
    seg = ex.try_process(frame, _config(), run_deblur=True, run_upscale=True)
    assert seg is not None
    # One full-frame upload; one full-frame readback + the small focus-guard proxy
    # (at 48x64 the proxy IS the full frame readback — see _focus_proxy).
    assert seg.upload_count == 1
    assert seg.readback_count == 2  # final + focus proxy


@_needs_opencl
def test_executor_upscale_only_is_one_up_one_down() -> None:
    frame = np.random.default_rng(4).random((48, 64, 3), dtype=np.float32)
    config = _config(deblur=False)
    ex = ResidentChainExecutor()
    seg = ex.try_process(frame, config, run_deblur=False, run_upscale=True)
    assert seg is not None and seg.did_upscale and not seg.did_deblur
    assert seg.upload_count == 1 and seg.readback_count == 1
    assert config.upscale is not None
    cpu_out = upscale_image(frame, config.upscale).image
    assert float(np.max(np.abs(seg.image - cpu_out))) <= 1e-4


@_needs_opencl
def test_executor_persistent_wiener_filter_reused_across_frames() -> None:
    ex = ResidentChainExecutor()
    rng = np.random.default_rng(5)
    for _ in range(3):
        frame = rng.random((48, 64, 3), dtype=np.float32)
        seg = ex.try_process(frame, _config(upscale=False), run_deblur=True, run_upscale=False)
        assert seg is not None
    wiener_slots = [n for n in ex.state.slots if n.startswith("wiener_h:")]
    assert len(wiener_slots) == 1  # one filter slot, reused — not re-allocated per frame


@_needs_opencl
def test_executor_shape_change_invalidates_state() -> None:
    ex = ResidentChainExecutor()
    rng = np.random.default_rng(6)
    seg = ex.try_process(rng.random((48, 64, 3), dtype=np.float32), _config(upscale=False),
                         run_deblur=True, run_upscale=False)
    assert seg is not None and ex.state.slots
    seg2 = ex.try_process(rng.random((60, 80, 3), dtype=np.float32), _config(upscale=False),
                          run_deblur=True, run_upscale=False)
    assert seg2 is not None
    assert ex.state.shape_key == (60, 80)
    assert all("48x64" not in n for n in ex.state.slots)


# --- [PL_PO Phase 6c] Resident EMA accumulation --------------------------------------

from webcam_upscale.models import StreamConfig
from webcam_upscale.resident import ResidentAccumParams
from webcam_upscale.streaming import RollingAccumulator


@_needs_opencl
def test_resident_ema_matches_cpu_accumulator_over_frames() -> None:
    rng = np.random.default_rng(7)
    frames = [rng.random((48, 64, 3), dtype=np.float32) for _ in range(6)]
    alpha = 0.3

    cpu_acc = RollingAccumulator(StreamConfig(ema_alpha=alpha))
    ex = ResidentChainExecutor()
    cfg = _config(deblur=False, upscale=False)
    for frame in frames:
        cpu_out = cpu_acc.update(frame)
        seg = ex.try_process(frame, cfg, run_deblur=False, run_upscale=False,
                             accum=ResidentAccumParams(alpha=alpha))
        assert seg is not None and seg.did_accum
        assert float(np.max(np.abs(seg.image - cpu_out))) <= 1e-4
        assert seg.upload_count == 1 and seg.readback_count == 1


@_needs_opencl
def test_resident_ema_mask_resets_to_raw_frame() -> None:
    rng = np.random.default_rng(8)
    ex = ResidentChainExecutor()
    cfg = _config(deblur=False, upscale=False)
    f1 = rng.random((48, 64, 3), dtype=np.float32)
    ex.try_process(f1, cfg, run_deblur=False, run_upscale=False,
                   accum=ResidentAccumParams(alpha=0.2))
    f2 = rng.random((48, 64, 3), dtype=np.float32)
    mask = np.zeros((48, 64), dtype=np.uint8)
    mask[10:20, 10:20] = 255
    seg = ex.try_process(f2, cfg, run_deblur=False, run_upscale=False,
                         accum=ResidentAccumParams(alpha=0.2, zone_mask=mask))
    assert seg is not None
    # Masked pixels carry the exact raw frame; unmasked pixels are blended.
    assert np.array_equal(seg.image[10:20, 10:20], np.clip(f2[10:20, 10:20], 0, 1))
    assert not np.allclose(seg.image[30:40, 30:40], f2[30:40, 30:40])


@_needs_opencl
def test_resident_ema_scene_change_resets_accumulators() -> None:
    rng = np.random.default_rng(9)
    ex = ResidentChainExecutor()
    cfg = _config(deblur=False, upscale=False)
    for _ in range(3):
        ex.try_process(rng.random((48, 64, 3), dtype=np.float32), cfg,
                       run_deblur=False, run_upscale=False,
                       accum=ResidentAccumParams(alpha=0.2))
    assert "acc_y" in ex.state.slots
    ex.on_scene_change()
    assert "acc_y" not in ex.state.slots  # SP_PO_02_05: accumulators drop
    f_new = rng.random((48, 64, 3), dtype=np.float32)
    seg = ex.try_process(f_new, cfg, run_deblur=False, run_upscale=False,
                         accum=ResidentAccumParams(alpha=0.2))
    assert seg is not None
    # First frame after the reset: accumulator restarts from the raw frame (within the
    # RGB→YCrCb→RGB roundtrip ~3e-4 — the CPU path's first frame has the same roundtrip).
    assert float(np.max(np.abs(seg.image - np.clip(f_new, 0, 1)))) <= 1e-3


@_needs_opencl
def test_resident_full_chain_accum_deblur_upscale() -> None:
    rng = np.random.default_rng(10)
    ex = ResidentChainExecutor()
    cfg = _config(deblur=True, upscale=True)
    out_shape = None
    for _ in range(3):
        frame = rng.random((48, 64, 3), dtype=np.float32)
        seg = ex.try_process(frame, cfg, run_deblur=True, run_upscale=True,
                             accum=ResidentAccumParams(alpha=0.3))
        assert seg is not None and seg.did_accum and seg.did_deblur and seg.did_upscale
        # 1 full upload; readbacks: focus proxy x2 (before from GPU + after) + final.
        assert seg.upload_count == 1
        out_shape = seg.image.shape
    assert out_shape == (96, 128, 3)


# --- [PL_PO Phase 6h] uint8 readback ---------------------------------------------------

@_needs_opencl
def test_resident_uint8_readback_bit_exact_vs_float_path() -> None:
    from webcam_upscale.utils import to_uint8

    rng = np.random.default_rng(11)
    frame = rng.random((48, 64, 3), dtype=np.float32)
    cfg = _config(deblur=True, upscale=True)
    seg_f = ResidentChainExecutor().try_process(frame, cfg, run_deblur=True, run_upscale=True)
    seg_8 = ResidentChainExecutor().try_process(frame, cfg, run_deblur=True, run_upscale=True,
                                                readback_uint8=True)
    assert seg_f is not None and seg_8 is not None
    assert seg_8.image.dtype == np.uint8
    assert np.array_equal(seg_8.image, to_uint8(seg_f.image))


# --- [PL_PO Phase 6f] FFT filter stage [7] -------------------------------------------

from webcam_upscale.fft_filter import apply_fft_filter
from webcam_upscale.models import FFTFilterConfig, FFTFilterMethod
from webcam_upscale.restoration import bandpass_radial_mask, homomorphic_radial_filter


def _np_fft_reference(image: np.ndarray, config: FFTFilterConfig) -> np.ndarray:
    """The pre-6f np.fft implementation, preserved as the equivalence reference."""
    array = image if image.dtype == np.float32 else image.astype(np.float32)
    ycrcb = cv2.cvtColor(array, cv2.COLOR_RGB2YCrCb)
    luma, chroma = ycrcb[..., 0], ycrcb[..., 1:]
    h, w = luma.shape[:2]
    if config.method == FFTFilterMethod.HIGH_BOOST:
        blurred = cv2.GaussianBlur(luma, (0, 0), sigmaX=1.0)
        luma = luma + config.high_boost_factor * (luma - blurred)
    elif config.method == FFTFilterMethod.HOMOMORPHIC:
        filt = homomorphic_radial_filter(h, w, config.homomorphic_gamma_l, config.homomorphic_gamma_h)
        logged = np.log(luma + 1e-6)
        spectrum = np.fft.fftshift(np.fft.fft2(logged))
        luma = np.exp(np.real(np.fft.ifft2(np.fft.ifftshift(spectrum * filt)))) - 1e-6
    elif config.method == FFTFilterMethod.BANDPASS:
        band = bandpass_radial_mask(h, w, config.bandpass_low_cutoff, config.bandpass_high_cutoff)
        spectrum = np.fft.fftshift(np.fft.fft2(luma))
        luma = np.real(np.fft.ifft2(np.fft.ifftshift(spectrum * (1.0 + band)))).astype(np.float32)
    luma = np.clip(luma, 0.0, 1.0).astype(np.float32)
    merged = cv2.merge([luma, chroma[..., 0], chroma[..., 1]])
    return np.clip(cv2.cvtColor(merged, cv2.COLOR_YCrCb2RGB), 0.0, 1.0)


@pytest.mark.parametrize("method", list(FFTFilterMethod))
def test_fft_filter_cpu_cv2dft_matches_npfft_reference(method: FFTFilterMethod) -> None:
    frame = np.random.default_rng(20).random((48, 64, 3), dtype=np.float32)
    config = FFTFilterConfig(enabled=True, method=method)
    out = apply_fft_filter(frame, config).image
    ref = _np_fft_reference(frame, config)
    # SP_PO_DEC_01: FFT paths <=1e-3 (cv2.dft float32 vs np.fft complex128).
    assert float(np.max(np.abs(out - ref))) <= 1e-3


@_needs_opencl
@pytest.mark.parametrize("method", list(FFTFilterMethod))
def test_resident_fft_filter_matches_cpu_stage(method: FFTFilterMethod) -> None:
    frame = np.random.default_rng(21).random((48, 64, 3), dtype=np.float32)
    fcfg = FFTFilterConfig(enabled=True, method=method)
    cfg = _config(deblur=False, upscale=False)
    cfg = cfg.model_copy(update={"fft_filter": fcfg})
    ex = ResidentChainExecutor()
    seg = ex.try_process(frame, cfg, run_deblur=False, run_upscale=False, run_fft=True)
    assert seg is not None and seg.did_fft
    cpu = apply_fft_filter(frame, fcfg).image
    assert float(np.max(np.abs(seg.image - cpu))) <= 1e-3
    assert seg.upload_count == 1 and seg.readback_count == 1


# --- Review fixes 2026-06-10 -----------------------------------------------------------

def test_executor_declines_fft_auto_psf() -> None:
    # Review #1: FFT_AUTO re-estimates the kernel per frame from content — the
    # persistent Wiener slot (keyed by config) would serve a stale filter.
    ex = ResidentChainExecutor()
    frame = np.random.default_rng(30).random((48, 64, 3), dtype=np.float32)
    cfg = _config()
    assert cfg.restoration is not None
    cfg = cfg.model_copy(update={
        "restoration": cfg.restoration.model_copy(
            update={"psf_estimation": PSFEstimationMethod.FFT_AUTO}
        )
    })
    assert ex.try_process(frame, cfg, run_deblur=True, run_upscale=True,
                          enabled_stages=(False, False, True, True, False)) is None


@_needs_opencl
def test_prefix_invariant_blocks_resident_after_cpu_stage() -> None:
    # Review #2: accumulation enabled but NOT resident (e.g. rolling strategy) →
    # deblur/upscale must NOT run resident on the pre-accumulation frame.
    ex = ResidentChainExecutor()
    frame = np.random.default_rng(31).random((48, 64, 3), dtype=np.float32)
    cfg = _config(deblur=True, upscale=True)
    seg = ex.try_process(frame, cfg, run_deblur=True, run_upscale=True, accum=None,
                         enabled_stages=(False, True, True, True, False))
    assert seg is None  # accumulation gap drops every later stage → empty segment


@_needs_opencl
def test_prefix_invariant_allows_trailing_cpu_stage() -> None:
    # A LATER CPU stage (fft after the segment) is fine — but disables uint8 readback.
    ex = ResidentChainExecutor()
    frame = np.random.default_rng(32).random((48, 64, 3), dtype=np.float32)
    cfg = _config(deblur=True, upscale=True)
    seg = ex.try_process(frame, cfg, run_deblur=True, run_upscale=True,
                         readback_uint8=True,
                         enabled_stages=(False, False, True, True, True))  # fft enabled, CPU
    assert seg is not None and seg.did_deblur and seg.did_upscale
    assert seg.image.dtype == np.float32  # uint8 suppressed: fft still consumes float


@_needs_opencl
def test_uint8_readback_when_segment_covers_all_enabled() -> None:
    ex = ResidentChainExecutor()
    frame = np.random.default_rng(33).random((48, 64, 3), dtype=np.float32)
    cfg = _config(deblur=True, upscale=True)
    seg = ex.try_process(frame, cfg, run_deblur=True, run_upscale=True,
                         readback_uint8=True,
                         enabled_stages=(False, False, True, True, False))
    assert seg is not None and seg.image.dtype == np.uint8


def test_accumulator_update_reuses_precomputed_zone_mask() -> None:
    # Review #3: the block detector is stateful — when the resident prelude computed
    # the mask, the CPU fallback must not step the detector a second time.
    from webcam_upscale.models import StreamConfig
    from webcam_upscale.streaming import RollingAccumulator

    acc = RollingAccumulator(StreamConfig(ema_alpha=0.5))
    calls = []
    acc.compute_zone_mask = lambda f: calls.append(1)  # type: ignore[method-assign]
    frame = np.random.default_rng(34).random((16, 16, 3), dtype=np.float32)
    acc.update(frame, zone_mask=None)  # precomputed (None = no motion)
    assert not calls  # detector NOT stepped again
    acc.update(frame)  # no precomputed mask → normal path
    assert len(calls) == 1
