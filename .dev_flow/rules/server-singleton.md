# Rule: Server Lifecycle

**Severity:** must

## Заборонено

- `kill`, `kill -TERM`, `kill -9`, `fuser -k` для зупинки сервера
- Запуск другого сервера на іншому порті

`kill` будь-якого виду залишає V4L2 buffers в ядрі заблокованими.
Камера стає недоступною до фізичного reconnect USB. Це незворотня
проблема без root-доступу.

## Як зупиняти / перезапускати сервер

### Preferred: через systemd --user юніт

Якщо встановлено `~/.config/systemd/user/webcam-upscale.service` (див.
[server-auto-restart](./server-auto-restart.md) для деталей):

```bash
systemctl --user stop webcam-upscale       # graceful stop
systemctl --user restart webcam-upscale    # graceful restart (~0.3s)
```

Юніт надсилає `SIGINT` (= Ctrl+C path uvicorn), `on_event("shutdown")` звільняє
камеру, через 10 s якщо ще живий — SIGKILL усій cgroup юніта (orphans
multiprocessing-fork нащадків теж приберуться автоматично).

### Fallback: HTTP-endpoint (якщо юніта немає)

```bash
curl -s -X POST http://127.0.0.1:8000/api/shutdown
```

Endpoint `POST /api/shutdown`:
1. Зупиняє всі CameraService (`cam_pool.stop_all()` → `cap.release()`)
2. Відправляє SIGINT поточному процесу через 0.5s
3. Uvicorn обробляє SIGINT gracefully — виконує shutdown handlers

## Як запускати сервер

### Preferred:

```bash
systemctl --user start webcam-upscale
```

### Fallback:

1. Перевірити: `curl -s -m 2 http://127.0.0.1:8000/api/sources` — якщо відповідає, сервер вже працює.
2. Якщо сервер вже є — зупинити через `POST /api/shutdown`, дочекатись завершення.
3. Запустити: `uvicorn webcam_upscale.api:app --host 127.0.0.1 --port 8000` (без `--reload` для bulk-edit сесій).

## Якщо порт зайнятий мертвим процесом

Не намагатися kill. Попросити користувача зупинити процес зі свого терміналу,
або дочекатися TCP timeout (~2-4 хвилини).
