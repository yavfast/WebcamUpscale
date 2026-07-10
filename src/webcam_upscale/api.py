from __future__ import annotations

import asyncio
import atexit
import collections
import json
import logging
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .camera_service import CameraPool
from .capture import capture_frames
from .exceptions import WebcamUpscaleError
from .models import FrameSourceConfig, FrameSourceType, PipelineConfig, PipelineMode, SHADER_UPSCALE_METHODS, ShaderRuntimeType, UpscaleMethod
from .shader_runtime import describe_shader_backend, list_external_shader_runtimes
from .streaming import StreamManager
from .utils import describe_source, ensure_dir, json_default, save_image, to_uint8

_logger = logging.getLogger(__name__)
_SAFE_PATH_SEGMENT = re.compile(r"^[a-zA-Z0-9_-]+$")
_MAX_LOG_ENTRIES = 500


class _RingLogHandler(logging.Handler):
    def __init__(self, maxlen: int = _MAX_LOG_ENTRIES) -> None:
        super().__init__()
        self.records: collections.deque[dict[str, Any]] = collections.deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append({
            "ts": record.created,
            "level": record.levelname,
            "logger": record.name,
            "message": self.format(record),
        })


def _validate_path_segment(value: str, label: str) -> None:
    if not _SAFE_PATH_SEGMENT.match(value):
        raise HTTPException(status_code=400, detail=f"Invalid {label}: {value!r}")


class CameraConfigureRequest(BaseModel):
    camera_index: int = 0
    settings: dict[str, int] = Field(default_factory=dict)


class AutoTuneRequest(BaseModel):
    camera_index: int = 0
    enabled: bool | None = None
    brightness: bool | None = None
    saturation: bool | None = None
    exposure: bool | None = None          # [C_CAM_04_03] math-grounded auto-exposure
    fps_target: float | None = None       # exposure FPS ceiling target


class NoiseCalibrateRequest(BaseModel):
    camera_index: int = 0
    frame_count: int = Field(default=32, ge=16, le=256)
    hot_threshold_dark: float = 0.03
    gain_threshold: float = 0.15
    camera_alias: str | None = None


def _ui_state_path() -> Path:
    return _project_root_from_api() / ".ui_state.json"


def _load_ui_state_from_disk() -> dict[str, Any]:
    p = _ui_state_path()
    if not p.exists():
        return {"revision": 0, "fields": {}}
    try:
        data = json.loads(p.read_text())
        return {"revision": int(data.get("revision", 0)), "fields": dict(data.get("fields", {}))}
    except (json.JSONDecodeError, OSError):
        return {"revision": 0, "fields": {}}


def _save_ui_state_to_disk(state: dict[str, Any]) -> None:
    """Atomic write: dump to a sibling temp file, then `os.replace` it into
    place. Prevents truncated/empty `.ui_state.json` if the process exits
    (e.g. shutdown's `os._exit(0)` fallback) mid-write."""
    path = _ui_state_path()
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(json.dumps(state, indent=2, default=json_default))
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _project_root_from_api() -> Path:
    return Path(__file__).resolve().parents[2]


def _discover_sources(project_root: Path) -> dict[str, Any]:
    data_root = project_root / "test" / "data"
    files: list[str] = []
    directories: list[str] = []
    if data_root.exists():
        directories.append(str(data_root))
        files.extend(str(path) for path in sorted(data_root.iterdir()) if path.is_file())

    cameras: list[dict[str, Any]] = []
    import glob, subprocess
    video_devices = sorted(glob.glob("/dev/video*"))
    seen: set[int] = set()
    for dev in video_devices:
        try:
            index = int(dev.replace("/dev/video", ""))
        except ValueError:
            continue
        if index in seen:
            continue
        try:
            out = subprocess.run(
                ["v4l2-ctl", "-d", dev, "--info"],
                capture_output=True, text=True, timeout=1,
            )
            sections = out.stdout.split("Device Caps")
            device_caps = sections[1] if len(sections) > 1 else out.stdout
            if "Video Capture" not in device_caps:
                continue
            name = "Camera"
            for line in out.stdout.splitlines():
                if "Card type" in line:
                    name = line.split(":", 1)[1].strip()
                    break
            seen.add(index)
            cameras.append({"index": index, "label": f"{name} ({dev})", "available": True})
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            continue

    return {"cameras": cameras, "files": files, "directories": directories}


def _model_files(models_root: Path) -> list[str]:
    if not models_root.exists():
        return []
    return [str(path) for path in sorted(models_root.rglob("*")) if path.is_file()]


def create_app(project_root: Path | None = None, output_root: Path | None = None) -> FastAPI:
    project_root = project_root or _project_root_from_api()
    static_root = project_root / "static"
    output_root = ensure_dir(output_root or project_root / "output")
    models_root = ensure_dir(project_root / "models")

    log_handler = _RingLogHandler()
    log_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
    root_logger = logging.getLogger("webcam_upscale")
    root_logger.setLevel(logging.DEBUG)
    root_logger.addHandler(log_handler)
    if not root_logger.handlers or not any(isinstance(h, logging.StreamHandler) for h in root_logger.handlers):
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s"))
        console.setLevel(logging.INFO)
        root_logger.addHandler(console)

    app = FastAPI(title="WebcamUpscale")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost", "http://127.0.0.1:8000", "http://localhost:8000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.mount("/static", StaticFiles(directory=str(static_root)), name="static")
    app.state.output_root = output_root
    app.state.project_root = project_root
    app.state.models_root = models_root

    @app.exception_handler(WebcamUpscaleError)
    async def handle_pipeline_error(_: Any, exc: WebcamUpscaleError) -> JSONResponse:
        _logger.warning("Pipeline error [%s]: %s", exc.code, exc)
        return JSONResponse(status_code=400, content=exc.to_dict())

    @app.exception_handler(Exception)
    async def handle_generic_error(_: Any, exc: Exception) -> JSONResponse:
        _logger.exception("Unhandled error: %s", exc)
        return JSONResponse(status_code=500, content={"code": "INTERNAL_ERROR", "message": "Internal server error", "details": {}})

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(static_root / "index.html")

    @app.get("/api/sources")
    async def list_sources() -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, _discover_sources, project_root)

    @app.get("/api/models")
    async def list_models() -> dict[str, Any]:
        return {
            "models": _model_files(models_root),
            "upscale_methods": [method.value for method in UpscaleMethod],
            "pipeline_modes": [mode.value for mode in PipelineMode],
            "shader_runtimes": [
                {
                    "runtime": ShaderRuntimeType.COMPAT.value,
                    "available": True,
                    "reason": None,
                },
                *list_external_shader_runtimes(),
            ],
            "shader_backends": [
                {
                    "method": method.value,
                    **describe_shader_backend(method),
                }
                for method in sorted(SHADER_UPSCALE_METHODS, key=lambda item: item.value)
            ],
        }

    cam_pool = CameraPool()
    atexit.register(cam_pool.stop_all)

    @app.on_event("shutdown")
    def _shutdown_cameras() -> None:
        _logger.info("Shutting down — releasing all cameras")
        try:
            cam_pool.stop_all()
        except Exception:
            _logger.exception("cam_pool.stop_all failed")

    @app.post("/api/shutdown")
    async def shutdown_server() -> dict[str, str]:
        """Graceful server shutdown: release cameras, stop streams, exit.

        Uses a hard-exit fallback: if the SIGINT path stalls (e.g. cv2 stuck
        inside `cap.read()` on a wedged USB device), `os._exit(0)` fires
        after 3 seconds so the V4L2 device file descriptor is released by
        the kernel and the next server start can open the camera.
        """
        import os
        import signal
        import threading
        _logger.info("Shutdown requested via API")

        def _stop_cameras_async() -> None:
            try:
                cam_pool.stop_all()
            except Exception:
                _logger.exception("cam_pool.stop_all failed")

        # Release cameras in a daemon thread so a stuck cv2.read() can't
        # block the shutdown chain itself.
        threading.Thread(target=_stop_cameras_async, daemon=True).start()

        loop = asyncio.get_running_loop()
        # 0.5 s: polite SIGINT — lets uvicorn drain in-flight requests.
        loop.call_later(0.5, os.kill, os.getpid(), signal.SIGINT)
        # 3.0 s: hard-exit fallback. Daemon threads die with the process,
        # the V4L2 fd is released by the kernel.
        threading.Timer(3.0, lambda: os._exit(0)).start()
        return {"status": "shutting_down"}

    @app.get("/api/camera/frame")
    async def camera_frame(camera_index: int = 0) -> StreamingResponse:
        import io
        svc = cam_pool.get(camera_index)
        result = svc.get_jpeg()
        if result is None:
            raise WebcamUpscaleError("CAPTURE_FAILED", "No frame available")
        data, _ = result
        return StreamingResponse(io.BytesIO(data), media_type="image/jpeg")

    @app.get("/api/camera/mjpeg")
    async def camera_mjpeg(camera_index: int = 0, fps: float = 15) -> StreamingResponse:
        svc = cam_pool.get(camera_index)
        return StreamingResponse(
            svc.mjpeg_generator(fps),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    @app.get("/api/camera/capabilities")
    async def camera_capabilities(camera_index: int = 0) -> dict[str, Any]:
        from .capture import (
            _query_v4l2_controls, _query_v4l2_controls_full, _query_v4l2_framesizes,
            CAMERA_CONTROL_MAP, COMMON_CONTROL_RANGES,
        )
        from .models import CameraControlInfo
        loop = asyncio.get_running_loop()

        def _query() -> dict[str, Any]:
            # [TD_20260710_camera-idle-stop review W1] Read-only probe: must NOT start
            # the camera. Stale/foreign clients polling capabilities were reviving the
            # idle-stopped camera in an endless open/release cycle (~1 core). All data
            # below comes from v4l2-ctl; live properties are used only opportunistically
            # when a real consumer already keeps the camera running.
            svc = cam_pool.get(camera_index, auto_start=False)
            w = max(int((svc.get_property(cv2.CAP_PROP_FRAME_WIDTH) if svc else 0) or 640), 1)
            h = max(int((svc.get_property(cv2.CAP_PROP_FRAME_HEIGHT) if svc else 0) or 480), 1)
            real_sizes = _query_v4l2_framesizes(f"/dev/video{camera_index}")
            resolutions = real_sizes if real_sizes else sorted({(w, h), (640, 480)})
            # [C_CAM Phase 10] Full typed enumeration of every V4L2 control the device reports.
            full = _query_v4l2_controls_full(f"/dev/video{camera_index}")
            controls = []
            if full:
                for name, c in full.items():
                    controls.append(CameraControlInfo(
                        name=name, min_value=c["min"], max_value=c["max"], step=c["step"],
                        default_value=c["default"], current_value=c["value"],
                        control_type=c["type"],
                        menu_items=(c["menu"] or None) if c["type"] == "menu" else None,
                        active=c["active"],
                    ).model_dump(mode="json"))
            else:
                # Fallback (no v4l2-ctl): cv2 + curated CAMERA_CONTROL_MAP subset.
                v4l2 = _query_v4l2_controls(f"/dev/video{camera_index}")
                for name, prop_id in CAMERA_CONTROL_MAP.items():
                    if prop_id is None:
                        continue
                    if name in v4l2:
                        mn, mx, step, default = v4l2[name]
                    elif name in COMMON_CONTROL_RANGES:
                        mn, mx, step = COMMON_CONTROL_RANGES[name]
                        default = 0
                    else:
                        continue
                    value = svc.get_property(prop_id) if svc else -1.0
                    current = int(round(value)) if value != -1 else default
                    controls.append(CameraControlInfo(
                        name=name, min_value=mn, max_value=mx, step=step,
                        default_value=max(mn, min(mx, default)),
                        current_value=max(mn, min(mx, current)),
                    ).model_dump(mode="json"))
            return {
                "camera_index": camera_index,
                "camera_name": f"Camera {camera_index}",
                "resolutions": resolutions,
                "controls": controls,
            }

        return await loop.run_in_executor(None, _query)

    @app.post("/api/camera/configure")
    async def camera_configure(request: CameraConfigureRequest) -> dict[str, Any]:
        # [PL_REFACTOR CF-01] set_resolution (thread join + busy-wait) and set_control
        # (subprocess.run) block for up to ~8s — never on the event loop (would freeze
        # MJPEG/SSE/UI-state polling for every client). Run in the default executor.
        loop = asyncio.get_running_loop()

        def _configure() -> dict[str, Any]:
            svc = cam_pool.get(request.camera_index)
            applied: dict[str, Any] = {}
            skipped: list[str] = []
            res_w = request.settings.pop("resolution_width", None)
            res_h = request.settings.pop("resolution_height", None)
            if res_w is not None and res_h is not None:
                svc.set_resolution(int(res_w), int(res_h))
                applied["resolution"] = f"{res_w}x{res_h}"
            # [C_CAM Phase 10] Set ANY control by name (v4l2-ctl) — menu/bool/unmapped included.
            for name, value in request.settings.items():
                if svc.set_control(name, int(value)):
                    applied[name] = int(value)
                else:
                    skipped.append(name)
            _logger.info("Camera %d configured: %s (skipped: %s)", request.camera_index, applied, skipped)
            return {"applied": applied, "skipped": skipped, "clamped": {}}

        return await loop.run_in_executor(None, _configure)

    # --- Auto-tune: delegated to CameraService capture loop ---

    @app.post("/api/camera/auto-tune")
    async def camera_auto_tune_toggle(request: AutoTuneRequest) -> dict[str, Any]:
        svc = cam_pool.get(request.camera_index)
        svc.set_autotune(request.enabled, brightness=request.brightness, saturation=request.saturation, exposure=request.exposure, fps_target=request.fps_target)
        return {
            "camera_index": request.camera_index,
            "brightness": svc.autotune_brightness,
            "saturation": svc.autotune_saturation,
            "exposure": svc.autotune_exposure,
        }

    @app.get("/api/camera/auto-tune/state")
    async def camera_auto_tune_state(camera_index: int = 0) -> dict[str, Any]:
        # Read-only state probe — must not start the camera (see capabilities note).
        svc = cam_pool.get(camera_index, auto_start=False)
        if svc is None:
            return {"enabled": False, "scene": None, "brightness": False, "saturation": False,
                    "exposure": False, "applied": {}, "adjusted": False}
        state = svc.autotune_state
        return {
            "enabled": svc.autotune_enabled,
            "brightness": svc.autotune_brightness,
            "saturation": svc.autotune_saturation,
            "exposure": svc.autotune_exposure,
            "scene": state.get("scene"),
            "applied": state.get("applied", {}),
            "adjusted": state.get("adjusted", False),
        }

    @app.get("/api/camera/histograms")
    async def camera_histograms(camera_index: int = 0) -> dict[str, Any]:
        svc = cam_pool.get(camera_index, auto_start=False)
        if svc is None or not svc.is_running:
            return {}
        return svc.histograms

    # --- Noise detection & calibration endpoints [SP_SND_02] ---

    @app.get("/api/noise/identify")
    async def noise_identify(camera_index: int = 0) -> dict[str, Any]:
        from .noise_detection import identify_camera
        loop = asyncio.get_running_loop()

        def _do():
            source = FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=camera_index)
            identity = identify_camera(source)
            return identity.model_dump(mode="json")

        return await loop.run_in_executor(None, _do)

    @app.post("/api/noise/calibrate/dark")
    async def noise_calibrate_dark(request: NoiseCalibrateRequest) -> dict[str, Any]:
        from .capture import CAMERA_CONTROL_MAP, _query_v4l2_controls, COMMON_CONTROL_RANGES
        from .noise_detection import calibrate_dark_frame, identify_camera
        from .noise_profiles import save_profile, load_profile
        from .models import CalibrationProfile, CalibrationRequest, Frame
        loop = asyncio.get_running_loop()

        def _do():
            source = FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=request.camera_index)
            identity = identify_camera(source, request.camera_alias)
            svc = cam_pool.get(request.camera_index)

            # Save current camera settings and autotune state
            saved_settings: dict[str, int] = {}
            v4l2 = _query_v4l2_controls(f"/dev/video{request.camera_index}")
            for name, prop_id in CAMERA_CONTROL_MAP.items():
                if prop_id is None:
                    continue
                value = svc.get_property(prop_id)
                if value != -1:
                    saved_settings[name] = int(round(value))
            was_brightness = svc.autotune_brightness
            was_saturation = svc.autotune_saturation
            _logger.info("Calibration: saved %d settings, autotune=%s/%s", len(saved_settings), was_brightness, was_saturation)

            # Pause autotune and reset to defaults
            svc.set_autotune(enabled=False)
            for name, prop_id in CAMERA_CONTROL_MAP.items():
                if prop_id is None:
                    continue
                if name in v4l2:
                    _, _, _, default = v4l2[name]
                    svc.set_property(prop_id, default)
                elif name in COMMON_CONTROL_RANGES:
                    mn, mx, step = COMMON_CONTROL_RANGES[name]
                    svc.set_property(prop_id, mn)
            time.sleep(0.5)

            try:
                rgbs = svc.grab_frames_rgb(request.frame_count)
                if not rgbs or len(rgbs) < request.frame_count:
                    raise WebcamUpscaleError("INSUFFICIENT_FRAMES", f"Captured {len(rgbs) if rgbs else 0} frames, need {request.frame_count}")
                frames = [Frame.from_array(rgb, i * 0.033, f"camera:{request.camera_index}") for i, rgb in enumerate(rgbs)]
                cal_req = CalibrationRequest(
                    calibration_type="DARK_FRAME",
                    frame_count=request.frame_count,
                    hot_threshold_dark=request.hot_threshold_dark,
                )
                dark_data = calibrate_dark_frame(frames, cal_req)
                from .utils import utc_now_iso
                existing = load_profile(identity.camera_id)
                if existing:
                    existing.dark_frame = dark_data
                    save_profile(existing)
                else:
                    now = utc_now_iso()
                    profile = CalibrationProfile(camera_id=identity, dark_frame=dark_data, created=now, updated=now)
                    save_profile(profile)
            finally:
                # Restore camera settings
                for name, value in saved_settings.items():
                    prop_id = CAMERA_CONTROL_MAP.get(name)
                    if prop_id is not None:
                        svc.set_property(prop_id, value)
                svc.set_autotune(brightness=was_brightness, saturation=was_saturation)
                _logger.info("Calibration: restored settings and autotune")

            return {
                "camera_id": identity.camera_id,
                "camera_name": identity.camera_name,
                "hot_pixels_found": dark_data.hot_pixels.defect_count,
                "mean_dark_level": dark_data.mean_dark_level,
                "frame_count": dark_data.frame_count,
            }

        return await loop.run_in_executor(None, _do)

    @app.post("/api/noise/calibrate/flat")
    async def noise_calibrate_flat(request: NoiseCalibrateRequest) -> dict[str, Any]:
        from .noise_detection import calibrate_flat_field, identify_camera
        from .noise_profiles import save_profile, load_profile
        from .models import CalibrationProfile, CalibrationRequest, Frame
        loop = asyncio.get_running_loop()

        def _do():
            source = FrameSourceConfig(type=FrameSourceType.CAMERA, camera_index=request.camera_index)
            identity = identify_camera(source, request.camera_alias)
            svc = cam_pool.get(request.camera_index)
            rgbs = svc.grab_frames_rgb(request.frame_count)
            if not rgbs or len(rgbs) < request.frame_count:
                raise WebcamUpscaleError("INSUFFICIENT_FRAMES", f"Captured {len(rgbs) if rgbs else 0} frames, need {request.frame_count}")
            frames = [Frame.from_array(rgb, i * 0.033, f"camera:{request.camera_index}") for i, rgb in enumerate(rgbs)]
            cal_req = CalibrationRequest(
                calibration_type="FLAT_FIELD",
                frame_count=request.frame_count,
                gain_threshold=request.gain_threshold,
            )
            flat_data = calibrate_flat_field(frames, cal_req)
            from .utils import utc_now_iso
            existing = load_profile(identity.camera_id)
            if existing:
                existing.flat_field = flat_data
                save_profile(existing)
            else:
                now = utc_now_iso()
                profile = CalibrationProfile(camera_id=identity, flat_field=flat_data, created=now, updated=now)
                save_profile(profile)
            return {
                "camera_id": identity.camera_id,
                "camera_name": identity.camera_name,
                "gain_defects_found": flat_data.gain_defects.defect_count,
                "coefficient_of_variation": flat_data.coefficient_of_variation,
                "frame_count": flat_data.frame_count,
            }

        return await loop.run_in_executor(None, _do)

    @app.get("/api/noise/profiles")
    async def noise_list_profiles() -> dict[str, Any]:
        from .noise_profiles import list_profiles
        return {"profiles": list_profiles()}

    @app.get("/api/noise/profiles/{camera_id}")
    async def noise_get_profile(camera_id: str) -> dict[str, Any]:
        from .noise_profiles import load_profile, get_defect_statistics
        _validate_path_segment(camera_id, "camera_id")
        profile = load_profile(camera_id)
        if profile is None:
            raise HTTPException(status_code=404, detail=f"Profile not found: {camera_id}")
        stats = get_defect_statistics(profile)
        return {
            "camera_id": camera_id,
            "camera_name": profile.camera_id.camera_name,
            "has_dark": profile.dark_frame is not None,
            "has_flat": profile.flat_field is not None,
            "has_temporal": profile.temporal_profile is not None,
            "has_adaptive": profile.adaptive_map is not None,
            "statistics": stats.model_dump(mode="json"),
            "version": profile.version,
            "created": profile.created,
            "updated": profile.updated,
        }

    @app.delete("/api/noise/profiles/{camera_id}")
    async def noise_delete_profile(camera_id: str) -> dict[str, Any]:
        from .noise_profiles import delete_profile
        _validate_path_segment(camera_id, "camera_id")
        deleted = delete_profile(camera_id)
        return {"deleted": deleted, "camera_id": camera_id}

    @app.get("/api/noise/profiles/{camera_id}/export")
    async def noise_export_profile(camera_id: str, fmt: str = "BADPIXELS") -> StreamingResponse:
        from .noise_profiles import load_profile, export_defect_list
        import io
        _validate_path_segment(camera_id, "camera_id")
        profile = load_profile(camera_id)
        if profile is None or profile.combined_defects is None:
            raise HTTPException(status_code=404, detail="No defect data for this profile")
        content = export_defect_list(profile.combined_defects, fmt.upper())
        media = "text/csv" if fmt.upper() == "CSV" else "text/plain"
        ext = ".csv" if fmt.upper() == "CSV" else ".badpixels"
        return StreamingResponse(
            io.BytesIO(content.encode()),
            media_type=media,
            headers={"Content-Disposition": f"attachment; filename=defects_{camera_id}{ext}"},
        )

    def _capture_via_service(config: FrameSourceConfig) -> list:
        """Capture frames: from CameraService for cameras, from capture_frames otherwise."""
        from .models import Frame
        if config.type == FrameSourceType.CAMERA:
            svc = cam_pool.get(config.camera_index)
            rgbs = svc.grab_frames_rgb(config.max_frames, config.fps_limit)
            if not rgbs:
                raise WebcamUpscaleError("EMPTY_SOURCE", "Camera returned no frames")
            return [Frame.from_array(rgb, i * 0.033, f"camera:{config.camera_index}") for i, rgb in enumerate(rgbs)]
        return capture_frames(config)

    @app.post("/api/capture")
    async def capture_endpoint(config: FrameSourceConfig) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        frames = await loop.run_in_executor(None, _capture_via_service, config)
        preview_id = uuid.uuid4().hex
        preview_dir = ensure_dir(output_root / "previews")
        save_image(frames[0].pixels, preview_dir / f"{preview_id}.png")
        return {
            "frame_count": len(frames),
            "width": frames[0].width,
            "height": frames[0].height,
            "source": describe_source(config),
            "preview_url": f"/api/previews/{preview_id}",
        }

    @app.get("/api/previews/{preview_id}")
    async def get_preview(preview_id: str) -> FileResponse:
        _validate_path_segment(preview_id, "preview_id")
        preview_path = output_root / "previews" / f"{preview_id}.png"
        if not preview_path.exists():
            raise HTTPException(status_code=404, detail=f"Preview not found: {preview_id}")
        return FileResponse(preview_path)

    @app.post("/api/pipeline/cancel")
    async def cancel_pipeline_endpoint(run_id: str | None = None) -> dict[str, Any]:
        """Stop the active live stream — the UI's "Stop" button calls this.

        Batch processing has been removed, so there are no run records to
        cancel; `cancelled_run_ids` is always empty. The active stream (if
        any) is stopped via `stream_manager.stop`, offloaded to an executor
        because it joins the capture+processing threads (up to ~10 s) and
        must not block the event loop.
        """
        stream_stopped = False
        active_stream_id = stream_manager.active_stream_id
        if active_stream_id is not None:
            loop = asyncio.get_running_loop()
            try:
                await loop.run_in_executor(None, stream_manager.stop, active_stream_id)
                stream_stopped = True
            except WebcamUpscaleError:
                pass
            with _jpeg_cache_lock:  # evict the stopped stream's cached JPEG
                _jpeg_cache.pop(active_stream_id, None)

        return {
            "cancelled_run_ids": [],
            "stream_stopped": stream_stopped,
        }

    @app.get("/api/logs")
    async def get_logs(limit: int = 100, level: str = "DEBUG") -> dict[str, Any]:
        min_level = getattr(logging, level.upper(), logging.DEBUG)
        entries = [e for e in log_handler.records if logging.getLevelName(e["level"]) >= min_level]
        return {"entries": list(entries)[-limit:], "total": len(entries)}

    # --- Stream endpoints ---
    stream_manager = StreamManager()
    app.state.stream_manager = stream_manager  # exposed for diagnostics + tests

    @app.post("/api/stream/start")
    async def stream_start(config: PipelineConfig) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        cam_svc = None
        if config.source.type == FrameSourceType.CAMERA:
            cam_svc = cam_pool.get(config.source.camera_index)

        def _do_start():
            return stream_manager.start(config, camera_service=cam_svc)

        stream_id = await loop.run_in_executor(None, _do_start)
        return {"stream_id": stream_id, "status": "started"}

    @app.post("/api/stream/update")
    async def stream_update(config: PipelineConfig) -> dict[str, Any]:
        sid = stream_manager.active_stream_id
        if not sid:
            raise WebcamUpscaleError("STREAM_NOT_FOUND", "No active stream")
        stream_manager.update_config(sid, config)
        return {"status": "updated", "stream_id": sid}

    @app.post("/api/stream/stop")
    async def stream_stop(stream_id: str) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        stats = await loop.run_in_executor(None, stream_manager.stop, stream_id)
        with _jpeg_cache_lock:  # evict the stopped stream's cached JPEG
            _jpeg_cache.pop(stream_id, None)
        return {
            "status": "stopped",
            "stream_id": stream_id,
            "stats": {
                "frame_number": stats.frame_number,
                "actual_fps": stats.actual_fps,
                "drop_count": stats.drop_count,
            },
        }

    # [C_PO_03_01_09 / PL_PO Phase 6h] Per-frame JPEG cache: encode once per
    # frame_number, serve every client (multi-client MJPEG previously re-encoded
    # the same frame per connection). Concurrent encodes of the same frame produce
    # identical bytes — last write wins, no correctness issue.
    _jpeg_cache: dict[str, tuple[int, bytes]] = {}
    _jpeg_cache_lock = threading.Lock()

    def _encode_jpeg_cached(stream_id: str, frame, frame_num: int) -> bytes:
        with _jpeg_cache_lock:
            hit = _jpeg_cache.get(stream_id)
            if hit is not None and hit[0] == frame_num:
                return hit[1]
        frame_uint8 = to_uint8(frame)
        if frame_uint8.ndim == 3 and frame_uint8.shape[2] == 3:
            _, buf = cv2.imencode(".jpg", cv2.cvtColor(frame_uint8, cv2.COLOR_RGB2BGR))
        else:
            _, buf = cv2.imencode(".jpg", frame_uint8)
        data = buf.tobytes()
        with _jpeg_cache_lock:
            _jpeg_cache[stream_id] = (frame_num, data)
        return data

    @app.get("/api/stream/frame")
    async def stream_frame(stream_id: str) -> StreamingResponse:
        loop = asyncio.get_running_loop()
        frame, frame_num, fps = await loop.run_in_executor(
            None, stream_manager.get_frame, stream_id
        )
        jpeg_data = await loop.run_in_executor(
            None, _encode_jpeg_cached, stream_id, frame, frame_num
        )
        return StreamingResponse(
            iter([jpeg_data]),
            media_type="image/jpeg",
            headers={
                "X-Frame-Number": str(frame_num),
                "X-Actual-FPS": f"{fps:.1f}",
            },
        )

    @app.get("/api/stream/mjpeg")
    async def stream_mjpeg(stream_id: str) -> StreamingResponse:
        def _generate():
            last_num = -1
            while True:
                try:
                    frame, frame_num, fps = stream_manager.get_frame(stream_id)
                    if frame_num == last_num:
                        time.sleep(0.03)
                        continue
                    last_num = frame_num
                    data = _encode_jpeg_cached(stream_id, frame, frame_num)
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(data)).encode() + b"\r\n\r\n"
                        + data + b"\r\n"
                    )
                except WebcamUpscaleError:
                    time.sleep(0.1)
                except Exception:
                    break

        return StreamingResponse(
            _generate(),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    @app.get("/api/stream/stats")
    async def stream_stats() -> dict[str, Any]:
        sid = stream_manager.active_stream_id
        if sid is None:
            return {"active": False}
        def _noise_info() -> dict[str, Any]:
            ctx = stream_manager._active_stream
            if ctx is None:
                return {}
            nc = ctx.config.pre_correction
            active = nc is not None and nc.noise_detection is not None and nc.noise_detection.enabled
            # Raw camera capture FPS (pre-processing) — lets the UI show the original
            # frame rate alongside the processed one, surfacing any processing-induced drop.
            camera_fps = (
                ctx.camera_service.get_fps() if ctx.camera_service is not None else 0.0
            )
            return {
                "noise_active": active,
                "noise_defects_found": ctx.stats.noise_defects_found,
                "noise_defects_corrected": ctx.stats.noise_defects_corrected,
                "dark_frame_applied": ctx.stats.dark_frame_applied,
                "camera_fps": camera_fps,
                # [SP_PO_01_10] EMA-smoothed per-stage profiling (name → {ms, backend, transfer_ms})
                "stage_timings": ctx.stats.stage_timings,
                # [C_PO_03_01_11] Rolling scene statistics (mean_luma / noise_sigma /
                # focus_score / motion_ratio / scene_change)
                "scene_state": ctx.stats.scene,
            }

        try:
            _, frame_num, fps = stream_manager.get_frame(sid)
            return {"active": True, "stream_id": sid, "frame_number": frame_num, "actual_fps": fps, **_noise_info()}
        except WebcamUpscaleError:
            return {"active": True, "stream_id": sid, "frame_number": 0, "actual_fps": 0.0, **_noise_info()}

    # ------------------------------------------------------------------
    # UI state — server is the single source of truth for the form.
    # GET returns the full state + revision; PATCH applies a partial update.
    # State is persisted to `.ui_state.json` in the project root so it
    # survives restarts. Single-client model — no session id.
    # ------------------------------------------------------------------
    ui_state_lock = threading.Lock()
    ui_state = _load_ui_state_from_disk()

    @app.get("/api/ui/state")
    async def ui_state_get() -> dict[str, Any]:
        with ui_state_lock:
            return {"revision": ui_state["revision"], "fields": dict(ui_state["fields"])}

    @app.patch("/api/ui/state")
    async def ui_state_patch(patch: dict[str, Any]) -> dict[str, Any]:
        with ui_state_lock:
            if not patch:
                return {"revision": ui_state["revision"], "fields": dict(ui_state["fields"])}
            ui_state["fields"].update(patch)
            ui_state["revision"] += 1
            _save_ui_state_to_disk(ui_state)
            return {"revision": ui_state["revision"], "fields": dict(ui_state["fields"])}

    return app


def _create_default_app() -> FastAPI:
    return create_app()


app = _create_default_app()
