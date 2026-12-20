import type { PlanItem, Stats } from "../../../shared/api/client";

interface DeskCardProps {
  petMessage: string;
  stats: Stats;
  plan: PlanItem[];
  onPlanClick: (item: PlanItem) => void;
  onImport: () => void;
  empty: boolean;
}

function metric(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

const GUIDE_STEPS = [
  { title: "导入 / 看一段视频", detail: "把第一节课带进来", action: "import" },
  { title: "边听边问", detail: "指到哪里，小页讲到哪里", action: "none" },
  { title: "做一道题", detail: "学完复述或练一题，错题收进复习", action: "none" },
];

export function DeskCard({ petMessage, stats, plan, onPlanClick, onImport, empty }: DeskCardProps) {
  const doneCount = plan.filter((item) => item.done).length;
  return (
    <aside className="desk-card" aria-label="小页今日学习签">
      <div className="desk-head">
        <span className="stamp">今日学习签</span>
        <span className="mono">小页 · 陪你学</span>
      </div>

      <div className="pet-stage">
        <div className="speech">{petMessage}</div>
        <img src="/pet/xiaoye_wave.png" alt="小页朝你挥手" />
      </div>

      {empty ? (
        <ol className="guide-list" aria-label="三步上手">
          {GUIDE_STEPS.map((step, index) => (
            <li key={step.title}>
              {step.action === "import" ? (
                <button type="button" className="plan-row" onClick={onImport}>
                  <span className="plan-index">{String(index + 1).padStart(2, "0")}</span>
                  <span className="plan-body">
                    <b>{step.title}</b>
                    <small>{step.detail}</small>
                  </span>
                </button>
              ) : (
                <div className="plan-row guide-row">
                  <span className="plan-index">{String(index + 1).padStart(2, "0")}</span>
                  <span className="plan-body">
                    <b>{step.title}</b>
                    <small>{step.detail}</small>
                  </span>
                </div>
              )}
            </li>
          ))}
        </ol>
      ) : (
        <>
          <div className="stat-strip">
            <div>
              <strong>{metric(stats.focus_minutes_today)}</strong>
              <span>今日专注 / 分钟</span>
            </div>
            <div>
              <strong>{stats.streak_days}</strong>
              <span>连续学习 / 天</span>
            </div>
            <div>
              <strong>{stats.due_review_count}</strong>
              <span>待复盘错题</span>
            </div>
          </div>

          <div className="plan-title">
            <span>今天的三步</span>
            <span>{doneCount} / {plan.length || 3} 完成</span>
          </div>
          <ol className="plan-list">
            {plan.map((item, index) => (
              <li key={item.id} className={index === 0 && !item.done ? "now" : undefined}>
                <button type="button" className="plan-row" onClick={() => onPlanClick(item)}>
                  <span className="plan-index">{String(index + 1).padStart(2, "0")}</span>
                  <span className="plan-body">
                    <b>{item.label}</b>
                    <small>{item.href.startsWith("/classroom") ? "在沉浸课堂里完成" : item.href === "/review" ? "打开错题复习" : "把第一节课带进来"}</small>
                  </span>
                  <span className={`plan-tag ${item.done ? "done" : index === 0 ? "now" : "todo"}`}>
                    {item.done ? "已完成" : index === 0 ? "进行中" : "待开始"}
                  </span>
                </button>
              </li>
            ))}
          </ol>
        </>
      )}
    </aside>
  );
}
