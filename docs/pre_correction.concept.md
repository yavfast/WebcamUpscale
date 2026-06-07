# Software Pre-Correction  {#C_PCR}

> **Code:** C_PCR
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-06-07 (v1.1 — bounded/damped corrections + adaptive tone curve)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md), [C_SND](./sensor_noise_detection.concept.md)
> **Specification:** [SP_PCR](./pre_correction.sp.md)
> **Plan:** [pre_correction.plan.md](./pre_correction.plan.md)
>
> Програмна попередня корекція зображення для оптимальної роботи наступних етапів

## 1. Philosophy  {#C_PCR_01}

### 1.1. Core Principle  {#C_PCR_01_01}

Після захоплення кадру (та опціональної hardware auto-config) — програмна
нормалізація зображення для оптимальної роботи наступних етапів. Це окремий
етап [2], незалежний від Camera Configurator.

Pre-correction працює на рівні software — обробка пікселів у float32 просторі,
на відміну від Camera Configurator (етап [1]), який працює на рівні hardware
через V4L2/OpenCV API.

### 1.2. Design Constraints  {#C_PCR_01_02}

- Кожен метод корекції вмикається/вимикається незалежно
- Порядок застосування фіксований: white_balance → exposure_compensation → gamma_correction (адаптивна тонова крива) → auto_levels
- Всі операції виконуються у float32 просторі [0.0, 1.0]
- Overcorrection warning: якщо >5% пікселів обрізано після корекції
- **Bounded-operator принцип (v1.1):** жодна корекція не повинна *примусово* заганяти
  пікселі у 0 чи 1. Кожен оператор має бути **стиском біля країв діапазону** (fixed
  points у 0 і 1) і має **обмежене підсилення (gain)**. Сила кожної корекції
  демпфується коефіцієнтом `strength ∈ [0,1]`, що інтерполює між identity (без
  корекції) і повною корекцією. Це усуває симптом «сильно засвічує / сильно
  затемнює».

**Scope:**
- **IS:** програмна нормалізація зображення — gamma, white balance, levels, exposure compensation;
  підготовка кадру для Accumulator та Motion Analyzer.
- **IS NOT:** hardware налаштування камери (це Camera Configurator, етап [1]);
  частотна фільтрація (це FFT Filter, етап [7]); нейронна корекція (це AI Correction, етап [8]).

**Rollback strategy:** Pre-correction не модифікує вхідне зображення. Оригінальний кадр
завжди доступний. Результат — нове зображення в PreCorrectionResult.

## 2. Domain Model  {#C_PCR_02}

### 2.1. Key Entities  {#C_PCR_02_01}

| Entity | Spec reference | Опис |
|--------|---------------|------|
| PreCorrectionConfig | [SP_PCR_01_01](./pre_correction.sp.md#SP_PCR_01_01) | Конфігурація етапу програмної попередньої корекції |
| PreCorrectionResult | [SP_PCR_01_02](./pre_correction.sp.md#SP_PCR_01_02) | Результат програмної попередньої корекції |

## 3. Mechanisms  {#C_PCR_03}

### 3.1. Core Algorithm  {#C_PCR_03_01}

**Методи корекції:**

| Method | Purpose | Adaptive behavior |
|--------|---------|-------------------|
| **Adaptive tone curve** (керується `gamma_correction`) | Нормалізація яскравості/тонального розподілу без кліпінгу | Grounded γ зсуває середню яскравість до цілі + sine inverse-S піднімає тіні / стискає світла (див. §3.1b) |
| **White balance** | Усунення колірного відтінку від джерела освітлення | Gray-world із **log-демпфуванням** (`g^s`), **clamp** gains і **збереженням luma** (чисто хроматична корекція) |
| **Levels / Curves** | М'яке розтягування динамічного діапазону | Auto-levels: clip із кожного краю + **headroom** (не до чистих 0/1) + **cap підсилення** + blend за `levels_strength` |
| **Exposure compensation** | Програмна компенсація, коли hardware exposure недостатня | Множення на 2^EV з **inverse-exponential soft-shoulder** у світлах (highlights котяться, а не зрізаються) |

**Порядок застосування:**
1. White balance (колірна корекція)
2. Exposure compensation (яскравість)
3. Gamma correction (тональний розподіл)
4. Levels (динамічний діапазон)

### 3.1a. Performance: parameter estimation  {#C_PCR_03_01a}

Параметри кожної корекції — це **глобальні статистики** (WB: поканальне середнє;
gamma: середня яскравість; auto-levels: перцентилі), а не попіксельні величини. Тому:

- **Підвибірка для оцінки** (`param_sample_step`, дефолт 8): статистики рахуються на
  `result[::N,::N]` (1/N² пікселів) — оцінка майже не змінюється (тисячі семплів), а
  редукції/перцентилі дешевшають у ~N². **Сама корекція застосовується до всіх пікселів.**
  Перцентилі auto-levels (сортування) виграють найбільше.
- **Одне середнє на WB+gamma:** яскравість для gamma — це luma-комбінація поканальних
  середніх (`dot(mean_ch, [0.299,0.587,0.114])`), тож WB-середнє рахується раз і
  пропагується крізь лінійні WB/exposure замість окремого `cvtColor`.
- **No-op коли вимкнено:** незмінений кадр повертається без clip/scan/astype;
  overcorrection-warning діагностична й умовна (не впливає на результат).

Заміряно ~1.8× (WB+gamma) / ~2.6× (з auto-levels) @640×480; вихід лишається float32∈[0,1]
в межах допуску повнокадрового розрахунку.

> **Нюанс (сатурація):** яскравість для gamma тепер = `dot(clip(mean_ch), luma)` (кліп
> *середнього*), а раніше — середнє *кліпнутої* luma. Коли WB/exposure виганяють канальне
> середнє >1 (дуже яскрава сцена + сильний gain), оцінки розходяться і авто-вибір gamma-гілки
> (brighten/target/darken) може відрізнятись. Це адаптивна евристика — вихід завжди валідний;
> у типових конфігах (середні ≤1) збіг ~0.01.

### 3.1b. Adaptive tone curve & bounded operators  {#C_PCR_03_01b}

> **Мотивація (v1.1).** Попередня реалізація заганяла зображення в екстремуми:
> (1) **адаптивна гамма мала інвертовані гілки** — для темного кадру (`mean<0.4`)
> застосовувала `x^(1/0.7)=x^1.43` → *темніше*, для світлого → *світліше*, тобто
> штовхала **від** цілі; (2) **auto-levels** percentile-stretch за побудовою жене
> low→0/high→1 і вибухає `1/(high−low)` на низькоконтрастних сценах; (3) **WB
> gains** необмежені (`gray_mean/1e-6`≈1e5) і не зберігають яскравість; (4)
> **exposure** жорстко зрізає світла в 1.0. Звідси симптом «засвічує/затемнює».

**Тонова крива `T(L)`** діє на **яскравість** `L = dot(RGB, [0.299,0.587,0.114])`,
а кольори масштабуються пропорційно `T(L)/L` (збереження відтінку та хроми — не
розхитує насиченість). Крива — композиція двох grounded компонентів, обидва з
**fixed points** `T(0)=0, T(1)=1` (отже жоден mid-піксель не заганяється в 0/1):

1. **Midtone gamma до цілі.** Щоб відобразити поточну середню яскравість `m` у ціль
   `t` (`tone_target`, дефолт ≈0.45): `T(m)=m^p=t ⇒ p = ln(t)/ln(m)`. Напрям
   виходить автоматично правильним (темна сцена `m<t ⇒ p<1` → світліше; яскрава
   `m>t ⇒ p>1` → темніше). Демпфування до identity: `p_eff = 1 + s·(p−1)`,
   `s = tone_strength ∈ [0,1]`, із clamp `p_eff ∈ [p_min,p_max]`.
   `T1(L)=L^{p_eff}`.

2. **Sine inverse-S (компресія діапазону).** `T(L)=T1 + (a/2π)·sin(2π·T1)`.
   `sin(2π·)` піднімає нижні півтони (тіні) і стискає верхні (світла), з нулями у
   `L∈{0,0.5,1}` → **піднімає дуже темні, опускає засвічені, основна корекція в
   середині** — саме те, що потрібно. Монотонність гарантована за `a ≤ 1`
   (`T' = 1 + a·cos(2π·T1) ≥ 0`). Амплітуда **адаптивна**: `a = tone_compression ·
   clip(p_dark + p_bright, 0, 1)`, де `p_dark`/`p_bright` — частки пікселів біля
   країв (на підвибірці). Тобто компресія вмикається лише коли сцена реально має
   зажаті тіні та/або вибиті світла; для рівномірної сцени `a≈0` (no-op).

**Властивості (чому це grounded):** `T` монотонна, `T(0)=0`, `T(1)=1`, і
`|T(L)−L|` обмежене коефіцієнтами сили → **кліпінг неможливий при `s,a<1`**.
Композиція двох монотонних зростаючих функцій лишається монотонною. Це і є
«крива коефіцієнтів»: ефективний gain `c(L)=T(L)/L` плавно змінюється з `L`.

**Інші оператори також обмежені:**
- **White balance:** `g_eff = clip(g_full^{wb_strength}, 1/wb_gain_limit, wb_gain_limit)`,
  далі нормування на luma (`dot(mean·g_eff, w) == dot(mean, w)`) → WB суто
  хроматичний, не зсуває яскравість. `g^s` — це логарифмічне демпфування
  (`log g_eff = s·log g_full`).
- **Exposure:** після `×2^EV` — inverse-exponential shoulder
  `y = knee + (1−knee)(1 − e^{−(x−knee)/(1−knee)})` для `x>knee` (C¹ у `knee`,
  `y→1` при `x→∞`, ніколи не перевищує 1).
- **Auto-levels:** розтяг у `[headroom, 1−headroom]` (не в чисті 0/1), cap
  підсилення `scale ≤ levels_max_gain`, та blend `(1−levels_strength)·x +
  levels_strength·stretched`.

**Перформанс (LUT).** Тонова крива `T(L)` та exposure-shoulder — гладкі 1-D функції
значення ∈[0,1]. Попіксельні `power`/`sin`/`exp` на повному кадрі дорогі (~7 мс
@640×480). Тому кожну функцію семплюють у невелику **LUT** (1024 точки) раз на кадр і
застосовують пошуком за індексом — без попіксельних трансцендентних. Похибка
квантування ≤ 1/1024 (< крок 1/255 для 8-біт) → вихід у межах допуску дисплея.
Auto-levels (stretch+blend) згортається в **одну афінну** операцію `result·A + B`
in-place; overcorrection-скан рахується на підвибірці. Заміряно ~2× (WB+tone) на
типовій конфігурації. Сам контракт виходу (float32∈[0,1]) не змінюється. [PL_PCR perf]

### 3.2. Integration Effects  {#C_PCR_03_02}

**Зв'язок з наступними етапами:**
- Pre-correction полегшує роботу Accumulator (менше варіації між кадрами)
- Нормалізований вхід покращує точність Motion Analyzer (менше хибних детекцій через зміну освітлення)

## 4. Integration Points  {#C_PCR_04}

### 4.1. Dependencies  {#C_PCR_04_01}

| Залежність | Тип | Опис |
|-----------|-----|------|
| NumPy | library | float32 арифметика, гістограми, percentile |
| OpenCV (cv2) | library | Color conversion (для gray world WB) |
| [C_SND](./sensor_noise_detection.concept.md) | extension | Sensor noise detection — розширення pre-correction для оцінки шуму сенсора |

### 4.2. API Surface  {#C_PCR_04_02}

| Contract | Spec reference | Опис |
|----------|---------------|------|
| PreCorrectImage | [SP_PCR_02_01](./pre_correction.sp.md#SP_PCR_02_01) | Програмна попередня корекція зображення |

### 4.3. Relationship to Other Stages  {#C_PCR_04_03}

- **Preceding:** етап [1] Camera Configurator ([C_CAM](./camera_configurator.concept.md)) — hardware
  налаштування камери. Pre-correction доповнює hardware config програмною нормалізацією.
- **Following:** етап [3] Motion Analyzer — аналіз руху між кадрами. Нормалізовані кадри
  дають точніші результати аналізу руху.
- **Extension:** [C_SND](./sensor_noise_detection.concept.md) — Sensor Noise Detection
  розширює Pre-Correction додатковим аналізом шуму сенсора камери.
- Pre-correction є етапом [2] у піпелайні і виконується на кожному кадрі перед
  передачею в Accumulator.

## Design Decisions  {#C_PCR_DEC}

### C_PCR_DEC_01 — Adaptive tone curve = gamma-to-target + sine inverse-S  {#C_PCR_DEC_01}

- **Decision:** Replace the hard 3-step adaptive gamma + raw percentile-stretch with a
  single luminance tone curve `T(L)=L^{p_eff}` then `+ (a/2π)·sin(2π··)`, applied to luma
  with chroma scaled by `T(L)/L`.
- **Consensus + rationale:** User explicitly requested a *coefficient curve* that lifts
  very dark regions, pulls down overexposed regions, and does the main work in the
  midtones — an inverse-S satisfies this with closed form, fixed endpoints (no clipping),
  and a single monotonicity bound `a≤1`. The grounded `p=ln(t)/ln(m)` also fixes the
  pre-existing **inverted gamma** bug for free. Alternatives considered: midtone-window
  blend toward gamma (single knob but no independent highlight compression) and
  filmic/Reinhard global tonemap (robust but less intuitive, weaker shadow lift). User
  chose Option A.

### C_PCR_DEC_02 — Damping coefficients exposed as config, adaptive amplitude  {#C_PCR_DEC_02}

- **Decision:** Each correction gets a `strength ∈ [0,1]` (log/linear damping toward
  identity) plus hard bounds (`wb_gain_limit`, `levels_max_gain`, `highlight_knee`,
  γ clamp). The sine amplitude `a` is *not* a fixed constant but `tone_compression ·
  (p_dark+p_bright)` so compression self-adjusts to scene clipping.
- **Rationale:** User wanted automatic adaptation to (possibly poor) camera input, not
  static coefficients. Defaults are conservative (`tone_strength≈0.7`, `tone_target≈0.45`)
  so a well-exposed frame is barely touched, while a badly exposed one is pulled toward
  the target without ever saturating. Research project → breaking config changes are fine
  ([project_research]).

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
| 2026-06-03 | Added §3.1a Performance — correction parameters estimated on a strided subsample (`param_sample_step`), single shared per-channel mean for WB+gamma, no-op passthrough when disabled. Optimization only; correction semantics unchanged ([C_PO] data-path work) |
| 2026-06-07 | v1.1 — Bounded/damped corrections + adaptive tone curve (§3.1b, DEC_01/02). Root-cause fix: inverted adaptive-gamma branches. WB log-damped/clamped/luma-preserving; exposure inverse-exp shoulder; auto-levels headroom+gain-cap+blend; gamma+levels logic replaced by grounded tone curve `T(L)`. New config fields (see SP_PCR). Breaking config change (research project) |
| 2026-06-07 | §3.1b Performance (LUT) — tone curve + exposure shoulder evaluated via a 1024-entry integer LUT (no per-pixel power/sin/exp); auto-levels fused to one affine in-place; overcorrection scan on the subsample. ~2× faster; output within display tolerance (≤1/1024). Optimization only; semantics unchanged ([PL_PCR perf], relates [C_PO]) |
