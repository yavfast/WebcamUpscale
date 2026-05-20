from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Any

import cv2
import numpy as np

from .accumulation import accumulate_frames
from .capture import capture_frames, configure_camera
from .config import save_comparison_report, save_json, save_pipeline_config
from .exceptions import WebcamUpscaleError
from .metrics import evaluate_quality
from .models import (
    AccumulationResult,
    ComparisonEntry,
    ComparisonReport,
    DeblurMethod,
    Frame,
    MotionClass,
    PipelineConfig,
    PipelineMode,
    PrimaryMetric,
    PSFEstimationMethod,
    QualityMetrics,
    RestorationResult,
    UpscaleMethod,
    UpscaleResult,
)
from .motion import analyze_motion
from .restoration import estimate_psf, restore_image
from .upscale import upscale_image
from .utils import clip_image, describe_source, ensure_dir, load_image, save_image, to_float32

ProgressCallback = Callable[[dict[str, Any]], None]


@dataclass
class PipelineExecutionResult:
    upscale_result: UpscaleResult
    metrics: QualityMetrics
    accumulation_result: AccumulationResult | None
    restoration_result: RestorationResult | None
    stage_image_paths: dict[str, str]
    source_description: str
    frame_count: int


_METRIC_DIRECTIONS = {
    PrimaryMetric.PSNR: "max",
    PrimaryMetric.SSIM: "max",
    PrimaryMetric.LPIPS: "min",
    PrimaryMetric.BRISQUE: "min",
    PrimaryMetric.NIQE: "min",
}


def _emit(progress_callback: ProgressCallback | None, stage: str, message: str, **payload: Any) -> None:
    if progress_callback is None:
        return
    progress_callback({"stage": stage, "message": message, **payload})


def _crop_frame(frame: Frame, roi: tuple[int, int, int, int]) -> Frame:
    x, y, width, height = roi
    cropped = frame.pixels[y : y + height, x : x + width]
    return Frame.from_array(cropped, frame.timestamp, frame.source_id)


def _crop_mask(mask: np.ndarray | None, roi: tuple[int, int, int, int]) -> np.ndarray | None:
    if mask is None:
        return None
    x, y, width, height = roi
    return mask[y : y + height, x : x + width]


def _translate_reference_roi(
    roi: tuple[int, int, int, int],
    displacement: tuple[float, float] | None,
    frame: Frame,
) -> tuple[int, int, int, int]:
    if displacement is None:
        return roi
    shift_x = int(round(displacement[0]))
    shift_y = int(round(displacement[1]))
    x, y, width, height = roi
    translated_x = max(0, min(frame.width - width, x - shift_x))
    translated_y = max(0, min(frame.height - height, y - shift_y))
    return translated_x, translated_y, width, height


def _intersect_rois(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    left = max(ax, bx)
    top = max(ay, by)
    right = min(ax + aw, bx + bw)
    bottom = min(ay + ah, by + bh)
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def _save_stage(output_dir: Path | None, stage_name: str, image: np.ndarray, stage_paths: dict[str, str]) -> None:
    if output_dir is None:
        return
    path = output_dir / f"{stage_name}.png"
    save_image(image, path)
    stage_paths[stage_name] = str(path)


def run_pipeline(
    config: PipelineConfig,
    *,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
) -> PipelineExecutionResult:
    source_description = describe_source(config.source)
    stage_paths: dict[str, str] = {}
    run_dir = ensure_dir(output_dir) if output_dir is not None else None

    if run_dir is not None:
        save_pipeline_config(run_dir / "config.json", config, redact_secrets=True)

    _emit(progress_callback, "CONFIGURING_CAMERA", "Configuring live camera if requested", source=source_description)
    if config.source.type.value == "CAMERA" and config.camera is not None and config.camera.enabled:
        configure_camera(config.source.camera_index, config.camera)

    _emit(progress_callback, "CAPTURING", "Capturing frames", source=source_description)
    frames = capture_frames(config.source)
    _save_stage(run_dir, "original", frames[0].pixels, stage_paths)

    accumulation_result: AccumulationResult | None = None
    restoration_result: RestorationResult | None = None
    current_image = to_float32(frames[0].pixels)

    if config.mode not in {PipelineMode.BASELINE, PipelineMode.SHADER_ONLY, PipelineMode.NEURAL_ONLY}:
        reference = frames[0]
        accepted: list[tuple[Frame, np.ndarray | None, tuple[float, float] | None]] = []
        smallest_roi: tuple[int, int, int, int] | None = None

        _emit(progress_callback, "ANALYZING_MOTION", "Analyzing frame-to-frame motion", frame_count=len(frames))
        for frame in frames[1:]:
            result = analyze_motion(
                reference,
                frame,
                config.motion_threshold or 0.02,
                config.motion_method,
                config.min_overlap_ratio,
                config.static_pixel_threshold,
            )
            if result.motion_class == MotionClass.STATIC:
                accepted.append((frame, None, None))
            elif result.motion_class == MotionClass.SHIFTED:
                if result.overlap_roi is None:
                    continue
                if smallest_roi is None:
                    smallest_roi = result.overlap_roi
                else:
                    merged = _intersect_rois(smallest_roi, result.overlap_roi)
                    if merged is None:
                        continue
                    smallest_roi = merged
                accepted.append((frame, None, result.displacement))
            else:
                accepted.append((frame, result.static_mask, None))

        if not accepted:
            raise WebcamUpscaleError("INSUFFICIENT_USABLE_FRAMES", "No usable frames after motion analysis")

        masks: list[np.ndarray | None]
        if smallest_roi is not None:
            if smallest_roi[2] <= 0 or smallest_roi[3] <= 0:
                raise WebcamUpscaleError("INSUFFICIENT_USABLE_FRAMES", "Overlap ROI is empty")
            usable_frames = [_crop_frame(reference, smallest_roi)]
            masks = [None]
            for frame, mask, displacement in accepted:
                frame_roi = _translate_reference_roi(smallest_roi, displacement, frame)
                usable_frames.append(_crop_frame(frame, frame_roi))
                masks.append(_crop_mask(mask, frame_roi))
        else:
            usable_frames = [reference] + [frame for frame, _, _ in accepted]
            masks = [None] + [mask for _, mask, _ in accepted]

        if len(usable_frames) < 2:
            raise WebcamUpscaleError("INSUFFICIENT_USABLE_FRAMES", "Need at least two usable frames")
        if all(mask is None for mask in masks):
            masks = None  # type: ignore[assignment]

        _emit(progress_callback, "ACCUMULATING", "Accumulating usable frames", usable_frames=len(usable_frames))
        accumulation_result = accumulate_frames(usable_frames, config.accumulation, masks)  # type: ignore[arg-type]
        current_image = accumulation_result.image
        _save_stage(run_dir, "accumulated", current_image, stage_paths)

    if config.mode in {PipelineMode.DEBLUR_UPSCALE, PipelineMode.FFT_UPSCALE, PipelineMode.FULL_RESTORE} and config.restoration is not None and config.restoration.enabled:
        _emit(progress_callback, "RESTORING", "Running restoration stage")
        psf = None
        if config.restoration.deblur_method in {DeblurMethod.WIENER, DeblurMethod.RICHARDSON_LUCY}:
            estimation_method = config.restoration.psf_estimation
            if estimation_method == PSFEstimationMethod.NONE:
                estimation_method = PSFEstimationMethod.GAUSSIAN
            psf = estimate_psf(
                current_image,
                estimation_method,
                config.restoration.psf_kernel_size,
                config.restoration.psf_sigma,
                config.restoration.psf_radius,
            )
        restoration_result = restore_image(current_image, config.restoration, psf)
        current_image = restoration_result.image
        _save_stage(run_dir, "restored", current_image, stage_paths)

    _emit(progress_callback, "UPSCALING", "Upscaling image")
    if config.mode == PipelineMode.MFSR:
        if accumulation_result is None:
            raise WebcamUpscaleError("OFFSETS_REQUIRED", "MFSR mode requires subpixel accumulation")
        desired_height = frames[0].height * config.upscale.scale_factor
        desired_width = frames[0].width * config.upscale.scale_factor
        final_image = accumulation_result.image
        if final_image.shape[0] != desired_height or final_image.shape[1] != desired_width:
            final_image = cv2.resize(final_image, (desired_width, desired_height), interpolation=cv2.INTER_CUBIC)
        upscale_result = UpscaleResult(
            image=clip_image(final_image),
            scale_factor=config.upscale.scale_factor,
            method=UpscaleMethod.MFSR,
            processing_time_sec=0.0,
        )
    elif config.mode == PipelineMode.MFSR_NEURAL:
        if accumulation_result is None:
            raise WebcamUpscaleError("OFFSETS_REQUIRED", "MFSR_NEURAL requires subpixel accumulation")
        desired_height = frames[0].height * config.upscale.scale_factor
        desired_width = frames[0].width * config.upscale.scale_factor
        neural_scale = max(2, config.upscale.scale_factor // 2)
        adjusted_upscale = config.upscale.model_copy(update={"scale_factor": neural_scale})
        adjusted_result = upscale_image(current_image, adjusted_upscale)
        final_image = adjusted_result.image
        processing_time = adjusted_result.processing_time_sec
        if final_image.shape[0] != desired_height or final_image.shape[1] != desired_width:
            final_image = cv2.resize(final_image, (desired_width, desired_height), interpolation=cv2.INTER_CUBIC)
        upscale_result = UpscaleResult(
            image=clip_image(final_image),
            scale_factor=config.upscale.scale_factor,
            method=config.upscale.method,
            processing_time_sec=processing_time,
        )
    else:
        upscale_result = upscale_image(current_image, config.upscale)
    _save_stage(run_dir, "upscaled", upscale_result.image, stage_paths)

    _emit(progress_callback, "EVALUATING", "Evaluating quality metrics")
    reference_image = load_image(config.reference_image_path) if config.reference_image_path else None
    metrics = evaluate_quality(upscale_result.image, reference_image)

    summary = {
        "source": source_description,
        "frame_count": len(frames),
        "metrics": metrics.model_dump(mode="json"),
        "stage_images": stage_paths,
        "mode": config.mode.value,
    }
    if run_dir is not None:
        save_json(run_dir / "run_summary.json", summary)

    _emit(progress_callback, "COMPLETED", "Pipeline finished", metrics=summary["metrics"], stage_images=stage_paths)
    return PipelineExecutionResult(
        upscale_result=upscale_result,
        metrics=metrics,
        accumulation_result=accumulation_result,
        restoration_result=restoration_result,
        stage_image_paths=stage_paths,
        source_description=source_description,
        frame_count=len(frames),
    )


def _entry_metric_value(entry: ComparisonEntry, metric: PrimaryMetric) -> float:
    value = getattr(entry.metrics, metric.value.lower())
    if value is None:
        return float("-inf") if _METRIC_DIRECTIONS[metric] == "max" else float("inf")
    return float(value)


def compare_modes(
    modes: list[PipelineConfig],
    output_dir: str | Path,
    primary_metric: PrimaryMetric = PrimaryMetric.PSNR,
    *,
    progress_callback: ProgressCallback | None = None,
) -> ComparisonReport:
    if len(modes) < 2:
        raise WebcamUpscaleError("TOO_FEW_MODES", "At least two modes are required for comparison")

    root = ensure_dir(output_dir)
    entries: list[ComparisonEntry] = []
    failures: list[dict[str, str]] = []

    for mode_config in modes:
        mode_dir = ensure_dir(root / mode_config.mode.value.lower())
        started = time.perf_counter()
        try:
            result = run_pipeline(mode_config, output_dir=mode_dir, progress_callback=progress_callback)
            output_path = result.stage_image_paths.get("upscaled")
            if not output_path:
                raise WebcamUpscaleError("OUTPUT_DIR_ERROR", "Upscaled image was not saved")
            entries.append(
                ComparisonEntry(
                    mode=mode_config.mode,
                    metrics=result.metrics,
                    processing_time_sec=time.perf_counter() - started,
                    output_image_path=output_path,
                )
            )
        except WebcamUpscaleError as exc:
            failures.append({"mode": mode_config.mode.value, "error": exc.code, "message": str(exc)})

    if len(entries) < 2:
        raise WebcamUpscaleError("TOO_FEW_MODES", "Fewer than two modes completed successfully")

    effective_metric = primary_metric
    if all(getattr(entry.metrics, primary_metric.value.lower()) is None for entry in entries):
        for fallback_metric in (PrimaryMetric.BRISQUE, PrimaryMetric.NIQE):
            if any(getattr(entry.metrics, fallback_metric.value.lower()) is not None for entry in entries):
                effective_metric = fallback_metric
                break

    direction = _METRIC_DIRECTIONS[effective_metric]
    best_entry = max(entries, key=lambda item: _entry_metric_value(item, effective_metric)) if direction == "max" else min(entries, key=lambda item: _entry_metric_value(item, effective_metric))
    report = ComparisonReport(
        entries=entries,
        input_description=f"{describe_source(modes[0].source)} ({modes[0].source.max_frames} frames)",
        primary_metric=effective_metric,
        best_mode=best_entry.mode,
    )
    save_comparison_report(root / "comparison_report.json", report)
    save_json(root / "comparison_failures.json", {"failures": failures, "primary_metric": effective_metric.value})
    return report
