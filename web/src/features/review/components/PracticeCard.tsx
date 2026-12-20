import { useEffect, useState } from "react";
import { BookOpen } from "lucide-react";
import type { ReviewAttemptOut } from "../../../shared/api/client";
import type { BankReviewItem, ReviewFlagPayload } from "../reviewTypes";
import { cleanAnswer, dueLabel, sourceTitle } from "../reviewFormat";
import { PracticeActions } from "./PracticeActions";
import { PracticeHistory } from "./PracticeHistory";
import { PracticeMeta } from "./PracticeMeta";

interface PracticeCardProps {
  item: BankReviewItem | null;
  busy: boolean;
  onAttempt: (result: "remembered" | "forgot") => Promise<ReviewAttemptOut | null>;
  onMastered: () => Promise<boolean>;
  onFlag: (patch: ReviewFlagPayload) => Promise<boolean>;
  onOpenSource: (runId: string) => void;
}

interface HeldItem {
  item: BankReviewItem;
  result: "remembered" | "forgot";
}

export function PracticeCard({ item, busy, onAttempt, onMastered, onFlag, onOpenSource }: PracticeCardProps) {
  const [revealed, setRevealed] = useState(false);
  const [held, setHeld] = useState<HeldItem | null>(null);
  const [patch, setPatch] = useState<ReviewFlagPayload>({});

  useEffect(() => {
    setRevealed(false);
    setHeld(null);
    setPatch({});
  }, [item?.item_key]);

  const base = held?.item ?? item;
  const active: BankReviewItem | null = base ? { ...base, ...patch } : null;
  const showAnswer = Boolean(held) || revealed;

  if (!active) {
    return (
      <article className="rounded-[14px] border border-line bg-surface p-6 shadow-[var(--shadow-1)]" aria-label="正在练">
        <div className="eyebrow">正在练</div>
        <h2 className="mt-2 font-serif text-[24px] font-bold text-ink">今天到点的错题清完了。</h2>
        <p className="mt-2 max-w-[560px] text-[14px] leading-7 text-ink-2">
          有排期的错题会在到期后回到这里；想趁热打铁，可以在下面做一组「知识小测」，或者回到课堂再学一节。
        </p>
      </article>
    );
  }

  const attempts = active.recent_attempts?.length
    ? active.recent_attempts
    : active.last_result
      ? [{ at: active.last_reviewed_at ?? active.updated_at ?? "", result: active.last_result }]
      : [];

  const handleAttempt = async (result: "remembered" | "forgot") => {
    const current = active;
    const out = await onAttempt(result);
    if (!out || !current) return;
    if (result === "forgot") await onFlag({ needs_work: true });
    setHeld({ item: current, result });
  };

  const handleMastered = async () => {
    if (await onMastered()) {
      setHeld(null);
      setRevealed(false);
      setPatch({});
    }
  };

  const toggleFlag = async (key: "starred" | "needs_work") => {
    const next = !active[key];
    setPatch((value) => ({ ...value, [key]: next }));
    const ok = await onFlag({ [key]: next });
    if (!ok) setPatch((value) => ({ ...value, [key]: !next }));
  };

  return (
    <article className="rounded-[14px] border border-line bg-surface p-6 shadow-[var(--shadow-1)]" aria-label="正在练">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="stamp">正在练</span>
          <span className="rounded-full border border-line bg-surface-2 px-2.5 py-0.5 text-[11px] text-ink-2">
            {sourceTitle(active)}
          </span>
        </div>
        <span className="text-[12px] text-ink-3">{dueLabel(active)}</span>
      </div>

      <p className="mt-5 whitespace-pre-wrap text-[15px] leading-8 text-ink">
        {cleanAnswer(active.question) || "（这道错题没有记录题面，可以先看解析和原文。）"}
      </p>

      <PracticeMeta item={active} busy={busy} onToggleFlag={toggleFlag} />

      {!showAnswer ? (
        <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-dashed border-line pt-4">
          <button type="button" className="btn btn-primary" onClick={() => setRevealed(true)}>
            <BookOpen size={15} aria-hidden="true" /> 看解析
          </button>
          <span className="text-[12.5px] text-ink-3">先在心里回想一遍，再翻开解析；自己判断才算数。</span>
        </div>
      ) : (
        <div className="mt-5 space-y-4 border-t border-dashed border-line pt-4">
          {held ? (
            <div className="rounded-[10px] border border-accent/25 bg-accent-soft/60 px-4 py-3 text-[13px] leading-6 text-accent-deep">
              {held.result === "forgot"
                ? "这题先放回下一轮再练，已标记为没懂。把解析和原文对照着看一遍，比硬记答案有用。"
                : "记住了，已排到下次复习；本次作答记录保留在下面的历史里，题目仍在题库中。"}
            </div>
          ) : null}

          <section className="rounded-[10px] border border-line bg-surface-2 px-4 py-4">
            <div className="mb-2 text-[12px] font-semibold tracking-wide text-ink-3">解析 / 参考</div>
            <p className="whitespace-pre-wrap text-[14px] leading-7 text-ink-2">
              {cleanAnswer(active.answer) || "这道题暂时没有附解析，可以点「回到原文」看看当时那一节。"}
            </p>
          </section>

          <PracticeHistory attempts={attempts} />

          {active.source_run_id && active.source_href ? (
            <a
              href={active.source_href}
              className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-accent hover:text-accent-deep"
              onClick={(event) => { event.preventDefault(); onOpenSource(active.source_run_id!); }}
            >
              <BookOpen size={14} aria-hidden="true" />
              回到原文{active.source_title ? ` · ${active.source_title}` : ""}
            </a>
          ) : (
            <span className="text-[12.5px] text-ink-3">这道题的原课程暂时不在本地。</span>
          )}

          <PracticeActions
            heldResult={held?.result ?? null}
            busy={busy}
            onAttempt={(result) => void handleAttempt(result)}
            onMastered={() => void handleMastered()}
            onNext={() => { setHeld(null); setRevealed(false); }}
          />
        </div>
      )}
    </article>
  );
}
