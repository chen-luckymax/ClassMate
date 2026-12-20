# ClassMate 架构与失败模式（v0.4.2）

> 注：本文记录 v0.4.3 现状与流水线设计；**新的目标架构与地基改造计划见 [BACKEND.md](BACKEND.md) 与 [ADR 0001](adr/0001-backend-foundation.md)**。下文“学习者画像由 Python 与 Go 双方读写”等描述是现状，不是目标。

## 1. 设计目标

1. 从视频到可学习的 Markdown 笔记，而不是泛泛摘要。
2. 配图必须有“审核证据”，不能随机抽。
3. 学习者画像必须是真实文件/服务，不是 prompt 里写死的示例。
4. 任一自动环节失败必须可见，不能静默编造。
5. 人工指标和自动指标分开，报告里不混写。

## 2. 数据流

```text
source (URL / local file)
  └─ scanner.prepare_source
       ├─ yt-dlp: video + subtitle candidates + info.json
       └─ local: video + sidecar subtitle
  └─ scanner.load_subtitles
       ├─ srt/vtt/json3 parser
       └─ faster-whisper fallback (optional)
  └─ scanner.make_sections
       按目标 150 秒、硬上限 240 秒、自然停顿切节
  └─ scanner.extract_frames
       ffmpeg scene > 0.30 + 每分钟保底
       → OpenCV 拉普拉斯清晰度 / 亮度预筛
       → 16×16 灰度去重
       → RapidOCR（可选）
  └─ curator.review_frames
       VLM（配置后）→ 否则 OCR 文本模型 → 否则 local CV
       retry：t±3 秒重抽 5 帧，取最清晰再判，最多 2 次/帧
       总 retry 轮次预算 ≤ 候选帧的 20%；每轮最多重抽 5 帧
  └─ teacher.generate
       固定 7 段骨架 + learner.json + caption_hint + OCR 证据
       最多 2 轮 revise
  └─ critic.review
       结构 / 编译 / 报错原文 / 图注 / AI 腔 / 画像引用
       no_spoiler 当前显式为 null，不伪造判断
  └─ orchestrator
       note.md + timeline.json + report.json + run.json
```

## 3. 三种审图模式

| 模式 | 触发条件 | 能判断什么 | 不能判断什么 |
|---|---|---|---|
| `vlm` | 配置了 `CLASSMATE_VISION_MODEL` 且 `ENABLE_VISION=true` | 代码/图表/终端/幻灯、可读性、人脸、过渡、重复 | 依赖模型能力，仍可能错 |
| `ocr_text` | 有文本模型、已有 OCR 文本 | 基于 OCR 和版面指标判断“像不像教学内容” | 没有 OCR 的图、纯图形语义 |
| `local_cv` | 无 VLM 或 VLM 失败 | 清晰度、亮度、边缘密度、人脸、OCR 置信度 | 细致的教学语义、真正的“这张图有没有用” |
| `unreviewed` | 所有审图路径不可用 | 没有判断 | 任何语义判断 |

`review_mode` 会写入 `curation.json` / `timeline.json`，报告不会把 `local_cv` 冒充成 `vlm`。

## 4. Retry 的状态机

```text
candidate
  → review
      ├─ keep/drop → 结束
      └─ retry → 检查预算
            ├─ 无预算/无视频 → drop，reason 写明“预算耗尽”
            └─ 有预算 → t±3s 抽最多 5 帧 → 取最清晰 → review
                  → 最多 2 次
```

硬约束：

- 单帧最多重抽 2 次。
- 全视频 retry 轮次不超过候选帧的 `CLASSMATE_MAX_RETRY_RATIO`（默认 20%）；每轮最多重抽 5 帧。
- 模型调用超时/不可解析 → 降级到本地 CV 或 unreviewed，不阻塞整条流水线。
- 第一节讲师生成失败 → 整个 run 失败，不输出“看起来完整”的残缺笔记。

## 5. 学习者画像

`learner.json` 由 Python 和 Go 双方读写：

- Python 直接读写文件作为持久化真相。
- Go 服务提供 HTTP 接口，供 UI 点击“懂了/没懂”和对话提取使用。
- Go 服务不可用时，Python 自动回退到文件，不阻塞 CLI。

字段：

```json
{
  "name": "同学",
  "known_languages": ["python", "javascript"],
  "current_course": {"name": "示例 Go 课程", "total": 34, "current": 6},
  "learned_concepts": ["变量", "函数"],
  "pitfalls_hit": [{"error": "main redeclared", "cause": "一个包两个 main", "date": "2026-12-01"}],
  "style": "口语化，逐行解释，先跑再讲"
}
```

## 6. 失败模式与降级

| 失败 | 行为 | 是否静默 |
|---|---|---|
| yt-dlp 下载失败 | run 失败，报错含 stderr 尾部 | 否 |
| 没有字幕 | 尝试 faster-whisper；再失败则 run 失败 | 否 |
| OCR 未安装/加载失败 | 审图退化为 CV 规则，报告 warning | 否 |
| VLM 超时 | 回退 OCR-LLM 或 local CV，reason 记录异常 | 否 |
| 模型只返回 reasoning | 抛错并提示提高 max_tokens，不把推理当答案 | 否 |
| 某节质检未过 | 最多 2 轮修订；仍不过则保留但标记 | 否 |
| 某节生成失败（非首节） | 输出明确标记的“字幕摘录降级”，报告 warning | 否 |
| 首节生成失败 | 整个 run 失败 | 否 |

## 7. 为什么不做“多 Agent 自由对话”

这个项目的核心不是让模型互相聊天，而是：

- 明确阶段；
- 明确证据；
- 明确预算；
- 明确失败；
- 可人工复现。

“多智能体”包装容易被面试官追问通信与自主决策；这里诚实地写成“多阶段截图审核流水线 + 两个模型调用点 + 一个有界 retry 循环”。

## 8. 可扩展点

1. 视觉模型通路已接（独立 `CLASSMATE_VISION_BASE_URL` / `CLASSMATE_VISION_API_KEY`，可走豆包）；缺的是真实 key 下的效果实测。
2. 增加课程目录，启用 `no_spoiler_beyond_section`（当前未实现，报告标为未自动化）。
3. 用 SQLite 存历史运行的跨视频索引（未实现；当前是每个 run 一份 JSON）。
4. 图注检查已从纯字符重合升级为 VLM 语义核对；未配置视觉模型时仍退回启发式并在报告标注。
5. 给 ASR 加模型下载进度和本地缓存管理。

## 9. 模块地图（v0.4.3 现状）

前八节写于 v0.1，描述的是单条视频链路。到 v0.4.3，实际代码分成五层，改动前先确认自己站在哪一层：

| 层 | 模块 | 职责 | 不该做什么 |
| --- | --- | --- | --- |
| 入口 | `cli.py`、`api.py`、`ui/app.py`、`desktop.py` | 参数解析、HTTP 路由、Streamlit 界面、热键悬浮窗 | 不写业务判断，不碰 `note.md` 内容 |
| 编排 | `orchestrator.py`、`service.py`、`runner.py`、`live.py` | 阶段推进、子进程任务、旁听循环 | 不直接拼提示词，不写文件格式细节 |
| 生成 | `teacher.py`、`note_supervisor.py`、`scenarios.py`、`prompts.py`、`critic.py`、`segment_help.py` | 系统提示词、校验规则、有界修订 | 不读 `run.json`，不决定抽帧 |
| 产出 | `docx_export.py`、`figures.py`、`output_image.py`、`reporting.py` | Word 渲染（解析与排版分开）、图渲染、报告判定 | 不改笔记内容，不做校验 |
| 取材 | `scanner.py`、`curator.py`、`visual.py`、`asr_worker.py` | 下载、字幕、切节、抽帧、OCR、审图 | 不写笔记正文 |
| 基础 | `config.py`、`models.py`、`utils.py`、`archive.py`、`profile.py`、`maintenance.py`、`code_runner.py` | 配置、数据结构、原子写、画像、清理、代码沙箱 | 不含业务分支 |

两条产物路径的差别只有一处：`note_supervisor`（整课紧凑笔记，默认路径）和 `orchestrator._generate_sections`（逐节，用于超过 `compact_note_max_seconds` 的输入）。两条路径都从 `scenarios.py` 取骨架和校验口径：整篇用 `system_prompt`，逐节用 `section_system_prompt` + `section_headings`。逐节骨架为空会在构造场景时抛 `ValueError`，不会静默回落到课程版。

场景层的约定见 `classmate/scenarios.py` 顶部说明：新增场景 = 新增实例；新增字段只在差异是一个值时允许。逐节骨架、必查小节、是否查“和已会语言的区别”是三个值，不是三段新逻辑，所以现在是字段。

