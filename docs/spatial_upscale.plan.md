# Implementation Plan: Просторовий апскейл (Spatial Upscale)  {#PL_SUP}

> **Code:** PL_SUP
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from PL_WUS)
>
> **Concept:** [C_SUP](./spatial_upscale.concept.md)
> **Specification:** [SP_SUP](./spatial_upscale.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
>
> Імплементація етапу [6] просторового апскейлу: bicubic, neural SR
> (Real-ESRGAN, SwinIR, HAT), MFSR routing, shader-compatible backend'и
> (FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT) з multi-runtime підтримкою.

## Goal

Реалізувати модуль `upscale.py` з повним набором методів просторового апскейлу
та `shader_runtime.py` як adapter seam для shader-compatible backend'ів.
Підтримка COMPAT, OPENGL_GLSL та VULKAN_WGPU runtime'ів.

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Image processing | OpenCV (cv2) + NumPy | De-facto стандарт для CV, GPU-прискорення через CUDA |
| Neural SR | Real-ESRGAN (PyTorch) | Найпопулярніший pretrained SR; підтримка x2, x4 |
| Neural SR alt | SwinIR, HAT (PyTorch) | Вищі метрики якості; потребують більше VRAM |
| Optional shader runtime | ModernGL + glcontext, wgpu | Standalone EGL/OpenGL multi-pass GLSL runtime plus Vulkan-backed offscreen runtime |

## Progress

- [x] Phase 5 — Spatial upscaling (upscale.py)
- [x] Phase 12 — Shader-compatible backends & modes

## Phases

### Phase 5 — Spatial upscaling (`upscale.py`) [TODO]

> Origin: [PL_WUS Phase 5](./webcam_upscale.plan.md#PL_WUS)

**Depends on:** Phase 1 (PL_WUS)
**Implements:** [SP_SUP_02_01](./spatial_upscale.sp.md#SP_SUP_02_01) UpscaleImage

What to implement:
| Method | Approach | Key dependency |
|--------|----------|---------------|
| BICUBIC | `cv2.resize(INTER_CUBIC)` | OpenCV |
| REAL_ESRGAN | RealESRGAN pretrained model inference | basicsr, realesrgan (PyTorch) |
| SWINIR | SwinIR pretrained model inference | PyTorch |
| HAT | HAT pretrained model inference | PyTorch |
| FSR_COMPAT | Edge-aware resize + controlled sharpening compatibility preset | OpenCV + NumPy |
| FSRCNNX_COMPAT | Luma-first detail reconstruction compatibility preset | OpenCV + NumPy |
| VSR_COMPAT | Denoise + detail-preserving upscale compatibility preset | OpenCV + NumPy |
| MFSR | Handled in accumulation (subpixel fusion) | — |

Pseudocode sketch:

    def upscale_image(image: np.ndarray, config: UpscaleConfig) -> UpscaleResult:
        if config.method == BICUBIC:
            h, w = image.shape[:2]
            result = cv2.resize(image, (w * config.scale_factor, h * config.scale_factor),
                                interpolation=cv2.INTER_CUBIC)
        elif config.method == REAL_ESRGAN:
            model = load_realesrgan(config.model_path, config.device)
            result = model.enhance(image)
        ...

Notes:
- Real-ESRGAN: використати пакет `realesrgan` або `basicsr` для завантаження та inference
- SwinIR/HAT: завантажити pretrained weights, реалізувати inference wrapper
- Shader-compatible methods: реалізувати через окремий adapter seam (`shader_runtime.py`) так, щоб майбутній зовнішній GLSL/Vulkan runtime міг замінити внутрішню реалізацію без зміни API
- Model caching: завантажувати модель один раз, кешувати в пам'яті
- Device handling: автодетект GPU, fallback на CPU
- Для скачування моделей: скрипт `download_models.py` або lazy download при першому використанні

### Phase 12 — Shader-compatible backends & modes (`models.py`, `shader_runtime.py`, `upscale.py`, `pipeline.py`, `static/`) [DONE]

> Origin: [PL_WUS Phase 12](./webcam_upscale.plan.md#PL_WUS)

**Depends on:** Phases 1, 5, 7, 8, 9 (PL_WUS)
**Implements:** [SP_SUP_01_01](./spatial_upscale.sp.md#SP_SUP_01_01), [SP_WUS_01_13](./webcam_upscale.sp.md#SP_WUS_01_13), [SP_WUS_01_14](./webcam_upscale.sp.md#SP_WUS_01_14), [SP_SUP_02_01](./spatial_upscale.sp.md#SP_SUP_02_01), [SP_WUS_02_11](./webcam_upscale.sp.md#SP_WUS_02_11), [SP_WUS_02_12](./webcam_upscale.sp.md#SP_WUS_02_12)

What to implement:
| Area | Change | Purpose |
|------|--------|---------|
| Data model | Extend `UpscaleMethod` with `FSR_COMPAT`, `FSRCNNX_COMPAT`, `VSR_COMPAT` and `PipelineMode` with `SHADER_ONLY`, `TEMPORAL_SHADER` | Formal shader-compatible control surface |
| Validation | Add mode-to-method invariants and shader parameter validation | Prevent invalid mode/backend combinations |
| Runtime adapter | Introduce `shader_runtime.py` with compatibility backends, multi-pass OpenGL GLSL path, Vulkan/wgpu path, and capability metadata | Keep backend execution isolated from pipeline orchestration |
| Upscale stage | Route shader-compatible methods through adapter seam | Allow current CPU/OpenCV implementation and future external runtime |
| Pipeline | Support `SHADER_ONLY` and `TEMPORAL_SHADER` compare/run flows | Expose shader paths as first-class modes |
| Frontend/API | Add method/mode options and wire compare matrix | Make shader paths reachable from UI |
| Tests | Add unit + pipeline coverage for shader-compatible methods and modes | Lock expected behavior |

Notes:
- This phase now implements shader-inspired compatibility presets plus two real external runtimes: multi-pass `OPENGL_GLSL` and `VULKAN_WGPU` via `wgpu`.
- Temporal accumulation remains project-native; a true external temporal shader runtime would still require additional inputs such as motion vectors, jitter, reset semantics, and richer capability queries.
- The adapter boundary should remain stable so future shader packs or richer runtime providers can replace internals without changing the outer pipeline contract.

## Implementation Notes

- Shader-compatible methods використовують adapter seam (`shader_runtime.py`) для ізоляції
  backend execution від pipeline orchestration.
- Runtime selection: AUTO → OPENGL_GLSL → VULKAN_WGPU → COMPAT (graceful fallback).
- Luma-chroma separation для shader methods: detail boost лише по luma каналу (v1.7).
- MFSR не є самостійним Spatial Upscaler — SR виконується всередині
  AccumulateFrames(strategy=SUBPIXEL). Pipeline маршрутизує MFSR в обхід UpscaleImage.
- Model caching: нейромережеві моделі завантажуються один раз, кешуються в пам'яті.
- Device handling: автодетект GPU, fallback на CPU.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
