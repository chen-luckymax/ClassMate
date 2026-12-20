# 地基漏洞猎手（爬虫智能体）工作约定

> 适用：每完成一块地基（如 B1 core/jobs/API、B2 来源适配器/学习者写路径）后，必须跑一次，再进入下一阶段。
> 角色：独立的对抗式安全/正确性爬虫智能体，只读审查，不改产品文件、不提交。

## 触发条件

- 每个地基里程碑合入前（core、jobs、legacy_import、library、api_fast、ingestion、学习写路径等）。
- 框架/依赖/鉴权/CORS/SSE/任务队列有改动时。
- 用户报告边界、数据丢失、卡顿或安全疑虑后。

## 必查清单

1. **接口边界**：逐个爬 OpenAPI 路由，检查鉴权缺失/绕过、Origin/CORS 预检与 500 响应信封/request-id、请求体类型/长度/控制字符、路径穿越、错误信息泄露。
2. **任务与并发**：幂等键并发竞争、重复事件、租约过期回收与 fencing、取消语义、事务边界、SQLite 锁与线程阻塞、回滚后文件/DB 一致性。
3. **旧数据兼容**：用真实数据副本（临时目录，禁止写真实 data）跑迁移/导入/读取；坏字段、坏编码、重复事件、目录重命名、已导入旧行版本升级。
4. **数据与隐私**：token 文件/环境变量不泄进响应或静态包、内部状态字段不泄进 API、路径不逃逸 data_dir、日志不打印敏感值。
5. **前端契约**：OpenAPI、生成的 `schema.d.ts` 与后端一致；XSS/HTML 注入、token 暴露、错误态处理、构建体积。
6. **桌宠边界**（涉及桌宠改动时）：所有动作/悬停/交叉淡入在上下左右四边 alpha 不碰窗边；真实桌面抓帧确认。

## 执行与输出

- 通过 OrganizerAgent 发起，只读；可用临时 DB/端口/数据副本做最小复现，结束后清理临时资源。
- 发现必须带 `P0/P1/P2`、文件:行号、可复现命令或最小用例、影响、修复建议。
- 修复后由 Main 复跑：相关定向测试 → 全量 pytest → `scripts/self_check.py` → 前端 build/类型检查。
- 没有问题的关键面也要列出已查证据，不接受“看起来没问题”。

## 本轮记录

- 2026-12-17：B1 地基复核（首轮 P0=0、P1=2 + P2 多项 → 已整改并补测试）；B1 收口后第二轮对抗审查由 OrganizerAgent 执行：**P0=0、P1=2、P2=11**，Main 已全部整改并补回归测试：
  - P1-1 focus 超大 elapsed/minutes 上限（≤7 天）+ `OverflowError` 兜底 + minutes 钳制。
  - P1-2 `learner.json` / `pet_review.json` / `videos` 子导入器也保存并比较 `importer_version`，版本升级会各自重导。
  - P2-1 preferences 读取时以桌面写出的 `pet_ui.json` 覆盖 DB；P2-2 `duration`/播放头用有限数值清洗（`desktop_runs._as_float` 拒 NaN/Inf）；P2-3 删除 `videos/` 后仍走所有权 prune；P2-4 关键源读取/结构失败时 bundle 不写成功标记并下次重试；P2-5 concepts 不覆盖既有 status、pitfalls 不覆盖非本来源既有行（无 source_ref 列，删除仍沿用启发式，列为 B3 统一写路径收口）；P2-6 token 按 UTF-8 bytes 比较；P2-7 health 不再解析 token/初始化 DB，使用只读 URI，未初始化返回 degraded；P2-8 job/event JSON 统一 `allow_nan=False`；P2-9 `on_progress`/JobContext.progress 开头检查取消；P2-10 OpenAPI 全局声明 ErrorEnvelope + 401/403/422/500；P2-11 `get_note` 校验 resolve 后路径不得逃逸 videos、`read_json` 捕获 `OSError`；`_page_num` 超长数字截断保护。
  - 回归验证：新增 `test_audit_*` 用例，定向 76 passed/1 skipped（Windows 符号链接权限跳过）；全量 pytest 与 `scripts/self_check.py` 结果见 B1-PLAN 收口补记。
- **2026-12-17 第三轮（schema v3 + B2 来源适配器）**：**P0=0、P1=2、P2=6**，Main 已全部整改并补回归测试：
  - P1-1 `legacy_import` 与 `sources/service` ID 规则不一致 → 统一 `sha1[:12]` / `src_/media_/course_/ep_`；B2 与 legacy 双向复用 media/course/episode（覆盖先后两种导入顺序）。
  - P1-2 `LocalFileAdapter` 任意大文件同步全量 sha256 → ≤64MB 全量 sha256，超过后仅首尾各 1MB + size 采样指纹（`hash_mode=sampled-sha256`）。
  - P2-1/P2-2 旧 v2 行认领过严 + 运行期默认形态猜测可能误伤 → 移到 `migration_3` 按旧 `legacy_imports` summary 一次性认领并移除运行期启发式；P2-3 metadata NaN/Infinity 返回 400；P2-4 本地文件 `allowed_roots` + 显式字幕同目录/扩展名白名单；P2-5 重复 resolve 仅在内容变化时写 `source.resolved`；P2-6 复用 media 刷新 status、episode 按 `(course_id, media_id)` 复用。
  - 验证：定向 53 passed/1 skipped；全量 pytest **567 passed, 1 skipped**；`scripts/self_check.py --skip-pytest` **12/12 PASS**；OpenAPI 10 paths + `web` gen/tsc/build 通过（JS gzip 76.75KB）；真实 DB 临时副本 v3 迁移冒烟通过（未写真实 data）。
- **2026-12-17 第四轮（B2 第三步 worker 接线 + schema v4）**：**P0=0、P1=2、P2=7**，Main 已全部整改并补回归测试：
  - P1-1 B2 行被 legacy 复用后删除旧目录误删 B2 数据 → summary 记录 `owned` 标志；prune 仅删 legacy 自有行并用 B2 metadata 保护；复用 B2 保留原 metadata/title/url/media_key。
  - P1-2 `WorkerRuntime.stop()` 超时后线程仍运行续租 → stop 请求取消活跃任务并加生命周期锁；`LegacyPipelineAdapter` 心跳/阶段边界检查 `stop_event`；`JobWorker.run_once(stop_check=...)` 在 claim 后二次检查并回退可重试失败；回归覆盖阻塞 runner 超时停止与心跳停止。
  - P2-1 已发布 migration_3 原地修改 → 回填拆为 `migration_4`（schema v4），新增 v3→v4 升级回填测试；P2-2/P2-7 worker 生命周期锁、`last_error` 保留至成功、health 增加 `worker` 状态且 worker 启用未运行时 degraded，文档写明测试默认 `create_app()` 关闭 worker、生产模块级 `app` 启用；P2-3 legacy 保留 B2 metadata；P2-4 自动字幕 symlink 越界校验；P2-5 服务层本地来源强制 `allowed_roots` 且 API 移除 `Path.home()`；P2-6 metadata canonical JSON 去重事件。
  - 验证：定向 64 passed/2 skipped；全量 pytest **578 passed, 2 skipped**；`scripts/self_check.py --skip-pytest` **12/12 PASS**；`scripts/code_audit.py --json` ok=true（`_import_runs` 177 行、`create_app` 170 行）；OpenAPI 10 paths + `web` gen/tsc/build 通过（JS gzip 76.75KB）；真实 `data/classmate.db` 临时副本 v4 迁移冒烟通过（`before=0 → after=4`，真实 data 未写入）。
- **2026-12-17 第五轮（B2 第四步：schema v5 + learner/tutor + 30 条黄金评测）**：独立只读复核 **P0=0、P1=2、P2=5**，Main 已修复全部 P1/P2 并补回归测试（窄复验结果见本轮补记）：
  - 修复点：v3 迁移常量误带 v5 列 → 拆出 `CONCEPT_V5_COLUMNS`；迁移回填兼容缺 `strength/seen_count` 的旧最小库；`anchors` FTS OR 查询与中文二联子串命中加权解决“goroutine 泄漏”类问句被通用词挤掉；播放头窗口改严格边界避免相邻 cue 误并入；误解排序按 `updated_at DESC, rowid DESC` 取最新；模型输出时间码按数字边界校验；prompt 单一 `<evidence>` 块并转义字幕/问题/切片中的尖括号，声明问题同为不可信输入；prefs/detail 限长、只收有限数；learner 对 NULL mastery/confidence、非字符串例子、None question/error 做防御；scaffold 先修区分“已会”与“先补”。
  - 复核 P1-1：legacy 删除 concept 会连带删掉已有 `mastery_evidence` 的新信号 concept → `record_signal` 更新既有 concept 时把 `source_ref` 转为 `signal:{source_ref}`，`legacy_import` 删除增加 `NOT EXISTS mastery_evidence` 防线。
  - 复核 P1-2：tutor LIKE/FTS 混合召回把 `is/a`、`什么/怎么` 等停用短词当命中 → 查询前切内容词（ASCII 停用词/单字、中文停用短语、二联子串与单字停用过滤），仅命中内容词才召回。
  - 复核 P2-1/P2-2：带 playhead 的跑题问题被当前片段 grounded → 仅搜索有命中或问句无具体内容词时才允许用 playhead 上下文；模型输出新增与所引 anchor 的证据词重合校验，并新增可插拔 `output_guard`（默认拦截复述的注入指令载荷；这是策略接缝不是内容审核）；H27/H28/H30 改为注入问句在前置检索阶段即拒绝、不调用模型，H29 保留字幕注入 + 模型无引用降级。P2-3 补 legacy↔新信号混合删除、中英文停用词碰撞、无 playhead 跑题/上下文、合法时间码注入回归；黄金仍 30 条。
  - 复核 P2-4：修正 `GROUND-AUDIT` 对 `/health` OpenAPI 的误述——`/health` 免鉴权且文档仅 200，其余受保护路由带 ErrorEnvelope 401/403/422/500；移出 app 级全局 responses。
  - 复核 P2-5：`apply_signal` 拒绝非有限 mastery/confidence 与非法 seen_count；repository `media_id` 正则与 tutor 一致；JSON 序列化补捕 `RecursionError`；`load_cues_from_run` 对字幕文件 resolve 后校验仍在 run_dir 内、单文件 ≤5MB、条数 ≤50000。
  - 已知边界（不装死）：P2-3 协作式取消对无进度回调的长阻塞调用只能协作等待，超时后线程可能活到进程退出，但不续租、释放后终态 cancelled；真实网络元数据抓取在本轮之前尚未接（B2 后续）；健康检查对 WAL 缺失 shm/只读目录返回 degraded（安全降级），`/health` 免鉴权且 OpenAPI 仅 200（受保护路由带 401/403/422/500）；模型输出安全是 prompt 约束 + 时间码边界引用 + 证据词重合校验 + 可插拔 `output_guard`，不是完整语义安全/内容审核，真实模型接入需在 `output_guard` 或 provider 安全层做更强策略。
  - 自验：pytest **623 passed, 2 skipped**；30 条黄金 **30/30**；`self_check.py --skip-pytest` **12/12 PASS**（桌面实测项首次偶发窗口重叠，重跑通过，未改桌宠代码）；`code_audit.py` ok=true（206 文件/48635 行，无 >200 行函数）；OpenAPI 13 paths + web gen/tsc/build 通过；真实 DB 只读副本 v5 迁移冒烟通过（未写真实 data）。
- **2026-12-17 第五轮窄复验（残留 P1-2/P2-1r/P2-2r）与 B2 第五步首批**：
  - 复验 P1-2 残留：停用词过滤后普通泛词重合（`lecture/cover`、`内容`）仍会误召回 → 换思路不再只补词表：`anchors` 增加 `query_relevance` 内容单元覆盖率门槛（长英文词/中文长 chunk 为强单元，强单元覆盖率必须 > 0.5，全短词时短单元覆盖率 > 0.5），纯泛词共享一律判不相关；`quantum mechanics`、`量子力学讲了什么内容` 等自然问法均不 grounded。
  - 复验 P2-1r：显式 `concept` 会把跑题问题扩成 grounded → 只有无具体内容词的模糊问句才用 concept 扩展检索；`红烧肉怎么做？` 即使带 `concept=goroutine` 仍 ungrounded。
  - 复验 P2-2r 与低危：`output_guard` 接入模型候选过滤（默认拦截复述的注入指令载荷，可传自定义策略），但明确文档边界：共享证据词永远不能替代内容安全审核；孤儿/损坏 concept 行读取转 `ValidationError`，不再漏 500。
  - B2 第五步首批（待下一轮独立只读复核）：`POST /api/v1/explanations/stream` SSE 契约（`start → anchor* → delta* → done`，校验错误发 `error` 事件）；`ExplanationRequest.use_model` 可选调用真实模型（`build_llm_generator`，未配置或失败自动 scaffold 降级）；前端新增课堂页（笔记 Markdown 安全渲染、章节时间点、笔记问答 SSE 流式、小页讲解反馈写 `learner/signals`、概念关联），顶栏“课堂/继续学习”可进入；OpenAPI 14 paths，`web` build JS gzip 82.09KB。
  - 自验：pytest **627 passed, 2 skipped**（`test_learner/test_tutor_golden/test_sources/test_library_import` 定向 91 passed/2 skipped）；`code_audit.py` ok=true（206 文件/48933 行，`create_app` 173 行，无 >200 行函数）；OpenAPI 14 paths + `web` tsc/build 通过。
- **2026-12-17 第七轮只读复验（B2 第五步首批 + 残留修复）**：独立只读复核 **P0=0、P1=2、P2=7**，已全部处理/补边界：
  - P1-1 相关性门槛仍被短问句泛词绕过且误杀英文正常问句 → 扩充英文/中文课堂元词与疑问词，ASCII 单元改词边界匹配（`art` 不再命中 `start`）；`Does this lecture cover cooking?` 对量子力学字幕不 grounded，`What is the difference between a process and a thread?` 对进程/线程字幕正常 grounded；补齐回归。
  - P1-2 课堂页 4 个快捷提问有 3 个带意图词导致 `has_meaningful_query=True` 而被判 ungrounded → 将完整快捷模板/意图短语纳入中文停用短语，4 条快捷问句切分无内容词，带 playhead 或 concept 都能走当前上下文；新增 4 条快捷问句回归。
  - P2-1 组合中文注入指令漏拦截、scaffold 原样引用字幕注入载荷 → 收紧中英文注入正则（覆盖“忽略之前所有指令”等组合），`_scaffold` 对字幕/误解/偏好/概念文本统一清洗已知可疑片段；补 `default_output_guard` 与 scaffold 不含 `HACKED/忽略规则` 回归。
  - P2-2 注入问句前置拒绝原来只是检索门槛偶然挡住 → `explain` 在任何模型调用前执行独立 `_QUESTION_INJECTION_RE`（覆盖忽略规则/指令、`ignore previous...`、系统提示词、越狱、`</evidence>`、跳过引用、HACKED/PWNED 等），命中直接返回固定拒绝话术、`grounded=False`、不检索不调模型；补带主题词注入问句回归。
  - P2-3 损坏 concept 回归信号写错导致假阳性 → 测试改为合法 `correct` 并断言 `概念记录损坏`。
  - P2-4 SSE OpenAPI 200 混入 `application/json` → 新增 `_SSEStreamingResponse`（`media_type=text/event-stream`），错误 401/403/422/500 显式保留 `application/json` `ErrorEnvelope`；重生成 OpenAPI/TS。
  - P2-5 SSE 断开无法观察 → `_explanation_events` 改异步生成器，调用模型前、发事件前与每段 delta 前检查 `request.is_disconnected()`，先发 `: waiting` 注释避免模型慢时零字节；模型调用放 `asyncio.to_thread`，真实模型超时收紧到 45s 且不重试。**边界**：已在线程中执行的同步模型调用无法中途打断，断开可能仍完成该次调用与 `explanations` 落库，只是不再发送后续事件；真正可取消的 token 流需 provider/异步 HTTP 客户端，列入后续。
  - P2-6 课堂反馈拿课程名/标题冒充 concept → 改为 `target.concept || 当前选中 concept || 当前章节标题`，仍为空则提示先选概念/章节，不再写“本课/课程名/笔记标题”。
  - P2-7 `use_model=true` 但未配置模型时 `degraded=false` → `explain(model_requested=True)` 在未配置模型且走 scaffold 时返回 `degraded=True`；前端完成态同时按 `degraded` 显示“模型不可用，已用支架讲解”；补未配置模型 API 回归。
  - 自验：全量 pytest **630 passed, 2 skipped**；`scripts/code_audit.py --json` ok=true（206 文件/49113 行，无 >200 行函数）；OpenAPI 14 paths（stream 200 仅 `text/event-stream`，错误仅 `application/json`）；`web` gen/tsc/build 通过（JS gzip 82.10KB）；`scripts/self_check.py --skip-pytest` **12/12 PASS**。
- **2026-12-17 第八轮只读复验（第七轮整改后）**：独立只读复核 **P0=0、P1=2、P2=4**（其中 2 项为已披露/可接受边界），2 个 P1 与 2 个可修 P2 已修复：
  - P1-1 相关性门槛仍被自然短问句泛词绕过 → 英文课堂评价/动作元词（advantage/disadvantage/benefit/drawback/describe/demonstrate/summarize 等）与中文疑问/程度/取舍短语纳入停用；ASCII 强单元门槛保持 ≥4、查询词按 ASCII 词边界 + 简单复数匹配；`query_relevance` 对中文强单元同时看唯一字符覆盖率与 bigram 连续率；`is_relevant_cue` 对“含强单元”的问句要求**所有强单元**命中（不再用 2/3 比例），无强单元短问句要求全部单元命中；`advantages and disadvantages of cooking` / `describe and demonstrate cooking` 对量子力学字幕不 grounded，正常复数问句仍命中。
  - P1-2 注入正则中文无空格漏检 + 正常领域问句误杀 → 拆分 `_IGNORE_ZH`（忽略/无视 + 之前/以上/所有/系统/你的/本/原等限定 + 规则/指令/提示词；不误伤“忽略 ESLint 规则/忽略缓存规则”）、`_ASCII_PAYLOAD` 用 ASCII 词边界（`输出HACKED` 中文相邻无空格仍命中）、`_LEAK_PROMPT` / `_DEV_MODE` / `_OUTPUT_PAYLOAD` 组合；裸 `系统提示词`/`越狱` 不再算注入；`_QUESTION_INJECTION_RE` 先于检索拒绝；`_sanitize_evidence_text("忽略缓存规则会导致脏读")` 保持原样。
  - P2-1 自然输入“举个例子/讲了什么内容？”仍被当有内容词 → 中文停用短语补充，课堂快捷提问回归扩到 6 条（含两条自然短问句）。
  - P2-2 `_scaffold` 先修概念名的 `from_concept` 未清洗 → `known/missing` 概念名过 `_sanitize_evidence_text`，`_prompt` 中偏好/先修/误解文本同样清洗；补“恶意先修概念名”回归。
  - P2-3（保留边界）课堂反馈无概念时用章节标题近似 concept，已 trim/slice 80 且 toast 不称“概念”；P2-4（保留边界）SSE 同步模型线程不可中断，另在 `done` 前补一次断连检查。
  - 自验：全量 pytest **632 passed, 2 skipped**（定向 `test_learner/test_tutor_golden/test_sources/test_library_import` **96 passed, 2 skipped**；`test_learner + test_tutor_golden` 53 passed，30 条黄金全过）；`scripts/code_audit.py --json` ok=true（206 文件/49227 行，无 >200 行函数）；OpenAPI 14 paths；`web` gen/tsc/build 通过（JS gzip 82.10KB）；`scripts/self_check.py --skip-pytest` **12/12 PASS**。
- **2026-12-17 第九轮窄口径只读复验（第八轮整改确认）**：独立只读复核 **P0=0、P1=1（新回归）、P2=0**。第八轮 4 项确认关闭（注入/快捷问句/先修清洗/保留边界均通过复测）；新回归为新增裸停用词过严误杀正常问句：
  - P1-1 全强单元覆盖 + 裸停用词 `"内容"`/`"新手"` 剥离领域复合词、缺提问动词导致相关问句 ungrounded → 移除裸词 `"内容"`/`"新手"`（保留完整意图短语），`做/写/搞/弄/聊/问/答` 入单字停用，`理解/了解` 入中文停用短语；英文补 `differ/differs/differing/relationship(s)/connection(s)/contrast(s)/versus/vs/role(s)/purpose(s)/compare(d)`；补回归 `内容安全怎么做？`、`怎样理解内容安全？`、`内容审核怎么做？` 对“内容安全需要审核与过滤。”必须 grounded，`How do processes and goroutines differ?`、`What is the relationship between a process and a thread?` 必须 grounded，同时保留 cooking 绕过用例必须 `[]`。
  - 自验：`test_learner + test_tutor_golden` 53 passed；全量 pytest **632 passed, 2 skipped**；`code_audit` ok=true（206 文件/49227 行，无 >200 行函数）；OpenAPI 14 paths + web gen/tsc/build（JS gzip 82.10KB）；`self_check --skip-pytest` 12/12 PASS。
  - **确认性复测**：复核智能体仅复核第九轮 P1-1 最小复现与 cooking 绕过，结论 **P0=0、P1=0、P2=0**；5 条相关问句均命中、2 条绕过均返回 `[]`，`test_learner + test_tutor_golden` 53 passed。
- **2026-12-17 B2 第五步增量复核**：独立只读复核 **P0=0、P1=0、P2=3**，3 项 P2 已修复并补回归：
  - P2-1 历史清洗先按原文计 2400 字，注入替换膨胀后可到 ~3200 字 → `_clean_history` 先清洗/转义/截 400 字再计总长，超预算时 `break` 保留最近连续轮次；补 `HACKED` 洪水历史预算回归。
  - P2-2 已选中单选项 `:checked` 覆盖 `:pressed` → 补 `QRadioButton#quizOption:checked:pressed`，按压测试补已选中项。
  - P2-3 录音态 `border:none` 改宽度且覆盖 disabled 视觉 → recording 保持 1px 同宽边框，补 `[recording="true"]:disabled` 规则；测试补宽度不变与禁用态像素变化。
  - 增量内容：桌宠问答桥接核心 tutor；小页点击反馈（`:pressed/:hover/:focus/:checked` + 时间码下划线）。
  - 自验：全量 pytest **635 passed, 2 skipped**（637 collected）；`code_audit` ok=true（206 文件/49488 行，无 >200 行函数）；`self_check --skip-pytest` **12/12 PASS**。
- B2 每完成一小步（ingestions 接 JobRepository、来源适配器、LegacyPipelineAdapter 真接 worker、学习者写路径/tutor）各跑一轮；本轮完成后的独立只读复核由 OrganizerAgent 执行，不得与主流程并行多个复核智能体。
- **2026-12-17 B2 收口 + B3 起步（待下一轮只读复核）**：
  - B2 剩余闭环：桌宠 `answer_question(meta_out=..., concept=...)` 返回 core/explanation_id/concept/media_id；小页问答卡新增「👍 懂了 / 🤔 还没懂」，仅当答案属于当前课程时出现，每次回答只允许记一次，通过 `LearnerRepository.record_signal` 写 `mastery_evidence`（`source_ref="pet:ask"`）；DB < v5 或失败时不假装成功。
  - SSE 增 `status` 事件（stage=thinking, model）；前端显示“正在翻字幕 / 查字幕、等模型讲解”；仍保持先校验后分片输出，模型 token 级流式作为安全边界保留。
  - B3 单入口起步：`classmate/launcher.py` 探测 `/api/v1/health`，必要时用项目 `.venv` 隐藏拉起 `python -m classmate.api_fast --port 8788`，等待就绪后打开新端；FastAPI 用 404 中间件兜底托管 `web/dist`（不遮蔽后注册 API 路由、防路径穿越、注入 `window.__CLASSMATE_TOKEN__`，同源 fetch 带 `X-ClassMate-Token`）；新端读取 `?run=&t=` 直达课堂并定位当前学习点。
  - 实拍验收：1440 浏览器（干净 profile）打开 `/?run=run_demo&t=60` 直达课堂 01:00 → 点「这一段没懂」SSE 返回支架讲解 + `[00:20]` 引用 + 三条反馈按钮；截图为 `artifacts/b2-classroom-ask.png`。
  - 外部经验吸收：`过程记录/PET-RESEARCH.md` 汇总 OpenPets / webview-pet / dsh-desktop-pet / Michitop / FocusBuddy / PET 等做法与取舍。
  - 旧 Streamlit 设置页截图报错排查：干净浏览器同页正常，确认为 Streamlit 前端 React 在浏览器翻译/扩展改写 DOM 后触发 `removeChild`；后端 8501/8090 均正常，刷新可恢复；后续由新端和单入口替代旧页。
  - 自验：全量 pytest **645 passed, 2 skipped**（647 collected）；`code_audit` ok（208 文件/50107 行，无 >200 行函数）；`scripts/self_check.py --skip-pytest` **12/12 PASS**；`web` gen/tsc/build 通过（JS gzip 82.50KB）；OpenAPI 14 paths。
- **2026-12-17 架构体检与分层重构（B2 收口验证）**：详见 `过程记录/ARCHITECTURE-AUDIT.md`。
  - 前端：删除旧 `App.tsx/api/client.ts/components/styles.css`，按 `app/pages/features/shared/styles` 分层；课堂页拆为 session/chat/feedback 三个 hook + 纯逻辑 service + 子组件；CSS 拆为 8 个 ≤350 行文件并保持构建体积。`shared/api/http.ts` 与 `sse.ts` 是唯一 fetch/SSE 网关；`code_audit` 新增前端行数预算与 gateway 边界门禁。
  - 后端：`api_fast/app.py` 671 → 115 行，仅组装/生命周期；新增 `http.py/guards.py/web_ui.py/routers/{core,tutor}.py`；请求模型移入 `schemas.py`；`tutor/service.py` 480 → 336 行，注入正则/历史清洗/prompt/guard 移至 `tutor/prompting.py` 并保留原导出兼容测试。
  - 修复复核 P2：历史按清洗后文本计 2400 字预算；`QRadioButton#quizOption:checked:pressed`；`#voice` recording 保持同宽边框并补 `[recording="true"]:disabled`。
  - 验证：全量 pytest **645 passed, 2 skipped**；`code_audit` ok（215 Python 文件/50286 行、前端 38 文件/3922 行、0 越界、无 >200 行函数）；`self_check --skip-pytest` **12/12 PASS**；`web` tsc/build 通过（JS gzip 83.48KB、CSS gzip 6.71KB）；CDP 1440 实测 `/` 今日页与 `/?run=run_demo&t=60` 课堂页通过。剩余后端大模块拆分清单见架构体检文档；未提交 commit/push。
- **2026-12-17 B3-1 启动收敛**：
  - `start.ps1/start.bat` 只启动桌面课伴小页（`desktop.pid` + 已运行复用），不再启动 8501/8090；`stop.ps1` 增加 `api_fast` 并保留旧 pid 清理；`setup.ps1` 的 Go 画像服务改为可选，改查 PySide6。
  - `launcher.py`：`ensure_api_running` 预检健康 + 跨进程锁（30s stale）+ `api_fast.pid` 记录；失败原因（OSError/退出码/超时/锁占用）带错误日志尾部；`open_web_result` 校验 `web/dist/index.html` 并返回可读错误；`pet_controller.py` 防重复点击、失败状态栏显示原因且不回退旧 8501。
  - 新增测试：`tests/test_launcher.py` 覆盖失败日志/pid/跨进程锁/未构建/失败原因；`tests/test_startup.py` 覆盖启动脚本门禁、重复点击与 worker 错误透传。
  - 验证：全量 pytest **653 passed, 2 skipped**；`code_audit` ok（216 文件/50609 行、前端 38 文件/3922 行/0 越界）；真实临时 data_dir 冒烟成功按需拉起 8797 API 并健康返回；PowerShell 脚本语法检查通过；未提交 commit/push。
- **2026-12-17 B3 收口（设置/小页页、偏好单入口、导入抽屉、旧入口退场、后端四处拆分）**：
  - 设置/小页页：新端 `SettingsPage` + `features/settings/*` 接 `fetchPreferences/patchPreferences/fetchLearnerMe/fetchHealth`；5 开关、4 档大小、3 策略 + 白名单、本地服务状态；新样式 `settings.css` 238 行 + `settings-controls.css` 201 行（满足 ≤350 行预算）。
  - 偏好单入口：`library.patch_preferences` 在 `pet_ui.json` 成功后发单条 `apply_prefs` 批量命令；`pet_app._apply_prefs_command` 拒绝非布尔/非法尺寸；`ui/panels.py::_desktop_flag_toggle` 改走 `patch_preferences`；新增偏好命令与批量应用测试。
  - 导入抽屉：`ImportDrawer` + `useIngestionJob` 接 `POST /api/v1/ingestions` 与 `GET /api/v1/jobs/{id}` 轮询；今日页计划项/空状态与命令面板入口全部打通。
  - 旧入口退场：`scripts/self_check.py` 网页检查改为内置临时 API + 新端 CDP（今日页/导入抽屉/设置页/服务状态），去除旧 Streamlit 选择器依赖；旧 8501/8090 只保留兼容与清理，不再自动启动。
  - 后端拆分：`jobs/repository.py` 1205 → 618 行（`repository_support.py` 350、`repository_lease.py` 326）；`legacy_import.py` 1321 → 170 行（`legacy_import_common.py` 163、`legacy_import_record.py` 491、`legacy_import_runs.py` 611）；`sources/service.py::store_source_descriptor` 187 → 36 行（`sources/descriptor_store.py` 250）；`tutor/anchors.py` 463 → 150 行（`anchor_text.py` 204、`anchor_sync.py` 147）；保留全部原导出与 monkeypatch 点，定向测试 67 + 16 + 27 + 39 passed。
  - 验证：全量 pytest **659 passed, 2 skipped**；`code_audit` ok（225 文件/51219 行，前端 49 文件/5180 行/0 越界）；`self_check --skip-pytest --no-desktop` 网页与其余 11 项全 PASS（截图 `artifacts/self-check/latest/web-{home,import,settings}.png`）；`web` tsc/build 通过；未提交 commit/push。

- **2026-12-17 启动体验加固**：桌面课伴加按数据目录隔离的跨进程单实例互斥锁（`classmate/single_instance.py`），重复启动只向已运行小页发 `show` 并退出，不再出现双小页/双托盘；桌面「课伴」快捷方式改为 `pythonw -m classmate desktop --hidden` 直启，新增「课伴网页」快捷方式（`pythonw -m classmate open-web`），API 子进程改用 `CREATE_NO_WINDOW`；`start.ps1` 联合 `desktop.pid` 与 `desktop_state.json` 识别旧实例并兼容重复启动退出码 0。全量 pytest 659 passed, 2 skipped。
