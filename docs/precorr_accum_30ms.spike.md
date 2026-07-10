# Spike: pre-correction + accumulation ≤ 30 мс/кадр на i5-6300U

| Field | Value |
|-------|-------|
| **Status** | concluded |
| **Created** | 2026-07-10 |
| **Concluded** | 2026-07-10 |
| **Mode** | single |
| **Scope** | codebase + prototype (локальне профілювання на цільовому залізі) |
| **Time-box** | 1 сесія (дотримано) |
| **Target concept** | [C_PO](./pipeline_optimization.concept.md) (стрім-вісь §3.1.9–3.1.11) |
| **Requested by** | developer, 2026-07-10 |

## Контекст

Нова dev-машина: **i5-6300U (2C/4T, AVX2), Intel HD 520 (GPU-виграшу немає: dft 1.06×)**.
Live-вимір 2026-07-10 @640×480: pre_correction ≈ **47 мс** (noise-стадія ВИМКНЕНА —
чисті WB+gamma+auto-levels+tone), accumulation (EMA α=0.1, adaptive HARD) ≈ **29 мс**.
Разом ≈ 76 мс/кадр → 11 fps обробки при 30 fps камери. Бюджет 30 fps = 33 мс/кадр;
ціль — **обидві стадії разом ≤ 30 мс**. In-process (без конкуренції з capture/MJPEG
потоками) той самий код = 33+18 = 50 мс: live-числа роздуті ~×1.5 тред-конкуренцією
на 2 ядрах — це очікуваний множник для оцінки live-ефекту оптимізацій.

## Питання → Вердикти

**Q1. Куди йдуть 47 мс pre-correction?**
Розклад (in-process 33 мс): **два numpy channel-broadcast множення = 19.3 мс (~60%)** —
WB apply `result *= gains[None,None,:]` = 11.75 мс і tone-gain apply
`result *= gain[...,None]` = 7.53 мс; далі `_lut_map` 3.1 мс, redundant to_float32
clip-copy 1.0 мс, luma dot 0.9 мс, levels 2.6 мс, overflow scan + clip 1.2 мс,
estimation на subsample — копійки (0.8 мс разом). **Spot-check підтверджено окремо:
numpy broadcast 13.1 мс vs `cv2.multiply` 1.9 мс, біт-у-біт ідентично** (numpy 2.5).

**Q2. Куди йдуть 29 мс EMA-акумуляції?**
Block-motion детектор у live-конфігу **вимкнений** (припущення спростовано) — це чиста
adaptive-HARD EMA (in-process 17.5–26 мс): adaptive gain (sqrt+abs+cmp+astype) 4.1 мс,
per-pixel-alpha бленди numpy 7.7 мс, a_eff масиви 1.3 мс, merge+YCrCb→RGB+clip 3.5 мс,
RGB→YCrCb 1.0 мс, redundant to_float32 1.4 мс. HARD-гейт бінарний, але реалізований
per-pixel-alpha арифметикою — математично еквівалентний скалярному `cv2.addWeighted`
+ `cv2.copyTo(mask)` (~3.7 мс замість ~13).

**Q3. Які важелі зводять суму ≤30 мс?**
Config-only **не досягає** цілі (best `param_sample_step=16` ≈ 46 мс in-process ≈ 70 live).
Досягають код-зміни класу «swap примітивів, вихід точний»:

| Комбо | In-process | Оцінка live (×1.5) | Відхилення виходу |
|-------|-----------|--------------------|--------------------|
| Baseline | 50.1 мс | ~76 (збігається з виміром) | — |
| **A: cv2-примітиви** (WB/tone через cv2.multiply/merge, squared-compare гейт без sqrt, scalar addWeighted+copyTo, np.take LUT, зняті 2 redundant clip-copy) | **24.4 мс** | ~35 — на межі | precorr **0 (біт-у-біт)**; accum 5.4e-7 @20 кадрів |
| **B: A + uint8-LUT фолд WB у вхідну конверсію + param-reuse кожні 4 кадри** | **19.3 мс** | **~29 — ціль досягнута** | 1.2e-7; стейл параметрів ≤3 кадри, re-lock on scene_change |

## Exploration Log (ключові знахідки)

- **numpy 2.5 broadcast-pathology:** множення (H,W,3)×(3,) і (H,W)→(H,W,1)-gain у
  5–7× повільніші за еквівалентні cv2-примітиви; біт-у-біт замінні. Найбільший
  окремий важіль: ~16 мс безкоштовно (pre_correction.py:131, :193).
- **3 повнокадрові float-конверсії/кадр:** to_float32 на вході циклу (потрібна) +
  redundant clip-copy у pre_correct_image (1.0 мс) + у accumulator.update (1.4 мс).
- **param_smoothing/кеші Phase 7 неактивні в live:** UI не шле `param_smoothing`/
  `param_sample_step` → дефолти 0.0/8; throttle оцінки існує ЛИШЕ для defect
  detection (noise off) — WB/tone/levels оцінюються щокадру (втім, оцінка на
  subsample дешева: ~0.8 мс; справжня вартість — apply).
- **Спростовано:** cv2 threads 4→2 (нуль різниці — 2 фізядра насичені), float16
  (20× повільніше), RGB-EMA без YCrCb (повільніше + втрата 4× chroma-denoise),
  повний uint8-LUT ланцюг (tone = luma-gain, по-канальний LUT не виражає:
  max|Δ|=0.55 — reject за lut-perf-safety; ЧАСТКОВИЙ фолд WB у LUT — валідний, 1.2e-7).
- **Fallback-датапойнт:** 480×360 (з INTER_AREA) — baseline 30.1 мс, оптимізований 20.4.

## Alternatives Considered

| Підхід | Виграш | Вердикт |
|--------|--------|---------|
| cv2-примітиви замість numpy broadcast (A) | ~26 мс, вихід точний | **Рекомендовано, перший інкремент** |
| uint8-LUT фолд WB + param-reuse N=4 (B) | ще ~5 мс | Рекомендовано слідом (headroom під live-конкуренцію) |
| Config-only (sample_step 16/32) | 3–4 мс, видиме відхилення 0.03–0.06 | Недостатньо, не варте деградації |
| Повний uint8-LUT ланцюг | ~31 мс | **Reject**: tone не виражається по-канальним LUT (Δ=0.55) |
| RGB-EMA / luma-only EMA / accumulateWeighted | різне | Reject/last-resort: втрачають chroma-denoise або гейт |
| float16, threads tuning | — | Мертві (виміряно) |
| Даунскейл 480×360 | до 20.4 мс | Fallback, якщо A+B не вистачить live |

## Conclusion

**Вердикт: ціль ≤30 мс/кадр досяжна кодом класу «біт-точний swap примітивів» (COMBO A+B),
config-only — недосяжна.** Ключова причина повільності на цій машині — не архітектура
стадій, а numpy-broadcast-примітиви на гарячому шляху, які на 2-ядерному CPU коштують
5–7× дорожче cv2-еквівалентів. Рекомендація для C_PO: інкремент «CPU-примітиви
pre-correction/accumulation» (COMBO A — вихід біт-у-біт, жодних змін семантики чи
конфігів; потім B — LUT-фолд + param-reuse, opt-in за конвенцією DEC_06).
Гейт при імплементації: побудований бенчмарк-набір відтворити як регресійний
(біт-точність A обов'язкова).

- **Артефакти discard:** bench-скрипти в scratchpad (`bench_common/baseline/primitives/levers/final/accum_v3.py`) — прототип `OptEMAv3` НЕ переносити в прод як є, реімплементувати за спекою.
- **Durable у rules:** `numpy-broadcast-vs-cv2-primitives` (should) — див. `.dev_flow/rules/`.
- **Змінені очікування:** live-множник ×1.5 тред-конкуренції на 2C/4T — враховувати при оцінці будь-яких live-ефектів на цій машині.

## Changelog

| Date | Change |
|------|--------|
| 2026-07-10 | Spike framed, профілювання делеговано, конкладено за одну сесію |
| 2026-07-10 | COMBO A(+take/consume_input) імплементовано як C_PO-інкремент: live precorr 16 мс + accum 11 мс, fps 29.8 = camera fps — ціль ≤30 мс досягнута; COMBO B не знадобився (лишається в беклозі) |
