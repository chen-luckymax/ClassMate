# ADR 0001：后端地基改造，而非推倒重写

- 状态：已接受（2026-12-17）
- 决策者：ClassMate 开发/维护者视角评审
- 相关文档：[BACKEND.md](../BACKEND.md)、[ENGINEERING.md](../ENGINEERING.md)、[roadmap-v2.md](../roadmap-v2.md)

## 背景

现有后端已经跑通视频 → 字幕/ASR → 审图 → 笔记 → 质检 → 练习判分的完整链路，并有 60 个测试文件与可运行桌面课伴。但审计发现它还不适合承接“多平台自动接入 + 实时陪学 + 懂我的讲解 + React 新端”：

- UI 直接 import 后端模块，现有 HTTP API 仅覆盖少量 run 级能力，新前端接不上今日/课堂/复盘/设置完整闭环。
- 学习者数据分裂在 SQLite、`learner.json`（Python 与 Go 双写）、`pet_review.json`、`pet_focus_log.json` 等多处；实测 SQLite 的 `concepts/pitfalls` 为 0，而 `learner.json` 已有数据。
- 任务运行时是 CLI 子进程 + PID + 日志正则 + `taskkill /F`，缺结构化阶段、恢复、幂等和事件流。
- `api.py` 用标准库手写路由与字典 JSON，无 OpenAPI/版本前缀/错误码/SSE；Go 画像服务无鉴权且与 Python 双写同一文件。
- 来源接入是按 run 调用 yt-dlp/本地文件/手动旁听，缺统一来源适配器、去重缓存、快速路径与隐私策略。

## 决策

**保留教学流水线与领域知识，不推倒重写；在现有仓库内做一次有边界的“地基改造”**：

1. 本地优先模块化单体，SQLite 单库为唯一事实源；只向前迁移与 `VACUUM INTO` 备份；产物文件仍保留。
2. SQLite 持久任务队列 + 阶段 + 租约 + 协作取消 + 事务外箱事件；SSE 消费事件，不扫日志。
3. FastAPI + Pydantic v2 提供 `/api/v1` 契约与 OpenAPI（生成前端 TS 类型）；旧 `api.py`/Streamlit 在迁移期兼容。
4. 来源适配器（Bilibili/YouTube/GenericUrl/LocalFile/LiveLoopback/BrowserContext）统一输出 `SourceDescriptor`；可拿字幕走快速路径，其余旁听兜底。
5. 统一学习者模型（掌握度证据/误解/先修/讲解偏好/可删记忆）与 `tutor` 自适应讲解服务；Go 画像服务改为只读兼容后退役，消灭双写。
6. 旧 `Orchestrator`/`scanner`/`runner` 先由 `LegacyPipelineAdapter` 包住复用，按阶段迁移；旧大文件只减不增。

## 备选方案

| 方案 | 不选原因 |
| --- | --- |
| 推倒重写后端（新语言/微服务） | 丢掉已验证的流水线、提示词、测试与边界处理；24 天内风险不可接受 |
| 只在新前端旁边加补丁接口，不动数据/任务层 | 双写和日志正则继续扩散，1 月后必成屎山；自动接入与自适应讲解无处落脚 |
| 引入 Redis/Celery/Postgres/云同步 | 单机个人使用不需要运维复杂度，违背本地优先与离线可用 |

## 后果

- 正面：一个事实源、一个写入口、一套事件与 API；自动接入、自适应讲解、React 新端与桌面小页共用一套能力；旧功能由测试保护逐步迁移。
- 代价：M1–M3 要并行完成后端 B1–B3；需维护迁移与兼容层；需更新工程规则并补迁移/契约/任务恢复测试。
- 门禁：见 `BACKEND.md` 第 9–10 节；迁移失败/现有测试回归不得进入下一步。