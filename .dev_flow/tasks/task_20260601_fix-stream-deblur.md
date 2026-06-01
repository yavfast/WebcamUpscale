# Task: Fix — stream mode silently skips DeBlur stage

| Field | Value |
|-------|-------|
| **Task ID** | 20260601_fix-stream-deblur |
| **Created** | 2026-06-01 |
| **Last updated** | 2026-06-01 |
| **Status** | done |
| **Contributors** | claude-session |

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | code — `src/webcam_upscale/streaming.py` |
| **Phase** | fix |
| **Traceable ID** | n/a (touches SP_WUS_02_16-18 stream contract → propagate flagged) |

## Description

Користувач: «не працює deblur — нема реакції на включення цієї опції в UI».
Корінь: потоковий цикл `_StreamContext._processing_loop` виконував
pre-correction → accumulation → upscale → fft_filter, **без етапу [5] DeBlur**,
який присутній лише в батч-конвеєрі (`pipeline.run_pipeline`). Для живої камери
(основний UI-сценарій) увімкнення DeBlur не давало ефекту. Батч-шлях і UI-збірка
конфіга справні. Фікс: дзеркально додано етап DeBlur між accumulation і upscale.

— *claude-session*

## Subtasks

### Subtask: Wire DeBlur into stream processing loop

- **Author:** claude-session
- **Status:** done
- **Goal:** Stream loop honours the UI deblur toggle, mirroring the batch stage

**Progress:**
- [x] Trace UI→API→pipeline→stream deblur path (Explore subagent)
- [x] Confirm break point: `streaming.py` loop omits restoration (pipeline.py:271-288 has it)
- [x] Interview: chosen "just mirror batch", no FPS guard
- [x] Implement — import `restore_image`/`estimate_psf`/`DeblurMethod`/`PSFEstimationMethod`; insert [5] DeBlur block after accumulation, before upscale
- [x] Verify — 79/79 pytest; functional smoke: Wiener deblur ON changes stream output (Δ=0.05) vs OFF (0.0); dev server restarted, active
- [x] Pre-commit review (clean-context subagent) — PASS, no blockers
- [x] Manual live verify (user): deblur visibly applies in stream — confirmed
- [x] Propagate SP_WUS v2.2 (ProcessingLoop stage list) + commit → 9fd508a

**Activity:**
- 2026-06-01: Done — committed in 9fd508a (with deblur params + CPU opt). User confirmed live. SP_WUS v2.2 documents the stream stage list to prevent recurrence
- 2026-06-01: Implemented stream DeBlur stage (streaming.py); 79/79 pytest, smoke confirms effect. Awaiting review + commit approval

## Coordination Notes

*(none)*

## Blocking Issues

*(none)*

## Relevant Context

| Item | Source | Contributor |
|------|--------|-------------|
| Batch DeBlur stage (reference impl) | `pipeline.py:271-288` | claude-session |
| Stream loop (fix site — after accum, before upscale) | `streaming.py:_processing_loop` | claude-session |
| restore_image / estimate_psf signatures | `restoration.py:61,235` | claude-session |
| Stream contract to propagate (now includes stage [5]) | `SP_WUS_02_16-18` | claude-session |

## Shared Activity Log

- 2026-06-01: Fix implemented + verified (79/79 pytest, functional smoke OK). review-pending → commit approval. Propagate SP_WUS stream contract flagged — claude-session
- 2026-06-01: Task created — stream mode silently skips DeBlur — claude-session

---

*Shared file — see [phases/status.md](../../../../.claude/skills/dev-flow/phases/status.md).*
