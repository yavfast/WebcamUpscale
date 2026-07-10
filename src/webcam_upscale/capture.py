from __future__ import annotations

import logging
import math
import time
from pathlib import Path

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import CameraCapabilities, CameraConfig, CameraControlInfo, Frame, FrameSourceConfig, FrameSourceType, SceneAnalysis
from .utils import bgr_to_rgb, describe_source, is_image_path, load_image, redact_stream_url

logger = logging.getLogger(__name__)

COMMON_RESOLUTIONS = [(320, 240), (640, 480), (1280, 720), (1920, 1080)]
CAMERA_CONTROL_MAP = {
    "brightness": getattr(cv2, "CAP_PROP_BRIGHTNESS", None),
    "contrast": getattr(cv2, "CAP_PROP_CONTRAST", None),
    "saturation": getattr(cv2, "CAP_PROP_SATURATION", None),
    "gain": getattr(cv2, "CAP_PROP_GAIN", None),
    "sharpness": getattr(cv2, "CAP_PROP_SHARPNESS", None),
    "gamma": getattr(cv2, "CAP_PROP_GAMMA", None),
    "backlight_compensation": getattr(cv2, "CAP_PROP_BACKLIGHT", None),
}
COMMON_CONTROL_RANGES = {
    "brightness": (0, 255, 1),
    "contrast": (0, 255, 1),
    "saturation": (0, 255, 1),
    "gain": (0, 255, 1),
    "sharpness": (0, 255, 1),
    "gamma": (0, 255, 1),
    "backlight_compensation": (0, 10, 1),
}


# [TD_20260710_v4l2ctl-fork-storm] TTL cache for v4l2-ctl enumeration. The UI's
# running-state control-sync polls capabilities every 500 ms and every call used to
# fork 3 `v4l2-ctl` subprocesses — ~15-20% of a core on a 2-core box, stolen from
# the processing loop. Enumeration data changes only when a control is set (cache is
# invalidated from the configure endpoint) or slowly via auto-tune (bounded staleness
# = TTL). Unlocked dict: GIL-atomic get/set; a lost race costs one extra subprocess.
_V4L2_CACHE: dict[tuple[str, str], tuple[float, object]] = {}
_V4L2_CACHE_TTL = 1.0


def invalidate_v4l2_cache(device_path: str | None = None) -> None:
    """Drop cached v4l2 enumeration — call after writing a control (configure)."""
    if device_path is None:
        _V4L2_CACHE.clear()
        return
    # list() snapshots the keys atomically (C-level) — a Python-level comprehension
    # over the live dict can race a concurrent first-key insert in _v4l2_cached.
    for key in list(_V4L2_CACHE):
        if key[1] == device_path:
            _V4L2_CACHE.pop(key, None)


def _v4l2_cached(kind: str, device_path: str, fetch):
    key = (kind, device_path)
    hit = _V4L2_CACHE.get(key)
    now = time.monotonic()
    if hit is not None and now - hit[0] < _V4L2_CACHE_TTL:
        return hit[1]
    value = fetch()
    _V4L2_CACHE[key] = (now, value)
    return value


def _query_v4l2_controls_full(device_path: str) -> dict[str, dict]:
    """[C_CAM Phase 10] Parse `v4l2-ctl --list-ctrls-menus` into ALL typed controls.

    Returns {name: {type, min, max, step, default, value, active, menu}} where
    type ∈ {int, menu, bool}, active=False if the control is reported `flags=inactive`,
    and menu = {value: label} for menu controls. button/string/int64 controls are skipped
    (no slider/menu UI). This is the full enumeration the UI renders from.
    Results are TTL-cached (see _V4L2_CACHE) — `current_value` staleness ≤ 1 s.
    """
    return _v4l2_cached("ctrls_full", device_path, lambda: _query_v4l2_controls_full_uncached(device_path))


def _query_v4l2_controls_full_uncached(device_path: str) -> dict[str, dict]:
    import subprocess
    try:
        out = subprocess.run(
            ["v4l2-ctl", "-d", device_path, "--list-ctrls-menus"],
            capture_output=True, text=True, timeout=3,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return {}
    return _parse_v4l2_ctrls_menus(out.stdout)


def _parse_v4l2_ctrls_menus(stdout: str) -> dict[str, dict]:
    """Pure parser for `v4l2-ctl --list-ctrls-menus` output (testable without a device)."""
    import re
    result: dict[str, dict] = {}
    current: str | None = None
    for raw in stdout.splitlines():
        if not raw.strip():
            continue
        # Menu item line: leading whitespace then "<int>: <label>"
        item = re.match(r"\s+(\d+):\s+(.+)$", raw)
        if item and current is not None and result.get(current, {}).get("type") == "menu":
            result[current]["menu"][int(item.group(1))] = item.group(2).strip()
            continue
        line = raw.strip()
        type_m = re.search(r"\((int|bool|menu|intmenu|button|string|integer64)\)", line)
        if type_m is None or ":" not in line:
            continue
        ctype_raw = type_m.group(1)
        if ctype_raw in ("button", "string", "integer64"):
            continue  # not renderable as slider/menu/checkbox
        ctype = "menu" if ctype_raw in ("menu", "intmenu") else ("bool" if ctype_raw == "bool" else "int")
        name = line.split("(")[0].split()[0].strip().lower()
        attrs: dict[str, int] = {}
        active = True
        for tok in line.split(":", 1)[1].split():
            if "=" not in tok:
                continue
            k, v = tok.split("=", 1)
            if k == "flags":
                if "inactive" in v or "disabled" in v:
                    active = False
                continue
            try:
                attrs[k] = int(v)
            except ValueError:
                pass
        # A real control line always carries min/max (bool may omit them → 0..1).
        # Guard against a stray non-control line that happens to contain "(int)" and ":".
        if ctype != "bool" and "min" not in attrs and "max" not in attrs:
            continue
        minimum = attrs.get("min", 0)
        maximum = attrs.get("max", 1 if ctype == "bool" else minimum)
        if maximum < minimum:
            continue
        default = attrs.get("default", minimum)
        value = attrs.get("value", default)
        result[name] = {
            "type": ctype,
            "min": minimum, "max": maximum, "step": attrs.get("step", 1),
            "default": min(max(default, minimum), maximum),
            "value": min(max(value, minimum), maximum),
            "active": active, "menu": {},
        }
        current = name
    return result


def _query_v4l2_controls(device_path: str) -> dict[str, tuple[int, int, int, int]]:
    """Compat shim: {name: (min, max, step, default)} for the curated auto-tune path."""
    return {
        name: (c["min"], c["max"], c["step"], c["default"])
        for name, c in _query_v4l2_controls_full(device_path).items()
    }


def _query_v4l2_framesizes(device_path: str) -> list[tuple[int, int]]:
    """Query real frame sizes via v4l2-ctl. TTL-cached (hardware-static data)."""
    return _v4l2_cached("framesizes", device_path, lambda: _query_v4l2_framesizes_uncached(device_path))


def _query_v4l2_framesizes_uncached(device_path: str) -> list[tuple[int, int]]:
    import subprocess
    sizes: set[tuple[int, int]] = set()
    for fmt in ("MJPG", "YUYV"):
        try:
            out = subprocess.run(
                ["v4l2-ctl", "-d", device_path, f"--list-framesizes={fmt}"],
                capture_output=True, text=True, timeout=3,
            )
            for line in out.stdout.splitlines():
                line = line.strip()
                if "Discrete" in line:
                    parts = line.split("Discrete")[-1].strip().split("x")
                    if len(parts) == 2:
                        try:
                            sizes.add((int(parts[0]), int(parts[1])))
                        except ValueError:
                            pass
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            pass
    return sorted(sizes, key=lambda s: s[0] * s[1], reverse=True)


def _open_capture(source: int | str, timeout_sec: float | None = None) -> cv2.VideoCapture:
    if isinstance(source, str):
        cap = cv2.VideoCapture()
        timeout_property = getattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC", None)
        if timeout_property is not None and timeout_sec is not None:
            cap.set(timeout_property, timeout_sec * 1000.0)
        cap.open(source)
        return cap
    return cv2.VideoCapture(source)


def query_camera_capabilities(camera_index: int) -> CameraCapabilities:
    # [C_CAM Phase 10] Enumerate ALL controls the device reports (typed: int/menu/bool),
    # not just the curated cv2-mapped subset. Done BEFORE opening cv2: a held cv2 handle
    # can make `v4l2-ctl --list-ctrls-menus` return nothing (device busy) → we'd silently
    # fall back to the 7-control subset. v4l2 `value=` is authoritative (no cv2.get needed).
    full = _query_v4l2_controls_full(f"/dev/video{camera_index}")

    cap = _open_capture(camera_index)
    if not cap.isOpened():
        raise WebcamUpscaleError("CAMERA_NOT_FOUND", f"Camera {camera_index} not found")

    current_width = max(int(cap.get(getattr(cv2, "CAP_PROP_FRAME_WIDTH", 0)) or 640), 1)
    current_height = max(int(cap.get(getattr(cv2, "CAP_PROP_FRAME_HEIGHT", 0)) or 480), 1)
    resolutions = sorted({(current_width, current_height), *COMMON_RESOLUTIONS})

    # Fall back to the cv2 + CAMERA_CONTROL_MAP path only when v4l2-ctl is unavailable.
    controls: list[CameraControlInfo] = []
    if full:
        for name, c in full.items():
            controls.append(
                CameraControlInfo(
                    name=name,
                    min_value=c["min"], max_value=c["max"], step=c["step"],
                    default_value=c["default"], current_value=c["value"],
                    control_type=c["type"],
                    menu_items=(c["menu"] or None) if c["type"] == "menu" else None,
                    active=c["active"],
                )
            )
    else:
        for name, prop_id in CAMERA_CONTROL_MAP.items():
            if prop_id is None:
                continue
            value = cap.get(prop_id)
            if value == -1:
                continue
            current = int(round(value))
            if name in COMMON_CONTROL_RANGES:
                minimum, maximum, step = COMMON_CONTROL_RANGES[name]
            else:
                continue
            controls.append(
                CameraControlInfo(
                    name=name, min_value=minimum, max_value=maximum, step=step,
                    default_value=max(minimum, min(maximum, current)),
                    current_value=max(minimum, min(maximum, current)),
                )
            )

    cap.release()
    return CameraCapabilities(
        camera_index=camera_index,
        camera_name=f"Camera {camera_index}",
        supported_resolutions=resolutions,
        controls=controls,
    )


def configure_camera(
    camera_index: int,
    config: CameraConfig,
) -> tuple[dict[str, int | tuple[int, int]], list[str], dict[str, tuple[int, int]]]:
    if not config.enabled:
        return {}, [], {}

    capabilities = query_camera_capabilities(camera_index)
    supported = {control.name: control for control in capabilities.controls}
    cap = _open_capture(camera_index)
    if not cap.isOpened():
        raise WebcamUpscaleError("CAMERA_BUSY", f"Camera {camera_index} is unavailable")

    applied: dict[str, int | tuple[int, int]] = {}
    skipped: list[str] = []
    clamped: dict[str, tuple[int, int]] = {}

    for param_name in (
        "sharpness",
        "contrast",
        "brightness",
        "gain",
        "saturation",
        "gamma",
        "backlight_compensation",
    ):
        requested = getattr(config, param_name)
        if requested is None:
            continue
        if param_name not in supported:
            skipped.append(param_name)
            continue
        control = supported[param_name]
        actual = max(control.min_value, min(control.max_value, requested))
        if actual != requested:
            clamped[param_name] = (requested, actual)
        prop_id = CAMERA_CONTROL_MAP[param_name]
        cap.set(prop_id, actual)
        applied[param_name] = actual

    if config.resolution_width is not None and config.resolution_height is not None:
        cap.set(getattr(cv2, "CAP_PROP_FRAME_WIDTH", 3), config.resolution_width)
        cap.set(getattr(cv2, "CAP_PROP_FRAME_HEIGHT", 4), config.resolution_height)
        applied["resolution"] = (config.resolution_width, config.resolution_height)

    cap.release()
    return applied, skipped, clamped


def _analyze_brightness(frames: list[Frame]) -> float:
    """Compute mean brightness (0-255 scale) across a set of frames."""
    if not frames:
        return 128.0
    total = 0.0
    for frame in frames:
        pixels = frame.pixels
        if pixels.dtype == np.float32:
            gray = np.mean(pixels) * 255.0
        else:
            gray = float(np.mean(pixels))
        total += gray
    return total / len(frames)


def _frame_to_uint8(frame: Frame) -> np.ndarray:
    pixels = frame.pixels
    if pixels.dtype == np.float32 or pixels.dtype == np.float64:
        return np.clip(pixels * 255.0, 0, 255).astype(np.uint8)
    return pixels.astype(np.uint8) if pixels.dtype != np.uint8 else pixels


def _frame_to_gray_uint8(frame: Frame) -> np.ndarray:
    uint8 = _frame_to_uint8(frame)
    if uint8.ndim == 2:
        return uint8
    return cv2.cvtColor(uint8, cv2.COLOR_RGB2GRAY)


# [SP_CAM_02_03] Phase 3 — Frame analysis helpers

def _analyze_colorfulness(frames: list[Frame]) -> float:
    if not frames:
        return 30.0
    total = 0.0
    for frame in frames:
        lab = cv2.cvtColor(_frame_to_uint8(frame), cv2.COLOR_RGB2LAB)
        a = lab[:, :, 1].astype(np.float32) - 128.0
        b = lab[:, :, 2].astype(np.float32) - 128.0
        sigma_a, sigma_b = float(np.std(a)), float(np.std(b))
        mu_a, mu_b = float(np.mean(a)), float(np.mean(b))
        total += math.sqrt(sigma_a ** 2 + sigma_b ** 2) + 0.3 * math.sqrt(mu_a ** 2 + mu_b ** 2)
    return total / len(frames)


def _analyze_backlight_ratio(frames: list[Frame]) -> float:
    if not frames:
        return 1.0
    total = 0.0
    for frame in frames:
        gray = _frame_to_gray_uint8(frame)
        h, w = gray.shape
        h3, w3 = h // 3, w // 3
        center = gray[h3:2 * h3, w3:2 * w3]
        center_mean = float(np.mean(center)) if center.size > 0 else 1.0
        total_sum = float(np.sum(gray.astype(np.float64)))
        center_sum = float(np.sum(center.astype(np.float64)))
        border_pixels = h * w - center.shape[0] * center.shape[1]
        border_mean = (total_sum - center_sum) / max(border_pixels, 1)
        total += border_mean / max(center_mean, 1.0)
    return total / len(frames)


def _histogram_entropy(hist: np.ndarray) -> float:
    """[C_CAM_04_03] Shannon entropy (bits, 0..8) of a 256-bin histogram."""
    total = float(hist.sum())
    if total <= 0:
        return 0.0
    probs = hist[hist > 0].astype(np.float64) / total
    return float(-np.sum(probs * np.log2(probs)))


def _analyze_luma_histogram(frames: list[Frame]) -> tuple[float, float, int, int, float, float, float]:
    """Analyze luminance histogram: median, stddev, edges, clipping, entropy.

    Returns: (median, stddev, hist_start, hist_end, clip_low, clip_high, luma_entropy)
    - hist_start/hist_end: first/last bin with ≥0.1% of pixels
    - clip_low/clip_high: fraction of pixels in bins 0-2 / 253-255
    - luma_entropy: Shannon entropy of the luminance histogram (0..8) [C_CAM_04_03]
    """
    if not frames:
        return (128.0, 40.0, 0, 255, 0.0, 0.0, 0.0)
    all_pixels = np.concatenate([_frame_to_gray_uint8(f).ravel() for f in frames])
    total = len(all_pixels)
    median = float(np.median(all_pixels))
    stddev = min(128.0, float(np.std(all_pixels)))

    hist = np.histogram(all_pixels, bins=256, range=(0, 256))[0]
    threshold = total * 0.001
    nonzero_indices = np.where(hist >= threshold)[0]
    hist_start = int(nonzero_indices[0]) if len(nonzero_indices) > 0 else 0
    hist_end = int(nonzero_indices[-1]) if len(nonzero_indices) > 0 else 255

    clip_low = float(hist[0:3].sum()) / total
    clip_high = float(hist[253:256].sum()) / total
    luma_entropy = _histogram_entropy(hist)

    return (median, stddev, hist_start, hist_end, clip_low, clip_high, luma_entropy)


def _estimate_noise_level(frames: list[Frame]) -> float:
    if not frames:
        return 0.0
    total = 0.0
    for frame in frames:
        gray = _frame_to_gray_uint8(frame)
        laplacian = cv2.Laplacian(gray, cv2.CV_32F)
        total += float(np.std(laplacian)) / 255.0
    return max(0.0, min(1.0, total / len(frames)))


def _analyze_color_cast(frames: list[Frame]) -> tuple[float, float]:
    if not frames:
        return (0.0, 0.0)
    total_a, total_b = 0.0, 0.0
    for frame in frames:
        lab = cv2.cvtColor(_frame_to_uint8(frame), cv2.COLOR_RGB2LAB)
        total_a += float(np.mean(lab[:, :, 1].astype(np.float32))) - 128.0
        total_b += float(np.mean(lab[:, :, 2].astype(np.float32))) - 128.0
    return (total_a / len(frames), total_b / len(frames))


def _analyze_saturation_histogram(frames: list[Frame]) -> tuple[tuple[float, float, float], float, float, float]:
    """Compute saturation histogram metrics: percentiles, flatness, entropy, peak_ratio."""
    if not frames:
        return ((0.0, 128.0, 255.0), 1.0, 8.0, 1.0)
    all_sat = np.concatenate([
        cv2.cvtColor(_frame_to_uint8(f), cv2.COLOR_RGB2HSV)[:, :, 1].ravel()
        for f in frames
    ])
    p5, p50, p95 = np.percentile(all_sat, [5, 50, 95])

    hist = np.histogram(all_sat, bins=256, range=(0, 256))[0].astype(np.float64)

    # 5-bin median filter: reject point outliers from sensor defects
    padded = np.pad(hist, 2, mode='edge')
    hist_clean = np.array([np.median(padded[i:i + 5]) for i in range(256)])

    nonzero = hist_clean[hist_clean > 0]
    k = len(nonzero)

    if k < 2:
        flatness = 0.0
    else:
        log_geomean = float(np.sum(np.log(nonzero))) / k
        arith_mean = float(np.sum(nonzero)) / k
        flatness = max(0.0, min(1.0, math.exp(log_geomean) / arith_mean))

    total = float(np.sum(hist_clean))
    if total > 0 and k > 0:
        probs = nonzero / total
        entropy = float(-np.sum(probs * np.log2(probs)))
    else:
        entropy = 0.0

    mean_h = float(np.mean(hist_clean)) if hist_clean.size > 0 else 1.0
    peak_ratio = float(np.max(hist_clean)) / max(mean_h, 1.0)

    return ((float(p5), float(p50), float(p95)), flatness, entropy, max(1.0, peak_ratio))


def analyze_scene(frames: list[Frame]) -> SceneAnalysis | None:
    """[SP_CAM_02_03] Analyze sample frames — collect scene metrics for downstream stages."""
    if not frames:
        return None
    median, stddev, hist_start, hist_end, clip_low, clip_high, luma_entropy = _analyze_luma_histogram(frames)
    sat_percs, sat_flat, sat_ent, sat_peak = _analyze_saturation_histogram(frames)
    return SceneAnalysis(
        mean_brightness=_analyze_brightness(frames),
        median_brightness=median,
        luma_stddev=stddev,
        hist_start=hist_start,
        hist_end=hist_end,
        clip_low=clip_low,
        clip_high=clip_high,
        dynamic_range=(hist_end - hist_start) / 255.0,
        luma_entropy=luma_entropy,
        sat_percentiles=sat_percs,
        sat_flatness=sat_flat,
        sat_entropy=sat_ent,
        sat_peak_ratio=sat_peak,
        colorfulness=_analyze_colorfulness(frames),
        backlight_ratio=_analyze_backlight_ratio(frames),
        estimated_noise_level=_estimate_noise_level(frames),
        color_cast=_analyze_color_cast(frames),
        num_frames_analyzed=len(frames),
    )


# [C_CAM_04_01]–[C_CAM_04_02] Phase 7 — Histogram-based coupled-pair algorithms

def _compute_brightness_contrast(
    scene: SceneAnalysis,
    ctrl_b: CameraControlInfo,
    ctrl_c: CameraControlInfo,
    current_b: int,
    current_c: int,
) -> tuple[int, int]:
    """[C_CAM_04_01] Coupled pair: brightness + contrast via luminance histogram.

    Brightness shifts the histogram (black level offset) → centers median.
    Contrast spreads the histogram (luma gain) → fills range without clipping.

    Uses direct histogram edges and clipping ratios instead of percentiles.
    If contrast causes clipping (clip_low or clip_high > 1%), contrast is reduced.
    """
    median = scene.median_brightness
    hist_start = scene.hist_start
    hist_end = scene.hist_end
    clip_low = scene.clip_low
    clip_high = scene.clip_high

    # Brightness: center the histogram range and minimize empty edges
    # 1. Fix clipping (highest priority — back off from clipped edge)
    # 2. Center the range midpoint (hist_start+hist_end)/2 → 128
    #    This simultaneously minimizes empty zones on both sides
    if clip_high > 0.01:
        brightness_error = -clip_high * 3.0
    elif clip_low > 0.01:
        brightness_error = clip_low * 3.0
    else:
        range_midpoint = (hist_start + hist_end) / 2.0
        brightness_error = (128.0 - range_midpoint) / 128.0
        if abs(brightness_error) < 0.03:
            brightness_error = 0.0

    range_b = ctrl_b.max_value - ctrl_b.min_value
    max_step_b = max(1, round(range_b * 0.04))
    b_step = round(0.10 * brightness_error * range_b)
    b_step = max(-max_step_b, min(max_step_b, b_step))
    new_b = current_b + b_step
    max_dev_b = max(1, round(range_b * 0.30))
    new_b = max(ctrl_b.default_value - max_dev_b, min(ctrl_b.default_value + max_dev_b, new_b))
    new_b = max(ctrl_b.min_value, min(ctrl_b.max_value, new_b))

    # Contrast: balance spreading vs clipping
    range_c = ctrl_c.max_value - ctrl_c.min_value
    max_step_c = max(1, round(range_c * 0.05))
    max_dev_c = max(1, round(range_c * 0.35))

    if clip_low > 0.01 or clip_high > 0.01:
        # Clipping detected → REDUCE contrast
        clip_severity = max(clip_low, clip_high)
        c_step = -max(1, round(clip_severity * range_c * 0.5))
        c_step = max(-max_step_c, c_step)
    else:
        # No clipping → increase contrast if empty margins exist
        empty_low = max(0.0, hist_start - 10.0)
        empty_high = max(0.0, 245.0 - hist_end)
        margin_error = (empty_low + empty_high) / 255.0
        if margin_error < 0.04:
            c_step = 0
        else:
            c_step = round(0.3 * margin_error * range_c)
            c_step = min(max_step_c, c_step)

    new_c = current_c + c_step
    new_c = max(ctrl_c.default_value - max_dev_c, min(ctrl_c.default_value + max_dev_c, new_c))
    new_c = max(ctrl_c.min_value, min(ctrl_c.max_value, new_c))

    return (new_b, new_c)


def _compute_saturation(
    scene: SceneAnalysis,
    ctrl_s: CameraControlInfo,
    current_s: int,
) -> int:
    """[C_CAM_04_02] Saturation via p50 proportional control."""
    _, p50_s, _ = scene.sat_percentiles

    # [C_CAM_04_02] Target: histogram median ≈ 100 (center of useful range)
    error = 100.0 - p50_s
    if abs(error) < 8.0:
        error = 0.0

    range_s = ctrl_s.max_value - ctrl_s.min_value
    max_step = max(1, round(range_s * 0.08))
    step = round(0.10 * error)
    step = max(-max_step, min(max_step, step))

    new_s = current_s + step
    max_dev = max(1, round(range_s * 0.35))
    new_s = max(ctrl_s.default_value - max_dev, min(ctrl_s.default_value + max_dev, new_s))
    new_s = max(ctrl_s.min_value, min(ctrl_s.max_value, new_s))

    return new_s


def _compute_adaptive_backlight(ratio: float, ctrl: CameraControlInfo) -> int:
    if ratio > 1.8:
        return ctrl.max_value
    elif ratio < 1.0:
        return ctrl.min_value
    return ctrl.default_value


# [C_CAM_04_03] Mathematically-grounded auto-exposure

# Exposure family ≈ ±½ stop steps (2^(±0.5), 2^(±0.25), 1.0)
_EXPOSURE_CANDIDATE_GAINS = (0.71, 0.84, 1.0, 1.19, 1.41)
_AE_METRIC_MAX_WIDTH = 320       # downscale width for the candidate metric (cheap per tick)


def _exposure_information_metric(gray_u8: np.ndarray, lam: float = 0.5) -> float:
    """[C_CAM_04_03] Information functional J = H_norm + λ·G_norm for a grayscale frame.

    H_norm — normalized Shannon entropy of the luminance histogram (∈[0,1]).
    G_norm — normalized mean Sobel gradient magnitude (∈[0,1]) — detail/contrast.
    Pure; no camera access. Higher J = more recoverable information.
    """
    if gray_u8.size == 0:
        return 0.0
    hist = np.histogram(gray_u8, bins=256, range=(0, 256))[0]
    h_norm = _histogram_entropy(hist) / 8.0
    gx = cv2.Sobel(gray_u8, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray_u8, cv2.CV_32F, 0, 1, ksize=3)
    g_norm = min(1.0, float(np.mean(np.sqrt(gx * gx + gy * gy))) / 255.0)
    return h_norm + lam * g_norm


def _downscale_gray(gray_u8: np.ndarray, max_width: int = _AE_METRIC_MAX_WIDTH) -> np.ndarray:
    """Downscale a grayscale frame to ≤ max_width for cheap per-tick metric computation."""
    if gray_u8.ndim != 2 or gray_u8.shape[1] <= max_width:
        return gray_u8
    scale = max_width / float(gray_u8.shape[1])
    new_h = max(1, int(round(gray_u8.shape[0] * scale)))
    return cv2.resize(gray_u8, (max_width, new_h), interpolation=cv2.INTER_AREA)


def _compute_exposure(
    scene: SceneAnalysis,
    gray_u8: np.ndarray,
    ctrl_e: CameraControlInfo,
    current_e: int,
    target_brightness: float,
    fps_target: float,
) -> int:
    """[SP_CAM_02_05] Math-grounded auto-exposure: photometric law + entropy max, FPS-capped.

    Level 1 (coarse): photometric reciprocity t_new = t_cur · (L_target / L_current),
        clamped to ±1 stop, clip_high-guarded.
    Level 2 (fine): inside the luminance deadband, pick the exposure scale k that maximizes
        the information functional J over an exposure family, within a luma safety band.
    Result is clamped to the FPS ceiling t ≤ floor(10000 / fps_target). Pure — no camera access.
    """
    t_ceiling = min(ctrl_e.max_value, int(10000.0 / max(fps_target, 1.0)))
    t_ceiling = max(ctrl_e.min_value, t_ceiling)
    median = scene.median_brightness

    # Level 1 — photometric law (clip-guarded)
    if scene.clip_high > 0.01:
        ratio = 1.0 - min(0.5, scene.clip_high * 3.0)        # blown highlights → shorten
    else:
        ratio = target_brightness / max(median, 1.0)
    ratio = max(0.5, min(2.0, ratio))                         # ≤ ±1 stop / tick

    # Level 2 — entropy/gradient max (engaged inside the luma deadband)
    if abs(median - target_brightness) < 6.0 and scene.clip_high <= 0.01 and gray_u8.size > 0:
        small = _downscale_gray(gray_u8).astype(np.float32)
        lo, hi = target_brightness - 32.0, target_brightness + 32.0
        best_k, best_j = None, -1.0
        for k in _EXPOSURE_CANDIDATE_GAINS:
            scaled = np.clip(small * k, 0, 255).astype(np.uint8)
            if not (lo <= float(np.mean(scaled)) <= hi):
                continue                                      # band guard
            j = _exposure_information_metric(scaled)
            if j > best_j:
                best_j, best_k = j, k
        if best_k is not None:
            ratio = best_k

    new_exposure = int(round(current_e * ratio))
    return max(ctrl_e.min_value, min(t_ceiling, new_exposure))


# [C_CAM_04_08] Phase 8 — Unified adaptive pipeline with coupled pairs

_last_applied: dict[int, dict[str, int]] = {}


def adaptive_configure_camera(
    camera_index: int,
    config: CameraConfig,
    sample_frames: list[Frame] | None = None,
) -> tuple[dict[str, int | tuple[int, int]], list[str], dict[str, tuple[int, int]], SceneAnalysis | None]:
    """[SP_CAM_02_02] Adaptive camera configuration with histogram-based coupled pairs."""
    scene = analyze_scene(sample_frames or [])

    if not config.enabled or not config.adaptive:
        applied, skipped, clamped = configure_camera(camera_index, config)
        return applied, skipped, clamped, scene

    capabilities = query_camera_capabilities(camera_index)
    supported = {c.name: c for c in capabilities.controls}
    adjusted = CameraConfig(**config.model_dump())
    baseline = _last_applied.get(camera_index, {})

    if scene is not None:
        # [C_CAM_04_01] Coupled pair: brightness + contrast
        if "brightness" in supported and "contrast" in supported:
            cur_b = baseline.get("brightness", supported["brightness"].default_value)
            cur_c = baseline.get("contrast", supported["contrast"].default_value)
            new_b, new_c = _compute_brightness_contrast(scene, supported["brightness"], supported["contrast"], cur_b, cur_c)
            adjusted.brightness = new_b
            adjusted.contrast = new_c
            logger.info("Adaptive: brightness→%d contrast→%d (median=%.0f hist=%d..%d clip=%.3f/%.3f)", new_b, new_c, scene.median_brightness, scene.hist_start, scene.hist_end, scene.clip_low, scene.clip_high)

        # [C_CAM_04_02] Saturation via p50 proportional control
        if "saturation" in supported:
            cur_s = baseline.get("saturation", supported["saturation"].default_value)
            adjusted.saturation = _compute_saturation(scene, supported["saturation"], cur_s)
            logger.info("Adaptive: saturation→%d (p50=%.0f flat=%.2f peak=%.1f)", adjusted.saturation, scene.sat_percentiles[1], scene.sat_flatness, scene.sat_peak_ratio)

        # Gain — last resort for very dark scenes
        if "gain" in supported:
            cur_gain = baseline.get("gain", supported["gain"].min_value)
            if scene.hist_end < 80:
                adjusted.gain = min(cur_gain + 10, supported["gain"].max_value)
                logger.info("Adaptive: gain→%d (hist_end=%d, dark scene)", adjusted.gain, scene.hist_end)
            else:
                adjusted.gain = supported["gain"].min_value

        # [C_CAM_04_05] Backlight compensation
        if "backlight_compensation" in supported:
            adjusted.backlight_compensation = _compute_adaptive_backlight(scene.backlight_ratio, supported["backlight_compensation"])

    applied, skipped, clamped = configure_camera(camera_index, adjusted)
    _last_applied[camera_index] = {k: v for k, v in applied.items() if isinstance(v, int)}
    return applied, skipped, clamped, scene


def _capture_from_directory(config: FrameSourceConfig) -> list[Frame]:
    directory = Path(config.directory_path or "")
    images = sorted(path for path in directory.iterdir() if path.is_file() and is_image_path(path))
    frames: list[Frame] = []
    start = time.monotonic()
    for image_path in images[: config.max_frames]:
        image = load_image(image_path, as_float32=False)
        frames.append(Frame.from_array(image, time.monotonic() - start, str(image_path)))
    if not frames:
        raise WebcamUpscaleError("EMPTY_SOURCE", f"No frames in directory: {directory}")
    return frames


def capture_frames(config: FrameSourceConfig) -> list[Frame]:
    if config.type == FrameSourceType.DIRECTORY:
        return _capture_from_directory(config)

    if config.type == FrameSourceType.FILE and config.file_path and is_image_path(config.file_path):
        image = load_image(config.file_path, as_float32=False)
        return [Frame.from_array(image, 0.0, config.file_path)]

    if config.type == FrameSourceType.CAMERA:
        source: int | str = config.camera_index
        source_id = f"camera:{config.camera_index}"
    elif config.type == FrameSourceType.IP_CAMERA:
        source = config.stream_url or ""
        source_id = redact_stream_url(config.stream_url) or "ip-camera"
    elif config.type == FrameSourceType.FILE:
        source = config.file_path or ""
        source_id = config.file_path or "file"
    else:
        raise WebcamUpscaleError("SOURCE_UNAVAILABLE", f"Unsupported source: {describe_source(config)}")

    cap = _open_capture(source, config.connection_timeout_sec if config.type == FrameSourceType.IP_CAMERA else None)
    if not cap.isOpened():
        cap.release()
        if config.type == FrameSourceType.IP_CAMERA:
            raise WebcamUpscaleError(
                "STREAM_CONNECTION_FAILED",
                f"Unable to connect to stream: {source_id}",
            )
        raise WebcamUpscaleError("SOURCE_UNAVAILABLE", f"Unable to open source: {source_id}")

    frames: list[Frame] = []
    start = time.monotonic()
    target_period = 1.0 / config.fps_limit if config.fps_limit else None
    next_capture_time = start

    try:
        while len(frames) < config.max_frames:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            rgb_frame = bgr_to_rgb(frame)
            timestamp = time.monotonic() - start
            frames.append(Frame.from_array(rgb_frame, timestamp, source_id))

            if target_period and config.type in {FrameSourceType.CAMERA, FrameSourceType.IP_CAMERA}:
                next_capture_time += target_period
                sleep_for = next_capture_time - time.monotonic()
                if sleep_for > 0:
                    time.sleep(sleep_for)
    except cv2.error as exc:
        raise WebcamUpscaleError("CAPTURE_FAILED", f"Capture failed for {source_id}") from exc
    finally:
        cap.release()

    if not frames:
        raise WebcamUpscaleError("EMPTY_SOURCE", f"Source returned no frames: {source_id}")
    return frames
