"""Dedicated camera service — single owner of cv2.VideoCapture per camera.

All consumers (MJPEG preview, pipeline capture, auto-tune, streaming)
read frames from this service instead of opening the device directly.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Generator

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_JPEG_QUALITY = [cv2.IMWRITE_JPEG_QUALITY, 75]


class CameraService:
    """Thread-safe camera frame provider. One instance per camera index."""

    def __init__(self, camera_index: int) -> None:
        self.camera_index = camera_index
        self._cap: cv2.VideoCapture | None = None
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

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._running = True
            self._thread = threading.Thread(target=self._capture_loop, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._running = False
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None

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
        finally:
            cap.release()
            self._cap = None
            logger.info("CameraService: camera %d stopped", self.camera_index)

    def get_frame_bgr(self) -> tuple[np.ndarray, int] | None:
        """Return (BGR frame, frame_number) or None if no frame yet."""
        with self._frame_lock:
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
        if self._cap is not None:
            return self._cap.set(prop_id, value)
        return False

    def set_resolution(self, width: int, height: int) -> None:
        """Restart capture loop with new resolution."""
        self._requested_width = width
        self._requested_height = height
        self._running = False
        if self._thread:
            self._thread.join(timeout=5)
        self._frame_bgr = None
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        timeout = time.monotonic() + 3.0
        while self._frame_bgr is None and time.monotonic() < timeout:
            time.sleep(0.05)

    def get_property(self, prop_id: int) -> float:
        if self._cap is not None:
            return self._cap.get(prop_id)
        return -1.0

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

    def get(self, index: int, auto_start: bool = True) -> CameraService:
        with self._lock:
            svc = self._services.get(index)
            if svc is None or not svc.is_running:
                svc = CameraService(index)
                self._services[index] = svc
                if auto_start:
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
