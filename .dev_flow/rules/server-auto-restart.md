# Rule: Auto-Restart Server After Source Changes

**Severity:** must

## Вимога

Після будь-яких змін у server-side коді (`src/webcam_upscale/*.py`),
дев-сервер повинен бути **автоматично перезапущений** згідно з безпечним
протоколом (без `kill`, без orphan-камер), щоб користувач бачив актуальну
поведінку без додаткового запиту "перезапусти сервер".

## Що рахується server-side зміною

Будь-яка зміна, що впливає на runtime-поведінку запущеного процесу:

| Файли | Чи треба перезапуск |
|-------|--------------------|
| `src/webcam_upscale/*.py` | **Так** |
| `pyproject.toml` (deps) | **Так** (після `pip install -e .`) |
| `static/*.html`, `static/*.js`, `static/*.css` | Ні (досить F5 у браузері) |
| `docs/**`, `.dev_flow/**`, `tests/**` | Ні |
| `CLAUDE.md`, `README.md` | Ні |

Якщо в межах однієї відповіді змінювалися **і** server-side, **і** клієнтські
файли — все одно потрібен перезапуск (через server-side зміну).

## Безпечний протокол перезапуску

Деталі — в [skill: CameraAndServerLifecycle](../skills/runtime/camera-and-server-lifecycle.md)
та в [rule: server-singleton](./server-singleton.md).

### Спосіб A (рекомендований): systemd --user unit

Якщо встановлено юніт `~/.config/systemd/user/webcam-upscale.service` (див.
розділ нижче), перезапуск — це одна команда:

```bash
systemctl --user restart webcam-upscale
```

Юніт надсилає `SIGINT` (uvicorn graceful shutdown → `on_event("shutdown")` →
камера звільнена), чекає до 10 s, потім за потреби SIGKILL-ить **усю**
cgroup юніта — multiprocessing-fork orphans (історичний bug) реапяться
автоматично за рахунок cgroup-tracking. Restart-cycle ~ 0.3 s.

Smoke-check: `curl -s -m 2 http://127.0.0.1:8000/api/sources` повертає JSON.

### Спосіб B (fallback, коли юніта немає): ручний протокол

1. **Якщо сервер запущений**:
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/shutdown
   ```
   Зачекати ~1-3 секунди.
2. **Перевірка**: `curl -s -m 2 http://127.0.0.1:8000/api/sources` має не
   відповісти; `sudo fuser -v /dev/video0` (за наявності прав) має бути
   порожнім.
3. **Запуск**: `uvicorn webcam_upscale.api:app --host 127.0.0.1 --port 8000`
   у background (без `--reload`, якщо очікуються наступні bulk source edits).
4. **Smoke-check**: `curl -s -m 2 http://127.0.0.1:8000/api/sources` повертає JSON.

### Встановлення юніта (одноразово)

Файл `~/.config/systemd/user/webcam-upscale.service` створено на поточному
хості 2026-07-10 (перший раз — 2026-05-24 на попередній машині; шляхи
оновлено: проєкт у `~/Projects/WebcamUpscale`, python — локальний `.venv`,
додано `Environment=RUSTICL_ENABLE=iris` — без нього Mesa rusticl не
експонує OpenCL-пристрій на Intel iGPU цієї машини). Якщо потрапили на
свіжий хост:

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/webcam-upscale.service <<'EOF'
[Unit]
Description=WebcamUpscale dev server (FastAPI + uvicorn)
After=network.target

[Service]
Type=simple
WorkingDirectory=/home/yavfast/Projects/WebcamUpscale
Environment=RUSTICL_ENABLE=iris
ExecStart=/home/yavfast/Projects/WebcamUpscale/.venv/bin/uvicorn webcam_upscale.api:app --host 127.0.0.1 --port 8000
KillSignal=SIGINT
TimeoutStopSec=10
KillMode=mixed
Restart=on-failure
RestartSec=2

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user start webcam-upscale
# Опціонально: автозапуск при логіні
# systemctl --user enable webcam-upscale
```

Корисні команди:
| Команда | Що робить |
|---|---|
| `systemctl --user status webcam-upscale` | Стан + останні логи |
| `journalctl --user -u webcam-upscale -f` | Live-логи |
| `systemctl --user stop webcam-upscale` | Graceful stop |
| `systemctl --user enable webcam-upscale` | Автозапуск при логіні |

## Винятки

- **Якщо сервер не запущений** — нічого не треба робити; повідомити
  користувачу що нові зміни буде видно після ручного `uvicorn ...`.
- **Якщо користувач явно попросив НЕ перезапускати** ("не чіпай сервер",
  "залиш як є", "тільки код") — поважати запит.
- **Якщо `pytest` тестів не пройшов** — не перезапускати, повідомити про
  баг і запропонувати fix. Перезапуск зламаного коду тільки сплутає
  спостереження.

## Чому це правило існує

Інакше виникає типовий цикл: AI редагує сервер → відповідає "готово, тестуй" →
користувач відкриває браузер → бачить стару поведінку → питає "сервіс
перезапущено?" → AI робить ще один крок. Це зайвий round-trip і втрата
довіри до відповіді "готово". (Прецедент: 2026-05-24.)

## Як застосовувати

Після завершення `Implement` / `Fix` / `Propagate` фази, що змінила
server-side файли:

1. Перевірити стан юніта:
   ```bash
   systemctl --user is-active webcam-upscale
   ```
   - `active` → виконати `systemctl --user restart webcam-upscale`.
   - `inactive` / `failed` → виконати `systemctl --user start webcam-upscale`
     і повідомити користувачу, що сервіс не був активний.
   - Юніта немає (`Unit ... not found`) → fallback на спосіб B (ручний
     протокол), і **запропонувати встановити юніт** (див. секцію вище).
2. Smoke-check: `curl -s -m 2 http://127.0.0.1:8000/api/sources` повертає JSON.
3. У підсумковому повідомленні явно зазначити: "Сервер перезапущено через
   systemd на :8000, можна тестувати" або відповідний інший статус.
