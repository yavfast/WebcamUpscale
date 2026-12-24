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
| TD_20261224_133423_closed-task-leftovers | Leftovers recorded in closed tasks that still hold in the code: unused `import numpy` in `api.py`, unconsumed `files`/`directories` of `/api/sources`, orphan `NumericalValidationReport`, no key whitelist on `PATCH /api/ui/state`, no UI control for block-motion `ref_alpha`, two parallel stream-start paths in `app.js` (`startStream`/`stopStream` on the Stream panel buttons next to `startProcessingStream`) | Trivial | fix | next housekeeping pass or next deliberate change to `api.py` / `static/app.js` | candidate |
| TD_20261224_143115_named-value-in-agent-prompt | A named-value reference in an Agent prompt reached delegates unexpanded (session plugin `named-values`); record for the plugin's author | Outside the project (session plugin) | — | the next task that meets it again, or a newer plugin version | candidate |
| TD_20261224_143115_dev-flow-lens-role-gaps | Four gaps of the dev-flow skill met by the code audit: lens vocabulary, the "never run git" line, no cut limit without a profile, lens findings not kept; record for the skill maintainer | Outside the project (dev-flow skill) | — | the next `audit code` run, or a newer skill version | candidate |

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

### TD_20261224_133423_closed-task-leftovers — leftovers from closed tasks

> **Status:** candidate — **Created:** 2026-12-24 — **From:** audit `task_20261224_132850_audit-all` (agent-initiated)

- **Idea:** clear six small leftovers that closed tasks recorded as deferred and that the audit of 2026-12-24 found still present.
- **Items (each re-checked at execution):** (1) `src/webcam_upscale/api.py:17` — `import numpy as np` with no use; (2) `GET /api/sources` returns `files` and `directories` that `static/app.js` never reads (batch-mode remnant); (3) `NumericalValidationReport` in `models.py` has no reference outside its own definition; (4) `PATCH /api/ui/state` accepts any key — the `_UI_STATE_KEYS` whitelist was removed, so `.ui_state.json` can accumulate stale keys; (5) block-motion `ref_alpha` is a spec tunable with no UI control or `_STATE_FIELDS` entry; (6) `static/app.js` has two stream-start paths: `startStream` / `stopStream` / `_activeStreamId`, bound to the Stream panel buttons `#streamStartBtn` / `#streamStopBtn` (`static/index.html`), next to the `startProcessingStream` flow. A May review called the first one dead; it is wired, so merging or removing it is a developer decision, not a cleanup.
- **Relevant docs:** [`SP_WUS`](../../docs/webcam_upscale.sp.md) (UI state sync, `/api/sources`), [`SP_MOT`](../../docs/motion_analysis.sp.md) (`ref_alpha`), [`SP_PO`](../../docs/pipeline_optimization.sp.md) (`SP_PO_01_13`)
- **Feasibility (at capture):** feasible — each item is a local edit; items 3–5 touch a contract and need the spec read first.
- **Scope / suggested phase:** Trivial (items 1, 2) to Standard (items 3–6) — `fix`
- **Context snapshot:** sources are the review follow-ups W1, W3, W6 in `../tasks/task_C_MOT_stream_gate.md`, the deferred findings of `task_20260607_batch-removal` (archived in `../session_history/session_2026-12-24.md`), and a 2026-06-03 note in `../tasks/task_C_PO.md`. The client has no JS test seam, so client edits are verified live.
- **Return trigger:** the next housekeeping pass, or the next deliberate change to `api.py` or `static/app.js`, whichever comes first.

### TD_20261224_143115_named-value-in-agent-prompt — a named-value reference in an Agent prompt reached delegates unexpanded

> **Status:** candidate — **Created:** 2026-12-24 — **From:** audit `task_20261224_140702_audit-code` (agent-initiated; `improvement` for an owner outside the project)

- **Artifact:** the session plugin `named-values` (tool `mcp__named-values__values`) as loaded in the developer's Claude Code session on 2026-12-24; version not shown to the agent.
- **What the work asked of it:** its description says a `※name` reference written in any string field of any tool call, a subagent's included, is replaced by the value before the tool runs. The common part of the lens brief (about 7 KB) was stored as one value, and each of the eleven Agent prompts began with the reference followed by the lens's own part.
- **What happened:** at least two delegates (`performance`, `patterns`) reported that the prompt carried the literal reference; they read the value with the plugin's `read` operation, one of them after opening a file its bounds excluded. No verbatim excerpt was kept — the reports were summarized. In a `Write` call of the same session the same reference was expanded.
- **Expected:** the delegate's prompt carries the value.
- **Way around:** the delegates read the value themselves; later briefs of this task are written out in full.
- **Proposed fix:** expand references in the `prompt` field of the Agent tool, or name that field as an exception in the tool description.
- **Owner's answer (2026-12-24, the session of the ClaudeMods project, not verified here):** the `prompt` and `description` of the Agent tool and the `description` of Bash are never expanded, by design — an expanded prompt would put a value, a secret included, into the delegate's prompt and transcript; all eleven prompts of this run carried the literal reference, in the foreground and the background alike. The defect is the tool description, which promises "any string field of any tool call"; recorded there as `TD_20261224_150609_agent-prompt-description` (candidate), not fixed yet.
- **Working forms for a shared brief:** write it to a file and give each delegate the path; or keep it as a value and tell the delegate in plain words to read the value by its name with the plugin's `read` operation first — a delegate's own tool calls do expand references.
- **Relevant docs:** — (no project document)
- **Feasibility (at capture):** outside the project; the record reaches the plugin's author through the developer.
- **Scope / suggested phase:** none in this project.
- **Return trigger:** the next task that meets the defect again (add its task id here), or a newer version of the plugin whose tool description names the exception (then `dropped`).

### TD_20261224_143115_dev-flow-lens-role-gaps — gaps of the dev-flow skill met by the code audit

> **Status:** candidate — **Created:** 2026-12-24 — **From:** audit `task_20261224_140702_audit-code` (agent-initiated; `improvement` for the skill maintainer)

- **Artifact:** the dev-flow skill at `~/.claude/skills/dev-flow`, commit 21a66f9 (2026-12-23): `roles/code-audit-lens.ai.md`, `references/delegation.md` § How, `phases/audit.md` § Step 9.3.
- **What the work asked of it, what happened, what was expected:**
  1. The `performance` lens vocabulary has no type for a blocking call on the event loop; the lens invented `perf:blocking`. Expected: a type for it, or a rule for a finding outside the vocabulary.
  2. The role file says "NEVER run git"; the `specifications` lens needs `git log` reads to date the removal of a contract, and the brief did not say they are allowed. Expected: read-only git named as allowed.
  3. The brief's `Cut limit:` line takes its value from the profile; this project has no profile, the brief carried none, and eight of eleven delegates lost rounds to shell results cut at about 5–9 KB. Expected: a way for the main agent to state the cut it has itself seen in the session.
  4. Step 9.3 persists the plan and the run report only; the plan's traceability names 210 lens findings whose files stay in the session's scratch folder. Expected: either a place for the lens findings or a line saying they are not kept.
- **Way around:** the lens used its own type; the main agent noted the allowed reads afterwards; delegates switched to file reads; the plan states that lens files are not kept.
- **Proposed fix:** one line each in the three files named above.
- **Relevant docs:** — (no project document)
- **Feasibility (at capture):** outside the project; the record reaches the skill maintainer through the developer.
- **Scope / suggested phase:** none in this project.
- **Return trigger:** the next `audit code` run that meets one of them again, or a newer skill version that no longer shows them (then `dropped`).
