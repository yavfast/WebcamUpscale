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
        umat = cv2.UMat(np.ascontiguousarray(array, dtype=np.float32))  # type: ignore[call-overload]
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
