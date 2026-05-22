# Відновлення зображення — DeBlur (Deconvolution)  {#C_DBL}

> **Code:** C_DBL
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from C_WUS)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** high
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_DBL](./deblur.sp.md)
> **Plan:** [deblur.plan.md](./deblur.plan.md)
>
> Етап [5] піпелайну: деконволюція та відновлення різкості зображення
> після часового накопичення. Оцінка PSF оптичної системи та застосування
> класичних і нейромережевих методів деблюрингу.

## 1. Philosophy  {#C_DBL_01}

### 1.1. Core Principle  {#C_DBL_01_01}

Дешеві камери часто мають неідеальну оптику: невірний фокус, хроматичні аберації,
дифракційне розмиття. Навіть при статичній сцені кадр вже деградований оптичним blur.
Деконволюція дозволяє частково відновити різкість, якщо відомо або оцінено
Point Spread Function (PSF) оптичної системи.

DeBlur найефективніший після часового накопичення — на зображенні
зі зменшеним шумом, бо деконволюція посилює високочастотні компоненти
(включаючи шум). Тому в піпелайні етап [5] стоїть після Temporal Accumulation [4].

### 1.2. Design Constraints  {#C_DBL_01_02}

**Scope IS:**
- Оцінка PSF оптичної системи камери (Gaussian, Disk, FFT-auto, Blind)
- Класична деконволюція (Wiener filter, Richardson-Lucy)
- Neural deblur (NAFNet, Restormer)
- Оцінка різкості через частотний аналіз (Focus Measure)
- Luma-chroma separation для уникнення хроматичних артефактів

**Scope IS NOT:**
- FFT-фільтрація (High-boost, Homomorphic, Bandpass) — це окремий етап [7] (C_FFT) у flexible stages mode
- Motion deblur для рухомих об'єктів — проєкт працює зі статичними сценами
- Просторовий апскейл — це окремий етап [6] (C_SUP)

**Legacy FFT fields:** RestorationConfig містить поля FFT-фільтрації (`fft_enhance`,
`high_boost_factor`, `homomorphic_gamma_*`, `bandpass_*`) для зворотної сумісності
з legacy PipelineMode. При використанні flexible stages (PipelineStageFlags) FFT-фільтрація
налаштовується через окремий FFTFilterConfig (SP_WUS_01_23), а `fft_enhance` в
RestorationConfig ігнорується. RunPipeline ніколи не застосовує обидва одночасно:
legacy mode використовує RestoreImage з FFT, flexible mode використовує ApplyFFTFilter.

**Rollback strategy:** Якщо деконволюція погіршує якість (focus_after < focus_before),
етап генерує WARNING у лозі, але не зупиняє піпелайн. Оригінальне зображення
можна відновити через bypass (enabled = false).

## 2. Domain Model  {#C_DBL_02}

### 2.1. Key Entities  {#C_DBL_02_01}

| Entity | Spec Reference | Description |
|--------|---------------|-------------|
| RestorationConfig | [SP_DBL_01_01](./deblur.sp.md#SP_DBL_01_01) | Конфігурація етапу відновлення (DeBlur + legacy FFT) |
| FocusMeasure | [SP_DBL_01_02](./deblur.sp.md#SP_DBL_01_02) | Результат оцінки різкості через частотний аналіз |
| PSFEstimate | [SP_DBL_01_03](./deblur.sp.md#SP_DBL_01_03) | Оцінка Point Spread Function оптичної системи |
| RestorationResult | [SP_DBL_01_04](./deblur.sp.md#SP_DBL_01_04) | Результат етапу відновлення зображення |

## 3. Mechanisms  {#C_DBL_03}

### 3.1. Core Algorithm  {#C_DBL_03_01}

Етап відновлення складається з трьох підзадач:

**3.1.1. Оцінка різкості (Focus Measure)**

Аналіз частотного спектру зображення через FFT для визначення відносної різкості.
Обчислюється відношення енергії високочастотних компонент до загальної спектральної
енергії. Використовується до та після деконволюції для контролю якості.

**3.1.2. Оцінка PSF (Point Spread Function)**

Методи оцінки PSF:
- **GAUSSIAN** — параметричне ядро Гауса із заданим sigma. Для випадків
  рівномірного оптичного blur.
- **DISK** — ядро у формі диску із заданим радіусом. Для дефокусного blur.
- **FFT_AUTO** — автоматичний аналіз спаду амплітуди в частотній області.
  Gaussian blur дає спектр, що спадає як Gaussian; disk blur дає характерні
  нулі (Airy pattern). Метод визначає тип blur та оцінює радіус.
- **BLIND** — одночасна оцінка PSF та відновлення зображення. Не потребує
  апріорної PSF, але обчислювально дорожчий.

**3.1.3. Методи деконволюції**

| Method | Approach | Pros | Cons |
|--------|----------|------|------|
| **Wiener Filter** | Класичний підхід у частотній області. `H_conj / (\|H\|^2 + 1/SNR)` | Ефективний при відомій PSF | Чутливий до шуму, потребує оцінку SNR |
| **Richardson-Lucy** | Ітеративний метод на основі Байєсівського підходу | Добре працює з Пуасонівським шумом | Потребує PSF та кількість ітерацій |
| **Blind Deconvolution** | Одночасна оцінка PSF та відновлення | Не потребує апріорної PSF | Обчислювально дорожчий, менш стабільний |
| **Neural Deblur** | NAFNet, Restormer — pretrained нейромережі | Не потребують явної PSF, навчені на парах blur/sharp | Потребують GPU для швидкої роботи |

**3.1.4. Luma-Chroma Separation (v1.7)**

Деконволюція виконується виключно на каналі яскравості (Y) в просторі YCrCb.
Хроматичні канали (Cr, Cb) залишаються незмінними та об'єднуються з відновленим
Y назад у RGB. Це усуває хроматичні артефакти (кольоровий fringing), які
виникають при поканальній RGB деконволюції через різний характер blur у кожному каналі.

Аналогічний підхід застосовується для shader-compatible upscalers
(FSR_COMPAT, FSRCNNX_COMPAT, VSR_COMPAT) — detail boost виконується лише
по luma каналу.

**Потік обробки:**

    RGB → YCrCb → [DeBlur на Y] → merge(Y', Cr, Cb) → RGB

## 4. Integration Points  {#C_DBL_04}

### 4.1. Dependencies  {#C_DBL_04_01}

- **Вхід:** Зображення після часового накопичення (етап [4]) або після pre-correction (етап [2])
- **numpy.fft** — FFT для Wiener filter, focus measure, PSF estimation
- **scipy.signal** — Wiener filter implementation
- **skimage.restoration** — Richardson-Lucy, unsupervised Wiener (blind)
- **PyTorch** — для NAFNet, Restormer inference

### 4.2. API Surface  {#C_DBL_04_02}

Три контракти:
- `MeasureFocus(image) → FocusMeasure` — оцінка різкості
- `EstimatePSF(image, method, params) → PSFEstimate` — оцінка PSF
- `RestoreImage(image, config, psf) → RestorationResult` — повний етап відновлення

### 4.3. Relationship to Other Stages  {#C_DBL_04_03}

| Stage | Relationship |
|-------|-------------|
| [4] Temporal Accumulation | Попередній етап — подає зображення зі зменшеним шумом |
| [6] Spatial Upscale | Наступний етап — отримує відновлене зображення |
| [7] FFT Filter | PSF estimation та focus measure — сервісні функції для DeBlur; FFT-фільтрація — окремий пост-апскейл етап |
| [8] AI Correction | Може додатково покращити результат після DeBlur |

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
