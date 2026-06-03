"""Quality regression for the MAD hot/dead detector ([C_SND_DEC_01], variant B).

Pins the fix that replaced the uint8-quantised MAD scale (which over-flagged a clean
frame at ~12-14 %, precision ~0.01) with a float box mean-absolute-deviation scale:

  - a clean noisy frame must NOT be mass-flagged (flagged fraction stays small),
  - realistic sensor defects (hot→~1.0, dead/stuck→~0.0) are still all corrected.
"""

from __future__ import annotations

import numpy as np

from webcam_upscale.models import NoiseDetectionConfig
from webcam_upscale.noise_detection import detect_and_correct_noise


def _clean_frame(h=240, w=320, seed=11):
    rng = np.random.default_rng(seed)
    base = 0.4 + 0.25 * (np.mgrid[0:h, 0:w][1] / w)          # smooth gradient
    img = np.repeat(base[:, :, None], 3, axis=2).astype(np.float32)
    img += rng.normal(0.0, 0.01, img.shape).astype(np.float32)  # sensor noise floor
    return np.clip(img, 0.0, 1.0)


def _inject(img, n_hot=120, n_dead=120, seed=3):
    rng = np.random.default_rng(seed)
    h, w, _ = img.shape
    img = img.copy()
    truth = np.zeros((h, w), dtype=bool)
    for _ in range(n_hot):
        y, x, ch = rng.integers(4, h - 4), rng.integers(4, w - 4), rng.integers(0, 3)
        img[y, x, ch] = rng.uniform(0.95, 1.0)
        truth[y, x] = True
    for _ in range(n_dead):
        y, x, ch = rng.integers(4, h - 4), rng.integers(4, w - 4), rng.integers(0, 3)
        img[y, x, ch] = rng.uniform(0.0, 0.03)               # real dead/stuck → near-black
        truth[y, x] = True
    return img, truth


def test_clean_frame_not_mass_flagged():
    """The uint8-MAD bug flagged ~12-14 % of a clean frame; float scale must not."""
    cfg = NoiseDetectionConfig(enabled=True, adaptive_detection=True, banding_correction=False)
    clean = _clean_frame()
    res = detect_and_correct_noise(clean.copy(), cfg)[0]
    changed = np.abs(res.image - clean).sum(axis=2) > 1e-6
    assert changed.mean() < 0.02, f"over-flagging regressed: {changed.mean():.3%} of a clean frame flagged"


def test_realistic_defects_all_corrected():
    cfg = NoiseDetectionConfig(enabled=True, adaptive_detection=True, banding_correction=False)
    img, truth = _inject(_clean_frame())
    res = detect_and_correct_noise(img.copy(), cfg)[0]
    corrected = np.abs(res.image - img).sum(axis=2) > 1e-6
    recall = (corrected & truth).sum() / truth.sum()
    assert recall > 0.97, f"recall regressed to {recall:.3f} — real hot/dead defects missed"
