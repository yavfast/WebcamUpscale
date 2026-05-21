# Implementation Plan: Webcam Image Upscale  {#PL_WUS}

> **Code:** PL_WUS
> **Status:** in-progress
> **Created:** 2026-05-20
> **Updated:** 2026-05-21 (v1.13 — phases 13-21 implemented, CameraService, chroma-aware accumulation, ROLLING_SUBPIXEL, hot-update)
>
> **Concept:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_WUS](./webcam_upscale.sp.md)
> **Depends on plans:** none
> **Used by plans:** —
>
> Імплементація модульного піпелайну обробки відео потоку з камер
> з підвищенням якості зображення. Python API-сервер + веб-інтерфейс у браузері.
> Batch та video stream режими з опціональними етапами обробки.

## Goal

Робочий піпелайн обробки відео потоку, де через браузер можна:
- Обрати джерело (камера, IP-камера, файл, директорія)
- Увімкнути/вимкнути будь-яку комбінацію з 8 етапів обробки [1]-[8]
- Запустити batch обробку або video stream з відображенням результату
- Бачити результат з метриками якості та порівнювати конфігурації
- UI відображає панелі налаштувань у порядку етапів піпелайну

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Language | Python 3.11+ | Стандарт для CV/ML, багатий екосистем бібліотек |
| Web framework | FastAPI + Uvicorn | Async, автоматична OpenAPI документація, WebSocket support |
| Image processing | OpenCV (cv2) + NumPy | De-facto стандарт для CV, GPU-прискорення через CUDA |
| FFT | NumPy FFT (`numpy.fft`) + SciPy (`scipy.fft`, `scipy.signal`) | Зрілі, оптимізовані реалізації |
| Deconvolution | SciPy (`scipy.signal.wiener`), scikit-image (`skimage.restoration`) | Richardson-Lucy, Wiener — готові реалізації |
| Neural SR | Real-ESRGAN (PyTorch) | Найпопулярніший pretrained SR; підтримка x2, x4 |
| Neural SR alt | SwinIR, HAT (PyTorch) | Вищі метрики якості; потребують більше VRAM |
| Neural DeBlur | NAFNet, Restormer (PyTorch) | State-of-the-art pretrained deblur моделі |
| Metrics | skimage.metrics (PSNR, SSIM), lpips (PyTorch), pyiqa (BRISQUE, NIQE) | Стандартні реалізації метрик |
| Dependency management | pyproject.toml + pip | Стандартний Python packaging |
| Optional shader runtime | ModernGL + glcontext, wgpu | Standalone EGL/OpenGL multi-pass GLSL runtime plus Vulkan-backed offscreen runtime |
| Frontend | Vanilla HTML + CSS + JS | Мінімальні залежності для дослідницького прототипу |
| Frontend interactivity | Fetch API + SSE (Server-Sent Events) | Прогрес обробки в реальному часі без складності WebSocket |
| Threading | threading.Thread + queue.Queue | Стандартний Python для capture/processing concurrency |
| Stream output | MJPEG polling або base64 | Простота для дослідницького прототипу, без складності WebRTC |
| Image transfer | Base64 inline або статичні файли через /static | Простота; для великих зображень — файли |
| Configuration | JSON файли + API endpoint | Зручно для збереження/завантаження конфігурацій |

## Project Structure

```
WebcamUpscale/
├── pyproject.toml
├── README.md
├── docs/                          # Concept, spec, plan
├── src/
│   └── webcam_upscale/
│       ├── __init__.py
│       ├── models.py              # Data structures (dataclasses/Pydantic)
│       ├── capture.py             # Frame source: local camera, IP camera, file, directory
│       ├── motion.py              # Motion detection
│       ├── accumulation.py        # Temporal accumulation strategies
│       ├── pre_correction.py      # [2] Software pre-correction (gamma, WB, levels)
│       ├── restoration.py         # [5] DeBlur (Wiener, R-L, blind, neural)
│       ├── shader_runtime.py      # Shader-compatible backend adapter / capabilities
│       ├── upscale.py             # [6] Spatial upscaling (bicubic + neural + shader-compatible)
│       ├── fft_filter.py          # [7] Post-upscale FFT filtering
│       ├── ai_correction.py       # [8] Neural post-correction
│       ├── metrics.py             # Quality evaluation
│       ├── pipeline.py            # Pipeline orchestration + comparison (batch)
│       ├── streaming.py           # Video stream mode (capture/processing threads, double-buffer)
│       ├── api.py                 # FastAPI application
│       └── config.py              # Configuration management
├── static/
│   ├── index.html                 # Main page
│   ├── style.css                  # Styles
│   └── app.js                     # Frontend logic
├── models/                        # Downloaded pretrained weights (gitignored)
├── output/                        # Pipeline results (gitignored)
└── tests/
    ├── __init__.py
    ├── test_motion.py
    ├── test_accumulation.py
    ├── test_restoration.py
    ├── test_upscale.py
    ├── test_metrics.py
    └── test_pipeline.py
```

## Progress

- [x] Phase 1 — Project scaffolding & data models
- [x] Phase 2 — Frame capture & motion detection
- [x] Phase 3 — Temporal accumulation
- [x] Phase 4 — Image restoration (DeBlur + FFT)
- [x] Phase 5 — Spatial upscaling
- [x] Phase 6 — Quality metrics
- [x] Phase 7 — Pipeline orchestration & comparison
- [x] Phase 8 — API server
- [x] Phase 9 — Web frontend
- [backlog] Phase 10 — GPU optimization & model management (see [C_PO](./pipeline_optimization.concept.md))
- [backlog] Phase 11 — Batch processing & export
- [x] Phase 12 — Shader-compatible backends & modes
- [x] Phase 13 — New data models (PreCorrection, FFTFilter, AICorrection, StageFlags, Stream)
- [x] Phase 14 — Software Pre-Correction module
- [x] Phase 15 — Adaptive Camera Configuration
- [x] Phase 16 — Post-upscale FFT Filter module
- [x] Phase 17 — AI Correction module
- [x] Phase 18 — Flexible pipeline stages & updated orchestration
- [x] Phase 19 — Video Stream Mode
- [x] Phase 20 — API updates (new stages, stream endpoints)
- [x] Phase 21 — Frontend: pipeline-ordered UI panels

## Phases

### Phase 1 — Project scaffolding & data models (`src/webcam_upscale/models.py`) [TODO]

**Depends on:** none
**Implements:** [SP_WUS_01](./webcam_upscale.sp.md#SP_WUS_01) (all data structures)

What to create:
| Entity | Module | Purpose |
|--------|--------|---------|
| pyproject.toml | root | Dependencies, project metadata |
| Frame | models.py | [SP_WUS_01_01] Базова структура кадру |
| FrameBuffer | models.py | [SP_WUS_01_02] Буфер з FIFO |
| MotionResult | models.py | [SP_WUS_01_03] Результат детекції руху |
| AccumulationConfig/Result | models.py | [SP_WUS_01_04, 01_05] Конфіг та результат накопичення |
| UpscaleConfig/Result | models.py | [SP_WUS_01_06, 01_07] Конфіг та результат SR |
| RestorationConfig/Result | models.py | [SP_WUS_01_08, 01_11] Конфіг та результат DeBlur/FFT |
| FocusMeasure, PSFEstimate | models.py | [SP_WUS_01_09, 01_10] FFT-аналіз |
| QualityMetrics | models.py | [SP_WUS_01_12] Метрики якості |
| PipelineMode, PipelineConfig | models.py | [SP_WUS_01_13, 01_14] Режими та конфігурація |
| FrameSourceConfig | models.py | [SP_WUS_01_15] Конфіг джерела |
| CameraConfig | models.py | [SP_WUS_01_16] Автоналаштування камери |
| CameraCapabilities/ControlInfo | models.py | [SP_WUS_01_17, 01_18] Можливості камери |
| ComparisonReport/Entry | models.py | [SP_WUS_01_19, 01_20] Звіт порівняння |
| config.py | config.py | Завантаження/збереження JSON конфігурацій |

Notes:
- Використати Pydantic v2 для моделей (валідація, серіалізація в JSON для API)
- Enums через `enum.Enum`
- ndarray поля: тип-хінт `numpy.ndarray`, серіалізація — окремо (не в JSON)
- FrameBuffer: реалізувати FIFO логіку як метод `add_frame()`
- Всі invariants зі spec кодифікувати як Pydantic validators

### Phase 2 — Frame capture & motion detection (`capture.py`, `motion.py`) [TODO]

**Depends on:** Phase 1
**Implements:** [SP_WUS_02_01](./webcam_upscale.sp.md#SP_WUS_02_01) QueryCameraCapabilities, [SP_WUS_02_02](./webcam_upscale.sp.md#SP_WUS_02_02) ConfigureCamera, [SP_WUS_02_03](./webcam_upscale.sp.md#SP_WUS_02_03) CaptureFrames, [SP_WUS_02_04](./webcam_upscale.sp.md#SP_WUS_02_04) AnalyzeMotion

What to implement:
| Contract | Module | Key dependencies |
|----------|--------|-----------------|
| QueryCameraCapabilities | capture.py | cv2.VideoCapture, v4l2-ctl або cv2 properties |
| ConfigureCamera | capture.py | cv2.VideoCapture.set(), v4l2-ctl |
| CaptureFrames | capture.py | cv2.VideoCapture (camera, RTSP/HTTP stream, file), glob (directory) |
| AnalyzeMotion | motion.py | cv2.phaseCorrelate, numpy, skimage.metrics |

Pseudocode sketch:

    # capture.py
    def capture_frames(config: FrameSourceConfig) -> list[Frame]:
        if config.type == CAMERA:
            cap = cv2.VideoCapture(config.camera_index)
        elif config.type == IP_CAMERA:
            cap = cv2.VideoCapture(config.stream_url)  # OpenCV handles RTSP/HTTP natively
        elif config.type == FILE:
            cap = cv2.VideoCapture(config.file_path)
        elif config.type == DIRECTORY:
            # glob images, return sorted list
        ...

    # motion.py
    def analyze_motion(a: Frame, b: Frame, threshold, method,
                       min_overlap_ratio=0.5, static_pixel_threshold=0.05) -> MotionResult:
        # 1. Global score → STATIC if below threshold
        # 2. Phase correlation → SHIFTED if global displacement + enough overlap
        # 3. Pixel-level diff → LOCAL_MOTION with static_mask
            score = ssim(a_float, b_float, channel_axis=-1)
            is_static = score > threshold
        ...

Notes:
- Camera capture: cv2.VideoCapture(index) з fps_limit через time.sleep
- IP camera: cv2.VideoCapture(url) — OpenCV підтримує RTSP та HTTP потоки нативно; connection_timeout через cv2.CAP_PROP_OPEN_TIMEOUT_MSEC
- File capture: cv2.VideoCapture для відео, cv2.imread для окремих зображень
- Directory: sorted glob по *.png, *.jpg, *.bmp
- Конвертація BGR → RGB при захопленні (OpenCV за замовчуванням BGR)
- У логах, SSE-статусах і збережених metadata для IP_CAMERA використовувати лише redacted `stream_url`, без відкритого пароля

### Phase 3 — Temporal accumulation (`accumulation.py`) [TODO]

**Depends on:** Phase 1
**Implements:** [SP_WUS_02_05](./webcam_upscale.sp.md#SP_WUS_02_05) AccumulateFrames (with ROI/mask-aware accumulation from AnalyzeMotion)

What to implement:
| Strategy | Approach | Key function |
|----------|----------|-------------|
| MEAN | `np.mean(stack, axis=0)` | Pixel-wise average |
| MEDIAN | `np.median(stack, axis=0)` | Pixel-wise median |
| WEIGHTED | Noise estimation → weighted mean | MAD/STD noise, `np.average(stack, weights=w, axis=0)` |
| SUBPIXEL | Phase correlation → HR grid fusion | `cv2.phaseCorrelate`, custom grid placement |

Pseudocode sketch:

    def accumulate_frames(frames: list[Frame], config: AccumulationConfig) -> AccumulationResult:
        stack = np.stack([to_float32(f.pixels) for f in frames])

        if config.strategy == MEAN:
            result = np.mean(stack, axis=0)
        elif config.strategy == MEDIAN:
            result = np.median(stack, axis=0)
        elif config.strategy == WEIGHTED:
            weights = [1.0 / max(estimate_noise(f), eps) for f in stack]
            result = np.average(stack, axis=0, weights=weights)
        elif config.strategy == SUBPIXEL:
            offsets = [cv2.phaseCorrelate(ref_gray, to_gray(f)) for f in stack]
            result = fuse_on_hr_grid(stack, offsets)
        ...

Notes:
- SUBPIXEL: `cv2.phaseCorrelate` повертає (dx, dy) з субпіксельною точністю
- Noise estimation (MAD): `median(|x - median(x)|) / 0.6745` — robust estimator
- HR grid fusion: розміщення пікселів на сітці 2× або 4× з інтерполяцією пропусків

### Phase 4 — Image restoration (`restoration.py`) [TODO]

**Depends on:** Phase 1
**Implements:** [SP_WUS_02_06](./webcam_upscale.sp.md#SP_WUS_02_06) MeasureFocus, [SP_WUS_02_07](./webcam_upscale.sp.md#SP_WUS_02_07) EstimatePSF, [SP_WUS_02_08](./webcam_upscale.sp.md#SP_WUS_02_08) RestoreImage

What to implement:
| Function | Approach | Key dependency |
|----------|----------|---------------|
| measure_focus | FFT spectrum energy ratio | numpy.fft |
| estimate_psf | Gaussian/Disk kernel or FFT spectral analysis | numpy, scipy |
| restore_image | Orchestrates deblur + FFT enhance | All below |
| _wiener_deblur | Frequency-domain Wiener filter | numpy.fft, scipy.signal |
| _richardson_lucy | Iterative RL deconvolution | skimage.restoration.richardson_lucy |
| _blind_deconvolution | Joint PSF+image estimation | skimage.restoration.unsupervised_wiener |
| _neural_deblur | NAFNet / Restormer inference | PyTorch |
| _high_boost | Spatial high-pass amplification | cv2.GaussianBlur |
| _homomorphic_filter | Log → FFT → filter → IFFT → exp | numpy.fft |
| _bandpass_filter | FFT → band mask → IFFT | numpy.fft |

Pseudocode sketch:

    def measure_focus(image: np.ndarray, threshold: float = 0.3) -> FocusMeasure:
        gray = to_gray(image)
        spectrum = np.fft.fft2(gray)
        magnitude = np.abs(np.fft.fftshift(spectrum))
        # Energy ratio: high freq / total
        ...

    def estimate_psf(image, method, kernel_size, sigma, radius) -> PSFEstimate:
        if method == GAUSSIAN:
            kernel = cv2.getGaussianKernel(kernel_size, sigma)
            kernel = kernel @ kernel.T
        elif method == DISK:
            kernel = disk_kernel(kernel_size, radius)
        elif method == FFT_AUTO:
            # Analyze spectral falloff to identify blur type
            ...

    def restore_image(image, config, psf) -> RestorationResult:
        focus_before = measure_focus(image)
        result = image.copy()

        # Step 1: DeBlur
        if config.deblur_method == WIENER:
            result = wiener_deblur(result, psf.kernel, config.wiener_snr)
        elif config.deblur_method == RICHARDSON_LUCY:
            result = richardson_lucy(result, psf.kernel, config.rl_iterations)
        ...

        # Step 2: FFT enhancement
        if config.fft_enhance == HIGH_BOOST:
            result = high_boost(result, config.high_boost_factor)
        ...

        focus_after = measure_focus(result)
        ...

Notes:
- Wiener filter: реалізація через numpy.fft — `H_conj / (|H|^2 + 1/SNR)`
- Richardson-Lucy: використати `skimage.restoration.richardson_lucy` (готова реалізація)
- Blind deconvolution: `skimage.restoration.unsupervised_wiener`
- Neural deblur (NAFNet/Restormer): завантаження pretrained weights, PyTorch inference
- Homomorphic filter: log → FFT → Butterworth-like filter → IFFT → exp
- Всі результати clip до [0.0, 1.0]

### Phase 5 — Spatial upscaling (`upscale.py`) [TODO]

**Depends on:** Phase 1
**Implements:** [SP_WUS_02_09](./webcam_upscale.sp.md#SP_WUS_02_09) UpscaleImage

What to implement:
| Method | Approach | Key dependency |
|--------|----------|---------------|
| BICUBIC | `cv2.resize(INTER_CUBIC)` | OpenCV |
| REAL_ESRGAN | RealESRGAN pretrained model inference | basicsr, realesrgan (PyTorch) |
| SWINIR | SwinIR pretrained model inference | PyTorch |
| HAT | HAT pretrained model inference | PyTorch |
| FSR_COMPAT | Edge-aware resize + controlled sharpening compatibility preset | OpenCV + NumPy |
| FSRCNNX_COMPAT | Luma-first detail reconstruction compatibility preset | OpenCV + NumPy |
| VSR_COMPAT | Denoise + detail-preserving upscale compatibility preset | OpenCV + NumPy |
| MFSR | Handled in accumulation (subpixel fusion) | — |

Pseudocode sketch:

    def upscale_image(image: np.ndarray, config: UpscaleConfig) -> UpscaleResult:
        if config.method == BICUBIC:
            h, w = image.shape[:2]
            result = cv2.resize(image, (w * config.scale_factor, h * config.scale_factor),
                                interpolation=cv2.INTER_CUBIC)
        elif config.method == REAL_ESRGAN:
            model = load_realesrgan(config.model_path, config.device)
            result = model.enhance(image)
        ...

Notes:
- Real-ESRGAN: використати пакет `realesrgan` або `basicsr` для завантаження та inference
- SwinIR/HAT: завантажити pretrained weights, реалізувати inference wrapper
- Shader-compatible methods: реалізувати через окремий adapter seam (`shader_runtime.py`) так, щоб майбутній зовнішній GLSL/Vulkan runtime міг замінити внутрішню реалізацію без зміни API
- Model caching: завантажувати модель один раз, кешувати в пам'яті
- Device handling: автодетект GPU, fallback на CPU
- Для скачування моделей: скрипт `download_models.py` або lazy download при першому використанні

### Phase 6 — Quality metrics (`metrics.py`) [TODO]

**Depends on:** Phase 1
**Implements:** [SP_WUS_02_10](./webcam_upscale.sp.md#SP_WUS_02_10) EvaluateQuality

What to implement:
| Metric | Source | Type |
|--------|--------|------|
| PSNR | `skimage.metrics.peak_signal_noise_ratio` | Reference-based |
| SSIM | `skimage.metrics.structural_similarity` | Reference-based |
| LPIPS | `lpips` package (PyTorch) | Reference-based, perceptual |
| BRISQUE | `pyiqa` package | No-reference |
| NIQE | `pyiqa` package | No-reference |

Pseudocode sketch:

    def evaluate_quality(image: np.ndarray, reference: np.ndarray | None) -> QualityMetrics:
        metrics = QualityMetrics()
        if reference is not None:
            metrics.psnr = peak_signal_noise_ratio(reference, image)
            metrics.ssim = structural_similarity(reference, image, channel_axis=-1)
            metrics.lpips = compute_lpips(reference, image)
        metrics.brisque = compute_brisque(image)
        metrics.niqe = compute_niqe(image)
        return metrics

Notes:
- LPIPS потребує PyTorch — завантажити модель (alex або vgg) один раз
- pyiqa: єдиний пакет для BRISQUE та NIQE
- Для no-reference метрик ground truth не потрібен — завжди обчислюються

### Phase 7 — Pipeline orchestration & comparison (`pipeline.py`) [TODO]

**Depends on:** Phases 2, 3, 4, 5, 6
**Implements:** [SP_WUS_02_11](./webcam_upscale.sp.md#SP_WUS_02_11) RunPipeline, [SP_WUS_02_12](./webcam_upscale.sp.md#SP_WUS_02_12) CompareModes

What to implement:
| Function | Purpose |
|----------|---------|
| run_pipeline(config) | Повний ланцюг: capture → detect → accumulate → restore → upscale → evaluate |
| compare_modes(modes, output_dir) | Запуск кількох режимів, збір метрик, визначення best mode |
| _filter_static_frames() | Фільтрація кадрів через motion detection |
| _save_comparison_report() | Збереження звіту як JSON + зображень |

Notes:
- RunPipeline: 6-крокова оркестрація згідно spec pseudocode
- CompareModes: try/except для кожного mode — failed modes записуються, не зупиняють порівняння
- Збереження проміжних зображень (accumulated, restored, upscaled) для візуалізації у фронтенді
- Progress callback для SSE: передача статусу кожного етапу на фронтенд

### Phase 8 — API server (`api.py`) [TODO]

**Depends on:** Phase 7
**Implements:** API для фронтенду (не має прямого SP_WUS reference — це інфраструктура)

FastAPI endpoints:

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/` | Serve index.html |
| GET | `/api/sources` | Список локальних камер та локальних тестових файлів; IP-камера вводиться вручну у формі |
| POST | `/api/capture` | Захоплення кадрів з джерела; для IP-камери використовується і як preflight smoke-check при `max_frames=1` |
| POST | `/api/pipeline/run` | Запуск одного режиму піпелайну |
| POST | `/api/pipeline/compare` | Запуск порівняння режимів |
| GET | `/api/pipeline/status` | SSE: прогрес поточного запуску |
| GET | `/api/results/{run_id}` | Отримання результатів (метрики + шляхи до зображень) |
| GET | `/api/results/{run_id}/image/{stage}` | Отримання зображення конкретного етапу |
| GET | `/api/models` | Список доступних SR/DeBlur моделей, shader runtimes, backends |
| GET | `/api/camera/frame` | JPEG кадр з камери для live preview |
| GET | `/api/camera/capabilities` | Список параметрів камери з діапазонами (min/max/step/current) |
| POST | `/api/camera/configure` | Застосування налаштувань камери (brightness, contrast, etc.) |
| GET | `/api/logs` | Діагностичні логи (in-memory ring buffer, фільтр за рівнем) |
| GET | `/static/{path}` | Статичні файли фронтенду |

Pseudocode sketch:

    app = FastAPI(title="WebcamUpscale")
    app.mount("/static", StaticFiles(directory="static"))

    @app.post("/api/pipeline/run")
    async def run_pipeline_endpoint(config: PipelineConfig):
        run_id = generate_id()
        # Run in background task
        background_tasks.add_task(execute_pipeline, run_id, config)
        return {"run_id": run_id, "status": "started"}

    @app.get("/api/pipeline/status")
    async def pipeline_status(run_id: str):
        # Server-Sent Events stream
        async def event_generator():
            while not is_complete(run_id):
                yield f"data: {get_progress(run_id)}\n\n"
                await asyncio.sleep(0.5)
            yield f"data: {get_final_result(run_id)}\n\n"
        return StreamingResponse(event_generator(), media_type="text/event-stream")

Notes:
- Background tasks: asyncio + thread pool для CPU-bound image processing
- Run tracking: in-memory dict {run_id: status/progress/result}
- Image serving: збереження в output/{run_id}/ та serving через API endpoint
- CORS: дозволити localhost для розробки
- Pydantic моделі вже є — FastAPI автоматично генерує OpenAPI schema
- `POST /api/capture` і `POST /api/pipeline/run` приймають `PipelineConfig.source.type ∈ {CAMERA, IP_CAMERA, FILE, DIRECTORY}`; для `IP_CAMERA` обов'язкові `stream_url` та `connection_timeout_sec`
- У progress payloads, exception messages і збережених run metadata пароль з `stream_url` маскується; сирий URL не повертається у SSE та результатах

### Phase 9 — Web frontend (`static/`) [TODO]

**Depends on:** Phase 8
**Implements:** UI для всіх контрактів піпелайну

What to create:
| File | Purpose |
|------|---------|
| index.html | Основна сторінка: layout, секції |
| style.css | Стилі: grid layout, image comparison, controls |
| app.js | Логіка: API calls, SSE, image display, controls |

UI sections:

```
┌─────────────────────────────────────────────────────┐
│  Source Config  │  Pipeline Config  │  Run Controls  │
├─────────────────┼───────────────────┼────────────────┤
│ ○ Camera [0]    │ Mode: [dropdown]  │ [▶ Run]        │
│ ○ IP Cam [URL]  │ Frames: [16]      │ [Compare All]  │
│ ○ File [browse] │ Threshold: [0.02] │ Progress: ███░ │
│ ○ Directory     │ DeBlur: [dropdown]│                │
│ Timeout: [10s]  │ FFT: [dropdown]   │                │
│ FPS: [auto]     │ SR: [dropdown]    │                │
│ [Test Source]   │ Scale: [2x][4x]   │                │
├─────────────────┴───────────────────┴────────────────┤
│            Image Display / Comparison                 │
│  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐        │
│  │Original│ │Accum'd │ │Restored│ │Upscaled│        │
│  │ frame  │ │ frame  │ │ frame  │ │ (HR)   │        │
│  └────────┘ └────────┘ └────────┘ └────────┘        │
├──────────────────────────────────────────────────────┤
│  Metrics Table                                        │
│  Mode      │ PSNR  │ SSIM  │ LPIPS │ BRISQUE │ Time │
│  Baseline  │ 24.1  │ 0.72  │ 0.35  │ 42.1    │ 0.1s │
│  Hybrid    │ 28.3  │ 0.86  │ 0.18  │ 31.2    │ 2.4s │
│  Full Rest │ 29.1  │ 0.89  │ 0.15  │ 28.7    │ 3.1s │
└──────────────────────────────────────────────────────┘
```

Notes:
- Vanilla JS з Fetch API для API calls
- SSE (EventSource) для прогресу обробки
- CSS Grid для responsive layout
- Image comparison: side-by-side + slider для overlay порівняння
- Зображення завантажуються як blob URLs через `/api/results/{id}/image/{stage}`
- Dropdown для pipeline mode автоматично показує/ховає відповідні налаштування
- Таблиця метрик з підсвіткою найкращого значення
- Source selector підтримує `Camera / IP Camera / File / Directory`; для `IP Camera` UI показує `stream_url`, `connection_timeout_sec`, `fps_limit` і кнопку `Test Source`, яка викликає `/api/capture` з `max_frames=1`
- Після втрати фокусу поля `stream_url` пароль у відображенні маскується, а всі прогрес-повідомлення в UI показують лише redacted URL

### Phase 12 — Shader-compatible backends & modes (`models.py`, `shader_runtime.py`, `upscale.py`, `pipeline.py`, `static/`) [DONE]

**Depends on:** Phases 1, 5, 7, 8, 9
**Implements:** [SP_WUS_01_06](./webcam_upscale.sp.md#SP_WUS_01_06), [SP_WUS_01_13](./webcam_upscale.sp.md#SP_WUS_01_13), [SP_WUS_01_14](./webcam_upscale.sp.md#SP_WUS_01_14), [SP_WUS_02_09](./webcam_upscale.sp.md#SP_WUS_02_09), [SP_WUS_02_11](./webcam_upscale.sp.md#SP_WUS_02_11), [SP_WUS_02_12](./webcam_upscale.sp.md#SP_WUS_02_12)

What to implement:
| Area | Change | Purpose |
|------|--------|---------|
| Data model | Extend `UpscaleMethod` with `FSR_COMPAT`, `FSRCNNX_COMPAT`, `VSR_COMPAT` and `PipelineMode` with `SHADER_ONLY`, `TEMPORAL_SHADER` | Formal shader-compatible control surface |
| Validation | Add mode-to-method invariants and shader parameter validation | Prevent invalid mode/backend combinations |
| Runtime adapter | Introduce `shader_runtime.py` with compatibility backends, multi-pass OpenGL GLSL path, Vulkan/wgpu path, and capability metadata | Keep backend execution isolated from pipeline orchestration |
| Upscale stage | Route shader-compatible methods through adapter seam | Allow current CPU/OpenCV implementation and future external runtime |
| Pipeline | Support `SHADER_ONLY` and `TEMPORAL_SHADER` compare/run flows | Expose shader paths as first-class modes |
| Frontend/API | Add method/mode options and wire compare matrix | Make shader paths reachable from UI |
| Tests | Add unit + pipeline coverage for shader-compatible methods and modes | Lock expected behavior |

Notes:
- This phase now implements shader-inspired compatibility presets plus two real external runtimes: multi-pass `OPENGL_GLSL` and `VULKAN_WGPU` via `wgpu`.
- Temporal accumulation remains project-native; a true external temporal shader runtime would still require additional inputs such as motion vectors, jitter, reset semantics, and richer capability queries.
- The adapter boundary should remain stable so future shader packs or richer runtime providers can replace internals without changing the outer pipeline contract.

### Phase 13 — New data models (`models.py`) [TODO]

**Depends on:** Phase 1 (existing models)
**Implements:** [SP_WUS_01_21](./webcam_upscale.sp.md#SP_WUS_01_21) PreCorrectionConfig, [SP_WUS_01_22](./webcam_upscale.sp.md#SP_WUS_01_22) PreCorrectionResult, [SP_WUS_01_23](./webcam_upscale.sp.md#SP_WUS_01_23) FFTFilterConfig, [SP_WUS_01_24](./webcam_upscale.sp.md#SP_WUS_01_24) FFTFilterResult, [SP_WUS_01_25](./webcam_upscale.sp.md#SP_WUS_01_25) AICorrectionConfig, [SP_WUS_01_26](./webcam_upscale.sp.md#SP_WUS_01_26) AICorrectionResult, [SP_WUS_01_27](./webcam_upscale.sp.md#SP_WUS_01_27) PipelineStageFlags, [SP_WUS_01_28](./webcam_upscale.sp.md#SP_WUS_01_28) StreamConfig

What to create:
| Entity | Module | Purpose |
|--------|--------|---------|
| PreCorrectionConfig | models.py | [SP_WUS_01_21] gamma, WB, levels, exposure comp config |
| PreCorrectionResult | models.py | [SP_WUS_01_22] Corrected image + metadata |
| FFTFilterConfig | models.py | [SP_WUS_01_23] Post-upscale FFT filter config |
| FFTFilterResult | models.py | [SP_WUS_01_24] Filtered image + metadata |
| AICorrectionConfig | models.py | [SP_WUS_01_25] AI correction config (model, strength) |
| AICorrectionResult | models.py | [SP_WUS_01_26] Corrected image + metadata |
| PipelineStageFlags | models.py | [SP_WUS_01_27] 8 boolean flags for optional stages |
| StreamConfig | models.py | [SP_WUS_01_28] EMA/rolling window, queue, target fps |
| StreamAccumulationStrategy | models.py | Enum: EMA, ROLLING_MEAN, ROLLING_WEIGHTED |
| AICorrectionModelType | models.py | Enum: GENERAL_ENHANCE, DENOISE, FACE_RESTORE, ARTIFACT_REMOVE |

Notes:
- Pydantic v2 models consistent with existing patterns
- Update CameraConfig [SP_WUS_01_16]: add `adaptive`, `target_brightness`, `adaptation_interval_sec`, `brightness_change_threshold` fields
- Update PipelineConfig [SP_WUS_01_14]: add `stages`, `stream`, `pre_correction`, `fft_filter`, `ai_correction` fields; `mode` becomes optional (XOR with `stages`)
- Update RestorationConfig [SP_WUS_01_08]: keep existing FFT fields for legacy mode backward compat; in flexible stages mode FFT uses FFTFilterConfig exclusively (mutual exclusivity enforced by RunPipeline)

### Phase 14 — Software Pre-Correction module (`pre_correction.py`) [TODO]

**Depends on:** Phase 13
**Implements:** [SP_WUS_02_13](./webcam_upscale.sp.md#SP_WUS_02_13) PreCorrectImage

What to implement:
| Contract | Module | Key dependencies |
|----------|--------|-----------------|
| PreCorrectImage | pre_correction.py | numpy, cv2 (color conversion) |

Notes:
- Processing order: white_balance → exposure_compensation → gamma_correction → auto_levels
- White balance: gray world assumption (mean per channel → normalize to gray mean)
- Gamma: auto-detect from histogram mean brightness (<0.4 → brighten, >0.7 → darken)
- Auto-levels: percentile-based clip + stretch
- Overcorrection warning: if >5% pixels clipped after correction
- All operations in float32 space

### Phase 15 — Adaptive Camera Configuration (`capture.py`) [TODO]

**Depends on:** Phase 13 (CameraConfig adaptive fields from [SP_WUS_01_16])
**Implements:** [SP_WUS_02_02](./webcam_upscale.sp.md#SP_WUS_02_02) ConfigureCamera (adaptive mode extension), [SP_WUS_01_16](./webcam_upscale.sp.md#SP_WUS_01_16) CameraConfig adaptive fields

What to implement:
- Extend existing `configure_camera()` with adaptive mode
- Histogram analysis of initial frames (5-10) for brightness estimation
- Auto-selection of exposure/gain/contrast based on scene brightness
- Periodic re-adaptation logic (for video stream mode): timer-based with brightness_change_threshold
- Step-by-step parameter changes (not abrupt) in video stream mode

Notes:
- Existing fixed-mode ConfigureCamera continues to work unchanged
- Adaptive mode: analyze frames → compute target → adjust parameters
- Re-adaptation: compare current brightness with target, adjust if delta > threshold

### Phase 16 — Post-upscale FFT Filter module (`fft_filter.py`) [TODO]

**Depends on:** Phase 13
**Implements:** [SP_WUS_02_14](./webcam_upscale.sp.md#SP_WUS_02_14) ApplyFFTFilter

What to implement:
| Contract | Module | Key dependencies |
|----------|--------|-----------------|
| ApplyFFTFilter | fft_filter.py | numpy.fft, cv2 (color conversion) |

Notes:
- Extract FFT filtering logic from existing `restoration.py` into separate module
- Luma-only processing (Y channel in YCrCb)
- Three methods: HIGH_BOOST, HOMOMORPHIC, BANDPASS
- Works on HR image (after upscale), not LR input
- Reuse existing FFT functions from restoration.py (import, don't duplicate)

### Phase 17 — AI Correction module (`ai_correction.py`) [TODO]

**Depends on:** Phase 13
**Implements:** [SP_WUS_02_15](./webcam_upscale.sp.md#SP_WUS_02_15) AICorrectImage

What to implement:
| Contract | Module | Key dependencies |
|----------|--------|-----------------|
| AICorrectImage | ai_correction.py | torch (PyTorch), model-specific loaders |

Notes:
- Model loading: same pattern as upscale.py neural models
- Strength blending: `output = (1 - strength) * input + strength * ai_output`
- Four model types: GENERAL_ENHANCE, DENOISE, FACE_RESTORE, ARTIFACT_REMOVE
- Initially: implement GENERAL_ENHANCE and DENOISE (Real-ESRGAN scale=1, NAFNet)
- FACE_RESTORE (GFPGAN) and ARTIFACT_REMOVE: stub with model loading interface
- GPU/CPU device selection consistent with existing patterns

### Phase 18 — Flexible pipeline stages & orchestration (`pipeline.py`) [TODO]

**Depends on:** Phase 14, Phase 15, Phase 16, Phase 17
**Implements:** [SP_WUS_02_11](./webcam_upscale.sp.md#SP_WUS_02_11) RunPipeline (updated)

What to implement:
- `PipelineStageFlags` → stage routing in `run_pipeline()`
- Legacy `PipelineMode` → `PipelineStageFlags` conversion function
- Updated pipeline flow: camera [1] → pre-correction [2] → motion [3] → accumulation [4] → deblur [5] → upscale [6] → FFT filter [7] → AI correction [8] → metrics
- Each stage skipped when its flag is false
- Return expanded result with fft_result, ai_result fields

Notes:
- Backward compat: existing `mode`-based calls continue to work
- New `stages`-based calls route through the same run_pipeline() function
- Add timing per-stage to result for diagnostics

### Phase 19 — Video Stream Mode (`streaming.py`, `camera_service.py`) [DONE]

**Depends on:** Phase 18
**Implements:** [SP_WUS_02_16](./webcam_upscale.sp.md#SP_WUS_02_16) StartStream, [SP_WUS_02_17](./webcam_upscale.sp.md#SP_WUS_02_17) StopStream, [SP_WUS_02_18](./webcam_upscale.sp.md#SP_WUS_02_18) GetStreamFrame

What was implemented:
| Entity | Module | Purpose |
|--------|--------|---------|
| CameraService | camera_service.py | Dedicated capture thread per camera, single owner of cv2.VideoCapture, thread-safe frame/JPEG distribution |
| CameraPool | camera_service.py | Manages CameraService instances per camera index, auto-start with warmup |
| CaptureThread | streaming.py | Producer: reads from CameraService (local) or own VideoCapture (IP camera) into bounded queue |
| ProcessingThread | streaming.py | Consumer: per-frame stage processing with hot-updatable config |
| RollingAccumulator | streaming.py | Chroma-aware incremental accumulation (EMA / rolling mean / rolling weighted / rolling subpixel) |
| OutputDoubleBuffer | streaming.py | Front/back buffer with atomic swap |
| StreamManager | streaming.py | Start/stop/update_config/get_frame API, stats collection |

Notes:
- CameraService owns the camera: all endpoints (MJPEG preview, capabilities, configure, auto-tune, pipeline capture, streaming) read frames from it — no V4L2 device contention
- RollingAccumulator uses chroma-aware denoising: RGB → YCrCb, luma α, chroma α×0.25 (4× stronger smoothing)
- ROLLING_SUBPIXEL: maintains deque of N frames, per-frame phaseCorrelate + Lanczos4 HR grid fusion → 2× output resolution
- Hot-updatable config: `StreamManager.update_config()` changes stages/params mid-stream without restart
- V4L2 real control ranges and frame sizes queried via `v4l2-ctl`

### Phase 20 — API updates (`api.py`) [DONE]

**Depends on:** Phase 18, Phase 19
**Implements:** API endpoints for new stages and video stream

What was implemented:
- `POST /api/stream/start` — StartStream via CameraService, returns stream_id
- `POST /api/stream/update` — Hot-update stream config (stages, params) without restart
- `POST /api/stream/stop` — StopStream, returns final stats
- `GET /api/stream/frame` — GetStreamFrame, returns JPEG frame + stats headers
- `GET /api/stream/mjpeg` — Continuous MJPEG of processed frames
- `GET /api/stream/stats` — Current stream diagnostics (fps, frame_number, active)
- `GET /api/camera/mjpeg` — Continuous MJPEG raw camera preview via CameraService
- `POST /api/camera/auto-tune` — Adaptive brightness/gain from frame analysis
- `GET /api/camera/capabilities` — Real V4L2 control ranges and frame sizes
- Update `POST /api/pipeline/run` — pre_captured_frames from CameraService for camera sources
- Update result payload — pre_correction, fft_filter, ai_correction fields

Notes:
- Camera resolution change restarts CameraService capture thread (set_resolution)
- Pipeline run for camera: frames captured via CameraService, no device contention

### Phase 21 — Frontend: pipeline-ordered UI panels (`static/`) [DONE]

**Depends on:** Phase 20
**Implements:** UI layout matching pipeline stage order

What was implemented:
- Two-column layout: left = settings (320px), right = processed output + metrics
- Pipeline type toggle: "Flexible Stages" (default) / "Legacy Mode"
- Pipeline-ordered panels [1]→[8], each with enable/disable checkbox:
  - [1] Camera Settings: resolution selector (real V4L2 framesizes), control sliders (real V4L2 ranges), Reset Defaults, Auto Tune
  - [2] Pre-Correction: gamma, WB, auto-levels toggles; exposure EV slider
  - [3] Motion Analysis: method, threshold (with enable toggle)
  - [4] Accumulation: stream strategy selector (EMA/Rolling Mean/Weighted/Subpixel), EMA α slider, window size; batch options collapsed
  - [5] DeBlur: method, FFT legacy, model path
  - [6] Upscale: method (MFSR filtered out in flexible mode), scale, shader runtime
  - [7] FFT Filter: method, boost factor
  - [8] AI Correction: model type, strength slider
- Stream panel: target FPS, start/stop buttons
- Live MJPEG preview from CameraService (no polling)
- "Run Pipeline" for camera: starts processed MJPEG stream in right column; toggles to "Stop"
- Reconnects to active server stream on page reload
- All settings hot-update the active stream via /api/stream/update (200ms debounce)
- localStorage persistence for all settings and checkboxes

## Backlog

Items deferred from the current implementation cycle:
- **GPU optimization (Level 1 — OpenCV UMat):** Replace numpy.ndarray with cv2.UMat in hot path for automatic OpenCL GPU acceleration. Cross-vendor (NVIDIA/AMD/Intel). Targets: resize, warpAffine, phaseCorrelate, GaussianBlur, bilateralFilter, dft. ~70% speedup with minimal code changes
- **GPU optimization (Level 2 — shader_runtime):** Extend existing OpenGL/Vulkan runtime with compute shaders for FFT, accumulation, motion. GPU-resident pipeline with Texture Pool, single readback. ~95% speedup. See [C_PO](./pipeline_optimization.concept.md)
- **Model management UI:** Скачування, вибір, видалення pretrained weights через UI
- **Batch processing:** Обробка серії зображень/відео з збереженням звітів
- **Export:** PDF/HTML звіт з порівняльними результатами
- **Video output:** Збереження результату як відео (для презентацій)
- **Custom PSF calibration UI:** Інтерактивне визначення PSF через тестовий паттерн
- **Docker packaging:** Containerization для відтворюваного розгортання
- **Broader shader runtime support:** richer diagnostics, shader pack loading/versioning, and runtime/provider metadata beyond the current built-in OpenGL/Vulkan passes
- **GPU texture buffer accumulation:** При GPU-обробці зберігати rolling window кадрів як GPU текстури замість CPU numpy arrays. Subpixel fusion, phaseCorrelate, warpAffine виконувати як compute shader dispatches без readback на CPU. Потребує Level 2 GPU optimization (shader_runtime з Texture Pool)
- **Dark frame noise calibration:** Зйомка серії кадрів при закритому об'єктиві (dark frames) для побудови карти фіксованого шуму матриці (hot/dead pixels, fixed-pattern noise). Віднімання dark frame від кожного вхідного кадру як перший етап перед Pre-Correction. Калібрування через UI: кнопка «Calibrate Dark Frame» → захоплення N кадрів → усереднення → збереження як профіль камери. Автозастосування при наступних сесіях

## Changelog

| Date | Change |
|------|--------|
| 2026-05-20 | Initial version — 9 phases, Python + FastAPI + vanilla JS frontend |
| 2026-05-20 | v1.2 — Added CameraConfig, CameraCapabilities, CameraControlInfo to Phase 1 models. Added QueryCameraCapabilities, ConfigureCamera contracts to Phase 2 |
| 2026-05-20 | v1.3 — DetectMotion → AnalyzeMotion in Phase 2 (tri-state: STATIC/SHIFTED/LOCAL_MOTION). Phase 3 accumulation now ROI/mask-aware. Updated spec references |
| 2026-05-20 | v1.4 — Clarified end-to-end IP camera support in the implementation plan: Goal and project structure updated, Phase 2 added redaction note, Phase 8 specifies manual IP camera entry and redacted API payloads, Phase 9 adds IP camera controls and source test flow |
| 2026-05-20 | v1.5 — Implemented phases 1-9: Python package, FastAPI server, browser UI, functional tests, clean-context review fixups, and live verification. Execution artifacts saved in `reports/` |
| 2026-05-20 | v1.6 — Added Phase 12 for shader-compatible backends and modes, introduced `shader_runtime.py` as the future adapter seam, and clarified that the current extension targets compatibility presets rather than a full external GPU shader runtime |
| 2026-05-20 | v1.7 — Implemented Phase 12: shader-compatible methods/modes wired through models, pipeline, API, and frontend; focused tests passed; FidelityFX-SDK adoption analysis saved in `reports/fidelityfx_sdk_adoption.md` |
| 2026-05-20 | v1.8 — Added optional external `OPENGL_GLSL` runtime selection with `moderngl` + `glcontext`, wired runtime choice into API/UI/config, and recorded a successful EGL smoke-test in `reports/external_shader_runtime_smoke.md` |
| 2026-05-20 | v1.9 — Upgraded `OPENGL_GLSL` to a multi-pass pipeline, added `VULKAN_WGPU` runtime selection via `wgpu`, and exposed both runtimes through API/UI capability metadata |
| 2026-05-20 | v1.10 — Security hardening (path traversal, XSS, unbounded state, async SSE), luma-chroma separation for restoration and shader upscalers, compact two-column UI with live camera preview, dynamic camera settings sliders, mode-aware parameter filtering, localStorage persistence, diagnostic logging API, Wiener FFT padding fix |
| 2026-05-20 | v1.11 — 5 subpixel fusion strategies (Mean/Median/Geometric/Max-of-min/IBP), Lanczos4 interpolation, pre-clip per frame, SubpixelFusion enum + UI selector |
| 2026-05-21 | v1.12 — Added phases 13-21 for C_WUS v1.9 / SP_WUS v1.12: new data models (PreCorrection, FFTFilter, AICorrection, StageFlags, Stream), 4 new processing modules, flexible stage orchestration, video stream mode with rolling accumulation, API stream endpoints, pipeline-ordered UI. Removed "Real-time preview" from backlog (now Phase 19). Linked GPU optimization backlog to C_PO concept |
| 2026-05-21 | v1.13 — Implemented phases 13-21. CameraService architecture (camera_service.py): dedicated capture thread per camera, all consumers read from shared service. Streaming: chroma-aware RollingAccumulator (YCrCb, chroma 4× stronger smoothing), ROLLING_SUBPIXEL strategy (2× SR), hot-updatable config. API: /stream/update, /stream/mjpeg, /camera/mjpeg, /camera/auto-tune, V4L2 real ranges/framesizes. Frontend: live MJPEG preview, processed video output, pipeline-ordered stage panels with enable/disable toggles, per-stage hot-update. Backlog: GPU texture buffer accumulation, dark frame noise calibration |
