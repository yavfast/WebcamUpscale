---
skill: GpuFftOpenCvOpenCl
domain: gpu
topics: [fft, dft, opencl, umat, t-api, gpu, cuda, pyvkfft, vkfft, mulSpectrums, getOptimalDFTSize, wiener, resident]
source: research (docs/gpu_fft.spike.md, 2026-06-10)
updated: 2026-07-10
written_against: "OpenCV OpenCL T-API; timings on RTX 2080 Ti (2026-06-10), re-measured on Intel HD 520 / Mesa rusticl / cv2 5.0 (2026-07-10)"
state: current
---

# GPU 2D-FFT: OpenCV OpenCL T-API and the alternatives landscape

## Context

Level 2 (GPU-resident pipeline, PL_PO Phase 6) needs forward/inverse 2D-FFT +
complex multiply on GPU for Wiener deconvolution ([5]) and FFT filters ([7]).
Spike `docs/gpu_fft.spike.md` (2026-06-10) verified what exists and what to use.
Dev GPU: RTX 2080 Ti, opencv-python 4.11 pip wheel (CPU-only build, OpenCL via T-API).

> **Freshness / applicability (2026-07-10):** all absolute timings below are
> **RTX 2080 Ti-specific**. The current dev box is a laptop with **Intel HD
> Graphics 520** (Skylake GT2, 3 CUs) on Mesa **rusticl** (`opencl-mesa`;
> device exposed only with env `RUSTICL_ENABLE=iris`; cv2 5.0). Measured there:
> resident dft ≈ **1.06× @640×480 / 1.19× @1080p** vs CPU → GPU FFT gives no
> practical win on this iGPU; CPU backend is the right default. Correctness
> holds: full pytest 303/305 incl. all 43 OpenCL/UMat tests.

## Key Facts

### OpenCV HAS GPU FFT — via T-API/OpenCL, not cv2.cuda

- `cv2.dft(UMat)`, `cv2.mulSpectrums(UMat)`, `cv2.idft(UMat)` all dispatch to
  OpenCL kernels (`ocl_dft` in `modules/core/src/dxt.cpp`, `mulspectrums.cl`).
  The full Wiener chain stays GPU-resident — Phase 5b already uses this.
- Measured (RTX 2080 Ti, float32 DFT_COMPLEX_OUTPUT, data already in UMat,
  steady-state after kernel warm-up): 0.48 ms @640×480, ~0.55 ms @1080p,
  ~1.8 ms @4K — vs CPU 1.8 / 19.3 / 123.7 ms. First calls on a new size are
  several ms (OpenCL kernel compile) — warm up at startup. Relative error vs
  CPU path: ~1e-7 (project tolerance is 1e-4).
- `cv2.cuda.dft` / `createDFT` exist ONLY in a self-built OpenCV with CUDA +
  contrib. The pip wheel has the `cv2.cuda` namespace but no CUDA support
  (`getCudaEnabledDeviceCount()==0`). Not worth a 1–3 h CUDA-locked build.

## Pitfalls

1. **Silent CPU fallback on non-smooth sizes.** `ocl_dft` requires both dims
   to be 2/3/5-smooth (checked against `cv2.getOptimalDFTSize`); otherwise it
   returns false and OpenCV silently runs the CPU path. Measured: 1920×1080 →
   1.8 ms GPU; 1913×1087 → **73.4 ms** (~40×) with no error. Standard video
   sizes (480/640/1080/1920/2160/3840) are smooth, arbitrary ROIs are not.
   → Guard at the FFT-stage boundary: **crop to the largest smooth size ≤ N**
   (developer decision 2026-06-10, PL_PO Phase 6 — supersedes the spike's pad
   recommendation) or fail loudly; never let it fall back silently.
2. **Transfer dominates small frames.** Upload+dft+readback @640×480 = 2.78 ms
   > CPU 1.8 ms. GPU FFT only pays off inside a resident chain (1 upload +
   1 readback per chain), never as a per-op round trip.
3. **NVIDIA OpenCL kernel-compile failure on huge dims.** `fft_multi_radix_*`
   fails ("too much shared data", err -9999) at ~8000×4000 (open OpenCV forum
   issue). Below 4K is fine; add a one-shot startup self-test per resolution.
4. **ocl_dft constraints:** 1–2 channels, CV_32F only (CV_64F needs device
   doubles); not both DFT_REAL_OUTPUT and DFT_COMPLEX_OUTPUT together.

## Alternatives (if OpenCV path ever becomes insufficient)

| Option | Status | Notes |
|--------|--------|-------|
| **pyvkfft** (VkFFT, OpenCL backend) | Active (2025.x, MIT) | The designated escalation path: arbitrary sizes (Rader/Bluestein), top perf; needs a pyopencl context; copies at the UMat boundary (UMat's cl_mem not exposed to Python); Vulkan backend NOT available from Python |
| CuPy (cuFFT) / torch.fft | Active | CUDA-only second GPU API, ≳1–2 GB deps, zero interop — rejected |
| gpyfft/clFFT, reikna | Abandoned / stale (2023) | rejected |
| WGSL FFT for wgpu-py | Does not exist (no maintained lib) | wgpu route = hand-written Stockham — rejected while OpenCL path fits |

## Usage in This Project

- **SP_PO_DEC_05 answer: option B** — Level 2 FFT stages build on
  `cv2.dft/mulSpectrums/idft` over UMat (extension of the Phase 5b path).
- **One GPU API per resident chain.** Python has no practical zero-copy interop:
  `cv2.ogl` is empty in the pip wheel, wgpu shares with nothing, pyopencl↔GL
  (`cl_khr_gl_sharing`) is feasible but fragile and can't touch UMat. So the
  resident chain lives in **one OpenCL/UMat zone** (PL_PO_DEC_03): upscale in
  the chain via cv2.resize(UMat); choosing a moderngl/wgpu shader method is a
  conscious opt-out from residency, with the zone boundary shown in timing.
