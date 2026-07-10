"""[TD_20260710_camera-idle-stop] CameraService idle-stop watchdog.

Any pool touch (capabilities probe, one preview request) starts the capture loop;
without consumers the cv2/V4L2 decode threads burn ~a full core forever. The
watchdog releases the camera after IDLE_STOP_SEC without a consumer read;
CameraPool.get() transparently restarts on the next demand.
"""

from __future__ import annotations

import time

import numpy as np
import pytest

from webcam_upscale import camera_service as cs


class _FakeCap:
    """Minimal cv2.VideoCapture stand-in: always opened, yields frames at ~100 fps."""

    def __init__(self, index):
        self._opened = True

    def isOpened(self):
        return self._opened

    def set(self, *a):
        return True

    def get(self, *a):
        return 480.0

    def read(self):
        time.sleep(0.01)
        return True, np.zeros((8, 8, 3), dtype=np.uint8)

    def release(self):
        self._opened = False


@pytest.fixture()
def fake_camera(monkeypatch):
    monkeypatch.setattr(cs.cv2, "VideoCapture", _FakeCap)


def _wait(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_idle_watchdog_releases_camera(fake_camera, monkeypatch):
    monkeypatch.setattr(cs.CameraService, "IDLE_STOP_SEC", 0.3)
    svc = cs.CameraService(0)
    svc.start()
    assert _wait(lambda: svc.get_frame_bgr() is not None), "no frame from fake cap"
    # No consumer reads from here on → watchdog must stop the loop on its own.
    assert _wait(lambda: not svc.is_running, timeout=3.0), "idle watchdog did not fire"


def test_consumer_reads_keep_camera_alive(fake_camera, monkeypatch):
    monkeypatch.setattr(cs.CameraService, "IDLE_STOP_SEC", 0.3)
    svc = cs.CameraService(0)
    svc.start()
    assert _wait(lambda: svc.get_frame_bgr() is not None)
    for _ in range(10):  # keep reading past several idle windows
        time.sleep(0.1)
        svc.get_frame_bgr()
        assert svc.is_running, "watchdog fired despite active consumer"
    svc.stop()


def test_autotune_suppresses_idle_stop(fake_camera, monkeypatch):
    monkeypatch.setattr(cs.CameraService, "IDLE_STOP_SEC", 0.2)
    svc = cs.CameraService(0)
    svc.start()
    assert _wait(lambda: svc.get_frame_bgr() is not None)
    svc._autotune_brightness = True  # commanded background task = activity
    time.sleep(0.6)
    assert svc.is_running
    svc._autotune_brightness = False
    assert _wait(lambda: not svc.is_running, timeout=3.0)


def test_pool_restarts_idle_stopped_service(fake_camera, monkeypatch):
    monkeypatch.setattr(cs.CameraService, "IDLE_STOP_SEC", 0.2)
    pool = cs.CameraPool()
    svc = pool.get(0)
    assert svc is not None and svc.is_running
    assert _wait(lambda: not svc.is_running, timeout=3.0), "watchdog did not fire"
    svc2 = pool.get(0)  # demand after idle-stop → fresh running service
    assert svc2 is not None and svc2.is_running
    assert svc2.get_frame_bgr() is not None
    pool.stop_all()


def test_pool_restart_preserves_requested_resolution(fake_camera, monkeypatch):
    """[review W2] The user-set capture geometry must survive a watchdog restart."""
    monkeypatch.setattr(cs.CameraService, "IDLE_STOP_SEC", 0.2)
    pool = cs.CameraPool()
    svc = pool.get(0)
    assert svc is not None
    svc._requested_width, svc._requested_height = 1280, 720
    assert _wait(lambda: not svc.is_running, timeout=3.0)
    svc2 = pool.get(0)
    assert svc2 is not None and svc2 is not svc
    assert (svc2._requested_width, svc2._requested_height) == (1280, 720)
    pool.stop_all()
