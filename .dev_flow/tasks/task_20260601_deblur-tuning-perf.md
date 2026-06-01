# Task: DeBlur param UI + stream performance

| Field | Value |
|-------|-------|
| **Task ID** | 20260601_deblur-tuning-perf |
| **Created** | 2026-06-01 |
| **Last updated** | 2026-06-01 |
| **Status** | done |
| **Contributors** | claude-session |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | code — `static/`, `src/webcam_upscale/restoration.py`, docs `deblur.sp.md` |
| **Phase** | fix (A: UI params) → optimization (B: stream perf) |
| **Traceable ID** | SP_DBL / C_PO (perf) |

## Description

Дві вимоги після того, як deblur запрацював у стрімі: (A) вивести у UI
налаштування параметрів deblur (Wiener SNR, R-L iterations) + PSF-оцінку
окремою підсекцією — бекенд `RestorationConfig` уже їх підтримує, треба лише
експонувати в UI; (B) просадка FPS у стрімі при незавантаженому CPU. Діагноз:
обробка стріму однопотокова (`streaming.py` один `_processing_thread`) на 16
ядрах → одне ядро = ~6% CPU; найважче — FFT-деконволюція (R-L: 2×fftconvolve
× 20-30 iter). Рішення (вибір користувача): спершу дешеві CPU-виграші з
оптимізованим FFT (`cv2.dft`/`cv2.idft`) + кеш PSF/kernel-FFT між кадрами;
повний GPU-офлоуд — окремо як C_PO.

— *claude-session*

## Subtasks

### Subtask: A — expose deblur params in UI

- **Author:** claude-session
- **Status:** done
- **Goal:** UI controls for wiener_snr, rl_iterations + PSF subsection (estimation/kernel/sigma/radius); conditional per method; persisted + hot-update

**Progress:**
- [x] Map UI-state plumbing (generic `_STATE_FIELDS`; free-dict PATCH; hot-update via /api/stream/update)
- [x] index.html [5] panel: wienerSnr, rlIterations + PSF subsection (estimation/kernel/sigma/radius)
- [x] app.js: refs, _STATE_FIELDS, buildRestorationConfig reads controls, updateDeblurVisibility() + listeners
- [x] Light doc note (deblur.sp.md v1.1) + changelog
- [x] Verify: 79/79 pytest; node --check OK; RestorationConfig validates 3 method variants; live UI serves controls + PATCH round-trip persists
- [x] Pre-commit review (clean-context) — PASS, no blockers (warnings: manual out-of-min numerics → benign 400)
- [ ] **Next:** commit approval (with stream-deblur fix) — then start B

**Activity:**
- 2026-06-01: Implemented A — UI controls + conditional visibility + state-sync; fixed rl_iterations default 20→30 to match model. Verified end-to-end. Awaiting review

### Subtask: B — stream deblur CPU optimization

- **Author:** claude-session
- **Status:** done
- **Goal:** Recover FPS via faster/cached FFT in restoration.py; tune defaults

**Progress:**
- [x] Prototype + verify each optimization vs numpy/scipy reference (Δ≤1e-4)
- [x] Wiener: cv2.dft + cached filter H (4.9× core, 107→22ms); R-L: precompute+reuse kernel FFTs via scipy.fft (1.4×); measure_focus: cv2.dft (2.3×, ×2/frame)
- [x] tests/test_restoration_perf.py (Wiener/R-L incl. asymmetric mirror, measure_focus, cache) — 4 pass; full suite 83
- [x] Bench: WIENER stage 720p ~280→150 ms (~3.5→7 fps); server restarted
- [x] Pre-commit review (clean-context) — PASS; warnings (hi-SNR float32, R-L sym-kernel) addressed in tests
- [ ] **Next:** manual live verify on real stream (user) → then commit fix+A+B

**Activity:**
- 2026-06-01: Implemented + verified all 3 opts (cv2.dft Wiener+cache, R-L kernel reuse, cv2 measure_focus). Behavior-preserving (Δ≤1e-4). Review PASS. Awaiting user live verify
- 2026-06-01: Scoped; chosen cheap-CPU-wins-first. GPU offload deferred to C_PO

### Subtask: C — fix: invalid psf_kernel_size → 422 silent no-op

- **Author:** claude-session
- **Status:** done
- **Goal:** Deblur silently did nothing in stream — root-caused to UI emitting an invalid config

**Progress:**
- [x] Diagnose via [DEBUG-deblur] instrumentation + /api/logs + journalctl: stream gate stayed `stages.deblur=False`; `POST /api/stream/update` → **422**; `pushStreamConfig` swallowed it
- [x] Root cause: user's `psfKernelSize=8` (even) → RestorationConfig invalid (must be odd 3..51) → whole PipelineConfig 422 → stream kept old NONE config
- [x] Fix: `buildRestorationConfig` coerces all numerics (odd-snap kernel, clamp sigma/radius/snr/iters); snap kernel input on change + heal stale value; `pushStreamConfig` surfaces rejection instead of silent catch
- [x] Remove [DEBUG-deblur] instrumentation from streaming.py; 83/83 pytest; healed persisted psfKernelSize 8→9
- [ ] **Next:** user live re-verify (deblur visibly applies in stream)

**Activity:**
- 2026-06-01: Root-caused the "deblur does nothing" report to an even psf_kernel_size making the stream-update config 422 (silently swallowed). Fixed client-side coercion + surfaced the error. Removed debug instrumentation

## Coordination Notes

- 2026-06-01 [claude-session] — The A-phase review's warning (manual even/out-of-range numeric → backend 400) materialized as the live "deblur does nothing" bug: even kernel → 422 → silent. Lesson: UI numerics mapping to backend-validated params must coerce client-side, and config-update errors must not be swallowed. Rule candidate.

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| RestorationConfig params (all backend-supported) | `models.py:485-524` | claude-session |
| buildRestorationConfig hardcodes params | `static/app.js:695-710` | claude-session |
| UI-state generic apply/collect | `static/app.js:1212-1241,1305-1319` | claude-session |
| Single processing thread (FPS root cause) | `streaming.py:527` | claude-session |
| FFT deblur hot paths (R-L worst) | `restoration.py:106,129` | claude-session |
| C_PO concept (GPU offload, draft) | `docs/pipeline_optimization.concept.md` | claude-session |

## Shared Activity Log

- 2026-06-01: **Done** — committed in **9fd508a** (code + SP_WUS v2.2 / SP_DBL v1.1 / C_PO changelog + client-config-validity rule + tests). User verified deblur live. All subtasks A/B/C done — claude-session
- 2026-06-01: Holistic pre-commit review (clean-context) over full set (stream-deblur fix + A + B + C) — **PASS**, no blockers; 4 minor warnings (acceptable). Closed the actionable one: added `tests/test_stream_deblur.py` (stream applies [5] DeBlur). Full suite 84 passed — claude-session
- 2026-06-01: Task created — A (deblur param UI, small fix) + B (stream perf, cheap CPU wins w/ cv2.dft). GPU offload deferred to C_PO — claude-session

---

*Shared file — see [.claude/skills/dev-flow/phases/status.md](../../../../.claude/skills/dev-flow/phases/status.md).*
