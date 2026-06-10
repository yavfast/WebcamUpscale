"""[C_PO_03_01_11] StreamSceneState — rolling stream/scene statistics hub.

Aggregates per-frame global characteristics the pipeline stages already compute
(noise sigma from the MAD detector, focus score from the deblur revert-guard,
motion ratio from the block-motion gate) plus a cheap subsampled mean-luma proxy
into EMA-smoothed rolling values and a derived ``scene_change`` flag.

Per [C_PO_DEC_04] (option A — minimal hub) the state computes nothing heavy of
its own: producers already pay for these values, the hub only does scalar
bookkeeping. Consumers attach incrementally; the first one is parameter-cache
invalidation ([C_PO_03_01_10], [C_PO_DEC_05] option B: interval + scene_change).
"""

from __future__ import annotations

import numpy as np


class StreamSceneState:
    """Per-stream rolling scene statistics. Single-threaded: owned and driven
    exclusively by the stream's processing loop (one ``begin_frame`` per frame,
    reports between it and the next ``begin_frame``)."""

    # EMA weight of the NEW sample for the rolling aggregates (~last-10-frame memory).
    ALPHA = 0.1
    # Absolute jump of the subsampled mean luma vs its EMA that flags a scene change
    # (lighting flip, exposure change, camera move). ~20/255 — far above sensor noise.
    LUMA_JUMP = 0.08
    # Motion ratio (fraction of blocks flagged by the gate) above which the frame is
    # treated as a scene change for cache-invalidation purposes.
    MOTION_SPIKE = 0.5
    # Stride of the mean-luma subsample: 1/256 of the pixels — sub-0.1 ms bookkeeping.
    SUBSAMPLE = 16

    def __init__(self) -> None:
        self.frames_seen = 0
        self.mean_luma: float | None = None
        self.noise_sigma: float | None = None
        self.focus_score: float | None = None
        self.motion_ratio: float | None = None
        self.scene_change = False  # state of the CURRENT frame (set by begin_frame)
        self._change_pending = False

    @staticmethod
    def _ema(prev: float | None, value: float, alpha: float) -> float:
        if prev is None:
            return value
        return (1.0 - alpha) * prev + alpha * value

    def force_change(self) -> None:
        """External invalidation signal (config hot-update, stream restart):
        the next begin_frame reports a scene change."""
        self._change_pending = True

    def begin_frame(self, frame: np.ndarray) -> bool:
        """Start-of-frame update. Computes the subsampled mean-luma proxy (mean
        over all channels — a monotone luminance proxy, not exact ITU luma),
        derives ``scene_change`` for this frame and returns it."""
        s = self.SUBSAMPLE
        luma = float(frame[::s, ::s].mean())
        change = self._change_pending
        self._change_pending = False
        if self.mean_luma is not None and abs(luma - self.mean_luma) > self.LUMA_JUMP:
            change = True
        # On a scene change the old aggregate describes the previous scene — restart
        # the EMA from the current sample instead of dragging stale history along.
        self.mean_luma = luma if change else self._ema(self.mean_luma, luma, self.ALPHA)
        self.frames_seen += 1
        self.scene_change = change
        return change

    def report_motion_ratio(self, ratio: float | None) -> None:
        if ratio is None:
            return
        self.motion_ratio = self._ema(self.motion_ratio, float(ratio), self.ALPHA)
        if ratio > self.MOTION_SPIKE:
            # Affects the NEXT frame — this frame is already mid-pipeline.
            self._change_pending = True

    def report_noise_sigma(self, sigma: float | None) -> None:
        if sigma is None:
            return
        self.noise_sigma = self._ema(self.noise_sigma, float(sigma), self.ALPHA)

    def report_focus(self, score: float | None) -> None:
        if score is None:
            return
        self.focus_score = self._ema(self.focus_score, float(score), self.ALPHA)

    def snapshot(self) -> dict:
        """JSON-safe snapshot for /api/stream/stats."""
        def _r(v: float | None) -> float | None:
            return None if v is None else round(v, 5)

        return {
            "frames_seen": self.frames_seen,
            "mean_luma": _r(self.mean_luma),
            "noise_sigma": _r(self.noise_sigma),
            "focus_score": _r(self.focus_score),
            "motion_ratio": _r(self.motion_ratio),
            "scene_change": self.scene_change,
        }
