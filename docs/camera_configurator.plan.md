# Implementation Plan: Adaptive Camera Configuration  {#PL_CAM}

> **Code:** PL_CAM
> **Status:** in-progress
> **Created:** 2026-05-22
> **Updated:** 2026-06-07 (v1.8 — Phase 11 [TODO]: mathematically-grounded auto-exposure)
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
- [x] Phase 6 — Saturation Histogram Analysis (SceneAnalysis v1.4)
- [x] Phase 7 — Histogram-Based Coupled-Pair Algorithms
- [x] Phase 8 — Updated Adaptive Pipeline Integration
- [x] Phase 9 — Stable Saturation Algorithm (p50 control, gamma decoupled, UI race fix)
- [x] Phase 10 — Full dynamic V4L2 control enumeration + exposure mode
- [x] Phase 11 — Mathematically-grounded auto-exposure (photometric law + entropy max)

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

### Phase 6 — Saturation Histogram Analysis (`capture.py`, `models.py`)

**Depends on:** Phase 3 (existing scene analysis helpers)
**Implements:** [SP_CAM_01_04](./camera_configurator.sp.md#SP_CAM_01_04) SceneAnalysis v1.4 — new saturation metrics

Add saturation histogram metrics to SceneAnalysis and analysis pipeline:

**6a. Model changes** (`models.py`):

Add new fields to `SceneAnalysis`:

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| luma_stddev | float | — | Std dev of luminance histogram |
| sat_percentiles | tuple[float, float, float] | — | (p5, p50, p95) of HSV S channel |
| sat_flatness | float | — | geomean(H)/mean(H), Wiener entropy |
| sat_entropy | float | — | Shannon entropy of saturation histogram |
| sat_peak_ratio | float | — | max(H)/mean(H) |

**6b. New analysis helper** (`capture.py`):

| Function | Input | Output | Purpose |
|----------|-------|--------|---------|
| `_analyze_saturation_histogram(frames)` | list[Frame] | tuple[tuple[3], float, float, float] | Saturation histogram: percentiles, flatness, entropy, peak_ratio |

Pseudocode sketch — `_analyze_saturation_histogram`:

    FUNCTION _analyze_saturation_histogram(frames):
        IF NOT frames: RETURN ((0.0, 128.0, 255.0), 1.0, 8.0, 1.0)
        all_sat = CONCATENATE([cvtColor(to_uint8(f), RGB2HSV)[:,:,1].ravel() FOR f IN frames])
        p5, p50, p95 = PERCENTILE(all_sat, [5, 50, 95])

        // Histogram for flatness/entropy/peak
        hist = np.histogram(all_sat, bins=256, range=(0, 256))[0].astype(float)
        nonzero = hist[hist > 0]
        K = len(nonzero)

        // Flatness (Wiener entropy)
        IF K < 2:
            flatness = 0.0
        ELSE:
            log_geomean = sum(log(nonzero)) / K
            arith_mean = sum(nonzero) / K
            flatness = clamp(exp(log_geomean) / arith_mean, 0.0, 1.0)

        // Shannon entropy
        total = sum(hist)
        probs = nonzero / total
        entropy = -sum(probs * log2(probs))

        // Peak ratio
        peak_ratio = max(hist) / max(mean(hist), 1.0)

        RETURN ((p5, p50, p95), flatness, entropy, peak_ratio)

**6c. Update `analyze_scene()`:** add `luma_stddev` and saturation histogram metrics from `_analyze_saturation_histogram()`.

Notes:
- `cv2.cvtColor(frame, cv2.COLOR_RGB2HSV)` — оптимізована бібліотечна реалізація [C_PO]
- `np.histogram` — vectorized, не ручний код
- `scipy.stats.gmean` НЕ використовувати (додаткова залежність), замість цього — log-based формула
- Flatness обчислюється лише по non-zero bins (уникати log(0))

---

### Phase 7 — Histogram-Based Coupled-Pair Algorithms (`capture.py`)

**Depends on:** Phase 6
**Implements:** [C_CAM_04_01](./camera_configurator.concept.md#C_CAM_04_01) brightness+contrast, [C_CAM_04_02](./camera_configurator.concept.md#C_CAM_04_02) saturation+gamma

Replace existing `_compute_adaptive_gamma()` and `_compute_adaptive_saturation()` with
histogram-based coupled-pair algorithms:

| Function | Input | Output | Concept ref |
|----------|-------|--------|-------------|
| `_compute_brightness_contrast(scene, ctrl_b, ctrl_c, current_b, current_c)` | SceneAnalysis + controls + current values | (int, int) | [C_CAM_04_01] |
| `_compute_saturation_gamma(scene, ctrl_s, ctrl_g, current_s, current_g)` | SceneAnalysis + controls + current values | (int, int) | [C_CAM_04_02] |

Pseudocode sketch — `_compute_brightness_contrast`:

    FUNCTION _compute_brightness_contrast(scene, ctrl_b, ctrl_c, current_b, current_c):
        p5, p50, p95 = scene.histogram_percentiles[1], scene.histogram_percentiles[2], scene.histogram_percentiles[3]
        spread = p95 - p5

        // Brightness: center the histogram (p50 → 128)
        brightness_error = 128.0 - p50
        IF abs(brightness_error) < 5.0:
            brightness_error = 0.0   // deadband
        Kp_b = 0.3
        range_b = ctrl_b.max_value - ctrl_b.min_value
        max_step_b = range_b * 0.20
        b_step = clamp(Kp_b * brightness_error * range_b / 255.0, -max_step_b, max_step_b)
        new_brightness = clamp(round(current_b + b_step), ctrl_b.min_value, ctrl_b.max_value)

        // Contrast: spread the histogram (spread → 220)
        contrast_error = 220.0 - spread
        IF abs(contrast_error) < 10.0:
            contrast_error = 0.0     // deadband
        Kp_c = 0.2
        range_c = ctrl_c.max_value - ctrl_c.min_value
        max_step_c = range_c * 0.20
        c_step = clamp(Kp_c * contrast_error * range_c / 255.0, -max_step_c, max_step_c)
        new_contrast = clamp(round(current_c + c_step), ctrl_c.min_value, ctrl_c.max_value)

        RETURN (new_brightness, new_contrast)

Pseudocode sketch — `_compute_saturation_gamma`:

    FUNCTION _compute_saturation_gamma(scene, ctrl_s, ctrl_g, current_s, current_g):
        p5_s, p50_s, p95_s = scene.sat_percentiles
        spread_s = p95_s - p5_s
        flatness = scene.sat_flatness
        peak_ratio = scene.sat_peak_ratio

        // Saturation: spread the saturation histogram (spread → 200)
        spread_error = 200.0 - spread_s
        IF abs(spread_error) < 10.0:
            spread_error = 0.0       // deadband
        Kp_s = 0.15
        range_s = ctrl_s.max_value - ctrl_s.min_value
        max_step_s = range_s * 0.15
        s_step = clamp(Kp_s * spread_error * range_s / 255.0, -max_step_s, max_step_s)
        new_saturation = clamp(round(current_s + s_step), ctrl_s.min_value, ctrl_s.max_value)

        // Gamma: redistribute (only if flatness is bad AND peak is high)
        new_gamma = current_g
        IF flatness < 0.4 AND peak_ratio > 4.0:
            range_g = ctrl_g.max_value - ctrl_g.min_value
            max_step_g = range_g * 0.15
            IF p50_s < 80:
                g_step = -max(5, round(max_step_g * 0.3))   // gamma↓ boost low sat
            ELIF p50_s > 180:
                g_step = max(5, round(max_step_g * 0.3))    // gamma↑ compress high sat
            ELSE:
                g_step = 0
            new_gamma = clamp(current_g + g_step, ctrl_g.min_value, ctrl_g.max_value)

        RETURN (new_saturation, new_gamma)

Notes:
- Both functions are **pure** (no side effects, no camera access)
- `current_b/c/s/g` are the **previously applied** values (not config defaults)
- PID proportional gains (Kp) are initial estimates; tune empirically
- Remove old `_compute_adaptive_gamma()` and `_compute_adaptive_saturation()`
- Keep `_compute_adaptive_backlight()` — unchanged

---

### Phase 8 — Updated Adaptive Pipeline (`capture.py`)

**Depends on:** Phase 7
**Implements:** [C_CAM_04_08](./camera_configurator.concept.md#C_CAM_04_08) updated pipeline

Refactor `adaptive_configure_camera()` to use coupled-pair algorithms:

1. **Replace** old brightness/gamma/saturation logic with:
   - `_compute_brightness_contrast(scene, ctrl_b, ctrl_c, current_b, current_c)` [C_CAM_04_01]
   - `_compute_saturation_gamma(scene, ctrl_s, ctrl_g, current_s, current_g)` [C_CAM_04_02]

2. **Track current values:** adaptive pipeline needs to know what values were
   **previously applied** (not config defaults). Add tracking state:
   - Store last applied brightness/contrast/saturation/gamma in a module-level dict
     keyed by camera_index.
   - On first call → use camera defaults from CameraControlInfo.
   - On subsequent calls → use last applied values as baseline.

3. **Apply order** per [C_CAM_04_08]:
   sharpness → brightness → contrast → gain → saturation → gamma → backlight

4. **Convergence:** remove `brightness_change_threshold` as trigger.
   Instead, always run optimization but with deadband built into each coupled pair.

5. **Gain** — only if p95 < 80 (last resort, not part of coupled pair).

Pseudocode sketch — updated `adaptive_configure_camera`:

    // Module-level state for PID baseline
    _last_applied: dict[int, dict[str, int]] = {}

    FUNCTION adaptive_configure_camera(camera_index, config, sample_frames):
        scene = analyze_scene(sample_frames or [])

        IF NOT config.enabled OR NOT config.adaptive:
            applied, skipped, clamped = configure_camera(camera_index, config)
            RETURN (applied, skipped, clamped, scene)

        capabilities = query_camera_capabilities(camera_index)
        supported = {c.name: c FOR c IN capabilities.controls}
        adjusted = copy(config)

        // Get baseline (last applied or camera defaults)
        baseline = _last_applied.get(camera_index, {})

        IF scene IS NOT None:
            // Coupled pair 1: brightness + contrast [C_CAM_04_01]
            IF "brightness" IN supported AND "contrast" IN supported:
                cur_b = baseline.get("brightness", supported["brightness"].default_value)
                cur_c = baseline.get("contrast", supported["contrast"].default_value)
                new_b, new_c = _compute_brightness_contrast(
                    scene, supported["brightness"], supported["contrast"], cur_b, cur_c)
                adjusted.brightness = new_b
                adjusted.contrast = new_c

            // Coupled pair 2: saturation + gamma [C_CAM_04_02]
            IF "saturation" IN supported AND "gamma" IN supported:
                cur_s = baseline.get("saturation", supported["saturation"].default_value)
                cur_g = baseline.get("gamma", supported["gamma"].default_value)
                new_s, new_g = _compute_saturation_gamma(
                    scene, supported["saturation"], supported["gamma"], cur_s, cur_g)
                adjusted.saturation = new_s
                adjusted.gamma = new_g

            // Gain — last resort for very dark scenes
            IF "gain" IN supported:
                p95 = scene.histogram_percentiles[3]
                cur_gain = baseline.get("gain", supported["gain"].min_value)
                IF p95 < 80:
                    adjusted.gain = min(cur_gain + 10, supported["gain"].max_value)
                ELSE:
                    adjusted.gain = supported["gain"].min_value

            // Backlight — unchanged [C_CAM_04_05]
            IF "backlight_compensation" IN supported:
                adjusted.backlight_compensation = _compute_adaptive_backlight(
                    scene.backlight_ratio, supported["backlight_compensation"])

        applied, skipped, clamped = configure_camera(camera_index, adjusted)

        // Track applied values for next iteration
        _last_applied[camera_index] = dict(applied)

        RETURN (applied, skipped, clamped, scene)

Changes to existing code:
- Replace `_compute_adaptive_gamma()` → logic merged into `_compute_saturation_gamma()`
- Replace `_compute_adaptive_saturation()` → logic merged into `_compute_saturation_gamma()`
- Add `_compute_brightness_contrast()` — new
- Add `_compute_saturation_gamma()` — new
- Add `_last_applied` module-level state dict
- Remove brightness_change_threshold trigger (deadband is built into coupled pairs)
- Keep `_compute_adaptive_backlight()` — unchanged

---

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

### Phase 9 — Stable Saturation Algorithm + UI Fix (`capture.py`, `camera_service.py`, `app.js`)

**Depends on:** Phase 7 (coupled-pair algorithms), Phase 8 (adaptive pipeline)
**Implements:** [C_CAM_04_02](./camera_configurator.concept.md#C_CAM_04_02) v1.6 — p50 proportional control

**9a. Algorithm replacement** (`capture.py: _compute_saturation_gamma`):

Replaced spread-based bidirectional control with p50-based proportional control:
- **Old:** `error = 200 - spread`, spread-based, gamma coupled, oscillation-prone
- **New:** `error = 100 - p50`, median-based, gamma untouched, monotonic convergence

| Parameter | Old | New |
|-----------|-----|-----|
| Signal | spread (p95-p5) | p50 (median) |
| Target | 200 | 100 |
| Deadband | \|error\| < 10 | \|error\| < 8 |
| Kp | 0.15 | 0.10 |
| Max step | 15% range | 8% range |
| Gamma | coupled (flatness/peak_ratio) | unchanged |

**9b. Outlier filtering** (`capture.py: _analyze_saturation_histogram`):

Added 5-bin median filter on histogram before computing `flatness`, `peak_ratio`, `entropy`.
Percentiles (p5/p50/p95) still computed from raw pixel data (inherently robust).

**9c. UI race condition fix** (`static/app.js`):

Added `_autoTuneToggling` flag to prevent sync loop from overwriting checkbox state
during in-flight toggle API calls. Applied to both checkbox toggle and manual slider
override paths.

**9d. Histogram visualization** (`static/app.js`):

- P98 normalization: histogram Y-axis uses 98th percentile of bin values instead of max
- Clipped bins rendered in brighter color for visual distinction

**9e. Autotune state** (`camera_service.py`):

Added `sat_peak_ratio` to `_autotune_state["scene"]` dict for monitoring.

### Phase 10 — Full dynamic V4L2 control enumeration + exposure mode [DONE 2026-06-03]

**Motivation:** the UI exposed only a hardcoded 7-control subset (`CAMERA_CONTROL_MAP`), so
documented controls (`auto_exposure`, `exposure_time_absolute`, `white_balance_*`,
`power_line_frequency`) were unreachable — no way to disable auto-exposure, which silently caps
FPS (Aperture-Priority extends integration in dim light → ~8–12 fps; confirmed via `v4l2-ctl`).

**Done:**
- [x] **Dynamic enumeration** — `_query_v4l2_controls_full` parses `v4l2-ctl --list-ctrls-menus`
      into ALL typed controls (12 vs 7 on the dev camera); pure `_parse_v4l2_ctrls_menus` is unit-tested.
- [x] Control **type** carried through `CameraControlInfo` (`control_type`, `menu_items`, `active`)
      → `/api/camera/capabilities` → UI: `int` slider, `menu` dropdown (auto_exposure, power_line_frequency),
      `bool` checkbox (white_balance_automatic).
- [x] **Inactive** flag surfaced (e.g. `exposure_time_absolute` while auto) — greyed in UI;
      menu/bool change triggers a no-reset re-render so dependent controls flip active.
- [x] **Set-by-name** via `CameraService.set_control` → `v4l2-ctl --set-ctrl` (reaches menu/bool/
      unmapped controls cv2 can't); `/api/camera/configure` sets any control by name.
- [x] Generic UI control panel rendered from capabilities (typed widgets); app.js?v=6.
- [x] Verified live: `auto_exposure=1`+`exposure_time_absolute=300` raised camera_fps 8.3 → 17.7.
- [ ] *(minor, deferred)* Inline UI note documenting the FPS↔brightness trade-off.
- *Note:* `/api/camera/capabilities` reimplements enumeration inline (uses `CameraService.get_property`
  to avoid a 2nd cv2 open) — `capture.query_camera_capabilities` was updated in parallel; the two
  duplicate logic (tech debt — unify later).
- Cross-ref: [C_CAM_02_01], [C_PO] stream-FPS investigation. Tests: [tests/test_camera_controls.py].

### Phase 11 — Mathematically-grounded auto-exposure (`capture.py`, `camera_service.py`, `models.py`, `api.py`, `app.js`) [DONE 2026-06-07, commit 1fdf7f2]

**Depends on:** Phase 10 (set-by-name `v4l2-ctl --set-ctrl`, typed control enumeration)
**Implements:** [C_CAM_04_03](./camera_configurator.concept.md#C_CAM_04_03), [SP_CAM_02_05](./camera_configurator.sp.md#SP_CAM_02_05) ComputeExposure, [SP_CAM_01_01](./camera_configurator.sp.md#SP_CAM_01_01) CameraConfig fields, [SP_CAM_01_04](./camera_configurator.sp.md#SP_CAM_01_04) SceneAnalysis.luma_entropy

**11a. Model changes** (`models.py`, `api.py`):
- `SceneAnalysis` += `luma_entropy: float = 0.0` (validator: `∈ [0, 8]`; default keeps it
  backward-compatible — existing constructors need not pass it).
- AE is **autotune-only**, NOT a CameraConfig field (keeps CameraConfig digital-only and
  avoids dead fields — see Review W1). The toggle + FPS target travel via `AutoTuneRequest`
  (`api.py`) += `exposure: bool | None`, `fps_target: float | None` → `CameraService`.

**11b. Scene metric** (`capture.py: analyze_scene`):
- Compute `luma_entropy` = Shannon entropy of the luminance histogram (reuse the `hist`
  already computed for hist_start/end; `-Σ p·log2 p` over non-zero bins). Pass to SceneAnalysis.

**11c. Pure AE functions** (`capture.py`):

| Function | Input | Output | Ref |
|----------|-------|--------|-----|
| `_exposure_information_metric(gray_u8, lam=0.5)` | uint8 ndarray | float J = H_norm + λ·G_norm | [C_CAM_04_03] |
| `_compute_exposure(scene, gray_u8, ctrl_e, current_e, target_brightness, fps_target)` | → int new_exposure | [SP_CAM_02_05] |

- `_compute_exposure`: Level 1 photometric `ratio = target/median` (clip_high-guarded, clamp 0.5..2.0)
  → Level 2 entropy max over `k∈{0.71,0.84,1.0,1.19,1.41}` inside luma band `target±32` when in
  deadband (|median-target|<6, no clip) → `t = round(current_e·ratio)` clamped to
  `[min, min(max, floor(10000/fps_target))]`. Pure, no camera access.
- Downscale gray to ≤320px wide before the 5-candidate metric loop (cheap per tick).

**11d. Live autotune tick** (`camera_service.py: _run_autotune_tick` + flags):
- Add `_autotune_exposure: bool` flag (mirrors `_autotune_brightness/_saturation`).
- When set: ensure `auto_exposure`→Manual via `self.set_control("auto_exposure", manual_value)`
  (resolve the Manual menu value from `_query_v4l2_controls_full`); pin `gain`→min; read current
  `exposure_time_absolute`; call `_compute_exposure(...)`; apply via `self.set_control(
  "exposure_time_absolute", new_e)` (v4l2-ctl — exposure isn't a reliable cv2 CAP_PROP).
- When `_autotune_exposure` ON, **skip the gain last-resort** branch in the brightness path.
- Add `exposure_time` + `luma_entropy` to `_autotune_state["scene"]`/`applied` for monitoring.

**11e. Toggle plumbing** (`camera_service.py`, `api.py`, `app.js`):
- `set_autotune(..., exposure: bool | None = None)` sets `_autotune_exposure`.
- `/api/camera/auto-tune` accepts an `exposure` flag (mirror brightness/saturation).
- UI: third checkbox "Auto Exposure" + `fps_target` numeric (coerce client-side per
  rule `client-config-validity` so configs never 422); manual change of the exposure slider
  turns the toggle off (`_autoTuneToggling` guard, same pattern as Phase 9c).

**11f. Batch path** (`capture.py: adaptive_configure_camera`) — **DEFERRED**:
- Rationale: exposure controls are reached via `v4l2-ctl --set-ctrl` through the
  single device-owner `CameraService`; the batch path opens its own short-lived
  `cv2.VideoCapture` and would create V4L2 contention. The pure `_compute_exposure`
  is available for batch reuse, but wiring it into `adaptive_configure_camera`
  cleanly requires routing exposure through CameraService — deferred until a batch
  use-case needs it. AE stays live-only (the FPS-vs-brightness trade-off the method
  resolves is inherently a streaming concern).

**11g. Tests** (`tests/test_camera_controls.py` or new `tests/test_auto_exposure.py`):
- `_compute_exposure`: underexposed→longer, overexposed/clip→shorter, FPS ceiling cap,
  deadband entropy selection, dark-at-ceiling hold. `luma_entropy` range. Pure-function — no camera.

**C_PO compliance:** `cv2.Sobel`, `np.histogram`, `cv2.resize` (downscale) — vectorized libs;
metric on a small frame; not hot path but bounded per tick.

**Auto-discovered rule candidate:** "hardware signal level (exposure) is preferred over digital
gain for brightness; gain stays at min under auto-exposure" — add to `.dev_flow/rules/` if it
recurs (default severity `should`).

---

## Changelog

| Date | Change |
|------|--------|
| 2026-06-07 | Added **Phase 11 [TODO]** — mathematically-grounded auto-exposure: pure `_compute_exposure` (photometric law + Shannon-entropy/Sobel max over an exposure family, FPS ceiling) + `_exposure_information_metric`/`_histogram_entropy`; SceneAnalysis `luma_entropy`; live `_autotune_exposure` tick (set_control auto_exposure=Manual, gain=min, exposure_time via v4l2-ctl); autotune-only toggle via AutoTuneRequest (`exposure`/`fps_target`) + UI (app.js?v=7); batch path deferred. Ref [C_CAM_04_03], [SP_CAM_02_05] |
| 2026-06-03 | Added **Phase 10 [TODO]** — dynamic enumeration of ALL V4L2 controls (typed: int/menu/bool) + auto-exposure off switch + exposure-time control, replacing the hardcoded 7-control `CAMERA_CONTROL_MAP`. Driven by the C_PO FPS finding: auto-exposure (Aperture-Priority) caps capture to ~12 fps in dim light with no UI to disable it. Concept [C_CAM_02_01] table extended (exposure_time_absolute row) + TODO callout |
| 2026-06-03 | **Phase 10 DONE** — `_query_v4l2_controls_full`/`_parse_v4l2_ctrls_menus` (typed int/menu/bool + menu items + inactive flag); `CameraControlInfo` += control_type/menu_items/active; `CameraService.set_control` (v4l2-ctl --set-ctrl); `/api/camera/{capabilities,configure}` enumerate/set all controls by name; typed UI widgets (app.js?v=6). 12 controls vs 7 on dev camera. Live: auto_exposure=Manual → camera_fps 8.3→17.7. 173 pytest (+6 [tests/test_camera_controls.py]). Deferred: inline FPS↔brightness UI note; unify the duplicate capabilities enumeration in api.py vs capture.py |
| 2026-05-23 | v1.6 — Phase 9 DONE. Saturation: replaced spread-based algorithm with p50 proportional control (target≈100, deadband±8, Kp=0.10). Gamma decoupled — no longer adjusted by Auto Saturation. Histogram outlier filtering: 5-bin median on histogram before computing peak_ratio/flatness. UI: race condition fix (_autoTuneToggling flag), histogram p98 normalization with clipped-bin highlighting. Convergence: 6-11 ticks monotonic, no oscillation |
| 2026-05-23 | v1.5 — Phases 6-8 DONE. Final algorithms: brightness priority-based (clipping→range centering, not median), contrast clipping-aware (decrease on clip, increase on margins), saturation one-sided (only increase spread), gamma conservative (step=3, max_dev=20). Replaced histogram_percentiles with hist_start/hist_end/clip_low/clip_high. Fixed _ctrl: v4l2-based support detection (cap.get()==-1 is valid for negative-range controls). Two independent auto-tune modes. UI sync restart on toggle |
| 2026-05-23 | v1.4 — Added phases 6-8: Phase 6 saturation histogram analysis (flatness, entropy, peak_ratio, percentiles in SceneAnalysis + luma_stddev); Phase 7 coupled-pair algorithms (_compute_brightness_contrast, _compute_saturation_gamma with PID + deadband); Phase 8 updated adaptive pipeline with tracked baseline state and apply order. Replaces old _compute_adaptive_gamma and _compute_adaptive_saturation |
| 2026-05-22 | v1.3 — All 5 phases DONE. Implementation: histogram-adaptive algorithms (not fixed targets), command queue in CameraService, real-time histogram UI with p5/p50/p95 percentile markers, camera discovery via v4l2-ctl, atexit camera cleanup |
| 2026-05-22 | v1.2 — Added Phase 2 (SceneAnalysis model); Renumbered phases 2→3, 3→4, 4→5; Phase 3 now includes full scene analysis (histogram, noise, color cast) beyond just colorfulness/backlight; Phase 5 always collects SceneAnalysis, returns it to callers for downstream use |
| 2026-05-22 | v1.1 — Added phases for frame analysis helpers, adaptive parameter algorithms, unified pipeline integration. Concept ref: [C_CAM_04_02]–[C_CAM_04_08] |
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
