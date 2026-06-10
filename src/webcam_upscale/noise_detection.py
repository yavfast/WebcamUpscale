"""[SP_SND_02] Sensor noise detection, correction, and calibration.

Camera identification, adaptive hot/dead pixel detection, dark frame
subtraction, flat-field normalization, banding correction, and temporal
noise profiling.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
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
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Row/column median offset removal for a single channel.

    Returns (corrected_channel, row_correction, col_correction) — the 1-D
    correction vectors are returned (not just their magnitudes) so a stream-side
    cache ([C_PO_03_01_10]) can re-apply them on throttled frames without paying
    the four full-frame `np.median` reductions.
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

    return corrected, row_correction, col_correction


def _median_at(
    channel: np.ndarray,
    ys: np.ndarray,
    xs: np.ndarray,
    ksize: int,
    *,
    quantize_u8: bool,
) -> np.ndarray:
    """[C_PO_03_01_10] Median of the k×k neighborhood at selected pixels only.

    Selective replacement for sparse defect coordinates: O(k²·n) gathers for n
    pixels instead of a full-frame median filter O(k²·H·W). Matches the
    corresponding `cv2.medianBlur` value at those pixels exactly: clamped
    indices == BORDER_REPLICATE, odd k² sample count → `np.median` picks the
    same element, and `quantize_u8=True` reproduces the uint8-domain median
    (same `(x*255).astype(uint8)` truncation) used by the adaptive detector.
    """
    h, w = channel.shape
    r = ksize // 2
    offs = np.arange(-r, r + 1)
    yy = np.clip(ys[None, :] + offs[:, None], 0, h - 1)  # (k, n)
    xx = np.clip(xs[None, :] + offs[:, None], 0, w - 1)  # (k, n)
    win = channel[yy[:, None, :], xx[None, :, :]].reshape(ksize * ksize, -1)
    win = np.clip(win, 0.0, 1.0)
    if quantize_u8:
        win_u8 = (win * 255.0).astype(np.uint8)
        return (np.median(win_u8, axis=0) / 255.0).astype(np.float32)
    return np.median(win, axis=0).astype(np.float32)


class AdaptiveDefectState:
    """[C_PO_03_01_10] Stream-side cache of adaptive-detection byproducts between
    refresh frames.

    Sensor defects and banding offsets are temporally stable for a static scene,
    so the stream reruns full detection only every `adaptive_detection_interval`
    (resp. `banding_refresh_interval`) frames; in between, defect pixels are
    re-replaced selectively at the cached coordinates and the cached banding
    vectors are re-applied. Invalidation: frame-shape change or an external
    scene-change signal ([C_PO_DEC_05] option B). Batch/one-shot callers simply
    pass no state and keep per-call full detection.
    """

    def __init__(self) -> None:
        self.frame_index = 0
        self.shape: tuple[int, int, int] | None = None
        # Per-channel (ys, xs) defect coordinates from the last full detection.
        self.defect_coords: list[tuple[np.ndarray, np.ndarray]] | None = None
        # Per-channel (row_correction, col_correction) from the last banding pass.
        self.banding: list[tuple[np.ndarray, np.ndarray]] | None = None
        self.noise_sigma: float | None = None
        # [PL_PO Phase 6d] Cached (H, W, C) additive form of `banding` (row+col vectors
        # tiled once per refresh) for single-subtract application on a GPU/ops backend.
        # `banding_generation` is increment-only (never reset) so a consumer caching the
        # uploaded matrix by generation can never alias a stale copy after invalidate().
        self.banding_matrix: np.ndarray | None = None
        self.banding_generation: int = 0

    def invalidate(self) -> None:
        self.frame_index = 0
        self.shape = None
        self.defect_coords = None
        self.banding = None
        self.noise_sigma = None
        self.banding_matrix = None


@dataclass(frozen=True)
class DeferredNoiseOps:
    """[PL_PO Phase 6d] Full-frame noise corrections handed to the caller's ops
    backend instead of being applied here: divide by `flat_field` (clip), subtract
    `banding_matrix`, then the noise stage's final clip. Produced only by
    `detect_and_correct_noise(..., defer_full_frame=True)` on throttled frames —
    `NoiseDetectionResult.image` is NOT fully corrected until these are applied.
    """

    flat_field: np.ndarray | None
    banding_matrix: np.ndarray | None
    banding_generation: int


def detect_and_correct_noise(
    image: np.ndarray,
    config: NoiseDetectionConfig,
    dark_frame: np.ndarray | None = None,
    defect_mask: np.ndarray | None = None,
    flat_field: np.ndarray | None = None,
    *,
    state: AdaptiveDefectState | None = None,
    defer_full_frame: bool = False,
) -> tuple[NoiseDetectionResult, DeferredNoiseOps | None]:
    """[SP_SND_02_02] Sensor noise compensation pipeline.

    Order per spec: dark_frame → known-defect replacement → adaptive MAD
    hot/dead detection → flat_field → row/col banding correction. Fully
    vectorized; ~12 ms for 640x480 with all stages.

    [PL_PO Phase 6d] `defer_full_frame=True` (requires `state`): on throttled
    frames, the full-frame flat-divide and cached-banding-subtract are NOT applied
    here — they come back as `DeferredNoiseOps` for the caller's ops backend (GPU
    resident zone), together with the stage's final clip. Refresh frames (banding
    vectors recomputed) still run fully on CPU because the medians must measure
    the flat-corrected frame. The applied/corrected flags in the result describe
    the complete chain (CPU prelude + deferred ops).
    """
    start = time.perf_counter()
    h, w, c = image.shape
    # [SP_PO_02_03] The MAD detector (2 median filters/channel) and debanding (2 full
    # medians/channel) are independent per RGB channel → run them concurrently (bit-exact,
    # ~3× on the heavy stages). Skip the pool overhead on small frames.
    workers = resolve_workers(None) if (h * w) >= 100_000 else 1
    # Working buffer: the copy is the function's mutation sandbox — callers may
    # reuse their input across calls (e.g. repeated detection on the same frame),
    # so in-place mutation of `image` is not part of the contract.
    result = image.astype(np.float32, copy=True)
    dark_frame_applied = False
    flat_field_applied = False
    banding_corrected = False
    row_mag_total: float | None = None
    col_mag_total: float | None = None
    noise_sigma: float | None = None

    # [C_PO_03_01_10] Throttle bookkeeping — a shape change invalidates every cache.
    if state is not None and state.shape != (h, w, c):
        state.invalidate()
        state.shape = (h, w, c)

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
    #     [C_PO_03_01_10] The replacement value is only needed AT the defect
    #     coordinates — a full-frame float medianBlur to read a handful of pixels
    #     was pure waste (in batch mode too). _median_at(quantize_u8=False)
    #     reproduces the float medianBlur value exactly (clamped border, odd k²).
    if defect_mask is not None and defect_mask.shape == result.shape:
        for ch in range(c):
            ch_mask = defect_mask[:, :, ch]
            if ch_mask.any():
                ys, xs = np.nonzero(ch_mask)
                result[ys, xs, ch] = _median_at(
                    result[:, :, ch], ys, xs, ksize, quantize_u8=False
                )
                per_channel_defects[ch] += int(ys.size)
                any_defect |= ch_mask

    # [c] Adaptive MAD-relative detection per channel — locally adaptive
    #     threshold suppresses random hot/dead pixels without flagging
    #     legitimate scene detail.
    if config.adaptive_detection:
        # [C_PO_03_01_10] Stream throttle: defects are static per camera, so with a
        # `state` the full detection (2 filter passes/channel) runs only every
        # `adaptive_detection_interval` frames; in between, only the cached defect
        # coordinates are re-replaced via the selective median (~O(defects), not O(H·W)).
        interval = int(config.adaptive_detection_interval)
        cached_coords = state.defect_coords if state is not None else None
        detect_now = (
            state is None
            or cached_coords is None
            or interval <= 1
            or state.frame_index % interval == 0
        )
        if detect_now:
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
            coords: list[tuple[np.ndarray, np.ndarray]] = []
            sigma_acc = 0.0
            for ch in range(c):
                channel = np.clip(result[:, :, ch], 0.0, 1.0)
                local_med = cv2.medianBlur((channel * 255.0).astype(np.uint8), ksize).astype(np.float32) / 255.0
                abs_dev = np.abs(channel - local_med)
                local_mad = np.maximum(cv2.blur(abs_dev, (ksize, ksize)) * MEANAD_TO_MAD, min_mad)
                # [C_PO_03_01_11] Free byproduct: the mean local scale ≈ the frame's
                # noise sigma — exported for StreamSceneState.
                sigma_acc += float(local_mad.mean())
                deviation = abs_dev / local_mad

                hot_mask = (deviation > hot_k) & (channel > local_med)
                dead_mask = (deviation > dead_k) & (channel < local_med) & (channel < dark_level)
                defect = hot_mask | dead_mask

                ys, xs = np.nonzero(defect)
                coords.append((ys, xs))
                if ys.size:
                    result[ys, xs, ch] = local_med[ys, xs]
                    per_channel_defects[ch] += int(ys.size)
                    any_defect |= defect
            noise_sigma = sigma_acc / c
            if state is not None:
                state.defect_coords = coords
                state.noise_sigma = noise_sigma
        else:
            assert cached_coords is not None and state is not None
            for ch, (ys, xs) in enumerate(cached_coords):
                if ys.size:
                    result[ys, xs, ch] = _median_at(
                        result[:, :, ch], ys, xs, ksize, quantize_u8=True
                    )
                    per_channel_defects[ch] += int(ys.size)
                    any_defect[ys, xs] = True
            noise_sigma = state.noise_sigma

    # [C_PO_03_01_10] Banding refresh schedule — needed before [d]: a refresh frame
    # must measure its medians on the flat-corrected frame, so flat-field cannot be
    # deferred to the caller's ops backend on that frame.
    refresh = int(config.banding_refresh_interval)
    cached_banding = state.banding if state is not None else None
    banding_compute_now = config.banding_correction and (
        state is None
        or cached_banding is None
        or refresh <= 1
        or state.frame_index % refresh == 0
    )
    defer = defer_full_frame and state is not None and not banding_compute_now
    deferred_flat: np.ndarray | None = None
    deferred_banding: np.ndarray | None = None

    # [d] Flat-field normalization — removes per-pixel gain FPN + vignette
    if flat_field is not None and config.flat_field_correction:
        if flat_field.shape == result.shape:
            if defer:
                # [PL_PO Phase 6d] Caller divides (and clips) on its ops backend.
                deferred_flat = flat_field
            else:
                safe_flat = np.maximum(flat_field.astype(np.float32), 1e-6)
                result = np.clip(result / safe_flat, 0.0, 1.0)
            flat_field_applied = True

    # [e] Row/column banding correction — removes readout stripe noise.
    #     Critical for closed-lens / low-light: CMOS sensors always exhibit
    #     row or column FPN that single-pixel median cannot remove.
    if config.banding_correction:
        # [C_PO_03_01_10] Banding offsets drift slowly (readout FPN): with a `state`,
        # the four full-frame np.median reductions per channel run only every
        # `banding_refresh_interval` frames; in between the cached 1-D correction
        # vectors are re-applied (two broadcast subtractions per channel).
        compute_now = banding_compute_now
        row_mags: list[float] = []
        col_mags: list[float] = []
        if compute_now:
            def _deband(ch: int):
                return _debande_channel(
                    result[:, :, ch],
                    config.min_banding_threshold,
                    config.max_banding_correction,
                )

            # guard=False: debanding is pure np.median (GIL-releasing, no internal threads),
            # so channel-splitting without pinning cv2 gives ~3× (measured 31→11 ms).
            corrections: list[tuple[np.ndarray, np.ndarray]] = []
            for ch, (corrected, row_corr, col_corr) in enumerate(
                parallel_channels(_deband, c, workers=workers, guard=False)
            ):
                result[:, :, ch] = corrected
                corrections.append((row_corr, col_corr))
                row_mags.append(float(np.mean(np.abs(row_corr))))
                col_mags.append(float(np.mean(np.abs(col_corr))))
            if state is not None:
                state.banding = corrections
                state.banding_matrix = None  # stale tiled form; rebuilt lazily
        else:
            assert cached_banding is not None
            if defer:
                # [PL_PO Phase 6d] Tile the cached vectors into a single additive
                # (H, W, C) matrix once per refresh; the caller applies it as ONE
                # subtract on its ops backend instead of 2·C broadcast ops here.
                assert state is not None
                if state.banding_matrix is None:
                    state.banding_matrix = np.stack(
                        [rc[:, np.newaxis] + cc[np.newaxis, :] for rc, cc in cached_banding],
                        axis=-1,
                    ).astype(np.float32)
                    state.banding_generation += 1
                deferred_banding = state.banding_matrix
                for row_corr, col_corr in cached_banding:
                    row_mags.append(float(np.mean(np.abs(row_corr))))
                    col_mags.append(float(np.mean(np.abs(col_corr))))
            else:
                for ch, (row_corr, col_corr) in enumerate(cached_banding):
                    chan = result[:, :, ch]
                    chan -= row_corr[:, np.newaxis]
                    chan -= col_corr[np.newaxis, :]
                    row_mags.append(float(np.mean(np.abs(row_corr))))
                    col_mags.append(float(np.mean(np.abs(col_corr))))
        banding_corrected = True  # final in-place clip below covers the banding deltas
        row_mag_total = float(np.mean(row_mags)) if row_mags else 0.0
        col_mag_total = float(np.mean(col_mags)) if col_mags else 0.0

    defects_found = int(any_defect.sum())
    if state is not None:
        state.frame_index += 1
    elapsed = time.perf_counter() - start

    deferred: DeferredNoiseOps | None = None
    if deferred_flat is not None or deferred_banding is not None:
        deferred = DeferredNoiseOps(
            flat_field=deferred_flat,
            banding_matrix=deferred_banding,
            banding_generation=state.banding_generation if state is not None else 0,
        )
        # The stage's final clip moves to the caller, AFTER the deferred ops —
        # everything CPU-side is already in [0,1] (dark-subtract clips itself;
        # replacements write medians of clipped windows).
    else:
        # [C_PO_03_01_09] Clip in place — `result` is the function's own working
        # buffer; the model validator no longer pays the astype copy for float32 input.
        np.clip(result, 0.0, 1.0, out=result)
    noise_result = NoiseDetectionResult(
        image=result,
        defects_found=defects_found,
        defects_corrected=defects_found,
        per_channel_defects=tuple(per_channel_defects),
        dark_frame_applied=dark_frame_applied,
        flat_field_applied=flat_field_applied,
        banding_corrected=banding_corrected,
        row_banding_magnitude=row_mag_total,
        col_banding_magnitude=col_mag_total,
        noise_sigma=noise_sigma,
        processing_time_sec=elapsed,
    )

    return noise_result, deferred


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
