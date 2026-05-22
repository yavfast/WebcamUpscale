# FFT Filters — Post-Upscale Frequency Domain Enhancement  {#C_FFT}

> **Code:** C_FFT
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from C_WUS)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_FFT](./fft_filter.sp.md)
> **Plan:** [fft_filter.plan.md](./fft_filter.plan.md)
>
> Пост-апскейл FFT-фільтрація для підвищення контрасту та деталізації HR-зображення у частотній області

## 1. Philosophy  {#C_FFT_01}

### 1.1. Core Principle  {#C_FFT_01_01}

FFT-обробка виконується після апскейлу (етап [7]) як окремий опціональний
етап підвищення контрасту та деталізації на HR-зображенні. Працює у частотній
області, що дозволяє точно контролювати, які просторові частоти підсилюються,
пригнічуються або нормалізуються — на відміну від просторових фільтрів, які
діють локально.

Етап працює виключно на luma-каналі (Y) для уникнення хроматичних артефактів (v1.7).
Chroma-канали (Cr, Cb) зберігаються незмінними та об'єднуються з обробленою luma
після фільтрації.

### 1.2. Design Constraints  {#C_FFT_01_02}

**Scope:**

| IS | IS NOT |
|----|--------|
| Пост-апскейл частотна фільтрація HR-зображення (етап [7]) | Оцінка PSF через FFT (сервісна функція для DeBlur [5]) |
| Підвищення контрасту та деталізації | Оцінка фокусу (Focus Measure) — сервісна функція для DeBlur [5] |
| Опціональний етап pipeline | Деконволюція або деблюр |
| Обробка luma-каналу (Y) | Обробка chroma-каналів |

**Rollback strategy:** Етап опціональний (`enabled == false` за замовчуванням).
Якщо виникає помилка — зображення повертається без змін (passthrough).
FFT-фільтрація є чисельно стабільною операцією, специфічні помилки не очікуються.

## 2. Domain Model  {#C_FFT_02}

### 2.1. Key Entities  {#C_FFT_02_01}

| Entity | Spec ref | Description |
|--------|----------|-------------|
| FFTFilterConfig | [SP_FFT_01_01](./fft_filter.sp.md#SP_FFT_01_01) | Конфігурація FFT-фільтрації: метод, параметри |
| FFTFilterResult | [SP_FFT_01_02](./fft_filter.sp.md#SP_FFT_01_02) | Результат: відфільтроване зображення, метод, час обробки |

## 3. Mechanisms  {#C_FFT_03}

### 3.1. Core Algorithm  {#C_FFT_03_01}

Три методи фільтрації:

**High-boost filtering** — підсилення частот вище порогу. Ефективно підкреслює
краї та дрібні деталі на апскейленому зображенні:
1. Обчислення low-pass (Gaussian blur) версії luma
2. Виділення high-pass компоненти: `high_pass = luma - blurred`
3. Підсилення: `luma = luma + high_boost_factor × high_pass`

**Homomorphic filtering** — нормалізація освітлення та підвищення контрасту.
Розділяє зображення на illumination (НЧ) та reflectance (ВЧ) компоненти:
1. Логарифмування: `log_image = LOG(luma + EPSILON)`
2. Перехід у частотну область: `spectrum = FFT_2D(log_image)`
3. Застосування фільтру з різними gains для НЧ (gamma_l) та ВЧ (gamma_h)
4. Зворотне перетворення: `filtered = IFFT_2D(spectrum × filter)`
5. Експоненціювання: `luma = EXP(filtered) - EPSILON`

**Band-pass filtering** — вибіркове підсилення частотного діапазону деталей.
Дозволяє точніше контролювати, які масштаби деталей підсилюються:
1. Перехід у частотну область: `spectrum = FFT_2D(luma)`
2. Створення bandpass маски за `low_cutoff` та `high_cutoff`
3. Підсилення вибраних частот: `enhanced = spectrum × (1 + mask)`
4. Зворотне перетворення: `luma = IFFT_2D(enhanced)`

Після фільтрації: `luma = CLIP(luma, 0.0, 1.0)` — обмеження діапазону.

## 4. Integration Points  {#C_FFT_04}

### 4.1. Dependencies  {#C_FFT_04_01}

| Dependency | Purpose |
|------------|---------|
| numpy.fft | FFT/IFFT перетворення |
| cv2 | Конвертація кольорових просторів (RGB ↔ YCrCb) |
| numpy | Масиви, арифметичні операції |

### 4.2. API Surface  {#C_FFT_04_02}

Єдиний контракт: [ApplyFFTFilter](./fft_filter.sp.md#SP_FFT_02_01) —
приймає HR-зображення та FFTFilterConfig, повертає FFTFilterResult.

### 4.3. Relationship to Other Stages  {#C_FFT_04_03}

```
... → [6] Upscale → [7] FFT Filter → [8] AI Correction → ...
```

- **Вхід:** HR-зображення з етапу [6] Upscale
- **Вихід:** відфільтроване HR-зображення для етапу [8] AI Correction (або фінальний результат)

**Важливе розмежування з DeBlur (C_DBL):**
- PSF estimation через FFT — сервісна функція для DeBlur [5], НЕ частина етапу [7]
- Focus Measure (оцінка фокусу) — сервісна функція для DeBlur [5], НЕ частина етапу [7]
- Частотна фільтрація [7] — самостійний пост-апскейл етап, працює на HR-зображенні
  після upscale, а не на LR-вхідних кадрах

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
