"""[SP_WUS_02_16-18] Video stream mode — capture/processing threads, rolling accumulation, double-buffer."""

from __future__ import annotations

import logging
import queue
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .fft_filter import apply_fft_filter
from .models import (
    Frame,
    FrameSourceType,
    PipelineConfig,
    PipelineStageFlags,
    StreamAccumulationStrategy,
    StreamConfig,
    resolve_mode_to_stages,
)
from .pre_correction import pre_correct_image

TYPE_CHECKING = False
if TYPE_CHECKING:
    from .camera_service import CameraService
from .upscale import upscale_image
from .utils import to_float32

logger = logging.getLogger(__name__)


@dataclass
class StreamStats:
    frame_number: int = 0
    actual_fps: float = 0.0
    drop_count: int = 0
    active: bool = False
    noise_defects_found: int = 0
    noise_defects_corrected: int = 0
    dark_frame_applied: bool = False


class RollingAccumulator:
    """Incremental accumulation for stream mode with chroma-aware denoising."""

    CHROMA_FACTOR = 0.25

    def __init__(self, config: StreamConfig) -> None:
        self._strategy = config.accumulation_strategy
        self._alpha = config.ema_alpha
        self._window_size = config.accumulation_window
        self._result: np.ndarray | None = None
        self._result_y: np.ndarray | None = None
        self._result_cr: np.ndarray | None = None
        self._result_cb: np.ndarray | None = None
        self._window: deque[np.ndarray] = deque(maxlen=self._window_size)
        self._running_sum: np.ndarray | None = None

    @staticmethod
    def _rgb_to_ycrcb(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        ycrcb = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
        return ycrcb[..., 0], ycrcb[..., 1], ycrcb[..., 2]

    @staticmethod
    def _ycrcb_to_rgb(y: np.ndarray, cr: np.ndarray, cb: np.ndarray) -> np.ndarray:
        merged = np.dstack([y, cr, cb]).astype(np.float32)
        return np.clip(cv2.cvtColor(merged, cv2.COLOR_YCrCb2RGB), 0.0, 1.0)

    def update(self, frame: np.ndarray) -> np.ndarray:
        f = to_float32(frame)
        if self._strategy == StreamAccumulationStrategy.EMA:
            return self._update_ema(f)
        elif self._strategy == StreamAccumulationStrategy.ROLLING_MEAN:
            return self._update_rolling_mean(f)
        elif self._strategy == StreamAccumulationStrategy.ROLLING_SUBPIXEL:
            return self._update_rolling_subpixel(f)
        else:
            return self._update_rolling_weighted(f)

    def _update_ema(self, frame: np.ndarray) -> np.ndarray:
        if frame.ndim < 3 or frame.shape[2] != 3:
            if self._result is None:
                self._result = frame.copy()
            else:
                self._result = self._alpha * frame + (1.0 - self._alpha) * self._result
            return self._result

        y, cr, cb = self._rgb_to_ycrcb(frame)
        chroma_alpha = self._alpha * self.CHROMA_FACTOR

        if self._result_y is None:
            self._result_y = y.copy()
            self._result_cr = cr.copy()
            self._result_cb = cb.copy()
        else:
            self._result_y = self._alpha * y + (1.0 - self._alpha) * self._result_y
            self._result_cr = chroma_alpha * cr + (1.0 - chroma_alpha) * self._result_cr
            self._result_cb = chroma_alpha * cb + (1.0 - chroma_alpha) * self._result_cb

        return self._ycrcb_to_rgb(self._result_y, self._result_cr, self._result_cb)

    def _update_rolling_mean(self, frame: np.ndarray) -> np.ndarray:
        if self._running_sum is None:
            self._running_sum = sum(
                (f.astype(np.float64) for f in self._window),
                np.zeros_like(frame, dtype=np.float64),
            )

        if len(self._window) == self._window.maxlen:
            self._running_sum -= self._window[0]
        self._window.append(frame)
        self._running_sum += frame
        rgb_mean = (self._running_sum / len(self._window)).astype(np.float32)

        if rgb_mean.ndim < 3 or rgb_mean.shape[2] != 3:
            return rgb_mean

        y_mean, _, _ = self._rgb_to_ycrcb(rgb_mean)
        y_cur, cr_cur, cb_cur = self._rgb_to_ycrcb(frame)
        chroma_alpha = 1.0 / max(len(self._window) / self.CHROMA_FACTOR, 1.0)
        if self._result_cr is None:
            self._result_cr = cr_cur.copy()
            self._result_cb = cb_cur.copy()
        else:
            self._result_cr = chroma_alpha * cr_cur + (1.0 - chroma_alpha) * self._result_cr
            self._result_cb = chroma_alpha * cb_cur + (1.0 - chroma_alpha) * self._result_cb

        return self._ycrcb_to_rgb(y_mean, self._result_cr, self._result_cb)

    def _update_rolling_weighted(self, frame: np.ndarray) -> np.ndarray:
        self._window.append(frame)
        n = len(self._window)
        weights = np.arange(1, n + 1, dtype=np.float32)
        weights /= weights.sum()
        result = np.zeros_like(frame, dtype=np.float64)
        for w, f in zip(weights, self._window):
            result += w * f
        rgb_w = result.astype(np.float32)

        if rgb_w.ndim < 3 or rgb_w.shape[2] != 3:
            return rgb_w

        y_w, _, _ = self._rgb_to_ycrcb(rgb_w)
        y_cur, cr_cur, cb_cur = self._rgb_to_ycrcb(frame)
        chroma_alpha = weights[-1] * self.CHROMA_FACTOR
        if self._result_cr is None:
            self._result_cr = cr_cur.copy()
            self._result_cb = cb_cur.copy()
        else:
            self._result_cr = chroma_alpha * cr_cur + (1.0 - chroma_alpha) * self._result_cr
            self._result_cb = chroma_alpha * cb_cur + (1.0 - chroma_alpha) * self._result_cb

        return self._ycrcb_to_rgb(y_w, self._result_cr, self._result_cb)

    def _update_rolling_subpixel(self, frame: np.ndarray) -> np.ndarray:
        self._window.append(frame)
        if len(self._window) < 2:
            return frame
        from .accumulation import _fuse_on_hr_grid
        from .models import SubpixelFusion
        frames = list(self._window)
        fused, _ = _fuse_on_hr_grid(frames, fusion=SubpixelFusion.MEAN, scale=2)
        return fused


class OutputDoubleBuffer:
    """Thread-safe front/back buffer with atomic swap."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._front: np.ndarray | None = None
        self._frame_number: int = 0

    def swap(self, new_frame: np.ndarray, frame_number: int) -> None:
        with self._lock:
            self._front = new_frame
            self._frame_number = frame_number

    def read(self) -> tuple[np.ndarray | None, int]:
        with self._lock:
            return self._front, self._frame_number


class StreamManager:
    """Manages video stream lifecycle: start/stop/get_frame."""

    def __init__(self) -> None:
        self._active_stream: _StreamContext | None = None
        self._lock = threading.Lock()

    def start(self, config: PipelineConfig, camera_service: CameraService | None = None) -> str:
        with self._lock:
            if self._active_stream is not None and self._active_stream.running:
                raise WebcamUpscaleError("STREAM_ALREADY_RUNNING", "A stream is already active")
            stream_id = uuid.uuid4().hex[:12]
            ctx = _StreamContext(stream_id, config, camera_service)
            ctx.start()
            self._active_stream = ctx
            return stream_id

    def stop(self, stream_id: str) -> StreamStats:
        with self._lock:
            ctx = self._active_stream
            if ctx is None or ctx.stream_id != stream_id:
                raise WebcamUpscaleError("STREAM_NOT_FOUND", f"Stream {stream_id} not found")
            ctx.stop()
            self._active_stream = None
            return ctx.stats

    def update_config(self, stream_id: str, config: PipelineConfig) -> None:
        with self._lock:
            ctx = self._active_stream
            if ctx is None or ctx.stream_id != stream_id:
                raise WebcamUpscaleError("STREAM_NOT_FOUND", f"Stream {stream_id} not found")
            ctx.update_config(config)

    def get_frame(self, stream_id: str) -> tuple[np.ndarray, int, float]:
        with self._lock:
            ctx = self._active_stream
        if ctx is None or ctx.stream_id != stream_id:
            raise WebcamUpscaleError("STREAM_NOT_FOUND", f"Stream {stream_id} not found")
        frame, frame_num = ctx.output_buffer.read()
        if frame is None:
            raise WebcamUpscaleError("NO_FRAME_YET", "Stream started but no frame produced yet")
        return frame, frame_num, ctx.stats.actual_fps

    @property
    def active_stream_id(self) -> str | None:
        ctx = self._active_stream
        return ctx.stream_id if ctx is not None and ctx.running else None


class _StreamContext:
    """Internal stream state — threads, buffers, stats."""

    def __init__(self, stream_id: str, config: PipelineConfig, camera_service: CameraService | None = None) -> None:
        self.stream_id = stream_id
        self.config = config
        self.camera_service = camera_service
        self.stream_config: StreamConfig = config.stream or StreamConfig(enabled=True)
        self.stages: PipelineStageFlags = config.stages if config.stages is not None else (resolve_mode_to_stages(config.mode) if config.mode else PipelineStageFlags())

        self.input_queue: queue.Queue[Frame | None] = queue.Queue(
            maxsize=self.stream_config.input_queue_capacity
        )
        self.output_buffer = OutputDoubleBuffer()
        self.stats = StreamStats(active=True)
        self.running = False
        self._stop_event = threading.Event()
        self._capture_thread: threading.Thread | None = None
        self._processing_thread: threading.Thread | None = None
        self._fps_times: deque[float] = deque(maxlen=30)

    def start(self) -> None:
        self.running = True
        self._capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._processing_thread = threading.Thread(target=self._processing_loop, daemon=True)
        self._capture_thread.start()
        self._processing_thread.start()

    def update_config(self, config: PipelineConfig) -> None:
        self.config = config
        self.stages = config.stages if config.stages is not None else (resolve_mode_to_stages(config.mode) if config.mode else PipelineStageFlags())
        self._dark_frame_dirty = True

    def stop(self) -> None:
        self._stop_event.set()
        self.running = False
        self.stats.active = False
        try:
            self.input_queue.put_nowait(None)
        except queue.Full:
            pass
        if self._capture_thread:
            self._capture_thread.join(timeout=5.0)
        if self._processing_thread:
            self._processing_thread.join(timeout=5.0)

    def _capture_loop(self) -> None:
        if self.camera_service is not None:
            self._capture_from_service()
        else:
            self._capture_from_device()

    def _capture_from_service(self) -> None:
        """Read frames from CameraService — camera settings applied externally are visible immediately."""
        svc = self.camera_service
        assert svc is not None
        logger.info("Stream capture: reading from CameraService")
        last_num = -1
        fps_limit = self.config.source.fps_limit
        interval = 1.0 / fps_limit if fps_limit else 0.0
        while not self._stop_event.is_set():
            result = svc.get_frame_rgb()
            if result is None:
                time.sleep(0.01)
                continue
            rgb, num = result
            if num == last_num:
                time.sleep(0.005)
                continue
            last_num = num
            frame = Frame.from_array(rgb, time.monotonic(), f"stream:{self.stream_id}")
            try:
                self.input_queue.put_nowait(frame)
            except queue.Full:
                try:
                    self.input_queue.get_nowait()
                except queue.Empty:
                    pass
                self.input_queue.put_nowait(frame)
                self.stats.drop_count += 1
            if interval:
                time.sleep(interval)

    def _capture_from_device(self) -> None:
        """Fallback: open own cv2.VideoCapture for IP cameras."""
        source = self.config.source
        if source.type == FrameSourceType.IP_CAMERA:
            cap_source: str = source.stream_url or ""
        else:
            logger.error("Stream: no camera_service and source is not IP_CAMERA")
            self.running = False
            return

        cap = cv2.VideoCapture(cap_source)
        if not cap.isOpened():
            logger.error("Stream: failed to open %s", cap_source)
            self.running = False
            return

        fps_limit = source.fps_limit
        target_period = 1.0 / fps_limit if fps_limit else None
        try:
            while not self._stop_event.is_set():
                ok, raw = cap.read()
                if not ok or raw is None:
                    if self._stop_event.is_set():
                        break
                    time.sleep(0.01)
                    continue
                rgb = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB) if raw.ndim == 3 and raw.shape[2] == 3 else raw
                frame = Frame.from_array(rgb, time.monotonic(), f"stream:{self.stream_id}")
                try:
                    self.input_queue.put_nowait(frame)
                except queue.Full:
                    try:
                        self.input_queue.get_nowait()
                    except queue.Empty:
                        pass
                    self.input_queue.put_nowait(frame)
                    self.stats.drop_count += 1
                if target_period:
                    time.sleep(target_period)
        finally:
            cap.release()

    def _load_calibration(
        self,
    ) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
        config = self.config
        nc = config.pre_correction.noise_detection if config.pre_correction is not None else None
        if nc is None or not (nc.dark_frame_subtraction or nc.flat_field_correction):
            return None, None, None
        if config.source.type != FrameSourceType.CAMERA:
            return None, None, None
        try:
            from .noise_detection import identify_camera
            from .noise_profiles import get_calibration_arrays
            identity = identify_camera(config.source)
            df, mask, ff = get_calibration_arrays(identity.camera_id)
            if not nc.dark_frame_subtraction:
                df = None
            if not nc.flat_field_correction:
                ff = None
            if df is not None or ff is not None:
                logger.info("Stream: calibration loaded for %s (dark=%s flat=%s, %d defects)",
                            identity.camera_name, df is not None, ff is not None,
                            int(mask.any(axis=2).sum()) if mask is not None else 0)
            return df, mask, ff
        except Exception:
            logger.debug("Stream: could not load calibration", exc_info=True)
            return None, None, None

    def _processing_loop(self) -> None:
        accumulator = RollingAccumulator(self.stream_config)
        dark_frame, defect_mask, flat_field = self._load_calibration()
        self._dark_frame_dirty = False

        while not self._stop_event.is_set() or not self.input_queue.empty():
            if getattr(self, '_dark_frame_dirty', False):
                dark_frame, defect_mask, flat_field = self._load_calibration()
                self._dark_frame_dirty = False
            try:
                frame = self.input_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if frame is None:
                break

            stages = self.stages
            config = self.config

            try:
                current = to_float32(frame.pixels)

                # Pre-correction (defect removal + WB/gamma/levels)
                if (stages.pre_correction and config.pre_correction is not None
                        and config.pre_correction.enabled):
                    pc = pre_correct_image(
                        current, config.pre_correction,
                        dark_frame, defect_mask, flat_field,
                    )
                    current = pc.image
                    if pc.noise_result:
                        self.stats.noise_defects_found = pc.noise_result.defects_found
                        self.stats.noise_defects_corrected = pc.noise_result.defects_corrected
                        self.stats.dark_frame_applied = pc.noise_result.dark_frame_applied

                # Rolling accumulation
                if stages.accumulation:
                    sc = config.stream or self.stream_config
                    accumulator._alpha = sc.ema_alpha
                    accumulator._strategy = sc.accumulation_strategy
                    new_win = sc.accumulation_window
                    if accumulator._window.maxlen != new_win:
                        old = list(accumulator._window)
                        accumulator._window = deque(old[-new_win:], maxlen=new_win)
                        accumulator._window_size = new_win
                        accumulator._running_sum = None
                    current = accumulator.update(current)

                # Upscale
                if stages.upscale and config.upscale is not None:
                    ur = upscale_image(current, config.upscale)
                    current = ur.image

                # FFT filter
                if (stages.fft_filter and config.fft_filter is not None
                        and config.fft_filter.enabled):
                    ff = apply_fft_filter(current, config.fft_filter)
                    current = ff.image

                now = time.monotonic()
                self._fps_times.append(now)
                self.stats.frame_number += 1
                self.output_buffer.swap(current, self.stats.frame_number)

                if len(self._fps_times) >= 2:
                    elapsed = self._fps_times[-1] - self._fps_times[0]
                    if elapsed > 0:
                        self.stats.actual_fps = (len(self._fps_times) - 1) / elapsed

            except Exception:
                logger.error("Stream processing error", exc_info=True)
