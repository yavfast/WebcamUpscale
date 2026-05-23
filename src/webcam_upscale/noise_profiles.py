"""[SP_SND_02_06..02_11] Calibration profile persistence.

Load, save, list, delete noise calibration profiles. Export defect lists
in .badpixels (dcraw-compatible) and CSV formats. Compute defect statistics.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .exceptions import WebcamUpscaleError
from .models import (
    CalibrationProfile,
    CameraIdentity,
    CameraIdSource,
    DefectMap,
    DefectStatistics,
    DefectType,
    DarkFrameData,
    FlatFieldData,
    NoiseCorrectionMethod,
    TemporalNoiseProfile,
)
from .utils import utc_now_iso

logger = logging.getLogger(__name__)


def _default_profile_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
    return Path(xdg) / "webcam_upscale" / "noise_profiles"


def _profile_dir(profile_path: str | None, camera_id: str) -> Path:
    root = Path(profile_path) if profile_path else _default_profile_dir()
    return root / camera_id


def _profiles_root(profile_path: str | None) -> Path:
    return Path(profile_path) if profile_path else _default_profile_dir()


def _make_defect_map(mask: np.ndarray, source: NoiseCorrectionMethod | None, defect_type: DefectType | None) -> DefectMap:
    c = mask.shape[2]
    count = int(np.sum(mask))
    types: dict[DefectType, int] = {}
    if defect_type is not None:
        types[defect_type] = count
    return DefectMap(
        mask=mask,
        defect_count=count,
        per_channel_count=tuple(int(np.sum(mask[:, :, ch])) for ch in range(c)),
        defect_types=types,
        source_method=source,
        created=utc_now_iso(),
    )


def _union_defect_maps(*maps: DefectMap | None) -> DefectMap | None:
    """OR-merge multiple defect maps into a combined map."""
    valid = [m for m in maps if m is not None]
    if not valid:
        return None
    combined = valid[0].mask.copy()
    for m in valid[1:]:
        if m.mask.shape == combined.shape:
            combined |= m.mask
    return _make_defect_map(combined, None, None)


# ---------------------------------------------------------------------------
# [SP_SND_02_06] Load profile
# ---------------------------------------------------------------------------

def load_profile(camera_id: str, profile_path: str | None = None) -> CalibrationProfile | None:
    """Load calibration profile from filesystem. Returns None if not found."""
    d = _profile_dir(profile_path, camera_id)
    meta_path = d / "profile.json"

    if not meta_path.exists():
        return None

    try:
        with open(meta_path) as f:
            meta = json.load(f)
    except (json.JSONDecodeError, OSError) as exc:
        raise WebcamUpscaleError("PROFILE_CORRUPTED", f"Cannot read profile metadata: {exc}") from exc

    # Reconstruct CameraIdentity from metadata
    cam_meta = meta.get("camera", {})
    identity = CameraIdentity(
        camera_id=cam_meta.get("camera_id", camera_id),
        id_source=CameraIdSource(cam_meta.get("id_source", "FINGERPRINT")),
        serial_number=cam_meta.get("serial_number"),
        vendor_id=cam_meta.get("vendor_id"),
        product_id=cam_meta.get("product_id"),
        bus_path=cam_meta.get("bus_path"),
        camera_name=cam_meta.get("camera_name", "unknown"),
        resolution=tuple(cam_meta.get("resolution", (0, 0))),
    )

    profile = CalibrationProfile(
        camera_id=identity,
        created=meta.get("created", utc_now_iso()),
        updated=meta.get("updated", utc_now_iso()),
        version=meta.get("version", 1),
    )

    # Load optional numpy arrays
    if (d / "dark_frame.npy").exists():
        dark_arr = np.load(d / "dark_frame.npy")
        dark_meta = meta.get("dark_frame", {})
        hot_path = d / "dark_hot_pixels.npy"
        hot_mask = np.load(hot_path) if hot_path.exists() else (dark_arr > 0.03)
        profile.dark_frame = DarkFrameData(
            dark_frame=dark_arr,
            frame_count=dark_meta.get("frame_count", 16),
            hot_pixels=_make_defect_map(hot_mask, NoiseCorrectionMethod.DARK_FRAME, DefectType.HOT),
            mean_dark_level=dark_meta.get("mean_dark_level", float(dark_arr.mean())),
            max_dark_level=dark_meta.get("max_dark_level", float(dark_arr.max())),
            exposure_info=dark_meta.get("exposure_info"),
            calibrated_at=dark_meta.get("calibrated_at", profile.created),
        )

    if (d / "flat_field.npy").exists():
        flat_arr = np.load(d / "flat_field.npy")
        flat_meta = meta.get("flat_field", {})
        gain_path = d / "flat_gain_defects.npy"
        gain_mask = np.load(gain_path) if gain_path.exists() else (np.abs(flat_arr - 1.0) > 0.15)
        profile.flat_field = FlatFieldData(
            flat_field=flat_arr,
            frame_count=flat_meta.get("frame_count", 16),
            gain_defects=_make_defect_map(gain_mask, NoiseCorrectionMethod.FLAT_FIELD, None),
            coefficient_of_variation=flat_meta.get("coefficient_of_variation", 0.0),
            calibrated_at=flat_meta.get("calibrated_at", profile.created),
        )

    if (d / "temporal_profile.npy").exists():
        var_arr = np.load(d / "temporal_profile.npy")
        temp_meta = meta.get("temporal_profile", {})
        stuck_path = d / "stuck_pixels.npy"
        rts_path = d / "rts_pixels.npy"
        stuck_mask = np.load(stuck_path) if stuck_path.exists() else np.zeros_like(var_arr, dtype=bool)
        rts_mask = np.load(rts_path) if rts_path.exists() else np.zeros_like(var_arr, dtype=bool)
        profile.temporal_profile = TemporalNoiseProfile(
            variance_map=var_arr,
            frame_count=temp_meta.get("frame_count", 8),
            stuck_pixels=_make_defect_map(stuck_mask, NoiseCorrectionMethod.TEMPORAL_PROFILE, DefectType.STUCK),
            rts_pixels=_make_defect_map(rts_mask, NoiseCorrectionMethod.TEMPORAL_PROFILE, DefectType.RTS),
            mean_variance=temp_meta.get("mean_variance", float(np.mean(var_arr))),
            last_updated=temp_meta.get("last_updated", profile.updated),
        )

    if (d / "adaptive_map.npy").exists():
        adaptive_arr = np.load(d / "adaptive_map.npy")
        profile.adaptive_map = _make_defect_map(adaptive_arr, NoiseCorrectionMethod.ADAPTIVE_DEFECT, DefectType.HOT)

    # Rebuild combined defects from all sources
    sources: list[DefectMap | None] = []
    if profile.dark_frame:
        sources.append(profile.dark_frame.hot_pixels)
    if profile.flat_field:
        sources.append(profile.flat_field.gain_defects)
    if profile.temporal_profile:
        sources.append(profile.temporal_profile.stuck_pixels)
        sources.append(profile.temporal_profile.rts_pixels)
    sources.append(profile.adaptive_map)
    profile.combined_defects = _union_defect_maps(*sources)

    return profile


# ---------------------------------------------------------------------------
# [SP_SND_02_07] Save profile
# ---------------------------------------------------------------------------

def save_profile(profile: CalibrationProfile, profile_path: str | None = None) -> str:
    """Save calibration profile to filesystem. Returns saved directory path."""
    d = _profile_dir(profile_path, profile.camera_id.camera_id)
    d.mkdir(parents=True, exist_ok=True)

    # Build metadata
    cam = profile.camera_id
    meta: dict[str, Any] = {
        "camera": {
            "camera_id": cam.camera_id,
            "id_source": cam.id_source.value,
            "serial_number": cam.serial_number,
            "vendor_id": cam.vendor_id,
            "product_id": cam.product_id,
            "bus_path": cam.bus_path,
            "camera_name": cam.camera_name,
            "resolution": list(cam.resolution),
        },
        "created": profile.created,
        "updated": utc_now_iso(),
        "version": profile.version + 1,
    }

    # Save dark frame
    if profile.dark_frame is not None:
        np.save(d / "dark_frame.npy", profile.dark_frame.dark_frame)
        np.save(d / "dark_hot_pixels.npy", profile.dark_frame.hot_pixels.mask)
        meta["dark_frame"] = {
            "frame_count": profile.dark_frame.frame_count,
            "mean_dark_level": profile.dark_frame.mean_dark_level,
            "max_dark_level": profile.dark_frame.max_dark_level,
            "exposure_info": profile.dark_frame.exposure_info,
            "calibrated_at": profile.dark_frame.calibrated_at,
            "hot_pixels_found": profile.dark_frame.hot_pixels.defect_count,
        }

    # Save flat field
    if profile.flat_field is not None:
        np.save(d / "flat_field.npy", profile.flat_field.flat_field)
        np.save(d / "flat_gain_defects.npy", profile.flat_field.gain_defects.mask)
        meta["flat_field"] = {
            "frame_count": profile.flat_field.frame_count,
            "coefficient_of_variation": profile.flat_field.coefficient_of_variation,
            "calibrated_at": profile.flat_field.calibrated_at,
            "gain_defects_found": profile.flat_field.gain_defects.defect_count,
        }

    # Save temporal profile
    if profile.temporal_profile is not None:
        np.save(d / "temporal_profile.npy", profile.temporal_profile.variance_map)
        np.save(d / "stuck_pixels.npy", profile.temporal_profile.stuck_pixels.mask)
        np.save(d / "rts_pixels.npy", profile.temporal_profile.rts_pixels.mask)
        meta["temporal_profile"] = {
            "frame_count": profile.temporal_profile.frame_count,
            "mean_variance": profile.temporal_profile.mean_variance,
            "last_updated": profile.temporal_profile.last_updated,
            "stuck_count": profile.temporal_profile.stuck_pixels.defect_count,
            "rts_count": profile.temporal_profile.rts_pixels.defect_count,
        }

    # Save adaptive map
    if profile.adaptive_map is not None:
        np.save(d / "adaptive_map.npy", profile.adaptive_map.mask)

    # Save combined defects and .badpixels export
    if profile.combined_defects is not None:
        np.save(d / "defect_map.npy", profile.combined_defects.mask)
        badpixels = export_defect_list(profile.combined_defects, "BADPIXELS")
        (d / "defect_list.badpixels").write_text(badpixels)

    # Write metadata
    with open(d / "profile.json", "w") as f:
        json.dump(meta, f, indent=2)

    # Update index
    _update_index(profile_path, profile.camera_id)

    return str(d)


def _update_index(profile_path: str | None, identity: CameraIdentity) -> None:
    root = _profiles_root(profile_path)
    index_path = root / "index.json"
    index: dict[str, Any] = {}
    if index_path.exists():
        try:
            with open(index_path) as f:
                index = json.load(f)
        except (json.JSONDecodeError, OSError):
            index = {}

    index[identity.camera_id] = {
        "camera_name": identity.camera_name,
        "updated": utc_now_iso(),
    }
    root.mkdir(parents=True, exist_ok=True)
    with open(index_path, "w") as f:
        json.dump(index, f, indent=2)


# ---------------------------------------------------------------------------
# [SP_SND_02_08] List profiles
# ---------------------------------------------------------------------------

def list_profiles(profile_path: str | None = None) -> list[dict[str, Any]]:
    """List all saved calibration profiles with summary info."""
    root = _profiles_root(profile_path)
    if not root.exists():
        return []

    result: list[dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        meta_path = child / "profile.json"
        if not meta_path.exists():
            continue
        try:
            with open(meta_path) as f:
                meta = json.load(f)
            cam = meta.get("camera", {})
            result.append({
                "camera_id": cam.get("camera_id", child.name),
                "camera_name": cam.get("camera_name", "unknown"),
                "created": meta.get("created", ""),
                "updated": meta.get("updated", ""),
                "has_dark": (child / "dark_frame.npy").exists(),
                "has_flat": (child / "flat_field.npy").exists(),
                "has_temporal": (child / "temporal_profile.npy").exists(),
                "has_adaptive": (child / "adaptive_map.npy").exists(),
                "defect_count": meta.get("dark_frame", {}).get("hot_pixels_found", 0)
                    + meta.get("flat_field", {}).get("gain_defects_found", 0),
            })
        except (json.JSONDecodeError, OSError):
            continue

    return result


# ---------------------------------------------------------------------------
# [SP_SND_02_09] Delete profile
# ---------------------------------------------------------------------------

def delete_profile(camera_id: str, profile_path: str | None = None) -> bool:
    """Delete a calibration profile. Returns True if it existed."""
    d = _profile_dir(profile_path, camera_id)
    if not d.exists():
        return False

    shutil.rmtree(d)

    # Remove from index
    root = _profiles_root(profile_path)
    index_path = root / "index.json"
    if index_path.exists():
        try:
            with open(index_path) as f:
                index = json.load(f)
            index.pop(camera_id, None)
            with open(index_path, "w") as f:
                json.dump(index, f, indent=2)
        except (json.JSONDecodeError, OSError):
            pass

    return True


# ---------------------------------------------------------------------------
# [SP_SND_02_10] Export defect list
# ---------------------------------------------------------------------------

def export_defect_list(defect_map: DefectMap, fmt: str = "BADPIXELS") -> str:
    """Export defect map as .badpixels (dcraw-compatible) or CSV text."""
    mask = defect_map.mask
    c = mask.shape[2]
    ch_names = ["R", "G", "B"] if c == 3 else ["Y"]

    if fmt == "BADPIXELS":
        coords: set[tuple[int, int]] = set()
        for ch in range(c):
            ys, xs = np.where(mask[:, :, ch])
            for y, x in zip(ys, xs):
                coords.add((int(x), int(y)))
        lines = [f"{x} {y}" for x, y in sorted(coords)]
        return "\n".join(lines)

    # CSV
    lines = ["x,y,channel,type"]
    for ch in range(c):
        ys, xs = np.where(mask[:, :, ch])
        for y, x in zip(ys, xs):
            lines.append(f"{int(x)},{int(y)},{ch_names[ch]},defect")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# [SP_SND_02_11] Defect statistics
# ---------------------------------------------------------------------------

def get_dark_frame(camera_id: str, profile_path: str | None = None) -> tuple[np.ndarray | None, np.ndarray | None]:
    """Load dark frame and hot pixel mask from a saved profile.

    Returns (dark_frame, hot_mask) — either may be None.
    """
    profile = load_profile(camera_id, profile_path)
    if profile is None or profile.dark_frame is None:
        return None, None
    hot_mask = profile.dark_frame.hot_pixels.mask if profile.dark_frame.hot_pixels else None
    return profile.dark_frame.dark_frame, hot_mask


def get_calibration_arrays(
    camera_id: str,
    profile_path: str | None = None,
) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    """Load (dark_frame, combined_defect_mask, flat_field) from saved profile.

    Combined defect mask unions all defect sources. Any element may be None.
    """
    profile = load_profile(camera_id, profile_path)
    if profile is None:
        return None, None, None
    dark = profile.dark_frame.dark_frame if profile.dark_frame else None
    mask = profile.combined_defects.mask if profile.combined_defects else None
    flat = profile.flat_field.flat_field if profile.flat_field else None
    return dark, mask, flat


def get_defect_statistics(profile: CalibrationProfile) -> DefectStatistics:
    """Compute defect statistics from a calibration profile."""
    per_channel: dict[str, int] = {}
    per_type: dict[DefectType, int] = {}
    per_source: dict[NoiseCorrectionMethod, int] = {}
    total = 0

    def _accum(dmap: DefectMap | None) -> None:
        nonlocal total
        if dmap is None:
            return
        total += dmap.defect_count
        if dmap.source_method is not None:
            per_source[dmap.source_method] = per_source.get(dmap.source_method, 0) + dmap.defect_count
        for dt, cnt in dmap.defect_types.items():
            per_type[dt] = per_type.get(dt, 0) + cnt

    if profile.dark_frame:
        _accum(profile.dark_frame.hot_pixels)
    if profile.flat_field:
        _accum(profile.flat_field.gain_defects)
    if profile.temporal_profile:
        _accum(profile.temporal_profile.stuck_pixels)
        _accum(profile.temporal_profile.rts_pixels)
    _accum(profile.adaptive_map)

    # Per-channel from combined
    if profile.combined_defects is not None:
        c = profile.combined_defects.mask.shape[2]
        ch_names = ["R", "G", "B"] if c == 3 else ["Y"]
        for ch in range(c):
            per_channel[ch_names[ch]] = int(np.sum(profile.combined_defects.mask[:, :, ch]))
        total = profile.combined_defects.defect_count

    # Resolution for density
    w, h = profile.camera_id.resolution
    c_count = profile.combined_defects.mask.shape[2] if profile.combined_defects is not None else 3
    total_pixels = max(w * h * c_count, 1)
    density = total / total_pixels if total_pixels > 0 else 0.0

    # Profile age
    age_hours: float | None = None
    oldest_cal: str | None = None
    if profile.dark_frame:
        oldest_cal = profile.dark_frame.calibrated_at
    if profile.flat_field:
        cal_at = profile.flat_field.calibrated_at
        if oldest_cal is None or cal_at < oldest_cal:
            oldest_cal = cal_at
    if oldest_cal:
        try:
            cal_dt = datetime.fromisoformat(oldest_cal)
            age_hours = (datetime.now(timezone.utc) - cal_dt).total_seconds() / 3600.0
        except (ValueError, TypeError):
            pass

    return DefectStatistics(
        total_defects=total,
        per_channel=per_channel or {"R": 0, "G": 0, "B": 0},
        per_type=per_type,
        per_source=per_source,
        defect_density=min(density, 1.0),
        profile_age_hours=age_hours,
    )
