"""Dedicated camera service — single owner of cv2.VideoCapture per camera.

All consumers (MJPEG preview, pipeline capture, auto-tune, streaming)
read frames from this service instead of opening the device directly.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Generator
from typing import Any

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_JPEG_QUALITY = [cv2.IMWRITE_JPEG_QUALITY, 75]


class CameraService:
    """Thread-safe camera frame provider. One instance per camera index.

    All property changes go through a command queue processed in the capture
    loop thread — this avoids race conditions with cv2.VideoCapture which
    is not thread-safe.
    """

    # [TD_20260710_camera-idle-stop] Release the camera when nobody consumes frames.
    # Any touch of the pool (capabilities probe, one preview request) starts the
    # capture loop, and cv2/V4L2 decode threads then burn ~a full core forever even
    # with zero consumers. The watchdog stops the loop after IDLE_STOP_SEC without a
    # consumer read; CameraPool.get() transparently starts a fresh service on the
    # next demand, so consumers only ever see a cold-start delay, never an error.
    IDLE_STOP_SEC = 10.0

    def __init__(self, camera_index: int) -> None:
        self.camera_index = camera_index
        self._cap: cv2.VideoCapture | None = None
        self._last_consumer_read = 0.0
        self._lock = threading.Lock()
        self._frame_lock = threading.RLock()
        self._running = False
        self._thread: threading.Thread | None = None
        self._frame_bgr: np.ndarray | None = None
        self._frame_num = 0
        self._fps = 0.0
        self._timestamps: list[float] = []
        self._requested_width: int | None = None
        self._requested_height: int | None = None
        self._cmd_queue: queue.Queue[tuple[int, float]] = queue.Queue()
        self._autotune_brightness = False
        self._autotune_saturation = False
        # [C_CAM_04_03] Math-grounded auto-exposure (controls exposure_time_absolute, gain=min)
        self._autotune_exposure = False
        self._exposure_fps_target = 30.0
        self._exposure_target_brightness = 120.0
        self._autotune_state: dict[str, Any] = {"scene": None, "applied": {}, "adjusted": False}
        self._autotune_last_tick = 0.0
        self._autotune_interval = 0.3
        self._histograms: dict[str, Any] = {}
        self._histogram_last_tick = 0.0
        self._histogram_interval = 0.5

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._last_consumer_read = time.monotonic()  # idle-stop grace from start
            self._thread = threading.Thread(target=self._capture_loop, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None

    def _process_cmd_queue(self, cap: cv2.VideoCapture) -> None:
        while not self._cmd_queue.empty():
            try:
                prop_id, value = self._cmd_queue.get_nowait()
                cap.set(prop_id, value)
            except queue.Empty:
                break

    def _run_autotune_tick(self, cap: cv2.VideoCapture, frame_bgr: np.ndarray) -> None:
        from .capture import (
            CAMERA_CONTROL_MAP, _query_v4l2_controls, COMMON_CONTROL_RANGES,
            analyze_scene, _compute_brightness_contrast, _compute_saturation,
            _compute_adaptive_backlight, _compute_exposure, _query_v4l2_controls_full,
        )
        from .models import CameraControlInfo, Frame

        frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        sample = [Frame.from_array(frame_rgb, 0.0, f"camera:{self.camera_index}")]
        scene = analyze_scene(sample)
        if scene is None:
            return

        v4l2 = _query_v4l2_controls(f"/dev/video{self.camera_index}")
        applied: dict[str, int] = {}

        def _ctrl(name: str) -> CameraControlInfo | None:
            prop_id = CAMERA_CONTROL_MAP.get(name)
            if prop_id is None:
                return None
            if name in v4l2:
                mn, mx, step, default = v4l2[name]
            elif name in COMMON_CONTROL_RANGES:
                mn, mx, step = COMMON_CONTROL_RANGES[name]
                default = 0
            else:
                return None
            value = cap.get(prop_id)
            cur = int(round(value)) if value != -1 else default
            return CameraControlInfo(
                name=name, min_value=mn, max_value=mx, step=step,
                default_value=max(mn, min(mx, default)),
                current_value=max(mn, min(mx, cur)))

        def _set(name: str, value: int) -> None:
            prop_id = CAMERA_CONTROL_MAP.get(name)
            ctrl = _ctrl(name)
            if prop_id is not None and ctrl is not None:
                value = max(ctrl.min_value, min(ctrl.max_value, value))
                cap.set(prop_id, value)
                applied[name] = value

        if self._autotune_exposure:
            # [C_CAM_04_03] Math-grounded auto-exposure: control exposure_time_absolute, gain=min
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            full = _query_v4l2_controls_full(f"/dev/video{self.camera_index}")
            exp = full.get("exposure_time_absolute")
            if exp is not None:
                # Ensure manual exposure mode (else exposure_time_absolute is inactive)
                ae = full.get("auto_exposure")
                if ae is not None and ae.get("type") == "menu":
                    manual_val = next(
                        (v for v, label in ae.get("menu", {}).items() if "manual" in label.lower()),
                        1,
                    )
                    if ae.get("value") != manual_val:
                        self.set_control("auto_exposure", manual_val)
                # Pin gain to minimum (lowest read noise) — exposure carries the signal
                gnc = _ctrl("gain")
                if gnc and gnc.current_value > gnc.min_value:
                    _set("gain", gnc.min_value)
                ctrl_e = CameraControlInfo(
                    name="exposure_time_absolute",
                    min_value=exp["min"], max_value=exp["max"], step=max(1, exp["step"]),
                    default_value=exp["default"], current_value=exp["value"])
                new_e = _compute_exposure(
                    scene, gray, ctrl_e, exp["value"],
                    self._exposure_target_brightness, self._exposure_fps_target)
                if new_e != exp["value"]:
                    if self.set_control("exposure_time_absolute", new_e):
                        applied["exposure_time_absolute"] = new_e

        if self._autotune_brightness:
            # [C_CAM_04_01] Coupled pair: brightness + contrast via luminance histogram
            ctrl_b = _ctrl("brightness")
            ctrl_c = _ctrl("contrast")
            if ctrl_b and ctrl_c:
                new_b, new_c = _compute_brightness_contrast(
                    scene, ctrl_b, ctrl_c, ctrl_b.current_value, ctrl_c.current_value)
                _set("brightness", new_b)
                _set("contrast", new_c)

            # Gain: last resort for very dark scenes (hist_end < 80).
            # Skipped when auto-exposure owns the signal level (gain pinned to min there).
            gnc = _ctrl("gain")
            if gnc and not self._autotune_exposure:
                if scene.hist_end < 80:
                    _set("gain", min(gnc.current_value + 10, gnc.max_value))
                elif gnc.current_value > gnc.min_value:
                    _set("gain", max(gnc.current_value - 5, gnc.min_value))

            # [C_CAM_04_05] Backlight compensation
            bc = _ctrl("backlight_compensation")
            if bc:
                _set("backlight_compensation", _compute_adaptive_backlight(scene.backlight_ratio, bc))

        if self._autotune_saturation:
            # [C_CAM_04_02] Saturation via p50 proportional control
            ctrl_s = _ctrl("saturation")
            if ctrl_s:
                _set("saturation", _compute_saturation(scene, ctrl_s, ctrl_s.current_value))

        # Sharpness: always minimal
        shc = _ctrl("sharpness")
        if shc and shc.current_value != shc.min_value:
            _set("sharpness", shc.min_value)

        self._autotune_state = {
            "scene": {
                "mean_brightness": round(scene.mean_brightness, 1),
                "luma_stddev": round(scene.luma_stddev, 1),
                "median": round(scene.median_brightness, 0),
                "hist_start": scene.hist_start,
                "hist_end": scene.hist_end,
                "clip_low": round(scene.clip_low, 4),
                "clip_high": round(scene.clip_high, 4),
                "sat_flatness": round(scene.sat_flatness, 3),
                "sat_entropy": round(scene.sat_entropy, 2),
                "sat_spread": round(scene.sat_percentiles[2] - scene.sat_percentiles[0], 0),
                "sat_peak_ratio": round(scene.sat_peak_ratio, 1),
                "colorfulness": round(scene.colorfulness, 1),
                "backlight_ratio": round(scene.backlight_ratio, 2),
                "dynamic_range": round(scene.dynamic_range, 3),
                "luma_entropy": round(scene.luma_entropy, 2),
                "estimated_noise_level": round(scene.estimated_noise_level, 3),
            },
            "applied": applied,
            "adjusted": bool(applied),
        }

    def _capture_loop(self) -> None:
        cap = cv2.VideoCapture(self.camera_index)
        if not cap.isOpened():
            logger.error("CameraService: cannot open camera %d", self.camera_index)
            self._running = False
            return
        if self._requested_width is not None:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self._requested_width)
        if self._requested_height is not None:
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self._requested_height)
        self._cap = cap
        logger.info("CameraService: camera %d started", self.camera_index)
        try:
            while self._running:
                self._process_cmd_queue(cap)
                # [TD_20260710_camera-idle-stop] No consumer read for IDLE_STOP_SEC and
                # no active auto-tune (a commanded background task) → release the camera.
                # get_frame_bgr (the funnel for rgb/jpeg/grab/MJPEG/stream reads) stamps
                # _last_consumer_read; property/capabilities probes deliberately don't.
                if (time.monotonic() - self._last_consumer_read > self.IDLE_STOP_SEC
                        and not (self._autotune_brightness or self._autotune_saturation
                                 or self._autotune_exposure)):
                    logger.info(
                        "CameraService: camera %d idle >%.0fs — releasing (restarts on next consumer)",
                        self.camera_index, self.IDLE_STOP_SEC,
                    )
                    self._running = False
                    break
                ok, frame = cap.read()
                if not ok or frame is None:
                    time.sleep(0.01)
                    continue
                now = time.monotonic()
                with self._frame_lock:
                    self._frame_bgr = frame
                    self._frame_num += 1
                    self._timestamps.append(now)
                    if len(self._timestamps) > 30:
                        self._timestamps = self._timestamps[-30:]
                    if len(self._timestamps) >= 2:
                        elapsed = self._timestamps[-1] - self._timestamps[0]
                        self._fps = (len(self._timestamps) - 1) / elapsed if elapsed > 0 else 0.0
                if now - self._histogram_last_tick >= self._histogram_interval:
                    self._histogram_last_tick = now
                    try:
                        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
                        self._histograms = {
                            "brightness": cv2.calcHist([gray], [0], None, [256], [0, 256]).ravel().tolist(),
                            "saturation": cv2.calcHist([hsv], [1], None, [256], [0, 256]).ravel().tolist(),
                        }
                    except Exception:
                        pass
                if (self._autotune_brightness or self._autotune_saturation or self._autotune_exposure) and now - self._autotune_last_tick >= self._autotune_interval:
                    self._autotune_last_tick = now
                    try:
                        self._run_autotune_tick(cap, frame)
                    except Exception:
                        logger.warning("autotune tick error", exc_info=True)
        finally:
            cap.release()
            self._cap = None
            logger.info("CameraService: camera %d stopped", self.camera_index)

    def get_frame_bgr(self) -> tuple[np.ndarray, int] | None:
        """Return (BGR frame, frame_number) or None if no frame yet."""
        with self._frame_lock:
            self._last_consumer_read = time.monotonic()  # keeps the idle-stop watchdog fed
            if self._frame_bgr is None:
                return None
            return self._frame_bgr.copy(), self._frame_num

    def get_frame_rgb(self) -> tuple[np.ndarray, int] | None:
        """Return (RGB frame, frame_number) or None."""
        result = self.get_frame_bgr()
        if result is None:
            return None
        bgr, num = result
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), num

    def get_jpeg(self) -> tuple[bytes, int] | None:
        """Return (JPEG bytes, frame_number) or None."""
        result = self.get_frame_bgr()
        if result is None:
            return None
        bgr, num = result
        _, buf = cv2.imencode(".jpg", bgr, _JPEG_QUALITY)
        return buf.tobytes(), num

    def get_fps(self) -> float:
        with self._frame_lock:
            return self._fps

    def get_frame_number(self) -> int:
        with self._frame_lock:
            return self._frame_num

    def grab_frames_rgb(self, count: int, fps_limit: float | None = None) -> list[np.ndarray]:
        """Grab N consecutive RGB frames. Blocks until collected."""
        frames: list[np.ndarray] = []
        last_num = -1
        interval = 1.0 / fps_limit if fps_limit else 0.0
        deadline = time.monotonic() + max(count * 0.5, 5.0)
        while len(frames) < count and time.monotonic() < deadline:
            result = self.get_frame_rgb()
            if result is None:
                time.sleep(0.01)
                continue
            rgb, num = result
            if num == last_num:
                time.sleep(0.005)
                continue
            last_num = num
            frames.append(rgb)
            if interval:
                time.sleep(interval)
        return frames

    def set_property(self, prop_id: int, value: float) -> bool:
        self._cmd_queue.put((prop_id, value))
        return True

    def set_control(self, name: str, value: int) -> bool:
        """[C_CAM Phase 10] Set ANY V4L2 control by name via `v4l2-ctl --set-ctrl`.

        Works for menu/bool/unmapped controls (auto_exposure, exposure_time_absolute,
        power_line_frequency, white_balance_*) that cv2's CAP_PROP_* cannot reach. Runs as
        a subprocess against the device node — it does NOT touch the cv2.VideoCapture object,
        so it is safe to call concurrently with the capture loop (UVC controls are settable
        on the streaming device). Returns False if v4l2-ctl is unavailable or errors.
        """
        import subprocess

        from .capture import invalidate_v4l2_cache
        try:
            r = subprocess.run(
                ["v4l2-ctl", "-d", f"/dev/video{self.camera_index}",
                 "--set-ctrl", f"{name}={int(value)}"],
                capture_output=True, text=True, timeout=3,
            )
            # A written control must be visible to the next capabilities read —
            # drop the TTL-cached enumeration for this device.
            invalidate_v4l2_cache(f"/dev/video{self.camera_index}")
            return r.returncode == 0
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return False

    def set_resolution(self, width: int, height: int) -> None:
        """Restart capture loop with new resolution."""
        self._requested_width = width
        self._requested_height = height
        # [PL_REFACTOR CF-07a] Restart via the lock-guarded stop()/start() rather than an
        # unsynchronized _running/_thread rewrite. The old form raced a concurrent
        # start()/stop()/CameraPool call and could leave two capture loops on one
        # cv2.VideoCapture (defeating the single-owner invariant this class exists to hold).
        # start()'s under-lock `if self._running` guard makes a double-loop impossible.
        self.stop()
        self._frame_bgr = None
        self.start()
        timeout = time.monotonic() + 3.0
        while self._frame_bgr is None and time.monotonic() < timeout:
            time.sleep(0.05)

    def get_property(self, prop_id: int) -> float:
        if self._cap is not None:
            return self._cap.get(prop_id)
        return -1.0

    def set_autotune(self, enabled: bool | None = None, *, brightness: bool | None = None, saturation: bool | None = None, exposure: bool | None = None, fps_target: float | None = None) -> None:
        if enabled is not None:
            self._autotune_brightness = enabled
            self._autotune_saturation = enabled
        if brightness is not None:
            self._autotune_brightness = brightness
        if saturation is not None:
            self._autotune_saturation = saturation
        if exposure is not None:
            self._autotune_exposure = exposure
        if fps_target is not None and fps_target >= 1.0:
            self._exposure_fps_target = fps_target
        if self._autotune_brightness or self._autotune_saturation or self._autotune_exposure:
            self._autotune_last_tick = 0.0

    @property
    def autotune_enabled(self) -> bool:
        return self._autotune_brightness or self._autotune_saturation or self._autotune_exposure

    @property
    def autotune_exposure(self) -> bool:
        return self._autotune_exposure

    @property
    def autotune_brightness(self) -> bool:
        return self._autotune_brightness

    @property
    def autotune_saturation(self) -> bool:
        return self._autotune_saturation

    @property
    def autotune_state(self) -> dict[str, Any]:
        return dict(self._autotune_state)

    @property
    def histograms(self) -> dict[str, Any]:
        # A histogram consumer (UI panel while running) counts as camera activity
        # for the idle-stop watchdog, same as a frame read.
        self._last_consumer_read = time.monotonic()
        return dict(self._histograms)

    def mjpeg_generator(self, fps: float = 15) -> Generator[bytes, None, None]:
        """Yield MJPEG multipart frames."""
        interval = max(1.0 / min(fps, 30), 0.033)
        last_num = -1
        while self._running:
            result = self.get_jpeg()
            if result is None:
                time.sleep(0.03)
                continue
            data, num = result
            if num == last_num:
                time.sleep(0.01)
                continue
            last_num = num
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n"
                b"Content-Length: " + str(len(data)).encode() + b"\r\n\r\n"
                + data + b"\r\n"
            )
            time.sleep(interval)


class CameraPool:
    """Manages CameraService instances per camera index."""

    def __init__(self) -> None:
        self._services: dict[int, CameraService] = {}
        self._lock = threading.Lock()

    def get(self, index: int, auto_start: bool = True) -> CameraService | None:
        with self._lock:
            stale = self._services.get(index)
            if stale is not None and stale.is_running:
                return stale
            if not auto_start:
                return None
            if stale is not None:
                # [TD_20260710_camera-idle-stop review W3] The idle-stopped loop may
                # still be inside cap.release() — join it before reopening the device,
                # or the fresh VideoCapture can hit a transient V4L2 EBUSY. Join on an
                # exited thread is instant.
                stale.stop()
            svc = CameraService(index)
            if stale is not None:
                # [review W2] Carry the user-requested capture geometry across the
                # watchdog restart — it lives only on the service instance and would
                # otherwise silently revert to the camera default.
                svc._requested_width = stale._requested_width
                svc._requested_height = stale._requested_height
            self._services[index] = svc
            svc.start()
            timeout = time.monotonic() + 3.0
            while svc.get_frame_bgr() is None and time.monotonic() < timeout:
                time.sleep(0.05)
            return svc

    def stop(self, index: int) -> None:
        with self._lock:
            svc = self._services.pop(index, None)
            if svc:
                svc.stop()

    def stop_all(self) -> None:
        with self._lock:
            for svc in self._services.values():
                svc.stop()
            self._services.clear()
