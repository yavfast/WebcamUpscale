# Rule: Cross-Thread "Dirty"/Notify Flags Must Be Monotonic Version Counters, Not Bools

**Severity:** should
**Source:** CF-07b (audit, 2026-06-21) — `_dark_frame_dirty` bool could swallow a hot
calibration update; generalizes the pre-existing `_param_caches_version` idiom.

## Вимога

When one thread signals another that some shared state changed (a "dirty" / "please
re-read" flag across the capture ↔ processing ↔ API threads), use a **monotonic
integer version counter**, never a plain `bool`.

- **Producer** (e.g. an API/`update_config` thread): `self._x_version = getattr(self, "_x_version", 0) + 1`.
- **Consumer** (e.g. the processing loop): keep a `seen_x_version` baseline; act when
  `cur = getattr(self, "_x_version", 0); cur != seen_x_version` → handle, then `seen_x_version = cur`.

Live examples in `streaming.py`: `_param_caches_version` (scene/param-cache re-lock) and
`_calibration_version` (dark/flat reload, CF-07b).

## Чому

A `bool` set on thread A and **read-then-cleared** on thread B has a lost-update window:
if A sets it `True` between B's read and B's clear (`if flag: handle(); flag = False`), B
overwrites it back to `False` and that update is silently dropped — the change "does nothing"
with no error. A monotonic counter has no clear step on the consumer side (it advances its
own `seen` baseline), so no signal can be lost. This is exactly the class of bug CF-07b fixed.

## Як застосовувати

- Applies to flags shared across threads only. A flag read+written by a single thread can stay a bool.
- The counter never needs to be reset; `getattr(self, "_x_version", 0)` tolerates an uninitialized field.
- The consumer compares against a local `seen_*` value, not against a stored "last handled" field the
  producer can also touch.
- Naming: `_<concern>_version` (e.g. `_calibration_version`, `_param_caches_version`).
</content>
