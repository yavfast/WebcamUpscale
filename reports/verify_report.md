# Verify Report

- Timestamp: 2026-05-20 16:34
- Method: live FastAPI smoke verification with uvicorn + HTTP requests
- Status: passed

## Commands Executed

- `uvicorn webcam_upscale.api:app --host 127.0.0.1 --port 8000`
- `curl -s http://127.0.0.1:8000/ | head -n 5`
- `curl -s http://127.0.0.1:8000/api/sources`
- `curl -s -X POST http://127.0.0.1:8000/api/capture ...`
- `curl -s http://127.0.0.1:8000/api/previews/{preview_id}`
- `curl -Ns http://127.0.0.1:8000/api/pipeline/status?run_id=... | head -n 20`
- `curl -s http://127.0.0.1:8000/api/results/{run_id}`

## Observed Results

- Root HTML page served successfully.
- `/api/sources` returned camera/file/directory discovery payload.
- `/api/capture` returned frame metadata and a routable preview URL.
- Preview endpoint returned HTTP 200.
- A real `TEMPORAL_ONLY` pipeline run completed through the live HTTP API.
- SSE status stream emitted stage-by-stage progress and a final payload.
- `/api/results/{run_id}` returned a completed result object with metrics and stage image routes.

## Notes

- Local camera discovery logged expected OpenCV warnings because no physical `/dev/video*` devices were available in the environment.
- Verification server was terminated after the smoke checks completed.
