# Відновлення зображення — DeBlur (Deconvolution)  {#C_DBL}

> **Code:** C_DBL
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-06-01 (v1.1 — adaptive auto-stop Richardson-Lucy)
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
| **Richardson-Lucy** | Ітеративний метод на основі Байєсівського підходу | Добре працює з Пуасонівським шумом; кількість ітерацій визначається автоматично (див. 3.1.5) | Потребує PSF |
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

**3.1.5. Adaptive iteration count для Richardson-Lucy (v1.1)**

Класичний Richardson-Lucy потребує фіксованої кількості ітерацій. Це фундаментальна
проблема: замало ітерацій — недовідновлена різкість; забагато — деконволюція
підсилює шум та породжує ringing (помилку, що зростає з кожною ітерацією). Оптимальна
кількість залежить від PSF, рівня шуму та сцени, і не може бути задана наперед однією
константою.

DeBlur визначає кількість ітерацій **автоматично** за критерієм зупинки на основі
модифікованої регуляризації Тихонова (Khetkeeree 2020). На кожній ітерації
обчислюється помилка з двох доданків:

    e(k) = ½·‖g − p⊗f̂⁽ᵏ⁾‖²  +  α·‖(f̂⁽ᵏ⁾ − g) / g‖²
           └── вірність даним ──┘     └── штраф за підсилення шуму ──┘

де `g` — вхідне (розмите) зображення, `f̂⁽ᵏ⁾` — оцінка на ітерації k, `p` — PSF,
`α` — вага регуляризації. Перший доданок зменшується, поки відновлення узгоджується
з даними; другий зростає, коли f̂ відхиляється від g (підсилення шуму). Ітерації
**зупиняються, щойно e(k) > e(k−1)**, і повертається оцінка з попередньої ітерації
(мінімум помилки). Жорстка верхня межа (max iterations) обмежує найгірший випадок.

Властивості (підтверджено на PoC):
- На репрезентативних кадрах (природний контент, без чорних провалів) критерій
  відстежує PSNR-оптимальну кількість ітерацій з точністю ~0.02 dB **наосліп**
  (без еталонного зображення).
- Критерій **консервативний** — схиляється до меншої кількості ітерацій. Це безпечний
  напрямок для нашого піпелайну: DeBlur стоїть після часового накопичення [4], вхід
  уже знешумлений, надлишкова деконволюція лише підсилила б залишковий шум.
- Метод **толерантний до неточної PSF** (оціненої, а не виміряної) — і недо-, і
  переоцінений радіус ядра збігаються до власних оптимумів. Найкраще працює, коли
  оцінене ядро не більше за справжнє.
- `α` — єдиний матеріальний параметр налаштування (більший α → раніша зупинка).
  Знаменник `1/g` чисельно стабільний; його регуляризація не впливає на результат.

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

## 5. Design Decisions  {#C_DBL_DEC}

### DEC_01 — Як визначати кількість ітерацій Richardson-Lucy?  {#C_DBL_DEC_01}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Зберегти фіксовану кількість ітерацій RL, додати авто-режим опційно,
чи повністю замінити на автоматичну зупинку?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — bool-прапорець `rl_auto_stop` + `rl_iterations` як кеп | Два знобі, зворотна сумісність; ризик, що користувач лишить шкідливий фіксований режим |
| B — sentinel `rl_iterations=0` = авто | Без нового поля, але перевантажує семантику одного int |
| C — завжди авто, прибрати фіксований-N (кеп = `rl_max_iterations`) | Найпростіша модель; усуває пастку переітерування; втрачає ручний фіксований-N |

**Decision:** C — завжди авто-зупинка, фіксований-N прибрано.
**Rationale:** PoC показав, що фіксований N=30 переітеровує на −4..−9 dB на
низькошумному вході, а авто-критерій збігається з оптимумом наосліп. Зберігати
фіксований режим означало б зберігати пастку. Проєкт дослідницький — зворотна
сумісність не потрібна, тож прибрати поле чисто.
**Rejected because:** A — лишає шкідливий фіксований режим доступним; B — перевантажує
`rl_iterations` неочевидною семантикою (0 = особливий випадок).

### DEC_02 — Авто-зупинка за замовчуванням?  {#C_DBL_DEC_02}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Чи має авто-зупинка бути типовою поведінкою для RICHARDSON_LUCY?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — так, типово ON | Безпечний дефолт; усуває переітерування для всіх |
| B — opt-in | Зберігає поточну поведінку фіксованого N=30 |

**Decision:** A — типово ON (наслідок DEC_01: фіксований режим узагалі прибрано).
**Rationale:** Найбільший приріст якості за нульового зусилля користувача.
**Rejected because:** B — суперечить DEC_01 і зберігає шкідливий дефолт.

### DEC_03 — Експозиція параметра α  {#C_DBL_DEC_03}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Робити вагу регуляризації α конфігурованою чи зашити константою?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — поле `rl_alpha`, дефолт 4.0 | Контроль агресивності зупинки; трохи більше UI |
| B — α = 4.0 зашито | Менше UI; PoC показав, що це єдиний реальний знобь — деяким сценам стане в нагоді |

**Decision:** A — `rl_alpha` конфігуроване, дефолт 4.0 (значення зі статті).
**Rationale:** α — єдиний матеріальний параметр; його варто лишити доступним для
тонкого налаштування (більший α → раніша/консервативніша зупинка).
**Rejected because:** B — прибирає єдиний корисний знобь без виграшу.

### DEC_04 — Кастомний цикл RL чи `skimage.restoration.richardson_lucy`?  {#C_DBL_DEC_04}

> **Status:** resolved
> **Date:** 2026-06-01

**Question:** Реалізувати адаптивний RL на власному циклі чи через готовий
`skimage.restoration.richardson_lucy` (scikit-image вже залежність проєкту)?

**Options considered:**
| Option | Consequence |
|--------|-------------|
| A — власний цикл деконволюції | Повний контроль над ітераціями; авто-зупинка можлива; зберігає оптимізацію C_PO |
| B — `skimage.restoration.richardson_lucy` | Готовий код, але фіксований `num_iter`, без per-iteration доступу |

**Decision:** A — власний цикл (вже існує: `_richardson_lucy` + `_make_rl_convolver`).
**Rationale:** Авто-зупинка (DEC_01) потребує оцінки `f̂⁽ᵏ⁾` на кожній ітерації для
обчислення `e(k)`; skimage цього не дає — крутить цикл усередині й повертає лише
фінал, а стан між викликами не відновлюється (аргумент `image` — спостережуване `g`,
не поточна оцінка). До того ж skimage щоразу заново трансформує ядро (scipy
fftconvolve), що регресувало б оптимізацію C_PO (одноразовий FFT ядра, перевикористаний
через усі ітерації).
**Rejected because:** B — архітектурно несумісний з критерієм авто-зупинки і повільніший.

**Note:** scikit-image лишається доречним для інших задач DeBlur — BLIND-метод
(`skimage.restoration.unsupervised_wiener`) та як reference-еталон у unit-тестах
(наш цикл при фіксованому N має збігатися зі `skimage.richardson_lucy` до ~1e-6).

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
| 2026-06-01 | v1.1 — Adaptive auto-stop Richardson-Lucy (Khetkeeree 2020 modified-Tikhonov criterion): mechanism 3.1.5, Design Decisions DEC_01..04. Fixed-N RL replaced by automatic iteration count (breaking RestorationConfig change — see SP_DBL v1.2). DEC_04 records keeping the custom RL loop over skimage (incompatible with per-iteration auto-stop) |
