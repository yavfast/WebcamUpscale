---
skill: ThreadModel
domain: runtime
topics: [thread, threads, lock, event-loop, executor, asyncio, anyio, queue, race, join, shared-state, mjpeg, capture-loop, processing-loop]
source: implementation
updated: 2026-12-24
kind: procedural
written_against: "master at 46aed1b (2026-12-24); read from the code, one interleaving reproduced at run time, no camera opened"
state: current
promotion: candidate
---

# Thread model of the server

## Context

The server runs one asyncio loop, two thread pools and up to three long-lived threads per camera and stream. `cv2.VideoCapture` is not thread-safe and a V4L2 device has one owner. Most concurrency defects found in the code came from a call made in the wrong context or a field shared without its guard, so find the context and the guard here before adding a handler, a loop or a shared field.

## Key Concepts

### Execution contexts

| Context | What runs there | Ends by |
|---------|-----------------|---------|
| Event loop (uvicorn main thread) | every `async def` handler body, JSON encoding of its result | process exit |
| Default executor (`loop.run_in_executor(None, …)`) | handler bodies moved off the loop: sources, capabilities, configure, calibration, capture, stream start / stop, frame encode | interpreter exit |
| anyio worker threads (limit 40) | each step of the two MJPEG generators, static file reads | when the call returns |
| `CameraService._capture_loop` (one per camera) | the only intended owner of `cv2.VideoCapture`; command queue, histogram tick, auto-tune tick with its `v4l2-ctl` calls, idle-stop watchdog | `stop()` (flag + join 5 s), idle, open failure |
| `_StreamContext` capture loop | reads frames from the camera service, or its own capture for an IP camera | `_stop_event` + join 5 s |
| `_StreamContext._processing_loop` | the pipeline; owns the accumulator, scene state, defect state and resident executor as loop-local objects | `_stop_event` or the `None` sentinel + join 5 s |
| Short-lived pools of `parallel.py` | channel / tile work inside one processing-loop call | the `with` block |
| Shutdown helpers | `stop_all` in a daemon thread, SIGINT after 0.5 s, hard exit after 3 s | process exit |

### Shared state and its guard

| State | Guard |
|-------|-------|
| `CameraPool._services` | `CameraPool._lock` |
| camera frame, frame number, fps | `CameraService._frame_lock`; readers get a copy |
| camera property writes | `_cmd_queue`, applied on the capture loop |
| `StreamManager._active_stream` | `StreamManager._lock` |
| stream config and stage flags | attribute rebind by the API thread; the processing loop reads them each frame |
| "config changed" signals | monotonic counters `_calibration_version`, `_param_caches_version` — rule `cross-thread-monotonic-flag` |
| frames between capture and processing | `queue.Queue` (default size 3), oldest dropped and counted |
| output frame | `OutputDoubleBuffer` lock; a published array is never written again |
| JPEG cache, UI state | their own locks; the UI state file is replaced atomically |
| module-level shape caches | none — safe only while one processing thread exists |

Lock order: `CameraPool._lock` → `CameraService._lock`; `StreamManager._lock` alone. Nothing takes them in reverse and no capture or processing thread takes a pool or manager lock.

## Usage in This Project

- Hot update is pull-based: the API thread rebinds `config` and bumps a counter; every accumulator and detector change happens on the processing thread (`streaming.py`, `update_config` and `_processing_loop`).
- Publish a whole new object, then replace the reference; readers take one snapshot (`OutputDoubleBuffer` in `streaming.py`, `_autotune_state` and `_histograms` in `camera_service.py`).
- Live data between threads goes through a bounded queue that drops the oldest item and counts the drop; the producer never waits (`streaming.py`, the capture loops).
- A polled status endpoint asks for the running instance only — `cam_pool.get(index, auto_start=False)` — and answers with a neutral value when there is none (`api.py`: capabilities, auto-tune state, histograms).
- Every UI timer checks the running state on each tick and stops itself (`static/app.js`).
- Blocking calls and waits: rules `BlockingCallsOffTheEventLoop` and `WaitsEndWithTheirResource` (`.dev_flow/rules/concurrency.md`).

## Pitfalls

Gaps the audit of 2026-12-24 found against this model; each is an item of the audit plan (`.dev_flow/audit/`) until fixed:

- `StreamManager._lock` and `CameraPool._lock` are held across thread joins and the first-frame wait (CF-26).
- `CameraService.get_property` reads the capture object from an executor thread (CF-42).
- `CameraService._running` is both the stop request and the liveness flag (CF-42).
- `config` and `stages` of a stream are published as two rebinds, so one frame can see a mixed pair (CF-44).
- `StreamStats.stage_timings` is mutated in place while the JSON encoder reads it; `/api/logs` iterates a deque other threads append to (CF-44).
- `cv2.setNumThreads` is process-global and saved / restored without a guard (CF-44).
- A second live processing thread (a replaced, not stopped, stream context) would make the unguarded module caches unsafe (CF-06).

## Applicability Boundary

- **when_to_use:** before adding or changing an `async def` handler, a thread, a lock, a queue, a generator, a timer or a field read by more than one context in `api.py`, `streaming.py`, `camera_service.py`, `static/app.js`.
- **when_not:** stage math that runs wholly inside one processing-loop call.
- **version_or_context_scope:** the thread set of commit 46aed1b. A change that adds or removes a thread, a pool or a lock makes this stale: re-read the three modules and re-stamp. Candidate — derived in one audit, not yet used in an implementation task.
