from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .capture import capture_frames, configure_camera, query_camera_capabilities
from .config import save_json
from .exceptions import WebcamUpscaleError
from .models import FrameSourceConfig, PipelineConfig, PipelineMode, PrimaryMetric, SHADER_UPSCALE_METHODS, ShaderRuntimeType, UpscaleMethod
from .pipeline import compare_modes, run_pipeline
from .shader_runtime import describe_shader_backend, list_external_shader_runtimes
from .utils import describe_source, ensure_dir, json_default, redact_stream_url, save_image

_logger = logging.getLogger(__name__)
_SAFE_PATH_SEGMENT = re.compile(r"^[a-zA-Z0-9_-]+$")
_MAX_RUNS = 200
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


@dataclass
class RunRecord:
    kind: str
    status: str = "queued"
    events: list[dict[str, Any]] = field(default_factory=list)
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    output_dir: str | None = None


class CompareRequest(BaseModel):
    modes: list[PipelineConfig] = Field(min_length=2)
    primary_metric: PrimaryMetric = PrimaryMetric.PSNR


class CameraConfigureRequest(BaseModel):
    camera_index: int = 0
    settings: dict[str, int] = Field(default_factory=dict)


def _project_root_from_api() -> Path:
    return Path(__file__).resolve().parents[2]


def _append_event(record: RunRecord, stage: str, message: str, **payload: Any) -> None:
    record.events.append(
        {
            "stage": stage,
            "message": message,
            "timestamp": time.time(),
            **payload,
        }
    )


def _discover_sources(project_root: Path) -> dict[str, Any]:
    data_root = project_root / "test" / "data"
    files: list[str] = []
    directories: list[str] = []
    if data_root.exists():
        directories.append(str(data_root))
        files.extend(str(path) for path in sorted(data_root.iterdir()) if path.is_file())

    cameras: list[dict[str, Any]] = []
    for index in range(3):
        cap = cv2.VideoCapture(index)
        available = bool(cap.isOpened())
        if available:
            cap.release()
        cameras.append({"index": index, "label": f"Camera {index}", "available": available})

    return {"cameras": cameras, "files": files, "directories": directories}


def _model_files(models_root: Path) -> list[str]:
    if not models_root.exists():
        return []
    return [str(path) for path in sorted(models_root.rglob("*")) if path.is_file()]


def _pipeline_result_payload(run_id: str, result: Any) -> dict[str, Any]:
    return {
        "status": "completed",
        "run_id": run_id,
        "source": result.source_description,
        "frame_count": result.frame_count,
        "metrics": result.metrics.model_dump(mode="json"),
        "upscale": {
            "method": result.upscale_result.method.value,
            "scale_factor": result.upscale_result.scale_factor,
            "processing_time_sec": result.upscale_result.processing_time_sec,
        },
        "accumulation": None
        if result.accumulation_result is None
        else {
            "frame_count": result.accumulation_result.frame_count,
            "strategy": result.accumulation_result.strategy.value,
            "offsets": result.accumulation_result.offsets,
        },
        "restoration": None
        if result.restoration_result is None
        else {
            "deblur_method": result.restoration_result.deblur_method.value,
            "fft_method": result.restoration_result.fft_method.value,
            "processing_time_sec": result.restoration_result.processing_time_sec,
            "focus_before": result.restoration_result.focus_before.model_dump(mode="json"),
            "focus_after": result.restoration_result.focus_after.model_dump(mode="json"),
        },
        "stage_images": {stage: f"/api/results/{run_id}/image/{stage}" for stage in result.stage_image_paths},
    }


def _compare_result_payload(run_id: str, report: Any) -> dict[str, Any]:
    report_payload = report.model_dump(mode="json")
    for entry in report_payload["entries"]:
        entry["image_url"] = f"/api/results/{run_id}/compare/{entry['mode']}"
    return {"status": "completed", "run_id": run_id, "report": report_payload}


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
    app.state.runs: collections.OrderedDict[str, RunRecord] = collections.OrderedDict()
    app.state.output_root = output_root
    app.state.project_root = project_root
    app.state.models_root = models_root

    def _register_run(run_id: str, record: RunRecord) -> None:
        runs = app.state.runs
        runs[run_id] = record
        while len(runs) > _MAX_RUNS:
            runs.popitem(last=False)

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

    _camera_lock = threading.Lock()

    @app.get("/api/camera/frame")
    async def camera_frame(camera_index: int = 0) -> StreamingResponse:
        import io
        loop = asyncio.get_running_loop()

        def _grab() -> bytes:
            with _camera_lock:
                cap = cv2.VideoCapture(camera_index)
                if not cap.isOpened():
                    raise WebcamUpscaleError("CAMERA_NOT_FOUND", f"Camera {camera_index} not found")
                ok, frame = cap.read()
                cap.release()
            if not ok or frame is None:
                raise WebcamUpscaleError("CAPTURE_FAILED", "Failed to read frame")
            _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
            return buf.tobytes()

        data = await loop.run_in_executor(None, _grab)
        return StreamingResponse(io.BytesIO(data), media_type="image/jpeg")

    @app.get("/api/camera/capabilities")
    async def camera_capabilities(camera_index: int = 0) -> dict[str, Any]:
        loop = asyncio.get_running_loop()

        def _query() -> dict[str, Any]:
            with _camera_lock:
                caps = query_camera_capabilities(camera_index)
            return {
                "camera_index": caps.camera_index,
                "camera_name": caps.camera_name,
                "resolutions": caps.supported_resolutions,
                "controls": [c.model_dump(mode="json") for c in caps.controls],
            }

        return await loop.run_in_executor(None, _query)

    @app.post("/api/camera/configure")
    async def camera_configure(request: CameraConfigureRequest) -> dict[str, Any]:
        from .models import CameraConfig
        loop = asyncio.get_running_loop()
        s = request.settings
        config = CameraConfig(
            enabled=True,
            sharpness=s.get("sharpness"),
            contrast=s.get("contrast"),
            brightness=s.get("brightness"),
            gain=s.get("gain"),
            saturation=s.get("saturation"),
            gamma=s.get("gamma"),
            backlight_compensation=s.get("backlight_compensation"),
        )

        def _apply() -> tuple:
            with _camera_lock:
                return configure_camera(request.camera_index, config)

        applied, skipped, clamped = await loop.run_in_executor(None, _apply)
        _logger.info("Camera %d configured: applied=%s skipped=%s clamped=%s", request.camera_index, applied, skipped, clamped)
        return {"applied": applied, "skipped": skipped, "clamped": clamped}

    @app.post("/api/capture")
    async def capture_endpoint(config: FrameSourceConfig) -> dict[str, Any]:
        frames = capture_frames(config)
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

    def _execute_pipeline(run_id: str, config: PipelineConfig) -> None:
        record = app.state.runs[run_id]
        record.status = "running"
        record.output_dir = str(ensure_dir(output_root / run_id))
        _logger.info("Pipeline %s started: mode=%s source=%s", run_id, config.mode.value, describe_source(config.source))

        def callback(event: dict[str, Any]) -> None:
            source = event.get("source")
            if isinstance(source, str):
                event = dict(event)
                event["source"] = redact_stream_url(source)
            stage = event.get("stage", "UPDATE")
            message = event.get("message", "")
            _logger.debug("Pipeline %s [%s] %s", run_id, stage, message)
            _append_event(record, stage, message, **{k: v for k, v in event.items() if k not in {"stage", "message"}})

        try:
            result = run_pipeline(config, output_dir=record.output_dir, progress_callback=callback)
            payload = _pipeline_result_payload(run_id, result)
            save_json(Path(record.output_dir) / "api_result.json", payload)
            record.result = payload
            record.status = "completed"
            _logger.info("Pipeline %s completed: mode=%s", run_id, config.mode.value)
            _append_event(record, "COMPLETED", "Pipeline run completed", result=payload)
        except Exception as exc:  # noqa: BLE001
            error = exc.to_dict() if isinstance(exc, WebcamUpscaleError) else {"code": "INTERNAL_ERROR", "message": str(exc), "details": {}}
            record.error = error
            record.status = "failed"
            _logger.error("Pipeline %s failed: %s — %s", run_id, error["code"], error["message"], exc_info=not isinstance(exc, WebcamUpscaleError))
            _append_event(record, "FAILED", error["message"], error=error)

    def _execute_compare(run_id: str, request: CompareRequest) -> None:
        record = app.state.runs[run_id]
        record.status = "running"
        record.output_dir = str(ensure_dir(output_root / run_id))
        _logger.info("Compare %s started: %d modes, metric=%s", run_id, len(request.modes), request.primary_metric.value)

        def callback(event: dict[str, Any]) -> None:
            stage = event.get("stage", "UPDATE")
            message = event.get("message", "")
            _logger.debug("Compare %s [%s] %s", run_id, stage, message)
            _append_event(record, stage, message, **{k: v for k, v in event.items() if k not in {"stage", "message"}})

        try:
            report = compare_modes(request.modes, record.output_dir, request.primary_metric, progress_callback=callback)
            payload = _compare_result_payload(run_id, report)
            save_json(Path(record.output_dir) / "api_compare_result.json", payload)
            record.result = payload
            record.status = "completed"
            _logger.info("Compare %s completed: best=%s", run_id, report.best_mode.value)
            _append_event(record, "COMPLETED", "Comparison run completed", result=payload)
        except Exception as exc:  # noqa: BLE001
            error = exc.to_dict() if isinstance(exc, WebcamUpscaleError) else {"code": "INTERNAL_ERROR", "message": str(exc), "details": {}}
            record.error = error
            record.status = "failed"
            _logger.error("Compare %s failed: %s — %s", run_id, error["code"], error["message"], exc_info=not isinstance(exc, WebcamUpscaleError))
            _append_event(record, "FAILED", error["message"], error=error)

    @app.post("/api/pipeline/run")
    async def run_pipeline_endpoint(config: PipelineConfig) -> dict[str, Any]:
        run_id = uuid.uuid4().hex
        _register_run(run_id, RunRecord(kind="pipeline"))
        thread = threading.Thread(target=_execute_pipeline, args=(run_id, config), daemon=True)
        thread.start()
        return {"run_id": run_id, "status": "started"}

    @app.post("/api/pipeline/compare")
    async def compare_endpoint(request: CompareRequest) -> dict[str, Any]:
        run_id = uuid.uuid4().hex
        _register_run(run_id, RunRecord(kind="compare"))
        thread = threading.Thread(target=_execute_compare, args=(run_id, request), daemon=True)
        thread.start()
        return {"run_id": run_id, "status": "started"}

    @app.get("/api/pipeline/status")
    async def pipeline_status(run_id: str) -> StreamingResponse:
        if run_id not in app.state.runs:
            raise HTTPException(status_code=404, detail=f"Unknown run_id: {run_id}")

        async def event_stream() -> Any:
            last_index = 0
            while True:
                record = app.state.runs[run_id]
                while last_index < len(record.events):
                    event = record.events[last_index]
                    last_index += 1
                    yield f"data: {json.dumps(event, default=json_default)}\n\n"
                if record.status in {"completed", "failed"}:
                    final_payload = record.result or {"status": record.status, "error": record.error}
                    yield f"data: {json.dumps({'stage': 'FINAL', 'payload': final_payload}, default=json_default)}\n\n"
                    break
                await asyncio.sleep(0.2)

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.get("/api/results/{run_id}")
    async def get_result(run_id: str) -> dict[str, Any]:
        record = app.state.runs.get(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail=f"Unknown run_id: {run_id}")
        if record.status == "failed":
            return {"status": "failed", "run_id": run_id, "error": record.error}
        if record.result is not None:
            return record.result
        return {"status": record.status, "run_id": run_id, "events": len(record.events)}

    @app.get("/api/results/{run_id}/image/{stage}")
    async def get_stage_image(run_id: str, stage: str) -> FileResponse:
        _validate_path_segment(stage, "stage")
        record = app.state.runs.get(run_id)
        if record is None or record.output_dir is None:
            raise HTTPException(status_code=404, detail=f"Unknown run_id: {run_id}")
        path = Path(record.output_dir) / f"{stage}.png"
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Stage image not found: {stage}")
        return FileResponse(path)

    @app.get("/api/results/{run_id}/compare/{mode}")
    async def get_compare_image(run_id: str, mode: str) -> FileResponse:
        _validate_path_segment(mode, "mode")
        record = app.state.runs.get(run_id)
        if record is None or record.output_dir is None:
            raise HTTPException(status_code=404, detail=f"Unknown run_id: {run_id}")
        path = Path(record.output_dir) / mode.lower() / "upscaled.png"
        if not path.exists():
            raise HTTPException(status_code=404, detail=f"Comparison image not found for mode: {mode}")
        return FileResponse(path)

    @app.get("/api/logs")
    async def get_logs(limit: int = 100, level: str = "DEBUG") -> dict[str, Any]:
        min_level = getattr(logging, level.upper(), logging.DEBUG)
        entries = [e for e in log_handler.records if logging.getLevelName(e["level"]) >= min_level]
        return {"entries": list(entries)[-limit:], "total": len(entries)}

    return app


def _create_default_app() -> FastAPI:
    return create_app()


app = _create_default_app()
