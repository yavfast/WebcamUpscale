# Sensor Noise Detection & Removal — Specification  {#SP_SND}

> **Code:** SP_SND
> **Status:** draft
> **Created:** 2026-05-22
> **Updated:** 2026-05-22
>
> **Concept:** [C_SND](./sensor_noise_detection.concept.md)
> **Depends on specs:** [SP_WUS](./webcam_upscale.sp.md) — Frame, FrameSourceConfig, CameraCapabilities, PreCorrectionConfig, PreCorrectionResult
> **Used by specs:** —
> **Plan:** [sensor_noise_detection.plan.md](./sensor_noise_detection.plan.md)
>
> Специфікація структур даних, контрактів та правил валідації для виявлення
> і видалення шуму сенсора камери. Визначає калібровочні профілі (dark frame,
> flat-field), адаптивну детекцію дефектних пікселів, часове профілювання,
> корекцію row/column banding та зберігання per-camera карт шуму.

## 01. Data Structures  {#SP_SND_01}

> Implements: [C_SND_02](./sensor_noise_detection.concept.md#C_SND_02)

### 01_01. DefectType  {#SP_SND_01_01}

Класифікація типу дефектного пікселя.

Values:
| Value | Description |
|-------|-------------|
| HOT | Піксель з аномально високим значенням (яскравіший за сусідів) |
| DEAD | Піксель з аномально низьким значенням (завжди темний / не реагує) |
| STUCK | Піксель з фіксованим значенням (нульова або дуже низька часова варіація) |
| RTS | Random Telegraph Signal — піксель, що переключається між двома дискретними рівнями |

### 01_02. NoiseCorrectionMethod  {#SP_SND_01_02}

Перелік методів корекції шуму. Кожен метод вмикається/вимикається незалежно.

Values:
| Value | Needs calibration | Per-frame cost | Description |
|-------|-------------------|----------------|-------------|
| ADAPTIVE_DEFECT | no | medium | Адаптивне виявлення hot/dead пікселів по сусідах, per-channel |
| DARK_FRAME | yes (closed lens) | low | Віднімання dark frame карти (offset FPN + hot pixels) |
| FLAT_FIELD | yes (uniform light) | low | Нормалізація per-pixel gain (gain FPN + vignetting) |
| TEMPORAL_PROFILE | no (uses runtime frames) | low (once built) | Виявлення stuck/RTS пікселів через аналіз часової варіації |
| BANDING_CORRECTION | no | low | Корекція row/column stripe noise |

### 01_03a. CameraIdSource  {#SP_SND_01_03a}

Рівень ідентифікації камери (пріоритет зменшується зверху вниз).

Values:
| Value | Description |
|-------|-------------|
| SERIAL | USB серійний номер (найвищий пріоритет, унікальний per device) |
| USB_PATH | USB Vendor:Product + Bus:Port (унікальний per USB port, не per device) |
| FINGERPRINT | Camera Name + Resolution Set (не унікальний, fallback) |
| USER_ALIAS | User-defined alias (для IP-камер або manual override) |
| EXIF | EXIF Make + Model + Serial (для batch з файлів) |
| DIRECTORY_PATH | Directory path hash (fallback для batch без EXIF) |

### 01_03. CameraIdentity  {#SP_SND_01_03}

Унікальний ідентифікатор камери для прив'язки калібровочного профілю.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| camera_id | string | yes | — | non-empty; stable hash | Стабільний ідентифікатор, обчислюється з найвищого доступного рівня |
| id_source | CameraIdSource | yes | — | — | Рівень ідентифікації |
| serial_number | string or null | no | null | — | USB серійний номер (якщо доступний) |
| vendor_id | string or null | no | null | 4 hex chars | USB Vendor ID |
| product_id | string or null | no | null | 4 hex chars | USB Product ID |
| bus_path | string or null | no | null | — | USB bus:port path |
| camera_name | string | yes | — | non-empty | Назва камери (V4L2 card або user-defined) |
| resolution | tuple[int, int] | yes | — | > 0, > 0 | Активна роздільна здатність (W, H) |

Invariants:
- `id_source == SERIAL` → `serial_number` не null, `camera_id` = hash(serial_number)
- `id_source == USB_PATH` → `vendor_id`, `product_id`, `bus_path` не null, `camera_id` = hash(vendor_id + product_id + bus_path)
- `id_source == FINGERPRINT` → `camera_id` = hash(camera_name + sorted(supported_resolutions))
- `id_source == USER_ALIAS` → `camera_id` = hash(camera_name), для IP-камер
- `id_source == EXIF` → `camera_id` = hash(EXIF Make + Model + Serial), для batch з файлів
- `id_source == DIRECTORY_PATH` → `camera_id` = hash(directory_path), fallback для batch
- `camera_id` стабільний між сесіями при тому ж фізичному пристрої на тому ж порті

### 01_04. DefectMap  {#SP_SND_01_04}

Per-channel бінарна карта дефектних пікселів.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| mask | ndarray[H, W, C] | yes | — | dtype: bool; C ∈ {1, 3} | true = дефектний піксель |
| defect_count | int | yes | — | ≥ 0 | Загальна кількість дефектних пікселів (across all channels) |
| per_channel_count | tuple[int, ...] | yes | — | len == C; кожен ≥ 0 | Кількість дефектів per channel |
| defect_types | dict[DefectType, int] | no | {} | — | Кількість дефектів per type (across channels) |
| source_method | NoiseCorrectionMethod or null | no | null | — | Метод, який виявив ці дефекти (null = merged) |
| created | string | yes | — | ISO 8601 | Час створення карти |

Invariants:
- `mask.shape == (H, W, C)` де H, W відповідають роздільній здатності камери
- `defect_count == sum(mask)` (загальна кількість true елементів)
- `sum(per_channel_count) == defect_count`
- `per_channel_count[c] == sum(mask[:, :, c])` для кожного каналу c

### 01_05. DarkFrameData  {#SP_SND_01_05}

Результат калібровки dark frame (закритий об'єктив).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| dark_frame | ndarray[H, W, C] | yes | — | float32; значення ≥ 0.0 | Per-pixel per-channel середнє N dark кадрів |
| frame_count | int | yes | — | ≥ 16 | Кількість використаних dark кадрів |
| hot_pixels | DefectMap | yes | — | — | Hot pixels виявлені з dark frame |
| mean_dark_level | float | yes | — | ≥ 0.0 | Середній рівень dark frame (для діагностики) |
| max_dark_level | float | yes | — | ≥ mean_dark_level | Максимальне значення в dark frame |
| exposure_info | string or null | no | null | — | Exposure setting камери під час калібровки (якщо відомо) |
| calibrated_at | string | yes | — | ISO 8601 | Час калібровки |

Invariants:
- `dark_frame.dtype == float32`
- `dark_frame.shape == (H, W, C)` де H, W = resolution камери, C ∈ {1, 3}
- `frame_count ≥ 16` (мінімум для статистичної значущості)
- `mean_dark_level ≤ max_dark_level`
- `hot_pixels.mask.shape == dark_frame.shape[:2] + (C,)` (ті ж розміри)

### 01_06. FlatFieldData  {#SP_SND_01_06}

Результат калібровки flat-field (рівномірне освітлення).

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| flat_field | ndarray[H, W, C] | yes | — | float32; значення > 0.0; нормалізовано: mean per channel ≈ 1.0 | Нормалізована per-pixel per-channel gain карта |
| frame_count | int | yes | — | ≥ 16 | Кількість використаних кадрів |
| gain_defects | DefectMap | yes | — | — | Пікселі з аномальною gain відхиленням |
| coefficient_of_variation | float | yes | — | ≥ 0.0 | CV flat-field (стандартне відхилення / середнє); < 0.3 = прийнятна якість |
| calibrated_at | string | yes | — | ISO 8601 | Час калібровки |

Invariants:
- `flat_field.dtype == float32`
- `flat_field` нормалізовано: для кожного каналу c, `mean(flat_field[:, :, c]) ≈ 1.0` (допуск < 0.01)
- Усі значення `flat_field > 0` (ділення на 0 неприпустиме)
- `coefficient_of_variation < 0.3` → якість калібровки прийнятна. Якщо ≥ 0.3 → warning

### 01_07. TemporalNoiseProfile  {#SP_SND_01_07}

Статистика часової варіації пікселів для виявлення stuck та RTS дефектів.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| variance_map | ndarray[H, W, C] | yes | — | float32; значення ≥ 0.0 | Per-pixel per-channel часова дисперсія |
| frame_count | int | yes | — | ≥ 8 | Кількість кадрів, використаних для обчислення |
| stuck_pixels | DefectMap | yes | — | — | Пікселі з variance < stuck_threshold |
| rts_pixels | DefectMap | yes | — | — | Пікселі з бімодальним розподілом |
| mean_variance | float | yes | — | ≥ 0.0 | Середня дисперсія (для порівняння між камерами) |
| last_updated | string | yes | — | ISO 8601 | Час останнього оновлення |

Invariants:
- `variance_map.shape == (H, W, C)`, `dtype == float32`
- `frame_count ≥ 8` (мінімум для надійної статистики)
- `stuck_pixels` та `rts_pixels` не перетинаються (один піксель — один тип)

### 01_08. CalibrationProfile  {#SP_SND_01_08}

Повний калібровочний профіль камери — контейнер для всіх карт шуму.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| camera_id | CameraIdentity | yes | — | — | Ідентифікатор камери |
| dark_frame | DarkFrameData or null | no | null | — | Dark frame калібровка (null = не виконана) |
| flat_field | FlatFieldData or null | no | null | — | Flat-field калібровка (null = не виконана) |
| temporal_profile | TemporalNoiseProfile or null | no | null | — | Часове профілювання (null = не виконано) |
| adaptive_map | DefectMap or null | no | null | — | Runtime-виявлені дефекти (збережені для повторного використання) |
| combined_defects | DefectMap or null | no | null | — | Об'єднана карта з усіх джерел (обчислюється при завантаженні) |
| created | string | yes | — | ISO 8601 | Час створення профілю |
| updated | string | yes | — | ISO 8601 | Час останнього оновлення |
| version | int | yes | 1 | ≥ 1 | Версія профілю (інкрементується при оновленні) |

Invariants:
- Всі карти (dark_frame, flat_field, temporal_profile, adaptive_map) мають ту ж роздільну здатність, що й `camera_id.resolution`
- `combined_defects` = OR(dark_frame.hot_pixels, flat_field.gain_defects, temporal_profile.stuck_pixels, temporal_profile.rts_pixels, adaptive_map) — union всіх виявлених дефектів
- `updated ≥ created`
- `version` зростає при кожному save

### 01_09. NoiseDetectionConfig  {#SP_SND_01_09}

Конфігурація етапу виявлення та корекції шуму сенсора. Вбудовується як optional field
у [SP_WUS_01_21 PreCorrectionConfig](./webcam_upscale.sp.md#SP_WUS_01_21): `noise_detection: NoiseDetectionConfig | null = null`.
Відповідно, [SP_WUS_01_22 PreCorrectionResult](./webcam_upscale.sp.md#SP_WUS_01_22) отримує
`noise_result: NoiseDetectionResult | null = null`.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| enabled | bool | yes | false | — | Чи увімкнена детекція/корекція шуму |
| adaptive_detection | bool | no | true | — | Адаптивне виявлення hot/dead пікселів per-channel |
| adaptive_window_size | int | no | 5 | odd; 3..9 | Розмір вікна для адаптивної детекції |
| hot_threshold | float | no | 5.0 | > 0.0 | Поріг MAD-deviation для hot pixel |
| dead_threshold | float | no | 5.0 | > 0.0 | Поріг MAD-deviation для dead pixel |
| dark_level | float | no | 0.05 | ∈ [0.0, 0.5] | Максимальне значення для класифікації dead pixel (нормалізоване) |
| min_mad | float | no | 0.001 | > 0.0 | Мінімальне MAD для flat region safety |
| dark_frame_subtraction | bool | no | false | — | Віднімання dark frame (потребує калібровочний профіль) |
| flat_field_correction | bool | no | false | — | Flat-field нормалізація (потребує калібровочний профіль) |
| banding_correction | bool | no | false | — | Корекція row/column stripe noise |
| min_banding_threshold | float | no | 0.002 | > 0.0 | Мінімальний offset для banding (нижче — не коригувати) |
| max_banding_correction | float | no | 0.05 | > 0.0 | Максимальна корекція banding per pixel (захист від overcorrection) |
| adaptive_detection_interval | int | no | 10 | ≥ 1 | Виконувати повну адаптивну детекцію раз на N кадрів (video stream mode) |
| save_adaptive_map | bool | no | true | — | Зберігати runtime-виявлені дефекти в профіль |
| self_healing_threshold | int | no | 5 | ≥ 1 | Кількість послідовних чистих перевірок для зняття дефекту з adaptive map |
| profile_path | string or null | no | null | Директорія має існувати, якщо задана | Шлях до директорії з калібровочними профілями. null = default data dir |

Invariants:
- `enabled == false` → весь етап пропускається, інші поля ігноруються
- `adaptive_window_size` — непарне число (забезпечує центральний піксель)
- `dark_frame_subtraction == true` → потребує CalibrationProfile з dark_frame ≠ null для поточної камери
- `flat_field_correction == true` → потребує CalibrationProfile з flat_field ≠ null для поточної камери
- `min_banding_threshold < max_banding_correction`
- Порядок застосування: dark_frame → adaptive_detection → defect_replacement → flat_field → banding

### 01_10. NoiseDetectionResult  {#SP_SND_01_10}

Результат виявлення та корекції шуму сенсора.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| image | ndarray[H, W, C] | yes | — | float32; значення ∈ [0.0, 1.0] | Скориговане зображення |
| defects_found | int | yes | — | ≥ 0 | Кількість виявлених дефектних пікселів (в цьому кадрі) |
| defects_corrected | int | yes | — | ≥ 0; ≤ defects_found | Кількість скоригованих пікселів |
| per_channel_defects | tuple[int, ...] | yes | — | len == C | Дефекти per channel |
| dark_frame_applied | bool | yes | — | — | Чи було виконано dark frame subtraction |
| flat_field_applied | bool | yes | — | — | Чи було виконано flat-field нормалізацію |
| banding_corrected | bool | yes | — | — | Чи було скориговано banding |
| row_banding_magnitude | float or null | no | null | ≥ 0.0 | Середня магнітуда виявленого row banding |
| col_banding_magnitude | float or null | no | null | ≥ 0.0 | Середня магнітуда виявленого column banding |
| processing_time_sec | float | yes | — | ≥ 0.0 | Час обробки в секундах |

Invariants:
- `image` має ті ж розміри (H, W, C), що й вхідне зображення
- `image.dtype == float32`
- `defects_corrected ≤ defects_found`
- `defects_found` = кількість унікальних позицій (y, x) де хоча б один канал дефектний
- `sum(per_channel_defects) ≥ defects_found` (піксель, дефектний у 2+ каналах, рахується в кожному per_channel, але один раз у defects_found)

### 01_11. CalibrationRequest  {#SP_SND_01_11}

Параметри запиту на калібровку.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| calibration_type | enum(DARK_FRAME, FLAT_FIELD) | yes | — | — | Тип калібровки |
| frame_count | int | no | 32 | ≥ 16; ≤ 256 | Кількість кадрів для усереднення |
| hot_threshold_dark | float | no | 0.03 | > 0.0 | Поріг для виявлення hot pixels з dark frame (нормалізований) |
| gain_threshold | float | no | 0.15 | > 0.0 | Поріг відхилення від mean для gain defects |
| camera_alias | string or null | no | null | — | User-defined alias для IP-камери (якщо задано, використовується замість URL) |

Invariants:
- `frame_count` ≥ 16 (мінімум для надійного усереднення)
- `hot_threshold_dark > 0` (поріг не може бути нульовим — інакше всі пікселі hot)

### 01_12. DefectStatistics  {#SP_SND_01_12}

Статистика дефектів для аналізу та моніторингу деградації сенсора.

Fields:
| Field | Type | Required | Default | Constraints | Description |
|-------|------|----------|---------|-------------|-------------|
| total_defects | int | yes | — | ≥ 0 | Загальна кількість дефектних пікселів |
| per_channel | dict[string, int] | yes | — | keys: "R", "G", "B" or "Y" | Дефекти per channel |
| per_type | dict[DefectType, int] | yes | — | — | Дефекти per type |
| per_source | dict[NoiseCorrectionMethod, int] | yes | — | — | Дефекти per detection method |
| defect_density | float | yes | — | ∈ [0.0, 1.0] | Частка дефектних пікселів від загальної кількості |
| adaptive_updates | int | yes | — | ≥ 0 | Кількість оновлень adaptive map |
| self_healed | int | yes | — | ≥ 0 | Кількість дефектів, знятих через self-healing |
| profile_age_hours | float or null | no | null | ≥ 0.0 | Вік калібровочного профілю (години з моменту калібровки) |

Invariants:
- `defect_density == total_defects / (H × W × C)` де H, W, C — розміри sensor
- `total_defects == sum(per_channel.values())` — підрахунок кожного каналу окремо

## 02. Contracts  {#SP_SND_02}

### 02_01. IdentifyCamera  {#SP_SND_02_01}

Purpose: Визначення унікального ідентифікатора камери для прив'язки до калібровочного профілю.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| source_config | FrameSourceConfig | yes | Валідна конфігурація джерела |
| camera_alias | string or null | no | User-defined alias для IP-камери |

Output:
| Field | Type | Description |
|-------|------|-------------|
| identity | CameraIdentity | Ідентифікатор камери з максимальним рівнем інформації |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| CAMERA_NOT_FOUND | Камера не існує або недоступна | Перевірити підключення |
| UNSUPPORTED_SOURCE | source.type не підтримується для ідентифікації | Вказати camera_alias |

Processing logic (pseudocode):

    FUNCTION IdentifyCamera(source_config, camera_alias):
        IF source_config.type == CAMERA:
            index = source_config.camera_index
            device_path = "/dev/video" + STR(index)

            // Priority 1: USB serial
            serial = READ_SYSFS(device_path + "/device/../serial")
            IF serial IS NOT NULL:
                RETURN CameraIdentity(
                    camera_id = SHA256(serial),
                    id_source = SERIAL,
                    serial_number = serial,
                    vendor_id = READ_SYSFS("idVendor"),
                    product_id = READ_SYSFS("idProduct"),
                    camera_name = READ_V4L2_NAME(device_path),
                    resolution = GET_CURRENT_RESOLUTION(device_path))

            // Priority 2: vendor:product + bus path
            vendor = READ_SYSFS("idVendor")
            product = READ_SYSFS("idProduct")
            bus = READ_SYSFS("busnum") + ":" + READ_SYSFS("devpath")
            IF vendor IS NOT NULL AND product IS NOT NULL:
                RETURN CameraIdentity(
                    camera_id = SHA256(vendor + product + bus),
                    id_source = USB_PATH,
                    vendor_id = vendor, product_id = product, bus_path = bus,
                    camera_name = READ_V4L2_NAME(device_path),
                    resolution = GET_CURRENT_RESOLUTION(device_path))

            // Priority 3: fingerprint
            name = READ_V4L2_NAME(device_path)
            resolutions = LIST_RESOLUTIONS(device_path)
            RETURN CameraIdentity(
                camera_id = SHA256(name + STR(SORT(resolutions))),
                id_source = FINGERPRINT,
                camera_name = name,
                resolution = GET_CURRENT_RESOLUTION(device_path))

        ELSE IF source_config.type == IP_CAMERA:
            IF camera_alias IS NOT NULL:
                name = camera_alias
            ELSE:
                name = EXTRACT_HOSTNAME(source_config.stream_url)
            RETURN CameraIdentity(
                camera_id = SHA256(name),
                id_source = USER_ALIAS,
                camera_name = name,
                resolution = (0, 0))  // filled after first capture

        ELSE IF source_config.type == DIRECTORY:
            RETURN CameraIdentity(
                camera_id = SHA256(source_config.directory_path),
                id_source = DIRECTORY_PATH,
                camera_name = BASENAME(source_config.directory_path),
                resolution = (0, 0))

        ELSE:
            // FILE — try EXIF
            exif = READ_EXIF(source_config.file_path)
            IF exif HAS "Make" AND "Model":
                name = exif.Make + " " + exif.Model
                serial = exif.get("SerialNumber", "")
                RETURN CameraIdentity(
                    camera_id = SHA256(name + serial),
                    id_source = EXIF,
                    camera_name = name,
                    serial_number = serial OR null,
                    resolution = (exif.width, exif.height))
            RAISE UNSUPPORTED_SOURCE

### 02_02. DetectAndCorrectNoise  {#SP_SND_02_02}

Purpose: Виявлення та корекція шуму сенсора на одному кадрі. Виконується як перший крок Pre-Corrector [2].

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| image | ndarray[H, W, C] | yes | float32; значення ∈ [0.0, 1.0]; C ∈ {1, 3} |
| config | NoiseDetectionConfig | yes | enabled == true |
| profile | CalibrationProfile or null | no | Завантажений профіль для поточної камери |
| state | AdaptiveDefectState or null | no | null | Стрім-кеш детекції ([C_PO_03_01_10]): лічильник кадрів + кешовані координати дефектів + banding-вектори (+ тайлована banding-матриця з increment-only generation, [PL_PO Phase 6d]) + noise_sigma. null (batch/one-shot) = повна детекція щовиклику |
| defer_full_frame | bool | no | false; вимагає `state`. [PL_PO Phase 6d]: на throttle-кадрах full-frame flat-divide та banding-subtract НЕ застосовуються — повертаються як DeferredNoiseOps (разом із фінальним clip стадії) для ops-бекенда викликача (GPU-резидентна зона). Refresh-кадри завжди повністю на CPU (медіани мають міряти flat-скоригований кадр) |

Output:
| Field | Type | Description |
|-------|------|-------------|
| result | NoiseDetectionResult | Скориговане зображення та статистика. При defer: `image` частково скоригований (без flat/banding); applied/corrected-прапорці описують ПОВНИЙ ланцюг (CPU-прелюдія + deferred) |
| updated_adaptive_map | DefectMap or null | Оновлена adaptive map (null якщо adaptive_detection вимкнено або не оновлювалась) |
| deferred | DeferredNoiseOps or null | [PL_PO Phase 6d] flat_field / banding_matrix / banding_generation до застосування викликачем; null коли нічого не відкладено |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| PROFILE_RESOLUTION_MISMATCH | Профіль існує, але resolution не відповідає image | Рекалібрувати профіль або вимкнути dark/flat correction |

Warnings (non-halting):
| Code | Condition | Guidance |
|------|-----------|----------|
| DARK_FRAME_MISSING | dark_frame_subtraction == true, але profile.dark_frame == null | Виконати CalibrateDarkFrame |
| FLAT_FIELD_MISSING | flat_field_correction == true, але profile.flat_field == null | Виконати CalibrateFlatField |
| HIGH_DEFECT_DENSITY | defects_found > 1% загальних пікселів | Перевірити камеру, рекалібрувати |

Processing logic (pseudocode):

    FUNCTION DetectAndCorrectNoise(image, config, profile, frame_index):
        start_time = NOW()
        result = COPY(image)
        defects_found = 0
        defects_corrected = 0
        per_channel_defects = [0] × C
        dark_applied = false
        flat_applied = false
        banding_done = false

        // Load known defect map from profile
        known_defects = null
        IF profile IS NOT NULL AND profile.combined_defects IS NOT NULL:
            IF profile.camera_id.resolution != (W, H):
                RAISE PROFILE_RESOLUTION_MISMATCH
            known_defects = COPY(profile.combined_defects.mask)

        // [a] Dark frame subtraction
        IF config.dark_frame_subtraction AND profile IS NOT NULL AND profile.dark_frame IS NOT NULL:
            result = result - profile.dark_frame.dark_frame
            result = CLIP(result, 0.0, 1.0)
            dark_applied = true

        // [b] Adaptive hot/dead pixel detection (per R, G, B)
        runtime_defects = ZEROS_BOOL(H, W, C)
        // [C_PO_03_01_10] state.frame_index веде лічильник; без state — детекція щокадру.
        // Кеш інвалідується зміною shape кадру або зовнішнім scene_change (state.invalidate()).
        run_adaptive = config.adaptive_detection AND (state IS NULL OR state.defect_coords IS NULL
                       OR config.adaptive_detection_interval <= 1
                       OR state.frame_index % config.adaptive_detection_interval == 0)

        IF config.adaptive_detection AND NOT run_adaptive:
            // Між refresh-ами: вибіркова заміна лише за кешованими координатами.
            // _median_at == значення cv2.medianBlur у цих пікселях (clamped border,
            // непарне k² → точний елемент, та сама uint8-квантизація).
            FOR c IN 0..C-1:
                (ys, xs) = state.defect_coords[c]
                result[ys, xs, c] = MEDIAN_AT(result[:, :, c], ys, xs, config.adaptive_window_size)

        IF run_adaptive:
            FOR c IN 0..C-1:
                channel = result[:, :, c]
                FOR y IN 0..H-1:
                    FOR x IN 0..W-1:
                        w = config.adaptive_window_size
                        half = w // 2
                        neighbors = channel[MAX(0,y-half):y+half+1, MAX(0,x-half):x+half+1]
                        neighbors = EXCLUDE_CENTER(neighbors)

                        // Exclude already-known defects from neighbors
                        IF known_defects IS NOT NULL:
                            neighbor_mask = known_defects[...same window..., c]
                            neighbors = neighbors[NOT neighbor_mask]

                        IF LEN(neighbors) < 3: CONTINUE

                        local_median = MEDIAN(neighbors)
                        // [C_SND_DEC_01] scale estimated in FLOAT via box mean-abs-dev,
                        // NOT a 2nd median: MEAN over the window of |x − local_median|,
                        // scaled 0.845 to approximate MAD (Gaussian: MAD≈0.845·meanAD).
                        // The old uint8 median-of-abs-dev collapsed small deviations to
                        // the min_mad floor → ~12 % over-flagging on clean frames.
                        local_mad = 0.845 * MEAN_OVER_WINDOW(ABS(channel - local_median))
                        local_mad = MAX(local_mad, config.min_mad)
                        deviation = ABS(channel[y, x] - local_median) / local_mad

                        IF deviation > config.hot_threshold:
                            runtime_defects[y, x, c] = true
                            per_channel_defects[c] += 1
                        ELSE IF deviation > config.dead_threshold AND channel[y, x] < config.dark_level:
                            runtime_defects[y, x, c] = true
                            per_channel_defects[c] += 1

        // Merge runtime + known defects
        all_defects = runtime_defects
        IF known_defects IS NOT NULL:
            all_defects = all_defects OR known_defects
        defects_found = SUM(all_defects)

        // [c] Defect pixel replacement (per channel, median of valid neighbors)
        FOR c IN 0..C-1:
            FOR each (y, x) WHERE all_defects[y, x, c] == true:
                w = config.adaptive_window_size
                half = w // 2
                neighbors = result[MAX(0,y-half):y+half+1, MAX(0,x-half):x+half+1, c]
                neighbor_mask = all_defects[...same window..., c]
                valid = neighbors[NOT neighbor_mask AND NOT is_center]

                IF LEN(valid) == 0:
                    // Expand window
                    w2 = MIN(w + 4, 9)
                    ... repeat with w2 ...
                IF LEN(valid) > 0:
                    result[y, x, c] = MEDIAN(valid)
                    defects_corrected += 1

        // [d] Flat-field normalization
        IF config.flat_field_correction AND profile IS NOT NULL AND profile.flat_field IS NOT NULL:
            result = result / profile.flat_field.flat_field
            result = CLIP(result, 0.0, 1.0)
            flat_applied = true

        // [e] Row/column banding correction
        row_mag = null
        col_mag = null
        IF config.banding_correction:
            // [C_PO_03_01_10] Зі state: повний перерахунок медіан лише раз на
            // config.banding_refresh_interval кадрів; між ними — повторне застосування
            // кешованих 1-D векторів корекції (два broadcast-віднімання на канал).
            FOR c IN 0..C-1:
                // Row banding
                row_medians = [MEDIAN(result[y, :, c]) FOR y IN 0..H-1]
                global_median = MEDIAN(row_medians)
                row_offsets = row_medians - global_median

                // Column banding
                col_medians = [MEDIAN(result[:, x, c]) FOR x IN 0..W-1]
                global_median_c = MEDIAN(col_medians)
                col_offsets = col_medians - global_median_c

                // Apply with limits
                FOR y IN 0..H-1:
                    IF ABS(row_offsets[y]) >= config.min_banding_threshold:
                        correction = CLAMP(row_offsets[y], -config.max_banding_correction, config.max_banding_correction)
                        result[y, :, c] -= correction

                FOR x IN 0..W-1:
                    IF ABS(col_offsets[x]) >= config.min_banding_threshold:
                        correction = CLAMP(col_offsets[x], -config.max_banding_correction, config.max_banding_correction)
                        result[:, x, c] -= correction

            result = CLIP(result, 0.0, 1.0)
            banding_done = true
            row_mag = MEAN(ABS(row_offsets))
            col_mag = MEAN(ABS(col_offsets))

        elapsed = NOW() - start_time

        // Update adaptive map (incremental)
        updated_map = null
        IF config.save_adaptive_map AND run_adaptive:
            updated_map = MERGE_ADAPTIVE(profile.adaptive_map, runtime_defects, config.self_healing_threshold)

        noise_result = NoiseDetectionResult(
            image=result, defects_found=defects_found,
            defects_corrected=defects_corrected,
            per_channel_defects=TUPLE(per_channel_defects),
            dark_frame_applied=dark_applied, flat_field_applied=flat_applied,
            banding_corrected=banding_done,
            row_banding_magnitude=row_mag, col_banding_magnitude=col_mag,
            processing_time_sec=elapsed)

        RETURN (noise_result, updated_map)

### 02_03. CalibrateDarkFrame  {#SP_SND_02_03}

Purpose: Захоплення та обчислення dark frame карти шуму (закритий об'єктив).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| source_config | FrameSourceConfig | yes | type ∈ {CAMERA, IP_CAMERA} |
| request | CalibrationRequest | yes | calibration_type == DARK_FRAME |

Output:
| Field | Type | Description |
|-------|------|-------------|
| dark_frame_data | DarkFrameData | Обчислена dark frame карта з hot pixels |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| CAPTURE_FAILED | Не вдалося захопити кадри | Перевірити камеру |
| INSUFFICIENT_FRAMES | Захоплено менше request.frame_count кадрів | Перевірити камеру, збільшити timeout |
| BRIGHT_DARK_FRAME | Середній рівень dark frame > 0.1 (не схоже на закритий об'єктив) | Переконатися, що об'єктив закритий |

Processing logic (pseudocode):

    FUNCTION CalibrateDarkFrame(source_config, request):
        frames = CaptureFrames(source_config WITH max_frames=request.frame_count)
        IF LEN(frames) < request.frame_count: RAISE INSUFFICIENT_FRAMES

        // Convert all frames to float32
        float_frames = [TO_FLOAT32(f.pixels) FOR f IN frames]

        // Per-pixel per-channel mean
        dark_frame = MEAN(STACK(float_frames), axis=0)

        // Sanity check
        mean_level = MEAN(dark_frame)
        IF mean_level > 0.1: RAISE BRIGHT_DARK_FRAME

        // Detect hot pixels from dark frame
        hot_mask = ZEROS_BOOL(H, W, C)
        FOR c IN 0..C-1:
            hot_mask[:, :, c] = dark_frame[:, :, c] > request.hot_threshold_dark

        hot_count = SUM(hot_mask)
        per_ch = [SUM(hot_mask[:, :, c]) FOR c IN 0..C-1]

        RETURN DarkFrameData(
            dark_frame=dark_frame,
            frame_count=LEN(frames),
            hot_pixels=DefectMap(mask=hot_mask, defect_count=hot_count,
                per_channel_count=TUPLE(per_ch),
                defect_types={HOT: hot_count},
                source_method=DARK_FRAME,
                created=NOW_ISO()),
            mean_dark_level=mean_level,
            max_dark_level=MAX(dark_frame),
            calibrated_at=NOW_ISO())

### 02_04. CalibrateFlatField  {#SP_SND_02_04}

Purpose: Захоплення та обчислення flat-field карти (рівномірне освітлення).

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| source_config | FrameSourceConfig | yes | type ∈ {CAMERA, IP_CAMERA} |
| request | CalibrationRequest | yes | calibration_type == FLAT_FIELD |

Output:
| Field | Type | Description |
|-------|------|-------------|
| flat_field_data | FlatFieldData | Нормалізована gain карта з gain defects |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| CAPTURE_FAILED | Не вдалося захопити кадри | Перевірити камеру |
| INSUFFICIENT_FRAMES | Менше request.frame_count кадрів | Перевірити камеру |
| DARK_FLAT_FIELD | Середній рівень < 0.2 (занадто темне) | Збільшити освітлення |

Warnings (non-halting):
| Code | Condition | Guidance |
|------|-----------|----------|
| UNEVEN_ILLUMINATION | coefficient_of_variation ≥ 0.3 | Забезпечити рівномірне освітлення, рекалібрувати |

Processing logic (pseudocode):

    FUNCTION CalibrateFlatField(source_config, request):
        frames = CaptureFrames(source_config WITH max_frames=request.frame_count)
        IF LEN(frames) < request.frame_count: RAISE INSUFFICIENT_FRAMES

        float_frames = [TO_FLOAT32(f.pixels) FOR f IN frames]
        flat_raw = MEAN(STACK(float_frames), axis=0)

        IF MEAN(flat_raw) < 0.2: RAISE DARK_FLAT_FIELD

        // Normalize per channel to mean = 1.0
        flat_norm = COPY(flat_raw)
        FOR c IN 0..C-1:
            ch_mean = MEAN(flat_raw[:, :, c])
            IF ch_mean < 1e-6: ch_mean = 1e-6
            flat_norm[:, :, c] = flat_raw[:, :, c] / ch_mean

        // Replace zeros to prevent division by zero
        flat_norm = MAXIMUM(flat_norm, 1e-6)

        // Coefficient of variation
        cv = STD(flat_norm) / MEAN(flat_norm)
        IF cv >= 0.3: LOG_WARNING("UNEVEN_ILLUMINATION")

        // Detect gain defects
        gain_mask = ZEROS_BOOL(H, W, C)
        FOR c IN 0..C-1:
            gain_mask[:, :, c] = ABS(flat_norm[:, :, c] - 1.0) > request.gain_threshold

        gain_count = SUM(gain_mask)
        per_ch = [SUM(gain_mask[:, :, c]) FOR c IN 0..C-1]

        RETURN FlatFieldData(
            flat_field=flat_norm,
            frame_count=LEN(frames),
            gain_defects=DefectMap(mask=gain_mask, defect_count=gain_count,
                per_channel_count=TUPLE(per_ch),
                source_method=FLAT_FIELD,
                created=NOW_ISO()),
            coefficient_of_variation=cv,
            calibrated_at=NOW_ISO())

### 02_05. UpdateTemporalProfile  {#SP_SND_02_05}

Purpose: Інкрементальне оновлення часового профілю шуму на основі нових статичних кадрів.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| frames | list[Frame] | yes | ≥ 8 кадрів; всі ті ж розміри |
| static_masks | list[ndarray[H, W] or null] or null | no | Маски з Motion Analyzer (null = всі пікселі статичні) |
| existing_profile | TemporalNoiseProfile or null | no | Існуючий профіль для інкрементального оновлення |
| stuck_threshold | float | no | 1e-5 | > 0.0; поріг для stuck pixel |

Output:
| Field | Type | Description |
|-------|------|-------------|
| temporal_profile | TemporalNoiseProfile | Оновлений часовий профіль |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| INSUFFICIENT_FRAMES | Менше 8 кадрів | Накопичити більше статичних кадрів |

Processing logic (pseudocode):

    FUNCTION UpdateTemporalProfile(frames, static_masks, existing, stuck_threshold):
        IF LEN(frames) < 8: RAISE INSUFFICIENT_FRAMES

        float_frames = [TO_FLOAT32(f.pixels) FOR f IN frames]
        stacked = STACK(float_frames)  // shape: (N, H, W, C)

        // Apply static masks: variance only for consistently static pixels
        IF static_masks IS NOT NULL:
            combined_static = AND_ALL(static_masks)  // pixel static in ALL frames
            FOR each non-static pixel (y, x):
                stacked[:, y, x, :] = NaN  // exclude from variance

        variance_map = NANVAR(stacked, axis=0)  // (H, W, C), ignoring NaN

        // Merge with existing profile (weighted by frame count)
        IF existing IS NOT NULL:
            total_n = existing.frame_count + LEN(frames)
            variance_map = (existing.variance_map × existing.frame_count + variance_map × LEN(frames)) / total_n
            frame_count = total_n
        ELSE:
            frame_count = LEN(frames)

        // Detect stuck pixels
        stuck_mask = variance_map < stuck_threshold
        // Exclude NaN pixels
        stuck_mask = stuck_mask AND NOT ISNAN(variance_map)

        // Detect RTS pixels (bimodal test)
        rts_mask = ZEROS_BOOL(H, W, C)
        FOR c IN 0..C-1:
            FOR each pixel (y, x) WHERE NOT stuck_mask[y, x, c]:
                values = stacked[:, y, x, c]
                values = values[NOT ISNAN(values)]
                IF LEN(values) < 8: CONTINUE
                IF IS_BIMODAL(values):  // Hartigan's dip test or simple 2-cluster gap
                    rts_mask[y, x, c] = true

        RETURN TemporalNoiseProfile(
            variance_map=variance_map,
            frame_count=frame_count,
            stuck_pixels=DefectMap(mask=stuck_mask, ...),
            rts_pixels=DefectMap(mask=rts_mask, ...),
            mean_variance=NANMEAN(variance_map),
            last_updated=NOW_ISO())

### 02_06. LoadProfile  {#SP_SND_02_06}

Purpose: Завантаження калібровочного профілю камери з файлової системи.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| camera_id | string | yes | non-empty |
| profile_path | string or null | no | null = default data dir |

Output:
| Field | Type | Description |
|-------|------|-------------|
| profile | CalibrationProfile or null | Профіль або null якщо не знайдено |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| PROFILE_CORRUPTED | Файл профілю пошкоджений (невалідний JSON, невалідні .npy) | Видалити та рекалібрувати |

Processing logic (pseudocode):

    FUNCTION LoadProfile(camera_id, profile_path):
        dir = RESOLVE_PROFILE_DIR(profile_path, camera_id)
        IF NOT EXISTS(dir): RETURN null

        metadata = READ_JSON(dir + "/profile.json")
        IF metadata IS INVALID: RAISE PROFILE_CORRUPTED

        profile = CalibrationProfile(camera_id=PARSE(metadata))
        IF EXISTS(dir + "/dark_frame.npy"):
            profile.dark_frame = LOAD_DARK_FRAME(dir)
        IF EXISTS(dir + "/flat_field.npy"):
            profile.flat_field = LOAD_FLAT_FIELD(dir)
        IF EXISTS(dir + "/temporal_profile.npy"):
            profile.temporal_profile = LOAD_TEMPORAL(dir)
        IF EXISTS(dir + "/adaptive_map.npy"):
            profile.adaptive_map = LOAD_DEFECT_MAP(dir + "/adaptive_map.npy")

        // Rebuild combined defects
        profile.combined_defects = UNION_DEFECT_MAPS(
            profile.dark_frame?.hot_pixels,
            profile.flat_field?.gain_defects,
            profile.temporal_profile?.stuck_pixels,
            profile.temporal_profile?.rts_pixels,
            profile.adaptive_map)

        RETURN profile

### 02_07. SaveProfile  {#SP_SND_02_07}

Purpose: Збереження калібровочного профілю камери на файлову систему.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| profile | CalibrationProfile | yes | — |
| profile_path | string or null | no | null = default data dir |

Output:
| Field | Type | Description |
|-------|------|-------------|
| saved_path | string | Повний шлях до збереженої директорії |

Errors:
| Code | Condition | Guidance |
|------|-----------|----------|
| WRITE_FAILED | Помилка запису (дозволи, disk space) | Перевірити дозволи та вільне місце |

Processing logic (pseudocode):

    FUNCTION SaveProfile(profile, profile_path):
        dir = RESOLVE_PROFILE_DIR(profile_path, profile.camera_id.camera_id)
        ENSURE_DIR(dir)

        // Save metadata
        metadata = BUILD_METADATA_JSON(profile)
        WRITE_JSON(dir + "/profile.json", metadata)

        // Save maps
        IF profile.dark_frame IS NOT NULL:
            SAVE_NPY(dir + "/dark_frame.npy", profile.dark_frame.dark_frame)
        IF profile.flat_field IS NOT NULL:
            SAVE_NPY(dir + "/flat_field.npy", profile.flat_field.flat_field)
        IF profile.temporal_profile IS NOT NULL:
            SAVE_NPY(dir + "/temporal_profile.npy", profile.temporal_profile.variance_map)
        IF profile.adaptive_map IS NOT NULL:
            SAVE_NPY(dir + "/adaptive_map.npy", profile.adaptive_map.mask)
        IF profile.combined_defects IS NOT NULL:
            SAVE_NPY(dir + "/defect_map.npy", profile.combined_defects.mask)

        // Save dcraw-compatible defect list
        EXPORT_BADPIXELS(dir + "/defect_list.badpixels", profile.combined_defects)

        // Update index
        UPDATE_INDEX(PARENT(dir) + "/index.json", profile.camera_id)

        profile.updated = NOW_ISO()
        profile.version += 1

        RETURN dir

### 02_08. ListProfiles  {#SP_SND_02_08}

Purpose: Список збережених калібровочних профілів.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| profile_path | string or null | no | null = default data dir |

Output:
| Field | Type | Description |
|-------|------|-------------|
| profiles | list[dict] | Список {camera_id, camera_name, created, updated, has_dark, has_flat, has_temporal, has_adaptive, defect_count} |

Errors: (none)

Processing logic (pseudocode):

    FUNCTION ListProfiles(profile_path):
        dir = RESOLVE_PROFILES_ROOT(profile_path)
        IF NOT EXISTS(dir): RETURN []

        index = READ_JSON(dir + "/index.json")
        result = []
        FOR entry IN index:
            metadata = READ_JSON(dir + "/" + entry.camera_id + "/profile.json")
            result.APPEND(SUMMARIZE(metadata))
        RETURN result

### 02_09. DeleteProfile  {#SP_SND_02_09}

Purpose: Видалення калібровочного профілю камери.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| camera_id | string | yes | non-empty |
| profile_path | string or null | no | null = default data dir |

Output:
| Field | Type | Description |
|-------|------|-------------|
| deleted | bool | true якщо профіль існував і був видалений |

Errors: (none — якщо профіль не знайдено, повертає deleted=false)

### 02_10. ExportDefectList  {#SP_SND_02_10}

Purpose: Експорт defect map у .badpixels формат (dcraw-compatible) або у текстовий звіт.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| defect_map | DefectMap | yes | — |
| format | enum(BADPIXELS, CSV) | no | BADPIXELS | Формат виводу |

Output:
| Field | Type | Description |
|-------|------|-------------|
| content | string | Вміст файлу у запитаному форматі |

Errors: (none)

Processing logic (pseudocode):

    FUNCTION ExportDefectList(defect_map, format):
        IF format == BADPIXELS:
            lines = []
            FOR c IN 0..C-1:
                FOR each (y, x) WHERE defect_map.mask[y, x, c]:
                    lines.APPEND(STR(x) + " " + STR(y))
            RETURN JOIN(UNIQUE(lines), "\n")
        ELSE IF format == CSV:
            lines = ["x,y,channel,type"]
            FOR c IN 0..C-1:
                ch_name = ["R", "G", "B"][c] IF C == 3 ELSE "Y"
                FOR each (y, x) WHERE defect_map.mask[y, x, c]:
                    lines.APPEND(STR(x) + "," + STR(y) + "," + ch_name + ",defect")
            RETURN JOIN(lines, "\n")

### 02_11. GetDefectStatistics  {#SP_SND_02_11}

Purpose: Отримання статистики дефектів для аналізу та моніторингу.

Input:
| Parameter | Type | Required | Constraints |
|-----------|------|----------|-------------|
| profile | CalibrationProfile | yes | — |

Output:
| Field | Type | Description |
|-------|------|-------------|
| statistics | DefectStatistics | Повна статистика дефектів |

Errors: (none)

## 03. Validation Rules  {#SP_SND_03}

### 03_01. Input Validation  {#SP_SND_03_01}

- Image для DetectAndCorrectNoise: dtype == float32, значення ∈ [0.0, 1.0], C ∈ {1, 3}
- CalibrationProfile resolution має відповідати image resolution
- NoiseDetectionConfig: `adaptive_window_size` непарне, 3..9
- CalibrationRequest: `frame_count` ≥ 16 і ≤ 256
- Profile path: якщо задано, директорія має існувати (або створюється при SaveProfile)

### 03_02. Configuration Validation  {#SP_SND_03_02}

| Rule | Scope | Severity |
|------|-------|----------|
| enabled == false → все ігнорується | NoiseDetectionConfig | must |
| adaptive_window_size — непарне, 3..9 | NoiseDetectionConfig | must |
| hot_threshold > 0 AND dead_threshold > 0 | NoiseDetectionConfig | must |
| dark_level ∈ [0.0, 0.5] | NoiseDetectionConfig | must |
| min_banding_threshold < max_banding_correction | NoiseDetectionConfig | must |
| dark_frame_subtraction → profile має dark_frame | runtime check | should (warning if missing) |
| flat_field_correction → profile має flat_field | runtime check | should (warning if missing) |
| frame_count ≥ 16 для калібровки | CalibrationRequest | must |
| hot_threshold_dark > 0 AND gain_threshold > 0 | CalibrationRequest | must |
| self_healing_threshold ≥ 1 | NoiseDetectionConfig | must |

## 04. State Transitions  {#SP_SND_04}

### 04_01. CalibrationProfile Lifecycle  {#SP_SND_04_01}

State diagram:

    [ABSENT] --IdentifyCamera()--> [IDENTIFIED]
    [IDENTIFIED] --CalibrateDarkFrame()--> [PARTIAL]
    [IDENTIFIED] --CalibrateFlatField()--> [PARTIAL]
    [PARTIAL] --CalibrateFlatField() or CalibrateDarkFrame()--> [CALIBRATED]
    [PARTIAL | CALIBRATED] --UpdateTemporalProfile()--> [CALIBRATED]
    [CALIBRATED] --runtime adaptive detection--> [CALIBRATED] (adaptive_map updated)
    [PARTIAL | CALIBRATED] --DeleteProfile()--> [ABSENT]

Transition rules:
| From | To | Condition | Side effects |
|------|----|-----------|-------------|
| ABSENT | IDENTIFIED | IdentifyCamera() returns CameraIdentity | CameraIdentity stored in memory |
| IDENTIFIED | PARTIAL | First calibration (dark OR flat) saved | Profile created on disk |
| PARTIAL | CALIBRATED | Both dark AND flat calibrations present | combined_defects rebuilt |
| CALIBRATED | CALIBRATED | UpdateTemporalProfile() or adaptive detection | Profile updated on disk |
| any | ABSENT | DeleteProfile() | Profile directory removed |

### 04_02. Adaptive Map Lifecycle  {#SP_SND_04_02}

State diagram:

    [EMPTY] --first adaptive detection--> [ACTIVE]
    [ACTIVE] --new defects detected--> [ACTIVE] (defects added)
    [ACTIVE] --self-healing check passes K times--> [ACTIVE] (defect removed)
    [ACTIVE] --SaveProfile()--> [PERSISTED]
    [PERSISTED] --LoadProfile()--> [ACTIVE]

## 05. Verification Criteria  {#SP_SND_05}

### 05_01. Functional Expectations  {#SP_SND_05_01}

| Contract | Scenario | Input | Expected outcome |
|----------|----------|-------|------------------|
| IdentifyCamera | Local camera with serial | USB camera з серійним номером | id_source = SERIAL, serial_number != null |
| IdentifyCamera | Local camera without serial | USB camera без серійного номера | id_source ∈ {USB_PATH, FINGERPRINT} |
| IdentifyCamera | IP camera with alias | IP camera + camera_alias | id_source = USER_ALIAS, camera_name = alias |
| IdentifyCamera | Directory source | directory path | id_source = DIRECTORY_PATH |
| CalibrateDarkFrame | Normal dark | 32 кадри, lens cap on | dark_frame з mean_dark_level < 0.05, hot_pixels detected |
| CalibrateDarkFrame | Bright input | Lens cap not closed | BRIGHT_DARK_FRAME error |
| CalibrateDarkFrame | Few frames | 10 frames | INSUFFICIENT_FRAMES error |
| CalibrateFlatField | Uniform light | 32 кадри, рівномірне біле | flat_field normalized, cv < 0.3 |
| CalibrateFlatField | Uneven light | Нерівномірне освітлення | UNEVEN_ILLUMINATION warning, cv ≥ 0.3 |
| CalibrateFlatField | Dark input | Надто темне | DARK_FLAT_FIELD error |
| DetectAndCorrectNoise | Synthetic hot pixels | Кадр з 10 штучними hot pixels | defects_found ≥ 10, corrected pixels = neighbor median |
| DetectAndCorrectNoise | Clean image | Зображення без дефектів | defects_found = 0, image unchanged |
| DetectAndCorrectNoise | With dark frame | Кадр + dark frame profile | dark_frame_applied = true, reduced offset |
| DetectAndCorrectNoise | With flat field | Кадр + flat-field profile | flat_field_applied = true, normalized gain |
| DetectAndCorrectNoise | Banding | Кадр з горизонтальними смугами | banding_corrected = true, row_banding_magnitude > 0 |
| DetectAndCorrectNoise | Profile resolution mismatch | Profile 640×480, image 1280×720 | PROFILE_RESOLUTION_MISMATCH error |
| DetectAndCorrectNoise | Per-channel detection | Hot pixel тільки в R-каналі | per_channel_defects[R] > 0, per_channel_defects[G] = 0, per_channel_defects[B] = 0 |
| UpdateTemporalProfile | Stuck pixels | 16 frames, pixel (10,10) constant | stuck_pixels at (10,10) |
| UpdateTemporalProfile | RTS pixel | 16 frames, pixel toggles 0.2↔0.8 | rts_pixels at that pixel |
| UpdateTemporalProfile | Few frames | 4 frames | INSUFFICIENT_FRAMES error |
| SaveProfile + LoadProfile | Round-trip | Save full profile, load by camera_id | All fields restored |
| ExportDefectList | BADPIXELS format | Map with 5 defects | 5-line text, "x y" format |
| DeleteProfile | Existing profile | Valid camera_id | deleted = true |
| DeleteProfile | Non-existent | Unknown camera_id | deleted = false |

### 05_02. Invariant Checks  {#SP_SND_05_02}

| Invariant | Verification method |
|-----------|-------------------|
| DetectAndCorrectNoise output dimensions match input | Compare shapes before and after |
| defects_corrected ≤ defects_found | Assert in every result |
| Flat-field values > 0 (no division by zero) | Check min(flat_field) > 0 after calibration |
| Dark frame mean < 0.1 | Verified during calibration |
| Adaptive map self-healing | After K clean passes, previously marked defect removed from map |
| combined_defects = union of all sources | Rebuild and compare after LoadProfile |
| Per-channel counts sum matches total | Arithmetic check on every DefectMap |

### 05_03. Integration Scenarios  {#SP_SND_05_03}

| Scenario | Preconditions | Steps | Expected result |
|----------|--------------|-------|-----------------|
| Full pipeline with noise correction | Camera calibrated (dark + flat) | 1. IdentifyCamera 2. LoadProfile 3. DetectAndCorrectNoise 4. PreCorrectImage (WB, gamma) | Cleaner input to WB/gamma, fewer false detections in MotionAnalyzer |
| Calibration → save → reload | Camera available | 1. CalibrateDarkFrame 2. CalibrateFlatField 3. SaveProfile 4. LoadProfile | All calibration data preserved |
| Adaptive map accumulation | Video stream, 100 frames | 1. Run DetectAndCorrectNoise 100× 2. Check adaptive_map grows 3. SaveProfile | Adaptive map persisted, defect count stabilizes |
| Temporal profiling from pipeline | Static scene, motion_analysis on | 1. Accumulate 16 static frames 2. UpdateTemporalProfile with motion masks | stuck/RTS pixels detected, excluded from temporal analysis where motion |

### 05_04. Edge Cases and Boundaries  {#SP_SND_05_04}

| Case | Input | Expected behavior |
|------|-------|-------------------|
| All methods disabled | NoiseDetectionConfig(enabled=true, all methods false) | Bypass — image unchanged, 0 defects |
| Grayscale image (C=1) | Single-channel image | Per-channel = 1 channel, detection works |
| Defect cluster 5×5 | 25 adjacent hot pixels | Expanded window to 9×9 for replacement, or mark as damaged region |
| Zero-variance region (flat color) | Patch of identical pixels | min_mad prevents division by zero, no false positives |
| Resolution change after calibration | Profile for 640×480, frame 1280×720 | PROFILE_RESOLUTION_MISMATCH, graceful skip |
| Empty profile (no calibrations) | Only CameraIdentity, no maps | adaptive_detection still works, dark/flat skipped with warning |
| Very old profile (>30 days) | profile_age_hours > 720 | GetDefectStatistics reports age, UI can recommend recalibration |

## 06. Reversibility  {#SP_SND_06}

### 06_01. Rollback Strategy  {#SP_SND_06_01}

| Aspect | Rollback approach |
|--------|-------------------|
| Data/state changes | Калібровочні профілі зберігаються в окремій директорії. Видалення директорії — повний rollback. Вхідні кадри не модифікуються |
| Artifacts | `{data_dir}/noise_profiles/` — єдиний persistent артефакт. Видалити = rollback |
| Dependent modules | Інтегрується в PreCorrectImage [SP_WUS_02_13] як перший крок. Вимкнення NoiseDetectionConfig.enabled = false повертає PreCorrectImage до оригінальної поведінки |
| External contracts | Нові контракти (IdentifyCamera, Calibrate*, etc.) — внутрішній API. Зовнішніх споживачів немає |
| Code changes | Розширення PreCorrectionConfig/Result та PipelineConfig. При rollback — видалити noise_detection поле, код повертається до WB → Exposure → Gamma → Levels |

Повний rollback = видалити noise_profiles директорію + вимкнути `noise_detection.enabled`.

## Changelog

| Date | Change |
|------|--------|
| 2026-06-10 | [PL_PO Phase 6d] SP_SND_02_02 розширено: параметр `defer_full_frame` + вихід `DeferredNoiseOps` (flat_field, тайлована banding_matrix, increment-only banding_generation) — на throttle-кадрах full-frame flat/banding застосовує ops-бекенд викликача (GPU-резидентна зона); refresh-кадри незмінно повністю на CPU. AdaptiveDefectState + `banding_matrix`/`banding_generation` (generation не скидається invalidate() — захист від stale-аліасингу кешованого UMat). Дефолтна поведінка (defer_full_frame=false) біт-незмінна |
| 2026-05-22 | Initial version — 12 data structures, 11 contracts, per-camera calibration, 5 noise correction methods, .badpixels export |
| 2026-05-22 | v1.1 — Review fixes: CameraIdSource promoted to standalone enum (SP_SND_01_03a). NoiseDetectionResult counting semantics clarified (defects_found = unique positions, per_channel_defects counts per channel independently). Extension of SP_WUS PreCorrectionConfig/Result formally documented |
| 2026-05-23 | Implementation alignment — code restored to SP_SND_02_02 (MAD-relative adaptive detection via cv2.medianBlur on |x − med|; vectorized hot+dead per channel). Row/column banding correction and flat-field normalization wired into `detect_and_correct_noise` and `pre_correct_image(flat_field=...)`. Helper `get_calibration_arrays()` returns `(dark, mask, flat)` for pipeline/streaming. No spec changes — clarification only |
| 2026-06-10 | [C_PO_03_01_10] Stream throttle realized — `adaptive_detection_interval` (specified 2026-05-22, до цього не споживався кодом) нарешті виконується: новий `AdaptiveDefectState` (frame_index → замінив параметр frame_index у контракті; кешовані координати дефектів, banding-вектори, noise_sigma), вибіркова заміна `_median_at` (біт-у-біт із medianBlur у дефектних пікселях; на статичному кадрі вихід ідентичний повній детекції), новий config-поле `banding_refresh_interval` (default 1 = поточна поведінка), known-defect replacement [b] тепер теж вибірковий (без повнокадрового medianBlur — і в batch). NoiseDetectionResult.noise_sigma (середній local_mad) експортується для StreamSceneState [C_PO_03_01_11]. Виміряно: detection+banding 32.7→8.0 мс @640×480 (int=10). Тести: tests/test_param_reuse.py |
| 2026-06-03 | SP_SND_02_02 scale estimator updated ([C_SND_DEC_01]): `local_mad` now float box mean-abs-dev (0.845·meanAD) instead of uint8 median-of-abs-dev — the latter over-flagged clean frames (~12-14 %, real-frame 14.4 %→0.18 %). `local_median` unchanged. Pseudocode updated; behaviour-changing (research project, no bit-exact constraint) |
