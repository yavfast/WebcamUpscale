"""[SP_SND_02] Sensor noise detection, correction, and calibration.

Camera identification, adaptive hot/dead pixel detection, dark frame
subtraction, flat-field normalization, banding correction, and temporal
noise profiling.
"""

from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path
from urllib.parse import urlsplit

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import (
    CalibrationRequest,
    CameraIdentity,
    CameraIdSource,
    DefectMap,
    DefectType,
    DarkFrameData,
    FlatFieldData,
    FrameSourceConfig,
    FrameSourceType,
    Frame,
    NoiseCorrectionMethod,
    NoiseDetectionConfig,
    NoiseDetectionResult,
    TemporalNoiseProfile,
)
from .utils import to_float32, utc_now_iso

logger = logging.getLogger(__name__)


def _sha256_short(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# [SP_SND_02_01] Camera identification
# ---------------------------------------------------------------------------

def _read_sysfs(base: Path, name: str) -> str | None:
    try:
        return (base / name).read_text().strip() or None
    except (FileNotFoundError, PermissionError, OSError):
        return None


def identify_camera(
    source_config: FrameSourceConfig,
    camera_alias: str | None = None,
) -> CameraIdentity:
    """Determine a stable camera identity for profile binding."""

    if source_config.type == FrameSourceType.CAMERA:
        index = source_config.camera_index
        v4l_dir = Path(f"/sys/class/video4linux/video{index}")
        device_dir = v4l_dir / "device"

        camera_name = _read_sysfs(v4l_dir, "name") or f"camera{index}"

        # Try to read resolution from V4L2 (best effort)
        resolution = (0, 0)

        # Priority 1: USB serial number
        serial = _read_sysfs(device_dir / "..", "serial")
        if serial:
            vendor = _read_sysfs(device_dir / "..", "idVendor")
            product = _read_sysfs(device_dir / "..", "idProduct")
            return CameraIdentity(
                camera_id=_sha256_short(serial),
                id_source=CameraIdSource.SERIAL,
                serial_number=serial,
                vendor_id=vendor,
                product_id=product,
                camera_name=camera_name,
                resolution=resolution,
            )

        # Priority 2: USB vendor:product + bus path
        vendor = _read_sysfs(device_dir / "..", "idVendor")
        product = _read_sysfs(device_dir / "..", "idProduct")
        if vendor and product:
            busnum = _read_sysfs(device_dir / "..", "busnum") or "0"
            devpath = _read_sysfs(device_dir / "..", "devpath") or "0"
            bus_path = f"{busnum}:{devpath}"
            return CameraIdentity(
                camera_id=_sha256_short(f"{vendor}{product}{bus_path}"),
                id_source=CameraIdSource.USB_PATH,
                vendor_id=vendor,
                product_id=product,
                bus_path=bus_path,
                camera_name=camera_name,
                resolution=resolution,
            )

        # Priority 3: fingerprint (name only — resolutions not available without device)
        return CameraIdentity(
            camera_id=_sha256_short(camera_name),
            id_source=CameraIdSource.FINGERPRINT,
            camera_name=camera_name,
            resolution=resolution,
        )

    if source_config.type == FrameSourceType.IP_CAMERA:
        if camera_alias:
            name = camera_alias
        elif source_config.stream_url:
            name = urlsplit(source_config.stream_url).hostname or "ip-camera"
        else:
            name = "ip-camera"
        return CameraIdentity(
            camera_id=_sha256_short(name),
            id_source=CameraIdSource.USER_ALIAS,
            camera_name=name,
            resolution=(0, 0),
        )

    if source_config.type == FrameSourceType.DIRECTORY:
        dir_path = source_config.directory_path or "unknown"
        return CameraIdentity(
            camera_id=_sha256_short(dir_path),
            id_source=CameraIdSource.DIRECTORY_PATH,
            camera_name=Path(dir_path).name,
            resolution=(0, 0),
        )

    # FILE — try EXIF
    if source_config.file_path:
        try:
            from PIL import Image
            from PIL.ExifTags import Base as ExifBase

            with Image.open(source_config.file_path) as img:
                exif = img.getexif()
                make = exif.get(ExifBase.Make, "")
                model = exif.get(ExifBase.Model, "")
                if make or model:
                    name = f"{make} {model}".strip()
                    serial_exif = exif.get(0xA431, "")  # BodySerialNumber
                    return CameraIdentity(
                        camera_id=_sha256_short(f"{name}{serial_exif}"),
                        id_source=CameraIdSource.EXIF,
                        serial_number=serial_exif or None,
                        camera_name=name,
                        resolution=(img.width, img.height),
                    )
        except Exception:
            pass

    raise WebcamUpscaleError(
        "UNSUPPORTED_SOURCE",
        "Cannot identify camera for this source type",
    )


# ---------------------------------------------------------------------------
# [SP_SND_02_02] Noise detection & correction core
# ---------------------------------------------------------------------------

def detect_and_correct_noise(
    image: np.ndarray,
    config: NoiseDetectionConfig,
) -> tuple[NoiseDetectionResult, None]:
    """[SP_SND_02_02] Fast sensor defect removal.

    Per-channel: median filter → compare → replace outliers with median.
    ~10ms for 640x480. Runs every frame.
    """
    start = time.perf_counter()
    h, w, c = image.shape
    result = image.copy()
    ksize = config.adaptive_window_size
    threshold = config.hot_threshold / 255.0
    per_channel_defects = [0] * c
    any_defect = np.zeros((h, w), dtype=bool)

    for ch in range(c):
        channel = result[:, :, ch]
        med = cv2.medianBlur(channel, ksize)
        mask = np.abs(channel - med) > threshold
        result[:, :, ch] = np.where(mask, med, channel)
        count = int(mask.sum())
        per_channel_defects[ch] = count
        any_defect |= mask

    defects_found = int(any_defect.sum())
    elapsed = time.perf_counter() - start

    noise_result = NoiseDetectionResult(
        image=np.clip(result, 0.0, 1.0),
        defects_found=defects_found,
        defects_corrected=defects_found,
        per_channel_defects=tuple(per_channel_defects),
        dark_frame_applied=False,
        flat_field_applied=False,
        banding_corrected=False,
        processing_time_sec=elapsed,
    )

    return noise_result, None


# ---------------------------------------------------------------------------
# [SP_SND_02_03] Dark frame calibration
# ---------------------------------------------------------------------------

def calibrate_dark_frame(
    frames: list[Frame],
    request: CalibrationRequest,
) -> DarkFrameData:
    """Calibrate dark frame from captured frames (lens cap must be on)."""
    if len(frames) < request.frame_count:
        raise WebcamUpscaleError(
            "INSUFFICIENT_FRAMES",
            f"Need {request.frame_count} frames, got {len(frames)}",
        )

    float_frames = np.stack([to_float32(f.pixels) for f in frames[:request.frame_count]])
    dark_frame = float_frames.mean(axis=0).astype(np.float32)

    mean_level = float(dark_frame.mean())
    if mean_level > 0.1:
        raise WebcamUpscaleError(
            "BRIGHT_DARK_FRAME",
            f"Dark frame mean level {mean_level:.4f} > 0.1 — ensure lens is capped",
        )

    c = dark_frame.shape[2]
    hot_mask = dark_frame > request.hot_threshold_dark

    now = utc_now_iso()
    return DarkFrameData(
        dark_frame=dark_frame,
        frame_count=len(frames),
        hot_pixels=DefectMap(
            mask=hot_mask,
            defect_count=int(np.sum(hot_mask)),
            per_channel_count=tuple(int(np.sum(hot_mask[:, :, ch])) for ch in range(c)),
            defect_types={DefectType.HOT: int(np.sum(hot_mask))},
            source_method=NoiseCorrectionMethod.DARK_FRAME,
            created=now,
        ),
        mean_dark_level=mean_level,
        max_dark_level=float(dark_frame.max()),
        calibrated_at=now,
    )


# ---------------------------------------------------------------------------
# [SP_SND_02_04] Flat-field calibration
# ---------------------------------------------------------------------------

def calibrate_flat_field(
    frames: list[Frame],
    request: CalibrationRequest,
) -> FlatFieldData:
    """Calibrate flat-field from captured frames (uniform illumination required)."""
    if len(frames) < request.frame_count:
        raise WebcamUpscaleError(
            "INSUFFICIENT_FRAMES",
            f"Need {request.frame_count} frames, got {len(frames)}",
        )

    float_frames = np.stack([to_float32(f.pixels) for f in frames[:request.frame_count]])
    flat_raw = float_frames.mean(axis=0).astype(np.float32)

    if float(flat_raw.mean()) < 0.2:
        raise WebcamUpscaleError(
            "DARK_FLAT_FIELD",
            "Flat-field mean level < 0.2 — increase illumination",
        )

    # Normalize per channel to mean = 1.0
    c = flat_raw.shape[2]
    flat_norm = flat_raw.copy()
    for ch in range(c):
        ch_mean = float(flat_raw[:, :, ch].mean())
        if ch_mean < 1e-6:
            ch_mean = 1e-6
        flat_norm[:, :, ch] = flat_raw[:, :, ch] / ch_mean

    flat_norm = np.maximum(flat_norm, 1e-6)

    cv = float(np.std(flat_norm) / np.mean(flat_norm))
    if cv >= 0.3:
        logger.warning("UNEVEN_ILLUMINATION: coefficient of variation %.3f >= 0.3", cv)

    # Detect gain defects
    gain_mask = np.abs(flat_norm - 1.0) > request.gain_threshold

    now = utc_now_iso()
    return FlatFieldData(
        flat_field=flat_norm,
        frame_count=len(frames),
        gain_defects=DefectMap(
            mask=gain_mask,
            defect_count=int(np.sum(gain_mask)),
            per_channel_count=tuple(int(np.sum(gain_mask[:, :, ch])) for ch in range(c)),
            source_method=NoiseCorrectionMethod.FLAT_FIELD,
            created=now,
        ),
        coefficient_of_variation=cv,
        calibrated_at=now,
    )


# ---------------------------------------------------------------------------
# [SP_SND_02_05] Temporal profiling
# ---------------------------------------------------------------------------

def update_temporal_profile(
    frames: list[Frame],
    static_masks: list[np.ndarray | None] | None = None,
    existing: TemporalNoiseProfile | None = None,
    stuck_threshold: float = 1e-5,
) -> TemporalNoiseProfile:
    """Build or incrementally update a temporal noise profile."""
    if len(frames) < 8:
        raise WebcamUpscaleError(
            "INSUFFICIENT_FRAMES",
            f"Need >= 8 frames for temporal profiling, got {len(frames)}",
        )

    stacked = np.stack([to_float32(f.pixels) for f in frames])  # (N, H, W, C)

    # Apply static masks: exclude motion pixels
    if static_masks is not None:
        combined_static = None
        for mask in static_masks:
            if mask is not None:
                if combined_static is None:
                    combined_static = mask.copy()
                else:
                    combined_static &= mask

        if combined_static is not None:
            motion_pixels = ~combined_static
            for i in range(stacked.shape[0]):
                for ch in range(stacked.shape[3]):
                    stacked[i, motion_pixels, ch] = np.nan

    variance_map = np.nanvar(stacked, axis=0).astype(np.float32)

    # Merge with existing profile
    frame_count = len(frames)
    if existing is not None:
        total_n = existing.frame_count + frame_count
        variance_map = (existing.variance_map * existing.frame_count + variance_map * frame_count) / total_n
        frame_count = total_n

    # Detect stuck pixels: near-zero variance, exclude NaN
    valid_mask = ~np.isnan(variance_map)
    stuck_mask = (variance_map < stuck_threshold) & valid_mask

    # Detect RTS pixels: simplified bimodal test on candidates
    h, w, c = variance_map.shape
    rts_mask = np.zeros((h, w, c), dtype=bool)

    median_var = float(np.nanmedian(variance_map))
    if median_var > 0:
        rts_candidates = (variance_map > median_var * 3) & valid_mask & ~stuck_mask
        for ch in range(c):
            candidate_ys, candidate_xs = np.where(rts_candidates[:, :, ch])
            for y, x in zip(candidate_ys, candidate_xs):
                values = stacked[:, y, x, ch]
                values = values[~np.isnan(values)]
                if len(values) < 8:
                    continue
                sorted_vals = np.sort(values)
                gaps = np.diff(sorted_vals)
                if len(gaps) == 0:
                    continue
                max_gap = float(gaps.max())
                val_range = float(sorted_vals[-1] - sorted_vals[0])
                if val_range > 0 and max_gap / val_range > 0.3:
                    rts_mask[y, x, ch] = True

    now = utc_now_iso()
    return TemporalNoiseProfile(
        variance_map=np.nan_to_num(variance_map, nan=0.0).astype(np.float32),
        frame_count=frame_count,
        stuck_pixels=DefectMap(
            mask=stuck_mask,
            defect_count=int(np.sum(stuck_mask)),
            per_channel_count=tuple(int(np.sum(stuck_mask[:, :, ch])) for ch in range(c)),
            defect_types={DefectType.STUCK: int(np.sum(stuck_mask))},
            source_method=NoiseCorrectionMethod.TEMPORAL_PROFILE,
            created=now,
        ),
        rts_pixels=DefectMap(
            mask=rts_mask,
            defect_count=int(np.sum(rts_mask)),
            per_channel_count=tuple(int(np.sum(rts_mask[:, :, ch])) for ch in range(c)),
            defect_types={DefectType.RTS: int(np.sum(rts_mask))},
            source_method=NoiseCorrectionMethod.TEMPORAL_PROFILE,
            created=now,
        ),
        mean_variance=float(np.nanmean(variance_map)),
        last_updated=now,
    )
