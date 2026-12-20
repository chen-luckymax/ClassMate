import { Bookmark } from "lucide-react";
import type { BankReviewItem } from "../reviewTypes";
import { cleanAnswer, dueLabel, isDue, isMastered, resultLabel, sourceTitle, timesReviewed } from "../reviewFormat";

interface BankRowProps {
  item: BankReviewItem;
  active: boolean;
  busy: boolean;
  onSelect: (item: BankReviewItem) => void;
  onReopen: (item: BankReviewItem) => void;
}

function preview(item: BankReviewItem): string {
  const text = cleanAnswer(item.question).replace(/\s+/g, " ");
  if (!text) return sourceTitle(item);
  return text.length > 48 ? `${text.slice(0, 48)}…` : text;
}

export function BankRow({ item, active, busy, onSelect, onReopen }: BankRowProps) {
  const mastered = isMastered(item);
  return (
    <div
      className={`bank-row${active ? " active" : ""}`}
      onClick={() => onSelect(item)}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") onSelect(item);
      }}
    >
      <span className="min-w-0 flex-1">
        <span className="bank-row-title">{preview(item)}</span>
        <span className="bank-row-meta">
          <Bookmark size={11} aria-hidden="true" />
          {sourceTitle(item)}
          <span className="bank-dot">·</span>
          练过 {timesReviewed(item)} 次
          <span className="bank-dot">·</span>
          上次：{resultLabel(item.last_result)}
        </span>
        <span className="bank-badges">
          {mastered ? <span className="bank-badge badge-green">已掌握</span> : null}
          {!mastered && isDue(item) ? <span className="bank-badge badge-accent">今天到点</span> : null}
          {!mastered && !isDue(item) ? <span className="bank-badge badge-soft">{dueLabel(item)}</span> : null}
          {item.starred ? <span className="bank-badge badge-gold">重点</span> : null}
          {item.needs_work ? <span className="bank-badge badge-accent">没懂</span> : null}
        </span>
      </span>
      {mastered ? (
        <button
          type="button"
          className="bank-reopen"
          disabled={busy}
          onClick={(event) => {
            event.stopPropagation();
            onReopen(item);
          }}
        >
          重新加入
        </button>
      ) : (
        <span className="bank-row-action">{active ? "正在练" : "开始练"}</span>
      )}
    </div>
  );
}
