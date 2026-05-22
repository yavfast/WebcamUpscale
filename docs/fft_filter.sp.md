# FFT Filters — Specification  {#SP_FFT}

> **Code:** SP_FFT
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from SP_WUS)
>
> **Concept:** [C_FFT](./fft_filter.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [fft_filter.plan.md](./fft_filter.plan.md)
>
> Специфікація пост-апскейл FFT-фільтрації у частотній області

## 01. Data Structures  {#SP_FFT_01}

### 01_01. FFTFilterConfig  {#SP_FFT_01_01}

Конфігурація пост-апскейл FFT-фільтрації (етап [7]). Окремий від RestorationConfig.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Чи увімкнений етап |
| method | enum(HIGH_BOOST, HOMOMORPHIC, BANDPASS) | yes | HIGH_BOOST | — | Метод FFT-фільтрації |
| high_boost_factor | float | no | 1.5 | > 1.0 | Коефіцієнт підсилення для HIGH_BOOST |
| homomorphic_gamma_l | float | no | 0.5 | > 0.0; < gamma_h | Low-frequency gain для HOMOMORPHIC |
| homomorphic_gamma_h | float | no | 2.0 | > gamma_l | High-frequency gain для HOMOMORPHIC |
| bandpass_low_cutoff | float | no | 0.05 | ∈ (0.0, 1.0); < high_cutoff | Нижня частота (відносно Nyquist) |
| bandpass_high_cutoff | float | no | 0.8 | ∈ (0.0, 1.0); > low_cutoff | Верхня частота (відносно Nyquist) |

Invariants:
- `enabled == false` → весь етап пропускається
- Параметри фільтрації відповідають вибраному `method`: `high_boost_factor` для HIGH_BOOST, `gamma_l/h` для HOMOMORPHIC, `cutoff` для BANDPASS
- Працює на luma-каналі (Y), chroma зберігається незмінною

### 01_02. FFTFilterResult  {#SP_FFT_01_02}

Результат пост-апскейл FFT-фільтрації.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Відфільтроване зображення |
| method | enum(HIGH_BOOST, HOMOMORPHIC, BANDPASS) | yes | — | — | Застосований метод |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки в секундах |

Invariants:
- `image` має ті ж просторові розміри, що й вхідне
- `image.dtype == float32`

## 02. Contracts  {#SP_FFT_02}

### 02_01. ApplyFFTFilter  {#SP_FFT_02_01}

Purpose: Пост-апскейл FFT-фільтрація (етап [7]). Працює на HR-зображенні після upscale.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| config | FFTFilterConfig | yes | enabled == true |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | FFTFilterResult | Відфільтроване зображення |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| (none specific) | — | FFT-фільтрація є чисельно стабільною операцією |

Processing logic (pseudocode):

    FUNCTION ApplyFFTFilter(image, config):
        start_time = NOW()

        // Luma-only: працюємо на Y каналі
        IF image.channels == 3:
            ycrcb = RGB_TO_YCrCb(image)
            luma = ycrcb[Y_CHANNEL]
            chroma = ycrcb[Cr, Cb]
        ELSE:
            luma = image
            chroma = NULL

        IF config.method == HIGH_BOOST:
            blurred = GAUSSIAN_BLUR(luma, sigma=1.0)
            high_pass = luma - blurred
            luma = luma + config.high_boost_factor × high_pass

        ELSE IF config.method == HOMOMORPHIC:
            log_image = LOG(luma + EPSILON)
            spectrum = FFT_2D(log_image)
            filter = HOMOMORPHIC_FILTER(spectrum.shape,
                config.homomorphic_gamma_l, config.homomorphic_gamma_h)
            filtered = IFFT_2D(spectrum × filter)
            luma = EXP(filtered) - EPSILON

        ELSE IF config.method == BANDPASS:
            spectrum = FFT_2D(luma)
            mask = BANDPASS_MASK(spectrum.shape,
                config.bandpass_low_cutoff, config.bandpass_high_cutoff)
            enhanced = spectrum × (1 + mask)
            luma = IFFT_2D(enhanced)

        luma = CLIP(luma, 0.0, 1.0)

        IF chroma IS NOT NULL:
            result = YCrCb_TO_RGB(MERGE(luma, chroma))
        ELSE:
            result = luma

        elapsed = NOW() - start_time
        RETURN FFTFilterResult(result, config.method, elapsed)

## 03. Validation Rules  {#SP_FFT_03}

### 03_01. Input Validation  {#SP_FFT_03_01}

- Frame pixels: dtype повинен бути float32; інші типи — конвертація або reject
- Float32 зображення: значення поза [0.0, 1.0] обрізаються (clip) з попередженням в лог

### 03_02. Configuration Validation  {#SP_FFT_03_02}

| Rule | Scope | Severity |
|------|-------|----------|
| homomorphic_gamma_l < homomorphic_gamma_h | FFTFilterConfig | must |
| bandpass_low_cutoff < bandpass_high_cutoff | FFTFilterConfig | must |
| high_boost_factor > 1.0 | FFTFilterConfig | must |
| bandpass_low_cutoff ∈ (0.0, 1.0) | FFTFilterConfig | must |
| bandpass_high_cutoff ∈ (0.0, 1.0) | FFTFilterConfig | must |
| homomorphic_gamma_l > 0.0 | FFTFilterConfig | must |

## 04. Verification Criteria  {#SP_FFT_04}

### 04_01. Functional Expectations  {#SP_FFT_04_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| ApplyFFTFilter | High-boost | HR зображення після upscale | Підвищена різкість, dimensions preserved |
| ApplyFFTFilter | Homomorphic | Зображення з нерівномірним освітленням | Нормалізоване освітлення |
| ApplyFFTFilter | Bandpass | HR зображення | Підсилення вибраних частот, dimensions preserved |

### 04_02. Invariant Checks  {#SP_FFT_04_02}

| Invariant | Verification method |
|-----------|-------------------|
| Output dimensions = input dimensions | Порівняти output.shape з input.shape |
| Float32 output ∈ [0.0, 1.0] | MIN(output) ≥ 0.0 AND MAX(output) ≤ 1.0 |
| output.dtype == float32 | Перевірити dtype результату |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
