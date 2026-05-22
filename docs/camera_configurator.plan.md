# Implementation Plan: Adaptive Camera Configuration  {#PL_CAM}

> **Code:** PL_CAM
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.2 — added SceneAnalysis phase, reordered phases)
>
> **Concept:** [C_CAM](./camera_configurator.concept.md)
> **Specification:** [SP_CAM](./camera_configurator.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
> **Depends on concepts:** [C_PO](./pipeline_optimization.concept.md) (optimization: cv2.UMat, optimized libs)
>
> Реалізація адаптивного налаштування камери через V4L2/OpenCV API

## Goal

Розширити існуючий модуль `capture.py` повноцінним адаптивним режимом камери:
аналіз гістограми та колориметрії початкових кадрів, автоматичний підбір усіх
параметрів камери (exposure/gain/contrast/gamma/saturation/white_balance/backlight)
на основі характеристик сцени, та періодична ре-адаптація у video stream mode.

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Camera API | OpenCV (cv2) + V4L2 (v4l2-ctl) | Стандарт для доступу до камер; V4L2 для реальних діапазонів контролів |
| Image processing | NumPy | Аналіз гістограми, обчислення середньої яскравості |
| Color space conversion | OpenCV (cv2.cvtColor) | Конвертація RGB→Lab для colorfulness metric та WB estimation. Оптимізована реалізація, не ручний код |
| Noise estimation | OpenCV (cv2.Laplacian) | Laplacian-based noise estimation. Hardware-accelerated через cv2 |
| Histogram | NumPy (np.percentile) | Vectorized percentile computation. Не ручна реалізація |
| GPU acceleration | cv2.UMat (OpenCL) де можливо | Рівень 1 за [C_PO] — мінімальні зміни коду, auto-dispatch на GPU |
| Language | Python 3.11+ | Стандарт для CV/ML |

## Progress

- [x] Phase 1 — Basic Adaptive Camera (exposure/gain/brightness)
- [x] Phase 2 — SceneAnalysis Model + AnalyzeScene Contract
- [x] Phase 3 — Frame Analysis Helpers (colorfulness, backlight ratio, histogram, noise, color cast)
- [x] Phase 4 — Adaptive Parameter Algorithms (gamma, saturation, WB, backlight)
- [x] Phase 5 — Unified Adaptive Pipeline Integration

## Phases

### Phase 1 — Basic Adaptive Camera (`capture.py`) [DONE]

**Depends on:** CameraConfig adaptive fields from [SP_CAM_01_01](./camera_configurator.sp.md#SP_CAM_01_01)
**Implements:** [SP_CAM_02_02](./camera_configurator.sp.md#SP_CAM_02_02) ConfigureCamera (adaptive mode — exposure/gain/brightness only)

What was implemented:
- `_analyze_brightness(frames)` → mean brightness (0..255)
- `adaptive_configure_camera()` — adjusts gain and brightness_hw based on scene brightness
- Threshold-based re-adaptation check (brightness_change_threshold)

Existing code location: `src/webcam_upscale/capture.py:201-248`

---

### Phase 2 — SceneAnalysis Model (`models.py`) [DONE]

**Depends on:** Phase 1 (existing CameraConfig, CameraControlInfo models)
**Implements:** [SP_CAM_01_04](./camera_configurator.sp.md#SP_CAM_01_04) SceneAnalysis data structure

Add `SceneAnalysis` model to `models.py`:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| mean_brightness | float | — | 0..255, mean brightness |
| colorfulness | float | — | ≥ 0, Hasler-Süsstrunk metric |
| backlight_ratio | float | — | > 0, border/center brightness |
| histogram_percentiles | tuple[float,float,float,float,float] | — | (p1, p5, p50, p95, p99) |
| dynamic_range | float | — | 0..1, (p99-p1)/255 |
| estimated_noise_level | float | — | 0..1, normalized noise |
| color_cast | tuple[float, float] | — | (a_mean, b_mean) in Lab |
| num_frames_analyzed | int | — | > 0 |

Notes:
- Follows same pattern as other Result models (PreCorrectionResult, FFTFilterResult)
- Pydantic ModelBase with validators for constraints
- No numpy arrays — all scalar/tuple fields, easily serializable

---

### Phase 3 — Frame Analysis Helpers (`capture.py`) [DONE]

**Depends on:** Phase 2
**Implements:** [SP_CAM_02_03](./camera_configurator.sp.md#SP_CAM_02_03) AnalyzeScene contract, [C_CAM_04_07](./camera_configurator.concept.md#C_CAM_04_07) scene analysis

Implement `analyze_scene()` function that collects all metrics from sample frames.
Builds on existing `_analyze_brightness()` (Phase 1), adds new analysis helpers:

| Function | Input | Output | Purpose |
|----------|-------|--------|---------|
| `analyze_scene(frames)` | list[Frame] | SceneAnalysis | Public API — full scene analysis [SP_CAM_02_03] |
| `_analyze_colorfulness(frames)` | list[Frame] | float | Colorfulness metric (Hasler & Süsstrunk) |
| `_analyze_backlight_ratio(frames)` | list[Frame] | float | Center/border brightness ratio |
| `_analyze_histogram_percentiles(frames)` | list[Frame] | tuple[5] | Histogram p1,p5,p50,p95,p99 |
| `_estimate_noise_level(frames)` | list[Frame] | float | Laplacian-based noise estimation |
| `_analyze_color_cast(frames)` | list[Frame] | tuple[2] | Mean a,b channels in Lab space |

Pseudocode sketch — `analyze_scene` (orchestrator):

    FUNCTION analyze_scene(frames):
        IF NOT frames: RETURN None
        RETURN SceneAnalysis(
            mean_brightness = _analyze_brightness(frames),          // existing
            colorfulness = _analyze_colorfulness(frames),
            backlight_ratio = _analyze_backlight_ratio(frames),
            histogram_percentiles = _analyze_histogram_percentiles(frames),
            dynamic_range = (p99 - p1) / 255.0,
            estimated_noise_level = _estimate_noise_level(frames),
            color_cast = _analyze_color_cast(frames),
            num_frames_analyzed = len(frames))

Pseudocode sketch — `_analyze_colorfulness`:

    FUNCTION _analyze_colorfulness(frames):
        IF NOT frames: RETURN 30.0
        total_c = 0.0
        FOR frame IN frames:
            lab = cv2.cvtColor(frame_as_uint8, cv2.COLOR_RGB2LAB)
            a = lab[:,:,1].astype(float) - 128
            b = lab[:,:,2].astype(float) - 128
            C = sqrt(std(a)² + std(b)²) + 0.3 * sqrt(mean(a)² + mean(b)²)
            total_c += C
        RETURN total_c / len(frames)

Pseudocode sketch — `_analyze_histogram_percentiles`:

    FUNCTION _analyze_histogram_percentiles(frames):
        all_pixels = CONCATENATE([to_gray(f).flatten() FOR f IN frames])
        RETURN PERCENTILE(all_pixels, [1, 5, 50, 95, 99])

Pseudocode sketch — `_estimate_noise_level`:

    FUNCTION _estimate_noise_level(frames):
        estimates = []
        FOR frame IN frames:
            gray = to_gray_uint8(frame)
            laplacian = cv2.Laplacian(gray, cv2.CV_32F)
            estimates.APPEND(std(laplacian) / 255.0)
        RETURN clamp(mean(estimates), 0.0, 1.0)

Notes:
- All helpers operate on RGB frames (Frame.pixels); convert to uint8 if float32
- `analyze_scene()` is the public API; `_analyze_*` are private helpers
- Colorfulness metric range: ~0 (grayscale) to ~100+ (highly colorful)
- Noise estimation via Laplacian standard deviation — fast, good proxy
- Color cast: values near (0,0) = neutral, positive a = warm, positive b = yellow

C_PO compliance:
- Всі cv2-операції (cvtColor, Laplacian) — оптимізовані бібліотечні реалізації, не ручний код
- Всі numpy-операції (std, mean, percentile) — vectorized, не циклічні
- Не hot path (5–10 sample frames), але при UMat-ready реалізації — автоматичне
  GPU-прискорення при наявності OpenCL (C_PO Level 1)

---

### Phase 4 — Adaptive Parameter Algorithms (`capture.py`) [DONE]

**Depends on:** Phase 3
**Implements:** [C_CAM_04_02](./camera_configurator.concept.md#C_CAM_04_02) adaptive gamma, [C_CAM_04_03](./camera_configurator.concept.md#C_CAM_04_03) adaptive saturation, [C_CAM_04_04](./camera_configurator.concept.md#C_CAM_04_04) white balance, [C_CAM_04_05](./camera_configurator.concept.md#C_CAM_04_05) adaptive backlight

Pure computation functions that take analysis results and return parameter values:

| Function | Input | Output | Concept ref |
|----------|-------|--------|-------------|
| `_compute_adaptive_gamma(brightness, target)` | float, float | int | [C_CAM_04_02] |
| `_compute_adaptive_saturation(colorfulness, capabilities)` | float, CameraControlInfo | int | [C_CAM_04_03] |
| `_compute_adaptive_backlight(ratio, capabilities)` | float, CameraControlInfo | int | [C_CAM_04_05] |

Pseudocode sketch — `_compute_adaptive_gamma`:

    FUNCTION _compute_adaptive_gamma(brightness, target_brightness):
        IF brightness <= 1.0 OR brightness >= 254.0:
            RETURN 100  // avoid log(0), fallback to linear
        gamma_value = round(100 * (log(target_brightness / 255) / log(brightness / 255)))
        RETURN clamp(gamma_value, 72, 200)

Pseudocode sketch — `_compute_adaptive_saturation`:

    FUNCTION _compute_adaptive_saturation(colorfulness, ctrl: CameraControlInfo):
        sat_default = ctrl.default_value
        IF colorfulness > 60:
            sat = round(sat_default * 0.90)   // reduce oversaturation
        ELIF colorfulness < 15:
            sat = round(sat_default * 1.05)   // mild boost for dull scenes
        ELSE:
            sat = sat_default                  // neutral — no change
        RETURN clamp(sat, ctrl.min_value, ctrl.max_value)

Pseudocode sketch — `_compute_adaptive_backlight`:

    FUNCTION _compute_adaptive_backlight(ratio, ctrl: CameraControlInfo):
        IF ratio > 1.8:
            RETURN ctrl.max_value              // strong backlight → max compensation
        ELIF ratio < 1.0:
            RETURN ctrl.min_value              // center brighter → disable
        ELSE:
            RETURN ctrl.default_value          // mild → keep default

White balance strategy (inline in Phase 4, no separate function):
- Query capabilities for `auto_white_balance` control
- If supported → enable AWB (set auto_white_balance=1)
- If not supported → leave white_balance_temperature at camera default
- No manual color temp estimation in v1.2 (defer to Pre-Correction stage [C_PCR])

Notes:
- All `_compute_*` functions are pure (no side effects, no camera access)
- Camera control ranges come from CameraControlInfo queried in Phase 1
- `math.log` used for gamma formula — handle edge cases (brightness ≈ 0 or ≈ 255)

---

### Phase 5 — Unified Adaptive Pipeline (`capture.py`) [DONE]

**Depends on:** Phases 3, 4
**Implements:** [C_CAM_04_08](./camera_configurator.concept.md#C_CAM_04_08) full adaptive pipeline, [SP_CAM_02_02](./camera_configurator.sp.md#SP_CAM_02_02) ConfigureCamera (complete adaptive mode)

Refactor `adaptive_configure_camera()` to orchestrate the full adaptive cycle.
Key change: scene analysis is **always** performed (returns `SceneAnalysis`),
but hardware parameter adjustment only happens in adaptive mode.

1. **Analyze sample frames** via `analyze_scene()` (Phase 3):
   - Always called — produces SceneAnalysis for downstream stages
   - Uses all metrics: brightness, colorfulness, backlight_ratio, histogram, noise, color_cast

2. **If adaptive mode** — compute adjusted parameters using SceneAnalysis:
   - exposure/gain/brightness ← mean_brightness vs target (existing Phase 1 logic)
   - gamma ← `_compute_adaptive_gamma(brightness, target)` (Phase 4)
   - saturation ← `_compute_adaptive_saturation(colorfulness, ctrl)` (Phase 4)
   - backlight_comp ← `_compute_adaptive_backlight(ratio, ctrl)` (Phase 4)
   - white_balance ← enable AWB if supported (Phase 4 strategy)

3. **Apply in correct order** per [C_CAM_04_08]:
   sharpness (fixed) → gamma → white_balance → exposure/gain/brightness →
   contrast → saturation → backlight_compensation

4. **Return both** applied params AND SceneAnalysis

Pseudocode sketch:

    FUNCTION adaptive_configure_camera(camera_index, config, sample_frames):
        // Step 1: Always analyze scene (for downstream stages)
        scene = analyze_scene(sample_frames or [])

        IF NOT config.enabled OR NOT config.adaptive:
            applied, skipped, clamped = configure_camera(camera_index, config)
            RETURN (applied, skipped, clamped, scene)

        capabilities = query_camera_capabilities(camera_index)
        supported = {c.name: c FOR c IN capabilities.controls}

        // Step 2: Check threshold (brightness is primary trigger)
        target = config.target_brightness
        IF scene IS NOT None:
            brightness = scene.mean_brightness
        ELSE:
            brightness = 128.0
        delta = abs(brightness - target) / max(target, 1.0)
        IF delta < config.brightness_change_threshold:
            applied, skipped, clamped = configure_camera(camera_index, config)
            RETURN (applied, skipped, clamped, scene)

        // Step 3: Build adjusted config
        adjusted = copy(config)

        // Gamma
        IF "gamma" IN supported:
            adjusted.gamma = _compute_adaptive_gamma(brightness, target)

        // Saturation
        IF "saturation" IN supported AND scene IS NOT None:
            adjusted.saturation = _compute_adaptive_saturation(
                scene.colorfulness, supported["saturation"])

        // Backlight
        IF "backlight_compensation" IN supported AND scene IS NOT None:
            adjusted.backlight_compensation = _compute_adaptive_backlight(
                scene.backlight_ratio, supported["backlight_compensation"])

        // Exposure/gain/brightness (existing Phase 1 logic)
        IF brightness < target * 0.7:
            // dark scene adjustments...
        ELIF brightness > target * 1.3:
            // bright scene adjustments...

        applied, skipped, clamped = configure_camera(camera_index, adjusted)
        RETURN (applied, skipped, clamped, scene)

Changes to existing code:
- Refactor `adaptive_configure_camera()` in `capture.py:216-248`
- **Return type changes:** add `SceneAnalysis | None` as 4th element of return tuple
- Add `import math` for `math.log` in gamma formula
- No changes to `configure_camera()` — it remains the low-level applicator
- No changes to CameraConfig model — all needed fields already exist
- Callers of `adaptive_configure_camera()` need to handle the extra return value

## Implementation Notes

**Implementation module:** `src/webcam_upscale/capture.py`

Модуль вже містить:
- `query_camera_capabilities()` — опитування камери (line 104)
- `configure_camera()` — застосування параметрів (line 152)
- `_analyze_brightness()` — аналіз яскравості (line 201)
- `adaptive_configure_camera()` — базовий адаптивний режим (line 216)

Фази 2-5 додають `SceneAnalysis` модель, нові analysis helpers та розширюють
`adaptive_configure_camera()`. Фіксований режим (`config.adaptive == false`)
залишається без змін, але `SceneAnalysis` збирається завжди.

**Model dependencies:**
- CameraConfig (`models.py:616`): `saturation`, `gamma`, `backlight_compensation` — всі `int | None`, вже існують
- **Новий:** `SceneAnalysis` model — додається у Phase 2
- `adaptive_configure_camera()` return type змінюється: додається `SceneAnalysis | None`

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.3 — All 5 phases DONE. Implementation: histogram-adaptive algorithms (not fixed targets), command queue in CameraService, real-time histogram UI with p5/p50/p95 percentile markers, camera discovery via v4l2-ctl, atexit camera cleanup |
| 2026-05-22 | v1.2 — Added Phase 2 (SceneAnalysis model); Renumbered phases 2→3, 3→4, 4→5; Phase 3 now includes full scene analysis (histogram, noise, color cast) beyond just colorfulness/backlight; Phase 5 always collects SceneAnalysis, returns it to callers for downstream use |
| 2026-05-22 | v1.1 — Added phases for frame analysis helpers, adaptive parameter algorithms, unified pipeline integration. Concept ref: [C_CAM_04_02]–[C_CAM_04_08] |
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
