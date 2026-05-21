from __future__ import annotations

import logging
import time
from pathlib import Path

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import CameraCapabilities, CameraConfig, CameraControlInfo, Frame, FrameSourceConfig, FrameSourceType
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
            name_part = line.split("(")[0].strip().lower().replace(" ", "_")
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


def adaptive_configure_camera(
    camera_index: int,
    config: CameraConfig,
    sample_frames: list[Frame] | None = None,
) -> tuple[dict[str, int | tuple[int, int]], list[str], dict[str, tuple[int, int]]]:
    """[SP_WUS_02_02] Adaptive camera configuration based on scene brightness."""
    if not config.enabled or not config.adaptive:
        return configure_camera(camera_index, config)

    brightness = _analyze_brightness(sample_frames or [])
    target = float(config.target_brightness)
    delta = abs(brightness - target) / max(target, 1.0)

    if delta < config.brightness_change_threshold:
        logger.debug("Adaptive camera: brightness %.1f within threshold of target %d", brightness, config.target_brightness)
        return configure_camera(camera_index, config)

    adjusted = CameraConfig(**config.model_dump())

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

    return configure_camera(camera_index, adjusted)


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
