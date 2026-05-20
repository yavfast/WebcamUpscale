# External Shader Runtime Smoke Report

Date: 2026-05-20
Scope: real external shader runtime prototype behind `shader_runtime.py`

## Summary

The optional external shader runtime prototype was installed and validated in the
current Linux environment. The runtime probe reported an available
`OPENGL_GLSL` backend using `egl`, and an explicit shader upscale request ran
successfully with `allow_shader_fallback=false`.

## Installed Optional Dependencies

- `moderngl==5.12.0`
- `glcontext==3.0.0`

Installed via:

```bash
pip install -e '.[shader]'
```

## Probe Result

```text
{'runtime': 'OPENGL_GLSL', 'available': True, 'reason': None, 'backend': 'egl'}
```

## Explicit No-Fallback Smoke Check

Configuration:

- `method=FSR_COMPAT`
- `scale_factor=2`
- `shader_runtime=OPENGL_GLSL`
- `allow_shader_fallback=false`

Observed result:

- output shape: `(48, 64, 3)`
- output min/max: `0.01264384388923645 .. 0.9873561263084412`

Interpretation:

- The request executed through the real external OpenGL GLSL path.
- The result was produced without dropping back to the compatibility runtime.
- In this environment the standalone context was created through EGL, which is a
  good baseline for future headless Linux execution.

## Notes

- The current external backend is a prototype single-pass GLSL upscale path.
- It validates the adapter seam and runtime selection model, but it is not yet a
  full multi-pass shader pack or a temporal FidelityFX-class integration.