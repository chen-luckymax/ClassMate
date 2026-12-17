# ClassMate 课伴

> 一个带“截图审核员”和“学习者画像”的视频笔记工具。  
> 视频链接或本地文件 → 字幕切节 → 抽帧 → 审核 keep/drop/retry → 按固定教学骨架写笔记 → 质检 → 时间戳可跳回的视频笔记。

这不是把视频压成一段摘要。ClassMate 把“这张图到底有没有用”“这句话是不是写给你的”“代码和报错是不是真的”拆成可检查的环节，并把每个环节的证据留在运行目录里。

---

## 1. 当前真实状态

已完成的是一套**可运行的 v0.4.3 原型**，不是 PPT。当前仓库里包含：

- Python 流水线：抓取/本地视频、字幕解析、分段、抽帧、预筛、去重、审图、重抽、讲师生成、质检、汇总。
- 旁听模式（v0.4）：不贴链接，直接抓电脑正在放的声音；每 90 秒落一段转写；按“这里没懂”用最近三分钟字幕生成一段能贴进笔记的补丁，停止后自动出整课笔记和 Word。
- 逐段没懂（v0.4.1）：视频页停在某一段，点“这段没懂 · 让助教看这一段”，只读当前段 `sections.json` 里的字幕（面板会显示 `MM:SS–MM:SS`），回答写回 `note.md` 和 Word；不是把整节课再总结一遍。
- 桌面助手（v0.4.2）：`Ctrl+Alt+C` 呼出悬浮窗；读当前前台窗口的标题、进程和浏览器地址栏，自动匹配已有运行的笔记；窗口里可以直接“这里没懂”、填秒数、打开笔记；没有对应笔记时，识别到 B 站/YouTube 链接可以直接开始建。
- 空间自清理（v0.4）：每次跑完自动删可重建的候选帧、重抽帧、下载视频、临时片段和旧日志；笔记、图片、报告、画像永不自动删除。侧栏有“清理可重建的缓存”，CLI 有 `classmate clean --dry-run`。
- Go 画像服务：`GET/PUT /profile`、`POST /profile/concepts`、`POST /profile/pitfalls`，原子写入 `learner.json`。
- Streamlit 三栏 UI：视频、笔记、助教；章节跳转、审图痕迹、懂了/没懂、画像更新；顶部可切“旁听”。
- 可审计报告：`curation.json`、`approved_frames.json`、`report.json`、`timeline.json`、`run.json`。
- 单元测试与合成视频 fixture：可以验证流水线、编译检查、图片路径、时间戳和画像服务。
- 真实 B 站 smoke：`BV14Cetz4E43 p7`（8:15）已跑通下载、合并、ASR、切节、抽帧、OCR 审图、整课笔记和自动质检；最终紧凑模式 1/1 通过、3 张图保留，整课大约 1300 字。
- 紧凑课堂笔记：8–30 分钟视频默认只生成一份“XX 课堂笔记”，只保留一个一级标题，直接写“类型怎么读 / 怎么写 / 怎么用 / 口诀 / 易错点 / 30 秒练习”，不再按小节拼成长文。
- 产出类型分化：`--scenario course|meeting|training`（默认 `course`）。课程笔记是上面的教学骨架；会议纪要写议题、结论、负责人、待办、风险；培训手册写功能、编号步骤、做完会看到、常见问题、上手练习。骨架、必备标签、字数区间、代码行数上限、`Info(` 检查都跟着换，不是同一个模板灌三种内容。整篇和逐节两条路径共用同一套场景：整篇用 `system_prompt`，逐节用 `section_system_prompt`，超过紧凑上限的长会议不会被写成课堂笔记形状。
- 快速片段：`classmate quick` 和 UI 都支持只处理当前 1–15 分钟，B 站链接会尝试按时间片下载，本地视频用 FFmpeg 切片，不用等完整长视频。
- 有边界的自我迭代：生成后由 Supervisor 检查标题、结构、长度、代码、图片和画像引用；失败最多修 1 轮，超限保留最佳版本并标记 `needs_review`，不会无限循环。
- 代码转图片：`scripts/render_code_image.py` 可把代码块渲染成 PNG，`scripts/compose_process_image.py` 可把多张过程截图拼成一张；当前修订版笔记已实际使用，源码另存在 `code/`。
- 干净笔记预览：`scripts/export_clean_note.py` 导出图片内嵌的 HTML，打开就能看图。
- 学习档案（v0.1.3）：SQLite 记反馈、概念、坑、规则；写了抱怨下一次就改，确认过的规则长期生效，侧栏可撤回。见第 8 节。

**还没有做到、也不假装做到的：**

- 桌面助手已经能读前台窗口、浏览器地址栏并匹配已有 run，但它是**猜**：标题/链接对不上、或同一 BV 号的不同分 P 同名时，可能接错。悬浮窗会显示“已接入：…”和匹配理由，接错时可以用“定位”改秒数或回 UI 选 run。
- 逐段没懂的播放位置来自 `ui_state.json`（点章节、跳转、`?t=` 或桌面悬浮窗的“定位”），`st.video` 不会实时上报播放秒数；浏览器里正在播到第几秒，ClassMate 仍不知道。要精确到秒，先在悬浮窗/左栏填。
- 桌面课伴依赖 `PySide6-Essentials`（`requirements.txt` 已包含，只装 Qt Core/Gui/Widgets 必要组件）；形象素材是小页 17 张透明立绘 + 1 张原创眨眼帧 `assets/pet/xiaoye_idle_*.png`（约 3.8MB），动作登记见 `assets/pet/manifest.json`，动作库见 `classmate/pet_animations.py`，2.5D 光照与透视绘制见 `classmate/pet_render.py`，甩出物理见 `classmate/pet_physics.py`，升级路线与进度见 `docs/pet-roadmap.md`，参赛/简历展示说明见 `docs/pet-showcase.md`。
- 当前这台机器没有配置视觉模型。审图默认走“本地 OCR + OpenCV 版面规则 + 可选文本模型看 OCR 证据”，它能工作，但不等于真正的多模态审图。接一个支持 image_url 的视觉模型后，代码会走 VLM 路径。
- 配图有用率、误杀率、用户满意度必须人工测量。程序只在报告里留出字段，不替你写百分比。
- 没有真实 B 站账号 cookies 时，公开字幕可能取不到；本次实测走本地 `faster-whisper small` 转写成功。模型第一次使用需要下载，速度取决于网络；默认 `large-v3-turbo` 未单独测整段耗时，下面的速度表测的是 `large-v3` 和 `small`。
- 没有把“关闭浏览器标签自动杀进程”做成可靠能力；请用 `stop.bat` 或关闭启动窗口。这个限制在 UI 里也写明了。
- 档案层的“真的懂你”目前只有本地测试和演示脚本作证。豆包模型尚未开通，**没有一次真实模型下的教学验证**；不许把它当已验证卖点。

---

## 2. 一分钟启动

### Windows（推荐）

```text
1. 双击 setup.bat        首次安装 Python 依赖并编译 Go 画像服务
2. 打开 .env 填模型配置   至少填 CLASSMATE_LLM_BASE_URL / CLASSMATE_LLM_API_KEY
3. 双击 start.bat        启动画像服务 + Streamlit + 桌面助手，自动打开浏览器
4. 在左侧填视频路径或 B 站链接，开始处理
5. 按 Ctrl+Alt+C          呼出悬浮窗；切到视频页，它会自动接上已有笔记
```

停止：

```text
双击 stop.bat
```

### 在 CSGClaw 运行时里用本地模型桥

如果你在这台机器上通过 CSGClaw 运行，且存在：

```text
CSGCLAW_BASE_URL=http://127.0.0.1:...
OPENAI_API_KEY=...
```

ClassMate 会自动把模型地址指向：

```text
${CSGCLAW_BASE_URL}/api/v1/agents/${CLASSMATE_BRIDGE_AGENT_ID}/llm
```

默认 `CLASSMATE_BRIDGE_AGENT_ID=agent-manager`。这条桥只适合本机开发调试；独立分发时应填你自己的 OpenAI-compatible provider。

### 命令行

```powershell
# 环境检查（加上 --probe-vision 会真的发一张测试图给视觉模型）
.venv\Scripts\python.exe -m classmate doctor --probe-llm --probe-vision

# 处理本地视频 + 字幕
.venv\Scripts\python.exe -m classmate run "D:\course\lesson.mp4" --subtitle "D:\course\lesson.srt"

# 处理 B 站链接（需要时加 --cookies）
.venv\Scripts\python.exe -m classmate run "https://www.bilibili.com/video/BV..." --cookies "D:\cookies.txt"

# 查看历史
.venv\Scripts\python.exe -m classmate list
```

边看边记时不要等整段视频：

```powershell
# 只处理 05:30 开始的 3 分钟；本地视频和 B 站链接都支持
.venv\Scripts\python.exe -m classmate quick "D:\course\lesson.mp4" --start 05:30 --minutes 3
.venv\Scripts\python.exe -m classmate quick "https://www.bilibili.com/video/BV..." --start 05:30 --minutes 3
```

命令行仍保留片段处理（`python -m classmate quick ...`）：填视频/链接、开始时间、处理几分钟即可（单次 1–15 分钟）；网页顶部已去掉「片段笔记」入口，聚焦听课。

### 换产出类型

同一套流水线跑三种产出，靠 `--scenario` 切换骨架：

```powershell
# 课程笔记（默认，不用写）
.venv\Scripts\python.exe -m classmate run "https://www.bilibili.com/video/BV..."

# 会议纪要：议题 / 结论 / 负责人 / 待办 / 风险分歧，不要求代码和练习
.venv\Scripts\python.exe -m classmate live --subject 周会 --scenario meeting

# 培训手册：功能 / 编号步骤 / 做完会看到 / 常见问题 / 上手练习
.venv\Scripts\python.exe -m classmate quick "D:\train\onboarding.mp4" --start 00:00 --minutes 8 --scenario training
```

CLI 的 `--scenario` 只接受这三个值，写错 argparse 直接报错退出，不会静默生成。环境变量 `CLASSMATE_NOTE_SCENARIO` 和 `POST /runs` 的 `scenario` 字段不校验，写错由 `scenarios.get_scenario()` 回落到 `course`——因为它们是长驻配置，宁可退回默认也不该让任务失败。UI 侧栏的“产出类型”下拉框给的就是这三个值。

### 语音转写语言

没有字幕的视频走本地 `faster-whisper`。默认 `CLASSMATE_ASR_LANGUAGE=auto`，让 Whisper 自己判断语言；中英混用的课程不会被强行翻成中文。

- 整门课都是中文：设 `CLASSMATE_ASR_LANGUAGE=zh`，同时启用 Go 术语热词（`slice`、`goroutine`、`递归` 等），减少“复讯法”这类错词。
- 整门课都是英文：设 `CLASSMATE_ASR_LANGUAGE=en`，不要带中文热词。
- 不要对英文课强制 `zh`：实测会把整段英文翻成中文，开头还会出现一句幻觉字幕。

`CLASSMATE_WHISPER_MODEL` 默认 `large-v3-turbo`，第一次用会下载模型；慢是正常的，后续会走本地缓存。

### 转写速度（真实实测）

以 `BV14Cetz4E43` 的 p15《结构体》为例：视频 11 分 48 秒，B 站没有现成字幕，只能本地转写。

| 配置 | 60 秒片段 | 换算整段 | 备注 |
|---|---:|---:|---|
| CPU + large-v3 | 153 秒 | 约 30 分钟 | 无 GPU 时的回退参照，太慢 |
| GPU + large-v3 | 12.3 秒 + 56 秒模型加载 | 实测 159.8 秒（2 分 40 秒） | 4GB RTX 3050 Ti 可跑，`int8_float16` |
| GPU + small | 6.8 秒 + 45 秒模型加载 | 约 2 分钟 | 更快，但中文错词更多 |

上面的整段实测用的是 `BV14Cetz4E43` p15《结构体》：708 秒视频，B 站没有现成字幕，整段下载 5.4 秒，GPU 转写 159.8 秒（含模型加载和语言检测），合计约 165 秒；36 条转写、6 个章节。这里的 165 秒不含后面帧提取、笔记生成和 Word 导出。

有 NVIDIA GPU 时，安装时加 `-Gpu`，ClassMate 会自动优先用 GPU，失败再回退 CPU：

```powershell
.\setup.ps1 -Gpu
```

已经建好环境的，也可以手动补装：

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-asr-gpu.txt
```

默认 `CLASSMATE_ASR_DEVICE=auto`、`CLASSMATE_ASR_COMPUTE_TYPE=auto`。驱动有问题时把 device 改成 `cpu`；显存小于 4GB 时先试 `small` 或 `int8`。

UI 以**后台子进程**执行任务（`CLASSMATE_BACKGROUND_RUNS=true`）：点开始后页面立即返回，进度条每 2 秒读一次 `run.json` 和任务日志；关掉浏览器不会杀掉正在跑的 ffmpeg 或模型请求。任务状态在 `data/jobs/` 和 `data/logs/`，可以在左侧历史里切回，也可以点“取消运行”。

### 旁听模式（v0.4）

UI 侧栏顶部把“模式”切到**旁听**：不用填链接，点“开始旁听”就抓电脑正在放的声音。每 90 秒落一段转写；卡住时按“这里没懂”，用最近三分钟字幕生成一段解释，并自动追加到 `note.md` 的“补丁”区；点“停止并出笔记”会等当前段收尾，再跑一遍整课笔记和 Word。

命令行等价：

```powershell
# 抓系统声音，按 Ctrl+C 停止并出笔记
.venv\Scripts\python.exe -m classmate live --subject Go --chunk 90

# 指定扬声器（先看设备名）
.venv\Scripts\python.exe -m classmate live --subject Go --device "耳机 (N8)"

# 只跑两段试麦，不出笔记
.venv\Scripts\python.exe -m classmate live --subject Go --chunks 2 --no-note
```

`live` 的停止不是杀进程：UI 往 `data/live/<session>/STOP` 写一个文件，子进程每秒检查一次，收完当前段再出笔记。直接 `taskkill` 会丢最后一段。

### 桌面助手（v0.4.2）

`start.bat` 会顺带启动一个独立的小进程；按 `Ctrl+Alt+C` 呼出/收起：

- 桌面课伴「小页」用 PySide6 做成逐像素透明桌宠：原创拟人 Q 版陪读少女（奶油色短发 + 珊瑚橘/青绿书签缎带 + 星形发卡），17 张 512px 透明立绘 + 原创闭眼眨眼帧、21 套动作（17 项右键菜单分为「活力 / 陪伴 / 小情绪」三组）。右键「动作」可选：挥挥手、蹦蹦跳跳、转个圈圈、跳个舞、扭一扭、踢毽子、抛接小球、伸懒腰、打哈欠、干饭、吃冰激凌、看书、摸摸头、思考、倾听、生气、睡一会儿，每个动作带 4–5 条轮换台词、菜单 emoji 和星星/音符/毽子/小球/饭粒/书页/Zzz/爱心/爆点等对应小特效；右键/托盘还有「💗 互动小页」快捷入口（摸摸头 / 喂饭 / 吃冰激凌 / 哄睡）。
- 小页 2.5D 能力总览、动作演示与问答卡三页签截图见 `docs/assets/pet-showcase.png` / `pet-showcase.gif` / `pet-card-tabs.png`，说明见 `docs/pet-showcase.md`；升级进度清单见 `docs/pet-roadmap.md`。
- 2.5D 渲染：立绘首次加载时预烘焙暖主光/冷暗部/底部反光与轮廓光、斜向高光带，透明通道保持不变；按指针位置实时做 yaw/pitch 透视偏转与轻微放大，转圈用透视转角 + 横向收缩（不再整图镜像，星形发卡和缎带不会左右互换），待机带原创闭眼眨眼关键帧与 ≤100ms 双姿态交叉淡入，wave / eat / sleep / jump / happy / bounce 接入首批原创中间帧；idle / read 呼吸驱动 8 段竖向切片做头发/缎带延迟摆动；以脚底锚点对齐旋转缩放，点击瞬间有「压扁—弹起—回落」弹性反馈，拖拽时会随速度歪头、带立体俯仰和轮廓光，松手可甩出并按重力/落地滑行/侧墙与地面反弹（纯函数 `pet_physics`）直至安全落定。支持「迷你 96 / 小 112 / 标准 136 / 大 168」四档尺寸；右键还可开关「说话气泡」「置顶显示」「勿扰模式」「🔔 短音效」「减少动态」或隐藏小页（托盘/全局热键可恢复），开关状态会持久化；窗口隐藏后自动停止 50fps 定时器，不空转。空闲动作由 `pet_director` 统一调度（每 6–11 秒挑一个动作、按动作时长冷却、手动动作可抢占，约 2/3 概率冒气泡），听语音、思考、答完开心、无操作打盹都会自动切换状态；拖拽、右键切课/换大小/动作、托盘和全局热键全部接通。旧版 Tk 悬浮窗只保留作兼容兜底。
- 学习陪伴：右键/托盘「⏱️ 专注陪伴」开始 25 分钟专注或 5 分钟休息，问答卡顶部显示倒计时，结束后把专注/休息事件写入本地 `pet_focus_log.json`，卡片顶部汇总「今日专注 N 次 · M 分钟 · 连续 K 天」；「🤫 勿扰模式」停止随机动作、自动气泡和托盘通知，同时跳过前台窗口探测（不截屏、不探测），网页「设置 → 桌面课伴」可切换勿扰、短音效与减少动态并同步桌面进程，勿扰期间网页端隐藏麦克风录音并暂停语音转写（仍可打字）；「🌀 减少动态」固定姿态但保留状态、气泡和按钮反馈；「🔔 短音效」可选开启 5 个原创短音效（点击/应答/干饭/哄睡/提醒），勿扰、专注或隐藏时自动静音；「📝 做一题」直接打开问答卡练习页签，「🧠 小测一题」直达知识小测。
- 错题复习与知识小测：「做一题」会读取当前课程 `note.md` 的 Go 练习题，按历史提交把未订正错题排到前面并标 `🔁 错题`，答对后从错题本划掉并异步回写已掌握概念；错题每天最多温和提醒一次（勿扰或专注中静默）。「🧠 小测」从当前笔记抽取有出处的非代码填空选择题（4 选项、正确答案、解析、来源章节/段号），笔记信息不足时标记 `uncertain` 不瞎判；答题后小页会开心或思考。
- 读当前前台窗口的标题、进程名；浏览器还会通过 Windows UI Automation 读地址栏（`uiautomation`，已写进 Windows 依赖）。
- 在 `data/videos/*/timeline.json` 里匹配已有 run：BVID 优先，其次链接，其次标题/本地文件名；匹配不上就先接最近一节课，点问答卡右上角「换课」可手动切换或恢复自动跟随。
- 点小页（或按 `Ctrl+Alt+C`）弹出紧凑问答卡：上方是「💬 问课伴 / 📝 做一题 / 🧠 小测」三个页签。问课伴显示当前课程和跟播时间，可以直接打字、四个快捷提问（这段没懂/举个例子/总结一下/考考我），或按「语音」说一句再点「停止」自动转文字提问，回答里的 `[00:12]` 时间戳可点并跳到网页对应位置。做一题会读取当前课程 `note.md` 里的 Go 练习题，支持选题、改代码、重置，提交后走与网页端相同的真实沙箱判分，并用大白话显示输出、报错解释和下一步怎么改；每个课程最多保留最近 40 条问答历史。
- 识别到 B 站/YouTube 链接但没有对应笔记时，旧版 Tk 悬浮窗仍保留“为这个视频建笔记”的兼容入口。

命令行：

```powershell
# 只显示桌宠小页，不展开问答卡（按 Ctrl+Alt+C 或点小页打开）
.venv\Scripts\python.exe -m classmate desktop --hidden

# 换热键（默认 ctrl+alt+c）
.venv\Scripts\python.exe -m classmate desktop --hotkey ctrl+alt+m
```

Windows 桌面课伴依赖 `PySide6-Essentials`（已在 `requirements.txt`，约 183MB，不再安装带 WebEngine 的 PySide6 全量包）和 `uiautomation`（地址栏）；`start.bat` 优先用 Python 3.12 建 venv。启动时如果 PySide6 不可用会回退旧 Tk 悬浮窗（此时需要 Tcl/Tk）。

### 空间清理（v0.4）

```powershell
# 先看会释放多少，不删
.venv\Scripts\python.exe -m classmate clean --dry-run

# 真删：最近 3 次运行保留候选帧和下载视频，更早的只留笔记/图片/报告
.venv\Scripts\python.exe -m classmate clean --keep-runs 3
```

自动清理在每次成功出笔记后跑（`CLASSMATE_AUTO_CLEANUP=true`）。删的是：`candidate_frames/`、`retry_frames/`、`download/`（这三项只清旧运行，最近 3 次保留）、`data/quick/*.mp4`（保留最新一条）、`data/logs/*.log`（7 天或 20MB 以上）、`data/jobs/*.json`（7 天以上）、`.bak-*`（1 天以上）。**不删**：`note.md`、`note.docx`、`images/`、`figures/`、`timeline.json`、`curation.json`、`approved_frames.json`、`report.json`、`run.json`、`data/models/`、`learner.json`。

输出在 `data/videos/<run_id>/`：

```text
note.md                 最终笔记
timeline.json           时间戳 → 节 → 帧
curation.json           每张图的 keep/drop/retry 决策
approved_frames.json    通过审核的图 + SHA256
report.json             自动质检汇总 + token_usage（含 estimated_cost_cny）+ 待人工测量项
run.json                运行状态/错误
draft_sections/         每节草稿与质检 JSON
images/                 最终引用的图
candidate_frames/       抽帧与预筛记录
```

---

## 3. 它不是怎么工作的（避免包装过度）

ClassMate 的编排逻辑是 Python 代码，不是“模型之间自由对话的自治智能体”。它是一条有明确状态、预算和降级路径的流水线：

```text
字幕/ASR
  → 按时间与停顿切节
  → ffmpeg 场景抽帧 + 每分钟保底
  → 清晰度/亮度预筛
  → OCR 全部候选帧（判重的唯一可靠证据）
  → 与全部已保留帧做文本相似度判重（A→B→A 回切也能抓到）
  → Curator：VLM / OCR 文本模型 / 本地 CV
  → retry：在 t±3s 重新抽 5 帧，取最清晰者再审
  → Teacher：整课紧凑笔记 + 学习者画像 +（可选）直接看图
  → Supervisor/Critic：标题、结构、代码、图片、（VLM）图注核对、长度、AI 腔、画像引用
  → note.md + timeline.json + report.json
```

其中“截图审核-重抽循环”和“审图证据分级”是本项目真正的差异点，不是给普通流水线换一个名字。

---

## 4. 配置

复制 `.env.example` 为 `.env`，至少设置：

```dotenv
CLASSMATE_LLM_BASE_URL=https://your-provider.example/v1
CLASSMATE_LLM_API_KEY=...
CLASSMATE_TEXT_MODEL=your-text-model
```

视觉模型可以单独挂一个 provider（比如文本留在本地 bridge，视觉走火山方舟的豆包）：

```dotenv
CLASSMATE_VISION_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
CLASSMATE_VISION_API_KEY=<Ark API Key>
CLASSMATE_VISION_MODEL=doubao-seed-1-6-vision-250815
CLASSMATE_ENABLE_VISION=true
```

`CLASSMATE_VISION_BASE_URL` / `CLASSMATE_VISION_API_KEY` 留空时会复用文本端点的地址和 key。

| 变量 | 作用 | 默认 |
|---|---|---|
| `CLASSMATE_LLM_BASE_URL` | OpenAI-compatible base URL；可带 `/v1`，也可指向 CSGClaw 的 `/llm` 桥 | 自动探测 CSGClaw |
| `CLASSMATE_LLM_API_KEY` | API key | 回退 `OPENAI_API_KEY` |
| `CLASSMATE_TEXT_MODEL` | 讲师/质检/助教模型 | `deepseek-v4.1-flash-1017` |
| `CLASSMATE_VISION_BASE_URL` | 视觉端点；空则复用文本端点 | 空 |
| `CLASSMATE_VISION_API_KEY` | 视觉端点 key；空则复用文本 key | 空 |
| `CLASSMATE_VISION_MODEL` | 审图 / 图注核对 / 讲师看图用的 VLM | 空 |
| `CLASSMATE_ENABLE_OCR` | 本地 RapidOCR | `true` |
| `CLASSMATE_ENABLE_LLM_OCR_REVIEW` | 用文本模型看 OCR 证据审图 | `true` |
| `CLASSMATE_PROFILE_URL` | Go 画像服务 | `http://127.0.0.1:8090` |
| `CLASSMATE_WHISPER_MODEL` | 无字幕时的 ASR 模型 | `large-v3-turbo` |
| `CLASSMATE_SECTION_TARGET_SECONDS` | 每节目标时长（timeline 导航用） | `150` |
| `CLASSMATE_COMPACT_NOTE_MODE` | 短/中视频生成一份整课笔记 | `true` |
| `CLASSMATE_NOTE_SCENARIO` | 产出类型：`course` / `meeting` / `training` | `course` |
| `CLASSMATE_COMPACT_NOTE_MAX_SECONDS` | 启用紧凑笔记的最大视频时长 | `1800` |
| `CLASSMATE_COMPACT_NOTE_MAX_REPAIRS` | 自我检查失败后的最多修订轮数 | `1` |
| `CLASSMATE_WHISPER_BEAM_SIZE` | ASR beam 大小；默认 1（快），质量优先可改 5 | `1` |
| `CLASSMATE_MAX_RETRY_RATIO` | retry 轮次预算占候选帧比例；每轮最多抽 5 帧 | `0.2` |
| `CLASSMATE_BACKGROUND_RUNS` | UI 用后台子进程跑任务，不阻塞浏览器请求 | `true` |

视觉通路是否真的能用，不要靠猜：

```powershell
.venv\Scripts\python.exe -m classmate.cli doctor --probe-vision
```

它会生成一张写着 `CLASSMATE 2026` 的测试图发给视觉模型，能读出来才算接通。

**不要把真实 key 写进 README、截图、Git 或公开日志。** 运行时日志不会打印 key。

---

## 5. 质量与验收（诚实版）

自动能验的：

- 7 项结构是否齐全（其中“和已会语言的区别”允许按画像变化）。
- 代码块能否 `py_compile` / `go build` / JSON 解析 / bash `-n`。
- 草稿里的报错原文能否在字幕或 OCR 证据里找到；带“原因/改法”的句子也只跳过解释部分，错误原文仍然核对。
- 图片路径是否来自审核通过列表；图注检查在配置视觉模型后是逐图语义核对，未配置时才退化为字符重合启发式，并在警告里标明。
- AI 黑名单词。
- 画像引用。
- 每帧的审图模式、retry 次数、预算耗尽原因。

Critic 声明的 6 项检查里，`no_spoiler_beyond_section` 需要课程目录才能可靠判断，当前版本不自动判定，报告里明确标成未自动化，不计入“已执行”的 5 项。

必须人工的：

| 指标 | 为什么必须人工 |
|---|---|
| 配图有用率 | “这张图对学习有没有用”是语义判断 |
| 误杀率 | 需要从 drop 里抽样看是否丢错 |
| 用户满意度 | 必须真实用户用完回答 |
| 简历数字 | 没有量过就不写百分比 |

详见 `docs/QUALITY.md`。用户提供的四份原始方案只保留在开发工作区，不随发布包分发。

完整验证记录、真实模型 smoke 结果和未验证项见 `docs/VERIFICATION.md`。独立复核报告在 `artifacts/reviews/`。最终独立 QA 结论：**PASS（本机可信原型）**，报告 `artifacts/reviews/final_qa.md`。

---

## 6. 测试

```powershell
.venv\Scripts\python.exe -m pytest -q
Push-Location profile_service; go test ./...; Pop-Location
.venv\Scripts\python.exe scripts\verify.py --offline
```

`scripts/verify.py` 会生成合成视频、跑完整离线流水线（使用 deterministic fake LLM，只验证管道，不冒充模型质量），并写 `artifacts/verification_report.json`。

桌面匹配的单独 smoke（不碰真实数据）：

```powershell
.venv\Scripts\python.exe scripts\desktop_smoke.py
```

它会临时种 3 个 run（B 站 URL、本地播放器、标题匹配），验证桌面助手能接对、段落窗口能落到正确一节。

v0.4 / v0.4.1 / v0.4.2 / v0.4.3 新增的测试：`tests/test_live_note.py`（空转写拒绝、正常出笔记、补丁写进 `note.md`、STOP 文件）、`tests/test_cleanup.py`（保留笔记/图片、只清旧运行的帧和下载、dry-run 不删）、`tests/test_runner.py`（live 命令拼装、`live_status` 读取）、`tests/test_docx_code.py`（Word 里代码必须是可复制文本）、`tests/test_segment_help.py`（段落定位、切下一节、补丁写回 note、缺 sections.json 报错、没有 note 时只写 patches）、`tests/test_desktop.py`（热键解析、BVID/链接/标题/本地文件名匹配、ui_state 回退、悬浮窗接入 seeded run）、`tests/test_ui_running.py`（桌面助手运行状态、逐段补丁面板）、`tests/test_scanner.py`（ASR 语言解析：auto 不携带中文热词、zh 保留热词、en 不携带；GPU/CPU 运行时选择）、`tests/test_scenarios.py`（三套骨架、会议不被课程口径判错）、`tests/test_section_scenario.py`（逐节路径用会议骨架跑通）、`tests/test_scanner_source.py`（本地字幕发现、yt-dlp 两种开关组合）、`tests/test_desktop_build.py`（悬浮窗区域装配）、`tests/test_live_state.py`（旁听失败落盘、模型加载错误汇总）。全套 228 项，0 失败；没有显示的机器上 Tk 测试会 skip。

真实模型的最小 smoke test 可以在 `.env` 配好后运行：

```powershell
.venv\Scripts\python.exe scripts\live_smoke.py
```

它会用真实文本模型处理 fixture 的一节，并把输出留在 `artifacts/live_smoke/`。如果模型不可用，会明确失败，不会伪造笔记。

生成干净的发布包：

```powershell
.venv\Scripts\python.exe scripts\package_release.py
```

脚本会排除 `.env`、`data/`、`artifacts/`、浏览器配置、缓存和本地画像，并把发布包里的 `learner.json` 替换成默认示例。输出为 `dist/ClassMate-v0.1.0.zip`，构建后会自动检查包内是否混入私密文件或密钥。

---

## 7. 目录

```text
classmate/
├── classmate/                Python 包
│   ├── scanner.py            视频/字幕/切片/抽帧/预筛/去重
│   ├── live.py               旁听：抓系统声音、分段转写、落盘
│   ├── asr_worker.py         常驻转写 worker（模型不反复加载）
│   ├── visual.py             RapidOCR + OpenCV 特征 + 本地审图
│   ├── curator.py            VLM / OCR-LLM / 本地 CV + retry
│   ├── teacher.py            所选骨架 + 画像
│   ├── scenarios.py          课程 / 会议 / 培训三套骨架（整篇 + 逐节）与校验阈值
│   ├── note_supervisor.py    整课笔记校验 + 有界修订
│   ├── critic.py             逐节自动质检（判定口径随场景）
│   ├── docx_export.py        Markdown -> Word（parse_note + render_blocks）
│   ├── reporting.py          report.json 的判定口径（pass / grounding / 模式）
│   ├── code_runner.py        真实运行笔记里的 Go 例子并附图
│   ├── orchestrator.py       编排、降级、汇总
│   ├── api.py                本地 HTTP 接口（路由表分发）
│   ├── desktop.py            旧版 Tk 悬浮窗（课程匹配/状态兼容与兜底）
│   ├── pet_controller.py     桌宠控制器：跟课、问答、语音、专注/勿扰（勿扰跳过前台探测）、状态落盘
│   ├── pet_director.py       空闲动作导演：权重、冷却、手动抢占与安静/勿扰门控（无 Qt 依赖）
│   ├── pet_focus.py          纯函数专注/休息计时器（25/5 分钟，无 Qt 依赖）
│   ├── pet_journal.py        专注/休息事件日志与今日/本周/连续天数汇总（无 Qt 依赖）
│   ├── pet_physics.py        甩出/重力/落地滑行/边界反弹纯函数物理（无 Qt 依赖）
│   ├── pet_prefs.py          桌面/网页共享 pet_ui.json 偏好读写（无 Qt 依赖）
│   ├── pet_sound.py          短音效映射与 Windows 异步播放（无 Qt 依赖）
│   ├── structured_quiz.py    笔记出处型非代码小测抽取、判分与不确定门控（无 Qt 依赖）
│   ├── pet_review.py         错题复习队列、每日一次提醒门控与已掌握概念回写（无 Qt 依赖）
│   ├── pet_animations.py     动作库与程序化动作曲线（21 套动作、眨眼与主动作关键帧、yaw/pitch/glow 深度参数，无 Qt 依赖）
│   ├── pet_render.py         2.5D 立绘缓存：体积光照、轮廓光、高光带、脚底锚点、交叉淡入与 8 段分层随动
│   ├── pet_effects.py        动作特效（星星/音符/毽子/小球/饭粒/书页/Zzz/爱心/爆点等）
│   ├── pet_bubble.py         点击穿透的桌宠对话气泡
│   ├── pet_card.py           紧凑问答卡（问课伴/做一题/小测三页签、错题优先、专注汇总、语音、换课、时间戳）
│   ├── pet_quiz_page.py      问答卡知识小测页签控件
│   ├── pet_window.py         桌宠悬浮窗与交互（隐藏停表、勿扰/减少动态、甩出物理接入、短音效门控）
│   ├── pet_app.py            桌宠入口、托盘、动作/快捷互动菜单、热键、专注日志、短音效开关与错题提醒
│   ├── desktop_hotkey.py     全局热键解析与监听
│   ├── profile.py            画像读写 + Go 服务客户端
│   └── cli.py                命令行
├── ui/app.py                 Streamlit 三栏 UI
├── profile_service/          Go 画像服务
├── tests/                    Python 测试
├── scripts/                  fixture / verify / live smoke / 发布打包
├── docs/source/              用户原始方案（仅开发工作区，发布包不包含）
├── docs/ARCHITECTURE.md      架构和失败模式
├── docs/ARCHIVE.md           档案层设计（为什么这样记、怎么撤回）
├── docs/QUALITY.md           测量口径
├── start.bat / stop.bat
├── learner.json              学习者画像（可直接编辑）
└── classmate.db              学习档案（SQLite，首次运行自动建）
```

---

## 8. 它怎么记住你（档案层）

`learner.json` 是"你是谁"，`classmate.db` 是"你改过什么"。

**一次完整的回路**

1. 笔记页底部选一个维度（排版 / 语气 / 深浅 / 重点 / 篇幅 / 配图 / 节奏），写下"哪里别扭、想改成什么样"。
2. 这句话立刻入库，下一次生成就带着它，不用等模型学。
3. 勾"定成长期规则"，它才变成每节课都遵守的规则；侧栏"我理解的你"里随时可以撤。
4. 点"懂了 / 没懂"会记进概念表，下一次知道哪些少讲、哪些要补。

**三条设计上的克制**

- 规则存的是你的原话，不经模型改写。模型挂了也能学，模型没挂也可能改偏。
- 只有你确认过的规则才长期生效。默认 `pending`，不注入。自动归纳容易学错，学错比不学更烦人。
- 空档案时提示词与没有档案时逐字节相同。假装有记忆比没有记忆更糟。

想确认它真的读到了你写的那句，跑：

```text
.\.venv\Scripts\python.exe scripts\demo_style_loop.py
```

它用临时库打印"注入 prompt 的那一段"，不碰真实档案。

---

## 9. 下一步最值得补的东西

1. **用真实视频跑一遍 VLM 基线**：代码已支持独立视觉端点（文本走 bridge、视觉走豆包），`doctor --probe-vision` 可验通路；但“70% 配图有用率”必须人工数过才算数。
2. **拿 3 个真实固定测试视频跑人工基线**：不要拿合成 fixture 冒充质量数据。顺手把每张帧标成有用/没用，攒一个 100 张的回归集；桌面助手也在这 3 个视频上逐一试 B 站、浏览器多标签、本地播放器。
3. **把播放位置做成帧级**：现在桌面助手读的是 `ui_state.json`（最后一次点章节/定位），不是浏览器实时的 `currentTime`。要真做到“看到哪讲到哪”，需要自定义播放器组件或浏览器扩展上报秒数。
4. **补 `no_spoiler_beyond_section`**：需要课程目录或课程集数上下文，当前报告明确标为未判定。
5. **修 `_extract_scene` 的时间戳精度**：pts 数与文件数不一致时已经标记 `timestamp_uncertain` 并在报告警告，但根治要用更可靠的方式取帧时间。
6. **给 ASR 做首次模型下载引导**：`faster-whisper` 代码路径已写，但大模型下载需要网络和磁盘。
7. **用一段真实会议录音验收逐节骨架**：会议/培训的逐节骨架已按场景写进代码，链路测过，但没有真实素材验证输出质量；有 30 分钟以上录音时压测一次 `compact_note_max_seconds` 的回退路径。

这些问题没有被藏起来。它们就是下一轮迭代的清单。