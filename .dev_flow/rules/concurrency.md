# Concurrency

How handlers, threads and waits are written in the API, stream and camera modules. The thread contexts and the shared state they touch: skill [`runtime/thread-model`](../skills/runtime/thread-model.md).

## Contents

- [BlockingCallsOffTheEventLoop](#BlockingCallsOffTheEventLoop) (should) — Run every blocking call of an async handler in the executor, and hold no lock across a join or a wait
- [WaitsEndWithTheirResource](#WaitsEndWithTheirResource) (should) — Give every wait a deadline, and end a generator or a poller when the resource it serves is gone

## BlockingCallsOffTheEventLoop — Run every blocking call of an async handler in the executor, and hold no lock across a join or a wait (should)  {#BlockingCallsOffTheEventLoop}

**Applies to:** `async def` handlers in `src/webcam_upscale/api.py`, and the locked methods of `streaming.py` and `camera_service.py` they call.

### Why

One event loop serves every client. A handler that joins a thread, waits for a first camera frame, forks `v4l2-ctl` or reads a file on the loop freezes the preview, the stats poll and the UI-state sync of all clients for seconds. A lock held across a join hands the same wait to every handler that takes that lock. CLAUDE.md states the goal ("API handlers must never block"); two audits found it broken again, so the form is fixed here.

### Examples

**Correct** — `src/webcam_upscale/api.py`, `camera_configure`: the body that calls `cam_pool.get`, `set_resolution` and `set_control` is the inner function `_configure`, run by `await loop.run_in_executor(None, _configure)`.

**Incorrect** — `src/webcam_upscale/api.py`, `camera_frame`, `camera_mjpeg`, `camera_auto_tune_toggle`: `cam_pool.get(camera_index)` starts the camera on the loop. `src/webcam_upscale/streaming.py`, `StreamManager.stop`: `ctx.stop()` joins two threads inside `with self._lock`, the lock `stream_stats` and `stream_update` take on the loop.

**Provenance:** `.dev_flow/tasks/task_20261224_140702_audit-code.md` — audit plan items CF-01 (2026-06-21) and CF-26

## WaitsEndWithTheirResource — Give every wait a deadline, and end a generator or a poller when the resource it serves is gone (should)  {#WaitsEndWithTheirResource}

**Applies to:** loops that wait for a frame, a thread, a subprocess or a stream in `src/webcam_upscale/api.py`, `streaming.py`, `camera_service.py`, and timers in `static/app.js`.

### Why

A loop that retries on "not found", or a wait with no deadline, outlives what it serves. Each one holds a thread of a shared pool (40 for the response generators) or a timer that keeps sending requests; nothing reports it, and the pool runs dry after enough stops.

### Examples

**Correct** — `src/webcam_upscale/camera_service.py`, `grab_frames_rgb`: `deadline = time.monotonic() + max(count * 0.5, 5.0)` and the loop condition `time.monotonic() < deadline`.

**Incorrect** — `src/webcam_upscale/api.py`, `stream_mjpeg._generate`: `except WebcamUpscaleError: time.sleep(0.1)` inside `while True` retries forever after the stream is stopped (`STREAM_NOT_FOUND`), the same as for `NO_FRAME_YET`.

**Provenance:** `.dev_flow/tasks/task_20261224_140702_audit-code.md` — audit plan item CF-25
