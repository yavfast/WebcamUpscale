# Software Pre-Correction — Specification  {#SP_PCR}

> **Code:** SP_PCR
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-06-07 (v1.1 — bounded/damped corrections + adaptive tone curve)
>
> **Concept:** [C_PCR](./pre_correction.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [pre_correction.plan.md](./pre_correction.plan.md)
>
> Специфікація структур даних та контрактів для програмної попередньої корекції зображення

## 01. Data Structures  {#SP_PCR_01}

### 01_01. PreCorrectionConfig  {#SP_PCR_01_01}

Конфігурація етапу програмної попередньої корекції зображення (етап [2]).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Чи увімкнений етап |
| gamma_correction | bool | no | true | — | Майстер-перемикач **адаптивної тонової кривої** (midtone gamma до цілі + sine inverse-S; §C_PCR_03_01b) |
| tone_target | float | no | 0.45 | ∈ (0.05, 0.95) | Цільова середня яскравість `t`, до якої крива зсуває mean luma |
| tone_strength | float | no | 0.7 | ∈ [0.0, 1.0] | Демпфування midtone-гамми до identity: `p_eff = 1 + s·(p−1)`. 0 = без зсуву, 1 = повний |
| tone_compression | float | no | 0.5 | ∈ [0.0, 1.0] | Макс. амплітуда sine inverse-S (підйом тіней / стиск світел). Фактична `a = tone_compression·clip(p_dark+p_bright,0,1)` |
| gamma_target | float | no | 1.0 | ∈ (0.1, 5.0) | **Ручна** додаткова gamma поверх кривої (1.0 = без зміни, <1 = яскравіше, >1 = темніше). Складається з адаптивним показником |
| white_balance | bool | no | true | — | Баланс білого (gray world) з демпфуванням+clamp+збереженням luma |
| wb_strength | float | no | 0.7 | ∈ [0.0, 1.0] | Log-демпфування WB-gains: `g_eff = g_full^s`. 0 = без WB, 1 = повний gray-world |
| wb_gain_limit | float | no | 2.0 | ∈ [1.0, 8.0] | Clamp gains у `[1/limit, limit]` перед нормуванням на luma |
| auto_levels | bool | no | false | — | М'яке розтягування динамічного діапазону (headroom + cap + blend) |
| levels_clip_percent | float | no | 0.5 | ∈ (0.0, 5.0) | Відсоток відсікання з кожного краю гістограми для auto_levels |
| levels_strength | float | no | 0.7 | ∈ [0.0, 1.0] | Blend до розтягнутого: `(1−s)·x + s·stretched` |
| levels_max_gain | float | no | 3.0 | ∈ [1.0, 20.0] | Cap підсилення розтягу (захист низькоконтрастних сцен від вибуху) |
| levels_headroom | float | no | 0.02 | ∈ [0.0, 0.2] | Вихід мапиться у `[headroom, 1−headroom]`, а не в чисті 0/1 |
| exposure_compensation | float | no | 0.0 | ∈ (-2.0, 2.0) | Програмна компенсація експозиції (EV). 0.0 = без зміни |
| highlight_knee | float | no | 0.8 | ∈ [0.5, 1.0) | Поріг inverse-exp soft-shoulder для світел після `×2^EV` |
| param_sample_step | int | no | 8 | ≥ 1 | Крок страйдової підвибірки для **оцінки параметрів** корекції (WB-середнє, tone mean/p_dark/p_bright, auto-levels перцентилі). 1 = повний кадр. Сама корекція застосовується до всіх пікселів |
| param_smoothing | float | no | 0.0 | [0.0, 0.98] | [C_PO_DEC_06] Opt-in EMA-згладжування оцінених параметрів між кадрами стріму: eff = (1−s)·new + s·prev для WB gains / tone p_eff+amplitude / auto-levels перцентилів. 0.0 = off (bit-exact пер-кадрова оцінка). Діє лише з caller-owned `param_state` dict; стрім скидає його на scene_change ([C_PO_03_01_11]) |

Invariants:
- `enabled == false` → весь етап пропускається, інші поля ігноруються
- Порядок застосування: white_balance → exposure_compensation → gamma_correction (тонова крива) → auto_levels
- Кожен підметод незалежний: можна увімкнути лише white_balance без тонової кривої
- **Bounded-operator** (C_PCR_01_02): кожна корекція — стиск із fixed points у 0/1 і
  обмеженим gain; при `strength<1` і `a<1` кліпінг неможливий
- Тонова крива `T(L)` діє на luma `L=dot(RGB,[0.299,0.587,0.114])`; кольори масштабуються
  на `T(L)/max(L,ε)` (збереження відтінку/хроми). `T(0)=0`, `T(1)=1`, монотонна
- WB суто хроматичний: gains нормуються так, що luma не змінюється
- `param_sample_step` впливає **лише на оцінку параметрів** (статистики `result[::N,::N]`), не на множину коригованих пікселів; WB-середнє рахується один раз і перевикористовується для tone-mean (luma = dot(channel means, ваги ITU-R 601), пропагуючись крізь лінійні WB/exposure)

### 01_02. PreCorrectionResult  {#SP_PCR_01_02}

Результат програмної попередньої корекції.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Скориговане зображення |
| applied_gamma | float | no | null | > 0.0 | Фактично застосований ефективний показник тонової кривої `p_eff` (після демпфування, ручної gamma та clamp; null якщо gamma_correction = false) |
| white_balance_gains | tuple[float, float, float] or null | no | null | — | RGB gains для WB (null якщо white_balance = false) |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки в секундах |

Invariants:
- `image` має ті ж просторові розміри (H, W, C), що й вхідне зображення
- `image.dtype == float32`

## 02. Contracts  {#SP_PCR_02}

### 02_01. PreCorrectImage  {#SP_PCR_02_01}

Purpose: Програмна попередня корекція зображення (етап [2]).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| config | PreCorrectionConfig | yes | enabled == true |
| dark_frame | ndarray[H, W, C] or null | no | float32; той самий shape; пробрасується у DetectAndCorrectNoise [SP_SND_02_02] |
| defect_mask | ndarray[H, W, C] or null | no | bool; той самий shape; пробрасується у DetectAndCorrectNoise |
| flat_field | ndarray[H, W, C] or null | no | float32 > 0; той самий shape; пробрасується у DetectAndCorrectNoise |
| consume_input | bool (keyword) | no (default false) | [C_PO_03_01_09] Передача власності: true ⇒ caller гарантує свіжий нормалізований float32 ∈ [0,1] без інших референсів — корекції мутують його in-place (мінус повнокадрова clip-копія). Не-float32 вхід завжди копіюється. false ⇒ вхід недоторканий (поточний контракт) |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | PreCorrectionResult | Скориговане зображення та метадані |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| (none) | — | PreCorrectImage не генерує помилок, лише попередження |

Warnings (non-halting):
| Code | Condition | Guidance |
|------|-----------|----------|
| OVERCORRECTION | Після корекції > 5% пікселів обрізано (clipped) | Зменшити strength або вимкнути окремі методи. Логується як WARNING. За дизайном при `strength<1`/`a<1` практично не виникає |

Processing logic (pseudocode):

> **Implementation note (perf).** The pseudocode below is the **reference math**. The
> implementation MAY evaluate the tone curve `T(L)` and the exposure soft-shoulder via a
> 1024-entry integer LUT (sample the 1-D function once, map pixels by nearest index) and
> fuse the auto-levels stretch+blend into a single affine `result·A + B`, provided the
> output stays within display tolerance of this math (≤ 1/1024 ≈ sub-8-bit). The
> overcorrection diagnostic MAY be estimated on the strided subsample. [PL_PCR perf]

    FUNCTION PreCorrectImage(image, config):
        start_time = NOW()
        result = COPY(image)
        wb_gains = null;  applied_gamma = null
        step = config.param_sample_step      // ≥1; 8 = 1/64 of pixels
        mean_ch = null                       // running subsampled per-channel mean (linear stages)
        w = [0.299, 0.587, 0.114]            // ITU-R 601 luma weights

        // 1. White balance — gray world, LOG-DAMPED + CLAMPED + LUMA-PRESERVING
        IF config.white_balance:
            mean_ch = MEAN(result[::step, ::step], axis=(0,1))
            gray_mean = MEAN(mean_ch)
            g_full = gray_mean / MAX(mean_ch, 1e-6)            // per-channel gray-world gain
            g = g_full ^ config.wb_strength                   // log-domain damping toward 1
            // luma-preserving normalization FIRST: keep dot(mean·g, w) == dot(mean, w)
            luma_before = DOT(mean_ch, w);  luma_after = DOT(mean_ch * g, w)
            IF luma_after > 1e-6: g = g * (luma_before / luma_after)
            g = CLIP(g, 1/config.wb_gain_limit, config.wb_gain_limit)  // hard safety bound LAST
            wb_gains = (g[R], g[G], g[B])
            result = result * g
            mean_ch = mean_ch * g                              // propagate (linear)

        // 2. Exposure compensation — multiply then INVERSE-EXP soft shoulder (no hard clip)
        IF config.exposure_compensation != 0.0:
            factor = 2.0 ^ config.exposure_compensation
            result = result * factor
            knee = config.highlight_knee
            // identity below knee; C¹ at knee; asymptotic to 1 above
            result = WHERE(result <= knee,
                           result,
                           knee + (1-knee) * (1 - EXP(-(result-knee)/(1-knee))))
            mean_ch = null                                     // shoulder is non-linear

        // 3. Adaptive tone curve — replaces hard-step gamma + raw stretch (§C_PCR_03_01b)
        IF config.gamma_correction:
            sample = result[::step, ::step]
            IF result has 3 channels:
                IF mean_ch == null: mean_ch = MEAN(sample, axis=(0,1))
                m = CLIP(DOT(CLIP(mean_ch,0,1), w), 1e-4, 1-1e-4)   // mean luma
                Lsamp = sample · w (per-pixel luma of subsample)
            ELSE:
                Lsamp = CLIP(sample[...,0], 0, 1)
                m = CLIP(MEAN(Lsamp), 1e-4, 1-1e-4)
            // grounded midtone gamma to target, damped + clamped
            t = config.tone_target
            p = LN(t) / LN(m)                                  // T(m)=m^p=t  → correct direction
            p_eff = 1 + config.tone_strength * (p - 1)
            p_eff = p_eff * config.gamma_target                // fold manual gamma (>1 darker, default 1)
            p_eff = CLIP(p_eff, 0.4, 2.5)
            applied_gamma = p_eff
            // adaptive sine inverse-S amplitude from edge occupancy
            p_dark   = MEAN(Lsamp < 0.15)
            p_bright = MEAN(Lsamp > 0.85)
            a = config.tone_compression * CLIP(p_dark + p_bright, 0, 1)   // a ∈ [0,1]
            // apply T(L) on full-frame luma; scale chroma by T(L)/L
            L  = (result · w  if 3ch else CLIP(result[...,0],0,1))
            Lc = CLIP(L, 0, 1)
            T1 = Lc ^ p_eff
            T  = CLIP(T1 + (a/(2π)) * SIN(2π * T1), 0, 1)
            IF 3 channels:
                gain = T / MAX(L, 1e-6)
                result = result * gain[..., None]
            ELSE:
                result[...,0] = T
            mean_ch = null

        // 4. Auto-levels — SOFT: headroom + gain cap + strength blend
        IF config.auto_levels:
            sample = result[::step, ::step]
            low  = PERCENTILE(sample, config.levels_clip_percent)
            high = PERCENTILE(sample, 100 - config.levels_clip_percent)
            span = high - low
            IF span > 1e-6:
                out_lo = config.levels_headroom;  out_hi = 1 - out_lo
                scale = MIN((out_hi - out_lo) / span, config.levels_max_gain)
                stretched = out_lo + (result - low) * scale
                s = config.levels_strength
                result = (1 - s) * result + s * stretched

        // overcorrection warning (diagnostic only) computed BEFORE clip, then clip
        IF modified AND logger.WARNING enabled:
            overflow = MEAN((result < 0) OR (result > 1))
            IF overflow > 0.05: LOG_WARNING("OVERCORRECTION")
        result = CLIP(result, 0.0, 1.0)

        elapsed = NOW() - start_time
        RETURN PreCorrectionResult(result, applied_gamma, wb_gains, elapsed)

## 03. Validation Rules  {#SP_PCR_03}

| Rule | Scope | Severity |
|------|-------|----------|
| `levels_clip_percent` ∈ (0.0, 5.0) | PreCorrectionConfig | must |
| `gamma_target` ∈ (0.1, 5.0) | PreCorrectionConfig | must |
| `exposure_compensation` ∈ (-2.0, 2.0) | PreCorrectionConfig | must |
| `tone_target` ∈ (0.05, 0.95) | PreCorrectionConfig | must |
| `tone_strength`, `tone_compression`, `wb_strength`, `levels_strength` ∈ [0.0, 1.0] | PreCorrectionConfig | must |
| `wb_gain_limit` ∈ [1.0, 8.0] | PreCorrectionConfig | must |
| `levels_max_gain` ∈ [1.0, 20.0] | PreCorrectionConfig | must |
| `levels_headroom` ∈ [0.0, 0.2] | PreCorrectionConfig | must |
| `highlight_knee` ∈ [0.5, 1.0) | PreCorrectionConfig | must |
| `stages.pre_correction == true` → `pre_correction` config обов'язковий | PipelineConfig (flexible) | must |
| Input image dtype == float32 | PreCorrectImage | must |
| Input image values ∈ [0.0, 1.0] | PreCorrectImage | must (clip з попередженням) |

## 04. Verification Criteria  {#SP_PCR_04}

### 04_01. Functional Expectations  {#SP_PCR_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| PreCorrectImage | Tone curve on dark image | Темне зображення (mean ≈ 0.2), tone_target 0.45 | `applied_gamma < 1.0`, output **brighter** (mean зростає до t), напрям правильний |
| PreCorrectImage | Tone curve on bright image | Світле зображення (mean ≈ 0.8), tone_target 0.45 | `applied_gamma > 1.0`, output **darker** (mean спадає до t) |
| PreCorrectImage | Tone curve never clips | Будь-яке зображення ∈ [0,1], tone_strength<1, tone_compression<1 | `min(out) ≥ 0`, `max(out) ≤ 1`; чисті 0 і 1 лишаються на місці (fixed points) |
| PreCorrectImage | Tone curve monotonic | Зростаючий рамп яскравості | `T(L)` монотонно зростає (немає інверсій порядку) |
| PreCorrectImage | White balance on tinted | Зображення з синім відтінком | `wb_gains[B] < 1.0`, `wb_gains[R] > 1.0`; gains ∈ `[1/limit, limit]`; mean luma ≈ незмінна |
| PreCorrectImage | WB never blows up | Канал з майже нульовим середнім | `wb_gains` обмежені `wb_gain_limit`, без вибуху (≤ limit) |
| PreCorrectImage | Exposure soft shoulder | ev=+2 на яскравому кадрі | Світла котяться до 1 (не зрізаються масово); clipped ratio малий |
| PreCorrectImage | Auto levels soft | Низькоконтрастне зображення (range 0.4-0.6) | Контраст зростає, але output не доходить до чистих 0/1 (headroom); підсилення ≤ `levels_max_gain` |
| PreCorrectImage | Disabled | enabled=false | Етап пропускається, кадр без змін |
| PreCorrectImage | Overcorrection | Зображення з екстремальними значеннями + сильні налаштування | OVERCORRECTION warning при >5% clipped |

### 04_02. Invariant Checks  {#SP_PCR_04_02}

| Invariant | Verification method |
|-----------|-------------------|
| Float32 output ∈ [0.0, 1.0] | MIN(output) ≥ 0.0 AND MAX(output) ≤ 1.0 |
| Output dimensions == input dimensions | output.shape == input.shape |
| Output dtype == float32 | output.dtype == np.float32 |
| Tone curve fixed points | T(0)=0, T(1)=1 (an all-black / all-white frame is unchanged by the curve) |
| Tone curve monotonic | for sorted L, T(L) non-decreasing (a ≤ 1) |
| WB luma-preserving | dot(mean·gains, w) ≈ dot(mean, w) — exact unless the gain clamp bites (hard safety bound takes precedence; tone curve corrects residual drift) |
| WB gains bounded | all gains ∈ [1/wb_gain_limit, wb_gain_limit] (clamp applied last) |
| No forced extremes | with strength<1, a frame strictly inside (0,1) stays strictly inside (0,1) |

### 04_03. Pipeline Integration  {#SP_PCR_04_03}

| Scenario | Preconditions | Steps | Expected result |
|----------|--------------|-------|-----------------|
| Pre-correction + accumulation | Pre-correction normalizes frames before accumulation | Pre-correct → Accumulate | Accumulation на нормалізованих кадрах, менше варіації |
| Flexible stages: pre_correction enabled | stages.pre_correction=true, config provided | RunPipeline з pre-correction | Pre-correction applied before motion analysis |

### 04_04. Pipeline State Transitions  {#SP_PCR_04_04}

```
[CAPTURING] --frames_ready()--> [PRE_CORRECTING]
[PRE_CORRECTING] --done/skip()--> [ANALYZING_MOTION]
```

- Етап пропускається якщо `pre_correction.enabled == false` або конфігурація не задана
- Pre-correction не генерує fatal errors — лише warnings (OVERCORRECTION)

## Changelog

| Date | Change |
|------|--------|
| 2026-07-10 | [C_PO_03_01_09 / spike precorr_accum_30ms] (1) Keyword-параметр `consume_input` (default false = поточний контракт): opt-in передача власності входу — стрім-петля передає свій свіжий float32 і уникає повнокадрової clip-копії. (2) Perf, без зміни контракту: WB-гейни та tone-luma-gain застосовуються через cv2.multiply/merge (біт-у-біт ≡ numpy channel-broadcast, тест-гейт `test_cv2_primitive_swaps.py`; правило `numpy-broadcast-vs-cv2-primitives`); `_lut_map` збирає через `np.take(mode="clip")` (індекс-ідентично, санітизація NaN/inf збережена ДО astype за `lut-perf-safety`). Виміряно live @640×480 i5-6300U: стадія 47→16 мс |
| 2026-06-10 | [C_PO_DEC_06] Added `param_smoothing` (default 0.0 = off, bit-exact) + keyword-параметри `pre_correct_image(detection_state=, param_state=)`: detection_state прокидається в `detect_and_correct_noise` (стрім-кеш детекції, SP_SND), param_state — EMA-стан параметрів, очищується стрімом на scene_change. Тести: test_param_reuse.py (off ≡ біт-у-біт; blend між кадрами; relock після clear) |
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
| 2026-06-03 | Perf optimization (no contract change to output): added `param_sample_step` (default 8) — correction PARAMETERS estimated on a strided subsample; WB per-channel mean computed once and reused for gamma brightness (analytic luma) instead of a separate cvtColor. Also: overcorrection warning made diagnostic-only/conditional, removed redundant final astype, all-off → passthrough. PreCorrectImage pseudocode updated. Measured ~1.8× (WB+gamma) / ~2.6× (with auto-levels) @640×480; output stays float32∈[0,1], within tol of full-res |
| 2026-06-07 | v1.1 — Bounded/damped corrections. **New fields:** `tone_target`, `tone_strength`, `tone_compression`, `wb_strength`, `wb_gain_limit`, `levels_strength`, `levels_max_gain`, `levels_headroom`, `highlight_knee`. **Behaviour change:** `gamma_correction` now drives an adaptive tone curve `T(L)` (grounded γ=ln(t)/ln(m) damped + sine inverse-S) — fixes the inverted hard-step gamma. WB log-damped/clamped/luma-preserving; exposure inverse-exp shoulder; auto-levels headroom+gain-cap+blend. New invariants (fixed points, monotonic, luma-preserving, no forced extremes) + verification scenarios. Breaking config change (research project) |
| 2026-06-07 | Perf (no contract change): tone curve + exposure shoulder MAY use a 1024-entry integer LUT, auto-levels MAY fuse to one affine in-place, overcorrection MAY scan the subsample — output within ≤1/1024 of the reference pseudocode. Added implementation note above the pseudocode. Measured ~2× @640×480 ([PL_PCR perf]) |
