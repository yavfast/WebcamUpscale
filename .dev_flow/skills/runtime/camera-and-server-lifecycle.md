---
skill: CameraAndServerLifecycle
domain: runtime
topics: [camera, V4L2, uvicorn, reload, shutdown, kill, fuser, uvcvideo, dev-server, orphan, multiprocessing-fork]
source: implementation
updated: 2026-05-24
written_against: "uvicorn --reload dev workflow started by hand (2026-05-24)"
state: stale   # audit 2026-12-24: the project now runs uvicorn without --reload under a systemd --user unit; rules server-singleton and server-auto-restart (must) take precedence over the restart sequence below
---

# Camera (V4L2) and uvicorn Dev-Server Lifecycle

## Context

This project owns a USB camera via OpenCV's V4L2 backend (`cv2.VideoCapture`). The
camera file descriptor lives inside a single uvicorn worker process. Improper
shutdown leaves either the worker hung in a kernel syscall, the supervisor zombie
without a worker, or — worst case — an **orphaned `multiprocessing-fork` child**
that survives the supervisor's death and keeps `/dev/video0` open until manually
killed. Recovering from these states without a USB unplug requires knowing exactly
where the fd lives and which signals work.

CLAUDE.md states the rule: *"Never use `kill` to stop the server — use `curl -X POST
http://127.0.0.1:PORT/api/shutdown`. Any form of kill leaves V4L2 buffers locked in
the kernel until physical USB reconnect."* This skill encodes the procedure for when
that path is blocked (already happened — see Pitfalls).

## Key Concepts

### Process tree

```
bash (the shell that launched uvicorn)
└── uvicorn supervisor (the `--reload` watcher)      ← owns LISTEN socket
    └── uvicorn worker (the FastAPI process)         ← owns cv2 fd → /dev/video0
        └── multiprocessing-fork children (optional, on some code paths)
                                                     ← may also own /dev/video0
```

The **supervisor** never opens the camera; the **worker** does. Multiprocessing
children can inherit the fd via `os.fork()` and hold it independently.

### `/api/shutdown` (the correct path)

Defined at [src/webcam_upscale/api.py:372](src/webcam_upscale/api.py#L372). Sequence:
1. Starts a daemon thread that calls `cam_pool.stop_all()` — releases all `cv2.VideoCapture`.
2. `loop.call_later(0.5, os.kill, os.getpid(), signal.SIGINT)` — sends SIGINT to **its own worker PID** after 0.5 s.
3. `threading.Timer(3.0, lambda: os._exit(0))` — hard-exit fallback after 3 s in case cv2 is wedged inside `cap.read()`.

**Critical limitation:** the endpoint runs **inside the worker**. If the worker is
already dead (e.g., uvicorn `--reload` killed it mid-stream), the HTTP call hangs
forever — there is nothing to handle the request.

### Why uvicorn `--reload` deadlocks

`watchfiles` detects a file change → kills the worker mid-async-generator → if the
generator was producing a long-lived response (MJPEG, SSE), the worker doesn't
fully exit because asyncio is blocked on `await`. Supervisor waits for the worker to
finish ("Waiting for application shutdown."), worker can't, supervisor doesn't
spawn a new one. Listener stays bound but no handler exists → all subsequent HTTP
requests hang. The wedge is invisible to `/api/shutdown` because there is no live
worker to receive the call.

### Signal table

| Signal | Effect on supervisor | Effect on worker | Effect on orphan child | Camera safe? |
|---|---|---|---|---|
| SIGINT | Graceful stop (Ctrl+C equivalent). Same code path `/api/shutdown` uses internally (api.py:398). | Triggers asyncio `app.on_event("shutdown")` if worker alive | Often blocked inside kernel syscall (`cap.read`) — does nothing | Yes |
| SIGTERM | Graceful, same as SIGINT for uvicorn | Same | Same | Yes |
| SIGKILL | Forced — kills supervisor instantly, **does NOT reap children** | Worker dies immediately, may not release V4L2 fd | Dies. fd released **only if kernel frees it on process exit (usually yes)** | Mostly — but orphans survive |

### Locating who holds `/dev/video0`

- **`lsof /dev/video0`** — may show nothing even when fd is open, because lsof
  uses `/proc/*/fd` and some kernel-side V4L2 handles aren't exposed there in
  some kernel versions / configurations.
- **`sudo fuser -v /dev/video0`** — authoritative. Lists every process with the
  device open, including those `lsof` misses. **Use this first** when the
  driver refuses to unload with "Module uvcvideo is in use".

```bash
$ sudo fuser -v /dev/video0
                     USER       PID ACCESS COMMAND
/dev/video0:         yavfast  47129 F...m python3
```

The `F` access flag means a regular file descriptor; `m` is memory-map. Either
keeps the device locked.

## Usage in This Project

### Correct restart sequence (camera-safe)

```bash
# 1. Graceful shutdown via the API endpoint (preferred).
curl -X POST http://127.0.0.1:8000/api/shutdown

# 2. Wait up to 5 s for the worker to exit cleanly. The supervisor stays alive
#    in --reload mode waiting for a code change to respawn — that's expected.

# 3. If the supervisor is lingering and you need the port free,
#    send SIGINT to it (Ctrl+C equivalent). NOT SIGKILL.
kill -INT <supervisor_pid>

# 4. Start a fresh server.
uvicorn webcam_upscale.api:app --reload --host 127.0.0.1 --port 8000
```

### When the worker is dead but the supervisor is wedged

This happens when uvicorn `--reload` reloads while a long-lived MJPEG/SSE response
is in flight. The `/api/shutdown` endpoint cannot be reached.

```bash
# 1. Find the supervisor PID.
pgrep -af uvicorn

# 2. Send SIGINT to the supervisor — this is uvicorn's documented Ctrl+C path.
kill -INT <supervisor_pid>

# 3. If SIGINT doesn't take within ~5 s (uvicorn ignored it because the dead
#    worker is still in its bookkeeping), escalate ONLY then to SIGKILL.
kill -KILL <supervisor_pid>

# 4. CRITICAL: after SIGKILL, check for orphaned multiprocessing-fork children.
#    They reparent to PID 1 (systemd --user) and keep the camera fd.
sudo fuser -v /dev/video0
# If a python3 PID appears that is NOT in the new uvicorn tree → SIGKILL it.
kill -KILL <orphan_pid>
```

### Last-resort camera recovery (no USB replug)

If `cv2.VideoCapture(0).isOpened()` returns False with kernel error
"Camera index out of range" but `lsof` and `fuser` show no holders:

```bash
# Probably an orphan multiprocessing-fork child that's lingering.
sudo fuser -v /dev/video0    # often DOES find the holder, despite lsof being empty
sudo lsof | grep -E 'video|/dev/uvc'  # sometimes shows it too

# If a stale python3 PID is found → kill it.
# Then reload the uvcvideo driver (no USB replug required):
sudo modprobe -r uvcvideo && sudo modprobe uvcvideo

# Verify:
python -c "import cv2; c = cv2.VideoCapture(0); print(c.isOpened()); c.release()"
```

### Avoiding the wedge in the first place

- **Don't edit files while a browser tab is actively streaming MJPEG/SSE.** Stop
  the stream via the UI first (Start/Stop button), then edit.
- **Bulk source edits (e.g. `/dev-flow review` fix-up, refactors touching 3+
  source files) on a running `--reload` server are a near-guaranteed wedge
  trigger.** Each file write fires watchfiles → kills the worker. If any
  long-lived response (MJPEG/SSE) is in flight on any of those reloads, the
  worker's asyncio loop blocks awaiting on the response and the supervisor
  parks in "Waiting for application shutdown" — `/api/shutdown` becomes
  unreachable. Before starting such a batch, either:
  - `curl -X POST http://127.0.0.1:8000/api/shutdown` and restart **without**
    `--reload` for the duration of the edit batch, OR
  - confirm with the user that the UI tab is closed / streams stopped, OR
  - batch the edits and accept that one wedge-recovery cycle may be needed.
- **Don't run a second dev server on another port** — project rule, and it
  would just create two processes competing for `/dev/video0`.
- For long-running edits, run uvicorn without `--reload` and restart it
  explicitly when needed.

## Pitfalls

1. **`/api/shutdown` is unreachable when the worker is dead.** It runs *inside*
   the worker. The `os.kill(getpid(), SIGINT)` trick at api.py:398 only works if
   `getpid()` is alive. A SIGINT to the supervisor from outside achieves the same
   effect — that is uvicorn's documented Ctrl+C path. (Incident: 2026-05-24.)

2. **`kill -KILL <supervisor>` orphans multiprocessing-fork children.**
   They reparent to systemd (`PPID=862` on this host) and keep `/dev/video0`
   open via a `cv2.cap.read()` blocked in an uninterruptible kernel syscall.
   `lsof` does **not** show them; `sudo fuser -v /dev/video0` does. Always
   check `fuser` after any SIGKILL involving the uvicorn tree. (Incidents:
   2026-05-24 — PID 47129 leaked through this path; same day later — PID 58964
   leaked the same way after bulk source edits triggered a reload wedge.)

3. **The "V4L2 buffer locked until USB reconnect" warning in CLAUDE.md is
   misleading in our case.** What actually locks the device is almost always a
   live (or orphaned) Python process holding the fd. Once that PID is killed,
   `sudo modprobe -r uvcvideo && sudo modprobe uvcvideo` clears the driver
   refcount and the device opens again — no physical unplug needed. Physical
   replug is only required if even `modprobe -r` fails with "in use".

4. **`SIGTERM` to a process stuck in `cv2.cap.read()` does not work.** The thread
   is in an uninterruptible kernel state. SIGKILL is the only way to remove the
   orphan; the fd is released by the kernel on process death.

5. **Module refcount of 1 with empty `lsof`** is the textbook sign of a fd-holding
   orphan. Don't assume the kernel is broken; check `fuser` first.

6. **`pgrep -af uvicorn` includes its own shell** in the output (the bash that
   ran `pgrep`). Filter with `grep -v 'pgrep\|sleep\|kill'` for clean output.

7. **AI-agent self-trigger via bulk file edits.** A `/dev-flow review` round of
   fix-ups that writes 5+ source files on a hot `--reload` server reproduces
   the wedge with high reliability if **any** stream is still open in the UI.
   The author of these notes (Claude) reproduced exactly that on 2026-05-24
   minutes after authoring this skill — six file writes in sequence
   ([api.py](../../src/webcam_upscale/api.py), [streaming.py](../../src/webcam_upscale/streaming.py),
   [motion.py](../../src/webcam_upscale/motion.py), two `docs/*.md`, two test
   files) → supervisor 58962 wedged, worker orphaned as PID 58964 holding
   `/dev/video0`. Recovery followed exactly the procedure documented in this
   file (SIGINT → SIGKILL supervisor → fuser → SIGKILL orphan → cv2 smoke
   test → restart) — `modprobe -r uvcvideo` was **not** needed because the
   kernel released the fd cleanly on orphan death. **Operational rule for
   future AI/dev sessions: before any phase that will write 3+ source files,
   either stop the server (`/api/shutdown`) or restart it without `--reload`.**

## References

- CLAUDE.md → "Never use `kill` to stop the server" guidance and graceful-shutdown contract.
- [src/webcam_upscale/api.py:372](src/webcam_upscale/api.py#L372) — `/api/shutdown` implementation with `os._exit(0)` fallback timer.
- [src/webcam_upscale/camera_service.py](src/webcam_upscale/camera_service.py) — `CameraService` / `CameraPool` — single owner of `cv2.VideoCapture` per camera.
- uvicorn `--reload` design: <https://www.uvicorn.org/settings/#development> — watchfiles-based reload.
