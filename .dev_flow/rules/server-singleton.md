# Rule: Server Lifecycle

**Severity:** must

## Заборонено

- `kill`, `kill -TERM`, `kill -9`, `fuser -k` для зупинки сервера
- Запуск другого сервера на іншому порті

`kill` будь-якого виду залишає V4L2 buffers в ядрі заблокованими.
Камера стає недоступною до фізичного reconnect USB. Це незворотня
проблема без root-доступу.

## Як зупиняти сервер

Єдиний дозволений спосіб:

```bash
curl -s -X POST http://127.0.0.1:8000/api/shutdown
```

Endpoint `POST /api/shutdown`:
1. Зупиняє всі CameraService (`cam_pool.stop_all()` → `cap.release()`)
2. Відправляє SIGINT поточному процесу через 0.5s
3. Uvicorn обробляє SIGINT gracefully — виконує shutdown handlers

## Як запускати сервер

1. Перевірити: `curl -s http://127.0.0.1:8000/api/sources` — якщо відповідає, сервер вже працює
2. Якщо сервер вже є — зупинити через `POST /api/shutdown`, дочекатись завершення
3. Запустити: `uvicorn webcam_upscale.api:app --reload --port 8000`

## Якщо порт зайнятий мертвим процесом

Не намагатися kill. Попросити користувача зупинити процес зі свого терміналу,
або дочекатися TCP timeout (~2-4 хвилини).
