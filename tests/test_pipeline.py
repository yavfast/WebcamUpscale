from __future__ import annotations

from pathlib import Path

import pytest

from webcam_upscale.models import (
    AccumulationConfig,
    AccumulationStrategy,
    DeblurMethod,
    FFTEnhanceMethod,
    CpuParallelismConfig,
    FrameSourceConfig,
    FrameSourceType,
    OptimizationConfig,
    ParallelGrain,
    PipelineConfig,
    PipelineMode,
    PipelineStage,
    PrimaryMetric,
    PSFEstimationMethod,
    RestorationConfig,
    StageBackend,
    UpscaleConfig,
    UpscaleMethod,
)
from webcam_upscale.pipeline import compare_modes, run_pipeline


def test_run_pipeline_temporal_only(synthetic_directory: Path, tmp_path: Path) -> None:
    config = PipelineConfig(
        mode=PipelineMode.TEMPORAL_ONLY,
        source=FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=4),
        accumulation=AccumulationConfig(strategy=AccumulationStrategy.MEAN, frame_count=4),
        upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
    )

    result = run_pipeline(config, output_dir=tmp_path / "run")
    assert result.accumulation_result is not None
    expected_height = result.accumulation_result.image.shape[0] * 2
    expected_width = result.accumulation_result.image.shape[1] * 2
    assert result.upscale_result.image.shape[:2] == (expected_height, expected_width)
    assert "upscaled" in result.stage_image_paths


def test_run_pipeline_shader_only_uses_single_frame(synthetic_directory: Path, tmp_path: Path) -> None:
    config = PipelineConfig(
        mode=PipelineMode.SHADER_ONLY,
        source=FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=2),
        upscale=UpscaleConfig(method=UpscaleMethod.FSR_COMPAT, scale_factor=2),
    )

    result = run_pipeline(config, output_dir=tmp_path / "shader-only")
    assert result.accumulation_result is None
    assert result.restoration_result is None
    assert result.upscale_result.method == UpscaleMethod.FSR_COMPAT


def test_run_pipeline_temporal_shader_accumulates_then_upscales(synthetic_directory: Path, tmp_path: Path) -> None:
    config = PipelineConfig(
        mode=PipelineMode.TEMPORAL_SHADER,
        source=FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=4),
        accumulation=AccumulationConfig(strategy=AccumulationStrategy.MEAN, frame_count=4),
        upscale=UpscaleConfig(method=UpscaleMethod.FSRCNNX_COMPAT, scale_factor=2),
    )

    result = run_pipeline(config, output_dir=tmp_path / "temporal-shader")
    assert result.accumulation_result is not None
    assert result.restoration_result is None
    assert result.upscale_result.method == UpscaleMethod.FSRCNNX_COMPAT


def test_pipeline_config_shader_mode_requires_shader_method(synthetic_directory: Path) -> None:
    with pytest.raises(ValueError, match="shader-compatible"):
        PipelineConfig(
            mode=PipelineMode.SHADER_ONLY,
            source=FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=1),
            upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
        )


def test_compare_modes_returns_report(synthetic_directory: Path, tmp_path: Path) -> None:
    source = FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=4)
    baseline = PipelineConfig(
        mode=PipelineMode.BASELINE,
        source=source,
        upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
    )
    temporal = PipelineConfig(
        mode=PipelineMode.TEMPORAL_ONLY,
        source=source,
        accumulation=AccumulationConfig(strategy=AccumulationStrategy.MEAN, frame_count=4),
        upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
    )

    report = compare_modes([baseline, temporal], tmp_path / "compare", PrimaryMetric.PSNR)
    assert len(report.entries) == 2
    assert report.primary_metric == PrimaryMetric.BRISQUE
    assert report.best_mode in {PipelineMode.BASELINE, PipelineMode.TEMPORAL_ONLY}


def test_run_pipeline_baseline_ignores_restoration(synthetic_directory: Path, tmp_path: Path) -> None:
    config = PipelineConfig(
        mode=PipelineMode.BASELINE,
        source=FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=1),
        restoration=RestorationConfig(
            enabled=True,
            deblur_method=DeblurMethod.WIENER,
            fft_enhance=FFTEnhanceMethod.HIGH_BOOST,
            psf_estimation=PSFEstimationMethod.GAUSSIAN,
        ),
        upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
    )

    result = run_pipeline(config, output_dir=tmp_path / "baseline")
    assert result.restoration_result is None


def test_run_pipeline_mfsr_neural_matches_requested_output_size(
    synthetic_directory: Path,
    dummy_model_path: str,
    tmp_path: Path,
) -> None:
    config = PipelineConfig(
        mode=PipelineMode.MFSR_NEURAL,
        source=FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=4),
        accumulation=AccumulationConfig(strategy=AccumulationStrategy.SUBPIXEL, frame_count=4),
        upscale=UpscaleConfig(method=UpscaleMethod.REAL_ESRGAN, scale_factor=2, model_path=dummy_model_path),
    )

    result = run_pipeline(config, output_dir=tmp_path / "mfsr-neural")
    assert result.upscale_result.image.shape[:2] == (128, 128)


# [PL_PO Phase 4] [SP_PO_01_11] Pipeline timing report (Level 0.5 measurability)
def test_run_pipeline_emits_timing_report(synthetic_directory: Path, tmp_path: Path) -> None:
    config = PipelineConfig(
        mode=PipelineMode.TEMPORAL_ONLY,
        source=FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=4),
        accumulation=AccumulationConfig(strategy=AccumulationStrategy.MEAN, frame_count=4),
        upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
    )
    result = run_pipeline(config, output_dir=tmp_path / "timing")
    assert result.timing is not None
    seen = {t.stage for t in result.timing.stages}
    assert PipelineStage.MOTION in seen
    assert PipelineStage.ACCUMULATION in seen
    assert PipelineStage.UPSCALE in seen
    assert result.timing.total_ms >= 0.0
    assert all(t.compute_ms >= 0.0 and t.total_ms >= 0.0 for t in result.timing.stages)
    # Default (no optimization) → accumulation runs on plain CPU, serial.
    acc = next(t for t in result.timing.stages if t.stage == PipelineStage.ACCUMULATION)
    assert acc.backend == StageBackend.CPU
    assert acc.grain == ParallelGrain.OFF
    # CPU run: no GPU transfers/readbacks.
    assert result.timing.total_transfer_ms == 0.0
    assert result.timing.upload_count == 0 and result.timing.readback_count == 0


def test_run_pipeline_timing_marks_parallel_accumulation(synthetic_directory: Path, tmp_path: Path) -> None:
    config = PipelineConfig(
        mode=PipelineMode.TEMPORAL_ONLY,
        source=FrameSourceConfig(type=FrameSourceType.DIRECTORY, directory_path=str(synthetic_directory), max_frames=4),
        accumulation=AccumulationConfig(strategy=AccumulationStrategy.MEAN, frame_count=4),
        upscale=UpscaleConfig(method=UpscaleMethod.BICUBIC, scale_factor=2),
        optimization=OptimizationConfig(
            cpu_parallelism=CpuParallelismConfig(
                enabled=True, default_grain=ParallelGrain.TILE, min_parallel_pixels=0
            )
        ),
    )
    result = run_pipeline(config, output_dir=tmp_path / "timing-parallel")
    assert result.timing is not None
    acc = next(t for t in result.timing.stages if t.stage == PipelineStage.ACCUMULATION)
    assert acc.backend == StageBackend.CPU_PARALLEL
    assert acc.grain == ParallelGrain.TILE
