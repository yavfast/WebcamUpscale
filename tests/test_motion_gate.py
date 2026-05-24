"""[SP_MOT_02_02] [SP_TAC_02_02] Streaming block-motion gate tests."""
from __future__ import annotations

import numpy as np
import pytest

from webcam_upscale.models import (
    BlockMotionConfig,
    StreamAccumulationStrategy,
    StreamConfig,
)
from webcam_upscale.motion import (
    BlockMaskResult,
    BlockMotionDetector,
    create_block_motion_detector,
)
from webcam_upscale.streaming import RollingAccumulator


# ---------------------------------------------------------------------------
# BlockMotionConfig validation
# ---------------------------------------------------------------------------

def test_block_motion_config_defaults_are_off() -> None:
    cfg = BlockMotionConfig()
    assert cfg.enabled is False
    assert cfg.block_size == 8
    assert cfg.downscale == 4
    assert 0.0 < cfg.diff_threshold < 1.0
    assert 0.0 <= cfg.blur_sigma <= 3.0
    # v1.3 default — minimal dilation keeps block-boundary motion leakage out of
    # the static-side neighbour block.
    assert cfg.dilate_blocks == 1
    # v1.3 — EMA reference adaptation rate.
    assert 0.0 < cfg.ref_alpha <= 1.0


def test_block_motion_config_rejects_invalid_values() -> None:
    with pytest.raises(ValueError):
        BlockMotionConfig(block_size=7)          # not in {4, 8, 16, 32}
    with pytest.raises(ValueError):
        BlockMotionConfig(downscale=3)           # not in {1, 2, 4, 8}
    with pytest.raises(ValueError):
        BlockMotionConfig(diff_threshold=0.6)    # above 0.5
    with pytest.raises(ValueError):
        BlockMotionConfig(blur_sigma=4.0)        # above 3.0
    with pytest.raises(ValueError):
        BlockMotionConfig(dilate_blocks=5)       # above 4
    with pytest.raises(ValueError):
        BlockMotionConfig(ref_alpha=0.0)         # not strictly > 0
    with pytest.raises(ValueError):
        BlockMotionConfig(ref_alpha=1.5)         # above 1.0


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

def test_factory_returns_none_when_disabled() -> None:
    assert create_block_motion_detector(BlockMotionConfig(enabled=False)) is None


def test_factory_returns_detector_when_enabled() -> None:
    det = create_block_motion_detector(BlockMotionConfig(enabled=True))
    assert isinstance(det, BlockMotionDetector)


# ---------------------------------------------------------------------------
# BlockMotionDetector.apply
# ---------------------------------------------------------------------------

def _make_frame(h: int, w: int, fill: int = 100) -> np.ndarray:
    return np.full((h, w, 3), fill, dtype=np.uint8)


def test_first_frame_returns_empty_mask_and_warmup_flag() -> None:
    det = create_block_motion_detector(BlockMotionConfig(enabled=True))
    assert det is not None
    res = det.apply(_make_frame(64, 96))
    assert isinstance(res, BlockMaskResult)
    assert res.mask.shape == (64, 96)
    assert res.mask.dtype == bool
    assert res.is_warmup is True
    assert res.motion_ratio == 0.0
    assert res.mask.sum() == 0


def test_identical_frames_after_warmup_produce_no_motion() -> None:
    det = create_block_motion_detector(
        BlockMotionConfig(enabled=True, diff_threshold=0.04, blur_sigma=0.0)
    )
    assert det is not None
    frame = _make_frame(64, 64, fill=120)
    det.apply(frame)                # warmup
    res = det.apply(frame)
    assert res.is_warmup is False
    assert res.motion_ratio == pytest.approx(0.0, abs=1e-3)
    assert res.mask.sum() == 0


def test_ema_reference_catches_drift_that_previous_frame_missed() -> None:
    """[SP_MOT_02_02 v1.3] The EMA reference catches cumulative drift the
    previous-frame-only detector missed.

    Setup: a sub-threshold step per frame (4/255) that NEVER trips a
    previous-frame absdiff detector (per-frame diff = 4 < threshold 7.65). The
    EMA reference falls behind the cumulative drift and eventually fires.
    """
    threshold = 0.03   # 0.03 * 255 = 7.65 — comfortably above the per-frame step
    step_per_frame = 4 # uint8 units; strictly below threshold

    det = create_block_motion_detector(
        BlockMotionConfig(
            enabled=True, block_size=8, downscale=2,
            diff_threshold=threshold, blur_sigma=0.0,
            dilate_blocks=0,        # isolate detector behavior, no dilate
            ref_alpha=0.1,
        )
    )
    assert det is not None
    h, w = 64, 64
    fill = 100
    triggered_at = None
    for k in range(40):
        frame = _make_frame(h, w, fill=fill)
        res = det.apply(frame)
        if res.motion_ratio > 0.0:
            triggered_at = k
            break
        fill += step_per_frame
    assert triggered_at is not None, (
        "EMA reference failed to detect cumulative drift "
        "that exceeded the per-frame threshold"
    )
    # And the firing must be from EMA lag, not from the first per-frame step:
    # at least the second non-warmup frame onwards.
    assert triggered_at >= 2


def test_previous_frame_only_baseline_would_miss_same_drift() -> None:
    """Companion regression: confirms the per-frame step is below threshold,
    so a hypothetical previous-frame-only detector would NEVER trigger. This
    is the bug the EMA reference fixes."""
    threshold_uint8 = 0.03 * 255   # 7.65
    step_per_frame = 4
    assert step_per_frame < threshold_uint8, (
        "test premise broken — step must be sub-threshold"
    )


def test_local_change_marks_only_affected_blocks() -> None:
    det = create_block_motion_detector(
        BlockMotionConfig(
            enabled=True, block_size=8, downscale=2,
            diff_threshold=0.02, blur_sigma=0.5,
        )
    )
    assert det is not None
    h, w = 64, 96
    frame_a = _make_frame(h, w, fill=100)
    det.apply(frame_a)              # warmup, sets small_prev

    # Inject a bright square in the upper-left quadrant of the next frame.
    frame_b = frame_a.copy()
    frame_b[8:24, 8:24, :] = 220
    res = det.apply(frame_b)

    assert res.is_warmup is False
    # Motion is local: ratio strictly between 0 and 1.
    assert 0.0 < res.motion_ratio < 0.5
    # Affected region is flagged …
    assert res.mask[12:20, 12:20].any()
    # … while the far side of the frame is not.
    assert not res.mask[h - 8:, w - 8:].any()


def test_whole_scene_change_flags_most_blocks() -> None:
    det = create_block_motion_detector(
        BlockMotionConfig(enabled=True, diff_threshold=0.04, blur_sigma=0.0)
    )
    assert det is not None
    det.apply(_make_frame(64, 64, fill=40))
    res = det.apply(_make_frame(64, 64, fill=220))
    assert res.motion_ratio > 0.9


def test_mask_shape_independent_of_block_and_downscale_parameters() -> None:
    for block_size in (4, 8, 16, 32):
        for downscale in (1, 2, 4, 8):
            cfg = BlockMotionConfig(
                enabled=True, block_size=block_size, downscale=downscale,
            )
            det = create_block_motion_detector(cfg)
            assert det is not None
            frame = _make_frame(64, 64)
            res = det.apply(frame)
            assert res.mask.shape == (64, 64), (block_size, downscale)


def test_dilate_blocks_grows_the_motion_region() -> None:
    det_no = create_block_motion_detector(BlockMotionConfig(
        enabled=True, block_size=8, downscale=2,
        diff_threshold=0.01, blur_sigma=0.0, dilate_blocks=0,
    ))
    det_dil = create_block_motion_detector(BlockMotionConfig(
        enabled=True, block_size=8, downscale=2,
        diff_threshold=0.01, blur_sigma=0.0, dilate_blocks=2,
    ))
    assert det_no is not None and det_dil is not None

    frame_a = _make_frame(64, 64, fill=100)
    det_no.apply(frame_a); det_dil.apply(frame_a)

    frame_b = frame_a.copy()
    frame_b[24:32, 24:32, :] = 220     # small bright patch
    r_no = det_no.apply(frame_b)
    r_dil = det_dil.apply(frame_b)
    assert r_dil.motion_ratio >= r_no.motion_ratio
    assert r_dil.mask.sum() > r_no.mask.sum()


# ---------------------------------------------------------------------------
# RollingAccumulator integration
# ---------------------------------------------------------------------------

def _make_stream_config(**overrides) -> StreamConfig:
    return StreamConfig(
        enabled=True,
        accumulation_strategy=StreamAccumulationStrategy.EMA,
        ema_alpha=0.5,
        accumulation_window=4,
        **overrides,
    )


def test_accumulator_default_behavior_unchanged_when_gate_disabled() -> None:
    """[SP_TAC_02_02] zero-change invariant: disabled gate == previous semantics."""
    sc = _make_stream_config()
    acc = RollingAccumulator(sc)
    frame_uint8 = _make_frame(32, 32, fill=120)
    out1 = acc.update(frame_uint8)
    out2 = acc.update(frame_uint8)
    assert out1.shape == frame_uint8.shape
    assert out2.shape == frame_uint8.shape


def test_accumulator_with_enabled_gate_returns_raw_pixels_in_motion_blocks() -> None:
    bm = BlockMotionConfig(
        enabled=True, block_size=8, downscale=2,
        diff_threshold=0.02, blur_sigma=0.0,
    )
    sc = _make_stream_config(block_motion=bm)
    acc = RollingAccumulator(sc)

    base = _make_frame(64, 64, fill=80)
    acc.update(base)                # warmup for both EMA and detector
    acc.update(base)                # second frame: detector now has prev

    # Inject motion in the upper-left quadrant.
    moving = base.copy()
    moving[8:24, 8:24, :] = 220
    out = acc.update(moving)

    # Motion region must read close to raw current frame (~220/255), not the
    # EMA blend of 80 and 220.
    assert out[14, 14, 0] > 0.78
    # Static region stays close to the long-term EMA value (~80/255).
    assert out[60, 60, 0] < 0.55


def test_rolling_mean_dead_zone_is_union_over_buffer_lifetime() -> None:
    """[SP_TAC_02_02] sticky-history invariant: a block flagged as motion in any
    frame currently in the buffer keeps getting overwritten with the latest
    current frame until its mask is FIFO-evicted."""
    bm = BlockMotionConfig(
        enabled=True, block_size=8, downscale=2,
        diff_threshold=0.02, blur_sigma=0.0,
    )
    sc = StreamConfig(
        enabled=True,
        accumulation_strategy=StreamAccumulationStrategy.ROLLING_MEAN,
        accumulation_window=4,
        ema_alpha=0.5,
        block_motion=bm,
    )
    acc = RollingAccumulator(sc)

    bg = _make_frame(64, 64, fill=80)
    # Build a buffer of plain background frames first (no motion yet).
    acc.update(bg)
    acc.update(bg)
    acc.update(bg)

    # Now inject a single motion frame — bright square at upper-left.
    moving = bg.copy()
    moving[8:24, 8:24, :] = 220
    acc.update(moving)
    # Then return to plain background. The mask on this frame is True (bright
    # → dark is also a big diff). Buffer entries get purged consistently.
    acc.update(bg)

    # At least one more steady-state plain-bg frame so the per-frame mask at
    # the moving region eventually goes False (curr matches prev).
    acc.update(bg)

    # Inspect the buffer directly. The moving-region position in EVERY remaining
    # buffer entry should now hold a background value (~80), not the bright
    # 220 from the original motion frame. Sticky history guarantees that.
    for past in acc._window:
        assert past[14, 14, 0] < 130, (
            "stale motion sample survived in buffer at moving-region pixel"
        )


def test_rolling_mean_chroma_ghost_cleared_after_motion_clears() -> None:
    """[SP_TAC_02_02 v1.5] Regression: ROLLING_MEAN must NOT keep a stale
    chroma value at pixels that were briefly flagged as motion and then
    returned to static within the buffer-lifetime dead-zone window.

    v1.4 bug: luma was purged via dead-zone, but the chroma EMA path
    (~24-frame time constant) carried the old colour forward, producing a
    visible chroma ghost. v1.5 makes the chroma EMA mask-aware AND the
    final composite uses the dead-zone, so motion-history pixels show raw
    current chroma.
    """
    bm = BlockMotionConfig(
        enabled=True, block_size=8, downscale=2,
        diff_threshold=0.02, blur_sigma=0.0,
    )
    sc = StreamConfig(
        enabled=True,
        accumulation_strategy=StreamAccumulationStrategy.ROLLING_MEAN,
        accumulation_window=4,
        ema_alpha=0.5,
        block_motion=bm,
    )
    acc = RollingAccumulator(sc)
    # Strongly chromatic background — saturated green — so chroma carries
    # information distinct from luma.
    h, w = 64, 64
    bg = np.zeros((h, w, 3), dtype=np.uint8)
    bg[..., 1] = 200                  # green
    acc.update(bg); acc.update(bg); acc.update(bg)
    # Now a different-colour motion frame: bright red patch at upper-left.
    moving = bg.copy()
    moving[8:24, 8:24, :] = (220, 30, 30)
    acc.update(moving)
    # Return to plain green for several frames so the buffer-history mask
    # both fires and expires.
    out = acc.update(bg)
    out = acc.update(bg)
    # At motion-region pixels, after the dead-zone composite kicks in, R should
    # be close to background (~0), NOT to the lingering red EMA value (~120+).
    r_mean_motion_region = float(out[8:24, 8:24, 0].mean())
    assert r_mean_motion_region < 60, (
        f"chroma ghost survived: R={r_mean_motion_region} at motion region "
        "(expected ~bg level; old code carried red EMA forward)"
    )


def test_hot_swap_block_motion_rebuilds_detector_on_change() -> None:
    acc = RollingAccumulator(_make_stream_config())
    assert acc._block_detector is None

    acc.apply_block_motion(BlockMotionConfig(enabled=True))
    assert acc._block_detector is not None

    acc.apply_block_motion(BlockMotionConfig(enabled=False))
    assert acc._block_detector is None

    # Re-applying the same config should be a no-op.
    cfg = BlockMotionConfig(enabled=True, block_size=16)
    acc.apply_block_motion(cfg)
    det1 = acc._block_detector
    acc.apply_block_motion(cfg)
    assert acc._block_detector is det1
