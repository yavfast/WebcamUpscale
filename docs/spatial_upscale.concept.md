# Просторовий апскейл (Spatial Super-Resolution)  {#C_SUP}

> **Code:** C_SUP
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from C_WUS)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** high
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_SUP](./spatial_upscale.sp.md)
> **Plan:** [spatial_upscale.plan.md](./spatial_upscale.plan.md)
>
> Етап [6] піпелайну: просторове підвищення роздільної здатності одного
> зображення через інтерполяцію, нейромережеві моделі або shader-compatible
> backend'и.

## 1. Philosophy  {#C_SUP_01}

### 1.1. Core Principle  {#C_SUP_01_01}

Просторовий апскейл перетворює LR-зображення (після часового накопичення та
відновлення різкості) у HR-зображення з вищою роздільною здатністю. Етап
підтримує широкий спектр методів: від простої інтерполяції до state-of-the-art
нейромережевих моделей та shader-compatible backend'ів для порівняльного
аналізу.

Shader-based path є допоміжним, а не альтернативою motion-aware temporal частині.
Він може працювати:
- як single-frame baseline на одному вибраному кадрі
- як fast post-processing поверх accumulated/restored LR зображення
- як optional vendor-specific benchmark path (RTX Video Super Resolution-class)

### 1.2. Design Constraints  {#C_SUP_01_02}

**Scope IS:**
- Просторове підвищення роздільної здатності (x2, x4)
- Bicubic інтерполяція (baseline)
- Neural SR: Real-ESRGAN, SwinIR, HAT
- Multi-frame SR (MFSR) — через AccumulateFrames(strategy=SUBPIXEL)
- Shader-compatible backend'и: FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT
- Shader runtime selection: AUTO, COMPAT, OPENGL_GLSL, VULKAN_WGPU

**Scope IS NOT:**
- Часове накопичення кадрів — це етап [4]
- DeBlur / деконволюція — це етап [5] (C_DBL)
- FFT-фільтрація — це етап [7] (C_FFT)
- FSR2/FSR3/DLSS-class temporal game upscalers — не підходять для webcam streams,
  бо покладаються на motion vectors / depth buffers, яких камера не надає

**Rollback strategy:** Якщо апскейл не покращує якість (за PSNR/SSIM),
можна переключити метод або вимкнути етап. Shader methods мають fallback
на COMPAT runtime при недоступності зовнішнього runtime.

## 2. Domain Model  {#C_SUP_02}

### 2.1. Key Entities  {#C_SUP_02_01}

| Entity | Spec Reference | Description |
|--------|---------------|-------------|
| UpscaleConfig | [SP_SUP_01_01](./spatial_upscale.sp.md#SP_SUP_01_01) | Конфігурація просторового апскейлу (метод, scale, shader params) |
| UpscaleResult | [SP_SUP_01_02](./spatial_upscale.sp.md#SP_SUP_01_02) | Результат апскейлу: HR зображення та метадані |

## 3. Mechanisms  {#C_SUP_03}

### 3.1. Core Algorithm  {#C_SUP_03_01}

**3.1.1. Методи апскейлу**

| Method | Type | Description |
|--------|------|-------------|
| **BICUBIC** | Interpolation | Baseline, без навчання. `cv2.resize(INTER_CUBIC)` |
| **REAL_ESRGAN** | Neural SR | Нейромережа, тренована на реальних деградаціях (шум, стиснення, blur). Найпопулярніший pretrained SR; підтримка x2, x4 |
| **SWINIR** | Neural SR | Transformer-based SR модель з високою якістю. Потребує більше VRAM |
| **HAT** | Neural SR | Transformer-based SR з найвищими метриками якості |
| **MFSR** | Multi-frame | Класичний підхід: shift-and-add або iterative back-projection на основі субпіксельних зміщень. SR виконується в AccumulateFrames(strategy=SUBPIXEL) через fusion на HR-сітці |
| **FSR_COMPAT** | Shader-compatible | Швидкий single-frame edge-adaptive upscaler з вбудованим sharpening. Корисний як дешевий GPU baseline або post-accumulation enhancer |
| **FSRCNNX_COMPAT** | Shader-compatible | Важчі single-frame shader pipelines з вищою суб'єктивною якістю, часто орієнтовані на luma plane та фіксований scale factor |
| **VSR_COMPAT** | Shader-compatible | Denoise + detail-preserving upscale compatibility preset. Моделюється як opaque optional backend Spatial Upscaler stage |

**3.1.2. Shader-compatible шлях**

Практичне трактування shader-compatible методів:

- **FSR.glsl-подібні шейдери** належать до просторового класу. Вони можуть
  замінити bicubic у single-frame або post-accumulation режимі, але не
  замінюють Motion Analyzer / Temporal Accumulator.
- **FSRCNNX-подібні шейдери** розглядаються як shader-embedded neural upscale:
  якісніші за FSR-class, але жорсткіше прив'язані до render backend, scale band
  і порядку проходів.
- **RTX VSR аналоги** моделюються як opaque optional backend того самого
  Spatial Upscaler stage. Вони корисні для benchmark comparison на підтримуваних
  GPU, але не входять до обов'язкових інваріантів core pipeline.
- **FSR2/FSR3/DLSS-class temporal game upscalers** не вважаються plain-shader
  рішенням для webcam streams, бо покладаються на motion vectors / depth buffers,
  яких камера не надає. Часовий виграш у цьому проєкті має походити з власної
  multi-frame registration, а не з зовнішнього game-style temporal upscaler.

**3.1.3. Shader Runtime Architecture**

Shader-compatible methods підтримують кілька runtime'ів:

| Runtime | Description |
|---------|-------------|
| **AUTO** | Спроба `OPENGL_GLSL` → `VULKAN_WGPU` → `COMPAT` |
| **COMPAT** | Внутрішня CPU/OpenCV реалізація, що імітує shader поведінку |
| **OPENGL_GLSL** | Multi-pass EGL/OpenGL GLSL runtime (ModernGL + glcontext) |
| **VULKAN_WGPU** | Vulkan-backed offscreen runtime (wgpu) |

Adapter boundary залишається стабільним — майбутні shader packs або richer
runtime providers можуть замінити internals без зміни outer pipeline contract.

**3.1.4. Luma-Chroma Separation для Shader Methods**

Аналогічно до DeBlur (v1.7), shader-compatible upscalers (FSR_COMPAT,
FSRCNNX_COMPAT, VSR_COMPAT) виконують detail boost лише по luma каналу
для уникнення хроматичних артефактів.

## 4. Integration Points  {#C_SUP_04}

### 4.1. Dependencies  {#C_SUP_04_01}

- **Вхід:** Зображення після DeBlur (етап [5]) або після часового накопичення (етап [4])
- **OpenCV** — bicubic resize, shader-compatible COMPAT backend
- **PyTorch** — Real-ESRGAN, SwinIR, HAT inference
- **basicsr / realesrgan** — Real-ESRGAN pretrained models
- **ModernGL + glcontext** — OpenGL GLSL shader runtime
- **wgpu** — Vulkan shader runtime
- **shader_runtime.py** — adapter seam для shader-compatible methods

### 4.2. API Surface  {#C_SUP_04_02}

Один контракт:
- `UpscaleImage(image, config) → UpscaleResult` — просторове підвищення роздільної здатності

Routing:
- `method == MFSR` → SR виконується в AccumulateFrames, не через UpscaleImage
- `method ∈ {FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT}` → маршрутизація через shader_runtime adapter
- `method ∈ {REAL_ESRGAN, SWINIR, HAT}` → Neural model inference
- `method == BICUBIC` → cv2.resize

### 4.3. Relationship to Other Stages  {#C_SUP_04_03}

| Stage | Relationship |
|-------|-------------|
| [4] Temporal Accumulation | Попередній етап — подає накопичене LR зображення; MFSR виконується тут |
| [5] DeBlur | Попередній етап — подає відновлене зображення |
| [7] FFT Filter | Наступний етап — пост-апскейл підсилення контрасту на HR зображенні |
| [8] AI Correction | Наступний етап — нейромережева пост-корекція |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
