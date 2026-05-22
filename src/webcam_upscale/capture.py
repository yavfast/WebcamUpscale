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


def _analyze_histogram_percentiles(frames: list[Frame]) -> tuple[float, float, float, float, float]:
    if not frames:
        return (0.0, 0.0, 128.0, 255.0, 255.0)
    all_pixels = np.concatenate([_frame_to_gray_uint8(f).ravel() for f in frames])
    p1, p5, p50, p95, p99 = np.percentile(all_pixels, [1, 5, 50, 95, 99])
    return (float(p1), float(p5), float(p50), float(p95), float(p99))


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


def analyze_scene(frames: list[Frame]) -> SceneAnalysis | None:
    """[SP_CAM_02_03] Analyze sample frames — collect scene metrics for downstream stages."""
    if not frames:
        return None
    percentiles = _analyze_histogram_percentiles(frames)
    p1, _, _, _, p99 = percentiles
    return SceneAnalysis(
        mean_brightness=_analyze_brightness(frames),
        colorfulness=_analyze_colorfulness(frames),
        backlight_ratio=_analyze_backlight_ratio(frames),
        histogram_percentiles=percentiles,
        dynamic_range=(p99 - p1) / 255.0,
        estimated_noise_level=_estimate_noise_level(frames),
        color_cast=_analyze_color_cast(frames),
        num_frames_analyzed=len(frames),
    )


# [C_CAM_04_02]–[C_CAM_04_05] Phase 4 — Adaptive parameter algorithms

def _compute_adaptive_gamma(brightness: float, target_brightness: float) -> int:
    if brightness <= 1.0 or brightness >= 254.0:
        return 100
    gamma_value = round(100 * (math.log(target_brightness / 255.0) / math.log(brightness / 255.0)))
    return max(72, min(200, gamma_value))


def _compute_adaptive_saturation(colorfulness: float, ctrl: CameraControlInfo) -> int:
    if colorfulness > 60:
        sat = round(ctrl.default_value * 0.90)
    elif colorfulness < 15:
        sat = round(ctrl.default_value * 1.05)
    else:
        sat = ctrl.default_value
    return max(ctrl.min_value, min(ctrl.max_value, sat))


def _compute_adaptive_backlight(ratio: float, ctrl: CameraControlInfo) -> int:
    if ratio > 1.8:
        return ctrl.max_value
    elif ratio < 1.0:
        return ctrl.min_value
    return ctrl.default_value


# [C_CAM_04_08] Phase 5 — Unified adaptive pipeline

def adaptive_configure_camera(
    camera_index: int,
    config: CameraConfig,
    sample_frames: list[Frame] | None = None,
) -> tuple[dict[str, int | tuple[int, int]], list[str], dict[str, tuple[int, int]], SceneAnalysis | None]:
    """[SP_CAM_02_02] Adaptive camera configuration with full scene analysis."""
    scene = analyze_scene(sample_frames or [])

    if not config.enabled or not config.adaptive:
        applied, skipped, clamped = configure_camera(camera_index, config)
        return applied, skipped, clamped, scene

    brightness = scene.mean_brightness if scene else 128.0
    target = float(config.target_brightness)
    delta = abs(brightness - target) / max(target, 1.0)

    if delta < config.brightness_change_threshold:
        logger.debug("Adaptive camera: brightness %.1f within threshold of target %d", brightness, config.target_brightness)
        applied, skipped, clamped = configure_camera(camera_index, config)
        return applied, skipped, clamped, scene

    capabilities = query_camera_capabilities(camera_index)
    supported = {c.name: c for c in capabilities.controls}
    adjusted = CameraConfig(**config.model_dump())

    if "gamma" in supported:
        adjusted.gamma = _compute_adaptive_gamma(brightness, target)
        logger.info("Adaptive camera: gamma → %d (brightness=%.0f, target=%d)", adjusted.gamma, brightness, config.target_brightness)

    if "saturation" in supported and scene is not None:
        adjusted.saturation = _compute_adaptive_saturation(scene.colorfulness, supported["saturation"])
        logger.info("Adaptive camera: saturation → %d (colorfulness=%.1f)", adjusted.saturation, scene.colorfulness)

    if "backlight_compensation" in supported and scene is not None:
        adjusted.backlight_compensation = _compute_adaptive_backlight(scene.backlight_ratio, supported["backlight_compensation"])
        logger.info("Adaptive camera: backlight_compensation → %d (ratio=%.2f)", adjusted.backlight_compensation, scene.backlight_ratio)

    if brightness < target * 0.7:
        if adjusted.gain is not None:
            adjusted.gain = min((adjusted.gain or 0) + 20, 255)
        if adjusted.brightness is not None:
            adjusted.brightness = min((adjusted.brightness or 128) + 15, 255)
        logger.info("Adaptive camera: scene dark (%.0f), increasing gain/brightness", brightness)
    elif brightness > target * 1.3:
        if adjusted.gain is not None:
            adjusted.gain = max((adjusted.gain or 0) - 10, 0)
        if adjusted.brightness is not None:
            adjusted.brightness = max((adjusted.brightness or 128) - 15, 0)
        logger.info("Adaptive camera: scene bright (%.0f), decreasing gain/brightness", brightness)

    applied, skipped, clamped = configure_camera(camera_index, adjusted)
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
