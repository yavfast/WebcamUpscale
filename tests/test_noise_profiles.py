"""[CF-04] Calibration profile persistence coverage.

Round-trips CalibrationProfile through save_profile/load_profile, exercises
list_profiles/delete_profile and get_calibration_arrays, and verifies the
PROFILE_CORRUPTED error path. Everything uses tmp_path so the real
~/.local/share noise_profiles store is never touched.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from webcam_upscale.exceptions import WebcamUpscaleError
from webcam_upscale.models import (
    CalibrationProfile,
    CameraIdentity,
    CameraIdSource,
    DarkFrameData,
    DefectMap,
    DefectType,
    FlatFieldData,
    NoiseCorrectionMethod,
)
from webcam_upscale.noise_profiles import (
    delete_profile,
    get_calibration_arrays,
    list_profiles,
    load_profile,
    save_profile,
)
from webcam_upscale.utils import utc_now_iso


CAMERA_ID = "test-cam-abc123"


def _defect_map(shape=(8, 8, 3), defect_type: DefectType | None = DefectType.HOT, source=None) -> DefectMap:
    mask = np.zeros(shape, dtype=bool)
    # Plant a couple of defects so counts are non-trivial.
    mask[1, 1, 0] = True
    mask[4, 5, 1] = True
    count = int(mask.sum())
    return DefectMap(
        mask=mask,
        defect_count=count,
        per_channel_count=tuple(int(mask[:, :, c].sum()) for c in range(shape[2])),
        defect_types={defect_type: count} if defect_type is not None else {},
        source_method=source,
        created=utc_now_iso(),
    )


def _identity() -> CameraIdentity:
    return CameraIdentity(
        camera_id=CAMERA_ID,
        id_source=CameraIdSource.FINGERPRINT,
        camera_name="Test Camera",
        resolution=(8, 8),
    )


def _profile() -> CalibrationProfile:
    now = utc_now_iso()
    dark_arr = np.full((8, 8, 3), 0.02, dtype=np.float32)
    flat_arr = np.full((8, 8, 3), 1.0, dtype=np.float32)
    hot = _defect_map(source=NoiseCorrectionMethod.DARK_FRAME)
    gain = _defect_map(defect_type=None, source=NoiseCorrectionMethod.FLAT_FIELD)
    profile = CalibrationProfile(
        camera_id=_identity(),
        dark_frame=DarkFrameData(
            dark_frame=dark_arr,
            frame_count=16,
            hot_pixels=hot,
            mean_dark_level=float(dark_arr.mean()),
            max_dark_level=float(dark_arr.max()),
            calibrated_at=now,
        ),
        flat_field=FlatFieldData(
            flat_field=flat_arr,
            frame_count=16,
            gain_defects=gain,
            coefficient_of_variation=0.0,
            calibrated_at=now,
        ),
        created=now,
        updated=now,
        version=1,
    )
    return profile


def test_save_load_round_trip(tmp_path: Path):
    profile = _profile()
    saved_dir = save_profile(profile, str(tmp_path))
    assert Path(saved_dir).is_dir()
    assert (Path(saved_dir) / "profile.json").exists()

    loaded = load_profile(CAMERA_ID, str(tmp_path))
    assert loaded is not None
    assert loaded.camera_id.camera_id == CAMERA_ID
    assert loaded.camera_id.camera_name == "Test Camera"

    assert loaded.dark_frame is not None
    assert profile.dark_frame is not None
    assert loaded.dark_frame.dark_frame.shape == (8, 8, 3)
    np.testing.assert_allclose(loaded.dark_frame.dark_frame, profile.dark_frame.dark_frame)

    assert loaded.flat_field is not None
    assert loaded.flat_field.flat_field.shape == (8, 8, 3)

    # Combined defects are rebuilt on load from all defect sources.
    assert loaded.combined_defects is not None
    assert loaded.combined_defects.mask.shape == (8, 8, 3)
    assert loaded.combined_defects.defect_count > 0


def test_load_missing_returns_none(tmp_path: Path):
    assert load_profile("no-such-cam", str(tmp_path)) is None


def test_list_and_delete_profile(tmp_path: Path):
    save_profile(_profile(), str(tmp_path))

    listed = list_profiles(str(tmp_path))
    ids = [entry["camera_id"] for entry in listed]
    assert CAMERA_ID in ids
    entry = next(e for e in listed if e["camera_id"] == CAMERA_ID)
    assert entry["has_dark"] is True
    assert entry["has_flat"] is True

    assert delete_profile(CAMERA_ID, str(tmp_path)) is True
    assert load_profile(CAMERA_ID, str(tmp_path)) is None
    assert CAMERA_ID not in [e["camera_id"] for e in list_profiles(str(tmp_path))]

    # Deleting again returns False (nothing to remove).
    assert delete_profile(CAMERA_ID, str(tmp_path)) is False


def test_get_calibration_arrays_for_saved_profile(tmp_path: Path):
    save_profile(_profile(), str(tmp_path))
    dark, mask, flat = get_calibration_arrays(CAMERA_ID, str(tmp_path))
    assert dark is not None and dark.shape == (8, 8, 3)
    assert mask is not None and mask.shape == (8, 8, 3) and mask.dtype == bool
    assert flat is not None and flat.shape == (8, 8, 3)


def test_get_calibration_arrays_absent_profile(tmp_path: Path):
    dark, mask, flat = get_calibration_arrays("no-such-cam", str(tmp_path))
    assert dark is None and mask is None and flat is None


def test_load_corrupted_metadata_raises(tmp_path: Path):
    # Create the profile directory with a garbage/truncated profile.json.
    prof_dir = tmp_path / CAMERA_ID
    prof_dir.mkdir(parents=True)
    (prof_dir / "profile.json").write_text("{ this is not valid json")

    with pytest.raises(WebcamUpscaleError) as exc:
        load_profile(CAMERA_ID, str(tmp_path))
    assert exc.value.code == "PROFILE_CORRUPTED"

    # The list path degrades gracefully (skips the unreadable profile) rather than raising.
    assert list_profiles(str(tmp_path)) == []
