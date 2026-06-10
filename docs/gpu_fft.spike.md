# Spike: GPU 2D-FFT — OpenCV capability + ready-made alternatives

> **Status:** concluded
> **Created:** 2026-06-10
> **Updated:** 2026-06-10
> **Author:** claude-session
> **Time-box:** 1 session, ≤10 external sources
> **Scope:** codebase + external
>
> **Target concept:** [C_PO](./pipeline_optimization.concept.md)
> **Serves:** [SP_PO_DEC_05](./pipeline_optimization.sp.md#SP_PO_DEC_05) (GPU FFT implementation for Level 2)
> **Question(s):**
> 1. Чи має OpenCV (зокрема встановлений `opencv-python` 4.11) GPU-реалізацію 2D-FFT — через T-API/UMat (OpenCL) або `cv2.cuda`?
> 2. Якщо ні/обмежено — які готові GPU-FFT рішення є в інших бібліотеках, придатних для стека проєкту (Python 3.11, RTX 2080 Ti, moderngl/wgpu вже в shader_runtime.py)?

## Context

PL_PO Phase 6 (Level 2, GPU-resident pipeline) заблокована відкритим рішенням
SP_PO_DEC_05: як реалізувати 2D-FFT у GPU-resident шляху (Wiener-фільтр і
FFT-фільтри стадій [5]/[7] працюють у частотній області). Варіанти в DEC_05:
(A) ручні Stockham compute-shader проходи, (B) готова GPU-FFT
бібліотека/розширення, (C) fragment-shader render-to-texture. Розробник
запитав: чи дійсно в OpenCV нема GPU 2D-FFT, і якщо нема — які готові
альтернативи існують.

## Exploration Log

### Entry 1 — 2026-06-10 — Локальна перевірка встановленого OpenCV (codebase)

**What was tried / researched:**
Пряма перевірка `opencv-python` 4.11.0 на дев-машині (RTX 2080 Ti):
`cv2.ocl` доступність, `cv2.cuda`, виконання `cv2.dft(UMat)` та бенчмарк
CPU vs OpenCL-шлях на 640×480 / 1080p / 4K (50 ітерацій, `cv2.ocl.finish()`
для синхронізації).

**Findings:**
- **GPU 2D-FFT в OpenCV Є** — через T-API: `cv2.dft(UMat)` диспетчиться в
  OpenCL-кернел (`ocl_dft` у `modules/core/src/dft.cpp`), виконується на
  RTX 2080 Ti. Жодного додаткового коду — той самий виклик, що на CPU.
- `cv2.cuda` модуль присутній у pip-wheel, але **без CUDA-підтримки**
  (`getCudaEnabledDeviceCount() == 0`) — `cv2.cuda.dft` потребує самозбірки
  OpenCV з CUDA + contrib.
- Бенчмарк `cv2.dft` (DFT_COMPLEX_OUTPUT, float32):

  | Розмір | CPU | OpenCL (дані вже в UMat) | OpenCL + upload/readback |
  |--------|-----|--------------------------|--------------------------|
  | 640×480 | 1.82 мс | **0.48 мс** | 2.78 мс |
  | 1920×1080 | 19.26 мс | **4.22 мс** | 7.63 мс |
  | 3840×2160 | 123.67 мс | **2.19 мс** | 58.33 мс |

- Відносна похибка OpenCL vs CPU: ~1e-7..1e-8 — на порядки в межах
  проєктного допуску ≤1e-4 ([SP_PO_05_02]).
- Транзфер домінує на малих кадрах (640×480: roundtrip 2.78 мс > CPU 1.82 мс)
  — підтверджує дизайн Level 2 «1 upload + 1 readback на ланцюг», а не
  per-op транзфери.

**Open questions:**
- Підтримка `mulSpectrums`/`idft` на OpenCL-шляху (Wiener-ланцюг) — Phase 5b
  вже пропускає `dft→mulSpectrums→idft` через UMat, отже так; перевірити
  обмеження розмірів (факторизація) і real/CCS-формати.
- Інтероп OpenCL-UMat ↔ moderngl/wgpu текстури для RESIDENT-ланцюга.

---

### Entry 2 — 2026-06-10 — Зовнішнє дослідження альтернатив (delegated, ~10 джерел)

**What was tried / researched:**
Дослідницький субагент: офіційні репозиторії/доки OpenCV (`dxt.cpp`, OpenCL-кернели),
opencv-python FAQ, pyvkfft/VkFFT, CuPy, torch.fft, gpyfft/clFFT, reikna,
wgpu-екосистема, pyopencl GL-interop.

**Findings:**
- **Обмеження `ocl_dft` (T-API):** 1–2 канали, CV_32F; обидва розміри мають бути
  **2/3/5-smooth** (перевірка проти `getOptimalDFTSize`), інакше — **тихий
  відкат на CPU** (без помилки). `DFT_INVERSE/ROWS/SCALE/COMPLEX_OUTPUT/REAL_OUTPUT`
  підтримуються; `mulSpectrums` має власний OpenCL-кернел (`mulspectrums.cl`),
  `idft` = `dft(DFT_INVERSE)` — увесь Wiener-ланцюг `dft→mulSpectrums→idft`
  лишається на UMat (Phase 5b це вже використовує).
  Стандартні розміри 480/640/1080/1920/2160/3840 — уже smooth, паддінг не потрібен.
  Відома NVIDIA-проблема: на дуже великих розмірностях (~8000×4000)
  `fft_multi_radix_*` кернели падають на компіляції ("too much shared data",
  err -9999) — нижче 4K не зачіпає, але вартий startup self-test.
- **`cv2.cuda.dft`/`createDFT`:** лише в самозбірці OpenCV з CUDA + contrib
  (pip-wheel — CPU-only збірка; у wheel namespace `cv2.cuda` є, функцій dft нема).
  Збірка 1–3 год, прив'язка до версії CUDA — невиправдано, коли OpenCL-шлях
  уже вкладається в бюджет.
- **pyvkfft (VkFFT):** з Python доступні **лише OpenCL і CUDA бекенди** (Vulkan —
  ні), працює на pyopencl/pycuda/cupy масивах. Активно підтримується
  (2025.1.1, MIT), довільні розміри (Rader/Bluestein), точність ~6e-7. Потребує
  окремого pyopencl-контексту; з UMat — лише через копію (cl_mem не експонований).
- **CuPy (cuFFT), torch.fft:** зрілі, але CUDA-only — другий GPU-API, важкі
  залежності (nvidia-* ≳1 ГБ / torch ~2 ГБ), жодного інтеропу з UMat/GL/wgpu.
- **gpyfft/clFFT** — clFFT покинутий; **reikna** — останній реліз 2023; обидва legacy.
- **WGSL FFT для wgpu-py:** підтримуваної бібліотеки **не знайдено** — лише
  JS/Rust експерименти; wgpu-шлях = писати Stockham самому (= варіант A DEC_05).
- **Інтероп:** `cv2.ogl` у pip-wheel порожній (без OpenGL); pyopencl↔GL zero-copy
  технічно можливий (`cl_khr_gl_sharing`), але крихкий і не торкається UMat;
  wgpu/Vulkan з Python не шариться ні з чим. Висновок: **резидентний ланцюг
  має жити в одному GPU-API**; природний дім для FFT-ланцюга — OpenCL/UMat.

---

### Entry 3 — 2026-06-10 — Верифікація тихого CPU-відкату (codebase)

**What was tried / researched:**
Локальний бенчмарк `cv2.dft(UMat)` на smooth 1920×1080 vs non-smooth 1913×1087.

**Findings:**
- 1920×1080 (smooth): 1.8 мс (GPU). 1913×1087 (не-smooth): **73.4 мс** —
  тихий відкат на CPU + прихований транзфер, ~40× штраф без жодної помилки.
- Гард обов'язковий: pad до `getOptimalDFTSize` або assert на вході FFT-стадії.

---

### Entry 4 — 2026-06-10 — Повторний вимір 1080p/4K (pre-commit review follow-up)

**What was tried / researched:**
Рев'юер відзначив аномалію Entry 1: 4K резидентно (2.19 мс) швидше за 1080p
(4.22 мс). Повторний бенчмарк із більшим прогрівом (warmup=10, 3 серії).

**Findings:**
- Аномалія — артефакт недостатнього прогріву: steady-state 1080p ≈ **0.55 мс**,
  4K ≈ **1.8 мс** — масштабування нормальне. Первісні 4.22 мс @1080p включали
  компіляцію OpenCL-кернела першого виклику на новому розмірі.
- Практичний наслідок: startup self-test також виконує роль прогріву кернелів
  цільової роздільності.
- Рішення розробника щодо guard-механізму: **crop** до найбільшого smooth-розміру
  ≤ N (не pad) — кадри з камер стандартних розмірів, нестандартні обрізаються
  (зафіксовано в SP_PO_DEC_05 і PL_PO Phase 6).

---

## Alternatives Considered

| # | Approach | Pros | Cons | Verdict |
|---|----------|------|------|---------|
| 1 | OpenCV T-API `cv2.dft/mulSpectrums/idft` (UMat/OpenCL) | Вже в стеку (Phase 5b), нуль нових залежностей, 4–50× на резидентних даних, точність 1e-7, один API для всіх ops | Лише 2/3/5-smooth розміри (тихий CPU-відкат ×40 — потрібен pad-guard); NVIDIA shared-mem збій на >4K розмірностях | **chosen** (рекомендація для DEC_05 = B) |
| 2 | pyvkfft (VkFFT, OpenCL backend) | Довільні розміри, топ-перф, активний (MIT, 2025) | Окремий pyopencl-контекст; копії на межі з UMat; Vulkan-бекенд з Python недоступний | escalation path (якщо знадобляться довільні розміри/батчі) |
| 3 | Самозбірка OpenCV + CUDA (`cv2.cuda.dft`) | GpuMat-резидентний ланцюг | 1–3 год збірка, CUDA-lock, contrib | rejected |
| 4 | CuPy (cuFFT) / torch.fft | Зрілі, швидкі | CUDA-only другий API, ≳1–2 ГБ залежностей, нуль інтеропу | rejected |
| 5 | gpyfft/clFFT, reikna | OpenCL-нативні | Покинуті (clFFT archived; reikna 2023) | rejected |
| 6 | Ручний Stockham у WGSL/GLSL (DEC_05 варіант A) | Єдиний wgpu/GL-нативний шлях | Готових бібліотек нема; багато коду; ізольований від UMat | rejected (поки OpenCL-шлях вкладається в бюджет) |

## Conclusion

**Verdict:** **GPU 2D-FFT в OpenCV Є** — T-API `cv2.dft(UMat)` диспетчиться в
OpenCL-кернели і на RTX 2080 Ti дає 0.48 мс @640×480 / ~0.55 мс @1080p (резидентно,
steady-state — див. Entry 4) при похибці ~1e-7. Найкращий варіант для DEC_05 —
**B (вбудована реалізація OpenCV)**, з pyvkfft як escalation path.

**Key constraints discovered:**
- Розміри мають бути 2/3/5-smooth, інакше тихий CPU-відкат (~40×, виміряно);
  стандартні відеорозміри smooth, але довільні ROI — ні → обов'язковий guard;
  механізм — crop до smooth-розміру (рішення розробника, Entry 4).
- Транзфер домінує на малих кадрах (roundtrip 2.78 мс > CPU 1.82 мс @640×480) —
  виграш лише за резидентного ланцюга (підтверджує дизайн «1 upload + 1 readback»).
- Інтероп між GPU-API з Python практично відсутній (cv2.ogl порожній у wheel,
  wgpu не шариться) → RESIDENT-ланцюг має жити в одному API; для FFT-стадій
  це OpenCL/UMat, а не moderngl/wgpu з shader_runtime.
- NVIDIA OpenCL: збій компіляції кернела на розмірностях ≳8000 — додати
  startup self-test на цільовій роздільності.

**Recommendations for the concept:**
- Закрити SP_PO_DEC_05 = B: FFT-стадії Level 2 будуються на `cv2.dft/mulSpectrums/idft`
  поверх UMat (фактично — розширення Phase 5b UMat-шляху до резидентного ланцюга),
  а не на compute-shader'ах shader_runtime.
- Наслідок для C_PO Level 2: GPU-resident ланцюг для FFT-важких стадій ([5] Wiener,
  [7] FFT-фільтри) — це **OpenCL/UMat-ланцюг**; shader_runtime (moderngl/wgpu)
  лишається для upscale-шейдерів. Дві резидентні зони, межа фіксується в timing.
- Додати до контракту FFT-стадії: smooth-size guard (crop до smooth-розміру або
  явна помилка) + одноразовий OpenCL dft self-test при старті (заразом прогрів кернелів).
- Явно виключити: ручний WGSL/GLSL FFT (варіант A), CUDA-шляхи (CuPy/torch/самозбірка).

**Artifacts to keep:**
- — (висновки повністю в цьому файлі + skill `gpu-fft-opencv-opencl`)

**Artifacts to discard:**
- Бенчмарк-сніпети виконувались inline (python -c) — нічого чистити.
