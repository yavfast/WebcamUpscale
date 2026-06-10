"""[C_PO Level 2] [PL_PO Phase 6b] GPU-resident chain executor (OpenCL/UMat zone).

Implements the Level 2 entities from SP_PO (reworked 2026-06-10, Phase 6.0):

- [SP_PO_01_07] / [SP_PO_02_07] SmoothCropGeometry / ApplySmoothSizeCrop — both frame
  dims must be 2/3/5-smooth before any OpenCL dft, otherwise OpenCV silently runs the
  CPU path (~40x, measured in docs/gpu_fft.spike.md). Crop (not pad — developer decision
  2026-06-10) to the getOptimalDFTSize-floor, centered; standard video sizes are smooth
  so the crop is a no-op in the common case.
- [SP_PO_01_08] / [SP_PO_02_06] GpuSelfTestReport / run_startup_self_test — one-shot
  dft roundtrip per resolution: validates the OpenCL path and warms up kernel
  compilation before the first live frame. Never raises; failure clamps RESIDENT away.
- [SP_PO_01_06] / [SP_PO_02_05] PersistentGpuState — named persistent UMat slots
  (calibration, accumulators, spectra/masks) with stream lifetime and trigger-based
  invalidation (scene_change / shape change / config version).
- [SP_PO_01_09] / [SP_PO_02_08] ResidentChainExecutor — runs the [5]+[6] segment
  (Wiener deblur + bicubic upscale) on UMat with ONE full-frame upload and ONE
  full-frame readback. Any cv2.error degrades to the caller's per-stage CPU/UMAT path
  for that frame (degradation, not failure).

Stage ports re-orchestrate the stage math in the umat_ops vocabulary while reusing the
heavy cached helpers (`_wiener_filter_packed`); numerical equivalence vs the CPU path is
enforced by tests (<=1e-3 on FFT paths per SP_PO_DEC_01, <=1e-4 elsewhere).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

import cv2
import numpy as np

from .models import (
    DeblurMethod,
    FFTEnhanceMethod,
    FFTFilterMethod,
    PipelineConfig,
    PSFEstimationMethod,
    UpscaleMethod,
)
from .pre_correction import PreCorrectionPlan, apply_correction_plan
from .restoration import _FOCUS_GUARD_MAX_DIM, _wiener_filter_packed, estimate_psf, measure_focus
from .umat_ops import UMatOps

logger = logging.getLogger(__name__)


# --- [SP_PO_01_07] / [SP_PO_02_07] Smooth-size crop guard ----------------------------

@dataclass(frozen=True)
class SmoothCropGeometry:
    in_size: tuple[int, int]   # (W, H)
    out_size: tuple[int, int]  # (W, H), both 2/3/5-smooth, <= in_size
    offset: tuple[int, int]    # (x, y) of the centered crop

    @property
    def is_noop(self) -> bool:
        return self.in_size == self.out_size


def _floor_smooth(n: int) -> int:
    m = n
    while m > 1 and cv2.getOptimalDFTSize(m) != m:
        m -= 1
    return max(m, 1)


_CROP_CACHE: dict[tuple[int, int], SmoothCropGeometry] = {}


def compute_smooth_crop(width: int, height: int) -> SmoothCropGeometry:
    key = (width, height)
    cached = _CROP_CACHE.get(key)
    if cached is not None:
        return cached
    out_w, out_h = _floor_smooth(width), _floor_smooth(height)
    geom = SmoothCropGeometry(
        in_size=(width, height),
        out_size=(out_w, out_h),
        offset=((width - out_w) // 2, (height - out_h) // 2),
    )
    _CROP_CACHE[key] = geom
    return geom


def apply_smooth_crop(frame: np.ndarray) -> tuple[np.ndarray, SmoothCropGeometry]:
    h, w = frame.shape[:2]
    geom = compute_smooth_crop(w, h)
    if geom.is_noop:
        return frame, geom
    x, y = geom.offset
    out_w, out_h = geom.out_size
    return np.ascontiguousarray(frame[y:y + out_h, x:x + out_w]), geom


# --- [SP_PO_01_08] / [SP_PO_02_06] Startup self-test ---------------------------------

@dataclass(frozen=True)
class GpuSelfTestReport:
    resolution: tuple[int, int]
    passed: bool
    max_abs_diff: float = 0.0
    warmup_ms: float = 0.0
    failure_reason: str | None = None


_SELF_TEST_CACHE: dict[tuple[int, int], GpuSelfTestReport] = {}


def run_startup_self_test(width: int, height: int, force: bool = False) -> GpuSelfTestReport:
    """One-shot OpenCL dft roundtrip at the (smooth-cropped) stream resolution.

    Warms up kernel compilation (first OpenCL calls on a new size cost several ms)
    and verifies GPU vs CPU equivalence (<=1e-3). Never raises: a failure returns
    passed=False and the caller clamps RESIDENT to UMAT/CPU.
    """
    geom = compute_smooth_crop(width, height)
    key = geom.out_size
    if not force and key in _SELF_TEST_CACHE:
        return _SELF_TEST_CACHE[key]

    start = time.perf_counter()
    try:
        if not (cv2.ocl.haveOpenCL() and cv2.ocl.useOpenCL()):
            report = GpuSelfTestReport(
                resolution=key, passed=False, failure_reason="OpenCL unavailable",
            )
            _SELF_TEST_CACHE[key] = report
            return report
        w, h = key
        rng = np.random.default_rng(0)
        img = rng.random((h, w), dtype=np.float32)
        d = cv2.UMat(img)  # type: ignore[call-overload]
        spec = cv2.dft(d, flags=cv2.DFT_COMPLEX_OUTPUT)
        prod = cv2.mulSpectrums(spec, spec, 0)
        out = cv2.split(cv2.idft(prod, flags=cv2.DFT_SCALE))[0].get()
        spec_c = cv2.dft(img, flags=cv2.DFT_COMPLEX_OUTPUT)
        ref = cv2.idft(cv2.mulSpectrums(spec_c, spec_c, 0), flags=cv2.DFT_SCALE)[..., 0]
        scale = max(float(np.max(np.abs(ref))), 1e-6)
        diff = float(np.max(np.abs(out - ref))) / scale  # relative: spectra grow with N
        warmup_ms = (time.perf_counter() - start) * 1000.0
        report = GpuSelfTestReport(
            resolution=key, passed=diff <= 1e-3, max_abs_diff=diff, warmup_ms=warmup_ms,
            failure_reason=None if diff <= 1e-3 else f"dft divergence {diff:.2e}",
        )
    except cv2.error as exc:
        report = GpuSelfTestReport(
            resolution=key, passed=False,
            warmup_ms=(time.perf_counter() - start) * 1000.0,
            failure_reason=str(exc).splitlines()[-1][:200],
        )
    if not report.passed:
        logger.warning("GPU self-test failed @%sx%s: %s", width, height, report.failure_reason)
    _SELF_TEST_CACHE[key] = report
    return report


# --- [SP_PO_01_06] / [SP_PO_02_05] Persistent GPU state ------------------------------

class InvalidateTrigger(Enum):
    SCENE_CHANGE = "SCENE_CHANGE"
    SHAPE_CHANGE = "SHAPE_CHANGE"
    CONFIG_VERSION = "CONFIG_VERSION"


# Slot-name prefixes by invalidation class (SP_PO_02_05 pseudocode). "calib:" slots
# (flat field, tiled banding — Phase 6d) drop on CONFIG_VERSION because the stream
# fires on_config_change when calibration arrays reload.
_ACCUMULATOR_PREFIXES = ("acc_", "running_sum", "window:")
_CONFIG_DERIVED_PREFIXES = ("wiener_h:", "radial_mask:", "rl_kernel:", "lut:", "calib:")


class PersistentGpuState:
    """Named persistent UMat slots; owner is the stream processing thread only."""

    def __init__(self, vram_budget_mb: int | None = None) -> None:
        self.slots: dict[str, Any] = {}
        self._slot_mb: dict[str, float] = {}
        self.shape_key: tuple[int, int] | None = None
        self.config_version: int = -1
        self.allocated_mb: float = 0.0
        self.vram_budget_mb = vram_budget_mb

    def acquire(self, name: str, size_mb: float, build: Callable[[], Any]) -> Any | None:
        """Get-or-build a slot. Returns None when the VRAM budget would be exceeded
        (caller degrades that stage to UMAT/CPU — VRAM_EXHAUSTED is not a hot-path error)."""
        existing = self.slots.get(name)
        if existing is not None:
            return existing
        if (
            self.vram_budget_mb is not None
            and self.allocated_mb + size_mb > self.vram_budget_mb
        ):
            logger.warning(
                "VRAM_EXHAUSTED: slot %s (%.1f MB) over budget %d MB", name, size_mb,
                self.vram_budget_mb,
            )
            return None
        value = build()
        self.slots[name] = value
        self._slot_mb[name] = size_mb
        self.allocated_mb += size_mb
        return value

    def put(self, name: str, value: Any, size_mb: float) -> None:
        """Replace a slot's value (e.g. the rolling EMA accumulator each frame).
        Accounts the size once; replacing an existing slot keeps the accounting."""
        if name not in self._slot_mb:
            self._slot_mb[name] = size_mb
            self.allocated_mb += size_mb
        self.slots[name] = value

    def release(self, name: str) -> None:
        """Drop one slot (e.g. a generation-keyed cache being replaced)."""
        if name in self.slots:
            del self.slots[name]
            self.allocated_mb = max(self.allocated_mb - self._slot_mb.pop(name, 0.0), 0.0)

    def invalidate(self, trigger: InvalidateTrigger) -> None:
        if trigger is InvalidateTrigger.SHAPE_CHANGE:
            dropped = list(self.slots)
        elif trigger is InvalidateTrigger.SCENE_CHANGE:
            dropped = [n for n in self.slots if n.startswith(_ACCUMULATOR_PREFIXES)]
        else:  # CONFIG_VERSION
            dropped = [n for n in self.slots if n.startswith(_CONFIG_DERIVED_PREFIXES)]
        for name in dropped:
            del self.slots[name]
            self.allocated_mb -= self._slot_mb.pop(name, 0.0)
        self.allocated_mb = max(self.allocated_mb, 0.0)


# --- [SP_PO_01_09] / [SP_PO_02_08] Resident chain executor ---------------------------

@dataclass
class ResidentSegmentResult:
    image: np.ndarray
    did_deblur: bool
    did_upscale: bool
    did_accum: bool = False
    did_fft: bool = False
    did_precorr: bool = False
    precorr_ms: float = 0.0
    accum_ms: float = 0.0
    deblur_ms: float = 0.0
    upscale_ms: float = 0.0
    fft_ms: float = 0.0
    transfer_ms: float = 0.0
    upload_count: int = 0
    readback_count: int = 0
    focus_before: float | None = None
    focus_after: float | None = None
    psf_estimate: Any = None


@dataclass
class ResidentAccumParams:
    """[PL_PO Phase 6c] CPU-prelude inputs for the resident EMA accumulation port.

    Only the scalar-alpha EMA strategy is resident; the adaptive per-pixel gain
    ([SP_TAC_01_04]) and the rolling window strategies stay on the CPU path (the
    caller must not request resident accumulation for them). zone_mask comes from
    the CPU BlockMotionDetector prelude (uint8 0/255, full frame), or None.
    """

    alpha: float
    chroma_factor: float = 0.25
    zone_mask: np.ndarray | None = None


def _mb(shape: tuple[int, ...], itemsize: int = 4) -> float:
    n = 1
    for d in shape:
        n *= d
    return n * itemsize / (1024 * 1024)


class ResidentChainExecutor:
    """Runs the [5] DeBlur + [6] Upscale segment resident on UMat (Phase 6b scope).

    `try_process` returns None when the configured methods are outside the resident
    vocabulary (R-L until 6e, fft_enhance until 6f, non-bicubic upscale) or the
    self-test failed — the caller then uses its existing per-stage CPU/UMAT path.
    """

    def __init__(self, vram_budget_mb: int | None = None) -> None:
        self.state = PersistentGpuState(vram_budget_mb)
        self.self_test: GpuSelfTestReport | None = None
        # First self-test of THIS executor bypasses the module-level cache so a stream
        # restart retries after a transient driver failure (SP_PO_01_08).
        self._fresh_self_test = True
        # [PL_PO Phase 6d] Generation of the cached "calib:banding" slot — compared
        # against PreCorrectionPlan.banding_generation (increment-only) per frame.
        self._banding_gen = -1

    def on_config_change(self) -> None:
        self.state.invalidate(InvalidateTrigger.CONFIG_VERSION)

    def on_scene_change(self) -> None:
        self.state.invalidate(InvalidateTrigger.SCENE_CHANGE)

    def _deblur_applicable(self, config: PipelineConfig) -> bool:
        rc = config.restoration
        assert rc is not None
        if rc.deblur_method not in (DeblurMethod.WIENER, DeblurMethod.NONE):
            return False  # R-L resident port closed by gate (6e); BLIND needs CPU luma
        if rc.fft_enhance is not FFTEnhanceMethod.NONE:
            return False  # [5] fft_enhance not ported (6f covered stage [7] only)
        if rc.psf_estimation is PSFEstimationMethod.FFT_AUTO:
            # FFT_AUTO re-estimates the kernel from image content per frame — the
            # persistent Wiener-filter slot (keyed by config params) would serve a
            # stale filter (review 2026-06-10: maxdiff ~1.0 vs CPU). Resident accum
            # additionally hides the full-res deblur input. CPU path handles it.
            return False
        return True

    def _upscale_applicable(self, config: PipelineConfig) -> bool:
        uc = config.upscale
        assert uc is not None
        # Shader methods = conscious zone opt-out (PL_PO_DEC_03).
        return uc.method is UpscaleMethod.BICUBIC

    def try_process(
        self,
        frame: np.ndarray,
        config: PipelineConfig,
        run_deblur: bool,
        run_upscale: bool,
        accum: ResidentAccumParams | None = None,
        readback_uint8: bool = False,
        run_fft: bool = False,
        precorr: PreCorrectionPlan | None = None,
        enabled_stages: tuple[bool, bool, bool, bool, bool] = (
            False, False, False, False, False,
        ),
    ) -> ResidentSegmentResult | None:
        """enabled_stages = (precorr, accum, deblur, upscale, fft) — which of
        [2],[4]..[7] still has to run SOMEWHERE this frame (resident or CPU).
        Needed for the prefix invariant below. precorr counts as pending only when
        a PreCorrectionPlan is supplied — the CPU pre_correct_image path runs
        BEFORE this call, so its frame arrives already corrected."""
        # CPU prelude: applicability, self-test, PSF estimation, focus-before proxy.
        want_precorr = precorr is not None
        want_accum = accum is not None
        want_deblur = (
            run_deblur and config.restoration is not None and config.restoration.enabled
            and config.restoration.deblur_method is not DeblurMethod.NONE
        )
        want_upscale = run_upscale and config.upscale is not None
        want_fft = (
            run_fft and config.fft_filter is not None and config.fft_filter.enabled
        )
        # Stage-level applicability trims the stage to "not wanted" — the prefix
        # loop below then opens a gap and drops every LATER stage, while earlier
        # head stages (pre-correction, EMA) stay resident (review 2026-06-10 W3:
        # a whole-segment reject forced a per-frame CPU-analytic pre-correction
        # fallback for e.g. R-L deblur configs). A wanted-but-inapplicable stage
        # WILL run on the caller's per-stage path, so it is forced enabled here —
        # the gap must open even for callers that pass no enabled_stages. With
        # nothing ahead of the inapplicable stage the trim degenerates to the old
        # full decline (None).
        en = list(enabled_stages)
        if want_deblur and not self._deblur_applicable(config):
            want_deblur = False
            en[2] = True
        if want_upscale and not self._upscale_applicable(config):
            want_upscale = False
            en[3] = True
        enabled_stages = (en[0], en[1], en[2], en[3], en[4])

        # Prefix invariant (review 2026-06-10 #2): the resident segment must be a
        # PREFIX of the enabled [2]→[4]→[5]→[6]→[7] order. An enabled stage that stays
        # on the CPU path drops every later stage from the segment — otherwise the
        # chain would run later stages on a pre-earlier-stage frame (e.g. upscale
        # before a CPU rolling accumulation → accumulate the upscaled frame, double
        # upscale). Note: want_deblur=False with restoration.enabled (method NONE /
        # fft_enhance) counts as an enabled CPU stage — restore_image still runs in
        # the CPU block.
        gap = False
        trimmed: list[bool] = []
        for en, want in zip(
            enabled_stages,
            (want_precorr, want_accum, want_deblur, want_upscale, want_fft),
        ):
            if want and gap:
                want = False
            if en and not want:
                gap = True
            trimmed.append(want)
        want_precorr, want_accum, want_deblur, want_upscale, want_fft = trimmed
        if not want_accum:
            accum = None
        if not want_precorr:
            precorr = None
        if not (want_precorr or want_accum or want_deblur or want_upscale or want_fft):
            return None
        # uint8 readback only when the segment covers every enabled stage — otherwise
        # a CPU stage still consumes the (float-expected) segment output.
        covers_all = all(w or not en for en, w in zip(enabled_stages, trimmed))
        readback_uint8 = readback_uint8 and covers_all

        h, w = frame.shape[:2]
        # [SP_PO_01_06] VRAM budget gate for the persistent EMA planes: degrade the
        # accumulation (and with it, via the prefix invariant, the rest of the segment)
        # instead of overshooting the budget through put().
        if want_accum and self.state.vram_budget_mb is not None:
            needed = 3 * _mb((h, w)) if "acc_y" not in self.state.slots else 0.0
            if self.state.allocated_mb + needed > self.state.vram_budget_mb:
                logger.warning("VRAM budget: resident EMA accumulators don't fit; CPU path")
                return None

        needs_dft = want_deblur or (
            want_fft
            and config.fft_filter is not None
            and config.fft_filter.method is not FFTFilterMethod.HIGH_BOOST
        )
        if self.state.shape_key != (h, w):
            self.state.invalidate(InvalidateTrigger.SHAPE_CHANGE)
            self.state.shape_key = (h, w)
            self.self_test = None
        if needs_dft:
            if self.self_test is None:
                # [SP_PO_01_08] A fresh executor (stream restart) re-runs the self-test
                # even if a previous stream cached a failure for this resolution. The
                # flag is consumed only when a test actually runs (review nit).
                self.self_test = run_startup_self_test(w, h, force=self._fresh_self_test)
                self._fresh_self_test = False
            if not self.self_test.passed:
                return None

        try:
            return self._process(
                frame, config, want_precorr, want_accum, want_deblur, want_upscale,
                want_fft, precorr, accum, readback_uint8,
            )
        except cv2.error as exc:
            logger.warning("Resident chain failed (%s); frame degrades to per-stage path", exc)
            return None

    def _process(
        self,
        frame: np.ndarray,
        config: PipelineConfig,
        want_precorr: bool,
        want_accum: bool,
        want_deblur: bool,
        want_upscale: bool,
        want_fft: bool,
        precorr: PreCorrectionPlan | None,
        accum: ResidentAccumParams | None,
        readback_uint8: bool,
    ) -> ResidentSegmentResult:
        ops = UMatOps()
        result = ResidentSegmentResult(image=frame, did_deblur=False, did_upscale=False)

        spectral_fft = want_fft and (
            config.fft_filter is not None
            and config.fft_filter.method is not FFTFilterMethod.HIGH_BOOST
        )
        work = frame
        geom = None
        if want_deblur or spectral_fft:
            # FFT stage in the chain → smooth-size guard at the zone entry (SP_PO_02_07).
            # Integer upscale preserves 2/3/5-smoothness for the post-upscale [7] dft.
            work, geom = apply_smooth_crop(frame)
            if not geom.is_noop and accum is not None and accum.zone_mask is not None:
                # The block-motion mask was computed on the full frame — crop the same
                # window so resident accumulation keeps its motion gating.
                x, y0 = geom.offset
                out_w, out_h = geom.out_size
                accum = ResidentAccumParams(
                    alpha=accum.alpha, chroma_factor=accum.chroma_factor,
                    zone_mask=np.ascontiguousarray(
                        accum.zone_mask[y0:y0 + out_h, x:x + out_w]
                    ),
                )
        if want_deblur:
            rc = config.restoration
            assert rc is not None
            est = rc.psf_estimation
            if est is PSFEstimationMethod.NONE:
                est = PSFEstimationMethod.GAUSSIAN
            # GAUSSIAN/DISK kernels ignore the image content; FFT_AUTO (content-dependent
            # kernel per frame) is rejected unconditionally by _segment_applicable.
            psf = estimate_psf(work, est, rc.psf_kernel_size, rc.psf_sigma, rc.psf_radius)
            result.psf_estimate = psf
            if not (want_accum or want_precorr):
                # Deblur input is the CPU frame itself — measure before upload (free).
                # With resident pre-correction/accumulation ahead, the deblur input
                # exists only on GPU — the proxy readback below handles it.
                focus_before = measure_focus(work, downsample_max_dim=_FOCUS_GUARD_MAX_DIM)
                result.focus_before = focus_before.score

        t0 = time.perf_counter()
        d_in = ops.to_device(work)  # the single full-frame upload
        d_cur = d_in

        if want_precorr:
            assert precorr is not None
            d_cur = self._pre_correct_stage(ops, d_in, precorr, geom)
            result.did_precorr = True
            result.precorr_ms = (time.perf_counter() - t0) * 1000.0
            t0 = time.perf_counter()  # later stages must not re-count pre-correction

        if want_accum:
            assert accum is not None
            d_cur = self._ema_accumulate(ops, d_cur, accum, work.shape)
            result.did_accum = True
            result.accum_ms = (time.perf_counter() - t0) * 1000.0
            t0 = time.perf_counter()  # deblur timing must not re-count accumulation

        if want_deblur:
            rc = config.restoration
            assert rc is not None and result.psf_estimate is not None
            if want_accum or want_precorr:
                # Deblur input lives on GPU — focus-before from a small proxy readback.
                result.focus_before = measure_focus(
                    self._focus_proxy(ops, d_cur, work.shape)
                ).score
            ycrcb = ops.cvt_color(d_cur, cv2.COLOR_RGB2YCrCb)
            y, cr, cb = ops.split(ycrcb)
            hh, ww = work.shape[:2]
            filt_key = (
                f"wiener_h:{hh}x{ww}:{rc.wiener_snr}:{rc.psf_kernel_size}"
                f":{rc.psf_sigma}:{rc.psf_radius}:{result.psf_estimate.estimation_method.value}"
            )
            kernel = result.psf_estimate.kernel
            snr = rc.wiener_snr
            filt_d = self.state.acquire(
                filt_key, _mb((hh, ww, 2)),
                lambda: cv2.UMat(_wiener_filter_packed(kernel, (hh, ww), snr)),  # type: ignore[call-overload]
            )
            if filt_d is None:  # VRAM budget → unmanaged upload, still correct
                filt_d = cv2.UMat(_wiener_filter_packed(kernel, (hh, ww), snr))  # type: ignore[call-overload]
            spectrum = ops.dft(y, cv2.DFT_COMPLEX_OUTPUT)
            product = ops.mul_spectrums(spectrum, filt_d, 0)
            restored = ops.split(ops.idft(product, cv2.DFT_SCALE))[0]
            y2 = ops.clip01(restored)
            d_deblurred = ops.cvt_color(ops.merge([y2, cr, cb]), cv2.COLOR_YCrCb2RGB)
            # clip_image() parity: the CPU path clips the RGB result BEFORE upscaling —
            # cubic interpolation on out-of-gamut values diverges structurally otherwise.
            d_deblurred = ops.clip01(d_deblurred)

            # Focus revert-guard on a GPU-downscaled proxy: one SMALL readback (~0.7 MB
            # @256px), counted honestly in the transfer stats. Same relative-ratio
            # semantics as the CPU path's <=256px proxy guard.
            proxy = self._focus_proxy(ops, d_deblurred, work.shape)
            focus_after = measure_focus(proxy)
            result.focus_after = focus_after.score
            if result.focus_before is not None and focus_after.score < result.focus_before:
                logger.warning(
                    "Resident restoration degraded focus (%.4f -> %.4f), reverting",
                    result.focus_before, focus_after.score,
                )
                result.focus_after = result.focus_before
            else:
                d_cur = d_deblurred
            result.did_deblur = True
            result.deblur_ms = (time.perf_counter() - t0) * 1000.0

        cur_h, cur_w = work.shape[:2]
        if want_upscale:
            t1 = time.perf_counter()
            uc = config.upscale
            assert uc is not None
            cur_h, cur_w = cur_h * uc.scale_factor, cur_w * uc.scale_factor
            d_cur = ops.resize(d_cur, (cur_w, cur_h), cv2.INTER_CUBIC)
            result.did_upscale = True
            result.upscale_ms = (time.perf_counter() - t1) * 1000.0

        if want_fft:
            # [PL_PO Phase 6f] Stage [7] on the resident result. The dft needs smooth
            # dims — a non-smooth post-upscale size (non-2/3/5-smooth scale factor)
            # leaves the stage to the CPU block (did_fft stays False).
            fc = config.fft_filter
            assert fc is not None
            smooth_ok = (
                not spectral_fft
                or (cv2.getOptimalDFTSize(cur_w) == cur_w
                    and cv2.getOptimalDFTSize(cur_h) == cur_h)
            )
            if smooth_ok:
                t2 = time.perf_counter()
                d_cur = self._fft_filter_stage(ops, d_cur, fc, cur_h, cur_w)
                result.did_fft = True
                result.fft_ms = (time.perf_counter() - t2) * 1000.0

        if readback_uint8:
            # [PL_PO Phase 6h] uint8 conversion ON the GPU: the readback shrinks 4x.
            # convert_to = clip+rint saturate-cast — bit-exact vs utils.to_uint8 of the
            # clipped float result (verified in test_umat_ops); downstream JPEG encode
            # consumes uint8 directly (utils.to_uint8 passes uint8 through).
            out = ops.to_host(ops.convert_to(d_cur, cv2.CV_8UC3, alpha=255.0))
        else:
            out = ops.to_host(d_cur)  # the single full-frame readback
            # Final clip on CPU matches clip_image() semantics of both stage paths.
            np.clip(out, 0.0, 1.0, out=out)
        result.image = out
        result.transfer_ms = ops.transfer_ms
        result.upload_count = ops.upload_count
        result.readback_count = ops.readback_count
        return result

    # [PL_PO Phase 6d] [C_PO_DEC_04] Stage [2] hybrid port: the full-frame corrections
    # of an estimate_pre_correction plan run on UMat via apply_correction_plan (one
    # shared op body with the CPU fallback). Device-side caches: "calib:flat" (static
    # per calibration load), "calib:banding" (re-uploaded when the plan's
    # increment-only generation advances), "ones:HxW" (unit plane for ops.sin).
    def _pre_correct_stage(
        self, ops: UMatOps, d_in: Any, plan: PreCorrectionPlan,
        geom: SmoothCropGeometry | None,
    ) -> Any:
        def _crop(arr: np.ndarray) -> np.ndarray:
            if geom is None or geom.is_noop:
                return np.ascontiguousarray(arr)
            x, y = geom.offset
            out_w, out_h = geom.out_size
            return np.ascontiguousarray(arr[y:y + out_h, x:x + out_w])

        d_flat = None
        if plan.flat_field is not None:
            flat = plan.flat_field
            if geom is None or geom.is_noop:
                flat_shape = flat.shape
            else:  # account the CROPPED slot size, not the source array's
                flat_shape = (geom.out_size[1], geom.out_size[0], flat.shape[2])
            d_flat = self.state.acquire(
                "calib:flat", _mb(flat_shape),
                lambda: cv2.UMat(  # type: ignore[call-overload, arg-type]
                    np.maximum(_crop(flat), 1e-6).astype(np.float32)
                ),
            )
            if d_flat is None:  # VRAM budget → unmanaged upload, still correct
                d_flat = cv2.UMat(np.maximum(_crop(flat), 1e-6).astype(np.float32))  # type: ignore[call-overload]
        d_banding = None
        if plan.banding_matrix is not None:
            if (
                "calib:banding" not in self.state.slots
                or self._banding_gen != plan.banding_generation
            ):
                self.state.release("calib:banding")
                mat = _crop(plan.banding_matrix)
                self.state.put("calib:banding", cv2.UMat(mat), _mb(mat.shape))  # type: ignore[call-overload, arg-type]
                self._banding_gen = plan.banding_generation
            d_banding = self.state.slots["calib:banding"]
        d_ones = None
        if plan.tone is not None and plan.tone[1] != 0.0:
            h, w = (
                (geom.out_size[1], geom.out_size[0])
                if geom is not None and not geom.is_noop
                else plan.frame.shape[:2]
            )
            d_ones = self.state.acquire(
                f"ones:{h}x{w}", _mb((h, w)),
                lambda: cv2.UMat(np.ones((h, w), dtype=np.float32)),  # type: ignore[call-overload]
            )
            if d_ones is None:  # VRAM budget → unmanaged upload, still correct
                # (apply's own fallback would build at plan.frame shape — wrong under crop)
                d_ones = cv2.UMat(np.ones((h, w), dtype=np.float32))  # type: ignore[call-overload]
        return apply_correction_plan(
            ops, d_in, plan, d_flat=d_flat, d_banding=d_banding, d_ones=d_ones,
        )

    # [PL_PO Phase 6c] [SP_TAC strategies] Resident EMA: persistent acc_y/acc_cr/acc_cb
    # UMat slots blended via addWeighted (luma alpha, chroma alpha*factor), block-motion
    # mask reset via copyTo, raw-frame composite at mask pixels — the scalar-alpha CPU
    # path of RollingAccumulator._update_ema, op for op. Accumulators drop on
    # scene_change/shape change per SP_PO_02_05 (prevents stale-scene ghosting).
    def _ema_accumulate(
        self, ops: UMatOps, d_in: Any, accum: ResidentAccumParams, shape: tuple[int, ...]
    ) -> Any:
        h, w = shape[:2]
        ycrcb = ops.cvt_color(d_in, cv2.COLOR_RGB2YCrCb)
        y, cr, cb = ops.split(ycrcb)
        plane_mb = _mb((h, w))

        d_mask = None
        if accum.zone_mask is not None and accum.zone_mask.shape == (h, w):
            d_mask = ops.to_device(np.ascontiguousarray(accum.zone_mask, dtype=np.uint8))

        prev_y = self.state.slots.get("acc_y")
        if prev_y is None:
            new_y, new_cr, new_cb = y, cr, cb
        else:
            a = accum.alpha
            ac = accum.alpha * accum.chroma_factor
            new_y = ops.add_weighted(y, a, prev_y, 1.0 - a, 0.0)
            new_cr = ops.add_weighted(cr, ac, self.state.slots["acc_cr"], 1.0 - ac, 0.0)
            new_cb = ops.add_weighted(cb, ac, self.state.slots["acc_cb"], 1.0 - ac, 0.0)
            if d_mask is not None:
                # Motion pixels reset to the current frame (no ghost carry-forward).
                ops.copy_to(y, d_mask, new_y)
                ops.copy_to(cr, d_mask, new_cr)
                ops.copy_to(cb, d_mask, new_cb)
        self.state.put("acc_y", new_y, plane_mb)
        self.state.put("acc_cr", new_cr, plane_mb)
        self.state.put("acc_cb", new_cb, plane_mb)

        # _ycrcb_to_rgb parity: the CPU path clips the RGB conversion in place.
        d_rgb = ops.clip01(
            ops.cvt_color(ops.merge([new_y, new_cr, new_cb]), cv2.COLOR_YCrCb2RGB)
        )
        if d_mask is not None:
            # Composite parity with update(): mask pixels take the exact raw frame
            # (not the YCrCb roundtrip of it).
            ops.copy_to(d_in, d_mask, d_rgb)
        return d_rgb

    # [PL_PO Phase 6f] [SP_WUS_02_14] Stage [7] port: luma-only FFT filter with chroma
    # preservation. Reuses fft_filter.filter_luma (one body for CPU/UMAT/resident) and
    # caches the shift-folded packed filter as a persistent UMat slot.
    def _fft_filter_stage(self, ops: UMatOps, d_rgb: Any, fc: Any, h: int, w: int) -> Any:
        from .fft_filter import filter_luma, packed_filter_for

        ycrcb = ops.cvt_color(d_rgb, cv2.COLOR_RGB2YCrCb)
        y, cr, cb = ops.split(ycrcb)
        filt_d = None
        packed = packed_filter_for(fc, h, w)
        if packed is not None:
            key = (
                f"radial_mask:fft7:{h}x{w}:{fc.method.value}"
                f":{fc.homomorphic_gamma_l}:{fc.homomorphic_gamma_h}"
                f":{fc.bandpass_low_cutoff}:{fc.bandpass_high_cutoff}"
            )
            filt_d = self.state.acquire(
                key, _mb(packed.shape), lambda: cv2.UMat(packed)  # type: ignore[call-overload]
            )
            if filt_d is None:  # VRAM budget → unmanaged upload, still correct
                filt_d = cv2.UMat(packed)  # type: ignore[call-overload]
        y2 = ops.clip01(filter_luma(y, h, w, fc, ops, filt_d))
        # apply_fft_filter parity: merge, convert back, clip.
        return ops.clip01(ops.cvt_color(ops.merge([y2, cr, cb]), cv2.COLOR_YCrCb2RGB))

    def _focus_proxy(self, ops: UMatOps, d_rgb: Any, shape: tuple[int, ...]) -> np.ndarray:
        h, w = shape[:2]
        longest = max(h, w)
        if longest <= _FOCUS_GUARD_MAX_DIM:
            return ops.to_host(d_rgb)
        scale = _FOCUS_GUARD_MAX_DIM / longest
        d_small = ops.resize(
            d_rgb, (max(1, round(w * scale)), max(1, round(h * scale))), cv2.INTER_AREA
        )
        return ops.to_host(d_small)
