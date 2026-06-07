# Adoption Notes: oidn → WebcamUpscale

> **Тип документа:** аналітичний (read-only advisory; **не** є частиною dev-flow gates, не входить у concept→spec→plan pipeline)
> **Джерело:** [/hdd/STORE/ext_repos/oidn](../../../../../../../hdd/STORE/ext_repos/oidn)
> **Концептуальний аналіз джерела:** [oidn.concept.md](../../../../../../../hdd/STORE/ext_repos/oidn.concept.md)
> **Upstream:** https://github.com/RenderKit/oidn.git
> **Аналіз:** 2026-06-05
> **Цільовий проєкт:** WebcamUpscale (`/home/yavfast/Projects/My_projects/WebcamUpscale`)
> **Пов'язані документи цільового проєкту:**
> - [C_WUS — Overall pipeline](../webcam_upscale.concept.md)
> - [C_CAM — Camera Configurator](../camera_configurator.concept.md)
> - [C_PCR — Pre-Correction](../pre_correction.concept.md)
> - [C_TAC — Temporal Accumulation](../temporal_accumulation.concept.md) (зокрема [C_TAC_DEC_01](../temporal_accumulation.concept.md#C_TAC_DEC_01) — adaptive-threshold noise model)
> - [C_SUP — Spatial Upscale](../spatial_upscale.concept.md)
> - [C_FFT — FFT Filters](../fft_filter.concept.md)
> - [C_AIC — AI Correction](../ai_correction.concept.md)
> - [C_PO — Pipeline Optimization](../pipeline_optimization.concept.md) (зокрема [C_PO_03_01_04](../pipeline_optimization.concept.md#C_PO_03_01_04) — мінімізація CPU↔GPU трансферів, [C_PO_03_01_05](../pipeline_optimization.concept.md#C_PO_03_01_05) — запозичення з mpv/libplacebo)

## Мета документа

Зафіксувати, які архітектурні ідеї, патерни та підходи з **Intel Open Image Denoise (OIDN)** мають сенс адаптувати у **WebcamUpscale**, які потребують окремого рішення, а які не застосовні. Документ — **радник**, а не план імплементації. OIDN — це C++ CNN-денойзер для ray-traced зображень; WebcamUpscale — Python-конвеєр super-resolution для статичних сцен з вебкамер. Стек різний, тож запозичуються **концепції та контракти**, а не код.

## Контекст: що вже є в WebcamUpscale

- **8-стадійний опціональний конвеєр** ([C_WUS](../webcam_upscale.concept.md)): Camera → PreCorrection → MotionAnalysis → Accumulation → DeBlur → Upscale → FFTFilter → AICorrection. Кожна стадія незалежно вмикається.
- **Float32 [0,1] RGB-домен** усередині, `to_float32`/`to_uint8` на межах; luma-chroma поділ у деяких стадіях (accumulation α-split 4×, shader/deblur — boost лише по luma).
- **Adaptive-threshold noise model** ([C_TAC_DEC_01](../temporal_accumulation.concept.md#C_TAC_DEC_01)): per-pixel поріг `thr = k·√(a + b·luma)` (read-noise floor + shot) — вже є власна shot/read модель шуму.
- **Neural-стадії як споживачі pretrained-ваг** ([C_SUP_03_01](../spatial_upscale.concept.md#C_SUP_03_01), [C_AIC_01_01](../ai_correction.concept.md#C_AIC_01_01)): Real-ESRGAN / SwinIR / HAT для апскейлу; GENERAL_ENHANCE / DENOISE / FACE_RESTORE / ARTIFACT_REMOVE для корекції. **Не тренують** моделей — лише inference. Ваги вже трактуються як змінні дані.
- **Shader runtime з AUTO-precedence** ([C_SUP_03_01](../spatial_upscale.concept.md#C_SUP_03_01)): `OPENGL_GLSL → VULKAN_WGPU → COMPAT`, adapter seam через `shader_runtime.py`.
- **Pipeline Optimization** ([C_PO](../pipeline_optimization.concept.md)): щойно додано GPU capability query + acceleration-plan resolver (PL_PO Phase 5a), UMat Phase 5b, мінімізація CPU↔GPU трансферів ([C_PO_03_01_04](../pipeline_optimization.concept.md#C_PO_03_01_04)), свідоме запозичення архітектури з mpv/libplacebo ([C_PO_03_01_05](../pipeline_optimization.concept.md#C_PO_03_01_05)).
- **Дві осі виконання:** batch (research/порівняння) та video stream (real-time rolling accumulation) — фактично два режими з різними вимогами якість/затримка.
- **Camera Configurator / Pre-Correction** ([C_CAM](../camera_configurator.concept.md), [C_PCR](../pre_correction.concept.md)): histogram-based адаптивна конфігурація, gamma/white-balance/auto-levels/exposure compensation.
- **Sensor noise pipeline** ([C_SND](../sensor_noise_detection.concept.md)): dark frame, flat-field, hot/dead, banding — фізично-калібрований денойзинг сенсора.

---

## 🎯 Найбільш релевантне (прямі виграші)

### 1. Tiling із полем сприйняття, overlap та alignment

**У source:** концепція «Тайлинг із полем сприйняття» (`oidn.concept.md` §8). Мережа має receptive field (174/202 px); сусідні плитки **перекриваються** на цю величину, а розмір/зсуви кратні 16 px — інакше шви та паддинг-артефакти. Параметри `tileOverlap`, `tileAlignment` експонуються в API. Реалізація: `core/unet_filter.cpp`, `core/tile.h`.

**Чому для WebcamUpscale:** neural-стадії [C_SUP](../spatial_upscale.concept.md) (Real-ESRGAN/SwinIR/HAT — «потребує більше VRAM») та [C_AIC](../ai_correction.concept.md) працюють на повному HR-кадрі. На вебкам-роздільностях ×4 це впирається у VRAM, а наївна порізка дає видимі шви на стиках. Зараз у [C_SUP_01_02](../spatial_upscale.concept.md#C_SUP_01_02) tiling як інваріант **не описаний**. OIDN дає готовий контракт: overlap = функція рецептивного поля моделі, alignment-кратність, in-place підтримка.

**Що взяти:**
- Патерн `Tile{hSrcBegin,wSrcBegin,hDstBegin,wDstBegin,H,W}` + сітка плиток з перекриттям і feather/crop на стиках.
- Правило: `tileOverlap` виводиться з рецептивного поля конкретної моделі (для torch-SR — емпірично виміряти, для bicubic — 0).
- Правило alignment-кратності (наприклад 8/16 px) як вимога до розміру плитки.
- Окремий мінімальний spec-розділ у [SP_SUP](../spatial_upscale.sp.md) / [SP_AIC](../ai_correction.sp.md): `TileConfig{size, overlap, alignment}`.

**Ефект / вартість:** знімає VRAM-обмеження на neural SR/correction для великих кадрів і прибирає швові артефакти. Вартість — **1–2 дні** (генерація сітки + blend на стиках + параметризація на модель).

**Ризик:** зачіпає контракт [C_SUP_04_02](../spatial_upscale.concept.md#C_SUP_04_02) (`UpscaleImage`) і [C_AIC_04_02](../ai_correction.concept.md#C_AIC_04_02) — додається опційний `TileConfig`; за замовчуванням вимкнено (whole-frame), тож zero-change для дрібних кадрів.

### 2. Режими якості (fast / balanced / high) як наскрізний пресет

**У source:** концепція «Режими якості» (`oidn.concept.md` §3). Параметр `quality` (`OIDN_QUALITY_{FAST,BALANCED,HIGH}`) — не сила фільтра, а вибір **іншої моделі** та дефолтів пам'яті. Рекомендація: balanced/fast для інтерактиву, high для final-frame.

**Чому для WebcamUpscale:** проєкт уже має дві фактичні осі — batch (якість) і video stream (затримка), але **немає єдиного декларативного перемикача**, який каскадно налаштовує всі стадії. Зараз кожну стадію треба конфігурувати окремо. Концепція напряму лягає на [C_PO](../pipeline_optimization.concept.md) (acceleration-plan resolver) і [C_WUS](../webcam_upscale.concept.md).

**Що взяти:**
- Глобальний enum `PipelineQuality{FAST, BALANCED, HIGH}` у `PipelineConfig` (`models.py`).
- Resolver, що з якості виводить per-stage дефолти: глибина accumulation, варіант моделі SR/AIC, розмір плитки, чи вмикати DeBlur/FFT, цільовий бюджет пам'яті.
- Stream → default BALANCED/FAST, batch → default HIGH (як рекомендація OIDN).

**Ефект / вартість:** одна ручка для UX і для бенчмарків якість/FPS; узгоджує stream та batch. Вартість — **1–2 дні** (enum + resolver-таблиця, без зміни алгоритмів).

**Ризик:** перетинається з наявними `PipelineMode` / `PipelineStageFlags` (XOR-механізми). Треба вирішити, чи quality — третій ортогональний вимір (рекомендовано), чи пресет, що генерує `PipelineStageFlags`. Дублювання семантики уникати.

### 3. Автоекспозиція як вхідна нормалізація (log-average, key 0.18)

**У source:** концепція «Автоекспозиція» (`oidn.concept.md` §6). `core/autoexposure.h`: біннінг зображення (`maxBinSize=16`), середня **логарифмічна** яскравість, фотографічний ключ `key=0.18`, `eps=1e-8`. Робить мережу інваріантною до абсолютного рівня освітлення.

**Чому для WebcamUpscale:** [C_PCR](../pre_correction.concept.md) вже робить exposure compensation та auto-levels, а [C_CAM](../camera_configurator.concept.md) — histogram-based адаптацію, але OIDN дає **конкретний, дешевий, перевірений** алгоритм (binned log-luminance + key 0.18), який стабільніший за наївне розтягування гістограми й добре нормалізує вхід перед будь-якою наступною ML-стадією. Корисно як preprocessing-нормалізація перед neural SR/AIC (ті моделі чутливі до розподілу яскравості входу).

**Що взяти:**
- Функцію `compute_autoexposure_scale(img, bin=16, key=0.18)` як утиліту в `pre_correction.py` / `utils.py`.
- Патерн «scale-only» нормалізації: масштабувати вхід, не чіпаючи діапазон виходу (повертати scale у метадані для оборотності).

**Ефект / вартість:** стабільніша expo-нормалізація, кращий і передбачуваніший вхід для neural-стадій. Вартість — **кілька годин** (≈30 рядків + інтеграція в [C_PCR](../pre_correction.concept.md)). **Quick win.**

**Ризик:** мінімальний; додаткова опційна функція. Не змінює контракт стадії, якщо вмикається як sub-крок pre-correction.

### 4. Async-виконання з progress-callback та cancellation token

**У source:** концепція «Асинхронне виконання, прогрес і скасування» (`oidn.concept.md` §15). Фільтрація запускається асинхронно, синхронізація явна (`oidnSyncDevice`), а progress-callback **також** скасовує операцію (cancellation token). `core/progress.{h,cpp}`.

**Чому для WebcamUpscale:** конвеєр уже виконується у фонових потоках із SSE-прогресом (`/api/pipeline/status`), а stream має capture/processing threads. Але **скасування** довгих batch-прогонів і коректне переривання stale-обробки при зміні параметрів стріму — слабке місце (правило проєкту: API не блокує, лише старт/стоп фонових задач). OIDN дає чистий патерн: токен скасування, протягнутий через той самий progress-callback.

**Що взяти:**
- `CancellationToken`, який перевіряється між стадіями `run_pipeline` та між плитками (зв'язок з п.1).
- Контракт: progress-callback повертає bool (continue/cancel), як в OIDN.
- У stream: при `/api/stream/update` скасовувати поточний in-flight кадр замість того, щоб чекати.

**Ефект / вартість:** миттєвий відгук на зміну параметрів/скасування, менше марних обчислень. Вартість — **1 день** (токен + чек-поінти; інфраструктура потоків уже є).

**Ризик:** зачіпає `pipeline.py:run_pipeline` та `streaming.py:StreamManager`; треба узгодити з правилом «API ніколи не блокує» — скасування має бути неблокуючим сигналом.

### 5. Передавальна функція як seam обробкового домену

**У source:** концепція «Передавальні функції» (`oidn.concept.md` §5). `core/color.h`: `TransferFunction{Linear, SRGB, PU, Log}` — оборотне перетворення вхід→мережевий домен→вихід; денойзинг відбувається у перцептивно-рівномірному просторі, де помилки розподілені за людським сприйняттям.

**Чому для WebcamUpscale:** проєкт працює у float32 [0,1] і має розкидані по стадіях гамма/luma-операції ([C_PCR](../pre_correction.concept.md) gamma, [C_SUP](../spatial_upscale.concept.md)/DeBlur luma-only boost), але **немає єдиної абстракції «обробкового простору»**. Денойзинг (accumulation, FFT, deblur) у лінійному sRGB-домені — не оптимальний; перцептивний/лог-простір дав би рівномірніший розподіл деталей і шуму. OIDN формалізує це як один seam.

**Що взяти:**
- Адаптер `TransferFunction.forward/inverse` (sRGB / log / PU-подібний), застосовуваний на межах стадії або групи стадій.
- Конвенція: важкі фільтри (accumulation, FFT, deblur) виконуються в обраному перцептивному просторі, на межах — оборотне перетворення.

**Ефект / вартість:** потенційно краща якість денойзингу/деталізації за тих самих алгоритмів. Вартість — **2–4 дні** (адаптер + аудит, де саме його вмикати; потрібен A/B за PSNR/SSIM). Ближче до межі HIGH/MEDIUM через потребу експерименту, але архітектурний виграш (єдиний seam) самодостатній.

**Ризик:** зачіпає кілька стадій; вмикати поетапно й мірити. Webcam здебільшого LDR, тож HDR-специфіка PU обмежено корисна — починати зі sRGB↔linear та log.

---

## 🔧 Середня релевантність (потребує рішення)

### 6. Score-based вибір пристрою (фізичні vs логічні)

**У source:** `oidn.concept.md` §9 — фізичні пристрої з UUID/PCI/score, сортування за score, логічний пристрій на обраному фізичному. `core/context.h`.

**Чому:** [C_PO](../pipeline_optimization.concept.md) уже має GPU capability query + acceleration-plan resolver (Phase 5a). OIDN-патерн score-сортування доступних бекендів формалізує автовибір.

**Що взяти:** «score» для кожного доступного runtime/пристрою (OPENGL/VULKAN/CPU) і детермінований автовибір замість фіксованої precedence `AUTO`.

**Вердикт: відкласти.** Поточна precedence `OPENGL_GLSL → VULKAN_WGPU → COMPAT` ([C_SUP_03_01](../spatial_upscale.concept.md#C_SUP_03_01)) + Phase 5a resolver уже покривають 90% потреби для single-GPU desktop. Повна physical-device модель (UUID/PCI/interop-matching) виправдана лише для multi-GPU, якого сценарій вебкамери не вимагає. Повернутися, якщо з'явиться multi-GPU бенчмаркінг.

### 7. Бюджет пам'яті (`maxMemoryMB`) + спільна арена буферів

**У source:** `oidn.concept.md` §13 — `ArenaPlanner` перевикористовує тимчасові тензори за часом життя; `maxMemoryMB` обмежує пам'ять ціною швидкості; фільтри на одному пристрої ділять майже всю пам'ять. `core/arena_planner.{h,cpp}`, `core/arena.{h,cpp}`.

**Чому:** [C_PO_03_01_04](../pipeline_optimization.concept.md#C_PO_03_01_04) (мінімізація трансферів) + UMat Phase 5b працюють у тому ж напрямку. Спільний пул GPU-буферів (UMat) між стадіями замість per-stage алокацій зменшив би тиск на VRAM і фрагментацію.

**Що взяти:** пул/арена перевикористовуваних UMat-буферів між стадіями конвеєра; опційний `max_memory_mb` бюджет, що деградує до CPU/менших плиток.

**Вердикт: взяти частково (узгодити з C_PO).** Спільний UMat-пул — корисний для stream (повторювані кадри однакового розміру). Повноцінний lifetime-планувальник арени як в OIDN — overkill для ~8 стадій; достатньо простого LRU-пулу за (shape, dtype). Винести як підпункт у [C_PO](../pipeline_optimization.concept.md), бо це його скоуп.

### 8. Вибір спеціалізованої моделі за наявними входами

**У source:** `oidn.concept.md` §4 — матриця моделей (`hdr_alb_nrm`, `ldr_calb_cnrm`, …); фільтр на `commit()` сам обирає ваги за фактичним набором входів і параметрів.

**Чому:** [C_AIC](../ai_correction.concept.md) має 4 типи моделей (GENERAL_ENHANCE/DENOISE/FACE_RESTORE/ARTIFACT_REMOVE), [C_SUP](../spatial_upscale.concept.md) — 3 neural backends. Зараз вибір моделі — ручний параметр.

**Що взяти:** auto-resolver «контекст → модель»: за scene analysis (noise level, наявність облич, рівень артефактів попередніх стадій) обирати тип AIC-моделі та scale SR.

**Вердикт: відкласти.** Концептуально приваблива авто-маршрутизація, але WebcamUpscale — research-прототип, де ручний вибір моделі для порівнянь **бажаний** (контрольований експеримент). Авто-resolver сховав би змінну досліджень. Повернутися, коли стадії стабілізуються і знадобиться «one-click» режим (зв'язок з п.2 quality-пресетами).

### 9. Плагінна реєстрація бекендів (factory + self-registration)

**У source:** `oidn.concept.md` §10 — кожен бекенд пристрою = окремий модуль, що сам реєструє фабрику в `Context`; ядро знає лише абстракцію. `core/context.h`, `core/module.{h,cpp}`, `devices/*`.

**Чому:** `shader_runtime.py` уже adapter seam із runtime-вибором; інтерес проєкту до pluggable-архітектури (skill `solid-architecture`). Реєстрова фабрика формалізувала б додавання нових SR/AIC/shader-бекендів без правок ядра.

**Що взяти:** реєстр бекендів (decorator/entry-point registration) для методів upscale/AI/shader замість explicit if-routing у [C_SUP_04_02](../spatial_upscale.concept.md#C_SUP_04_02).

**Вердикт: взяти (легка версія).** Простий registry-dict із декоратором `@register_backend("REAL_ESRGAN")` прибирає if-ланцюги маршрутизації й узгоджується з SOLID-напрямком. Повна модульна dynamic-load система (як OIDN .so-модулі) — надлишок для Python-моноліту. Малий скоуп, висока чистота — кандидат на quick win, але потребує рішення про межі реєстру.

---

## ❌ Менш релевантне / не брати

| Ідея з oidn | Причина не брати |
|-------------|------------------|
| Feature-guided денойзинг (albedo/normal) — §1 | Вебкамера не дає geometry-буферів сцени; немає рендера, що «знає» albedo/нормалі. Прямий аналог відсутній (див. натомість «Похідні ідеї» — проксі-гайд). |
| Префільтрація aux + `cleanAux` — §2 | Похідне від feature-буферів, яких немає. |
| `inputScale` / прив'язка до фізичних cd/m² — §7 | Вебкамера не фотометрично калібрована; фізичні одиниці яскравості недоступні й не потрібні. |
| Engine/Op/Graph як власний граф інференсу — §11 | WebcamUpscale використовує готові OpenCV/PyTorch; будувати власний граф-двигун — поза scope і дублює фреймворки. |
| Operator fusion (Conv+activation) — §12 | Оптимізація рівня власних ядер; неактуально для бібліотечного inference. |
| TZA — власний формат архіву ваг — §16 | Ваги вже трактуються як змінні дані через pretrained-чекпойнти PyTorch; власний формат не дає виграшу. |
| Тренувальний тулкіт / відкритий цикл донавчання — §17 | Поза scope: проєкт явно лише споживає pretrained-моделі ([C_AIC_01_01](../ai_correction.concept.md#C_AIC_01_01)); для статичних вебкам-сцен немає чистого ground-truth-датасету для навчання. |
| Zero-copy interop з Vulkan/DX12 (external buffers/semaphores) — частина §14 | Імпорт ресурсів графічних API — для рендер-конвеєрів; вебкам-кадр приходить через V4L2/OpenCV, не з GPU-рендера. Тримання даних device-resident між стадіями (інша частина §14) вже покрито [C_PO_03_01_04](../pipeline_optimization.concept.md#C_PO_03_01_04). |

---

## 💡 Похідні ідеї (синтез)

- **Проксі-гайд замість feature-буферів.**
  **Inspired by:** §1 (feature-guided denoising) + §2 (prefiltering/cleanAux) з oidn; прогалина — у WebcamUpscale немає albedo/normal.
  **Чому цікаво:** для статичної сцени сильно накопичений/денойзений кадр ([C_TAC](../temporal_accumulation.concept.md)) — це майже «clean guide», аналог чистого aux. Його можна подавати як edge/structure-орієнтир у DeBlur, FFT або neural-correction (joint-bilateral / guided filter), щоб зберігати справжню структуру й давити шум — той самий принцип, що в OIDN, але гайд народжується з temporal-накопичення, а не з рендера.
  **Що вимагає:** експеримент — guided-filter або guidance-канал на вхід AIC; виміряти PSNR/SSIM проти базового. Невідомо, чи дасть виграш понад уже сильний accumulation.

- **Наскрізний quality-пресет, що каскадує в усі стадії.**
  **Inspired by:** §3 (quality modes) + §4 (model matrix) з oidn.
  **Чому цікаво:** об'єднує п.2 і п.8 — одна ручка `FAST/BALANCED/HIGH` детермінує і вибір моделі, і tile size, і глибину accumulation, і бюджет пам'яті, мапуючи stream→fast, batch→high.
  **Що вимагає:** таблиця-resolver quality→per-stage-config; рішення, як співіснує з `PipelineMode`/`PipelineStageFlags`.

- **Перцептивний обробковий простір для денойз-стадій.**
  **Inspired by:** §5 (transfer functions) + власна shot/read noise-модель [C_TAC_DEC_01](../temporal_accumulation.concept.md#C_TAC_DEC_01).
  **Чому цікаво:** поріг `thr=k·√(a+b·luma)` уже визнає, що шум залежить від яскравості. Якщо виконувати accumulation/FFT у variance-stabilizing просторі (Anscombe / log), шум стає ~однорідним і простіші лінійні фільтри працюють краще — концептуальний місток між OIDN transfer-function та власною noise-моделлю проєкту.
  **Що вимагає:** прототип Anscombe-трансформи навколо accumulation; A/B за SSIM на реальних shot-noise кадрах.

- **Memory-budget-aware деградація конвеєра.**
  **Inspired by:** §13 (`maxMemoryMB`) з oidn + [C_PO](../pipeline_optimization.concept.md).
  **Чому цікаво:** замість падіння з OOM на ×4 neural SR — graceful degradation: при перевищенні бюджету автоматично зменшувати tile size або відкочуватися COMPAT/CPU, як OIDN торгує пам'ять за швидкість.
  **Що вимагає:** хук бюджету в acceleration-plan resolver (Phase 5a); зв'язок з tiling (п.1).

---

## 📋 Рекомендований порядок дій

| # | Зміна | Файли | Рекомендована phase | Estimate |
|---|-------|-------|---------------------|----------|
| 1 | **Autoexposure-нормалізація** (log-average, key 0.18) | `pre_correction.py`, `utils.py`, [SP_PCR](../pre_correction.sp.md) | C_PCR sub-feature | ~кілька годин (quick win) |
| 2 | **Легкий backend-registry** (decorator замість if-routing) | `upscale.py`, `ai_correction.py`, `shader_runtime.py` | C_SUP/C_AIC refactor | 0.5–1 день |
| 3 | **Tiling з overlap+alignment** для neural SR/AIC | `upscale.py`, `ai_correction.py`, [SP_SUP](../spatial_upscale.sp.md), [SP_AIC](../ai_correction.sp.md) | C_SUP / C_AIC phase | 1–2 дні |
| 4 | **Quality-пресет** (FAST/BALANCED/HIGH) наскрізний | `models.py` (`PipelineConfig`), `pipeline.py`, [C_PO](../pipeline_optimization.concept.md) | C_PO / C_WUS phase | 1–2 дні |
| 5 | **Cancellation token** через progress-callback | `pipeline.py`, `streaming.py`, `api.py` | C_PO / streaming phase | ~1 день |
| 6 | **Спільний UMat-пул буферів** між стадіями | `pipeline.py`, [C_PO](../pipeline_optimization.concept.md) | C_PO phase | 1–2 дні |
| 7 | **Transfer-function seam** (обробковий простір) | `pipeline.py`, `accumulation.py`, `fft_filter.py`, `restoration.py` | потребує A/B-експерименту | 2–4 дні |

**Блокери та залежності:**
- #3 (tiling) — передумова для коректного бюджету пам'яті у #6 та для memory-degradation (похідна ідея) і логічно передує #4 (tile size — частина quality-пресету).
- #4 (quality-пресет) спирається на #2 (registry полегшує вибір моделі-варіанту) і на #3 (tile size як параметр якості).
- #5 (cancellation) узгодити з правилом проєкту «API ніколи не блокує» — сигнал має бути неблокуючим.
- #7 (transfer-function) — не починати без A/B-метрик; найбільша невизначеність ефекту, тож останнім.
- Найдешевший і безризиковий вхід — **#1 (autoexposure)**, рекомендований як перший крок.

---

## Джерела

- Проєкт: [/hdd/STORE/ext_repos/oidn](../../../../../../../hdd/STORE/ext_repos/oidn) — ключові файли: `doc/api.md`, `core/unet_filter.{h,cpp}`, `core/color.h`, `core/autoexposure.h`, `core/tile.h`, `core/context.h`, `core/graph.h`, `core/arena_planner.h`
- Концептуальний аналіз: [oidn.concept.md](../../../../../../../hdd/STORE/ext_repos/oidn.concept.md)
- Документи цільового проєкту: [C_WUS](../webcam_upscale.concept.md), [C_CAM](../camera_configurator.concept.md), [C_PCR](../pre_correction.concept.md), [C_TAC](../temporal_accumulation.concept.md), [C_SUP](../spatial_upscale.concept.md), [C_FFT](../fft_filter.concept.md), [C_AIC](../ai_correction.concept.md), [C_PO](../pipeline_optimization.concept.md)
- Upstream: https://github.com/RenderKit/oidn.git

## Changelog

- 2026-06-05: початковий adoption-документ. 5 HIGH-концепцій (tiling, quality-modes, autoexposure, async/cancellation, transfer-function seam), 4 MEDIUM з вердиктами, 7 LOW, 4 похідні ідеї. Джерело — oidn.concept.md @ f7ae1bf.
