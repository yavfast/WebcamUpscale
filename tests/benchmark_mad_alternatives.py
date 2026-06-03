"""Benchmark: alternatives to the dual `cv2.medianBlur` MAD hot/dead detector.

Context — [C_PO] identified the MAD-relative adaptive detector in
`noise_detection.detect_and_correct_noise` (step [c]) as the dominant cost of the
pre-correction stage: **2× cv2.medianBlur per channel** (`local_med` + `local_mad`)
= 6 median filters/frame. This harness measures candidate replacements on a common
synthetic frame with *known* injected defects, reporting both **speed** (ms/frame)
and **detection quality** (precision/recall/F1 vs ground truth) so the trade-off is
data-driven, not intuited.

Variants (see [C_SND] mechanism + Design Decision):
  - current      : baseline — medianBlur(local_med) + medianBlur(local_mad)   [bit-exact w/ prod]
  - A_global_mad : medianBlur(local_med) + scalar global MAD per channel       [-3 median filters]
  - B_box_meanad : medianBlur(local_med) + cv2.blur mean-abs-dev (separable)   [-3 median, keeps locality]
  - C_morph      : morphological open/close spot detection (no median at all)  [-6 median filters]

`local_med` is kept as a true median in A/B because it doubles as the *replacement*
value for detected defects — a mean/Gaussian baseline would smear the defect into its
own correction. Only the *scale* estimate (MAD) is cheapened.

Run standalone:
    python tests/benchmark_mad_alternatives.py
    python tests/benchmark_mad_alternatives.py --size 1280x720 --repeats 7

The module is import-safe (no work at import) so a thin pytest can reuse `run_variant`
/ `make_frame` for a correctness gate without paying the timing cost.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


# --------------------------------------------------------------------------- #
# Synthetic frame with known defects
# --------------------------------------------------------------------------- #

@dataclass
class Frame:
    image: np.ndarray            # (H, W, 3) float32 [0,1]
    defect_truth: np.ndarray     # (H, W) bool — union of injected hot+dead across channels


def make_frame(
    h: int = 480,
    w: int = 640,
    *,
    n_hot: int = 200,
    n_dead: int = 200,
    noise_sigma: float = 0.01,
    seed: int = 1234,
) -> Frame:
    """A smooth-ish scene (gradients + soft blobs) + Gaussian noise + injected defects.

    Smoothness matters: a locally-adaptive detector must NOT flag legitimate edges,
    so the scene carries real structure (a circle edge, gradient) the detector has to
    leave alone. Defects are single isolated pixels (the realistic sensor case).
    """
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    base = 0.35 + 0.3 * (xx / w) + 0.15 * (yy / h)            # smooth gradient
    base += 0.15 * np.sin(xx / 40.0) * np.cos(yy / 37.0)      # gentle texture
    img = np.repeat(base[:, :, None], 3, axis=2).astype(np.float32)
    # a hard edge — detector must not treat this as a defect
    cv2.circle(img, (w // 2, h // 2), min(h, w) // 4, (0.8, 0.75, 0.7), thickness=6)
    img += rng.normal(0.0, noise_sigma, size=img.shape).astype(np.float32)
    img = np.clip(img, 0.0, 1.0)

    truth = np.zeros((h, w), dtype=bool)
    # hot pixels: pushed bright, away from edges so ground truth is unambiguous
    for _ in range(n_hot):
        y, x = int(rng.integers(4, h - 4)), int(rng.integers(4, w - 4))
        ch = int(rng.integers(0, 3))
        img[y, x, ch] = min(1.0, img[y, x, ch] + float(rng.uniform(0.4, 0.6)))
        truth[y, x] = True
    # dead pixels: pushed dark
    for _ in range(n_dead):
        y, x = int(rng.integers(4, h - 4)), int(rng.integers(4, w - 4))
        ch = int(rng.integers(0, 3))
        img[y, x, ch] = max(0.0, img[y, x, ch] - float(rng.uniform(0.4, 0.6)))
        truth[y, x] = True
    return Frame(image=np.clip(img, 0.0, 1.0), defect_truth=truth)


# --------------------------------------------------------------------------- #
# Detector variants — each returns (defect_mask (H,W,3) bool, corrected (H,W,3) f32)
# --------------------------------------------------------------------------- #

def _masks_from_deviation(channel, local_med, local_mad, hot_k, dead_k, dark_level):
    abs_dev = np.abs(channel - local_med)
    deviation = abs_dev / local_mad
    hot = (deviation > hot_k) & (channel > local_med)
    dead = (deviation > dead_k) & (channel < local_med) & (channel < dark_level)
    return hot | dead


def variant_current(img, ksize, hot_k, dead_k, dark_level, min_mad):
    """Baseline — identical math to noise_detection.detect_and_correct_noise step [c]."""
    h, w, c = img.shape
    mask = np.zeros((h, w, c), dtype=bool)
    out = img.copy()
    for ch in range(c):
        channel = np.clip(img[:, :, ch], 0.0, 1.0)
        local_med = cv2.medianBlur((channel * 255.0).astype(np.uint8), ksize).astype(np.float32) / 255.0
        abs_dev = np.abs(channel - local_med)
        mad_u8 = (np.clip(abs_dev, 0.0, 1.0) * 255.0).astype(np.uint8)
        local_mad = np.maximum(cv2.medianBlur(mad_u8, ksize).astype(np.float32) / 255.0, min_mad)
        defect = _masks_from_deviation(channel, local_med, local_mad, hot_k, dead_k, dark_level)
        mask[:, :, ch] = defect
        out[:, :, ch] = np.where(defect, local_med, channel)
    return mask, out


def variant_global_mad(img, ksize, hot_k, dead_k, dark_level, min_mad):
    """A — local median baseline, but MAD is a single global scalar per channel.

    Removes 3 of 6 median filters. Spatial adaptivity of the *signal* is preserved
    by local_med; only the *scale* becomes global (sensor noise ~ stationary).
    """
    h, w, c = img.shape
    mask = np.zeros((h, w, c), dtype=bool)
    out = img.copy()
    for ch in range(c):
        channel = np.clip(img[:, :, ch], 0.0, 1.0)
        local_med = cv2.medianBlur((channel * 255.0).astype(np.uint8), ksize).astype(np.float32) / 255.0
        abs_dev = np.abs(channel - local_med)
        global_mad = max(float(np.median(abs_dev)), min_mad)
        defect = _masks_from_deviation(channel, local_med, global_mad, hot_k, dead_k, dark_level)
        mask[:, :, ch] = defect
        out[:, :, ch] = np.where(defect, local_med, channel)
    return mask, out


def variant_box_meanad(img, ksize, hot_k, dead_k, dark_level, min_mad):
    """B — local median baseline, MAD approximated by a box mean-abs-dev (separable).

    cv2.blur is O(1) per pixel (integral image), far cheaper than a median. Mean-AD
    is a slightly less robust scale than MAD but the abs-dev field is dominated by the
    noise floor, not the rare defects.
    """
    h, w, c = img.shape
    mask = np.zeros((h, w, c), dtype=bool)
    out = img.copy()
    # MAD ≈ 0.845 · meanAD for Gaussian noise (MAD=0.6745σ, meanAD=0.7979σ),
    # so thresholds keep their "number of MADs" meaning.
    MEANAD_TO_MAD = 0.845
    for ch in range(c):
        channel = np.clip(img[:, :, ch], 0.0, 1.0)
        local_med = cv2.medianBlur((channel * 255.0).astype(np.uint8), ksize).astype(np.float32) / 255.0
        abs_dev = np.abs(channel - local_med)
        mean_ad = cv2.blur(abs_dev, (ksize, ksize))
        local_scale = np.maximum(mean_ad * MEANAD_TO_MAD, min_mad)
        defect = _masks_from_deviation(channel, local_med, local_scale, hot_k, dead_k, dark_level)
        mask[:, :, ch] = defect
        out[:, :, ch] = np.where(defect, local_med, channel)
    return mask, out


def variant_morph(img, ksize, hot_k, dead_k, dark_level, min_mad):
    """C — morphological open/close spot detection; NO median at all.

    open removes bright isolated spots -> (channel - open) flags hot.
    close removes dark isolated spots  -> (close - channel) flags dead.
    Threshold is MAD-relative on the residual (global per channel) so hot_k/dead_k
    keep their meaning. open/close are O(1)/pixel (van Herk) -> fastest.
    """
    h, w, c = img.shape
    mask = np.zeros((h, w, c), dtype=bool)
    out = img.copy()
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (ksize, ksize))
    for ch in range(c):
        channel = np.clip(img[:, :, ch], 0.0, 1.0)
        opened = cv2.morphologyEx(channel, cv2.MORPH_OPEN, kernel)
        closed = cv2.morphologyEx(channel, cv2.MORPH_CLOSE, kernel)
        hot_res = channel - opened          # >0 at bright spots
        dead_res = closed - channel         # >0 at dark spots
        hot_scale = max(float(np.median(np.abs(hot_res))), min_mad)
        dead_scale = max(float(np.median(np.abs(dead_res))), min_mad)
        hot = (hot_res / hot_scale > hot_k)
        dead = (dead_res / dead_scale > dead_k) & (channel < dark_level)
        defect = hot | dead
        mask[:, :, ch] = defect
        # replacement: opened for hot, closed for dead
        repl = np.where(hot, opened, channel)
        repl = np.where(dead, closed, repl)
        out[:, :, ch] = repl
    return mask, out


def variant_morph_u8(img, ksize, hot_k, dead_k, dark_level, min_mad):
    """C2 — same as C_morph but morphology runs on uint8 (cv2's fast integer path).

    Tests whether C_morph's slowness is a float32 artifact. Quantization to uint8
    (~1/255) is well within the defect tolerance, same argument as the prod MAD path.
    """
    h, w, c = img.shape
    mask = np.zeros((h, w, c), dtype=bool)
    out = img.copy()
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (ksize, ksize))
    for ch in range(c):
        channel = np.clip(img[:, :, ch], 0.0, 1.0)
        cu8 = (channel * 255.0).astype(np.uint8)
        opened = cv2.morphologyEx(cu8, cv2.MORPH_OPEN, kernel).astype(np.float32) / 255.0
        closed = cv2.morphologyEx(cu8, cv2.MORPH_CLOSE, kernel).astype(np.float32) / 255.0
        hot_res = channel - opened
        dead_res = closed - channel
        hot_scale = max(float(np.median(np.abs(hot_res))), min_mad)
        dead_scale = max(float(np.median(np.abs(dead_res))), min_mad)
        hot = (hot_res / hot_scale > hot_k)
        dead = (dead_res / dead_scale > dead_k) & (channel < dark_level)
        defect = hot | dead
        mask[:, :, ch] = defect
        repl = np.where(hot, opened, channel)
        repl = np.where(dead, closed, repl)
        out[:, :, ch] = repl
    return mask, out


VARIANTS = {
    "current": variant_current,
    "A_global_mad": variant_global_mad,
    "B_box_meanad": variant_box_meanad,
    "C_morph": variant_morph,
    "C2_morph_u8": variant_morph_u8,
}


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #

@dataclass
class Result:
    name: str
    ms: float
    precision: float
    recall: float
    f1: float
    flagged: int
    flagged_pct: float


def run_variant(name, frame: Frame, *, ksize=5, hot_k=5.0, dead_k=5.0,
                dark_level=0.5, min_mad=0.001, repeats=5) -> Result:
    fn = VARIANTS[name]
    img = frame.image
    # warmup
    mask3, _ = fn(img, ksize, hot_k, dead_k, dark_level, min_mad)
    times = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn(img, ksize, hot_k, dead_k, dark_level, min_mad)
        times.append((time.perf_counter() - t0) * 1000.0)
    ms = float(np.median(times))

    pred = mask3.any(axis=2)          # any-channel defect, to compare with truth (H,W)
    truth = frame.defect_truth
    tp = int((pred & truth).sum())
    fp = int((pred & ~truth).sum())
    fn_ = int((~pred & truth).sum())
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn_) if (tp + fn_) else 1.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    flagged = int(pred.sum())
    return Result(name, ms, precision, recall, f1, flagged,
                  100.0 * flagged / pred.size)


def run_all(h, w, repeats, **kw):
    frame = make_frame(h, w)
    rows = [run_variant(name, frame, repeats=repeats, **kw) for name in VARIANTS]
    return frame, rows


def format_table(h, w, rows, baseline="current") -> str:
    base_ms = next(r.ms for r in rows if r.name == baseline)
    lines = [
        f"Frame {w}x{h}  ({rows[0].flagged and ''}defects injected, isolated hot/dead)",
        f"{'variant':14} {'ms/frame':>9} {'speedup':>8} {'precision':>10} {'recall':>8} "
        f"{'F1':>6} {'flagged%':>9}",
        "-" * 72,
    ]
    for r in rows:
        speed = base_ms / r.ms if r.ms else 0.0
        lines.append(
            f"{r.name:14} {r.ms:9.2f} {speed:7.2f}x {r.precision:10.3f} "
            f"{r.recall:8.3f} {r.f1:6.3f} {r.flagged_pct:8.3f}%"
        )
    return "\n".join(lines)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--size", default="640x480", help="WxH, e.g. 1280x720")
    p.add_argument("--repeats", type=int, default=5)
    p.add_argument("--ksize", type=int, default=5)
    p.add_argument("--hot", type=float, default=5.0)
    p.add_argument("--dead", type=float, default=5.0)
    args = p.parse_args(argv)
    w, h = (int(x) for x in args.size.lower().split("x"))
    _, rows = run_all(h, w, args.repeats, ksize=args.ksize, hot_k=args.hot, dead_k=args.dead)
    print(format_table(h, w, rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
