# Task: C_TAC — Document EMA streaming accumulation strategy

| Field | Value |
|-------|-------|
| **Task ID** | C_TAC |
| **Created** | 2026-05-27 |
| **Last updated** | 2026-05-30 |
| **Status** | in-progress |
| **Contributors** | claude-session |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `docs/temporal_accumulation.{concept,sp,plan}.md` |
| **Phase** | verify |
| **Traceable ID** | C_TAC / SP_TAC / PL_TAC |

## Description

Документ C_TAC описував batch-стратегії (MEAN/MEDIAN/WEIGHTED/SUBPIXEL),
subpixel fusion та streaming block-motion gate, але **EMA** — дефолтну
streaming-стратегію накопичення (`RollingAccumulator._update_ema`,
`StreamAccumulationStrategy.EMA`, контракт SP_TAC_02_02) — у концепті не
описано. Ця задача заповнює прогалину: додає опис EMA-фільтра (рекурсивне
IIR-згладжування для компенсації дрібного залишкового шуму сенсора, chroma-aware,
mask-aware). Documentation-only — код і контракт не змінюються.

— *claude-session*

## Subtasks

### Subtask: Add EMA description to C_TAC concept

- **Author:** claude-session
- **Status:** in-progress
- **Goal:** Document the existing EMA streaming accumulation strategy in §3 Mechanisms

**Progress:**
- [x] Read C_TAC concept + SP_TAC + streaming.py EMA implementation
- [x] Confirm gap: EMA implemented + in SP_TAC_02_02 but absent from concept §3.1 strategy list
- [x] Add §3.3 "Streaming Accumulation Strategies — EMA" + §1.1 lead + metadata/changelog (v1.6)
- [x] Resolve scope contradiction: §1.2 IS-NOT "temporal filtering" was stale vs streaming EMA
- [x] Add proposed adaptive-threshold EMA gate §3.3.1 + Design Decisions §5 (DEC_01) — forks settled via interview (v1.7)
- [ ] Review (clean-context subagent) + commit approval

**Activity:**
- 2026-05-27: Refined threshold model after user challenge (shadows noisier despite shot-noise √luma): pure √luma → `k·√(a+b·y)` (read-noise floor `a` keeps shadow threshold non-zero). Updated §3.3.1 + DEC_01 + changelog
- 2026-05-27: Interview Mode settled 3 forks (apply mode = hard|soft selectable; threshold = √luma→√(a+b·y); gate relation = independent option). Added §3.3.1 (proposed) + §5 DEC_01, v1.7 metadata+changelog
- 2026-05-27: Added §3.3 EMA section (IIR formula, chroma α×0.25, mask reset, IIR-vs-FIR table), §1.1 lead, v1.6 metadata+changelog. Renumbered block-motion→§3.4 / edge-cases→§3.5 (anchors kept immutable). Fixed stale §1.2 IS-NOT boundary
- 2026-05-27: Gap confirmed via grep — concept §3.1 lists only batch strategies; EMA only appears in invariants/chroma mentions

### Subtask: Spec adaptive-threshold EMA (SP_TAC)

- **Author:** claude-session
- **Status:** in-progress
- **Goal:** Carry C_TAC §3.3.1 + DEC_01 into SP_TAC contracts/data structures

**Progress:**
- [x] Add `AdaptiveEmaThresholdConfig` data structure (SP_TAC_01_04)
- [x] Update UpdateRollingAccumulator contract (SP_TAC_02_02): EMA adaptive pseudocode + invariant
- [x] Validation rules (SP_TAC_03_02) + verification (SP_TAC_04_01/04_03)
- [x] Design Decisions §05 (SP_TAC_DEC_01: nested config + k+(a,b))
- [x] Embed `ema_adaptive_threshold` into StreamConfig (SP_WUS_01_28); SP_WUS → v2.1
- [ ] Review + commit approval

**Activity:**
- 2026-05-27: SP_TAC → v1.6 (adaptive threshold config + contract + §05 DEC); SP_WUS → v2.1 (StreamConfig field). Flagged pre-existing SP_WUS drift (motion_gate→block_motion stale)

### Subtask: Plan adaptive-threshold EMA (PL_TAC)

- **Author:** claude-session
- **Status:** in-progress
- **Goal:** Break SP_TAC_01_04 + EMA contract change into implementation phases

**Progress:**
- [x] Add PL_TAC Phase 3 (3.1 model, 3.2 `_update_ema` gate, 3.3 hot-update, 3.4 UI, 3.5 tests)
- [x] Technology Decisions rows (vectorized NumPy, per-pixel α arrays, Pydantic validator) — no contested fork → no interview
- [x] Reconcile PL_TAC Phase 2 → done (block-motion gate landed); PL_TAC → v1.4
- [x] Review (PASS w/ warnings) + commit design unit → 5fd4867
- [x] Implement PL_TAC Phase 3 (models/streaming/UI + 16 tests; full suite 79 passed)
- [x] Pre-commit review (clean-context subagent) — PASS w/ warnings; W1/W2/W5 fixed (count, SOFT-ramp test, grayscale test)
- [x] Verify (automated): regression 79/79 pytest; integration covered by test_adaptive_ema.py (real RollingAccumulator+models+hot-update); live API wiring — server 200, PATCH round-trip on emaAdaptive* fields OK + persisted
- [x] Commit — code committed 2738642 (`[PL_TAC]` Phase 3); audit/context committed 685bfd7
- [ ] Live visual verify (manual, user): HARD/SOFT gate on a real stream — see checklist below

**Activity:**
- 2026-05-27: Review fixes — corrected test count (16, not 18), reworked SOFT-step test to land g∈(0,1) ramp (was saturating to g=1≡HARD), added grayscale-path gated test (W5). 16/16 adaptive tests green
- 2026-05-27: Implemented Phase 3 — `EmaThresholdMode`+`AdaptiveEmaThresholdConfig` (models.py), `_adaptive_ema_gain`+gated `_update_ema` (HARD/SOFT, YCrCb+grayscale) + `_ema_adaptive` hot-update (streaming.py), `emaAdaptive*` EMA-only UI group + `buildAdaptiveEmaConfig()` (static/), `tests/test_adaptive_ema.py`. PL_TAC v1.5, Phase 3 [DONE]
- 2026-05-27: PL_TAC v1.4 — Phase 3 authored (models.py + streaming.py + static/ + tests), tech decisions, Phase 2 marked done. Touchpoints: streaming.py:236-252/638, models.py StreamConfig, index.html:125, app.js:777

## Coordination Notes

- 2026-05-30 [claude-audit] — Audit reconciled the Current Work Item phase review → **verify** (review subtasks show PASS; pre-commit fixes W1/W2/W5 landed; the only open step is Verify + commit approval). Dashboard + catalog phase fields aligned (were `implement`/`plan`). No subtask blocks touched. PL_TAC Phase 3 code is implemented but uncommitted in the working tree.

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| EMA impl: result=α·cur+(1−α)·prev, chroma α×0.25, mask reset | `streaming.py:220-252` | claude-session |
| EMA is default streaming strategy; ema_alpha=0.3 | `models.py:1227-1228` | claude-session |
| StreamAccumulationStrategy: EMA, ROLLING_MEAN/WEIGHTED/SUBPIXEL | `models.py:136-140` | claude-session |
| Streaming contract references EMA semantics | `SP_TAC_02_02` | claude-session |

## Shared Activity Log

- 2026-05-30: Verify phase (automated) PASS — regression 79/79 pytest; integration covered by test_adaptive_ema.py; live API wiring confirmed (server up, emaAdaptive* PATCH round-trip OK, reverted to safe defaults). Code already committed 2738642 / context 685bfd7. Remaining gate: manual live visual verify of HARD/SOFT gate on a real stream (user) — claude-session
- 2026-05-27: Implemented PL_TAC Phase 3 (adaptive-threshold EMA gate) — models.py + streaming.py + static/ + tests/test_adaptive_ema.py. Plan v1.5, Phase 3 [DONE]. 78/78 pytest. Next: pre-commit review → verify → commit approval — claude-session
- 2026-05-27: Committed design unit (C_TAC v1.7 / SP_TAC v1.6 / SP_WUS v2.1 / PL_TAC v1.4 + C_PO fix) → commit 5fd4867. Next: implement PL_TAC Phase 3 — claude-session
- 2026-05-27: Review (clean-context subagent) — PASS WITH WARNINGS, no blockers. Fixed W1 (SOFT thr→0 ÷0 guard: floor thr at ε, in SP_TAC+PL_TAC) and W3 (SP_WUS ema_alpha default 0.1→0.3 to match code). W4 (motion_gate drift) / W5 (cosmetic anchors) left flagged — claude-session
- 2026-05-27: Plan phase — PL_TAC v1.4 Phase 3 (adaptive-threshold EMA: models/streaming/UI/tests); Phase 2 reconciled to done — claude-session
- 2026-05-27: Spec phase — SP_TAC v1.6 (AdaptiveEmaThresholdConfig SP_TAC_01_04, contract, §05 DEC_01) + SP_WUS v2.1 (StreamConfig field) — claude-session
- 2026-05-27: Task created — concept phase to document EMA strategy in C_TAC — claude-session
