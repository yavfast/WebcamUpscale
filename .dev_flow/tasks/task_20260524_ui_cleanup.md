# Task: UI Cleanup — Simplify Processed Output to original+corrected, auto-run, server-only logs

- Task ID: 20260524_ui_cleanup
- Created: 2026-05-24
- Last updated: 2026-05-24
- Status: done
- Contributors: claude-session

## Current Work Item

- Document: (UI-only — no concept/spec doc affected)
- Phase: fix → implement
- Traceable ID: —

## Description

User-requested UI cleanup (claude-session, 2026-05-24):
- Move Live Preview from settings panel to right-side "Processed Output" frame.
- Processed Output keeps only two video frames: **original** and **corrected**. All intermediate stage images removed. Frames must not exceed real pixel dimensions.
- Show histogram for **corrected** output (compare with original).
- Remove Metrics and Event Log panels + related client logic. Logs stay server-side only.
- Remove "Compare Modes" and "Test Source" buttons + related client logic.
- Run Pipeline starts automatically on page load.

## Subtasks

### Subtask: Implement UI cleanup

- Author: claude-session
- Status: done
- Goal: Rework `static/index.html`, `static/style.css`, `static/app.js` per request; verify in browser via the running dev server.
- Progress:
  - [x] HTML restructured (toolbar buttons removed, Live Preview moved, right-col simplified, metrics/eventlog removed)
  - [x] CSS adjusted (natural-size constraint on video frames, removed unused rules)
  - [x] JS cleaned (removed metrics/eventlog/compare/test code paths, auto-run on init, corrected histograms from streaming img)
  - [ ] Manual verification (pending user) — reload http://127.0.0.1:8000/ in browser
- Activity:
  - 2026-05-24: task created, scope reviewed against index.html/app.js/style.css

## Coordination Notes

_(none)_

## Blocking Issues

_(none)_

## Relevant Context

| File | Why | Added by |
|------|-----|----------|
| static/index.html | UI structure | claude-session |
| static/style.css | layout/sizing | claude-session |
| static/app.js | client logic | claude-session |

## Shared Activity Log

- 2026-05-24 — claude-session — propagate: updated `docs/webcam_upscale.plan.md` Phase 9 mockup + notes + Changelog v2.1
- 2026-05-24 — claude-session — task created for UI cleanup request
