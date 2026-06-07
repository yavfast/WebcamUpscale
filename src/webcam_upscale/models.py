from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .utils import redact_stream_url


class ModelBase(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, validate_assignment=True)


class FrameSourceType(str, Enum):
    CAMERA = "CAMERA"
    IP_CAMERA = "IP_CAMERA"
    FILE = "FILE"
    DIRECTORY = "DIRECTORY"


class MotionMethod(str, Enum):
    MAE = "MAE"
    SSIM = "SSIM"


class MotionClass(str, Enum):
    STATIC = "STATIC"
    SHIFTED = "SHIFTED"
    LOCAL_MOTION = "LOCAL_MOTION"


class AccumulationStrategy(str, Enum):
    MEAN = "MEAN"
    MEDIAN = "MEDIAN"
    WEIGHTED = "WEIGHTED"
    SUBPIXEL = "SUBPIXEL"


class SubpixelFusion(str, Enum):
    MEAN = "MEAN"
    MEDIAN = "MEDIAN"
    GEOMETRIC = "GEOMETRIC"
    MAX_OF_MIN = "MAX_OF_MIN"
    IBP = "IBP"


class NoiseEstimation(str, Enum):
    MAD = "MAD"
    STD = "STD"
    NONE = "NONE"


class UpscaleMethod(str, Enum):
    BICUBIC = "BICUBIC"
    REAL_ESRGAN = "REAL_ESRGAN"
    SWINIR = "SWINIR"
    HAT = "HAT"
    MFSR = "MFSR"
    FSR_COMPAT = "FSR_COMPAT"
    FSRCNNX_COMPAT = "FSRCNNX_COMPAT"
    VSR_COMPAT = "VSR_COMPAT"


class DeviceType(str, Enum):
    CPU = "CPU"
    GPU = "GPU"


class ShaderRuntimeType(str, Enum):
    AUTO = "AUTO"
    COMPAT = "COMPAT"
    OPENGL_GLSL = "OPENGL_GLSL"
    VULKAN_WGPU = "VULKAN_WGPU"


NEURAL_UPSCALE_METHODS = frozenset(
    {
        UpscaleMethod.REAL_ESRGAN,
        UpscaleMethod.SWINIR,
        UpscaleMethod.HAT,
    }
)

SHADER_UPSCALE_METHODS = frozenset(
    {
        UpscaleMethod.FSR_COMPAT,
        UpscaleMethod.FSRCNNX_COMPAT,
        UpscaleMethod.VSR_COMPAT,
    }
)


def is_neural_upscale_method(method: UpscaleMethod) -> bool:
    return method in NEURAL_UPSCALE_METHODS


def is_shader_upscale_method(method: UpscaleMethod) -> bool:
    return method in SHADER_UPSCALE_METHODS


class DeblurMethod(str, Enum):
    NONE = "NONE"
    WIENER = "WIENER"
    RICHARDSON_LUCY = "RICHARDSON_LUCY"
    BLIND = "BLIND"
    NAFNET = "NAFNET"
    RESTORMER = "RESTORMER"


class FFTEnhanceMethod(str, Enum):
    NONE = "NONE"
    HIGH_BOOST = "HIGH_BOOST"
    HOMOMORPHIC = "HOMOMORPHIC"
    BANDPASS = "BANDPASS"


class PSFEstimationMethod(str, Enum):
    NONE = "NONE"
    FFT_AUTO = "FFT_AUTO"
    GAUSSIAN = "GAUSSIAN"
    DISK = "DISK"
    BLIND = "BLIND"


class BlurType(str, Enum):
    GAUSSIAN = "GAUSSIAN"
    DISK = "DISK"
    MOTION = "MOTION"
    UNKNOWN = "UNKNOWN"


# [SP_WUS_01_28] StreamAccumulationStrategy
class StreamAccumulationStrategy(str, Enum):
    EMA = "EMA"
    ROLLING_MEAN = "ROLLING_MEAN"
    ROLLING_WEIGHTED = "ROLLING_WEIGHTED"
    ROLLING_SUBPIXEL = "ROLLING_SUBPIXEL"


# [SP_TAC_01_04] EmaThresholdMode — how the adaptive gate applies past its threshold
class EmaThresholdMode(str, Enum):
    HARD = "HARD"  # Δ>thr → take raw + reset state (gain g = step)
    SOFT = "SOFT"  # Δ>thr → ramp the effective α up (gain g = clamp(Δ/thr−1, 0, 1))


# [SP_WUS_01_25] AICorrectionModelType
class AICorrectionModelType(str, Enum):
    GENERAL_ENHANCE = "GENERAL_ENHANCE"
    DENOISE = "DENOISE"
    FACE_RESTORE = "FACE_RESTORE"
    ARTIFACT_REMOVE = "ARTIFACT_REMOVE"


# [SP_WUS_01_23] FFTFilterMethod — without NONE (enabled flag controls skip)
class FFTFilterMethod(str, Enum):
    HIGH_BOOST = "HIGH_BOOST"
    HOMOMORPHIC = "HOMOMORPHIC"
    BANDPASS = "BANDPASS"


# [SP_SND_01_01] DefectType — classification of defective pixel
class DefectType(str, Enum):
    HOT = "HOT"
    DEAD = "DEAD"
    STUCK = "STUCK"
    RTS = "RTS"


# [SP_SND_01_02] NoiseCorrectionMethod
class NoiseCorrectionMethod(str, Enum):
    ADAPTIVE_DEFECT = "ADAPTIVE_DEFECT"
    DARK_FRAME = "DARK_FRAME"
    FLAT_FIELD = "FLAT_FIELD"
    TEMPORAL_PROFILE = "TEMPORAL_PROFILE"
    BANDING_CORRECTION = "BANDING_CORRECTION"


# [SP_SND_01_03a] CameraIdSource — camera identification priority level
class CameraIdSource(str, Enum):
    SERIAL = "SERIAL"
    USB_PATH = "USB_PATH"
    FINGERPRINT = "FINGERPRINT"
    USER_ALIAS = "USER_ALIAS"
    EXIF = "EXIF"
    DIRECTORY_PATH = "DIRECTORY_PATH"


class PipelineMode(str, Enum):
    BASELINE = "BASELINE"
    SHADER_ONLY = "SHADER_ONLY"
    TEMPORAL_ONLY = "TEMPORAL_ONLY"
    TEMPORAL_SHADER = "TEMPORAL_SHADER"
    NEURAL_ONLY = "NEURAL_ONLY"
    HYBRID = "HYBRID"
    MFSR = "MFSR"
    MFSR_NEURAL = "MFSR_NEURAL"
    DEBLUR_UPSCALE = "DEBLUR_UPSCALE"
    FFT_UPSCALE = "FFT_UPSCALE"
    FULL_RESTORE = "FULL_RESTORE"


SINGLE_FRAME_PIPELINE_MODES = frozenset(
    {
        PipelineMode.BASELINE,
        PipelineMode.SHADER_ONLY,
        PipelineMode.NEURAL_ONLY,
    }
)

ACCUMULATION_PIPELINE_MODES = frozenset(
    {
        PipelineMode.TEMPORAL_ONLY,
        PipelineMode.TEMPORAL_SHADER,
        PipelineMode.HYBRID,
        PipelineMode.MFSR,
        PipelineMode.MFSR_NEURAL,
        PipelineMode.DEBLUR_UPSCALE,
        PipelineMode.FFT_UPSCALE,
        PipelineMode.FULL_RESTORE,
    }
)

RESTORATION_PIPELINE_MODES = frozenset(
    {
        PipelineMode.DEBLUR_UPSCALE,
        PipelineMode.FFT_UPSCALE,
        PipelineMode.FULL_RESTORE,
    }
)

NEURAL_PIPELINE_MODES = frozenset(
    {
        PipelineMode.NEURAL_ONLY,
        PipelineMode.HYBRID,
        PipelineMode.MFSR_NEURAL,
    }
)

SHADER_PIPELINE_MODES = frozenset(
    {
        PipelineMode.SHADER_ONLY,
        PipelineMode.TEMPORAL_SHADER,
    }
)


class PrimaryMetric(str, Enum):
    PSNR = "PSNR"
    SSIM = "SSIM"
    LPIPS = "LPIPS"
    BRISQUE = "BRISQUE"
    NIQE = "NIQE"


class PowerLineFrequency(str, Enum):
    DISABLED = "DISABLED"
    HZ_50 = "50HZ"
    HZ_60 = "60HZ"


class Frame(ModelBase):
    pixels: np.ndarray
    width: int
    height: int
    channels: int
    timestamp: float
    source_id: str

    @field_validator("pixels", mode="before")
    @classmethod
    def validate_pixels(cls, value: Any) -> np.ndarray:
        array = np.asarray(value)
        if array.ndim not in (2, 3):
            raise ValueError("pixels must be 2D or 3D")
        if array.ndim == 2:
            array = array[..., np.newaxis]
        if array.shape[2] not in (1, 3):
            raise ValueError("channels must be 1 or 3")
        if array.dtype not in (np.uint8, np.float32):
            if np.issubdtype(array.dtype, np.floating):
                array = array.astype(np.float32)
            else:
                raise ValueError("pixels dtype must be uint8 or float32")
        return array

    @model_validator(mode="after")
    def validate_frame(self) -> "Frame":
        if self.width <= 0 or self.height <= 0:
            raise ValueError("width and height must be positive")
        if self.channels not in (1, 3):
            raise ValueError("channels must be 1 or 3")
        if self.timestamp < 0:
            raise ValueError("timestamp must be >= 0")
        if not self.source_id:
            raise ValueError("source_id must be non-empty")
        if self.pixels.shape != (self.height, self.width, self.channels):
            raise ValueError("pixels shape must match height/width/channels")
        return self

    @classmethod
    def from_array(cls, pixels: np.ndarray, timestamp: float, source_id: str) -> "Frame":
        array = np.asarray(pixels)
        if array.ndim == 2:
            array = array[..., np.newaxis]
        return cls(
            pixels=array,
            width=array.shape[1],
            height=array.shape[0],
            channels=array.shape[2],
            timestamp=timestamp,
            source_id=source_id,
        )


class FrameBuffer(ModelBase):
    frames: list[Frame] = Field(default_factory=list)
    max_size: int = 30
    reference_frame: Frame | None = None

    @model_validator(mode="after")
    def validate_buffer(self) -> "FrameBuffer":
        if not 1 <= self.max_size <= 1000:
            raise ValueError("max_size must be between 1 and 1000")
        if self.frames:
            width = self.frames[0].width
            height = self.frames[0].height
            channels = self.frames[0].channels
            for frame in self.frames:
                if (frame.width, frame.height, frame.channels) != (width, height, channels):
                    raise ValueError("all frames in buffer must have equal dimensions")
        if self.reference_frame and self.frames:
            first = self.frames[0]
            if (
                self.reference_frame.width,
                self.reference_frame.height,
                self.reference_frame.channels,
            ) != (first.width, first.height, first.channels):
                raise ValueError("reference_frame must match buffered frame dimensions")
        if len(self.frames) > self.max_size:
            self.frames = self.frames[-self.max_size :]
        return self

    def add_frame(self, frame: Frame) -> None:
        if self.frames:
            first = self.frames[0]
            if (frame.width, frame.height, frame.channels) != (first.width, first.height, first.channels):
                raise ValueError("frame dimensions must match buffer dimensions")
        self.frames.append(frame)
        if len(self.frames) > self.max_size:
            self.frames.pop(0)


class MotionResult(ModelBase):
    motion_class: MotionClass
    score: float
    threshold: float
    method: MotionMethod
    displacement: tuple[float, float] | None = None
    overlap_roi: tuple[int, int, int, int] | None = None
    overlap_ratio: float | None = None
    static_mask: np.ndarray | None = None
    static_ratio: float | None = None

    @field_validator("static_mask", mode="before")
    @classmethod
    def validate_static_mask(cls, value: Any) -> np.ndarray | None:
        if value is None:
            return None
        array = np.asarray(value, dtype=bool)
        if array.ndim != 2:
            raise ValueError("static_mask must be 2D")
        return array

    @model_validator(mode="after")
    def validate_motion_result(self) -> "MotionResult":
        if self.score < 0 or self.threshold <= 0:
            raise ValueError("score must be >= 0 and threshold > 0")
        if self.motion_class == MotionClass.STATIC:
            if any(
                value is not None
                for value in (self.displacement, self.overlap_roi, self.overlap_ratio, self.static_mask, self.static_ratio)
            ):
                raise ValueError("STATIC motion must not contain shift or mask data")
        if self.motion_class == MotionClass.SHIFTED:
            if self.displacement is None or self.overlap_roi is None or self.overlap_ratio is None:
                raise ValueError("SHIFTED motion requires displacement and overlap")
            if self.static_mask is not None or self.static_ratio is not None:
                raise ValueError("SHIFTED motion cannot contain static mask")
        if self.motion_class == MotionClass.LOCAL_MOTION:
            if self.static_mask is None or self.static_ratio is None:
                raise ValueError("LOCAL_MOTION requires static mask and ratio")
            if self.displacement is not None or self.overlap_roi is not None or self.overlap_ratio is not None:
                raise ValueError("LOCAL_MOTION cannot contain shift data")
        return self


class AccumulationConfig(ModelBase):
    strategy: AccumulationStrategy = AccumulationStrategy.MEAN
    frame_count: int = 16
    noise_estimation: NoiseEstimation = NoiseEstimation.NONE
    subpixel_fusion: SubpixelFusion = SubpixelFusion.MEAN

    @model_validator(mode="after")
    def validate_accumulation(self) -> "AccumulationConfig":
        if not 2 <= self.frame_count <= 1000:
            raise ValueError("frame_count must be between 2 and 1000")
        if self.strategy == AccumulationStrategy.WEIGHTED and self.noise_estimation == NoiseEstimation.NONE:
            raise ValueError("WEIGHTED accumulation requires noise_estimation")
        return self


class AccumulationResult(ModelBase):
    image: np.ndarray
    frame_count: int
    strategy: AccumulationStrategy
    offsets: list[tuple[float, float]] | None = None

    @field_validator("image", mode="before")
    @classmethod
    def validate_accumulated_image(cls, value: Any) -> np.ndarray:
        array = np.asarray(value)
        if not np.issubdtype(array.dtype, np.floating):
            array = array.astype(np.float32)
        return np.clip(array.astype(np.float32), 0.0, 1.0)

    @model_validator(mode="after")
    def validate_accumulation_result(self) -> "AccumulationResult":
        if self.frame_count < 1:
            raise ValueError("frame_count must be >= 1")
        if self.strategy == AccumulationStrategy.SUBPIXEL and not self.offsets:
            raise ValueError("SUBPIXEL accumulation requires offsets")
        if self.strategy != AccumulationStrategy.SUBPIXEL and self.offsets is not None:
            raise ValueError("offsets are only valid for SUBPIXEL accumulation")
        return self


class UpscaleConfig(ModelBase):
    method: UpscaleMethod = UpscaleMethod.BICUBIC
    scale_factor: int = 4
    model_path: str | None = None
    device: DeviceType = DeviceType.CPU
    shader_sharpness: float | None = None
    shader_denoise: bool = True
    shader_runtime: ShaderRuntimeType = ShaderRuntimeType.AUTO
    allow_shader_fallback: bool = True

    @model_validator(mode="after")
    def validate_upscale_config(self) -> "UpscaleConfig":
        if self.scale_factor not in (2, 4):
            raise ValueError("scale_factor must be 2 or 4")
        if is_neural_upscale_method(self.method):
            if not self.model_path:
                raise ValueError("model_path is required for neural upscale methods")
            if not Path(self.model_path).exists():
                raise ValueError("model_path must exist for neural upscale methods")
        if is_shader_upscale_method(self.method) and self.shader_sharpness is not None:
            if not 0.0 <= self.shader_sharpness <= 2.0:
                raise ValueError("shader_sharpness must be in [0, 2]")
        return self


class UpscaleResult(ModelBase):
    image: np.ndarray
    scale_factor: int
    method: UpscaleMethod
    processing_time_sec: float

    @field_validator("image", mode="before")
    @classmethod
    def validate_upscaled_image(cls, value: Any) -> np.ndarray:
        return np.clip(np.asarray(value).astype(np.float32), 0.0, 1.0)

    @model_validator(mode="after")
    def validate_upscale_result(self) -> "UpscaleResult":
        if self.scale_factor not in (2, 4):
            raise ValueError("scale_factor must be 2 or 4")
        if self.processing_time_sec < 0:
            raise ValueError("processing_time_sec must be >= 0")
        return self


class RestorationConfig(ModelBase):
    enabled: bool = False
    deblur_method: DeblurMethod = DeblurMethod.NONE
    fft_enhance: FFTEnhanceMethod = FFTEnhanceMethod.NONE
    psf_estimation: PSFEstimationMethod = PSFEstimationMethod.NONE
    psf_kernel_size: int = 15
    psf_sigma: float = 2.0
    psf_radius: float = 5.0
    wiener_snr: float = 30.0
    # [C_DBL_03] Richardson-Lucy uses adaptive auto-stop (Khetkeeree 2020): rl_max_iterations
    # is the safety cap; rl_alpha weights the noise-amplification penalty in the stopping
    # criterion (higher → earlier/more conservative stop). See SP_DBL_01_01.
    rl_max_iterations: int = 50
    rl_alpha: float = 4.0
    deblur_model_path: str | None = None
    high_boost_factor: float = 1.5
    homomorphic_gamma_l: float = 0.5
    homomorphic_gamma_h: float = 2.0
    bandpass_low_cutoff: float = 0.05
    bandpass_high_cutoff: float = 0.8
    device: DeviceType = DeviceType.CPU

    @model_validator(mode="after")
    def validate_restoration_config(self) -> "RestorationConfig":
        if self.psf_kernel_size < 3 or self.psf_kernel_size > 51 or self.psf_kernel_size % 2 == 0:
            raise ValueError("psf_kernel_size must be an odd integer between 3 and 51")
        if self.psf_sigma <= 0 or self.psf_radius <= 0:
            raise ValueError("psf_sigma and psf_radius must be > 0")
        if self.wiener_snr <= 0 or not 2 <= self.rl_max_iterations <= 500:
            raise ValueError("invalid Wiener SNR or Richardson-Lucy max iterations")
        if self.rl_alpha <= 0:
            raise ValueError("rl_alpha must be > 0")
        if self.high_boost_factor <= 1.0:
            raise ValueError("high_boost_factor must be > 1.0")
        if not 0.0 < self.bandpass_low_cutoff < self.bandpass_high_cutoff < 1.0:
            raise ValueError("bandpass cutoffs must satisfy 0 < low < high < 1")
        if not 0.0 < self.homomorphic_gamma_l < self.homomorphic_gamma_h:
            raise ValueError("homomorphic gamma values must satisfy 0 < gamma_l < gamma_h")
        if self.deblur_method in {DeblurMethod.WIENER, DeblurMethod.RICHARDSON_LUCY} and self.psf_estimation == PSFEstimationMethod.NONE:
            raise ValueError("PSF estimation must be configured for Wiener and Richardson-Lucy")
        if self.deblur_method in {DeblurMethod.NAFNET, DeblurMethod.RESTORMER}:
            if not self.deblur_model_path:
                raise ValueError("deblur_model_path is required for neural deblur methods")
            if not Path(self.deblur_model_path).exists():
                raise ValueError("deblur_model_path must exist for neural deblur methods")
        return self


class FocusMeasure(ModelBase):
    score: float
    high_freq_energy: float
    total_energy: float
    is_in_focus: bool

    @model_validator(mode="after")
    def validate_focus_measure(self) -> "FocusMeasure":
        if self.total_energy <= 0:
            raise ValueError("total_energy must be > 0")
        if self.high_freq_energy < 0 or self.high_freq_energy > self.total_energy:
            raise ValueError("high_freq_energy must be within [0, total_energy]")
        if not 0.0 <= self.score <= 1.0:
            raise ValueError("score must be in [0, 1]")
        return self


class PSFEstimate(ModelBase):
    kernel: np.ndarray
    kernel_size: int
    estimation_method: PSFEstimationMethod
    blur_type: BlurType = BlurType.UNKNOWN
    estimated_radius: float | None = None

    @field_validator("kernel", mode="before")
    @classmethod
    def validate_kernel(cls, value: Any) -> np.ndarray:
        kernel = np.asarray(value, dtype=np.float32)
        return kernel

    @model_validator(mode="after")
    def validate_psf(self) -> "PSFEstimate":
        if self.kernel_size < 3 or self.kernel_size % 2 == 0:
            raise ValueError("kernel_size must be odd and >= 3")
        if self.kernel.shape != (self.kernel_size, self.kernel_size):
            raise ValueError("kernel shape must match kernel_size")
        total = float(self.kernel.sum())
        if not np.isfinite(total) or total <= 0:
            raise ValueError("kernel must have positive finite sum")
        normalized = (self.kernel / total).astype(np.float32)
        if np.any(normalized < 0):
            raise ValueError("kernel values must be non-negative")
        object.__setattr__(self, "kernel", normalized)
        return self


class RestorationResult(ModelBase):
    image: np.ndarray
    deblur_method: DeblurMethod
    fft_method: FFTEnhanceMethod
    psf_estimate: PSFEstimate | None = None
    focus_before: FocusMeasure
    focus_after: FocusMeasure
    processing_time_sec: float

    @field_validator("image", mode="before")
    @classmethod
    def validate_restored_image(cls, value: Any) -> np.ndarray:
        return np.clip(np.asarray(value).astype(np.float32), 0.0, 1.0)

    @model_validator(mode="after")
    def validate_restoration_result(self) -> "RestorationResult":
        if self.processing_time_sec < 0:
            raise ValueError("processing_time_sec must be >= 0")
        return self


class QualityMetrics(ModelBase):
    psnr: float | None = None
    ssim: float | None = None
    lpips: float | None = None
    brisque: float | None = None
    niqe: float | None = None

    @model_validator(mode="after")
    def validate_quality_metrics(self) -> "QualityMetrics":
        if all(value is None for value in (self.psnr, self.ssim, self.lpips, self.brisque, self.niqe)):
            raise ValueError("at least one metric must be provided")
        return self


class FrameSourceConfig(ModelBase):
    type: FrameSourceType
    camera_index: int = 0
    stream_url: str | None = None
    file_path: str | None = None
    directory_path: str | None = None
    max_frames: int = 100
    fps_limit: float | None = None
    connection_timeout_sec: float = 10.0

    @model_validator(mode="after")
    def validate_source(self) -> "FrameSourceConfig":
        if not 1 <= self.max_frames <= 10000:
            raise ValueError("max_frames must be between 1 and 10000")
        if self.fps_limit is not None and self.fps_limit <= 0:
            raise ValueError("fps_limit must be > 0")
        if self.connection_timeout_sec <= 0:
            raise ValueError("connection_timeout_sec must be > 0")
        if self.type == FrameSourceType.CAMERA and self.camera_index < 0:
            raise ValueError("camera_index must be >= 0")
        if self.type == FrameSourceType.IP_CAMERA:
            if not self.stream_url:
                raise ValueError("stream_url is required for IP_CAMERA")
            if not self.stream_url.startswith(("rtsp://", "http://")):
                raise ValueError("stream_url must start with rtsp:// or http://")
        if self.type == FrameSourceType.FILE:
            if not self.file_path:
                raise ValueError("file_path is required for FILE")
            if not Path(self.file_path).exists():
                raise ValueError("file_path must exist")
        if self.type == FrameSourceType.DIRECTORY:
            if not self.directory_path:
                raise ValueError("directory_path is required for DIRECTORY")
            if not Path(self.directory_path).is_dir():
                raise ValueError("directory_path must exist and be a directory")
        return self

    def redacted_stream_url(self) -> str | None:
        return redact_stream_url(self.stream_url)


class CameraConfig(ModelBase):
    # [SP_WUS_01_16] Camera configuration with fixed and adaptive modes
    enabled: bool = True
    adaptive: bool = False
    target_brightness: int = 120
    adaptation_interval_sec: float = 5.0
    brightness_change_threshold: float = 0.15
    sharpness: int | None = 1
    contrast: int | None = None
    brightness: int | None = None
    gain: int | None = 0
    saturation: int | None = None
    gamma: int | None = None
    resolution_width: int | None = None
    resolution_height: int | None = None
    backlight_compensation: int | None = None
    power_line_frequency: PowerLineFrequency | None = None

    @model_validator(mode="after")
    def validate_camera_config(self) -> "CameraConfig":
        if self.resolution_width is not None and self.resolution_width <= 0:
            raise ValueError("resolution_width must be > 0")
        if self.resolution_height is not None and self.resolution_height <= 0:
            raise ValueError("resolution_height must be > 0")
        if not 40 <= self.target_brightness <= 220:
            raise ValueError("target_brightness must be between 40 and 220")
        if self.adaptation_interval_sec < 1.0:
            raise ValueError("adaptation_interval_sec must be >= 1.0")
        if not 0.0 < self.brightness_change_threshold < 1.0:
            raise ValueError("brightness_change_threshold must be in (0.0, 1.0)")
        return self


class CameraControlInfo(ModelBase):
    name: str
    min_value: int
    max_value: int
    step: int = 1
    default_value: int
    current_value: int
    # [C_CAM Phase 10] full V4L2 control enumeration
    control_type: str = "int"          # "int" | "menu" | "bool"
    menu_items: dict[int, str] | None = None   # {value: label} for menu controls
    active: bool = True                # False → control reported inactive (e.g. exposure under auto)

    @model_validator(mode="after")
    def validate_control(self) -> "CameraControlInfo":
        if not self.name:
            raise ValueError("name must be non-empty")
        if self.max_value < self.min_value:
            raise ValueError("max_value must be >= min_value")
        if self.step <= 0:
            raise ValueError("step must be > 0")
        if self.control_type not in ("int", "menu", "bool"):
            raise ValueError("control_type must be int | menu | bool")
        if not self.min_value <= self.default_value <= self.max_value:
            raise ValueError("default_value must be within range")
        if not self.min_value <= self.current_value <= self.max_value:
            raise ValueError("current_value must be within range")
        return self


class CameraCapabilities(ModelBase):
    camera_index: int
    camera_name: str
    supported_resolutions: list[tuple[int, int]]
    controls: list[CameraControlInfo]

    @model_validator(mode="after")
    def validate_capabilities(self) -> "CameraCapabilities":
        if self.camera_index < 0:
            raise ValueError("camera_index must be >= 0")
        if not self.camera_name:
            raise ValueError("camera_name must be non-empty")
        if not self.supported_resolutions:
            raise ValueError("supported_resolutions must be non-empty")
        return self


# [SP_CAM_01_04] SceneAnalysis — metrics collected from sample frames for downstream stages
class SceneAnalysis(ModelBase):
    mean_brightness: float
    median_brightness: float
    luma_stddev: float
    hist_start: int
    hist_end: int
    clip_low: float
    clip_high: float
    dynamic_range: float
    luma_entropy: float = 0.0   # [C_CAM_04_03] Shannon entropy of luminance histogram (0..8)
    sat_percentiles: tuple[float, float, float]
    sat_flatness: float
    sat_entropy: float
    sat_peak_ratio: float
    colorfulness: float
    backlight_ratio: float
    estimated_noise_level: float
    color_cast: tuple[float, float]
    num_frames_analyzed: int

    @model_validator(mode="after")
    def validate_scene_analysis(self) -> "SceneAnalysis":
        if not 0.0 <= self.mean_brightness <= 255.0:
            raise ValueError("mean_brightness must be in [0, 255]")
        if not 0.0 <= self.median_brightness <= 255.0:
            raise ValueError("median_brightness must be in [0, 255]")
        if not 0.0 <= self.luma_stddev <= 128.0:
            raise ValueError("luma_stddev must be in [0, 128]")
        if not 0 <= self.hist_start <= 255:
            raise ValueError("hist_start must be in [0, 255]")
        if not 0 <= self.hist_end <= 255:
            raise ValueError("hist_end must be in [0, 255]")
        if not 0.0 <= self.clip_low <= 1.0:
            raise ValueError("clip_low must be in [0, 1]")
        if not 0.0 <= self.clip_high <= 1.0:
            raise ValueError("clip_high must be in [0, 1]")
        if not 0.0 <= self.dynamic_range <= 1.0:
            raise ValueError("dynamic_range must be in [0, 1]")
        if not 0.0 <= self.luma_entropy <= 8.0:
            raise ValueError("luma_entropy must be in [0, 8]")
        sp5, sp50, sp95 = self.sat_percentiles
        if not (sp5 <= sp50 <= sp95):
            raise ValueError("sat_percentiles must be monotonically non-decreasing")
        if not 0.0 <= self.sat_flatness <= 1.0:
            raise ValueError("sat_flatness must be in [0, 1]")
        if not 0.0 <= self.sat_entropy <= 8.0:
            raise ValueError("sat_entropy must be in [0, 8]")
        if self.sat_peak_ratio < 1.0:
            raise ValueError("sat_peak_ratio must be >= 1.0")
        if self.colorfulness < 0.0:
            raise ValueError("colorfulness must be >= 0")
        if self.backlight_ratio <= 0.0:
            raise ValueError("backlight_ratio must be > 0")
        if not 0.0 <= self.estimated_noise_level <= 1.0:
            raise ValueError("estimated_noise_level must be in [0, 1]")
        if self.num_frames_analyzed < 1:
            raise ValueError("num_frames_analyzed must be >= 1")
        return self


class ComparisonEntry(ModelBase):
    mode: PipelineMode
    metrics: QualityMetrics
    processing_time_sec: float
    output_image_path: str

    @model_validator(mode="after")
    def validate_comparison_entry(self) -> "ComparisonEntry":
        if self.processing_time_sec < 0:
            raise ValueError("processing_time_sec must be >= 0")
        if not self.output_image_path:
            raise ValueError("output_image_path must be non-empty")
        return self


class ComparisonReport(ModelBase):
    entries: list[ComparisonEntry]
    input_description: str
    primary_metric: PrimaryMetric = PrimaryMetric.PSNR
    best_mode: PipelineMode

    @model_validator(mode="after")
    def validate_comparison_report(self) -> "ComparisonReport":
        if len(self.entries) < 2:
            raise ValueError("comparison report requires at least two entries")
        if not self.input_description:
            raise ValueError("input_description must be non-empty")
        modes = [entry.mode for entry in self.entries]
        if len(set(modes)) != len(modes):
            raise ValueError("comparison report modes must be unique")
        if self.best_mode not in modes:
            raise ValueError("best_mode must be present in report entries")
        return self


# [SP_WUS_01_21] PreCorrectionConfig — software pre-correction stage [2]
class PreCorrectionConfig(ModelBase):
    enabled: bool = False
    noise_detection: NoiseDetectionConfig | None = None
    # [C_PCR_03_01b] gamma_correction is the master toggle for the ADAPTIVE TONE CURVE
    # (grounded midtone gamma p=ln(t)/ln(m) + sine inverse-S). Bounded operator —
    # fixed points T(0)=0,T(1)=1, never forces pixels to the extremes.
    gamma_correction: bool = True
    tone_target: float = 0.45          # target mean luminance the curve drives toward
    tone_strength: float = 0.7         # damping of midtone gamma toward identity (s)
    tone_compression: float = 0.5      # max sine inverse-S amplitude (lift shadows / compress highlights)
    gamma_target: float = 1.0          # manual extra gamma folded into the curve (1.0 = none)
    white_balance: bool = True
    wb_strength: float = 0.7           # log-domain WB gain damping: g_eff = g_full**s
    wb_gain_limit: float = 2.0         # clamp gains to [1/limit, limit] before luma-preserving renorm
    auto_levels: bool = False
    levels_clip_percent: float = 0.5
    levels_strength: float = 0.7       # blend toward stretched: (1-s)*x + s*stretched
    levels_max_gain: float = 3.0       # cap on stretch amplification (low-contrast guard)
    levels_headroom: float = 0.02      # map to [headroom, 1-headroom], not pure 0/1
    exposure_compensation: float = 0.0
    highlight_knee: float = 0.8        # inverse-exp soft-shoulder knee for exposure highlights
    # [C_PCR] Correction PARAMETERS (WB per-channel mean, tone mean/edge fractions, auto-levels
    # percentiles) are global statistics — estimated on a strided subsample `result[::N,::N]`
    # for ~N²× cheaper reductions/percentiles. The correction itself still applies to every
    # pixel. 1 = full image (no subsampling); 8 = 1/64 of pixels (default).
    param_sample_step: int = 8

    @model_validator(mode="after")
    def validate_pre_correction(self) -> "PreCorrectionConfig":
        if not 0.1 <= self.gamma_target <= 5.0:
            raise ValueError("gamma_target must be in [0.1, 5.0]")
        if not 0.0 < self.levels_clip_percent < 5.0:
            raise ValueError("levels_clip_percent must be in (0.0, 5.0)")
        if not -2.0 <= self.exposure_compensation <= 2.0:
            raise ValueError("exposure_compensation must be in [-2.0, 2.0]")
        if not 0.05 < self.tone_target < 0.95:
            raise ValueError("tone_target must be in (0.05, 0.95)")
        for name in ("tone_strength", "tone_compression", "wb_strength", "levels_strength"):
            v = getattr(self, name)
            if not 0.0 <= v <= 1.0:
                raise ValueError(f"{name} must be in [0.0, 1.0]")
        if not 1.0 <= self.wb_gain_limit <= 8.0:
            raise ValueError("wb_gain_limit must be in [1.0, 8.0]")
        if not 1.0 <= self.levels_max_gain <= 20.0:
            raise ValueError("levels_max_gain must be in [1.0, 20.0]")
        if not 0.0 <= self.levels_headroom <= 0.2:
            raise ValueError("levels_headroom must be in [0.0, 0.2]")
        if not 0.5 <= self.highlight_knee < 1.0:
            raise ValueError("highlight_knee must be in [0.5, 1.0)")
        if self.param_sample_step < 1:
            raise ValueError("param_sample_step must be >= 1")
        return self


# [SP_WUS_01_22] PreCorrectionResult
class PreCorrectionResult(ModelBase):
    image: np.ndarray
    applied_gamma: float | None = None
    white_balance_gains: tuple[float, float, float] | None = None
    noise_result: NoiseDetectionResult | None = None
    processing_time_sec: float

    @field_validator("image", mode="before")
    @classmethod
    def validate_image(cls, value: Any) -> np.ndarray:
        return np.clip(np.asarray(value).astype(np.float32), 0.0, 1.0)

    @model_validator(mode="after")
    def validate_result(self) -> "PreCorrectionResult":
        if self.processing_time_sec < 0:
            raise ValueError("processing_time_sec must be >= 0")
        if self.applied_gamma is not None and self.applied_gamma <= 0:
            raise ValueError("applied_gamma must be > 0")
        return self


# [SP_SND_01_03] CameraIdentity — unique camera identifier for profile binding
class CameraIdentity(ModelBase):
    camera_id: str
    id_source: CameraIdSource
    serial_number: str | None = None
    vendor_id: str | None = None
    product_id: str | None = None
    bus_path: str | None = None
    camera_name: str
    resolution: tuple[int, int]

    @model_validator(mode="after")
    def validate_identity(self) -> "CameraIdentity":
        if not self.camera_id:
            raise ValueError("camera_id must be non-empty")
        if not self.camera_name:
            raise ValueError("camera_name must be non-empty")
        if self.id_source == CameraIdSource.SERIAL and not self.serial_number:
            raise ValueError("serial_number required for SERIAL id_source")
        if self.id_source == CameraIdSource.USB_PATH:
            if not self.vendor_id or not self.product_id:
                raise ValueError("vendor_id and product_id required for USB_PATH id_source")
        return self


# [SP_SND_01_04] DefectMap — per-channel binary defect mask
class DefectMap(ModelBase):
    mask: np.ndarray
    defect_count: int
    per_channel_count: tuple[int, ...]
    defect_types: dict[DefectType, int] = Field(default_factory=dict)
    source_method: NoiseCorrectionMethod | None = None
    created: str

    @field_validator("mask", mode="before")
    @classmethod
    def validate_mask(cls, value: Any) -> np.ndarray:
        return np.asarray(value, dtype=bool)

    @model_validator(mode="after")
    def validate_defect_map(self) -> "DefectMap":
        if self.mask.ndim != 3:
            raise ValueError("mask must be 3D (H, W, C)")
        if self.mask.shape[2] not in (1, 3):
            raise ValueError("mask channels must be 1 or 3")
        if self.defect_count < 0:
            raise ValueError("defect_count must be >= 0")
        return self


# [SP_SND_01_05] DarkFrameData — dark frame calibration result
class DarkFrameData(ModelBase):
    dark_frame: np.ndarray
    frame_count: int
    hot_pixels: DefectMap
    mean_dark_level: float
    max_dark_level: float
    exposure_info: str | None = None
    calibrated_at: str

    @field_validator("dark_frame", mode="before")
    @classmethod
    def validate_dark_frame(cls, value: Any) -> np.ndarray:
        return np.asarray(value, dtype=np.float32)

    @model_validator(mode="after")
    def validate_dark_data(self) -> "DarkFrameData":
        if self.frame_count < 16:
            raise ValueError("frame_count must be >= 16")
        if self.mean_dark_level < 0:
            raise ValueError("mean_dark_level must be >= 0")
        return self


# [SP_SND_01_06] FlatFieldData — flat-field calibration result
class FlatFieldData(ModelBase):
    flat_field: np.ndarray
    frame_count: int
    gain_defects: DefectMap
    coefficient_of_variation: float
    calibrated_at: str

    @field_validator("flat_field", mode="before")
    @classmethod
    def validate_flat_field(cls, value: Any) -> np.ndarray:
        return np.asarray(value, dtype=np.float32)

    @model_validator(mode="after")
    def validate_flat_data(self) -> "FlatFieldData":
        if self.frame_count < 16:
            raise ValueError("frame_count must be >= 16")
        if self.coefficient_of_variation < 0:
            raise ValueError("coefficient_of_variation must be >= 0")
        return self


# [SP_SND_01_07] TemporalNoiseProfile — temporal variance for stuck/RTS detection
class TemporalNoiseProfile(ModelBase):
    variance_map: np.ndarray
    frame_count: int
    stuck_pixels: DefectMap
    rts_pixels: DefectMap
    mean_variance: float
    last_updated: str

    @field_validator("variance_map", mode="before")
    @classmethod
    def validate_variance_map(cls, value: Any) -> np.ndarray:
        return np.asarray(value, dtype=np.float32)

    @model_validator(mode="after")
    def validate_temporal(self) -> "TemporalNoiseProfile":
        if self.frame_count < 8:
            raise ValueError("frame_count must be >= 8")
        if self.mean_variance < 0:
            raise ValueError("mean_variance must be >= 0")
        return self


# [SP_SND_01_08] CalibrationProfile — full per-camera noise profile container
class CalibrationProfile(ModelBase):
    camera_id: CameraIdentity
    dark_frame: DarkFrameData | None = None
    flat_field: FlatFieldData | None = None
    temporal_profile: TemporalNoiseProfile | None = None
    adaptive_map: DefectMap | None = None
    combined_defects: DefectMap | None = None
    created: str
    updated: str
    version: int = 1

    @model_validator(mode="after")
    def validate_profile(self) -> "CalibrationProfile":
        if self.version < 1:
            raise ValueError("version must be >= 1")
        return self


# [SP_SND_01_09] NoiseDetectionConfig — noise correction stage configuration
class NoiseDetectionConfig(ModelBase):
    enabled: bool = False
    adaptive_detection: bool = True
    adaptive_window_size: int = 5
    hot_threshold: float = 5.0
    dead_threshold: float = 5.0
    dark_level: float = 0.05
    min_mad: float = 0.001
    dark_frame_subtraction: bool = False
    flat_field_correction: bool = False
    banding_correction: bool = False
    min_banding_threshold: float = 0.002
    max_banding_correction: float = 0.05
    adaptive_detection_interval: int = 10
    save_adaptive_map: bool = True
    self_healing_threshold: int = 5
    profile_path: str | None = None

    @model_validator(mode="after")
    def validate_noise_config(self) -> "NoiseDetectionConfig":
        if self.adaptive_window_size not in (3, 5):
            raise ValueError("adaptive_window_size must be 3 or 5")
        if self.hot_threshold <= 0:
            raise ValueError("hot_threshold must be > 0")
        if self.dead_threshold <= 0:
            raise ValueError("dead_threshold must be > 0")
        if not 0.0 <= self.dark_level <= 0.5:
            raise ValueError("dark_level must be in [0.0, 0.5]")
        if self.min_mad <= 0:
            raise ValueError("min_mad must be > 0")
        if self.min_banding_threshold >= self.max_banding_correction:
            raise ValueError("min_banding_threshold must be < max_banding_correction")
        if self.adaptive_detection_interval < 1:
            raise ValueError("adaptive_detection_interval must be >= 1")
        if self.self_healing_threshold < 1:
            raise ValueError("self_healing_threshold must be >= 1")
        return self


# [SP_SND_01_10] NoiseDetectionResult — detection/correction output
class NoiseDetectionResult(ModelBase):
    image: np.ndarray
    defects_found: int
    defects_corrected: int
    per_channel_defects: tuple[int, ...]
    dark_frame_applied: bool
    flat_field_applied: bool
    banding_corrected: bool
    row_banding_magnitude: float | None = None
    col_banding_magnitude: float | None = None
    processing_time_sec: float

    @field_validator("image", mode="before")
    @classmethod
    def validate_image(cls, value: Any) -> np.ndarray:
        return np.clip(np.asarray(value).astype(np.float32), 0.0, 1.0)

    @model_validator(mode="after")
    def validate_noise_result(self) -> "NoiseDetectionResult":
        if self.defects_corrected > self.defects_found:
            raise ValueError("defects_corrected must be <= defects_found")
        if self.processing_time_sec < 0:
            raise ValueError("processing_time_sec must be >= 0")
        return self


# [SP_SND_01_11] CalibrationRequest — calibration procedure parameters
class CalibrationRequest(ModelBase):
    calibration_type: str  # "DARK_FRAME" or "FLAT_FIELD"
    frame_count: int = 32
    hot_threshold_dark: float = 0.03
    gain_threshold: float = 0.15
    camera_alias: str | None = None

    @model_validator(mode="after")
    def validate_calibration_request(self) -> "CalibrationRequest":
        if not 16 <= self.frame_count <= 256:
            raise ValueError("frame_count must be in [16, 256]")
        if self.hot_threshold_dark <= 0:
            raise ValueError("hot_threshold_dark must be > 0")
        if self.gain_threshold <= 0:
            raise ValueError("gain_threshold must be > 0")
        if self.calibration_type not in ("DARK_FRAME", "FLAT_FIELD"):
            raise ValueError("calibration_type must be DARK_FRAME or FLAT_FIELD")
        return self


# [SP_SND_01_12] DefectStatistics — analytics model
class DefectStatistics(ModelBase):
    total_defects: int
    per_channel: dict[str, int]
    per_type: dict[DefectType, int]
    per_source: dict[NoiseCorrectionMethod, int]
    defect_density: float
    adaptive_updates: int = 0
    self_healed: int = 0
    profile_age_hours: float | None = None

    @model_validator(mode="after")
    def validate_statistics(self) -> "DefectStatistics":
        if self.total_defects < 0:
            raise ValueError("total_defects must be >= 0")
        if not 0.0 <= self.defect_density <= 1.0:
            raise ValueError("defect_density must be in [0.0, 1.0]")
        return self


# [SP_WUS_01_23] FFTFilterConfig — post-upscale FFT filtering stage [7]
class FFTFilterConfig(ModelBase):
    enabled: bool = False
    method: FFTFilterMethod = FFTFilterMethod.HIGH_BOOST
    high_boost_factor: float = 1.5
    homomorphic_gamma_l: float = 0.5
    homomorphic_gamma_h: float = 2.0
    bandpass_low_cutoff: float = 0.05
    bandpass_high_cutoff: float = 0.8

    @model_validator(mode="after")
    def validate_fft_filter(self) -> "FFTFilterConfig":
        if self.high_boost_factor <= 1.0:
            raise ValueError("high_boost_factor must be > 1.0")
        if not 0.0 < self.homomorphic_gamma_l < self.homomorphic_gamma_h:
            raise ValueError("homomorphic gamma values must satisfy 0 < gamma_l < gamma_h")
        if not 0.0 < self.bandpass_low_cutoff < self.bandpass_high_cutoff < 1.0:
            raise ValueError("bandpass cutoffs must satisfy 0 < low < high < 1")
        return self


# [SP_WUS_01_24] FFTFilterResult
class FFTFilterResult(ModelBase):
    image: np.ndarray
    method: FFTFilterMethod
    processing_time_sec: float

    @field_validator("image", mode="before")
    @classmethod
    def validate_image(cls, value: Any) -> np.ndarray:
        return np.clip(np.asarray(value).astype(np.float32), 0.0, 1.0)

    @model_validator(mode="after")
    def validate_result(self) -> "FFTFilterResult":
        if self.processing_time_sec < 0:
            raise ValueError("processing_time_sec must be >= 0")
        return self


# [SP_WUS_01_25] AICorrectionConfig — neural post-correction stage [8]
class AICorrectionConfig(ModelBase):
    enabled: bool = False
    model_type: AICorrectionModelType = AICorrectionModelType.GENERAL_ENHANCE
    model_path: str | None = None
    strength: float = 0.8
    device: DeviceType = DeviceType.CPU

    @model_validator(mode="after")
    def validate_ai_correction(self) -> "AICorrectionConfig":
        if not 0.0 <= self.strength <= 1.0:
            raise ValueError("strength must be in [0.0, 1.0]")
        if self.enabled and not self.model_path:
            raise ValueError("model_path is required when enabled")
        if self.enabled and self.model_path and not Path(self.model_path).exists():
            raise ValueError("model_path must exist")
        return self


# [SP_WUS_01_26] AICorrectionResult
class AICorrectionResult(ModelBase):
    image: np.ndarray
    model_type: AICorrectionModelType
    strength: float
    processing_time_sec: float

    @field_validator("image", mode="before")
    @classmethod
    def validate_image(cls, value: Any) -> np.ndarray:
        return np.clip(np.asarray(value).astype(np.float32), 0.0, 1.0)

    @model_validator(mode="after")
    def validate_result(self) -> "AICorrectionResult":
        if not 0.0 <= self.strength <= 1.0:
            raise ValueError("strength must be in [0.0, 1.0]")
        if self.processing_time_sec < 0:
            raise ValueError("processing_time_sec must be >= 0")
        return self


# [SP_WUS_01_27] PipelineStageFlags — flexible pipeline stage enable/disable
class PipelineStageFlags(ModelBase):
    camera_config: bool = False
    pre_correction: bool = False
    motion_analysis: bool = True
    accumulation: bool = True
    deblur: bool = False
    upscale: bool = True
    fft_filter: bool = False
    ai_correction: bool = False

    @model_validator(mode="after")
    def validate_stage_flags(self) -> "PipelineStageFlags":
        if self.accumulation and not self.motion_analysis:
            self.motion_analysis = True
        return self


# [SP_TAC_01_04] AdaptiveEmaThresholdConfig — per-pixel adaptive threshold for EMA
class AdaptiveEmaThresholdConfig(ModelBase):
    """Per-pixel adaptive threshold for the EMA streaming strategy.

    When the luma change of a pixel exceeds ``thr(y) = k·√(a + b·y)`` the EMA
    smoothing is bypassed so genuine scene changes are not dragged behind the
    exponential tail. Default-off → EMA stays bit-exact. Consumed by
    ``RollingAccumulator`` via ``StreamConfig.ema_adaptive_threshold``.
    """

    enabled: bool = False
    mode: EmaThresholdMode = EmaThresholdMode.HARD
    sensitivity_k: float = 1.0  # k — threshold multiplier (>0; larger → fewer triggers)
    noise_floor: float = 1.0e-4  # a — read-noise² floor (keeps shadow threshold > 0)
    shot_slope: float = 2.0e-3  # b — shot-noise slope (threshold grows with brightness)

    @model_validator(mode="after")
    def validate_adaptive_ema_threshold(self) -> "AdaptiveEmaThresholdConfig":
        if self.sensitivity_k <= 0.0:
            raise ValueError("sensitivity_k must be > 0")
        if self.noise_floor < 0.0:
            raise ValueError("noise_floor must be >= 0")
        if self.shot_slope < 0.0:
            raise ValueError("shot_slope must be >= 0")
        if self.enabled and self.noise_floor + self.shot_slope <= 0.0:
            raise ValueError(
                "ADAPTIVE_THRESHOLD_DEGENERATE: noise_floor + shot_slope must be "
                "> 0 when enabled (thr would be 0 → gate fires on every pixel)"
            )
        return self


# [SP_MOT_01_02] BlockMotionConfig — streaming block frame-diff motion gate
class BlockMotionConfig(ModelBase):
    enabled: bool = False
    block_size: int = 8
    downscale: int = 4
    diff_threshold: float = 0.04
    blur_sigma: float = 1.0
    dilate_blocks: int = 1
    ref_alpha: float = 0.1

    @model_validator(mode="after")
    def validate_block_motion(self) -> "BlockMotionConfig":
        if self.block_size not in (4, 8, 16, 32):
            raise ValueError("block_size must be 4, 8, 16 or 32")
        if self.downscale not in (1, 2, 4, 8):
            raise ValueError("downscale must be 1, 2, 4 or 8")
        if not 0.001 <= self.diff_threshold <= 0.5:
            raise ValueError("diff_threshold must be in [0.001, 0.5]")
        if not 0.0 <= self.blur_sigma <= 3.0:
            raise ValueError("blur_sigma must be in [0.0, 3.0]")
        if not 0 <= self.dilate_blocks <= 4:
            raise ValueError("dilate_blocks must be in [0, 4]")
        if not 0.001 <= self.ref_alpha <= 1.0:
            raise ValueError("ref_alpha must be in [0.001, 1.0]")
        return self


# [SP_PO_01_15] PipelineStage — stages addressable by acceleration per-stage maps
class PipelineStage(str, Enum):
    MOTION = "MOTION"
    ACCUMULATION = "ACCUMULATION"
    RESTORATION = "RESTORATION"
    UPSCALE = "UPSCALE"
    FFT_FILTER = "FFT_FILTER"


# [SP_PO_01_03] ParallelGrain — CPU parallelism granularity for a stage
class ParallelGrain(str, Enum):
    OFF = "OFF"
    CHANNEL = "CHANNEL"
    FRAME = "FRAME"
    TILE = "TILE"
    AUTO = "AUTO"


# [SP_PO_01_13] NumericalValidationConfig — on_failure policy
class NumericalValidationFailureAction(str, Enum):
    WARN = "WARN"
    FALLBACK = "FALLBACK"
    RAISE = "RAISE"


# [SP_PO_01_13] NumericalValidationConfig — one-shot GPU↔CPU equivalence check
class NumericalValidationConfig(ModelBase):
    enabled: bool = False
    float_tolerance: float = 1.0e-4
    uint8_tolerance_lsb: int = 1
    on_failure: NumericalValidationFailureAction = NumericalValidationFailureAction.WARN

    @model_validator(mode="after")
    def validate_numerical_validation(self) -> "NumericalValidationConfig":
        if self.float_tolerance <= 0.0:
            raise ValueError("float_tolerance must be > 0")
        if self.uint8_tolerance_lsb < 0:
            raise ValueError("uint8_tolerance_lsb must be >= 0")
        return self


# [SP_PO_01_13] NumericalValidationReport — outcome of one-shot GPU↔CPU equivalence
# checks (SP_PO_02_10), one max-abs-diff per validated stage.
class NumericalValidationReport(ModelBase):
    per_stage: dict[PipelineStage, float] = Field(default_factory=dict)
    max_abs_diff: float = 0.0
    tolerance_used: float = 1.0e-4
    passed: bool = True


# [SP_PO_01_02] CpuParallelismConfig — Level 0.5 thread-level data parallelism.
# Opt-in (default off) so the default path stays deterministic and bit-identical to
# single-threaded. Parallelism only redistributes the same work — never changes the
# result beyond tolerance (SP_PO_05_02).
class CpuParallelismConfig(ModelBase):
    enabled: bool = False
    max_workers: int | None = None  # null → auto (= cpu_count); resolved to [1, cpu_count]
    default_grain: ParallelGrain = ParallelGrain.AUTO
    per_stage: dict[PipelineStage, ParallelGrain] = Field(default_factory=dict)
    tile_size: int = 256  # px; only used by TILE grain
    min_parallel_pixels: int = 262144  # below this a stage runs single-threaded (overhead guard)

    @model_validator(mode="after")
    def validate_cpu_parallelism(self) -> "CpuParallelismConfig":
        if self.max_workers is not None and self.max_workers < 1:
            raise ValueError("max_workers must be >= 1 or null")
        if not 64 <= self.tile_size <= 1024:
            raise ValueError("tile_size must be in [64, 1024]")
        if self.min_parallel_pixels < 0:
            raise ValueError("min_parallel_pixels must be >= 0")
        return self


# [SP_PO_01_05] GpuMode — global GPU acceleration mode
class GpuMode(str, Enum):
    OFF = "OFF"  # CPU only (levels 0/0.5)
    AUTO = "AUTO"  # best available: RESIDENT → UMAT → CPU
    UMAT = "UMAT"  # Level 1 — OpenCV UMat/OpenCL
    RESIDENT = "RESIDENT"  # Level 2 — GPU-resident shader pipeline


# [SP_PO_01_05] GpuStageBackend — per-stage GPU backend override (AUTO inherits mode)
class GpuStageBackend(str, Enum):
    AUTO = "AUTO"
    CPU = "CPU"
    UMAT = "UMAT"
    RESIDENT = "RESIDENT"


# [SP_PO_01_04] GpuAccelerationConfig — Level 1 (UMat/OpenCL) + Level 2 (resident).
# Default mode OFF → no stage goes to GPU (CPU/CPU-parallel only).
class GpuAccelerationConfig(ModelBase):
    mode: GpuMode = GpuMode.OFF
    per_stage: dict[PipelineStage, GpuStageBackend] = Field(default_factory=dict)
    runtime_preference: ShaderRuntimeType = ShaderRuntimeType.AUTO  # RESIDENT only
    vram_budget_mb: int | None = None  # null → auto-detect; else ≥ 64
    allow_fallback: bool = True

    @model_validator(mode="after")
    def validate_gpu_acceleration(self) -> "GpuAccelerationConfig":
        if self.vram_budget_mb is not None and self.vram_budget_mb < 64:
            raise ValueError("vram_budget_mb must be >= 64 or null")
        return self


# [SP_PO_01_14] GpuCapabilities — result of probing available GPU backends at init.
class GpuCapabilities(ModelBase):
    opencl_available: bool = False
    compute_shaders: bool = False
    best_runtime: ShaderRuntimeType = ShaderRuntimeType.COMPAT
    vram_total_mb: int | None = None
    vram_free_mb: int | None = None
    max_texture_size: int | None = None
    vendor: str | None = None
    device_name: str | None = None


# [SP_PO_01_01] OptimizationConfig — root acceleration container. None on PipelineConfig/
# StreamConfig → all defaults (Level 0 always active as implementation; 0.5/1/2 off).
class OptimizationConfig(ModelBase):
    cpu_parallelism: CpuParallelismConfig = Field(default_factory=CpuParallelismConfig)
    gpu: GpuAccelerationConfig = Field(default_factory=GpuAccelerationConfig)
    numerical_validation: NumericalValidationConfig = Field(
        default_factory=NumericalValidationConfig
    )


# [SP_PO_01_10] StageBackend — backend actually used for a stage
class StageBackend(str, Enum):
    CPU = "CPU"
    CPU_PARALLEL = "CPU_PARALLEL"
    UMAT = "UMAT"
    RESIDENT = "RESIDENT"


# [SP_PO_01_10] StageTiming — per-stage timing breakdown. transfer_ms is 0 for CPU/
# CPU_PARALLEL backends (no CPU↔GPU transfer); populated once GPU levels land.
class StageTiming(ModelBase):
    stage: PipelineStage
    backend: StageBackend = StageBackend.CPU
    grain: ParallelGrain = ParallelGrain.OFF
    compute_ms: float = 0.0
    transfer_ms: float = 0.0
    total_ms: float = 0.0


# [SP_PO_01_11] PipelineTimingReport — per-run performance breakdown. For a fully
# GPU-resident run upload_count == readback_count == 1; for CPU runs both are 0.
class PipelineTimingReport(ModelBase):
    stages: list[StageTiming] = Field(default_factory=list)
    total_ms: float = 0.0
    total_transfer_ms: float = 0.0
    upload_count: int = 0
    readback_count: int = 0


# [SP_WUS_01_28] StreamConfig — video stream mode configuration
class StreamConfig(ModelBase):
    enabled: bool = False
    accumulation_window: int = 6
    accumulation_strategy: StreamAccumulationStrategy = StreamAccumulationStrategy.EMA
    ema_alpha: float = 0.3
    input_queue_capacity: int = 3
    target_fps: float = 15.0
    block_motion: BlockMotionConfig = Field(default_factory=BlockMotionConfig)
    # [SP_TAC_01_04] Per-pixel adaptive threshold for the EMA strategy (default off)
    ema_adaptive_threshold: AdaptiveEmaThresholdConfig = Field(
        default_factory=AdaptiveEmaThresholdConfig
    )
    # [SP_PO_01_01] Optional acceleration config (default None → pre-C_PO behavior)
    optimization: OptimizationConfig | None = None

    @model_validator(mode="after")
    def validate_stream_config(self) -> "StreamConfig":
        if not 2 <= self.accumulation_window <= 30:
            raise ValueError("accumulation_window must be between 2 and 30")
        if not 0.0 < self.ema_alpha < 1.0:
            raise ValueError("ema_alpha must be in (0.0, 1.0)")
        if not 1 <= self.input_queue_capacity <= 10:
            raise ValueError("input_queue_capacity must be between 1 and 10")
        if self.target_fps < 5.0:
            raise ValueError("target_fps must be >= 5.0")
        return self


class PipelineConfig(ModelBase):
    # [SP_WUS_01_14] Dual mechanism: legacy mode XOR flexible stages
    mode: PipelineMode | None = None
    stages: PipelineStageFlags | None = None
    source: FrameSourceConfig
    stream: StreamConfig | None = None
    camera: CameraConfig | None = None
    pre_correction: PreCorrectionConfig | None = None
    motion_threshold: float | None = None
    motion_method: MotionMethod = MotionMethod.MAE
    min_overlap_ratio: float = 0.5
    static_pixel_threshold: float = 0.05
    accumulation: AccumulationConfig | None = None
    restoration: RestorationConfig | None = None
    upscale: UpscaleConfig | None = None
    fft_filter: FFTFilterConfig | None = None
    ai_correction: AICorrectionConfig | None = None
    reference_image_path: str | None = None
    # [SP_PO_01_01] Optional acceleration config (default None → pre-C_PO behavior)
    optimization: OptimizationConfig | None = None

    @model_validator(mode="after")
    def validate_pipeline_config(self) -> "PipelineConfig":
        if self.motion_threshold is None:
            self.motion_threshold = 0.95 if self.motion_method == MotionMethod.SSIM else 0.02
        if self.motion_threshold <= 0:
            raise ValueError("motion_threshold must be > 0")
        if not 0.0 < self.min_overlap_ratio <= 1.0:
            raise ValueError("min_overlap_ratio must be in (0, 1]")
        if self.static_pixel_threshold <= 0:
            raise ValueError("static_pixel_threshold must be > 0")
        if self.reference_image_path is not None and not Path(self.reference_image_path).exists():
            raise ValueError("reference_image_path must exist")

        has_mode = self.mode is not None
        has_stages = self.stages is not None
        if has_mode == has_stages:
            raise ValueError("exactly one of mode or stages must be set (XOR)")

        if has_mode:
            self._validate_legacy_mode()
        else:
            self._validate_flexible_stages()

        if self.stream is not None and self.stream.enabled:
            if self.source.type not in (FrameSourceType.CAMERA, FrameSourceType.IP_CAMERA):
                raise ValueError("stream mode requires CAMERA or IP_CAMERA source")

        return self

    def _validate_legacy_mode(self) -> None:
        assert self.mode is not None
        if self.upscale is None:
            raise ValueError("upscale config is required for legacy mode")

        needs_accumulation = self.mode in ACCUMULATION_PIPELINE_MODES
        needs_restoration = self.mode in RESTORATION_PIPELINE_MODES

        if needs_accumulation and self.accumulation is None:
            raise ValueError("accumulation config is required for this mode")
        if self.mode in {PipelineMode.MFSR, PipelineMode.MFSR_NEURAL} and self.accumulation is not None:
            if self.accumulation.strategy != AccumulationStrategy.SUBPIXEL:
                raise ValueError("MFSR modes require SUBPIXEL accumulation")
        if needs_restoration:
            if self.restoration is None or not self.restoration.enabled:
                raise ValueError("restoration config with enabled=true is required for this mode")
        if self.mode == PipelineMode.DEBLUR_UPSCALE and self.restoration and self.restoration.deblur_method == DeblurMethod.NONE:
            raise ValueError("DEBLUR_UPSCALE requires deblur_method")
        if self.mode == PipelineMode.FFT_UPSCALE and self.restoration and self.restoration.fft_enhance == FFTEnhanceMethod.NONE:
            raise ValueError("FFT_UPSCALE requires fft_enhance")
        if self.mode == PipelineMode.FULL_RESTORE and self.restoration:
            if self.restoration.deblur_method == DeblurMethod.NONE or self.restoration.fft_enhance == FFTEnhanceMethod.NONE:
                raise ValueError("FULL_RESTORE requires both deblur and FFT enhancement")

        if self.mode == PipelineMode.BASELINE and self.upscale.method != UpscaleMethod.BICUBIC:
            raise ValueError("BASELINE requires BICUBIC upscale")
        if self.mode == PipelineMode.SHADER_ONLY and not is_shader_upscale_method(self.upscale.method):
            raise ValueError("SHADER_ONLY requires a shader-compatible upscale method")
        if self.mode == PipelineMode.TEMPORAL_ONLY and self.upscale.method != UpscaleMethod.BICUBIC:
            raise ValueError("TEMPORAL_ONLY requires BICUBIC upscale")
        if self.mode == PipelineMode.TEMPORAL_SHADER and not is_shader_upscale_method(self.upscale.method):
            raise ValueError("TEMPORAL_SHADER requires a shader-compatible upscale method")
        if self.mode in NEURAL_PIPELINE_MODES:
            if not is_neural_upscale_method(self.upscale.method):
                raise ValueError("selected mode requires a neural upscale method")
        if self.mode == PipelineMode.MFSR and self.upscale.method != UpscaleMethod.MFSR:
            raise ValueError("MFSR mode requires UpscaleMethod.MFSR")

    def _validate_flexible_stages(self) -> None:
        assert self.stages is not None
        if self.stages.accumulation:
            if self.accumulation is None:
                raise ValueError("accumulation config required when stages.accumulation is enabled")
        if self.stages.deblur:
            if self.restoration is None or not self.restoration.enabled or self.restoration.deblur_method == DeblurMethod.NONE:
                raise ValueError("restoration config with deblur_method != NONE required when stages.deblur is enabled")
        if self.stages.upscale:
            if self.upscale is None:
                raise ValueError("upscale config required when stages.upscale is enabled")
        if self.stages.fft_filter:
            if self.fft_filter is None or not self.fft_filter.enabled:
                raise ValueError("fft_filter config with enabled=true required when stages.fft_filter is enabled")
        if self.stages.ai_correction:
            if self.ai_correction is None or not self.ai_correction.enabled:
                raise ValueError("ai_correction config with enabled=true required when stages.ai_correction is enabled")
        if self.stages.pre_correction:
            if self.pre_correction is None or not self.pre_correction.enabled:
                raise ValueError("pre_correction config with enabled=true required when stages.pre_correction is enabled")
        if self.stages.camera_config:
            if self.source.type != FrameSourceType.CAMERA:
                pass  # camera_config ignored for non-CAMERA sources


def resolve_mode_to_stages(mode: PipelineMode) -> PipelineStageFlags:
    """Convert legacy PipelineMode to equivalent PipelineStageFlags."""
    needs_accumulation = mode in ACCUMULATION_PIPELINE_MODES
    needs_restoration = mode in RESTORATION_PIPELINE_MODES
    return PipelineStageFlags(
        camera_config=False,
        pre_correction=False,
        motion_analysis=needs_accumulation,
        accumulation=needs_accumulation,
        deblur=needs_restoration,
        upscale=mode != PipelineMode.MFSR,
        fft_filter=False,
        ai_correction=False,
    )
