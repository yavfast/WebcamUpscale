# Task: Fix — UI dropdown settings not restored after page refresh

> **Task ID:** `task_20260601_ui-state-restore`
> **Created:** 2026-06-01 18:00
> **Last updated:** 2026-06-01 18:20
> **Status:** `done`
> **Contributors:** `claude-session`

## Current Work Item

| Field | Value |
|-------|-------|
| **Document** | `code` — [static/app.js](../../static/app.js) `_applyFields` |
| **Pipeline phase** | `fix` |
| **Traceable ID** | n/a (client-side bug; relates to SP_WUS UI state sync) |

## Description

Reported: selected UI settings are not restored after a web-page refresh.
Root cause (confirmed): `_applyFields` validates a restored SELECT value with
`el.querySelector('option[value="${val}"]')`, which matches the `value` HTML
**attribute**. Most selects in index.html use bare `<option>TEXT</option>` with no
`value=` attribute (value derives from text content), so the selector returns null
and restore is skipped for those dropdowns. Inputs and the two value=-carrying selects
(streamStrategy, emaAdaptiveMode) restore correctly — which is why saving looked fine
(.ui_state.json rev 405 holds the values) but dropdowns reverted to defaults on reload.
Fix: match by the option `.value` *property* (reflects text content when no attr).
— `claude-session`

## Subtasks

### Subtask: Fix select-restore + test
> Author: `claude-session` — Created: 18:00 — Last updated: 18:20 — Status: `done`

**Goal:** Make `_applyFields` restore bare-option selects; add a regression guard.

**Progress:**
- [x] Diagnose: attribute-vs-property mismatch in SELECT restore guard
- [x] Patch `_applyFields` (match by option `.value` property)
- [x] Verify: node harness drives real `_applyFields` → bare-option select restores (PASS); 88 pytest still green
- [ ] Open (user): live refresh check, then commit approval

**Activity:**
- 18:00 — Root cause confirmed (deblurMethod=RICHARDSON_LUCY persisted but unmatchable by [value=] selector)
- 18:10 — Fixed + verified via DOM-stub harness. Finding: no JS test seam (client untested); secondary: seed-on-empty gap leaves 27 never-touched fields unpersisted (low impact, separate)

## Coordination Notes

- 18:00 [claude-session] — standalone /dev-flow fix; fresh task per fix-phase rule.

## Blocking Issues

[No blockers yet.]

## Relevant Context

| Type | Name / Path | Note (added by) |
|------|-------------|-----------------|
| Code | `static/app.js` `_applyFields` (~L1277) | SELECT restore guard bug (`claude-session`) |
| Code | `static/index.html` | bare `<option>` (no value=) on most selects (`claude-session`) |
| Data | `.ui_state.json` | rev 405; holds values that fail to restore (`claude-session`) |

## Shared Activity Log

- 18:00 [claude-session] — created task; root cause confirmed; fix pending

---

*Shared file — see [phases/status.md](../phases/status.md).*
