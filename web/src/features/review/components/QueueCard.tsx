import type { ReviewItem } from "../../../shared/api/client";
import { cleanAnswer, dueLabel } from "../reviewFormat";

interface QueueCardProps {
  pending: ReviewItem[];
  activeKey: string;
  busy: boolean;
  onSelect: (item: ReviewItem) => void;
}

function preview(item: ReviewItem): string {
  const text = cleanAnswer(item.question).replace(/\s+/g, " ");
  if (!text) return item.concept || "错题回顾";
  return text.length > 46 ? `${text.slice(0, 46)}…` : text;
}

export function QueueCard({ pending, activeKey, busy, onSelect }: QueueCardProps) {
  return (
    <article className="rounded-[14px] border border-line bg-surface p-5 shadow-[var(--shadow-1)]" aria-label="待复习队列">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="font-serif text-[19px] font-bold text-ink">待复习队列</h2>
        <span className="text-[12px] text-ink-3">{pending.length} 道</span>
      </div>
      {pending.length === 0 ? (
        <p className="mt-3 text-[13px] leading-6 text-ink-2">
          队列是空的。去课堂做一道随堂题，或者让错题先在这里排上队。
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-line">
          {pending.map((item) => {
            const active = item.item_key === activeKey;
            return (
              <li key={item.item_key}>
                <button
                  type="button"
                  disabled={busy}
                  className={`flex w-full items-center gap-3 py-3 text-left transition-colors disabled:opacity-60 ${
                    active ? "text-accent" : "text-ink hover:text-accent"
                  }`}
                  onClick={() => onSelect(item)}
                >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13.5px] font-medium">{preview(item)}</span>
                    <span className="mt-0.5 block text-[11.5px] text-ink-3">
                      {item.concept || "错题回顾"} · {dueLabel(item)}
                    </span>
                  </span>
                  <span className="shrink-0 text-[11.5px] font-semibold text-ink-3">
                    {active ? "正在练" : item.stage === "due" ? "开始练" : "提前练"}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </article>
  );
}