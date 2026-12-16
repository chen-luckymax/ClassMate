# 交付前自检（self_check）

每次改完课伴网页或桌面端，重启服务后先跑：

```powershell
cd C:\Users\陈懒人\Desktop\classmate\code\ClassMate-v0.4.0
.\.venv\Scripts\python.exe scripts\self_check.py
```

全部通过才可提交/推送。报告与截图在 `artifacts/self-check/latest/`（`report.json`、`web-block1.png`、`web-block2.png`、`web-settings.png`、`desktop.png`、`desktop-orb.png`、`desktop-panel.png`）。

## 它会检查什么（都对应真实踩过的坑）

1. **全量测试**：`pytest -q`，任何一条失败即失败（含桌面按钮可按、切到别的窗口仍接住课程、手动换课、无黑框焦点环、大肥鱼多状态动画）。
2. **代码体检**（`scripts/code_audit.py`）：
   - 所有 Python 文件可解析、内部导入不悬空；
   - 从真实入口（`ui/app.py`、`python -m classmate`、`classmate.cli`）出发没有被遗忘的死模块；
   - 单文件 ≥1500 行或单函数 ≥200 行直接失败，超过 800/120 行在提醒里点名。
3. **皇冠图标资产**：`assets/classmate.png` 必须 ≥256 且正方形、透明底、有明显细节（防止又变成低清/空白图）。
4. **全部笔记去重不变量**：对 `data/videos/*/note.md` 跑 `normalize_note_markdown`：
   - 规范化必须幂等；
   - 不能再残留 `figures/code_*`、`figures/change_code_*` 截图和 ` ```text ` 输出文本；
   - 原有代码块和运行结果图不能被误删。
5. **真实网页 E2E（无头 Chrome CDP）**：
   - 打开听课页停在最上面（`stMain.scrollTop == 0`），不是页面最下面；
   - 浏览器标签 favicon 是内置皇冠 data URL，页面左上角 logo 正常加载；
   - 底部「第 1 / N 块」与笔记面板中心对齐（误差 ≤2px）；
   - 页面无 Streamlit 报错组件、无 `removeChild` 等乱码；p17 不再出现重复的 `{"Age":24}` 输出文本；
   - 先滚到页面底部，再点「下一块」：切到第 2 块且回到页首（`scrollTop == 0`）；
   - 设置页没有 JSON 画像多行输入框。
6. **真实桌面课伴（Windows）**：
   - 桌面进程存活，DPI awareness == 2（防止 125% 缩放下整窗发糊）；
   - 可见悬浮球窗口属于桌面进程，物理尺寸 ≥ 72×72；
   - 打开面板后 `desktop_state.json` 必须已经接上课程（`run_id` 非空），允许 `auto/recent/manual`；
   - 真屏截取悬浮球两帧，像素必须有可见变化（证明大肥鱼动画真的在跑，不是静态壳子）；
   - 用系统鼠标事件真实点击悬浮球：`panel_open` 必须变成 `true`，再点能收起；
   - 面板窗口可见且物理尺寸 ≥ 500×700，截图不是一片纯色；
   - 自检结束恢复点击前的面板开合状态。

## 常用参数

- `--skip-pytest`：只快速验证静态数据 + 网页 + 桌面（改版式迭代时用）。
- `--no-desktop`：没有桌面会话时跳过桌面实测。
- `--no-web`：跳过 Chrome 实测。

服务没启动时先 `start.ps1`；自检会直接报「8501 未就绪」，不会假装通过。