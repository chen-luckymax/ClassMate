# Changelog

## Unreleased

### 复盘空间与复盘 API（2026-12-17）

- 后端新增 `classmate/review/`：`srs.py` 纯间隔重复规则（记住 3 天起、最长 60 天、ease 1.3–3.0；忘记明天再练）、`service.py` 概览/答题/掌握状态/专注统计/薄弱点，概览为只读虚拟投影（`GET /api/v1/review` 不写库，答题或标记掌握时才落 `review_items`）、`quiz.py` 基于笔记 `structured_quiz` 的知识小测与判分。
- 新增 5 个端点并注册进 OpenAPI（`GET /api/v1/review`、`POST /api/v1/review/items/{item_key}/attempt`、`POST /api/v1/review/items/{item_key}/mastered`、`POST /api/v1/review/quiz`、`POST /api/v1/review/quiz/grade`）；题目小测不返回答案索引，判分返回解析与原文锚点；已掌握项再次答题返回 409。
- 前端新增「复盘空间」页：三段式「待复习 → 正在练 → 已掌握」、看解析/回到原文/还没掌握/记住了/已掌握、待复习队列、已掌握列表、专注统计（7 天）、薄弱点与误解、知识小测；顶栏、命令面板和今日页 `/review` 计划项全部切到真实复盘页。
- 自检新增「新端复盘空间」实测（三段式、队列/小测/专注/薄弱点、解析展开、回到今日）；验证：全量 pytest **672 passed, 2 skipped**，`code_audit` ok，`self_check --skip-pytest --no-desktop` **14/14 PASS**。

### B4 稳定性与交付（2026-12-17）

- DB 错误路径：SQLite `locked/busy` 统一映射为 `StorageError(code="storage_busy", status_code=503)`；备份 `backup_to()` 捕获 `OSError`（磁盘满）并清理临时文件；新增 `Database.validate_backup()`（只读 integrity_check + 架构版本上限）与 `Database.restore_from()`（先验证、原子替换、清理旧 WAL/SHM，离线使用）。
- 稳定性演练：新增 `tests/test_b4_stability.py`（OpenAPI 全量快照门禁、4 线程并发写、API 503 信封、worker `SystemExit` 硬崩后过期租约被新 worker 接管、备份恢复/坏备份/高版本拒绝/磁盘满模拟、460 事件 SSE 多次续传、JSONL 日志字段）；模型超时沿用 tutor 既有降级测试。
- 脚本：`scripts/soak_check.py` 默认健康探测改为新端 `http://127.0.0.1:8788/api/v1/health`（校验 JSON `status=ok`/`db.ok`）并把 `data/logs/api.jsonl` 纳入 Traceback 监控；新增 `scripts/sse_soak.py`（隔离 API 子进程 + 学习事件写入 + `Last-Event-ID` 主动重连，校验不丢不重不乱序/心跳/内存，默认 60 分钟）；新增 `scripts/backup_check.py`（备份→校验→恢复新文件→核心表行数比对，不覆盖活库）。
- 可观测与契约：新增 `classmate/observability.py` 旋转 JSONL 日志（请求守卫记录 `request_id/method/path/status/duration_ms`，不记 token/请求体）；`/api/v1/health` stage 更新为 `b4`；`scripts/self_check.py` 增加「新端 API 契约/SSE」握手检查（自检 13 项）；新增 ADR 0002，同步 B1-PLAN/BACKEND/ARCHITECTURE-AUDIT。
- 验证：全量 pytest **667 passed, 2 skipped**；`code_audit` ok（229 Python 文件/52553 行，0 错误）；`self_check --skip-pytest --no-desktop` **13/13 PASS**；SSE 短冒烟 PASS（35 事件/12 次重连/0 丢 0 重）；真实 `data/classmate.db` 备份恢复演练 PASS（v5/14 张核心表）。

### 桌宠小页：动作中间帧、空闲导演、短音效与网页勿扰联动

- 主动作首批原创中间帧：新增 `xiaoye_wave_alt / eat_alt / sleep_alt / jump_alt` 四张 512px 透明 RGBA 立绘，按脚底锚点对齐并登记 `assets/pet/manifest.json`，接入 wave / eat / sleep / jump / happy / bounce 六套动作关键帧。
- 新增纯模块 `classmate/pet_director.py` 统一空闲动作调度：6–11 秒间隔、16–42 秒动作冷却、手动动作记录与抢占、安静/勿扰/专注/拖拽门控；窗口侧移除散落调度字段。
- 新增 `classmate/pet_sound.py` 与 5 个原创合成短音效（tap / chime / nom / lullaby / notice）；右键与托盘新增「🔔 短音效」开关并持久化到 `pet_ui.json`，静音、勿扰、专注、隐藏或离屏时不播放。
- 新增共享偏好模块 `classmate/pet_prefs.py`；网页设置页「桌面课伴」增加勿扰开关并向运行中的桌宠发送 `set_dnd` 命令；勿扰期间网页端隐藏麦克风录音入口并暂停语音转写（保留打字提问），旁听页按钮文案同步。
- 测试新增导演模块 4 项单测与 9 项桌宠打磨测试；全量 pytest 463 项通过；`scripts/self_check.py` 扩为 13 项（新增桌宠联动契约检查）全部通过。

### 运行稳定工具与复核修复

- 暂缓逐张手工补动作中间帧与小剧场；新增 `过程记录/pet-animation-pipeline.md` **仅作后期评估备忘（未拍板）**：当前路线仍是 2D 立绘 + 2.5D 渲染 + 关键帧 + 物理手感，不迁 Unity / Three.js / Live2D，也不马上改做预渲染片段；等后期美术细节上来后再评估是否优化动作。
- 新增 `scripts/soak_check.py`：无第三方依赖，采样桌面进程存活/PID 稳定性/内存/CPU、网页健康，并同时扫描 `start.ps1` 的 `desktop.err.log` / `desktop.out.log` 与 `desktop.log` 中的 Traceback；只有完整跑满计划时长（≥95%）、日志存在且不早于进程启动时间、无新增 Traceback 才判 PASS，输出 `artifacts/soak/latest/report.json` 与 `report.md`。
- 新增共享纯模块 `classmate/winproc.py`：统一配置 Win32 ctypes 函数原型（避免 64 位 HANDLE 截断），提供进程存活与内存/CPU/启动时间采样；访问受限时回退 `PROCESS_QUERY_LIMITED_INFORMATION` 并记录错误；`runner._pid_alive`、`self_check._process_alive` 与浸泡脚本共用，去掉三处重复实现。
- 桌面命令处理增加布尔校验（`set_dnd` / `set_reduced_motion` 非布尔 payload 直接忽略）；`self_check.py` 抽出 `_set_desktop_reduced_motion` helper，临时关闭「减少动态」采样后恢复，恢复失败或桌宠先退出时直接写回偏好并记录备注；真实点击开关面板增加一次重试，容忍瞬态焦点丢失。
- 新增 `tests/test_soak_check.py`（4 项：汇总判定、时长/中断/日志缺失与陈旧门禁、日志截断/Traceback 增量与内存不可用边界、`winproc` 存活与指标）与 `test_reduced_motion_command_round_trip_and_bool_guard`；30 秒冒烟 PASS（桌面内存 70.89→70.95 MB，单核 CPU 均值约 7.0%，网页健康，日志可用且 0 新增 Traceback；冒烟证据在 `artifacts/soak/smoke/`）。
- 复核残余项补齐：`--log` 使用 `type=Path`；`--minutes/--interval` 拒绝 `nan/inf/<=0`；Traceback 按每个日志的增量统计（日志被截断/轮转后重新出现的异常也会计入）；权限受限拿不到内存时判 `memory_ok=false` 并告警；`summarize` 的 `completed` 默认改为 `False`；`self_check` 抽出 `_wait_panel_window` / `_measure_orb_animation`，`check_desktop` 降到提醒线以下，点击重试前先重读状态避免反向切换。
- 网页「设置 → 桌面课伴」补齐短音效与减少动态开关（与勿扰共用 `_desktop_flag_toggle`，向桌宠发送 `set_sound` / `set_reduced_motion` 命令并持久化）；`pet_prefs` 跨进程文件锁串行化读改写，`web_voice_enabled()` 抽成可测纯函数替代源码顺序断言；`self_check` 联动检查改为契约级冒烟，去除与 pytest 重复的断言。
- 复核二轮残余补齐：日志快照增加 `readable` 标记，瞬时缺失/不可读不再被当成截断重置 Traceback 基线；`--interval` 非法值纳入用例；Unix 文件锁与 Windows 一致使用 2 秒非阻塞超时；网页偏好写入遇锁超时给出友好提示；`check_pet_companion` 补 `set_sound` 标记。

> 本轮验证：全量 pytest 463 项通过，`scripts/self_check.py` 13 项 PASS，代码体检 160 文件 / 约 36000 行、死模块 0；桌面进程与 Streamlit 服务重启后实机点击/热键/动画正常。

### 听课页体验集中修复

- 顶部导航重排：品牌与「＋ 新视频 / 打开助教」各占一行，去掉「片段笔记」入口；笔记选择框带可见标签「当前看的笔记」，列表显示视频标题与时间（新增 `orchestrator.list_runs` 的 `title` 字段、`ui.context.run_label` 可读标签），不再把 `speed_p17_2` 这种运行 ID 当标题。
- 笔记下载改为 Word 为主：`docx_export.export_docx_for_note` 在 `note.md` 有更新时自动重出 `note.docx`，网页与旁听页都提供「下载 Word 笔记（.docx）」，「Markdown 纯文本」降为次要按钮。
- 长笔记逐节阅读：`note_text.split_note_sections` 按围栏外的 `##` 标题切分（代码里的 `##` 不算标题），`rendering.render_markdown` 支持渲染单节切片并保留图片与 `[mm:ss]` 时间链接；笔记卡片默认「一节一节看（推荐）」，带上一节/下一节与节选下拉，可切回「整篇往下滑」。
- 练习改大白话并引导学习：新增 `practice_text` 纯函数模块（网页与桌面练习窗共用）——题面按「① 你要做的事 / ② 改完应该看到 / ③ 为什么这样改」展示；提交结果先给「程序输出了什么」，报错时附「这行报错是什么意思」的白话映射，再给「哪里不对、怎么改」；历史提交标签中文化。`EXERCISE_GRADE_SYSTEM` 同步要求 feedback 先讲实际输出/报错、再说差距与改法，不用术语。
- 「没懂」入口与分段解释：章节列表每节多一个「没懂」小按钮，「这一节没懂」也改为打开分段讲解面板（不再只弹聊天）；面板新增「说人话再讲一遍 / 举个例子 / 讲深一点」快捷追问，仍是只读当前一小段字幕并把回答写进笔记「我卡住的地方」；`SEGMENT_HELP_SYSTEM` 改为大白话并要求按追问作答。
- 旁听页：新增「只停止」（STOP 文件写 `stop`，只停不出笔记，转写保留）与「用已听到的内容生成笔记」（新增 CLI `live-note` 与 `runner.start_live_note_job`，后台生成并刷新下载）；「停止并出笔记」写 `note`；`LiveState` 增加 `build_note` 控制是否自动出笔记；「换一个会话」会先停掉仍在运行的旁听进程；开始表单重写使用指引、必填说明与产出类型选择，默认主题不再硬编码 `Go`。
- 「对笔记提意见」表单改名并说明它不等于交代码练习，按钮改为「保存意见（下次生成生效）」。

### 场景分化补齐（P0）

- 长会议走逐节路径时，各节的待办会汇总进 `actions.json`，不再只有短会议能抽出行动项。
- 逐节路径的代码策略跟随场景：会议/培训出现 Go 代码块按违规处理，不再误执行、误渲染成图。
- ASR 热词与术语替换按场景分流：课程保留 Go 热词与课程术语修正，会议/培训通过 `asr_course_terms=False` 全部关闭；字幕文件与本地 whisper 两条路径一致生效，`report.json` 记录 `asr_course_terms`。

### 长课完整汇总（P1-1）

- 新增 `closing.py`：长课逐节成稿后，跨节抽取「会踩的坑/易错点」，跳过代码围栏与空占位，归一化加相似度去重，每条保留来源小节与时间，统一插到自动质检附录之前。
- 场景用声明式 `ClosingSpec` 驱动：仅课程启用易错汇总与综合练习；会议继续走结构化 `actions.json`，培训的 FAQ/练习汇总保留扩展点但本轮不启用。
- 综合练习由 `Teacher.synthesize_exercise` 基于各节实际出现的 API 与报错生成，要求组合至少两节、只改一处、不编造输出；模型不可用、返回空或调用异常分别记为 `unavailable/empty/failed` 并降级为警告，不阻断成稿。
- `report.json` 新增 `section_closing`；笔记图片计数回写改用原子写。

### 练习作答—批改闭环（后端）

- 新增 `practice.py`：提交代码先过沙箱安全检查并真实运行，再由模型按题面判定 `correct/incorrect/uncertain`；**能运行不等于做对**，没有模型核对题意时返回 `uncertain`，不谎报通过。
- 编译/运行/超时错误归一化（去掉临时目录、文件名行号、十六进制地址）后，仅把稳定错误签名写入 `ProfileStore.pitfalls_hit`；纯模型点评只进提交历史，避免小作文污染画像。沙箱拦截与缺少 Go 工具链属于环境/策略问题，不计为学生错题。
- `submissions` 表增量迁移 `run_id/exercise_key/question/stdout/feedback/verdict/error_kind/pitfall_synced` 等列（旧库 `ALTER TABLE` 补列，不改动历史行），并新增按练习与最近提交的读取方法。
- 新增 `POST /practice/submit`（经 `TaskService.submit_exercise`），空代码返回 400；模型或归档异常降级为警告，不丢失提交结果。
- 新增 `exercises.py` 从笔记抽取“试一试/练习”题面与 Go 起始代码（围栏感知、按标题层级切分）；笔记页下方新增“动手练习”面板，可改代码、提交、查看真实输出/批改与本练习历史提交；历史经 `GET /practice/history` 与 `ClassMateClient` 读取。
- 桌面悬浮窗新增「练一题」入口：接入的 run 有笔记且笔记含练习时按钮才可用；点开「课伴 · 练习」小窗（与网页同一套 `question_for_display` 题面清洗与结果文案），可选题、改代码、重置、提交批改。提交走与网页/接口相同的 `TaskService.submit_exercise`，后台线程执行、主线程用 `after` 轮询取结果，崩在批改里也只显示“提交失败”并恢复按钮。
- 悬浮窗识别前台时把自身窗口与练习 Toplevel 当作“自己的窗口”，点击悬浮窗/练习窗不会再清掉已接入的 run；切换或丢掉 run 时自动关掉练习窗。
- 桌面助手可传入外部 Tk root（`root=`）并可关闭全局热键（`hotkey=None`），新增 `destroy()` 统一撤销 `after` 定时器、关闭练习窗并清理控件（自有 root 时销毁 root）。

### 笔记展示规则（网页与 Word 统一）

- 新增 `note_text.py` 作为唯一规则源：Go 代码围栏后紧跟 `figures/code_*.png` 时保留可复制代码、删代码截图；输出围栏后紧跟 `figures/run_*.png` 时删输出文本、保留结果截图；`go-change` 成对展示不动。只在渲染时处理，不改写 `note.md`，旧笔记无需重新生成。
- `rendering.render_note()` 与 `docx_export.parse_note()` 都调用该规则，网页与 Word 不再各判各的；Word 旧行为（丢代码文本、只留截图）改为与网页一致。
- 练习题面新增 `exercises.question_for_display()`：卡片里不再出现「运行结果：」空标签，也不再重复笔记里已经展示过的图片；存储的题面、练习 key 与提交历史不变。

### 前端重构：任务分页 + 笔记主舞台

- `ui/app.py` 由 1250 行单文件改为薄入口：主题、顶部运行选择与三个动作按钮、四个任务页（听课 / 练习 / 旁听 / 我的）分发。
- 新增 `ui/context.py`（`settings()` / `service()` 按环境快照给单例，避免 import 期把配置固化）、`ui/theme.py`（统一 token 与 `.st-key-*` 作用域样式，隐藏侧栏与 Deploy）、`ui/panels.py`、`ui/listen.py`、`ui/practice.py`、`ui/live.py`、`ui/me.py`。
- 听课页：左栏放视频、章节与本节掌握情况，笔记占主栏，助教改为按需抽屉；「动手练习」卡片不再折叠，提交批改直接可见，题面不重复笔记正文；「这条笔记哪里不对」留在主栏。
- 练习页跨 run 汇总题目；我的页集中能力状态、画像、笔记偏好、桌面助手与空间清理；处理新视频 / 片段笔记改为顶部按钮触发的对话框。
- 测试相应更新：旁听与桌面助手断言从侧栏改为任务页，导航从侧栏单选改为 tabs。

### 测试

- 全套由 240 项增至 306 项：新增长课汇总、ASR 场景分流、逐节代码策略、画像短语言名词边界、练习批改矩阵/存储迁移/HTTP 端点、练习题抽取等回归。
- 本轮新增笔记展示规则 10 项、Word 展示契约 2 项、练习题面展示 3 项、桌面练习窗 9 项与悬浮窗练习入口 1 项，全套 331 项通过（0 跳过）。
- 新增 `tests/conftest.py` 的会话级 `tk_root` fixture：所有 Tk 用例共用同一个隐藏根窗口，每个用例结束后清理其控件。逐个创建/销毁多个 `tk.Tk()` 在 Windows Tcl 上会偶发 `invalid command name tcl_findLibrary`，导致用例被静默跳过。

## 0.4.3 — 2026-12-14

这一版拆架构，不改产出的形状。四处重构都先证明“行为不变”，再动代码：课程笔记的逐节骨架逐字迁移（815 字符 `==` 为真），docx 输出与旧实现逐段对照一致，侧栏和悬浮窗拆分后控件计数逐项相等。

### 场景分化收进骨架

- `scenarios.py` 新增 `section_system_prompt` / `section_headings` / `section_comparison`：逐节路径不再只有课程骨架。课程版是原 `TEACHER_SYSTEM` 逐字迁移；会议、培训各补一套按段写纪要/写步骤的骨架。
- `prompts.TEACHER_SYSTEM` 删除，提示词只剩 `scenarios.py` 一个真源。
- `critic.review` 接受场景：必查小节来自场景；只有课程查“和已会语言的区别”；会议/培训不核对报错原文、不做画像引用核对，且这些检查不写进 `checks`（报告里的自动化项数按真实运行算）。
- 超过 `compact_note_max_seconds` 的长会议退回逐节时，不再提示“会被写成课堂笔记”，因为骨架已经跟着场景走。

### 报告与接口

- 新增 `reporting.py`：`pass` 判定、grounding 汇总、笔记模式、人工指标待办，从 `orchestrator._finalize` 抽出（115 → 100 行）。
- `api.py` 改成 `GET_ROUTES` / `POST_ROUTES` 两张表分发，`do_GET` 31 → 15 行，404 文案集中。

### 拆分

- `docx_export.py`：`parse_note()` 解析出 `Block` 列表，`render_blocks()` 只管排版。
- `ui/app.py`：`sidebar()` 155 → 22 行，拆成 `_sidebar_header` / `_sidebar_desktop_assistant` / `_sidebar_new_run` / `_sidebar_quick_run` / `_sidebar_history` / `_sidebar_archive` / `_sidebar_profile_editor` / `_sidebar_maintenance`。
- `desktop.py`：`FloatingAssistant._build()` 188 → 13 行，按 header/target/time_row/question/buttons/answer/status 七个区域装配，pack 顺序不变。
- `scanner.py`：`prepare_source()` 135 行拆成 `_local_source` / `_ytdlp_args` / `_run_ytdlp` / `_collect_download`。
- `live.py`：四处重复的“失败收尾”收成 `_fail_state`；模型加载抽成 `_load_asr_model`，失败时保留每一组设备的错误。

### 场景字段真正生效

- `wants_code=False` 以前只是场景文件里的一句注释，没有代码读它：会议里出现 Go 代码块仍会被执行、被渲染成图。现在会议/培训出现代码块直接判 `revise`，`_finalize` 的 `execute_code` / `render_figures` 都加了 `scenario.wants_code`。
- `note_supervisor` 的 `go_example` / `code_compact` 只在 `wants_code` 时进 `checks`；会议报告从 8 项降到 6 项，不再把恒真的检查算成“自动化通过”。
- `report.json` 新增 `scenario` / `scenario_label`；产物兜底名从写死的“课堂笔记”改成 `scenario.label`。
- 会议纪要的 `## 待办` 另存 `actions.json`（item / owner / due）。只认 checkbox 行，负责人或截止没写就保留模型写的「待确认」，不从正文里猜；课程和培训不生成这个文件。

### 修复

- `go run` 临时目录删除加了重试：Windows 上子进程刚退出仍持有句柄，`TemporaryDirectory.__exit__` 抛 `PermissionError` 会让整次运行失败。现在最多退避重试 4 次，最后静默放弃——留一个临时目录比丢一份笔记便宜。

### 测试

- 新增 `tests/test_section_scenario.py`（逐节路径用会议骨架跑通、`critic` 判定 pass）、`tests/test_desktop_build.py`（窗口区域装配后控件初始状态）、`tests/test_scanner_source.py`（本地字幕发现 + yt-dlp 参数两种开关组合）、`tests/test_live_state.py`（失败状态落盘 + 模型加载错误汇总）。
- `test_scenarios.py` 增 5 项：每个场景都有逐节骨架、会议/培训骨架不含课程小节、空骨架在构造时抛 `ValueError`。
- `test_critic_extra.py` 增 2 项：同一份会议骨架在 `MEETING` 下 pass、在 `COURSE` 下被判结构缺失——证明场景真的改变判定，不是换个名字。
- 全套 228 项，0 失败。

## 0.4.2 — 2026-12-08

这一版把“没懂”从页面里搬出来：不切回 ClassMate，也能在视频旁边按一下。比赛 demo 先删掉，等桌面助手在几个真实视频上跑顺再录。

### 桌面助手

- 新增 `classmate/desktop.py`：Windows 前台窗口标题/进程名、浏览器地址栏（`uiautomation`）、`RegisterHotKey` 全局热键、Tkinter 悬浮窗。
- 默认热键 `Ctrl+Alt+C`；`--hidden` 启动时隐藏，按热键呼出；`CLASSMATE_HOTKEY` 可改。
- 自动匹配 `data/videos/*/timeline.json`：BVID 优先，其次链接、标题、本地文件名；匹配结果显示在悬浮窗，接错可以手动改秒数。
- 悬浮窗按钮：`这里没懂`（只读当前段，写回 `note.md` / Word）、`打开笔记`、`为这个视频建笔记`（只对 B 站/YouTube 等视频链接显示）。
- UI 侧栏新增“桌面助手 · 全局热键”：查看运行状态、当前识别窗口、已接入 run，支持启动/停止。
- `start.ps1` 默认启动桌面助手（`-NoDesktop` 可跳过），`stop.ps1` 一起停；`setup.ps1` 优先用 Python 3.12 建 venv，避开打包运行时没有 Tcl/Tk 的问题。
- `ui_state.json`：视频页点章节/精确跳转时写入最后定位，桌面助手读它；`st.video` 仍不提供实时播放秒数。

### 测试

- 新增 `tests/test_desktop.py`：热键解析、BVID/链接/标题/本地文件名匹配、多 run 优先 BVID、`ui_state` 回退、悬浮窗接入 seeded run。
- 新增 `scripts/desktop_smoke.py`：用 3 个 seeded run（B 站 URL、本地播放器、标题匹配）跑桌面匹配 + 段落定位 + 状态回写。
- `tests/test_ui_running.py` 增加“侧栏桌面助手运行状态”：真实进程存活时显示“运行中 / 停止桌面助手 / 已接入标题”。
- 真实 60 秒英文课程片段实测：强制 `language=zh` 会把整段翻成中文，开头还有一句幻觉；改成 `auto` 后转写完整。新增 `CLASSMATE_ASR_LANGUAGE`（默认 `auto`），显式 `zh` 才带 Go 热词，`en` 不带中文提示。
- 真实 12 分钟 p15 实测：CPU + large-v3 转 60 秒要 153 秒，整段约 30 分钟；装 `requirements-asr-gpu.txt` 后 CUDA + large-v3 整段 708 秒音频只要 159.8 秒（含 56 秒模型加载和语言检测，2 分 40 秒），36 条转写、6 个章节；同一网络整段下载 5.4 秒，合计约 165 秒。新增 `CLASSMATE_ASR_DEVICE=auto` / `CLASSMATE_ASR_COMPUTE_TYPE=auto`，GPU 失败自动回退 CPU。
- 全套 143 项；Python 3.12 下全部通过；Python 3.13 下 142 通过、1 项因无 Tcl/Tk 跳过。
- 实测 `Ctrl+Alt+C` 可呼出/收起隐藏的悬浮窗；`start.ps1` 全栈启动、`stop.ps1` 停止均跑通。

## 0.4.1 — 2026-12-08

这一版修的是“没懂”的单位：不是整节课，也不是一节标题，而是视频里具体的一段字幕。

### 逐段没懂

- 新增 `classmate/segment_help.py`：按当前 `t` 从 `sections.json` 找到所属节，取这一节或播放点前后 100 秒的字幕；面板先显示 `MM:SS–MM:SS`，让用户知道模型会读哪一段。
- 新增 `SEGMENT_HELP_SYSTEM` / `segment_help_user_prompt`：输出“这一段在讲什么 / 你卡在哪 / 一句话 / 例子 / 补丁”，并明确要求所有结论能对回这个时间范围。
- 视频页左栏新增“这段没懂 · 让助教看这一段”；中间栏出现面板，显示当前时间、只读范围、字幕摘录、问题输入和回答。
- 回答写入 `patches.md`，并追加到 `note.md` 的“我卡住的地方（补丁）”；已有 `note.docx` 自动刷新。抽出的 `classmate/patches.py` 同时给旁听和逐段路径用，避免两套补丁格式。
- 左栏新增“精确到秒”输入框：`st.video` 不上报播放秒数，想精确到某一秒时，先暂停再填，或点章节定位。

### 测试

- 新增 `tests/test_segment_help.py`：段落定位、切到下一节、补丁写回 note、缺少 sections.json 的错误、没有 note 时只写 patches。
- `tests/test_ui_running.py` 增加“段落面板能打开并显示正确时间范围”。
- 全套 `pytest` 通过（124 项）。

## 0.4.0 — 2026-12-08

这一版只做两件事：把“不用贴链接”的旁听路径修通，以及让缓存自己消失。

### 旁听：从“能录”到“能出笔记”

- `live.build_note` 之前调用 `compact_teacher_user_prompt(transcript=..., duration_label=...)`，但那个函数的签名是分节版，多传两个不存在的参数、少传四个必填参数，录完音必抛 `TypeError`。现在改用 `plain_note_user_prompt`，live 路径第一次真正能出 `note.md` / `note.docx`。
- `live run` 支持 `--stop-file`：UI 写一个 `STOP` 文件，子进程每秒检查，收完当前段再出笔记。不再靠 `taskkill` 丢最后一段。
- 新增 `live.explain_last`：按“这里没懂”时取最近三段转写，生成“一句话 / 例子 / 坑 / 补丁”，追加到 `patches.md`，并同步写进 `note.md`；已存在的 `note.docx` 会一起刷新。
- UI 侧栏新增“模式：视频笔记 / 旁听”。旁听页有红点、段数、最近转写、“这里没懂”、“停止并出笔记”、笔记/Word 下载和补丁列表。
- 新增 `runner.start_live_job` / `live_status` / `stop_live_job`：live 作为独立子进程跑，Streamlit rerun 不会把音频句柄带崩。
- `cmd_live` 不再让异常直接冒泡：出笔记失败会打印 `LIVE NOTE FAILED: ...` 并返回 1，UI 能在日志里看到原因。

### 空间：只删能重建的东西

- 新增 `classmate.maintenance`：`cleanup_intermediates`、`cleanup_workspace`、`cleanup_after_run`、`workspace_summary`。
- 每次成功出笔记后自动清理：候选帧、重抽帧、临时片段、旧下载、旧日志、旧 job 记录、`.bak-*`。最近 3 次运行保留候选帧和下载视频，播放器和“为什么丢这张图”还能用。
- 永不自动删除：`note.md`、`note.docx`、`images/`、`figures/`、`timeline.json`、`curation.json`、`approved_frames.json`、`report.json`、`run.json`、`data/models/`、`learner.json`。
- CLI 新增 `classmate clean --dry-run` / `--keep-runs N` / `--json`；UI 侧栏新增“空间清理 · 不碰笔记”。
- `report.json` 多一个 `cleanup` 字段，记录这次释放了多少、删了哪些路径。

### 笔记：Word 里的代码重新变成可复制文本

- v0.3 的 `docx_export` 在代码块后面发现 `figures/code_*.png` 时，只打印图、不打印代码。结果 Word 里没有一行能复制、能搜索的代码。现在代码块始终以文本写入；同一段代码的渲染图在 Word 里跳过，避免同一段代码出现两次。截图仍然照常保留。
- 新增回归测试 `tests/test_docx_code.py`，直接断言 `for i := 0` 出现在 `note.docx` 的段落文本里。

### 测试

- 新增 `tests/test_live_note.py`：空转写拒绝、正常出笔记、补丁写进 `note.md`、STOP 文件检测。
- 新增 `tests/test_cleanup.py`：保留笔记/图片、只清旧运行的帧和下载、dry-run 不删。
- `tests/test_runner.py` 增加 live 命令拼装和 `live_status` 读取。
- 新增 `tests/test_docx_code.py`：Word 里代码必须是可复制文本，代码图不重复占版面。
- 全套 `pytest` 通过（118 项）。

## 0.3.0 — 2026-12-03

上一版笔记被否：一堆术语挤成一坨，看不出先学哪个；五节内容只有一张图；跑一次要 40 分钟。这一版把结构、图和速度一起重做。

### 笔记结构：一技一节

原来按"关键概念 / 怎么写 / 怎么用 / 易错点"分块，结果是把三种循环写法揉进一段话，读者要先自己拆。现在按**课上的顺序，每种做法一节**：

```
## 1. 写三段式标准 for 循环
什么时候用：……
（代码，5-10 行）
（图，由这段代码渲染）
技巧：…… 
```

- 每节先说"什么时候用"，再给代码。先知道解决什么问题，再看它长什么样。
- 代码块限 15 行，一个块只演示一种写法。上一版 29 行的块被质检打回，但真正的问题是它根本不该存在。
- 提示词明令禁止"初始化语句/后置语句/作用域仅限循环内部"这类语法书腔，改成"开头写一次、中间判断、每轮结尾更新""出了这个循环就用不了"。

### 图：一节一张

`figures.py` 从"最多 2 张"改成"每个代码块一张，最多 6 张"，图标题取所在小节的标题，所以图和上面那行字说的是同一件事。上一版五节配一张 39 行的长图。

### 速度：关掉深度思考

实测同一个请求：

| | 首 token | 全篇完成 |
|---|---|---|
| thinking 默认（开） | 121 秒 | 135 秒 |
| `thinking: {"type":"disabled"}` | 2.4 秒 | 30 秒 |

写笔记是从字幕里抽结构，不是推理题，那 121 秒买不到任何东西。现在 `disable_thinking` 默认开，可用 `CLASSMATE_DISABLE_THINKING=false` 关掉。

### 端到端

| | 0.2.0 | 0.3.0 |
|---|---|---|
| 15 分钟课总耗时 | 7 分 4 秒 | 4 分 44 秒 |
| 其中生成 | 约 4 分钟 | 约 30 秒 |
| 成本 | 0.5052 元 | 0.1339 元 |
| 输出 token | 14735 | 2344 |
| 图 | 1 张 | 5 张 |
| 质检 | revise | pass |

剩下的 4 分钟几乎全是本地转写（faster-whisper small，CPU）。要再快只能上 GPU 或换更小的模型。

### Word

- `##` 现在是真 Heading 2，导航窗格能折叠。
- 图宽 4.7 英寸、高上限 5.2 英寸，一节连同代码图和技巧落在一页里，不会出现"标题在上一页、图在下一页"。
- "什么时候用"那段设了 keep_with_next，永远跟着它的图走。
- 代码块固定 13pt 行距（继承正文 1.55 倍会把 10 行代码撑成半页）。

### 其他修正

- `normalize_compact_note` 不再把 `##` 降级成加粗——那是上一版把结构压平的元凶。
- `live.build_note` 和 `regen_from_transcript.py` 调用了不存在的 `OpenAICompatibleClient.for_text`，已修。
- 新增 `scripts/stream_note.py`：流式生成，边写边打进度，不再出现"看起来卡死"。
- 新增 `scripts/regen_from_transcript.py`：已有字幕时跳过下载和转写，只重写笔记。
## 0.2.0 — 2026-12-03

上一版被实测否掉：15 分钟的课只跑了 3 分钟，两张截图没用，笔记是流水账，只有 md 没有 Word，还慢。这一版按这五条逐条改，并加了一条新的输入方式。

### 改了什么

- **笔记改成 Word**：新增 `docx_export.py`，`note.md` 之外同时产出 `note.docx`。标题、加粗小节、代码块（灰底等宽）、引用都有样式。45 分钟以上的课，Word 是唯一能直接看的形式。
- **笔记不再写流水账**：`COMPACT_TEACHER_SYSTEM` 重写为"复盘笔记"定位——不复述"老师讲了什么"，每句都要独立成立；15 分钟的课落 2–4 个知识点，不是按时间轴记流水。实测同一节课，笔记从"讲了 for、讲了 sum"变成覆盖三种循环形态 + 边界条件 + 四条易错点 + 带自检标准的练习。
- **不再截视频画面**：`capture_frames` 默认关闭。截图这条路本身是错的——一帧模糊的板书既不清晰也不可检索，还得让视觉模型逐张审。现在 0 张截图。
- **图改成渲染**：新增 `figures.py`，把笔记自己的代码块渲染成 PNG（Pygments 高亮、行号、中文注释），插在代码块上方。图和正文不可能互相矛盾，因为图是从正文生成的。代码块保留在下面，方便复制。
- **速度**：15 分钟课从"3 分钟切片花 10 分钟"变成"整节 7 分钟"（424 秒）。省掉的是抽帧 + 逐张审图，那一步原来吃掉 7 分钟。
- **成本**：整节 0.4715 元 / 2 次调用。上一版 3 分钟切片 0.4974 元 / 4 次调用——跑得更少反而更贵。
- **质检不再冤杀**：`note_supervisor` 的固定标签从 7 个收到 3 个（一句话/易错/练习），新增 `MIN_BOLD_SECTIONS`；代码行数上限 22 → 45，字符 1000 → 2000。原来"覆盖五种 for 写法"的笔记会因为 29 行被判超长，白花一次 revise 调用。
- **术语不再转嫁不确定性**：提示词改为直接用正确术语，禁止"（转写可能有误，疑为…）"。读者不需要知道录音质量。
- **热词**：`whisper_hotwords` 注入 `initial_prompt`，Go 术语（goroutine、切片、map、defer）不再被听成"够程""切骗"。
- **不靠链接也能听**：新增 `classmate live`。抓系统环回（WASAPI loopback），不碰麦克风，边听边切片转写，Ctrl+C 停止后直接出 `note.md` + `note.docx`，和链接路径同一套提示词、同一道质检。音频不出本机，只有文字发给模型。

### 踩过的坑（都写在代码注释里）

- `pyaudiowpatch` 在这台机器上能打开环回流但 `read()` 永久阻塞、零样本，换 `soundcard` 才有真实帧。
- `soundcard.get_microphone("耳机 (N8)", include_loopback=True)` 返回的是同名**麦克风**——名字一模一样，只有 `isloopback` 字段不同。录到的是 -82dB 房间底噪，看着像"课上没人说话"。必须显式过滤 `isloopback=True`。
- `winsound.PlaySound` 在子线程里静音，必须主线程 + `SND_ASYNC`。
- `@dataclass(slots=True)` 下类属性变成 member_descriptor，`from_env` 里引用会 `AttributeError`。

### 实测

| | 0.1.3（3 分钟切片） | 0.2.0（整节 15 分钟） |
|---|---|---|
| 耗时 | 10 分 16 秒 | 7 分 4 秒 |
| 成本 | 0.4974 元 | 0.4715 元 |
| 调用 | 4 次 | 2 次 |
| 图 | 2 张截图（判为无用） | 代码渲染图 |
| 交付 | note.md | note.md + note.docx |
## 0.1.3 — 2026-12-03

从“一次性笔记打印机”到“记得住你的辅导者”。核心不是加了记忆，是加了**一条可撤销的、用人话写的、带出处的偏好**。

### Added

- **档案层 `classmate/archive.py`**（SQLite，WAL）：`videos` / `sections` / `concepts` / `pitfalls` / `submissions` / `feedback` / `style_rules` / `events`。库坏掉时全部方法返回空，一节课照跑，只是没有记忆。
- **反馈入口**（笔记页底部）：选维度（排版/语气/深浅/重点/篇幅/配图/节奏/其他）→ 写想改成什么样 → 可选“定成长期规则”。写完立刻影响下一节生成，不用等确认。
- **“我理解的你”面板**（侧栏）：列出每条规则是“待确认 / 已生效”，可一键定成规则或撤掉。规则文本就是你打的字，没有经过模型改写。
- **生成时注入**：`orchestrator._style_context()` 取最近反馈 + 生效规则 + 相关坑，压成几行塞进教师提示词；长版（分节）和紧凑版（一次成稿）都接。
- **懂了 / 没懂 回写档案**：`concepts` 表记 `learned` / `confused`，下一次生成知道哪些要少讲、哪些要补。
- `scripts/demo_style_loop.py`：用临时库打印“注入 prompt 的那一段”，改完档案代码跑一遍就知道有没有断。

### Fixed

- **空档案会往 prompt 里塞一句占位提示**（“还没有积累到可用的学习档案，按默认风格写。”）。这句话对人有用，对模型是噪音，会让它开始表演“我记得你”。现在生成路径传 `placeholder=False`，空档案时提示词与没有档案时逐字节相同，有测试守着。

### Tests

- 新增 `test_archive.py`（16 项）与 `test_style_loop.py`（5 项）：抱怨原话逐字进 prompt、空档案不改一字、pending 不进切片、课程规则不串课、长版与紧凑版都带同一段。
- 全量 104 项通过。

### Known gaps

- 豆包模型仍未开通，**没有一次真实模型下的教学验证**；以上全部是本地测试与可复现脚本的证据。
- 自动归纳规则、复习调度、`learner.json` 与档案合并，均未做。

## 0.1.2 — 2026-12-03

接真实火山方舟端点时暴露的两个问题，都跟“以为已经通了”有关。

### Fixed

- **`/api/v3` 端点被拼成 `/api/v3/v1/chat/completions`**：`_endpoint()` 只认以 `/v1` 结尾的 base，于是文档推荐的豆包地址直接 404，且响应体为空，看起来像模型不存在。现在用 `v VERSION` 正则判断，`/api/v3`、`/v1`、无版本号三种都能拼对。
- 错误体为空时，`LLMError` 只有一句 `LLM HTTP 404: `，看不出是路径问题还是模型问题。现在会把响应体带出来（方舟会返回 `ModelNotOpen` 或 `InvalidEndpointOrModel.NotFound`）。

### Added

- **每次运行的 token 记账**：`OpenAICompatibleClient` 累计 provider 返回的 `usage`，`Orchestrator._token_usage()` 合并文本与视觉两个客户端，`report.json` 和 `run.json` 写入 `token_usage`（含 `prompt_tokens` / `completion_tokens` / `total_tokens` / `calls` / `estimated_cost_cny`）。
- 价格可配：`CLASSMATE_PRICE_INPUT` / `CLASSMATE_PRICE_OUTPUT`，默认 6 / 30 元每百万 tokens（Doubao Seed 2.1 pro 标价）。换模型时改这两项，估算才准。
- `estimated_cost_cny` 明确是**标价算术**，不含缓存命中、免费额度、阶梯价。

### Tests

- 新增 `test_llm_endpoint.py`：6 组 base URL 的路径拼接、真实请求 URL 断言、视觉客户端路径。
- 新增 `test_usage_metering.py`：跨调用累计、provider 不返回 usage 时只计次不造数、脏数据忽略、文本+视觉合并计价、无视觉客户端时正常。

## 0.1.1 — 2026-12-03

这轮是评审后的修复，重点是把“核心差异点”从纸面接通，并把几个会误判的算法换掉。

### Added

- 独立视觉端点：`CLASSMATE_VISION_BASE_URL` / `CLASSMATE_VISION_API_KEY`，空值回退文本端点。文本留本地 bridge、视觉走豆包（火山方舟）成为一条配置，不是改代码。
- `classmate doctor --probe-vision`：生成一张写着 `CLASSMATE 2026` 的图发给视觉模型，能读出来才算接通。
- 讲师直接看图：配置视觉模型后，Teacher 的 prompt 附带待引用截图本体（最多 3 张），图注基于真实画面而不是审核员转述。
- 图注语义核对：Critic 在视觉可用时逐图判断图注与画面是否一致，并在 `checks.images_match_mode` 标 `vlm`；不可用时标 `heuristic` 并写警告，不再让 0.18 的字符重合冒充语义检查。
- 后台任务：新增 `classmate/runner.py`，UI 用子进程跑流水线，轮询 `run.json` + 日志，支持取消；关浏览器不再中断任务。
- 画像概念归一：`normalize_concept` 把“05:30 什么是 map”这类标题压成一个概念词再写入 `learned_concepts`。
- 时间戳不确定性：场景抽帧 pts 数与文件数不一致时，`FrameCandidate.timestamp_uncertain=True` 并在报告警告，不再默默按均匀分布编时间。

### Changed

- 判重从“只和上一张保留帧比”改为“和全部已保留帧比”，并用 OCR 文本相似度作主证据。实测发现：版式相同但内容不同的两张幻灯片，16×16 灰度平均差只有 3.3，dHash 只差 1 位——纯视觉指纹无法区分“同一页回切”和“新的一页”，必须先 OCR 再判重。
- 判重像素兜底从 16×16 改为 64×64：同一页加两行新字在 16×16 上只差 0.01，会被误杀；64×64 上是 1.58，能保住。
- `check_errors_are_real` 不再整行跳过含“原因/改法”的句子：切掉解释部分后，错误原文仍要能在字幕/OCR/画像里找到。
- Critic 报告显式写出 6 项声明检查里只有 5 项自动执行，`no_spoiler_beyond_section` 未自动化。
- Go 画像服务接受并规范化 `confused_concepts`，与 Python 端 schema 对齐。
- 删除 `profile_service/main.go` 末尾的 `var _ = fmt.Sprintf` 残留。

### Tests

- 新增 `test_dedupe_global.py`：真实画图验证 A→B→A 判重、同版式不同页不误杀、同页续写保留。
- 新增 `test_vision_wiring.py`：用 httpx MockTransport 检查真实请求负载里的 model、image_url、data URI 和 JSON 契约。
- 新增 `test_error_grounding_strict.py`、`test_runner.py`。
- 全量：`pytest` 68 passed；`go test ./...`、`go vet ./...` 通过。
- 手动验证后台任务：启动 → 3 秒内 `running → failed`，错误写进 `run.json`，日志可读。

### Still not done

- 本机没有视觉模型 key，VLM 审图质量、配图有用率、误杀率仍未实测。通路和载荷已验证，效果未验证。
- `no_spoiler_beyond_section` 仍未实现。
- 1 小时长视频未测。

## 0.1.0 — 2026-12-02

### Added

- End-to-end Python pipeline: local video / Bilibili URL, subtitle parsing, ASR fallback, sectioning, frame extraction, prefilter, dedupe, curation, retry, teacher generation, critic, note/timeline/report.
- Evidence-graded visual review: `vlm`, `ocr_text`, `local_cv`, `prefilter`, `unreviewed`.
- Bounded retry state machine with per-frame cap and global budget.
- Go learner profile service with atomic JSON writes and HTTP API.
- Streamlit three-column UI: video, timestamped note, chat, approved/rejected frames, understood/confused feedback.
- Windows launchers: `setup.bat`, `start.bat`, `stop.bat`, `doctor.bat`.
- Strict quality checks: code compilation, grounded error strings, image path whitelist, AI boilerplate blacklist, learner profile reference.
- Tests: unit tests, Go tests, synthetic-video offline pipeline, real-model live smoke, verification script.
- Documentation: architecture, quality measurement, invention record, original source docs.

### Added this revision

- Code-to-image renderer (`classmate/code_image.py`, `scripts/render_code_image.py`) using Pygments + Pillow, with CJK-capable fonts and baseline-correct punctuation.
- Process screenshot compositor (`scripts/compose_process_image.py`) for stitching multiple teaching frames into one labelled image.
- Clean self-contained note exporter (`scripts/export_clean_note.py`).
- This revision removes the unrelated first map screenshot, replaces the separate definition/usage frames with one stitched process image, and renders the note code block as a PNG while keeping `code/map_demo.go` copyable.
- Added regression tests for code rendering, code-block extraction, and process compositing.

### Known limitations

- No vision model is configured in the current environment; fallback local CV cannot judge visual semantics.
- Image usefulness, false-kill rate and user satisfaction are intentionally left for human measurement.
- `no_spoiler_beyond_section` needs a course catalog and is reported as `null`.
- Bilibili may require cookies; ASR requires optional `faster-whisper` and model download.
- Closing a browser tab is not a reliable process-exit signal; use `stop.bat`.
- The real 1-hour processing-time target is not measured yet.

### Fixed during development

- Windows non-ASCII paths for OpenCV image read/write.
- BOM-free Go module and Python project files.
- Go mux routes compatible across Go versions.
- First-section failure stops the run instead of emitting a silently incomplete note.
- Real text-model smoke test reached a generated, critic-passing section.
- HTML rendering now uses an allowlist sanitizer, with direct regression tests for timestamp chat links.
- Release packaging now excludes runtime data, local profiles, and user-provided source plans, writes a default learner profile, and audits the resulting archive for secrets and private profile values.
- Fixed Bilibili/Yt-DLP merging by passing the full FFmpeg executable path, and forced UTF-8 output for readable logs.
- Pinned PyAV to 15.x because faster-whisper 1.2.x is incompatible with PyAV 19's removed `metadata_errors` argument.
- Bright slide/editor screenshots are no longer dropped as blank when their average brightness is high; prefilter now also checks edge density.
- Critic now grounds errors against learner pitfalls, ignores negated "no error" prose, skips error-output blocks mislabeled as Go, and does not fail context-dependent Go fragments for omitted variables/imports.
- Teacher prompt now requires error/output blocks to use `text` fences instead of `go` fences.
- Added compact whole-video notes for videos up to 30 minutes: one H1, no TOC, sections for one-line summary, usage, mnemonic, pitfalls, and a short exercise.
- Added bounded `NoteSupervisor` checks for title/labels/code/images/length/learner profile, with at most one repair and a deterministic image fallback.
- Compact mode reduced the same 8-minute Bilibili run from 362s to 224s and from a long multi-section note to a ~1300-character recap.
- Fixed image parsing when alt text contains `[` or `]`.
- Added fixed type-reading section for Go maps (`map[K]V`: key type vs value type, comparable keys, swappable value types) and a code-length cap.
- Added `classmate quick` and UI quick-clip mode for 1–15 minute windows, with Bilibili partial download and FFmpeg local clipping; quick mode uses ASR beam 1.
- Fixed static preview image inlining so approved screenshots render in the delivered HTML instead of being escaped as text.


