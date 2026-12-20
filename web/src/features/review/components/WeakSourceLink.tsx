import { BookOpen } from "lucide-react";
import { runIdFromHref } from "../weakPointsModel";

interface WeakSourceLinkProps {
  href: string;
  onOpenSource: (runId: string) => void;
}

/** 薄弱点 / 误解的「回到原文」入口。 */
export function WeakSourceLink({ href, onOpenSource }: WeakSourceLinkProps) {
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
