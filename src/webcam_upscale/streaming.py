"""[SP_WUS_02_16-18] Video stream mode — capture/processing threads, rolling accumulation, double-buffer."""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np
from typing import Any

from .acceleration import (
    STREAM_RESIDENT_STAGES,
    clamp_plan_to_implemented,
    query_gpu_capabilities,
    resolve_acceleration_plan,
)
from .exceptions import WebcamUpscaleError
from .fft_filter import apply_fft_filter
from .models import (
    AdaptiveEmaThresholdConfig,
    DeblurMethod,
    EmaThresholdMode,
    Frame,
    FrameSourceType,
    PipelineConfig,
    PipelineStage,
    PipelineStageFlags,
    PSFEstimationMethod,
    StageBackend,
    StreamAccumulationStrategy,
    StreamConfig,
    resolve_mode_to_stages,
)
from .noise_detection import AdaptiveDefectState
from .pre_correction import apply_correction_plan, estimate_pre_correction, pre_correct_image
from .resident import ResidentAccumParams, ResidentChainExecutor
from .restoration import estimate_psf, restore_image
from .scene_state import StreamSceneState
from .umat_ops import StageOps, run_with_cpu_fallback

TYPE_CHECKING = False
if TYPE_CHECKING:
    from .camera_service import CameraService
    from .models import BlockMotionConfig
    from .motion import BlockMotionDetector
from .upscale import upscale_image
from .utils import to_float32

logger = logging.getLogger(__name__)

# [PL_PO Phase 6d] Frame-area floor for putting stage [2] into the resident GPU
# segment. Below it the chain's fixed costs (kernel dispatch ×~20, upload,
# minMaxLoc sync) exceed the CPU LUT path (measured live + offline on RTX 2080 Ti:
# 0.81× @0.31 MP, 0.95× @0.52 MP, 1.30× @0.92 MP, 1.19× @2.07 MP).
_PRECORR_RESIDENT_MIN_PIXELS = 600_000


@dataclass
class StreamStats:
    frame_number: int = 0
    actual_fps: float = 0.0
    drop_count: int = 0
    active: bool = False
    noise_defects_found: int = 0
    noise_defects_corrected: int = 0
    dark_frame_applied: bool = False
    # [SP_PO_01_10] EMA-smoothed per-stage profiling: name → {ms, backend, transfer_ms}.
    # Updated each frame in _processing_loop; surfaced via /api/stream/stats.
    stage_timings: dict[str, dict] = field(default_factory=dict)
    # [C_PO_03_01_11] StreamSceneState snapshot (mean_luma / noise_sigma / focus /
    # motion_ratio / scene_change) — surfaced via /api/stream/stats.
    scene: dict = field(default_factory=dict)


class RollingAccumulator:
    """Incremental accumulation for stream mode with chroma-aware denoising.

    Optionally gated by a streaming block-motion detector (see [SP_TAC_02_02]):
    motion blocks output the raw current frame; static blocks accumulate.
    """

    CHROMA_FACTOR = 0.25
    # [SP_TAC_01_04] Lower bound on the per-pixel threshold so SOFT mode never
    # divides by zero (noise_floor=0 at a black pixel → thr would be 0).
    ADAPTIVE_EPS = 1.0e-6

    def __init__(self, config: StreamConfig) -> None:
        self._strategy = config.accumulation_strategy
        self._alpha = config.ema_alpha
        # [SP_TAC_01_04] Adaptive-threshold EMA gate config (default off → bit-exact EMA)
        self._ema_adaptive: AdaptiveEmaThresholdConfig = config.ema_adaptive_threshold
        self._window_size = config.accumulation_window
        # [PL_REFACTOR CF-03] Shape of the frames currently accumulated. All rolling
        # state below (window / running-sum / EMA results) is shape-bound, so a
        # mid-stream frame-shape change (e.g. a live resolution switch) must reset it.
        self._frame_shape: tuple[int, ...] | None = None
        self._result: np.ndarray | None = None
        self._result_y: np.ndarray | None = None
        self._result_cr: np.ndarray | None = None
        self._result_cb: np.ndarray | None = None
        self._window: deque[np.ndarray] = deque(maxlen=self._window_size)
        # Parallel deque of motion masks (bool ndarray (H, W)) for each frame
        # stored in `_window`. `None` slots mean "no mask was active when this
        # frame was added". Used to build a union-of-masks dead zone across the
        # full buffer lifetime — see _make_dead_zone().
        self._window_masks: deque["np.ndarray | None"] = deque(maxlen=self._window_size)
        self._running_sum: np.ndarray | None = None
        # [PL_REFACTOR CF-02] Incremental ROLLING_WEIGHTED state. The live weighted
        # strategy is a positional recency ramp (weight i for the i-th oldest frame),
        # so the result is `Σ i·fᵢ / S` with `S = n(n+1)/2`. Both sums are maintained
        # in float64 and advanced in O(1) full-frame ops per frame (was O(window)).
        # `_wsum_deque`/`_wsum_last` detect when the running sums are still valid for
        # a pure delta step (same deque object, this frame is the only append since)
        # vs. must be rebuilt from the window (first call, reset, window resize, or a
        # hot strategy excursion that advanced the window behind our back).
        self._wsum: np.ndarray | None = None       # Σ i·fᵢ  (float64)
        self._psum: np.ndarray | None = None       # Σ fᵢ    (float64)
        self._wsum_deque: "deque[np.ndarray] | None" = None
        self._wsum_last: np.ndarray | None = None
        # [SP_TAC_02_02 v1.5] Dead-zone snapshot from the most recent rolling
        # strategy call — used by `update()` for the final composite so
        # buffer-history motion pixels show the raw current frame (bypassing
        # the smeared subpixel-fused / chroma-EMA blended output entirely).
        # EMA strategy doesn't populate this (no buffer history).
        self._last_dead_zone: np.ndarray | None = None
        # [SP_TAC_02_02] Block-motion gate state — default None (no gating)
        self._block_motion_config: "BlockMotionConfig | None" = None
        self._block_detector: "BlockMotionDetector | None" = None
        # [C_PO_03_01_11] Motion ratio of the most recent update() (None when the
        # gate is off / warming up) — read by the loop for StreamSceneState.
        self.last_motion_ratio: float | None = None
        self.apply_block_motion(config.block_motion)

    def _make_dead_zone(
        self, current_mask: "np.ndarray | None", shape_hw: tuple[int, int],
    ) -> "np.ndarray | None":
        """Union of the current-frame motion mask with every motion mask still
        living in `_window_masks`. Returns None when there is nothing to purge.

        This makes motion detection **sticky for the buffer's lifetime**: once
        a block is marked motion in any frame currently in the buffer, that
        position keeps getting overwritten with the latest current frame in
        every past entry until the originating mask is evicted via FIFO.
        """
        parts: list[np.ndarray] = []
        for m in self._window_masks:
            if m is not None and m.shape == shape_hw:
                parts.append(m)
        if current_mask is not None and current_mask.shape == shape_hw:
            parts.append(current_mask)
        if not parts:
            return None
        out = parts[0].copy()
        for m in parts[1:]:
            out |= m
        return out

    def _push_mask(self, mask: "np.ndarray | None") -> None:
        """Append a mask slot in sync with `_window.append`. Must be called
        immediately after each `self._window.append(frame)` to keep the two
        deques aligned."""
        self._window_masks.append(mask)

    def apply_block_motion(self, block_motion: "BlockMotionConfig | None") -> None:
        """(Re)build the block-motion detector from config. Called on init and
        on hot config update — any change in any knob rebuilds the detector
        from scratch (warmup restarts)."""
        from .motion import create_block_motion_detector
        prev = self._block_motion_config
        if prev is not None and block_motion is not None and prev == block_motion:
            return  # no change, keep state
        self._block_motion_config = block_motion
        if block_motion is None or not block_motion.enabled:
            self._block_detector = None
            # Drop stored masks so they stop influencing future purges.
            self._window_masks.clear()
            # Repopulate parallel slots with None so the deques stay aligned
            # with `_window` (length-wise).
            for _ in range(len(self._window)):
                self._window_masks.append(None)
            return
        self._block_detector = create_block_motion_detector(block_motion)
        # When (re)enabling, reset accumulated mask history: any previous
        # state would be from a different config and stale.
        self._window_masks.clear()
        for _ in range(len(self._window)):
            self._window_masks.append(None)

    # ITU-R 601 luma weights — identical to the Y row of cv2 RGB2YCrCb for float input.
    _LUMA_WEIGHTS = np.array([0.299, 0.587, 0.114], dtype=np.float32)

    @staticmethod
    def _rgb_to_ycrcb(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        ycrcb = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
        return ycrcb[..., 0], ycrcb[..., 1], ycrcb[..., 2]

    @classmethod
    def _rgb_luma(cls, rgb: np.ndarray) -> np.ndarray:
        # [C_PO_03_01_09] The rolling-mean/weighted paths need ONLY the Y channel of
        # the blended RGB — a dot product replaces the full 3-channel cvtColor pass
        # (Cr/Cb of the mean were discarded). Same coefficients as cv2's float path;
        # difference is float summation order (≤ a few ulp).
        return rgb @ cls._LUMA_WEIGHTS

    @staticmethod
    def _ycrcb_to_rgb(y: np.ndarray, cr: np.ndarray, cb: np.ndarray) -> np.ndarray:
        # [PL_TAC perf] cv2.merge replaces np.dstack(...).astype(np.float32): the channels
        # are already float32 (blend results), so the astype was a redundant full-frame copy
        # and dstack is slower than merge. Measured ~3.85 → ~0.30 ms/frame on 640×480. The
        # YCrCb2RGB output is a fresh owned array → clip in place. Bit-identical assembly.
        merged = cv2.merge([y, cr, cb])
        rgb = cv2.cvtColor(merged, cv2.COLOR_YCrCb2RGB)
        np.clip(rgb, 0.0, 1.0, out=rgb)
        return rgb

    # [SP_TAC_02_02] Streaming block-motion gate (single detector, optional). Shared by
    # the CPU update() path and the resident-EMA prelude ([PL_PO Phase 6c]) — both need
    # the same per-frame motion mask + last_motion_ratio bookkeeping.
    def compute_zone_mask(self, f: np.ndarray) -> np.ndarray | None:
        self.last_motion_ratio = None
        if self._block_detector is None:
            return None
        # Detector expects uint8 RGB; reconstruct from the float32 input.
        frame_uint8 = (np.clip(f, 0.0, 1.0) * 255.0).astype(np.uint8)
        zone = self._block_detector.apply(frame_uint8)
        # Skip the mask on the first frame (no reference yet — empty mask).
        if not zone.is_warmup:
            self.last_motion_ratio = zone.motion_ratio
            if zone.mask.shape == f.shape[:2]:
                return zone.mask
        return None

    # [PL_PO Phase 6c] Drop the blend state so a frame degraded from the resident EMA
    # path restarts from the raw frame instead of blending into minutes-old state.
    def reset_state(self) -> None:
        self._result = None
        self._result_y = None
        self._result_cr = None
        self._result_cb = None
        self._window.clear()
        self._window_masks.clear()
        self._running_sum = None
        # [PL_REFACTOR CF-02] Drop the incremental weighted running sums too.
        self._wsum = None
        self._psum = None
        self._wsum_deque = None
        self._wsum_last = None
        self._frame_shape = None

    _ZONE_UNSET: Any = object()

    def update(self, frame: np.ndarray, zone_mask: Any = _ZONE_UNSET) -> np.ndarray:
        # [C_PO_03_01_09] float32 fast-path (same convention as restoration._as_float01):
        # the stream feeds already-normalized float32 in [0,1] (to_float32 at loop entry,
        # clipped pre-correction output) — a second to_float32 here is a redundant
        # full-frame clip-copy (~1.4 ms @640×480). update() itself never mutates `f`
        # (blends allocate; copyto reads it). OWNERSHIP CONTRACT: a float32 frame is
        # MOVED, not borrowed — rolling strategies keep it in `_window` across calls
        # (SUBPIXEL's dead-zone purge may later write into it), so the caller must not
        # mutate the frame after update() returns. The stream loop satisfies this by
        # rebinding a fresh buffer every frame.
        f = frame if frame.dtype == np.float32 else to_float32(frame)

        # [PL_REFACTOR CF-03] A frame whose shape differs from the accumulated state
        # (live resolution change) would otherwise raise inside np.stack / running-sum /
        # EMA blending — and that crash is swallowed by the processing loop's catch-all,
        # silently stalling output. Drop stale state and restart accumulation cleanly.
        if self._frame_shape is not None and self._frame_shape != f.shape:
            self.reset_state()
        self._frame_shape = f.shape

        # [PL_PO Phase 6c review #3] The block detector is stateful (EMA reference
        # advances per apply) — when the caller already computed this frame's mask for
        # the resident prelude, reuse it instead of stepping the detector twice.
        if zone_mask is RollingAccumulator._ZONE_UNSET:
            zone_mask = self.compute_zone_mask(f)

        # Reset the dead-zone snapshot — only rolling strategies populate it.
        self._last_dead_zone = None

        # Base strategy blending — pass zone_mask so internal state at motion
        # pixels is reset/purged rather than carrying ghost data forward.
        if self._strategy == StreamAccumulationStrategy.EMA:
            blended = self._update_ema(f, zone_mask)
        elif self._strategy == StreamAccumulationStrategy.ROLLING_MEAN:
            blended = self._update_rolling_mean(f, zone_mask)
        elif self._strategy == StreamAccumulationStrategy.ROLLING_SUBPIXEL:
            blended = self._update_rolling_subpixel(f, zone_mask)
        else:
            blended = self._update_rolling_weighted(f, zone_mask)

        # [SP_TAC_02_02 v1.5] Composite mask selection:
        #   - EMA: just the current-frame mask (no buffer history to mind).
        #   - Rolling strategies: the buffer-lifetime dead_zone — purged past
        #     frames still influence the blended output for window_size frames
        #     after they hit, so we need to override those pixels with the
        #     raw current frame, not just pixels flagged in this frame.
        #     This fixes chroma ghost (MEAN/WEIGHTED) and subpixel smearing
        #     (SUBPIXEL warps purged pixels to fractional positions → blur).
        composite_mask = (
            self._last_dead_zone
            if self._last_dead_zone is not None
            else zone_mask
        )

        # Final compositing: composite_mask pixels take the current raw frame.
        # ROLLING_SUBPIXEL produces a 2× upscaled output, so the mask is
        # upsampled via NEAREST and `f` is bicubic-upscaled to match.
        if composite_mask is not None:
            if blended.shape[:2] == f.shape[:2]:
                mask3 = (
                    composite_mask[:, :, np.newaxis]
                    if blended.ndim == 3
                    else composite_mask
                )
                # In-place copy where True — avoids a fresh 3-channel float32
                # alloc per frame.
                np.copyto(blended, f, where=mask3)
                return blended
            bh, bw = blended.shape[:2]
            mh, mw = composite_mask.shape
            if bh % mh == 0 and bw % mw == 0 and bh // mh == bw // mw:
                mask_hr = cv2.resize(
                    composite_mask.astype(np.uint8), (bw, bh),
                    interpolation=cv2.INTER_NEAREST,
                ).astype(bool)
                f_hr = cv2.resize(f, (bw, bh), interpolation=cv2.INTER_CUBIC)
                mask3 = mask_hr[:, :, np.newaxis] if blended.ndim == 3 else mask_hr
                np.copyto(blended, f_hr, where=mask3)
                return blended

        return blended

    def _adaptive_ema_gain(
        self, y: np.ndarray, y_prev: np.ndarray,
    ) -> np.ndarray | None:
        """[SP_TAC_01_04] Per-pixel EMA gain ``g ∈ [0, 1]`` from the adaptive
        threshold, or ``None`` when the gate is disabled (caller keeps the
        bit-exact scalar-α path).

        ``thr(y_prev) = k·√(a + b·y_prev)`` floored at ``ADAPTIVE_EPS`` to keep
        SOFT's ``Δ/thr`` finite at black pixels. HARD → step (Δ>thr → 1);
        SOFT → ramp ``clamp(Δ/thr − 1, 0, 1)`` (r≤1→0, r≥2→1).
        """
        cfg = self._ema_adaptive
        if cfg is None or not cfg.enabled:
            return None
        thr = np.maximum(
            cfg.sensitivity_k * np.sqrt(cfg.noise_floor + cfg.shot_slope * y_prev),
            self.ADAPTIVE_EPS,
        )
        delta = np.abs(y - y_prev)
        if cfg.mode == EmaThresholdMode.HARD:
            return (delta > thr).astype(np.float32)
        return np.clip(delta / thr - 1.0, 0.0, 1.0).astype(np.float32)

    def _adaptive_hard_mask(self, y: np.ndarray, y_prev: np.ndarray) -> np.ndarray:
        """[SP_TAC_01_04] HARD-mode gate as a cv2 uint8 mask (0/255), no sqrt.

        ``Δ > thr`` with ``thr = max(k·√(nf + ss·y_prev), EPS)`` is compared in the
        squared domain (both sides non-negative, max commutes with squaring):
        ``Δ² > max(k²·(nf + ss·y_prev), EPS²)``. Same decision as
        `_adaptive_ema_gain(HARD)` up to float rounding at exact-threshold ties
        (~ulp-rare, verified mask-identical on fuzz — see tests). ~2.5 ms cheaper
        per frame than the sqrt path (spike precorr_accum_30ms; rule
        numpy-broadcast-vs-cv2-primitives).
        """
        cfg = self._ema_adaptive
        k2 = float(cfg.sensitivity_k) ** 2
        # thr² = k²·nf + k²·ss·y_prev  (affine in y_prev — one fused pass)
        thr2 = cv2.addWeighted(y_prev, k2 * float(cfg.shot_slope), y_prev, 0.0, k2 * float(cfg.noise_floor))
        np.maximum(thr2, float(self.ADAPTIVE_EPS) ** 2, out=thr2)
        delta = cv2.absdiff(y, y_prev)
        d2 = cv2.multiply(delta, delta)
        return cv2.compare(d2, thr2, cv2.CMP_GT)

    def _update_ema(self, frame: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
        """EMA blend with optional motion-mask state purge.

        Where ``mask`` is True, the EMA state is reset to the current frame's
        value rather than blended — this prevents ghost trails from carrying
        forward when the moving object leaves the zone.

        When the adaptive threshold ([SP_TAC_01_04]) is enabled, each pixel's
        effective α is lifted by the per-pixel gain ``g``: ``α_eff = α + (1−α)·g``
        (and ``α_c + (1−α_c)·g`` for chroma). The block-motion ``mask`` reset
        stays and combines as a **union** — a pixel takes the raw frame if the
        mask flags it OR its gain forces α_eff → 1.
        """
        if frame.ndim < 3 or frame.shape[2] != 3:
            if self._result is None:
                self._result = frame.copy()
            else:
                g = self._adaptive_ema_gain(frame, self._result)
                if g is None:
                    self._result = self._alpha * frame + (1.0 - self._alpha) * self._result
                else:
                    a_eff = self._alpha + (1.0 - self._alpha) * g
                    self._result = a_eff * frame + (1.0 - a_eff) * self._result
                if mask is not None and mask.shape == frame.shape[:2]:
                    self._result = np.where(mask, frame, self._result)
            return self._result

        chroma_alpha = self._alpha * self.CHROMA_FACTOR
        cfg = self._ema_adaptive
        use_hard = cfg is not None and cfg.enabled and cfg.mode == EmaThresholdMode.HARD

        if self._result_y is None:
            y, cr, cb = self._rgb_to_ycrcb(frame)
            self._result_y = y.copy()
            self._result_cr = cr.copy()
            self._result_cb = cb.copy()
        elif use_hard:
            # [SP_TAC_01_04] HARD gate is binary → a_eff ∈ {α, 1}, so the per-pixel-alpha
            # arithmetic collapses to a scalar blend + raw overwrite at gated pixels:
            # bit-exact for gated pixels (1·cur + 0·prev == cur), ≤1e-7 for blended ones
            # (cv2.addWeighted vs numpy fp ordering). ~9 ms cheaper @640×480 (spike
            # precorr_accum_30ms; rule numpy-broadcast-vs-cv2-primitives). cv2.split gives
            # contiguous channels (cv2 ops reject strided views).
            y, cr, cb = cv2.split(cv2.cvtColor(frame, cv2.COLOR_RGB2YCrCb))
            assert self._result_cr is not None and self._result_cb is not None
            prev_y, prev_cr, prev_cb = self._result_y, self._result_cr, self._result_cb
            gate = self._adaptive_hard_mask(y, prev_y)
            new_y = cv2.addWeighted(y, self._alpha, prev_y, 1.0 - self._alpha, 0.0)
            new_cr = cv2.addWeighted(cr, chroma_alpha, prev_cr, 1.0 - chroma_alpha, 0.0)
            new_cb = cv2.addWeighted(cb, chroma_alpha, prev_cb, 1.0 - chroma_alpha, 0.0)
            cv2.copyTo(y, gate, new_y)
            cv2.copyTo(cr, gate, new_cr)
            cv2.copyTo(cb, gate, new_cb)
            if mask is not None and mask.shape == y.shape:
                np.copyto(new_y, y, where=mask)
                np.copyto(new_cr, cr, where=mask)
                np.copyto(new_cb, cb, where=mask)
            self._result_y, self._result_cr, self._result_cb = new_y, new_cr, new_cb
        else:
            y, cr, cb = self._rgb_to_ycrcb(frame)
            # _result_{y,cr,cb} are set together — narrow all three for the blend.
            assert self._result_cr is not None and self._result_cb is not None
            prev_y, prev_cr, prev_cb = self._result_y, self._result_cr, self._result_cb
            g = self._adaptive_ema_gain(y, prev_y)
            if g is None:
                self._result_y = self._alpha * y + (1.0 - self._alpha) * prev_y
                self._result_cr = chroma_alpha * cr + (1.0 - chroma_alpha) * prev_cr
                self._result_cb = chroma_alpha * cb + (1.0 - chroma_alpha) * prev_cb
            else:
                ay = self._alpha + (1.0 - self._alpha) * g
                ac = chroma_alpha + (1.0 - chroma_alpha) * g
                self._result_y = ay * y + (1.0 - ay) * prev_y
                self._result_cr = ac * cr + (1.0 - ac) * prev_cr
                self._result_cb = ac * cb + (1.0 - ac) * prev_cb
            if mask is not None and mask.shape == y.shape:
                self._result_y = np.where(mask, y, self._result_y)
                self._result_cr = np.where(mask, cr, self._result_cr)
                self._result_cb = np.where(mask, cb, self._result_cb)

        return self._ycrcb_to_rgb(self._result_y, self._result_cr, self._result_cb)

    def _purge_window_dead_zone(
        self, dead_zone: np.ndarray, frame: np.ndarray,
    ) -> None:
        """In-place overwrite of every buffered past frame at the dead_zone
        pixels with the current frame's values. Uses np.copyto to avoid the
        per-iteration (H, W, 3) allocation that np.where would do.

        Used by ROLLING_SUBPIXEL only (v1.7): MEAN/WEIGHTED no longer purge —
        the update() composite owns their dead-zone (see _update_rolling_mean).
        SUBPIXEL still needs it because the fuse warps buffered frames, so a
        ghost lands at a shifted pixel the composite would not cover."""
        mask_b = dead_zone[:, :, np.newaxis] if frame.ndim == 3 else dead_zone
        for past in self._window:
            if past.shape == frame.shape:
                np.copyto(past, frame, where=mask_b)

    def _update_rolling_mean(
        self, frame: np.ndarray, mask: np.ndarray | None = None,
    ) -> np.ndarray:
        """Rolling-mean blend with buffer-lifetime motion-mask dead-zone.

        The dead zone is the union of every motion mask still in the buffer
        plus the current frame's mask. As of v1.7 the buffer is NOT physically
        purged here — the update() composite overrides the whole dead-zone with
        the current frame, so the dead-zone effect is applied at output and
        ``running_sum`` stays incremental (see the comment in the body). The
        chroma-EMA state reset below is kept for clean colour after un-stick.
        """
        # [PL_TAC perf, SP_TAC_02_02 v1.7] The buffer-lifetime dead-zone is already applied by
        # the final composite in update(), which overrides EVERY sticky-zone pixel with the
        # current frame. Physically purging all buffered frames + rebuilding running_sum each
        # frame (O(window) copyto + float64 re-sum, ~80 ms at window 16) produced luma values
        # the composite then discards. We keep running_sum incremental (FIFO) and let the
        # composite own the dead-zone. Output is frame-identical (verified). The chroma EMA
        # *state* reset below is retained — it persists across frames, so (unlike the per-frame
        # luma composite) it is needed to keep colour clean when a pixel later un-sticks.
        dead_zone = self._make_dead_zone(mask, frame.shape[:2])
        # Stash for the composite step in update().
        self._last_dead_zone = dead_zone

        if self._running_sum is None:
            self._running_sum = sum(
                (f.astype(np.float64) for f in self._window),
                np.zeros_like(frame, dtype=np.float64),
            )

        if len(self._window) == self._window.maxlen:
            self._running_sum -= self._window[0]
        self._window.append(frame)
        self._push_mask(mask)
        self._running_sum += frame
        rgb_mean = (self._running_sum / len(self._window)).astype(np.float32)

        if rgb_mean.ndim < 3 or rgb_mean.shape[2] != 3:
            return rgb_mean

        y_mean = self._rgb_luma(rgb_mean)
        _y_cur, cr_cur, cb_cur = self._rgb_to_ycrcb(frame)
        chroma_alpha = 1.0 / max(len(self._window) / self.CHROMA_FACTOR, 1.0)
        prev_cr, prev_cb = self._result_cr, self._result_cb
        if prev_cr is None or prev_cb is None:
            cr_new, cb_new = cr_cur.copy(), cb_cur.copy()
        else:
            cr_new = chroma_alpha * cr_cur + (1.0 - chroma_alpha) * prev_cr
            cb_new = chroma_alpha * cb_cur + (1.0 - chroma_alpha) * prev_cb
            # [SP_TAC_02_02 v1.5] Chroma EMA is mask-aware. Reset to current
            # chroma at every dead-zone pixel — otherwise the long chroma
            # time-constant (~1/(window/CHROMA_FACTOR) ≈ 0.04 / 24 frames)
            # carries the old colour forward, producing a visible chroma
            # ghost after motion ends.
            if dead_zone is not None and dead_zone.shape == cr_cur.shape:
                np.copyto(cr_new, cr_cur, where=dead_zone)
                np.copyto(cb_new, cb_cur, where=dead_zone)
        self._result_cr, self._result_cb = cr_new, cb_new

        return self._ycrcb_to_rgb(y_mean, cr_new, cb_new)

    def _update_rolling_weighted(
        self, frame: np.ndarray, mask: np.ndarray | None = None,
    ) -> np.ndarray:
        # [PL_TAC perf, SP_TAC_02_02 v1.7] No buffer purge — the composite in update() owns the
        # dead-zone (see _update_rolling_mean). [PL_REFACTOR CF-02] The weighted sum is now
        # maintained incrementally (see below) instead of rescanning the window each frame.
        dead_zone = self._make_dead_zone(mask, frame.shape[:2])
        self._last_dead_zone = dead_zone

        window = self._window
        was_full = len(window) == window.maxlen
        evicted = window[0] if was_full else None
        window.append(frame)
        self._push_mask(mask)
        n = len(window)

        # [PL_REFACTOR CF-02] Positional recency-ramp weighted mean — the i-th oldest
        # buffered frame gets weight i, so the result is `Σ i·fᵢ / S`, S = n(n+1)/2.
        # Maintain `_wsum = Σ i·fᵢ` and `_psum = Σ fᵢ` incrementally (O(1) full-frame
        # ops/frame) instead of rescanning the whole window every frame (was O(window),
        # the CF-02 hot-path cost). A pure delta step is valid only when the running
        # sums are still the ones we left last frame: same deque object AND the prior
        # newest frame is now the second-newest (no window resize / hot strategy
        # excursion moved the window behind us) — otherwise rebuild exactly from the
        # window. Like ROLLING_MEAN's running_sum this keeps float64 accumulators with
        # FIFO subtraction; output matches the fresh scan within float tolerance.
        can_delta = (
            self._wsum is not None
            and self._psum is not None
            and self._wsum_deque is window
            and n >= 2
            and window[-2] is self._wsum_last
        )
        if can_delta:
            assert self._wsum is not None and self._psum is not None
            ff = frame.astype(np.float64)
            if was_full:
                assert evicted is not None
                # Window slid: f_old leaves (its rank-1 term vanishes), every surviving
                # frame drops one rank (−Σfᵢ over the pre-eviction window), and the new
                # frame enters at the top rank n.
                self._wsum += n * ff
                self._wsum -= self._psum          # OLD Σfᵢ, before the eviction update
                self._psum += ff
                self._psum -= evicted.astype(np.float64)
            else:
                # Window grew: existing ranks unchanged, new frame enters at rank n.
                self._wsum += n * ff
                self._psum += ff
        else:
            self._psum = np.zeros(frame.shape, dtype=np.float64)
            self._wsum = np.zeros(frame.shape, dtype=np.float64)
            for rank, f in enumerate(window, start=1):
                f64 = f.astype(np.float64)
                self._psum += f64
                self._wsum += rank * f64
        self._wsum_deque = window
        self._wsum_last = frame

        # S = Σ rank = n(n+1)/2; weight of the newest (rank n) frame = n/S = 2/(n+1).
        weight_sum = n * (n + 1) / 2.0
        newest_weight = 2.0 / (n + 1)
        rgb_w = (self._wsum / weight_sum).astype(np.float32)

        if rgb_w.ndim < 3 or rgb_w.shape[2] != 3:
            return rgb_w

        y_w = self._rgb_luma(rgb_w)
        _y_cur, cr_cur, cb_cur = self._rgb_to_ycrcb(frame)
        chroma_alpha = newest_weight * self.CHROMA_FACTOR
        prev_cr, prev_cb = self._result_cr, self._result_cb
        if prev_cr is None or prev_cb is None:
            cr_new, cb_new = cr_cur.copy(), cb_cur.copy()
        else:
            cr_new = chroma_alpha * cr_cur + (1.0 - chroma_alpha) * prev_cr
            cb_new = chroma_alpha * cb_cur + (1.0 - chroma_alpha) * prev_cb
            # [SP_TAC_02_02 v1.5] Chroma EMA mask-aware reset (see rolling-mean comment).
            if dead_zone is not None and dead_zone.shape == cr_cur.shape:
                np.copyto(cr_new, cr_cur, where=dead_zone)
                np.copyto(cb_new, cb_cur, where=dead_zone)
        self._result_cr, self._result_cb = cr_new, cb_new

        return self._ycrcb_to_rgb(y_w, cr_new, cb_new)

    def _update_rolling_subpixel(
        self, frame: np.ndarray, mask: np.ndarray | None = None,
    ) -> np.ndarray:
        # Purge buffer-lifetime motion zones from past entries before fusion —
        # see _update_rolling_mean.
        dead_zone = self._make_dead_zone(mask, frame.shape[:2])
        if dead_zone is not None and self._window:
            self._purge_window_dead_zone(dead_zone, frame)
        self._last_dead_zone = dead_zone

        self._window.append(frame)
        self._push_mask(mask)
        if len(self._window) < 2:
            return frame
        from .accumulation import _fuse_on_hr_grid
        from .models import SubpixelFusion
        frames = list(self._window)
        fused, _ = _fuse_on_hr_grid(frames, fusion=SubpixelFusion.MEAN, scale=2)
        return fused


class OutputDoubleBuffer:
    """Thread-safe front/back buffer with atomic swap."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._front: np.ndarray | None = None
        self._frame_number: int = 0

    def swap(self, new_frame: np.ndarray, frame_number: int) -> None:
        with self._lock:
            self._front = new_frame
            self._frame_number = frame_number

    def read(self) -> tuple[np.ndarray | None, int]:
        with self._lock:
            return self._front, self._frame_number


class StreamManager:
    """Manages video stream lifecycle: start/stop/get_frame."""

    def __init__(self) -> None:
        self._active_stream: _StreamContext | None = None
        self._lock = threading.Lock()

    def start(self, config: PipelineConfig, camera_service: CameraService | None = None) -> str:
        with self._lock:
            if self._active_stream is not None and self._active_stream.running:
                raise WebcamUpscaleError("STREAM_ALREADY_RUNNING", "A stream is already active")
            stream_id = uuid.uuid4().hex[:12]
            ctx = _StreamContext(stream_id, config, camera_service)
            ctx.start()
            self._active_stream = ctx
            return stream_id

    def stop(self, stream_id: str) -> StreamStats:
        with self._lock:
            ctx = self._active_stream
            if ctx is None or ctx.stream_id != stream_id:
                raise WebcamUpscaleError("STREAM_NOT_FOUND", f"Stream {stream_id} not found")
            ctx.stop()
            self._active_stream = None
            return ctx.stats

    def update_config(self, stream_id: str, config: PipelineConfig) -> None:
        with self._lock:
            ctx = self._active_stream
            if ctx is None or ctx.stream_id != stream_id:
                raise WebcamUpscaleError("STREAM_NOT_FOUND", f"Stream {stream_id} not found")
            ctx.update_config(config)

    def get_frame(self, stream_id: str) -> tuple[np.ndarray, int, float]:
        with self._lock:
            ctx = self._active_stream
        if ctx is None or ctx.stream_id != stream_id:
            raise WebcamUpscaleError("STREAM_NOT_FOUND", f"Stream {stream_id} not found")
        frame, frame_num = ctx.output_buffer.read()
        if frame is None:
            raise WebcamUpscaleError("NO_FRAME_YET", "Stream started but no frame produced yet")
        return frame, frame_num, ctx.stats.actual_fps

    @property
    def active_stream_id(self) -> str | None:
        ctx = self._active_stream
        return ctx.stream_id if ctx is not None and ctx.running else None


class _StreamContext:
    """Internal stream state — threads, buffers, stats."""

    def __init__(self, stream_id: str, config: PipelineConfig, camera_service: CameraService | None = None) -> None:
        self.stream_id = stream_id
        self.config = config
        self.camera_service = camera_service
        self.stream_config: StreamConfig = config.stream or StreamConfig(enabled=True)
        self.stages: PipelineStageFlags = config.stages if config.stages is not None else (resolve_mode_to_stages(config.mode) if config.mode else PipelineStageFlags())

        self.input_queue: queue.Queue[Frame | None] = queue.Queue(
            maxsize=self.stream_config.input_queue_capacity
        )
        self.output_buffer = OutputDoubleBuffer()
        self.stats = StreamStats(active=True)
        self.running = False
        self._stop_event = threading.Event()
        self._capture_thread: threading.Thread | None = None
        self._processing_thread: threading.Thread | None = None
        self._fps_times: deque[float] = deque(maxlen=30)
        # [TD_20260710_dead-target-fps] Processing fps-ceiling pacing state.
        self._last_processed_ts = 0.0

    def start(self) -> None:
        self.running = True
        self._capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._processing_thread = threading.Thread(target=self._processing_loop, daemon=True)
        self._capture_thread.start()
        self._processing_thread.start()

    def update_config(self, config: PipelineConfig) -> None:
        self.config = config
        self.stages = config.stages if config.stages is not None else (resolve_mode_to_stages(config.mode) if config.mode else PipelineStageFlags())
        # [PL_REFACTOR CF-07b] Monotonic counter (not a bool flag), same rationale as
        # _param_caches_version below: a hot calibration toggle landing between the loop's
        # read and clear of a bool would be silently swallowed. The loop compares last-seen.
        self._calibration_version = getattr(self, "_calibration_version", 0) + 1
        # [C_PO_DEC_05] Hot config update may change correction semantics — treat as
        # a scene change so the parameter caches (defects/banding/smoothing) re-lock.
        # Monotonic counter (not a bool flag): an update landing between the loop's
        # read and clear can never be swallowed — the loop compares last-seen value.
        self._param_caches_version = getattr(self, "_param_caches_version", 0) + 1

    # [SP_PO_01_10] EMA-smoothed per-stage profiling so the live display is stable
    # (raw per-frame timings jitter). α=0.25 → ~last-4-frame weighting.
    def _record_stage_timing(self, name: str, ms: float, backend: str, transfer_ms: float = 0.0) -> None:
        prev = self.stats.stage_timings.get(name)
        if prev is None:
            self.stats.stage_timings[name] = {"ms": ms, "backend": backend, "transfer_ms": transfer_ms}
        else:
            a = 0.25
            self.stats.stage_timings[name] = {
                "ms": (1.0 - a) * float(prev["ms"]) + a * ms,
                "backend": backend,
                "transfer_ms": (1.0 - a) * float(prev.get("transfer_ms", 0.0)) + a * transfer_ms,
            }

    def stop(self) -> None:
        self._stop_event.set()
        self.running = False
        self.stats.active = False
        try:
            self.input_queue.put_nowait(None)
        except queue.Full:
            pass
        if self._capture_thread:
            self._capture_thread.join(timeout=5.0)
        if self._processing_thread:
            self._processing_thread.join(timeout=5.0)

    def _capture_loop(self) -> None:
        if self.camera_service is not None:
            self._capture_from_service()
        else:
            self._capture_from_device()

    def _capture_from_service(self) -> None:
        """Read frames from CameraService — camera settings applied externally are visible immediately."""
        svc = self.camera_service
        assert svc is not None
        logger.info("Stream capture: reading from CameraService")
        last_num = -1
        fps_limit = self.config.source.fps_limit
        interval = 1.0 / fps_limit if fps_limit else 0.0
        while not self._stop_event.is_set():
            result = svc.get_frame_rgb()
            if result is None:
                time.sleep(0.01)
                continue
            rgb, num = result
            if num == last_num:
                time.sleep(0.005)
                continue
            last_num = num
            frame = Frame.from_array(rgb, time.monotonic(), f"stream:{self.stream_id}")
            try:
                self.input_queue.put_nowait(frame)
            except queue.Full:
                try:
                    self.input_queue.get_nowait()
                except queue.Empty:
                    pass
                self.input_queue.put_nowait(frame)
                self.stats.drop_count += 1
            if interval:
                time.sleep(interval)

    def _capture_from_device(self) -> None:
        """Fallback: open own cv2.VideoCapture for IP cameras."""
        source = self.config.source
        if source.type == FrameSourceType.IP_CAMERA:
            cap_source: str = source.stream_url or ""
        else:
            logger.error("Stream: no camera_service and source is not IP_CAMERA")
            self.running = False
            return

        cap = cv2.VideoCapture(cap_source)
        if not cap.isOpened():
            logger.error("Stream: failed to open %s", cap_source)
            self.running = False
            return

        fps_limit = source.fps_limit
        target_period = 1.0 / fps_limit if fps_limit else None
        try:
            while not self._stop_event.is_set():
                ok, raw = cap.read()
                if not ok or raw is None:
                    if self._stop_event.is_set():
                        break
                    time.sleep(0.01)
                    continue
                rgb = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB) if raw.ndim == 3 and raw.shape[2] == 3 else raw
                frame = Frame.from_array(rgb, time.monotonic(), f"stream:{self.stream_id}")
                try:
                    self.input_queue.put_nowait(frame)
                except queue.Full:
                    try:
                        self.input_queue.get_nowait()
                    except queue.Empty:
                        pass
                    self.input_queue.put_nowait(frame)
                    self.stats.drop_count += 1
                if target_period:
                    time.sleep(target_period)
        finally:
            cap.release()

    def _load_calibration(
        self,
    ) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
        config = self.config
        nc = config.pre_correction.noise_detection if config.pre_correction is not None else None
        if nc is None or not (nc.dark_frame_subtraction or nc.flat_field_correction):
            return None, None, None
        if config.source.type != FrameSourceType.CAMERA:
            return None, None, None
        try:
            from .noise_detection import identify_camera
            from .noise_profiles import get_calibration_arrays
            identity = identify_camera(config.source)
            df, mask, ff = get_calibration_arrays(identity.camera_id)
            if not nc.dark_frame_subtraction:
                df = None
            if not nc.flat_field_correction:
                ff = None
            if df is not None or ff is not None:
                logger.info("Stream: calibration loaded for %s (dark=%s flat=%s, %d defects)",
                            identity.camera_name, df is not None, ff is not None,
                            int(mask.any(axis=2).sum()) if mask is not None else 0)
            return df, mask, ff
        except Exception:
            logger.debug("Stream: could not load calibration", exc_info=True)
            return None, None, None

    def _processing_loop(self) -> None:
        accumulator = RollingAccumulator(self.stream_config)
        dark_frame, defect_mask, flat_field = self._load_calibration()
        # [PL_REFACTOR CF-07b] Baseline the last-seen calibration version after the initial
        # load; a hot update_config bumps _calibration_version and the loop reloads on change.
        seen_calibration_version = getattr(self, "_calibration_version", 0)
        # [C_PO_03_01_11] Per-stream rolling scene statistics + [C_PO_03_01_10]
        # parameter caches (defect/banding throttle state, pre-correction smoothing).
        scene = StreamSceneState()
        defect_state = AdaptiveDefectState()
        precorr_params: dict = {}
        seen_caches_version = getattr(self, "_param_caches_version", 0)
        # [PL_PO Phase 6b] [SP_PO_01_09] Resident chain executor — per-stream persistent
        # GPU state; invalidated by the same scene_change/config-version triggers below.
        resident_executor = ResidentChainExecutor()

        while not self._stop_event.is_set() or not self.input_queue.empty():
            cur_calibration_version = getattr(self, "_calibration_version", 0)
            if cur_calibration_version != seen_calibration_version:
                dark_frame, defect_mask, flat_field = self._load_calibration()
                seen_calibration_version = cur_calibration_version
                # New calibration arrays → drop the device-side "calib:" slots
                # (flat field / banding) so the resident zone re-uploads them.
                resident_executor.on_config_change()
            try:
                frame = self.input_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if frame is None:
                break

            stages = self.stages
            config = self.config

            # [TD_20260710_dead-target-fps] `StreamConfig.target_fps` is the PROCESSING
            # fps ceiling: frames arriving faster than the target are dropped before the
            # pipeline (display keeps the last output). Validated by the model (≥5) but
            # previously consumed by nothing — the UI field was inert. Hot-updatable:
            # read from the live config each frame. Camera capture pacing is separate
            # (`source.fps_limit`, capture thread).
            target_fps = config.stream.target_fps if config.stream is not None else 0.0
            if target_fps and target_fps > 0.0:
                now_ts = time.monotonic()
                period = 1.0 / target_fps
                if now_ts - self._last_processed_ts < period:
                    self.stats.drop_count += 1
                    continue
                # Credit-based schedule (review W1): advance by the period, not to `now`
                # — anchoring to `now` quantizes the rate to input-frame boundaries
                # (a 20 fps camera at target 15 would drop to 10). The `now - period`
                # clamp bounds the accumulated credit to one period.
                self._last_processed_ts = max(self._last_processed_ts + period, now_ts - period)

            # [SP_PO_02_01] Resolve the GPU acceleration plan from the (hot-updatable)
            # config each frame — query is cached, resolve is a tiny dict build. None →
            # all-CPU (pre-C_PO stream behavior). Level 1 (UMat) covers DeBlur + Upscale;
            # rolling accumulation (EMA, chroma-aware) stays on CPU.
            opt = config.optimization
            if opt is not None:
                _caps = query_gpu_capabilities()
                # [PL_PO Phase 6b] RESIDENT is implemented for the stream's [5]+[6]
                # segment; other stages still degrade to UMAT/CPU until 6c-6f.
                _plan = clamp_plan_to_implemented(
                    resolve_acceleration_plan(opt, _caps), _caps,
                    implemented=STREAM_RESIDENT_STAGES,
                )
                resident_executor.state.vram_budget_mb = opt.gpu.vram_budget_mb
            else:
                _plan = None

            # Returns (result, backend_label, transfer_ms) — backend reflects what
            # actually ran (a UMAT-planned stage that did no device op reports CPU).
            def _dispatch(stage, run):
                backend = (
                    _plan.per_stage_backend.get(stage, StageBackend.CPU)
                    if _plan is not None else StageBackend.CPU
                )
                # RESIDENT here means the executor declined this frame (method outside
                # the resident vocabulary / self-test fail) → degrade to the UMat path.
                if backend in (StageBackend.UMAT, StageBackend.RESIDENT):
                    res, ops = run_with_cpu_fallback(StageBackend.UMAT, run)
                    if ops.upload_count > 0:
                        return res, ops.effective_backend.value, ops.transfer_ms
                    return res, StageBackend.CPU.value, 0.0
                return run(StageOps()), StageBackend.CPU.value, 0.0

            try:
                current = to_float32(frame.pixels)

                # [C_PO_03_01_11] Scene statistics + cache-invalidation signal.
                # [C_PO_DEC_05] option B: caches refresh on interval AND on scene_change.
                cur_version = getattr(self, "_param_caches_version", 0)
                if cur_version != seen_caches_version:
                    seen_caches_version = cur_version
                    scene.force_change()
                    resident_executor.on_config_change()
                if scene.begin_frame(current):
                    defect_state.invalidate()
                    precorr_params.clear()
                    resident_executor.on_scene_change()

                # Pre-correction (defect removal + WB/gamma/levels).
                # [PL_PO Phase 6d] When the plan places PRE_CORRECTION on RESIDENT,
                # only the CPU prelude runs here (noise CPU steps + parameter
                # estimation on the subsample); the full-frame corrections join the
                # resident segment below. The prelude steps the throttle/smoothing
                # state, so a declined segment must apply the SAME plan on CPU —
                # never re-run pre_correct_image for the frame.
                # Size gate (measured 2026-06-10, RTX 2080 Ti): the ~20-kernel
                # resident chain + upload/minMaxLoc sync loses to the CPU LUT path
                # below ~0.6 MP (640×480: 0.81×; 960×540: 0.95×) and wins above
                # (1280×720: 1.30×, 1080p: 1.19×) — small frames stay on CPU.
                _precorr_plan = None
                _precorr_prelude_ms = 0.0
                if (stages.pre_correction and config.pre_correction is not None
                        and config.pre_correction.enabled):
                    _t0 = time.perf_counter()
                    _res_precorr = (
                        _plan is not None
                        and _plan.per_stage_backend.get(PipelineStage.PRE_CORRECTION)
                        is StageBackend.RESIDENT
                        and current.ndim == 3 and current.shape[2] == 3
                        and current.shape[0] * current.shape[1]
                        >= _PRECORR_RESIDENT_MIN_PIXELS
                    )
                    if _res_precorr:
                        _precorr_plan = estimate_pre_correction(
                            current, config.pre_correction,
                            dark_frame, defect_mask, flat_field,
                            detection_state=defect_state,
                            param_state=precorr_params,
                        )
                        current = _precorr_plan.frame
                        nr = _precorr_plan.noise_result
                        if nr:
                            self.stats.noise_defects_found = nr.defects_found
                            self.stats.noise_defects_corrected = nr.defects_corrected
                            self.stats.dark_frame_applied = nr.dark_frame_applied
                            scene.report_noise_sigma(nr.noise_sigma)
                        _precorr_prelude_ms = (time.perf_counter() - _t0) * 1000.0
                        # Stage timing is recorded after the resident segment resolves
                        # (RESIDENT when the executor takes it, CPU on decline).
                    else:
                        # consume_input: `current` is this loop's fresh to_float32 output
                        # (scene.begin_frame kept only scalars) and is rebound to pc.image
                        # right below — ownership transfer saves a full-frame clip-copy.
                        pc = pre_correct_image(
                            current, config.pre_correction,
                            dark_frame, defect_mask, flat_field,
                            detection_state=defect_state,
                            param_state=precorr_params,
                            consume_input=True,
                        )
                        current = pc.image
                        if pc.noise_result:
                            self.stats.noise_defects_found = pc.noise_result.defects_found
                            self.stats.noise_defects_corrected = pc.noise_result.defects_corrected
                            self.stats.dark_frame_applied = pc.noise_result.dark_frame_applied
                            scene.report_noise_sigma(pc.noise_result.noise_sigma)
                        self._record_stage_timing("pre_correction", (time.perf_counter() - _t0) * 1000.0, "CPU")

                # [PL_PO Phase 6b/6c] [SP_PO_02_08] Resident segment: [4] EMA + [5]
                # Wiener + [6] bicubic on UMat — one upload, one full readback. The
                # executor declines (None) when methods are outside the resident
                # vocabulary → the per-stage blocks below run instead.
                _res_seg = None
                _zone = None
                _zone_computed = False
                if _plan is not None:
                    _sc = config.stream or self.stream_config
                    _res_accum = (
                        stages.accumulation
                        and _plan.per_stage_backend.get(PipelineStage.ACCUMULATION)
                        is StageBackend.RESIDENT
                        and _sc.accumulation_strategy is StreamAccumulationStrategy.EMA
                        and not (
                            _sc.ema_adaptive_threshold is not None
                            and _sc.ema_adaptive_threshold.enabled
                        )
                    )
                    _res_deblur = (
                        stages.deblur
                        and _plan.per_stage_backend.get(PipelineStage.RESTORATION)
                        is StageBackend.RESIDENT
                    )
                    _res_upscale = (
                        stages.upscale
                        and _plan.per_stage_backend.get(PipelineStage.UPSCALE)
                        is StageBackend.RESIDENT
                    )
                    _res_fft = (
                        stages.fft_filter
                        and _plan.per_stage_backend.get(PipelineStage.FFT_FILTER)
                        is StageBackend.RESIDENT
                    )
                    if _res_accum or _res_deblur or _res_upscale or _res_fft or _precorr_plan is not None:
                        _accum_params = None
                        if _res_accum:
                            # CPU prelude: block-motion gate stays on CPU (cheap,
                            # block-level); mask + ratio shared with the CPU path.
                            # The detector is stateful — the mask is computed ONCE here
                            # and reused by update() if the executor declines (review #3).
                            # [PL_PO Phase 6d] With resident pre-correction, `current`
                            # is the PRELUDE frame (pre-WB/tone) — the detector then
                            # sees that domain consistently across frames; a gpuMode
                            # hot-switch causes a one-frame domain transient only.
                            accumulator.apply_block_motion(_sc.block_motion)
                            _zone = accumulator.compute_zone_mask(current)
                            _zone_computed = True
                            _accum_params = ResidentAccumParams(
                                alpha=_sc.ema_alpha,
                                chroma_factor=RollingAccumulator.CHROMA_FACTOR,
                                zone_mask=(
                                    (_zone.astype(np.uint8) * 255)
                                    if _zone is not None else None
                                ),
                            )
                        # Which of [2],[4]..[7] still has to run SOMEWHERE this frame —
                        # the executor enforces the prefix invariant + the uint8
                        # coverage rule from these (review #2). Pre-correction counts
                        # as pending only when its plan exists (the CPU path already
                        # ran above and arrives pre-applied).
                        _enabled_stages = (
                            _precorr_plan is not None,
                            stages.accumulation,
                            stages.deblur and config.restoration is not None
                            and config.restoration.enabled,
                            stages.upscale and config.upscale is not None,
                            stages.fft_filter and config.fft_filter is not None
                            and config.fft_filter.enabled,
                        )
                        _t0 = time.perf_counter()
                        _res_seg = resident_executor.try_process(
                            current, config,
                            run_deblur=_res_deblur, run_upscale=_res_upscale,
                            accum=_accum_params,
                            readback_uint8=True,
                            run_fft=_res_fft,
                            precorr=_precorr_plan,
                            enabled_stages=_enabled_stages,
                        )
                        if _res_seg is not None:
                            current = _res_seg.image
                            _xfer_left = _res_seg.transfer_ms
                            if _res_seg.did_precorr:
                                self._record_stage_timing(
                                    "pre_correction",
                                    _precorr_prelude_ms + _res_seg.precorr_ms,
                                    StageBackend.RESIDENT.value, _xfer_left,
                                )
                                _xfer_left = 0.0
                            if _res_seg.did_accum:
                                scene.report_motion_ratio(accumulator.last_motion_ratio)
                                # The CPU accumulator state is stale while the resident
                                # path owns the blend — drop it so a degraded frame
                                # restarts from the raw frame, not a ghost (review #4).
                                accumulator.reset_state()
                                self._record_stage_timing(
                                    "accumulation", _res_seg.accum_ms,
                                    StageBackend.RESIDENT.value, _xfer_left,
                                )
                                _xfer_left = 0.0
                            if _res_seg.focus_after is not None:
                                scene.report_focus(_res_seg.focus_after)
                            if _res_seg.did_deblur:
                                self._record_stage_timing(
                                    "deblur", _res_seg.deblur_ms,
                                    StageBackend.RESIDENT.value, _xfer_left,
                                )
                                _xfer_left = 0.0
                            if _res_seg.did_upscale:
                                self._record_stage_timing(
                                    "upscale", _res_seg.upscale_ms,
                                    StageBackend.RESIDENT.value, _xfer_left,
                                )
                                _xfer_left = 0.0
                            if _res_seg.did_fft:
                                self._record_stage_timing(
                                    "fft_filter", _res_seg.fft_ms,
                                    StageBackend.RESIDENT.value, _xfer_left,
                                )

                # [PL_PO Phase 6d] Resident segment declined (or skipped) the
                # pre-correction it was handed — apply the SAME estimated plan on
                # CPU. The prelude already stepped the throttle/smoothing state, so
                # re-running pre_correct_image would double-step it.
                if _precorr_plan is not None and not (
                    _res_seg is not None and _res_seg.did_precorr
                ):
                    _t0 = time.perf_counter()
                    current = apply_correction_plan(StageOps(), current, _precorr_plan)
                    # Honest stage cost = prelude + CPU apply only — the zone-mask
                    # compute and the failed try_process attempt are not this stage.
                    self._record_stage_timing(
                        "pre_correction",
                        _precorr_prelude_ms + (time.perf_counter() - _t0) * 1000.0,
                        "CPU",
                    )

                # Rolling accumulation
                if (not (_res_seg is not None and _res_seg.did_accum)
                        and stages.accumulation):
                    _t0 = time.perf_counter()
                    sc = config.stream or self.stream_config
                    accumulator._alpha = sc.ema_alpha
                    accumulator._strategy = sc.accumulation_strategy
                    # [SP_TAC_01_04] Hot-update adaptive-threshold EMA gate
                    accumulator._ema_adaptive = sc.ema_adaptive_threshold
                    new_win = sc.accumulation_window
                    if accumulator._window.maxlen != new_win:
                        old = list(accumulator._window)
                        old_masks = list(accumulator._window_masks)
                        accumulator._window = deque(old[-new_win:], maxlen=new_win)
                        accumulator._window_masks = deque(
                            old_masks[-new_win:], maxlen=new_win,
                        )
                        accumulator._window_size = new_win
                        accumulator._running_sum = None
                    # Hot-update block-motion gate on config change (rebuilds detector only
                    # if BlockMotionConfig differs from the previously applied one).
                    accumulator.apply_block_motion(sc.block_motion)
                    # Reuse the resident prelude's mask if it was computed this frame —
                    # the detector is stateful and must step exactly once (review #3).
                    if _zone_computed:
                        current = accumulator.update(current, zone_mask=_zone)
                    else:
                        current = accumulator.update(current)
                    scene.report_motion_ratio(accumulator.last_motion_ratio)
                    self._record_stage_timing("accumulation", (time.perf_counter() - _t0) * 1000.0, "CPU")

                # [5] DeBlur — applied per-frame so the stream honours the UI
                # deblur toggle (was silently skipped before SP_WUS v2.2).
                if (not (_res_seg is not None and _res_seg.did_deblur)
                        and stages.deblur and config.restoration is not None
                        and config.restoration.enabled):
                    _t0 = time.perf_counter()
                    psf = None
                    if config.restoration.deblur_method in {
                        DeblurMethod.WIENER, DeblurMethod.RICHARDSON_LUCY,
                    }:
                        est = config.restoration.psf_estimation
                        if est == PSFEstimationMethod.NONE:
                            est = PSFEstimationMethod.GAUSSIAN
                        psf = estimate_psf(
                            current, est,
                            config.restoration.psf_kernel_size,
                            config.restoration.psf_sigma,
                            config.restoration.psf_radius,
                        )
                    restoration_config = config.restoration
                    # [C_PO_03_01_11] Capture the focus score the revert-guard already
                    # measures — free input for StreamSceneState.
                    _restore_focus: list[float] = []
                    _restore_input = current

                    def _run_restore(ops, _inp=_restore_input, _cfg=restoration_config, _psf=psf):
                        res = restore_image(_inp, _cfg, _psf, ops=ops)
                        _restore_focus.append(res.focus_after.score)
                        return res.image

                    current, _bk, _xfer = _dispatch(PipelineStage.RESTORATION, _run_restore)
                    if _restore_focus:
                        scene.report_focus(_restore_focus[-1])
                    self._record_stage_timing("deblur", (time.perf_counter() - _t0) * 1000.0, _bk, _xfer)

                # Upscale
                if (not (_res_seg is not None and _res_seg.did_upscale)
                        and stages.upscale and config.upscale is not None):
                    _t0 = time.perf_counter()
                    upscale_config = config.upscale
                    current, _bk, _xfer = _dispatch(
                        PipelineStage.UPSCALE,
                        lambda ops: upscale_image(current, upscale_config, ops=ops).image,
                    )
                    self._record_stage_timing("upscale", (time.perf_counter() - _t0) * 1000.0, _bk, _xfer)

                # FFT filter
                if (not (_res_seg is not None and _res_seg.did_fft)
                        and stages.fft_filter and config.fft_filter is not None
                        and config.fft_filter.enabled):
                    _t0 = time.perf_counter()
                    ff = apply_fft_filter(current, config.fft_filter)
                    current = ff.image
                    self._record_stage_timing("fft_filter", (time.perf_counter() - _t0) * 1000.0, "CPU")

                now = time.monotonic()
                self._fps_times.append(now)
                self.stats.frame_number += 1
                self.stats.scene = scene.snapshot()
                self.output_buffer.swap(current, self.stats.frame_number)

                if len(self._fps_times) >= 2:
                    elapsed = self._fps_times[-1] - self._fps_times[0]
                    if elapsed > 0:
                        self.stats.actual_fps = (len(self._fps_times) - 1) / elapsed

            except Exception:
                logger.error("Stream processing error", exc_info=True)
