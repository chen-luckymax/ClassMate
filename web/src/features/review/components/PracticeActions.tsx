import { ArrowRight, Check, RotateCcw } from "lucide-react";

interface PracticeActionsProps {
  heldResult: "remembered" | "forgot" | null;
  busy: boolean;
  onAttempt: (result: "remembered" | "forgot") => void;
  onMastered: () => void;
  onNext: () => void;
}

export function PracticeActions({ heldResult, busy, onAttempt, onMastered, onNext }: PracticeActionsProps) {
  if (heldResult) {
    return (
      <div>
        <button type="button" className="btn btn-primary" onClick={onNext}>
          下一题 <ArrowRight size={15} aria-hidden="true" />
        </button>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => onAttempt("forgot")}>
        <RotateCcw size={14} aria-hidden="true" /> 还没掌握
      </button>
      <button type="button" className="btn btn-primary" disabled={busy} onClick={() => onAttempt("remembered")}>
        <Check size={14} aria-hidden="true" /> 记住了
      </button>
      <button type="button" className="btn btn-ghost" disabled={busy} onClick={onMastered}>
        已掌握
      </button>
    </div>
  );
}
