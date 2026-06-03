"""[C_CAM Phase 10] Parser for full V4L2 control enumeration (--list-ctrls-menus).

Verifies typed enumeration (int/menu/bool), menu item extraction, and the inactive flag —
the data the camera-settings UI renders from. Deterministic: parses a captured sample, no device.
"""

from __future__ import annotations

from webcam_upscale.capture import _parse_v4l2_ctrls_menus
from webcam_upscale.models import CameraControlInfo

SAMPLE = """\
User Controls

                     brightness 0x00980900 (int)    : min=-10 max=10 step=1 default=-3 value=-4
                       contrast 0x00980901 (int)    : min=0 max=20 step=1 default=10 value=3
        white_balance_automatic 0x0098090c (bool)   : default=1 value=1
                           gain 0x00980913 (int)    : min=32 max=48 step=1 default=34 value=34
           power_line_frequency 0x00980918 (menu)   : min=0 max=2 default=1 value=1
				0: Disabled
				1: 50 Hz
				2: 60 Hz
      white_balance_temperature 0x0098091a (int)    : min=2800 max=6500 step=1 default=6500 value=6500 flags=inactive

Camera Controls

                  auto_exposure 0x009a0901 (menu)   : min=0 max=3 default=3 value=3
				1: Manual Mode
				3: Aperture Priority Mode
         exposure_time_absolute 0x009a0902 (int)    : min=8 max=16384 step=1 default=512 value=2407 flags=inactive
        focus_automatic_continuous 0x009a090c (button) : flags=write-only
"""


def test_parses_all_typed_controls():
    c = _parse_v4l2_ctrls_menus(SAMPLE)
    # button control is skipped (not renderable)
    assert "focus_automatic_continuous" not in c
    assert set(c) == {
        "brightness", "contrast", "white_balance_automatic", "gain",
        "power_line_frequency", "white_balance_temperature",
        "auto_exposure", "exposure_time_absolute",
    }


def test_control_types():
    c = _parse_v4l2_ctrls_menus(SAMPLE)
    assert c["brightness"]["type"] == "int"
    assert c["white_balance_automatic"]["type"] == "bool"
    assert c["power_line_frequency"]["type"] == "menu"
    assert c["auto_exposure"]["type"] == "menu"


def test_bool_range_defaulted():
    c = _parse_v4l2_ctrls_menus(SAMPLE)
    b = c["white_balance_automatic"]
    assert (b["min"], b["max"]) == (0, 1)  # bool with no explicit min/max → 0..1
    assert b["value"] == 1


def test_menu_items_extracted():
    c = _parse_v4l2_ctrls_menus(SAMPLE)
    assert c["auto_exposure"]["menu"] == {1: "Manual Mode", 3: "Aperture Priority Mode"}
    assert c["power_line_frequency"]["menu"] == {0: "Disabled", 1: "50 Hz", 2: "60 Hz"}


def test_inactive_flag():
    c = _parse_v4l2_ctrls_menus(SAMPLE)
    assert c["exposure_time_absolute"]["active"] is False
    assert c["white_balance_temperature"]["active"] is False
    assert c["brightness"]["active"] is True


def test_values_in_range_and_modelable():
    """Parsed controls must build valid CameraControlInfo (value/default clamped in range)."""
    c = _parse_v4l2_ctrls_menus(SAMPLE)
    for name, e in c.items():
        info = CameraControlInfo(
            name=name, min_value=e["min"], max_value=e["max"], step=e["step"],
            default_value=e["default"], current_value=e["value"],
            control_type=e["type"], menu_items=(e["menu"] or None) if e["type"] == "menu" else None,
            active=e["active"],
        )
        assert info.min_value <= info.current_value <= info.max_value
