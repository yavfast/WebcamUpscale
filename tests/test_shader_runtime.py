from __future__ import annotations

import numpy as np
import pytest

from webcam_upscale.exceptions import WebcamUpscaleError
from webcam_upscale.models import ShaderRuntimeType, UpscaleConfig, UpscaleMethod
from webcam_upscale.shader_runtime import describe_shader_backend, list_external_shader_runtimes, probe_external_shader_runtime, probe_shader_runtime, upscale_with_shader_backend


def test_describe_shader_backend_reports_external_runtime_probe() -> None:
    metadata = describe_shader_backend(UpscaleMethod.FSR_COMPAT)

    assert metadata["available"] is True
    assert any(entry["runtime"] == ShaderRuntimeType.COMPAT.value for entry in metadata["runtimes"])
    assert any(entry["runtime"] == ShaderRuntimeType.OPENGL_GLSL.value for entry in metadata["runtimes"])
    assert any(entry["runtime"] == ShaderRuntimeType.VULKAN_WGPU.value for entry in metadata["runtimes"])


def test_list_external_shader_runtimes_reports_both_external_options() -> None:
    runtimes = list_external_shader_runtimes()

    assert [entry["runtime"] for entry in runtimes] == [
        ShaderRuntimeType.OPENGL_GLSL.value,
        ShaderRuntimeType.VULKAN_WGPU.value,
    ]


def _make_probe_mock(overrides: dict[str, dict[str, object]]):
    def mock(runtime: ShaderRuntimeType) -> dict[str, object]:
        name = runtime.value
        if name in overrides:
            return dict(overrides[name])
        return {"runtime": name, "available": False, "reason": "mocked unavailable", "backend": None}
    return mock


def test_shader_runtime_auto_falls_back_to_compat_when_external_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    import webcam_upscale.shader_runtime as shader_runtime

    image = np.full((12, 12, 3), 0.5, dtype=np.float32)
    config = UpscaleConfig(method=UpscaleMethod.FSR_COMPAT, scale_factor=2, shader_runtime=ShaderRuntimeType.AUTO)

    monkeypatch.setattr(shader_runtime, "_RUNTIME_PROBE_CACHE", {})
    monkeypatch.setattr(
        shader_runtime,
        "probe_shader_runtime",
        _make_probe_mock({}),
    )

    result = upscale_with_shader_backend(image, config)
    assert result.shape[:2] == (24, 24)


def test_shader_runtime_explicit_external_without_fallback_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    import webcam_upscale.shader_runtime as shader_runtime

    image = np.full((12, 12, 3), 0.5, dtype=np.float32)
    config = UpscaleConfig(
        method=UpscaleMethod.FSR_COMPAT,
        scale_factor=2,
        shader_runtime=ShaderRuntimeType.OPENGL_GLSL,
        allow_shader_fallback=False,
    )

    monkeypatch.setattr(shader_runtime, "_RUNTIME_PROBE_CACHE", {})
    monkeypatch.setattr(
        shader_runtime,
        "probe_shader_runtime",
        _make_probe_mock({}),
    )

    with pytest.raises(WebcamUpscaleError) as error:
        upscale_with_shader_backend(image, config)

    assert error.value.code == "SHADER_RUNTIME_UNAVAILABLE"


def test_shader_runtime_explicit_external_uses_external_path(monkeypatch: pytest.MonkeyPatch) -> None:
    import webcam_upscale.shader_runtime as shader_runtime

    image = np.full((10, 8, 3), 0.5, dtype=np.float32)
    config = UpscaleConfig(
        method=UpscaleMethod.FSRCNNX_COMPAT,
        scale_factor=2,
        shader_runtime=ShaderRuntimeType.OPENGL_GLSL,
        allow_shader_fallback=False,
    )

    monkeypatch.setattr(shader_runtime, "_RUNTIME_PROBE_CACHE", {})
    monkeypatch.setattr(
        shader_runtime,
        "probe_shader_runtime",
        _make_probe_mock({ShaderRuntimeType.OPENGL_GLSL.value: {"runtime": ShaderRuntimeType.OPENGL_GLSL.value, "available": True, "reason": None, "backend": "mock"}}),
    )
    monkeypatch.setattr(
        shader_runtime,
        "_upscale_with_external_runtime",
        lambda image, config: np.ones((image.shape[0] * config.scale_factor, image.shape[1] * config.scale_factor, image.shape[2]), dtype=np.float32),
    )

    result = upscale_with_shader_backend(image, config)
    assert result.shape[:2] == (20, 16)
    assert np.allclose(result, 1.0)


def test_shader_runtime_explicit_vulkan_uses_vulkan_path(monkeypatch: pytest.MonkeyPatch) -> None:
    import webcam_upscale.shader_runtime as shader_runtime

    image = np.full((10, 8, 3), 0.5, dtype=np.float32)
    config = UpscaleConfig(
        method=UpscaleMethod.FSRCNNX_COMPAT,
        scale_factor=2,
        shader_runtime=ShaderRuntimeType.VULKAN_WGPU,
        allow_shader_fallback=False,
    )

    monkeypatch.setattr(
        shader_runtime,
        "probe_shader_runtime",
        lambda runtime: {"runtime": runtime.value, "available": True, "reason": None, "backend": "mock"},
    )
    monkeypatch.setattr(
        shader_runtime,
        "_upscale_with_vulkan_runtime",
        lambda image, config: np.zeros((image.shape[0] * config.scale_factor, image.shape[1] * config.scale_factor, image.shape[2]), dtype=np.float32),
    )

    result = upscale_with_shader_backend(image, config)
    assert result.shape[:2] == (20, 16)
    assert np.allclose(result, 0.0)


def test_shader_runtime_real_external_path_when_available() -> None:
    probe = probe_external_shader_runtime()
    if not probe["available"]:
        pytest.skip(probe["reason"] or "external OpenGL GLSL runtime is unavailable")

    image = np.linspace(0.0, 1.0, 16 * 12 * 3, dtype=np.float32).reshape((12, 16, 3))
    config = UpscaleConfig(
        method=UpscaleMethod.FSR_COMPAT,
        scale_factor=2,
        shader_runtime=ShaderRuntimeType.OPENGL_GLSL,
        allow_shader_fallback=False,
    )

    result = upscale_with_shader_backend(image, config)

    assert result.shape[:2] == (24, 32)
    assert np.isfinite(result).all()


def test_shader_runtime_real_vulkan_path_when_available() -> None:
    probe = probe_shader_runtime(ShaderRuntimeType.VULKAN_WGPU)
    if not probe["available"]:
        pytest.skip(probe["reason"] or "external Vulkan runtime is unavailable")

    image = np.linspace(0.0, 1.0, 16 * 12 * 3, dtype=np.float32).reshape((12, 16, 3))
    config = UpscaleConfig(
        method=UpscaleMethod.FSR_COMPAT,
        scale_factor=2,
        shader_runtime=ShaderRuntimeType.VULKAN_WGPU,
        allow_shader_fallback=False,
    )

    result = upscale_with_shader_backend(image, config)

    assert result.shape[:2] == (24, 32)
    assert np.isfinite(result).all()