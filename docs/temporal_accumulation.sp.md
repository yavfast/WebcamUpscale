# Temporal Accumulation — Specification  {#SP_TAC}

> **Code:** SP_TAC
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-07-10 (v2.0 — cv2-primitive EMA HARD path + update() float32 move-semantics fast-path, [C_PO_03_01_09]; попередня v1.9 — [PL_REFACTOR CF-02] document live positional-ramp WEIGHTED + incremental running sums; flag §03 `1/noise` pseudocode as removed batch API)
>
> **Concept:** [C_TAC](./temporal_accumulation.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig), [SP_MOT](./motion_analysis.sp.md) (BlockMotionConfig, BlockMaskResult)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [temporal_accumulation.plan.md](./temporal_accumulation.plan.md)
>
> Специфікація структур даних та контрактів для часового накопичення кадрів з підтримкою mask-aware обробки.

## 01. Data Structures  {#SP_TAC_01}

### 01_01. FrameBuffer  {#SP_TAC_01_01}

Буфер кадрів для часового накопичення. Зберігає послідовність кадрів статичної сцени.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| frames | list[Frame] | yes | [] | 0..max_size elements; всі Frame однакового розміру | Упорядкована послідовність кадрів |
| max_size | int | yes | 30 | 1..1000 | Максимальна кількість кадрів у буфері |
| reference_frame | Frame or null | no | null | Якщо не null — має ті ж розміри, що й frames | Якірний кадр для реєстрації |

Invariants:
- `len(frames) ≤ max_size`
- Усі кадри в `frames` мають однакові `width`, `height`, `channels`
- При додаванні кадру зверх `max_size` — найстаріший кадр видаляється (FIFO)
- `reference_frame`, якщо задано, має ті ж розміри, що й кадри в `frames`

State diagram (FrameBuffer Lifecycle):

    [EMPTY] --add_frame()--> [COLLECTING]
    [COLLECTING] --add_frame() && len < max--> [COLLECTING]
    [COLLECTING] --add_frame() && len == max--> [FULL]
    [FULL] --add_frame()--> [FULL]  (FIFO: oldest removed)
    [COLLECTING | FULL] --motion_detected()--> [RESET → EMPTY]
    [COLLECTING | FULL] --accumulate()--> [CONSUMED]
    [CONSUMED] --reset()--> [EMPTY]

Transition rules:
| From | To | Condition | Side effects |
|------|----|-----------|-------------|
| EMPTY | COLLECTING | add_frame() | frame додано, reference_frame = перший кадр |
| COLLECTING | COLLECTING | add_frame(), len < max_size | frame додано |
| COLLECTING | FULL | add_frame(), len == max_size | frame додано, буфер повний |
| FULL | FULL | add_frame() | найстаріший кадр видалено, новий додано (FIFO) |
| COLLECTING, FULL | EMPTY | motion_detected() | всі кадри видалено, reference_frame = null |
| COLLECTING, FULL | CONSUMED | accumulate() | кадри передані в AccumulateFrames |
| CONSUMED | EMPTY | reset() | готовий до нового циклу |

### 01_02. AccumulationConfig  {#SP_TAC_01_02}

Конфігурація стратегії часового накопичення.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| strategy | enum(MEAN, MEDIAN, WEIGHTED, SUBPIXEL) | yes | MEAN | — | Метод накопичення |
| frame_count | int | yes | 16 | 2..1000 | Цільова кількість кадрів для накопичення |
| noise_estimation | enum(MAD, STD, NONE) | no | NONE | Тільки для WEIGHTED | Метод оцінки шуму кадру |
| subpixel_fusion | enum(MEAN, MEDIAN, GEOMETRIC, MAX_OF_MIN, IBP) | no | MEAN | Тільки для SUBPIXEL | Стратегія злиття вирівняних HR кадрів |

Invariants:
- Якщо `strategy == WEIGHTED`, `noise_estimation` не може бути NONE
- `frame_count ≥ 2` (при 1 кадрі накопичення не має сенсу — fallback до single-frame)
- `subpixel_fusion` використовується лише при `strategy == SUBPIXEL`, інакше ігнорується

### 01_03. AccumulationResult  {#SP_TAC_01_03}

Результат часового накопичення.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Накопичене зображення |
| frame_count | int | yes | — | ≥ 1 | Кількість використаних кадрів |
| strategy | enum(MEAN, MEDIAN, WEIGHTED, SUBPIXEL) | yes | — | — | Використана стратегія |
| offsets | list[tuple[float, float]] or null | no | null | Тільки для SUBPIXEL; len == frame_count | Субпіксельні зміщення (dx, dy) для кожного кадру |

Invariants:
- `image.dtype == float32`
- `image` має ті ж просторові розміри (H, W), що й вхідні кадри (для MEAN, MEDIAN, WEIGHTED)
- Для SUBPIXEL: `image` може мати розміри (H×scale, W×scale) якщо виконано SR-fusion
- `offsets` заповнений тільки при `strategy == SUBPIXEL`

### 01_04. AdaptiveEmaThresholdConfig  {#SP_TAC_01_04}

> Implements: [C_TAC_03_04_ADAPT](./temporal_accumulation.concept.md#C_TAC_03_04_ADAPT), [C_TAC DEC_01](./temporal_accumulation.concept.md#C_TAC_DEC_01)

Per-pixel адаптивний поріг для EMA-стратегії: коли зміна яскравості пікселя
перевищує поріг, EMA-згладжування обходиться (реакція на справжню зміну швидша за
«хвіст» EMA). Споживається `RollingAccumulator` через вбудовування у
[StreamConfig](./webcam_upscale.sp.md#SP_WUS_01_28) (`ema_adaptive_threshold`).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | no | false | — | Вмикає адаптивний поріг (false = звичайна EMA, bit-exact) |
| mode | enum(HARD, SOFT) | no | HARD | — | HARD: при Δ>thr брати raw + reset стану; SOFT: плавне посилення α |
| sensitivity_k | float | no | 1.0 | > 0 | Коефіцієнт чутливості k — множник порога (більший k → вищий поріг → менше спрацювань) |
| noise_floor | float | no | 1.0e-4 | ≥ 0 | a — read-noise² підлога у нормованих luma² одиницях; тримає поріг у тінях ненульовим |
| shot_slope | float | no | 2.0e-3 | ≥ 0 | b — нахил shot-noise; поріг росте з яскравістю |

Invariants:
- Застосовується **лише** до `accumulation_strategy == EMA`. Rolling-стратегії
  мають власний buffer-lifetime dead-zone ([SP_TAC_02_02](#SP_TAC_02_02)) і це поле ігнорують.
- `enabled == false` → EMA працює побітово як без порога (zero-change).
- Поріг (per-pixel): `thr(y_prev) = sensitivity_k · √(noise_floor + shot_slope · y_prev)`,
  де `y_prev` — попередня згладжена luma пікселя (Y з YCrCb, ∈ [0,1]). Дельта:
  `Δ = |y_curr − y_prev|`. У тінях `thr → k·√a` (>0), у світлах `thr ∝ √(b·y)`.
- Обидва режими через коефіцієнт `g ∈ [0,1]`: **HARD** → `g = 1 if Δ>thr else 0`
  (ступінь); **SOFT** → `g = clamp(Δ/thr − 1, 0, 1)` (рампа: r≤1→0, r≥2→1).
  Підсилення: `α_eff_Y = α + (1−α)·g`, `α_eff_chroma = α_c + (1−α_c)·g` (α_c = α·0.25).
  При `g=1` піксель фактично бере raw (стан скидається); при `g=0` — звичайний EMA.
- **Захист `thr→0`:** поріг обмежується знизу малою `ε` (напр. 1e-6) перед діленням
  у SOFT: `thr = max(thr, ε)`. Уникає ділення на нуль, коли `noise_floor=0` і
  `y_prev=0` (чорний піксель); на рівні `ε` будь-яка `Δ>0` дає `g→1` (≡ HARD).
- При `enabled == true`: `noise_floor + shot_slope > 0` (інакше `thr ≡ 0` і gate
  спрацьовував би на кожному пікселі) — reject як `ADAPTIVE_THRESHOLD_DEGENERATE`.
- Незалежний від block-motion gate: коли увімкнені обидва, піксель EMA скидається,
  якщо його позначила блочна маска **АБО** `g→1` за порогом. Спільного маскового стану немає.
- **C_SND-калібрування (майбутнє):** коли буде зашито C_SND Phase 6,
  `√(noise_floor + shot_slope·y)` може замінюватися per-pixel σ із каліброваної
  карти варіації [C_SND](./sensor_noise_detection.concept.md); `sensitivity_k`
  лишається користувацьким множником. Див. [SP_TAC_DEC_01](#SP_TAC_DEC_01).

## 02. Contracts  {#SP_TAC_02}

### 02_02. UpdateRollingAccumulator  {#SP_TAC_02_02}

Streaming-режимний контракт (per-frame). На відміну від [SP_TAC_02_01](#SP_TAC_02_01),
кадри обробляються одиночно. Опціональний block-motion-gate з
[SP_MOT_01_02](./motion_analysis.sp.md#SP_MOT_01_02) визначає, у яких блоках
змішування акумулятором тимчасово вимикається.

Input (per-frame):
| Parameter | Type | Required | Default | Constraints | Description |
|-----------|------|----------|---------|-------------|-------------|
| frame | ndarray[H, W, C] | yes | — | uint8 RGB; стабільний (H, W, C) протягом стріму | Поточний кадр |
| block_detector | BlockMotionDetector or null | no | null | per-stream stateful instance from [SP_MOT_02_02](./motion_analysis.sp.md#SP_MOT_02_02) | Якщо задано — викликати `apply(frame)` для отримання блочної маски |

Output:
| Field | Type | Description |
|-------|------|-------------|
| accumulated | ndarray[H, W, C] | Результат: blended або mask-blended (motion-блоки = raw current frame) |

Processing logic (pseudocode):

    FUNCTION update(frame, block_detector?):
        zone_mask = None
        IF block_detector IS NOT NULL:
            result = block_detector.apply(frame)
            IF NOT result.is_warmup:
                zone_mask = result.mask

        // base strategy receives the mask. For rolling buffer strategies it
        // builds a dead_zone = OR(zone_mask, every mask still in _window_masks),
        // appends `frame` to _window AND `zone_mask` to _window_masks in lockstep
        // (both FIFO, maxlen = window_size), and stashes dead_zone on
        // self._last_dead_zone for the composite phase below.
        //   - MEAN/WEIGHTED (v1.7): do NOT purge the buffer. The composite below
        //     overrides every dead_zone pixel with `frame`, so a physical purge of
        //     the luma buffer + running_sum rebuild each frame produced values the
        //     composite discards (O(window) per frame for nothing). running_sum is
        //     kept incremental; chroma-EMA state reset is retained (persists across
        //     frames → not covered by the per-frame composite).
        //   - SUBPIXEL: still purges before fusion — the fuse warps buffered frames
        //     by their subpixel shift, so a ghost there lands at a DIFFERENT pixel
        //     than the composite would override (smear). Purge stays for SUBPIXEL.
        blended = base_strategy.update(frame, zone_mask)

        // [SP_TAC_02_02 v1.5] Composite mask selection:
        //   - EMA: current-frame mask only (no buffer history to mind).
        //   - Rolling: buffer-lifetime dead_zone — overrides EVERY pixel
        //     that has been flagged motion within the last window_size
        //     frames. Fixes chroma ghost (chroma-EMA carries old colour
        //     for ~24 frames in MEAN/WEIGHTED) and subpixel-fusion
        //     smearing (purged-but-warped pixels in SUBPIXEL).
        composite_mask = self._last_dead_zone IF rolling ELSE zone_mask

        IF composite_mask IS NOT NULL:
            mask_3d = composite_mask[:, :, NEWAXIS]
            np.copyto(blended, frame, where=mask_3d)  // in-place
            RETURN blended
        RETURN blended

    // EMA base strategy with adaptive threshold ([SP_TAC_01_04]); cfg = ema_adaptive_threshold
    FUNCTION ema_update(frame, α, cfg):
        (y, cr, cb) = RGB_TO_YCRCB(frame)             // y ∈ [0,1]
        IF state IS NULL: state = (y, cr, cb); RETURN frame
        αc = α · 0.25                                 // chroma 4× stronger smoothing
        IF cfg.enabled:
            thr   = MAX(cfg.sensitivity_k · SQRT(cfg.noise_floor + cfg.shot_slope · state.y), EPS)  // floor → avoid ÷0
            delta = ABS(y − state.y)
            g = (delta > thr ? 1 : 0) IF cfg.mode == HARD ELSE CLAMP(delta/thr − 1, 0, 1)
        ELSE:
            g = 0
        αy_eff = α  + (1 − α )·g
        αc_eff = αc + (1 − αc)·g
        state = ( αy_eff·y  + (1 − αy_eff)·state.y,
                  αc_eff·cr + (1 − αc_eff)·state.cr,
                  αc_eff·cb + (1 − αc_eff)·state.cb )
        RETURN YCRCB_TO_RGB(state)

Invariants:
- Якщо `block_detector` is null → результат побітово такий же, як
  `base_strategy.update(frame)` (zero-change for existing users).
- На першому кадрі (`is_warmup=True`) маска ігнорується, працює лише base strategy.
- Глобальний рух (вся сцена змінилася) природно дає mask ≈ all-True; composite
  поверне `frame` як є — окремий global-shift детектор не потрібен.
- **Buffer-lifetime mask history**: `_window_masks` is a deque parallel to
  `_window` with identical `maxlen`. A motion block stays in the dead-zone until
  its mask falls out of `_window_masks` via FIFO, so the composite overrides it
  (and SUBPIXEL purges it) for the buffer's whole lifetime — eliminating residual
  ghosts after a block returns from motion to static.
- **MEAN/WEIGHTED luma dead-zone via composite, not buffer purge (v1.7, [PL_TAC perf])**:
  for MEAN/WEIGHTED the dead-zone is applied ONLY by the `update()` composite (which
  overrides those exact pixels with the current frame). The earlier per-frame physical
  purge of the luma buffer + float64 `running_sum` rebuild (O(window) ≈ 80 ms at
  window 16 / 640×480) was redundant with the composite and is removed; `running_sum`
  is maintained incrementally. **Output difference vs the purge version is a motion-edge
  transient ≤ ~0.023 (≈6/255) that decays to 0 within window_size frames** — sub-noise,
  not the large chroma ghost v1.5 addressed (still suppressed by the composite + the
  retained chroma reset). Measured ~83 → ~15 ms/frame (≈6×). SUBPIXEL keeps its purge
  (warp-smear, see pseudocode).
- **Live WEIGHTED = positional recency ramp, maintained incrementally (v1.9, [PL_REFACTOR CF-02])**:
  the streaming `RollingAccumulator` WEIGHTED strategy weights the *i*-th oldest buffered
  frame by `i` (newest heaviest) — `result = Σ i·fᵢ / S`, `S = n(n+1)/2`, `n = len(window)`.
  This is the live recency-weighted mean, **not** the `1/noise` weighting in the §03 batch
  pseudocode (that described the removed batch `AccumulateFrames` API — gone with batch mode
  2026-06-07 — and is doc-stale, like §02_01; see CF-03). The two running sums `Σ i·fᵢ` and
  `Σ fᵢ` are kept in float64 and advanced in O(1) full-frame ops per frame (was an O(window)
  rescan of the whole buffer each frame — the CF-02 hot-path cost): on a slide,
  `Σi·fᵢ ← Σi·fᵢ − Σfᵢ + n·f_new`; on growth, `Σi·fᵢ ← Σi·fᵢ + n·f_new`. The sums rebuild
  exactly from the window when they cannot be trusted for a delta (first frame, `reset_state`,
  a window resize that replaces the deque, or a hot strategy excursion that advanced the window).
  Like ROLLING_MEAN's `running_sum` this keeps a FIFO-subtracted float64 accumulator; output
  matches the fresh per-frame scan within float tolerance (measured max abs diff ≈ 1.2e-7).
  Measured weighted-sum cost is flat in `n` vs the old linear scan: ≈1.4× (n=8) / 2.6× (n=16) /
  4.6× (n=30) faster. The chroma EMA (`αc = (2/(n+1))·CHROMA_FACTOR`) is unchanged.
- EMA strategy has no multi-frame buffer; mask history does not apply. EMA
  relies on its exponential decay to forget pre-motion state.
- **Adaptive-threshold EMA ([SP_TAC_01_04](#SP_TAC_01_04))**: коли EMA-стратегію
  сконфігуровано з `ema_adaptive_threshold.enabled == true`, кожне оновлення рахує
  per-pixel `Δ = |y_curr − y_prev|` і поріг `thr = k·√(a + b·y_prev)` на luma, і
  піднімає підсилення EMA через коефіцієнт `g` (HARD: ступінь; SOFT: рампа) до
  `α_eff` (формули — SP_TAC_01_04). **Незалежно** від блочного gate: при обох
  увімкнених піксель скидається, якщо його позначила блочна маска **АБО** `Δ>thr`;
  спільної маски немає. Default off → EMA bit-exact.
- **Composite mask is dead-zone for rolling strategies (v1.5)**: rolling
  strategies stash `_last_dead_zone` after each call; `update()` uses it
  (not just the current-frame mask) so motion-history pixels show the raw
  current frame. Required because: (a) chroma EMA in MEAN/WEIGHTED has a
  ~24-frame time constant and would leak old colour onto pixels that just
  exited motion; (b) SUBPIXEL fusion warps purged frames by their estimated
  subpixel shift, smearing the "frame N value at slightly different HR-grid
  positions" — bypassing fused output at the dead-zone removes the smear.
- **Chroma EMA mask-aware reset (v1.5)**: rolling-mean and rolling-weighted
  apply `np.copyto(result_cr, cr_cur, where=dead_zone)` on each update, so
  the chroma state at history pixels never drifts away from current frame
  chroma. Matches EMA strategy's existing mask-aware reset semantics.

### 02_01. AccumulateFrames  {#SP_TAC_02_01}

> ⚠️ **Removed-API (batch).** `AccumulateFrames(frames, config, masks)` was the **offline
> batch** entry point (a fixed list of N frames). Batch mode was removed 2026-06-07; the sole
> live path is the rolling **`UpdateRollingAccumulator`** ([SP_TAC_02_02]) — one frame per
> iteration via `RollingAccumulator.update(frame)`. The error contract below
> (`INSUFFICIENT_FRAMES`, `DIMENSION_MISMATCH`, `MASK_DIMENSION_MISMATCH`, `REGISTRATION_FAILED`)
> applied to that removed list-taking function and is **not** raised on the rolling path. The
> rolling equivalent of `DIMENSION_MISMATCH` is a **state reset** (see [SP_TAC_03_01], CF-03):
> a frame whose shape differs from the accumulated state restarts accumulation cleanly rather
> than raising. The pseudocode is retained for historical reference and as the contract for the
> internal subpixel fusion helpers (`_fuse_on_hr_grid`), which still take a frame list.

Purpose: Часове накопичення — об'єднання N кадрів. Підтримує mask-aware accumulation
для кадрів з масками статичних пікселів (від AnalyzeMotion LOCAL_MOTION).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| frames | list[Frame] | yes | ≥ 2 кадри; всі однакового розміру (caller відповідає за ROI-нормалізацію) |
| config | AccumulationConfig | yes | Валідна конфігурація |
| masks | list[ndarray[H, W] or null] or null | no | null | Якщо задано: len == len(frames); кожна маска — bool ndarray або null (null = всі пікселі валідні). Використовується для LOCAL_MOTION кадрів |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | AccumulationResult | Накопичене зображення та метадані |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| INSUFFICIENT_FRAMES | len(frames) < 2 | Передати більше кадрів |
| DIMENSION_MISMATCH | Кадри мають різні розміри | Caller повинен нормалізувати розміри (ROI-crop) перед викликом |
| REGISTRATION_FAILED | Субпіксельна реєстрація не змогла знайти зміщення (низький контраст) | Спробувати інший метод (MEAN, MEDIAN) |
| MASK_DIMENSION_MISMATCH | Маска має інші розміри, ніж кадр | Перевірити формування масок |

Processing logic (pseudocode):

    FUNCTION AccumulateFrames(frames, config, masks):
        IF len(frames) < 2: RAISE INSUFFICIENT_FRAMES
        VALIDATE_SAME_DIMENSIONS(frames)
        IF masks IS NOT NULL AND len(masks) != len(frames): RAISE MASK_DIMENSION_MISMATCH

        float_frames = [TO_FLOAT32(f.pixels) FOR f IN frames]

        // Build combined mask: per-pixel count of valid contributions
        IF masks IS NOT NULL:
            combined_masks = []
            FOR i, m IN ENUMERATE(masks):
                IF m IS NOT NULL:
                    VALIDATE(m.shape == float_frames[i].shape[:2])
                    combined_masks.APPEND(m)
                ELSE:
                    combined_masks.APPEND(ONES(float_frames[i].shape[:2], dtype=bool))
            has_masks = true
        ELSE:
            has_masks = false

        IF config.strategy == MEAN:
            IF has_masks:
                // Masked mean: sum(pixel × mask) / sum(mask) per pixel
                weighted_sum = ZEROS_LIKE(float_frames[0])
                count = ZEROS(float_frames[0].shape[:2])
                FOR i, f IN ENUMERATE(float_frames):
                    mask_3c = EXPAND_MASK_TO_CHANNELS(combined_masks[i], f.channels)
                    weighted_sum += f × mask_3c
                    count += combined_masks[i]
                result_image = weighted_sum / MAX(count, 1)[..., NEWAXIS]
            ELSE:
                result_image = PIXEL_WISE_MEAN(float_frames)
            offsets = null

        ELSE IF config.strategy == MEDIAN:
            IF has_masks:
                // Masked median: per-pixel median only over valid frames
                result_image = MASKED_PIXEL_WISE_MEDIAN(float_frames, combined_masks)
            ELSE:
                result_image = PIXEL_WISE_MEDIAN(float_frames)
            offsets = null

        ELSE IF config.strategy == WEIGHTED:
            // ⚠️ REMOVED-BATCH-API (doc-stale, like §02_01): this `1/noise` weighting
            // described the batch `AccumulateFrames` path, removed with batch mode
            // (2026-06-07). The LIVE streaming WEIGHTED strategy is a positional recency
            // ramp (weight i for the i-th oldest buffered frame) maintained incrementally —
            // see the v1.9 invariant in §02_02 ([PL_REFACTOR CF-02]). `noise_estimation` is
            // not consulted on the live path.
            weights = []
            FOR f IN float_frames:
                noise = ESTIMATE_NOISE(f, config.noise_estimation)
                weights.APPEND(1.0 / MAX(noise, EPSILON))
            NORMALIZE(weights)
            IF has_masks:
                result_image = MASKED_WEIGHTED_MEAN(float_frames, weights, combined_masks)
            ELSE:
                result_image = WEIGHTED_MEAN(float_frames, weights)
            offsets = null

        ELSE IF config.strategy == SUBPIXEL:
            reference = float_frames[0]
            offsets = []
            FOR f IN float_frames:
                shift = PHASE_CORRELATION(reference, f)
                IF shift IS NULL: RAISE REGISTRATION_FAILED
                offsets.APPEND(shift)
            result_image = FUSE_ON_HR_GRID(float_frames, offsets)

        RETURN AccumulationResult(result_image, len(frames), config.strategy, offsets)

## 03. Validation Rules  {#SP_TAC_03}

### 03_01. Input Validation  {#SP_TAC_03_01}

- Frame pixels: dtype повинен бути uint8 або float32; інші типи — reject з INVALID_DTYPE
- Float32 зображення: значення поза [0.0, 1.0] обрізаються (clip) з попередженням в лог
- Uint8 зображення конвертуються в float32 (діапазон [0.0, 1.0]) перед обробкою
- Усі кадри повинні мати однакові (width, height, channels)
- Маски (якщо задані) повинні мати ті ж просторові розміри, що й кадри
- **Rolling path shape-change (CF-03):** на живому стрімі `RollingAccumulator.update(frame)`
  при зміні форми кадру (напр. зміна роздільності мід-стрім) **скидає** накопичений стан
  (`reset_state()`) і починає накопичення заново з поточного кадру — замість того щоб впасти
  всередині `np.stack`/running-sum (а та помилка ще й ковталася catch-all циклу обробки).

### 03_02. Configuration Validation  {#SP_TAC_03_02}

| Rule | Scope | Severity |
|------|-------|----------|
| frame_count ≥ 2 | AccumulationConfig | must |
| strategy == WEIGHTED → noise_estimation ≠ NONE | AccumulationConfig | must |
| subpixel_fusion використовується лише при strategy == SUBPIXEL | AccumulationConfig | must |
| stages.accumulation == true → accumulation config обов'язковий | PipelineConfig (flexible) | must |
| mode з накопиченням → accumulation обов'язковий | PipelineConfig | must |
| mode ∈ {MFSR, MFSR_NEURAL} → accumulation.strategy == SUBPIXEL | PipelineConfig | must |
| ema_adaptive_threshold застосовується лише при accumulation_strategy == EMA | AdaptiveEmaThresholdConfig | must |
| sensitivity_k > 0 | AdaptiveEmaThresholdConfig | must |
| noise_floor ≥ 0 AND shot_slope ≥ 0 | AdaptiveEmaThresholdConfig | must |
| enabled == true → noise_floor + shot_slope > 0 (ADAPTIVE_THRESHOLD_DEGENERATE) | AdaptiveEmaThresholdConfig | must |
| mode ∈ {HARD, SOFT} | AdaptiveEmaThresholdConfig | must |

## 04. Verification Criteria  {#SP_TAC_04}

### 04_01. Functional Expectations  {#SP_TAC_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| AccumulateFrames | Mean strategy | 16 кадрів статичної сцени з шумом | Зображення з меншим шумом (PSNR вищий за окремий кадр) |
| AccumulateFrames | Median strategy | 16 кадрів, 2 з hot pixels | Hot pixels видалені |
| AccumulateFrames | Subpixel strategy | Кадри з мікрозміщеннями | Зображення з більшою кількістю деталей + offsets != null |
| AccumulateFrames | Too few frames | 1 кадр | INSUFFICIENT_FRAMES |
| UpdateRollingAccumulator | EMA adaptive — static noise | EMA + adaptive enabled, статична шумна сцена | Шум згладжено як без порога (не тригериться на шумі); PSNR ≈ як у чистого EMA |
| UpdateRollingAccumulator | EMA adaptive — step change | різкий стрибок яскравості пікселя | HARD: вихід пікселя = raw негайно; SOFT: швидке сходження без довгого хвоста |
| UpdateRollingAccumulator | EMA adaptive — shadow | темний піксель + шум | thr = k·√a (>0) → шум тіней не тригерить gate (немає хибних спрацювань) |
| UpdateRollingAccumulator | EMA adaptive — disabled | enabled=false | Вихід EMA побітово незмінний |

### 04_02. Invariant Checks  {#SP_TAC_04_02}

| Invariant | Verification method |
|-----------|-------------------|
| AccumulationResult.frame_count = len(input frames) | Перевірити поле після accumulation |
| Float32 output ∈ [0.0, 1.0] | MIN(output) ≥ 0.0 AND MAX(output) ≤ 1.0 |
| FrameBuffer FIFO | Додати max_size+1 кадрів, перевірити що перший видалений |
| AccumulationResult dimensions (non-SUBPIXEL) | output.shape[:2] == input.shape[:2] |
| AccumulationResult offsets (SUBPIXEL only) | offsets ≠ null AND len(offsets) == frame_count |

### 04_03. Edge Cases  {#SP_TAC_04_03}

| Case | Input | Expected behavior |
|------|-------|-------------------|
| Мінімальний вхід | 2 кадри для accumulation | Працює (мінімальний frame_count) |
| Максимальний вхід | 1000 кадрів | FrameBuffer утримує max_size, зайві відкидаються FIFO |
| Нульовий рух (ідентичні кадри) | Копії одного кадру | Accumulation працює; MEAN = вхідний кадр; SUBPIXEL може знайти offsets (0,0) |
| EMA adaptive + both gates | EMA, block_motion + adaptive enabled | Піксель скидається за об'єднанням критеріїв (блочна маска OR Δ>thr) |
| Degenerate threshold | enabled=true, noise_floor=0, shot_slope=0 | reject (ADAPTIVE_THRESHOLD_DEGENERATE) |
| SOFT black pixel | mode=SOFT, noise_floor=0, y_prev=0 | thr floored at ε → без ділення на нуль; Δ>0 → g→1 (raw) |

## 05. Design Decisions  {#SP_TAC_DEC}

### DEC_01 — Adaptive-threshold config shape & threshold model  {#SP_TAC_DEC_01}

> **Status:** resolved
> **Date:** 2026-05-27
>
> Concept-level forks (apply mode, threshold type, gate relation) resolved in
> [C_TAC DEC_01](./temporal_accumulation.concept.md#C_TAC_DEC_01). This record
> pins the **contract shape**.

**Question:** Як змоделювати конфіг адаптивного порога — де він живе і як параметризувати поріг?

**Options considered:**
| Fork | Options | Chosen |
|------|---------|--------|
| Розміщення | вкладений `AdaptiveEmaThresholdConfig` (як `BlockMotionConfig`) / пласкі поля в StreamConfig | **вкладений config** |
| Параметризація порога | `k·√(a+b·y)` (k + модель шуму) / `√(A+B·y)` (2 параметри) | **k + (a,b)** |

**Decision:** Окрема структура `AdaptiveEmaThresholdConfig` ([SP_TAC_01_04](#SP_TAC_01_04)), вбудована у `StreamConfig` ([SP_WUS_01_28](./webcam_upscale.sp.md#SP_WUS_01_28)) як `ema_adaptive_threshold` (дзеркалить `BlockMotionConfig`). Поріг `thr = sensitivity_k · √(noise_floor + shot_slope·y)`.

**Rationale:**
- Вкладений config — консистентно з `BlockMotionConfig`, групує 5 пов'язаних knob'ів, не засмічує StreamConfig.
- `k` окремо від `(a,b)` — `sensitivity_k` лишається користувацьким множником, а `(noise_floor, shot_slope)` (або per-pixel карта C_SND) — моделлю шуму. Коли зашиють C_SND Phase 6, `√(a+b·y)` → калібрована σ, а `k` не змінюється: `k` має довговічну роль попри формальну надлишковість із (a,b).

**Rejected because:**
- *Пласкі поля* — засмічують StreamConfig, ламають патерн `BlockMotionConfig`.
- *`√(A+B·y)` (2 параметри)* — мінімальніше, але прибирає окремий «sensitivity» knob, який переживає заміну (a,b) на калібровану карту.

**Rollback:** Фіча additive і default-off; відкат = прибрати `AdaptiveEmaThresholdConfig` + поле `ema_adaptive_threshold` зі StreamConfig. Без міграції даних, без впливу на наявні контракти.

**Resolution trigger:** — (resolved)

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
| 2026-05-24 | v1.1 — Added streaming-mode contract UpdateRollingAccumulator [SP_TAC_02_02] consuming optional ZoneMotionDetector/GlobalMotionDetector from [SP_MOT](./motion_analysis.sp.md). Backwards-compatible: both detectors default null |
| 2026-05-24 | v1.2 — UpdateRollingAccumulator [SP_TAC_02_02] reworked to consume a single optional `BlockMotionDetector` (replaces ZoneMotionDetector + GlobalMotionDetector). Same contract shape (returns ndarray); composite phase replaces motion blocks with raw current frame |
| 2026-05-24 | v1.3 — UpdateRollingAccumulator [SP_TAC_02_02] now maintains a parallel `_window_masks` deque (FIFO of per-frame motion masks). Purge dead-zone is the union of every mask still in the buffer plus the current one — so motion is sticky for the buffer's lifetime. Composite phase unchanged |
| 2026-05-24 | v1.4 — Detector dependency upgraded to [SP_MOT v1.3](./motion_analysis.sp.md): `BlockMotionDetector` now tracks scene via self-maintained EMA reference (catches slow sub-threshold drift). No accumulator code change — contract surface stable, ghost-reduction is purely a detector-side fix |
| 2026-05-24 | v1.5 — `UpdateRollingAccumulator` composite now uses the buffer-lifetime `dead_zone` (not just the current frame's mask) for **rolling** strategies (MEAN, WEIGHTED, SUBPIXEL). Fixes chroma-EMA ghost on MEAN/WEIGHTED (chroma had a ~24-frame time constant and was not mask-aware) and subpixel-fusion smearing on SUBPIXEL (warped past frames' purged pixels landed at fractional positions, blurring after MEAN fuse). Chroma EMA in MEAN/WEIGHTED is also mask-aware now (`np.copyto(result_cr, cr_cur, where=dead_zone)`). Latency-side optimizations included: buffer purge uses `np.copyto` in-place instead of `np.where`-with-alloc, and composite likewise — eliminates one (H,W,3) float32 allocation per past frame per call. EMA strategy unchanged. Contract surface unchanged |
| 2026-05-27 | v1.6 — Added **AdaptiveEmaThresholdConfig** ([SP_TAC_01_04]) — per-pixel adaptive threshold for the EMA strategy: `thr = k·√(noise_floor + shot_slope·y)` (read-noise floor + shot), `HARD`\|`SOFT` apply modes via gain `g`, independent of the block-motion gate, default off (bit-exact EMA). Updated [SP_TAC_02_02] (EMA adaptive pseudocode + invariant), validation [SP_TAC_03_02], verification [SP_TAC_04_01/04_03]; added §05 Design Decisions ([SP_TAC_DEC_01]: nested config + k+(a,b) parametrization). Embedded into StreamConfig [SP_WUS_01_28] as `ema_adaptive_threshold`. Spec-only — implementation pending plan |
| 2026-06-21 | v1.9 — [PL_REFACTOR CF-02] Perf: the live streaming WEIGHTED strategy (a positional recency ramp `Σ i·fᵢ / S`, **not** the §03 batch `1/noise` weighting — now flagged removed-batch like §02_01) maintains its two running sums `Σ i·fᵢ` and `Σ fᵢ` incrementally in float64 (O(1) full-frame ops/frame) instead of rescanning the whole window each frame; rebuilds exactly on first frame / `reset_state` / window resize / hot strategy excursion. Output matches the fresh scan within float tolerance (≈1.2e-7); weighted-sum cost flat in `n` (≈1.4×/2.6×/4.6× faster at n=8/16/30). New invariant in §02_02; tests in `test_streaming.py`. No contract surface change |
| 2026-06-21 | v1.8 — [PL_REFACTOR CF-03] Doc reconciliation: §02_01 `AccumulateFrames` flagged as the **removed batch API** (batch mode removed 2026-06-07); its error contract does not apply to the live rolling path. Documented the rolling shape-change behavior in [SP_TAC_03_01]: `RollingAccumulator.update` resets state on a mid-stream frame-shape change (live resolution switch) instead of raising inside `np.stack`/running-sum. Code: shape-guard added to `RollingAccumulator.update`; test in `test_streaming.py`. No live-contract surface change |
| 2026-07-10 | v2.0 — Perf ([C_PO_03_01_09] / spike precorr_accum_30ms; правило `numpy-broadcast-vs-cv2-primitives`), контракт [SP_TAC_01_04] незмінний: (1) EMA **HARD**-гілка (color) — бінарний гейт означає a_eff ∈ {α, 1}, тож per-pixel-alpha арифметика замінена скалярним `cv2.addWeighted` + `cv2.copyTo(gate)`; гейт рахується у квадратній області (`Δ² > max(k²(nf+ss·y_prev), EPS²)`, без sqrt) — те саме рішення з точністю до fp-округлення на точних межах (fuzz-тест допускає ≤1e-5 розбіжних пікселів); gated-пікселі беруть raw біт-у-біт, blended ≤1e-7 vs формула. SOFT/disabled/gray гілки не змінені (disabled лишається біт-у-біт canonical EMA). (2) `update()` fast-path: float32-вхід не проходить redundant clip-copy (стрім передає нормалізований float32; update не мутує вхід — тест). Виміряно live @640×480 i5-6300U: стадія 29→11 мс. Тести: `test_cv2_primitive_swaps.py` |
| 2026-06-07 | v1.7 — Perf ([PL_TAC perf]): MEAN/WEIGHTED rolling strategies no longer physically purge the buffer + rebuild `running_sum` each frame — the `update()` composite already overrides the dead-zone with the current frame, so the purge was redundant (O(window) ≈ 80 ms at window 16). `running_sum` kept incremental; chroma-EMA reset retained. Output differs only by a motion-edge transient ≤ ~0.023 (decays to 0 within window frames; not the v1.5 ghost). SUBPIXEL keeps its purge (warp-smear). Measured ~83 → ~15 ms/frame. Pseudocode comment + invariants updated. Contract surface unchanged |
