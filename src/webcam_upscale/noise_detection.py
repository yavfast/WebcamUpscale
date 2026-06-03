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
from .parallel import parallel_channels, resolve_workers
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

def _debande_channel(
    channel: np.ndarray,
    min_threshold: float,
    max_correction: float,
) -> tuple[np.ndarray, float, float]:
    """Row/column median offset removal for a single channel.

    Returns (corrected_channel, row_magnitude, col_magnitude).
    """
    # Row banding: per-row median minus global median of rows
    row_medians = np.median(channel, axis=1)
    row_offsets = row_medians - float(np.median(row_medians))
    row_active = np.abs(row_offsets) >= min_threshold
    row_correction = np.where(
        row_active,
        np.clip(row_offsets, -max_correction, max_correction),
        0.0,
    ).astype(np.float32)
    corrected = channel - row_correction[:, np.newaxis]

    # Column banding on row-corrected channel
    col_medians = np.median(corrected, axis=0)
    col_offsets = col_medians - float(np.median(col_medians))
    col_active = np.abs(col_offsets) >= min_threshold
    col_correction = np.where(
        col_active,
        np.clip(col_offsets, -max_correction, max_correction),
        0.0,
    ).astype(np.float32)
    corrected = corrected - col_correction[np.newaxis, :]

    row_mag = float(np.mean(np.abs(row_correction)))
    col_mag = float(np.mean(np.abs(col_correction)))
    return corrected, row_mag, col_mag


def detect_and_correct_noise(
    image: np.ndarray,
    config: NoiseDetectionConfig,
    dark_frame: np.ndarray | None = None,
    defect_mask: np.ndarray | None = None,
    flat_field: np.ndarray | None = None,
) -> tuple[NoiseDetectionResult, None]:
    """[SP_SND_02_02] Sensor noise compensation pipeline.

    Order per spec: dark_frame → known-defect replacement → adaptive MAD
    hot/dead detection → flat_field → row/col banding correction. Fully
    vectorized; ~12 ms for 640x480 with all stages.
    """
    start = time.perf_counter()
    h, w, c = image.shape
    # [SP_PO_02_03] The MAD detector (2 median filters/channel) and debanding (2 full
    # medians/channel) are independent per RGB channel → run them concurrently (bit-exact,
    # ~3× on the heavy stages). Skip the pool overhead on small frames.
    workers = resolve_workers(None) if (h * w) >= 100_000 else 1
    result = image.astype(np.float32, copy=True)
    dark_frame_applied = False
    flat_field_applied = False
    banding_corrected = False
    row_mag_total: float | None = None
    col_mag_total: float | None = None

    # [a] Dark frame subtraction — removes per-pixel offset FPN
    if dark_frame is not None and config.dark_frame_subtraction:
        if dark_frame.shape == result.shape:
            result = np.clip(result - dark_frame.astype(np.float32), 0.0, 1.0)
            dark_frame_applied = True

    ksize = config.adaptive_window_size
    per_channel_defects = [0] * c
    any_defect = np.zeros((h, w), dtype=bool)

    # [b] Replace known defects from calibration map first so they don't
    #     bias the adaptive median in step [c].
    if defect_mask is not None and defect_mask.shape == result.shape:
        for ch in range(c):
            ch_mask = defect_mask[:, :, ch]
            if ch_mask.any():
                med = cv2.medianBlur(np.clip(result[:, :, ch], 0.0, 1.0), ksize)
                result[:, :, ch] = np.where(ch_mask, med, result[:, :, ch])
                per_channel_defects[ch] += int(ch_mask.sum())
                any_defect |= ch_mask

    # [c] Adaptive MAD-relative detection per channel — locally adaptive
    #     threshold suppresses random hot/dead pixels without flagging
    #     legitimate scene detail.
    if config.adaptive_detection:
        hot_k = float(config.hot_threshold)
        dead_k = float(config.dead_threshold)
        dark_level = float(config.dark_level)
        min_mad = float(config.min_mad)

        # [C_SND_DEC_01] The scale (MAD) is estimated in FLOAT, not uint8. The old
        # `medianBlur(mad_u8)` quantised small abs-deviations to ~0 → they hit the
        # min_mad floor → almost every pixel read as a huge deviation (measured:
        # 12.5% of a *clean* frame flagged, precision 0.01). A separable float box
        # mean-absolute-deviation (cv2.blur) avoids the quantisation, is cheaper than
        # a second median, and approximates MAD via meanAD×0.845 (for Gaussian noise
        # MAD=0.6745σ, meanAD=0.7979σ → MAD≈0.845·meanAD), so hot/dead_threshold keep
        # their "number of MADs" meaning. local_med stays a uint8 median — it is the
        # baseline + the defect replacement value, where ±1/255 quantisation is
        # harmless. See benchmark tests/benchmark_mad_alternatives.py.
        MEANAD_TO_MAD = 0.845
        for ch in range(c):
            channel = np.clip(result[:, :, ch], 0.0, 1.0)
            local_med = cv2.medianBlur((channel * 255.0).astype(np.uint8), ksize).astype(np.float32) / 255.0
            abs_dev = np.abs(channel - local_med)
            local_mad = np.maximum(cv2.blur(abs_dev, (ksize, ksize)) * MEANAD_TO_MAD, min_mad)
            deviation = abs_dev / local_mad

            hot_mask = (deviation > hot_k) & (channel > local_med)
            dead_mask = (deviation > dead_k) & (channel < local_med) & (channel < dark_level)
            defect = hot_mask | dead_mask

            if defect.any():
                result[:, :, ch] = np.where(defect, local_med, result[:, :, ch])
                per_channel_defects[ch] += int(defect.sum())
                any_defect |= defect

    # [d] Flat-field normalization — removes per-pixel gain FPN + vignette
    if flat_field is not None and config.flat_field_correction:
        if flat_field.shape == result.shape:
            safe_flat = np.maximum(flat_field.astype(np.float32), 1e-6)
            result = np.clip(result / safe_flat, 0.0, 1.0)
            flat_field_applied = True

    # [e] Row/column banding correction — removes readout stripe noise.
    #     Critical for closed-lens / low-light: CMOS sensors always exhibit
    #     row or column FPN that single-pixel median cannot remove.
    if config.banding_correction:
        def _deband(ch: int):
            return _debande_channel(
                result[:, :, ch],
                config.min_banding_threshold,
                config.max_banding_correction,
            )

        row_mags: list[float] = []
        col_mags: list[float] = []
        # guard=False: debanding is pure np.median (GIL-releasing, no internal threads),
        # so channel-splitting without pinning cv2 gives ~3× (measured 31→11 ms).
        for ch, (corrected, rmag, cmag) in enumerate(parallel_channels(_deband, c, workers=workers, guard=False)):
            result[:, :, ch] = corrected
            row_mags.append(rmag)
            col_mags.append(cmag)
        result = np.clip(result, 0.0, 1.0)
        banding_corrected = True
        row_mag_total = float(np.mean(row_mags)) if row_mags else 0.0
        col_mag_total = float(np.mean(col_mags)) if col_mags else 0.0

    defects_found = int(any_defect.sum())
    elapsed = time.perf_counter() - start

    noise_result = NoiseDetectionResult(
        image=np.clip(result, 0.0, 1.0),
        defects_found=defects_found,
        defects_corrected=defects_found,
        per_channel_defects=tuple(per_channel_defects),
        dark_frame_applied=dark_frame_applied,
        flat_field_applied=flat_field_applied,
        banding_corrected=banding_corrected,
        row_banding_magnitude=row_mag_total,
        col_banding_magnitude=col_mag_total,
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
