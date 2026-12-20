# ClassMate 跟播上报浏览器扩展

把浏览器页面里 `<video>` 的真实播放位置（`currentTime` / `paused`）上报到本机
ClassMate 本地服务，供桌面课伴读取“正在跟播”的位置。**需要手动安装本扩展后才生效；
不安装时，系统保持原有的前台窗口识别回退行为，不受影响。**

## 文件清单

| 文件 | 作用 |
| --- | --- |
| `manifest.json` | Manifest V3 清单；声明最小权限（`storage` + 本地服务 host 权限） |
| `content.js` | 注入白名单页面；遍历可见/可播放 `<video>` 读取播放位置，节流后转发给后台；带 SPA 路由适配与只读调试标记 |
| `background.js` | Service Worker；真正向本地服务发 HTTP 请求，携带配置的 token；兼容旧 `204` 与新 `200 matched:false` 两种未匹配语义，都不算错误 |
| `options.html` / `options.css` / `options.js` | 设置页：填写本地服务地址（baseUrl）和 token |
| `README.md` | 本说明 |

扩展无需构建，保持原生 JS / HTML / CSS。

## 白名单站点（content script 匹配）

- B 站：`*://*.bilibili.com/video/*`
- YouTube：`*://*.youtube.com/watch*`、`*://*.youtube.com/shorts/*`
- 抖音：`*://*.douyin.com/video/*`、`*://*.douyin.com/note/*`
- 小红书：`*://*.xiaohongshu.com/explore/*`、`*://*.xiaohongshu.com/discovery/item/*`

非白名单站点不注入、不上报。生产清单里**不写** `127.0.0.1`；本地联调由测试脚本在
临时副本的 `matches` 上临时追加回环地址，生产 `manifest.json` 保持不变。

## 安装步骤（Chrome / Edge）

1. 打开浏览器扩展管理页：
   - Chrome：地址栏输入 `chrome://extensions`
   - Edge：地址栏输入 `edge://extensions`
2. 打开右上角「开发者模式」（Edge 为「开发人员模式」）。
3. 点「加载已解压的扩展程序」，选择本目录
   `extensions/classmate-presence/`。
4. 扩展列表里出现「ClassMate 跟播上报」后，点它的「详情」/「选项」打开设置页。

## 配置 baseUrl 与 token

### 本地服务地址 baseUrl

- 默认 `http://127.0.0.1:8765`（与后端 `Settings.api_port` 默认值一致）。
- 如果本机服务改了端口（环境变量 `CLASSMATE_API_PORT`），这里填对应的
  `http://127.0.0.1:<端口>` 或 `http://localhost:<端口>`，末尾斜杠会被自动去掉。

### 访问令牌 token

令牌就是后端鉴权 token，来源优先级：

1. 环境变量 `CLASSMATE_API_TOKEN`（若设置）；
2. 否则取数据目录下的 `api.token` 文件（仓库内默认路径为 `data/api.token`，
   内容为一串十六进制随机字符）。

在设置页把这串令牌粘贴到「访问令牌（token）」框，保存即可。token 只存在浏览器
本地存储（`chrome.storage.local`），不会发送给其他站点。

> 找不到 `data/api.token` 时：启动一次本地服务（`start.bat` 或
> `python -m classmate.api`），后端会自动生成该文件；也可以直接查看该文件内容。

## 验证是否生效

1. 先在 ClassMate 里已经有一门对应课程（已有 run）。
2. 打开该课程对应的 B 站 / YouTube / 抖音 / 小红书视频页并播放。
3. 任选其一观察：
   - **状态文件**：查看 `data/videos/<run_id>/ui_state.json`，应看到
     `t` 随播放推进、`source` 为 `"player"`、`playing` 反映暂停/播放；
     刚上报后的短时间内 `fresh` 为 `true`。
   - **桌面课伴小页**：接上该课程后应显示“正在跟播”并跟随播放头位置。
4. 打开一个 ClassMate 里没有课程的视频：后端记录一条轻量 `watching` 快照
   （不建课、不写 `ui_state.json`），扩展静默成功，不报错刷屏。

## 上报协议

- 方法 / 路径：`POST {baseUrl}/api/v1/presence`
- 请求头：`Content-Type: application/json`、`X-ClassMate-Token: <token>`
- 请求体字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `url` | string | 当前页面 URL，必填，`http/https`，长度 ≤ 2048 |
| `title` | string \| null | 页面标题，可选，后端截断到 ≤ 200 字 |
| `current_time` | number | 播放位置（秒），非负；兼容旧字段 `time` |
| `playing` | bool | 是否在播放（`!paused && !ended`） |
| `has_video` | bool \| null | 页面是否有可见/可播放 `<video>`；旧客户端缺省时后端按 `true` 处理 |
| `timestamp` | number | 可选，客户端 epoch 秒，仅记录、非负 |
| `run_id` | string | 可选；显式指定时必须对应已有课程 |
| `source` | string | 固定 `"player"` |

- 后端三分支响应：
  - **匹配到已有课程**（`has_video` 非 false）：写该 run 的 `ui_state.json`，
    返回 `200`，`matched=true`，体内含 `run_id`、`t`、`playing`、`source`、
    `fresh`、`updated_at`。run 状态优先，`watching` 不覆盖 run。
  - **未匹配到 run**（`has_video` 非 false）：写轻量 `watching` 快照
    （`url/title/current_time/playing/has_video/received_at`），返回 `200` JSON，
    `matched=false`、`reason="watching"`，并带 `t/playing/source/fresh/updated_at`；
    不再返回旧的 `204`。
  - **`has_video=false`**（图文 / 主页 / 搜索页）：**绝不写任何 `ui_state.json`**，
    只写一条 `has_video=false` 的否定 `watching` 帧，返回 `200` JSON，
    `matched=false`、`reason="watching"`、`playing=false`。
  - `401`：缺少或无效 token；`422`：参数不合法。

- 后台 SW 同时兼容旧后端的 `204`：`204` 与 `200 matched:false` 都视为静默成功，
  只有 `!res.ok` 或请求不可达才记为失败。

## 信号采集与节流

- `timeupdate` 最多每 3 秒上报一次；`play` / `pause` 是状态切换，走强制上报，
  不被 3 秒节流压住。
- **可见性判定**：遍历所有 `<video>`，过滤 `display:none`、`visibility:hidden`、
  宽或高为 0 的元素；没有可见视频时 `has_video=false`。
- **无视频页也上报一帧**：图文 / 主页 / 搜索页不静默跳过，主动上报
  `has_video:false`，用于把“当前页没有视频”和“扩展没在上报”区分开。
- **SPA 适配**：监听 `popstate` / `hashchange`，包装 `history.pushState` /
  `replaceState`，并每 1 秒轮询比对 `location.href`；路由变化后约 400ms 等
  `<video>` 挂载完成，强制上报新页首帧（节流不压住路由切换后的第一次上报）。
- 媒体事件直接挂在 `<video>` 元素上（部分页面不冒泡到 document）；1 秒轮询补挂
  SPA 后新挂载的 video；挂上监听时若已在播放，补一帧。
- 调试标记（只读，供 DevTools / 自动化验收）：
  `window.__classmate_presence = { loaded, reports, url, hasVideo }`，同一份 JSON
  也写到 `document.body.dataset.presence`，便于跨世界读取。
- 请求由后台 Service Worker 发出，绕开页面上下文的 CORS 限制；host 权限只
  授予本机回环地址，不授予视频站点。

## 已知限制

- 服务端按已有 run 的 `source_url` / BVID 做规范化匹配，**不联网解析短链**
  （如 `b23.tv`）；短链需先经过正常接入流程落库。
- 扩展只上报播放位置，不负责下载、转写或建课；未匹配时不创建新课程。
- `fresh`（是否“跟播中”）由后端按 20 秒新鲜窗口判定，控制器再结合
  `source == "player" and fresh` 展示；扩展只写状态，不改这个判定。
- 陌生视频页如果停留时间短于 3 秒节流窗口，`watching` 里的播放头可能停在
  接近 0 的首帧位置，后续帧才会推进；这是节流时序现象，不是后端漏写。

## 真实验收记录

> 本轮用**真实浏览器 + 真实加载的扩展 + 本地真实可播放视频**做端到端联调；
> Chrome 与 Edge 各跑一遍独立临时实例。证据 JSON 中 token 已脱敏。

### 复现脚本与产物

- 可复现脚本：`scripts/presence_extension_check.py`（仓库根目录，用项目 `.venv` 运行）
  ```
  .venv/Scripts/python.exe scripts/presence_extension_check.py --browser both
  ```
  参数：`--browser chrome | edge | both`。
- 证据 JSON：`artifacts/self-check/latest/presence-extension-real.json`
- 截图：`artifacts/self-check/latest/presence-extension.png`（本地真实 `<video>`
  播放态，状态行显示 `currentTime=0.75 paused=false ended=false`）、
  `artifacts/self-check/latest/presence-extension-options.png`（设置页保存后“已保存”）

### 联调环境（全部为临时资源，未污染生产）

- 浏览器：
  - Chrome for Testing `159.0.8154.6`（ms-playwright 内置 Chromium）。
  - Edge `159.0.4402.55`（系统安装版）。
- 本轮临时端口：Chrome API `8797` / 静态页 `8798` / CDP `19096`；
  Edge API `8807` / 静态页 `8808` / CDP `19195`。每浏览器独立临时
  `data_dir`、临时随机 token、独立临时 profile 与独立进程；CDP 端口随机，
  避免上一轮残留实例占住固定端口。
- 生产 API（`8788` / 默认 `8765`）未重启、未写入；生产 `manifest.json` 未改动，
  仅在临时副本的 `content_scripts.matches` 追加了回环地址用于本地联调。
- 预置一条 `source_url` 指向本地测试页的 run；视频由 ffmpeg/libx264 生成 12 秒
  真实 mp4（非伪造 `currentTime`），测试页经本地 HTTP 提供。

### 本地联调链路实测结果（两个浏览器一致）

| 阶段 | 上报 / 状态（本轮实测） | 控制器 `_live` | meta 文案 |
| --- | --- | --- | --- |
| 匹配课程 · 播放中 | 各收到 6 次 `presence`；`source=player`、`playing=true`、`fresh=true`，播放头随真实视频推进 | `true` | `当前 00:06 · 正在跟播` |
| 暂停后 | 再次上报，`playing=false`、`fresh=true`（Chrome `t≈8.39`，Edge `t≈8.68`） | `false` | 暂停不再跟播 |
| TTL 过期 | 关页停止上报；等待超过 20 秒新鲜窗口后 `fresh=false` | `false` | — |
| 图文 / 非视频页 | 上报一帧 `has_video=false`、`playing=false`；不写任何 `ui_state` | — | — |
| SPA 切换 | 切换前 `has_video=false`；`#/video` 路由后 `has_video=true`，首帧 `t≈0.43`（Chrome）/`0.39`（Edge） | — | — |
| 陌生视频（无对应 run） | 写入 `watching`（`has_video=true`、`fresh=true`、标题“陌生联调视频”）；不建课、不写 `ui_state` | — | `你正在看《陌生联调视频》，播放到 00:00，正在播放。` |

- 播放位置随真实视频推进（页面 `currentTime` 由 0 持续推进），状态文件 `t` 同步更新；
  逐次采样的精确数值以证据 JSON 为准。
- `fresh` / TTL 语义：新鲜窗口 20 秒；窗口内 `fresh=true`，超过后 `fresh=false`。
  控制器 `_live` 判定为 `source == "player" and fresh and playing`（比后端 presence
  多带 `playing` 条件）；暂停时即使 `fresh=true`，`_live` 也为 `false`。

### 真实站点探测（尽力而为，如实记录）

| 站点 | 结果 | 说明 |
| --- | --- | --- |
| bilibili（`BV14Cetz4E43`） | **两个浏览器均覆盖** | 页面标题“8小时带你快速入门Go语言_哔哩哔哩_bilibili”，`has_video=true`、`playing=true`，播放头 `t≈3.06`（Chrome）/`5.72`（Edge）后推进；探测脚本在页面内把 video 静音并调用 `play()` 以通过自动播放策略 |
| YouTube（`watch?v=dQw4w9WgXcQ`） | **未覆盖** | 两个浏览器最终落点均为 `chrome-error://chromewebdata/`（网络不可达错误页），未进入播放器、无 beacon；本轮环境下无法验证 YouTube 页面内行为 |

### 联调中发现并处理的问题

1. **脚本侧 · 扩展后台目标发现失败**：上一轮残留 Chrome 占住固定调试端口，新实例
   扩展挂不上；改为每浏览器随机 CDP 端口，退出时 `taskkill /T /F` 整树清理。
2. **脚本侧 · 设置页 DOM 未就绪**：选项页表单未就绪就保存，导致 `chrome.storage.local`
   未写入；脚本已等待选项页就绪后再保存（属测试脚本问题，非扩展缺陷）。
3. **媒体事件不冒泡**：部分页面的 `play/pause/timeupdate` 不冒泡到 document；
   改为直接挂 `<video>` 元素并 1 秒轮询补挂新 video。
4. **暂停被节流压住**：`play/pause` 改为强制上报，不被 3 秒节流压住。
5. **控制器选课路径**：手动选课（`source=manual`）的 meta 固定为“手动选课”，不会
   出现“正在跟播”；E2E 验证跟播文案时走控制器自动选课路径，与真实自动匹配后的状态一致。

### 未覆盖项（如实记录）

- **YouTube 真实页面未覆盖**：本轮环境网络不可达（错误页）；站点内的自动播放策略、
  同意页跳转、多 frame / 自定义播放器（非原生 `<video>`）等行为未验证。
- 未验证真实用户手势下的播放 / 暂停；本地测试页为静音自动播放（`muted autoplay`）。
- 未覆盖短链（如 `b23.tv`）联网解析：后端按已有 run 的 `source_url` 规范化匹配，不解析短链。
- 抖音 / 小红书真实页面本轮未在脚本里跑探测（清单已补匹配规则，信号逻辑与 B 站 /
  YouTube 共用同一套采集代码）；其页面自定义播放器、图文笔记结构待后续真机验证。
