from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture
def root_dir() -> Path:
    return ROOT


@pytest.fixture
def data_root() -> Path:
    return ROOT / "test" / "data"


@pytest.fixture
def dummy_model_path(tmp_path: Path) -> str:
    path = tmp_path / "dummy-model.bin"
    path.write_bytes(b"dummy-model")
    return str(path)


@pytest.fixture
def synthetic_directory(tmp_path: Path) -> Path:
    base = np.zeros((64, 64, 3), dtype=np.uint8)
    cv2.rectangle(base, (8, 8), (56, 56), (120, 180, 220), -1)
    cv2.circle(base, (32, 32), 10, (255, 255, 255), 2)

    for index in range(4):
        frame = base.copy()
        matrix = np.array([[1, 0, index % 2], [0, 1, 0]], dtype=np.float32)
        frame = cv2.warpAffine(frame, matrix, (64, 64), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        noise = np.random.default_rng(index).integers(-4, 5, size=frame.shape, dtype=np.int16)
        noisy = np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)
        cv2.imwrite(str(tmp_path / f"frame_{index:02d}.png"), cv2.cvtColor(noisy, cv2.COLOR_RGB2BGR))
    return tmp_path
