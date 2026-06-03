"""Correctness gate for the MAD-detector benchmark variants.

This does NOT assert timings (those belong to the standalone benchmark, run via
`python tests/benchmark_mad_alternatives.py`). It pins the *findings* that drive
[C_SND_DEC_01] so they can't silently regress:

  - every variant detects the injected defects (recall == 1.0),
  - the `current` detector over-flags a clean frame (precision is poor) — the bug
    that motivates the rework,
  - computing the MAD scale in float (variant B) materially improves precision over
    the uint8-quantised baseline.
"""

from __future__ import annotations

import pytest

from benchmark_mad_alternatives import VARIANTS, make_frame, run_variant


@pytest.fixture(scope="module")
def frame():
    # small frame keeps the test fast; defect physics is resolution-independent
    return make_frame(h=160, w=160, n_hot=40, n_dead=40, seed=7)


@pytest.mark.parametrize("name", list(VARIANTS))
def test_variant_detects_all_injected_defects(frame, name):
    r = run_variant(name, frame, repeats=1)
    assert r.recall == pytest.approx(1.0), f"{name} missed injected defects (recall={r.recall})"


@pytest.mark.parametrize("name", list(VARIANTS))
def test_variant_returns_clean_correction(frame, name):
    fn = VARIANTS[name]
    mask, corrected = fn(frame.image, 5, 5.0, 5.0, 0.5, 0.001)
    assert mask.shape == frame.image.shape
    assert corrected.shape == frame.image.shape
    assert corrected.min() >= 0.0 and corrected.max() <= 1.0


def test_current_detector_over_flags(frame):
    """Reproduces the over-flagging that C_SND_DEC_01 targets."""
    r = run_variant("current", frame, repeats=1)
    assert r.precision < 0.2, (
        "current detector unexpectedly precise — if this fails the uint8-MAD "
        "over-flagging may have been fixed; update C_SND_DEC_01"
    )


def test_float_scale_improves_precision(frame):
    """Variant B (float box mean-abs-dev) must beat the uint8 baseline on precision."""
    base = run_variant("current", frame, repeats=1)
    box = run_variant("B_box_meanad", frame, repeats=1)
    assert box.precision > base.precision
