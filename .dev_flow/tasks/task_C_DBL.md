# Task: DeBlur — adaptive auto-stop Richardson-Lucy (Khetkeeree 2020)

> **Task ID:** `task_C_DBL`
> **Created:** 2026-06-01 16:00
> **Last updated:** 2026-06-01 17:40
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `concept` — [deblur.concept.md](../../docs/deblur.concept.md) (+ SP_DBL contract update) |
| **Pipeline phase** | `implement` (code + tests done; review/verify pending) |
| **Traceable ID** | `C_DBL` |

## Description

Add an adaptive iteration-count mode to Richardson-Lucy deconvolution based on
Khetkeeree 2020 (modified-Tikhonov stopping criterion). PoC confirmed: a blind
stopping rule `e(k)=½‖g−p⊗f̂‖² + α‖(f̂−g)/g‖²`, stop when `e(k)>e(k−1)`, tracks the
PSNR-optimal iteration count to within ~0.02 dB on representative (midtone, natural)
frames, and prevents the current fixed-N default (30) from over-iterating and
amplifying noise (measured −4..−9 dB at N=10..50 on low-noise input). The criterion
is conservative (biases toward fewer iterations) — the safe direction for our
denoise-first, post-accumulation pipeline. α is the only material knob; the `1/g`
denominator `eps` had no effect. — `claude-session`

## Subtasks

### Subtask: Concept + spec for adaptive RL
> Author: `claude-session` — Created: 16:00 — Last updated: 17:40 — Status: `done`

**Goal:** Extend C_DBL / SP_DBL with the auto-stop RL mechanism, config fields, and
contract changes; record design decisions surfaced during authoring.

**Progress:**
- [x] Read 3 source papers; ranked relevance (Khetkeeree = primary)
- [x] PoC: auto-stop vs fixed-N vs oracle (real frame + synthetic); findings logged
- [x] Interview 3 design forks → DEC_01 always-auto, DEC_02 default-ON, DEC_03 α exposed (def 4.0)
- [x] Update deblur.concept.md (mechanism §3.1.5 + Design Decisions DEC_01..03)
- [x] Update deblur.sp.md v1.2 (rl_max_iterations + rl_alpha, RestoreImage RL contract, verification)
- [x] Update deblur.plan.md (reopened; Phase 5 added)
- [x] Implement Phase 5: models.py (rl_max_iterations/rl_alpha + validators), restoration.py (auto-stop loop, conv reuse), UI (index.html + app.js), tests
- [x] Functional tests: 87 pytest pass (4 RL tests: convolver-reuse, autostop converge/cap, error-minimum, inexact-PSF)
- [x] `/dev-flow review` (clean-context subagent): PASS w/ warnings, no blockers. Fixed: cap test renamed+split (idempotent-above-stop + hard-cap≥2 honesty), spec EPS floors documented (1e-3 noise / 1e-6 conv). 88 pytest pass
- [x] Committed a86d115 ([C_DBL][SP_DBL][PL_DBL]); ext_docs PDFs intentionally excluded
- [ ] Open (user): live UI verify of [5] DeBlur RICHARDSON_LUCY on a blurry source (commit was user-initiated before live verify)

**Activity:**
- 16:00 — Task created; PoC complete (/tmp/rl_autostop_poc.py, /tmp/rl_autostop_synth.py)
- 16:20 — Interview resolved (always-auto / default-ON / α exposed); concept v1.1, spec v1.2, plan Phase 5 authored
- 16:35 — DEC_04 recorded: keep custom RL loop over skimage (no per-iteration hook, would regress C_PO); skimage kept for blind + reference-test; plan tech-decisions/notes corrected
- 17:05 — Phase 5 implemented (models/restoration/UI); 87 pytest pass; e2e smoke OK (focus-guard correctly reverts on soft frame); server restarted on :8000
- 17:40 — Committed a86d115; task done. Open: user live UI verify (commit was user-initiated pre-verify)
- 17:25 — Pre-commit review PASS (warnings only, no blockers); applied 3 warning fixes (test honesty ×2, spec EPS doc); 88 pytest pass. Review found: auto-stop cap is essentially never binding (e(k) min hit by iter ~2 on all inputs)

## Coordination Notes

- 16:00 [claude-session] — Starting C_DBL adaptive-RL concept change; PoC evidence in task Description.

## Blocking Issues

[No blockers yet.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Concept | `docs/deblur.concept.md` | C_DBL — target of the change (`claude-session`) |
| Spec | `docs/deblur.sp.md` | SP_DBL_01_01 RestorationConfig, SP_DBL_02_03 RestoreImage (`claude-session`) |
| Code | `src/webcam_upscale/restoration.py:186` | `_richardson_lucy` — convolver already optimized (C_PO) (`claude-session`) |
| Paper | `ext_docs/Khetkeeree_2020_...pdf` | Modified-Tikhonov optimal RL iteration (`claude-session`) |
| PoC | `/tmp/rl_autostop_poc.py`, `/tmp/rl_autostop_synth.py` | Throwaway validation; not production (`claude-session`) |

## Shared Activity Log

- 16:00 [claude-session] — created task; subtask "Concept + spec for adaptive RL" in-progress

---

*This is a shared file. Each contributor owns their own subtask block and
their own tagged entries in shared sections. See [phases/status.md](../phases/status.md).*
