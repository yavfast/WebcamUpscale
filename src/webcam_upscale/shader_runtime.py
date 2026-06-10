from __future__ import annotations

import importlib
from typing import Any

import cv2
import numpy as np

from .exceptions import WebcamUpscaleError
from .models import SHADER_UPSCALE_METHODS, ShaderRuntimeType, UpscaleConfig, UpscaleMethod
from .utils import clip_image, to_float32

_SHADER_DEFAULTS: dict[UpscaleMethod, dict[str, Any]] = {
    UpscaleMethod.FSR_COMPAT: {
        "runtime_name": "compatibility",
        "default_sharpness": 0.18,
        "notes": "Edge-aware bicubic + controlled sharpening.",
        "external_runtime": {
            "denoise_strength": 0.10,
            "detail_mix": 0.22,
            "edge_boost": 0.85,
        },
    },
    UpscaleMethod.FSRCNNX_COMPAT: {
        "runtime_name": "compatibility",
        "default_sharpness": 0.24,
        "notes": "Luma-first detail reconstruction with bicubic chroma.",
        "external_runtime": {
            "denoise_strength": 0.06,
            "detail_mix": 0.38,
            "edge_boost": 1.05,
        },
    },
    UpscaleMethod.VSR_COMPAT: {
        "runtime_name": "compatibility",
        "default_sharpness": 0.32,
        "notes": "Denoise-first detail enhancement tuned as a vendor-VSR analogue.",
        "external_runtime": {
            "denoise_strength": 0.18,
            "detail_mix": 0.28,
            "edge_boost": 1.15,
        },
    },
}

_OPENGL_RUNTIME_NAME = ShaderRuntimeType.OPENGL_GLSL.value
_VULKAN_RUNTIME_NAME = ShaderRuntimeType.VULKAN_WGPU.value
_OPENGL_BACKEND_CANDIDATES = ("egl", "x11", "osmesa", None)
_RUNTIME_PROBE_CACHE: dict[str, dict[str, Any]] = {}
_AUTO_EXTERNAL_RUNTIME_ORDER = (ShaderRuntimeType.OPENGL_GLSL, ShaderRuntimeType.VULKAN_WGPU)

_VERTEX_SHADER = """
#version 330
in vec2 in_pos;
in vec2 in_uv;
out vec2 v_uv;

void main() {
    gl_Position = vec4(in_pos, 0.0, 1.0);
    v_uv = in_uv;
}
"""

_GLSL_DENOISE_FRAGMENT = """
#version 330
uniform sampler2D u_input;
uniform vec2 u_inv_input_size;
uniform float u_denoise_strength;

in vec2 v_uv;
out vec4 f_color;

vec3 sample_rgb(vec2 uv) {
    return texture(u_input, clamp(uv, vec2(0.0), vec2(1.0))).rgb;
}

void main() {
    vec2 texel = u_inv_input_size;
    vec3 center = sample_rgb(v_uv);
    vec3 north = sample_rgb(v_uv + vec2(0.0, -texel.y));
    vec3 south = sample_rgb(v_uv + vec2(0.0, texel.y));
    vec3 east = sample_rgb(v_uv + vec2(texel.x, 0.0));
    vec3 west = sample_rgb(v_uv + vec2(-texel.x, 0.0));
    vec3 cross_blur = 0.25 * (north + south + east + west);
    vec3 denoised = mix(center, cross_blur, u_denoise_strength);
    f_color = vec4(clamp(denoised, 0.0, 1.0), 1.0);
}
"""

_GLSL_UPSCALE_FRAGMENT = """
#version 330
uniform sampler2D u_input;
uniform vec2 u_inv_input_size;
uniform float u_detail_mix;
uniform float u_edge_boost;

in vec2 v_uv;
out vec4 f_color;

float luma(vec3 color) {
    return dot(color, vec3(0.299, 0.587, 0.114));
}

vec3 sample_rgb(vec2 uv) {
    return texture(u_input, clamp(uv, vec2(0.0), vec2(1.0))).rgb;
}

void main() {
    vec2 texel = u_inv_input_size;
    vec3 center = sample_rgb(v_uv);
    vec3 north = sample_rgb(v_uv + vec2(0.0, -texel.y));
    vec3 south = sample_rgb(v_uv + vec2(0.0, texel.y));
    vec3 east = sample_rgb(v_uv + vec2(texel.x, 0.0));
    vec3 west = sample_rgb(v_uv + vec2(-texel.x, 0.0));
    vec3 diagonal = 0.25 * (
        sample_rgb(v_uv + vec2(texel.x, -texel.y)) +
        sample_rgb(v_uv + vec2(-texel.x, -texel.y)) +
        sample_rgb(v_uv + vec2(texel.x, texel.y)) +
        sample_rgb(v_uv + vec2(-texel.x, texel.y))
    );
    vec3 cross_blur = 0.25 * (north + south + east + west);
    float laplace = abs(luma(north) + luma(south) + luma(east) + luma(west) - 4.0 * luma(center));
    float edge_weight = clamp(laplace * (1.0 + u_edge_boost), 0.0, 1.0);
    vec3 detail = center - cross_blur;
    vec3 reconstructed = center + detail * u_detail_mix * (0.30 + edge_weight);
    reconstructed = mix(reconstructed, (0.82 * reconstructed) + (0.18 * diagonal), 0.35);
    f_color = vec4(clamp(reconstructed, 0.0, 1.0), 1.0);
}
"""

_GLSL_SHARPEN_FRAGMENT = """
#version 330
uniform sampler2D u_input;
uniform vec2 u_inv_input_size;
uniform float u_sharpness;
uniform float u_edge_boost;

in vec2 v_uv;
out vec4 f_color;

float luma(vec3 color) {
    return dot(color, vec3(0.299, 0.587, 0.114));
}

vec3 sample_rgb(vec2 uv) {
    return texture(u_input, clamp(uv, vec2(0.0), vec2(1.0))).rgb;
}

void main() {
    vec2 texel = u_inv_input_size;
    vec3 center = sample_rgb(v_uv);
    vec3 north = sample_rgb(v_uv + vec2(0.0, -texel.y));
    vec3 south = sample_rgb(v_uv + vec2(0.0, texel.y));
    vec3 east = sample_rgb(v_uv + vec2(texel.x, 0.0));
    vec3 west = sample_rgb(v_uv + vec2(-texel.x, 0.0));
    vec3 blurred = 0.25 * (north + south + east + west);
    float laplace = abs(luma(north) + luma(south) + luma(east) + luma(west) - 4.0 * luma(center));
    float edge_weight = clamp(laplace * (1.0 + u_edge_boost), 0.0, 1.0);
    vec3 detail = center - blurred;
    vec3 sharpened = center + detail * u_sharpness * (0.25 + edge_weight);
    f_color = vec4(clamp(sharpened, 0.0, 1.0), 1.0);
}
"""

_WGSL_SHADER = """
struct PassParams {
  config0: vec4<f32>,
};

struct VsOut {
  @builtin(position) position: vec4<f32>,
  @location(0) uv: vec2<f32>,
};

@group(0) @binding(0) var u_sampler: sampler;
@group(0) @binding(1) var u_input: texture_2d<f32>;
@group(0) @binding(2) var<uniform> u_params: PassParams;

fn sample_rgb(uv: vec2<f32>) -> vec3<f32> {
  return textureSample(u_input, u_sampler, clamp(uv, vec2<f32>(0.0, 0.0), vec2<f32>(1.0, 1.0))).rgb;
}

fn luma(color: vec3<f32>) -> f32 {
  return dot(color, vec3<f32>(0.299, 0.587, 0.114));
}

@vertex
fn vs_main(@builtin(vertex_index) vi: u32) -> VsOut {
  var positions = array<vec2<f32>, 4>(
    vec2<f32>(-1.0, -1.0),
    vec2<f32>(1.0, -1.0),
    vec2<f32>(-1.0, 1.0),
    vec2<f32>(1.0, 1.0)
  );
  var uvs = array<vec2<f32>, 4>(
    vec2<f32>(0.0, 0.0),
    vec2<f32>(1.0, 0.0),
    vec2<f32>(0.0, 1.0),
    vec2<f32>(1.0, 1.0)
  );
  var out: VsOut;
  out.position = vec4<f32>(positions[vi], 0.0, 1.0);
  out.uv = uvs[vi];
  return out;
}

@fragment
fn fs_denoise(in: VsOut) -> @location(0) vec4<f32> {
  let texel = u_params.config0.xy;
  let strength = u_params.config0.z;
  let center = sample_rgb(in.uv);
  let north = sample_rgb(in.uv + vec2<f32>(0.0, -texel.y));
  let south = sample_rgb(in.uv + vec2<f32>(0.0, texel.y));
  let east = sample_rgb(in.uv + vec2<f32>(texel.x, 0.0));
  let west = sample_rgb(in.uv + vec2<f32>(-texel.x, 0.0));
  let cross_blur = 0.25 * (north + south + east + west);
  let denoised = mix(center, cross_blur, strength);
  return vec4<f32>(clamp(denoised, vec3<f32>(0.0), vec3<f32>(1.0)), 1.0);
}

@fragment
fn fs_upscale(in: VsOut) -> @location(0) vec4<f32> {
  let texel = u_params.config0.xy;
  let detail_mix = u_params.config0.z;
  let edge_boost = u_params.config0.w;
  let center = sample_rgb(in.uv);
  let north = sample_rgb(in.uv + vec2<f32>(0.0, -texel.y));
  let south = sample_rgb(in.uv + vec2<f32>(0.0, texel.y));
  let east = sample_rgb(in.uv + vec2<f32>(texel.x, 0.0));
  let west = sample_rgb(in.uv + vec2<f32>(-texel.x, 0.0));
  let diagonal = 0.25 * (
    sample_rgb(in.uv + vec2<f32>(texel.x, -texel.y)) +
    sample_rgb(in.uv + vec2<f32>(-texel.x, -texel.y)) +
    sample_rgb(in.uv + vec2<f32>(texel.x, texel.y)) +
    sample_rgb(in.uv + vec2<f32>(-texel.x, texel.y))
  );
  let cross_blur = 0.25 * (north + south + east + west);
  let laplace = abs(luma(north) + luma(south) + luma(east) + luma(west) - 4.0 * luma(center));
  let edge_weight = clamp(laplace * (1.0 + edge_boost), 0.0, 1.0);
  let detail = center - cross_blur;
  var reconstructed = center + detail * detail_mix * (0.30 + edge_weight);
  reconstructed = mix(reconstructed, (0.82 * reconstructed) + (0.18 * diagonal), 0.35);
  return vec4<f32>(clamp(reconstructed, vec3<f32>(0.0), vec3<f32>(1.0)), 1.0);
}

@fragment
fn fs_sharpen(in: VsOut) -> @location(0) vec4<f32> {
  let texel = u_params.config0.xy;
  let sharpness = u_params.config0.z;
  let edge_boost = u_params.config0.w;
  let center = sample_rgb(in.uv);
  let north = sample_rgb(in.uv + vec2<f32>(0.0, -texel.y));
  let south = sample_rgb(in.uv + vec2<f32>(0.0, texel.y));
  let east = sample_rgb(in.uv + vec2<f32>(texel.x, 0.0));
  let west = sample_rgb(in.uv + vec2<f32>(-texel.x, 0.0));
  let blurred = 0.25 * (north + south + east + west);
  let laplace = abs(luma(north) + luma(south) + luma(east) + luma(west) - 4.0 * luma(center));
  let edge_weight = clamp(laplace * (1.0 + edge_boost), 0.0, 1.0);
  let detail = center - blurred;
  let sharpened = center + detail * sharpness * (0.25 + edge_weight);
  return vec4<f32>(clamp(sharpened, vec3<f32>(0.0), vec3<f32>(1.0)), 1.0);
}
"""


def describe_shader_backend(method: UpscaleMethod) -> dict[str, Any]:
    if method not in SHADER_UPSCALE_METHODS:
        raise ValueError(f"Unsupported shader backend method: {method}")
    metadata = dict(_SHADER_DEFAULTS[method])
    metadata["available"] = True
    metadata["supports_scale_factors"] = (2, 4)
    metadata["runtime_preference"] = ShaderRuntimeType.AUTO.value
    metadata["runtimes"] = [
        {
            "runtime": ShaderRuntimeType.COMPAT.value,
            "available": True,
            "reason": None,
        },
        *list_external_shader_runtimes(),
    ]
    return metadata


def list_external_shader_runtimes() -> list[dict[str, Any]]:
    return [
        probe_shader_runtime(ShaderRuntimeType.OPENGL_GLSL),
        probe_shader_runtime(ShaderRuntimeType.VULKAN_WGPU),
    ]


def probe_external_shader_runtime() -> dict[str, Any]:
    return probe_shader_runtime(ShaderRuntimeType.OPENGL_GLSL)


def probe_shader_runtime(runtime: ShaderRuntimeType) -> dict[str, Any]:
    runtime_name = runtime.value
    cached = _RUNTIME_PROBE_CACHE.get(runtime_name)
    if cached is not None:
        return dict(cached)

    if runtime == ShaderRuntimeType.OPENGL_GLSL:
        result = _probe_opengl_runtime()
    elif runtime == ShaderRuntimeType.VULKAN_WGPU:
        result = _probe_vulkan_runtime()
    else:
        result = {"runtime": runtime_name, "available": False, "reason": "Unsupported runtime", "backend": None}

    _RUNTIME_PROBE_CACHE[runtime_name] = result
    return dict(result)


def upscale_with_shader_backend(image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    if config.method not in SHADER_UPSCALE_METHODS:
        raise WebcamUpscaleError("SHADER_BACKEND_FAILED", f"Unsupported shader backend: {config.method.value}")

    failures: list[WebcamUpscaleError] = []
    for runtime in _runtime_candidates(config):
        try:
            return _run_shader_runtime(runtime, image, config)
        except WebcamUpscaleError as exc:
            failures.append(exc)

    last_error = failures[-1] if failures else WebcamUpscaleError("SHADER_BACKEND_FAILED", "No shader runtime candidates were available")
    raise last_error


def _runtime_candidates(config: UpscaleConfig) -> list[ShaderRuntimeType]:
    if config.shader_runtime == ShaderRuntimeType.COMPAT:
        return [ShaderRuntimeType.COMPAT]

    if config.shader_runtime in {ShaderRuntimeType.OPENGL_GLSL, ShaderRuntimeType.VULKAN_WGPU}:
        candidates = [config.shader_runtime]
        if config.allow_shader_fallback:
            candidates.append(ShaderRuntimeType.COMPAT)
        return candidates

    candidates: list[ShaderRuntimeType] = []
    for runtime in _AUTO_EXTERNAL_RUNTIME_ORDER:
        if probe_shader_runtime(runtime)["available"]:
            candidates.append(runtime)
    candidates.append(ShaderRuntimeType.COMPAT)
    return candidates


def _run_shader_runtime(runtime: ShaderRuntimeType, image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    if runtime == ShaderRuntimeType.COMPAT:
        return _upscale_with_compat_runtime(image, config)
    if runtime == ShaderRuntimeType.OPENGL_GLSL:
        probe = probe_shader_runtime(runtime)
        if not probe["available"]:
            raise WebcamUpscaleError("SHADER_RUNTIME_UNAVAILABLE", probe["reason"] or "OpenGL GLSL runtime is unavailable")
        return _upscale_with_external_runtime(image, config)
    if runtime == ShaderRuntimeType.VULKAN_WGPU:
        probe = probe_shader_runtime(runtime)
        if not probe["available"]:
            raise WebcamUpscaleError("SHADER_RUNTIME_UNAVAILABLE", probe["reason"] or "Vulkan wgpu runtime is unavailable")
        return _upscale_with_vulkan_runtime(image, config)
    raise WebcamUpscaleError("SHADER_RUNTIME_UNAVAILABLE", f"Unsupported runtime: {runtime.value}")


def _probe_opengl_runtime() -> dict[str, Any]:
    moderngl_spec = importlib.util.find_spec("moderngl")
    glcontext_spec = importlib.util.find_spec("glcontext")
    if moderngl_spec is None or glcontext_spec is None:
        return {
            "runtime": _OPENGL_RUNTIME_NAME,
            "available": False,
            "reason": "Optional packages `moderngl` and `glcontext` are not installed",
            "backend": None,
        }

    try:
        context, backend = _create_opengl_context()
    except Exception as exc:  # pragma: no cover - host dependent
        return {
            "runtime": _OPENGL_RUNTIME_NAME,
            "available": False,
            "reason": str(exc),
            "backend": None,
        }

    _release_resource(context)
    return {
        "runtime": _OPENGL_RUNTIME_NAME,
        "available": True,
        "reason": None,
        "backend": backend,
    }


def _probe_vulkan_runtime() -> dict[str, Any]:
    wgpu_spec = importlib.util.find_spec("wgpu")
    if wgpu_spec is None:
        return {
            "runtime": _VULKAN_RUNTIME_NAME,
            "available": False,
            "reason": "Optional package `wgpu` is not installed",
            "backend": None,
        }

    try:
        adapter, _device = _create_wgpu_device()
    except Exception as exc:  # pragma: no cover - host dependent
        return {
            "runtime": _VULKAN_RUNTIME_NAME,
            "available": False,
            "reason": str(exc),
            "backend": None,
        }

    summary = str(getattr(adapter, "summary", ""))
    if "Vulkan" not in summary:
        return {
            "runtime": _VULKAN_RUNTIME_NAME,
            "available": False,
            "reason": f"wgpu adapter is not Vulkan-backed: {summary or 'unknown adapter'}",
            "backend": summary or None,
        }

    return {
        "runtime": _VULKAN_RUNTIME_NAME,
        "available": True,
        "reason": None,
        "backend": summary,
    }


def _upscale_with_compat_runtime(image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    if config.method == UpscaleMethod.FSR_COMPAT:
        return _fsr_compat_upscale(image, config)
    if config.method == UpscaleMethod.FSRCNNX_COMPAT:
        return _fsrcnnx_compat_upscale(image, config)
    return _vsr_compat_upscale(image, config)


def _create_opengl_context() -> tuple[Any, str]:
    moderngl = importlib.import_module("moderngl")
    failures: list[str] = []

    for backend in _OPENGL_BACKEND_CANDIDATES:
        try:
            if backend is None:
                context = moderngl.create_standalone_context(require=330)
                return context, "default"
            context = moderngl.create_standalone_context(require=330, backend=backend)
            return context, backend
        except Exception as exc:  # pragma: no cover - host dependent
            label = backend or "default"
            failures.append(f"{label}: {exc}")

    failure_text = "; ".join(failures) if failures else "no backend candidates tried"
    raise RuntimeError(f"Failed to create OpenGL shader context ({failure_text})")


def _create_wgpu_device() -> tuple[Any, Any]:
    wgpu = importlib.import_module("wgpu")
    adapter = wgpu.gpu.request_adapter_sync(power_preference="high-performance")
    if adapter is None:
        raise RuntimeError("No wgpu adapter available")
    device = adapter.request_device_sync(required_features=[])
    return adapter, device


def _release_resource(resource: Any) -> None:
    release = getattr(resource, "release", None)
    if callable(release):
        release()


def _shader_settings(config: UpscaleConfig) -> dict[str, float]:
    runtime_defaults = _SHADER_DEFAULTS[config.method]["external_runtime"]
    return {
        "sharpness": _resolve_sharpness(config),
        "denoise_strength": runtime_defaults["denoise_strength"] if config.shader_denoise else 0.0,
        "detail_mix": runtime_defaults["detail_mix"],
        "edge_boost": runtime_defaults["edge_boost"],
    }


def _prepare_runtime_image(image: np.ndarray) -> tuple[np.ndarray, int]:
    array = to_float32(image)
    if array.ndim == 2:
        array = array[..., np.newaxis]
    original_channels = array.shape[2]
    if original_channels == 1:
        array = np.repeat(array, 3, axis=2)
    else:
        array = array[..., :3]
    return array, original_channels


def _finalize_runtime_result(image: np.ndarray, original_channels: int) -> np.ndarray:
    result = clip_image(image)
    if original_channels == 1:
        result = result[..., :1]
    return result


def _upscale_with_opengl_runtime(image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    working, original_channels = _prepare_runtime_image(image)
    input_height, input_width = working.shape[:2]
    output_height = input_height * config.scale_factor
    output_width = input_width * config.scale_factor
    settings = _shader_settings(config)

    moderngl = importlib.import_module("moderngl")
    context, _backend = _create_opengl_context()
    resources: list[Any] = [context]

    try:
        programs = {
            "denoise": context.program(vertex_shader=_VERTEX_SHADER, fragment_shader=_GLSL_DENOISE_FRAGMENT),
            "upscale": context.program(vertex_shader=_VERTEX_SHADER, fragment_shader=_GLSL_UPSCALE_FRAGMENT),
            "sharpen": context.program(vertex_shader=_VERTEX_SHADER, fragment_shader=_GLSL_SHARPEN_FRAGMENT),
        }
        resources.extend(programs.values())

        quad = np.array(
            [
                -1.0, -1.0, 0.0, 0.0,
                1.0, -1.0, 1.0, 0.0,
                -1.0, 1.0, 0.0, 1.0,
                1.0, 1.0, 1.0, 1.0,
            ],
            dtype="f4",
        )
        quad_buffer = context.buffer(quad.tobytes())
        resources.append(quad_buffer)

        source_texture = context.texture((input_width, input_height), 3, data=working.astype("f4").tobytes(), dtype="f4")
        source_texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
        resources.append(source_texture)

        denoised_texture, _denoised_fbo = _run_moderngl_pass(
            context,
            moderngl,
            programs["denoise"],
            quad_buffer,
            source_texture,
            (input_width, input_height),
            (input_width, input_height),
            {"u_denoise_strength": settings["denoise_strength"]},
            resources,
        )
        upscaled_texture, _upscaled_fbo = _run_moderngl_pass(
            context,
            moderngl,
            programs["upscale"],
            quad_buffer,
            denoised_texture,
            (input_width, input_height),
            (output_width, output_height),
            {
                "u_detail_mix": settings["detail_mix"],
                "u_edge_boost": settings["edge_boost"],
            },
            resources,
        )
        _final_texture, final_fbo = _run_moderngl_pass(
            context,
            moderngl,
            programs["sharpen"],
            quad_buffer,
            upscaled_texture,
            (output_width, output_height),
            (output_width, output_height),
            {
                "u_sharpness": settings["sharpness"],
                "u_edge_boost": settings["edge_boost"],
            },
            resources,
        )

        raw = final_fbo.read(components=3, dtype="f4")
        result = np.frombuffer(raw, dtype=np.float32).reshape((output_height, output_width, 3))
        return _finalize_runtime_result(result, original_channels)
    except WebcamUpscaleError:
        raise
    except Exception as exc:  # pragma: no cover - host dependent
        raise WebcamUpscaleError("SHADER_BACKEND_FAILED", f"OpenGL GLSL shader execution failed: {exc}") from exc
    finally:
        for resource in reversed(resources):
            _release_resource(resource)


def _upscale_with_external_runtime(image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    return _upscale_with_opengl_runtime(image, config)


def _run_moderngl_pass(
    context: Any,
    moderngl: Any,
    program: Any,
    quad_buffer: Any,
    input_texture: Any,
    input_size: tuple[int, int],
    output_size: tuple[int, int],
    uniforms: dict[str, float],
    resources: list[Any],
) -> tuple[Any, Any]:
    output_texture = context.texture(output_size, 3, dtype="f4")
    output_texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
    framebuffer = context.framebuffer(color_attachments=[output_texture])
    vertex_array = context.simple_vertex_array(program, quad_buffer, "in_pos", "in_uv")
    resources.extend([output_texture, framebuffer, vertex_array])

    framebuffer.use()
    context.viewport = (0, 0, output_size[0], output_size[1])
    input_texture.use(location=0)
    _set_moderngl_uniform(program, "u_input", 0)
    _set_moderngl_uniform(program, "u_inv_input_size", (1.0 / input_size[0], 1.0 / input_size[1]))
    for key, value in uniforms.items():
        _set_moderngl_uniform(program, key, value)
    vertex_array.render(mode=moderngl.TRIANGLE_STRIP)
    return output_texture, framebuffer


def _set_moderngl_uniform(program: Any, name: str, value: Any) -> None:
    try:
        program[name].value = value
    except KeyError:
        return


def _upscale_with_vulkan_runtime(image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    working, original_channels = _prepare_runtime_image(image)
    input_height, input_width = working.shape[:2]
    output_height = input_height * config.scale_factor
    output_width = input_width * config.scale_factor
    settings = _shader_settings(config)

    wgpu = importlib.import_module("wgpu")
    _adapter, device = _create_wgpu_device()
    shader_module = device.create_shader_module(code=_WGSL_SHADER)
    sampler = device.create_sampler(mag_filter="linear", min_filter="linear")

    source_texture = _create_wgpu_texture_from_image(device, wgpu, working)
    denoised_texture = _run_wgpu_pass(
        device,
        wgpu,
        shader_module,
        sampler,
        source_texture,
        (input_width, input_height),
        (input_width, input_height),
        "fs_denoise",
        np.array([1.0 / input_width, 1.0 / input_height, settings["denoise_strength"], 0.0], dtype=np.float32),
    )
    upscaled_texture = _run_wgpu_pass(
        device,
        wgpu,
        shader_module,
        sampler,
        denoised_texture,
        (input_width, input_height),
        (output_width, output_height),
        "fs_upscale",
        np.array([1.0 / input_width, 1.0 / input_height, settings["detail_mix"], settings["edge_boost"]], dtype=np.float32),
    )
    final_texture = _run_wgpu_pass(
        device,
        wgpu,
        shader_module,
        sampler,
        upscaled_texture,
        (output_width, output_height),
        (output_width, output_height),
        "fs_sharpen",
        np.array([1.0 / output_width, 1.0 / output_height, settings["sharpness"], settings["edge_boost"]], dtype=np.float32),
    )
    result = _read_wgpu_texture(device, wgpu, final_texture, output_width, output_height)
    return _finalize_runtime_result(result, original_channels)


def _create_wgpu_texture_from_image(device: Any, wgpu: Any, image: np.ndarray) -> Any:
    height, width = image.shape[:2]
    rgba = np.ones((height, width, 4), dtype=np.uint8) * 255
    rgba[..., :3] = np.clip(np.round(image[..., :3] * 255.0), 0, 255).astype(np.uint8)
    texture = device.create_texture(
        size=(width, height, 1),
        format="rgba8unorm",
        usage=wgpu.TextureUsage.TEXTURE_BINDING | wgpu.TextureUsage.COPY_DST,
    )
    device.queue.write_texture(
        {"texture": texture},
        rgba,
        {"bytes_per_row": width * 4, "rows_per_image": height},
        (width, height, 1),
    )
    return texture


def _run_wgpu_pass(
    device: Any,
    wgpu: Any,
    shader_module: Any,
    sampler: Any,
    input_texture: Any,
    input_size: tuple[int, int],
    output_size: tuple[int, int],
    entry_point: str,
    params: np.ndarray,
) -> Any:
    output_texture = device.create_texture(
        size=(output_size[0], output_size[1], 1),
        format="rgba8unorm",
        usage=wgpu.TextureUsage.RENDER_ATTACHMENT | wgpu.TextureUsage.TEXTURE_BINDING | wgpu.TextureUsage.COPY_SRC,
    )
    pipeline = device.create_render_pipeline(
        layout="auto",
        vertex={"module": shader_module, "entry_point": "vs_main"},
        fragment={
            "module": shader_module,
            "entry_point": entry_point,
            "targets": [{"format": "rgba8unorm"}],
        },
        primitive={"topology": "triangle-strip"},
    )
    uniform_buffer = device.create_buffer_with_data(data=params, usage=wgpu.BufferUsage.UNIFORM)
    bind_group = device.create_bind_group(
        layout=pipeline.get_bind_group_layout(0),
        entries=[
            {"binding": 0, "resource": sampler},
            {"binding": 1, "resource": input_texture.create_view()},
            {"binding": 2, "resource": {"buffer": uniform_buffer, "offset": 0, "size": params.nbytes}},
        ],
    )

    encoder = device.create_command_encoder()
    render_pass = encoder.begin_render_pass(
        color_attachments=[
            {
                "view": output_texture.create_view(),
                "clear_value": (0.0, 0.0, 0.0, 0.0),
                "load_op": "clear",
                "store_op": "store",
            }
        ]
    )
    render_pass.set_pipeline(pipeline)
    render_pass.set_bind_group(0, bind_group)
    render_pass.draw(4)
    render_pass.end()
    device.queue.submit([encoder.finish()])
    return output_texture


def _read_wgpu_texture(device: Any, wgpu: Any, texture: Any, width: int, height: int) -> np.ndarray:
    unpadded_bytes_per_row = width * 4
    padded_bytes_per_row = ((unpadded_bytes_per_row + 255) // 256) * 256
    buffer_size = padded_bytes_per_row * height
    readback_buffer = device.create_buffer(size=buffer_size, usage=wgpu.BufferUsage.COPY_DST | wgpu.BufferUsage.MAP_READ)
    encoder = device.create_command_encoder()
    encoder.copy_texture_to_buffer(
        {"texture": texture},
        {"buffer": readback_buffer, "bytes_per_row": padded_bytes_per_row, "rows_per_image": height},
        (width, height, 1),
    )
    device.queue.submit([encoder.finish()])
    readback_buffer.map_sync(wgpu.MapMode.READ)
    try:
        mapped = readback_buffer.read_mapped()
        array = np.frombuffer(mapped, dtype=np.uint8).reshape((height, padded_bytes_per_row))
        trimmed = array[:, :unpadded_bytes_per_row].reshape((height, width, 4))
        return trimmed[..., :3].astype(np.float32) / 255.0
    finally:
        readback_buffer.unmap()


def _resolve_sharpness(config: UpscaleConfig) -> float:
    default_value = float(_SHADER_DEFAULTS[config.method]["default_sharpness"])
    if config.shader_sharpness is None:
        return default_value
    return float(config.shader_sharpness)


def _resize(image: np.ndarray, scale_factor: int) -> np.ndarray:
    array = to_float32(image)
    height, width = array.shape[:2]
    resized = cv2.resize(array, (width * scale_factor, height * scale_factor), interpolation=cv2.INTER_CUBIC)
    if resized.ndim == 2:
        resized = resized[..., np.newaxis]
    return clip_image(resized)


def _optional_denoise(image: np.ndarray, enabled: bool, sigma_color: float) -> np.ndarray:
    # [C_PO_03_01_09] float32 fast-path: the compat chain re-ran to_float32 (a full
    # clip-copy) at every helper hop on already-normalized data.
    array = image if image.dtype == np.float32 else to_float32(image)
    if not enabled:
        return array
    return clip_image(cv2.bilateralFilter(array, d=5, sigmaColor=sigma_color, sigmaSpace=3.0))


def _edge_weight(image: np.ndarray) -> np.ndarray:
    array = image if image.dtype == np.float32 else to_float32(image)
    if array.shape[2] == 1:
        gray = array[..., 0]
    else:
        gray = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    laplacian = np.abs(cv2.Laplacian(gray, cv2.CV_32F, ksize=3))
    smoothed = cv2.GaussianBlur(laplacian, (0, 0), 1.0)
    normalized = smoothed / (float(smoothed.max()) + 1e-6)
    return (0.35 + 0.65 * normalized)[..., np.newaxis].astype(np.float32)


def _detail_boost(image: np.ndarray, amount: float, sigma: float = 0.85) -> np.ndarray:
    array = image if image.dtype == np.float32 else to_float32(image)
    blurred = cv2.GaussianBlur(array, (0, 0), sigma)
    if blurred.ndim == 2:
        blurred = blurred[..., np.newaxis]
    detail = array - blurred
    return clip_image(array + amount * detail * _edge_weight(array))


def _luma_upscale(image: np.ndarray, scale_factor: int, detail_amount: float, detail_sigma: float) -> np.ndarray:
    array = image if image.dtype == np.float32 else to_float32(image)
    if array.shape[2] == 1:
        return _detail_boost(_resize(array, scale_factor), detail_amount, sigma=detail_sigma)

    ycrcb = cv2.cvtColor(array, cv2.COLOR_RGB2YCrCb)
    y_channel, cr_channel, cb_channel = cv2.split(ycrcb)

    upscaled_luma = _resize(y_channel[..., np.newaxis], scale_factor)[..., 0]
    upscaled_luma = _detail_boost(upscaled_luma[..., np.newaxis], detail_amount, sigma=detail_sigma)[..., 0]

    upscaled_cr = _resize(cr_channel[..., np.newaxis], scale_factor)[..., 0]
    upscaled_cb = _resize(cb_channel[..., np.newaxis], scale_factor)[..., 0]

    # [C_PO_03_01_09] cv2.merge — channels are already float32; np.stack + astype paid
    # an extra full-frame copy at upscaled resolution.
    merged = cv2.merge([upscaled_luma, upscaled_cr, upscaled_cb])
    return clip_image(cv2.cvtColor(merged, cv2.COLOR_YCrCb2RGB))


def _fsr_compat_upscale(image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    prefiltered = _optional_denoise(image, config.shader_denoise, sigma_color=0.07)
    return _luma_upscale(prefiltered, config.scale_factor, _resolve_sharpness(config), 0.8)


def _fsrcnnx_compat_upscale(image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    prefiltered = _optional_denoise(image, config.shader_denoise, sigma_color=0.05)
    return _luma_upscale(prefiltered, config.scale_factor, _resolve_sharpness(config), 0.7)


def _vsr_compat_upscale(image: np.ndarray, config: UpscaleConfig) -> np.ndarray:
    prefiltered = _optional_denoise(image, config.shader_denoise, sigma_color=0.09)
    return _luma_upscale(prefiltered, config.scale_factor, _resolve_sharpness(config), 1.1)