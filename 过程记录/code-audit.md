# 代码体检与桌面课伴重构记录

## 怎么跑

```powershell
cd C:\Users\陈懒人\Desktop\classmate\code\ClassMate-v0.4.0
.\.venv\Scripts\python.exe scripts\code_audit.py
```

`scripts/self_check.py` 每次都会自动跑这项体检，结果不再是摆设。

## 体检口径

- 所有 `.py` 文件能否正常解析（兼容 UTF-8 BOM）。
- 从真实入口 `ui/app.py`、`python -m classmate`、`classmate.cli` 出发做导入可达性分析；只被测试使用的后端模块（如 `classmate.live`）不算死代码。
- 死模块、内部导入悬空、同文件顶层重名定义 → 直接失败。
- 单文件 ≥ 1500 行或单函数 ≥ 200 行 → 直接失败；≥ 800 行 / ≥ 120 行进入提醒名单，防止继续堆积。

## 这次体检做了什么

1. **删除死模块 `ui/live.py`**：旧版旁听网页遗留，入口、桌面端和其他模块都不再引用；后端 `classmate/live.py` 仍被 CLI 和测试使用，保留。
2. **拆桌面大一统模块**：原 `classmate/desktop.py` 1964 行同时承担窗口、对话、语音、课程匹配和系统窗口探测。现在拆成：
   - `classmate/desktop.py`（1117 行）：控制器——课程接入/切换、状态刷新、问答与语音流程、生命周期。
   - `classmate/desktop_ui.py`（642 行）：面板与悬浮球布局、Tk 按钮/输入框事件、窗口定位。
   - `classmate/desktop_runs.py`（435 行）：课程匹配、播放头读写、Windows 前台窗口与地址栏探测、状态文件。
   - `classmate/desktop_mascot.py`（432 行）：大肥鱼多状态动画（Pillow 程序化绘制，无位图糊边；绘制按徽章/鱼身/表情/特效拆分）。
   - `classmate/desktop_theme.py`、`desktop_practice.py`、`desktop_voice.py` 继续各管主题、练习窗、录音。
3. **抽出 `classmate/http_utils.py`**：本机 profile/API 客户端明确 `trust_env=False`，LLM 客户端在代理环境变量异常（例如 Windows 下裸 IPv6 `NO_PROXY` 导致 httpx 崩溃）时回退直连，不再一启动就报 `Invalid port`。
4. **修复桌面悬浮窗交互**：
   - 切到豆包/聊天等非视频窗口时不再清空课程；没有匹配时自动接上最近一节课（`match_source=recent`），所有主要按钮保持真正可用。
   - 「换课」可列出课程手动切换，手动选课后不会被自动识别抢回去；可随时切回「自动跟随当前视频」。
   - 打开网页、定位时间、问课伴、语音、练一题、建笔记都有真实行为；没有任何笔记时点击也会给出明确引导而不是灰着装死。
   - 去掉 Tk 按钮的虚线焦点框和输入框黑边；滚动条改成无箭头的细条；问答区支持鼠标滚轮。
5. **大肥鱼悬浮球与标题栏动画**：圆章徽章内的胖鱼戴小皇冠，待机呼吸/眨眼/吐泡，悬停变亮，思考冒泡，语音时张嘴+声波，答对/答完开心眯眼+星星；窗口背景透明角使用同色键，无黑色矩形边。

## 当前基线

- Python 文件：134 个，共 26,820 行；入口可达模块 58 个；死模块 0 个。
- 提醒名单（未阻塞，已记录供后续拆）：`desktop.py` 1117 行、`scanner.py` 1032 行、`orchestrator.py` 909 行；长函数 6 个（最长 `desktop_practice._build` 175 行）。
- 新增防回归检查：`tests/test_desktop.py` 覆盖最近课程回退、切窗保持、手动换课、按钮真实可点、无焦点黑框、大肥鱼状态帧；`scripts/self_check.py` 真屏检查悬浮球动画像素变化与面板必须已接课。