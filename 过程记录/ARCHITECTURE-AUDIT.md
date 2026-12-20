# 架构体检与分层重构（2026-12-17）

本轮回应两个问题：**B2 是否真正收口**，以及**前后端是否在堆屎山**。结论：B2 功能/工程闭环成立，但不能宣称所有边界都已实现；前端与 FastAPI 层已完成分层，旧大模块仍有存量债，已登记拆分顺序并加了防回流门禁。本轮未 commit / push。

## 1. B2 收口判断

**已闭环（第 1–5 步）**

| 步骤 | 交付 | 证据 |
| --- | --- | --- |
| 1 接入 JobRepository | `POST /api/v1/ingestions` 幂等 + 202 + 阶段事件 | 契约测试 / worker runtime 测试 |
| 2 来源适配器 | `sources/` + `POST /api/v1/sources/resolve` | 离线适配器测试 |
| 3 旧流水线接 worker | `LegacyPipelineAdapter`、租约心跳、协作取消 | runtime / 生命周期回归 |
| 4 学习者写路径 + tutor v1 | schema v5、`learner/`、`tutor/`、30 条黄金评测 | 黄金 30/30 + 注入/相关性回归 |
| 5 前端课堂页 + 桌宠问答 | SSE（`status/anchor/delta/done`）、引用时间码、懂了/还没懂写 `mastery_evidence`、单入口 `launcher.py` | 645 pytest、自检 12/12、CDP 1440 实拍 |

**保留边界（不阻塞收口，但文档与回复中明确说）**

- 模型是“先校验、后按 64 字分片”的 SSE，不是 token 级流式；同步模型线程断开后无法中途打断。
- 来源元数据真实网络抓取仍未接通，当前以离线/本地描述为主。
- 输出安全是 prompt 约束 + 时间码引用 + 证据词重合 + 可插拔 `output_guard`，不是完整内容审核。
- 旧 Streamlit 设置页的 `removeChild` 报错是浏览器翻译/扩展改写 DOM 导致的前端崩溃，干净浏览器正常；由新端取代旧页。
- 已披露的 P2 边界与复核整改记录在 `过程记录/GROUND-AUDIT.md`。

## 2. 前端结构与边界

```
web/src/
  main.tsx
  app/            App 组装、今日数据、命令面板、顶栏、palette 动作、启动参数
  pages/          TodayPage、TodaySkeleton
  features/
    today/        ContinueCard、CourseShelf、DeskCard
    classroom/    components（View/Rail/Paper/Chat/Message/NoteMarkdown）
                  hooks（session/chat/feedback）
                  services/chat.ts（纯逻辑）
  shared/
    api/          http.ts（唯一 JSON 请求）、sse.ts（唯一 SSE fetch）、client.ts、types.ts、generated/
    lib/format.ts
  styles/         index.css + 8 个分文件，全部 ≤350 行
```

- `App.tsx`、页面、组件、hook 均受 `code_audit` 行数预算约束：页面/App ≤180、普通组件 ≤150、hook ≤160、service ≤350、CSS ≤350。
- 网关收敛：`shared/api` 外禁止 `fetch(` / `EventSource` / `axios`；组件不直接拼请求。
- 构建体积：JS 265.75KB / gzip 83.48KB；CSS 27.21KB / gzip 6.71KB（低于 250KB 首屏预算）。

## 3. 后端结构与边界

```
classmate/api_fast/
  app.py           115 行：create_app 组装、生命周期、依赖注入
  http.py          API_VERSION、ErrorEnvelope、SSEStreamingResponse、request-id、cursor、事件信封
  guards.py        鉴权/CORS/异常处理
  web_ui.py        web/dist 托管、token 注入、SPA 404 兜底
  routers/core.py  health/jobs/events/today/courses/notes/preferences/ingestions/sources
  routers/tutor.py learner signals/me、explanations、SSE stream
  schemas.py       Pydantic 请求/响应模型
classmate/tutor/
  service.py       336 行：TutorService 用例编排、落库、反馈
  anchors.py       FTS5 检索、窗口锚点、相关性
  prompting.py     155 行：注入正则、历史清洗、prompt 构造、输出 guard、LLM generator
```

- 兼容：`api_fast/app.py` 继续 re-export `_event_stream/_resolve_after/_resolve_cursor` 与 `build_llm_generator`；`tutor/service.py` 保留 `default_output_guard`、`_sanitize_evidence_text`、`_clean_history` 别名，测试与旧导入不破。
- `code_audit` 当前：215 Python 文件 / 50286 行，无死模块、无重复定义、无 >200 行函数；`frontend` 38 文件 / 3922 行 / 0 越界。

## 4. 存量债与拆分顺序（不遮掩；1–4 已拆）

`code_audit` 仍标为 warning 的大文件/函数（不阻塞，但后续特性不应继续往里塞）：

1. ✅ `classmate/jobs/repository.py`（1205 → 618 行）：拆出 `repository_support.py`（350 行，校验/映射/owner/close stages）与 `repository_lease.py`（326 行，claim/renew/cancel）；`JobRepository` facade 与 `classmate.jobs.repository.append_event` patch 点保留。
2. ✅ `classmate/legacy_import.py`（1321 → 170 行）：拆出 `legacy_import_common.py`（163 行，hash/legacy_imports 记账）、`legacy_import_record.py`（491 行，learner/review/focus）、`legacy_import_runs.py`（611 行，run/media/source/note）；`_IMPORTER_VERSION`、`_safe_json` 仍在 `legacy_import.py` 作为 patch 点，子导入器通过参数接收。
3. ✅ `classmate/sources/service.py::store_source_descriptor`（187 → 36 行）：拆出 `sources/descriptor_store.py`（250 行，校验/四表 upsert）。
4. ✅ `classmate/tutor/anchors.py`（463 → 150 行）：拆出 `anchor_text.py`（204 行，查询归一化/相关性）与 `anchor_sync.py`（147 行，字幕索引/legacy 读取）。
5. 旧 UI 大文件：`desktop.py` 1061、`scanner.py` 1032、`pet_card.py` 945、`orchestrator.py` 909、`pet_app.py` 816、`pet_controller.py 751`；触碰时优先抽新模块，只减不增。
6. 测试与脚本：`test_pet.py` 1235、`self_check.py` 1192、`test_pet_polish.py` 947；测试可按功能拆文件，脚本按 check 模块拆。

## 5. 最新验证（B3 收口后）

- 全量 pytest：**659 passed, 2 skipped**。
- `scripts/code_audit.py --json`：`ok=true`（225 Python 文件 / 51219 行；frontend 49 文件 / 5180 行 / 0 越界）。
- `scripts/self_check.py --skip-pytest --no-desktop`：网页新端（今日页/导入抽屉/设置页）与服务健康全 PASS；含桌宠完整复跑另记交接。
- `web`：`npx tsc --noEmit` 通过；`npm run build` 成功（JS gzip 87.37KB、CSS gzip 8.03KB）。
- CDP 1440 实拍：新端今日页、导入抽屉、设置页正常；截图在 `artifacts/self-check/latest/web-{home,import,settings}.png`。

## 6. B3 收口记录

- **B3-1 启动收敛**：`start.ps1/start.bat` 只启动小页；小页「打开网页」经 `launcher.py` 预检健康、跨进程锁幂等拉起 8788 API 并打开新端；`stop.ps1` 清理 `api_fast`；`setup.ps1` 旧 Go 服务可选。旧 8501/8090 不再自动启动。
- **B3-2 设置/小页页**：新端 `SettingsPage` + `features/settings/*` 接真实偏好/学习者/健康接口；5 个开关、4 档大小、3 种自动接入策略 + 白名单、本地服务状态；新样式拆成 `settings.css`（238 行）+ `settings-controls.css`（201 行）。
- **B3-3 偏好单入口**：`library.patch_preferences` 成功后写单条 `apply_prefs` 批量命令；`pet_app._apply_prefs_command` 批量应用并校验；旧 `ui/panels.py::_desktop_flag_toggle` 改走 `patch_preferences`，双写路径为 0。
- **B3-4 导入向导**：`ImportDrawer` + `useIngestionJob` 接 `POST /api/v1/ingestions` 与 `GET /api/v1/jobs/{id}` 轮询；今日页计划项/空状态与命令面板入口打通。
- **B3-5 旧入口退场与自检**：`scripts/self_check.py` 网页 E2E 改测新端（内置临时 API + CDP 今日/导入/设置）；旧 Streamlit 检查退场，8501/8090 仅兼容清理。
- **后端拆分**：第 4 节 1–4 已全部完成，保留原 facade/导出/monkeypatch 语义；剩余旧 UI 大文件与测试/脚本按第 4 节 5–6 在触碰时继续收口。
- **2026-12-17 启动体验加固**：桌面课伴加按数据目录隔离的跨进程单实例互斥锁（`classmate/single_instance.py`），重复启动只向已运行小页发 `show` 并退出，不再出现双小页/双托盘；桌面「课伴」快捷方式改为 `pythonw -m classmate desktop --hidden` 直启，新增「课伴网页」快捷方式（`pythonw -m classmate open-web`），API 子进程改用 `CREATE_NO_WINDOW`；`start.ps1` 联合 `desktop.pid` 与 `desktop_state.json` 识别旧实例并兼容重复启动退出码 0。全量 pytest 659 passed, 2 skipped。

## 7. B4 稳定性与交付收口（2026-12-17）

- 分层保持：新增逻辑落在既有边界——`core/db.py`（锁错误/备份校验恢复）、`observability.py`（JSONL 日志）、`api_fast/guards.py`（请求日志）、`scripts/{soak_check,sse_soak,backup_check}.py`（门禁脚本）、`tests/test_b4_stability.py`（演练回归）；未引入新依赖，前端零改动。
- 错误路径：DB 锁→`503 storage_busy` 信封；磁盘满/替换失败→`backup_failed`；worker 硬崩后租约过期由新 worker 接管（旧阶段 `lease_expired`）；模型超时由 tutor 降级 scaffold。
- 契约：OpenAPI 快照全量比对作为单测门禁；`scripts/export_openapi.py` + `npm run gen:api` 仍是唯一更新入口。
- 验证：全量 pytest **667 passed, 2 skipped**；`code_audit` ok（229 Python 文件 / 52553 行；前端 49 文件 / 5180 行 / 0 越界；大文件提醒 9、长函数提醒 15，均在存量旧 UI/脚本/测试，新文件无告警）；`self_check --skip-pytest --no-desktop` **13/13 PASS**；SSE 短冒烟（35 事件 / 12 次重连 / 0 丢 0 重）与真实库备份恢复演练 PASS。
- 存量债口径：`desktop.py`/`scanner.py`/`pet_card.py`/`orchestrator.py`/`pet_app.py` 与测试/脚本大文件仍是 warning，不阻塞；后续触碰按只减不增处理。复盘页/API 独立于 B4，接下来进入。
