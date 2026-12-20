# ClassMate 工程准则

> 版本：0.2（加入后端地基约束）  
> 适用范围：`web/` 新前端、`classmate/core/`、`classmate/jobs/`、`classmate/ingestion/`、`classmate/api_fast/`、`classmate/companion/` 以及与本次改版相关的旧代码维护  
> 配套：[BACKEND.md](BACKEND.md)（后端现状审计、目标架构与迁移步骤）、[roadmap-v2.md](roadmap-v2.md)、[DESIGN.md](DESIGN.md)  
> 一句话：**边界清楚、单一事实源、契约先行、复杂度受限、每一步可验证；旧代码只减债，不添债。**

---

## 0. 参考判断清单（来自 CSGClaw 工程判断与交付指南 v3.2）

来源：用户附件《CSGClaw 工程判断与交付指南-v3.2》（2026-12-16）。用户明确说明这是**参考材料而不是硬性流程**；按当前任务需要取用，帮助把 ClassMate 地基做扎实，不把清单变成形式主义门禁。

- **事实能追溯**：关键结论附文件/命令或测试证据；数字不混口径。
- **先看基线再改**：涉及多人/多模块并行时先记 base sha、目标测试与失败名单；小改动可直接验证，不强制每次写基线文件。
- **六个视角检查**：入口/出口、读者/写者、状态/错误——设计接口和表时顺手过一遍，防止漏掉并发与恢复路径。
- **五个反事实自问**：为空、很大、重复/并发、中途断了、旧数据/外来数据——至少在测试里覆盖会真实发生的几条。
- **先红后绿**：核心契约、数据迁移、恢复与取消这类高风险逻辑尽量先写会失败的测试再实现；普通 UI/胶水代码保持务实。
- **测试隔离**：测试用 `tmp_path` 或临时目录，不污染真实 `data/`；跑完看 `git status`。
- **不靠堆补丁**：同一类问题反复出现时，停下来修正共同模型/不变量，再一次改完。
- **模块并行、契约先行**：用户明确允许按模块派多智能体并行；共享接口先冻结，每个模块只改自己的文件，最后由主线集成与复核。
- **提交权**：未获用户明确同意不 commit/push；提交说明沿用 `type(scope): 小写祈使短句`。
- **工具输出截断**：大输出落盘再读，不凭缺失片段推断；写操作超时先读回状态再决定是否重试。

---

## 1. 不可妥协的五条线

1. **单向依赖。** 页面不直接发请求，组件不写业务规则，领域层不 import React/Streamlit，API 层不 import Streamlit。依赖只能由外向内：`page → feature → entity → shared`；后端 `router → service → repository/gateway`。
2. **单一事实来源。** 设计 tokens、`pet_ui.json`、课程/笔记/错题数据、小页状态各自只有一个写入入口。严禁桌面端、网页端、脚本绕过 `pet_prefs` 直接写偏好文件。
3. **AI 不掌握危险权限。** 模型只能调用白名单工具；写操作（开始/停止专注、提交作答、修改偏好）必须经过用户点击或显式确认。提示词、模型输出和外部网页内容均视为不可信数据，不能拼接成系统指令或 shell 命令。
4. **每一批改动都有证据。** 类型检查、单元测试、自检/端到端、截图对比至少覆盖受影响路径；没有验证证据不提交。新 bug 必须带回归测试。
5. **性能与隐私是功能的一部分。** 新代码必须过性能预算；默认本地保存、默认不上传、默认不读屏幕；任何网络请求和文件写入都要说明目的和范围。

---

## 2. 架构边界与目录约定

### 2.1 新前端 `web/`

```
web/
  src/
    app/          # 路由、全局 Provider、错误边界、布局壳
    pages/        # 路由级页面：组合 feature，不写业务规则
    features/     # 按能力切片：today / classroom / review / settings / companion / import
      <feature>/
        components/
        hooks/        # view-model：取数、局部 UI 状态、映射视图 props
        services/     # 纯业务变换，不碰 React/HTTP
    entities/     # 领域模型与展示组件（course / note / question / pet）
    shared/
      ui/         # 基础组件（Button / Card / Dialog…），只接收 props、发事件
      api/        # 唯一允许调用 fetch 的 gateway 层；DTO → domain 映射
      styles/     # tokens.css 与全局样式
      lib/        # 无业务依赖的小工具
  prototype/      # Phase 0 静态样张，仅作视觉对照，不直接演化成生产代码
```

硬规则：

- **Gateway 目录以外禁止 `fetch` / `axios` / `EventSource`。**
- **服务端数据是缓存，不是全局可变 store。** 不把接口数据镜像进全局 store；页面内状态留在页面/hook；确实需要跨页缓存再评估引入 TanStack Query。
- **组件文件只做呈现。** Presentational 组件不读 `location`、不读 `import.meta.env`、不取数；通过 props 与回调通信。
- **每个 feature 自带类型、组件、hooks、测试**；跨 feature 复用上移到 `entities/` 或 `shared/`，禁止 feature 之间互相 import 内部文件。
- **禁止新增 `utils.ts` 公共垃圾桶。** 工具必须按职责命名（如 `format-timecode.ts`、`contrast.ts`）。

### 2.2 新后端：`classmate/core/`、`classmate/jobs/`、`classmate/api_fast/`、`classmate/companion/`

```
classmate/
  core/           # 本地单一事实源（SQLite 连接、迁移、备份、领域错误、事件信封）
  jobs/           # 持久任务队列、阶段、租约、协作取消、事务外箱
  ingestion/      # 来源适配器：Bilibili/YouTube/GenericUrl/LocalFile/LiveLoopback/BrowserContext
  learner/        # 画像、偏好、掌握度证据、误解、记忆（可解释、可编辑）
  tutor/          # 锚点检索 → 学习切片 → 支架式讲解 → 证据落库
  api_fast/       # FastAPI `/api/v1` 薄层
    app.py        # 组装、生命周期、错误处理、鉴权/CORS/request-id
    routers/      # 按资源拆分：sources / jobs / events / today / courses / notes / explanations / practice / review / learner / companion / settings
    schemas.py    # Pydantic 请求/响应模型（OpenAPI 与 TS 类型唯一来源）
  companion/      # AI 课伴领域层（不依赖 FastAPI、Streamlit、PySide6）
    runtime.py    # 一次对话的编排：策略 → 模型 → 工具 → 流式输出
    policy.py     # 主动提醒策略：show / defer / suppress、频控、勿扰
    persona.py    # 版本化人格提示词、语气约束、离线模板
    tools.py      # 白名单工具注册、schema、权限等级、确认要求
    memory.py     # 来自 learner 的切片读写，不直接写库
    providers.py  # 模型提供商适配（OpenAI 兼容等），超时/重试/降级
    state.py      # 小页学习状态模型与事件归约（纯函数）
```

硬规则：

- **Router 不写业务。** Router 只做参数解析、鉴权/本地校验、调用 service、返回 schema。
- **Companion/Tutor 不依赖 FastAPI/Streamlit/PySide6。** 通过参数接收依赖，方便单测与 CLI 复用。
- **沿用旧模块，不重写算法。** 现有流水线、练习判分、错题队列、`pet_prefs` 先由适配器包住复用；新功能写在新模块，不把旧逻辑复制进新层。
- **唯一写入口。** 学习数据、偏好、记忆、来源、任务只经 repository/service 写 `data/classmate.db`；UI、桌面、脚本不得直接写 `learner.json`/`pet_review.json`/`pet_focus_log.json`/`pet_ui.json` 作为业务真相。旧 JSON 只作兼容导出，过渡结束后删除双写。
- **不在路由事件循环里做长任务。** 模型/转写/生成走 jobs worker 或流式 SSE；API 立即返回 job/session ID，阶段进度写入事件表。
- **数据写入走事务与迁移。** 写事务用 `BEGIN IMMEDIATE`；迁移受控编号前进；禁止每次连接执行建表脚本或静默吞异常；产物文件仍走原子写。
- **不重复造运行时。** 用单机 SQLite 队列 + 单 worker + 事件外箱，不引入 Redis/Celery/消息队列/微服务。

### 2.3 小页“双半架构”

- **脑与状态在本地服务**：`companion/state.py` + `policy.py` 是状态与提醒策略的唯一来源。
- **桌面窗口和网页端只负责显示与转发事件**：桌面气泡、网页陪学栏消费同一份 SSE 状态流；不各自维护一套情绪/冷却逻辑。
- **传输方式**：本地 HTTP `/api/v1` + SSE 事件流（支持 `after`/`Last-Event-ID` 续传）；桌面优先调同一套 API，不再各自读写 JSON。
- **离线优先**：模型不可用、超时或未配置时，反射层和本地模板照常工作；界面显示“小页暂时没连上脑”，不阻塞听课与笔记。

### 2.4 本地数据地基与 AI 学习伙伴规则

- **单一事实源**：`data/classmate.db` 是课程、媒体、字幕、笔记索引、任务、事件、练习、复习、学习者掌握度、偏好、记忆的唯一真相；`note.md`/图片/视频是产物。详见 `BACKEND.md` 第 4 节。
- **迁移与备份**：所有 schema 变化必须写成只向前迁移并带迁移测试；升级/清理前用 `VACUUM INTO` 自动备份；`PRAGMA foreign_keys=ON`、WAL、`busy_timeout` 固定配置。
- **事件契约**：领域事件信封 `{id, seq, type, aggregate_type, aggregate_id, payload, source, schema_version, created_at}`；业务写入与事件同事务；新增字段向后兼容，破坏性修改升版本。
- **来源适配器**：来源解析统一返回 `SourceDescriptor`（规范化 ID、平台、能力、DRM/字幕/可旁听标记）；禁止页面或 script 直接调用 yt-dlp/FFmpeg。自动接入必须可见、可暂停、遵守勿扰与站点白名单；不默认截屏、不上传音视频、不绕过 DRM。
- **自适应讲解**：回答必须锚定当前媒体/章节/字幕证据（可点时间码）；检索当前概念 + 先修 + 误解 + 偏好切片，不把全部历史塞给模型；生成后用引用校验拦截无依据内容；用户“太快/正好/没懂”与检查题结果写回掌握度证据；存储与推理分离，不贴学习风格标签。
- **可解释记忆**：每条记忆有来源、时间、可编辑/删除/关闭；模型不能写隐藏记忆；用户可查看“我理解的你”。

---

## 3. 契约与类型

- **API 契约先行。** 先用 Pydantic 定义请求/响应；由 OpenAPI 生成 TypeScript 类型（Phase 1 接入生成脚本，产物进 `web/src/shared/api/generated/`，不手改生成文件）。
- **事件契约有版本。** 小页事件统一为 `{schema_version, type, at, payload, source}`；新增字段向后兼容，破坏性修改升版本并提供迁移。
- **TypeScript 严格模式**：`strict: true`；禁止 `any`（确需逃生舱必须写原因注释并封装在边界）；对外 props/API 返回必须有明确类型；不使用非空断言掩盖空值。
- **Python 类型**：新代码必须使用类型标注，优先 `dataclass`/Pydantic；`from __future__ import annotations`；不用可变默认参数；IO 异常必须被明确处理或上抛为领域错误。
- **命名**：React 组件 PascalCase；hooks `useXxx`；文件 kebab-case；Python 模块/函数 snake_case、类 PascalCase；API URL 用小写复数名词 `/api/runs/{run_id}`。
- **错误分层**：领域错误（`CompanionUnavailable`/`ToolDenied`）与 HTTP 状态码分离；前端展示面向用户的短句 + 可执行动作（重试/打开原笔记/稍后），不展示堆栈。

---

## 4. 复杂度预算（反屎山硬约束）

### 4.1 新文件上限

| 类型 | 目标 | 硬上限 | 超限处理 |
| --- | --- | --- | --- |
| React 页面组件 | ≤120 行 | 180 行 | 拆 feature 子组件/hook |
| React 普通组件 | ≤100 行 | 150 行 | 拆子组件或抽纯函数 |
| Hook / view-model | ≤120 行 | 160 行 | 抽 service 或拆 hook |
| Service/domain 模块 | ≤250 行 | 350 行 | 按用例拆文件 |
| 单个函数 | ≤40 行 | 60 行 | 拆步骤、早退、消除嵌套 |
| 单个 CSS 文件 | ≤250 行 | 350 行 | 按组件/层拆分，只有 `tokens.css` 可全站共用 |
| Python 新模块 | ≤300 行 | 400 行 | 按领域拆纯函数模块 |

- **嵌套深度 ≤3 层**（if/for/try 计入）；超过时用提前返回或小函数。
- **参数 ≤5 个**；多了用具名对象/dataclass。
- **禁止超过 3 个布尔开关参数**（组合爆炸），改成语义枚举或拆函数。
- **禁止在组件里写大段条件 className/内联样式**；样式走 tokens + 组件 class/variant。
- **禁止复制粘贴同一段 JSX/HTML/CSS**；出现第三次即抽象组件。

### 4.2 旧代码“只减不增”（ratchet）

现有大文件（如 `scripts/self_check.py` 1155 行、`classmate/legacy_import.py` 1321 行、`classmate/jobs/repository.py` 1205 行、`classmate/desktop.py` 1061 行、`scanner.py` 1032 行、`pet_card.py` 945 行、`orchestrator.py` 909 行、`pet_app.py` 796 行、`pet_controller.py` 751 行、`archive.py` 611 行、`live.py` 535 行、`runner.py` 523 行、`api.py` 469 行）记入基线；`scripts/code_audit.py` 同时检查 `web/src` 页面/组件/hook/service/CSS 行数预算与 `shared/api` 网关收敛（gateway 外禁止 `fetch(`/`EventSource`/`axios`）。

- 不能用于“新功能顺手加进去”；触碰旧大文件时，**优先抽出新模块**，让旧文件行数不增加。
- 修复 bug 若必须改旧大函数，先补一条回归测试；能顺手拆出纯函数就拆，但不做与任务无关的大重构。
- 每批提交检查 `git diff --stat`：若单个文件净增超过 80 行，必须说明理由或拆分。

### 4.3 依赖、资源与包体预算

- 新增运行时依赖必须写一条 ADR（解决什么问题、为何现有工具不行、许可证、移除成本），并由维护者视角复核；开发依赖同样登记。
- 已登记（见 `BACKEND.md`）：FastAPI + Pydantic v2 用于本地 `/api/v1` 契约与校验；持久化先用标准库 `sqlite3` + 轻量迁移阶梯，不引入 SQLAlchemy/Alembic；不引入 Redis/Celery/消息队列/微服务；OpenAPI 生成前端类型用开发依赖。
- 锁定版本（`package-lock.json` / Python 约束），不在运行时执行远程脚本或加载 CDN 字体。
- 首屏 JS（gzip）目标 ≤250KB；迁移期超过需在 PR/批次说明里列出拆分计划。
- 图片必须压缩为 WebP/AVIF（头像/小页透明图保留 PNG/WebP）；避免一次性加载全部动作高清图，按需懒加载。
- 字体只自托管用到的字重与字符子集；引入字体前登记 OFL/商用许可与来源。

---

## 5. 设计系统与可访问性工程约束

- **Token 三层**：primitive（原始色值）→ semantic（`--surface`、`--ink`、`--accent` 等）→ component。组件不得直接使用十六进制原色；`tokens.css` 是唯一真源，Tailwind v4 映射读取同一组 CSS variables。
- **禁止新增近似色。** 需要新语义先评审；先从现有 tokens 组合。
- **正文对比度 ≥4.5:1，大号文字/图形 ≥3:1**；本次审计已把 `--ink-3` 从 `#8B928B` 调整为 `#646E67`（纸底 4.68:1，白底 5.28:1），`--ink-2` 调为 `#4F5B54`。
- **所有交互元素必须是原生 `button`/`a`/`input` 或有正确 `role`、`tabindex`、键盘 Enter/Space 支持**；弹层做焦点陷阱与 Esc 关闭；切换按钮有 `aria-pressed`；图标按钮有 `aria-label`。
- **动效尊重 `prefers-reduced-motion`**；除进度/加载外禁止无限循环动画；页面进入动画 ≤500ms、位移动 ≤10px。
- 每个数据区块必须提供空态、加载骨架、错误态、成功态；空态给下一步动作，错误态给重试或降级路径。
- 响应式回归至少覆盖 `1440×900`、`1280×800`；每张页面截图纳入视觉回归清单。

---

## 6. AI 课伴专项工程规则

1. **提示词即代码**：`persona.py` 里版本化（`persona-v1`），修改人格/语气/工具说明必须走评审并有黄金用例回归。
2. **结构化输入输出**：需要模型返回动作/情绪/工具调用时，用 JSON Schema/Pydantic 校验；校验失败重试 1 次，再失败走本地模板，不把脏数据塞进状态机。
3. **工具白名单与权限等级**：只读（`get_today_stats`/`get_current_chapter`/`next_review_items`）直接执行；写操作（`start_focus`/`stop_focus`/`generate_quick_quiz` 等）走用户点击确认；禁止任意 shell、任意文件路径、任意 URL 抓取。
4. **主动提醒策略独立于模型**：`policy.py` 用本地事件 + 冷却 + 勿扰 + 每日上限决定 `show / defer / suppress`；模型只负责在 show 时把内容说得自然。没有事件就不唤醒模型。
5. **成本与延迟预算**：聊天首 token 目标 ≤2s（取决于提供方）；主动提醒每日次数上限；单次上下文有 token 预算；超时时间、重试次数、失败降级写在配置里；提供“关闭 AI 功能/仅本地模板”开关。
6. **记忆可查看、可编辑、可删除**：记忆条目必须有来源（哪次对话/哪个偏好/哪条规则）和时间；用户删掉即彻底从注入上下文移除；不做隐性人格推断。
7. **内容安全边界**：不假装人类、不宣称拥有真实情感、不诱导付费/沉迷；遇到用户情绪低落时先共情并建议现实支持，不利用脆弱状态；学习事实不确定时明确说“未查到依据”，并链接回原笔记。
8. **评测基线**：建立 30 条黄金问题/场景（问这一段、总结、抽背、越权请求、空数据、工具失败、勿扰、负面情绪、提示词注入），每次提示词/工具改动跑回归；人工抽检语气是否符合小页人设。
9. **日志与隐私**：日志记录事件类型、耗时、token、工具名、结果状态，不记录 API Key、完整对话正文或敏感文件路径；屏幕观察与语音默认关闭，开启前必须明确说明范围并可随时撤销。

---

## 7. 测试与验收策略

### 7.1 测试金字塔

| 层 | 覆盖对象 | 工具/方式 | 门槛 |
| --- | --- | --- | --- |
| 单元 | 状态机归约、策略 show/defer/suppress、工具 schema、纯格式化、权限校验 | pytest / Vitest | 新逻辑覆盖率目标 ≥80%；纯函数必须可直接单测 |
| 契约 | FastAPI 路由响应、错误码、OpenAPI 类型同步 | pytest + TestClient | 每个路由有成功 + 失败用例 |
| 组件 | 关键 UI 组件交互与键盘可达性 | Testing Library | 按钮/表单/弹层有关键交互测试 |
| 端到端 | 今日 → 课堂 → 答题 → 小页对话 → 复盘 → 设置同步 | Playwright | 核心 4 条用户旅程必须通过 |
| 视觉 | 关键页 1440×900 / 1280×800 截图 | 浏览器截图回归 | 无裁切、无横向滚动、关键按钮可见 |
| 稳定性 | 桌面/网页/小页 60 分钟浸泡与资源采样 | `scripts/soak_check.py` | 无 Traceback、PID 稳定、CPU/内存达标 |
| 自检 | 现有 13 项全量自检 + 新端旅程 | `scripts/self_check.py` | 不改门禁绕过，新增旅程同步加项 |

### 7.2 每批 Definition of Done

- [ ] 需求对应的用户路径可实际走通，不只是“代码写完”
- [ ] 类型检查通过；新增/修改测试通过；旧测试无回归
- [ ] 1440 与 1280 截图检查；空/加载/错误态有实现
- [ ] 性能预算与依赖预算检查（CPU、包体、请求数）
- [ ] 无新增 `any`、无裸 `fetch`、无硬编码色值、无越权工具
- [ ] 文档/CHANGELOG/自检项同步更新
- [ ] 独立只读复核智能体通过；MainAgent 逐项处理复核意见（低危项也修）
- [ ] 提交信息遵守 `type(scope): 小写祈使短句`；改动验证后及时 commit/push

---

## 8. 评审、交接与版本管理

- **小步提交**：一批一个可验证目标；避免“大爆炸式重构”。旧 Streamlit 在新端功能对齐前保留，出错可回退。
- **ADR 记录关键决定**：技术选型、数据契约、AI 策略、依赖引入各写 1 页以内决策记录（背景/选项/结论/后果），放 `过程记录/adr/`。
- **独立复核只读**：复核者不改文件、不重启服务；先列阻断项再列低危项；低危项不得以“后续再说”搁置（用户已明确要求）。
- **可交接文档最小集**：`README`（怎么装/跑/停）、`DESIGN.md`、`ENGINEERING.md`、`web-redesign-plan.md`、`roadmap-v2.md`、`self-check.md`、`CHANGELOG.md`。
- **发布可回滚**：每次发布打 tag；构建产物与源码版本对应；数据库/配置变更写前向迁移与回滚说明；不在生产运行目录直接手改文件。
- **包与依赖**：`requirements.txt`/`pyproject.toml` 与 `web/package.json` 中每个新增依赖都要在 ADR 或选型表中留痕；升级依赖单独提交，不和功能改动混在一起。

---

## 9. 本次 Phase 0 代码审计记录

样张位于 `web/prototype/`，仅作视觉样张，不直接作为生产代码；仍按同一准则检查并已修复：

- **问题 1（已修）**：`.today-main` 的简写 padding 覆盖了 `.shell` 的左右内边距，1280px 下今日页内容贴边并裁切 → 改为 `padding: 34px 36px 64px`，1280×800 截图已复核无裁切。
- **问题 2（已修）**：`--ink-3 #8B928B` 在纸底/白底对比度仅 2.78–3.14，低于 WCAG AA → 调整为 `#646E67`（纸底 4.68 / 白底 5.28），`--ink-2` 调整为 `#4F5B54`，同步更新 `DESIGN.md`。
- **问题 3（已修）**：⌘K 指令项原为不可聚焦的 `div` → 增加 `role="button"`、`tabindex="0"` 和 Enter/Space 激活；专注模式按钮补 `aria-pressed`。
- **已知边界**：样张 CSS 单文件约 700 行，仅允许存在于 `web/prototype/`；进入生产 `web/src/` 时按第 2、4 节拆分为 tokens、shared/ui、feature 样式，不得原样搬成一个巨型 CSS。样张交互全部为演示数据，生产实现不得复用演示文案冒充真实状态。