# Rule: Client Configs Must Be Backend-Valid; Never Swallow Config-Update Errors

**Severity:** should
**Source:** fix phase observation (2026-06-01 — deblur "does nothing" bug)

## Вимога

1. **Приводка на клієнті.** Будь-яке UI-поле, що мапиться на параметр із server-side
   валідацією (Pydantic-інваріант у `models.py`), має приводитись
   (coerce / clamp / snap) до валідного значення **перед** відправкою, щоб
   `PipelineConfig` ніколи не відхилявся з HTTP 422.
   - Приклади: `psf_kernel_size` — непарне в `[3,51]` → snap; `wiener_snr > 0`,
     `rl_iterations ∈ [1,500]` → clamp. Див. `buildRestorationConfig` /
     `_oddKernelSize` / `_clamp` у `static/app.js`.
2. **Не ковтати помилки оновлення конфігу.** Виклики `/api/stream/update` (і подібні
   hot-update) **не можна** загортати в `catch (_) {}`. Мінімум — `console.warn` +
   видимий статус. Мовчазний 422 означає, що стрім тихо лишає попередній конфіг, і
   зміна в UI «нічого не робить» — без жодного фідбеку.

## Чому

Парне `psf_kernel_size=8` зробило `RestorationConfig` невалідним → весь
`PipelineConfig` відхилявся (422) → `pushStreamConfig` ковтав помилку → deblur
ніколи не застосовувався у стрімі, без жодного сигналу. Діагностика забрала багато
кроків саме через мовчазність.

## Як застосовувати

- Клієнтська приводка **дублює**, а не замінює серверну валідацію: бекенд лишається
  джерелом істини; приводка лише гарантує, що валідний шлях завжди досяжний.
- Тримай межі синхронними з відповідним `*.sp.md` (напр. RestorationConfig —
  [SP_DBL_01_01](../../docs/deblur.sp.md)).
- Поширюється на всі `build*Config()` у `static/app.js`, не лише deblur.
