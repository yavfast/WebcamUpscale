# Implementation Plan: Sensor Noise Detection & Removal  {#PL_SND}

> **Code:** PL_SND
> **Status:** in-progress
> **Created:** 2026-05-22
> **Updated:** 2026-05-23
>
> **Concept:** [C_SND](./sensor_noise_detection.concept.md)
> **Specification:** [SP_SND](./sensor_noise_detection.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md) — models, pre_correction, capture, pipeline, api, frontend
> **Used by plans:** —
>
> Реалізація виявлення та видалення шуму сенсора камери як першого кроку
> етапу Pre-Corrector [2]. Per-camera калібровочні профілі, адаптивна
> детекція, збереження на файловій системі.

## Goal

Інтеграція noise detection/correction в існуючий Pre-Corrector [2]:
- Адаптивна детекція hot/dead пікселів per R, G, B канал без калібровки
- Калібровка dark frame (закритий об'єктив) та flat-field (рівномірне світло)
- Camera fingerprinting та per-camera зберігання калібровочних профілів
- Temporal profiling та row/column banding correction
- UI: панель noise correction перед існуючими WB/gamma/levels
- API: ендпоінти калібровки та управління профілями

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Language | Python 3.11+ | Відповідно до PL_WUS |
| Data models | Pydantic v2 (ModelBase) | Єдиний стиль з models.py, валідація на рівні моделей |
| Camera ID (Linux) | sysfs + v4l2-ctl | Вже використовується в capture.py для V4L2 контролів |
| Camera ID (IP) | URL hostname parsing | urllib.parse, вже є redact_stream_url в utils.py |
| Noise map storage | NumPy .npy + JSON metadata | Lossless float32, швидке збереження/завантаження; JSON для metadata |
| Defect list export | Plain text .badpixels | Сумісність з dcraw/RawTherapee |
| Adaptive detection | cv2.medianBlur (uint8, 2×/channel) | **Measured ~24ms @ 640×480, ~64ms @ 1280×720** (not the earlier "~12ms" estimate — corrected 2026-06-03). uint8 path supports ksize>5. Over-flagging + faster/better alternatives benchmarked in [tests/benchmark_mad_alternatives.py] → see [C_SND_DEC_01](./sensor_noise_detection.concept.md#C_SND_DEC_01) |
| Banding correction | NumPy per-row/col median | Vectorized, без зовнішніх залежностей |
| Profile directory | `{XDG_DATA_HOME}/webcam_upscale/noise_profiles/` | Стандартний Linux шлях для application data |
| Hash function | hashlib.sha256, hex[:16] | Коротший, достатньо унікальний для camera_id |
| EXIF reading | Pillow (PIL) | Вже в залежностях для роботи з зображеннями |
| Bimodal test (RTS) | Hartigan's dip test — simplified | Без зовнішньої залежності: 2-cluster gap heuristic |

## Progress

- [x] Phase 1 — Data models & enums
- [x] Phase 2 — Camera identification
- [x] Phase 3 — Noise detection & correction core (vectorized MAD-adaptive hot/dead detection per SP_SND_02_02; measured ~24ms/frame @ 640×480 — earlier "~12ms" was an estimate)
- [x] Phase 4 — Calibration procedures (dark frame + flat-field + defect-mask wired into detect_and_correct_noise)
- [x] Phase 5 — Profile storage (load/save/list/delete)
- [ ] Phase 6 — Temporal profiling (code exists, not wired)
- [x] Phase 7 — Integration with Pre-Corrector & Pipeline
- [x] Phase 8 — API endpoints + graceful shutdown
- [x] Phase 9 — Frontend UI panel (Defect Removal in Pre-Correction; banding + flat-field toggles)
- [x] Phase 10 — Wire calibration into detection (dark frame subtraction, flat-field, row/col banding)
- [backlog] Phase 11 — FITS export

## Phases

### Phase 1 — Data models & enums (`models.py`) [DONE]

**Depends on:** none
**Implements:** [SP_SND_01](./sensor_noise_detection.sp.md#SP_SND_01)

Add to existing `src/webcam_upscale/models.py`:

| Entity | Spec ref | Purpose |
|--------|----------|---------|
| DefectType | SP_SND_01_01 | Enum: HOT, DEAD, STUCK, RTS |
| NoiseCorrectionMethod | SP_SND_01_02 | Enum: ADAPTIVE_DEFECT, DARK_FRAME, FLAT_FIELD, TEMPORAL_PROFILE, BANDING_CORRECTION |
| CameraIdSource | SP_SND_01_03a | Enum: SERIAL, USB_PATH, FINGERPRINT, USER_ALIAS, EXIF, DIRECTORY_PATH |
| CameraIdentity | SP_SND_01_03 | Camera fingerprint model |
| DefectMap | SP_SND_01_04 | Per-channel bool mask + stats |
| DarkFrameData | SP_SND_01_05 | Dark frame calibration result |
| FlatFieldData | SP_SND_01_06 | Flat-field calibration result |
| TemporalNoiseProfile | SP_SND_01_07 | Temporal variance map + stuck/RTS maps |
| CalibrationProfile | SP_SND_01_08 | Full per-camera container |
| NoiseDetectionConfig | SP_SND_01_09 | Config (extends pre-correction flow) |
| NoiseDetectionResult | SP_SND_01_10 | Corrected image + stats |
| CalibrationRequest | SP_SND_01_11 | Calibration procedure params |
| DefectStatistics | SP_SND_01_12 | Analytics model |

Also update:
- `PreCorrectionConfig`: add `noise_detection: NoiseDetectionConfig | None = None`
- `PreCorrectionResult`: add `noise_result: NoiseDetectionResult | None = None`
- `PipelineConfig`: ensure noise_detection is accessible through pre_correction config

Notes:
- All models inherit from existing `ModelBase` (Pydantic)
- ndarray fields use existing `@field_validator` pattern from models.py
- CameraIdentity stores resolution as tuple, not ndarray

### Phase 2 — Camera identification (`noise_detection.py`) [DONE]

**Depends on:** Phase 1
**Implements:** [SP_SND_02_01](./sensor_noise_detection.sp.md#SP_SND_02_01)

Create `src/webcam_upscale/noise_detection.py` — main module for all SND logic.

Implement `identify_camera(source_config, camera_alias) -> CameraIdentity`:

    ON identify_camera(source_config, camera_alias):
        IF source_config.type == CAMERA:
            device = "/dev/video" + str(camera_index)
            TRY read /sys/class/video4linux/videoN/device/../serial
            IF serial found → id_source = SERIAL
            ELSE TRY read idVendor, idProduct, busnum, devpath
            IF found → id_source = USB_PATH
            ELSE → id_source = FINGERPRINT (name + resolutions)
        ELIF IP_CAMERA → USER_ALIAS (alias or hostname)
        ELIF DIRECTORY → DIRECTORY_PATH
        ELIF FILE → try EXIF, fallback UNSUPPORTED
        RETURN CameraIdentity(camera_id = sha256[:16])

Notes:
- sysfs reading: use `pathlib.Path`, catch `FileNotFoundError`/`PermissionError`
- Reuse `_query_v4l2_controls` logic from capture.py for device path resolution
- V4L2 device name: read `/sys/class/video4linux/videoN/name`
- EXIF: `PIL.Image.open(path)._getexif()` with graceful fallback

### Phase 3 — Noise detection & correction core (`noise_detection.py`) [DONE]

**Depends on:** Phase 1
**Implements:** [SP_SND_02_02](./sensor_noise_detection.sp.md#SP_SND_02_02)

Implement `detect_and_correct_noise(image, config, profile, frame_index) -> (NoiseDetectionResult, DefectMap | None)`:

Key implementation strategy for adaptive detection — avoid per-pixel Python loops:

    # Vectorized hot pixel detection per channel (float32 precision)
    FOR c IN range(C):
        channel = image[:, :, c]  # float32

        # Local median via scipy.ndimage.median_filter (supports float32 natively)
        local_med = scipy.ndimage.median_filter(channel, size=config.adaptive_window_size)

        # MAD: median of |x - median(x)| in local window
        abs_diff = np.abs(channel - local_med)
        local_mad = scipy.ndimage.median_filter(abs_diff, size=config.adaptive_window_size)
        local_mad = np.maximum(local_mad, config.min_mad)

        deviation = abs_diff / local_mad
        hot_mask[:, :, c] = deviation > config.hot_threshold
        dead_mask[:, :, c] = (deviation > config.dead_threshold) & (channel < config.dark_level)

    # Defect replacement: per-channel median of valid neighbors (per spec SP_SND_02_02)
    FOR c WHERE any defects in channel c:
        corrected = channel.copy()
        FOR each defect pixel (y, x):
            w = config.adaptive_window_size
            half = w // 2
            patch = channel[max(0,y-half):y+half+1, max(0,x-half):x+half+1]
            mask_patch = all_defects[same_window, c]
            valid = patch[~mask_patch & ~is_center]
            IF len(valid) > 0:
                corrected[y, x] = np.median(valid)
            ELSE:
                # expand window to 9×9
                ... repeat with larger window ...
        result[:, :, c] = corrected

Notes:
- `scipy.ndimage.median_filter` works on float32 natively — no uint8 conversion,
  full precision preserved (unlike cv2.medianBlur which requires uint8)
- Defect replacement uses per-pixel median of valid neighbors per spec contract.
  The inner loop runs only on defect pixels (typically <0.1% of image), not full frame
- For large defect counts (>1000): fall back to cv2.inpaint as optimization,
  documented as acceptable approximation with log warning
- Dark frame subtraction and flat-field division are simple numpy operations
- Banding: `np.median(result[:, :, c], axis=1)` for row, `axis=0` for column — fully vectorized
- Adaptive detection interval: check `frame_index % config.adaptive_detection_interval == 0`
- Self-healing: maintain a `consecutive_clean_count` per pixel in adaptive map

### Phase 4 — Calibration procedures (`noise_detection.py`) [DONE]

**Depends on:** Phases 1, 2, 3
**Implements:** [SP_SND_02_03](./sensor_noise_detection.sp.md#SP_SND_02_03), [SP_SND_02_04](./sensor_noise_detection.sp.md#SP_SND_02_04)

Implement:
- `calibrate_dark_frame(source_config, request) -> DarkFrameData`
- `calibrate_flat_field(source_config, request) -> FlatFieldData`

Both follow the same pattern:

    ON calibrate(source_config, request):
        frames = capture_frames(source_config WITH max_frames=request.frame_count)
        VALIDATE frame_count ≥ 16
        float_frames = stack as float32
        averaged = np.mean(float_frames, axis=0)
        VALIDATE sanity (dark: mean < 0.1; flat: mean > 0.2)
        detect defects from averaged map
        RETURN calibration data

Notes:
- Reuse existing `capture_frames()` from capture.py
- Dark frame sanity: `BRIGHT_DARK_FRAME` if mean > 0.1
- Flat-field: normalize per-channel to mean=1.0, check CV < 0.3
- Both produce a DefectMap as byproduct

### Phase 5 — Profile storage (`noise_profiles.py`) [DONE]

**Depends on:** Phase 1
**Implements:** [SP_SND_02_06](./sensor_noise_detection.sp.md#SP_SND_02_06), [SP_SND_02_07](./sensor_noise_detection.sp.md#SP_SND_02_07), [SP_SND_02_08](./sensor_noise_detection.sp.md#SP_SND_02_08), [SP_SND_02_09](./sensor_noise_detection.sp.md#SP_SND_02_09), [SP_SND_02_10](./sensor_noise_detection.sp.md#SP_SND_02_10), [SP_SND_02_11](./sensor_noise_detection.sp.md#SP_SND_02_11)

Create `src/webcam_upscale/noise_profiles.py` — profile persistence.

Implement:
- `load_profile(camera_id, profile_path) -> CalibrationProfile | None`
- `save_profile(profile, profile_path) -> str`
- `list_profiles(profile_path) -> list[dict]`
- `delete_profile(camera_id, profile_path) -> bool`
- `export_defect_list(defect_map, format) -> str`
- `get_defect_statistics(profile) -> DefectStatistics`

Storage layout:
```
{profile_path}/
├── {camera_id}/
│   ├── profile.json
│   ├── dark_frame.npy
│   ├── flat_field.npy
│   ├── defect_map.npy
│   ├── adaptive_map.npy
│   ├── temporal_profile.npy
│   └── defect_list.badpixels
└── index.json
```

Notes:
- Default profile_path: `Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "webcam_upscale/noise_profiles"`
- np.save / np.load for .npy files
- json.dump / json.load for metadata
- index.json: `{camera_id: {name, created, updated}}` — rebuilt if missing
- .badpixels format: one `column row` per line (dcraw convention: x y, zero-indexed)
- union_defect_maps: logical OR of all non-null maps → combined_defects

### Phase 6 — Temporal profiling (`noise_detection.py`) [DONE]

**Depends on:** Phases 1, 3, 5
**Implements:** [SP_SND_02_05](./sensor_noise_detection.sp.md#SP_SND_02_05)

Implement `update_temporal_profile(frames, static_masks, existing, stuck_threshold) -> TemporalNoiseProfile`:

    ON update_temporal_profile(frames, static_masks, existing, stuck_threshold):
        stacked = np.stack([to_float32(f.pixels) for f in frames])  # (N, H, W, C)

        IF static_masks provided:
            combined_static = reduce AND across all masks
            mask_3d = np.broadcast_to(combined_static[..., np.newaxis], stacked.shape[1:])
            stacked[:, ~mask_3d] = np.nan

        variance_map = np.nanvar(stacked, axis=0)

        IF existing:
            # Weighted merge
            total_n = existing.frame_count + len(frames)
            variance_map = (existing.variance_map * existing.frame_count + variance_map * len(frames)) / total_n

        stuck_mask = (variance_map < stuck_threshold) & ~np.isnan(variance_map)

        # RTS detection: simplified bimodal test
        rts_mask = zeros_bool(H, W, C)
        FOR each non-stuck pixel with >8 valid samples:
            values = stacked[:, y, x, c] (non-NaN)
            sorted_vals = sort(values)
            max_gap = max(sorted_vals[i+1] - sorted_vals[i])
            range = sorted_vals[-1] - sorted_vals[0]
            IF range > 0 AND max_gap / range > 0.3:
                rts_mask[y, x, c] = True

Notes:
- RTS detection is computationally expensive per-pixel — run only on candidate pixels (variance > median variance × 3)
- np.nanvar and np.nanmean handle NaN-masked motion pixels
- Incremental update via weighted average of variances

### Phase 7 — Integration with Pre-Corrector & Pipeline (`pre_correction.py`, `pipeline.py`) [DONE]

**Depends on:** Phases 1-6
**Implements:** Integration scenarios from [SP_SND_05_03](./sensor_noise_detection.sp.md#SP_SND_05_03)

Modify `pre_correct_image()` in pre_correction.py:

    FUNCTION pre_correct_image(image, config):
        ...
        # NEW: noise correction as FIRST step (before WB/exposure/gamma/levels)
        noise_result = None
        IF config.noise_detection IS NOT NULL AND config.noise_detection.enabled:
            profile = load_profile_for_current_camera()
            noise_result, updated_map = detect_and_correct_noise(
                result, config.noise_detection, profile, frame_index)
            result = noise_result.image
            IF updated_map AND config.noise_detection.save_adaptive_map:
                save_adaptive_map_to_profile(updated_map)

        # EXISTING: white balance, exposure, gamma, levels (unchanged)
        ...
        RETURN PreCorrectionResult(image=result, ..., noise_result=noise_result)

Modify `run_pipeline()` in pipeline.py:
- Pass `frame_index` to pre_correct_image for adaptive_detection_interval
- Load camera identity once at pipeline start
- Load calibration profile once (not per-frame)

Notes:
- Camera identity and profile loading happen in pipeline init, not per-frame
- Profile is passed through to pre_correct_image
- PreCorrectionResult extended with optional `noise_result`
- Pipeline state machine: no new states needed — noise correction is part of PRE_CORRECTING

### Phase 8 — API endpoints (`api.py`) [DONE]

**Depends on:** Phases 1-7
**Implements:** API contracts from [SP_SND_02](./sensor_noise_detection.sp.md#SP_SND_02)

Add to existing FastAPI app:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/noise/identify` | GET | Get camera identity for current source |
| `/noise/calibrate/dark` | POST | Start dark frame calibration |
| `/noise/calibrate/flat` | POST | Start flat-field calibration |
| `/noise/profiles` | GET | List all calibration profiles |
| `/noise/profiles/{camera_id}` | GET | Get specific profile info + statistics |
| `/noise/profiles/{camera_id}` | DELETE | Delete profile |
| `/noise/profiles/{camera_id}/export` | GET | Export defect list (.badpixels or CSV) |
| `/noise/temporal/update` | POST | Trigger temporal profiling from recent frames |

Notes:
- Calibration endpoints are long-running (capture N frames) — use SSE for progress
- Profile CRUD is synchronous
- Export returns text/plain for .badpixels, text/csv for CSV

### Phase 9 — Frontend UI panel (`static/`) [DONE]

**Depends on:** Phases 7, 8
**Implements:** UI requirements from [C_SND_04_02](./sensor_noise_detection.concept.md#C_SND_04_02)

Add "Noise Correction" panel BEFORE "Pre-Correction" panel in the pipeline-ordered UI:

```
[1] Camera Config
[2a] Noise Correction  ← NEW
[2b] Pre-Correction    ← EXISTING (renamed from [2])
[3] Motion Analysis
...
```

Panel controls:
- Enable/disable toggle
- Adaptive detection: on/off, window size slider, threshold sliders
- Dark frame: button "Calibrate Dark Frame", status indicator (calibrated/not)
- Flat-field: button "Calibrate Flat-field", status indicator
- Banding correction: on/off, threshold sliders
- Temporal profiling: button "Update Profile"
- Profile info: camera name, calibration age, defect count per channel
- Export button: download .badpixels file

Notes:
- Calibration buttons open a modal with instructions (close lens / uniform light)
- Calibration progress shown via SSE
- Profile status auto-loaded on page load via `/noise/identify` + `/noise/profiles/{id}`

## Backlog

- ~~**MAD detector quality + perf rework**~~ ✅ **DONE 2026-06-03** ([C_SND_DEC_01](./sensor_noise_detection.concept.md#C_SND_DEC_01)) —
  variant **B** implemented: `local_mad` = float box mean-abs-dev (`cv2.blur`×0.845), `local_med` stays uint8 median.
  Real-frame over-flagging **14.4 % → 0.18 %**, synthetic recall stays 1.0; no threshold re-tune needed. Regression
  tests [tests/test_noise_detection_quality.py]; benchmark [tests/benchmark_mad_alternatives.py]. Morphology (C) left
  as a quality-max fallback. *Still open:* per-frame detection is unchanged — for streaming, **throttling detection
  (static defects → detect every N frames, cache mask)** is the next speed lever (see C_SND plan UI note on `adaptive_detection_interval`).
- **FITS export** — export dark_frame/flat_field as FITS files for astronomy software interoperability. Low priority, no current consumer.
- **GPU-accelerated adaptive detection** — cv2.cuda.medianFilter for GPU path. Deferred to C_PO GPU optimization.
- **Temperature-aware dark frame** — track sensor temperature for dark current compensation. Webcams don't expose temperature sensors.
- **Multi-exposure dark frame library** — multiple dark frames at different exposure settings. Webcams have limited exposure control.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | Initial version — 9 phases + backlog, vectorized detection strategy, integration plan with existing Pre-Corrector |
| 2026-05-22 | v1.1 — Review fixes: switched from cv2.medianBlur (uint8) to scipy.ndimage.median_filter (float32-native). Defect replacement now uses spec-correct median of valid neighbors instead of cv2.inpaint. CameraIdSource spec ref corrected to SP_SND_01_03a |
| 2026-06-03 | Corrected stale perf claim: adaptive detection measured ~24ms @ 640×480 (not ~12ms); code runs cv2.medianBlur uint8 (reverted from scipy float32 for speed). Added "MAD detector quality + perf rework" backlog item + benchmark harness ([tests/benchmark_mad_alternatives.py]) per [C_SND_DEC_01](./sensor_noise_detection.concept.md#C_SND_DEC_01) |
