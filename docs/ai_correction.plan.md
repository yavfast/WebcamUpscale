# Implementation Plan: AI Correction — Neural Post-Processing  {#PL_AIC}

> **Code:** PL_AIC
> **Status:** completed
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from PL_WUS)
>
> **Concept:** [C_AIC](./ai_correction.concept.md)
> **Specification:** [SP_AIC](./ai_correction.sp.md)
> **Depends on plans:** [PL_WUS](./webcam_upscale.plan.md)
>
> Нейромережева пост-корекція HR-зображення з підтримкою 4 типів моделей

## Goal

Реалізувати модуль нейромережевої пост-корекції, що працює на повністю обробленому
HR-зображенні (етап [8]). Модуль підтримує 4 типи pretrained моделей:
GENERAL_ENHANCE, DENOISE, FACE_RESTORE, ARTIFACT_REMOVE. Strength parameter
контролює blending з оригіналом: `output = (1 - strength) * input + strength * ai_output`.

## Technology Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Neural inference | torch (PyTorch) | Стандарт для pretrained CV моделей |
| General enhancement | Real-ESRGAN (scale=1), BSRGAN | Загальне покращення якості без зміни розміру |
| Denoising | NAFNet, Restormer | State-of-the-art pretrained denoise моделі |
| Face restoration | GFPGAN, CodeFormer | Спеціалізовані моделі для облич |
| Language | Python 3.11+ | Стандарт для CV/ML |

## Progress

- [x] Phase 1 — AI Correction module

## Phases

### Phase 1 — AI Correction module (`ai_correction.py`) [TODO]

**Depends on:** Phase 13 (PL_WUS — flexible pipeline)
**Implements:** [SP_AIC_02_01](./ai_correction.sp.md#SP_AIC_02_01) AICorrectImage

What to implement:
| Contract | Module | Key dependencies |
|----------|--------|-----------------|
| AICorrectImage | ai_correction.py | torch (PyTorch), model-specific loaders |

Notes:
- Model loading: same pattern as upscale.py neural models
- Strength blending: `output = (1 - strength) * input + strength * ai_output`
- Four model types: GENERAL_ENHANCE, DENOISE, FACE_RESTORE, ARTIFACT_REMOVE
- Initially: implement GENERAL_ENHANCE and DENOISE (Real-ESRGAN scale=1, NAFNet)
- FACE_RESTORE (GFPGAN) and ARTIFACT_REMOVE: stub with model loading interface
- GPU/CPU device selection consistent with existing patterns

## Implementation Notes

Implementation module: `src/webcam_upscale/ai_correction.py`

Key considerations:
- Model loading pattern повинен бути сумісним з upscale.py (той самий підхід до PyTorch моделей)
- GENERAL_ENHANCE використовує Real-ESRGAN з scale=1 (без зміни розміру, тільки покращення)
- FACE_RESTORE та ARTIFACT_REMOVE — спочатку стаби з інтерфейсом завантаження моделі
- GPU/CPU вибір: перевірка `torch.cuda.is_available()` при device=GPU
- Blending формула забезпечує плавний контроль від bypass до повної заміни
- Обробка помилок: AI_MODEL_NOT_FOUND, AI_MODEL_LOAD_FAILED, GPU_UNAVAILABLE, OUT_OF_MEMORY

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [PL_WUS](./webcam_upscale.plan.md) as standalone stage plan |
