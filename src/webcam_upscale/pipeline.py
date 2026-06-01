from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Any

import cv2
import numpy as np

from .accumulation import accumulate_frames
from .ai_correction import ai_correct_image
from .capture import adaptive_configure_camera, capture_frames, configure_camera
from .config import save_comparison_report, save_json, save_pipeline_config
from .exceptions import WebcamUpscaleError
from .fft_filter import apply_fft_filter
from .metrics import evaluate_quality
from .models import (
    AccumulationResult,
    AICorrectionResult,
    ComparisonEntry,
    ComparisonReport,
    DeblurMethod,
    FFTFilterResult,
    Frame,
    FrameSourceType,
    MotionClass,
    ParallelGrain,
    PipelineConfig,
    PipelineMode,
    PipelineStage,
    PipelineStageFlags,
    PipelineTimingReport,
    PreCorrectionResult,
    PrimaryMetric,
    PSFEstimationMethod,
    QualityMetrics,
    RestorationResult,
    StageBackend,
    StageTiming,
    UpscaleMethod,
    UpscaleResult,
    resolve_mode_to_stages,
)
from .motion import analyze_motion
from .pre_correction import pre_correct_image
from .restoration import estimate_psf, restore_image
from .upscale import upscale_image
from .utils import clip_image, describe_source, ensure_dir, load_image, save_image, to_float32

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[dict[str, Any]], None]


@dataclass
class PipelineExecutionResult:
    upscale_result: UpscaleResult | None
    metrics: QualityMetrics
    accumulation_result: AccumulationResult | None
    restoration_result: RestorationResult | None
    pre_correction_result: PreCorrectionResult | None
    fft_result: FFTFilterResult | None
    ai_result: AICorrectionResult | None
    stage_image_paths: dict[str, str]
    source_description: str
    frame_count: int
    # [SP_PO_01_11] Per-run performance breakdown (None until any stage runs)
    timing: PipelineTimingReport | None = None


# [SP_PO_02_11] BuildTimingReport — append a per-stage timing entry (compute-only;
# transfer_ms stays 0 for CPU/CPU_PARALLEL backends until GPU levels land).
def _record_stage(
    timings: list[StageTiming],
    stage: PipelineStage,
    elapsed_ms: float,
    backend: StageBackend = StageBackend.CPU,
    grain: ParallelGrain = ParallelGrain.OFF,
) -> None:
    timings.append(
        StageTiming(
            stage=stage,
            backend=backend,
            grain=grain,
            compute_ms=elapsed_ms,
            transfer_ms=0.0,
            total_ms=elapsed_ms,
        )
    )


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


def _resolve_stages(config: PipelineConfig) -> PipelineStageFlags:
    if config.stages is not None:
        return config.stages
    assert config.mode is not None
    return resolve_mode_to_stages(config.mode)


def run_pipeline(
    config: PipelineConfig,
    *,
    output_dir: str | Path | None = None,
    progress_callback: ProgressCallback | None = None,
    pre_captured_frames: list[Frame] | None = None,
) -> PipelineExecutionResult:
    source_description = describe_source(config.source)
    stage_paths: dict[str, str] = {}
    run_dir = ensure_dir(output_dir) if output_dir is not None else None
    stages = _resolve_stages(config)
    # [SP_PO_01_11] Per-stage timing collected as the pipeline runs.
    stage_timings: list[StageTiming] = []

    if run_dir is not None:
        save_pipeline_config(run_dir / "config.json", config, redact_secrets=True)

    # [1] Camera config
    _emit(progress_callback, "CONFIGURING_CAMERA", "Configuring live camera if requested", source=source_description)
    scene_analysis = None
    if config.source.type == FrameSourceType.CAMERA and stages.camera_config and config.camera is not None and config.camera.enabled:
        if config.camera.adaptive:
            _, _, _, scene_analysis = adaptive_configure_camera(config.source.camera_index, config.camera)
        else:
            configure_camera(config.source.camera_index, config.camera)
    elif config.source.type == FrameSourceType.CAMERA and config.camera is not None and config.camera.enabled:
        configure_camera(config.source.camera_index, config.camera)

    # Capture
    _emit(progress_callback, "CAPTURING", "Capturing frames", source=source_description)
    frames = pre_captured_frames if pre_captured_frames else capture_frames(config.source)
    _save_stage(run_dir, "original", frames[0].pixels, stage_paths)

    accumulation_result: AccumulationResult | None = None
    restoration_result: RestorationResult | None = None
    pre_correction_result: PreCorrectionResult | None = None
    fft_result: FFTFilterResult | None = None
    ai_result: AICorrectionResult | None = None
    current_image = to_float32(frames[0].pixels)

    # [2] Pre-correction (defect removal is first step inside pre_correct_image)
    dark_frame = None
    defect_mask = None
    flat_field = None
    nc = config.pre_correction.noise_detection if (stages.pre_correction and config.pre_correction is not None) else None
    if (nc is not None
            and (nc.dark_frame_subtraction or nc.flat_field_correction)
            and config.source.type == FrameSourceType.CAMERA):
        from .noise_detection import identify_camera
        from .noise_profiles import get_calibration_arrays
        try:
            identity = identify_camera(config.source)
            dark_frame, defect_mask, flat_field = get_calibration_arrays(identity.camera_id)
            if not nc.dark_frame_subtraction:
                dark_frame = None
            if not nc.flat_field_correction:
                flat_field = None
            if dark_frame is not None or flat_field is not None:
                logger.info("Calibration loaded for camera %s (dark=%s flat=%s)",
                            identity.camera_name, dark_frame is not None, flat_field is not None)
        except Exception:
            logger.debug("Could not load calibration profile", exc_info=True)

    if stages.pre_correction and config.pre_correction is not None and config.pre_correction.enabled:
        _emit(progress_callback, "PRE_CORRECTING", "Applying software pre-correction")
        corrected_frames: list[Frame] = []
        last_pc: PreCorrectionResult | None = None
        for frame in frames:
            last_pc = pre_correct_image(
                to_float32(frame.pixels), config.pre_correction,
                dark_frame, defect_mask, flat_field,
            )
            corrected_frames.append(Frame.from_array(last_pc.image, frame.timestamp, frame.source_id))
        pre_correction_result = last_pc
        frames = corrected_frames
        current_image = to_float32(frames[0].pixels)
        _save_stage(run_dir, "pre_corrected", current_image, stage_paths)

    # [3]+[4] Motion analysis + Accumulation
    if stages.accumulation and stages.motion_analysis:
        reference = frames[0]
        accepted: list[tuple[Frame, np.ndarray | None, tuple[float, float] | None]] = []
        smallest_roi: tuple[int, int, int, int] | None = None

        _emit(progress_callback, "ANALYZING_MOTION", "Analyzing frame-to-frame motion", frame_count=len(frames))
        _mot_t0 = time.perf_counter()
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

        _record_stage(stage_timings, PipelineStage.MOTION, (time.perf_counter() - _mot_t0) * 1000.0)
        _emit(progress_callback, "ACCUMULATING", "Accumulating usable frames", usable_frames=len(usable_frames))
        # [SP_PO_02_02] Level 0.5: pass CPU-parallelism config (None → serial, unchanged)
        cpu_parallelism = config.optimization.cpu_parallelism if config.optimization else None
        _acc_t0 = time.perf_counter()
        accumulation_result = accumulate_frames(usable_frames, config.accumulation, masks, cpu=cpu_parallelism)  # type: ignore[arg-type]
        _acc_parallel = cpu_parallelism is not None and cpu_parallelism.enabled
        _record_stage(
            stage_timings, PipelineStage.ACCUMULATION,
            (time.perf_counter() - _acc_t0) * 1000.0,
            backend=StageBackend.CPU_PARALLEL if _acc_parallel else StageBackend.CPU,
            grain=cpu_parallelism.default_grain if _acc_parallel else ParallelGrain.OFF,  # type: ignore[union-attr]
        )
        current_image = accumulation_result.image
        _save_stage(run_dir, "accumulated", current_image, stage_paths)

    # [5] DeBlur
    if stages.deblur and config.restoration is not None and config.restoration.enabled:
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
        _res_t0 = time.perf_counter()
        restoration_result = restore_image(current_image, config.restoration, psf)
        _record_stage(stage_timings, PipelineStage.RESTORATION, (time.perf_counter() - _res_t0) * 1000.0)
        current_image = restoration_result.image
        _save_stage(run_dir, "restored", current_image, stage_paths)

    # [6] Upscale
    upscale_result: UpscaleResult | None = None
    is_mfsr = config.mode == PipelineMode.MFSR or (config.upscale is not None and config.upscale.method == UpscaleMethod.MFSR)
    is_mfsr_neural = config.mode == PipelineMode.MFSR_NEURAL
    if stages.upscale and config.upscale is not None:
        _emit(progress_callback, "UPSCALING", "Upscaling image")
        _up_t0 = time.perf_counter()
        if is_mfsr:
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
        elif is_mfsr_neural:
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
        _record_stage(stage_timings, PipelineStage.UPSCALE, (time.perf_counter() - _up_t0) * 1000.0)
        current_image = upscale_result.image
        _save_stage(run_dir, "upscaled", current_image, stage_paths)

    # [7] FFT filter (post-upscale)
    if stages.fft_filter and config.fft_filter is not None and config.fft_filter.enabled:
        _emit(progress_callback, "FFT_FILTERING", "Applying post-upscale FFT filter")
        _fft_t0 = time.perf_counter()
        fft_result = apply_fft_filter(current_image, config.fft_filter)
        _record_stage(stage_timings, PipelineStage.FFT_FILTER, (time.perf_counter() - _fft_t0) * 1000.0)
        current_image = fft_result.image
        _save_stage(run_dir, "fft_filtered", current_image, stage_paths)

    # [8] AI correction
    if stages.ai_correction and config.ai_correction is not None and config.ai_correction.enabled:
        _emit(progress_callback, "AI_CORRECTING", "Applying AI correction")
        ai_result = ai_correct_image(current_image, config.ai_correction)
        current_image = ai_result.image
        _save_stage(run_dir, "ai_corrected", current_image, stage_paths)

    # Evaluate
    _emit(progress_callback, "EVALUATING", "Evaluating quality metrics")
    reference_image = load_image(config.reference_image_path) if config.reference_image_path else None
    metrics = evaluate_quality(current_image, reference_image)

    mode_label = config.mode.value if config.mode else "flexible"
    summary = {
        "source": source_description,
        "frame_count": len(frames),
        "metrics": metrics.model_dump(mode="json"),
        "stage_images": stage_paths,
        "mode": mode_label,
    }
    if run_dir is not None:
        save_json(run_dir / "run_summary.json", summary)

    _emit(progress_callback, "COMPLETED", "Pipeline finished", metrics=summary["metrics"], stage_images=stage_paths)
    # [SP_PO_02_11] Assemble the per-run timing report (CPU-only: no transfers/readbacks).
    timing = PipelineTimingReport(
        stages=stage_timings,
        total_ms=sum(t.total_ms for t in stage_timings),
        total_transfer_ms=0.0,
        upload_count=0,
        readback_count=0,
    ) if stage_timings else None
    return PipelineExecutionResult(
        upscale_result=upscale_result,
        metrics=metrics,
        accumulation_result=accumulation_result,
        restoration_result=restoration_result,
        pre_correction_result=pre_correction_result,
        fft_result=fft_result,
        ai_result=ai_result,
        stage_image_paths=stage_paths,
        source_description=source_description,
        frame_count=len(frames),
        timing=timing,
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
        mode_label = mode_config.mode.value if mode_config.mode else "flexible"
        mode_dir = ensure_dir(root / mode_label.lower())
        started = time.perf_counter()
        try:
            result = run_pipeline(mode_config, output_dir=mode_dir, progress_callback=progress_callback)
            output_path = result.stage_image_paths.get("upscaled") or result.stage_image_paths.get("ai_corrected") or result.stage_image_paths.get("fft_filtered") or result.stage_image_paths.get("original")
            if not output_path:
                raise WebcamUpscaleError("OUTPUT_DIR_ERROR", "No output image was saved")
            if mode_config.mode is None:
                continue
            entries.append(
                ComparisonEntry(
                    mode=mode_config.mode,
                    metrics=result.metrics,
                    processing_time_sec=time.perf_counter() - started,
                    output_image_path=output_path,
                )
            )
        except WebcamUpscaleError as exc:
            failures.append({"mode": mode_label, "error": exc.code, "message": str(exc)})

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
