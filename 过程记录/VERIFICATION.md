# ClassMate v0.1 验证记录

日期：2026-12-02  
环境：Windows，Python 3.12.10，Go 1.27.4，Streamlit 1.68.0，RapidOCR 1.4.4，OpenCV 5.1.0，imageio-ffmpeg 0.8.2，yt-dlp 2026.11.23。  
文本模型：CSGClaw 本地 bridge，模型 `deepseek-v4.1-flash-1017`。  
视觉模型：**未配置**。

## 1. 自动测试

```text
pytest -q                         41 passed (venv; bare python skips UI smoke if streamlit is missing)
go test ./...                     ok
go vet ./...                      ok
python scripts/verify.py --offline ok=true
```

`verify.py` 实际跑过：

- Python 单测
- Go 画像服务测试
- 合成视频生成
- `classmate doctor --json`

报告：`artifacts/verification_report.json`。

## 2. 环境与依赖检查

```json
{
  "ffmpeg": true,
  "yt_dlp": true,
  "opencv": true,
  "streamlit": true,
  "go": true,
  "rapidocr": true,
  "faster_whisper": false,
  "llm": true,
  "profile_service": false
}
```

`profile_service=false` 只是因为 `verify.py` 运行时没有启动 Go 服务；单独启动后已实测 `GET /health`、`GET /profile`、`POST /profile/concepts`、`POST /profile/pitfalls` 正常。`verify.py` 在裸 `python` 下会自动切换到 `.venv` 重跑，避免解释器不一致。

## 3. 真实模型 smoke test

命令：

```powershell
.venv\Scripts\python.exe scripts\live_smoke.py
```

实际结果：

- 合成视频 16 秒，4 张候选帧。
- 4 张帧进入审图，`review_mode=local_cv`。
- RapidOCR 识别到标题、代码、`panic: index out of range` 等文本。
- 生成 1 节 Markdown，真实文本模型输出。
- Critic：1/1 通过；结构、Go 编译、报错原文、图注、AI 腔、画像引用均为 true。
- `no_spoiler_beyond_section` 为 null，原因是缺少课程目录（报告已警告）。
- `quality_status=pass`（仅代表自动质检通过，不代表人工配图有用率）。

样例：

```text
artifacts/samples/real_model_note_final.md
artifacts/samples/real_model_report_final.json
artifacts/samples/real_model_curation_final.json
artifacts/samples/real_model_timeline_final.json
```

## 4. UI smoke test

- `streamlit.testing.v1.AppTest`：空状态渲染通过。
- `start.ps1 -NoBrowser` 实机启动：profile health=true，Streamlit health=true。
- Edge 实机渲染：三栏、章节、笔记、图片、审图痕迹、自动质检面板均出现。
- `?run=live_smoke&t=5`：当前时间从 `00:00` 变为 `00:05`，时间戳参数生效。
- 点击“懂了”：通过 Go 画像服务写入 `learned_concepts`，页面显示成功提示。测试概念已在交付前从 `learner.json` 移除。
- 合成视频使用 OpenCV `mp4v` 编码，浏览器提示“无法播放媒体”；真实 H.264 视频预期可播放。FFmpeg 场景抽帧路径已安装但本次 UI 仍使用旧 mp4v fixture。
- 发现并修复了 UI 助教文案问号乱码、长时间戳不可点击、`verify ok` 误导、CORS `*`、start.ps1 假成功等问题。

静态预览：

```text
artifacts/ui_test/preview.html
artifacts/ui_test/preview_screenshot.png
```

## 5. 独立复核

第一轮复核（已完成并修复）：

```text
artifacts/reviews/engineering_review.md
artifacts/reviews/independent_qa.md
```

第一轮发现的 P1：retry 帧 basename 冲突、retry 证据丢失、approved 为空时图片 fail-open、Critic 报错段落绕过、UI 问号乱码、verify 环境误报等。制作方已修复并补回归测试。

第二轮复核报告（如已生成）：

```text
artifacts/reviews/engineering_review_round2.md
artifacts/reviews/independent_qa_round2.md
```

## 6. 没有验证的东西（必须说明）

| 项目 | 状态 |
|---|---|
| 真实 B 站视频下载/字幕 | 未用真实链接验证；yt-dlp 已安装，可能需要 cookies |
| 1 小时真实课程视频处理时长 | 未测，不写数字 |
| VLM 语义审图 | 未配置，未测 |
| 配图有用率 / 误杀率 | 未人工测量 |
| faster-whisper 无字幕转写 | 未安装、未测；仅代码路径存在 |
| `no_spoiler_beyond_section` | 未实现可靠判断，报告为 null |
| 关闭浏览器标签自动退出 | 不可靠，使用 stop.bat / 启动窗口 |
| 真实用户测试 | 未做 |

## 7. 结论

可运行原型已经成立：

```text
本地视频 + 字幕
  → 抽帧/预筛/OCR
  → 审核状态机
  → 真实文本模型写笔记
  → 程序化质检
  → note.md + timeline.json + report.json
  → Streamlit 时间戳/审图/画像闭环
```

但“配图有用率 70%/85%”这类指标没有被伪造，必须接入真实 VLM、固定测试视频和人工审核后才能写。


## 8. 最终独立 QA

最终独立 QA：**PASS**。报告：`artifacts/reviews/final_qa.md`。B1-B4 与 P1-1 均通过；允许作为本机可信原型交付。残余风险仍包括 VLM 未配置、人工配图指标未测、faster-whisper 未安装、真实 B 站/1 小时视频未测。

## 9. 交付前收尾（2026-12-02）

本轮只处理发布前的隐私与渲染安全收尾，不改变 v0.1 的模型和流水线能力。

- HTML 清洗改为严格标签/属性白名单：只保留渲染器需要的 `a`、`img`、`span`，拒绝脚本、事件属性、危险 URL 和非白名单 class。
- `chat_link` 移到 `classmate.utils`，新增直接回归测试，确保模型文本被转义、时间戳链接正常生成、`run_id` 不能逃逸 href 属性。
- 笔记渲染移到 `classmate/rendering.py`，新增代码块保留、目录穿越拦截、本地图片 data URI 回归测试。
- 新增 `scripts/package_release.py`：排除 `.env`、`data/`、`artifacts/`、`.venv`、浏览器配置、缓存、编译产物、本地画像和用户原始方案目录；发布包里的 `learner.json` 固定替换为默认画像。
- 发布包构建后自动审计：检查私密文件、疑似密钥、默认画像、本地画像中的姓名/课程名和 zip 条目一致性。
- 本轮自测：`.venv` 下 pytest 41 passed；`go test ./...`、`go vet ./...` 通过；`scripts/verify.py --offline` 返回 `ok=true`。
- 新发布包：`dist/ClassMate-v0.1.0.zip`，60 个文件，约 111 KB；包内无 `.env`、cookies、浏览器 profile、运行数据、编译 exe 或本地画像。

这不是新的独立 QA 结论。原有独立 QA 的 **PASS（本机可信原型）** 仍针对 v0.1 主体；本轮是交付前自测和隐私收尾。

## 10. 真实 B 站端到端 smoke（2026-12-02）

测试链接：

```text
https://www.bilibili.com/video/BV14Cetz4E43?t=486.4&p=7
```

实际视频：`8小时带你快速入门Go语言 p07 7.map`，时长 8:15。

最终运行：`data/videos/bili_BV14Cetz4E43_p7_final/`

结果：

- yt-dlp 下载视频和音频，FFmpeg 正确合并为一个 MP4。
- B 站公开字幕需要登录，本次没有 cookies；改用本地 `faster-whisper small` 转写，得到 16 条字幕 cues。
- 8 张候选帧，预筛/去重/OCR 后保留 3 张，丢弃 5 张。
- 切成 4 节，真实文本模型生成 4 节笔记。
- 自动质检 4/4 通过，`quality_status=pass`。
- 全流程耗时 362.18 秒（不含人工看图）。
- UI 实机打开该 run：视频、章节、3 张审核图、时间戳笔记和自动质检面板均正常显示。

本轮实测发现并修复：

1. yt-dlp 的 `--ffmpeg-location` 只传目录时找不到版本化 FFmpeg 可执行文件，导致只下载音视频分离文件；改为传完整路径后正常合并。
2. `faster-whisper 1.2.x` 与 PyAV 19 不兼容（`metadata_errors` 参数已被移除）；requirements 固定 `av>=15,<16`，doctor 也会报告版本兼容性。
3. 白底代码编辑器截图的平均亮度约 245-249，旧阈值 `>238` 会误杀；现在结合边缘密度，只丢弃接近纯黑/纯白且没有版面内容的帧。
4. Critic 的几类误判：把 Go 错误输出当代码编译、给 Go 片段强行加未使用的 `fmt` 导入、把“没有报错/不报错”的句子当报错、未把画像 pitfalls 作为证据。均已修复并补回归测试。
5. yt-dlp 日志按 UTF-8 输出，正常 merge 日志不再塞进笔记警告。

仍需人工确认：3 张保留图到底对学习有没有用，必须人工看图；当前没有 VLM，不能把 OCR/CV 规则说成多模态审图。

## 11. 紧凑课堂笔记与有界自我迭代（2026-12-03）

针对“笔记太长、抓不住重点、8 分钟视频等太久”的问题，新增紧凑模式：

- 默认对 30 分钟以内视频只生成一份整课笔记，不再按 4 个小节各写一套长结构。
- 输出只允许一个一级标题，例如 `# Go 语言 map 课堂笔记`，禁止目录和二级标题。
- 正文固定为：一句话、怎么写、怎么用、口诀、易错点、30 秒练习。
- 目标长度 300–3000 个非空白字符；本次真实视频约 1317 字。
- 新增 `classmate/note_supervisor.py`：检查标题数量、必备标签、代码编译、图片、长度、AI 套话和画像引用。
- 自我迭代最多 1 轮；若仍不过，保留评分最高的版本并标记 `needs_review`，不无限循环。
- 如果模型漏图，Supervisor 会从已审核图片里确定性地补 1 张，避免“有图没用”。

同一 B 站视频最终结果：

- 链接：`https://www.bilibili.com/video/BV14Cetz4E43?t=486.4&p=7`
- 最终 run：`data/videos/bili_p7_compact_final5/`
- 紧凑笔记：1/1 通过，3 张图保留，约 1317 字，Supervisor 首轮即通过，修订 0 轮。
- 全流程耗时 223.60 秒；同一视频使用本地字幕复跑 76.03 秒。
- 旧分段模式同链接耗时 362.18 秒，最终通过但笔记明显更长；紧凑模式减少约 38% 首轮耗时。
- 修正了图片 alt 文本含 `[` `]` 时正则匹配不到图片的问题。
- 测试：pytest 40 passed；Go test/vet 通过；离线 verify `ok=true`。

仍需人工确认：口诀是否真的好记、笔记是否真的符合个人学习习惯、3 张图是否对学习有用；当前没有 VLM，不能把 OCR/CV 规则说成多模态审图。

## 12. 类型说明、图片预览、快速片段（2026-12-03）

本轮针对真实使用反馈继续修：

- 笔记新增固定 `**类型怎么读**`：例如 `map[int]string` 的 `int` 是键类型、`string` 是值类型；键必须可比较，值可换成 `float64`、`[]string`、结构体等。
- 代码块限制为 8–16 行、总计不超过 1000 字符；Supervisor 新增 `code_compact` 检查，避免代码把字数撑爆。
- 修复 `scripts/export_preview.py` 的图片内联顺序：以前先把 `<figure>` 插入再做 HTML 转义，图片会被转义成文本；现在先生成 base64 图片标签，再转义正文，最后恢复图片标签。
- 修复图片 alt 含 `[` `]` 时正则匹配不到的问题。
- 新增 `classmate quick`：本地视频用 FFmpeg 切片，B 站链接用 yt-dlp `--download-sections`，只处理当前片段；quick 模式内部 ASR beam 固定为 1。
- UI 侧边栏新增“快速片段笔记”，可输入视频/链接、开始时间和 1–15 分钟。

实测结果：

- B 站链接 04:30 起 2 分钟片段：`data/videos/bili_p7_quick_url2/`，全流程 53.12 秒，自动质检通过，约 1242 字，2 张图。
- 本地同片段：65.81 秒，自动质检通过，约 1133 字，2 张图。
- 整段紧凑模式：`data/videos/bili_p7_compact_final5/` 223.60 秒；本地字幕复跑 `data/videos/bili_p7_compact_v6/` 35.57 秒。
- 静态预览 `data/videos/bili_p7_compact_v6/preview.html` 约 662 KB，图片已内联，浏览器实机截图确认可见。

当前视觉模型仍未配置：这次通过“自包含 HTML 预览 + 图片内联 + 人工看图”解决“看不到图/无法验收”的问题，但不能把 OCR/CV 规则说成已经接入 VLM。

## 13. 评审后修复与验证（2026-12-03）

本轮不新增功能卖点，只修评审指出的真实缺陷，并尽量用真实数据验证而不是口说。

### 代码改动

- 视觉端点可独立配置（`CLASSMATE_VISION_BASE_URL` / `CLASSMATE_VISION_API_KEY`），支持文本走本地 bridge、视觉走豆包；`doctor --probe-vision` 用生成图实测通路。
- Teacher 看图；Critic 图注语义核对（`images_match_mode` 区分 `vlm` / `heuristic`）。
- 判重改为全局 + OCR 文本证据；像素兜底 16×16 → 64×64。
- 报错核对不再整行跳过“原因/改法”句。
- UI 后台子进程 + 轮询 + 取消（`classmate/runner.py`）。
- 画像概念归一；Go/Python 的 `confused_concepts` schema 对齐。
- 场景抽帧时间戳不确定时显式标记。

### 判重实测（真实生成的幻灯片图片）

同一套 640×360 画图脚本，四张图：A、B（版式相同、内容不同）、A2（与 A 完全相同）、G（A 上追加两行）。

| 分辨率 | A vs B | A vs A2 | A vs G |
|---|---|---|---|
| 16×16 平均差 | 3.30 | 0.00 | 0.01 |
| 64×64 平均差 | 3.73 | 0.00 | 1.58 |
| dHash 汉明距离 | 1 | 0 | 1 |

结论：16×16 和 dHash 无法区分“同一页”和“同版式新页”，必须用 OCR 文本；无 OCR 时像素兜底至少要用 64×64。这就是本轮换算法的依据，不是拍脑袋。

### 自动测试

```text
pytest -q                 68 passed
go test ./...             ok
go vet ./...              ok
```

新增测试覆盖：A→B→A 判重、同版式不同页不误杀、同页续写保留、图注 VLM 核对（含 HTTP 载荷断言）、报错核对绕过通道、后台任务命令构造与失败状态推断。

### 手动验证

- 后台任务：真实 `Popen` 启动，3 秒内 `running → failed`，错误写入 `run.json`，`job_status` 能读到错误原文。
- 修复前该场景会永远停在 `starting`（进程死了但 `run.json` 未写），已补写失败状态。

### 仍然没有验证的

- 本机没有视觉模型 API key：VLM 审图效果、图注核对准确率、配图有用率、误杀率全部未实测。本文档只证明通路和请求格式正确，不证明效果。
- `no_spoiler_beyond_section` 未实现。
- 1 小时长视频未测。
- 真实 B 站链接本轮未复跑。

## 12. 场景分化与六处缺陷修复（2026-12-14）

本轮没有 `.git`，拿不到 base→head 范围，只能全量通读加实跑取证：31 个 `classmate/*.py` 里 24 个逐行读完，7 个按调用链定向查证（orchestrator、runner、archive、teacher、profile、maintenance、segment_help）。修复前基线是 159 项测试全绿；修复后 189 项，新增 30 项，`62.974s` 跑完。

六个缺陷都有仓库外只读脚本或测试复现，修复后同一脚本输出翻转。脚本留在仓库外：`_review_probe.py`、`_review_probe2.py`、`_review_probe3.py`。

| 编号 | 缺陷 | 修复前实测 | 修复后同一脚本 |
| --- | --- | --- | --- |
| P1 | Go 沙箱 import 白名单只认 `import "x"` | `o "os"` / `. "os"` / `h "net/http"` 三种写法全部 `allowed=true`；探针 2 真的编译执行了该块，打印了工作目录并读到 `CLASSMATE_LLM_API_KEY` 非空 | 5 种写法全部 `allowed=false`，`reason` 为“包含未允许的 import：os”；探针 2 的 `note_after` 只剩代码原文，没有 `escaped-sandbox cwd:` 输出 |
| P2 | 修订轮丢 `style_context` | 第 1 次 teacher 调用带长期规则，第 2 次（修订轮）为空 | 两次都带 `【长期规则】先给能跑的例子…`；`修订轮丢失学习档案规则: False` |
| P2 | 旁听路径绕过画像 | `live.build_note` 硬编码 `style_context=""`，`plain_note_user_prompt` 没有 learner 参数 | `build_note` 自动读 `_load_style_context()`，prompt 接 `learner`；`tests/test_live_note.py` 覆盖 |
| P2 | `report.json` 少报检查项 | `critic.summary_checks` 硬编码 6/5 | `compact_checks_len=10`、`summary_declared=11`、`summary_automated=10`，与 `validate_compact_note` 实际产出一致 |
| P2 | `/media` 免鉴权 + CORS 通配 | 无 token 返回 `200`、`Access-Control-Allow-Origin: *`、直接读到视频字节 | 无签名 `403`、`ACAO=None`、`Content-Length=45`（JSON 错误体）；带正确签名 `206` 且 `content == b"0123456789"` |
| P2 | 图注/画像检查几乎无判别力 | “食堂菜单”与 “fatal error” 共享一个 2-gram 即通过；画像检查用裸子串，`go` 命中 `algorithm` | 两个错图注都 `false`；`go_in_english_word=false` |

### 改动落在哪

- `code_runner.py`：删掉两条 import 正则，换成自写解析器（`_strip_comments` 尊重字符串和 rune 字面量 → tokenizer → `_parse_imports` 处理 `"x"` / `alias "x"` / `. "x"` / `_ "x"` 和括号块）。解析不了就 `ImportParseError`，直接拒跑，不再猜。加 `GO_DIRECTIVE` 拦 `//go:linkname`、`cgo_`；环境从 `os.environ.copy()` 全量继承改成 `ENV_ALLOWED` 白名单，固定 `GO111MODULE=off`、`CGO_ENABLED=0`。
- `api.py`：`media_signature()` 用 HMAC-SHA256 前 32 位，`media_url()` 统一拼 `?t=`；`_serve_media` 和 `do_HEAD` 先验签；`_authorized` 换 `hmac.compare_digest`；`do_PUT` 只放行 `/runs/<id>/playhead`；Range 解析改成发头前返回 `400`。
- `archive.py`：抽出模块级 `teaching_context(archive, learner, hints)`，`orchestrator._style_context` 改调它，三条路径不再各写一套。
- `critic.py`：`summary_checks` 按实际 `checks` 字典动态统计，加 `MANUAL_CHECKS`；`_loose_overlap` 要求 bigram 覆盖 0.34 或 ratio≥0.34；新增 `_mentions()`，中文走子串、拉丁字母走词边界。

### 场景分化

新增 `classmate/scenarios.py`：`NoteScenario`（frozen dataclass）+ `COURSE` / `MEETING` / `TRAINING` + `get_scenario()` / `scenario_for(settings)`。

- `COURSE.system_prompt` 是原 `COMPACT_TEACHER_SYSTEM` 逐字迁移（2817 字符，Python 里 `==` 校验为 `True`），`prompts.COMPACT_TEACHER_SYSTEM` 留作别名，行为不变。
- `MEETING` 写议题 / 结论 / 负责人 / 待办 / 风险分歧，明确不要代码；`TRAINING` 写功能 / 编号步骤 / 做完会看到 / 常见问题 / 上手练习。
- `note_supervisor.validate_compact_note` 加 `scenario` 参数，必备标签、最少节数、字数上下限、代码行数上限、`Info(` 检查全部改读 scenario 字段，不再写死课程骨架。
- `note_scenario` 进 `Settings`（`CLASSMATE_NOTE_SCENARIO`，默认 `course`）；CLI `run`/`quick`/`live` 有 `--scenario`；`POST /runs` 收 `scenario`；UI 侧栏加“产出类型”，旁听启动也带上。
- `tests/test_scenarios.py` 7 项：会议笔记在 `MEETING` 下 pass、在 `COURSE` 下 revise；培训笔记 pass；会议笔记里的 `Info(` 不被判错；未知 key 回落 `COURSE`；三条 prompt 互不相同且都含 `{这节课在讲什么}`。

### 这轮仍然没做到的

- 图注核对还是字符重合启发式，不是语义核对。`enable_vision=False` 默认下没有任何模态能力，错误提示里也这么写。
- `capture_frames=False` 是默认值，也就是“截图审核”这个卖点在默认配置下不跑；UI 文案是否要跟着改，是产品口径问题，本轮只记录、没动。
- 没有新增长视频、真实 B 站链接、真实会议录音的端到端复跑。189 项里全部是单元/集成级，不替代真机跑一遍。

## 14. 架构拆分与逐节骨架（2026-12-14）

本轮起点 211 项，终点 228 项，0 失败，`104.421s`。四处拆分都先证明“行为不变”再改代码，证明手段放在仓库外，不依赖 `pytest`。

### 逐节路径场景化

`scenarios.py` 新增三个字段：`section_system_prompt`（逐节骨架）、`section_headings`（一节里必须出现的小节）、`section_comparison`（是否查“和已会语言的区别”）。`__post_init__` 拒绝空骨架和空小节表，新增场景忘了填会在 import 时炸，不会跑一半才发现。

- 课程版骨架是原 `prompts.TEACHER_SYSTEM` 逐字迁移：`_section_prompt_parity.py` 从 `git show HEAD:classmate/prompts.py` 抽出旧字符串比对，输出 `old chars=815 new chars=815 / equal=True / PARITY OK`。
- 会议、培训各补一套“按段写”的骨架；两者都不含 `{学生会语言}`、`先跑起来`、`go-change`，也不写练习。
- `teacher.generate` 接受场景；会议/培训在逐节路径同样清空 learner，画像 JSON 不再进 prompt。
- `critic.review` 接受场景：必查小节来自 `section_headings`；报错核对按 `checks_error_claims` 开关；画像核对按 `uses_learner` 开关。不跑的检查不写进 `checks`，报告里的自动化项数按真实运行算。
- `orchestrator` 超过 `compact_note_max_seconds` 的提示改成“按逐节生成”，不再说“会被写成课堂笔记”。

### 拆分与等价证据

| 拆分 | 做法 | 证明 |
| --- | --- | --- |
| `docx_export.py` | `parse_note` 出 `Block` 列表，`render_blocks` 只管排版 | `_docx_parity.py` 跑同一 fixture：旧 19 段/1 表/4 图，新 19 段/1 表/4 图，`PARITY OK` |
| `api.py` | `GET_ROUTES` / `POST_ROUTES` 两张表 + `_dispatch` | `do_GET` 31 → 15 行；新增路由契约测试（含单例隔离） |
| `reporting.py` | pass 判定、grounding、模式、人工指标待办抽成纯策略 | `_finalize` 115 → 100 行；`test_reporting.py` 6 项 |
| `ui/app.py` | `sidebar()` 155 → 22 行，拆 8 个装配函数 | `_ui_parity.py` 比对 HEAD 与当前同名区段的 24 个控件 token：`23 occurrences` 全部相等，`UI PARITY OK` |
| `desktop.py` | `_build()` 188 → 13 行，七个区域各一个装配函数 | 12 个 token / 18 occurrences 相等；`test_desktop_build.py` 断言控件初始状态与 pack 顺序 |
| `scanner.py` | `prepare_source()` 拆成来源识别 / 参数拼装 / 执行 / 产物解析 | `test_scanner_source.py` 覆盖本地字幕发现与 yt-dlp 两种开关组合 |
| `live.py` | 四处失败收尾收成 `_fail_state`；模型加载抽 `_load_asr_model` | `test_live_state.py` 断言 `live_state.json` 落盘与每组设备错误都保留 |

### 修复

`_run_go` 的临时目录删除加了退避重试（最多 4 次，最后静默放弃）。修前全量跑过一次 `PermissionError: [WinError 32] 另一个程序正在使用此文件 … classmate_go_run_*`，单跑该项 15 项全过，属于 Windows 上子进程句柄未及时释放的竞争；修后连续 3 次全量均通过。

### 场景字段真的被消费（同一轮追加）

上面那轮只把“形状”分化了，`wants_code` 写进场景却没人读：会议里出现 Go 代码块仍会被 `_finalize` 真跑 `go run`、真渲染代码图。本轮把它接上：

| 位置 | 修前 | 修后 |
| --- | --- | --- |
| `note_supervisor` | `go_example` / `code_compact` 对会议也声明，恒为真，虚增两项 | 只在 `wants_code` 时进 `checks`；会议出现代码块直接判 `revise` |
| `orchestrator._finalize` | 只要 `execute_code` 开就执行所有 Go 块 | 加 `scenario.wants_code`，会议/培训不执行、不渲染 |
| `report.json` | 没有场景字段，只能从正文猜 | 新增 `scenario` / `scenario_label` |
| 产物命名 | 兜底名写死“课堂笔记” | 用 `scenario.label` |
| 会议待办 | 只有 Markdown checkbox，程序读不到 | 同一内容另写 `actions.json`（item / owner / due），课程与培训不生成 |

证据：`test_meeting_note_with_go_code_is_rejected`（会议笔记插一个可编译的 Go 块 → `revise`，`issues` 含“不该出现代码块”）；`test_meeting_report_only_counts_checks_that_apply`（会议 6 项，不含 `go_example`/`code_compact`）；`test_finalize_scenario.py` 真跑 `_finalize`，读回 `report.json` 断言 `scenario=meeting`、`scenario_label=会议纪要`、docx 名不含“课堂笔记”。

全套从 228 升到 234，0 失败。

`actions.json` 单独一层：`test_actions.py` 五条（三段解析、无小节不生成、普通 bullet 不算待办、未带空格的连字符留在事项里、写盘是合法 JSON），会议报告里 `actions` 是数字、课程报告里是 `null`（“这种文档没有待办”与“会议没有待办”必须能区分）。全套 240 项，0 失败。

### 这轮仍然没做到的

- 会议/培训的逐节骨架是按场景定义写的，**没有真实会议录音验收**。目前只证明链路正确（同一份会议骨架在 `MEETING` 下 pass、在 `COURSE` 下被判结构缺失），不证明模型写出来的纪要质量。
- 真实 Streamlit 渲染没跑。UI 拆分只做了语法编译、函数存在性和控件 token 计数，没有启动 `streamlit run` 逐屏点一遍。
- yt-dlp 参数拼装有两组测试，但真实网络下载本轮没复跑。
- `live.run_live` 的录音循环没在真机上跑；只测了失败收尾和模型加载两段。
