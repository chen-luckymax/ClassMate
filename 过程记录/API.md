# ClassMate local API

> 注：本文描述现有 `classmate.api`（v1 过渡接口）。目标 `/api/v1` 契约、SSE、错误信封与迁移计划见 [BACKEND.md](BACKEND.md)。

`classmate.api` is the boundary a new frontend should use. It has no Streamlit
import. `ui/app.py` uses the same verbs through `classmate.service.TaskService`;
`classmate.client.ClassMateClient` is the HTTP client.

Start it explicitly for a new frontend:

```powershell
.venv\Scripts\python.exe -m classmate.api --port 8765
```

The server binds `127.0.0.1` by default. A token is stored in
`data/api.token`; send it as `X-ClassMate-Token` on every non-media request.
`GET /media/<run_id>` cannot carry that header inside a `<video>` element, so it
requires a per-run signature in the query instead: `?t=<media_signature>`.
`api.media_url()` builds the full URL; without a valid signature the route
answers `403` and serves nothing. It still only resolves the `video_path`
already recorded in that run's `timeline.json`.

CORS echoes a loopback `Origin` (`127.0.0.1` / `localhost` / `::1`) and sends no
`Access-Control-Allow-Origin` otherwise, so a page on the internet cannot read
local responses with `fetch()`.

## Core endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | process/data-dir/LLM readiness |
| GET | `/runs` | recent runs, same shape as the sidebar |
| POST | `/runs` | start a run (`source`, optional `subtitle`, `cookies`, `cookies_from_browser`, `run_id`, `quick`, `scenario`) |
| GET | `/runs/<id>` | status, stage, warnings |
| GET | `/runs/<id>/note` | `markdown`, `timeline`, `report`, `docx_path` |
| GET | `/runs/<id>/timeline` | sections/frames for the player |
| POST | `/runs/<id>/explain` | `{t, question}` → segment explanation + patch |
| GET | `/runs/<id>/playhead` | `{t, source, playing, fresh}` |
| POST | `/runs/<id>/playhead` | `{t, source, playing}`; player writes this |
| POST | `/runs/<id>/cancel` | stop a background job |
| GET | `/media/<id>?t=<sig>` | Range-capable video stream for the HTML5 player |

`PUT` is accepted only on `/runs/<id>/playhead`; any other path answers `405`,
so `PUT /runs` can no longer start a download job by accident.

## Player bridge

`ui/player.html` is loaded by `components.html`. It owns a real `<video>` and
POSTs `video.currentTime` once per second. `desktop.read_ui_t()` reads the same
state, so the floating assistant follows the browser instead of the last
chapter click.

This only works when `timeline.json` has a downloaded local `video_path`. A
Bilibili iframe without a local file cannot expose `currentTime` cross-origin;
the UI says so and falls back to chapter/seconds positioning.

## Quick example

```python
from classmate.config import Settings
from classmate.client import ClassMateClient

settings = Settings.from_env()
with ClassMateClient.from_settings(settings) as client:
    run = client.start_run("https://www.bilibili.com/video/BV...")
    print(run["run_id"])
    print(client.get_status(run["run_id"]))
```
