import { BookOpen } from "lucide-react";
import type { ReviewOverview } from "../../../shared/api/client";

interface WeakPointsCardProps {
  weak: ReviewOverview["weak_concepts"];
  issues: ReviewOverview["misconceptions"];
  onOpenSource: (runId: string) => void;
}

function runIdFromHref(href: string): string {
  const match = href.match(/[?&]run=([^&]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

function SourceLink({ href, onOpenSource }: { href: string; onOpenSource: (runId: string) => void }) {
  const runId = runIdFromHref(href);
  if (!runId) return null;
  return (
    <a
      href={href}
      className="inline-flex items-center gap-1 text-[11.5px] font-semibold text-accent hover:text-accent-deep"
      onClick={(event) => {
        event.preventDefault();
        onOpenSource(runId);
      }}
    >
      <BookOpen size={12} aria-hidden="true" />
      回到原文
    </a>
  );
}

export function WeakPointsCard({ weak: weakProp, issues: issuesProp, onOpenSource }: WeakPointsCardProps) {
  const weak = weakProp ?? [];
  const issues = issuesProp ?? [];
  const empty = weak.length === 0 && issues.length === 0;
  return (
    <article className="rounded-[14px] border border-line bg-surface p-5 shadow-[var(--shadow-1)]" aria-label="薄弱点与误解">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="font-serif text-[19px] font-bold text-ink">薄弱点与误解</h2>
        <span className="text-[12px] text-ink-3">{weak.length + issues.length} 条</span>
      </div>
      {empty ? (
        <p className="mt-3 text-[13px] leading-6 text-ink-2">
          还没有测出薄弱点。听课时点「没懂」或在课堂里提问，小页会把需要再讲一遍的概念记在这里。
        </p>
      ) : (
        <div className="mt-3 space-y-3">
          {weak.map((concept) => (
            <div key={concept.name} className="rounded-[10px] border border-line bg-surface-2 px-3 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13.5px] font-semibold text-ink">{concept.name}</span>
                <span className="text-[11.5px] text-ink-3">掌握 {Math.round(concept.mastery * 100)}%</span>
              </div>
              <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-line">
                <div className="h-full rounded-full bg-accent" style={{ width: `${Math.max(4, Math.round(concept.mastery * 100))}%` }} />
              </div>
              <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px] text-ink-3">
                <span>
                  出现 {concept.seen_count} 次
                  {concept.open_misconceptions > 0 ? ` · ${concept.open_misconceptions} 个待解误解` : ""}
                </span>
                {concept.source_href ? <SourceLink href={concept.source_href} onOpenSource={onOpenSource} /> : null}
              </div>
            </div>
          ))}
          {issues.map((issue) => (
            <div key={issue.id} className="border-l-2 border-accent/50 pl-3">
              <div className="text-[12px] font-semibold text-accent-deep">{issue.concept}</div>
              <p className="mt-0.5 text-[13px] leading-6 text-ink-2">{issue.text}</p>
              {issue.trigger_example ? (
                <p className="mt-0.5 text-[11.5px] leading-5 text-ink-3">例子：{issue.trigger_example}</p>
              ) : null}
              {issue.source_href ? (
                <div className="mt-1">
                  <SourceLink href={issue.source_href} onOpenSource={onOpenSource} />
                </div>
              ) : null}
            </div>
          ))}
        </div>
      )}
    </article>
  );
}