import type { FocusStatsLocal } from "../reviewTypes";
import { weekdayLabel } from "../reviewFormat";

interface FocusCardProps {
  focus: FocusStatsLocal;
}

const SOURCE_LABEL: Record<string, string> = {
  classroom: "课堂",
  review: "复盘",
  quiz: "小测",
  other: "其他",
};

function metric(value: number | undefined): string {
  const v = value ?? 0;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

export function FocusCard({ focus }: FocusCardProps) {
  const days = focus.days ?? [];
  const max = Math.max(1, ...days.map((day) => day.minutes));
  const breakdown = focus.breakdown ?? {};
  const manual = breakdown.manual_minutes ?? focus.manual_minutes ?? 0;
  const auto = breakdown.auto_minutes ?? focus.auto_minutes ?? 0;
  const bySource = Object.entries(breakdown.by_source ?? focus.by_source ?? {}).filter(
    ([, minutes]) => (minutes ?? 0) > 0,
  );

  return (
    <article className="rounded-[14px] border border-line bg-surface p-5 shadow-[var(--shadow-1)]" aria-label="专注统计">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="font-serif text-[19px] font-bold text-ink">专注统计</h2>
        <span className="text-[12px] text-ink-3">近 7 天</span>
      </div>
      <p className="mt-1.5 text-[12px] leading-5 text-ink-3">
        打开课堂、复盘或小测时自动计时（仅页面在前台），桌面专注模式也计入。
      </p>

      <div className="mt-4 grid grid-cols-3 gap-2">
        <div className="rounded-[10px] bg-surface-2 px-3 py-2.5">
          <strong className="block font-serif text-[22px] leading-7 text-ink">{metric(focus.today_minutes)}</strong>
          <span className="text-[11px] text-ink-3">今日 / 分钟</span>
        </div>
        <div className="rounded-[10px] bg-surface-2 px-3 py-2.5">
          <strong className="block font-serif text-[22px] leading-7 text-ink">{metric(focus.week_minutes)}</strong>
          <span className="text-[11px] text-ink-3">本周 / 分钟</span>
        </div>
        <div className="rounded-[10px] bg-surface-2 px-3 py-2.5">
          <strong className="block font-serif text-[22px] leading-7 text-ink">{focus.streak_days}</strong>
          <span className="text-[11px] text-ink-3">连续 / 天</span>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-2 text-[12px] text-ink-2">
        <span className="focus-chip">自动 {metric(auto)} 分钟</span>
        <span className="focus-chip">手动 {metric(manual)} 分钟</span>
        {bySource.map(([source, minutes]) => (
          <span key={source} className="focus-chip">
            {SOURCE_LABEL[source] ?? source} {metric(minutes)} 分钟
          </span>
        ))}
      </div>

      <div className="mt-4 flex h-[86px] items-end gap-1.5" aria-label="近 7 天专注时长">
        {days.map((day, index) => {
          const height = day.minutes > 0 ? Math.round(10 + (day.minutes / max) * 54) : 4;
          const isToday = index === days.length - 1;
          return (
            <div key={day.date} className="flex min-w-0 flex-1 flex-col items-center gap-1.5" title={`${day.date} · ${metric(day.minutes)} 分钟`}>
              <div
                className={`w-full rounded-t-[4px] ${isToday ? "bg-accent" : day.minutes > 0 ? "bg-green/55" : "bg-line"}`}
                style={{ height }}
              />
              <span className={`text-[10.5px] ${isToday ? "font-semibold text-accent" : "text-ink-3"}`}>
                {weekdayLabel(day.date)}
              </span>
            </div>
          );
        })}
      </div>
      <p className="mt-2 text-[11.5px] leading-5 text-ink-3">只记录学习专注时长，不换算积分，也不做排行榜。</p>
    </article>
  );
}
