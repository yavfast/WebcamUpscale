# WebcamUpscale

Research prototype for static-scene super-resolution from local cameras, IP cameras, video files, and frame directories.

## Features

- Pydantic-backed pipeline configuration and validation
- Frame capture from camera, RTSP/HTTP streams, files, and directories
- Motion analysis with STATIC, SHIFTED, and LOCAL_MOTION classification
- Temporal accumulation with mean, median, weighted, and subpixel fusion modes
- Image restoration with deblur and FFT-based enhancement
- Spatial upscaling with bicubic and compatibility wrappers for neural modes
- Quality metrics, comparison reports, FastAPI endpoints, and browser UI

## Install

```bash
pip install -e .[dev]
```

## Run

```bash
uvicorn webcam_upscale.api:app --reload
```

Open http://127.0.0.1:8000/ in a browser.

## Test

```bash
pytest
```

## Notes

Neural upscaling and neural deblur paths are implemented as compatibility wrappers for the prototype runtime. They validate model file presence and provide deterministic enhancement behavior without requiring heavyweight ML runtimes.
