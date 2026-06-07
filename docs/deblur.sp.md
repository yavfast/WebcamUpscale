# Відновлення зображення (DeBlur) — Specification  {#SP_DBL}

> **Code:** SP_DBL
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-06-07 (v1.3 — MeasureFocus perf: opt-in downsample for the revert guard + cached radial mask)
>
> **Concept:** [C_DBL](./deblur.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) (shared types: Frame, PipelineConfig)
> **Used by specs:** [SP_WUS](./webcam_upscale.sp.md)
> **Plan:** [deblur.plan.md](./deblur.plan.md)
>
> Специфікація структур даних та контрактів для етапу [5] відновлення
> зображення: деконволюція, оцінка PSF та оцінка різкості.

## 01. Data Structures  {#SP_DBL_01}

> Extracted from: [SP_WUS_01](./webcam_upscale.sp.md#SP_WUS_01) (01_08..01_11)

### 01_01. RestorationConfig  {#SP_DBL_01_01}

> Origin: [SP_WUS_01_08](./webcam_upscale.sp.md#SP_WUS_01_08)

Конфігурація етапу відновлення зображення (DeBlur + FFT).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Чи увімкнений етап відновлення |
| deblur_method | enum(NONE, WIENER, RICHARDSON_LUCY, BLIND, NAFNET, RESTORMER) | yes | NONE | — | Метод деконволюції |
| fft_enhance | enum(NONE, HIGH_BOOST, HOMOMORPHIC, BANDPASS) | yes | NONE | — | Метод FFT-підсилення контрасту |
| psf_estimation | enum(NONE, FFT_AUTO, GAUSSIAN, DISK) | no | NONE | — | Спосіб оцінки PSF |
| psf_kernel_size | int | no | 15 | odd; 3..51 | Розмір ядра PSF |
| psf_sigma | float | no | 2.0 | > 0.0 | Sigma для GAUSSIAN PSF |
| psf_radius | float | no | 5.0 | > 0.0 | Радіус для DISK PSF |
| wiener_snr | float | no | 30.0 | > 0.0 | Estimated SNR для Wiener filter (дБ) |
| rl_max_iterations | int | no | 50 | 2..500 | Верхня межа ітерацій Richardson-Lucy (авто-зупинка спрацьовує раніше) |
| rl_alpha | float | no | 4.0 | > 0.0 | Вага регуляризації для критерію авто-зупинки RL (більший → раніша зупинка) |
| deblur_model_path | string or null | no | null | Файл має існувати для NAFNET, RESTORMER | Шлях до ваг нейромережі DeBlur |
| high_boost_factor | float | no | 1.5 | > 1.0 | Коефіцієнт підсилення для HIGH_BOOST |
| homomorphic_gamma_l | float | no | 0.5 | > 0.0; < gamma_h | Low-frequency gain для HOMOMORPHIC |
| homomorphic_gamma_h | float | no | 2.0 | > gamma_l | High-frequency gain для HOMOMORPHIC |
| bandpass_low_cutoff | float | no | 0.05 | ∈ (0.0, 1.0); < high_cutoff | Нижня частота (відносно Nyquist) |
| bandpass_high_cutoff | float | no | 0.8 | ∈ (0.0, 1.0); > low_cutoff | Верхня частота (відносно Nyquist) |
| device | enum(CPU, GPU) | no | CPU | — | Пристрій для neural deblur |

Invariants:
- Якщо `deblur_method ∈ {WIENER, RICHARDSON_LUCY}` та `psf_estimation == NONE`: потрібно задати або GAUSSIAN, або DISK як PSF
- Якщо `deblur_method ∈ {NAFNET, RESTORMER}`: `deblur_model_path` обов'язковий
- Якщо `deblur_method == BLIND`: `psf_estimation` ігнорується (PSF оцінюється автоматично)
- `enabled == false` → весь етап пропускається, інші поля ігноруються
- `deblur_method == NONE AND fft_enhance == NONE AND enabled == true` → warning, фактично no-op
- **Legacy FFT fields** (`fft_enhance`, `high_boost_factor`, `homomorphic_gamma_*`, `bandpass_*`): збережені для зворотної сумісності з legacy PipelineMode. При використанні flexible stages (PipelineStageFlags) — FFT фільтрація налаштовується через окремий FFTFilterConfig (SP_WUS_01_23), а `fft_enhance` в RestorationConfig ігнорується. RunPipeline ніколи не застосовує обидва одночасно: legacy mode використовує RestoreImage з FFT, flexible mode використовує ApplyFFTFilter

UI exposure: панель `[5] DeBlur` дозволяє налаштувати `wiener_snr` (для WIENER/BLIND), `rl_max_iterations` та `rl_alpha` (для RICHARDSON_LUCY — Richardson-Lucy використовує автоматичну зупинку, ці поля задають верхню межу та консервативність) та підсекцію **PSF Estimation** (`psf_estimation`, `psf_kernel_size`, `psf_sigma` для GAUSSIAN, `psf_radius` для DISK). Поля показуються умовно за обраним методом, персистяться через `/api/ui/state` і застосовуються наживо в стрім-режимі (hot-update через `/api/stream/update`). `rl_alpha` — advanced-поле.

### 01_02. FocusMeasure  {#SP_DBL_01_02}

> Origin: [SP_WUS_01_09](./webcam_upscale.sp.md#SP_WUS_01_09)

Результат оцінки фокусу зображення через частотний аналіз.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| score | float | yes | — | ∈ [0.0, 1.0] | Нормалізована оцінка різкості (1.0 = ідеально різке) |
| high_freq_energy | float | yes | — | ≥ 0.0 | Енергія високочастотних компонент |
| total_energy | float | yes | — | > 0.0 | Загальна спектральна енергія |
| is_in_focus | bool | yes | — | — | true якщо score > focus_threshold |

Invariants:
- `score == high_freq_energy / total_energy` (нормалізоване)
- `high_freq_energy ≤ total_energy` (high_freq — підмножина спектру, тому score ∈ [0.0, 1.0])
- `total_energy > 0` (ненульове зображення)

### 01_03. PSFEstimate  {#SP_DBL_01_03}

> Origin: [SP_WUS_01_10](./webcam_upscale.sp.md#SP_WUS_01_10)

Оцінка Point Spread Function оптичної системи.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| kernel | ndarray[K, K] | yes | — | float32; сума = 1.0; K = psf_kernel_size | Ядро PSF (нормалізоване) |
| kernel_size | int | yes | — | odd; 3..51 | Розмір ядра |
| estimation_method | enum(FFT_AUTO, GAUSSIAN, DISK, BLIND) | yes | — | — | Метод оцінки |
| blur_type | enum(GAUSSIAN, DISK, MOTION, UNKNOWN) | no | UNKNOWN | — | Виявлений тип розмиття |
| estimated_radius | float | no | null | > 0.0, якщо задано | Оцінений радіус розмиття в пікселях |

Invariants:
- `kernel.shape == (kernel_size, kernel_size)`
- `ABS(SUM(kernel) - 1.0) < EPSILON` (нормалізованість)
- Усі значення `kernel` ≥ 0

### 01_04. RestorationResult  {#SP_DBL_01_04}

> Origin: [SP_WUS_01_11](./webcam_upscale.sp.md#SP_WUS_01_11)

Результат етапу відновлення зображення.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Відновлене зображення |
| deblur_method | enum(NONE, WIENER, RICHARDSON_LUCY, BLIND, NAFNET, RESTORMER) | yes | — | — | Застосований метод DeBlur |
| fft_method | enum(NONE, HIGH_BOOST, HOMOMORPHIC, BANDPASS) | yes | — | — | Застосований метод FFT |
| psf_estimate | PSFEstimate or null | no | null | — | Оцінена PSF (якщо використовувалась) |
| focus_before | FocusMeasure | yes | — | — | Різкість до відновлення |
| focus_after | FocusMeasure | yes | — | — | Різкість після відновлення |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки в секундах |

Invariants:
- `image` має ті ж просторові розміри (H, W, C), що й вхідне зображення
- `image.dtype == float32`

Expected outcomes (порушення не є помилкою, але генерує warning у лозі):
- `focus_after.score ≥ focus_before.score` — restoration має покращувати різкість. Порушується при: невірній PSF, deblur на вже різкому зображенні, over-sharpening. Логувати як WARNING, не зупиняти піпелайн

## 02. Contracts  {#SP_DBL_02}

> Extracted from: [SP_WUS_02](./webcam_upscale.sp.md#SP_WUS_02) (02_06..02_08)

### 02_01. MeasureFocus  {#SP_DBL_02_01}

> Origin: [SP_WUS_02_06](./webcam_upscale.sp.md#SP_WUS_02_06)

Purpose: Оцінка різкості зображення через аналіз частотного спектру (FFT).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| high_freq_threshold | float | no | 0.3 | ∈ (0.0, 1.0); частка Nyquist-частоти |
| focus_threshold | float | no | 0.15 | ∈ (0.0, 1.0) | Поріг для класифікації is_in_focus (score > focus_threshold → in focus) |
| downsample_max_dim | int \| None | no | None | keyword-only; якщо задано і max(H,W) > значення — зображення зменшується (INTER_AREA) до цього розміру по довшій стороні **перед** to_gray/FFT. None = повна роздільність (бітово-ідентично до numpy-FFT референсу) |

> **Perf [C_PO/fix 2026-06-07]:** `score` — це **відносний** ratio високочастотної енергії, тож для порівняльних викликів (focus-revert guard у RestorePipeline, який міряє before/after) `MeasureFocus` запускається на ≤256px проксі (`downsample_max_dim=256`). Це найдорожча частина deblur на повній роздільності (full-frame to_gray + cv2.dft ×2/кадр): deblur 47.7→27.6мс @640×480, 215→106мс @1080p. Радіальна high-freq маска залежить лише від (H,W,threshold) і кешується за формою (без зміни score). FFT_AUTO-оцінка PSF і всі дефолтні виклики лишаються на повній роздільності.

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | FocusMeasure | Оцінка різкості |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| ZERO_IMAGE | Зображення повністю чорне (всі пікселі = 0) | Перевірити вхідні дані |

Processing logic (pseudocode):

    FUNCTION MeasureFocus(image, high_freq_threshold):
        IF MAX(image) == 0: RAISE ZERO_IMAGE

        gray = TO_GRAYSCALE(image) IF image.channels == 3 ELSE image
        spectrum = FFT_2D(gray)
        magnitude = ABS(spectrum)

        total_energy = SUM(magnitude^2)
        // Маска високих частот: відстань від центру > threshold × max_radius
        high_mask = DISTANCE_FROM_CENTER(spectrum.shape) > high_freq_threshold × MAX_RADIUS
        high_freq_energy = SUM(magnitude[high_mask]^2)

        score = high_freq_energy / total_energy
        is_in_focus = score > focus_threshold

        RETURN FocusMeasure(score, high_freq_energy, total_energy, is_in_focus)

### 02_02. EstimatePSF  {#SP_DBL_02_02}

> Origin: [SP_WUS_02_07](./webcam_upscale.sp.md#SP_WUS_02_07)

Purpose: Оцінка Point Spread Function (PSF) оптичної системи камери.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| method | enum(FFT_AUTO, GAUSSIAN, DISK) | yes | — |
| kernel_size | int | yes | odd; 3..51 |
| sigma | float | no | > 0.0 | Для GAUSSIAN |
| radius | float | no | > 0.0 | Для DISK |

Output:
| Field | Type | Description |
|-------|------|-------------|
| psf | PSFEstimate | Оцінене ядро PSF |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| PSF_ESTIMATION_FAILED | FFT_AUTO не зміг виявити характерний паттерн blur | Спробувати GAUSSIAN або DISK з ручними параметрами |
| INVALID_KERNEL_SIZE | kernel_size < 3 або парне | Задати непарне значення ≥ 3 |

Processing logic (pseudocode):

    FUNCTION EstimatePSF(image, method, kernel_size, sigma, radius):
        IF kernel_size < 3 OR kernel_size % 2 == 0: RAISE INVALID_KERNEL_SIZE

        IF method == GAUSSIAN:
            kernel = GAUSSIAN_KERNEL(kernel_size, sigma)
            blur_type = GAUSSIAN
            estimated_radius = sigma × 2

        ELSE IF method == DISK:
            kernel = DISK_KERNEL(kernel_size, radius)
            blur_type = DISK
            estimated_radius = radius

        ELSE IF method == FFT_AUTO:
            gray = TO_GRAYSCALE(image)
            spectrum = FFT_2D(gray)
            // Аналіз спаду амплітуди в частотній області
            // Gaussian blur → spectrum спадає як Gaussian
            // Disk blur → spectrum має характерні нулі (Airy pattern)
            (blur_type, estimated_radius) = ANALYZE_SPECTRAL_FALLOFF(spectrum)
            IF blur_type == UNKNOWN: RAISE PSF_ESTIMATION_FAILED
            kernel = RECONSTRUCT_PSF(blur_type, estimated_radius, kernel_size)

        kernel = kernel / SUM(kernel)  // Нормалізація
        RETURN PSFEstimate(kernel, kernel_size, method, blur_type, estimated_radius)

### 02_03. RestoreImage  {#SP_DBL_02_03}

> Origin: [SP_WUS_02_08](./webcam_upscale.sp.md#SP_WUS_02_08)

Purpose: Відновлення зображення — DeBlur та/або FFT-підсилення контрасту.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0] |
| config | RestorationConfig | yes | enabled == true |
| psf | PSFEstimate or null | no | Обов'язковий для WIENER, RICHARDSON_LUCY |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | RestorationResult | Відновлене зображення та метадані |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| PSF_REQUIRED | deblur_method ∈ {WIENER, RICHARDSON_LUCY} і psf == null | Спершу запустити EstimatePSF або задати PSF вручну |
| DEBLUR_MODEL_NOT_FOUND | deblur_model_path вказує на неіснуючий файл | Завантажити модель |
| DEBLUR_DIVERGED | Richardson-Lucy ітерації не збіглися (значення ростуть необмежено до спрацювання авто-зупинки) | Перевірити PSF (некоректне ядро) або зменшити rl_alpha |
| GPU_UNAVAILABLE | device = GPU, але GPU недоступний | Перемкнути на CPU |

Processing logic (pseudocode):

    FUNCTION RestoreImage(image, config, psf):
        start_time = NOW()
        focus_before = MeasureFocus(image)

        // Luma-chroma separation: обробка лише Y каналу для уникнення хроматичних артефактів
        IF image.channels == 3:
            ycrcb = RGB_TO_YCrCb(image)
            result = ycrcb[Y_CHANNEL]    // лише яскравість
            chroma = ycrcb[Cr, Cb]       // зберігаємо незмінними
        ELSE:
            result = COPY(image)
            chroma = NULL

        // Етап 1: DeBlur (якщо задано) — працює лише на luma
        IF config.deblur_method != NONE:
            IF config.deblur_method == WIENER:
                IF psf IS NULL: RAISE PSF_REQUIRED
                spectrum = FFT_2D(result)
                psf_spectrum = FFT_2D(PAD_TO(psf.kernel, result.shape))
                // H_wiener = conj(H) / (|H|^2 + 1/SNR)
                snr_linear = 10^(config.wiener_snr / 10)
                result = IFFT_2D(WIENER_FILTER(spectrum, psf_spectrum, snr_linear))

            ELSE IF config.deblur_method == RICHARDSON_LUCY:
                IF psf IS NULL: RAISE PSF_REQUIRED
                // Adaptive auto-stop (Khetkeeree 2020 modified-Tikhonov criterion):
                // run until the error e(k) rises, then return the previous estimate.
                g = result                       // вхід (luma), знаменник для noise-члена
                // Два різні floor-и навмисно: noise-член ділить на сам сигнал g (темні
                // пікселі → великий floor 1e-3, щоб не роздувати штраф), а RL-крок ділить
                // на згортку p⊗f̂ (малий floor 1e-6, як у класичному RL).
                g_safe = MAX(g, 1e-3)            // floor для noise-члена
                prev_result = COPY(result)
                prev_error = +INFINITY
                FOR i IN 1..config.rl_max_iterations:
                    estimate = CONVOLVE(result, psf.kernel)
                    ratio = g / MAX(estimate, EPSILON)
                    correction = CORRELATE(ratio, psf.kernel)
                    result = CLIP(result × correction, 0.0, 1.0)
                    IF HAS_DIVERGED(result): RAISE DEBLUR_DIVERGED
                    // e(k) = ½‖g − p⊗f̂‖² + α‖(f̂ − g)/g‖²
                    data_term  = 0.5 × SUM((g − CONVOLVE(result, psf.kernel))^2)
                    noise_term = config.rl_alpha × SUM(((result − g) / g_safe)^2)
                    error = data_term + noise_term
                    IF error > prev_error:
                        result = prev_result     // повернути мінімум помилки
                        BREAK
                    prev_error = error
                    prev_result = COPY(result)

            ELSE IF config.deblur_method == BLIND:
                (result, estimated_psf) = BLIND_DECONVOLUTION(result)
                psf = estimated_psf

            ELSE IF config.deblur_method IN {NAFNET, RESTORMER}:
                IF NOT FILE_EXISTS(config.deblur_model_path): RAISE DEBLUR_MODEL_NOT_FOUND
                model = LOAD_DEBLUR_MODEL(config.deblur_method, config.deblur_model_path, config.device)
                result = model.INFERENCE(result)

        // Етап 2: FFT enhancement (якщо задано)
        IF config.fft_enhance != NONE:
            IF config.fft_enhance == HIGH_BOOST:
                blurred = GAUSSIAN_BLUR(result, sigma=1.0)
                high_pass = result - blurred
                result = result + config.high_boost_factor × high_pass

            ELSE IF config.fft_enhance == HOMOMORPHIC:
                log_image = LOG(result + EPSILON)
                spectrum = FFT_2D(log_image)
                // Фільтр: gamma_l для низьких частот, gamma_h для високих
                filter = HOMOMORPHIC_FILTER(spectrum.shape, config.homomorphic_gamma_l, config.homomorphic_gamma_h)
                filtered = IFFT_2D(spectrum × filter)
                result = EXP(filtered) - EPSILON

            ELSE IF config.fft_enhance == BANDPASS:
                spectrum = FFT_2D(result)
                mask = BANDPASS_MASK(spectrum.shape, config.bandpass_low_cutoff, config.bandpass_high_cutoff)
                enhanced_spectrum = spectrum × (1 + mask)  // підсилення смуги
                result = IFFT_2D(enhanced_spectrum)

        result = CLIP(result, 0.0, 1.0)

        // Merge luma back with original chroma
        IF chroma IS NOT NULL:
            result = YCrCb_TO_RGB(MERGE(result, chroma))

        focus_after = MeasureFocus(result)
        elapsed = NOW() - start_time

        RETURN RestorationResult(result, config.deblur_method, config.fft_enhance,
                                 psf, focus_before, focus_after, elapsed)

## 03. Validation Rules  {#SP_DBL_03}

- RestorationConfig: `enabled == false` → весь етап пропускається
- RestorationConfig: `deblur_method == NONE AND fft_enhance == NONE AND enabled == true` → WARNING (no-op)
- Wiener/Richardson-Lucy потребують PSF; BLIND та Neural — ні
- Neural deblur (NAFNET, RESTORMER) потребують `deblur_model_path` з існуючим файлом
- PSF kernel_size має бути непарним і в діапазоні 3..51
- Legacy FFT fields ігноруються в flexible stages mode (PipelineStageFlags)

## 04. Verification Criteria  {#SP_DBL_04}

- `focus_after.score ≥ focus_before.score` — restoration має покращувати різкість (WARNING при порушенні)
- `image` на виході має ті ж розміри (H, W, C), що й на вході
- `image.dtype == float32` та значення ∈ [0.0, 1.0]
- PSF kernel нормалізований: `ABS(SUM(kernel) - 1.0) < EPSILON`
- Richardson-Lucy: ітерації мають збігатися (не diverge)
- Richardson-Lucy auto-stop: фактична кількість ітерацій ≤ `rl_max_iterations`; на монотонно-спадному `e(k)` досягається кеп без помилки; повернена оцінка відповідає мінімуму `e(k)` (попередня перед зростанням)
- Luma-chroma separation: Cr та Cb канали мають бути ідентичні вхідним

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [SP_WUS](./webcam_upscale.sp.md) as standalone stage specification |
| 2026-06-01 | v1.1 — Note: deblur/PSF params now user-configurable in UI panel [5] (conditional per method, persisted, stream hot-update) |
| 2026-06-01 | v1.2 — **Breaking:** RestorationConfig `rl_iterations` removed; replaced by `rl_max_iterations` (cap, default 50) + `rl_alpha` (auto-stop regularization weight, default 4.0). RICHARDSON_LUCY now uses Khetkeeree-2020 modified-Tikhonov auto-stop (see [C_DBL_03 §3.1.5](./deblur.concept.md#C_DBL_03)). RestoreImage RL pseudocode, DEBLUR_DIVERGED guidance, and verification criteria updated |
| 2026-06-07 | v1.3 — MeasureFocus perf (additive, non-breaking): new keyword-only `downsample_max_dim` (default None = unchanged, bit-identical to numpy-FFT reference). RestorePipeline focus-revert guard now measures on a ≤256px proxy (focus score is a relative ratio → before/after comparison preserved); radial high-freq mask cached by (H,W,threshold). Deblur 47.7→27.6ms @640×480, 215→106ms @1080p. Root cause was the double full-res MeasureFocus, not copies (measured). See [task_20260607_deblur-focus-perf](../.dev_flow/tasks/task_20260607_deblur-focus-perf.md) |
