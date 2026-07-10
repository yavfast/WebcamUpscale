# Todos Register

This directory holds **deferred work captured by `/dev-flow todo`** — ideas the project might execute later, each filed with the documentation it touches, a feasibility verdict, and a return trigger. It is the home for a todo only when **no owning plan exists** for the area; when a plan exists, the item lives in that plan's `## Backlog` section instead.

A todo is *deferred*, not committed work — execution happens later via `/dev-flow do <description>`, which re-runs a full analysis and marks the entry `promoted`.

## Register

| ID | Description | Scope | Phase | Trigger | Status |
|----|-------------|-------|-------|---------|--------|
| TD_20260710_nvidia-opencl-missing | ~~Відновити NVIDIA-драйвер + OpenCL ICD~~ → **закрито 2026-07-10**: передумова хибна — це інша машина (Intel HD 520, NVIDIA немає); OpenCL відновлено через `opencl-mesa` (rusticl/iris, потребує `RUSTICL_ENABLE=iris`), 303/305 pytest | Environment (не код) | — | — | done |
| TD_20260710_camera-idle-stop | ~~Камера вічно гаряча після будь-якого дотику~~ → **закрито 2026-07-10** (розробник запросив негайно): idle-watchdog у CameraService (10 с без споживача → release; auto-restart через CameraPool.get) + клієнтський `_onStreamGone` (зовнішня зупинка стріму → stopped-UI, нуль запитів). SP_CAM v1.8; 4 тести; live: idle CPU 85%→1% | camera_service.py / app.js | fix | — | done |
| TD_20260710_v4l2ctl-fork-storm | ~~fork-шторм v4l2-ctl~~ → **закрито 2026-07-10**: TTL-кеш 1.0 с енумерації в capture.py (controls_full/framesizes/шим) + інвалідація на `set_control`; SP_CAM v1.9; 3 тести | capture.py / camera_service.py | fix | — | done |
| TD_20260710_dead-target-fps | ~~мертвий target_fps~~ → **закрито 2026-07-10**: `_processing_loop` споживає `stream.target_fps` як стелю fps обробки (дроп до пайплайну, hot-updatable); 0 = без стелі (валідатор); SP_WUS v2.5; 3 тести | streaming.py / models.py | fix | — | done |
| TD_20260710_camera-decode-cost | Камерний стек (CameraService cv2.VideoCapture + 3 внутрішні V4L2/decode-потоки) коштує **~1 повне ядро** на i5-6300U @640×480 30fps — домінуюча фіксована вартість live-стріму (більша за оптимізований пайплайн!). Дослідити: формат негоціації (MJPG decode vs YUYV convert), CAP_PROP_FOURCC/CONVERT_RGB, зниження camera fps до target | camera_service.py / capture.py | research → fix | коли знадобиться ще CPU headroom на слабких машинах | queued |
| TD_20260710_opencl-skip-guard | GPU-тести (test_resident 11 шт.) без `RUSTICL_ENABLE=iris` **падають замість skip**: rusticl-платформа видима без пристроїв → `cv2.ocl.haveOpenCL()==True` обманює skip-guard. Fix: guard додатково перевіряє наявність device (напр. `cv2.ocl.useOpenCL()` після setUseOpenCL, або Device.getDefault) | tests (skip-guard, ~1 рядок умови) | fix | коли хтось запустить pytest без env і побачить 11 фейлів | queued |

## Entries

### TD_20260710_nvidia-opencl-missing — NVIDIA driver / OpenCL runtime зник після апгрейду ОС

> **Status:** done — **Created:** 2026-07-10 (spotted during task_C_PO R-L warm-start gate) — **Closed:** 2026-07-10
>
> **Resolution (2026-07-10):** Діагноз «апгрейд ОС стер NVIDIA» був хибний — розробник підтвердив, що це **інша машина** (ноутбук: Intel HD Graphics 520 / Skylake GT2, NVIDIA-GPU фізично немає). OpenCL відновлено встановленням `opencl-mesa` (rusticl); пристрій експонується лише з **`RUSTICL_ENABLE=iris`** (env-переменна обов'язкова для pytest/uvicorn; системно НЕ персистована — рішення за розробником, напр. `/etc/environment`). Верифікація: `cv2.ocl.haveOpenCL()==True`, повний pytest **303 passed / 2 skipped** (усі 43 GPU-тести пройшли). Продуктивність: HD 520 resident dft = **1.06× @640×480 / 1.19× @1080p** vs CPU (проти 3.75×/35× на RTX 2080 Ti) → на цій машині RESIDENT/UMAT виграшу не дають, CPU-бекенд правильний за замовчуванням; size gate 0.6 MP та негодація працюють коректно. Бенчмарки skill `gpu/gpu-fft-opencv-opencl` позначено як RTX-специфічні.

- **Idea:** Система (Manjaro rolling) оновилась (python 3.13→3.14); разом з цим зникли NVIDIA-драйвер (`nvidia-smi` відсутній) і OpenCL ICD (`/etc/OpenCL/vendors/` немає, `opencl-nvidia` не встановлено, лише `ocl-icd`). `cv2.ocl.haveOpenCL()==False` → всі RESIDENT/UMAT-шляхи C_PO Level 1–2 тихо деградують у CPU (штатний fallback, коректний за дизайном); 45 GPU-тестів skipped.
- **Relevant docs:** [`C_PO`](../../docs/pipeline_optimization.concept.md) (Levels 1–2), skill [`gpu/gpu-fft-opencv-opencl`](../skills/gpu/gpu-fft-opencv-opencl.md) (бенчмарки знімались на RTX 2080 Ti — стануть stale, поки драйвера немає)
- **Feasibility (at capture):** потребує дій користувача з sudo (встановити `nvidia`/`nvidia-utils` + `opencl-nvidia` або відповідний драйвер), агент сам не виконує
- **Scope / suggested phase:** Environment — manual; після відновлення: перезапустити pytest (45 skipped → мають виконатись) і startup self-test резидентної зони
- **Context snapshot:** Виявлено 2026-07-10 при відновленні dev-середовища (`.venv` створено, `pip install -e '.[dev]'`, cv2 5.0.0 headless / scipy 1.18.0; 260 pytest passed). Зауваження: у `pyproject.toml` залежність — `opencv-python-headless`; headless-wheel підтримує OpenCL T-API, тож блокер саме системний драйвер, не wheel.
- **Return trigger:** повернення до GPU-роботи (PL_PO Phase 6g / rolling-SUBPIXEL resident) або скарга на продуктивність ≥720p
