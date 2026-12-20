# ClassMate 后端地基评估与目标架构

> 日期：2026-12-17  
> 关联：[ENGINEERING.md](ENGINEERING.md)、[roadmap-v2.md](roadmap-v2.md)、[DESIGN.md](DESIGN.md)、[ARCHIVE.md](ARCHIVE.md)、[ARCHITECTURE.md](ARCHITECTURE.md)、[ADR 0001](adr/0001-backend-foundation.md)  
> 结论先行：**不推倒重写，但必须做一次“地基改造”。** 现有流水线和教学逻辑是资产；当前后端的数据归属、任务运行时和 API 边界还撑不起“多平台自动接入 + 实时陪学 + 懂我的讲解 + React 新端”。

---

## 1. 评估结论

| 判断 | 结论 |
| --- | --- |
| 要不要推倒重写整个后端？ | **不要。** 重写会丢掉已验证的扫描、ASR、审图、笔记生成、质检、判题沙箱和 60 个测试文件，也赶不上 1 月 10 日。 |
| 现在的后端算不算好地基？ | **不算。** 它是“能跑通单条视频流水线的强多模块原型”，不是“可承接多端、多来源、长期学习者状态的后端”。 |
| 要改到什么程度？ | **一次有边界的完整地基升级**：模块化单体 + 本地优先单一事实库 + SQLite 持久任务/事件 + 版本化 FastAPI + 来源适配器 + 统一学习者模型。旧流水线被适配器包进来，逐步“绞杀”旧入口，而不是推平。 |
| 最优先改什么？ | ① 收敛多份互相打架的数据真相；② 用结构化任务/事件替代“子进程 + 日志正则”；③ 建立 `/api/v1` 契约层；④ 建来源适配器与统一学习者模型。 |

一句话：**教学逻辑保留，地基换承重墙。**

---

## 2. 现状审计（有证据）

### 2.1 没有真正的后端边界

- 新前端真正要复用的能力远不止现有 12 个接口。Streamlit 仍在进程内直接调用 `TaskService`，并绕过它直接 import 后端模块：`ui/context.py` 直接引入 `Settings/ProfileStore/TaskService`，`ui/listen.py` 直接操作 `Archive/docx_export/exercises/note_text/runner`，`ui/assistant.py` 直接调 `desktop/segment_help/prompts/tutor/voice_input`，`ui/panels.py`、`ui/practice.py` 同样如此。
- 现有 `classmate/api.py` 只有 runs / note / timeline / explain / playhead / cancel / practice submit/history / media 等少数端点；今日统计、课程书架、章节、练习详情、错题队列、复盘、设置/偏好、导入任务、实时旁听、AI 课伴对话全部没有稳定 HTTP 契约。
- 结论：现在 React 新端接不上“今日 → 课堂 → 复盘 → 设置”完整闭环，只能边做页面边往 API 打补丁，正是未来屎山的入口。

### 2.2 多份真相与双写风险

| 数据 | 现在存在哪 | 风险 |
| --- | --- | --- |
| 概念/坑/错题 | SQLite `archive.py` 的 `concepts/pitfalls/submissions`；同时又有文件 `learner.json` 的 `learned_concepts/pitfalls_hit`；错题掌握还记在 `pet_review.json` 的 `mastered` | 同一条学习事实多处写、口径不同；实测 `classmate.db` 里 `concepts=0, pitfalls=0`，而 `learner.json` 已有 `learned_concepts` 和 `pitfalls_hit`，已经分叉 |
| 学习者画像 | Python `ProfileStore` 直接写 `learner.json` 并请求 Go 服务；Go 服务 8090 也写同一个文件，各有自己的锁 | 两套锁互不感知，并发写可能互相覆盖；Go 服务停了以后 Python 走文件回退，恢复后状态不一定一致 |
| 偏好与陪伴状态 | `pet_ui.json`、`pet_focus_log.json`、`pet_review.json`、`desktop_state.json`、`desktop_command.json` | 每个模块自己读文件，网页/桌面/后台进程各自解释；没有统一查询入口 |
| 运行结果 | SQLite 只有少量索引表；真正的状态在 `data/videos/<run>/run.json/timeline.json/report.json/note.md` 与 `data/jobs/<run>.json` | 文件是唯一真相，列表/统计/跨课复习全靠扫目录；损坏或并发写没有事务保护 |

`Archive` 本身也有基础隐患：建库 `PRAGMA user_version` 仍为 0；迁移是手写 `ALTER TABLE` 补列；`_execute/_query` 捕获所有异常后静默返回空（`archive.py` L208-231），数据库坏了或锁了看不出来；连接默认不开启外键；`events` 表只写不读，不是真正的事件总线。

### 2.3 任务运行时是“子进程 + PID + 日志正则”

- `runner.py` 每次跑任务 `subprocess.Popen` 起一个 `python -m classmate.cli run/quick`，把 `job.json` 写盘；`job_status()` 读 `run.json` + `job.json` + 日志尾部正则 `^\[\s*(\d+)%\]` 猜进度；取消是 `taskkill /PID /T /F`（L187-199）。
- 无法结构化知道“卡在哪个阶段、每阶段耗时、失败原因是什么、重试了几次”；无法从断点恢复；无法给前端推送阶段性事件；快速预览（先出字幕/大纲，再后台慢慢转写）没有承载点；强杀进程可能丢最后一段旁听和写了一半的文件。
- `live.py` 旁听是 90 秒一段、`STOP` 文件收尾、`live_state.json` 写进度；对“实时陪学”的反馈粒度和事件流都不够。
- `POST /runs/<id>/explain` 在 HTTP handler 里同步等模型返回；没有流式、没有超时契约、没有并发/重试语义。

### 2.4 API 与可观测性缺口

- `api.py` 用标准库 `ThreadingHTTPServer` + 手写路由表 + 手写 JSON 字典，没有 Pydantic 请求/响应校验、没有 OpenAPI、没有版本前缀、没有统一错误码、没有 `request_id`、没有分页、没有 SSE、没有幂等键。
- 500 直接把 `f"{type(exc).__name__}: {exc}"` 返回客户端；日志靠任务 log 文本，没有结构化事件与耗时。
- 已有优点要保留：只绑 `127.0.0.1`、Bearer token、媒体 URL 用 HMAC 签名且支持 Range、CORS 只回环、任务不阻塞 Streamlit。

### 2.5 接入方式还是“一次一个 run”

- `scanner.prepare_source` 处理 yt-dlp 链接或本地文件；桌面悬浮窗靠窗口标题/浏览器地址栏猜当前视频；旁听要手动点开始、90 秒落一段。没有一个统一的“来源解析”层做规范化 ID、去重、缓存复用、能力声明与自动接入。
- 对“自动接入正在看的视频、多平台、甚至实时”的愿景，现在缺：平台适配器、来源/媒体/会话模型、快速路径（先字幕/元数据，后补全）、实时滚动转写事件、隐私开关与可见指示。

### 2.6 现有资产（必须保留）

- 证据化流水线的领域知识：下载/字幕/ASR worker、切节、OCR/审图重抽、笔记生成与质检、场景模板、代码沙箱、Word 导出。
- 清晰的学习档案理念（事实层/切片层/模型层）与反馈维度、风格规则。
- 能用的练习判分、错题队列、专注/勿扰、桌面小页底座。
- 60 个测试文件、原子写工具、`self_check.py`/`soak_check.py`、失败可见的工程文化。

---

## 3. 目标架构：本地优先的模块化单体

```
┌───────────────────────────┐   ┌───────────────────────────┐
│ Web SPA (React + TS)      │   │ 桌面小页 (PySide6)        │
│ 今日/课堂/复盘/设置        │   │ 反射动画/气泡/问答卡       │
└─────────────┬─────────────┘   └─────────────┬─────────────┘
              │ HTTP / SSE (127.0.0.1)         │ HTTP / SSE（同一套 API）
              └───────────────┬────────────────┘
                              ▼
      ┌──────────────────────────────────────────────────┐
      │ FastAPI 本地网关 `/api/v1`                         │
      │ middleware: token / CORS / request-id / error      │
      │ router → service → repository / adapter            │
      └───────┬───────────┬───────────┬───────────┬───────┘
              │           │           │           │
      ┌───────▼────┐ ┌────▼─────┐ ┌───▼──────┐ ┌──▼──────────┐
      │ Ingestion  │ │ Library  │ │ Learning │ │ Companion   │
      │ 来源适配器  │ │ 课程/媒体 │ │ 练习/复习 │ │ 对话/工具/   │
      │ 自动接入    │ │ 笔记/章节 │ │ 掌握度    │ │ 导演/记忆    │
      └───────┬────┘ └────┬─────┘ └───┬──────┘ └──┬──────────┘
              │           │           │           │
      ┌───────▼───────────▼───────────▼───────────▼──────────┐
      │ 本地核心：SQLite（WAL，单一事实源）                   │
      │ sources/media/courses/... + jobs/job_stages/events    │
      │ learner_profile/prefs/mastery_evidence/memory          │
      │ Repository（事务） + 迁移（user_version）               │
      └───────┬───────────────────────────────────────────────┘
              │
      ┌───────▼───────────────────────────────────────────────┐
      │ Local Job Worker（SQLite 队列，单写者，可恢复）        │
      │ 调既有流水线/ASR worker/模型，写结构化阶段与事件        │
      └───────────────────────────────────────────────────────┘
      外部适配器：LLM provider / ASR / yt-dlp / FFmpeg / 文件系统 / 浏览器上下文
```

### 3.1 六条架构原则

1. **单一事实源。** 学习数据、任务、偏好、记忆、来源与课程元数据全部进 `data/classmate.db`；笔记 Markdown、图片、音频、视频文件仍是产物，只由 DB 中的记录引用。`learner.json`、`pet_*.json` 保留导出/兼容，不再是第二真相。
2. **单写者。** UI（网页、桌面、脚本）只能通过 service/API 写数据；同一聚合只有一个 repository 入口。Python 与 Go 不再同时写 `learner.json`；Go 画像服务在迁移期做只读兼容代理，之后退休。
3. **模块化单体。** 一个进程、一个数据库、按领域分模块；模块间不互相 import repository，不跨表写；需要联动发领域事件。
4. **事件与任务持久化。** 任务的每次状态变化与领域事件在同一事务写进事件表（事务外箱）；SSE、前端缓存失效、小页导演层都消费同一事件流，不靠扫日志。
5. **适配器包围旧代码。** 旧 `Orchestrator`、`scanner` 等先作为 `LegacyPipelineAdapter` 被新 job worker 调用；新功能写在新模块；每迁走一段就从旧入口减一段，不复制逻辑。
6. **本地优先。** 不引入 Redis/Celery/Postgres/云队列；SQLite WAL + `BEGIN IMMEDIATE` + 单机 worker 足够支撑个人使用，且零运维、离线可用、数据可控。

### 3.2 领域边界

| 模块 | 负责 | 不负责 | 主要对外能力 |
| --- | --- | --- | --- |
| `ingestion` | 来源解析、自动接入、媒体缓存、快速路径、实时旁听 | 写笔记/决定教学策略 | `resolve_source`, `start_ingest`, `live_session` |
| `library` | 课程、媒体、章节、字幕、笔记、练习提取结果 | 学习者状态 | 今日/课程书架/课堂页数据 |
| `learning` | 提交判定、错题/复习调度、掌握度证据 | 模型人格/UI | 随堂题、复盘、review queue |
| `learner` | 画像、偏好、概念关系、误解、解释偏好、记忆 | 对话 UI | `learner/me`, mastery context, memory CRUD |
| `companion` | 对话编排、工具白名单、主动导演、离线模板 | 直接读文件/直接写库 | `ask`, `chat` SSE, `actions`, `events` |
| `jobs` | 任务队列、阶段、取消、租约、恢复、事件外箱 | 具体业务逻辑 | `/jobs`, `/events` SSE |
| `system` | 健康、配置、备份/恢复、清理、日志 | 业务 | `/health`, `/system/*` |

依赖方向：`api router → application service → repository / adapter`。`domain` 层不 import FastAPI、Streamlit、PySide6、sqlite3 细节；repository 是唯一 SQL 入口。

---

## 4. 数据地基（SQLite 单库 + 迁移）

### 4.1 连接与迁移规则

- 连接参数固定：`journal_mode=WAL`、`foreign_keys=ON`、`busy_timeout=5000`、`synchronous=NORMAL`；写事务用 `BEGIN IMMEDIATE`，短事务，不在事务里调模型/网络。
- 每个请求 / 任务阶段获取独立连接；不跨线程共享；连接关闭统一。
- 迁移用只向前编号 SQL/Python 阶梯，记 `schema_migrations` 并推进 `PRAGMA user_version`；每个迁移原子执行，拒绝打开更高版本库；现有 8 张表作为 v1 基线纳入迁移，不再每次连接执行建表脚本。
- 备份用 `VACUUM INTO`（清理/升级前自动留一份，保留最近 N 份）；恢复有受保护的 CLI/系统接口。日志、耗时、请求 ID 结构化落盘，不记密钥和完整对话。
- Repository 抛领域错误，不再静默吞异常；降级策略在 service 层显式做（如 archive 不可用时用本地默认，但要打 warning/事件）。

### 4.2 核心表（目标 v2 概览）

| 领域 | 表 | 关键内容 |
| --- | --- | --- |
| 来源与媒体 | `sources`, `media`, `media_tracks`, `live_sessions` | `source_key`（bvid+cid / youtube id / 文件 hash / loopback 会话）、平台、规范化 URL、能力/DRM 标记、缓存路径、时长、去重 |
| 课程与库 | `courses`, `course_episodes`, `sections`, `transcript_cues`, `notes` | 课程-集-节关系；每节起止、标题、字幕 cue 与 FTS5 索引；笔记版本与产物路径 |
| 任务与事件 | `jobs`, `job_stages`, `events` | 任务状态/幂等键/租约/重试/取消请求；阶段进度/耗时/错误；追加式领域事件（供 SSE 与导演层消费） |
| 练习与复习 | `exercises`, `submissions`, `review_items` | 稳定 `exercise_key`、判分结果、间隔复习状态（下次复习、间隔、难度、最近结果），替代 `pet_review.json` |
| 学习者 | `learner_profile`, `learner_prefs`, `concepts`, `concept_edges`, `mastery_evidence`, `misconceptions`, `memory_items` | 掌握度证据与置信度；概念前置关系；误解与纠正；可解释、可编辑、可删除的记忆条目（带来源） |
| 反馈与风格 | `feedback`, `style_rules` | 保留现有设计，补 `source_ref` 与时间 |
| 课伴 | `companion_threads`, `companion_messages`, `companion_actions` | 会话、流式消息、工具调用与用户确认记录；不把完整对话默认喂给后续请求，只取切片 |

### 4.3 从旧结构迁移

- 第一步迁移只做**新增 + 读旧写新**：新表与旧表共存；启动时一次性把 `learner.json`、`pet_review.json`、`pet_focus_log.json`、`videos/*/run.json` 的已知数据导入新表（幂等、可重跑、记录来源）；旧文件保留为兼容导出。
- `Archive` 保留类签名作为过渡适配器，内部改为调新 repository；调用方逐批迁移，避免大爆炸式改动。
- 产物目录 `data/videos/<run_id>/` 路径不变，旧脚本/桌面兼容；DB 的 `notes`/`media` 只存相对路径与版本号。
- 删除/清理策略由 `system` 统一按“DB 引用 + 可重建标记”决定，不再各模块自己删。

---

## 5. 任务引擎与事件流

### 5.1 任务状态机

`queued → running → succeeded | failed | cancelled`；支持 `cancel_requested`（协作式取消，阶段边界停）、租约 `lease_expires_at`（worker 崩溃后超时可被重新领取）、`attempt/max_attempts`、幂等键（同来源同模式不重复跑）。

- 任务阶段示例（全量）：`resolve_source → fetch_metadata → fetch_subtitles → transcribe(optional) → segment → extract_frames(optional) → generate_note → review_note → export → publish`。
- **快速路径**：对可拿到字幕/元数据的平台先跑 `resolve → fetch_metadata → fetch_subtitles → segment → outline` 并发布事件，再用同一任务继续完整流程；旁听会话用 `live_chunk` 事件滚动发布转写与理解补丁。
- 每个阶段写 `job_stages` 与 `job.updated/job.stage.completed` 事件；前端和桌面小页通过 SSE 订阅，不再轮询日志。
- 生产入口 `classmate.api_fast.app:app`（含 `python -m classmate.api_fast`）创建 app 时显式 `worker_enabled=True`，随 lifespan 启停 ingestion worker；测试与 `scripts/export_openapi.py` 使用默认 `create_app()`（不启 worker）。`GET /api/v1/health` 的 `worker` 字段暴露 `enabled/running/last_error`，启用但线程未运行时返回 `degraded`。
- 旧 CLI 子进程先由 `LegacyPipelineAdapter` 调用并把它的 0-100% 进度映射到阶段事件；随后把 `Orchestrator` 的步骤按阶段迁进 worker，旧入口只减不增。
- 取消先置 `cancel_requested`，worker 在阶段/子进程边界优雅停止；仅在超时后才终止子进程（不再是默认 `taskkill /F`）。

### 5.2 领域事件

统一信封：`{id, seq, type, aggregate_type, aggregate_id, payload, source, schema_version, created_at}`。首批事件：

- `source.detected` / `media.cached`
- `job.created` / `job.updated` / `job.stage` / `job.completed` / `job.failed`
- `session.live_started` / `session.transcript_chunk` / `session.stopped`
- `note.published`
- `practice.submitted` / `review.due` / `concept.mastery_updated`
- `focus.started` / `focus.finished`
- `companion.bubble` / `companion.action_result`

事件既用于 SSE，也用于小页导演层触发（听完、错题到期、专注结束、久坐），并保证事务一致：写业务表与写事件在同一事务内（outbox），worker 崩溃后不会出现“状态变了但事件丢了”。参考单机 SQLite 事务外箱/可靠任务设计：<https://pypi.org/project/ballast.py/>、<https://idealogic.io/blog/mobile-app-architecture>。

---

## 6. 多平台自动接入与实时学习

### 6.1 来源适配器

统一接口：`match(context) -> confidence`、`resolve(input) -> SourceDescriptor`、`capabilities`（是否可下载、是否有公开字幕、是否 DRM 保护、能否旁听）、`fetch_track()`。首批：

| 适配器 | 覆盖 | 快速路径 | 限制 |
| --- | --- | --- | --- |
| `BilibiliAdapter` | BV/av/ep 链接、分 P、桌面地址栏识别 | 元数据 + 已有字幕/CC，无字幕则下载音频转 ASR | 无 cookies 时部分字幕不可得；不绕过付费/DRM |
| `YouTubeAdapter` | watch/shorts/youtu.be、分 P | 元数据 + 自动/人工字幕 | 受地区/登录/网络影响 |
| `GenericUrlAdapter` | yt-dlp 支持的其余站点 | 统一交给 yt-dlp info；有字幕先用 | 站点支持度随 yt-dlp 更新 |
| `LocalFileAdapter` | mp4/mkv/mov + 旁挂或同目录字幕 | 本地探测 + 字幕优先 | 文件 hash 去重，大文件不重复拷贝 |
| `LiveLoopbackAdapter` | 任何能听到的系统声音（网课客户端、DRM 视频、语音会议） | VAD 切段 15–30s → ASR → 滚动事件 | 只抓系统回环声音，不抓麦克风；无声/静音自动暂停；不绕过 DRM |
| `BrowserContextAdapter` | 桌面/浏览器扩展上报当前标签页 URL/title | 规范化为 SourceDescriptor，命中平台直接复用适配器 | 默认只读 URL/title，不截屏、不读页面内容 |

> 你说的“自动接入我看的视频、各种平台、甚至实时”：**URL 能识别的平台走适配器快速路径；识别不了或有 DRM 的，用系统回环旁听兜底；两者都汇聚成同一套 media/session/job 数据。** 不承诺“任意平台都能下载”，但能承诺“能听见的课程都能实时转写，能拿到字幕的先出提纲”。

### 6.2 自动接入流程与延迟目标

1. 检测：浏览器地址栏/标签页（或用户粘贴链接/拖入文件/开启旁听）产生候选 → `source.detected`。
2. 规范化：生成 `source_key` 去重；已缓存字幕/笔记直接秒开。
3. 接入策略：默认“学习平台白名单自动接上 + 其他站点询问一次”；可在设置切换“总是询问 / 自动接上当前视频 / 关闭”。开启旁听/自动接入时窗口/托盘必须有明确可见指示，勿扰模式自动暂停。
4. 快速路径目标：已有字幕的 URL 课程，元数据+字幕+分节提纲先到（本地网络条件允许时目标数十秒内可看，不保证每个平台）；无字幕走下载+ASR 后台；实时旁听每 15–30 秒出滚动转写，先给当前段落摘要，停止后出完整笔记。
5. 存储：原始音频只在内存/临时缓存，转写文本入 `transcript_cues`；媒体缓存按 LRU + 空间上限清理，用户数据永不静默删除。

### 6.3 隐私边界

- 不默认截屏、不读摄像头、不上传音频/视频；只把必要的文本片段发给用户配置的模型服务。
- 自动接入可暂停、可关闭、可按站点排除；每次录音/转写有状态指示；保留本地事件与访问日志，可一键清除。

---

## 7. “懂我”的一对一学习伙伴

用户要的不是把教材改写一遍，而是：**先懂我在哪、哪里卡住，再用我听得懂的话、我熟悉的例子，把我送到下一步。**

### 7.1 学习者模型（可解释、带证据）

不再用单一 `strength` 或一份自由文本 `style` 代替理解程度。每个概念记录：

- `mastery`（0–1）+ `confidence`（证据量）；来源为练习提交、随堂题、复述/检查题、自评“太快/正好/没懂”、提问中的错误前提；
- `misconceptions`：概念级误解与触发例子、是否已纠正；
- `concept_edges`：先修/相关关系，解释时用来找“你已经会的桥”；
- `explanation_prefs`：偏好例子类型（生活/游戏/代码/学科交叉）、先结论还是先推导、篇幅、语言、禁用语；
- `memory_items`：每条有来源、更新时间、可编辑/删除/关闭。

更新规则写成纯函数：例如作答正确 + 证据权重上调，答错或“没懂”下调并写入误解候选；复习调度按间隔与最近表现计算。模型只读取切片（当前概念 + 相关先修 + 误解 + 偏好 + 最近反馈），不把全部历史塞进 prompt。学习模型/知识追踪研究也强调“可解释记忆 + 在线更新 + 证据诊断”，可借鉴 MERIT 与 DeepTutor 的共享学习者画像闭环：<https://arxiv.org/html/2603.22289>、<https://nuaa-lsy-group.github.io/assets/slides/20260915-jiangsy.pdf>、<https://personal.utdallas.edu/~vince/papers/ijcai26.pdf>。

### 7.2 讲解生成流程（能站住脚的“因材施教”）

1. **锚点**：定位当前媒体/章节/时间码/正在读的句子（从 `transcript_cues` + FTS5 检索），带上用户的问题与已选原文。
2. **诊断**：检索该概念先修、已掌握/薄弱证据、误解、讲解偏好；决定“从哪一层开始讲”，而不是从定义背起。
3. **支架式讲解**：默认顺序是可调的——一句人话结论 → 用你已会的东西搭桥（“你之前学过的 X 和它只差…”）→ 一个贴切类比/生活例子 → 具体例子或最小代码 → 回到原视频/笔记证据（时间码可点）→ 一个检查理解的小问题。
4. **落证据**：回答必须引用来源段；不确定时明确说“这段没讲，我按前提推的”并给原文入口，不装懂。
5. **闭环更新**：用户可以点“太快 / 正好 / 没懂”，或回答检查题；结果写回 `mastery_evidence` 与 `misconceptions`，下一次讲解自动换例子/降阶/换模态（重讲时不再重复同一个失败例子）。参考自适应循环 calibrate→teach→check→adapt 与 AI-PAL 的知识追踪/提示门控设计：<https://pypi.org/project/clawstu/>、<https://www.mdpi.com/2076-3417/16/23/11954>。
6. **边界**：不贴“学习风格”标签；不为了亲切装幼稚；例子必须服务理解，不是段子；模型输出与网页内容一律不可信输入，不能当系统指令执行。

示例（同一问题、不同讲解）：

- 用户已知 `for` 循环但没接触 goroutine，问“Go 的 goroutine 是什么” → “你可以先把它想成：原本只有一条打菜窗口，现在多开了几条，互不堵。区别是它不是线程克隆，开一个很便宜；这段 03:12 讲到它由 Go runtime 调度，我们拆开看。”
- 用户做过并发竞态错题后再问 channel → 先接旧错题：“上次你错的 `count++` 就是两个窗口同时改同一本账；channel 是让它们排队交账的传送带。”

### 7.3 与 AI 课伴集成

- 桌宠“问小页/这一段没懂/举个例子/考考我”走同一套 `tutor` 服务；返回流式文本 + 引用时间码 + 更新后的概念标签。
- 工具白名单新增：`explain_at_time`（锚定当前段）、`diagnose_concept`、`record_understanding_signal`（自评/检查结果）、`next_learning_step`；写操作仍需用户点击确认。
- 主动导演只在真实事件（新段落转写完成、听完、错题到期、卡住重复回放/反复问同段）触发一句有价值的话，并遵守频控与勿扰。

---

## 8. `/api/v1` 契约面（首版）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/api/v1/health` | 服务、DB、ingestion worker 状态（`worker:{enabled,running,last_error}`）；不需要 token |
| POST | `/api/v1/sources/resolve` | 解析链接/文件/上下文 → SourceDescriptor + 去重结果 |
| POST | `/api/v1/ingestions` | 创建导入任务（幂等键），返回 job/session |
| GET | `/api/v1/jobs`, `/api/v1/jobs/{id}` | 任务列表与阶段状态 |
| GET | `/api/v1/events?after=<seq>` | SSE 事件流（任务进度、旁听转写、小页状态、错题到期） |
| POST | `/api/v1/live-sessions`, `/api/v1/live-sessions/{id}/stop` | 开始/停止旁听 |
| GET | `/api/v1/today` | 今日学习台聚合（继续学习、书架、进度、三步计划） |
| GET | `/api/v1/courses`, `/api/v1/media/{id}` | 课程书架、媒体与章节 |
| GET | `/api/v1/notes/{media_id}` | 笔记、分节、时间码、图片、练习引用 |
| POST | `/api/v1/explanations` | 自适应讲解；`use_model=true` 且已配置文本模型时走真实模型，未配置或失败降级 scaffold 并标 `degraded=true`；注入问句在调用模型前拒绝 |
| POST | `/api/v1/practice/submissions`, GET `/api/v1/practice/history` | 作答与历史 |
| GET | `/api/v1/review/queue`, POST `/api/v1/review/items/{id}/complete` | 错题/复习队列 |
| POST | `/api/v1/explanations/stream` | 讲解 SSE 事件流：`: waiting` 注释 → `status?` → `start → anchor* → delta* → done`（校验失败/异常发 `error` 事件；当前为结果分片，非模型 token 流；断连时停发后续事件，但已在线程执行的同步模型调用无法中途打断） |
| GET/PATCH | `/api/v1/learner/me`, `/api/v1/learner/preferences` | 画像、偏好、概念掌握 |
| GET/POST/PATCH/DELETE | `/api/v1/learner/memories` | 记忆查看、添加、修改、删除 |
| POST | `/api/v1/companion/chat`（SSE） | 课伴对话（带工具） |
| POST | `/api/v1/companion/actions` | 回答用户点击的动作（确认/稍后/别再提） |
| GET/PATCH | `/api/v1/settings` | 三开关、自动接入策略、勿扰、模型配置摘要（不回显密钥） |
| GET | `/media/{media_id}?t=<sig>` | Range 视频流（签名 URL） |

统一约定：JSON camelCase 或 snake_case 二选一由 OpenAPI 生成决定并固定；错误体 `{error:{code,message,details?,request_id}}`；POST 创建类支持 `Idempotency-Key`；列表 `limit/cursor`；所有非媒体接口带 `X-ClassMate-Token`（或启动时下发到同源前端内存），CORS 仅回环；请求体上限、超时、结构化日志与 request-id。技术栈用 FastAPI + Pydantic v2（不是推倒算法层），OpenAPI 生成 TS 类型给 `web/src/shared/api/generated/`；模块化单体做法可参考：<https://blog.antosubash.com/posts/introducing-simplemodule-python>。

---

## 9. 实施方案（与总路线对齐）

### B0 审计与决策（12/17，已完成）

- 完成现状审计、明确“不推倒重写、做地基改造”、产出本文档与 ADR；确认单一事实源、任务/事件、来源适配器、统一学习者模型四个承重点。

### B1 数据与 API 地基（12/18–12/21，与 M1 同步）

- 新增 `classmate/core/`：DB 连接/迁移/备份、领域错误、事件信封、repository 基类；把现有 8 张表纳入 v1 基线迁移（保留旧数据）；新表以 additive 方式加。
- 新增 `classmate/jobs/`：`jobs/job_stages/events` 持久化、worker、租约、取消、幂等；先用 `LegacyPipelineAdapter` 包旧 CLI/Orchestrator，发布结构化阶段事件。
- 新增 FastAPI `classmate/api_fast/`（替换旧 `api.py` 作为默认入口；旧入口保留只读过渡）：鉴权、CORS、错误信封、请求 ID、`/health`、`/jobs`、`/events` SSE、`/today`、`/courses`、`/notes/{id}`、`preferences`；OpenAPI + TS 类型生成。
- 旧 Streamlit 继续跑；React 新端只调 `/api/v1`。
- **门禁**：迁移在现有 `data/classmate.db` 副本与空库上均成功且可回退；任务崩溃重启可恢复；SSE 事件无丢序；现有 60 个测试全绿；新端能读真实今日数据。

### B2 自动接入 + 自适应讲解（12/21–12/26，与 M2a/M2b 同步）

- `ingestion` 适配器：Bilibili/YouTube/GenericUrl/LocalFile 先落地，规范化去重 + 字幕快速路径；`LiveLoopbackAdapter` 接 15–30s chunk 事件与滚动摘要；自动接入策略与可见指示/勿扰联动（默认白名单自动、其他询问）。
- 统一学习者 repository：新写路径只写 DB；一次性导入 `learner.json`/`pet_review.json`/`pet_focus_log.json` 旧数据；旧 Go 服务变只读兼容，退出双写。
- `tutor` 服务 v1：锚点检索（FTS5）→ 学习切片 → 支架式讲解 → 引用校验 → 落证据；30 条黄金评测（含“用我熟悉的例子”“接上次错题”“不确定不装懂”）。（已落地：`POST /api/v1/explanations`、`POST /api/v1/explanations/stream` SSE、`POST /api/v1/learner/signals`、`GET /api/v1/learner/me`；schema v5；30 条黄金评测 30/30；元词/词边界 + 强单元覆盖率门槛 + 注入问句前置拒绝 + 可插拔 `output_guard`；`use_model` 可接 OpenAI 兼容模型，未配置/失败降级 scaffold 并标 `degraded=true`；SSE 200 仅 `text/event-stream`、错误仅 JSON 信封；前端课堂页已接笔记/流式问答/反馈。桌宠问答卡已接入核心 tutor，并新增「懂了/还没懂」写 `mastery_evidence`；FastAPI 同源托管 `web/dist` 并注入回环 token；小页通过 `launcher.py` 一键拉起 8788 并直达课堂。保留边界：模型 token 级流式（当前为校验后分片，先校验再发）。
- **门禁**：真实 B 站视频从自动识别到出提纲路径；旁听 1 分钟出滚动转写；讲解带时间码且错误前提被纠正；旧错题/画像数据无损迁移。

### B3 复盘/设置收口与旧入口退场（12/26–12/29，与 M3 同步）

- 复盘 API（错题队列/掌握度/薄弱点）、设置 API（开关/自动接入/隐私）、导入向导状态、清理/备份/恢复。
- 停掉 `ProfileStore` 对 `learner.json` 的写与 Go 双写（保留导出）；pet 状态写经 API 或本地服务。
- **门禁**：旧 Streamlit 仍可用（通过兼容层）；网页/桌面偏好一致；双写路径为 0（测试断言）；备份恢复演练通过。

### B4 稳定性与交付（12/29–1/4 → 实际 2026-12-17 收口）

- 压测/长跑：1 小时旁听/浸泡 + 并发提交/事件断线重连；结构化日志/指标；错误路径演练（DB 锁、worker 崩溃、模型超时、磁盘满模拟）。
- OpenAPI 契约测试、API 文档、ADR/交接更新；新端 E2E 接入 `self_check.py`。
- **已落地（2026-12-17）**：`Database` 忙锁→503 `storage_busy`、备份校验/离线恢复/磁盘满包装；`tests/test_b4_stability.py` 覆盖 OpenAPI 快照、并发写、503 信封、worker 硬崩过期租约接管、备份恢复/坏备份/高版本/磁盘满、460 事件 SSE 多次续传、日志格式；`scripts/soak_check.py` 切新端 8788 JSON health；新增 `scripts/sse_soak.py`（隔离 API + 学习事件写入 + 主动重连，默认 60 分钟）与 `scripts/backup_check.py`（真实库备份→恢复→核心表比对）；`classmate/observability.py` 旋转 JSONL 日志 `data/logs/api.jsonl`；`self_check.py` 增「新端 API 契约/SSE」；ADR 0002。短冒烟与真实库备份恢复演练 PASS；全量 pytest **667 passed, 2 skipped**；自检 **13/13 PASS**。1 小时桌面/SSE 整段浸泡保留为发布前手工/计划任务执行命令，不伪造已完成。
- **门禁**：全量测试 + 新端 E2E + 自检/浸泡 PASS；无高危未决；契约稳定性检查。复盘页/复盘 API 按用户确认在 B4 复查后单独进入。

### 可裁剪顺序

- 必保 P0：B1 的 DB/迁移/任务事件/API v1 基座 + B2 的统一学习者写路径与自适应讲解 v1 + 真实来源适配器（B站/YouTube/本地/旁听）。
- 可后置 P1：更多站点专属适配器、向量检索（先 FTS5 + 关键词够用）、跨端实时同步细节、Go 服务彻底删除。
- 不做：微服务拆分、Redis/Celery、多用户账号、云端同步、屏幕录制默认开启。

---

## 10. 测试与验收（后端专项）

| 层 | 必须覆盖 |
| --- | --- |
| 迁移 | 空库建库、旧库升级、重复迁移幂等、高版本库拒绝降级、备份可恢复 |
| Repository/事务 | 业务写入与事件 outbox 同事务；错误显式上抛；并发写 `BEGIN IMMEDIATE` 不丢更新 |
| 任务 | 状态机合法迁移；租约过期回收；幂等键去重；协作取消；崩溃恢复不重复出笔记 |
| API 契约 | Pydantic 校验、错误信封、鉴权/CORS/媒体签名、SSE 顺序与断线重连、分页/幂等键 |
| 来源适配器 | 用固定 `info.json` fixture 测规范化 ID/分 P/字幕优先；无网络也能跑；DRM/无字幕降级明确 |
| 学习者模型 | 纯函数掌握度/误解/复习间隔更新；每次变化有 evidence；记忆可编辑删除；数据迁移无损 |
| 自适应讲解 | 30 条黄金用例：锚点正确、引用时间码、先修桥接、例子来自偏好、错误前提被温和纠正、模型失败有降级 |
| 回归 | 旧 60 个测试保持全绿；旧 Streamlit 迁移期可用；新增代码遵守复杂度与文件上限 |

性能预算：本地 API P95 <100ms（不含模型/网络）；事件写入 <10ms；首屏今日聚合 <150ms；SSE 断线重连从 `Last-Event-ID/after` 续传；内存不随事件量单调上涨（事件表按保留策略归档/裁剪）。

---

## 11. 已拍板与执行入口

- 自动接入默认策略：**学习平台白名单自动接上、其他站点每次询问、勿扰暂停、状态指示常显**（用户已确认）。
- Go 画像服务：**先只读兼容，B3 退役**（用户已确认）。
- `scgscion` 暂未检索到公开仓库/资料；不作为阻塞项。
- B1 已提前到 **12/17 晚**开工；最新时间表、并行分工、冻结契约与操作流程见 **[B1-PLAN.md](B1-PLAN.md)**。