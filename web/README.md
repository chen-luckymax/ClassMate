# ClassMate 新网页端（B1 今日学习台）

Vite + React + TypeScript 严格模式 + Tailwind v4（设计变量与原 `web/prototype` 一致）。

## 本地开发

1. 启动 B1 API（仓库根目录，默认 `127.0.0.1:8788`）：

   ```powershell
   .\.venv\Scripts\python.exe -m classmate.api_fast --port 8788
   ```

   API 沿用 `data/api.token`（或环境变量 `CLASSMATE_API_TOKEN`）。首次启动时会初始化/迁移 SQLite 并幂等导入旧 JSON/`data/videos` 元数据。若想先用副本验证，可设置 `CLASSMATE_HOME` 与 `CLASSMATE_DATA_DIR` 指向临时目录。

2. 启动前端（另开终端）：

   ```powershell
   cd web
   npm install
   npm run dev
   ```

   打开 `http://127.0.0.1:5173/`。Vite 开发代理把 `/api` 转发到 `http://127.0.0.1:8788`，并在代理侧附加 token，浏览器端不接触 token。可用 `CLASSMATE_API_BASE` 改代理目标。

## 构建与类型

```powershell
npm run build          # tsc --noEmit + vite build，JS gzip 预算 ≤250KB
npm run gen:api        # 由 openapi.json 生成 src/shared/api/generated/schema.d.ts
```

重新生成 OpenAPI（仓库根目录）：

```powershell
.\.venv\Scripts\python.exe scripts\export_openapi.py
cd web; npm run gen:api
```

## B1 范围

- 今日学习台接入 `/api/v1/today`：继续学习、课程书架（真实数据切课）、三步计划、小页学习签。
- 加载骨架、空态、错误态（含 request_id 与重试）、⌘/Ctrl+K 快捷指令面板。
- 沉浸课堂/复盘/设置/导入仅保留入口与提示，B2 起接入真实功能；旧 Streamlit 页面在过渡期继续兜底。