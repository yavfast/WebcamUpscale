"""[C_PO Level 1] [SP_PO_02_02] UMat (OpenCL) hot-path operation dispatch.

A stage that the acceleration plan places on the `UMAT` backend runs its UMat-amenable
cv2 operations (resize, warpAffine, GaussianBlur, dft/idft/mulSpectrums) on the OpenCL
device via `cv2.UMat`, converting `np.ndarray`↔`cv2.UMat` only at the stage boundary.

`StageOps` is the CPU identity: device transfer is a no-op and the cv2 ops run on
`np.ndarray`. `UMatOps` overrides only the transfer methods (`to_device`/`to_host`) —
the cv2 wrappers are inherited unchanged because cv2 dispatches transparently on
`cv2.UMat`. The two classes therefore share one code path through every stage; the only
difference is whether arrays live on host or device between ops.

CPU fallback (SP_PO_02_02 invariant): the caller wraps the stage in
`run_with_cpu_fallback` — any `cv2.error` from the OpenCL path re-runs the stage with a
fresh `StageOps`, so a flaky driver never breaks correctness, only forfeits speed.

Numerical divergence vs the CPU path is bounded by SP_PO_05_02 (≤1e-4) and surfaced via
`acceleration.validate_numerical_equivalence` (SP_PO_02_10).
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, TypeVar

import cv2
import numpy as np

from .models import StageBackend

logger = logging.getLogger(__name__)

T = TypeVar("T")


# [SP_PO_02_02] CPU ops — device transfer is identity; cv2 ops run on np.ndarray.
class StageOps:
    backend: StageBackend = StageBackend.CPU

    def __init__(self) -> None:
        # Effective backend actually exercised (UMAT only once a device upload happens —
        # a UMAT-planned stage that runs no cv2 op, e.g. mean accumulation, reports CPU).
        self.effective_backend: StageBackend = StageBackend.CPU
        self.upload_count: int = 0
        self.readback_count: int = 0
        self.transfer_ms: float = 0.0

    def to_device(self, array: np.ndarray) -> Any:
        return array

    def to_host(self, value: Any) -> np.ndarray:
        return value

    def resize(self, src: Any, dsize: tuple[int, int], interpolation: int) -> Any:
        return cv2.resize(src, dsize, interpolation=interpolation)

    def warp_affine(
        self, src: Any, matrix: np.ndarray, dsize: tuple[int, int], flags: int, border_mode: int
    ) -> Any:
        return cv2.warpAffine(src, matrix, dsize, flags=flags, borderMode=border_mode)

    def gaussian_blur(self, src: Any, ksize: tuple[int, int], sigma: float) -> Any:
        return cv2.GaussianBlur(src, ksize, sigma)

    def dft(self, src: Any, flags: int) -> Any:
        return cv2.dft(src, flags=flags)

    def idft(self, src: Any, flags: int) -> Any:
        return cv2.idft(src, flags=flags)

    def mul_spectrums(self, a: Any, b: Any, flags: int) -> Any:
        return cv2.mulSpectrums(a, b, flags)

    # [SP_PO_01_09] [PL_PO Phase 6a] Resident-chain op vocabulary. Every op below was
    # probed on cv2.UMat and benchmarked 2026-06-10 @1080p resident (no transfers):
    # copyTo 5.6x, addWeighted 3.1x, multiply 2.3x, log 12x, exp 10x, min 5.9x,
    # convert_to 9.6x vs CPU. LUT (0.4x) and cvtColor (0.7x) have slower OpenCL kernels
    # but stay in the chain: a CPU detour costs a readback+upload (~3.4 ms @1080p),
    # more than the kernel deficit. bilateralFilter OpenCL is ~2.7x SLOWER than CPU —
    # its stage port must re-measure before residency.

    def add(self, a: Any, b: Any) -> Any:
        return cv2.add(a, b)

    def subtract(self, a: Any, b: Any) -> Any:
        return cv2.subtract(a, b)

    def multiply(self, a: Any, b: Any, scale: float = 1.0) -> Any:
        return cv2.multiply(a, b, scale=scale)

    def divide(self, a: Any, b: Any, scale: float = 1.0) -> Any:
        return cv2.divide(a, b, scale=scale)

    def add_weighted(self, a: Any, alpha: float, b: Any, beta: float, gamma: float) -> Any:
        return cv2.addWeighted(a, alpha, b, beta, gamma)

    def copy_to(self, src: Any, mask: Any, dst: Any) -> Any:
        # Copies src pixels where mask != 0 into dst (in place on dst's buffer).
        return cv2.copyTo(src, mask, dst)

    def lut(self, src_u8: Any, table: np.ndarray) -> Any:
        return cv2.LUT(src_u8, table)

    def cvt_color(self, src: Any, code: int) -> Any:
        return cv2.cvtColor(src, code)

    def split(self, src: Any) -> Any:
        return cv2.split(src)

    def merge(self, channels: Any) -> Any:
        return cv2.merge(channels)

    def convert_to(self, src: Any, dtype: int, alpha: float = 1.0, beta: float = 0.0) -> Any:
        # x*alpha + beta with saturate-cast to dtype (rint semantics, verified bit-exact
        # GPU==CPU). cv2.UMat exposes no convertTo method in Python; addWeighted with a
        # dtype is the single-kernel equivalent.
        return cv2.addWeighted(src, alpha, src, 0.0, beta, dtype=dtype)

    def log(self, src: Any) -> Any:
        return cv2.log(src)

    def exp(self, src: Any) -> Any:
        return cv2.exp(src)

    def elem_min(self, a: Any, b: Any) -> Any:
        return cv2.min(a, b)

    def elem_max(self, a: Any, b: Any) -> Any:
        return cv2.max(a, b)

    def clip01(self, src: Any) -> Any:
        # CAUTION: cv2.min/max with a bare python scalar fill only the FIRST channel of
        # the implicit cv2.Scalar (min(x, 1.0) on RGB zeroes channels 2-3). Full 4-tuple
        # scalars clip every channel — np.clip(x, 0, 1) parity on 1..4-channel images.
        return cv2.max(cv2.min(src, (1.0, 1.0, 1.0, 1.0)), (0.0, 0.0, 0.0, 0.0))  # type: ignore[arg-type, call-overload]

    # [PL_PO Phase 6d] Pre-correction resident port vocabulary (probed on UMat
    # 2026-06-10: pow/polarToCart/compare/copyTo-with-3ch-mask all have OpenCL paths;
    # CPU≡UMat ≤6e-8 measured).

    def pow(self, src: Any, power: float) -> Any:
        # Non-integer power needs a non-negative src (caller clips first).
        return cv2.pow(src, power)

    def sin(self, src_angle: Any, ones: Any) -> Any:
        # Elementwise sin via polarToCart with unit magnitude: y = 1·sin(angle).
        # cv2 has no direct elementwise sin; `ones` is a cached same-shape array.
        return cv2.polarToCart(ones, src_angle)[1]

    def compare(self, src: Any, scalar: tuple[float, float, float, float], cmp_op: int) -> Any:
        # Per-element compare against a full 4-tuple Scalar (see clip01 CAUTION);
        # returns a uint8 0/255 mask with src's channel count — consumable by copy_to.
        return cv2.compare(src, scalar, cmp_op)  # type: ignore[arg-type, call-overload]

    def min_max(self, src: Any) -> tuple[float, float]:
        # Global (min, max) of a SINGLE-channel array. On UMat this is a device
        # reduction with a scalar readback — a sync point, but ~µs of transfer.
        mn, mx, _, _ = cv2.minMaxLoc(src)
        return float(mn), float(mx)

    def bilateral_filter(self, src: Any, d: int, sigma_color: float, sigma_space: float) -> Any:
        return cv2.bilateralFilter(src, d, sigma_color, sigma_space)


# [SP_PO_02_02] UMat ops — upload at to_device, readback at to_host; cv2 wrappers inherited
# (cv2 dispatches on cv2.UMat transparently). Transfer time + up/readback counts feed the
# timing report (SP_PO_01_11).
class UMatOps(StageOps):
    backend: StageBackend = StageBackend.UMAT

    def __init__(self) -> None:
        super().__init__()
        self.effective_backend = StageBackend.UMAT

    def to_device(self, array: np.ndarray) -> Any:
        start = time.perf_counter()
        # uint8 stays uint8 (LUT domain, masks — Phase 6a); everything non-float32
        # normalizes to the project's float32 invariant.
        if array.dtype != np.uint8 and array.dtype != np.float32:
            array = array.astype(np.float32)
        umat = cv2.UMat(np.ascontiguousarray(array))  # type: ignore[call-overload]
        self.transfer_ms += (time.perf_counter() - start) * 1000.0
        self.upload_count += 1
        return umat

    def to_host(self, value: Any) -> np.ndarray:
        if isinstance(value, cv2.UMat):
            start = time.perf_counter()
            host = value.get()
            self.transfer_ms += (time.perf_counter() - start) * 1000.0
            self.readback_count += 1
            return host
        return value


# [SP_PO_02_01] Build the ops object for a resolved stage backend.
def make_ops(backend: StageBackend) -> StageOps:
    return UMatOps() if backend is StageBackend.UMAT else StageOps()


# [SP_PO_02_02] Run a stage on its planned backend; on any cv2/OpenCL failure of a UMAT
# stage, transparently re-run on CPU (correctness over speed). Returns (result, ops_used)
# so the caller can read the *effective* backend and transfer counters for the timing report.
def run_with_cpu_fallback(
    backend: StageBackend, run: Callable[[StageOps], T]
) -> tuple[T, StageOps]:
    ops = make_ops(backend)
    if ops.backend is not StageBackend.UMAT:
        return run(ops), ops
    try:
        return run(ops), ops
    except cv2.error as exc:  # OpenCL kernel/build/driver failure
        logger.warning("UMAT stage failed (%s); falling back to CPU", exc)
        cpu_ops = StageOps()
        return run(cpu_ops), cpu_ops
