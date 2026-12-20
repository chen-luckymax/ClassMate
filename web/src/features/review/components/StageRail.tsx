import type { ReviewStats } from "../../../shared/api/client";

interface StageRailProps {
  stats: ReviewStats;
  practicing: boolean;
}

export function StageRail({ stats, practicing }: StageRailProps) {
  const steps = [
    {
      no: "01",
      title: "待复习",
      value: `${stats.due_count} 道到点`,
      hint: stats.scheduled_count > 0 ? `另有 ${stats.scheduled_count} 道已排期` : `队列共 ${stats.pending_count} 道`,
      tone: "border-accent/30 bg-accent-soft/60 text-accent",
    },
    {
      no: "02",
      title: "正在练",
      value: practicing ? "专注这一题" : "今天已清完",
      hint: `今日已练 ${stats.answered_today} 次 · 记住 ${stats.correct_today} 次`,
      tone: "border-line bg-surface text-ink",
    },
    {
      no: "03",
      title: "已掌握",
      value: `${stats.mastered_count} 道`,
      hint: "真正弄懂后再收进来",
      tone: "border-green/25 bg-green-soft/60 text-green",
    },
  ];

  return (
    <section className="grid grid-cols-1 gap-3 sm:grid-cols-3" aria-label="复盘三步">
      {steps.map((step) => (
        <div key={step.no} className={`rounded-[12px] border px-4 py-3 ${step.tone}`}>
          <div className="flex items-baseline justify-between gap-2">
            <span className="font-mono text-[11px] tracking-[0.18em] opacity-70">{step.no}</span>
            <span className="font-serif text-[17px] font-bold">{step.title}</span>
          </div>
          <div className="mt-1 text-[15px] font-semibold">{step.value}</div>
          <div className="mt-1 text-[12px] leading-5 opacity-75">{step.hint}</div>
        </div>
      ))}
    </section>
  );
}