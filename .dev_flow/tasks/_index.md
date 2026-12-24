# Tasks Directory Index

Each file here is the shared working space for one research topic, feature, or fix; several agents may contribute in parallel.

The parent file [`../active_context.md`](../active_context.md) is a thin dashboard derived from these files; if it ever drifts, this directory wins.

## Conventions

**Filename:**
- `task_<TRACEABLE_ID>.md` when the task is tied to a concept/spec/plan (e.g. `task_C_AUTH.md`, `task_SP_RATE_LIMITER.md`, `task_PL_PAYMENTS.md`).
- `task_YYYYMMDD_HHMMSS_<slug>.md` otherwise. The slug is 1–3 kebab-case words (e.g. `task_20260520_143022_refactor-auth.md`).

**Collaboration model:** a task is a shared file. Each contributor owns one **Subtask block** and its own tagged entries, appends to shared sections, and **must not rewrite another contributor's content**. Coordination happens via the file's **Coordination Notes**. Full rules: `phases/status.md` → Collaboration Model (dev-flow skill).

**Lifecycle:**
- A task is created with one Subtask (the creator's work).
- Other contributors join by adding a new Subtask block. They are also added to the task's `Contributors` field.
- Each Subtask is marked `done` by its author when finished.
- When all Subtasks are `done`, any contributor may set the task's overall `Status: done`.
- Completed tasks stay here for ~30 days, then move to `../session_history/` — except a task file that still holds an open proportionality row.

**No exclusive locks** and no time-based takeover. To continue a stale line of work, add a *new* Subtask block referencing the original; the original stays untouched as a historical record.

## Active Tasks

- [task_C_PO](task_C_PO.md) — `claude-session, claude-fable` — `implement` — Pipeline Processing Optimization
- [task_C_TAC](task_C_TAC.md) — `claude-session` — `verify` — EMA strategy doc + adaptive-threshold gate
- [task_C_SND](task_C_SND.md) — `claude-session, claude-fix-noise` — `implement` — Sensor Noise Detection & Removal

## Recently Completed

- [task_20261224_140702_audit-code](task_20261224_140702_audit-code.md) — done 2026-12-24 — code audit of the whole codebase: refactoring plan of 38 findings, architecture map, harvested rules and skills; the plan waits for the developer's approval
- [task_20261224_132850_audit-all](task_20261224_132850_audit-all.md) — done 2026-12-24 — audit of `.dev_flow/`, `docs/` and tests applied; eleven proposals wait for the developer
- [task_PL_REFACTOR](task_PL_REFACTOR.md) — done 2026-06-21 — five passes over the code-audit plan landed (CF-01, CF-02 WEIGHTED, CF-03, CF-04, CF-07, CF-10); the plan keeps nine open top items
- [task_C_MOT_stream_gate](task_C_MOT_stream_gate.md) — done 2026-05-24 — block frame-diff motion gate shipped; one Subtask block still `in-progress`
- [task_C_CAM_fix_params](task_C_CAM_fix_params.md) — done 2026-05-22 — adaptive camera parameter docs shipped; its Subtask block still `in-progress`

Older completed tasks: [`../session_history/session_2026-12-24.md`](../session_history/session_2026-12-24.md) holds the 16 task files archived on 2026-12-24.

---

*Tasks index is regenerable. Any dev-flow command may rebuild it by listing `task_*.md` files in this directory. See `phases/status.md` (dev-flow skill).*
