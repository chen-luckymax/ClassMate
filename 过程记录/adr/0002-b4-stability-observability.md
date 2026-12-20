# ADR 0002：B4 稳定性、可观测与交付门禁

- 状态：已接受（2026-12-17）
- 决策者：ClassMate 开发/维护者视角
- 相关文档：[BACKEND.md](../BACKEND.md)、[B1-PLAN.md](../B1-PLAN.md)、[ARCHITECTURE-AUDIT.md](../ARCHITECTURE-AUDIT.md)

## 背景

B1–B3 已建立 SQLite 单库、持久任务/事件外箱、FastAPI `/api/v1` 与 React 新端；进入 B4 前仍缺三类交付证据：

- 错误路径只在单测零散覆盖，缺少 DB 锁、worker 硬崩溃、磁盘满、备份恢复的成组演练与统一错误语义。
- 长跑脚本仍指向旧 Streamlit `8501`，没有面向新端 API 与 SSE `Last-Event-ID` 重连的浸泡脚本。
- OpenAPI 快照与运行时路由没有自动一致性门禁，日志无结构化文件流，交接文档未记录 B4 操作方式。

## 决策

1. **DB 繁忙统一为 503 业务错误**：`Database.transaction()` 将 SQLite `locked/busy` 的 `OperationalError` 映射为 `StorageError(code="storage_busy", status_code=503)`，由现有错误信封返回；其他 `OperationalError` 原样抛出，避免掩盖真实故障。
2. **备份先验证再离线恢复**：`Database.validate_backup()` 以只读方式校验 `integrity_check` 与架构版本（高于支持版本拒绝）；`Database.restore_from()` 先验证、临时文件复制、原子替换并清理旧的 `-wal/-shm`，明确要求停服务后离线使用。`backup_to()` 同时捕获 `OSError`，磁盘满时包装为 `StorageError(code="backup_failed")` 并清理临时文件。
3. **结构化 JSONL 日志**：`classmate/observability.py` 提供旋转 JSONL 文件（`data/logs/api.jsonl`，默认 2MB × 3）；API 请求守卫记录 `request_id/method/path/status/duration_ms`，不记录 token、请求体或完整对话。控制台输出保持原样。
4. **三项门禁脚本**：
   - `scripts/soak_check.py` 默认探测新端 `http://127.0.0.1:8788/api/v1/health`（JSON `status=ok` 且 `db.ok`），同时把 `api.jsonl` 纳入 Traceback 监控。
   - `scripts/sse_soak.py` 启隔离 API 子进程，持续写入学习事件并按 `Last-Event-ID` 主动重连，断言事件不丢不重不乱序、心跳/内存增长/健康检查合格；默认 60 分钟，支持 `--minutes` 快跑。
   - `scripts/backup_check.py` 对指定数据库做完备份→校验→恢复到新文件→核心表行数比对，永不覆盖活库。
5. **契约快照门禁**：`tests/test_b4_stability.py` 将 `web/src/shared/api/generated/openapi.json` 与 `create_app().openapi()` 做全量对象比较；任何路由/模型改动必须重跑 `scripts/export_openapi.py` 与 `npm run gen:api`。
6. **自检补 API 契约/SSE 握手**：`scripts/self_check.py` 在原有新端今日/导入/设置 CDP 检查前，验证 OpenAPI 核心路径与 SSE 首包 `retry:`。

## 后果

- 正面：DB 锁/崩溃恢复/磁盘满/备份恢复都有可重复自动化测试；SSE 长跑可独立离线执行；日志可直接被浸泡脚本解析；契约漂移在测试阶段即失败。
- 代价：恢复为离线操作，运行中的 API/桌面需先停止；重启后若仍有旧连接需自行断开。SSE 浸泡脚本会启动临时 API 子进程并在结束后清理临时数据目录。
- 已知边界：1 小时整段 SSE 浸泡与桌面长跑需要在本地手工/计划任务中执行（脚本默认即 60 分钟）；Windows 进程内存采样依赖 `classmate.winproc`，非 Windows 下标记 `memory_available=false` 不误判失败。