from __future__ import annotations

import cv2
import numpy as np
from skimage.metrics import peak_signal_noise_ratio, structural_similarity

from .exceptions import WebcamUpscaleError
from .models import QualityMetrics
from .utils import to_float32, to_gray


def _gradient_magnitude(image: np.ndarray) -> np.ndarray:
    gray = to_gray(image).astype(np.float32)
    grad_x = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    grad_y = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    return np.sqrt(grad_x ** 2 + grad_y ** 2)


def _compute_lpips_fallback(image: np.ndarray, reference: np.ndarray) -> float:
    image = to_float32(image)
    reference = to_float32(reference)
    color_diff = np.mean(np.abs(image - reference))
    grad_diff = np.mean(np.abs(_gradient_magnitude(image) - _gradient_magnitude(reference)))
    return float(np.clip((color_diff * 0.6) + (grad_diff * 0.4), 0.0, 1.0))


def _compute_brisque_fallback(image: np.ndarray) -> float:
    gray = to_gray(image)
    lap_var = float(cv2.Laplacian(gray, cv2.CV_32F).var())
    noise = float(np.std(gray - cv2.GaussianBlur(gray, (0, 0), 1.0)))
    contrast = float(np.std(gray))
    score = 80.0 - lap_var * 250.0 + noise * 45.0 - contrast * 20.0
    return float(max(score, 0.0))


def _compute_niqe_fallback(image: np.ndarray) -> float:
    gray = to_gray(image)
    noise = float(np.std(gray - cv2.GaussianBlur(gray, (0, 0), 1.2)))
    contrast = float(np.std(gray))
    sharpness = float(cv2.Laplacian(gray, cv2.CV_32F).var())
    score = 50.0 + noise * 35.0 - contrast * 18.0 - sharpness * 180.0
    return float(max(score, 0.0))


def evaluate_quality(image: np.ndarray, reference: np.ndarray | None = None) -> QualityMetrics:
    image = to_float32(image)
    psnr = None
    ssim = None
    lpips = None

    if reference is not None:
        reference = to_float32(reference)
        if image.shape != reference.shape:
            raise WebcamUpscaleError("DIMENSION_MISMATCH", "Reference and output dimensions must match")
        psnr = float(peak_signal_noise_ratio(reference, image, data_range=1.0))
        ssim = float(structural_similarity(reference, image, channel_axis=-1 if image.shape[2] == 3 else None, data_range=1.0))
        lpips = _compute_lpips_fallback(image, reference)

    brisque = _compute_brisque_fallback(image)
    niqe = _compute_niqe_fallback(image)
    return QualityMetrics(psnr=psnr, ssim=ssim, lpips=lpips, brisque=brisque, niqe=niqe)
