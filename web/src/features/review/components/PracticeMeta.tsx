import { AlertCircle, Star } from "lucide-react";
import type { BankReviewItem } from "../reviewTypes";
import { resultLabel, timesReviewed } from "../reviewFormat";

interface PracticeMetaProps {
  item: BankReviewItem;
  busy: boolean;
  onToggleFlag: (key: "starred" | "needs_work") => void;
}

export function PracticeMeta({ item, busy, onToggleFlag }: PracticeMetaProps) {
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 text-[12px] text-ink-3">
      <span>练过 {timesReviewed(item)} 次</span>
      <span className="bank-dot">·</span>
      <span>上次：{resultLabel(item.last_result)}</span>
      <button
        type="button"
        className={`flag-toggle${item.starred ? " on" : ""}`}
        aria-pressed={Boolean(item.starred)}
        disabled={busy}
        onClick={() => onToggleFlag("starred")}
      >
        <Star size={13} aria-hidden="true" /> 重点
      </button>
      <button
        type="button"
        className={`flag-toggle${item.needs_work ? " on" : ""}`}
        aria-pressed={Boolean(item.needs_work)}
        disabled={busy}
        onClick={() => onToggleFlag("needs_work")}
      >
        <AlertCircle size={13} aria-hidden="true" /> 没懂
      </button>
    </div>
  );
}
