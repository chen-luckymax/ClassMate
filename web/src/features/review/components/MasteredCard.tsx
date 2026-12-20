import type { ReviewItem } from "../../../shared/api/client";
import { cleanAnswer, shortDate } from "../reviewFormat";

interface MasteredCardProps {
  mastered: ReviewItem[];
  busy: boolean;
  onReopen: (item: ReviewItem) => void;
}

function preview(item: ReviewItem): string {
  const text = cleanAnswer(item.question).replace(/\s+/g, " ");
  if (!text) return item.concept || "已掌握的错题";
  return text.length > 42 ? `${text.slice(0, 42)}…` : text;
}

export function MasteredCard({ mastered, busy, onReopen }: MasteredCardProps) {
  return (
    <article className="rounded-[14px] border border-line bg-surface p-5 shadow-[var(--shadow-1)]" aria-label="已掌握">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="font-serif text-[19px] font-bold text-ink">已掌握</h2>
        <span className="text-[12px] text-ink-3">{mastered.length} 道</span>
      </div>
      {mastered.length === 0 ? (
        <p className="mt-3 text-[13px] leading-6 text-ink-2">
          在「正在练」里确认已经弄懂的题，会收进这里；之后想回头看也还能重新加入复习。
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-line">
          {mastered.map((item) => (
            <li key={item.item_key} className="flex items-center gap-3 py-3">
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[13.5px] font-medium text-ink">{preview(item)}</span>
                <span className="mt-0.5 block text-[11.5px] text-ink-3">
                  {item.concept || "错题回顾"} · {shortDate(item.updated_at)} 掌握
                </span>
              </span>
              <button
                type="button"
                className="shrink-0 text-[12px] font-semibold text-green hover:underline disabled:opacity-50"
                disabled={busy}
                onClick={() => onReopen(item)}
              >
                重新加入
              </button>
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}