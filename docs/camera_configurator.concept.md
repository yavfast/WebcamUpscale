# Adaptive Camera Configuration  {#C_CAM}

> **Code:** C_CAM
> **Status:** active
> **Created:** 2026-05-22
> **Updated:** 2026-05-22 (v1.0 — extracted from C_WUS)
> **Author:** Claude (concept phase)
> **Owner:** yavfast
> **Complexity:** medium
>
> **Depends on:** [C_WUS](./webcam_upscale.concept.md)
> **Used by:** [C_WUS](./webcam_upscale.concept.md)
> **Specification:** [SP_CAM](./camera_configurator.sp.md)
> **Plan:** [camera_configurator.plan.md](./camera_configurator.plan.md)
>
> Адаптивне налаштування параметрів камери для оптимального вхідного сигналу

## 1. Philosophy  {#C_CAM_01}

### 1.1. Core Principle  {#C_CAM_01_01}

Піпелайн автоматично налаштовує параметри камери, адаптуючись до поточних
умов освітлення. Мета — отримати оптимальний вхідний сигнал для подальшої
обробки.

Етап [1] є опціональним і застосовується лише для live-камери (локальної).
Для файлового або директорного джерела — пропускається. Підтримка параметрів
залежить від конкретної камери — конфігуратор опитує доступні контроли і
застосовує лише ті, які підтримуються.

### 1.2. Design Constraints  {#C_CAM_01_02}

**Фіксовані принципи (не залежать від умов):**
- **Мінімальний hardware sharpening** — камера не повинна додавати штучну різкість,
  бо це створює артефакти, які заважають DeBlur та SR. Sharpness → мінімум.
- **Збереження оригінальних кольорів** — saturation та hue залишаються за замовчуванням.

**Scope:**
- **IS:** налаштування параметрів локальної камери через V4L2/OpenCV API; опитування
  можливостей камери; адаптивний режим з аналізом гістограми; відкат до default.
- **IS NOT:** програмна корекція зображення (це Pre-Correction, етап [2]);
  підтримка IP-камер (для них camera config ігнорується).

**Rollback strategy:** параметри камери можна повернути до default значень
з CameraControlInfo.default_value. Камера зберігає стан лише протягом сесії.

## 2. Domain Model  {#C_CAM_02}

### 2.1. Key Entities  {#C_CAM_02_01}

| Entity | Spec reference | Опис |
|--------|---------------|------|
| CameraConfig | [SP_CAM_01_01](./camera_configurator.sp.md#SP_CAM_01_01) | Конфігурація налаштування параметрів камери |
| CameraCapabilities | [SP_CAM_01_02](./camera_configurator.sp.md#SP_CAM_01_02) | Перелік підтримуваних параметрів конкретної камери |
| CameraControlInfo | [SP_CAM_01_03](./camera_configurator.sp.md#SP_CAM_01_03) | Інформація про один параметр камери |

## 3. Mechanisms  {#C_CAM_03}

### 3.1. Core Algorithm  {#C_CAM_03_01}

**Адаптивні параметри (змінюються під умови):**

```
Capture initial frames (5-10)
        │
        ▼
Analyze histogram + mean brightness
        │
  ┌─────┴──────────────┐──────────────────────┐
  │ Dark scene         │ Normal scene          │ Bright / overexposed
  │ (mean < 40)        │ (40 ≤ mean ≤ 200)    │ (mean > 200)
  ▼                    ▼                       ▼
Increase exposure    Neutral exposure        Decrease exposure
Moderate gain        Minimal gain (→ 0)      Minimal gain
Lower contrast       Neutral contrast        Lower contrast
  │                    │                       │
  └────────────────────┴───────────────────────┘
                       │
                       ▼
              Apply via V4L2/OpenCV API
```

- **Exposure** — підбирається для цільової середньої яскравості (target: ~120 для 8-bit).
  Якщо камера підтримує auto-exposure — може використовуватись як відправна точка
  з подальшою fine-tune корекцією.
- **Gain** — мінімальний за можливості. Підвищується лише коли exposure на максимумі,
  а сцена залишається темною.
- **Contrast** — знижений для збереження динамічного діапазону.
  Підвищення контрасту виконується програмно на етапі FFT або Pre-Correction.

### 3.2. Operating Modes  {#C_CAM_03_02}

**Режими роботи:**
- **Batch:** одноразовий аналіз перших кадрів, фіксація параметрів.
- **Video stream:** періодична ре-оцінка (кожні N секунд або при детекції
  зміни освітлення >15% по гістограмі). Зміна параметрів — плавна (step-by-step),
  щоб уникнути різких стрибків яскравості.

## 4. Integration Points  {#C_CAM_04}

### 4.1. Dependencies  {#C_CAM_04_01}

| Залежність | Тип | Опис |
|-----------|-----|------|
| OpenCV (cv2) | library | Доступ до камери та встановлення параметрів |
| V4L2 (v4l2-ctl) | system | Опитування реальних діапазонів контролів камери |
| NumPy | library | Аналіз гістограми та обчислення середньої яскравості |

### 4.2. API Surface  {#C_CAM_04_02}

| Contract | Spec reference | Опис |
|----------|---------------|------|
| QueryCameraCapabilities | [SP_CAM_02_01](./camera_configurator.sp.md#SP_CAM_02_01) | Опитування камери — отримання підтримуваних параметрів |
| ConfigureCamera | [SP_CAM_02_02](./camera_configurator.sp.md#SP_CAM_02_02) | Застосування оптимальних налаштувань камери |

### 4.3. Relationship to Other Stages  {#C_CAM_04_03}

- **Preceding:** немає (перший етап піпелайну)
- **Following:** етап [2] Pre-Correction ([C_PCR](./pre_correction.concept.md)) — програмна
  нормалізація після захоплення кадру
- Camera Configurator працює на рівні hardware (V4L2 API), Pre-Correction —
  на рівні software (обробка пікселів). Вони доповнюють один одного.

## Changelog

| Date | Change |
|------|--------|
| 2026-05-22 | v1.0 — Extracted from [C_WUS](./webcam_upscale.concept.md) as standalone stage document |
