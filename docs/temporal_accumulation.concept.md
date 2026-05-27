# Temporal Accumulation  {#C_TAC}

> **Code:** C_TAC
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-27 (v1.7 — proposed adaptive-threshold EMA gate §3.3.1 + Design Decisions §5)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_TAC](./temporal_accumulation.sp.md)
> **Plan:** [temporal_accumulation.plan.md](./temporal_accumulation.plan.md)
>
> Часове накопичення N кадрів статичної сцени для зменшення шуму та підвищення деталізації.

## 1. Philosophy  {#C_TAC_01}

### 1.1. Core Principle  {#C_TAC_01_01}

Часове накопичення (Temporal Accumulation) є ключовим етапом піпелайну, який
використовує послідовність кадрів однієї сцени для зменшення шуму та, в режимі
субпіксельної реєстрації, для підвищення просторової роздільної здатності.
Кожен окремий кадр з дешевої камери містить значний шум — усереднення по N кадрам
зменшує гаусів шум у sqrt(N) разів, а медіана ефективно видаляє одиничні викиди
(hot pixels, артефакти стиснення).

Для MFSR-режиму кадри з мікро-зміщеннями (від вібрації камери або природного
тремтіння) дають субпіксельну інформацію, яка при правильній реєстрації та злитті
дозволяє реконструювати зображення вищої роздільної здатності без neural upscaler.

Етап підтримує mask-aware накопичення: коли Motion Analyzer [3] класифікує кадри
як LOCAL_MOTION, Accumulator використовує маски статичних пікселів для накопичення
лише стабільних областей, ігноруючи зони руху.

У streaming-режимі (live RollingAccumulator) діє той самий принцип, але через
простий блочний motion-gate з [C_MOT_03_02](./motion_analysis.concept.md#C_MOT_03_02):
`BlockMotionDetector` порівнює поточний grayscale-blurred-downscaled кадр з
попереднім блок-за-блоком; блоки з diff вище порогу маркуються як motion. У таких
блоках акумулятор тимчасово вимикається — показуємо raw поточні пікселі. Це
ортогональний механізм; за замовчуванням вимкнений (`enabled=False`).

Базова інкрементна стратегія накопичення в live-режимі — **EMA** (експоненційне
ковзне середнє), орієнтована на компенсацію дрібного залишкового шуму сенсора;
її та інші streaming-стратегії описано в [§3.3](#C_TAC_03_04_STREAM_STRAT).

### 1.2. Design Constraints  {#C_TAC_01_02}

**Scope:**

| IS | IS NOT |
|----|--------|
| Pixel-wise накопичення N кадрів (mean, median, weighted, subpixel) | Neural denoising або AI-based super-resolution |
| Mask-aware accumulation для кадрів з локальним рухом; інкрементне rolling/EMA накопичення в live-стрімі | Motion-compensated temporal filtering (вирівнювання в часі через оптичний потік) |
| Субпіксельна реєстрація через phase correlation | Оптичний потік або dense alignment |
| Fusion на HR-сітці з 5 стратегіями злиття | Генеративне заповнення (inpainting) пропущених пікселів |

**Rollback strategy:** При недостатній кількості кадрів — graceful degradation:
використовуємо стільки кадрів, скільки є; мінімум = 1 (single-frame fallback).
При помилці субпіксельної реєстрації (низький контраст) — fallback на MEAN або MEDIAN стратегію.

## 2. Domain Model  {#C_TAC_02}

### 2.1. Key Entities  {#C_TAC_02_01}

| Entity | Spec reference | Description |
|--------|---------------|-------------|
| Frame | [SP_WUS_01_01](./webcam_upscale.sp.md#SP_WUS_01_01) | Вхідний кадр зображення |
| FrameBuffer | [SP_TAC_01_01](./temporal_accumulation.sp.md#SP_TAC_01_01) | Буфер кадрів для часового накопичення (FIFO) |
| AccumulationConfig | [SP_TAC_01_02](./temporal_accumulation.sp.md#SP_TAC_01_02) | Конфігурація стратегії накопичення |
| AccumulationResult | [SP_TAC_01_03](./temporal_accumulation.sp.md#SP_TAC_01_03) | Результат накопичення: зображення та метадані |
| MotionResult | [SP_MOT_01_01](./motion_analysis.sp.md#SP_MOT_01_01) | Batch-результат аналізу руху (маски для mask-aware accumulation) |
| BlockMotionConfig | [SP_MOT_01_02](./motion_analysis.sp.md#SP_MOT_01_02) | Streaming block-motion-gate конфіг — споживається `RollingAccumulator` |
| BlockMaskResult | [SP_MOT_01_03](./motion_analysis.sp.md#SP_MOT_01_03) | Per-frame блочна маска руху для streaming mask-aware blending |

## 3. Mechanisms  {#C_TAC_03}

### 3.1. Core Algorithm  {#C_TAC_03_01}

Стратегії накопичення:

**Просте усереднення (MEAN):**
Pixel-wise mean по N кадрам. Зменшує гаусів шум у sqrt(N) разів.
При наявності масок — masked mean: `sum(pixel * mask) / sum(mask)` per pixel.

**Медіана (MEDIAN):**
Pixel-wise median. Стійкий до одиничних викидів (hot pixels, рідкісні артефакти).
При наявності масок — per-pixel median тільки по валідних кадрах.

**Зважене усереднення (WEIGHTED):**
Вага кожного кадру обернено пропорційна його оцінці шуму.
Noise estimation: MAD (`median(|x - median(x)|) / 0.6745`) — robust estimator.
При наявності масок — masked weighted mean.

**Субпіксельна реєстрація (SUBPIXEL):**
Оцінка зміщення кадрів з субпіксельною точністю (phase-correlation) з подальшим
розміщенням пікселів на сітці вищої роздільної здатності (Lanczos4 інтерполяція).
HR grid fusion: розміщення пікселів на сітці 2x або 4x з інтерполяцією пропусків.

### 3.2. Subpixel Fusion Strategies  {#C_TAC_03_02}

Етап fusion підтримує 5 стратегій злиття вирівняних HR кадрів:

| Strategy | Principle | Strengths | Weaknesses |
|----------|-----------|-----------|------------|
| **Mean** | Просте усереднення | Добре для шуму | Втрачає темні деталі на світлому фоні через asymmetric clipping |
| **Median** | Медіанне злиття | Стійкий до викидів, краще зберігає екстремальні значення | Менш ефективний для шуму ніж mean |
| **Geometric mean** | Логарифмічна шкала | Краще зберігає темні деталі | Чутливий до нульових значень |
| **Max-of-min** | Максимум з попарних мінімумів | Зберігає і темні, і світлі деталі одночасно | Вищий шум у результаті |
| **IBP (Iterative Back-Projection)** | Ітеративна мінімізація помилки реконструкції | Найвища якість | Обчислювально найдорожчий |

### 3.3. Streaming Accumulation Strategies — EMA (default)  {#C_TAC_03_04_STREAM_STRAT}

У live-режимі кадри надходять по одному, тож batch-стратегії §3.1 (які потребують
повного набору N кадрів) непридатні. `RollingAccumulator` пропонує чотири
інкрементні стратегії (`StreamAccumulationStrategy`): **EMA** (за замовчуванням),
`ROLLING_MEAN`, `ROLLING_WEIGHTED`, `ROLLING_SUBPIXEL`. Три rolling-варіанти —
це streaming-аналоги відповідних batch-стратегій над FIFO-вікном останніх N
кадрів (FIR-фільтр з рівними вагами, стан O(N)). EMA натомість — рекурсивний
фільтр без буфера.

**Призначення EMA.** Експоненційне ковзне середнє компенсує **дрібний залишковий
шум сенсора** (фотонний / шум читання) на статичній сцені в реальному часі. Воно
НЕ відповідає за гарячі/мертві пікселі та дефекти — їх уже усунено раніше на
етапі [2] Pre-Correction / [C_SND](./sensor_noise_detection.concept.md). Тому EMA
працює в режимі «сцена майже не змінюється, лишається тільки слабкий шум».

**Принцип.** Стан оновлюється рекурсивно:

```
result_t = α · current_t + (1 − α) · result_{t−1}
```

де α = `ema_alpha` ∈ (0, 1), за замовчуванням 0.3. На першому кадрі стан
ініціалізується самим кадром (passthrough — без згладжування).

Це IIR-фільтр з нескінченною експоненційно-згасаючою пам'яттю: кадр віком k
входить з вагою α·(1−α)^k. Ефективна «глибина» пам'яті ≈ 1/α кадрів (для α=0.3 —
близько 3.3). Для білого шуму дисперсія стаціонарного виходу = σ²·α/(2−α): при
α=0.3 шум зменшується приблизно у 2.4 рази (std ×0.42).

**Чим відрізняється від rolling-стратегій:**

| Властивість | EMA (IIR) | ROLLING_* (FIR, вікно N) |
|-------------|-----------|--------------------------|
| Пам'ять | нескінченна, ваги згасають | рівні ваги на останніх N кадрах |
| Стан | O(1) — лише поточний результат | O(N) — буфер кадрів |
| Реакція на зміну | плавна, з «хвостом» ~1/α | різкий вихід кадру після N |
| Sticky-history масок | непридатна (немає буфера) | так (§3.4) |

**Chroma-aware згладжування.** Кадр розкладається на яскравість і кольоровість
(Y / Cr / Cb). Яскравість оновлюється з α, а **обидва канали кольоровості — з
α×0.25**, тобто згладжуються вчетверо сильніше (повільніший ефективний α).
Обґрунтування: хроматичний шум сенсора сильніший, а око менш чутливе до різкості
кольору — сильніше пригнічення хроми прибирає кольоровий шум без втрати
яскравісної деталізації.

**Mask-aware скидання.** Якщо ввімкнено блочний motion-gate (§3.4), у пікселях,
маркованих як motion, стан EMA **жорстко скидається** до поточного значення (а не
блендиться) — це не дає «привидам» рухомого об'єкта тягнутися шлейфом. Оскільки в
EMA немає багатокадрового буфера, sticky-history (§3.4) до неї не застосовна:
старі позиції забуваються природним експоненційним розпадом.

**Параметр α — компроміс.** Малий α → сильніше згладжування шуму, але повільніша
реакція на справжні зміни (довший «хвіст»/ghost при русі). Великий α → жвавіша
реакція, слабше пригнічення шуму. Єдиний глобальний α застосовується до всіх
пікселів однаково.

#### 3.3.1. Adaptive-threshold gate — proposed  {#C_TAC_03_04_ADAPT}

> **Status:** proposed — ще не реалізовано (очікує SP_TAC + plan + implement).
> Решта §3.3 описує наявну поведінку; цей підрозділ — затверджене розширення.
> Дизайн-рішення: [DEC_01](#C_TAC_DEC_01).

Глобальний α (вище) однаково згладжує і шум, і справжні зміни. Для статичної
сцени, де EMA компенсує лише дрібний залишковий шум, доцільно реагувати на
**суттєву** зміну пікселя швидше, ніж дозволяє «хвіст» EMA. Механізм: перед
блендингом порівнюємо поточну яскравість пікселя з його попереднім згладженим
значенням; якщо |Δ| перевищує адаптивний поріг — звичайне згладжування обходиться.

**Поріг — модель сенсорного шуму (read-noise floor + shot).** Залишковий шум має
дві складові: постійну підлогу (read noise, dark current, квантування) і
сигнал-залежну shot-компоненту (σ²_shot ∝ яскравість). Повна модель порога:
`thr(y) = k·√(a + b·y)`, де `a` ≈ read-noise² (підлога), `b` — нахил shot-члена,
`k` — єдиний налаштовуваний коефіцієнт чутливості. У світлах домінує shot-член
(`thr ∝ √y`), у тінях — підлога (`thr → k·√a`).

Чому з адитивною підлогою, а не чиста `k·√y`: абсолютний σ справді росте з
яскравістю (shot-noise), але *видимий* шум у тінях більший — там низький SNR,
домінує постійна підлога, а гамма-крива підсилює темний діапазон. Чиста `k·√y`
дала б поріг ≈ 0 саме в тінях, тож gate спрацьовував би на шумі тіней; член `a`
тримає поріг у тінях ненульовим. Вираз `√(a + b·y)` — параметрична апроксимація
per-pixel карти варіації [C_SND](./sensor_noise_detection.concept.md): коли буде
зашито C_SND Phase 6 (temporal profiling), поріг можна брати прямо з каліброваної
карти (див. DEC_01).

**Режим застосування — hard | soft (вибір параметром).** Два режими, обрані конфігом:
- **hard** — при |Δ| > thr беремо сире поточне значення й скидаємо стан EMA в цьому
  пікселі (різка реакція; ціна — дрібний шумовий сплеск на 1 кадр, далі EMA знову сходиться).
- **soft** — посилення α робиться плавним за дельтою: `α_eff = α + (1 − α)·g(Δ/thr)`,
  де g монотонно зростає до 1; hard — межовий випадок зі ступінчастою g. Усуває
  мерехтіння на пікселях поблизу порога.

Скидання/посилення застосовується до всіх трьох каналів (Y/Cr/Cb), щоб у змінених
пікселях не лишався старий колір.

**Незалежний від блочного gate (§3.4).** Адаптивний поріг — окрема вмикувана опція,
ортогональна до блочного motion-gate. Працює per-pixel (точкові зміни: відблиски,
тонкі краї), тоді як блочний ловить просторово-когерентний рух об'єкта. Для суто
статичної сцени адаптивний поріг може використовуватися замість блочного. Коли
ввімкнені обидва — діють паралельно, кожен зі своїм скиданням стану, без спільної маски.

### 3.4. Streaming Block-Motion-Gated Blending  {#C_TAC_03_03_STREAM}

`RollingAccumulator.update(frame)` отримує опціональний `BlockMotionConfig`. Логіка:

```
input frame
   │
   ▼
zone_mask = block_detector.apply(frame)   // None if detector disabled / warmup
   │
   ▼
dead_zone = zone_mask  ∨  (OR усіх мaсок, що зберігаються в буфері — _window_masks)
   │   // dead_zone — це «всі блоки, що рухалися протягом життя буфера»
   ▼
для кожного past_i в _window:
    past_i[dead_zone] := frame[dead_zone]   // перезаписуємо старі позиції рухомих блоків
                                            // у всіх кадрах буфера на поточні
   │
   ▼
blended = base_strategy.update(frame, _window)   // mean / weighted / subpixel на чистих кадрах
   │
   ▼
// v1.5: composite_mask = dead_zone для rolling-стратегій
//       (а не лише zone_mask — щоб «згасаюча» історія руху так само
//       перекривалася сирим current frame; інакше chroma-EMA в MEAN/WEIGHTED
//       або subpixel-warp в SUBPIXEL залишають ghost у тих пікселях.)
composite_mask = dead_zone IF rolling ELSE zone_mask
if composite_mask is not None:
    np.copyto(blended, frame, where=mask3)         // in-place; motion-history → raw current
    return blended
else:
    return blended

// Після обробки: zone_mask додається в _window_masks паралельно з frame у _window
// (FIFO; маска евіктується разом з відповідним кадром).
```

**Інваріанти:**
- Якщо `BlockMotionConfig.enabled == false` (default) → поведінка біт-у-біт така ж, як до v1.1.
- На першому кадрі `block_detector.apply` повертає `is_warmup=True` + empty mask;
  акумулятор бленить нормально без блочних втручань.
- Глобальний рух (вся сцена змінилася) природно покривається тим самим механізмом
  без окремого детектора: усі блоки маркуються як motion → composite-фаза віддає
  raw поточний кадр для всіх пікселів.
- **Sticky history**: блок, маркований як motion у будь-якому з кадрів буфера,
  залишається в dead_zone доти, доки відповідну маску не евіктовано FIFO. Це
  усуває ghost trails не лише на поточному кадрі, а й у композиті, коли блок
  щойно перестав бути motion: blended у тій позиції тепер містить лише дані,
  записані з current frame (а не залишки старих позицій об'єкта).
- EMA-стратегія не має багатокадрового буфера, тому sticky-history не застосовна;
  EMA очищує свій стан лише в поточних motion-блоках і покладається на власний
  експоненціальний розпад для забування старих позицій.
- **(v1.5)** Composite-фаза для rolling-стратегій бере `dead_zone` як маску
  накладання, а не лише `zone_mask`. Без цього на пікселях, які щойно вийшли з
  motion (але ще не евіктовані з `_window_masks`), залишався ghost від двох
  різних шляхів: chroma-EMA (`MEAN`/`WEIGHTED`) має τ ≈ 24 кадри, а тому довго
  «тримає» стару кольорову інформацію; `SUBPIXEL` warp'ить purged-пікселі за
  субпіксельним оффсетом кожного кадра, через що однакові значення опиняються
  на різних HR-grid позиціях і MEAN-fuse їх розмиває. Використання `dead_zone`
  у composite повертає raw current для всіх мolokих-history пікселів і обходить
  обидва дефекти одним кроком.

### 3.5. Edge Cases  {#C_TAC_03_03}

| Scenario | Behaviour |
|----------|-----------|
| Зміна освітлення (повільна) | Зважене усереднення з більшою вагою останніх кадрів; або адаптивний поріг статичності |
| Камера з дуже сильним стисненням (MJPEG low quality) | Артефакти стиснення — окремий виклик; медіана може частково зняти блокові артефакти |
| Камера з фіксованим паттерном шуму (hot pixels) | Медіана ефективно видаляє; або окремий етап калібровки (dark frame subtraction) |
| Недостатня кількість кадрів для накопичення | Graceful degradation — використовуємо стільки кадрів, скільки є; мінімум = 1 (single-frame fallback) |
| Субпіксельне зміщення відсутнє (камера ідеально стабільна) | MFSR не дає виграшу; temporal averaging все ще зменшує шум |
| Нульовий рух (ідентичні кадри) | Accumulation працює; MEAN = вхідний кадр; SUBPIXEL може знайти offsets (0,0) |
| Різка зміна освітлення під час video stream | Camera Configurator та Pre-Corrector адаптуються. Accumulator скидає вікно при детекції зміни >15% по гістограмі |

## 4. Integration Points  {#C_TAC_04}

### 4.1. Dependencies  {#C_TAC_04_01}

| Dependency | Purpose |
|-----------|---------|
| NumPy | Vectorized pixel-wise operations: mean, median, weighted average |
| OpenCV (`cv2.phaseCorrelate`) | Субпіксельна реєстрація для SUBPIXEL стратегії |
| SciPy (optional) | Альтернативні реалізації для noise estimation |

### 4.2. API Surface  {#C_TAC_04_02}

Єдиний контракт: **AccumulateFrames** — приймає список кадрів, конфігурацію та
опціональні маски, повертає AccumulationResult.
Детальна специфікація: [SP_TAC_02_01](./temporal_accumulation.sp.md#SP_TAC_02_01).

### 4.3. Relationship to Other Stages  {#C_TAC_04_03}

```
[3] Motion Analysis → [4] Temporal Accumulation → [5] DeBlur
      │                       ▲
      │                       │
      └── MotionResult ───────┘
          (masks, ROI)
```

- **Вхід від [3] Motion Analysis:** MotionResult визначає, як накопичувати:
  - STATIC — всі пікселі валідні, накопичення без масок
  - SHIFTED — caller вирізає overlap ROI та вирівнює кадри перед передачею
  - LOCAL_MOTION — маски статичних пікселів передаються як `masks` параметр
- **Вхід від [1] Capture:** список Frame об'єктів (після ROI-нормалізації caller'ом)
- **Вихід до [5] DeBlur:** накопичене зображення зі зменшеним шумом — ідеальний
  вхід для деконволюції, яка б інакше посилювала шум
- **FrameBuffer lifecycle:** керується pipeline orchestrator — скидається при
  детекції значного руху, передає кадри в AccumulateFrames при достатній кількості

## 5. Design Decisions  {#C_TAC_DEC}

### DEC_01 — Adaptive threshold for the EMA filter  {#C_TAC_DEC_01}

> **Status:** resolved
> **Date:** 2026-05-27

**Question:** Як вводити поріг, за яким EMA обходиться при суттєвій зміні пікселя — режим застосування, тип порога та співіснування з блочним motion-gate?

**Options considered:**

| Fork | Options | Chosen |
|------|---------|--------|
| Режим застосування | hard switch / soft adaptive-α / обидва | **обидва, вибір параметром** |
| Тип порога | глобальна константа / `√(a+b·y)` (shot + read-noise floor) / калібрована карта (C_SND) | **`√(a+b·y)`** |
| Зв'язок з блочним gate | OR-об'єднання масок / незалежна опція / заміна | **незалежна опція** |

**Decision:** Адаптивний поріг — окрема вмикувана опція EMA: поріг `thr = k·√(a + b·y)` (read-noise floor + shot); два режими застосування (`hard` — raw + reset стану, `soft` — плавний `α_eff`), обрані конфігом; вмикається незалежно від блочного motion-gate (§3.4) і для статичної сцени може його замінювати.

**Rationale:**
- **`√(a+b·y)`** моделює обидві складові залишкового шуму (постійна read-noise підлога `a` + shot-член `b·y`) без потреби в калібруванні — компроміс «фізичність / простота», один коефіцієнт чутливості `k`. Чиста `√y` відкинута як проміжний крок: вона занижує поріг у тінях (→0), де видимого шуму найбільше, тож gate спрацьовував би на шумі; член `a` це усуває.
- **hard|soft параметром** — hard відповідає початковому наміру (брати останнє значення) і простий; soft прибирає мерехтіння біля порога. Вибір лишається за сценою.
- **незалежна опція** — per-pixel і блочний механізми ловлять різні масштаби змін; розв'язка дозволяє вмикати лише потрібний (для статичної сцени — лише per-pixel).

**Rejected because:**
- *глобальна константа* — неоптимальна при змінній яскравості / в темряві (поріг або пропускає шум, або з'їдає тонку деталь).
- *калібрована карта* — найточніша, але залежить від C_SND Phase 6, яка ще не зашита (PL_SND Phase 6 = `[ ]`); лишається майбутнім уточненням порога, а не базовим механізмом.
- *лише hard / лише soft* — звужують застосування; *OR-об'єднання масок* нав'язує спільну поведінку, тоді як механізми доцільно вмикати окремо.

**Resolution trigger:** — (resolved)

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
| 2026-05-24 | v1.1 — Streaming RollingAccumulator now consumes optional MotionGateConfig from [C_MOT_03_02](./motion_analysis.concept.md#C_MOT_03_02): zone mask for per-pixel blending bypass, global-motion flag for whole-frame bypass. Both independent, default off (zero-change for existing users) |
| 2026-05-24 | v1.2 — Streaming RollingAccumulator now consumes the v1.2 `BlockMotionConfig` / `BlockMaskResult` from [C_MOT_03_02](./motion_analysis.concept.md#C_MOT_03_02). Old `MotionGateConfig` / `ZoneMaskResult` / `GlobalMotionFlag` references replaced. Internal blending purges history per-pixel where the block mask flags motion, so old-position ghosts no longer survive in the buffer. Default still off; global-motion is now subsumed by the same block detector |
| 2026-05-24 | v1.3 — Rolling buffer now retains a parallel `_window_masks` deque of per-frame motion masks (sticky for the buffer's lifetime). Dead-zone for each purge cycle is the union of all in-buffer masks plus the current one — so a block flagged as motion in any of the last `window_size` frames stays purged until its originating mask is FIFO-evicted. Eliminates residual ghosts in `blended` when a block transitions back from motion to static |
| 2026-05-24 | v1.4 — Detector dependency upgraded to [C_MOT v1.3](./motion_analysis.concept.md): EMA-reference detector catches slow sub-threshold drift. No accumulator code change |
| 2026-05-24 | v1.5 — Composite phase for **rolling** strategies (MEAN, WEIGHTED, SUBPIXEL) now uses the buffer-lifetime `dead_zone` as the override mask (not just the current-frame mask). Fixes chroma-EMA ghost in MEAN/WEIGHTED (chroma had τ ≈ 24-frame time constant and was not mask-aware) and subpixel-fusion smearing in SUBPIXEL (purged frames warped to fractional positions → MEAN-fuse blur). Chroma EMA is also mask-aware now. EMA strategy unchanged. Latency-side: buffer purge + composite both switched to `np.copyto` in-place to drop one (H,W,3) float32 alloc per past frame per call |
| 2026-05-27 | v1.6 — Documented the **EMA** streaming accumulation strategy (§3.3): default `StreamAccumulationStrategy`, recursive IIR (`result = α·current + (1−α)·prev`, α=`ema_alpha`=0.3), chroma-aware (luma α, chroma α×0.25), mask-aware state reset, O(1) state vs O(N) rolling buffer. Was implemented in `RollingAccumulator` and contracted in [SP_TAC_02_02] but missing from the concept. Documentation-only — no code/contract change |
| 2026-05-27 | v1.7 — Added **proposed adaptive-threshold EMA gate** (§3.3.1): per-pixel `thr = k·√(a + b·luma)` threshold (read-noise floor + shot — floor `a` keeps the threshold non-zero in shadows where visible noise/low-SNR is worst), `hard`\|`soft` apply modes (config-selected), independent toggle from the block motion-gate. Design forks settled via interview and recorded as [DEC_01](#C_TAC_DEC_01) (new §5 Design Decisions). Proposed — not yet implemented (pending SP_TAC + plan + implement). Also fixed stale §1.2 IS-NOT boundary (streaming rolling/EMA accumulation is now IS; only motion-compensated temporal filtering is IS NOT) |
