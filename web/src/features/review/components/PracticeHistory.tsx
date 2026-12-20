import type { ReviewAttemptRecord } from "../reviewTypes";
import { resultLabel, shortDate } from "../reviewFormat";

interface PracticeHistoryProps {
  attempts: ReviewAttemptRecord[];
}

export function PracticeHistory({ attempts }: PracticeHistoryProps) {
  if (attempts.length === 0) return null;
  return (
    <section className="rounded-[10px] border border-line bg-surface-2 px-4 py-3">
      <div className="mb-1.5 text-[12px] font-semibold tracking-wide text-ink-3">作答历史</div>
      <ul className="space-y-1">
        {attempts.slice(0, 5).map((attempt, index) => (
          <li key={`${attempt.at}-${index}`} className="flex items-center gap-2 text-[12.5px] text-ink-2">
            <span className="font-mono text-[11px] text-ink-3">{shortDate(attempt.at) || "未记时间"}</span>
            <span>{resultLabel(attempt.result)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
