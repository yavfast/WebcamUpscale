from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}
VIDEO_EXTENSIONS = {".avi", ".mp4", ".mov", ".mkv", ".webm", ".mjpg", ".mjpeg"}


def ensure_dir(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def to_float32(image: np.ndarray) -> np.ndarray:
    array = np.asarray(image)
    if array.dtype == np.uint8:
        return array.astype(np.float32) / 255.0
    if array.dtype != np.float32:
        array = array.astype(np.float32)
    return np.clip(array, 0.0, 1.0)


def to_uint8(image: np.ndarray) -> np.ndarray:
    # Single-pass: avoid the redundant to_float32 (extra astype-copy + double clip).
    # Bit-identical values to the previous clip(to_float32(x))*255 form.
    # NOTE: for a uint8 input the SAME array is returned (not a copy) — callers must
    # treat the result as read-only (all current consumers: imwrite/imencode/cvtColor are).
    array = np.asarray(image)
    if array.dtype == np.uint8:
        return array
    if array.dtype != np.float32:
        array = array.astype(np.float32)
    return (np.clip(array, 0.0, 1.0) * 255.0).round().astype(np.uint8)


def to_gray(image: np.ndarray) -> np.ndarray:
    array = to_float32(image)
    if array.ndim == 2:
        return array
    if array.shape[2] == 1:
        return array[..., 0]
    return np.dot(array[..., :3], np.array([0.299, 0.587, 0.114], dtype=np.float32))


def ensure_channel_dimension(image: np.ndarray) -> np.ndarray:
    array = np.asarray(image)
    if array.ndim == 2:
        return array[..., np.newaxis]
    return array


def bgr_to_rgb(image: np.ndarray) -> np.ndarray:
    if image.ndim == 3 and image.shape[2] == 3:
        return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    return image


def rgb_to_bgr(image: np.ndarray) -> np.ndarray:
    if image.ndim == 3 and image.shape[2] == 3:
        return cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
    return image


def load_image(path: str | Path, *, as_float32: bool = True) -> np.ndarray:
    image_path = Path(path)
    image = cv2.imread(str(image_path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise FileNotFoundError(f"Unable to read image: {image_path}")
    image = ensure_channel_dimension(image)
    if image.shape[2] == 3:
        image = bgr_to_rgb(image)
    if as_float32:
        return to_float32(image)
    return image


def save_image(image: np.ndarray, path: str | Path) -> Path:
    output_path = Path(path)
    ensure_dir(output_path.parent)
    array = ensure_channel_dimension(to_uint8(image))
    if array.shape[2] == 1:
        cv2.imwrite(str(output_path), array[..., 0])
    else:
        cv2.imwrite(str(output_path), rgb_to_bgr(array))
    return output_path


def is_image_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTENSIONS


def is_video_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def list_image_files(directory: str | Path) -> list[Path]:
    root = Path(directory)
    return sorted(path for path in root.iterdir() if path.is_file() and is_image_path(path))


def clip_image(image: np.ndarray) -> np.ndarray:
    # [C_PO_03_01_09] float32 fast-path: to_float32 on float32 input is itself a
    # full-frame clip-copy, so clip(to_float32(x)) paid two copies per call on the
    # stream hot path. One clip, same values. to_float32 output is already clipped,
    # so the non-float32 branch needs no second clip either.
    array = np.asarray(image)
    if array.dtype == np.float32:
        return np.clip(array, 0.0, 1.0)
    return to_float32(array)


def redact_stream_url(url: str | None) -> str | None:
    if not url:
        return url
    parts = urlsplit(url)
    if parts.hostname is None:
        return url
    user = parts.username
    password = parts.password
    host = parts.hostname
    port = f":{parts.port}" if parts.port else ""
    if user and password is not None:
        netloc = f"{user}:***@{host}{port}"
    elif user:
        netloc = f"{user}@{host}{port}"
    else:
        netloc = f"{host}{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def available_gpu() -> bool:
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def require_gpu_available(device: Any) -> None:
    """Raise GPU_BACKEND_UNAVAILABLE when a GPU device is requested but no GPU backend exists.

    [PL_REFACTOR CF-10] Unifies the neural-stub GPU guard duplicated across the upscale,
    deblur, and AI-correction stages. `GPU_BACKEND_UNAVAILABLE` is the spec-sanctioned code
    (acceleration.py already uses it); the prior per-stage `GPU_UNAVAILABLE` string was in no
    spec error table. `device` is duck-typed via `.value` (a DeviceType enum) so this Layer-0
    util stays free of a models import.
    """
    requested_gpu = getattr(device, "value", device) == "GPU"
    if requested_gpu and not available_gpu():
        raise WebcamUpscaleError("GPU_BACKEND_UNAVAILABLE", "GPU inference is unavailable")


def describe_source(source: Any) -> str:
    source_type = getattr(source, "type", None)
    if source_type is None and isinstance(source, dict):
        source_type = source.get("type")
    source_name = getattr(source_type, "value", source_type)

    if source_name == "CAMERA":
        return f"camera:{getattr(source, 'camera_index', 0)}"
    if source_name == "IP_CAMERA":
        return redact_stream_url(getattr(source, "stream_url", None)) or "ip-camera"
    if source_name == "FILE":
        return str(getattr(source, "file_path", "file"))
    if source_name == "DIRECTORY":
        return str(getattr(source, "directory_path", "directory"))
    return str(source_name or "unknown")


def json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if hasattr(value, "value"):
        return value.value
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    raise TypeError(f"Object of type {type(value)!r} is not JSON serializable")
