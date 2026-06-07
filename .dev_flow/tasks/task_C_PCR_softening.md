# Task: Pre-correction — mathematically-grounded adaptive tone curve (anti-clipping)

> **Task ID:** `task_C_PCR_softening`
> **Created:** 2026-06-07 09:40
> **Last updated:** 2026-06-07 10:05
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `concept/spec/plan/code` — `docs/pre_correction.*` + `src/webcam_upscale/pre_correction.py`, `models.py` |
| **Pipeline phase** | `do` (concept → spec → plan → implement → test → review → verify) |
| **Traceable ID** | `C_PCR / SP_PCR / PL_PCR` |

## Description

User reported that pre-correction brightness/colour algorithms either strongly
over-expose or strongly darken the image, and asked whether softening
coefficients (logarithmic / inverse-exponential) can keep corrections away from
the extremes of brightness/saturation. Math audit found:

1. **Adaptive gamma branches inverted** (`pre_correction.py:82-89`): dark image
   (`mean<0.4`) → `gamma=0.7` → `x^(1/0.7)=x^1.43` → *darker*; bright image →
   *brighter*. Pushes away from target — root cause of the symptom.
2. **Auto-levels** percentile-stretch forces low→0/high→1 (max/min by
   construction) and blows up `1/(high-low)` on low-contrast scenes.
3. **White-balance** gains unbounded (`gray_mean/1e-6` → ~1e5), not
   luma-preserving → colour blowout.
4. **Exposure** multiply hard-clips highlights to 1.0.

Fix (user-approved design, Option A): replace the brightness/contrast logic with
an adaptive **tone-response curve** on luminance L:
`T1(L)=L^γ_eff` with grounded `γ=ln(t)/ln(m)` damped by `tone_strength`, then
inverse-S `T(L)=T1 + (a/2π)·sin(2π·T1)` (lift shadows / compress highlights),
`a` adaptive to clipping. Endpoints fixed (T(0)=0,T(1)=1), monotonic, no
clipping. WB: log-damped + clamped + luma-preserving. Exposure: inverse-exp soft
shoulder. Auto-levels: headroom + gain-cap + strength blend. — `claude-session`

## Subtasks

### Subtask: Adaptive tone curve + softened corrections
> Author: `claude-session` — Created: 09:40 — Last updated: 10:05 — Status: `done`

**Goal:** Implement the grounded adaptive tone curve and bounded WB/exposure/levels
operators across docs + code + UI + tests.

**Progress:**
- [x] Math audit + numeric confirmation of gamma inversion
- [x] Design forks resolved with user (Option A curve; full cycle; new config fields)
- [x] C_PCR concept (§3.1b + DEC_01/02), SP_PCR spec, PL_PCR Phase 2
- [x] models.py fields/validators + pre_correction.py tone curve/WB/exposure/levels
- [x] UI sliders (index.html + app.js + state-sync list)
- [x] Tests (test_pre_correction_tone.py + updated WB test); full suite 196 passed
- [x] Clean-context review (no blockers; WB comment softened) → server restarted → manual verify steps provided
- [x] Review phase: all gates PASS, rules compliant; user verified live + approved commit

**Activity:**
- 10:05 — Review PASS, user verified live + approved commit. Subtask done; committed 33e64f8 [C_PCR][SP_PCR][PL_PCR].
- 10:15 — Implemented + tested; 196 pytest pass. WB clamp reordered (luma-preserve→clamp last). Next: review.
- 09:40 — Audited 4 corrections; confirmed gamma inversion numerically; user approved Option A.

## Coordination Notes

- 09:40 [claude-session] — starting concept update.

## Blocking Issues

[No blockers yet.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Concept | `docs/pre_correction.concept.md` | C_PCR — correction philosophy (`claude-session`) |
| Spec | `docs/pre_correction.sp.md` | SP_PCR §01 fields, §02 PreCorrectImage pseudocode (`claude-session`) |
| Code | `src/webcam_upscale/pre_correction.py` | the 4 corrections to fix (`claude-session`) |
| Code | `src/webcam_upscale/models.py:830` | PreCorrectionConfig fields/validators (`claude-session`) |
| UI | `static/app.js:828` `buildPreCorrectionConfig`, `static/index.html:114` | client config knobs (`claude-session`) |

## Shared Activity Log

- 10:05 [claude-session] — task done; review PASS, user verified live + approved commit.
- 09:40 [claude-session] — created task; math audit done, design approved (Option A).

---

*Shared file. Each contributor owns their own subtask block. See
[phases/status.md](../phases/status.md).*
