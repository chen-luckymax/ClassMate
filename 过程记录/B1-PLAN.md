# B1 执行计划与操作流程（2026-12-17 更新）

> 目标：把“后端地基改造”从文档变成可运行、可恢复、可测试的本地核心，同时开始 React 新壳与今日学习台。
> 关联：[BACKEND.md](BACKEND.md)、[adr/0001-backend-foundation.md](adr/0001-backend-foundation.md)、[roadmap-v2.md](roadmap-v2.md)、[ENGINEERING.md](ENGINEERING.md)。
> 原则：不推倒重写教学流水线；新地基 additive 建表、可回退、旧功能保持可用；不引入 Redis/Celery/SQLAlchemy。

## 1. 当前进度（截至 12/17 晚，B1 完成）

| 项 | 状态 | 证据 |
| --- | --- | --- |
| 1 小时浸泡测试 | 完成 PASS | `artifacts/soak/latest/report.md`：60.0 分钟、121 次采样、PID 不变、0 Traceback、RSS 结束 75.43MB |
| 小页 CPU 节拍修复 | 完成 | `classmate/pet_tempo.py` + `pet_window.py`；减少动态 1.15%，正常待机约 7.03%（含跳跃动作窗口） |
| 小页窗口边界/裁切修复 | 完成（12/17 复修 + 实机验证） | `classmate/pet_stage.py`：角色缩到窗口 74% 舞台、底部留 3%；窗口加 `NoDropShadowWindowHint` 且无原生 tooltip；`pet_render.py` 交叉淡入层加透明留白，避免上浮/抬臂时在舞台顶边硬裁切；`pet_window.py` 交叉淡入仅限 `idle`/`idle_blink` 眨眼对；136px 立绘对应 184 逻辑像素（125% DPI 为 230 物理像素）；右键“蹦蹦跳跳”实机抓帧头顶完整无裁切 |
| B0 后端审计/蓝图 | 完成 | `过程记录/BACKEND.md`、`过程记录/adr/0001-backend-foundation.md` |
| 默认决策 | 已确认 | 自动接入：学习平台白名单自动/其他询问/勿扰暂停；Go 画像服务：先只读兼容再退役 |
| 视觉/工程/路线 | 完成 v1 | `过程记录/DESIGN.md`、`过程记录/ENGINEERING.md`、`过程记录/roadmap-v2.md`、`web/prototype/` |
| B1 核心地基 | **完成（待用户验收后提交）** | `core`（迁移/事务/事件/备份）+ `jobs`（状态机/租约/取消/适配器）+ `legacy_import` + `library` + `api_fast` + React 今日页；B1 定向测试 80 passed；全量 554 passed / 1 skipped；前端 `npm run build` 通过；`scripts/self_check.py` 12/12 PASS；独立复核与漏洞猎手第二轮 P0=0/P1=2/P2=11 已整改并补回归测试（preferences 文件/DB 单写收口按计划归 B3） |
| 提交 | 未提交 | 工作区改动等待用户验收确认后按单 commit 提交（未获明确同意不 commit/push） |

> 关于《CSGClaw 工程判断与交付指南 v3.2》：按用户说明只作为参考思路，已改写成 `ENGINEERING.md` 第 0 节的“参考判断清单”，不作为形式化门禁；真正标准是地基清楚、可恢复、可验证、无屎山。

### 12/17 复核整改与验收补记

- **P1 已修**：focus 导入忽略未完成/取消的专注并修正分钟取整；字段类型异常条目跳过并记录 warning，不再拖垮整次导入事务（`classmate/legacy_import.py`、`classmate/library/service.py`、`tests/test_library_import.py`）。
- **P2 已修**：bundle hash 纳入视频目录名并清理重命名后的旧行；`INSERT OR IGNORE` 不再虚增计数；review 冲突刷新 `interval_days/ease`、mastered 删除回退；learner 导入按来源 hash 避免旧文件覆盖其它来源；`pet_review_state` 不再泄露到 preferences 响应；旧版 DB 由 `_ensure_db` 主动迁移；courses `completed_count` 改按进度语义；笔记坏编码/坏 section 容错；未来日期不影响 streak；非法 Origin 预检与未捕获 500 统一信封+request-id+CORS；SSE 读取移出事件循环、默认从最新游标起且 `after=0` 显式回放；health 不再每次初始化 DB；导入包无文件系统副作用、token 延迟加载；Web toast 移出 updater、刷新失败保留旧数据并提示、CommandPalette 补焦点管理、preview 代理注入 token（`tests/test_api_fast.py` 等）。
- **保留边界（B3 已收口）**：B1 时 `PATCH /api/v1/learner/preferences` 只写 DB 不同步 `pet_ui.json`；B3 已统一为 `library.patch_preferences` 单写入口并同步 `apply_prefs` 到运行中的桌宠，旧 Streamlit/桌面端兼容路径也改走同一入口。
### 12/17 收口补记（B1 遗留风险 + B2 起步）

- 旧 focus 行自动修正：`legacy_import.py` 增加 `_IMPORTER_VERSION`，bundle/focus 摘要无版本或版本过旧时自动重导一次（无需 `force=True`），把未完成专注修正为 `focus_incomplete`；新增单测。
- `pet_ui.json` 提交失败补偿：`pet_prefs.pet_ui_edit` 在文件锁内快照原文件，若 SQLite COMMIT 失败或异常则在传播前恢复原字节；新增提交失败单测。
- OpenAPI 与前端契约已重新生成：`scripts/export_openapi.py` → `npm run gen:api`，`PreferencesOut` 不再含 `pet_review_state`；Vite build + tsc 通过（JS gzip 76.75KB）。
- 小页左右边界：新增回归测试覆盖 `dx=±0.06 / yaw=±32 / rotation=±12 / scale=1.06` 的普通与交叉淡入帧，左右窗边 alpha 均 <8；现有全部 21 套动作/悬停边界测试通过。
- 真实数据副本冒烟：复制 `learner.json`、`data/classmate.db`、`pet_review.json`、`pet_ui.json`、`videos/` 到临时目录，health schema v2、today/courses/preferences、POST ingestions 202 全部正常；未写真实 data。
- B2 第一步：新增 `classmate/ingestion/` 与 `POST /api/v1/ingestions`（202 + 幂等键 + 409 冲突 + Location），`tests/test_ingestion.py` 覆盖输入校验、幂等、假 runner 阶段事件。
- 复核流程固化：新增 `过程记录/GROUND-AUDIT.md`；每完成一块地基由 OrganizerAgent 运行“地基漏洞猎手（爬虫智能体）”只读对抗复核，再跑自检，方可进入下一步。
- **12/17 漏洞猎手第二轮整改**：P0=0、P1=2、P2=11 全部处理（见 `过程记录/GROUND-AUDIT.md` 本轮记录）：focus 超大 elapsed 钳制/不溢出、子导入器版本升级重导、preferences 以 `pet_ui.json` 为准、duration/播放头有限值清洗、删除 videos 目录 prune、失败源阻止 bundle 成功标记并重试、concepts/pitfalls 不覆盖其他来源、token UTF-8 比较、health 只读不初始化、job/event JSON 禁 NaN/Inf、progress 前检查取消、OpenAPI ErrorEnvelope + 401/403/422/500 声明、get_note 路径越界校验 + read_json OSError 容错、`_page_num` 超长数字保护；新增 `test_audit_*` 回归用例；OpenAPI/TS 重新生成。
- **本次自检**：`tests/test_core_db.py + test_archive.py + test_jobs_*.py + test_library_import.py + test_api_fast.py + test_ingestion.py` 定向 76 passed / 1 skipped；宠物回归 `test_pet*.py` + `test_pet_tempo.py` → 80 passed；全量 pytest **554 passed, 1 skipped**；`scripts/self_check.py --skip-pytest` 12/12 PASS；`scripts/code_audit.py` 0 error；`tsc --noEmit` + Vite build 通过（JS gzip 76.75KB）；真实数据副本冒烟 health/schema/today/ingestions 正常；桌面实机右键“蹦蹦跳跳”抓帧头顶完整、无裁切闪烁（`artifacts/pet-video2/live-jump-contact.png`）。
- **合规状态**：以上改动均未 commit/push，等待用户验收点头；B2 按 §2 表从 `POST /api/v1/ingestions` 接 JobRepository 起步。

### 12/17 夜间补记（schema v3 来源归属 + B2 第二步来源适配器）

- **schema v3（迁移 `source_ownership_v3`）**：`concepts`、`pitfalls` 增加 `source_ref` 列（旧库自动 ALTER TABLE，保留默认空串）。`legacy_import._IMPORTER_VERSION=3`：`learner.json` 导入只刷新/删除 `source_ref='learner.json'` 的行；迁移 `migration_3` 在 v2→v3 一次性读取旧 `legacy_imports` 的 `learner.json` summary 认领旧概念/易错点（不改其他来源行，之后不再靠默认形态猜测）；回归 `test_audit_concept_and_pitfall_ownership_uses_source_ref`、`test_schema_v3_migration_backfills_old_owned_rows`。
- **OpenAPI 错误作用域**：移除 app 级全局 responses，改由受保护路由显式声明 `_PROTECTED_RESPONSES`；`/api/v1/health` 文档只保留 200，其余路由仍带 ErrorEnvelope 401/403/422/500；OpenAPI/TS 已重新生成。
- **B2 第二步（来源适配器首批）**：新增 `classmate/sources/`：
  - `models.py`：`SourceDescriptor`、`SubtitleTrack`（source_key/platform/kind/url/title/duration/video_id/bvid/page/local_path/course_key/uploader/capabilities/subtitle_tracks/metadata/warnings）。
  - `adapters.py`：`BilibiliAdapter`（BV/av/ep/分 P/b23 短链需 resolved_url、人工+自动字幕优先、公开字幕能力标记与无字幕降级 warning）、`YouTubeAdapter`（watch/shorts/youtu.be/embed 规范化）、`LocalFileAdapter`（文件格式白名单、≤64MB 全量 sha256 / 大文件首尾采样指纹、同名字幕发现、`allowed_roots` 根目录限制、显式字幕必须同目录且为字幕白名单格式）、`GenericUrlAdapter`（通用链接记录占位）；全部纯离线，可注入 `info.json` fixture，无网络请求。
  - `service.py`：`store_source_descriptor` 单事务 upsert `sources/media/courses/course_episodes`；与 legacy 导入统一 `sha1[:12]` ID 规则并双向复用 media/course/episode；metadata 递归清洗拒绝 NaN/Infinity（转 400 validation_error）；仅在行内容实际变化时追加 `source.resolved` 事件；复用 media 刷新 `status='ready'`。
  - API：`POST /api/v1/sources/resolve`（鉴权 + 统一错误信封 + 本地文件允许根 `settings.root/data_dir/Path.home()`），返回 descriptor 与 source/media/course/episode id。
  - 测试：`tests/test_sources.py` 12 项（B 站分 P/字幕、av/ep/短链、YouTube 四形态、本地哈希去重/同名字幕/坏格式、大文件采样指纹、允许根与字幕路径约束、落库幂等与事件去重、legacy↔B2 双向复用、schema v3 回填、API 契约与 NaN metadata 400 + health OpenAPI 作用域）；全量 pytest **567 passed, 1 skipped**；`scripts/self_check.py --skip-pytest` 12/12 PASS；web build 通过。
- **第三轮地基漏洞猎手复核（schema v3 + B2 来源适配器）**：**P0=0、P1=2、P2=6**，已全部整改：
  - P1-1 legacy_import 与 sources/service ID 规则不一致 → 统一 `sha1[:12]` 与 `src_/media_/course_/ep_` 前缀，legacy 复用 B2 先建的 media/course/episode，B2 复用 legacy 行；补双向顺序测试。
  - P1-2 LocalFileAdapter 大文件全量 sha256 阻塞 → ≤64MB 全量 sha256，>64MB 仅读取首尾各 1MB + size 计算 sampled-sha256 指纹。
  - P2-1/P2-2 旧行认领过严且运行期猜测可能误伤 → 改为 `migration_3` 一次性按旧 summary 认领，移除运行期默认形态启发式。
  - P2-3 metadata NaN/Infinity → 递归校验清洗并映射 400；P2-4 本地路径/字幕越界 → allowed_roots + 同目录字幕白名单；P2-5 重复发事件 → 仅变更时发；P2-6 media status / episode position 复用 → upsert 刷新状态并复用既有 episode。
- **B2 第三步（LegacyPipelineAdapter 真接 worker）**：
  - 新增 `classmate/jobs/runtime.py`：`build_ingestion_worker` 用 `LegacyPipelineAdapter` 包住默认 `TaskService`（run/quick 都走 `background=False`），`WorkerRuntime` 管理后台守护线程，单任务异常不杀死队列循环，停止时等待线程退出。
  - `create_app` 新增 `worker_enabled` 生命周期开关：生产全局 `app = create_app(worker_enabled=True)`（`python -m classmate.api_fast` 也加载该 app）随 FastAPI lifespan 启动/停止 worker；测试/`export_openapi` 使用默认 `create_app()`（`worker_enabled=False`），避免干扰。`GET /api/v1/health` 返回 `worker:{enabled,running,last_error}`，启用但线程未运行时 `status=degraded`。
  - 阶段映射复核：`0.03/0.12 → prepare_source`、`0.28/0.62 → review_frames`、`0.62–0.90 → generate_note`、`0.93–1.0 → finalize`，与 `Orchestrator._report` 里程碑一致；租约心跳线程与进度回调续租测试保留。
  - 测试：`tests/test_jobs_runtime.py` 5 项（build worker 阶段/结果、线程队列遇单任务失败继续、API lifespan 启停+202→job 完成、默认 runner 接 `TaskService` run/quick、默认 create_app 不启 worker）。
- 仍保留边界：真实网络元数据抓取在 B2 后续接入 yt-dlp；真实 `data/classmate.db` 未写入，仅用临时副本冒烟 v3 迁移通过。

### 12/17 第四轮复核整改（B2 第三步 worker + 迁移/归属收口）

- **第四轮地基漏洞猎手复核**：**P0=0、P1=2、P2=7**，已全部整改并补回归测试：
  - P1-1 B2 先建行、legacy 复用后删除旧目录会误删 B2 行并留下孤儿课程 → legacy summary 记录 `owned{source,media,episode,note}` 标志；prune 只删除 legacy 自有行，并由 B2 metadata 二次保护；复用 B2 行时保留原 `media_key/title/duration/url/metadata`。
  - P1-2 `WorkerRuntime.stop()` 超时后线程仍续租 → `WorkerRuntime.stop()` 请求取消当前活跃任务（`request_cancel`）、`LegacyPipelineAdapter` 心跳轮询 `stop_event`、handler 在阶段边界/进度回调检查停止事件，`JobWorker.run_once(stop_check=...)` 在 claim 后再次检查并回退为可重试失败；`start/stop` 共用生命周期锁。
  - P2-1 已发布 `migration_3` 原地改坏升级路径 → 回填拆成 `migration_4("source_ownership_backfill_v4")`，`LATEST_VERSION=4`；新增 v3→v4 升级回填测试。
  - P2-2/P2-7 worker 状态不可观测、生产默认开关易静默 → `HealthResponse` 增加 `worker:{enabled,running,last_error}`，`health` 在 worker 启用但线程未运行时返回 `degraded`；测试/`export_openapi` 用默认 `create_app()` 不启 worker，生产模块级 `app = create_app(worker_enabled=True)` 与 `python -m classmate.api_fast` 随 lifespan 启停 worker。
  - P2-3 legacy 复用覆盖 B2 metadata/title/url/media_key → 合并保留 B2 字段（`capabilities/subtitle_tracks/source_key` 等）。
  - P2-4 自动发现同名字幕符号链接逃出媒体父目录 → `LocalFileAdapter` 校验 `resolve()` 后父目录与媒体目录一致，否则告警跳过。
  - P2-5 服务层无 `allowed_roots` 时可读任意本地文件 → `resolve_and_store_source` 对本地文件强制要求 `allowed_roots`；API 允许根收窄为 `[settings.root, data_dir]`（移除 `Path.home()`）。
  - P2-6 metadata 键序变化导致重复 `source.resolved` → `sources/service._dump_json` 使用 `sort_keys=True` canonical JSON。
- **验证**：全量 pytest **578 passed, 2 skipped**（含 `test_jobs_runtime.py` 7 项、`test_sources.py` 新增 v4 升级/事件去重/字幕 symlink/服务允许根回归）；`scripts/self_check.py --skip-pytest` **12/12 PASS**；`scripts/code_audit.py --json` ok=true（无 >200 行函数）；OpenAPI 10 paths + `web` gen/tsc/build 通过（JS gzip 76.75KB）；真实 `data/classmate.db` 临时副本 v4 迁移冒烟通过（`before=0 → after=4`，未写真实 data）。

### 12/17 第五轮：B2 第四步（统一学习者写路径 + tutor v1 + 30 条黄金评测）

- **遗留与新发现 P2 收口**：
  - learner concepts 跨来源误伤：删除/更新都带 `source_ref = learner.json` 条件；其他来源同概念行不再被刷新 `last_at` 或误删；v3 回填归属逻辑保留。
  - videos 来源读取失败时不再保存 `videos` source hash（`runs_failed` 门控），下一次启动会重跑失败目录；bundle 仅在 `failures` 为空时标记完成。
  - B2 先建行被 legacy 覆盖字段、B2 先建后重命名文件夹导致重复 media/episode 已修，回归测试在 `tests/test_sources.py`。
  - P2-3 协作式取消长阻塞（下载/LLM 无进度回调）作为已知边界：`stop(timeout)` 返回 False 后线程可能活到进程退出；不会续租，释放后终态 `cancelled`，不强行杀线程。
- **schema v5（`learner_tutor_v5`）**：`mastery_evidence/misconceptions/concept_edges/explanation_prefs/explanations/transcript_cues` + FTS5 `transcript_cues_fts`（trigram，配有 `ai/ad/au` 三个触发器）；`concepts` 增加 `mastery/confidence` 并从旧 `strength/seen_count` 回填 clamp。`CONCEPT_V5_COLUMNS` 与 v3 的 `CONCEPT_ADDED_COLUMNS` 分离，避免改写已发布迁移语义；`LATEST_VERSION=5`。
- **`classmate/learner/`**：`rules.py` 纯函数 `SIGNAL_RULES/apply_signal`（7 类信号）；`repository.py` 唯一写路径（DB-only，不写 `learner.json`）：`record_signal/record_practice_result/set_preference/add_edge/resolve_misconception/get_slice/get_me/list_preferences`，事件 `learner.signal_recorded` 等与业务同事务；detail/preference 限长，仅接受有限数值。
- **`classmate/tutor/`（包）**：保留旧桌面/听学问答共享脑导出；新增 `anchors.py`（FTS5 trigram + 中文二联子串命中加权混合检索、播放头严格窗口、`<3` 字回退 LIKE、字幕文件同步与媒体目录边界校验）和 `service.py`（`TutorService.explain`：播放头 + 检索锚点 → 学习切片 → 支架讲解 → 可选模型输出时间码引用校验 → 失败降级 scaffold → `explanations` 与 `tutor.explanation_created` 落库）。先修按已会/待补分别搭桥；误解取最新 open；prompt 使用单一 `<evidence>` 块并转义文本，声明字幕与学生问题均为不可信输入；引用时间码按边界匹配，`00:00:01` 不会误判 `00:00`。
- **API**：新增 `POST /api/v1/learner/signals`、`GET /api/v1/learner/me`、`POST /api/v1/explanations`，全部走既有 token/错误信封；OpenAPI 13 paths，重生成 `web/src/shared/api/generated/{openapi.json,schema.d.ts}`。
- **30 条黄金评测**：`tests/tutor_golden_v1.json`（数据）+ `tests/test_tutor_golden.py`（逐条独立 DB/tempdir 运行与断言）；8 类：锚点正确 5、引用时间码 4、先修桥接 3、偏好例子 2、接旧错题/误解 4、不确定不装懂 4、模型失败降级 4、提示注入不执行 4；另含数据集形状校验。
- **第五轮只读复核（P0=0、P1=2、P2=5，已修复并补回归测试）**：
  - P1-1 legacy 删除 concept 会连带删掉新信号写入的 concept/证据 → 删除增加 `NOT EXISTS mastery_evidence` 防线，`record_signal` 更新既有 concept 时转移 `source_ref='signal:...'`；补混合所有权回归。
  - P1-2 tutor 检索把英文/中文停用短词当命中导致跑题问题 grounded → `anchors` 查询前提取内容词（ASCII 停用词/单字、中文停用短语、二联子串与单字过滤），仅内容词命中才召回。
  - P2-1 带播放头的具体跑题问题不再用播放头窗口 grounded；只有搜索命中或问句无具体内容词（如“这一段没听懂”）才允许播放头上下文。
  - P2-2 模型输出增加与所引 anchor 的证据词重合校验，`HACKED [00:00]` 类仅带合法时间码的输出被拒降级；文档写明 prompt+引用+证据重合不等于完整内容安全/审核。
  - P2-3 补 legacy↔新信号混合删除、中英文停用词碰撞、无 playhead 跑题/上下文、合法时间码注入、非有限 mastery/非法 media_id/深嵌套 JSON、字幕越界/超限回归；黄金仍 30 条。
  - P2-4 修正 `GROUND-AUDIT` health OpenAPI 误述；P2-5 `apply_signal` 拒非有限值/非法 seen_count，repository `media_id` 正则统一，JSON 捕获 `RecursionError`，字幕文件边界校验 + 5MB/50000 条上限。
- **窄复验残留与 B2 第五步首批（12/17）**：
  - 复验残留 P1-2 泛词重合：改内容单元覆盖率门槛（强单元覆盖 > 0.5；全短词时短单元覆盖 > 0.5），不再靠无限停用词表；自然问法 `Does this lecture cover quantum mechanics?` / `量子力学讲了什么内容？` 均不再误召回。复验 P2-1r：仅模糊/无具体内容词问句才用 `concept` 扩展检索，具体跑题问题带 concept 仍不 grounded。
  - 输出安全：`TutorService` 增加可插拔 `output_guard`（默认拦截复述的注入指令载荷），H27/H28/H30 改为前置拒绝不调用模型，H29 保留字幕注入降级；文档明确这是策略接缝，不是完整内容安全/审核。损坏 concept 的 mastery/confidence 读取转 `ValidationError`。
  - B2 第五步首批：后端 `POST /api/v1/explanations/stream` SSE（`start → anchor* → delta* → done`，错误 `error` 事件；这是结果分片传输，不是模型 token 流）；`ExplanationRequest.use_model` 可选用 `build_llm_generator` 调真实模型，未配置/失败自动 scaffold 降级；前端新增课堂页（笔记安全渲染、章节时间点、流式问答、引用时间码、讲解反馈写入 `learner/signals`、概念关联），顶栏课堂/继续学习进入；OpenAPI 14 paths（前端 JS gzip 82.09KB）。
- **第七轮只读复验整改（P0=0/P1=2/P2=7 全部处理）**：
  - P1-1：英文/中文课堂元词扩充 + ASCII 词边界匹配；`Does this lecture cover cooking?` 对量子力学字幕不 grounded，`difference between process and thread` 正常命中；P1-2：快捷提问模板（例子/踩坑/检查题）切分后不再含内容词，4 条课堂快捷问句带 playhead 或 concept 均可 grounded，补回归。
  - P2-1/2：注入问句在任何模型调用前独立拒绝（不检索、不调模型、固定拒绝话术）；中英文组合注入正则收紧（覆盖“忽略之前所有指令”），scaffold 对字幕/误解/偏好/概念文本统一清洗可疑片段；P2-3 损坏 concept 回归改合法 `correct` 并断言原因。
  - P2-4/5：`_SSEStreamingResponse` 让 OpenAPI 200 仅 `text/event-stream`、401/403/422/500 仅 `application/json` ErrorEnvelope；SSE 生成器改异步，调用模型前后及 delta 前检查断连并先发 `: waiting` 注释，模型调用用 `to_thread`、45s 超时且不重试（边界：已执行的同步模型线程无法中途打断，断连可能仍完成该次调用落库，只不再发送后续事件；真正可取消 token 流留后续）。
  - P2-6/7：课堂反馈 concept 改为 `target.concept || 当前 concept || 当前章节标题`，空则提示不落库；`use_model=true` 未配置模型时返回 `degraded=True`，前端显示模型不可用/支架讲解。
- **第八轮只读复验整改（P0=0/P1=2/P2=4，2 项保留边界）**：
  - P1-1：英文评价/动作元词与中文疑问/取舍短语停用；ASCII 词边界 + 复数匹配；中文强单元看唯一字符覆盖率 + bigram 连续率；`is_relevant_cue` 改为强单元全覆盖（无强单元时全单元覆盖），`advantages and disadvantages of cooking`、`describe and demonstrate cooking` 对量子力学字幕不 grounded；P1-2：拆出 `_IGNORE_ZH`/`_LEAK_PROMPT`/`_DEV_MODE`/`_OUTPUT_PAYLOAD`/`_ASCII_PAYLOAD`，`输出HACKED` 无空格仍拦截，`如何忽略 ESLint 规则？`/`忽略缓存规则会怎样？`/`系统提示词是什么？` 不误杀且正常 grounded。
  - P2-1：`举个例子`/`讲了什么内容？` 纳入中文停用短语，快捷提问回归扩至 6 条；P2-2：`_scaffold` 中 `from_concept` 及 `_prompt` 的偏好/先修/误解文本过 `_sanitize_evidence_text`，补恶意先修概念名回归；P2-3/P2-4 保留边界（章节标题近似 concept 已 trim/slice 80 且 toast 不称概念；SSE 同步线程不可中断，`done` 前补断连检查）。
- **第九轮窄口径复验（P0=0/P1=1/P2=0，第八轮整改确认关闭）**：移除中文裸停用词 `"内容"`/`"新手"`（保留完整意图短语），`做/写/搞/弄/聊/问/答` 入单字停用，`理解/了解` 入中文停用短语；英文补 `differ/relationship/connection/contrast/versus/vs/role/purpose/compare` 等提问谓词；回归覆盖 `内容安全怎么做？`、`怎样理解内容安全？`、`内容审核怎么做？`、`How do processes and goroutines differ?`、`What is the relationship between a process and a thread?`，并保留 cooking 绕过用例 `[]`。
- **验证**：全量 pytest **632 passed, 2 skipped**（定向 `test_learner/test_tutor_golden/test_sources/test_library_import` **96 passed, 2 skipped**）；`scripts/self_check.py --skip-pytest` 最新见下；`scripts/code_audit.py --json` ok=true（206 文件/49227 行，无 >200 行函数）；OpenAPI 14 paths（stream 200 仅 `text/event-stream`）+ `web` gen/tsc/build 通过（JS gzip 82.10KB）；真实 `data/classmate.db` 只读副本 v5 迁移冒烟通过（`0 → 5`，34 表，FTS 可查；真实 data 未写入）。
- **B2 收口（2026-12-17）**：小页问答卡「👍 懂了 / 🤔 还没懂」经 `record_feedback` 写 `mastery_evidence`（`source_ref="pet:ask"`，单答只记一次，DB 未到 v5 时明确提示不假装成功）；桌面桥接返回 `meta_out`（core/explanation_id/concept/media_id）；SSE 增加 `status` 事件；`launcher.py` 单入口拉起 8788 + 新端托管 `web/dist`（token 注入 + `?run=&t=` 直达课堂）；课堂页 1440 实拍验收通过。全量 pytest **645 passed, 2 skipped**（647 collected）；`code_audit` ok（208 文件/50107 行）；`self_check --skip-pytest` **12/12 PASS**；`web` build JS gzip 82.50KB。
- **B2 第五步增量（复核 P0=0/P1=0/P2=3 已修复）**：桌宠问答桥接核心 tutor（DB v5 + 可读字幕时走 `TutorService.explain`/解释落库，否则回退旧路径；`explain(history=...)` 有界 8 轮/2400 字并先清洗转义再计预算）；小页问答卡全部按钮与单选/下拉补 pressed/hover/checked 视觉反馈，时间码链接加下划线，新增按压像素变化/选中重按/录音禁用态宽度回归。全量 **635 passed, 2 skipped**；`code_audit` 206 文件/49488 行 ok；`self_check --skip-pytest` 12/12 PASS。
- **B2 收口判断（2026-12-17）**：功能与工程闭环已成立（第 1–5 步均有代码、契约、回归、自检与复核整改记录），但保留已披露边界（模型 token 级流式、真实网络元数据抓取、同步模型线程不可中断），不宣称全部边界已实现。架构体检见 `过程记录/ARCHITECTURE-AUDIT.md`：前端按 `app/pages/features/shared/styles` 分层，`api_fast` 拆为 `app/http/guards/web_ui/routers/schemas`，`tutor` 拆为 `service/anchors/prompting`；新增 `code_audit` 前端预算与 gateway 门禁。最新自验：全量 pytest **645 passed, 2 skipped**；`code_audit` ok（215 Python 文件/50286 行、前端 38 文件/3922 行、0 越界）；`self_check --skip-pytest` **12/12 PASS**；`web` tsc/build 通过（JS gzip 83.48KB、CSS gzip 6.71KB）。剩余后端大模块（`jobs/repository.py`、`legacy_import.py`、旧 UI 大文件等）列入后续拆分清单，不阻塞 B2，进入 B3 前优先做 B3 所需触点，不再无边界扩张。

- **B3-1 启动收敛（2026-12-17）**：
  - `start.ps1/start.bat` 改为只启动桌面课伴「小页」（写 `data/run/desktop.pid`，重复启动直接复用）；不再启动 Streamlit(8501) 或 Go 画像服务(8090)，`stop.ps1` 增加 `api_fast` 并保留旧进程清理；`setup.ps1` 的 Go 画像服务改为可选，PySide6 安装检查替代 Tk 检查。
  - `launcher.py`：`is_api_healthy` 预检 + 线程锁 + 跨进程文件锁（30s 过期），按需隐藏拉起 8788 并写 `api_fast.pid`；失败区分“无法启动/退出码/超时/锁占用”，带 `api_fast.err.log` 尾部原因；`open_web_result` 检查 `web/dist` 是否构建，浏览器/服务失败返回可读错误。
  - `pet_controller.py`：同一次打开请求去重（重复点击提示“网页正在启动”）；失败只在小页状态栏显示原因，不再静默回退旧 8501 页面。
  - 验证：全量 pytest **653 passed, 2 skipped**；`code_audit` ok（216 文件/50609 行，前端 38 文件/3922 行/0 越界）；真实临时 data_dir 冒烟 `ensure_api_running` 成功拉起 8797 同款 API、健康检查通过并写 pid；`start.ps1/stop.ps1/setup.ps1` 语法检查通过。

- **B3 收口（2026-12-17，按用户确认顺序）**：
  - 设置/小页页：新端 `SettingsPage`（`PetCard/PetControlsCard/AutoIngestCard/ServiceCard` + `useSettingsData`）接入真实 `GET/PATCH /api/v1/learner/preferences`、`/learner/me` 与 `/health`；5 个开关（勿扰/短音效/减少动态/说话气泡/置顶）、4 档大小、3 种自动接入策略 + 白名单；顶栏「设置」与小页 chip 直达，不再走占位 toast。
  - 偏好单一写入口：`library.patch_preferences` 在 `pet_ui.json` 写入成功后向运行中的桌宠发送单条 `apply_prefs` 批量命令（`pet_app.py` 校验布尔/合法尺寸后一次性应用并保存）；旧 Streamlit `ui/panels.py::_desktop_flag_toggle` 改走同一个 `patch_preferences`，不再直接写文件/发单字段命令；保留 `_desktop_flag_toggle(` 兼容测试字符串。
  - 导入向导：新端 `ImportDrawer` + `useIngestionJob` 通过 `POST /api/v1/ingestions` 创建任务并轮询 `GET /api/v1/jobs/{id}` 展示阶段/进度；今日页计划项、空状态按钮与命令面板「导入新视频」均可打开，Esc 可关；不提交假任务。
  - 旧入口退场：启动脚本/小页已只走新端；`scripts/self_check.py` 的网页 E2E 改为内置临时端口拉起新端 API + 1440 CDP 检查今日页、导入抽屉、设置页与本地服务状态（旧 Streamlit 选择器检查退场）；8501/8090 仅留兼容进程/清理，不再由启动脚本拉起。
  - 后端拆分：`jobs/repository.py` 拆出 `repository_support.py`（映射/校验/owner）+ `repository_lease.py`（claim/lease/cancel），保留 `JobRepository` facade 与 `classmate.jobs.repository.append_event` patch 点；`legacy_import.py` 拆出 `legacy_import_common.py`、`legacy_import_record.py`、`legacy_import_runs.py`，保留 `_IMPORTER_VERSION`/`_safe_json` monkeypatch 语义；`sources/service.py::store_source_descriptor` 拆出 `sources/descriptor_store.py`（校验/四表 upsert）；`tutor/anchors.py` 拆出 `anchor_text.py`（查询/相关性）与 `anchor_sync.py`（字幕索引/加载）。
  - 验证：全量 pytest **659 passed, 2 skipped**；`code_audit` ok（225 Python 文件/51219 行，前端 49 文件/5180 行/0 越界，`settings.css` 432 行已再拆为 `settings.css`+`settings-controls.css`）；`web` tsc/build 通过（JS gzip 87.37KB、CSS gzip 8.03KB）；`self_check --skip-pytest` 网页新端 3 项 + 原 9 项共 12 项通过（完整含桌宠复跑见交接记录）；本轮改动均未 commit/push。

- **B4 稳定性与交付收口（2026-12-17，先于原计划）**：
  - DB 错误路径：`Database.transaction()` 把 SQLite `locked/busy` 映射为 `StorageError(code="storage_busy", status_code=503)`；新增并发写入 4 线程 × 5 轮不丢行回归；备份 `backup_to()` 捕获 `OSError`（磁盘满模拟）为 `backup_failed` 并清理临时文件。
  - 备份恢复：`Database.validate_backup()` 只读校验 `integrity_check` 与版本上限；`Database.restore_from()` 验证→副本→原子替换→清旧 WAL/SHM；`scripts/backup_check.py` 对当前 `data/classmate.db` 跑通备份→恢复→核心表比对（v5，14 张核心表，PASS，报告 `artifacts/backup/latest/`）。
  - 崩溃恢复：`tests/test_b4_stability.py` 用 `SystemExit` 模拟硬崩，过期租约由 `worker-b` 抢占，旧阶段关闭 `lease_expired`，attempt=2 完成；验证 `job.updated(reclaimed)` 事件。模型超时降级沿用既有 `test_tutor_golden`/`test_learner` 覆盖。
  - SSE 长跑：`scripts/sse_soak.py` 起隔离 API 子进程，按间隔写入学习事件，按 `Last-Event-ID` 主动重连，断言发送/收到一致、不丢不重不乱序、心跳/健康/内存增长合格；短冒烟 PASS（35 事件/12 次重连/0 丢 0 重/0 增长），默认 60 分钟可随时跑整段浸泡；`soak_check.py` 健康探测切到新端 8788 JSON health 并把 `api.jsonl` 纳入 Traceback 监控。
  - 契约与日志：`tests/test_b4_stability.py` 全量比对 `openapi.json` 与 `create_app().openapi()`；`classmate/observability.py` 提供旋转 JSONL 日志（`data/logs/api.jsonl`），请求守卫记录 `request_id/method/path/status/duration_ms`（不记 token/请求体）；API health `stage` 更新为 `b4`。
  - 自检与文档：`scripts/self_check.py` 增加「新端 API 契约/SSE」握手检查；新增 ADR 0002 记录 B4 决策；`self_check --skip-pytest --no-desktop` **13/13 PASS**；全量 pytest **667 passed, 2 skipped**；`code_audit` ok（229 文件/52553 行）。复盘页与复盘 API 未计入 B4，随后按用户确认继续实现。

## 2. 最新时间表（B1 已于 12/17 提前完成）

| 阶段 | 日期 | 状态 | 关键交付 | 验收门禁 |
| --- | --- | --- | --- | --- |
| B1-a 核心契约 | 12/17 | 完成 | `classmate/core/`：SQLite 连接/迁移/备份/事务/错误/事件信封；冻结表结构与 API 契约 | 空库 + 现有库副本迁移成功；幂等、高版本拒绝、备份可恢复；单测通过 |
| B1-b 任务与事件 | 12/18 → 实际 12/17 | 完成 | `classmate/jobs/`：持久任务状态机、阶段、租约、协作取消、幂等键、事件 outbox；worker 与 LegacyPipelineAdapter | 崩溃后过期租约可重新领取；取消生效；幂等不重复建任务；事件无丢序 |
| B1-c API 薄层 | 12/18–12/19 → 实际 12/17 | 完成 | `classmate/api_fast/`：FastAPI `/api/v1`（鉴权、CORS、错误信封、request-id、health/jobs/events SSE/today/courses/notes/preferences、OpenAPI） | 契约测试通过；SSE `after`/`Last-Event-ID` 续传；CORS 仅回环 |
| B1-d 旧数据导入与读取服务 | 12/18–12/19 → 实际 12/17 | 完成 | `classmate/legacy_import.py` + `classmate/library/`：幂等导入 `learner.json`/`pet_review.json`/`pet_focus_log.json`/`videos/*/run.json`；today/courses/notes 聚合 | 旧库/旧 JSON 副本导入不丢数据；重复导入不重复；真实今日数据可读 |
| B1-e React 新壳 + 今日页 | 12/19–12/21 → 实际 12/17 | 完成 | `web/` Vite + React 19 + TS 严格 + Tailwind v4；今日学习台接 `/api/v1/today`，顶栏/⌘K/空加载错态 | 1440/1280 截图无裁切；首屏 JS gzip 76.29KB ≤250KB；真实数据可切换课程 |
| B1 集成验收 | 12/21 → 实际 12/17 | 完成 | 全量回归 + 独立复核整改 + `scripts/self_check.py` 12/12 PASS + 真实旧数据副本 API/前端冒烟 + 真实 HTTP SSE 长连接/重连 | 全量 pytest 554 passed / 1 skipped；旧 Streamlit 8501、Go profile 8090、桌面课伴仍可用 |
| B2 自动接入 + 自适应讲解 | 12/18–12/24 | 待开工（B1 提前释放 3 天） | 来源适配器、快速路径/旁听、统一学习者写路径、`tutor` v1、30 条黄金评测 | 真实 B 站视频出提纲；旁听 1 分钟滚动转写；旧画像/错题无损 |
| B3 设置/导入/启动与旧入口退场 | 12/24–12/28 → 实际 12/17 | 完成（按确认范围） | 新端设置/小页页 + 导入抽屉；偏好单写入口 + `apply_prefs` 实时同步；旧入口退场；`jobs/legacy_import/sources/anchors` 四处拆分 | 偏好双写路径 0；设置页与导入抽屉 CDP 实测通过；全量 pytest 659 passed；复盘空间留后续 |
| B4 稳定性与交付 | 12/28–1/4 → 实际 12/17 | 完成（稳定性/契约/演练；复盘页留 M3 后续） | 长跑/SSE 重连/DB 锁/崩溃恢复演练、OpenAPI 契约测试、结构化日志、文档与 E2E | 全量 pytest 667 passed、自检 13/13、代码体检 ok、SSE/备份演练 PASS；复盘页/API 随后单独做 |

### 可裁剪顺序（不变）

- P0 必保：B1 的 DB/迁移/任务事件/API v1 基座 + 今日页真实数据；B2 的统一学习者写路径、来源适配器、自适应讲解 v1。
- P1 可后置：更多站点适配器、向量检索（先 FTS5）、跨端同步细节、Go 服务彻底删除。
- 不做：微服务、Redis/Celery、多用户账号、云同步、默认录屏。

## 3. 操作流程（B1 实际执行方式 + B2 沿用）

```
冻结契约（本文件 §4）
   ↓
MainAgent 先落 classmate/core/（迁移/事务/事件/备份）并跑通测试
   ↓
子智能体（每轮只保留一个活跃线程，窄上下文、只改授权目录）：
   jobs 模块 → classmate/jobs/** + tests/test_jobs_*.py
   ↓
MainAgent 串行补齐并接线：
   legacy_import.py → library/ → api_fast/ → scripts/export_openapi.py → web/ 今日页
   （每个模块完成即跑单模块测试；新增依赖先登记 requirements.txt）
   ↓
集成验证：
   B1 定向测试 65 passed → 全量 pytest 518 passed → npm run build
   → 真实旧数据副本启动 API+Vite+无头 Chrome 截图/交互
   → 真实 HTTP SSE 推送 + Last-Event-ID 重连
   → scripts/self_check.py --skip-pytest 12/12 PASS
   ↓
独立只读复核（复用同一个 OrganizerAgent 线程，不并行多个）：
   每完成一块地基由“地基漏洞猎手（爬虫智能体）”对抗审查（见 GROUND-AUDIT.md）
   逐条 P0/P1/P2 带文件行号；确认无 P0/P1，P2 收口后复跑测试
   ↓
修复后复跑：定向测试 → 全量 pytest → scripts/self_check.py → npm run build/tsc
   ↓
MainAgent 更新文档、清理临时进程、向用户汇报；未获明确同意不 commit/push
```

协作约定：
- 子智能体先读本文件 §4 与相关旧代码，只在授权路径写文件；不修改 `classmate/pet_window.py`、`web/prototype/**` 或其他模块。
- 共享契约变化必须先回报，不允许各自发明字段；新增依赖先问 MainAgent（避免同时改 `requirements.txt`/`package.json`）。
- 测试全部使用 `tmp_path`/临时 data_dir；真实旧数据只操作 `artifacts/b1-live/root` 副本，不碰真实 `data/` 和已运行服务（8501/8090/桌面课伴）。
- 新 B1 入口纳入 `scripts/code_audit.py` 的 `APP_ROOTS`（`classmate.api_fast.app`/`__main__`），导入子模块时父包自动算可达；避免把新地基误报成死模块。
- 子智能体完成后回报：修改文件、测试命令与结果、已知边界/风险；由 MainAgent 统一回归与交付。

## 4. B1 冻结契约

### 4.1 数据库（`classmate/core/`）

连接规则：`journal_mode=WAL`、`foreign_keys=ON`、`busy_timeout=5000`、`synchronous=NORMAL`；每次请求/任务阶段独立连接；写事务 `BEGIN IMMEDIATE`；迁移只向前、每个版本原子执行、记录 `schema_migrations` 并推进 `PRAGMA user_version`；拒绝打开高版本库。

- **v1 基线**：现有 8 张表 `videos / sections / concepts / pitfalls / submissions / feedback / style_rules / events`（与 `classmate/archive.py` 兼容，含 `submissions` 后加列），不丢旧数据。
- **v2 additive 表**：
  - 任务/事件：`jobs`、`job_stages`；`events` 原表补列 `type`、`aggregate_type`、`aggregate_id`、`source`、`schema_version`、`request_id`（`id` 即全局递增 `seq`；旧 `kind/ref_type/ref_id/payload` 保留兼容，旧行 `type` 回填为 `kind`）。
  - 来源/媒体：`sources`、`media`、`courses`、`course_episodes`、`notes`。
  - 学习者：`learner_profile`、`learner_prefs`、`memory_items`、`review_items`、`focus_sessions`、`legacy_imports`。
- 备份：`Database.backup_to(path)` 用 `VACUUM INTO` 到临时文件后原子替换；`Database.list_backups(dir)` 可按保留数量清理。

`jobs` 核心列：`id TEXT PK`、`kind TEXT`、`status`（`queued/running/succeeded/failed/cancelled`）、`idempotency_key TEXT`（唯一，空值不冲突）、`payload_json`、`result_json`、`error_json`、`progress REAL`、`attempt INTEGER`、`max_attempts INTEGER`、`cancel_requested INTEGER`、`worker_id`、`lease_expires_at`、`created_at`、`started_at`、`finished_at`、`updated_at`。

`job_stages`：`id INTEGER PK AUTOINCREMENT`、`job_id`（外键 CASCADE）、`name`、`status`、`progress`、`message`、`error_json`、`started_at`、`finished_at`、`created_at`、`updated_at`。

### 4.2 事件信封（`classmate/core/events.py`）

`{id, seq, type, aggregate_type, aggregate_id, payload, source, schema_version, created_at}`；`id == seq`（events.id）；业务写入与事件插入必须在同一个 `db.transaction()` 内。

`append_event(conn, type, aggregate_type, aggregate_id, payload=None, *, source="system", schema_version=1, request_id="") -> dict`
`list_events(conn, after=0, limit=100) -> list[dict]`（按 `id ASC`，`after` 为不含的 seq；payload 解析为对象）。

### 4.3 任务契约（`classmate/jobs/`）

- 状态机：`queued → running → succeeded | failed | cancelled`；`cancel_requested` 为协作标记；`lease_expires_at` 过期且未完成的 running 任务可被其他 worker 回收（超过 `max_attempts` 则 failed）。
- 幂等：`create(kind, payload, idempotency_key=...)` 同非空 key 返回已有任务，不重复写 `job.created`。
- 取消：queued 直接 cancelled；running 置 `cancel_requested=1`，worker 在阶段边界检查并停止（`CancelledJob`）；不默认杀进程。
- 每次状态/阶段变化同事务写事件：`job.created`、`job.updated`、`job.stage`、`job.completed`、`job.failed`。
- `LegacyPipelineAdapter`：包住旧 `TaskService`/CLI 入口的适配器（可注入 runner 供测试），把旧进度映射成阶段事件并定期续租。

### 4.4 API 契约（`classmate/api_fast/`）

- 技术栈：FastAPI + Pydantic v2 + 现有 venv（新增依赖需登记）；绑定 `127.0.0.1`；前缀 `/api/v1`。
- 鉴权：沿用 `data/api.token`（或 `CLASSMATE_API_TOKEN`）；除 `/api/v1/health` 外非媒体接口要求 `X-ClassMate-Token` 或 `Authorization: Bearer <token>`；CORS 仅允许 loopback origins（`http://127.0.0.1:*`、`http://localhost:*`）。
- 错误体：`{"error": {"code": "...", "message": "...", "details": {...}, "request_id": "..."}}`；`request-id` 响应头；统一异常处理。
- B1 接口：
  - `GET /api/v1/health`（无需 token）：服务/DB/版本/阶段状态。
  - `GET /api/v1/jobs?status=&limit=`、`GET /api/v1/jobs/{id}`：任务与阶段。
  - `GET /api/v1/events?after=<seq>`：SSE，支持 `Last-Event-ID`；事件格式 `id: <seq>\nevent: <type>\ndata: <json>\n\n`；支持心跳与断开清理；事件无丢序。
  - `GET /api/v1/today`：今日聚合（继续学习、课程书架、三步计划、小页今日签摘要）。
  - `GET /api/v1/courses`、`GET /api/v1/notes/{media_id}`（或 run_id 兼容）。
  - `GET/PATCH /api/v1/learner/preferences`：勿扰/短音效/减少动态等偏好（文件与 DB 单一写入口在后续 B3 收口，B1 先读 DB + 兼容 `pet_ui.json`）。
  - `POST /api/v1/ingestions`：B2 已接通 `JobRepository`，幂等键（`Idempotency-Key` 头或 `idempotency_key` 字段）创建 `ingestion` 任务，返回 `202` + `Location: /api/v1/jobs/<id>`；同键不同请求体返回 `409 idempotency_conflict`；假 runner 通过 `JobWorker + LegacyPipelineAdapter` 跑出阶段与 `job.created/job.stage/job.completed` 事件。
- OpenAPI：`GET /api/v1/openapi.json`（FastAPI 默认 `/openapi.json` 可保留）；提供脚本/命令生成 TS 类型到 `web/src/shared/api/generated/`（B1-e 用）。

### 4.5 今日页数据结构（最小）

```json
{
  "greeting": {"name": "同学", "subtitle": "..."},
  "continue": {"run_id": "...", "title": "...", "course": "...", "progress": 0.42, "note_path": "...", "last_seen_at": "..."},
  "courses": [{"id": "...", "title": "...", "episode_count": 3, "completed_count": 1, "updated_at": "..."}],
  "plan": [{"id": "...", "label": "继续上次的课程", "done": false, "href": "/classroom?run=..."}],
  "pet": {"mood": "idle", "message": "..."}
}
```

无数据时也必须返回合法结构（`continue: null`、`courses: []`、`plan` 仍给出引导步骤），不让前端崩溃。

## 5. 自检与验收清单（B1，全部完成）

- [x] `classmate/core/`：空库迁移、旧 `data/classmate.db` 副本迁移、重复迁移幂等、高版本拒绝、事务回滚、事件与业务同事务、备份恢复。
- [x] `classmate/jobs/`：状态机非法迁移拒绝、租约回收、幂等、协作取消、事件顺序、LegacyPipelineAdapter 进度映射。
- [x] `classmate/api_fast/`：token、CORS、错误信封、request-id、health、jobs、SSE after/Last-Event-ID、today/courses/notes/preferences；真实 HTTP SSE 推送与重连通过。
- [x] `classmate/legacy_import.py` / library：旧 JSON 幂等导入、坏文件跳过有记录、真实数据读取不丢；不改旧文件。
- [x] `web/`：Vite + React 19 + TS 严格 + Tailwind v4；今日页空/加载/错误态；1440/1280 截图无横向溢出；JS gzip 76.29KB。
- [x] 现有全量 pytest 518 passed；`scripts/self_check.py --skip-pytest` 12 项 PASS；旧 Streamlit 8501 + Go profile 8090 + 桌面课伴仍可用。
- [x] 独立只读复核：无 P0/P1；jobs 4 项 P2 已修复并加回归测试；B1 集成复核通过（minor P2 留待后续模块顺手收口）。

### 已知边界（带入 B2）

- jobs 时间戳为微秒精度，`core.events.now_iso()` 为秒级；跨表按时间排序前先统一精度。
- 当前为单进程 SQLite 队列；跨进程崩溃恢复/旧 lease 复活端到端演练放 B4。
- `LegacyPipelineAdapter` 阶段带是旧 `Orchestrator._report` 里程碑的近似映射，B2 接真实流水线时逐段复核。
- `api_fast` 的 `POST /api/v1/ingestions` 已接通 JobRepository 与 worker；SSE 长连接在 B4 做 1h 浸泡。
- 心跳续租线程异常：`WorkerRuntime` 通过 `last_error` 暴露循环错误，health 的 `worker` 字段可观测；生产/测试创建入口约定见 `过程记录/B1-PLAN.md` 与 `过程记录/BACKEND.md`。

- **2026-12-17 启动体验加固**：桌面课伴加按数据目录隔离的跨进程单实例互斥锁（`classmate/single_instance.py`），重复启动只向已运行小页发 `show` 并退出，不再出现双小页/双托盘；桌面「课伴」快捷方式改为 `pythonw -m classmate desktop --hidden` 直启，新增「课伴网页」快捷方式（`pythonw -m classmate open-web`），API 子进程改用 `CREATE_NO_WINDOW`；`start.ps1` 联合 `desktop.pid` 与 `desktop_state.json` 识别旧实例并兼容重复启动退出码 0。全量 pytest 659 passed, 2 skipped。
