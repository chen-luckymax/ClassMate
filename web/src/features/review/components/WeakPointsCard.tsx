import { RefreshCw } from "lucide-react";
import { EVIDENCE_LABEL, masteryLabel } from "../weakPointsModel";
import { isMeaningfulConcept } from "../reviewFormat";
import { WeakSourceLink } from "./WeakSourceLink";

interface WeakConcept {
  name: string;
  mastery: number;
  seen_count: number;
  open_misconceptions: number;
  evidence?: string[];
  source_href?: string;
}

interface Misconception {
  id: string;
  concept: string;
  text: string;
  trigger_example?: string;
  source_href?: string;
}

interface WeakPointsCardProps {
  weak: WeakConcept[];
  issues: Misconception[];
  onOpenSource: (runId: string) => void;
  onPracticeConcept: (concept: string) => void;
}

export function WeakPointsCard({ weak, issues, onOpenSource, onPracticeConcept }: WeakPointsCardProps) {
  const concepts = (weak ?? []).filter((concept) => isMeaningfulConcept(concept.name));
  const misconceptions = (issues ?? []).filter((issue) => isMeaningfulConcept(issue.concept));
  const empty = concepts.length === 0 && misconceptions.length === 0;

  return (
    <article
      className="rounded-[14px] border border-line bg-surface p-5 shadow-[var(--shadow-1)]"
      aria-label="还没掌握牢的概念"
    >
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="font-serif text-[19px] font-bold text-ink">还没掌握牢的概念</h2>
        <span className="text-[12px] text-ink-3">{concepts.length + misconceptions.length} 条</span>
      </div>
      <p className="mt-1.5 text-[12px] leading-5 text-ink-3">
        来自你答错过的题、小测 / 练习记录和课堂标记的「没懂」。掌握度按作答记录估算：0% 表示刚接触还常错，100% 表示能稳定答对。
      </p>

      {empty ? (
        <p className="mt-3 text-[13px] leading-6 text-ink-2">
          还没有整理出需要再巩固的概念。在课堂答错、做小测或标记「没懂」后，这里会列出对应的概念；也可以先到题库清一道错题。
        </p>
      ) : (
        <div className="mt-3 space-y-3">
          {concepts.map((concept) => {
            const pct = Math.max(4, Math.round(concept.mastery * 100));
            const evidence = (concept.evidence ?? []).filter((key) => EVIDENCE_LABEL[key]);
            return (
              <div key={concept.name} className="rounded-[10px] border border-line bg-surface-2 px-3 py-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[13.5px] font-semibold text-ink">{concept.name}</span>
                  <span className="text-[11.5px] text-ink-3">掌握 {pct}%</span>
                </div>
                <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-line">
                  <div className="h-full rounded-full bg-accent" style={{ width: `${pct}%` }} />
                </div>
                <p className="mt-1 text-[11.5px] text-ink-3">{masteryLabel(concept.mastery)}</p>
                {evidence.length > 0 ? (
                  <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                    {evidence.map((key) => (
                      <span key={key} className="bank-badge badge-soft">{EVIDENCE_LABEL[key]}</span>
                    ))}
                  </div>
                ) : null}
                <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5">
                  <button
                    type="button"
                    className="inline-flex items-center gap-1 text-[11.5px] font-semibold text-accent hover:text-accent-deep"
                    onClick={() => onPracticeConcept(concept.name)}
                  >
                    <RefreshCw size={12} aria-hidden="true" /> 去题库练这个概念
                  </button>
                  {concept.source_href ? (
                    <WeakSourceLink href={concept.source_href} onOpenSource={onOpenSource} />
                  ) : null}
                </div>
              </div>
            );
          })}

          {misconceptions.length > 0 ? (
            <div className="mt-4">
              <h3 className="text-[13px] font-semibold text-ink">容易混淆的地方</h3>
              <div className="mt-2 space-y-3">
                {misconceptions.map((issue) => (
                  <div key={issue.id} className="border-l-2 border-accent/50 pl-3">
                    <div className="text-[12px] font-semibold text-accent-deep">{issue.concept}</div>
                    <p className="mt-0.5 text-[13px] leading-6 text-ink-2">{issue.text}</p>
                    {issue.trigger_example ? (
                      <p className="mt-0.5 text-[11.5px] leading-5 text-ink-3">例子：{issue.trigger_example}</p>
                    ) : null}
                    {issue.source_href ? (
                      <div className="mt-1">
                        <WeakSourceLink href={issue.source_href} onOpenSource={onOpenSource} />
                      </div>
                    ) : null}
                  </div>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      )}
    </article>
  );
}
