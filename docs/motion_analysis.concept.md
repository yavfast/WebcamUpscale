# Motion Analysis (Motion-Aware ROI)  {#C_MOT}

> **Code:** C_MOT
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-24 (v1.3 — detector tracks scene via self-maintained EMA reference; catches slow sub-threshold drift that previous-frame-only diff missed)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** low
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_MOT](./motion_analysis.sp.md)
> **Plan:** [motion_analysis.plan.md](./motion_analysis.plan.md)
>
> Аналіз руху між кадрами з класифікацією типу та виділенням спільного регіону для адаптивного накопичення.

## 1. Philosophy  {#C_MOT_01}

### 1.1. Core Principle  {#C_MOT_01_01}

Замість бінарного рішення «статична / нестатична сцена» Motion Analyzer
класифікує тип руху і адаптує поведінку піпелайну. Це дозволяє максимально
використовувати кадри навіть при наявності руху — глобальні зсуви камери
(вібрація) перетворюються на корисну інформацію для субпіксельної реконструкції,
а локальний рух об'єктів ізолюється маскою, залишаючи статичний фон доступним
для накопичення.

Градація SHIFTED дозволяє використовувати кадри з мікро-зміщеннями, які
раніше відкидались, збільшуючи ефективну кількість кадрів для накопичення.
Для MFSR-режиму ці зміщення є не артефактом, а корисною інформацією —
різниця в субпіксельній позиції дає додаткову просторову інформацію.

Поріг калібрується з урахуванням рівня шуму камери.

### 1.2. Design Constraints  {#C_MOT_01_02}

**Scope:**

| IS | IS NOT |
|----|--------|
| Класифікація руху між парою кадрів (STATIC / SHIFTED / LOCAL_MOTION) — batch | Трекінг об'єктів або оптичний потік |
| Оцінка глобального зміщення через phase correlation | Стабілізація відео (warp/transform) |
| Побудова маски статичних пікселів для LOCAL_MOTION | Сегментація або розпізнавання об'єктів |
| Визначення overlap ROI при глобальному зсуві | Компенсація перспективних спотворень |
| **Стрімінговий block-motion-gate**: блочна frame-diff маска (grayscale + blur + downscale + block MAD), що вимикає акумулятор у блоках з суттєвими змінами | Pixel-perfect маски, навчена фонова модель, тіні; для streaming достатньо приблизних зон руху на грубій блочній сітці |

**Rollback strategy:** При помилці phase correlation або неможливості класифікації —
fallback до LOCAL_MOTION з побудовою маски статичних пікселів через попіксельну
різницю. У streaming-режимі block-detector завжди доступний (чиста NumPy + OpenCV
core) — fallback-механізмів не потрібно.

## 2. Domain Model  {#C_MOT_02}

### 2.1. Key Entities  {#C_MOT_02_01}

| Entity | Spec reference | Description |
|--------|---------------|-------------|
| Frame | [SP_WUS_01_01](./webcam_upscale.sp.md#SP_WUS_01_01) | Вхідний кадр зображення |
| MotionResult | [SP_MOT_01_01](./motion_analysis.sp.md#SP_MOT_01_01) | Результат **batch** аналізу руху з класифікацією, зміщенням або маскою |
| BlockMotionConfig | [SP_MOT_01_02](./motion_analysis.sp.md#SP_MOT_01_02) | Конфігурація **streaming** block-motion-gate (block-diff детектор, опціональний) |
| BlockMaskResult | [SP_MOT_01_03](./motion_analysis.sp.md#SP_MOT_01_03) | Streaming per-frame блочна маска (True=motion-block, False=static-block) |

## 3. Mechanisms  {#C_MOT_03}

### 3.1. Core Algorithm  {#C_MOT_03_01}

Motion Analyzer приймає два кадри та класифікує тип руху між ними:

```
Frame A, Frame B
       │
       ▼
  Compute global metric (MAE / SSIM)
       │
  ┌────┴──────────────┐
  │ score < threshold  │ score ≥ threshold
  │ (static)           │ (motion detected)
  ▼                    ▼
  STATIC          Estimate displacement
  (use full       (phase correlation /
   frame)          feature matching)
                       │
                  ┌────┴─────────────┐
                  │ displacement      │ displacement
                  │ is global shift   │ is complex/local
                  ▼                   ▼
             SHIFTED              LOCAL_MOTION
             Crop overlap ROI     Build static pixel mask
             Align & accumulate   Accumulate only masked pixels
```

**Три класи результату:**
- **STATIC** — різниця в межах порогу. Кадри використовуються повністю.
- **SHIFTED** — глобальний зсув камери (вібрація, легкий нахил). Вектор
  зміщення (dx, dy) оцінюється через phase correlation або feature matching.
  Спільний регіон (overlap ROI) вирізається з обох кадрів, вирівнюється
  та передається в Temporal Accumulator.
- **LOCAL_MOTION** — локальний рух об'єктів у сцені (людина пройшла, щось
  впало). Статичні пікселі визначаються порогуванням абсолютної різниці
  кадрів. Маска статичних пікселів передається в Accumulator, який
  накопичує лише замасковану область.

### 3.2. Streaming Block-Motion Gate  {#C_MOT_03_02}

Stream-режим використовує простий блочний frame-diff детектор замість batch `analyze_motion`,
оскільки кадри приходять одиночно і phase correlation на кожній парі надто дорогий.

**Мотивація.** Етап акумулятора уточнює значення пікселів на статичних кадрах
(гасить шум, тепловий дрейф). Якщо у регіоні відбулася суттєва зміна між кадрами —
акумулятор там перетворюється на джерело привидів та смугів. Завдання детектора:
**виявити блоки, де поточний кадр суттєво відхилився від стабільної моделі сцени, і
тимчасово відключити акумулятор у цих блоках** — там показуємо raw поточний кадр.

**Ключова деталь (v1.3): EMA-reference замість попереднього кадру.**
Версія v1.2 порівнювала поточний кадр із попереднім — це не помічало **повільний
sub-threshold дрейф** (наприклад, мікро-вібрація камери на 0.5 px/frame). Per-frame
diff залишався під порогом, але після N кадрів накопичений зсув призводив до
ghost-смугів у акумуляторі. У v1.3 детектор тримає власний `small_ref` —
експоненційну середню сцени на downscaled-grayscale-роздільності. Кожен новий
кадр порівнюється з цим референсом, а не з попереднім кадром. Будь-який
кумулятивний дрейф рано чи пізно перевищує threshold і вмикає маску, перш ніж
встигне зіпсувати акумулятор.

**Алгоритм (per-frame, stateful):**

```
current frame (RGB uint8)
   │
   ▼ cvtColor → grayscale
   ▼ GaussianBlur (σ ≈ 1.0)  → давить сенсорний шум
   ▼ resize (1/D, INTER_AREA)  → коарсенюємо
small_curr (uint8 Hs × Ws)
   │
   ▼ diff = |small_curr − small_ref|     (float32 — ref у float32)
   ▼ block_mean = resize(diff, INTER_AREA) — exact per-block mean
block_diff  (Hb × Wb)
   │
   ▼ block_mask = block_diff > diff_threshold
   ▼ (default) dilate ±1 block → запобігає leakage руху у сусідній static-блок
   ▼ upscale NEAREST → full H × W bool mask
BlockMaskResult
   │
   ▼ update small_ref:
   ▼   motion blocks → small_ref ← small_curr (hard reset)
   ▼   static blocks → small_ref ← (1−α)·small_ref + α·small_curr (EMA, α = ref_alpha)
```

**Чому це працює, при цьому залишаючись простим:**
- Self-maintained reference: жодних зовнішніх backgrounds models, KNN, MOG2 —
  лише експоненційна середня самого детектора на ~640×360 / 4² ≈ 14 КБ float32.
- Reference адаптивний: повільні зміни освітлення поступово вплітаються у ref
  (через ref_alpha) і не вмикають моtion. Різкі зміни (рух) залишаються видимими.
- Hard-reset у motion-блоках: коли блок повернувся до static, ref уже містить
  свіже значення, тому немає «трупа» старої сцени що повільно затухає.
- Кумулятивний дрейф ловиться: 0.5 px/frame на 8-px блоці перевищить threshold
  десь через 5-10 кадрів — раніше, ніж акумулятор з window=6 встигне записати
  ghost-смугу.
- Один параметр якості (`diff_threshold`), один швидкості адаптації (`ref_alpha`),
  один продуктивності (`downscale`), один гранулярності (`block_size`) — користувач
  легко відчуває їх вплив.
- Глобальний рух (вся сцена змінилася) природно покривається тим самим механізмом:
  усі блоки маркуються як motion → весь кадр падає на raw → акумулятор не «розливає»
  зміщений вміст. Окремий global-shift детектор не потрібен.
- Чиста NumPy + OpenCV core (cvtColor, GaussianBlur, resize, absdiff, dilate) —
  залежність від `opencv-contrib-python` зникає.

**Поведінкові гарантії:**
- Детектор опціональний (`enabled=False` за замовчуванням) — нульова зміна поведінки
  для існуючих користувачів.
- На першому кадрі `small_ref` ініціалізується поточним кадром → детектор повертає
  порожню маску (без motion). `is_warmup=True` повертається лише для першого кадру.
- `dilate_blocks` default = 1 — мінімальна дилатація на один блок пом'якшує
  block-boundary leakage (рух перетинає межу блока, half-static-half-motion).
- Якість не претендує на pixel-perfect: задача — поправити дуже погане
  зображення. Залишкові артефакти (дрібний flicker, плавна зміна освітлення що
  стрибково «провалиться» в motion на одному кадрі) — допустимі trade-off.

### 3.3. Edge Cases  {#C_MOT_03_03}

| Scenario | Behaviour |
|----------|-----------|
| Глобальний зсув камери (вібрація) | Motion Analyzer класифікує як SHIFTED, оцінює зміщення, вирізає overlap ROI. Accumulator працює з вирівняними кропами |
| Локальний рух об'єкта у сцені | Motion Analyzer класифікує як LOCAL_MOTION, будує маску статичних пікселів. Accumulator накопичує лише замасковані пікселі |
| Overlap ROI занадто малий після зсуву | Якщо спільний регіон < 50% від вихідного кадру — кадр відкидається (недостатньо overlap для корисного накопичення) |
| Субпіксельне зміщення відсутнє (камера ідеально стабільна) | MFSR не дає виграшу; temporal averaging все ще зменшує шум |

## 4. Integration Points  {#C_MOT_04}

### 4.1. Dependencies  {#C_MOT_04_01}

| Dependency | Purpose |
|-----------|---------|
| OpenCV (`cv2.phaseCorrelate`) | Оцінка глобального зміщення через phase correlation |
| NumPy | Обчислення MAE, попіксельних різниць, масок |
| scikit-image (`skimage.metrics`) | Обчислення SSIM |

### 4.2. API Surface  {#C_MOT_04_02}

**Batch contract** (існуючий): **AnalyzeMotion** — приймає два кадри, поріг та метод,
повертає MotionResult з класифікацією, зміщенням або маскою.
Детальна специфікація: [SP_MOT_02_01](./motion_analysis.sp.md#SP_MOT_02_01).

**Streaming contract** (оновлено у v1.2):
- **CreateBlockMotionDetector** — фабрика per-stream stateful блочного frame-diff
  детектора. Отримує кадри одиночно та повертає блочну маску руху, апсемпльовану
  до повного розміру. Детальна специфікація: [SP_MOT_02_02](./motion_analysis.sp.md#SP_MOT_02_02).

Streaming-детектор опціональний — за замовчуванням `enabled=False`: існуюча поведінка
streaming-акумулятора зберігається для існуючих користувачів.

### 4.3. Relationship to Other Stages  {#C_MOT_04_03}

```
Batch:
[1] Capture → [2] Pre-Correction → [3] Motion Analysis → [4] Temporal Accumulation
                                          ▲                        │
                                          │                        ▼
                                     frame pairs            accumulated image
                                     від capture            → [5] DeBlur

Streaming (per-frame):
[1] Capture (stream) → [3] BlockMotionDetector (optional) → [4] RollingAccumulator
                                  │                                  ▲
                                  │ BlockMaskResult ─────────────────┘
                                  ▼
                             per-stream state
                             (small_ref — EMA reference at downscaled gray)
```

- **Batch вхід:** пари кадрів від етапу Capture [1] (після опціональної Pre-Correction [2])
- **Batch вихід:** MotionResult з класифікацією для кожної пари кадрів:
  - STATIC — кадри передаються повністю в Temporal Accumulation [4]
  - SHIFTED — overlap ROI та зміщення передаються в [4] для вирівняного накопичення
  - LOCAL_MOTION — маска статичних пікселів передається в [4] для mask-aware накопичення
- **Streaming вхід:** одиночні кадри від CameraService (через streaming.py)
- **Streaming вихід:** опціональний `BlockMaskResult` (boolean mask H×W) для кожного
  кадру, який [4] RollingAccumulator споживає: motion-блоки беруться з raw поточного
  кадру, static-блоки бленяться нормально базовою стратегією.
- **Зв'язок із [4] Temporal Accumulation:** Motion Analysis визначає, у яких регіонах
  безпечно накопичувати. Accumulator використовує MotionResult (batch) або
  BlockMaskResult (streaming) для адаптації стратегії.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
| 2026-05-24 | v1.1 — Added Streaming Motion Gate: per-stream stateful zone detector (MOG2/KNN/GMG/LSBP/CNT/GSOC) and independent global-shift detector (PHASE_CORRELATE / MAE). Both optional, default off. Drives RollingAccumulator's mask-aware blending and per-frame bypass |
| 2026-05-24 | v1.2 — **Replaced** zone bg-subtractor stack (MOG2/KNN/GMG/LSBP/CNT/GSOC) and the separate global-shift detector with a single, simple block frame-diff detector (`BlockMotionDetector`). Removed `MotionGateConfig`, `ZoneMaskResult`, `GlobalMotionFlag`; introduced `BlockMotionConfig`, `BlockMaskResult`. Drops dependency on `opencv-contrib-python`. The new detector compares the current grayscale-blurred-downscaled frame to the previous one block-by-block; blocks above a threshold bypass the accumulator. Global-shift case is naturally covered (all blocks fire). Trade-off: rough block boundaries are acceptable per task framing ("дуже погане зображення зробити щось краще") |
| 2026-05-24 | v1.3 — Reference upgraded from "previous frame" to a self-maintained EMA (`small_ref`). Static blocks slowly track scene via α=`ref_alpha` (default 0.1); motion blocks hard-reset ref to current. Root-cause fix for residual accumulator ghosting: previous-frame-only diff missed slow sub-threshold drift (camera vibration, hand-held subject) — the new EMA reference catches kumulative drift before it pollutes the accumulator buffer. Default `dilate_blocks` raised 0 → 1 to suppress block-boundary leakage |
