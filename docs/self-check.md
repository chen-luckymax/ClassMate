# 交付前自检（self_check）

每次改完课伴网页或桌面端，重启服务后先跑：

```powershell
cd C:\Users\陈懒人\Desktop\classmate\code\ClassMate-v0.4.0
.\.venv\Scripts\python.exe scripts\self_check.py
```

全部通过才可提交/推送。报告与截图在 `artifacts/self-check/latest/`（`report.json`、`web-block1.png`、`web-block2.png`、`web-settings.png`、`desktop.png`、`desktop-orb.png`、`desktop-panel.png`）。

## 它会检查什么（都对应真实踩过的坑）

1. **全量测试**：`pytest -q`（当前 445 项），任何一条失败即失败（含桌宠 PySide6 离屏交互：按钮/发送/回车/换课/拖拽/缩放/语音开关与报错/长回答滚动/时间戳链接、切到别的窗口仍接住课程、旧 Tk 兼容、无黑框焦点环；另含形象与动作库专项：17 张 512px 透明立绘 + 眨眼帧逐张校验、21 套动作不是只左右晃、眨眼关键帧与无整图镜像、右键动作菜单分组/emoji/逐项能触发、快捷互动、点击弹性反馈、悬停指针视差、四档尺寸持久化、气泡/置顶/隐藏开关及持久化、2.5D 体积光/透视渲染像素差异、对话气泡逐字防裁切且点击穿透自动消失、拖动变惊讶姿势、猛晃会闹脾气、空闲随机动作不重复；以及陪伴能力：专注 25/5 计时/日志/汇总、勿扰/减少动态门控与隐私、隐藏停表、对话历史上限 40 条、问答卡三页签、做一题加载/提交/空态/过期结果忽略、错题优先与每日提醒、笔记小测判分与不确定门控、甩出物理落地反弹静止）。
2. **代码体检**（`scripts/code_audit.py`）：
   - 所有 Python 文件可解析、内部导入不悬空；
   - 从真实入口（`ui/app.py`、`python -m classmate`、`classmate.cli`）出发没有被遗忘的死模块；
   - 单文件 ≥1500 行或单函数 ≥200 行直接失败，超过 800/120 行在提醒里点名。
3. **皇冠图标资产**：`assets/classmate.png` 必须 ≥256 且正方形、透明底、有明显细节（防止又变成低清/空白图）。
4. **桌宠素材与 2.5D 动作库**：`assets/pet/` 必须齐 17 张 512px RGBA 且各不相同、透明角与主体面积达标，并含独立原创眨眼帧；`assets/pet/manifest.json` 的画布 512、脚底锚点 (0.5, 0.955)、动作表、眨眼关键帧与帧文件必须和代码一致；四档尺寸固定为 96/112/136/168；每个菜单动作都有 emoji 和 ≥4 条台词；每个动作采样点都必须产生 yaw/pitch 深度变化，转圈保持 ≥0.70 宽度且转角 ≥25°，点击必须触发 `bounce` 爆点反馈，任何动作不得整图镜像。
5. **桌宠陪伴能力**：`pet_focus.FocusTimer` 25/5 分钟专注与休息可完成并计数；`pet_window.py` 隐藏事件必须 `self._timer.stop()` 且实现 `set_quiet` / `set_reduced_motion`；`pet_controller.refresh()` 在勿扰时必须跳过前台窗口探测；问答卡必须含 `switch_tab`、`refresh_practice`、`_submit_practice`、`quizFinished`、`quiz_tab_btn`、`show_focus_summary`；桌宠菜单必须含「📝 做一题」「🧠 小测一题」「💗 互动小页」「⏱️ 专注陪伴」「🤫 勿扰模式」「🌀 减少动态」入口；对话历史上限固定 40 条。
6. **桌宠质感与学习闭环**：验证眨眼关键帧与 `wind` 随动信号、全动作无整图镜像、渲染层 8 段切片随动与双 pose 交叉淡入；甩出物理能落地/反弹/静止且不越界；笔记小测能抽出确认题、错题选项判分正确、候选不足返回 `uncertain` 且不瞎判、结果 HTML 转义；错题队列按最近一次未通过聚合、错题优先、每日只提醒一次、通过后写回已掌握概念；专注日志正确统计今日次数/分钟/休息与连续天数。
7. **全部笔记去重不变量**：对 `data/videos/*/note.md` 跑 `normalize_note_markdown`：
   - 规范化必须幂等；
   - 不能再残留 `figures/code_*`、`figures/change_code_*` 截图和 ` ```text ` 输出文本；
   - 原有代码块和运行结果图不能被误删。
8. **真实网页 E2E（无头 Chrome CDP）**：
   - 打开听课页停在最上面（`stMain.scrollTop == 0`），不是页面最下面；
   - 浏览器标签 favicon 是内置皇冠 data URL，页面左上角 logo 正常加载；
   - 底部「第 1 / N 块」与笔记面板中心对齐（误差 ≤2px）；
   - 页面无 Streamlit 报错组件、无 `removeChild` 等乱码；p17 不再出现重复的 `{"Age":24}` 输出文本；
   - 先滚到页面底部，再点「下一块」：切到第 2 块且回到页首（`scrollTop == 0`）；
   - 设置页没有 JSON 画像多行输入框。
9. **真实桌面课伴（Windows）**：
   - 桌面进程存活且 `desktop_state.json.engine == "pyside6"`（防止又跑回旧 Tk 壳子），包含 `focus` / `dnd` 字段（防止旧版本进程仍在跑），DPI awareness == 2；
   - 可见桌宠小页窗口属于桌面进程，物理尺寸 ≥ 72×72，窗口是 `WS_EX_LAYERED + TOPMOST + TOOLWINDOW`（真逐像素透明、置顶、不占任务栏），且没有跑出屏幕；
   - 用系统鼠标事件真实点击桌宠：`panel_open` 必须变成 `true`，再点能收起，且 `desktop_state.json` 已接上课程（`run_id` 非空，允许 `auto/recent/manual`）；
   - 真屏截取小页两帧，像素必须有可见变化（证明待机/动作动画真的在跑，不是静态壳子）；桌面实测同时保留被动作特效与气泡包围的截图，防止只剩五张静态图或黑边虚线；
   - 问答卡窗口可见、物理尺寸 ≥ 500×700、同样逐像素透明置顶、不出屏、不挡住小页窗口、截图不是一片纯色；
   - 按全局热键 `Ctrl+Alt+C`（如果配置了默认热键）必须真的能打开再收起问答卡；
   - 自检结束恢复点击前的面板开合状态。

## 常用参数

- `--skip-pytest`：只快速验证静态数据 + 网页 + 桌面（改版式迭代时用）。
- `--no-desktop`：没有桌面会话时跳过桌面实测。
- `--no-web`：跳过 Chrome 实测。

服务没启动时先 `start.ps1`；自检会直接报「8501 未就绪」，不会假装通过。