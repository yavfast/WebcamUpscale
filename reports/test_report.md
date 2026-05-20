# Test Report

- Timestamp: 2026-05-20 16:34
- Command: `pytest`
- Result: passed

## Final Test Summary

```text
27 passed in 2.07s
```

## Covered Areas

- Data model validation and FIFO buffering
- IP camera URL redaction and capture behavior
- Motion classification for static, shifted, and local-motion scenes
- Mean, masked mean, and subpixel accumulation
- Focus measurement, PSF estimation, and restoration behavior
- Bicubic and neural-wrapper upscale modes
- Quality metric computation with and without reference images
- Full pipeline runs, compare-mode behavior, baseline restoration-ignore semantics, and MFSR_NEURAL output sizing
- FastAPI root, source listing, capture preview, and pipeline run endpoints
