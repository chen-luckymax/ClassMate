import type { Health } from "../../../shared/api/client";

interface ServiceCardProps {
  health: Health | null;
}

export function ServiceCard({ health }: ServiceCardProps) {
  const healthy = health?.status === "ok";
  const worker = health?.worker;
  return (
    <section className="settings-card service-card" aria-label="本地服务状态">
      <div className="settings-card-head">
        <h2>本地服务</h2>
        <span className={`status-pill${healthy ? " ok" : ""}`}>{healthy ? "在线" : "未就绪"}</span>
      </div>
      <dl className="service-list">
        <div>
          <dt>API</dt>
          <dd>{health ? `${health.api_version} · ${health.status}` : "读不到健康状态"}</dd>
        </div>
        <div>
          <dt>数据库</dt>
          <dd>{health ? `${health.db.ok ? "正常" : "异常"} · schema v${health.db.schema_version}` : "—"}</dd>
        </div>
        <div>
          <dt>后台任务</dt>
          <dd>{worker ? (worker.running ? "运行中" : worker.enabled ? "未运行" : "已停用") : "—"}</dd>
        </div>
      </dl>
      <p className="service-note">
        旧 8501 与 8090 入口不再随启动脚本自动拉起；新端和小页共用 8788 本地 API。
      </p>
    </section>
  );
}