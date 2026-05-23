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


def _query_v4l2_controls(device_path: str) -> dict[str, tuple[int, int, int, int]]:
    """Query real V4L2 control ranges via v4l2-ctl. Returns {name: (min, max, step, default)}."""
    import subprocess
    result: dict[str, tuple[int, int, int, int]] = {}
    try:
        out = subprocess.run(
            ["v4l2-ctl", "-d", device_path, "--list-ctrls"],
            capture_output=True, text=True, timeout=3,
        )
        for line in out.stdout.splitlines():
            line = line.strip()
            if not line or ":" not in line:
                continue
            raw_name = line.split("(")[0].strip().lower()
            name_part = raw_name.split()[0] if raw_name else ""
            attrs: dict[str, int] = {}
            for token in line.split(":")[1].split():
                if "=" in token:
                    k, v = token.split("=", 1)
                    try:
                        attrs[k] = int(v)
                    except ValueError:
                        pass
            if "min" in attrs and "max" in attrs:
                result[name_part] = (
                    attrs["min"], attrs["max"],
                    attrs.get("step", 1), attrs.get("default", attrs["min"]),
                )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return result


def _query_v4l2_framesizes(device_path: str) -> list[tuple[int, int]]:
    """Query real frame sizes via v4l2-ctl."""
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
    cap = _open_capture(camera_index)
    if not cap.isOpened():
        raise WebcamUpscaleError("CAMERA_NOT_FOUND", f"Camera {camera_index} not found")

    current_width = max(int(cap.get(getattr(cv2, "CAP_PROP_FRAME_WIDTH", 0)) or 640), 1)
    current_height = max(int(cap.get(getattr(cv2, "CAP_PROP_FRAME_HEIGHT", 0)) or 480), 1)
    resolutions = sorted({(current_width, current_height), *COMMON_RESOLUTIONS})

    v4l2_ranges = _query_v4l2_controls(f"/dev/video{camera_index}")

    controls: list[CameraControlInfo] = []
    for name, prop_id in CAMERA_CONTROL_MAP.items():
        if prop_id is None:
            continue
        value = cap.get(prop_id)
        if value == -1:
            continue
        current = int(round(value))

        if name in v4l2_ranges:
            minimum, maximum, step, default = v4l2_ranges[name]
        elif name in COMMON_CONTROL_RANGES:
            minimum, maximum, step = COMMON_CONTROL_RANGES[name]
            default = current
        else:
            continue

        controls.append(
            CameraControlInfo(
                name=name,
                min_value=minimum,
                max_value=maximum,
                step=step,
                default_value=max(minimum, min(maximum, default)),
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


def _analyze_luma_histogram(frames: list[Frame]) -> tuple[float, float, int, int, float, float]:
    """Analyze luminance histogram: median, stddev, edges, clipping.

    Returns: (median, stddev, hist_start, hist_end, clip_low, clip_high)
    - hist_start/hist_end: first/last bin with ≥0.1% of pixels
    - clip_low/clip_high: fraction of pixels in bins 0-2 / 253-255
    """
    if not frames:
        return (128.0, 40.0, 0, 255, 0.0, 0.0)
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

    return (median, stddev, hist_start, hist_end, clip_low, clip_high)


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
    nonzero = hist[hist > 0]
    k = len(nonzero)

    if k < 2:
        flatness = 0.0
    else:
        log_geomean = float(np.sum(np.log(nonzero))) / k
        arith_mean = float(np.sum(nonzero)) / k
        flatness = max(0.0, min(1.0, math.exp(log_geomean) / arith_mean))

    total = float(np.sum(hist))
    if total > 0 and k > 0:
        probs = nonzero / total
        entropy = float(-np.sum(probs * np.log2(probs)))
    else:
        entropy = 0.0

    mean_h = float(np.mean(hist)) if hist.size > 0 else 1.0
    peak_ratio = float(np.max(hist)) / max(mean_h, 1.0)

    return ((float(p5), float(p50), float(p95)), flatness, entropy, max(1.0, peak_ratio))


def analyze_scene(frames: list[Frame]) -> SceneAnalysis | None:
    """[SP_CAM_02_03] Analyze sample frames — collect scene metrics for downstream stages."""
    if not frames:
        return None
    median, stddev, hist_start, hist_end, clip_low, clip_high = _analyze_luma_histogram(frames)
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


def _compute_saturation_gamma(
    scene: SceneAnalysis,
    ctrl_s: CameraControlInfo,
    ctrl_g: CameraControlInfo,
    current_s: int,
    current_g: int,
) -> tuple[int, int]:
    """[C_CAM_04_02] Coupled pair: saturation + gamma via saturation histogram."""
    p5_s, p50_s, p95_s = scene.sat_percentiles
    spread_s = p95_s - p5_s

    spread_error = max(0.0, 160.0 - spread_s)
    if spread_error < 25.0:
        spread_error = 0.0
    range_s = ctrl_s.max_value - ctrl_s.min_value
    max_step_s = max(1, round(range_s * 0.08))
    s_step = round(0.08 * spread_error * range_s / 255.0)
    s_step = max(-max_step_s, min(max_step_s, s_step))
    new_s = current_s + s_step
    max_dev_s = max(1, round(range_s * 0.35))
    new_s = max(ctrl_s.default_value - max_dev_s, min(ctrl_s.default_value + max_dev_s, new_s))
    new_s = max(ctrl_s.min_value, min(ctrl_s.max_value, new_s))

    new_g = current_g
    if scene.sat_flatness < 0.3 and scene.sat_peak_ratio > 5.0:
        g_step = 3
        if p50_s < 80:
            new_g = max(ctrl_g.min_value, current_g - g_step)
        elif p50_s > 180:
            new_g = min(ctrl_g.max_value, current_g + g_step)
        max_dev_g = 20
        new_g = max(ctrl_g.default_value - max_dev_g, min(ctrl_g.default_value + max_dev_g, new_g))

    return (new_s, new_g)


def _compute_adaptive_backlight(ratio: float, ctrl: CameraControlInfo) -> int:
    if ratio > 1.8:
        return ctrl.max_value
    elif ratio < 1.0:
        return ctrl.min_value
    return ctrl.default_value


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

        # [C_CAM_04_02] Coupled pair: saturation + gamma
        if "saturation" in supported and "gamma" in supported:
            cur_s = baseline.get("saturation", supported["saturation"].default_value)
            cur_g = baseline.get("gamma", supported["gamma"].default_value)
            new_s, new_g = _compute_saturation_gamma(scene, supported["saturation"], supported["gamma"], cur_s, cur_g)
            adjusted.saturation = new_s
            adjusted.gamma = new_g
            logger.info("Adaptive: saturation→%d gamma→%d (sat_spread=%.0f flat=%.2f peak=%.1f)", new_s, new_g, scene.sat_percentiles[2] - scene.sat_percentiles[0], scene.sat_flatness, scene.sat_peak_ratio)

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
